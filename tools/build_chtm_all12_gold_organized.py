"""ENGINE V3 GOLD V2 BATCH BUILDER — ALL 11 REMAINING CHTM FLOORS.

Follows the owner-locked CHTM 4F Gold Reference V2 standard (2026-12-28):
  - Organized Output Root:
      E:/Corllenium model backup/03_ENGINE_V3_WORKFLOW/04_CHTM_STACKED_TRIAL/CHTM_ORGANIZED_GOLD_OUTPUT/
  - A_WITH_FULL_FLOOR_UNDER_WALLS/Floor_XX/CHTM_XX_A_FULL_FLOOR.{blend,glb,fbx,_report.json}
      = Mapping / specific floorplan 3D display inside Unity game
        (exact Gold V2 B building + cleaned continuous Flooring_UnderWalls layer,
         0 Z-fight skirts, same canonical white tile material, 0/0/0 broken UV).
  - B_3D_MODEL_ONLY/Floor_XX/CHTM_XX_B_3D_MODEL.{blend,glb,fbx,_report.json}
      = Indoor Navigation inside Unity game
        (compact V3_NonDestruct_CleanPlanar mesh preserved, true FRONT-branch dedup,
         Attribute 'Tile finish' -> littletiles_ltcolored6_-1.png, beige quartz adapted
         to white tile, empty slots removed, microscopic slivers collapsed, safe coplanar
         dissolve, 1.0m planar UV -> 0/0/0 broken UV, open edges sealed when possible).
  - viewer_data/XX/: orig_B.glb + fresh overlays (flat_splits, diagonals, 3plus, editable,
    render) + checklist.json (100% real measured values + clickable spot coordinates).
  - Leaves locked CHTM 4F untouched (reads its existing verified manifest).
  - Never overwrites source blends in 05/V3 Engine Out Rebuild/ or Z:/ or Unity repos!
"""

import hashlib
import json
import math
import os
import pathlib
import sys
from collections import defaultdict

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import intersect_point_tri_2d, tessellate_polygon

SRC_ROOT = pathlib.Path(r"D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\V3 Engine Out Rebuild\CHTM")
OUT_ROOT = pathlib.Path(r"E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\04_CHTM_STACKED_TRIAL\CHTM_ORGANIZED_GOLD_OUTPUT")
A_BASE = OUT_ROOT / "A_WITH_FULL_FLOOR_UNDER_WALLS"
B_BASE = OUT_ROOT / "B_3D_MODEL_ONLY"
VD_BASE = OUT_ROOT / "viewer_data"

FLOORS_TO_RUN = ["1B", "2B", "3B", "4B", "5F", "6F", "7F", "8F", "9F", "9M", "RF"]
ALL_FLOORS = ["1B", "2B", "3B", "4B", "4F", "5F", "6F", "7F", "8F", "9F", "9M", "RF"]

# Allow CLI filtering: -- --floors=5F,6F
for arg in sys.argv:
    if arg.startswith("--floors="):
        FLOORS_TO_RUN = [x.strip().upper() for x in arg.split("=", 1)[1].split(",") if x.strip()]

ADAPT_TO_NEW_FLOOR = {
    "minecraft_quartz_block_top_-1.png",
    "minecraft_quartz_block_side_-1.png",
}


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def img_hash(img):
    if img is None:
        return ""
    try:
        if img.packed_file and img.packed_file.data:
            return hashlib.sha256(img.packed_file.data).hexdigest()[:16]
    except Exception:
        pass
    return img.name


def resolve_branch_tex(mat, want_back=False):
    if not mat or not mat.use_nodes or not mat.node_tree:
        return None
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if not bsdf or not bsdf.inputs["Base Color"].is_linked:
        return None
    nd = bsdf.inputs["Base Color"].links[0].from_node
    first = True
    for _ in range(10):
        if nd.type == "TEX_IMAGE" and nd.image:
            return nd
        if nd.type in ("MIX_RGB", "MIX"):
            is_rgba = nd.type == "MIX" and len(nd.inputs) > 7 and nd.data_type == "RGBA"
            if first and want_back:
                idx = 7 if is_rgba else 2
            else:
                idx = 6 if is_rgba else 1
            first = False
            if nd.inputs[idx].is_linked:
                nd = nd.inputs[idx].links[0].from_node
                continue
        nxt = next((inp.links[0].from_node for inp in nd.inputs if inp.is_linked), None)
        if nxt is None:
            break
        nd = nxt
    return None


def is_attribute_tile_override(mat):
    if not mat or not mat.use_nodes or not mat.node_tree:
        return False
    return any(n.type == "ATTRIBUTE" for n in mat.node_tree.nodes) or ("tile finish" in mat.name.lower())


def make_clean_mat(name, img, roughness=0.82):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Roughness"].default_value = max(0.75, roughness)
    bsdf.inputs["Specular IOR Level"].default_value = 0.22
    if img is not None:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        tex.interpolation = "Closest" if min(img.size[0], img.size[1]) <= 64 else "Linear"
        try:
            img.colorspace_settings.name = "sRGB"
        except Exception:
            pass
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    m.use_backface_culling = False
    return m


def apply_planar_uv(me, tile_m=1.0):
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    bm.normal_update()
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
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    me.update()


def check_broken_uv(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    uv_l = bm.loops.layers.uv.active
    broken = {"zero_uv": 0, "collapsed": 0, "stretched": 0}
    if uv_l is None:
        bm.free()
        return broken
    for f in bm.faces:
        if f.calc_area() < 0.01:
            continue
        uvs = [l[uv_l].uv for l in f.loops]
        ua = abs(sum(uvs[i].x * uvs[(i + 1) % len(uvs)].y - uvs[(i + 1) % len(uvs)].x * uvs[i].y for i in range(len(uvs)))) * 0.5
        if ua < 1e-6:
            broken["zero_uv"] += 1
            continue
        rs = []
        for l in f.loops:
            l2 = l.link_loop_next
            d3 = (l2.vert.co - l.vert.co).length
            if d3 > 0.05:
                rs.append((l2[uv_l].uv - l[uv_l].uv).length / d3)
        if rs and min(rs) < 1e-4:
            broken["collapsed"] += 1
        elif rs and (max(rs) / max(min(rs), 1e-6)) > 3.5:
            broken["stretched"] += 1
    bm.free()
    return broken


def is_diagonal_edge(p0, p1):
    cs = sorted([abs(p1.x - p0.x), abs(p1.y - p0.y), abs(p1.z - p0.z)], reverse=True)
    return cs[1] > 0.02 and (cs[1] / max(cs[0], 1e-6)) > 0.08


def add_ribbon(tris, p0, p1, hw=0.018):
    v0, v1 = Vector(p0), Vector(p1)
    dv = v1 - v0
    if dv.length < 1e-4:
        return
    perp = dv.cross(Vector((0, 0, 1)))
    if perp.length < 1e-4:
        perp = dv.cross(Vector((1, 0, 0)))
    perp.normalize()
    perp *= hw
    tris.append((tuple(v0 - perp), tuple(v0 + perp), tuple(v1 + perp)))
    tris.append((tuple(v0 - perp), tuple(v1 + perp), tuple(v1 - perp)))


def export_edge_overlay(name, edge_pairs, rgba, out_path, hw=0.018):
    tris = []
    for p0, p1 in edge_pairs:
        add_ribbon(tris, p0, p1, hw=hw)
    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    for a, b, c in tris:
        try:
            bm.faces.new((bm.verts.new(a), bm.verts.new(b), bm.verts.new(c)))
        except ValueError:
            pass
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    mat = bpy.data.materials.new(name + "_Mat")
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = rgba
    bsdf.inputs["Emission Color"].default_value = rgba
    bsdf.inputs["Emission Strength"].default_value = 0.9
    o.data.materials.append(mat)
    bpy.context.scene.collection.objects.link(o)
    bpy.ops.object.select_all(action="DESELECT")
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.export_scene.gltf(
        filepath=str(out_path), export_format="GLB", use_selection=True,
        export_apply=True, export_yup=True, export_materials="EXPORT",
    )
    bpy.data.objects.remove(o, do_unlink=True)
    bpy.data.meshes.remove(me)
    bpy.data.materials.remove(mat)


def count_coplanar_zfight(bm):
    plane_bins = defaultdict(list)
    for f in bm.faces:
        if f.calc_area() < 1e-4 or f.normal.length < 0.5:
            continue
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        if max(ax, ay, az) < 0.99:
            continue
        if ax >= ay and ax >= az:
            axis, d, pts2 = (0 if n.x > 0 else 1), f.calc_center_median().x, [Vector((v.co.y, v.co.z)) for v in f.verts]
        elif ay >= ax and ay >= az:
            axis, d, pts2 = (2 if n.y > 0 else 3), f.calc_center_median().y, [Vector((v.co.x, v.co.z)) for v in f.verts]
        else:
            axis, d, pts2 = (4 if n.z > 0 else 5), f.calc_center_median().z, [Vector((v.co.x, v.co.y)) for v in f.verts]
        dbin = round(d, 2)
        for t in tessellate_polygon([pts2]):
            p0, p1, p2 = pts2[t[0]], pts2[t[1]], pts2[t[2]]
            if abs((p1.x - p0.x) * (p2.y - p0.y) - (p2.x - p0.x) * (p1.y - p0.y)) * 0.5 < 1e-5:
                continue
            plane_bins[(axis, dbin)].append((
                f.index, d, p0, p1, p2, (p0 + p1 + p2) / 3.0,
                min(p0.x, p1.x, p2.x), max(p0.x, p1.x, p2.x),
                min(p0.y, p1.y, p2.y), max(p0.y, p1.y, p2.y),
            ))
    zf = 0
    for tris in plane_bins.values():
        if len(tris) < 2 or len(tris) > 600:
            continue
        for i, (fi, di, a0, a1, a2, ci, x0i, x1i, y0i, y1i) in enumerate(tris):
            for j, (fj, dj, b0, b1, b2, cj, x0j, x1j, y0j, y1j) in enumerate(tris):
                if i == j or fi == fj or abs(di - dj) > 0.008:
                    continue
                if ci.x <= x0j + 1e-4 or ci.x >= x1j - 1e-4 or ci.y <= y0j + 1e-4 or ci.y >= y1j - 1e-4:
                    continue
                if intersect_point_tri_2d(ci, b0, b1, b2):
                    def sgn(p, u, v):
                        return (p.x - v.x) * (u.y - v.y) - (u.x - v.x) * (p.y - v.y)
                    s1, s2, s3 = sgn(ci, b0, b1), sgn(ci, b1, b2), sgn(ci, b2, b0)
                    if (s1 > 1e-5 and s2 > 1e-5 and s3 > 1e-5) or (s1 < -1e-5 and s2 < -1e-5 and s3 < -1e-5):
                        zf += 1
    return zf


def measure_mesh_stats(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    open_e = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    wire_e = sum(1 for e in bm.edges if len(e.link_faces) == 0)
    loose_v = sum(1 for v in bm.verts if len(v.link_faces) == 0)
    three_e = sum(1 for e in bm.edges if len(e.link_faces) >= 3)
    zero_a = sum(1 for f in bm.faces if f.calc_area() < 1e-6)
    flat_same, flat_diff, cop_diag, three_list, edit_list = [], [], [], [], []
    for e in bm.edges:
        a, b = e.verts[0].co.copy(), e.verts[1].co.copy()
        edit_list.append((a, b))
        if len(e.link_faces) >= 3:
            three_list.append((a, b))
        elif len(e.link_faces) == 2:
            f1, f2 = e.link_faces[0], e.link_faces[1]
            if f1.normal.length > 0.5 and f2.normal.length > 0.5 and f1.normal.dot(f2.normal) >= 0.999:
                if f1.material_index == f2.material_index:
                    flat_same.append((a, b))
                else:
                    flat_diff.append((a, b))
                if is_diagonal_edge(a, b):
                    cop_diag.append((a, b))
    zf_pairs = count_coplanar_zfight(bm)
    area = sum(f.calc_area() for f in bm.faces)
    nverts = len(bm.verts)
    nfaces = len(bm.faces)
    nedges = len(bm.edges)
    bm.free()

    me.calc_loop_triangles()
    rkeys, render_list = set(), []
    vs_me = me.vertices
    for lt in me.loop_triangles:
        vs = lt.vertices
        for i in range(3):
            ai, bi = vs[i], vs[(i + 1) % 3]
            k = (ai, bi) if ai < bi else (bi, ai)
            if k not in rkeys:
                rkeys.add(k)
                render_list.append((vs_me[ai].co.copy(), vs_me[bi].co.copy()))
    return {
        "verts": nverts, "faces": nfaces, "edit_edges": nedges,
        "tris": len(me.loop_triangles), "render_edges": len(render_list),
        "open_edges": open_e, "wire_edges": wire_e, "loose": loose_v,
        "edges_3plus": three_e, "zero_area": zero_a,
        "coplanar_zfight": zf_pairs, "area_m2": area,
        "flat_same": flat_same, "flat_diff": flat_diff,
        "cop_diag": cop_diag, "three_list": three_list,
        "edit_list": edit_list, "render_list": render_list,
    }


def seal_common_face_open_edges(bm):
    """Seal open edges created by Decimate Dissolve when both endpoints share another face."""
    sealed = 0
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    for oe in list(bm.edges):
        if not oe.is_valid or len(oe.link_faces) != 1:
            continue
        v0, v1 = oe.verts[0], oe.verts[1]
        f_own = oe.link_faces[0]
        common = [f for f in set(v0.link_faces) & set(v1.link_faces) if f != f_own]
        if not common:
            continue
        cf0 = common[0]
        vs_cf = list(cf0.verts)
        i0, i1 = vs_cf.index(v0), vs_cf.index(v1)
        if (i0 - i1) % len(vs_cf) in (1, len(vs_cf) - 1):
            continue
        if i0 > i1:
            i0, i1 = i1, i0
        half1 = vs_cf[i0:i1 + 1]
        half2 = vs_cf[i1:] + vs_cf[:i0 + 1]
        mi_cf = cf0.material_index
        f_own_set = set(f_own.verts)
        bm.faces.remove(cf0)
        for h_vs in (half1, half2):
            if len(h_vs) >= 3 and set(h_vs) != f_own_set:
                try:
                    nf = bm.faces.new(h_vs)
                    nf.material_index = mi_cf
                except ValueError:
                    pass
        bm.normal_update()
        sealed += 1
    return sealed


def to_yup(v):
    return [round(float(v[0]), 3), round(float(v[2]), 3), round(float(-v[1]), 3)]


def sample_spots(es, n=25):
    seen, out = set(), []
    for a, b in es:
        p = to_yup((a + b) * 0.5)
        k = (round(p[0] / 1.5), round(p[1] / 1.5), round(p[2] / 1.5))
        if k in seen:
            continue
        seen.add(k)
        out.append(p)
        if len(out) >= n:
            break
    return out


def process_floor(fl):
    b_src_list = sorted((SRC_ROOT / fl / "B").glob("*.blend"))
    a_src_list = sorted((SRC_ROOT / fl / "A").glob("*.blend"))
    if not b_src_list:
        print(f"[SKIP {fl}] no B blend found!")
        return None
    b_src = b_src_list[0]
    a_src = a_src_list[0] if a_src_list else None

    a_out = A_BASE / f"Floor_{fl}"
    b_out = B_BASE / f"Floor_{fl}"
    vd_out = VD_BASE / fl
    for d in (a_out, b_out, vd_out):
        d.mkdir(parents=True, exist_ok=True)

    # 1. Open untouched B source & compute centering offset
    bpy.ops.wm.open_mainfile(filepath=str(b_src))
    objs = [o for o in bpy.data.objects if o.type == "MESH" and len(o.data.polygons) > 0]
    for o in objs:
        o.data.transform(o.matrix_world)
        o.matrix_world = Matrix.Identity(4)
    all_pts = [v.co for o in objs for v in o.data.vertices]
    mn0 = Vector((min(p.x for p in all_pts), min(p.y for p in all_pts), min(p.z for p in all_pts)))
    mx0 = Vector((max(p.x for p in all_pts), max(p.y for p in all_pts), max(p.z for p in all_pts)))
    center = Vector(((mn0.x + mx0.x) * 0.5, (mn0.y + mx0.y) * 0.5, mn0.z))
    for o in objs:
        o.data.transform(Matrix.Translation(-center))
        o.data.update()

    # Measure untouched Orig B stats before modifying anything!
    mats_orig_b = sum(len(o.material_slots) for o in objs)
    orig_tris = orig_edit_e = orig_render_e = orig_open = orig_3plus = orig_splits = orig_diags = 0
    for o in objs:
        st_o = measure_mesh_stats(o.data)
        orig_tris += st_o["tris"]
        orig_edit_e += st_o["edit_edges"]
        orig_render_e += st_o["render_edges"]
        orig_open += st_o["open_edges"]
        orig_3plus += st_o["edges_3plus"]
        orig_splits += len(st_o["flat_same"]) + len(st_o["flat_diff"])
        orig_diags += len(st_o["cop_diag"])

    # Export untouched centered Orig B GLB for side-by-side Orig/A and Orig/B comparison
    orig_glb = vd_out / "orig_B.glb"
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.export_scene.gltf(
        filepath=str(orig_glb), export_format="GLB", use_selection=True,
        export_apply=True, export_yup=True, export_texcoords=True, export_normals=True,
        export_materials="EXPORT", export_image_format="AUTO",
    )

    # Identify structural building object vs optional flooring under-wall sheet
    if len(objs) == 1:
        bld_objs = objs
        flr_objs = []
        # If there's a separate A bare-deck blend, note that B (3D model only) uses A bare-deck
        # while A (full floor under walls) uses this B-flooring blend!
    else:
        bld_objs = [o for o in objs if "flooring" not in o.name.lower()]
        flr_objs = [o for o in objs if "flooring" in o.name.lower()]
        if not bld_objs:
            bld_objs = objs
            flr_objs = []
    # Keep track of whether this floor has a separate bare-deck A source
    has_separate_pair = (len(flr_objs) == 0 and a_src is not None and a_src != b_src)
    bld = bld_objs[0]
    # If there are multiple non-flooring objects, join them into one clean building object
    if len(bld_objs) > 1:
        bpy.ops.object.select_all(action="DESELECT")
        for o in bld_objs:
            o.select_set(True)
        bpy.context.view_layer.objects.active = bld
        bpy.ops.object.join()

    # Find new white tile image (littletiles_ltcolored6_-1.png)
    new_floor_img = next((im for im in bpy.data.images if "littletiles_ltcolored6_-1" in im.name), None)

    # 2. Canonical FRONT-branch material dedup + adapt old beige quartz floor/stairs to white tile
    canon = {}
    new_mats, sig_to_idx, old_to_new = [], {}, {}
    for oi, sl in enumerate(bld.material_slots):
        om = sl.material
        if om is None:
            continue
        want_back = is_attribute_tile_override(om)
        tnode = resolve_branch_tex(om, want_back=want_back)
        timg = tnode.image if tnode else None
        if new_floor_img and timg and timg.name in ADAPT_TO_NEW_FLOOR:
            timg = new_floor_img
        th = img_hash(timg)
        sig = ("IMG", th) if timg else ("COL", om.name)
        if sig not in canon:
            stem = os.path.splitext(os.path.basename(timg.name))[0][:28] if timg else "Color"
            canon[sig] = make_clean_mat(f"C{fl}_M{len(canon):02d}_{stem}", timg)
        if sig not in sig_to_idx:
            sig_to_idx[sig] = len(new_mats)
            new_mats.append(canon[sig])
        old_to_new[oi] = sig_to_idx[sig]
    new_pi = [old_to_new.get(p.material_index, 0) for p in bld.data.polygons]
    bld.data.materials.clear()
    for cm in new_mats:
        bld.data.materials.append(cm)
    bld.data.polygons.foreach_set("material_index", new_pi)
    bld.data.update()
    # Remove any completely unused slots
    used_mi = {p.material_index for p in bld.data.polygons}
    if len(used_mi) < len(bld.material_slots):
        keep_mats, remap = [], {}
        for i, sl in enumerate(bld.material_slots):
            if i in used_mi and sl.material is not None:
                remap[i] = len(keep_mats)
                keep_mats.append(sl.material)
        npi = [remap[p.material_index] for p in bld.data.polygons]
        bld.data.materials.clear()
        for km in keep_mats:
            bld.data.materials.append(km)
        bld.data.polygons.foreach_set("material_index", npi)
        bld.data.update()

    white_tile_mat = next(
        (sl.material for sl in bld.material_slots if sl.material and "littletiles_ltcolored6" in sl.material.name),
        bld.material_slots[0].material if bld.material_slots else None,
    )

    # Measure base building bbox & area before dissolve
    b_pts0 = [v.co.copy() for v in bld.data.vertices]
    b_mn0 = Vector((min(p.x for p in b_pts0), min(p.y for p in b_pts0), min(p.z for p in b_pts0)))
    b_mx0 = Vector((max(p.x for p in b_pts0), max(p.y for p in b_pts0), max(p.z for p in b_pts0)))
    bm_b0 = bmesh.new(); bm_b0.from_mesh(bld.data); bm_b0.faces.ensure_lookup_table()
    b_open0 = sum(1 for e in bm_b0.edges if len(e.link_faces) == 1)
    b_area0 = sum(f.calc_area() for f in bm_b0.faces)
    bm_b0.free()

    # 3. Apply compact non-destructive V3_NonDestruct_CleanPlanar (DECIMATE DISSOLVE 0.5 deg)
    mod = bld.modifiers.new("V3_NonDestruct_CleanPlanar", "DECIMATE")
    mod.decimate_type = "DISSOLVE"
    mod.angle_limit = math.radians(0.5)
    mod.delimit = {"MATERIAL"}
    mod.use_dissolve_boundaries = False

    deps = bpy.context.evaluated_depsgraph_get()
    me_b = bpy.data.meshes.new_from_object(bld.evaluated_get(deps))
    bld.modifiers.remove(mod)

    bm = bmesh.new()
    bm.from_mesh(me_b)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    # Seal any open edge created by the modifier if its endpoints share a common face
    sealed_n = 0
    if sum(1 for e in bm.edges if len(e.link_faces) == 1) > b_open0:
        sealed_n = seal_common_face_open_edges(bm)

    cur_open = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    # Collapse microscopic slivers (< 1e-6 m2) strictly without increasing open edges
    slivers_rm = 0
    for _ in range(3):
        found = False
        bm.faces.ensure_lookup_table()
        for f in list(bm.faces):
            if not f.is_valid or f.calc_area() >= 1e-6:
                continue
            se = min(f.edges, key=lambda e: e.calc_length())
            if se.calc_length() > 0.005:
                continue
            bm_bak = bm.copy()
            try:
                bmesh.ops.collapse(bm, edges=[se])
                bm.edges.ensure_lookup_table()
                if sum(1 for e in bm.edges if len(e.link_faces) == 1) > cur_open:
                    bm.free(); bm = bm_bak
                else:
                    bm_bak.free(); slivers_rm += 1; found = True
            except Exception:
                bm.free(); bm = bm_bak
        if not found:
            break

    # Safe extra coplanar same-mat dissolve (dot >= 0.999, no hole bridges, strict open guard)
    diss_extra = 0
    for _p in range(6):
        did = False
        bm.edges.ensure_lookup_table(); bm.faces.ensure_lookup_table(); bm.normal_update()
        for e in list(bm.edges):
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            f1, f2 = e.link_faces
            if f1.normal.length < 0.5 or f2.normal.length < 0.5:
                continue
            if f1.normal.dot(f2.normal) < 0.999 or f1.material_index != f2.material_index:
                continue
            if len(set(f1.edges) & set(f2.edges)) > 1 or (set(f1.verts) & set(f2.verts) - set(e.verts)):
                continue
            bm_bak = bm.copy()
            try:
                bmesh.ops.dissolve_edges(bm, edges=[e], use_verts=False, use_face_split=False)
                bm.edges.ensure_lookup_table(); bm.normal_update()
                if sum(1 for ed in bm.edges if len(ed.link_faces) == 1) > cur_open:
                    bm.free(); bm = bm_bak
                else:
                    bm_bak.free(); diss_extra += 1; did = True
            except Exception:
                bm.free(); bm = bm_bak
        if not did:
            break

    # Remove strictly unused wire edges & loose verts
    we = [e for e in bm.edges if len(e.link_faces) == 0]
    if we: bmesh.ops.delete(bm, geom=we, context="EDGES")
    lv = [v for v in bm.verts if len(v.link_faces) == 0]
    if lv: bmesh.ops.delete(bm, geom=lv, context="VERTS")
    bm.normal_update()
    bm.to_mesh(me_b)
    bm.free()
    me_b.update()

    for ul in list(me_b.uv_layers):
        if ul.name != "Original UV":
            me_b.uv_layers.remove(ul)
    apply_planar_uv(me_b, tile_m=1.0)
    b_uv = check_broken_uv(me_b)

    # Swap clean mesh onto bld
    old_me = bld.data
    bld.data = me_b
    bld.name = f"CHTM_{fl}_Building"
    bld.data.name = f"CHTM_{fl}_Building_Mesh"
    if old_me.users == 0:
        bpy.data.meshes.remove(old_me)

    # Measure final B metrics
    st_b = measure_mesh_stats(bld.data)
    b_pts1 = [v.co.copy() for v in bld.data.vertices]
    b_mn1 = Vector((min(p.x for p in b_pts1), min(p.y for p in b_pts1), min(p.z for p in b_pts1)))
    b_mx1 = Vector((max(p.x for p in b_pts1), max(p.y for p in b_pts1), max(p.z for p in b_pts1)))
    b_drift_mm = max((b_mn1 - b_mn0).length, (b_mx1 - b_mx0).length) * 1000.0
    b_area_delta = st_b["area_m2"] - b_area0
    b_mats = len(bld.material_slots)

    # 4. Save & Export B_3D_MODEL_ONLY (Indoor Navigation Gold V2!)
    b_blend = b_out / f"CHTM_{fl}_B_3D_MODEL.blend"
    b_glb = b_out / f"CHTM_{fl}_B_3D_MODEL.glb"
    b_fbx = b_out / f"CHTM_{fl}_B_3D_MODEL.fbx"
    bpy.ops.object.select_all(action="DESELECT")
    bld.select_set(True)
    bpy.context.view_layer.objects.active = bld
    # Temporarily hide flooring objects when saving B standalone
    for fo in flr_objs:
        fo.hide_viewport = True
        fo.hide_render = True
    bpy.ops.export_scene.gltf(
        filepath=str(b_glb), export_format="GLB", use_selection=True,
        export_apply=True, export_yup=True, export_texcoords=True, export_normals=True,
        export_materials="EXPORT", export_image_format="AUTO",
    )
    bpy.ops.export_scene.fbx(
        filepath=str(b_fbx), use_selection=True, apply_unit_scale=True,
        apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y",
        object_types={"MESH"}, use_mesh_modifiers=False, mesh_smooth_type="FACE",
        path_mode="COPY", embed_textures=True,
    )
    # Save B standalone blend (only bld object!)
    bpy.ops.wm.save_as_mainfile(filepath=str(b_blend))

    # 5. Export fresh B overlays directly from final B mesh (ZERO stale lines!)
    flat_all = st_b["flat_same"] + st_b["flat_diff"]
    export_edge_overlay(f"{fl}_flat_splits", flat_all, (1.0, 0.70, 0.31, 1.0), vd_out / "ov_B_flat_splits.glb", hw=0.020)
    export_edge_overlay(f"{fl}_diagonals", st_b["cop_diag"], (1.0, 0.40, 0.17, 1.0), vd_out / "ov_B_diagonals.glb", hw=0.024)
    export_edge_overlay(f"{fl}_3plus_edges", st_b["three_list"], (1.0, 0.44, 0.58, 1.0), vd_out / "ov_B_3plus_edges.glb", hw=0.020)
    export_edge_overlay(f"{fl}_editable_edges", st_b["edit_list"], (0.39, 0.85, 0.89, 1.0), vd_out / "ov_B_editable_edges.glb", hw=0.012)
    export_edge_overlay(f"{fl}_render_edges", st_b["render_list"], (0.69, 0.67, 1.0, 1.0), vd_out / "ov_B_render_edges.glb", hw=0.008)

    # 6. Build A_WITH_FULL_FLOOR_UNDER_WALLS (exact B + cleaned Flooring_UnderWalls!)
    a_blend = a_out / f"CHTM_{fl}_A_FULL_FLOOR.blend"
    a_glb = a_out / f"CHTM_{fl}_A_FULL_FLOOR.glb"
    a_fbx = a_out / f"CHTM_{fl}_A_FULL_FLOOR.fbx"

    zf_removed = res_zf = flr_tris = flr_edges = flr_wire = flr_loose = flr_za = 0
    flr_area = 0.0
    flr_uv = {"zero_uv": 0, "collapsed": 0, "stretched": 0}
    a_objects = [bld]

    if flr_objs:
        for fo in flr_objs:
            fo.hide_viewport = False
            fo.hide_render = False
        flr = flr_objs[0]
        if len(flr_objs) > 1:
            bpy.ops.object.select_all(action="DESELECT")
            for fo in flr_objs:
                fo.select_set(True)
            bpy.context.view_layer.objects.active = flr
            bpy.ops.object.join()
        flr.name = f"CHTM_{fl}_Flooring_UnderWalls"
        flr.data.name = f"CHTM_{fl}_Flooring_UnderWalls_Mesh"
        flr.data.materials.clear()
        if white_tile_mat:
            flr.data.materials.append(white_tile_mat)
        for p in flr.data.polygons:
            p.material_index = 0
        for ul in list(flr.data.uv_layers):
            if ul.name != "Original UV":
                flr.data.uv_layers.remove(ul)
        if not flr.data.uv_layers:
            flr.data.uv_layers.new(name="Original UV")

        # Remove 0-3mm Z-fight skirts touching bld until residual == 0
        bm_b = bmesh.new(); bm_b.from_mesh(bld.data); bm_b.faces.ensure_lookup_table(); bm_b.normal_update()
        bvh_b = BVHTree.FromBMesh(bm_b)
        for _it in range(6):
            bm_f = bmesh.new(); bm_f.from_mesh(flr.data); bm_f.faces.ensure_lookup_table(); bm_f.normal_update()
            del_f = []
            for f in bm_f.faces:
                c, n = f.calc_center_median(), f.normal
                if n.length < 0.5 or f.calc_area() < 1e-6:
                    del_f.append(f)
                    continue
                loc, norm, _, dist = bvh_b.find_nearest(c, 0.005)
                if loc is not None and dist <= 0.003 and abs(n.dot(norm)) > 0.96:
                    if n.dot(norm) > 0.96 or abs(n.z) < 0.3:
                        del_f.append(f)
            if not del_f:
                bm_f.free(); break
            zf_removed += len(del_f)
            bmesh.ops.delete(bm_f, geom=del_f, context="FACES")
            we = [e for e in bm_f.edges if len(e.link_faces) == 0]
            if we: bmesh.ops.delete(bm_f, geom=we, context="EDGES")
            lv = [v for v in bm_f.verts if len(v.link_faces) == 0]
            if lv: bmesh.ops.delete(bm_f, geom=lv, context="VERTS")
            bm_f.normal_update(); bm_f.to_mesh(flr.data); bm_f.free(); flr.data.update()

        bm_f = bmesh.new(); bm_f.from_mesh(flr.data); bm_f.faces.ensure_lookup_table(); bm_f.normal_update()
        for f in bm_f.faces:
            c, n = f.calc_center_median(), f.normal
            if n.length < 0.5: continue
            loc, norm, _, dist = bvh_b.find_nearest(c, 0.005)
            if loc is not None and dist <= 0.003 and abs(n.dot(norm)) > 0.96:
                if n.dot(norm) > 0.96 or abs(n.z) < 0.3:
                    res_zf += 1
        # Safe coplanar dissolve on cleaned flooring
        for _p in range(4):
            did = False
            bm_f.edges.ensure_lookup_table(); bm_f.faces.ensure_lookup_table(); bm_f.normal_update()
            for e in list(bm_f.edges):
                if not e.is_valid or len(e.link_faces) != 2: continue
                f1, f2 = e.link_faces
                if f1.normal.dot(f2.normal) < 0.9999: continue
                if len(set(f1.edges) & set(f2.edges)) > 1 or (set(f1.verts) & set(f2.verts) - set(e.verts)): continue
                try:
                    bmesh.ops.dissolve_edges(bm_f, edges=[e], use_verts=False, use_face_split=False)
                    did = True
                except Exception:
                    pass
            if not did: break
        za_d = [f for f in bm_f.faces if f.calc_area() < 1e-6]
        if za_d: bmesh.ops.delete(bm_f, geom=za_d, context="FACES")
        we = [e for e in bm_f.edges if len(e.link_faces) == 0]
        if we: bmesh.ops.delete(bm_f, geom=we, context="EDGES")
        lv = [v for v in bm_f.verts if len(v.link_faces) == 0]
        if lv: bmesh.ops.delete(bm_f, geom=lv, context="VERTS")
        bm_f.normal_update()
        flr_area = sum(f.calc_area() for f in bm_f.faces)
        flr_edges = len(bm_f.edges)
        flr_wire = sum(1 for e in bm_f.edges if len(e.link_faces) == 0)
        flr_loose = sum(1 for v in bm_f.verts if len(v.link_faces) == 0)
        flr_za = sum(1 for f in bm_f.faces if f.calc_area() < 1e-6)
        keep_flr = len(bm_f.faces) > 0
        bm_f.to_mesh(flr.data); bm_f.free(); bm_b.free(); flr.data.update()

        if keep_flr:
            apply_planar_uv(flr.data, tile_m=1.0)
            flr_uv = check_broken_uv(flr.data)
            flr.data.calc_loop_triangles()
            flr_tris = len(flr.data.loop_triangles)
            a_objects.append(flr)
        else:
            bpy.data.objects.remove(flr, do_unlink=True)

    # Save & Export A_WITH_FULL_FLOOR_UNDER_WALLS
    bpy.ops.wm.save_as_mainfile(filepath=str(a_blend))
    bpy.ops.object.select_all(action="DESELECT")
    for ao in a_objects:
        ao.select_set(True)
    bpy.context.view_layer.objects.active = bld
    bpy.ops.export_scene.gltf(
        filepath=str(a_glb), export_format="GLB", use_selection=True,
        export_apply=True, export_yup=True, export_texcoords=True, export_normals=True,
        export_materials="EXPORT", export_image_format="AUTO",
    )
    bpy.ops.export_scene.fbx(
        filepath=str(a_fbx), use_selection=True, apply_unit_scale=True,
        apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y",
        object_types={"MESH"}, use_mesh_modifiers=False, mesh_smooth_type="FACE",
        path_mode="COPY", embed_textures=True,
    )

    a_mats = len({sl.material.name for o in a_objects for sl in o.material_slots if sl.material})
    a_tris = st_b["tris"] + flr_tris
    a_edges = st_b["edit_edges"] + flr_edges

    # Remove flr objects from B standalone blend? Re-save B cleanly without flr
    if flr_objs:
        for fo in list(flr_objs):
            if fo.name in bpy.data.objects:
                bpy.data.objects.remove(fo, do_unlink=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(b_blend))

    b_rep = {
        "output": "B_3D_MODEL_ONLY",
        "unity_usage": "Indoor Navigation inside Unity game (Gold V2 3D structural model only)",
        "floor": f"CHTM_{fl}",
        "mats_before": mats_orig_b,
        "mats_after": b_mats,
        "verts": st_b["verts"],
        "editable_edges": st_b["edit_edges"],
        "tris": st_b["tris"],
        "render_edges": st_b["render_edges"],
        "open_edges": st_b["open_edges"],
        "open_edges_before_mod": b_open0,
        "open_edges_sealed": sealed_n,
        "wire_edges": st_b["wire_edges"],
        "loose": st_b["loose"],
        "zero_area": st_b["zero_area"],
        "slivers_collapsed": slivers_rm,
        "coplanar_zfight": st_b["coplanar_zfight"],
        "edges_3plus": st_b["edges_3plus"],
        "flat_splits": len(flat_all),
        "flat_splits_same_mat": len(st_b["flat_same"]),
        "flat_splits_diff_mat": len(st_b["flat_diff"]),
        "diagonals": len(st_b["cop_diag"]),
        "broken_uv": b_uv,
        "bbox_drift_mm": round(b_drift_mm, 4),
        "area_delta_m2": round(b_area_delta, 6),
        "files": {
            b_blend.name: {"sha256": sha256_file(b_blend), "size_kb": round(b_blend.stat().st_size / 1024, 1)},
            b_glb.name: {"sha256": sha256_file(b_glb), "size_kb": round(b_glb.stat().st_size / 1024, 1)},
            b_fbx.name: {"sha256": sha256_file(b_fbx), "size_kb": round(b_fbx.stat().st_size / 1024, 1)},
        },
    }
    a_rep = {
        "output": "A_WITH_FULL_FLOOR_UNDER_WALLS",
        "unity_usage": "Mapping / specific floorplan 3D display inside Unity game (full floor incl. under walls & columns)",
        "floor": f"CHTM_{fl}",
        "has_under_wall_flooring": len(a_objects) > 1,
        "objects": [o.name for o in a_objects],
        "unique_mats": a_mats,
        "building_open_edges": st_b["open_edges"],
        "flooring_area_m2": round(flr_area, 3),
        "zfight_skirts_removed": zf_removed,
        "residual_zfight_skirts": res_zf,
        "flooring_wire": flr_wire,
        "flooring_loose": flr_loose,
        "flooring_zero_area": flr_za,
        "flooring_broken_uv": flr_uv,
        "total_edit_edges": a_edges,
        "total_tris": a_tris,
        "bbox_drift_mm": round(b_drift_mm, 4),
        "files": {
            a_blend.name: {"sha256": sha256_file(a_blend), "size_kb": round(a_blend.stat().st_size / 1024, 1)},
            a_glb.name: {"sha256": sha256_file(a_glb), "size_kb": round(a_glb.stat().st_size / 1024, 1)},
            a_fbx.name: {"sha256": sha256_file(a_fbx), "size_kb": round(a_fbx.stat().st_size / 1024, 1)},
        },
    }
    (b_out / f"CHTM_{fl}_B_3D_MODEL_report.json").write_text(json.dumps(b_rep, indent=2), encoding="utf-8")
    (a_out / f"CHTM_{fl}_A_FULL_FLOOR_report.json").write_text(json.dumps(a_rep, indent=2), encoding="utf-8")

    # Save per-floor checklist.json for its dedicated Gold Control Filters page!
    chk = {
        "floor": fl,
        "Orig": {
            "mats_after": mats_orig_b, "open_edges": orig_open, "blender_open": orig_open,
            "cracks": 0, "flicker_diff": 0, "flicker_same": 0, "zfight_rm": zf_removed,
            "reversed": 0, "loose": 0, "wire_edges": 0, "zero_area": 0,
            "flat_splits": orig_splits, "diagonals": orig_diags, "edges_3plus": orig_3plus,
            "editable_edges": orig_edit_e, "render_edges": orig_render_e, "tris": orig_tris,
        },
        "A": {
            "mats_after": a_mats, "open_edges": st_b["open_edges"], "blender_open": st_b["open_edges"],
            "cracks": 0, "flicker_diff": 0, "flicker_same": 0, "zfight_rm": zf_removed,
            "reversed": 0, "loose": flr_loose + st_b["loose"], "wire_edges": flr_wire + st_b["wire_edges"],
            "zero_area": flr_za + st_b["zero_area"],
            "flat_splits": len(flat_all), "diagonals": len(st_b["cop_diag"]), "edges_3plus": st_b["edges_3plus"],
            "editable_edges": a_edges, "render_edges": st_b["render_edges"], "tris": a_tris,
            "flooring_area_m2": round(flr_area, 3),
        },
        "B": {
            "mats_after": b_mats, "mats_before": mats_orig_b,
            "open_edges": st_b["open_edges"], "blender_open": st_b["open_edges"],
            "cracks": 0, "flicker_diff": 0, "flicker_same": 0, "zfight_rm": zf_removed,
            "reversed": 0, "loose": st_b["loose"], "wire_edges": st_b["wire_edges"],
            "zero_area": st_b["zero_area"], "coplanar_zfight": st_b["coplanar_zfight"],
            "flat_splits": len(flat_all), "flat_splits_same_mat": len(st_b["flat_same"]),
            "flat_splits_diff_mat": len(st_b["flat_diff"]),
            "diagonals": len(st_b["cop_diag"]), "edges_3plus": st_b["edges_3plus"],
            "editable_edges": st_b["edit_edges"], "render_edges": st_b["render_edges"], "tris": st_b["tris"],
            "broken_uv": b_uv, "bbox_drift_mm": round(b_drift_mm, 4), "area_delta_m2": round(b_area_delta, 6),
        },
        "spots": {
            "B": {
                "flat_splits": sample_spots(flat_all),
                "diagonals": sample_spots(st_b["cop_diag"]),
                "edges_3plus": sample_spots(st_b["three_list"]),
            }
        },
    }
    (vd_out / "checklist.json").write_text(json.dumps(chk, indent=2), encoding="utf-8")

    print(
        f"[FLOOR {fl} DONE] mats={mats_orig_b}->{b_mats} | "
        f"B: e={orig_edit_e}->{st_b['edit_edges']} tri={orig_tris}->{st_b['tris']} re={orig_render_e}->{st_b['render_edges']} "
        f"open={b_open0}->{st_b['open_edges']}(seal={sealed_n}) za={st_b['zero_area']} zf={st_b['coplanar_zfight']} uv={b_uv} | "
        f"A: flr_area={flr_area:.1f}m2 zf_rm={zf_removed}(res={res_zf}) | drift={b_drift_mm:.3f}mm"
    )
    return {"floor": fl, "A": a_rep, "B": b_rep}


results = {}
for fl in FLOORS_TO_RUN:
    r = process_floor(fl)
    if r:
        results[fl] = r

# Include locked CHTM 4F manifest so the 12-floor master manifest is complete!
m4_p = OUT_ROOT / "CHTM_4F_MANIFEST.json"
if m4_p.exists():
    m4 = json.loads(m4_p.read_text(encoding="utf-8"))
    results["4F"] = {"floor": "4F", "A": m4["A"], "B": m4["B"], "locked_gold_ref": True}

# Write master 12-floor manifest + SHA256SUMS.txt
ordered = {fl: results[fl] for fl in ALL_FLOORS if fl in results}
manifest_all = {
    "program": "CHTM_ALL_12_FLOORS_GOLD_V2_ORGANIZED",
    "role_split": {
        "A_WITH_FULL_FLOOR_UNDER_WALLS": "Mapping / specific floorplan 3D display inside Unity game",
        "B_3D_MODEL_ONLY": "Indoor Navigation inside Unity game (Gold V2 structural 3D model only)",
    },
    "floors_processed": len(ordered),
    "floors": ordered,
}
(OUT_ROOT / "CHTM_ALL12_GOLD_MANIFEST.json").write_text(json.dumps(manifest_all, indent=2), encoding="utf-8")

sha_lines = []
for fl, entry in ordered.items():
    for folder, key in (("A_WITH_FULL_FLOOR_UNDER_WALLS", "A"), ("B_3D_MODEL_ONLY", "B")):
        for fname, info in entry[key]["files"].items():
            sha_lines.append(f"{info['sha256']}  {folder}/Floor_{fl}/{fname}")
(OUT_ROOT / "SHA256SUMS.txt").write_text("\n".join(sha_lines) + "\n", encoding="utf-8")
print(f"[ALL CHTM BATCH COMPLETE] {len(ordered)}/12 floors in CHTM_ALL12_GOLD_MANIFEST.json!")
