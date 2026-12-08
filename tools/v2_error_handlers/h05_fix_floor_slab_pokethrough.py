"""D09, D15: Resolve within-floor and cross-floor overlapping floor/wall-cap sawtooth poke-through."""
from __future__ import annotations

from dataclasses import dataclass
import re
import bmesh
import bpy
from mathutils import Vector

FLOOR_RE = re.compile(r"Arch_(\d+)F", re.IGNORECASE)
FALLBACK_FLOOR_RE = re.compile(r"(\d+)(?:F|st|nd|rd|th|ft)", re.IGNORECASE)


def _floor_tier(mat_name: str) -> int:
    low = (mat_name or "").lower()
    if any(k in low for k in ("floor", "ceramic", "tile")):
        return 4
    if any(k in low for k in ("harrison_white", "interior_wall", "ceiling", "drywall")):
        return 3
    if any(k in low for k in ("charcoal", "darkgreen", "plinth", "trim")):
        return 2
    return 1


def _floor_num(obj_name: str, floor_pat: re.Pattern[str] = FLOOR_RE) -> int:
    m = floor_pat.search(obj_name) or FALLBACK_FLOOR_RE.search(obj_name)
    return int(m.group(1)) if m else 0


def _pip2d(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (
            px < (xj - xi) * (py - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def _shrink_samples(poly: list[tuple[float, float]]) -> list[tuple[float, float]]:
    n = len(poly)
    cx = sum(p[0] for p in poly) / n
    cy = sum(p[1] for p in poly) / n
    pts = [(cx, cy)]
    for x, y in poly:
        pts.append((cx + 0.85 * (x - cx), cy + 0.85 * (y - cy)))
    return pts


@dataclass
class _HFace:
    obj_idx: int
    obj_name: str
    floor_num: int
    face_idx: int
    tier: int
    area: float
    z_avg: float
    z_min: float
    z_max: float
    x0: float
    x1: float
    y0: float
    y1: float
    poly: list[tuple[float, float]]
    samples: list[tuple[float, float]]


def fix_floor_slab_pokethrough(
    mesh_objs: list[bpy.types.Object],
    *,
    object_prefixes: tuple[str, ...] = ("Arch_",),
    skip_objects: tuple[str, ...] = ("Architecture_emergency_stairs",),
    floor_regex: str = r"Arch_(\d+)F",
    z_tol: float = 0.020,
    recess_dz: float = 0.015,
) -> dict[str, dict[str, int]]:
    """Detect within-floor and cross-floor upward horizontal overlaps within z_tol, deleting
    fully buried lower/wall-cap faces and recessing partially overlapped caps below slabs."""
    arch_objs = [
        o for o in mesh_objs
        if o.type == "MESH"
        and o.name not in skip_objects
        and (not object_prefixes or any(o.name.startswith(p) for p in object_prefixes))
    ]
    if not arch_objs:
        return {}

    floor_pat = re.compile(floor_regex, re.IGNORECASE)

    bms: list[bmesh.types.BMesh] = []
    face_maps: list[dict[int, bmesh.types.BMFace]] = []
    hfaces: list[_HFace] = []
    grid: dict[tuple[int, int], list[int]] = {}
    CELL = 2.0

    for obj_idx, obj in enumerate(arch_objs):
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.normal_update()
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bms.append(bm)
        fmap: dict[int, bmesh.types.BMFace] = {}
        face_maps.append(fmap)

        mw = obj.matrix_world
        m_rot = mw.to_3x3()
        mats = [m.name if m else "" for m in obj.data.materials]
        fnum = _floor_num(obj.name, floor_pat)

        for f in bm.faces:
            fmap[f.index] = f
            if f.normal.length < 1e-8:
                continue
            nw = (m_rot @ f.normal).normalized()
            if nw.z <= 0.85:
                continue
            area = f.calc_area()
            if area < 0.005:
                continue
            pts = [mw @ v.co for v in f.verts]
            poly = [(float(p.x), float(p.y)) for p in pts]
            xs = [p[0] for p in poly]
            ys = [p[1] for p in poly]
            zs = [float(p.z) for p in pts]
            mat_name = mats[f.material_index] if 0 <= f.material_index < len(mats) else ""
            rec_idx = len(hfaces)
            x0, x1 = min(xs), max(xs)
            y0, y1 = min(ys), max(ys)
            hfaces.append(
                _HFace(
                    obj_idx=obj_idx,
                    obj_name=obj.name,
                    floor_num=fnum,
                    face_idx=f.index,
                    tier=_floor_tier(mat_name),
                    area=area,
                    z_avg=sum(zs) / len(zs),
                    z_min=min(zs),
                    z_max=max(zs),
                    x0=x0,
                    x1=x1,
                    y0=y0,
                    y1=y1,
                    poly=poly,
                    samples=_shrink_samples(poly),
                )
            )
            gx0, gx1 = int(x0 // CELL), int(x1 // CELL)
            gy0, gy1 = int(y0 // CELL), int(y1 // CELL)
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    grid.setdefault((gx, gy), []).append(rec_idx)

    to_delete: list[set[int]] = [set() for _ in arch_objs]
    to_recess: list[dict[int, float]] = [{} for _ in arch_objs]
    z_avg_by_key: list[dict[int, float]] = [{} for _ in arch_objs]
    cross_resolved: list[set[int]] = [set() for _ in arch_objs]

    for rec in hfaces:
        z_avg_by_key[rec.obj_idx][rec.face_idx] = rec.z_avg

    checked_pairs: set[tuple[int, int]] = set()
    for bucket in grid.values():
        if len(bucket) < 2:
            continue
        for bi in range(len(bucket)):
            ia = bucket[bi]
            a = hfaces[ia]
            if a.face_idx in to_delete[a.obj_idx]:
                continue
            for bj in range(bi + 1, len(bucket)):
                ib = bucket[bj]
                if ia == ib:
                    continue
                pair = (ia, ib) if ia < ib else (ib, ia)
                if pair in checked_pairs:
                    continue
                checked_pairs.add(pair)

                b = hfaces[ib]
                if b.face_idx in to_delete[b.obj_idx]:
                    continue
                if abs(a.z_avg - b.z_avg) > z_tol:
                    continue
                if a.x1 < b.x0 or b.x1 < a.x0 or a.y1 < b.y0 or b.y1 < a.y0:
                    continue

                hit = any(_pip2d(px, py, b.poly) for px, py in a.samples) or any(
                    _pip2d(px, py, a.poly) for px, py in b.samples
                )
                if not hit:
                    continue

                # Determine winner vs loser
                if a.tier != b.tier:
                    winner, loser = (a, b) if a.tier > b.tier else (b, a)
                elif a.obj_idx != b.obj_idx:
                    if a.floor_num != b.floor_num and a.floor_num > 0 and b.floor_num > 0:
                        winner, loser = (a, b) if a.floor_num > b.floor_num else (b, a)
                    else:
                        winner, loser = (a, b) if a.area >= b.area else (b, a)
                else:
                    winner, loser = (a, b) if a.area >= b.area else (b, a)

                protected_large = (loser.tier == 4 and loser.area > 5.0) or (loser.area > 20.0)
                inside_cnt = sum(1 for px, py in loser.samples if _pip2d(px, py, winner.poly))
                coverage = inside_cnt / max(len(loser.samples), 1)

                if loser.obj_idx != winner.obj_idx:
                    cross_resolved[loser.obj_idx].add(loser.face_idx)

                if coverage >= 0.85 and not protected_large:
                    to_delete[loser.obj_idx].add(loser.face_idx)
                    to_recess[loser.obj_idx].pop(loser.face_idx, None)
                else:
                    drop = 0.010 if protected_large else recess_dz
                    z_target = winner.z_min - drop
                    prev = to_recess[loser.obj_idx].get(loser.face_idx)
                    if prev is None or z_target < prev:
                        to_recess[loser.obj_idx][loser.face_idx] = z_target

    stats: dict[str, dict[str, int]] = {}
    for obj_idx, obj in enumerate(arch_objs):
        bm = bms[obj_idx]
        fmap = face_maps[obj_idx]
        del_idxs = to_delete[obj_idx]
        rec_map = to_recess[obj_idx]

        del_faces = [fmap[idx] for idx in del_idxs if idx in fmap and fmap[idx].is_valid]
        del_cnt = len(del_faces)
        if del_faces:
            bmesh.ops.delete(bm, geom=del_faces, context="FACES")

        mw_inv_rot = obj.matrix_world.inverted().to_3x3()
        rec_cnt = 0
        for fidx, target_z in rec_map.items():
            if fidx in del_idxs:
                continue
            f = fmap.get(fidx)
            if f is None or not f.is_valid:
                continue
            f_z_avg = z_avg_by_key[obj_idx][fidx]
            dz = max(-0.025, min(-0.008, target_z - f_z_avg))
            delta_local = mw_inv_rot @ Vector((0.0, 0.0, dz))

            need_split = any(
                any(adj != f and adj.is_valid and adj.normal.z < 0.70 for adj in v.link_faces)
                for v in f.verts
            )
            if need_split:
                res = bmesh.ops.split(bm, geom=[f], use_only_faces=True)
                split_verts = {g for g in res.get("geom", []) if isinstance(g, bmesh.types.BMVert)}
                for sv in split_verts:
                    sv.co += delta_local
                if split_verts:
                    rec_cnt += 1
            else:
                for v in f.verts:
                    v.co += delta_local
                rec_cnt += 1

        if del_cnt > 0 or rec_cnt > 0:
            for v in list(bm.verts):
                if v.is_valid and not v.link_faces:
                    bm.verts.remove(v)
            bm.normal_update()
            me = obj.data
            bm.to_mesh(me)
            me.update()
            if len(me.polygons) > 0:
                me.polygons.foreach_set("use_smooth", [False] * len(me.polygons))

        bm.free()
        stats[obj.name] = {
            "deleted_buried": del_cnt,
            "recessed_partial": rec_cnt,
            "cross_floor_resolved": len(cross_resolved[obj_idx]),
        }

    return stats
