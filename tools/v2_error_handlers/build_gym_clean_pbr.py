"""Extract GYM floors from Baseline v1.0.0, remap all 91 Minecraft slots to ARCHI-matched & UC-Ref PBR, run V2 handlers, save & render QA."""
from __future__ import annotations

import math
import pathlib
import sys
import bmesh
import bpy
from mathutils import Vector

THIS_DIR = pathlib.Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from h02_clean_flat_walls_and_tetris_seams import count_sharp_edges  # noqa: E402
from h04_local_uvs_and_solid_colors import sync_materials_and_colorspaces  # noqa: E402
from run_v2_handlers import (  # noqa: E402
    load_building_profile,
    run_building_handler_chain,
    signed_poly_area_m2,
    world_bbox,
)

BASELINE_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Campus-Buildings-Only-IndoorNav-v1.0.0-Baseline-20261207.blend"
)
ARCHI_V23_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Architecture-Only-BaselineV1-PatchedClean-PBR-v2.3.0-20261208.blend"
)
OUT_BLEND = pathlib.Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Gymnasium-Only-BaselineV1-CleanPBR-v1.0.0-20261208.blend"
)
QA_DIR = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\gym_v10_handlers\qa")
SAGE_DIR = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\TexturePacks\UC-Campus-v1\materials\uc_accent_uc_sagegreen"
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

GYM_OBJECT_NAMES = {
    "Gymnasium_1st_Floor",
    "Gymnasium_2nd_floor_obj",
    "Gymnasium_3rd_floor_obj",
    "Gymnasium_4th_floor_obj",
    "Gymnasium_5th_floor_and_roof",
}


def _find_normal_map_image(mat: bpy.types.Material | None) -> bpy.types.Image | None:
    if mat is None or not mat.node_tree:
        return None
    for n in mat.node_tree.nodes:
        if n.type == "TEX_IMAGE" and n.image is not None:
            nm = (n.image.filepath or n.image.name).lower()
            if "normal" in nm:
                return n.image
    return None


def _attach_subtle_normal(nt: bpy.types.NodeTree, bsdf: bpy.types.Node, norm_img: bpy.types.Image | None, strength: float = 0.15) -> None:
    if norm_img is None:
        return
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = norm_img
    tex.location = (-520, -240)
    nmap = nt.nodes.new("ShaderNodeNormalMap")
    nmap.inputs["Strength"].default_value = strength
    nmap.location = (-240, -240)
    nt.links.new(tex.outputs["Color"], nmap.inputs["Color"])
    nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])


def _build_gym_pbr_materials() -> dict[str, bpy.types.Material]:
    mats: dict[str, bpy.types.Material] = {}
    with bpy.data.libraries.load(str(ARCHI_V23_BLEND), link=False) as (data_from, data_to):
        data_to.materials = [m for m in ARCHI_MAT_NAMES if m in data_from.materials]

    for name in ARCHI_MAT_NAMES:
        m = bpy.data.materials.get(name)
        assert m is not None, f"Failed to append {name} from {ARCHI_V23_BLEND}"
        mats[name] = m

    # 1. PBR_GYM_uc_accent_uc_sagegreen (Tier1 UC sage-green metal/concrete roof sheet)
    sage = bpy.data.materials.new("PBR_GYM_uc_accent_uc_sagegreen")
    sage.use_nodes = True
    st = sage.node_tree
    st.nodes.clear()
    sout = st.nodes.new("ShaderNodeOutputMaterial")
    sbsdf = st.nodes.new("ShaderNodeBsdfPrincipled")
    sbsdf.inputs["Metallic"].default_value = 0.25
    if "Coat Weight" in sbsdf.inputs:
        sbsdf.inputs["Coat Weight"].default_value = 0.10
    st.links.new(sbsdf.outputs["BSDF"], sout.inputs["Surface"])

    alb_p = SAGE_DIR / "albedo.png"
    rgh_p = SAGE_DIR / "roughness.png"
    nrm_p = SAGE_DIR / "normal.png"
    if alb_p.is_file():
        img_a = bpy.data.images.load(str(alb_p), check_existing=True)
        img_a.colorspace_settings.name = "sRGB"
        na = st.nodes.new("ShaderNodeTexImage")
        na.image = img_a
        na.location = (-400, 260)
        st.links.new(na.outputs["Color"], sbsdf.inputs["Base Color"])
    else:
        sbsdf.inputs["Base Color"].default_value = (0.14, 0.34, 0.25, 1.0)
    if rgh_p.is_file():
        img_r = bpy.data.images.load(str(rgh_p), check_existing=True)
        img_r.colorspace_settings.name = "Non-Color"
        nr = st.nodes.new("ShaderNodeTexImage")
        nr.image = img_r
        nr.location = (-400, 0)
        st.links.new(nr.outputs["Color"], sbsdf.inputs["Roughness"])
    else:
        sbsdf.inputs["Roughness"].default_value = 0.42
    if nrm_p.is_file():
        img_n = bpy.data.images.load(str(nrm_p), check_existing=True)
        img_n.colorspace_settings.name = "Non-Color"
        _attach_subtle_normal(st, sbsdf, img_n, 0.70)
    mats["PBR_GYM_uc_accent_uc_sagegreen"] = sage

    # 2. PBR_GYM_steel_truss_darkgreen (dark forest-green painted structural steel)
    truss = mats["PBR_ARCH_uc_metal_anodized_dark"].copy()
    truss.name = "PBR_GYM_steel_truss_darkgreen"
    if truss.node_tree:
        tbsdf = next((n for n in truss.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if tbsdf:
            bc = tbsdf.inputs.get("Base Color")
            if bc:
                for lk in list(bc.links):
                    truss.node_tree.links.remove(lk)
                bc.default_value = (0.014, 0.055, 0.032, 1.0)
            if "Metallic" in tbsdf.inputs:
                for lk in list(tbsdf.inputs["Metallic"].links):
                    truss.node_tree.links.remove(lk)
                tbsdf.inputs["Metallic"].default_value = 0.65
            if "Roughness" in tbsdf.inputs and not tbsdf.inputs["Roughness"].is_linked:
                tbsdf.inputs["Roughness"].default_value = 0.36
    mats["PBR_GYM_steel_truss_darkgreen"] = truss

    # 3. PBR_GYM_court_wood_varnished (basketball court hardwood maple/oak)
    court_w = mats["PBR_ARCH_uc_room_wood_plank_warm"].copy()
    court_w.name = "PBR_GYM_court_wood_varnished"
    if court_w.node_tree:
        wt = court_w.node_tree
        wbsdf = next((n for n in wt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if wbsdf:
            if "Coat Weight" in wbsdf.inputs:
                wbsdf.inputs["Coat Weight"].default_value = 0.35
            if "Coat Roughness" in wbsdf.inputs:
                wbsdf.inputs["Coat Roughness"].default_value = 0.14
            ri = wbsdf.inputs.get("Roughness")
            if ri:
                if ri.is_linked:
                    src = ri.links[0].from_socket
                    wt.links.remove(ri.links[0])
                    mul = wt.nodes.new("ShaderNodeMath")
                    mul.operation = "MULTIPLY"
                    mul.inputs[1].default_value = 0.65
                    mul.location = (-160, 0)
                    wt.links.new(src, mul.inputs[0])
                    wt.links.new(mul.outputs["Value"], ri)
                else:
                    ri.default_value = 0.28
    mats["PBR_GYM_court_wood_varnished"] = court_w

    white_norm = _find_normal_map_image(mats["PBR_ARCH_uc_ext_harrison_white"])

    # 4. PBR_GYM_court_apron_green (emerald sports acrylic)
    apron = bpy.data.materials.new("PBR_GYM_court_apron_green")
    apron.use_nodes = True
    at = apron.node_tree
    at.nodes.clear()
    aout = at.nodes.new("ShaderNodeOutputMaterial")
    absdf = at.nodes.new("ShaderNodeBsdfPrincipled")
    absdf.inputs["Base Color"].default_value = (0.004, 0.165, 0.015, 1.0)
    absdf.inputs["Roughness"].default_value = 0.38
    if "Coat Weight" in absdf.inputs:
        absdf.inputs["Coat Weight"].default_value = 0.15
    at.links.new(absdf.outputs["BSDF"], aout.inputs["Surface"])
    _attach_subtle_normal(at, absdf, white_norm, 0.15)
    mats["PBR_GYM_court_apron_green"] = apron

    # 5. PBR_GYM_court_track_red (terracotta sports track)
    track = bpy.data.materials.new("PBR_GYM_court_track_red")
    track.use_nodes = True
    tt = track.node_tree
    tt.nodes.clear()
    tout = tt.nodes.new("ShaderNodeOutputMaterial")
    tbsdf = tt.nodes.new("ShaderNodeBsdfPrincipled")
    tbsdf.inputs["Base Color"].default_value = (0.20, 0.018, 0.008, 1.0)
    tbsdf.inputs["Roughness"].default_value = 0.40
    tt.links.new(tbsdf.outputs["BSDF"], tout.inputs["Surface"])
    _attach_subtle_normal(tt, tbsdf, white_norm, 0.15)
    mats["PBR_GYM_court_track_red"] = track

    # 6. PBR_GYM_railing_safety_amber (painted safety amber-orange steel handrail)
    rail = bpy.data.materials.new("PBR_GYM_railing_safety_amber")
    rail.use_nodes = True
    rt = rail.node_tree
    rt.nodes.clear()
    rout = rt.nodes.new("ShaderNodeOutputMaterial")
    rbsdf = rt.nodes.new("ShaderNodeBsdfPrincipled")
    rbsdf.inputs["Base Color"].default_value = (0.41, 0.15, 0.005, 1.0)
    rbsdf.inputs["Metallic"].default_value = 0.25
    rbsdf.inputs["Roughness"].default_value = 0.34
    rt.links.new(rbsdf.outputs["BSDF"], rout.inputs["Surface"])
    mats["PBR_GYM_railing_safety_amber"] = rail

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


def _classify_gym_material(mat: bpy.types.Material | None) -> str:
    kind, val = _slot_source_key(mat)
    low = val.lower()
    if kind == "IMG":
        if "3_minecraft_quartz_block_top" in low or "83_minecraft_quartz_block_top" in low:
            return "PBR_ARCH_uc_floor_ceramic_40cm"
        if "4_minecraft_quartz_block_bottom" in low:
            return "PBR_ARCH_uc_ceiling_6f_cove_drywall"
        if any(k in low for k in ("2_minecraft_concrete_white_-1.", "5_minecraft_quartz_block_side", "13_littletiles_ltcolored0_-1")):
            return "PBR_ARCH_uc_ext_harrison_white"
        if any(k in low for k in (
            "0_minecraft_concrete_white_-119",
            "19_minecraft_concrete_white_-155",
            "10_minecraft_concrete_white_-151",
            "21_minecraft_concrete_white_-101",
            "8_minecraft_concrete_white_-150",
        )):
            return "PBR_ARCH_uc_plinth_uc_darkgreen"
        if any(k in low for k in ("16_minecraft_iron_block_-15574983", "12_minecraft_iron_block_-19")):
            return "PBR_GYM_steel_truss_darkgreen"
        if "64_minecraft_planks_oak_-4" in low:
            return "PBR_GYM_court_wood_varnished"
        if any(k in low for k in ("62_minecraft_concrete_white_-16734696", "61_littletiles_ltcolored0_-15357340")):
            return "PBR_GYM_court_apron_green"
        if any(k in low for k in ("18_minecraft_planks_acacia_-2", "22_minecraft_hardened_clay_-1", "24_minecraft_hardened_clay_top_-1")):
            return "PBR_GYM_court_track_red"
        if "63_minecraft_concrete_white_-145" in low:
            return "PBR_GYM_railing_safety_amber"
        if any(k in low for k in ("14_minecraft_glass_white_-1", "30_minecraft_glass_-1")):
            return "PBR_ARCH_glass_architectural_clear"
        if any(k in low for k in (
            "20_minecraft_concrete_gray_-1",
            "28_minecraft_hardened_clay_stained_silver",
            "9_minecraft_hardened_clay_stained_cyan",
            "6_minecraft_sandstone",
            "39_minecraft_sandstone",
            "60_minecraft_sandstone",
        )):
            return "PBR_ARCH_uc_stone_granite_grey"
        print(f"WARN_FALLBACK_IMG: {mat.name if mat else 'NONE'} img={val}")
        return "PBR_ARCH_uc_ext_harrison_white"

    # SOLID
    if low == "#82bdac" or (mat and "mtl_1050" in mat.name.lower()):
        return "PBR_GYM_uc_accent_uc_sagegreen"
    if low in ("#e6e6e6", "#f3f3f3", "#ffffff"):
        return "PBR_ARCH_uc_ext_harrison_white"
    print(f"WARN_FALLBACK_SOLID: {mat.name if mat else 'NONE'} hex={val}")
    return "PBR_ARCH_uc_ext_harrison_white"


def _remap_object_materials(obj: bpy.types.Object, pbr_mats: dict[str, bpy.types.Material]) -> None:
    me = obj.data
    old_mats = list(me.materials)
    unique_names: list[str] = []
    slot_remap: dict[int, int] = {}
    for old_idx, m in enumerate(old_mats):
        target_name = _classify_gym_material(m)
        if target_name not in unique_names:
            unique_names.append(target_name)
        slot_remap[old_idx] = unique_names.index(target_name)

    if len(me.polygons) > 0:
        cur_idx = [0] * len(me.polygons)
        me.polygons.foreach_get("material_index", cur_idx)
        new_idx = [slot_remap.get(i, 0) for i in cur_idx]
    else:
        new_idx = []

    me.materials.clear()
    for name in unique_names:
        me.materials.append(pbr_mats[name])
    if new_idx:
        me.polygons.foreach_set("material_index", new_idx)
    me.update()


def _aim(cam_obj: bpy.types.Object, pos, tgt, lens: float) -> None:
    cam_obj.data.lens = lens
    p = Vector(pos)
    t = Vector(tgt)
    cam_obj.location = p
    cam_obj.rotation_euler = (t - p).to_track_quat("-Z", "Y").to_euler()


def render_gym_qa_suite(scene: bpy.types.Scene, qa_dir: pathlib.Path) -> None:
    qa_dir.mkdir(parents=True, exist_ok=True)
    for o in list(bpy.data.objects):
        if o.name.startswith("QA_GYM_"):
            bpy.data.objects.remove(o, do_unlink=True)

    cam_d = bpy.data.cameras.new("QA_GYM_Cam")
    cam_d.clip_start = 0.5
    cam_d.clip_end = 500.0
    cam_obj = bpy.data.objects.new("QA_GYM_Cam", cam_d)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"

    # 1. Workbench SOLID (MATERIAL) exterior SW
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.type = "SOLID"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "MATERIAL"
    scene.display.shading.show_backface_culling = False
    scene.display.shading.show_shadows = False
    scene.display.shading.show_cavity = True
    _aim(cam_obj, (35.0, -588.0, 58.0), (95.0, -540.0, 46.0), 30.0)
    scene.render.filepath = str(qa_dir / "gym_v10_01_exterior_solid.png")
    bpy.ops.render.render(write_still=True)
    print("RENDERED_QA:", scene.render.filepath, flush=True)

    # EEVEE setup
    scene.render.engine = "BLENDER_EEVEE"
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "None"
        scene.view_settings.exposure = 0.0
        scene.view_settings.gamma = 1.0
    except Exception:
        pass
    scene.render.use_compositing = False
    try:
        scene.use_nodes = False
    except Exception:
        pass
    if hasattr(scene, "eevee") and hasattr(scene.eevee, "shadow_resolution_scale"):
        scene.eevee.shadow_resolution_scale = 0.5

    world = bpy.data.worlds.new("QA_GYM_World")
    scene.world = world
    world.use_nodes = True
    wt = world.node_tree
    wt.nodes.clear()
    wo = wt.nodes.new("ShaderNodeOutputWorld")
    wb = wt.nodes.new("ShaderNodeBackground")
    wb.inputs["Color"].default_value = (0.70, 0.79, 0.90, 1.0)
    wb.inputs["Strength"].default_value = 1.15
    wt.links.new(wb.outputs["Background"], wo.inputs["Surface"])

    s1d = bpy.data.lights.new("QA_GYM_Sun1", type="SUN")
    s1d.energy = 3.2
    s1d.angle = math.radians(2.0)
    s1 = bpy.data.objects.new("QA_GYM_Sun1", s1d)
    s1.rotation_euler = (math.radians(42.0), 0.0, math.radians(-35.0))
    scene.collection.objects.link(s1)

    s2d = bpy.data.lights.new("QA_GYM_Sun2", type="SUN")
    s2d.energy = 1.0
    s2d.angle = math.radians(15.0)
    s2d.use_shadow = False
    s2 = bpy.data.objects.new("QA_GYM_Sun2", s2d)
    s2.rotation_euler = (math.radians(55.0), 0.0, math.radians(145.0))
    scene.collection.objects.link(s2)

    shots = [
        ("gym_v10_02_exterior_eevee.png", (35.0, -588.0, 58.0), (95.0, -540.0, 46.0), 30.0, False),
        ("gym_v10_03_interior_hallway_eevee.png", (84.0, -542.0, 33.2), (105.0, -535.0, 32.8), 26.0, True),
        ("gym_v10_04_court_4f_5f_eevee.png", (78.0, -552.0, 54.0), (102.0, -530.0, 48.0), 26.0, False),
        ("gym_v10_06_corridor_2f_eevee.png", (84.0, -542.0, 38.2), (105.0, -535.0, 37.8), 26.0, True),
    ]
    for fname, pos, tgt, lens, add_fill in shots:
        fill_obj = None
        if add_fill:
            fd = bpy.data.lights.new("QA_GYM_InteriorFill", type="POINT")
            fd.energy = 400.0
            fd.use_shadow = False
            fd.shadow_soft_size = 1.5
            fill_obj = bpy.data.objects.new("QA_GYM_InteriorFill", fd)
            p_vec = Vector(pos)
            t_vec = Vector(tgt)
            fill_obj.location = p_vec + (t_vec - p_vec).normalized() * 2.0
            scene.collection.objects.link(fill_obj)
        _aim(cam_obj, pos, tgt, lens)
        scene.render.filepath = str(qa_dir / fname)
        bpy.ops.render.render(write_still=True)
        print("RENDERED_QA:", scene.render.filepath, flush=True)
        if fill_obj is not None:
            bpy.data.objects.remove(fill_obj, do_unlink=True)

    # 5. Temporary append ARCHI v2.3.0 to render ARCHI <-> GYM connection seam (does NOT modify saved GYM blend)
    with bpy.data.libraries.load(str(ARCHI_V23_BLEND), link=False) as (df, dt):
        dt.objects = [n for n in df.objects if n.startswith("Arch_") or n == "Architecture_emergency_stairs"]
    for obj in dt.objects:
        if obj is not None:
            scene.collection.objects.link(obj)
    _aim(cam_obj, (100.0, -595.0, 56.0), (103.0, -528.0, 44.0), 28.0)
    scene.render.filepath = str(qa_dir / "gym_v10_05_archi_gym_link_eevee.png")
    bpy.ops.render.render(write_still=True)
    print("RENDERED_QA:", scene.render.filepath)


def main() -> int:
    bpy.ops.wm.open_mainfile(filepath=str(BASELINE_BLEND))
    scene = bpy.context.scene

    # Keep ONLY the 5 Gymnasium floor objects, linked directly to scene.collection
    for o in list(bpy.data.objects):
        if o.name not in GYM_OBJECT_NAMES:
            bpy.data.objects.remove(o, do_unlink=True)
        elif o.name not in scene.collection.objects:
            scene.collection.objects.link(o)
    for col in list(bpy.data.collections):
        if col != scene.collection:
            bpy.data.collections.remove(col)
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)

    gym_objs = [o for o in sorted(bpy.data.objects, key=lambda x: x.name) if o.type == "MESH"]
    assert {o.name for o in gym_objs} == GYM_OBJECT_NAMES, f"Unexpected GYM objs: {[o.name for o in gym_objs]}"

    before_stats = {}
    for o in gym_objs:
        bmin, bmax = world_bbox(o)
        before_stats[o.name] = {
            "polys": len(o.data.polygons),
            "edges": len(o.data.edges),
            "sharp": count_sharp_edges(o.data),
            "area_m2": signed_poly_area_m2(o),
            "bmin": bmin,
            "bmax": bmax,
        }

    # Build/append ARCHI-matched & UC-Ref realism PBR materials, remap all 91 raw slots
    pbr_mats = _build_gym_pbr_materials()
    for o in gym_objs:
        _remap_object_materials(o, pbr_mats)
        if o.name == "Gymnasium_5th_floor_and_roof":
            me = o.data
            mats_list = list(me.materials)
            plinth_mat = pbr_mats["PBR_ARCH_uc_plinth_uc_darkgreen"]
            truss_mat = pbr_mats["PBR_GYM_steel_truss_darkgreen"]
            if plinth_mat in mats_list:
                plinth_idx = mats_list.index(plinth_mat)
                if truss_mat not in mats_list:
                    me.materials.append(truss_mat)
                    mats_list = list(me.materials)
                truss_idx = mats_list.index(truss_mat)
                mw = o.matrix_world
                reassigned = 0
                for p in me.polygons:
                    if p.material_index == plinth_idx and (mw @ p.center).z > 54.5:
                        p.material_index = truss_idx
                        reassigned += 1
                me.update()
                print(f"GYM_5F_TRUSS_ZSPLIT: reassigned={reassigned}", flush=True)

    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)

    # Run generalized modular V2 error handlers sequentially for GYM
    profile = load_building_profile("GYM")
    chain_res = run_building_handler_chain(gym_objs, profile, run_uvs=True, run_graft=False)
    print("GYM_H06_FINS:", chain_res["fins"], flush=True)
    print("GYM_H05_D15:", chain_res["h05"], flush=True)

    for o in gym_objs:
        h02_res = chain_res["floors"][o.name]
        area_after = signed_poly_area_m2(o)
        bmin_a, bmax_a = world_bbox(o)
        bef = before_stats[o.name]
        rel_area_diff = abs(area_after - bef["area_m2"]) / max(bef["area_m2"], 1e-6)
        bbox_drift = max(
            *(abs(bmin_a[k] - bef["bmin"][k]) for k in range(3)),
            *(abs(bmax_a[k] - bef["bmax"][k]) for k in range(3)),
        )
        assert rel_area_diff < 0.05, f"{o.name}: area regression {rel_area_diff:.5f}"
        assert bbox_drift <= 0.015, f"{o.name}: bbox drift {bbox_drift:.4f}m"
        print(
            f"GYM_V10_{o.name}: polys {bef['polys']}->{h02_res['polys']} "
            f"edges {bef['edges']}->{h02_res['edges']} sharp {bef['sharp']}->{h02_res['sharp_edges']} "
            f"h03={chain_res['h03'].get(o.name, {})} h05={chain_res['h05'].get(o.name, {})} "
            f"area_diff={rel_area_diff:.5f} bbox_drift={bbox_drift:.4f}m mats={[m.name for m in o.data.materials]}",
            flush=True,
        )

    sync_materials_and_colorspaces()
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    bpy.ops.file.pack_all()

    stale_cn = sum(1 for o in gym_objs if any("custom_normal" in a.name.lower() for a in o.data.attributes))
    loose_v = 0
    missing_mats = 0
    for o in gym_objs:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        loose_v += sum(1 for v in bm.verts if not v.link_faces)
        bm.free()
        for p in o.data.polygons:
            if p.material_index < 0 or p.material_index >= len(o.data.materials) or o.data.materials[p.material_index] is None:
                missing_mats += 1
    mc_left = sum(1 for m in bpy.data.materials if m.users > 0 and not m.name.startswith("PBR_"))
    unpacked = sum(1 for im in bpy.data.images if im.packed_file is None and im.source == "FILE")

    assert stale_cn == 0, f"stale custom_normal: {stale_cn}"
    assert loose_v == 0, f"loose verts: {loose_v}"
    assert missing_mats == 0, f"missing mats: {missing_mats}"
    assert mc_left == 0, f"non-PBR materials left: {mc_left}"
    assert unpacked == 0, f"unpacked images: {unpacked}"

    for o in gym_objs:
        used_slots = {p.material_index for p in o.data.polygons}
        assert len(used_slots) >= 4, f"{o.name}: expected >=4 assigned materials, got {len(used_slots)}"
        mat_face_counts: dict[str, int] = {}
        mats_l = [m.name if m else "" for m in o.data.materials]
        for p in o.data.polygons:
            mn = mats_l[p.material_index]
            mat_face_counts[mn] = mat_face_counts.get(mn, 0) + 1
        if o.name == "Gymnasium_4th_floor_obj":
            for req in (
                "PBR_GYM_court_wood_varnished",
                "PBR_GYM_court_apron_green",
                "PBR_GYM_court_track_red",
                "PBR_ARCH_uc_floor_ceramic_40cm",
                "PBR_ARCH_uc_ceiling_6f_cove_drywall",
            ):
                assert mat_face_counts.get(req, 0) > 0, f"4F missing polygons for {req}"
        if o.name == "Gymnasium_5th_floor_and_roof":
            for req in ("PBR_GYM_uc_accent_uc_sagegreen", "PBR_GYM_steel_truss_darkgreen"):
                assert mat_face_counts.get(req, 0) > 0, f"5F missing polygons for {req}"

    print(f"GYM_QA_GATE_PASS objects={len(gym_objs)} mats_in_use={len([m for m in bpy.data.materials if m.users > 0])} custom_normals=0 loose_verts=0 missing_mats=0 mc_left=0 unpacked=0", flush=True)

    OUT_BLEND.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_BLEND))
    print("SAVED_GYM_BLEND:", OUT_BLEND, flush=True)

    render_gym_qa_suite(scene, QA_DIR)
    print("ALL_GYM_V10_DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
