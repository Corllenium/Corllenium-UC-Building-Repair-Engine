"""Build ONE organized multi-collection building .blend from isolated per-floor .blend files.

Each floor is placed into its own dedicated Outliner Collection (e.g. 01_GYM_1F .. 05_GYM_5F)
so the owner can inspect, isolate, or toggle any floor cleanly inside ONE Blender file
without merging meshes together.

Usage:
  blender --background --python build_organized_building_blend.py -- \
    --building-dir "E:/Corllenium model backup/03_ENGINE_V3_WORKFLOW/PerFloor-EngineV3/GYM" \
    --out-blend "E:/Corllenium model backup/03_ENGINE_V3_WORKFLOW/PerFloor-EngineV3/GYM/GYM_ALL_ORGANIZED_v5.8.14.blend" \
    --pattern "GYM_*_v5.8.14.blend"
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys

import bpy


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--building-dir", required=True)
    p.add_argument("--out-blend", required=True)
    p.add_argument("--pattern", default="*_v5.8.14.blend")
    return p.parse_args(argv)


def _floor_sort_key(path: pathlib.Path) -> tuple[int, int, str]:
    name = path.stem.upper()
    if "STAIRS" in name or "SHELL" in name or "WHOLE" in name:
        return (1, 999, name)
    m = re.search(r"(\d+)F", name)
    if m:
        return (0, int(m.group(1)), name)
    m2 = re.search(r"F(\d+)", name)
    if m2:
        return (0, int(m2.group(1)), name)
    return (2, 999, name)


def main() -> int:
    args = parse_args()
    b_dir = pathlib.Path(args.building_dir)
    out_blend = pathlib.Path(args.out_blend)

    floor_files = sorted(
        [p for p in b_dir.glob(args.pattern) if "ORGANIZED" not in p.name.upper() and "ALL_" not in p.name.upper()],
        key=_floor_sort_key,
    )
    if not floor_files:
        raise FileNotFoundError(f"No per-floor blends found in {b_dir} matching {args.pattern}")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    root_col = scene.collection

    # Remove default empty cube/cam/light if any
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)

    loaded_summary = []
    for idx, fpath in enumerate(floor_files, start=1):
        floor_label = fpath.stem.replace("_v5.8.14", "")
        col_name = f"{idx:02d}_{floor_label}"
        col = bpy.data.collections.new(col_name)
        root_col.children.link(col)

        with bpy.data.libraries.load(str(fpath), link=False) as (df, dt):
            dt.objects = list(df.objects)

        mesh_names = []
        for obj in dt.objects:
            if obj is None:
                continue
            col.objects.link(obj)
            if obj.type == "MESH":
                mesh_names.append(f"{obj.name}({len(obj.data.polygons)}p)")
        loaded_summary.append((col_name, mesh_names))
        print(f"COLLECTION [{col_name}]: {mesh_names}")

    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend), compress=False)
    print(f"ORGANIZED_BUILDING_SAVED={out_blend} collections={len(loaded_summary)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
