"""Coplanar material/affine-UV subdivision without changing a solid's boundary."""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import product

import numpy as np
import shapely
from scipy.spatial import cKDTree
from shapely.geometry import Polygon
from shapely.ops import unary_union

from engine.topo.planes import plane_basis

_EPS = 1e-9


def _plane(points):
    normal = np.cross(points[1] - points[0], points[2] - points[0])
    length = np.linalg.norm(normal)
    if length <= 1e-14:
        raise ValueError("Degenerate supporting plane")
    normal /= length
    if normal[np.argmax(np.round(abs(normal), 8))] < 0:
        normal = -normal
    distance = float(points[0] @ normal)
    outward = np.cross(points[1] - points[0], points[2] - points[0])
    key = (*np.round(np.r_[normal, distance], 9), bool(outward @ normal >= 0))
    return key, normal, distance


def _polygons(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    return [p for g in geometry.geoms for p in _polygons(g)]


class _VertexPool:
    def __init__(self, original):
        self.points = []
        self.bins = defaultdict(list)
        for point in original:
            self.add(point)

    def add(self, point):
        point = np.asarray(point, dtype=float)
        cell = tuple(np.floor(point / _EPS).astype(np.int64))
        for offset in product((-1, 0, 1), repeat=3):
            for index in self.bins.get(tuple(a + b for a, b in zip(cell, offset)), ()):
                if np.linalg.norm(self.points[index] - point) <= _EPS:
                    return index
        index = len(self.points)
        self.points.append(point.copy())
        self.bins[cell].append(index)
        return index


def _edge_counts(triangles):
    return Counter(tuple(sorted((int(a), int(b)))) for t in triangles
                   for a, b in zip(t, np.roll(t, -1)))


def _refine_long_slivers(pool, triangles, labels, *, max_passes=64):
    # Split each shared edge once; red/green templates avoid order-dependent fans.
    triangles = [list(t) for t in triangles]
    labels = list(labels)
    for _ in range(max_passes):
        splits = {}
        for tri in triangles:
            pp = np.asarray([pool.points[i] for i in tri])
            lengths = np.linalg.norm(pp - np.roll(pp, -1, axis=0), axis=1)
            area = np.linalg.norm(np.cross(pp[1] - pp[0], pp[2] - pp[0])) / 2
            quality = 4 * np.pi * area / lengths.sum() ** 2
            if lengths.max() > .5 + _EPS and quality < .055:
                for i in np.flatnonzero(lengths > .5 + _EPS):
                    a, b = tri[i], tri[(i + 1) % 3]
                    edge = tuple(sorted((a, b)))
                    middle = pool.add((pool.points[a] + pool.points[b]) / 2)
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


def subdivide_shell(verts, triangles, source_verts, source_triangles, source_mats, source_uvs,
                    *, overlap_policy="largest"):
    """Return a conformal shell triangulation and the source chart of each triangle."""
    if overlap_policy not in ("largest", "error"):
        raise ValueError("overlap_policy must be largest or error")
    verts = np.asarray(verts, dtype=float)
    source_verts = np.asarray(source_verts, dtype=float)
    planes = {}
    plane_bins = defaultdict(list)

    def find_plane(key, normal, points):
        if key in planes:
            return planes[key]
        cell = tuple(np.floor(normal / _EPS).astype(np.int64))
        for offset in product((-1, 0, 1), repeat=3):
            bucket = (*[a + b for a, b in zip(cell, offset)], key[-1])
            for candidate in plane_bins.get(bucket, ()):
                if (np.linalg.norm(candidate["normal"] - normal) <= _EPS
                        and np.max(abs((points - candidate["origin"]) @ candidate["normal"])) <= _EPS):
                    return candidate
        return None

    for tri in triangles:
        points = verts[tri]
        key, normal, distance = _plane(points)
        plane = find_plane(key, normal, points)
        if plane is None:
            u, v = plane_basis(normal)
            planes[key] = {"normal": normal, "origin": normal * distance,
                           "u": u, "v": v, "shell": [], "charts": {},
                           "outward": np.cross(points[1] - points[0], points[2] - points[0])}
            plane = planes[key]
            cell = tuple(np.floor(normal / _EPS).astype(np.int64))
            plane_bins[(*cell, key[-1])].append(plane)
        xy = np.column_stack((points @ plane["u"], points @ plane["v"]))
        plane["shell"].append(Polygon(xy))

    for si, tri in enumerate(source_triangles):
        points = source_verts[tri]
        key, normal, _ = _plane(points)
        plane = find_plane(key, normal, points)
        if plane is None:
            continue
        xy = np.column_stack((points @ plane["u"], points @ plane["v"]))
        uv = source_uvs[si]
        coeff = None if uv is None else np.linalg.solve(
            np.column_stack((xy, np.ones(3))), np.asarray(uv, dtype=float))
        chart_key = (int(source_mats[si]), None if coeff is None else tuple(np.round(coeff.ravel(), 9)))
        chart = plane["charts"].setdefault(chart_key, {"source": si, "polys": []})
        chart["polys"].append(Polygon(xy))

    pool = _VertexPool(source_verts)
    regions = []
    overlap_area = 0.0
    for plane in planes.values():
        shell = unary_union(plane["shell"])
        covered = Polygon()
        charts = [(key, chart, unary_union(chart["polys"]))
                  for key, chart in plane["charts"].items()]
        charts.sort(key=lambda item: (-item[2].area, repr(item[0])))
        for _, chart, chart_region in charts:
            region = shell.intersection(chart_region)
            if region.is_empty:
                continue
            overlap = region.intersection(covered).area
            if overlap_policy == "error" and overlap > max(1e-12, shell.area * 1e-12):
                raise ValueError("Overlapping material/UV charts require an owner-selected winner")
            overlap_area += overlap
            region = region.difference(covered)
            covered = covered.union(region)
            for polygon in _polygons(region):
                regions.append((plane, polygon.simplify(0), chart["source"]))
        for polygon in _polygons(shell.difference(covered)):
            if polygon.area > 1e-14:
                regions.append((plane, polygon.simplify(0), -1))

    rings = []
    for plane, polygon, label in regions:
        region_rings = []
        for ring in [polygon.exterior, *polygon.interiors]:
            region_rings.append([pool.add(plane["origin"] + x * plane["u"] + y * plane["v"])
                                 for x, y in list(ring.coords)[:-1]])
        rings.append(region_rings)

    # Node every region boundary against all other region endpoints before CDT.
    boundary_ids = sorted({i for region in rings for ring in region for i in ring})
    boundary_points = np.asarray([pool.points[i] for i in boundary_ids])
    tree = cKDTree(boundary_points)
    output, labels = [], []
    for (plane, polygon, label), region_rings in zip(regions, rings):
        xy_rings = []
        for ring in region_rings:
            chain = []
            for a, b in zip(ring, ring[1:] + ring[:1]):
                pa, pb = pool.points[a], pool.points[b]
                delta = pb - pa
                length2 = float(delta @ delta)
                candidates = tree.query_ball_point((pa + pb) / 2, np.sqrt(length2) / 2 + _EPS)
                along = [(0., a)]
                for candidate in candidates:
                    index = boundary_ids[candidate]
                    if index in (a, b):
                        continue
                    point = pool.points[index]
                    fraction = float((point - pa) @ delta) / length2
                    if 0 < fraction < 1 and np.linalg.norm(point - pa - fraction * delta) <= _EPS:
                        along.append((fraction, index))
                chain.extend(index for _, index in sorted(along))
            pp = np.asarray([pool.points[i] for i in chain])
            xy_rings.append(np.column_stack((pp @ plane["u"], pp @ plane["v"])))
        domain = Polygon(xy_rings[0], xy_rings[1:])
        for part in shapely.constrained_delaunay_triangles(domain).geoms:
            coords = np.asarray(part.exterior.coords)[:3]
            tri = [pool.add(plane["origin"] + x * plane["u"] + y * plane["v"]) for x, y in coords]
            pp = np.asarray([pool.points[i] for i in tri])
            # Use the shell winding; canonical plane normals are only lookup keys.
            if np.dot(np.cross(pp[1] - pp[0], pp[2] - pp[0]), plane["outward"]) < 0:
                tri.reverse()
            output.append(tri)
            labels.append(label)

    output, labels = _refine_long_slivers(pool, output, labels)
    if set(_edge_counts(output).values()) != {2}:
        raise ValueError("Planar subdivision changed closed-shell edge incidence")
    used, inverse = np.unique(np.asarray(output), return_inverse=True)
    vv = np.asarray(pool.points)[used]
    tt = inverse.reshape(-1, 3)
    pp = vv[tt]
    lengths = np.linalg.norm(pp - np.roll(pp, -1, axis=1), axis=2)
    areas = np.linalg.norm(np.cross(pp[:, 1] - pp[:, 0], pp[:, 2] - pp[:, 0]), axis=1) / 2
    quality = 4 * np.pi * areas / lengths.sum(axis=1) ** 2
    remaining_slivers = int(np.count_nonzero((lengths.max(axis=1) > .5 + _EPS) & (quality < .055)))
    return vv, tt, np.asarray(labels), {
        "supporting_planes": len(planes), "planar_regions": len(regions),
        "overlap_area_resolved": overlap_area,
        "long_slivers_remaining": remaining_slivers,
        "mixed_tris_found": 0, "patches_imprinted": len(planes), "patches_skipped": 0,
    }
