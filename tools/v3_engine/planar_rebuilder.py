#!/usr/bin/env python3
"""Engine V3 — Zero-Hole, Affine-UV-Preserving Clean Planar N-Gon / Quad Rebuilder.

Eliminates redundant diagonal triangulation webs, radial fan lines, and coplanar
T-junction Steiner vertices on flat architectural walls, columns, wall top caps,
and floor slabs so ONLY valid real architectural corner, boundary, and material/UV
seam edge lines remain.

Strict compliance with `05/AGENTS.md §3-6` and `uc-repair-rules §1-13`:
  1. Vertex weld strictly clamped to <= 0.1 mm (0.0001 m) via spatial-hash union-find.
  2. Never deletes visible geometry; enforces per-plane Hard Zero-Hole Area Gate
     with automatic exact original-face fallback on any plane exceeding tolerance.
  3. Fits exact 2x3 affine UV transform per face and sub-clusters coplanar faces by
     matching affine UV parameters so LittleTiles textures NEVER shift, rotate, or
     smear across genuine UV seams.
  4. Emits minimal clean hole-free planar polygons directly (ZERO diagonal earcut
     re-triangulation!); polygons with interior holes (windows, stairwells) are
     split using minimal orthogonal bridge lines along the plane's dominant edge
     basis. Optional `--mode quads` subdivides concave L/T shapes orthogonally into
     axis-aligned quads.
  5. Direct Blender 5.1 runner (`--blend ... --out ...`) clears stale split custom
     normals, removes `sharp_edge` attributes, enforces flat shading on architectural
     planes, preserves all packed image textures, validates mesh integrity, and can
     export an accompanying `.glb`.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import pathlib
import subprocess
import sys
from collections import defaultdict
from typing import Any

import numpy as np
from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.ops import split, unary_union

BLENDER_EXE = r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe"
RUNTIME_TMP = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\v3_planar_rebuilder")

PROTECTED_MAT_TOKENS = (
    "glass",
    "window",
    "truss",
    "louver",
    "steel",
    "railing",
    "iron",
    "smooth_pillar",
)


def _d_env() -> dict[str, str]:
    env = os.environ.copy()
    tmp = r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp"
    pathlib.Path(tmp).mkdir(parents=True, exist_ok=True)
    env["TEMP"] = tmp
    env["TMP"] = tmp
    env["TMPDIR"] = tmp
    env["PYTHONPYCACHEPREFIX"] = r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\pycache"
    return env


def _weld_vertices_exact(verts: np.ndarray, tol: float = 0.0001) -> tuple[np.ndarray, np.ndarray]:
    """Spatial-hash union-find weld strictly clamped to <= 0.1 mm (AGENTS.md §4)."""
    tol = min(float(tol), 0.0001)
    n = len(verts)
    if n == 0 or tol <= 0.0:
        return verts.copy(), np.arange(n, dtype=np.int64)

    inv = 1.0 / tol
    tol_sq = tol * tol
    grid: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    new_verts: list[np.ndarray] = []
    remap = np.empty(n, dtype=np.int64)

    for i in range(n):
        p = verts[i]
        cx = int(math.floor(p[0] * inv))
        cy = int(math.floor(p[1] * inv))
        cz = int(math.floor(p[2] * inv))
        found = -1
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for cand in grid.get((cx + dx, cy + dy, cz + dz), ()):
                        diff = p - new_verts[cand]
                        if float(diff[0] * diff[0] + diff[1] * diff[1] + diff[2] * diff[2]) <= tol_sq:
                            found = cand
                            break
                    if found >= 0:
                        break
                if found >= 0:
                    break
            if found >= 0:
                break
        if found >= 0:
            remap[i] = found
        else:
            idx = len(new_verts)
            new_verts.append(p.copy())
            grid[(cx, cy, cz)].append(idx)
            remap[i] = idx

    return np.array(new_verts, dtype=np.float64), remap


def _newell_normal_and_area(pts: np.ndarray) -> tuple[np.ndarray, float]:
    n = np.zeros(3, dtype=np.float64)
    k = len(pts)
    for i in range(k):
        p0 = pts[i]
        p1 = pts[(i + 1) % k]
        n[0] += (p0[1] - p1[1]) * (p0[2] + p1[2])
        n[1] += (p0[2] - p1[2]) * (p0[0] + p1[0])
        n[2] += (p0[0] - p1[0]) * (p0[1] + p1[1])
    norm = float(np.linalg.norm(n))
    if norm < 1e-12:
        return np.zeros(3, dtype=np.float64), 0.0
    return n / norm, 0.5 * norm


def _plane_basis(normal: np.ndarray, edge_vecs: list[np.ndarray] | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute right-handed orthonormal (u, v, n) aligned to dominant architectural edge direction."""
    n = normal / (np.linalg.norm(normal) + 1e-12)
    # Initial reference basis
    if abs(n[2]) > 0.98:
        u0 = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        v0 = np.cross(n, u0)
        v0 /= np.linalg.norm(v0) + 1e-12
        u0 = np.cross(v0, n)
    else:
        # Vertical or sloped architectural wall: align u horizontal, v up along wall
        up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        if abs(np.dot(n, up)) > 0.98:
            up = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        u0 = np.cross(up, n)
        u0 /= np.linalg.norm(u0) + 1e-12
        v0 = np.cross(n, u0)
        v0 /= np.linalg.norm(v0) + 1e-12
        return u0, v0, n

    # For horizontal planes, vote on dominant edge direction modulo 90 degrees
    if edge_vecs:
        bins: dict[int, float] = defaultdict(float)
        for ev in edge_vecs:
            du = float(np.dot(ev, u0))
            dv = float(np.dot(ev, v0))
            elen = math.hypot(du, dv)
            if elen > 0.05:
                ang = math.degrees(math.atan2(dv, du)) % 90.0
                bins[int(round(ang * 4.0))] += elen
        if bins:
            best_bin = max(bins.items(), key=lambda kv: kv[1])[0]
            rad = math.radians(best_bin / 4.0)
            u = math.cos(rad) * u0 + math.sin(rad) * v0
            u /= np.linalg.norm(u) + 1e-12
            v = np.cross(n, u)
            v /= np.linalg.norm(v) + 1e-12
            return u, v, n

    return u0, v0, n


def _fit_affine_uv(pts_2d: np.ndarray, uvs: np.ndarray) -> tuple[np.ndarray, float] | None:
    """Fit 2x3 affine matrix M mapping [u_3d, v_3d, 1] -> [uv_u, uv_v]."""
    if len(pts_2d) < 3 or len(uvs) != len(pts_2d):
        return None
    X = np.column_stack([pts_2d, np.ones(len(pts_2d), dtype=np.float64)])
    # Check rank of 2D geometry
    if np.linalg.matrix_rank(X) < 3:
        return None
    # Solve X @ W = uvs  (W is 3x2) -> M = W.T (2x3)
    W, _, _, _ = np.linalg.lstsq(X, uvs, rcond=None)
    pred = X @ W
    max_err = float(np.max(np.abs(pred - uvs)))
    return W.T, max_err


def _eval_affine_uv(M: np.ndarray, pts_2d: np.ndarray) -> np.ndarray:
    X = np.column_stack([pts_2d, np.ones(len(pts_2d), dtype=np.float64)])
    return X @ M.T


def _clean_ring_coords(
    coords: list[tuple[float, float]],
    collinear_dist_tol: float = 0.0005,
    collinear_deg_tol: float = 0.5,
) -> list[tuple[float, float]]:
    """Strip closing duplicate, zero-length segments, and collinear/T-junction vertices."""
    pts = list(coords)
    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-7:
        pts = pts[:-1]
    if len(pts) < 3:
        return pts

    # Dedup adjacent identical points
    dedup: list[tuple[float, float]] = []
    for p in pts:
        if not dedup or math.hypot(p[0] - dedup[-1][0], p[1] - dedup[-1][1]) > 1e-6:
            dedup.append(p)
    if len(dedup) >= 2 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) <= 1e-6:
        dedup.pop()
    pts = dedup

    cos_col = math.cos(math.radians(collinear_deg_tol))
    # Iterate until no more collinear Steiner / T-junction dots remain
    changed = True
    while changed and len(pts) > 3:
        changed = False
        nxt: list[tuple[float, float]] = []
        m = len(pts)
        for i in range(m):
            a = pts[(i - 1) % m]
            b = pts[i]
            c = pts[(i + 1) % m]
            abx, aby = b[0] - a[0], b[1] - a[1]
            bcx, bcy = c[0] - b[0], c[1] - b[1]
            acx, acy = c[0] - a[0], c[1] - a[1]
            lab = math.hypot(abx, aby)
            lbc = math.hypot(bcx, bcy)
            lac = math.hypot(acx, acy)
            if lab < 1e-6 or lbc < 1e-6:
                changed = True
                continue
            dot = (abx * bcx + aby * bcy) / (lab * lbc)
            # Perpendicular distance of b from line segment ac
            if lac > 1e-9:
                perp = abs(acx * aby - acy * abx) / lac
            else:
                perp = 0.0
            if dot >= cos_col and perp <= collinear_dist_tol:
                changed = True
                continue
            nxt.append(b)
        pts = nxt

    return pts


def _split_pinched_ring(pts: list[tuple[float, float]], eps: float = 0.0002) -> list[list[tuple[float, float]]]:
    """If a ring touches itself at a repeated vertex (pinch-point), split into simple loops."""
    if len(pts) < 3:
        return []
    key_to_idx: dict[tuple[int, int], int] = {}
    inv = 1.0 / eps
    for i, (x, y) in enumerate(pts):
        k = (int(round(x * inv)), int(round(y * inv)))
        if k in key_to_idx:
            j = key_to_idx[k]
            loop_a = pts[j:i]
            loop_b = pts[:j] + pts[i:]
            out: list[list[tuple[float, float]]] = []
            if len(loop_a) >= 3:
                out.extend(_split_pinched_ring(loop_a, eps))
            if len(loop_b) >= 3:
                out.extend(_split_pinched_ring(loop_b, eps))
            return out
        key_to_idx[k] = i
    return [pts]


def _ring_signed_area_2d(pts: list[tuple[float, float]]) -> float:
    s = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return 0.5 * s


def _safe_snap_close(geom: Any, eps: float = 0.0005) -> Any:
    """Miter-safe morphological close (`uc-repair-rules §13`: never collapses narrow features)."""
    orig_area = float(geom.area)
    if orig_area <= 1e-9:
        return geom
    closed = geom.buffer(eps, join_style=2, mitre_limit=5.0).buffer(
        -eps, join_style=2, mitre_limit=5.0
    )
    if not closed.is_valid:
        closed = closed.buffer(0)
    if closed.is_empty or closed.area < 0.995 * orig_area or closed.area > 1.005 * orig_area:
        return geom
    return closed


def _iter_polygons(geom: Any) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area > 1e-7 else []
    if hasattr(geom, "geoms"):
        out: list[Polygon] = []
        for g in geom.geoms:
            out.extend(_iter_polygons(g))
        return out
    return []


def _split_holes_minimal_orthogonal(poly: Polygon, depth: int = 0) -> list[Polygon]:
    """Split a holed polygon into minimal hole-free polygons using ONLY orthogonal cuts (ZERO diagonals)."""
    if not poly.interiors or depth > 32:
        return [poly]

    minx, miny, maxx, maxy = poly.bounds
    pad = max(maxx - minx, maxy - miny, 1.0) * 0.05 + 0.1

    # Gather candidate horizontal and vertical cut lines passing through hole boundaries
    candidates: list[tuple[float, LineString]] = []
    seen_y: set[int] = set()
    seen_x: set[int] = set()
    for ring in poly.interiors:
        hb = ring.bounds  # (hminx, hminy, hmaxx, hmaxy)
        for cy in (hb[1], hb[3]):
            ky = int(round(cy * 10000.0))
            if ky not in seen_y and miny + 1e-5 < cy < maxy - 1e-5:
                seen_y.add(ky)
                line = LineString([(minx - pad, cy), (maxx + pad, cy)])
                # Score by total intersection length inside polygon (prefer shorter clean cuts)
                inter = poly.intersection(line)
                candidates.append((float(inter.length), line))
        for cx in (hb[0], hb[2]):
            kx = int(round(cx * 10000.0))
            if kx not in seen_x and minx + 1e-5 < cx < maxx - 1e-5:
                seen_x.add(kx)
                line = LineString([(cx, miny - pad), (cx, maxy + pad)])
                inter = poly.intersection(line)
                candidates.append((float(inter.length), line))

    if not candidates:
        # Fallback: cut through centroid of first hole
        hc = Polygon(poly.interiors[0]).centroid
        candidates.append((0.0, LineString([(minx - pad, hc.y), (maxx + pad, hc.y)])))
        candidates.append((0.0, LineString([(hc.x, miny - pad), (hc.x, maxy + pad)])))

    # Pick the candidate cut that resolves the most holes, breaking ties by shortest cut length
    best_pieces: list[Polygon] | None = None
    best_score: tuple[int, float] | None = None
    orig_holes = len(poly.interiors)

    # Sort by shortest cut first and evaluate top candidates
    candidates.sort(key=lambda item: item[0])
    for cut_len, cutter in candidates[:12]:
        try:
            res = split(poly, cutter)
        except Exception:
            continue
        pieces = _iter_polygons(res)
        if len(pieces) < 2 and all(len(p.interiors) >= orig_holes for p in pieces):
            continue
        rem_holes = sum(len(p.interiors) for p in pieces)
        if rem_holes < orig_holes or len(pieces) > 1:
            score = (rem_holes, cut_len + 0.01 * len(pieces))
            if best_score is None or score < best_score:
                best_score = score
                best_pieces = pieces
            if rem_holes == 0:
                break

    if not best_pieces:
        return [poly]

    out: list[Polygon] = []
    for p in best_pieces:
        out.extend(_split_holes_minimal_orthogonal(p, depth + 1))
    return out


def _decompose_concave_to_quads(poly: Polygon, depth: int = 0, max_verts: int = 4) -> list[Polygon]:
    """Recursively split concave hole-free polygons along orthogonal reflex vertices until len(verts) <= max_verts."""
    pts = _clean_ring_coords(list(poly.exterior.coords))
    if len(pts) <= max_verts or depth > 32:
        return [poly]

    # Ensure CCW
    if _ring_signed_area_2d(pts) < 0:
        pts = list(reversed(pts))

    minx, miny, maxx, maxy = poly.bounds
    pad = max(maxx - minx, maxy - miny, 1.0) * 0.05 + 0.1

    # Find reflex vertices (cross product < 0 in CCW ring)
    n = len(pts)
    candidates: list[tuple[float, LineString]] = []
    for i in range(n):
        a = pts[(i - 1) % n]
        b = pts[i]
        c = pts[(i + 1) % n]
        cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if cross < -1e-7:
            for line in (
                LineString([(minx - pad, b[1]), (maxx + pad, b[1])]),
                LineString([(b[0], miny - pad), (b[0], maxy + pad)]),
            ):
                inter = poly.intersection(line)
                if inter.length > 1e-5:
                    candidates.append((float(inter.length), line))

    if not candidates:
        return [poly]

    candidates.sort(key=lambda item: item[0])
    for _cut_len, cutter in candidates[:8]:
        try:
            pieces = _iter_polygons(split(poly, cutter))
        except Exception:
            continue
        if len(pieces) >= 2:
            out: list[Polygon] = []
            for p in pieces:
                out.extend(_decompose_concave_to_quads(p, depth + 1, max_verts=max_verts))
            return out
    return [poly]


def _build_clean_polygons(
    poly: Polygon,
    mode: str = "ngon",
    max_concave_verts: int = 0,
) -> list[list[tuple[float, float]]]:
    """Convert a merged 2D Shapely polygon into clean hole-free rings with ZERO diagonal triangulation."""
    hole_free = _split_holes_minimal_orthogonal(poly)
    pieces: list[Polygon] = []
    for p in hole_free:
        if mode == "quads":
            pieces.extend(_decompose_concave_to_quads(p, max_verts=4))
        elif max_concave_verts > 4:
            pieces.extend(_decompose_concave_to_quads(p, max_verts=max_concave_verts))
        else:
            pieces.append(p)

    rings_out: list[list[tuple[float, float]]] = []
    for p in pieces:
        if p.interiors:
            # Should not happen; refuse to drop a hole silently (caller's area gate will fall back safely)
            return []
        cleaned = _clean_ring_coords(list(p.exterior.coords))
        for simple in _split_pinched_ring(cleaned):
            simple = _clean_ring_coords(simple)
            if len(simple) < 3:
                continue
            area = _ring_signed_area_2d(simple)
            if abs(area) < 1e-7:
                continue
            if area < 0:
                simple = list(reversed(simple))
            rings_out.append(simple)
    return rings_out


def _subcluster_by_affine_uv(
    gfaces: list[dict[str, Any]],
    verts: np.ndarray,
    origin: np.ndarray,
    u_ax: np.ndarray,
    v_ax: np.ndarray,
    *,
    allow_int_tile_shift: bool = True,
    unify_plane_uvs: bool = False,
) -> list[tuple[np.ndarray | None, list[dict[str, Any]]]]:
    """Partition coplanar faces into UV-affine-consistent sub-clusters (protects genuine UV seams)."""
    # Fit affine UV matrix per face
    fitted: list[tuple[dict[str, Any], np.ndarray | None, np.ndarray, np.ndarray | None]] = []
    for gf in gfaces:
        pts3 = verts[gf["v"]]
        rel = pts3 - origin
        pts2 = np.column_stack([rel @ u_ax, rel @ v_ax])
        uv_raw = gf.get("uv")
        if uv_raw is None or len(uv_raw) != len(gf["v"]):
            fitted.append((gf, None, pts2, None))
            continue
        uvs = np.array(uv_raw, dtype=np.float64)
        res = _fit_affine_uv(pts2, uvs)
        if res is None or res[1] > 5e-3:
            fitted.append((gf, None, pts2, uvs))
        else:
            fitted.append((gf, res[0], pts2, uvs))

    # Sort largest area first so dominant clean tile faces anchor each UV cluster
    fitted.sort(key=lambda item: -item[0]["area"])

    if unify_plane_uvs:
        # Unify the entire coplanar same-material plane onto the largest-area valid affine UV transform
        anchor_M = next((M for (_gf, M, _p2, _uv) in fitted if M is not None), None)
        if anchor_M is not None:
            return [(anchor_M.copy(), [it[0] for it in fitted])]

    # Each cluster: {"M": 2x3 or None, "items": [(gf, pts2, uvs)]}
    clusters: list[dict[str, Any]] = []
    for gf, M, pts2, uvs in fitted:
        if M is None:
            clusters.append({"M": None, "items": [(gf, pts2, uvs)]})
            continue
        placed = False
        for cl in clusters:
            M_ref = cl["M"]
            if M_ref is None:
                continue
            # Check linear Jacobian match (same texture scale & orientation)
            lin_diff = float(np.max(np.abs(M[:, :2] - M_ref[:, :2])))
            if lin_diff > 0.025:
                continue
            pred_uv = _eval_affine_uv(M_ref, pts2)
            diff = pred_uv - uvs
            uv_err = float(np.max(np.abs(diff)))
            if uv_err <= 0.015:
                cl["items"].append((gf, pts2, uvs))
                placed = True
                break
            if allow_int_tile_shift:
                # Repeating tile textures are visually identical modulo integer UV offset (du, dv)
                # Verify offset is constant across all face vertices AND integer-valued!
                shift = diff[0]
                const_err = float(np.max(np.abs(diff - shift)))
                int_err = float(np.max(np.abs(shift - np.round(shift))))
                if const_err <= 0.015 and int_err <= 0.02:
                    cl["items"].append((gf, pts2, uvs))
                    placed = True
                    break
        if not placed:
            clusters.append({"M": M.copy(), "items": [(gf, pts2, uvs)]})

    out: list[tuple[np.ndarray | None, list[dict[str, Any]]]] = []
    for cl in clusters:
        items = cl["items"]
        M_ref = cl["M"]
        if M_ref is not None and len(items) > 1:
            # Refine M only over exact-offset items (avoid pulling M by integer-shifted copies)
            exact_p2 = []
            exact_uv = []
            for _gf, p2, uv in items:
                if float(np.max(np.abs(_eval_affine_uv(M_ref, p2) - uv))) <= 0.015:
                    exact_p2.append(p2)
                    exact_uv.append(uv)
            if exact_p2:
                refined = _fit_affine_uv(np.vstack(exact_p2), np.vstack(exact_uv))
                if refined is not None and refined[1] <= 0.015:
                    M_ref = refined[0]
        out.append((M_ref, [it[0] for it in items]))
    return out


def clean_floor_payload(
    data: dict[str, Any],
    *,
    mode: str = "ngon",
    weld_tol: float = 0.0001,
    angle_deg: float = 1.5,
    plane_tol: float = 0.002,
    unify_plane_uvs: bool = False,
    max_concave_verts: int = 0,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Clean a floor mesh payload into minimal planar architectural polygons with exact affine UVs."""
    if mode not in ("ngon", "quads"):
        raise ValueError(f"Unsupported mode: {mode!r} (expected 'ngon' or 'quads')")
    angle_deg = min(float(angle_deg), 5.0)  # Hard AGENTS.md §4 ceiling
    weld_tol = min(float(weld_tol), 0.0001)  # Hard AGENTS.md §4 ceiling (<= 0.1 mm)

    raw_verts = np.array(data["verts"], dtype=np.float64)
    faces_in: list[dict[str, Any]] = data["faces"]
    mat_names: list[str] = list(data.get("materials", []))

    # Stage 1: Compliant <= 0.1 mm spatial-hash vertex weld (preserves per-face loop UVs)
    verts_w, v_remap = _weld_vertices_exact(raw_verts, tol=weld_tol)

    # Pre-process faces & SORT LARGEST AREA FIRST so big architectural planes always anchor
    # normal & origin (preventing tiny 0.0001m2 sliver float noise from splitting long walls!)
    cos_tol = math.cos(math.radians(angle_deg))
    passthrough_faces: list[dict[str, Any]] = []
    candidate_faces: list[dict[str, Any]] = []

    for f in faces_in:
        raw_idxs = f["v"]
        m_idx = int(f["m"])
        mn = mat_names[m_idx].lower() if 0 <= m_idx < len(mat_names) else ""
        uv_in = f.get("uv")
        remapped_v: list[int] = []
        remapped_uv: list[list[float]] | None = [] if uv_in is not None else None
        for idx_pos, vi in enumerate(raw_idxs):
            nv = int(v_remap[vi])
            if not remapped_v or remapped_v[-1] != nv:
                remapped_v.append(nv)
                if remapped_uv is not None:
                    remapped_uv.append(list(uv_in[idx_pos]))
        if len(remapped_v) >= 2 and remapped_v[0] == remapped_v[-1]:
            remapped_v.pop()
            if remapped_uv is not None:
                remapped_uv.pop()

        if len(remapped_v) < 3:
            continue

        if any(tok in mn for tok in PROTECTED_MAT_TOKENS):
            passthrough_faces.append({"v": remapped_v, "m": m_idx, "uv": remapped_uv})
            continue

        pts = verts_w[remapped_v]
        n, area = _newell_normal_and_area(pts)
        if area < 1e-8:
            continue
        k_v = len(pts)
        elens = [float(np.linalg.norm(pts[(i + 1) % k_v] - pts[i])) for i in range(k_v)]
        perim = sum(elens)
        longest = max(elens) if elens else 0.0
        quality = (4.0 * math.pi * area) / max(perim * perim, 1e-12)
        min_height = (2.0 * area) / max(longest, 1e-12)
        candidate_faces.append(
            {
                "v": remapped_v,
                "m": m_idx,
                "uv": remapped_uv,
                "n": n,
                "area": area,
                "pts": pts,
                "is_needle": (quality < 0.02) or (min_height < 0.01),
            }
        )

    candidate_faces.sort(key=lambda rec: -rec["area"])

    # Stage 2: Cluster coplanar same-material faces using origin-independent normal buckets.
    # Never hash by raw world-origin `d = center @ n`: at 130 m from origin, 0.05 deg normal
    # jitter on an oblique needle triangle shifts `d` by 110 mm and misses narrow distance buckets!
    plane_clusters: list[dict[str, Any]] = []
    plane_buckets: dict[tuple[int, int, int, int], list[int]] = defaultdict(list)

    for rec in candidate_faces:
        m_idx = rec["m"]
        n = rec["n"]
        pts = rec["pts"]
        center = pts.mean(axis=0)
        is_needle = rec["is_needle"]
        # Quantized normal (0.1 step, +/-1 neighbor covers ~11 deg for jittered needle normals)
        bn = (int(round(n[0] * 10.0)), int(round(n[1] * 10.0)), int(round(n[2] * 10.0)))
        dot_req = 0.85 if is_needle else cos_tol

        matched_cid = -1
        best_dev = plane_tol + 1.0
        for dn0 in (-1, 0, 1):
            for dn1 in (-1, 0, 1):
                for dn2 in (-1, 0, 1):
                    bkey = (m_idx, bn[0] + dn0, bn[1] + dn1, bn[2] + dn2)
                    for cid in plane_buckets.get(bkey, ()):
                        cl = plane_clusters[cid]
                        if float(np.dot(n, cl["normal"])) < dot_req:
                            continue
                        max_dev = float(np.max(np.abs((pts - cl["origin"]) @ cl["normal"])))
                        if max_dev <= plane_tol and max_dev < best_dev:
                            best_dev = max_dev
                            matched_cid = cid

        face_rec = {"v": rec["v"], "m": m_idx, "uv": rec["uv"], "n": n, "area": rec["area"]}
        if matched_cid >= 0:
            plane_clusters[matched_cid]["faces"].append(face_rec)
        else:
            cid = len(plane_clusters)
            plane_clusters.append(
                {
                    "mat": m_idx,
                    "normal": n.copy(),
                    "origin": center.copy(),
                    "faces": [face_rec],
                }
            )
            plane_buckets[(m_idx, bn[0], bn[1], bn[2])].append(cid)

    # Output vertex pool quantized to 0.1 mm (strictly <= AGENTS.md §4 weld ceiling)
    out_verts: list[list[float]] = []
    out_vmap: dict[tuple[int, int, int], int] = {}

    def _add_out_vert(pt: np.ndarray) -> int:
        k = (int(round(pt[0] * 10000.0)), int(round(pt[1] * 10000.0)), int(round(pt[2] * 10000.0)))
        idx = out_vmap.get(k)
        if idx is None:
            idx = len(out_verts)
            out_vmap[k] = idx
            out_verts.append([float(pt[0]), float(pt[1]), float(pt[2])])
        return idx

    out_faces: list[dict[str, Any]] = []
    for pf in passthrough_faces:
        mapped = [_add_out_vert(verts_w[vi]) for vi in pf["v"]]
        out_faces.append({"v": mapped, "m": pf["m"], "uv": pf["uv"]})

    planes_cleaned = 0
    planes_single_face = 0
    planes_fallback = 0
    total_area_in = sum(
        _newell_normal_and_area(verts_w[pf["v"]])[1] for pf in passthrough_faces
    )
    total_area_out = total_area_in
    max_uv_residual = 0.0

    def _emit_original(face_list: list[dict[str, Any]]) -> float:
        a_sum = 0.0
        for gf in face_list:
            mapped = [_add_out_vert(verts_w[vi]) for vi in gf["v"]]
            if len(set(mapped)) < 3:
                continue
            out_faces.append({"v": mapped, "m": gf["m"], "uv": gf["uv"]})
            a_sum += gf["area"]
        return a_sum

    for cl in plane_clusters:
        gfaces = cl["faces"]
        m_idx = cl["mat"]
        cl_area_in = sum(gf["area"] for gf in gfaces)
        total_area_in += cl_area_in

        if len(gfaces) <= 1:
            planes_single_face += 1
            total_area_out += _emit_original(gfaces)
            continue

        # Area-weighted normal + area-weighted centroid origin (so dense sliver vertices never shift plane!)
        n_avg = sum(gf["n"] * gf["area"] for gf in gfaces)
        n_avg /= np.linalg.norm(n_avg) + 1e-12
        all_pts = np.vstack([verts_w[gf["v"]] for gf in gfaces])
        w_sum = sum(gf["area"] for gf in gfaces)
        if w_sum > 1e-12:
            origin = sum(verts_w[gf["v"]].mean(axis=0) * gf["area"] for gf in gfaces) / w_sum
        else:
            origin = all_pts.mean(axis=0)

        # Verify strict global coplanarity across cluster (<= 3 mm max deviation)
        if float(np.max(np.abs((all_pts - origin) @ n_avg))) > max(plane_tol * 2.0, 0.003):
            planes_fallback += 1
            total_area_out += _emit_original(gfaces)
            continue

        # Collect boundary edge vectors to align 2D basis to dominant architectural angle
        edge_vecs: list[np.ndarray] = []
        for gf in gfaces[:400]:
            fpts = verts_w[gf["v"]]
            for i in range(len(fpts)):
                edge_vecs.append(fpts[(i + 1) % len(fpts)] - fpts[i])
        u_ax, v_ax, n_ax = _plane_basis(n_avg, edge_vecs=edge_vecs)

        # Sub-cluster by affine UV transform (protects genuine UV seams unless --unify-plane-uvs)
        uv_subclusters = _subcluster_by_affine_uv(
            gfaces,
            verts_w,
            origin,
            u_ax,
            v_ax,
            allow_int_tile_shift=True,
            unify_plane_uvs=unify_plane_uvs,
        )

        for M_uv, sub_faces in uv_subclusters:
            sub_area_in = sum(gf["area"] for gf in sub_faces)
            if len(sub_faces) <= 1 or M_uv is None:
                if len(sub_faces) == 1:
                    planes_single_face += 1
                else:
                    planes_fallback += 1
                total_area_out += _emit_original(sub_faces)
                continue

            # Project faces into 2D Shapely polygons
            polys_2d: list[Polygon] = []
            for gf in sub_faces:
                rel = verts_w[gf["v"]] - origin
                p2 = [(float(np.dot(p, u_ax)), float(np.dot(p, v_ax))) for p in rel]
                poly = Polygon(p2)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if poly.area > 1e-8:
                    polys_2d.append(poly)

            if not polys_2d:
                planes_fallback += 1
                total_area_out += _emit_original(sub_faces)
                continue

            raw_union = unary_union(polys_2d)
            union_area = float(raw_union.area)
            if union_area < 1e-7:
                planes_fallback += 1
                total_area_out += _emit_original(sub_faces)
                continue

            # Notice: if raw_union area differs drastically from sum of face areas, input had
            # overlapping coplanar faces; we compare rebuilt area against union_area (the true
            # visible 2D footprint of this plane!) while guarding against dropping any geometry.
            closed = _safe_snap_close(raw_union, eps=0.0005)
            simplified = closed.simplify(0.0005, preserve_topology=True)
            if not simplified.is_valid:
                simplified = simplified.buffer(0)

            rebuilt_rings: list[list[tuple[float, float]]] = []
            for sp in _iter_polygons(simplified):
                if max_concave_verts > 4:
                    rebuilt_rings.extend(_build_clean_polygons(sp, mode=mode, max_concave_verts=max_concave_verts))
                else:
                    rebuilt_rings.extend(_build_clean_polygons(sp, mode=mode))

            rebuilt_area = sum(abs(_ring_signed_area_2d(r)) for r in rebuilt_rings)
            area_tol = max(0.002, 0.002 * union_area)

            # Hard Zero-Hole Area Gate + Blender simple-polygon validity check
            valid_candidate = bool(rebuilt_rings) and abs(rebuilt_area - union_area) <= area_tol
            staged_faces: list[dict[str, Any]] = []
            if valid_candidate:
                # Track modulo-1 exact affine UV residual against original sub_faces
                if not unify_plane_uvs:
                    for gf in sub_faces:
                        if gf.get("uv") is not None:
                            rel = verts_w[gf["v"]] - origin
                            p2_arr = np.column_stack([rel @ u_ax, rel @ v_ax])
                            diff = _eval_affine_uv(M_uv, p2_arr) - np.array(gf["uv"])
                            frac = np.abs(diff - np.round(diff))
                            err = float(np.max(frac))
                            if err > max_uv_residual:
                                max_uv_residual = err

                for ring in rebuilt_rings:
                    pts2_arr = np.array(ring, dtype=np.float64)
                    uv_arr = _eval_affine_uv(M_uv, pts2_arr)
                    pts3_list = [origin + u_ax * uu + v_ax * vv for (uu, vv) in ring]
                    # Check vertex index uniqueness at 0.1 mm quantization BEFORE adding to global pool
                    vkeys = [
                        (int(round(p[0] * 10000.0)), int(round(p[1] * 10000.0)), int(round(p[2] * 10000.0)))
                        for p in pts3_list
                    ]
                    if len(set(vkeys)) != len(vkeys) or len(vkeys) < 3:
                        valid_candidate = False
                        break
                    staged_faces.append(
                        {
                            "pts3": pts3_list,
                            "m": m_idx,
                            "uv": [[float(uv[0]), float(uv[1])] for uv in uv_arr],
                        }
                    )

            if not valid_candidate:
                planes_fallback += 1
                total_area_out += _emit_original(sub_faces)
                continue

            for sf in staged_faces:
                v_ids = [_add_out_vert(p) for p in sf["pts3"]]
                out_faces.append({"v": v_ids, "m": sf["m"], "uv": sf["uv"]})
            total_area_out += rebuilt_area
            planes_cleaned += 1

    stats = {
        "object_name": data.get("object_name", ""),
        "mode": mode,
        "weld_tol_m": weld_tol,
        "verts_before": len(raw_verts),
        "verts_after_weld": len(verts_w),
        "verts_after": len(out_verts),
        "faces_before": len(faces_in),
        "faces_after": len(out_faces),
        "face_reduction_pct": round((1.0 - len(out_faces) / max(len(faces_in), 1)) * 100.0, 2),
        "passthrough_faces": len(passthrough_faces),
        "plane_clusters": len(plane_clusters),
        "planes_cleaned": planes_cleaned,
        "planes_single_face": planes_single_face,
        "planes_fallback": planes_fallback,
        "total_area_before_m2": round(total_area_in, 4),
        "total_area_after_m2": round(total_area_out, 4),
        "area_delta_pct": round(((total_area_out - total_area_in) / max(total_area_in, 1e-6)) * 100.0, 4),
        "max_uv_residual": round(max_uv_residual, 6),
    }

    return {
        "object_name": data.get("object_name", ""),
        "materials": mat_names,
        "verts": out_verts,
        "faces": out_faces,
    }, stats


def _write_blender_io_scripts(tmp_dir: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    export_py = tmp_dir / "_export_clean_planar_json.py"
    import_py = tmp_dir / "_import_clean_planar_json.py"

    export_py.write_text(
        """
import bpy, bmesh, json, sys, pathlib
argv = sys.argv[sys.argv.index('--') + 1:]
obj_name, out_json = argv[0], argv[1]
mesh_objs = [o for o in bpy.data.objects if o.type == 'MESH']
obj = bpy.data.objects.get(obj_name) if obj_name else mesh_objs[0]
bm = bmesh.new()
bm.from_mesh(obj.data)
bm.verts.ensure_lookup_table()
bm.faces.ensure_lookup_table()
uv_layer = bm.loops.layers.uv.active
verts = [[v.co.x, v.co.y, v.co.z] for v in bm.verts]
faces = []
for f in bm.faces:
    uvs = [[l[uv_layer].uv.x, l[uv_layer].uv.y] for l in f.loops] if uv_layer else None
    faces.append({'v': [v.index for v in f.verts], 'm': f.material_index, 'uv': uvs})
mats = [s.material.name if s.material else '' for s in obj.material_slots]
bm.free()
pathlib.Path(out_json).write_text(json.dumps({'object_name': obj.name, 'materials': mats, 'verts': verts, 'faces': faces}), encoding='utf-8')
print('EXPORT_JSON_OK', obj.name, len(verts), len(faces))
""",
        encoding="utf-8",
    )

    import_py.write_text(
        """
import bpy, bmesh, json, math, sys, pathlib
from collections import Counter
argv = sys.argv[sys.argv.index('--') + 1:]
obj_name, in_json, out_blend, out_glb, metrics_json = argv[0], argv[1], argv[2], argv[3], argv[4]
data = json.loads(pathlib.Path(in_json).read_text(encoding='utf-8'))
mesh_objs = [o for o in bpy.data.objects if o.type == 'MESH']
obj = bpy.data.objects.get(obj_name) if obj_name else mesh_objs[0]
me = obj.data

bm = bmesh.new()
uv_layer = bm.loops.layers.uv.new('UVMap')
bverts = [bm.verts.new(co) for co in data['verts']]
bm.verts.ensure_lookup_table()
failed_faces = 0
split_coincident_faces = 0
for f in data['faces']:
    bf = None
    try:
        bf = bm.faces.new([bverts[i] for i in f['v']])
    except ValueError:
        # Opposite-normal or coincident back-to-back face sharing identical welded vertex tuple:
        # allocate dedicated coincident vertices so ZERO faces are dropped (failed_faces == 0).
        try:
            fresh_vs = [bm.verts.new(data['verts'][i]) for i in f['v']]
            bf = bm.faces.new(fresh_vs)
            split_coincident_faces += 1
        except ValueError:
            failed_faces += 1
    if bf is not None:
        bf.material_index = int(f['m'])
        uvs = f.get('uv')
        if uvs and len(uvs) == len(bf.loops):
            for loop, uv in zip(bf.loops, uvs):
                loop[uv_layer].uv = (float(uv[0]), float(uv[1]))

# Remove any unreferenced verts / wire edges
loose_e = [e for e in bm.edges if len(e.link_faces) == 0]
if loose_e:
    bmesh.ops.delete(bm, geom=loose_e, context='EDGES')
loose_v = [v for v in bm.verts if len(v.link_faces) == 0 and len(v.link_edges) == 0]
if loose_v:
    bmesh.ops.delete(bm, geom=loose_v, context='VERTS')

bm.normal_update()
bm.to_mesh(me)
bm.free()

# Shading & custom-normal hygiene: clear stale split custom normals & sharp_edge attrs, flat shade
if 'sharp_edge' in me.attributes:
    me.attributes.remove(me.attributes['sharp_edge'])
if 'custom_normal' in me.attributes:
    me.attributes.remove(me.attributes['custom_normal'])
try:
    bpy.context.view_layer.objects.active = obj
    bpy.ops.mesh.customdata_custom_splitnormals_clear()
except Exception:
    pass
if len(me.polygons) > 0:
    me.polygons.foreach_set('use_smooth', [False] * len(me.polygons))

invalid = me.validate(verbose=False)
me.update()

# Post-build topology telemetry
bm2 = bmesh.new()
bm2.from_mesh(me)
bm2.edges.ensure_lookup_table()
bm2.faces.ensure_lookup_table()
poly_sizes = Counter(len(f.verts) for f in bm2.faces)
sharp_e = 0
cop_same = 0
cop_diff = 0
boundary_e = 0
nm_e = 0
for e in bm2.edges:
    nf = len(e.link_faces)
    if nf == 1:
        boundary_e += 1
    elif nf > 2:
        nm_e += 1
    elif nf == 2:
        fa, fb = e.link_faces[0], e.link_faces[1]
        ang = math.degrees(fa.normal.angle(fb.normal, 0.0))
        if ang <= 1.0:
            if fa.material_index == fb.material_index:
                cop_same += 1
            else:
                cop_diff += 1
        elif ang > 5.0:
            sharp_e += 1
area_total = sum(f.calc_area() for f in bm2.faces)
bm2.free()

packed_imgs = sum(1 for img in bpy.data.images if img.packed_file is not None)
metrics = {
    'object': obj.name,
    'vertices': len(me.vertices),
    'edges': len(me.edges),
    'faces': len(me.polygons),
    'failed_faces': failed_faces,
    'split_coincident_faces': split_coincident_faces,
    'poly_sizes': dict(sorted((str(k), v) for k, v in poly_sizes.items())),
    'edges_sharp_gt5deg': sharp_e,
    'edges_coplanar_same_mat': cop_same,
    'edges_coplanar_diff_mat': cop_diff,
    'edges_boundary': boundary_e,
    'edges_nonmanifold': nm_e,
    'total_area_m2': round(area_total, 4),
    'materials': len(me.materials),
    'packed_images': packed_imgs,
    'has_custom_normals': bool(me.has_custom_normals),
    'smooth_faces': sum(1 for p in me.polygons if p.use_smooth),
    'mesh_invalid': bool(invalid),
}

pathlib.Path(out_blend).parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=out_blend)

if out_glb:
    pathlib.Path(out_glb).parent.mkdir(parents=True, exist_ok=True)
    for o in bpy.data.objects:
        o.select_set(o == obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.gltf(
        filepath=out_glb,
        export_format='GLB',
        use_selection=True,
        export_normals=True,
        export_texcoords=True,
        export_materials='EXPORT',
    )

if metrics_json:
    pathlib.Path(metrics_json).write_text(json.dumps(metrics, indent=2), encoding='utf-8')
print('IMPORT_BLEND_OK', json.dumps(metrics))
""",
        encoding="utf-8",
    )
    return export_py, import_py


def run_on_blend(
    src_blend: str | pathlib.Path,
    out_blend: str | pathlib.Path,
    *,
    object_name: str = "",
    out_glb: str | pathlib.Path = "",
    mode: str = "ngon",
    unify_plane_uvs: bool = False,
    stats_json: str | pathlib.Path = "",
) -> dict[str, Any]:
    """Run the full lossless Clean Planar Rebuilder on an isolated copy of a Blender 5.1 .blend."""
    src_p = pathlib.Path(src_blend).resolve()
    out_p = pathlib.Path(out_blend).resolve()
    if src_p == out_p:
        raise ValueError("Refusing to overwrite source .blend in-place; provide a separate --out path.")

    RUNTIME_TMP.mkdir(parents=True, exist_ok=True)
    export_py, import_py = _write_blender_io_scripts(RUNTIME_TMP)
    raw_json = RUNTIME_TMP / f"{src_p.stem}_raw.json"
    clean_json = RUNTIME_TMP / f"{src_p.stem}_clean.json"
    metrics_json = RUNTIME_TMP / f"{src_p.stem}_blender_metrics.json"

    r1 = subprocess.run(
        [BLENDER_EXE, "--background", "--factory-startup", str(src_p), "--python", str(export_py), "--", object_name, str(raw_json)],
        env=_d_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if r1.returncode != 0:
        raise RuntimeError(f"Blender export failed:\n{r1.stdout[-1200:]}\n{r1.stderr[-1200:]}")

    data = json.loads(raw_json.read_text(encoding="utf-8"))
    cleaned, planar_stats = clean_floor_payload(data, mode=mode, unify_plane_uvs=unify_plane_uvs)
    clean_json.write_text(json.dumps(cleaned), encoding="utf-8")

    r2 = subprocess.run(
        [
            BLENDER_EXE,
            "--background",
            "--factory-startup",
            str(src_p),
            "--python",
            str(import_py),
            "--",
            object_name or data["object_name"],
            str(clean_json),
            str(out_p),
            str(out_glb) if out_glb else "",
            str(metrics_json),
        ],
        env=_d_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if r2.returncode != 0:
        raise RuntimeError(f"Blender import failed:\n{r2.stdout[-1200:]}\n{r2.stderr[-1200:]}")

    blender_metrics = json.loads(metrics_json.read_text(encoding="utf-8"))
    combined = {
        "source_blend": str(src_p),
        "out_blend": str(out_p),
        "out_glb": str(out_glb) if out_glb else "",
        "planar_stats": planar_stats,
        "blender_metrics": blender_metrics,
    }
    if stats_json:
        sp = pathlib.Path(stats_json)
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(combined, indent=2), encoding="utf-8")
    return combined


def main() -> int:
    parser = argparse.ArgumentParser(description="Engine V3 Zero-Hole Clean Planar Rebuilder")
    parser.add_argument("--blend", default="", help="Source .blend path (read-only)")
    parser.add_argument("--out", default="", help="Destination .blend path (isolated copy)")
    parser.add_argument("--glb", default="", help="Optional destination .glb path")
    parser.add_argument("--object", default="", help="Mesh object name (defaults to first mesh)")
    parser.add_argument("--in-json", default="", help="JSON mode input")
    parser.add_argument("--out-json", default="", help="JSON mode output")
    parser.add_argument("--mode", choices=["ngon", "quads"], default="ngon")
    parser.add_argument(
        "--unify-plane-uvs",
        action="store_true",
        help="Unify coplanar same-material repeating UVs onto each plane's dominant largest-area affine transform (V3-03).",
    )
    parser.add_argument("--stats-json", default="", help="Optional receipt JSON path")
    args = parser.parse_args()

    if args.blend:
        if not args.out:
            parser.error("--out is required with --blend (never overwrite source in-place)")
        res = run_on_blend(
            args.blend,
            args.out,
            object_name=args.object,
            out_glb=args.glb,
            mode=args.mode,
            unify_plane_uvs=args.unify_plane_uvs,
            stats_json=args.stats_json,
        )
        print("V3_CLEAN_PLANAR_BLEND_OK", json.dumps(res, indent=2))
        return 0 if not res["blender_metrics"]["mesh_invalid"] else 1

    if args.in_json and args.out_json:
        data = json.loads(pathlib.Path(args.in_json).read_text(encoding="utf-8"))
        cleaned, stats = clean_floor_payload(data, mode=args.mode, unify_plane_uvs=args.unify_plane_uvs)
        pathlib.Path(args.out_json).write_text(json.dumps(cleaned), encoding="utf-8")
        if args.stats_json:
            pathlib.Path(args.stats_json).write_text(json.dumps(stats, indent=2), encoding="utf-8")
        print("V3_CLEAN_PLANAR_JSON_OK", json.dumps(stats, indent=2))
        return 0

    parser.error("Specify either --blend + --out OR --in-json + --out-json")
    return 2


if __name__ == "__main__":
    sys.exit(main())
