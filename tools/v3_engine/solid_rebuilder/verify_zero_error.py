"""MRE-5: Pure Blender 5.1 Zero-Error Verification Gate + Embree 26-View & Blender 8-View Parity.

Run from the repository root with:
  1) Pure-Python / JSON gate mode (cloud-testable, zero native deps required):
       python -m tools.v3_engine.solid_rebuilder.verify_zero_error AUDIT.json
         [--blend FLOOR.blend --blender PATH] [--pc1 BEFORE.json AFTER.json]
  2) Direct PC 1 Pure Blender 5.1 + Embree Maker != Checker mode (NO Sculta):
       python -m tools.v3_engine.solid_rebuilder.verify_zero_error
         --measure-blend FLOOR.blend [--source-obj READONLY_04.obj]
         [--blueprint STAGE1.blueprint.json] [--expected-sha256 STAGE3.metrics.json]
         [--qa-dir OUT_PNG_DIR --qa-views 8] [--report-out OUT_REPORT.json]
         [--blender "C:/Program Files/Blender Foundation/Blender 5.1/blender.exe"]

Exit codes: 0 pass, 1 measured failure, 2 incomplete or invalid evidence.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Mapping, Sequence


ZERO = (
    "open_edges",
    "non_manifold",
    "cracks_or_tjunctions",
    "needle_slivers",
    "coplanar_same_mat_edges",
    "concave_faces",
    "flicker",
    "reversed_normals",
    "buried_cavity_trash",
)
REQUIRED = ZERO + (
    "max_fv",
    "area_ratio",
    "max_bbox_delta_m",
    "mesh_validate_clean",
    "packed_images_intact",
    "guard26_passed",
)
BLENDER_FLAGS = ("mesh_validate_clean", "packed_images_intact")

DEFAULT_BLENDER_EXE = r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe"

_PROTECTED_TOKENS = (
    "04-corllenium-building-model-repair",
    "01_deployed_production",
    "uc_v58_cleanreview",
    "gym_enginev2.blend",
    "archi_enginev2.blend",
)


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
        return json.dumps(
            dict(
                metrics=dict(self.metrics),
                passed=self.passed,
                failures=self.failures,
                pending=self.pending,
                invalid=self.invalid,
            ),
            sort_keys=True,
            allow_nan=False,
        )


def check_protected_output_path(path: str | Path) -> Path:
    """Refuse writing artifacts/reports into read-only 04 or deployed production archives."""
    resolved = Path(path).resolve()
    norm = str(resolved).replace("\\", "/").lower()
    for token in _PROTECTED_TOKENS:
        if token in norm:
            raise ValueError(f"Refusing to write into protected read-only path: {resolved}")
    return resolved


def _number(value: object) -> bool:
    return type(value) is int or (type(value) is float and math.isfinite(value))


def is_needle_sliver(q: float, length_m: float) -> bool:
    if not all(_number(v) and v >= 0 for v in (q, length_m)):
        raise ValueError("Needle samples require finite nonnegative quality and length")
    return q < 0.05 and length_m > 0.5


def enforce_exterior_preservation_rule(
    guard26_totals: Mapping[str, Any] | None,
    *,
    max_material_change_ratio: float = 1e-4,
    max_moved_ratio: float = 1e-4,
    max_grown_ratio: float = 1e-4,
) -> dict[str, Any]:
    """Binding Owner Hard Rule (2026-12-17): NEVER destroy exterior facade faces,
    original architectural form (windows, doorways, oblique walls, railings, stairs),
    or original texture/UV placement while repairing topology errors.

    Every Engine V3 script must check this gate against the untouched source mesh.
    """
    if not isinstance(guard26_totals, Mapping) or not guard26_totals:
        return {
            "passed": False,
            "violations": ["missing_guard26_totals"],
            "model_px": 0,
            "holes_px": None,
            "fragment_removed_px": None,
            "material_changed_ratio": None,
            "moved_other_ratio": None,
            "grown_ratio": None,
        }

    model_px = int(guard26_totals.get("model_px") or 0)
    holes = int(guard26_totals.get("holes") or 0)
    frag_rem = int(guard26_totals.get("fragment_removed") or 0)
    mat_chg = int(guard26_totals.get("material_changed") or 0)
    moved = int(guard26_totals.get("moved_other") or 0)
    grown = int(guard26_totals.get("grown") or 0)

    denom = max(model_px, 1)
    mat_ratio = mat_chg / denom
    moved_ratio = moved / denom
    grown_ratio = grown / denom

    violations: list[str] = []
    if model_px <= 0:
        violations.append("invalid_model_px")
    if holes > 0:
        violations.append(f"exterior_facade_destroyed:holes={holes}px")
    if frag_rem > 0:
        violations.append(f"visible_fragment_deleted:fragment_removed={frag_rem}px")
    if mat_ratio > max_material_change_ratio:
        violations.append(
            f"original_textures_destroyed:material_changed={mat_chg}px ({mat_ratio * 100:.4f}% > {max_material_change_ratio * 100:.4f}%)"
        )
    if moved_ratio > max_moved_ratio:
        violations.append(
            f"original_form_shifted:moved_other={moved}px ({moved_ratio * 100:.4f}% > {max_moved_ratio * 100:.4f}%)"
        )
    if grown_ratio > max_grown_ratio:
        violations.append(
            f"openings_or_exterior_grown:grown={grown}px ({grown_ratio * 100:.4f}% > {max_grown_ratio * 100:.4f}%)"
        )

    return {
        "passed": len(violations) == 0,
        "violations": violations,
        "model_px": model_px,
        "holes_px": holes,
        "fragment_removed_px": frag_rem,
        "material_changed_px": mat_chg,
        "material_changed_ratio": round(mat_ratio, 8),
        "moved_other_px": moved,
        "moved_other_ratio": round(moved_ratio, 8),
        "grown_px": grown,
        "grown_ratio": round(grown_ratio, 8),
    }


def enforce_solid_zero_error_hard_gate(
    metrics: Mapping[str, Any] | None,
    exterior_preservation_hard_rule: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Binding Stage 4 Hard Gate (Milestone A): reject any build automatically unless
    ALL THREE invariants pass simultaneously:
      1. `exterior_preservation_hard_rule["passed"] is True`
      2. `metrics["open_edges"] == 0`
      3. `metrics["buried_cavity_trash"] == 0`
    """
    m = metrics if isinstance(metrics, Mapping) else {}
    ext = exterior_preservation_hard_rule if isinstance(exterior_preservation_hard_rule, Mapping) else {}

    ext_passed = ext.get("passed") is True
    open_edges = m.get("open_edges")
    buried_cavity_trash = m.get("buried_cavity_trash")

    open_ok = type(open_edges) is int and open_edges == 0
    buried_ok = type(buried_cavity_trash) is int and buried_cavity_trash == 0

    violations: list[str] = []
    if not ext_passed:
        ext_viols = ext.get("violations")
        detail = ",".join(str(v) for v in ext_viols) if isinstance(ext_viols, (list, tuple)) and ext_viols else "failed"
        violations.append(f"exterior_preservation_hard_rule_failed:{detail}")
    if not open_ok:
        violations.append(f"open_edges_nonzero:{open_edges}")
    if not buried_ok:
        violations.append(f"buried_cavity_trash_nonzero:{buried_cavity_trash}")

    return {
        "passed": len(violations) == 0,
        "violations": violations,
        "exterior_preservation_passed": ext_passed,
        "open_edges": open_edges if type(open_edges) is int else None,
        "buried_cavity_trash": buried_cavity_trash if type(buried_cavity_trash) is int else None,
    }


def build_dashboard_12_error_summary(
    metrics: Mapping[str, Any],
    embree_diag: Mapping[str, Any] | None = None,
    *,
    total_coplanar_same_mat_edges: int | None = None,
) -> dict[str, int | None]:
    """Map Stage 4 measurements 1:1 to all 12 Siege Dashboard Error & Flat-Surface Filter rows."""
    g26 = (embree_diag or {}).get("guard26_totals") if isinstance(embree_diag, Mapping) else None
    g26 = g26 if isinstance(g26, Mapping) else {}
    return {
        "flicker_diff": int(metrics["flicker"]) if "flicker" in metrics else None,
        "flicker_same": 0 if "flicker" in metrics else None,
        "hidden_inside": int(metrics["buried_cavity_trash"]) if "buried_cavity_trash" in metrics else None,
        "reversed": int(metrics["reversed_normals"]) if "reversed_normals" in metrics else None,
        "loose_slivers": int(metrics["needle_slivers"]) if "needle_slivers" in metrics else None,
        "open_edges": int(metrics["open_edges"]) if "open_edges" in metrics else None,
        "cracks_tjunc": int(metrics["cracks_or_tjunctions"]) if "cracks_or_tjunctions" in metrics else None,
        "missing_outer_facade": int(g26["holes"]) if "holes" in g26 else None,
        "missing_interior_visible": int(g26["fragment_removed"]) if "fragment_removed" in g26 else None,
        "torn_outer_seams": int(g26["edge_flicker_hole"]) if "edge_flicker_hole" in g26 else None,
        "gridlines_flat_surface": (
            int(metrics["coplanar_same_mat_edges"]) if "coplanar_same_mat_edges" in metrics else None
        ),
        "gridlines_flat_surface_total": (
            int(total_coplanar_same_mat_edges) if total_coplanar_same_mat_edges is not None else None
        ),
        "internal_surface_lines_tseams": int(metrics["non_manifold"]) if "non_manifold" in metrics else None,
    }


def evaluate_zero_error_gate(metrics: Mapping[str, object]) -> ZeroErrorReport:
    """Evaluate unrounded measurements in a fixed order. Missing evidence never passes."""
    accepted: list[tuple[str, int | float | bool]] = []
    failures: list[str] = []
    pending: list[str] = []
    invalid: list[str] = []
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
            passed = valid and (value >= 0.998 if key == "area_ratio" else value <= 0.02)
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


def _read(path: Path) -> dict[str, Any]:
    data = path.read_text(encoding="utf-8-sig")
    obj = json.loads(data)
    if not isinstance(obj, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return obj


# ---------------------------------------------------------------------------
# Pure-Python Read-Only OBJ Payload Loader & Material Alignment
# ---------------------------------------------------------------------------

def _newell_normal_and_area(pts: Sequence[Sequence[float]]) -> tuple[tuple[float, float, float], float]:
    k = len(pts)
    if k < 3:
        return (0.0, 0.0, 0.0), 0.0
    nx = ny = nz = 0.0
    for i in range(k):
        x1, y1, z1 = pts[i]
        x2, y2, z2 = pts[(i + 1) % k]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-12:
        return (0.0, 0.0, 0.0), 0.0
    return (nx / length, ny / length, nz / length), 0.5 * length


def load_obj_payload(
    obj_path: str | Path,
    *,
    axis_normalized: str | None = None,
) -> dict[str, Any]:
    """Strictly read-only Wavefront OBJ parser returning payload + bbox + total_area_m2."""
    path = Path(obj_path)
    verts: list[list[float]] = []
    faces: list[dict[str, Any]] = []
    materials: list[str] = ["default"]
    mat_idx: dict[str, int] = {"default": 0}
    cur_mat = 0
    bmin = [math.inf, math.inf, math.inf]
    bmax = [-math.inf, -math.inf, -math.inf]
    rotate_yup = axis_normalized == "y_up_to_z_up"

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("v "):
                parts = line.split()
                if len(parts) >= 4:
                    x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                    if rotate_yup:
                        # Right-handed Y-UP -> Z-UP matching blueprint_extractor._normalize_up_axis
                        x, y, z = x, -z, y
                    verts.append([x, y, z])
                    if x < bmin[0]: bmin[0] = x
                    if y < bmin[1]: bmin[1] = y
                    if z < bmin[2]: bmin[2] = z
                    if x > bmax[0]: bmax[0] = x
                    if y > bmax[1]: bmax[1] = y
                    if z > bmax[2]: bmax[2] = z
            elif line.startswith("usemtl "):
                name = line[7:].strip() or "default"
                if name not in mat_idx:
                    mat_idx[name] = len(materials)
                    materials.append(name)
                cur_mat = mat_idx[name]
            elif line.startswith("f "):
                tokens = line.split()[1:]
                if len(tokens) < 3:
                    continue
                n_v = len(verts)
                idxs: list[int] = []
                for tok in tokens:
                    vi = int(tok.split("/")[0])
                    idxs.append(vi - 1 if vi > 0 else n_v + vi)
                if len(idxs) >= 3:
                    faces.append({"v": idxs, "m": cur_mat})

    total_area = 0.0
    for f in faces:
        _, area = _newell_normal_and_area([verts[i] for i in f["v"]])
        total_area += area

    bbox = None
    if verts:
        bbox = {
            "min": bmin,
            "max": bmax,
            "size": [bmax[i] - bmin[i] for i in range(3)],
        }
    return {
        "materials": materials,
        "verts": verts,
        "faces": faces,
        "world_bbox": bbox,
        "total_area_m2": total_area,
    }


def _strip_blender_suffix(name: str) -> str:
    if len(name) > 4 and name[-4] == "." and name[-3:].isdigit():
        return name[:-4]
    return name


def align_payload_materials(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    blueprint: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Align `after` face material IDs onto `before`'s material table by name/blueprint."""
    before_mats = list(before.get("materials") or [])
    after_mats = list(after.get("materials") or [])
    if not before_mats or not after_mats:
        return dict(after)

    before_lookup: dict[str, int] = {}
    for i, name in enumerate(before_mats):
        before_lookup[str(name)] = i
        before_lookup.setdefault(str(name).lower(), i)

    slot_to_source: dict[str, str] = {}
    if blueprint:
        for slot in blueprint.get("material_slots") or []:
            sn = str(slot.get("slot_name") or "")
            src = str(slot.get("source_material") or "")
            if sn and src:
                slot_to_source[sn] = src
                slot_to_source[sn.lower()] = src

    combined = list(before_mats)
    remap: dict[int, int] = {}
    for ai, aname in enumerate(after_mats):
        an = str(aname)
        base = _strip_blender_suffix(an)
        candidates = (
            an,
            base,
            slot_to_source.get(an, ""),
            slot_to_source.get(base, ""),
            an.lower(),
            base.lower(),
            slot_to_source.get(an.lower(), "").lower(),
            slot_to_source.get(base.lower(), "").lower(),
        )
        matched = None
        for cand in candidates:
            if cand and cand in before_lookup:
                matched = before_lookup[cand]
                break
        if matched is None:
            matched = len(combined)
            combined.append(an)
            before_lookup[an] = matched
        remap[ai] = matched

    new_faces = [{"v": f["v"], "m": remap.get(int(f.get("m", 0)), int(f.get("m", 0)))} for f in after["faces"]]
    return {
        "materials": combined,
        "verts": after["verts"],
        "faces": new_faces,
    }


# ---------------------------------------------------------------------------
# Pure-Python Geometry Defect Detectors (Cloud-Testable, Zero Native Deps)
# ---------------------------------------------------------------------------

def count_tjunctions(
    verts: Sequence[Sequence[float]],
    faces: Sequence[Mapping[str, Any]],
    *,
    tol: float = 1e-3,
    t_margin: float = 1e-3,
    same_component_only: bool = True,
) -> int:
    """Count vertices inside edges. Incomplete object tags retain the global check."""
    if len(verts) == 0 or not faces:
        return 0
    if same_component_only and all(f.get("o") is not None for f in faces):
        groups = defaultdict(list)
        for face in faces:
            groups[face["o"]].append(face["v"])
        total = 0
        for rings in groups.values():
            local = {v: i for i, v in enumerate(dict.fromkeys(v for ring in rings for v in ring))}
            total += count_tjunctions(
                [verts[v] for v in local],
                [{"v": [local[v] for v in ring]} for ring in rings],
                tol=tol, t_margin=t_margin, same_component_only=False,
            )
        return total
    cell = max(tol * 20.0, 0.05)

    # Deduplicate vertex coordinates spatially (within tol/2) to avoid false self-hits
    # on intentionally coincident vertices at shared edges while still catching T-junctions.
    vert_grid: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    for vi, p in enumerate(verts):
        gx = int(math.floor(p[0] / cell))
        gy = int(math.floor(p[1] / cell))
        gz = int(math.floor(p[2] / cell))
        vert_grid[(gx, gy, gz)].append(vi)

    edges: set[tuple[int, int]] = set()
    for f in faces:
        vs = f["v"]
        k = len(vs)
        for i in range(k):
            a, b = int(vs[i]), int(vs[(i + 1) % k])
            if a != b:
                edges.add((a, b) if a < b else (b, a))

    tol2 = tol * tol
    hits: set[tuple[int, int, int]] = set()
    for a, b in edges:
        ax, ay, az = verts[a]
        bx, by, bz = verts[b]
        dx, dy, dz = bx - ax, by - ay, bz - az
        len2 = dx * dx + dy * dy + dz * dz
        if len2 <= tol2:
            continue
        gx0 = int(math.floor((min(ax, bx) - tol) / cell))
        gx1 = int(math.floor((max(ax, bx) + tol) / cell))
        gy0 = int(math.floor((min(ay, by) - tol) / cell))
        gy1 = int(math.floor((max(ay, by) + tol) / cell))
        gz0 = int(math.floor((min(az, bz) - tol) / cell))
        gz1 = int(math.floor((max(az, bz) + tol) / cell))
        # Bound degenerate giant-edge cell explosion
        if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) * (gz1 - gz0 + 1) > 4096:
            # Sample cells along segment
            steps = max(2, int(math.sqrt(len2) / (cell * 0.5)) + 1)
            visited_cells: set[tuple[int, int, int]] = set()
            for s in range(steps + 1):
                u = s / steps
                cx = int(math.floor((ax + u * dx) / cell))
                cy = int(math.floor((ay + u * dy) / cell))
                cz = int(math.floor((az + u * dz) / cell))
                for ox in (-1, 0, 1):
                    for oy in (-1, 0, 1):
                        for oz in (-1, 0, 1):
                            visited_cells.add((cx + ox, cy + oy, cz + oz))
            cell_iter = visited_cells
        else:
            cell_iter = (
                (gx, gy, gz)
                for gx in range(gx0, gx1 + 1)
                for gy in range(gy0, gy1 + 1)
                for gz in range(gz0, gz1 + 1)
            )
        checked_v: set[int] = set()
        for ckey in cell_iter:
            cand_list = vert_grid.get(ckey)
            if not cand_list:
                continue
            for vi in cand_list:
                if vi == a or vi == b or vi in checked_v:
                    continue
                checked_v.add(vi)
                vx, vy, vz = verts[vi]
                rx, ry, rz = vx - ax, vy - ay, vz - az
                t = (rx * dx + ry * dy + rz * dz) / len2
                if t <= t_margin or t >= 1.0 - t_margin:
                    continue
                px, py, pz = ax + t * dx, ay + t * dy, az + t * dz
                ex, ey, ez = vx - px, vy - py, vz - pz
                if ex * ex + ey * ey + ez * ez < tol2:
                    # Ensure vertex is not coincident with either endpoint
                    if (rx * rx + ry * ry + rz * rz) > tol2 and (
                        (vx - bx) ** 2 + (vy - by) ** 2 + (vz - bz) ** 2
                    ) > tol2:
                        hits.add((vi, a, b))
    return len(hits)


def _plane_basis_py(n: tuple[float, float, float]) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    nx, ny, nz = n
    if abs(nx) < 0.9:
        rx, ry, rz = 1.0, 0.0, 0.0
    else:
        rx, ry, rz = 0.0, 1.0, 0.0
    # e1 = normalize(r - (r.n) n)
    dot = rx * nx + ry * ny + rz * nz
    e1x, e1y, e1z = rx - dot * nx, ry - dot * ny, rz - dot * nz
    l1 = math.sqrt(e1x * e1x + e1y * e1y + e1z * e1z)
    e1 = (e1x / l1, e1y / l1, e1z / l1)
    e2 = (
        ny * e1[2] - nz * e1[1],
        nz * e1[0] - nx * e1[2],
        nx * e1[1] - ny * e1[0],
    )
    return e1, e2


def _poly_area_2d(pts: Sequence[tuple[float, float]]) -> float:
    n = len(pts)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        acc += x1 * y2 - x2 * y1
    return 0.5 * acc


def _ensure_ccw_2d(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    return list(reversed(pts)) if _poly_area_2d(pts) < 0.0 else pts


def _clip_convex_2d(
    subject: Sequence[tuple[float, float]],
    clipper: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Pure-Python Sutherland-Hodgman intersection for CCW 2D convex polygons."""
    output = list(subject)
    k = len(clipper)
    for i in range(k):
        if not output:
            return []
        ax, ay = clipper[i]
        bx, by = clipper[(i + 1) % k]
        ex, ey = bx - ax, by - ay

        def inside(pt: tuple[float, float]) -> bool:
            return ex * (pt[1] - ay) - ey * (pt[0] - ax) >= -1e-12

        def intersect(p1: tuple[float, float], p2: tuple[float, float]) -> tuple[float, float]:
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            denom = ex * dy - ey * dx
            if abs(denom) < 1e-15:
                return p2
            t = ((ax - p1[0]) * ey - (ay - p1[1]) * ex) / (-denom)
            return (p1[0] + t * dx, p1[1] + t * dy)

        inp = output
        output = []
        s = inp[-1]
        for e in inp:
            if inside(e):
                if not inside(s):
                    output.append(intersect(s, e))
                output.append(e)
            elif inside(s):
                output.append(intersect(s, e))
            s = e
    return output


def _overlap_area_2d(
    p1: list[tuple[float, float]],
    p2: list[tuple[float, float]],
    shapely_poly_cls: Any = None,
) -> float:
    if shapely_poly_cls is not None:
        try:
            g1 = shapely_poly_cls(p1)
            g2 = shapely_poly_cls(p2)
            if not g1.is_valid:
                g1 = g1.buffer(0)
            if not g2.is_valid:
                g2 = g2.buffer(0)
            return float(g1.intersection(g2).area)
        except Exception:
            pass
    clipped = _clip_convex_2d(_ensure_ccw_2d(p1), _ensure_ccw_2d(p2))
    return abs(_poly_area_2d(clipped))


def count_coplanar_flicker_pairs(
    verts: Sequence[Sequence[float]],
    faces: Sequence[Mapping[str, Any]],
    *,
    plane_tol: float = 2e-3,
    normal_cos: float = 0.999,
    area_tol: float = 1e-4,
) -> dict[str, Any]:
    """Detect coplanar overlapping face pairs.

    - `flicker_pairs` / `overlap_area_m2`: same-normal coplanar overlaps (`n1 . n2 > normal_cos`)
      that cause true Z-fighting flicker.
    - `opposite_normal_kiss_pairs` / `opposite_normal_kiss_area_m2`: opposite-normal flush touches
      (`n1 . n2 < -normal_cos`) between disjoint solid blocks (reported in diagnostics; never
      cause backface-culled Z-fighting, while buried interior faces are separately caught by
      Embree `buried_cavity_trash`).
    """
    if not verts or not faces:
        return {
            "flicker_pairs": 0,
            "overlap_area_m2": 0.0,
            "opposite_normal_kiss_pairs": 0,
            "opposite_normal_kiss_area_m2": 0.0,
        }

    try:
        from shapely.geometry import Polygon as ShapelyPolygon  # type: ignore
    except Exception:
        ShapelyPolygon = None

    # Shift to mesh centroid so far-from-origin UC coords (-600 m) stay numerically exact.
    inv_v = 1.0 / len(verts)
    cx = sum(p[0] for p in verts) * inv_v
    cy = sum(p[1] for p in verts) * inv_v
    cz = sum(p[2] for p in verts) * inv_v

    n_quant = 100.0
    d_quant = max(plane_tol * 2.0, 4e-3)
    buckets: dict[tuple[int, int, int, int], list[dict[str, Any]]] = defaultdict(list)

    for fi, f in enumerate(faces):
        vs = f["v"]
        if len(vs) < 3:
            continue
        pts = [(verts[i][0] - cx, verts[i][1] - cy, verts[i][2] - cz) for i in vs]
        n, area = _newell_normal_and_area(pts)
        if area <= area_tol:
            continue
        cn = n
        if (abs(cn[0]) > 1e-5 and cn[0] < 0) or (
            abs(cn[0]) <= 1e-5 and abs(cn[1]) > 1e-5 and cn[1] < 0
        ) or (abs(cn[0]) <= 1e-5 and abs(cn[1]) <= 1e-5 and cn[2] < 0):
            cn = (-cn[0], -cn[1], -cn[2])
        d = -(cn[0] * pts[0][0] + cn[1] * pts[0][1] + cn[2] * pts[0][2])
        key = (
            int(round(cn[0] * n_quant)),
            int(round(cn[1] * n_quant)),
            int(round(cn[2] * n_quant)),
            int(round(d / d_quant)),
        )
        buckets[key].append({"fi": fi, "pts": pts, "n": n, "cn": cn, "d": d, "area": area})

    pairs = 0
    total_overlap = 0.0
    opp_pairs = 0
    opp_overlap = 0.0
    seen_pairs: set[tuple[int, int]] = set()
    keys_list = list(buckets.keys())

    for key in keys_list:
        qx, qy, qz, qd = key
        group_a = buckets[key]
        neighbor_groups = [group_a]
        nb = buckets.get((qx, qy, qz, qd + 1))
        if nb:
            neighbor_groups.append(nb)

        ref_n = group_a[0]["cn"]
        e1, e2 = _plane_basis_py(ref_n)

        def proj(item: dict[str, Any]) -> tuple[list[tuple[float, float]], tuple[float, float, float, float]]:
            if "p2" not in item or item.get("basis_n") != ref_n:
                p2 = [
                    (
                        p[0] * e1[0] + p[1] * e1[1] + p[2] * e1[2],
                        p[0] * e2[0] + p[1] * e2[1] + p[2] * e2[2],
                    )
                    for p in item["pts"]
                ]
                xs = [q[0] for q in p2]
                ys = [q[1] for q in p2]
                item["p2"] = p2
                item["bb2"] = (min(xs), min(ys), max(xs), max(ys))
                item["basis_n"] = ref_n
            return item["p2"], item["bb2"]

        all_items = group_a if len(neighbor_groups) == 1 else group_a + neighbor_groups[1]
        for item in all_items:
            proj(item)

        n_a = len(group_a)
        n_all = len(all_items)
        if n_all > 48:
            # 2D spatial grid acceleration for large coplanar buckets (avoids O(N^2) on 10k+ faces)
            cell2 = 1.0
            grid2: dict[tuple[int, int], list[int]] = defaultdict(list)
            for idx_it, it in enumerate(all_items):
                ix0, iy0, ix1, iy1 = it["bb2"]
                gx0, gx1 = int(math.floor(ix0 / cell2)), int(math.floor(ix1 / cell2))
                gy0, gy1 = int(math.floor(iy0 / cell2)), int(math.floor(iy1 / cell2))
                if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 256:
                    grid2[(-999999, -999999)].append(idx_it)
                else:
                    for gx in range(gx0, gx1 + 1):
                        for gy in range(gy0, gy1 + 1):
                            grid2[(gx, gy)].append(idx_it)
            huge_list = grid2.get((-999999, -999999), [])
            for i in range(n_a):
                a = all_items[i]
                p2a, (ax0, ay0, ax1, ay1) = a["p2"], a["bb2"]
                na = a["n"]
                da = a["d"]
                fia = a["fi"]
                gx0, gx1 = int(math.floor(ax0 / cell2)), int(math.floor(ax1 / cell2))
                gy0, gy1 = int(math.floor(ay0 / cell2)), int(math.floor(ay1 / cell2))
                if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 256:
                    cands = range(i + 1, n_all)
                else:
                    cand_set: set[int] = set(huge_list)
                    for gx in range(gx0, gx1 + 1):
                        for gy in range(gy0, gy1 + 1):
                            for jj in grid2.get((gx, gy), ()):
                                if jj > i:
                                    cand_set.add(jj)
                    cands = cand_set
                for j in cands:
                    if j <= i:
                        continue
                    b = all_items[j]
                    fib = b["fi"]
                    pk = (fia, fib) if fia < fib else (fib, fia)
                    if pk in seen_pairs:
                        continue
                    bx0, by0, bx1, by1 = b["bb2"]
                    if ax1 <= bx0 + 1e-5 or bx1 <= ax0 + 1e-5 or ay1 <= by0 + 1e-5 or by1 <= ay0 + 1e-5:
                        continue
                    nb_vec = b["n"]
                    dot = na[0] * nb_vec[0] + na[1] * nb_vec[1] + na[2] * nb_vec[2]
                    if abs(dot) < normal_cos:
                        continue
                    if abs(da - b["d"]) > plane_tol:
                        continue
                    ov = _overlap_area_2d(p2a, b["p2"], ShapelyPolygon)
                    if ov > area_tol:
                        seen_pairs.add(pk)
                        if dot > 0.0:
                            pairs += 1
                            total_overlap += ov
                        else:
                            opp_pairs += 1
                            opp_overlap += ov
        else:
            for i in range(n_a):
                a = all_items[i]
                p2a, (ax0, ay0, ax1, ay1) = a["p2"], a["bb2"]
                na = a["n"]
                da = a["d"]
                fia = a["fi"]
                for j in range(i + 1, n_all):
                    b = all_items[j]
                    fib = b["fi"]
                    pk = (fia, fib) if fia < fib else (fib, fia)
                    if pk in seen_pairs:
                        continue
                    bx0, by0, bx1, by1 = b["bb2"]
                    if ax1 <= bx0 + 1e-5 or bx1 <= ax0 + 1e-5 or ay1 <= by0 + 1e-5 or by1 <= ay0 + 1e-5:
                        continue
                    nb_vec = b["n"]
                    dot = na[0] * nb_vec[0] + na[1] * nb_vec[1] + na[2] * nb_vec[2]
                    if abs(dot) < normal_cos:
                        continue
                    if abs(da - b["d"]) > plane_tol:
                        continue
                    ov = _overlap_area_2d(p2a, b["p2"], ShapelyPolygon)
                    if ov > area_tol:
                        seen_pairs.add(pk)
                        if dot > 0.0:
                            pairs += 1
                            total_overlap += ov
                        else:
                            opp_pairs += 1
                            opp_overlap += ov

    return {
        "flicker_pairs": pairs,
        "overlap_area_m2": round(total_overlap, 6),
        "opposite_normal_kiss_pairs": opp_pairs,
        "opposite_normal_kiss_area_m2": round(opp_overlap, 6),
    }


# ---------------------------------------------------------------------------
# Headless Blender 5.1 Checks (Legacy Fast Check + Full Direct Measurement)
# ---------------------------------------------------------------------------

# Run only inside Blender. Validate copies because Mesh.validate can repair data.
_BLENDER_CHECK = """
import bpy, hashlib, json
if bpy.app.version[:2] != (5, 1):
    raise RuntimeError("Expected Blender 5.1")
meshes = {obj.data for obj in bpy.context.scene.objects
          if obj.type == "MESH" and not obj.name.startswith("stash_")}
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


def _blender(executable: str, blend: Path, expected: Mapping[str, str] | None) -> dict[str, bool]:
    if (
        not isinstance(expected, dict)
        or not expected
        or not all(isinstance(d, str) and len(d) == 64 for d in expected.values())
    ):
        raise ValueError("Missing reference packed_image_sha256 map")
    result = subprocess.run(
        [
            executable,
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            str(blend.resolve()),
            "--python-exit-code",
            "1",
            "--python-expr",
            _BLENDER_CHECK,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [line[5:] for line in result.stdout.splitlines() if line.startswith("MRE5=")]
    if len(lines) != 1:
        raise ValueError("Missing or ambiguous Blender report")
    clean, packed = json.loads(lines[0])
    intact = all(name in packed and packed[name] == digest for name, digest in expected.items())
    return dict(mesh_validate_clean=clean, packed_images_intact=intact)


def _blender_measure_worker_source() -> str:
    return r'''
import bpy
import bmesh
from mathutils import Vector
import hashlib
import json
import math
import pathlib
import sys

if bpy.app.version[:2] != (5, 1):
    raise RuntimeError(f"Expected Blender 5.1, got {bpy.app.version}")

argv = sys.argv[sys.argv.index("--") + 1:]
cfg = json.loads(pathlib.Path(argv[0]).read_text(encoding="utf-8"))
out_metrics = pathlib.Path(cfg["out_metrics"])
dump_payload_path = pathlib.Path(cfg["dump_payload"]) if cfg.get("dump_payload") else None
qa_render_dir = pathlib.Path(cfg["qa_render_dir"]) if cfg.get("qa_render_dir") else None
qa_views = int(cfg.get("qa_views", 8))

mesh_objs = [
    obj for obj in bpy.context.scene.objects
    if obj.type == "MESH" and not obj.name.startswith("stash_") and len(obj.data.polygons) > 0
]
if not mesh_objs:
    raise RuntimeError("No usable mesh objects in scene")

def _is_face_concave(face):
    n = face.normal
    if n.length < 1e-12 or len(face.verts) < 4:
        return False
    n = n.normalized()
    ref = Vector((1.0, 0.0, 0.0)) if abs(n.x) < 0.9 else Vector((0.0, 1.0, 0.0))
    u = (ref - n * ref.dot(n)).normalized()
    v = n.cross(u)
    origin = face.verts[0].co
    pts2 = [((vert.co - origin).dot(u), (vert.co - origin).dot(v)) for vert in face.verts]
    k = len(pts2)
    sign = 0.0
    for i in range(k):
        ax, ay = pts2[i]
        bx, by = pts2[(i + 1) % k]
        cx, cy = pts2[(i + 2) % k]
        cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
        if abs(cross) > 1e-7:
            if sign == 0.0:
                sign = cross
            elif sign * cross < 0.0:
                return True
    return False

def _count_reversed_shells(bm):
    """Centroid-shifted signed volume per edge-connected shell (far-from-origin safe)."""
    visited = set()
    shells = 0
    reversed_shells = 0
    for start in bm.faces:
        if start.index in visited:
            continue
        comp = []
        stack = [start]
        visited.add(start.index)
        while stack:
            f = stack.pop()
            comp.append(f)
            for e in f.edges:
                for nb in e.link_faces:
                    if nb.index not in visited:
                        visited.add(nb.index)
                        stack.append(nb)
        shells += 1
        # Only closed shells have a well-defined signed volume
        is_closed = all(len(e.link_faces) == 2 for f in comp for e in f.edges)
        if not is_closed:
            continue
        verts_set = {v for f in comp for v in f.verts}
        centroid = sum((v.co for v in verts_set), Vector((0.0, 0.0, 0.0))) / max(len(verts_set), 1)
        vol6 = 0.0
        for f in comp:
            v0 = f.verts[0].co - centroid
            for i in range(1, len(f.verts) - 1):
                v1 = f.verts[i].co - centroid
                v2 = f.verts[i + 1].co - centroid
                vol6 += v0.dot(v1.cross(v2))
        if vol6 < -1e-6:
            reversed_shells += 1
    return shells, reversed_shells

mesh_validate_clean = True
validated_meshes = set()

open_edges = 0
non_manifold_edges = 0
non_manifold_verts = 0
coplanar_same_mat_edges = 0
total_coplanar_same_mat_edges = 0
concave_faces = 0

def _is_dissolvable_coplanar_edge(e):
    """True iff dissolving coplanar same-mat edge e merges f0 U f1 into a valid strictly convex
    non-sliver 3..4-gon without detaching any neighbor face (distinguishes true redundant flat
    gridlines from mathematically irreducible L-corner/doorway convex partition seams)."""
    if len(e.link_faces) != 2:
        return False
    f0, f1 = e.link_faces[0], e.link_faces[1]
    if len(set(f0.edges) & set(f1.edges)) != 1:
        return False
    v0, v1 = e.verts[0], e.verts[1]
    l0 = list(f0.verts)
    l1 = list(f1.verts)
    nv0, nv1 = len(l0), len(l1)
    i0 = l0.index(v0)
    if l0[(i0 + 1) % nv0] == v1:
        j1 = l1.index(v1)
        if l1[(j1 + 1) % nv1] != v0:
            return False
        seq0 = [l0[(i0 + 1 + k) % nv0] for k in range(nv0)]
        j0 = l1.index(v0)
        seq1 = [l1[(j0 + 1 + k) % nv1] for k in range(nv1 - 2)]
        comb = seq0 + seq1
    else:
        i1 = l0.index(v1)
        if l0[(i1 + 1) % nv0] != v0:
            return False
        j0 = l1.index(v0)
        if l1[(j0 + 1) % nv1] != v1:
            return False
        seq0 = [l0[(i1 + 1 + k) % nv0] for k in range(nv0)]
        j1 = l1.index(v1)
        seq1 = [l1[(j1 + 1 + k) % nv1] for k in range(nv1 - 2)]
        comb = seq0 + seq1
    if len(comb) != len(set(comb)):
        return False
    nn = f0.normal.normalized()
    ref = Vector((1.0, 0.0, 0.0)) if abs(nn.x) < 0.9 else Vector((0.0, 1.0, 0.0))
    u = (ref - nn * ref.dot(nn)).normalized()
    v_ax = nn.cross(u)
    o = comb[0].co
    pts2 = [((vt.co - o).dot(u), (vt.co - o).dot(v_ax)) for vt in comb]
    kept = []
    kept_pts = []
    m = len(comb)
    for k in range(m):
        p_prev = pts2[(k - 1) % m]
        p_cur = pts2[k]
        p_next = pts2[(k + 1) % m]
        dx1, dy1 = p_cur[0] - p_prev[0], p_cur[1] - p_prev[1]
        dx2, dy2 = p_next[0] - p_cur[0], p_next[1] - p_cur[1]
        l1_l, l2_l = math.hypot(dx1, dy1), math.hypot(dx2, dy2)
        collinear = (
            l1_l > 1e-6
            and l2_l > 1e-6
            and abs(dx1 * dy2 - dy1 * dx2) / (l1_l * l2_l) < 1e-4
            and (dx1 * dx2 + dy1 * dy2) > 0
        )
        vt = comb[k]
        if collinear and set(vt.link_faces) == {f0, f1} and len(vt.link_edges) == 3:
            continue
        kept.append(vt)
        kept_pts.append(p_cur)
    if not (3 <= len(kept) <= 4):
        return False
    # Strict convexity check matching Stage 2/4 concave check
    sign = 0.0
    kn = len(kept_pts)
    area2 = 0.0
    perim = 0.0
    max_e = 0.0
    for k in range(kn):
        ax, ay = kept_pts[k]
        bx, by = kept_pts[(k + 1) % kn]
        cx, cy = kept_pts[(k + 2) % kn]
        area2 += ax * by - ay * bx
        el = math.hypot(bx - ax, by - ay)
        perim += el
        if el > max_e:
            max_e = el
        dx1, dy1 = bx - ax, by - ay
        dx2, dy2 = cx - bx, cy - by
        l1_l, l2_l = math.hypot(dx1, dy1), math.hypot(dx2, dy2)
        if l1_l <= 1e-7 or l2_l <= 1e-7:
            return False
        cr = dx1 * dy2 - dy1 * dx2
        if abs(cr) <= 1e-5 * l1_l * l2_l:
            return False
        if sign == 0.0:
            sign = cr
        elif sign * cr < 0.0:
            return False
    area = 0.5 * abs(area2)
    q = (4.0 * math.pi * area / (perim * perim)) if perim > 1e-12 else 0.0
    if area < 1e-7 or (max_e > 0.5 and q < 0.055):
        return False
    return sign != 0.0
max_fv = 0
needle_slivers = 0
reversed_normals = 0
total_shells = 0
total_area_m2 = 0.0
total_verts = 0
total_faces = 0
tri_count = 0
quad_count = 0
ngon_count = 0

bmin = [math.inf, math.inf, math.inf]
bmax = [-math.inf, -math.inf, -math.inf]

payload_verts = []
payload_faces = []
payload_mats = []
payload_mat_idx = {}

for obj_idx, obj in enumerate(mesh_objs):
    me = obj.data
    if me.as_pointer() not in validated_meshes:
        validated_meshes.add(me.as_pointer())
        copy = me.copy()
        try:
            if copy.validate():
                mesh_validate_clean = False
        finally:
            bpy.data.meshes.remove(copy)

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.transform(obj.matrix_world)
    bm.normal_update()
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    obj_mats = [s.material.name if s.material else "default" for s in obj.material_slots] or ["default"]

    base = len(payload_verts)
    for v in bm.verts:
        co = v.co
        x, y, z = float(co.x), float(co.y), float(co.z)
        payload_verts.append([x, y, z])
        if x < bmin[0]: bmin[0] = x
        if y < bmin[1]: bmin[1] = y
        if z < bmin[2]: bmin[2] = z
        if x > bmax[0]: bmax[0] = x
        if y > bmax[1]: bmax[1] = y
        if z > bmax[2]: bmax[2] = z
        if not v.is_manifold and not v.is_boundary:
            non_manifold_verts += 1
    total_verts += len(bm.verts)

    for e in bm.edges:
        nf = len(e.link_faces)
        if nf == 1:
            open_edges += 1
        elif nf > 2:
            non_manifold_edges += 1
        elif nf == 2:
            f0, f1 = e.link_faces[0], e.link_faces[1]
            m0 = obj_mats[f0.material_index] if f0.material_index < len(obj_mats) else "default"
            m1 = obj_mats[f1.material_index] if f1.material_index < len(obj_mats) else "default"
            if m0 == m1 and f0.normal.length > 1e-9 and f1.normal.length > 1e-9:
                if f0.normal.normalized().dot(f1.normal.normalized()) > 0.9999:
                    total_coplanar_same_mat_edges += 1
                    if _is_dissolvable_coplanar_edge(e):
                        coplanar_same_mat_edges += 1

    for f in bm.faces:
        fv = len(f.verts)
        total_faces += 1
        if fv == 3:
            tri_count += 1
        elif fv == 4:
            quad_count += 1
        elif fv > 4:
            ngon_count += 1
        if fv > max_fv:
            max_fv = fv
        area = f.calc_area()
        total_area_m2 += area
        if _is_face_concave(f):
            concave_faces += 1
        max_e = max((e.calc_length() for e in f.edges), default=0.0)
        if max_e > 0.5 and area > 0.0:
            perim = sum(e.calc_length() for e in f.edges)
            q = (4.0 * math.pi * area) / (perim * perim) if perim > 1e-9 else 0.0
            if q < 0.05:
                needle_slivers += 1
        mname = obj_mats[f.material_index] if f.material_index < len(obj_mats) else "default"
        if mname not in payload_mat_idx:
            payload_mat_idx[mname] = len(payload_mats)
            payload_mats.append(mname)
        payload_faces.append({"o": obj_idx, "v": [base + v.index for v in f.verts], "m": payload_mat_idx[mname]})

    shells, rev = _count_reversed_shells(bm)
    total_shells += shells
    reversed_normals += rev
    bm.free()

if dump_payload_path is not None:
    dump_payload_path.parent.mkdir(parents=True, exist_ok=True)
    dump_payload_path.write_text(
        json.dumps({"materials": payload_mats, "verts": payload_verts, "faces": payload_faces}),
        encoding="utf-8",
    )

packed_image_sha256 = {
    img.name: hashlib.sha256(img.packed_file.data).hexdigest()
    for img in bpy.data.images
    if img.packed_file is not None and img.packed_file.size > 0
}

# Check whether any image texture node in active materials references an unpacked/empty image
unpacked_material_images = []
for obj in mesh_objs:
    for slot in obj.material_slots:
        mat = slot.material
        if mat and mat.use_nodes and mat.node_tree:
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image is not None:
                    img = node.image
                    if img.packed_file is None or img.packed_file.size == 0:
                        unpacked_material_images.append(img.name)

qa_pngs = []
if qa_render_dir is not None and qa_views > 0:
    qa_render_dir.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.show_backface_culling = True
    scene.display.shading.show_cavity = True
    scene.display.shading.cavity_ridge_factor = 1.5
    scene.display.shading.cavity_valley_factor = 1.5
    scene.display.shading.show_object_outline = True
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "TEXTURE"
    scene.render.resolution_x = 960
    scene.render.resolution_y = 640
    scene.render.image_settings.file_format = "PNG"

    # Enable true-edge wireframe overlay on mesh objects during QA renders (never saved!)
    for obj in mesh_objs:
        obj.show_wire = True
        obj.show_all_edges = True

    vmin = Vector(bmin)
    vmax = Vector(bmax)
    center = 0.5 * (vmin + vmax)
    radius = max((vmax - vmin).length * 0.5, 1.0)
    dist = radius * 2.5

    cam_data = bpy.data.cameras.new("MRE5_QA_Cam")
    cam_data.clip_start = 0.1
    cam_data.clip_end = max(1000.0, dist * 4.0)
    cam_obj = bpy.data.objects.new("MRE5_QA_Cam", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    view_specs = [
        ("01_iso_ne", 45.0, 32.0, 1.0),
        ("02_iso_nw", 135.0, 32.0, 1.0),
        ("03_iso_se", 315.0, 32.0, 1.0),
        ("04_iso_sw", 225.0, 32.0, 1.0),
        ("05_top_ortho", 0.0, 88.0, 0.95),
        ("06_front_south", 270.0, 14.0, 0.95),
        ("07_side_east", 0.0, 14.0, 0.95),
        ("08_low_cap_detail", 200.0, 18.0, 0.55),
    ][:qa_views]

    for label, az_deg, el_deg, d_mult in view_specs:
        az = math.radians(az_deg)
        el = math.radians(el_deg)
        r_d = dist * d_mult
        offset = Vector((
            r_d * math.cos(el) * math.cos(az),
            r_d * math.cos(el) * math.sin(az),
            r_d * math.sin(el),
        ))
        cam_obj.location = center + offset
        direction = (center - cam_obj.location).normalized()
        cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        png_path = qa_render_dir / f"{label}.png"
        scene.render.filepath = str(png_path)
        bpy.ops.render.render(write_still=True)
        if png_path.exists() and png_path.stat().st_size > 0:
            qa_pngs.append(str(png_path))

    bpy.data.objects.remove(cam_obj, do_unlink=True)
    bpy.data.cameras.remove(cam_data)

out_metrics.parent.mkdir(parents=True, exist_ok=True)
out_metrics.write_text(
    json.dumps(
        {
            "blender_version": ".".join(str(x) for x in bpy.app.version),
            "object_count": len(mesh_objs),
            "vertex_count": total_verts,
            "face_count": total_faces,
            "tri_count": tri_count,
            "quad_count": quad_count,
            "ngon_count": ngon_count,
            "shell_count": total_shells,
            "open_edges": open_edges,
            "non_manifold_edges": non_manifold_edges,
            "non_manifold_verts": non_manifold_verts,
            "non_manifold": non_manifold_edges + non_manifold_verts,
            "coplanar_same_mat_edges": coplanar_same_mat_edges,
            "total_coplanar_same_mat_edges": total_coplanar_same_mat_edges,
            "irreducible_convex_partition_edges": total_coplanar_same_mat_edges - coplanar_same_mat_edges,
            "concave_faces": concave_faces,
            "max_fv": max_fv,
            "needle_slivers": needle_slivers,
            "reversed_normals": reversed_normals,
            "mesh_validate_clean": mesh_validate_clean,
            "packed_image_sha256": packed_image_sha256,
            "unpacked_material_images": sorted(set(unpacked_material_images)),
            "total_area_m2": total_area_m2,
            "actual_bbox": {
                "min": bmin,
                "max": bmax,
                "size": [bmax[i] - bmin[i] for i in range(3)],
            },
            "qa_pngs": qa_pngs,
        },
        indent=2,
    ),
    encoding="utf-8",
)
print("MRE5_MEASURE_OK")
'''


def measure_blend_in_blender(
    blend_path: str | Path,
    *,
    blender_exe: str = DEFAULT_BLENDER_EXE,
    dump_payload_path: str | Path | None = None,
    qa_render_dir: str | Path | None = None,
    qa_views: int = 8,
    timeout_s: int = 600,
) -> dict[str, Any]:
    """Independently measure topology, validation, packed textures, and 8-view PNGs in Blender 5.1."""
    blend_p = Path(blend_path).resolve()
    if not blend_p.exists():
        raise FileNotFoundError(f"Input .blend not found: {blend_p}")
    if dump_payload_path is not None:
        check_protected_output_path(dump_payload_path)
    if qa_render_dir is not None:
        check_protected_output_path(qa_render_dir)

    with tempfile.TemporaryDirectory(prefix="mre5_measure_") as td:
        td_p = Path(td)
        worker_py = td_p / "mre5_measure_worker.py"
        cfg_json = td_p / "cfg.json"
        out_metrics = td_p / "metrics.json"
        worker_py.write_text(_blender_measure_worker_source(), encoding="utf-8")
        cfg_json.write_text(
            json.dumps(
                {
                    "out_metrics": str(out_metrics),
                    "dump_payload": str(Path(dump_payload_path).resolve()) if dump_payload_path else None,
                    "qa_render_dir": str(Path(qa_render_dir).resolve()) if qa_render_dir else None,
                    "qa_views": int(qa_views),
                }
            ),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [
                blender_exe,
                "--background",
                "--factory-startup",
                "--disable-autoexec",
                str(blend_p),
                "--python-exit-code",
                "1",
                "--python",
                str(worker_py),
                "--",
                str(cfg_json),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if proc.returncode != 0 or "MRE5_MEASURE_OK" not in proc.stdout or not out_metrics.exists():
            raise RuntimeError(
                f"Headless Blender 5.1 measurement failed (rc={proc.returncode}): "
                f"{proc.stderr[-1000:] or proc.stdout[-1000:]}"
            )
        return _read(out_metrics)


# ---------------------------------------------------------------------------
# Embree 128-Dir + 4-Height Walkable Interior Probes + 26-View Parity Guard
# ---------------------------------------------------------------------------

def _embree_payloads(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    strict_degenerate: bool = False,
) -> dict[str, Any]:
    import numpy as np
    from engine.vis.exposure import compute_side_exposure
    from engine.vis.interior import IN_PER_M, _tri_geom, buried_cavity_mask, interior_visibility
    from tools.v3_engine.embree_cavity_guard import (
        _triangulate_payload,
        verify_final_vs_original_v1_guard,
    )

    pos, tris, _, parents = _triangulate_payload(dict(after))
    ok = _tri_geom(pos, tris)[3]
    n_degen = int((~ok).sum()) if len(tris) else 0
    missing_faces = int(len(after["faces"]) - len(np.unique(parents))) if len(tris) else len(after["faces"])
    if not len(tris) or not ok.any():
        raise ValueError("Incomplete or degenerate final geometry")
    if strict_degenerate and (n_degen > 0 or missing_faces > 0):
        raise ValueError(
            f"Incomplete or degenerate final geometry (degenerate_tris={n_degen}, missing_faces={missing_faces})"
        )
    inches = (pos - (pos.min(axis=0) + pos.max(axis=0)) / 2) * IN_PER_M
    front, back = compute_side_exposure(inches, tris, ok, n_dirs=128)
    interior, probes = interior_visibility(inches, tris, ok)
    if not np.isfinite((front + back)[ok]).all():
        raise ValueError("Missing exterior visibility evidence")
    if not probes:
        raise ValueError("No walkable interior probes")
    # A visible non-degenerate triangle (exterior OR interior walkable probe) protects its source polygon.
    tri_buried = np.where(ok, buried_cavity_mask(front + back, interior), True)
    buried = np.ones(len(after["faces"]), dtype=bool)
    np.logical_and.at(buried, parents, tri_buried)
    parity = verify_final_vs_original_v1_guard(dict(before), dict(after))
    # Never allow degenerate micro-triangles to silently pass guard26 even if pixel parity matches.
    guard26_clean = bool(parity["guard26_passed"]) and (n_degen == 0) and (missing_faces == 0)
    return {
        "buried_cavity_trash": int(buried.sum()),
        "guard26_passed": guard26_clean,
        "guard26_raw_passed": bool(parity["guard26_passed"]),
        "degenerate_triangles": n_degen,
        "missing_faces": missing_faces,
        "walkable_probes": int(probes),
        "guard26_totals": parity.get("totals", {}),
        "one_sided_holes_before_px": parity.get("one_sided_holes_before_px"),
        "one_sided_holes_after_final_px": parity.get("one_sided_holes_after_final_px"),
        "one_sided_holes_reduction_pct": parity.get("one_sided_holes_reduction_pct"),
    }


def _embree(original: Path, final: Path) -> dict[str, Any]:
    before, after = _read(original), _read(final)
    aligned_after = align_payload_materials(before, after)
    res = _embree_payloads(before, aligned_after, strict_degenerate=True)
    return dict(
        buried_cavity_trash=res["buried_cavity_trash"],
        guard26_passed=res["guard26_passed"],
    )


def _compute_max_bbox_delta(actual: Mapping[str, Any], expected: Mapping[str, Any]) -> float:
    deltas = [
        abs(float(actual["min"][i]) - float(expected["min"][i]))
        for i in range(3)
    ] + [
        abs(float(actual["max"][i]) - float(expected["max"][i]))
        for i in range(3)
    ]
    return max(deltas)


def _resolve_expected_sha256(
    expected_sha256_source: str | Path | Mapping[str, str] | None,
    blueprint: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    if isinstance(expected_sha256_source, Mapping):
        return {str(k): str(v) for k, v in expected_sha256_source.items()}
    if expected_sha256_source is not None:
        data = _read(Path(expected_sha256_source))
        raw = data.get("packed_image_sha256", data)
        if isinstance(raw, dict) and all(isinstance(v, str) and len(v) == 64 for v in raw.values()):
            return {str(k): str(v) for k, v in raw.items()}
    # Fallback: hash on-disk source textures referenced by Stage 1 blueprint (read-only)
    if blueprint:
        src_parent = Path(blueprint["read_only_source"]).parent if blueprint.get("read_only_source") else None
        out: dict[str, str] = {}
        for slot in blueprint.get("material_slots") or []:
            tp = slot.get("texture_path") or ""
            if not tp:
                continue
            cand = Path(tp)
            if not cand.exists() and src_parent is not None:
                cand = src_parent / tp
                if not cand.exists():
                    cand = src_parent / Path(tp).name
            if cand.exists() and cand.is_file():
                out[cand.name] = hashlib.sha256(cand.read_bytes()).hexdigest()
        if out:
            return out
    return {}


def verify_floor_blend(
    blend_path: str | Path,
    *,
    source_obj: str | Path | None = None,
    blueprint_json: str | Path | None = None,
    expected_sha256: str | Path | Mapping[str, str] | None = None,
    reference_area_m2: float | None = None,
    qa_render_dir: str | Path | None = None,
    qa_views: int = 8,
    report_out: str | Path | None = None,
    blender_exe: str = DEFAULT_BLENDER_EXE,
) -> dict[str, Any]:
    """End-to-end Pure Blender 5.1 + Embree 26-View + 8-View QA Maker != Checker verification."""
    if report_out is not None:
        check_protected_output_path(report_out)
    blueprint = _read(Path(blueprint_json)) if blueprint_json else None
    axis_norm = str(blueprint.get("axis_normalized") or "") if blueprint else None
    before_payload = load_obj_payload(source_obj, axis_normalized=axis_norm) if source_obj else None

    d_temp_root = Path(os.environ.get("V3_TEMP_ROOT", r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp"))
    temp_dir_arg = str(d_temp_root) if d_temp_root.exists() else None
    with tempfile.TemporaryDirectory(prefix="mre5_payload_", dir=temp_dir_arg) as td:
        after_payload_path = Path(td) / "after.payload.json"
        b_meas = measure_blend_in_blender(
            blend_path,
            blender_exe=blender_exe,
            dump_payload_path=after_payload_path,
            qa_render_dir=qa_render_dir,
            qa_views=qa_views,
        )
        after_payload = _read(after_payload_path)

    tjunctions = count_tjunctions(after_payload["verts"], after_payload["faces"])
    flicker_info = count_coplanar_flicker_pairs(after_payload["verts"], after_payload["faces"])

    expected_bbox = None
    if blueprint and blueprint.get("world_bbox"):
        expected_bbox = blueprint["world_bbox"]
    elif before_payload and before_payload.get("world_bbox"):
        expected_bbox = before_payload["world_bbox"]

    max_bbox_delta_m: float | None = None
    if expected_bbox is not None:
        max_bbox_delta_m = round(_compute_max_bbox_delta(b_meas["actual_bbox"], expected_bbox), 6)

    ref_area = reference_area_m2
    if ref_area is None and before_payload and before_payload["total_area_m2"] > 1e-9:
        ref_area = float(before_payload["total_area_m2"])
    area_ratio: float | None = None
    if ref_area is not None and ref_area > 1e-9:
        area_ratio = round(float(b_meas["total_area_m2"]) / float(ref_area), 6)

    expected_sha_map = _resolve_expected_sha256(expected_sha256, blueprint)
    packed_actual = b_meas.get("packed_image_sha256") or {}
    unpacked_refs = b_meas.get("unpacked_material_images") or []
    if expected_sha_map:
        packed_images_intact = (
            all(name in packed_actual and packed_actual[name] == digest for name, digest in expected_sha_map.items())
            and len(unpacked_refs) == 0
        )
    else:
        packed_images_intact = bool(packed_actual) and len(unpacked_refs) == 0

    metrics: dict[str, Any] = {
        "open_edges": int(b_meas["open_edges"]),
        "non_manifold": int(b_meas["non_manifold"]),
        "cracks_or_tjunctions": int(tjunctions),
        "needle_slivers": int(b_meas["needle_slivers"]),
        "coplanar_same_mat_edges": int(b_meas["coplanar_same_mat_edges"]),
        "concave_faces": int(b_meas["concave_faces"]),
        "max_fv": int(b_meas["max_fv"]),
        "flicker": int(flicker_info["flicker_pairs"]),
        "reversed_normals": int(b_meas["reversed_normals"]),
        "mesh_validate_clean": bool(b_meas["mesh_validate_clean"]),
        "packed_images_intact": bool(packed_images_intact),
    }
    if max_bbox_delta_m is not None:
        metrics["max_bbox_delta_m"] = max_bbox_delta_m
    if area_ratio is not None:
        metrics["area_ratio"] = area_ratio

    embree_diag: dict[str, Any] = {}
    if before_payload is not None:
        aligned_after = align_payload_materials(before_payload, after_payload, blueprint=blueprint)
        try:
            embree_diag = _embree_payloads(before_payload, aligned_after)
            metrics["buried_cavity_trash"] = int(embree_diag["buried_cavity_trash"])
            metrics["guard26_passed"] = bool(embree_diag["guard26_passed"])
        except Exception as exc:
            embree_diag = {"error": str(exc)}

    gate = evaluate_zero_error_gate(metrics)
    ext_rule = enforce_exterior_preservation_rule(embree_diag.get("guard26_totals") if isinstance(embree_diag, dict) else None)
    solid_hard_gate = enforce_solid_zero_error_hard_gate(metrics, ext_rule)
    dash_12 = build_dashboard_12_error_summary(
        metrics,
        embree_diag if isinstance(embree_diag, dict) else None,
        total_coplanar_same_mat_edges=b_meas.get("total_coplanar_same_mat_edges"),
    )
    all_failures = list(gate.failures)
    if before_payload is not None and not ext_rule["passed"] and "exterior_preservation_hard_rule" not in all_failures:
        all_failures.append("exterior_preservation_hard_rule")
    if before_payload is not None and not solid_hard_gate["passed"] and "solid_zero_error_hard_gate" not in all_failures:
        all_failures.append("solid_zero_error_hard_gate")

    overall_passed = gate.passed and (before_payload is None or (ext_rule["passed"] and solid_hard_gate["passed"]))
    full_report = {
        "blend_path": str(Path(blend_path).resolve()),
        "source_obj": str(Path(source_obj).resolve()) if source_obj else None,
        "blueprint_json": str(Path(blueprint_json).resolve()) if blueprint_json else None,
        "blender_version": b_meas.get("blender_version"),
        "passed": overall_passed,
        "failures": all_failures,
        "pending": list(gate.pending),
        "invalid": list(gate.invalid),
        "metrics": dict(gate.metrics),
        "exterior_preservation_hard_rule": ext_rule,
        "solid_zero_error_hard_gate": solid_hard_gate,
        "dashboard_12_errors": dash_12,
        "diagnostics": {
            "object_count": b_meas.get("object_count"),
            "vertex_count": b_meas.get("vertex_count"),
            "face_count": b_meas.get("face_count"),
            "tri_count": b_meas.get("tri_count"),
            "quad_count": b_meas.get("quad_count"),
            "ngon_count": b_meas.get("ngon_count"),
            "shell_count": b_meas.get("shell_count"),
            "non_manifold_edges": b_meas.get("non_manifold_edges"),
            "non_manifold_verts": b_meas.get("non_manifold_verts"),
            "total_coplanar_same_mat_edges": b_meas.get("total_coplanar_same_mat_edges"),
            "irreducible_convex_partition_edges": b_meas.get("irreducible_convex_partition_edges"),
            "coplanar_overlap_area_m2": flicker_info["overlap_area_m2"],
            "opposite_normal_kiss_pairs": flicker_info.get("opposite_normal_kiss_pairs", 0),
            "opposite_normal_kiss_area_m2": flicker_info.get("opposite_normal_kiss_area_m2", 0.0),
            "total_area_blend_m2": round(float(b_meas["total_area_m2"]), 4),
            "reference_area_m2": round(float(ref_area), 4) if ref_area is not None else None,
            "actual_bbox": b_meas.get("actual_bbox"),
            "expected_bbox": expected_bbox,
            "packed_image_count": len(packed_actual),
            "expected_packed_image_count": len(expected_sha_map),
            "unpacked_material_images": unpacked_refs,
            "embree": embree_diag,
            "qa_pngs": b_meas.get("qa_pngs", []),
        },
        "gate_json": json.loads(gate.to_json()),
    }
    if report_out is not None:
        out_p = check_protected_output_path(report_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(full_report, indent=2), encoding="utf-8")
    return full_report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", nargs="?", type=Path)
    parser.add_argument("--pc1", nargs=2, type=Path, metavar=("BEFORE_JSON", "AFTER_JSON"))
    parser.add_argument("--blend", type=Path)
    parser.add_argument("--blender", default="blender", help="Blender 5.1 executable")
    # Direct PC 1 Maker != Checker mode
    parser.add_argument("--measure-blend", type=Path, help="Directly measure native .blend in Blender 5.1")
    parser.add_argument("--source-obj", type=Path, help="Read-only 04 original .obj for Embree 26-view parity")
    parser.add_argument("--blueprint", type=Path, help="Stage 1 blueprint JSON (world_bbox + material_slots)")
    parser.add_argument("--expected-sha256", type=Path, help="JSON with expected packed_image_sha256 map")
    parser.add_argument("--reference-area", type=float, default=None, help="Optional reference area in m^2")
    parser.add_argument("--qa-dir", type=Path, help="Output dir for Blender 5.1 8-view Backface-Culled PNGs")
    parser.add_argument("--qa-views", type=int, default=8, help="Number of Blender 5.1 QA views (default 8)")
    parser.add_argument("--report-out", type=Path, help="Write full Maker != Checker JSON report")
    args = parser.parse_args(argv)

    if args.measure_blend is not None:
        blender_exe = args.blender
        if blender_exe == "blender" and Path(DEFAULT_BLENDER_EXE).exists():
            blender_exe = DEFAULT_BLENDER_EXE
        try:
            full = verify_floor_blend(
                args.measure_blend,
                source_obj=args.source_obj,
                blueprint_json=args.blueprint,
                expected_sha256=args.expected_sha256,
                reference_area_m2=args.reference_area,
                qa_render_dir=args.qa_dir,
                qa_views=args.qa_views,
                report_out=args.report_out,
                blender_exe=blender_exe,
            )
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"measure_blend error: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(full["gate_json"], sort_keys=True, allow_nan=False))
        if full["pending"] or full["invalid"]:
            return 2
        return 0 if full["passed"] else 1

    if args.audit is None:
        parser.error("Provide an audit JSON path or --measure-blend FLOOR.blend")

    try:
        metrics = _read(args.audit)
        if "needle_samples" in metrics:
            samples = metrics["needle_samples"]
            if not isinstance(samples, list) or not samples:
                raise ValueError("Expected nonempty needle_samples of [q, length_m]")
            count = sum(is_needle_sliver(*sample) for sample in samples)
            if "needle_slivers" in metrics and (
                type(metrics["needle_slivers"]) is not int or metrics["needle_slivers"] != count
            ):
                raise ValueError("Inconsistent needle count")
            metrics["needle_slivers"] = count
    except (OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))

    checks = []
    if args.blend:
        checks.append(
            (_blender, (args.blender, args.blend, metrics.get("packed_image_sha256")), BLENDER_FLAGS)
        )
    if args.pc1:
        checks.append((_embree, args.pc1, ("buried_cavity_trash", "guard26_passed")))
    for run, inputs, keys in checks:
        for key in keys:
            metrics.pop(key, None)
        try:
            metrics.update(run(*inputs))
        except (
            OSError,
            ImportError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            IndexError,
            MemoryError,
            subprocess.SubprocessError,
        ) as exc:
            print(f"{run.__name__} pending: {exc}", file=sys.stderr)
    report = evaluate_zero_error_gate(metrics)
    print(report.to_json())
    return 2 if report.pending or report.invalid else int(not report.passed)


if __name__ == "__main__":
    sys.exit(main())
