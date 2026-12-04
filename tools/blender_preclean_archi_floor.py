"""Deterministic Blender 5.1 pre-clean and unified slab pass for Engine v2 per-floor sources."""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys

import bmesh
import bpy


def _parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(description="Blender 5.1 pre-clean for Engine v2 ARCHI source OBJ.")
    p.add_argument("--src-obj", required=True)
    p.add_argument("--out-blend", required=True)
    p.add_argument("--out-obj", required=True)
    p.add_argument("--floor-z", type=float, required=True)
    p.add_argument("--cap-z", type=float, required=True)
    return p.parse_args(argv)


def _mtl_priority(name: str) -> int:
    low = name.lower()
    if "concrete_white_-44" in low or "concrete_white_-146" in low:
        return 4
    if "concrete_white_-178" in low or "concrete_white_-147" in low:
        return 3
    if "quartz_block_top" in low:
        return 2
    if "skp_default" in low or "ltcolored" in low:
        return 0
    return 1


def _find_mat_idx(obj: bpy.types.Object, tokens: tuple[str, ...]) -> int | None:
    mats = obj.data.materials
    for tok in tokens:
        for i, m in enumerate(mats):
            if m and tok in m.name.lower():
                return i
    return None


def _count_stats(bm: bmesh.types.BMesh, floor_z: float) -> dict[str, float | int]:
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    open_e = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    nonman_e = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    bot_dn = sum(
        f.calc_area()
        for f in bm.faces
        if f.normal.z < -0.7 and f.calc_center_median().z <= (floor_z - 0.90)
    )
    return {
        "verts": len(bm.verts),
        "faces": len(bm.faces),
        "open_edges": open_e,
        "nonman_edges": nonman_e,
        "bot_dn_area_m2": round(float(bot_dn), 2),
    }


def main() -> None:
    args = _parse_args()
    src_obj = Path(args.src_obj)
    out_blend = Path(args.out_blend)
    out_obj = Path(args.out_obj)
    floor_z = float(args.floor_z)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.obj_import(filepath=str(src_obj), forward_axis="Y", up_axis="Z")

    mesh_objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not mesh_objs:
        raise RuntimeError(f"No mesh objects imported from {src_obj}")
    bpy.ops.object.select_all(action="DESELECT")
    for o in mesh_objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = mesh_objs[0]
    if len(mesh_objs) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    obj.name = out_obj.stem

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    before = _count_stats(bm, floor_z)

    # 1. Strip floating duplicate lower underside sheet (e.g. z <= floor_z - 1.01, removing 30.18 duplicate)
    dup_bot = [
        f
        for f in bm.faces
        if f.normal.z < -0.7 and f.calc_center_median().z <= (floor_z - 1.01)
    ]
    if dup_bot:
        bmesh.ops.delete(bm, geom=dup_bot, context="FACES")

    # 2. Weld duplicate vertices within 1 mm cleanly (collapses seam splits from export)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=0.001)
    bm.normal_update()

    # 3. Strip degenerate faces and exact duplicate/overlapping same-vertex faces
    degen = [f for f in bm.faces if f.calc_area() < 1e-6 or len({v.index for v in f.verts}) < 3]
    if degen:
        bmesh.ops.delete(bm, geom=degen, context="FACES")

    bm.faces.ensure_lookup_table()
    mats = obj.data.materials
    by_vset: dict[tuple[int, ...], list[bmesh.types.BMFace]] = {}
    for f in bm.faces:
        key = tuple(sorted(v.index for v in f.verts))
        by_vset.setdefault(key, []).append(f)
    dup_faces: list[bmesh.types.BMFace] = []
    for _key, flist in by_vset.items():
        if len(flist) <= 1:
            continue
        # Keep highest-priority visible material (preferring matching face normal count)
        flist_sorted = sorted(
            flist,
            key=lambda f: (
                -_mtl_priority(mats[f.material_index].name if 0 <= f.material_index < len(mats) and mats[f.material_index] else ""),
                -f.calc_area(),
            ),
        )
        dup_faces.extend(flist_sorted[1:])
    if dup_faces:
        bmesh.ops.delete(bm, geom=dup_faces, context="FACES")

    # 4. Unify sub-floor slab & rim onto one clean concrete_white slab material,
    # while keeping walkable floor top & stairs on quartz_block_top.
    slab_rim_idx = _find_mat_idx(
        obj,
        ("concrete_white_-44", "concrete_white_-146", "concrete_white", "quartz_block_bottom"),
    )
    if slab_rim_idx is not None:
        dangling_sub: list[bmesh.types.BMFace] = []
        for f in bm.faces:
            zs = [v.co.z for v in f.verts]
            zmin, zmax = min(zs), max(zs)
            area = f.calc_area()
            # Tiny dangling slivers strictly below floor surface
            if zmax < (floor_z - 0.05) and area < 0.015:
                dangling_sub.append(f)
                continue
            # Unified underside face
            if f.normal.z < -0.7 and (floor_z - 1.05) <= f.calc_center_median().z <= (floor_z - 0.85):
                f.material_index = slab_rim_idx
            # Unified outer vertical slab rim spanning slab bottom..floor_z
            elif abs(f.normal.z) < 0.25 and zmin <= (floor_z - 0.92) and zmax <= (floor_z + 0.02):
                f.material_index = slab_rim_idx
        if dangling_sub:
            bmesh.ops.delete(bm, geom=dangling_sub, context="FACES")

    # 5. Clean unused loose vertices & edges
    loose_v = [v for v in bm.verts if not v.link_faces]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")
    bm.normal_update()

    after = _count_stats(bm, floor_z)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()

    out_blend.parent.mkdir(parents=True, exist_ok=True)
    out_obj.parent.mkdir(parents=True, exist_ok=True)

    # Save clean .blend source and export Z-up metres OBJ with materials & UVs
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    bpy.ops.wm.obj_export(
        filepath=str(out_obj),
        forward_axis="Y",
        up_axis="Z",
        export_materials=True,
        export_uv=True,
        export_normals=True,
        export_triangulated_mesh=True,
        path_mode="RELATIVE",
    )

    # Preserve canonical materials.mtl if exported OBJ references its own mtl
    src_mtl = src_obj.with_suffix(".mtl")
    if src_mtl.is_file() and not out_obj.with_suffix(".mtl").is_file():
        shutil.copyfile(src_mtl, out_obj.with_suffix(".mtl"))

    print(f"PRECLEAN before={before} after={after}", flush=True)


if __name__ == "__main__":
    main()
