"""Extract MAIN_INFRA or PE from Baseline v1.0.0, remap all raw Minecraft slots to ARCHI/GYM-matched PBR,
run V2 error handlers sequentially, save clean .blend (lights=0 world=0), and render balanced Baguio daylight QA views."""
from __future__ import annotations

import math
import pathlib
import re
import sys
from collections import defaultdict

import bmesh
import bpy
from mathutils import Matrix, Vector

THIS_DIR = pathlib.Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from h02_clean_flat_walls_and_tetris_seams import count_sharp_edges  # noqa: E402
from h04_local_uvs_and_solid_colors import (  # noqa: E402
    apply_local_metric_box_uvs,
    load_uc_tile_sizes,
    sync_materials_and_colorspaces,
)
from h05_fix_floor_slab_pokethrough import _floor_num, _floor_tier, _pip2d, _shrink_samples  # noqa: E402
from run_v2_handlers import (  # noqa: E402
    filter_target_objects,
    load_building_profile,
    parse_args,
    run_building_handler_chain,
    signed_poly_area_m2,
    world_bbox,
)

BASELINE_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Campus-Buildings-Only-IndoorNav-v1.0.0-Baseline-20261207.blend"
)
NOSIDEWALK_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Game-Current-NoSidewalk-Buildings-20261118.blend"
)
MERGED_V3_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Game-Merged-Buildings-Sidewalk-v3-20261119.blend"
)
MAIN_INFRA_ENGINEV2_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\BUILDINGS\MAIN_INFRA_EngineV2.blend"
)
INDOORNAV_V21_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Campus-Buildings-Only-IndoorNav-v2.1.0-20261207.blend"
)
ARCHI_V23_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Architecture-Only-BaselineV1-PatchedClean-PBR-v2.3.0-20261208.blend"
)
GYM_V10_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Gymnasium-Only-BaselineV1-CleanPBR-v1.0.0-20261208.blend"
)

ARCHI_MAT_NAMES = [
    "PBR_ARCH_uc_floor_ceramic_40cm",
    "PBR_ARCH_uc_ceiling_6f_cove_drywall",
    "PBR_ARCH_uc_ext_harrison_white",
    "PBR_ARCH_uc_plinth_uc_darkgreen",
    "PBR_ARCH_uc_ext_harrison_charcoal",
    "PBR_ARCH_uc_metal_anodized_dark",
    "PBR_ARCH_uc_stone_granite_grey",
    "PBR_ARCH_uc_room_wood_plank_warm",
    "PBR_ARCH_glass_architectural_clear",
]

GYM_EXTRA_MAT_NAMES = [
    "PBR_GYM_uc_accent_uc_sagegreen",
    "PBR_GYM_steel_truss_darkgreen",
    "PBR_GYM_railing_safety_amber",
]

DUP_SUFFIX_RE = re.compile(r"\.\d{3}$")

MAIN_INFRA_ZBANDS = [
    ("1F_B1 [30.0-36.5m]", -1e9, 36.5),
    ("2F [36.5-41.5m]", 36.5, 41.5),
    ("3F [41.5-46.5m]", 41.5, 46.5),
    ("4F [46.5-51.5m]", 46.5, 51.5),
    ("5F [51.5-56.5m]", 51.5, 56.5),
    ("6F_Roof [>=56.5m]", 56.5, 1e9),
]


def _append_campus_pbr_materials() -> dict[str, bpy.types.Material]:
    mats: dict[str, bpy.types.Material] = {}
    for blend_path, names in (
        (ARCHI_V23_BLEND, ARCHI_MAT_NAMES),
        (GYM_V10_BLEND, GYM_EXTRA_MAT_NAMES),
    ):
        with bpy.data.libraries.load(str(blend_path), link=False) as (df, dt):
            dt.materials = [m for m in names if m in df.materials]
        for name in names:
            mat = bpy.data.materials.get(name)
            assert mat is not None, f"Failed to append {name} from {blend_path}"
            mats[name] = mat
    return mats


def _slot_source_key(mat: bpy.types.Material | None) -> tuple[str, str]:
    if mat is None:
        return "SOLID", "#f3f3f3"
    if mat.node_tree:
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf and bsdf.inputs.get("Base Color"):
            bc = bsdf.inputs["Base Color"]
            if bc.is_linked:
                nd = bc.links[0].from_node
                if nd.type == "TEX_IMAGE" and nd.image is not None:
                    return "IMG", nd.image.name
            c = bc.default_value
            hx = (
                f"#{int(min(255, (max(0.0, c[0]) ** (1.0 / 2.2)) * 255)):02x}"
                f"{int(min(255, (max(0.0, c[1]) ** (1.0 / 2.2)) * 255)):02x}"
                f"{int(min(255, (max(0.0, c[2]) ** (1.0 / 2.2)) * 255)):02x}"
            )
            return "SOLID", hx
    c = mat.diffuse_color
    return "SOLID", f"#{int(c[0] * 255):02x}{int(c[1] * 255):02x}{int(c[2] * 255):02x}"


def _classify_slot_or_split(mat: bpy.types.Material | None) -> tuple[str, bool]:
    """Return (target_pbr_name, split_by_normal). Falls back only on warning."""
    if mat and ("ambientcg_concrete" in mat.name.lower() or "sidewalk_concrete" in mat.name.lower()):
        return "PBR_ARCH_uc_stone_granite_grey", False
    kind, val = _slot_source_key(mat)
    low = val.lower()
    if kind == "IMG":
        if "83_texture_0031_minecraft_quartz_block_top_-1" in low:
            return "PBR_ARCH_uc_floor_ceramic_40cm", True
        if any(k in low for k in (
            "quartz_block_top_",
            "beige ceramic 600mm",
        )):
            return "PBR_ARCH_uc_floor_ceramic_40cm", False
        if any(k in low for k in (
            "quartz_block_bottom_",
            "minecraft_dirt_-1",
            "minecraft_glowstone_-1",
        )):
            return "PBR_ARCH_uc_ceiling_6f_cove_drywall", False
        if any(k in low for k in (
            "minecraft_concrete_white_-119",
            "minecraft_concrete_white_-101",
            "concrete_white_-15579874",
            "concrete_white_-15574983",
            "concrete_yellow_-15579874",
            "minecraft_concrete_white_-147",
            "littletiles_ltstone_-15574983",
            "minecraft_prismarine_dark_",
            "minecraft_concrete_green_",
            "minecraft_quartz_block_side_-15574983",
            "minecraft_quartz_block_side_-15579847",
        )):
            return "PBR_ARCH_uc_plinth_uc_darkgreen", False
        if any(k in low for k in (
            "concrete_white_-1.",
            "minecraft_concrete_white_-177",
            "quartz_block_side_-1.",
            "minecraft_quartz_block_side_-60",
            "littletiles_ltcolored0_",
            "littletiles_ltcolored6_",
            "littletiles_ltcolored11_",
            "littletiles_white_opaque_water_",
            "ltcolored0_-1",
        )):
            return "PBR_ARCH_uc_ext_harrison_white", False
        if any(k in low for k in (
            "quartz_block_lines_",
        )):
            return "PBR_GYM_uc_accent_uc_sagegreen", False
        if any(k in low for k in (
            "minecraft_wool_colored_black_",
            "minecraft_hardened_clay_stained_silver_",
            "minecraft_concrete_silver_",
            "minecraft_wool_colored_gray_",
            "kirosblocks_colored_concrete_2_big_block_",
            "kirosblocks_test_block_",
        )):
            return "PBR_ARCH_uc_ext_harrison_charcoal", False
        if any(k in low for k in (
            "iron_block_-15571947",
            "iron_block_-15579874",
        )):
            return "PBR_GYM_steel_truss_darkgreen", False
        if any(k in low for k in (
            "minecraft_iron_block_-1.",
            "minecraft_iron_block_-5",
            "minecraft_iron_block_-19",
            "minecraft_iron_block_-30",
            "minecraft_iron_block_-75",
            "iron_block_-15586018",
            "kirosblocks_colored_metal_block_",
            "kirosblocks_dyeable_metal_shiny_",
            "kirosblocks_grate_medium_",
            "kirosblocks_dyeable_chain_fence_",
        )):
            return "PBR_ARCH_uc_metal_anodized_dark", False
        if "glass_white_-1" in low or "minecraft_glass" in low:
            return "PBR_ARCH_glass_architectural_clear", False
        if any(k in low for k in (
            "littletiles_ltstone_-29",
            "littletiles_ltstone_-34",
            "littletiles_ltstone_-17",
            "littletiles_ltstone_-41",
            "stone_andesite_smooth",
            "minecraft_stone_diorite_smooth",
            "minecraft_stone_-5",
            "minecraft_stonebrick",
            "concrete_gray_-1",
            "sandstone_",
            "minecraft_grass_side",
        )):
            return "PBR_ARCH_uc_stone_granite_grey", False
        if any(k in low for k in (
            "planks_acacia_",
            "minecraft_planks_",
            "hardened_clay_-1",
            "hardened_clay_top_",
            "minecraft_hardened_clay_stained_red_",
        )):
            return "PBR_ARCH_uc_room_wood_plank_warm", False
        if any(k in low for k in (
            "minecraft_concrete_white_-145",
            "minecraft_concrete_white_-10.",
            "concrete_white_-24564",
            "concrete_yellow_",
            "minecraft_concrete_orange_",
        )):
            return "PBR_GYM_railing_safety_amber", False
        print(f"WARN_FALLBACK_IMG: {mat.name if mat else 'NONE'} img={val}", flush=True)
        return "WARN_FALLBACK", False

    if low in ("#82bdac", "#3d836b") or (mat and "flat_11_59_38" in mat.name.lower()):
        return "PBR_GYM_uc_accent_uc_sagegreen", False
    if low in ("#e6e6e6", "#f3f3f3", "#e3e3e3", "#ffffff"):
        return "PBR_ARCH_uc_ext_harrison_white", False
    print(f"WARN_FALLBACK_SOLID: {mat.name if mat else 'NONE'} hex={val}", flush=True)
    return "WARN_FALLBACK", False


def _apply_sciene_a_roof_split(
    obj: bpy.types.Object, pbr_mats: dict[str, bpy.types.Material], z_thresh: float = 64.5
) -> int:
    """Split upper roof polygons (z >= z_thresh) from darkgreen plinth to sagegreen metal."""
    me = obj.data
    plinth = pbr_mats["PBR_ARCH_uc_plinth_uc_darkgreen"]
    sage = pbr_mats["PBR_GYM_uc_accent_uc_sagegreen"]
    mats = list(me.materials)
    if plinth not in mats:
        return 0
    plinth_idx = mats.index(plinth)
    if sage not in mats:
        me.materials.append(sage)
        mats = list(me.materials)
    sage_idx = mats.index(sage)
    mw = obj.matrix_world
    moved = 0
    for p in me.polygons:
        if p.material_index == plinth_idx and (mw @ p.center).z >= z_thresh:
            p.material_index = sage_idx
            moved += 1
    if moved:
        me.update()
    print(f"MAIN_INFRA_ROOF_ZSPLIT {obj.name}: reassigned={moved}", flush=True)
    return moved


def _trim_main_infra_baseline_shell(scene: bpy.types.Scene) -> None:
    """Keep Baseline Main_Infrustructure_Building >=40.65 (3F-up, continuous Balcony/Canopy & Columns) minus Shield/Roof overrides."""
    b = bpy.data.objects.get("Main_Infrustructure_Building")
    if b is None:
        return
    m_local = Matrix.Translation(Vector((-56.996, 612.358, 0.0))) @ Matrix.Rotation(-math.atan(1.0 / 3.0), 4, "Z")
    m_inv = m_local.inverted()
    w2l = m_local @ b.matrix_world
    mw_inv = b.matrix_world.inverted()

    bm = bmesh.new()
    bm.from_mesh(b.data)
    bm.normal_update()

    # Bisect at z=40.645 (clear below EXCEPT Harrison black lobby stairs), z=44.198 inside Shield_Frontage XY, and z=65.775
    p_co = mw_inv @ (m_inv @ Vector((-180.0, 80.0, 40.645)))
    p_no = (mw_inv.to_3x3() @ m_inv.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
    bmesh.ops.bisect_plane(
        bm,
        geom=list(bm.faces) + list(bm.edges) + list(bm.verts),
        plane_co=p_co,
        plane_no=p_no,
        clear_outer=False,
        clear_inner=False,
        dist=0.001,
    )

    sf_faces = [
        f for f in bm.faces
        if f.is_valid
        and -195.701 <= (w2l @ f.calc_center_median()).x <= -173.450
        and (w2l @ f.calc_center_median()).y >= 88.80
        and 43.10 <= (w2l @ f.calc_center_median()).z <= 45.50
    ]
    if sf_faces:
        sf_e = list({e for f in sf_faces for e in f.edges})
        sf_v = list({v for f in sf_faces for v in f.verts})
        bmesh.ops.bisect_plane(
            bm,
            geom=sf_faces + sf_e + sf_v,
            plane_co=mw_inv @ (m_inv @ Vector((-185.0, 92.0, 44.198))),
            plane_no=(mw_inv.to_3x3() @ m_inv.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized(),
            clear_outer=False,
            clear_inner=False,
            dist=0.001,
        )

    rf_faces = [f for f in bm.faces if f.is_valid and (w2l @ f.calc_center_median()).z >= 64.50]
    if rf_faces:
        rf_e = list({e for f in rf_faces for e in f.edges})
        rf_v = list({v for f in rf_faces for v in f.verts})
        bmesh.ops.bisect_plane(
            bm,
            geom=rf_faces + rf_e + rf_v,
            plane_co=mw_inv @ (m_inv @ Vector((-180.0, 75.0, 65.775))),
            plane_no=(mw_inv.to_3x3() @ m_inv.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized(),
            clear_outer=False,
            clear_inner=False,
            dist=0.001,
        )

    del_f = []
    for f in bm.faces:
        if not f.is_valid:
            continue
        c = w2l @ f.calc_center_median()
        in_harrison_stairs = -172.20 <= c.x <= -170.75 and 87.60 <= c.y <= 93.10 and 37.00 <= c.z <= 40.70
        if c.z < 40.645 and not in_harrison_stairs:
            del_f.append(f)
            continue
        if c.z >= 65.78:
            del_f.append(f)
            continue
        if -195.701 <= c.x <= -173.450 and c.y >= 88.80 and c.z >= 44.20:
            del_f.append(f)
            continue
        if -203.15 <= c.x <= -201.75 and c.y >= 91.50 and c.z < 40.695:
            del_f.append(f)
    if del_f:
        bmesh.ops.delete(bm, geom=del_f, context="FACES")

    for v in list(bm.verts):
        if v.is_valid and not v.link_faces:
            bm.verts.remove(v)
    bm.normal_update()
    bm.to_mesh(b.data)
    b.data.update()
    bm.free()
    if len(b.data.polygons) > 0:
        b.data.polygons.foreach_set("use_smooth", [False] * len(b.data.polygons))
    print(f"MAIN_INFRA_BASELINE_SHELL_TRIM: remaining_polys={len(b.data.polygons)}", flush=True)


def _trim_and_dedupe_sciene_a_2(scene: bpy.types.Scene) -> None:
    """Keep Sciene_A_Floor_plan_2_obj >=40.70m ceiling/soffit cap minus duplicates already in Studio 2F / Bldg / 3F."""
    f2 = bpy.data.objects.get("Sciene_A_Floor_plan_2_obj")
    if f2 is None:
        return
    m_local = Matrix.Translation(Vector((-56.996, 612.358, 0.0))) @ Matrix.Rotation(-math.atan(1.0 / 3.0), 4, "Z")
    m_inv = m_local.inverted()
    w2l_2 = m_local @ f2.matrix_world
    mw_inv = f2.matrix_world.inverted()

    bm = bmesh.new()
    bm.from_mesh(f2.data)
    bm.normal_update()
    bmesh.ops.bisect_plane(
        bm,
        geom=list(bm.faces) + list(bm.edges) + list(bm.verts),
        plane_co=mw_inv @ (m_inv @ Vector((-180.0, 75.0, 40.695))),
        plane_no=(mw_inv.to_3x3() @ m_inv.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized(),
        clear_outer=True,
        dist=0.001,
    )

    ref_keys: set[tuple[int, int, int, int, int, int]] = set()
    for ref_name in ("Main_Infrustructure_2nd_floor", "Main_Infrustructure_Building", "Sciene_A_Floor_plan_3_obj"):
        ro = bpy.data.objects.get(ref_name)
        if ro is None or ro.type != "MESH":
            continue
        rw2l = m_local @ ro.matrix_world
        rr = m_local.to_3x3() @ ro.matrix_world.to_3x3().inverted_safe().transposed()
        for p in ro.data.polygons:
            c = rw2l @ p.center
            if c.z < 40.50 or c.z > 42.50:
                continue
            n = (rr @ p.normal).normalized() if p.normal.length > 1e-8 else Vector((0, 0, 1))
            ref_keys.add((round(c.x * 12), round(c.y * 12), round(c.z * 25), round(n.x), round(n.y), round(n.z)))

    r2 = m_local.to_3x3() @ f2.matrix_world.to_3x3().inverted_safe().transposed()
    dup_faces = []
    for f in bm.faces:
        if not f.is_valid:
            continue
        c = w2l_2 @ f.calc_center_median()
        # Strip detached SW chamfer floating wall remnants extending outside Studio 2F (x<=-195.85, y<=56.15)
        if c.x <= -195.85 and c.y <= 56.15 and c.z >= 40.65:
            dup_faces.append(f)
            continue
        n = (r2 @ f.normal).normalized() if f.normal.length > 1e-8 else Vector((0, 0, 1))
        key = (round(c.x * 12), round(c.y * 12), round(c.z * 25), round(n.x), round(n.y), round(n.z))
        if key in ref_keys:
            dup_faces.append(f)
    if dup_faces:
        bmesh.ops.delete(bm, geom=dup_faces, context="FACES")

    for v in list(bm.verts):
        if v.is_valid and not v.link_faces:
            bm.verts.remove(v)
    bm.normal_update()
    bm.to_mesh(f2.data)
    f2.data.update()
    bm.free()
    if len(f2.data.polygons) > 0:
        f2.data.polygons.foreach_set("use_smooth", [False] * len(f2.data.polygons))
    print(f"MAIN_INFRA_SCIENE_A_2_CAP: removed_dups={len(dup_faces)} remaining_polys={len(f2.data.polygons)}", flush=True)

    # Strip matching detached SW corner hover strip in Sciene_A_Floor_plan_3_obj (z=43.20 outside SW bay)
    f3 = bpy.data.objects.get("Sciene_A_Floor_plan_3_obj")
    if f3 is not None and f3.type == "MESH":
        w2l_3 = m_local @ f3.matrix_world
        bm3 = bmesh.new()
        bm3.from_mesh(f3.data)
        bm3.normal_update()
        sw3 = [
            f for f in bm3.faces
            if f.is_valid
            and (w2l_3 @ f.calc_center_median()).x <= -195.85
            and (w2l_3 @ f.calc_center_median()).y <= 56.20
            and (w2l_3 @ f.calc_center_median()).z <= 43.25
        ]
        if sw3:
            bmesh.ops.delete(bm3, geom=sw3, context="FACES")
            for v in list(bm3.verts):
                if v.is_valid and not v.link_faces:
                    bm3.verts.remove(v)
            bm3.normal_update()
            bm3.to_mesh(f3.data)
            f3.data.update()
            print(f"MAIN_INFRA_SCIENE_A_3_SW_CAP: removed={len(sw3)}", flush=True)
        bm3.free()


def _add_clean_harrison_lower_retaining_wall(obj: bpy.types.Object, pbr_mats: dict[str, bpy.types.Material]) -> None:
    """Add watertight Harrison lower retaining wall between West_Connector (-197.95) and Studio 1F (-169.45)."""
    me = obj.data
    m_local = Matrix.Translation(Vector((-56.996, 612.358, 0.0))) @ Matrix.Rotation(-math.atan(1.0 / 3.0), 4, "Z")
    m_inv = m_local.inverted()
    mw_inv = obj.matrix_world.inverted()

    white_mat = pbr_mats["PBR_ARCH_uc_ext_harrison_white"]
    mats = list(me.materials)
    if white_mat not in mats:
        me.materials.append(white_mat)
        mats = list(me.materials)
    white_idx = mats.index(white_mat)

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()

    def _add_quad(pts: list[tuple[float, float, float]], want_dir: tuple[float, float, float]) -> None:
        bvs = [bm.verts.new(mw_inv @ (m_inv @ Vector(p))) for p in pts]
        nf = bm.faces.new(bvs)
        nf.material_index = white_idx
        nf.normal_update()
        ln = (m_local.to_3x3() @ obj.matrix_world.to_3x3() @ nf.normal).normalized()
        if ln.dot(Vector(want_dir)) < 0.0:
            nf.normal_flip()

    # Flush outer retaining wall at y=94.10 meeting Studio 2nd_floor slab underside cleanly with step caps
    segments = [
        (-197.95, -185.95, 30.20, 37.20),
        (-185.95, -183.95, 30.20, 35.20),
        (-183.95, -169.45, 30.20, 36.20),
    ]
    for x0, x1, z0, z1 in segments:
        _add_quad([(x0, 94.10, z0), (x1, 94.10, z0), (x1, 94.10, z1), (x0, 94.10, z1)], (0.0, 1.0, 0.0))
        _add_quad([(x0, 92.35, z0), (x1, 92.35, z0), (x1, 92.35, z1), (x0, 92.35, z1)], (0.0, -1.0, 0.0))
        _add_quad([(x0, 92.35, z1), (x1, 92.35, z1), (x1, 94.10, z1), (x0, 94.10, z1)], (0.0, 0.0, 1.0))
        _add_quad([(x0, 92.35, z0), (x1, 92.35, z0), (x1, 94.10, z0), (x0, 94.10, z0)], (0.0, 0.0, -1.0))

    # Step & end closures (-197.95 West_Connector join, -185.95/-183.95 steps, -169.45 1st_floor join)
    _add_quad([(-197.95, 92.35, 30.20), (-197.95, 94.10, 30.20), (-197.95, 94.10, 37.20), (-197.95, 92.35, 37.20)], (-1.0, 0.0, 0.0))
    _add_quad([(-185.95, 92.35, 35.20), (-185.95, 94.10, 35.20), (-185.95, 94.10, 37.20), (-185.95, 92.35, 37.20)], (1.0, 0.0, 0.0))
    _add_quad([(-183.95, 92.35, 35.20), (-183.95, 94.10, 35.20), (-183.95, 94.10, 36.20), (-183.95, 92.35, 36.20)], (-1.0, 0.0, 0.0))
    _add_quad([(-169.45, 92.35, 30.20), (-169.45, 94.10, 30.20), (-169.45, 94.10, 36.20), (-169.45, 92.35, 36.20)], (1.0, 0.0, 0.0))

    bm.normal_update()
    bm.to_mesh(me)
    me.update()
    bm.free()
    if len(me.polygons) > 0:
        me.polygons.foreach_set("use_smooth", [False] * len(me.polygons))
    print("MAIN_INFRA_HARRISON_RETAINING_WALL: added_watertight_quads=16", flush=True)


def _load_main_infra_studio_fixed_assembly(scene: bpy.types.Scene) -> None:
    """Assemble Studio fixed 1F-2F (MAIN_INFRA_EngineV2) + Baseline 2F-cap/3F-6F/Balcony & Cols + v2.1 Shield/Roof/West + Courtyard."""
    assert MAIN_INFRA_ENGINEV2_BLEND.is_file(), f"Missing Studio EngineV2 blend: {MAIN_INFRA_ENGINEV2_BLEND}"
    assert INDOORNAV_V21_BLEND.is_file(), f"Missing IndoorNav v2.1 blend: {INDOORNAV_V21_BLEND}"
    assert MERGED_V3_BLEND.is_file(), f"Missing Merged-v3 blend: {MERGED_V3_BLEND}"

    # Remove ONLY Baseline objects superseded by Studio 1F + degenerate 3_obj1 scraps; keep Sciene_A_2_obj cap & Building
    for o in list(bpy.data.objects):
        if o.name in ("Main_Infrustructure_1st_floor", "Sciene_A_Floor_plan_2_obj1", "Sciene_A_Floor_plan_3_obj1") or o.name.startswith("Courtyard_Center_Ground_Tiles"):
            bpy.data.objects.remove(o, do_unlink=True)

    _trim_main_infra_baseline_shell(scene)

    # 1. Fixed Mapping & Design Studio ONLY 1F and 2F
    studio_1f2f = ["Main_Infrustructure_1st_floor", "Main_Infrustructure_2nd_floor"]
    with bpy.data.libraries.load(str(MAIN_INFRA_ENGINEV2_BLEND), link=False) as (df, dt):
        missing_s = [n for n in studio_1f2f if n not in df.objects]
        assert not missing_s, f"Studio EngineV2 missing 1F/2F: {missing_s}"
        dt.objects = studio_1f2f
    for obj in dt.objects:
        if obj is not None and obj.name not in scene.collection.objects:
            scene.collection.objects.link(obj)

    _trim_and_dedupe_sciene_a_2(scene)

    # 2. Clean exterior shell objects from IndoorNav v2.1.0 (Roof, Curved Shield, West Connector; Balcony+Cols stay in Baseline)
    shell_names = [
        "Main_Infra_Shield_Frontage",
        "Main_Infra_Roof_Ceiling",
        "Main_Infrustructure_West_Connector",
    ]
    with bpy.data.libraries.load(str(INDOORNAV_V21_BLEND), link=False) as (df, dt):
        missing = [n for n in shell_names if n not in df.objects]
        assert not missing, f"IndoorNav v2.1 missing shell objects: {missing}"
        dt.objects = shell_names
    for obj in dt.objects:
        if obj is not None and obj.name not in scene.collection.objects:
            scene.collection.objects.link(obj)

    # 3. Courtyard center platform between MAIN / PE / BRS
    with bpy.data.libraries.load(str(MERGED_V3_BLEND), link=False) as (df, dt):
        assert "Courtyard_Center_Ground_Tiles" in df.objects, "Merged-v3 missing Courtyard_Center_Ground_Tiles"
        dt.objects = ["Courtyard_Center_Ground_Tiles"]
    plat_obj = dt.objects[0]
    if plat_obj is not None and plat_obj.name not in scene.collection.objects:
        scene.collection.objects.link(plat_obj)

    print(
        f"MAIN_INFRA_HYBRID_ASSEMBLY: objects={sorted(o.name for o in scene.collection.objects if o.type == 'MESH')}",
        flush=True,
    )


def _unify_main_infra_harrison_wall_texture(obj: bpy.types.Object, pbr_mats: dict[str, bpy.types.Material]) -> None:
    """Texture-only unification of outer Harrison retaining wall & -210 end-wall strictly below curb (never amber/floor)."""
    me = obj.data
    white_mat = pbr_mats["PBR_ARCH_uc_ext_harrison_white"]
    granite_mat = pbr_mats["PBR_ARCH_uc_stone_granite_grey"]
    darkgreen_mat = pbr_mats["PBR_ARCH_uc_plinth_uc_darkgreen"]
    ceiling_mat = pbr_mats["PBR_ARCH_uc_ceiling_6f_cove_drywall"]
    mats = list(me.materials)
    if white_mat not in mats:
        me.materials.append(white_mat)
        mats = list(me.materials)
    white_idx = mats.index(white_mat)
    target_src_idxs = {i for i, m in enumerate(mats) if m in (granite_mat, darkgreen_mat, ceiling_mat)}
    if not target_src_idxs:
        return

    m_local = Matrix.Translation(Vector((-56.996, 612.358, 0.0))) @ Matrix.Rotation(-math.atan(1.0 / 3.0), 4, "Z")
    w_to_l = m_local @ obj.matrix_world
    r_w_to_l = m_local.to_3x3() @ obj.matrix_world.to_3x3().inverted_safe().transposed()
    dg_idx = mats.index(darkgreen_mat) if darkgreen_mat in mats else -1

    unified_cnt = 0
    is_wc = obj.name == "Main_Infrustructure_West_Connector"
    for p in me.polygons:
        if p.material_index not in target_src_idxs:
            continue
        lc = w_to_l @ p.center
        if is_wc and p.material_index == dg_idx and -203.10 <= lc.x <= -202.10 and 92.00 <= lc.y <= 93.20:
            continue
        ln = (r_w_to_l @ p.normal).normalized() if p.normal.length > 1e-8 else Vector((0, 0, 1))
        if ln.z >= 0.70:
            continue
        if is_wc:
            if (lc.y >= 92.45 or lc.x <= -209.85) and lc.z < 39.05:
                p.material_index = white_idx
                unified_cnt += 1
        elif obj.name == "Main_Infrustructure_Building":
            if -198.10 <= lc.x <= -169.30 and lc.y >= 91.80 and lc.z < 38.50:
                p.material_index = white_idx
                unified_cnt += 1
    if unified_cnt:
        me.update()
    print(f"MAIN_INFRA_HARRISON_TEX_UNIFY {obj.name}: unified_faces={unified_cnt}", flush=True)


def _strip_west_connector_outside_orange_outline(obj: bpy.types.Object, pbr_mats: dict[str, bpy.types.Material]) -> None:
    """Trim upper canopy >=42.15 (owned by Baseline), lower skirt, and rebuild clean zero-zfight amber curbs on West_Connector."""
    me = obj.data
    m_local = Matrix.Translation(Vector((-56.996, 612.358, 0.0))) @ Matrix.Rotation(-math.atan(1.0 / 3.0), 4, "Z")
    m_inv = m_local.inverted()
    w_to_l = m_local @ obj.matrix_world
    mw_inv = obj.matrix_world.inverted()

    white_mat = pbr_mats["PBR_ARCH_uc_ext_harrison_white"]
    amber_mat = pbr_mats["PBR_GYM_railing_safety_amber"]
    mats = list(me.materials)
    for m_req in (white_mat, amber_mat):
        if m_req not in mats:
            me.materials.append(m_req)
            mats = list(me.materials)
    white_idx = mats.index(white_mat)
    amber_idx = mats.index(amber_mat)

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()

    # 0. Remove West_Connector >=42.15 canopy/upper shell (continuous Baseline Main_Infrustructure_Building owns >=42.15)
    bmesh.ops.bisect_plane(
        bm,
        geom=list(bm.faces) + list(bm.edges) + list(bm.verts),
        plane_co=mw_inv @ (m_inv @ Vector((-202.0, 92.0, 42.145))),
        plane_no=(mw_inv.to_3x3() @ m_inv.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized(),
        clear_outer=True,
        dist=0.001,
    )

    # 1. Split full-span bottom slabs cleanly at x=-205.00 BEFORE trimming +5mm outside each wall line
    low_faces = [f for f in bm.faces if f.is_valid and (w_to_l @ f.calc_center_median()).z < 38.80]
    if low_faces:
        low_e = list({e for f in low_faces for e in f.edges})
        low_v = list({v for f in low_faces for v in f.verts})
        bmesh.ops.bisect_plane(
            bm,
            geom=low_faces + low_e + low_v,
            plane_co=mw_inv @ (m_inv @ Vector((-205.00, 92.0, 35.0))),
            plane_no=(mw_inv.to_3x3() @ m_inv.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized(),
            clear_outer=False,
            clear_inner=False,
            dist=0.001,
        )

    def _bisect_low(x_lo: float, x_hi: float, cut_y: float) -> None:
        faces = [
            f for f in bm.faces
            if f.is_valid and (w_to_l @ f.calc_center_median()).z < 38.80
            and x_lo <= (w_to_l @ f.calc_center_median()).x <= x_hi
        ]
        if not faces:
            return
        edges = list({e for f in faces for e in f.edges})
        verts = list({v for f in faces for v in f.verts})
        p_co = mw_inv @ (m_inv @ Vector((-204.0, cut_y, 35.0)))
        p_no = (mw_inv.to_3x3() @ m_inv.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized()
        bmesh.ops.bisect_plane(bm, geom=faces + edges + verts, plane_co=p_co, plane_no=p_no, clear_outer=True, dist=0.001)

    _bisect_low(-212.0, -205.00, 92.855)
    _bisect_low(-205.00, -185.0, 93.985)

    # Snap 4mm-stepped outer wall vertices on -209.950 and z<=38.22 Y planes
    for v in bm.verts:
        if not v.is_valid:
            continue
        lv = w_to_l @ v.co
        if lv.z <= 38.22:
            if -210.05 <= lv.x <= -204.96 and 92.835 <= lv.y <= 92.865:
                v.co = mw_inv @ (m_inv @ Vector((lv.x, 92.850, lv.z)))
            elif -204.95 <= lv.x <= -197.90 and 93.960 <= lv.y <= 93.995:
                v.co = mw_inv @ (m_inv @ Vector((lv.x, 93.980, lv.z)))
        if -209.955 <= lv.x <= -209.945 and 84.0 <= lv.y <= 93.0:
            v.co = mw_inv @ (m_inv @ Vector((-209.950, lv.y, lv.z)))

    def _sloped_curb_top(y: float) -> float:
        if y <= 92.850:
            return 39.200
        if y >= 93.727:
            return 38.887
        t = (y - 92.850) / (93.727 - 92.850)
        return 39.200 + (38.887 - 39.200) * t

    del_faces = []
    for f in bm.faces:
        if not f.is_valid:
            continue
        lc = w_to_l @ f.calc_center_median()
        if lc.z < 40.30 and ((lc.x < -205.00 and lc.y > 92.89) or lc.y > 94.02):
            del_faces.append(f)
            continue
        mat_name = obj.data.materials[f.material_index].name if f.material_index < len(obj.data.materials) else ""
        pts_l = [w_to_l @ v.co for v in f.verts]
        max_vz = max(p.z for p in pts_l)
        min_vz = min(p.z for p in pts_l)
        # Strip overlapping white/amber curb & wall scraps along outer perimeter (preserving white stair guardrails & column plinth)
        if -210.02 <= lc.x <= -204.955 and lc.y >= 92.595 and 38.17 <= lc.z <= 39.22:
            del_faces.append(f)
        elif -210.02 <= lc.x <= -209.90 and 92.09 <= lc.y <= 92.86 and 38.17 <= lc.z <= 38.83:
            del_faces.append(f)
        elif -204.960 <= lc.x <= -204.820 and 92.595 <= lc.y <= 93.850 and 38.17 <= lc.z <= _sloped_curb_top(lc.y) + 0.010 and max_vz <= 39.210:
            del_faces.append(f)
        elif -204.962 <= lc.x <= -204.935 and 92.05 <= lc.y <= 93.15 and 38.45 <= lc.z <= 39.205 and max(p.y for p in pts_l) > 92.855 and max_vz <= 39.210:
            del_faces.append(f)
        elif -203.332 <= lc.x <= -203.196 and 92.595 <= lc.y <= 93.850 and 38.63 <= lc.z <= _sloped_curb_top(lc.y) + 0.010 and max_vz <= 39.210:
            del_faces.append(f)
        elif -204.96 <= lc.x <= -203.195 and lc.y >= 93.72 and 38.17 <= lc.z <= 38.895:
            del_faces.append(f)
        elif -203.205 <= lc.x <= -197.90 and lc.y >= 93.72 and 38.17 <= lc.z <= 38.72:
            del_faces.append(f)
        elif (
            -202.952 <= lc.x <= -202.324
            and 92.845 <= lc.y <= 93.105
            and 38.68 <= lc.z <= 39.202
            and not any(k in mat_name for k in ("plinth", "darkgreen", "ceramic", "stone"))
        ):
            del_faces.append(f)
    # Also clear any interior backing amber/white face in [-204.96..-203.195] reaching y>=93.72 below white guardrails (z<38.89)
    for f in list(bm.faces):
        if not f.is_valid or f in del_faces:
            continue
        pts_l = [w_to_l @ v.co for v in f.verts]
        cx = sum(p.x for p in pts_l) / len(pts_l)
        if -204.96 <= cx <= -203.195 and max(p.y for p in pts_l) >= 93.725 and 38.17 <= min(p.z for p in pts_l) <= 38.888 and max(p.z for p in pts_l) <= 38.895:
            del_faces.append(f)
    if del_faces:
        bmesh.ops.delete(bm, geom=del_faces, context="FACES")

    def _add_quad(pts: list[tuple[float, float, float]], want_dir: tuple[float, float, float], mat_idx: int = white_idx) -> None:
        bvs = [bm.verts.new(mw_inv @ (m_inv @ Vector(p))) for p in pts]
        nf = bm.faces.new(bvs)
        nf.material_index = mat_idx
        nf.normal_update()
        ln = (m_local.to_3x3() @ obj.matrix_world.to_3x3() @ nf.normal).normalized()
        if ln.dot(Vector(want_dir)) < 0.0:
            nf.normal_flip()

    def _add_box(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float, mat_idx: int) -> None:
        _add_quad([(x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)], (0.0, 1.0, 0.0), mat_idx)
        _add_quad([(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)], (0.0, -1.0, 0.0), mat_idx)
        _add_quad([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], (0.0, 0.0, 1.0), mat_idx)
        _add_quad([(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)], (0.0, 0.0, -1.0), mat_idx)
        _add_quad([(x0, y0, z0), (x0, y1, z0), (x0, y1, z1), (x0, y0, z1)], (-1.0, 0.0, 0.0), mat_idx)
        _add_quad([(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)], (1.0, 0.0, 0.0), mat_idx)

    def _add_sloped_curb(
        x0: float,
        x1: float,
        y0: float,
        y1: float,
        z0_bot: float,
        z0_top: float,
        z1_bot: float,
        z1_top: float,
        mat_idx: int,
    ) -> None:
        _add_quad([(x0, y0, z0_top), (x1, y0, z0_top), (x1, y1, z1_top), (x0, y1, z1_top)], (0.0, 0.31, 0.95), mat_idx)
        _add_quad([(x0, y0, z0_bot), (x1, y0, z0_bot), (x1, y1, z1_bot), (x0, y1, z1_bot)], (0.0, -0.15, -0.98), mat_idx)
        _add_quad([(x0, y0, z0_bot), (x0, y1, z1_bot), (x0, y1, z1_top), (x0, y0, z0_top)], (-1.0, 0.0, 0.0), mat_idx)
        _add_quad([(x1, y0, z0_bot), (x1, y1, z1_bot), (x1, y1, z1_top), (x1, y0, z0_top)], (1.0, 0.0, 0.0), mat_idx)
        _add_quad([(x0, y0, z0_bot), (x1, y0, z0_bot), (x1, y0, z0_top), (x0, y0, z0_top)], (0.0, -1.0, 0.0), mat_idx)
        _add_quad([(x0, y1, z1_bot), (x1, y1, z1_bot), (x1, y1, z1_top), (x0, y1, z1_top)], (0.0, 1.0, 0.0), mat_idx)

    # 2. Seal base bottom skirt (30.20..31.20)
    _add_quad([(-209.950, 92.85, 30.20), (-204.95, 92.85, 30.20), (-204.95, 92.85, 31.20), (-209.950, 92.85, 31.20)], (0.0, 1.0, 0.0))
    _add_quad([(-204.95, 93.98, 30.20), (-197.95, 93.98, 30.20), (-197.95, 93.98, 31.20), (-204.95, 93.98, 31.20)], (0.0, 1.0, 0.0))

    # 3. Clean upper white wall strictly below curbs & solid smooth sloped/horizontal amber curbs
    _add_quad([(-209.950, 92.85, 38.18), (-204.95, 92.85, 38.18), (-204.95, 92.85, 38.825), (-209.950, 92.85, 38.825)], (0.0, 1.0, 0.0))
    _add_quad([(-209.950, 92.102, 38.18), (-209.950, 92.85, 38.18), (-209.950, 92.85, 38.825), (-209.950, 92.102, 38.825)], (-1.0, 0.0, 0.0))
    _add_quad([(-209.950, 92.102, 38.18), (-209.950, 92.85, 38.18), (-209.950, 92.102, 37.20)], (-1.0, 0.0, 0.0))
    _add_box(-209.950, -204.95, 92.60, 92.85, 38.825, 39.20, amber_idx)

    # Left & right ramp sloped orange curb walls (follow exact ramp slope down to front horizontal curb)
    _add_box(-204.95, -204.825, 92.60, 92.85, 38.825, 39.20, amber_idx)
    _add_quad([(-204.95, 92.85, 38.18), (-204.95, 93.727, 38.18), (-204.95, 93.727, 38.70), (-204.95, 92.85, 38.825)], (-1.0, 0.0, 0.0))
    _add_quad([(-204.95, 93.727, 38.18), (-204.95, 93.98, 38.18), (-204.95, 93.98, 38.70), (-204.95, 93.727, 38.70)], (-1.0, 0.0, 0.0))
    _add_sloped_curb(-204.95, -204.825, 92.850, 93.727, 38.825, 39.200, 38.700, 38.887, amber_idx)

    _add_box(-203.326, -203.200, 92.60, 92.85, 38.700, 39.200, amber_idx)
    _add_sloped_curb(-203.326, -203.200, 92.850, 93.727, 38.700, 39.200, 38.700, 38.887, amber_idx)

    _add_quad([(-204.95, 93.98, 38.18), (-203.20, 93.98, 38.18), (-203.20, 93.98, 38.45), (-204.95, 93.98, 38.45)], (0.0, 1.0, 0.0))
    _add_quad([(-204.95, 93.98, 38.45), (-203.20, 93.98, 38.45), (-203.20, 93.98, 38.70), (-204.95, 93.98, 38.70)], (0.0, 1.0, 0.0))
    _add_box(-204.95, -203.20, 93.727, 93.98, 38.70, 38.887, amber_idx)

    # Right wing white outer wall (38.18..38.45) + solid amber curb (38.45..38.70)
    _add_quad([(-203.20, 93.98, 38.18), (-197.95, 93.98, 38.18), (-197.95, 93.98, 38.45), (-203.20, 93.98, 38.45)], (0.0, 1.0, 0.0))
    _add_quad([(-197.95, 93.727, 38.18), (-197.95, 93.98, 38.18), (-197.95, 93.98, 38.45), (-197.95, 93.727, 38.45)], (1.0, 0.0, 0.0))
    _add_box(-203.20, -197.95, 93.727, 93.98, 38.45, 38.70, amber_idx)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-4)

    for v in list(bm.verts):
        if v.is_valid and not v.link_faces:
            bm.verts.remove(v)
    bm.normal_update()
    bm.to_mesh(me)
    me.update()
    bm.free()
    if len(me.polygons) > 0:
        me.polygons.foreach_set("use_smooth", [False] * len(me.polygons))
    print(f"WEST_CONNECTOR_ORANGE_TRIM_AND_SEAL: deleted_faces={len(del_faces)} rebuilt_clean_curb=True", flush=True)


def _set_material_preview_viewports() -> None:
    """Set saved 3D viewports to Material Preview so packed PBR textures display immediately on open."""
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
                        space.shading.studio_light = "forest.exr"
                    except Exception:
                        pass


def _remap_object_materials(obj: bpy.types.Object, pbr_mats: dict[str, bpy.types.Material]) -> int:
    """Remap all raw slots -> canonical PBR_*. Returns count of fallback warnings (must be 0)."""
    me = obj.data
    old_mats = list(me.materials)
    fallback_hits = 0

    unique_names: list[str] = []
    def _idx_for(name: str) -> int:
        if name not in unique_names:
            unique_names.append(name)
        return unique_names.index(name)

    slot_info: list[tuple[str, bool]] = []
    for m in old_mats:
        target_name, split_n = _classify_slot_or_split(m)
        if target_name == "WARN_FALLBACK":
            fallback_hits += 1
            target_name = "PBR_ARCH_uc_ext_harrison_white"
        slot_info.append((target_name, split_n))

    n_poly = len(me.polygons)
    if n_poly > 0:
        cur_idx = [0] * n_poly
        me.polygons.foreach_get("material_index", cur_idx)
        nm = obj.matrix_world.to_3x3().inverted_safe().transposed()
        new_idx: list[int] = [0] * n_poly
        for pi, old_i in enumerate(cur_idx):
            tname, split_n = slot_info[old_i] if 0 <= old_i < len(slot_info) else ("PBR_ARCH_uc_ext_harrison_white", False)
            if split_n:
                nw = (nm @ me.polygons[pi].normal).normalized()
                if nw.z > 0.7:
                    tname = "PBR_ARCH_uc_floor_ceramic_40cm"
                elif nw.z < -0.7:
                    tname = "PBR_ARCH_uc_ceiling_6f_cove_drywall"
                else:
                    tname = "PBR_ARCH_uc_ext_harrison_white"
            new_idx[pi] = _idx_for(tname)
    else:
        new_idx = []
        for tname, _ in slot_info:
            _idx_for(tname)

    me.materials.clear()
    for name in unique_names:
        me.materials.append(pbr_mats[name])
    if new_idx:
        me.polygons.foreach_set("material_index", new_idx)
    me.update()
    return fallback_hits


def _measure_mesh_stats(obj: bpy.types.Object) -> dict:
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    copl2 = sum(
        1 for e in bm.edges
        if len(e.link_faces) == 2
        and e.link_faces[0].material_index == e.link_faces[1].material_index
        and e.link_faces[0].normal.dot(e.link_faces[1].normal) >= 0.99985
    )
    v_coll2 = 0
    for v in bm.verts:
        if len(v.link_edges) == 2:
            e0, e1 = v.link_edges[0], v.link_edges[1]
            d0 = (e0.other_vert(v).co - v.co)
            d1 = (e1.other_vert(v).co - v.co)
            if d0.length > 1e-8 and d1.length > 1e-8:
                if d0.normalized().dot(d1.normalized()) <= -0.9998:
                    v_coll2 += 1
    bm.free()
    bmin, bmax = world_bbox(obj)
    return {
        "verts": len(me.vertices),
        "edges": len(me.edges),
        "polys": len(me.polygons),
        "sharp": count_sharp_edges(me),
        "copl2": copl2,
        "v_coll2": v_coll2,
        "area_m2": signed_poly_area_m2(obj),
        "bmin": bmin,
        "bmax": bmax,
    }


def _count_d15_overlaps(mesh_objs: list[bpy.types.Object], z_tol: float = 0.012) -> tuple[int, int]:
    """Count horizontal upward different-material overlaps >=0.05 m2 within +-z_tol."""
    recs = []
    grid: dict[tuple[int, int], list[int]] = {}
    CELL = 2.0
    for oi, obj in enumerate(mesh_objs):
        me = obj.data
        mw = obj.matrix_world
        mrot = mw.to_3x3()
        mats = [m.name if m else "" for m in me.materials]
        verts = me.vertices
        for p in me.polygons:
            if p.area < 0.05:
                continue
            nw = (mrot @ p.normal).normalized()
            if nw.z <= 0.85:
                continue
            pts = [mw @ verts[vi].co for vi in p.vertices]
            poly = [(float(pt.x), float(pt.y)) for pt in pts]
            xs = [pt[0] for pt in poly]
            ys = [pt[1] for pt in poly]
            zs = [float(pt.z) for pt in pts]
            mn = mats[p.material_index] if 0 <= p.material_index < len(mats) else ""
            idx = len(recs)
            recs.append((oi, mn, sum(zs) / len(zs), min(xs), max(xs), min(ys), max(ys), poly, _shrink_samples(poly)))
            for gx in range(int(min(xs) // CELL), int(max(xs) // CELL) + 1):
                for gy in range(int(min(ys) // CELL), int(max(ys) // CELL) + 1):
                    grid.setdefault((gx, gy), []).append(idx)

    seen: set[tuple[int, int]] = set()
    same_cnt = 0
    cross_cnt = 0
    for bucket in grid.values():
        if len(bucket) < 2:
            continue
        for i in range(len(bucket)):
            ia = bucket[i]
            a = recs[ia]
            for j in range(i + 1, len(bucket)):
                ib = bucket[j]
                pair = (ia, ib) if ia < ib else (ib, ia)
                if pair in seen:
                    continue
                seen.add(pair)
                b = recs[ib]
                if a[1] == b[1] or abs(a[2] - b[2]) > z_tol:
                    continue
                if a[4] < b[3] or b[4] < a[3] or a[6] < b[5] or b[6] < a[5]:
                    continue
                if any(_pip2d(px, py, b[7]) for px, py in a[8]) or any(_pip2d(px, py, a[7]) for px, py in b[8]):
                    if a[0] == b[0]:
                        same_cnt += 1
                    else:
                        cross_cnt += 1
    return same_cnt, cross_cnt


def _main_infra_zband_summary(obj: bpy.types.Object) -> dict[str, dict]:
    me = obj.data
    mw = obj.matrix_world
    mats = [m.name if m else "" for m in me.materials]
    bands = {name: {"polys": 0, "area": 0.0, "mats": defaultdict(int)} for name, _, _ in MAIN_INFRA_ZBANDS}
    for p in me.polygons:
        wz = (mw @ p.center).z
        for name, z0, z1 in MAIN_INFRA_ZBANDS:
            if z0 <= wz < z1:
                bands[name]["polys"] += 1
                bands[name]["area"] += p.area
                mn = mats[p.material_index] if 0 <= p.material_index < len(mats) else ""
                bands[name]["mats"][mn] += 1
                break
    return bands


def _aim(cam_obj: bpy.types.Object, pos, tgt, lens: float) -> None:
    cam_obj.data.lens = lens
    p = Vector(pos)
    t = Vector(tgt)
    cam_obj.location = p
    cam_obj.rotation_euler = (t - p).to_track_quat("-Z", "Y").to_euler()


def _find_interior_viewpoint(
    objs: list[bpy.types.Object],
    preferred_names: tuple[str, ...],
    local_angle_rad: float = math.atan(1.0 / 3.0),
) -> tuple[Vector, Vector]:
    """Pick a verified walkable interior tile/floor center and aim along the building's campus grid."""
    by_name = {o.name: o for o in objs}
    cand_objs = [by_name[n] for n in preferred_names if n in by_name] + objs
    dir_v = Vector((math.cos(local_angle_rad), math.sin(local_angle_rad), -0.06)).normalized()
    for obj in cand_objs:
        me = obj.data
        mw = obj.matrix_world
        mrot = mw.to_3x3()
        mats = [m.name if m else "" for m in me.materials]
        best = None
        for p in me.polygons:
            mn = mats[p.material_index] if 0 <= p.material_index < len(mats) else ""
            if "floor_ceramic" not in mn:
                continue
            nw = (mrot @ p.normal).normalized()
            if nw.z <= 0.90:
                continue
            wc = mw @ p.center
            if not (28.0 <= wc.z <= 85.0):
                continue
            if best is None or p.area > best[0]:
                best = (p.area, wc)
        if best is not None:
            pos = best[1] + Vector((0.0, 0.0, 1.65))
            return pos, pos + dir_v * 12.0
    bmin, bmax = world_bbox(objs[0])
    mid = (bmin + bmax) * 0.5
    return mid, mid + dir_v * 10.0


def _group_bbox(objs: list[bpy.types.Object]) -> tuple[Vector, Vector]:
    pts = [o.matrix_world @ Vector(c) for o in objs if o.type == "MESH" for c in o.bound_box]
    bmin = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    bmax = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return bmin, bmax


def _setup_solid_workbench(scene: bpy.types.Scene) -> None:
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.type = "SOLID"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "MATERIAL"
    scene.display.shading.show_backface_culling = False
    scene.display.shading.show_shadows = False
    scene.display.shading.show_cavity = True


def _render_before_solid(scene: bpy.types.Scene, bldg: str, objs: list[bpy.types.Object], qa_dir: pathlib.Path) -> None:
    qa_dir.mkdir(parents=True, exist_ok=True)
    cam_d = bpy.data.cameras.new("QA_TMP_Cam")
    cam_d.clip_start = 0.5
    cam_d.clip_end = 800.0
    cam_o = bpy.data.objects.new("QA_TMP_Cam", cam_d)
    scene.collection.objects.link(cam_o)
    scene.camera = cam_o
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    _setup_solid_workbench(scene)

    tag = bldg.lower()
    if bldg == "MAIN_INFRA":
        _aim(cam_o, (-10.0, -610.0, 74.0), (56.0, -548.0, 48.0), 26.0)
        fp = qa_dir / "mi_v22_00_before_solid.png"
    elif bldg == "PE":
        _aim(cam_o, (148.0, -612.0, 62.0), (103.0, -567.0, 50.0), 28.0)
        fp = qa_dir / "pe_v10_00_before_solid.png"
    else:
        bmin, bmax = _group_bbox(objs)
        ctr = (bmin + bmax) * 0.5
        span = max(bmax.x - bmin.x, bmax.y - bmin.y, bmax.z - bmin.z, 20.0)
        _aim(cam_o, (ctr.x - 0.85 * span, bmin.y - 1.05 * span, ctr.z + 0.38 * span), ctr, 26.0)
        fp = qa_dir / f"{tag}_v10_00_before_solid.png"
    scene.render.filepath = str(fp)
    bpy.ops.render.render(write_still=True)
    print("RENDERED_BEFORE:", fp, flush=True)
    bpy.data.objects.remove(cam_o, do_unlink=True)
    bpy.data.cameras.remove(cam_d)


def _render_single_eevee_trace(
    scene: bpy.types.Scene,
    out_fp: pathlib.Path,
    pos,
    tgt,
    lens: float,
    sun_rot_deg: tuple[float, float, float] = (48.0, 0.0, -145.0),
) -> None:
    """Render one textured Baguio daylight EEVEE view and remove all temporary camera/lights/world afterward."""
    out_fp.parent.mkdir(parents=True, exist_ok=True)
    cam_d = bpy.data.cameras.new("QA_TRACE_Cam")
    cam_d.clip_start = 0.5
    cam_d.clip_end = 800.0
    cam_o = bpy.data.objects.new("QA_TRACE_Cam", cam_d)
    scene.collection.objects.link(cam_o)
    scene.camera = cam_o
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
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

    world = bpy.data.worlds.new("QA_TRACE_World")
    prev_world = scene.world
    scene.world = world
    world.use_nodes = True
    wt = world.node_tree
    wt.nodes.clear()
    wo = wt.nodes.new("ShaderNodeOutputWorld")
    wb = wt.nodes.new("ShaderNodeBackground")
    wb.inputs["Color"].default_value = (0.64, 0.75, 0.88, 1.0)
    wb.inputs["Strength"].default_value = 0.45
    wt.links.new(wb.outputs["Background"], wo.inputs["Surface"])

    sun_d = bpy.data.lights.new("QA_TRACE_Sun", type="SUN")
    sun_d.energy = 2.2
    sun_d.angle = math.radians(1.8)
    sun = bpy.data.objects.new("QA_TRACE_Sun", sun_d)
    sun.rotation_euler = tuple(math.radians(a) for a in sun_rot_deg)
    scene.collection.objects.link(sun)

    _aim(cam_o, pos, tgt, lens)
    scene.render.filepath = str(out_fp)
    bpy.ops.render.render(write_still=True)
    print("RENDERED_TRACE:", out_fp, flush=True)

    scene.camera = None
    scene.world = prev_world
    bpy.data.objects.remove(sun, do_unlink=True)
    bpy.data.lights.remove(sun_d)
    bpy.data.objects.remove(cam_o, do_unlink=True)
    bpy.data.cameras.remove(cam_d)
    bpy.data.worlds.remove(world)


def _render_after_qa_suite(
    scene: bpy.types.Scene,
    bldg: str,
    objs: list[bpy.types.Object],
    qa_dir: pathlib.Path,
    local_angle_rad: float,
) -> None:
    qa_dir.mkdir(parents=True, exist_ok=True)
    cam_d = bpy.data.cameras.new("QA_BLDG_Cam")
    cam_d.clip_start = 0.5
    cam_d.clip_end = 800.0
    cam_o = bpy.data.objects.new("QA_BLDG_Cam", cam_d)
    scene.collection.objects.link(cam_o)
    scene.camera = cam_o

    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"

    tag = bldg.lower()
    bmin, bmax = _group_bbox(objs)
    ctr = (bmin + bmax) * 0.5
    span = max(bmax.x - bmin.x, bmax.y - bmin.y, bmax.z - bmin.z, 20.0)

    if bldg != "MAIN_INFRA":
        _setup_solid_workbench(scene)
        if bldg == "PE":
            _aim(cam_o, (148.0, -612.0, 62.0), (103.0, -567.0, 50.0), 28.0)
            solid_fp = qa_dir / "pe_v10_01_after_solid.png"
        else:
            _aim(cam_o, (ctr.x - 0.85 * span, bmin.y - 1.05 * span, ctr.z + 0.38 * span), ctr, 26.0)
            solid_fp = qa_dir / f"{tag}_v10_01_after_solid.png"
        scene.render.filepath = str(solid_fp)
        bpy.ops.render.render(write_still=True)
        print("RENDERED_QA:", solid_fp, flush=True)

    # Balanced Natural Baguio Daylight EEVEE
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

    world = bpy.data.worlds.new("QA_BLDG_World")
    scene.world = world
    world.use_nodes = True
    wt = world.node_tree
    wt.nodes.clear()
    wo = wt.nodes.new("ShaderNodeOutputWorld")
    wb = wt.nodes.new("ShaderNodeBackground")
    wb.inputs["Color"].default_value = (0.64, 0.75, 0.88, 1.0)
    wb.inputs["Strength"].default_value = 0.45
    wt.links.new(wb.outputs["Background"], wo.inputs["Surface"])

    sun_d = bpy.data.lights.new("QA_BLDG_Sun", type="SUN")
    sun_d.energy = 2.2
    sun_d.angle = math.radians(1.8)
    sun = bpy.data.objects.new("QA_BLDG_Sun", sun_d)
    if bldg == "MAIN_INFRA":
        sun.rotation_euler = (math.radians(48.0), 0.0, math.radians(-145.0))
        m_local_inv = (
            Matrix.Translation(Vector((-56.996, 612.358, 0.0)))
            @ Matrix.Rotation(-math.atan(1.0 / 3.0), 4, "Z")
        ).inverted()
        shots = [
            (
                "mi_v26_trace_02_orange_outline_after_eevee.png",
                m_local_inv @ Vector((-214.0, 100.5, 42.5)),
                m_local_inv @ Vector((-203.0, 93.2, 38.6)),
                32.0,
                False,
            ),
            (
                "mi_v26_trace_03_balcony_cols_ceiling_eevee.png",
                m_local_inv @ Vector((-209.0, 107.0, 37.8)),
                m_local_inv @ Vector((-186.0, 92.0, 41.8)),
                28.0,
                False,
            ),
            (
                "mi_v26_trace_07_2f3f_stair_waffle_eevee.png",
                m_local_inv @ Vector((-190.0, 56.5, 37.8)),
                m_local_inv @ Vector((-182.0, 62.5, 41.2)),
                20.0,
                True,
            ),
            (
                "mi_v26_trace_08_3f_courtyard_facade_eevee.png",
                m_local_inv @ Vector((-198.0, 44.0, 44.5)),
                m_local_inv @ Vector((-182.0, 56.0, 41.5)),
                26.0,
                False,
            ),
            (
                "mi_v26_trace_04_roof_eave_closeup_eevee.png",
                m_local_inv @ Vector((-195.0, 108.0, 66.5)),
                m_local_inv @ Vector((-178.0, 84.0, 65.5)),
                35.0,
                False,
            ),
            ("mi_v26_trace_05_harrison_full_eevee.png", (8.0, -490.0, 58.0), (52.0, -546.0, 48.0), 26.0, False),
            ("mi_v26_trace_06_aerial_eevee.png", (104.0, -606.0, 78.0), (54.0, -550.0, 48.0), 26.0, False),
        ]
    elif bldg == "PE":
        sun.rotation_euler = (math.radians(48.0), 0.0, math.radians(-38.0))
        shots = [
            ("pe_v10_02_exterior_south_eevee.png", (142.0, -616.0, 64.0), (103.0, -566.0, 51.0), 28.0, False),
            ("pe_v10_03_exterior_aerial_eevee.png", (62.0, -614.0, 78.0), (104.0, -566.0, 50.0), 28.0, False),
        ]
        intr_pos, intr_tgt = _find_interior_viewpoint(objs, ("PE_3rd_Floor_obj", "PE_2nd_Floor", "PE_4th_Floor_obj"), local_angle_rad)
        shots.append(("pe_v10_04_interior_floor_eevee.png", intr_pos, intr_tgt, 26.0, True))
    else:
        sun.rotation_euler = (math.radians(48.0), 0.0, math.radians(-38.0))
        shots = [
            (f"{tag}_v10_02_exterior_govpack_sw_eevee.png", (ctr.x - 0.85 * span, bmin.y - 1.05 * span, ctr.z + 0.35 * span), ctr, 26.0, False),
            (f"{tag}_v10_03_exterior_harrison_nw_eevee.png", (bmin.x - 0.95 * span, bmax.y + 0.85 * span, ctr.z + 0.55 * span), ctr, 26.0, False),
        ]
        pref = tuple(o.name for o in objs if "3" in o.name or "2" in o.name)
        intr_pos, intr_tgt = _find_interior_viewpoint(objs, pref, local_angle_rad)
        shots.append((f"{tag}_v10_04_interior_corridor_eevee.png", intr_pos, intr_tgt, 26.0, True))
    scene.collection.objects.link(sun)

    for fname, pos, tgt, lens, add_fill in shots:
        fill_obj = None
        if add_fill:
            fd = bpy.data.lights.new("QA_BLDG_InteriorFill", type="POINT")
            fd.energy = 350.0
            fd.use_shadow = False
            fd.shadow_soft_size = 1.5
            fill_obj = bpy.data.objects.new("QA_BLDG_InteriorFill", fd)
            pv, tv = Vector(pos), Vector(tgt)
            fill_obj.location = pv + (tv - pv).normalized() * 2.0
            scene.collection.objects.link(fill_obj)
        _aim(cam_o, pos, tgt, lens)
        scene.render.filepath = str(qa_dir / fname)
        bpy.ops.render.render(write_still=True)
        print("RENDERED_QA:", scene.render.filepath, flush=True)
        if fill_obj is not None:
            bpy.data.objects.remove(fill_obj, do_unlink=True)


def main() -> int:
    args = parse_args()
    bldg = args.building.strip().upper()
    assert bldg in ("MAIN_INFRA", "PE", "MAIN", "EDS", "CHTM", "BRS"), f"Unsupported building for this pipeline: {bldg}"
    profile = load_building_profile(bldg)
    in_blend = pathlib.Path(args.input_blend or BASELINE_BLEND)
    out_blend = pathlib.Path(args.output_blend or profile["defaultOutputBlend"])
    qa_dir = pathlib.Path(args.qa_dir or profile["defaultQaDir"])

    bpy.ops.wm.open_mainfile(filepath=str(in_blend))
    scene = bpy.context.scene

    targets = filter_target_objects(list(bpy.data.objects), profile)
    assert targets, f"No objects matched profile {bldg}"
    target_names = {o.name for o in targets}

    # Link kept targets directly to scene.collection BEFORE removing sub-collections
    for o in list(bpy.data.objects):
        if o.name not in target_names:
            bpy.data.objects.remove(o, do_unlink=True)
        elif o.name not in scene.collection.objects:
            scene.collection.objects.link(o)
    for col in list(bpy.data.collections):
        if col != scene.collection:
            bpy.data.collections.remove(col)
    if bldg == "MAIN_INFRA":
        _load_main_infra_studio_fixed_assembly(scene)
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)

    objs = filter_target_objects(list(bpy.data.objects), profile)
    print(f"{bldg}_ISOLATED count={len(objs)} names={[o.name for o in objs]}", flush=True)

    before_stats = {o.name: _measure_mesh_stats(o) for o in objs}
    floor_pat = re.compile(profile["floorRegex"], re.IGNORECASE)
    d15_before = _count_d15_overlaps(objs)
    if bldg == "MAIN_INFRA" and bpy.data.objects.get("Main_Infrustructure_Building") is not None:
        mi_z_before = _main_infra_zband_summary(bpy.data.objects["Main_Infrustructure_Building"])
    else:
        mi_z_before = {}

    if not args.no_render and bldg != "MAIN_INFRA":
        _render_before_solid(scene, bldg, objs, qa_dir)

    pbr_mats = _append_campus_pbr_materials()
    fallback_total = 0
    for o in objs:
        fallback_total += _remap_object_materials(o, pbr_mats)
        if o.name in ("Sciene_A_Floor_plan_6_obj", "Main_Infra_Roof_Ceiling"):
            _apply_sciene_a_roof_split(o, pbr_mats, 65.5 if o.name == "Main_Infra_Roof_Ceiling" else 64.5)
        if bldg == "MAIN_INFRA" and o.name in ("Main_Infrustructure_West_Connector", "Main_Infrustructure_Building"):
            _unify_main_infra_harrison_wall_texture(o, pbr_mats)
    assert fallback_total == 0, f"{bldg}: {fallback_total} unclassified material fallback warnings!"
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)

    if bldg == "MAIN_INFRA" and not args.no_render:
        sync_materials_and_colorspaces()
        m_local_inv = (
            Matrix.Translation(Vector((-56.996, 612.358, 0.0)))
            @ Matrix.Rotation(-math.atan(1.0 / 3.0), 4, "Z")
        ).inverted()
        _render_single_eevee_trace(
            scene,
            qa_dir / "mi_v26_trace_01_orange_outline_before_eevee.png",
            m_local_inv @ Vector((-214.0, 100.5, 42.5)),
            m_local_inv @ Vector((-203.0, 93.2, 38.6)),
            32.0,
        )

    if bldg == "MAIN_INFRA":
        wc_obj = bpy.data.objects.get("Main_Infrustructure_West_Connector")
        if wc_obj is not None:
            _strip_west_connector_outside_orange_outline(wc_obj, pbr_mats)
        bld_obj = bpy.data.objects.get("Main_Infrustructure_Building")
        if bld_obj is not None:
            _add_clean_harrison_lower_retaining_wall(bld_obj, pbr_mats)

    chain_res = run_building_handler_chain(objs, profile, run_uvs=True, run_graft=False)
    print(f"{bldg}_H06_FINS:", chain_res["fins"], flush=True)
    if chain_res.get("plenum"):
        print(f"{bldg}_H06_PLENUM:", chain_res["plenum"], flush=True)
    print(f"{bldg}_H05_D15:", chain_res["h05"], flush=True)

    d15_after = _count_d15_overlaps(objs)
    print(f"{bldg}_D15_OVERLAP_METRICS: same {d15_before[0]}->{d15_after[0]} cross {d15_before[1]}->{d15_after[1]}", flush=True)

    area_limit = float(profile.get("areaRegressionLimit", 0.050))
    for o in objs:
        aft = _measure_mesh_stats(o)
        bef = before_stats[o.name]
        rel_area_diff = abs(aft["area_m2"] - bef["area_m2"]) / max(bef["area_m2"], 1e-6)
        bbox_drift = max(
            *(abs(aft["bmin"][k] - bef["bmin"][k]) for k in range(3)),
            *(abs(aft["bmax"][k] - bef["bmax"][k]) for k in range(3)),
        )
        if not (bldg == "MAIN_INFRA" and o.name in ("Main_Infrustructure_West_Connector", "Main_Infrustructure_Building")):
            if bef["area_m2"] >= 25.0:
                assert rel_area_diff < area_limit, f"{o.name}: area regression {rel_area_diff:.5f} >= {area_limit}"
                assert bbox_drift <= 0.020, f"{o.name}: bbox drift {bbox_drift:.4f}m"
            elif bef["area_m2"] > 1.0:
                assert abs(aft["area_m2"] - bef["area_m2"]) < 2.0, f"{o.name}: small-obj area delta"
                assert bbox_drift <= 0.020, f"{o.name}: bbox drift {bbox_drift:.4f}m"
        print(
            f"{bldg}_FLOOR_{o.name}: polys {bef['polys']}->{aft['polys']} "
            f"edges {bef['edges']}->{aft['edges']} copl2 {bef['copl2']}->{aft['copl2']} "
            f"v_coll2 {bef['v_coll2']}->{aft['v_coll2']} sharp {bef['sharp']}->{aft['sharp']} "
            f"h03={chain_res['h03'].get(o.name, {})} h05={chain_res['h05'].get(o.name, {})} "
            f"fins={chain_res['fins'].get(o.name, 0)} area_diff={rel_area_diff:.5f} "
            f"bbox_drift={bbox_drift:.4f}m mats={[m.name for m in o.data.materials]}",
            flush=True,
        )

    if mi_z_before:
        mi_z_after = _main_infra_zband_summary(bpy.data.objects["Main_Infrustructure_Building"])
        for zname, _, _ in MAIN_INFRA_ZBANDS:
            b, a = mi_z_before[zname], mi_z_after[zname]
            top_mats = sorted(a["mats"].items(), key=lambda x: -x[1])[:4]
            print(
                f"MAIN_INFRA_ZBAND {zname}: polys {b['polys']}->{a['polys']} "
                f"area {b['area']:.1f}->{a['area']:.1f} top_mats={top_mats}",
                flush=True,
            )

    sync_materials_and_colorspaces()
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    bpy.ops.file.pack_all()

    stale_cn = sum(1 for o in objs if any("custom_normal" in a.name.lower() for a in o.data.attributes))
    loose_v = 0
    missing_mats = 0
    for o in objs:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        loose_v += sum(1 for v in bm.verts if not v.link_faces)
        bm.free()
        for p in o.data.polygons:
            if p.material_index < 0 or p.material_index >= len(o.data.materials) or o.data.materials[p.material_index] is None:
                missing_mats += 1
        if len(o.data.polygons) > 50:
            assert len({p.material_index for p in o.data.polygons}) >= 2, f"{o.name}: material diversity collapsed!"
    mc_left = sum(1 for m in bpy.data.materials if m.users > 0 and not m.name.startswith("PBR_"))
    unpacked = sum(1 for im in bpy.data.images if im.packed_file is None and im.source == "FILE")

    # Guarantee 0 saved lights/world
    for lo in [o for o in bpy.data.objects if o.type == "LIGHT"]:
        bpy.data.objects.remove(lo, do_unlink=True)
    scene.world = None

    assert stale_cn == 0 and loose_v == 0 and missing_mats == 0 and mc_left == 0 and unpacked == 0
    print(
        f"{bldg}_QA_GATE_PASS objects={len(objs)} mats_in_use={len([m for m in bpy.data.materials if m.users > 0])} "
        f"custom_normals=0 loose_verts=0 missing_mats=0 mc_left=0 unpacked=0 lights=0 world=0",
        flush=True,
    )

    _set_material_preview_viewports()
    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    print(f"SAVED_{bldg}_BLEND:", out_blend, flush=True)

    if not args.no_render:
        _render_after_qa_suite(scene, bldg, objs, qa_dir, float(profile.get("localAngleRad", 0.0)))
    print(f"ALL_{bldg}_DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
