"""MRE-5. Run from the repository root with python -m tools.v3_engine.solid_rebuilder.verify_zero_error.

Supply a flat JSON object of unrounded final mesh metrics, including guard26_passed.
Use --pc1 ORIGINAL_JSON FINAL_JSON to refresh Embree parity and cavity counts
from Blender payloads (verts in metres and faces with v and m). Use --blend
to check scene mesh copies and packed images in headless Blender 5.1 against
the audit's packed_image_sha256 map of image name to original SHA-256.
The audit may supply needle_samples as [q, length_m] pairs instead of a count.
Exit codes: 0 pass, 1 measured failure, 2 incomplete or invalid evidence.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import subprocess
import sys
from typing import Mapping


ZERO = ("open_edges", "non_manifold", "cracks_or_tjunctions", "needle_slivers",
        "coplanar_same_mat_edges", "concave_faces", "flicker", "reversed_normals",
        "buried_cavity_trash")
REQUIRED = ZERO + ("max_fv", "area_ratio", "max_bbox_delta_m", "mesh_validate_clean", "packed_images_intact", "guard26_passed")
BLENDER_FLAGS = ("mesh_validate_clean", "packed_images_intact")


@dataclass(frozen=True)
class ZeroErrorReport:
    metrics: tuple[tuple[str, int | float | bool], ...]
    failures: tuple[str, ...]
    pending: tuple[str, ...]
    invalid: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not (self.failures or self.pending or self.invalid)

    def to_json(self) -> str:
        return json.dumps(dict(metrics=dict(self.metrics), passed=self.passed,
                               failures=self.failures, pending=self.pending, invalid=self.invalid),
                          sort_keys=True, allow_nan=False)


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def is_needle_sliver(q: float, length_m: float) -> bool:
    if not all(_number(v) and v >= 0 for v in (q, length_m)):
        raise ValueError("Needle samples require finite nonnegative quality and length")
    return q < 0.05 and length_m > 0.5


def evaluate_zero_error_gate(metrics: Mapping[str, object]) -> ZeroErrorReport:
    """Evaluate unrounded measurements in a fixed order. Missing evidence never passes."""
    accepted, failures, pending, invalid = [], [], [], []
    for key in REQUIRED:
        if key not in metrics:
            pending.append(key)
            continue
        value = metrics[key]
        if key in BLENDER_FLAGS or key == "guard26_passed":
            valid = type(value) is bool
            passed = value is True
        elif key in ("area_ratio", "max_bbox_delta_m"):
            valid = _number(value) and value >= 0
            passed = valid and (value >= .998 if key == "area_ratio" else value <= .02)
        else:
            valid = type(value) is int and value >= 0
            passed = valid and (value <= 4 if key == "max_fv" else value == 0)
        if not valid:
            invalid.append(key)
            continue
        accepted.append((key, value))
        if not passed:
            failures.append(key)
    return ZeroErrorReport(tuple(accepted), tuple(failures), tuple(pending), tuple(invalid))


def _read(path):
    data = path.read_text(encoding="utf-8-sig")
    obj = json.loads(data)
    if not isinstance(obj, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return obj


# Run only inside Blender. Validate copies because Mesh.validate can repair data.
_BLENDER_CHECK = """
import bpy, hashlib, json
if bpy.app.version[:2] != (5, 1):
    raise RuntimeError("Expected Blender 5.1")
meshes = {obj.data for obj in bpy.context.scene.objects
          if obj.type == "MESH"}
if not meshes or any(not mesh.polygons for mesh in meshes):
    raise RuntimeError("No usable mesh")
clean = True
for mesh in meshes:
    copy = mesh.copy()
    try:
        if copy.validate():
            clean = False
    finally:
        bpy.data.meshes.remove(copy)
packed = {image.name: hashlib.sha256(image.packed_file.data).hexdigest()
          for image in bpy.data.images if image.packed_file and image.packed_file.size}
print("MRE5=" + json.dumps([clean, packed]))
"""


def _blender(executable, blend, expected):
    if (not isinstance(expected, dict) or not expected
            or not all(isinstance(d, str) and len(d) == 64 for d in expected.values())):
        raise ValueError("Missing reference packed_image_sha256 map")
    result = subprocess.run(
        [executable, "--background", "--factory-startup", "--disable-autoexec",
         str(blend.resolve()), "--python-exit-code", "1", "--python-expr", _BLENDER_CHECK],
        capture_output=True, text=True, check=True,
    )
    lines = [line[5:] for line in result.stdout.splitlines() if line.startswith("MRE5=")]
    if len(lines) != 1:
        raise ValueError("Missing or ambiguous Blender report")
    clean, packed = json.loads(lines[0])
    intact = all(name in packed and packed[name] == digest for name, digest in expected.items())
    return dict(mesh_validate_clean=clean, packed_images_intact=intact)


def _embree(original, final):
    before, after = _read(original), _read(final)
    import numpy as np
    from engine.vis.exposure import compute_side_exposure
    from engine.vis.interior import IN_PER_M, _tri_geom, buried_cavity_mask, interior_visibility
    from tools.v3_engine.embree_cavity_guard import (
        _triangulate_payload, verify_final_vs_original_v1_guard,
    )

    pos, tris, _, parents = _triangulate_payload(after)
    ok = _tri_geom(pos, tris)[3]
    if not len(tris) or not ok.all() or len(np.unique(parents)) != len(after["faces"]):
        raise ValueError("Incomplete or degenerate final geometry")
    inches = (pos - (pos.min(axis=0) + pos.max(axis=0)) / 2) * IN_PER_M
    front, back = compute_side_exposure(inches, tris, ok, n_dirs=128)
    interior, probes = interior_visibility(inches, tris, ok)
    if not np.isfinite(front + back).all():
        raise ValueError("Missing exterior visibility evidence")
    if not probes:
        raise ValueError("No walkable interior probes")
    # A visible triangle protects its entire source polygon.
    buried = np.ones(len(after["faces"]), dtype=bool)
    np.logical_and.at(buried, parents, buried_cavity_mask(front + back, interior))
    parity = verify_final_vs_original_v1_guard(before, after)
    return dict(buried_cavity_trash=int(buried.sum()), guard26_passed=parity["guard26_passed"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("--pc1", nargs=2, type=Path, metavar=("BEFORE_JSON", "AFTER_JSON"))
    parser.add_argument("--blend", type=Path)
    parser.add_argument("--blender", default="blender", help="Blender 5.1 executable")
    args = parser.parse_args(argv)
    try:
        metrics = _read(args.audit)
        if "needle_samples" in metrics:
            samples = metrics["needle_samples"]
            if not isinstance(samples, list) or not samples:
                raise ValueError("Expected nonempty needle_samples of [q, length_m]")
            count = sum(is_needle_sliver(*sample) for sample in samples)
            if "needle_slivers" in metrics and (
                    type(metrics["needle_slivers"]) is not int or metrics["needle_slivers"] != count):
                raise ValueError("Inconsistent needle count")
            metrics["needle_slivers"] = count
    except (OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    checks = []
    if args.blend:
        checks.append((_blender, (args.blender, args.blend, metrics.get("packed_image_sha256")),
                       BLENDER_FLAGS))
    if args.pc1:
        checks.append((_embree, args.pc1, ("buried_cavity_trash", "guard26_passed")))
    for run, inputs, keys in checks:
        for key in keys:
            metrics.pop(key, None)
        try:
            metrics.update(run(*inputs))
        except (OSError, ImportError, ValueError, KeyError, TypeError, RuntimeError,
                IndexError, MemoryError, subprocess.SubprocessError) as exc:
            print(f"{run.__name__} pending: {exc}", file=sys.stderr)
    report = evaluate_zero_error_gate(metrics)
    print(report.to_json())
    return 2 if report.pending or report.invalid else int(not report.passed)


if __name__ == "__main__":
    sys.exit(main())
