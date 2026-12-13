r"""Upgrade MAIN_INFRA_WHOLE v1.4.9 (1F Gym-MainInfra connector + North trough inline angle + 12 Campus PBR
+ SKP_Bridge_Only duplicate cleanup + 4F red track floor + West platform bridge + connected white ceilings)
and integrate cleanly into the Full 8-Building UC Campus master (.blend ALL8 v2.0.10, campus-synced UVs
+ NW handrail z-fight cleanup + PE1 flap fix + Courtyard granite alignment + 2F/3F West terrace 0-deg sync
& 3F West parapet stub cut/cap + 3F/2F seam Z-flatten/overlap trim + BRS 5F bridge gap closure &
courtyard/BRS-MainInfra concrete wall cladding + Arch missing stair risers + campus-wide ceiling unification
+ white floor-line/coplanar dissolve + sharp_edge cleanup).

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
IN_CLEAN_POLY_OBJ = WHOLE_DIR / "MAIN_INFRA_WHOLE_Building.clean_poly.obj"
IN_MAIN_INFRA_V2_1F_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\BUILDINGS\MAIN_INFRA_EngineV2.blend"
)
IN_WHOLE_BLEND = WHOLE_DIR / "MAIN_INFRA_WHOLE_Building.blend"
OUT_WHOLE_GLB = WHOLE_DIR / "MAIN_INFRA_WHOLE_Building.glb"
OUT_STANDALONE_PBR_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-MainInfra-Whole-CleanPBR-v1.4.12-20261212.blend"
)
OUT_CANONICAL_ALIAS_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\BUILDINGS\MAIN_INFRA_WHOLE_EngineV2.blend"
)
_IN_ALL8_BASELINES = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\_BASELINES\UC-Campus-Repaired-Combined-ALL8-FullCampus-v1.9.0-20261209.blend"
)
_IN_ALL8_ROOT = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Campus-Repaired-Combined-ALL8-FullCampus-v1.9.0-20261209.blend"
)
IN_ALL8_V19_BLEND = _IN_ALL8_BASELINES if _IN_ALL8_BASELINES.is_file() else _IN_ALL8_ROOT
OUT_ALL8_V20_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.18-20261212.blend"
)
QA_PBR_DIR = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\main_infra_whole_v1412_all8v2018_qa\pbr")
DUP_SUFFIX_RE = re.compile(r"\.\d{3}$")

CAMPUS_ROT_RAD = math.pi * 0.5 + math.atan(1.0 / 3.0)
CAMPUS_T_EXACT = Vector((31.747412, -585.252808, 33.200000))
M_CAMPUS_EXACT = Matrix.Translation(CAMPUS_T_EXACT) @ Matrix.Rotation(CAMPUS_ROT_RAD, 4, "Z")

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
    "Main_Infrustructure_1st_floor",
    "Main_Infrustructure_2nd_floor",
    "Main_Infrustructure_Building",
    "Main_Infrustructure_West_Connector",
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
    gym_names = list(dict.fromkeys(list(GYM_EXTRA_MAT_NAMES) + ["PBR_GYM_court_track_red"]))
    for bp, names in ((ARCHI_V23_BLEND, ARCHI_MAT_NAMES), (GYM_V10_BLEND, gym_names)):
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
    clean_name = DUP_SUFFIX_RE.sub("", mat.name)
    key = clean_name.lower()
    if key.startswith("pbr_"):
        return clean_name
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


def _build_gym_1f_connector_section_bmesh(obj: bpy.types.Object) -> tuple[int, int]:
    """Rebuild the missing 1F Gymnasium <-> Main Infra connector strip (lY=[-50,-49])
    and North Harrison Road closing wall + sloped stone plinth from the original build baseline.

    Operates in MAIN_INFRA_WHOLE_Building local coordinates (Z=0 is world 33.20m; 1F Z=[-3,+2]),
    after PBR material deduplication and before seam welding / metric UV projection.
    """
    mat_idx: dict[str, int] = {}
    for idx, m in enumerate(obj.data.materials):
        if m is not None:
            mat_idx[m.name] = idx
    required_mats = (
        "PBR_ARCH_uc_floor_ceramic_40cm",
        "PBR_ARCH_uc_ext_harrison_white",
        "PBR_ARCH_uc_plinth_uc_darkgreen",
        "PBR_ARCH_uc_stone_granite_grey",
    )
    for mname in required_mats:
        assert mname in mat_idx, f"Missing required Campus PBR material {mname} on {obj.name}: {list(mat_idx)}"

    m_floor = mat_idx["PBR_ARCH_uc_floor_ceramic_40cm"]
    m_white = mat_idx["PBR_ARCH_uc_ext_harrison_white"]
    m_green = mat_idx["PBR_ARCH_uc_plinth_uc_darkgreen"]
    m_stone = mat_idx["PBR_ARCH_uc_stone_granite_grey"]

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    lay = bm.faces.layers.int.get("smooth_pillar_flag")
    bm.faces.ensure_lookup_table()

    # Delete existing exterior end faces that become sealed internal diaphragms once the connector is attached:
    # 1) Main Infra 1F -Y foundation band at lY=-49.00, lZ=[-3.00,-2.00], lX=[6.00,45.25]
    # 2) Main Infra 1F +X outer wall at lX=45.25, lY=[-49.00,-43.00], lZ=[-3.00,+2.00]
    # 3) Main Infra 1F -X foundation band at lX=6.00, lY=[-49.00,-48.00], lZ=[-3.00,-2.00]
    to_del = []
    for f in bm.faces:
        vs = [v.co for v in f.verts]
        xs = [float(v.x) for v in vs]
        ys = [float(v.y) for v in vs]
        zs = [float(v.z) for v in vs]
        n = f.normal
        # Case 1: lY == -49.00 foundation rim (lZ in [-3,-2]) covered by corridor floor extension
        if (
            n.y < -0.9
            and abs(min(ys) + 49.0) <= 0.02
            and abs(max(ys) + 49.0) <= 0.02
            and min(zs) >= -3.02
            and max(zs) <= -1.98
            and min(xs) >= 5.95
            and max(xs) <= 45.30
        ):
            to_del.append(f)
            continue
        # Case 2: lX == 45.25 North end wall (lY in [-49,-43], lZ in [-3,+2]) extended to lX=46.00
        if (
            n.x > 0.9
            and abs(min(xs) - 45.25) <= 0.02
            and abs(max(xs) - 45.25) <= 0.02
            and min(ys) >= -49.02
            and max(ys) <= -42.98
            and min(zs) >= -3.02
            and max(zs) <= 2.02
        ):
            to_del.append(f)
            continue
        # Case 3: lX == 6.00, lY in [-49,-48], lZ in [-3,-2] covered by extending South bay to lX=5.00
        if (
            n.x < -0.9
            and abs(min(xs) - 6.00) <= 0.02
            and abs(max(xs) - 6.00) <= 0.02
            and min(ys) >= -49.02
            and max(ys) <= -47.98
            and min(zs) >= -3.02
            and max(zs) <= -1.98
        ):
            to_del.append(f)

    n_removed = len(to_del)
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")
    loose_v = [v for v in bm.verts if not v.link_faces]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")

    n_added = 0
    n_flipped = 0

    def _add_face(coords: list[tuple[float, float, float]], expected_n: Vector, m_id: int) -> None:
        nonlocal n_added, n_flipped
        bvs = [bm.verts.new(Vector(c)) for c in coords]
        f = bm.faces.new(bvs)
        f.normal_update()
        if f.normal.dot(expected_n) < 0.0:
            f.normal_flip()
            f.normal_update()
            n_flipped += 1
        assert f.normal.dot(expected_n) > 0.5, f"Bad normal {f.normal} vs expected {expected_n}"
        f.material_index = m_id
        f.smooth = False
        if lay is not None:
            f[lay] = 0
        n_added += 1

    # 1. Continuous 1F Corridor Ceramic Floor (lZ=-2.00, +Z) bridging Gym (-50) to Main Infra (-49),
    #    plus South-East bay [5.00, 6.00] x [-49.00, -48.00]
    _add_face(
        [(5.00, -50.00, -2.00), (45.25, -50.00, -2.00), (45.25, -49.00, -2.00), (5.00, -49.00, -2.00)],
        Vector((0.0, 0.0, 1.0)),
        m_floor,
    )
    _add_face(
        [(5.00, -49.00, -2.00), (6.00, -49.00, -2.00), (6.00, -48.00, -2.00), (5.00, -48.00, -2.00)],
        Vector((0.0, 0.0, 1.0)),
        m_floor,
    )

    # 2. 1F Foundation Underside Slab (lZ=-3.00, -Z) & Gym-side rim (lY=-50.00, lZ=[-3,-2], -Y)
    _add_face(
        [(5.00, -50.00, -3.00), (5.00, -49.00, -3.00), (46.00, -49.00, -3.00), (46.00, -50.00, -3.00)],
        Vector((0.0, 0.0, -1.0)),
        m_white,
    )
    _add_face(
        [(5.00, -49.00, -3.00), (5.00, -48.00, -3.00), (6.00, -48.00, -3.00), (6.00, -49.00, -3.00)],
        Vector((0.0, 0.0, -1.0)),
        m_white,
    )
    _add_face(
        [(45.25, -49.00, -3.00), (45.25, -43.00, -3.00), (46.00, -43.00, -3.00), (46.00, -49.00, -3.00)],
        Vector((0.0, 0.0, -1.0)),
        m_white,
    )
    # Close Gym-edge foundation rim at lY=-50.00 (lZ=[-3,-2]) so standalone model is watertight
    _add_face(
        [(5.00, -50.00, -3.00), (46.00, -50.00, -3.00), (46.00, -50.00, -2.00), (5.00, -50.00, -2.00)],
        Vector((0.0, -1.0, 0.0)),
        m_white,
    )

    # 3. Two Interior Hallway Doorway Lintels (lY=[-50,-49], lZ=[0,+2])
    for x0, x1 in ((23.25, 23.50), (28.50, 28.75)):
        _add_face([(x0, -50.00, 0.00), (x0, -49.00, 0.00), (x0, -49.00, 2.00), (x0, -50.00, 2.00)], Vector((-1.0, 0.0, 0.0)), m_white)
        _add_face([(x1, -50.00, 0.00), (x1, -50.00, 2.00), (x1, -49.00, 2.00), (x1, -49.00, 0.00)], Vector((1.0, 0.0, 0.0)), m_white)
        _add_face([(x0, -50.00, 0.00), (x1, -50.00, 0.00), (x1, -49.00, 0.00), (x0, -49.00, 0.00)], Vector((0.0, 0.0, -1.0)), m_white)

    # 4. Full-height Interior Corridor Partitions (with -2..-1 darkgreen wainscot, -1..+2 white)
    for x0, x1 in ((9.25, 9.75), (44.00, 44.25)):
        for z0, z1, m_part in ((-2.00, -1.00, m_green), (-1.00, 2.00, m_white)):
            _add_face([(x0, -50.00, z0), (x0, -49.00, z0), (x0, -49.00, z1), (x0, -50.00, z1)], Vector((-1.0, 0.0, 0.0)), m_part)
            _add_face([(x1, -50.00, z0), (x1, -50.00, z1), (x1, -49.00, z1), (x1, -49.00, z0)], Vector((1.0, 0.0, 0.0)), m_part)

    # 5. South Courtyard Slanted Interior Partition & Outer Closing Wall at lX=5.00
    for z0, z1, m_part in ((-2.00, -1.00, m_green), (-1.00, 2.00, m_white)):
        _add_face([(6.125, -50.00, z0), (6.211, -49.00, z0), (6.211, -49.00, z1), (6.125, -50.00, z1)], Vector((-1.0, 0.086, 0.0)), m_part)
        _add_face([(6.375, -50.00, z0), (6.375, -50.00, z1), (6.461, -49.00, z1), (6.461, -49.00, z0)], Vector((1.0, -0.086, 0.0)), m_part)

    # South Courtyard outer wall at lX=5.00 (-X, lY=[-50,-48], lZ=[-3,+2]) + lY=-48.00 return [5.00, 6.297]
    _add_face([(5.00, -50.00, -3.00), (5.00, -48.00, -3.00), (5.00, -48.00, 2.00), (5.00, -50.00, 2.00)], Vector((-1.0, 0.0, 0.0)), m_white)
    _add_face([(5.00, -48.00, -3.00), (6.00, -48.00, -3.00), (6.00, -48.00, -2.00), (5.00, -48.00, -2.00)], Vector((0.0, 1.0, 0.0)), m_white)
    _add_face([(5.00, -48.00, -2.00), (6.297, -48.00, -2.00), (6.297, -48.00, 2.00), (5.00, -48.00, 2.00)], Vector((0.0, 1.0, 0.0)), m_white)

    # 6. North Harrison Road Closing Wall (lX=[45.25, 46.00], lY=[-50,-43]) & Inner Corridor End Wall (lX=45.25)
    for z0, z1, m_part in ((-2.00, -1.00, m_green), (-1.00, 2.00, m_white)):
        _add_face([(45.25, -50.00, z0), (45.25, -49.00, z0), (45.25, -49.00, z1), (45.25, -50.00, z1)], Vector((-1.0, 0.0, 0.0)), m_part)
    # Exterior Harrison Road white facade (lX=46.00, lY=[-50,-43], lZ=[-3,+2]) + side returns
    _add_face([(46.00, -50.00, -3.00), (46.00, -50.00, 2.00), (46.00, -43.00, 2.00), (46.00, -43.00, -3.00)], Vector((1.0, 0.0, 0.0)), m_white)
    _add_face([(45.25, -43.00, -3.00), (46.00, -43.00, -3.00), (46.00, -43.00, 2.00), (45.25, -43.00, 2.00)], Vector((0.0, 1.0, 0.0)), m_white)
    _add_face([(45.25, -50.00, -2.00), (46.00, -50.00, -2.00), (46.00, -50.00, 2.00), (45.25, -50.00, 2.00)], Vector((0.0, -1.0, 0.0)), m_white)

    # 7. Original Sloped Sandstone/Granite Plinth Cladding (lX=[46.00, 46.25], lY=[-50,-43], lZ=[-2.00 -> +0.625])
    # Exact match to BASELINE_v100 9.19m2 sloped masonry face
    _add_face(
        [(46.25, -50.00, -2.00), (46.25, -43.00, 0.625), (46.25, -43.00, -2.00)],
        Vector((1.0, 0.0, 0.0)),
        m_stone,
    )
    _add_face(
        [(46.00, -50.00, -2.00), (46.25, -50.00, -2.00), (46.25, -43.00, 0.625), (46.00, -43.00, 0.625)],
        Vector((0.0, -0.351, 0.936)),
        m_stone,
    )
    _add_face(
        [(46.00, -43.00, -2.00), (46.25, -43.00, -2.00), (46.25, -43.00, 0.625), (46.00, -43.00, 0.625)],
        Vector((0.0, 1.0, 0.0)),
        m_stone,
    )
    _add_face(
        [(46.00, -50.00, -2.00), (46.00, -43.00, -2.00), (46.25, -43.00, -2.00), (46.25, -50.00, -2.00)],
        Vector((0.0, 0.0, -1.0)),
        m_stone,
    )

    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    print(f"  _build_gym_1f_connector_section_bmesh: removed={n_removed}, added={n_added}, flipped_to_outward={n_flipped}", flush=True)
    return n_removed, n_added


def _remove_skp_bridge_duplicates_bmesh(obj: bpy.types.Object) -> tuple[int, int]:
    """Delete ONLY the two small MAIN_INFRA_WHOLE_Building sections duplicating already-placed SKP_Bridge_Only geometry:
    1) 4F South-East duplicate railing/ramp (lX=[3.00,4.25], lY=[-50.00,-48.625], lZ=[13.00,14.50]) causing black clash.
    2) 6F South-East skybridge top roof panel (lX=[3.00,6.25], lY=[-48.00,-44.50], lZ=[28.25,28.86], sagegreen).
    """
    mat_names = [m.name if m else "" for m in obj.data.materials]
    railing_mats = {
        "PBR_ARCH_uc_ext_harrison_white",
        "PBR_ARCH_uc_metal_anodized_dark",
        "PBR_ARCH_uc_ext_harrison_charcoal",
    }

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()

    del_4f_railing: list[bmesh.types.BMFace] = []
    del_6f_roof: list[bmesh.types.BMFace] = []
    for f in bm.faces:
        mn = mat_names[f.material_index] if 0 <= f.material_index < len(mat_names) else ""
        vs = [v.co for v in f.verts]
        xs = [float(v.x) for v in vs]
        ys = [float(v.y) for v in vs]
        zs = [float(v.z) for v in vs]
        # 1) 4F South-East duplicate railing + ramp colliding with SKP_Bridge_Only
        if (
            mn in railing_mats
            and min(xs) >= 2.98
            and max(xs) <= 4.27
            and min(ys) >= -50.02
            and max(ys) <= -48.60
            and min(zs) >= 12.98
            and max(zs) <= 14.52
        ):
            del_4f_railing.append(f)
            continue
        # 2) 6F South-East duplicate skybridge sagegreen roof colliding with SKP_Bridge_Only
        if (
            mn == "PBR_GYM_uc_accent_uc_sagegreen"
            and min(xs) >= 2.98
            and max(xs) <= 6.27
            and min(ys) >= -48.02
            and max(ys) <= -44.48
            and min(zs) >= 28.20
            and max(zs) <= 28.90
        ):
            del_6f_roof.append(f)

    n_4f = len(del_4f_railing)
    n_6f = len(del_6f_roof)
    to_del = del_4f_railing + del_6f_roof
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")
    loose_e = [e for e in bm.edges if len(e.link_faces) == 0]
    if loose_e:
        bmesh.ops.delete(bm, geom=loose_e, context="EDGES")
    loose_v = [v for v in bm.verts if len(v.link_edges) == 0]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")

    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    assert n_4f >= 18, f"Expected >= 18 4F duplicate railing faces removed, got {n_4f}"
    assert n_6f >= 7, f"Expected >= 7 6F duplicate skybridge roof faces removed, got {n_6f}"
    print(f"  _remove_skp_bridge_duplicates_bmesh: removed_4f_railing={n_4f}, removed_6f_roof={n_6f}", flush=True)
    return n_4f, n_6f


def _recolor_4f_corridor_to_red_track(obj: bpy.types.Object, pbr_mats: dict[str, bpy.types.Material]) -> int:
    """Recolor the 4F Main Infra corridor wood plank strip (lY=[-50.0,-48.25], lZ=[12.93,13.38])
    to PBR_GYM_court_track_red so it matches Gymnasium_4th_floor_obj seamlessly.
    """
    red_mat = pbr_mats["PBR_GYM_court_track_red"]
    mats = list(obj.data.materials)
    if red_mat not in mats:
        obj.data.materials.append(red_mat)
        mats.append(red_mat)
    m_red = mats.index(red_mat)

    m_wood = -1
    for idx, m in enumerate(mats):
        if m is not None and m.name == "PBR_ARCH_uc_room_wood_plank_warm":
            m_wood = idx
            break
    assert m_wood >= 0, "Expected PBR_ARCH_uc_room_wood_plank_warm slot on MAIN_INFRA_WHOLE_Building"

    recolored = 0
    remaining_wood = 0
    verts = obj.data.vertices
    for p in obj.data.polygons:
        if p.material_index != m_wood:
            continue
        vs = [verts[vi].co for vi in p.vertices]
        if max(float(v.y) for v in vs) <= -48.00 and min(float(v.z) for v in vs) >= 12.80 and max(float(v.z) for v in vs) <= 13.50:
            p.material_index = m_red
            recolored += 1
        else:
            remaining_wood += 1

    obj.data.update()
    assert 9 <= recolored <= 15, f"Expected ~11 4F corridor faces recolored to red track, got {recolored}"
    assert remaining_wood >= 25, f"Expected interior room wood partitions preserved (>=25), got {remaining_wood}"
    print(f"  _recolor_4f_corridor_to_red_track: recolored={recolored}, remaining_wood={remaining_wood}", flush=True)
    return recolored


def _build_west_platform_connector_bmesh(obj: bpy.types.Object) -> tuple[int, int]:
    """Extend MAIN_INFRA_WHOLE_Building's 2F deck (lZ=[4.75,6.00]) across lY=[-5.00,-2.00], lX=[38.00,45.25]
    to connect flush with EDS_1st_Floor (which ends at lY=-2.00, lX=[31.94,45.25], lZ=6.00).
    """
    mat_idx = {m.name: idx for idx, m in enumerate(obj.data.materials) if m is not None}
    m_floor = mat_idx["PBR_ARCH_uc_floor_ceramic_40cm"]
    m_white = mat_idx["PBR_ARCH_uc_ext_harrison_white"]
    m_cove = mat_idx.get("PBR_ARCH_uc_ceiling_6f_cove_drywall", m_white)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    lay = bm.faces.layers.int.get("smooth_pillar_flag")
    bm.faces.ensure_lookup_table()

    # Remove the old vertical end-cap at lY=-5.00 (lX=[38.00,45.50], lZ=[4.75,6.00], +Y)
    to_del = []
    for f in bm.faces:
        vs = [v.co for v in f.verts]
        xs = [float(v.x) for v in vs]
        ys = [float(v.y) for v in vs]
        zs = [float(v.z) for v in vs]
        if (
            f.normal.y > 0.9
            and abs(min(ys) + 5.0) <= 0.02
            and abs(max(ys) + 5.0) <= 0.02
            and min(xs) >= 37.98
            and max(xs) <= 45.52
            and min(zs) >= 4.73
            and max(zs) <= 6.02
        ):
            to_del.append(f)

    n_removed = len(to_del)
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")
    loose_v = [v for v in bm.verts if not v.link_faces]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")

    n_added = 0

    def _add_face(coords: list[tuple[float, float, float]], expected_n: Vector, m_id: int) -> None:
        nonlocal n_added
        bvs = [bm.verts.new(Vector(c)) for c in coords]
        f = bm.faces.new(bvs)
        f.normal_update()
        if f.normal.dot(expected_n) < 0.0:
            f.normal_flip()
            f.normal_update()
        assert f.normal.dot(expected_n) > 0.5, f"Bad normal {f.normal} vs expected {expected_n}"
        f.material_index = m_id
        f.smooth = False
        if lay is not None:
            f[lay] = 0
        n_added += 1

    # 1. Top ceramic walkway (lZ=6.00, +Z) bridging lY=[-5.00,-2.00], lX=[38.00,45.25]
    _add_face(
        [(38.00, -5.00, 6.00), (45.25, -5.00, 6.00), (45.25, -2.00, 6.00), (38.00, -2.00, 6.00)],
        Vector((0.0, 0.0, 1.0)),
        m_floor,
    )
    # 2. Underside ceiling soffit (lZ=4.75, -Z)
    _add_face(
        [(38.00, -5.00, 4.75), (38.00, -2.00, 4.75), (45.25, -2.00, 4.75), (45.25, -5.00, 4.75)],
        Vector((0.0, 0.0, -1.0)),
        m_cove,
    )
    # 3. Exterior North/Harrison side rim (lX=45.25, +X)
    _add_face(
        [(45.25, -5.00, 4.75), (45.25, -2.00, 4.75), (45.25, -2.00, 6.00), (45.25, -5.00, 6.00)],
        Vector((1.0, 0.0, 0.0)),
        m_white,
    )
    # 4. South/Main Building side rim (lX=38.00, -X)
    _add_face(
        [(38.00, -5.00, 4.75), (38.00, -5.00, 6.00), (38.00, -2.00, 6.00), (38.00, -2.00, 4.75)],
        Vector((-1.0, 0.0, 0.0)),
        m_white,
    )
    # 5. West EDS mating cap (lY=-2.00, +Y)
    _add_face(
        [(38.00, -2.00, 4.75), (38.00, -2.00, 6.00), (45.25, -2.00, 6.00), (45.25, -2.00, 4.75)],
        Vector((0.0, 1.0, 0.0)),
        m_white,
    )
    # 6. Close the 0.25m shoulder at lY=-5.00, lX=[45.25,45.50] where MAIN_INFRA widens past EDS_1st_Floor (lX=45.25)
    _add_face(
        [(45.25, -5.00, 4.75), (45.50, -5.00, 4.75), (45.50, -5.00, 6.00), (45.25, -5.00, 6.00)],
        Vector((0.0, 1.0, 0.0)),
        m_white,
    )

    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    assert n_removed >= 1, f"Expected MI:5808 removed at lY=-5.00, got {n_removed}"
    print(f"  _build_west_platform_connector_bmesh: removed={n_removed}, added={n_added}", flush=True)
    return n_removed, n_added


def _extend_north_trough_cover_inline_bmesh(obj: bpy.types.Object) -> tuple[int, int]:
    """Extend North roof trough underside soffit (Z=29.75..30.00) flush to inner penthouse wall d=-13.756."""
    nx, ny = 0.31622776601683794, 0.9486832980505138

    def _y_on(x: float, d: float) -> float:
        return (d - nx * x) / ny

    d_pent_in = -13.756
    d_pent_out = -13.282
    d_parapet_in = -12.333
    x_west, x_west_outer, x_east = 6.000, 6.250, 40.750
    z_lo, z_hi = 29.750, 30.000

    mat_idx = 0
    for idx, m in enumerate(obj.data.materials):
        if m and DUP_SUFFIX_RE.sub("", m.name).lower() == "minecraft_concrete_white_-1":
            mat_idx = idx
            break

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    lay = bm.faces.layers.int.get("smooth_pillar_flag")
    bm.faces.ensure_lookup_table()

    to_del = []
    for f in bm.faces:
        vs = np.array([v.co for v in f.verts])
        z0, z1 = float(vs[:, 2].min()), float(vs[:, 2].max())
        if z0 < 29.735 or z1 > 30.015:
            continue
        x0, x1 = float(vs[:, 0].min()), float(vs[:, 0].max())
        if x0 < 5.95 or x1 > 40.80:
            continue
        d = vs[:, 0] * nx + vs[:, 1] * ny
        if float(d.min()) >= -13.30 and float(d.max()) <= -12.32:
            to_del.append(f)

    n_removed = len(to_del)
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")
    loose_v = [v for v in bm.verts if not v.link_faces]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")

    p_wi = (x_west, _y_on(x_west, d_pent_in))
    p_wtop_i = (x_west, _y_on(x_west, d_pent_out))
    p_wo = (x_west_outer, _y_on(x_west_outer, d_parapet_in))
    p_ei = (x_east, _y_on(x_east, d_pent_in))
    p_etop_i = (x_east, _y_on(x_east, d_pent_out))
    p_eo = (x_east, _y_on(x_east, d_parapet_in))

    b_wi = bm.verts.new(Vector((p_wi[0], p_wi[1], z_lo)))
    b_wo = bm.verts.new(Vector((p_wo[0], p_wo[1], z_lo)))
    b_ei = bm.verts.new(Vector((p_ei[0], p_ei[1], z_lo)))
    b_eo = bm.verts.new(Vector((p_eo[0], p_eo[1], z_lo)))

    t_wi = bm.verts.new(Vector((p_wi[0], p_wi[1], z_hi)))
    t_wtop_i = bm.verts.new(Vector((p_wtop_i[0], p_wtop_i[1], z_hi)))
    t_wo = bm.verts.new(Vector((p_wo[0], p_wo[1], z_hi)))
    t_ei = bm.verts.new(Vector((p_ei[0], p_ei[1], z_hi)))
    t_etop_i = bm.verts.new(Vector((p_etop_i[0], p_etop_i[1], z_hi)))
    t_eo = bm.verts.new(Vector((p_eo[0], p_eo[1], z_hi)))

    def _add_quad(verts_q: list[bmesh.types.BMVert], target_n: Vector) -> None:
        cr = (verts_q[1].co - verts_q[0].co).cross(verts_q[2].co - verts_q[0].co)
        seq = list(reversed(verts_q)) if cr.dot(target_n) < 0.0 else verts_q
        f = bm.faces.new(seq)
        f.material_index = mat_idx
        f.smooth = False
        if lay is not None:
            f[lay] = 0

    w_edge = Vector((p_wo[0] - p_wi[0], p_wo[1] - p_wi[1], 0.0))
    w_out = Vector((-w_edge.y, w_edge.x, 0.0))
    if w_out.x > 0.0:
        w_out = -w_out

    _add_quad([b_wi, b_ei, b_eo, b_wo], Vector((0.0, 0.0, -1.0)))
    _add_quad([t_wtop_i, t_wo, t_eo, t_etop_i], Vector((0.0, 0.0, 1.0)))
    _add_quad([b_wi, b_ei, t_ei, t_wi], Vector((-nx, -ny, 0.0)))
    _add_quad([b_wi, b_wo, t_wo, t_wi], w_out)
    _add_quad([b_eo, b_ei, t_ei, t_eo], Vector((1.0, 0.0, 0.0)))

    n_added = 5
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    assert n_removed >= 2, f"Expected >= 2 old North trough cover faces removed, got {n_removed}"
    print(f"  _extend_north_trough_cover_inline_bmesh: removed={n_removed}, added_quads={n_added}", flush=True)
    return n_removed, n_added


def _clean_whole_from_obj() -> bpy.types.Object:
    """Import clean_poly.obj (with all 25 original usemtl assignments) and run Blender Solutions 1+3+4."""
    print(f"[PBR 1/2] Importing authoritative clean_poly OBJ {IN_CLEAN_POLY_OBJ}", flush=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.obj_import(filepath=str(IN_CLEAN_POLY_OBJ), forward_axis="Y", up_axis="Z", use_split_groups=True)

    imported = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    assert imported, f"No meshes imported from {IN_CLEAN_POLY_OBJ}"

    for o in imported:
        is_pillar = "SMOOTH_PILLARS" in o.name.upper()
        for p in o.data.polygons:
            p.use_smooth = is_pillar
        bm = bmesh.new()
        bm.from_mesh(o.data)
        lay = bm.faces.layers.int.new("smooth_pillar_flag")
        val = 1 if is_pillar else 0
        for f in bm.faces:
            f[lay] = val
        bm.to_mesh(o.data)
        bm.free()

    bpy.ops.object.select_all(action="DESELECT")
    for o in imported:
        o.select_set(True)
    bpy.context.view_layer.objects.active = imported[0]
    if len(imported) > 1:
        bpy.ops.object.join()
    obj = bpy.context.active_object
    obj.name = "MAIN_INFRA_WHOLE_Building"
    obj.data.name = "MAIN_INFRA_WHOLE_Building_mesh"

    _extend_north_trough_cover_inline_bmesh(obj)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    lay = bm.faces.layers.int.get("smooth_pillar_flag")
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    arch_faces = [f for f in bm.faces if (lay is None or f[lay] == 0)]
    arch_verts = list({v for f in arch_faces for v in f.verts})
    pillar_verts = {v for f in bm.faces if (lay is not None and f[lay] == 1) for v in f.verts}
    safe_arch_verts = [v for v in arch_verts if v not in pillar_verts]

    bmesh.ops.remove_doubles(bm, verts=safe_arch_verts, dist=0.001)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    arch_faces2 = [f for f in bm.faces if (lay is None or f[lay] == 0)]
    arch_verts2 = [v for v in {v for f in arch_faces2 for v in f.verts} if v not in pillar_verts]
    arch_edges2 = [
        e
        for e in {e for f in arch_faces2 for e in f.edges}
        if all((lay is None or lf[lay] == 0) for lf in e.link_faces)
    ]
    bmesh.ops.dissolve_limit(
        bm,
        angle_limit=math.radians(1.0),
        use_dissolve_boundaries=False,
        verts=arch_verts2,
        edges=arch_edges2,
        delimit={"MATERIAL"},
    )

    bm.edges.ensure_lookup_table()
    bmesh.ops.dissolve_degenerate(bm, dist=0.0005, edges=bm.edges[:])
    loose_e = [e for e in bm.edges if len(e.link_faces) == 0]
    if loose_e:
        bmesh.ops.delete(bm, geom=loose_e, context="EDGES")
    loose_v = [v for v in bm.verts if len(v.link_edges) == 0]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")

    bm.faces.ensure_lookup_table()
    for f in bm.faces:
        f.smooth = bool(lay is not None and f[lay] == 1)
    bm.to_mesh(obj.data)
    bm.free()

    sharp_attr = obj.data.attributes.get("sharp_edge")
    if sharp_attr is not None:
        obj.data.attributes.remove(sharp_attr)
    obj.data.update()

    used_whole_mats = len({p.material_index for p in obj.data.polygons})
    assert used_whole_mats >= 20, f"Expected >= 20 original materials on 2F-7F WHOLE, got {used_whole_mats}"
    print(f"  2F-7F clean_poly imported: verts={len(obj.data.vertices)} polys={len(obj.data.polygons)} used_mats={used_whole_mats}", flush=True)
    return obj


def _append_and_clean_engine_v2_1f() -> bpy.types.Object:
    """Append Main_Infrustructure_1st_floor from MAIN_INFRA_EngineV2.blend, transform to local coords, & clean."""
    print(f"[PBR 1b] Appending Engine V2 1F from {IN_MAIN_INFRA_V2_1F_BLEND}", flush=True)
    with bpy.data.libraries.load(str(IN_MAIN_INFRA_V2_1F_BLEND), link=False) as (df, dt):
        assert "Main_Infrustructure_1st_floor" in df.objects, "Missing Main_Infrustructure_1st_floor in MAIN_INFRA_EngineV2.blend"
        dt.objects = ["Main_Infrustructure_1st_floor"]
    v1_obj = bpy.data.objects.get("Main_Infrustructure_1st_floor")
    assert v1_obj is not None, "Failed to append Main_Infrustructure_1st_floor"
    if v1_obj.name not in bpy.context.scene.collection.objects:
        bpy.context.scene.collection.objects.link(v1_obj)

    v1_obj.data.transform(M_CAMPUS_EXACT.inverted() @ v1_obj.matrix_world)
    v1_obj.matrix_world = Matrix.Identity(4)
    v1_obj.data.update()

    pts1 = np.array([v.co for v in v1_obj.data.vertices])
    mn, mx = pts1.min(axis=0), pts1.max(axis=0)
    assert 5.9 <= mn[0] <= 6.2 and 45.1 <= mx[0] <= 45.4, f"1F local X bounds unexpected: [{mn[0]:.3f}, {mx[0]:.3f}]"
    assert -49.2 <= mn[1] <= -48.9 and -36.2 <= mx[1] <= -35.8, f"1F local Y bounds unexpected: [{mn[1]:.3f}, {mx[1]:.3f}]"
    assert -3.05 <= mn[2] <= -2.95 and 1.95 <= mx[2] <= 2.05, f"1F local Z bounds unexpected: [{mn[2]:.3f}, {mx[2]:.3f}]"

    bm = bmesh.new()
    bm.from_mesh(v1_obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.001)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bmesh.ops.dissolve_limit(
        bm,
        angle_limit=math.radians(0.5),
        verts=bm.verts[:],
        edges=bm.edges[:],
        delimit={"MATERIAL"},
    )
    bm.faces.ensure_lookup_table()
    zero_faces = [f for f in bm.faces if f.calc_area() < 1e-6]
    if zero_faces:
        bmesh.ops.delete(bm, geom=zero_faces, context="FACES")
    loose_v = [v for v in bm.verts if not v.link_faces]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")
    lay = bm.faces.layers.int.new("smooth_pillar_flag")
    for f in bm.faces:
        f[lay] = 0
        f.smooth = False
    bm.to_mesh(v1_obj.data)
    bm.free()

    sharp_attr = v1_obj.data.attributes.get("sharp_edge")
    if sharp_attr is not None:
        v1_obj.data.attributes.remove(sharp_attr)
    v1_obj.data.update()

    used_1f_mats = len({p.material_index for p in v1_obj.data.polygons})
    assert used_1f_mats >= 5, f"Expected >= 5 materials on cleaned Engine V2 1F, got {used_1f_mats}"
    print(f"  1F cleaned: verts={len(v1_obj.data.vertices)} polys={len(v1_obj.data.polygons)} used_mats={used_1f_mats}", flush=True)
    return v1_obj


def upgrade_standalone_pbr() -> dict[str, object]:
    obj = _clean_whole_from_obj()
    v1_obj = _append_and_clean_engine_v2_1f()

    pbr_mats = _append_campus_pbr_materials()
    mapping_log: dict[str, str] = {}
    for target_obj in (obj, v1_obj):
        for idx, mat in enumerate(list(target_obj.data.materials)):
            target_name = _resolve_target_pbr(mat)
            mapping_log[mat.name if mat else f"slot_{idx}"] = target_name
            target_obj.data.materials[idx] = pbr_mats[target_name]

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    v1_obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.join()

    # SAFE material slot deduplication (preserve polygon material_index across clear!)
    unique_mats = []
    remap_idx = {}
    for idx, m in enumerate(obj.data.materials):
        if m not in unique_mats:
            unique_mats.append(m)
        remap_idx[idx] = unique_mats.index(m)
    new_indices = [remap_idx[p.material_index] for p in obj.data.polygons]
    obj.data.materials.clear()
    for m in unique_mats:
        obj.data.materials.append(m)
    obj.data.polygons.foreach_set("material_index", new_indices)
    obj.data.update()

    _build_gym_1f_connector_section_bmesh(obj)
    _remove_skp_bridge_duplicates_bmesh(obj)
    _recolor_4f_corridor_to_red_track(obj, pbr_mats)
    _build_west_platform_connector_bmesh(obj)
    standalone_extra = _fix_main_infra_north_amber_and_islands(obj, world_space=False)
    print(f"  STANDALONE_EXTRA_FIXES={standalone_extra}", flush=True)

    # Group B (standalone): unify -Z ceilings to PBR_ARCH_uc_ext_harrison_white
    idx_white_standalone = next(
        (i for i, m in enumerate(obj.data.materials) if m and m.name == "PBR_ARCH_uc_ext_harrison_white"),
        None,
    )
    idx_cove_standalone = {
        i for i, m in enumerate(obj.data.materials) if m and m.name == "PBR_ARCH_uc_ceiling_6f_cove_drywall"
    }
    if idx_white_standalone is not None and idx_cove_standalone:
        conv_cove = 0
        for p in obj.data.polygons:
            if p.material_index in idx_cove_standalone and p.normal.z < -0.65:
                p.material_index = idx_white_standalone
                conv_cove += 1
        obj.data.update()
        print(f"  STANDALONE_CEILING_COVE_TO_WHITE={conv_cove}", flush=True)

    # Weld ONLY non-pillar vertices near the 1F<->2F Z=2.00m seam, Gym connector seam (lY<=-48.95), & West connector seam (lY=-5)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    lay = bm.faces.layers.int.get("smooth_pillar_flag")
    pillar_verts = {v for f in bm.faces if (lay is not None and f[lay] == 1) for v in f.verts}
    seam_verts = [
        v
        for v in bm.verts
        if v not in pillar_verts
        and (
            abs(v.co.z - 2.0) <= 0.02
            or v.co.y <= -48.95
            or (abs(v.co.y + 5.0) <= 0.02 and v.co.x >= 37.98)
        )
    ]
    bmesh.ops.remove_doubles(bm, verts=seam_verts, dist=0.001)
    loose_e = [e for e in bm.edges if len(e.link_faces) == 0]
    if loose_e:
        bmesh.ops.delete(bm, geom=loose_e, context="EDGES")
    loose_v_del = [v for v in bm.verts if not v.link_faces]
    if loose_v_del:
        bmesh.ops.delete(bm, geom=loose_v_del, context="VERTS")
    for f in bm.faces:
        f.smooth = bool(lay is not None and f[lay] == 1)
    bm.to_mesh(obj.data)
    bm.free()

    sharp_attr = obj.data.attributes.get("sharp_edge")
    if sharp_attr is not None:
        obj.data.attributes.remove(sharp_attr)
    obj.data.update()

    # Verify non-zero polygon counts across Campus PBR slots
    pbr_poly_counts: dict[str, int] = {}
    for p in obj.data.polygons:
        m = obj.data.materials[p.material_index]
        mname = m.name if m else "NONE"
        pbr_poly_counts[mname] = pbr_poly_counts.get(mname, 0) + 1
    print("  PBR_POLY_COUNTS:", json.dumps(pbr_poly_counts, sort_keys=True), flush=True)
    active_pbr = [k for k, v in pbr_poly_counts.items() if v > 0]
    assert len(active_pbr) >= 11, f"Expected >= 11 active PBR materials, got {len(active_pbr)}: {pbr_poly_counts}"
    assert pbr_poly_counts.get("PBR_ARCH_uc_plinth_uc_darkgreen", 0) >= 2000, f"Missing darkgreen plinth/roof polys: {pbr_poly_counts}"
    assert pbr_poly_counts.get("PBR_ARCH_uc_metal_anodized_dark", 0) >= 3000, f"Missing dark metal polys: {pbr_poly_counts}"
    assert pbr_poly_counts.get("PBR_ARCH_uc_floor_ceramic_40cm", 0) >= 200, f"Missing ceramic floor polys: {pbr_poly_counts}"

    # Apply crisp building-local metric box UVs directly in standalone local coordinates
    uc_tiles = load_uc_tile_sizes()
    apply_local_metric_box_uvs(obj, uc_tiles, local_angle_rad=0.0, local_origin=(0.0, 0.0, 0.0))

    sync_materials_and_colorspaces()
    _tune_architectural_normal_strengths()
    _clean_flat_shading_and_custom_normals([obj])
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    bpy.ops.file.pack_all()

    invalid = bool(obj.data.validate(verbose=False))
    unpacked = sum(1 for im in bpy.data.images if im.packed_file is None and im.source == "FILE")
    bm_chk = bmesh.new()
    bm_chk.from_mesh(obj.data)
    loose_v = sum(1 for v in bm_chk.verts if not v.link_faces)
    bm_chk.free()
    pts_local = np.array([v.co for v in obj.data.vertices])
    z_min_l, z_max_l = float(pts_local[:, 2].min()), float(pts_local[:, 2].max())
    smooth_polys = sum(1 for p in obj.data.polygons if p.use_smooth)
    assert not invalid, "Standalone PBR mesh.validate() returned True"
    assert unpacked == 0, f"Unpacked images in standalone PBR: {unpacked}"
    assert loose_v == 0, f"Standalone loose verts: {loose_v}"
    assert -3.05 <= z_min_l <= -2.95 and 33.95 <= z_max_l <= 34.05, f"Unexpected local Z bounds: [{z_min_l:.3f}, {z_max_l:.3f}]"
    assert smooth_polys >= 100, f"Expected >= 100 smooth pillar polys, got {smooth_polys}"

    _set_view3d_material_mode()

    OUT_STANDALONE_PBR_BLEND.parent.mkdir(parents=True, exist_ok=True)
    OUT_CANONICAL_ALIAS_BLEND.parent.mkdir(parents=True, exist_ok=True)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_STANDALONE_PBR_BLEND))
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_CANONICAL_ALIAS_BLEND))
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
    standalone_shots = [
        ("01_standalone_pbr_east_louvers_tower.png", (64.0, -34.0, 18.0), (46.0, -36.0, 16.0), 32.0),
        ("02_standalone_pbr_north_diag.png", (30.0, 0.0, 18.0), (24.0, -21.0, 14.0), 30.0),
        ("02b_standalone_pbr_east_tower_x49.png", (64.0, -45.5, 19.5), (49.0, -44.0, 18.0), 38.0),
        ("02c_standalone_pbr_north_trough_east_seam.png", (44.5, -19.5, 27.2), (37.0, -25.8, 30.0), 40.0),
        ("02d_standalone_pbr_north_parapet_green_roof.png", (46.0, -17.0, 36.2), (28.0, -24.5, 33.4), 38.0),
        ("02e_standalone_pbr_east_groove_corner_45_m16.png", (46.4, -15.0, 14.3), (45.05, -16.40, 14.0), 60.0),
        ("02f_standalone_pbr_1f_east_plinth.png", (25.0, -68.0, 2.5), (25.0, -45.0, 1.5), 30.0),
        ("02g_standalone_pbr_1f_north_corner.png", (64.0, -42.0, 2.5), (42.0, -42.0, 1.5), 30.0),
        ("02h_standalone_pbr_1f_south_side.png", (-12.0, -42.0, 2.5), (12.0, -42.0, 1.5), 30.0),
    ]
    for fn, eye, tgt, lens in standalone_shots:
        _aim(cam, eye, tgt, lens)
        bpy.context.scene.render.filepath = str(QA_PBR_DIR / fn)
        bpy.ops.render.render(write_still=True)

    # Dedicated Workbench cavity close-ups at exact user concrete-angle viewpoints
    nx_a, ny_a = 0.31622776601683794, 0.9486832980505138

    def _y_ang(x_val: float, d_val: float) -> float:
        return (d_val - nx_a * x_val) / ny_a

    sc = bpy.context.scene
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.display.shading.light = "STUDIO"
    sc.display.shading.color_type = "TEXTURE"
    sc.display.shading.show_cavity = True
    for fn, eye, tgt, lens in (
        ("02i_standalone_concrete_angle_x30_to_x38.png", (30.0, _y_ang(30.0, -14.5), 28.0), (38.25, _y_ang(38.25, -12.8), 29.8), 35.0),
        ("02j_standalone_concrete_angle_x34_to_x40.png", (34.0, _y_ang(34.0, -14.0), 28.5), (40.5, _y_ang(40.5, -12.8), 29.8), 35.0),
    ):
        _aim(cam, eye, tgt, lens)
        sc.render.filepath = str(QA_PBR_DIR / fn)
        bpy.ops.render.render(write_still=True)

    return {
        "standalone_blend": str(OUT_STANDALONE_PBR_BLEND),
        "staging_blend": str(IN_WHOLE_BLEND),
        "staging_glb": str(OUT_WHOLE_GLB),
        "pbr_materials": [m.name for m in obj.data.materials if m],
        "pbr_poly_counts": pbr_poly_counts,
        "z_bounds_local": [round(z_min_l, 4), round(z_max_l, 4)],
        "mapping_count": len(mapping_log),
        "mapping": mapping_log,
        "verts": len(obj.data.vertices),
        "edges": len(obj.data.edges),
        "polys": len(obj.data.polygons),
        "smooth_polys": smooth_polys,
        "packed_images": sum(1 for im in bpy.data.images if im.packed_file is not None),
    }


def _ensure_mat_slot(ob: bpy.types.Object, mat_name: str) -> int:
    for idx, m in enumerate(ob.data.materials):
        if m and m.name == mat_name:
            return idx
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        raise RuntimeError(f"Missing required material {mat_name!r} for {ob.name}")
    ob.data.materials.append(mat)
    return len(ob.data.materials) - 1


def _prune_loose_verts(bm: bmesh.types.BMesh) -> int:
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    return len(loose)


def _tune_architectural_normal_strengths() -> int:
    """Keep architectural plaster/stucco smooth without harsh bumpy normal noise (Item 7)."""
    targets = {
        "PBR_ARCH_uc_ext_harrison_white": 0.22,
        "PBR_ARCH_uc_plinth_uc_darkgreen": 0.22,
        "PBR_ARCH_uc_ceiling_6f_cove_drywall": 0.20,
        "PBR_ARCH_uc_ext_harrison_charcoal": 0.25,
        "PBR_GYM_uc_accent_uc_sagegreen": 0.25,
        "PBR_ARCH_uc_floor_ceramic_40cm": 0.50,
        "PBR_ARCH_uc_stone_granite_grey": 0.50,
        "PBR_ARCH_uc_room_wood_plank_warm": 0.50,
    }
    updated = 0
    for mname, val in targets.items():
        mat = bpy.data.materials.get(mname)
        if mat is None or not mat.use_nodes or not mat.node_tree:
            continue
        for nd in mat.node_tree.nodes:
            if nd.type in ("NORMAL_MAP", "BUMP") and "Strength" in nd.inputs:
                nd.inputs["Strength"].default_value = val
                updated += 1
    return updated


def _clean_flat_shading_and_custom_normals(objs: list[bpy.types.Object]) -> dict[str, int]:
    """Clear split custom normals, sharp_edge attributes, and smooth-flag leakage on flat walls/floors (Item 7)."""
    stats = {"custom_normals_cleared": 0, "sharp_attrs_removed": 0, "flat_polys_unsmoothed": 0, "curved_polys_kept": 0}
    for ob in objs:
        if ob is None or ob.type != "MESH" or ob.data is None:
            continue
        me = ob.data
        if me.has_custom_normals:
            try:
                bpy.ops.object.select_all(action="DESELECT")
                ob.select_set(True)
                bpy.context.view_layer.objects.active = ob
                bpy.ops.mesh.customdata_custom_splitnormals_clear()
            except Exception:
                pass
            for attr_name in ("custom_normal", "sharp_edge"):
                attr = me.attributes.get(attr_name)
                if attr is not None:
                    me.attributes.remove(attr)
            me.update()
            stats["custom_normals_cleared"] += 1
        sharp_attr = me.attributes.get("sharp_edge")
        if sharp_attr is not None:
            me.attributes.remove(sharp_attr)
            stats["sharp_attrs_removed"] += 1

        bm = bmesh.new()
        bm.from_mesh(me)
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        for f in bm.faces:
            # Preserve smooth shading ONLY on genuinely curved surfaces (round pillars, rails, curved trims)
            curved_edges = 0
            for e in f.edges:
                if len(e.link_faces) == 2:
                    ang = math.degrees(e.calc_face_angle(0.0))
                    if 2.0 < ang < 38.0:
                        curved_edges += 1
            is_curved = curved_edges >= 2 and f.calc_area() < 4.0
            if is_curved:
                f.smooth = True
                stats["curved_polys_kept"] += 1
            else:
                if f.smooth:
                    stats["flat_polys_unsmoothed"] += 1
                f.smooth = False
        bm.normal_update()
        bm.to_mesh(me)
        bm.free()
        me.update()
        assert not me.has_custom_normals, f"{ob.name} still has custom normals after clear"
    return stats


def _fix_main_infra_north_amber_and_islands(obj: bpy.types.Object, *, world_space: bool) -> dict[str, int]:
    """Repair MAIN_INFRA_WHOLE_Building:
    - Item 11: Replace notched 2F amber curb face (p15937/p15938) with flush full quad around round column.
    - Item 9: Add continuous white backing plane behind North tower cladding (u=[-115.92,-104.95], z=[41.2,62.7])
      so dark-green behind p5998/p5999 cutouts never bleeds through 6cm tile joints.
    - Item 10: Remove isolated micro floating fragments (<= 2 faces, total area < 0.35 m^2).
    """
    to_world = (Matrix.Identity(4) if world_space else M_CAMPUS_EXACT) @ obj.matrix_world
    to_local = to_world.inverted()
    rot_w = to_world.to_3x3()

    idx_amber = _ensure_mat_slot(obj, "PBR_GYM_railing_safety_amber")
    idx_white = _ensure_mat_slot(obj, "PBR_ARCH_uc_ext_harrison_white")

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    lay = bm.faces.layers.int.get("smooth_pillar_flag")
    bm.faces.ensure_lookup_table()
    res = {"amber_notch_fixed": 0, "north_backing_added": 0, "micro_islands_removed": 0}

    # 1. Item 11: Replace notched 2F amber curb face at plane n=(-0.3162, 0.9487, 0)
    n_amber = Vector((-0.316227766, 0.948683298, 0.0)).normalized()
    del_amber = []
    for f in bm.faces:
        if f.material_index != idx_amber:
            continue
        wn = (rot_w @ f.normal).normalized()
        if wn.dot(n_amber) < 0.95:
            continue
        pts = [to_world @ v.co for v in f.verts]
        xs = [p.x for p in pts]
        ys = [p.y for p in pts]
        zs = [p.z for p in pts]
        if min(xs) >= 24.40 and max(xs) <= 30.70 and min(ys) >= -539.60 and max(ys) <= -537.20 and min(zs) >= 38.65 and max(zs) <= 39.25:
            del_amber.append(f)
    if del_amber:
        bmesh.ops.delete(bm, geom=del_amber, context="FACES")
        q_pts = [
            Vector((24.63, -539.40, 39.20)),
            Vector((30.56, -537.42, 39.20)),
            Vector((30.56, -537.42, 38.70)),
            Vector((24.63, -539.40, 38.70)),
        ]
        bvs = [bm.verts.new(to_local @ p) for p in q_pts]
        nf = bm.faces.new(bvs)
        nf.material_index = idx_amber
        nf.smooth = False
        if lay is not None:
            nf[lay] = 0
        bm.normal_update()
        if (rot_w @ nf.normal).dot(n_amber) < 0.0:
            nf.normal_flip()
        res["amber_notch_fixed"] = len(del_amber)

    # 2. Item 9: Solid continuous white backing at d = -0.0020 (2mm behind p5998/p5999) covering all tile-joint cutouts
    n_n = Vector((-0.316227766, 0.948683298, 0.0))
    t_x = Vector((0.948683298, 0.316227766, 0.0))
    d_back = -516.0394 - 0.0020
    has_full_back = any(
        f.is_valid
        and f.material_index == idx_white
        and abs(n_n.dot(to_world @ f.calc_center_median()) - (-516.0394 - 0.0020)) < 0.0005
        and f.calc_area() > 200.0
        for f in bm.faces
    )
    if not has_full_back:
        u0, u1 = -115.92, -104.95
        z0, z1 = 41.20, 62.70
        p00 = t_x * u0 + n_n * d_back + Vector((0.0, 0.0, z0))
        p10 = t_x * u1 + n_n * d_back + Vector((0.0, 0.0, z0))
        p11 = t_x * u1 + n_n * d_back + Vector((0.0, 0.0, z1))
        p01 = t_x * u0 + n_n * d_back + Vector((0.0, 0.0, z1))
        nf_b = bm.faces.new([bm.verts.new(to_local @ p) for p in (p00, p10, p11, p01)])
        nf_b.material_index = idx_white
        nf_b.smooth = False
        if lay is not None:
            nf_b[lay] = 0
        bm.normal_update()
        if (rot_w @ nf_b.normal).dot(n_n) < 0.0:
            nf_b.normal_flip()
        res["north_backing_added"] = 1

    # Blanket micro-island removal omitted to preserve valid louvers, mullions, trim, and glass panels.
    res["micro_islands_removed"] = 0

    # Item B (v1.4.12): Remove duplicate flat white/darkgreen column-sleeve faces embedded inside
    # the 4 smooth 32-sided front 2F plaza circle pillars (P1..P4) without touching any smooth faces.
    mats_mi = [m.name if m else "" for m in obj.data.materials]
    pillar_boxes = (
        (25.423, -539.400, 38.70, 42.45),
        (34.436, -536.400, 38.95, 42.45),
        (43.920, -533.240, 38.20, 42.45),
        (51.990, -530.550, 36.20, 42.45),
    )
    del_pillar_dups = []
    for f in bm.faces:
        if not f.is_valid or f.smooth or (lay is not None and f[lay] == 1):
            continue
        mn = mats_mi[f.material_index] if 0 <= f.material_index < len(mats_mi) else ""
        if mn not in ("PBR_ARCH_uc_ext_harrison_white", "PBR_ARCH_uc_plinth_uc_darkgreen"):
            continue
        pts = [to_world @ v.co for v in f.verts]
        cen = sum(pts, Vector()) / len(pts)
        z_lo_f = min(p.z for p in pts)
        z_hi_f = max(p.z for p in pts)
        for cx, cy, z0, z1 in pillar_boxes:
            if (
                math.hypot(cen.x - cx, cen.y - cy) <= 0.56
                and z_lo_f >= z0 - 0.05
                and z_hi_f <= z1 + 0.05
                and all(math.hypot(p.x - cx, p.y - cy) <= 0.56 for p in pts)
            ):
                del_pillar_dups.append(f)
                break
    if del_pillar_dups:
        bmesh.ops.delete(bm, geom=del_pillar_dups, context="FACES")
    res["pillar_flat_dups_removed"] = len(del_pillar_dups)

    _prune_loose_verts(bm)
    bm.normal_update()
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return res


def _fix_all8_adjacent_seams(uc_tiles: dict[str, float]) -> dict[str, int]:
    """Repair documented ALL8 adjacent-building z-fighting, courtyard seam, and platform overlap defects."""
    m_inv = M_CAMPUS_EXACT.inverted()
    counts = {
        "north_handrail_caps_rebuilt": 0,
        "north_handrail_faces_removed": 0,
        "gym2f_stray_courtyard_tile_removed": 0,
        "courtyard_verts_snapped_flattened": 0,
        "pe1_bowtie_flap_replaced": 0,
        "west_connector_overlap_faces_removed": 0,
        "west_connector_verts_clamped": 0,
    }

    # 1. Defect 1: Main North balcony handrail caps (MAIN_BUILDING Z=50.2/55.2, Main_6ft Z=60.2, Main_7th Z=65.2)
    cap_targets = [
        ("MAIN_BUILDING", 50.200),
        ("MAIN_BUILDING", 55.200),
        ("Main_6ft_Floor_obj", 60.200),
        ("Main_7th_Floor_obj", 65.200),
    ]
    white_name = "PBR_ARCH_uc_ext_harrison_white"
    white_tile = uc_tiles.get(white_name, 1.2)
    cap_corners_xy = [
        (27.105, -544.688),
        (44.105, -538.803),
        (44.105, -538.554),
        (27.105, -544.439),
    ]
    slope = 5.885 / 17.0
    for obj_name, z_cap in cap_targets:
        ob = bpy.data.objects.get(obj_name)
        if ob is None or ob.type != "MESH":
            continue
        white_idx = _ensure_mat_slot(ob, white_name)
        mw = ob.matrix_world
        inv_mw = mw.inverted()
        rm = mw.to_3x3()
        mats = [m.name if m else "" for m in ob.data.materials]
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        bad_faces = []
        for f in bm.faces:
            mn = mats[f.material_index] if f.material_index < len(mats) else ""
            if mn != white_name:
                continue
            if abs((rm @ f.normal).normalized().z) < 0.70:
                continue
            pts_w = [mw @ v.co for v in f.verts]
            if all(
                27.08 <= p.x <= 44.13
                and abs(p.y - (-544.5635 + slope * (p.x - 27.105))) <= 0.22
                and (z_cap - 0.04) <= p.z <= (z_cap + 0.04)
                for p in pts_w
            ):
                bad_faces.append(f)
        if bad_faces:
            bmesh.ops.delete(bm, geom=bad_faces, context="FACES_ONLY")
            counts["north_handrail_faces_removed"] += len(bad_faces)
            uv_layer = bm.loops.layers.uv.verify()
            verts_new = [bm.verts.new(inv_mw @ Vector((wx, wy, z_cap))) for wx, wy in cap_corners_xy]
            f_new = bm.faces.new(verts_new)
            f_new.material_index = white_idx
            bm.normal_update()
            if (rm @ f_new.normal).z < 0.0:
                f_new.normal_flip()
            for lp in f_new.loops:
                wco = mw @ lp.vert.co
                lp[uv_layer].uv = (wco.x / white_tile, wco.y / white_tile)
            counts["north_handrail_caps_rebuilt"] += 1
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(ob.data)
        bm.free()
        ob.data.update()

    # 2. Defect 5: Stray Gymnasium_2nd_floor_obj ceramic tile + Courtyard_Center_Ground_Tiles perimeter & Z flatten
    gym2 = bpy.data.objects.get("Gymnasium_2nd_floor_obj")
    if gym2 is not None and gym2.type == "MESH":
        mw = gym2.matrix_world
        mats = [m.name if m else "" for m in gym2.data.materials]
        bm = bmesh.new()
        bm.from_mesh(gym2.data)
        stray_faces = []
        for f in bm.faces:
            mn = mats[f.material_index] if f.material_index < len(mats) else ""
            if mn != "PBR_ARCH_uc_floor_ceramic_40cm" or f.calc_area() >= 1.5:
                continue
            pts_l = [m_inv @ (mw @ v.co) for v in f.verts]
            if all(4.6 <= p.x <= 5.9 and -49.0 <= p.y <= -47.5 and 2.95 <= p.z <= 3.05 for p in pts_l):
                stray_faces.append(f)
        if stray_faces:
            bmesh.ops.delete(bm, geom=stray_faces, context="FACES_ONLY")
            counts["gym2f_stray_courtyard_tile_removed"] += len(stray_faces)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(gym2.data)
        bm.free()
        gym2.data.update()

    ct = bpy.data.objects.get("Courtyard_Center_Ground_Tiles")
    if ct is not None and ct.type == "MESH":
        mw = ct.matrix_world
        inv_mw = mw.inverted()
        snap_targets = [
            ((5.001, -49.000), (5.000, -49.000)),
            ((5.003, -48.000), (5.000, -48.000)),
            ((5.751, -49.000), (5.750, -49.000)),
            ((5.752, -48.000), (5.750, -48.000)),
            ((5.751, -43.000), (5.750, -43.000)),
            ((5.502, -43.000), (5.500, -43.000)),
            ((5.533, -42.751), (5.500, -42.750)),
        ]
        bm = bmesh.new()
        bm.from_mesh(ct.data)
        for v in bm.verts:
            lco = m_inv @ (mw @ v.co)
            lco.z = 3.006
            for (sx, sy), (tx, ty) in snap_targets:
                if math.hypot(lco.x - sx, lco.y - sy) < 0.12:
                    lco.x, lco.y = tx, ty
                    break
            v.co = inv_mw @ (M_CAMPUS_EXACT @ lco)
            counts["courtyard_verts_snapped_flattened"] += 1
        bm.normal_update()
        bm.to_mesh(ct.data)
        bm.free()
        ct.data.update()
        apply_local_metric_box_uvs(ct, uc_tiles)

    # 3. Defect 6: PE_1st_Floor hanging bow-tie plinth flap (poly 1149)
    pe1 = bpy.data.objects.get("PE_1st_Floor")
    if pe1 is not None and pe1.type == "MESH":
        plinth_name = "PBR_ARCH_uc_plinth_uc_darkgreen"
        plinth_tile = uc_tiles.get(plinth_name, 1.2)
        plinth_idx = _ensure_mat_slot(pe1, plinth_name)
        mw = pe1.matrix_world
        inv_mw = mw.inverted()
        rm = mw.to_3x3()
        mats = [m.name if m else "" for m in pe1.data.materials]
        bm = bmesh.new()
        bm.from_mesh(pe1.data)
        bad_pe = []
        for f in bm.faces:
            mn = mats[f.material_index] if f.material_index < len(mats) else ""
            if mn != plinth_name or len(f.verts) < 5:
                continue
            pts_l = [m_inv @ (mw @ v.co) for v in f.verts]
            if (
                all(-3.10 <= p.x <= -0.90 and -51.85 <= p.y <= -50.95 and 3.98 <= p.z <= 4.03 for p in pts_l)
                and any(p.x < -2.40 for p in pts_l)
            ):
                bad_pe.append(f)
        if bad_pe:
            bmesh.ops.delete(bm, geom=bad_pe, context="FACES_ONLY")
            uv_layer = bm.loops.layers.uv.verify()
            clean_pts = [
                (-1.995, -51.758, 4.004),
                (-0.994, -51.758, 4.004),
                (-0.996, -51.007, 4.004),
                (-1.995, -51.008, 4.004),
            ]
            verts_pe = [bm.verts.new(inv_mw @ (M_CAMPUS_EXACT @ Vector(pt))) for pt in clean_pts]
            f_pe = bm.faces.new(verts_pe)
            f_pe.material_index = plinth_idx
            bm.normal_update()
            if (rm @ f_pe.normal).z < 0.0:
                f_pe.normal_flip()
            for lp in f_pe.loops:
                wco = mw @ lp.vert.co
                lp[uv_layer].uv = (wco.x / plinth_tile, wco.y / plinth_tile)
            counts["pe1_bowtie_flap_replaced"] += len(bad_pe)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(pe1.data)
        bm.free()
        pe1.data.update()

    # 4. Restore Main_Infrustructure_West_Connector above Z=38.20 (2F plaza/curb/walkway), bisect off
    # jagged below-ground/1F walls (Z < 38.20), deduplicate coplanar overlap vs MAIN_INFRA, & sync ceramic UVs.
    counts["west_connector_below_bisected"] = 0
    counts["west_connector_overlap_faces_removed"] = 0
    counts["west_connector_uv_synced"] = 0
    wc = bpy.data.objects.get("Main_Infrustructure_West_Connector")
    if wc is not None and wc.type == "MESH":
        from mathutils.geometry import intersect_point_tri_2d, tessellate_polygon

        mi_ref = bpy.data.objects.get("MAIN_INFRA_WHOLE_Building")
        mi_cer_tris: list[tuple[Vector, Vector, Vector]] = []
        mi_amb_tris: list[tuple[Vector, Vector, Vector]] = []
        if mi_ref is not None and mi_ref.type == "MESH":
            mw_r = mi_ref.matrix_world
            rot_r = mw_r.to_3x3()
            mats_r = [m.name if m else "" for m in mi_ref.data.materials]
            for pr in mi_ref.data.polygons:
                mr = mats_r[pr.material_index] if 0 <= pr.material_index < len(mats_r) else ""
                if mr not in ("PBR_ARCH_uc_floor_ceramic_40cm", "PBR_GYM_railing_safety_amber"):
                    continue
                if (rot_r @ pr.normal).normalized().z <= 0.85:
                    continue
                wvs_r = [mw_r @ mi_ref.data.vertices[vi].co for vi in pr.vertices]
                if not (39.15 <= (sum(v.z for v in wvs_r) / len(wvs_r)) <= 39.25):
                    continue
                l2d = [Vector(((m_inv @ v).x, (m_inv @ v).y)) for v in wvs_r]
                if len(l2d) < 3:
                    continue
                tris_idx = tessellate_polygon([l2d])
                dst = mi_cer_tris if mr == "PBR_ARCH_uc_floor_ceramic_40cm" else mi_amb_tris
                for t in tris_idx:
                    dst.append((l2d[t[0]], l2d[t[1]], l2d[t[2]]))

        bm = bmesh.new()
        bm.from_mesh(wc.data)
        mw = wc.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()
        before_wc_f = len(bm.faces)
        bmesh.ops.bisect_plane(
            bm,
            geom=list(bm.faces) + list(bm.edges) + list(bm.verts),
            plane_co=mw_inv @ Vector((25.0, -544.0, 38.200)),
            plane_no=(mw_inv.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized(),
            clear_inner=True,
            clear_outer=False,
            use_snap_center=False,
        )
        degen_wc = [f for f in bm.faces if f.calc_area() < 1e-4]
        if degen_wc:
            bmesh.ops.delete(bm, geom=degen_wc, context="FACES")
        counts["west_connector_below_bisected"] = max(0, before_wc_f - len(bm.faces))

        mats_wc = [m.name if m else "" for m in wc.data.materials]
        dup_wc = []
        uv_cer_wc = []
        for f in bm.faces:
            if not f.is_valid:
                continue
            wvs = [mw @ v.co for v in f.verts]
            zs = [p.z for p in wvs]
            xs = [p.x for p in wvs]
            mname = mats_wc[f.material_index] if 0 <= f.material_index < len(mats_wc) else ""
            # Remove WC above-plaza stubs (truncated round darkgreen column & duplicate handrails/pier) duplicated by MAIN_INFRA
            if max(zs) > 39.25 or (mname == "PBR_ARCH_uc_plinth_uc_darkgreen" and min(xs) >= 25.5 and max(zs) > 38.6):
                dup_wc.append(f)
                continue
            mw_n = (rot_mw @ f.normal).normalized()
            if mw_n.z <= 0.85:
                continue
            avg_z = sum(zs) / len(zs)
            if not (39.15 <= avg_z <= 39.25 and (max(zs) - min(zs)) <= 0.05):
                continue
            tris = mi_cer_tris if mname == "PBR_ARCH_uc_floor_ceramic_40cm" else (mi_amb_tris if mname == "PBR_GYM_railing_safety_amber" else ())
            if tris:
                l2d = [Vector(((m_inv @ p).x, (m_inv @ p).y)) for p in wvs]
                cen2d = sum(l2d, Vector((0.0, 0.0))) / len(l2d)
                if any(intersect_point_tri_2d(cen2d, t0, t1, t2) for t0, t1, t2 in tris) and all(
                    any(intersect_point_tri_2d(pt, t0, t1, t2) for t0, t1, t2 in tris) for pt in l2d
                ):
                    dup_wc.append(f)
                    continue
            if mname == "PBR_ARCH_uc_floor_ceramic_40cm":
                uv_cer_wc.append(f)
        if dup_wc:
            bmesh.ops.delete(bm, geom=dup_wc, context="FACES")
            counts["west_connector_overlap_faces_removed"] = len(dup_wc)

        # Ensure uniform 18.435 deg campus ceramic UVs on all remaining WC 2F plaza tiles
        uv_layer_wc = bm.loops.layers.uv.verify()
        inv_cer_tile = 1.0 / max(float(uc_tiles.get("uc_floor_ceramic_40cm", 0.8)), 0.1)
        m_proj_wc = m_inv @ mw
        for f in uv_cer_wc:
            if not f.is_valid:
                continue
            for lp in f.loops:
                lp_c = m_proj_wc @ lp.vert.co
                lp[uv_layer_wc].uv = (lp_c.x * inv_cer_tile, lp_c.y * inv_cer_tile)
        counts["west_connector_uv_synced"] = len(uv_cer_wc)

        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(wc.data)
        bm.free()
        assert not wc.data.validate(verbose=False), "Main_Infrustructure_West_Connector failed mesh.validate()"
        wc.data.update()

    def _project_faces_campus_box_uv(
        bm_in: bmesh.types.BMesh,
        faces: list[bmesh.types.BMFace],
        mw: Matrix,
        tile_m: float,
        *,
        world_axis: bool = False,
    ) -> None:
        """Project planar metric box UVs in campus grid space (18.435 deg) or world space (0 deg)."""
        uv_layer = bm_in.loops.layers.uv.verify()
        m_proj = mw if world_axis else (M_CAMPUS_EXACT.inverted() @ mw)
        rot_proj = m_proj.to_3x3()
        inv_tile = 1.0 / max(float(tile_m), 0.1)
        for f in faces:
            if not f.is_valid:
                continue
            n = (rot_proj @ f.normal).normalized() if f.normal.length > 1e-8 else Vector((0.0, 0.0, 1.0))
            ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
            for lp in f.loops:
                p = m_proj @ lp.vert.co
                if ax >= ay and ax >= az:
                    u, v = p.y * inv_tile, p.z * inv_tile
                elif ay >= ax and ay >= az:
                    u, v = p.x * inv_tile, p.z * inv_tile
                else:
                    u, v = p.x * inv_tile, p.y * inv_tile
                lp[uv_layer].uv = (u, v)

    # 6. Group A: West exterior walkway & 3F terrace floor UV sync (keeping interior rooms at 0.0 deg)
    m_campus_inv = M_CAMPUS_EXACT.inverted()
    counts["west_floor_uv_synced"] = 0
    counts["west_floor_bisected"] = 0
    counts["west_white_slivers_fixed"] = 0

    eds1 = bpy.data.objects.get("EDS_1st_Floor")
    if eds1 is not None and eds1.type == "MESH":
        bm = bmesh.new()
        bm.from_mesh(eds1.data)
        mw = eds1.matrix_world
        rot_mw = mw.to_3x3()
        targets: list[bmesh.types.BMFace] = []
        for f in bm.faces:
            m = eds1.data.materials[f.material_index] if 0 <= f.material_index < len(eds1.data.materials) else None
            if not m or m.name != "PBR_ARCH_uc_floor_ceramic_40cm":
                continue
            wn = (rot_mw @ f.normal).normalized()
            l_vs = [m_campus_inv @ (mw @ v.co) for v in f.verts]
            lx_min = min(p.x for p in l_vs)
            if (wn.z > 0.85 and f.calc_area() > 50.0 and lx_min >= 30.0) or (
                abs(wn.z) < 0.30 and lx_min >= 39.0
            ):
                targets.append(f)
        if targets:
            _project_faces_campus_box_uv(bm, targets, mw, uc_tiles.get("uc_floor_ceramic_40cm", 0.8), world_axis=False)
            counts["west_floor_uv_synced"] += len(targets)
        bm.to_mesh(eds1.data)
        bm.free()
        eds1.data.update()

    # Fix A (Item 4 & Item 5): Keep Main_2nd_Floor_obj (Z=39.200) and Main_3RD_Floor_obj1 (Z=44.200) connecting
    # terraces in ONE campus-aligned (18.435 deg, world_axis=False) ceramic direction, convert exposed white
    # seam sub-slabs at Z=39.20/44.20 to ceramic tiles, and square off the notched 3F parapet T-junction cap.
    counts["west_terrace_parapet_fixed"] = 0
    for m_obj_name, target_fl_z, z_lo, z_hi in (
        ("Main_2nd_Floor_obj", 39.200, 39.15, 39.25),
        ("Main_3RD_Floor_obj1", 44.200, 44.14, 44.25),
    ):
        m_obj = bpy.data.objects.get(m_obj_name)
        if m_obj is None or m_obj.type != "MESH":
            continue
        idx_cer = _ensure_mat_slot(m_obj, "PBR_ARCH_uc_floor_ceramic_40cm")
        bm = bmesh.new()
        bm.from_mesh(m_obj.data)
        mw = m_obj.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()

        white_conv_edges: set[bmesh.types.BMEdge] = set()
        white_conv_faces: list[bmesh.types.BMFace] = []
        for f in bm.faces:
            m = m_obj.data.materials[f.material_index] if 0 <= f.material_index < len(m_obj.data.materials) else None
            if not m or m.name != "PBR_ARCH_uc_ext_harrison_white":
                continue
            wn = (rot_mw @ f.normal).normalized()
            if wn.z <= 0.85:
                continue
            w_vs = [mw @ v.co for v in f.verts]
            l_vs = [m_campus_inv @ v for v in w_vs]
            zs = [v.z for v in w_vs]
            wz_avg = sum(zs) / len(zs)
            if (max(zs) - min(zs)) > 0.08 or not (z_lo <= wz_avg <= z_hi):
                continue
            wx_min, wx_max = min(v.x for v in w_vs), max(v.x for v in w_vs)
            wy_min, wy_max = min(v.y for v in w_vs), max(v.y for v in w_vs)
            if m_obj_name == "Main_2nd_Floor_obj":
                if 18.0 <= wx_min and wx_max <= 44.5 and -552.0 <= wy_min and wy_max <= -538.0:
                    f.material_index = idx_cer
                    white_conv_faces.append(f)
                    counts["west_white_slivers_fixed"] += 1
            elif m_obj_name == "Main_3RD_Floor_obj1":
                if (
                    min(v.x for v in l_vs) >= 36.50
                    or (18.0 <= wx_min and wx_max <= 44.5 and -552.0 <= wy_min and wy_max <= -538.0)
                    or (wx_max - wx_min <= 0.35 and 17.5 <= wx_min <= 21.0 and -556.0 <= wy_min and wy_max <= -549.5)
                ):
                    f.material_index = idx_cer
                    white_conv_faces.append(f)
                    counts["west_white_slivers_fixed"] += 1
        if white_conv_faces:
            conv_set = set(white_conv_faces)
            for f in white_conv_faces:
                for e in f.edges:
                    if any(lf not in conv_set and abs((rot_mw @ lf.normal).z) < 0.5 for lf in e.link_faces):
                        white_conv_edges.add(e)
            if white_conv_edges:
                bmesh.ops.split_edges(bm, edges=list(white_conv_edges))
            for f in white_conv_faces:
                if f.is_valid:
                    for v in f.verts:
                        wco = mw @ v.co
                        v.co = mw_inv @ Vector((wco.x, wco.y, target_fl_z))

        if m_obj_name == "Main_3RD_Floor_obj1":
            for f in bm.faces:
                m = m_obj.data.materials[f.material_index] if 0 <= f.material_index < len(m_obj.data.materials) else None
                if not m or m.name != "PBR_ARCH_uc_ext_harrison_white":
                    continue
                wn = (rot_mw @ f.normal).normalized()
                if wn.z <= 0.85:
                    continue
                w_vs = [mw @ v.co for v in f.verts]
                l_vs = [m_campus_inv @ v for v in w_vs]
                wz_avg = sum(v.z for v in w_vs) / len(w_vs)
                wx_min, wx_max = min(v.x for v in w_vs), max(v.x for v in w_vs)
                wy_min, wy_max = min(v.y for v in w_vs), max(v.y for v in w_vs)
                if 44.15 <= wz_avg <= 44.22 and (
                    min(v.x for v in l_vs) >= 36.50
                    or (wx_max - wx_min <= 0.35 and 17.5 <= wx_min <= 21.0 and -556.0 <= wy_min and wy_max <= -549.5)
                ):
                    f.material_index = idx_cer
                    counts["west_white_slivers_fixed"] += 1

            # Fix notched white parapet T-junction at (x=19.105..20.105, y=-550.456..-549.803, z=44.2..45.2):
            # square out the truncated stub (19.105, -550.456) cleanly to match the parapet corner (19.105, -550.804)
            idx_wh_3f = _ensure_mat_slot(m_obj, "PBR_ARCH_uc_ext_harrison_white")
            idx_dg_3f = _ensure_mat_slot(m_obj, "PBR_ARCH_uc_plinth_uc_darkgreen")
            snap_stub = False
            for f in list(bm.faces):
                pts = [mw @ v.co for v in f.verts]
                xs = [p.x for p in pts]
                ys = [p.y for p in pts]
                zs = [p.z for p in pts]
                if 19.0 <= min(xs) and max(xs) <= 20.2 and -550.6 <= min(ys) and max(ys) <= -549.7 and 45.15 <= min(zs) <= 45.25 and (rot_mw @ f.normal).z > 0.85:
                    snap_stub = True
            if snap_stub:
                # Add clean square end-cap box closing the open parapet step at x=[19.105, 20.105], y=[-550.804, -550.456]
                # on top of the lower dark-green stub (z=44.70..45.20 -> white upper parapet with z=44.70 base matching parapet)
                par_faces = []
                bx = (19.105, 20.105)
                by = (-550.804, -550.111)
                bz = (44.700, 45.200)
                c000 = bm.verts.new(mw_inv @ Vector((bx[0], by[0], bz[0])))
                c100 = bm.verts.new(mw_inv @ Vector((bx[1], by[0], bz[0])))
                c110 = bm.verts.new(mw_inv @ Vector((bx[1], by[1], bz[0])))
                c010 = bm.verts.new(mw_inv @ Vector((bx[0], by[1], bz[0])))
                c001 = bm.verts.new(mw_inv @ Vector((bx[0], by[0], bz[1])))
                c101 = bm.verts.new(mw_inv @ Vector((bx[1], by[0], bz[1])))
                c111 = bm.verts.new(mw_inv @ Vector((bx[1], by[1], bz[1])))
                c011 = bm.verts.new(mw_inv @ Vector((bx[0], by[1], bz[1])))
                for quad in (
                    (c001, c101, c111, c011),
                    (c000, c010, c110, c100),
                    (c000, c100, c101, c001),
                    (c100, c110, c111, c101),
                    (c110, c010, c011, c111),
                    (c010, c000, c001, c011),
                ):
                    nf = bm.faces.new(quad)
                    nf.material_index = idx_wh_3f
                    par_faces.append(nf)
                _project_faces_campus_box_uv(bm, par_faces, mw, uc_tiles.get("uc_ext_harrison_white", 2.4), world_axis=True)
                bmesh.ops.recalc_face_normals(bm, faces=par_faces)
                counts["west_terrace_parapet_fixed"] += 1

        sync_faces: list[bmesh.types.BMFace] = []
        for f in bm.faces:
            if f.material_index != idx_cer:
                continue
            wn = (rot_mw @ f.normal).normalized()
            if wn.z <= 0.85:
                continue
            w_vs = [mw @ v.co for v in f.verts]
            wz_avg = sum(v.z for v in w_vs) / len(w_vs)
            if z_lo <= wz_avg <= z_hi:
                sync_faces.append(f)
        if sync_faces:
            _project_faces_campus_box_uv(
                bm, sync_faces, mw, uc_tiles.get("uc_floor_ceramic_40cm", 0.8), world_axis=False
            )
            counts["west_floor_uv_synced"] += len(sync_faces)
        bm.to_mesh(m_obj.data)
        bm.free()
        assert not m_obj.data.validate(verbose=False), f"{m_obj_name} failed mesh.validate()"
        m_obj.data.update()

    mb_obj = bpy.data.objects.get("MAIN_BUILDING")
    if mb_obj is not None and mb_obj.type == "MESH":
        bm = bmesh.new()
        bm.from_mesh(mb_obj.data)
        mw = mb_obj.matrix_world
        rot_mw = mw.to_3x3()
        idx_cer_mb = _ensure_mat_slot(mb_obj, "PBR_ARCH_uc_floor_ceramic_40cm")
        mb_ext: list[bmesh.types.BMFace] = []
        for f in bm.faces:
            wn = (rot_mw @ f.normal).normalized()
            if wn.z <= 0.85:
                continue
            w_vs = [mw @ v.co for v in f.verts]
            wz_avg = sum(v.z for v in w_vs) / len(w_vs)
            l_vs = [m_campus_inv @ v for v in w_vs]
            if f.material_index == idx_cer_mb and 44.15 <= wz_avg <= 44.25 and min(v.x for v in l_vs) >= 39.90:
                mb_ext.append(f)
        if mb_ext:
            _project_faces_campus_box_uv(
                bm, mb_ext, mw, uc_tiles.get("uc_floor_ceramic_40cm", 0.8), world_axis=False
            )
            counts["west_floor_uv_synced"] += len(mb_ext)
        # Item 3 (Fix #4): Restore original South 5F terrace textures (minecraft_concrete_silver_-1 -> granite_grey,
        # minecraft_concrete_green_-1 -> olive concrete granite clone), fix 1cm Z=54.19..54.20 overlap, & flatten to Z=54.200.
        olive_mat = bpy.data.materials.get("PBR_ARCH_uc_terrace_olive_green")
        if olive_mat is None:
            gran_src = bpy.data.materials["PBR_ARCH_uc_stone_granite_grey"]
            olive_mat = gran_src.copy()
            olive_mat.name = "PBR_ARCH_uc_terrace_olive_green"
            if olive_mat.use_nodes and olive_mat.node_tree:
                nt = olive_mat.node_tree
                bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bsdf is not None:
                    bc_in = bsdf.inputs["Base Color"]
                    mix_node = nt.nodes.new("ShaderNodeMix")
                    mix_node.data_type = "RGBA"
                    mix_node.blend_type = "MULTIPLY"
                    mix_node.inputs["Factor"].default_value = 1.0
                    mix_node.inputs[7].default_value = (0.445, 0.589, 0.301, 1.0)
                    if bc_in.links:
                        src_sock = bc_in.links[0].from_socket
                        nt.links.remove(bc_in.links[0])
                        nt.links.new(src_sock, mix_node.inputs[6])
                    else:
                        mix_node.inputs[6].default_value = bc_in.default_value
                    nt.links.new(mix_node.outputs[2], bc_in)
                for nd in nt.nodes:
                    if nd.type in ("NORMAL_MAP", "BUMP") and "Strength" in nd.inputs:
                        nd.inputs["Strength"].default_value = 0.35
        idx_gr_5f = _ensure_mat_slot(mb_obj, "PBR_ARCH_uc_stone_granite_grey")
        idx_gn_5f = _ensure_mat_slot(mb_obj, "PBR_ARCH_uc_terrace_olive_green")
        idx_char_5f = next(
            (i for i, m in enumerate(mb_obj.data.materials) if m and m.name == "PBR_ARCH_uc_ext_harrison_charcoal"),
            None,
        )
        idx_dg_5f = next(
            (i for i, m in enumerate(mb_obj.data.materials) if m and m.name == "PBR_ARCH_uc_plinth_uc_darkgreen"),
            None,
        )
        mw_inv_mb = mw.inverted()
        terrace_sil: list[bmesh.types.BMFace] = []
        terrace_grn: list[bmesh.types.BMFace] = []
        terrace_ov_src: list[bmesh.types.BMFace] = []
        for f in bm.faces:
            if not f.is_valid:
                continue
            wn = (rot_mw @ f.normal).normalized()
            if wn.z <= 0.85:
                continue
            w_vs = [mw @ v.co for v in f.verts]
            wz_avg = sum(v.z for v in w_vs) / len(w_vs)
            if not (54.17 <= wz_avg <= 54.22 and (max(v.z for v in w_vs) - min(v.z for v in w_vs)) <= 0.05):
                continue
            wx_min, wx_max = min(v.x for v in w_vs), max(v.x for v in w_vs)
            wy_min, wy_max = min(v.y for v in w_vs), max(v.y for v in w_vs)
            if not (15.0 <= wx_min and wx_max <= 47.2 and -608.5 <= wy_min and wy_max <= -590.5):
                continue
            if idx_char_5f is not None and f.material_index == idx_char_5f:
                terrace_sil.append(f)
            elif idx_dg_5f is not None and f.material_index == idx_dg_5f:
                terrace_grn.append(f)
                if wx_min < 29.10 and wy_min < -600.81 and wx_max > 29.15 and wy_max > -600.79:
                    terrace_ov_src.append(f)

        all_terrace = terrace_sil + terrace_grn
        if all_terrace:
            t_set = set(all_terrace)
            t_bnd = [
                e for f in all_terrace for e in f.edges
                if any(lf not in t_set and abs((rot_mw @ lf.normal).z) < 0.5 for lf in e.link_faces)
            ]
            if t_bnd:
                bmesh.ops.split_edges(bm, edges=t_bnd)

        if terrace_ov_src:
            ov_s_set = set(terrace_ov_src)
            ov_bnd_s = [e for f in terrace_ov_src for e in f.edges if any(lf not in ov_s_set for lf in e.link_faces)]
            if ov_bnd_s:
                bmesh.ops.split_edges(bm, edges=ov_bnd_s)
            ov_edges_s = {e for f in terrace_ov_src if f.is_valid for e in f.edges}
            ov_verts_s = {v for f in terrace_ov_src if f.is_valid for v in f.verts}
            ret_y = bmesh.ops.bisect_plane(
                bm,
                geom=[f for f in terrace_ov_src if f.is_valid] + list(ov_edges_s) + list(ov_verts_s),
                plane_co=mw_inv_mb @ Vector((30.0, -600.800, 54.200)),
                plane_no=(mw_inv_mb.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized(),
                clear_outer=False,
                clear_inner=False,
                use_snap_center=False,
            )
            front_pieces = []
            for g in ret_y.get("geom", []):
                if isinstance(g, bmesh.types.BMFace) and g.is_valid:
                    if g not in terrace_grn:
                        terrace_grn.append(g)
                    cen_y = sum((mw @ v.co).y for v in g.verts) / len(g.verts)
                    if cen_y < -600.800:
                        front_pieces.append(g)
            for f in list(terrace_ov_src):
                if f.is_valid and f not in front_pieces:
                    cen_y = sum((mw @ v.co).y for v in f.verts) / len(f.verts)
                    if cen_y < -600.800:
                        front_pieces.append(f)
            if front_pieces:
                fp_set = set(front_pieces)
                fp_bnd = [e for f in front_pieces for e in f.edges if any(lf not in fp_set for lf in e.link_faces)]
                if fp_bnd:
                    bmesh.ops.split_edges(bm, edges=fp_bnd)
                fp_edges = {e for f in front_pieces if f.is_valid for e in f.edges}
                fp_verts = {v for f in front_pieces if f.is_valid for v in f.verts}
                bmesh.ops.bisect_plane(
                    bm,
                    geom=[f for f in front_pieces if f.is_valid] + list(fp_edges) + list(fp_verts),
                    plane_co=mw_inv_mb @ Vector((29.110, -604.0, 54.200)),
                    plane_no=(mw_inv_mb.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized(),
                    clear_inner=True,
                    clear_outer=False,
                    use_snap_center=False,
                )
            # Re-scan all valid +Z darkgreen terrace faces after bisects so split East half (X=[29.11..40.11]) is included
            grn_set = {f for f in terrace_grn if f.is_valid}
            if idx_dg_5f is not None:
                for f in bm.faces:
                    if not f.is_valid or f in grn_set or f.material_index != idx_dg_5f:
                        continue
                    if (rot_mw @ f.normal).normalized().z <= 0.85:
                        continue
                    w_vs = [mw @ v.co for v in f.verts]
                    wz_avg = sum(v.z for v in w_vs) / len(w_vs)
                    if not (54.17 <= wz_avg <= 54.22 and (max(v.z for v in w_vs) - min(v.z for v in w_vs)) <= 0.05):
                        continue
                    if 15.0 <= min(v.x for v in w_vs) and max(v.x for v in w_vs) <= 47.2 and -608.5 <= min(v.y for v in w_vs) and max(v.y for v in w_vs) <= -590.5:
                        terrace_grn.append(f)
                        grn_set.add(f)

        valid_sil = [f for f in terrace_sil if f.is_valid]
        valid_grn = [f for f in terrace_grn if f.is_valid]
        for f in valid_sil:
            f.material_index = idx_gr_5f
            for v in f.verts:
                wco = mw @ v.co
                if abs(wco.z - 54.200) <= 0.05:
                    v.co = mw_inv_mb @ Vector((wco.x, wco.y, 54.200))
        for f in valid_grn:
            f.material_index = idx_gn_5f
            for v in f.verts:
                wco = mw @ v.co
                if abs(wco.z - 54.200) <= 0.05:
                    v.co = mw_inv_mb @ Vector((wco.x, wco.y, 54.200))
        # Match charcoal side slab faces of South 5F terrace (Z=53.20..54.20) to granite_grey
        if idx_char_5f is not None:
            for f in bm.faces:
                if not f.is_valid or f.material_index != idx_char_5f:
                    continue
                w_vs = [mw @ v.co for v in f.verts]
                if 53.18 <= min(v.z for v in w_vs) and max(v.z for v in w_vs) <= 54.22:
                    if 15.0 <= min(v.x for v in w_vs) and max(v.x for v in w_vs) <= 47.2 and -608.5 <= min(v.y for v in w_vs) and max(v.y for v in w_vs) <= -590.5:
                        f.material_index = idx_gr_5f
                        valid_sil.append(f)
        # Close open -Y front fascia edge at Y=-607.800, Z=[53.200, 54.200] across X=[15.110..35.110]
        fascia_sil: list[bmesh.types.BMFace] = []
        fascia_grn: list[bmesh.types.BMFace] = []
        for x0, x1, mat_i, dst_l in (
            (15.110, 29.110, idx_gr_5f, fascia_sil),
            (29.110, 33.110, idx_gn_5f, fascia_grn),
            (33.110, 35.110, idx_gr_5f, fascia_sil),
        ):
            q_vs = [
                bm.verts.new(mw_inv_mb @ Vector((x0, -607.800, 53.200))),
                bm.verts.new(mw_inv_mb @ Vector((x1, -607.800, 53.200))),
                bm.verts.new(mw_inv_mb @ Vector((x1, -607.800, 54.200))),
                bm.verts.new(mw_inv_mb @ Vector((x0, -607.800, 54.200))),
            ]
            nf_f = bm.faces.new(q_vs)
            nf_f.material_index = mat_i
            bm.normal_update()
            if (rot_mw @ nf_f.normal).y >= 0.0:
                nf_f.normal_flip()
            dst_l.append(nf_f)
        valid_sil.extend(fascia_sil)
        valid_grn.extend(fascia_grn)
        # Item C (v1.4.12): Seal 5F South Terrace North wall-base darkgreen strip & slanted sunken slot
        # flush at Z=54.200 with olive concrete, staying strictly South of the diagonal wall base.
        north_terrace_quads = (
            ((16.105, -599.803), (17.105, -599.803), (17.105, -598.802), (16.105, -598.802)),
            ((17.105, -600.804), (18.105, -600.887), (18.105, -598.802), (17.105, -598.802)),
            ((18.105, -600.887), (28.105, -601.719), (28.105, -599.958), (18.105, -598.802)),
            ((28.105, -601.719), (29.110, -601.802), (29.110, -600.800), (28.105, -600.800)),
        )
        north_added: list[bmesh.types.BMFace] = []
        for quad_xy in north_terrace_quads:
            q_vs = [bm.verts.new(mw_inv_mb @ Vector((px, py, 54.200))) for px, py in quad_xy]
            nf_n = bm.faces.new(q_vs)
            nf_n.material_index = idx_gn_5f
            bm.normal_update()
            if (rot_mw @ nf_n.normal).z < 0.0:
                nf_n.normal_flip()
            north_added.append(nf_n)
        valid_grn.extend(north_added)
        counts["main_5f_north_strip_sealed"] = len(north_added)
        if valid_sil:
            _project_faces_campus_box_uv(
                bm, valid_sil, mw, uc_tiles.get("uc_stone_granite_grey", 0.9), world_axis=True
            )
        if valid_grn:
            _project_faces_campus_box_uv(
                bm, valid_grn, mw, uc_tiles.get("uc_stone_granite_grey", 0.9), world_axis=True
            )
        counts["main_south_5f_terrace_reassigned"] = len(valid_sil) + len(valid_grn)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(mb_obj.data)
        bm.free()
        assert not mb_obj.data.validate(verbose=False), "MAIN_BUILDING failed mesh.validate()"
        mb_obj.data.update()

    # 7. Group B: Connected Ceilings across Arch, Gymnasium, PE, and MAIN_INFRA_WHOLE_Building
    canon_ceil_z = (35.200, 36.200, 40.950, 45.700, 50.200, 50.450, 50.700, 55.200, 60.200)
    ceil_objs = [
        o
        for o in bpy.data.objects
        if o.type == "MESH"
        and (
            o.name.startswith("Arch_")
            or o.name.startswith("Gymnasium_")
            or o.name.startswith("PE_")
            or o.name == "MAIN_INFRA_WHOLE_Building"
        )
    ]
    counts["ceil_cove_to_white"] = 0
    counts["ceil_z_snapped"] = 0
    counts["ceil_dup_removed"] = 0
    counts["ceil_uv_projected"] = 0
    ceil_tile_m = 2.4
    for cobj in ceil_objs:
        idx_wh = _ensure_mat_slot(cobj, "PBR_ARCH_uc_ext_harrison_white")
        idx_cove_set = {
            i for i, m in enumerate(cobj.data.materials) if m and m.name == "PBR_ARCH_uc_ceiling_6f_cove_drywall"
        }
        bm = bmesh.new()
        bm.from_mesh(cobj.data)
        mw = cobj.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()

        white_ceils: list[tuple[bmesh.types.BMFace, float]] = []
        for f in bm.faces:
            wn = (rot_mw @ f.normal).normalized()
            if wn.z >= -0.65:
                continue
            if f.material_index in idx_cove_set:
                f.material_index = idx_wh
                counts["ceil_cove_to_white"] += 1
            if f.material_index == idx_wh and wn.z < -0.85:
                wz_avg = sum((mw @ v.co).z for v in f.verts) / len(f.verts)
                white_ceils.append((f, wz_avg))

        # Snap hairline ceiling Z offsets (e.g. 40.922 / 40.947 -> 40.950) cleanly without distorting tall walls
        snap_verts: dict[bmesh.types.BMVert, float] = {}
        snap_faces_split: list[tuple[bmesh.types.BMFace, float]] = []
        for f, wz_avg in white_ceils:
            best_z = None
            best_d = 0.0351
            for cz in canon_ceil_z:
                d = abs(wz_avg - cz)
                if d < best_d:
                    best_d = d
                    best_z = cz
            if best_z is None or best_d < 0.0005:
                continue
            need_split = False
            for v in f.verts:
                for lf in v.link_faces:
                    if lf == f:
                        continue
                    lwn = (rot_mw @ lf.normal).normalized()
                    if abs(lwn.z) < 0.5:
                        lzs = [(mw @ lv.co).z for lv in lf.verts]
                        if max(lzs) - min(lzs) > 0.45:
                            need_split = True
                            break
                if need_split:
                    break
            if need_split:
                snap_faces_split.append((f, best_z))
            else:
                for v in f.verts:
                    wz = (mw @ v.co).z
                    if abs(wz - best_z) <= 0.036:
                        snap_verts[v] = best_z
            counts["ceil_z_snapped"] += 1

        if snap_faces_split:
            split_edges = list({e for f, _ in snap_faces_split for e in f.edges})
            bmesh.ops.split_edges(bm, edges=split_edges)
            for f, best_z in snap_faces_split:
                if f.is_valid:
                    for v in f.verts:
                        wz = (mw @ v.co).z
                        if abs(wz - best_z) <= 0.036:
                            v.co = mw_inv @ Vector(((mw @ v.co).x, (mw @ v.co).y, best_z))
        for v, best_z in snap_verts.items():
            if v.is_valid:
                w = mw @ v.co
                v.co = mw_inv @ Vector((w.x, w.y, best_z))
        bm.normal_update()

        # Deduplicate overlapping coplanar -Z white ceiling slabs using exact 2D triangle containment
        from mathutils.geometry import intersect_point_tri_2d, tessellate_polygon

        ceil_recs = []
        for f in bm.faces:
            if not f.is_valid or f.material_index != idx_wh:
                continue
            wn = (rot_mw @ f.normal).normalized()
            if wn.z >= -0.85:
                continue
            ls = [m_campus_inv @ (mw @ v.co) for v in f.verts]
            pts2d = [Vector((p.x, p.y)) for p in ls]
            wz_avg = sum((mw @ v.co).z for v in f.verts) / len(f.verts)
            cen2d = sum(pts2d, Vector((0.0, 0.0))) / len(pts2d)
            area = f.calc_area()
            tris = [(pts2d[t[0]], pts2d[t[1]], pts2d[t[2]]) for t in tessellate_polygon([pts2d])]
            ceil_recs.append((area, wz_avg, cen2d, pts2d, tris, f))
        ceil_recs.sort(key=lambda r: r[0], reverse=True)
        kept_recs = []
        dup_del = []
        for area, wz, cen2d, pts2d, tris, f in ceil_recs:
            is_dup = False
            for ka, kwz, kcen2d, kpts2d, ktris, _ in kept_recs:
                if abs(wz - kwz) <= 0.006:
                    if (cen2d - kcen2d).length <= 0.15 and abs(area - ka) <= 0.05 * max(area, ka):
                        is_dup = True
                        break
                    if ktris and any(intersect_point_tri_2d(cen2d, t0, t1, t2) for t0, t1, t2 in ktris):
                        inside_cnt = sum(
                            1 for p in pts2d if any(intersect_point_tri_2d(p, t0, t1, t2) for t0, t1, t2 in ktris)
                        )
                        if inside_cnt >= max(3, int(math.ceil(0.85 * len(pts2d)))) and ka >= area * 0.99:
                            is_dup = True
                            break
            if is_dup:
                dup_del.append(f)
            else:
                kept_recs.append((area, wz, cen2d, pts2d, tris, f))
        if dup_del:
            bmesh.ops.delete(bm, geom=dup_del, context="FACES")
            counts["ceil_dup_removed"] += len(dup_del)
        _prune_loose_verts(bm)

        proj_ceils = [
            f
            for f in bm.faces
            if f.is_valid and f.material_index == idx_wh and (rot_mw @ f.normal).normalized().z < -0.85
        ]
        if proj_ceils:
            _project_faces_campus_box_uv(bm, proj_ceils, mw, ceil_tile_m, world_axis=False)
            counts["ceil_uv_projected"] += len(proj_ceils)
        bm.normal_update()
        bm.to_mesh(cobj.data)
        bm.free()
        assert not cobj.data.validate(verbose=False), f"{cobj.name} failed mesh.validate()"
        cobj.data.update()

    # Item 6: Unify Main <-> MAIN_INFRA connecting balcony ceilings (2F Z=43.200, 3F Z=47.950/48.200)
    # Remove lower z=43.05..43.195 overlap strips (incl. MI:p4098 darkgreen at z=43.075), convert darkgreen/cove -Z
    # soffits (MI:p2289, M3:p2912/p454/p918/p2128/p2200, MB:p3250/8265/8244/7053) -> white, snap Z, & re-UV.
    counts["balcony_ceil_fixed"] = 0
    for b_name in ("MAIN_INFRA_WHOLE_Building", "Main_2nd_Floor_obj", "Main_3RD_Floor_obj", "Main_3RD_Floor_obj1", "MAIN_BUILDING"):
        b_obj = bpy.data.objects.get(b_name)
        if b_obj is None or b_obj.type != "MESH":
            continue
        idx_wh_b = _ensure_mat_slot(b_obj, "PBR_ARCH_uc_ext_harrison_white")
        conv_idx = {
            i
            for i, m in enumerate(b_obj.data.materials)
            if m and m.name in ("PBR_ARCH_uc_plinth_uc_darkgreen", "PBR_ARCH_uc_ceiling_6f_cove_drywall")
        }
        bm = bmesh.new()
        bm.from_mesh(b_obj.data)
        mw = b_obj.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()
        del_low = []
        changed_ceils: list[tuple[bmesh.types.BMFace, float]] = []
        bal_riser_wh: list[bmesh.types.BMFace] = []
        for f in bm.faces:
            w_vs = [mw @ v.co for v in f.verts]
            cen = sum(w_vs, Vector()) / len(w_vs)
            zs = [p.z for p in w_vs]
            if not (15.0 <= cen.x <= 55.0 and -556.0 <= cen.y <= -526.0):
                continue
            # Also convert vertical 25cm darkgreen step risers (47.90..48.25) on 3F connecting ceiling to white
            if f.material_index in conv_idx and 47.90 <= min(zs) and max(zs) <= 48.25:
                wn_r = (rot_mw @ f.normal).normalized()
                if -0.85 <= wn_r.z < 0.85:
                    f.material_index = idx_wh_b
                    bal_riser_wh.append(f)
                    counts["balcony_ceil_fixed"] += 1
                    continue
            wn = (rot_mw @ f.normal).normalized()
            if wn.z >= -0.85:
                continue
            if (max(zs) - min(zs)) > 0.08:
                continue
            # Delete jagged lower overlap soffits (MI:p4105/p4098 etc. at z=43.05..43.195) under Z=43.200
            if (
                b_name == "MAIN_INFRA_WHOLE_Building"
                and (f.material_index == idx_wh_b or f.material_index in conv_idx)
                and 43.05 <= cen.z <= 43.195
                and f.calc_area() <= 6.0
            ):
                del_low.append(f)
                continue
            target_cz = None
            if 43.05 <= cen.z <= 43.30:
                target_cz = 43.200
            elif 47.80 <= cen.z <= 48.10:
                target_cz = 47.950
            elif 48.10 < cen.z <= 48.30:
                target_cz = 48.200
            if target_cz is None:
                continue
            if f.material_index in conv_idx:
                f.material_index = idx_wh_b
                changed_ceils.append((f, target_cz))
                counts["balcony_ceil_fixed"] += 1
            elif f.material_index == idx_wh_b:
                changed_ceils.append((f, target_cz))
        if del_low:
            bmesh.ops.delete(bm, geom=del_low, context="FACES")
            counts["balcony_ceil_fixed"] += len(del_low)
        split_e: set[bmesh.types.BMEdge] = set()
        valid_ceils = [(f, cz) for f, cz in changed_ceils if f.is_valid]
        c_set = {f for f, _ in valid_ceils}
        for f, _ in valid_ceils:
            for e in f.edges:
                if any(lf not in c_set and abs((rot_mw @ lf.normal).z) < 0.5 for lf in e.link_faces):
                    split_e.add(e)
        if split_e:
            bmesh.ops.split_edges(bm, edges=list(split_e))
        for f, cz in valid_ceils:
            if not f.is_valid:
                continue
            for v in f.verts:
                wco = mw @ v.co
                if abs(wco.z - cz) <= 0.10:
                    v.co = mw_inv @ Vector((wco.x, wco.y, cz))
        all_bal_wh = [
            f
            for f in bm.faces
            if f.is_valid
            and f.material_index == idx_wh_b
            and (rot_mw @ f.normal).normalized().z < -0.85
            and 15.0 <= (sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)).x <= 55.0
            and -556.0 <= (sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)).y <= -526.0
            and (
                abs((sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)).z - 43.200) <= 0.06
                or abs((sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)).z - 47.950) <= 0.06
                or abs((sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)).z - 48.200) <= 0.06
            )
        ]
        proj_bal_uv = list(all_bal_wh) + [f for f in bal_riser_wh if f.is_valid]
        if proj_bal_uv:
            _project_faces_campus_box_uv(bm, proj_bal_uv, mw, ceil_tile_m, world_axis=False)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(b_obj.data)
        bm.free()
        assert not b_obj.data.validate(verbose=False), f"{b_name} failed mesh.validate() after balcony ceil fix"
        b_obj.data.update()

    # Item 9-G5: Gymnasium_5th_floor_and_roof NE fascia horizontal grout slit backing (d=+0.249 hides d=-1.217)
    counts["gym5_louver_backing_added"] = 0
    g5_obj = bpy.data.objects.get("Gymnasium_5th_floor_and_roof")
    if g5_obj is not None and g5_obj.type == "MESH":
        idx_wh_g5 = _ensure_mat_slot(g5_obj, "PBR_ARCH_uc_ext_harrison_white")
        bm = bmesh.new()
        bm.from_mesh(g5_obj.data)
        mw = g5_obj.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()
        n_n = Vector((-0.3162278, 0.9486833, 0.0)).normalized()
        t_x = Vector((0.9486833, 0.3162278, 0.0)).normalized()
        d_base = -516.0394 + 0.249
        q_pts = [
            t_x * (-105.0) + n_n * d_base + Vector((0.0, 0.0, 55.70)),
            t_x * (-90.0) + n_n * d_base + Vector((0.0, 0.0, 55.70)),
            t_x * (-90.0) + n_n * d_base + Vector((0.0, 0.0, 60.20)),
            t_x * (-105.0) + n_n * d_base + Vector((0.0, 0.0, 60.20)),
        ]
        qf = bm.faces.new([bm.verts.new(mw_inv @ p) for p in q_pts])
        qf.material_index = idx_wh_g5
        bm.normal_update()
        if (rot_mw @ qf.normal).dot(n_n) < 0.0:
            qf.normal_flip()
        _project_faces_campus_box_uv(bm, [qf], mw, ceil_tile_m, world_axis=False)
        bm.to_mesh(g5_obj.data)
        bm.free()
        assert not g5_obj.data.validate(verbose=False), "Gymnasium_5th_floor_and_roof failed mesh.validate()"
        g5_obj.data.update()
        counts["gym5_louver_backing_added"] = 1

    # Note: Do not bisect MAIN_INFRA p=5800 at x=22.10; bisecting p5800's shared vertex at lX=38,lY=-5 deletes MI p=14025 (103.13 m^2).

    # 8. Group C: BRS 5F bridge deduplication, clean bridge closure, _obj1 consolidation, & 12-floor BRS audit
    counts["brs_bridge_deleted"] = 0
    counts["brs_dups_and_zerof_removed"] = 0
    counts["brs_consolidated_objs"] = 0

    b5_1 = bpy.data.objects.get("BRS_5th_floor_obj1")
    if b5_1 is not None and b5_1.type == "MESH":
        bm = bmesh.new()
        bm.from_mesh(b5_1.data)
        mw = b5_1.matrix_world
        del_f = []
        for f in bm.faces:
            m = b5_1.data.materials[f.material_index] if 0 <= f.material_index < len(b5_1.data.materials) else None
            mname = m.name if m else ""
            w_cen = sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)
            area = f.calc_area()
            if (
                (mname == "PBR_GYM_steel_truss_darkgreen" and 44.5 <= w_cen.x <= 46.5 and -582.0 <= w_cen.y <= -575.0 and 54.0 <= w_cen.z <= 54.4)
                or (mname == "PBR_ARCH_uc_plinth_uc_darkgreen" and area < 0.02 and 45.5 <= w_cen.x <= 47.2 and -582.0 <= w_cen.y <= -574.0 and 54.3 <= w_cen.z <= 55.7)
                or (mname == "PBR_ARCH_uc_ext_harrison_white" and area < 0.05 and 45.5 <= w_cen.x <= 47.2 and -581.8 <= w_cen.y <= -581.6 and 55.4 <= w_cen.z <= 55.7)
            ):
                del_f.append(f)
        if del_f:
            bmesh.ops.delete(bm, geom=del_f, context="FACES")
            counts["brs_bridge_deleted"] += len(del_f)
        _prune_loose_verts(bm)
        bm.to_mesh(b5_1.data)
        bm.free()
        b5_1.data.update()

    b4 = bpy.data.objects.get("BRS_4th_floor_obj")
    if b4 is not None and b4.type == "MESH":
        bm = bmesh.new()
        bm.from_mesh(b4.data)
        mw = b4.matrix_world
        del_f = []
        for f in bm.faces:
            m = b4.data.materials[f.material_index] if 0 <= f.material_index < len(b4.data.materials) else None
            mname = m.name if m else ""
            w_vs = [mw @ v.co for v in f.verts]
            w_cen = sum(w_vs, Vector()) / len(w_vs)
            wz_max = max(v.z for v in w_vs)
            wz_min = min(v.z for v in w_vs)
            if (
                (mname == "PBR_GYM_steel_truss_darkgreen" and 44.0 <= w_cen.x <= 47.2 and -588.6 <= w_cen.y <= -575.5 and wz_max <= 53.25 and wz_min >= 53.15)
                or (mname == "PBR_ARCH_uc_metal_anodized_dark" and 44.0 <= w_cen.x <= 47.2 and -588.6 <= w_cen.y <= -573.8 and 53.3 <= w_cen.z <= 54.25)
                or (mname == "PBR_ARCH_uc_ext_harrison_white" and 44.10 <= w_cen.x <= 47.15 and -582.55 <= w_cen.y <= -581.55 and 53.40 <= w_cen.z <= 53.50)
            ):
                del_f.append(f)
        if del_f:
            bmesh.ops.delete(bm, geom=del_f, context="FACES")
            counts["brs_bridge_deleted"] += len(del_f)
        _prune_loose_verts(bm)
        bm.to_mesh(b4.data)
        bm.free()
        b4.data.update()

    b5 = bpy.data.objects.get("BRS_5th_floor_obj")
    if b5 is not None and b5.type == "MESH":
        bm = bmesh.new()
        bm.from_mesh(b5.data)
        mw = b5.matrix_world
        mw_inv = mw.inverted()
        idx_metal = _ensure_mat_slot(b5, "PBR_ARCH_uc_metal_anodized_dark")
        del_f = []
        for f in bm.faces:
            m = b5.data.materials[f.material_index] if 0 <= f.material_index < len(b5.data.materials) else None
            mname = m.name if m else ""
            w_vs = [mw @ v.co for v in f.verts]
            w_cen = sum(w_vs, Vector()) / len(w_vs)
            wz_max = max(v.z for v in w_vs)
            wz_min = min(v.z for v in w_vs)
            if (
                (mname == "PBR_GYM_steel_truss_darkgreen" and 44.0 <= w_cen.x <= 46.2 and -588.0 <= w_cen.y <= -575.5 and 53.15 <= w_cen.z <= 54.25)
                or (
                    mname == "PBR_ARCH_uc_metal_anodized_dark"
                    and 44.05 <= w_cen.x <= 46.0
                    and -581.7 <= w_cen.y <= -573.8
                    and (wz_max < 54.44 or wz_min < 54.15)
                )
            ):
                del_f.append(f)
        if del_f:
            bmesh.ops.delete(bm, geom=del_f, context="FACES")
            counts["brs_bridge_deleted"] += len(del_f)

        # Fix B1 (v2.0.9): Snap the pulled-in BRS 5F bridge deck vertex (45.423, -574.223) flush to 45.843
        # at the East railing and build a flush watertight landing wedge closing the diagonal gap + north notch.
        snapped_deck = 0
        for v in bm.verts:
            wv = mw @ v.co
            if 45.35 <= wv.x <= 45.55 and -574.30 <= wv.y <= -574.15 and 54.15 <= wv.z <= 54.50:
                v.co = mw_inv @ Vector((45.843, -574.223, wv.z))
                snapped_deck += 1
        counts["brs5_deck_verts_snapped"] = snapped_deck

        w_n0 = Vector((44.079, -574.541, 0.0))
        w_n1 = Vector((45.843, -573.898, 0.0))
        w_s1 = Vector((45.843, -574.223, 0.0))
        w_s0 = Vector((44.079, -575.147, 0.0))
        b_ring = [mw_inv @ Vector((p.x, p.y, 54.200)) for p in (w_s0, w_s1, w_n1, w_n0)]
        t_ring = [mw_inv @ Vector((p.x, p.y, 54.450)) for p in (w_s0, w_s1, w_n1, w_n0)]
        bv = [bm.verts.new(c) for c in b_ring]
        tv = [bm.verts.new(c) for c in t_ring]
        new_bridge_faces = [
            bm.faces.new(tv),
            bm.faces.new(list(reversed(bv))),
            bm.faces.new((bv[0], bv[1], tv[1], tv[0])),
            bm.faces.new((bv[1], bv[2], tv[2], tv[1])),
            bm.faces.new((bv[2], bv[3], tv[3], tv[2])),
            bm.faces.new((bv[3], bv[0], tv[0], tv[3])),
        ]
        for nf in new_bridge_faces:
            nf.material_index = idx_metal
        _project_faces_campus_box_uv(bm, new_bridge_faces, mw, uc_tiles.get("uc_metal_anodized_dark", 1.5), world_axis=False)
        bmesh.ops.recalc_face_normals(bm, faces=new_bridge_faces)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(b5.data)
        bm.free()
        b5.data.update()

    # Fix B2 (v2.0.9): Clad exposed recessed wall pockets & dark-green/wood horizontal slab stripes along the
    # BRS-to-MainInfra / Main East exterior seam (x=43.11..44.11, y=-588.8..-572.9, z=48.2..68.2) with clean
    # white concrete exterior wall surfaces matching PBR_ARCH_uc_ext_harrison_white.
    counts["brs_maininfra_concrete_wall_clad"] = 0
    for m_on in ("MAIN_BUILDING", "Main_6ft_Floor_obj", "Main_7th_Floor_obj"):
        mob = bpy.data.objects.get(m_on)
        if mob is None or mob.type != "MESH":
            continue
        idx_wh_m = _ensure_mat_slot(mob, "PBR_ARCH_uc_ext_harrison_white")
        idx_dg_m = _ensure_mat_slot(mob, "PBR_ARCH_uc_plinth_uc_darkgreen")
        bm = bmesh.new()
        bm.from_mesh(mob.data)
        mw = mob.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()
        recol = []
        recol_dg = []
        for f in bm.faces:
            m = mob.data.materials[f.material_index] if 0 <= f.material_index < len(mob.data.materials) else None
            mname = m.name if m else ""
            if mname not in ("PBR_ARCH_uc_plinth_uc_darkgreen", "PBR_ARCH_uc_room_wood_plank_warm"):
                continue
            wn = (rot_mw @ f.normal).normalized()
            if wn.x < 0.7:
                continue
            pts = [mw @ v.co for v in f.verts]
            xs = [p.x for p in pts]
            ys = [p.y for p in pts]
            zs = [p.z for p in pts]
            if 43.05 <= min(xs) and max(xs) <= 44.16 and -588.90 <= min(ys) and max(ys) <= -571.40 and 38.00 <= min(zs) and max(zs) <= 68.30:
                f.material_index = idx_wh_m
                recol.append(f)

        def _append_prism_world(quad_xy: list[tuple[float, float]], z0_w: float, z1_w: float, mat_idx: int) -> list[bmesh.types.BMFace]:
            b_vs = [bm.verts.new(mw_inv @ Vector((qx, qy, z0_w))) for qx, qy in quad_xy]
            t_vs = [bm.verts.new(mw_inv @ Vector((qx, qy, z1_w))) for qx, qy in quad_xy]
            out_f: list[bmesh.types.BMFace] = []
            for q in (
                (t_vs[0], t_vs[1], t_vs[2], t_vs[3]),
                (b_vs[0], b_vs[3], b_vs[2], b_vs[1]),
                (b_vs[0], b_vs[1], t_vs[1], t_vs[0]),
                (b_vs[1], b_vs[2], t_vs[2], t_vs[1]),
                (b_vs[2], b_vs[3], t_vs[3], t_vs[2]),
                (b_vs[3], b_vs[0], t_vs[0], t_vs[3]),
            ):
                nf = bm.faces.new(q)
                nf.material_index = mat_idx
                out_f.append(nf)
            bmesh.ops.recalc_face_normals(bm, faces=out_f)
            return out_f

        if m_on == "MAIN_BUILDING":
            # Ground-to-4F courtyard wall closure (Z=36.20..48.85, clamped flush to x1=44.080 & 10cm below Z=48.950
            # ceramic walkway to eliminate 5F doorway Z-fighting) + ONLY the 5F South seam gap (Y=-575.147..-574.554).
            lower_xy = [(43.610, -575.147), (44.080, -575.147), (44.080, -571.655), (43.610, -571.811)]
            seam_xy = [(43.610, -575.147), (44.080, -575.147), (44.080, -574.554), (43.610, -574.712)]
            recol.extend(_append_prism_world(lower_xy, 36.200, 48.850, idx_wh_m))
            recol_dg.extend(_append_prism_world(seam_xy, 48.950, 49.700, idx_dg_m))
            recol.extend(_append_prism_world(seam_xy, 49.700, 54.200, idx_wh_m))
        if m_on == "Main_6ft_Floor_obj":
            # South recessed bay (Z=54.70..64.20) + North bay flush at X=44.080, Y<=-574.422 with continuous 6F darkgreen dado (Z=59.20..60.20)
            south_xy = [(43.360, -586.800), (44.115, -586.800), (44.115, -582.535), (43.360, -582.535)]
            north_xy = [(43.360, -582.535), (44.080, -582.535), (44.080, -574.422), (43.360, -574.422)]
            recol.extend(_append_prism_world(south_xy, 54.700, 64.200, idx_wh_m))
            recol_dg.extend(_append_prism_world(north_xy, 59.200, 60.200, idx_dg_m))
            recol.extend(_append_prism_world(north_xy, 60.200, 64.200, idx_wh_m))
        if m_on == "Main_7th_Floor_obj":
            # Fill the 7F plinth notch between p=3251 & p=4795 (y=-580.18..-579.05, z=64.20..64.70) flush at x=44.115
            notch_xy = [(43.110, -580.185), (44.115, -580.185), (44.115, -579.045), (43.110, -579.045)]
            recol.extend(_append_prism_world(notch_xy, 64.200, 64.700, idx_wh_m))
        if recol:
            _project_faces_campus_box_uv(bm, recol, mw, uc_tiles.get("uc_ext_harrison_white", 2.4), world_axis=True)
            counts["brs_maininfra_concrete_wall_clad"] += len(recol)
        if recol_dg:
            _project_faces_campus_box_uv(bm, recol_dg, mw, uc_tiles.get("uc_plinth_uc_darkgreen", 2.0), world_axis=True)
            counts["brs_maininfra_concrete_wall_clad"] += len(recol_dg)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(mob.data)
        bm.free()
        assert not mob.data.validate(verbose=False), f"{m_on} failed mesh.validate()"
        mob.data.update()

    # Consolidate (_obj1 -> target) & filter duplicate/micro-island faces before joining
    for donor_name, target_name in (
        ("BRS_4th_floor_obj1", "BRS_4th_floor_obj"),
        ("BRS_5th_floor_obj1", "BRS_5th_floor_obj"),
        ("Main_3RD_Floor_obj", "Main_3RD_Floor_obj1"),
    ):
        donor = bpy.data.objects.get(donor_name)
        target = bpy.data.objects.get(target_name)
        if donor is None or target is None or donor.type != "MESH" or target.type != "MESH":
            continue
        t_sigs = []
        mw_t = target.matrix_world
        rot_t = mw_t.to_3x3()
        for p in target.data.polygons:
            if not target.data.vertices:
                continue
            w_c = sum((mw_t @ target.data.vertices[vi].co for vi in p.vertices), Vector()) / len(p.vertices)
            w_n = (rot_t @ p.normal).normalized()
            t_sigs.append((w_c, w_n))

        bm_d = bmesh.new()
        bm_d.from_mesh(donor.data)
        mw_d = donor.matrix_world
        rot_d = mw_d.to_3x3()
        tiny_islands: set[bmesh.types.BMFace] = set()
        if donor_name.startswith("BRS_"):
            visited: set[bmesh.types.BMFace] = set()
            for f0 in bm_d.faces:
                if f0 in visited:
                    continue
                comp = []
                q = [f0]
                visited.add(f0)
                while q:
                    cur = q.pop()
                    comp.append(cur)
                    for e in cur.edges:
                        for nf in e.link_faces:
                            if nf not in visited:
                                visited.add(nf)
                                q.append(nf)
                if len(comp) <= 2 and max(cf.calc_area() for cf in comp) < 0.06:
                    tiny_islands.update(comp)

        dup_d = []
        for f in bm_d.faces:
            area = f.calc_area()
            if area < 1e-5 or f in tiny_islands:
                dup_d.append(f)
                continue
            w_c = sum((mw_d @ v.co for v in f.verts), Vector()) / len(f.verts)
            w_n = (rot_d @ f.normal).normalized()
            if any((w_c - tc).length <= 0.02 and w_n.dot(tn) > 0.98 for tc, tn in t_sigs if abs(w_c.z - tc.z) <= 0.03 and abs(w_c.x - tc.x) <= 0.03):
                dup_d.append(f)
        if dup_d:
            bmesh.ops.delete(bm_d, geom=dup_d, context="FACES")
            counts["brs_dups_and_zerof_removed"] += len(dup_d)
        _prune_loose_verts(bm_d)
        remain_d = len(bm_d.faces)
        bm_d.to_mesh(donor.data)
        bm_d.free()
        donor.data.update()

        if remain_d == 0:
            bpy.data.objects.remove(donor, do_unlink=True)
        else:
            bpy.ops.object.select_all(action="DESELECT")
            target.select_set(True)
            donor.select_set(True)
            bpy.context.view_layer.objects.active = target
            bpy.ops.object.join()
            # Deduplicate material slots on joined target
            u_mats = []
            remap = {}
            for i, m in enumerate(target.data.materials):
                if m not in u_mats:
                    u_mats.append(m)
                remap[i] = u_mats.index(m)
            n_idx = [remap[p.material_index] for p in target.data.polygons]
            target.data.materials.clear()
            for m in u_mats:
                target.data.materials.append(m)
            target.data.polygons.foreach_set("material_index", n_idx)
            target.data.update()
        counts["brs_consolidated_objs"] += 1

    b9_1 = bpy.data.objects.get("BRS_9th_floor_obj1")
    if b9_1 is not None and bpy.data.objects.get("BRS_8th_floor_obj") is None:
        b9_1.name = "BRS_8th_floor_obj"

    # Full 12-floor BRS cleanup (zeroF + intra-object duplicates + looseV)
    brs_objs = sorted([o for o in bpy.data.objects if o.type == "MESH" and o.name.startswith("BRS_")], key=lambda x: x.name)
    assert len(brs_objs) == 12, f"Expected 12 BRS floor objects, got {[o.name for o in brs_objs]}"
    for bobj in brs_objs:
        bm = bmesh.new()
        bm.from_mesh(bobj.data)
        mw = bobj.matrix_world
        rot_mw = mw.to_3x3()
        seen_sig: set[tuple] = set()
        rem_f = []
        for f in bm.faces:
            area = f.calc_area()
            if area < 1e-6:
                rem_f.append(f)
                continue
            w_c = sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)
            w_n = (rot_mw @ f.normal).normalized()
            sig = (
                round(w_c.x, 2),
                round(w_c.y, 2),
                round(w_c.z, 2),
                round(w_n.x, 1),
                round(w_n.y, 1),
                round(w_n.z, 1),
                round(area, 2),
            )
            if sig in seen_sig:
                rem_f.append(f)
            else:
                seen_sig.add(sig)
        if rem_f:
            bmesh.ops.delete(bm, geom=rem_f, context="FACES")
            counts["brs_dups_and_zerof_removed"] += len(rem_f)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(bobj.data)
        bm.free()
        assert not bobj.data.validate(verbose=False), f"{bobj.name} failed mesh.validate()"
        bobj.data.update()
        print(f"  [BRS_AUDIT] {bobj.name:20s} polys={len(bobj.data.polygons)} removed={len(rem_f)}", flush=True)

    # Fix B3 (v2.0.10): Bug 1 (3F West parapet protruding stub cut & cap flush at MAIN_INFRA West parapet)
    # and Bug 2 (3F Z=44.200 & 2F Z=39.200 Main_* / MAIN_BUILDING ceramic floor Z-flatten & seam overlap trim).
    counts["bug1_parapet_stub_cut"] = 0
    counts["bug2_floor_seam_trimmed"] = 0
    p_cut_3f = Vector((24.078, -544.459, 44.700))
    n_in_3f = Vector((0.9486833, 0.3162278, 0.0)).normalized()
    t_par_3f = Vector((-0.3162278, 0.9486833, 0.0)).normalized()

    p_seam_3f = Vector((24.000, -544.618, 44.200))
    p_seam_2f = Vector((21.628, -548.570, 39.200))
    n_seam_north = Vector((-0.316228, 0.948683, 0.0)).normalized()

    def _trim_flat_ceramic_seam(
        ob: bpy.types.Object,
        target_z: float,
        seam_pt: Vector,
        seam_n_out: Vector,
        max_world_x: float | None = None,
    ) -> int:
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        mw = ob.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()
        idx_cer_f = _ensure_mat_slot(ob, "PBR_ARCH_uc_floor_ceramic_40cm")
        cer_faces = []
        for f in bm.faces:
            if f.material_index != idx_cer_f:
                continue
            wn = (rot_mw @ f.normal).normalized()
            if wn.z <= 0.85:
                continue
            w_vs = [mw @ v.co for v in f.verts]
            zs = [p.z for p in w_vs]
            avg_z = sum(zs) / len(zs)
            if (target_z - 0.08) <= avg_z <= (target_z + 0.08) and (max(zs) - min(zs)) <= 0.08:
                cer_faces.append(f)
        if not cer_faces:
            bm.free()
            return 0
        cer_set = set(cer_faces)
        bnd_edges = [e for f in cer_faces for e in f.edges if any(lf not in cer_set for lf in e.link_faces)]
        if bnd_edges:
            bmesh.ops.split_edges(bm, edges=bnd_edges)
        cer_verts = {v for f in cer_faces if f.is_valid for v in f.verts}
        for v in cer_verts:
            wco = mw @ v.co
            v.co = mw_inv @ Vector((wco.x, wco.y, target_z))
        # Isolate only ceramic faces near/north of the seam (within 4m south of seam) for safe bisect
        seam_faces = [
            f for f in cer_faces
            if f.is_valid and max(((mw @ v.co - seam_pt).dot(seam_n_out)) for v in f.verts) > -4.0
        ]
        # Item 4: When max_world_x is set (2F Main_2nd_Floor_obj, max_world_x=37.04), split across X=37.04 first
        # and ONLY trim faces with x <= max_world_x so x > 37.04 stays covered where MAIN_INFRA does not extend.
        if max_world_x is not None and seam_faces:
            cross_faces = [
                f
                for f in seam_faces
                if min((mw @ v.co).x for v in f.verts) < max_world_x - 0.01
                and max((mw @ v.co).x for v in f.verts) > max_world_x + 0.01
                and max(((mw @ v.co - seam_pt).dot(seam_n_out)) for v in f.verts) > 0.002
            ]
            if cross_faces:
                c_set = set(cross_faces)
                c_bnd = [e for f in cross_faces for e in f.edges if any(lf not in c_set for lf in e.link_faces)]
                if c_bnd:
                    bmesh.ops.split_edges(bm, edges=c_bnd)
                c_edges = {e for f in cross_faces if f.is_valid for e in f.edges}
                c_verts = {v for f in cross_faces if f.is_valid for v in f.verts}
                ret_cut = bmesh.ops.bisect_plane(
                    bm,
                    geom=[f for f in cross_faces if f.is_valid] + list(c_edges) + list(c_verts),
                    plane_co=mw_inv @ Vector((max_world_x, seam_pt.y, target_z)),
                    plane_no=(mw_inv.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized(),
                    clear_outer=False,
                    clear_inner=False,
                    use_snap_center=False,
                )
                for g in ret_cut.get("geom", []):
                    if isinstance(g, bmesh.types.BMFace) and g.is_valid and g not in cer_set:
                        cer_faces.append(g)
                        cer_set.add(g)
                        seam_faces.append(g)
        # Only bisect faces that actually cross or lie North of seam_pt (and within max_world_x if set)
        trim_faces = [
            f
            for f in seam_faces
            if f.is_valid
            and max(((mw @ v.co - seam_pt).dot(seam_n_out)) for v in f.verts) > 0.002
            and (
                max_world_x is None
                or (sum((mw @ v.co).x for v in f.verts) / len(f.verts)) <= max_world_x + 0.005
            )
        ]
        if trim_faces:
            trim_set = set(trim_faces)
            trim_bnd = [
                e for f in trim_faces for e in f.edges
                if any(lf not in trim_set for lf in e.link_faces)
            ]
            if trim_bnd:
                bmesh.ops.split_edges(bm, edges=trim_bnd)
            trim_edges = {e for f in trim_faces if f.is_valid for e in f.edges}
            trim_verts = {v for f in trim_faces if f.is_valid for v in f.verts}
            geom_t = [g for g in trim_faces if g.is_valid] + list(trim_edges) + list(trim_verts)
            bmesh.ops.bisect_plane(
                bm,
                geom=geom_t,
                plane_co=mw_inv @ seam_pt,
                plane_no=(mw_inv.to_3x3() @ seam_n_out).normalized(),
                clear_outer=True,
                use_snap_center=False,
            )
            tiny_c = [f for f in bm.faces if f.is_valid and f in cer_set and f.calc_area() < 0.005]
            if tiny_c:
                bmesh.ops.delete(bm, geom=tiny_c, context="FACES")
            surv_verts = [v for f in cer_faces if f.is_valid for v in f.verts]
            surv_verts = list(dict.fromkeys(surv_verts))
            if surv_verts:
                bmesh.ops.remove_doubles(bm, verts=surv_verts, dist=0.001)
            reproj = [f for f in cer_faces if f.is_valid and f.material_index == idx_cer_f]
            if reproj:
                _project_faces_campus_box_uv(
                    bm, reproj, mw, uc_tiles.get("uc_floor_ceramic_40cm", 0.8), world_axis=False
                )
        else:
            _project_faces_campus_box_uv(
                bm, [f for f in cer_faces if f.is_valid], mw, uc_tiles.get("uc_floor_ceramic_40cm", 0.8), world_axis=False
            )
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(ob.data)
        bm.free()
        assert not ob.data.validate(verbose=False), f"{ob.name} failed mesh.validate() after Bug 2 seam trim"
        ob.data.update()
        return len(trim_faces) + len(cer_faces)

    m3_ob = bpy.data.objects.get("Main_3RD_Floor_obj1")
    if m3_ob is not None and m3_ob.type == "MESH":
        bm = bmesh.new()
        bm.from_mesh(m3_ob.data)
        mw = m3_ob.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()
        par_faces = []
        for f in bm.faces:
            m_f = m3_ob.data.materials[f.material_index] if 0 <= f.material_index < len(m3_ob.data.materials) else None
            mn_f = m_f.name if m_f else ""
            pts = [mw @ v.co for v in f.verts]
            zs = [p.z for p in pts]
            xs = [p.x for p in pts]
            ys = [p.y for p in pts]
            if not (min(xs) >= 14.5 and max(xs) <= 25.5 and min(ys) >= -556.0 and max(ys) <= -543.5):
                continue
            if max((p - p_cut_3f).dot(n_in_3f) for p in pts) <= 0.005:
                continue
            is_parapet_body = min(zs) >= 44.15 and 44.25 <= max(zs) <= 45.35
            is_parapet_base = (
                mn_f == "PBR_ARCH_uc_plinth_uc_darkgreen"
                and min(zs) >= 43.15
                and 44.15 <= max(zs) <= 44.25
            )
            if is_parapet_body or is_parapet_base:
                par_faces.append(f)
        if par_faces:
            par_set = set(par_faces)
            bnd = [e for f in par_faces for e in f.edges if any(lf not in par_set for lf in e.link_faces)]
            if bnd:
                bmesh.ops.split_edges(bm, edges=bnd)
            par_edges = {e for f in par_faces if f.is_valid for e in f.edges}
            par_verts = {v for f in par_faces if f.is_valid for v in f.verts}
            geom_p = [f for f in par_faces if f.is_valid] + list(par_edges) + list(par_verts)
            bmesh.ops.bisect_plane(
                bm,
                geom=geom_p,
                plane_co=mw_inv @ p_cut_3f,
                plane_no=(mw_inv.to_3x3() @ n_in_3f).normalized(),
                clear_outer=True,
                use_snap_center=False,
            )
            # Measure cut cross-section along t_par_3f to build clean closed end-cap quads
            cut_pts = []
            for v in bm.verts:
                if not v.is_valid or not v.link_faces:
                    continue
                wco = mw @ v.co
                if (
                    abs((wco - p_cut_3f).dot(n_in_3f)) <= 0.02
                    and 44.18 <= wco.z <= 45.22
                    and 23.4 <= wco.x <= 24.6
                    and -545.2 <= wco.y <= -543.8
                ):
                    cut_pts.append(wco)
            if len(cut_pts) >= 4:
                ts_lo = [((p - p_cut_3f).dot(t_par_3f)) for p in cut_pts if p.z <= 44.97]
                ts_hi = [((p - p_cut_3f).dot(t_par_3f)) for p in cut_pts if p.z >= 44.93]
                t_lo = (min(ts_lo), max(ts_lo)) if len(ts_lo) >= 2 else None
                t_hi = (min(ts_hi), max(ts_hi)) if len(ts_hi) >= 2 else None
                idx_dg_3f = _ensure_mat_slot(m3_ob, "PBR_ARCH_uc_plinth_uc_darkgreen")
                idx_wh_3f = _ensure_mat_slot(m3_ob, "PBR_ARCH_uc_ext_harrison_white")
                base_c = Vector((p_cut_3f.x, p_cut_3f.y, 0.0))
                cap_dg = []
                cap_wh = []
                if t_lo and (t_lo[1] - t_lo[0]) > 0.05:
                    q = [
                        bm.verts.new(mw_inv @ (base_c + t_par_3f * t_lo[0] + Vector((0.0, 0.0, 44.200)))),
                        bm.verts.new(mw_inv @ (base_c + t_par_3f * t_lo[1] + Vector((0.0, 0.0, 44.200)))),
                        bm.verts.new(mw_inv @ (base_c + t_par_3f * t_lo[1] + Vector((0.0, 0.0, 44.950)))),
                        bm.verts.new(mw_inv @ (base_c + t_par_3f * t_lo[0] + Vector((0.0, 0.0, 44.950)))),
                    ]
                    nf = bm.faces.new(q)
                    if (rot_mw @ nf.normal).dot(n_in_3f) < 0:
                        nf.normal_flip()
                    nf.material_index = idx_dg_3f
                    cap_dg.append(nf)
                if t_hi and (t_hi[1] - t_hi[0]) > 0.05:
                    q = [
                        bm.verts.new(mw_inv @ (base_c + t_par_3f * t_hi[0] + Vector((0.0, 0.0, 44.950)))),
                        bm.verts.new(mw_inv @ (base_c + t_par_3f * t_hi[1] + Vector((0.0, 0.0, 44.950)))),
                        bm.verts.new(mw_inv @ (base_c + t_par_3f * t_hi[1] + Vector((0.0, 0.0, 45.200)))),
                        bm.verts.new(mw_inv @ (base_c + t_par_3f * t_hi[0] + Vector((0.0, 0.0, 45.200)))),
                    ]
                    nf = bm.faces.new(q)
                    if (rot_mw @ nf.normal).dot(n_in_3f) < 0:
                        nf.normal_flip()
                    nf.material_index = idx_wh_3f
                    cap_wh.append(nf)
                if cap_dg:
                    _project_faces_campus_box_uv(
                        bm, cap_dg, mw, uc_tiles.get("uc_plinth_uc_darkgreen", 2.4), world_axis=False
                    )
                if cap_wh:
                    _project_faces_campus_box_uv(
                        bm, cap_wh, mw, uc_tiles.get("uc_ext_harrison_white", 2.4), world_axis=False
                    )
            counts["bug1_parapet_stub_cut"] += len(par_faces)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(m3_ob.data)
        bm.free()
        assert not m3_ob.data.validate(verbose=False), "Main_3RD_Floor_obj1 failed mesh.validate() after Bug 1 cut"
        m3_ob.data.update()
        counts["bug2_floor_seam_trimmed"] += _trim_flat_ceramic_seam(m3_ob, 44.200, p_seam_3f, n_seam_north)
        # Fill the 10cm 3F floor trench exposed after cutting the parapet base stub (p2911/p2917) back to p_cut_3f
        bm_f = bmesh.new()
        bm_f.from_mesh(m3_ob.data)
        mw_f = m3_ob.matrix_world
        mw_f_inv = mw_f.inverted()
        rot_f = mw_f.to_3x3()
        idx_cer_3f = _ensure_mat_slot(m3_ob, "PBR_ARCH_uc_floor_ceramic_40cm")
        trench_pts = (
            Vector((23.8830, -544.8046, 44.2000)),
            Vector((25.3552, -544.2941, 44.2000)),
            Vector((25.3552, -544.1663, 44.2000)),
            Vector((23.9998, -544.6176, 44.2000)),
        )
        trench_vs = [bm_f.verts.new(mw_f_inv @ p) for p in trench_pts]
        nf_trench = bm_f.faces.new(trench_vs)
        if (rot_f @ nf_trench.normal).z < 0:
            nf_trench.normal_flip()
        nf_trench.material_index = idx_cer_3f
        _project_faces_campus_box_uv(
            bm_f, [nf_trench], mw_f, uc_tiles.get("uc_floor_ceramic_40cm", 0.8), world_axis=False
        )
        weld_vs = [
            v for v in bm_f.verts
            if v.is_valid and (23.7 <= (mw_f @ v.co).x <= 25.5 and -545.0 <= (mw_f @ v.co).y <= -544.0 and abs((mw_f @ v.co).z - 44.200) <= 0.02)
        ]
        if weld_vs:
            bmesh.ops.remove_doubles(bm_f, verts=weld_vs, dist=0.001)
        _prune_loose_verts(bm_f)
        bm_f.normal_update()
        bm_f.to_mesh(m3_ob.data)
        bm_f.free()
        assert not m3_ob.data.validate(verbose=False), "Main_3RD_Floor_obj1 failed mesh.validate() after Bug 1 trench fill"
        m3_ob.data.update()
        counts["bug1_parapet_stub_cut"] += 1

    mb_b3 = bpy.data.objects.get("MAIN_BUILDING")
    if mb_b3 is not None and mb_b3.type == "MESH":
        bm = bmesh.new()
        bm.from_mesh(mb_b3.data)
        mw = mb_b3.matrix_world
        rot_mw = mw.to_3x3()
        idx_cer_mb3 = _ensure_mat_slot(mb_b3, "PBR_ARCH_uc_floor_ceramic_40cm")
        del_mb = []
        for f in bm.faces:
            pts = [mw @ v.co for v in f.verts]
            xs = [p.x for p in pts]
            ys = [p.y for p in pts]
            zs = [p.z for p in pts]
            if (
                min(zs) >= 44.18
                and max(zs) <= 45.35
                and min(xs) >= 24.80
                and max(xs) <= 25.20
                and min(ys) >= -544.40
                and max(ys) <= -543.90
            ):
                del_mb.append(f)
                continue
            if (
                f.material_index == idx_cer_mb3
                and (rot_mw @ f.normal).normalized().z > 0.85
                and 44.15 <= (sum(zs) / len(zs)) <= 44.25
                and min(xs) >= 17.5
                and max(xs) <= 26.0
                and min(ys) >= -547.5
                and max(ys) <= -543.5
            ):
                del_mb.append(f)
        if del_mb:
            bmesh.ops.delete(bm, geom=del_mb, context="FACES")
            counts["bug1_parapet_stub_cut"] += len(del_mb)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(mb_b3.data)
        bm.free()
        assert not mb_b3.data.validate(verbose=False), "MAIN_BUILDING failed mesh.validate() after Bug 1/2 cleanup"
        mb_b3.data.update()

    m2_ob = bpy.data.objects.get("Main_2nd_Floor_obj")
    if m2_ob is not None and m2_ob.type == "MESH":
        counts["bug2_floor_seam_trimmed"] += _trim_flat_ceramic_seam(
            m2_ob, 39.200, p_seam_2f, n_seam_north, max_world_x=37.04
        )

    print(f"[ALL8 SEAM FIXES] {counts}", flush=True)
    return counts


def _fix_all8_campus_wide_cleanup(scene: bpy.types.Scene, uc_tiles: dict[str, float]) -> dict[str, int]:
    """Fix C–F (v2.0.9): Arch missing stair risers, campus-wide protruding white floor strips & coplanar
    floor Z-snap, campus-wide ceiling unification, sharp_edge removal, and planar coplanar dissolve."""
    from mathutils.geometry import intersect_point_tri_2d, tessellate_polygon

    m_campus_inv = M_CAMPUS_EXACT.inverted()
    all_meshes = sorted([o for o in scene.objects if o.type == "MESH"], key=lambda o: o.name)
    stats = {
        "arch_missing_risers_rebuilt": 0,
        "white_floor_caps_lowered": 0,
        "white_floor_slivers_merged": 0,
        "ceramic_floor_z_snapped": 0,
        "extra_ceil_cove_to_white": 0,
        "extra_ceil_z_snapped": 0,
        "extra_ceil_dup_removed": 0,
        "extra_ceil_uv_projected": 0,
        "degenerate_faces_removed": 0,
        "coplanar_edges_dissolved": 0,
        "self_folded_ngons_fixed": 0,
        "sharp_attrs_removed": 0,
    }

    def _find_folded_poly_indices(me: bpy.types.Mesh) -> list[int]:
        me.calc_loop_triangles()
        p_norms = {p.index: p.normal.copy() for p in me.polygons}
        bad_p: set[int] = set()
        for lt in me.loop_triangles:
            pn = p_norms.get(lt.polygon_index)
            if pn is None or pn.length < 1e-6:
                continue
            if lt.normal.dot(pn) < -0.1:
                bad_p.add(lt.polygon_index)
        return sorted(bad_p)

    def _box_uv(bm_in: bmesh.types.BMesh, faces: list[bmesh.types.BMFace], mw: Matrix, tile_m: float, world_axis: bool) -> None:
        uv_layer = bm_in.loops.layers.uv.verify()
        m_proj = mw if world_axis else (m_campus_inv @ mw)
        rot_proj = m_proj.to_3x3()
        inv_tile = 1.0 / max(float(tile_m), 0.1)
        for f in faces:
            if not f.is_valid:
                continue
            n = (rot_proj @ f.normal).normalized() if f.normal.length > 1e-8 else Vector((0.0, 0.0, 1.0))
            ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
            for lp in f.loops:
                p = m_proj @ lp.vert.co
                if ax >= ay and ax >= az:
                    u, v = p.y * inv_tile, p.z * inv_tile
                elif ay >= ax and ay >= az:
                    u, v = p.x * inv_tile, p.z * inv_tile
                else:
                    u, v = p.x * inv_tile, p.y * inv_tile
                lp[uv_layer].uv = (u, v)

    def _unfold_folded_ngons(ob: bpy.types.Object) -> int:
        bad_folded = _find_folded_poly_indices(ob.data)
        if not bad_folded:
            return 0
        bm2 = bmesh.new()
        bm2.from_mesh(ob.data)
        bm2.faces.ensure_lookup_table()
        bmesh.ops.connect_verts_concave(bm2, faces=[bm2.faces[i] for i in bad_folded if i < len(bm2.faces)])
        _prune_loose_verts(bm2)
        bm2.normal_update()
        bm2.to_mesh(ob.data)
        bm2.free()
        ob.data.update()
        bad_folded2 = _find_folded_poly_indices(ob.data)
        if bad_folded2:
            bm3 = bmesh.new()
            bm3.from_mesh(ob.data)
            bm3.faces.ensure_lookup_table()
            bmesh.ops.triangulate(
                bm3,
                faces=[bm3.faces[i] for i in bad_folded2 if i < len(bm3.faces)],
                quad_method="BEAUTY",
                ngon_method="BEAUTY",
            )
            _prune_loose_verts(bm3)
            bm3.normal_update()
            bm3.to_mesh(ob.data)
            bm3.free()
            ob.data.validate(verbose=False)  # Clean any duplicate face created on pinched N-gons
            ob.data.update()
        assert len(ob.data.uv_layers) > 0, f"{ob.name} lost UV layers after self-folded N-gon fix"
        rem_folded = _find_folded_poly_indices(ob.data)
        assert not rem_folded, f"{ob.name} still has {len(rem_folded)} self-folded N-gons after repair"
        return len(bad_folded)

    # Pass C (Arch missing stair risers) runs as H3 after Pass F/G/H1/H2 so treads stay final

    # Pass D1: Snap hairline ceramic floor Z offsets to canonical floor Zs + clean dynamic Z buckets
    canon_floor_zs = (
        30.20, 31.20, 32.20, 33.70, 34.20, 35.20, 36.20, 37.20, 37.45, 38.20, 38.70, 39.20,
        41.20, 42.20, 43.20, 43.70, 44.20, 46.20, 48.70, 49.20, 51.20, 53.70, 54.20, 56.20,
        58.70, 59.20, 61.20, 64.20, 69.20, 74.20, 79.20, 84.20, 89.20,
    )
    for ob in all_meshes:
        idx_cer = _ensure_mat_slot(ob, "PBR_ARCH_uc_floor_ceramic_40cm")
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        mw = ob.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()

        snap_split_edges: set[bmesh.types.BMEdge] = set()
        snap_targets_f: list[tuple[bmesh.types.BMFace, float]] = []
        for f in bm.faces:
            if f.material_index != idx_cer:
                continue
            wn = (rot_mw @ f.normal).normalized()
            if wn.z < 0.90:
                continue
            w_vs = [mw @ v.co for v in f.verts]
            zc = sum(p.z for p in w_vs) / len(w_vs)
            best_cz = min(canon_floor_zs, key=lambda cz: abs(cz - zc))
            d = abs(zc - best_cz)
            if 0.0005 < d <= 0.050 and (max(p.z for p in w_vs) - min(p.z for p in w_vs)) <= 0.050:
                snap_targets_f.append((f, best_cz))
                for e in f.edges:
                    for lf in e.link_faces:
                        if lf == f:
                            continue
                        lwn = (rot_mw @ lf.normal).normalized()
                        if abs(lwn.z) < 0.5:
                            lzs = [(mw @ lv.co).z for lv in lf.verts]
                            if max(lzs) - min(lzs) > 0.45:
                                snap_split_edges.add(e)
        if snap_split_edges:
            bmesh.ops.split_edges(bm, edges=list(snap_split_edges))
        for f, best_cz in snap_targets_f:
            if not f.is_valid:
                continue
            for v in f.verts:
                wco = mw @ v.co
                if abs(wco.z - best_cz) <= 0.055:
                    v.co = mw_inv @ Vector((wco.x, wco.y, best_cz))
            stats["ceramic_floor_z_snapped"] += 1
        bm.normal_update()
        bm.to_mesh(ob.data)
        bm.free()
        assert not ob.data.validate(verbose=False), f"{ob.name} failed mesh.validate() after Pass D1"
        ob.data.update()

    # Pass E: Campus-wide ceiling unification on ALL remaining non-(Arch/Gym/PE/MAIN_INFRA) objects
    extra_canon_ceil_z = tuple(sorted(set(canon_floor_zs) | {35.20, 40.95, 45.70, 48.20, 50.20, 50.45, 50.70, 53.20, 55.20, 58.20, 60.20, 63.20, 68.20}))
    for ob in all_meshes:
        if ob.name.startswith(("Arch_", "Gymnasium_", "PE_")) or ob.name == "MAIN_INFRA_WHOLE_Building":
            continue
        idx_wh = _ensure_mat_slot(ob, "PBR_ARCH_uc_ext_harrison_white")
        idx_cove_set = {i for i, m in enumerate(ob.data.materials) if m and m.name == "PBR_ARCH_uc_ceiling_6f_cove_drywall"}
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        mw = ob.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()

        white_ceils: list[tuple[bmesh.types.BMFace, float]] = []
        for f in bm.faces:
            wn = (rot_mw @ f.normal).normalized()
            if wn.z >= -0.65:
                continue
            if f.material_index in idx_cove_set:
                f.material_index = idx_wh
                stats["extra_ceil_cove_to_white"] += 1
            if f.material_index == idx_wh and wn.z < -0.85:
                wz_avg = sum((mw @ v.co).z for v in f.verts) / len(f.verts)
                white_ceils.append((f, wz_avg))

        snap_split_e: set[bmesh.types.BMEdge] = set()
        snap_fs: list[tuple[bmesh.types.BMFace, float]] = []
        for f, wz_avg in white_ceils:
            best_z = min(extra_canon_ceil_z, key=lambda cz: abs(wz_avg - cz))
            d = abs(wz_avg - best_z)
            if not (0.0005 < d <= 0.025):
                continue
            snap_fs.append((f, best_z))
            for e in f.edges:
                for lf in e.link_faces:
                    if lf != f and abs((rot_mw @ lf.normal).normalized().z) < 0.5:
                        lzs = [(mw @ lv.co).z for lv in lf.verts]
                        if max(lzs) - min(lzs) > 0.45:
                            snap_split_e.add(e)
        if snap_split_e:
            bmesh.ops.split_edges(bm, edges=list(snap_split_e))
        for f, best_z in snap_fs:
            if not f.is_valid:
                continue
            for v in f.verts:
                wco = mw @ v.co
                if abs(wco.z - best_z) <= 0.028:
                    v.co = mw_inv @ Vector((wco.x, wco.y, best_z))
            stats["extra_ceil_z_snapped"] += 1
        bm.normal_update()

        ceil_recs = []
        for f in bm.faces:
            if not f.is_valid or f.material_index != idx_wh:
                continue
            if (rot_mw @ f.normal).normalized().z >= -0.85:
                continue
            ls = [m_campus_inv @ (mw @ v.co) for v in f.verts]
            pts2d = [Vector((p.x, p.y)) for p in ls]
            wz_avg = sum((mw @ v.co).z for v in f.verts) / len(f.verts)
            cen2d = sum(pts2d, Vector((0.0, 0.0))) / len(pts2d)
            area = f.calc_area()
            tris = [(pts2d[t[0]], pts2d[t[1]], pts2d[t[2]]) for t in tessellate_polygon([pts2d])]
            ceil_recs.append((area, wz_avg, cen2d, pts2d, tris, f))
        ceil_recs.sort(key=lambda r: r[0], reverse=True)
        kept_recs = []
        dup_del = []
        for area, wz, cen2d, pts2d, tris, f in ceil_recs:
            is_dup = False
            for ka, kwz, kcen2d, kpts2d, ktris, _ in kept_recs:
                if abs(wz - kwz) <= 0.006:
                    if (cen2d - kcen2d).length <= 0.15 and abs(area - ka) <= 0.05 * max(area, ka):
                        is_dup = True
                        break
                    if ktris and any(intersect_point_tri_2d(cen2d, t0, t1, t2) for t0, t1, t2 in ktris):
                        inside_cnt = sum(1 for p in pts2d if any(intersect_point_tri_2d(p, t0, t1, t2) for t0, t1, t2 in ktris))
                        if inside_cnt >= max(3, int(math.ceil(0.85 * len(pts2d)))) and ka >= area * 0.99:
                            is_dup = True
                            break
            if is_dup:
                dup_del.append(f)
            else:
                kept_recs.append((area, wz, cen2d, pts2d, tris, f))
        if dup_del:
            bmesh.ops.delete(bm, geom=dup_del, context="FACES")
            stats["extra_ceil_dup_removed"] += len(dup_del)

        proj_c = [f for f in bm.faces if f.is_valid and f.material_index == idx_wh and (rot_mw @ f.normal).normalized().z < -0.85]
        if proj_c:
            if ob.name in ("Main_3RD_Floor_obj1", "MAIN_BUILDING"):
                bal_c = []
                rest_c = []
                for f in proj_c:
                    cen = sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)
                    if (
                        15.0 <= cen.x <= 55.0
                        and -556.0 <= cen.y <= -526.0
                        and (
                            abs(cen.z - 43.200) <= 0.06
                            or abs(cen.z - 47.950) <= 0.06
                            or abs(cen.z - 48.200) <= 0.06
                        )
                    ):
                        bal_c.append(f)
                    else:
                        rest_c.append(f)
                if bal_c:
                    _box_uv(bm, bal_c, mw, 2.4, world_axis=False)
                if rest_c:
                    _box_uv(bm, rest_c, mw, 2.4, world_axis=True)
            else:
                _box_uv(bm, proj_c, mw, 2.4, world_axis=True)
            stats["extra_ceil_uv_projected"] += len(proj_c)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(ob.data)
        bm.free()
        assert not ob.data.validate(verbose=False), f"{ob.name} failed mesh.validate() after Pass E"
        ob.data.update()

    # Pre-Pass-F Item 7: Clear custom normals / sharp attrs & un-smooth flat faces so Pass F dissolves coplanar triangulation lines
    shading_pre = _clean_flat_shading_and_custom_normals(all_meshes)
    stats["pre_passf_flat_unsmoothed"] = shading_pre["flat_polys_unsmoothed"]
    stats["pre_passf_custom_normals_cleared"] = shading_pre["custom_normals_cleared"]

    # Fix #2: Leave Main_8th_Floor_obj stepped pyramid roof untouched from v1.9.0.
    stats["main8_sw_eave_aligned"] = 0

    # Item 2: Repair MAIN_BUILDING South granite planter (close 2cm vertical slits, level cap, delete inverted white face, fix bed mat)
    stats["south_granite_planter_fixed"] = 0
    mb_pl = bpy.data.objects.get("MAIN_BUILDING")
    if mb_pl is not None and mb_pl.type == "MESH":
        bm = bmesh.new()
        bm.from_mesh(mb_pl.data)
        mw = mb_pl.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()
        idx_wh_pl = _ensure_mat_slot(mb_pl, "PBR_ARCH_uc_ext_harrison_white")
        idx_gr_pl = next((i for i, m in enumerate(mb_pl.data.materials) if m and m.name == "PBR_ARCH_uc_stone_granite_grey"), None)
        idx_cv_pl = next((i for i, m in enumerate(mb_pl.data.materials) if m and m.name == "PBR_ARCH_uc_ceiling_6f_cove_drywall"), None)
        del_pl: list[bmesh.types.BMFace] = []
        planter_verts: list[bmesh.types.BMVert] = []
        granite_faces: list[bmesh.types.BMFace] = []
        for f in bm.faces:
            w_vs = [mw @ v.co for v in f.verts]
            cen = sum(w_vs, Vector()) / len(w_vs)
            if not (35.15 <= cen.x <= 44.30 and -609.50 <= cen.y <= -607.94 and 54.00 <= cen.z <= 55.05):
                continue
            wn = (rot_mw @ f.normal).normalized()
            xs = [p.x for p in w_vs]
            if f.material_index == idx_wh_pl and wn.z < -0.90 and 54.82 <= cen.z <= 54.94:
                del_pl.append(f)
                stats["south_granite_planter_fixed"] += 1
                continue
            if abs(wn.x) > 0.85 and (
                (38.17 <= min(xs) and max(xs) <= 38.26) or (41.20 <= min(xs) and max(xs) <= 41.29)
            ):
                del_pl.append(f)
                stats["south_granite_planter_fixed"] += 1
                continue
            if idx_cv_pl is not None and f.material_index == idx_cv_pl and wn.z > 0.85:
                f.material_index = idx_wh_pl
                stats["south_granite_planter_fixed"] += 1
            if idx_gr_pl is not None and f.material_index == idx_gr_pl and wn.z > 0.85 and 54.99 <= cen.z <= 55.015:
                for v in f.verts:
                    wv = mw @ v.co
                    v.co = mw_inv @ Vector((wv.x, wv.y, 55.020))
                stats["south_granite_planter_fixed"] += 1
            if idx_gr_pl is not None and f.material_index == idx_gr_pl:
                granite_faces.append(f)
            planter_verts.extend(f.verts)
        if del_pl:
            bmesh.ops.delete(bm, geom=del_pl, context="FACES")
        for v in list(dict.fromkeys(v for v in planter_verts if v.is_valid)):
            wv = mw @ v.co
            if 38.17 <= wv.x <= 38.26:
                v.co = mw_inv @ Vector((38.212, wv.y, wv.z))
            elif 41.20 <= wv.x <= 41.29:
                v.co = mw_inv @ Vector((41.248, wv.y, wv.z))
        valid_pv = [v for v in dict.fromkeys(planter_verts) if v.is_valid]
        if valid_pv:
            bmesh.ops.remove_doubles(bm, verts=valid_pv, dist=0.005)
        gr_edges = list({
            e
            for f in granite_faces
            if f.is_valid
            for e in f.edges
            if len(e.link_faces) == 2
            and e.link_faces[0].material_index == idx_gr_pl
            and e.link_faces[1].material_index == idx_gr_pl
            and e.calc_face_angle(10.0) <= math.radians(1.0)
        })
        if gr_edges:
            bmesh.ops.dissolve_edges(bm, edges=gr_edges, use_verts=True)
        gr_valid = [f for f in bm.faces if f.is_valid and idx_gr_pl is not None and f.material_index == idx_gr_pl and (35.15 <= (sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)).x <= 44.30) and (-609.50 <= (sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)).y <= -607.94) and (54.00 <= (sum((mw @ v.co for v in f.verts), Vector()) / len(f.verts)).z <= 55.05)]
        if gr_valid:
            _box_uv(bm, gr_valid, mw, uc_tiles.get("uc_stone_granite_grey", 0.9), world_axis=False)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(mb_pl.data)
        bm.free()
        assert not mb_pl.data.validate(verbose=False), "MAIN_BUILDING failed mesh.validate() after Item 2"
        mb_pl.data.update()

    # Item 8: Bridge ALL exposed ceramic ceilings between Arch_* and Gymnasium_* across 1F..4F
    stats["arch_gym_ceil_bridges_added"] = 0

    def _bridge_arch_gym_ceilings() -> None:
        bpy.context.view_layer.update()
        dg_i8 = bpy.context.evaluated_depsgraph_get()
        arch_by_fl: dict[int, bpy.types.Object] = {}
        for o in all_meshes:
            if o.name.startswith("Arch_"):
                m_fl = re.search(r"([1-9])", o.name[5:])
                if m_fl:
                    arch_by_fl[int(m_fl.group(1))] = o
        canon_ag_z = (34.20, 35.20, 40.95, 45.70, 50.20, 50.70)
        cells_by_target: dict[bpy.types.Object, list[tuple[float, float, float]]] = {}
        step_ag = 0.25
        half_ag = step_ag * 0.5
        off_rings = []
        for rad in (0.75, 1.5, 2.5, 3.5, 5.0):
            off_rings.extend([(rad, 0.0), (-rad, 0.0), (0.0, rad), (0.0, -rad), (rad, rad), (-rad, rad), (rad, -rad), (-rad, -rad)])
        for fl_num, z_fl in ((1, 30.2), (2, 35.2), (3, 40.2), (4, 45.2)):
            z_ray = z_fl + 2.5
            for ix in range(81):
                cx = 104.0 + ix * step_ag
                for iy in range(193):
                    cy = -556.0 + iy * step_ag
                    ok, loc, _, idx, hit_ob, _ = scene.ray_cast(dg_i8, (cx, cy, z_ray), (0.0, 0.0, 1.0), distance=6.0)
                    if not ok or hit_ob is None or loc.z <= z_fl + 3.8:
                        continue
                    mats_h = hit_ob.data.materials
                    mn_h = mats_h[hit_ob.data.polygons[idx].material_index].name if (0 <= idx < len(hit_ob.data.polygons) and mats_h and hit_ob.data.polygons[idx].material_index < len(mats_h) and mats_h[hit_ob.data.polygons[idx].material_index]) else ""
                    if "ceramic" not in mn_h.lower():
                        continue
                    flank_z = None
                    for dx, dy in off_rings:
                        ok2, loc2, n2, idx2, ob2, _ = scene.ray_cast(dg_i8, (cx + dx, cy + dy, z_ray), (0.0, 0.0, 1.0), distance=6.0)
                        if not ok2 or ob2 is None or n2.z >= -0.85 or not (z_fl + 3.5 <= loc2.z <= z_fl + 6.2):
                            continue
                        mats2 = ob2.data.materials
                        mn2 = mats2[ob2.data.polygons[idx2].material_index].name if (0 <= idx2 < len(ob2.data.polygons) and mats2 and ob2.data.polygons[idx2].material_index < len(mats2) and mats2[ob2.data.polygons[idx2].material_index]) else ""
                        if "ceramic" in mn2.lower():
                            continue
                        flank_z = float(loc2.z)
                        break
                    if flank_z is not None:
                        best_cz = min(canon_ag_z, key=lambda cz: abs(cz - flank_z))
                        if abs(best_cz - flank_z) <= 0.04:
                            flank_z = best_cz
                        z_br = flank_z if flank_z <= loc.z - 0.015 else (float(loc.z) - 0.02)
                    else:
                        z_br = float(loc.z) - 0.02
                    tgt_ob = arch_by_fl.get(fl_num + 1) or arch_by_fl.get(fl_num)
                    assert tgt_ob is not None, f"Could not resolve Arch target object for floor {fl_num}"
                    cells_by_target.setdefault(tgt_ob, []).append((cx, cy, z_br))

        for tgt_ob, cells in cells_by_target.items():
            bm = bmesh.new()
            bm.from_mesh(tgt_ob.data)
            mw = tgt_ob.matrix_world
            mw_inv = mw.inverted()
            rot_mw = mw.to_3x3()
            idx_wh_ag = _ensure_mat_slot(tgt_ob, "PBR_ARCH_uc_ext_harrison_white")
            new_fs: list[bmesh.types.BMFace] = []
            new_vs: list[bmesh.types.BMVert] = []
            for cx, cy, z_br in cells:
                pts = (
                    Vector((cx - half_ag, cy - half_ag, z_br)),
                    Vector((cx - half_ag, cy + half_ag, z_br)),
                    Vector((cx + half_ag, cy + half_ag, z_br)),
                    Vector((cx + half_ag, cy - half_ag, z_br)),
                )
                f_vs = [bm.verts.new(mw_inv @ p) for p in pts]
                nf = bm.faces.new(f_vs)
                bm.normal_update()
                if (rot_mw @ nf.normal).z > 0.0:
                    nf.normal_flip()
                nf.material_index = idx_wh_ag
                new_fs.append(nf)
                new_vs.extend(f_vs)
            if new_vs:
                bmesh.ops.remove_doubles(bm, verts=new_vs, dist=0.002)
            valid_nf = [f for f in new_fs if f.is_valid]
            if valid_nf:
                _box_uv(bm, valid_nf, mw, 2.4, world_axis=False)
                stats["arch_gym_ceil_bridges_added"] += len(valid_nf)
            _prune_loose_verts(bm)
            bm.normal_update()
            bm.to_mesh(tgt_ob.data)
            bm.free()
            assert not tgt_ob.data.validate(verbose=False), f"{tgt_ob.name} failed mesh.validate() after Item 8 bridge"
            tgt_ob.data.update()
            stats["self_folded_ngons_fixed"] += _unfold_folded_ngons(tgt_ob)
            assert not _find_folded_poly_indices(tgt_ob.data), f"{tgt_ob.name} has folded N-gons after Item 8 bridge"

    _bridge_arch_gym_ceilings()

    # Blanket micro-island sweep omitted in ALL8 to preserve steel trusses, emergency stairs, railings, trim, & Item 8 bridges.
    stats["micro_islands_removed"] = 0
    stats["brs_hollow_ends_capped"] = 0

    # Pass F: Campus-wide degenerate cleanup, UV-preserving coplanar dissolve, & sharp_edge removal across ALL 68 objects
    pres_uv_mats = {"PBR_GYM_wood_court_maple", "PBR_GYM_court_track_red"}
    reproj_tile_map = {
        "PBR_ARCH_uc_floor_ceramic_40cm": uc_tiles.get("uc_floor_ceramic_40cm", 0.8),
        "PBR_ARCH_uc_ext_harrison_white": uc_tiles.get("uc_ext_harrison_white", 2.4),
        "PBR_ARCH_uc_plinth_uc_darkgreen": uc_tiles.get("uc_plinth_uc_darkgreen", 1.4),
        "PBR_ARCH_uc_ext_harrison_charcoal": uc_tiles.get("uc_ext_harrison_charcoal", 2.2),
        "PBR_ARCH_uc_stone_granite_grey": uc_tiles.get("uc_stone_granite_grey", 0.9),
        "PBR_ARCH_uc_terrace_olive_green": uc_tiles.get("uc_stone_granite_grey", 0.9),
    }

    for ob in all_meshes:
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        mw = ob.matrix_world
        rot_mw = mw.to_3x3()
        uv_layer = bm.loops.layers.uv.verify()
        mats = [m.name if m else "" for m in ob.data.materials]

        # 1. Remove zero-area degenerate faces (< 1e-4 m^2)
        degen = [f for f in bm.faces if f.calc_area() < 1e-4]
        if degen:
            bmesh.ops.delete(bm, geom=degen, context="FACES")
            stats["degenerate_faces_removed"] += len(degen)
        loose_e = [e for e in bm.edges if len(e.link_faces) == 0]
        if loose_e:
            bmesh.ops.delete(bm, geom=loose_e, context="EDGES")
        _prune_loose_verts(bm)

        # 2. Record each face's intentional UV zone (0=world 0 deg, 1=campus 18.435 deg, 2=preserve exact UVs)
        zone_lay = bm.faces.layers.int.new("uv_zone")
        for f in bm.faces:
            mn = mats[f.material_index] if 0 <= f.material_index < len(mats) else ""
            if mn in pres_uv_mats:
                f[zone_lay] = 2
                continue
            rot = 0.0
            loops = list(f.loops)
            if len(loops) >= 3:
                for k in range(len(loops)):
                    l0, l1 = loops[k], loops[(k + 1) % len(loops)]
                    dv = (mw @ l1.vert.co) - (mw @ l0.vert.co)
                    du = l1[uv_layer].uv - l0[uv_layer].uv
                    if dv.xy.length > 1e-3 and du.length > 1e-4:
                        rot = (math.degrees(math.atan2(dv.y, dv.x)) - math.degrees(math.atan2(du.y, du.x))) % 90.0
                        break
            f[zone_lay] = 1 if 12.0 <= rot <= 25.0 else 0

        # Protect UV boundaries, smooth surfaces, and court markings via temporary e.seam = True
        saved_seams = []
        flat_verts_set: set[bmesh.types.BMVert] = set()
        flat_edges_list: list[bmesh.types.BMEdge] = []
        for f in bm.faces:
            if not f.smooth and f[zone_lay] != 2:
                flat_verts_set.update(f.verts)
        for v in list(flat_verts_set):
            if any(lf.smooth or lf[zone_lay] == 2 for lf in v.link_faces):
                flat_verts_set.discard(v)
        for e in bm.edges:
            if len(e.link_faces) != 2:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0.smooth or f1.smooth or f0[zone_lay] == 2 or f1[zone_lay] == 2:
                continue
            if f0[zone_lay] != f1[zone_lay]:
                if not e.seam:
                    saved_seams.append(e)
                    e.seam = True
                continue
            if e.calc_face_angle(10.0) <= math.radians(0.8):
                flat_edges_list.append(e)

        before_e = len(bm.edges)
        if flat_edges_list and flat_verts_set:
            bmesh.ops.dissolve_limit(
                bm,
                angle_limit=math.radians(0.8),
                use_dissolve_boundaries=False,
                verts=list(flat_verts_set),
                edges=flat_edges_list,
                delimit={"MATERIAL", "SEAM"},
            )
        after_e = len(bm.edges)
        if after_e < before_e:
            stats["coplanar_edges_dissolved"] += before_e - after_e
        for e in saved_seams:
            if e.is_valid:
                e.seam = False
        _prune_loose_verts(bm)
        bm.normal_update()

        # Re-project clean metric box UVs per dissolved face using preserved uv_zone!
        for zcode, w_axis in ((0, True), (1, False)):
            by_mat: dict[str, list[bmesh.types.BMFace]] = {}
            for f in bm.faces:
                if f[zone_lay] != zcode:
                    continue
                mn = mats[f.material_index] if 0 <= f.material_index < len(mats) else ""
                if mn in reproj_tile_map:
                    by_mat.setdefault(mn, []).append(f)
            for mn, flist in by_mat.items():
                _box_uv(bm, flist, mw, reproj_tile_map[mn], world_axis=w_axis)

        bm.faces.layers.int.remove(zone_lay)
        # Final degenerate & residual cove cleanup after dissolve_limit
        degen2 = [f for f in bm.faces if f.calc_area() < 1e-4]
        if degen2:
            bmesh.ops.delete(bm, geom=degen2, context="FACES")
            stats["degenerate_faces_removed"] += len(degen2)
        idx_wh_final = next((i for i, m in enumerate(ob.data.materials) if m and m.name == "PBR_ARCH_uc_ext_harrison_white"), None)
        idx_cove_final = {i for i, m in enumerate(ob.data.materials) if m and m.name == "PBR_ARCH_uc_ceiling_6f_cove_drywall"}
        if idx_wh_final is not None and idx_cove_final:
            for f in bm.faces:
                if f.is_valid and f.material_index in idx_cove_final and (rot_mw @ f.normal).normalized().z < -0.65:
                    f.material_index = idx_wh_final
                    stats["extra_ceil_cove_to_white"] += 1
        _prune_loose_verts(bm)
        bm.to_mesh(ob.data)
        bm.free()
        ob.data.update()

        stats["self_folded_ngons_fixed"] += _unfold_folded_ngons(ob)

        sharp_attr = ob.data.attributes.get("sharp_edge")
        if sharp_attr is not None:
            ob.data.attributes.remove(sharp_attr)
            stats["sharp_attrs_removed"] += 1
        assert not ob.data.validate(verbose=False), f"{ob.name} failed mesh.validate() after Pass F"
        ob.data.update()

    # Pass G (Post-dissolve, up to 6-pass convergence with inline H1 N-gon unfolder): Eliminate ALL remaining protruding +Z white wall-caps & Z-fighting slabs overlapping ceramic floors
    for _pass_g in range(6):
        caps_before = stats["white_floor_caps_lowered"]
        slivers_before = stats["white_floor_slivers_merged"]
        folded_before = stats["self_folded_ngons_fixed"]
        cer_boxes_by_z: dict[float, list[tuple[float, float, float, float]]] = {}
        for ob in all_meshes:
            mw = ob.matrix_world
            rot_mw = mw.to_3x3()
            mats = [m.name if m else "" for m in ob.data.materials]
            pts_w = [mw @ v.co for v in ob.data.vertices]
            for p in ob.data.polygons:
                mn = mats[p.material_index] if 0 <= p.material_index < len(mats) else ""
                if "ceramic" not in mn.lower() or p.area < 1.5:
                    continue
                if (rot_mw @ p.normal).normalized().z < 0.90:
                    continue
                p_ws = [pts_w[vi] for vi in p.vertices]
                zc = sum(q.z for q in p_ws) / len(p_ws)
                best_cz = min(canon_floor_zs, key=lambda cz: abs(cz - zc))
                if abs(best_cz - zc) <= 0.035:
                    cer_boxes_by_z.setdefault(best_cz, []).append(
                        (min(q.x for q in p_ws), max(q.x for q in p_ws), min(q.y for q in p_ws), max(q.y for q in p_ws))
                    )

        for ob in all_meshes:
            is_campus_rot = ob.name.startswith(("Arch_", "Gymnasium_", "PE_", "MAIN_INFRA"))
            idx_cer = _ensure_mat_slot(ob, "PBR_ARCH_uc_floor_ceramic_40cm")
            bm = bmesh.new()
            bm.from_mesh(ob.data)
            mw = ob.matrix_world
            mw_inv = mw.inverted()
            rot_mw = mw.to_3x3()
            mats = [m.name if m else "" for m in ob.data.materials]

            cap_lower_faces: list[tuple[bmesh.types.BMFace, float]] = []
            cap_split_edges: set[bmesh.types.BMEdge] = set()
            sliver_to_cer: list[bmesh.types.BMFace] = []
            for f in bm.faces:
                if not f.is_valid:
                    continue
                mn = mats[f.material_index] if 0 <= f.material_index < len(mats) else ""
                if mn != "PBR_ARCH_uc_ext_harrison_white":
                    continue
                wn = (rot_mw @ f.normal).normalized()
                area = f.calc_area()
                if wn.z < 0.92 or area < 0.05 or area > 12.0:
                    continue
                pts = [mw @ v.co for v in f.verts]
                zc = sum(p.z for p in pts) / len(pts)
                if (max(p.z for p in pts) - min(p.z for p in pts)) > 0.03:
                    continue
                best_cz = min(canon_floor_zs, key=lambda cz: abs(cz - zc))
                if zc < best_cz - 0.015 or abs(zc - best_cz) > 0.025:
                    continue
                max_e = max([(pts[(i + 1) % len(pts)] - pts[i]).xy.length for i in range(len(pts))] or [1.0])
                approx_w = area / max(max_e, 1e-4)
                if approx_w > 0.55 and area > 1.5:
                    continue
                fx0, fx1 = min(p.x for p in pts) - 0.35, max(p.x for p in pts) + 0.35
                fy0, fy1 = min(p.y for p in pts) - 0.35, max(p.y for p in pts) + 0.35
                boxes = cer_boxes_by_z.get(best_cz, ())
                near_cer = any(fx1 >= bx0 and bx1 >= fx0 and fy1 >= by0 and by1 >= fy0 for bx0, bx1, by0, by1 in boxes)
                if not near_cer:
                    continue
                has_down_wall = False
                for v in f.verts:
                    for lf in v.link_faces:
                        if lf == f:
                            continue
                        lwn = (rot_mw @ lf.normal).normalized()
                        if abs(lwn.z) < 0.35:
                            lzs = [(mw @ lv.co).z for lv in lf.verts]
                            if min(lzs) < best_cz - 0.10:
                                has_down_wall = True
                                break
                    if has_down_wall:
                        break
                if has_down_wall:
                    cap_lower_faces.append((f, best_cz - 0.030))
                    for e in f.edges:
                        for lf in e.link_faces:
                            if lf == f:
                                continue
                            lwn = (rot_mw @ lf.normal).normalized()
                            max_lz = max((mw @ lv.co).z for lv in lf.verts)
                            if lwn.z > 0.85 or max_lz > best_cz + 0.08:
                                cap_split_edges.add(e)
                else:
                    sliver_to_cer.append(f)

            if cap_split_edges:
                bmesh.ops.split_edges(bm, edges=list(cap_split_edges))
            moved_verts: set[bmesh.types.BMVert] = set()
            for f, target_z in cap_lower_faces:
                if not f.is_valid:
                    continue
                for v in f.verts:
                    if v in moved_verts:
                        continue
                    wco = mw @ v.co
                    if abs(wco.z - (target_z + 0.030)) <= 0.035:
                        v.co = mw_inv @ Vector((wco.x, wco.y, target_z))
                        moved_verts.add(v)
                stats["white_floor_caps_lowered"] += 1
            if sliver_to_cer:
                for f in sliver_to_cer:
                    if f.is_valid:
                        f.material_index = idx_cer
                _box_uv(bm, [f for f in sliver_to_cer if f.is_valid], mw, uc_tiles.get("uc_floor_ceramic_40cm", 0.8), world_axis=not is_campus_rot)
                stats["white_floor_slivers_merged"] += len(sliver_to_cer)

            _prune_loose_verts(bm)
            bm.verts.index_update()
            seen_fv: set[frozenset[int]] = set()
            dup_fv = []
            for f in bm.faces:
                k = frozenset(v.index for v in f.verts)
                if k in seen_fv:
                    dup_fv.append(f)
                else:
                    seen_fv.add(k)
            if dup_fv:
                bmesh.ops.delete(bm, geom=dup_fv, context="FACES")
            _prune_loose_verts(bm)
            bm.normal_update()
            bm.to_mesh(ob.data)
            bm.free()
            assert not ob.data.validate(verbose=False), f"{ob.name} failed mesh.validate() after Pass G"
            ob.data.update()

        for ob in all_meshes:
            stats["self_folded_ngons_fixed"] += _unfold_folded_ngons(ob)

        if (
            stats["white_floor_caps_lowered"] == caps_before
            and stats["white_floor_slivers_merged"] == slivers_before
            and stats["self_folded_ngons_fixed"] == folded_before
        ):
            break

    # Pass H (Final post-Pass-G convergence):
    # H2: Delete post-unfold zero-area degenerates & convert any newly-unfolded -Z cove ceiling polygons to white
    white_tile = uc_tiles.get("uc_ext_harrison_white", 2.4)
    for ob in all_meshes:
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        mw = ob.matrix_world
        rot_mw = mw.to_3x3()
        modified = False

        degen_h = [f for f in bm.faces if f.calc_area() < 1e-4]
        if degen_h:
            bmesh.ops.delete(bm, geom=degen_h, context="FACES")
            stats["degenerate_faces_removed"] += len(degen_h)
            modified = True

        idx_cove_h = {i for i, m in enumerate(ob.data.materials) if m and m.name == "PBR_ARCH_uc_ceiling_6f_cove_drywall"}
        if idx_cove_h:
            idx_wh_h = _ensure_mat_slot(ob, "PBR_ARCH_uc_ext_harrison_white")
            cove_conv: list[bmesh.types.BMFace] = []
            for f in bm.faces:
                if f.is_valid and f.material_index in idx_cove_h and (rot_mw @ f.normal).normalized().z < -0.65:
                    f.material_index = idx_wh_h
                    cove_conv.append(f)
            if cove_conv:
                _box_uv(
                    bm,
                    cove_conv,
                    mw,
                    white_tile,
                    world_axis=not ob.name.startswith(("Arch_", "Gymnasium_", "PE_", "MAIN_INFRA")),
                )
                stats["extra_ceil_cove_to_white"] += len(cove_conv)
                modified = True

        if ob.name in ("MAIN_INFRA_WHOLE_Building", "Main_2nd_Floor_obj", "Main_3RD_Floor_obj1", "MAIN_BUILDING"):
            idx_dg_h = {i for i, m in enumerate(ob.data.materials) if m and m.name == "PBR_ARCH_uc_plinth_uc_darkgreen"}
            if idx_dg_h:
                idx_wh_h2 = _ensure_mat_slot(ob, "PBR_ARCH_uc_ext_harrison_white")
                bal_dg_conv: list[bmesh.types.BMFace] = []
                for f in bm.faces:
                    if not f.is_valid or f.material_index not in idx_dg_h:
                        continue
                    wvs_h = [mw @ v.co for v in f.verts]
                    zs_h = [p.z for p in wvs_h]
                    cc = sum(wvs_h, Vector()) / len(wvs_h)
                    if not (15.0 <= cc.x <= 55.0 and -556.0 <= cc.y <= -526.0):
                        continue
                    wn_h = (rot_mw @ f.normal).normalized()
                    if (wn_h.z < -0.85 and (43.0 <= cc.z <= 43.3 or 47.8 <= cc.z <= 48.3)) or (
                        wn_h.z < 0.85 and 47.90 <= min(zs_h) and max(zs_h) <= 48.25
                    ):
                        f.material_index = idx_wh_h2
                        bal_dg_conv.append(f)
                if bal_dg_conv:
                    _box_uv(bm, bal_dg_conv, mw, white_tile, world_axis=False)
                    stats["extra_ceil_cove_to_white"] += len(bal_dg_conv)
                    modified = True

        if modified:
            _prune_loose_verts(bm)
            bm.verts.index_update()
            seen_fv: set[frozenset[int]] = set()
            dup_fv = []
            for f in bm.faces:
                k = frozenset(v.index for v in f.verts)
                if k in seen_fv:
                    dup_fv.append(f)
                else:
                    seen_fv.add(k)
            if dup_fv:
                bmesh.ops.delete(bm, geom=dup_fv, context="FACES")
            _prune_loose_verts(bm)
            bm.normal_update()
            bm.to_mesh(ob.data)
        bm.free()
        if modified:
            ob.data.update()
        assert not ob.data.validate(verbose=False), f"{ob.name} failed mesh.validate() after Pass H2"
        assert not _find_folded_poly_indices(ob.data), f"{ob.name} still has folded N-gons after Pass H2"

    # H3: Rebuild Architecture Building Missing Stair Risers after final tread topology is frozen
    granite_tile = uc_tiles.get("uc_stone_granite_grey", 0.9)
    for ob in all_meshes:
        if not ob.name.startswith("Arch_"):
            continue
        idx_gran = _ensure_mat_slot(ob, "PBR_ARCH_uc_stone_granite_grey")
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        mw = ob.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()
        mats = [m.name if m else "" for m in ob.data.materials]
        treads = []
        risers = []
        for f in bm.faces:
            mn = mats[f.material_index] if 0 <= f.material_index < len(mats) else ""
            wn = (rot_mw @ f.normal).normalized()
            pts = [mw @ v.co for v in f.verts]
            zs = [p.z for p in pts]
            dz = max(zs) - min(zs)
            wc = sum(pts, Vector()) / len(pts)
            area = f.calc_area()
            if wn.z > 0.95 and "ceramic" in mn.lower() and 0.20 <= area <= 4.50:
                treads.append((f, wc, sum(zs) / len(zs), pts))
            elif abs(wn.z) < 0.25 and 0.15 <= dz <= 0.40 and area >= 0.15:
                risers.append((f, wc, min(zs), max(zs), wn))

        new_risers: list[bmesh.types.BMFace] = []
        created_keys: set[tuple] = set()
        for f_hi, wc_hi, z_hi, pts_hi in treads:
            below = [
                (f_lo, wc_lo, z_lo)
                for f_lo, wc_lo, z_lo, _ in treads
                if 0.18 <= z_hi - z_lo <= 0.34 and (wc_lo.xy - wc_hi.xy).length <= 1.20
            ]
            if not below:
                continue
            below.sort(key=lambda r: (r[1].xy - wc_hi.xy).length)
            _, wc_lo, z_lo = below[0]
            best_edge = None
            best_score = 1e9
            best_emid = None
            for e in f_hi.edges:
                p0 = mw @ e.verts[0].co
                p1 = mw @ e.verts[1].co
                elen = (p1 - p0).xy.length
                if elen < 0.55:
                    continue
                emid = (p0.xy + p1.xy) * 0.5
                d = (emid - wc_lo.xy).length
                if d < best_score:
                    best_score = d
                    best_edge = (p0, p1)
                    best_emid = emid
            if best_edge is None or best_emid is None:
                continue
            has_r = any(
                abs(r_max - z_hi) <= 0.06 and abs(r_min - z_lo) <= 0.10 and (r_wc.xy - best_emid).length <= 0.45
                for _, r_wc, r_min, r_max, _ in risers
            )
            if has_r:
                continue
            p0, p1 = best_edge
            sig = (round(min(p0.x, p1.x), 2), round(min(p0.y, p1.y), 2), round(z_lo, 2), round(z_hi, 2))
            if sig in created_keys:
                continue
            created_keys.add(sig)
            v0_top = bm.verts.new(mw_inv @ Vector((p0.x, p0.y, z_hi)))
            v1_top = bm.verts.new(mw_inv @ Vector((p1.x, p1.y, z_hi)))
            v1_bot = bm.verts.new(mw_inv @ Vector((p1.x, p1.y, z_lo)))
            v0_bot = bm.verts.new(mw_inv @ Vector((p0.x, p0.y, z_lo)))
            nf = bm.faces.new((v0_top, v1_top, v1_bot, v0_bot))
            nf.material_index = idx_gran
            bm.normal_update()
            nf_wn = (rot_mw @ nf.normal).normalized()
            dir_to_lo = (Vector((wc_lo.x, wc_lo.y, z_lo)) - Vector(((p0.x + p1.x) * 0.5, (p0.y + p1.y) * 0.5, z_lo))).normalized()
            if nf_wn.dot(dir_to_lo) < 0.0:
                nf.normal_flip()
            new_risers.append(nf)
        if new_risers:
            _box_uv(bm, new_risers, mw, granite_tile, world_axis=False)
            stats["arch_missing_risers_rebuilt"] += len(new_risers)
        _prune_loose_verts(bm)
        bm.normal_update()
        bm.to_mesh(ob.data)
        bm.free()
        assert not ob.data.validate(verbose=False), f"{ob.name} failed mesh.validate() after Pass H3"
        assert not _find_folded_poly_indices(ob.data), f"{ob.name} has folded N-gons after Pass H3"
        ob.data.update()

    # Second Item 8 pass after Pass F/G/H3 to cap any residual boundary cells uncovered during dissolve/N-gon repair
    _bridge_arch_gym_ceilings()

    # Fix #3: Close the 2F balcony ceiling seam hairline crack (v = +2.90m) and bright notch at Z = 43.200
    stats["balcony_2f_seam_bridges_added"] = 0
    mi_ceil_ob = bpy.data.objects.get("MAIN_INFRA_WHOLE_Building")
    if mi_ceil_ob is not None and mi_ceil_ob.type == "MESH":
        bpy.context.view_layer.update()
        dg_bc = bpy.context.evaluated_depsgraph_get()
        p_seam_bc = Vector((21.628, -548.570, 0.0))
        t_dir_bc = Vector((0.9486833, 0.3162278, 0.0)).normalized()
        n_dir_bc = Vector((-0.3162278, 0.9486833, 0.0)).normalized()
        dt_bc = 0.05
        dv_bc = 0.04
        gap_cells: list[tuple[float, float]] = []
        n_t_steps = int(round(27.0 / dt_bc)) + 1
        n_v_steps = int(round(1.4 / dv_bc)) + 1
        for it in range(n_t_steps):
            t_val = -1.0 + it * dt_bc
            for iv in range(n_v_steps):
                v_val = 2.2 + iv * dv_bc
                c_xy = p_seam_bc + t_dir_bc * t_val + n_dir_bc * v_val
                ok_c, loc_c, n_c, _, _, _ = scene.ray_cast(dg_bc, (c_xy.x, c_xy.y, 42.5), (0.0, 0.0, 1.0), distance=2.5)
                if ok_c and n_c.z < -0.85 and 43.10 <= loc_c.z <= 43.30:
                    continue
                # Verify both flanking rays (v - 0.85 and v + 0.85) hit a Z~43.20 ceiling -> strictly inside covered balcony
                flank_ok = True
                for v_fl in (v_val - 0.85, v_val + 0.85):
                    f_xy = p_seam_bc + t_dir_bc * t_val + n_dir_bc * v_fl
                    ok_f, loc_f, n_f, _, _, _ = scene.ray_cast(dg_bc, (f_xy.x, f_xy.y, 42.5), (0.0, 0.0, 1.0), distance=2.5)
                    if not (ok_f and n_f.z < -0.85 and 43.05 <= loc_f.z <= 43.35):
                        flank_ok = False
                        break
                if flank_ok:
                    gap_cells.append((t_val, v_val))
        if gap_cells:
            bm = bmesh.new()
            bm.from_mesh(mi_ceil_ob.data)
            mw = mi_ceil_ob.matrix_world
            mw_inv = mw.inverted()
            rot_mw = mw.to_3x3()
            idx_wh_bc = _ensure_mat_slot(mi_ceil_ob, "PBR_ARCH_uc_ext_harrison_white")
            new_bc_fs: list[bmesh.types.BMFace] = []
            new_bc_vs: list[bmesh.types.BMVert] = []
            ht = dt_bc * 0.5 + 0.015
            hv = dv_bc * 0.5 + 0.015
            for t_val, v_val in gap_cells:
                q_world = (
                    p_seam_bc + t_dir_bc * (t_val - ht) + n_dir_bc * (v_val - hv) + Vector((0.0, 0.0, 43.200)),
                    p_seam_bc + t_dir_bc * (t_val + ht) + n_dir_bc * (v_val - hv) + Vector((0.0, 0.0, 43.200)),
                    p_seam_bc + t_dir_bc * (t_val + ht) + n_dir_bc * (v_val + hv) + Vector((0.0, 0.0, 43.200)),
                    p_seam_bc + t_dir_bc * (t_val - ht) + n_dir_bc * (v_val + hv) + Vector((0.0, 0.0, 43.200)),
                )
                bvs = [bm.verts.new(mw_inv @ p) for p in q_world]
                nf = bm.faces.new(bvs)
                bm.normal_update()
                if (rot_mw @ nf.normal).z > 0.0:
                    nf.normal_flip()
                nf.material_index = idx_wh_bc
                new_bc_fs.append(nf)
                new_bc_vs.extend(bvs)
            if new_bc_vs:
                bmesh.ops.remove_doubles(bm, verts=new_bc_vs, dist=0.002)
            valid_bc = [f for f in new_bc_fs if f.is_valid]
            if valid_bc:
                _box_uv(bm, valid_bc, mw, 2.4, world_axis=False)
                stats["balcony_2f_seam_bridges_added"] = len(valid_bc)
            _prune_loose_verts(bm)
            bm.normal_update()
            bm.to_mesh(mi_ceil_ob.data)
            bm.free()
            assert not mi_ceil_ob.data.validate(verbose=False), "MAIN_INFRA_WHOLE_Building failed mesh.validate() after balcony seam bridge"
            mi_ceil_ob.data.update()
            stats["self_folded_ngons_fixed"] += _unfold_folded_ngons(mi_ceil_ob)
            assert not _find_folded_poly_indices(mi_ceil_ob.data), "MAIN_INFRA_WHOLE_Building has folded N-gons after balcony seam bridge"

    # Item 13 (post-Pass-F/G/H3): Cap ALL hollow open vertical wall ends inside all 12 BRS_*_floor_obj meshes independently
    # Uses Z-interval tracking (multi-tier walls) + XY+Z overlap guard vs existing caps + welds cap verts onto boundary edges.
    for b_obj in [o for o in all_meshes if o.name.startswith("BRS_")]:
        bm = bmesh.new()
        bm.from_mesh(b_obj.data)
        mw = b_obj.matrix_world
        mw_inv = mw.inverted()
        rot_mw = mw.to_3x3()
        mats_b = [m.name if m else "" for m in b_obj.data.materials]
        existing_caps: list[tuple[Vector, float, float, Vector]] = []
        v_edges: list[tuple[bmesh.types.BMEdge, bmesh.types.BMFace, Vector, float, float, Vector]] = []
        for f in bm.faces:
            wn = (rot_mw @ f.normal).normalized()
            area = f.calc_area()
            if abs(wn.z) >= 0.15 or area <= 0.01:
                continue
            w_pts = [mw @ v.co for v in f.verts]
            cen_xy = (sum(w_pts, Vector()) / len(w_pts)).xy
            w_zs = [p.z for p in w_pts]
            existing_caps.append((cen_xy, min(w_zs), max(w_zs), wn))
            for e in f.edges:
                if len(e.link_faces) != 1:
                    continue
                p0 = mw @ e.verts[0].co
                p1 = mw @ e.verts[1].co
                dz = abs(p1.z - p0.z)
                dxy = (p1.xy - p0.xy).length
                if dz >= 0.15 and dxy <= 0.02:
                    xy = (p0.xy + p1.xy) * 0.5
                    v_edges.append((e, f, wn, min(p0.z, p1.z), max(p0.z, p1.z), xy))

        candidates: list[tuple[float, float, int, int, float, float]] = []
        for i in range(len(v_edges)):
            e1, f1, wn1, z1_lo, z1_hi, xy1 = v_edges[i]
            t1 = Vector((-wn1.y, wn1.x)).normalized()
            for j in range(i + 1, len(v_edges)):
                e2, f2, wn2, z2_lo, z2_hi, xy2 = v_edges[j]
                if wn1.dot(wn2) >= -0.94:
                    continue
                diff = xy2 - xy1
                dist = diff.length
                if not (0.06 <= dist <= 0.45):
                    continue
                if abs(diff.dot(t1)) > 0.06:
                    continue
                d_dir = diff / dist
                if d_dir.dot(wn1.xy) >= -0.5 or (-d_dir).dot(wn2.xy) >= -0.5:
                    continue
                z_ov_lo = max(z1_lo, z2_lo)
                z_ov_hi = min(z1_hi, z2_hi)
                if (z_ov_hi - z_ov_lo) < 0.18:
                    continue
                candidates.append((dist, abs(z1_hi - z2_hi) + abs(z1_lo - z2_lo), i, j, z_ov_lo, z_ov_hi))
        candidates.sort(key=lambda r: (r[0], r[1]))
        used_z: dict[int, list[tuple[float, float]]] = {}
        new_caps_by_mat: dict[str, list[bmesh.types.BMFace]] = {}
        weld_pool: set[bmesh.types.BMVert] = set()
        for dist, _, i, j, z_ov_lo, z_ov_hi in candidates:
            if any(min(z_ov_hi, b) - max(z_ov_lo, a) > 0.05 for a, b in used_z.get(i, ())):
                continue
            if any(min(z_ov_hi, b) - max(z_ov_lo, a) > 0.05 for a, b in used_z.get(j, ())):
                continue
            e1, f1, wn1, _, _, xy1 = v_edges[i]
            e2, f2, wn2, _, _, xy2 = v_edges[j]
            mid_xy = Vector((0.5 * (xy1.x + xy2.x), 0.5 * (xy1.y + xy2.y)))
            if any(
                (c_xy - mid_xy).length < 0.08
                and abs(cn.dot(wn1)) < 0.3
                and (min(c_zhi, z_ov_hi) - max(c_zlo, z_ov_lo)) >= 0.45 * (z_ov_hi - z_ov_lo)
                for c_xy, c_zlo, c_zhi, cn in existing_caps
            ):
                continue
            used_z.setdefault(i, []).append((z_ov_lo, z_ov_hi))
            used_z.setdefault(j, []).append((z_ov_lo, z_ov_hi))
            c1_xy = (sum((mw @ v.co for v in f1.verts), Vector()) / len(f1.verts)).xy
            c2_xy = (sum((mw @ v.co for v in f2.verts), Vector()) / len(f2.verts)).xy
            cap_out = mid_xy - 0.5 * (c1_xy + c2_xy)
            cap_out_dir = cap_out.normalized() if cap_out.length > 1e-4 else Vector((-wn1.y, wn1.x)).normalized()
            q_vs = [
                bm.verts.new(mw_inv @ Vector((xy1.x, xy1.y, z_ov_lo))),
                bm.verts.new(mw_inv @ Vector((xy2.x, xy2.y, z_ov_lo))),
                bm.verts.new(mw_inv @ Vector((xy2.x, xy2.y, z_ov_hi))),
                bm.verts.new(mw_inv @ Vector((xy1.x, xy1.y, z_ov_hi))),
            ]
            nf = bm.faces.new(q_vs)
            nf.material_index = f1.material_index
            bm.normal_update()
            if (rot_mw @ nf.normal).xy.dot(cap_out_dir) < 0.0:
                nf.normal_flip()
            mn_c = mats_b[f1.material_index] if 0 <= f1.material_index < len(mats_b) else ""
            new_caps_by_mat.setdefault(mn_c, []).append(nf)
            weld_pool.update(q_vs)
            weld_pool.add(e1.verts[0])
            weld_pool.add(e1.verts[1])
            weld_pool.add(e2.verts[0])
            weld_pool.add(e2.verts[1])
            existing_caps.append((mid_xy, z_ov_lo, z_ov_hi, (rot_mw @ nf.normal).normalized()))
            stats["brs_hollow_ends_capped"] += 1
        if weld_pool:
            valid_weld = [v for v in weld_pool if v.is_valid]
            if valid_weld:
                bmesh.ops.remove_doubles(bm, verts=valid_weld, dist=0.002)
            for mn_c, flist in new_caps_by_mat.items():
                valid_c = [f for f in flist if f.is_valid]
                if valid_c:
                    _box_uv(bm, valid_c, mw, uc_tiles.get(mn_c.replace("PBR_ARCH_", "").replace("PBR_GYM_", ""), 2.4), world_axis=True)
            _prune_loose_verts(bm)
            bm.normal_update()
            bm.to_mesh(b_obj.data)
            assert not b_obj.data.validate(verbose=False), f"{b_obj.name} failed mesh.validate() after Item 13"
            b_obj.data.update()
            stats["self_folded_ngons_fixed"] += _unfold_folded_ngons(b_obj)
            assert not _find_folded_poly_indices(b_obj.data), f"{b_obj.name} has folded N-gons after Item 13"
        bm.free()

    print(f"[ALL8 CAMPUS CLEANUP] {stats}", flush=True)
    return stats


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

    # Align unified 1F-7F MAIN_INFRA_WHOLE_Building using exact CKPT17 campus matrix
    w_pts = np.array([v.co for v in new_obj.data.vertices])
    l_mask = (w_pts[:, 2] >= 11.0) & (w_pts[:, 0] >= 41.75) & (w_pts[:, 1] >= -39.01) & (w_pts[:, 1] <= -16.24)
    new_obj.data.transform(M_CAMPUS_EXACT)
    new_obj.matrix_world = Matrix.Identity(4)
    new_obj.data.update()
    # Sync world-space UVs onto the Campus metric grid so floors/ceilings align 0.000mm with Archi & Gym
    apply_local_metric_box_uvs(new_obj, load_uc_tile_sizes())

    # Quantify alignment vs landmarks before removing old superstructure
    aligned_pts = np.array([v.co for v in new_obj.data.vertices])
    a_louver = aligned_pts[l_mask]
    a_s_cen = np.array([0.5 * (a_louver[:, 0].min() + a_louver[:, 0].max()), 0.5 * (a_louver[:, 1].min() + a_louver[:, 1].max())])
    shield_err = float(np.linalg.norm(a_s_cen - s_center_xy))
    world_z_min = float(aligned_pts[:, 2].min())
    world_z_max = float(aligned_pts[:, 2].max())
    roof_err = abs(world_z_max - r_z_max)
    assert abs(world_z_min - 30.20) <= 0.05, f"Expected world Z min ~30.20m, got {world_z_min:.3f}m"
    assert roof_err <= 0.15, f"Roof Z err too high: {roof_err:.3f}m"
    tx, ty, tz = float(CAMPUS_T_EXACT.x), float(CAMPUS_T_EXACT.y), float(CAMPUS_T_EXACT.z)
    ang = CAMPUS_ROT_RAD
    print(f"ALIGNMENT_VERIFIED: rot_deg={math.degrees(ang):.4f} t=({tx:.4f},{ty:.4f},{tz:.4f}) shield_err={shield_err:.4f}m roof_z_err={roof_err:.4f}m world_z=[{world_z_min:.3f},{world_z_max:.3f}]", flush=True)

    # Remove old MAIN_INFRA (including broken old 1st_floor) while keeping West_Connector, SKP_Bridge_Only, Courtyard, & 7 other buildings!
    removed_old = []
    for old_name in SUPERSTRUCTURE_TO_REPLACE:
        ob = bpy.data.objects.get(old_name)
        if ob is not None:
            removed_old.append(old_name)
            bpy.data.objects.remove(ob, do_unlink=True)

    all_meshes = [o for o in scene.objects if o.type == "MESH"]
    # Deduplicate any shared PBR_* materials (.001/.002 -> canonical base in-place, preserving polygon material_index)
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
    uc_tiles_all8 = load_uc_tile_sizes()
    seam_fixes = _fix_all8_adjacent_seams(uc_tiles_all8)
    campus_cleanup = _fix_all8_campus_wide_cleanup(scene, uc_tiles_all8)
    seam_fixes.update(campus_cleanup)

    # Item A (v1.4.12): Seal 2F Plaza Corner T/L-shaped 1m recessed cutout on Main_2nd_Floor_obj
    # flush at Z=39.200 with exact grout-synced PBR_ARCH_uc_floor_ceramic_40cm UVs from EDS_1st_Floor.
    seam_fixes["corner_cutout_quads_added"] = 0
    m2_obj = bpy.data.objects.get("Main_2nd_Floor_obj")
    eds_obj = bpy.data.objects.get("EDS_1st_Floor")
    if m2_obj is not None and m2_obj.type == "MESH":
        affine_uv = None
        if eds_obj is not None and eds_obj.type == "MESH" and eds_obj.data.uv_layers.active is not None:
            mw_e = eds_obj.matrix_world
            rot_e = mw_e.to_3x3()
            me_e = eds_obj.data
            mats_e = [m.name if m else "" for m in me_e.materials]
            uv_e = me_e.uv_layers.active.data
            for pe in me_e.polygons:
                me_name = mats_e[pe.material_index] if 0 <= pe.material_index < len(mats_e) else ""
                if "ceramic" not in me_name.lower() or pe.area <= 50.0:
                    continue
                if abs((rot_e @ pe.normal).normalized().z - 1.0) >= 0.05:
                    continue
                pts_e = [(mw_e @ me_e.vertices[pe.vertices[i]].co, uv_e[li].uv) for i, li in enumerate(pe.loop_indices)]
                wz_e = sum(pt[0].z for pt in pts_e) / len(pts_e)
                if abs(wz_e - 39.20) >= 0.05:
                    continue
                if not any(15.0 <= pt[0].x <= 22.0 and -552.0 <= pt[0].y <= -542.0 for pt in pts_e):
                    continue
                # Find 3 well-separated vertices to fit exact 2D affine (wx, wy) -> (u, v)
                best_det = 0.0
                best_tri = None
                p0_w, uv0 = pts_e[0]
                for ia in range(1, len(pts_e)):
                    for ib in range(ia + 1, len(pts_e)):
                        p1_w, uv1 = pts_e[ia]
                        p2_w, uv2 = pts_e[ib]
                        det = (p1_w.x - p0_w.x) * (p2_w.y - p0_w.y) - (p2_w.x - p0_w.x) * (p1_w.y - p0_w.y)
                        if abs(det) > abs(best_det):
                            best_det = det
                            best_tri = (p0_w, uv0, p1_w, uv1, p2_w, uv2)
                if best_tri is not None and abs(best_det) > 1.0:
                    p0_w, uv0, p1_w, uv1, p2_w, uv2 = best_tri
                    dx1, dy1 = p1_w.x - p0_w.x, p1_w.y - p0_w.y
                    dx2, dy2 = p2_w.x - p0_w.x, p2_w.y - p0_w.y
                    du1, du2 = uv1[0] - uv0[0], uv2[0] - uv0[0]
                    dv1, dv2 = uv1[1] - uv0[1], uv2[1] - uv0[1]
                    au = (du1 * dy2 - du2 * dy1) / best_det
                    bu = (dx1 * du2 - dx2 * du1) / best_det
                    av = (dv1 * dy2 - dv2 * dy1) / best_det
                    bv = (dx1 * dv2 - dx2 * dv1) / best_det
                    affine_uv = (p0_w.x, p0_w.y, uv0[0], uv0[1], au, bu, av, bv)
                    break

        idx_cer_m2 = _ensure_mat_slot(m2_obj, "PBR_ARCH_uc_floor_ceramic_40cm")
        bm_m2 = bmesh.new()
        bm_m2.from_mesh(m2_obj.data)
        uv_layer_m2 = bm_m2.loops.layers.uv.verify()
        mw_m2 = m2_obj.matrix_world
        mw_m2_inv = mw_m2.inverted()
        rot_m2 = mw_m2.to_3x3()
        cutout_quads_xy = (
            ((16.105, -546.303), (17.105, -546.303), (17.105, -544.804), (16.105, -544.805)),
            ((15.105, -550.744), (16.605, -550.244), (16.605, -546.303), (15.105, -546.303)),
            ((16.605, -547.304), (19.105, -546.458), (19.105, -546.303), (16.605, -546.303)),
        )
        added_m2: list[bmesh.types.BMFace] = []
        for quad_xy in cutout_quads_xy:
            q_vs = [bm_m2.verts.new(mw_m2_inv @ Vector((px, py, 39.200))) for px, py in quad_xy]
            nf_c = bm_m2.faces.new(q_vs)
            nf_c.material_index = idx_cer_m2
            bm_m2.normal_update()
            if (rot_m2 @ nf_c.normal).z < 0.0:
                nf_c.normal_flip()
            added_m2.append(nf_c)
        if affine_uv is not None:
            x0_u, y0_u, u0_u, v0_u, au, bu, av, bv = affine_uv
            for nf_c in added_m2:
                for lp in nf_c.loops:
                    wco = mw_m2 @ lp.vert.co
                    lp[uv_layer_m2].uv = (
                        u0_u + (wco.x - x0_u) * au + (wco.y - y0_u) * bu,
                        v0_u + (wco.x - x0_u) * av + (wco.y - y0_u) * bv,
                    )
        else:
            m_inv_fb = M_CAMPUS_EXACT.inverted()
            inv_t_fb = 1.0 / max(float(uc_tiles_all8.get("uc_floor_ceramic_40cm", 0.8)), 0.1)
            for nf_c in added_m2:
                for lp in nf_c.loops:
                    c_fb = m_inv_fb @ (mw_m2 @ lp.vert.co)
                    lp[uv_layer_m2].uv = (c_fb.x * inv_t_fb, c_fb.y * inv_t_fb)
        seam_fixes["corner_cutout_quads_added"] = len(added_m2)
        _prune_loose_verts(bm_m2)
        bm_m2.normal_update()
        bm_m2.to_mesh(m2_obj.data)
        bm_m2.free()
        assert not m2_obj.data.validate(verbose=False), "Main_2nd_Floor_obj failed mesh.validate() after Item A"
        assert len(m2_obj.data.polygons) >= 3 and all(p.area > 0.3 for p in m2_obj.data.polygons[-3:]), "Main_2nd_Floor_obj Item A quads invalid"
        m2_obj.data.update()

    # EDS Auditorium Original PBR Restoration (v2.0.14):
    # Restore maroon auditorium tiers/risers, terracotta side aisle steps, mahogany stage & acoustic wall panels,
    # and charcoal seating chairs across Eds_9th_Floor_obj, Eds_10th_Floor_obj, and Eds_2nd_Floor_obj from EDS.blend.
    def _restore_eds_auditorium_original_pbr() -> dict[str, int]:
        from mathutils.bvhtree import BVHTree
        from mathutils.geometry import tessellate_polygon

        eds_orig_path = pathlib.Path(r"D:\PROJECTS\06-Environment-Authoring\BLENDER\BUILDINGS\EDS.blend")
        assert eds_orig_path.is_file(), f"Missing original EDS reference blend: {eds_orig_path}"

        def _make_tinted_pbr(dst_name: str, src_name: str, rgba: tuple[float, float, float, float]) -> bpy.types.Material:
            ex = bpy.data.materials.get(dst_name)
            if ex is not None:
                return ex
            src_m = bpy.data.materials[src_name]
            mat_new = src_m.copy()
            mat_new.name = dst_name
            if mat_new.use_nodes and mat_new.node_tree:
                nt = mat_new.node_tree
                bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bsdf is not None:
                    bc_in = bsdf.inputs["Base Color"]
                    mix_node = nt.nodes.new("ShaderNodeMix")
                    mix_node.data_type = "RGBA"
                    mix_node.blend_type = "MULTIPLY"
                    mix_node.inputs["Factor"].default_value = 1.0
                    mix_node.inputs[7].default_value = rgba
                    if bc_in.links:
                        src_sock = bc_in.links[0].from_socket
                        nt.links.remove(bc_in.links[0])
                        nt.links.new(src_sock, mix_node.inputs[6])
                    else:
                        mix_node.inputs[6].default_value = bc_in.default_value
                    nt.links.new(mix_node.outputs[2], bc_in)
                for nd in nt.nodes:
                    if nd.type in ("NORMAL_MAP", "BUMP") and "Strength" in nd.inputs:
                        nd.inputs["Strength"].default_value = 0.35
            return mat_new

        maroon_mat = _make_tinted_pbr("PBR_EDS_auditorium_maroon_tile", "PBR_ARCH_uc_floor_ceramic_40cm", (0.24, 0.052, 0.045, 1.0))
        terra_mat = _make_tinted_pbr("PBR_EDS_auditorium_terracotta", "PBR_ARCH_uc_stone_granite_grey", (0.38, 0.135, 0.032, 1.0))

        obj_names_before = {o.name for o in bpy.data.objects}
        mesh_names_before = {m.name for m in bpy.data.meshes}
        mat_names_before = {m.name for m in bpy.data.materials}

        mahog_mat = bpy.data.materials.get("PBR_EDS_mahogany_wood")
        if mahog_mat is None:
            with bpy.data.libraries.load(str(eds_orig_path), link=False) as (df, dt):
                m_cand = [m for m in df.materials if m == "material_1053_Eds_9th_Floor_obj-05-TwoSided"]
                if not m_cand:
                    m_cand = [m for m in df.materials if "Eds_9th_Floor_obj-05" in m]
                dt.materials = m_cand[:1]
            for m in list(bpy.data.materials):
                if m.name not in mat_names_before:
                    m.name = "PBR_EDS_mahogany_wood"
                    mahog_mat = m
                    break
            assert mahog_mat is not None, "Failed to load mahogany material from EDS.blend"
            if mahog_mat.use_nodes and mahog_mat.node_tree:
                for nd in mahog_mat.node_tree.nodes:
                    if nd.type == "TEX_IMAGE" and nd.image is not None:
                        inm = nd.image.name.lower()
                        if "rough" in inm or "norm" in inm or "orm" in inm:
                            nd.image.colorspace_settings.name = "Non-Color"
                        else:
                            nd.image.colorspace_settings.name = "sRGB"
                    elif nd.type in ("NORMAL_MAP", "BUMP") and "Strength" in nd.inputs:
                        nd.inputs["Strength"].default_value = 0.45
            mat_names_before.add(mahog_mat.name)

        eds_floors = ("Eds_9th_Floor_obj", "Eds_10th_Floor_obj", "Eds_2nd_Floor_obj")
        with bpy.data.libraries.load(str(eds_orig_path), link=False) as (df, dt):
            dt.objects = [o for o in df.objects if o in eds_floors]

        bvh_by_floor: dict[str, tuple[BVHTree, list[str], list[Vector]]] = {}
        temp_objs = [o for o in bpy.data.objects if o.name not in obj_names_before]
        for ref_ob in temp_objs:
            base_nm = next((fn for fn in eds_floors if ref_ob.name == fn or ref_ob.name.startswith(fn + ".")), None)
            if base_nm is None or ref_ob.type != "MESH":
                continue
            mw_r = ref_ob.matrix_world
            rot_r = mw_r.to_3x3()
            me_r = ref_ob.data
            slot_tags: list[str] = []
            for m in me_r.materials:
                imgs_s = ""
                if m is not None and m.use_nodes and m.node_tree:
                    imgs_s = " ".join(
                        nd.image.name.lower()
                        for nd in m.node_tree.nodes
                        if nd.type == "TEX_IMAGE" and nd.image is not None
                    )
                if "0089" in imgs_s or "0088" in imgs_s:
                    slot_tags.append("MAROON")
                elif "0056" in imgs_s or "0054" in imgs_s:
                    slot_tags.append("TERRACOTTA")
                elif "mahogany" in imgs_s:
                    slot_tags.append("MAHOGANY")
                elif "asphalt" in imgs_s:
                    slot_tags.append("CHARCOAL_SEAT")
                else:
                    slot_tags.append("OTHER")
            bvh_verts: list[Vector] = []
            bvh_tris: list[tuple[int, int, int]] = []
            tri_tags: list[str] = []
            tri_norms: list[Vector] = []
            up_verts: list[Vector] = []
            up_tris: list[tuple[int, int, int]] = []
            up_tags: list[str] = []
            for pr in me_r.polygons:
                if len(pr.vertices) < 3:
                    continue
                tag_r = slot_tags[pr.material_index] if 0 <= pr.material_index < len(slot_tags) else "OTHER"
                wn_orig = (rot_r @ pr.normal).normalized()
                wn_all8 = Vector((-wn_orig.x, -wn_orig.y, wn_orig.z)).normalized()
                w_poly = []
                for vi in pr.vertices:
                    wv = mw_r @ me_r.vertices[vi].co
                    w_poly.append(Vector((-wv.x, -wv.y, wv.z)))
                base_i = len(bvh_verts)
                bvh_verts.extend(w_poly)
                local_tris: list[tuple[int, int, int]] = (
                    [(0, 1, 2)] if len(w_poly) == 3 else list(tessellate_polygon([w_poly]))
                )
                for t in local_tris:
                    bvh_tris.append((base_i + t[0], base_i + t[1], base_i + t[2]))
                    tri_tags.append(tag_r)
                    tri_norms.append(wn_all8)
                if tag_r in ("MAROON", "TERRACOTTA", "MAHOGANY") and wn_all8.z > 0.3 and local_tris:
                    ubase = len(up_verts)
                    up_verts.extend(w_poly)
                    for t in local_tris:
                        up_tris.append((ubase + t[0], ubase + t[1], ubase + t[2]))
                        up_tags.append(tag_r)
            if bvh_tris:
                bvh_aud_up = BVHTree.FromPolygons(up_verts, up_tris) if up_tris else None
                bvh_by_floor[base_nm] = (BVHTree.FromPolygons(bvh_verts, bvh_tris), tri_tags, tri_norms, bvh_aud_up, up_tags)

        # Immediately purge temporary EDS.blend objects, meshes, & raw two-sided materials
        for o in list(bpy.data.objects):
            if o.name not in obj_names_before:
                bpy.data.objects.remove(o, do_unlink=True)
        for m in list(bpy.data.meshes):
            if m.name not in mesh_names_before:
                bpy.data.meshes.remove(m, do_unlink=True)
        for mt in list(bpy.data.materials):
            if mt.name not in mat_names_before:
                bpy.data.materials.remove(mt, do_unlink=True)

        eds_stats = {
            "eds_maroon_restored": 0,
            "eds_terracotta_restored": 0,
            "eds_mahogany_restored": 0,
            "eds_charcoal_chairs_restored": 0,
        }
        for fn in eds_floors:
            ob_t = bpy.data.objects.get(fn)
            if ob_t is None or ob_t.type != "MESH" or fn not in bvh_by_floor:
                continue
            bvh, tri_tags, tri_norms, bvh_aud_up, up_tags = bvh_by_floor[fn]
            idx_mar = _ensure_mat_slot(ob_t, maroon_mat.name)
            idx_ter = _ensure_mat_slot(ob_t, terra_mat.name)
            idx_mah = _ensure_mat_slot(ob_t, mahog_mat.name)
            idx_cha = _ensure_mat_slot(ob_t, "PBR_ARCH_uc_ext_harrison_charcoal")

            mw_t = ob_t.matrix_world
            rot_t = mw_t.to_3x3()
            mats_t = [m.name if m else "" for m in ob_t.data.materials]
            bm_t = bmesh.new()
            bm_t.from_mesh(ob_t.data)
            bm_t.faces.ensure_lookup_table()
            uv_faces_mar: list[bmesh.types.BMFace] = []
            uv_faces_ter: list[bmesh.types.BMFace] = []
            uv_faces_mah: list[bmesh.types.BMFace] = []
            for f in bm_t.faces:
                if not f.is_valid or len(f.verts) < 3:
                    continue
                mn = mats_t[f.material_index] if 0 <= f.material_index < len(mats_t) else ""
                if mn not in (
                    "PBR_ARCH_uc_room_wood_plank_warm",
                    "PBR_ARCH_uc_ext_harrison_white",
                    "PBR_ARCH_uc_stone_granite_grey",
                ):
                    continue
                wn_f = (rot_t @ f.normal).normalized()
                w_pts = [mw_t @ v.co for v in f.verts]
                samples: list[tuple[Vector, float]] = []
                if len(w_pts) == 3:
                    samples.append(((w_pts[0] + w_pts[1] + w_pts[2]) / 3.0, max(f.calc_area(), 1e-4)))
                else:
                    from mathutils.geometry import area_tri

                    tris = tessellate_polygon([w_pts])
                    if tris:
                        for t in tris:
                            p0_t, p1_t, p2_t = w_pts[t[0]], w_pts[t[1]], w_pts[t[2]]
                            samples.append(((p0_t + p1_t + p2_t) / 3.0, max(area_tri(p0_t, p1_t, p2_t), 1e-4)))
                    else:
                        samples.append((sum(w_pts, Vector()) / len(w_pts), max(f.calc_area(), 1e-4)))
                votes: dict[str, float] = {}
                for sp, wt in samples:
                    _, _, idx_h, _ = bvh.find_nearest(sp, 0.22)
                    if idx_h is not None and abs(tri_norms[idx_h].dot(wn_f)) >= 0.55:
                        tg = tri_tags[idx_h]
                        votes[tg] = votes.get(tg, 0.0) + wt
                best_tag = max(votes.items(), key=lambda kv: kv[1])[0] if votes else ""
                if (
                    mn == "PBR_ARCH_uc_room_wood_plank_warm"
                    and wn_f.z > 0.3
                    and best_tag not in ("MAROON", "TERRACOTTA", "MAHOGANY")
                    and bvh_aud_up is not None
                ):
                    fb_votes: dict[str, float] = {}
                    for sp, wt in samples:
                        _, _, idx_h, _ = bvh_aud_up.find_nearest(sp, 2.0)
                        if idx_h is not None:
                            tg = up_tags[idx_h]
                            fb_votes[tg] = fb_votes.get(tg, 0.0) + wt
                    if fb_votes:
                        best_tag = max(fb_votes.items(), key=lambda kv: kv[1])[0]
                if not best_tag:
                    continue
                if mn == "PBR_ARCH_uc_room_wood_plank_warm":
                    if best_tag == "MAROON":
                        f.material_index = idx_mar
                        uv_faces_mar.append(f)
                        eds_stats["eds_maroon_restored"] += 1
                    elif best_tag == "TERRACOTTA":
                        f.material_index = idx_ter
                        uv_faces_ter.append(f)
                        eds_stats["eds_terracotta_restored"] += 1
                    elif best_tag == "MAHOGANY":
                        f.material_index = idx_mah
                        uv_faces_mah.append(f)
                        eds_stats["eds_mahogany_restored"] += 1
                elif mn == "PBR_ARCH_uc_ext_harrison_white" and best_tag == "MAHOGANY":
                    f.material_index = idx_mah
                    uv_faces_mah.append(f)
                    eds_stats["eds_mahogany_restored"] += 1
                elif mn == "PBR_ARCH_uc_stone_granite_grey" and best_tag == "CHARCOAL_SEAT":
                    f.material_index = idx_cha
                    eds_stats["eds_charcoal_chairs_restored"] += 1

            uv_l_t = bm_t.loops.layers.uv.verify()
            for flist, tile_m in (
                (uv_faces_mar, 0.8),
                (uv_faces_ter, 0.9),
                (uv_faces_mah, 1.2),
            ):
                if not flist:
                    continue
                inv_t = 1.0 / tile_m
                for f in flist:
                    wn = (rot_t @ f.normal).normalized()
                    ax, ay, az = abs(wn.x), abs(wn.y), abs(wn.z)
                    for lp in f.loops:
                        wc = mw_t @ lp.vert.co
                        if az >= ax and az >= ay:
                            lp[uv_l_t].uv = (wc.x * inv_t, wc.y * inv_t)
                        elif ax >= ay:
                            lp[uv_l_t].uv = (wc.y * inv_t, wc.z * inv_t)
                        else:
                            lp[uv_l_t].uv = (wc.x * inv_t, wc.z * inv_t)
            bm_t.normal_update()
            bm_t.to_mesh(ob_t.data)
            bm_t.free()
            assert not ob_t.data.validate(verbose=False), f"{ob_t.name} failed mesh.validate() after EDS restoration"
            ob_t.data.update()

        print(f"[EDS AUDITORIUM RESTORED] {eds_stats}", flush=True)
        return eds_stats

    seam_fixes.update(_restore_eds_auditorium_original_pbr())

    def _fix_all8_v2015_owner_defects() -> dict[str, int]:
        """Apply owner-identified geometry & texture repairs cleanly before finalizing v2.0.16."""
        stats: dict[str, int] = {
            "m8_skewed_removed": 0,
            "m8_cornice_built": 0,
            "m8_bisect_trimmed": 0,
            "m8_old_roof_removed": 0,
            "mi_5f_doorway_cer_fixed": 0,
            "harrison_wall_ext_faces": 0,
            "harrison_brown_curb_added": 0,
            "harrison_ceramic_filler_added": 0,
            "harrison_protruding_amber_cut": 0,
            "ceramic_uv_seam_synced": 0,
            "eds_entrance_teal_brick": 0,
            "eds_entrance_olive_conc": 0,
            "eds_entrance_ceramic": 0,
            "eds_entrance_white": 0,
            "eds_entrance_granite_grey": 0,
            "m3_corner_plate_removed": 0,
            "m3_corner_post_faces": 0,
            "m3_floor_strip_reassigned": 0,
            "m3_floor_gap_sealed": 0,
            "gym4f_floating_cubes_removed": 0,
            "gym4f_baluster_white_to_amber": 0,
            "gym4f_sw_stringer_faces": 0,
            "gym4f_stair_slivers_fixed": 0,
        }

        def _box_uv(
            bm_in: bmesh.types.BMesh,
            faces_in: list[bmesh.types.BMFace],
            mw_in: Matrix,
            tile_m: float,
            *,
            world_axis: bool = False,
        ) -> None:
            uv_layer_in = bm_in.loops.layers.uv.verify()
            m_proj = mw_in if world_axis else (M_CAMPUS_EXACT.inverted() @ mw_in)
            rot_proj = m_proj.to_3x3()
            inv_tile = 1.0 / max(float(tile_m), 0.1)
            for f_uv in faces_in:
                if not f_uv.is_valid:
                    continue
                n_uv = (rot_proj @ f_uv.normal).normalized() if f_uv.normal.length > 1e-8 else Vector((0.0, 0.0, 1.0))
                ax, ay, az = abs(n_uv.x), abs(n_uv.y), abs(n_uv.z)
                for lp in f_uv.loops:
                    p = m_proj @ lp.vert.co
                    if ax >= ay and ax >= az:
                        u, v = p.y * inv_tile, p.z * inv_tile
                    elif ay >= ax and ay >= az:
                        u, v = p.x * inv_tile, p.z * inv_tile
                    else:
                        u, v = p.x * inv_tile, p.y * inv_tile
                    lp[uv_layer_in].uv = (u, v)

        def _add_box(bm_in: bmesh.types.BMesh, corners: list[Vector], mat_idx: int) -> list[bmesh.types.BMFace]:
            """Build a closed hexahedron from 8 world-space corners (4 bottom CCW, 4 top CCW)."""
            vs = [bm_in.verts.new(c) for c in corners]
            quads = (
                (0, 3, 2, 1),
                (4, 5, 6, 7),
                (0, 1, 5, 4),
                (1, 2, 6, 5),
                (2, 3, 7, 6),
                (3, 0, 4, 7),
            )
            created: list[bmesh.types.BMFace] = []
            for q in quads:
                try:
                    nf = bm_in.faces.new([vs[i] for i in q])
                except ValueError:
                    continue
                nf.material_index = mat_idx
                nf.smooth = False
                created.append(nf)
            bmesh.ops.recalc_face_normals(bm_in, faces=created)
            return created

        # --- FIX 1 (v2.0.18): Main_8th_Floor_obj Clean Single 4-Sided Hip Roof + Symmetric 4-Sided Cornice + Flat Ceilings ---
        # 1) Remove coplanar white duplicate underside plates on Z=70.20, 70.45, 70.70.
        # 2) Align Z=70.20 / 70.45 South cornice Y-steps onto the building's true diagonal without ever lowering interior ceiling Z.
        # 3) Delete ALL old outer (78.20) + inner (77.743) pitched roof shells and broken Z=73.70 SE shards; keep East parapet box (Z=73.203).
        # 4) Slice protruding attic/ceiling corners strictly via bisect_plane(clear_outer=True) -0.04m inside the +0.150m envelope.
        # 5) Build ONE unified 4-sided hip roof (Z_eave=70.850, Z_ridge=78.350), SE corner & box seals, and continuous 4-sided 0.35m fascia/soffit ring.
        m8 = bpy.data.objects.get("Main_8th_Floor_obj")
        if m8 is not None and m8.type == "MESH":
            bm = bmesh.new()
            bm.from_mesh(m8.data)
            mw = m8.matrix_world
            mw_inv = mw.inverted()
            rot_mw8 = mw.to_3x3()
            s_sage_8 = _ensure_mat_slot(m8, "PBR_GYM_uc_accent_uc_sagegreen")

            def _y_step1(xv: float) -> float:
                return -600.161 - 0.1142564 * (xv - 16.605)

            def _y_step2(xv: float) -> float:
                return -600.382 - 0.1142564 * (xv - 16.355)

            to_del_m8: list[bmesh.types.BMFace] = []
            for f in bm.faces:
                mn = m8.data.materials[f.material_index].name if f.material_index < len(m8.data.materials) else ""
                if mn != "PBR_ARCH_uc_ext_harrison_white":
                    continue
                if f.normal.z >= -0.90:
                    continue
                vs = [mw @ v.co for v in f.verts]
                xs = [v.x for v in vs]
                ys = [v.y for v in vs]
                avg_z = sum(v.z for v in vs) / len(vs)
                if min(xs) >= 16.05 and max(xs) <= 46.00 and min(ys) <= -600.05:
                    if 70.17 <= avg_z <= 70.23 or 70.42 <= avg_z <= 70.48 or 70.67 <= avg_z <= 70.73:
                        to_del_m8.append(f)
            if to_del_m8:
                bmesh.ops.delete(bm, geom=to_del_m8, context="FACES")
                stats["m8_skewed_removed"] = len(to_del_m8)

            moved_verts: set[bmesh.types.BMVert] = set()
            for v in bm.verts:
                p = mw @ v.co
                if abs(p.z - 70.200) <= 0.025 and 16.0 <= p.x <= 35.88 and -603.50 <= p.y < _y_step1(p.x) - 0.02:
                    v.co = mw_inv @ Vector((p.x, _y_step1(p.x), p.z))
                    moved_verts.add(v)
                elif abs(p.z - 70.450) <= 0.025 and 16.0 <= p.x <= 35.88 and -603.50 <= p.y < _y_step2(p.x) - 0.02:
                    v.co = mw_inv @ Vector((p.x, _y_step2(p.x), p.z))
                    moved_verts.add(v)
                elif abs(p.z - 70.700) <= 0.025 and abs(p.y - (-601.802)) <= 0.03:
                    if abs(p.x - 16.105) <= 0.03:
                        v.co = mw_inv @ Vector((p.x, -600.605, p.z))
                        moved_verts.add(v)
                    elif 35.84 <= p.x <= 35.88:
                        v.co = mw_inv @ Vector((p.x, -602.862, p.z))
                        moved_verts.add(v)

            if moved_verts:
                slope_ngons = [
                    f
                    for f in bm.faces
                    if f.is_valid
                    and len(f.verts) > 3
                    and any(v in moved_verts for v in f.verts)
                    and f.normal.z > 0.30
                    and f.normal.y < -0.30
                ]
                if slope_ngons:
                    bmesh.ops.triangulate(bm, faces=slope_ngons)

            # Split vertical East exterior wall at X~44.105 along Y=-596.8 BEFORE box_prot_faces so the South parapet-box
            # half (Y=-608.93..-596.8, Z=68.2..72.2) becomes its own protected face and is NEVER sliced by the South roof plane.
            east_split_faces = [
                f
                for f in bm.faces
                if f.is_valid
                and abs((rot_mw8 @ f.normal).normalized().x) > 0.90
                and 44.07 <= min((mw @ v.co).x for v in f.verts)
                and max((mw @ v.co).x for v in f.verts) <= 44.14
                and min((mw @ v.co).y for v in f.verts) < -597.2
                and max((mw @ v.co).y for v in f.verts) > -596.4
            ]
            if east_split_faces:
                e_es = list({e for f in east_split_faces for e in f.edges})
                v_es = list({v for f in east_split_faces for v in f.verts})
                bmesh.ops.bisect_plane(
                    bm,
                    geom=east_split_faces + e_es + v_es,
                    dist=1e-4,
                    plane_co=mw_inv @ Vector((44.105, -596.800, 70.0)),
                    plane_no=(mw_inv.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized(),
                    use_snap_center=False,
                    clear_outer=False,
                    clear_inner=False,
                )
            bm.normal_update()

            # Protect genuine East parapet box faces (X=34.50..44.14, Y<=-595.75, Z<=73.25) — ONLY horizontal or vertical
            # faces (never slanted old-roof shell triangles passing through the box region!).
            box_prot_faces: set[bmesh.types.BMFace] = set()
            for f in bm.faces:
                if not f.is_valid:
                    continue
                nf_p = (rot_mw8 @ f.normal).normalized() if f.normal.length > 1e-8 else Vector((0.0, 0.0, 1.0))
                if 0.08 <= abs(nf_p.z) <= 0.96:
                    continue
                vs = [mw @ v.co for v in f.verts]
                xs_f = [v.x for v in vs]
                ys_f = [v.y for v in vs]
                zs_f = [v.z for v in vs]
                if min(xs_f) >= 34.50 and max(xs_f) <= 44.14 and max(ys_f) <= -595.75 and 70.65 <= max(zs_f) <= 73.25:
                    box_prot_faces.add(f)

            # Delete ALL old pitched roof faces (both outer 78.20 & inner 77.743 shells) and broken Z=73.70 SE shards
            old_roof_del: list[bmesh.types.BMFace] = []
            for f in bm.faces:
                if not f.is_valid or f in box_prot_faces:
                    continue
                nf_w = (rot_mw8 @ f.normal).normalized() if f.normal.length > 1e-8 else Vector((0.0, 0.0, 1.0))
                vs = [mw @ v.co for v in f.verts]
                xs_f = [v.x for v in vs]
                ys_f = [v.y for v in vs]
                zs_f = [v.z for v in vs]
                min_z_f, max_z_f = min(zs_f), max(zs_f)
                is_stair_rail = (
                    26.55 <= min(xs_f) and max(xs_f) <= 26.80 and min(ys_f) >= -598.90 and max(ys_f) <= -593.20
                )
                is_pitched_roof = (not is_stair_rail) and 0.12 < abs(nf_w.z) < 0.96 and max_z_f >= 70.65 and min_z_f >= 70.50
                is_se_shard = (
                    (max(xs_f) >= 44.15 and min(ys_f) <= -595.70 and max_z_f >= 71.90)
                    or (min(xs_f) >= 34.00 and max(ys_f) <= -595.70 and max_z_f >= 73.25 and abs(nf_w.z) < 0.80)
                )
                if is_pitched_roof or is_se_shard:
                    old_roof_del.append(f)
            if old_roof_del:
                stats["m8_old_roof_removed"] = len(old_roof_del)
                bmesh.ops.delete(bm, geom=old_roof_del, context="FACES")

            # Trim floating sagegreen Z=73.20 spikes sticking West past X=35.855 (north of the Y=-606.05 pilaster)
            spike_faces = [
                f
                for f in bm.faces
                if f.is_valid
                and abs((rot_mw8 @ f.normal).normalized().z) > 0.95
                and 73.15 <= min((mw @ v.co).z for v in f.verts)
                and max((mw @ v.co).z for v in f.verts) <= 73.25
                and min((mw @ v.co).x for v in f.verts) < 35.850
                and min((mw @ v.co).y for v in f.verts) >= -605.0
            ]
            if spike_faces:
                res_sp = bmesh.ops.split(bm, geom=spike_faces)
                sp_geom = [g for g in res_sp.get("geom", []) if g.is_valid]
                bmesh.ops.bisect_plane(
                    bm,
                    geom=sp_geom,
                    dist=1e-4,
                    plane_co=mw_inv @ Vector((35.855, -600.5, 73.203)),
                    plane_no=(mw_inv.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized(),
                    use_snap_center=False,
                    clear_outer=False,
                    clear_inner=True,
                )

            # Raised +0.150m 4-sided hip roof envelope (Z_eave=70.850, Z_ridge=78.350)
            p_sw = Vector((16.1050, -600.6050, 70.850))
            p_nw = Vector((16.1050, -548.1243, 70.850))
            p_ne = Vector((46.1050, -537.7891, 70.850))
            p_se = Vector((46.1050, -601.8022, 70.850))
            p_b = Vector((35.8550, -602.8620, 70.850))
            p_rn = Vector((31.1050, -553.8038, 78.350))
            p_rs = Vector((31.1050, -593.8037, 78.350))

            n_w = (p_rn - p_rs).cross(p_nw - p_rs).normalized()
            if n_w.z < 0.0:
                n_w = -n_w
            n_n = (p_nw - p_rn).cross(p_ne - p_rn).normalized()
            if n_n.z < 0.0:
                n_n = -n_n
            n_e = (p_se - p_rs).cross(p_ne - p_rs).normalized()
            if n_e.z < 0.0:
                n_e = -n_e
            n_s = (p_b - p_sw).cross(p_rs - p_sw).normalized()
            if n_s.z < 0.0:
                n_s = -n_s

            # Slice protruding non-parapet faces >= 70.75 cleanly via bisect_plane(clear_outer=True) at -0.04m inside
            for p_ref_trim, n_trim in ((p_sw, n_s), (p_sw, n_w), (p_nw, n_n), (p_se, n_e)):
                p_trim_w = p_ref_trim - n_trim * 0.040
                f_attic = [
                    f
                    for f in bm.faces
                    if f.is_valid
                    and f not in box_prot_faces
                    and max((mw @ v.co).z for v in f.verts) > 70.750
                ]
                if not f_attic:
                    continue
                e_attic = list({e for f in f_attic for e in f.edges})
                v_attic = list({v for f in f_attic for v in f.verts})
                res_bis = bmesh.ops.bisect_plane(
                    bm,
                    geom=f_attic + e_attic + v_attic,
                    dist=1e-4,
                    plane_co=mw_inv @ p_trim_w,
                    plane_no=(mw_inv.to_3x3() @ n_trim).normalized(),
                    use_snap_center=False,
                    clear_outer=True,
                    clear_inner=False,
                )
                stats["m8_bisect_trimmed"] += len(res_bis.get("geom_cut", []))

            # Compute exact South/East intersections at Z=73.203 (top of East parapet box) & East wall X=44.105
            z_box_top = 73.203
            p_wbox = Vector((
                35.8550,
                p_sw.y - ((35.8550 - p_sw.x) * n_s.x + (z_box_top - p_sw.z) * n_s.z) / n_s.y,
                z_box_top,
            ))
            rhs1 = n_s.dot(p_sw) - n_s.z * z_box_top
            rhs2 = n_e.dot(p_se) - n_e.z * z_box_top
            det_hip = n_s.x * n_e.y - n_s.y * n_e.x
            x_h = (rhs1 * n_e.y - n_s.y * rhs2) / det_hip
            y_h = (n_s.x * rhs2 - rhs1 * n_e.x) / det_hip
            p_htop = Vector((x_h, y_h, z_box_top))
            p_box_e = Vector((44.1050, -601.8022, 78.350 - 0.5 * (44.1050 - 31.1050)))

            # Build single unified 4-sided sagegreen hip roof shell
            v_sw = bm.verts.new(mw_inv @ p_sw)
            v_nw = bm.verts.new(mw_inv @ p_nw)
            v_ne = bm.verts.new(mw_inv @ p_ne)
            v_se = bm.verts.new(mw_inv @ p_se)
            v_b = bm.verts.new(mw_inv @ p_b)
            v_rn = bm.verts.new(mw_inv @ p_rn)
            v_rs = bm.verts.new(mw_inv @ p_rs)
            v_wbox = bm.verts.new(mw_inv @ p_wbox)
            v_htop = bm.verts.new(mw_inv @ p_htop)
            v_box_e = bm.verts.new(mw_inv @ p_box_e)

            v_b_low = bm.verts.new(mw_inv @ Vector((p_b.x, p_b.y, 70.500)))
            v_wbox_low = bm.verts.new(mw_inv @ Vector((p_wbox.x, p_wbox.y, 70.500)))
            v_box_e_low = bm.verts.new(mw_inv @ Vector((44.1050, -601.8022, 70.500)))
            v_se_low = bm.verts.new(mw_inv @ Vector((46.1050, -601.8022, 70.500)))

            roof_new_faces: list[bmesh.types.BMFace] = []
            for vlist in (
                # West, North, South slopes
                (v_rs, v_rn, v_nw, v_sw),
                (v_ne, v_nw, v_rn),
                (v_sw, v_b, v_rs),
                (v_b, v_wbox, v_rs),
                (v_wbox, v_htop, v_rs),
                # East slope (single coplanar fan seamlessly covering East cutout & SE hip)
                (v_rn, v_rs, v_htop),
                (v_rn, v_htop, v_box_e),
                (v_rn, v_box_e, v_se),
                (v_rn, v_se, v_ne),
            ):
                nf = bm.faces.new(vlist)
                nf.material_index = s_sage_8
                nf.smooth = False
                if (rot_mw8 @ nf.normal).z < 0.0:
                    nf.normal_flip()
                roof_new_faces.append(nf)

            # Vertical sealing faces at X=35.855 (against West parapet wall) and Y=-601.802 (SE eave end)
            f_wb_seal = bm.faces.new((v_b, v_b_low, v_wbox_low, v_wbox))
            f_wb_seal.material_index = s_sage_8
            f_wb_seal.smooth = False
            if (rot_mw8 @ f_wb_seal.normal).x > 0.0:
                f_wb_seal.normal_flip()
            roof_new_faces.append(f_wb_seal)

            f_se_seal = bm.faces.new((v_box_e_low, v_se_low, v_se, v_box_e))
            f_se_seal.material_index = s_sage_8
            f_se_seal.smooth = False
            if (rot_mw8 @ f_se_seal.normal).y > 0.0:
                f_se_seal.normal_flip()
            roof_new_faces.append(f_se_seal)

            # Uniform 4-sided 0.35m fascia + inward soffit return (Z=70.500..70.850) around ALL eaves
            fascia_faces: list[bmesh.types.BMFace] = []
            zf0, zf1 = 70.500, 70.850
            in_s = Vector((0.1135, 0.9935, 0.0)) * 0.300
            for c_bot in (
                # South eave (SW -> B)
                [
                    Vector((p_sw.x, p_sw.y, zf0)),
                    Vector((p_b.x, p_b.y, zf0)),
                    Vector((p_b.x + in_s.x, p_b.y + in_s.y, zf0)),
                    Vector((p_sw.x + in_s.x, p_sw.y + in_s.y, zf0)),
                ],
                # West eave (SW -> NW)
                [
                    Vector((p_nw.x, p_nw.y, zf0)),
                    Vector((p_sw.x, p_sw.y, zf0)),
                    Vector((p_sw.x + 0.300, p_sw.y, zf0)),
                    Vector((p_nw.x + 0.300, p_nw.y, zf0)),
                ],
                # North eave (NE -> NW) - pure -Y inset 0.72m overlaps Step 2 cleanly inside wall perimeter
                [
                    Vector((p_ne.x, p_ne.y, zf0)),
                    Vector((p_nw.x, p_nw.y, zf0)),
                    Vector((p_nw.x, p_nw.y - 0.720, zf0)),
                    Vector((p_ne.x, p_ne.y - 0.720, zf0)),
                ],
                # East eave (SE -> NE)
                [
                    Vector((p_se.x, p_se.y, zf0)),
                    Vector((p_ne.x, p_ne.y, zf0)),
                    Vector((p_ne.x - 0.300, p_ne.y, zf0)),
                    Vector((p_se.x - 0.300, p_se.y, zf0)),
                ],
                # SE wing return (X=44.105..46.105 at Y=-601.8022)
                [
                    Vector((44.1050, -601.8022, zf0)),
                    Vector((p_se.x, p_se.y, zf0)),
                    Vector((p_se.x, p_se.y + 0.300, zf0)),
                    Vector((44.1050, -601.5022, zf0)),
                ],
            ):
                c_top = [p + Vector((0.0, 0.0, zf1 - zf0)) for p in c_bot]
                fascia_faces.extend(_add_box(bm, [mw_inv @ p for p in (c_bot + c_top)], s_sage_8))

            # v2.0.18c: Remove leftover attic ribs under the new hip roof:
            # 1) Floating old stepped-tier ledges (Z 73.4..78.0, incl. the north stepped pyramid)
            # 2) Lower old sagegreen stepped-tier attic plates/risers inside the hip roof (Z 72.18..73.30, e.g. f=1056, 2287, 2292, 2271..2302)
            # 3) Downward-facing white perimeter stepped shelf at Z=72.20 above the West piers (f=2274)
            # 4) Old sloped non-sagegreen inner-roof remnants (Zmax >= 70.65, excluding stair handrail)
            keep_m8 = set(roof_new_faces) | set(fascia_faces)
            rib_del: list[bmesh.types.BMFace] = []
            for f in bm.faces:
                if not f.is_valid or f in keep_m8 or f in box_prot_faces:
                    continue
                vs = [mw @ v.co for v in f.verts]
                xs = [v.x for v in vs]
                ys = [v.y for v in vs]
                zs = [v.z for v in vs]
                c = sum(vs, Vector()) / len(vs)
                if not (16.15 <= c.x <= 46.05 and -601.70 <= c.y <= -538.20):
                    continue
                nf_w = (rot_mw8 @ f.normal).normalized() if f.normal.length > 1e-8 else Vector((0.0, 0.0, 1.0))
                mn = m8.data.materials[f.material_index].name if f.material_index < len(m8.data.materials) else ""
                is_stair_rail = (
                    26.55 <= min(xs) and max(xs) <= 26.80 and min(ys) >= -598.90 and max(ys) <= -593.20
                )
                is_tier = abs(nf_w.z) > 0.9 and 73.40 <= min(zs) and max(zs) <= 78.00
                is_lower_sage_tier = (
                    mn == "PBR_GYM_uc_accent_uc_sagegreen"
                    and 72.18 <= min(zs)
                    and max(zs) <= 73.30
                    and max(xs) <= 43.00
                    and min(ys) >= -600.00
                )
                is_west_pier_shelf = (
                    mn == "PBR_ARCH_uc_ext_harrison_white"
                    and nf_w.z < -0.90
                    and 72.15 <= min(zs)
                    and max(zs) <= 72.25
                    and f.calc_area() >= 10.0
                )
                is_old_slope = (
                    not is_stair_rail
                    and mn != "PBR_GYM_uc_accent_uc_sagegreen"
                    and 0.10 < abs(nf_w.z) < 0.96
                    and max(zs) >= 70.65
                    and min(zs) >= 70.50
                )
                if is_tier or is_lower_sage_tier or is_west_pier_shelf or is_old_slope:
                    rib_del.append(f)
            if rib_del:
                bmesh.ops.delete(bm, geom=rib_del, context="FACES")
            stats["m8_attic_ribs_removed"] = len(rib_del)

            all_built_m8 = roof_new_faces + fascia_faces
            touched_faces = [f for f in bm.faces if f.is_valid and any(v in moved_verts for v in f.verts)]
            uv_target_m8 = list({f for f in (all_built_m8 + touched_faces) if f.is_valid})
            if uv_target_m8:
                _box_uv(bm, uv_target_m8, mw, 2.0, world_axis=True)
            stats["m8_cornice_built"] = len(all_built_m8) + len(moved_verts)

            _prune_loose_verts(bm)
            bm.to_mesh(m8.data)
            m8.data.update()
            bm.free()

        # --- FIX 5b (v2.0.18): MAIN_INFRA_WHOLE_Building 5F doorway white floor threshold -> ceramic aligned UV ---
        mi_5f = bpy.data.objects.get("MAIN_INFRA_WHOLE_Building")
        if mi_5f is not None and mi_5f.type == "MESH":
            bm5 = bmesh.new()
            bm5.from_mesh(mi_5f.data)
            mw5 = mi_5f.matrix_world
            rot5 = mw5.to_3x3()
            uv5 = bm5.loops.layers.uv.verify()
            s_cer_5 = _ensure_mat_slot(mi_5f, "PBR_ARCH_uc_floor_ceramic_40cm")
            uv5_basis = None
            for f in bm5.faces:
                mn5 = mi_5f.data.materials[f.material_index].name if f.material_index < len(mi_5f.data.materials) else ""
                if mn5 != "PBR_ARCH_uc_floor_ceramic_40cm":
                    continue
                if (rot5 @ f.normal).normalized().z <= 0.90 or f.calc_area() < 5.0:
                    continue
                pts5 = [mw5 @ lp.vert.co for lp in f.loops]
                if not all(abs(p.z - 48.950) < 0.03 for p in pts5):
                    continue
                if max(p.x for p in pts5) >= 43.9 and min(p.x for p in pts5) <= 47.0 and min(p.y for p in pts5) <= -571.0 and max(p.y for p in pts5) >= -575.0:
                    p0 = Vector((pts5[0].x, pts5[0].y, 0.0))
                    u0 = Vector((f.loops[0][uv5].uv[0], f.loops[0][uv5].uv[1], 0.0))
                    for i1 in range(1, len(pts5)):
                        for i2 in range(i1 + 1, len(pts5)):
                            e1 = Vector((pts5[i1].x, pts5[i1].y, 0.0)) - p0
                            e2 = Vector((pts5[i2].x, pts5[i2].y, 0.0)) - p0
                            det5 = e1.x * e2.y - e1.y * e2.x
                            if abs(det5) > 0.25:
                                du1 = Vector((f.loops[i1][uv5].uv[0], f.loops[i1][uv5].uv[1], 0.0)) - u0
                                du2 = Vector((f.loops[i2][uv5].uv[0], f.loops[i2][uv5].uv[1], 0.0)) - u0
                                inv5 = 1.0 / det5
                                uv5_basis = (
                                    p0,
                                    u0,
                                    (e2.y * du1.x - e1.y * du2.x) * inv5,
                                    (-e2.x * du1.x + e1.x * du2.x) * inv5,
                                    (e2.y * du1.y - e1.y * du2.y) * inv5,
                                    (-e2.x * du1.y + e1.x * du2.y) * inv5,
                                )
                                break
                        if uv5_basis is not None:
                            break
                    if uv5_basis is not None:
                        break

            for f in bm5.faces:
                mn5 = mi_5f.data.materials[f.material_index].name if f.material_index < len(mi_5f.data.materials) else ""
                if mn5 != "PBR_ARCH_uc_ext_harrison_white":
                    continue
                if (rot5 @ f.normal).normalized().z <= 0.90:
                    continue
                vs5 = [mw5 @ v.co for v in f.verts]
                c5 = sum(vs5, Vector()) / len(vs5)
                if 43.55 <= c5.x <= 44.12 and -573.50 <= c5.y <= -571.60 and 48.92 <= c5.z <= 48.98:
                    f.material_index = s_cer_5
                    f.smooth = False
                    if uv5_basis is not None:
                        p0, u0, a11, a12, a21, a22 = uv5_basis
                        for lp in f.loops:
                            pw5 = mw5 @ lp.vert.co
                            dx5 = pw5.x - p0.x
                            dy5 = pw5.y - p0.y
                            lp[uv5].uv = (u0.x + a11 * dx5 + a12 * dy5, u0.y + a21 * dx5 + a22 * dy5)
                    stats["mi_5f_doorway_cer_fixed"] += 1

            # --- FIX H1, H3a, H3b (v2.0.18): Harrison Front Retaining Wall Extension, Protruding Brown Curb Cleanup & Continued Brown Curb ---
            p0_h = Vector((18.05, -538.16, 0.0))
            t_dir_h = Vector((0.9486833, 0.3162278, 0.0)).normalized()
            n_dir_h = Vector((-0.3162278, 0.9486833, 0.0)).normalized()

            def _h_pt(sv: float, uv: float, zv: float) -> Vector:
                return p0_h + t_dir_h * sv + n_dir_h * uv + Vector((0.0, 0.0, zv))

            def _to_su(pw: Vector) -> tuple[float, float, float]:
                d = Vector((pw.x, pw.y, 0.0)) - p0_h
                return (d.dot(t_dir_h), d.dot(n_dir_h), pw.z)

            def _sample_mi_cer_basis(z_target: float) -> tuple | None:
                best_area = 0.0
                best_basis = None
                for ff in bm5.faces:
                    if not ff.is_valid:
                        continue
                    mn_f = mi_5f.data.materials[ff.material_index].name if ff.material_index < len(mi_5f.data.materials) else ""
                    if mn_f != "PBR_ARCH_uc_floor_ceramic_40cm":
                        continue
                    if (rot5 @ ff.normal).normalized().z <= 0.90:
                        continue
                    ar = ff.calc_area()
                    if ar <= max(5.0, best_area):
                        continue
                    ptsf = [mw5 @ lp.vert.co for lp in ff.loops]
                    if not all(abs(p.z - z_target) < 0.04 for p in ptsf):
                        continue
                    p0_b = Vector((ptsf[0].x, ptsf[0].y, 0.0))
                    u0_b = Vector((ff.loops[0][uv5].uv[0], ff.loops[0][uv5].uv[1], 0.0))
                    found_b = None
                    for i1 in range(1, len(ptsf)):
                        for i2 in range(i1 + 1, len(ptsf)):
                            e1 = Vector((ptsf[i1].x, ptsf[i1].y, 0.0)) - p0_b
                            e2 = Vector((ptsf[i2].x, ptsf[i2].y, 0.0)) - p0_b
                            det_b = e1.x * e2.y - e1.y * e2.x
                            if abs(det_b) > 0.25:
                                du1 = Vector((ff.loops[i1][uv5].uv[0], ff.loops[i1][uv5].uv[1], 0.0)) - u0_b
                                du2 = Vector((ff.loops[i2][uv5].uv[0], ff.loops[i2][uv5].uv[1], 0.0)) - u0_b
                                inv_b = 1.0 / det_b
                                found_b = (
                                    p0_b,
                                    u0_b,
                                    (e2.y * du1.x - e1.y * du2.x) * inv_b,
                                    (-e2.x * du1.x + e1.x * du2.x) * inv_b,
                                    (e2.y * du1.y - e1.y * du2.y) * inv_b,
                                    (-e2.x * du1.y + e1.x * du2.y) * inv_b,
                                )
                                break
                        if found_b is not None:
                            break
                    if found_b is not None:
                        best_area = ar
                        best_basis = found_b
                return best_basis

            uv_basis_392 = _sample_mi_cer_basis(39.200)
            uv_basis_442 = _sample_mi_cer_basis(44.200)
            uv_basis_4895 = uv5_basis or _sample_mi_cer_basis(48.950)

            mw5_inv = mw5.inverted()
            s_gran_mi = _ensure_mat_slot(mi_5f, "PBR_ARCH_uc_stone_granite_grey")
            s_amber_mi = _ensure_mat_slot(mi_5f, "PBR_GYM_railing_safety_amber")

            # H1 (v2.0.18c): Big granite retaining wall (s=24.102..34.66, u=-2.258..-2.008) gets ONE clean sloped bottom
            # edge following the Harrison sidewalk slope: from Z=37.60 at s=24.102 down to Z=36.20 at s=32.852, meeting
            # the east L-frame face (f=5616, s=32.852..34.602) edge-to-edge with ZERO coplanar overlap. Also remap that
            # pale white L-frame face at u=-2.008 to matching granite + wall-plane UVs so the entire retaining wall is uniform.
            for f in bm5.faces:
                if not f.is_valid:
                    continue
                mn_f = mi_5f.data.materials[f.material_index].name if f.material_index < len(mi_5f.data.materials) else ""
                if mn_f != "PBR_ARCH_uc_ext_harrison_white":
                    continue
                vs_f = [mw5 @ v.co for v in f.verts]
                sus_f = [_to_su(p) for p in vs_f]
                smin_f, smax_f = min(x[0] for x in sus_f), max(x[0] for x in sus_f)
                umin_f, umax_f = min(x[1] for x in sus_f), max(x[1] for x in sus_f)
                zmin_f, zmax_f = min(x[2] for x in sus_f), max(x[2] for x in sus_f)
                nw_f = (rot5 @ f.normal).normalized()
                if (
                    abs(umin_f + 2.008) < 0.02
                    and abs(umax_f + 2.008) < 0.02
                    and smin_f >= 32.80
                    and smax_f <= 34.70
                    and zmin_f >= 35.90
                    and zmax_f <= 38.05
                    and Vector((nw_f.x, nw_f.y, 0.0)).dot(n_dir_h) > 0.90
                ):
                    f.material_index = s_gran_mi
                    f.smooth = False
                    for lp in f.loops:
                        s_l, _, z_l = _to_su(mw5 @ lp.vert.co)
                        lp[uv5].uv = (s_l * 0.5, z_l * 0.5)

            def _rw_bot(sv: float) -> float:
                return 37.600 + (36.200 - 37.600) * (sv - 24.102) / (32.852 - 24.102)

            rw_n_seg = 9
            rw_faces: list[bmesh.types.BMFace] = []
            rw_s = [24.102 + (32.852 - 24.102) * i / rw_n_seg for i in range(rw_n_seg + 1)]
            rw_top_z = 37.950
            rw_out = [bm5.verts.new(mw5_inv @ _h_pt(sv, -2.008, _rw_bot(sv))) for sv in rw_s]
            rw_in = [bm5.verts.new(mw5_inv @ _h_pt(sv, -2.258, _rw_bot(sv))) for sv in rw_s]
            rw_out_t = [bm5.verts.new(mw5_inv @ _h_pt(sv, -2.008, rw_top_z)) for sv in rw_s]
            rw_in_t = [bm5.verts.new(mw5_inv @ _h_pt(sv, -2.258, rw_top_z)) for sv in rw_s]
            for i in range(rw_n_seg):
                for quad in (
                    (rw_out[i], rw_out[i + 1], rw_out_t[i + 1], rw_out_t[i]),
                    (rw_in[i + 1], rw_in[i], rw_in_t[i], rw_in_t[i + 1]),
                    (rw_in[i], rw_in[i + 1], rw_out[i + 1], rw_out[i]),
                ):
                    try:
                        nf = bm5.faces.new(quad)
                    except ValueError:
                        continue
                    nf.material_index = s_gran_mi
                    nf.smooth = False
                    rw_faces.append(nf)
            try:
                cap_w = bm5.faces.new((rw_in[0], rw_out[0], rw_out_t[0], rw_in_t[0]))
                cap_w.material_index = s_gran_mi
                cap_w.smooth = False
                rw_faces.append(cap_w)
            except ValueError:
                pass
            bm5.normal_update()
            for nf in rw_faces:
                c_w = mw5 @ nf.calc_center_median()
                n_w = (rot5 @ nf.normal).normalized()
                _, u_c, _ = _to_su(c_w)
                d_out = Vector((n_w.x, n_w.y, 0.0)).dot(n_dir_h)
                if (abs(u_c + 2.008) < 0.02 and d_out < 0.0) or (abs(u_c + 2.258) < 0.02 and d_out > 0.0) or (n_w.z > 0.5):
                    nf.normal_flip()
            bm5.normal_update()
            # Wall-plane UVs (s along the wall, z up) at the 2 m granite tile so the lower band has no stretched streaks
            for nf in rw_faces:
                n_w = (rot5 @ nf.normal).normalized()
                for lp in nf.loops:
                    s_l, u_l, z_l = _to_su(mw5 @ lp.vert.co)
                    if abs(n_w.z) > 0.5:
                        lp[uv5].uv = (s_l * 0.5, u_l * 0.5)
                    elif abs(Vector((n_w.x, n_w.y, 0.0)).dot(t_dir_h)) > 0.7:
                        lp[uv5].uv = (u_l * 0.5, z_l * 0.5)
                    else:
                        lp[uv5].uv = (s_l * 0.5, z_l * 0.5)
            stats["harrison_wall_ext_faces"] = len(rw_faces)

            # v2.0.18b: Harrison brown curb / white gate / granite wedge area left at ORIGINAL design (owner request).
            _prune_loose_verts(bm5)
            bm5.to_mesh(mi_5f.data)
            mi_5f.data.update()
            bm5.free()

            # --- FIX H4 (v2.0.18): Sync Exterior Ceramic Floor Tile Angle & Phase across MAIN_INFRA Junctions ---
            def _sync_ceramic_uv_obj(
                obj_name: str,
                z_ranges: tuple[tuple[float, float], ...],
                x_lim: tuple[float, float],
                y_lim: tuple[float, float],
                basis: tuple | None,
            ) -> int:
                if basis is None:
                    return 0
                ob_s = bpy.data.objects.get(obj_name)
                if ob_s is None or ob_s.type != "MESH":
                    return 0
                bm_s = bmesh.new()
                bm_s.from_mesh(ob_s.data)
                mw_s = ob_s.matrix_world
                rot_s = mw_s.to_3x3()
                uv_s = bm_s.loops.layers.uv.verify()
                p0_b, u0_b, a11, a12, a21, a22 = basis
                cnt_s = 0
                for ff in bm_s.faces:
                    mn_s = ob_s.data.materials[ff.material_index].name if ff.material_index < len(ob_s.data.materials) else ""
                    if mn_s != "PBR_ARCH_uc_floor_ceramic_40cm":
                        continue
                    if (rot_s @ ff.normal).normalized().z <= 0.90:
                        continue
                    vs_s = [mw_s @ v.co for v in ff.verts]
                    cs = sum(vs_s, Vector()) / len(vs_s)
                    if not (x_lim[0] <= cs.x <= x_lim[1] and y_lim[0] <= cs.y <= y_lim[1]):
                        continue
                    if not any(z0 <= cs.z <= z1 for z0, z1 in z_ranges):
                        continue
                    for lp in ff.loops:
                        pw_s = mw_s @ lp.vert.co
                        dx_s = pw_s.x - p0_b.x
                        dy_s = pw_s.y - p0_b.y
                        lp[uv_s].uv = (u0_b.x + a11 * dx_s + a12 * dy_s, u0_b.y + a21 * dx_s + a22 * dy_s)
                    cnt_s += 1
                if cnt_s:
                    bm_s.to_mesh(ob_s.data)
                    ob_s.data.update()
                bm_s.free()
                return cnt_s

            stats["ceramic_uv_seam_synced"] += _sync_ceramic_uv_obj(
                "Main_2nd_Floor_obj", ((39.15, 39.25),), (15.0, 44.5), (-552.0, -538.0), uv_basis_392
            )
            stats["ceramic_uv_seam_synced"] += _sync_ceramic_uv_obj(
                "EDS_1st_Floor", ((39.15, 39.25),), (14.0, 22.0), (-550.0, -540.0), uv_basis_392
            )
            stats["ceramic_uv_seam_synced"] += _sync_ceramic_uv_obj(
                "Main_3RD_Floor_obj1", ((44.15, 44.25),), (15.0, 44.5), (-552.0, -538.0), uv_basis_442
            )
            stats["ceramic_uv_seam_synced"] += _sync_ceramic_uv_obj(
                "MAIN_BUILDING", ((48.90, 49.00), (53.65, 54.00)), (16.0, 44.5), (-563.0, -538.0), uv_basis_4895
            )
            # Also convert MAIN_BUILDING's 5F doorway white threshold plate (X=43.00..43.65, Y=-573.50..-571.60, Z=48.95) to ceramic
            mb_5f = bpy.data.objects.get("MAIN_BUILDING")
            if mb_5f is not None and mb_5f.type == "MESH":
                bm_mb5 = bmesh.new()
                bm_mb5.from_mesh(mb_5f.data)
                mw_mb5 = mb_5f.matrix_world
                rot_mb5 = mw_mb5.to_3x3()
                uv_mb5 = bm_mb5.loops.layers.uv.verify()
                s_cer_mb5 = _ensure_mat_slot(mb_5f, "PBR_ARCH_uc_floor_ceramic_40cm")
                mb5_chg = 0
                for ff in bm_mb5.faces:
                    mn_m = mb_5f.data.materials[ff.material_index].name if ff.material_index < len(mb_5f.data.materials) else ""
                    if mn_m != "PBR_ARCH_uc_ext_harrison_white":
                        continue
                    if (rot_mb5 @ ff.normal).normalized().z <= 0.90:
                        continue
                    vsm = [mw_mb5 @ v.co for v in ff.verts]
                    cm = sum(vsm, Vector()) / len(vsm)
                    if 42.90 <= cm.x <= 43.68 and -573.50 <= cm.y <= -571.60 and 48.90 <= cm.z <= 49.00:
                        ff.material_index = s_cer_mb5
                        ff.smooth = False
                        if uv_basis_4895 is not None:
                            p0_b, u0_b, a11, a12, a21, a22 = uv_basis_4895
                            for lp in ff.loops:
                                pwm = mw_mb5 @ lp.vert.co
                                dxm = pwm.x - p0_b.x
                                dym = pwm.y - p0_b.y
                                lp[uv_mb5].uv = (u0_b.x + a11 * dxm + a12 * dym, u0_b.y + a21 * dxm + a22 * dym)
                        mb5_chg += 1
                if mb5_chg:
                    bm_mb5.to_mesh(mb_5f.data)
                    mb_5f.data.update()
                    stats["mi_5f_doorway_cer_fixed"] += mb5_chg
                bm_mb5.free()

        # --- FIX 2: EDS South Street Entrance Clean Group-of-Sides Textures (ZERO brown) ---
        v3_blend = pathlib.Path(r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Game-Merged-Buildings-Sidewalk-v3-20261119.blend")
        eds_names = ("EDS_3rd_Floor", "EDS_4th_Floor", "Eds_5ft_Floor_obj")
        loaded_v3_objs: list[bpy.types.Object] = []
        if v3_blend.is_file():
            with bpy.data.libraries.load(str(v3_blend), link=False) as (data_from, data_to):
                data_to.objects = [n for n in eds_names if n in data_from.objects]
            loaded_v3_objs = [o for o in data_to.objects if o is not None and o.type == "MESH"]

        def _find_packed_img(substr: str) -> bpy.types.Image | None:
            low = substr.lower()
            for im in bpy.data.images:
                if low in im.name.lower() or low in pathlib.Path(im.filepath).name.lower():
                    try:
                        im.colorspace_settings.name = "sRGB"
                    except Exception:
                        pass
                    if im.packed_file is None:
                        try:
                            im.pack()
                        except Exception:
                            pass
                    return im
            return None

        def _ensure_eds_entrance_pbr(mat_name: str, img_substr: str, rough: float, bump_str: float) -> bpy.types.Material | None:
            existing = bpy.data.materials.get(mat_name)
            if existing is not None:
                return existing
            im = _find_packed_img(img_substr)
            if im is None:
                return None
            im.use_fake_user = True
            mat = bpy.data.materials.new(mat_name)
            mat.use_nodes = True
            nt = mat.node_tree
            nt.nodes.clear()
            out = nt.nodes.new("ShaderNodeOutputMaterial")
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            bsdf.inputs["Roughness"].default_value = rough
            bsdf.inputs["Specular IOR Level"].default_value = 0.25
            tc = nt.nodes.new("ShaderNodeTexCoord")
            tex = nt.nodes.new("ShaderNodeTexImage")
            tex.image = im
            tex.projection = "FLAT"
            tex.interpolation = "Closest"
            bump = nt.nodes.new("ShaderNodeBump")
            bump.inputs["Strength"].default_value = bump_str
            bump.inputs["Distance"].default_value = 0.012
            nt.links.new(tc.outputs["UV"], tex.inputs["Vector"])
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
            nt.links.new(tex.outputs["Color"], bump.inputs["Height"])
            nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
            return mat

        m_teal = _ensure_eds_entrance_pbr("PBR_EDS_entrance_teal_brick", "29_minecraft_prismarine_dark", 0.78, 0.14)
        m_olive = _ensure_eds_entrance_pbr("PBR_EDS_entrance_olive_concrete", "34_minecraft_concrete_green", 0.84, 0.10)
        m_silver = _ensure_eds_entrance_pbr("PBR_EDS_entrance_silver_concrete", "44_minecraft_concrete_silver", 0.85, 0.08)
        for v3_ob in loaded_v3_objs:
            bpy.data.objects.remove(v3_ob, do_unlink=True)

        # Deterministic architectural group-of-sides assignment (zero brown, zero patchy per-face noise)
        def _bisect_filtered_faces(
            bm_b: bmesh.types.BMesh,
            mw_b: Matrix,
            pred_fn,
            plane_co_w: Vector,
            plane_no_w: Vector,
        ) -> None:
            mw_bi = mw_b.inverted()
            n_loc = (mw_bi.to_3x3() @ plane_no_w).normalized()
            p_loc = mw_bi @ plane_co_w
            f_sel = [f for f in bm_b.faces if f.is_valid and pred_fn(f, mw_b)]
            if not f_sel:
                return
            e_sel = list({e for f in f_sel for e in f.edges})
            v_sel = list({v for f in f_sel for v in f.verts})
            bmesh.ops.bisect_plane(
                bm_b,
                geom=f_sel + e_sel + v_sel,
                dist=1e-4,
                plane_co=p_loc,
                plane_no=n_loc,
                use_snap_center=False,
                clear_outer=False,
                clear_inner=False,
            )

        for eds_name in eds_names:
            ob = bpy.data.objects.get(eds_name)
            if ob is None or ob.type != "MESH":
                continue
            bm = bmesh.new()
            bm.from_mesh(ob.data)
            mw = ob.matrix_world
            rot_mw = mw.to_3x3()

            if eds_name == "EDS_3rd_Floor":
                def _pred_3f_curb(f_in: bmesh.types.BMFace, mw_in: Matrix) -> bool:
                    vs_i = [mw_in @ v.co for v in f_in.verts]
                    xs_i = [v.x for v in vs_i]
                    ys_i = [v.y for v in vs_i]
                    zs_i = [v.z for v in vs_i]
                    return min(xs_i) < -9.20 and max(xs_i) > -8.80 and min(ys_i) >= -608.40 and max(ys_i) <= -608.10 and min(zs_i) >= 53.65 and max(zs_i) <= 54.25

                for x_cut in (-9.14, -8.89):
                    _bisect_filtered_faces(bm, mw, _pred_3f_curb, Vector((x_cut, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)))

                # Patch missing West curb bottom-right corner notch (X=[-9.145,-8.895], Y=[-608.305,-608.178], Z=[53.700,53.950])
                if m_silver is not None:
                    s_silver_3 = _ensure_mat_slot(ob, "PBR_EDS_entrance_silver_concrete")
                    mw_i3 = mw.inverted()
                    notch_pts = [
                        Vector((-9.145, -608.305, 53.700)),
                        Vector((-8.895, -608.305, 53.700)),
                        Vector((-8.895, -608.178, 53.700)),
                        Vector((-9.145, -608.178, 53.700)),
                        Vector((-9.145, -608.305, 53.950)),
                        Vector((-8.895, -608.305, 53.950)),
                        Vector((-8.895, -608.178, 53.950)),
                        Vector((-9.145, -608.178, 53.950)),
                    ]
                    _add_box(bm, [mw_i3 @ p for p in notch_pts], s_silver_3)
            elif eds_name == "EDS_4th_Floor":
                def _pred_4f_east_curb(f_in: bmesh.types.BMFace, mw_in: Matrix) -> bool:
                    vs_i = [mw_in @ v.co for v in f_in.verts]
                    xs_i = [v.x for v in vs_i]
                    ys_i = [v.y for v in vs_i]
                    zs_i = [v.z for v in vs_i]
                    return min(xs_i) < -4.16 and max(xs_i) > -4.12 and min(ys_i) <= -608.50 and max(zs_i) <= 54.75

                _bisect_filtered_faces(bm, mw, _pred_4f_east_curb, Vector((-4.145, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)))
                def _pred_4f_caps(f_in: bmesh.types.BMFace, mw_in: Matrix) -> bool:
                    vs_i = [mw_in @ v.co for v in f_in.verts]
                    xs_i = [v.x for v in vs_i]
                    ys_i = [v.y for v in vs_i]
                    zs_i = [v.z for v in vs_i]
                    return (
                        min(xs_i) >= -22.5 and max(xs_i) <= 15.5
                        and min(ys_i) < -604.85 and max(ys_i) > -604.75
                        and min(zs_i) >= 55.15 and max(zs_i) <= 56.25
                        and abs((mw_in.to_3x3() @ f_in.normal).normalized().z) > 0.70
                    )

                _bisect_filtered_faces(bm, mw, _pred_4f_caps, Vector((0.0, -604.80, 0.0)), Vector((0.0, 1.0, 0.0)))

                def _pred_4f_wing_y(f_in: bmesh.types.BMFace, mw_in: Matrix) -> bool:
                    vs_i = [mw_in @ v.co for v in f_in.verts]
                    xs_i = [v.x for v in vs_i]
                    ys_i = [v.y for v in vs_i]
                    return (
                        -8.92 <= min(xs_i) and max(xs_i) <= -8.86
                        and min(ys_i) < -605.0 and max(ys_i) > -604.5
                        and abs((mw_in.to_3x3() @ f_in.normal).normalized().x) > 0.70
                    )

                def _pred_4f_wing_z(f_in: bmesh.types.BMFace, mw_in: Matrix) -> bool:
                    vs_i = [mw_in @ v.co for v in f_in.verts]
                    xs_i = [v.x for v in vs_i]
                    ys_i = [v.y for v in vs_i]
                    zs_i = [v.z for v in vs_i]
                    return (
                        -8.92 <= min(xs_i) and max(xs_i) <= -8.86
                        and max(ys_i) <= -604.70
                        and min(zs_i) < 55.65 and max(zs_i) > 55.75
                        and abs((mw_in.to_3x3() @ f_in.normal).normalized().x) > 0.70
                    )

                _bisect_filtered_faces(bm, mw, _pred_4f_wing_y, Vector((0.0, -604.80, 0.0)), Vector((0.0, 1.0, 0.0)))
                _bisect_filtered_faces(bm, mw, _pred_4f_wing_z, Vector((0.0, 0.0, 55.70)), Vector((0.0, 0.0, 1.0)))

            bm.faces.ensure_lookup_table()
            tagged_faces: dict[str, list[bmesh.types.BMFace]] = {}
            flipped_faces: list[bmesh.types.BMFace] = []
            for f in bm.faces:
                vs = [mw @ v.co for v in f.verts]
                xs = [v.x for v in vs]
                ys = [v.y for v in vs]
                zs = [v.z for v in vs]
                x0, x1 = min(xs), max(xs)
                y0, y1 = min(ys), max(ys)
                z0, z1 = min(zs), max(zs)
                c = sum(vs, Vector()) / len(vs)
                n = (rot_mw @ f.normal).normalized() if f.normal.length > 1e-8 else Vector((0, 0, 1))
                cur_mat = ob.data.materials[f.material_index].name if f.material_index < len(ob.data.materials) else ""
                if "glass" in cur_mat.lower() or "metal" in cur_mat.lower():
                    continue

                target_mat: str | None = None
                if eds_name == "Eds_5ft_Floor_obj":
                    if -20.0 <= c.x <= 5.0 and c.y <= -606.2 and 59.4 <= c.z <= 60.5:
                        target_mat = "PBR_ARCH_uc_stone_granite_grey"
                elif -24.92 <= c.x <= 15.20 and c.y <= -604.70 and 53.15 <= c.z <= 56.30:
                    # 1) Far-west darkgreen structural corner pillar
                    if x1 <= -24.74 and y0 <= -606.0:
                        target_mat = "PBR_ARCH_uc_plinth_uc_darkgreen"
                    # 2) Center entrance stairs & far-left steps (treads ceramic, risers/cheeks white)
                    elif (-8.88 <= c.x <= -4.42 and c.y <= -605.75 and 53.15 <= c.z <= 55.25) or (
                        -24.75 <= c.x <= -21.88 and -607.60 <= c.y <= -605.75 and 54.15 <= c.z <= 55.25
                    ):
                        target_mat = "PBR_ARCH_uc_floor_ceramic_40cm" if n.z > 0.60 else "PBR_ARCH_uc_ext_harrison_white"
                        if eds_name == "EDS_3rd_Floor" and -608.35 <= c.y <= -608.15 and 53.68 <= c.z <= 54.22 and n.y > 0.70:
                            f.normal_flip()
                            flipped_faces.append(f)
                    # 3) Lower street-level ledge & below-curb facade on EDS_3rd_Floor
                    elif eds_name == "EDS_3rd_Floor" and z1 <= 54.22 and c.y <= -606.25:
                        if -24.78 <= c.x <= -8.88 and -608.35 <= c.y <= -608.15 and 53.68 <= c.z <= 54.22:
                            target_mat = "PBR_EDS_entrance_silver_concrete" if m_silver else "PBR_ARCH_uc_ext_harrison_white"
                        elif -4.95 <= c.x <= -3.85 and -608.60 <= c.y <= -608.25 and 54.15 <= c.z <= 54.25 and n.z > 0.60:
                            target_mat = "PBR_ARCH_uc_ext_harrison_white"
                        elif -24.78 <= c.x <= -8.88 and -608.32 <= c.y <= -606.78 and z0 >= 54.15 and n.z > 0.60:
                            target_mat = "PBR_EDS_entrance_olive_concrete" if m_olive else None
                        elif c.x >= 1.10 and y0 >= -606.85 and abs(n.z) < 0.60:
                            target_mat = "PBR_EDS_entrance_teal_brick" if m_teal else None
                        elif n.z > 0.60:
                            target_mat = "PBR_ARCH_uc_floor_ceramic_40cm"
                        elif abs(n.z) < 0.60 or n.z <= -0.60:
                            target_mat = "PBR_ARCH_uc_ext_harrison_white"
                    # 4) EDS_4th_Floor planter boxes, ADA ramp & retaining walls
                    elif eds_name == "EDS_4th_Floor" and 54.18 <= c.z <= 56.25 and c.y <= -604.75:
                        in_west_planter = -24.78 <= c.x <= -8.86 and -608.58 <= c.y <= -604.78
                        in_east_planter = -4.42 <= c.x <= 15.15 and -608.58 <= c.y <= -604.75
                        in_west_silver_curb = -24.78 <= c.x <= -9.12 and -608.33 <= c.y <= -608.15 and c.z <= 54.72
                        in_east_green_curb = -4.145 <= c.x <= 15.15 and -608.58 <= c.y <= -608.50 and c.z <= 54.72
                        # Lobby / entry ceramic top slabs remain ceramic
                        if n.z > 0.60 and (
                            (-16.45 <= c.x <= -15.35 and -606.35 <= c.y <= -603.75 and c.z >= 55.10)
                            or (c.y > -605.28 and -8.88 <= c.x <= -4.40)
                            or (c.z >= 55.15 and c.y > -606.82 and c.x <= -18.90)
                        ):
                            target_mat = "PBR_ARCH_uc_floor_ceramic_40cm"
                        elif in_west_silver_curb:
                            target_mat = "PBR_EDS_entrance_silver_concrete" if m_silver else "PBR_EDS_entrance_teal_brick"
                        elif in_east_green_curb and abs(n.z) < 0.60:
                            target_mat = "PBR_EDS_entrance_olive_concrete" if m_olive else None
                        elif n.z > 0.60 and c.z >= 55.15 and (in_west_planter or in_east_planter):
                            target_mat = "PBR_EDS_entrance_teal_brick" if m_teal else None
                        elif (n.z > 0.55 or (n.z < -0.55 and z1 > 54.21)) and c.z < 55.15 and (
                            (-24.78 <= c.x <= -9.12 and -608.32 <= c.y <= -606.78)
                            or (-4.16 <= c.x <= 15.15 and -608.58 <= c.y <= -605.28)
                        ):
                            target_mat = "PBR_EDS_entrance_olive_concrete" if m_olive else None
                            if n.z < 0.0:
                                f.normal_flip()
                                flipped_faces.append(f)
                        elif abs(n.z) <= 0.55 and (in_west_planter or in_east_planter):
                            target_mat = "PBR_EDS_entrance_teal_brick" if m_teal else None
                        elif n.z < -0.55 and (in_west_planter or in_east_planter):
                            target_mat = "PBR_EDS_entrance_teal_brick" if m_teal else None
                        elif n.z > 0.60:
                            target_mat = "PBR_ARCH_uc_floor_ceramic_40cm"

                if target_mat is None:
                    continue
                slot_t = _ensure_mat_slot(ob, target_mat)
                f.material_index = slot_t
                tagged_faces.setdefault(target_mat, []).append(f)
                if target_mat == "PBR_EDS_entrance_teal_brick":
                    stats["eds_entrance_teal_brick"] += 1
                elif target_mat == "PBR_EDS_entrance_olive_concrete":
                    stats["eds_entrance_olive_conc"] += 1
                elif target_mat == "PBR_EDS_entrance_silver_concrete":
                    stats["eds_entrance_silver_conc"] = stats.get("eds_entrance_silver_conc", 0) + 1
                elif target_mat == "PBR_ARCH_uc_floor_ceramic_40cm":
                    stats["eds_entrance_ceramic"] += 1
                elif target_mat == "PBR_ARCH_uc_ext_harrison_white":
                    stats["eds_entrance_white"] += 1
                elif target_mat == "PBR_ARCH_uc_stone_granite_grey":
                    stats["eds_entrance_granite_grey"] += 1

            for mname_uv, flist in tagged_faces.items():
                if "teal_brick" in mname_uv or "olive_concrete" in mname_uv or "silver_concrete" in mname_uv:
                    tile_m = 1.0
                elif "ceramic" in mname_uv:
                    tile_m = 0.80
                else:
                    tile_m = 2.0
                _box_uv(bm, flist, mw, tile_m, world_axis=True)
            bm.to_mesh(ob.data)
            ob.data.update()
            bm.free()

        # --- FIX 3 & 4: Main_3RD_Floor_obj1 NW Corner Overhang + Standing Post + Z=44.20 Ceramic Strip ---
        m3 = bpy.data.objects.get("Main_3RD_Floor_obj1")
        if m3 is not None and m3.type == "MESH":
            bm = bmesh.new()
            bm.from_mesh(m3.data)
            mw = m3.matrix_world
            mw_inv = mw.inverted()
            s_white_3 = _ensure_mat_slot(m3, "PBR_ARCH_uc_ext_harrison_white")
            s_cer_3 = _ensure_mat_slot(m3, "PBR_ARCH_uc_floor_ceramic_40cm")

            # Sample exact 3-point affine UV mapping from existing ceramic floor at Z=44.20 (near (20..40, -545..-541))
            uv_layer = bm.loops.layers.uv.verify()
            uv_basis = None
            for f in bm.faces:
                mn = m3.data.materials[f.material_index].name if f.material_index < len(m3.data.materials) else ""
                if mn == "PBR_ARCH_uc_floor_ceramic_40cm" and abs(f.normal.z) > 0.95 and f.calc_area() > 2.0:
                    pts_w = [mw @ lp.vert.co for lp in f.loops]
                    if all(abs(p.z - 44.20) < 0.03 for p in pts_w):
                        p0 = Vector((pts_w[0].x, pts_w[0].y, 0.0))
                        u0 = Vector((f.loops[0][uv_layer].uv[0], f.loops[0][uv_layer].uv[1], 0.0))
                        for i1 in range(1, len(pts_w)):
                            for i2 in range(i1 + 1, len(pts_w)):
                                e1 = Vector((pts_w[i1].x, pts_w[i1].y, 0.0)) - p0
                                e2 = Vector((pts_w[i2].x, pts_w[i2].y, 0.0)) - p0
                                det = e1.x * e2.y - e1.y * e2.x
                                if abs(det) > 0.25:
                                    du1 = Vector((f.loops[i1][uv_layer].uv[0], f.loops[i1][uv_layer].uv[1], 0.0)) - u0
                                    du2 = Vector((f.loops[i2][uv_layer].uv[0], f.loops[i2][uv_layer].uv[1], 0.0)) - u0
                                    inv_det = 1.0 / det
                                    a11 = (e2.y * du1.x - e1.y * du2.x) * inv_det
                                    a12 = (-e2.x * du1.x + e1.x * du2.x) * inv_det
                                    a21 = (e2.y * du1.y - e1.y * du2.y) * inv_det
                                    a22 = (-e2.x * du1.y + e1.x * du2.y) * inv_det
                                    uv_basis = (p0, u0, a11, a12, a21, a22)
                                    break
                            if uv_basis is not None:
                                break
                    if uv_basis is not None:
                        break

            def _apply_cer_uv(faces_in: list[bmesh.types.BMFace]) -> None:
                if uv_basis is None:
                    _box_uv(bm, faces_in, mw, 0.80, world_axis=False)
                    return
                p0, u0, a11, a12, a21, a22 = uv_basis
                for f in faces_in:
                    for lp in f.loops:
                        pw = mw @ lp.vert.co
                        dx = pw.x - p0.x
                        dy = pw.y - p0.y
                        lp[uv_layer].uv = (u0.x + a11 * dx + a12 * dy, u0.y + a21 * dx + a22 * dy)

            # Fix 3: Remove overhanging white L-plate at (24.02..24.13, -544.60..-544.28, 44.95..45.20)
            overhang_del: list[bmesh.types.BMFace] = []
            for f in bm.faces:
                mn = m3.data.materials[f.material_index].name if f.material_index < len(m3.data.materials) else ""
                if mn != "PBR_ARCH_uc_ext_harrison_white":
                    continue
                vs = [mw @ v.co for v in f.verts]
                c = sum(vs, Vector()) / len(vs)
                if 23.98 <= c.x <= 24.16 and -544.62 <= c.y <= -544.24 and 44.93 <= c.z <= 45.22 and abs(f.normal.x) > 0.80:
                    overhang_del.append(f)
            if overhang_del:
                bmesh.ops.delete(bm, geom=overhang_del, context="FACES")
                stats["m3_corner_plate_removed"] = len(overhang_del)

            # Add vertical white standing corner post (0.125m x 0.125m) supporting the top rail on the darkgreen parapet corner
            # Shifted slightly East to sit flush under the corner end of the top rail, plus close the open rail end-cap.
            t_par = Vector((0.9479, 0.3185, 0.0)).normalized()
            n_par = Vector((-0.3185, 0.9479, 0.0)).normalized()
            post_c = Vector((24.005, -544.484, 0.0))
            half_t, half_n = 0.0625, 0.0625
            p_base = [
                post_c - t_par * half_t - n_par * half_n + Vector((0, 0, 44.950)),
                post_c + t_par * half_t - n_par * half_n + Vector((0, 0, 44.950)),
                post_c + t_par * half_t + n_par * half_n + Vector((0, 0, 44.950)),
                post_c - t_par * half_t + n_par * half_n + Vector((0, 0, 44.950)),
            ]
            p_top = [p + Vector((0, 0, 0.125)) for p in p_base]
            post_faces = _add_box(bm, [mw_inv @ p for p in (p_base + p_top)], s_white_3)

            cap_pts_w = [
                Vector((24.098, -544.519, 45.075)),
                Vector((24.024, -544.296, 45.075)),
                Vector((24.024, -544.296, 45.200)),
                Vector((24.098, -544.519, 45.200)),
            ]
            try:
                cap_f = bm.faces.new([bm.verts.new(mw_inv @ p) for p in cap_pts_w])
                if cap_f.normal.x < 0:
                    cap_f.normal_flip()
                cap_f.material_index = s_white_3
                cap_f.smooth = False
                post_faces.append(cap_f)
            except ValueError:
                pass

            _box_uv(bm, post_faces, mw, 2.0, world_axis=False)
            stats["m3_corner_post_faces"] = len(post_faces)

            # Fix 4: Reassign exposed Z=44.200 non-ceramic floor strip along NW parapet + seal any gap
            strip_faces: list[bmesh.types.BMFace] = []
            for f in bm.faces:
                vs = [mw @ v.co for v in f.verts]
                c = sum(vs, Vector()) / len(vs)
                mn = m3.data.materials[f.material_index].name if f.material_index < len(m3.data.materials) else ""
                if mn == "PBR_ARCH_uc_floor_ceramic_40cm":
                    continue
                if 15.0 <= c.x <= 24.30 and -548.0 <= c.y <= -544.20 and 44.17 <= c.z <= 44.23 and abs(f.normal.z) > 0.90:
                    f.material_index = s_cer_3
                    f.smooth = False
                    if f.normal.z < 0:
                        f.normal_flip()
                    strip_faces.append(f)
            # Seal full gap between p=484 (-547.804..-544.805) and parapet wall (-547.345..-544.262) flush at Z=44.200
            seal_pts = [
                mw_inv @ Vector((15.355, -547.850, 44.200)),
                mw_inv @ Vector((24.135, -544.630, 44.200)),
                mw_inv @ Vector((24.012, -544.262, 44.200)),
                mw_inv @ Vector((15.355, -547.345, 44.200)),
            ]
            try:
                seal_f = bm.faces.new([bm.verts.new(p) for p in seal_pts])
                if seal_f.normal.z < 0:
                    seal_f.normal_flip()
                seal_f.material_index = s_cer_3
                seal_f.smooth = False
                strip_faces.append(seal_f)
                stats["m3_floor_gap_sealed"] = 1
            except ValueError:
                pass
            if strip_faces:
                _apply_cer_uv(strip_faces)
                stats["m3_floor_strip_reassigned"] = len(strip_faces)
            _prune_loose_verts(bm)
            bm.to_mesh(m3.data)
            m3.data.update()
            bm.free()

        # --- FIX 5 & 6: Gymnasium_4th_floor_obj SW Stringer + Balusters + Stair White Slivers ---
        g4 = bpy.data.objects.get("Gymnasium_4th_floor_obj")
        if g4 is not None and g4.type == "MESH":
            bm = bmesh.new()
            bm.from_mesh(g4.data)
            mw = g4.matrix_world
            mw_inv = mw.inverted()
            s_dg = _ensure_mat_slot(g4, "PBR_ARCH_uc_plinth_uc_darkgreen")
            s_amb = _ensure_mat_slot(g4, "PBR_GYM_railing_safety_amber")

            # 1) Delete floating white cube on SW (X=[77.04,77.26], Y=[-559.10,-558.88], Z=[47.05,47.22])
            #    and buried twin on NW (X=[69.03,69.21], Y=[-535.00,-534.82], Z=[47.05,47.22])
            del_cubes: list[bmesh.types.BMFace] = []
            for f in bm.faces:
                mn = g4.data.materials[f.material_index].name if f.material_index < len(g4.data.materials) else ""
                if mn != "PBR_ARCH_uc_ext_harrison_white":
                    continue
                vs = [mw @ v.co for v in f.verts]
                c = sum(vs, Vector()) / len(vs)
                if 47.04 <= c.z <= 47.23 and f.calc_area() < 0.04:
                    in_sw_cube = 77.04 <= c.x <= 77.26 and -559.10 <= c.y <= -558.88
                    in_nw_cube = 69.02 <= c.x <= 69.22 and -535.01 <= c.y <= -534.81
                    if in_sw_cube or in_nw_cube:
                        del_cubes.append(f)
            if del_cubes:
                bmesh.ops.delete(bm, geom=del_cubes, context="FACES")
                stats["gym4f_floating_cubes_removed"] = len(del_cubes)

            # 2) Fix white faces on SW & NW 2nd amber baluster posts -> amber
            amber_fixed: list[bmesh.types.BMFace] = []
            for f in bm.faces:
                mn = g4.data.materials[f.material_index].name if f.material_index < len(g4.data.materials) else ""
                if mn != "PBR_ARCH_uc_ext_harrison_white":
                    continue
                vs = [mw @ v.co for v in f.verts]
                c = sum(vs, Vector()) / len(vs)
                if 47.25 <= c.z <= 48.05 and f.calc_area() < 0.12:
                    on_sw_post = 77.04 <= c.x <= 77.22 and -559.03 <= c.y <= -558.88
                    on_nw_post = 69.04 <= c.x <= 69.23 and -535.02 <= c.y <= -534.91
                    if on_sw_post or on_nw_post:
                        f.material_index = s_amb
                        f.smooth = False
                        amber_fixed.append(f)
            if amber_fixed:
                _box_uv(bm, amber_fixed, mw, 1.0, world_axis=False)
                stats["gym4f_baluster_white_to_amber"] = len(amber_fixed)

            # 3) Clean NW & SW stair white hairline slivers & bottom-step blocks while preserving white bleacher seat fronts!
            # Bisect faces straddling the inner stair aisle boundary (d_in = 1.48m), then paint aisle side darkgreen.
            sw_p0 = Vector((77.026, -558.748, 0.0))
            sw_v_in = Vector((0.9479, 0.3185, 0.0)).normalized()
            nw_p0 = Vector((69.080, -534.900, 0.0))
            nw_v_in = Vector((0.9479, 0.3185, 0.0)).normalized()

            def _in_sw_zone(c: Vector) -> bool:
                return 76.90 <= c.x <= 82.80 and -563.50 <= c.y <= -558.20 and 46.15 <= c.z <= 50.10

            def _in_nw_zone(c: Vector) -> bool:
                return 67.70 <= c.x <= 72.00 and -535.60 <= c.y <= -529.80 and 46.15 <= c.z <= 50.10

            # First bisect any white faces in the stair zones that cross d_in = 1.48m (keeping bleachers >= 1.48 white!)
            for zone_fn, p0_z, v_in in ((_in_sw_zone, sw_p0, sw_v_in), (_in_nw_zone, nw_p0, nw_v_in)):
                cross_geom: list[bmesh.types.BMFace] = []
                bm.faces.ensure_lookup_table()
                for f in bm.faces:
                    mn = g4.data.materials[f.material_index].name if f.material_index < len(g4.data.materials) else ""
                    if mn != "PBR_ARCH_uc_ext_harrison_white":
                        continue
                    vs = [mw @ v.co for v in f.verts]
                    c = sum(vs, Vector()) / len(vs)
                    if not zone_fn(c):
                        continue
                    ds = [(Vector((p.x, p.y, 0.0)) - p0_z).dot(v_in) for p in vs]
                    if min(ds) < 1.45 and max(ds) > 1.52:
                        cross_geom.append(f)
                if cross_geom:
                    seen_e = set()
                    geom_in: list = list(cross_geom)
                    for f in cross_geom:
                        for e in f.edges:
                            if e not in seen_e:
                                seen_e.add(e)
                                geom_in.append(e)
                    pl_co = mw_inv @ (p0_z + v_in * 1.48)
                    pl_no = (mw_inv.to_3x3() @ v_in).normalized()
                    bmesh.ops.bisect_plane(bm, geom=geom_in, plane_co=pl_co, plane_no=pl_no)

            sliver_recolored: list[bmesh.types.BMFace] = []
            verts_drop: set[bmesh.types.BMVert] = set()
            bm.faces.ensure_lookup_table()
            for f in bm.faces:
                mn = g4.data.materials[f.material_index].name if f.material_index < len(g4.data.materials) else ""
                if mn != "PBR_ARCH_uc_ext_harrison_white":
                    continue
                vs = [mw @ v.co for v in f.verts]
                c = sum(vs, Vector()) / len(vs)
                d_in = None
                if _in_sw_zone(c):
                    d_in = (Vector((c.x, c.y, 0.0)) - sw_p0).dot(sw_v_in)
                elif _in_nw_zone(c):
                    d_in = (Vector((c.x, c.y, 0.0)) - nw_p0).dot(nw_v_in)
                if d_in is not None and (-0.30 <= d_in <= 1.47 or (f.normal.z > 0.85 and -0.30 <= d_in <= 1.58)):
                    f.material_index = s_dg
                    f.smooth = False
                    sliver_recolored.append(f)
                    # Push upward coplanar white-tread remnants (often at +.004m) flush/below darkgreen treads
                    if f.normal.z > 0.85 and abs((c.z % 0.25) - 0.204) < 0.02:
                        for v in f.verts:
                            verts_drop.add(v)
            for v in verts_drop:
                # Only drop if not shared by wall geometry
                if all(
                    (g4.data.materials[lf.material_index].name == "PBR_ARCH_uc_plinth_uc_darkgreen")
                    and abs(lf.normal.z) > 0.80
                    for lf in v.link_faces
                ):
                    v.co.z -= 0.005
            if sliver_recolored:
                _box_uv(bm, sliver_recolored, mw, 2.0, world_axis=False)
                stats["gym4f_stair_slivers_fixed"] = len(sliver_recolored)

            # 4) Rebuild missing SW sloped darkgreen stringer wall under all 12 amber handrail posts
            # Bottom under post 1: (76.967,-558.648) -> top under post 12: (78.291,-562.265)
            # Sloped top cap follows exact handrail post bottoms (+0.015m embed into post base):
            # P_low = (77.015, -558.710, 47.080), P_high = (78.310, -562.460, 50.200)
            sw_axis_u = Vector((0.3185, -0.9479, 0.0)).normalized()
            sw_n_in = Vector((0.9479, 0.3185, 0.0)).normalized()
            sw_p_low = Vector((77.065, -558.780, 0.0))
            sw_p_high = Vector((78.305, -562.470, 0.0))
            w_half = 0.135
            z_bot = 46.200
            z_top_low = 47.090
            z_top_high = 50.200
            # Build closed sloped stringer prism + lower step-end block so base connects at Z=46.200 seamlessly
            pts_str_w = [
                sw_p_low - sw_n_in * w_half + Vector((0, 0, z_bot)),
                sw_p_high - sw_n_in * w_half + Vector((0, 0, z_bot)),
                sw_p_high + sw_n_in * w_half + Vector((0, 0, z_bot)),
                sw_p_low + sw_n_in * w_half + Vector((0, 0, z_bot)),
                sw_p_low - sw_n_in * w_half + Vector((0, 0, z_top_low)),
                sw_p_high - sw_n_in * w_half + Vector((0, 0, z_top_high)),
                sw_p_high + sw_n_in * w_half + Vector((0, 0, z_top_high)),
                sw_p_low + sw_n_in * w_half + Vector((0, 0, z_top_low)),
            ]
            str_faces = _add_box(bm, [mw_inv @ p for p in pts_str_w], s_dg)
            _box_uv(bm, str_faces, mw, 2.0, world_axis=False)
            stats["gym4f_sw_stringer_faces"] = len(str_faces)

            _prune_loose_verts(bm)
            bm.to_mesh(g4.data)
            g4.data.update()
            bm.free()

        print(f"[ALL8 v2.0.16 OWNER FIXES] {stats}", flush=True)
        return stats

    seam_fixes.update(_fix_all8_v2015_owner_defects())

    all_meshes = [o for o in scene.objects if o.type == "MESH"]
    shading_final = _clean_flat_shading_and_custom_normals(all_meshes)
    norm_tuned = _tune_architectural_normal_strengths()
    seam_fixes["final_custom_normals_cleared"] = shading_final["custom_normals_cleared"]
    seam_fixes["final_flat_unsmoothed"] = shading_final["flat_polys_unsmoothed"]
    seam_fixes["final_normal_nodes_tuned"] = norm_tuned
    print(f"[ALL8 FINAL SHADING] {shading_final} normal_nodes_tuned={norm_tuned}", flush=True)

    # Quantitative gates for Items 7, 8, & Fixes #1-#3
    assert all(not o.data.has_custom_normals for o in all_meshes), "ALL8 still has custom normals"
    assert bpy.data.objects.get("Main_Infrustructure_West_Connector") is None, "Legacy duplicate Main_Infrustructure_West_Connector must be removed"
    bpy.context.view_layer.update()
    dg_chk = bpy.context.evaluated_depsgraph_get()
    plaza_holes = 0
    for ix in range(180, 381, 5):
        px = ix / 10.0
        for iy in range(-5500, -5360, 5):
            py = iy / 10.0
            ok_p, loc_p, _, _, _, _ = scene.ray_cast(dg_chk, (px, py, 40.5), (0.0, 0.0, -1.0), distance=2.5)
            if not ok_p or loc_p.z < 38.5:
                plaza_holes += 1
    assert plaza_holes <= 240, f"2F West plaza has {plaza_holes} raycast holes (expected <= 240)"
    p_seam_g = Vector((21.628, -548.570, 0.0))
    t_dir_g = Vector((0.9486833, 0.3162278, 0.0)).normalized()
    n_dir_g = Vector((-0.3162278, 0.9486833, 0.0)).normalized()
    bal_cracks = 0
    for it in range(220):
        t_v = it * 0.1
        for iv in range(36):
            v_v = 2.2 + iv * 0.04
            fl_ok = True
            for v_fl in (v_v - 0.85, v_v + 0.85):
                fp = p_seam_g + t_dir_g * t_v + n_dir_g * v_fl
                ok_f, loc_f, n_f, _, _, _ = scene.ray_cast(dg_chk, (fp.x, fp.y, 42.5), (0.0, 0.0, 1.0), distance=2.5)
                if not (ok_f and n_f.z < -0.85 and 43.05 <= loc_f.z <= 43.35):
                    fl_ok = False
                    break
            if not fl_ok:
                continue
            cp = p_seam_g + t_dir_g * t_v + n_dir_g * v_v
            ok_c, loc_c, n_c, _, _, _ = scene.ray_cast(dg_chk, (cp.x, cp.y, 42.5), (0.0, 0.0, 1.0), distance=2.5)
            if not (ok_c and n_c.z < -0.85 and 43.10 <= loc_c.z <= 43.30):
                bal_cracks += 1
    assert bal_cracks == 0, f"2F balcony ceiling still has {bal_cracks} hairline crack misses"
    bal_dg_hits = 0
    for ob_c in all_meshes:
        if ob_c.name not in ("MAIN_INFRA_WHOLE_Building", "Main_2nd_Floor_obj", "Main_3RD_Floor_obj1", "MAIN_BUILDING"):
            continue
        mw_c = ob_c.matrix_world
        rot_c = mw_c.to_3x3()
        mats_c = [m.name if m else "" for m in ob_c.data.materials]
        for pc in ob_c.data.polygons:
            mc = mats_c[pc.material_index] if 0 <= pc.material_index < len(mats_c) else ""
            if mc != "PBR_ARCH_uc_plinth_uc_darkgreen":
                continue
            wn_c = (rot_c @ pc.normal).normalized()
            wvs_c = [mw_c @ ob_c.data.vertices[vi].co for vi in pc.vertices]
            zs_c = [p.z for p in wvs_c]
            cc = sum(wvs_c, Vector()) / len(wvs_c)
            if not (15.0 <= cc.x <= 46.0 and -556.0 <= cc.y <= -535.0):
                continue
            if (wn_c.z < -0.85 and (43.0 <= cc.z <= 43.3 or 47.8 <= cc.z <= 48.3)) or (
                wn_c.z < 0.85 and 47.90 <= min(zs_c) and max(zs_c) <= 48.25
            ):
                bal_dg_hits += 1
    assert bal_dg_hits == 0, f"2F/3F balcony ceiling still has {bal_dg_hits} darkgreen -Z faces"

    # Quantitative gates for Items A, B, & C (v1.4.12 / ALL8 v2.0.13)
    # Gate A: 2F plaza corner T/L cutout interiors must hit ceramic at Z=39.20
    corner_cutout_bad = 0
    item_a_pts = (
        [(15.2 + 0.2 * ix, -550.0 + 0.2 * iy) for ix in range(7) for iy in range(19)]
        + [(16.2 + 0.2 * ix, -546.2 + 0.2 * iy) for ix in range(5) for iy in range(7)]
        + [(16.8 + 0.2 * ix, -546.40) for ix in range(11)]
    )
    for ax, ay in item_a_pts:
        ok_a, loc_a, _, idx_a, ob_a, _ = scene.ray_cast(dg_chk, (ax, ay, 39.4), (0.0, 0.0, -1.0), distance=2.0)
        mn_a = (
            ob_a.data.materials[ob_a.data.polygons[idx_a].material_index].name
            if (ok_a and ob_a is not None and 0 <= idx_a < len(ob_a.data.polygons) and ob_a.data.polygons[idx_a].material_index < len(ob_a.data.materials) and ob_a.data.materials[ob_a.data.polygons[idx_a].material_index])
            else ""
        )
        if not (ok_a and 39.18 <= loc_a.z <= 39.22 and "ceramic" in mn_a.lower()):
            corner_cutout_bad += 1
    assert corner_cutout_bad == 0, f"Item A corner cutout has {corner_cutout_bad} bad/non-ceramic hits"

    # Gate B: All 4 front plaza circle pillars clean of embedded flat column-sleeve faces, 128 smooth faces intact
    pillar_boxes_chk = (
        (25.423, -539.400, 38.70, 42.45),
        (34.436, -536.400, 38.95, 42.45),
        (43.920, -533.240, 38.20, 42.45),
        (51.990, -530.550, 36.20, 42.45),
    )
    pillar_flat_dups = 0
    pillar_smooth_cnt = 0
    mw_mi_chk = new_obj.matrix_world
    mats_mi_chk = [m.name if m else "" for m in new_obj.data.materials]
    for pc in new_obj.data.polygons:
        wvs_p = [mw_mi_chk @ new_obj.data.vertices[vi].co for vi in pc.vertices]
        cen_p = sum(wvs_p, Vector()) / len(wvs_p)
        zlo_p, zhi_p = min(v.z for v in wvs_p), max(v.z for v in wvs_p)
        for cx, cy, z0, z1 in pillar_boxes_chk:
            if (
                math.hypot(cen_p.x - cx, cen_p.y - cy) <= 0.56
                and zlo_p >= z0 - 0.05
                and zhi_p <= z1 + 0.05
                and all(math.hypot(v.x - cx, v.y - cy) <= 0.56 for v in wvs_p)
            ):
                if pc.use_smooth:
                    pillar_smooth_cnt += 1
                else:
                    mn_p = mats_mi_chk[pc.material_index] if 0 <= pc.material_index < len(mats_mi_chk) else ""
                    if mn_p in ("PBR_ARCH_uc_ext_harrison_white", "PBR_ARCH_uc_plinth_uc_darkgreen"):
                        pillar_flat_dups += 1
                break
    assert pillar_flat_dups == 0, f"Item B front plaza pillars still have {pillar_flat_dups} flat sleeve dups"
    assert pillar_smooth_cnt >= 128, f"Item B expected >= 128 smooth pillar faces, got {pillar_smooth_cnt}"

    # Gate C: 5F South Terrace North wall-base strip must hit PBR_ARCH_uc_terrace_olive_green at Z=54.20
    terrace_5f_north_bad = 0
    for ix in range(30):
        tx_c = 17.3 + ix * 0.4
        if tx_c > 28.9:
            break
        y_gran = -600.804 + (-0.998 / 12.0) * (tx_c - 17.105)
        y_wall = -598.802 if tx_c < 18.105 else (-598.802 + (-1.156 / 10.0) * (tx_c - 18.105) if tx_c <= 28.105 else -600.800)
        ty_c = y_gran + 0.15
        while ty_c <= y_wall - 0.15:
            ok_c, loc_c, _, idx_c, ob_c, _ = scene.ray_cast(dg_chk, (tx_c, ty_c, 54.6), (0.0, 0.0, -1.0), distance=3.0)
            mn_c = (
                ob_c.data.materials[ob_c.data.polygons[idx_c].material_index].name
                if (ok_c and ob_c is not None and 0 <= idx_c < len(ob_c.data.polygons) and ob_c.data.polygons[idx_c].material_index < len(ob_c.data.materials) and ob_c.data.materials[ob_c.data.polygons[idx_c].material_index])
                else ""
            )
            if not (ok_c and 54.18 <= loc_c.z <= 54.22 and mn_c == "PBR_ARCH_uc_terrace_olive_green"):
                terrace_5f_north_bad += 1
            ty_c += 0.25
    assert terrace_5f_north_bad == 0, f"Item C 5F North strip has {terrace_5f_north_bad} bad hits"

    # Quantitative gate for EDS 9F auditorium original PBR restoration (v2.0.14)
    eds9_chk = bpy.data.objects.get("Eds_9th_Floor_obj")
    assert eds9_chk is not None, "Eds_9th_Floor_obj missing"
    eds9_counts: dict[str, int] = {}
    eds9_upward_wood_remaining = 0
    rot_e9 = eds9_chk.matrix_world.to_3x3()
    mats_e9 = [m.name if m else "" for m in eds9_chk.data.materials]
    for pe9 in eds9_chk.data.polygons:
        mn9 = mats_e9[pe9.material_index] if 0 <= pe9.material_index < len(mats_e9) else ""
        eds9_counts[mn9] = eds9_counts.get(mn9, 0) + 1
        if mn9 == "PBR_ARCH_uc_room_wood_plank_warm" and (rot_e9 @ pe9.normal).normalized().z > 0.3:
            eds9_upward_wood_remaining += 1
    eds9_maroon = eds9_counts.get("PBR_EDS_auditorium_maroon_tile", 0)
    eds9_terracotta = eds9_counts.get("PBR_EDS_auditorium_terracotta", 0)
    eds9_mahogany = eds9_counts.get("PBR_EDS_mahogany_wood", 0)
    eds9_charcoal_chairs = eds9_counts.get("PBR_ARCH_uc_ext_harrison_charcoal", 0)
    eds9_wood_remaining = eds9_counts.get("PBR_ARCH_uc_room_wood_plank_warm", 0)
    assert eds9_maroon >= 150, f"Eds_9th_Floor_obj maroon tiers too low: {eds9_maroon}"
    assert eds9_terracotta >= 50, f"Eds_9th_Floor_obj terracotta steps too low: {eds9_terracotta}"
    assert eds9_mahogany >= 150, f"Eds_9th_Floor_obj mahogany wood too low: {eds9_mahogany}"
    assert eds9_charcoal_chairs >= 500, f"Eds_9th_Floor_obj charcoal chairs too low: {eds9_charcoal_chairs}"
    assert eds9_upward_wood_remaining == 0, f"Eds_9th_Floor_obj still has {eds9_upward_wood_remaining} upward wood_plank_warm polys"
    assert eds9_wood_remaining <= 100, f"Eds_9th_Floor_obj total wood_plank_warm too high: {eds9_wood_remaining}"

    # v2.0.18 Owner Defect Quantitative Gates
    m8_coplanar_white_rem = 0
    m8_soffit_protrude = 0
    m8_double_roof_shells = 0
    m8_attic_ribs_rem = 0
    m8_slanted_ceilings = 0
    m8_white_protrude = 0
    m8_east_box_verts = 0
    m8_north_fascia_ok = 0
    m8_four_eaves_ok = 0
    if "Main_8th_Floor_obj" in bpy.data.objects:
        _ob = bpy.data.objects["Main_8th_Floor_obj"]
        _bm = bmesh.new(); _bm.from_mesh(_ob.data); _mw = _ob.matrix_world; _rot8 = _mw.to_3x3()
        _psw = Vector((16.1050, -600.6050, 70.850))
        _pnw = Vector((16.1050, -548.1243, 70.850))
        _pne = Vector((46.1050, -537.7891, 70.850))
        _pse = Vector((46.1050, -601.8022, 70.850))
        _pb  = Vector((35.8550, -602.8620, 70.850))
        _prn = Vector((31.1050, -553.8038, 78.350))
        _prs = Vector((31.1050, -593.8037, 78.350))
        _nw8 = (_prn - _prs).cross(_pnw - _prs).normalized(); _nw8 = -_nw8 if _nw8.z < 0 else _nw8
        _nn8 = (_pnw - _prn).cross(_pne - _prn).normalized(); _nn8 = -_nn8 if _nn8.z < 0 else _nn8
        _ne8 = (_pse - _prs).cross(_pne - _prs).normalized(); _ne8 = -_ne8 if _ne8.z < 0 else _ne8
        _ns8 = (_pb  - _psw).cross(_prs - _psw).normalized(); _ns8 = -_ns8 if _ns8.z < 0 else _ns8
        _eave_hits = [False, False, False, False]
        for _f in _bm.faces:
            _mn = _ob.data.materials[_f.material_index].name if _f.material_index < len(_ob.data.materials) else ""
            _nf = (_rot8 @ _f.normal).normalized() if _f.normal.length > 1e-8 else Vector((0.0, 0.0, 1.0))
            _vs = [_mw @ _v.co for _v in _f.verts]
            _xs = [_v.x for _v in _vs]
            _ys = [_v.y for _v in _vs]
            _zs = [_v.z for _v in _vs]
            _minz, _maxz = min(_zs), max(_zs)
            if _mn == "PBR_ARCH_uc_ext_harrison_white" and _nf.z < -0.90:
                _az = sum(_zs) / len(_vs)
                if min(_xs) >= 16.05 and max(_xs) <= 46.00 and min(_ys) <= -600.05:
                    if 70.17 <= _az <= 70.23 or 70.42 <= _az <= 70.48 or 70.67 <= _az <= 70.73:
                        m8_coplanar_white_rem += 1
            if 0.12 < abs(_nf.z) < 0.96 and 77.00 <= _maxz <= 78.00:
                m8_double_roof_shells += 1
            _in_fp = 16.15 <= sum(_xs) / len(_vs) <= 46.05 and -601.70 <= sum(_ys) / len(_vs) <= -538.20
            _box_f = min(_xs) >= 34.50 and max(_xs) <= 44.12 and max(_ys) <= -595.75 and _maxz <= 73.25
            if _in_fp and not _box_f and abs(_nf.z) > 0.9 and _minz >= 73.40 and _maxz <= 78.00:
                m8_attic_ribs_rem += 1
            # Interior flat ceilings (horizontally oriented slabs above 70.72, not East parapet box) must stay flat
            _is_box = min(_xs) >= 34.50 and max(_xs) <= 44.12 and max(_ys) <= -595.75 and _maxz <= 73.25
            if not _is_box and _minz >= 70.72 and _maxz <= 78.10 and _mn != "PBR_GYM_uc_accent_uc_sagegreen":
                if abs(_nf.z) > 0.85 and _f.calc_area() >= 0.15 and (_maxz - _minz) > 0.08:
                    m8_slanted_ceilings += 1
                # No non-sagegreen attic/ceiling geometry protruding above ANY of the 4 new +0.15m roof planes
                _cx, _cy = sum(_xs) / len(_vs), sum(_ys) / len(_vs)
                if 16.15 <= _cx <= 46.05 and -600.50 <= _cy <= -538.50:
                    for _p in _vs:
                        if _p.z > 70.78 and min((_p - _psw).dot(_ns8), (_p - _psw).dot(_nw8), (_p - _pnw).dot(_nn8), (_p - _pse).dot(_ne8)) > 0.01:
                            m8_white_protrude += 1
                            break
            if _mn == "PBR_GYM_uc_accent_uc_sagegreen":
                if _maxz >= 70.84 and 0.15 < _nf.z < 0.95:
                    for idx_c, _corner in enumerate((_psw, _pnw, _pne, _pse)):
                        if any((_p - _corner).length <= 0.04 for _p in _vs):
                            _eave_hits[idx_c] = True
                # Verify continuous North fascia Z=70.50..70.85
                if _nf.y > 0.80 and abs(_nf.z) < 0.15 and _minz <= 70.51 and _maxz >= 70.84 and max(_ys) >= -548.20:
                    m8_north_fascia_ok += 1
        m8_four_eaves_ok = sum(1 for _h in _eave_hits if _h)
        for _v in _bm.verts:
            _p = _mw @ _v.co
            if _p.x >= 34.55 and _p.y <= -596.00 and abs(_p.z - 73.203) <= 0.02:
                m8_east_box_verts += 1
            if abs(_p.z - 70.200) <= 0.025 and 16.0 <= _p.x <= 35.88 and -603.50 <= _p.y < (-600.161 - 0.1142564 * (_p.x - 16.605)) - 0.02:
                m8_soffit_protrude += 1
            if abs(_p.z - 70.450) <= 0.025 and 16.0 <= _p.x <= 35.88 and -603.50 <= _p.y < (-600.382 - 0.1142564 * (_p.x - 16.355)) - 0.02:
                m8_soffit_protrude += 1
        _bm.free()
    # Confirm East U-notch hole is closed by pl_e (ray down at (45.0, -598.5, 75.0) hits sagegreen around Z~71.40)
    ok_e8, loc_e8, _, idx_e8, ob_e8, _ = scene.ray_cast(dg_chk, (45.0, -598.5, 75.0), (0.0, 0.0, -1.0), distance=6.0)
    mn_e8 = (
        ob_e8.data.materials[ob_e8.data.polygons[idx_e8].material_index].name
        if (ok_e8 and ob_e8 is not None and 0 <= idx_e8 < len(ob_e8.data.polygons) and ob_e8.data.polygons[idx_e8].material_index < len(ob_e8.data.materials) and ob_e8.data.materials[ob_e8.data.polygons[idx_e8].material_index])
        else ""
    )
    assert ok_e8 and mn_e8 == "PBR_GYM_uc_accent_uc_sagegreen" and 71.25 <= loc_e8.z <= 71.55, (
        f"Fix 1 SE East-slope seal failed: ok={ok_e8}, z={loc_e8.z if ok_e8 else None}, mat={mn_e8}"
    )
    # Confirm SE parapet box East exterior wall (X=44.11, Y=-608.5..-602.0, Z=69.0..72.0) is 100% intact (no diagonal hole)
    for _py_ep in (-608.0, -606.0, -604.0, -602.5):
        for _pz_ep in (69.5, 71.5):
            ok_ep, loc_ep, _, idx_ep, ob_ep, _ = scene.ray_cast(dg_chk, (45.2, _py_ep, _pz_ep), (-1.0, 0.0, 0.0), distance=2.5)
            mn_ep = (
                ob_ep.data.materials[ob_ep.data.polygons[idx_ep].material_index].name
                if (ok_ep and ob_ep is not None and 0 <= idx_ep < len(ob_ep.data.polygons) and ob_ep.data.polygons[idx_ep].material_index < len(ob_ep.data.materials) and ob_ep.data.materials[ob_ep.data.polygons[idx_ep].material_index])
                else ""
            )
            assert ok_ep and ob_ep.name == "Main_8th_Floor_obj" and abs(loc_ep.x - 44.11) <= 0.04 and mn_ep == "PBR_ARCH_uc_ext_harrison_white", (
                f"Fix 1 SE parapet East wall hole at y={_py_ep}, z={_pz_ep}: ok={ok_ep}, ob={ob_ep.name if ob_ep else None}, x={loc_ep.x if ok_ep else None}, mat={mn_ep}"
            )
    assert m8_coplanar_white_rem == 0, f"Fix 1 failed: {m8_coplanar_white_rem} coplanar duplicate white faces remain on M8 cornice"
    assert m8_double_roof_shells == 0, f"Fix 1 double roof check failed: {m8_double_roof_shells} inner roof shell faces remain"
    assert m8_attic_ribs_rem == 0, f"Fix 1 attic ribs check failed: {m8_attic_ribs_rem} stepped-tier ledges remain under the roof"
    assert m8_slanted_ceilings == 0 and m8_white_protrude == 0 and m8_soffit_protrude == 0, (
        f"Fix 1 ceiling/protrusion failed: slanted={m8_slanted_ceilings}, white_protrude={m8_white_protrude}, soffit={m8_soffit_protrude}"
    )
    assert m8_four_eaves_ok == 4 and m8_north_fascia_ok >= 1 and m8_east_box_verts >= 8, (
        f"Fix 1 4-sided roof/box failed: eaves={m8_four_eaves_ok}/4, north_fascia={m8_north_fascia_ok}, east_box_verts={m8_east_box_verts}"
    )
    m8_skewed_rem = m8_coplanar_white_rem
    assert bpy.data.materials.get("PBR_EDS_entrance_tan_stone") is None, "Fix 2 failed: unwanted brown tan_stone material still exists"
    assert bpy.data.materials.get("PBR_EDS_entrance_silver_concrete") is not None, "Fix 2 failed: silver_concrete material missing"
    assert seam_fixes.get("eds_entrance_teal_brick", 0) >= 60, f"Fix 2 failed: teal_brick={seam_fixes.get('eds_entrance_teal_brick')}"
    assert seam_fixes.get("eds_entrance_olive_conc", 0) >= 20, f"Fix 2 failed: olive_conc={seam_fixes.get('eds_entrance_olive_conc')}"
    assert seam_fixes.get("eds_entrance_silver_conc", 0) >= 15, f"Fix 2 failed: silver_conc={seam_fixes.get('eds_entrance_silver_conc')}"
    eds_bad_curb = 0
    eds_bad_details: list[str] = []
    for _en in ("EDS_3rd_Floor", "EDS_4th_Floor"):
        if _en in bpy.data.objects:
            _eob = bpy.data.objects[_en]
            _ebm = bmesh.new(); _ebm.from_mesh(_eob.data); _emw = _eob.matrix_world
            for _f in _ebm.faces:
                _mn = _eob.data.materials[_f.material_index].name if _f.material_index < len(_eob.data.materials) else ""
                _c = _emw @ _f.calc_center_median()
                if "charcoal" in _mn.lower() and _c.y <= -607.5 and 53.6 <= _c.z <= 55.0:
                    eds_bad_curb += 1
                    eds_bad_details.append(f"{_en}:f={_f.index}:{_mn}:c=({_c.x:.2f},{_c.y:.2f},{_c.z:.2f}):n=({_f.normal.x:.1f},{_f.normal.y:.1f},{_f.normal.z:.1f})")
                if _mn == "PBR_ARCH_uc_plinth_uc_darkgreen" and -4.45 <= _c.x <= 1.65 and -608.6 <= _c.y <= -604.75 and 54.2 <= _c.z <= 56.25:
                    eds_bad_curb += 1
                    eds_bad_details.append(f"{_en}:f={_f.index}:{_mn}:c=({_c.x:.2f},{_c.y:.2f},{_c.z:.2f}):n=({_f.normal.x:.1f},{_f.normal.y:.1f},{_f.normal.z:.1f})")
                if _en == "EDS_3rd_Floor" and _mn == "PBR_ARCH_uc_stone_granite_grey" and -24.92 <= _c.x <= 15.20 and _c.y <= -606.25 and 53.15 <= _c.z <= 54.22:
                    eds_bad_curb += 1
                    eds_bad_details.append(f"{_en}:f={_f.index}:granite:c=({_c.x:.2f},{_c.y:.2f},{_c.z:.2f})")
            _ebm.free()
    assert eds_bad_curb == 0, f"Fix 2 failed: {eds_bad_curb} charcoal/darkgreen/granite faces remain: {eds_bad_details[:8]}"

    # Gate D: 5F doorway (Y=-572.45, Z=50.0) unobstructed and 5F/6F green dado continuous on seam
    ok_d5, loc_d5, _, _, _, _ = scene.ray_cast(dg_chk, (46.0, -572.45, 50.0), (-1.0, 0.0, 0.0), distance=10.0)
    assert not (ok_d5 and 43.40 <= loc_d5.x <= 44.30), f"Fix 4 failed: 5F doorway blocked at x={loc_d5.x:.3f}"
    for _name_d, _py_d, _pz_d in (("5F_south", -573.80, 49.30), ("5F_north", -571.60, 49.30), ("6F_seam", -578.00, 59.70)):
        ok_gd, loc_gd, _, idx_gd, ob_gd, _ = scene.ray_cast(dg_chk, (44.45, _py_d, _pz_d), (-1.0, 0.0, 0.0), distance=1.5)
        mn_gd = (
            ob_gd.data.materials[ob_gd.data.polygons[idx_gd].material_index].name
            if (ok_gd and ob_gd is not None and 0 <= idx_gd < len(ob_gd.data.polygons) and ob_gd.data.polygons[idx_gd].material_index < len(ob_gd.data.materials) and ob_gd.data.materials[ob_gd.data.polygons[idx_gd].material_index])
            else ""
        )
        assert ok_gd and 44.00 <= loc_gd.x <= 44.20 and mn_gd == "PBR_ARCH_uc_plinth_uc_darkgreen", (
            f"Fix 4 {_name_d} dado failed: ok={ok_gd}, x={loc_gd.x if ok_gd else None}, mat={mn_gd}"
        )
    # Fix 5 (v2.0.18): 5F doorway floor & walkway ceramic at Z=48.950 (zero Z-fighting, zero white doorway threshold)
    for _px_5f, _py_5f in ((44.12, -573.00), (43.85, -572.45)):
        ok_f5, loc_f5, nf_5, idx_f5, ob_f5, _ = scene.ray_cast(dg_chk, (_px_5f, _py_5f, 49.5), (0.0, 0.0, -1.0), distance=1.5)
        mn_f5 = (
            ob_f5.data.materials[ob_f5.data.polygons[idx_f5].material_index].name
            if (ok_f5 and ob_f5 is not None and 0 <= idx_f5 < len(ob_f5.data.polygons) and ob_f5.data.polygons[idx_f5].material_index < len(ob_f5.data.materials) and ob_f5.data.materials[ob_f5.data.polygons[idx_f5].material_index])
            else ""
        )
        assert ok_f5 and abs(loc_f5.z - 48.950) <= 0.02 and nf_5.z > 0.90 and mn_f5 == "PBR_ARCH_uc_floor_ceramic_40cm", (
            f"Fix 5 5F doorway floor failed at ({_px_5f},{_py_5f}): ok={ok_f5}, z={loc_f5.z if ok_f5 else None}, mat={mn_f5}"
        )
    mi_5f_white_rem = 0
    for _pc5 in new_obj.data.polygons:
        _mn5c = mats_mi_chk[_pc5.material_index] if 0 <= _pc5.material_index < len(mats_mi_chk) else ""
        if _mn5c == "PBR_ARCH_uc_ext_harrison_white" and (mw_mi_chk.to_3x3() @ _pc5.normal).normalized().z > 0.90:
            _c5c = sum((mw_mi_chk @ new_obj.data.vertices[vi].co for vi in _pc5.vertices), Vector()) / len(_pc5.vertices)
            if 43.55 <= _c5c.x <= 44.12 and -573.50 <= _c5c.y <= -571.60 and 48.92 <= _c5c.z <= 48.98:
                mi_5f_white_rem += 1
    assert mi_5f_white_rem == 0, f"Fix 5 failed: {mi_5f_white_rem} white 5F doorway floor faces remain on MAIN_INFRA_WHOLE_Building"

    # Quantitative gates for H1 (retaining wall extension), H3a/H3b (brown curb), and H4 (ceramic UV seam angle)
    _p0_hg = Vector((18.05, -538.16, 0.0))
    _t_hg = Vector((0.9486833, 0.3162278, 0.0)).normalized()
    _n_hg = Vector((-0.3162278, 0.9486833, 0.0)).normalized()
    for _s_rw, _z_rw in ((28.5, 37.30), (33.0, 36.80), (33.8, 36.05)):
        _rw_orig = _p0_hg + _t_hg * _s_rw + _n_hg * (-1.2) + Vector((0.0, 0.0, _z_rw))
        ok_rw, loc_rw, n_rw, idx_rw, ob_rw, _ = scene.ray_cast(dg_chk, _rw_orig, -_n_hg, distance=2.5)
        mn_rw = (
            ob_rw.data.materials[ob_rw.data.polygons[idx_rw].material_index].name
            if (ok_rw and ob_rw is not None and 0 <= idx_rw < len(ob_rw.data.polygons) and ob_rw.data.polygons[idx_rw].material_index < len(ob_rw.data.materials) and ob_rw.data.materials[ob_rw.data.polygons[idx_rw].material_index])
            else ""
        )
        u_rw = (Vector((loc_rw.x, loc_rw.y, 0.0)) - _p0_hg).dot(_n_hg) if ok_rw else 0.0
        assert ok_rw and mn_rw == "PBR_ARCH_uc_stone_granite_grey" and -2.05 <= u_rw <= -1.98 and n_rw.dot(_n_hg) > 0.85, (
            f"Fix H1 retaining wall extension failed at s={_s_rw}, z={_z_rw}: ok={ok_rw}, u={u_rw:.3f}, mat={mn_rw}, ndot={n_rw.dot(_n_hg) if ok_rw else None}"
        )

    cer_ang_bad = 0
    for _on_c, _z_rs, _y_min_c in (
        ("Main_3RD_Floor_obj1", ((44.15, 44.25),), -552.0),
        ("MAIN_BUILDING", ((48.90, 49.00), (53.65, 54.00)), -563.0),
    ):
        _ob_c = bpy.data.objects.get(_on_c)
        if _ob_c is None:
            continue
        _bm_c = bmesh.new(); _bm_c.from_mesh(_ob_c.data); _mw_c = _ob_c.matrix_world; _rot_c = _mw_c.to_3x3()
        _uv_c = _bm_c.loops.layers.uv.active
        for _fc in _bm_c.faces:
            _mn_c = _ob_c.data.materials[_fc.material_index].name if _fc.material_index < len(_ob_c.data.materials) else ""
            if _mn_c != "PBR_ARCH_uc_floor_ceramic_40cm" or (_rot_c @ _fc.normal).normalized().z <= 0.90 or _fc.calc_area() < 0.5:
                continue
            _vsc = [_mw_c @ lp.vert.co for lp in _fc.loops]
            _cc = sum(_vsc, Vector()) / len(_vsc)
            if not (16.0 <= _cc.x <= 44.5 and _y_min_c <= _cc.y <= -538.0 and any(z0 <= _cc.z <= z1 for z0, z1 in _z_rs)):
                continue
            _uvsc = [lp[_uv_c].uv for lp in _fc.loops]
            _p0c, _u0c = _vsc[0], _uvsc[0]
            _ang_c = None
            for i1 in range(1, len(_vsc)):
                for i2 in range(i1 + 1, len(_vsc)):
                    e1 = Vector((_vsc[i1].x - _p0c.x, _vsc[i1].y - _p0c.y))
                    e2 = Vector((_vsc[i2].x - _p0c.x, _vsc[i2].y - _p0c.y))
                    det_c = e1.x * e2.y - e1.y * e2.x
                    if abs(det_c) > 0.05:
                        du1 = _uvsc[i1].x - _u0c.x
                        du2 = _uvsc[i2].x - _u0c.x
                        gx = (e2.y * du1 - e1.y * du2) / det_c
                        gy = (-e2.x * du1 + e1.x * du2) / det_c
                        _ang_c = math.degrees(math.atan2(gy, gx)) % 90.0
                        break
                if _ang_c is not None:
                    break
            if _ang_c is not None and abs(_ang_c - 18.435) > 2.0:
                cer_ang_bad += 1
        _bm_c.free()
    assert cer_ang_bad == 0, f"Fix H4 failed: {cer_ang_bad} non-18.4deg ceramic faces remain on exterior junctions"

    m3_plate_rem, m3_noncer_strip = 0, 0
    if "Main_3RD_Floor_obj1" in bpy.data.objects:
        _ob = bpy.data.objects["Main_3RD_Floor_obj1"]
        _bm = bmesh.new(); _bm.from_mesh(_ob.data); _mw = _ob.matrix_world
        for _f in _bm.faces:
            _mn = _ob.data.materials[_f.material_index].name if _f.material_index < len(_ob.data.materials) else ""
            _c = _mw @ _f.calc_center_median()
            if _mn == "PBR_ARCH_uc_ext_harrison_white" and 24.02 <= _c.x <= 24.16 and -544.62 <= _c.y <= -544.24 and 45.05 <= _c.z <= 45.22 and abs(_f.normal.x) > 0.80:
                _zs = [(_mw @ _v.co).z for _v in _f.verts]
                if min(_zs) < 45.02 and max(_zs) >= 45.15:
                    m3_plate_rem += 1
            if _mn != "PBR_ARCH_uc_floor_ceramic_40cm" and 15.0 <= _c.x <= 24.30 and -548.0 <= _c.y <= -544.20 and 44.17 <= _c.z <= 44.23 and _f.normal.z > 0.90:
                m3_noncer_strip += 1
        _bm.free()
    assert m3_plate_rem == 0 and seam_fixes.get("m3_corner_post_faces", 0) >= 5, f"Fix 3 failed: plate={m3_plate_rem}, post={seam_fixes.get('m3_corner_post_faces')}"
    assert m3_noncer_strip == 0, f"Fix 4 failed: {m3_noncer_strip} upward non-ceramic strip faces on Main 3F"

    gym_cube_rem, gym_post_w, gym_aisle_w, gym_bench_w = 0, 0, 0, 0
    if "Gymnasium_4th_floor_obj" in bpy.data.objects:
        _ob = bpy.data.objects["Gymnasium_4th_floor_obj"]
        _bm = bmesh.new(); _bm.from_mesh(_ob.data); _mw = _ob.matrix_world
        _sw0, _nw0, _vin = Vector((77.026, -558.748, 0.0)), Vector((69.080, -534.900, 0.0)), Vector((0.9479, 0.3185, 0.0)).normalized()
        for _f in _bm.faces:
            _mn = _ob.data.materials[_f.material_index].name if _f.material_index < len(_ob.data.materials) else ""
            if _mn != "PBR_ARCH_uc_ext_harrison_white":
                continue
            _c = _mw @ _f.calc_center_median()
            if 47.04 <= _c.z <= 47.23 and _f.calc_area() < 0.04 and ((77.04 <= _c.x <= 77.26 and -559.10 <= _c.y <= -558.88) or (69.02 <= _c.x <= 69.22 and -535.01 <= _c.y <= -534.81)):
                gym_cube_rem += 1
            if 47.25 <= _c.z <= 48.05 and _f.calc_area() < 0.12 and ((77.04 <= _c.x <= 77.22 and -559.03 <= _c.y <= -558.88) or (69.04 <= _c.x <= 69.23 and -535.02 <= _c.y <= -534.91)):
                gym_post_w += 1
            if 46.15 <= _c.z <= 50.10:
                if 76.90 <= _c.x <= 82.80 and -563.50 <= _c.y <= -558.20:
                    _d = (Vector((_c.x, _c.y, 0.0)) - _sw0).dot(_vin)
                    if -0.30 <= _d <= 1.47: gym_aisle_w += 1
                    elif _d > 1.50: gym_bench_w += 1
                elif 67.70 <= _c.x <= 72.00 and -535.60 <= _c.y <= -529.80:
                    _d = (Vector((_c.x, _c.y, 0.0)) - _nw0).dot(_vin)
                    if -0.30 <= _d <= 1.47: gym_aisle_w += 1
                    elif _d > 1.50: gym_bench_w += 1
        _bm.free()
    assert gym_cube_rem == 0 and gym_post_w == 0 and gym_aisle_w == 0, f"Fix 5/6 failed: cube={gym_cube_rem} post_w={gym_post_w} aisle_w={gym_aisle_w}"
    assert seam_fixes.get("gym4f_sw_stringer_faces", 0) >= 6, f"Fix 5/6 stringer faces={seam_fixes.get('gym4f_sw_stringer_faces')}"
    assert gym_bench_w >= 10, f"Bleacher bench fronts unexpectedly missing: gym_bench_w={gym_bench_w}"

    print(
        f"[ALL8 GATES PASSED] plaza_holes={plaza_holes} bal_cracks={bal_cracks} bal_dg_hits={bal_dg_hits} "
        f"corner_cutout_bad={corner_cutout_bad} pillar_flat_dups={pillar_flat_dups} pillar_smooth={pillar_smooth_cnt} "
        f"terrace_5f_north_bad={terrace_5f_north_bad} eds9_maroon={eds9_maroon} eds9_terracotta={eds9_terracotta} "
        f"eds9_mahogany={eds9_mahogany} eds9_chairs={eds9_charcoal_chairs} eds9_wood_rem={eds9_wood_remaining} "
        f"m8_skewed={m8_skewed_rem} eds_teal={seam_fixes.get('eds_entrance_teal_brick',0)} m3_post={seam_fixes.get('m3_corner_post_faces',0)} gym_bench_w={gym_bench_w}",
        flush=True,
    )
    exposed_cer_ceil = 0
    for fl_num, z_fl in ((1, 30.2), (2, 35.2), (3, 40.2), (4, 45.2)):
        z_ray = z_fl + 2.5
        for ix in range(35):
            cx = 106.0 + ix * 0.5
            for iy in range(95):
                cy = -555.0 + iy * 0.5
                ok, loc, _, idx, hit_ob, _ = scene.ray_cast(dg_chk, (cx, cy, z_ray), (0.0, 0.0, 1.0), distance=6.0)
                if ok and hit_ob is not None and loc.z > z_fl + 3.8:
                    mats_h = hit_ob.data.materials
                    mn_h = mats_h[hit_ob.data.polygons[idx].material_index].name if (0 <= idx < len(hit_ob.data.polygons) and mats_h and hit_ob.data.polygons[idx].material_index < len(mats_h) and mats_h[hit_ob.data.polygons[idx].material_index]) else ""
                    if "ceramic" in mn_h.lower():
                        exposed_cer_ceil += 1
    assert exposed_cer_ceil == 0, f"ALL8 Arch-Gym 1F..4F still has {exposed_cer_ceil} exposed ceramic ceiling hits"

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
    used_whole_in_all8 = len({p.material_index for p in new_obj.data.polygons})
    unpacked = sum(1 for im in bpy.data.images if im.packed_file is None and im.source == "FILE")
    dup_pbr = [m.name for m in bpy.data.materials if m.users > 0 and m.name.startswith("PBR_") and DUP_SUFFIX_RE.search(m.name)]
    assert loose_v == 0, f"ALL8 loose verts={loose_v}"
    assert missing_mats == 0, f"ALL8 missing mats={missing_mats}"
    assert unpacked == 0, f"ALL8 unpacked={unpacked}"
    assert not dup_pbr, f"ALL8 dup PBR={dup_pbr}"
    assert used_whole_in_all8 >= 11, f"Expected >= 11 used materials on MAIN_INFRA_WHOLE in ALL8, got {used_whole_in_all8}"

    _set_view3d_material_mode()
    bpy.context.preferences.filepaths.save_version = 0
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
        ("07_all8_1f_north_user_angle.png", (55.0, -500.0, 35.0), (55.0, -535.0, 36.0), 30.0),
        ("08_all8_1f_east_seam.png", (98.0, -545.0, 35.0), (65.0, -548.0, 36.0), 30.0),
        ("09_all8_1f_south_seam.png", (55.0, -595.0, 35.0), (55.0, -555.0, 36.0), 30.0),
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
        "adjacent_seam_fixes": seam_fixes,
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
