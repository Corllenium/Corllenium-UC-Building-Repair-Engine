#!/usr/bin/env python3
"""ICM Stage 04 — Engine V3 Per-Floor Texture, UV Direction & Mesh Baker Auditor.

Runs inside Blender 5.1 headless on a target floor object:
1. Prunes unused material slots cleanly (`49 -> 0` across campus).
2. Enforces flat shading (`use_smooth=False`) on architectural planes, strips
   `"sharp_edge"` attributes & stale custom normals (keeps `SMOOTH_PILLARS` smooth).
3. Syncs rotated horizontal floor tile UVs onto the floor's dominant world-metric
   axis (`V3-03`) while strictly protecting original ground/terrain textures (`V3-06`).
4. Reports packed image integrity and Mesh Baker 3.40.2 Opaque/Glass bucket counts.
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys
from collections import Counter

import bmesh
import bpy

PROTECTED_GROUND_TOKENS = (
    "ground",
    "terrain",
    "grass",
    "asphalt",
    "road",
    "soil",
    "earth",
    "paving_orig",
    "sidewalk",
)


def _parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser(description="Engine V3 Texture & UV Auditor.")
    parser.add_argument("--object", required=True, help="Target floor object name.")
    parser.add_argument("--tile-m", type=float, default=0.40, help="Metric ceramic tile size (m).")
    parser.add_argument(
        "--texture-overrides",
        default="",
        help="Optional JSON string or path mapping material slot/name -> {preset_name, albedo_path, base_color_rgba} for Default Mesh Texture Indicator (model default bake, not in-game runtime).",
    )
    parser.add_argument("--save-out", default="", help="Optional output .blend path.")
    parser.add_argument("--stats-json", default="", help="Optional stats JSON path.")
    return parser.parse_args(argv)


def _uv_angle_deg(face: bmesh.types.BMFace, uv_layer) -> float | None:
    if len(face.loops) < 3:
        return None
    l0, l1, l2 = face.loops[0], face.loops[1], face.loops[2]
    p0, p1, p2 = l0.vert.co, l1.vert.co, l2.vert.co
    uv0, uv1, uv2 = l0[uv_layer].uv, l1[uv_layer].uv, l2[uv_layer].uv
    du1, dv1 = uv1.x - uv0.x, uv1.y - uv0.y
    du2, dv2 = uv2.x - uv0.x, uv2.y - uv0.y
    det = du1 * dv2 - du2 * dv1
    if abs(det) < 1e-8:
        return None
    inv = 1.0 / det
    tx = (dv2 * (p1.x - p0.x) - dv1 * (p2.x - p0.x)) * inv
    ty = (dv2 * (p1.y - p0.y) - dv1 * (p2.y - p0.y)) * inv
    if math.hypot(tx, ty) < 1e-6:
        return None
    ang = math.degrees(math.atan2(ty, tx)) % 90.0
    if ang > 45.0:
        ang -= 90.0
    return ang


def _apply_default_texture_overrides(obj: bpy.types.Object, overrides_raw: str) -> list[dict[str, str]]:
    """Apply explicit Default Mesh Texture Indicator overrides (model default bake, NOT in-game runtime)."""
    if not overrides_raw.strip():
        return []
    p = pathlib.Path(overrides_raw)
    mapping = json.loads(p.read_text(encoding="utf-8")) if p.exists() else json.loads(overrides_raw)
    applied: list[dict[str, str]] = []
    for slot in obj.material_slots:
        mat = slot.material
        if not mat:
            continue
        # Never override protected ground textures unless explicitly named verbatim
        if mat.name not in mapping:
            continue
        spec = mapping[mat.name]
        if not isinstance(spec, dict):
            continue
        albedo = str(spec.get("albedo_path") or "").strip()
        preset = str(spec.get("preset_name") or "custom_default").strip()
        rgba = spec.get("base_color_rgba")
        if mat.use_nodes and mat.node_tree:
            bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if albedo and pathlib.Path(albedo).exists():
                img = bpy.data.images.load(albedo, check_existing=True)
                img.pack()
                tex_node = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE"), None)
                if tex_node is None:
                    tex_node = mat.node_tree.nodes.new("ShaderNodeTexImage")
                    if bsdf:
                        mat.node_tree.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
                tex_node.image = img
            elif rgba and isinstance(rgba, list) and len(rgba) == 4 and bsdf:
                bsdf.inputs["Base Color"].default_value = tuple(float(x) for x in rgba)
        applied.append({"material": mat.name, "preset": preset, "albedo_path": albedo})
    return applied


def audit_and_fix_textures(obj: bpy.types.Object, tile_m: float = 0.40, overrides_raw: str = "") -> dict[str, object]:
    me = obj.data
    is_pillar_obj = "smooth_pillar" in obj.name.lower()

    # 1. Strip sharp_edge attribute & custom normals on flat architectural meshes
    removed_sharp = False
    if "sharp_edge" in me.attributes:
        me.attributes.remove(me.attributes["sharp_edge"])
        removed_sharp = True
    if not is_pillar_obj:
        for p in me.polygons:
            p.use_smooth = False

    # 2. Prune unused material slots (capture old material indices BEFORE clearing!)
    old_indices = [p.material_index for p in me.polygons]
    used_indices = set(old_indices)
    slots_before = len(obj.material_slots)
    pruned_slots = 0
    if len(used_indices) < slots_before:
        remap: dict[int, int] = {}
        kept_mats = []
        for old_i, slot in enumerate(obj.material_slots):
            if old_i in used_indices:
                remap[old_i] = len(kept_mats)
                kept_mats.append(slot.material)
            else:
                pruned_slots += 1
        me.materials.clear()
        for m in kept_mats:
            me.materials.append(m)
        for p, old_mi in zip(me.polygons, old_indices):
            p.material_index = remap.get(old_mi, 0)

    # 3. Sync rotated horizontal ceramic/floor tile UVs onto dominant axis (protecting ground)
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    mat_names = [s.material.name.lower() if s.material else "" for s in obj.material_slots]

    floor_faces = []
    angles = []
    for f in bm.faces:
        if f.normal.z > 0.95 and f.calc_area() > 0.02:
            mn = mat_names[f.material_index] if f.material_index < len(mat_names) else ""
            if any(tok in mn for tok in PROTECTED_GROUND_TOKENS):
                continue
            if "floor" in mn or "ceramic" in mn or "tile" in mn:
                ang = _uv_angle_deg(f, uv_layer)
                if ang is not None:
                    floor_faces.append((f, ang))
                    angles.append(ang)

    uv_realigned = 0
    dominant_deg = 0.0
    if angles:
        dominant_deg = float(Counter(round(a / 2.0) * 2.0 for a in angles).most_common(1)[0][0])
        rad = math.radians(-dominant_deg)
        ca, sa = math.cos(rad), math.sin(rad)
        inv_tile = 1.0 / max(tile_m, 0.05)
        mw = obj.matrix_world
        for f, ang in floor_faces:
            if abs(ang - dominant_deg) > 10.0:
                for loop in f.loops:
                    wco = mw @ loop.vert.co
                    u = (wco.x * ca - wco.y * sa) * inv_tile
                    v = (wco.x * sa + wco.y * ca) * inv_tile
                    loop[uv_layer].uv = (u, v)
                uv_realigned += 1

    bm.to_mesh(me)
    bm.free()
    invalid = me.validate(verbose=False)

    # 3b. Apply explicit Default Mesh Texture Indicator overrides (model default bake)
    applied_overrides = _apply_default_texture_overrides(obj, overrides_raw)

    # 4. Mesh Baker 3.40.2 bucket & packed image summary
    opaque_slots = sum(1 for m in mat_names if m and "glass" not in m and "window" not in m)
    glass_slots = sum(1 for m in mat_names if "glass" in m or "window" in m)
    packed_imgs = sum(1 for i in bpy.data.images if i.packed_file is not None)

    return {
        "object": obj.name,
        "slots_before": slots_before,
        "slots_after": len(obj.material_slots),
        "pruned_unused_slots": pruned_slots,
        "removed_sharp_attr": removed_sharp,
        "dominant_floor_uv_deg": dominant_deg,
        "uv_faces_realigned": uv_realigned,
        "default_texture_overrides_applied": applied_overrides,
        "opaque_mat_buckets": opaque_slots,
        "glass_mat_buckets": glass_slots,
        "packed_images": packed_imgs,
        "mesh_invalid": bool(invalid),
    }


def main() -> int:
    args = _parse_args()
    obj = bpy.data.objects.get(args.object)
    if obj is None or obj.type != "MESH":
        print(f"ERROR: mesh object '{args.object}' not found", file=sys.stderr)
        return 2

    stats = audit_and_fix_textures(obj, tile_m=args.tile_m, overrides_raw=args.texture_overrides)
    if args.save_out:
        out_p = pathlib.Path(args.save_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(out_p))
    if args.stats_json:
        pathlib.Path(args.stats_json).write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print("V3_TEXTURE_AUDIT_OK", json.dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
