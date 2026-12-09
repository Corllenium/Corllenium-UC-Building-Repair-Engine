"""Assemble verified repaired buildings (ARCHI + GYM + MAIN_INFRA + PE) into a clean combined campus .blend."""
from __future__ import annotations

import math
import pathlib
import re
import sys
import bmesh
import bpy
from mathutils import Vector

THIS_DIR = pathlib.Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from h04_local_uvs_and_solid_colors import sync_materials_and_colorspaces  # noqa: E402

BUILDING_SOURCES: list[tuple[str, pathlib.Path, tuple[str, ...]]] = [
    (
        "BLD_ARCHI",
        pathlib.Path(
            r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Architecture-Only-BaselineV1-PatchedClean-PBR-v2.3.0-20261208.blend"
        ),
        ("Arch_", "Architecture_emergency_stairs"),
    ),
    (
        "BLD_GYM",
        pathlib.Path(
            r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Gymnasium-Only-BaselineV1-CleanPBR-v1.0.0-20261208.blend"
        ),
        ("Gymnasium_",),
    ),
    (
        "BLD_MAIN_INFRA",
        pathlib.Path(
            r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-MainInfra-Full-StudioFixed-CleanPBR-v2.10.0-20261209.blend"
        ),
        ("Main_Infrustructure_", "Main_Infra_", "Sciene_A_"),
    ),
    (
        "BLD_BRIDGE_PLATFORM",
        pathlib.Path(
            r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-MainInfra-Full-StudioFixed-CleanPBR-v2.10.0-20261209.blend"
        ),
        ("SKP_Bridge_", "Courtyard_Center_Ground_Tiles"),
    ),
    (
        "BLD_PE",
        pathlib.Path(
            r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-PE-Only-BaselineV1-CleanPBR-v1.0.0-20261208.blend"
        ),
        ("PE_", "PE "),
    ),
    (
        "BLD_MAIN",
        pathlib.Path(
            r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-MAIN-Only-BaselineV1-CleanPBR-v1.0.0-20261208.blend"
        ),
        ("MAIN_BUILDING", "Main_1", "Main_2", "Main_3", "Main_6", "Main_7", "Main_8"),
    ),
    (
        "BLD_EDS",
        pathlib.Path(
            r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-EDS-Only-BaselineV1-CleanPBR-v1.0.0-20261208.blend"
        ),
        ("EDS_", "Eds_"),
    ),
    (
        "BLD_CHTM",
        pathlib.Path(
            r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-CHTM-Only-BaselineV1-CleanPBR-v1.0.0-20261208.blend"
        ),
        ("CHTM_", "Chtm_"),
    ),
    (
        "BLD_BRS",
        pathlib.Path(
            r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-BRS-Only-BaselineV1-CleanPBR-v1.0.0-20261208.blend"
        ),
        ("BRS_",),
    ),
]

OUT_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Campus-Repaired-Combined-ALL8-FullCampus-v1.8.0-20261209.blend"
)
QA_DIR = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\campus_combined_all8_v18\qa")
DUP_SUFFIX_RE = re.compile(r"\.\d{3}$")


def _col_bbox(col: bpy.types.Collection) -> tuple[float, float, float, float, float, float]:
    pts = [o.matrix_world @ Vector(c) for o in col.objects if o.type == "MESH" for c in o.bound_box]
    return (
        min(p.x for p in pts),
        max(p.x for p in pts),
        min(p.y for p in pts),
        max(p.y for p in pts),
        min(p.z for p in pts),
        max(p.z for p in pts),
    )


def _aim(cam_obj: bpy.types.Object, pos, tgt, lens: float) -> None:
    cam_obj.data.lens = lens
    p = Vector(pos)
    t = Vector(tgt)
    cam_obj.location = p
    cam_obj.rotation_euler = (t - p).to_track_quat("-Z", "Y").to_euler()


def _render_qa_views(scene: bpy.types.Scene, all_meshes: list[bpy.types.Object], qa_dir: pathlib.Path) -> None:
    qa_dir.mkdir(parents=True, exist_ok=True)
    cam_d = bpy.data.cameras.new("QA_COMB_Cam")
    cam_d.clip_start = 0.5
    cam_d.clip_end = 1500.0
    cam_obj = bpy.data.objects.new("QA_COMB_Cam", cam_d)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    pts = [o.matrix_world @ Vector(c) for o in all_meshes for c in o.bound_box]
    bmin = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    bmax = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    ctr = (bmin + bmax) * 0.5
    span = max(bmax.x - bmin.x, bmax.y - bmin.y, bmax.z - bmin.z)

    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"

    # EEVEE balanced Baguio daylight QA views
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.use_compositing = False
    try:
        scene.use_nodes = False
    except Exception:
        pass
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Medium Contrast"
        scene.view_settings.exposure = 0.0
        scene.view_settings.gamma = 1.0
    except Exception:
        pass
    if hasattr(scene, "eevee") and hasattr(scene.eevee, "shadow_resolution_scale"):
        scene.eevee.shadow_resolution_scale = 0.5

    world = bpy.data.worlds.new("QA_COMB_World")
    scene.world = world
    world.use_nodes = True
    wt = world.node_tree
    wt.nodes.clear()
    wo = wt.nodes.new("ShaderNodeOutputWorld")
    wb = wt.nodes.new("ShaderNodeBackground")
    wb.inputs["Color"].default_value = (0.64, 0.75, 0.88, 1.0)
    wb.inputs["Strength"].default_value = 0.45
    wt.links.new(wb.outputs["Background"], wo.inputs["Surface"])

    sun_d = bpy.data.lights.new("QA_COMB_Sun", type="SUN")
    sun_d.energy = 2.2
    sun_d.angle = math.radians(1.8)
    sun = bpy.data.objects.new("QA_COMB_Sun", sun_d)
    sun.rotation_euler = (math.radians(48.0), 0.0, math.radians(-38.0))
    scene.collection.objects.link(sun)

    _aim(cam_obj, (-18.0, bmax.y + 88.0, bmax.z + 28.0), (ctr.x, ctr.y, ctr.z * 0.85), 24.0)
    scene.render.filepath = str(qa_dir / "all8_01_harrison_facade_eevee.png")
    bpy.ops.render.render(write_still=True)
    print("RENDERED_QA:", scene.render.filepath, flush=True)

    _aim(cam_obj, (bmin.x - 0.55 * span, bmin.y - 0.65 * span, bmax.z + 32.0), ctr, 24.0)
    scene.render.filepath = str(qa_dir / "all8_02_govpack_south_eevee.png")
    bpy.ops.render.render(write_still=True)
    print("RENDERED_QA:", scene.render.filepath, flush=True)

    _aim(cam_obj, (bmax.x + 0.35 * span, bmin.y - 0.65 * span, bmax.z + 65.0), ctr, 25.0)
    scene.render.filepath = str(qa_dir / "all8_03_aerial_full_campus_eevee.png")
    bpy.ops.render.render(write_still=True)
    print("RENDERED_QA:", scene.render.filepath, flush=True)

    # Workbench SOLID view
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.type = "SOLID"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "MATERIAL"
    scene.display.shading.show_backface_culling = False
    scene.display.shading.show_shadows = False
    scene.display.shading.show_cavity = True
    _aim(cam_obj, (bmax.x + 0.35 * span, bmin.y - 0.65 * span, bmax.z + 65.0), ctr, 25.0)
    scene.render.filepath = str(qa_dir / "all8_04_aerial_full_campus_solid.png")
    bpy.ops.render.render(write_still=True)
    print("RENDERED_QA:", scene.render.filepath, flush=True)


def main() -> int:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    collections: dict[str, bpy.types.Collection] = {}
    all_meshes: list[bpy.types.Object] = []

    for col_name, blend_path, prefixes in BUILDING_SOURCES:
        assert blend_path.is_file(), f"Missing building source: {blend_path}"
        col = bpy.data.collections.new(col_name)
        scene.collection.objects  # ensure scene initialized
        scene.collection.children.link(col)
        collections[col_name] = col

        with bpy.data.libraries.load(str(blend_path), link=False) as (df, dt):
            dt.objects = [
                n for n in sorted(df.objects)
                if any(n.startswith(p) for p in prefixes)
            ]

        appended = [o for o in dt.objects if o is not None and o.type == "MESH"]
        for obj in appended:
            col.objects.link(obj)
            all_meshes.append(obj)
        print(f"APPENDED {col_name}: count={len(appended)} objs={[o.name for o in appended]}", flush=True)

    # Deduplicate shared PBR_* materials (.001/.002 -> canonical base material)
    deduped_slots = 0
    for obj in all_meshes:
        me = obj.data
        for idx, mat in enumerate(list(me.materials)):
            if mat is None:
                continue
            if DUP_SUFFIX_RE.search(mat.name):
                base_name = DUP_SUFFIX_RE.sub("", mat.name)
                base_mat = bpy.data.materials.get(base_name)
                if base_mat is not None and base_mat != mat:
                    me.materials[idx] = base_mat
                    deduped_slots += 1
        me.update()

    from build_campus_building_clean_pbr import _apply_curved_pillar_smooth_shading  # noqa: E402
    campus_smooth_total = 0
    for obj in all_meshes:
        campus_smooth_total += _apply_curved_pillar_smooth_shading(obj)
    print(f"CAMPUS_ALL8_CURVED_PILLAR_SMOOTH total_faces={campus_smooth_total}", flush=True)

    sync_materials_and_colorspaces()
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    bpy.ops.file.pack_all()

    # Strict QA checks
    expected_counts = {
        "BLD_ARCHI": 8,
        "BLD_GYM": 5,
        "BLD_MAIN_INFRA": 11,
        "BLD_BRIDGE_PLATFORM": 2,
        "BLD_PE": 9,
        "BLD_MAIN": 8,
        "BLD_EDS": 11,
        "BLD_CHTM": 12,
        "BLD_BRS": 14,
    }
    assert len(all_meshes) == 80, f"Expected 80 mesh objects, got {len(all_meshes)}"
    for col_name, exp_cnt in expected_counts.items():
        got_cnt = len(collections[col_name].objects)
        assert got_cnt == exp_cnt, f"Expected {exp_cnt} objects in {col_name}, got {got_cnt}"

    stale_cn = sum(1 for o in all_meshes if any("custom_normal" in a.name.lower() for a in o.data.attributes))
    loose_v = 0
    missing_mats = 0
    for o in all_meshes:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        loose_v += sum(1 for v in bm.verts if not v.link_faces)
        bm.free()
        for p in o.data.polygons:
            if p.material_index < 0 or p.material_index >= len(o.data.materials) or o.data.materials[p.material_index] is None:
                missing_mats += 1

    active_mats = [m for m in bpy.data.materials if m.users > 0]
    dup_pbr = [m.name for m in active_mats if m.name.startswith("PBR_") and DUP_SUFFIX_RE.search(m.name)]
    unpacked = sum(1 for im in bpy.data.images if im.packed_file is None and im.source == "FILE")

    assert stale_cn == 0, f"stale custom_normal: {stale_cn}"
    assert loose_v == 0, f"loose verts: {loose_v}"
    assert missing_mats == 0, f"missing mats: {missing_mats}"
    assert not dup_pbr, f"duplicate PBR materials in use: {dup_pbr}"
    assert unpacked == 0, f"unpacked images: {unpacked}"

    for col_name in expected_counts:
        bb = _col_bbox(collections[col_name])
        print(f"{col_name}_BBOX: {[round(v, 2) for v in bb]}", flush=True)
    print(
        f"COMBINED_QA_PASS objects={len(all_meshes)} mats_in_use={len(active_mats)} "
        f"deduped_slots={deduped_slots} dup_pbr=0 lights=0 world=0 unpacked=0",
        flush=True,
    )

    for scr in bpy.data.screens:
        for area in scr.areas:
            if area.type != "VIEW_3D":
                continue
            for space in area.spaces:
                if space.type == "VIEW_3D":
                    try:
                        space.shading.type = "MATERIAL"
                        space.shading.use_scene_lights = False
                        space.shading.use_scene_world = False
                    except Exception:
                        pass

    OUT_BLEND.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_BLEND))
    print("SAVED_COMBINED_BLEND:", OUT_BLEND, flush=True)

    _render_qa_views(scene, all_meshes, QA_DIR)
    print("ALL_COMBINED_DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
