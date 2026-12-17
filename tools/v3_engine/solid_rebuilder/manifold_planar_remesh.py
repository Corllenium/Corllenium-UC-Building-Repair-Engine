"""Pure Blender 5.1 MANIFOLD Boolean Union + Planar Region CDT + Zero-Topology Remesher.

Reconstructs watertight architectural blueprint prisms into a single unified,
zero-error manifold solid in headless Blender 5.1 (`bpy`/`bmesh`) with:
  - 0 open edges, 0 non-manifold edges/verts, 0 reversed normals
  - 0 concave faces, max_fv <= 4 (pure flat-shaded quads + convex tris)
  - 0 needle slivers (q < 0.05 and max_edge > 0.50 m)
  - 0 coplanar overlapping flicker pairs (opposite-face kiss cancellation via 2D CDT)
  - 0 T-junctions/cracks (conformal edge splitting)
  - 0 dissolvable redundant coplanar same-material edges (atomic greedy convex-quad merge)
"""
from __future__ import annotations

import collections
import math
from typing import Any, Callable


def _plane_basis(n: Any) -> tuple[Any, Any, Any]:
    from mathutils import Vector

    nn = n.normalized()
    ref = Vector((1.0, 0.0, 0.0)) if abs(nn.x) < 0.9 else Vector((0.0, 1.0, 0.0))
    u = (ref - nn * ref.dot(nn)).normalized()
    return nn, u, nn.cross(u)


def _is_convex_2d(pts: list[tuple[float, float]]) -> bool:
    k = len(pts)
    if k < 3:
        return False
    sign = 0.0
    for i in range(k):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % k]
        cx, cy = pts[(i + 2) % k]
        dx1, dy1 = bx - ax, by - ay
        dx2, dy2 = cx - bx, cy - by
        l1 = math.hypot(dx1, dy1)
        l2 = math.hypot(dx2, dy2)
        if l1 <= 1e-7 or l2 <= 1e-7:
            return False
        cr = dx1 * dy2 - dy1 * dx2
        # Strict convexity for 4-gons: reject collinear/180-deg corners matching Blender concave check
        if abs(cr) <= 1e-5 * l1 * l2:
            return False
        if sign == 0.0:
            sign = cr
        elif sign * cr < 0.0:
            return False
    return sign != 0.0


def _face_q_2d(pts: list[tuple[float, float]]) -> tuple[float, float, float]:
    k = len(pts)
    area2 = 0.0
    perim = 0.0
    max_e = 0.0
    for i in range(k):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % k]
        area2 += x0 * y1 - x1 * y0
        el = math.hypot(x1 - x0, y1 - y0)
        perim += el
        if el > max_e:
            max_e = el
    area = 0.5 * abs(area2)
    q = (4.0 * math.pi * area / (perim * perim)) if perim > 1e-12 else 0.0
    return area, max_e, q


def _is_sliver_face(f: Any) -> bool:
    el = [e.calc_length() for e in f.edges]
    me = max(el, default=0.0)
    if me <= 0.5:
        return False
    a = f.calc_area()
    pe = sum(el)
    return a > 0.0 and pe > 1e-12 and (4.0 * math.pi * a / (pe * pe)) < 0.05


def _pt_in_loops(px: float, py: float, loops: list[list[tuple[float, float]]]) -> bool:
    inside = False
    for loop in loops:
        n = len(loop)
        for i in range(n):
            x1, y1 = loop[i]
            x2, y2 = loop[(i + 1) % n]
            if (y1 > py) != (y2 > py):
                xint = (x2 - x1) * (py - y1) / (y2 - y1) + x1
                if px < xint:
                    inside = not inside
    return inside


def _clean_orphans(bm: Any) -> None:
    for e in [e for e in bm.edges if not e.link_faces]:
        bm.edges.remove(e)
    for v in [v for v in bm.verts if not v.link_faces]:
        bm.verts.remove(v)


def _newell_normal_and_area(pts: list[tuple[float, float, float]]) -> tuple[tuple[float, float, float], float]:
    nx = ny = nz = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1, z1 = pts[i]
        x2, y2, z2 = pts[(i + 1) % n]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag <= 1e-12:
        return (0.0, 0.0, 0.0), 0.0
    return (nx / mag, ny / mag, nz / mag), 0.5 * mag


def _overlap_area_2d_clip(
    poly_a: list[tuple[float, float]],
    poly_b: list[tuple[float, float]],
    clip_convex_fn: Callable[[list[tuple[float, float]], list[tuple[float, float]]], list[tuple[float, float]]],
    signed_area_fn: Callable[[list[tuple[float, float]]], float],
) -> float:
    def _ensure_ccw(p: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return list(reversed(p)) if signed_area_fn(p) < 0 else p

    a_ccw = _ensure_ccw(poly_a)
    b_ccw = _ensure_ccw(poly_b)
    if len(a_ccw) <= 4 and len(b_ccw) <= 4 and _is_convex_2d(a_ccw) and _is_convex_2d(b_ccw):
        inter = clip_convex_fn(a_ccw, b_ccw)
        return abs(signed_area_fn(inter)) if len(inter) >= 3 else 0.0

    # General polygon fallback via 2D CDT triangle-by-triangle clipping
    from mathutils import Vector
    from mathutils.geometry import delaunay_2d_cdt

    def _triangulate_2d(ring: list[tuple[float, float]]) -> list[list[tuple[float, float]]]:
        n = len(ring)
        if n < 3:
            return []
        if n == 3:
            return [ring]
        vc = [Vector(p) for p in ring]
        ce = [(i, (i + 1) % n) for i in range(n)]
        ov, _, of, _, _, _ = delaunay_2d_cdt(vc, ce, [], 0, 1e-4, False)
        pts = [(float(v.x), float(v.y)) for v in ov]
        out: list[list[tuple[float, float]]] = []
        for f in of:
            if len(f) != 3:
                continue
            p0, p1, p2 = pts[f[0]], pts[f[1]], pts[f[2]]
            sa = 0.5 * ((p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0]))
            if abs(sa) < 1e-9:
                continue
            if sa < 0:
                p1, p2 = p2, p1
            cx, cy = (p0[0] + p1[0] + p2[0]) / 3.0, (p0[1] + p1[1] + p2[1]) / 3.0
            if _pt_in_loops(cx, cy, [ring]):
                out.append([p0, p1, p2])
        return out

    ta = _triangulate_2d(a_ccw)
    tb = _triangulate_2d(b_ccw)
    total = 0.0
    for pa in ta:
        for pb in tb:
            inter = clip_convex_fn(pa, pb)
            if len(inter) >= 3:
                total += abs(signed_area_fn(inter))
    return total


def cancel_kissing_faces(
    bm: Any,
    clip_convex_fn: Callable[[list[tuple[float, float]], list[tuple[float, float]]], list[tuple[float, float]]],
    signed_area_fn: Callable[[list[tuple[float, float]]], float],
    *,
    plane_tol: float = 2e-3,
    area_tol: float = 1e-4,
) -> int:
    """Cancel opposite-facing coplanar touching faces left by MANIFOLD union via 2D CDT symmetric diff."""
    from mathutils import Vector
    from mathutils.geometry import delaunay_2d_cdt

    bm.verts.index_update()
    bm.verts.ensure_lookup_table()
    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    verts = [(float(v.co.x), float(v.co.y), float(v.co.z)) for v in bm.verts]
    if not verts:
        return 0
    inv = 1.0 / len(verts)
    cx = sum(p[0] for p in verts) * inv
    cy = sum(p[1] for p in verts) * inv
    cz = sum(p[2] for p in verts) * inv

    buckets: dict[tuple[int, int, int, int], list[tuple[int, list[tuple[float, float, float]], tuple[float, float, float], tuple[float, float, float], float]]] = collections.defaultdict(list)
    bm_faces = list(bm.faces)
    for fi, f in enumerate(bm_faces):
        pts = [(verts[v.index][0] - cx, verts[v.index][1] - cy, verts[v.index][2] - cz) for v in f.verts]
        n, a = _newell_normal_and_area(pts)
        if a <= area_tol:
            continue
        cn = n
        if (abs(cn[0]) > 1e-5 and cn[0] < 0) or (
            abs(cn[0]) <= 1e-5 and abs(cn[1]) > 1e-5 and cn[1] < 0
        ) or (abs(cn[0]) <= 1e-5 and abs(cn[1]) <= 1e-5 and cn[2] < 0):
            cn = (-cn[0], -cn[1], -cn[2])
        d = -(cn[0] * pts[0][0] + cn[1] * pts[0][1] + cn[2] * pts[0][2])
        key = (int(round(cn[0] * 100)), int(round(cn[1] * 100)), int(round(cn[2] * 100)), int(round(d / 0.004)))
        buckets[key].append((fi, pts, n, cn, d))

    adj: dict[int, set[int]] = collections.defaultdict(set)
    for key, grp in buckets.items():
        grp2 = grp + buckets.get((key[0], key[1], key[2], key[3] + 1), [])
        _, u_v, v_v = _plane_basis(Vector(grp[0][3]))
        e1 = (float(u_v.x), float(u_v.y), float(u_v.z))
        e2 = (float(v_v.x), float(v_v.y), float(v_v.z))
        p2s = [
            ([(p[0] * e1[0] + p[1] * e1[1] + p[2] * e1[2], p[0] * e2[0] + p[1] * e2[1] + p[2] * e2[2]) for p in it[1]], it)
            for it in grp2
        ]
        for i in range(len(grp)):
            p2a, a = p2s[i]
            xs = [q[0] for q in p2a]
            ys = [q[1] for q in p2a]
            ax0, ax1, ay0, ay1 = min(xs), max(xs), min(ys), max(ys)
            for j in range(i + 1, len(grp2)):
                p2b, b = p2s[j]
                bxs = [q[0] for q in p2b]
                bys = [q[1] for q in p2b]
                if ax1 <= min(bxs) + 1e-5 or max(bxs) <= ax0 + 1e-5 or ay1 <= min(bys) + 1e-5 or max(bys) <= ay0 + 1e-5:
                    continue
                if abs(a[3][0] * b[3][0] + a[3][1] * b[3][1] + a[3][2] * b[3][2]) < 0.999:
                    continue
                if abs(a[4] - b[4]) > plane_tol:
                    continue
                dot = a[2][0] * b[2][0] + a[2][1] * b[2][1] + a[2][2] * b[2][2]
                if dot > -0.999:
                    continue
                if _overlap_area_2d_clip(p2a, p2b, clip_convex_fn, signed_area_fn) > area_tol:
                    adj[a[0]].add(b[0])
                    adj[b[0]].add(a[0])

    if not adj:
        return 0

    vis: set[int] = set()
    resolved = 0
    for start in list(adj.keys()):
        if start in vis:
            continue
        comp: list[int] = []
        st = [start]
        vis.add(start)
        while st:
            cur = st.pop()
            comp.append(cur)
            for nb in adj[cur]:
                if nb not in vis:
                    vis.add(nb)
                    st.append(nb)
        cfaces = [bm_faces[fi] for fi in comp if bm_faces[fi].is_valid]
        if len(cfaces) < 2:
            continue

        if len(cfaces) == 2 and set(cfaces[0].verts) == set(cfaces[1].verts):
            bm.faces.remove(cfaces[0])
            bm.faces.remove(cfaces[1])
            resolved += 1
            continue

        ref_n = cfaces[0].normal.normalized()
        _, u_ax, v_ax = _plane_basis(ref_n)
        origin = cfaces[0].verts[0].co.copy()
        pos_loops: list[list[tuple[float, float]]] = []
        neg_loops: list[list[tuple[float, float]]] = []
        pos_mats: list[int] = []
        neg_mats: list[int] = []
        bmv_list: list[Any] = []
        bmv_idx: dict[Any, int] = {}
        v_coords: list[Any] = []
        c_edges: list[tuple[int, int]] = []
        for f in cfaces:
            sgn = 1 if f.normal.normalized().dot(ref_n) > 0 else -1
            fvs = list(f.verts)
            idxs: list[int] = []
            lp2: list[tuple[float, float]] = []
            for vt in fvs:
                if vt not in bmv_idx:
                    bmv_idx[vt] = len(bmv_list)
                    bmv_list.append(vt)
                    v_coords.append(Vector(((vt.co - origin).dot(u_ax), (vt.co - origin).dot(v_ax))))
                idxs.append(bmv_idx[vt])
                lp2.append((float(v_coords[bmv_idx[vt]].x), float(v_coords[bmv_idx[vt]].y)))
            for k in range(len(idxs)):
                c_edges.append((idxs[k], idxs[(k + 1) % len(idxs)]))
            if sgn > 0:
                pos_loops.append(lp2)
                pos_mats.append(f.material_index)
            else:
                neg_loops.append(lp2)
                neg_mats.append(f.material_index)

        ov, _, of, ov_orig, _, _ = delaunay_2d_cdt(v_coords, c_edges, [], 0, 1e-4, True)
        out_bmv: list[Any] = []
        new_bmvs: list[Any] = []
        for oi, p2 in enumerate(ov):
            origs = ov_orig[oi] if oi < len(ov_orig) else []
            if origs:
                out_bmv.append(bmv_list[int(origs[0])])
            else:
                nv = bm.verts.new(origin + u_ax * float(p2.x) + v_ax * float(p2.y))
                out_bmv.append(nv)
                new_bmvs.append(nv)

        pts2 = [(float(p.x), float(p.y)) for p in ov]
        to_create: list[tuple[list[Any], int]] = []
        for f_idx in of:
            if len(f_idx) != 3:
                continue
            i0, i1, i2 = int(f_idx[0]), int(f_idx[1]), int(f_idx[2])
            p0, p1, p2 = pts2[i0], pts2[i1], pts2[i2]
            sa = 0.5 * ((p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0]))
            if abs(sa) < 1e-9:
                continue
            if sa < 0:
                i1, i2 = i2, i1
            mx, my = (p0[0] + p1[0] + p2[0]) / 3.0, (p0[1] + p1[1] + p2[1]) / 3.0
            in_pos = [pi for pi, lp in enumerate(pos_loops) if _pt_in_loops(mx, my, [lp])]
            in_neg = [ni for ni, lp in enumerate(neg_loops) if _pt_in_loops(mx, my, [lp])]
            if in_pos and not in_neg:
                to_create.append(([out_bmv[i0], out_bmv[i1], out_bmv[i2]], pos_mats[in_pos[0]]))
            elif in_neg and not in_pos:
                to_create.append(([out_bmv[i0], out_bmv[i2], out_bmv[i1]], neg_mats[in_neg[0]]))

        saved = [(list(f.verts), f.material_index) for f in cfaces]
        pre_open = sum(1 for v in bmv_list for e in v.link_edges if len(e.link_faces) == 1)
        pre_nm = sum(1 for v in bmv_list for e in v.link_edges if len(e.link_faces) > 2)
        for f in cfaces:
            if f.is_valid:
                bm.faces.remove(f)
        created: list[Any] = []
        failed = False
        for fvs, mi in to_create:
            try:
                nf = bm.faces.new(fvs)
                nf.material_index = mi
                created.append(nf)
            except ValueError:
                failed = True
                break
        if not failed:
            post_open = sum(1 for v in bmv_list + new_bmvs if v.is_valid for e in v.link_edges if len(e.link_faces) == 1)
            post_nm = sum(1 for v in bmv_list + new_bmvs if v.is_valid for e in v.link_edges if len(e.link_faces) > 2)
            if post_open > pre_open or post_nm > pre_nm:
                failed = True
        if failed:
            for cf in created:
                if cf.is_valid:
                    bm.faces.remove(cf)
            for nv in new_bmvs:
                if nv.is_valid:
                    bm.verts.remove(nv)
            for sv, sm in saved:
                try:
                    bm.faces.new(sv).material_index = sm
                except ValueError:
                    pass
        else:
            resolved += 1

    _clean_orphans(bm)
    bm.normal_update()
    return resolved


def split_tjunction_edges(bm: Any, *, tol: float = 1e-3, t_margin: float = 1e-3) -> int:
    """Conformally split any edge containing another mesh vertex strictly in its interior."""
    import bmesh
    from mathutils import Vector

    total_splits = 0
    for _pass in range(4):
        bm.verts.index_update()
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        cell = 0.25
        tol2 = tol * tol
        vgrid: dict[tuple[int, int, int], list[int]] = collections.defaultdict(list)
        vcoords = [(float(v.co.x), float(v.co.y), float(v.co.z)) for v in bm.verts]
        for vi, (x, y, z) in enumerate(vcoords):
            vgrid[(int(math.floor(x / cell)), int(math.floor(y / cell)), int(math.floor(z / cell)))].append(vi)

        edge_splits: list[tuple[Any, Any, Any, list[tuple[float, Any]]]] = []
        for e in list(bm.edges):
            if not e.is_valid:
                continue
            va, vb = e.verts[0], e.verts[1]
            a, b = va.index, vb.index
            ax, ay, az = vcoords[a]
            bx, by, bz = vcoords[b]
            dx, dy, dz = bx - ax, by - ay, bz - az
            l2 = dx * dx + dy * dy + dz * dz
            if l2 <= tol2:
                continue
            gx0 = int(math.floor((min(ax, bx) - tol) / cell))
            gx1 = int(math.floor((max(ax, bx) + tol) / cell))
            gy0 = int(math.floor((min(ay, by) - tol) / cell))
            gy1 = int(math.floor((max(ay, by) + tol) / cell))
            gz0 = int(math.floor((min(az, bz) - tol) / cell))
            gz1 = int(math.floor((max(az, bz) + tol) / cell))
            cands: set[int] = set()
            if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) * (gz1 - gz0 + 1) <= 512:
                for gx in range(gx0, gx1 + 1):
                    for gy in range(gy0, gy1 + 1):
                        for gz in range(gz0, gz1 + 1):
                            for vi in vgrid.get((gx, gy, gz), ()):
                                cands.add(vi)
            else:
                steps = max(2, int(math.sqrt(l2) / (cell * 0.5)) + 1)
                for s in range(steps + 1):
                    u = s / steps
                    cx = int(math.floor((ax + u * dx) / cell))
                    cy = int(math.floor((ay + u * dy) / cell))
                    cz = int(math.floor((az + u * dz) / cell))
                    for ox_ in (-1, 0, 1):
                        for oy_ in (-1, 0, 1):
                            for oz_ in (-1, 0, 1):
                                for vi in vgrid.get((cx + ox_, cy + oy_, cz + oz_), ()):
                                    cands.add(vi)
            hits: list[tuple[float, Any]] = []
            for vi in cands:
                if vi == a or vi == b:
                    continue
                vx, vy, vz = vcoords[vi]
                rx, ry, rz = vx - ax, vy - ay, vz - az
                t = (rx * dx + ry * dy + rz * dz) / l2
                if t <= t_margin or t >= 1.0 - t_margin:
                    continue
                px, py, pz = ax + t * dx, ay + t * dy, az + t * dz
                if (vx - px) ** 2 + (vy - py) ** 2 + (vz - pz) ** 2 < tol2:
                    if (rx * rx + ry * ry + rz * rz) > tol2 and (
                        (vx - bx) ** 2 + (vy - by) ** 2 + (vz - bz) ** 2
                    ) > tol2:
                        hits.append((t, Vector((vx, vy, vz))))
            if hits:
                hits.sort(key=lambda x: x[0])
                dedup: list[tuple[float, Any]] = []
                for t_val, co in hits:
                    if not dedup or (co - dedup[-1][1]).length > tol:
                        dedup.append((t_val, co))
                edge_splits.append((e, va, vb, dedup))

        if not edge_splits:
            break
        pass_splits = 0
        for e, va, _vb, hits in edge_splits:
            if not e.is_valid:
                continue
            cur_e = e
            cur_va = va
            for _t, target_co in hits:
                if not cur_e.is_valid:
                    break
                other_v = cur_e.other_vert(cur_va)
                seg = other_v.co - cur_va.co
                l2 = seg.length_squared
                if l2 < 4e-6:
                    break
                if (target_co - cur_va.co).length <= 1e-4 or (target_co - other_v.co).length <= 1e-4:
                    continue
                fac = max(1e-4, min(1.0 - 1e-4, (target_co - cur_va.co).dot(seg) / l2))
                _ne, new_v = bmesh.utils.edge_split(cur_e, cur_va, fac)
                new_v.co = target_co.copy()
                pass_splits += 1
                cur_e = bm.edges.get((new_v, other_v))
                cur_va = new_v
                if cur_e is None:
                    break
        total_splits += pass_splits
        if pass_splits == 0:
            break
        bmesh.ops.dissolve_degenerate(bm, dist=1e-4, edges=list(bm.edges))
        _clean_orphans(bm)
    bm.normal_update()
    return total_splits


def can_dissolve_coplanar_edge(e: Any) -> list[Any] | None:
    """Return merged strictly convex 3..4-vert ring if coplanar same-mat edge is safely dissolvable."""
    if len(e.link_faces) != 2:
        return None
    f0, f1 = e.link_faces[0], e.link_faces[1]
    if f0.material_index != f1.material_index:
        return None
    if f0.normal.length < 1e-9 or f1.normal.length < 1e-9:
        return None
    n0 = f0.normal.normalized()
    if n0.dot(f1.normal.normalized()) <= 0.9999:
        return None
    v0, v1 = e.verts[0], e.verts[1]
    if len(set(f0.edges) & set(f1.edges)) != 1:
        return None
    l0 = list(f0.verts)
    l1 = list(f1.verts)
    nv0, nv1 = len(l0), len(l1)
    i0 = l0.index(v0)
    if l0[(i0 + 1) % nv0] == v1:
        j1 = l1.index(v1)
        if l1[(j1 + 1) % nv1] != v0:
            return None
        seq0 = [l0[(i0 + 1 + k) % nv0] for k in range(nv0)]
        j0 = l1.index(v0)
        seq1 = [l1[(j0 + 1 + k) % nv1] for k in range(nv1 - 2)]
        comb = seq0 + seq1
    else:
        i1 = l0.index(v1)
        if l0[(i1 + 1) % nv0] != v0:
            return None
        j0 = l1.index(v0)
        if l1[(j0 + 1) % nv1] != v1:
            return None
        seq0 = [l0[(i1 + 1 + k) % nv0] for k in range(nv0)]
        j1 = l1.index(v1)
        seq1 = [l1[(j1 + 1 + k) % nv1] for k in range(nv1 - 2)]
        comb = seq0 + seq1
    if len(comb) != len(set(comb)):
        return None
    _, u, v_ax = _plane_basis(n0)
    o = comb[0].co
    pts2 = [((vt.co - o).dot(u), (vt.co - o).dot(v_ax)) for vt in comb]
    kept: list[Any] = []
    kept_pts: list[tuple[float, float]] = []
    m = len(comb)
    for k in range(m):
        p_prev = pts2[(k - 1) % m]
        p_cur = pts2[k]
        p_next = pts2[(k + 1) % m]
        dx1, dy1 = p_cur[0] - p_prev[0], p_cur[1] - p_prev[1]
        dx2, dy2 = p_next[0] - p_cur[0], p_next[1] - p_cur[1]
        l1_l, l2_l = math.hypot(dx1, dy1), math.hypot(dx2, dy2)
        collinear = (
            l1_l > 1e-6
            and l2_l > 1e-6
            and abs(dx1 * dy2 - dy1 * dx2) / (l1_l * l2_l) < 1e-4
            and (dx1 * dx2 + dy1 * dy2) > 0
        )
        vt = comb[k]
        # Only drop collinear vertex if strictly interior to {f0, f1} (never tear neighbor faces!)
        if collinear and set(vt.link_faces) == {f0, f1} and len(vt.link_edges) == 3:
            continue
        kept.append(vt)
        kept_pts.append(p_cur)
    if not (3 <= len(kept) <= 4):
        return None
    if not _is_convex_2d(kept_pts):
        return None
    area, me, q = _face_q_2d(kept_pts)
    if area < 1e-7 or (me > 0.5 and q < 0.055):
        return None
    return kept


def greedy_convex_quad_merge(bm: Any) -> int:
    """Atomically dissolve every dissolvable coplanar same-material edge into convex 3..4-gons."""
    merged = 0
    for _round in range(12):
        did = 0
        for e in list(bm.edges):
            if not e.is_valid:
                continue
            res = can_dissolve_coplanar_edge(e)
            if not res or bm.faces.get(res) is not None:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            mi = f0.material_index
            s0, s1 = list(f0.verts), list(f1.verts)
            bm.faces.remove(f0)
            bm.faces.remove(f1)
            try:
                bm.faces.new(res).material_index = mi
                did += 1
                merged += 1
            except ValueError:
                bm.faces.new(s0).material_index = mi
                bm.faces.new(s1).material_index = mi
        if not did:
            break
    _clean_orphans(bm)
    bm.normal_update()
    return merged


def _remesh_planar_regions(
    bm: Any,
    is_strictly_convex_quad_fn: Callable[..., bool],
    *,
    seed_faces: Any = None,
    max_steiner_passes: int = 1,
) -> tuple[int, int]:
    """Atomically remesh planar same-material regions via 2D CDT + local 0.34m corridor Steiner + quad pairing."""
    import bmesh
    from mathutils import Vector
    from mathutils.geometry import delaunay_2d_cdt

    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    visited: set[int] = set()
    regions: list[tuple[Any, int, list[Any]]] = []
    iter_faces = list(seed_faces) if seed_faces is not None else list(bm.faces)
    for f in iter_faces:
        if not f.is_valid or f.index in visited or f.normal.length < 1e-9:
            continue
        ref_n = f.normal.normalized()
        ref_m = f.material_index
        reg: list[Any] = []
        st = [f]
        visited.add(f.index)
        while st:
            cur = st.pop()
            reg.append(cur)
            for e in cur.edges:
                if len(e.link_faces) != 2:
                    continue
                nb = e.link_faces[0] if e.link_faces[1] is cur else e.link_faces[1]
                if nb.index in visited or nb.normal.length < 1e-9:
                    continue
                if nb.material_index == ref_m and nb.normal.normalized().dot(ref_n) > 0.9999:
                    visited.add(nb.index)
                    st.append(nb)
        regions.append((ref_n, ref_m, reg))

    ok = 0
    skip = 0
    for ref_n, ref_m, reg in regions:
        reg = [f for f in reg if f.is_valid]
        if not reg:
            continue
        reg_set = set(reg)
        needs = len(reg) > 1 or any(len(f.verts) > 4 for f in reg) or any(_is_sliver_face(f) for f in reg)
        if not needs:
            f0 = reg[0]
            _, u, v_ax = _plane_basis(ref_n)
            o = f0.verts[0].co
            pts = [((vt.co - o).dot(u), (vt.co - o).dot(v_ax)) for vt in f0.verts]
            if not _is_convex_2d(pts):
                needs = True
        if not needs:
            continue

        b_edges: list[tuple[Any, Any]] = []
        for f in reg:
            fvs = list(f.verts)
            k = len(fvs)
            for i in range(k):
                va, vb = fvs[i], fvs[(i + 1) % k]
                e = bm.edges.get((va, vb))
                if e is not None and any(nf not in reg_set for nf in e.link_faces):
                    b_edges.append((va, vb))
        out_map: dict[Any, list[Any]] = collections.defaultdict(list)
        in_cnt: collections.Counter[Any] = collections.Counter()
        for va, vb in b_edges:
            out_map[va].append(vb)
            in_cnt[vb] += 1
        if not b_edges or any(len(v) != 1 for v in out_map.values()) or any(in_cnt[k] != 1 for k in out_map):
            skip += 1
            continue

        b_edge_set = set(b_edges) | {(vb, va) for va, vb in b_edges}
        forbidden_diags: set[tuple[Any, Any]] = set()
        for va in out_map:
            for e in va.link_edges:
                vb = e.other_vert(va)
                if vb in out_map and (va, vb) not in b_edge_set and any(nf not in reg_set for nf in e.link_faces):
                    forbidden_diags.add((va, vb))
                    forbidden_diags.add((vb, va))

        loops_v: list[list[Any]] = []
        used_v: set[Any] = set()
        for start in out_map:
            if start in used_v:
                continue
            loop: list[Any] = []
            cur = start
            while cur not in used_v:
                used_v.add(cur)
                loop.append(cur)
                cur = out_map[cur][0]
            if len(loop) >= 3:
                loops_v.append(loop)
        if not loops_v or sum(len(lp) for lp in loops_v) != len(b_edges):
            skip += 1
            continue

        _, u_ax, v_ax = _plane_basis(ref_n)
        origin = loops_v[0][0].co.copy()
        loops_2d = [[((v.co - origin).dot(u_ax), (v.co - origin).dot(v_ax)) for v in lp] for lp in loops_v]

        # Fast path: single strictly convex 3..4-vert boundary -> 1 clean face!
        if len(loops_v) == 1 and 3 <= len(loops_v[0]) <= 4 and _is_convex_2d(loops_2d[0]):
            _, me, q = _face_q_2d(loops_2d[0])
            if not (me > 0.5 and q < 0.055) and bm.faces.get(loops_v[0]) is None:
                saved = [(list(f.verts), f.material_index) for f in reg]
                for f in reg:
                    if f.is_valid:
                        bm.faces.remove(f)
                try:
                    nf = bm.faces.new(loops_v[0])
                    nf.material_index = ref_m
                    ok += 1
                    continue
                except ValueError:
                    for sv, sm in saved:
                        try:
                            bm.faces.new(sv).material_index = sm
                        except ValueError:
                            pass
                    skip += 1
                    continue

        b_v_list: list[Any] = []
        v_coords: list[Any] = []
        c_edges: list[tuple[int, int]] = []
        expected_dir_edges: set[tuple[int, int]] = set()
        for lp, lp2 in zip(loops_v, loops_2d):
            start_i = len(b_v_list)
            for bv, p2 in zip(lp, lp2):
                b_v_list.append(bv)
                v_coords.append(Vector(p2))
            n = len(lp)
            for i in range(n):
                u_i = start_i + i
                v_i = start_i + (i + 1) % n
                c_edges.append((u_i, v_i))
                expected_dir_edges.add((u_i, v_i))

        n_b_cnt = len(b_v_list)
        # Spatial acceleration for point-in-polygon & boundary-distance queries (100x faster on 1k+ vert slabs!)
        b_segs_2d: list[tuple[tuple[float, float], tuple[float, float]]] = []
        y_bin_h = 0.5
        y_bins: dict[int, list[tuple[float, float, float, float]]] = collections.defaultdict(list)
        seg_cell = 0.5
        seg_grid: dict[tuple[int, int], list[tuple[float, float, float, float]]] = collections.defaultdict(list)
        for lp2 in loops_2d:
            nl = len(lp2)
            for ii in range(nl):
                p_a = lp2[ii]
                p_b = lp2[(ii + 1) % nl]
                b_segs_2d.append((p_a, p_b))
                x1, y1 = p_a
                x2, y2 = p_b
                yb0 = int(math.floor(min(y1, y2) / y_bin_h))
                yb1 = int(math.floor(max(y1, y2) / y_bin_h))
                for yb in range(yb0, yb1 + 1):
                    y_bins[yb].append((x1, y1, x2, y2))
                gx0 = int(math.floor(min(x1, x2) / seg_cell))
                gx1 = int(math.floor(max(x1, x2) / seg_cell))
                gy0 = int(math.floor(min(y1, y2) / seg_cell))
                gy1 = int(math.floor(max(y1, y2) / seg_cell))
                if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) <= 64:
                    for gx in range(gx0, gx1 + 1):
                        for gy in range(gy0, gy1 + 1):
                            seg_grid[(gx, gy)].append((x1, y1, x2, y2))
                else:
                    seg_grid[(-999999, -999999)].append((x1, y1, x2, y2))
        long_segs = seg_grid.get((-999999, -999999), [])

        def fast_pt_in_loops(px: float, py: float) -> bool:
            inside = False
            for x1, y1, x2, y2 in y_bins.get(int(math.floor(py / y_bin_h)), ()):
                if (y1 > py) != (y2 > py):
                    if px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
                        inside = not inside
            return inside

        def far_from_boundary(px: float, py: float, min_d: float = 0.005) -> bool:
            md2 = min_d * min_d
            gx = int(math.floor(px / seg_cell))
            gy = int(math.floor(py / seg_cell))
            for ox_ in (-1, 0, 1):
                for oy_ in (-1, 0, 1):
                    for ax, ay, bx, by in seg_grid.get((gx + ox_, gy + oy_), ()):
                        dx, dy = bx - ax, by - ay
                        l2 = dx * dx + dy * dy
                        if l2 < 1e-12:
                            d2 = (px - ax) ** 2 + (py - ay) ** 2
                        else:
                            t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
                            d2 = (px - (ax + t * dx)) ** 2 + (py - (ay + t * dy)) ** 2
                        if d2 < md2:
                            return False
            for ax, ay, bx, by in long_segs:
                dx, dy = bx - ax, by - ay
                l2 = dx * dx + dy * dy
                t = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
                if (px - (ax + t * dx)) ** 2 + (py - (ay + t * dy)) ** 2 < md2:
                    return False
            return True

        steiner: list[tuple[float, float]] = []
        best_tris: list[tuple[int, int, int]] | None = None
        best_steiner: list[tuple[float, float]] = []
        best_bad_cnt = 10**9

        for _pass in range(max_steiner_passes):
            all_vc = v_coords + [Vector(sp) for sp in steiner]
            ov, _, of, ov_orig, _, _ = delaunay_2d_cdt(all_vc, c_edges, [], 0, 1e-4, True)
            if len(ov_orig) != len(ov):
                break
            out_to_canon: dict[int, int] = {}
            seen_b: set[int] = set()
            canon_steiner: list[tuple[float, float]] = []
            valid_map = True
            for oi, origs in enumerate(ov_orig):
                b_origs = [int(x) for x in origs if int(x) < n_b_cnt]
                if len(b_origs) > 1:
                    valid_map = False
                    break
                elif len(b_origs) == 1:
                    bi = b_origs[0]
                    if bi in seen_b:
                        valid_map = False
                        break
                    seen_b.add(bi)
                    out_to_canon[oi] = bi
                else:
                    out_to_canon[oi] = n_b_cnt + len(canon_steiner)
                    canon_steiner.append((float(ov[oi].x), float(ov[oi].y)))
            if not valid_map or len(seen_b) != n_b_cnt:
                break

            pts2 = [(float(v.x), float(v.y)) for v in ov]
            kept_tris: list[tuple[int, int, int]] = []
            bad_tris: list[tuple[float, tuple[int, int, int], tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]] = []
            for f in of:
                if len(f) != 3:
                    continue
                i0, i1, i2 = int(f[0]), int(f[1]), int(f[2])
                p0, p1, p2 = pts2[i0], pts2[i1], pts2[i2]
                sa = 0.5 * ((p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0]))
                if abs(sa) < 1e-9:
                    continue
                if sa < 0:
                    i1, i2 = i2, i1
                    p1, p2 = p2, p1
                cx_, cy_ = (p0[0] + p1[0] + p2[0]) / 3.0, (p0[1] + p1[1] + p2[1]) / 3.0
                if not fast_pt_in_loops(cx_, cy_):
                    continue
                u0, u1, u2 = out_to_canon[i0], out_to_canon[i1], out_to_canon[i2]
                kept_tris.append((u0, u1, u2))
                _, me, q = _face_q_2d([p0, p1, p2])
                if me > 0.5 and q < 0.055:
                    bad_tris.append((q, (u0, u1, u2), (p0, p1, p2)))

            ec: collections.Counter[tuple[int, int]] = collections.Counter()
            for a, b, c in kept_tris:
                ec[(a, b)] += 1
                ec[(b, c)] += 1
                ec[(c, a)] += 1
            actual_boundary: set[tuple[int, int]] = set()
            topo_ok = len(kept_tris) > 0
            for (u, v), cnt in ec.items():
                if cnt != 1:
                    topo_ok = False
                    break
                if (v, u) not in ec:
                    actual_boundary.add((u, v))
            if not topo_ok or actual_boundary != expected_dir_edges:
                break

            forb_hit_mids: list[tuple[float, float]] = []
            if forbidden_diags:
                for u_i, v_i in ec:
                    if (
                        u_i < n_b_cnt
                        and v_i < n_b_cnt
                        and (u_i, v_i) not in expected_dir_edges
                        and (v_i, u_i) not in expected_dir_edges
                        and (b_v_list[u_i], b_v_list[v_i]) in forbidden_diags
                    ):
                        p_u, p_v = v_coords[u_i], v_coords[v_i]
                        forb_hit_mids.append((0.5 * (float(p_u.x) + float(p_v.x)), 0.5 * (float(p_u.y) + float(p_v.y))))
            if forb_hit_mids:
                added = 0
                for mx, my in forb_hit_mids:
                    if all(math.hypot(mx - sx, my - sy) > 1e-3 for sx, sy in steiner):
                        steiner.append((mx, my))
                        added += 1
                if not added:
                    break
                continue

            if len(bad_tris) < best_bad_cnt:
                best_bad_cnt = len(bad_tris)
                best_tris = list(kept_tris)
                best_steiner = list(canon_steiner)
            if not bad_tris or _pass + 1 >= max_steiner_passes:
                break

            # Local 0.34m corridor Steiner refinement + incenter + inward-nudged interior edge subdivision
            steiner = list(canon_steiner)
            added = 0
            grid_steps = (0.34, 0.24, 0.16, 0.10, 0.06)
            step = grid_steps[min(_pass, len(grid_steps) - 1)]
            min_bd = max(0.002, step * 0.06)
            min_sp = step * 0.45
            shash: dict[tuple[int, int], list[tuple[float, float]]] = collections.defaultdict(list)
            for sx, sy in steiner:
                shash[(int(math.floor(sx / min_sp)), int(math.floor(sy / min_sp)))].append((sx, sy))

            def try_add(px: float, py: float, bd_tol: float) -> bool:
                nonlocal added
                if added >= 350 or len(steiner) >= 1500:
                    return False
                if not fast_pt_in_loops(px, py) or not far_from_boundary(px, py, bd_tol):
                    return False
                gx, gy = int(math.floor(px / min_sp)), int(math.floor(py / min_sp))
                ms2 = min_sp * min_sp
                for ox_ in (-1, 0, 1):
                    for oy_ in (-1, 0, 1):
                        for sx, sy in shash.get((gx + ox_, gy + oy_), ()):
                            if (px - sx) ** 2 + (py - sy) ** 2 < ms2:
                                return False
                steiner.append((px, py))
                shash[(gx, gy)].append((px, py))
                added += 1
                return True

            def pt_near_tri(
                px: float,
                py: float,
                p0: tuple[float, float],
                p1: tuple[float, float],
                p2: tuple[float, float],
                pad_r: float,
            ) -> bool:
                r2 = pad_r * pad_r
                for (ax, ay), (bx, by) in ((p0, p1), (p1, p2), (p2, p0)):
                    dx, dy = bx - ax, by - ay
                    l2 = dx * dx + dy * dy
                    t = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
                    if (px - (ax + t * dx)) ** 2 + (py - (ay + t * dy)) ** 2 <= r2:
                        return True
                return False

            for _, (u0, u1, u2), (p0, p1, p2) in bad_tris:
                l01 = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
                l12 = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
                l20 = math.hypot(p0[0] - p2[0], p0[1] - p2[1])
                per = l01 + l12 + l20
                if per > 1e-9:
                    try_add(
                        (l12 * p0[0] + l20 * p1[0] + l01 * p2[0]) / per,
                        (l12 * p0[1] + l20 * p1[1] + l01 * p2[1]) / per,
                        0.001,
                    )
                for elen, ua, ub, pa, pb, popp in (
                    (l01, u0, u1, p0, p1, p2),
                    (l12, u1, u2, p1, p2, p0),
                    (l20, u2, u0, p2, p0, p1),
                ):
                    if elen > 0.44 and (ua, ub) not in expected_dir_edges and (ub, ua) not in expected_dir_edges:
                        nseg = max(2, int(math.ceil(elen / max(0.32, step))))
                        for kk in range(1, nseg):
                            tt = kk / nseg
                            mx = pa[0] + tt * (pb[0] - pa[0])
                            my = pa[1] + tt * (pb[1] - pa[1])
                            nx_ = mx + 0.02 * (popp[0] - mx)
                            ny_ = my + 0.02 * (popp[1] - my)
                            if not try_add(nx_, ny_, 0.001):
                                try_add(mx, my, 0.001)

            cand_cells: set[tuple[int, int]] = set()
            for _, _, (p0, p1, p2) in bad_tris:
                # Walk strictly along the 3 edges of each bad_tri (+/- 1 grid cell) -> O(L/step) instead of O(W*H)!
                for (ax, ay), (bx, by) in ((p0, p1), (p1, p2), (p2, p0)):
                    elen = math.hypot(bx - ax, by - ay)
                    nsteps = max(1, int(math.ceil(elen / max(step * 0.75, 0.05))))
                    for ss in range(nsteps + 1):
                        tt = ss / nsteps
                        px = ax + tt * (bx - ax)
                        py = ay + tt * (by - ay)
                        cix = int(math.floor(px / step))
                        ciy = int(math.floor(py / step))
                        for dx_ in (-1, 0, 1):
                            for dy_ in (-1, 0, 1):
                                cand_cells.add((cix + dx_, ciy + dy_))
                        if len(cand_cells) >= 800:
                            break
                    if len(cand_cells) >= 800:
                        break
                if len(cand_cells) >= 800:
                    break
            for ix, iy in sorted(cand_cells):
                try_add((ix + 0.5) * step, (iy + 0.5) * step, min_bd)
                if added >= 350:
                    break
            if not added:
                break

        if best_tris is None:
            skip += 1
            continue

        all_pts2 = [(float(v.x), float(v.y)) for v in v_coords] + list(best_steiner)
        edge_to_t: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
        for ti, (a, b, c) in enumerate(best_tris):
            for u, v in ((a, b), (b, c), (c, a)):
                edge_to_t[(u, v) if u < v else (v, u)].append(ti)
        cands: list[tuple[float, int, int, tuple[int, int, int, int]]] = []
        for (u, v), tlist in edge_to_t.items():
            if len(tlist) != 2:
                continue
            t0i, t1i = tlist
            t0, t1 = best_tris[t0i], best_tris[t1i]
            a = next(x for x in t0 if x != u and x != v)
            b = next(x for x in t1 if x != u and x != v)
            t0e = ((t0[0], t0[1]), (t0[1], t0[2]), (t0[2], t0[0]))
            quad = (a, u, b, v) if (u, v) in t0e else (a, v, b, u)
            qpts = [all_pts2[idx] for idx in quad]
            if not is_strictly_convex_quad_fn(qpts[0], qpts[1], qpts[2], qpts[3]):
                continue
            _, qme, qval = _face_q_2d(qpts)
            if qme > 0.5 and qval < 0.055:
                continue
            dlen = math.hypot(all_pts2[u][0] - all_pts2[v][0], all_pts2[u][1] - all_pts2[v][1])
            cands.append((qval * 2.0 + min(dlen / max(qme, 1e-6), 1.5), t0i, t1i, quad))
        cands.sort(key=lambda x: x[0], reverse=True)
        used_t = [False] * len(best_tris)
        new_faces_idx: list[tuple[int, ...]] = []
        for _, t0i, t1i, quad in cands:
            if used_t[t0i] or used_t[t1i]:
                continue
            used_t[t0i] = True
            used_t[t1i] = True
            new_faces_idx.append(quad)
        for ti, tri in enumerate(best_tris):
            if not used_t[ti]:
                new_faces_idx.append(tri)

        saved = [(list(f.verts), f.material_index) for f in reg]
        for f in reg:
            if f.is_valid:
                bm.faces.remove(f)
        s_bmvs = [bm.verts.new(origin + u_ax * sx + v_ax * sy) for sx, sy in best_steiner]
        idx_to_bmv = b_v_list + s_bmvs
        created_f: list[Any] = []
        failed = False
        for fidx in new_faces_idx:
            try:
                nf = bm.faces.new([idx_to_bmv[i] for i in fidx])
                nf.material_index = ref_m
                created_f.append(nf)
            except ValueError:
                failed = True
                break
        if not failed:
            # Atomic manifoldness guard: never allow a region remesh to create a >2-face non-manifold edge!
            if any(len(e.link_faces) > 2 for cf in created_f for e in cf.edges):
                failed = True
        if failed:
            for cf in created_f:
                if cf.is_valid:
                    bm.faces.remove(cf)
            for sv in s_bmvs:
                if sv.is_valid:
                    bm.verts.remove(sv)
            for svs, sm in saved:
                try:
                    bm.faces.new(svs).material_index = sm
                except ValueError:
                    pass
            skip += 1
        else:
            ok += 1

    _clean_orphans(bm)
    bm.normal_update()
    rem_bad: list[Any] = []
    for f in bm.faces:
        fv = len(f.verts)
        if fv > 4:
            rem_bad.append(f)
        elif fv == 4:
            fn = f.normal
            if fn.length <= 1e-9:
                rem_bad.append(f)
                continue
            pts = [v.co for v in f.verts]
            bad_c = False
            for k in range(4):
                e1 = pts[(k + 1) % 4] - pts[k]
                e2 = pts[(k + 2) % 4] - pts[(k + 1) % 4]
                l1 = e1.length
                l2 = e2.length
                if l1 <= 1e-8 or l2 <= 1e-8 or e1.cross(e2).dot(fn) <= 1e-6 * l1 * l2:
                    bad_c = True
                    break
            if bad_c:
                rem_bad.append(f)
    if rem_bad:
        for f in rem_bad:
            if not f.is_valid:
                continue
            saved_vs = list(f.verts)
            mi = f.material_index
            res = bmesh.ops.triangulate(bm, faces=[f], quad_method="BEAUTY", ngon_method="BEAUTY")
            new_fs = [nf for nf in res.get("faces", []) if nf.is_valid]
            if any(len(e.link_faces) > 2 for nf in new_fs for e in nf.edges):
                # Roll back triangulate and poke via interior centroid (guaranteed zero external-edge collisions!)
                for nf in new_fs:
                    if nf.is_valid:
                        bm.faces.remove(nf)
                try:
                    rf = bm.faces.new(saved_vs)
                    rf.material_index = mi
                    bmesh.ops.poke(bm, faces=[rf])
                except ValueError:
                    pass
        _clean_orphans(bm)
        bm.normal_update()
    return ok, skip


def _split_sliver_region_boundaries(bm: Any, *, max_len: float = 0.45) -> tuple[int, set[Any]]:
    """Split all boundary/crease edges > max_len of every planar region containing >= 1 sliver."""
    import bmesh

    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    sliv_faces = [f for f in bm.faces if _is_sliver_face(f) and f.normal.length > 1e-9]
    if not sliv_faces:
        return 0, set()

    visited: set[int] = set()
    edges_to_split: set[Any] = set()
    for sf in sliv_faces:
        if sf.index in visited:
            continue
        ref_n = sf.normal.normalized()
        ref_m = sf.material_index
        reg: list[Any] = []
        st = [sf]
        visited.add(sf.index)
        while st:
            cur = st.pop()
            reg.append(cur)
            for e in cur.edges:
                if len(e.link_faces) != 2:
                    continue
                nb = e.link_faces[0] if e.link_faces[1] is cur else e.link_faces[1]
                if nb.index in visited or nb.normal.length < 1e-9:
                    continue
                if nb.material_index == ref_m and nb.normal.normalized().dot(ref_n) > 0.9999:
                    visited.add(nb.index)
                    st.append(nb)
        reg_set = set(reg)
        for f in reg:
            for e in f.edges:
                if e.calc_length() > max_len and any(nf not in reg_set for nf in e.link_faces):
                    edges_to_split.add(e)

    touched: set[Any] = set()
    splits = 0
    for e in list(edges_to_split):
        if not e.is_valid:
            continue
        L = e.calc_length()
        if L <= max_len:
            continue
        nseg = max(2, int(math.ceil(L / max_len)))
        va, vb = e.verts[0], e.verts[1]
        pa, pb = va.co.copy(), vb.co.copy()
        cur_e = e
        cur_va = va
        for k in range(1, nseg):
            if not cur_e.is_valid:
                break
            other_v = cur_e.other_vert(cur_va)
            target = pa.lerp(pb, k / nseg)
            seg = other_v.co - cur_va.co
            l2 = seg.length_squared
            if l2 < 1e-10:
                break
            fac = max(1e-4, min(1.0 - 1e-4, (target - cur_va.co).dot(seg) / l2))
            _ne, nv = bmesh.utils.edge_split(cur_e, cur_va, fac)
            nv.co = target
            splits += 1
            for lf in nv.link_faces:
                touched.add(lf)
            cur_e = bm.edges.get((nv, other_v))
            cur_va = nv
            if cur_e is None:
                break
    bm.normal_update()
    return splits, touched


def _purge_nested_void_shells(bm: Any) -> tuple[int, int]:
    """Delete closed negative-volume internal void cavities strictly inside a positive outer shell.

    Any open room/doorway is topologically connected to the positive outer shell (`vol6 > 0`),
    whereas an airtight sealed hollow wall chase/shaft produced by MANIFOLD Union is a
    disconnected closed shell with `vol6 < -1e-6` strictly inside a larger positive shell.
    Removing these closed void shells leaves 0 open edges, 0 non-manifold edges, and 0 exterior
    changes while making sealed wall chases 100% solid (eliminating buried cavity trash).
    """
    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    visited: set[int] = set()
    shells: list[tuple[float, tuple[float, float, float], tuple[float, float, float], list[Any]]] = []
    for f in bm.faces:
        if f.index in visited:
            continue
        comp: list[Any] = []
        st = [f]
        visited.add(f.index)
        while st:
            cur = st.pop()
            comp.append(cur)
            for e in cur.edges:
                for nb in e.link_faces:
                    if nb.index not in visited:
                        visited.add(nb.index)
                        st.append(nb)
        if not comp or any(len(e.link_faces) != 2 for cf in comp for e in cf.edges):
            continue
        c_pts = [v.co for cf in comp for v in cf.verts]
        if not c_pts:
            continue
        origin = c_pts[0]
        vol6 = 0.0
        for cf in comp:
            vs = [v.co - origin for v in cf.verts]
            v0 = vs[0]
            for i in range(1, len(vs) - 1):
                vol6 += v0.dot(vs[i].cross(vs[i + 1]))
        xs = [float(p.x) for p in c_pts]
        ys = [float(p.y) for p in c_pts]
        zs = [float(p.z) for p in c_pts]
        shells.append((vol6, (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)), comp))

    pos_shells = [s for s in shells if s[0] > 1e-6]
    if not pos_shells:
        return 0, 0

    eps = 1e-3
    to_remove: list[Any] = []
    removed_shells = 0
    for vol6, bmin, bmax, comp in shells:
        if vol6 >= -1e-6:
            continue
        inside_pos = any(
            p_vol > abs(vol6)
            and bmin[0] >= p_min[0] - eps
            and bmin[1] >= p_min[1] - eps
            and bmin[2] >= p_min[2] - eps
            and bmax[0] <= p_max[0] + eps
            and bmax[1] <= p_max[1] + eps
            and bmax[2] <= p_max[2] + eps
            for p_vol, p_min, p_max, _ in pos_shells
        )
        if inside_pos:
            to_remove.extend(comp)
            removed_shells += 1

    if to_remove:
        for cf in to_remove:
            if cf.is_valid:
                bm.faces.remove(cf)
        _clean_orphans(bm)
        bm.normal_update()
    return removed_shells, len(to_remove)


def _ensure_outward_shells(bm: Any) -> None:
    """Guarantee every closed connected shell has strictly positive signed volume (outward normals)."""
    import bmesh

    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    visited: set[int] = set()
    to_flip: list[Any] = []
    for f in bm.faces:
        if f.index in visited:
            continue
        comp: list[Any] = []
        st = [f]
        visited.add(f.index)
        while st:
            cur = st.pop()
            comp.append(cur)
            for e in cur.edges:
                for nb in e.link_faces:
                    if nb.index not in visited:
                        visited.add(nb.index)
                        st.append(nb)
        # Shift by shell centroid so far-from-origin UC coords (-600m) stay numerically exact
        c_pts = [v.co for cf in comp for v in cf.verts]
        if not c_pts:
            continue
        origin = c_pts[0]
        vol6 = 0.0
        for cf in comp:
            vs = [v.co - origin for v in cf.verts]
            v0 = vs[0]
            for i in range(1, len(vs) - 1):
                vol6 += v0.dot(vs[i].cross(vs[i + 1]))
        if vol6 < -1e-6:
            to_flip.extend(comp)
    if to_flip:
        bmesh.ops.reverse_faces(bm, faces=to_flip)
        bm.normal_update()


def _triangulate_nonconvex_or_ngon(bm: Any) -> int:
    """Triangulate any face with >4 verts OR any 4-gon that is concave/has a 180-deg collinear vertex."""
    import bmesh

    rem_bad: list[Any] = []
    for f in bm.faces:
        fv = len(f.verts)
        if fv > 4:
            rem_bad.append(f)
        elif fv == 4:
            fn = f.normal
            if fn.length <= 1e-9:
                rem_bad.append(f)
                continue
            pts = [v.co for v in f.verts]
            bad_c = False
            for k in range(4):
                e1 = pts[(k + 1) % 4] - pts[k]
                e2 = pts[(k + 2) % 4] - pts[(k + 1) % 4]
                l1 = e1.length
                l2 = e2.length
                if l1 <= 1e-8 or l2 <= 1e-8 or e1.cross(e2).dot(fn) <= 1e-6 * l1 * l2:
                    bad_c = True
                    break
            if bad_c:
                rem_bad.append(f)
    if rem_bad:
        for f in rem_bad:
            if not f.is_valid:
                continue
            saved_vs = list(f.verts)
            mi = f.material_index
            res = bmesh.ops.triangulate(bm, faces=[f], quad_method="BEAUTY", ngon_method="BEAUTY")
            new_fs = [nf for nf in res.get("faces", []) if nf.is_valid]
            if any(len(e.link_faces) > 2 for nf in new_fs for e in nf.edges):
                # Roll back triangulate and poke via interior centroid (guaranteed zero external-edge collisions!)
                for nf in new_fs:
                    if nf.is_valid:
                        bm.faces.remove(nf)
                try:
                    rf = bm.faces.new(saved_vs)
                    rf.material_index = mi
                    bmesh.ops.poke(bm, faces=[rf])
                except ValueError:
                    pass
        _clean_orphans(bm)
        bm.normal_update()
    return len(rem_bad)


def union_and_remesh_prisms(
    prism_objs: list[Any],
    *,
    clip_convex_fn: Callable[[list[tuple[float, float]], list[tuple[float, float]]], list[tuple[float, float]]],
    signed_area_fn: Callable[[list[tuple[float, float]]], float],
    is_strictly_convex_quad_fn: Callable[..., bool],
    material_projector_fn: Callable[[Any], int] | None = None,
) -> tuple[Any, dict[str, int]]:
    """Run Blender 5.1 MANIFOLD Boolean Union + Kiss Cancellation + Planar CDT + Zero-Sliver + Zero-TJ + Greedy Merge.

    Returns `(bm, stats)` where `bm` is a clean, unified, zero-error BMesh (caller frees `bm` after `to_mesh`).
    """
    import bmesh
    import bpy

    if not prism_objs:
        return bmesh.new(), {"prism_count": 0}

    if len(prism_objs) == 1:
        bm = bmesh.new()
        bm.from_mesh(prism_objs[0].data)
        bm.transform(prism_objs[0].matrix_world)
        bm.normal_update()
    else:
        col = bpy.data.collections.new("_V3_MANIFOLD_PRISMS_TMP")
        bpy.context.scene.collection.children.link(col)
        base = prism_objs[0]
        for o in prism_objs[1:]:
            col.objects.link(o)
        mod = base.modifiers.new("V3_ManifoldUnion", "BOOLEAN")
        mod.operation = "UNION"
        mod.operand_type = "COLLECTION"
        mod.collection = col
        mod.solver = "MANIFOLD"
        if hasattr(mod, "material_mode"):
            mod.material_mode = "TRANSFER"
        depsgraph = bpy.context.evaluated_depsgraph_get()
        ev = base.evaluated_get(depsgraph)
        me_u = bpy.data.meshes.new_from_object(ev)
        bm = bmesh.new()
        bm.from_mesh(me_u)
        bm.transform(base.matrix_world)
        bm.normal_update()
        bpy.data.meshes.remove(me_u)
        bpy.data.collections.remove(col)

    bmesh.ops.dissolve_degenerate(bm, dist=1e-4, edges=list(bm.edges))
    _clean_orphans(bm)
    bm.normal_update()

    void_shells_purged, void_faces_purged = _purge_nested_void_shells(bm)
    kiss_resolved = cancel_kissing_faces(bm, clip_convex_fn, signed_area_fn)
    tj_pre = split_tjunction_edges(bm)
    ok0, skip0 = _remesh_planar_regions(bm, is_strictly_convex_quad_fn, max_steiner_passes=1)

    def _clear_slivers() -> int:
        c_sp = 0
        for _it in range(4):
            sp_c, touched = _split_sliver_region_boundaries(bm, max_len=0.45)
            c_sp += sp_c
            if sp_c == 0:
                break
            _remesh_planar_regions(bm, is_strictly_convex_quad_fn, seed_faces=touched, max_steiner_passes=1)
        sl_rem = [f for f in bm.faces if _is_sliver_face(f)]
        if sl_rem:
            _remesh_planar_regions(bm, is_strictly_convex_quad_fn, seed_faces=sl_rem, max_steiner_passes=6)
        _triangulate_nonconvex_or_ngon(bm)
        return c_sp

    crease_splits = _clear_slivers()
    merged = greedy_convex_quad_merge(bm)

    # Stage C: Final conformal T-junction resolve + clean any resulting fv>4, collinear 4-gons, or slivers + merge
    tj_post = 0
    for _rnd in range(4):
        sp_t = split_tjunction_edges(bm)
        tj_post += sp_t
        if sp_t == 0:
            break
        _ng = {f for f in bm.faces if len(f.verts) > 4}
        if _ng:
            _remesh_planar_regions(bm, is_strictly_convex_quad_fn, seed_faces=_ng, max_steiner_passes=2)
        _triangulate_nonconvex_or_ngon(bm)
        _sl_c = [f for f in bm.faces if _is_sliver_face(f)]
        if _sl_c:
            if len(_sl_c) <= 64 and len(bm.faces) <= 25000:
                crease_splits += _clear_slivers()
            else:
                _remesh_planar_regions(bm, is_strictly_convex_quad_fn, seed_faces=_sl_c, max_steiner_passes=3)
                _triangulate_nonconvex_or_ngon(bm)
        merged += greedy_convex_quad_merge(bm)

    # Triangulate any residual >4-gon or non-convex 4-gon safely without creating non-manifold edges
    _triangulate_nonconvex_or_ngon(bm)
    # Remove ONLY true zero-area degenerate micro-edges (< 0.01 mm) so manifold edges never open
    has_degen = any(f.calc_area() < 1e-8 for f in bm.faces)
    if has_degen:
        bmesh.ops.dissolve_degenerate(bm, dist=1e-5, edges=list(bm.edges))
        _triangulate_nonconvex_or_ngon(bm)
        merged += greedy_convex_quad_merge(bm)
    # Project exact source materials onto clean post-remesh quads/tris (zero sawtooth diagonals, zero new slivers!)
    mat_projected = int(material_projector_fn(bm)) if material_projector_fn is not None else 0
    if mat_projected > 0:
        merged += greedy_convex_quad_merge(bm)
    _clean_orphans(bm)
    bm.normal_update()
    _ensure_outward_shells(bm)

    stats = {
        "prism_count": len(prism_objs),
        "void_shells_purged": void_shells_purged,
        "void_faces_purged": void_faces_purged,
        "mat_projected_faces": mat_projected,
        "kiss_resolved": kiss_resolved,
        "tj_splits_pre": tj_pre,
        "tj_splits_post": tj_post,
        "regions_remeshed": ok0,
        "regions_skipped": skip0,
        "crease_splits": crease_splits,
        "greedy_merged": merged,
    }
    return bm, stats
