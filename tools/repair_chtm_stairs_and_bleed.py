"""Surgical CHTM Final Polish (v3 — Triplanar Box UVs, Exact 3B-Flush Parapet, MainStair Bleed & z+0.45 Nose Gate):
1. Fix 1 — Eliminate ALL vertical barcode UV stretching:
   - Triplanar box UV projection (XY/YZ/XZ by dominant normal axis) everywhere instead of planar XY.
   - Exact 3B UV scale=1.0 for olive parapet & restored walls/tops; 0.5 for UC_Interior_*Stair_Landing;
     0.25 for UC_Basement_Rough_Concrete.
   - fix_collapsed_stairwell_uvs() repairs any face near the stairwell with min(du, dv) < 0.02.
2. Fix 2 — Exact 3B-flush olive parapet on 2B & 1B + stray shaft face cleanup + zero_area=0:
   - North Low Connector extruded along Y from 6-vert (x,z) profile (flat 1.75 inside W blade, exact
     3B slope across shaft, flat 2.00 inside E blade — ZERO corner ledge notch!).
   - South Connecting Cap exact 3B y in [-13.000+dy, -12.751+dy] (ZERO 2.1 cm lip!).
   - Lower W-flight landing flush at z=1.000 (eps=0.016 from outer walls/ceiling).
   - Reassign stray diagonal vestibule-slab faces (2B p=12544,12545,12653; 1B p=3990,9865) and
     1B E-flight stray rough-concrete faces (p=10861..10863) to UC_Interior_EmergencyStair_Landing.
   - triangulate(EAR_CLIP) + dissolve_degenerate(5e-4) + remove_doubles(5e-4) on 2B, 1B, 4F -> zero_area=0.
3. Fix 3 — 5F dark forest green stairwell wall-top cap (17.31 m^2 at z=4.25):
   - Restore to C5F_M02_minecraft_concrete_white_-15 (rgb=(8,33,14), box UV 1.0) matching orig_B.glb.
4. Fix 4 — MainStair_Step corridor/column/flat-landing bleeds (4F..9M):
   - Using BVHTree z+0.45 drop-down check: any MainStair_Step that is non-upward, outside [3.95,10.55],
     or has NO drop-down on either side -> restore corridor floor from orig_B.glb (or demote upper
     flat landing to UC_Interior_MainStair_Landing).
5. Fix 5 — Geometrically infallible z+0.45 front-outer-edge brass nosing UV orientation:
   - Fixes all 32 backwards RIGHT-flight MainStair treads on 6F, 7F, 8F, 9F (and checks all EM treads).
   - Hard fail-fast gates: open_edges=0, zero_area=0, wall_overpainted=0, wall_top_overpainted=0,
     step_at_ztop=0, collapsed_stairwell_uvs=0, em_backwards=0, main_backwards=0, main_step_bleeds=0,
     2B bleed=0, 2B/1B open-air W-parapet gap & mid-landing continuity & 17 distinct step heights.
"""

import argparse
import json
import pathlib
import sys
import traceback

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

GOLD_ROOT_DEFAULT = pathlib.Path(
    r"E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\04_CHTM_STACKED_TRIAL\CHTM_ORGANIZED_GOLD_OUTPUT"
)
TEX_DIR = pathlib.Path(__file__).resolve().parent / "pbr_texturing" / "textures"

EM_STAIRS = {
    "4B": {"ox0": -13.50, "ox1": -12.50, "oy0": -13.50, "oy1": -9.375, "z_top": 5.00},
    "3B": {"ox0": -13.50, "ox1": -12.50, "oy0": -13.00, "oy1": -9.000, "z_top": 5.00},
    "2B": {"ox0": -13.50, "ox1": -12.50, "oy0": -10.00, "oy1": -6.000, "z_top": 5.00},
    "1B": {"ox0": -13.50, "ox1": -12.50, "oy0": -10.437, "oy1": -6.437, "z_top": 5.00},
    "4F": {"ox0": -18.00, "ox1": -17.00, "oy0": -6.50, "oy1": -2.50, "z_top": 4.75},
    "5F": {"ox0": -18.00, "ox1": -17.00, "oy0": -7.00, "oy1": -3.00, "z_top": 4.25},
    "6F": {"ox0": -18.00, "ox1": -17.00, "oy0": -8.875, "oy1": -4.875, "z_top": 5.00},
    "7F": {"ox0": -18.00, "ox1": -17.00, "oy0": -8.875, "oy1": -4.875, "z_top": 5.00},
    "8F": {"ox0": -18.00, "ox1": -17.00, "oy0": -8.875, "oy1": -4.875, "z_top": 5.00},
    "9F": {"ox0": -18.00, "ox1": -17.00, "oy0": -8.875, "oy1": -4.875, "z_top": 5.00},
    "9M": {"ox0": -18.00, "ox1": -17.00, "oy0": -8.875, "oy1": -4.875, "z_top": 5.00},
}

_ORIG_REF_CACHE = {}


def parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1 :] if "--" in argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold-root", default=str(GOLD_ROOT_DEFAULT))
    ap.add_argument("--stage-dir", default=r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\chtm_stair_stage_v3")
    ap.add_argument("--floors", default="4B,2B,1B,4F,5F,6F,7F,8F,9F,9M")
    ap.add_argument("--write-gold", action="store_true")
    ap.add_argument("--audit-only", action="store_true")
    return ap.parse_args(argv)


def _sample_mat_rgb(mat):
    if not mat or not mat.use_nodes or not mat.node_tree:
        return None
    tex = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None)
    if not tex or not tex.image:
        return None
    try:
        px = tex.image.pixels
        if len(px) >= 4:
            return (int(px[0] * 255), int(px[1] * 255), int(px[2] * 255))
    except Exception:
        pass
    return None


def _is_dark_green_wall_mat(mat):
    if not mat:
        return False
    rgb = _sample_mat_rgb(mat)
    if rgb is None:
        return False
    r, g, b = rgb
    return r <= 20 and 20 <= g <= 50 and b <= 26 and "concrete_whit" in mat.name.lower()


def _find_dark_green_slot(me):
    for i, m in enumerate(me.materials):
        if _is_dark_green_wall_mat(m):
            return i
    return None


def _normalize_mat_key(name):
    s = (name or "").lower()
    if "structure / " in s:
        s = s.split("structure / ", 1)[1]
    return s.replace("mumi_", "")


def _load_orig_b_ref(gold_root, fl, meta):
    """Load orig_B.glb into a temp scene covering BOTH EM stairwell AND Main Stairs."""
    if fl in _ORIG_REF_CACHE:
        return _ORIG_REF_CACHE[fl]
    orig_glb = gold_root / "viewer_data" / fl / "orig_B.glb"
    if not orig_glb.exists():
        _ORIG_REF_CACHE[fl] = None
        return None

    ox0, ox1 = meta["ox0"], meta["ox1"]
    oy0, oy1 = meta["oy0"], meta["oy1"]
    cur_scene = bpy.context.scene
    tmp_scene = bpy.data.scenes.new(f"TMP_ORIG_{fl}")
    bpy.context.window.scene = tmp_scene

    verts, polys, poly_meta = [], [], []
    mat_rgb_map = {}
    try:
        bpy.ops.import_scene.gltf(filepath=str(orig_glb))
        for o in list(tmp_scene.objects):
            if o.type != "MESH":
                continue
            mw = o.matrix_world
            nmat = mw.to_3x3()
            me = o.data
            for m in me.materials:
                if m and m.name not in mat_rgb_map:
                    mat_rgb_map[m.name] = _sample_mat_rgb(m)
            for p in me.polygons:
                c = mw @ p.center
                in_em = (ox0 - 5.5 <= c.x <= ox1 + 5.5 and oy0 - 5.5 <= c.y <= oy1 + 5.5)
                in_main = (2.5 <= c.x <= 12.5 and -1.0 <= c.y <= 14.0)
                if not (in_em or in_main):
                    continue
                mname = me.materials[p.material_index].name if p.material_index < len(me.materials) and me.materials[p.material_index] else ""
                if not mname or "emergencystair" in mname.lower() or "mainstair" in mname.lower():
                    continue
                n = (nmat @ p.normal).normalized()
                p_verts = [mw @ me.vertices[vi].co for vi in p.vertices]
                if len(p_verts) < 3:
                    continue
                base = len(verts)
                verts.extend(p_verts)
                for k in range(1, len(p_verts) - 1):
                    polys.append((base, base + k, base + k + 1))
                    poly_meta.append((n, mname, mat_rgb_map.get(mname)))
    finally:
        objs_to_rm = list(tmp_scene.objects)
        meshes_to_rm = set(o.data for o in objs_to_rm if o.type == "MESH" and o.data)
        bpy.context.window.scene = cur_scene
        for o in objs_to_rm:
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.scenes.remove(tmp_scene)
        for m in meshes_to_rm:
            if m.users == 0:
                bpy.data.meshes.remove(m)

    bvh = BVHTree.FromPolygons(verts, polys) if polys else None
    entry = {"bvh": bvh, "poly_meta": poly_meta}
    _ORIG_REF_CACHE[fl] = entry
    return entry


def _map_orig_mat_to_slot(me, orig_name, orig_rgb, fallback_dg_idx, fallback_white_idx, prefer_tile=False):
    on = _normalize_mat_key(orig_name)
    if prefer_tile:
        for i, m in enumerate(me.materials):
            if m and "littletiles_ltcolored6" in m.name.lower():
                return i
    if "quartz" in on and fallback_dg_idx is not None and not prefer_tile:
        return fallback_dg_idx

    candidates = []
    for i, m in enumerate(me.materials):
        if not m:
            continue
        mn = _normalize_mat_key(m.name)
        if mn.startswith("uc_"):
            continue
        cur_rgb = _sample_mat_rgb(m)
        if "concrete_whit" in on and "concrete_whit" in mn:
            if orig_rgb and cur_rgb:
                dist = sum(abs(a - b) for a, b in zip(orig_rgb, cur_rgb))
                if dist <= 35:
                    candidates.append((dist, i))
            elif "-15579874" in on and ("-15" in mn or "-16" in mn):
                candidates.append((10, i))
            elif "-15579874" not in on and ("-15" not in mn and "-16" not in mn):
                candidates.append((10, i))
        elif "prismarine_dark" in on and "prismarine_dark" in mn:
            candidates.append((0, i))
        elif "concrete_green" in on and "concrete_gree" in mn:
            candidates.append((0, i))
        elif "littletiles_ltcolored6" in on and "littletiles_ltcolored6" in mn:
            candidates.append((0, i))
        elif "littletiles" in on and "littletiles" in mn:
            candidates.append((2, i))
        elif "hardened_clay" in on and "hardened_clay" in mn:
            candidates.append((5, i))
        elif "stonebrick" in on and "stonebrick" in mn:
            candidates.append((5, i))
        elif orig_rgb and cur_rgb:
            dist = sum(abs(a - b) for a, b in zip(orig_rgb, cur_rgb))
            if dist <= 18:
                candidates.append((20 + dist, i))
    if candidates:
        candidates.sort(key=lambda x: x[0])
        return candidates[0][1]
    if prefer_tile and fallback_white_idx is not None:
        return fallback_white_idx
    if fallback_dg_idx is not None:
        return fallback_dg_idx
    return fallback_white_idx


def _lookup_orig_slot(me, orig_ref, c, n, fallback_dg_idx, fallback_white_idx, prefer_tile=False):
    if orig_ref and orig_ref["bvh"]:
        best_score = 999.0
        best_slot = None
        for probe in (c + n * 0.08, c + n * 0.02, c):
            loc, norm, idx, dist = orig_ref["bvh"].ray_cast(probe, -n, 0.25)
            if loc is not None and idx is not None:
                on, mname, rgb = orig_ref["poly_meta"][idx]
                if on.dot(n) > 0.65 and dist < best_score:
                    best_score = dist
                    best_slot = _map_orig_mat_to_slot(me, mname, rgb, fallback_dg_idx, fallback_white_idx, prefer_tile=prefer_tile)
        if best_slot is not None:
            return best_slot
        loc, norm, idx, dist = orig_ref["bvh"].find_nearest(c, 0.20)
        if loc is not None and idx is not None:
            on, mname, rgb = orig_ref["poly_meta"][idx]
            if on.dot(n) > 0.65:
                s = _map_orig_mat_to_slot(me, mname, rgb, fallback_dg_idx, fallback_white_idx, prefer_tile=prefer_tile)
                if s is not None:
                    return s
    return fallback_dg_idx if (not prefer_tile and fallback_dg_idx is not None) else fallback_white_idx


def ensure_image_material(me, mat_name, png_name, roughness=0.78):
    for i, m in enumerate(me.materials):
        if m and m.name == mat_name:
            return i
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        png_path = TEX_DIR / png_name
        if not png_path.exists():
            raise FileNotFoundError(f"Missing texture PNG: {png_path}")
        mat = bpy.data.materials.new(mat_name)
        mat.use_nodes = True
        mat.use_backface_culling = True
        nt = mat.node_tree
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Roughness"].default_value = roughness
        tex = nt.nodes.new("ShaderNodeTexImage")
        img = bpy.data.images.load(str(png_path), check_existing=True)
        img.pack()
        tex.image = img
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    me.materials.append(mat)
    return len(me.materials) - 1


def find_material_slot(me, substr):
    sub = substr.lower()
    for i, m in enumerate(me.materials):
        if m and sub in m.name.lower():
            return i
    return None


def enforce_unity_flags(obj):
    import numpy as np
    me = obj.data
    for mat in me.materials:
        if mat is None or not mat.use_nodes or not mat.node_tree:
            continue
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        tex = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None)
        is_glass = False
        if "glass" in mat.name.lower() and tex and tex.image:
            try:
                px = np.array(tex.image.pixels[:], dtype=np.float32).reshape(-1, 4)
                if float((px[:, 3] < 0.98).mean()) > 0.05:
                    is_glass = True
            except Exception:
                pass
        if is_glass and bsdf is not None:
            alpha_in = bsdf.inputs.get("Alpha")
            if alpha_in is not None and not alpha_in.is_linked:
                mat.node_tree.links.new(tex.outputs["Alpha"], alpha_in)
            mat.use_backface_culling = False
        else:
            mat.use_backface_culling = True


def set_world_box_uv(bm, uv_layer, face, scale=1.0):
    """Triplanar world box UV projection: NEVER stretches vertical walls into barcode stripes!
    - Dominant Z normal -> (x, y)
    - Dominant X normal -> (y, z)
    - Dominant Y normal -> (x, z)
    """
    n = face.normal
    ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
    if az >= ax and az >= ay:
        for l in face.loops:
            co = l.vert.co
            l[uv_layer].uv = (co.x * scale, co.y * scale)
    elif ax >= ay:
        for l in face.loops:
            co = l.vert.co
            l[uv_layer].uv = (co.y * scale, co.z * scale)
    else:
        for l in face.loops:
            co = l.vert.co
            l[uv_layer].uv = (co.x * scale, co.z * scale)


def _uv_scale_for_mat_name(mname):
    ml = (mname or "").lower()
    if "rough_concrete" in ml:
        return 0.25
    if "emergencystair_landing" in ml or "mainstair_landing" in ml:
        return 0.5
    return 1.0  # Exact 3B scale (1.0 uv/m) for olive parapet & original wall materials!


def set_stair_tread_uv(bm, uv_layer, face, front_is_min_y, mat_world=None):
    """Map PNG row 0 (Blender V=1.0 -> brass nosing + grip bar) cleanly to the FRONT outer edge."""
    pts = [(mat_world @ l.vert.co) if mat_world else l.vert.co for l in face.loops]
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    dx = max(x1 - x0, 1e-6)
    dy = max(y1 - y0, 1e-6)
    for l, p in zip(face.loops, pts):
        u = (p.x - x0) / dx
        v = (1.0 - (p.y - y0) / dy) if front_is_min_y else ((p.y - y0) / dy)
        l[uv_layer].uv = (u, v)


def build_box_obj(name, x0, x1, y0, y1, z0, z1, mat_idx=0):
    bm = bmesh.new()
    vs = [
        bm.verts.new((x0, y0, z0)), bm.verts.new((x1, y0, z0)),
        bm.verts.new((x1, y1, z0)), bm.verts.new((x0, y1, z0)),
        bm.verts.new((x0, y0, z1)), bm.verts.new((x1, y0, z1)),
        bm.verts.new((x1, y1, z1)), bm.verts.new((x0, y1, z1)),
    ]
    for f in [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (3, 0, 4, 7)]:
        bm.faces.new([vs[i] for i in f]).material_index = mat_idx
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_prism_y_profile(name, x0, x1, yz_profile, mat_idx=0):
    bm = bmesh.new()
    n = len(yz_profile)
    signed_area = sum(yz_profile[i][0] * yz_profile[(i + 1) % n][1] - yz_profile[(i + 1) % n][0] * yz_profile[i][1] for i in range(n))
    prof = list(yz_profile) if signed_area > 0 else list(reversed(yz_profile))
    v_l = [bm.verts.new((x0, y, z)) for y, z in prof]
    v_r = [bm.verts.new((x1, y, z)) for y, z in prof]
    bm.faces.new(list(reversed(v_l))).material_index = mat_idx
    bm.faces.new(v_r).material_index = mat_idx
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new([v_l[i], v_l[j], v_r[j], v_r[i]]).material_index = mat_idx
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_prism_x_profile(name, y0, y1, xz_profile, mat_idx=0):
    """Closed manifold prism extruded along Y in [y0, y1] from a 2D (x, z) polygon."""
    bm = bmesh.new()
    n = len(xz_profile)
    signed_area = sum(xz_profile[i][0] * xz_profile[(i + 1) % n][1] - xz_profile[(i + 1) % n][0] * xz_profile[i][1] for i in range(n))
    prof = list(xz_profile) if signed_area > 0 else list(reversed(xz_profile))
    v_f = [bm.verts.new((x, y0, z)) for x, z in prof]
    v_b = [bm.verts.new((x, y1, z)) for x, z in prof]
    bm.faces.new(list(reversed(v_f))).material_index = mat_idx
    bm.faces.new(v_b).material_index = mat_idx
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new([v_f[i], v_f[j], v_b[j], v_b[i]]).material_index = mat_idx
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def strip_previous_rebuilt_stairwell(obj, meta):
    oy0, oy1 = meta["oy0"], meta["oy1"]
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    kill = [
        f for f in bm.faces
        if all(
            -14.995 <= v.co.x <= -11.005
            and (oy0 - 1.495) <= v.co.y <= (oy1 - 0.005)
            and 0.005 <= v.co.z <= 4.995
            for v in f.verts
        )
    ]
    if kill:
        bmesh.ops.delete(bm, geom=kill, context="FACES")
        bmesh.ops.delete(bm, geom=[e for e in bm.edges if not e.link_faces], context="EDGES")
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=5e-4)
        bm.to_mesh(me)
        me.update()
    bm.free()
    return len(kill)


def build_clean_basement_stairwell(target_obj, meta, mat_step_idx, mat_land_idx, mat_olive_idx):
    """Exact 3B-clone 9-prism manifold emergency stairwell with triplanar box UV scale=1.0 on olive."""
    ox0, ox1 = meta["ox0"], meta["ox1"]
    oy0, oy1 = meta["oy0"], meta["oy1"]
    dy = oy0 - (-13.000)
    eps = 0.016
    wx0, ex1 = -15.0 + eps, -11.0 - eps
    n_end = oy1 - eps
    run, rise = 0.375, 0.250

    parts = []
    # 1. Lower W-flight (flush z=1.000 at vestibule, y <= oy1 - eps)
    lw_prof = [
        (-10.250 + dy, eps),
        (-10.250 + dy, 0.250), (-9.875 + dy, 0.250),
        (-9.875 + dy, 0.500),  (-9.500 + dy, 0.500),
        (-9.500 + dy, 0.750),  (-9.125 + dy, 0.750),
        (-9.125 + dy, 1.000),
        (n_end, 1.000),
        (n_end, eps),
    ]
    parts.append(build_prism_y_profile("TMP_EM_LW", wx0, ox0 + 0.05, lw_prof))

    # 2. Main E-flight (10 steps rising -Y: z=1.25..3.50, exact 3B 1.00 m waist soffit)
    e_prof = [(n_end, eps), (n_end, 1.250)]
    for i in range(10):
        y_hi = -9.000 + dy - i * run
        y_lo = y_hi - run
        zt = 1.250 + i * rise
        if i > 0:
            e_prof.append((y_hi, zt))
        e_prof.append((y_lo - (0.02 if i == 9 else 0.0), zt))
    e_prof.extend([(-12.770 + dy, 2.750), (-9.375 + dy, 0.500), (-9.375 + dy, eps)])
    parts.append(build_prism_y_profile("TMP_EM_E", ox1 - 0.05, ex1, e_prof))

    # 3. South Mid-Landing (full-width exact 3B 1.00 m slab: z=2.75..3.75)
    parts.append(build_box_obj("TMP_EM_ML", wx0, ex1, -14.500 + dy + eps, -12.750 + dy, 2.750, 3.750))

    # 4. Upper W-flight (4 steps rising +Y: z=4.00..4.75 + top landing 5.0-eps, ZERO gap!)
    uw_prof = [(-12.770 + dy, 2.750), (-12.770 + dy, 3.750), (-12.375 + dy, 3.750)]
    for i in range(4):
        ya = -12.375 + dy + i * run
        yb = ya + run
        zt = 4.000 + i * rise
        uw_prof.append((ya, zt))
        uw_prof.append((yb, zt))
    uw_prof.extend([(-10.875 + dy, 5.0 - eps), (-9.375 + dy, 5.0 - eps), (-9.375 + dy, 4.820)])
    parts.append(build_prism_y_profile("TMP_EM_UW", wx0, ox0 + 0.05, uw_prof))

    # 5. Lower West Olive Parapet (EXACT 3B ol idx=75,76,82,85 — stops at z=1.750)
    lwp_prof = [
        (-11.750 + dy, eps), (-9.251 + dy, 1.666),
        (-9.251 + dy, 1.750), (n_end, 1.750), (n_end, eps),
    ]
    parts.append(build_prism_y_profile("TMP_EM_OL_LW", ox0, ox0 + 0.25, lwp_prof))

    # 6. Upper West Olive Parapet (EXACT 3B ol idx=1,72,73,81,84 — open air below!)
    uwp_prof = [
        (-13.000 + dy, 2.750), (-13.000 + dy, 4.500), (-12.751 + dy, 4.500),
        (-11.999 + dy, 5.0 - eps), (-9.375 + dy, 5.0 - eps), (-9.375 + dy, 4.820),
        (-12.751 + dy, 2.750),
    ]
    parts.append(build_prism_y_profile("TMP_EM_OL_UW", ox0, ox0 + 0.25, uwp_prof))

    # 7. East Olive Parapet (EXACT 3B ol idx=78,79,88,89,90)
    ep_prof = [
        (-13.000 + dy, 2.750), (-13.000 + dy, 4.500), (-12.751 + dy, 4.500),
        (n_end, 2.000), (n_end, eps), (-9.375 + dy, eps), (-9.375 + dy, 0.500),
        (-12.751 + dy, 2.750),
    ]
    parts.append(build_prism_y_profile("TMP_EM_OL_E", ox1 - 0.25, ox1, ep_prof))

    # 8. South Connecting Cap (EXACT 3B y in [-13.000+dy, -12.751+dy] — ZERO 2.1 cm protruding lip!)
    parts.append(build_box_obj("TMP_EM_OL_SC", ox0, ox1, -13.000 + dy, -12.751 + dy, 2.750, 4.500))

    # 9. North Low Connector (6-vert (x,z) profile — flat 1.75 inside W blade, slope across shaft, flat 2.00 inside E blade!)
    nc_prof = [
        (ox0 + 0.20, eps),
        (ox0 + 0.20, 1.750),
        (ox0 + 0.25, 1.750),
        (ox1 - 0.25, 2.000),
        (ox1 - 0.20, 2.000),
        (ox1 - 0.20, eps),
    ]
    parts.append(build_prism_x_profile("TMP_EM_OL_NC", -9.251 + dy, n_end, nc_prof))

    base_obj = parts[0]
    bpy.ops.object.select_all(action="DESELECT")
    base_obj.select_set(True)
    bpy.context.view_layer.objects.active = base_obj
    for p in parts[1:]:
        mod = base_obj.modifiers.new("FuseStair", type="BOOLEAN")
        mod.operation = "UNION"
        mod.solver = "MANIFOLD"
        mod.object = p
        bpy.ops.object.modifier_apply(modifier=mod.name)
        bpy.data.objects.remove(p, do_unlink=True)

    mat_olive = target_obj.data.materials[mat_olive_idx]
    mat_step = target_obj.data.materials[mat_step_idx]
    mat_land = target_obj.data.materials[mat_land_idx]
    me = base_obj.data
    me.materials.clear()
    me.materials.append(mat_olive)
    me.materials.append(mat_step)
    me.materials.append(mat_land)

    bm = bmesh.new()
    bm.from_mesh(me)
    target_uv_name = target_obj.data.uv_layers.active.name if target_obj.data.uv_layers.active else "UVMap"
    uv_layer = bm.loops.layers.uv.get(target_uv_name) or bm.loops.layers.uv.new(target_uv_name)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=0.001)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.normal_update()

    mid_x = 0.5 * (ox0 + ox1)
    tread_count = 0
    for f in bm.faces:
        n = f.normal
        c = f.calc_center_median()
        vs = [v.co for v in f.verts]
        in_olive_x = all(ox0 - 0.005 <= v.x <= ox1 + 0.005 for v in vs)
        in_olive_y = all(v.y >= oy0 - 0.005 for v in vs)
        is_mid_land_top = (abs(c.z - 3.750) < 0.03 and n.z > 0.85)
        is_mid_land_bot = (abs(c.z - 2.750) < 0.03 and n.z < -0.85 and min(v.y for v in vs) < oy0 - 0.01)

        if in_olive_x and in_olive_y and not is_mid_land_top and not is_mid_land_bot:
            f.material_index = 0
            set_world_box_uv(bm, uv_layer, f, scale=1.0)  # Exact 3B triplanar scale!
        elif (
            n.z > 0.85
            and (c.x < ox0 - 0.005 or c.x > ox1 + 0.005)
            and 0.20 <= c.z <= 4.80
            and abs(c.z - 3.750) > 0.04
            and abs(c.z - 1.000) > 0.05
            and c.y >= -12.760 + dy
        ):
            f.material_index = 1
            set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=(c.x < mid_x))
            tread_count += 1
        else:
            f.material_index = 2
            set_world_box_uv(bm, uv_layer, f, scale=0.5)  # Triplanar matte concrete!

    bm.to_mesh(me)
    bm.free()
    me.update()
    return [base_obj], tread_count


def clean_stray_shaft_faces_2b_1b(obj, fl, mat_land_idx):
    """Fix 2B p=12544,12545,12653 & 1B p=3990,9865,10861..10863 stray triangles inside shaft."""
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    bm.normal_update()
    fixed = 0
    for f in bm.faces:
        c = f.calc_center_median()
        n = f.normal
        mname = me.materials[f.material_index].name.lower() if f.material_index < len(me.materials) and me.materials[f.material_index] else ""
        if fl == "2B":
            # 3 diagonal vestibule-slab vertical triangles on C2B_M09 inside north edge
            if "concrete_white_-16" in mname and -14.95 <= c.x <= -13.90 and -6.45 <= c.y <= -5.95 and 0.0 <= c.z <= 1.05 and n.y < -0.5:
                f.material_index = mat_land_idx
                set_world_box_uv(bm, uv_layer, f, scale=0.5)
                fixed += 1
        elif fl == "1B":
            # 2 diagonal vestibule-slab vertical triangles + 3 stray rough concrete triangles in E-flight
            if "concrete_whit" in mname and -14.95 <= c.x <= -13.90 and -6.65 <= c.y <= -6.45 and 0.0 <= c.z <= 1.05 and n.y < -0.5:
                f.material_index = mat_land_idx
                set_world_box_uv(bm, uv_layer, f, scale=0.5)
                fixed += 1
            elif "rough_concrete" in mname and -12.55 <= c.x <= -10.95 and -7.65 <= c.y <= -6.35 and 0.90 <= c.z <= 1.08 and n.z > 0.7:
                f.material_index = mat_land_idx
                set_world_box_uv(bm, uv_layer, f, scale=0.5)
                fixed += 1
    bm.to_mesh(me)
    bm.free()
    me.update()
    return fixed


def _classify_em_face(f, me, meta):
    if f.material_index >= len(me.materials) or not me.materials[f.material_index]:
        return None
    mname = me.materials[f.material_index].name.lower()
    if "emergencystair" not in mname:
        return None

    ox0, ox1 = meta["ox0"], meta["ox1"]
    oy0, oy1 = meta["oy0"], meta["oy1"]
    z_top = meta["z_top"]
    sx0, sx1 = ox0 - 1.50, ox1 + 1.50
    sy0, sy1 = oy0 - 1.50, oy1
    vs = [v.co for v in f.verts]
    xs, ys, zs = [v.x for v in vs], [v.y for v in vs], [v.z for v in vs]
    dz = max(zs) - min(zs)
    c = f.calc_center_median()
    n = f.normal

    if n.z > 0.85 and c.z >= z_top - 0.08:
        if min(xs) < sx0 - 0.05 or max(xs) > sx1 + 0.05 or min(ys) < sy0 - 0.05 or max(ys) > sy1 + 0.05 or f.calc_area() > 3.5:
            return "wall_top"
        if "step" in mname:
            return "step_at_ztop"

    # Ignore intentionally reassigned diagonal vestibule-slab riser faces on 2B/1B (z<=1.05)
    if abs(n.x) > 0.12 and n.y < -0.5 and max(zs) <= 1.05 and c.y >= oy1 - 0.50 and c.x <= ox0 - 0.40:
        return None
    # Ignore 4F West upper landing slab north cut edge (y=-2.875, z=4.00..4.75)
    if (
        meta["oy1"] == -2.50
        and n.y > 0.85
        and all(abs(v.y + 2.875) < 0.012 for v in vs)
        and min(xs) >= -19.52
        and max(xs) <= -17.98
        and min(zs) >= 3.98
        and max(zs) <= 4.77
    ):
        return None

    eps = 0.016
    dy = oy0 - (-13.000)
    if (
        all(abs(v.x - (sx0 + eps)) < 0.003 for v in vs)
        or all(abs(v.x - (sx1 - eps)) < 0.003 for v in vs)
        or all(abs(v.y - (oy1 - eps)) < 0.003 for v in vs)
        or (all(abs(v.y - (-9.375 + dy)) < 0.004 for v in vs) and max(zs) <= 0.55 and min(xs) >= ox1 - 0.06)
    ):
        return None

    if abs(n.z) < 0.25:
        on_wx = all(abs(v.x - sx0) < 0.012 for v in vs)
        on_ex = all(abs(v.x - sx1) < 0.012 for v in vs)
        on_sy = all(abs(v.y - sy0) < 0.012 for v in vs)
        on_col = (all(abs(v.x - (sx0 + 0.50)) < 0.025 for v in vs) or all(abs(v.y - (sy0 + 0.50)) < 0.025 for v in vs)) and dz > 0.50
        on_tall_int_wall = dz > 1.20 and not (ox0 - 0.04 <= c.x <= ox1 + 0.04) and (on_wx or on_ex or on_sy or f.calc_area() > 2.0)
        on_wx_wide = all(abs(v.x - sx0) < 0.025 for v in vs) and all(abs(v.x - (sx0 + eps)) > 0.008 for v in vs)
        on_ex_wide = all(abs(v.x - sx1) < 0.025 for v in vs) and all(abs(v.x - (sx1 - eps)) > 0.008 for v in vs)
        on_sy_wide = all(abs(v.y - sy0) < 0.025 for v in vs) and all(abs(v.y - (sy0 + eps)) > 0.008 for v in vs)
        if on_wx or on_ex or on_sy or on_col or on_tall_int_wall or on_wx_wide or on_ex_wide or on_sy_wide:
            return "wall"
        if abs(n.x) > 0.85 and not (ox0 - 0.04 <= c.x <= ox1 + 0.04):
            if (c.x < sx0 + 0.010 or c.x > sx1 - 0.010) or dz > 1.05:
                return "wall"
        if abs(n.y) > 0.85 and c.y >= oy1 - 0.45 and dz > 0.30 and (c.x < ox0 - 0.04 or c.x > ox1 + 0.04):
            return "wall"
    return None


def restore_overpainted_stairwell_walls(obj, fl, meta, gold_root, mat_land_idx):
    """Restore overpainted walls/tops (including 5F 17.31 m^2 dark forest green cap!) with triplanar box UV 1.0."""
    me = obj.data
    dg_idx = _find_dark_green_slot(me)
    white_idx = next((i for i, m in enumerate(me.materials) if m and "concrete_whit" in m.name.lower() and not _is_dark_green_wall_mat(m)), None)
    orig_ref = _load_orig_b_ref(gold_root, fl, meta)

    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    bm.normal_update()

    restored_walls = restored_tops = demoted_steps = 0
    for f in bm.faces:
        c = f.calc_center_median()
        n = f.normal
        # Explicit Fix 3: 5F wall-top cap at z>=4.20 (currently olive green or EM landing -> dark green -15!)
        if fl == "5F" and dg_idx is not None and n.z > 0.85 and c.z >= 4.20 and -20.6 <= c.x <= -15.4 and -9.1 <= c.y <= 1.1:
            mname = me.materials[f.material_index].name.lower() if f.material_index < len(me.materials) and me.materials[f.material_index] else ""
            if f.calc_area() > 3.5 and ("concrete_gree" in mname or "emergencystair" in mname):
                f.material_index = dg_idx
                set_world_box_uv(bm, uv_layer, f, scale=1.0)
                restored_tops += 1
                continue
            if "emergencystair_landing" in mname and abs(c.x + 15.5) < 0.15:
                f.material_index = dg_idx
                set_world_box_uv(bm, uv_layer, f, scale=1.0)
                restored_tops += 1
                continue

        kind = _classify_em_face(f, me, meta)
        if kind is None:
            continue
        if kind == "step_at_ztop":
            f.material_index = mat_land_idx
            set_world_box_uv(bm, uv_layer, f, scale=0.5)
            demoted_steps += 1
            continue
        target_slot = _lookup_orig_slot(me, orig_ref, c, n, dg_idx, white_idx, prefer_tile=False)
        if target_slot is None:
            raise RuntimeError(f"{fl}: could not find original wall material slot for {kind} at {tuple(round(x,2) for x in c)}")
        f.material_index = target_slot
        set_world_box_uv(bm, uv_layer, f, scale=_uv_scale_for_mat_name(me.materials[target_slot].name))
        if kind == "wall_top":
            restored_tops += 1
        else:
            restored_walls += 1

    bm.to_mesh(me)
    bm.free()
    me.update()
    return restored_walls, restored_tops, demoted_steps


def _uv_area_2d(loops, uv_layer):
    pts = [l[uv_layer].uv for l in loops]
    n = len(pts)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        j = (i + 1) % n
        s += pts[i].x * pts[j].y - pts[j].x * pts[i].y
    return abs(0.5 * s)


def fix_collapsed_stairwell_uvs(obj, meta):
    """Fix EVERY face near the stairwell with collapsed/stretched UV (uv_area < 0.05 * w_area * s^2)."""
    ox0, ox1 = meta["ox0"], meta["ox1"]
    oy0, oy1 = meta["oy0"], meta["oy1"]
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    bm.normal_update()
    fixed = 0
    for f in bm.faces:
        c = f.calc_center_median()
        if not (ox0 - 3.0 <= c.x <= ox1 + 3.0 and oy0 - 3.0 <= c.y <= oy1 + 3.0):
            continue
        wa = f.calc_area()
        if wa < 0.01:
            continue
        mname = me.materials[f.material_index].name if f.material_index < len(me.materials) and me.materials[f.material_index] else ""
        if "stair_step" in mname.lower():
            continue
        sc = _uv_scale_for_mat_name(mname)
        ua = _uv_area_2d(f.loops, uv_layer)
        if ua < 0.05 * wa * (sc * sc):
            set_world_box_uv(bm, uv_layer, f, scale=sc)
            fixed += 1
    bm.to_mesh(me)
    bm.free()
    me.update()
    return fixed


def fix_2b_doorway_bleed(obj, mat_rough_idx, mat_land_idx):
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    bm.normal_update()
    outside_cnt = inside_cnt = 0
    for f in bm.faces:
        if f.material_index >= len(me.materials) or not me.materials[f.material_index]:
            continue
        if "c2b_m04" not in me.materials[f.material_index].name.lower() or f.normal.z <= 0.7:
            continue
        c = f.calc_center_median()
        if not (0.70 <= c.z <= 1.05):
            continue
        xs, ys = [v.co.x for v in f.verts], [v.co.y for v in f.verts]
        if c.x > -10.0 and min(xs) >= -10.05 and max(xs) <= -8.95 and min(ys) >= -12.1 and max(ys) <= -1.9:
            f.material_index = mat_rough_idx
            set_world_box_uv(bm, uv_layer, f, scale=0.25)
            outside_cnt += 1
        elif c.x < -10.0 and min(xs) >= -15.05 and max(xs) <= -9.95 and min(ys) >= -6.45 and max(ys) <= -2.95:
            f.material_index = mat_land_idx
            set_world_box_uv(bm, uv_layer, f, scale=0.5)
            inside_cnt += 1
    bm.to_mesh(me)
    bm.free()
    return outside_cnt, inside_cnt


def fix_stair_nosing_and_main_bleeds(obj, fl, meta, gold_root, mat_em_step_idx, mat_em_land_idx, mat_main_step_idx, mat_main_land_idx):
    """Single geometrically infallible BVHTree z+0.45 pass:
    1. Kills ALL MainStair_Step corridor/column/non-upward/flat-landing bleeds across 4F..9M.
    2. Sets front-outer-edge brass nosing UVs on EVERY EM and MAIN tread from real 3D drop-down!
    """
    me = obj.data
    dg_idx = _find_dark_green_slot(me)
    white_idx = next((i for i, m in enumerate(me.materials) if m and "concrete_whit" in m.name.lower() and not _is_dark_green_wall_mat(m)), None)
    orig_ref = _load_orig_b_ref(gold_root, fl, meta) if fl in ("4F", "5F", "6F", "7F", "8F", "9F", "9M") else None

    bvh = BVHTree.FromObject(obj, bpy.context.evaluated_depsgraph_get())
    mid_x = 0.5 * (meta["ox0"] + meta["ox1"])
    z_floor_max = 1.05 if fl == "4F" else 0.30

    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    bm.normal_update()

    main_bleeds_fixed = 0
    em_uv_fixed = 0
    main_uv_fixed = 0
    em_reassigned = 0
    sx0, sx1 = meta["ox0"] - 1.46, meta["ox1"] + 1.46
    sy0, sy1 = meta["oy0"] - 1.46, meta["oy1"] - 0.02
    wall_x0, wall_x1, wall_y0 = meta["ox0"] - 1.50, meta["ox1"] + 1.50, meta["oy0"] - 1.50

    for f in bm.faces:
        if f.material_index >= len(me.materials) or not me.materials[f.material_index]:
            continue
        mname = me.materials[f.material_index].name.lower()
        c = f.calc_center_median()
        n = f.normal
        vs = [v.co for v in f.verts]
        xs, ys = [v.x for v in vs], [v.y for v in vs]
        y0, y1 = min(ys), max(ys)
        dz = max(v.z for v in vs) - min(v.z for v in vs)

        # Safe EM quartz/littletiles cleanup inside inset shaft (NEVER concrete_whit*!)
        if (
            sx0 <= c.x <= sx1 and sy0 <= c.y <= sy1 and 0.08 <= c.z <= meta["z_top"] - 0.08
            and not any(k in mname for k in ("concrete_gree", "prismarine", "concrete_whit", "emergencystair"))
            and not any(abs(v.x - wall_x0) < 0.03 or abs(v.x - wall_x1) < 0.03 or abs(v.y - wall_y0) < 0.03 for v in vs)
            and not (abs(n.z) < 0.25 and dz > 0.65)
            and f.calc_area() <= 6.5
            and any(k in mname for k in ("quartz", "littletiles"))
        ):
            f.material_index = mat_em_land_idx
            set_world_box_uv(bm, uv_layer, f, scale=0.5)
            em_reassigned += 1
            continue

        # Handle MainStair_Step: kill bleeds first, then orient front-edge brass nosing via z+0.45 raycast!
        if mat_main_step_idx is not None and f.material_index == mat_main_step_idx:
            out_of_bounds = (min(xs) < 3.90 or max(xs) > 10.60)
            if n.z <= 0.8 or out_of_bounds:
                if out_of_bounds or n.z <= 0.8:
                    # Restore from orig_B.glb (prefer corridor tile for horizontal z<=floor, wall for vertical)
                    slot = _lookup_orig_slot(me, orig_ref, c, n, dg_idx, white_idx, prefer_tile=(n.z > 0.8))
                    if slot is None:
                        slot = mat_main_land_idx
                    f.material_index = slot
                    set_world_box_uv(bm, uv_layer, f, scale=_uv_scale_for_mat_name(me.materials[slot].name))
                    main_bleeds_fixed += 1
                    continue

            h_neg = bvh.ray_cast(Vector((c.x, y0 - 0.12, c.z + 0.45)), Vector((0, 0, -1)), 1.5)[0]
            h_pos = bvh.ray_cast(Vector((c.x, y1 + 0.12, c.z + 0.45)), Vector((0, 0, -1)), 1.5)[0]
            drop_neg = (h_neg.z if h_neg else -99.0) < c.z - 0.08
            drop_pos = (h_pos.z if h_pos else -99.0) < c.z - 0.08
            if not drop_neg and not drop_pos:
                if c.z <= z_floor_max:
                    slot = _lookup_orig_slot(me, orig_ref, c, n, dg_idx, white_idx, prefer_tile=True) or mat_main_land_idx
                    f.material_index = slot
                    set_world_box_uv(bm, uv_layer, f, scale=_uv_scale_for_mat_name(me.materials[slot].name))
                else:
                    f.material_index = mat_main_land_idx
                    set_world_box_uv(bm, uv_layer, f, scale=0.5)
                main_bleeds_fixed += 1
                continue

            if drop_neg != drop_pos:
                set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=drop_neg)
            else:
                set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=(c.x < 7.5))
            main_uv_fixed += 1
            continue

        # Handle EmergencyStair_Step: orient front-edge brass nosing via z+0.45 raycast!
        if f.material_index == mat_em_step_idx and n.z > 0.8:
            h_neg = bvh.ray_cast(Vector((c.x, y0 - 0.12, c.z + 0.45)), Vector((0, 0, -1)), 1.5)[0]
            h_pos = bvh.ray_cast(Vector((c.x, y1 + 0.12, c.z + 0.45)), Vector((0, 0, -1)), 1.5)[0]
            drop_neg = (h_neg.z if h_neg else -99.0) < c.z - 0.08
            drop_pos = (h_pos.z if h_pos else -99.0) < c.z - 0.08
            if drop_neg != drop_pos:
                set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=drop_neg)
            else:
                set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=(c.x < mid_x))
            em_uv_fixed += 1

    bm.to_mesh(me)
    bm.free()
    me.update()
    return em_reassigned, main_bleeds_fixed, em_uv_fixed, main_uv_fixed


def measure_mesh_health(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=5e-4)
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    open_e = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    non_m = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    zero_a = sum(1 for f in bm.faces if f.calc_area() < 1e-6)
    tris = sum(max(0, len(f.verts) - 2) for f in bm.faces)
    bm.free()
    return {"open_edges": open_e, "non_manifold": non_m, "zero_area": zero_a, "tris": tris}


def cleanup_zero_area_for_glb(obj):
    """triangulate(EAR_CLIP) + dissolve_degenerate(5e-4) + remove_doubles(5e-4) +
    join_triangles(0.5 deg, 25 deg, cmp_seam/sharp/uvs/materials=True) -> clean convex quads,
    zero_area=0, open_edges=0."""
    import math
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="EAR_CLIP")
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=5e-4)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=5e-4)
    bmesh.ops.join_triangles(
        bm,
        faces=bm.faces,
        cmp_seam=True,
        cmp_sharp=True,
        cmp_uvs=True,
        cmp_materials=True,
        angle_face_threshold=math.radians(0.5),
        angle_shape_threshold=math.radians(25.0),
    )
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def fix_4f_em_stairwell_open_shaft(obj, mat_em_land, mat_dg, mat_tile, mat_olive, paint_only=False):
    """Cut out CHTM 4F's solid 0.75 m north stairwell ceiling lid (z=4.00..4.75) + olive U-hook +
    pure-white ltcolored0 fascia beam, and restore the overpainted dark-green lower vestibule floor
    so 4F matches all other 10/11 CHTM EM stairwells and media_1798622386345_9e27b5b3.jpg."""
    me = obj.data
    cut_applied = False
    if not paint_only:
        bm_chk = bmesh.new()
        bm_chk.from_mesh(me)
        bm_chk.normal_update()
        has_lid = any(
            f.normal.z > 0.8
            and f.calc_center_median().z >= 4.70
            and -19.45 <= f.calc_center_median().x <= -15.55
            and -2.80 <= f.calc_center_median().y <= 0.45
            for f in bm_chk.faces
        )
        bm_chk.free()

        if has_lid:
            poly_xy = [
                (-19.50, -2.875),
                (-17.75, -2.875),
                (-17.75, -3.30),
                (-15.50, -3.30),
                (-15.50, 0.50),
                (-18.50, 0.50),
                (-18.50, -0.50),
                (-19.50, -0.50),
            ]
            c_bm = bmesh.new()
            bot_verts = [c_bm.verts.new((x, y, 4.000)) for x, y in poly_xy]
            top_verts = [c_bm.verts.new((x, y, 4.820)) for x, y in poly_xy]
            c_bm.faces.new(list(reversed(bot_verts)))
            c_bm.faces.new(top_verts)
            n_v = len(poly_xy)
            for i in range(n_v):
                j = (i + 1) % n_v
                c_bm.faces.new((bot_verts[i], bot_verts[j], top_verts[j], top_verts[i]))
            bmesh.ops.recalc_face_normals(c_bm, faces=c_bm.faces)
            c_me = bpy.data.meshes.new("TMP_4F_SHAFT_CUTTER_ME")
            c_bm.to_mesh(c_me)
            c_bm.free()
            c_obj = bpy.data.objects.new("TMP_4F_SHAFT_CUTTER", c_me)
            bpy.context.scene.collection.objects.link(c_obj)

            mod = obj.modifiers.new("CUT_4F_EM_SHAFT", type="BOOLEAN")
            mod.operation = "DIFFERENCE"
            mod.solver = "EXACT"
            mod.use_self = True
            mod.object = c_obj
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.modifier_apply(modifier=mod.name)

            bpy.data.objects.remove(c_obj, do_unlink=True)
            if c_me.users == 0:
                bpy.data.meshes.remove(c_me)
            cut_applied = True

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    bm.normal_update()

    reassigned = {"landing": 0, "olive": 0, "dg_wall": 0, "tile": 0, "low_m00": 0}
    for f in bm.faces:
        c = f.calc_center_median()
        n = f.normal
        mname = obj.data.materials[f.material_index].name.lower() if f.material_index < len(obj.data.materials) and obj.data.materials[f.material_index] else ""

        # West upper landing top (z=4.75), north cut face (y=-2.875), and underside (z=4.00)
        if (
            -19.55 <= c.x <= -17.98
            and -4.80 <= c.y <= -2.85
            and (
                (n.z > 0.8 and c.z >= 4.68)
                or (n.y > 0.8 and 3.95 <= c.z <= 4.78 and abs(c.y + 2.875) < 0.05)
                or (n.z < -0.8 and abs(c.z - 4.00) < 0.05)
            )
        ):
            if f.material_index != mat_em_land:
                f.material_index = mat_em_land
                reassigned["landing"] += 1
            set_world_box_uv(bm, uv_layer, f, scale=0.5)
            continue

        # West olive parapet north cut face & top
        if (
            mat_olive is not None
            and -18.02 <= c.x <= -17.73
            and -4.80 <= c.y <= -2.84
            and c.z >= 3.95
            and (
                (n.y > 0.8 and abs(c.y + 2.875) < 0.05)
                or (n.x > 0.8 and abs(c.x + 17.75) < 0.05)
                or (n.z > 0.8 and c.z >= 4.68)
            )
        ):
            if f.material_index != mat_olive:
                f.material_index = mat_olive
                reassigned["olive"] += 1
            set_world_box_uv(bm, uv_layer, f, scale=1.0)
            continue

        # Newly exposed vertical inner shaft walls (dark forest green)
        if mat_dg is not None and abs(n.z) < 0.25 and 3.95 <= c.z <= 4.78:
            on_w = abs(c.x + 19.50) < 0.05 and -2.90 <= c.y <= -0.48 and n.x > 0.8
            on_pil_e = abs(c.x + 18.50) < 0.05 and -0.52 <= c.y <= 0.52 and n.x > 0.8
            on_pil_s = abs(c.y + 0.50) < 0.05 and -19.52 <= c.x <= -18.48 and n.y < -0.8
            on_n = abs(c.y - 0.50) < 0.05 and -18.52 <= c.x <= -15.48 and n.y < -0.8
            on_e = abs(c.x + 15.50) < 0.05 and -3.35 <= c.y <= 0.52 and n.x < -0.8
            if on_w or on_pil_e or on_pil_s or on_n or on_e:
                if f.material_index != mat_dg:
                    f.material_index = mat_dg
                    reassigned["dg_wall"] += 1
                set_world_box_uv(bm, uv_layer, f, scale=1.0)
                continue

        # Lower vestibule floor overpainted dark green -> light-grey floor tiles
        if (
            mat_tile is not None
            and mat_dg is not None
            and f.material_index == mat_dg
            and n.z > 0.8
            and 0.90 <= c.z <= 1.10
            and -19.55 <= c.x <= -15.45
            and -3.00 <= c.y <= 0.55
        ):
            f.material_index = mat_tile
            set_world_box_uv(bm, uv_layer, f, scale=0.5)
            reassigned["tile"] += 1
            continue

        # Stray low pure-white M00 faces in stairwell
        if "ltcolored0" in mname and -17.1 <= c.x <= -15.4 and -3.0 <= c.y <= -2.4 and c.z <= 0.55:
            f.material_index = mat_em_land
            set_world_box_uv(bm, uv_layer, f, scale=0.5)
            reassigned["low_m00"] += 1

    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    if not paint_only:
        cleanup_zero_area_for_glb(obj)
        # Drop the 2 pre-existing 4F duplicate-casualty orphan flaps at (-4.25, 12.14, 1.0)
        # exposed when glTF export runs validate(), keeping GLB readback at open_edges=0.
        obj.data.validate(verbose=False)
        bm_f = bmesh.new()
        bm_f.from_mesh(obj.data)
        bm_f.normal_update()
        orphans = [
            f
            for f in bm_f.faces
            if len(f.edges) == 3
            and f.normal.z < -0.9
            and abs(f.calc_center_median().z - 1.0) < 0.05
            and -4.6 <= f.calc_center_median().x <= -4.1
            and 11.9 <= f.calc_center_median().y <= 12.4
            and sum(1 for e in f.edges if len(e.link_faces) == 1) == 1
            and sum(1 for e in f.edges if len(e.link_faces) >= 3) == 2
        ]
        if orphans:
            bmesh.ops.delete(bm_f, geom=orphans, context="FACES")
            bm_f.to_mesh(obj.data)
            obj.data.update()
        bm_f.free()
    return {"cut_applied": cut_applied, "reassigned": reassigned}


def verify_floor_gates(obj, fl, meta, is_rebuilt, allow_zero_area=0):
    me = obj.data
    health = measure_mesh_health(obj)
    bvh = BVHTree.FromObject(obj, bpy.context.evaluated_depsgraph_get())
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    uv_layer = bm.loops.layers.uv.active

    bad_walls = bad_tops = bad_ztop_steps = bleed_2b = 0
    collapsed_uvs = em_backwards = main_backwards = main_bleeds = 0
    em_shaft_ceiling_lid = em_bottom_floor_dark_green = em_pure_white_beam = 0
    em_step_heights = set()

    for f in bm.faces:
        kind = _classify_em_face(f, me, meta)
        if kind == "wall":
            bad_walls += 1
        elif kind == "wall_top":
            bad_tops += 1
        elif kind == "step_at_ztop":
            bad_ztop_steps += 1

        mat = me.materials[f.material_index] if f.material_index < len(me.materials) else None
        mname = mat.name.lower() if mat else ""
        c = f.calc_center_median()
        n = f.normal
        vs = [v.co for v in f.verts]
        xs, ys = [v.x for v in vs], [v.y for v in vs]
        y0, y1 = min(ys), max(ys)

        # Permanent bottom-floor & pure-white-beam gates
        if (
            n.z > 0.8
            and 0.15 <= c.z <= 1.15
            and meta["ox0"] - 1.45 <= c.x <= meta["ox1"] + 1.45
            and meta["oy1"] - 0.40 <= c.y <= meta["oy1"] + 2.40
            and _is_dark_green_wall_mat(mat)
        ):
            em_bottom_floor_dark_green += 1
        if (
            "ltcolored0" in mname
            and meta["ox0"] - 1.45 <= c.x <= meta["ox1"] + 1.45
            and meta["oy0"] - 1.45 <= c.y <= meta["oy1"] + 1.50
        ):
            em_pure_white_beam += 1

        if fl == "2B" and "c2b_m04" in mname and n.z > 0.7 and 0.70 <= c.z <= 1.05 and -10.0 < c.x <= -8.95 and -12.1 <= c.y <= -1.9:
            bleed_2b += 1

        # Collapsed UV barcode check near stairwell (true 2D UV area vs expected isotropic world density)
        wa = f.calc_area()
        if (
            uv_layer and wa >= 0.01 and "stair_step" not in mname
            and meta["ox0"] - 3.0 <= c.x <= meta["ox1"] + 3.0
            and meta["oy0"] - 3.0 <= c.y <= meta["oy1"] + 3.0
        ):
            sc = _uv_scale_for_mat_name(mname)
            if _uv_area_2d(f.loops, uv_layer) < 0.05 * wa * (sc * sc):
                collapsed_uvs += 1

        # z+0.45 drop-down nose check on EM & MAIN treads + MainStair bleed check
        if "emergencystair_step" in mname and n.z > 0.8:
            em_step_heights.add(round(c.z, 2))
            if uv_layer and y1 - y0 > 0.05:
                h_neg = bvh.ray_cast(Vector((c.x, y0 - 0.12, c.z + 0.45)), Vector((0, 0, -1)), 1.5)[0]
                h_pos = bvh.ray_cast(Vector((c.x, y1 + 0.12, c.z + 0.45)), Vector((0, 0, -1)), 1.5)[0]
                dn = (h_neg.z if h_neg else -99.0) < c.z - 0.08
                dp = (h_pos.z if h_pos else -99.0) < c.z - 0.08
                if dn != dp:
                    v_front = [l[uv_layer].uv.y for l in f.loops if abs(l.vert.co.y - (y0 if dn else y1)) < 0.03]
                    if v_front and (sum(v_front) / len(v_front)) < 0.85:
                        em_backwards += 1
        elif "mainstair_step" in mname:
            if n.z <= 0.8 or min(xs) < 3.90 or max(xs) > 10.60:
                main_bleeds += 1
            else:
                h_neg = bvh.ray_cast(Vector((c.x, y0 - 0.12, c.z + 0.45)), Vector((0, 0, -1)), 1.5)[0]
                h_pos = bvh.ray_cast(Vector((c.x, y1 + 0.12, c.z + 0.45)), Vector((0, 0, -1)), 1.5)[0]
                dn = (h_neg.z if h_neg else -99.0) < c.z - 0.08
                dp = (h_pos.z if h_pos else -99.0) < c.z - 0.08
                if not dn and not dp:
                    main_bleeds += 1
                elif dn != dp and uv_layer and y1 - y0 > 0.05:
                    v_front = [l[uv_layer].uv.y for l in f.loops if abs(l.vert.co.y - (y0 if dn else y1)) < 0.03]
                    if v_front and (sum(v_front) / len(v_front)) < 0.85:
                        main_backwards += 1

    # Raycast-based open-shaft ceiling-lid gate (immune to concave L/U wall-top centroids)
    for rx in (meta["ox0"] - 1.10, meta["ox0"] - 0.55, meta["ox1"] + 0.55, meta["ox1"] + 1.10):
        for ry in (meta["oy1"] + 0.05, meta["oy1"] + 0.65, meta["oy1"] + 1.25):
            hit_loc, hit_n, hit_idx, _ = bvh.ray_cast(Vector((rx, ry, meta["z_top"] + 0.50)), Vector((0, 0, -1)), 0.70)
            if hit_loc is not None and hit_n.z > 0.8 and hit_loc.z >= meta["z_top"] - 0.10:
                em_shaft_ceiling_lid += 1

    bm.free()

    gate = {
        "open_edges": health["open_edges"],
        "zero_area": health["zero_area"],
        "wall_overpainted": bad_walls,
        "wall_top_overpainted": bad_tops,
        "step_at_ztop": bad_ztop_steps,
        "collapsed_stairwell_uvs": collapsed_uvs,
        "em_step_heights": len(em_step_heights),
        "em_backwards": em_backwards,
        "main_backwards": main_backwards,
        "main_step_bleeds": main_bleeds,
        "em_shaft_ceiling_lid": em_shaft_ceiling_lid,
        "em_bottom_floor_dark_green": em_bottom_floor_dark_green,
        "em_pure_white_beam": em_pure_white_beam,
    }
    if fl == "2B":
        gate["bleed_2b"] = bleed_2b

    if is_rebuilt:
        dy = meta["oy0"] - (-13.000)
        p_gap = Vector((-13.375, meta["oy1"] - 1.60, 2.50))
        hit_px = bvh.ray_cast(p_gap, Vector((1, 0, 0)), 0.50)[0] is not None
        hit_nx = bvh.ray_cast(p_gap, Vector((-1, 0, 0)), 0.50)[0] is not None
        p_ml = Vector((-14.25, -12.50 + dy, 4.10))
        ml_loc = bvh.ray_cast(p_ml, Vector((0, 0, -1)), 0.80)[0]
        gate["gap_hit_plus_x"] = hit_px
        gate["gap_hit_minus_x"] = hit_nx
        gate["ml_cont_z"] = round(ml_loc.z, 2) if ml_loc else None
        if hit_px or hit_nx:
            raise RuntimeError(f"GATE FAIL {fl}: West parapet gap blocked (+X={hit_px}, -X={hit_nx})!")
        if not ml_loc or abs(ml_loc.z - 3.75) > 0.08:
            raise RuntimeError(f"GATE FAIL {fl}: mid-landing discontinuity at {p_ml} -> {ml_loc}")
        if len(em_step_heights) != 17:
            raise RuntimeError(f"GATE FAIL {fl}: expected 17 distinct EM step heights, got {sorted(em_step_heights)}")

    if health["open_edges"] > 0 or health["zero_area"] > allow_zero_area:
        raise RuntimeError(f"GATE FAIL {fl}: mesh health {health}")
    if bad_walls > 0 or bad_tops > 0 or bad_ztop_steps > 0:
        raise RuntimeError(f"GATE FAIL {fl}: overpaint wall={bad_walls} top={bad_tops} ztop_step={bad_ztop_steps}")
    if collapsed_uvs > 0:
        raise RuntimeError(f"GATE FAIL {fl}: collapsed_stairwell_uvs={collapsed_uvs}")
    if em_backwards > 0 or main_backwards > 0:
        raise RuntimeError(f"GATE FAIL {fl}: backwards nosing em={em_backwards} main={main_backwards}")
    if main_bleeds > 0:
        raise RuntimeError(f"GATE FAIL {fl}: main_step_bleeds={main_bleeds}")
    if em_shaft_ceiling_lid > 0 or em_bottom_floor_dark_green > 0 or em_pure_white_beam > 0:
        raise RuntimeError(
            f"GATE FAIL {fl}: shaft_lid={em_shaft_ceiling_lid} bot_dg={em_bottom_floor_dark_green} white_beam={em_pure_white_beam}"
        )
    if fl == "2B" and bleed_2b > 0:
        raise RuntimeError(f"GATE FAIL 2B: bleed_2b={bleed_2b}")
    return gate


def process_blend(blend_path, out_blend, fl, is_a, do_rebuild_em, gold_root, audit_only=False):
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    main_objs = [o for o in bpy.data.objects if o.type == "MESH" and "Flooring_UnderWalls" not in o.name]
    if not main_objs:
        raise RuntimeError(f"No building mesh in {blend_path}")
    obj = main_objs[0]
    me = obj.data
    meta = EM_STAIRS[fl]
    report = {"floor": fl, "variant": "A" if is_a else "B", "rebuilt_em": False}

    if audit_only:
        report["gate"] = verify_floor_gates(obj, fl, meta, is_rebuilt=False, allow_zero_area=0)
        return report

    mat_em_step = ensure_image_material(me, "UC_Interior_EmergencyStair_Step", "UC_Interior_EmergencyStair_Step.png", 0.72)
    mat_em_land = ensure_image_material(me, "UC_Interior_EmergencyStair_Landing", "UC_Interior_EmergencyStair_Landing.png", 0.80)
    mat_main_step = find_material_slot(me, "mainstair_step")
    mat_main_land = find_material_slot(me, "mainstair_landing")
    mat_rough = ensure_image_material(me, "UC_Basement_Rough_Concrete", "UC_Basement_Rough_Concrete.png", 0.90) if fl in ("4B", "3B", "2B", "1B") else None

    if fl == "2B":
        out_c, in_c = fix_2b_doorway_bleed(obj, mat_rough, mat_em_land)
        report["bleed_fixed_out"] = out_c
        report["bleed_fixed_in"] = in_c

    rw, rt, ds = restore_overpainted_stairwell_walls(obj, fl, meta, gold_root, mat_em_land)
    report["restored_walls"] = rw
    report["restored_wall_tops"] = rt
    report["demoted_ztop_steps"] = ds

    if do_rebuild_em and fl in ("2B", "1B"):
        ol_idx = find_material_slot(me, "concrete_gree")
        if ol_idx is None:
            raise RuntimeError(f"Could not locate olive concrete_green material on {fl}")
        stripped = strip_previous_rebuilt_stairwell(obj, meta)
        after_strip = measure_mesh_health(obj)
        report["stripped_old_solid_faces"] = stripped
        if after_strip["open_edges"] > 0:
            raise RuntimeError(f"{fl} strip produced open_edges={after_strip['open_edges']}")
        new_parts, tread_cnt = build_clean_basement_stairwell(obj, meta, mat_em_step, mat_em_land, ol_idx)
        report["new_em_treads"] = tread_cnt
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        for p in new_parts:
            p.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.join()
        report["rebuilt_em"] = True
        report["stray_shaft_fixed"] = clean_stray_shaft_faces_2b_1b(obj, fl, mat_em_land)

    if fl == "4F":
        mat_dg = _find_dark_green_slot(me)
        mat_tile = find_material_slot(me, "littletiles_ltcolored6")
        mat_olive = find_material_slot(me, "concrete_gree")
        report["open_shaft_4f"] = fix_4f_em_stairwell_open_shaft(obj, mat_em_land, mat_dg, mat_tile, mat_olive, paint_only=False)

    em_reas, m_bleed, em_uv, m_uv = fix_stair_nosing_and_main_bleeds(
        obj, fl, meta, gold_root, mat_em_step, mat_em_land, mat_main_step, mat_main_land
    )
    report["em_mat_reassigned"] = em_reas
    report["main_bleeds_fixed"] = m_bleed
    report["em_uv_fixed"] = em_uv
    report["main_uv_fixed"] = m_uv

    if fl in ("2B", "1B", "4F"):
        cleanup_zero_area_for_glb(obj)

    rw2, rt2, ds2 = restore_overpainted_stairwell_walls(obj, fl, meta, gold_root, mat_em_land)
    report["restored_walls"] += rw2
    report["restored_wall_tops"] += rt2
    report["demoted_ztop_steps"] += ds2

    if fl == "4F":
        mat_dg = _find_dark_green_slot(me)
        mat_tile = find_material_slot(me, "littletiles_ltcolored6")
        mat_olive = find_material_slot(me, "concrete_gree")
        report["open_shaft_4f_repainted"] = fix_4f_em_stairwell_open_shaft(obj, mat_em_land, mat_dg, mat_tile, mat_olive, paint_only=True)["reassigned"]

    # Kill ALL collapsed barcode UV stripes on walls/parapets/landings near stairwell (after triangulation!)
    report["collapsed_uvs_fixed"] = fix_collapsed_stairwell_uvs(obj, meta)

    enforce_unity_flags(obj)
    report["gate"] = verify_floor_gates(obj, fl, meta, is_rebuilt=report["rebuilt_em"], allow_zero_area=0)

    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))

    bpy.ops.object.select_all(action="DESELECT")
    for o in bpy.data.objects:
        if o.type == "MESH":
            o.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.fbx(
        filepath=str(out_blend.with_suffix(".fbx")),
        use_selection=True,
        apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z",
        axis_up="Y",
        bake_space_transform=False,
        mesh_smooth_type="OFF",
    )
    bpy.ops.export_scene.gltf(
        filepath=str(out_blend.with_suffix(".glb")),
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_materials="EXPORT",
    )
    return report


def main():
    args = parse_args()
    gold_root = pathlib.Path(args.gold_root)
    stage_dir = pathlib.Path(args.stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)
    floors = [f.strip() for f in args.floors.split(",") if f.strip()]
    results = []
    for fl in floors:
        src_b = gold_root / "B_3D_MODEL_ONLY" / f"Floor_{fl}" / f"CHTM_{fl}_B_3D_MODEL.blend"
        src_a = gold_root / "A_WITH_FULL_FLOOR_UNDER_WALLS" / f"Floor_{fl}" / f"CHTM_{fl}_A_FULL_FLOOR.blend"
        dst_b = src_b if args.write_gold else stage_dir / f"Floor_{fl}" / f"CHTM_{fl}_B_3D_MODEL.blend"
        dst_a = src_a if args.write_gold else stage_dir / f"Floor_{fl}" / f"CHTM_{fl}_A_FULL_FLOOR.blend"
        do_reb = fl in ("2B", "1B")
        rb = process_blend(src_b, dst_b, fl, False, do_reb, gold_root, audit_only=args.audit_only)
        ra = process_blend(src_a, dst_a, fl, True, do_reb, gold_root, audit_only=args.audit_only)
        results.append(rb)
        results.append(ra)
        print(f"DONE {fl} B: {json.dumps(rb)}")
        print(f"DONE {fl} A: {json.dumps(ra)}")
    rep_name = "audit_report_v3.json" if args.audit_only else "repair_report_v3.json"
    (stage_dir / rep_name).write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
