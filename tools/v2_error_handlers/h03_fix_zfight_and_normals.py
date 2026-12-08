"""D08, D15, D16, D18: Remove true coplanar duplicate faces & separate thin two-sided walls."""
from __future__ import annotations

import bmesh
import bpy


def _face_bbox(f: bmesh.types.BMFace, pad: float = 0.005):
    xs = [v.co.x for v in f.verts]
    ys = [v.co.y for v in f.verts]
    zs = [v.co.z for v in f.verts]
    return (min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad, min(zs) - pad, max(zs) + pad)


def _bbox_overlap(b0, b1) -> bool:
    return (
        b0[0] <= b1[1] and b1[0] <= b0[1]
        and b0[2] <= b1[3] and b1[2] <= b0[3]
        and b0[4] <= b1[5] and b1[4] <= b0[5]
    )


def _point_in_face(pt, f: bmesh.types.BMFace, n_unit) -> bool:
    """2D ray-casting point-in-polygon test in the plane of face f."""
    verts = f.verts
    if len(verts) < 3:
        return False
    ax, ay, az = abs(n_unit.x), abs(n_unit.y), abs(n_unit.z)
    if ax >= ay and ax >= az:
        px, py = pt.y, pt.z
        poly = [(v.co.y, v.co.z) for v in verts]
    elif ay >= ax and ay >= az:
        px, py = pt.x, pt.z
        poly = [(v.co.x, v.co.z) for v in verts]
    else:
        px, py = pt.x, pt.y
        poly = [(v.co.x, v.co.y) for v in verts]

    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def fix_zfight_and_normals(
    obj: bpy.types.Object,
    *,
    same_normal_tol: float = 0.0025,
    min_opposite_sep: float = 0.0035,
) -> dict[str, int]:
    """Strip exact same-normal overlapping duplicate faces and ensure opposite-winding
    back-to-back thin walls (< 2.5 mm) have at least 3.5 mm separation across merged n-gons
    using true 2D point-in-polygon overlap checks. Never calls recalc_face_normals."""
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    CELL = 0.5
    grid: dict[tuple[int, int, int], list[tuple]] = {}
    for f in bm.faces:
        n = f.normal
        if n.length < 1e-8:
            continue
        nu = n.normalized()
        c = f.calc_center_median()
        a = f.calc_area()
        bb = _face_bbox(f)
        rec = (f, f.index, float(nu.x), float(nu.y), float(nu.z), nu, c, a, bb)
        x0, x1 = int(bb[0] // CELL), int(bb[1] // CELL)
        y0, y1 = int(bb[2] // CELL), int(bb[3] // CELL)
        z0, z1 = int(bb[4] // CELL), int(bb[5] // CELL)
        if (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1) > 12000:
            # Clamp extreme building-wide faces to centroid cell while covering full floor slabs
            cx, cy, cz = int(c.x // CELL), int(c.y // CELL), int(c.z // CELL)
            grid.setdefault((cx, cy, cz), []).append(rec)
        else:
            for ix in range(x0, x1 + 1):
                for iy in range(y0, y1 + 1):
                    for iz in range(z0, z1 + 1):
                        grid.setdefault((ix, iy, iz), []).append(rec)

    to_delete: set[bmesh.types.BMFace] = set()
    shift_opp: dict[bmesh.types.BMFace, object] = {}
    checked_pairs: set[tuple[int, int]] = set()

    for cell_faces in grid.values():
        m = len(cell_faces)
        if m < 2:
            continue
        for i in range(m):
            f0, id0, nx0, ny0, nz0, n0, c0, a0, bb0 = cell_faces[i]
            if f0 in to_delete:
                continue
            for j in range(i + 1, m):
                f1, id1, nx1, ny1, nz1, n1, c1, a1, bb1 = cell_faces[j]
                if f1 in to_delete:
                    continue
                dot = nx0 * nx1 + ny0 * ny1 + nz0 * nz1
                if dot <= 0.995 and dot >= -0.995:
                    continue
                if not (
                    bb0[0] <= bb1[1] and bb1[0] <= bb0[1]
                    and bb0[2] <= bb1[3] and bb1[2] <= bb0[3]
                    and bb0[4] <= bb1[5] and bb1[4] <= bb0[5]
                ):
                    continue
                pair = (id0, id1) if id0 < id1 else (id1, id0)
                if pair in checked_pairs:
                    continue
                checked_pairs.add(pair)

                plane_dist = abs(float((c1 - c0).dot(n0)))

                opp_limit = 0.0085 if abs(nz0) > 0.85 and a0 >= 0.2 and a1 >= 0.2 else 0.0025
                opp_target = 0.012 if abs(nz0) > 0.85 and a0 >= 0.2 and a1 >= 0.2 else min_opposite_sep
                if dot > 0.995 and plane_dist <= same_normal_tol:
                    ratio = a0 / max(a1, 1e-9)
                    max_bb_diff = max(abs(bb0[k] - bb1[k]) for k in range(6))
                    if 0.75 <= ratio <= 1.33 and max_bb_diff <= 0.06 and _point_in_face(c1, f0, n0):
                        to_delete.add(f1)
                elif dot < -0.995 and plane_dist < opp_limit:
                    samples_1 = [c1] + [v.co for v in f1.verts[:4]]
                    samples_0 = [c0] + [v.co for v in f0.verts[:4]]
                    if any(_point_in_face(p, f0, n0) for p in samples_1) or any(_point_in_face(p, f1, n1) for p in samples_0):
                        extra = opp_target - plane_dist
                        if extra > 1e-4:
                            target_f = f1 if a1 <= a0 else f0
                            target_n = n1 if target_f == f1 else n0
                            if target_f not in shift_opp:
                                shift_opp[target_f] = target_n * extra

    dup_cnt = len(to_delete)
    if to_delete:
        bmesh.ops.delete(bm, geom=list(to_delete), context="FACES")

    split_list: list[bmesh.types.BMFace] = []
    direct_list: list[bmesh.types.BMFace] = []
    for f in shift_opp:
        if not f.is_valid:
            continue
        need_split = any(
            any(adj != f and adj.is_valid and adj.normal.dot(f.normal) < 0.95 for adj in v.link_faces)
            for v in f.verts
        )
        if need_split:
            split_list.append(f)
        else:
            direct_list.append(f)

    split_meta: dict[tuple[int, int, int, int, int, int], object] = {}
    if split_list:
        for f in split_list:
            c = f.calc_center_median()
            nu = f.normal.normalized()
            key = (round(c.x * 500), round(c.y * 500), round(c.z * 500), round(nu.x * 50), round(nu.y * 50), round(nu.z * 50))
            split_meta[key] = shift_opp[f]
        res = bmesh.ops.split(bm, geom=split_list, use_only_faces=True)
        new_split_faces = [g for g in res.get("geom", []) if isinstance(g, bmesh.types.BMFace) and g.is_valid]
        for nf in new_split_faces:
            c = nf.calc_center_median()
            nu = nf.normal.normalized() if nf.normal.length > 1e-8 else nf.normal
            key = (round(c.x * 500), round(c.y * 500), round(c.z * 500), round(nu.x * 50), round(nu.y * 50), round(nu.z * 50))
            delta = split_meta.get(key)
            if delta is not None:
                shift_opp[nf] = delta
    else:
        new_split_faces = []

    vert_deltas: dict[bmesh.types.BMVert, object] = {}
    offset_cnt = 0
    for f in new_split_faces + direct_list:
        if not f.is_valid or f not in shift_opp:
            continue
        delta = shift_opp[f]
        for v in f.verts:
            if v.is_valid and v not in vert_deltas:
                vert_deltas[v] = delta
        offset_cnt += 1
    for v, delta in vert_deltas.items():
        v.co += delta

    for v in list(bm.verts):
        if not v.link_faces:
            bm.verts.remove(v)

    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    me.update()

    if len(me.polygons) > 0:
        me.polygons.foreach_set("use_smooth", [False] * len(me.polygons))

    return {
        "same_normal_dups_removed": dup_cnt,
        "thin_opposite_widened": offset_cnt,
    }
