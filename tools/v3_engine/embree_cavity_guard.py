#!/usr/bin/env python3
"""Engine V1+V2+V3 C++ Embree Visibility, Hidden-Cavity Purge, Overlap Cleanup & Orientation Guard.

Combines Engine V1's battle-tested C++ Embree raycaster (`compute_side_exposure`,
`classify_exposure`, `classify_orientation`, 26-view `guard_feedback`, `compare_views`,
`one_sided_holes`) with dense interior walkable room visibility and double-guarded
cavity cleanup so that:
  - 0 visible exterior facade pixels can ever be lost (`VIEWS_26` strict guard),
  - 0 visible interior room/corridor/column faces can ever be lost (interior probe diff guard),
  - trapped `D11` hollow-wall shelf fins, `D13` buried floor-slab plenums, `D15` internal
    cavity baffles, and `E4` `EXP_HIDDEN` faces are cleanly removed,
  - `D18` same-normal coplanar same-material z-fighting duplicates are stripped without
    ever shifting vertices out of plane, and
  - `D16` back-wound faces are flipped via `classify_orientation` (respecting
    `ORIENT_THIN_SHEET` and outer bottom-slab protection).

Original meter-scale vertex coordinates are NEVER modified or shifted here.
"""
from __future__ import annotations

import pathlib
import sys
from typing import Any

import numpy as np
import shapely

# Ensure repo root is on sys.path for `engine.*` imports
_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from engine.fixes.orient import (  # noqa: E402
    ORIENT_FLIP,
    ORIENT_THIN_SHEET,
    classify_orientation,
    one_sided_holes,
)
from engine.fixes.overlap import overlapping_polygon_pairs  # noqa: E402
from engine.guard.compare import compare_views, guard_feedback  # noqa: E402
from engine.guard.views import VIEWS_26  # noqa: E402
from engine.rays.caster import EmbreeCaster  # noqa: E402
from engine.topo.planes import plane_basis  # noqa: E402
from engine.vis.exposure import (  # noqa: E402
    EXP_DEGENERATE,
    EXP_HIDDEN,
    EXP_OUTSIDE,
    EXP_SLIT,
    classify_exposure,
    compute_side_exposure,
)

IN_PER_M = 39.37007874015748
SKIP_MAT_TOKENS = ("glass", "truss", "louver", "railing", "metal", "iron")


def _triangulate_payload(data: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return (pos_m (V,3), tri_v (T,3), tri_mat (T,), tri_parent (T,))."""
    pos_m = np.asarray(data["verts"], dtype=np.float64)
    tris: list[list[int]] = []
    mats: list[int] = []
    parents: list[int] = []
    for fi, f in enumerate(data["faces"]):
        vs = f["v"]
        m = int(f.get("m", 0))
        if len(vs) < 3:
            continue
        if len(vs) == 3:
            tris.append([int(vs[0]), int(vs[1]), int(vs[2])])
            mats.append(m)
            parents.append(fi)
        else:
            # Fan triangulation for verification / analysis only (never alters output polygons)
            v0 = int(vs[0])
            for k in range(1, len(vs) - 1):
                tris.append([v0, int(vs[k]), int(vs[k + 1])])
                mats.append(m)
                parents.append(fi)
    if not tris:
        return pos_m, np.zeros((0, 3), dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    return (
        pos_m,
        np.asarray(tris, dtype=np.int64),
        np.asarray(mats, dtype=np.int64),
        np.asarray(parents, dtype=np.int64),
    )


def _tri_geom(pos: np.ndarray, tris: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return (centroids (T,3), unit_normals (T,3), areas (T,), ok (T,))."""
    if len(tris) == 0:
        z3 = np.zeros((0, 3), dtype=np.float64)
        z1 = np.zeros(0, dtype=np.float64)
        return z3, z3, z1, np.zeros(0, dtype=bool)
    p = pos[tris]  # (T, 3, 3)
    centroids = p.mean(axis=1)
    cross = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    lengths = np.linalg.norm(cross, axis=1)
    areas = 0.5 * lengths
    e0 = np.linalg.norm(p[:, 1] - p[:, 0], axis=1)
    e1 = np.linalg.norm(p[:, 2] - p[:, 1], axis=1)
    e2 = np.linalg.norm(p[:, 0] - p[:, 2], axis=1)
    longest = np.maximum(np.maximum(e0, e1), e2)
    ok = (areas > 1e-8) & (areas > 1e-7 * np.maximum(longest * longest, 1e-12))
    normals = np.zeros_like(cross)
    safe = lengths > 1e-12
    normals[safe] = cross[safe] / lengths[safe, None]
    return centroids, normals, areas, ok


def _build_walkable_probes(
    pos_in: np.ndarray,
    tris: np.ndarray,
    ok: np.ndarray,
    caster: EmbreeCaster,
    bmax_in: np.ndarray,
) -> np.ndarray:
    """Detect walkable floor surfaces (+Z normal, >=1.2m clear headroom) and return (P,3) probes in inches."""
    centroids, normals, areas_in2, _ = _tri_geom(pos_in, tris)
    min_area_in2 = 0.02 * (IN_PER_M ** 2)
    top_margin_in = 0.15 * IN_PER_M
    floor_mask = ok & (normals[:, 2] > 0.85) & (areas_in2 > min_area_in2) & (centroids[:, 2] < bmax_in[2] - top_margin_in)
    floor_ids = np.nonzero(floor_mask)[0]
    if len(floor_ids) == 0:
        return np.zeros((0, 3), dtype=np.float64)

    fc = centroids[floor_ids]
    up_orig = fc + np.array([0.0, 0.0, 0.04 * IN_PER_M])
    up_dir = np.tile(np.array([0.0, 0.0, 1.0]), (len(fc), 1))
    hit_tri, hit_t = caster.first_hit(up_orig, up_dir)
    clear = (hit_tri < 0) | (hit_t >= 1.25 * IN_PER_M)
    walk_pts = fc[clear]
    if len(walk_pts) == 0:
        return np.zeros((0, 3), dtype=np.float64)

    # Deduplicate onto 1.0 m XY x 0.6 m Z grid and emit 4 heights per walkable cell
    cell_xy = 1.0 * IN_PER_M
    cell_z = 0.6 * IN_PER_M
    seen: set[tuple[int, int, int]] = set()
    probes: list[np.ndarray] = []
    heights = (0.30 * IN_PER_M, 1.00 * IN_PER_M, 1.65 * IN_PER_M, 2.15 * IN_PER_M)
    for pt in walk_pts:
        key = (int(round(pt[0] / cell_xy)), int(round(pt[1] / cell_xy)), int(round(pt[2] / cell_z)))
        if key in seen:
            continue
        seen.add(key)
        for h in heights:
            probes.append(np.array([pt[0], pt[1], pt[2] + h], dtype=np.float64))
    return np.asarray(probes, dtype=np.float64)


def _nearest_probe_indices(points: np.ndarray, probes: np.ndarray, k: int, max_dist: float) -> tuple[np.ndarray, np.ndarray]:
    """Return (indices (N, K), dists (N, K)) of nearest probes for each point (inf where > max_dist)."""
    n_pts = len(points)
    k_eff = min(k, len(probes))
    if n_pts == 0 or k_eff == 0:
        return np.zeros((n_pts, 0), dtype=np.int64), np.zeros((n_pts, 0), dtype=np.float64)

    try:
        from scipy.spatial import cKDTree  # type: ignore

        tree = cKDTree(probes)
        dists, idxs = tree.query(points, k=k_eff, distance_upper_bound=max_dist)
        if k_eff == 1:
            dists = dists[:, None]
            idxs = idxs[:, None]
        return np.asarray(idxs, dtype=np.int64), np.asarray(dists, dtype=np.float64)
    except Exception:
        # Pure numpy chunked fallback
        out_idx = np.full((n_pts, k_eff), len(probes), dtype=np.int64)
        out_dist = np.full((n_pts, k_eff), np.inf, dtype=np.float64)
        chunk = 512
        for s in range(0, n_pts, chunk):
            e = min(s + chunk, n_pts)
            diff = points[s:e, None, :] - probes[None, :, :]
            d2 = np.einsum("ijk,ijk->ij", diff, diff)
            part = np.argpartition(d2, k_eff - 1, axis=1)[:, :k_eff]
            row = np.arange(e - s)[:, None]
            pd = np.sqrt(d2[row, part])
            mask = pd <= max_dist
            out_idx[s:e] = np.where(mask, part, len(probes))
            out_dist[s:e] = np.where(mask, pd, np.inf)
        return out_idx, out_dist


def _compute_interior_visibility(
    pos_in: np.ndarray,
    tris: np.ndarray,
    ok: np.ndarray,
    caster: EmbreeCaster,
    probes: np.ndarray,
    *,
    k_probes: int = 24,
    max_dist_m: float = 22.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute (int_front, int_back) unobstructed probe visibility counts for every triangle via Embree."""
    n_tris = len(tris)
    int_front = np.zeros(n_tris, dtype=np.int32)
    int_back = np.zeros(n_tris, dtype=np.int32)
    if n_tris == 0 or len(probes) == 0:
        return int_front, int_back

    centroids, normals, areas_in2, _ = _tri_geom(pos_in, tris)
    ok_ids = np.nonzero(ok)[0]
    if len(ok_ids) == 0:
        return int_front, int_back

    max_dist_in = max_dist_m * IN_PER_M
    min_dist_in = 0.06 * IN_PER_M
    eps_off = 0.08  # ~2 mm normal offset in inches
    hit_slack = 1.0  # ~25 mm probe arrival slack in inches

    idxs, dists = _nearest_probe_indices(centroids[ok_ids], probes, k_probes, max_dist_in)
    p_tris = pos_in[tris[ok_ids]]  # (M, 3, 3)

    # Sample centroid + 2 pulled corners per face (3 sample points total)
    samples_list = [
        centroids[ok_ids],
        0.2 * centroids[ok_ids] + 0.8 * p_tris[:, 0, :],
        0.2 * centroids[ok_ids] + 0.8 * p_tris[:, 1, :],
    ]

    for sample_pts in samples_list:
        valid = np.isfinite(dists) & (dists >= min_dist_in) & (idxs < len(probes))
        if not valid.any():
            continue
        local_f, k_slot = np.nonzero(valid)
        f_ids = ok_ids[local_f]
        p_ids = idxs[local_f, k_slot]

        sp = sample_pts[local_f]
        wp = probes[p_ids]
        n = normals[f_ids]
        vec = wp - sp
        vlen = np.linalg.norm(vec, axis=1)
        keep_d = vlen >= min_dist_in
        if not keep_d.any():
            continue
        f_ids = f_ids[keep_d]
        sp = sp[keep_d]
        wp = wp[keep_d]
        n = n[keep_d]
        vec = vec[keep_d]
        vlen = vlen[keep_d]

        dn = np.einsum("ij,ij->i", vec, n) / vlen
        keep_ang = np.abs(dn) >= 0.05
        if not keep_ang.any():
            continue
        f_ids = f_ids[keep_ang]
        sp = sp[keep_ang]
        wp = wp[keep_ang]
        n = n[keep_ang]
        dn = dn[keep_ang]

        sgn = np.where(dn > 0.0, 1.0, -1.0)
        origins = sp + (sgn * eps_off)[:, None] * n
        ray_vec = wp - origins
        ray_len = np.linalg.norm(ray_vec, axis=1)
        keep_r = ray_len >= 0.5
        if not keep_r.any():
            continue
        f_ids = f_ids[keep_r]
        sgn = sgn[keep_r]
        origins = origins[keep_r]
        ray_len = ray_len[keep_r]
        ray_dirs = ray_vec[keep_r] / ray_len[:, None]

        # Batch Embree first_hit in chunks to keep RAM tiny
        chunk = 200_000
        for s in range(0, len(origins), chunk):
            e = min(s + chunk, len(origins))
            htri, ht = caster.first_hit(origins[s:e], ray_dirs[s:e])
            unblocked = (htri < 0) | (ht >= ray_len[s:e] - hit_slack)
            if not unblocked.any():
                continue
            hit_f = f_ids[s:e][unblocked]
            hit_sgn = sgn[s:e][unblocked]
            f_pos = hit_f[hit_sgn > 0]
            f_neg = hit_f[hit_sgn < 0]
            if len(f_pos):
                np.add.at(int_front, f_pos, 1)
            if len(f_neg):
                np.add.at(int_back, f_neg, 1)

    return int_front, int_back


def _interior_probe_diff_guard(
    candidates: np.ndarray,
    already_removed: np.ndarray,
    pos_in: np.ndarray,
    tris: np.ndarray,
    probes: np.ndarray,
    before_caster: EmbreeCaster,
    *,
    depth_tol_in: float = 0.16,
    max_rounds: int = 4,
) -> tuple[np.ndarray, int]:
    """Ensure removing `candidates` never exposes/shifts any ray cast from any interior walkable probe."""
    removed = candidates.copy()
    total_restored = 0
    if not removed.any() or len(probes) == 0:
        return removed, 0

    centroids, _normals, _areas, _ = _tri_geom(pos_in, tris)
    max_dist_in = 20.0 * IN_PER_M

    for _rnd in range(max_rounds):
        cand_ids = np.nonzero(removed)[0]
        if len(cand_ids) == 0:
            break
        keep = ~(removed | already_removed)
        after_caster = EmbreeCaster(pos_in, tris[keep])

        # Build test targets: centroid + 3 pulled vertices per candidate
        p_c = pos_in[tris[cand_ids]]
        c_c = centroids[cand_ids]
        idxs, dists = _nearest_probe_indices(c_c, probes, 16, max_dist_in)

        valid = np.isfinite(dists) & (dists >= 2.0) & (idxs < len(probes))
        if not valid.any():
            break
        loc_c, slot = np.nonzero(valid)
        f_ids = cand_ids[loc_c]
        p_ids = idxs[loc_c, slot]

        targets_list = [
            c_c[loc_c],
            0.2 * c_c[loc_c] + 0.8 * p_c[loc_c, 0, :],
            0.2 * c_c[loc_c] + 0.8 * p_c[loc_c, 1, :],
            0.2 * c_c[loc_c] + 0.8 * p_c[loc_c, 2, :],
        ]
        wp = probes[p_ids]

        restore: set[int] = set()
        for tgt in targets_list:
            vec = tgt - wp
            vlen = np.linalg.norm(vec, axis=1)
            ok_r = vlen >= 2.0
            if not ok_r.any():
                continue
            r_wp = wp[ok_r]
            r_dir = vec[ok_r] / vlen[ok_r, None]
            r_fid = f_ids[ok_r]

            b_tri, b_t = before_caster.first_hit(r_wp, r_dir)
            hit_cand = b_tri == r_fid
            if not hit_cand.any():
                continue
            a_tri, a_t = after_caster.first_hit(r_wp[hit_cand], r_dir[hit_cand])
            regressed = (a_tri < 0) | (a_t > b_t[hit_cand] + depth_tol_in)
            if regressed.any():
                restore.update(r_fid[hit_cand][regressed].tolist())

        if not restore:
            break
        removed[list(restore)] = False
        total_restored += len(restore)

    return removed, total_restored


def _detect_slit_trapped_horizontal_wall_fins(
    pos_in: np.ndarray,
    tris: np.ndarray,
    ok: np.ndarray,
    ext_exp: np.ndarray,
    int_front: np.ndarray,
    int_back: np.ndarray,
    skip_mat: np.ndarray,
    already_removed: np.ndarray,
    caster: EmbreeCaster,
    bmin_in: np.ndarray,
    bmax_in: np.ndarray,
) -> np.ndarray:
    """Detect D11 horizontal shelf fins strictly trapped inside narrow hollow walls (<= 0.60 m wide)
    even if a tiny 1-ray slit leaked through a wall top-cap crack (`0 < ext_exp < 0.02`, `int_vis == 0`).
    These are STILL passed through the strict 26-view `guard_feedback` + interior ray-diff guard!"""
    n_tris = len(tris)
    cand = np.zeros(n_tris, dtype=bool)
    centroids, normals, areas_in2, _ = _tri_geom(pos_in, tris)

    max_fin_area_in2 = 1.5 * (IN_PER_M ** 2)
    margin_z_in = 0.08 * IN_PER_M
    base_mask = (
        ok
        & (~already_removed)
        & (~skip_mat)
        & (np.abs(normals[:, 2]) > 0.85)
        & (areas_in2 <= max_fin_area_in2)
        & (ext_exp > 0.0)
        & (ext_exp < 0.02)
        & (int_front == 0)
        & (int_back == 0)
        & (centroids[:, 2] > bmin_in[2] + margin_z_in)
        & (centroids[:, 2] < bmax_in[2] - margin_z_in)
    )
    fids = np.nonzero(base_mask)[0]
    if len(fids) == 0:
        return cand

    # Check 6-axis enclosure at centroid: must hit solid wall within <= 0.60m across X OR Y,
    # AND solid cap above (<= 1.0m) AND solid floor/slab below (<= 2.6m)
    c = centroids[fids]
    eps = 0.25  # ~6mm
    max_cav_in = 0.60 * IN_PER_M
    max_up_in = 1.00 * IN_PER_M
    max_dn_in = 2.60 * IN_PER_M

    def _dist(axis_vec: tuple[float, float, float]) -> np.ndarray:
        d = np.tile(np.array(axis_vec, dtype=np.float64), (len(c), 1))
        orig = c + d * eps
        htri, ht = caster.first_hit(orig, d)
        return np.where(htri >= 0, ht + eps, np.inf)

    dx_p = _dist((1.0, 0.0, 0.0))
    dx_n = _dist((-1.0, 0.0, 0.0))
    dy_p = _dist((0.0, 1.0, 0.0))
    dy_n = _dist((0.0, -1.0, 0.0))
    dz_p = _dist((0.0, 0.0, 1.0))
    dz_n = _dist((0.0, 0.0, -1.0))

    in_narrow_wall = ((dx_p + dx_n) <= max_cav_in) | ((dy_p + dy_n) <= max_cav_in)
    vert_boxed = (dz_p <= max_up_in) & (dz_n <= max_dn_in)
    cand[fids[in_narrow_wall & vert_boxed]] = True
    return cand


def _detect_same_normal_overlaps(
    pos_m: np.ndarray,
    tris: np.ndarray,
    tri_mat: np.ndarray,
    ok: np.ndarray,
    already_removed: np.ndarray,
    *,
    plane_tol_m: float = 0.002,
    covered_frac: float = 0.99,
) -> np.ndarray:
    """Detect D18 same-material, SAME-NORMAL coplanar overlapping duplicate faces covered >=99%
    by other surviving faces in the exact same plane. Protects one copy of every mutually covered pair."""
    n_tris = len(tris)
    cand = np.zeros(n_tris, dtype=bool)
    centroids, normals, areas_m2, _ = _tri_geom(pos_m, tris)

    alive_ids = np.nonzero(ok & (~already_removed))[0]
    if len(alive_ids) < 2:
        return cand

    # Group by (material_index, quantized normal + plane offset)
    groups: list[dict[str, Any]] = []
    # Sort largest area first so dominant plane anchors the group normal/origin
    order = alive_ids[np.argsort(-areas_m2[alive_ids])]
    by_mat: dict[int, list[dict[str, Any]]] = {}

    for fi in order.tolist():
        m = int(tri_mat[fi])
        n = normals[fi]
        c = centroids[fi]
        glist = by_mat.setdefault(m, [])
        placed = False
        for g in glist:
            if float(n @ g["normal"]) > 0.998 and abs(float((c - g["origin"]) @ g["normal"])) <= plane_tol_m:
                g["faces"].append(fi)
                placed = True
                break
        if not placed:
            glist.append({"normal": n, "origin": c, "faces": [fi]})

    for glist in by_mat.values():
        for g in glist:
            fids = np.asarray(g["faces"], dtype=np.int64)
            if len(fids) < 2:
                continue
            e1, e2 = plane_basis(g["normal"])
            basis = np.stack([e1, e2], axis=1)
            pts_2d = (pos_m[tris[fids]] - g["origin"]) @ basis
            polys = shapely.polygons(np.concatenate([pts_2d, pts_2d[:, :1]], axis=1))
            p_areas = shapely.area(polys)
            left, right, _shared = overlapping_polygon_pairs(polys, p_areas)
            if len(left) == 0:
                continue

            # Track which faces overlap anything
            overlap_set = set(left.tolist()) | set(right.tolist())
            # Check coverage by OTHER non-dropped faces in this group (smallest area removed first!)
            sorted_ov = sorted(overlap_set, key=lambda idx: (float(p_areas[idx]), int(fids[idx])))
            dropped_local: set[int] = set()
            for idx in sorted_ov:
                if p_areas[idx] <= 1e-9:
                    continue
                others = [j for j in range(len(fids)) if j != idx and j not in dropped_local]
                if not others:
                    continue
                other_union = shapely.union_all(polys[others])
                cov = float(shapely.area(shapely.intersection(polys[idx], other_union))) / float(p_areas[idx])
                if cov >= covered_frac:
                    dropped_local.add(idx)
                    cand[int(fids[idx])] = True

    return cand


def clean_cavity_and_orient_embree(
    raw_data: dict[str, Any],
    *,
    n_dirs: int = 128,
    guard_size: tuple[int, int] = (900, 600),
    depth_tol_in: float = 0.15,
    enable_slit_wall_fins: bool = True,
    enable_same_normal_overlap: bool = True,
    enable_orientation: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run Engine V1+V2+V3 Embree visibility, strictly-guarded cavity cleanup, overlap dedup, and D16 orientation."""
    pos_m, tris, tri_mat, tri_parent = _triangulate_payload(raw_data)
    mat_names = [str(m).lower() for m in raw_data.get("materials", [])]
    n_orig_faces = len(raw_data["faces"])
    n_tris = len(tris)
    if n_tris == 0:
        return raw_data, {"faces_orig": n_orig_faces, "faces_after": 0}

    # Verify 1:1 triangle mapping (or fan-expanded mapping)
    is_all_tris = (n_tris == n_orig_faces) and np.all(tri_parent == np.arange(n_orig_faces))

    bmin_m = pos_m.min(axis=0)
    bmax_m = pos_m.max(axis=0)
    centre_m = (bmin_m + bmax_m) * 0.5
    pos_in = (pos_m - centre_m) * IN_PER_M
    bmin_in = (bmin_m - centre_m) * IN_PER_M
    bmax_in = (bmax_m - centre_m) * IN_PER_M

    centroids_m, normals_m, areas_m2, ok = _tri_geom(pos_m, tris)
    skip_mat = np.array(
        [
            any(tok in (mat_names[m] if 0 <= m < len(mat_names) else "") for tok in SKIP_MAT_TOKENS)
            for m in tri_mat.tolist()
        ],
        dtype=bool,
    )

    # Step 1: Engine V1 128-dir C++ Embree double-sided exterior visibility (exact inch scale!)
    ext_front, ext_back = compute_side_exposure(pos_in, tris, ok, n_dirs=n_dirs)
    ext_exp = ext_front + ext_back
    exp_class = classify_exposure(ext_exp, ok, slit_threshold=0.05)

    # Measure one-sided Unity backface-culled holes BEFORE repair
    onesided_before = one_sided_holes(pos_in, tris, np.arange(n_tris, dtype=np.int64), VIEWS_26, guard_size)

    # Step 2: Dense C++ Embree interior walkable room visibility (4 heights)
    before_caster = EmbreeCaster(pos_in, tris)
    probes = _build_walkable_probes(pos_in, tris, ok, before_caster, bmax_in)
    int_front, int_back = _compute_interior_visibility(pos_in, tris, ok, before_caster, probes)

    # Step 3a: Strictly hidden internal cavity purge (`EXP_HIDDEN` AND `int_vis == 0`) + zero-area
    cand_hidden = (~skip_mat) & (
        (~ok) | ((ext_front == 0.0) & (ext_back == 0.0) & (int_front == 0) & (int_back == 0))
    )
    confirmed_hidden, hist_hidden = guard_feedback(
        cand_hidden,
        pos_in,
        tris,
        tri_mat,
        flat_materials=set(),
        depth_tol=depth_tol_in,
        strict=True,
        views=VIEWS_26,
        size=guard_size,
        max_rounds=8,
    )
    confirmed_hidden, int_restored_hidden = _interior_probe_diff_guard(
        confirmed_hidden,
        np.zeros(n_tris, dtype=bool),
        pos_in,
        tris,
        probes,
        before_caster,
        depth_tol_in=max(depth_tol_in, 0.16),
    )

    removed = confirmed_hidden.copy()

    # Step 3b: Strictly guarded D11 slit-leaked horizontal hollow-wall shelf fins
    cand_slit_fins = np.zeros(n_tris, dtype=bool)
    confirmed_slit_fins = np.zeros(n_tris, dtype=bool)
    int_restored_fins = 0
    if enable_slit_wall_fins:
        cand_slit_fins = _detect_slit_trapped_horizontal_wall_fins(
            pos_in,
            tris,
            ok,
            ext_exp,
            int_front,
            int_back,
            skip_mat,
            removed,
            before_caster,
            bmin_in,
            bmax_in,
        )
        if cand_slit_fins.any():
            comb_cand = removed | cand_slit_fins
            comb_conf, _ = guard_feedback(
                comb_cand,
                pos_in,
                tris,
                tri_mat,
                flat_materials=set(),
                depth_tol=depth_tol_in,
                strict=True,
                views=VIEWS_26,
                size=guard_size,
                max_rounds=8,
            )
            confirmed_slit_fins = comb_conf & cand_slit_fins
            confirmed_slit_fins, int_restored_fins = _interior_probe_diff_guard(
                confirmed_slit_fins,
                removed,
                pos_in,
                tris,
                probes,
                before_caster,
                depth_tol_in=max(depth_tol_in, 0.16),
            )
            removed |= confirmed_slit_fins

    # Step 4: D18 Same-Material, Same-Normal Coplanar Duplicate / Overlap Removal (strictly guarded!)
    cand_overlap = np.zeros(n_tris, dtype=bool)
    confirmed_overlap = np.zeros(n_tris, dtype=bool)
    int_restored_overlap = 0
    if enable_same_normal_overlap:
        cand_overlap = _detect_same_normal_overlaps(pos_m, tris, tri_mat, ok, removed)
        if cand_overlap.any():
            comb_cand = removed | cand_overlap
            comb_conf, _ = guard_feedback(
                comb_cand,
                pos_in,
                tris,
                tri_mat,
                flat_materials=set(),
                depth_tol=depth_tol_in,
                strict=True,
                views=VIEWS_26,
                size=guard_size,
                max_rounds=8,
            )
            confirmed_overlap = comb_conf & cand_overlap
            confirmed_overlap, int_restored_overlap = _interior_probe_diff_guard(
                confirmed_overlap,
                removed,
                pos_in,
                tris,
                probes,
                before_caster,
                depth_tol_in=max(depth_tol_in, 0.16),
            )
            removed |= confirmed_overlap

    # Step 5: D16 Visibility-Proven Normal Orientation on Surviving Mesh
    # Guarded by VIEWS_26 per-face front_px vs back_px lock so NO already front-facing wall/column
    # face can EVER be flipped backwards by 1-2 stray leaked rays!
    keep_mask = ~removed
    keep_ids = np.nonzero(keep_mask)[0]
    keep_tris = tris[keep_ids].copy()
    keep_ok = ok[keep_ids]
    flip_local = np.zeros(len(keep_ids), dtype=bool)
    n_thin_sheets = 0
    front_px_locked = 0

    if enable_orientation and len(keep_ids) > 0:
        from engine.guard.views import ortho_first_hit  # noqa: E402
        from engine.rays.caster import ReusableCaster  # noqa: E402

        ef_s, eb_s = compute_side_exposure(pos_in, keep_tris, keep_ok, n_dirs=n_dirs)
        orient = classify_orientation(ef_s, eb_s, keep_ok, sheet_ratio=0.5)
        n_thin_sheets = int((orient == ORIENT_THIN_SHEET).sum())

        # Count exact VIEWS_26 front-facing vs back-facing first-hit pixels per surviving triangle
        _, keep_n_in, _, _ = _tri_geom(pos_in, keep_tris)
        rc_surv = ReusableCaster(EmbreeCaster)
        surv_ids = np.arange(len(keep_tris), dtype=np.int64)
        front_px = np.zeros(len(keep_tris), dtype=np.int64)
        back_px = np.zeros(len(keep_tris), dtype=np.int64)
        for v in VIEWS_26:
            buf = ortho_first_hit(pos_in, keep_tris, surv_ids, v, pos_in, guard_size, rc_surv)
            hit = buf.tri >= 0
            if not hit.any():
                continue
            ht = buf.tri[hit]
            dots = keep_n_in[ht] @ np.asarray(buf.direction, dtype=np.float64)
            np.add.at(front_px, ht[dots < -1e-6], 1)
            np.add.at(back_px, ht[dots > 1e-6], 1)

        kf_int = int_front[keep_ids]
        kb_int = int_back[keep_ids]

        # Rule A: Unambiguous back-only VIEWS_26 hits (closes real Unity backface holes like orig_02 pillar!)
        back_only_v26 = keep_ok & (orient != ORIENT_THIN_SHEET) & (back_px > 0) & (front_px == 0)
        # Rule B: Overwhelming back-exposure when NOT seen from front in VIEWS_26
        # Require eb_s >= 0.015 (>= ~8/512 rays) or >= 3 unobstructed interior back probes so 1-2 stray
        # leaked rays NEVER flip a valid face!
        strong_back_only = (
            keep_ok
            & (orient != ORIENT_THIN_SHEET)
            & (front_px == 0)
            & (ef_s == 0.0)
            & ((eb_s >= 0.015) | ((kf_int == 0) & (kb_int >= 3)))
        )
        # Rule C: Faces with BOTH front_px and back_px are flipped ONLY if back_px >= 4 * front_px
        # AND ef_s == 0.0 (never flipping genuine double-sided thin walls!)
        dominant_back_v26 = (
            keep_ok
            & (orient == ORIENT_FLIP)
            & (ef_s == 0.0)
            & (back_px >= 4 * np.maximum(front_px, 1))
            & (eb_s >= 0.015)
        )

        flip_local = back_only_v26 | strong_back_only | dominant_back_v26

        # Hard front-pixel safety lock: NEVER flip any face with front_px > back_px, OR any non-V26 face
        # where interior front visibility beats interior back visibility!
        would_regress = (front_px > back_px) | ((back_px == 0) & (kf_int > 0) & (kf_int >= kb_int))
        front_px_locked = int((flip_local & would_regress).sum())
        flip_local &= ~would_regress

        # Protect outer bottom floor slab (-Z normal at bmin.z) from ever flipping upward
        keep_c_m = centroids_m[keep_ids]
        keep_n_m = normals_m[keep_ids]
        bottom_slab = (keep_n_m[:, 2] < -0.85) & (keep_c_m[:, 2] <= bmin_m[2] + 0.08)
        flip_local &= ~bottom_slab

        keep_tris[flip_local] = keep_tris[flip_local][:, ::-1]

    onesided_after = one_sided_holes(pos_in, keep_tris, np.arange(len(keep_tris), dtype=np.int64), VIEWS_26, guard_size)

    # Rebuild cleaned payload preserving original faces/UVs (and reversing vertex+UV order on flipped faces)
    if is_all_tris:
        flip_full = np.zeros(n_orig_faces, dtype=bool)
        flip_full[keep_ids[flip_local]] = True
        faces_out = []
        for fi, f in enumerate(raw_data["faces"]):
            if removed[fi]:
                continue
            if flip_full[fi]:
                uv = f.get("uv")
                faces_out.append(
                    {
                        "v": list(reversed(f["v"])),
                        "m": f["m"],
                        "uv": list(reversed(uv)) if uv is not None else None,
                    }
                )
            else:
                faces_out.append(f)
    else:
        # For non-triangle inputs, only delete parent polygon if ALL its triangles were confirmed removed
        parent_rem_all = np.ones(n_orig_faces, dtype=bool)
        for ti in range(n_tris):
            if not removed[ti]:
                parent_rem_all[tri_parent[ti]] = False
        parent_flip_votes = np.zeros(n_orig_faces, dtype=np.int32)
        parent_keep_votes = np.zeros(n_orig_faces, dtype=np.int32)
        for loc_i, ti in enumerate(keep_ids.tolist()):
            if flip_local[loc_i]:
                parent_flip_votes[tri_parent[ti]] += 1
            else:
                parent_keep_votes[tri_parent[ti]] += 1
        faces_out = []
        for fi, f in enumerate(raw_data["faces"]):
            if parent_rem_all[fi]:
                continue
            if parent_flip_votes[fi] > parent_keep_votes[fi]:
                uv = f.get("uv")
                faces_out.append(
                    {
                        "v": list(reversed(f["v"])),
                        "m": f["m"],
                        "uv": list(reversed(uv)) if uv is not None else None,
                    }
                )
            else:
                faces_out.append(f)

    cleaned_payload = {
        "object_name": raw_data.get("object_name", ""),
        "materials": raw_data.get("materials", []),
        "verts": raw_data["verts"],
        "faces": faces_out,
    }

    purged_area_m2 = float(areas_m2[removed].sum())
    stats = {
        "faces_orig": n_orig_faces,
        "tris_orig": n_tris,
        "exp_outside_locked": int((exp_class == EXP_OUTSIDE).sum()),
        "exp_slit_locked": int((exp_class == EXP_SLIT).sum()),
        "exp_hidden_raw": int((exp_class == EXP_HIDDEN).sum()),
        "exp_degenerate_raw": int((exp_class == EXP_DEGENERATE).sum()),
        "walkable_probes": int(len(probes)),
        "cand_hidden_and_int0": int(cand_hidden.sum()),
        "confirmed_hidden_purged": int(confirmed_hidden.sum()),
        "guard26_restored_hidden": int(cand_hidden.sum() - confirmed_hidden.sum() - int_restored_hidden),
        "int_guard_restored_hidden": int(int_restored_hidden),
        "guard26_hidden_rounds": hist_hidden,
        "cand_slit_wall_fins": int(cand_slit_fins.sum()),
        "confirmed_slit_wall_fins_purged": int(confirmed_slit_fins.sum()),
        "int_guard_restored_fins": int(int_restored_fins),
        "cand_same_normal_overlap": int(cand_overlap.sum()),
        "confirmed_overlap_purged": int(confirmed_overlap.sum()),
        "int_guard_restored_overlap": int(int_restored_overlap),
        "total_purged_faces": int(removed.sum()),
        "total_purged_area_m2": round(purged_area_m2, 4),
        "d16_reversed_normals_flipped": int(flip_local.sum()),
        "thin_sheets_preserved": n_thin_sheets,
        "one_sided_holes_before_px": int(onesided_before),
        "one_sided_holes_after_orient_px": int(onesided_after),
        "faces_after_stage3": len(faces_out),
    }
    return cleaned_payload, stats


def _earcut_polygon_indices(pos_m: np.ndarray, verts_idx: list[int]) -> list[list[int]]:
    """Triangulate an n-gon accurately using mapbox_earcut (fallback to fan for convex/tri)."""
    if len(verts_idx) < 3:
        return []
    if len(verts_idx) == 3:
        return [[int(verts_idx[0]), int(verts_idx[1]), int(verts_idx[2])]]
    try:
        import mapbox_earcut as earcut  # type: ignore

        pts = pos_m[verts_idx]
        # Compute Newell normal for accurate 2D projection
        n = np.zeros(3, dtype=np.float64)
        k = len(pts)
        for i in range(k):
            p1, p2 = pts[i], pts[(i + 1) % k]
            n[0] += (p1[1] - p2[1]) * (p1[2] + p2[2])
            n[1] += (p1[2] - p2[2]) * (p1[0] + p2[0])
            n[2] += (p1[0] - p2[0]) * (p1[1] + p2[1])
        nl = float(np.linalg.norm(n))
        if nl < 1e-12:
            return []
        n /= nl
        e1, e2 = plane_basis(n)
        pts2d = np.ascontiguousarray((pts - pts[0]) @ np.stack([e1, e2], axis=1), dtype=np.float64)
        idx = earcut.triangulate_float64(pts2d, np.array([k], dtype=np.uint32))
        tris = []
        for t in range(0, len(idx), 3):
            a, b, c = int(idx[t]), int(idx[t + 1]), int(idx[t + 2])
            va, vb, vc = int(verts_idx[a]), int(verts_idx[b]), int(verts_idx[c])
            # Ensure triangle winding agrees with polygon Newell normal
            tn = np.cross(pos_m[vb] - pos_m[va], pos_m[vc] - pos_m[va])
            if float(tn @ n) < 0.0:
                tris.append([va, vc, vb])
            else:
                tris.append([va, vb, vc])
        return tris
    except Exception:
        v0 = int(verts_idx[0])
        return [[v0, int(verts_idx[i]), int(verts_idx[i + 1])] for i in range(1, len(verts_idx) - 1)]


def verify_final_vs_original_v1_guard(
    orig_data: dict[str, Any],
    final_data: dict[str, Any],
    *,
    guard_size: tuple[int, int] = (900, 600),
    depth_tol_in: float = 0.15,
    edge_flicker_cap: float = 1e-4,
) -> dict[str, Any]:
    """Run Engine V1's exact 26-view orthographic pixel comparison (`compare_views`) +
    `one_sided_holes` comparing the final clean N-gon mesh against the untouched original."""
    pos_b_m, tris_b, mat_b, _ = _triangulate_payload(orig_data)
    pos_a_m = np.asarray(final_data["verts"], dtype=np.float64)
    tris_a_list: list[list[int]] = []
    mat_a_list: list[int] = []
    for f in final_data["faces"]:
        m = int(f.get("m", 0))
        for t in _earcut_polygon_indices(pos_a_m, f["v"]):
            tris_a_list.append(t)
            mat_a_list.append(m)
    tris_a = np.asarray(tris_a_list, dtype=np.int64) if tris_a_list else np.zeros((0, 3), dtype=np.int64)
    mat_a = np.asarray(mat_a_list, dtype=np.int64) if mat_a_list else np.zeros(0, dtype=np.int64)

    centre_m = (pos_b_m.min(axis=0) + pos_b_m.max(axis=0)) * 0.5
    pos_b_in = (pos_b_m - centre_m) * IN_PER_M
    pos_a_in = (pos_a_m - centre_m) * IN_PER_M

    # Use shared frame_points = pos_b_in so pixel grids align 100% identically!
    from engine.guard.views import ortho_first_hit  # noqa: E402
    from engine.rays.caster import ReusableCaster  # noqa: E402

    cb = ReusableCaster(EmbreeCaster)
    ca = ReusableCaster(EmbreeCaster)
    fb_ids = np.arange(len(tris_b), dtype=np.int64)
    fa_ids = np.arange(len(tris_a), dtype=np.int64)
    before_renders = [
        (v, ortho_first_hit(pos_b_in, tris_b, fb_ids, v, pos_b_in, guard_size, cb)) for v in VIEWS_26
    ]
    after_renders = [
        (v, ortho_first_hit(pos_a_in, tris_a, fa_ids, v, pos_b_in, guard_size, ca)) for v in VIEWS_26
    ]
    report = compare_views(
        before_renders,
        after_renders,
        mat_b,
        mat_a,
        flat_materials=set(),
        depth_tol=depth_tol_in,
        strict=True,
        edge_flicker_cap=edge_flicker_cap,
        geometry_before=(pos_b_in, tris_b),
        geometry_after=(pos_a_in, tris_a),
    )

    onesided_b = one_sided_holes(pos_b_in, tris_b, fb_ids, VIEWS_26, guard_size)
    onesided_a = one_sided_holes(pos_a_in, tris_a, fa_ids, VIEWS_26, guard_size)

    return {
        "guard26_passed": bool(report.passed),
        "totals": dict(report.totals),
        "one_sided_holes_before_px": int(onesided_b),
        "one_sided_holes_after_final_px": int(onesided_a),
        "one_sided_holes_reduction_pct": round(
            100.0 * (onesided_b - onesided_a) / max(onesided_b, 1), 2
        ),
        "final_triangulated_count": int(len(tris_a)),
    }
