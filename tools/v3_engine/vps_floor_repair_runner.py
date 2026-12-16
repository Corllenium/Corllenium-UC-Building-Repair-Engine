"""Headless Blender ICM Floor Repair Runner for VPS Engine V3 Agent PC.

Usage:
  blender --background --python vps_floor_repair_runner.py -- \
    --input /data/floors/CHTM_F01.obj \
    --floor-code CHTM_F01 \
    --job-id V3-CHTM_F01-20261214 \
    --out-dir /data/outputs/V3-CHTM_F01-20261214 \
    [--target-x 102.41 --target-y 1.35 --target-z -534.82 --radius 4.0]
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any

import bmesh
import bpy


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True)
    p.add_argument("--floor-code", required=True)
    p.add_argument("--job-id", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--object-name", default="")
    p.add_argument("--target-x", type=float, default=None)
    p.add_argument("--target-y", type=float, default=None)
    p.add_argument("--target-z", type=float, default=None)
    p.add_argument("--radius", type=float, default=5.0)
    p.add_argument("--annotation-json", default="")
    p.add_argument("--camera-json", default="")
    p.add_argument("--qa-dir", default="")
    p.add_argument("--triage-only", action="store_true", help="Raycast dossier + BEFORE render only; zero blind mesh mutations")
    return p.parse_args(argv)


EXTERIOR_MAT_KEYWORDS = (
    "ext_",
    "_ext",
    "exterior",
    "facade",
    "harrison",
    "roof",
    "cladding",
    "gutter",
    "parapet",
    "louver",
    "spandrel",
)


def _is_exterior_mat(mat_name: str) -> bool:
    low = (mat_name or "").lower()
    return any(k in low for k in EXTERIOR_MAT_KEYWORDS)


def build_raycast_dossier(
    mesh_objs: list[bpy.types.Object],
    target_xyz: dict | None,
    camera_pose: dict | None,
) -> dict[str, Any]:
    """Raycast from exact Unity F9 camera pose toward target_xyz to identify exact hit polygons & materials."""
    import mathutils
    from mathutils.bvhtree import BVHTree

    dossier: dict[str, Any] = {"hits": [], "camera_blender": None, "target_blender": target_xyz}
    if not camera_pose or not isinstance(camera_pose.get("position"), dict) or not target_xyz:
        return dossier

    cp = camera_pose["position"]
    cam_pos = mathutils.Vector((float(cp["x"]), float(cp["z"]), float(cp["y"])))
    tgt_pos = mathutils.Vector((float(target_xyz["x"]), float(target_xyz["y"]), float(target_xyz["z"])))
    dossier["camera_blender"] = [round(cam_pos.x, 3), round(cam_pos.y, 3), round(cam_pos.z, 3)]
    fwd = tgt_pos - cam_pos
    if fwd.length < 1e-3:
        return dossier
    fwd.normalize()
    up = mathutils.Vector((0.0, 0.0, 1.0))
    right = fwd.cross(up)
    right = right.normalized() if right.length > 1e-4 else mathutils.Vector((1.0, 0.0, 0.0))
    cam_up = right.cross(fwd).normalized()

    seen_hits: set[tuple[str, int]] = set()
    for obj in mesh_objs:
        me = obj.data
        if not me.polygons:
            continue
        mat_w = obj.matrix_world
        verts_w = [mat_w @ v.co for v in me.vertices]
        polys_idx = [tuple(p.vertices) for p in me.polygons]
        bvh = BVHTree.FromPolygons(verts_w, polys_idx, all_triangles=False)
        for du in (-0.12, -0.06, 0.0, 0.06, 0.12):
            for dv in (-0.10, -0.05, 0.0, 0.05, 0.10):
                rdir = (fwd + right * du + cam_up * dv).normalized()
                loc, norm, idx, dist = bvh.ray_cast(cam_pos, rdir, 60.0)
                if loc is not None and idx is not None and (obj.name, int(idx)) not in seen_hits:
                    seen_hits.add((obj.name, int(idx)))
                    poly = me.polygons[idx]
                    mname = me.materials[poly.material_index].name if 0 <= poly.material_index < len(me.materials) and me.materials[poly.material_index] else ""
                    dossier["hits"].append({
                        "object": obj.name,
                        "poly_index": int(idx),
                        "material": mname,
                        "exterior_locked": _is_exterior_mat(mname),
                        "hit_xyz": [round(loc.x, 3), round(loc.y, 3), round(loc.z, 3)],
                        "normal": [round(norm.x, 3), round(norm.y, 3), round(norm.z, 3)],
                        "dist_m": round(float(dist), 3),
                    })
    dossier["hits"].sort(key=lambda h: h["dist_m"])
    dossier["hits"] = dossier["hits"][:25]
    return dossier


def load_floor_asset(input_path: pathlib.Path) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ext = input_path.suffix.lower()
    if ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(input_path))
    elif ext == ".obj":
        if hasattr(bpy.ops.wm, "obj_import"):
            bpy.ops.wm.obj_import(filepath=str(input_path))
        else:
            bpy.ops.import_scene.obj(filepath=str(input_path))
    elif ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=str(input_path))
    else:
        raise ValueError(f"Unsupported floor format: {ext}")


def count_mesh_stats(objs: list[bpy.types.Object]) -> dict[str, int]:
    polys = 0
    verts = 0
    non_manifold = 0
    for obj in objs:
        me = obj.data
        polys += len(me.polygons)
        verts += len(me.vertices)
        bm = bmesh.new()
        bm.from_mesh(me)
        non_manifold += sum(1 for e in bm.edges if not e.is_manifold)
        bm.free()
    return {"polys": polys, "verts": verts, "non_manifold_edges": non_manifold}


def repair_mesh_object(
    obj: bpy.types.Object,
    target_xyz: dict | None = None,
) -> dict[str, object]:
    import mathutils

    me = obj.data
    mats_before = [m.name if m else "" for m in me.materials]

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    verts_before = len(bm.verts)
    faces_before = len(bm.faces)

    # STRICT LOCALIZED TARGETING: NEVER fall back to whole-floor mutation when target_xyz has no local verts!
    target_verts = []
    target_faces = []
    localized = False
    if target_xyz is not None:
        center_world = mathutils.Vector((float(target_xyz["x"]), float(target_xyz["y"]), float(target_xyz["z"])))
        radius = min(float(target_xyz.get("radius_m", 2.5)), 2.5)
        mat_w = obj.matrix_world
        local_verts = [v for v in bm.verts if (mat_w @ v.co - center_world).length <= radius]
        if local_verts:
            localized = True
            local_vset = set(local_verts)
            # NEVER include faces with exterior-locked materials in any automatic pass
            ext_mat_indices = {
                i for i, m in enumerate(me.materials) if m and _is_exterior_mat(m.name)
            }
            target_faces = [
                f for f in bm.faces
                if any(v in local_vset for v in f.verts) and f.material_index not in ext_mat_indices
            ]
            allowed_vset = {v for f in target_faces for v in f.verts}
            target_verts = list(allowed_vset)

    if not localized or not target_faces:
        bm.free()
        return {
            "localized_area_only": False,
            "verts_in_target_area": 0,
            "verts_untouched": verts_before,
            "faces_untouched": faces_before,
            "verts_welded": 0,
            "duplicate_faces_removed": 0,
            "holes_filled": 0,
            "faces_before": faces_before,
            "faces_after": faces_before,
            "materials_preserved": True,
            "material_slots_count": len(mats_before),
            "mesh_invalid": 0,
        }

    untouched_verts = max(0, verts_before - len(target_verts))
    untouched_faces = max(0, faces_before - len(target_faces))

    # 1. Remove ONLY exact/coplanar duplicate faces inside tight target region (eliminates pure Z-fighting, ZERO holes_fill, ZERO exterior edits)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    active_faces = [f for f in target_faces if f.is_valid]
    seen_face_keys: set[tuple[int, ...]] = set()
    seen_coplanar: set[tuple] = set()
    dup_faces: list[bmesh.types.BMFace] = []
    mat_w_clean = obj.matrix_world
    mat_w3 = mat_w_clean.to_3x3()
    for f in active_faces:
        key = tuple(sorted(v.index for v in f.verts))
        if len(set(key)) < 3 or key in seen_face_keys:
            dup_faces.append(f)
            continue
        c_w = mat_w_clean @ f.calc_center_median()
        n_w = (mat_w3 @ f.normal).normalized()
        if (n_w.x, n_w.y, n_w.z) < (-n_w.x, -n_w.y, -n_w.z):
            n_w = -n_w
        cop_sig = (round(c_w.x, 2), round(c_w.y, 2), round(c_w.z, 2), round(n_w.x, 1), round(n_w.y, 1), round(n_w.z, 1), round(f.calc_area(), 2))
        if cop_sig in seen_coplanar:
            dup_faces.append(f)
        else:
            seen_face_keys.add(key)
            seen_coplanar.add(cop_sig)
    if dup_faces:
        bmesh.ops.delete(bm, geom=dup_faces, context="FACES_ONLY")

    holes_filled = 0
    bm.to_mesh(me)
    bm.free()

    # 4. Verify mesh integrity & original texture/material preservation (ZERO textures touched!)
    invalid = bool(me.validate(verbose=False))
    me.update()
    mats_after = [m.name if m else "" for m in me.materials]

    return {
        "localized_area_only": localized,
        "verts_in_target_area": len(target_verts),
        "verts_untouched": untouched_verts,
        "faces_untouched": untouched_faces,
        "verts_welded": max(0, verts_before - len(me.vertices)),
        "duplicate_faces_removed": len(dup_faces),
        "holes_filled": holes_filled,
        "faces_before": faces_before,
        "faces_after": len(me.polygons),
        "materials_preserved": mats_before == mats_after,
        "material_slots_count": len(mats_after),
        "mesh_invalid": 1 if invalid else 0,
    }


def render_qa_snapshot(
    mesh_objs: list[bpy.types.Object],
    out_png: pathlib.Path,
    target_xyz: dict | None = None,
    camera_pose: dict | None = None,
) -> bool:
    """Render a fast, pure-CPU Cycles QA PNG (zero EGL/GPU dependency on headless VPS)."""
    try:
        import mathutils

        scene = bpy.context.scene
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 4
        scene.cycles.use_denoising = False
        scene.cycles.max_bounces = 2
        scene.render.resolution_x = 640
        scene.render.resolution_y = 400
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        scene.render.filepath = str(out_png)

        # Ensure bright neutral studio world background
        if not scene.world:
            scene.world = bpy.data.worlds.new("V3_QA_World")
        scene.world.use_nodes = True
        bg = scene.world.node_tree.nodes.get("Background")
        if bg:
            bg.inputs[0].default_value = (0.06, 0.08, 0.12, 1.0)
            bg.inputs[1].default_value = 1.2

        # Compute exact world-space bounding box across all floor meshes
        min_v = mathutils.Vector((1e9, 1e9, 1e9))
        max_v = mathutils.Vector((-1e9, -1e9, -1e9))
        for obj in mesh_objs:
            for corner in obj.bound_box:
                wc = obj.matrix_world @ mathutils.Vector(corner)
                min_v.x = min(min_v.x, wc.x)
                min_v.y = min(min_v.y, wc.y)
                min_v.z = min(min_v.z, wc.z)
                max_v.x = max(max_v.x, wc.x)
                max_v.y = max(max_v.y, wc.y)
                max_v.z = max(max_v.z, wc.z)

        center = (min_v + max_v) * 0.5
        span = max((max_v - min_v).length, 6.0)

        sun_data = bpy.data.lights.new("V3_QA_Sun", type="SUN")
        sun_data.energy = 4.0
        sun_obj = bpy.data.objects.new("V3_QA_Sun", sun_data)
        bpy.context.collection.objects.link(sun_obj)
        sun_obj.rotation_euler = (0.75, 0.25, 0.9)

        fill_data = bpy.data.lights.new("V3_QA_Fill", type="SUN")
        fill_data.energy = 1.8
        fill_obj = bpy.data.objects.new("V3_QA_Fill", fill_data)
        bpy.context.collection.objects.link(fill_obj)
        fill_obj.rotation_euler = (0.9, -0.3, -2.2)

        cam_data = bpy.data.cameras.new("V3_QA_Cam")
        cam_data.lens = 35.0
        cam_data.clip_start = 0.05
        cam_data.clip_end = 5000.0
        cam_obj = bpy.data.objects.new("V3_QA_Cam", cam_data)
        bpy.context.collection.objects.link(cam_obj)
        scene.camera = cam_obj

        cam_pos = center + mathutils.Vector((span * 0.65, -span * 0.65, span * 0.72))
        look_target = center
        if camera_pose and isinstance(camera_pose.get("position"), dict) and target_xyz:
            # Render close-up from the exact Unity F9 camera pose (verified v5.8.14 mapping: Unity (x,y,z) -> Blender (+x, z, y))
            cp = camera_pose["position"]
            bl_cam = mathutils.Vector((float(cp["x"]), float(cp["z"]), float(cp["y"])))
            bl_hit = mathutils.Vector((float(target_xyz["x"]), float(target_xyz["y"]), float(target_xyz["z"])))
            if (bl_cam - center).length < span * 3.0 and (bl_hit - bl_cam).length > 0.2:
                cam_pos = bl_cam
                look_target = bl_hit
                if camera_pose.get("fov_deg"):
                    import math
                    cam_data.lens_unit = "FOV"
                    cam_data.angle = math.radians(max(30.0, min(95.0, float(camera_pose["fov_deg"]))))

        cam_obj.location = cam_pos
        direction = (look_target - cam_pos).normalized()
        cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()

        # Interior camera-mounted point light so indoor rooms render bright & crisp (never black)
        pt_data = bpy.data.lights.new("V3_QA_InteriorPt", type="POINT")
        pt_data.energy = 650.0
        pt_data.shadow_soft_size = 0.6
        pt_obj = bpy.data.objects.new("V3_QA_InteriorPt", pt_data)
        bpy.context.collection.objects.link(pt_obj)
        pt_obj.location = cam_pos + direction * 0.6 + mathutils.Vector((0.0, 0.0, 0.3))

        bpy.ops.render.render(write_still=True)

        bpy.data.objects.remove(pt_obj, do_unlink=True)
        bpy.data.lights.remove(pt_data, do_unlink=True)
        bpy.data.objects.remove(cam_obj, do_unlink=True)
        bpy.data.cameras.remove(cam_data, do_unlink=True)
        bpy.data.objects.remove(sun_obj, do_unlink=True)
        bpy.data.lights.remove(sun_data, do_unlink=True)
        bpy.data.objects.remove(fill_obj, do_unlink=True)
        bpy.data.lights.remove(fill_data, do_unlink=True)
        return out_png.exists()
    except Exception as exc:
        print(f"QA_RENDER_WARN: {exc}")
        return False


def main() -> None:
    args = parse_args()
    in_path = pathlib.Path(args.input)
    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    load_floor_asset(in_path)
    mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]
    if not mesh_objs:
        raise RuntimeError(f"No mesh objects found in {in_path}")

    # Ensure native .blend copy is cached in /data/floors/ if loaded from .obj
    if in_path.suffix.lower() != ".blend":
        cached_blend = in_path.with_suffix(".blend")
        if not cached_blend.exists():
            bpy.ops.wm.save_as_mainfile(filepath=str(cached_blend))

    before = count_mesh_stats(mesh_objs)

    # Convert Unity (left-handed Y-up) to Blender (right-handed Z-up) target telemetry
    # Verified v5.8.14 axis mapping: Unity (ux, uy, uz) -> Blender (+ux, +uz, +uy)
    blender_target = None
    annotation_roi = None
    if args.annotation_json:
        try:
            annotation_roi = json.loads(args.annotation_json)
        except Exception:
            annotation_roi = None

    cam_pose_obj = None
    if args.camera_json:
        try:
            cam_pose_obj = json.loads(args.camera_json)
        except Exception:
            cam_pose_obj = None

    if args.target_x is not None and args.target_y is not None and args.target_z is not None:
        blender_target = {
            "x": round(args.target_x, 3),
            "y": round(args.target_z, 3),
            "z": round(args.target_y, 3),
            "radius_m": min(args.radius, 2.5),
            "source": "annotation_2d_to_3d_roi" if (annotation_roi and annotation_roi.get("hasAnnotations")) else "unity_crosshair_xyz",
        }
        if annotation_roi and annotation_roi.get("hasAnnotations"):
            blender_target["annotation_center_uv"] = [
                round(float(annotation_roi.get("centerU", 0.5)), 4),
                round(float(annotation_roi.get("centerV", 0.5)), 4),
            ]

    qa_dir = pathlib.Path(args.qa_dir) if args.qa_dir else (out_dir / "qa")
    qa_dir.mkdir(parents=True, exist_ok=True)
    before_png = qa_dir / "before.png"
    after_png = qa_dir / "after.png"
    before_rendered = render_qa_snapshot(mesh_objs, before_png, blender_target, cam_pose_obj)
    raycast_dossier = build_raycast_dossier(mesh_objs, blender_target, cam_pose_obj)
    (out_dir / "raycast_dossier.json").write_text(json.dumps(raycast_dossier, indent=2), encoding="utf-8")

    total_welded = 0
    total_dups = 0
    any_invalid = False
    object_records = []
    if not args.triage_only:
        for obj in mesh_objs:
            r = repair_mesh_object(obj, blender_target)
            total_welded += int(r["verts_welded"])
            total_dups += int(r["duplicate_faces_removed"])
            if r["mesh_invalid"]:
                any_invalid = True
            object_records.append({"object": obj.name, **r})

    after = count_mesh_stats(mesh_objs)
    after_rendered = False
    if not args.triage_only and (total_dups > 0 or total_welded > 0):
        after_rendered = render_qa_snapshot(mesh_objs, after_png, blender_target, cam_pose_obj)

    repaired_blend = out_dir / f"{args.floor_code}_repaired.blend"
    repaired_glb = out_dir / f"{args.floor_code}_repaired.glb"
    glb_exported = False
    if not args.triage_only and (total_dups > 0 or total_welded > 0):
        bpy.ops.wm.save_as_mainfile(filepath=str(repaired_blend))
        try:
            bpy.ops.export_scene.gltf(filepath=str(repaired_glb), export_format="GLB")
            glb_exported = repaired_glb.exists()
        except Exception:
            glb_exported = False

    result = {
        "ok": not any_invalid,
        "triage_only": bool(args.triage_only),
        "auto_fix_applied": bool((not args.triage_only) and (total_dups > 0 or total_welded > 0)),
        "job_id": args.job_id,
        "floor_code": args.floor_code,
        "mesh_objects": [o.name for o in mesh_objs],
        "blender_target_xyz": blender_target,
        "raycast_hits_count": len(raycast_dossier.get("hits", [])),
        "raycast_dossier_path": str(out_dir / "raycast_dossier.json"),
        "polys_before": before["polys"],
        "polys_after": after["polys"],
        "verts_before": before["verts"],
        "verts_after": after["verts"],
        "non_manifold_before": before["non_manifold_edges"],
        "non_manifold_after": after["non_manifold_edges"],
        "verts_welded": total_welded,
        "duplicate_faces_removed": total_dups,
        "mesh_invalid": any_invalid,
        "repaired_blend": str(repaired_blend) if repaired_blend.exists() else "",
        "repaired_glb": str(repaired_glb) if glb_exported else "",
        "before_png": str(before_png) if before_rendered else "",
        "after_png": str(after_png) if after_rendered else "",
        "material_lock": True,
        "exterior_facade_lock": True,
        "all_materials_preserved": all(rec["materials_preserved"] for rec in object_records) if object_records else True,
        "localized_area_only": any(rec["localized_area_only"] for rec in object_records) if object_records else True,
        "change_record": object_records,
    }
    (out_dir / "change_record.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("V3_REPAIR_RESULT_JSON:" + json.dumps(result))


if __name__ == "__main__":
    main()
