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
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import promote_floor as pf
import fix_chtm_zero_coplanar_and_edges as zc_mod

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

def _classify_live_mat_rgb(mat):
    """Classify a live GLB material into TARGET_SLOTS index by pixel RGB, alpha & texture cues (V3-BAD-001 safe)."""
    if mat is None:
        return 0
    name_l = (mat.name or "").lower()
    r = g = b = 0.78
    a_avg = 1.0
    a_min = 1.0
    img_name_l = ""
    if mat.use_nodes and mat.node_tree:
        tx = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None)
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if tx and tx.image:
            img_name_l = (tx.image.name or "").lower()
            if len(tx.image.pixels) >= 4:
                px = list(tx.image.pixels)
                n_px = len(px) // 4
                step = max(1, n_px // 1024)
                rs = px[0::4][::step]
                gs = px[1::4][::step]
                bs = px[2::4][::step]
                as_ = px[3::4][::step]
                cnt = max(1, len(rs))
                r = sum(rs) / cnt
                g = sum(gs) / cnt
                b = sum(bs) / cnt
                a_avg = sum(as_) / cnt
                a_min = min(as_)
        elif bsdf is not None:
            bc = bsdf.inputs["Base Color"].default_value
            r, g, b, a_avg = float(bc[0]), float(bc[1]), float(bc[2]), float(bc[3])
            if "Alpha" in bsdf.inputs:
                a_avg = min(a_avg, float(bsdf.inputs["Alpha"].default_value))
            a_min = a_avg
    bm_mode = getattr(mat, "blend_method", "")
    comb = f"{name_l} {img_name_l}"
    if bm_mode == "BLEND" or a_min < 0.85 or a_avg < 0.90 or "glass" in comb:
        return 5
    if (r < 0.10 and g < 0.10 and b < 0.10) or "iron_block" in comb:
        return 6
    if "concrete_green" in comb or (0.25 <= r <= 0.55 and 0.30 <= g <= 0.55 and b < r and g >= r):
        return 4
    if (g > r * 1.4 and g < 0.30) or "concrete_white_-119" in comb:
        return 3
    if "quartz_block" in comb or (r > b + 0.05 and r > 0.50):
        return 1
    return 0


def load_live_reference(glb_path, min_area=0.25):
    """Load live MapShowcaseV2 GLB for axis planes, outer bbox, RGB-classified BVH projection & open glass faces."""
    if not glb_path or not pathlib.Path(glb_path).exists():
        return [[], [], []], None, [], [], None, []
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb_path))
    raw = [[], [], []]
    bm_all = bmesh.new()
    live_f_mi = []
    live_f_n = []
    live_glass_faces = []
    for o in bpy.data.objects:
        if o.type != "MESH" or len(o.data.polygons) == 0:
            continue
        m_cls = [_classify_live_mat_rgb(m) for m in o.data.materials]
        tmp = bmesh.new()
        tmp.from_mesh(o.data)
        tmp.transform(o.matrix_world)
        tmp.normal_update()
        vm = {v.index: bm_all.verts.new(v.co) for v in tmp.verts}
        for f in tmp.faces:
            n = f.normal
            a = f.calc_area()
            mi = m_cls[f.material_index] if 0 <= f.material_index < len(m_cls) else 0
            if a >= 0.01:
                for ax in (0, 1, 2):
                    if abs(n[ax]) > 0.99:
                        raw[ax].append((f.calc_center_median()[ax], a))
            if mi == 5 and a >= 0.08 and n.length >= 0.5 and abs(n.z) <= 0.3:
                live_glass_faces.append(([v.co.copy() for v in f.verts], f.calc_center_median().copy(), n.normalized(), a))
            try:
                bm_all.faces.new([vm[v.index] for v in f.verts])
                live_f_mi.append(mi)
                live_f_n.append(n.copy())
            except ValueError:
                pass
        tmp.free()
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
    live_bbox = get_bbox(bm_all) if bm_all.verts else None
    bm_all.faces.ensure_lookup_table()
    bm_all.normal_update()
    bvh_live = BVHTree.FromBMesh(bm_all, epsilon=0.0) if bm_all.faces else None
    # Note: keep bvh_live independent of bm_all by freeing after BVH construction
    bm_all.free()
    return planes, bvh_live, live_f_mi, live_f_n, live_bbox, live_glass_faces


def collect_axis_planes(glb_path, min_area=0.25):
    planes, _, _, _, _, _ = load_live_reference(glb_path, min_area=min_area)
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

def collapse_za_safe(bm, ref_bb, ref_vol=None, target_indices=None, area_thr=1e-6, max_len=10.0, max_vol_delta=0.05, max_iters=500):
    removed = 0
    for _ in range(1 if target_indices is not None else max_iters):
        bm.faces.ensure_lookup_table(); bm.edges.ensure_lookup_table()
        bm.faces.index_update(); bm.edges.index_update()
        if target_indices is None:
            bad = [f.index for f in bm.faces if f.is_valid and f.calc_area() < area_thr]
        else:
            bad = [f.index for f in bm.faces if f.is_valid and f.index in target_indices and f.calc_area() < area_thr]
        if not bad: break
        op0 = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        nm0 = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
        did = False
        for fi in bad:
            bm.faces.ensure_lookup_table(); bm.edges.ensure_lookup_table()
            if fi >= len(bm.faces): continue
            f = bm.faces[fi]
            if not f.is_valid or f.calc_area() >= area_thr: continue
            e_idxs = [e.index for e in sorted(f.edges, key=lambda e: e.calc_length()) if e.calc_length() <= max_len]
            for ei in e_idxs:
                bm.edges.ensure_lookup_table()
                if ei >= len(bm.edges): continue
                se = bm.edges[ei]
                if not se.is_valid: continue
                bak = bm.copy()
                try:
                    bmesh.ops.collapse(bm, edges=[se])
                    bm.edges.ensure_lookup_table()
                    op1 = sum(1 for e in bm.edges if len(e.link_faces) == 1)
                    nm1 = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
                    ok_t = (op1 <= op0 and nm1 <= nm0)
                    bb = get_bbox(bm)
                    ok_b = max(abs(bb[i] - ref_bb[i]) for i in range(6)) <= 0.0005
                    ok_v = True if ref_vol is None else (abs(bm.calc_volume(signed=True) - ref_vol) <= max_vol_delta)
                    if ok_t and ok_b and ok_v:
                        bak.free(); removed += 1; did = True; break
                    bm.free(); bm = bak
                    bm.faces.ensure_lookup_table(); bm.edges.ensure_lookup_table()
                    bm.faces.index_update(); bm.edges.index_update()
                except Exception:
                    bm.free(); bm = bak
                    bm.faces.ensure_lookup_table(); bm.edges.ensure_lookup_table()
                    bm.faces.index_update(); bm.edges.index_update()
            if did: break
        if not did: break
    return bm, removed

def drop_detached_low_shells(bm, z_top_max):
    bm.faces.ensure_lookup_table()
    seen = set(); drop = []
    for f in bm.faces:
        if f.index in seen: continue
        comp = []; st = [f]; seen.add(f.index)
        while st:
            cf = st.pop(); comp.append(cf)
            for e in cf.edges:
                for nf in e.link_faces:
                    if nf.index not in seen:
                        seen.add(nf.index); st.append(nf)
        if max(v.co.z for cf in comp for v in cf.verts) <= z_top_max:
            drop.extend(comp)
    if drop:
        bmesh.ops.delete(bm, geom=drop, context="FACES")
    return len(drop)

def split_bm_components(bm):
    """Split a BMesh into standalone face-connected sub-BMesh objects, dropping vol<1e-6 islands."""
    bm.faces.ensure_lookup_table()
    seen = set()
    comps = []
    for f in bm.faces:
        if f.index in seen:
            continue
        comp = []
        st = [f]
        seen.add(f.index)
        while st:
            cf = st.pop()
            comp.append(cf)
            for e in cf.edges:
                for nf in e.link_faces:
                    if nf.index not in seen:
                        seen.add(nf.index)
                        st.append(nf)
        comps.append(comp)
    if len(comps) <= 1:
        return [bm]
    out = []
    for comp in comps:
        nb = bmesh.new()
        vmap = {}
        for f in comp:
            vs = []
            for v in f.verts:
                if v.index not in vmap:
                    vmap[v.index] = nb.verts.new(v.co)
                vs.append(vmap[v.index])
            try:
                nf = nb.faces.new(vs)
                nf.material_index = f.material_index
            except ValueError:
                pass
        bmesh.ops.recalc_face_normals(nb, faces=nb.faces)
        nb.normal_update()
        if abs(nb.calc_volume()) < 1e-6:
            nb.free()
            continue
        if nb.calc_volume(signed=True) < 0:
            bmesh.ops.reverse_faces(nb, faces=nb.faces)
        out.append(nb)
    if out:
        bm.free()
        return out
    return [bm]


def add_open_glass_panes(bm_solid, live_glass_faces, glass_slot=5):
    """Merge triangulated window halves into crisp rectangular closed 19mm glass boxes (>=16mm clear)."""
    if not live_glass_faces:
        return 0, 0.0
    bm_solid.faces.ensure_lookup_table()
    bm_solid.normal_update()
    bvh_solid = BVHTree.FromBMesh(bm_solid, epsilon=0.0)
    g_bm = bmesh.new()
    for fvs, _, _, fa in live_glass_faces:
        if len(fvs) < 3 or fa < 0.01:
            continue
        vs = [g_bm.verts.new(v) for v in fvs]
        try:
            g_bm.faces.new(vs)
        except ValueError:
            pass
    if not g_bm.faces:
        g_bm.free()
        return 0, 0.0
    bmesh.ops.remove_doubles(g_bm, verts=g_bm.verts, dist=1e-3)
    g_bm.faces.ensure_lookup_table()
    g_bm.normal_update()
    seen = set()
    comps = []
    for f in g_bm.faces:
        if f.index in seen:
            continue
        comp = []
        st = [f]
        seen.add(f.index)
        while st:
            cf = st.pop()
            comp.append(cf)
            for e in cf.edges:
                for nf in e.link_faces:
                    if nf.index not in seen:
                        seen.add(nf.index)
                        st.append(nf)
        comps.append(comp)
    added = 0
    glass_area = 0.0
    new_faces = []
    for comp in comps:
        island_area = sum(cf.calc_area() for cf in comp)
        gn = sum((cf.normal * cf.calc_area() for cf in comp if cf.normal.length >= 0.5), Vector((0.0, 0.0, 0.0)))
        if gn.length < 0.5:
            continue
        gn.normalize()
        if abs(gn.z) > 0.3:
            continue
        u = Vector((0.0, 0.0, 1.0)).cross(gn)
        if u.length < 1e-4:
            continue
        u.normalize()
        v = gn.cross(u).normalized()
        uniq_vs = [vert.co for vert in {v for cf in comp for v in cf.verts}]
        if len(uniq_vs) < 3:
            continue
        us = [co.dot(u) for co in uniq_vs]
        vs_p = [co.dot(v) for co in uniq_vs]
        ws = [co.dot(gn) for co in uniq_vs]
        u0, u1 = min(us), max(us)
        v0, v1 = min(vs_p), max(vs_p)
        w_avg = sum(ws) / len(ws)
        rect_area = (u1 - u0) * (v1 - v0)
        # Reject stray non-rectangular triangles / skewed shards
        if rect_area < 0.08 or (u1 - u0) < 0.12 or (v1 - v0) < 0.12 or island_area < 0.72 * rect_area:
            continue
        iu0, iu1 = u0 + 0.025, u1 - 0.025
        iv0, iv1 = v0 + 0.025, v1 - 0.025
        if (iu1 - iu0) < 0.06 or (iv1 - iv0) < 0.06:
            continue
        vs_in = [
            u * iu0 + v * iv0 + gn * w_avg,
            u * iu1 + v * iv0 + gn * w_avg,
            u * iu1 + v * iv1 + gn * w_avg,
            u * iu0 + v * iv1 + gn * w_avg,
        ]
        gc = sum(vs_in, Vector((0.0, 0.0, 0.0))) * 0.25
        h1 = bvh_solid.ray_cast(gc + gn * 0.15, -gn, 0.30)
        h2 = bvh_solid.ray_cast(gc - gn * 0.15, gn, 0.30)
        if (h1[0] is not None and abs(h1[3] - 0.15) < 0.06) or (h2[0] is not None and abs(h2[3] - 0.15) < 0.06):
            continue
        half_t = gn * 0.0095  # 19mm thick solid (> 12mm BVH d_perp -> 0/0 self-opp!)
        mids = [(vs_in[i] + vs_in[(i + 1) % 4]) * 0.5 for i in range(4)]
        clear = True
        for p in vs_in + mids:
            for sgn in (1.0, -1.0):
                _, _, idx_n, dist_n = bvh_solid.find_nearest(p + half_t * sgn, 0.016)
                if idx_n is not None and dist_n < 0.016:
                    clear = False
                    break
            if not clear:
                break
        if not clear:
            continue
        front = [bm_solid.verts.new(p + half_t) for p in vs_in]
        back = [bm_solid.verts.new(p - half_t) for p in vs_in]
        try:
            nf1 = bm_solid.faces.new(front)
            nf1.material_index = glass_slot
            nf2 = bm_solid.faces.new(list(reversed(back)))
            nf2.material_index = glass_slot
            new_faces.extend([nf1, nf2])
            glass_area += nf1.calc_area() + nf2.calc_area()
            for i in range(4):
                j = (i + 1) % 4
                sf = bm_solid.faces.new([front[i], back[i], back[j], front[j]])
                sf.material_index = glass_slot
                new_faces.append(sf)
            added += 1
        except ValueError:
            pass
    g_bm.free()
    if new_faces:
        bmesh.ops.triangulate(bm_solid, faces=[f for f in new_faces if f.is_valid], quad_method="BEAUTY", ngon_method="EAR_CLIP")
    bm_solid.normal_update()
    return added, glass_area


def unpinch_sub500um_edges(bm, ref_bb, thr=0.00065, target_len=0.0010):
    """Gently widen sub-500um edges to target_len so glTF remove_doubles(5e-4) cannot punch open edges."""
    bm.edges.ensure_lookup_table()
    bm.verts.ensure_lookup_table()
    op0 = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    bak = bm.copy()
    nudged = 0
    for e in bm.edges:
        if not e.is_valid:
            continue
        el = e.calc_length()
        if not (1e-8 < el < thr):
            continue
        v0, v1 = e.verts
        d = v1.co - v0.co
        if d.length < 1e-8:
            continue
        ed = d.normalized()
        need = (target_len - el) * 0.5
        s0 = Vector((-ed.x * need, -ed.y * need, -ed.z * need))
        s1 = Vector((ed.x * need, ed.y * need, ed.z * need))
        for ax, (b0, b1) in enumerate(((ref_bb[0], ref_bb[1]), (ref_bb[2], ref_bb[3]), (ref_bb[4], ref_bb[5]))):
            if abs(v0.co[ax] - b0) < 1e-3 or abs(v0.co[ax] - b1) < 1e-3:
                s0[ax] = 0.0
            if abs(v1.co[ax] - b0) < 1e-3 or abs(v1.co[ax] - b1) < 1e-3:
                s1[ax] = 0.0
        if s0.length > 0.0 or s1.length > 0.0:
            v0.co += s0
            v1.co += s1
            nudged += 1
    if nudged:
        bm.normal_update()
        op1 = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        if op1 > op0:
            bm.free()
            return bak, 0
    bak.free()
    return bm, nudged


def drop_neg_cavities(bm):
    bm.faces.ensure_lookup_table()
    seen = set(); drop = []; cav_n = 0
    for f in bm.faces:
        if f.index in seen: continue
        comp = []; st = [f]; seen.add(f.index)
        while st:
            cf = st.pop(); comp.append(cf)
            for e in cf.edges:
                for nf in e.link_faces:
                    if nf.index not in seen:
                        seen.add(nf.index); st.append(nf)
        vol = 0.0
        for cf in comp:
            vs = cf.verts
            v0 = vs[0].co
            for i in range(1, len(vs) - 1):
                vol += v0.dot(vs[i].co.cross(vs[i + 1].co)) / 6.0
        if vol < -1e-6:
            cav_n += 1
            drop.extend(comp)
    if drop:
        bmesh.ops.delete(bm, geom=drop, context="FACES")
    return cav_n, len(drop)

def collapse_short_edges_link_safe(bm, ref_bb, max_len=0.015, min_dot=0.95, max_passes=8):
    """Zero-fold Link-Condition edge collapse for short (<max_len) manifold edges."""
    total_removed = 0
    for _ in range(max_passes):
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        cands = sorted(
            [e for e in bm.edges if e.is_valid and e.calc_length() < max_len],
            key=lambda e: e.calc_length(),
        )
        did = 0
        for e in cands:
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            v0, v1 = e.verts
            if not (v0.is_valid and v1.is_valid):
                continue
            n0 = {oe.other_vert(v0) for oe in v0.link_edges if oe != e}
            n1 = {oe.other_vert(v1) for oe in v1.link_edges if oe != e}
            common = n0 & n1
            if len(common) != 2:
                continue
            f_opp = {v for f in e.link_faces for v in f.verts if v not in (v0, v1)}
            if common != f_opp:
                continue
            targets = [v0.co.copy(), v1.co.copy(), (v0.co + v1.co) * 0.5]
            adj_faces = [f for f in (set(v0.link_faces) | set(v1.link_faces)) if f not in e.link_faces]
            for tgt in targets:
                ok_bb = True
                for v in (v0, v1):
                    for ax, (b0, b1) in enumerate(((ref_bb[0], ref_bb[1]), (ref_bb[2], ref_bb[3]), (ref_bb[4], ref_bb[5]))):
                        if (abs(v.co[ax] - b0) < 1e-3 and abs(tgt[ax] - b0) > 1e-3) or (
                            abs(v.co[ax] - b1) < 1e-3 and abs(tgt[ax] - b1) > 1e-3
                        ):
                            ok_bb = False
                            break
                    if not ok_bb:
                        break
                if not ok_bb:
                    continue
                ok_n = True
                for f in adj_faces:
                    if len(f.verts) != 3:
                        ok_n = False
                        break
                    vs = [tgt if v in (v0, v1) else v.co for v in f.verts]
                    nn = (vs[1] - vs[0]).cross(vs[2] - vs[0])
                    if nn.length < 1e-7 or (f.normal.length > 0.5 and nn.normalized().dot(f.normal) < min_dot):
                        ok_n = False
                        break
                if ok_n:
                    v0.co = tgt
                    v1.co = tgt
                    bmesh.ops.collapse(bm, edges=[e])
                    did += 1
                    total_removed += 1
                    break
        if did == 0:
            break
    bm.normal_update()
    return bm, total_removed

def _unpinch_nm_edges(bm, eps=0.0008):
    """Split pinched lf>=3 non-manifold edges into separate closed 2-manifold components/fans."""
    bm.normal_update()
    nm_edges = {e for e in bm.edges if len(e.link_faces) >= 3}
    if not nm_edges:
        return bm, True
    # 1. Partition faces into components ignoring nm_edges (isolates touching closed sub-solids immediately)
    visited = set()
    comps = []
    for f0 in bm.faces:
        if f0 in visited:
            continue
        q = [f0]
        comp = {f0}
        visited.add(f0)
        while q:
            cur = q.pop()
            for e in cur.edges:
                if e in nm_edges:
                    continue
                for nf in e.link_faces:
                    if nf not in comp:
                        comp.add(nf)
                        visited.add(nf)
                        q.append(nf)
        comps.append(comp)
    bm_new = bmesh.new()
    for comp in comps:
        vmap = {}
        for f in comp:
            vs = []
            for v in f.verts:
                if v.index not in vmap:
                    vmap[v.index] = bm_new.verts.new(v.co)
                vs.append(vmap[v.index])
            try:
                nf = bm_new.faces.new(vs)
                nf.material_index = f.material_index
            except ValueError:
                pass
    bm_new.normal_update()
    # 2. On any remaining lf>=3 edge inside a component, split matching face-fans at v0/v1 by eps
    for _ in range(16):
        bm_new.edges.ensure_lookup_table()
        bm_new.faces.ensure_lookup_table()
        bm_new.verts.ensure_lookup_table()
        nm_rem = [e for e in bm_new.edges if e.is_valid and len(e.link_faces) >= 3]
        if not nm_rem:
            break
        nm_set = set(nm_rem)
        healed_one = False
        for e in nm_rem:
            if not e.is_valid or len(e.link_faces) < 3:
                continue
            v0, v1 = e.verts
            def _vert_fans(v):
                lfs = [f for f in v.link_faces if f.is_valid]
                fset = set(lfs)
                fvis = set()
                fans = []
                for f0 in lfs:
                    if f0 in fvis:
                        continue
                    fq = [f0]
                    fan = {f0}
                    fvis.add(f0)
                    while fq:
                        cur = fq.pop()
                        for ce in cur.edges:
                            if v not in ce.verts or ce in nm_set:
                                continue
                            for nf in ce.link_faces:
                                if nf in fset and nf not in fan:
                                    fan.add(nf)
                                    fvis.add(nf)
                                    fq.append(nf)
                    fans.append(fan)
                return fans
            fans0 = _vert_fans(v0)
            fans1 = _vert_fans(v1)
            if len(fans0) < 2 or len(fans1) < 2:
                continue
            fan0_b = fans0[1]
            # Pick fan at v1 that shares at least one edge-face with fan0_b
            ef_b = {f for f in e.link_faces if f in fan0_b}
            fan1_b = next((fn for fn in fans1 if fn & ef_b), fans1[1])
            def _avg_n(fan):
                s = Vector((0.0, 0.0, 0.0))
                for ff in fan:
                    if ff.is_valid:
                        s += ff.normal
                return s.normalized() if s.length > 1e-6 else Vector((0.0, 0.0, 1.0))
            v0_b = bm_new.verts.new(v0.co - _avg_n(fan0_b) * eps)
            v1_b = bm_new.verts.new(v1.co - _avg_n(fan1_b) * eps)
            affected = list(fan0_b | fan1_b)
            rebuilds = []
            for f in affected:
                if not f.is_valid:
                    continue
                new_vs = []
                for v in f.verts:
                    if v == v0 and f in fan0_b:
                        new_vs.append(v0_b)
                    elif v == v1 and f in fan1_b:
                        new_vs.append(v1_b)
                    else:
                        new_vs.append(v)
                rebuilds.append((new_vs, f.material_index))
            bmesh.ops.delete(bm_new, geom=[f for f in affected if f.is_valid], context="FACES_ONLY")
            for new_vs, mi in rebuilds:
                try:
                    nf = bm_new.faces.new(new_vs)
                    nf.material_index = mi
                except ValueError:
                    pass
            orphan_e = [oe for oe in bm_new.edges if oe.is_valid and len(oe.link_faces) == 0]
            if orphan_e:
                bmesh.ops.delete(bm_new, geom=orphan_e, context="EDGES")
            orphan_v = [ov for ov in bm_new.verts if ov.is_valid and len(ov.link_edges) == 0]
            if orphan_v:
                bmesh.ops.delete(bm_new, geom=orphan_v, context="VERTS")
            bm_new.normal_update()
            healed_one = True
            break
        if not healed_one:
            break
    bmesh.ops.recalc_face_normals(bm_new, faces=bm_new.faces)
    bm_new.normal_update()
    op_n = sum(1 for e in bm_new.edges if len(e.link_faces) == 1)
    nm_n = sum(1 for e in bm_new.edges if len(e.link_faces) >= 3)
    if op_n == 0 and nm_n == 0:
        bm.free()
        return bm_new, True
    bm_new.free()
    return bm, False


def bool_union_pair(a, b, solver="MANIFOLD", use_self=False, use_hole_tolerant=False):
    mod = a.modifiers.new("U", "BOOLEAN")
    mod_name = mod.name
    mod.operation = "UNION"
    mod.object = b
    mod.solver = solver
    if solver == "EXACT":
        mod.use_self = use_self
        mod.use_hole_tolerant = use_hole_tolerant
    bpy.context.view_layer.objects.active = a
    res = bpy.ops.object.modifier_apply(modifier=mod_name)
    if res != {"FINISHED"} or mod_name in a.modifiers:
        if mod_name in a.modifiers:
            a.modifiers.remove(a.modifiers[mod_name])
        attempts = [(False, False), (True, True)] if solver != "EXACT" else ([(True, True)] if not (use_self and use_hole_tolerant) else [])
        ok = False
        for us, uh in attempts:
            mod2 = a.modifiers.new("U_EXACT", "BOOLEAN")
            mod2_name = mod2.name
            mod2.operation = "UNION"
            mod2.object = b
            mod2.solver = "EXACT"
            mod2.use_self = us
            mod2.use_hole_tolerant = uh
            bpy.context.view_layer.objects.active = a
            res2 = bpy.ops.object.modifier_apply(modifier=mod2_name)
            if res2 == {"FINISHED"} and mod2_name not in a.modifiers:
                ok = True
                break
            if mod2_name in a.modifiers:
                a.modifiers.remove(a.modifiers[mod2_name])
        if not ok:
            raise RuntimeError(f"Boolean union failed for {a.name} + {b.name}")
    assert len(a.modifiers) == 0, f"Unapplied modifiers left on {a.name}: {[m.name for m in a.modifiers]}"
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
        bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="EAR_CLIP")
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

def build_under_wall_slab(b_obj, ceramic_mat, z_min, z_max, cell=0.25):
    """Build a watertight, zero-self-overlap 2D-grid-unioned under-wall slab tucked below z_floor."""
    bm_b = bmesh.new(); bm_b.from_mesh(b_obj.data); bm_b.faces.ensure_lookup_table(); bm_b.normal_update()
    bins = collections.defaultdict(float)
    for f in bm_b.faces:
        if f.normal.z > 0.95 and f.calc_center_median().z <= z_min + 1.5:
            bins[round(f.calc_center_median().z, 2)] += f.calc_area()
    z_floor = max(bins.items(), key=lambda kv: kv[1])[0] if bins else (z_min + 1.0)
    # Tucked 25mm below z_floor, 30mm thick (well clear of 12mm d_perp strict 5-pt BVH)
    z_top = z_floor - 0.025
    z_bot = z_top - 0.030
    bot_faces = [f for f in bm_b.faces if f.normal.z < -0.95 and f.calc_center_median().z <= z_min + 0.25]
    top_faces = [f for f in bm_b.faces if f.normal.z > 0.95 and abs(f.calc_center_median().z - z_floor) <= 0.08]
    src = bot_faces if sum(f.calc_area() for f in bot_faces) > 200.0 else top_faces
    if not src:
        bm_b.free()
        return None

    # Triangulate footprint faces into pure 2D triangles and rasterize union onto a disjoint quad grid
    tris = []
    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")
    for f in src:
        pts = [(v.co.x, v.co.y) for v in f.verts]
        for px, py in pts:
            if px < min_x: min_x = px
            if px > max_x: max_x = px
            if py < min_y: min_y = py
            if py > max_y: max_y = py
        for k in range(1, len(pts) - 1):
            a, b, c = pts[0], pts[k], pts[k + 1]
            tx0, tx1 = min(a[0], b[0], c[0]), max(a[0], b[0], c[0])
            ty0, ty1 = min(a[1], b[1], c[1]), max(a[1], b[1], c[1])
            area2 = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if abs(area2) > 1e-6:
                tris.append((a, b, c, tx0, tx1, ty0, ty1, area2))
    bm_b.free()
    if not tris:
        return None

    def _pt_in_tri(px, py, a, b, c, area2):
        s1 = (b[0] - a[0]) * (py - a[1]) - (b[1] - a[1]) * (px - a[0])
        s2 = (c[0] - b[0]) * (py - b[1]) - (c[1] - b[1]) * (px - b[0])
        s3 = (a[0] - c[0]) * (py - c[1]) - (a[1] - c[1]) * (px - c[0])
        if area2 > 0:
            return s1 >= -1e-7 and s2 >= -1e-7 and s3 >= -1e-7
        return s1 <= 1e-7 and s2 <= 1e-7 and s3 <= 1e-7

    nx = max(1, int((max_x - min_x) / cell) + 1)
    ny = max(1, int((max_y - min_y) / cell) + 1)
    occ = set()
    for a, b, c, tx0, tx1, ty0, ty1, area2 in tris:
        ix0 = max(0, int((tx0 - min_x) / cell))
        ix1 = min(nx - 1, int((tx1 - min_x) / cell))
        iy0 = max(0, int((ty0 - min_y) / cell))
        iy1 = min(ny - 1, int((ty1 - min_y) / cell))
        for ix in range(ix0, ix1 + 1):
            cx = min_x + (ix + 0.5) * cell
            for iy in range(iy0, iy1 + 1):
                if (ix, iy) in occ:
                    continue
                cy = min_y + (iy + 0.5) * cell
                if _pt_in_tri(cx, cy, a, b, c, area2):
                    occ.add((ix, iy))
    if not occ:
        return None

    # Erode 1 border cell (Wait: only drop cells missing a cardinal neighbor so slab stays inset inside walls!)
    eroded = {
        (ix, iy) for (ix, iy) in occ
        if (ix - 1, iy) in occ and (ix + 1, iy) in occ and (ix, iy - 1) in occ and (ix, iy + 1) in occ
    }
    if len(eroded) >= 4:
        occ = eroded

    # Remove pinch/bowtie corner configurations iteratively so the mesh is 100% vertex-manifold
    changed = True
    while changed:
        changed = False
        to_drop = set()
        for (ix, iy) in occ:
            # Diagonal-only touches cause non-manifold corner vertices when extruded
            if (ix + 1, iy + 1) in occ and (ix + 1, iy) not in occ and (ix, iy + 1) not in occ:
                to_drop.add((ix, iy))
            if (ix + 1, iy - 1) in occ and (ix + 1, iy) not in occ and (ix, iy - 1) not in occ:
                to_drop.add((ix, iy))
        if to_drop:
            occ -= to_drop
            changed = True
    if not occ:
        return None

    # Build clean shared-vertex 2D grid quads, inset boundary 6cm inward from vertical walls, extrude -30mm
    bm = bmesh.new()
    vmap = {}
    for (ix, iy) in sorted(occ):
        corners = []
        for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1)):
            k = (ix + dx, iy + dy)
            if k not in vmap:
                vmap[k] = bm.verts.new((min_x + k[0] * cell, min_y + k[1] * cell, z_top))
            corners.append(vmap[k])
        bm.faces.new(corners)

    bm.verts.index_update()
    bm.normal_update()
    b_in = collections.defaultdict(list)
    for e in bm.edges:
        if len(e.link_faces) == 1:
            lf = e.link_faces[0]
            # Inward vector lies in XY plane perpendicular to boundary edge pointing toward face center
            fc = lf.calc_center_median()
            ec = (e.verts[0].co + e.verts[1].co) * 0.5
            ed = e.verts[1].co - e.verts[0].co
            perp = Vector((-ed.y, ed.x, 0.0))
            if perp.length > 1e-6:
                perp.normalize()
                if perp.dot(Vector((fc.x - ec.x, fc.y - ec.y, 0.0))) < 0:
                    perp = -perp
                b_in[e.verts[0].index].append(perp)
                b_in[e.verts[1].index].append(perp)
    bm.verts.ensure_lookup_table()
    for vi, vecs in b_in.items():
        avg = sum(vecs, Vector((0.0, 0.0, 0.0)))
        if avg.length > 0.1:
            avg.normalize()
            # Keep max horizontal shift safely < 0.35 * cell so boundary quads never invert
            step = min(0.06, cell * 0.25)
            bm.verts[vi].co.x += avg.x * step
            bm.verts[vi].co.y += avg.y * step

    res = bmesh.ops.extrude_face_region(bm, geom=list(bm.faces))
    ex_v = [g for g in res["geom"] if isinstance(g, bmesh.types.BMVert)]
    bmesh.ops.translate(bm, verts=ex_v, vec=(0.0, 0.0, z_bot - z_top))
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(0.5), use_dissolve_boundaries=False, verts=bm.verts, edges=bm.edges)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="EAR_CLIP")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm, _ = zc_mod._elim_collinear_tris(bm, max_ops=50, zero_area_only=True)
    oe_pre_sd = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    sd_bak = bm.copy()
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=5e-4)
    if sum(1 for e in bm.edges if len(e.link_faces) == 1) > oe_pre_sd:
        bm.free()
        bm = sd_bak
    else:
        sd_bak.free()
    bm.normal_update()

    me = bpy.data.meshes.new("MAIN_Flooring_UnderWalls_Mesh")
    me.materials.append(ceramic_mat)
    bm.to_mesh(me); bm.free()
    apply_planar_uv(me, 1.0)
    obj = bpy.data.objects.new(b_obj.name.replace("_Building", "_Flooring_UnderWalls"), me)
    bpy.context.scene.collection.objects.link(obj)
    return obj

def main():
    args = parse_args()
    fl = args.floor
    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    solid_glb = pathlib.Path(args.solid_glb)
    planes, bvh_live, live_f_mi, live_f_n, live_bbox, live_glass_faces = load_live_reference(args.live_glb)
    live_z_min = live_bbox[4] if live_bbox is not None else None
    if any(planes):
        print(f"MAIN_{fl}: loaded live planes X={len(planes[0])} Y={len(planes[1])} Z={len(planes[2])} z_min={live_z_min}")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(solid_glb))
    s_objs = [o for o in bpy.data.objects if o.type == "MESH" and len(o.data.polygons) > 0]
    zs_all = [(o.matrix_world @ Vector(c)).z for o in s_objs for c in o.bound_box]
    z_min, z_max = (live_z_min if live_z_min is not None else min(zs_all)), max(zs_all)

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
    stem_groups = collections.defaultdict(list)
    dirty_nodes = []
    glass_nodes = []
    skipped_open = 0
    raw_kept = 0
    for key, lst in sorted(groups.items()):
        bm = bmesh.new()
        for o in lst:
            mats = [m.name if m else "" for m in o.data.materials]
            tmp = bmesh.new(); tmp.from_mesh(o.data); tmp.transform(o.matrix_world)
            tmp.faces.ensure_lookup_table(); tmp.normal_update()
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
        bm.normal_update()
        if key == "Floor_Slab" and live_z_min is not None:
            dropped_low = drop_detached_low_shells(bm, z_top_max=live_z_min + 0.005)
            if dropped_low:
                print(f"  FLOOR_SLAB_DROPPED_LOW_FACES={dropped_low} (z_top_max={live_z_min + 0.005:.4f})")
        raw_bm = bm.copy()
        if any(planes):
            for v in bm.verts:
                snap_to_planes(v.co, planes, tol=0.0065)
        if live_z_min is not None:
            for v in bm.verts:
                if v.co.z < live_z_min + 0.0001:
                    v.co.z = live_z_min + 0.0001
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=5e-4)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        op = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        nm = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
        raw_vol = abs(raw_bm.calc_volume())
        if op != 0 or nm != 0 or abs(bm.calc_volume()) < raw_vol * 0.9:
            bm.free()
            bm = raw_bm
            if live_z_min is not None:
                z_bak_bm = bm.copy()
                for v in bm.verts:
                    if v.co.z < live_z_min + 0.0001:
                        v.co.z = live_z_min + 0.0001
                bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=5e-4)
                if sum(1 for e in bm.edges if len(e.link_faces) == 1) > 0 or sum(1 for e in bm.edges if len(e.link_faces) >= 3) > 0:
                    bm.free()
                    bm = z_bak_bm
                else:
                    z_bak_bm.free()
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            raw_kept += 1
        else:
            raw_bm.free()
        if abs(bm.calc_volume()) < 1e-6:
            bm.free()
            continue
        if bm.calc_volume(signed=True) < 0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
        op = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        nm = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
        if op == 0 and nm > 0:
            bm, healed = _unpinch_nm_edges(bm, eps=0.0008)
            if healed:
                bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
                if bm.calc_volume(signed=True) < 0:
                    bmesh.ops.reverse_faces(bm, faces=bm.faces)
                print(f"  UNPINCHED_OK: {key}")
            op = sum(1 for e in bm.edges if len(e.link_faces) == 1)
            nm = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
        parts = split_bm_components(bm)
        for p_idx, pbm in enumerate(parts):
            pkey = key if len(parts) == 1 else f"{key}__comp{p_idx}"
            op_p = sum(1 for e in pbm.edges if len(e.link_faces) == 1)
            nm_p = sum(1 for e in pbm.edges if len(e.link_faces) >= 3)
            all_glass = len(pbm.faces) > 0 and all(f.material_index == 5 for f in pbm.faces)
            me = bpy.data.meshes.new(pkey)
            for cm in canon_mats:
                me.materials.append(cm)
            pbm.to_mesh(me); pbm.free()
            no = bpy.data.objects.new(pkey, me)
            bpy.context.scene.collection.objects.link(no)
            if all_glass:
                glass_nodes.append(no)
            elif op_p > 0 or nm_p > 0 or len(no.data.polygons) < 4:
                skipped_open += 1
                dirty_nodes.append(no)
            else:
                stem_groups[key.split("__")[0]].append(no)

    # Clear original imported objects/empties
    keep_objs = {o for lst in stem_groups.values() for o in lst} | set(dirty_nodes) | set(glass_nodes)
    for o in list(bpy.data.objects):
        if o not in keep_objs:
            bpy.data.objects.remove(o, do_unlink=True)

    print(f"MAIN_{fl}: stems={len(stem_groups)} raw_kept={raw_kept} glass={len(glass_nodes)} dirty_exact={len(dirty_nodes)} z=[{z_min:.2f},{z_max:.2f}]")

    # Compute dominant walkable floor elevation on Floor_Slab for generalized Z-seam overlap
    floor_slab_z_top = None
    if "Floor_Slab" in stem_groups:
        fs_bins = collections.defaultdict(float)
        for fso in stem_groups["Floor_Slab"]:
            tfs = bmesh.new(); tfs.from_mesh(fso.data); tfs.normal_update()
            for ff in tfs.faces:
                zc = ff.calc_center_median().z
                if ff.normal.z > 0.95 and z_min <= zc <= z_min + 2.0:
                    fs_bins[round(zc, 2)] += ff.calc_area()
            tfs.free()
        if fs_bins:
            floor_slab_z_top = max(fs_bins.items(), key=lambda kv: kv[1])[0]
    print(f"MAIN_{fl}: floor_slab_z_top={floor_slab_z_top}")

    # Union each stem's sub-parts (Plinth/Lower/Upper) with 5mm Z-seam overlap before MANIFOLD
    stem_bms = {}
    bool_fails = 0
    for stem, objs in sorted(stem_groups.items()):
        # Sort sub-parts by z_min so consecutive vertical seams overlap solidly
        part_ranges = []
        for po in objs:
            zs_p = [v.co.z for v in po.data.vertices]
            part_ranges.append((min(zs_p), max(zs_p), po))
        part_ranges.sort(key=lambda t: (t[0], t[1]))
        z_ov_cnt = 0
        for i in range(len(part_ranges)):
            lo_zmin, lo_zmax, lo_o = part_ranges[i]
            best_lift = 0.0
            for j in range(len(part_ranges)):
                if i == j:
                    continue
                hi_zmin, hi_zmax, _ = part_ranges[j]
                if abs(lo_zmax - hi_zmin) <= 0.015 and lo_zmax <= hi_zmax - 0.02:
                    lift = min(0.010, max(0.005, hi_zmin - lo_zmax + 0.005))
                    if lift > best_lift:
                        best_lift = lift
            if best_lift > 0.0 and lo_zmax + best_lift < z_max - 0.02:
                tbm = bmesh.new(); tbm.from_mesh(lo_o.data)
                for v in tbm.verts:
                    if abs(v.co.z - lo_zmax) < 0.003:
                        v.co.z += best_lift
                        z_ov_cnt += 1
                tbm.to_mesh(lo_o.data); tbm.free(); lo_o.data.update()
        # Drop non-Floor_Slab stem bottoms -5mm into Floor_Slab so MANIFOLD merges cleanly
        if stem != "Floor_Slab" and floor_slab_z_top is not None and floor_slab_z_top > z_min + 0.02:
            s_zmin = part_ranges[0][0]
            if abs(s_zmin - floor_slab_z_top) <= 0.015 and s_zmin - 0.005 >= z_min + 0.01:
                for _, _, po in part_ranges:
                    tbm = bmesh.new(); tbm.from_mesh(po.data)
                    chg = False
                    for v in tbm.verts:
                        if abs(v.co.z - s_zmin) < 0.003:
                            v.co.z = s_zmin - 0.005
                            chg = True
                    if chg:
                        tbm.to_mesh(po.data); po.data.update()
                    tbm.free()
        # Intra-stem X/Y/Z 2mm touch push for multi-component stems before MANIFOLD union
        if len(part_ranges) > 1 and stem != "Floor_Slab":
            lx0_s, lx1_s, ly0_s, ly1_s = (live_bbox[0], live_bbox[1], live_bbox[2], live_bbox[3]) if live_bbox is not None else (-1e9, 1e9, -1e9, 1e9)
            p_bms = []
            p_bvhs = []
            p_bbs = []
            for _, _, po in part_ranges:
                pbm = bmesh.new()
                pbm.from_mesh(po.data)
                pbm.normal_update()
                pbm.verts.ensure_lookup_table()
                p_bms.append(pbm)
                p_bvhs.append(BVHTree.FromBMesh(pbm, epsilon=0.0))
                p_bbs.append(get_bbox(pbm))
            part_v_pushes = [collections.defaultdict(list) for _ in part_ranges]
            for i in range(len(part_ranges)):
                b0 = p_bbs[i]
                for j in range(i + 1, len(part_ranges)):
                    b1 = p_bbs[j]
                    if not (b0[1] + 0.015 >= b1[0] and b0[0] - 0.015 <= b1[1] and
                            b0[3] + 0.015 >= b1[2] and b0[2] - 0.015 <= b1[3] and
                            b0[5] + 0.015 >= b1[4] and b0[4] - 0.015 <= b1[5]):
                        continue
                    obvh = p_bvhs[j]
                    for f in p_bms[i].faces:
                        if f.calc_area() < 1e-5:
                            continue
                        c = f.calc_center_median()
                        loc, onorm, idx_h, _ = obvh.find_nearest(c, 0.015)
                        if idx_h is None or onorm.dot(f.normal) > -0.98:
                            continue
                        sdist = (loc - c).dot(f.normal)
                        if -0.002 <= sdist <= 0.013:
                            amt = max(0.002, sdist + 0.002)
                            ax = 0 if (abs(f.normal.x) >= abs(f.normal.y) and abs(f.normal.x) >= abs(f.normal.z)) else (1 if abs(f.normal.y) >= abs(f.normal.z) else 2)
                            if ax == 0 and any(v.co.x <= lx0_s + 0.02 or v.co.x >= lx1_s - 0.02 for v in f.verts):
                                continue
                            if ax == 1 and any(v.co.y <= ly0_s + 0.02 or v.co.y >= ly1_s - 0.02 for v in f.verts):
                                continue
                            if ax == 2 and any(v.co.z <= z_min + 0.02 or v.co.z >= z_max - 0.02 for v in f.verts):
                                continue
                            for v in f.verts:
                                part_v_pushes[i][v.index].append((f.normal.copy(), amt))
            for i, (_, _, po) in enumerate(part_ranges):
                pbm = p_bms[i]
                if part_v_pushes[i]:
                    for vi, lst in part_v_pushes[i].items():
                        uniq = []
                        for nn, amt in lst:
                            matched = False
                            for idx_u, (un, uamt) in enumerate(uniq):
                                if nn.dot(un) > 0.95:
                                    if amt > uamt:
                                        uniq[idx_u] = (un, amt)
                                    matched = True
                                    break
                            if not matched:
                                uniq.append((nn, amt))
                        if len(uniq) == 1:
                            pbm.verts[vi].co += uniq[0][0] * uniq[0][1]
                        elif len(uniq) <= 3 and all(abs(uniq[a_i][0].dot(uniq[b_i][0])) < 0.15 for a_i in range(len(uniq)) for b_i in range(a_i + 1, len(uniq))):
                            for un, uamt in uniq:
                                pbm.verts[vi].co += un * uamt
                    pbm.to_mesh(po.data)
                    po.data.update()
                pbm.free()
        acc = part_ranges[0][2]
        for _, _, ot in part_ranges[1:]:
            try:
                acc = bool_union_pair(acc, ot, "MANIFOLD")
            except Exception:
                bool_fails += 1
                dirty_nodes.append(ot)
        bm_s = bmesh.new(); bm_s.from_mesh(acc.data)
        bpy.data.objects.remove(acc, do_unlink=True)
        bmesh.ops.recalc_face_normals(bm_s, faces=bm_s.faces)
        bm_s.normal_update()
        stem_bms[stem] = bm_s

    # Inter-stem 2mm overlap push (vertical AND horizontal interior seams; outer bbox untouched)
    stems = sorted(stem_bms.keys())
    bvhs = {s: BVHTree.FromBMesh(stem_bms[s], epsilon=0.0) for s in stems}
    bboxes = {s: get_bbox(bm_s) for s, bm_s in stem_bms.items()}
    lx0, lx1, ly0, ly1 = (live_bbox[0], live_bbox[1], live_bbox[2], live_bbox[3]) if live_bbox is not None else (-1e9, 1e9, -1e9, 1e9)
    stem_vert_n = collections.defaultdict(list)
    for s in stems:
        if s == "Floor_Slab":
            continue
        bm_s = stem_bms[s]; b0 = bboxes[s]
        for os_ in stems:
            if s == os_ or (os_ != "Floor_Slab" and s <= os_):
                continue
            ob = bboxes[os_]
            if not (b0[1] + 0.015 >= ob[0] and b0[0] - 0.015 <= ob[1] and
                    b0[3] + 0.015 >= ob[2] and b0[2] - 0.015 <= ob[3] and
                    b0[5] + 0.015 >= ob[4] and b0[4] - 0.015 <= ob[5]):
                continue
            obvh = bvhs[os_]
            for f in bm_s.faces:
                if f.calc_area() < 1e-5:
                    continue
                if os_ == "Floor_Slab" and abs(f.normal.z) >= 0.3:
                    continue
                c = f.calc_center_median()
                loc, onorm, idx, dist = obvh.find_nearest(c, 0.015)
                if idx is None or onorm.dot(f.normal) > -0.98:
                    continue
                sdist = (loc - c).dot(f.normal)
                if -0.002 <= sdist <= 0.013:
                    amt = max(0.004, sdist + 0.004)
                    ax = 0 if (abs(f.normal.x) >= abs(f.normal.y) and abs(f.normal.x) >= abs(f.normal.z)) else (1 if abs(f.normal.y) >= abs(f.normal.z) else 2)
                    if ax == 0 and any(v.co.x <= lx0 + 0.02 or v.co.x >= lx1 - 0.02 for v in f.verts):
                        continue
                    if ax == 1 and any(v.co.y <= ly0 + 0.02 or v.co.y >= ly1 - 0.02 for v in f.verts):
                        continue
                    if ax == 2 and any(v.co.z <= z_min + 0.02 or v.co.z >= z_max - 0.02 for v in f.verts):
                        continue
                    for v in f.verts:
                        stem_vert_n[(s, v.index)].append((f.normal.copy(), amt))
    pushed = 0
    for s, bm_s in stem_bms.items():
        bm_s.verts.ensure_lookup_table()
    for (s, vi), lst in stem_vert_n.items():
        uniq = []  # list of (normal, max_amt)
        for nn, amt in lst:
            matched = False
            for idx_u, (un, uamt) in enumerate(uniq):
                if nn.dot(un) > 0.95:
                    if amt > uamt:
                        uniq[idx_u] = (un, amt)
                    matched = True
                    break
            if not matched:
                uniq.append((nn, amt))
        if len(uniq) == 1:
            stem_bms[s].verts[vi].co += uniq[0][0] * uniq[0][1]
            pushed += 1
        elif len(uniq) <= 3 and all(abs(uniq[i][0].dot(uniq[j][0])) < 0.15 for i in range(len(uniq)) for j in range(i + 1, len(uniq))):
            for un, uamt in uniq:
                stem_bms[s].verts[vi].co += un * uamt
            pushed += 1
    print(f"MAIN_{fl}: stem_push_verts={pushed}")

    # Build stem objects with Floor_Slab FIRST as clean positive accumulator
    st_objs = []
    for s in stems:
        bm_s = stem_bms[s]
        bmesh.ops.recalc_face_normals(bm_s, faces=bm_s.faces)
        me = bpy.data.meshes.new(s + "_p")
        for cm in canon_mats:
            me.materials.append(cm)
        bm_s.to_mesh(me); bm_s.free()
        o = bpy.data.objects.new(s + "_p", me)
        bpy.context.scene.collection.objects.link(o)
        st_objs.append(o)
    st_objs.sort(key=lambda o: (0 if o.name == "Floor_Slab_p" else 1, o.name))
    pool = []
    if st_objs:
        acc = st_objs[0]
        for other in st_objs[1:]:
            try:
                acc = bool_union_pair(acc, other, "MANIFOLD")
            except Exception:
                bool_fails += 1
                pool.append(other)
        pool.insert(0, acc)
    print(f"  STEM_UNION remaining={len(pool)} fails={bool_fails}")

    # Fold dirty nodes onto unioned shell with EXACT solver (use_self=False first)
    if pool and dirty_nodes:
        main_acc = pool[0]
        for dn in dirty_nodes:
            try:
                main_acc = bool_union_pair(main_acc, dn, "EXACT", use_self=False, use_hole_tolerant=False)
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

    # Topology-preserving clean: NEVER run remove_doubles/dissolve_degenerate after MANIFOLD union!
    bm = bmesh.new(); bm.from_mesh(b_obj.data)
    op_pre = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    nm_pre = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
    za_pre = sum(1 for f in bm.faces if f.calc_area() < 1e-6)
    print(f"  PRE_CLEAN f={len(bm.faces)} op={op_pre} nm={nm_pre} za={za_pre}")
    bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="EAR_CLIP")
    cav_n, cav_f = drop_neg_cavities(bm)
    if cav_n:
        print(f"  DROPPED_NEG_CAVITIES={cav_n} faces={cav_f}")
    ref_bb = get_bbox(bm)
    bm, link_rm = collapse_short_edges_link_safe(bm, ref_bb, max_len=0.015, min_dot=0.95)
    ref_vol = bm.calc_volume(signed=True)
    bm, za_rm = collapse_za_safe(bm, ref_bb, ref_vol, area_thr=1e-6, max_len=10.0, max_iters=500)
    bm, sliv_rm = collapse_za_safe(bm, ref_bb, ref_vol, area_thr=2e-4, max_len=0.015, max_iters=200)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()
    op_post = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    nm_post = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
    za_post = sum(1 for f in bm.faces if f.calc_area() < 1e-6)
    za_needle_rm = 0
    if za_post > 0:
        bm, za_needle_rm = zc_mod._elim_collinear_tris(bm, max_ops=30, zero_area_only=True)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.normal_update()
        op_post = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        nm_post = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
        za_post = sum(1 for f in bm.faces if f.calc_area() < 1e-6)
    bm, unpinched_micro = unpinch_sub500um_edges(bm, ref_bb, thr=0.00065, target_len=0.0010)
    print(f"  POST_CLEAN f={len(bm.faces)} op={op_post} nm={nm_post} za={za_post} link_rm={link_rm} za_rm={za_rm} sliv_rm={sliv_rm} za_needle_rm={za_needle_rm} unpinched_micro={unpinched_micro}")
    # Refine material indices by projecting onto RGB-classified live BVH (preserves ceilings as slot 2)
    if bvh_live is not None:
        proj_hits = 0
        for f in bm.faces:
            c = f.calc_center_median()
            n = f.normal
            if n.z < -0.9 and c.z > z_min + 0.5:
                f.material_index = 2
                continue
            loc, norm, idx, dist = bvh_live.find_nearest(c, 0.08)
            if idx is not None and abs(n.dot(live_f_n[idx])) > 0.7 and live_f_mi[idx] != 5:
                f.material_index = live_f_mi[idx]
                proj_hits += 1
        print(f"  LIVE_MAT_PROJ hits={proj_hits}/{len(bm.faces)}")
    if live_glass_faces:
        gl_n, gl_a = add_open_glass_panes(bm, live_glass_faces, glass_slot=5)
        print(f"  OPEN_GLASS_PANES added={gl_n}/{len(live_glass_faces)} area={gl_a:.2f}m2")
    bm.to_mesh(b_obj.data); bm.free()
    print(f"  CLEAN za_rm={za_rm}")
    apply_planar_uv(b_obj.data, 1.0)
    used_mats = compact_unused_slots(b_obj)
    if op_post > 0 or nm_post > 0:
        b_obj.data.validate(verbose=False)
    assert len(b_obj.modifiers) == 0, f"Unapplied modifiers before save on {b_obj.name}: {[m.name for m in b_obj.modifiers]}"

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
