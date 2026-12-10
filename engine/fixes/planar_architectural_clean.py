"""Engine V2 Architectural Planar Merge, Fine Buried-Shell Cleanup, and Envelope Completion.

Eliminates SketchUp/Minecraft 1m tile grids, collinear vertices, dangling dead-end edges,
spiderweb triangle diagonals, thin buried parallel shells/internal cavity shards, horizontal
mid-column louver rings, open roof-ledge gaps, and overhanging base skirts while preserving
100% of exterior facades, curved towers, pitched roofs, stairs, and walkable interior rooms.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

import mapbox_earcut
import numpy as np
from shapely.geometry import Polygon, box as shapely_box
from shapely.ops import unary_union

from engine.fixes.building_repair import compact_mesh
from engine.fixes.remove import remove_faces
from engine.fixes.solid_wall_groups import INCH_TO_METRE
from engine.fixes.whole_building_cavity import (
    _validate_room_seed_voxels,
    compute_whole_building_visibility,
)
from engine.model import MeshData
from engine.rays.caster import EmbreeCaster
from engine.topo.planes import face_normals
from engine.validate import sampling, viewpoints, visibility
from engine.vis.exposure import BARY, fib_dirs


@dataclass
class CleanPolyMesh:
    """Architectural polygonal mesh holding true quads and hole-free n-gons for Blender."""

    name: str
    positions: np.ndarray
    uvs: np.ndarray
    normals: np.ndarray
    faces_v: list[list[int]]
    faces_vt: list[list[int]]
    faces_vn: list[list[int]]
    face_material: np.ndarray
    materials: list[str]
    mtllib: str | None
    coord_decimals: int = 5
    units: str = "metres"


def _fmt_num(x: float, decimals: int) -> str:
    s = f"{x:.{decimals}f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def write_polygonal_obj(mesh: CleanPolyMesh, path: Path) -> None:
    """Write a native polygonal Wavefront OBJ preserving quads and hole-free n-gons."""
    d = max(int(mesh.coord_decimals), 1)
    out = [f"# {mesh.name}"]
    if mesh.mtllib:
        out.append(f"mtllib {mesh.mtllib}")
    out.append(f"o {mesh.name}")
    out += ["v " + " ".join(_fmt_num(float(c), d) for c in p) for p in mesh.positions]
    out += ["vt " + " ".join(_fmt_num(float(c), 6) for c in t) for t in mesh.uvs]
    out += ["vn " + " ".join(_fmt_num(float(c), 6) for c in n) for n in mesh.normals]

    order = sorted(
        range(len(mesh.faces_v)),
        key=lambda f: (int(mesh.face_material[f]), f),
    )
    current = -2
    for f in order:
        mat = int(mesh.face_material[f])
        if mat != current and mat >= 0:
            out.append(f"usemtl {mesh.materials[mat]}")
            current = mat
        toks = []
        vs = mesh.faces_v[f]
        vts = mesh.faces_vt[f]
        vns = mesh.faces_vn[f]
        for v, t, n in zip(vs, vts, vns):
            if t >= 0 and n >= 0:
                toks.append(f"{v + 1}/{t + 1}/{n + 1}")
            elif t >= 0:
                toks.append(f"{v + 1}/{t + 1}")
            elif n >= 0:
                toks.append(f"{v + 1}//{n + 1}")
            else:
                toks.append(str(v + 1))
        out.append("f " + " ".join(toks))
    Path(path).write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")


def _transparent_mat_mask(materials: list[str]) -> np.ndarray:
    mask = np.zeros(len(materials), dtype=bool)
    for i, name in enumerate(materials):
        low = name.lower()
        if any(k in low for k in ("glass", "window", "pane", "trans", "water")):
            mask[i] = True
    return mask


def _compute_front_strict_visibility(
    mesh: MeshData,
    *,
    floor_bands_m: list[tuple[str, float, float]] | None = None,
    unit_scale_m: float = 1.0,
    front_block_dist_m: float = 0.25,
) -> dict[str, Any]:
    """Classify strict front-side exterior + interior-room visibility + front-blocked faces."""
    n_f = mesh.n_faces
    if n_f == 0:
        empty = np.zeros(0, dtype=bool)
        return {
            "ok": empty,
            "front_visible": empty,
            "front_blocked": empty,
            "buried_strict": empty,
            "guard_origins": np.zeros((0, 3), dtype=np.float64),
            "guard_dirs": np.zeros((0, 3), dtype=np.float64),
        }

    pos_m = np.asarray(mesh.positions, dtype=np.float64) * float(unit_scale_m)
    center_m = 0.5 * (pos_m.min(axis=0) + pos_m.max(axis=0))
    pos_c = pos_m - center_m
    fv = np.asarray(mesh.face_v, dtype=np.int64)
    fn = face_normals(pos_c, fv, np.ones(n_f, dtype=bool))
    pts = pos_c[fv]
    areas = 0.5 * np.linalg.norm(
        np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1
    )
    ok = (areas > 1e-10) & (np.linalg.norm(fn, axis=1) > 0.5)
    ok_ids = np.flatnonzero(ok)

    fmat = np.asarray(mesh.face_material, dtype=np.int64)
    trans_mats = _transparent_mat_mask(mesh.materials)
    is_glass = np.zeros(n_f, dtype=bool)
    valid_m = (fmat >= 0) & (fmat < len(trans_mats))
    is_glass[valid_m] = trans_mats[fmat[valid_m]]

    caster = EmbreeCaster(pos_c, fv[ok_ids])

    # 1. Direct normal-side obstruction test on all 7 BARY points FIRST (narrows candidates cleanly!)
    front_vis = np.zeros(n_f, dtype=bool)
    back_vis = np.zeros(n_f, dtype=bool)
    front_blocked = np.zeros(n_f, dtype=bool)
    cand = np.zeros(n_f, dtype=bool)

    guard_origs: list[np.ndarray] = []
    guard_dirs_list: list[np.ndarray] = []
    b_lo = pos_c.min(axis=0) if len(pos_c) else np.zeros(3)
    b_hi = pos_c.max(axis=0) if len(pos_c) else np.zeros(3)
    radius = float(np.linalg.norm(0.5 * (b_hi - b_lo))) + 2.0

    if len(ok_ids) > 0:
        samp = np.einsum("sb,fbk->fsk", BARY, pts[ok_ids])  # (O, 7, 3)
        n_s = samp.shape[1]
        n_rep = np.repeat(fn[ok_ids][:, None, :], n_s, axis=1).reshape(-1, 3)

        # +normal front test
        orig_n = samp.reshape(-1, 3) + 0.004 * n_rep
        ht_n, hd_n = caster.first_hit(orig_n, n_rep)
        ht_n2 = ht_n.reshape(len(ok_ids), n_s)
        hd_n2 = hd_n.reshape(len(ok_ids), n_s)
        hit_glass2 = np.zeros_like(ht_n2, dtype=bool)
        same_n2 = np.zeros_like(ht_n2, dtype=bool)
        vh = ht_n2 >= 0
        if vh.any():
            hit_f = ok_ids[ht_n2[vh]]
            hit_glass2[vh] = is_glass[hit_f]
            src_n = np.repeat(fn[ok_ids][:, None, :], n_s, axis=1)[vh]
            dots_n = np.einsum("ij,ij->i", src_n, fn[hit_f])
            same_n2[vh] = dots_n > 0.85

        blocked_ok = ((ht_n2 >= 0) & (~hit_glass2) & (hd_n2 < float(front_block_dist_m))).all(axis=1)
        same_normal_blocked_ok = blocked_ok & ((same_n2 & (hd_n2 < float(front_block_dist_m))).sum(axis=1) >= 5)

        # -normal back test (only needed where blocked_ok is True!)
        b_idx = np.flatnonzero(blocked_ok & (~is_glass[ok_ids]))
        both_blocked_ok = np.zeros(len(ok_ids), dtype=bool)
        if len(b_idx) > 0:
            n_b = np.repeat(fn[ok_ids[b_idx]][:, None, :], n_s, axis=1).reshape(-1, 3)
            orig_b = samp[b_idx].reshape(-1, 3) - 0.004 * n_b
            ht_b, hd_b = caster.first_hit(orig_b, -n_b)
            ht_b2 = ht_b.reshape(len(b_idx), n_s)
            hd_b2 = hd_b.reshape(len(b_idx), n_s)
            both_blocked_ok[b_idx] = ((ht_b2 >= 0) & (hd_b2 < float(front_block_dist_m))).all(axis=1)

        front_blocked[ok_ids] = blocked_ok

        # Compute whole-building reachable-air buried mask so open-air narrow louvers/balustrades/stairs are NEVER flagged
        whole_vis = compute_whole_building_visibility(
            mesh,
            floor_bands_m=floor_bands_m,
            unit_scale_m=unit_scale_m,
        )
        whole_buried_ok = np.asarray(whole_vis["buried_cavity"], dtype=bool)[ok_ids]
        cand[ok_ids] = (~is_glass[ok_ids]) & (same_normal_blocked_ok | (blocked_ok & whole_buried_ok))

        # 2. Exterior sphere viewpoints ONLY on candidate faces (zero false deletions of real outer/louver faces)
        cand_local = np.flatnonzero(cand[ok_ids])
        if len(cand_local) > 0:
            ext_dirs = fib_dirs(128)
            for s_idx in range(n_s):
                need_more = ~front_vis[ok_ids[cand_local]]
                rem = cand_local[need_more]
                if len(rem) == 0:
                    break
                rem_src = ok_ids[rem]
                sp_all = samp[rem, s_idx, :]
                for start in range(0, len(rem), 4096):
                    sp = sp_all[start:start + 4096]
                    src_chunk = rem_src[start:start + 4096]
                    for d_chunk in np.array_split(ext_dirs, 4):
                        nd = len(d_chunk)
                        orig = np.repeat(sp, nd, axis=0) + 0.003 * np.tile(d_chunk, (len(sp), 1))
                        dirs = np.tile(d_chunk, (len(sp), 1))
                        ht, _ = caster.first_hit(orig, dirs)
                        miss = ht < 0
                        if miss.any():
                            hit_ids = src_chunk[np.flatnonzero(miss) // nd]
                            used_dirs = dirs[miss]
                            dots = np.einsum("ij,ij->i", used_dirs, fn[hit_ids])
                            front_vis[hit_ids[dots > 0.0]] = True

        # 3. Walkable interior rooms + interior probes (strict front-hit)
        if len(pos_c) > 0 and cand.any():
            grid_o = pos_c.min(axis=0) - 0.5
            grid_hi = pos_c.max(axis=0) + 0.5
            vox = 0.5
            nx = max(3, int(np.ceil((grid_hi[0] - grid_o[0]) / vox)))
            ny = max(3, int(np.ceil((grid_hi[1] - grid_o[1]) / vox)))
            nz = max(3, int(np.ceil((grid_hi[2] - grid_o[2]) / vox)))
            room_voxels = _validate_room_seed_voxels(
                pos_c,
                fv,
                fn,
                ok & (~is_glass),
                caster,
                grid_o,
                (nx, ny, nz),
                vox,
                np.zeros(3, dtype=np.float64),
            )
            int_probes: list[np.ndarray] = []
            for ix, iy, iz in room_voxels:
                cx = float(grid_o[0]) + (ix + 0.5) * vox
                cy = float(grid_o[1]) + (iy + 0.5) * vox
                cz = float(grid_o[2]) + (iz + 0.5) * vox
                for dz in (0.0, 0.9, 1.8):
                    int_probes.append(np.array([cx, cy, cz + dz], dtype=np.float64))

            # 3b. Run un-subsampled viewpoints.interior_probes across 256 dirs (exact parity with facade_integrity interior_b_mask)
            probes_all_c = None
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
                probes_all_c = (probes_all_in + probe_cen_in) * INCH_TO_METRE - center_m
                int_dirs_256 = viewpoints.outside_directions(256)
                for i in range(0, len(probes_all_c), 512):
                    pb = probes_all_c[i:i + 512]
                    orig = np.repeat(pb, len(int_dirs_256), axis=0)
                    dirs = np.tile(int_dirs_256, (len(pb), 1))
                    ht, _ = caster.first_hit(orig, dirs)
                    valid = ht >= 0
                    if valid.any():
                        hit_f = ok_ids[ht[valid]]
                        front_vis[hit_f] = True

            if int_probes:
                p_arr = np.asarray(int_probes, dtype=np.float64)
                if len(p_arr) > 9000:
                    step = max(1, len(p_arr) // 9000)
                    p_arr = p_arr[::step]
                int_dirs = fib_dirs(48)
                for i in range(0, len(p_arr), 512):
                    pb = p_arr[i:i + 512]
                    orig = np.repeat(pb, len(int_dirs), axis=0)
                    dirs = np.tile(int_dirs, (len(pb), 1))
                    ht, _ = caster.first_hit(orig, dirs)
                    valid = ht >= 0
                    if valid.any():
                        hit_f = ok_ids[ht[valid]]
                        dots = np.einsum("ij,ij->i", dirs[valid], fn[hit_f])
                        front_vis[hit_f[dots < 0.0]] = True
                g_sub = p_arr[::max(1, len(p_arr) // 300)]
                g_dirs = fib_dirs(16)
                guard_origs.append(np.repeat(g_sub, len(g_dirs), axis=0))
                guard_dirs_list.append(np.tile(g_dirs, (len(g_sub), 1)))
            if probes_all_c is not None and len(probes_all_c) > 0:
                gp_sub = probes_all_c[::max(1, len(probes_all_c) // 300)]
                g_dirs = fib_dirs(16)
                guard_origs.append(np.repeat(gp_sub, len(g_dirs), axis=0))
                guard_dirs_list.append(np.tile(g_dirs, (len(gp_sub), 1)))

        # Exterior orthographic guard rays (26 dirs covering full bounding box)
        ext_g_dirs = fib_dirs(26)
        grid_pts = []
        for u_t in np.linspace(-radius * 0.75, radius * 0.75, 10):
            for v_t in np.linspace(-radius * 0.75, radius * 0.75, 10):
                grid_pts.append((u_t, v_t))
        for d_vec in ext_g_dirs:
            ref = np.array([0.0, 0.0, 1.0]) if abs(d_vec[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
            uu = np.cross(ref, d_vec)
            uu /= np.linalg.norm(uu)
            vv = np.cross(d_vec, uu)
            pts_o = [(-d_vec * radius + u_t * uu + v_t * vv) for (u_t, v_t) in grid_pts]
            guard_origs.append(np.asarray(pts_o, dtype=np.float64))
            guard_dirs_list.append(np.repeat(d_vec[None, :], len(pts_o), axis=0))

    guard_o = np.vstack(guard_origs) if guard_origs else np.zeros((0, 3), dtype=np.float64)
    guard_d = np.vstack(guard_dirs_list) if guard_dirs_list else np.zeros((0, 3), dtype=np.float64)

    keep_vis = front_vis | (~cand)
    buried_strict = cand & (~front_vis)
    return {
        "ok": ok,
        "front_visible": keep_vis,
        "front_blocked": front_blocked,
        "buried_strict": buried_strict,
        "guard_origins": guard_o,
        "guard_dirs": guard_d,
        "center_m": center_m,
    }


def purge_buried_inner_shells_and_partitions(
    mesh: MeshData,
    *,
    floor_bands_m: list[tuple[str, float, float]] | None = None,
    unit_scale_m: float = 1.0,
    front_block_dist_m: float = 0.25,
    max_passes: int = 2,
) -> tuple[MeshData, dict[str, int]]:
    """Strip buried double-shells, internal wall cavities, and unhit partitions under guard."""
    cur = mesh
    total_removed = 0
    total_restored = 0
    passes_run = 0

    for _ in range(max(1, int(max_passes))):
        passes_run += 1
        vis = _compute_front_strict_visibility(
            cur,
            floor_bands_m=floor_bands_m,
            unit_scale_m=unit_scale_m,
            front_block_dist_m=front_block_dist_m,
        )
        drop = vis["buried_strict"].copy()
        if not drop.any():
            break

        # Regression guard: ensure no guarded exterior or interior ray newly misses or hits wrong depth
        pos_c = np.asarray(cur.positions, dtype=np.float64) * float(unit_scale_m) - vis["center_m"]
        fv = np.asarray(cur.face_v, dtype=np.int64)
        fn = face_normals(pos_c, fv, np.ones(cur.n_faces, dtype=bool))
        g_o = vis["guard_origins"]
        g_d = vis["guard_dirs"]

        restored = 0
        if len(g_o) > 0:
            base_caster = EmbreeCaster(pos_c, fv)
            ht_base, hd_base = base_caster.first_hit(g_o, g_d)
            had_hit = ht_base >= 0

            # Protect any ray hit that is needed when kept mesh misses or exposes >0.5m void
            kept_idx = np.flatnonzero(~drop)
            if len(kept_idx) == 0:
                break
            kept_caster = EmbreeCaster(pos_c, fv[kept_idx])
            ht_kept, hd_kept = kept_caster.first_hit(g_o, g_d)

            with np.errstate(invalid="ignore"):
                diff_hd = np.where((ht_kept >= 0) & had_hit, hd_kept - hd_base, 0.0)
            exposed = had_hit & ((ht_kept < 0) | (diff_hd > 0.35))
            if exposed.any():
                # Check if the new hit is a flipped backface when the base was valid
                re_hit_front = np.ones(len(g_o), dtype=bool)
                kh = exposed & (ht_kept >= 0)
                if kh.any():
                    kh_f = kept_idx[ht_kept[kh]]
                    re_hit_front[kh] = np.einsum("ij,ij->i", g_d[kh], fn[kh_f]) < 0.0
                must_restore_rays = exposed & ((ht_kept < 0) | (~re_hit_front) | (diff_hd > 0.35))
                restore_faces = np.unique(ht_base[must_restore_rays])
                restore_faces = restore_faces[restore_faces >= 0]
                if len(restore_faces) > 0:
                    actually_restored = drop[restore_faces].sum()
                    drop[restore_faces] = False
                    restored = int(actually_restored)

        n_drop = int(drop.sum())
        total_restored += restored
        if n_drop == 0:
            break
        cur, _ = remove_faces(cur, drop)
        cur, _ = compact_mesh(cur, {})
        total_removed += n_drop

    return cur, {
        "removed": total_removed,
        "restored_by_guard": total_restored,
        "passes": passes_run,
    }


def _add_closed_prism_from_poly2d(
    poly: Polygon,
    z_lo: float,
    z_hi: float,
    mat_idx_top: int,
    mat_idx_side: int,
    mat_idx_bot: int,
    out_positions: list[list[float]],
    out_uvs: list[list[float]],
    out_normals: list[list[float]],
    out_fv: list[list[int]],
    out_fvt: list[list[int]],
    out_fvn: list[list[int]],
    out_fmat: list[int],
    *,
    include_top: bool = True,
    include_bot: bool = True,
    add_side_wall_fn: Any = None,
) -> int:
    """Append clean closed prism triangles (top/bottom earcut + perimeter vertical walls)."""
    added = 0
    if poly.is_empty or poly.area < 1e-5:
        return 0
    # Slice top/bottom cap cleanly without diagonals if interior holes exist
    caps = _slice_polygon_hole_free(poly)
    for cap in caps:
        coords = list(cap.exterior.coords)[:-1]
        if len(coords) < 3:
            continue
        pts2 = np.asarray(coords, dtype=np.float64)
        tris = mapbox_earcut.triangulate_float64(pts2, np.array([len(pts2)], dtype=np.uint32))
        if len(tris) < 3:
            continue
        tris = tris.reshape(-1, 3)
        for z_val, nz, mi in ((z_hi, 1.0, mat_idx_top), (z_lo, -1.0, mat_idx_bot)):
            if nz > 0 and not include_top:
                continue
            if nz < 0 and not include_bot:
                continue
            v_base = len(out_positions)
            vt_base = len(out_uvs)
            n_idx = len(out_normals)
            out_normals.append([0.0, 0.0, nz])
            for x, y in coords:
                out_positions.append([float(x), float(y), float(z_val)])
                out_uvs.append([float(x), float(y)])
            for a, b, c in tris:
                p0, p1, p2 = pts2[a], pts2[b], pts2[c]
                cr = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
                tri_i = [a, b, c] if ((cr > 0) == (nz > 0)) else [a, c, b]
                out_fv.append([v_base + k for k in tri_i])
                out_fvt.append([vt_base + k for k in tri_i])
                out_fvn.append([n_idx, n_idx, n_idx])
                out_fmat.append(mi)
                added += 1

    # Perimeter vertical side walls
    rings = [list(poly.exterior.coords)] + [list(r.coords) for r in poly.interiors]
    # Ensure CCW for exterior (+area -> outward normal = right-hand of edge tangent)
    for ring_idx, ring in enumerate(rings):
        if len(ring) < 4:
            continue
        r2 = ring[:-1]
        # compute signed area
        sa = sum(r2[i][0] * r2[(i + 1) % len(r2)][1] - r2[(i + 1) % len(r2)][0] * r2[i][1] for i in range(len(r2)))
        is_ext = (ring_idx == 0)
        if (is_ext and sa < 0) or ((not is_ext) and sa > 0):
            r2 = list(reversed(r2))
        for i in range(len(r2)):
            x0, y0 = r2[i]
            x1, y1 = r2[(i + 1) % len(r2)]
            dx, dy = x1 - x0, y1 - y0
            elen = math.hypot(dx, dy)
            if elen < 1e-5:
                continue
            if add_side_wall_fn is not None and not add_side_wall_fn(x0, y0, x1, y1):
                continue
            nx_e, ny_e = dy / elen, -dx / elen
            v_b = len(out_positions)
            vt_b = len(out_uvs)
            n_i = len(out_normals)
            out_normals.append([nx_e, ny_e, 0.0])
            out_positions.extend([
                [float(x0), float(y0), float(z_lo)],
                [float(x1), float(y1), float(z_lo)],
                [float(x1), float(y1), float(z_hi)],
                [float(x0), float(y0), float(z_hi)],
            ])
            out_uvs.extend([
                [0.0, float(z_lo)],
                [float(elen), float(z_lo)],
                [float(elen), float(z_hi)],
                [0.0, float(z_hi)],
            ])
            out_fv.append([v_b + 0, v_b + 1, v_b + 2])
            out_fvt.append([vt_b + 0, vt_b + 1, vt_b + 2])
            out_fvn.append([n_i, n_i, n_i])
            out_fmat.append(mat_idx_side)
            out_fv.append([v_b + 0, v_b + 2, v_b + 3])
            out_fvt.append([vt_b + 0, vt_b + 2, vt_b + 3])
            out_fvn.append([n_i, n_i, n_i])
            out_fmat.append(mat_idx_side)
            added += 2
    return added


def _append_geometry_to_mesh(
    mesh: MeshData,
    extra_pos: list[list[float]],
    extra_uvs: list[list[float]],
    extra_norms: list[list[float]],
    extra_fv: list[list[int]],
    extra_fvt: list[list[int]],
    extra_fvn: list[list[int]],
    extra_fmat: list[int],
) -> MeshData:
    if not extra_fv:
        return mesh
    out = copy.deepcopy(mesh)
    v_off = len(out.positions)
    vt_off = len(out.uvs)
    vn_off = len(out.normals)
    out.positions = np.vstack([out.positions, np.asarray(extra_pos, dtype=np.float64)])
    if len(extra_uvs) > 0:
        if len(out.uvs) > 0:
            out.uvs = np.vstack([out.uvs, np.asarray(extra_uvs, dtype=np.float64)])
        else:
            out.uvs = np.asarray(extra_uvs, dtype=np.float64)
    if len(extra_norms) > 0:
        if len(out.normals) > 0:
            out.normals = np.vstack([out.normals, np.asarray(extra_norms, dtype=np.float64)])
        else:
            out.normals = np.asarray(extra_norms, dtype=np.float64)

    efv = np.asarray(extra_fv, dtype=np.int64) + v_off
    efvt = np.asarray(extra_fvt, dtype=np.int64)
    efvt = np.where(efvt >= 0, efvt + vt_off, -1)
    efvn = np.asarray(extra_fvn, dtype=np.int64)
    efvn = np.where(efvn >= 0, efvn + vn_off, -1)
    out.face_v = np.vstack([out.face_v, efv])
    out.face_vt = np.vstack([out.face_vt, efvt])
    out.face_vn = np.vstack([out.face_vn, efvn])
    out.face_material = np.concatenate([out.face_material, np.asarray(extra_fmat, dtype=np.int64)])
    max_line = int(out.face_line.max()) + 1 if len(out.face_line) > 0 else 1
    out.face_line = np.concatenate([out.face_line, np.arange(max_line, max_line + len(efv), dtype=np.int64)])
    return out


def build_roof_ledge_cover(
    mesh: MeshData,
    *,
    z_level_m: float = 30.0,
    slab_thickness_m: float = 0.25,
    d_outer: float = -11.86,
    d_inner: float = -13.28,
    normal_xy: tuple[float, float] = (0.316228, 0.948683),
    material_name: str = "minecraft_concrete_white_-1",
) -> tuple[MeshData, int]:
    """Seal the open roof trough between the Z=30 outer parapet and recessed upper wall."""
    if mesh.n_faces == 0:
        return mesh, 0
    nx, ny = float(normal_xy[0]), float(normal_xy[1])
    nlen = math.hypot(nx, ny)
    nx /= nlen
    ny /= nlen
    # Tangent vector pointing along increasing X
    tx, ty = ny, -nx
    if tx < 0:
        tx, ty = -tx, -ty

    pos = np.asarray(mesh.positions, dtype=np.float64)
    fv = np.asarray(mesh.face_v, dtype=np.int64)
    fn = face_normals(pos, fv, np.ones(mesh.n_faces, dtype=bool))
    pts = pos[fv]
    zc = pts[:, :, 2].mean(axis=1)
    zmax_f = pts[:, :, 2].max(axis=1)
    zmin_f = pts[:, :, 2].min(axis=1)

    # Measure tangent extent of the outer parapet at Z <= z_level_m + 0.05 reaching Z ~ z_level_m
    para_t: list[float] = []
    for fi in range(mesh.n_faces):
        if abs(fn[fi, 2]) > 0.25:
            continue
        if abs(fn[fi, 0] * nx + fn[fi, 1] * ny) < 0.90:
            continue
        c = pts[fi].mean(axis=0)
        d = nx * c[0] + ny * c[1]
        if abs(d - d_outer) < 0.15 and zmax_f[fi] >= z_level_m - 0.15 and zmin_f[fi] <= z_level_m + 0.05:
            t_v = tx * pts[fi, :, 0] + ty * pts[fi, :, 1]
            para_t.extend([float(t_v.min()), float(t_v.max())])

    if not para_t:
        return mesh, 0
    t_lo = min(para_t)
    t_hi = max(para_t)
    # Limit cover strip to main Z=30 roof trough where recessed upper wall starts around Z=30..33.5
    t_hi = min(t_hi, 47.0)  # avoids overlapping East louver corner if parapet extends past X~40.75
    if t_hi - t_lo < 0.5:
        return mesh, 0

    d_lo = min(d_outer, d_inner)
    d_hi = max(d_outer, d_inner)
    # Build full gutter rectangle in world XY from (t_lo..t_hi, d_lo..d_hi)
    corners_td = [(t_lo, d_lo), (t_hi, d_lo), (t_hi, d_hi), (t_lo, d_hi)]
    corners_xy = [(t * tx + d * nx, t * ty + d * ny) for (t, d) in corners_td]
    gutter_poly = Polygon(corners_xy)

    # Subtract already-present solid roofs/lids/walls spanning above Z = z_level_m - 0.05 in Z=[z_level-0.05, z_level+0.6]
    existing_geoms = []
    for fi in range(mesh.n_faces):
        if fn[fi, 2] > 0.90 and z_level_m - 0.15 <= zc[fi] <= z_level_m + 0.65:
            p2 = Polygon(pts[fi, :, :2])
            if p2.is_valid and p2.area > 1e-6 and p2.intersects(gutter_poly):
                existing_geoms.append(p2)
        elif abs(fn[fi, 2]) < 0.2 and zmin_f[fi] <= z_level_m + 0.1 and zmax_f[fi] >= z_level_m + 0.5:
            # Vertical column/wall rising through the trough
            p2 = Polygon(pts[fi, :, :2]).buffer(0.02, join_style=2)
            if p2.is_valid and p2.intersects(gutter_poly):
                existing_geoms.append(p2)

    missing = gutter_poly
    if existing_geoms:
        u_ex = unary_union(existing_geoms).buffer(0.005, join_style=2)
        missing = gutter_poly.difference(u_ex)

    pieces = [
        p for p in (list(missing.geoms) if hasattr(missing, "geoms") else [missing])
        if (not p.is_empty) and p.area >= 0.04
    ]
    if not pieces:
        return mesh, 0

    mat_idx = (
        mesh.materials.index(material_name)
        if material_name in mesh.materials
        else 0
    )
    extra_pos: list[list[float]] = []
    extra_uvs: list[list[float]] = []
    extra_norms: list[list[float]] = []
    extra_fv: list[list[int]] = []
    extra_fvt: list[list[int]] = []
    extra_fvn: list[list[int]] = []
    extra_fmat: list[int] = []
    added = 0
    for p in pieces:
        ps = p.simplify(0.005, preserve_topology=True)
        sub = list(ps.geoms) if hasattr(ps, "geoms") else [ps]
        for q in sub:
            if q.is_empty or q.area < 0.04:
                continue
            added += _add_closed_prism_from_poly2d(
                q,
                z_level_m - float(slab_thickness_m),
                z_level_m,
                mat_idx,
                mat_idx,
                mat_idx,
                extra_pos,
                extra_uvs,
                extra_norms,
                extra_fv,
                extra_fvt,
                extra_fvn,
                extra_fmat,
            )
    if added == 0:
        return mesh, 0
    return _append_geometry_to_mesh(
        mesh, extra_pos, extra_uvs, extra_norms, extra_fv, extra_fvt, extra_fvn, extra_fmat
    ), added


def extend_overhang_facade_to_base(
    mesh: MeshData,
    *,
    z_overhang: float = 4.75,
    z_base: float = 2.00,
    x_wing_max: float = 38.05,
    y_wing_min: float = -36.05,
    default_material: str = "minecraft_concrete_white_-1",
) -> tuple[MeshData, int]:
    """Extend the cantilevered West-North wing walls & chamfered bay at Z=4.75 down to Z=2.00."""
    if mesh.n_faces == 0:
        return mesh, 0
    pos = np.asarray(mesh.positions, dtype=np.float64)
    fv = np.asarray(mesh.face_v, dtype=np.int64)
    fmat = np.asarray(mesh.face_material, dtype=np.int64)
    fn = face_normals(pos, fv, np.ones(mesh.n_faces, dtype=bool))
    pts = pos[fv]
    zc = pts[:, :, 2].mean(axis=1)

    wing_clip = shapely_box(-100.0, float(y_wing_min), float(x_wing_max), 100.0)

    # 1. Capture Z=4.75 underside slab AND Z=4.75..6.0 structural footprint in West-North wing
    u_geoms = []
    for fi in range(mesh.n_faces):
        if fn[fi, 2] < -0.90 and abs(zc[fi] - z_overhang) <= 0.10:
            p2 = Polygon(pts[fi, :, :2])
            if p2.is_valid and p2.area > 1e-6:
                c2 = p2.intersection(wing_clip)
                if not c2.is_empty and c2.area > 1e-6:
                    u_geoms.append(c2)
    if not u_geoms:
        return mesh, 0

    overhang_poly = unary_union(u_geoms).buffer(0.01, join_style=2).buffer(-0.01, join_style=2)
    # Fill small interior open-bottom bays inside the overhang perimeter (e.g. chamfered bay hole)
    op_list = list(overhang_poly.geoms) if hasattr(overhang_poly, "geoms") else [overhang_poly]
    closed_polys = []
    for gp in op_list:
        if gp.is_empty or gp.area < 0.25:
            continue
        kept_holes = [r for r in gp.interiors if Polygon(r).area >= 6.0]
        closed_polys.append(Polygon(gp.exterior.coords, kept_holes))
    if not closed_polys:
        return mesh, 0
    overhang_poly = unary_union(closed_polys)

    # 2. Ground footprint (Z=2.0..2.2) + south of y_wing_min so walls land flush onto ground walls
    g_geoms = [shapely_box(-100.0, -100.0, 100.0, float(y_wing_min) + 0.05)]
    for fi in range(mesh.n_faces):
        if abs(fn[fi, 2]) > 0.90 and abs(zc[fi] - z_base) <= 0.15:
            p2 = Polygon(pts[fi, :, :2])
            if p2.is_valid and p2.area > 1e-6:
                g_geoms.append(p2)
    ground_union = unary_union(g_geoms).buffer(0.02, join_style=2)

    skirt = overhang_poly.difference(ground_union)
    pieces = [
        p for p in (list(skirt.geoms) if hasattr(skirt, "geoms") else [skirt])
        if (not p.is_empty) and p.area >= 0.5
    ]
    if not pieces:
        return mesh, 0

    # Sample nearby wall material along Z=4.75..7.5 perimeter
    wall_samples: list[tuple[float, float, int]] = []
    for fi in range(mesh.n_faces):
        if abs(fn[fi, 2]) < 0.2 and z_overhang - 0.05 <= zc[fi] <= z_overhang + 2.5:
            c = pts[fi].mean(axis=0)
            if c[0] <= x_wing_max + 0.2 and c[1] >= y_wing_min - 0.2:
                wall_samples.append((float(c[0]), float(c[1]), int(fmat[fi])))

    default_idx = (
        mesh.materials.index(default_material)
        if default_material in mesh.materials
        else 0
    )

    def _edge_exposed(x0: float, y0: float, x1: float, y1: float) -> bool:
        mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        dx, dy = x1 - x0, y1 - y0
        elen = math.hypot(dx, dy)
        if elen < 1e-4:
            return False
        # Outward check slightly past edge midpoint (both sides check against ground/east terrace)
        nx_e, ny_e = dy / elen, -dx / elen
        probe_out = Polygon([
            (mx + nx_e * 0.15 - 0.02, my + ny_e * 0.15 - 0.02),
            (mx + nx_e * 0.15 + 0.02, my + ny_e * 0.15 - 0.02),
            (mx + nx_e * 0.15 + 0.02, my + ny_e * 0.15 + 0.02),
            (mx + nx_e * 0.15 - 0.02, my + ny_e * 0.15 + 0.02),
        ])
        if probe_out.intersects(ground_union):
            return False
        # Do not place wall across East covered walkway cutoff line X = x_wing_max unless abutting air
        if mx >= x_wing_max - 0.08:
            return False
        return True

    extra_pos: list[list[float]] = []
    extra_uvs: list[list[float]] = []
    extra_norms: list[list[float]] = []
    extra_fv: list[list[int]] = []
    extra_fvt: list[list[int]] = []
    extra_fvn: list[list[int]] = []
    extra_fmat: list[int] = []
    added = 0
    for p in pieces:
        ps = p.simplify(0.008, preserve_topology=True)
        sub = list(ps.geoms) if hasattr(ps, "geoms") else [ps]
        for q in sub:
            if q.is_empty or q.area < 0.5:
                continue
            added += _add_closed_prism_from_poly2d(
                q,
                float(z_base),
                float(z_overhang),
                default_idx,
                default_idx,
                default_idx,
                extra_pos,
                extra_uvs,
                extra_norms,
                extra_fv,
                extra_fvt,
                extra_fvn,
                extra_fmat,
                include_top=False,  # Z=4.75 slab above already forms the interior floor
                include_bot=True,
                add_side_wall_fn=_edge_exposed,
            )
    if added == 0:
        return mesh, 0
    return _append_geometry_to_mesh(
        mesh, extra_pos, extra_uvs, extra_norms, extra_fv, extra_fvt, extra_fvn, extra_fmat
    ), added


def _plane_basis(n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Compute right-handed orthonormal (u, v) on the plane so u x v = +n."""
    n = np.asarray(n, dtype=np.float64)
    n /= np.linalg.norm(n)
    if abs(n[2]) < 0.85:
        # Vertical / near-vertical plane: v tracks world +Z!
        u = np.cross(np.array([0.0, 0.0, 1.0]), n)
        if np.linalg.norm(u) < 1e-6:
            u = np.array([1.0, 0.0, 0.0])
        else:
            u /= np.linalg.norm(u)
        v = np.cross(n, u)
    else:
        # Horizontal / gently sloped roof/floor: u tracks world +X!
        v = np.cross(n, np.array([1.0, 0.0, 0.0]))
        if np.linalg.norm(v) < 1e-6:
            v = np.array([0.0, 1.0, 0.0])
        else:
            v /= np.linalg.norm(v)
        u = np.cross(v, n)
    u /= np.linalg.norm(u)
    v /= np.linalg.norm(v)
    return u, v


def _clean_ring_coords(coords: list[tuple[float, float]], tol_cos: float = 0.999975) -> list[tuple[float, float]]:
    """Remove consecutive duplicates (<0.3mm) and near-collinear intermediate vertices (~0.4 deg)."""
    pts = list(coords[:-1]) if len(coords) >= 2 and coords[0] == coords[-1] else list(coords)
    # Remove near-duplicate adjacent vertices
    dedup: list[tuple[float, float]] = []
    for p in pts:
        if not dedup or math.hypot(p[0] - dedup[-1][0], p[1] - dedup[-1][1]) > 0.0003:
            dedup.append(p)
    if len(dedup) >= 2 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) <= 0.0003:
        dedup.pop()
    if len(dedup) < 3:
        return []
    # Iteratively drop collinear vertices
    changed = True
    cur = dedup
    while changed and len(cur) >= 3:
        changed = False
        nxt: list[tuple[float, float]] = []
        m = len(cur)
        for i in range(m):
            a = cur[i - 1]
            b = cur[i]
            c = cur[(i + 1) % m]
            dx1, dy1 = b[0] - a[0], b[1] - a[1]
            dx2, dy2 = c[0] - b[0], c[1] - b[1]
            l1 = math.hypot(dx1, dy1)
            l2 = math.hypot(dx2, dy2)
            if l1 < 0.0003 or l2 < 0.0003:
                changed = True
                continue
            dot = (dx1 * dx2 + dy1 * dy2) / (l1 * l2)
            if dot > tol_cos:
                changed = True
                continue
            nxt.append(b)
        cur = nxt
    return cur if len(cur) >= 3 else []


def _slice_polygon_hole_free(poly: Polygon) -> list[Polygon]:
    """Decompose a 2D polygon with holes into clean rectilinear-cut hole-free polygons (0 diagonals)."""
    if poly.is_empty or poly.area < 1e-6:
        return []
    if len(poly.interiors) == 0:
        return [poly]

    queue: list[Polygon] = [poly]
    out: list[Polygon] = []
    for _pass in range(4):
        if not queue:
            break
        next_queue: list[Polygon] = []
        for cur in queue:
            if cur.is_empty or cur.area < 1e-6:
                continue
            if len(cur.interiors) == 0:
                out.append(cur)
                continue
            minx, miny, maxx, maxy = cur.bounds
            pad = 0.5
            # Alternate horizontal V-cuts -> vertical U-cuts -> centroid cuts
            if _pass % 2 == 0:
                v_cuts = sorted({miny - pad, maxy + pad} | {
                    b for h in cur.interiors for b in (h.bounds[1], h.bounds[3]) if miny + 1e-5 < b < maxy - 1e-5
                })
                if len(v_cuts) <= 2:
                    v_cuts = [miny - pad, 0.5 * (miny + maxy), maxy + pad]
                boxes = [shapely_box(minx - pad, v_cuts[i], maxx + pad, v_cuts[i + 1]) for i in range(len(v_cuts) - 1)]
            else:
                u_cuts = sorted({minx - pad, maxx + pad} | {
                    b for h in cur.interiors for b in (h.bounds[0], h.bounds[2]) if minx + 1e-5 < b < maxx - 1e-5
                })
                if len(u_cuts) <= 2:
                    u_cuts = [minx - pad, 0.5 * (minx + maxx), maxx + pad]
                boxes = [shapely_box(u_cuts[i], miny - pad, u_cuts[i + 1], maxy + pad) for i in range(len(u_cuts) - 1)]

            for bx in boxes:
                part = cur.intersection(bx)
                plist = list(part.geoms) if hasattr(part, "geoms") else [part]
                for p in plist:
                    if p.is_empty or not isinstance(p, Polygon) or p.area < 1e-6:
                        continue
                    if len(p.interiors) == 0:
                        out.append(p)
                    else:
                        next_queue.append(p)
        queue = next_queue

    # Any stubborn remaining piece falls back gracefully to triangulating via mapbox_earcut below
    for rem in queue:
        if rem.is_empty or rem.area < 1e-6:
            continue
        out.append(rem)
    return out


def _fit_planar_uv(
    uv_pts: np.ndarray,
    t2d_pts: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Fit 2x3 affine matrix mapping [u, v, 1] -> [utex, vtex] robustly from largest triangles."""
    if len(uv_pts) == 0:
        return np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    # Select up to 64 largest non-degenerate triangles for median/LS stability
    A_list = []
    bu_list = []
    bv_list = []
    # t2d_pts is (K, 3, 2), uv_pts is (K, 3, 2)
    areas = 0.5 * np.abs(
        (t2d_pts[:, 1, 0] - t2d_pts[:, 0, 0]) * (t2d_pts[:, 2, 1] - t2d_pts[:, 0, 1])
        - (t2d_pts[:, 2, 0] - t2d_pts[:, 0, 0]) * (t2d_pts[:, 1, 1] - t2d_pts[:, 0, 1])
    )
    order = np.argsort(-areas)[:64]
    for idx in order:
        if areas[idx] < 1e-6:
            continue
        p = t2d_pts[idx]
        t = uv_pts[idx]
        # Solve per-triangle affine map and pick median gradient across triangles
        M = np.column_stack([p, np.ones(3, dtype=np.float64)])
        try:
            cu = np.linalg.solve(M, t[:, 0])
            cv = np.linalg.solve(M, t[:, 1])
            A_list.append(cu)
            bu_list.append(cv)
        except np.linalg.LinAlgError:
            continue
    if not A_list:
        return np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    return np.median(np.vstack(A_list), axis=0), np.median(np.vstack(bu_list), axis=0)


def rebuild_clean_architectural_polygons(
    mesh: MeshData,
    *,
    normal_tol_deg: float = 0.35,
    plane_tol_m: float = 0.0006,
    simplify_tol_m: float = 0.0003,
    snap_buffer_m: float = 0.0,
) -> tuple[CleanPolyMesh, MeshData, dict[str, int]]:
    """Cluster coplanar same-material faces, union via Shapely 2D, slice holes orthogonally,
    simplify collinear vertices, and emit BOTH native CleanPolyMesh (quads/n-gons) and
    sliver-free triangulated MeshData."""
    n_f = mesh.n_faces
    if n_f == 0:
        empty_poly = CleanPolyMesh(
            name=mesh.name,
            positions=np.zeros((0, 3), dtype=np.float64),
            uvs=np.zeros((0, 2), dtype=np.float64),
            normals=np.zeros((0, 3), dtype=np.float64),
            faces_v=[],
            faces_vt=[],
            faces_vn=[],
            face_material=np.zeros(0, dtype=np.int64),
            materials=list(mesh.materials),
            mtllib=mesh.mtllib,
            coord_decimals=mesh.coord_decimals,
            units=mesh.units,
        )
        return empty_poly, copy.deepcopy(mesh), {"planes": 0, "polys": 0, "tris": 0}

    pos = np.asarray(mesh.positions, dtype=np.float64)
    uvs_in = np.asarray(mesh.uvs, dtype=np.float64) if len(mesh.uvs) > 0 else np.zeros((0, 2), dtype=np.float64)
    fv = np.asarray(mesh.face_v, dtype=np.int64)
    fvt = np.asarray(mesh.face_vt, dtype=np.int64)
    fmat = np.asarray(mesh.face_material, dtype=np.int64)
    fn = face_normals(pos, fv, np.ones(n_f, dtype=bool))
    pts = pos[fv]
    areas = 0.5 * np.linalg.norm(
        np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1
    )
    valid_ids = np.flatnonzero((areas > 1e-8) & (np.linalg.norm(fn, axis=1) > 0.5))

    cos_tol = math.cos(math.radians(float(normal_tol_deg)))

    # Group faces by material -> sort by plane normal + offset for fast clustering within normal_tol_deg & plane_tol_m
    by_mat: dict[int, list[int]] = {}
    for fi in valid_ids.tolist():
        by_mat.setdefault(int(fmat[fi]), []).append(fi)

    planes: list[tuple[int, np.ndarray, float, list[int]]] = []
    # Spatial hash cell step to avoid O(N^2) cluster scan across large planes
    ang_cell = max(0.005, math.sin(math.radians(float(normal_tol_deg))) * 2.0)
    d_cell = max(0.01, float(plane_tol_m) * 2.5)

    for mi, fids in by_mat.items():
        # Sub-cluster using quantized (nx, ny, nz, d) buckets + neighbor probe
        buckets: dict[tuple[int, int, int, int], list[int]] = {}
        local_clusters: list[tuple[np.ndarray, float, float, list[int]]] = []  # (n_sum, d_area_sum, area_sum, faces)
        # Process larger faces first so dominant architectural normal anchors the plane!
        fids_sorted = sorted(fids, key=lambda f: -float(areas[f]))
        for fi in fids_sorted:
            n_f0 = fn[fi]
            c_f0 = pts[fi].mean(axis=0)
            a_f0 = float(areas[fi])
            d_f0 = float(np.dot(n_f0, c_f0))
            bx = int(round(n_f0[0] / ang_cell))
            by = int(round(n_f0[1] / ang_cell))
            bz = int(round(n_f0[2] / ang_cell))
            bd = int(round(d_f0 / d_cell))

            best_cid = -1
            best_dist = float("inf")
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for dd in (-1, 0, 1):
                            for cid in buckets.get((bx + dx, by + dy, bz + dz, bd + dd), ()):
                                n_sum, d_w, a_sum, _ = local_clusters[cid]
                                n_cur = n_sum / np.linalg.norm(n_sum)
                                if float(np.dot(n_cur, n_f0)) < cos_tol:
                                    continue
                                d_cur = d_w / a_sum
                                # All vertices must lie close to the cluster plane!
                                max_dev = float(np.max(np.abs(pts[fi] @ n_cur - d_cur)))
                                if max_dev <= plane_tol_m * 1.5:
                                    off = abs(float(np.dot(n_cur, c_f0)) - d_cur)
                                    if off <= plane_tol_m and off < best_dist:
                                        best_dist = off
                                        best_cid = cid
            if best_cid >= 0:
                n_sum, d_w, a_sum, c_faces = local_clusters[best_cid]
                n_cur = n_sum / np.linalg.norm(n_sum)
                n_sum = n_sum + n_f0 * a_f0
                d_w = d_w + float(np.dot(n_cur, c_f0)) * a_f0
                local_clusters[best_cid] = (n_sum, d_w, a_sum + a_f0, c_faces)
                c_faces.append(fi)
            else:
                cid = len(local_clusters)
                local_clusters.append((n_f0 * a_f0, d_f0 * a_f0, a_f0, [fi]))
                buckets.setdefault((bx, by, bz, bd), []).append(cid)

        for n_sum, d_w, a_sum, c_faces in local_clusters:
            n_unit = n_sum / np.linalg.norm(n_sum)
            planes.append((mi, n_unit, float(d_w / a_sum), c_faces))

    # Build deduplicated vertex/UV/normal pools cleanly
    pos_list: list[list[float]] = []
    uv_list: list[list[float]] = []
    norm_list: list[list[float]] = []
    vert_map: dict[tuple[int, int, int], int] = {}

    def _get_vert(p3: np.ndarray) -> int:
        kx = int(round(p3[0] * 10000.0))
        ky = int(round(p3[1] * 10000.0))
        kz = int(round(p3[2] * 10000.0))
        key = (kx, ky, kz)
        idx = vert_map.get(key)
        if idx is None:
            idx = len(pos_list)
            pos_list.append([kx / 10000.0, ky / 10000.0, kz / 10000.0])
            vert_map[key] = idx
        return idx

    def _valid_snapped_tri(vv3: list[int]) -> bool:
        if len(set(vv3)) < 3:
            return False
        q0 = np.asarray(pos_list[vv3[0]], dtype=np.float64)
        q1 = np.asarray(pos_list[vv3[1]], dtype=np.float64)
        q2 = np.asarray(pos_list[vv3[2]], dtype=np.float64)
        cr3 = np.cross(q1 - q0, q2 - q0)
        clen = float(np.linalg.norm(cr3))
        if clen < 1e-7:
            return False
        e0 = float(np.linalg.norm(q1 - q0))
        e1 = float(np.linalg.norm(q2 - q1))
        e2 = float(np.linalg.norm(q0 - q2))
        max_e = max(e0, e1, e2)
        if max_e < 1e-6:
            return False
        alt = clen / max_e
        if alt < 0.0005 and (max_e / max(alt, 1e-12)) > 60.0:
            return False
        return True

    poly_fv: list[list[int]] = []
    poly_fvt: list[list[int]] = []
    poly_fvn: list[list[int]] = []
    poly_fmat: list[int] = []

    tri_fv: list[list[int]] = []
    tri_fvt: list[list[int]] = []
    tri_fvn: list[list[int]] = []
    tri_fmat: list[int] = []

    has_uvs = len(uvs_in) > 0

    for mi, n_unit, d_val, fids in planes:
        u_ax, v_ax = _plane_basis(n_unit)
        p3_arr = pts[fids]  # (K, 3, 3)
        u2_arr = np.einsum("fki,i->fk", p3_arr, u_ax)
        v2_arr = np.einsum("fki,i->fk", p3_arr, v_ax)
        t2d = np.stack([u2_arr, v2_arr], axis=2)  # (K, 3, 2)

        geoms = []
        uv_tris = []
        t2d_tris = []
        for idx_k, fi in enumerate(fids):
            poly = Polygon([(t2d[idx_k, 0, 0], t2d[idx_k, 0, 1]), (t2d[idx_k, 1, 0], t2d[idx_k, 1, 1]), (t2d[idx_k, 2, 0], t2d[idx_k, 2, 1])])
            if poly.is_valid and poly.area > 1e-6:
                geoms.append(poly)
                if has_uvs and (fvt[fi] >= 0).all():
                    uv_tris.append(uvs_in[fvt[fi]])
                    t2d_tris.append(t2d[idx_k])
        if not geoms:
            continue

        merged = unary_union(geoms)
        if not merged.is_valid:
            merged = merged.buffer(0)
        if snap_buffer_m > 0:
            merged = merged.buffer(snap_buffer_m, join_style=2).buffer(-snap_buffer_m, join_style=2)
        if merged.is_empty:
            continue

        cu, cv = _fit_planar_uv(
            np.asarray(uv_tris, dtype=np.float64) if uv_tris else np.zeros((0, 3, 2)),
            np.asarray(t2d_tris, dtype=np.float64) if t2d_tris else np.zeros((0, 3, 2)),
        )

        n_idx = len(norm_list)
        norm_list.append([float(n_unit[0]), float(n_unit[1]), float(n_unit[2])])

        g_list = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
        for gp in g_list:
            if gp.is_empty or not isinstance(gp, Polygon) or gp.area < 1e-6:
                continue
            gp_s = gp.simplify(float(simplify_tol_m), preserve_topology=True)
            s_list = list(gp_s.geoms) if hasattr(gp_s, "geoms") else [gp_s]
            for sp in s_list:
                if sp.is_empty or not isinstance(sp, Polygon) or sp.area < 1e-6:
                    continue
                for hf in _slice_polygon_hole_free(sp):
                    hf_s = hf.simplify(float(simplify_tol_m), preserve_topology=True)
                    h_list = list(hf_s.geoms) if hasattr(hf_s, "geoms") else [hf_s]
                    for qp in h_list:
                        if qp.is_empty or not isinstance(qp, Polygon) or qp.area < 1e-6:
                            continue
                        if len(qp.interiors) > 0:
                            # Rare fallback if residual interior hole remained: earcut directly into clean tris
                            ext = _clean_ring_coords(list(qp.exterior.coords))
                            if len(ext) < 3:
                                continue
                            all_v = list(ext)
                            rings_end = [len(ext)]
                            for ir in qp.interiors:
                                hc = _clean_ring_coords(list(ir.coords))
                                if len(hc) >= 3:
                                    all_v.extend(hc)
                                    rings_end.append(len(all_v))
                            verts2 = np.asarray(all_v, dtype=np.float64)
                            tris = mapbox_earcut.triangulate_float64(verts2, np.asarray(rings_end, dtype=np.uint32))
                            if len(tris) < 3:
                                continue
                            tris = tris.reshape(-1, 3)
                            v_idxs = []
                            vt_idxs = []
                            for u2, v2 in all_v:
                                p3 = u2 * u_ax + v2 * v_ax + d_val * n_unit
                                v_idxs.append(_get_vert(p3))
                                ut = cu[0] * u2 + cu[1] * v2 + cu[2]
                                vt = cv[0] * u2 + cv[1] * v2 + cv[2]
                                vt_idxs.append(len(uv_list))
                                uv_list.append([float(ut), float(vt)])
                            for a, b, c in tris:
                                p0, p1, p2 = all_v[a], all_v[b], all_v[c]
                                cr = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
                                if abs(cr) < 1e-9:
                                    continue
                                ord3 = [a, b, c] if cr > 0 else [a, c, b]
                                vv3 = [v_idxs[k] for k in ord3]
                                if not _valid_snapped_tri(vv3):
                                    continue
                                vtt3 = [vt_idxs[k] for k in ord3]
                                vnn3 = [n_idx, n_idx, n_idx]
                                poly_fv.append(vv3)
                                poly_fvt.append(vtt3)
                                poly_fvn.append(vnn3)
                                poly_fmat.append(mi)
                                tri_fv.append(vv3)
                                tri_fvt.append(vtt3)
                                tri_fvn.append(vnn3)
                                tri_fmat.append(mi)
                            continue

                        ext = _clean_ring_coords(list(qp.exterior.coords))
                        if len(ext) < 3:
                            continue
                        # Ensure CCW in (u, v) so normal points along u x v = +n_unit
                        sa = sum(ext[i][0] * ext[(i + 1) % len(ext)][1] - ext[(i + 1) % len(ext)][0] * ext[i][1] for i in range(len(ext)))
                        if sa < 0:
                            ext = list(reversed(ext))
                        v_idxs = []
                        vt_idxs = []
                        for u2, v2 in ext:
                            p3 = u2 * u_ax + v2 * v_ax + d_val * n_unit
                            vi = _get_vert(p3)
                            v_idxs.append(vi)
                            ut = cu[0] * u2 + cu[1] * v2 + cu[2]
                            vt = cv[0] * u2 + cv[1] * v2 + cv[2]
                            vt_idxs.append(len(uv_list))
                            uv_list.append([float(ut), float(vt)])
                        # Guard against degenerate mapped vertex duplicates after 0.1mm quantization
                        if len(set(v_idxs)) < 3:
                            continue

                        # Triangulate identical clean ring via earcut for Engine V2 & GLB
                        verts2 = np.asarray(ext, dtype=np.float64)
                        tris = mapbox_earcut.triangulate_float64(verts2, np.array([len(ext)], dtype=np.uint32))
                        if len(tris) < 3:
                            continue
                        tris = tris.reshape(-1, 3)

                        valid_tris = []
                        for a, b, c in tris:
                            p0, p1, p2 = ext[a], ext[b], ext[c]
                            cr = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
                            if abs(cr) < 1e-8:
                                continue
                            ord3 = [a, b, c] if cr > 0 else [a, c, b]
                            vv3 = [v_idxs[k] for k in ord3]
                            if not _valid_snapped_tri(vv3):
                                continue
                            valid_tris.append((vv3, [vt_idxs[k] for k in ord3]))
                        if not valid_tris:
                            continue

                        poly_fv.append(v_idxs)
                        poly_fvt.append(vt_idxs)
                        poly_fvn.append([n_idx] * len(v_idxs))
                        poly_fmat.append(mi)

                        for vv3, vtt3 in valid_tris:
                            tri_fv.append(vv3)
                            tri_fvt.append(vtt3)
                            tri_fvn.append([n_idx, n_idx, n_idx])
                            tri_fmat.append(mi)

    pos_arr = np.asarray(pos_list, dtype=np.float64) if pos_list else np.zeros((0, 3), dtype=np.float64)
    uv_arr = np.asarray(uv_list, dtype=np.float64) if uv_list else np.zeros((0, 2), dtype=np.float64)
    norm_arr = np.asarray(norm_list, dtype=np.float64) if norm_list else np.zeros((0, 3), dtype=np.float64)

    clean_poly = CleanPolyMesh(
        name=mesh.name,
        positions=pos_arr,
        uvs=uv_arr,
        normals=norm_arr,
        faces_v=poly_fv,
        faces_vt=poly_fvt,
        faces_vn=poly_fvn,
        face_material=np.asarray(poly_fmat, dtype=np.int64),
        materials=list(mesh.materials),
        mtllib=mesh.mtllib,
        coord_decimals=mesh.coord_decimals,
        units=mesh.units,
    )
    tri_mesh = MeshData(
        name=mesh.name,
        positions=pos_arr.copy(),
        uvs=uv_arr.copy(),
        normals=norm_arr.copy(),
        face_v=np.asarray(tri_fv, dtype=np.int64) if tri_fv else np.zeros((0, 3), dtype=np.int64),
        face_vt=np.asarray(tri_fvt, dtype=np.int64) if tri_fvt else np.zeros((0, 3), dtype=np.int64),
        face_vn=np.asarray(tri_fvn, dtype=np.int64) if tri_fvn else np.zeros((0, 3), dtype=np.int64),
        face_material=np.asarray(tri_fmat, dtype=np.int64),
        face_line=np.arange(1, len(tri_fv) + 1, dtype=np.int64),
        materials=list(mesh.materials),
        mtllib=mesh.mtllib,
        coord_decimals=mesh.coord_decimals,
        sig_digits=mesh.sig_digits,
        units=mesh.units,
    )
    return clean_poly, tri_mesh, {
        "planes": len(planes),
        "verts": len(pos_arr),
        "polys": len(poly_fv),
        "tris": len(tri_fv),
    }
