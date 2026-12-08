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

    CELL = 1.0
    grid: dict[tuple[int, int, int], list[bmesh.types.BMFace]] = {}
    meta: dict[int, tuple] = {}
    for f in bm.faces:
        n = f.normal
        if n.length < 1e-8:
            continue
        nu = n.normalized()
        c = f.calc_center_median()
        a = f.calc_area()
        bb = _face_bbox(f)
        meta[f.index] = (nu, c, a, bb)
        x0, x1 = int(bb[0] // CELL), int(bb[1] // CELL)
        y0, y1 = int(bb[2] // CELL), int(bb[3] // CELL)
        z0, z1 = int(bb[4] // CELL), int(bb[5] // CELL)
        for ix in range(x0, x1 + 1):
            for iy in range(y0, y1 + 1):
                for iz in range(z0, z1 + 1):
                    grid.setdefault((ix, iy, iz), []).append(f)

    to_delete: set[bmesh.types.BMFace] = set()
    shift_opp: dict[bmesh.types.BMFace, object] = {}
    checked_pairs: set[tuple[int, int]] = set()

    for cell_faces in grid.values():
        if len(cell_faces) < 2:
            continue
        for i, f0 in enumerate(cell_faces):
            if f0 in to_delete or f0.index not in meta:
                continue
            n0, c0, a0, bb0 = meta[f0.index]
            for f1 in cell_faces[i + 1 :]:
                if f1 in to_delete or f1.index not in meta:
                    continue
                pair = (f0.index, f1.index) if f0.index < f1.index else (f1.index, f0.index)
                if pair in checked_pairs:
                    continue
                checked_pairs.add(pair)

                n1, c1, a1, bb1 = meta[f1.index]
                if not _bbox_overlap(bb0, bb1):
                    continue
                plane_dist = abs(float((c1 - c0).dot(n0)))
                dot = float(n0.dot(n1))

                if dot > 0.995 and plane_dist <= same_normal_tol:
                    ratio = a0 / max(a1, 1e-9)
                    max_bb_diff = max(abs(bb0[k] - bb1[k]) for k in range(6))
                    if 0.75 <= ratio <= 1.33 and max_bb_diff <= 0.06 and _point_in_face(c1, f0, n0):
                        to_delete.add(f1)
                elif dot < -0.995 and plane_dist < 0.0025:
                    samples_1 = [c1] + [v.co for v in f1.verts[:4]]
                    samples_0 = [c0] + [v.co for v in f0.verts[:4]]
                    if any(_point_in_face(p, f0, n0) for p in samples_1) or any(_point_in_face(p, f1, n1) for p in samples_0):
                        extra = min_opposite_sep - plane_dist
                        if extra > 1e-4:
                            target_f = f1 if a1 <= a0 else f0
                            target_n = n1 if target_f == f1 else n0
                            if target_f not in shift_opp:
                                shift_opp[target_f] = target_n * extra

    dup_cnt = len(to_delete)
    if to_delete:
        bmesh.ops.delete(bm, geom=list(to_delete), context="FACES")

    offset_cnt = 0
    for f, delta in shift_opp.items():
        if not f.is_valid:
            continue
        need_split = any(
            any(adj != f and adj.is_valid and adj.normal.dot(f.normal) < 0.95 for adj in v.link_faces)
            for v in f.verts
        )
        if need_split:
            res = bmesh.ops.split(bm, geom=[f], use_only_faces=True)
            split_verts = {g for g in res.get("geom", []) if isinstance(g, bmesh.types.BMVert)}
            for sv in split_verts:
                sv.co += delta
            if split_verts:
                offset_cnt += 1
        else:
            for v in f.verts:
                v.co += delta
            offset_cnt += 1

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
