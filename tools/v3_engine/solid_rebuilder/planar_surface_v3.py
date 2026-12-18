"""Coplanar material/affine-UV subdivision without changing a solid's boundary."""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import product
from fractions import Fraction

import numpy as np
import shapely
from shapely.geometry import Polygon
from shapely.ops import unary_union

from engine.topo.planes import plane_basis
from .conformal_split_v3 import split_geometric_tjunctions
from .zero_cell_ownership_v3 import prepare_zero_cell_edges

_EPS = 1e-9


def _plane(points):
    normal = np.cross(points[1] - points[0], points[2] - points[0])
    length = np.linalg.norm(normal)
    if length <= 1e-14:
        # The area cutoff selects an exact predicate; it must not discard finite surfaces.
        p = [[Fraction(float(x)) for x in row] for row in points]
        a = [p[1][i] - p[0][i] for i in range(3)]
        b = [p[2][i] - p[0][i] for i in range(3)]
        cross = [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]
        scale = max(map(abs, cross))
        if not scale:
            raise ValueError("Degenerate supporting plane")
        normal = np.array([float(x / scale) for x in cross])
        length = np.linalg.norm(normal)
    normal /= length
    outward = normal.copy()
    if normal[np.argmax(np.round(abs(normal), 8))] < 0:
        normal = -normal
    distance = float(points[0] @ normal)
    key = (*np.round(np.r_[normal, distance], 9), bool(outward @ normal >= 0))
    return key, normal, distance


def _polygons(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    if geometry.geom_type in ("MultiPolygon", "GeometryCollection"):
        return [p for g in geometry.geoms for p in _polygons(g)]
    return []


class _VertexPool:
    def __init__(self, original):
        self.points = [np.asarray(point, dtype=float).copy() for point in original]
        self.edge_splits = defaultdict(dict)
        self.collapsed_edges = []
        self.retained_zero_cells = set()
        self.aliases = {}

    def add(self, point):
        index = len(self.points)
        self.points.append(np.asarray(point, dtype=float).copy())
        return index

    def split(self, a, b, fraction):
        fraction = Fraction(fraction)
        if a > b:
            a, b, fraction = b, a, 1 - fraction
        if fraction <= 0:
            return a
        if fraction >= 1:
            return b
        key = fraction
        splits = self.edge_splits[(a, b)]
        if key not in splits:
            splits[key] = self.add(self.points[a] + float(fraction) * (self.points[b] - self.points[a]))
        return splits[key]


def _edge_counts(triangles):
    return Counter(tuple(sorted((int(a), int(b)))) for t in triangles
                   for a, b in zip(t, np.roll(t, -1)))


def _refine_long_slivers(pool, triangles, labels, *, max_passes=64):
    # Split each shared edge once; red/green templates avoid order-dependent fans.
    triangles = [list(t) for t in triangles]
    labels = list(labels)
    for _ in range(max_passes):
        splits = {}
        pp = np.asarray(pool.points)[np.asarray(triangles, dtype=np.int64)]
        lengths = np.linalg.norm(pp - np.roll(pp, -1, axis=1), axis=2)
        area = np.linalg.norm(np.cross(pp[:, 1] - pp[:, 0], pp[:, 2] - pp[:, 0]), axis=1) / 2
        quality = 4 * np.pi * area / lengths.sum(axis=1) ** 2
        for ti in np.flatnonzero((lengths.max(axis=1) > .5 + _EPS) & (quality < .055)):
            tri = triangles[ti]
            for i in np.flatnonzero(lengths[ti] > .5 + _EPS):
                a, b = tri[i], tri[(i + 1) % 3]
                edge = tuple(sorted((a, b)))
                middle = pool.split(a, b, .5)
                if middle not in tri:
                    splits[edge] = middle
        if not splits:
            break
        updated, new_labels = [], []
        for tri, label in zip(triangles, labels):
            mids = [splits.get(tuple(sorted((tri[i], tri[(i + 1) % 3])))) for i in range(3)]
            count = sum(m is not None for m in mids)
            if count == 3:
                a, b, c = tri
                ab, bc, ca = mids
                parts = [[a, ab, ca], [ab, b, bc], [ca, bc, c], [ab, bc, ca]]
            elif count == 2:
                i = next(i for i in range(3) if mids[i] is not None and mids[(i+1) % 3] is not None)
                a, b, c = [tri[(i+k) % 3] for k in range(3)]
                ab, bc = mids[i], mids[(i+1) % 3]
                parts = [[ab, b, bc]]
                if np.linalg.norm(pool.points[a] - pool.points[bc]) <= np.linalg.norm(pool.points[ab] - pool.points[c]):
                    parts.extend([[a, ab, bc], [a, bc, c]])
                else:
                    parts.extend([[a, ab, c], [ab, bc, c]])
            elif count == 1:
                i = next(i for i in range(3) if mids[i] is not None)
                a, b, c = [tri[(i+k) % 3] for k in range(3)]
                parts = [[a, mids[i], c], [mids[i], b, c]]
            else:
                parts = [tri]
            updated.extend(parts)
            new_labels.extend([label] * len(parts))
        triangles, labels = updated, new_labels
    return triangles, labels


def _topological_patches(verts, triangles, face_planes):
    edge_faces = defaultdict(list)
    for fi, tri in enumerate(triangles):
        for a, b in zip(tri, np.roll(tri, -1)):
            edge_faces[tuple(sorted((int(a), int(b))))].append(fi)
    for fi, plane in enumerate(face_planes):
        if plane is not None:
            continue
        for a, b in zip(triangles[fi], np.roll(triangles[fi], -1)):
            for neighbor in edge_faces[tuple(sorted((int(a), int(b))))]:
                candidate = face_planes[neighbor]
                if candidate is not None and np.max(abs((verts[triangles[fi]] - candidate["origin"]) @ candidate["normal"])) <= _EPS:
                    face_planes[fi] = candidate
                    break
            if face_planes[fi] is not None:
                break
        if face_planes[fi] is None:
            raise ValueError("Degenerate shell triangle has no adjacent supporting plane")
    parents = list(range(len(triangles)))

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    for incident in edge_faces.values():
        for fi in incident[1:]:
            if face_planes[fi] is face_planes[incident[0]]:
                parents[root(fi)] = root(incident[0])
    groups = defaultdict(list)
    for fi in range(len(triangles)):
        groups[root(fi)].append(fi)
    patches = []
    for indices in groups.values():
        patch_tris = triangles[indices]
        counts = _edge_counts(patch_tris)
        boundary = [(int(a), int(b)) for tri in patch_tris for a, b in zip(tri, np.roll(tri, -1))
                    if counts[tuple(sorted((int(a), int(b))))] == 1]
        # Follow halfedges through faces so coincident pinch corners remain distinct.
        next_edge = {(int(a), int(b)): (int(b), int(c)) for tri in patch_tris
                     for a, b, c in (tri, np.roll(tri, -1), np.roll(tri, -2))}
        remaining = set(boundary)
        loops = []
        while remaining:
            first = min(remaining)
            edge, loop = first, []
            while True:
                remaining.remove(edge)
                loop.append(edge[0])
                edge = next_edge[edge]
                while (edge[1], edge[0]) in next_edge:
                    edge = next_edge[(edge[1], edge[0])]
                if edge == first:
                    break
            loops.append(loop)
        patches.append({"plane": face_planes[indices[0]], "triangles": patch_tris,
                        "boundary": boundary, "loops": loops})
    return patches


def _split_original_triangles(pool, triangles, label):
    output = []
    pending = [list(map(int, tri)) for tri in triangles]
    while pending:
        tri = pending.pop()
        for k in range(3):
            a, b, c = [tri[(k+j) % 3] for j in range(3)]
            splits = pool.edge_splits.get(tuple(sorted((a, b))), {})
            if not splits:
                continue
            mids = [vi for _, vi in sorted(splits.items(), reverse=a > b) if vi not in tri]
            if mids:
                chain = [a, *mids, b]
                pending.extend([[x, y, c] for x, y in zip(chain, chain[1:])])
                break
        else:
            output.append(tri)
    return output, [label]*len(output)


def _exact_area(poly):
    return sum(a[0]*b[1] - a[1]*b[0] for a, b in zip(poly, poly[1:]+poly[:1]))


def _half_plane(poly, a, b, sign):
    if not poly:
        return []
    def side(p):
        return sign*((b[0]-a[0])*(p[1]-a[1]) - (b[1]-a[1])*(p[0]-a[0]))
    out = []
    previous, dp = poly[-1], side(poly[-1])
    for point in poly:
        distance = side(point)
        if (dp < 0 < distance) or (distance < 0 < dp):
            fraction = dp/(dp-distance)
            out.append(tuple(x+fraction*(y-x) for x,y in zip(previous,point)))
        if distance >= 0:
            out.append(point)
        previous, dp = point, distance
    return list(dict.fromkeys(out))


def _cut_convex(poly, cutter):
    sign = 1 if _exact_area(cutter) > 0 else -1
    remaining, outside = poly, []
    for a, b in zip(cutter, cutter[1:]+cutter[:1]):
        piece = _half_plane(remaining, a, b, -sign)
        if len(piece) >= 3 and _exact_area(piece):
            outside.append(piece)
        remaining = _half_plane(remaining, a, b, sign)
        if len(remaining) < 3 or not _exact_area(remaining):
            return [], [poly]
    return remaining, outside


def _exact_cells(patch, pool, verts):
    plane = patch["plane"]
    cells = []
    for tri in patch["triangles"]:
        points = verts[tri]
        xy = np.column_stack((points @ plane["u"], points @ plane["v"]))
        polygon = [tuple(Fraction(float(x)) for x in p) for p in xy]
        if not _exact_area(polygon):
            try:
                _plane(points)
            except ValueError:
                if tuple(sorted(map(int, tri))) in pool.retained_zero_cells:
                    cells.append({"triangles": [tri], "uniform": -1})
                continue
            cells.append({"triangles": [tri], "uniform": -1})
            continue
        candidates = sorted(plane["triangle_tree"].query(Polygon(xy)))
        remaining, regions = [polygon], []
        for ci in candidates:
            cutter,label = plane["exact_charts"][ci]
            next_remaining = []
            for part in remaining:
                inside,outside = _cut_convex(part,cutter)
                if inside:
                    regions.append((inside,label))
                next_remaining.extend(outside)
            remaining = next_remaining
            if not remaining:
                break
        regions.extend((part,-1) for part in remaining)
        labels = {label for _,label in regions}
        if len(labels) == 1:
            cells.append({"triangles": [tri], "uniform": next(iter(labels))})
            continue
        points_by_id = {int(vi): p for vi,p in zip(tri,polygon)}
        interior = {}
        def vertex(p):
            for vi,corner in zip(tri,polygon):
                if p == corner:
                    return int(vi)
            for k in range(3):
                a,b = int(tri[k]),int(tri[(k+1)%3])
                pa,pb = polygon[k],polygon[(k+1)%3]
                delta = (pb[0]-pa[0],pb[1]-pa[1])
                if delta[0]*(p[1]-pa[1]) == delta[1]*(p[0]-pa[0]):
                    axis = int(abs(delta[1]) > abs(delta[0]))
                    t = (p[axis]-pa[axis])/delta[axis]
                    if 0 < t < 1:
                        vi = pool.split(a,b,t)
                        points_by_id[vi] = p
                        return vi
            if p not in interior:
                interior[p] = pool.add(plane["origin"] + float(p[0])*plane["u"] + float(p[1])*plane["v"])
            vi = interior[p]
            points_by_id[vi] = p
            return vi
        rings = [([(vertex(p),p) for p in part],label) for part,label in regions]
        cells.append({"tri": tri, "polygon": polygon, "points": points_by_id, "rings": rings})
    patch["cells"] = cells


def _constrained_cell_triangles(noded, pool):
    if len(noded) <= 3:
        return None
    exact = dict(noded)
    lookup = {tuple(map(float, point)): vi for vi, point in noded}
    if len(exact) != len(noded) or len(lookup) != len(noded):
        return None
    points = np.asarray([pool.points[vi] for vi, _ in noded])
    constant_axes = np.flatnonzero(np.all(points == points[0], axis=0))
    if not len(constant_axes):
        exact3 = [[Fraction(float(x)) for x in point] for point in points]
        origin = exact3[0]
        direction = [b-a for a,b in zip(origin,exact3[1])]
        normal = [Fraction(0)]*3
        for point in exact3[2:]:
            delta = [b-a for a,b in zip(origin,point)]
            normal = [direction[1]*delta[2]-direction[2]*delta[1],
                      direction[2]*delta[0]-direction[0]*delta[2],
                      direction[0]*delta[1]-direction[1]*delta[0]]
            if any(normal):
                break
        if not any(normal) or any(sum(n*(x-o) for n,x,o in zip(normal,p,origin)) for p in exact3):
            return None
        drop_axis = max(range(3),key=lambda axis:abs(normal[axis]))
    else:
        drop_axis = int(constant_axes[0])
    axes = [axis for axis in range(3) if axis != drop_axis]
    actual = {vi:tuple(Fraction(float(point[axis])) for axis in axes)
              for (vi,_),point in zip(noded,points)}
    actual_area = _exact_area([actual[vi] for vi,_ in noded])
    if not actual_area:
        return None
    actual_sign = 1 if actual_area > 0 else -1
    domain = Polygon(list(lookup))
    if not domain.is_valid or domain.area == 0:
        return None
    area = _exact_area([point for _, point in noded])
    sign = 1 if area > 0 else -1
    output = []
    try:
        for polygon in shapely.constrained_delaunay_triangles(domain).geoms:
            corners = list(polygon.exterior.coords)[:-1]
            if len(corners) != 3 or any(point not in lookup for point in corners):
                return None
            tri = [lookup[point] for point in corners]
            tri_area = _exact_area([exact[vi] for vi in tri])
            if not tri_area:
                return None
            if tri_area*sign < 0:
                tri.reverse()
            if _exact_area([actual[vi] for vi in tri])*actual_sign <= 0:
                return None
            output.append(tri)
    except shapely.GEOSException:
        return None
    boundary = {tuple(sorted((a[0],b[0]))) for a,b in zip(noded,noded[1:]+noded[:1])}
    counts = _edge_counts(output)
    if (len(output) != len(noded)-2 or set(counts.values())-{1,2}
            or {edge for edge,count in counts.items() if count == 1} != boundary
            or sum(_exact_area([exact[vi] for vi in tri]) for tri in output) != area
            or sum(_exact_area([actual[vi] for vi in tri]) for tri in output) != actual_area):
        return None
    return output


def _triangulate_cells(patch, pool):
    output,labels = [],[]
    for cell in patch["cells"]:
        if "uniform" in cell:
            tt,ll = _split_original_triangles(pool,cell["triangles"],cell["uniform"])
            output.extend(tt);labels.extend(ll)
            continue
        tri,polygon,points = cell["tri"],cell["polygon"],cell["points"]
        for k in range(3):
            a,b = int(tri[k]),int(tri[(k+1)%3])
            pa,pb = polygon[k],polygon[(k+1)%3]
            for t,vi in pool.edge_splits.get(tuple(sorted((a,b))),{}).items():
                if a>b:
                    t=1-t
                points[vi] = tuple(x+t*(y-x) for x,y in zip(pa,pb))
        for ring,label in cell["rings"]:
            noded=[]
            corners={vi for vi,p in ring}
            for (a,pa),(b,pb) in zip(ring,ring[1:]+ring[:1]):
                delta=(pb[0]-pa[0],pb[1]-pa[1])
                axis=int(abs(delta[1])>abs(delta[0]))
                along=[(Fraction(0),a,pa)]
                for vi,p in points.items():
                    if vi in corners:
                        continue
                    if delta[0]*(p[1]-pa[1]) == delta[1]*(p[0]-pa[0]):
                        t=(p[axis]-pa[axis])/delta[axis]
                        if 0<t<1:
                            along.append((t,vi,p))
                noded.extend((vi,p) for _,vi,p in sorted(along))
            constrained = _constrained_cell_triangles(noded, pool)
            if constrained is not None:
                output.extend(constrained)
                labels.extend([label]*len(constrained))
                continue
            sign=1 if _exact_area([p for vi,p in noded])>0 else -1
            while len(noded)>3:
                for k in range(len(noded)):
                    a,b,c=[noded[(k+j)%len(noded)] for j in range(3)]
                    remove = (k+1)%len(noded)
                    remainder = noded[:remove] + noded[remove+1:]
                    if (_exact_area([a[1],b[1],c[1]])*sign>0
                            and _exact_area([p for vi,p in remainder])*sign>0):
                        output.append([a[0],b[0],c[0]]);labels.append(label)
                        noded = remainder
                        break
                else:
                    raise ValueError("Exact chart cell has no finite convex ear")
            if _exact_area([p for vi,p in noded])*sign <= 0:
                raise ValueError("Exact chart cell ended with a zero-area triangle")
            output.append([vi for vi,p in noded]);labels.append(label)
    return output,labels


def _minimal_chart_triangles(patch, pool, triangles, labels, *, forbidden_edges=(), owned_edges=()):
    result = _minimal_chart_component(patch, pool, triangles, labels,
                                      forbidden_edges=forbidden_edges, owned_edges=owned_edges)
    if len(result[0]) < len(triangles) or len(triangles) < 3:
        return result
    parents = list(range(len(triangles)))
    edges = {}

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    for fi, (tri, label) in enumerate(zip(triangles, labels)):
        for a, b in zip(tri, np.roll(tri, -1)):
            key = (int(min(a, b)), int(max(a, b)), int(label))
            if key in edges:
                parents[root(fi)] = root(edges[key])
            else:
                edges[key] = fi
    groups = defaultdict(list)
    for fi in range(len(triangles)):
        groups[root(fi)].append(fi)
    if len(groups) == 1:
        return result
    # A pinch in one chart must not block a separate chart's planar interior.
    reserved = set(_edge_counts(triangles))
    owned = set(owned_edges)
    output, new_labels = [], []
    for indices in groups.values():
        chunk = [triangles[fi] for fi in indices]
        chunk_labels = [labels[fi] for fi in indices]
        chunk_owned = owned & {edge for edge, count in _edge_counts(chunk).items() if count == 2}
        tt, ll = _minimal_chart_component(patch, pool, chunk, chunk_labels,
                                         forbidden_edges=forbidden_edges, owned_edges=chunk_owned,
                                         reserved_edges=reserved)
        output.extend(tt)
        new_labels.extend(ll)
        reserved.update(_edge_counts(tt))
    before, after = _edge_counts(triangles), _edge_counts(output)
    if (len(output) >= len(triangles) or set(after.values()) - {1, 2}
            or {e for e, n in before.items() if n == 1} != {e for e, n in after.items() if n == 1}):
        return result
    return output, new_labels


def _minimal_chart_component(patch, pool, triangles, labels, *, forbidden_edges=(), owned_edges=(),
                             reserved_edges=()):
    plane = patch["plane"]
    triangles = np.asarray(triangles, dtype=np.int64)
    if len(triangles) < 3:
        return triangles.tolist(), list(labels)
    used = np.unique(triangles)
    pp = np.asarray([pool.points[int(vi)] for vi in used])
    if not np.any(np.all(pp == pp[0], axis=0)):
        exact3 = [[Fraction(float(x)) for x in p] for p in pp]
        a, b, c = [exact3[int(np.searchsorted(used, vi))] for vi in triangles[0]]
        ab, ac = [y-x for x,y in zip(a,b)], [y-x for x,y in zip(a,c)]
        cross = [ab[1]*ac[2]-ab[2]*ac[1], ab[2]*ac[0]-ab[0]*ac[2], ab[0]*ac[1]-ab[1]*ac[0]]
        if not any(cross) or any(sum(n*(x-o) for n,x,o in zip(cross,p,a)) for p in exact3):
            return triangles.tolist(), list(labels)
    xy = np.column_stack((pp @ plane["u"], pp @ plane["v"]))
    lookup = {tuple(p): int(vi) for vi, p in zip(used, xy)}
    if len(lookup) != len(used):
        return triangles.tolist(), list(labels)
    coords = {int(vi): tuple(p) for vi, p in zip(used, xy)}
    exact = {vi: tuple(Fraction(float(x)) for x in p) for vi, p in coords.items()}
    counts = _edge_counts(triangles)
    boundary = {edge for edge, count in counts.items() if count == 1}
    required = {vi for edge in boundary for vi in edge}
    groups = defaultdict(list)
    old_area = Fraction(0)
    label_areas = defaultdict(Fraction)
    for tri, label in zip(triangles, labels):
        area = _exact_area([exact[int(vi)] for vi in tri])
        if not area:
            return triangles.tolist(), list(labels)
        old_area += area
        label_areas[int(label)] += area
        groups[int(label)].append(Polygon([coords[int(vi)] for vi in tri]))
    sign = 1 if old_area > 0 else -1
    output, new_labels = [], []
    for label, polygons in groups.items():
        region = unary_union(polygons).simplify(0)
        for polygon in _polygons(region):
            rings = []
            for ring in [polygon.exterior, *polygon.interiors]:
                corners = list(ring.coords)[:-1]
                noded = []
                for a, b in zip(corners, corners[1:]+corners[:1]):
                    if a not in lookup or b not in lookup:
                        return triangles.tolist(), list(labels)
                    pa, pb = exact[lookup[a]], exact[lookup[b]]
                    delta = (pb[0]-pa[0], pb[1]-pa[1])
                    axis = int(abs(delta[1]) > abs(delta[0]))
                    along = [(Fraction(0), a)]
                    for vi in required:
                        q = exact[vi]
                        if delta[0]*(q[1]-pa[1]) == delta[1]*(q[0]-pa[0]):
                            t = (q[axis]-pa[axis])/delta[axis]
                            if 0 < t < 1:
                                along.append((t, coords[vi]))
                    noded.extend(p for _, p in sorted(along))
                rings.append(noded)
            domain = Polygon(rings[0], rings[1:])
            if not domain.is_valid:
                return triangles.tolist(), list(labels)
            for poly in shapely.constrained_delaunay_triangles(domain).geoms:
                corners = list(poly.exterior.coords)[:-1]
                if any(p not in lookup for p in corners):
                    return triangles.tolist(), list(labels)
                tri = [lookup[p] for p in corners]
                area = _exact_area([exact[vi] for vi in tri])
                if not area or not domain.covers(poly):
                    return triangles.tolist(), list(labels)
                if area*sign < 0:
                    tri.reverse()
                output.append(tri)
                new_labels.append(label)
    if len(output) >= len(triangles):
        return triangles.tolist(), list(labels)
    out_counts = _edge_counts(output)
    if any((edge in forbidden_edges or edge in reserved_edges) and edge not in owned_edges
           for edge, count in out_counts.items() if count == 2):
        return triangles.tolist(), list(labels)
    new_label_areas = defaultdict(Fraction)
    for tri, label in zip(output, new_labels):
        new_label_areas[label] += _exact_area([exact[vi] for vi in tri])
    new_area = sum(new_label_areas.values())
    if (new_label_areas != label_areas or new_area != old_area or set(out_counts.values()) - {1, 2}
            or {edge for edge, count in out_counts.items() if count == 1} != boundary):
        return triangles.tolist(), list(labels)
    return output, new_labels


def _register_zero_cells(pool, verts, triangles):
    collapsed = []
    parents = {}

    def root(edge):
        parents.setdefault(edge, edge)
        while parents[edge] != edge:
            parents[edge] = parents[parents[edge]]
            edge = parents[edge]
        return edge

    for tri in triangles:
        points = verts[tri]
        lengths = [np.linalg.norm(points[(i+1)%3]-points[i]) for i in range(3)]
        i = int(np.argmax(lengths))
        a,b,m = [int(tri[(i+j)%3]) for j in range(3)]
        a,b = sorted((a,b))
        axis = int(np.argmax(abs(verts[b]-verts[a])))
        t = ((Fraction(float(verts[m,axis]))-Fraction(float(verts[a,axis]))) /
             (Fraction(float(verts[b,axis]))-Fraction(float(verts[a,axis]))))
        if not 0 < t < 1:
            raise ValueError("Zero-area shell cell cannot be split without moving vertices")
        collapsed.append((a,b,m,t))
        for edge in (tuple(sorted((a,m))), tuple(sorted((m,b)))):
            parents[root(edge)] = root((a,b))
    groups = defaultdict(list)
    for cell in collapsed:
        groups[root(cell[:2])].append(cell)
    for cells in groups.values():
        ids = {vi for a,b,m,_ in cells for vi in (a,b,m)}
        coordinates = {tuple(verts[vi]) for vi in ids}
        if len(coordinates) != len(ids):
            # These zero-area separators carry distinct original pinch vertices.
            pool.retained_zero_cells.update(tuple(sorted((a,b,m))) for a,b,m,_ in cells)
            continue
        for a,b,m,t in cells:
            pool.edge_splits[(a,b)][t] = m
            pool.collapsed_edges.append((a,b,m,t))

def _propagate_edge_hierarchy(pool, original_count):
    def root(vi):
        while vi in pool.aliases:
            vi = pool.aliases[vi]
        return vi

    def install(a,b,t,vi):
        if a>b:
            a,b,t = b,a,1-t
        if not 0<t<1:
            return False
        splits = pool.edge_splits[(a,b)]
        vi = root(vi)
        if t in splits:
            old = root(splits[t])
            if old != vi:
                keep,drop = sorted((old,vi))
                if drop < original_count:
                    raise ValueError("Distinct original vertices occupy one indexed edge parameter")
                pool.aliases[drop] = keep
            return False
        splits[t] = vi
        return True

    changed = True
    while changed:
        changed = False
        for a,b,m,s in pool.collapsed_edges:
            for t,vi in list(pool.edge_splits[(a,b)].items()):
                if t<s:
                    changed |= install(a,m,t/s,vi)
                elif t>s:
                    changed |= install(m,b,(t-s)/(1-s),vi)
            for lo,hi,start,end in ((a,m,Fraction(0),s),(m,b,s,Fraction(1))):
                for t,vi in list(pool.edge_splits[tuple(sorted((lo,hi)))].items()):
                    if lo>hi:
                        t=1-t
                    changed |= install(a,b,start+t*(end-start),vi)
    for splits in pool.edge_splits.values():
        for t,vi in splits.items():
            splits[t]=root(vi)


def _collapse_zero_length_new_edges(pool, triangles, labels, original_count):
    triangles = np.asarray(triangles, dtype=np.int64)
    labels = np.asarray(labels)
    while True:
        neighbors = defaultdict(set)
        link_edges = defaultdict(set)
        edge_faces = defaultdict(list)
        for fi, tri in enumerate(triangles):
            for k, vi in enumerate(tri):
                link_edges[int(vi)].add(tuple(sorted((int(tri[(k+1)%3]), int(tri[(k+2)%3])))))
            for a,b in zip(tri,np.roll(tri,-1)):
                a,b = int(a),int(b)
                neighbors[a].add(b);neighbors[b].add(a)
                edge_faces[tuple(sorted((a,b)))].append(fi)
        replacements = {}
        blocked = set()
        for (a,b), incident in edge_faces.items():
            if b < original_count or not np.array_equal(pool.points[a],pool.points[b]):
                continue
            opposite = {int(v) for fi in incident for v in triangles[fi] if v not in (a,b)}
            if (len(incident) != 2 or neighbors[a].intersection(neighbors[b]) != opposite
                    or link_edges[a].intersection(link_edges[b])):
                continue
            support = {a,b} | neighbors[a] | neighbors[b]
            if support & blocked:
                continue
            replacements[b] = a
            blocked.update(support)
        if not replacements:
            return triangles.tolist(),labels.tolist()
        remap = np.arange(len(pool.points))
        for drop,keep in replacements.items():
            remap[drop] = keep
        triangles = remap[triangles]
        keep = ((triangles[:,0] != triangles[:,1]) & (triangles[:,1] != triangles[:,2])
                & (triangles[:,2] != triangles[:,0]))
        triangles,labels = triangles[keep],labels[keep]


def _retire_redundant_zero_cells(vertices, triangles, labels):
    triangles = np.asarray(triangles,dtype=np.int64).reshape(-1,3)
    labels = np.asarray(labels)
    vertices = np.asarray(vertices,dtype=float)
    edges = np.stack((triangles[:,[0,1]],triangles[:,[1,2]],triangles[:,[2,0]]),axis=1).reshape(-1,2)
    _, inverse, counts = np.unique(np.sort(edges,axis=1),axis=0,return_inverse=True,return_counts=True)
    forward = edges[:,0] < edges[:,1]
    forward_counts = np.bincount(inverse,weights=forward,minlength=len(counts)).astype(np.int64)
    edge_ids = inverse.reshape(-1,3)
    directions = forward.reshape(-1,3)
    candidates = np.flatnonzero(np.all(np.sort(counts[edge_ids],axis=1) == [1,3,3],axis=1))
    keep = np.ones(len(triangles),dtype=bool)
    for fi in candidates:
        ids = edge_ids[fi]
        if sorted(counts[ids]) != [1,3,3] or len(set(triangles[fi])) != 3:
            continue
        k = int(np.flatnonzero(counts[ids] == 1)[0])
        a,b,m = [vertices[triangles[fi,(k+j)%3]] for j in range(3)]
        pa,pb,pm = [[Fraction(float(x)) for x in point] for point in (a,b,m)]
        delta = [y-x for x,y in zip(pa,pb)]
        offset = [y-x for x,y in zip(pa,pm)]
        cross = [delta[1]*offset[2]-delta[2]*offset[1],
                 delta[2]*offset[0]-delta[0]*offset[2],
                 delta[0]*offset[1]-delta[1]*offset[0]]
        if any(cross) or not any(delta):
            continue
        axis = max(range(3),key=lambda i:abs(delta[i]))
        if not 0 < offset[axis]/delta[axis] < 1:
            continue
        paired = counts[ids] == 3
        if np.any((forward_counts[ids]-directions[fi])[paired] != 1):
            continue
        # The finite neighbors already pair along both short edges; only this zero cell owns the long edge.
        keep[fi] = False
        counts[ids] -= 1
        forward_counts[ids] -= directions[fi]
    return triangles[keep].tolist(),labels[keep].tolist(),int(np.count_nonzero(~keep))


def subdivide_shell(verts, triangles, source_verts, source_triangles, source_mats, source_uvs,
                    *, overlap_policy="largest"):
    """Return a conformal shell triangulation and the source chart of each triangle."""
    if overlap_policy not in ("largest", "error"):
        raise ValueError("overlap_policy must be largest or error")
    verts = np.asarray(verts, dtype=float)
    source_verts = np.asarray(source_verts, dtype=float)
    verts, triangles, zero_cell_stats = prepare_zero_cell_edges(verts, triangles)
    planes = []
    plane_keys = defaultdict(list)
    plane_bins = defaultdict(list)

    def find_plane(key, normal, points):
        for candidate in plane_keys.get(key, ()):
            if (np.linalg.norm(candidate["normal"] - normal) <= _EPS
                    and np.max(abs((points - candidate["origin"]) @ candidate["normal"])) <= _EPS):
                return candidate
        cell = tuple(np.floor(np.r_[normal, points[0] @ normal] / _EPS).astype(np.int64))
        candidates = []
        for offset in product((-1, 0, 1), repeat=4):
            bucket = (*[a + b for a, b in zip(cell, offset)], key[-1])
            candidates.extend(plane_bins.get(bucket, ()))
        for candidate in candidates:
            if (np.linalg.norm(candidate["normal"] - normal) <= _EPS
                    and np.max(abs((points - candidate["origin"]) @ candidate["normal"])) <= _EPS):
                return candidate
        return None

    triangles = np.asarray(triangles, dtype=np.int64)
    face_planes = []
    degenerate_shell = 0
    degenerate_indices = []
    for fi, tri in enumerate(triangles):
        points = verts[tri]
        try:
            key, normal, distance = _plane(points)
        except ValueError:
            degenerate_shell += 1
            degenerate_indices.append(fi)
            face_planes.append(None)
            continue
        plane = find_plane(key, normal, points)
        if plane is None:
            u, v = plane_basis(normal)
            plane = {"normal": normal, "origin": normal * distance,
                           "u": u, "v": v, "shell": [], "charts": {},
                           "outward": normal if key[-1] else -normal}
            planes.append(plane)
            plane_keys[key].append(plane)
            cell = tuple(np.floor(np.r_[normal, distance] / _EPS).astype(np.int64))
            plane_bins[(*cell, key[-1])].append(plane)
        xy = np.column_stack((points @ plane["u"], points @ plane["v"]))
        plane["shell"].append(Polygon(xy))
        face_planes.append(plane)

    chart_verts = source_verts
    if source_verts.shape == verts.shape and np.array_equal(source_triangles, triangles):
        translation = verts[0] - source_verts[0]
        roundoff = np.spacing(max(1., float(np.max(abs(verts))))) * 2
        if np.linalg.norm(translation) <= _EPS and np.max(abs(source_verts + translation - verts)) <= roundoff:
            chart_verts = verts
    degenerate_source = 0
    _DRIFT_BIN = 4e-3
    _coarse_plane_bins = None

    def _ensure_coarse_plane_bins():
        nonlocal _coarse_plane_bins
        if _coarse_plane_bins is not None:
            return _coarse_plane_bins
        bounds = {}
        for tri in triangles:
            s_pts = verts[tri]
            try:
                s_key, s_norm, _ = _plane(s_pts)
            except ValueError:
                continue
            s_plane = find_plane(s_key, s_norm, s_pts)
            if s_plane is None:
                continue
            pid = id(s_plane)
            if pid not in bounds:
                u = s_plane["u"] if "u" in s_plane else plane_basis(s_plane["normal"])[0]
                v = s_plane["v"] if "v" in s_plane else plane_basis(s_plane["normal"])[1]
                outward = s_norm if s_key[-1] else -s_norm
                rel = s_pts - s_plane["origin"]
                pu = rel @ u
                pv = rel @ v
                bounds[pid] = [
                    s_plane,
                    float(outward[0]), float(outward[1]), float(outward[2]),
                    float(s_plane["normal"][0]), float(s_plane["normal"][1]), float(s_plane["normal"][2]),
                    float(s_plane["origin"] @ s_plane["normal"]),
                    u, v,
                    float(pu.min()), float(pu.max()),
                    float(pv.min()), float(pv.max()),
                    float(s_plane["origin"] @ outward),
                ]
            else:
                entry = bounds[pid]
                rel = s_pts - s_plane["origin"]
                pu = rel @ entry[8]
                pv = rel @ entry[9]
                u0, u1 = float(pu.min()), float(pu.max())
                v0, v1 = float(pv.min()), float(pv.max())
                if u0 < entry[10]:
                    entry[10] = u0
                if u1 > entry[11]:
                    entry[11] = u1
                if v0 < entry[12]:
                    entry[12] = v0
                if v1 > entry[13]:
                    entry[13] = v1
        bins = defaultdict(list)
        for entry in bounds.values():
            bucket = (
                int(entry[1] // _DRIFT_BIN),
                int(entry[2] // _DRIFT_BIN),
                int(entry[3] // _DRIFT_BIN),
                int(entry[14] // _DRIFT_BIN),
            )
            bins[bucket].append(entry)
        _coarse_plane_bins = bins
        return _coarse_plane_bins

    def find_matching_planes(key, normal, points):
        matched = []
        seen = set()
        exact = find_plane(key, normal, points)
        if exact is not None:
            matched.append(exact)
            seen.add(id(exact))
        bins = _ensure_coarse_plane_bins()
        src_outward = normal if key[-1] else -normal
        sx, sy, sz = float(src_outward[0]), float(src_outward[1]), float(src_outward[2])
        p0x, p0y, p0z = float(points[0, 0]), float(points[0, 1]), float(points[0, 2])
        src_d = float(points[0] @ src_outward)
        cell = (
            int(sx // _DRIFT_BIN),
            int(sy // _DRIFT_BIN),
            int(sz // _DRIFT_BIN),
            int(src_d // _DRIFT_BIN),
        )
        tol_norm = 1e-4
        tol_dist = 2e-5
        tol_uv = 1e-4
        min_dot = 1.0 - 0.5 * tol_norm * tol_norm
        for offset in product((-1, 0, 1), repeat=4):
            bucket = (
                cell[0] + offset[0],
                cell[1] + offset[1],
                cell[2] + offset[2],
                cell[3] + offset[3],
            )
            for entry in bins.get(bucket, ()):
                cand = entry[0]
                pid = id(cand)
                if pid in seen:
                    continue
                dot = entry[1] * sx + entry[2] * sy + entry[3] * sz
                if dot <= 0.0 or dot < min_dot:
                    continue
                if abs(entry[4] * p0x + entry[5] * p0y + entry[6] * p0z - entry[7]) > tol_dist:
                    continue
                dist = float(np.max(np.abs((points - cand["origin"]) @ cand["normal"])))
                if dist > tol_dist:
                    continue
                rel = points - cand["origin"]
                pu = rel @ entry[8]
                pv = rel @ entry[9]
                if float(pu.max()) < entry[10] - tol_uv or float(pu.min()) > entry[11] + tol_uv:
                    continue
                if float(pv.max()) < entry[12] - tol_uv or float(pv.min()) > entry[13] + tol_uv:
                    continue
                ndiff = float(np.linalg.norm((entry[1], entry[2], entry[3]) - src_outward))
                if ndiff > tol_norm:
                    continue
                seen.add(pid)
                matched.append(cand)
        return matched

    for si, tri in enumerate(source_triangles):
        points = source_verts[tri]
        try:
            key, normal, _ = _plane(points)
        except ValueError:
            degenerate_source += 1
            continue
        matched_planes = find_matching_planes(key, normal, points)
        if not matched_planes:
            continue
        uv = source_uvs[si]
        footprint = chart_verts[tri]
        valid_chart = False
        for plane in matched_planes:
            xy = np.column_stack((points @ plane["u"], points @ plane["v"]))
            polygon = Polygon(xy)
            if polygon.area == 0:
                continue
            valid_chart = True
            coeff = None
            if uv is not None:
                values = np.asarray(uv, dtype=float)
                try:
                    gradient = np.linalg.solve(xy[1:] - xy[0], values[1:] - values[0])
                except np.linalg.LinAlgError as exc:
                    raise ValueError(f"Source chart {si} has a singular local UV map") from exc
                coeff = np.vstack((gradient, values[0] - xy[0] @ gradient))
            chart_key = (int(source_mats[si]), None if coeff is None else tuple(np.round(coeff.ravel(), 9)))
            chart = plane["charts"].setdefault(chart_key, {"source": si, "polys": []})
            chart["polys"].append(Polygon(np.column_stack((footprint @ plane["u"], footprint @ plane["v"]))))
        if not valid_chart:
            degenerate_source += 1

    pool = _VertexPool(verts)
    _register_zero_cells(pool, verts, triangles[degenerate_indices])
    patches = _topological_patches(verts, triangles, face_planes)
    overlap_area = 0.0
    region_count = skipped = 0
    for plane in planes:
        plane["chart_regions"] = [(key, chart, unary_union(chart["polys"]).simplify(0))
                                  for key, chart in plane["charts"].items()]
        plane["chart_regions"].sort(key=lambda item: (-item[2].area, repr(item[0])))
        chart_polys, exact_charts = [], []
        for _, chart, region in plane["chart_regions"]:
            for polygon in _polygons(region):
                ring = [tuple(Fraction(float(x)) for x in p)
                        for p in list(polygon.exterior.coords)[:-1]]
                sign = 1 if _exact_area(ring) > 0 else -1
                convex = not polygon.interiors and all(
                    _exact_area([ring[k-1], ring[k], ring[(k+1) % len(ring)]])*sign >= 0
                    for k in range(len(ring)))
                pieces = [polygon] if convex else shapely.constrained_delaunay_triangles(polygon).geoms
                for piece in pieces:
                    chart_polys.append(piece)
                    exact_charts.append(([
                        tuple(Fraction(float(x)) for x in p)
                        for p in list(piece.exterior.coords)[:-1]], chart["source"]))
        plane["triangle_tree"] = shapely.STRtree(chart_polys)
        plane["exact_charts"] = exact_charts
    for patch in patches:
        plane = patch["plane"]
        pp = verts[patch["triangles"]]
        xy = np.stack((pp @ plane["u"], pp @ plane["v"]), axis=-1)
        polygons = [Polygon(p) for p in xy]
        shell = unary_union([p for p in polygons if p.area > 0])
        degenerate = any(p.area == 0 for p in polygons)
        covered = Polygon()
        regions = []
        for _, chart, chart_region in plane["chart_regions"]:
            region = unary_union(_polygons(shell.intersection(chart_region)))
            if region.is_empty:
                continue
            overlap = region.intersection(covered).area
            if overlap_policy == "error" and overlap > max(1e-12, shell.area * 1e-12):
                raise ValueError("Overlapping material/UV charts require an owner-selected winner")
            overlap_area += overlap
            region = region.difference(covered)
            covered = covered.union(region)
            regions.extend((polygon, chart["source"]) for polygon in _polygons(region) if polygon.area > 0)
        sliver_tol = min(1e-11, shell.area * 1e-9) if regions else 0.0
        regions.extend(
            (polygon, -1)
            for polygon in _polygons(shell.difference(covered))
            if polygon.area > sliver_tol
        )
        region_count += len(regions)
        unique_labels = {label for _, label in regions}
        if len(unique_labels) == 1 and not degenerate:
            patch["uniform"] = next(iter(unique_labels))
            skipped += 1
            continue
        _exact_cells(patch, pool, verts)

    _propagate_edge_hierarchy(pool, len(verts))
    output, labels = [], []
    retriangulated_removed = 0
    reserved_edges = set(_edge_counts(triangles))
    global_edge_counts = Counter()
    staged_patches = []
    for patch in patches:
        if "uniform" in patch:
            tt, ll = _split_original_triangles(pool, patch["triangles"], patch["uniform"])
        else:
            tt, ll = _triangulate_cells(patch, pool)
        patch_ec = _edge_counts(tt)
        reserved_edges.update(patch_ec)
        global_edge_counts.update(patch_ec)
        staged_patches.append((patch, tt, ll, patch_ec))
    for patch, tt, ll, patch_ec in staged_patches:
        previous_count = len(tt)
        owned = (
            {edge for edge, count in patch_ec.items() if count == 2 and global_edge_counts[edge] == 2}
            | {
                edge
                for edge, count in _edge_counts(patch["triangles"]).items()
                if count == 2 and global_edge_counts[edge] == 0
            }
        )
        tt, ll = _minimal_chart_triangles(patch, pool, tt, ll,
                                         forbidden_edges=reserved_edges, owned_edges=owned)
        reserved_edges.update(_edge_counts(tt))
        retriangulated_removed += previous_count - len(tt)
        output.extend(tt)
        labels.extend(ll)

    if pool.aliases:
        remap = np.arange(len(pool.points))
        for vi in pool.aliases:
            target = vi
            while target in pool.aliases:
                target = pool.aliases[target]
            remap[vi] = target
        output = remap[np.asarray(output)].tolist()
    output, labels = _collapse_zero_length_new_edges(pool, output, labels, len(verts))
    output, labels = _refine_long_slivers(pool, output, labels)
    output, labels, redundant_zero_cells = _retire_redundant_zero_cells(pool.points, output, labels)
    vv, output, labels, contact_stats = split_geometric_tjunctions(pool.points, output, labels)
    if set(_edge_counts(output).values()) != {2}:
        raise ValueError("Planar subdivision changed closed-shell edge incidence")
    tt = np.asarray(output, dtype=np.int64).reshape(-1, 3)
    pp = vv[tt]
    lengths = np.linalg.norm(pp - np.roll(pp, -1, axis=1), axis=2)
    areas = np.linalg.norm(np.cross(pp[:, 1] - pp[:, 0], pp[:, 2] - pp[:, 0]), axis=1) / 2
    quality = 4 * np.pi * areas / lengths.sum(axis=1) ** 2
    remaining_slivers = int(np.count_nonzero((lengths.max(axis=1) > .5 + _EPS) & (quality < .055)))
    return vv, tt, np.asarray(labels), {
        "supporting_planes": len(planes), "planar_regions": region_count,
        "degenerate_shell_triangles": degenerate_shell,
        "retained_pinch_zero_cells": len(pool.retained_zero_cells),
        "redundant_zero_cells_retired": redundant_zero_cells,
        "degenerate_source_triangles": degenerate_source,
        "overlap_area_resolved": overlap_area,
        "long_slivers_remaining": remaining_slivers,
        "mixed_tris_found": 0, "patches_imprinted": len(patches) - skipped, "patches_skipped": skipped,
        "topological_patches": len(patches),
        "chart_retriangulation_removed": retriangulated_removed,
        "merged_chart_cutters": sum(len(p["exact_charts"]) for p in planes),
        **contact_stats,
        **zero_cell_stats,
    }
