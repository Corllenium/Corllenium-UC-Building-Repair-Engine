"""D11: Prune trapped hollow-wall internal shelf fins & cavity shards via 26-ray BVH enclosure check."""
from __future__ import annotations

import math
import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

ATAN_1_3 = math.atan(1.0 / 3.0)
ROT_CAMPUS = Matrix.Rotation(ATAN_1_3, 3, "Z")
SKIP_MAT_TOKENS = ("glass", "truss", "metal", "railing")


def _build_local_26_dirs(local_angle_rad: float = ATAN_1_3) -> tuple[list[Vector], tuple[int, int], tuple[int, int]]:
    """Build 26 unit ray directions aligned to building-local (u, v, z) axes."""
    rot_campus = Matrix.Rotation(local_angle_rad, 3, "Z")
    dirs: list[Vector] = []
    u_pos = u_neg = v_pos = v_neg = -1
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                if dx == 0 and dy == 0 and dz == 0:
                    continue
                idx = len(dirs)
                v = (rot_campus @ Vector((float(dx), float(dy), float(dz)))).normalized()
                dirs.append(v)
                if (dx, dy, dz) == (1, 0, 0):
                    u_pos = idx
                elif (dx, dy, dz) == (-1, 0, 0):
                    u_neg = idx
                elif (dx, dy, dz) == (0, 1, 0):
                    v_pos = idx
                elif (dx, dy, dz) == (0, -1, 0):
                    v_neg = idx
    return dirs, (u_pos, u_neg), (v_pos, v_neg)


def _build_combined_bvh(arch_objs: list[bpy.types.Object]) -> BVHTree:
    """Build a single world-space triangulated BVHTree across target floors (excluding glass panes)."""
    verts: list[Vector] = []
    tris: list[tuple[int, int, int]] = []
    for obj in arch_objs:
        me = obj.data
        mw = obj.matrix_world
        mats = [(m.name.lower() if m else "") for m in me.materials]
        base = len(verts)
        for v in me.vertices:
            verts.append(mw @ v.co)
        for p in me.polygons:
            mlow = mats[p.material_index] if 0 <= p.material_index < len(mats) else ""
            if "glass" in mlow:
                continue
            pv = p.vertices
            if len(pv) < 3:
                continue
            v0 = base + pv[0]
            for k in range(1, len(pv) - 1):
                tris.append((v0, base + pv[k], base + pv[k + 1]))
    return BVHTree.FromPolygons(verts, tris, all_triangles=True)


def _build_local_protection_fn(
    protect_regions: list[dict] | None,
    local_origin: tuple[float, float, float] = (56.996, -612.358, 0.0),
    local_angle_rad: float = ATAN_1_3,
):
    """Return a world-space point predicate guarding exterior/balcony/stairwell regions."""
    if not protect_regions:
        return None
    m_local = (
        Matrix.Translation(Vector((-local_origin[0], -local_origin[1], -local_origin[2])))
        @ Matrix.Rotation(-local_angle_rad, 4, "Z")
    )
    rules = list(protect_regions)

    def _is_protected(cw: Vector) -> bool:
        lc = m_local @ cw
        for r in rules:
            rtype = r.get("type", "box")
            if rtype == "outside_xy":
                if (
                    lc.x <= float(r.get("xmin", -1e9))
                    or lc.x >= float(r.get("xmax", 1e9))
                    or lc.y <= float(r.get("ymin", -1e9))
                    or lc.y >= float(r.get("ymax", 1e9))
                ):
                    return True
            elif rtype == "box":
                if (
                    float(r.get("xmin", -1e9)) <= lc.x <= float(r.get("xmax", 1e9))
                    and float(r.get("ymin", -1e9)) <= lc.y <= float(r.get("ymax", 1e9))
                    and float(r.get("zmin", -1e9)) <= lc.z <= float(r.get("zmax", 1e9))
                ):
                    return True
        return False

    return _is_protected


def prune_trapped_wall_fins(
    mesh_objs: list[bpy.types.Object],
    *,
    object_prefixes: tuple[str, ...] = ("Arch_",),
    skip_objects: tuple[str, ...] = ("Architecture_emergency_stairs",),
    local_angle_rad: float = ATAN_1_3,
    local_origin: tuple[float, float, float] = (56.996, -612.358, 0.0),
    protect_regions: list[dict] | None = None,
    max_fin_area: float = 1.2,
    max_min_edge: float = 0.45,
    max_cavity_width: float = 0.55,
    max_unobstructed_dist: float = 2.0,
    max_abort_rel: float = 0.03,
) -> dict[str, int]:
    """Delete small internal cavity fins (D11) trapped on both sides inside narrow hollow walls."""
    target_objs = [
        o for o in mesh_objs
        if o.type == "MESH"
        and o.name not in skip_objects
        and (not object_prefixes or any(o.name.startswith(p) for p in object_prefixes))
    ]
    if not target_objs:
        return {}

    is_protected = _build_local_protection_fn(protect_regions, local_origin, local_angle_rad)
    bvh = _build_combined_bvh(target_objs)
    dirs, (u_pos, u_neg), (v_pos, v_neg) = _build_local_26_dirs(local_angle_rad)
    ray_limit = max_unobstructed_dist + 0.5
    results: dict[str, int] = {}

    for obj in target_objs:
        me = obj.data
        mw = obj.matrix_world
        m_rot = mw.to_3x3()

        bm = bmesh.new()
        bm.from_mesh(me)
        bm.normal_update()
        bm.faces.ensure_lookup_table()

        total_area = 0.0
        deleted_area = 0.0
        flagged: list[bmesh.types.BMFace] = []
        mats = [(m.name.lower() if m else "") for m in me.materials]

        for f in bm.faces:
            area = f.calc_area()
            total_area += area
            mlow = mats[f.material_index] if 0 <= f.material_index < len(mats) else ""
            if any(tok in mlow for tok in SKIP_MAT_TOKENS):
                continue
            if area < 1e-5 or area > max_fin_area:
                continue
            min_edge = min((e.calc_length() for e in f.edges), default=0.0)
            if min_edge > max_min_edge:
                continue
            if f.normal.length < 1e-8:
                continue

            c_world = mw @ f.calc_center_median()
            if is_protected is not None and is_protected(c_world):
                continue
            n_world = (m_rot @ f.normal).normalized()

            enclosed = True
            pair_hit = [False, False]  # [u_cavity_both_sides, v_cavity_both_sides]
            side_dists: list[list[float]] = []

            for sign in (1.0, -1.0):
                origin = c_world + n_world * (0.005 * sign)
                dists: list[float] = []
                for d in dirs:
                    loc, _hn, _fidx, dist = bvh.ray_cast(origin, d, ray_limit)
                    if loc is None or dist >= max_unobstructed_dist:
                        enclosed = False
                        break
                    dists.append(float(dist))
                if not enclosed:
                    break
                side_dists.append(dists)

            if not enclosed or len(side_dists) != 2:
                continue

            d_plus, d_minus = side_dists[0], side_dists[1]
            u_ok = (
                d_plus[u_pos] <= max_cavity_width
                and d_plus[u_neg] <= max_cavity_width
                and d_minus[u_pos] <= max_cavity_width
                and d_minus[u_neg] <= max_cavity_width
            )
            v_ok = (
                d_plus[v_pos] <= max_cavity_width
                and d_plus[v_neg] <= max_cavity_width
                and d_minus[v_pos] <= max_cavity_width
                and d_minus[v_neg] <= max_cavity_width
            )
            pair_hit[0] = u_ok
            pair_hit[1] = v_ok
            if not (pair_hit[0] or pair_hit[1]):
                continue

            flagged.append(f)
            deleted_area += area

        if total_area >= 25.0:
            rel_del = deleted_area / total_area
            assert rel_del < max_abort_rel, (
                f"{obj.name}: h06 safety abort - flagged fin area {rel_del:.4f} >= {max_abort_rel * 100.0:.1f}%"
            )
        else:
            assert deleted_area < 2.0, (
                f"{obj.name}: h06 safety abort - small object deleted_area {deleted_area:.2f} >= 2.0 m^2"
            )

        deleted_cnt = len(flagged)
        if flagged:
            bmesh.ops.delete(bm, geom=flagged, context="FACES")
            for v in list(bm.verts):
                if not v.link_faces:
                    bm.verts.remove(v)
            bm.normal_update()
            bm.to_mesh(me)
            me.update()
            if len(me.polygons) > 0:
                me.polygons.foreach_set("use_smooth", [False] * len(me.polygons))

        bm.free()
        results[obj.name] = deleted_cnt

    return results


def prune_floor_plenum_hidden_baffles(
    mesh_objs: list[bpy.types.Object],
    *,
    object_prefixes: tuple[str, ...] = ("Main_Infrustructure_", "Sciene_A_"),
    skip_objects: tuple[str, ...] = (
        "Main_Infra_Shield_Frontage",
        "Main_Infra_Roof_Ceiling",
        "Main_Infrustructure_West_Connector",
        "SKP_Bridge_Only",
        "Courtyard_Center_Ground_Tiles",
    ),
    local_angle_rad: float = ATAN_1_3,
    local_origin: tuple[float, float, float] = (56.996, -612.358, 0.0),
    protect_regions: list[dict] | None = None,
    max_plenum_height: float = 2.25,
    max_xy_dist: float = 65.0,
    max_abort_rel: float = 0.25,
) -> dict[str, int]:
    """Delete internal partition/baffle faces strictly buried inside sealed floor-ceiling plenums."""
    all_mesh = [o for o in mesh_objs if o.type == "MESH"]
    target_objs = [
        o for o in all_mesh
        if o.name not in skip_objects
        and not o.name.startswith("SKP_Bridge_")
        and not o.name.startswith("Courtyard_")
        and (not object_prefixes or any(o.name.startswith(p) for p in object_prefixes))
    ]
    if not target_objs:
        return {}

    is_protected = _build_local_protection_fn(protect_regions, local_origin, local_angle_rad)
    bvh = _build_combined_bvh(all_mesh)
    z_up = Vector((0.0, 0.0, 1.0))
    z_dn = Vector((0.0, 0.0, -1.0))
    rot_campus = Matrix.Rotation(local_angle_rad, 3, "Z")
    xy_dirs = [
        (rot_campus @ Vector((math.cos(a), math.sin(a), 0.0))).normalized()
        for a in (0.0, math.pi * 0.25, math.pi * 0.5, math.pi * 0.75, math.pi, math.pi * 1.25, math.pi * 1.5, math.pi * 1.75)
    ]
    skip_plenum_mats = SKIP_MAT_TOKENS + ("wood", "floor", "ceramic")
    results: dict[str, int] = {}

    for obj in target_objs:
        me = obj.data
        mw = obj.matrix_world
        m_rot = mw.to_3x3()
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.normal_update()
        bm.faces.ensure_lookup_table()

        total_area = 0.0
        deleted_area = 0.0
        flagged: list[bmesh.types.BMFace] = []
        mats = [(m.name.lower() if m else "") for m in me.materials]

        for f in bm.faces:
            area = f.calc_area()
            total_area += area
            if area < 1e-5 or f.normal.length < 1e-8:
                continue
            mlow = mats[f.material_index] if 0 <= f.material_index < len(mats) else ""
            if any(tok in mlow for tok in skip_plenum_mats):
                continue
            n_world = (m_rot @ f.normal).normalized()
            if abs(n_world.z) >= 0.70:
                continue
            wzs = [(mw @ v.co).z for v in f.verts]
            if max(wzs) - min(wzs) > max_plenum_height:
                continue

            c_world = mw @ f.calc_center_median()
            if is_protected is not None and is_protected(c_world):
                continue
            in_plenum_both_sides = True
            for sign in (1.0, -1.0):
                origin = c_world + n_world * (0.04 * sign)
                loc_u, _nu, _iu, dist_u = bvh.ray_cast(origin, z_up, max_plenum_height)
                loc_d, _nd, _id, dist_d = bvh.ray_cast(origin, z_dn, max_plenum_height)
                if loc_u is None or loc_d is None or (float(dist_u) + float(dist_d)) > max_plenum_height:
                    in_plenum_both_sides = False
                    break
                if any(bvh.ray_cast(origin, d, max_xy_dist)[0] is None for d in xy_dirs):
                    in_plenum_both_sides = False
                    break

            if in_plenum_both_sides:
                flagged.append(f)
                deleted_area += area

        if total_area >= 25.0 and flagged:
            rel_del = deleted_area / total_area
            assert rel_del < max_abort_rel, (
                f"{obj.name}: plenum prune safety abort - flagged {rel_del:.4f} >= {max_abort_rel * 100.0:.1f}%"
            )

        deleted_cnt = len(flagged)
        if flagged:
            bmesh.ops.delete(bm, geom=flagged, context="FACES")
            for v in list(bm.verts):
                if not v.link_faces:
                    bm.verts.remove(v)
            bm.normal_update()
            bm.to_mesh(me)
            me.update()
            if len(me.polygons) > 0:
                me.polygons.foreach_set("use_smooth", [False] * len(me.polygons))

        bm.free()
        results[obj.name] = deleted_cnt

    return results
