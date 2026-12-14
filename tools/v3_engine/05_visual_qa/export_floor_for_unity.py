#!/usr/bin/env python3
"""Stage 6 — Isolated Single-Floor Exporter for Unity (`03-Corllenium-UC-Game`).

Runs headless inside Blender 5.1 on an approved isolated floor `.blend` copy
and exports ONLY that floor object as a clean `.glb` and/or `.fbx` (scale 1.0,
packed textures, Mesh Baker 3.40.2 Opaque/Glass material buckets preserved) to
a staged output directory (or Unity target folder once approved).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

import bpy


def _parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser(description="Export single approved UC floor for Unity.")
    parser.add_argument("--object", required=True, help="Target floor object name (e.g. CHTM_1st_floor_obj).")
    parser.add_argument("--out-dir", required=True, help="Output directory for .glb / .fbx.")
    parser.add_argument("--stem", default="", help="Output filename stem (defaults to object name).")
    parser.add_argument("--fbx", action="store_true", help="Also export .fbx alongside .glb.")
    return parser.parse_args(argv)


def main() -> int:
    args = _parse_args()
    obj = bpy.data.objects.get(args.object)
    if obj is None or obj.type != "MESH":
        print(f"ERROR: mesh object '{args.object}' not found", file=sys.stderr)
        return 2

    for o in bpy.data.objects:
        o.select_set(o.name == obj.name)
    bpy.context.view_layer.objects.active = obj

    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = args.stem or obj.name

    glb_path = out_dir / f"{stem}.glb"
    bpy.ops.export_scene.gltf(
        filepath=str(glb_path),
        use_selection=True,
        export_format="GLB",
        export_apply=True,
        export_texcoords=True,
        export_normals=True,
        export_materials="EXPORT",
    )

    exported = {"glb": str(glb_path), "glb_bytes": glb_path.stat().st_size if glb_path.exists() else 0}
    if args.fbx:
        fbx_path = out_dir / f"{stem}.fbx"
        bpy.ops.export_scene.fbx(
            filepath=str(fbx_path),
            use_selection=True,
            apply_scale_options="FBX_SCALE_ALL",
            path_mode="COPY",
            embed_textures=True,
            mesh_smooth_type="FACE",
        )
        exported["fbx"] = str(fbx_path)
        exported["fbx_bytes"] = fbx_path.stat().st_size if fbx_path.exists() else 0

    print("V3_UNITY_EXPORT_OK", json.dumps({"object": obj.name, **exported}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
