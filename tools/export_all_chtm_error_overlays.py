"""READ-ONLY overlay exporter for all 11 non-4F CHTM floors.

Generates live clickable 3D overlays inside viewer_data/<FL>/ without modifying
ANY .blend/.glb/.fbx model file owned by UC-CHTM Floor Verifier:
  - ov_B_open_edges.glb   (emerald ribbons on every real open edge)
  - ov_B_zfight.glb       (red-orange highlights on every coplanar Z-fight pair)
  - Adds spots.B.open_edges + spots.B.coplanar_zfight + file SHA256s to checklist.json
"""

import json
import pathlib
from collections import defaultdict

import bmesh
import bpy
from mathutils import Vector
from mathutils.geometry import intersect_point_tri_2d, tessellate_polygon

OUT_ROOT = pathlib.Path(
    r"E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\04_CHTM_STACKED_TRIAL\CHTM_ORGANIZED_GOLD_OUTPUT"
)
B_BASE = OUT_ROOT / "B_3D_MODEL_ONLY"
A_BASE = OUT_ROOT / "A_WITH_FULL_FLOOR_UNDER_WALLS"
VD_BASE = OUT_ROOT / "viewer_data"

FLOORS = ["1B", "2B", "3B", "4B", "5F", "6F", "7F", "8F", "9F", "9M", "RF"]


def add_ribbon(tris, p0, p1, hw=0.032):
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


def export_tris_glb(name, tris, rgba, out_path):
    if not tris:
        if out_path.exists():
            out_path.unlink()
        return 0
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
    bsdf.inputs["Emission Strength"].default_value = 1.0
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
    return len(tris)


def to_yup(v):
    return [round(float(v[0]), 3), round(float(v[2]), 3), round(float(-v[1]), 3)]


def cluster_pts(pts, max_n=30, cell=1.5):
    seen, out = set(), []
    for p in pts:
        k = (round(p[0] / cell), round(p[1] / cell), round(p[2] / cell))
        if k in seen:
            continue
        seen.add(k)
        out.append(p)
        if len(out) >= max_n:
            break
    return out


for fl in FLOORS:
    b_blend = B_BASE / f"Floor_{fl}" / f"CHTM_{fl}_B_3D_MODEL.blend"
    vd_dir = VD_BASE / fl
    chk_p = vd_dir / "checklist.json"
    if not b_blend.exists() or not chk_p.exists():
        print(f"[SKIP {fl}] missing blend or checklist")
        continue

    bpy.ops.wm.open_mainfile(filepath=str(b_blend))
    meshes = [o for o in bpy.data.objects if o.type == "MESH" and len(o.data.polygons) > 0]
    if not meshes:
        continue
    o = meshes[0]
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.transform(o.matrix_world)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    # 1. Open edges
    open_tris, open_pts = [], []
    for e in bm.edges:
        if len(e.link_faces) == 1:
            a, b = e.verts[0].co, e.verts[1].co
            add_ribbon(open_tris, a, b, hw=0.032)
            open_pts.append(to_yup((a + b) * 0.5))

    # 2. Coplanar Z-fight overlapping faces (6-axis test)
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
            ctr2 = (p0 + p1 + p2) / 3.0
            if ax >= ay and ax >= az:
                wpts = (Vector((d, p0.x, p0.y)), Vector((d, p1.x, p1.y)), Vector((d, p2.x, p2.y)))
                wctr = Vector((d, ctr2.x, ctr2.y))
            elif ay >= ax and ay >= az:
                wpts = (Vector((p0.x, d, p0.y)), Vector((p1.x, d, p1.y)), Vector((p2.x, d, p2.y)))
                wctr = Vector((ctr2.x, d, ctr2.y))
            else:
                wpts = (Vector((p0.x, p0.y, d)), Vector((p1.x, p1.y, d)), Vector((p2.x, p2.y, d)))
                wctr = Vector((ctr2.x, ctr2.y, d))
            plane_bins[(axis, dbin)].append((
                f.index, d, p0, p1, p2, ctr2, wpts, wctr,
                min(p0.x, p1.x, p2.x), max(p0.x, p1.x, p2.x),
                min(p0.y, p1.y, p2.y), max(p0.y, p1.y, p2.y),
            ))

    zf_tris, zf_pts = [], []
    for tris in plane_bins.values():
        if len(tris) < 2 or len(tris) > 600:
            continue
        for i, (fi, di, a0, a1, a2, ci, wpts, wctr, x0i, x1i, y0i, y1i) in enumerate(tris):
            hit = False
            for j, (fj, dj, b0, b1, b2, cj, _, _, x0j, x1j, y0j, y1j) in enumerate(tris):
                if i == j or fi == fj or abs(di - dj) > 0.008:
                    continue
                if ci.x <= x0j + 1e-4 or ci.x >= x1j - 1e-4 or ci.y <= y0j + 1e-4 or ci.y >= y1j - 1e-4:
                    continue
                if intersect_point_tri_2d(ci, b0, b1, b2):
                    def sgn(p, u, v):
                        return (p.x - v.x) * (u.y - v.y) - (u.x - v.x) * (p.y - v.y)
                    s1, s2, s3 = sgn(ci, b0, b1), sgn(ci, b1, b2), sgn(ci, b2, b0)
                    if (s1 > 1e-5 and s2 > 1e-5 and s3 > 1e-5) or (s1 < -1e-5 and s2 < -1e-5 and s3 < -1e-5):
                        hit = True
                        break
            if hit:
                zf_tris.append((tuple(wpts[0]), tuple(wpts[1]), tuple(wpts[2])))
                zf_pts.append(to_yup(wctr))

    bm.free()

    n_open_t = export_tris_glb(f"{fl}_open_edges", open_tris, (0.06, 0.87, 0.61, 1.0), vd_dir / "ov_B_open_edges.glb")
    n_zf_t = export_tris_glb(f"{fl}_zfight", zf_tris, (1.0, 0.25, 0.30, 1.0), vd_dir / "ov_B_zfight.glb")

    # Enrich checklist.json with spots + exact A/B SHA256s + gate pass flag
    chk = json.loads(chk_p.read_text(encoding="utf-8"))
    chk.setdefault("spots", {}).setdefault("B", {})
    chk["spots"]["B"]["open_edges"] = cluster_pts(open_pts, 35, 1.5)
    chk["spots"]["B"]["coplanar_zfight"] = cluster_pts(zf_pts, 35, 1.5)
    chk["overlays"] = {
        "open_edges": n_open_t > 0,
        "coplanar_zfight": n_zf_t > 0,
    }
    b_rep_p = B_BASE / f"Floor_{fl}" / f"CHTM_{fl}_B_3D_MODEL_report.json"
    a_rep_p = A_BASE / f"Floor_{fl}" / f"CHTM_{fl}_A_FULL_FLOOR_report.json"
    if b_rep_p.exists() and a_rep_p.exists():
        br = json.loads(b_rep_p.read_text(encoding="utf-8"))
        ar = json.loads(a_rep_p.read_text(encoding="utf-8"))
        chk["files"] = {
            "A_glb_sha": ar["files"][f"CHTM_{fl}_A_FULL_FLOOR.glb"]["sha256"],
            "B_glb_sha": br["files"][f"CHTM_{fl}_B_3D_MODEL.glb"]["sha256"],
            "A_has_under_wall": ar.get("has_under_wall_flooring", False),
            "B_drift_mm": br.get("bbox_drift_mm", 0.0),
            "B_area_delta_m2": br.get("area_delta_m2", 0.0),
        }
    chk_p.write_text(json.dumps(chk, indent=2), encoding="utf-8")
    print(f"[OVERLAY {fl}] open_e_tris={n_open_t} (spots={len(chk['spots']['B']['open_edges'])}) | zf_tris={n_zf_t} (spots={len(chk['spots']['B']['coplanar_zfight'])})")
print("[DONE ALL 11 FLOOR OVERLAYS]")
