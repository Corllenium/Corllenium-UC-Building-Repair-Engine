#!/usr/bin/env python3
"""Engine V3 Stage 2 (`MRE-3`): Pure Blender 5.1 Watertight Solid Generator.

Builds strictly watertight, non-overlapping, convex-quad architectural solids
directly in headless Blender 5.1 (`--factory-startup --background`) from Stage 1
(`MRE-2`) blueprint JSON.

Hard architectural guarantees (zero Sculta dependency, zero `.glb` roundtrip,
NEVER calls `bmesh.ops.dissolve_limit`):
  - `open_edges == 0`
  - `non_manifold == 0` (edges AND vertices)
  - `reversed_normals == 0` (consistent winding + positive signed volume per shell)
  - `max_fv <= 4` and `concave_faces == 0` (strictly convex quads & triangles)
  - `needle_slivers == 0` (`q = 4*pi*area/perim^2 < 0.05` and `L > 0.5m`)
  - `coplanar_overlap_pairs == 0` (exact 2D priority spatial partitioning eliminates
    top-cap, bottom-cap, and wall-to-wall / wall-to-slab z-fighting)
  - `mesh.validate() == False` (clean Blender mesh validation)
  - `max_bbox_delta_m <= 0.02` against Stage 1 `world_bbox` (enforced via exact
    XY/Z clamping against Stage 1 reference bbox)
  - Named Blender material slots with `.mtl` `source_material` & `texture_path`
    custom properties preserved (`use_fake_user = True`) for Stage 3 (`MRE-4`).

Dual-mode execution:
  1. Direct headless Blender 5.1 CLI:
     blender --factory-startup --background --python blender_solid_gen.py -- \
         --blueprint floor.blueprint.json --out-blend floor.stage2.blend \
         [--out-report floor.stage2.report.json] [--render-dir previews/]
  2. Host Python API (importable without `bpy` for `pytest` & pipeline orchestration):
     `generate_blend_from_blueprint(...)`, `inspect_blend_file(...)`,
     `assert_stage2_gates(...)`, `decompose_wall_quad_grid(...)`,
     `clip_ring_to_bbox_2d(...)`.
"""

from __future__ import annotations

import argparse
import collections
import json
import math
import os
import pathlib
import shutil
import subprocess
import sys
from typing import Any

STAGE2_SENTINEL = "V3_BLENDER_SOLID_GEN_OK"
INSPECT_SENTINEL = "V3_BLENDER_SOLID_INSPECT_OK"
GENERATOR_VERSION = "3.1.0-pure-blender-5.1-disjoint"

DEFAULT_BLENDER_PATHS = (
    pathlib.Path(r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe"),
    pathlib.Path(r"C:\Program Files\Blender Foundation\Blender 5.0\blender.exe"),
)

# Protected read-only path fragments — Stage 2 NEVER writes into source archives
_PROTECTED_PATH_MARKERS = (
    "04-corllenium-building-model-repair",
    "uc_v58_cleanreview",
    "01_deployed_production",
    "06-environment-authoring",
)

# Thresholds matching Engine V3 forensic audit definitions
SLIVER_Q_THRESHOLD = 0.05
SLIVER_L_THRESHOLD = 0.50
SAFE_CAP_Q_TARGET = 0.08
SAFE_SIDE_MAX_ASPECT = 26.0
SAFE_WALL_MAX_ASPECT = 28.0
MAX_BBOX_DELTA_M = 0.02


# ---------------------------------------------------------------------------
# Pure-Python Safety, Path & Geometry Planning Helpers (No `bpy` Required)
# ---------------------------------------------------------------------------


def find_blender_bin(explicit: str | pathlib.Path | None = None) -> pathlib.Path:
    """Locate Blender 5.1 executable."""
    if explicit is not None:
        p = pathlib.Path(explicit)
        if p.exists():
            return p
        raise FileNotFoundError(f"Explicit Blender binary not found: {p}")
    env_bin = os.environ.get("BLENDER_BIN")
    if env_bin:
        p = pathlib.Path(env_bin)
        if p.exists():
            return p
    for cand in DEFAULT_BLENDER_PATHS:
        if cand.exists():
            return cand
    found = shutil.which("blender")
    if found:
        return pathlib.Path(found)
    raise FileNotFoundError("Blender 5.1 executable not found (checked default paths and PATH)")


def check_protected_output_path(
    out_path: str | pathlib.Path,
    read_only_source: str | pathlib.Path | None = None,
) -> pathlib.Path:
    """Refuse writing outputs into read-only reference archives or source mesh directories."""
    resolved = pathlib.Path(out_path).resolve()
    norm = str(resolved).replace("\\", "/").lower()
    for marker in _PROTECTED_PATH_MARKERS:
        if marker in norm:
            raise ValueError(
                f"Refusing to write Stage 2 output inside protected read-only path ({marker}): {resolved}"
            )
    if read_only_source and str(read_only_source) != "<in-memory>":
        src_p = pathlib.Path(read_only_source)
        try:
            src_dir = src_p.resolve().parent
            if resolved.parent == src_dir or src_dir in resolved.parents:
                raise ValueError(
                    f"Refusing to write Stage 2 output inside read-only source directory ({src_dir}): {resolved}"
                )
        except OSError:
            pass
    return resolved


def _srgb_to_linear_channel(c: float) -> float:
    c = max(0.0, min(1.0, float(c)))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _face_quality_2d(pts: list[tuple[float, float]]) -> tuple[float, float, float]:
    """Return (area, max_edge_len, isoperimetric_q) for a 2D polygon."""
    n = len(pts)
    if n < 3:
        return 0.0, 0.0, 0.0
    area2 = 0.0
    perim = 0.0
    max_e = 0.0
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area2 += x0 * y1 - x1 * y0
        el = math.hypot(x1 - x0, y1 - y0)
        perim += el
        if el > max_e:
            max_e = el
    area = 0.5 * abs(area2)
    q = (4.0 * math.pi * area / (perim * perim)) if perim > 1e-12 else 0.0
    return area, max_e, q


def _signed_area_2d(ring: list[tuple[float, float]]) -> float:
    n = len(ring)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return 0.5 * s


def _ring_aabb_2d(ring: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return (min(xs), min(ys), max(xs), max(ys))


def _aabb_overlap_2d(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    eps: float = 1e-4,
) -> bool:
    return (a[2] > b[0] + eps) and (b[2] > a[0] + eps) and (a[3] > b[1] + eps) and (b[3] > a[1] + eps)


def clip_ring_to_bbox_2d(
    ring: list[tuple[float, float]] | list[list[float]],
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
) -> list[tuple[float, float]]:
    """Sutherland-Hodgman clip of a 2D polygon ring to an axis-aligned XY bounding box."""
    poly = [(float(p[0]), float(p[1])) for p in ring]
    if len(poly) < 3:
        return []

    def _clip_edge(
        pts: list[tuple[float, float]],
        inside_fn,
        intersect_fn,
    ) -> list[tuple[float, float]]:
        if not pts:
            return []
        out: list[tuple[float, float]] = []
        s = pts[-1]
        s_in = inside_fn(s)
        for e in pts:
            e_in = inside_fn(e)
            if e_in:
                if not s_in:
                    out.append(intersect_fn(s, e))
                out.append(e)
            elif s_in:
                out.append(intersect_fn(s, e))
            s = e
            s_in = e_in
        return out

    def _ix_x(x_val: float):
        def _fn(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
            dx = b[0] - a[0]
            t = (x_val - a[0]) / dx if abs(dx) > 1e-12 else 0.0
            return (x_val, a[1] + t * (b[1] - a[1]))

        return _fn

    def _ix_y(y_val: float):
        def _fn(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
            dy = b[1] - a[1]
            t = (y_val - a[1]) / dy if abs(dy) > 1e-12 else 0.0
            return (a[0] + t * (b[0] - a[0]), y_val)

        return _fn

    poly = _clip_edge(poly, lambda p: p[0] >= xmin - 1e-9, _ix_x(xmin))
    poly = _clip_edge(poly, lambda p: p[0] <= xmax + 1e-9, _ix_x(xmax))
    poly = _clip_edge(poly, lambda p: p[1] >= ymin - 1e-9, _ix_y(ymin))
    poly = _clip_edge(poly, lambda p: p[1] <= ymax + 1e-9, _ix_y(ymax))
    # Clamp numerical noise strictly inside [xmin, xmax] x [ymin, ymax]
    return [
        (min(xmax, max(xmin, p[0])), min(ymax, max(ymin, p[1])))
        for p in poly
    ]


def _clip_convex_polygons_2d(
    subject: list[tuple[float, float]],
    clip: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Sutherland-Hodgman intersection of two CCW convex 2D polygons."""
    out = list(subject)
    if len(out) < 3 or len(clip) < 3:
        return []
    n_clip = len(clip)
    for i in range(n_clip):
        a = clip[i]
        b = clip[(i + 1) % n_clip]
        ex, ey = b[0] - a[0], b[1] - a[1]
        inp = out
        out = []
        if not inp:
            break
        s = inp[-1]
        s_in = (ex * (s[1] - a[1]) - ey * (s[0] - a[0])) >= -1e-9
        for e in inp:
            e_in = (ex * (e[1] - a[1]) - ey * (e[0] - a[0])) >= -1e-9
            if e_in:
                if not s_in:
                    dx, dy = e[0] - s[0], e[1] - s[1]
                    den = ex * dy - ey * dx
                    if abs(den) > 1e-12:
                        t = ((a[0] - s[0]) * ey - (a[1] - s[1]) * ex) / (-den)
                        out.append((s[0] + t * dx, s[1] + t * dy))
                out.append(e)
            elif s_in:
                dx, dy = e[0] - s[0], e[1] - s[1]
                den = ex * dy - ey * dx
                if abs(den) > 1e-12:
                    t = ((a[0] - s[0]) * ey - (a[1] - s[1]) * ex) / (-den)
                    out.append((s[0] + t * dx, s[1] + t * dy))
            s = e
            s_in = e_in
    return out


def _clean_ring_2d(
    ring: list[tuple[float, float]] | list[list[float]],
    *,
    want_ccw: bool,
    dup_tol: float = 1e-4,
    collinear_tol: float = 0.004,
) -> list[tuple[float, float]]:
    """Deduplicate consecutive vertices, remove collinear points, and set orientation."""
    pts: list[tuple[float, float]] = []
    for p in ring:
        x, y = float(p[0]), float(p[1])
        if not pts or math.hypot(x - pts[-1][0], y - pts[-1][1]) > dup_tol:
            pts.append((x, y))
    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= dup_tol:
        pts.pop()
    if len(pts) < 3:
        return []

    changed = True
    while changed and len(pts) >= 3:
        changed = False
        nxt: list[tuple[float, float]] = []
        n = len(pts)
        for i in range(n):
            a = pts[(i - 1) % n]
            b = pts[i]
            c = pts[(i + 1) % n]
            acx, acy = c[0] - a[0], c[1] - a[1]
            ac_len = math.hypot(acx, acy)
            if ac_len <= dup_tol:
                changed = True
                continue
            cross = abs((b[0] - a[0]) * acy - (b[1] - a[1]) * acx)
            dist = cross / ac_len
            dot = (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1])
            if dist <= collinear_tol and dot >= 0.0:
                changed = True
                continue
            nxt.append(b)
        pts = nxt
    if len(pts) < 3:
        return []

    sa = _signed_area_2d(pts)
    if abs(sa) < 1e-8:
        return []
    if want_ccw and sa < 0.0:
        pts.reverse()
    elif not want_ccw and sa > 0.0:
        pts.reverse()
    return pts


def _subdivide_long_ring_edges(
    ring: list[tuple[float, float]],
    max_edge_len: float,
) -> list[tuple[float, float]]:
    """Subdivide boundary edges exceeding `max_edge_len` so vertical side quads stay well-shaped."""
    if max_edge_len <= 1e-4 or len(ring) < 3:
        return list(ring)
    out: list[tuple[float, float]] = []
    n = len(ring)
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        el = math.hypot(x1 - x0, y1 - y0)
        segs = max(1, int(math.ceil(el / max_edge_len)))
        for k in range(segs):
            t = k / segs
            out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    return out


def _point_in_ring_2d(px: float, py: float, ring: list[tuple[float, float]]) -> bool:
    """Ray-casting 2D point-in-polygon test."""
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-30) + xi):
            inside = not inside
        j = i
    return inside


def _point_in_polygon_with_holes(
    px: float,
    py: float,
    outer: list[tuple[float, float]],
    holes: list[list[tuple[float, float]]],
) -> bool:
    if not _point_in_ring_2d(px, py, outer):
        return False
    for h in holes:
        if _point_in_ring_2d(px, py, h):
            return False
    return True


def _is_strictly_convex_quad_2d(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    min_sin_angle: float = 0.08,
) -> bool:
    """Check strict 2D CCW convexity and reject near-180 deg / near-0 deg corners."""
    pts = (p0, p1, p2, p3)
    for i in range(4):
        a = pts[i]
        b = pts[(i + 1) % 4]
        c = pts[(i + 2) % 4]
        e1x, e1y = b[0] - a[0], b[1] - a[1]
        e2x, e2y = c[0] - b[0], c[1] - b[1]
        l1 = math.hypot(e1x, e1y)
        l2 = math.hypot(e2x, e2y)
        if l1 <= 1e-6 or l2 <= 1e-6:
            return False
        cross = e1x * e2y - e1y * e2x
        if cross <= min_sin_angle * l1 * l2:
            return False
    return True


def _merge_sorted_breaks(vals: list[float], lo: float, hi: float, tol: float = 0.005) -> list[float]:
    """Clamp breaks to [lo, hi], sort, and merge breaks closer than `tol` (preserving exact lo/hi)."""
    clamped = [lo, hi]
    for v in vals:
        if lo + tol < v < hi - tol:
            clamped.append(float(v))
    clamped.sort()
    merged = [clamped[0]]
    for v in clamped[1:]:
        if v - merged[-1] >= tol:
            merged.append(v)
    if merged[-1] != hi:
        if hi - merged[-1] < tol and len(merged) >= 2:
            merged[-1] = hi
        else:
            merged.append(hi)
    return merged


def _subdivide_breaks_for_aspect(breaks: list[float], max_step: float) -> list[float]:
    """Insert evenly spaced breaks inside any span larger than `max_step`."""
    if max_step <= 1e-4 or len(breaks) < 2:
        return list(breaks)
    out = [breaks[0]]
    for i in range(len(breaks) - 1):
        a, b = breaks[i], breaks[i + 1]
        span = b - a
        segs = max(1, int(math.ceil(span / max_step)))
        for k in range(1, segs + 1):
            out.append(a + span * (k / segs))
    return out


def decompose_wall_quad_grid(
    wall: dict[str, Any],
    openings: list[dict[str, Any]],
    *,
    world_bbox: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Decompose a single wall prism with 3D openings & material bands into a 2D solid quad-grid.

    Pure-Python (testable without `bpy`). When `world_bbox` is supplied, clamps the wall's
    footprint and Z range cleanly inside the Stage 1 reference bbox (prevents unpaired
    perimeter sheet extrapolation from overshooting `world_bbox`).
    """
    z0 = float(wall["z0"])
    z1 = float(wall["z1"])
    if world_bbox is not None:
        bmin = world_bbox["min"]
        bmax = world_bbox["max"]
        z0 = max(z0, float(bmin[2]))
        z1 = min(z1, float(bmax[2]))
    height = z1 - z0
    if height <= 1e-4:
        return None

    fp_raw = wall.get("footprint") or []
    if len(fp_raw) < 3:
        return None
    if world_bbox is not None:
        bmin = world_bbox["min"]
        bmax = world_bbox["max"]
        fp = clip_ring_to_bbox_2d(
            fp_raw,
            float(bmin[0]),
            float(bmin[1]),
            float(bmax[0]),
            float(bmax[1]),
        )
        fp = _clean_ring_2d(fp, want_ccw=True, collinear_tol=1e-4)
        if len(fp) < 3:
            return None
    else:
        fp = [(float(p[0]), float(p[1])) for p in fp_raw]

    theta = math.radians(float(wall["angle_deg"]))
    n_vec = (math.cos(theta), math.sin(theta))
    t_vec = (-math.sin(theta), math.cos(theta))

    # Project footprint onto (t_vec, n_vec) anchored at fp[0] in float64 for far-from-origin precision
    ref_x, ref_y = float(fp[0][0]), float(fp[0][1])
    us = [(float(px) - ref_x) * t_vec[0] + (float(py) - ref_y) * t_vec[1] for px, py in fp]
    vs = [(float(px) - ref_x) * n_vec[0] + (float(py) - ref_y) * n_vec[1] for px, py in fp]
    u_min, u_max = min(us), max(us)
    v_min, v_max = min(vs), max(vs)

    length = u_max - u_min
    thickness = v_max - v_min
    if length <= 1e-4 or thickness <= 1e-4:
        return None

    # Project openings into local (u, z) rectangles clipped to [u_min, u_max] x [z0, z1]
    op_rects: list[tuple[float, float, float, float]] = []
    u_raw: list[float] = []
    z_raw: list[float] = []
    for op in openings:
        op_fp = op.get("footprint_2d")
        if op_fp and len(op_fp) >= 3:
            op_us = [
                (float(px) - ref_x) * t_vec[0] + (float(py) - ref_y) * t_vec[1]
                for px, py in op_fp
            ]
            ou0, ou1 = max(u_min, min(op_us)), min(u_max, max(op_us))
        else:
            cx, cy = float(op["center"][0]), float(op["center"][1])
            cu = (cx - ref_x) * t_vec[0] + (cy - ref_y) * t_vec[1]
            half_w = 0.5 * float(op.get("clear_size", op["size"])[0])
            ou0, ou1 = max(u_min, cu - half_w), min(u_max, cu + half_w)
        oz0 = max(z0, float(op["z0"]))
        oz1 = min(z1, float(op["z1"]))
        if (ou1 - ou0) > 0.02 and (oz1 - oz0) > 0.02:
            op_rects.append((ou0, oz0, ou1, oz1))
            u_raw.extend([ou0, ou1])
            z_raw.extend([oz0, oz1])

    # Include horizontal material_zone Z boundaries so Stage 3 has exact manifold material bands
    mat_zones = wall.get("material_zones") or []
    for mz in mat_zones:
        mza, mzb = float(mz["z0"]), float(mz["z1"])
        if z0 + 0.04 < mza < z1 - 0.04:
            z_raw.append(mza)
        if z0 + 0.04 < mzb < z1 - 0.04:
            z_raw.append(mzb)

    u_breaks = _merge_sorted_breaks(u_raw, u_min, u_max, tol=0.01)
    z_breaks = _merge_sorted_breaks(z_raw, z0, z1, tol=0.01)

    # Guarantee zero needle slivers on top/bottom caps (du vs thickness) AND side faces (du vs dz)
    min_dz = min(z_breaks[j + 1] - z_breaks[j] for j in range(len(z_breaks) - 1))
    max_u_step = min(
        SAFE_WALL_MAX_ASPECT * thickness,
        SAFE_WALL_MAX_ASPECT * max(min_dz, 0.15),
    )
    if max_u_step < 0.45:
        max_u_step = 0.45
    u_breaks = _subdivide_breaks_for_aspect(u_breaks, max_u_step)

    min_du = min(u_breaks[i + 1] - u_breaks[i] for i in range(len(u_breaks) - 1))
    max_z_step = min(
        SAFE_WALL_MAX_ASPECT * thickness,
        SAFE_WALL_MAX_ASPECT * max(min_du, 0.15),
    )
    if max_z_step < 0.45:
        max_z_step = 0.45
    z_breaks = _subdivide_breaks_for_aspect(z_breaks, max_z_step)

    nu = len(u_breaks) - 1
    nz = len(z_breaks) - 1
    solid = [[True for _ in range(nz)] for _ in range(nu)]

    for i in range(nu):
        u_mid = 0.5 * (u_breaks[i] + u_breaks[i + 1])
        for j in range(nz):
            z_mid = 0.5 * (z_breaks[j] + z_breaks[j + 1])
            for ou0, oz0, ou1, oz1 in op_rects:
                if ou0 <= u_mid <= ou1 and oz0 <= z_mid <= oz1:
                    solid[i][j] = False
                    break

    if not any(solid[i][j] for i in range(nu) for j in range(nz)):
        return None

    dom_mat = wall.get("material_slot") or "mat_default"
    neg_mats: list[str] = []
    pos_mats: list[str] = []
    for j in range(nz):
        za, zb = z_breaks[j], z_breaks[j + 1]
        best_neg = (0.0, dom_mat)
        best_pos = (0.0, dom_mat)
        for mz in mat_zones:
            ov = min(zb, float(mz["z1"])) - max(za, float(mz["z0"]))
            if ov <= 1e-4:
                continue
            score = ov * max(float(mz.get("area_m2", 1.0)), 1e-4)
            if mz.get("side") == "neg" and score > best_neg[0]:
                best_neg = (score, mz["material_slot"])
            elif mz.get("side") == "pos" and score > best_pos[0]:
                best_pos = (score, mz["material_slot"])
        neg_mats.append(best_neg[1])
        pos_mats.append(best_pos[1])

    # Exact world footprint clipped to world_bbox (may be clipped polygon for oblique boundary walls)
    return {
        "wall_id": wall["id"],
        "ref_xy": (ref_x, ref_y),
        "t_vec": t_vec,
        "n_vec": n_vec,
        "u_breaks": u_breaks,
        "z_breaks": z_breaks,
        "v_min": v_min,
        "v_max": v_max,
        "solid": solid,
        "dom_mat": dom_mat,
        "neg_mats": neg_mats,
        "pos_mats": pos_mats,
        "opening_count": len(op_rects),
        "clipped_footprint": fp,
    }


def assert_stage2_gates(
    report: dict[str, Any],
    *,
    max_bbox_delta_m: float = MAX_BBOX_DELTA_M,
    strict: bool = True,
) -> tuple[bool, list[str]]:
    """Evaluate all hard Stage 2 (`MRE-3`) assertions against an inspection report."""
    failures: list[str] = []
    totals = report.get("totals", {})

    if totals.get("face_count", 0) <= 0:
        failures.append("face_count must be > 0")
    if totals.get("open_edges", -1) != 0:
        failures.append(f"open_edges == {totals.get('open_edges')} (expected 0)")
    if totals.get("non_manifold", -1) != 0:
        failures.append(f"non_manifold == {totals.get('non_manifold')} (expected 0)")
    if totals.get("reversed_normals", -1) != 0:
        failures.append(f"reversed_normals == {totals.get('reversed_normals')} (expected 0)")
    if totals.get("max_fv", 99) > 4:
        failures.append(f"max_fv == {totals.get('max_fv')} (expected <= 4)")
    if totals.get("concave_faces", -1) != 0:
        failures.append(f"concave_faces == {totals.get('concave_faces')} (expected 0)")
    if totals.get("needle_slivers", -1) != 0:
        failures.append(f"needle_slivers == {totals.get('needle_slivers')} (expected 0)")
    if totals.get("coplanar_overlap_pairs", 0) != 0:
        failures.append(
            f"coplanar_overlap_pairs == {totals.get('coplanar_overlap_pairs')} "
            f"(area={totals.get('coplanar_overlap_area_m2', 0.0):.4f} m2, expected 0)"
        )
    if totals.get("mesh_validate_errors", -1) != 0:
        failures.append(f"mesh_validate_errors == {totals.get('mesh_validate_errors')} (expected 0)")

    bbox_delta = report.get("max_bbox_delta_m")
    if bbox_delta is None:
        failures.append("max_bbox_delta_m missing from report")
    elif float(bbox_delta) > max_bbox_delta_m:
        failures.append(f"max_bbox_delta_m == {bbox_delta:.4f} > {max_bbox_delta_m}")

    if not report.get("material_slots"):
        failures.append("material_slots empty (must preserve Stage 1 .mtl materials)")

    passed = len(failures) == 0
    if strict and not passed:
        raise AssertionError("Stage 2 hard gate failure: " + "; ".join(failures))
    return passed, failures


# ---------------------------------------------------------------------------
# Host Python Subprocess Wrappers (Invoke Headless Blender 5.1)
# ---------------------------------------------------------------------------


def _parse_sentinel_json(stdout: str, sentinel: str) -> dict[str, Any]:
    decoder = json.JSONDecoder()
    for line in reversed(stdout.splitlines()):
        idx = line.find(sentinel + " ")
        if idx != -1:
            payload = line[idx + len(sentinel) + 1 :].lstrip()
            obj, _end = decoder.raw_decode(payload)
            return obj
    raise RuntimeError(
        f"Blender headless run did not emit sentinel '{sentinel}'. "
        f"Tail stdout:\n{stdout[-2000:]}"
    )


def generate_blend_from_blueprint(
    blueprint_path: str | pathlib.Path,
    out_blend: str | pathlib.Path,
    *,
    out_report: str | pathlib.Path | None = None,
    render_dir: str | pathlib.Path | None = None,
    blender_bin: str | pathlib.Path | None = None,
    timeout_s: int = 300,
) -> dict[str, Any]:
    """Run Stage 2 Pure Blender 5.1 solid generator in headless `--factory-startup --background`."""
    bp_path = pathlib.Path(blueprint_path).resolve()
    if not bp_path.exists():
        raise FileNotFoundError(f"Blueprint JSON not found: {bp_path}")
    bp_meta = json.loads(bp_path.read_text(encoding="utf-8"))
    read_only_src = bp_meta.get("read_only_source")

    blend_out = check_protected_output_path(out_blend, read_only_src)
    blend_out.parent.mkdir(parents=True, exist_ok=True)

    rep_out: pathlib.Path | None = None
    if out_report is not None:
        rep_out = check_protected_output_path(out_report, read_only_src)
        rep_out.parent.mkdir(parents=True, exist_ok=True)

    ren_out: pathlib.Path | None = None
    if render_dir is not None:
        ren_out = check_protected_output_path(render_dir, read_only_src)
        ren_out.mkdir(parents=True, exist_ok=True)

    blender_exe = find_blender_bin(blender_bin)
    script_path = pathlib.Path(__file__).resolve()

    cmd = [
        str(blender_exe),
        "--factory-startup",
        "--background",
        "--python",
        str(script_path),
        "--",
        "--blueprint",
        str(bp_path),
        "--out-blend",
        str(blend_out),
    ]
    if rep_out is not None:
        cmd.extend(["--out-report", str(rep_out)])
    if ren_out is not None:
        cmd.extend(["--render-dir", str(ren_out)])

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    try:
        report = _parse_sentinel_json(proc.stdout, STAGE2_SENTINEL)
    except RuntimeError as exc:
        raise RuntimeError(
            f"{exc}\nreturncode={proc.returncode}\nstderr:\n{proc.stderr[-2000:]}"
        ) from exc
    return report


def inspect_blend_file(
    blend_path: str | pathlib.Path,
    *,
    blueprint_path: str | pathlib.Path | None = None,
    blender_bin: str | pathlib.Path | None = None,
    timeout_s: int = 180,
) -> dict[str, Any]:
    """Independently open a `.blend` file in headless Blender 5.1 and measure all Stage 2 gates."""
    b_path = pathlib.Path(blend_path).resolve()
    if not b_path.exists():
        raise FileNotFoundError(f"Blend file not found: {b_path}")

    blender_exe = find_blender_bin(blender_bin)
    script_path = pathlib.Path(__file__).resolve()
    cmd = [
        str(blender_exe),
        "--factory-startup",
        "--background",
        str(b_path),
        "--python",
        str(script_path),
        "--",
        "--inspect-only",
    ]
    if blueprint_path is not None:
        cmd.extend(["--blueprint", str(pathlib.Path(blueprint_path).resolve())])

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    try:
        return _parse_sentinel_json(proc.stdout, INSPECT_SENTINEL)
    except RuntimeError as exc:
        raise RuntimeError(
            f"{exc}\nreturncode={proc.returncode}\nstderr:\n{proc.stderr[-2000:]}"
        ) from exc


# ---------------------------------------------------------------------------
# Blender 5.1 Native `bpy` / `bmesh` / `mathutils` Solid Construction
# ---------------------------------------------------------------------------


def _run_in_blender(args: argparse.Namespace) -> int:
    import bmesh
    import bpy
    from mathutils import Vector
    from mathutils.geometry import delaunay_2d_cdt

    # ---- 1. Pure-Blender 2D CDT Boolean Subtraction + Sliver Refinement + Convex Quad Pairing ----

    def _cdt_triangulate_polygon(
        outer: list[tuple[float, float]],
        holes: list[list[tuple[float, float]]],
        steiner_pts: list[tuple[float, float]],
        cutters: list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]], tuple[float, float, float, float]]] | None = None,
    ) -> tuple[list[tuple[float, float]], list[tuple[int, int, int]], set[tuple[int, int]]]:
        """Run Blender 5.1 `delaunay_2d_cdt` for `(outer \\ holes) \\ Union(cutters)`."""
        v_coords: list[Vector] = []
        edges: list[tuple[int, int]] = []

        def _add_ring(ring: list[tuple[float, float]]) -> None:
            start = len(v_coords)
            n = len(ring)
            for x, y in ring:
                v_coords.append(Vector((x, y)))
            for i in range(n):
                edges.append((start + i, start + ((i + 1) % n)))

        _add_ring(outer)
        for h in holes:
            _add_ring(h)
        if cutters:
            for c_outer, c_holes, _c_aabb in cutters:
                _add_ring(c_outer)
                for ch in c_holes:
                    _add_ring(ch)
        for sx, sy in steiner_pts:
            v_coords.append(Vector((sx, sy)))

        out_verts, _out_edges, out_faces, _ov, _oe, _of = delaunay_2d_cdt(
            v_coords,
            edges,
            [],
            0,  # full CDT triangulation preserving all constraint edges & computing intersections
            1e-4,
            False,
        )
        pts2d = [(float(v.x), float(v.y)) for v in out_verts]

        kept_tris: list[tuple[int, int, int]] = []
        for f in out_faces:
            if len(f) != 3:
                continue
            i0, i1, i2 = int(f[0]), int(f[1]), int(f[2])
            p0, p1, p2 = pts2d[i0], pts2d[i1], pts2d[i2]
            sa = 0.5 * ((p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0]))
            area = abs(sa)
            max_e = max(
                math.hypot(p1[0] - p0[0], p1[1] - p0[1]),
                math.hypot(p2[0] - p1[0], p2[1] - p1[1]),
                math.hypot(p0[0] - p2[0], p0[1] - p2[1]),
            )
            # Reject float32 collinear blister triangles along subdivided straight edges
            if area < 1e-6 or max_e < 1e-6 or (2.0 * area / max_e) < 5e-4:
                continue
            if sa < 0.0:
                i1, i2 = i2, i1
            cx = (p0[0] + p1[0] + p2[0]) / 3.0
            cy = (p0[1] + p1[1] + p2[1]) / 3.0
            if not _point_in_polygon_with_holes(cx, cy, outer, holes):
                continue
            if cutters:
                blocked = False
                for c_outer, c_holes, c_aabb in cutters:
                    if c_aabb[0] <= cx <= c_aabb[2] and c_aabb[1] <= cy <= c_aabb[3]:
                        if _point_in_polygon_with_holes(cx, cy, c_outer, c_holes):
                            blocked = True
                            break
                if blocked:
                    continue
            kept_tris.append((i0, i1, i2))

        edge_counts: dict[tuple[int, int], int] = collections.Counter()
        for i0, i1, i2 in kept_tris:
            for a, b in ((i0, i1), (i1, i2), (i2, i0)):
                key = (a, b) if a < b else (b, a)
                edge_counts[key] += 1
        boundary_set = {k for k, cnt in edge_counts.items() if cnt == 1}
        return pts2d, kept_tris, boundary_set

    def _split_boundary_ring_edge(
        rings: list[list[tuple[float, float]]],
        pa: tuple[float, float],
        pb: tuple[float, float],
        tol: float = 1e-3,
    ) -> bool:
        """If (pa, pb) lies on or along any boundary ring edge, insert its midpoint and return True."""
        # Pass 1: exact segment endpoint match
        for ring in rings:
            n = len(ring)
            for i in range(n):
                r0 = ring[i]
                r1 = ring[(i + 1) % n]
                d_fwd = math.hypot(r0[0] - pa[0], r0[1] - pa[1]) + math.hypot(r1[0] - pb[0], r1[1] - pb[1])
                d_rev = math.hypot(r0[0] - pb[0], r0[1] - pb[1]) + math.hypot(r1[0] - pa[0], r1[1] - pa[1])
                if min(d_fwd, d_rev) <= tol:
                    mid = (0.5 * (r0[0] + r1[0]), 0.5 * (r0[1] + r1[1]))
                    ring.insert(i + 1, mid)
                    return True
        # Pass 2: (pa, pb) is a sub-segment of a longer constraint edge split by a cutter intersection
        mid = (0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1]))
        for ring in rings:
            n = len(ring)
            for i in range(n):
                r0 = ring[i]
                r1 = ring[(i + 1) % n]
                dx, dy = r1[0] - r0[0], r1[1] - r0[1]
                rlen = math.hypot(dx, dy)
                if rlen <= 1e-4:
                    continue
                t = ((mid[0] - r0[0]) * dx + (mid[1] - r0[1]) * dy) / (rlen * rlen)
                if 0.01 < t < 0.99:
                    px = r0[0] + t * dx
                    py = r0[1] + t * dy
                    if math.hypot(mid[0] - px, mid[1] - py) <= tol:
                        ring.insert(i + 1, (px, py))
                        return True
        return False

    def _pair_triangles_into_convex_quads(
        pts2d: list[tuple[float, float]],
        tris: list[tuple[int, int, int]],
    ) -> list[tuple[int, ...]]:
        """Greedily pair adjacent interior triangles into strictly convex, non-sliver quads."""
        edge_to_tris: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
        for ti, (a, b, c) in enumerate(tris):
            for u, v in ((a, b), (b, c), (c, a)):
                key = (u, v) if u < v else (v, u)
                edge_to_tris[key].append(ti)

        candidates: list[tuple[float, int, int, tuple[int, int, int, int]]] = []
        for (u, v), tlist in edge_to_tris.items():
            if len(tlist) != 2:
                continue
            t0_idx, t1_idx = tlist
            t0 = tris[t0_idx]
            t1 = tris[t1_idx]
            a = next(x for x in t0 if x != u and x != v)
            b = next(x for x in t1 if x != u and x != v)
            t0_edges = ((t0[0], t0[1]), (t0[1], t0[2]), (t0[2], t0[0]))
            if (u, v) in t0_edges:
                quad = (a, u, b, v)
            else:
                quad = (a, v, b, u)

            qpts = [pts2d[idx] for idx in quad]
            if not _is_strictly_convex_quad_2d(qpts[0], qpts[1], qpts[2], qpts[3]):
                continue
            _qa, q_max_e, q_val = _face_quality_2d(qpts)
            if q_val < SAFE_CAP_Q_TARGET and q_max_e > 0.48:
                continue

            diag_len = math.hypot(pts2d[u][0] - pts2d[v][0], pts2d[u][1] - pts2d[v][1])
            score = q_val * 2.0 + min(diag_len / max(q_max_e, 1e-6), 1.5)
            candidates.append((score, t0_idx, t1_idx, quad))

        candidates.sort(key=lambda item: item[0], reverse=True)
        used = [False] * len(tris)
        faces: list[tuple[int, ...]] = []
        for _score, t0_idx, t1_idx, quad in candidates:
            if used[t0_idx] or used[t1_idx]:
                continue
            used[t0_idx] = True
            used[t1_idx] = True
            faces.append(quad)
        for ti, tri in enumerate(tris):
            if not used[ti]:
                faces.append(tri)
        return faces

    def _split_2d_edge_connected_components(
        faces: list[tuple[int, ...]],
    ) -> list[list[tuple[int, ...]]]:
        """Split 2D faces into edge-adjacent manifold components (isolates vertex-only pinches)."""
        edge_to_f: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
        for fi, face in enumerate(faces):
            n = len(face)
            for i in range(n):
                u, v = face[i], face[(i + 1) % n]
                key = (u, v) if u < v else (v, u)
                edge_to_f[key].append(fi)

        visited = [False] * len(faces)
        comps: list[list[tuple[int, ...]]] = []
        for start in range(len(faces)):
            if visited[start]:
                continue
            comp: list[tuple[int, ...]] = []
            q = collections.deque([start])
            visited[start] = True
            while q:
                cur = q.popleft()
                comp.append(faces[cur])
                f = faces[cur]
                nf = len(f)
                for i in range(nf):
                    u, v = f[i], f[(i + 1) % nf]
                    key = (u, v) if u < v else (v, u)
                    for nb in edge_to_f[key]:
                        if not visited[nb]:
                            visited[nb] = True
                            q.append(nb)
            comps.append(comp)
        return comps

    def _detach_pinch_vertices_2d(
        pts2d: list[tuple[float, float]],
        comp_faces: list[tuple[int, ...]],
    ) -> tuple[list[tuple[float, float]], list[tuple[int, ...]]]:
        """Duplicate any 2D vertex whose incident faces split into >1 edge-adjacent fan."""
        local_pts = list(pts2d)
        faces = [list(f) for f in comp_faces]
        vert_to_f: dict[int, list[int]] = collections.defaultdict(list)
        for fi, f in enumerate(faces):
            for v in f:
                vert_to_f[v].append(fi)

        for v, flist in list(vert_to_f.items()):
            if len(flist) <= 1:
                continue
            adj: dict[int, list[int]] = {fi: [] for fi in flist}
            edge_map: dict[int, list[int]] = collections.defaultdict(list)
            for fi in flist:
                f = faces[fi]
                nf = len(f)
                idx = f.index(v)
                n_prev = f[(idx - 1) % nf]
                n_next = f[(idx + 1) % nf]
                edge_map[n_prev].append(fi)
                edge_map[n_next].append(fi)
            for nb_faces in edge_map.values():
                if len(nb_faces) == 2:
                    a, b = nb_faces
                    adj[a].append(b)
                    adj[b].append(a)
            seen: set[int] = set()
            fans: list[list[int]] = []
            for fi in flist:
                if fi in seen:
                    continue
                fan: list[int] = []
                q = collections.deque([fi])
                seen.add(fi)
                while q:
                    cur = q.popleft()
                    fan.append(cur)
                    for nb in adj[cur]:
                        if nb not in seen:
                            seen.add(nb)
                            q.append(nb)
                fans.append(fan)
            if len(fans) > 1:
                for extra_fan in fans[1:]:
                    new_vid = len(local_pts)
                    local_pts.append(local_pts[v])
                    for fi in extra_fan:
                        faces[fi] = [new_vid if x == v else x for x in faces[fi]]
        return local_pts, [tuple(f) for f in faces]

    def _orient_shell_outward(bm: bmesh.types.BMesh, shell_faces: list[bmesh.types.BMFace]) -> None:
        """Guarantee outward normals on a closed manifold shell via recalc + signed volume check."""
        if not shell_faces:
            return
        bmesh.ops.recalc_face_normals(bm, faces=shell_faces)
        verts_seen: set[bmesh.types.BMVert] = set()
        for f in shell_faces:
            for v in f.verts:
                verts_seen.add(v)
        cx = sum(v.co.x for v in verts_seen) / len(verts_seen)
        cy = sum(v.co.y for v in verts_seen) / len(verts_seen)
        cz = sum(v.co.z for v in verts_seen) / len(verts_seen)
        vol6 = 0.0
        for f in shell_faces:
            fvs = f.verts
            p0 = (fvs[0].co.x - cx, fvs[0].co.y - cy, fvs[0].co.z - cz)
            for k in range(1, len(fvs) - 1):
                p1 = (fvs[k].co.x - cx, fvs[k].co.y - cy, fvs[k].co.z - cz)
                p2 = (fvs[k + 1].co.x - cx, fvs[k + 1].co.y - cy, fvs[k + 1].co.z - cz)
                crx = p1[1] * p2[2] - p1[2] * p2[1]
                cry = p1[2] * p2[0] - p1[0] * p2[2]
                crz = p1[0] * p2[1] - p1[1] * p2[0]
                vol6 += p0[0] * crx + p0[1] * cry + p0[2] * crz
        if vol6 < 0.0:
            bmesh.ops.reverse_faces(bm, faces=shell_faces)

    def _extrude_polygon_solid(
        bm: bmesh.types.BMesh,
        outer_local: list[tuple[float, float]],
        holes_local: list[list[tuple[float, float]]],
        z0: float,
        z1: float,
        *,
        origin_xy: tuple[float, float],
        top_mat_idx: int,
        bottom_mat_idx: int,
        side_mat_idx: int,
        cutters: list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]], tuple[float, float, float, float]]] | None = None,
        side_bands: list[tuple[float, float, int, int]] | None = None,
        wall_n_vec: tuple[float, float] | None = None,
    ) -> int:
        """Extrude `((outer \\ holes) \\ Union(cutters))` into watertight convex-quad/tri solid(s).

        Supports optional per-Z-band `side_bands` `(za, zb, neg_mat_idx, pos_mat_idx)` and
        wall normal `wall_n_vec` so trimmed walls preserve exact `material_zones` without
        introducing internal horizontal caps.
        """
        h = z1 - z0
        if h <= 1e-4 or len(outer_local) < 3:
            return 0
        ox, oy = origin_xy

        # Pre-subdivide long boundary edges so side quads never become needle slivers
        if side_bands:
            band_min_h = min((zb - za) for za, zb, _, _ in side_bands if (zb - za) > 1e-4)
            eff_h = min(h, max(band_min_h, 0.15))
        else:
            eff_h = h
        max_side_edge = min(12.0, SAFE_SIDE_MAX_ASPECT * eff_h)
        if max_side_edge < 0.45:
            max_side_edge = 0.45

        outer_work = _subdivide_long_ring_edges(outer_local, max_side_edge)
        holes_work = [_subdivide_long_ring_edges(hr, max_side_edge) for hr in holes_local]
        cutters_work: list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]], tuple[float, float, float, float]]] = []
        all_split_rings: list[list[tuple[float, float]]] = [outer_work] + holes_work
        if cutters:
            for c_outer, c_holes, c_aabb in cutters:
                co_sub = _subdivide_long_ring_edges(c_outer, max_side_edge)
                ch_sub = [_subdivide_long_ring_edges(ch, max_side_edge) for ch in c_holes]
                cutters_work.append((co_sub, ch_sub, c_aabb))
                all_split_rings.append(co_sub)
                all_split_rings.extend(ch_sub)

        steiner_pts: list[tuple[float, float]] = []
        pts2d: list[tuple[float, float]] = []
        kept_tris: list[tuple[int, int, int]] = []
        boundary_set: set[tuple[int, int]] = set()

        def _pt_in_active(px: float, py: float) -> bool:
            if not _point_in_polygon_with_holes(px, py, outer_work, holes_work):
                return False
            for c_outer, c_holes, c_aabb in cutters_work:
                if c_aabb[0] <= px <= c_aabb[2] and c_aabb[1] <= py <= c_aabb[3]:
                    if _point_in_polygon_with_holes(px, py, c_outer, c_holes):
                        return False
            return True

        for _pass in range(20):
            pts2d, kept_tris, boundary_set = _cdt_triangulate_polygon(
                outer_work, holes_work, steiner_pts, cutters_work or None
            )
            if not kept_tris:
                return 0
            bad_tris: list[tuple[float, tuple[int, int, int]]] = []
            for tri in kept_tris:
                tpts = [pts2d[tri[0]], pts2d[tri[1]], pts2d[tri[2]]]
                _ta, t_max_e, t_q = _face_quality_2d(tpts)
                if t_q < SAFE_CAP_Q_TARGET and t_max_e > 0.48:
                    bad_tris.append((t_q, tri))

            # Also ensure no exposed boundary edge exceeds `max_side_edge` (prevents thin Z-band side slivers)
            long_b_edges: list[tuple[float, int, int]] = []
            for ea, eb in boundary_set:
                elen = math.hypot(pts2d[eb][0] - pts2d[ea][0], pts2d[eb][1] - pts2d[ea][1])
                if elen > max_side_edge and elen > 0.48:
                    long_b_edges.append((elen, ea, eb))

            if not bad_tris and not long_b_edges:
                break

            bad_tris.sort(key=lambda item: item[0])
            added_any = False
            split_edges_seen: set[tuple[int, int]] = set()
            for _elen, ea, eb in sorted(long_b_edges, reverse=True):
                ekey = (ea, eb) if ea < eb else (eb, ea)
                if ekey in split_edges_seen:
                    continue
                split_edges_seen.add(ekey)
                pa, pb = pts2d[ea], pts2d[eb]
                if _split_boundary_ring_edge(all_split_rings, pa, pb):
                    added_any = True
                else:
                    mx, my = 0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1])
                    if all(math.hypot(mx - sx, my - sy) > 0.002 for sx, sy in steiner_pts):
                        steiner_pts.append((mx, my))
                        added_any = True
            for _q, (i0, i1, i2) in bad_tris:
                edges_tri = [
                    (math.hypot(pts2d[b][0] - pts2d[a][0], pts2d[b][1] - pts2d[a][1]), a, b)
                    for a, b in ((i0, i1), (i1, i2), (i2, i0))
                ]
                edges_tri.sort(key=lambda x: x[0], reverse=True)
                elen, ea, eb = edges_tri[0]
                ekey = (ea, eb) if ea < eb else (eb, ea)
                if ekey in split_edges_seen:
                    continue
                split_edges_seen.add(ekey)
                pa, pb = pts2d[ea], pts2d[eb]
                if ekey in boundary_set:
                    if _split_boundary_ring_edge(all_split_rings, pa, pb):
                        added_any = True
                    else:
                        # Fallback if boundary edge arose from Steiner/intersection: add midpoint directly
                        mx, my = 0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1])
                        if all(math.hypot(mx - sx, my - sy) > 0.002 for sx, sy in steiner_pts):
                            steiner_pts.append((mx, my))
                            added_any = True
                else:
                    placed = False
                    cand_ts = (0.3333, 0.6667) if elen > 3.0 else (0.5,)
                    for t in cand_ts:
                        mx = pa[0] + (pb[0] - pa[0]) * t
                        my = pa[1] + (pb[1] - pa[1]) * t
                        if _pt_in_active(mx, my):
                            if all(math.hypot(mx - sx, my - sy) > 0.002 for sx, sy in steiner_pts):
                                steiner_pts.append((mx, my))
                                added_any = True
                                placed = True
                    if not placed:
                        for el2, a2, b2 in edges_tri[1:]:
                            ek2 = (a2, b2) if a2 < b2 else (b2, a2)
                            if el2 > 0.25 and ek2 in boundary_set:
                                if _split_boundary_ring_edge(all_split_rings, pts2d[a2], pts2d[b2]):
                                    added_any = True
                                    placed = True
                                    break
                    if not placed:
                        cx = (pts2d[i0][0] + pts2d[i1][0] + pts2d[i2][0]) / 3.0
                        cy = (pts2d[i0][1] + pts2d[i1][1] + pts2d[i2][1]) / 3.0
                        if all(math.hypot(cx - sx, cy - sy) > 0.001 for sx, sy in steiner_pts):
                            steiner_pts.append((cx, cy))
                            added_any = True
            if not added_any:
                break

        if not kept_tris:
            return 0

        # Peel residual sub-5mm hairline boundary blister triangles (only touching boundary -> zero pinholes)
        while len(kept_tris) > 1:
            ecnt: dict[tuple[int, int], int] = collections.Counter()
            for i0, i1, i2 in kept_tris:
                for a, b in ((i0, i1), (i1, i2), (i2, i0)):
                    ecnt[(a, b) if a < b else (b, a)] += 1
            bset = {k for k, c in ecnt.items() if c == 1}
            next_tris: list[tuple[int, int, int]] = []
            peeled = 0
            for tri in kept_tris:
                i0, i1, i2 = tri
                on_b = any(
                    ((a, b) if a < b else (b, a)) in bset
                    for a, b in ((i0, i1), (i1, i2), (i2, i0))
                )
                if on_b:
                    tpts = [pts2d[i0], pts2d[i1], pts2d[i2]]
                    ta, t_max_e, t_q = _face_quality_2d(tpts)
                    alt = (2.0 * ta / t_max_e) if t_max_e > 1e-12 else 0.0
                    is_sliver_blister = t_q < SLIVER_Q_THRESHOLD and t_max_e > SLIVER_L_THRESHOLD and alt < 0.008
                    is_cutter_skin = bool(cutters_work) and alt < 0.003
                    if is_sliver_blister or is_cutter_skin:
                        peeled += 1
                        continue
                next_tris.append(tri)
            kept_tris = next_tris
            if peeled == 0:
                break

        if not kept_tris:
            return 0

        cap_faces_2d = _pair_triangles_into_convex_quads(pts2d, kept_tris)
        components = _split_2d_edge_connected_components(cap_faces_2d)

        shells_built = 0
        for comp in components:
            # Drop sub-1cm numerical sliver dust left over ONLY from boolean cutter subtraction
            if cutters_work:
                comp_area = 0.0
                c_xs: list[float] = []
                c_ys: list[float] = []
                for f in comp:
                    fpts = [pts2d[vid] for vid in f]
                    fa, _, _ = _face_quality_2d(fpts)
                    comp_area += fa
                    for px, py in fpts:
                        c_xs.append(px)
                        c_ys.append(py)
                if comp_area < 0.004 or min(max(c_xs) - min(c_xs), max(c_ys) - min(c_ys)) < 0.01:
                    continue

            comp_pts, comp_faces = _detach_pinch_vertices_2d(pts2d, comp)

            dir_edges: set[tuple[int, int]] = set()
            for f in comp_faces:
                nf = len(f)
                for i in range(nf):
                    dir_edges.add((f[i], f[(i + 1) % nf]))
            boundary_dir = [(u, v) for (u, v) in dir_edges if (v, u) not in dir_edges]
            if not boundary_dir:
                continue

            # Build vertical Z layers combining `side_bands` + aspect subdivisions for micro-notches
            min_be = min(
                math.hypot(comp_pts[v][0] - comp_pts[u][0], comp_pts[v][1] - comp_pts[u][1])
                for u, v in boundary_dir
            )
            max_dz_safe = max(0.45, SAFE_SIDE_MAX_ASPECT * min_be)
            if side_bands:
                raw_z = [z0, z1]
                for za, zb, _, _ in side_bands:
                    if z0 + 0.01 < za < z1 - 0.01:
                        raw_z.append(za)
                    if z0 + 0.01 < zb < z1 - 0.01:
                        raw_z.append(zb)
                z_base = _merge_sorted_breaks(raw_z, z0, z1, tol=0.01)
            else:
                z_base = [z0, z1]

            z_levels = [z_base[0]]
            for zi in range(len(z_base) - 1):
                za, zb = z_base[zi], z_base[zi + 1]
                dz = zb - za
                q_min_side = (
                    4.0 * math.pi * (min_be * dz) / ((2.0 * (min_be + dz)) ** 2)
                    if (min_be + dz) > 1e-12
                    else 1.0
                )
                if q_min_side < SAFE_CAP_Q_TARGET and dz > 0.48:
                    segs = max(2, int(math.ceil(dz / min(0.45, max_dz_safe))))
                else:
                    segs = 1
                for k in range(1, segs + 1):
                    z_levels.append(za + dz * (k / segs))

            # Resolve (neg_mat, pos_mat) per vertical band layer
            layer_mats: list[tuple[int, int]] = []
            for k in range(len(z_levels) - 1):
                z_mid = 0.5 * (z_levels[k] + z_levels[k + 1])
                nm_i, pm_i = side_mat_idx, side_mat_idx
                if side_bands:
                    for za, zb, neg_i, pos_i in side_bands:
                        if za - 1e-3 <= z_mid <= zb + 1e-3:
                            nm_i, pm_i = neg_i, pos_i
                            break
                layer_mats.append((nm_i, pm_i))

            used_vids = sorted({vid for f in comp_faces for vid in f})
            b_vids = sorted({vid for e in boundary_dir for vid in e})
            v_bot: dict[int, bmesh.types.BMVert] = {}
            v_top: dict[int, bmesh.types.BMVert] = {}
            for vid in used_vids:
                wx = comp_pts[vid][0] + ox
                wy = comp_pts[vid][1] + oy
                v_bot[vid] = bm.verts.new((wx, wy, z0))
                v_top[vid] = bm.verts.new((wx, wy, z1))

            v_ring: list[dict[int, bmesh.types.BMVert]] = [v_bot]
            for k in range(1, len(z_levels) - 1):
                zk = z_levels[k]
                layer: dict[int, bmesh.types.BMVert] = {}
                for vid in b_vids:
                    wx = comp_pts[vid][0] + ox
                    wy = comp_pts[vid][1] + oy
                    layer[vid] = bm.verts.new((wx, wy, zk))
                v_ring.append(layer)
            v_ring.append(v_top)

            shell_faces: list[bmesh.types.BMFace] = []
            for f in comp_faces:
                f_top = bm.faces.new([v_top[vid] for vid in f])
                f_top.material_index = top_mat_idx
                f_top.smooth = False
                shell_faces.append(f_top)

                f_bot = bm.faces.new([v_bot[vid] for vid in reversed(f)])
                f_bot.material_index = bottom_mat_idx
                f_bot.smooth = False
                shell_faces.append(f_bot)

            for u, v in boundary_dir:
                # Outward 2D normal of CCW boundary edge (u -> v) is (+dy, -dx) / L
                edx = comp_pts[v][0] - comp_pts[u][0]
                edy = comp_pts[v][1] - comp_pts[u][1]
                elen = math.hypot(edx, edy)
                dot_n = 0.0
                if wall_n_vec is not None and elen > 1e-8:
                    dot_n = (edy / elen) * wall_n_vec[0] + (-edx / elen) * wall_n_vec[1]
                for k in range(len(z_levels) - 1):
                    nm_i, pm_i = layer_mats[k]
                    if wall_n_vec is not None and dot_n > 0.7:
                        s_mi = pm_i
                    elif wall_n_vec is not None and dot_n < -0.7:
                        s_mi = nm_i
                    else:
                        s_mi = side_mat_idx
                    f_side = bm.faces.new(
                        [v_ring[k][u], v_ring[k][v], v_ring[k + 1][v], v_ring[k + 1][u]]
                    )
                    f_side.material_index = s_mi
                    f_side.smooth = False
                    shell_faces.append(f_side)

            _orient_shell_outward(bm, shell_faces)
            shells_built += 1
        return shells_built

    # ---- 2. Independent Headless Blender Mesh Quality & Coplanar Overlap Auditor ----

    def _measure_coplanar_overlaps(mesh_objs: list[bpy.types.Object]) -> tuple[int, float]:
        """Exact same-normal coplanar polygon overlap audit (origin-shifted & far-from-origin safe)."""
        # Compute scene centroid once so plane distance `d` is never skewed by far-from-origin coords
        all_pts_sum = Vector((0.0, 0.0, 0.0))
        all_pts_n = 0
        for obj in mesh_objs:
            mw = obj.matrix_world
            for v in obj.data.vertices:
                all_pts_sum += mw @ v.co
                all_pts_n += 1
        scene_origin = (all_pts_sum / all_pts_n) if all_pts_n > 0 else Vector((0.0, 0.0, 0.0))

        raw_faces: list[tuple[tuple[float, float, float, int], Vector, Vector, float, list[Vector]]] = []
        for obj in mesh_objs:
            bm = bmesh.new()
            bm.from_mesh(obj.data)
            bm.normal_update()
            mw = obj.matrix_world
            for f in bm.faces:
                n = f.normal
                if n.length <= 1e-8:
                    continue
                n = n.normalized()
                pts = [(mw @ v.co) - scene_origin for v in f.verts]
                c = sum(pts, Vector()) / len(pts)
                d = float(c.dot(n))
                key = (round(float(n.x), 2), round(float(n.y), 2), round(float(n.z), 2), int(round(d / 0.004)))
                raw_faces.append((key, n, c, d, pts))
            bm.free()

        by_plane: dict[tuple[float, float, float, int], list[int]] = collections.defaultdict(list)
        for idx, rec in enumerate(raw_faces):
            by_plane[rec[0]].append(idx)

        overlap_pairs = 0
        overlap_area = 0.0
        for _key, idxs in by_plane.items():
            m = len(idxs)
            if m < 2:
                continue
            n_shared = raw_faces[idxs[0]][1]
            anchor = raw_faces[idxs[0]][4][0]
            ref = Vector((0.0, 0.0, 1.0)) if abs(n_shared.z) < 0.9 else Vector((1.0, 0.0, 0.0))
            u_ax = n_shared.cross(ref).normalized()
            v_ax = n_shared.cross(u_ax).normalized()

            projected: list[tuple[Vector, Vector, tuple[float, float, float, float], list[tuple[float, float]]]] = []
            for fi in idxs:
                _k, n_val, c_val, _d_val, pts = raw_faces[fi]
                p2 = [(float((p - anchor).dot(u_ax)), float((p - anchor).dot(v_ax))) for p in pts]
                if _signed_area_2d(p2) < 0.0:
                    p2.reverse()
                xs = [p[0] for p in p2]
                ys = [p[1] for p in p2]
                projected.append((n_val, c_val, (min(xs), min(ys), max(xs), max(ys)), p2))

            if m > 48:
                cell2 = 1.0
                grid2: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
                for idx_p, (_n, _c, bb_p, _p2) in enumerate(projected):
                    gx0, gx1 = int(math.floor(bb_p[0] / cell2)), int(math.floor(bb_p[2] / cell2))
                    gy0, gy1 = int(math.floor(bb_p[1] / cell2)), int(math.floor(bb_p[3] / cell2))
                    if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 256:
                        grid2[(-999999, -999999)].append(idx_p)
                    else:
                        for gx in range(gx0, gx1 + 1):
                            for gy in range(gy0, gy1 + 1):
                                grid2[(gx, gy)].append(idx_p)
                huge_p = grid2.get((-999999, -999999), [])
                for ai in range(m):
                    na, ca, ba, pa = projected[ai]
                    gx0, gx1 = int(math.floor(ba[0] / cell2)), int(math.floor(ba[2] / cell2))
                    gy0, gy1 = int(math.floor(ba[1] / cell2)), int(math.floor(ba[3] / cell2))
                    if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 256:
                        cands_b = range(ai + 1, m)
                    else:
                        cset: set[int] = set(huge_p)
                        for gx in range(gx0, gx1 + 1):
                            for gy in range(gy0, gy1 + 1):
                                for bi_c in grid2.get((gx, gy), ()):
                                    if bi_c > ai:
                                        cset.add(bi_c)
                        cands_b = cset
                    for bi in cands_b:
                        if bi <= ai:
                            continue
                        nb, cb, bb, pb = projected[bi]
                        if na.dot(nb) < 0.999:
                            continue
                        if abs(float((cb - ca).dot(na))) > 0.003:
                            continue
                        if not _aabb_overlap_2d(ba, bb, eps=0.001):
                            continue
                        inter = _clip_convex_polygons_2d(pa, pb)
                        ia = abs(_signed_area_2d(inter))
                        if ia > 1e-3:
                            overlap_pairs += 1
                            overlap_area += ia
            else:
                for ai in range(m):
                    na, ca, ba, pa = projected[ai]
                    for bi in range(ai + 1, m):
                        nb, cb, bb, pb = projected[bi]
                        if na.dot(nb) < 0.999:
                            continue
                        if abs(float((cb - ca).dot(na))) > 0.003:
                            continue
                        if not _aabb_overlap_2d(ba, bb, eps=0.001):
                            continue
                        inter = _clip_convex_polygons_2d(pa, pb)
                        ia = abs(_signed_area_2d(inter))
                        if ia > 1e-3:
                            overlap_pairs += 1
                            overlap_area += ia
        return overlap_pairs, round(overlap_area, 4)

    def _inspect_current_scene(expected_bbox: dict[str, Any] | None = None) -> dict[str, Any]:
        scene = bpy.context.scene
        if expected_bbox is None and "v3_world_bbox_json" in scene:
            try:
                expected_bbox = json.loads(str(scene["v3_world_bbox_json"]))
            except Exception:
                expected_bbox = None

        objects_report: list[dict[str, Any]] = []
        g_min = [float("inf"), float("inf"), float("inf")]
        g_max = [float("-inf"), float("-inf"), float("-inf")]

        tot = {
            "object_count": 0,
            "vertex_count": 0,
            "edge_count": 0,
            "face_count": 0,
            "tri_count": 0,
            "quad_count": 0,
            "ngon_count": 0,
            "max_fv": 0,
            "open_edges": 0,
            "non_manifold_edges": 0,
            "non_manifold_verts": 0,
            "non_manifold": 0,
            "concave_faces": 0,
            "needle_slivers": 0,
            "reversed_normals": 0,
            "coplanar_same_mat_edges": 0,
            "total_coplanar_same_mat_edges": 0,
            "coplanar_overlap_pairs": 0,
            "coplanar_overlap_area_m2": 0.0,
            "mesh_validate_errors": 0,
            "shell_count": 0,
        }

        mesh_objs = sorted([o for o in bpy.data.objects if o.type == "MESH"], key=lambda o: o.name)
        for obj in mesh_objs:
            mesh = obj.data
            mesh_copy = mesh.copy()
            validate_had_errors = bool(mesh_copy.validate(verbose=False))
            bpy.data.meshes.remove(mesh_copy)

            bm = bmesh.new()
            bm.from_mesh(mesh)
            bm.verts.ensure_lookup_table()
            bm.edges.ensure_lookup_table()
            bm.faces.ensure_lookup_table()
            bm.normal_update()

            mw = obj.matrix_world
            for v in bm.verts:
                wco = mw @ v.co
                for ax in range(3):
                    if wco[ax] < g_min[ax]:
                        g_min[ax] = float(wco[ax])
                    if wco[ax] > g_max[ax]:
                        g_max[ax] = float(wco[ax])

            open_edges = 0
            nm_edges = 0
            for e in bm.edges:
                lf = len(e.link_faces)
                if lf == 1:
                    open_edges += 1
                if (not e.is_manifold) or lf != 2:
                    nm_edges += 1
            nm_verts = sum(1 for v in bm.verts if not v.is_manifold)

            tri_c = 0
            quad_c = 0
            ngon_c = 0
            max_fv = 0
            concave_c = 0
            sliver_c = 0

            for f in bm.faces:
                fv = len(f.verts)
                if fv > max_fv:
                    max_fv = fv
                if fv == 3:
                    tri_c += 1
                elif fv == 4:
                    quad_c += 1
                elif fv > 4:
                    ngon_c += 1

                if fv >= 4:
                    fn = f.normal
                    pts = [v.co for v in f.verts]
                    is_concave = False
                    for k in range(fv):
                        e1 = pts[(k + 1) % fv] - pts[k]
                        e2 = pts[(k + 2) % fv] - pts[(k + 1) % fv]
                        l1 = e1.length
                        l2 = e2.length
                        if l1 <= 1e-8 or l2 <= 1e-8:
                            is_concave = True
                            break
                        if e1.cross(e2).dot(fn) <= 1e-6 * l1 * l2:
                            is_concave = True
                            break
                    if is_concave:
                        concave_c += 1

                area = f.calc_area()
                elens = [e.calc_length() for e in f.edges]
                perim = sum(elens)
                max_e = max(elens) if elens else 0.0
                q = (4.0 * math.pi * area / (perim * perim)) if perim > 1e-12 else 0.0
                if q < SLIVER_Q_THRESHOLD and max_e > SLIVER_L_THRESHOLD:
                    sliver_c += 1

            f_visited = [False] * len(bm.faces)
            reversed_c = 0
            shell_c = 0
            for start_f in bm.faces:
                if f_visited[start_f.index]:
                    continue
                shell_c += 1
                shell: list[bmesh.types.BMFace] = []
                dq = collections.deque([start_f])
                f_visited[start_f.index] = True
                while dq:
                    cf = dq.popleft()
                    shell.append(cf)
                    for e in cf.edges:
                        for nf in e.link_faces:
                            if not f_visited[nf.index]:
                                f_visited[nf.index] = True
                                dq.append(nf)

                inconsistent_edges = 0
                for cf in shell:
                    for lp in cf.loops:
                        e = lp.edge
                        if len(e.link_faces) == 2:
                            other = lp.link_loop_radial_next
                            if other.vert == lp.vert:
                                inconsistent_edges += 1
                inconsistent_edges //= 2

                sverts = list({v for cf in shell for v in cf.verts})
                cx = sum(v.co.x for v in sverts) / len(sverts)
                cy = sum(v.co.y for v in sverts) / len(sverts)
                cz = sum(v.co.z for v in sverts) / len(sverts)
                vol6 = 0.0
                for cf in shell:
                    fvs = cf.verts
                    p0 = (fvs[0].co.x - cx, fvs[0].co.y - cy, fvs[0].co.z - cz)
                    for k in range(1, len(fvs) - 1):
                        p1 = (fvs[k].co.x - cx, fvs[k].co.y - cy, fvs[k].co.z - cz)
                        p2 = (fvs[k + 1].co.x - cx, fvs[k + 1].co.y - cy, fvs[k + 1].co.z - cz)
                        vol6 += (
                            p0[0] * (p1[1] * p2[2] - p1[2] * p2[1])
                            + p0[1] * (p1[2] * p2[0] - p1[0] * p2[2])
                            + p0[2] * (p1[0] * p2[1] - p1[1] * p2[0])
                        )
                if vol6 <= 0.0:
                    reversed_c += len(shell)
                elif inconsistent_edges > 0:
                    reversed_c += inconsistent_edges

            # Count dissolvable vs total coplanar same-material edges
            _mpr_dir = str(pathlib.Path(__file__).resolve().parent)
            if _mpr_dir not in sys.path:
                sys.path.insert(0, _mpr_dir)
            import manifold_planar_remesh as _mpr

            diss_cop_c = 0
            raw_cop_c = 0
            for e in bm.edges:
                if len(e.link_faces) == 2:
                    f0, f1 = e.link_faces[0], e.link_faces[1]
                    if (
                        f0.material_index == f1.material_index
                        and f0.normal.length > 1e-9
                        and f1.normal.length > 1e-9
                        and f0.normal.normalized().dot(f1.normal.normalized()) > 0.9999
                    ):
                        raw_cop_c += 1
                        if _mpr.can_dissolve_coplanar_edge(e) is not None:
                            diss_cop_c += 1

            o_rec = {
                "name": obj.name,
                "zone": str(obj.get("v3_zone", "")),
                "group": str(obj.get("v3_group", "")),
                "collections": [c.name for c in obj.users_collection],
                "vertices": len(bm.verts),
                "edges": len(bm.edges),
                "faces": len(bm.faces),
                "tris": tri_c,
                "quads": quad_c,
                "ngons": ngon_c,
                "max_fv": max_fv,
                "open_edges": open_edges,
                "non_manifold_edges": nm_edges,
                "non_manifold_verts": nm_verts,
                "non_manifold": nm_edges + nm_verts,
                "concave_faces": concave_c,
                "needle_slivers": sliver_c,
                "reversed_normals": reversed_c,
                "coplanar_same_mat_edges": diss_cop_c,
                "total_coplanar_same_mat_edges": raw_cop_c,
                "shells": shell_c,
                "mesh_validate_had_errors": validate_had_errors,
                "materials": [m.name for m in mesh.materials if m is not None],
            }
            objects_report.append(o_rec)

            tot["object_count"] += 1
            tot["vertex_count"] += o_rec["vertices"]
            tot["edge_count"] += o_rec["edges"]
            tot["face_count"] += o_rec["faces"]
            tot["tri_count"] += tri_c
            tot["quad_count"] += quad_c
            tot["ngon_count"] += ngon_c
            tot["max_fv"] = max(tot["max_fv"], max_fv)
            tot["open_edges"] += open_edges
            tot["non_manifold_edges"] += nm_edges
            tot["non_manifold_verts"] += nm_verts
            tot["non_manifold"] += nm_edges + nm_verts
            tot["concave_faces"] += concave_c
            tot["needle_slivers"] += sliver_c
            tot["reversed_normals"] += reversed_c
            tot["coplanar_same_mat_edges"] += diss_cop_c
            tot["total_coplanar_same_mat_edges"] += raw_cop_c
            tot["mesh_validate_errors"] += 1 if validate_had_errors else 0
            tot["shell_count"] += shell_c
            bm.free()

        ov_pairs, ov_area = _measure_coplanar_overlaps(mesh_objs)
        tot["coplanar_overlap_pairs"] = ov_pairs
        tot["coplanar_overlap_area_m2"] = ov_area

        actual_bbox = {
            "min": [round(v, 4) for v in g_min] if g_min[0] < float("inf") else [0.0, 0.0, 0.0],
            "max": [round(v, 4) for v in g_max] if g_max[0] > float("-inf") else [0.0, 0.0, 0.0],
            "size": [round(g_max[i] - g_min[i], 4) for i in range(3)]
            if g_min[0] < float("inf")
            else [0.0, 0.0, 0.0],
        }
        max_delta = None
        if expected_bbox and g_min[0] < float("inf"):
            d_min = [abs(g_min[i] - float(expected_bbox["min"][i])) for i in range(3)]
            d_max = [abs(g_max[i] - float(expected_bbox["max"][i])) for i in range(3)]
            max_delta = round(max(d_min + d_max), 5)

        mats_report = []
        for mat in sorted(bpy.data.materials, key=lambda m: m.name):
            if "v3_slot_name" not in mat:
                continue
            mats_report.append(
                {
                    "blender_material_name": mat.name,
                    "slot_name": str(mat.get("v3_slot_name", "")),
                    "source_material": str(mat.get("v3_source_material", "")),
                    "texture_path": str(mat.get("v3_texture_path", "")),
                }
            )

        return {
            "generator_version": GENERATOR_VERSION,
            "blender_version": bpy.app.version_string,
            "floor_id": str(scene.get("v3_floor_id", "")),
            "blueprint_sha256": str(scene.get("v3_blueprint_sha256", "")),
            "collections": sorted(c.name for c in bpy.data.collections),
            "totals": tot,
            "actual_bbox": actual_bbox,
            "expected_bbox": expected_bbox,
            "max_bbox_delta_m": max_delta,
            "material_slots": mats_report,
            "objects": objects_report,
        }

    # ---- 3. Preview Renderer (Backface-Culled ISO + True-Edge Quad Wireframe) ----

    def _render_previews(out_dir: pathlib.Path, floor_id: str, bbox: dict[str, Any]) -> list[str]:
        out_dir.mkdir(parents=True, exist_ok=True)
        scene = bpy.context.scene
        scene.render.engine = "BLENDER_EEVEE"
        scene.render.resolution_x = 1280
        scene.render.resolution_y = 720
        scene.render.image_settings.file_format = "PNG"

        if scene.world is None:
            scene.world = bpy.data.worlds.new("QA_World")
        scene.world.use_nodes = True
        bg = next((n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND"), None)
        if bg:
            bg.inputs[0].default_value = (0.76, 0.80, 0.86, 1.0)
            bg.inputs[1].default_value = 0.85

        sun_data = bpy.data.lights.new("QA_Sun", type="SUN")
        sun_data.energy = 2.8
        sun_obj = bpy.data.objects.new("QA_Sun", sun_data)
        scene.collection.objects.link(sun_obj)
        sun_obj.rotation_euler = (math.radians(48.0), math.radians(15.0), math.radians(38.0))

        fill_data = bpy.data.lights.new("QA_FillSun", type="SUN")
        fill_data.energy = 0.9
        fill_obj = bpy.data.objects.new("QA_FillSun", fill_data)
        scene.collection.objects.link(fill_obj)
        fill_obj.rotation_euler = (math.radians(60.0), math.radians(-20.0), math.radians(-140.0))

        cam_data = bpy.data.cameras.new("QA_Cam")
        cam_data.lens = 35.0
        cam_data.clip_start = 0.1
        cam_data.clip_end = 1500.0
        cam_obj = bpy.data.objects.new("QA_Cam", cam_data)
        scene.collection.objects.link(cam_obj)
        scene.camera = cam_obj

        bmin = Vector(bbox["min"])
        bmax = Vector(bbox["max"])
        center = (bmin + bmax) * 0.5
        span = max((bmax - bmin).length, 8.0)

        def _aim(loc: Vector, target: Vector) -> None:
            cam_obj.location = loc
            cam_obj.rotation_euler = (target - loc).to_track_quat("-Z", "Y").to_euler()

        orig_cull = {m.name: m.use_backface_culling for m in bpy.data.materials}
        for m in bpy.data.materials:
            m.use_backface_culling = True

        rendered: list[str] = []

        # View 1: Backface-Culled Shaded Isometric Overview (NE)
        _aim(center + Vector((span * 0.58, span * 0.58, span * 0.45)), center)
        p_iso_ne = out_dir / f"{floor_id}_stage2_01_backface_iso_ne.png"
        scene.render.filepath = str(p_iso_ne)
        bpy.ops.render.render(write_still=True)
        rendered.append(str(p_iso_ne))

        # View 2: Opposite-corner Backface-Culled Isometric (SW)
        _aim(center + Vector((-span * 0.58, -span * 0.58, span * 0.45)), center)
        p_iso_sw = out_dir / f"{floor_id}_stage2_02_backface_iso_sw.png"
        scene.render.filepath = str(p_iso_sw)
        bpy.ops.render.render(write_still=True)
        rendered.append(str(p_iso_sw))

        # View 3: True-Edge Quad Topology Top-Down Overlay (NO triangulation)
        wf_mat = bpy.data.materials.new("QA_TrueEdge_Wire")
        wf_mat.use_nodes = True
        bsdf = next((n for n in wf_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (0.04, 0.05, 0.08, 1.0)
            bsdf.inputs["Roughness"].default_value = 1.0

        wf_copies: list[bpy.types.Object] = []
        for obj in list(bpy.data.objects):
            if obj.type != "MESH":
                continue
            dup = obj.copy()
            dup.data = obj.data.copy()
            scene.collection.objects.link(dup)
            dup.data.materials.clear()
            dup.data.materials.append(wf_mat)
            mod = dup.modifiers.new("QA_TrueEdge", type="WIREFRAME")
            mod.thickness = 0.025
            mod.use_even_offset = False
            mod.use_relative_offset = False
            mod.use_boundary = True
            mod.use_replace = True
            mod.offset = 0.005
            wf_copies.append(dup)

        _aim(center + Vector((0.0, -span * 0.16, span * 0.78)), center)
        p_top = out_dir / f"{floor_id}_stage2_03_true_edge_top.png"
        scene.render.filepath = str(p_top)
        bpy.ops.render.render(write_still=True)
        rendered.append(str(p_top))

        for dup in wf_copies:
            mesh_d = dup.data
            bpy.data.objects.remove(dup, do_unlink=True)
            bpy.data.meshes.remove(mesh_d)
        bpy.data.materials.remove(wf_mat)
        for obj_tmp in (sun_obj, fill_obj, cam_obj):
            data_tmp = obj_tmp.data
            bpy.data.objects.remove(obj_tmp, do_unlink=True)
            if isinstance(data_tmp, bpy.types.Light):
                bpy.data.lights.remove(data_tmp)
            elif isinstance(data_tmp, bpy.types.Camera):
                bpy.data.cameras.remove(data_tmp)
        for m in bpy.data.materials:
            if m.name in orig_cull:
                m.use_backface_culling = orig_cull[m.name]

        return rendered

    # ---- Inspect-Only Mode ----
    if args.inspect_only:
        expected_bbox = None
        if args.blueprint:
            bp_in = json.loads(pathlib.Path(args.blueprint).read_text(encoding="utf-8"))
            expected_bbox = bp_in.get("world_bbox")
        report = _inspect_current_scene(expected_bbox=expected_bbox)
        passed, failures = assert_stage2_gates(report, strict=False)
        report["stage2_gate_passed"] = passed
        report["stage2_gate_failures"] = failures
        print(f"{INSPECT_SENTINEL} {json.dumps(report, ensure_ascii=True)}", flush=True)
        return 0

    # ---- Full Generation Mode ----
    bp_path = pathlib.Path(args.blueprint).resolve()
    bp = json.loads(bp_path.read_text(encoding="utf-8"))
    read_only_src = bp.get("read_only_source")
    out_blend = check_protected_output_path(args.out_blend, read_only_src)
    out_blend.parent.mkdir(parents=True, exist_ok=True)

    out_report_path: pathlib.Path | None = None
    if args.out_report:
        out_report_path = check_protected_output_path(args.out_report, read_only_src)
        out_report_path.parent.mkdir(parents=True, exist_ok=True)

    render_dir_path: pathlib.Path | None = None
    if args.render_dir:
        render_dir_path = check_protected_output_path(args.render_dir, read_only_src)
        render_dir_path.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    floor_id = str(bp.get("floor_id") or bp_path.stem)
    origin_xy_raw = bp.get("local_origin_xy") or [0.0, 0.0]
    origin_xy = (float(origin_xy_raw[0]), float(origin_xy_raw[1]))
    ox, oy = origin_xy

    wb = bp.get("world_bbox")
    if wb is not None:
        wb_min = (float(wb["min"][0]), float(wb["min"][1]), float(wb["min"][2]))
        wb_max = (float(wb["max"][0]), float(wb["max"][1]), float(wb["max"][2]))
        loc_xmin, loc_ymin = wb_min[0] - ox, wb_min[1] - oy
        loc_xmax, loc_ymax = wb_max[0] - ox, wb_max[1] - oy
    else:
        wb_min = wb_max = None
        loc_xmin = loc_ymin = loc_xmax = loc_ymax = 0.0

    scene["v3_stage"] = "stage2_blender_solid_gen"
    scene["v3_generator_version"] = GENERATOR_VERSION
    scene["v3_floor_id"] = floor_id
    scene["v3_blueprint_sha256"] = str(bp.get("blueprint_sha256", ""))
    scene["v3_read_only_source"] = str(read_only_src or "")
    scene["v3_world_bbox_json"] = json.dumps(wb or {})
    scene["v3_material_slots_json"] = json.dumps(bp.get("material_slots", []))

    # Create named Blender materials directly from Stage 1 `.mtl` metadata
    slot_to_mat: dict[str, bpy.types.Material] = {}
    ordered_slots: list[dict[str, Any]] = list(bp.get("material_slots") or [])
    if not ordered_slots:
        ordered_slots = [
            {
                "slot_name": "mat_default",
                "source_material": "mat_default",
                "texture_path": None,
                "color_srgb": [0.8, 0.8, 0.8],
                "metallic": 0.0,
                "roughness": 0.85,
                "alpha": 1.0,
                "transmission": 0.0,
                "double_sided": False,
                "is_transparent": False,
            }
        ]

    for slot in ordered_slots:
        slot_name = str(slot["slot_name"])
        src_name = str(slot.get("source_material") or slot_name)
        mat = bpy.data.materials.new(name=src_name)
        mat.use_nodes = True
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        srgb = slot.get("color_srgb") or [0.8, 0.8, 0.8]
        alpha = float(slot.get("alpha", 1.0))
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = (
                _srgb_to_linear_channel(srgb[0]),
                _srgb_to_linear_channel(srgb[1]),
                _srgb_to_linear_channel(srgb[2]),
                1.0,
            )
            bsdf.inputs["Metallic"].default_value = float(slot.get("metallic", 0.0))
            bsdf.inputs["Roughness"].default_value = float(slot.get("roughness", 0.85))
            if "Alpha" in bsdf.inputs:
                bsdf.inputs["Alpha"].default_value = alpha
            trans = float(slot.get("transmission", 0.0))
            if "Transmission Weight" in bsdf.inputs:
                bsdf.inputs["Transmission Weight"].default_value = trans
            elif "Transmission" in bsdf.inputs:
                bsdf.inputs["Transmission"].default_value = trans

        mat.use_backface_culling = not bool(slot.get("double_sided", False))
        # Preserve all Stage 1 `.mtl` material slots on `.blend` save even if only used by Stage 3 BVH zones
        mat.use_fake_user = True
        mat["v3_slot_name"] = slot_name
        mat["v3_source_material"] = src_name
        mat["v3_texture_path"] = str(slot.get("texture_path") or "")
        mat["v3_double_sided"] = bool(slot.get("double_sided", False))
        mat["v3_is_transparent"] = bool(slot.get("is_transparent", False))
        mat["v3_color_srgb"] = [float(srgb[0]), float(srgb[1]), float(srgb[2])]
        slot_to_mat[slot_name] = mat

    default_slot_name = ordered_slots[0]["slot_name"]
    all_slot_names = [s["slot_name"] for s in ordered_slots]

    root_col = bpy.data.collections.new(floor_id)
    scene.collection.children.link(root_col)
    zone_cols: dict[str, bpy.types.Collection] = {}
    for zname in ("slabs", "walls", "columns", "stairs"):
        zc = bpy.data.collections.new(zname)
        root_col.children.link(zc)
        zone_cols[zname] = zc

    # ---- Step A: Build Clamped Local 2D Prisms for ALL Elements (Strict World-BBox Compliance) ----

    def _to_local_clamped_ring(ring_world: list[list[float]], *, want_ccw: bool) -> list[tuple[float, float]]:
        pts = [(float(p[0]) - ox, float(p[1]) - oy) for p in ring_world]
        if wb_min is not None:
            pts = clip_ring_to_bbox_2d(pts, loc_xmin, loc_ymin, loc_xmax, loc_ymax)
        return _clean_ring_2d(pts, want_ccw=want_ccw)

    def _clamp_z(z0_in: float, z1_in: float) -> tuple[float, float] | None:
        z0_c, z1_c = float(z0_in), float(z1_in)
        if wb_min is not None and wb_max is not None:
            z0_c = max(z0_c, wb_min[2])
            z1_c = min(z1_c, wb_max[2])
        if z1_c - z0_c <= 1e-4:
            return None
        return z0_c, z1_c

    # Index slab top/bottom caps so higher-priority walls/columns sharing an exact slab Z cap
    # inherit the slab's top/bottom material cleanly instead of z-fighting with it.
    slab_cap_refs: list[dict[str, Any]] = []
    slab_prisms: list[dict[str, Any]] = []
    for s in bp.get("slabs") or []:
        zr = _clamp_z(s["z0"], s["z1"])
        if zr is None:
            continue
        outer = _to_local_clamped_ring(s["outer_ring"], want_ccw=True)
        if len(outer) < 3:
            continue
        holes = []
        for hw in s.get("holes") or []:
            hl = _to_local_clamped_ring(hw, want_ccw=False)
            if len(hl) >= 3:
                holes.append(hl)
        gpath = str(s.get("group") or "floor/slabs")
        role = str(s.get("role") or "floor_slab")
        rank = 30 if role == "ceiling_cap" else (31 if role == "raised_deck" else 32)
        area = abs(_signed_area_2d(outer)) - sum(abs(_signed_area_2d(h)) for h in holes)
        aabb = _ring_aabb_2d(outer)
        top_m = str(s.get("top_material_slot") or s.get("material_slot") or default_slot_name)
        bot_m = str(s.get("bottom_material_slot") or s.get("material_slot") or default_slot_name)
        side_m = str(s.get("material_slot") or default_slot_name)
        rec = {
            "id": s["id"],
            "zone": "slabs",
            "group": gpath,
            "priority": (rank, -zr[1], -area, s["id"]),
            "outer": outer,
            "holes": holes,
            "aabb": aabb,
            "z0": zr[0],
            "z1": zr[1],
            "top_mat": top_m,
            "bot_mat": bot_m,
            "side_mat": side_m,
            "side_bands": None,
            "wall_n_vec": None,
        }
        slab_prisms.append(rec)
        slab_cap_refs.append(rec)

    def _inherit_cap_material(
        outer: list[tuple[float, float]],
        aabb: tuple[float, float, float, float],
        z_val: float,
        is_top: bool,
        fallback_mat: str,
    ) -> str:
        """If a wall/column cap lies flush on a blueprint slab cap at `z_val`, inherit its cap material."""
        cx = sum(p[0] for p in outer) / len(outer)
        cy = sum(p[1] for p in outer) / len(outer)
        best: tuple[float, str] | None = None
        for sr in slab_cap_refs:
            sz = sr["z1"] if is_top else sr["z0"]
            if abs(sz - z_val) > 0.015:
                continue
            if not _aabb_overlap_2d(aabb, sr["aabb"], eps=1e-4):
                continue
            if _point_in_polygon_with_holes(cx, cy, sr["outer"], sr["holes"]):
                cand_mat = sr["top_mat"] if is_top else sr["bot_mat"]
                area_s = abs(_signed_area_2d(sr["outer"]))
                if best is None or area_s > best[0]:
                    best = (area_s, cand_mat)
        return best[1] if best is not None else fallback_mat

    # Wall prisms (decomposed around openings via `decompose_wall_quad_grid` with world_bbox clamping!)
    openings_by_wall: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for op in bp.get("openings") or []:
        openings_by_wall[str(op["wall_id"])].append(op)

    wall_group_rank = {
        "floor/walls/exterior": 0,
        "floor/walls/oblique": 1,
        "floor/walls/interior": 2,
        "floor/walls/parapet": 3,
    }
    wall_prisms: list[dict[str, Any]] = []
    for w in bp.get("walls") or []:
        grid = decompose_wall_quad_grid(w, openings_by_wall.get(w["id"], []), world_bbox=wb)
        if grid is None:
            continue
        gpath = str(w.get("group") or "floor/walls/interior")
        wrank = wall_group_rank.get(gpath, 2)
        ref_x, ref_y = grid["ref_xy"]
        tx, ty = grid["t_vec"]
        nx, ny = grid["n_vec"]
        u_breaks: list[float] = grid["u_breaks"]
        z_breaks: list[float] = grid["z_breaks"]
        v0, v1 = grid["v_min"], grid["v_max"]
        solid = grid["solid"]
        nu = len(u_breaks) - 1
        nz = len(z_breaks) - 1
        dom_mat = grid["dom_mat"]
        neg_mats = grid["neg_mats"]
        pos_mats = grid["pos_mats"]

        # Group each Z-row into maximal contiguous solid U-runs, then merge vertically identical rows
        # so solid walls remain single continuous shells with horizontal `side_bands` (zero internal caps).
        row_runs: list[tuple[tuple[float, float], ...]] = []
        for j in range(nz):
            runs: list[tuple[float, float]] = []
            i = 0
            while i < nu:
                if solid[i][j]:
                    u_start = u_breaks[i]
                    while i < nu and solid[i][j]:
                        i += 1
                    runs.append((round(u_start, 5), round(u_breaks[i], 5)))
                else:
                    i += 1
            row_runs.append(tuple(runs))

        merged_z_groups: list[tuple[float, float, tuple[tuple[float, float], ...], list[tuple[float, float, str, str]]]] = []
        j = 0
        while j < nz:
            runs = row_runs[j]
            if not runs:
                j += 1
                continue
            j_end = j + 1
            while j_end < nz and row_runs[j_end] == runs:
                j_end += 1
            bands = [
                (z_breaks[k], z_breaks[k + 1], neg_mats[k], pos_mats[k])
                for k in range(j, j_end)
            ]
            merged_z_groups.append((z_breaks[j], z_breaks[j_end], runs, bands))
            j = j_end

        seg_idx = 0
        for za, zb, runs, bands in merged_z_groups:
            for ua, ub in runs:
                seg_idx += 1
                rect_world = [
                    [ref_x + ua * tx + v0 * nx, ref_y + ua * ty + v0 * ny],
                    [ref_x + ua * tx + v1 * nx, ref_y + ua * ty + v1 * ny],
                    [ref_x + ub * tx + v1 * nx, ref_y + ub * ty + v1 * ny],
                    [ref_x + ub * tx + v0 * nx, ref_y + ub * ty + v0 * ny],
                ]
                outer = _to_local_clamped_ring(rect_world, want_ccw=True)
                if len(outer) < 3:
                    continue
                area = abs(_signed_area_2d(outer))
                aabb = _ring_aabb_2d(outer)
                top_m = _inherit_cap_material(outer, aabb, zb, True, dom_mat)
                bot_m = _inherit_cap_material(outer, aabb, za, False, dom_mat)
                wall_prisms.append(
                    {
                        "id": f"{w['id']}_s{seg_idx}",
                        "zone": "walls",
                        "group": gpath,
                        "priority": (wrank, -(zb - za), -area, f"{w['id']}_s{seg_idx}"),
                        "outer": outer,
                        "holes": [],
                        "aabb": aabb,
                        "z0": za,
                        "z1": zb,
                        "top_mat": top_m,
                        "bot_mat": bot_m,
                        "side_mat": dom_mat,
                        "side_bands": bands,
                        "wall_n_vec": (nx, ny),
                    }
                )

    # Column prisms
    col_prisms: list[dict[str, Any]] = []
    for c in bp.get("columns") or []:
        zr = _clamp_z(c["z0"], c["z1"])
        if zr is None:
            continue
        outer = _to_local_clamped_ring(c.get("footprint") or [], want_ccw=True)
        if len(outer) < 3:
            continue
        area = abs(_signed_area_2d(outer))
        aabb = _ring_aabb_2d(outer)
        cm = str(c.get("material_slot") or default_slot_name)
        top_m = _inherit_cap_material(outer, aabb, zr[1], True, cm)
        bot_m = _inherit_cap_material(outer, aabb, zr[0], False, cm)
        col_prisms.append(
            {
                "id": c["id"],
                "zone": "columns",
                "group": str(c.get("group") or "floor/columns"),
                "priority": (10, -(zr[1] - zr[0]), -area, c["id"]),
                "outer": outer,
                "holes": [],
                "aabb": aabb,
                "z0": zr[0],
                "z1": zr[1],
                "top_mat": top_m,
                "bot_mat": bot_m,
                "side_mat": cm,
                "side_bands": None,
                "wall_n_vec": None,
            }
        )

    # Stair tread prisms
    stair_prisms: list[dict[str, Any]] = []
    for st in bp.get("stairs") or []:
        sm = str(st.get("material_slot") or default_slot_name)
        gpath = str(st.get("group") or "floor/stairs")
        treads = st.get("treads") or []
        if treads:
            for ti, tr in enumerate(treads):
                zr = _clamp_z(tr["z0"], tr["z1"])
                if zr is None:
                    continue
                outer = _to_local_clamped_ring(tr.get("footprint_2d") or [], want_ccw=True)
                if len(outer) < 3:
                    continue
                area = abs(_signed_area_2d(outer))
                stair_prisms.append(
                    {
                        "id": f"{st['id']}_t{ti}",
                        "zone": "stairs",
                        "group": gpath,
                        "priority": (20, -zr[1], -area, f"{st['id']}_t{ti}"),
                        "outer": outer,
                        "holes": [],
                        "aabb": _ring_aabb_2d(outer),
                        "z0": zr[0],
                        "z1": zr[1],
                        "top_mat": sm,
                        "bot_mat": sm,
                        "side_mat": sm,
                        "side_bands": None,
                        "wall_n_vec": None,
                    }
                )
        elif st.get("footprint_2d"):
            zr = _clamp_z(st["z0"], st["z1"])
            if zr is not None:
                outer = _to_local_clamped_ring(st["footprint_2d"], want_ccw=True)
                if len(outer) >= 3:
                    area = abs(_signed_area_2d(outer))
                    stair_prisms.append(
                        {
                            "id": st["id"],
                            "zone": "stairs",
                            "group": gpath,
                            "priority": (20, -zr[1], -area, st["id"]),
                            "outer": outer,
                            "holes": [],
                            "aabb": _ring_aabb_2d(outer),
                            "z0": zr[0],
                            "z1": zr[1],
                            "top_mat": sm,
                            "bot_mat": sm,
                            "side_mat": sm,
                            "side_bands": None,
                            "wall_n_vec": None,
                        }
                    )

    # ---- Step B: Unified Pure Blender 5.1 MANIFOLD Solid Reconstruction (0 TJ, 0 Flicker, 0 Slivers, 0 Dissolvable Coplanar) ----
    _mpr_dir = str(pathlib.Path(__file__).resolve().parent)
    if _mpr_dir not in sys.path:
        sys.path.insert(0, _mpr_dir)
    import manifold_planar_remesh as _mpr

    # Order slabs first so MANIFOLD Union transfers wall/column/stair materials cleanly over overlaps
    all_prisms = slab_prisms + wall_prisms + col_prisms + stair_prisms
    mats_list = [slot_to_mat[s] for s in all_slot_names]
    s2i = {s: idx for idx, s in enumerate(all_slot_names)}

    grid_m = 0.002

    def _snap_g(val: float) -> float:
        return round(round(float(val) / grid_m) * grid_m, 4)

    def _snap_ring_local(ring: list[tuple[float, float]], *, want_ccw: bool) -> list[tuple[float, float]]:
        pts: list[tuple[float, float]] = []
        for lx_raw, ly_raw in ring:
            lx = _snap_g(lx_raw)
            ly = _snap_g(ly_raw)
            if wb_min is not None:
                lx = max(loc_xmin, min(loc_xmax, lx))
                ly = max(loc_ymin, min(loc_ymax, ly))
            if not pts or math.hypot(lx - pts[-1][0], ly - pts[-1][1]) >= grid_m * 0.5:
                pts.append((lx, ly))
        if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < grid_m * 0.5:
            pts.pop()
        return _clean_ring_2d(pts, want_ccw=want_ccw)

    def _build_clean_prism_objects(p: dict[str, Any]) -> list[bpy.types.Object]:
        z0 = _snap_g(p["z0"])
        z1 = _snap_g(p["z1"])
        if wb_min is not None and wb_max is not None:
            z0 = max(wb_min[2], min(wb_max[2], z0))
            z1 = max(wb_min[2], min(wb_max[2], z1))
        if z1 - z0 < 0.004:
            return []
        outer = _snap_ring_local(p["outer"], want_ccw=True)
        if len(outer) < 3:
            return []
        holes = [h for h in (_snap_ring_local(hr, want_ccw=False) for hr in (p.get("holes") or [])) if len(h) >= 3]

        h = z1 - z0
        eff_h = h
        side_bands = p.get("side_bands")
        if side_bands:
            bhs = [
                min(z1, _snap_g(bzb)) - max(z0, _snap_g(bza))
                for bza, bzb, _, _ in side_bands
                if min(z1, _snap_g(bzb)) - max(z0, _snap_g(bza)) >= 0.005
            ]
            if bhs:
                eff_h = min(h, max(min(bhs), 0.15))
        max_e = max(0.48, min(12.0, 20.0 * eff_h))
        outer_s = _subdivide_long_ring_edges(outer, max_e)
        holes_s = [_subdivide_long_ring_edges(hr, max_e) for hr in holes]

        v_coords: list[Vector] = []
        edges: list[tuple[int, int]] = []

        def _add_r(r: list[tuple[float, float]]) -> None:
            s_i = len(v_coords)
            for rx_, ry_ in r:
                v_coords.append(Vector((rx_, ry_)))
            nr = len(r)
            for ri_ in range(nr):
                edges.append((s_i + ri_, s_i + (ri_ + 1) % nr))

        _add_r(outer_s)
        for hr in holes_s:
            _add_r(hr)
        ov, _, of, _, _, _ = delaunay_2d_cdt(v_coords, edges, [], 0, 1e-4, False)
        pts2 = [(float(v.x), float(v.y)) for v in ov]
        tris: list[tuple[int, int, int]] = []
        for f_idx in of:
            if len(f_idx) != 3:
                continue
            i0, i1, i2 = int(f_idx[0]), int(f_idx[1]), int(f_idx[2])
            p0, p1, p2 = pts2[i0], pts2[i1], pts2[i2]
            sa = 0.5 * ((p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0]))
            if abs(sa) < 1e-6:
                continue
            if sa < 0:
                i1, i2 = i2, i1
            cx_, cy_ = (p0[0] + p1[0] + p2[0]) / 3.0, (p0[1] + p1[1] + p2[1]) / 3.0
            if not _point_in_polygon_with_holes(cx_, cy_, outer_s, holes_s):
                continue
            tris.append((i0, i1, i2))
        if not tris:
            return []

        e2t: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
        for ti, (a, b, c) in enumerate(tris):
            for u, v in ((a, b), (b, c), (c, a)):
                e2t[(u, v) if u < v else (v, u)].append(ti)
        vis_t = [False] * len(tris)
        comps: list[list[tuple[int, int, int]]] = []
        for s_t in range(len(tris)):
            if vis_t[s_t]:
                continue
            comp: list[tuple[int, int, int]] = []
            dq = collections.deque([s_t])
            vis_t[s_t] = True
            while dq:
                cur = dq.popleft()
                comp.append(tris[cur])
                a, b, c = tris[cur]
                for u, v in ((a, b), (b, c), (c, a)):
                    for nb in e2t[(u, v) if u < v else (v, u)]:
                        if not vis_t[nb]:
                            vis_t[nb] = True
                            dq.append(nb)
            comps.append(comp)

        top_mi = s2i.get(p["top_mat"], 0)
        bot_mi = s2i.get(p["bot_mat"], 0)
        side_mi = s2i.get(p["side_mat"], 0)
        wall_n_vec = p.get("wall_n_vec")

        z_levels = [z0, z1]
        band_mats: list[tuple[float, float, int, int]] | None = None
        if side_bands:
            band_mats = []
            raw_z = [z0, z1]
            for bza, bzb, nm_slot, pm_slot in side_bands:
                c0, c1 = max(z0, _snap_g(bza)), min(z1, _snap_g(bzb))
                if c1 - c0 >= 0.005:
                    raw_z.extend([c0, c1])
                    band_mats.append((c0, c1, s2i.get(nm_slot, side_mi), s2i.get(pm_slot, side_mi)))
            z_levels = sorted(set(raw_z))

        created_objs: list[bpy.types.Object] = []
        for ci, comp_raw in enumerate(comps):
            # Detach 2D pinch vertices so valid wall/slab footprints are never silently dropped as non-manifold!
            comp_pts, comp = _detach_pinch_vertices_2d(pts2, comp_raw)
            ec: collections.Counter[tuple[int, int]] = collections.Counter()
            for a, b, c in comp:
                for u, v in ((a, b), (b, c), (c, a)):
                    ec[(u, v) if u < v else (v, u)] += 1
            dir_edges = [
                (u, v)
                for a, b, c in comp
                for u, v in ((a, b), (b, c), (c, a))
                if ec[(u, v) if u < v else (v, u)] == 1
            ]
            bm_p = bmesh.new()
            used_v = {v for t in comp for v in t}
            ring_v = {
                zl: {vi: bm_p.verts.new(Vector((ox + comp_pts[vi][0], oy + comp_pts[vi][1], zl))) for vi in used_v}
                for zl in z_levels
            }
            for a, b, c in comp:
                try:
                    ft = bm_p.faces.new((ring_v[z1][a], ring_v[z1][b], ring_v[z1][c]))
                    ft.material_index = top_mi
                except ValueError:
                    pass
                try:
                    fb = bm_p.faces.new((ring_v[z0][a], ring_v[z0][c], ring_v[z0][b]))
                    fb.material_index = bot_mi
                except ValueError:
                    pass
            for zi in range(len(z_levels) - 1):
                za, zb = z_levels[zi], z_levels[zi + 1]
                zmid = 0.5 * (za + zb)
                bm_neg = bm_pos = side_mi
                if band_mats:
                    for c0, c1, nm_i, pm_i in band_mats:
                        if c0 - 1e-4 <= zmid <= c1 + 1e-4:
                            bm_neg, bm_pos = nm_i, pm_i
                            break
                for u, v in dir_edges:
                    mi_s = side_mi
                    if wall_n_vec is not None and band_mats:
                        ex = comp_pts[v][0] - comp_pts[u][0]
                        ey = comp_pts[v][1] - comp_pts[u][1]
                        el = math.hypot(ex, ey)
                        if el > 1e-6:
                            dot = (ey / el) * wall_n_vec[0] + (-ex / el) * wall_n_vec[1]
                            if dot > 0.7:
                                mi_s = bm_pos
                            elif dot < -0.7:
                                mi_s = bm_neg
                    try:
                        fs = bm_p.faces.new((ring_v[za][u], ring_v[za][v], ring_v[zb][v], ring_v[zb][u]))
                        fs.material_index = mi_s
                    except ValueError:
                        pass
            bm_p.normal_update()
            bmesh.ops.recalc_face_normals(bm_p, faces=bm_p.faces)
            if (
                len(bm_p.faces) == 0
                or any(len(e.link_faces) != 2 for e in bm_p.edges)
                or any(not v.is_manifold for v in bm_p.verts)
            ):
                dropped_prisms[0] += 1
                bm_p.free()
                continue
            me_tmp = bpy.data.meshes.new(f"_tmp_{p['id']}_c{ci}")
            for m in mats_list:
                me_tmp.materials.append(m)
            bm_p.to_mesh(me_tmp)
            bm_p.free()
            obj_tmp = bpy.data.objects.new(f"_tmp_{p['id']}_c{ci}", me_tmp)
            scene.collection.objects.link(obj_tmp)
            created_objs.append(obj_tmp)
        return created_objs

    def _build_material_projector() -> Any:
        """Build fast 6-orientation Blender C++ KDTree material projector from read-only source OBJ or bvh_cells."""
        from mathutils.kdtree import KDTree

        src_mat_to_idx: dict[str, int] = {}
        for slot_rec in bp.get("material_slots") or []:
            sn = str(slot_rec.get("slot_name") or "")
            sm = str(slot_rec.get("source_material") or "")
            if sn in s2i:
                src_mat_to_idx[sn] = s2i[sn]
                if sm:
                    src_mat_to_idx[sm] = s2i[sn]

        # 6 cardinal orientation buckets: 0=-X, 1=+X, 2=-Y, 3=+Y, 4=-Z, 5=+Z
        bucket_pts: list[list[tuple[Vector, int]]] = [[] for _ in range(6)]

        def _orient_bucket(nx_: float, ny_: float, nz_: float) -> int:
            ax, ay, az = abs(nx_), abs(ny_), abs(nz_)
            if ax >= ay and ax >= az:
                return 1 if nx_ >= 0.0 else 0
            if ay >= ax and ay >= az:
                return 3 if ny_ >= 0.0 else 2
            return 5 if nz_ >= 0.0 else 4

        src_obj_raw = bp.get("read_only_source")
        src_obj_p = pathlib.Path(str(src_obj_raw)) if src_obj_raw else None
        used_source_obj = False
        if src_obj_p is not None and src_obj_p.is_file() and src_obj_p.suffix.lower() == ".obj":
            try:
                raw_verts: list[tuple[float, float, float]] = []
                raw_faces: list[tuple[int, int, int, int]] = []
                cur_mi = -1
                with src_obj_p.open("r", encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        if line.startswith("v "):
                            parts = line.split()
                            if len(parts) >= 4:
                                raw_verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
                        elif line.startswith("usemtl "):
                            mname = line[7:].strip()
                            cur_mi = src_mat_to_idx.get(mname, -1)
                        elif line.startswith("f ") and cur_mi >= 0:
                            toks = line[2:].split()
                            if len(toks) >= 3:
                                idxs: list[int] = []
                                for tok in toks:
                                    vi = int(tok.split("/")[0])
                                    idxs.append(vi - 1 if vi > 0 else len(raw_verts) + vi)
                                v0i = idxs[0]
                                for k in range(1, len(idxs) - 1):
                                    raw_faces.append((v0i, idxs[k], idxs[k + 1], cur_mi))
                if raw_verts and raw_faces:
                    # Auto-detect Y-up vs Z-up against blueprint world_bbox
                    xs = [p[0] for p in raw_verts]
                    ys = [p[1] for p in raw_verts]
                    zs = [p[2] for p in raw_verts]
                    use_yup_to_zup = False
                    if wb_min is not None and wb_max is not None:
                        d_same = abs(min(ys) - wb_min[1]) + abs(min(zs) - wb_min[2])
                        d_rot = abs(-max(zs) - wb_min[1]) + abs(min(ys) - wb_min[2])
                        use_yup_to_zup = d_rot + 0.5 < d_same
                    elif bp.get("axis_normalized") == "y_up_to_z_up":
                        use_yup_to_zup = True
                    vecs = [
                        Vector((p[0], -p[2], p[1])) if use_yup_to_zup else Vector((p[0], p[1], p[2]))
                        for p in raw_verts
                    ]
                    n_v = len(vecs)
                    for i0, i1, i2, mi in raw_faces:
                        if not (0 <= i0 < n_v and 0 <= i1 < n_v and 0 <= i2 < n_v):
                            continue
                        p0, p1, p2 = vecs[i0], vecs[i1], vecs[i2]
                        cr = (p1 - p0).cross(p2 - p0)
                        cl = cr.length
                        if cl <= 1e-10:
                            continue
                        b = _orient_bucket(cr.x / cl, cr.y / cl, cr.z / cl)
                        ctr = (p0 + p1 + p2) * (1.0 / 3.0)
                        bucket_pts[b].append((ctr, mi))
                        bucket_pts[b].append((p0 * 0.8 + ctr * 0.2, mi))
                        bucket_pts[b].append((p1 * 0.8 + ctr * 0.2, mi))
                        bucket_pts[b].append((p2 * 0.8 + ctr * 0.2, mi))
                    used_source_obj = any(bucket_pts)
            except Exception:
                used_source_obj = False

        if not used_source_obj:
            bvh_cells = (bp.get("material_zones") or {}).get("bvh_cells") or []
            for cell in bvh_cells:
                mi = s2i.get(str(cell.get("material_slot") or ""), -1)
                if mi < 0:
                    continue
                bmin_c = cell.get("bbox_min") or [0.0, 0.0, 0.0]
                bmax_c = cell.get("bbox_max") or bmin_c
                ctr = Vector(
                    (
                        0.5 * (float(bmin_c[0]) + float(bmax_c[0])),
                        0.5 * (float(bmin_c[1]) + float(bmax_c[1])),
                        0.5 * (float(bmin_c[2]) + float(bmax_c[2])),
                    )
                )
                nb = str(cell.get("normal_bucket") or "")
                if nb == "up":
                    bucket_pts[5].append((ctr, mi))
                elif nb == "down":
                    bucket_pts[4].append((ctr, mi))
                elif nb == "wall_x":
                    bucket_pts[0].append((ctr, mi))
                    bucket_pts[1].append((ctr, mi))
                elif nb == "wall_y":
                    bucket_pts[2].append((ctr, mi))
                    bucket_pts[3].append((ctr, mi))
                else:
                    for b in range(4):
                        bucket_pts[b].append((ctr, mi))

        trees: list[tuple[Any, list[int]] | None] = []
        for b in range(6):
            pts_b = bucket_pts[b]
            if not pts_b:
                trees.append(None)
                continue
            kd = KDTree(len(pts_b))
            mats_b: list[int] = []
            for idx_k, (pt_k, mi_k) in enumerate(pts_b):
                kd.insert(pt_k, idx_k)
                mats_b.append(mi_k)
            kd.balance()
            trees.append((kd, mats_b))

        def _project_bm(bm_target: Any) -> int:
            changed_c = 0
            bm_target.normal_update()
            for f in bm_target.faces:
                fn = f.normal
                if fn.length <= 1e-9:
                    continue
                fn_u = fn.normalized()
                b = _orient_bucket(fn_u.x, fn_u.y, fn_u.z)
                entry = trees[b]
                if entry is None:
                    continue
                kd, mats_b = entry
                ctr = f.calc_center_median()
                # Strict coplanar match (<= 3.5 cm along face normal, <= 20 cm total) so wall top caps
                # never steal dark-green exterior trim from adjacent lower/offset ledges (zero sawtooth!).
                votes: dict[int, int] = {}
                sample_pts = [ctr]
                if len(f.verts) >= 3:
                    for v_f in f.verts:
                        sample_pts.append(ctr * 0.65 + v_f.co * 0.35)
                for sp in sample_pts:
                    for hit_co, idx_hit, dist in kd.find_n(sp, 4):
                        if dist > 0.22:
                            break
                        if abs((hit_co - sp).dot(fn_u)) <= 0.035:
                            mi_h = mats_b[idx_hit]
                            votes[mi_h] = votes.get(mi_h, 0) + 1
                            break
                if votes:
                    best_mi, best_v = max(votes.items(), key=lambda kv: kv[1])
                    # Require strong majority (>= 60% of voted samples) to switch material cleanly
                    if best_mi != f.material_index and best_v * 5 >= 3 * sum(votes.values()):
                        f.material_index = best_mi
                        changed_c += 1
            return changed_c

        return _project_bm

    dropped_prisms = [0]
    temp_prism_objs: list[bpy.types.Object] = []
    for p in all_prisms:
        temp_prism_objs.extend(_build_clean_prism_objects(p))

    mat_projector = _build_material_projector()
    unified_bm, manifold_stats = _mpr.union_and_remesh_prisms(
        temp_prism_objs,
        clip_convex_fn=_clip_convex_polygons_2d,
        signed_area_fn=_signed_area_2d,
        is_strictly_convex_quad_fn=_is_strictly_convex_quad_2d,
        material_projector_fn=mat_projector,
    )
    manifold_stats["dropped_prisms"] = dropped_prisms[0]

    # Remove all temporary source prism objects & meshes cleanly before saving `.blend`
    for tmp_obj in temp_prism_objs:
        tmp_me = tmp_obj.data
        bpy.data.objects.remove(tmp_obj, do_unlink=True)
        if tmp_me is not None and tmp_me.users == 0:
            bpy.data.meshes.remove(tmp_me)

    # ---- Step C: Materialize Unified Watertight Mesh in Root Collection (ZERO `mesh.materials.clear()`!) ----
    if len(unified_bm.faces) > 0:
        obj_name = f"{floor_id}__solid"
        mesh = bpy.data.meshes.new(obj_name)
        for m in mats_list:
            mesh.materials.append(m)
        unified_bm.to_mesh(mesh)
        unified_bm.free()

        mesh.polygons.foreach_set("use_smooth", [False] * len(mesh.polygons))
        mesh.update()

        obj = bpy.data.objects.new(obj_name, mesh)
        obj.location = (0.0, 0.0, 0.0)
        obj["v3_floor_id"] = floor_id
        obj["v3_zone"] = "solid"
        obj["v3_group"] = "floor/solid"
        obj["v3_element_count"] = int(len(all_prisms))
        obj["v3_manifold_stats_json"] = json.dumps(manifold_stats)
        root_col.objects.link(obj)
    else:
        unified_bm.free()

    # Save native `.blend` output (ZERO `.glb` roundtrip!)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend), check_existing=False)

    # Measure all hard Stage 2 gates directly on the built scene
    report = _inspect_current_scene(expected_bbox=wb)
    report["out_blend"] = str(out_blend)
    report["blueprint_path"] = str(bp_path)

    if render_dir_path is not None:
        report["preview_pngs"] = _render_previews(render_dir_path, floor_id, report["actual_bbox"])
    else:
        report["preview_pngs"] = []

    passed, failures = assert_stage2_gates(report, strict=False)
    report["stage2_gate_passed"] = passed
    report["stage2_gate_failures"] = failures

    if out_report_path is not None:
        out_report_path.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")

    print(f"{STAGE2_SENTINEL} {json.dumps(report, ensure_ascii=True)}", flush=True)
    return 0 if passed else 1


def _parse_cli_args(argv: list[str]) -> argparse.Namespace:
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    parser = argparse.ArgumentParser(
        description="Engine V3 Stage 2 Pure Blender 5.1 Watertight Solid Generator (NO Sculta)."
    )
    parser.add_argument("--blueprint", help="Path to Stage 1 blueprint JSON.")
    parser.add_argument("--out-blend", help="Output native .blend file path (isolated temp/work dir).")
    parser.add_argument("--out-report", help="Optional output Stage 2 metrics JSON path.")
    parser.add_argument("--render-dir", help="Optional directory for Blender 5.1 preview PNGs.")
    parser.add_argument("--inspect-only", action="store_true", help="Inspect an already-opened .blend file.")
    parser.add_argument("--blender-bin", help="Explicit Blender 5.1 binary path (host CLI mode).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    args = _parse_cli_args(raw_argv)

    try:
        import bpy  # noqa: F401

        in_blender = True
    except ImportError:
        in_blender = False

    if in_blender:
        return _run_in_blender(args)

    if args.inspect_only:
        raise SystemExit("--inspect-only must be run via Blender or inspect_blend_file()")
    if not args.blueprint or not args.out_blend:
        raise SystemExit("--blueprint and --out-blend are required")
    report = generate_blend_from_blueprint(
        args.blueprint,
        args.out_blend,
        out_report=args.out_report,
        render_dir=args.render_dir,
        blender_bin=args.blender_bin,
    )
    passed, failures = assert_stage2_gates(report, strict=False)
    print(
        json.dumps(
            {
                "floor_id": report["floor_id"],
                "passed": passed,
                "totals": report["totals"],
                "max_bbox_delta_m": report["max_bbox_delta_m"],
                "failures": failures,
            },
            indent=2,
        )
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
