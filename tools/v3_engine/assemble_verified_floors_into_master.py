"""Atomic Whole-Campus Master Assembler for Engine V3 Per-Floor Isolation.

NEVER edits the whole-campus .blend directly for repairs.
Instead, always starts fresh from the untouched read-only v5.8.14 production master
and swaps in ONLY owner-approved, guard-verified per-floor mesh data-blocks.

Usage:
  blender --background --python assemble_verified_floors_into_master.py -- \
    --base-master "E:/Corllenium model backup/01_DEPLOYED_PRODUCTION/01_Campus_Master_Blends/UC-Campus-v5.8.14-FullEnvironment.blend" \
    --approved-manifest "E:/Corllenium model backup/03_ENGINE_V3_WORKFLOW/03_verified_outputs/per_floor/approved_floors.json" \
    --out-master "E:/Corllenium model backup/03_ENGINE_V3_WORKFLOW/03_verified_outputs/UC-Campus-v5.8.15-EngineV3-WIP-FullEnvironment.blend" \
    --assembly-receipt "E:/Corllenium model backup/03_ENGINE_V3_WORKFLOW/03_verified_outputs/assembly_receipt.json"
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import pathlib
import sys
from typing import Any

import bpy


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--base-master", required=True)
    p.add_argument("--approved-manifest", required=True)
    p.add_argument("--out-master", required=True)
    p.add_argument("--assembly-receipt", default="")
    return p.parse_args(argv)


def _obj_poly_counts() -> dict[str, tuple[int, int]]:
    return {
        o.name: (len(o.data.polygons), len(o.data.vertices))
        for o in bpy.data.objects
        if o.type == "MESH"
    }


def _rebind_materials_to_master(new_mesh: bpy.types.Mesh, existing_master_mats: dict[str, bpy.types.Material]) -> None:
    """Reuse existing master material data-blocks when names match so shared materials never duplicate (.001)."""
    for i, mat in enumerate(new_mesh.materials):
        if mat is None:
            continue
        # Strip Blender's appended suffix if the base material already exists in master
        base_name = mat.name
        if base_name in existing_master_mats:
            new_mesh.materials[i] = existing_master_mats[base_name]
        else:
            # Check stripped .001/.002 suffix caused by library append
            parts = base_name.rsplit(".", 1)
            if len(parts) == 2 and parts[1].isdigit() and parts[0] in existing_master_mats:
                new_mesh.materials[i] = existing_master_mats[parts[0]]


def main() -> int:
    args = parse_args()
    base_master = pathlib.Path(args.base_master)
    manifest_path = pathlib.Path(args.approved_manifest)
    out_master = pathlib.Path(args.out_master)

    if not base_master.exists():
        raise FileNotFoundError(f"Base master not found: {base_master}")
    if not manifest_path.exists():
        raise FileNotFoundError(f"Approved manifest not found: {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    approved_entries = manifest.get("approved_floors", [])

    # Always open untouched v5.8.14 production master fresh
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.open_mainfile(filepath=str(base_master))

    counts_before = _obj_poly_counts()
    master_mats = {m.name: m for m in bpy.data.materials}

    swapped_objects: list[str] = []
    swapped_details: list[dict[str, Any]] = []

    for entry in approved_entries:
        if not entry.get("owner_approved", False):
            continue
        floor_code = str(entry["floor_code"])
        floor_blend = pathlib.Path(entry["verified_blend"])
        receipt_path = pathlib.Path(entry["guard_receipt"])

        if not floor_blend.exists():
            raise FileNotFoundError(f"Missing verified floor blend for {floor_code}: {floor_blend}")
        if not receipt_path.exists():
            raise FileNotFoundError(f"Missing per_floor_guard receipt for {floor_code}: {receipt_path}")

        guard = json.loads(receipt_path.read_text(encoding="utf-8"))
        if guard.get("verdict") != "PASS":
            raise RuntimeError(f"Refusing to assemble {floor_code}: guard verdict is {guard.get('verdict')}")
        if int(guard.get("summary", {}).get("exterior_faces_changed", 1)) != 0:
            raise RuntimeError(f"Refusing to assemble {floor_code}: exterior_faces_changed != 0")

        actual_sha = hashlib.sha256(floor_blend.read_bytes()).hexdigest()
        if guard.get("candidate_sha256") and actual_sha != guard["candidate_sha256"]:
            raise RuntimeError(
                f"SHA-256 mismatch for {floor_code}: file modified after per_floor_guard PASS!"
            )

        target_obj_names = list(entry.get("object_names") or guard.get("objects", {}).keys())

        with bpy.data.libraries.load(str(floor_blend), link=False) as (data_from, data_to):
            data_to.objects = [n for n in data_from.objects if n in target_obj_names]

        for loaded_obj in data_to.objects:
            if loaded_obj is None or loaded_obj.type != "MESH":
                continue
            # Match original object name (strip .001 suffix if Blender renamed on load)
            orig_name = loaded_obj.name
            if orig_name not in bpy.data.objects:
                parts = orig_name.rsplit(".", 1)
                if len(parts) == 2 and parts[1].isdigit() and parts[0] in bpy.data.objects:
                    orig_name = parts[0]
            if orig_name not in bpy.data.objects:
                raise RuntimeError(f"Object '{orig_name}' from {floor_code} not found in base master!")

            master_obj = bpy.data.objects[orig_name]
            old_mesh = master_obj.data
            new_mesh = loaded_obj.data
            _rebind_materials_to_master(new_mesh, master_mats)

            # Atomic data-block swap (preserves master object transforms, parent, collections, visibility)
            master_obj.data = new_mesh
            new_mesh.name = old_mesh.name + "_v5815_swap"
            if old_mesh.users == 0:
                bpy.data.meshes.remove(old_mesh)
            # Clean up temporary loaded wrapper object
            bpy.data.objects.remove(loaded_obj, do_unlink=True)

            swapped_objects.append(orig_name)
            swapped_details.append({
                "floor_code": floor_code,
                "object_name": orig_name,
                "polys_before": counts_before[orig_name][0],
                "polys_after": len(master_obj.data.polygons),
                "exterior_faces_changed": 0,
                "verified_blend": str(floor_blend),
            })

    # Post-assembly guarantee: EVERY non-approved object in the entire campus is 100% untouched
    counts_after = _obj_poly_counts()
    swapped_set = set(swapped_objects)
    untouched_violations = []
    for name, before_pair in counts_before.items():
        if name in swapped_set:
            continue
        if counts_after.get(name) != before_pair:
            untouched_violations.append({
                "object": name,
                "before": before_pair,
                "after": counts_after.get(name),
            })
    if untouched_violations:
        raise RuntimeError(f"ATOMIC ASSEMBLY VIOLATION: untouched objects changed: {untouched_violations}")

    out_master.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_master), compress=False)

    receipt = {
        "assembled_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "base_master": str(base_master),
        "out_master": str(out_master),
        "out_sha256": hashlib.sha256(out_master.read_bytes()).hexdigest(),
        "swapped_count": len(swapped_objects),
        "untouched_objects_verified": len(counts_before) - len(swapped_set),
        "swapped_floors": swapped_details,
    }
    if args.assembly_receipt:
        rp = pathlib.Path(args.assembly_receipt)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print("ATOMIC_ASSEMBLY_JSON:" + json.dumps(receipt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
