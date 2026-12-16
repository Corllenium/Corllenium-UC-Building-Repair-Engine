"""MRE-5. Run from the repository root with python -m tools.v3_engine.solid_rebuilder.verify_zero_error.

Supply a flat JSON object of gate metrics. With --pc1, supply the Blender 5.1
audit as that object and four paths: original/final Sculta inputs in metres
and original/final Blender payloads (verts in metres, faces with v and m).
Use --strict-script for a separate Sculta --strict check of the Stage 2 source.
The audit may supply needle_samples as [q, length_m] pairs instead of a count.
Live measurements replace any supplied Sculta, bbox, parity and cavity values.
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
REQUIRED = ZERO + ("max_fv", "area_ratio", "max_bbox_delta_m", "sculta_watertight")
LIVE = ("sculta_watertight", "max_bbox_delta_m", "buried_cavity_trash", "guard26_passed")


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


def evaluate_zero_error_gate(metrics: Mapping[str, object], *, require_guard26=False) -> ZeroErrorReport:
    """Evaluate unrounded measurements in a fixed order. Missing evidence never passes."""
    accepted, failures, pending, invalid = [], [], [], []
    keys = REQUIRED
    if require_guard26 or "guard26_passed" in metrics:
        keys += ("guard26_passed",)
    for key in keys:
        if key not in metrics:
            pending.append(key)
            continue
        value = metrics[key]
        if key in ("sculta_watertight", "guard26_passed"):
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


def _sculta(before, after):
    if any(str(p).lower().endswith(".fixed.ngon.obj") for p in (before, after)):
        raise ValueError("Unsupported input mesh")
    from tools.v3_engine.sculta_bridge import compare_before_after

    result = compare_before_after(before, after, bbox_tol=.02)
    bounds = []
    for side in ("before", "after"):
        part = result[side]
        if not part["ok"]:
            raise ValueError("Sculta inspection failed")
        coords = part["bbox_min"] + part["bbox_max"]
        if (len(part["bbox_min"]) != 3 or len(part["bbox_max"]) != 3
                or not all(map(_number, coords))
                or any(coords[i] >= coords[i + 3] for i in range(3))):
            raise ValueError("Missing Sculta bounds")
        bounds.append(coords)
    # The bridge rounds its summary to six decimals. Check the source bounds.
    delta = max(abs(a - b) for a, b in zip(*bounds))
    solid = result["after"]
    return dict(max_bbox_delta_m=delta, sculta_watertight=(
        solid["watertight"] is True and solid["non_manifold"] == solid["boundary_edges"] == 0))


def _check_solid(before, after, script):
    metrics = _sculta(before, after)
    if script:
        from tools.v3_engine.sculta_bridge import build_brep_solid

        strict = build_brep_solid(script.read_text(encoding="utf-8-sig"))
        metrics["sculta_watertight"] &= (
            strict["ok"] is True and strict.get("watertight") is True
            and strict.get("non_manifold") == strict.get("boundary_edges") == 0)
    return metrics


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
    parser.add_argument("--pc1", nargs=4, type=Path,
                        metavar=("BEFORE_MESH", "AFTER_MESH", "BEFORE_JSON", "AFTER_JSON"))
    parser.add_argument("--strict-script", type=Path)
    args = parser.parse_args(argv)
    if args.strict_script and not args.pc1:
        parser.error("--strict-script requires --pc1")
    try:
        metrics = _read(args.audit)
        if "needle_samples" in metrics:
            samples = metrics["needle_samples"]
            if not isinstance(samples, list) or not samples:
                raise ValueError("Expected nonempty needle_samples of [q, length_m]")
            count = sum(is_needle_sliver(*sample) for sample in samples)
            if "needle_slivers" in metrics and metrics["needle_slivers"] != count:
                raise ValueError("Inconsistent needle count")
            metrics["needle_slivers"] = count
    except (OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    if args.pc1:
        for key in LIVE:
            metrics.pop(key, None)
        for run, paths in ((_check_solid, (*args.pc1[:2], args.strict_script)),
                           (_embree, args.pc1[2:])):
            try:
                metrics.update(run(*paths))
            except (OSError, ImportError, ValueError, KeyError, TypeError, RuntimeError,
                    IndexError, subprocess.SubprocessError) as exc:
                print(f"{run.__name__} pending: {exc}", file=sys.stderr)
    report = evaluate_zero_error_gate(metrics, require_guard26=bool(args.pc1))
    print(report.to_json())
    return 2 if report.pending or report.invalid else int(not report.passed)


if __name__ == "__main__":
    sys.exit(main())
