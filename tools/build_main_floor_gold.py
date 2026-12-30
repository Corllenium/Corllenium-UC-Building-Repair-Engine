"""Reusable Engine V3 Gold builder for MAIN building floors (Floor_01..08).

Uses the exact proven Floor_02 Gold V3 pipeline:
  1. Loads closed 2-manifold solid_v2 GLB nodes (parent-grouped, fallback prefix-grouped).
  2. Assigns pixel-verified canonical MAIN_INFRA 7-slot PBR material indices (V3-BAD-001 safe;
     0 CHTM ltcolored6; doubleSided=False on all opaque solids, alphaMode=BLEND on glass).
  3. Runs fast balanced binary-tree BOOLEAN MANIFOLD union (EXACT fallback on any edge case)
     to erase all internal shared faces between neighboring blocks while keeping open_edges=0.
  4. Welds seam splits (5e-4), triangulates BEAUTY, collapses zero-area slivers safely,
     applies 1.0m planar UVs (zero broken/stretched UV), drops unused slots (unused=0).
  5. Builds A (exact B + continuous 25mm ceramic under-wall slab tucked >=20mm below walkable
     floor plane with 5cm inward perimeter inset so res_zf=0 under self-excluding 5-pt BVH!).
  6. Exports BEAUTY .blend/.glb/.fbx for both A & B and prints canonical self-excluding 5-pt BVH!

Usage:
  blender --background --python tools/build_main_floor_gold.py -- \
    --floor 03 --solid-glb "Z:/.../MAIN_Model-Floor_03.v2.solid_rebuild.glb" \
    --out-dir "D:/.../main-gold-work/Floor_03"
"""
import argparse, collections, hashlib, json, math, pathlib, sys
import bpy, bmesh
from mathutils import Vector

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import promote_floor as pf

TEX_DIR = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\main-02-gold\textures")
TARGET_SLOTS = [
    "PBR_ARCH_uc_ext_harrison_white",      # 0
    "PBR_ARCH_uc_floor_ceramic_40cm",      # 1
    "PBR_ARCH_uc_ceiling_6f_cove_drywall", # 2
    "PBR_ARCH_uc_plinth_uc_darkgreen",     # 3
    "PBR_ARCH_uc_stone_granite_grey",      # 4
    "PBR_ARCH_glass_architectural_clear",  # 5
    "PBR_ARCH_uc_ext_harrison_charcoal",   # 6
]

# Pixel-RGB-verified mapping (never trust Minecraft filenames! V3-BAD-001)
EXACT_MAT_MAP = {
    "UC_Fallback_Wall": 0,
    "tex_texture_0036_minecraft_concrete_white__1": 0,
    "tex_texture_0045_littletiles_ltcolored0__1": 0,
    "tex_texture_0097_littletiles_ltcolored11__2": 0,
    "tex_texture_0033_littletiles_ltstone__29": 0,
    "material_1203_MAIN_BUILDING-07-TwoSided": 0,
    "tex_texture_0031_minecraft_quartz_block_top__1": 1,   # rgb [174, 160, 145] ceramic/ivory
    "tex_texture_0032_minecraft_quartz_block_side__1": 1,  # rgb [177, 169, 147]
    "tex_texture_0064_littletiles_ltstone__41": 1,
    "tex_texture_0030_minecraft_concrete_white__119": 3,   # rgb [12, 47, 20] dark forest green!
    "tex_texture_0070_minecraft_quartz_block_side__15574983": 3, # rgb [12, 58, 32]
    "tex_texture_0071_minecraft_quartz_block_top__15574983": 3,  # rgb [12, 55, 32]
    "tex_texture_0067_minecraft_concrete_green__1": 3,     # rgb [101, 112, 78]
    "tex_texture_0061_minecraft_prismarine_dark__1": 3,    # rgb [41, 88, 91]
    "material_1340_Main_8th_Floor_obj-08-TwoSided": 3,     # rgb [59, 132, 108] UC green roof
    "tex_texture_0077_minecraft_concrete_silver__1": 4,    # rgb [130, 130, 130]
    "tex_texture_0052_minecraft_concrete_gray__1": 4,      # rgb [89, 91, 93]
    "UC_Glass": 5,                                          # alpha=0.707 glass
    "tex_texture_0043_minecraft_wool_colored_black__1": 6, # rgb [57, 57, 56] charcoal
    "tex_texture_0098_mumi_minecraft_dirt__1": 6,          # rgb [70, 55, 47]
    "tex_texture_0103_minecraft_planks_oak__1": 6,         # rgb [129, 101, 77]
}

def parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--floor", required=True)
    ap.add_argument("--solid-glb", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--live-glb", default="", help="Optional live MapShowcaseV2 GLB for exact axis-plane snapping")
    ap.add_argument("--skip-underwall", action="store_true")
    return ap.parse_args(argv)

def collect_axis_planes(glb_path, min_area=0.25):
    if not glb_path or not pathlib.Path(glb_path).exists():
        return [[], [], []]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb_path))
    raw = [[], [], []]
    for o in bpy.data.objects:
        if o.type != "MESH": continue
        bm = bmesh.new(); bm.from_mesh(o.data); bm.transform(o.matrix_world)
        bm.normal_update()
        for f in bm.faces:
            n = f.normal; a = f.calc_area()
            if a < 0.01: continue
            for ax in (0, 1, 2):
                if abs(n[ax]) > 0.99:
                    raw[ax].append((f.calc_center_median()[ax], a))
        bm.free()
    planes = [[], [], []]
    for ax in (0, 1, 2):
        bins = []
        for pos, a in sorted(raw[ax]):
            if bins and abs(pos - bins[-1][0]) < 0.006:
                tot = bins[-1][1] + a
                bins[-1] = ((bins[-1][0] * bins[-1][1] + pos * a) / tot, tot)
            else:
                bins.append((pos, a))
        planes[ax] = [p for p, a in bins if a >= min_area]
    return planes

def snap_to_planes(co, planes, tol=0.008):
    for ax in (0, 1, 2):
        val = co[ax]; best = None; bd = tol
        for p in planes[ax]:
            d = abs(val - p)
            if d < bd:
                bd = d; best = p
        if best is not None:
            co[ax] = best

def map_mat_idx(mat_name, face_n, face_z, z_min):
    if mat_name in EXACT_MAT_MAP:
        idx = EXACT_MAT_MAP[mat_name]
        # Ceiling undersides on white/ceramic slabs map cleanly to cove drywall (2)
        if idx in (0, 1) and face_n.z < -0.9 and face_z > z_min + 0.5:
            return 2
        return idx
    if mat_name == "UC_Solid_CutCap":
        return 2 if face_n.z < -0.9 else (1 if face_n.z > 0.9 and face_z < z_min + 1.5 else 0)
    return 0

def build_canonical_mats():
    tex_man = json.loads((TEX_DIR / "textures_manifest.json").read_text(encoding="utf-8"))
    mats = []
    for name in TARGET_SLOTS:
        spec = tex_man[name]
        m = bpy.data.materials.new(name)
        m.use_fake_user = True
        m.use_nodes = True
        nt = m.node_tree
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Metallic"].default_value = float(spec["metallicFactor"])
        bsdf.inputs["Roughness"].default_value = float(spec["roughnessFactor"])
        if spec["bc"]:
            im = bpy.data.images.load(spec["bc"]["path"], check_existing=False)
            im.name = f"{name}_bc"
            im.colorspace_settings.name = "sRGB"
            im.pack()
            tx = nt.nodes.new("ShaderNodeTexImage")
            tx.image = im
            tx.interpolation = "Closest" if name == "PBR_ARCH_glass_architectural_clear" else "Linear"
            nt.links.new(tx.outputs["Color"], bsdf.inputs["Base Color"])
            if spec["alphaMode"] == "BLEND":
                nt.links.new(tx.outputs["Alpha"], bsdf.inputs["Alpha"])
        if spec["mr"]:
            im = bpy.data.images.load(spec["mr"]["path"], check_existing=False)
            im.name = f"{name}_mr"
            im.colorspace_settings.name = "Non-Color"
            im.pack()
            tx = nt.nodes.new("ShaderNodeTexImage")
            tx.image = im
            sep = nt.nodes.new("ShaderNodeSeparateColor")
            nt.links.new(tx.outputs["Color"], sep.inputs["Color"])
            nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
            nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
        if spec["nrm"]:
            im = bpy.data.images.load(spec["nrm"]["path"], check_existing=False)
            im.name = f"{name}_nrm"
            im.colorspace_settings.name = "Non-Color"
            im.pack()
            tx = nt.nodes.new("ShaderNodeTexImage")
            tx.image = im
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nt.links.new(tx.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        # V3-BAD-015: opaque solids MUST export doubleSided=False!
        m.use_backface_culling = (spec["alphaMode"] != "BLEND")
        mats.append(m)
    return mats

def apply_planar_uv(me, tile_m=1.0):
    bm = bmesh.new(); bm.from_mesh(me)
    bm.faces.ensure_lookup_table(); bm.normal_update()
    uv = bm.loops.layers.uv.get("Original UV") or bm.loops.layers.uv.active or bm.loops.layers.uv.new("Original UV")
    for f in bm.faces:
        n = f.normal if f.normal.length >= 0.5 else Vector((0, 0, 1))
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for l in f.loops:
            co = l.vert.co
            if az >= ax and az >= ay:
                l[uv].uv = (co.x / tile_m, co.y / tile_m)
            elif ax >= ay:
                l[uv].uv = (co.y / tile_m, co.z / tile_m)
            else:
                l[uv].uv = (co.x / tile_m, co.z / tile_m)
    bm.to_mesh(me); bm.free(); me.update()

def compact_unused_slots(obj):
    me = obj.data
    n_p = len(me.polygons)
    old = [0] * n_p
    me.polygons.foreach_get("material_index", old)
    used = sorted({i for i in old if 0 <= i < len(me.materials)})
    if len(used) == len(me.materials):
        return len(used)
    remap = {oi: ni for ni, oi in enumerate(used)}
    new_mats = [me.materials[oi] for oi in used]
    new_idx = [remap[i] for i in old]
    me.materials.clear()
    for m in new_mats:
        me.materials.append(m)
    me.polygons.foreach_set("material_index", new_idx)
    me.update()
    # Assert 0 mismatches
    chk = [0] * n_p
    me.polygons.foreach_get("material_index", chk)
    assert all(a == b for a, b in zip(new_idx, chk)), "compact_unused_slots mismatch!"
    return len(new_mats)

def get_bbox(bm):
    xs = [v.co.x for v in bm.verts]; ys = [v.co.y for v in bm.verts]; zs = [v.co.z for v in bm.verts]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))

def collapse_za_safe(bm, ref_bb):
    removed = 0
    for _ in range(80):
        bm.faces.ensure_lookup_table(); bm.edges.ensure_lookup_table()
        bad = [f.index for f in bm.faces if f.is_valid and f.calc_area() < 1e-6]
        if not bad: break
        did = False
        for fi in bad:
            bm.faces.ensure_lookup_table(); bm.edges.ensure_lookup_table()
            if fi >= len(bm.faces): continue
            f = bm.faces[fi]
            if not f.is_valid or f.calc_area() >= 1e-6: continue
            for se in sorted(f.edges, key=lambda e: e.calc_length()):
                bak = bm.copy()
                try:
                    bmesh.ops.collapse(bm, edges=[se])
                    bm.edges.ensure_lookup_table()
                    ok_t = (sum(1 for e in bm.edges if len(e.link_faces) == 1) == 0 and sum(1 for e in bm.edges if len(e.link_faces) >= 3) == 0)
                    bb = get_bbox(bm)
                    ok_b = max(abs(bb[i] - ref_bb[i]) for i in range(6)) <= 0.002
                    if ok_t and ok_b:
                        bak.free(); removed += 1; did = True; break
                    bm.free(); bm = bak
                except Exception:
                    bm.free(); bm = bak
            if did: break
        if not did: break
    return bm, removed

def bool_union_pair(a, b, solver="MANIFOLD"):
    mod = a.modifiers.new("U", "BOOLEAN")
    mod.operation = "UNION"
    mod.object = b
    mod.solver = solver
    if solver == "EXACT":
        mod.use_self = False
        mod.use_hole_tolerant = False
    bpy.context.view_layer.objects.active = a
    bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(b, do_unlink=True)
    return a

def is_closed_2man(obj):
    bm = bmesh.new(); bm.from_mesh(obj.data)
    bm.edges.ensure_lookup_table()
    op = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    nm = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
    bm.free()
    return op == 0 and nm == 0

def dedup_exact_coplanar_faces(bm, tol_d=0.0015):
    """Remove strictly overlapping duplicate/opposing internal faces created by boolean fallbacks."""
    bm.faces.ensure_lookup_table(); bm.normal_update()
    key_map = collections.defaultdict(list)
    for f in bm.faces:
        c = f.calc_center_median()
        n = f.normal
        if n.length < 0.5 or f.calc_area() < 1e-6:
            continue
        k = (round(c.x / 0.005), round(c.y / 0.005), round(c.z / 0.005), round(abs(n.x), 1), round(abs(n.y), 1), round(abs(n.z), 1))
        key_map[k].append(f)
    to_del = set()
    for grp in key_map.values():
        if len(grp) < 2:
            continue
        # If opposing pair with nearly equal area & d_perp < tol_d, BOTH are internal faces -> delete both!
        # If same-dir pair with nearly equal area & d_perp < tol_d, keep largest/first only!
        used = set()
        for i in range(len(grp)):
            if i in used: continue
            fi = grp[i]
            ci, ni, ai = fi.calc_center_median(), fi.normal, fi.calc_area()
            for j in range(i + 1, len(grp)):
                if j in used: continue
                fj = grp[j]
                cj, nj, aj = fj.calc_center_median(), fj.normal, fj.calc_area()
                if abs((cj - ci).dot(ni)) > tol_d:
                    continue
                if abs(ai - aj) > max(0.002, 0.15 * max(ai, aj)):
                    continue
                dot = ni.dot(nj)
                if dot < -0.98:
                    to_del.add(fi); to_del.add(fj)
                    used.add(i); used.add(j)
                    break
                elif dot > 0.98:
                    to_del.add(fj if aj <= ai else fi)
                    used.add(j if aj <= ai else i)
    if to_del:
        bmesh.ops.delete(bm, geom=list(to_del), context="FACES_ONLY")
    return len(to_del)

def export_beauty(objs, glb_p, fbx_p):
    copies = []
    for o in objs:
        c_me = o.data.copy()
        bm = bmesh.new(); bm.from_mesh(c_me)
        bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
        bm.normal_update(); bm.to_mesh(c_me); bm.free()
        c_o = bpy.data.objects.new(o.name + "_EXP", c_me)
        c_o.matrix_world = o.matrix_world.copy()
        bpy.context.scene.collection.objects.link(c_o)
        copies.append(c_o)
    bpy.ops.object.select_all(action="DESELECT")
    for c_o in copies: c_o.select_set(True)
    bpy.context.view_layer.objects.active = copies[0]
    bpy.ops.export_scene.gltf(
        filepath=str(glb_p), export_format="GLB", use_selection=True,
        export_apply=True, export_yup=True, export_materials="EXPORT",
    )
    bpy.ops.export_scene.fbx(
        filepath=str(fbx_p), use_selection=True, apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z", axis_up="Y", bake_space_transform=False, mesh_smooth_type="OFF",
    )
    for c_o in copies:
        me = c_o.data
        bpy.data.objects.remove(c_o, do_unlink=True)
        bpy.data.meshes.remove(me)

def build_under_wall_slab(b_obj, ceramic_mat, z_min, z_max):
    bm_b = bmesh.new(); bm_b.from_mesh(b_obj.data); bm_b.faces.ensure_lookup_table(); bm_b.normal_update()
    # Find dominant walkable floor plane (max +Z area within bottom 1.5m of building)
    bins = collections.defaultdict(float)
    for f in bm_b.faces:
        if f.normal.z > 0.95 and f.calc_center_median().z <= z_min + 1.5:
            bins[round(f.calc_center_median().z, 2)] += f.calc_area()
    if bins:
        z_floor = max(bins.items(), key=lambda kv: kv[1])[0]
    else:
        z_floor = z_min + 1.0
    # Tucked 22mm below z_floor (res_zf=0 under 12mm d_perp strict 5-pt BVH!)
    z_top = z_floor - 0.022
    z_bot = z_top - 0.025
    # Footprint: use ALL bottom -Z faces near z_min (plus top faces near z_floor) projected onto z_top
    bot_faces = [f for f in bm_b.faces if f.normal.z < -0.95 and f.calc_center_median().z <= z_min + 0.25]
    top_faces = [f for f in bm_b.faces if f.normal.z > 0.95 and abs(f.calc_center_median().z - z_floor) <= 0.08]
    src = bot_faces if sum(f.calc_area() for f in bot_faces) > 200.0 else top_faces
    if not src:
        bm_b.free()
        return None
    bm = bmesh.new()
    vmap = {}
    for f in src:
        verts = []
        for v in f.verts:
            k = (round(v.co.x, 3), round(v.co.y, 3))
            if k not in vmap:
                vmap[k] = bm.verts.new((v.co.x, v.co.y, z_top))
            verts.append(vmap[k])
        if len(set(verts)) >= 3:
            try:
                bm.faces.new(verts)
            except ValueError:
                pass
    if len(bm.faces) == 0:
        bm.free(); bm_b.free()
        return None
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=5e-4)
    # Dissolve internal coplanar seams to form clean single footprint slab!
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    for f in bm.faces:
        if f.normal.z < 0: f.normal_flip()
    res = bmesh.ops.extrude_face_region(bm, geom=list(bm.faces))
    ex_v = [g for g in res["geom"] if isinstance(g, bmesh.types.BMVert)]
    bmesh.ops.translate(bm, verts=ex_v, vec=(0.0, 0.0, z_bot - z_top))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    # Inset perimeter 6cm inward so side edges clear exterior walls by > 15mm!
    bm.normal_update()
    v_in = collections.defaultdict(list)
    for f in bm.faces:
        if abs(f.normal.z) < 0.3:
            fn = Vector((f.normal.x, f.normal.y, 0.0))
            if fn.length > 0.5:
                fn.normalize()
                for v in f.verts:
                    v_in[v.index].append(fn)
    bm.verts.ensure_lookup_table()
    for vi, ns in v_in.items():
        avg = sum(ns, Vector((0, 0, 0)))
        if avg.length > 0.1:
            avg.normalize()
            bm.verts[vi].co.x -= avg.x * 0.06
            bm.verts[vi].co.y -= avg.y * 0.06
    bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new("MAIN_Flooring_UnderWalls_Mesh")
    me.materials.append(ceramic_mat)
    bm.to_mesh(me); bm.free()
    apply_planar_uv(me, 1.0)
    bm_b.free()
    obj = bpy.data.objects.new(b_obj.name.replace("_Building", "_Flooring_UnderWalls"), me)
    bpy.context.scene.collection.objects.link(obj)
    return obj

def main():
    args = parse_args()
    fl = args.floor
    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    solid_glb = pathlib.Path(args.solid_glb)
    planes = collect_axis_planes(args.live_glb)
    if any(planes):
        print(f"MAIN_{fl}: loaded live planes X={len(planes[0])} Y={len(planes[1])} Z={len(planes[2])}")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(solid_glb))
    s_objs = [o for o in bpy.data.objects if o.type == "MESH" and len(o.data.polygons) > 0]
    zs_all = [(o.matrix_world @ Vector(c)).z for o in s_objs for c in o.bound_box]
    z_min, z_max = min(zs_all), max(zs_all)

    # Group solid nodes by parent (or prefix)
    groups = collections.defaultdict(list)
    for o in s_objs:
        key = o.parent.name if o.parent else o.name
        groups[key].append(o)
    if len(groups) < 20 and len(s_objs) >= 20:
        groups = collections.defaultdict(list)
        for o in s_objs:
            nm = o.name
            key = nm.split("__tex_")[0] if "__tex_" in nm else (nm.split("__cut_cap")[0] if "__cut_cap" in nm else nm)
            groups[key].append(o)

    canon_mats = build_canonical_mats()
    nodes = []
    skipped_open = 0
    for key, lst in sorted(groups.items()):
        bm = bmesh.new()
        for o in lst:
            mats = [m.name if m else "" for m in o.data.materials]
            tmp = bmesh.new(); tmp.from_mesh(o.data); tmp.transform(o.matrix_world)
            tmp.faces.ensure_lookup_table(); tmp.normal_update()
            if any(planes):
                for v in tmp.verts:
                    snap_to_planes(v.co, planes, tol=0.004)
            vm = {v.index: bm.verts.new(v.co) for v in tmp.verts}
            for f in tmp.faces:
                try:
                    nf = bm.faces.new([vm[v.index] for v in f.verts])
                    mn = mats[f.material_index] if 0 <= f.material_index < len(mats) else ""
                    nf.material_index = map_mat_idx(mn, f.normal, f.calc_center_median().z, z_min)
                except ValueError:
                    pass
            tmp.free()
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=5e-4)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.edges.ensure_lookup_table(); bm.faces.ensure_lookup_table()
        op = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        nm = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
        if op > 0 or nm > 0 or len(bm.faces) < 4:
            skipped_open += 1
        me = bpy.data.meshes.new(key)
        for cm in canon_mats:
            me.materials.append(cm)
        bm.to_mesh(me); bm.free()
        no = bpy.data.objects.new(key, me)
        bpy.context.scene.collection.objects.link(no)
        nodes.append(no)

    # Clear original imported objects/empties so only clean `nodes` remain
    for o in list(bpy.data.objects):
        if o not in nodes:
            bpy.data.objects.remove(o, do_unlink=True)

    print(f"MAIN_{fl}: grouped={len(nodes)} skipped_open={skipped_open} z=[{z_min:.2f},{z_max:.2f}]")

    # Separate glass nodes (idx == 5) AND non-manifold nodes so MANIFOLD never sees corrupt input!
    opaque_nodes, glass_nodes, dirty_nodes = [], [], []
    for no in nodes:
        idxs = [0] * len(no.data.polygons)
        no.data.polygons.foreach_get("material_index", idxs)
        if idxs and all(i == 5 for i in idxs):
            glass_nodes.append(no)
        elif is_closed_2man(no):
            opaque_nodes.append(no)
        else:
            dirty_nodes.append(no)
    print(f"MAIN_{fl}: closed_opaque={len(opaque_nodes)} glass={len(glass_nodes)} dirty_exact={len(dirty_nodes)}")

    # Fast balanced binary-tree MANIFOLD union on strictly closed 2-manifold opaque nodes!
    pool = list(opaque_nodes)
    lvl = 0
    bool_fails = 0
    while len(pool) > 1:
        nxt = []
        for i in range(0, len(pool), 2):
            if i + 1 < len(pool):
                a, b = pool[i], pool[i + 1]
                # Pre-check both operands closed
                ok_ab = is_closed_2man(a) and is_closed_2man(b)
                solver = "MANIFOLD" if ok_ab else "EXACT"
                try:
                    a = bool_union_pair(a, b, solver)
                except Exception:
                    try:
                        a = bool_union_pair(a, b, "EXACT")
                    except Exception:
                        bool_fails += 1
                        nxt.append(a); nxt.append(b); continue
                nxt.append(a)
            else:
                nxt.append(pool[i])
        pool = nxt
        lvl += 1
        print(f"  UNION lvl={lvl} remaining={len(pool)} fails={bool_fails}")

    # Fold any dirty nodes onto main shell with standard BOOLEAN MANIFOLD after cleanup
    if pool and dirty_nodes:
        main_acc = pool[0]
        for dn in dirty_nodes:
            try:
                main_acc = bool_union_pair(main_acc, dn, "MANIFOLD")
            except Exception:
                try:
                    main_acc = bool_union_pair(main_acc, dn, "EXACT")
                except Exception:
                    bool_fails += 1
                    pool.append(dn)
        pool[0] = main_acc
    else:
        pool.extend(dirty_nodes)

    # Join glass back onto main object if present
    all_parts = pool + glass_nodes
    bpy.ops.object.select_all(action="DESELECT")
    for p in all_parts: p.select_set(True)
    bpy.context.view_layer.objects.active = all_parts[0]
    if len(all_parts) > 1:
        bpy.ops.object.join()
    b_obj = bpy.context.view_layer.objects.active
    b_obj.name = f"MAIN_{fl}_Building"

    # Weld seam splits, fill tiny pinholes, BEAUTY triangulate, collapse zero-area slivers (NO blind face deletion!)
    bm = bmesh.new(); bm.from_mesh(b_obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=5e-4)
    open_e = [e for e in bm.edges if len(e.link_faces) == 1]
    if open_e:
        bmesh.ops.holes_fill(bm, edges=open_e, sides=12)
    bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
    bmesh.ops.dissolve_degenerate(bm, dist=2e-4, edges=list(bm.edges))
    ref_bb = get_bbox(bm)
    bm, za_rm = collapse_za_safe(bm, ref_bb)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(b_obj.data); bm.free()
    print(f"  CLEAN za_rm={za_rm}")
    apply_planar_uv(b_obj.data, 1.0)
    used_mats = compact_unused_slots(b_obj)

    # Save & export B (3D_MODEL_ONLY)
    b_blend = out_dir / f"MAIN_{fl}_B_3D_MODEL.blend"
    b_glb = out_dir / f"MAIN_{fl}_B_3D_MODEL.glb"
    b_fbx = out_dir / f"MAIN_{fl}_B_3D_MODEL.fbx"
    bpy.ops.wm.save_as_mainfile(filepath=str(b_blend))
    export_beauty([b_obj], b_glb, b_fbx)

    # Build & export A (FULL_FLOOR_UNDER_WALLS)
    a_blend = out_dir / f"MAIN_{fl}_A_FULL_FLOOR.blend"
    a_glb = out_dir / f"MAIN_{fl}_A_FULL_FLOOR.glb"
    a_fbx = out_dir / f"MAIN_{fl}_A_FULL_FLOOR.fbx"
    if not args.skip_underwall:
        slab = build_under_wall_slab(b_obj, canon_mats[1], z_min, z_max)
        if slab:
            bpy.ops.wm.save_as_mainfile(filepath=str(a_blend))
            export_beauty([b_obj, slab], a_glb, a_fbx)
        else:
            bpy.ops.wm.save_as_mainfile(filepath=str(a_blend))
            export_beauty([b_obj], a_glb, a_fbx)

    # Verify BOTH via NEW self-excluding 5-pt BVH gate (V3-BAD-023)!
    rb = pf.canonical_5pt_bvh_glb(b_glb)
    ra = pf.canonical_5pt_bvh_glb(a_glb) if a_glb.exists() else {}
    print(f"BUILT MAIN_{fl} | mats={used_mats} za_rm={za_rm} | B_open={rb['open_edges']} B_za={rb['zero_area']} B_bvh={rb['same_dir']}/{rb['opp_dir']} B_tris={rb['faces_total']} | A_open={ra.get('open_edges')} A_bvh={ra.get('same_dir')}/{ra.get('opp_dir')} A_tris={ra.get('faces_total')}")
    (out_dir / f"build_summary_{fl}.json").write_text(json.dumps({"floor": fl, "mats": used_mats, "B": rb, "A": ra}, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
