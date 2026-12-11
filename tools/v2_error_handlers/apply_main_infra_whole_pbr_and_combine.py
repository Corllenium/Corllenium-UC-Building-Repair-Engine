"""Upgrade MAIN_INFRA_WHOLE v1.4.2 to Campus Studio PBR (matched to all 25 original textures)
and integrate cleanly into the Full 8-Building UC Campus master (.blend ALL8 v2.0.2).

Run headless via:
  "C:\Program Files\Blender Foundation\Blender 5.1\blender.exe" -b --factory-startup --python tools/v2_error_handlers/apply_main_infra_whole_pbr_and_combine.py
"""
from __future__ import annotations

import json
import math
import pathlib
import re
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

THIS_DIR = pathlib.Path(__file__).resolve().parent
MAIN_05_HANDLERS = pathlib.Path(r"D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\tools\v2_error_handlers")
for p in (str(THIS_DIR), str(MAIN_05_HANDLERS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from h04_local_uvs_and_solid_colors import (  # noqa: E402
    apply_local_metric_box_uvs,
    load_uc_tile_sizes,
    sync_materials_and_colorspaces,
)
from build_campus_building_clean_pbr import (  # noqa: E402
    ARCHI_MAT_NAMES,
    ARCHI_V23_BLEND,
    GYM_EXTRA_MAT_NAMES,
    GYM_V10_BLEND,
    _enhance_amber_concrete_texture,
)

WHOLE_DIR = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\MAIN_INFRA_WHOLE\Whole_Building"
)
IN_WHOLE_BLEND = WHOLE_DIR / "MAIN_INFRA_WHOLE_Building.blend"
OUT_WHOLE_GLB = WHOLE_DIR / "MAIN_INFRA_WHOLE_Building.glb"
OUT_STANDALONE_PBR_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-MainInfra-Whole-CleanPBR-v1.4.2-20261211.blend"
)
IN_ALL8_V19_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Campus-Repaired-Combined-ALL8-FullCampus-v1.9.0-20261209.blend"
)
OUT_ALL8_V20_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.2-20261211.blend"
)
QA_PBR_DIR = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\main_infra_whole_v142_qa\pbr")
DUP_SUFFIX_RE = re.compile(r"\.\d{3}$")

# Exact 25-material original-texture-faithful PBR map (based on measured sRGB & architectural role)
RAW_TO_PBR_MAP = {
    "ltcolored0_-1": "PBR_ARCH_uc_ext_harrison_white",
    "littletiles_ltcolored0_-1": "PBR_ARCH_uc_ext_harrison_white",
    "concrete_white_-1": "PBR_ARCH_uc_ext_harrison_white",
    "minecraft_concrete_white_-1": "PBR_ARCH_uc_ext_harrison_white",
    "hardened_clay_top_white_-1": "PBR_ARCH_uc_ext_harrison_white",
    "minecraft_hardened_clay_top_white_-1": "PBR_ARCH_uc_ext_harrison_white",
    "quartz_block_side_-1": "PBR_ARCH_uc_ext_harrison_white",
    "minecraft_quartz_block_side_-1": "PBR_ARCH_uc_ext_harrison_white",
    "quartz_block_top_-1": "PBR_ARCH_uc_floor_ceramic_40cm",
    "minecraft_quartz_block_top_-1": "PBR_ARCH_uc_floor_ceramic_40cm",
    "quartz_block_bottom_-1": "PBR_ARCH_uc_ceiling_6f_cove_drywall",
    "minecraft_quartz_block_bottom_-1": "PBR_ARCH_uc_ceiling_6f_cove_drywall",
    "concrete_white_-15579874": "PBR_ARCH_uc_plinth_uc_darkgreen",
    "minecraft_concrete_white_-15579874": "PBR_ARCH_uc_plinth_uc_darkgreen",
    "concrete_yellow_-15579874": "PBR_ARCH_uc_plinth_uc_darkgreen",
    "minecraft_concrete_yellow_-15579874": "PBR_ARCH_uc_plinth_uc_darkgreen",
    "concrete_white_-15574983": "PBR_GYM_uc_accent_uc_sagegreen",
    "minecraft_concrete_white_-15574983": "PBR_GYM_uc_accent_uc_sagegreen",
    "iron_block_-15571947": "PBR_GYM_steel_truss_darkgreen",
    "minecraft_iron_block_-15571947": "PBR_GYM_steel_truss_darkgreen",
    "iron_block_-15579874": "PBR_GYM_steel_truss_darkgreen",
    "minecraft_iron_block_-15579874": "PBR_GYM_steel_truss_darkgreen",
    "iron_block_-15586018": "PBR_ARCH_uc_metal_anodized_dark",
    "minecraft_iron_block_-15586018": "PBR_ARCH_uc_metal_anodized_dark",
    "iron_block_-13421761": "PBR_ARCH_uc_metal_anodized_dark",
    "minecraft_iron_block_-13421761": "PBR_ARCH_uc_metal_anodized_dark",
    "concrete_gray_-1": "PBR_ARCH_uc_ext_harrison_charcoal",
    "minecraft_concrete_gray_-1": "PBR_ARCH_uc_ext_harrison_charcoal",
    "stone_andesite_smooth_-1": "PBR_ARCH_uc_stone_granite_grey",
    "minecraft_stone_andesite_smooth_-1": "PBR_ARCH_uc_stone_granite_grey",
    "ltstone_-1": "PBR_ARCH_uc_stone_granite_grey",
    "littletiles_ltstone_-1": "PBR_ARCH_uc_stone_granite_grey",
    "sandstone_smooth_-1": "PBR_ARCH_uc_stone_granite_grey",
    "minecraft_sandstone_smooth_-1": "PBR_ARCH_uc_stone_granite_grey",
    "sandstone_top_-1": "PBR_ARCH_uc_stone_granite_grey",
    "minecraft_sandstone_top_-1": "PBR_ARCH_uc_stone_granite_grey",
    "planks_acacia_-3835567": "PBR_ARCH_uc_room_wood_plank_warm",
    "minecraft_planks_acacia_-3835567": "PBR_ARCH_uc_room_wood_plank_warm",
    "hardened_clay_-1": "PBR_ARCH_uc_room_wood_plank_warm",
    "minecraft_hardened_clay_-1": "PBR_ARCH_uc_room_wood_plank_warm",
    "hardened_clay_top_-1": "PBR_ARCH_uc_room_wood_plank_warm",
    "minecraft_hardened_clay_top_-1": "PBR_ARCH_uc_room_wood_plank_warm",
    "concrete_yellow_-1": "PBR_GYM_railing_safety_amber",
    "minecraft_concrete_yellow_-1": "PBR_GYM_railing_safety_amber",
    "concrete_white_-9716": "PBR_GYM_railing_safety_amber",
    "minecraft_concrete_white_-9716": "PBR_GYM_railing_safety_amber",
    "concrete_white_-24564": "PBR_GYM_railing_safety_amber",
    "minecraft_concrete_white_-24564": "PBR_GYM_railing_safety_amber",
    "glass_white_-1": "PBR_ARCH_glass_architectural_clear",
    "minecraft_glass_white_-1": "PBR_ARCH_glass_architectural_clear",
}

SUPERSTRUCTURE_TO_REPLACE = (
    "Main_Infrustructure_2nd_floor",
    "Main_Infrustructure_Building",
    "Main_Infra_Shield_Frontage",
    "Main_Infra_Roof_Ceiling",
    "Sciene_A_Floor_plan_2_obj",
    "Sciene_A_Floor_plan_3_obj",
    "Sciene_A_Floor_plan_4_obj",
    "Sciene_A_Floor_plan_5_obj",
    "Sciene_A_Floor_plan_6_obj",
)


def _append_campus_pbr_materials() -> dict[str, bpy.types.Material]:
    mats: dict[str, bpy.types.Material] = {}
    for bp, names in ((ARCHI_V23_BLEND, ARCHI_MAT_NAMES), (GYM_V10_BLEND, GYM_EXTRA_MAT_NAMES)):
        with bpy.data.libraries.load(str(bp), link=False) as (df, dt):
            dt.materials = [m for m in names if m in df.materials]
        for n in names:
            m = bpy.data.materials.get(n)
            assert m is not None, f"Failed to append PBR material {n} from {bp}"
            mats[n] = m
    _enhance_amber_concrete_texture(
        mats["PBR_GYM_railing_safety_amber"],
        mats["PBR_ARCH_uc_ext_harrison_white"],
    )
    return mats


def _resolve_target_pbr(mat: bpy.types.Material | None) -> str:
    if mat is None:
        return "PBR_ARCH_uc_ext_harrison_white"
    key = DUP_SUFFIX_RE.sub("", mat.name).lower()
    if key in RAW_TO_PBR_MAP:
        return RAW_TO_PBR_MAP[key]
    if mat.node_tree:
        for nd in mat.node_tree.nodes:
            if nd.type == "TEX_IMAGE" and nd.image is not None:
                imk = DUP_SUFFIX_RE.sub("", nd.image.name).lower().replace(".png", "")
                if imk in RAW_TO_PBR_MAP:
                    return RAW_TO_PBR_MAP[imk]
    raise KeyError(f"Unmapped raw material: {mat.name}")


def _setup_eevee_daylight(scene: bpy.types.Scene) -> bpy.types.Object:
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 760
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.use_compositing = False
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Medium Contrast"
        scene.view_settings.exposure = 0.0
    except Exception:
        pass

    world = bpy.data.worlds.new("QA_PBR_World")
    scene.world = world
    world.use_nodes = True
    wt = world.node_tree
    wt.nodes.clear()
    wo = wt.nodes.new("ShaderNodeOutputWorld")
    wb = wt.nodes.new("ShaderNodeBackground")
    wb.inputs["Color"].default_value = (0.64, 0.75, 0.88, 1.0)
    wb.inputs["Strength"].default_value = 0.50
    wt.links.new(wb.outputs["Background"], wo.inputs["Surface"])

    for idx, (rot_deg, energy) in enumerate((((48, 0, -38), 2.3), ((45, 0, 142), 1.0))):
        sd = bpy.data.lights.new(f"QA_PBR_Sun_{idx}", type="SUN")
        sd.energy = energy
        sd.angle = math.radians(1.8)
        so = bpy.data.objects.new(f"QA_PBR_Sun_{idx}", sd)
        so.rotation_euler = tuple(math.radians(a) for a in rot_deg)
        scene.collection.objects.link(so)

    cd = bpy.data.cameras.new("QA_PBR_Cam")
    cd.clip_start = 0.2
    cd.clip_end = 1500.0
    cam = bpy.data.objects.new("QA_PBR_Cam", cd)
    scene.collection.objects.link(cam)
    scene.camera = cam
    return cam


def _aim(cam: bpy.types.Object, eye, tgt, lens: float = 34.0) -> None:
    cam.data.lens = lens
    cam.location = Vector(eye)
    cam.rotation_euler = (Vector(tgt) - Vector(eye)).to_track_quat("-Z", "Y").to_euler()


def _set_view3d_material_mode() -> None:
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


def upgrade_standalone_pbr() -> dict[str, object]:
    print(f"[PBR 1/2] Opening {IN_WHOLE_BLEND}", flush=True)
    bpy.ops.wm.open_mainfile(filepath=str(IN_WHOLE_BLEND))
    obj = bpy.data.objects["MAIN_INFRA_WHOLE_Building"]

    # Purge existing lights/world if any
    for ob in list(bpy.data.objects):
        if ob is not obj:
            bpy.data.objects.remove(ob, do_unlink=True)
    if bpy.context.scene.world is not None:
        bpy.context.scene.world = None

    pbr_mats = _append_campus_pbr_materials()
    mapping_log: dict[str, str] = {}
    for idx, mat in enumerate(list(obj.data.materials)):
        target_name = _resolve_target_pbr(mat)
        mapping_log[mat.name if mat else f"slot_{idx}"] = target_name
        obj.data.materials[idx] = pbr_mats[target_name]

    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    try:
        bpy.ops.object.material_slot_remove_unused()
    except Exception:
        pass

    # Merge any duplicate material slots pointing to the same PBR material
    unique_mats = []
    remap_idx = {}
    for idx, m in enumerate(obj.data.materials):
        if m not in unique_mats:
            unique_mats.append(m)
        remap_idx[idx] = unique_mats.index(m)
    for p in obj.data.polygons:
        p.material_index = remap_idx[p.material_index]
    obj.data.materials.clear()
    for m in unique_mats:
        obj.data.materials.append(m)

    # Apply crisp building-local metric box UVs directly in standalone local coordinates
    uc_tiles = load_uc_tile_sizes()
    apply_local_metric_box_uvs(obj, uc_tiles, local_angle_rad=0.0, local_origin=(0.0, 0.0, 0.0))

    sync_materials_and_colorspaces()
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    bpy.ops.file.pack_all()

    invalid = bool(obj.data.validate(verbose=False))
    unpacked = sum(1 for im in bpy.data.images if im.packed_file is None and im.source == "FILE")
    assert not invalid, "Standalone PBR mesh.validate() returned True"
    assert unpacked == 0, f"Unpacked images in standalone PBR: {unpacked}"

    _set_view3d_material_mode()

    OUT_STANDALONE_PBR_BLEND.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_STANDALONE_PBR_BLEND))
    bpy.ops.wm.save_as_mainfile(filepath=str(IN_WHOLE_BLEND))

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.gltf(
        filepath=str(OUT_WHOLE_GLB),
        export_format="GLB",
        use_selection=True,
        export_yup=True,
        export_materials="EXPORT",
        export_texcoords=True,
        export_normals=True,
    )

    # Render standalone PBR QA views (before moving to campus)
    QA_PBR_DIR.mkdir(parents=True, exist_ok=True)
    cam = _setup_eevee_daylight(bpy.context.scene)
    _aim(cam, (64.0, -34.0, 18.0), (46.0, -36.0, 16.0), 32.0)
    bpy.context.scene.render.filepath = str(QA_PBR_DIR / "01_standalone_pbr_east_louvers_tower.png")
    bpy.ops.render.render(write_still=True)

    _aim(cam, (30.0, 0.0, 18.0), (24.0, -21.0, 14.0), 30.0)
    bpy.context.scene.render.filepath = str(QA_PBR_DIR / "02_standalone_pbr_north_diag.png")
    bpy.ops.render.render(write_still=True)

    _aim(cam, (64.0, -45.5, 19.5), (49.0, -44.0, 18.0), 38.0)
    bpy.context.scene.render.filepath = str(QA_PBR_DIR / "02b_standalone_pbr_east_tower_x49.png")
    bpy.ops.render.render(write_still=True)

    _aim(cam, (44.5, -19.5, 27.2), (37.0, -25.8, 30.0), 40.0)
    bpy.context.scene.render.filepath = str(QA_PBR_DIR / "02c_standalone_pbr_north_trough_east_seam.png")
    bpy.ops.render.render(write_still=True)

    _aim(cam, (46.0, -17.0, 36.2), (28.0, -24.5, 33.4), 38.0)
    bpy.context.scene.render.filepath = str(QA_PBR_DIR / "02d_standalone_pbr_north_parapet_green_roof.png")
    bpy.ops.render.render(write_still=True)

    _aim(cam, (46.4, -15.0, 14.3), (45.05, -16.40, 14.0), 60.0)
    bpy.context.scene.render.filepath = str(QA_PBR_DIR / "02e_standalone_pbr_east_groove_corner_45_m16.png")
    bpy.ops.render.render(write_still=True)

    return {
        "standalone_blend": str(OUT_STANDALONE_PBR_BLEND),
        "staging_blend": str(IN_WHOLE_BLEND),
        "staging_glb": str(OUT_WHOLE_GLB),
        "pbr_materials": [m.name for m in obj.data.materials if m],
        "mapping_count": len(mapping_log),
        "mapping": mapping_log,
        "verts": len(obj.data.vertices),
        "polys": len(obj.data.polygons),
        "packed_images": sum(1 for im in bpy.data.images if im.packed_file is not None),
    }


def combine_into_all8_campus() -> dict[str, object]:
    print(f"[PBR 2/2] Opening ALL8 campus {IN_ALL8_V19_BLEND}", flush=True)
    bpy.ops.wm.open_mainfile(filepath=str(IN_ALL8_V19_BLEND))
    scene = bpy.context.scene

    # Measure ALL8 curved shield & roof landmarks for sub-decimetre rigid alignment
    shield = bpy.data.objects["Main_Infra_Shield_Frontage"]
    s_pts = np.array([shield.matrix_world @ v.co for v in shield.data.vertices])
    roof = bpy.data.objects["Main_Infra_Roof_Ceiling"]
    r_pts = np.array([roof.matrix_world @ v.co for v in roof.data.vertices])
    s_center_xy = np.array([0.5 * (s_pts[:, 0].min() + s_pts[:, 0].max()), 0.5 * (s_pts[:, 1].min() + s_pts[:, 1].max())])
    r_z_max = float(r_pts[:, 2].max())

    # Append PBR MAIN_INFRA_WHOLE_Building cleanly
    with bpy.data.libraries.load(str(OUT_STANDALONE_PBR_BLEND), link=False) as (df, dt):
        dt.objects = ["MAIN_INFRA_WHOLE_Building"]
    new_obj = bpy.data.objects.get("MAIN_INFRA_WHOLE_Building")
    assert new_obj is not None, "Failed to append MAIN_INFRA_WHOLE_Building"

    col_mi = bpy.data.collections["BLD_MAIN_INFRA"]
    col_mi.objects.link(new_obj)

    w_pts = np.array([v.co for v in new_obj.data.vertices])
    ang = math.pi * 0.5 + math.atan(1.0 / 3.0)
    ca, sa = math.cos(ang), math.sin(ang)

    # Rotate louver region vertices to lock XY centroid onto ALL8 Main_Infra_Shield_Frontage
    l_mask = (w_pts[:, 2] >= 11.0) & (w_pts[:, 0] >= 41.75) & (w_pts[:, 1] >= -39.01) & (w_pts[:, 1] <= -16.24)
    wl = w_pts[l_mask]
    rx = wl[:, 0] * ca - wl[:, 1] * sa
    ry = wl[:, 0] * sa + wl[:, 1] * ca
    rot_s_cen = np.array([0.5 * (rx.min() + rx.max()), 0.5 * (ry.min() + ry.max())])
    tx, ty = float(s_center_xy[0] - rot_s_cen[0]), float(s_center_xy[1] - rot_s_cen[1])
    tz = 33.2000  # Exact Courtyard Z=36.200 (pillar base 3.0 -> 36.200, roof 34.0 -> 67.200)

    M_rigid = Matrix.Translation(Vector((tx, ty, tz))) @ Matrix.Rotation(ang, 4, "Z")
    new_obj.data.transform(M_rigid)
    new_obj.matrix_world = Matrix.Identity(4)
    new_obj.data.update()

    # Quantify alignment vs landmarks before removing old superstructure
    aligned_pts = np.array([v.co for v in new_obj.data.vertices])
    a_louver = aligned_pts[l_mask]
    a_s_cen = np.array([0.5 * (a_louver[:, 0].min() + a_louver[:, 0].max()), 0.5 * (a_louver[:, 1].min() + a_louver[:, 1].max())])
    shield_err = float(np.linalg.norm(a_s_cen - s_center_xy))
    roof_err = abs(float(aligned_pts[:, 2].max()) - r_z_max)
    assert shield_err <= 0.35, f"Shield alignment err too high: {shield_err:.3f}m"
    assert roof_err <= 0.15, f"Roof Z err too high: {roof_err:.3f}m"
    print(f"ALIGNMENT_VERIFIED: rot_deg={math.degrees(ang):.4f} t=({tx:.4f},{ty:.4f},{tz:.4f}) shield_err={shield_err:.4f}m roof_z_err={roof_err:.4f}m", flush=True)

    # Remove old MAIN_INFRA superstructure while keeping 1st_floor (basement/ground Z=30.2..35.2),
    # West_Connector, SKP_Bridge_Only, Courtyard_Center_Ground_Tiles, and all 7 other buildings!
    removed_old = []
    for old_name in SUPERSTRUCTURE_TO_REPLACE:
        ob = bpy.data.objects.get(old_name)
        if ob is not None:
            removed_old.append(old_name)
            bpy.data.objects.remove(ob, do_unlink=True)

    all_meshes = [o for o in scene.objects if o.type == "MESH"]
    # Deduplicate any shared PBR_* materials (.001/.002 -> canonical base)
    deduped = 0
    for o in all_meshes:
        me = o.data
        for idx, mat in enumerate(list(me.materials)):
            if mat and DUP_SUFFIX_RE.search(mat.name):
                base = bpy.data.materials.get(DUP_SUFFIX_RE.sub("", mat.name))
                if base is not None and base != mat:
                    me.materials[idx] = base
                    deduped += 1
        me.update()

    sync_materials_and_colorspaces()
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    bpy.ops.file.pack_all()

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
    unpacked = sum(1 for im in bpy.data.images if im.packed_file is None and im.source == "FILE")
    dup_pbr = [m.name for m in bpy.data.materials if m.users > 0 and m.name.startswith("PBR_") and DUP_SUFFIX_RE.search(m.name)]
    assert loose_v == 0, f"ALL8 loose verts={loose_v}"
    assert missing_mats == 0, f"ALL8 missing mats={missing_mats}"
    assert unpacked == 0, f"ALL8 unpacked={unpacked}"
    assert not dup_pbr, f"ALL8 dup PBR={dup_pbr}"

    _set_view3d_material_mode()
    OUT_ALL8_V20_BLEND.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_ALL8_V20_BLEND))
    print(f"SAVED_ALL8_V20: {OUT_ALL8_V20_BLEND} objs={len(all_meshes)} deduped={deduped}", flush=True)

    # Render 4 combined campus EEVEE PBR QA views (without saving lights into OUT_ALL8_V20_BLEND)
    pts = [o.matrix_world @ Vector(c) for o in all_meshes for c in o.bound_box]
    bmin = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    bmax = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    ctr = (bmin + bmax) * 0.5
    span = max(bmax.x - bmin.x, bmax.y - bmin.y, bmax.z - bmin.z)

    cam = _setup_eevee_daylight(scene)
    shots = [
        ("03_all8_harrison_facade_main_infra.png", (18.0, -492.0, 62.0), (52.0, -545.0, 48.0), 28.0),
        ("04_all8_govpack_south.png", (bmin.x - 0.50 * span, bmin.y - 0.60 * span, bmax.z + 32.0), ctr, 24.0),
        ("05_all8_aerial_full_campus.png", (bmax.x + 0.35 * span, bmin.y - 0.65 * span, bmax.z + 65.0), ctr, 25.0),
        ("06_all8_main_infra_seams_courtyard.png", (92.0, -562.0, 48.0), (50.0, -545.0, 44.0), 32.0),
    ]
    for fn, eye, tgt, lens in shots:
        _aim(cam, eye, tgt, lens)
        scene.render.filepath = str(QA_PBR_DIR / fn)
        bpy.ops.render.render(write_still=True)

    return {
        "all8_blend": str(OUT_ALL8_V20_BLEND),
        "objects": len(all_meshes),
        "bld_main_infra_objects": [o.name for o in col_mi.objects],
        "removed_old_superstructure": removed_old,
        "alignment_deg": round(math.degrees(ang), 6),
        "translation": [round(tx, 4), round(ty, 4), round(tz, 4)],
        "shield_center_err_m": round(shield_err, 4),
        "roof_z_err_m": round(roof_err, 4),
        "deduped_slots": deduped,
        "qa_dir": str(QA_PBR_DIR),
    }


def main() -> int:
    s1 = upgrade_standalone_pbr()
    s2 = combine_into_all8_campus()
    summary = {"standalone_pbr": s1, "combined_all8": s2}
    out_json = QA_PBR_DIR / "pbr_and_combine_summary.json"
    out_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("PBR_AND_COMBINE_DONE:", json.dumps(summary), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
