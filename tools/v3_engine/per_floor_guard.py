"""Hard Per-Floor Isolation & Zero-Exterior-Facade-Mutation Guard for Engine V3.

Run via Blender 5.1 CLI:
  blender --background --python per_floor_guard.py -- \
    --baseline "E:/.../01_DEPLOYED_PRODUCTION/02_PerFloor_And_Unified_Blends/PE_3F_v5.8.14.blend" \
    --candidate "E:/.../03_ENGINE_V3_WORKFLOW/02_per_floor_wip/PE_3F/PE_3F_wip.blend" \
    --floor-code PE_3F \
    --receipt-out "E:/.../03_ENGINE_V3_WORKFLOW/02_per_floor_wip/PE_3F/guard_receipt.json" \
    [--allowed-object PE_3rd_Floor_obj] \
    [--edit-center-x 85.1 --edit-center-y -566.5 --edit-center-z 46.2 --edit-radius 12.0] \
    [--max-deleted-faces 200 --max-added-faces 200 --max-material-changed-faces 250]

Exit codes:
  0 = PASS (0 exterior facade faces changed, 0 cross-object leaks, within budget, mesh valid)
  1 = FAIL (hard rejection with exact violation codes in receipt JSON and stdout)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import pathlib
import sys
from typing import Any

import bpy
import mathutils
from mathutils.bvhtree import BVHTree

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
    "curtainwall",
    "curtain_wall",
)


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--baseline", required=True)
    p.add_argument("--candidate", required=True)
    p.add_argument("--floor-code", required=True)
    p.add_argument("--receipt-out", default="")
    p.add_argument("--allowed-object", action="append", default=[])
    p.add_argument("--edit-center-x", type=float, default=None)
    p.add_argument("--edit-center-y", type=float, default=None)
    p.add_argument("--edit-center-z", type=float, default=None)
    p.add_argument("--edit-radius", type=float, default=None)
    p.add_argument("--max-deleted-faces", type=int, default=250)
    p.add_argument("--max-added-faces", type=int, default=250)
    p.add_argument("--max-material-changed-faces", type=int, default=300)
    return p.parse_args(argv)


def _is_exterior_material_name(mat_name: str) -> bool:
    low = (mat_name or "").lower()
    return any(k in low for k in EXTERIOR_MAT_KEYWORDS)


def _poly_signature(obj: bpy.types.Object, poly: bpy.types.MeshPolygon, uv_data: Any) -> dict[str, Any]:
    me = obj.data
    mat_w = obj.matrix_world
    mat_w3 = mat_w.to_3x3()
    verts_w = [mat_w @ me.vertices[vi].co for vi in poly.vertices]
    center_w = sum(verts_w, mathutils.Vector((0.0, 0.0, 0.0))) / max(1, len(verts_w))
    normal_w = (mat_w3 @ poly.normal).normalized()

    mat_name = ""
    if 0 <= poly.material_index < len(me.materials) and me.materials[poly.material_index]:
        mat_name = me.materials[poly.material_index].name

    # Geometry key (order-invariant rounded world vertices)
    v_key = tuple(sorted((round(v.x, 3), round(v.y, 3), round(v.z, 3)) for v in verts_w))
    # UV signature per loop (paired with rounded vertex position for order invariance)
    uv_pairs = []
    if uv_data is not None:
        for li, vi in zip(poly.loop_indices, poly.vertices):
            vw = mat_w @ me.vertices[vi].co
            uv = uv_data[li].uv
            uv_pairs.append((round(vw.x, 3), round(vw.y, 3), round(vw.z, 3), round(uv.x, 3), round(uv.y, 3)))
        uv_pairs.sort()
    uv_key = tuple(uv_pairs)

    return {
        "index": poly.index,
        "v_key": v_key,
        "mat_name": mat_name,
        "uv_key": uv_key,
        "center": (center_w.x, center_w.y, center_w.z),
        "normal": (normal_w.x, normal_w.y, normal_w.z),
        "area": poly.area,
    }


def _material_texture_fingerprints() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for mat in bpy.data.materials:
        imgs: list[str] = []
        if mat.use_nodes and mat.node_tree:
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image:
                    # Normalize path tail + pixel dimensions so moving a WIP blend across drives doesn't false-trigger
                    fp_norm = pathlib.Path(bpy.path.abspath(node.image.filepath)).name if node.image.filepath else ""
                    sz = f"{node.image.size[0]}x{node.image.size[1]}" if len(node.image.size) >= 2 else "0x0"
                    imgs.append(f"{node.image.name}|{fp_norm}|{sz}")
        imgs.sort()
        out[mat.name] = imgs
    return out


def _snapshot_blend(blend_path: pathlib.Path, compute_exterior_lock: bool) -> dict[str, Any]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))

    mesh_objs = sorted([o for o in bpy.data.objects if o.type == "MESH"], key=lambda o: o.name)
    snapshot: dict[str, Any] = {
        "blend": str(blend_path),
        "object_names": [o.name for o in mesh_objs],
        "materials": _material_texture_fingerprints(),
        "objects": {},
    }

    for obj in mesh_objs:
        me = obj.data
        uv_layer = me.uv_layers.active
        uv_data = uv_layer.data if uv_layer else None
        invalid = bool(me.validate(verbose=False))
        me.update()

        mat_w = obj.matrix_world
        # Build BVHTree in world space for exterior outward-raycast lock on baseline
        bvh = None
        if compute_exterior_lock and len(me.polygons) > 0:
            verts_w = [mat_w @ v.co for v in me.vertices]
            polys_idx = [tuple(p.vertices) for p in me.polygons]
            bvh = BVHTree.FromPolygons(verts_w, polys_idx, all_triangles=False)

        poly_map: dict[tuple, list[dict[str, Any]]] = {}
        exterior_locked: dict[tuple, list[dict[str, Any]]] = {}
        all_polys: list[dict[str, Any]] = []

        for poly in me.polygons:
            sig = _poly_signature(obj, poly, uv_data)
            all_polys.append(sig)
            poly_map.setdefault(sig["v_key"], []).append(sig)

            if compute_exterior_lock:
                is_ext = False
                reason = ""
                if _is_exterior_material_name(sig["mat_name"]):
                    is_ext = True
                    reason = "exterior_material"
                elif bvh is not None and abs(sig["normal"][2]) < 0.55 and sig["area"] >= 0.02:
                    # Outward 3-ray fan: if all 3 rays escape freely to outside air, this is an exterior facade wall
                    c_vec = mathutils.Vector(sig["center"])
                    n_vec = mathutils.Vector(sig["normal"])
                    up = mathutils.Vector((0.0, 0.0, 1.0))
                    tan = n_vec.cross(up)
                    if tan.length > 1e-4:
                        tan.normalize()
                        rays = [
                            n_vec,
                            (n_vec + 0.21 * tan).normalized(),
                            (n_vec - 0.21 * tan).normalized(),
                        ]
                    else:
                        rays = [n_vec]
                    origin = c_vec + n_vec * 0.06
                    escaped_all = True
                    for rdir in rays:
                        hit_loc, _hn, _hi, _dist = bvh.ray_cast(origin, rdir, 40.0)
                        if hit_loc is not None:
                            escaped_all = False
                            break
                    if escaped_all:
                        is_ext = True
                        reason = "outer_shell_facade"

                if is_ext:
                    sig["ext_reason"] = reason
                    exterior_locked.setdefault(sig["v_key"], []).append(sig)

        snapshot["objects"][obj.name] = {
            "poly_count": len(me.polygons),
            "vert_count": len(me.vertices),
            "invalid": invalid,
            "poly_map": poly_map,
            "exterior_locked": exterior_locked,
            "exterior_locked_count": sum(len(v) for v in exterior_locked.values()),
            "all_polys": all_polys,
        }

    return snapshot


def evaluate_guard(args: argparse.Namespace) -> dict[str, Any]:
    base_path = pathlib.Path(args.baseline)
    cand_path = pathlib.Path(args.candidate)

    base = _snapshot_blend(base_path, compute_exterior_lock=True)
    cand = _snapshot_blend(cand_path, compute_exterior_lock=False)

    violations: list[dict[str, Any]] = []
    allowed_objs = set(args.allowed_object) if args.allowed_object else set(base["object_names"])

    # 1. Cross-object isolation check: no unexpected added/removed objects
    base_set = set(base["object_names"])
    cand_set = set(cand["object_names"])
    added_objs = sorted(cand_set - base_set)
    removed_objs = sorted(base_set - cand_set)
    if added_objs or removed_objs:
        violations.append({
            "code": "CROSS_OBJECT_VIOLATION",
            "detail": f"Mesh object set drifted. added={added_objs}, removed={removed_objs}",
        })

    # 2. Existing material texture immutability check (never silently rewire an existing material's image texture)
    for mat_name, base_imgs in base["materials"].items():
        if mat_name in cand["materials"] and cand["materials"][mat_name] != base_imgs:
            violations.append({
                "code": "MATERIAL_DATABLOCK_MUTATION",
                "detail": f"Existing material '{mat_name}' image nodes changed: {base_imgs} -> {cand['materials'][mat_name]}",
            })

    edit_center = None
    if args.edit_center_x is not None and args.edit_center_y is not None and args.edit_center_z is not None and args.edit_radius is not None:
        edit_center = mathutils.Vector((args.edit_center_x, args.edit_center_y, args.edit_center_z))

    total_exterior_locked = 0
    total_exterior_changed = 0
    total_deleted = 0
    total_added = 0
    total_mat_changed = 0
    total_uv_changed = 0
    out_of_zone_changes = 0
    object_reports: dict[str, Any] = {}

    for obj_name in sorted(base_set & cand_set):
        bo = base["objects"][obj_name]
        co = cand["objects"][obj_name]

        if co["invalid"]:
            violations.append({
                "code": "INVALID_MESH",
                "object": obj_name,
                "detail": f"Candidate mesh '{obj_name}' failed mesh.validate().",
            })

        b_pm = bo["poly_map"]
        c_pm = co["poly_map"]

        # Check every exterior-locked polygon is preserved 100% verbatim (geometry + material + UV)
        ext_locked_count = bo["exterior_locked_count"]
        total_exterior_locked += ext_locked_count
        ext_violations_sample: list[dict[str, Any]] = []
        ext_changed_obj = 0

        for v_key, b_ext_list in bo["exterior_locked"].items():
            c_list = c_pm.get(v_key, [])
            # Match multiset of (mat_name, uv_key)
            c_avail = [(x["mat_name"], x["uv_key"]) for x in c_list]
            for b_sig in b_ext_list:
                pair = (b_sig["mat_name"], b_sig["uv_key"])
                if pair in c_avail:
                    c_avail.remove(pair)
                else:
                    ext_changed_obj += 1
                    if len(ext_violations_sample) < 8:
                        ext_violations_sample.append({
                            "poly_index": b_sig["index"],
                            "reason": b_sig.get("ext_reason", ""),
                            "center": [round(x, 3) for x in b_sig["center"]],
                            "base_mat": b_sig["mat_name"],
                            "cand_mats": [x["mat_name"] for x in c_list],
                        })

        total_exterior_changed += ext_changed_obj
        if ext_changed_obj > 0:
            violations.append({
                "code": "EXTERIOR_FACADE_LOCK_VIOLATION",
                "object": obj_name,
                "count": ext_changed_obj,
                "sample": ext_violations_sample,
                "detail": f"{ext_changed_obj} exterior-locked polygons on '{obj_name}' were deleted, re-textured, or UV-modified.",
            })

        # Compute deleted, added, material-changed, UV-changed polygons
        del_obj = 0
        add_obj = 0
        mat_chg_obj = 0
        uv_chg_obj = 0
        ooz_obj = 0

        all_vkeys = set(b_pm.keys()) | set(c_pm.keys())
        for vk in all_vkeys:
            bl = b_pm.get(vk, [])
            cl = c_pm.get(vk, [])
            if len(bl) == len(cl) == 1:
                b0, c0 = bl[0], cl[0]
                changed = False
                if b0["mat_name"] != c0["mat_name"]:
                    mat_chg_obj += 1
                    changed = True
                elif b0["uv_key"] != c0["uv_key"]:
                    uv_chg_obj += 1
                    changed = True
                if changed and edit_center is not None:
                    dist = (mathutils.Vector(b0["center"]) - edit_center).length
                    if dist > float(args.edit_radius):
                        ooz_obj += 1
            else:
                if len(bl) > len(cl):
                    del_obj += len(bl) - len(cl)
                    if edit_center is not None:
                        for b0 in bl:
                            if (mathutils.Vector(b0["center"]) - edit_center).length > float(args.edit_radius):
                                ooz_obj += 1
                                break
                elif len(cl) > len(bl):
                    add_obj += len(cl) - len(bl)
                    if edit_center is not None:
                        for c0 in cl:
                            if (mathutils.Vector(c0["center"]) - edit_center).length > float(args.edit_radius):
                                ooz_obj += 1
                                break

        if obj_name not in allowed_objs and (del_obj or add_obj or mat_chg_obj or uv_chg_obj):
            violations.append({
                "code": "CROSS_OBJECT_VIOLATION",
                "object": obj_name,
                "detail": f"Unauthorized object '{obj_name}' was modified (del={del_obj}, add={add_obj}, mat={mat_chg_obj}, uv={uv_chg_obj}).",
            })

        total_deleted += del_obj
        total_added += add_obj
        total_mat_changed += mat_chg_obj
        total_uv_changed += uv_chg_obj
        out_of_zone_changes += ooz_obj

        object_reports[obj_name] = {
            "polys_before": bo["poly_count"],
            "polys_after": co["poly_count"],
            "exterior_locked_faces": ext_locked_count,
            "exterior_faces_changed": ext_changed_obj,
            "deleted_faces": del_obj,
            "added_faces": add_obj,
            "material_changed_faces": mat_chg_obj,
            "uv_changed_faces": uv_chg_obj,
            "out_of_zone_changes": ooz_obj,
        }

    if total_deleted > args.max_deleted_faces:
        violations.append({
            "code": "BUDGET_EXCEEDED_DELETED_FACES",
            "detail": f"Deleted {total_deleted} faces > max allowed {args.max_deleted_faces}.",
        })
    if total_added > args.max_added_faces:
        violations.append({
            "code": "BUDGET_EXCEEDED_ADDED_FACES",
            "detail": f"Added {total_added} faces > max allowed {args.max_added_faces}.",
        })
    if total_mat_changed > args.max_material_changed_faces:
        violations.append({
            "code": "BUDGET_EXCEEDED_MATERIAL_CHANGED",
            "detail": f"Material-changed {total_mat_changed} faces > max allowed {args.max_material_changed_faces}.",
        })
    if out_of_zone_changes > 0:
        violations.append({
            "code": "OUT_OF_EDIT_ZONE_VIOLATION",
            "detail": f"{out_of_zone_changes} modified polygons lie outside allowed edit radius {args.edit_radius}m.",
        })

    cand_sha256 = hashlib.sha256(cand_path.read_bytes()).hexdigest()
    receipt = {
        "floor_code": args.floor_code,
        "verdict": "PASS" if not violations else "FAIL",
        "baseline_blend": str(base_path),
        "candidate_blend": str(cand_path),
        "candidate_sha256": cand_sha256,
        "summary": {
            "exterior_locked_faces": total_exterior_locked,
            "exterior_faces_changed": total_exterior_changed,
            "deleted_faces": total_deleted,
            "added_faces": total_added,
            "material_changed_faces": total_mat_changed,
            "uv_changed_faces": total_uv_changed,
            "out_of_zone_changes": out_of_zone_changes,
        },
        "objects": object_reports,
        "violations": violations,
    }
    return receipt


def main() -> int:
    args = parse_args()
    receipt = evaluate_guard(args)
    if args.receipt_out:
        out_p = pathlib.Path(args.receipt_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print("PER_FLOOR_GUARD_JSON:" + json.dumps(receipt))
    return 0 if receipt["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
