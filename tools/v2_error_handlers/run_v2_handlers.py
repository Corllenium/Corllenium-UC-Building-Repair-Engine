"""Chain modular V2 error handlers per building profile (h01 -> h06 -> h02/h03 -> h05 -> h02/h04)."""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys
import bmesh
import bpy
from mathutils import Vector

THIS_DIR = pathlib.Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from h01_graft_missing_exterior import run_default_archi_grafts  # noqa: E402
from h02_clean_flat_walls_and_tetris_seams import clean_flat_walls_and_tetris_seams, count_sharp_edges  # noqa: E402
from h03_fix_zfight_and_normals import fix_zfight_and_normals  # noqa: E402
from h04_local_uvs_and_solid_colors import (  # noqa: E402
    ATAN_1_3,
    apply_local_metric_box_uvs,
    load_uc_tile_sizes,
    sync_materials_and_colorspaces,
)
from h05_fix_floor_slab_pokethrough import fix_floor_slab_pokethrough  # noqa: E402
from h06_prune_trapped_wall_fins import prune_floor_plenum_hidden_baffles, prune_trapped_wall_fins  # noqa: E402

REGISTRY_PATH = THIS_DIR / "registry.json"


def load_building_profile(building: str) -> dict:
    key = (building or "ARCHI").strip().upper()
    if REGISTRY_PATH.is_file():
        reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        buildings = reg.get("buildings", {})
        if key in buildings:
            return dict(buildings[key])
    return {
        "objectPrefixes": [],
        "skipObjects": [],
        "floorRegex": r"(\d+)(?:F|st|nd|rd|th)",
        "localAngleRad": ATAN_1_3,
        "localOrigin": [56.996, -612.358, 0.0],
        "runDonorGraft": False,
        "defaultInputBlend": "",
        "defaultOutputBlend": "",
        "defaultQaDir": r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\v2_handlers\qa",
    }


def filter_target_objects(mesh_objs: list[bpy.types.Object], profile: dict) -> list[bpy.types.Object]:
    prefixes = tuple(profile.get("objectPrefixes") or ())
    skip = set(profile.get("skipObjects") or ())
    out = []
    for o in mesh_objs:
        if o.type != "MESH" or o.name in skip:
            continue
        if not prefixes or any(o.name.startswith(p) for p in prefixes):
            out.append(o)
    return sorted(out, key=lambda x: x.name)


def run_building_handler_chain(
    mesh_objs: list[bpy.types.Object],
    profile: dict,
    *,
    run_uvs: bool = True,
    run_graft: bool = False,
) -> dict:
    """Execute modular handler sequence (optional h01 -> h06 -> h02/h03 -> h05 -> h02/h04) on target objects."""
    targets = filter_target_objects(mesh_objs, profile)
    if not targets:
        return {"targets": 0, "graft": {}, "fins": {}, "h03": {}, "h05": {}, "floors": {}}

    prefixes = tuple(profile.get("objectPrefixes") or ())
    skip = tuple(profile.get("skipObjects") or ())
    floor_regex = str(profile.get("floorRegex") or r"(\d+)(?:F|st|nd|rd|th)")
    local_angle = float(profile.get("localAngleRad", ATAN_1_3))
    origin_raw = profile.get("localOrigin") or [56.996, -612.358, 0.0]
    local_origin = (float(origin_raw[0]), float(origin_raw[1]), float(origin_raw[2]))

    graft_res = {}
    if run_graft and profile.get("runDonorGraft", False):
        graft_res = run_default_archi_grafts()

    fins_res: dict[str, int] = {}
    plenum_res: dict[str, int] = {}
    if profile.get("runH06", True):
        protect_regions = list(profile.get("h06ProtectRegions") or ())
        fins_res = prune_trapped_wall_fins(
            targets,
            object_prefixes=prefixes,
            skip_objects=tuple(skip) + tuple(profile.get("h06SkipObjects") or ()),
            local_angle_rad=local_angle,
            local_origin=local_origin,
            protect_regions=protect_regions or None,
            max_fin_area=float(profile.get("h06MaxFinArea", 1.2)),
            max_min_edge=float(profile.get("h06MaxMinEdge", 0.45)),
            max_cavity_width=float(profile.get("h06MaxCavityWidth", 0.55)),
            max_unobstructed_dist=float(profile.get("h06MaxUnobstructedDist", 2.0)),
            max_abort_rel=float(profile.get("h06MaxAbortRel", 0.03)),
        )

        if profile.get("prunePlenumBaffles", False):
            plenum_res = prune_floor_plenum_hidden_baffles(
                targets,
                object_prefixes=prefixes,
                local_angle_rad=local_angle,
                local_origin=local_origin,
                protect_regions=protect_regions or None,
                max_plenum_height=float(profile.get("h06PlenumMaxHeight", 2.25)),
                max_xy_dist=float(profile.get("h06PlenumMaxXyDist", 65.0)),
            )

    h03_totals: dict[str, dict[str, int]] = {}
    for o in targets:
        clean_flat_walls_and_tetris_seams(o)
        h03_totals[o.name] = fix_zfight_and_normals(o)

    h05_res = fix_floor_slab_pokethrough(
        targets,
        object_prefixes=prefixes,
        skip_objects=skip + tuple(profile.get("h05SkipObjects") or ()),
        floor_regex=floor_regex,
    )

    uc_tiles = load_uc_tile_sizes() if run_uvs else None
    floors_res: dict[str, dict[str, int]] = {}
    for o in targets:
        h02_res = clean_flat_walls_and_tetris_seams(o, do_weld_and_detach=True)
        if run_uvs:
            apply_local_metric_box_uvs(
                o,
                uc_tiles,
                local_angle_rad=local_angle,
                local_origin=local_origin,
            )
        floors_res[o.name] = h02_res

    return {
        "targets": len(targets),
        "graft": graft_res,
        "fins": fins_res,
        "plenum": plenum_res,
        "h03": h03_totals,
        "h05": h05_res,
        "floors": floors_res,
    }


def parse_args(profile_default_in: str = "", profile_default_out: str = "", profile_default_qa: str = "") -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--building", default="ARCHI")
    pre_args, _ = pre.parse_known_args(argv)
    prof = load_building_profile(pre_args.building)

    p = argparse.ArgumentParser()
    p.add_argument("--building", default=pre_args.building)
    p.add_argument("--input-blend", default=profile_default_in or prof.get("defaultInputBlend", ""))
    p.add_argument("--output-blend", default=profile_default_out or prof.get("defaultOutputBlend", ""))
    p.add_argument("--qa-dir", default=profile_default_qa or prof.get("defaultQaDir", ""))
    p.add_argument("--no-render", action="store_true")
    return p.parse_args(argv)


def world_bbox(obj: bpy.types.Object) -> tuple[Vector, Vector]:
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    return (
        Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners))),
        Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners))),
    )


def signed_poly_area_m2(obj: bpy.types.Object) -> float:
    total = 0.0
    verts = obj.data.vertices
    mw = obj.matrix_world
    for poly in obj.data.polygons:
        if len(poly.vertices) < 3:
            continue
        p0 = mw @ verts[poly.vertices[0]].co
        acc = Vector((0.0, 0.0, 0.0))
        for k in range(1, len(poly.vertices) - 1):
            p1 = mw @ verts[poly.vertices[k]].co
            p2 = mw @ verts[poly.vertices[k + 1]].co
            acc += (p1 - p0).cross(p2 - p0)
        total += 0.5 * acc.length
    return total


def aim_cam(cam_obj: bpy.types.Object, pos, target, lens: float) -> None:
    cam_obj.data.lens = lens
    p = Vector(pos)
    t = Vector(target)
    cam_obj.location = p
    cam_obj.rotation_euler = (t - p).to_track_quat("-Z", "Y").to_euler()


def _find_flat_wall_shot(obj_name: str = "Arch_3F"):
    obj = bpy.data.objects.get(obj_name)
    if obj is None:
        return (156.0, -496.0, 43.0), (132.0, -514.5, 42.5)
    mw = obj.matrix_world
    m_rot = mw.to_3x3()
    best_score = -1.0
    best_center = None
    best_normal = None
    for p in obj.data.polygons:
        mat = obj.data.materials[p.material_index] if p.material_index < len(obj.data.materials) else None
        if mat is None or "harrison_white" not in mat.name.lower():
            continue
        n = (m_rot @ p.normal).normalized()
        if abs(n.z) > 0.15:
            continue
        c = mw @ p.center
        score = p.area * (1.0 + max(0.0, n.x) - min(0.0, n.y))
        if score > best_score:
            best_score = score
            best_center = c
            best_normal = n
    if best_center is None or best_normal is None:
        return (156.0, -496.0, 43.0), (132.0, -514.5, 42.5)
    pos = best_center + best_normal * 7.5 + Vector((0.0, 0.0, 0.5))
    return (pos.x, pos.y, pos.z), (best_center.x, best_center.y, best_center.z)


def render_qa_suite(scene: bpy.types.Scene, qa_dir: pathlib.Path) -> None:
    qa_dir.mkdir(parents=True, exist_ok=True)
    for o in list(bpy.data.objects):
        if o.name.startswith("QA_V23_"):
            bpy.data.objects.remove(o, do_unlink=True)

    cam_d = bpy.data.cameras.new("QA_V23_Cam")
    cam_d.clip_start = 0.5
    cam_d.clip_end = 400.0
    cam_obj = bpy.data.objects.new("QA_V23_Cam", cam_d)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"

    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.type = "SOLID"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "MATERIAL"
    scene.display.shading.show_backface_culling = False
    scene.display.shading.show_shadows = False
    scene.display.shading.show_cavity = True
    aim_cam(cam_obj, (154.0, -496.0, 37.5), (134.5, -514.5, 35.0), 50.0)
    scene.render.filepath = str(qa_dir / "v23_01_east_patch_closeup_solid.png")
    bpy.ops.render.render(write_still=True)
    print("RENDERED_QA:", scene.render.filepath)

    wire_obj = None
    arch_3f = bpy.data.objects.get("Arch_3F")
    if arch_3f is not None:
        wire_obj = arch_3f.copy()
        wire_obj.name = "QA_V23_Wire3F"
        wire_obj.data = arch_3f.data.copy()
        black_mat = bpy.data.materials.new("QA_V23_WireBlack")
        black_mat.diffuse_color = (0.04, 0.04, 0.04, 1.0)
        wire_obj.data.materials.clear()
        wire_obj.data.materials.append(black_mat)
        mod = wire_obj.modifiers.new("QA_Wireframe", type="WIREFRAME")
        mod.thickness = 0.014
        mod.offset = 0.004
        mod.use_replace = True
        mod.use_even_offset = True
        scene.collection.objects.link(wire_obj)

    w_pos, w_tgt = _find_flat_wall_shot("Arch_3F")
    aim_cam(cam_obj, w_pos, w_tgt, 42.0)
    scene.render.filepath = str(qa_dir / "v23_04_flat_wall_wireframe.png")
    bpy.ops.render.render(write_still=True)
    print("RENDERED_QA:", scene.render.filepath)
    if wire_obj is not None:
        bpy.data.objects.remove(wire_obj, do_unlink=True)

    scene.render.engine = "BLENDER_EEVEE"
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        pass

    world = bpy.data.worlds.new("QA_V23_World")
    scene.world = world
    world.use_nodes = True
    wt = world.node_tree
    wt.nodes.clear()
    w_out = wt.nodes.new("ShaderNodeOutputWorld")
    w_bg = wt.nodes.new("ShaderNodeBackground")
    w_bg.inputs["Color"].default_value = (0.68, 0.78, 0.90, 1.0)
    w_bg.inputs["Strength"].default_value = 1.1
    wt.links.new(w_bg.outputs["Background"], w_out.inputs["Surface"])

    sun1_d = bpy.data.lights.new("QA_V23_SunKey", type="SUN")
    sun1_d.energy = 3.5
    sun1_d.angle = math.radians(2.0)
    sun1 = bpy.data.objects.new("QA_V23_SunKey", sun1_d)
    sun1.rotation_euler = (math.radians(45.0), 0.0, math.radians(-35.0))
    scene.collection.objects.link(sun1)

    sun2_d = bpy.data.lights.new("QA_V23_SunFill", type="SUN")
    sun2_d.energy = 1.0
    sun2_d.angle = math.radians(15.0)
    sun2 = bpy.data.objects.new("QA_V23_SunFill", sun2_d)
    sun2.rotation_euler = (math.radians(55.0), 0.0, math.radians(145.0))
    scene.collection.objects.link(sun2)

    eevee_shots = [
        ("v23_02_east_patch_closeup_eevee.png", (154.0, -496.0, 37.5), (134.5, -514.5, 35.0), 50.0),
        ("v23_03_floor_d15_closeup_eevee.png", (139.5, -509.0, 38.2), (132.7, -516.0, 34.7), 44.0),
        ("v23_05_exterior_full_eevee.png", (178.0, -578.0, 56.0), (124.0, -525.0, 48.0), 30.0),
        ("v23_06_interior_tiles_eevee.png", (131.62, -524.15, 41.22), (128.0, -527.86, 39.45), 28.0),
    ]
    for fname, pos, tgt, lens in eevee_shots:
        aim_cam(cam_obj, pos, tgt, lens)
        scene.render.filepath = str(qa_dir / fname)
        bpy.ops.render.render(write_still=True)
        print("RENDERED_QA:", scene.render.filepath)


def main() -> int:
    args = parse_args()
    profile = load_building_profile(args.building)
    in_blend = pathlib.Path(args.input_blend)
    out_blend = pathlib.Path(args.output_blend)
    qa_dir = pathlib.Path(args.qa_dir)

    bpy.ops.wm.open_mainfile(filepath=str(in_blend))
    scene = bpy.context.scene

    targets = filter_target_objects(list(bpy.data.objects), profile)
    skipped = [
        o for o in sorted(bpy.data.objects, key=lambda x: x.name)
        if o.type == "MESH" and o.name in set(profile.get("skipObjects") or ())
    ]
    meshes = targets + skipped

    before_stats = {}
    for o in meshes:
        bmin, bmax = world_bbox(o)
        before_stats[o.name] = {
            "verts": len(o.data.vertices),
            "edges": len(o.data.edges),
            "polys": len(o.data.polygons),
            "sharp": count_sharp_edges(o.data),
            "area_m2": signed_poly_area_m2(o),
            "bmin": bmin,
            "bmax": bmax,
        }

    chain_res = run_building_handler_chain(targets, profile, run_uvs=True, run_graft=True)
    print("H01_GRAFT:", chain_res["graft"])
    print("H06_FINS:", chain_res["fins"])
    print("H05_FLOOR_D15:", chain_res["h05"])

    for o in skipped:
        for attr in list(o.data.attributes):
            if "custom_normal" in attr.name.lower():
                o.data.attributes.remove(attr)
        if len(o.data.polygons) > 0:
            o.data.polygons.foreach_set("use_smooth", [False] * len(o.data.polygons))

    for o in meshes:
        h02_res = chain_res["floors"].get(
            o.name,
            {
                "verts": len(o.data.vertices),
                "edges": len(o.data.edges),
                "polys": len(o.data.polygons),
                "sharp_edges": count_sharp_edges(o.data),
            },
        )
        area_after = signed_poly_area_m2(o)
        bmin_a, bmax_a = world_bbox(o)
        bef = before_stats[o.name]
        rel_area_diff = abs(area_after - bef["area_m2"]) / max(bef["area_m2"], 1e-6)
        bbox_drift = max(
            *(abs(bmin_a[k] - bef["bmin"][k]) for k in range(3)),
            *(abs(bmax_a[k] - bef["bmax"][k]) for k in range(3)),
        )

        if o.name not in ("Arch_1F", "Arch_2F"):
            assert rel_area_diff < 0.030, f"{o.name}: area regression {rel_area_diff:.5f}"
            assert bbox_drift <= 0.015, f"{o.name}: bbox drift {bbox_drift:.4f}m"

        print(
            f"HANDLED_{o.name}: polys {bef['polys']}->{h02_res['polys']} "
            f"edges {bef['edges']}->{h02_res['edges']} sharp {bef['sharp']}->{h02_res['sharp_edges']} "
            f"h03={chain_res['h03'].get(o.name, {})} h05={chain_res['h05'].get(o.name, {})} "
            f"area_diff={rel_area_diff:.5f} bbox_drift={bbox_drift:.4f}m"
        )

    sync_materials_and_colorspaces()
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    bpy.ops.file.pack_all()

    stale_cn = sum(1 for o in meshes if any("custom_normal" in a.name.lower() for a in o.data.attributes))
    loose_v = 0
    missing_mats = 0
    for o in meshes:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        loose_v += sum(1 for v in bm.verts if not v.link_faces)
        bm.free()
        for p in o.data.polygons:
            if p.material_index < 0 or p.material_index >= len(o.data.materials) or o.data.materials[p.material_index] is None:
                missing_mats += 1
    unpacked = sum(1 for im in bpy.data.images if im.packed_file is None and im.source == "FILE")

    assert stale_cn == 0, f"stale custom_normal: {stale_cn}"
    assert loose_v == 0, f"loose verts: {loose_v}"
    assert missing_mats == 0, f"missing mats: {missing_mats}"
    assert unpacked == 0, f"unpacked images: {unpacked}"
    print(f"QA_GATE_PASS objects={len(meshes)} custom_normals=0 loose_verts=0 missing_mats=0 unpacked=0")

    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    print("SAVED_BLEND:", out_blend)

    if not args.no_render and args.building.upper() == "ARCHI":
        render_qa_suite(scene, qa_dir)
    print("ALL_HANDLERS_DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
