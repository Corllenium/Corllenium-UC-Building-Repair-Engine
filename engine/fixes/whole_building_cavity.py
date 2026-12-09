"""Whole-Building Cavity Cleanup, Reachable-Air Visibility, and Registration-Marker Stripping.

Designed for intact multi-floor building exports (no pre-split floor cuts) so enclosed
interior rooms, stairwells, courtyards, and windows are kept 100% solid while truly
buried internal wall/slab cores and floating Minecraft corner markers are safely removed
sequentially floor-by-floor under an Embree ray-regression guard.
"""
from __future__ import annotations

from collections import deque
import copy
from typing import Any
import numpy as np

from engine.fixes.building_repair import (
    _triangulate_clipped_face,
    compact_mesh,
    remove_coplanar_overlaps,
)
from engine.fixes.remove import remove_faces
from engine.fixes.solid_wall_groups import INCH_TO_METRE
from engine.model import MeshData
from engine.rays.caster import EmbreeCaster
from engine.topo.planes import face_normals
from engine.validate import sampling, viewpoints, visibility
from engine.vis.exposure import BARY, EXP_OUTSIDE, classify_exposure, compute_side_exposure, fib_dirs


def strip_minecraft_registration_cubes(
    mesh: MeshData,
    *,
    unit_scale_m: float = INCH_TO_METRE,
    max_extent_m: float = 1.6,
    max_tris: int = 36,
) -> tuple[MeshData, int]:
    """Remove small isolated floating orange-wool registration cubes (`max_extent_m`, `max_tris`).

    Only drops a connected component (by 1mm-quantized vertices) when EVERY face of the component
    carries an orange-wool material (`wool_colored_orange` / `orange_wool`), has at most
    `max_tris` triangles, and spans at most `max_extent_m` on every axis. Attached architectural
    orange blocks touching non-orange faces are never touched.
    """
    if mesh.n_faces == 0:
        return mesh, 0

    orange_mats = {
        i for i, m in enumerate(mesh.materials)
        if ("wool_colored_orange" in m.lower() or "orange_wool" in m.lower())
    }
    if not orange_mats:
        return mesh, 0

    pos_m = np.asarray(mesh.positions, dtype=np.float64) * float(unit_scale_m)
    qpos = np.round(pos_m * 1000.0).astype(np.int64)
    parent = np.arange(mesh.n_faces, dtype=np.int64)

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = int(parent[x])
        return int(x)

    vert_owner: dict[tuple[int, int, int], int] = {}
    fv = mesh.face_v
    for f in range(mesh.n_faces):
        rf = find(f)
        for k in range(3):
            vk = (int(qpos[fv[f, k], 0]), int(qpos[fv[f, k], 1]), int(qpos[fv[f, k], 2]))
            own = vert_owner.get(vk)
            if own is None:
                vert_owner[vk] = rf
            else:
                ro = find(own)
                if ro != rf:
                    parent[ro] = rf

    roots = np.array([find(f) for f in range(mesh.n_faces)], dtype=np.int64)
    comps: dict[int, list[int]] = {}
    for f, r in enumerate(roots.tolist()):
        comps.setdefault(r, []).append(f)

    drop = np.zeros(mesh.n_faces, dtype=bool)
    fmat = np.asarray(mesh.face_material, dtype=np.int64)
    for fids in comps.values():
        if len(fids) > max_tris:
            continue
        if not all(int(fmat[f]) in orange_mats for f in fids):
            continue
        pts = pos_m[fv[fids]].reshape(-1, 3)
        ext = pts.max(axis=0) - pts.min(axis=0)
        if float(ext.max()) <= max_extent_m:
            drop[fids] = True

    n_drop = int(drop.sum())
    if n_drop == 0:
        return mesh, 0
    out, _ = remove_faces(mesh, drop)
    out, _ = compact_mesh(out, {})
    return out, n_drop


def _validate_room_seed_voxels(
    pos_c: np.ndarray,
    fv: np.ndarray,
    fn: np.ndarray,
    ok: np.ndarray,
    opaque_caster: EmbreeCaster,
    origin_c: np.ndarray,
    dims: tuple[int, int, int],
    voxel_m: float,
    jit_c: np.ndarray,
) -> list[tuple[int, int, int]]:
    """Find walkable room interior voxels (>= 2.0 m^2 floor, >= 1.6 m headroom, >= 0.90 m span)."""
    nx, ny, nz = dims
    areas = np.zeros(len(fv), dtype=np.float64)
    ok_idx = np.flatnonzero(ok)
    if len(ok_idx) == 0:
        return []
    pts_ok = pos_c[fv[ok_idx]]
    areas[ok_idx] = 0.5 * np.linalg.norm(
        np.cross(pts_ok[:, 1] - pts_ok[:, 0], pts_ok[:, 2] - pts_ok[:, 0]), axis=1
    )
    up_f = np.flatnonzero(ok & (fn[:, 2] > 0.90) & (areas >= 0.04))
    if len(up_f) == 0:
        return []

    tri_up = pos_c[fv[up_f]]
    z_mean = tri_up[:, :, 2].mean(axis=1)
    qz = np.round(z_mean / 0.25).astype(np.int64)

    # Group faces by quantized elevation slice and rasterize onto 2D XY voxel cells
    by_qz: dict[int, list[int]] = {}
    for idx_in_up, qv in enumerate(qz.tolist()):
        by_qz.setdefault(qv, []).append(idx_in_up)

    cand_voxels: list[tuple[int, int, int, float]] = []  # (ix, iy, iz_low_m_rel, z_floor_c)
    inv_v = 1.0 / voxel_m
    for idx_list in by_qz.values():
        f_arr = up_f[idx_list]
        t_arr = tri_up[idx_list]
        a_arr = areas[f_arr]
        z_slice = z_mean[idx_list]
        if float(a_arr.sum()) < 2.0:
            continue

        # Build XY cell ownership and component total area
        cell_to_faces: dict[tuple[int, int], list[int]] = {}
        face_cells: list[list[tuple[int, int]]] = []
        for k_loc in range(len(f_arr)):
            t2 = t_arr[k_loc, :, :2]
            xlo = max(1, int(np.floor((float(t2[:, 0].min()) - float(origin_c[0])) * inv_v)))
            xhi = min(nx - 2, int(np.floor((float(t2[:, 0].max()) - float(origin_c[0])) * inv_v)))
            ylo = max(1, int(np.floor((float(t2[:, 1].min()) - float(origin_c[1])) * inv_v)))
            yhi = min(ny - 2, int(np.floor((float(t2[:, 1].max()) - float(origin_c[1])) * inv_v)))
            cells_k: list[tuple[int, int]] = []
            if (xhi - xlo + 1) * (yhi - ylo + 1) <= 4:
                for gx in range(xlo, xhi + 1):
                    for gy in range(ylo, yhi + 1):
                        cells_k.append((gx, gy))
            else:
                # Sample centroid + edges + interior grid inside triangle bounding box
                cx = float(t2[:, 0].mean())
                cy = float(t2[:, 1].mean())
                cells_k.append((
                    max(1, min(nx - 2, int(np.floor((cx - float(origin_c[0])) * inv_v)))),
                    max(1, min(ny - 2, int(np.floor((cy - float(origin_c[1])) * inv_v)))),
                ))
                v0x, v0y = float(t2[0, 0]), float(t2[0, 1])
                e1x, e1y = float(t2[1, 0] - v0x), float(t2[1, 1] - v0y)
                e2x, e2y = float(t2[2, 0] - v0x), float(t2[2, 1] - v0y)
                den = e1x * e2y - e1y * e2x
                if abs(den) > 1e-10:
                    inv_den = 1.0 / den
                    for gx in range(xlo, xhi + 1):
                        px = float(origin_c[0]) + (gx + 0.5) * voxel_m - v0x
                        for gy in range(ylo, yhi + 1):
                            py = float(origin_c[1]) + (gy + 0.5) * voxel_m - v0y
                            u = (px * e2y - py * e2x) * inv_den
                            v = (e1x * py - e1y * px) * inv_den
                            if u >= -0.05 and v >= -0.05 and (u + v) <= 1.05:
                                cells_k.append((gx, gy))
            face_cells.append(cells_k)
            for ck in cells_k:
                cell_to_faces.setdefault(ck, []).append(k_loc)

        # Flood-fill 4-connected XY cell components
        visited_c: set[tuple[int, int]] = set()
        for start_c in list(cell_to_faces.keys()):
            if start_c in visited_c:
                continue
            comp_cells: list[tuple[int, int]] = []
            comp_faces: set[int] = set()
            q = deque([start_c])
            visited_c.add(start_c)
            while q:
                gx, gy = q.popleft()
                comp_cells.append((gx, gy))
                comp_faces.update(cell_to_faces[(gx, gy)])
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nc = (gx + dx, gy + dy)
                    if nc in cell_to_faces and nc not in visited_c:
                        visited_c.add(nc)
                        q.append(nc)
            if not comp_faces:
                continue
            comp_area = float(a_arr[list(comp_faces)].sum())
            if comp_area < 2.0:
                continue
            z_fl = float(np.median(z_slice[list(comp_faces)]))
            for gx, gy in comp_cells:
                cand_voxels.append((gx, gy, z_fl, float(comp_area)))

    if not cand_voxels:
        return []

    # Vectorized headroom + horizontal clear-span check so narrow wall cavities are never seeded
    uniq_cells = sorted({(gx, gy, round(zf, 3)): zf for gx, gy, zf, _ in cand_voxels}.items())
    n_c = len(uniq_cells)
    p_head = np.empty((n_c, 3), dtype=np.float64)
    p_eye = np.empty((n_c, 3), dtype=np.float64)
    gxy = np.empty((n_c, 3), dtype=np.int64)
    for i, ((gx, gy, _), zf) in enumerate(uniq_cells):
        wx = float(origin_c[0]) + (gx + 0.5) * voxel_m + float(jit_c[0])
        wy = float(origin_c[1]) + (gy + 0.5) * voxel_m + float(jit_c[1])
        p_head[i] = (wx, wy, zf + 0.15)
        iz_eye = int(np.floor((zf + 1.15 - float(origin_c[2])) * inv_v))
        iz_eye = max(1, min(nz - 2, iz_eye))
        wz_eye = float(origin_c[2]) + (iz_eye + 0.5) * voxel_m + float(jit_c[2])
        p_eye[i] = (wx, wy, wz_eye)
        gxy[i] = (gx, gy, iz_eye)

    up_dirs = np.tile(np.array([[0.0, 0.0, 1.0]]), (n_c, 1))
    h_tri, h_t = opaque_caster.first_hit(p_head, up_dirs)
    head_ok = (h_tri < 0) | (h_t >= 1.60)
    idx_ok = np.flatnonzero(head_ok)
    if len(idx_ok) == 0:
        return []

    pts_e = p_eye[idx_ok]
    span_dirs = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0]], dtype=np.float64)
    spans = np.empty((len(idx_ok), 4), dtype=np.float64)
    for di in range(4):
        dvec = np.tile(span_dirs[di], (len(idx_ok), 1))
        dtri, dt = opaque_caster.first_hit(pts_e, dvec)
        spans[:, di] = np.where(dtri < 0, 10.0, dt)
    sx = spans[:, 0] + spans[:, 1]
    sy = spans[:, 2] + spans[:, 3]
    room_ok = idx_ok[(sx >= 0.90) & (sy >= 0.90)]

    seeds: list[tuple[int, int, int]] = []
    for k in room_ok.tolist():
        gx, gy, iz_eye = int(gxy[k, 0]), int(gxy[k, 1]), int(gxy[k, 2])
        seeds.append((gx, gy, iz_eye))
    return seeds


def compute_whole_building_visibility(
    mesh: MeshData,
    *,
    unit_scale_m: float = INCH_TO_METRE,
    n_ext_dirs: int = 128,
    n_int_dirs: int = 64,
    voxel_m: float = 0.5,
    floor_bands_m: list[tuple[str, float, float]] | None = None,
) -> dict[str, Any]:
    """Compute exterior + sequential per-floor interior room visibility on an intact whole building."""
    n_f = mesh.n_faces
    if n_f == 0:
        z_b = np.zeros(0, dtype=bool)
        z_f = np.zeros(0, dtype=np.float64)
        return {
            "ok": z_b,
            "ext_front": z_f,
            "ext_back": z_f,
            "ext_visible": z_b,
            "int_front": z_b,
            "int_back": z_b,
            "int_visible": z_b,
            "visible": z_b,
            "buried_cavity": z_b,
            "probe_origins_by_floor": {},
            "reachable_voxel_count": 0,
        }

    pos_m = np.asarray(mesh.positions, dtype=np.float64) * float(unit_scale_m)
    bmin = pos_m.min(axis=0)
    bmax = pos_m.max(axis=0)
    center_m = 0.5 * (bmin + bmax)
    pos_c = pos_m - center_m

    fn = face_normals(pos_m, mesh.face_v, np.ones(n_f, dtype=bool))
    ok = (~np.isnan(fn).any(axis=1)) & (np.linalg.norm(fn, axis=1) > 0.5)
    ok_ids = np.flatnonzero(ok)

    # 1. Exterior visibility pass
    ext_front, ext_back = compute_side_exposure(pos_c, mesh.face_v, ok, n_dirs=n_ext_dirs)
    ext_visible = ok & ((ext_front > 0.0) | (ext_back > 0.0))

    # 2. 3D Reachable-Air BFS over opaque geometry (glass lets light/sight through)
    is_glass = np.array(
        [("glass" in m.lower() or "stained" in m.lower()) for m in mesh.materials],
        dtype=bool,
    )
    if len(is_glass) == len(mesh.materials) and len(is_glass) > 0:
        f_glass = is_glass[np.clip(mesh.face_material, 0, len(is_glass) - 1)]
    else:
        f_glass = np.zeros(n_f, dtype=bool)
    opaque_ok = ok & (~f_glass)
    opaque_caster = EmbreeCaster(pos_c, mesh.face_v[opaque_ok])
    full_caster = EmbreeCaster(pos_c, mesh.face_v[ok_ids])

    pad = 2.0 * voxel_m
    origin_c = (bmin - center_m) - pad
    span_m = (bmax - bmin) + 2.0 * pad
    nx = max(4, int(np.ceil(span_m[0] / voxel_m)))
    ny = max(4, int(np.ceil(span_m[1] / voxel_m)))
    nz = max(4, int(np.ceil(span_m[2] / voxel_m)))
    jit_c = np.array([0.017, 0.023, 0.019], dtype=np.float64)

    reachable = np.zeros((nx, ny, nz), dtype=bool)
    # Seed 1: boundary air shell
    reachable[0, :, :] = True
    reachable[nx - 1, :, :] = True
    reachable[:, 0, :] = True
    reachable[:, ny - 1, :] = True
    reachable[:, :, 0] = True
    reachable[:, :, nz - 1] = True

    # Seed 2: walkable enclosed rooms on every elevation
    room_seeds = _validate_room_seed_voxels(
        pos_c, mesh.face_v, fn, ok, opaque_caster, origin_c, (nx, ny, nz), voxel_m, jit_c
    )
    for gx, gy, gz in room_seeds:
        if 0 <= gx < nx and 0 <= gy < ny and 0 <= gz < nz:
            reachable[gx, gy, gz] = True

    frontier = np.argwhere(reachable).astype(np.int32)
    nbr_offsets = np.array(
        [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]],
        dtype=np.int32,
    )
    nbr_dirs = nbr_offsets.astype(np.float64)
    grid_shape = (nx, ny, nz)

    while len(frontier) > 0:
        cand_u_list: list[np.ndarray] = []
        cand_v_list: list[np.ndarray] = []
        cand_d_list: list[np.ndarray] = []
        for di in range(6):
            v = frontier + nbr_offsets[di]
            in_b = (
                (v[:, 0] >= 0) & (v[:, 0] < nx)
                & (v[:, 1] >= 0) & (v[:, 1] < ny)
                & (v[:, 2] >= 0) & (v[:, 2] < nz)
            )
            if not in_b.any():
                continue
            u_b = frontier[in_b]
            v_b = v[in_b]
            unseen = ~reachable[v_b[:, 0], v_b[:, 1], v_b[:, 2]]
            if unseen.any():
                cand_u_list.append(u_b[unseen])
                cand_v_list.append(v_b[unseen])
                cand_d_list.append(np.full(int(unseen.sum()), di, dtype=np.int32))
        if not cand_v_list:
            break
        all_u = np.vstack(cand_u_list)
        all_v = np.vstack(cand_v_list)
        all_d = np.concatenate(cand_d_list)

        orig = origin_c + (all_u.astype(np.float64) + 0.5) * voxel_m + jit_c
        dirs = nbr_dirs[all_d]
        passed = np.zeros(len(orig), dtype=bool)
        chunk = 131072
        for off in range(0, len(orig), chunk):
            ht, hd = opaque_caster.first_hit(orig[off:off + chunk], dirs[off:off + chunk])
            passed[off:off + chunk] = (ht < 0) | (hd > voxel_m * 0.98)

        acc_raw = all_v[passed]
        if len(acc_raw) == 0:
            break
        flat_acc = np.ravel_multi_index((acc_raw[:, 0], acc_raw[:, 1], acc_raw[:, 2]), grid_shape)
        _, uniq_acc = np.unique(flat_acc, return_index=True)
        acc_v = acc_raw[uniq_acc]
        reachable[acc_v[:, 0], acc_v[:, 1], acc_v[:, 2]] = True
        frontier = acc_v

    # 3. Collect reachable air voxels strictly inside [bmin - 0.1, bmax + 0.1]
    all_reach = np.argwhere(reachable).astype(np.int64)
    pts_reach_c = origin_c + (all_reach.astype(np.float64) + 0.5) * voxel_m + jit_c
    pts_reach_m = pts_reach_c + center_m
    in_bldg = (
        (pts_reach_m[:, 0] >= bmin[0] - 0.1) & (pts_reach_m[:, 0] <= bmax[0] + 0.1)
        & (pts_reach_m[:, 1] >= bmin[1] - 0.1) & (pts_reach_m[:, 1] <= bmax[1] + 0.1)
        & (pts_reach_m[:, 2] >= bmin[2] + 0.1) & (pts_reach_m[:, 2] <= bmax[2] - 0.1)
    )
    in_reach_idx = all_reach[in_bldg]
    in_reach_c = pts_reach_c[in_bldg]
    in_reach_m = pts_reach_m[in_bldg]

    if floor_bands_m is None:
        z_lo0 = float(np.floor(bmin[2]))
        z_hi0 = float(np.ceil(bmax[2]))
        edges_z = np.arange(z_lo0, z_hi0 + 5.0, 5.0)
        if len(edges_z) < 2:
            edges_z = np.array([z_lo0, z_lo0 + 5.0])
        floor_bands_m = [(f"Band_{i+1}", float(edges_z[i]), float(edges_z[i+1])) for i in range(len(edges_z) - 1)]

    int_front = np.zeros(n_f, dtype=bool)
    int_back = np.zeros(n_f, dtype=bool)
    probe_origins_by_floor: dict[str, np.ndarray] = {}
    int_dirs = fib_dirs(n_int_dirs)

    for b_idx, (fl_name, zlo, zhi) in enumerate(floor_bands_m):
        if b_idx == 0:
            z_sel = in_reach_m[:, 2] <= zhi
        elif b_idx == len(floor_bands_m) - 1:
            z_sel = in_reach_m[:, 2] >= zlo
        else:
            z_sel = (in_reach_m[:, 2] >= zlo) & (in_reach_m[:, 2] <= zhi)
        v_fl = in_reach_idx[z_sel]
        p_fl = in_reach_c[z_sel]
        if len(p_fl) > 6500:
            sub = ((v_fl[:, 0] + v_fl[:, 1] + v_fl[:, 2]) % 2) == 0
            p_fl = p_fl[sub]
        probe_origins_by_floor[fl_name] = p_fl
        if len(p_fl) == 0:
            continue

        batch = 1024
        for i in range(0, len(p_fl), batch):
            pb = p_fl[i:i + batch]
            orig = np.repeat(pb, len(int_dirs), axis=0)
            d_rep = np.tile(int_dirs, (len(pb), 1))
            ht, _ = full_caster.first_hit(orig, d_rep)
            valid = ht >= 0
            if valid.any():
                hit_f = ok_ids[ht[valid]]
                dots = np.einsum("ij,ij->i", d_rep[valid], fn[hit_f])
                int_front[hit_f[dots < 0.0]] = True
                int_back[hit_f[dots > 0.0]] = True

    # 3b. Interior room probes parity with `facade_integrity.py` (`viewpoints.interior_probes`)
    m_probe = copy.deepcopy(mesh)
    m_probe.positions = (pos_m / INCH_TO_METRE).copy()
    m_probe_r, probe_cen_in = sampling.recentred(m_probe)
    probe_caster_v = visibility.build_caster(m_probe_r)
    probes_eye_in = viewpoints.interior_probes(
        m_probe_r, eye=63.0, headroom=80.0, grid=39.37, caster=probe_caster_v
    )
    if len(probes_eye_in) > 0:
        probes_all_in = np.vstack([
            probes_eye_in,
            probes_eye_in + np.array([0.0, 0.0, -36.0]),
            probes_eye_in + np.array([0.0, 0.0, +30.0]),
        ])
        probes_all_m = (probes_all_in + probe_cen_in) * INCH_TO_METRE
        probes_all_c = probes_all_m - center_m
        for b_idx, (fl_name, zlo, zhi) in enumerate(floor_bands_m):
            if b_idx == 0:
                z_sel = probes_all_m[:, 2] <= zhi
            elif b_idx == len(floor_bands_m) - 1:
                z_sel = probes_all_m[:, 2] >= zlo
            else:
                z_sel = (probes_all_m[:, 2] >= zlo) & (probes_all_m[:, 2] <= zhi)
            if z_sel.any():
                existing = probe_origins_by_floor.get(fl_name)
                extra = probes_all_c[z_sel]
                probe_origins_by_floor[fl_name] = (
                    np.vstack([existing, extra]) if (existing is not None and len(existing) > 0) else extra
                )
        batch = 1024
        for i in range(0, len(probes_all_c), batch):
            pb = probes_all_c[i:i + batch]
            orig = np.repeat(pb, len(int_dirs), axis=0)
            d_rep = np.tile(int_dirs, (len(pb), 1))
            ht, _ = full_caster.first_hit(orig, d_rep)
            valid = ht >= 0
            if valid.any():
                hit_f = ok_ids[ht[valid]]
                dots = np.einsum("ij,ij->i", d_rep[valid], fn[hit_f])
                int_front[hit_f[dots < 0.0]] = True
                int_back[hit_f[dots > 0.0]] = True

    # 4. Exact normal-offset reachable-air check on any still-unhit valid face (preserves 5cm trim)
    still_unhit = np.flatnonzero(ok & (~ext_visible) & (~int_front) & (~int_back))
    if len(still_unhit) > 0:
        pts_u = pos_c[mesh.face_v[still_unhit]]
        samp_u = np.einsum("sb,fbk->fsk", BARY, pts_u)  # (U, S, 3)
        n_s = samp_u.shape[1]
        inv_v = 1.0 / voxel_m
        for sign, target_arr in ((+1.0, int_front), (-1.0, int_back)):
            n_rep = np.repeat(fn[still_unhit][:, None, :], n_s, axis=1).reshape(-1, 3) * sign
            s_flat = samp_u.reshape(-1, 3) + 0.01 * n_rep
            ht, hd = full_caster.first_hit(s_flat, n_rep)
            clear = (ht < 0) | (hd > 0.28)
            if not clear.any():
                continue
            ci = np.flatnonzero(clear)
            end_pts = s_flat[ci] + 0.27 * n_rep[ci]
            g = np.floor((end_pts - origin_c) * inv_v).astype(np.int64)
            in_g = (
                (g[:, 0] >= 0) & (g[:, 0] < nx)
                & (g[:, 1] >= 0) & (g[:, 1] < ny)
                & (g[:, 2] >= 0) & (g[:, 2] < nz)
            )
            if not in_g.any():
                continue
            ci_g = ci[in_g]
            g_g = g[in_g]
            r_hit = reachable[g_g[:, 0], g_g[:, 1], g_g[:, 2]]
            if r_hit.any():
                # Verify segment to that reachable voxel center is unobstructed
                ci_r = ci_g[r_hit]
                g_r = g_g[r_hit]
                vc = origin_c + (g_r.astype(np.float64) + 0.5) * voxel_m + jit_c
                seg = vc - s_flat[ci_r]
                slen = np.linalg.norm(seg, axis=1)
                good_s = slen > 1e-6
                if good_s.any():
                    s_orig = s_flat[ci_r[good_s]]
                    s_dir = seg[good_s] / slen[good_s, None]
                    ht2, hd2 = full_caster.first_hit(s_orig, s_dir)
                    free_seg = (ht2 < 0) | (hd2 >= slen[good_s] - 0.02)
                    vis_faces = np.unique(still_unhit[ci_r[good_s][free_seg] // n_s])
                    target_arr[vis_faces] = True

    int_visible = int_front | int_back
    visible = ok & (ext_visible | int_visible)
    buried_cavity = ok & (~visible)
    return {
        "ok": ok,
        "ext_front": ext_front,
        "ext_back": ext_back,
        "ext_visible": ext_visible,
        "int_front": int_front,
        "int_back": int_back,
        "int_visible": int_visible,
        "visible": visible,
        "buried_cavity": buried_cavity,
        "probe_origins_by_floor": probe_origins_by_floor,
        "reachable_voxel_count": int(reachable.sum()),
        "center_m": center_m,
    }


def _shared_coplanar_visible_protect(
    mesh: MeshData,
    visible: np.ndarray,
    ok: np.ndarray,
    *,
    unit_scale_m: float = INCH_TO_METRE,
    hops: int = 1,
) -> np.ndarray:
    """Protect coplanar same-material quad twins adjacent to visible faces."""
    out = visible.copy()
    if mesh.n_faces == 0 or not out.any():
        return out
    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    qpos = np.round(mesh.positions * float(unit_scale_m) * 1000.0).astype(np.int64)
    edge_faces: dict[tuple[tuple[int, int, int], tuple[int, int, int]], list[int]] = {}
    fv = mesh.face_v
    for f in np.flatnonzero(ok).tolist():
        vs = [tuple(qpos[fv[f, k]].tolist()) for k in range(3)]
        for a, b in ((vs[0], vs[1]), (vs[1], vs[2]), (vs[2], vs[0])):
            if a == b:
                continue
            ek = (a, b) if a < b else (b, a)
            edge_faces.setdefault(ek, []).append(f)

    adj: dict[int, list[int]] = {}
    fmat = mesh.face_material
    for fs in edge_faces.values():
        if len(fs) != 2:
            continue
        f1, f2 = fs[0], fs[1]
        if fmat[f1] == fmat[f2] and float(np.dot(fn[f1], fn[f2])) >= 0.998:
            adj.setdefault(f1, []).append(f2)
            adj.setdefault(f2, []).append(f1)

    frontier = np.flatnonzero(out & ok).tolist()
    for _ in range(hops):
        nxt: list[int] = []
        for f in frontier:
            for nb in adj.get(f, ()):
                if not out[nb]:
                    out[nb] = True
                    nxt.append(nb)
        if not nxt:
            break
        frontier = nxt
    return out


def _snap_ray_hits(
    caster: EmbreeCaster,
    origins: np.ndarray,
    dirs: np.ndarray,
    fn_all: np.ndarray,
    ok_ids: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Cast batched `(O, 3)` origins against `len(dirs)` directions; return (face_ids, dists, norm)."""
    if len(origins) == 0:
        return (
            np.zeros(0, dtype=np.int64),
            np.zeros(0, dtype=np.float64),
            np.zeros((0, 3), dtype=np.float64),
        )
    all_f: list[np.ndarray] = []
    all_t: list[np.ndarray] = []
    batch = 1024
    for i in range(0, len(origins), batch):
        pb = origins[i:i + batch]
        orig = np.repeat(pb, len(dirs), axis=0)
        d_rep = np.tile(dirs, (len(pb), 1))
        ht, hd = caster.first_hit(orig, d_rep)
        f_out = np.where(ht >= 0, ok_ids[np.maximum(ht, 0)], -1)
        all_f.append(f_out)
        all_t.append(hd)
    f_arr = np.concatenate(all_f)
    t_arr = np.concatenate(all_t)
    n_arr = np.where(f_arr[:, None] >= 0, fn_all[np.maximum(f_arr, 0)], 0.0)
    return f_arr, t_arr, n_arr


def _raw_visible_cover_mask(
    raw_clean: MeshData,
    mesh: MeshData,
    *,
    unit_scale_m: float = INCH_TO_METRE,
) -> np.ndarray:
    """Return boolean mask of faces in `mesh` that cover RAW exterior OR RAW 256-dir interior rooms."""
    covered = np.zeros(mesh.n_faces, dtype=bool)
    if raw_clean.n_faces == 0 or mesh.n_faces == 0:
        return covered
    from engine.validate.facade_integrity import BARY7

    scale_to_in = float(unit_scale_m) / INCH_TO_METRE
    raw_in = copy.deepcopy(raw_clean)
    raw_in.positions = np.asarray(raw_clean.positions, dtype=np.float64) * scale_to_in
    mesh_pos_in = np.asarray(mesh.positions, dtype=np.float64) * scale_to_in

    center_in = 0.5 * (raw_in.positions.min(axis=0) + raw_in.positions.max(axis=0))
    fn_b = face_normals(raw_in.positions, raw_in.face_v, np.ones(raw_in.n_faces, dtype=bool))
    ok_b = (~np.isnan(fn_b).any(axis=1)) & (np.linalg.norm(fn_b, axis=1) > 0.5)
    pts_b = raw_in.positions[raw_in.face_v]
    areas_b = 0.5 * np.linalg.norm(np.cross(pts_b[:, 1] - pts_b[:, 0], pts_b[:, 2] - pts_b[:, 0]), axis=1)
    valid_b = ok_b & (areas_b >= 0.05)

    ef_b, eb_b = compute_side_exposure(raw_in.positions - center_in, raw_in.face_v, ok_b, n_dirs=128)
    outer_b = valid_b & (classify_exposure(ef_b + eb_b, ok_b) == EXP_OUTSIDE)

    m_r, _ = sampling.recentred(raw_in)
    caster_v = visibility.build_caster(m_r)
    probes_eye = viewpoints.interior_probes(m_r, eye=63.0, headroom=80.0, grid=39.37, caster=caster_v)
    room_hits = np.zeros(raw_in.n_faces, dtype=np.int64)
    if len(probes_eye) > 0:
        probes_all = np.vstack([
            probes_eye,
            probes_eye + np.array([0.0, 0.0, -36.0]),
            probes_eye + np.array([0.0, 0.0, +30.0]),
        ])
        dirs = viewpoints.outside_directions(256)
        cb_r = EmbreeCaster(m_r.positions, m_r.face_v)
        for i in range(0, len(probes_all), 1500):
            pb = probes_all[i:i + 1500]
            hf, _ = cb_r.first_hit(np.repeat(pb, len(dirs), axis=0), np.tile(dirs, (len(pb), 1)))
            v = hf[hf >= 0]
            if len(v):
                np.add.at(room_hits, v, 1)
    interior_b = valid_b & (room_hits > 0) & (~outer_b)

    vis_ids = np.flatnonzero(outer_b | interior_b)
    if len(vis_ids) == 0:
        return covered

    after_caster = EmbreeCaster(mesh_pos_in - center_in, mesh.face_v)
    bt = raw_in.positions[raw_in.face_v[vis_ids]] - center_in
    samp = np.einsum("sb,fbk->fsk", BARY7, bt).reshape(-1, 3)
    nb = np.repeat(fn_b[vis_ids], len(BARY7), axis=0)
    hp, dp = after_caster.first_hit(samp - 0.06 * nb, nb)
    hm, dm = after_caster.first_hit(samp + 0.06 * nb, -nb)
    hit_p = hp[(hp >= 0) & (dp <= 0.12)]
    hit_m = hm[(hm >= 0) & (dm <= 0.12)]
    if len(hit_p):
        covered[hit_p] = True
    if len(hit_m):
        covered[hit_m] = True
    return covered


def clean_whole_building_cavities_sequential(
    raw_ckpt: MeshData,
    v2_ckpt: MeshData,
    *,
    unit_scale_m: float = INCH_TO_METRE,
    floor_bands_m: list[tuple[str, float, float]] | None = None,
    n_int_dirs: int = 64,
    n_ext_dirs: int = 128,
) -> tuple[MeshData, dict[str, Any]]:
    """Strip orange cubes & clean buried internal cavity faces sequentially per-floor (`1F -> 7F`).

    Never cuts the whole building across floor boundaries. Every floor's removal batch is
    checked against Embree reference rays from BOTH outside (`n_ext_dirs`) and interior rooms
    (current + adjacent floors), restoring any candidate whose removal opens a single ray gap.
    """
    mesh = copy.deepcopy(v2_ckpt)
    mesh, n_orange_v2 = strip_minecraft_registration_cubes(mesh, unit_scale_m=unit_scale_m)
    raw_clean, n_orange_raw = strip_minecraft_registration_cubes(
        copy.deepcopy(raw_ckpt), unit_scale_m=unit_scale_m
    )

    if mesh.n_faces == 0:
        return mesh, {
            "orange_cubes_dropped_v2": n_orange_v2,
            "orange_cubes_dropped_raw": n_orange_raw,
            "floors": [],
            "total_cavity_removed": 0,
            "total_cavity_restored_by_guard": 0,
            "buried_before": 0,
            "buried_after": 0,
        }

    pos_m = mesh.positions * float(unit_scale_m)
    z_min_m = float(pos_m[:, 2].min())
    z_max_m = float(pos_m[:, 2].max())
    if floor_bands_m is None:
        edges = np.arange(float(np.floor(z_min_m)), float(np.ceil(z_max_m)) + 5.0, 5.0)
        if len(edges) < 2:
            edges = np.array([z_min_m, z_min_m + 5.0])
        floor_bands_m = [(f"Band_{i+1}", float(edges[i]), float(edges[i+1])) for i in range(len(edges) - 1)]

    vis0 = compute_whole_building_visibility(
        mesh,
        unit_scale_m=unit_scale_m,
        n_ext_dirs=n_ext_dirs,
        n_int_dirs=n_int_dirs,
        floor_bands_m=floor_bands_m,
    )
    buried_before = int(vis0["buried_cavity"].sum())
    if buried_before == 0:
        return mesh, {
            "orange_cubes_dropped_v2": n_orange_v2,
            "orange_cubes_dropped_raw": n_orange_raw,
            "floors": [],
            "total_cavity_removed": 0,
            "total_cavity_restored_by_guard": 0,
            "buried_before": 0,
            "buried_after": 0,
            "raw_clean_mesh": raw_clean,
        }

    fn0 = face_normals(pos_m, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    vis_protected = _shared_coplanar_visible_protect(
        mesh, vis0["visible"], vis0["ok"], unit_scale_m=unit_scale_m, hops=1
    )
    vis_protected |= _raw_visible_cover_mask(raw_clean, mesh, unit_scale_m=unit_scale_m)
    buried0 = vis0["ok"] & (~vis_protected)

    center_m = vis0["center_m"]
    pos0_c = pos_m - center_m
    ok0_ids = np.flatnonzero(vis0["ok"])
    ref_caster = EmbreeCaster(pos0_c, mesh.face_v[ok0_ids])
    int_dirs = fib_dirs(n_int_dirs)

    # Snapshot ground-truth hits per floor band before any removal
    probe_map = vis0["probe_origins_by_floor"]
    ref_hits_by_floor: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
    for fl_name, _zlo, _zhi in floor_bands_m:
        origs = probe_map.get(fl_name, np.zeros((0, 3), dtype=np.float64))
        rf, rt, rn = _snap_ray_hits(ref_caster, origs, int_dirs, fn0, ok0_ids)
        ref_hits_by_floor[fl_name] = (origs, rf, rt, rn)

    # Exterior protection snapshot: 128-dir samples of exterior-visible faces from outside
    ext_fids0 = np.flatnonzero(vis0["ext_visible"])
    ext_samp_orig: list[np.ndarray] = []
    ext_samp_dirs: list[np.ndarray] = []
    ext_samp_ref_f: list[np.ndarray] = []
    if len(ext_fids0) > 0:
        pts_ext = pos0_c[mesh.face_v[ext_fids0]]
        cen_ext = pts_ext.mean(axis=1)
        for sign, emask in ((+1.0, vis0["ext_front"][ext_fids0] > 0.0), (-1.0, vis0["ext_back"][ext_fids0] > 0.0)):
            ei = ext_fids0[emask]
            if len(ei) == 0:
                continue
            p_ei = cen_ext[emask] + sign * 0.25 * fn0[ei]
            d_ei = -sign * fn0[ei]
            ext_samp_orig.append(p_ei)
            ext_samp_dirs.append(d_ei)
            ext_samp_ref_f.append(ei)
    if ext_samp_orig:
        ext_o_arr = np.vstack(ext_samp_orig)
        ext_d_arr = np.vstack(ext_samp_dirs)
        ext_rf_arr = np.concatenate(ext_samp_ref_f)
        _, ext_rt_arr = ref_caster.first_hit(ext_o_arr, ext_d_arr)
    else:
        ext_o_arr = np.zeros((0, 3), dtype=np.float64)
        ext_d_arr = np.zeros((0, 3), dtype=np.float64)
        ext_rf_arr = np.zeros(0, dtype=np.int64)
        ext_rt_arr = np.zeros(0, dtype=np.float64)

    # Track active kept mask in ref face indices (`0 .. mesh.n_faces - 1`) sequentially per floor!
    z_cen0_m = pos_m[mesh.face_v][:, :, 2].mean(axis=1)
    kept_ref = np.ones(mesh.n_faces, dtype=bool)
    floor_logs: list[dict[str, Any]] = []
    total_removed = 0
    total_restored = 0
    tol_m = 0.025  # 25 mm tolerance for ray depth regressions

    for b_idx, (fl_name, zlo, zhi) in enumerate(floor_bands_m):
        if b_idx == 0:
            in_band = z_cen0_m <= zhi
        elif b_idx == len(floor_bands_m) - 1:
            in_band = z_cen0_m >= zlo
        else:
            in_band = (z_cen0_m > zlo) & (z_cen0_m <= zhi)

        cand_mask = buried0 & in_band & kept_ref
        n_cand = int(cand_mask.sum())
        if n_cand == 0:
            floor_logs.append({
                "floor": fl_name,
                "candidates": 0,
                "removed": 0,
                "restored_by_guard": 0,
                "tris_after": int(kept_ref.sum()),
            })
            continue

        # Tentatively drop floor `k` buried candidates and run zero-hole Embree regression guard
        kept_ref[cand_mask] = False
        restored_this_floor = 0
        check_indices = [i for i in (b_idx - 1, b_idx, b_idx + 1) if 0 <= i < len(floor_bands_m)]

        for _rnd in range(4):
            cur_ids = np.flatnonzero(kept_ref)
            trial_caster = EmbreeCaster(pos0_c, mesh.face_v[cur_ids])
            restore_ids: set[int] = set()

            # 1) Check interior room probe rays for floor k and immediate neighbors
            for ci in check_indices:
                cname = floor_bands_m[ci][0]
                origs, ref_f, ref_t, _ = ref_hits_by_floor[cname]
                if len(origs) == 0:
                    continue
                valid_r = ref_f >= 0
                if not valid_r.any():
                    continue
                vi = np.flatnonzero(valid_r)
                # Only rays whose ref hit is one of our tentatively removed candidates (or shifted behind it) matter
                all_o = np.repeat(origs, len(int_dirs), axis=0)[vi]
                all_d = np.tile(int_dirs, (len(origs), 1))[vi]
                ht, hd = trial_caster.first_hit(all_o, all_d)
                aft_f = np.where(ht >= 0, cur_ids[np.maximum(ht, 0)], -1)
                rf_sub = ref_f[vi]
                rt_sub = ref_t[vi]
                # Regression iff reference face was removed AND (missed or depth moved > tol_m or material changed)
                moved = (aft_f < 0) | ((hd - rt_sub) > tol_m)
                bad = (~kept_ref[rf_sub]) & moved
                if bad.any():
                    restore_ids.update(rf_sub[bad].tolist())

            # 2) Check exterior normal samples for dropped faces in this band
            if len(ext_o_arr) > 0:
                ht_e, hd_e = trial_caster.first_hit(ext_o_arr, ext_d_arr)
                aft_ef = np.where(ht_e >= 0, cur_ids[np.maximum(ht_e, 0)], -1)
                bad_e = (~kept_ref[ext_rf_arr]) & ((aft_ef < 0) | ((hd_e - ext_rt_arr) > tol_m))
                if bad_e.any():
                    restore_ids.update(ext_rf_arr[bad_e].tolist())

            if not restore_ids:
                break
            r_arr = np.asarray(sorted(restore_ids), dtype=np.int64)
            kept_ref[r_arr] = True
            restored_this_floor += int(len(r_arr))

        rem_this = int(cand_mask.sum()) - restored_this_floor
        total_removed += rem_this
        total_restored += restored_this_floor
        floor_logs.append({
            "floor": fl_name,
            "candidates": n_cand,
            "removed": rem_this,
            "restored_by_guard": restored_this_floor,
            "tris_after": int(kept_ref.sum()),
        })

    if total_removed > 0:
        mesh, _ = remove_faces(mesh, ~kept_ref)
        mesh, _ = compact_mesh(mesh, {})

    vis1 = compute_whole_building_visibility(
        mesh,
        unit_scale_m=unit_scale_m,
        n_ext_dirs=n_ext_dirs,
        n_int_dirs=n_int_dirs,
        floor_bands_m=floor_bands_m,
    )
    buried_after = int(vis1["buried_cavity"].sum())

    return mesh, {
        "orange_cubes_dropped_v2": n_orange_v2,
        "orange_cubes_dropped_raw": n_orange_raw,
        "floors": floor_logs,
        "total_cavity_removed": total_removed,
        "total_cavity_restored_by_guard": total_restored,
        "buried_before": buried_before,
        "buried_after": buried_after,
        "reachable_voxel_count": vis1["reachable_voxel_count"],
        "raw_clean_mesh": raw_clean,
    }


def _weld_tiny_vertex_gaps(mesh: MeshData, tol_in: float = 0.02) -> tuple[MeshData, int]:
    """Weld coincident vertices within `tol_in` (in inches) to seal micro hairline seam cracks cleanly."""
    if mesh.n_faces == 0 or tol_in <= 0.0:
        return mesh, 0
    out = copy.deepcopy(mesh)
    q = np.round(out.positions / float(tol_in)).astype(np.int64)
    bucket_owner: dict[tuple[int, int, int], int] = {}
    remap = np.arange(len(out.positions), dtype=np.int64)
    merged = 0
    for vid in range(len(out.positions)):
        k = (int(q[vid, 0]), int(q[vid, 1]), int(q[vid, 2]))
        own = bucket_owner.get(k)
        if own is None:
            bucket_owner[k] = vid
        else:
            remap[vid] = own
            merged += 1
    if merged == 0:
        return mesh, 0
    out.face_v = remap[out.face_v]
    pts = out.positions[out.face_v]
    areas = 0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1)
    degen = (
        (out.face_v[:, 0] == out.face_v[:, 1])
        | (out.face_v[:, 1] == out.face_v[:, 2])
        | (out.face_v[:, 2] == out.face_v[:, 0])
        | (areas <= 1e-6)
    )
    if degen.any():
        out, _ = remove_faces(out, degen)
    out, _ = compact_mesh(out, {})
    return out, merged


def apply_pin_safe_exterior_seam_patch(
    raw_clean: MeshData,
    mesh: MeshData,
    *,
    tol_in: float = 0.12,
    min_area_sqin: float = 0.05,
    exclude_mask: np.ndarray | None = None,
    weld_tol_in: float = 0.02,
    target_face_ids: np.ndarray | None = None,
) -> tuple[MeshData, int]:
    """Seal sub-millimetre seam cracks via vertex weld & restore remaining missing outer bits without z-fight."""
    if raw_clean.n_faces == 0 or mesh.n_faces == 0:
        return mesh, 0
    from shapely.geometry import Polygon
    from engine.topo.planes import plane_basis
    from engine.validate.facade_integrity import _coverage_7pt

    out, _ = _weld_tiny_vertex_gaps(mesh, tol_in=weld_tol_in)

    center = 0.5 * (raw_clean.positions.min(axis=0) + raw_clean.positions.max(axis=0))
    pts_b = raw_clean.positions[raw_clean.face_v]
    fn_b = face_normals(raw_clean.positions, raw_clean.face_v, np.ones(raw_clean.n_faces, dtype=bool))
    ok_b = (~np.isnan(fn_b).any(axis=1)) & (np.linalg.norm(fn_b, axis=1) > 0.5)
    areas_b = 0.5 * np.linalg.norm(np.cross(pts_b[:, 1] - pts_b[:, 0], pts_b[:, 2] - pts_b[:, 0]), axis=1)
    valid_b = ok_b & (areas_b >= min_area_sqin)
    if exclude_mask is not None and len(exclude_mask) == raw_clean.n_faces:
        valid_b = valid_b & (~np.asarray(exclude_mask, dtype=bool))

    if target_face_ids is not None:
        outer_ids = np.asarray(target_face_ids, dtype=np.int64)
        outer_ids = outer_ids[valid_b[outer_ids]] if len(outer_ids) > 0 else outer_ids
    else:
        ef_b, eb_b = compute_side_exposure(raw_clean.positions - center, raw_clean.face_v, ok_b, n_dirs=128)
        outer_b = valid_b & (classify_exposure(ef_b + eb_b, ok_b) == EXP_OUTSIDE)
        outer_ids = np.flatnonzero(outer_b)
    if len(outer_ids) == 0:
        return out, 0

    after_caster = EmbreeCaster(out.positions - center, out.face_v)
    _, miss_outer = _coverage_7pt(raw_clean, after_caster, center, fn_b, outer_ids, tol=tol_in)
    if len(miss_outer) == 0:
        return out, 0

    mat_list = list(out.materials)
    has_uvs = out.uvs is not None and len(out.uvs) > 0 and out.face_vt is not None
    raw_has_uvs = raw_clean.uvs is not None and len(raw_clean.uvs) > 0 and raw_clean.face_vt is not None

    pts_a = out.positions[out.face_v]
    fn_a = face_normals(out.positions, out.face_v, np.ones(out.n_faces, dtype=bool))
    out_has_uvs = out.uvs is not None and len(out.uvs) > 0 and out.face_vt is not None

    from shapely.geometry import Polygon as _Poly
    from engine.fixes.building_repair import _safe_difference, _safe_union_geoms

    new_pos_l: list[np.ndarray] = []
    new_uv_l: list[np.ndarray] = []
    new_fv_l: list[list[int]] = []
    new_fvt_l: list[list[int]] = []
    new_fmat_l: list[int] = []
    next_v = len(out.positions)
    next_vt = len(out.uvs) if has_uvs else 0
    restored = 0
    replaced_polys_by_af: dict[int, tuple[_Poly, np.ndarray, np.ndarray, np.ndarray, list[_Poly]]] = {}

    for fid in miss_outer.tolist():
        nf = fn_b[fid]
        u_ax, v_ax = plane_basis(nf)
        d_f = float(np.dot(pts_b[fid].mean(axis=0), nf))
        p2_r = np.stack([pts_b[fid] @ u_ax, pts_b[fid] @ v_ax], axis=-1)
        poly_r = Polygon(p2_r).buffer(0)
        if not poly_r.is_valid or float(poly_r.area) < min_area_sqin:
            continue

        # Subtract strictly coplanar surviving faces (`|dot| >= 0.99`, plane sep <= 0.5 * tol_in)
        same_p = (
            (np.abs(fn_a @ nf) >= 0.99)
            & (np.abs((pts_a.mean(axis=1) @ nf) - d_f) <= max(0.05, 0.5 * tol_in))
        )
        rem = poly_r
        co_items: list[tuple[int, _Poly]] = []
        if same_p.any():
            for af in np.flatnonzero(same_p).tolist():
                ap = Polygon(np.stack([pts_a[af] @ u_ax, pts_a[af] @ v_ax], axis=-1)).buffer(0)
                if ap.is_valid and float(ap.area) > 0.01 and ap.intersects(poly_r):
                    co_items.append((af, ap))
            if co_items:
                rem = _safe_difference(poly_r, _safe_union_geoms([ap for _, ap in co_items]))

        b_mid = int(raw_clean.face_material[fid])
        mname = raw_clean.materials[b_mid] if 0 <= b_mid < len(raw_clean.materials) else mat_list[0]
        if mname not in mat_list:
            mat_list.append(mname)
        dst_mat = mat_list.index(mname)

        orig_fvt = raw_clean.face_vt[fid] if raw_has_uvs else np.array([-1, -1, -1], dtype=np.int64)
        uvs_f = raw_clean.uvs[orig_fvt] if (raw_has_uvs and (orig_fvt >= 0).all()) else None

        patched_if_branch = False
        # When >90% of `poly_r` is already covered by existing coplanar faces (`rem.area < 0.1 * poly_r.area`),
        # an internal T-junction seam caused `_coverage_7pt` to slip through; prefer clean full RAW replacement.
        if not rem.is_empty and float(rem.area) >= (0.10 * float(poly_r.area) if co_items else 0.005):
            npos, nuv, nfv, nfvt, nfmat, next_v, next_vt = _triangulate_clipped_face(
                pts_b[fid], p2_r,
                np.array([-1, -1, -1], dtype=np.int64),
                np.array([-1, -1, -1], dtype=np.int64),
                uvs_f, nf, dst_mat, rem, next_v, next_vt,
                min_part_area=0.005,
            )
            if nfv:
                new_pos_l.extend(npos)
                new_uv_l.extend(nuv)
                new_fv_l.extend(nfv)
                new_fvt_l.extend(nfvt)
                new_fmat_l.extend(nfmat)
                restored += 1
                patched_if_branch = True
        if not patched_if_branch and co_items:
            # Hairline T-junction gap across existing coplanar triangles: restore untouched RAW tri cleanly
            # and subtract its 2D footprint from intersecting coplanar triangles so zero Z-fighting occurs.
            for af, _ in co_items:
                nf_af = fn_a[af]
                ua_af, va_af = plane_basis(nf_af)
                p2_r_af = np.stack([pts_b[fid] @ ua_af, pts_b[fid] @ va_af], axis=-1)
                poly_r_af = Polygon(p2_r_af).buffer(0)
                if af not in replaced_polys_by_af:
                    p2_af = np.stack([pts_a[af] @ ua_af, pts_a[af] @ va_af], axis=-1)
                    ap_local = Polygon(p2_af).buffer(0)
                    replaced_polys_by_af[af] = (ap_local, p2_af, ua_af, va_af, [])
                if poly_r_af.is_valid and not poly_r_af.is_empty:
                    replaced_polys_by_af[af][4].append(poly_r_af)

            v_idx = [next_v, next_v + 1, next_v + 2]
            new_pos_l.extend([pts_b[fid, 0], pts_b[fid, 1], pts_b[fid, 2]])
            next_v += 3
            if has_uvs:
                vt_idx = [next_vt, next_vt + 1, next_vt + 2]
                if uvs_f is not None:
                    new_uv_l.extend([uvs_f[0], uvs_f[1], uvs_f[2]])
                else:
                    new_uv_l.extend([np.zeros(2), np.zeros(2), np.zeros(2)])
                next_vt += 3
            else:
                vt_idx = [-1, -1, -1]
            new_fv_l.append(v_idx)
            new_fvt_l.append(vt_idx)
            new_fmat_l.append(dst_mat)
            restored += 1

    drop_mask = np.zeros(out.n_faces, dtype=bool)
    for af, (ap_local, p2_af, _ua, _va, r_list) in replaced_polys_by_af.items():
        drop_mask[af] = True
        if not ap_local.is_valid or ap_local.is_empty or not r_list:
            continue
        ap_rem = _safe_difference(ap_local, _safe_union_geoms(r_list))
        if ap_rem.is_empty or float(ap_rem.area) < 0.01:
            continue
        af_fvt = out.face_vt[af] if out_has_uvs else np.array([-1, -1, -1], dtype=np.int64)
        af_uvs = out.uvs[af_fvt] if (out_has_uvs and (af_fvt >= 0).all()) else None
        npos, nuv, nfv, nfvt, nfmat, next_v, next_vt = _triangulate_clipped_face(
            pts_a[af], p2_af,
            np.array([-1, -1, -1], dtype=np.int64),
            np.array([-1, -1, -1], dtype=np.int64),
            af_uvs, fn_a[af], int(out.face_material[af]), ap_rem, next_v, next_vt,
            min_part_area=0.01,
        )
        if nfv:
            new_pos_l.extend(npos)
            new_uv_l.extend(nuv)
            new_fv_l.extend(nfv)
            new_fvt_l.extend(nfvt)
            new_fmat_l.extend(nfmat)

    if not new_fv_l and not drop_mask.any():
        return out, 0

    out.materials = mat_list
    if new_pos_l:
        out.positions = np.vstack([out.positions, np.asarray(new_pos_l, dtype=np.float64)])
    if has_uvs and new_uv_l:
        out.uvs = np.vstack([out.uvs, np.asarray(new_uv_l, dtype=np.float64)])
    if new_fv_l:
        out.face_v = np.vstack([out.face_v, np.asarray(new_fv_l, dtype=np.int64)])
        if out.face_vt is not None:
            out.face_vt = np.vstack([out.face_vt, np.asarray(new_fvt_l, dtype=np.int64)])
        if out.face_vn is not None:
            out.face_vn = np.vstack([out.face_vn, np.full((len(new_fv_l), 3), -1, dtype=np.int64)])
        out.face_material = np.concatenate([out.face_material, np.asarray(new_fmat_l, dtype=np.int64)])
        out.face_line = np.concatenate([out.face_line, np.zeros(len(new_fv_l), dtype=np.int64)])
    if drop_mask.any():
        drop_full = np.zeros(out.n_faces, dtype=bool)
        drop_full[:len(drop_mask)] = drop_mask
        out, _ = remove_faces(out, drop_full)
    out, _ = compact_mesh(out, {})
    return out, restored
