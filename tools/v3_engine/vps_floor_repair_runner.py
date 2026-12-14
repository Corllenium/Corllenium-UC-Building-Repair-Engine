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
    return p.parse_args(argv)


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


def repair_mesh_object(obj: bpy.types.Object) -> dict[str, int]:
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    verts_before = len(bm.verts)
    faces_before = len(bm.faces)

    # 1. Weld micro-gap duplicate vertices (1.5 mm) to heal plinth corner slits
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=0.0015)

    # 2. Remove exact duplicate coplanar faces (eliminates Z-fighting)
    seen_face_keys: set[tuple[int, ...]] = set()
    dup_faces: list[bmesh.types.BMFace] = []
    for f in bm.faces:
        key = tuple(sorted(v.index for v in f.verts))
        if len(set(key)) < 3 or key in seen_face_keys:
            dup_faces.append(f)
        else:
            seen_face_keys.add(key)
    if dup_faces:
        bmesh.ops.delete(bm, geom=dup_faces, context="FACES_ONLY")

    # 3. Recalculate consistent outward normals
    if len(bm.faces) > 0:
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))

    bm.to_mesh(me)
    bm.free()

    # 4. Validate mesh integrity (Zero-Hole Safety Law)
    invalid = bool(me.validate(verbose=False))
    me.update()

    return {
        "verts_welded": max(0, verts_before - len(me.vertices)),
        "duplicate_faces_removed": len(dup_faces),
        "faces_before": faces_before,
        "faces_after": len(me.polygons),
        "mesh_invalid": 1 if invalid else 0,
    }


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
    blender_target = None
    annotation_roi = None
    if args.annotation_json:
        try:
            annotation_roi = json.loads(args.annotation_json)
        except Exception:
            annotation_roi = None

    if args.target_x is not None and args.target_y is not None and args.target_z is not None:
        blender_target = {
            "x": round(-args.target_x, 3),
            "y": round(args.target_z, 3),
            "z": round(args.target_y, 3),
            "radius_m": args.radius,
            "source": "annotation_2d_to_3d_roi" if (annotation_roi and annotation_roi.get("hasAnnotations")) else "unity_crosshair_xyz",
        }
        if annotation_roi and annotation_roi.get("hasAnnotations"):
            blender_target["annotation_center_uv"] = [
                round(float(annotation_roi.get("centerU", 0.5)), 4),
                round(float(annotation_roi.get("centerV", 0.5)), 4),
            ]

    total_welded = 0
    total_dups = 0
    any_invalid = False
    for obj in mesh_objs:
        r = repair_mesh_object(obj)
        total_welded += r["verts_welded"]
        total_dups += r["duplicate_faces_removed"]
        if r["mesh_invalid"]:
            any_invalid = True

    after = count_mesh_stats(mesh_objs)

    repaired_blend = out_dir / f"{args.floor_code}_repaired.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(repaired_blend))

    repaired_glb = out_dir / f"{args.floor_code}_repaired.glb"
    glb_exported = False
    try:
        bpy.ops.export_scene.gltf(filepath=str(repaired_glb), export_format="GLB")
        glb_exported = repaired_glb.exists()
    except Exception:
        glb_exported = False

    result = {
        "ok": not any_invalid,
        "job_id": args.job_id,
        "floor_code": args.floor_code,
        "mesh_objects": [o.name for o in mesh_objs],
        "blender_target_xyz": blender_target,
        "polys_before": before["polys"],
        "polys_after": after["polys"],
        "verts_before": before["verts"],
        "verts_after": after["verts"],
        "non_manifold_before": before["non_manifold_edges"],
        "non_manifold_after": after["non_manifold_edges"],
        "verts_welded": total_welded,
        "duplicate_faces_removed": total_dups,
        "mesh_invalid": any_invalid,
        "repaired_blend": str(repaired_blend),
        "repaired_glb": str(repaired_glb) if glb_exported else "",
    }
    print("V3_REPAIR_RESULT_JSON:" + json.dumps(result))


if __name__ == "__main__":
    main()
