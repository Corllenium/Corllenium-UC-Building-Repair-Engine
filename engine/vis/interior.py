"""Shared four-height walkable probes for validator scoring and V3 cleanup, in inches."""
import numpy as np

from engine.rays.caster import EmbreeCaster

IN_PER_M = 39.37007874015748


def buried_cavity_mask(ext_vis, int_vis):
    """Both sides must be unobserved by exterior rays and interior probes."""
    return (ext_vis == 0) & (int_vis == 0)


def navigable_interior_mask(ext_vis, int_vis):
    """Exterior-unobserved faces that are visible from walkable interior room probes."""
    return (ext_vis == 0) & (int_vis > 0)


def interior_visibility(pos_in, tris, ok):
    caster = EmbreeCaster(pos_in, tris)
    probes = _build_walkable_probes(pos_in, tris, ok, caster, pos_in.max(axis=0))
    front, back = _compute_interior_visibility(pos_in, tris, ok, caster, probes)
    return front + back, len(probes)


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
