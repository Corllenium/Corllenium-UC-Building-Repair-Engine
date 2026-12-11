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
    face_groups: list[str] | None = None


def _fmt_num(x: float, decimals: int) -> str:
    s = f"{x:.{decimals}f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def write_polygonal_obj(mesh: CleanPolyMesh, path: Path) -> None:
    """Write a native polygonal Wavefront OBJ preserving quads, n-gons, and smooth pillar groups."""
    d = max(int(mesh.coord_decimals), 1)
    out = [f"# {mesh.name}"]
    if mesh.mtllib:
        out.append(f"mtllib {mesh.mtllib}")
    out.append(f"o {mesh.name}")
    out += ["v " + " ".join(_fmt_num(float(c), d) for c in p) for p in mesh.positions]
    out += ["vt " + " ".join(_fmt_num(float(c), 6) for c in t) for t in mesh.uvs]
    out += ["vn " + " ".join(_fmt_num(float(c), 6) for c in n) for n in mesh.normals]

    groups = mesh.face_groups
    order = sorted(
        range(len(mesh.faces_v)),
        key=lambda f: (groups[f] if groups is not None and f < len(groups) else "", int(mesh.face_material[f]), f),
    )
    current = -2
    cur_grp = None
    cur_smooth = None
    for f in order:
        grp = groups[f] if groups is not None and f < len(groups) else None
        if grp and grp != cur_grp:
            out.append(f"g {grp}")
            want_smooth = "SMOOTH" in grp.upper()
            if cur_smooth != want_smooth:
                out.append("s 1" if want_smooth else "s off")
                cur_smooth = want_smooth
            cur_grp = grp
            current = -2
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


class _ChunkedEmbreeCaster:
    """Memory-bounded EmbreeCaster wrapper that chunks large ray batches."""

    def __init__(self, positions: np.ndarray, face_v: np.ndarray, chunk_size: int = 131072) -> None:
        self._inner = EmbreeCaster(positions, face_v)
        self._chunk = int(chunk_size)

    def any_hit(self, origins: np.ndarray, directions: np.ndarray) -> np.ndarray:
        n = len(origins)
        if n <= self._chunk:
            return self._inner.any_hit(origins, directions)
        out = np.empty(n, dtype=bool)
        for s in range(0, n, self._chunk):
            e = min(n, s + self._chunk)
            out[s:e] = self._inner.any_hit(origins[s:e], directions[s:e])
        return out

    def first_hit(self, origins: np.ndarray, directions: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        n = len(origins)
        if n <= self._chunk:
            return self._inner.first_hit(origins, directions)
        ht_out = np.empty(n, dtype=np.int64)
        hd_out = np.empty(n, dtype=np.float64)
        for s in range(0, n, self._chunk):
            e = min(n, s + self._chunk)
            ht, hd = self._inner.first_hit(origins[s:e], directions[s:e])
            ht_out[s:e] = ht
            hd_out[s:e] = hd
        return ht_out, hd_out


def _protect_axis_quad_pairs(
    pos: np.ndarray,
    fv: np.ndarray,
    fn: np.ndarray,
    fmat: np.ndarray,
    drop: np.ndarray,
) -> int:
    """Protect diagonal quad partners on axis-aligned walls so half-quads are never deleted."""
    diag_buckets: dict[tuple[Any, ...], list[int]] = {}
    for fi in range(len(fv)):
        n = fn[fi]
        ax = int(np.argmax(np.abs(n)))
        if abs(float(n[ax])) <= 0.999:
            continue
        sgn = 1 if float(n[ax]) > 0.0 else -1
        key_plane = (ax, sgn, int(fmat[fi]))
        tri = fv[fi]
        for k in range(3):
            va, vb = int(tri[k]), int(tri[(k + 1) % 3])
            pa, pb = pos[va], pos[vb]
            e = pb - pa
            el = float(np.linalg.norm(e))
            if el <= 1e-4:
                continue
            u = np.abs(e / el)
            if float(np.max(u)) >= 0.995:
                continue
            qa = (int(round(float(pa[0]) * 10000.0)), int(round(float(pa[1]) * 10000.0)), int(round(float(pa[2]) * 10000.0)))
            qb = (int(round(float(pb[0]) * 10000.0)), int(round(float(pb[1]) * 10000.0)), int(round(float(pb[2]) * 10000.0)))
            ekey = (key_plane, (qa, qb) if qa <= qb else (qb, qa))
            diag_buckets.setdefault(ekey, []).append(fi)

    protected = 0
    for fids in diag_buckets.values():
        if len(fids) < 2:
            continue
        if any(not bool(drop[fi]) for fi in fids):
            for fi in fids:
                if bool(drop[fi]):
                    drop[fi] = False
                    protected += 1
    return protected


def _compute_front_strict_visibility(
    mesh: MeshData,
    *,
    floor_bands_m: list[tuple[str, float, float]] | None = None,
    unit_scale_m: float = 1.0,
    front_block_dist_m: float = 0.25,
    include_all_whole_buried: bool = False,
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

    # Compute whole-building reachable-air buried mask FIRST before holding caster & huge ray arrays
    # in memory simultaneously (keeps Embree commit memory peak low on 400k+ tri meshes).
    import gc

    whole_vis = compute_whole_building_visibility(
        mesh,
        floor_bands_m=floor_bands_m,
        unit_scale_m=unit_scale_m,
    )
    whole_buried_all = np.asarray(whole_vis["buried_cavity"], dtype=bool)
    del whole_vis
    gc.collect()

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

    caster = _ChunkedEmbreeCaster(pos_c, fv[ok_ids])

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

        whole_buried_ok = whole_buried_all[ok_ids]
        if include_all_whole_buried:
            cand[ok_ids] = (~is_glass[ok_ids]) & (same_normal_blocked_ok | whole_buried_ok | blocked_ok)
        else:
            cand[ok_ids] = (~is_glass[ok_ids]) & (same_normal_blocked_ok | (blocked_ok & whole_buried_ok))

        # 2. Exterior sphere viewpoints ONLY on candidate faces (zero false deletions of real outer/louver faces)
        cand_local = np.flatnonzero(cand[ok_ids])
        if len(cand_local) > 0:
            ext_dirs = fib_dirs(64) if len(cand_local) > 90000 else fib_dirs(128)
            s_limit = min(n_s, 5) if len(cand_local) > 90000 else n_s
            for s_idx in range(s_limit):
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
            include_all_whole_buried=True,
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


def _greedy_merge_hole_free_polys(polys: list[Polygon], max_n: int = 64) -> list[Polygon]:
    """Re-merge adjacent hole-free polygons on the same plane when their union stays hole-free."""
    cur = [p for p in polys if (not p.is_empty) and p.area >= 1e-6 and len(p.interiors) == 0]
    if len(cur) < 2 or len(cur) > max_n:
        return list(polys)
    changed = True
    while changed and len(cur) >= 2:
        changed = False
        for i in range(len(cur)):
            pi = cur[i]
            bi = pi.bounds
            merged_pair = False
            for j in range(i + 1, len(cur)):
                pj = cur[j]
                bj = pj.bounds
                if bj[2] < bi[0] - 1e-4 or bj[0] > bi[2] + 1e-4 or bj[3] < bi[1] - 1e-4 or bj[1] > bi[3] + 1e-4:
                    continue
                if not pi.intersects(pj.buffer(5e-4, join_style=2)):
                    continue
                u = unary_union([pi, pj])
                if not u.is_valid:
                    u = u.buffer(0)
                if isinstance(u, Polygon) and (not u.is_empty) and len(u.interiors) == 0 and u.area >= 1e-6:
                    u_clean = u.simplify(1e-4, preserve_topology=True)
                    if isinstance(u_clean, Polygon) and len(u_clean.interiors) == 0:
                        u = u_clean
                    cur[i] = u
                    cur.pop(j)
                    changed = True
                    merged_pair = True
                    break
            if merged_pair:
                break
    return cur


def _split_binary_hole_free(cur: Polygon, depth: int = 0) -> list[Polygon]:
    """Recursively split a polygon at ONE hole boundary axis at a time until 0 interiors remain."""
    if cur.is_empty or cur.area < 1e-6:
        return []
    if len(cur.interiors) == 0:
        return [cur]
    if depth >= 28:
        return [cur]

    minx, miny, maxx, maxy = cur.bounds
    pad = 0.5
    hole = max(cur.interiors, key=lambda r: Polygon(r).area)
    hx0, hy0, hx1, hy1 = hole.bounds

    cand_cuts: list[tuple[Polygon, Polygon]] = []
    for cx in (hx0, hx1):
        if minx + 1e-5 < cx < maxx - 1e-5:
            cand_cuts.append((
                shapely_box(minx - pad, miny - pad, cx, maxy + pad),
                shapely_box(cx, miny - pad, maxx + pad, maxy + pad),
            ))
    for cy in (hy0, hy1):
        if miny + 1e-5 < cy < maxy - 1e-5:
            cand_cuts.append((
                shapely_box(minx - pad, miny - pad, maxx + pad, cy),
                shapely_box(minx - pad, cy, maxx + pad, maxy + pad),
            ))

    best_score: tuple[int, int, int] | None = None
    best_parts: list[Polygon] | None = None
    orig_holes = len(cur.interiors)
    for box_a, box_b in cand_cuts:
        parts: list[Polygon] = []
        for bx in (box_a, box_b):
            part = cur.intersection(bx)
            for p in _geom_to_polys(part, min_area=1e-6):
                parts.append(p)
        if not parts:
            continue
        tot_holes = sum(len(p.interiors) for p in parts)
        if len(parts) < 2 and tot_holes >= orig_holes:
            continue
        score = (tot_holes, len(parts), sum(len(p.exterior.coords) for p in parts))
        if best_score is None or score < best_score:
            best_score = score
            best_parts = parts

    if best_parts is None:
        mx, my = 0.5 * (hx0 + hx1), 0.5 * (hy0 + hy1)
        for bx_pair in (
            (shapely_box(minx - pad, miny - pad, mx, maxy + pad), shapely_box(mx, miny - pad, maxx + pad, maxy + pad)),
            (shapely_box(minx - pad, miny - pad, maxx + pad, my), shapely_box(minx - pad, my, maxx + pad, maxy + pad)),
        ):
            parts = []
            for bx in bx_pair:
                parts.extend(_geom_to_polys(cur.intersection(bx), min_area=1e-6))
            tot_holes = sum(len(p.interiors) for p in parts)
            if parts and (len(parts) >= 2 or tot_holes < orig_holes):
                best_parts = parts
                break

    if best_parts is None:
        return [cur]

    out: list[Polygon] = []
    for p in best_parts:
        if len(p.interiors) == 0:
            out.append(p)
        else:
            out.extend(_split_binary_hole_free(p, depth + 1))
    return out


def _slice_polygon_hole_free(poly: Polygon) -> list[Polygon]:
    """Decompose a 2D polygon with holes via minimal binary splitting + adjacent re-merge (0 diagonals)."""
    if poly.is_empty or poly.area < 1e-6:
        return []
    if len(poly.interiors) == 0:
        return [poly]

    parts = _split_binary_hole_free(poly, depth=0)
    if all(len(p.interiors) == 0 for p in parts):
        return _greedy_merge_hole_free_polys(parts)
    return parts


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
            merged = _safe_snap_close(merged, float(snap_buffer_m))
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
                    h_list = list(hf.geoms) if hasattr(hf, "geoms") else [hf]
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


def purge_raw_buried_and_cavity_faces(
    mesh: MeshData,
    *,
    floor_bands_m: list[tuple[str, float, float]] | None = None,
    unit_scale_m: float = 1.0,
    front_block_dist_m: float = 0.35,
    max_passes: int = 2,
    include_all_whole_buried: bool = False,
) -> tuple[MeshData, dict[str, int]]:
    """Strip buried inner wall/column cavity faces and hidden block-stack plates from clean RAW."""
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
            include_all_whole_buried=bool(include_all_whole_buried),
        )
        # Purge faces that failed BOTH exterior sky exposure AND interior room probe exposure
        # and are occluded/buried inside walls, beams, columns, or closed louver stacks.
        import gc

        drop = vis["buried_strict"].copy()
        center_m = vis["center_m"]
        g_o = vis["guard_origins"]
        g_d = vis["guard_dirs"]
        del vis
        gc.collect()
        if not drop.any():
            break

        pos_c = np.asarray(cur.positions, dtype=np.float64) * float(unit_scale_m) - center_m
        fv = np.asarray(cur.face_v, dtype=np.int64)
        fn = face_normals(pos_c, fv, np.ones(cur.n_faces, dtype=bool))

        # Protect ALL faces classified as EXP_OUTSIDE by 128-dir double-sided exposure
        # so zero outer facade/louver/trim triangles are ever deleted.
        from engine.vis.exposure import EXP_OUTSIDE, classify_exposure, compute_side_exposure

        pos_c_in = pos_c / INCH_TO_METRE
        tri_e = pos_c_in[fv]
        ok_e = np.linalg.norm(np.cross(tri_e[:, 1] - tri_e[:, 0], tri_e[:, 2] - tri_e[:, 0]), axis=1) > 1e-8
        front_e, back_e = compute_side_exposure(
            pos_c_in, fv, ok_e, caster_factory=_ChunkedEmbreeCaster, n_dirs=128
        )
        ext_class = classify_exposure(front_e + back_e, ok_e)
        drop[ext_class == EXP_OUTSIDE] = False
        if include_all_whole_buried:
            from engine.validate import sampling, viewpoints, visibility

            cur_in = copy.deepcopy(cur)
            cur_in.positions = np.asarray(cur.positions, dtype=np.float64) * float(unit_scale_m) / INCH_TO_METRE
            cur_in.units = "inches"
            m_r, _ = sampling.recentred(cur_in)
            caster_v = visibility.build_caster(m_r)
            probes_eye = viewpoints.interior_probes(
                m_r, eye=63.0, headroom=80.0, grid=39.37, caster=caster_v
            )
            room_hits = np.zeros(cur.n_faces, dtype=np.int64)
            if len(probes_eye) > 0:
                probes_all = np.vstack([
                    probes_eye,
                    probes_eye + np.array([0.0, 0.0, -36.0]),
                    probes_eye + np.array([0.0, 0.0, +30.0]),
                ])
                r_dirs = viewpoints.outside_directions(256)
                cb_r = EmbreeCaster(m_r.positions, m_r.face_v)
                for _rs in range(0, len(probes_all), 1500):
                    pb = probes_all[_rs:_rs + 1500]
                    hf, _ = cb_r.first_hit(
                        np.repeat(pb, len(r_dirs), axis=0),
                        np.tile(r_dirs, (len(pb), 1)),
                    )
                    vh = hf[hf >= 0]
                    if len(vh):
                        np.add.at(room_hits, vh, 1)
                del cb_r, probes_all
            del caster_v, m_r, probes_eye, cur_in
            gc.collect()
            drop[room_hits > 0] = False
        fmat_cur = np.asarray(cur.face_material, dtype=np.int64)
        _protect_axis_quad_pairs(pos_c, fv, fn, fmat_cur, drop)
        if not drop.any():
            break

        restored = 0
        if len(g_o) > 0:
            base_caster = _ChunkedEmbreeCaster(pos_c, fv)
            ht_base, hd_base = base_caster.first_hit(g_o, g_d)
            had_hit = ht_base >= 0
            kept_idx = np.flatnonzero(~drop)
            if len(kept_idx) == 0:
                break
            kept_caster = _ChunkedEmbreeCaster(pos_c, fv[kept_idx])
            ht_kept, hd_kept = kept_caster.first_hit(g_o, g_d)
            with np.errstate(invalid="ignore"):
                diff_hd = np.where((ht_kept >= 0) & had_hit, hd_kept - hd_base, 0.0)
            exposed = had_hit & ((ht_kept < 0) | (diff_hd > 0.30))
            if exposed.any():
                re_hit_front = np.ones(len(g_o), dtype=bool)
                kh = exposed & (ht_kept >= 0)
                if kh.any():
                    kh_f = kept_idx[ht_kept[kh]]
                    re_hit_front[kh] = np.einsum("ij,ij->i", g_d[kh], fn[kh_f]) < 0.0
                must_restore = exposed & ((ht_kept < 0) | (~re_hit_front) | (diff_hd > 0.30))
                restore_faces = np.unique(ht_base[must_restore])
                restore_faces = restore_faces[restore_faces >= 0]
                if len(restore_faces) > 0:
                    actually_restored = int(drop[restore_faces].sum())
                    drop[restore_faces] = False
                    restored = actually_restored
                    restored += _protect_axis_quad_pairs(pos_c, fv, fn, fmat_cur, drop)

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


def _canonical_unoriented_normal(n: np.ndarray) -> tuple[np.ndarray, float]:
    """Return canonical unit normal (first dominant component positive) and sign wrt input."""
    nx, ny, nz = float(n[0]), float(n[1]), float(n[2])
    sign = 1.0
    if abs(nx) >= abs(ny) and abs(nx) >= abs(nz):
        if nx < 0.0:
            sign = -1.0
    elif abs(ny) >= abs(nx) and abs(ny) >= abs(nz):
        if ny < 0.0:
            sign = -1.0
    elif nz < 0.0:
        sign = -1.0
    return np.array([nx * sign, ny * sign, nz * sign], dtype=np.float64), sign


def _geom_to_polys(geom: Any, min_area: float = 1e-6) -> list[Polygon]:
    out: list[Polygon] = []
    if geom is None or geom.is_empty:
        return out
    items = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
    for g in items:
        if hasattr(g, "geoms"):
            out.extend(_geom_to_polys(g, min_area=min_area))
        elif isinstance(g, Polygon) and (not g.is_empty) and g.area >= min_area:
            out.append(g)
    return out


def _safe_snap_close(geom: Any, snap_buffer_m: float) -> Any:
    """Close sub-millimetre gaps without ever collapsing narrow valid polygons to empty."""
    if geom is None or geom.is_empty or snap_buffer_m <= 0.0:
        return geom
    out_parts: list[Polygon] = []
    for comp in _geom_to_polys(geom):
        closed = comp.buffer(float(snap_buffer_m), join_style=2, mitre_limit=5.0).buffer(
            -float(snap_buffer_m), join_style=2, mitre_limit=5.0
        )
        if not closed.is_valid:
            closed = closed.buffer(0)
        c_polys = _geom_to_polys(closed)
        c_area = sum(p.area for p in c_polys)
        if c_polys and c_area >= 0.95 * comp.area:
            out_parts.extend(c_polys)
        else:
            out_parts.append(comp)
    if not out_parts:
        return geom
    res = out_parts[0] if len(out_parts) == 1 else unary_union(out_parts)
    if not res.is_valid:
        res = res.buffer(0)
    return res


def rebuild_clean_planar_boolean(
    mesh: MeshData,
    *,
    raw_ref: MeshData | None = None,
    normal_tol_deg: float = 0.35,
    louver_normal_tol_deg: float = 0.5,
    plane_tol_m: float = 0.0011,
    louver_plane_tol_m: float = 0.0011,
    simplify_tol_m: float = 0.0004,
    snap_buffer_m: float = 0.0005,
    unit_scale_m: float = 1.0,
) -> tuple[CleanPolyMesh, MeshData, dict[str, int]]:
    """Rebuild architectural geometry cleanly via per-plane 2D Shapely boolean operations.

    Features:
    - Groups coplanar faces across materials & opposite orientations on canonical planes.
    - Resolves coplanar cross-material and back-to-back overlaps via pure 2D Shapely difference()
      so zero diagonal triangle clipping and zero z-fighting occur.
    - Seals sub-mm micro-seams on axis-aligned walls and auto-fills any small interior hole that
      was solid in raw_ref (zero spurious punched holes or horizontal strip cuts).
    - Uses slightly looser tolerances for tall angled vertical louver fins so curved columns merge
      full-height without mid-column horizontal breaks.
    """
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
            face_groups=[],
        )
        return empty_poly, copy.deepcopy(mesh), {"planes": 0, "polys": 0, "tris": 0, "holes_autofilled": 0}

    pos = np.asarray(mesh.positions, dtype=np.float64)
    uvs_in = np.asarray(mesh.uvs, dtype=np.float64) if len(mesh.uvs) > 0 else np.zeros((0, 2), dtype=np.float64)
    fv = np.asarray(mesh.face_v, dtype=np.int64)
    fvt = np.asarray(mesh.face_vt, dtype=np.int64)
    fmat = np.asarray(mesh.face_material, dtype=np.int64)
    fn = face_normals(pos, fv, np.ones(n_f, dtype=bool))
    pts = pos[fv]
    areas = 0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1)
    valid_ids = np.flatnonzero((areas > 1e-8) & (np.linalg.norm(fn, axis=1) > 0.5))

    # Compute fast exterior + front exposure weights so outer/finish surfaces always win 2D overlap priority
    pos_c = pos * float(unit_scale_m)
    pos_c = pos_c - 0.5 * (pos_c.min(axis=0) + pos_c.max(axis=0))
    caster_vis = EmbreeCaster(pos_c, fv[valid_ids]) if len(valid_ids) > 0 else None
    face_vis_score = np.zeros(n_f, dtype=np.float64)
    if caster_vis is not None:
        ext_d = fib_dirs(48)
        c_mid = 0.5 * ((pos * float(unit_scale_m)).min(axis=0) + (pos * float(unit_scale_m)).max(axis=0))
        cens = pts[valid_ids].mean(axis=1) * float(unit_scale_m) - c_mid
        fn_v = fn[valid_ids]
        for start in range(0, len(valid_ids), 8192):
            cb = cens[start:start + 8192]
            nb = fn_v[start:start + 8192]
            nd = len(ext_d)
            orig = np.repeat(cb + 0.004 * nb, nd, axis=0)
            dirs = np.tile(ext_d, (len(cb), 1))
            dots = np.einsum("ij,ij->i", dirs, np.repeat(nb, nd, axis=0))
            ht, _ = caster_vis.first_hit(orig, dirs)
            sky_front = ((ht < 0) & (dots > 0.05)).reshape(len(cb), nd).sum(axis=1)
            face_vis_score[valid_ids[start:start + 8192]] = sky_front.astype(np.float64)

    # Cluster faces by unoriented geometric plane
    cos_axis = math.cos(math.radians(float(normal_tol_deg)))
    cos_louver = math.cos(math.radians(float(louver_normal_tol_deg)))
    ang_cell = max(0.015, math.sin(math.radians(float(louver_normal_tol_deg))) * 2.0)
    d_cell = max(0.015, float(louver_plane_tol_m) * 2.5)

    buckets: dict[tuple[int, int, int, int], list[int]] = {}
    geom_planes: list[list[Any]] = []  # [n_sum, c_sum, a_sum, is_angled_vert, entries[(fi, sign)]]

    for fi in sorted(valid_ids.tolist(), key=lambda f: -float(areas[f])):
        n_raw = fn[fi]
        canon_n, sign = _canonical_unoriented_normal(n_raw)
        c_f = pts[fi].mean(axis=0)
        a_f = float(areas[fi])
        d_f = float(np.dot(canon_n, c_f))
        is_axis = max(abs(canon_n[0]), abs(canon_n[1]), abs(canon_n[2])) > 0.999
        is_angled_vert = (not is_axis) and abs(canon_n[2]) < 0.05

        bx = int(round(canon_n[0] / ang_cell))
        by = int(round(canon_n[1] / ang_cell))
        bz = int(round(canon_n[2] / ang_cell))
        bd = int(round(d_f / d_cell))

        cos_req = cos_louver if is_angled_vert else cos_axis
        ptol_req = louver_plane_tol_m if is_angled_vert else plane_tol_m

        best_pid = -1
        best_dist = float("inf")
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for dd in (-1, 0, 1):
                        for pid in buckets.get((bx + dx, by + dy, bz + dz, bd + dd), ()):
                            n_sum, c_sum, a_sum, p_angled, p_entries = geom_planes[pid]
                            if p_angled != is_angled_vert:
                                continue
                            n_cur = n_sum / np.linalg.norm(n_sum)
                            if float(np.dot(n_cur, canon_n)) < cos_req:
                                continue
                            d_cur = float(np.dot(n_cur, c_sum / a_sum))
                            max_dev = float(np.max(np.abs(pts[fi] @ n_cur - d_cur)))
                            if max_dev <= min(ptol_req * 1.25, 0.00135):
                                off = abs(float(np.dot(n_cur, c_f)) - d_cur)
                                if off <= ptol_req and off < best_dist:
                                    n_next = n_sum + canon_n * a_f
                                    n_next = n_next / np.linalg.norm(n_next)
                                    d_next = float(np.dot(n_next, (c_sum + c_f * a_f) / (a_sum + a_f)))
                                    if float(np.max(np.abs(pts[fi] @ n_next - d_next))) > 0.00135:
                                        continue
                                    if len(p_entries) <= 64:
                                        prev_fids = [pf for pf, _ in p_entries]
                                        if float(np.max(np.abs(pts[prev_fids] @ n_next - d_next))) > 0.00135:
                                            continue
                                    best_dist = off
                                    best_pid = pid

        if best_pid >= 0:
            gp = geom_planes[best_pid]
            gp[0] = gp[0] + canon_n * a_f
            gp[1] = gp[1] + c_f * a_f
            gp[2] = gp[2] + a_f
            gp[4].append((fi, 1 if sign > 0 else -1))
        else:
            pid = len(geom_planes)
            geom_planes.append([canon_n * a_f, c_f * a_f, a_f, is_angled_vert, [(fi, 1 if sign > 0 else -1)]])
            buckets.setdefault((bx, by, bz, bd), []).append(pid)

    # Pass 2: Consolidate parallel same-side planes shattered by coordinate quantization (e.g. 1..8mm drift
    # on long 35m diagonal facades or curved louver ribs) unless separated by an opposite-oriented face plane.
    plane_meta: list[dict[str, Any]] = []
    for pid, (n_sum, c_sum, a_sum, is_ang, entries) in enumerate(geom_planes):
        cn = n_sum / np.linalg.norm(n_sum)
        dc = float(np.dot(cn, c_sum / a_sum))
        f_idx = [fi for fi, _ in entries]
        p_all = pts[f_idx].reshape(-1, 3)
        ext_xyz = p_all.max(axis=0) - p_all.min(axis=0)
        span_xy = float(math.hypot(float(ext_xyz[0]), float(ext_xyz[1])))
        sgn_pos = sum(float(areas[fi]) for fi, s in entries if s > 0)
        sgn_neg = sum(float(areas[fi]) for fi, s in entries if s < 0)
        dom_sgn = 1 if sgn_pos >= sgn_neg else -1
        plane_meta.append({
            "pid": pid,
            "cn": cn,
            "d": dc,
            "area": float(a_sum),
            "is_ang": bool(is_ang),
            "span_xy": span_xy,
            "dom_sgn": dom_sgn,
            "bbox_min": p_all.min(axis=0),
            "bbox_max": p_all.max(axis=0),
        })

    merged_into = list(range(len(geom_planes)))

    def _find_p(x: int) -> int:
        while merged_into[x] != x:
            merged_into[x] = merged_into[merged_into[x]]
            x = merged_into[x]
        return x

    cos_consol_ang = math.cos(math.radians(0.6))
    cos_consol_ax = math.cos(math.radians(0.4))
    by_area_order = sorted(range(len(geom_planes)), key=lambda i: -plane_meta[i]["area"])
    for idx_i, pid_a in enumerate(by_area_order):
        if _find_p(pid_a) != pid_a:
            continue
        ma = plane_meta[pid_a]
        cos_req_c = cos_consol_ang if ma["is_ang"] else cos_consol_ax
        for pid_b in by_area_order[idx_i + 1:]:
            if _find_p(pid_b) != pid_b:
                continue
            mb = plane_meta[pid_b]
            if ma["is_ang"] != mb["is_ang"]:
                continue
            cn_a = ma["cn"]
            d_a = ma["d"]
            d_tol = 0.0031 if ma["is_ang"] else 0.0015
            if abs(mb["d"] - d_a) > d_tol:
                continue
            if float(np.dot(cn_a, mb["cn"])) < cos_req_c:
                continue
            gap_xyz = np.maximum(0.0, np.maximum(ma["bbox_min"] - mb["bbox_max"], mb["bbox_min"] - ma["bbox_max"]))
            if float(np.linalg.norm(gap_xyz)) > 0.25:
                continue
            d_lo, d_hi = min(d_a, mb["d"]), max(d_a, mb["d"])
            blocked = False
            if d_hi - d_lo > 0.001:
                for mc in plane_meta:
                    if mc["pid"] in (pid_a, pid_b):
                        continue
                    if d_lo + 0.0005 < mc["d"] < d_hi - 0.0005 and float(np.dot(cn_a, mc["cn"])) > 0.99:
                        if mc["dom_sgn"] != ma["dom_sgn"] and mc["area"] >= 0.5:
                            blocked = True
                            break
            if blocked:
                continue
            ga = geom_planes[pid_a]
            gb = geom_planes[pid_b]
            n_comb = ga[0] + gb[0]
            n_comb_len = float(np.linalg.norm(n_comb))
            if n_comb_len < 1e-12:
                continue
            n_new = n_comb / n_comb_len
            c_comb = ga[1] + gb[1]
            a_comb = ga[2] + gb[2]
            d_new = float(np.dot(n_new, c_comb / a_comb))
            cand_fids = [fi for fi, _ in ga[4]] + [fi for fi, _ in gb[4]]
            max_v_dev = float(np.max(np.abs(pts[cand_fids] @ n_new - d_new)))
            # Exact-parallel faces tolerate up to 1.505 mm (< 1.524 mm _coverage_7pt half-corridor); tilted merges stay <= 1.35 mm
            dev_limit = 0.001505 if float(np.dot(cn_a, mb["cn"])) >= 0.99999 else 0.00135
            if max_v_dev > dev_limit:
                continue
            ga[0] = n_comb
            ga[1] = c_comb
            ga[2] = a_comb
            ga[4].extend(gb[4])
            ma["cn"] = n_new
            ma["d"] = d_new
            ma["area"] += mb["area"]
            ma["span_xy"] = max(ma["span_xy"], mb["span_xy"])
            ma["bbox_min"] = np.minimum(ma["bbox_min"], mb["bbox_min"])
            ma["bbox_max"] = np.maximum(ma["bbox_max"], mb["bbox_max"])
            merged_into[pid_b] = pid_a

    geom_planes = [gp for pid, gp in enumerate(geom_planes) if merged_into[pid] == pid]

    # Pre-index raw_ref spatial hash on unoriented (canon_n, d_canon) for O(1) solid-hole check
    raw_by_plane: dict[tuple[int, int, int, int], list[int]] = {}
    raw_pts = None
    raw_fn = None
    raw_cn = None
    raw_d = None
    if raw_ref is not None and raw_ref.n_faces > 0:
        r_pos = np.asarray(raw_ref.positions, dtype=np.float64)
        r_fv = np.asarray(raw_ref.face_v, dtype=np.int64)
        raw_pts = r_pos[r_fv]
        raw_fn = face_normals(r_pos, r_fv, np.ones(raw_ref.n_faces, dtype=bool))
        raw_cn = np.zeros_like(raw_fn)
        raw_d = np.zeros(raw_ref.n_faces, dtype=np.float64)
        for ri in range(raw_ref.n_faces):
            if np.linalg.norm(raw_fn[ri]) < 0.5:
                continue
            cn, _ = _canonical_unoriented_normal(raw_fn[ri])
            raw_cn[ri] = cn
            dv = float(np.dot(cn, raw_pts[ri].mean(axis=0)))
            raw_d[ri] = dv
            key = (int(round(cn[0] / 0.04)), int(round(cn[1] / 0.04)), int(round(cn[2] / 0.04)), int(round(dv / 0.02)))
            raw_by_plane.setdefault(key, []).append(ri)

    trans_mats = _transparent_mat_mask(mesh.materials)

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
        max_e = max(
            float(np.linalg.norm(q1 - q0)),
            float(np.linalg.norm(q2 - q1)),
            float(np.linalg.norm(q0 - q2)),
        )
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
    poly_groups: list[str] = []

    tri_fv: list[list[int]] = []
    tri_fvt: list[list[int]] = []
    tri_fvn: list[list[int]] = []
    tri_fmat: list[int] = []

    has_uvs = len(uvs_in) > 0
    holes_autofilled = 0

    for n_sum, c_sum, a_sum, is_angled_vert, entries in geom_planes:
        canon_n = n_sum / np.linalg.norm(n_sum)
        d_canon = float(np.dot(canon_n, c_sum / a_sum))
        u_ax, v_ax = _plane_basis(canon_n)
        is_axis = max(abs(canon_n[0]), abs(canon_n[1]), abs(canon_n[2])) > 0.999
        is_large_angled_wall = bool(is_angled_vert) and float(a_sum) >= 12.0
        is_thin_louver = bool(is_angled_vert) and (not is_large_angled_wall)
        use_snap_close = is_axis or is_large_angled_wall
        use_hole_autofill = is_axis or is_large_angled_wall
        local_simplify_tol = float(simplify_tol_m)
        local_ring_cos = 0.99998 if is_angled_vert else 0.999993

        # Build raw_plane_union on this geometric plane if raw_ref is supplied
        raw_plane_union = None
        if raw_pts is not None:
            rk = (int(round(canon_n[0] / 0.04)), int(round(canon_n[1] / 0.04)), int(round(canon_n[2] / 0.04)), int(round(d_canon / 0.02)))
            cand_raw = []
            for dnx in (-1, 0, 1):
                for dny in (-1, 0, 1):
                    for dnz in (-1, 0, 1):
                        for ddv in (-1, 0, 1):
                            for ri in raw_by_plane.get((rk[0] + dnx, rk[1] + dny, rk[2] + dnz, rk[3] + ddv), ()):
                                if abs(float(np.dot(raw_cn[ri], canon_n))) >= cos_axis and abs(raw_d[ri] - d_canon) <= 0.015:
                                    cand_raw.append(ri)
            if cand_raw:
                rp3 = raw_pts[cand_raw]
                ru = np.einsum("fki,i->fk", rp3, u_ax)
                rv = np.einsum("fki,i->fk", rp3, v_ax)
                rgeoms = []
                for k_i in range(len(cand_raw)):
                    rp2 = Polygon([(ru[k_i, 0], rv[k_i, 0]), (ru[k_i, 1], rv[k_i, 1]), (ru[k_i, 2], rv[k_i, 2])])
                    if rp2.is_valid and rp2.area > 1e-6:
                        rgeoms.append(rp2)
                if rgeoms:
                    raw_plane_union = unary_union(rgeoms)
                    if not raw_plane_union.is_valid:
                        raw_plane_union = raw_plane_union.buffer(0)
                    raw_plane_union = _safe_snap_close(raw_plane_union, 0.001)

        # Bucket by (sign, mat_idx) within this geometric plane
        by_sm: dict[tuple[int, int], list[int]] = {}
        for fi, sgn in entries:
            by_sm.setdefault((sgn, int(fmat[fi])), []).append(fi)

        bucket_items: list[tuple[tuple[Any, ...], int, int, Any, np.ndarray, np.ndarray]] = []
        for (sgn, mi), fids in by_sm.items():
            p3_arr = pts[fids]
            u2_arr = np.einsum("fki,i->fk", p3_arr, u_ax)
            v2_arr = np.einsum("fki,i->fk", p3_arr, v_ax)
            t2d = np.stack([u2_arr, v2_arr], axis=2)

            geoms = []
            uv_tris = []
            t2d_tris = []
            vis_hits = 0.0
            tot_area = 0.0
            for idx_k, fi in enumerate(fids):
                poly = Polygon([(t2d[idx_k, 0, 0], t2d[idx_k, 0, 1]), (t2d[idx_k, 1, 0], t2d[idx_k, 1, 1]), (t2d[idx_k, 2, 0], t2d[idx_k, 2, 1])])
                if poly.is_valid and poly.area > 1e-6:
                    geoms.append(poly)
                    tot_area += float(areas[fi])
                    if face_vis_score[fi] > 0:
                        vis_hits += float(areas[fi])
                    if has_uvs and (fvt[fi] >= 0).all():
                        uv_tris.append(uvs_in[fvt[fi]])
                        t2d_tris.append(t2d[idx_k])
            if not geoms:
                continue
            merged = unary_union(geoms)
            if not merged.is_valid:
                merged = merged.buffer(0)
            if use_snap_close and snap_buffer_m > 0:
                merged = _safe_snap_close(merged, float(snap_buffer_m) * (2.0 if is_large_angled_wall else 1.0))
            if merged.is_empty:
                continue

            cu, cv = _fit_planar_uv(
                np.asarray(uv_tris, dtype=np.float64) if uv_tris else np.zeros((0, 3, 2)),
                np.asarray(t2d_tris, dtype=np.float64) if t2d_tris else np.zeros((0, 3, 2)),
            )
            mname = mesh.materials[mi].lower()
            is_finish = (
                ("littletiles_ltcolored0" in mname and abs(canon_n[2]) < 0.5)
                or ("quartz_block_top" in mname and abs(canon_n[2]) > 0.85)
            )
            not_glass = not bool(trans_mats[mi]) if 0 <= mi < len(trans_mats) else True
            # Highest priority: exterior-exposed, finish material, opaque over glass, largest area
            prio = (1 if vis_hits > 0 else 0, round(vis_hits, 3), 1 if is_finish else 0, 1 if not_glass else 0, round(tot_area, 3), 1 if sgn > 0 else 0)
            bucket_items.append((prio, sgn, mi, merged, cu, cv))

        bucket_items.sort(key=lambda item: item[0], reverse=True)
        occupied = None

        for _, sgn, mi, b_geom, cu, cv in bucket_items:
            if occupied is not None:
                rem_geom = b_geom.difference(occupied)
                if not rem_geom.is_valid:
                    rem_geom = rem_geom.buffer(0)
            else:
                rem_geom = b_geom
            if rem_geom.is_empty:
                continue
            occupied_prev = occupied
            occupied = rem_geom if occupied is None else unary_union([occupied, rem_geom])

            out_n = canon_n * float(sgn)
            n_idx = len(norm_list)
            norm_list.append([float(out_n[0]), float(out_n[1]), float(out_n[2])])

            for gp in _geom_to_polys(rem_geom):
                # Auto-fill spurious holes that were solid in RAW and not occupied by another finish material!
                if len(gp.interiors) > 0 and raw_plane_union is not None and use_hole_autofill:
                    kept_holes = []
                    for ir in gp.interiors:
                        hp = Polygon(ir)
                        if hp.is_empty or not hp.is_valid:
                            continue
                        if hp.area < 2.0:
                            raw_cov = hp.intersection(raw_plane_union).area / max(hp.area, 1e-12)
                            occ_cov = (hp.intersection(occupied_prev).area / max(hp.area, 1e-12)) if occupied_prev is not None else 0.0
                            if raw_cov >= 0.80 and occ_cov <= 0.25:
                                holes_autofilled += 1
                                continue
                        kept_holes.append(ir)
                    if len(kept_holes) != len(gp.interiors):
                        gp = Polygon(gp.exterior.coords, kept_holes)
                        if not gp.is_valid:
                            gp = gp.buffer(0)

                for gp_clean in _geom_to_polys(gp):
                    gp_s = gp_clean.simplify(local_simplify_tol, preserve_topology=True)
                    for sp in _geom_to_polys(gp_s):
                        for hf in _slice_polygon_hole_free(sp):
                            for qp in _geom_to_polys(hf):
                                if len(qp.interiors) > 0:
                                    ext = _clean_ring_coords(list(qp.exterior.coords), tol_cos=local_ring_cos)
                                    if len(ext) < 3:
                                        continue
                                    all_v = list(ext)
                                    rings_end = [len(ext)]
                                    for ir in qp.interiors:
                                        hc = _clean_ring_coords(list(ir.coords), tol_cos=local_ring_cos)
                                        if len(hc) >= 3:
                                            all_v.extend(hc)
                                            rings_end.append(len(all_v))
                                    verts2 = np.asarray(all_v, dtype=np.float64)
                                    tris = mapbox_earcut.triangulate_float64(verts2, np.asarray(rings_end, dtype=np.uint32))
                                    if len(tris) < 3:
                                        continue
                                    tris = tris.reshape(-1, 3)
                                    v_idxs = [_get_vert(u2 * u_ax + v2 * v_ax + d_canon * canon_n) for u2, v2 in all_v]
                                    vt_idxs = []
                                    for u2, v2 in all_v:
                                        vt_idxs.append(len(uv_list))
                                        uv_list.append([float(cu[0] * u2 + cu[1] * v2 + cu[2]), float(cv[0] * u2 + cv[1] * v2 + cv[2])])
                                    for a, b, c in tris:
                                        p0, p1, p2 = all_v[a], all_v[b], all_v[c]
                                        cr = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
                                        if abs(cr) < 1e-9:
                                            continue
                                        ord3 = [a, b, c] if ((cr > 0) == (sgn > 0)) else [a, c, b]
                                        vv3 = [v_idxs[k] for k in ord3]
                                        if not _valid_snapped_tri(vv3):
                                            continue
                                        vtt3 = [vt_idxs[k] for k in ord3]
                                        vnn3 = [n_idx, n_idx, n_idx]
                                        poly_fv.append(vv3)
                                        poly_fvt.append(vtt3)
                                        poly_fvn.append(vnn3)
                                        poly_fmat.append(mi)
                                        poly_groups.append("ARCH_FLAT")
                                        tri_fv.append(vv3)
                                        tri_fvt.append(vtt3)
                                        tri_fvn.append(vnn3)
                                        tri_fmat.append(mi)
                                    continue

                                ext = _clean_ring_coords(list(qp.exterior.coords), tol_cos=local_ring_cos)
                                if len(ext) < 3:
                                    continue
                                sa = sum(ext[i][0] * ext[(i + 1) % len(ext)][1] - ext[(i + 1) % len(ext)][0] * ext[i][1] for i in range(len(ext)))
                                if (sa < 0) == (sgn > 0):
                                    ext = list(reversed(ext))
                                v_idxs = [_get_vert(u2 * u_ax + v2 * v_ax + d_canon * canon_n) for u2, v2 in ext]
                                if len(set(v_idxs)) < 3:
                                    continue
                                vt_idxs = []
                                for u2, v2 in ext:
                                    vt_idxs.append(len(uv_list))
                                    uv_list.append([float(cu[0] * u2 + cu[1] * v2 + cu[2]), float(cv[0] * u2 + cv[1] * v2 + cv[2])])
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
                                    ord3 = [a, b, c] if ((cr > 0) == (sgn > 0)) else [a, c, b]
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
                                poly_groups.append("ARCH_FLAT")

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
        face_groups=poly_groups,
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
        "planes": len(geom_planes),
        "verts": len(pos_arr),
        "polys": len(poly_fv),
        "tris": len(tri_fv),
        "holes_autofilled": holes_autofilled,
    }


def smooth_circular_pillars(
    poly_mesh: CleanPolyMesh,
    tri_mesh: MeshData,
    *,
    segments: int = 32,
    min_height_m: float = 1.5,
) -> tuple[CleanPolyMesh, MeshData, dict[str, Any]]:
    """Detect choppy/voxelized round concrete pillars and replace with clean smooth cylinders."""
    if not poly_mesh.faces_v or tri_mesh.n_faces == 0:
        return poly_mesh, tri_mesh, {"pillars_smoothed": 0, "pillars": []}

    pos_p = np.asarray(poly_mesh.positions, dtype=np.float64)
    # Identify candidate narrow vertical column polygons with concrete/stone materials
    cand_faces: list[tuple[int, float, float, float, float, np.ndarray, int]] = []
    lat_map: dict[tuple[float, float], list[int]] = {}
    for fi, fv in enumerate(poly_mesh.faces_v):
        if len(fv) < 3:
            continue
        mi = int(poly_mesh.face_material[fi])
        mname = poly_mesh.materials[mi].lower()
        if not any(k in mname for k in ("concrete", "pillar", "column")):
            continue
        pts = pos_p[fv]
        p0, p1, p2 = pts[0], pts[1], pts[2]
        n = np.cross(p1 - p0, p2 - p0)
        nl = float(np.linalg.norm(n))
        if nl < 1e-8:
            continue
        n /= nl
        if abs(n[2]) > 0.08:
            continue
        zs = pts[:, 2]
        z0, z1 = float(zs.min()), float(zs.max())
        w_xy = float(math.hypot(float(pts[:, 0].max() - pts[:, 0].min()), float(pts[:, 1].max() - pts[:, 1].min())))
        if w_xy > 0.65 or (z1 - z0) < 0.05:
            continue
        cen = pts.mean(axis=0)
        # Store face height*chord estimate in cand_faces for area-weighted dominant material selection
        area_est = max(w_xy, 0.05) * max(z1 - z0, 0.05)
        ci = len(cand_faces)
        cand_faces.append((fi, float(cen[0]), float(cen[1]), z0, z1, n, mi))
        lat_map.setdefault((round(float(cen[0]) * 2.0) / 2.0, round(float(cen[1]) * 2.0) / 2.0), []).append((ci, area_est))

    cand_centers: set[tuple[float, float]] = set()
    for kx, ky in lat_map.keys():
        for dx in (-0.5, 0.0, 0.5):
            for dy in (-0.5, 0.0, 0.5):
                cand_centers.add((round(kx + dx, 3), round(ky + dy, 3)))

    raw_cyls: list[tuple[int, int, float, float, float, float, float, int, set[int]]] = []
    for gx, gy in sorted(cand_centers):
        near_c = []
        for dx in (-0.5, 0.0, 0.5):
            for dy in (-0.5, 0.0, 0.5):
                for ci, area_est in lat_map.get((gx + dx, gy + dy), ()):
                    fi, cx, cy, z0, z1, n, mi = cand_faces[ci]
                    rx, ry = cx - gx, cy - gy
                    r = math.hypot(rx, ry)
                    if 0.25 <= r <= 0.68:
                        if (rx * n[0] + ry * n[1]) / r >= 0.72:
                            near_c.append((ci, r, z0, z1, math.atan2(n[1], n[0]), mi, area_est))
        if len(near_c) < 10:
            continue
        r_vals = sorted(t[1] for t in near_c)
        r_p85 = r_vals[int(0.85 * len(r_vals))]
        outer = [t for t in near_c if abs(t[1] - r_p85) <= 0.14]
        if len(outer) < 10:
            continue
        ang_bins = {round(math.degrees(t[4]) / 12.0) for t in outer}
        quads = {int(((math.degrees(t[4]) + 180.0) % 360.0) // 90.0) for t in outer}
        if len(ang_bins) < 10 or len(quads) < 4:
            continue
        z_lo = min(t[2] for t in outer)
        z_hi = max(t[3] for t in outer)
        if (z_hi - z_lo) < float(min_height_m):
            continue
        # Weight material selection by surface area & boost exterior primary white concrete over accent trim
        mat_weights: dict[int, float] = {}
        for t in outer:
            nm = poly_mesh.materials[t[5]].lower()
            boost = 1.5 if nm == "minecraft_concrete_white_-1" else 1.0
            mat_weights[t[5]] = mat_weights.get(t[5], 0.0) + float(t[6]) * boost
        dom_mat = max(mat_weights.items(), key=lambda kv: kv[1])[0]
        replace_set: set[int] = set()
        for ci, r, z0, z1, _, _, _ in near_c:
            if z0 >= z_lo - 0.02 and z1 <= z_hi + 0.02 and r <= r_p85 + 0.12:
                replace_set.add(cand_faces[ci][0])
        raw_cyls.append((-len(ang_bins), -len(outer), gx, gy, float(r_p85), float(z_lo), float(z_hi), dom_mat, replace_set))

    kept_pillars: list[tuple[float, float, float, float, float, int, set[int]]] = []
    drop_poly_ids: set[int] = set()
    for _, _, gx, gy, r_p85, z_lo, z_hi, dom_mat, rep_set in sorted(raw_cyls):
        if any(math.hypot(gx - k[0], gy - k[1]) < 1.1 for k in kept_pillars):
            continue
        # Snap nominal radius slightly outside chord midpoint (~0.495m for standard 1m column) for smooth architectural fit
        r_cyl = max(0.495, round(r_p85, 3)) if 0.44 <= r_p85 <= 0.53 else round(r_p85, 3)
        kept_pillars.append((gx, gy, r_cyl, z_lo, z_hi, dom_mat, rep_set))
        drop_poly_ids |= rep_set

    if not kept_pillars:
        return poly_mesh, tri_mesh, {"pillars_smoothed": 0, "pillars": []}

    # Rebuild CleanPolyMesh (keeping surviving non-pillar polygons)
    p_pos = [list(map(float, p)) for p in poly_mesh.positions]
    p_uv = [list(map(float, u)) for u in poly_mesh.uvs]
    p_norm = [list(map(float, n)) for n in poly_mesh.normals]
    new_pfv: list[list[int]] = []
    new_pfvt: list[list[int]] = []
    new_pfvn: list[list[int]] = []
    new_pfmat: list[int] = []
    new_pgrp: list[str] = []

    old_groups = poly_mesh.face_groups or ["ARCH_FLAT"] * len(poly_mesh.faces_v)
    for fi, fv in enumerate(poly_mesh.faces_v):
        if fi in drop_poly_ids:
            continue
        new_pfv.append(list(fv))
        new_pfvt.append(list(poly_mesh.faces_vt[fi]))
        new_pfvn.append(list(poly_mesh.faces_vn[fi]))
        new_pfmat.append(int(poly_mesh.face_material[fi]))
        new_pgrp.append(old_groups[fi])

    # Remove matching faces from tri_mesh too using centroid inside pillar cylinder XY + Z band + vertical concrete
    t_pos = np.asarray(tri_mesh.positions, dtype=np.float64)
    t_fv = np.asarray(tri_mesh.face_v, dtype=np.int64)
    t_pts = t_pos[t_fv]
    t_fn = face_normals(t_pos, t_fv, np.ones(tri_mesh.n_faces, dtype=bool))
    t_cen = t_pts.mean(axis=1)
    t_z0 = t_pts[:, :, 2].min(axis=1)
    t_z1 = t_pts[:, :, 2].max(axis=1)
    t_drop = np.zeros(tri_mesh.n_faces, dtype=bool)
    for fi_t in range(tri_mesh.n_faces):
        if abs(t_fn[fi_t, 2]) > 0.08:
            continue
        mi = int(tri_mesh.face_material[fi_t])
        mname = tri_mesh.materials[mi].lower()
        if not any(k in mname for k in ("concrete", "pillar", "column")):
            continue
        for gx, gy, r_cyl, z_lo, z_hi, _, _ in kept_pillars:
            r = math.hypot(float(t_cen[fi_t, 0]) - gx, float(t_cen[fi_t, 1]) - gy)
            if 0.25 <= r <= r_cyl + 0.16 and t_z0[fi_t] >= z_lo - 0.02 and t_z1[fi_t] <= z_hi + 0.02:
                rx, ry = float(t_cen[fi_t, 0]) - gx, float(t_cen[fi_t, 1]) - gy
                if r > 1e-6 and (rx * float(t_fn[fi_t, 0]) + ry * float(t_fn[fi_t, 1])) / r >= 0.70:
                    t_drop[fi_t] = True
                    break

    kept_t_mesh, _ = remove_faces(tri_mesh, t_drop)
    ep_extra_pos: list[list[float]] = []
    ep_extra_uv: list[list[float]] = []
    ep_extra_n: list[list[float]] = []
    ep_extra_fv: list[list[int]] = []
    ep_extra_fvt: list[list[int]] = []
    ep_extra_fvn: list[list[int]] = []
    ep_extra_fmat: list[int] = []

    pillar_reports: list[dict[str, Any]] = []
    seg = max(16, int(segments))
    for gx, gy, r_cyl, z_lo, z_hi, dom_mat, _ in kept_pillars:
        # Clean top & bottom rings on poly_mesh AND tri_mesh
        pv_bot: list[int] = []
        pv_top: list[int] = []
        tv_bot: list[int] = []
        tv_top: list[int] = []
        n_ring_p: list[int] = []
        n_ring_t: list[int] = []
        uv_bot_p: list[int] = []
        uv_top_p: list[int] = []
        uv_bot_t: list[int] = []
        uv_top_t: list[int] = []
        t_vbase = len(kept_t_mesh.positions) + len(ep_extra_pos)
        t_uvbase = len(kept_t_mesh.uvs) + len(ep_extra_uv)
        t_nbase = len(kept_t_mesh.normals) + len(ep_extra_n)

        for k in range(seg):
            ang = 2.0 * math.pi * k / seg
            ca, sa = math.cos(ang), math.sin(ang)
            px, py = gx + r_cyl * ca, gy + r_cyl * sa
            u_coord = (2.0 * math.pi * r_cyl) * (k / seg)
            pv_bot.append(len(p_pos)); p_pos.append([px, py, z_lo])
            pv_top.append(len(p_pos)); p_pos.append([px, py, z_hi])
            n_ring_p.append(len(p_norm)); p_norm.append([ca, sa, 0.0])
            uv_bot_p.append(len(p_uv)); p_uv.append([u_coord, z_lo])
            uv_top_p.append(len(p_uv)); p_uv.append([u_coord, z_hi])

            tv_bot.append(t_vbase + len(ep_extra_pos)); ep_extra_pos.append([px, py, z_lo])
            tv_top.append(t_vbase + len(ep_extra_pos)); ep_extra_pos.append([px, py, z_hi])
            n_ring_t.append(len(ep_extra_n)); ep_extra_n.append([ca, sa, 0.0])
            uv_bot_t.append(len(ep_extra_uv)); ep_extra_uv.append([u_coord, z_lo])
            uv_top_t.append(len(ep_extra_uv)); ep_extra_uv.append([u_coord, z_hi])

        # Wrap u at seam k = seg
        u_end_p = len(p_uv); p_uv.append([2.0 * math.pi * r_cyl, z_lo])
        u_end_pt = len(p_uv); p_uv.append([2.0 * math.pi * r_cyl, z_hi])
        u_end_t = len(ep_extra_uv); ep_extra_uv.append([2.0 * math.pi * r_cyl, z_lo])
        u_end_tt = len(ep_extra_uv); ep_extra_uv.append([2.0 * math.pi * r_cyl, z_hi])

        for k in range(seg):
            kn = (k + 1) % seg
            u_b1 = u_end_p if kn == 0 else uv_bot_p[kn]
            u_t1 = u_end_pt if kn == 0 else uv_top_p[kn]
            new_pfv.append([pv_bot[k], pv_bot[kn], pv_top[kn], pv_top[k]])
            new_pfvt.append([uv_bot_p[k], u_b1, u_t1, uv_top_p[k]])
            new_pfvn.append([n_ring_p[k], n_ring_p[kn], n_ring_p[kn], n_ring_p[k]])
            new_pfmat.append(dom_mat)
            new_pgrp.append("SMOOTH_PILLARS")

            # Add matching quads-as-2-tris to tri_mesh with outward segment face normal
            ang_m = 2.0 * math.pi * (k + 0.5) / seg
            ni_t = len(ep_extra_n)
            ep_extra_n.append([math.cos(ang_m), math.sin(ang_m), 0.0])
            tb1 = u_end_t if kn == 0 else uv_bot_t[kn]
            tt1 = u_end_tt if kn == 0 else uv_top_t[kn]
            ep_extra_fv.append([tv_bot[k] - t_vbase, tv_bot[kn] - t_vbase, tv_top[kn] - t_vbase])
            ep_extra_fvt.append([uv_bot_t[k], tb1, tt1])
            ep_extra_fvn.append([ni_t, ni_t, ni_t])
            ep_extra_fmat.append(dom_mat)
            ep_extra_fv.append([tv_bot[k] - t_vbase, tv_top[kn] - t_vbase, tv_top[k] - t_vbase])
            ep_extra_fvt.append([uv_bot_t[k], tt1, uv_top_t[k]])
            ep_extra_fvn.append([ni_t, ni_t, ni_t])
            ep_extra_fmat.append(dom_mat)

        pillar_reports.append({
            "center": [round(gx, 3), round(gy, 3)],
            "radius_m": round(r_cyl, 4),
            "z_lo": round(z_lo, 3),
            "z_hi": round(z_hi, 3),
            "material": poly_mesh.materials[dom_mat],
            "segments": seg,
        })

    out_poly = CleanPolyMesh(
        name=poly_mesh.name,
        positions=np.asarray(p_pos, dtype=np.float64),
        uvs=np.asarray(p_uv, dtype=np.float64),
        normals=np.asarray(p_norm, dtype=np.float64),
        faces_v=new_pfv,
        faces_vt=new_pfvt,
        faces_vn=new_pfvn,
        face_material=np.asarray(new_pfmat, dtype=np.int64),
        materials=list(poly_mesh.materials),
        mtllib=poly_mesh.mtllib,
        coord_decimals=poly_mesh.coord_decimals,
        units=poly_mesh.units,
        face_groups=new_pgrp,
    )
    out_tri = _append_geometry_to_mesh(
        kept_t_mesh, ep_extra_pos, ep_extra_uv, ep_extra_n, ep_extra_fv, ep_extra_fvt, ep_extra_fvn, ep_extra_fmat
    )
    return out_poly, out_tri, {"pillars_smoothed": len(pillar_reports), "pillars": pillar_reports}


def strip_redundant_grid_cladding_panels(
    poly_mesh: CleanPolyMesh,
    tri_mesh: MeshData,
    *,
    min_tiles: int = 10,
    min_gap_m: float = 0.020,
    max_gap_m: float = 0.055,
) -> tuple[CleanPolyMesh, MeshData, dict[str, int]]:
    """Strip redundant 3cm LittleTiles grid cladding panels when an intact continuous backing wall exists."""
    if not poly_mesh.faces_v or tri_mesh.n_faces == 0:
        return poly_mesh, tri_mesh, {"cladding_layers_stripped": 0, "cladding_polys_removed": 0, "cladding_tris_removed": 0}

    pos_p = np.asarray(poly_mesh.positions, dtype=np.float64)
    old_groups = poly_mesh.face_groups or ["ARCH_FLAT"] * len(poly_mesh.faces_v)
    n_pf = len(poly_mesh.faces_v)

    face_n = np.zeros((n_pf, 3), dtype=np.float64)
    face_d = np.zeros(n_pf, dtype=np.float64)
    face_area = np.zeros(n_pf, dtype=np.float64)
    face_valid = np.zeros(n_pf, dtype=bool)
    plane_buckets: dict[tuple[int, int, int, int], list[int]] = {}

    for fi, fv in enumerate(poly_mesh.faces_v):
        if len(fv) < 3 or old_groups[fi].upper() == "SMOOTH_PILLARS":
            continue
        pts = pos_p[fv]
        # Newell normal for general polygons
        nxt = np.roll(pts, -1, axis=0)
        n_vec = np.cross(pts, nxt).sum(axis=0) * 0.5
        twice_area = float(np.linalg.norm(n_vec))
        if twice_area < 1e-6:
            continue
        n_unit = n_vec / twice_area
        if abs(n_unit[2]) >= 0.2:
            continue
        d_val = float(np.dot(n_unit, pts[0]))
        face_n[fi] = n_unit
        face_d[fi] = d_val
        face_area[fi] = twice_area
        face_valid[fi] = True
        key = (int(round(n_unit[0] * 100)), int(round(n_unit[1] * 100)), int(round(n_unit[2] * 100)), int(round(d_val * 200)))
        plane_buckets.setdefault(key, []).append(fi)

    poly_drop: set[int] = set()
    cladding_regions: list[tuple[np.ndarray, float, float, np.ndarray, np.ndarray, Any, np.ndarray]] = []

    for key, fids in plane_buckets.items():
        # Filter candidate grid tiles: detached-style LittleTiles quads (~0.2..1.3 m^2) with span >= 0.25m in both U and Z
        tiles: list[int] = []
        for fi in fids:
            if fi in poly_drop:
                continue
            mname = poly_mesh.materials[int(poly_mesh.face_material[fi])].lower()
            if "iron_block" in mname or "glass" in mname:
                continue
            if "littletiles" not in mname:
                continue
            if len(poly_mesh.faces_v[fi]) != 4 or not (0.15 <= face_area[fi] <= 1.25):
                continue
            pts = pos_p[poly_mesh.faces_v[fi]]
            dz = float(pts[:, 2].max() - pts[:, 2].min())
            dxy = math.hypot(float(pts[:, 0].max() - pts[:, 0].min()), float(pts[:, 1].max() - pts[:, 1].min()))
            if dz >= 0.25 and (dxy >= 0.25 or len(fids) >= 20):
                tiles.append(fi)
        if len(tiles) < int(min_tiles):
            continue

        n_front = np.mean(face_n[tiles], axis=0)
        n_front = n_front / max(float(np.linalg.norm(n_front)), 1e-12)
        d_front = float(np.median(face_d[tiles]))
        tiles_area = float(sum(face_area[fi] for fi in tiles))

        # Search for parallel backing wall 2.0..5.5cm directly behind n_front
        back_cands: dict[int, list[int]] = {}
        d_bins = range(int(round((d_front - max_gap_m) * 200)) - 2, int(round((d_front - min_gap_m) * 200)) + 3)
        for db in d_bins:
            for dkx in (-1, 0, 1):
                for dky in (-1, 0, 1):
                    for bi in plane_buckets.get((key[0] + dkx, key[1] + dky, key[2], db), ()):
                        if bi in poly_drop or float(np.dot(face_n[bi], n_front)) < 0.992:
                            continue
                        gap = d_front - float(face_d[bi])
                        if min_gap_m <= gap <= max_gap_m:
                            bkey = int(round(float(face_d[bi]) * 1000))
                            back_cands.setdefault(bkey, []).append(bi)
        if not back_cands:
            continue

        u_ax, v_ax = _plane_basis(n_front)
        # Collect ALL candidate LittleTiles faces on this same d_front plane (tiles >= 0.15m^2 + edge slivers >= 0.03m^2)
        tile_polys: list[tuple[int, Polygon, bool]] = []
        for fi in fids:
            if fi in poly_drop:
                continue
            mname = poly_mesh.materials[int(poly_mesh.face_material[fi])].lower()
            if "littletiles" not in mname or "iron_block" in mname or "glass" in mname:
                continue
            if not (0.03 <= face_area[fi] <= 4.0):
                continue
            pts = pos_p[poly_mesh.faces_v[fi]]
            p2 = Polygon([(float(pts[k] @ u_ax), float(pts[k] @ v_ax)) for k in range(len(pts))])
            if not p2.is_valid:
                p2 = p2.buffer(0)
            if isinstance(p2, Polygon) and p2.area > 1e-4:
                is_core_tile = fi in set(tiles)
                tile_polys.append((fi, p2, is_core_tile))
        core_polys = [tp for _, tp, is_core in tile_polys if is_core]
        if len(core_polys) < int(min_tiles):
            continue
        tiles_all_u = unary_union(core_polys)

        best_back = None
        best_cov = 0.0
        for _, b_list in back_cands.items():
            b_area = sum(face_area[bi] for bi in b_list)
            if b_area < 0.65 * tiles_area:
                continue
            # Backing wall must be substantially cleaner/more consolidated than the tile grid itself
            if len(b_list) > max(20, int(0.55 * len(tiles))):
                continue
            b_polys = []
            for bi in b_list:
                pts = pos_p[poly_mesh.faces_v[bi]]
                p2 = Polygon([(float(pts[k] @ u_ax), float(pts[k] @ v_ax)) for k in range(len(pts))])
                if not p2.is_valid:
                    p2 = p2.buffer(0)
                if not p2.is_empty and p2.area > 1e-4:
                    b_polys.append(p2)
            if not b_polys:
                continue
            b_union = unary_union(b_polys)
            if not b_union.is_valid:
                b_union = b_union.buffer(0)
            cov = tiles_all_u.intersection(b_union.buffer(0.08, join_style=2)).area / max(tiles_all_u.area, 1e-6)
            if cov >= 0.72 and cov > best_cov:
                best_cov = cov
                best_back = (float(np.median(face_d[b_list])), b_union)

        if best_back is None:
            continue
        d_back, b_union = best_back
        b_buf = b_union.buffer(0.08, join_style=2)
        backed_all = [(fi, tp, is_core) for fi, tp, is_core in tile_polys if tp.intersection(b_buf).area >= 0.85 * tp.area]
        if sum(1 for _, _, is_core in backed_all if is_core) < int(min_tiles):
            continue
        backed_tiles = [(fi, tp) for fi, tp, _ in backed_all]

        for fi, _ in backed_tiles:
            poly_drop.add(fi)
        tiles_drop_u = unary_union([tp for _, tp in backed_tiles]).buffer(0.055, join_style=2)
        if not tiles_drop_u.is_valid:
            tiles_drop_u = tiles_drop_u.buffer(0)
        b_arr = np.asarray(tiles_drop_u.bounds, dtype=np.float64)
        cladding_regions.append((n_front, d_front, d_back, u_ax, v_ax, tiles_drop_u, b_arr))

    if not cladding_regions:
        return poly_mesh, tri_mesh, {
            "cladding_layers_stripped": 0,
            "cladding_polys_removed": 0,
            "cladding_tris_removed": 0,
            "cladding_regions": [],
        }

    # Drop cladding back-faces and <=5.5cm groove perimeter strips bounded inside [d_back, d_front]
    for fi, fv in enumerate(poly_mesh.faces_v):
        if fi in poly_drop or len(fv) < 3 or old_groups[fi].upper() == "SMOOTH_PILLARS":
            continue
        pts = pos_p[fv]
        # Only inspect candidate cladding materials or thin strips
        for n_front, d_front, d_back, u_ax, v_ax, tiles_drop_u, b_arr in cladding_regions:
            dn = pts @ n_front
            d_min, d_max = float(dn.min()), float(dn.max())
            if d_min < d_back - 0.008 or d_max > d_front + 0.008:
                continue
            us = pts @ u_ax
            vs = pts @ v_ax
            if float(us.max()) < b_arr[0] - 0.02 or float(us.min()) > b_arr[2] + 0.02:
                continue
            if float(vs.max()) < b_arr[1] - 0.02 or float(vs.min()) > b_arr[3] + 0.02:
                continue
            # If parallel opposite-facing back-face inside [d_back-0.006 .. d_front+0.006] or perpendicular groove strip <= 0.055m thick
            is_opp = face_valid[fi] and float(np.dot(face_n[fi], n_front)) <= -0.98
            span_n = d_max - d_min
            cen_pt = pts.mean(axis=0)
            from shapely.geometry import Point as SPoint
            if (is_opp and span_n <= 0.008) or (span_n <= max_gap_m + 0.005 and span_n >= 0.015):
                if tiles_drop_u.contains(SPoint(float(cen_pt @ u_ax), float(cen_pt @ v_ax))):
                    poly_drop.add(fi)
                    break

    if not poly_drop:
        return poly_mesh, tri_mesh, {"cladding_layers_stripped": 0, "cladding_polys_removed": 0, "cladding_tris_removed": 0}

    keep_p = [i for i in range(n_pf) if i not in poly_drop]
    out_poly = CleanPolyMesh(
        name=poly_mesh.name,
        positions=poly_mesh.positions,
        uvs=poly_mesh.uvs,
        normals=poly_mesh.normals,
        faces_v=[poly_mesh.faces_v[i] for i in keep_p],
        faces_vt=[poly_mesh.faces_vt[i] for i in keep_p],
        faces_vn=[poly_mesh.faces_vn[i] for i in keep_p],
        face_material=poly_mesh.face_material[keep_p],
        materials=list(poly_mesh.materials),
        mtllib=poly_mesh.mtllib,
        coord_decimals=poly_mesh.coord_decimals,
        units=poly_mesh.units,
        face_groups=[old_groups[i] for i in keep_p] if poly_mesh.face_groups is not None else None,
    )

    # Mirror removal onto tri_mesh using the exact same verified cladding regions + backed tile footprints
    t_pos = np.asarray(tri_mesh.positions, dtype=np.float64)
    t_fv = np.asarray(tri_mesh.face_v, dtype=np.int64)
    t_pts = t_pos[t_fv]
    t_cen = t_pts.mean(axis=1)
    t_fn = face_normals(t_pos, t_fv, np.ones(tri_mesh.n_faces, dtype=bool))
    t_drop = np.zeros(tri_mesh.n_faces, dtype=bool)
    from shapely.geometry import Point as SPoint
    for fi_t in range(tri_mesh.n_faces):
        pts = t_pts[fi_t]
        nt = t_fn[fi_t]
        c_t = t_cen[fi_t]
        mname = tri_mesh.materials[int(tri_mesh.face_material[fi_t])].lower()
        if "iron_block" in mname or "glass" in mname:
            continue
        for n_front, d_front, d_back, u_ax, v_ax, tiles_drop_u, b_arr in cladding_regions:
            dn = pts @ n_front
            d_min, d_max = float(dn.min()), float(dn.max())
            if d_min < d_back - 0.008 or d_max > d_front + 0.008:
                continue
            cu, cv = float(c_t @ u_ax), float(c_t @ v_ax)
            if cu < b_arr[0] - 0.02 or cu > b_arr[2] + 0.02 or cv < b_arr[1] - 0.02 or cv > b_arr[3] + 0.02:
                continue
            dot_nf = float(np.dot(nt, n_front))
            span_n = d_max - d_min
            is_front_tile = (dot_nf >= 0.98) and (abs(0.5 * (d_min + d_max) - d_front) <= 0.006) and ("littletiles" in mname)
            is_opp_back = (dot_nf <= -0.98) and (span_n <= 0.008)
            is_groove = (abs(dot_nf) <= 0.15) and (0.015 <= span_n <= max_gap_m + 0.005)
            if is_front_tile or is_opp_back or is_groove:
                if tiles_drop_u.contains(SPoint(cu, cv)):
                    t_drop[fi_t] = True
                    break

    t_removed = int(t_drop.sum())
    if t_removed > 0:
        out_tri, _ = remove_faces(tri_mesh, t_drop)
        out_tri, _ = compact_mesh(out_tri, {})
    else:
        out_tri = tri_mesh

    return out_poly, out_tri, {
        "cladding_layers_stripped": len(cladding_regions),
        "cladding_polys_removed": len(poly_drop),
        "cladding_tris_removed": t_removed,
        "cladding_regions": [
            {
                "n_front": [float(v) for v in nf],
                "d_front": float(df),
                "d_back": float(db),
                "u_ax": [float(v) for v in ux],
                "v_ax": [float(v) for v in vx],
                "wkt": tu.wkt,
            }
            for nf, df, db, ux, vx, tu, _ in cladding_regions
        ],
    }


def measure_clean_poly_edit_mode_probes(poly_mesh: CleanPolyMesh) -> dict[str, Any]:
    """Harness2 Edit-Mode Hard Probe: measure diagonal half-edges on axis-aligned walls and holes."""
    pos = np.asarray(poly_mesh.positions, dtype=np.float64)
    axis_faces = 0
    axis_diag_faces = 0
    axis_diag_edges = 0
    arch_wall_diag_edges = 0
    east_x49_diag = 0
    for fi, fv in enumerate(poly_mesh.faces_v):
        if len(fv) < 3:
            continue
        pts = pos[fv]
        dx = float(pts[:, 0].max() - pts[:, 0].min())
        dy = float(pts[:, 1].max() - pts[:, 1].min())
        dz = float(pts[:, 2].max() - pts[:, 2].min())
        is_x = dx < 0.002
        is_y = dy < 0.002
        is_z = dz < 0.002
        if not (is_x or is_y or is_z):
            continue
        axis_faces += 1
        d_cnt = 0
        nf = len(fv)
        for k in range(nf):
            a, b = pts[k], pts[(k + 1) % nf]
            nz = int(abs(a[0] - b[0]) > 0.005) + int(abs(a[1] - b[1]) > 0.005) + int(abs(a[2] - b[2]) > 0.005)
            if nz >= 2:
                d_cnt += 1
        if d_cnt > 0:
            axis_diag_faces += 1
            axis_diag_edges += d_cnt
            mname = poly_mesh.materials[int(poly_mesh.face_material[fi])].lower()
            if "iron_block" not in mname:
                arch_wall_diag_edges += d_cnt
            if is_x and abs(float(pts[:, 0].mean()) - 49.219) <= 0.04:
                east_x49_diag += d_cnt
    return {
        "axis_aligned_faces": axis_faces,
        "axis_aligned_diag_faces": axis_diag_faces,
        "axis_aligned_diag_edges": axis_diag_edges,
        "arch_wall_diag_edges": arch_wall_diag_edges,
        "east_tower_x49_diag_edges": east_x49_diag,
    }


def _heal_walkable_floor_cracks_dual(
    poly_mesh: CleanPolyMesh,
    tri_mesh: MeshData,
) -> tuple[CleanPolyMesh, MeshData, int]:
    """Seal narrow 0.0002..0.50 m^2 floor cracks on >=25 m^2 +Z slabs in BOTH poly and tri meshes."""
    if tri_mesh.n_faces == 0:
        return poly_mesh, tri_mesh, 0
    pos = np.asarray(tri_mesh.positions, dtype=np.float64)
    fv = np.asarray(tri_mesh.face_v, dtype=np.int64)
    fn = face_normals(pos, fv, np.ones(tri_mesh.n_faces, dtype=bool))
    pts = pos[fv]
    z_m = pts[:, :, 2].mean(axis=1)
    areas = 0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1)
    up_mask = (~np.isnan(fn).any(axis=1)) & (fn[:, 2] > 0.85) & (areas > 1e-6)
    if not np.any(up_mask):
        return poly_mesh, tri_mesh, 0
    horiz_mask = (~np.isnan(fn).any(axis=1)) & (np.abs(fn[:, 2]) > 0.85) & (areas > 1e-6)

    up_ids = np.flatnonzero(up_mask)
    order = up_ids[np.argsort(z_m[up_ids])]
    clusters: list[tuple[float, list[int]]] = []
    for fid in order:
        zm = float(z_m[fid])
        if not clusters or abs(zm - clusters[-1][0]) > 0.08:
            clusters.append((zm, [int(fid)]))
        else:
            prev_z, prev_fids = clusters[-1]
            n_prev = len(prev_fids)
            prev_fids.append(int(fid))
            clusters[-1] = ((prev_z * n_prev + zm) / (n_prev + 1), prev_fids)

    p_pos = [list(map(float, p)) for p in poly_mesh.positions]
    p_uv = [list(map(float, u)) for u in poly_mesh.uvs]
    p_norm = [list(map(float, n)) for n in poly_mesh.normals]
    p_fv = [list(r) for r in poly_mesh.faces_v]
    p_fvt = [list(r) for r in poly_mesh.faces_vt]
    p_fvn = [list(r) for r in poly_mesh.faces_vn]
    p_fmat = list(map(int, poly_mesh.face_material))
    p_grp = list(poly_mesh.face_groups) if poly_mesh.face_groups is not None else ["ARCH_FLAT"] * len(poly_mesh.faces_v)

    t_ep: list[list[float]] = []
    t_euv: list[list[float]] = []
    t_en: list[list[float]] = []
    t_efv: list[list[int]] = []
    t_efvt: list[list[int]] = []
    t_efvn: list[list[int]] = []
    t_efmat: list[int] = []

    healed = 0
    for cl_z, fids in clusters:
        fid_arr = np.asarray(fids, dtype=np.int64)
        if float(areas[fid_arr].sum()) < 25.0:
            continue
        cl_mask = np.zeros(tri_mesh.n_faces, dtype=bool)
        cl_mask[fid_arr] = True
        other_ids = np.flatnonzero(horiz_mask & (~cl_mask) & (np.abs(z_m - cl_z) <= 0.20))
        other_polys = []
        for oid in other_ids:
            oq = Polygon([(float(pts[oid, 0, 0]), float(pts[oid, 0, 1])), (float(pts[oid, 1, 0]), float(pts[oid, 1, 1])), (float(pts[oid, 2, 0]), float(pts[oid, 2, 1]))])
            if oq.is_valid and oq.area > 1e-6:
                other_polys.append((oq.bounds, oq))

        polys = []
        mat_areas: dict[int, float] = {}
        for fid in fid_arr:
            q = Polygon([(float(pts[fid, 0, 0]), float(pts[fid, 0, 1])), (float(pts[fid, 1, 0]), float(pts[fid, 1, 1])), (float(pts[fid, 2, 0]), float(pts[fid, 2, 1]))])
            if q.is_valid and q.area > 1e-6:
                polys.append(q)
                mi = int(tri_mesh.face_material[fid])
                mat_areas[mi] = mat_areas.get(mi, 0.0) + float(areas[fid])
        if not polys:
            continue
        dom_mat = max(mat_areas.items(), key=lambda kv: kv[1])[0]
        floor_u = unary_union(polys)
        if not floor_u.is_valid:
            floor_u = floor_u.buffer(0)

        for gp in _geom_to_polys(floor_u):
            for ring in gp.interiors:
                hp = Polygon(ring)
                if not hp.is_valid:
                    hp = hp.buffer(0)
                if not isinstance(hp, Polygon) or hp.is_empty or float(hp.area) <= 0.0002 or float(hp.area) >= 0.50:
                    continue
                if not hp.buffer(-0.22, join_style=2).is_empty:
                    continue
                hp_void = hp.difference(floor_u)
                if not hp_void.is_valid:
                    hp_void = hp_void.buffer(0)
                if hp_void.is_empty or float(hp_void.area) <= 0.0002:
                    continue
                hx0, hy0, hx1, hy1 = hp_void.bounds
                near_o = [oq for (ox0, oy0, ox1, oy1), oq in other_polys if ox1 >= hx0 and ox0 <= hx1 and oy1 >= hy0 and oy0 <= hy1]
                uncovered = hp_void.difference(unary_union(near_o)) if near_o else hp_void
                if not uncovered.is_valid:
                    uncovered = uncovered.buffer(0)
                for part in _geom_to_polys(uncovered, min_area=0.0002):
                    if float(part.area) >= 0.50 or not part.buffer(-0.22, join_style=2).is_empty:
                        continue
                    if part.buffer(-0.0005, join_style=2).is_empty:
                        continue
                    part = part.buffer(-0.0002, join_style=2)
                    if part.geom_type == "MultiPolygon" and part.geoms:
                        part = max(part.geoms, key=lambda g: g.area)
                    if part.is_empty or not part.is_valid or part.geom_type != "Polygon":
                        continue
                    ext = _clean_ring_coords(list(part.exterior.coords), tol_cos=0.999993)
                    if len(ext) < 3:
                        continue
                    sa = sum(ext[i][0] * ext[(i + 1) % len(ext)][1] - ext[(i + 1) % len(ext)][0] * ext[i][1] for i in range(len(ext)))
                    if sa < 0:
                        ext = list(reversed(ext))
                    # Emit to poly_mesh (hole-free polygon) + tri_mesh (earcut)
                    p_ni = len(p_norm); p_norm.append([0.0, 0.0, 1.0])
                    pv_l, pvt_l = [], []
                    for x, y in ext:
                        pv_l.append(len(p_pos)); p_pos.append([float(x), float(y), float(cl_z)])
                        pvt_l.append(len(p_uv)); p_uv.append([float(x), float(y)])
                    p_fv.append(pv_l); p_fvt.append(pvt_l); p_fvn.append([p_ni] * len(pv_l))
                    p_fmat.append(dom_mat); p_grp.append("ARCH_FLAT")

                    verts2 = np.asarray(ext, dtype=np.float64)
                    tris = mapbox_earcut.triangulate_float64(verts2, np.array([len(ext)], dtype=np.uint32))
                    if len(tris) >= 3:
                        tris = tris.reshape(-1, 3)
                        t_vb = len(t_ep)
                        t_ub = len(t_euv)
                        t_ni = len(t_en); t_en.append([0.0, 0.0, 1.0])
                        for x, y in ext:
                            t_ep.append([float(x), float(y), float(cl_z)])
                            t_euv.append([float(x), float(y)])
                        for a, b, c in tris:
                            p0, p1, p2 = ext[a], ext[b], ext[c]
                            cr = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
                            if abs(cr) < 1e-8:
                                continue
                            ord3 = [a, b, c] if cr > 0 else [a, c, b]
                            t_efv.append([t_vb + k for k in ord3])
                            t_efvt.append([t_ub + k for k in ord3])
                            t_efvn.append([t_ni, t_ni, t_ni])
                            t_efmat.append(dom_mat)
                    healed += 1

    if healed == 0:
        return poly_mesh, tri_mesh, 0

    out_poly = CleanPolyMesh(
        name=poly_mesh.name,
        positions=np.asarray(p_pos, dtype=np.float64),
        uvs=np.asarray(p_uv, dtype=np.float64),
        normals=np.asarray(p_norm, dtype=np.float64),
        faces_v=p_fv,
        faces_vt=p_fvt,
        faces_vn=p_fvn,
        face_material=np.asarray(p_fmat, dtype=np.int64),
        materials=list(poly_mesh.materials),
        mtllib=poly_mesh.mtllib,
        coord_decimals=poly_mesh.coord_decimals,
        units=poly_mesh.units,
        face_groups=p_grp,
    )
    out_tri = _append_geometry_to_mesh(tri_mesh, t_ep, t_euv, t_en, t_efv, t_efvt, t_efvn, t_efmat)
    return out_poly, out_tri, healed


def finalize_planar_parity_and_heal(
    poly_mesh: CleanPolyMesh,
    tri_mesh: MeshData,
) -> tuple[CleanPolyMesh, MeshData, dict[str, int]]:
    """Heal walkable floor cracks, purge residual needle slivers & <2mm flicker, and fix reversed normals."""
    from engine.detectors.errors import find_errors
    from engine.fixes.building_repair import compact_mesh, remove_coplanar_overlaps
    from engine.fixes.patch_protect import purge_piercing_needle_slivers
    from engine.fixes.remove import remove_faces

    p_cur = poly_mesh
    t_cur = copy.deepcopy(tri_mesh)

    n_cracks = 0
    n_slivers = 0
    ovl_dropped = 0
    n_flipped = 0

    for _outer in range(3):
        p_cur, t_cur, n_cracks_step = _heal_walkable_floor_cracks_dual(p_cur, t_cur)
        n_cracks += int(n_cracks_step)

        # purge_piercing_needle_slivers, remove_coplanar_overlaps, and find_errors expect inch coordinates
        t_in = copy.deepcopy(t_cur)
        t_in.positions = np.asarray(t_in.positions, dtype=np.float64) / INCH_TO_METRE
        t_in.units = "inches"

        if _outer > 0 and n_cracks_step == 0:
            errs_chk = find_errors(t_in)["counts"]
            if (
                int(errs_chk.get("flicker_diff", 0)) == 0
                and int(errs_chk.get("flicker_same", 0)) == 0
                and int(errs_chk.get("reversed", 0)) == 0
            ):
                break

        for _it in range(4):
            t_in, ovl_step = remove_coplanar_overlaps(
                t_in,
                overlap_ratio=0.05,
                dist_tol=0.12,
                rebuild=True,
                allow_same_plane_back_to_back=False,
            )
            t_in, sliv_step = purge_piercing_needle_slivers(t_in)
            ovl_dropped += int(ovl_step)
            n_slivers += int(sliv_step)

            errs = find_errors(t_in)
            faces_err = errs.get("faces", {})
            f_diff = faces_err.get("flicker_diff", [])
            f_same = faces_err.get("flicker_same", [])
            rev_ids = faces_err.get("reversed", [])

            if rev_ids:
                n_flipped += len(rev_ids)
                rev_pts_m = t_in.positions[t_in.face_v[rev_ids]].mean(axis=1) * INCH_TO_METRE
                rev_mats = t_in.face_material[rev_ids]
                t_in.face_v[rev_ids] = t_in.face_v[rev_ids][:, [0, 2, 1]]
                t_in.face_vt[rev_ids] = t_in.face_vt[rev_ids][:, [0, 2, 1]]
                t_in.face_vn[rev_ids] = t_in.face_vn[rev_ids][:, [0, 2, 1]]

                # Mirror flip on matching CleanPolyMesh faces by nearest centroid + material
                if len(p_cur.faces_v) > 0:
                    p_cens = np.asarray([p_cur.positions[fv].mean(axis=0) for fv in p_cur.faces_v], dtype=np.float64)
                    p_norms = p_cur.normals.tolist()
                    for r_pt, r_mi in zip(rev_pts_m, rev_mats):
                        same_m = np.flatnonzero(p_cur.face_material == int(r_mi))
                        if len(same_m) == 0:
                            continue
                        d = np.linalg.norm(p_cens[same_m] - r_pt[None, :], axis=1)
                        best_pos = int(np.argmin(d))
                        best_i = int(same_m[best_pos])
                        if d[best_pos] <= 0.05:
                            p_cur.faces_v[best_i].reverse()
                            p_cur.faces_vt[best_i].reverse()
                            p_cur.faces_vn[best_i].reverse()
                            nid = p_cur.faces_vn[best_i][0]
                            if 0 <= nid < len(p_norms):
                                ni_new = len(p_norms)
                                p_norms.append([-p_norms[nid][0], -p_norms[nid][1], -p_norms[nid][2]])
                                p_cur.faces_vn[best_i] = [ni_new] * len(p_cur.faces_v[best_i])
                    p_cur.normals = np.asarray(p_norms, dtype=np.float64)

            fl_pairs = errs.get("flicker_pairs", [])
            if fl_pairs and (f_diff or f_same):
                pts_m = np.asarray(t_in.positions, dtype=np.float64)[t_in.face_v] * INCH_TO_METRE
                areas_m = 0.5 * np.linalg.norm(np.cross(pts_m[:, 1] - pts_m[:, 0], pts_m[:, 2] - pts_m[:, 0]), axis=1)
                deg: dict[int, int] = {}
                for pair in fl_pairs:
                    fa, fb = int(pair[0]), int(pair[1])
                    deg[fa] = deg.get(fa, 0) + 1
                    deg[fb] = deg.get(fb, 0) + 1
                victims: set[int] = set()
                for pair in fl_pairs:
                    fa, fb = int(pair[0]), int(pair[1])
                    if fa in victims or fb in victims:
                        continue
                    if deg.get(fa, 0) > deg.get(fb, 0) and areas_m[fa] <= areas_m[fb]:
                        victims.add(fa)
                    elif deg.get(fb, 0) > deg.get(fa, 0) and areas_m[fb] <= areas_m[fa]:
                        victims.add(fb)
                    elif areas_m[fa] <= areas_m[fb]:
                        victims.add(fa)
                    else:
                        victims.add(fb)

                if victims:
                    v_list = sorted(victims)
                    drop_cens_m = pts_m[v_list].mean(axis=1)
                    drop_mats = t_in.face_material[v_list]
                    drop_areas_m = areas_m[v_list]

                    drop_fl = np.zeros(t_in.n_faces, dtype=bool)
                    drop_fl[v_list] = True
                    t_in, _ = remove_faces(t_in, drop_fl)
                    t_in, _ = compact_mesh(t_in, {})
                    ovl_dropped += len(v_list)

                    # Mirror drop matching polygon on CleanPolyMesh
                    if len(p_cur.faces_v) > 0:
                        p_cens = np.asarray([p_cur.positions[fv].mean(axis=0) for fv in p_cur.faces_v], dtype=np.float64)
                        p_areas = np.zeros(len(p_cur.faces_v), dtype=np.float64)
                        for pi, fv in enumerate(p_cur.faces_v):
                            if len(fv) >= 3:
                                p0 = p_cur.positions[fv[0]]
                                acc = np.zeros(3, dtype=np.float64)
                                for kk in range(1, len(fv) - 1):
                                    acc += np.cross(p_cur.positions[fv[kk]] - p0, p_cur.positions[fv[kk + 1]] - p0)
                                p_areas[pi] = 0.5 * float(np.linalg.norm(acc))
                        p_drop: set[int] = set()
                        for dc, dm, da in zip(drop_cens_m, drop_mats, drop_areas_m):
                            same_m = np.flatnonzero(p_cur.face_material == int(dm))
                            if len(same_m) == 0:
                                continue
                            d = np.linalg.norm(p_cens[same_m] - dc[None, :], axis=1)
                            cand_pos = np.flatnonzero(d <= 0.02)
                            for cp in cand_pos:
                                pi = int(same_m[cp])
                                if p_areas[pi] <= max(2.0 * da, 1e-6) and da <= max(2.0 * p_areas[pi], 1e-6):
                                    p_drop.add(pi)
                        if p_drop:
                            keep_mask = [i for i in range(len(p_cur.faces_v)) if i not in p_drop]
                            p_cur = CleanPolyMesh(
                                positions=p_cur.positions,
                                uvs=p_cur.uvs,
                                normals=p_cur.normals,
                                faces_v=[p_cur.faces_v[i] for i in keep_mask],
                                faces_vt=[p_cur.faces_vt[i] for i in keep_mask],
                                faces_vn=[p_cur.faces_vn[i] for i in keep_mask],
                                face_material=p_cur.face_material[keep_mask],
                                materials=p_cur.materials,
                                mtllib=p_cur.mtllib,
                                coord_decimals=p_cur.coord_decimals,
                                units=p_cur.units,
                                face_groups=[p_cur.face_groups[i] for i in keep_mask] if p_cur.face_groups else None,
                            )
                    continue

            if not f_diff and not f_same and not rev_ids:
                break

        t_cur = copy.deepcopy(t_in)
        t_cur.positions = np.asarray(t_cur.positions, dtype=np.float64) * INCH_TO_METRE
        t_cur.units = "metres"

    return p_cur, t_cur, {
        "floor_cracks_healed": int(n_cracks),
        "needle_slivers_purged": int(n_slivers),
        "coplanar_overlaps_dropped": int(ovl_dropped),
        "normals_flipped": int(n_flipped),
    }


def _roof_z_north_gable(x: float) -> float:
    """Exact linear gable roof height along the North penthouse parapet (`X in [5.75..41.00]`)."""
    if x <= 22.0:
        return 34.000 - (22.0 - float(x)) / 19.0
    return 34.000 - (float(x) - 22.0) / 38.0


def repair_north_roof_ledge_and_parapet(
    mesh: MeshData,
    *,
    z_trough_lo: float = 29.750,
    z_trough_hi: float = 30.000,
    z_parapet_clip: float = 32.000,
    d_parapet_in: float = -12.333,
    d_pent_out: float = -13.282,
    d_pent_in: float = -13.756,
    x_west: float = 6.000,
    x_west_outer: float = 6.250,
    x_ridge: float = 22.000,
    x_east: float = 40.750,
    normal_xy: tuple[float, float] = (0.31622776601683794, 0.9486832980505138),
    material_name: str = "minecraft_concrete_white_-1",
) -> tuple[MeshData, dict[str, int]]:
    """Seal the Z=29.75..30.00 North roof trough flush to X_east and align the upper white parapet to the sloped green roof."""
    if mesh.n_faces == 0:
        return mesh, {"trough_removed": 0, "trough_added": 0, "parapet_removed": 0, "parapet_clipped": 0, "parapet_added": 0}

    nlen = math.hypot(float(normal_xy[0]), float(normal_xy[1]))
    nx, ny = float(normal_xy[0]) / nlen, float(normal_xy[1]) / nlen
    tx, ty = ny, -nx
    if tx < 0.0:
        tx, ty = -tx, -ty

    def _y_on(x: float, d: float) -> float:
        return (d - nx * x) / ny

    pos = np.asarray(mesh.positions, dtype=np.float64)
    fv = np.asarray(mesh.face_v, dtype=np.int64)
    pts = pos[fv]
    d_verts = pts[:, :, 0] * nx + pts[:, :, 1] * ny
    t_verts = pts[:, :, 0] * tx + pts[:, :, 1] * ty

    # Guard for small synthetic/unit meshes without the North diagonal roof trough/penthouse
    has_north_trough = bool(
        np.any(
            (pts[:, :, 2].mean(axis=1) >= 29.70)
            & (pts[:, :, 2].mean(axis=1) <= 30.10)
            & (d_verts.mean(axis=1) >= -13.32)
            & (d_verts.mean(axis=1) <= -11.80)
            & (pts[:, :, 0].mean(axis=1) >= 6.0)
            & (pts[:, :, 0].mean(axis=1) <= 41.0)
        )
    )
    has_north_parapet = bool(
        np.any(
            (pts[:, :, 2].max(axis=1) >= 32.05)
            & (d_verts.mean(axis=1) >= -13.78)
            & (d_verts.mean(axis=1) <= -13.26)
            & (pts[:, :, 0].mean(axis=1) >= 6.0)
            & (pts[:, :, 0].mean(axis=1) <= 41.0)
        )
    )
    if not has_north_trough and not has_north_parapet:
        return mesh, {"trough_removed": 0, "trough_added": 0, "parapet_removed": 0, "parapet_clipped": 0, "parapet_added": 0}

    drop_mask = np.zeros(mesh.n_faces, dtype=bool)
    trough_removed = 0
    parapet_removed = 0
    parapet_clipped = 0

    clip_tris: list[tuple[list[np.ndarray], list[np.ndarray], np.ndarray, int]] = []
    uvs_arr = np.asarray(mesh.uvs, dtype=np.float64) if len(mesh.uvs) > 0 else np.zeros((0, 2), dtype=np.float64)
    fvt_arr = np.asarray(mesh.face_vt, dtype=np.int64) if len(mesh.face_vt) > 0 else np.full((mesh.n_faces, 3), -1, dtype=np.int64)
    fn_arr = face_normals(pos, fv, np.ones(mesh.n_faces, dtype=bool))

    for fi in range(mesh.n_faces):
        fpts = pts[fi]
        z0, z1 = float(fpts[:, 2].min()), float(fpts[:, 2].max())
        d0, d1 = float(d_verts[fi].min()), float(d_verts[fi].max())
        dm = float(d_verts[fi].mean())
        t0, t1 = float(t_verts[fi].min()), float(t_verts[fi].max())
        x0, x1 = float(fpts[:, 0].min()), float(fpts[:, 0].max())
        mn = mesh.materials[int(mesh.face_material[fi])].lower()

        # 1. Remove old Z=29.75..30.00 roof trough cover/step faces inside [d_pent_in, d_parapet_in]
        if (
            has_north_trough
            and z0 >= z_trough_lo - 0.015
            and z1 <= z_trough_hi + 0.015
            and d0 >= d_pent_in - 0.005
            and d1 <= d_parapet_in + 0.005
            and t0 >= 10.45
            and t1 <= 47.60
            and "15574983" not in mn
        ):
            drop_mask[fi] = True
            trough_removed += 1
            continue

        # 2. Remove/clip non-green coarse stepped white parapet wall above z_parapet_clip in [d_pent_in, d_pent_out]
        if (
            has_north_parapet
            and "15574983" not in mn
            and d0 >= d_pent_in - 0.006
            and d1 <= d_pent_out + 0.006
            and dm >= d_pent_in - 0.004
            and dm <= d_pent_out + 0.004
            and x0 >= x_west - 0.02
            and x1 <= x_east + 0.02
            and z1 > z_parapet_clip + 0.002
        ):
            if z0 >= z_parapet_clip - 0.002:
                drop_mask[fi] = True
                parapet_removed += 1
            else:
                # Clip spanning triangle cleanly at Z <= z_parapet_clip via Sutherland-Hodgman
                drop_mask[fi] = True
                parapet_clipped += 1
                vtx = [fpts[k].copy() for k in range(3)]
                tcs = [
                    uvs_arr[fvt_arr[fi, k]].copy() if (len(uvs_arr) > 0 and fvt_arr[fi, k] >= 0) else np.array([fpts[k, 0], fpts[k, 2]])
                    for k in range(3)
                ]
                out_p: list[np.ndarray] = []
                out_t: list[np.ndarray] = []
                for k in range(3):
                    p_cur, uv_cur = vtx[k], tcs[k]
                    p_nxt, uv_nxt = vtx[(k + 1) % 3], tcs[(k + 1) % 3]
                    in_c = p_cur[2] <= z_parapet_clip
                    in_n = p_nxt[2] <= z_parapet_clip
                    if in_c:
                        out_p.append(p_cur)
                        out_t.append(uv_cur)
                    if in_c != in_n:
                        dz = p_nxt[2] - p_cur[2]
                        alpha = (z_parapet_clip - p_cur[2]) / dz if abs(dz) > 1e-12 else 0.0
                        alpha = min(max(float(alpha), 0.0), 1.0)
                        ip = p_cur + alpha * (p_nxt - p_cur)
                        ip[2] = float(z_parapet_clip)
                        iuv = uv_cur + alpha * (uv_nxt - uv_cur)
                        out_p.append(ip)
                        out_t.append(iuv)
                for k in range(1, len(out_p) - 1):
                    p_tri = [out_p[0], out_p[k], out_p[k + 1]]
                    uv_tri = [out_t[0], out_t[k], out_t[k + 1]]
                    if float(np.linalg.norm(np.cross(p_tri[1] - p_tri[0], p_tri[2] - p_tri[0]))) > 1e-8:
                        clip_tris.append((p_tri, uv_tri, fn_arr[fi].copy(), int(mesh.face_material[fi])))

    work = mesh
    if np.any(drop_mask):
        work, _ = remove_faces(work, drop_mask)
        work, _ = compact_mesh(work, {})

    out = copy.deepcopy(work)
    if material_name in out.materials:
        mat_idx = out.materials.index(material_name)
    else:
        mat_idx = len(out.materials)
        out.materials.append(material_name)

    extra_pos: list[list[float]] = []
    extra_uvs: list[list[float]] = []
    extra_norms: list[list[float]] = []
    extra_fv: list[list[int]] = []
    extra_fvt: list[list[int]] = []
    extra_fvn: list[list[int]] = []
    extra_fmat: list[int] = []

    def _emit_tri(p0: np.ndarray, p1: np.ndarray, p2: np.ndarray, uv0: np.ndarray, uv1: np.ndarray, uv2: np.ndarray, target_n: np.ndarray, m_i: int) -> int:
        cr = np.cross(p1 - p0, p2 - p0)
        clen = float(np.linalg.norm(cr))
        if clen < 1e-9:
            return 0
        if float(np.dot(cr, target_n)) < 0.0:
            pts_o = [p0, p2, p1]
            uv_o = [uv0, uv2, uv1]
            n_emit = -cr / clen
        else:
            pts_o = [p0, p1, p2]
            uv_o = [uv0, uv1, uv2]
            n_emit = cr / clen
        vb = len(extra_pos)
        vtb = len(extra_uvs)
        ni = len(extra_norms)
        extra_norms.append([float(n_emit[0]), float(n_emit[1]), float(n_emit[2])])
        for p_v, uv_v in zip(pts_o, uv_o):
            extra_pos.append([float(p_v[0]), float(p_v[1]), float(p_v[2])])
            extra_uvs.append([float(uv_v[0]), float(uv_v[1])])
        extra_fv.append([vb, vb + 1, vb + 2])
        extra_fvt.append([vtb, vtb + 1, vtb + 2])
        extra_fvn.append([ni, ni, ni])
        extra_fmat.append(int(m_i))
        return 1

    def _emit_quad(p0: np.ndarray, p1: np.ndarray, p2: np.ndarray, p3: np.ndarray, target_n: np.ndarray, m_i: int) -> int:
        def _uv(p: np.ndarray) -> np.ndarray:
            if abs(target_n[2]) > 0.7:
                return np.array([float(p[0]), float(p[1])], dtype=np.float64)
            u_coord = float(p[0] * tx + p[1] * ty) if abs(target_n[0] * nx + target_n[1] * ny) > 0.5 else float(p[1])
            return np.array([u_coord, float(p[2])], dtype=np.float64)

        u0, u1, u2, u3 = _uv(p0), _uv(p1), _uv(p2), _uv(p3)
        return _emit_tri(p0, p1, p2, u0, u1, u2, target_n, m_i) + _emit_tri(p0, p2, p3, u0, u2, u3, target_n, m_i)

    # Re-append Z<=z_parapet_clip clipped triangles
    for p_tri, uv_tri, fn_v, m_orig in clip_tris:
        _emit_tri(p_tri[0], p_tri[1], p_tri[2], uv_tri[0], uv_tri[1], uv_tri[2], fn_v, m_orig)

    trough_added = 0
    if has_north_trough:
        # Rebuild exact zero-gap Z=29.75..30.00 trough cover extended flush to inline penthouse inner edge d_pent_in
        p_wi = np.array([x_west, _y_on(x_west, d_pent_in)], dtype=np.float64)
        p_wtop_i = np.array([x_west, _y_on(x_west, d_pent_out)], dtype=np.float64)
        p_wo = np.array([x_west_outer, _y_on(x_west_outer, d_parapet_in)], dtype=np.float64)
        p_ei = np.array([x_east, _y_on(x_east, d_pent_in)], dtype=np.float64)
        p_etop_i = np.array([x_east, _y_on(x_east, d_pent_out)], dtype=np.float64)
        p_eo = np.array([x_east, _y_on(x_east, d_parapet_in)], dtype=np.float64)

        b_wi = np.array([p_wi[0], p_wi[1], z_trough_lo])
        b_wo = np.array([p_wo[0], p_wo[1], z_trough_lo])
        b_ei = np.array([p_ei[0], p_ei[1], z_trough_lo])
        b_eo = np.array([p_eo[0], p_eo[1], z_trough_lo])

        t_wi = np.array([p_wi[0], p_wi[1], z_trough_hi])
        t_wtop_i = np.array([p_wtop_i[0], p_wtop_i[1], z_trough_hi])
        t_wo = np.array([p_wo[0], p_wo[1], z_trough_hi])
        t_ei = np.array([p_ei[0], p_ei[1], z_trough_hi])
        t_etop_i = np.array([p_etop_i[0], p_etop_i[1], z_trough_hi])
        t_eo = np.array([p_eo[0], p_eo[1], z_trough_hi])

        # Bottom soffit (-Z) across [d_pent_in, d_parapet_in] & exterior top cap (+Z) strictly on [d_pent_out, d_parapet_in]
        trough_added += _emit_quad(b_wi, b_ei, b_eo, b_wo, np.array([0.0, 0.0, -1.0]), mat_idx)
        trough_added += _emit_quad(t_wtop_i, t_wo, t_eo, t_etop_i, np.array([0.0, 0.0, +1.0]), mat_idx)
        # Inner inline vertical drop face at d_pent_in (normal facing South/inside -n_ang, coplanar with penthouse inner wall)
        trough_added += _emit_quad(b_wi, b_ei, t_ei, t_wi, np.array([-nx, -ny, 0.0]), mat_idx)
        trough_added += _emit_quad(b_wo, b_eo, t_eo, t_wo, np.array([-nx, -ny, 0.0]), mat_idx)
        w_edge = p_wo - p_wi
        w_out = np.array([-w_edge[1], w_edge[0], 0.0])  # outward (pointing West away from slab)
        if float(w_out[0]) > 0.0:
            w_out = -w_out
        trough_added += _emit_quad(b_wi, b_wo, t_wo, t_wi, w_out, mat_idx)
        trough_added += _emit_quad(b_eo, b_ei, t_ei, t_eo, np.array([1.0, 0.0, 0.0]), mat_idx)

    parapet_added = 0
    if has_north_parapet:
        # Smooth 2-segment sloped gable parapet (x_west -> x_ridge -> x_east) flush with _roof_z_north_gable(X)
        segments = [(x_west, x_ridge), (x_ridge, x_east)]
        for s_idx, (xa, xb) in enumerate(segments):
            za, zb = _roof_z_north_gable(xa), _roof_z_north_gable(xb)
            slope_x = (zb - za) / (xb - xa)

            ao_b = np.array([xa, _y_on(xa, d_pent_out), z_parapet_clip])
            bo_b = np.array([xb, _y_on(xb, d_pent_out), z_parapet_clip])
            ao_t = np.array([xa, _y_on(xa, d_pent_out), za])
            bo_t = np.array([xb, _y_on(xb, d_pent_out), zb])

            ai_b = np.array([xa, _y_on(xa, d_pent_in), z_parapet_clip])
            bi_b = np.array([xb, _y_on(xb, d_pent_in), z_parapet_clip])
            ai_t = np.array([xa, _y_on(xa, d_pent_in), za])
            bi_t = np.array([xb, _y_on(xb, d_pent_in), zb])

            parapet_added += _emit_quad(ao_b, bo_b, bo_t, ao_t, np.array([nx, ny, 0.0]), mat_idx)
            parapet_added += _emit_quad(ai_b, bi_b, bi_t, ai_t, np.array([-nx, -ny, 0.0]), mat_idx)
            parapet_added += _emit_quad(ai_t, bi_t, bo_t, ao_t, np.array([-slope_x, 0.0, 1.0]), mat_idx)
            parapet_added += _emit_quad(ao_b, bo_b, bi_b, ai_b, np.array([0.0, 0.0, -1.0]), mat_idx)
            if s_idx == 0:
                parapet_added += _emit_quad(ai_b, ao_b, ao_t, ai_t, np.array([-1.0, 0.0, 0.0]), mat_idx)
            if s_idx == len(segments) - 1:
                parapet_added += _emit_quad(bo_b, bi_b, bi_t, bo_t, np.array([1.0, 0.0, 0.0]), mat_idx)

    out = _append_geometry_to_mesh(out, extra_pos, extra_uvs, extra_norms, extra_fv, extra_fvt, extra_fvn, extra_fmat)
    return out, {
        "trough_removed": int(trough_removed),
        "trough_added": int(trough_added),
        "parapet_removed": int(parapet_removed),
        "parapet_clipped": int(parapet_clipped),
        "parapet_added": int(parapet_added),
    }


def purge_loose_micro_fragments(
    poly_mesh: CleanPolyMesh,
    tri_mesh: MeshData,
    *,
    max_area_m2: float = 0.005,
    max_passes: int = 3,
    weld_tol_m: float = 0.001,
    protect_exterior: bool = False,
) -> tuple[CleanPolyMesh, MeshData, dict[str, Any]]:
    """Weld sub-mm vertices on `tri_mesh`, protect exterior trim when requested, and purge micro-fragments."""
    from dataclasses import replace as dc_replace
    from engine.detectors.fragments import detect_fragments
    from engine.fixes.pipeline import FixProfile, sliver_width_bound
    from engine.pipeline import analyse_topology
    from engine.validate.facade_integrity import EXP_OUTSIDE, classify_exposure, compute_side_exposure

    if tri_mesh.n_faces == 0:
        return poly_mesh, tri_mesh, {
            "loose_tris_purged": 0,
            "loose_polys_purged": 0,
            "welded_verts_collapsed": 0,
            "exterior_protected": 0,
            "purged_centroids": [],
        }

    profile = FixProfile()
    p_cur = poly_mesh
    t_cur = tri_mesh
    welded_verts_collapsed = 0

    if weld_tol_m > 0.0 and len(t_cur.positions) > 0:
        pos_m = np.asarray(t_cur.positions, dtype=np.float64)
        n_before_v = len(pos_m)
        q = np.round(pos_m / float(weld_tol_m)).astype(np.int64)
        _, inv = np.unique(q, axis=0, return_inverse=True)
        n_u = int(inv.max()) + 1
        w_pos = np.zeros((n_u, 3), dtype=np.float64)
        cnt = np.bincount(inv)
        for ax in range(3):
            w_pos[:, ax] = np.bincount(inv, weights=pos_m[:, ax]) / cnt
        w_fv = inv[np.asarray(t_cur.face_v, dtype=np.int64)]
        keep = (w_fv[:, 0] != w_fv[:, 1]) & (w_fv[:, 1] != w_fv[:, 2]) & (w_fv[:, 2] != w_fv[:, 0])
        w_fv = w_fv[keep]
        n_before_f = int(t_cur.n_faces)
        t_cur = dc_replace(
            t_cur,
            positions=w_pos,
            face_v=w_fv,
            face_vt=t_cur.face_vt[keep] if (t_cur.face_vt is not None and len(t_cur.face_vt) == n_before_f) else t_cur.face_vt,
            face_vn=t_cur.face_vn[keep] if (t_cur.face_vn is not None and len(t_cur.face_vn) == n_before_f) else t_cur.face_vn,
            face_material=t_cur.face_material[keep],
            face_line=t_cur.face_line[keep] if (t_cur.face_line is not None and len(t_cur.face_line) == n_before_f) else t_cur.face_line,
        )
        t_cur, _ = compact_mesh(t_cur, {})
        welded_verts_collapsed = int(max(0, n_before_v - len(t_cur.positions)))

    tris_purged = 0
    polys_purged = 0
    exterior_protected = 0
    purged_centroids: list[list[float]] = []

    for _ in range(max_passes):
        t_in = copy.deepcopy(t_cur)
        t_in.positions = np.asarray(t_in.positions, dtype=np.float64) / INCH_TO_METRE
        t_in.units = "inches"
        topo = analyse_topology(t_in, frozenset(), coplanar_angle=profile.coplanar_angle, soft_angle=profile.soft_angle)
        pos, faces, ok = topo.positions_w, topo.face_w, topo.ok
        centre = (pos.min(axis=0) + pos.max(axis=0)) / 2.0
        positions_c = pos - centre
        ok_ids = np.nonzero(ok)[0]
        fr = detect_fragments(
            positions_c,
            faces[ok_ids],
            profile,
            contact_tol=1.5 * float(topo.quanta.max()),
            max_width=sliver_width_bound(topo.quanta, profile),
        )
        loose_mask = ~ok
        loose_mask[ok_ids[fr.fragments | fr.slivers]] = True

        pos_cur = np.asarray(t_cur.positions, dtype=np.float64)
        fv_cur = np.asarray(t_cur.face_v, dtype=np.int64)
        pts_m = pos_cur[fv_cur]
        areas_m2 = 0.5 * np.linalg.norm(np.cross(pts_m[:, 1] - pts_m[:, 0], pts_m[:, 2] - pts_m[:, 0]), axis=1)

        if protect_exterior and len(fv_cur) > 0:
            fn = face_normals(pos_cur, fv_cur, np.ones(len(fv_cur), dtype=bool))
            ok_n = (~np.isnan(fn).any(axis=1)) & (np.linalg.norm(fn, axis=1) > 0.5)
            ctr_m = (pos_cur.min(axis=0) + pos_cur.max(axis=0)) / 2.0
            fb, bb = compute_side_exposure(pos_cur - ctr_m, fv_cur, ok_n, n_dirs=64)
            ext_mask = classify_exposure(fb + bb, ok_n) == EXP_OUTSIDE
            cand_mask = loose_mask & (areas_m2 <= float(max_area_m2))
            exterior_protected = int((cand_mask & ext_mask).sum())
            drop_t = (~ok) | (cand_mask & (~ext_mask))
        else:
            drop_t = loose_mask & (areas_m2 <= float(max_area_m2))

        n_drop = int(drop_t.sum())
        if n_drop == 0:
            break

        drop_idx = np.flatnonzero(drop_t)
        drop_cens = pts_m[drop_idx].mean(axis=1)
        drop_mats = t_cur.face_material[drop_idx]
        drop_areas = areas_m2[drop_idx]
        purged_centroids.extend([[float(x), float(y), float(z)] for x, y, z in drop_cens])

        t_cur, _ = remove_faces(t_cur, drop_t)
        t_cur, _ = compact_mesh(t_cur, {})
        tris_purged += n_drop

        if len(p_cur.faces_v) > 0:
            p_pos = np.asarray(p_cur.positions, dtype=np.float64)
            p_cens = np.asarray([p_pos[fv].mean(axis=0) for fv in p_cur.faces_v], dtype=np.float64)
            p_areas = np.zeros(len(p_cur.faces_v), dtype=np.float64)
            for pi, fv in enumerate(p_cur.faces_v):
                if len(fv) >= 3:
                    p0 = p_pos[fv[0]]
                    acc = np.zeros(3, dtype=np.float64)
                    for kk in range(1, len(fv) - 1):
                        acc += np.cross(p_pos[fv[kk]] - p0, p_pos[fv[kk + 1]] - p0)
                    p_areas[pi] = 0.5 * float(np.linalg.norm(acc))
            p_drop: set[int] = set()
            for dc, dm, da in zip(drop_cens, drop_mats, drop_areas):
                same_m = np.flatnonzero(p_cur.face_material == int(dm))
                if len(same_m) == 0:
                    continue
                dists = np.linalg.norm(p_cens[same_m] - dc[None, :], axis=1)
                for cp in np.flatnonzero(dists <= 0.008):
                    pi = int(same_m[cp])
                    if p_areas[pi] <= float(max_area_m2) * 2.5 and p_areas[pi] <= max(3.0 * da, 1e-6):
                        p_drop.add(pi)
            if p_drop:
                keep_mask = [i for i in range(len(p_cur.faces_v)) if i not in p_drop]
                polys_purged += len(p_drop)
                p_cur = CleanPolyMesh(
                    name=p_cur.name,
                    positions=p_cur.positions,
                    uvs=p_cur.uvs,
                    normals=p_cur.normals,
                    faces_v=[p_cur.faces_v[i] for i in keep_mask],
                    faces_vt=[p_cur.faces_vt[i] for i in keep_mask],
                    faces_vn=[p_cur.faces_vn[i] for i in keep_mask],
                    face_material=p_cur.face_material[keep_mask],
                    materials=p_cur.materials,
                    mtllib=p_cur.mtllib,
                    coord_decimals=p_cur.coord_decimals,
                    units=p_cur.units,
                    face_groups=[p_cur.face_groups[i] for i in keep_mask] if p_cur.face_groups else None,
                )

    return p_cur, t_cur, {
        "loose_tris_purged": int(tris_purged),
        "loose_polys_purged": int(polys_purged),
        "welded_verts_collapsed": int(welded_verts_collapsed),
        "exterior_protected": int(exterior_protected),
        "purged_centroids": purged_centroids,
    }


def _scale_m_to_in(mesh: MeshData) -> MeshData:
    m = copy.deepcopy(mesh)
    m.positions = np.asarray(m.positions, dtype=np.float64) / INCH_TO_METRE
    m.units = "inches"
    return m


def compute_truly_buried_cavity_mask(
    tri_mesh_in: MeshData,
    raw_ref_in: MeshData,
    *,
    dense_grid_in: float = 19.685,
    n_dirs: int = 128,
) -> tuple[np.ndarray, int]:
    """Identify genuinely buried cavity faces on `tri_mesh_in` (inches) unseen by exterior, raw 7-pt outer, dense/raw room probes, or walkable floors."""
    from engine.validate.facade_integrity import BARY7, EXP_OUTSIDE, classify_exposure, compute_side_exposure

    if tri_mesh_in.n_faces == 0:
        return np.zeros(0, dtype=bool), 0

    vis1 = compute_whole_building_visibility(tri_mesh_in, n_ext_dirs=n_dirs, n_int_dirs=n_dirs)
    ext_vis = np.asarray(vis1["ext_visible"], dtype=bool)
    int_vis_1m = np.asarray(vis1["int_visible"], dtype=bool)

    m_r, _ = sampling.recentred(tri_mesh_in)
    caster_v = visibility.build_caster(m_r)
    probes_half = viewpoints.interior_probes(m_r, eye=63.0, headroom=70.0, grid=float(dense_grid_in), caster=caster_v)
    int_hits_dense = np.zeros(tri_mesh_in.n_faces, dtype=np.int64)
    if len(probes_half) > 0:
        probes_all = np.vstack([
            probes_half,
            probes_half + np.array([0.0, 0.0, -36.0]),
            probes_half + np.array([0.0, 0.0, 30.0]),
        ])
        dirs = viewpoints.outside_directions(n_dirs)
        cb = EmbreeCaster(m_r.positions, m_r.face_v)
        for i in range(0, len(probes_all), 2000):
            pb = probes_all[i : i + 2000]
            hf, _ = cb.first_hit(np.repeat(pb, len(dirs), axis=0), np.tile(dirs, (len(pb), 1)))
            v = hf[hf >= 0]
            if len(v):
                np.add.at(int_hits_dense, v, 1)
    int_vis_dense = int_vis_1m | (int_hits_dense > 0)

    # Guard 1: raw_ref 256-dir room probes cast onto tri_mesh_in
    raw_r, _ = sampling.recentred(raw_ref_in)
    raw_cv = visibility.build_caster(raw_r)
    raw_probes = viewpoints.interior_probes(raw_r, eye=63.0, headroom=80.0, grid=39.37, caster=raw_cv)
    raw_room_hit = np.zeros(tri_mesh_in.n_faces, dtype=np.int64)
    raw_ctr = (raw_ref_in.positions.min(axis=0) + raw_ref_in.positions.max(axis=0)) / 2.0
    if len(raw_probes) > 0:
        cb_m = EmbreeCaster(tri_mesh_in.positions - raw_ctr, tri_mesh_in.face_v)
        rp_all = np.vstack([
            raw_probes,
            raw_probes + np.array([0.0, 0.0, -36.0]),
            raw_probes + np.array([0.0, 0.0, 30.0]),
        ])
        dirs256 = viewpoints.outside_directions(256)
        for i in range(0, len(rp_all), 1500):
            pb = rp_all[i : i + 1500]
            hf, _ = cb_m.first_hit(np.repeat(pb, len(dirs256), axis=0), np.tile(dirs256, (len(pb), 1)))
            v = hf[hf >= 0]
            if len(v):
                np.add.at(raw_room_hit, v, 1)

    # Guard 2: strict exterior exposure on tri_mesh_in
    ctr_t = (tri_mesh_in.positions.min(axis=0) + tri_mesh_in.positions.max(axis=0)) / 2.0
    fn_in = face_normals(tri_mesh_in.positions, tri_mesh_in.face_v, np.ones(tri_mesh_in.n_faces, dtype=bool))
    ok_n = (~np.isnan(fn_in).any(axis=1)) & (np.linalg.norm(fn_in, axis=1) > 0.5)
    fb, bb = compute_side_exposure(tri_mesh_in.positions - ctr_t, tri_mesh_in.face_v, ok_n, n_dirs=128)
    ext_vis_strict = classify_exposure(fb + bb, ok_n) == EXP_OUTSIDE

    # Guard 3: raw_ref EXP_OUTSIDE 7-point coverage protection (keeps recessed soffits/overhangs/roofs 100% intact)
    raw_outer_protected = np.zeros(tri_mesh_in.n_faces, dtype=bool)
    fn_b = face_normals(raw_ref_in.positions, raw_ref_in.face_v, np.ones(raw_ref_in.n_faces, dtype=bool))
    ok_b = (~np.isnan(fn_b).any(axis=1)) & (np.linalg.norm(fn_b, axis=1) > 0.5)
    fb_b, bb_b = compute_side_exposure(raw_ref_in.positions - raw_ctr, raw_ref_in.face_v, ok_b, n_dirs=128)
    outer_ids = np.flatnonzero(ok_b & (classify_exposure(fb_b + bb_b, ok_b) == EXP_OUTSIDE))
    if len(outer_ids) > 0:
        after_caster = EmbreeCaster(tri_mesh_in.positions - raw_ctr, tri_mesh_in.face_v)
        pos_b_rc = raw_ref_in.positions - raw_ctr
        bary = np.asarray(BARY7, dtype=np.float64)
        for s in range(0, len(outer_ids), 2000):
            chunk = outer_ids[s : s + 2000]
            pts_o = pos_b_rc[raw_ref_in.face_v[chunk]]
            samp = np.einsum("kb,nbd->nkd", bary, pts_o).reshape(-1, 3)
            d_pos = np.repeat(fn_b[chunk], len(bary), axis=0)
            for sign in (1.0, -1.0):
                d_vec = sign * d_pos
                hf, ht = after_caster.first_hit(samp - 2.0 * d_vec, d_vec)
                ok_h = (hf >= 0) & (ht <= 4.0)
                if ok_h.any():
                    raw_outer_protected[hf[ok_h]] = True

    # Guard 4: walkable floor tops
    is_walk_top = np.array([
        (fn_in[i, 2] > 0.85) and ("quartz_block_top" in tri_mesh_in.materials[int(tri_mesh_in.face_material[i])].lower())
        for i in range(tri_mesh_in.n_faces)
    ], dtype=bool)

    buried_mask = (
        (~ext_vis)
        & (~ext_vis_strict)
        & (~raw_outer_protected)
        & (~int_vis_dense)
        & (raw_room_hit == 0)
        & (~is_walk_top)
    )
    return buried_mask, int(len(probes_half))


def purge_post_boolean_sealed_cavities(
    poly_mesh: CleanPolyMesh,
    tri_mesh: MeshData,
    raw_ref: MeshData,
    *,
    dense_grid_in: float = 19.685,
    n_dirs: int = 128,
) -> tuple[CleanPolyMesh, MeshData, dict[str, int]]:
    """Strip sealed cavity faces unseen by exterior rays, 0.5m dense probes, and raw outer/room probes."""
    if tri_mesh.n_faces == 0:
        return poly_mesh, tri_mesh, {
            "sealed_cavity_tris_purged": 0,
            "sealed_cavity_polys_purged": 0,
            "dense_probes_count": 0,
        }

    t_in = _scale_m_to_in(tri_mesh)
    raw_in = _scale_m_to_in(raw_ref)
    buried_mask, dense_cnt = compute_truly_buried_cavity_mask(t_in, raw_in, dense_grid_in=dense_grid_in, n_dirs=n_dirs)
    n_drop = int(buried_mask.sum())
    if n_drop == 0:
        return poly_mesh, tri_mesh, {
            "sealed_cavity_tris_purged": 0,
            "sealed_cavity_polys_purged": 0,
            "dense_probes_count": int(dense_cnt),
        }

    drop_idx = np.flatnonzero(buried_mask)
    pts_all = np.asarray(tri_mesh.positions, dtype=np.float64)[np.asarray(tri_mesh.face_v, dtype=np.int64)]
    pts_drop = pts_all[drop_idx]
    drop_mats = tri_mesh.face_material[drop_idx]
    drop_cr = np.cross(pts_drop[:, 1] - pts_drop[:, 0], pts_drop[:, 2] - pts_drop[:, 0])
    drop_nrms = drop_cr / np.maximum(np.linalg.norm(drop_cr, axis=1, keepdims=True), 1e-12)
    drop_bmin = pts_drop.min(axis=1) - 0.015
    drop_bmax = pts_drop.max(axis=1) + 0.015

    t_out, _ = remove_faces(tri_mesh, buried_mask)
    t_out, _ = compact_mesh(t_out, {})

    p_cur = poly_mesh
    polys_purged = 0
    if len(p_cur.faces_v) > 0:
        p_pos = np.asarray(p_cur.positions, dtype=np.float64)
        p_cens = np.asarray([p_pos[fv].mean(axis=0) for fv in p_cur.faces_v], dtype=np.float64)
        p_nrms = np.zeros((len(p_cur.faces_v), 3), dtype=np.float64)
        for pi, fv in enumerate(p_cur.faces_v):
            if len(fv) >= 3:
                p0 = p_pos[fv[0]]
                acc = np.zeros(3, dtype=np.float64)
                for kk in range(1, len(fv) - 1):
                    acc += np.cross(p_pos[fv[kk]] - p0, p_pos[fv[kk + 1]] - p0)
                nl = float(np.linalg.norm(acc))
                if nl > 1e-12:
                    p_nrms[pi] = acc / nl

        surv_pts = (
            np.asarray(t_out.positions, dtype=np.float64)[np.asarray(t_out.face_v, dtype=np.int64)]
            if t_out.n_faces > 0
            else np.zeros((0, 3, 3), dtype=np.float64)
        )
        surv_bmin = surv_pts.min(axis=1) - 0.015 if len(surv_pts) > 0 else np.zeros((0, 3))
        surv_bmax = surv_pts.max(axis=1) + 0.015 if len(surv_pts) > 0 else np.zeros((0, 3))
        surv_cr = np.cross(surv_pts[:, 1] - surv_pts[:, 0], surv_pts[:, 2] - surv_pts[:, 0]) if len(surv_pts) > 0 else np.zeros((0, 3))
        surv_nrms = surv_cr / np.maximum(np.linalg.norm(surv_cr, axis=1, keepdims=True), 1e-12) if len(surv_pts) > 0 else np.zeros((0, 3))

        p_drop: set[int] = set()
        for mat_id in np.unique(drop_mats):
            dm_idx = np.flatnonzero(drop_mats == int(mat_id))
            pm_idx = np.flatnonzero(p_cur.face_material == int(mat_id))
            if len(pm_idx) == 0:
                continue
            mat_name = p_cur.materials[int(mat_id)]
            surv_mid = t_out.materials.index(mat_name) if mat_name in t_out.materials else -1
            sm_idx = np.flatnonzero(t_out.face_material == surv_mid) if surv_mid >= 0 else np.zeros(0, dtype=np.int64)
            for pi in pm_idx:
                c = p_cens[pi]
                pn = p_nrms[pi]
                in_box = (
                    (c[0] >= drop_bmin[dm_idx, 0]) & (c[0] <= drop_bmax[dm_idx, 0])
                    & (c[1] >= drop_bmin[dm_idx, 1]) & (c[1] <= drop_bmax[dm_idx, 1])
                    & (c[2] >= drop_bmin[dm_idx, 2]) & (c[2] <= drop_bmax[dm_idx, 2])
                )
                if not in_box.any():
                    continue
                cand = dm_idx[in_box]
                p_dist = np.abs(np.einsum("ij,ij->i", c[None, :] - pts_drop[cand, 0], drop_nrms[cand]))
                n_dot = np.abs(np.einsum("ij,j->i", drop_nrms[cand], pn))
                if not ((p_dist <= 0.015) & (n_dot >= 0.99)).any():
                    continue
                # Ensure no surviving triangle of the same material & plane covers this centroid
                has_surv = False
                if len(sm_idx) > 0:
                    s_box = (
                        (c[0] >= surv_bmin[sm_idx, 0]) & (c[0] <= surv_bmax[sm_idx, 0])
                        & (c[1] >= surv_bmin[sm_idx, 1]) & (c[1] <= surv_bmax[sm_idx, 1])
                        & (c[2] >= surv_bmin[sm_idx, 2]) & (c[2] <= surv_bmax[sm_idx, 2])
                    )
                    if s_box.any():
                        scand = sm_idx[s_box]
                        sp_dist = np.abs(np.einsum("ij,ij->i", c[None, :] - surv_pts[scand, 0], surv_nrms[scand]))
                        sn_dot = np.abs(np.einsum("ij,j->i", surv_nrms[scand], pn))
                        has_surv = bool(((sp_dist <= 0.015) & (sn_dot >= 0.99)).any())
                if not has_surv:
                    p_drop.add(int(pi))
        if p_drop:
            keep_mask = [i for i in range(len(p_cur.faces_v)) if i not in p_drop]
            polys_purged = len(p_drop)
            p_cur = CleanPolyMesh(
                name=p_cur.name,
                positions=p_cur.positions,
                uvs=p_cur.uvs,
                normals=p_cur.normals,
                faces_v=[p_cur.faces_v[i] for i in keep_mask],
                faces_vt=[p_cur.faces_vt[i] for i in keep_mask],
                faces_vn=[p_cur.faces_vn[i] for i in keep_mask],
                face_material=p_cur.face_material[keep_mask],
                materials=p_cur.materials,
                mtllib=p_cur.mtllib,
                coord_decimals=p_cur.coord_decimals,
                units=p_cur.units,
                face_groups=[p_cur.face_groups[i] for i in keep_mask] if p_cur.face_groups else None,
            )

    return p_cur, t_out, {
        "sealed_cavity_tris_purged": int(n_drop),
        "sealed_cavity_polys_purged": int(polys_purged),
        "dense_probes_count": int(dense_cnt),
    }
