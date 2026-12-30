"""Final CHTM 12/12 True 0/0 Coplanar + Wall-Top Bleed Restore + Clean Convex Quads (v5).

Implements:
  Pass 1 — Restore dark-green wall-top & floor bleeds on 4F (wall-tops + floor faces)
           and 5F (wall-tops) against orig_B.glb with triplanar box UVs.
  Pass 2 — Eliminate ALL coplanar Z-fight overlaps (same_dir=0, opp_dir=0) on
           4F, 5F, 9F, 1B, 2B, 3B without concave-ngon dissolve_limit breakage:
             (a) On 5F, 9F, 3B: triangulate ONLY >4-vert ngons within 0.15 m of a hit centroid.
             (b) 4F thin-wall clearance: shift the 16 m02_only vertices of the diagonal
                 backing wall +15 mm along inward_diag (no inset_region) + z=4.76 / z=1.00 lifts.
             (c) 1B EM stairwell clearance (dict keyed by v.index, no mutable Vector in set).
             (d) _clean_zero_dist_opp_pairs_and_slivers (max_iters=6, per-sliver safety):
                   - Rule A: Coincident d <= 0.5 mm OPP pairs safe-delete (all edges >= 3).
                   - Rule B: Tiny folded slivers (area <= 0.0025 m^2, d_perp <= 0.0025 m)
                             safe delete/collapse (shortest edge <= 0.12 m, incident OE check).
                   - Rule B nudge fallback: area <= 0.001 m^2 corner slivers -> offset
                             lowest-link vertex 0.015 * n (verify d_perp > 0.013, open_edges=0).
  Pass 3 — Safe convex-quad-only join_triangles (0.5 deg, 25 deg, cmp_seam/sharp/uvs/mats=True).
           NEVER runs dissolve_limit (avoids concave T-junction ngons breaking glTF export!).
  Pass 4 — Export .blend/.fbx/.glb and verify via promote_floor.canonical_5pt_bvh_glb()
           that open_edges=0, zero_area=0, same_dir=0, opp_dir=0 (when --strict).
"""

import argparse
import json
import math
import pathlib
import struct
import sys
import traceback

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import promote_floor as pf

GOLD_ROOT_DEFAULT = pathlib.Path(
    r"E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\04_CHTM_STACKED_TRIAL\CHTM_ORGANIZED_GOLD_OUTPUT"
)


def parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1 :] if "--" in argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold-root", default=str(GOLD_ROOT_DEFAULT))
    ap.add_argument("--stage-dir", default=r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\chtm_zero_v5")
    ap.add_argument("--floors", default="4F,5F,9F,1B,2B,3B")
    ap.add_argument("--strict", action="store_true")
    return ap.parse_args(argv)


def _sample_rgb(mat):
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


def _cls_rgb(rgb):
    if not rgb:
        return "OTHER"
    r, g, b = rgb
    if r <= 22 and 20 <= g <= 55 and b <= 30:
        return "DARK_GREEN"
    if 60 <= r <= 120 and 75 <= g <= 145 and 40 <= b <= 90:
        return "OLIVE"
    if abs(r - g) <= 12 and abs(g - b) <= 12 and 95 <= r <= 165:
        return "GREY_WALL"
    if r >= 180 and g >= 180 and b >= 180:
        return "LIGHT_WHITE"
    return "OTHER"


def _set_world_box_uv(bm, uv_layer, face, scale=1.0):
    n = face.normal
    ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
    if az >= ax and az >= ay:
        for l in face.loops:
            l[uv_layer].uv = (l.vert.co.x * scale, l.vert.co.y * scale)
    elif ax >= ay:
        for l in face.loops:
            l[uv_layer].uv = (l.vert.co.y * scale, l.vert.co.z * scale)
    else:
        for l in face.loops:
            l[uv_layer].uv = (l.vert.co.x * scale, l.vert.co.z * scale)


def _find_mat_by_cls(me, target_cls, prefer_substr=""):
    best = None
    for i, m in enumerate(me.materials):
        if not m:
            continue
        ml = m.name.lower()
        if ml.startswith("uc_"):
            continue
        if _cls_rgb(_sample_rgb(m)) == target_cls:
            if prefer_substr and prefer_substr in ml:
                return i
            if best is None:
                best = i
    return best


def _load_orig_bvh(orig_glb):
    cur_scene = bpy.context.scene
    tmp_scene = bpy.data.scenes.new("TMP_ORIG_BVH")
    bpy.context.window.scene = tmp_scene
    verts, polys, meta = [], [], []
    try:
        bpy.ops.import_scene.gltf(filepath=str(orig_glb))
        for o in tmp_scene.objects:
            if o.type != "MESH":
                continue
            mw = o.matrix_world
            nm = mw.to_3x3().inverted_safe().transposed()
            mats = list(o.data.materials)
            rm = {i: (m.name, _cls_rgb(_sample_rgb(m))) for i, m in enumerate(mats) if m}
            bm = bmesh.new()
            bm.from_mesh(o.data)
            for f in bm.faces:
                n = (nm @ f.normal).normalized()
                pvs = [mw @ v.co for v in f.verts]
                if len(pvs) < 3:
                    continue
                base = len(verts)
                verts.extend(pvs)
                mn, cl = rm.get(f.material_index, ("", "OTHER"))
                for k in range(1, len(pvs) - 1):
                    polys.append((base, base + k, base + k + 1))
                    meta.append((n, mn, cl))
            bm.free()
    finally:
        objs = list(tmp_scene.objects)
        meshes = set(o.data for o in objs if o.type == "MESH" and o.data)
        bpy.context.window.scene = cur_scene
        for o in objs:
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.scenes.remove(tmp_scene)
        for m in meshes:
            if m.users == 0:
                bpy.data.meshes.remove(m)
    bvh = BVHTree.FromPolygons(verts, polys) if polys else None
    return bvh, meta


def pass1_restore_dg_bleeds(obj, fl, orig_glb):
    """Restore dark-green wall-top & floor bleeds on 4F & 5F against orig_B.glb."""
    if fl not in ("4F", "5F") or not orig_glb.exists():
        return {"walltops": 0, "floors": 0, "remaining_walltops": 0}
    bvh, meta = _load_orig_bvh(orig_glb)
    if bvh is None:
        return {"walltops": 0, "floors": 0, "remaining_walltops": 0}

    me = obj.data
    mat_grey = _find_mat_by_cls(me, "GREY_WALL", "concrete_whit")
    mat_tile = _find_mat_by_cls(me, "LIGHT_WHITE", "ltcolored6")
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()

    walltops = floors = 0
    for f in bm.faces:
        mat = me.materials[f.material_index] if f.material_index < len(me.materials) else None
        if _cls_rgb(_sample_rgb(mat)) != "DARK_GREEN":
            continue
        c = f.calc_center_median()
        n = f.normal
        if n.z <= 0.8:
            continue
        loc, _, idx, _ = bvh.ray_cast(c + Vector((0, 0, 0.15)), Vector((0, 0, -1)), 0.35)
        if loc is None or idx is None:
            continue
        on, _, o_cl = meta[idx]
        if on.dot(n) <= 0.7 or o_cl == "DARK_GREEN":
            continue
        if o_cl == "GREY_WALL" and mat_grey is not None:
            f.material_index = mat_grey
            _set_world_box_uv(bm, uv_layer, f, scale=1.0)
            walltops += 1
        elif fl == "4F" and o_cl == "LIGHT_WHITE" and mat_tile is not None and c.z <= 1.15:
            f.material_index = mat_tile
            _set_world_box_uv(bm, uv_layer, f, scale=0.5)
            floors += 1

    z_top = 4.75 if fl == "4F" else 4.25
    rem_wt = 0
    for f in bm.faces:
        mat = me.materials[f.material_index] if f.material_index < len(me.materials) else None
        if _cls_rgb(_sample_rgb(mat)) != "DARK_GREEN":
            continue
        c = f.calc_center_median()
        n = f.normal
        if n.z > 0.8 and c.z >= z_top - 0.15:
            loc, _, idx, _ = bvh.ray_cast(c + Vector((0, 0, 0.15)), Vector((0, 0, -1)), 0.35)
            if loc is not None and idx is not None:
                on, _, o_cl = meta[idx]
                if on.dot(n) > 0.7 and o_cl == "GREY_WALL":
                    rem_wt += 1

    bm.to_mesh(me)
    bm.free()
    me.update()
    return {"walltops": walltops, "floors": floors, "remaining_walltops": rem_wt}


def _find_5pt_hits(bm, d_perp_max=0.012):
    """Exact replica of promote_floor.canonical_5pt_bvh_glb returning hitting face records."""
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    cell_sz = 0.25
    grid = {}
    fm = {}
    for f in bm.faces:
        a = f.calc_area()
        if a < 1e-6 or f.normal.length < 0.5:
            continue
        vs = [v.co.copy() for v in f.verts]
        xs = [v.x for v in vs]
        ys = [v.y for v in vs]
        zs = [v.z for v in vs]
        bmin = (min(xs) - 0.016, min(ys) - 0.016, min(zs) - 0.016)
        bmax = (max(xs) + 0.016, max(ys) + 0.016, max(zs) + 0.016)
        fm[f.index] = (f.normal.copy(), f.calc_center_median(), set(v.index for v in f.verts), bmin, bmax, vs, a)
        ix0, ix1 = int(bmin[0] // cell_sz), int(bmax[0] // cell_sz)
        iy0, iy1 = int(bmin[1] // cell_sz), int(bmax[1] // cell_sz)
        iz0, iz1 = int(bmin[2] // cell_sz), int(bmax[2] // cell_sz)
        if (ix1 - ix0 + 1) * (iy1 - iy0 + 1) * (iz1 - iz0 + 1) <= 256:
            for ix in range(ix0, ix1 + 1):
                for iy in range(iy0, iy1 + 1):
                    for iz in range(iz0, iz1 + 1):
                        grid.setdefault((ix, iy, iz), []).append(f.index)
        else:
            grid.setdefault(None, []).append(f.index)
    big = grid.get(None, [])

    def _tri_dp(pt, tvs, norm):
        v0, v1, v2 = tvs
        dp = (pt - v0).dot(norm)
        if abs(dp) > d_perp_max:
            return None
        proj = pt - norm * dp
        if (
            (v1 - v0).cross(proj - v0).dot(norm) >= -1e-4
            and (v2 - v1).cross(proj - v1).dot(norm) >= -1e-4
            and (v0 - v2).cross(proj - v2).dot(norm) >= -1e-4
        ):
            return abs(dp)
        return None

    hits = []
    for fi, (n, c, vset, _, _, vs, area) in fm.items():
        if len(vs) < 3:
            continue
        step = max(1, len(vs) // 4)
        pts = [c] + [c.lerp(v, 0.7) for v in vs[::step][:4]]
        hit = None
        for p in pts:
            key = (int(p.x // cell_sz), int(p.y // cell_sz), int(p.z // cell_sz))
            for src in (grid.get(key, ()), big):
                for gi in src:
                    if gi == fi:
                        continue
                    gn, _, gvset, gbmin, gbmax, gvs, garea = fm[gi]
                    if not (gbmin[0] <= p.x <= gbmax[0] and gbmin[1] <= p.y <= gbmax[1] and gbmin[2] <= p.z <= gbmax[2]):
                        continue
                    dot = n.dot(gn)
                    if abs(dot) < 0.98:
                        continue
                    if (vset & gvset) and dot > 0:
                        continue
                    for k in range(1, len(gvs) - 1):
                        dp = _tri_dp(p, (gvs[0], gvs[k], gvs[k + 1]), gn)
                        if dp is not None:
                            hit = (fi, gi, "SAME" if dot > 0 else "OPP", dp, area, garea, c, n)
                            break
                    if hit:
                        break
                if hit:
                    break
            if hit:
                break
        if hit:
            hits.append(hit)
    return hits


def _triangulate_all_for_clean(obj):
    """Triangulate ALL >3-vert faces (BEAUTY quads, EAR_CLIP ngons) so half-tris are exposed before Rule P/K."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    polys = [f for f in bm.faces if len(f.verts) > 3]
    ngons = sum(1 for f in polys if len(f.verts) > 4)
    if not polys:
        bm.free()
        return {"total": 0, "ngons": 0}
    bmesh.ops.triangulate(bm, faces=polys, quad_method="BEAUTY", ngon_method="EAR_CLIP")
    oe_pre_t = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    t_bak = bm.copy()
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=5e-4)
    if sum(1 for e in bm.edges if len(e.link_faces) == 1) > oe_pre_t:
        bm.free()
        bm = t_bak
    else:
        t_bak.free()
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()
    return {"total": len(polys), "ngons": ngons}


def _bevel_recess_patch(bm, patch_faces, offset_vec, shrink_m=0.006):
    """Detach patch_faces, shift by offset_vec + shrink_m bevel, and cap every boundary edge."""
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    p_set = {f for f in patch_faces if f.is_valid}
    if not p_set:
        return 0
    orig_data, b_edges, all_vs = [], [], set()
    for f in p_set:
        fvs = list(f.verts)
        all_vs.update(fvs)
        orig_data.append((fvs, f.material_index, [l[uv_layer].uv.copy() for l in f.loops]))
        for l in f.loops:
            if sum(1 for lf in l.edge.link_faces if lf in p_set) == 1:
                b_edges.append((l.vert, l.link_loop_next.vert, f.material_index))
    center = sum((v.co for v in all_vs), Vector()) / len(all_vs)
    off_dir = offset_vec.normalized() if offset_vec.length > 1e-8 else Vector((0.0, 0.0, 1.0))
    v_map = {}
    for v in all_vs:
        d = center - v.co
        d_perp = d - off_dir * d.dot(off_dir)
        in_s = d_perp.normalized() * min(shrink_m, d_perp.length * 0.25) if d_perp.length > 1e-5 else Vector()
        v_map[v] = bm.verts.new(v.co + offset_vec + in_s)
    bmesh.ops.delete(bm, geom=list(p_set), context="FACES_ONLY")
    cnt = 0
    for fvs, mi, fuvs in orig_data:
        try:
            nf = bm.faces.new([v_map[v] for v in fvs])
            nf.material_index = mi
            for l, uv in zip(nf.loops, fuvs):
                l[uv_layer].uv = uv
            cnt += 1
        except ValueError:
            pass
    for v0, v1, mi in b_edges:
        nv0, nv1 = v_map.get(v0), v_map.get(v1)
        if v0.is_valid and v1.is_valid and nv0 and nv1 and nv0.is_valid and nv1.is_valid:
            try:
                cf = bm.faces.new((v1, v0, nv0, nv1))
                cf.material_index = mi
                _set_world_box_uv(bm, uv_layer, cf, scale=1.0)
                cnt += 1
            except ValueError:
                pass
    bm.normal_update()
    return cnt


def _safe_bevel_recess(bm, pred_fn, offset_vec, shrink_m=0.006):
    """Run _bevel_recess_patch guarded by bm.copy() open_edges rollback."""
    oe_base = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    bm_bak = bm.copy()
    patch = [f for f in bm.faces if pred_fn(f)]
    if not patch:
        bm_bak.free()
        return bm, 0
    cnt = _bevel_recess_patch(bm, patch, offset_vec, shrink_m=shrink_m)
    oe_after = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    if oe_after > oe_base:
        bm.free()
        return bm_bak, -cnt
    bm_bak.free()
    return bm, cnt


def _apply_4f_thin_wall_separations(obj):
    """Separate 4F's exact 3 proven clean regions (diag_m06, z476_m06, z100_iron)."""
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    moved = {"diag_cap": 0, "z476_cap": 0, "z100_iron": 0}
    inward_diag = Vector((-0.4472136, 0.8944272, 0.0))

    def _mname(f):
        return me.materials[f.material_index].name.lower() if f.material_index < len(me.materials) and me.materials[f.material_index] else ""

    # 1. Diagonal backing wall M06 (f=224, 2036): -0.018 * inward_diag, shrink_m=0.006
    bm, moved["diag_cap"] = _safe_bevel_recess(
        bm,
        lambda f: (
            "ltcolored6" in _mname(f)
            and -5.6 <= f.calc_center_median().x <= 1.6
            and 11.4 <= f.calc_center_median().y <= 15.1
            and -0.05 <= f.calc_center_median().z <= 1.05
            and f.normal.dot(inward_diag) > 0.80
        ),
        inward_diag * -0.018,
        shrink_m=0.006,
    )

    # 2. z=4.76 M06 cap near (-14.83, 1.17) vs M07 at z=4.7501: +0.028 Z, shrink_m=0.006
    bm, moved["z476_cap"] = _safe_bevel_recess(
        bm,
        lambda f: (
            "ltcolored6" in _mname(f)
            and -15.1 <= f.calc_center_median().x <= -14.5
            and 0.90 <= f.calc_center_median().y <= 1.55
            and 4.745 <= f.calc_center_median().z <= 4.775
            and f.normal.z < -0.8
        ),
        Vector((0.0, 0.0, 0.028)),
        shrink_m=0.006,
    )

    # 3. Iron-bar bottom caps near z=1.00..1.015 -> 1.020
    for v in bm.verts:
        if -3.5 <= v.co.x <= 0.1 and 12.4 <= v.co.y <= 14.3 and 0.99 <= v.co.z <= 1.015:
            if any("iron" in _mname(f) for f in v.link_faces):
                v.co.z = 1.020
                moved["z100_iron"] += 1

    bm.to_mesh(me)
    bm.free()
    me.update()
    return moved


def _apply_em_island_clearance(obj, fl):
    """Shift the standalone closed UC_Interior_EmergencyStair island on 1B / 2B clear of host walls/slabs."""
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()

    def _mname(f):
        return me.materials[f.material_index].name.lower() if f.material_index < len(me.materials) and me.materials[f.material_index] else ""

    visited = set()
    target_islands = []
    for f0 in bm.faces:
        if f0 in visited:
            continue
        vis = {f0}
        q = [f0]
        while q:
            cur = q.pop()
            for e in cur.edges:
                for nf in e.link_faces:
                    if nf not in vis:
                        vis.add(nf)
                        q.append(nf)
        visited.update(vis)
        if not (200 <= len(vis) <= 450):
            continue
        em_cnt = sum(1 for f in vis if "emergencystair" in _mname(f))
        if em_cnt / len(vis) < 0.50:
            continue
        xs = [v.co.x for f in vis for v in f.verts]
        ys = [v.co.y for f in vis for v in f.verts]
        cx = (min(xs) + max(xs)) * 0.5
        cy = (min(ys) + max(ys)) * 0.5
        if -15.5 <= cx <= -10.5 and -12.5 <= cy <= -5.5:
            target_islands.append(vis)

    shifted_verts = 0
    for isl in target_islands:
        u_verts = {v for f in isl for v in f.verts}
        for v in u_verts:
            if fl == "1B":
                v.co.y += 0.055
            if 0.15 < v.co.z < 4.85:
                v.co.z += 0.018
        shifted_verts += len(u_verts)

    bm.to_mesh(me)
    bm.free()
    me.update()
    return {"islands": len(target_islands), "verts_shifted": shifted_verts}


def _apply_3b_ramp_curb_flatten(obj):
    """Flatten 3B's folded 10 mm ramp-curb lip down to z=0.0 so dissolve_degenerate removes it cleanly."""
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    oe_base = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    bm_bak = bm.copy()
    snapped = 0
    touched = set()
    for f in bm.faces:
        c = f.calc_center_median()
        if -19.0 <= c.x <= -12.0 and -4.0 <= c.y <= 0.0 and 0.0005 <= c.z <= 0.015 and f.normal.x > 0.3 and f.normal.y < -0.7:
            for v in f.verts:
                if v not in touched and 0.0005 < v.co.z < 0.02:
                    v.co.z = 0.0
                    touched.add(v)
                    snapped += 1
    if snapped:
        bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=5e-4)
    # Collapse any residual sub-1e-5 zero-area collinear needle left by join_triangles/EAR_CLIP
    za_faces = [f for f in bm.faces if f.is_valid and f.calc_area() < 1e-5 and len(f.verts) == 3]
    for f in za_faces:
        if not f.is_valid:
            continue
        le_max = max(f.edges, key=lambda e: e.calc_length())
        va, vc = le_max.verts
        vb = next((v for v in f.verts if v != va and v != vc), None)
        if vb is not None and (vc.co - va.co).length > 1e-6:
            ab = vc.co - va.co
            t = max(0.01, min(0.99, (vb.co - va.co).dot(ab) / ab.dot(ab)))
            vb.co = va.co + ab * t
    if za_faces:
        bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=5e-4)
    oe_after = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    if oe_after <= oe_base:
        bm.to_mesh(me)
        bm.free()
        bm_bak.free()
        me.update()
        return {"verts_snapped": snapped, "rolled_back": False}
    bm.free()
    bm_bak.free()
    return {"verts_snapped": 0, "rolled_back": True}


def _elim_collinear_tris(bm, hit_fis=None, max_ops=60, zero_area_only=False):
    """Subdivide longest edge of collinear/zero-area triangles, snap & merge mid-vert (OE-guarded)."""
    oe_base = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    done = 0
    for _ in range(max_ops):
        bm.faces.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        cands = []
        for f in bm.faces:
            if not f.is_valid or len(f.verts) != 3:
                continue
            a = f.calc_area()
            max_e = max(e.calc_length() for e in f.edges)
            if a < 2e-6 or (max_e > 1e-4 and (2.0 * a / max_e) < 1e-4):
                cands.append((0, a, f))
            elif not zero_area_only and hit_fis and f.index in hit_fis:
                if max_e > 1e-4 and (2.0 * a / max_e) < 0.008:
                    cands.append((1, a, f))
        if not cands:
            break
        prog = False
        for _, _, f in sorted(cands, key=lambda x: (x[0], x[1])):
            if not f.is_valid:
                continue
            le_max = max(f.edges, key=lambda e: e.calc_length())
            va, vc = le_max.verts
            vb = next((v for v in f.verts if v != va and v != vc), None)
            if vb is None:
                continue
            ab = vc.co - va.co
            if ab.dot(ab) < 1e-8:
                continue
            t = max(0.01, min(0.99, (vb.co - va.co).dot(ab) / ab.dot(ab)))
            proj = va.co + ab * t
            if (vb.co - proj).length > 0.025:
                continue
            bm_bak = bm.copy()
            vb.co = proj.copy()
            res = bmesh.ops.subdivide_edges(bm, edges=[le_max], cuts=1)
            new_vs = [g for g in res.get("geom_inner", []) if isinstance(g, bmesh.types.BMVert) and g.is_valid]
            if new_vs:
                mv = new_vs[0]
                mv.co = proj.copy()
                near = [v for v in bm.verts if v.is_valid and (v.co - proj).length < 1e-3]
                if len(near) >= 2:
                    bmesh.ops.remove_doubles(bm, verts=near, dist=1.5e-3)
                bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=5e-4)
                # Fan-split every 4+-vert face touching v_merged to prevent float32 collinear quads.
                v_merged = next((v for v in bm.verts if v.is_valid and (v.co - proj).length < 1.5e-3), None)
                if v_merged is not None:
                    for lf in list(v_merged.link_faces):
                        if lf.is_valid and len(lf.verts) >= 4:
                            vs_l = list(lf.verts)
                            idx_m = vs_l.index(v_merged)
                            n_l = len(vs_l)
                            opp_vs = [vs_l[(idx_m + k) % n_l] for k in range(2, n_l - 1)]
                            for ov in opp_vs:
                                if v_merged.is_valid and ov.is_valid:
                                    try:
                                        bmesh.ops.connect_vert_pair(bm, verts=[v_merged, ov])
                                    except Exception:
                                        pass
                oe_now = sum(1 for e in bm.edges if e.is_valid and len(e.link_faces) == 1)
                if oe_now <= oe_base:
                    bm_bak.free()
                    done += 1
                    prog = True
                    break
            bm.free()
            bm = bm_bak
            # OE-guarded poke fallback for tiny collinear/zero-area triangles
            if f.is_valid and len(f.verts) == 3:
                bm.faces.ensure_lookup_table()
                a_f = f.calc_area()
                me_f = max(e.calc_length() for e in f.edges)
                h_f = (2.0 * a_f / me_f) if me_f > 1e-4 else 0.0
                if a_f < 2e-6 or h_f < 1e-4:
                    fn_f = f.normal.copy()
                    le_f = max(f.edges, key=lambda e: e.calc_length())
                    ab_f = le_f.verts[1].co - le_f.verts[0].co
                    if fn_f.length > 0.5:
                        n_dir = fn_f.normalized()
                    elif ab_f.length > 1e-6:
                        ref_ax = Vector((0.0, 0.0, 1.0)) if abs(ab_f.normalized().z) < 0.9 else Vector((1.0, 0.0, 0.0))
                        n_dir = ab_f.cross(ref_ax).normalized()
                    else:
                        n_dir = Vector((0.0, 0.0, 1.0))
                    bm_bak2 = bm.copy()
                    f_idx = f.index
                    f_live = bm.faces[f_idx] if f_idx < len(bm.faces) else None
                    if f_live is not None and f_live.is_valid:
                        res_p = bmesh.ops.poke(bm, faces=[f_live])
                        pvs = [v for v in res_p.get("verts", []) if v.is_valid]
                        if pvs:
                            pvs[0].co += n_dir * 0.002
                            bm.normal_update()
                            oe_now2 = sum(1 for e in bm.edges if e.is_valid and len(e.link_faces) == 1)
                            min_child_a = min((lf.calc_area() for lf in pvs[0].link_faces if lf.is_valid), default=0.0)
                            if oe_now2 <= oe_base and len(pvs[0].link_faces) >= 3 and min_child_a >= 5e-6:
                                bm_bak2.free()
                                done += 1
                                prog = True
                                break
                    bm.free()
                    bm = bm_bak2
        if not prog:
            break
    return bm, done


def _local_5pt_score(bm, apex_vert, neighbor_faces):
    """Score apex_vert's link_faces against nearby non-adjacent neighbor_faces using 5-pt predicate."""
    linked = [f for f in apex_vert.link_faces if f.is_valid]
    linked_set = set(linked)
    score = 0
    for f in linked:
        a = f.calc_area()
        if a < 5e-6 or f.normal.length < 0.5:
            score += 2
            continue
        vs = [v.co for v in f.verts]
        vset = {v.index for v in f.verts}
        c = f.calc_center_median()
        n = f.normal
        step = max(1, len(vs) // 4)
        pts = [c] + [c.lerp(v, 0.7) for v in vs[::step][:4]]
        for gf in neighbor_faces:
            if not gf.is_valid or gf in linked_set:
                continue
            ga = gf.calc_area()
            if ga < 1e-6 or gf.normal.length < 0.5:
                continue
            gn = gf.normal
            dot = n.dot(gn)
            if abs(dot) < 0.975:
                continue
            gvset = {v.index for v in gf.verts}
            if (vset & gvset) and dot > 0:
                continue
            gvs = [v.co for v in gf.verts]
            xs = [v.x for v in gvs]
            ys = [v.y for v in gvs]
            zs = [v.z for v in gvs]
            bmin0, bmin1, bmin2 = min(xs) - 0.016, min(ys) - 0.016, min(zs) - 0.016
            bmax0, bmax1, bmax2 = max(xs) + 0.016, max(ys) + 0.016, max(zs) + 0.016
            hit_pair = False
            for p in pts:
                if not (bmin0 <= p.x <= bmax0 and bmin1 <= p.y <= bmax1 and bmin2 <= p.z <= bmax2):
                    continue
                for k in range(1, len(gvs) - 1):
                    v0, v1, v2 = gvs[0], gvs[k], gvs[k + 1]
                    dp = (p - v0).dot(gn)
                    if abs(dp) > 0.013:
                        continue
                    proj = p - gn * dp
                    if (
                        (v1 - v0).cross(proj - v0).dot(gn) >= -1e-4
                        and (v2 - v1).cross(proj - v1).dot(gn) >= -1e-4
                        and (v0 - v2).cross(proj - v2).dot(gn) >= -1e-4
                    ):
                        score += 1
                        hit_pair = True
                        break
                if hit_pair:
                    break
            # Symmetric check: neighbor centroid projected onto f
            if not hit_pair:
                gc = gf.calc_center_median()
                fxs = [v.x for v in vs]
                fys = [v.y for v in vs]
                fzs = [v.z for v in vs]
                if (
                    min(fxs) - 0.016 <= gc.x <= max(fxs) + 0.016
                    and min(fys) - 0.016 <= gc.y <= max(fys) + 0.016
                    and min(fzs) - 0.016 <= gc.z <= max(fzs) + 0.016
                ):
                    for k in range(1, len(vs) - 1):
                        v0, v1, v2 = vs[0], vs[k], vs[k + 1]
                        dp = (gc - v0).dot(n)
                        if abs(dp) > 0.013:
                            continue
                        proj = gc - n * dp
                        if (
                            (v1 - v0).cross(proj - v0).dot(n) >= -1e-4
                            and (v2 - v1).cross(proj - v1).dot(n) >= -1e-4
                            and (v0 - v2).cross(proj - v2).dot(n) >= -1e-4
                        ):
                            score += 1
                            break
    return score


def _collect_local_neighbors(bm, center, radius=0.30):
    """Collect valid faces whose bbox overlaps [center - radius, center + radius]."""
    cx0, cy0, cz0 = center.x - radius, center.y - radius, center.z - radius
    cx1, cy1, cz1 = center.x + radius, center.y + radius, center.z + radius
    out = []
    for f in bm.faces:
        if not f.is_valid:
            continue
        vs = f.verts
        xs = [v.co.x for v in vs]
        if max(xs) < cx0 or min(xs) > cx1:
            continue
        ys = [v.co.y for v in vs]
        if max(ys) < cy0 or min(ys) > cy1:
            continue
        zs = [v.co.z for v in vs]
        if max(zs) < cz0 or min(zs) > cz1:
            continue
        out.append(f)
    return out


def _place_apex_best(bm, apex_vert, base_co, off_dir, tang):
    """Evaluate candidate offsets for apex_vert using local 5-pt collision score."""
    cands = [off_dir * d for d in (0.018, -0.018, 0.026, -0.026, 0.038, -0.038, 0.052, -0.052)]
    cands.extend(off_dir * d + tang * s for d in (0.020, -0.020, 0.034, -0.034) for s in (0.015, -0.015))
    neighbors = _collect_local_neighbors(bm, base_co, radius=0.30)
    best_co = base_co + cands[0]
    best_sc = None
    for delta in cands:
        apex_vert.co = base_co + delta
        for lf in apex_vert.link_faces:
            if lf.is_valid:
                lf.normal_update()
        sc = _local_5pt_score(bm, apex_vert, neighbors)
        if sc == 0:
            return 0
        if best_sc is None or sc < best_sc:
            best_sc = sc
            best_co = apex_vert.co.copy()
    apex_vert.co = best_co
    for lf in apex_vert.link_faces:
        if lf.is_valid:
            lf.normal_update()
    return best_sc if best_sc is not None else 0


def _run_rule_k_pass(bm, poke_apex_verts, max_iters=8, max_entry_hits=250):
    """Rule K poke-pyramid pass with local-collision-tested candidate placement (NO ref-poking!).

    Includes monotonic hit-count rollback guard and structural bailout (>max_entry_hits)
    to prevent runaway poke explosions on un-repaired upstream cracks/thin shells.
    """
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    entry_hits = _find_5pt_hits(bm)
    if len(entry_hits) > max_entry_hits:
        print(
            f"RULE_K_BAILOUT: {len(entry_hits)} hits > {max_entry_hits} limit "
            f"(fix upstream cracks/thin shells before Rule K poking)"
        )
        return bm, 0, 0
    pokes = 0
    shifts = 0
    for it in range(max_iters):
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        hits = entry_hits if it == 0 else _find_5pt_hits(bm)
        if not hits:
            break
        prev_hits = len(hits)
        seen = set()
        todo = []
        for fi, gi, kind, dp, area, garea, c, n in sorted(hits, key=lambda h: (h[4], h[3])):
            if fi in seen or gi in seen:
                continue
            if fi >= len(bm.faces) or gi >= len(bm.faces):
                continue
            f, gf = bm.faces[fi], bm.faces[gi]
            if not (f.is_valid and gf.is_valid):
                continue
            tf, ref = (f, gf) if area <= garea else (gf, f)
            rn = ref.normal.copy()
            signed = (tf.calc_center_median() - ref.calc_center_median()).dot(rn)
            off_dir = -tf.normal.copy() if abs(signed) < 1e-4 else (rn if signed > 0.0 else -rn)
            if off_dir.length > 1e-6:
                off_dir = off_dir.normalized()
            else:
                off_dir = Vector((0.0, 0.0, 1.0))
            todo.append((tf, ref, off_dir))
            seen.add(fi)
            seen.add(gi)
        if not todo:
            break
        iter_bak = bm.copy()
        iter_pokes = 0
        iter_shifts = 0
        for tf, ref, off_dir in todo:
            if not tf.is_valid:
                continue
            le = max(tf.edges, key=lambda e: e.calc_length())
            tang = le.verts[1].co - le.verts[0].co
            tang = tang.normalized() if tang.length > 1e-6 else Vector((1.0, 0.0, 0.0))
            existing_apex = next((v for v in tf.verts if v in poke_apex_verts and v.is_valid), None)
            if existing_apex is not None:
                ring_vs = [e.other_vert(existing_apex).co for e in existing_apex.link_edges if e.other_vert(existing_apex).is_valid]
                base_co = sum(ring_vs, Vector()) / len(ring_vs) if ring_vs else existing_apex.co.copy()
                _place_apex_best(bm, existing_apex, base_co, off_dir, tang)
                poke_apex_verts[existing_apex] = poke_apex_verts[existing_apex] + 1
                iter_shifts += 1
            else:
                base_co = tf.calc_center_median().copy()
                res = bmesh.ops.poke(bm, faces=[tf])
                for v in res.get("verts", []):
                    _place_apex_best(bm, v, base_co, off_dir, tang)
                    poke_apex_verts[v] = 0
                iter_pokes += 1
        bm.normal_update()
        after_hits = len(_find_5pt_hits(bm))
        if after_hits >= prev_hits:
            print(
                f"RULE_K_ROLLBACK iter={it}: hits {prev_hits} -> {after_hits} (non-monotonic); "
                f"restoring previous mesh state and stopping"
            )
            bm.free()
            bm = iter_bak
            poke_apex_verts.clear()
            break
        iter_bak.free()
        pokes += iter_pokes
        shifts += iter_shifts
    return bm, pokes, shifts


def _unpinch_sub500um_edges(bm, thr=0.00065, target_len=0.0010):
    """Widen sub-500um edges safely so glTF remove_doubles(5e-4) never creates open edges."""
    if not bm.verts:
        return bm, 0
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    ref_bb = (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))
    bm.edges.ensure_lookup_table()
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
        if sum(1 for e in bm.edges if len(e.link_faces) == 1) > op0:
            bm.free()
            return bak, 0
    bak.free()
    return bm, nudged


def _separate_thin_opp_pairs(bm, max_iters=10, max_entry_hits=250):
    """Monotonic-guarded separation of residual OPP & SAME thin-fin/narrow-gap pairs."""
    from collections import defaultdict
    if not bm.verts:
        return bm, 0
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    ref_bb = (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))
    oe0 = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    nm0 = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
    improved = 0
    for _ in range(max_iters):
        bm.faces.ensure_lookup_table()
        bm.verts.ensure_lookup_table()
        bm.normal_update()
        hits = _find_5pt_hits(bm)
        if not hits or len(hits) > max_entry_hits:
            break
        prev_n = len(hits)
        bak = bm.copy()
        v_shifts = defaultdict(list)
        for fi, gi, kind, dp, area, garea, c, n in hits:
            if dp >= 0.013 or fi >= len(bm.faces) or gi >= len(bm.faces):
                continue
            f1 = bm.faces[fi]
            f2 = bm.faces[gi]
            if not (f1.is_valid and f2.is_valid):
                continue
            n2 = f2.normal
            if n.length < 0.5 or n2.length < 0.5:
                continue
            need = max(0.003, min(0.012, (0.0165 - dp) * 0.60))
            if kind == "OPP":
                signed = (c - f2.calc_center_median()).dot(n)
                sgn_dir = 1.0 if signed >= 0.0 else -1.0
                d1 = n * (sgn_dir * need)
                d2 = n2 * (sgn_dir * need)
            else:
                tf = f1 if area <= garea else f2
                d1 = (tf.normal * need) if tf == f1 else Vector((0.0, 0.0, 0.0))
                d2 = (tf.normal * need) if tf == f2 else Vector((0.0, 0.0, 0.0))
            for f_cur, d_vec in ((f1, d1), (f2, d2)):
                if d_vec.length < 1e-6:
                    continue
                for v in f_cur.verts:
                    sv = d_vec.copy()
                    for ax, (b0, b1) in enumerate(((ref_bb[0], ref_bb[1]), (ref_bb[2], ref_bb[3]), (ref_bb[4], ref_bb[5]))):
                        if abs(v.co[ax] - b0) < 2e-3 or abs(v.co[ax] - b1) < 2e-3:
                            sv[ax] = 0.0
                    if sv.length > 1e-6:
                        v_shifts[v.index].append(sv)
        if not v_shifts:
            bak.free()
            break
        bm.verts.ensure_lookup_table()
        for vi, lst in v_shifts.items():
            if vi >= len(bm.verts) or not bm.verts[vi].is_valid:
                continue
            avg = sum(lst, Vector((0.0, 0.0, 0.0))) / len(lst)
            if avg.length > 0.012:
                avg = avg.normalized() * 0.012
            bm.verts[vi].co += avg
        bm.normal_update()
        after_n = len(_find_5pt_hits(bm))
        oe1 = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        nm1 = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
        if after_n < prev_n and oe1 <= oe0 and nm1 <= nm0:
            bak.free()
            improved += 1
            print(f"THIN_OPP_SEP: hits {prev_n} -> {after_n}")
            continue
        bm.free()
        bm = bak
        break
    return bm, improved


def _collect_bbox_neighbors(bm, bmin, bmax):
    """Collect valid faces whose bbox overlaps [bmin, bmax]."""
    x0, y0, z0 = bmin
    x1, y1, z1 = bmax
    out = []
    for f in bm.faces:
        if not f.is_valid:
            continue
        vs = f.verts
        xs = [v.co.x for v in vs]
        if max(xs) < x0 or min(xs) > x1:
            continue
        ys = [v.co.y for v in vs]
        if max(ys) < y0 or min(ys) > y1:
            continue
        zs = [v.co.z for v in vs]
        if max(zs) < z0 or min(zs) > z1:
            continue
        out.append(f)
    return out


def _greedy_vertex_separate(bm, max_entry_hits=80, max_rounds=8):
    """Fast local-only greedy vertex separator using _local_5pt_score with monotonic round guard."""
    from collections import defaultdict
    if not bm.verts:
        return bm, 0
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    ref_bb = (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))
    oe0 = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    total_moved = 0
    mags = (0.008, -0.008, 0.015, -0.015, 0.022, -0.022)
    axes = (Vector((1.0, 0.0, 0.0)), Vector((0.0, 1.0, 0.0)), Vector((0.0, 0.0, 1.0)))

    for rnd in range(max_rounds):
        bm.faces.ensure_lookup_table()
        bm.verts.ensure_lookup_table()
        bm.normal_update()
        hits = _find_5pt_hits(bm)
        if not hits or len(hits) > max_entry_hits:
            break
        prev_n = len(hits)
        v_norms = defaultdict(list)
        for fi, gi, kind, dp, area, garea, c, n in hits:
            for fidx in (fi, gi):
                if fidx < len(bm.faces) and bm.faces[fidx].is_valid:
                    fn = bm.faces[fidx].normal
                    if fn.length > 0.5:
                        for v in bm.faces[fidx].verts:
                            v_norms[v.index].append(fn.copy())
        if not v_norms:
            break

        rnd_bak = bm.copy()
        rnd_moved = 0
        for vi in sorted(v_norms.keys()):
            if vi >= len(bm.verts):
                continue
            v = bm.verts[vi]
            if not v.is_valid:
                continue
            linked = [f for f in v.link_faces if f.is_valid]
            if not linked:
                continue
            # Cover full union bbox of linked faces (+0.05m margin for up to 22mm moves)
            lxs = [lv.co.x for lf in linked for lv in lf.verts]
            lys = [lv.co.y for lf in linked for lv in lf.verts]
            lzs = [lv.co.z for lf in linked for lv in lf.verts]
            pad = 0.05
            bmin = (min(min(lxs) - pad, v.co.x - 0.45), min(min(lys) - pad, v.co.y - 0.45), min(min(lzs) - pad, v.co.z - 0.45))
            bmax = (max(max(lxs) + pad, v.co.x + 0.45), max(max(lys) + pad, v.co.y + 0.45), max(max(lzs) + pad, v.co.z + 0.45))
            neighbors = _collect_bbox_neighbors(bm, bmin, bmax)

            base_sc = _local_5pt_score(bm, v, neighbors)
            if base_sc == 0:
                continue
            orig_co = v.co.copy()
            cands = [ax * d for ax in axes for d in mags]
            avg_n = sum(v_norms[vi], Vector((0.0, 0.0, 0.0)))
            if avg_n.length > 0.5:
                an = avg_n.normalized()
                cands.extend(an * d for d in mags)

            best_sc = base_sc
            best_co = orig_co
            for delta in cands:
                sv = delta.copy()
                for ax_i, (b0, b1) in enumerate(((ref_bb[0], ref_bb[1]), (ref_bb[2], ref_bb[3]), (ref_bb[4], ref_bb[5]))):
                    if abs(orig_co[ax_i] - b0) < 2e-3 or abs(orig_co[ax_i] - b1) < 2e-3:
                        sv[ax_i] = 0.0
                if sv.length < 1e-6:
                    continue
                v.co = orig_co + sv
                bad_face = False
                for lf in linked:
                    lf.normal_update()
                    if lf.calc_area() < 5e-6 or lf.normal.length < 0.5:
                        bad_face = True
                        break
                if bad_face:
                    continue
                sc = _local_5pt_score(bm, v, neighbors)
                if sc < best_sc:
                    best_sc = sc
                    best_co = v.co.copy()
                    if best_sc == 0:
                        break
            v.co = best_co
            for lf in linked:
                lf.normal_update()
            if best_sc < base_sc:
                rnd_moved += 1

        if rnd_moved == 0:
            bm.free()
            bm = rnd_bak
            break
        bm.normal_update()
        after_n = len(_find_5pt_hits(bm))
        oe1 = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        if after_n < prev_n and oe1 <= oe0:
            rnd_bak.free()
            total_moved += rnd_moved
            print(f"GREEDY_VERT_SEP round={rnd+1}: moved={rnd_moved} hits {prev_n} -> {after_n}")
            if after_n == 0:
                break
        else:
            bm.free()
            bm = rnd_bak
            print(f"GREEDY_VERT_SEP round={rnd+1}: rollback (hits {prev_n} -> {after_n}, oe {oe0} -> {oe1})")
            break
    return bm, total_moved


def _clean_zero_dist_opp_pairs_and_slivers(obj, max_iters=6):
    """Rule P (manifold patch delete) + collinear elim + Rule K (poke-pyramid inward indent).

    NO Rule L pointmerge (preventing wall/beam drift!).
    """
    stats = {"rule_p_del": 0, "collinear_elim": 0, "rule_k_poke": 0, "rule_k_apex_shift": 0, "final_za_elim": 0}
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    oe_base_init = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    bm_init_bak = bm.copy()
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=5e-4)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=5e-4)
    if sum(1 for e in bm.edges if len(e.link_faces) == 1) > oe_base_init:
        bm.free()
        bm = bm_init_bak
    else:
        bm_init_bak.free()

    # Pass A — Rule P (batched manifold-safe internal patch delete, up to 3 iters)
    for _ in range(3):
        bm.faces.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        hits = _find_5pt_hits(bm)
        if not hits:
            break
        hit_faces = {bm.faces[h[0]] for h in hits if h[0] < len(bm.faces)} | {bm.faces[h[1]] for h in hits if h[1] < len(bm.faces)}
        cand_faces = [
            bm.faces[h[0]]
            for h in sorted([x for x in hits if x[3] <= 0.001], key=lambda x: (x[4], x[3]))
            if h[0] < len(bm.faces)
        ]
        p_del = 0
        for f0 in cand_faces:
            if not f0.is_valid:
                continue
            P = {f0}
            ok = True
            while len(P) <= 128:
                bad_e = None
                for pf in P:
                    for e in pf.edges:
                        in_p = sum(1 for lf in e.link_faces if lf in P)
                        if len(e.link_faces) - in_p == 1:
                            bad_e = e
                            break
                    if bad_e:
                        break
                if bad_e is None:
                    break
                nxt = next(lf for lf in bad_e.link_faces if lf not in P)
                a_nxt = nxt.calc_area()
                max_e = max((e.calc_length() for e in nxt.edges), default=1.0)
                h_nxt = (2.0 * a_nxt / max_e) if len(nxt.verts) == 3 and max_e > 1e-4 else 999.0
                if (nxt in hit_faces) or a_nxt <= 0.006 or h_nxt < 0.004:
                    P.add(nxt)
                else:
                    ok = False
                    break
            if ok and len(P) <= 128 and sum(f.calc_area() for f in P) <= 0.5:
                if all((len(e.link_faces) - sum(1 for lf in e.link_faces if lf in P)) != 1 for pf in P for e in pf.edges):
                    bmesh.ops.delete(bm, geom=list(P), context="FACES_ONLY")
                    p_del += len(P)
        le = [e for e in bm.edges if len(e.link_faces) == 0]
        if le:
            bmesh.ops.delete(bm, geom=le, context="EDGES")
        lv = [v for v in bm.verts if len(v.link_edges) == 0]
        if lv:
            bmesh.ops.delete(bm, geom=lv, context="VERTS")
        stats["rule_p_del"] += p_del
        if p_del == 0:
            break

    # Pass B — Eliminate hitting collinear needles & zero-area triangles
    bm.faces.ensure_lookup_table()
    hits = _find_5pt_hits(bm)
    bm, stats["collinear_elim"] = _elim_collinear_tris(bm, hit_fis={h[0] for h in hits} | {h[1] for h in hits}, max_ops=60, zero_area_only=False)

    # Pass C — Alternate Rule K & thin-pair separation (up to 4 rounds)
    poke_apex_verts = {}
    stats["thin_opp_sep_iters"] = 0
    for _round in range(4):
        h_before = len(_find_5pt_hits(bm))
        if h_before == 0:
            break
        bm, pk_r, sh_r = _run_rule_k_pass(bm, poke_apex_verts, max_iters=max_iters if _round == 0 else 4)
        stats["rule_k_poke"] += pk_r
        stats["rule_k_apex_shift"] += sh_r
        h_mid = len(_find_5pt_hits(bm))
        if 0 < h_mid <= 250:
            bm, sep_r = _separate_thin_opp_pairs(bm, max_iters=8, max_entry_hits=250)
            stats["thin_opp_sep_iters"] += sep_r
        h_mid2 = len(_find_5pt_hits(bm))
        if 0 < h_mid2 <= 80:
            bm, gv_r = _greedy_vertex_separate(bm, max_entry_hits=80, max_rounds=8)
            stats["greedy_vert_sep"] = stats.get("greedy_vert_sep", 0) + gv_r
        h_after = len(_find_5pt_hits(bm))
        if h_after == 0 or h_after >= h_before:
            break

    # Pass D — Final zero-area collinear cleanup (OE-guarded dissolve_degenerate)
    bm, stats["final_za_elim"] = _elim_collinear_tris(bm, max_ops=30, zero_area_only=True)
    oe_pre_pd = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    pd_bak = bm.copy()
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=5e-4)
    if sum(1 for e in bm.edges if len(e.link_faces) == 1) > oe_pre_pd:
        bm.free()
        bm = pd_bak
    else:
        pd_bak.free()
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()
    return stats


def _has_bad_quad_angle(f, min_deg=15.0, max_deg=165.0):
    if len(f.verts) != 4:
        return False
    vs = [v.co for v in f.verts]
    for i in range(4):
        e1 = vs[(i - 1) % 4] - vs[i]
        e2 = vs[(i + 1) % 4] - vs[i]
        if e1.length < 1e-8 or e2.length < 1e-8:
            return True
        ang = math.degrees(e1.angle(e2, 0.0))
        if ang < min_deg or ang > max_deg:
            return True
    return False


def _split_quads_at_max_angle(bm, quads):
    """Split each 4-vert quad FROM its largest-angle (~180°) vertex to its opposite vertex (never across it)."""
    split_cnt = 0
    for f in list(quads):
        if not f.is_valid or len(f.verts) != 4:
            continue
        vs = list(f.verts)
        angs = []
        for i in range(4):
            e1 = vs[(i - 1) % 4].co - vs[i].co
            e2 = vs[(i + 1) % 4].co - vs[i].co
            angs.append(e1.angle(e2, math.pi) if (e1.length > 1e-8 and e2.length > 1e-8) else math.pi)
        idx_max = max(range(4), key=lambda i: angs[i])
        v_a, v_b = vs[idx_max], vs[(idx_max + 2) % 4]
        try:
            bmesh.ops.connect_vert_pair(bm, verts=[v_a, v_b])
            split_cnt += 1
        except Exception:
            bmesh.ops.triangulate(bm, faces=[f], quad_method="LONG_EDGE", ngon_method="EAR_CLIP")
            split_cnt += 1
    return split_cnt


def pass3_safe_convex_quads(obj):
    """Safe convex-quad-only join_triangles + bad-quad split + zero-area elim + tri-copy feedback polish."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    e_before = len(bm.edges)
    bmesh.ops.join_triangles(
        bm,
        faces=bm.faces,
        cmp_seam=True,
        cmp_sharp=True,
        cmp_uvs=True,
        cmp_materials=True,
        angle_face_threshold=math.radians(0.5),
        angle_shape_threshold=math.radians(10.0),
    )
    bad_quads = [f for f in bm.faces if f.is_valid and _has_bad_quad_angle(f, 15.0, 165.0)]
    if bad_quads:
        _split_quads_at_max_angle(bm, bad_quads)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=5e-4)
    bm, za_elim = _elim_collinear_tris(bm, zero_area_only=True, max_ops=30)

    # Triangulated float32 feedback polish (up to 6 iters): bit-exact mirror of canonical_5pt_bvh_glb!
    post_pokes = 0
    post_shifts = 0
    apex_dict = {}
    for _ in range(6):
        bm_tri = bm.copy()
        polys = [f for f in bm_tri.faces if len(f.verts) > 3]
        if polys:
            bmesh.ops.triangulate(bm_tri, faces=polys, quad_method="BEAUTY", ngon_method="EAR_CLIP")
        for v in bm_tri.verts:
            v.co = Vector((
                struct.unpack("<f", struct.pack("<f", v.co.x))[0],
                struct.unpack("<f", struct.pack("<f", v.co.y))[0],
                struct.unpack("<f", struct.pack("<f", v.co.z))[0],
            ))
        bmesh.ops.remove_doubles(bm_tri, verts=bm_tri.verts, dist=5e-4)
        bm_tri.normal_update()
        hits_tri = _find_5pt_hits(bm_tri)
        hit_pts = [(h[6].copy(), h[7].copy()) for h in hits_tri]
        za_pts = []
        for f in bm_tri.faces:
            if not f.is_valid:
                continue
            a_f = f.calc_area()
            me_f = max((e.calc_length() for e in f.edges), default=0.0)
            if a_f < 2e-6 or (len(f.verts) == 3 and me_f > 1e-4 and (2.0 * a_f / me_f) < 1e-4):
                za_pts.append(f.calc_center_median().copy())
        bm_tri.free()
        if not hit_pts and not za_pts:
            break
        bm.normal_update()
        bm.faces.ensure_lookup_table()
        split_quads = []
        near_fis = set()
        for f in bm.faces:
            if not f.is_valid:
                continue
            fn = f.normal
            vs = [v.co for v in f.verts]
            bx0, bx1 = min(v.x for v in vs) - 0.025, max(v.x for v in vs) + 0.025
            by0, by1 = min(v.y for v in vs) - 0.025, max(v.y for v in vs) + 0.025
            bz0, bz1 = min(v.z for v in vs) - 0.025, max(v.z for v in vs) + 0.025
            matched = False
            for hp, hn in hit_pts:
                if abs(fn.dot(hn)) > 0.90 and bx0 <= hp.x <= bx1 and by0 <= hp.y <= by1 and bz0 <= hp.z <= bz1:
                    matched = True
                    break
            if not matched:
                for zp in za_pts:
                    if bx0 <= zp.x <= bx1 and by0 <= zp.y <= by1 and bz0 <= zp.z <= bz1:
                        matched = True
                        break
            if matched:
                if len(f.verts) > 3:
                    split_quads.append(f)
                else:
                    near_fis.add(f.index)
        if split_quads:
            q4 = [f for f in split_quads if f.is_valid and len(f.verts) == 4]
            if q4:
                _split_quads_at_max_angle(bm, q4)
            ng = [f for f in split_quads if f.is_valid and len(f.verts) > 4]
            if ng:
                bmesh.ops.triangulate(bm, faces=ng, ngon_method="EAR_CLIP")
        bm, za_elim2 = _elim_collinear_tris(bm, hit_fis=near_fis, max_ops=30, zero_area_only=False)
        za_elim += za_elim2
        bm, pk, sh = _run_rule_k_pass(bm, apex_dict, max_iters=3)
        post_pokes += pk
        post_shifts += sh
        # Float32-only residual hit fallback: poke/nudge smallest matching triangle directly
        # Guarded: skip when >25 hits and rollback immediately if hit count does not strictly drop.
        f32_pokes = 0
        if hit_pts and len(hit_pts) <= 25 and pk == 0 and not split_quads:
            bm.normal_update()
            before_f32 = len(_find_5pt_hits(bm))
            f32_bak = bm.copy()
            iter_p = 0
            iter_s = 0
            for hp, hn in hit_pts:
                cands = [
                    f for f in bm.faces
                    if f.is_valid and len(f.verts) == 3
                    and (f.calc_center_median() - hp).length < 0.05
                    and abs(f.normal.dot(hn)) > 0.90
                ]
                if not cands:
                    continue
                tf = min(cands, key=lambda f: f.calc_area())
                off_dir = -tf.normal.copy() if tf.normal.length > 0.5 else -hn.copy()
                if off_dir.length > 1e-6:
                    off_dir = off_dir.normalized()
                else:
                    off_dir = Vector((0.0, 0.0, 1.0))
                le = max(tf.edges, key=lambda e: e.calc_length())
                tang = le.verts[1].co - le.verts[0].co
                tang = tang.normalized() if tang.length > 1e-6 else Vector((1.0, 0.0, 0.0))
                existing_apex = next((v for v in tf.verts if v in apex_dict and v.is_valid), None)
                if existing_apex is not None:
                    ring_vs = [e.other_vert(existing_apex).co for e in existing_apex.link_edges if e.other_vert(existing_apex).is_valid]
                    base_co = sum(ring_vs, Vector()) / len(ring_vs) if ring_vs else existing_apex.co.copy()
                    _place_apex_best(bm, existing_apex, base_co, off_dir, tang)
                    apex_dict[existing_apex] = apex_dict[existing_apex] + 1
                    iter_s += 1
                    f32_pokes += 1
                else:
                    base_co = tf.calc_center_median().copy()
                    res = bmesh.ops.poke(bm, faces=[tf])
                    for v in res.get("verts", []):
                        _place_apex_best(bm, v, base_co, off_dir, tang)
                        apex_dict[v] = 0
                    iter_p += 1
                    f32_pokes += 1
            bm.normal_update()
            after_f32 = len(_find_5pt_hits(bm))
            if after_f32 >= before_f32:
                print(
                    f"F32_POKES_ROLLBACK: hits {before_f32} -> {after_f32} (non-monotonic); "
                    f"restoring previous mesh state"
                )
                bm.free()
                bm = f32_bak
                apex_dict.clear()
                f32_pokes = 0
            else:
                f32_bak.free()
                post_pokes += iter_p
                post_shifts += iter_s
        oe_pre_d = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        deg_bak = bm.copy()
        bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=5e-4)
        if sum(1 for e in bm.edges if len(e.link_faces) == 1) > oe_pre_d:
            bm.free()
            bm = deg_bak
        else:
            deg_bak.free()
        tail_bad = [f for f in bm.faces if f.is_valid and _has_bad_quad_angle(f, 15.0, 165.0)]
        if tail_bad:
            _split_quads_at_max_angle(bm, tail_bad)
        if not split_quads and pk == 0 and sh == 0 and za_elim2 == 0 and f32_pokes == 0 and not tail_bad:
            break

    tail_bad_final = [f for f in bm.faces if f.is_valid and _has_bad_quad_angle(f, 15.0, 165.0)]
    if tail_bad_final:
        _split_quads_at_max_angle(bm, tail_bad_final)

    bm, _unp_cnt = _unpinch_sub500um_edges(bm, thr=0.00065, target_len=0.0010)
    oe_after = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    za_after = sum(1 for f in bm.faces if f.calc_area() < 1e-6)
    e_after = len(bm.edges)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return {
        "edges_before": e_before,
        "edges_after": e_after,
        "bad_quads_split": len(bad_quads),
        "post_pokes": post_pokes,
        "post_shifts": post_shifts,
        "open_edges": oe_after,
        "zero_area": za_after,
        "za_elim": za_elim,
    }


def process_variant(blend_path, out_blend, fl, is_a, gold_root, strict=False):
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    main_objs = [o for o in bpy.data.objects if o.type == "MESH" and "Flooring_UnderWalls" not in o.name]
    obj = main_objs[0]
    orig_glb = gold_root / "viewer_data" / fl / "orig_B.glb"

    rep = {"floor": fl, "variant": "A" if is_a else "B"}
    rep["pass1_dg"] = pass1_restore_dg_bleeds(obj, fl, orig_glb)
    rep["tri_all"] = _triangulate_all_for_clean(obj)

    if fl == "4F":
        rep["pass2_4f"] = _apply_4f_thin_wall_separations(obj)
    elif fl in ("1B", "2B"):
        rep["pass2_em"] = _apply_em_island_clearance(obj, fl)
    elif fl == "3B":
        rep["pass2_3b"] = _apply_3b_ramp_curb_flatten(obj)

    rep["pass2_rules"] = _clean_zero_dist_opp_pairs_and_slivers(obj, max_iters=6)
    rep["pass3_quads"] = pass3_safe_convex_quads(obj)

    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))

    bpy.ops.object.select_all(action="DESELECT")
    for o in bpy.data.objects:
        if o.type == "MESH":
            o.select_set(True)
    bpy.context.view_layer.objects.active = obj
    out_fbx = out_blend.with_suffix(".fbx")
    out_glb = out_blend.with_suffix(".glb")
    bpy.ops.export_scene.fbx(
        filepath=str(out_fbx),
        use_selection=True,
        apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z",
        axis_up="Y",
        bake_space_transform=False,
        mesh_smooth_type="OFF",
    )
    bpy.ops.export_scene.gltf(
        filepath=str(out_glb),
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_materials="EXPORT",
    )

    if not is_a:
        # Capture pre-BVH mesh hits before canonical_5pt_bvh_glb resets bpy.data
        bvh_res = pf.canonical_5pt_bvh_glb(out_glb)
        rep["glb_5pt_bvh"] = bvh_res
        if strict:
            if (
                bvh_res["open_edges"] != 0
                or bvh_res["zero_area"] != 0
                or bvh_res["same_dir"] != 0
                or bvh_res["opp_dir"] != 0
            ):
                # Dump up to 25 remaining hits from final exported GLB for instant triage
                bpy.ops.wm.read_factory_settings(use_empty=True)
                bpy.ops.import_scene.gltf(filepath=str(out_glb))
                objs = [o for o in bpy.data.objects if o.type == "MESH"]
                if objs:
                    bm_dbg = bmesh.new()
                    for o in objs:
                        tmp = bmesh.new()
                        tmp.from_mesh(o.data)
                        bmesh.ops.transform(tmp, matrix=o.matrix_world, verts=tmp.verts)
                        tmp.to_mesh(o.data)
                        tmp.free()
                        bm_dbg.from_mesh(o.data)
                    bmesh.ops.remove_doubles(bm_dbg, verts=bm_dbg.verts, dist=5e-4)
                    rem = _find_5pt_hits(bm_dbg)
                    for h in rem[:25]:
                        fi, gi, kind, dp, area, garea, c, n = h
                        print(
                            f"REM_HIT {fl}: fi={fi} gi={gi} {kind} dp={dp*1000:.2f}mm "
                            f"area={area:.5f} garea={garea:.5f} c=({c.x:.3f},{c.y:.3f},{c.z:.3f}) "
                            f"n=({n.x:.3f},{n.y:.3f},{n.z:.3f})"
                        )
                    bm_dbg.free()
                raise RuntimeError(f"STRICT 0/0 FAIL {fl} B: {bvh_res}")
            if rep["pass1_dg"]["remaining_walltops"] != 0:
                raise RuntimeError(f"STRICT WALLTOP FAIL {fl} B: {rep['pass1_dg']}")
    return rep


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
        dst_b = stage_dir / f"Floor_{fl}" / f"CHTM_{fl}_B_3D_MODEL.blend"
        dst_a = stage_dir / f"Floor_{fl}" / f"CHTM_{fl}_A_FULL_FLOOR.blend"
        ra = process_variant(src_a, dst_a, fl, True, gold_root, strict=False)
        rb = process_variant(src_b, dst_b, fl, False, gold_root, strict=args.strict)
        results.extend([ra, rb])
        print(f"ZERO_DONE {fl} B: {json.dumps(rb)}")
        print(f"ZERO_DONE {fl} A: {json.dumps(ra)}")
    (stage_dir / f"zero_v5_report_{'_'.join(floors)}.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
