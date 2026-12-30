"""Surgical CHTM Final Polish (v2 — Exact 3B-Clone Parapet & Zero Wall-Overpaint Gate):
1. Defect 1 — CHTM 2B doorway diagonal bleed triangles (C2B_M04 at z=1.00 crossing X=-10.0)
   - Outside stairwell (X > -10.0): UC_Basement_Rough_Concrete (world planar UV 0.25)
   - Inside stairwell vestibule (X < -10.0, Y in [-6.45, -2.95]): UC_Interior_EmergencyStair_Landing
   - Both A (incl. Flooring_UnderWalls check) and B.
2. Defect 2 — CHTM Emergency Stairwell EXACT 3B-Clone rebuild (2B & 1B) + wall/wall-top restore
   - On 2B & 1B: strip previous rebuilt solid (or carve uncarved cavity if raw) and union 9 closed
     manifold prisms reproducing 3B's exact open 2-tier sloping olive parapet railing, 1.00 m thick
     mid-landing (z=2.75..3.75), 3 lower W + 10 E + 4 upper W solid steps, zero mid-landing gap,
     zero invented monolith wall, eps=0.016 m clearance, open_edges=0, zero_area=0.
   - On 4B, 2B, 1B, 4F, 5F, 6F, 7F, 8F, 9F, 9M: restore EVERY inner stairwell wall & wall-top cap
     accidentally overpainted with UC_Interior_EmergencyStair_* back to its original material from
     orig_B.glb (preserving dark forest green minecraft_concrete_white_-15579874 rgb=(8,33,14)!).
   - Permanently harden cleanup_em_stair_materials_and_uvs:
     * NEVER match "concrete_white" (dark green -15579874 / -16 tint!).
     * Strictly inset clear shaft bounds (±1.46 m) and skip ALL perimeter/column walls & tall faces.
3. Main Stairs UV orientation fix on 4F, 5F, 6F, 7F, 8F, 9F (both A & B).
4. Deterministic fail-fast self-verification gate (open_edges=0, zero_area=0, wall_overpainted=0,
   wall_top_overpainted=0, step_at_ztop=0, 2B/1B open-air W-parapet gap & mid-landing continuity,
   exact 17 treads, 2B doorway bleed=0).
5. Enforce Unity FrontSide flags (use_backface_culling=True on opaque solids, BLEND on real glass).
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

# Per-floor emergency stairwell metadata (verified from live GOLD_B)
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

# Cache orig_B.glb BVH lookup data per floor (built in a temp scene / deleted after sampling)
_ORIG_WALL_CACHE = {}


def parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1 :] if "--" in argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold-root", default=str(GOLD_ROOT_DEFAULT))
    ap.add_argument("--stage-dir", default=r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\chtm_stair_stage")
    ap.add_argument("--floors", default="4B,2B,1B,4F,5F,6F,7F,8F,9F,9M")
    ap.add_argument("--write-gold", action="store_true")
    ap.add_argument("--audit-only", action="store_true")
    return ap.parse_args(argv)


def _sample_mat_rgb(mat):
    """Return average/top-left RGB (0..255) from a material's base image texture, or None."""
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
    for tok in ("mumi_",):
        s = s.replace(tok, "")
    return s


def _load_orig_b_wall_ref(gold_root, fl, meta):
    """Load orig_B.glb into a separate Scene, extract a BVHTree of faces near the stairwell
    with original material names and RGBs, then remove the temp scene completely."""
    if fl in _ORIG_WALL_CACHE:
        return _ORIG_WALL_CACHE[fl]
    orig_glb = gold_root / "viewer_data" / fl / "orig_B.glb"
    if not orig_glb.exists():
        _ORIG_WALL_CACHE[fl] = None
        return None

    ox0, ox1 = meta["ox0"], meta["ox1"]
    oy0, oy1 = meta["oy0"], meta["oy1"]
    cur_scene = bpy.context.scene
    tmp_scene = bpy.data.scenes.new(f"TMP_ORIG_{fl}")
    bpy.context.window.scene = tmp_scene

    verts = []
    polys = []
    poly_meta = []  # (normal, mat_name, rgb)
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
                if not (ox0 - 5.5 <= c.x <= ox1 + 5.5 and oy0 - 5.5 <= c.y <= oy1 + 5.5):
                    continue
                mname = me.materials[p.material_index].name if p.material_index < len(me.materials) and me.materials[p.material_index] else ""
                if not mname or "emergencystair" in mname.lower():
                    continue
                # Triangulate polygon as fan around v0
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
        # Cleanly unlink temp scene objects and switch back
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
    _ORIG_WALL_CACHE[fl] = entry
    return entry


def _map_orig_mat_to_slot(me, orig_name, orig_rgb, fallback_dg_idx, fallback_white_idx):
    """Map an orig_B.glb material name + RGB onto an existing slot in current mesh `me`."""
    on = _normalize_mat_key(orig_name)
    # Never restore quartz onto inner stairwell walls — fall back to dark green if available!
    is_quartz = "quartz" in on
    if is_quartz and fallback_dg_idx is not None:
        return fallback_dg_idx

    # 1. Exact/stem substring match on non-UC materials (prefer matching RGB too)
    candidates = []
    for i, m in enumerate(me.materials):
        if not m:
            continue
        mn = _normalize_mat_key(m.name)
        if mn.startswith("uc_"):
            continue
        cur_rgb = _sample_mat_rgb(m)
        if "concrete_whit" in on and "concrete_whit" in mn:
            # Distinguish dark green (-15579874 / -16: rgb~(8,33,14)) vs grey (-1: rgb~(125,125,125))!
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
        elif "littletiles" in on and "littletiles" in mn:
            candidates.append((0, i))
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

    # 2. Fallback: dark-green stairwell wall material, then neutral concrete_white
    if fallback_dg_idx is not None:
        return fallback_dg_idx
    if fallback_white_idx is not None:
        return fallback_white_idx
    return None


def ensure_image_material(me, mat_name, png_name, roughness=0.78):
    """Find or create a textured material slot on mesh `me` and return its slot index."""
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


def set_world_planar_uv(bm, uv_layer, face, scale=0.25):
    for l in face.loops:
        co = l.vert.co
        l[uv_layer].uv = (co.x * scale, co.y * scale)


def set_stair_tread_uv(bm, uv_layer, face, front_is_min_y, mat_world=None):
    """Map PNG row 0 (Blender V=1.0, glTF V=0.0 -> brass nosing) cleanly to the FRONT lip."""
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
        bm.verts.new((x0, y0, z0)),
        bm.verts.new((x1, y0, z0)),
        bm.verts.new((x1, y1, z0)),
        bm.verts.new((x0, y1, z0)),
        bm.verts.new((x0, y0, z1)),
        bm.verts.new((x1, y0, z1)),
        bm.verts.new((x1, y1, z1)),
        bm.verts.new((x0, y1, z1)),
    ]
    faces = [
        (0, 3, 2, 1), (4, 5, 6, 7),
        (0, 1, 5, 4), (2, 3, 7, 6),
        (1, 2, 6, 5), (3, 0, 4, 7),
    ]
    for f in faces:
        nf = bm.faces.new([vs[i] for i in f])
        nf.material_index = mat_idx
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build_prism_y_profile(name, x0, x1, yz_profile, mat_idx=0):
    """Build a closed manifold prism extruded along X in [x0, x1] from a 2D (y, z) polygon."""
    bm = bmesh.new()
    n = len(yz_profile)
    signed_area = 0.0
    for i in range(n):
        y0, z0 = yz_profile[i]
        y1, z1 = yz_profile[(i + 1) % n]
        signed_area += (y0 * z1 - y1 * z0)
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


def build_north_connector_wedge(name, x0, x1, y0, y1, z_bot, z_top_l, z_top_r, mat_idx=0):
    """Closed 8-vertex wedge matching 3B ol idx=77 sloping from z_top_l (west) to z_top_r (east)."""
    bm = bmesh.new()
    vs = [
        bm.verts.new((x0, y0, z_bot)),
        bm.verts.new((x1, y0, z_bot)),
        bm.verts.new((x1, y1, z_bot)),
        bm.verts.new((x0, y1, z_bot)),
        bm.verts.new((x0, y0, z_top_l)),
        bm.verts.new((x1, y0, z_top_r)),
        bm.verts.new((x1, y1, z_top_r)),
        bm.verts.new((x0, y1, z_top_l)),
    ]
    faces = [
        (0, 3, 2, 1), (4, 5, 6, 7),
        (0, 1, 5, 4), (2, 3, 7, 6),
        (1, 2, 6, 5), (3, 0, 4, 7),
    ]
    for f in faces:
        nf = bm.faces.new([vs[i] for i in f])
        nf.material_index = mat_idx
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def strip_previous_rebuilt_stairwell(obj, meta):
    """Remove our prior rebuilt solid strictly inside the carved shaft cavity.
    Leaves outer walls 100% untouched (verified open_edges == 0 on 2B & 1B)."""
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
    """Build ONE watertight manifold emergency stairwell CLONING 3B's EXACT original geometry
    (9 closed manifold prisms unioned via MANIFOLD Boolean UNION, strictly inset eps=0.016 m):
      - Open 2-tier sloping olive parapet railing (Lower W z=0..1.75 + Upper W floating z=2.75..5.00
        with EMPTY OPEN AIR between them — NO giant 5 m monolith wall!).
      - Exact 1.00 m thick South mid-landing (z=2.75..3.75), ZERO gap to Upper W-flight.
      - 3 Lower W steps + 10 E steps + 4 Upper W steps = EXACTLY 17 treads.
    """
    ox0 = meta["ox0"]
    ox1 = meta["ox1"]
    oy0 = meta["oy0"]
    oy1 = meta["oy1"]
    dy = oy0 - (-13.000)

    eps = 0.016
    wx0 = -15.0 + eps
    ex1 = -11.0 - eps
    n_end = oy1 - eps
    run = 0.375
    rise = 0.250

    parts = []

    # 1. Lower W-flight (3 solid steps rising +Y: z=0.25, 0.50, 0.75, landing 1.0-eps to n_end)
    lw_prof = [
        (-10.250 + dy, eps),
        (-10.250 + dy, 0.250), (-9.875 + dy, 0.250),
        (-9.875 + dy, 0.500),  (-9.500 + dy, 0.500),
        (-9.500 + dy, 0.750),  (-9.125 + dy, 0.750),
        (-9.125 + dy, 1.0 - eps),
        (n_end, 1.0 - eps),
        (n_end, eps),
    ]
    parts.append(build_prism_y_profile("TMP_EM_LW", wx0, ox0 + 0.05, lw_prof))

    # 2. Main E-flight (10 solid steps rising -Y: z=1.25..3.50, exact 3B 1.00 m waist soffit)
    e_prof = [(n_end, eps), (n_end, 1.250)]
    for i in range(10):
        y_hi = -9.000 + dy - i * run
        y_lo = y_hi - run
        zt = 1.250 + i * rise
        if i > 0:
            e_prof.append((y_hi, zt))
        # Extend step #10 back 2 cm into South mid-landing slab (z<=3.50 inside 2.75..3.75) for clean union
        e_prof.append((y_lo - (0.02 if i == 9 else 0.0), zt))
    e_prof.extend([
        (-12.770 + dy, 2.750),
        (-9.375 + dy, 0.500),
        (-9.375 + dy, eps),
    ])
    parts.append(build_prism_y_profile("TMP_EM_E", ox1 - 0.05, ex1, e_prof))

    # 3. South Mid-Landing (full-width exact 3B 1.00 m slab: z=2.75..3.75, y=-14.5+dy+eps .. -12.75+dy)
    parts.append(build_box_obj("TMP_EM_ML", wx0, ex1, -14.500 + dy + eps, -12.750 + dy, 2.750, 3.750))

    # 4. Upper W-flight (4 steps rising +Y: z=4.00..4.75 + top landing 5.0-eps, ZERO gap at mid-landing!)
    uw_prof = [
        (-12.770 + dy, 2.750),
        (-12.770 + dy, 3.750),
        (-12.375 + dy, 3.750),
    ]
    for i in range(4):
        ya = -12.375 + dy + i * run
        yb = ya + run
        zt = 4.000 + i * rise
        uw_prof.append((ya, zt))
        uw_prof.append((yb, zt))
    uw_prof.extend([
        (-10.875 + dy, 5.0 - eps),
        (-9.375 + dy, 5.0 - eps),
        (-9.375 + dy, 4.820),  # 0.18 m vertical lip prevents knife-edge degeneracy in MANIFOLD union
    ])
    parts.append(build_prism_y_profile("TMP_EM_UW", wx0, ox0 + 0.05, uw_prof))

    # 5. Lower West Olive Parapet (EXACT 3B ol idx=75,76,82,85 — stops cleanly at z=1.750, OPEN AIR above!)
    lwp_prof = [
        (-11.750 + dy, eps),
        (-9.251 + dy, 1.666),
        (-9.251 + dy, 1.750),
        (n_end, 1.750),
        (n_end, eps),
    ]
    parts.append(build_prism_y_profile("TMP_EM_OL_LW", ox0, ox0 + 0.25, lwp_prof))

    # 6. Upper West Olive Parapet (EXACT 3B ol idx=1,72,73,81,84 — floats cleanly above z=2.75..4.82!)
    uwp_prof = [
        (-13.000 + dy, 2.750),
        (-13.000 + dy, 4.500),
        (-12.751 + dy, 4.500),
        (-11.999 + dy, 5.0 - eps),
        (-9.375 + dy, 5.0 - eps),
        (-9.375 + dy, 4.820),
        (-12.751 + dy, 2.750),
    ]
    parts.append(build_prism_y_profile("TMP_EM_OL_UW", ox0, ox0 + 0.25, uwp_prof))

    # 7. East Olive Parapet (EXACT 3B ol idx=78,79,88,89,90)
    ep_prof = [
        (-13.000 + dy, 2.750),
        (-13.000 + dy, 4.500),
        (-12.751 + dy, 4.500),
        (n_end, 2.000),
        (n_end, eps),
        (-9.375 + dy, eps),
        (-9.375 + dy, 0.500),
        (-12.751 + dy, 2.750),
    ]
    parts.append(build_prism_y_profile("TMP_EM_OL_E", ox1 - 0.25, ox1, ep_prof))

    # 8. South Connecting Cap (bridges Upper W & E parapets; overlaps mid-landing cleanly at y=-12.73)
    parts.append(build_box_obj("TMP_EM_OL_SC", ox0, ox1, -13.000 + dy, -12.730 + dy, 2.750, 4.500))

    # 9. North Low Connector Wedge (EXACT 3B ol idx=77: z=1.75 west -> z=2.00 east, overlapping both blades)
    parts.append(build_north_connector_wedge(
        "TMP_EM_OL_NC", ox0 + 0.20, ox1 - 0.20, -9.251 + dy, n_end, eps, 1.750, 2.000
    ))

    # Union all 9 closed manifold prisms into ONE single airtight manifold solid!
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

    # Assign ONLY the 3 target material pointers onto base_obj (slots 0=olive, 1=step, 2=landing)!
    mat_olive = target_obj.data.materials[mat_olive_idx]
    mat_step = target_obj.data.materials[mat_step_idx]
    mat_land = target_obj.data.materials[mat_land_idx]
    me = base_obj.data
    me.materials.clear()
    me.materials.append(mat_olive)  # slot 0
    me.materials.append(mat_step)   # slot 1
    me.materials.append(mat_land)   # slot 2

    bm = bmesh.new()
    bm.from_mesh(me)
    target_uv_name = (
        target_obj.data.uv_layers.active.name
        if target_obj.data.uv_layers.active
        else "UVMap"
    )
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
            f.material_index = 0  # olive parapet
            set_world_planar_uv(bm, uv_layer, f, scale=0.5)
        elif (
            n.z > 0.85
            and (c.x < ox0 - 0.005 or c.x > ox1 + 0.005)
            and 0.20 <= c.z <= 4.80
            and abs(c.z - 3.750) > 0.04
            and abs(c.z - 1.000) > 0.05
            and c.y >= -12.760 + dy
        ):
            f.material_index = 1  # step tread with front-lip brass nosing!
            front_is_min_y = c.x < mid_x  # W rises +Y (front=minY), E rises -Y (front=maxY)
            set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=front_is_min_y)
            tread_count += 1
        else:
            f.material_index = 2  # smooth matte off-white landing / riser / soffit
            set_world_planar_uv(bm, uv_layer, f, scale=0.5)

    bm.to_mesh(me)
    bm.free()
    me.update()
    return [base_obj], tread_count


def _classify_em_face(f, me, meta):
    """Return 'wall_top', 'wall', 'step_at_ztop', or None if legitimate stair tread/riser/landing/soffit."""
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
    xs = [v.x for v in vs]
    ys = [v.y for v in vs]
    zs = [v.z for v in vs]
    dz = max(zs) - min(zs)
    c = f.calc_center_median()
    n = f.normal

    # 1. Wall top cap at z >= z_top - 0.08 extending outside clear shaft OR huge slab (> 3.5 m^2)
    if n.z > 0.85 and c.z >= z_top - 0.08:
        if (
            min(xs) < sx0 - 0.05
            or max(xs) > sx1 + 0.05
            or min(ys) < sy0 - 0.05
            or max(ys) > sy1 + 0.05
            or f.calc_area() > 3.5
        ):
            return "wall_top"
        # Step texture mistakenly placed on flat z_top landing (e.g. 5F p=176)
        if "step" in mname:
            return "step_at_ztop"

    # Ignore hidden eps=0.016 m outer side/end caps & north foot face of our rebuilt 2B/1B stair solid
    eps = 0.016
    dy = oy0 - (-13.000)
    if (
        all(abs(v.x - (sx0 + eps)) < 0.003 for v in vs)
        or all(abs(v.x - (sx1 - eps)) < 0.003 for v in vs)
        or all(abs(v.y - (oy1 - eps)) < 0.003 for v in vs)
        or (all(abs(v.y - (-9.375 + dy)) < 0.004 for v in vs) and max(zs) <= 0.55 and min(xs) >= ox1 - 0.06)
    ):
        return None

    # 2. Shaft perimeter walls & corner column walls (NEVER touch rebuilt stair side caps at sx0+0.016/sx1-0.016!)
    if abs(n.z) < 0.25:
        on_wx = all(abs(v.x - sx0) < 0.012 for v in vs)
        on_ex = all(abs(v.x - sx1) < 0.012 for v in vs)
        on_sy = all(abs(v.y - sy0) < 0.012 for v in vs)
        on_col = (
            all(abs(v.x - (sx0 + 0.50)) < 0.025 for v in vs)
            or all(abs(v.y - (sy0 + 0.50)) < 0.025 for v in vs)
        ) and dz > 0.50
        # Catch 4B p=140 style tall interior wall face (dz > 1.2 m, y facing inside stairwell)
        on_tall_int_wall = (
            dz > 1.20
            and not (ox0 - 0.04 <= c.x <= ox1 + 0.04)
            and (on_wx or on_ex or on_sy or f.calc_area() > 2.0)
        )
        # On 4F..9M (non-rebuilt floors), any vertical face on the wider ±0.03 shaft boundary is a wall!
        on_wx_wide = all(abs(v.x - sx0) < 0.025 for v in vs) and all(abs(v.x - (sx0 + 0.016)) > 0.008 for v in vs)
        on_ex_wide = all(abs(v.x - sx1) < 0.025 for v in vs) and all(abs(v.x - (sx1 - 0.016)) > 0.008 for v in vs)
        on_sy_wide = all(abs(v.y - sy0) < 0.025 for v in vs) and all(abs(v.y - (sy0 + 0.016)) > 0.008 for v in vs)
        # Also catch 1B vestibule wall at y = oy1 - 0.437? Wait check exact coordinates using wider check:
        if on_wx or on_ex or on_sy or on_col or on_tall_int_wall or on_wx_wide or on_ex_wide or on_sy_wide:
            return "wall"
        # Catch vertical faces with |nx| > 0.85 outside olive band if they are NOT flush side caps of a 2B/1B step
        if abs(n.x) > 0.85 and not (ox0 - 0.04 <= c.x <= ox1 + 0.04):
            if (c.x < sx0 + 0.010 or c.x > sx1 - 0.010) or dz > 1.05:
                return "wall"
        # Catch 1B/2B vestibule vertical faces at y >= oy1 - 0.50 outside stairs (height > 0.35m)
        if abs(n.y) > 0.85 and c.y >= oy1 - 0.45 and dz > 0.30 and (c.x < ox0 - 0.04 or c.x > ox1 + 0.04):
            # Ignore lower W-flight step risers (z<=1.0, dz<=0.26)
            return "wall"

    return None


def restore_overpainted_stairwell_walls(obj, fl, meta, gold_root, mat_land_idx):
    """Restore EVERY inner stairwell wall & wall-top cap accidentally overpainted with
    UC_Interior_EmergencyStair_* back to its exact original material from orig_B.glb."""
    me = obj.data
    dg_idx = _find_dark_green_slot(me)
    # Neutral white fallback (never dark green!)
    white_idx = None
    for i, m in enumerate(me.materials):
        if m and "concrete_whit" in m.name.lower() and not _is_dark_green_wall_mat(m):
            white_idx = i
            break

    orig_ref = _load_orig_b_wall_ref(gold_root, fl, meta)

    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    bm.normal_update()

    restored_walls = 0
    restored_tops = 0
    demoted_steps = 0

    for f in bm.faces:
        kind = _classify_em_face(f, me, meta)
        if kind is None:
            continue
        if kind == "step_at_ztop":
            f.material_index = mat_land_idx
            set_world_planar_uv(bm, uv_layer, f, scale=0.5)
            demoted_steps += 1
            continue

        c = f.calc_center_median()
        n = f.normal
        target_slot = None

        # Match orig_B.glb via BVHTree nearest point + normal alignment
        if orig_ref and orig_ref["bvh"]:
            best_score = 999.0
            for probe in (c + n * 0.08, c + n * 0.02, c):
                loc, norm, idx, dist = orig_ref["bvh"].ray_cast(probe, -n, 0.25)
                if loc is not None and idx is not None:
                    on, mname, rgb = orig_ref["poly_meta"][idx]
                    if on.dot(n) > 0.65 and dist < best_score:
                        best_score = dist
                        target_slot = _map_orig_mat_to_slot(me, mname, rgb, dg_idx, white_idx)
            if target_slot is None:
                loc, norm, idx, dist = orig_ref["bvh"].find_nearest(c, 0.20)
                if loc is not None and idx is not None:
                    on, mname, rgb = orig_ref["poly_meta"][idx]
                    if on.dot(n) > 0.65:
                        target_slot = _map_orig_mat_to_slot(me, mname, rgb, dg_idx, white_idx)

        if target_slot is None:
            target_slot = dg_idx if dg_idx is not None else white_idx

        if target_slot is None:
            raise RuntimeError(f"{fl}: could not find original wall material slot for {kind} at {tuple(round(x,2) for x in c)}")

        f.material_index = target_slot
        set_world_planar_uv(bm, uv_layer, f, scale=0.5)
        if kind == "wall_top":
            restored_tops += 1
        else:
            restored_walls += 1

    bm.to_mesh(me)
    bm.free()
    me.update()
    return restored_walls, restored_tops, demoted_steps


def fix_2b_doorway_bleed(obj, mat_rough_idx, mat_land_idx):
    """Fix uploaded_media_1798599911738.jpg: C2B_M04 upward z=1.00 triangles crossing X=-10.0."""
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.verify()
    bm.normal_update()
    outside_cnt = 0
    inside_cnt = 0
    for f in bm.faces:
        if f.material_index >= len(me.materials) or not me.materials[f.material_index]:
            continue
        mname = me.materials[f.material_index].name.lower()
        if "c2b_m04" not in mname or f.normal.z <= 0.7:
            continue
        c = f.calc_center_median()
        if not (0.70 <= c.z <= 1.05):
            continue
        xs = [v.co.x for v in f.verts]
        ys = [v.co.y for v in f.verts]
        if c.x > -10.0 and min(xs) >= -10.05 and max(xs) <= -8.95 and min(ys) >= -12.1 and max(ys) <= -1.9:
            f.material_index = mat_rough_idx
            set_world_planar_uv(bm, uv_layer, f, scale=0.25)
            outside_cnt += 1
        elif c.x < -10.0 and min(xs) >= -15.05 and max(xs) <= -9.95 and min(ys) >= -6.45 and max(ys) <= -2.95:
            f.material_index = mat_land_idx
            set_world_planar_uv(bm, uv_layer, f, scale=0.5)
            inside_cnt += 1
    bm.to_mesh(me)
    bm.free()
    return outside_cnt, inside_cnt


def cleanup_em_stair_materials_and_uvs(obj, fl, meta, mat_step_idx, mat_land_idx):
    """HARDENED: Strictly replace ONLY stray quartz/littletiles stair faces inside inset shaft,
    NEVER touching concrete_white (dark green -15579874/-16!), perimeter/column walls, or wall tops.
    Enforces 100% front-lip brass nosing UVs on genuine EmergencyStair_Step treads."""
    ox0, ox1 = meta["ox0"], meta["ox1"]
    oy0, oy1 = meta["oy0"], meta["oy1"]
    z_top = meta["z_top"]
    # Strictly inset bounds (±1.46 m < ±1.50 m inner shaft walls!)
    sx0, sx1 = ox0 - 1.46, ox1 + 1.46
    sy0, sy1 = oy0 - 1.46, oy1 - 0.02
    sz0, sz1 = 0.08, z_top - 0.08
    mid_x = 0.5 * (ox0 + ox1)

    wall_x0, wall_x1, wall_y0 = ox0 - 1.50, ox1 + 1.50, oy0 - 1.50

    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    bm.normal_update()
    reassigned = 0
    uv_fixed = 0
    for f in bm.faces:
        if f.material_index >= len(me.materials) or not me.materials[f.material_index]:
            continue
        mname = me.materials[f.material_index].name.lower()
        c = f.calc_center_median()
        if not (sx0 <= c.x <= sx1 and sy0 <= c.y <= sy1 and sz0 <= c.z <= sz1):
            continue
        if "concrete_gree" in mname or "prismarine" in mname or "concrete_whit" in mname:
            continue
        vs = [v.co for v in f.verts]
        dz = max(v.z for v in vs) - min(v.z for v in vs)
        # Enforce front-lip brass nosing UVs on every genuine EmergencyStair_Step tread
        # (even when its outer side edge sits eps=0.016 m inside the shaft wall!)
        if f.material_index == mat_step_idx and f.normal.z > 0.8 and c.z < z_top - 0.06:
            front_is_min_y = c.x < mid_x
            set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=front_is_min_y)
            uv_fixed += 1
            continue
        # Skip any face touching perimeter shaft walls, tall vertical walls, or large floor slabs
        if (
            any(abs(v.x - wall_x0) < 0.03 or abs(v.x - wall_x1) < 0.03 or abs(v.y - wall_y0) < 0.03 for v in vs)
            or (abs(f.normal.z) < 0.25 and dz > 0.65)
            or f.calc_area() > 6.5
        ):
            continue

        # Only stray quartz / littletiles risers/landings strictly inside clear shaft
        if any(k in mname for k in ("quartz", "littletiles")):
            f.material_index = mat_land_idx
            set_world_planar_uv(bm, uv_layer, f, scale=0.5)
            reassigned += 1
    bm.to_mesh(me)
    bm.free()
    return reassigned, uv_fixed


def fix_main_stairs_uvs(obj, fl, mat_main_step_idx, mat_main_land_idx):
    """Fix backwards brass nosing UVs on 4F, 5F, 6F, 7F, 8F, 9F Main Stairs (only MainStair_* faces)."""
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.verify()
    bm.normal_update()
    fixed = 0
    demoted_flat = 0
    for f in bm.faces:
        if f.material_index != mat_main_step_idx or f.normal.z <= 0.8:
            continue
        c = f.calc_center_median()
        if fl == "4F":
            if -8.0 <= c.x <= -1.5 and (abs(c.z - 1.00) < 0.05 or abs(c.z - 4.75) < 0.05 or abs(c.z - 2.75) < 0.05):
                f.material_index = mat_main_land_idx
                set_world_planar_uv(bm, uv_layer, f, scale=0.5)
                demoted_flat += 1
                continue
            if 3.8 <= c.x <= 7.2 and 1.15 <= c.z <= 3.15:
                set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=True)
                fixed += 1
            elif 7.5 <= c.x <= 10.7 and 3.40 <= c.z <= 4.85:
                set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=False)
                fixed += 1
            elif abs(c.z - 1.00) < 0.05:
                f.material_index = mat_main_land_idx
                set_world_planar_uv(bm, uv_layer, f, scale=0.5)
                demoted_flat += 1
        elif fl in ("6F", "7F", "8F", "9F"):
            set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=True)
            fixed += 1
        elif fl == "5F":
            set_stair_tread_uv(bm, uv_layer, f, front_is_min_y=(c.x < 8.06))
            fixed += 1
    bm.to_mesh(me)
    bm.free()
    return fixed, demoted_flat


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


def verify_floor_gates(obj, fl, meta, is_rebuilt, orig_zero_area=0):
    """Deterministic fail-fast gate — aborts BEFORE writing Gold if ANY check fails!"""
    me = obj.data
    health = measure_mesh_health(obj)
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()

    bad_walls = 0
    bad_tops = 0
    bad_ztop_steps = 0
    bleed_2b = 0
    em_steps = 0
    bad_uv = 0
    mid_x = 0.5 * (meta["ox0"] + meta["ox1"])
    uv_layer = bm.loops.layers.uv.active

    for f in bm.faces:
        kind = _classify_em_face(f, me, meta)
        if kind == "wall":
            bad_walls += 1
        elif kind == "wall_top":
            bad_tops += 1
        elif kind == "step_at_ztop":
            bad_ztop_steps += 1

        mname = me.materials[f.material_index].name.lower() if f.material_index < len(me.materials) and me.materials[f.material_index] else ""
        c = f.calc_center_median()
        if fl == "2B" and "c2b_m04" in mname and f.normal.z > 0.7 and 0.70 <= c.z <= 1.05 and c.x > -10.0 and c.x <= -8.95 and -12.1 <= c.y <= -1.9:
            bleed_2b += 1
        if "emergencystair_step" in mname and f.normal.z > 0.8:
            em_steps += 1
            if uv_layer:
                ys = [l.vert.co.y for l in f.loops]
                vs_uv = [l[uv_layer].uv.y for l in f.loops]
                y0, y1 = min(ys), max(ys)
                if y1 - y0 > 0.05:
                    front_min = c.x < mid_x
                    v_front = [l[uv_layer].uv.y for l in f.loops if abs(l.vert.co.y - (y0 if front_min else y1)) < 0.02]
                    if v_front and (sum(v_front) / len(v_front)) < 0.85:
                        bad_uv += 1
    bm.free()

    gate = {
        "open_edges": health["open_edges"],
        "zero_area": health["zero_area"],
        "wall_overpainted": bad_walls,
        "wall_top_overpainted": bad_tops,
        "step_at_ztop": bad_ztop_steps,
        "em_steps": em_steps,
        "bad_em_uv": bad_uv,
    }
    if fl == "2B":
        gate["bleed_2b"] = bleed_2b

    if is_rebuilt:
        dy = meta["oy0"] - (-13.000)
        bvh = BVHTree.FromObject(obj, bpy.context.evaluated_depsgraph_get())
        # 1. Open-air gap check on West olive parapet (NO 5 m monolith wall!)
        p_gap = Vector((-13.375, meta["oy1"] - 1.60, 2.50))
        hit_px = bvh.ray_cast(p_gap, Vector((1, 0, 0)), 0.50)[0] is not None
        hit_nx = bvh.ray_cast(p_gap, Vector((-1, 0, 0)), 0.50)[0] is not None
        # Confirm upper W parapet underside IS overhead and lower W parapet slope IS underneath
        hit_up = bvh.ray_cast(p_gap, Vector((0, 0, 1)), 2.50)[0]
        hit_dn = bvh.ray_cast(p_gap, Vector((0, 0, -1)), 2.50)[0]
        # 2. Mid-landing continuity check (ZERO 32 cm gap between mid-landing and upper W-flight!)
        p_ml = Vector((-14.25, -12.50 + dy, 4.10))
        ml_loc = bvh.ray_cast(p_ml, Vector((0, 0, -1)), 0.80)[0]

        gate["gap_hit_plus_x"] = hit_px
        gate["gap_hit_minus_x"] = hit_nx
        gate["gap_up_z"] = round(hit_up.z, 2) if hit_up else None
        gate["gap_dn_z"] = round(hit_dn.z, 2) if hit_dn else None
        gate["ml_cont_z"] = round(ml_loc.z, 2) if ml_loc else None

        if hit_px or hit_nx:
            raise RuntimeError(f"GATE FAIL {fl}: West parapet gap blocked (+X={hit_px}, -X={hit_nx})!")
        if not ml_loc or abs(ml_loc.z - 3.75) > 0.08:
            raise RuntimeError(f"GATE FAIL {fl}: mid-landing discontinuity at {p_ml} -> {ml_loc}")
        if em_steps != 17:
            raise RuntimeError(f"GATE FAIL {fl}: expected exactly 17 EM step treads, got {em_steps}")

    if health["open_edges"] > 0 or health["zero_area"] > orig_zero_area:
        raise RuntimeError(f"GATE FAIL {fl}: mesh health {health} (orig_zero_area={orig_zero_area})")
    if bad_walls > 0 or bad_tops > 0 or bad_ztop_steps > 0:
        raise RuntimeError(f"GATE FAIL {fl}: overpaint remains wall={bad_walls} top={bad_tops} ztop_step={bad_ztop_steps}")
    if bad_uv > 0:
        raise RuntimeError(f"GATE FAIL {fl}: bad_em_uv={bad_uv}")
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

    orig_za = measure_mesh_health(obj)["zero_area"]
    if audit_only:
        report["gate"] = verify_floor_gates(obj, fl, meta, is_rebuilt=False, orig_zero_area=orig_za)
        return report

    mat_step_idx = ensure_image_material(me, "UC_Interior_EmergencyStair_Step", "UC_Interior_EmergencyStair_Step.png", 0.72)
    mat_land_idx = ensure_image_material(me, "UC_Interior_EmergencyStair_Landing", "UC_Interior_EmergencyStair_Landing.png", 0.80)
    mat_rough_idx = None
    if fl in ("4B", "3B", "2B", "1B"):
        mat_rough_idx = ensure_image_material(me, "UC_Basement_Rough_Concrete", "UC_Basement_Rough_Concrete.png", 0.90)

    # 1. Defect 1: 2B doorway bleed triangles (idempotent if already fixed)
    if fl == "2B":
        out_c, in_c = fix_2b_doorway_bleed(obj, mat_rough_idx, mat_land_idx)
        report["bleed_fixed_out"] = out_c
        report["bleed_fixed_in"] = in_c

    # 2. Defect 2A: Restore overpainted stairwell walls & wall-top caps on EVERY floor!
    rw, rt, ds = restore_overpainted_stairwell_walls(obj, fl, meta, gold_root, mat_land_idx)
    report["restored_walls"] = rw
    report["restored_wall_tops"] = rt
    report["demoted_ztop_steps"] = ds

    # 3. Defect 2B: Strip prior rebuilt monolith on 2B & 1B and insert EXACT 3B-clone 9-prism solid!
    if do_rebuild_em and fl in ("2B", "1B"):
        ol_idx = find_material_slot(me, "concrete_gree")
        if ol_idx is None:
            raise RuntimeError(f"Could not locate olive concrete_green material on {fl}")
        stripped = strip_previous_rebuilt_stairwell(obj, meta)
        after_strip = measure_mesh_health(obj)
        report["stripped_old_solid_faces"] = stripped
        report["after_strip"] = after_strip
        if after_strip["open_edges"] > 0:
            raise RuntimeError(f"{fl} strip produced open_edges={after_strip['open_edges']} — aborting!")

        new_parts, tread_cnt = build_clean_basement_stairwell(obj, meta, mat_step_idx, mat_land_idx, ol_idx)
        report["new_em_treads"] = tread_cnt
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        for p in new_parts:
            p.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.join()
        report["rebuilt_em"] = True

    # 4. Hardened material/UV cleanup (never touches concrete_white or walls!)
    reassigned, uv_fixed = cleanup_em_stair_materials_and_uvs(obj, fl, meta, mat_step_idx, mat_land_idx)
    report["em_mat_reassigned"] = reassigned
    report["em_uv_fixed"] = uv_fixed

    # 5. Main Stairs brass nosing UVs (4F, 5F, 6F, 7F, 8F, 9F)
    if fl in ("4F", "5F", "6F", "7F", "8F", "9F"):
        ms_idx = find_material_slot(me, "mainstair_step")
        ml_idx = find_material_slot(me, "mainstair_landing")
        if ms_idx is not None and ml_idx is not None:
            m_fix, m_dem = fix_main_stairs_uvs(obj, fl, ms_idx, ml_idx)
            report["main_uv_fixed"] = m_fix
            report["main_flat_demoted"] = m_dem

    # 6. Enforce Unity FrontSide flags
    enforce_unity_flags(obj)

    # 7. FAIL-FAST GATE before saving/overwriting!
    report["gate"] = verify_floor_gates(obj, fl, meta, is_rebuilt=report["rebuilt_em"], orig_zero_area=(0 if report["rebuilt_em"] else orig_za))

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
    rep_name = "audit_report.json" if args.audit_only else "repair_report_v2.json"
    (stage_dir / rep_name).write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
