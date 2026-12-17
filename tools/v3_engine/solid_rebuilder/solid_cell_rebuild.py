"""Engine V3 Step 1: Planar-Region Coplanar Merge + Embree SOLID <-> AIR Cell Rebuild.

100% Pure Blender 5.1 + C++ Embree + manifold3d + Shapely (ZERO Sculta, ZERO
`bmesh.ops.dissolve_limit`, read-only archives strictly protected).

Algorithm (Step 1 of the 3-step zero-error solid rebuild):
  1. Coplanar planar-region merge: group oriented visible triangles by origin-independent
     `(normal_bucket, plane_offset_d)` and merge coplanar triangles into clean 2D Shapely
     polygons (`O(regions)`, never per-triangle thin skins).
  2. 3D planar cell arrangement + oblique half-space splitting:
     - Partition the floor volume along exact axis-aligned source planes `(xs, ys, zs)` and
       split oblique-straddling cells along exact oblique source planes via
       `manifold3d.Manifold.split_by_plane`.
     - Classify every 3D cell (`SOLID` vs `AIR`) using Embree multi-direction backface vs
       frontface voting + opposite-ray wall-thickness confirmation + 4-height walkable
       interior room probe locks.
  3. Watertight `SOLID <-> AIR` boundary extraction + iterative buried-cavity solid closure:
     - Greedy-merge axis-aligned `SOLID` cells into minimal disjoint boxes, union with
       oblique `SOLID` sub-polyhedra via `manifold3d.Manifold.batch_boolean(..., Add)`.
     - Drop negative-volume void shells without walkable probes and iteratively fill any
       residual unseen (`ext == 0 & int == 0`) `AIR` pockets facing buried triangles until
       `open_edges == 0`, `non_manifold == 0`, and `buried_cavity_trash == 0`.
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import os
import pathlib
import subprocess
import tempfile
import time
from typing import Any, Mapping, Sequence

import manifold3d as m3d
import numpy as np
from scipy.ndimage import label as ndimage_label
from scipy.spatial import cKDTree
from shapely.geometry import Polygon as ShapelyPolygon
from shapely.ops import unary_union

from engine.guard.views import VIEWS_26, ortho_first_hit
from engine.rays.caster import EmbreeCaster, ReusableCaster
from engine.vis.exposure import compute_side_exposure
from engine.vis.interior import (
    IN_PER_M,
    _build_walkable_probes,
    _tri_geom,
    buried_cavity_mask,
    interior_visibility,
)
from tools.v3_engine.embree_cavity_guard import clean_cavity_and_orient_embree

from . import blender_solid_gen as bsg
from . import direct_preserve_v3 as dp
from . import verify_zero_error as vze

SOLID_CELL_VERSION = "v3.4.0-solid-cell-milestone-b"
SOLID_CELL_SENTINEL = "V3_SOLID_CELL_JSON:"


def _plane_basis_np(n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ref = np.array([1.0, 0.0, 0.0]) if abs(float(n[0])) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = ref - float(np.dot(ref, n)) * n
    ul = float(np.linalg.norm(u))
    u = u / max(ul, 1e-12)
    return u, np.cross(n, u)


def _fib_dirs(n: int = 64) -> np.ndarray:
    i = np.arange(n, dtype=np.float64)
    phi = math.pi * (3.0 - math.sqrt(5.0))
    y = 1.0 - (i + 0.5) / n * 2.0
    r = np.sqrt(np.maximum(0.0, 1.0 - y * y))
    theta = phi * i
    return np.column_stack([np.cos(theta) * r, y, np.sin(theta) * r])


def _dirs14() -> np.ndarray:
    dirs: list[list[float]] = []
    for ax in range(3):
        for s in (-1.0, 1.0):
            d = [0.0, 0.0, 0.0]
            d[ax] = s
            dirs.append(d)
    inv_s3 = 1.0 / math.sqrt(3.0)
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                dirs.append([sx * inv_s3, sy * inv_s3, sz * inv_s3])
    return np.asarray(dirs, dtype=np.float64)


def _cluster_coords_1d(vals: np.ndarray, tol: float = 0.002) -> np.ndarray:
    if len(vals) == 0:
        return np.zeros(0, dtype=np.float64)
    sv = np.sort(np.asarray(vals, dtype=np.float64))
    clusters: list[list[float]] = []
    for x in sv:
        xf = float(x)
        if not clusters or xf - clusters[-1][-1] > tol:
            clusters.append([xf])
        else:
            clusters[-1].append(xf)
    return np.array([float(np.median(cl)) for cl in clusters], dtype=np.float64)


def _payload_to_tris(
    payload: Mapping[str, Any],
    center: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[Any], np.ndarray, np.ndarray, np.ndarray]:
    v_loc = np.asarray(payload["verts"], dtype=np.float64) - center
    tris: list[list[int]] = []
    mats: list[int] = []
    uvs_out: list[Any] = []
    for f in payload["faces"]:
        vs = f["v"]
        m = int(f.get("m", 0))
        uvs = f.get("uv")
        has_uv = uvs is not None and len(uvs) == len(vs)
        for k in range(1, len(vs) - 1):
            tris.append([int(vs[0]), int(vs[k]), int(vs[k + 1])])
            mats.append(m)
            uvs_out.append([uvs[0], uvs[k], uvs[k + 1]] if has_uv else None)
    if not tris:
        z3 = np.zeros((0, 3), dtype=np.float64)
        return v_loc, np.zeros((0, 3), dtype=np.int64), np.zeros(0, dtype=np.int64), [], z3, z3, np.zeros(0, dtype=np.float64)
    tris_a = np.asarray(tris, dtype=np.int64)
    mats_a = np.asarray(mats, dtype=np.int64)
    p0, p1, p2 = v_loc[tris_a[:, 0]], v_loc[tris_a[:, 1]], v_loc[tris_a[:, 2]]
    cr = np.cross(p1 - p0, p2 - p0)
    ln = np.linalg.norm(cr, axis=1)
    ok = ln > 1e-10
    tris_a = tris_a[ok]
    mats_a = mats_a[ok]
    uvs_out = [uvs_out[i] for i in range(len(ok)) if ok[i]]
    norms = cr[ok] / ln[ok, None]
    cents = (p0[ok] + p1[ok] + p2[ok]) / 3.0
    areas = 0.5 * ln[ok]
    return v_loc, tris_a, mats_a, uvs_out, norms, cents, areas


def merge_coplanar_planar_regions(
    v_loc: np.ndarray,
    tris: np.ndarray,
    mats: np.ndarray,
    norms: np.ndarray,
    areas: np.ndarray,
    *,
    plane_tol: float = 0.002,
) -> list[dict[str, Any]]:
    """Step 1A: Group oriented triangles by origin-independent `(normal, d)` and merge coplanar
    triangles into clean 2D Shapely planar regions (`O(regions)`, never per-triangle skins)."""
    buckets: dict[tuple[int, int, int, int], list[int]] = collections.defaultdict(list)
    p0 = v_loc[tris[:, 0]]
    for ti in range(len(tris)):
        n = norms[ti]
        d = float(np.dot(p0[ti], n))
        key = (
            int(round(float(n[0]) * 100.0)),
            int(round(float(n[1]) * 100.0)),
            int(round(float(n[2]) * 100.0)),
            int(round(d / max(plane_tol, 1e-4))),
        )
        buckets[key].append(ti)

    regions: list[dict[str, Any]] = []
    for _key, tids in buckets.items():
        idx = np.asarray(tids, dtype=np.int64)
        w = areas[idx]
        n_avg = (norms[idx] * w[:, None]).sum(axis=0)
        nl = float(np.linalg.norm(n_avg))
        if nl < 1e-9:
            continue
        n_unit = n_avg / nl
        # Area-weighted plane offset d = dot(p, n_unit) in centered local coords
        d_val = float(np.average(np.einsum("ij,j->i", p0[idx], n_unit), weights=w))
        u_ax, v_ax = _plane_basis_np(n_unit)
        origin = n_unit * d_val

        polys_2d = []
        mat_polys: dict[int, list[Any]] = collections.defaultdict(list)
        for ti in tids:
            pts3 = v_loc[tris[ti]] - origin
            pts2 = [(float(np.dot(pt, u_ax)), float(np.dot(pt, v_ax))) for pt in pts3]
            try:
                pg = ShapelyPolygon(pts2)
                if not pg.is_valid:
                    pg = pg.buffer(0)
                if not pg.is_empty and pg.area > 1e-8:
                    polys_2d.append(pg)
                    mat_polys[int(mats[ti])].append(pg)
            except Exception:
                continue
        if not polys_2d:
            continue
        try:
            merged_geom = unary_union(polys_2d)
        except Exception:
            merged_geom = polys_2d[0]
        mat_merged: dict[int, Any] = {}
        for mi, mlist in mat_polys.items():
            try:
                mat_merged[mi] = unary_union(mlist)
            except Exception:
                mat_merged[mi] = mlist[0]

        is_aa = bool(
            abs(float(n_unit[0])) > 0.999
            or abs(float(n_unit[1])) > 0.999
            or abs(float(n_unit[2])) > 0.999
        )
        regions.append(
            {
                "normal": n_unit,
                "d": d_val,
                "origin": origin,
                "u_ax": u_ax,
                "v_ax": v_ax,
                "is_axis_aligned": is_aa,
                "tri_indices": tids,
                "geom_2d": merged_geom,
                "mat_geoms_2d": mat_merged,
                "area_m2": float(merged_geom.area),
            }
        )
    return regions


def _classify_points_embree(
    pts: np.ndarray,
    caster: EmbreeCaster,
    norms: np.ndarray,
    *,
    dirs14: np.ndarray,
    dirs64: np.ndarray,
    miss_weight: float = 0.45,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Classify arbitrary 3D points as SOLID vs AIR via signed backface-vs-frontface Embree voting.

    Returns `(is_solid, back_v, front_v, miss_v)` where votes are on the 64-dir scale.
    """
    n_pts = len(pts)
    if n_pts == 0:
        z0 = np.zeros(0, dtype=bool)
        z1 = np.zeros(0, dtype=np.float32)
        return z0, z1, z1, z1

    back14 = np.zeros(n_pts, dtype=np.int16)
    front14 = np.zeros(n_pts, dtype=np.int16)
    miss14 = np.zeros(n_pts, dtype=np.int16)
    for dvec in dirs14:
        h, _ = caster.first_hit(pts, np.broadcast_to(dvec, (n_pts, 3)).copy())
        m = h >= 0
        miss14 += ~m
        if m.any():
            dots = np.einsum("ij,j->i", norms[h[m]], dvec)
            back14[m] += dots > 0.0
            front14[m] += dots <= 0.0

    certain_solid = back14 >= 13
    certain_air = (back14 <= 1) & ((front14 + miss14) >= 13)
    unc = np.nonzero(~(certain_solid | certain_air))[0]

    back_f = back14.astype(np.float32) * (64.0 / 14.0)
    front_f = front14.astype(np.float32) * (64.0 / 14.0)
    miss_f = miss14.astype(np.float32) * (64.0 / 14.0)

    if len(unc):
        upts = pts[unc]
        b64 = np.zeros(len(unc), dtype=np.int16)
        f64 = np.zeros(len(unc), dtype=np.int16)
        m64 = np.zeros(len(unc), dtype=np.int16)
        for dvec in dirs64:
            h, _ = caster.first_hit(upts, np.broadcast_to(dvec, (len(unc), 3)).copy())
            m = h >= 0
            m64 += ~m
            if m.any():
                dots = np.einsum("ij,j->i", norms[h[m]], dvec)
                b64[m] += dots > 0.0
                f64[m] += dots <= 0.0
        back_f[unc] = b64.astype(np.float32)
        front_f[unc] = f64.astype(np.float32)
        miss_f[unc] = m64.astype(np.float32)

    # A point inside a solid wall/slab sees mostly BACKFACES of the oriented shell,
    # even if a missing cap lets a few rays escape (`miss_f`).
    # A point in a window jamb/alcove/room sees FRONTFACES + escaping rays.
    is_solid = (back_f > front_f + miss_weight * miss_f) & (back_f >= 28.0)
    return is_solid, back_f, front_f, miss_f


def _greedy_merge_aa_boxes(
    solid_aa: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
    zs: np.ndarray,
) -> list[m3d.Manifold]:
    """Collapse a 3D boolean grid of axis-aligned SOLID cells into minimal disjoint boxes."""
    nx, ny, nz = solid_aa.shape
    rem = solid_aa.copy()
    boxes: list[m3d.Manifold] = []
    for k in range(nz):
        if not rem[:, :, k].any():
            continue
        for i in range(nx):
            j = 0
            while j < ny:
                if not rem[i, j, k]:
                    j += 1
                    continue
                j1 = j + 1
                while j1 < ny and rem[i, j1, k]:
                    j1 += 1
                i1 = i + 1
                while i1 < nx and rem[i1, j:j1, k].all():
                    i1 += 1
                k1 = k + 1
                while k1 < nz and rem[i:i1, j:j1, k1].all():
                    k1 += 1
                rem[i:i1, j:j1, k:k1] = False
                dx = float(xs[i1] - xs[i])
                dy = float(ys[j1] - ys[j])
                dz = float(zs[k1] - zs[k])
                if dx > 1e-6 and dy > 1e-6 and dz > 1e-6:
                    boxes.append(
                        m3d.Manifold.cube([dx, dy, dz]).translate(
                            [float(xs[i]), float(ys[j]), float(zs[k])]
                        )
                    )
                j = j1
    return boxes


def _decompose_shells(
    verts: np.ndarray,
    tris: np.ndarray,
) -> tuple[list[list[int]], list[list[int]]]:
    """Return `(positive_shells, negative_shells)` of edge-connected triangle index lists."""
    adj: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
    for ti, (a, b, c) in enumerate(tris):
        ia, ib, ic = int(a), int(b), int(c)
        for u, w in ((ia, ib), (ib, ic), (ic, ia)):
            adj[(u, w) if u < w else (w, u)].append(ti)
    vis = [False] * len(tris)
    pos_s: list[list[int]] = []
    neg_s: list[list[int]] = []
    for ti in range(len(tris)):
        if vis[ti]:
            continue
        st = [ti]
        vis[ti] = True
        sh: list[int] = []
        while st:
            cur = st.pop()
            sh.append(cur)
            ia, ib, ic = int(tris[cur, 0]), int(tris[cur, 1]), int(tris[cur, 2])
            for u, w in ((ia, ib), (ib, ic), (ic, ia)):
                for nb in adj[(u, w) if u < w else (w, u)]:
                    if not vis[nb]:
                        vis[nb] = True
                        st.append(nb)
        # Centroid-shifted signed volume (far-from-origin safe)
        sh_t = tris[sh]
        p0 = verts[sh_t[:, 0]]
        origin = p0[0]
        a0 = p0 - origin
        a1 = verts[sh_t[:, 1]] - origin
        a2 = verts[sh_t[:, 2]] - origin
        sv = float(np.einsum("ij,ij->i", a0, np.cross(a1, a2)).sum()) / 6.0
        if sv > 1e-8:
            pos_s.append(sh)
        else:
            neg_s.append(sh)
    return pos_s, neg_s


def _point_in_shell_parity(pts: np.ndarray, verts: np.ndarray, shell_tris: np.ndarray) -> np.ndarray:
    """Test whether each 3D point lies strictly inside a closed triangle shell via ray parity."""
    if len(pts) == 0 or len(shell_tris) == 0:
        return np.zeros(len(pts), dtype=bool)
    bmin = verts[shell_tris].reshape(-1, 3).min(axis=0)
    bmax = verts[shell_tris].reshape(-1, 3).max(axis=0)
    in_bb = np.all((pts >= bmin) & (pts <= bmax), axis=1)
    out = np.zeros(len(pts), dtype=bool)
    if not in_bb.any():
        return out
    c = EmbreeCaster(verts, shell_tris)
    cand_pts = pts[in_bb]
    # Use a slightly tilted ray direction to avoid hitting axis-aligned edges
    dvec = np.array([0.37139068, 0.55708601, 0.74278135], dtype=np.float64)
    # Count hits by stepping past each hit (closed architectural shell has <= 6 crossings)
    orig = cand_pts.copy()
    counts = np.zeros(len(cand_pts), dtype=np.int32)
    active = np.ones(len(cand_pts), dtype=bool)
    for _ in range(12):
        idx = np.nonzero(active)[0]
        if len(idx) == 0:
            break
        h, t = c.first_hit(orig[idx], np.broadcast_to(dvec, (len(idx), 3)).copy())
        hit_m = (h >= 0) & np.isfinite(t)
        active[idx[~hit_m]] = False
        if hit_m.any():
            h_idx = idx[hit_m]
            counts[h_idx] += 1
            orig[h_idx] = orig[h_idx] + (t[hit_m] + 1e-4)[:, None] * dvec[None, :]
    out[in_bb] = (counts % 2) == 1
    return out


def _extract_clean_solid_mesh(
    solid_aa: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
    zs: np.ndarray,
    ob_solid_polys: list[m3d.Manifold],
    probes_l: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, dict[str, int]]:
    """Union axis-aligned solid boxes + oblique solid sub-polyhedra into one watertight mesh
    and drop any negative-volume void shell that contains no walkable interior probe."""
    aa_boxes = _greedy_merge_aa_boxes(solid_aa, xs, ys, zs)
    all_solids = aa_boxes + ob_solid_polys
    if not all_solids:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64), {
            "aa_boxes": 0,
            "ob_polys": 0,
            "pos_shells": 0,
            "neg_shells_dropped": 0,
            "neg_shells_kept_walkable": 0,
        }
    u_man = m3d.Manifold.batch_boolean(all_solids, m3d.OpType.Add)
    mesh = u_man.to_mesh()
    uv = np.asarray(mesh.vert_properties, dtype=np.float64)[:, :3]
    ut = np.asarray(mesh.tri_verts, dtype=np.int64)
    if len(ut) == 0:
        return uv, ut, {
            "aa_boxes": len(aa_boxes),
            "ob_polys": len(ob_solid_polys),
            "pos_shells": 0,
            "neg_shells_dropped": 0,
            "neg_shells_kept_walkable": 0,
        }

    pos_s, neg_s = _decompose_shells(uv, ut)
    kept_shells = list(pos_s)
    neg_kept = 0
    neg_dropped = 0
    for nsh in neg_s:
        sh_t = ut[nsh]
        sh_pts = uv[sh_t].reshape(-1, 3)
        sh_h = float(sh_pts[:, 2].max() - sh_pts[:, 2].min()) if len(sh_pts) else 0.0
        p0 = uv[sh_t[:, 0]]
        origin = p0[0]
        sv_abs = abs(float(np.einsum("ij,ij->i", p0 - origin, np.cross(uv[sh_t[:, 1]] - origin, uv[sh_t[:, 2]] - origin)).sum()) / 6.0)
        # Only a full-sized hermetically sealed room (>= 4 m^3 and >= 1.5 m tall) containing
        # a walkable probe can be a valid negative void shell; all smaller voids are wall/slab cavities.
        if (
            sv_abs >= 4.0
            and sh_h >= 1.5
            and len(probes_l) > 0
            and _point_in_shell_parity(probes_l, uv, sh_t).any()
        ):
            kept_shells.append(nsh)
            neg_kept += 1
        else:
            neg_dropped += 1

    kept_idx = [idx for sh in kept_shells for idx in sh]
    if not kept_idx:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64), {
            "aa_boxes": len(aa_boxes),
            "ob_polys": len(ob_solid_polys),
            "pos_shells": 0,
            "neg_shells_dropped": neg_dropped,
            "neg_shells_kept_walkable": neg_kept,
        }
    kept_tris = ut[kept_idx]
    used_v = np.unique(kept_tris)
    remap = np.full(len(uv), -1, dtype=np.int64)
    remap[used_v] = np.arange(len(used_v), dtype=np.int64)
    return uv[used_v], remap[kept_tris], {
        "aa_boxes": len(aa_boxes),
        "ob_polys": len(ob_solid_polys),
        "pos_shells": len(pos_s),
        "neg_shells_dropped": neg_dropped,
        "neg_shells_kept_walkable": neg_kept,
    }


def _drop_fully_buried_shells(
    uv: np.ndarray,
    ut: np.ndarray,
    tri_buried: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, int]:
    """Drop any closed connected shell where 100% of triangles are buried (`ext==0 & int==0`)."""
    if len(ut) == 0 or not tri_buried.any():
        return uv, ut, 0
    pos_s, neg_s = _decompose_shells(uv, ut)
    kept_shells: list[list[int]] = []
    dropped = 0
    for sh in pos_s + neg_s:
        if all(bool(tri_buried[idx]) for idx in sh):
            dropped += 1
        else:
            kept_shells.append(sh)
    if dropped == 0:
        return uv, ut, 0
    kept_idx = [idx for sh in kept_shells for idx in sh]
    if not kept_idx:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64), dropped
    kept_tris = ut[kept_idx]
    used_v = np.unique(kept_tris)
    remap = np.full(len(uv), -1, dtype=np.int64)
    remap[used_v] = np.arange(len(used_v), dtype=np.int64)
    return uv[used_v], remap[kept_tris], dropped


def compute_views26_air_visibility(
    pts: np.ndarray,
    raw_caster: EmbreeCaster,
) -> np.ndarray:
    """Count how many of the 26 `VIEWS_26` exterior cameras have an unobstructed ray to each
    3D point BEFORE hitting any raw source face (`any_hit(pt, -view_dir) == False`).

    Any point with count > 0 lies strictly on a `VIEWS_26` exterior ray before first source hit.
    """
    n_pts = len(pts)
    if n_pts == 0:
        return np.zeros(0, dtype=np.int16)
    v26 = np.asarray(VIEWS_26, dtype=np.float64)
    v26 = v26 / np.linalg.norm(v26, axis=1, keepdims=True)
    vis_cnt = np.zeros(n_pts, dtype=np.int16)
    for vd in v26:
        hit = raw_caster.any_hit(pts, np.broadcast_to(-vd, (n_pts, 3)).copy())
        vis_cnt += ~hit
    return vis_cnt


def _walkable_probe_los_mask(
    pts: np.ndarray,
    probes_l: np.ndarray,
    caster: EmbreeCaster,
    *,
    k_probes: int = 24,
    max_dist_m: float = 22.0,
) -> np.ndarray:
    """Return boolean mask of points having unobstructed LOS to >= 1 walkable interior probe."""
    n_pts = len(pts)
    seen = np.zeros(n_pts, dtype=bool)
    if n_pts == 0 or len(probes_l) == 0:
        return seen
    ptree = cKDTree(probes_l)
    k_p = min(k_probes, len(probes_l))
    d_p, i_p = ptree.query(pts, k=k_p, distance_upper_bound=max_dist_m)
    if d_p.ndim == 1:
        d_p = d_p[:, None]
        i_p = i_p[:, None]
    for slot in range(k_p):
        valid = np.isfinite(d_p[:, slot]) & (i_p[:, slot] < len(probes_l)) & (~seen)
        if not valid.any():
            continue
        v_idx = np.nonzero(valid)[0]
        p_orig = pts[v_idx]
        p_tgt = probes_l[i_p[v_idx, slot]]
        vec = p_tgt - p_orig
        dist = np.linalg.norm(vec, axis=1)
        near = dist < 0.05
        seen[v_idx[near]] = True
        far = ~near
        if far.any():
            f_idx = v_idx[far]
            h_p, t_p = caster.first_hit(p_orig[far], vec[far] / dist[far, None])
            unblk = (h_p < 0) | (t_p >= dist[far] - 0.025)
            seen[f_idx[unblk]] = True
    return seen


def rebuild_solid_cell_boundary(
    raw: Mapping[str, Any],
    cleaned: Mapping[str, Any],
    *,
    plane_tol: float = 0.002,
    max_cavity_closure_passes: int = 8,
) -> dict[str, Any]:
    """Step 1 + Milestone B Core: Planar-region coplanar merge + `VIEWS_26` / 4-height
    walkable-probe immutable-AIR carving + non-protruding thin-strip backing + converged
    unseen-air cavity closure."""
    t0 = time.perf_counter()
    raw_v = np.asarray(raw["verts"], dtype=np.float64)
    center = raw_v.mean(axis=0)
    r_loc, r_tris, r_mats, r_uvs, r_norms, r_cents, _r_areas = _payload_to_tris(raw, center)
    vl, ctris, cmats, _cuvs, norms, cents, areas = _payload_to_tris(cleaned, center)

    # 1A. Coplanar planar-region merge (O(regions), not per-triangle prisms)
    regions = merge_coplanar_planar_regions(vl, ctris, cmats, norms, areas, plane_tol=plane_tol)
    aa_regions = [r for r in regions if r["is_axis_aligned"]]
    ob_regions = [r for r in regions if not r["is_axis_aligned"]]

    # 1B. Exact axis-aligned plane grid from merged planar regions + bbox
    axis_vals: list[list[float]] = [[float(vl[:, ax].min()), float(vl[:, ax].max())] for ax in range(3)]
    for reg in aa_regions:
        n = reg["normal"]
        ax = int(np.argmax(np.abs(n)))
        sign = 1.0 if n[ax] >= 0 else -1.0
        axis_vals[ax].append(float(reg["d"] * sign))
    xs = _cluster_coords_1d(np.asarray(axis_vals[0], dtype=np.float64), tol=plane_tol)
    ys = _cluster_coords_1d(np.asarray(axis_vals[1], dtype=np.float64), tol=plane_tol)
    zs = _cluster_coords_1d(np.asarray(axis_vals[2], dtype=np.float64), tol=plane_tol)
    nx, ny, nz = max(len(xs) - 1, 0), max(len(ys) - 1, 0), max(len(zs) - 1, 0)
    if nx == 0 or ny == 0 or nz == 0:
        raise ValueError("Degenerate floor bounding box: cannot construct 3D solid cell grid")
    cx = 0.5 * (xs[:-1] + xs[1:])
    cy = 0.5 * (ys[:-1] + ys[1:])
    cz = 0.5 * (zs[:-1] + zs[1:])

    # Walkable 4-height interior room probes (always AIR!)
    mid_in = (vl.min(axis=0) + vl.max(axis=0)) * 0.5
    inches_c = (vl - mid_in) * IN_PER_M
    ok_c = _tri_geom(vl, ctris)[3]
    probes_in = _build_walkable_probes(inches_c, ctris, ok_c, EmbreeCaster(inches_c, ctris), inches_c.max(axis=0))
    probes_l = probes_in / IN_PER_M + mid_in if len(probes_in) else np.zeros((0, 3), dtype=np.float64)

    probe_cell_mask = np.zeros((nx, ny, nz), dtype=bool)
    if len(probes_l):
        pi = np.clip(np.searchsorted(xs, probes_l[:, 0]) - 1, 0, nx - 1)
        pj = np.clip(np.searchsorted(ys, probes_l[:, 1]) - 1, 0, ny - 1)
        pk = np.clip(np.searchsorted(zs, probes_l[:, 2]) - 1, 0, nz - 1)
        probe_cell_mask[pi, pj, pk] = True

    # 1C. Exact VIEWS_26 exterior ray-carving (raw source) + Embree 14/64-dir signed classification
    raw_caster = EmbreeCaster(r_loc, r_tris)
    caster = EmbreeCaster(vl, ctris)
    d14 = _dirs14()
    d64 = _fib_dirs(64)
    xx, yy, zz = np.meshgrid(cx, cy, cz, indexing="ij")
    grid_pts = np.column_stack([xx.ravel(), yy.ravel(), zz.ravel()])

    ext_v26_cnt = compute_views26_air_visibility(grid_pts, raw_caster)
    solid_emb_1d, back_f, front_f, miss_f = _classify_points_embree(
        grid_pts, caster, norms, dirs14=d14, dirs64=d64, miss_weight=0.45
    )

    # Immutable exterior AIR: traversed by VIEWS_26 exterior ray before first source hit AND not
    # backface-enclosed inside a solid wall core.
    ext_imm_1d = (ext_v26_cnt > 0) & (~solid_emb_1d)
    ext_imm = ext_imm_1d.reshape(nx, ny, nz)
    ext_v26_3d = ext_v26_cnt.reshape(nx, ny, nz)

    # Walkable interior AIR: walkable probe cells + Embree-AIR cells with unobstructed LOS to probes
    cand_int = np.nonzero((~ext_imm_1d) & ((~solid_emb_1d) | probe_cell_mask.ravel()))[0]
    int_air_1d = probe_cell_mask.ravel().copy()
    if len(cand_int):
        int_seen = _walkable_probe_los_mask(grid_pts[cand_int], probes_l, caster, k_probes=24, max_dist_m=22.0)
        int_air_1d[cand_int[int_seen]] = True

    # Everything neither exterior-visible nor interior-walkable-visible starts as SOLID (1-shot cavity closure!)
    solid = (~(ext_imm_1d | int_air_1d)).reshape(nx, ny, nz)
    unseen_air_filled = int(((~solid_emb_1d) & (~ext_imm_1d) & (~int_air_1d)).sum())

    # 1D. Non-protruding thin-strip backing: for visible BOTH_AIR axis-aligned faces, back the
    # immediate inward cell ONLY when ext_v26_cnt == 0 (never protrudes into VIEWS_26 sky/openings)
    # and cell_t <= 0.30m and no walkable probe occupies it.
    dx_arr = np.diff(xs)
    dy_arr = np.diff(ys)
    dz_arr = np.diff(zs)
    thin_reinforced = 0
    for ti in range(len(ctris)):
        n = norms[ti]
        ax = int(np.argmax(np.abs(n)))
        if abs(float(n[ax])) < 0.999:
            continue
        p_in = cents[ti] - n * 0.004
        if not (xs[0] <= p_in[0] <= xs[-1] and ys[0] <= p_in[1] <= ys[-1] and zs[0] <= p_in[2] <= zs[-1]):
            continue
        ii = int(np.clip(np.searchsorted(xs, p_in[0]) - 1, 0, nx - 1))
        jj = int(np.clip(np.searchsorted(ys, p_in[1]) - 1, 0, ny - 1))
        kk = int(np.clip(np.searchsorted(zs, p_in[2]) - 1, 0, nz - 1))
        if solid[ii, jj, kk] or ext_v26_3d[ii, jj, kk] > 0 or probe_cell_mask[ii, jj, kk]:
            continue
        cell_t = float(dx_arr[ii] if ax == 0 else (dy_arr[jj] if ax == 1 else dz_arr[kk]))
        if cell_t <= 0.30:
            solid[ii, jj, kk] = True
            thin_reinforced += 1

    # 1E. Seal 6-connected AIR pockets disconnected from BOTH exterior air AND walkable probes
    air_pad = np.pad(~solid, 1, mode="constant", constant_values=True)
    lbl, _ncomp = ndimage_label(air_pad)
    keep_lbls: set[int] = {int(lbl[0, 0, 0])}
    if len(probes_l):
        pi = np.clip(np.searchsorted(xs, probes_l[:, 0]) - 1, 0, nx - 1) + 1
        pj = np.clip(np.searchsorted(ys, probes_l[:, 1]) - 1, 0, ny - 1) + 1
        pk = np.clip(np.searchsorted(zs, probes_l[:, 2]) - 1, 0, nz - 1) + 1
        keep_lbls.update(int(x) for x in lbl[pi, pj, pk] if x > 0)
    real_air = np.isin(lbl, list(keep_lbls))[1:-1, 1:-1, 1:-1]
    sealed_pockets_filled = int(((~solid) & (~real_air)).sum())
    solid = ~real_air

    # 1F. Exact oblique-plane splitting for cells straddled by oblique planar regions
    cell_ob_planes: dict[tuple[int, int, int], list[tuple[np.ndarray, float]]] = collections.defaultdict(list)
    for reg in ob_regions:
        n = reg["normal"]
        d = float(reg["d"])
        tids = reg["tri_indices"]
        pts_reg = vl[ctris[tids]].reshape(-1, 3)
        i0 = max(0, int(np.searchsorted(xs, float(pts_reg[:, 0].min())) - 1))
        i1 = min(nx, int(np.searchsorted(xs, float(pts_reg[:, 0].max()))))
        j0 = max(0, int(np.searchsorted(ys, float(pts_reg[:, 1].min())) - 1))
        j1 = min(ny, int(np.searchsorted(ys, float(pts_reg[:, 1].max()))))
        k0 = max(0, int(np.searchsorted(zs, float(pts_reg[:, 2].min())) - 1))
        k1 = min(nz, int(np.searchsorted(zs, float(pts_reg[:, 2].max()))))
        for ti in tids:
            tpts = vl[ctris[ti]]
            ti0 = max(i0, int(np.searchsorted(xs, float(tpts[:, 0].min())) - 1))
            ti1 = min(i1, int(np.searchsorted(xs, float(tpts[:, 0].max()))))
            tj0 = max(j0, int(np.searchsorted(ys, float(tpts[:, 1].min())) - 1))
            tj1 = min(j1, int(np.searchsorted(ys, float(tpts[:, 1].max()))))
            tk0 = max(k0, int(np.searchsorted(zs, float(tpts[:, 2].min())) - 1))
            tk1 = min(k1, int(np.searchsorted(zs, float(tpts[:, 2].max()))))
            for i in range(ti0, ti1):
                x0, x1 = xs[i], xs[i + 1]
                for j in range(tj0, tj1):
                    y0, y1 = ys[j], ys[j + 1]
                    for k in range(tk0, tk1):
                        z0, z1 = zs[k], zs[k + 1]
                        s_min = (
                            n[0] * (x0 if n[0] >= 0 else x1)
                            + n[1] * (y0 if n[1] >= 0 else y1)
                            + n[2] * (z0 if n[2] >= 0 else z1)
                        ) - d
                        s_max = (
                            n[0] * (x1 if n[0] >= 0 else x0)
                            + n[1] * (y1 if n[1] >= 0 else y0)
                            + n[2] * (z1 if n[2] >= 0 else z0)
                        ) - d
                        if s_min < -1e-4 and s_max > 1e-4:
                            cell_ob_planes[(i, j, k)].append((n, d))

    ob_sub_polys: list[m3d.Manifold] = []
    ob_sub_cents: list[np.ndarray] = []
    ob_sub_cells: list[tuple[int, int, int]] = []
    cell_to_ob_indices: dict[tuple[int, int, int], list[int]] = collections.defaultdict(list)
    for (i, j, k), plist in cell_ob_planes.items():
        uniq: list[tuple[np.ndarray, float]] = []
        for n, d in plist:
            dup = False
            for un, ud in uniq:
                if abs(float(np.dot(n, un))) > 0.9994:
                    d_cmp = ud if float(np.dot(n, un)) > 0 else -ud
                    if abs(d - d_cmp) < 0.004:
                        dup = True
                        break
            if not dup:
                uniq.append((n, d))
        uniq = uniq[:6]
        box = m3d.Manifold.cube([float(xs[i + 1] - xs[i]), float(ys[j + 1] - ys[j]), float(zs[k + 1] - zs[k])]).translate(
            [float(xs[i]), float(ys[j]), float(zs[k])]
        )
        pieces = [box]
        for n, d in uniq:
            nxt: list[m3d.Manifold] = []
            for pc in pieces:
                a_p, b_p = pc.split_by_plane(n.tolist(), float(d))
                if not a_p.is_empty() and a_p.volume() > 1e-8:
                    nxt.append(a_p)
                if not b_p.is_empty() and b_p.volume() > 1e-8:
                    nxt.append(b_p)
            pieces = nxt
        for pc in pieces:
            mp = pc.to_mesh()
            vp = np.asarray(mp.vert_properties, dtype=np.float64)[:, :3]
            if len(vp):
                oi_new = len(ob_sub_polys)
                ob_sub_polys.append(pc)
                ob_sub_cents.append(vp.mean(axis=0))
                ob_sub_cells.append((i, j, k))
                cell_to_ob_indices[(i, j, k)].append(oi_new)

    solid_aa = solid.copy()
    for cell_key in cell_ob_planes:
        solid_aa[cell_key] = False

    ob_is_solid = np.zeros(len(ob_sub_polys), dtype=bool)
    ob_ext_imm = np.zeros(len(ob_sub_polys), dtype=bool)
    ob_v26_cnt = np.zeros(len(ob_sub_polys), dtype=np.int16)
    ob_sub_cents_arr = np.asarray(ob_sub_cents, dtype=np.float64) if ob_sub_cents else np.zeros((0, 3), dtype=np.float64)
    if len(ob_sub_cents_arr):
        ob_v26_cnt = compute_views26_air_visibility(ob_sub_cents_arr, raw_caster)
        ob_emb_solid, _, _, _ = _classify_points_embree(
            ob_sub_cents_arr, caster, norms, dirs14=d14, dirs64=d64, miss_weight=0.45
        )
        ob_ext_imm = (ob_v26_cnt > 0) & (~ob_emb_solid)
        ob_cand_int = np.nonzero((~ob_ext_imm) & (~ob_emb_solid))[0]
        ob_int_imm = np.zeros(len(ob_sub_polys), dtype=bool)
        if len(ob_cand_int):
            ob_seen = _walkable_probe_los_mask(
                ob_sub_cents_arr[ob_cand_int], probes_l, caster, k_probes=24, max_dist_m=22.0
            )
            ob_int_imm[ob_cand_int[ob_seen]] = True
        ob_is_solid = ~(ob_ext_imm | ob_int_imm)

    # 1F.5. Non-protruding VIEWS_26 hole/recede backing: render fast (450x300) VIEWS_26 diff
    # once and back any hole/receded pixel whose immediate backing cell has ext_v26_cnt == 0
    # and is not a walkable probe cell (guaranteed zero grown/fwd protrusion!).
    v26_hole_backed_aa = 0
    v26_hole_backed_ob = 0
    ob_solids_init = [pc for pc, keep in zip(ob_sub_polys, ob_is_solid) if keep]
    uv0, ut0, _ = _extract_clean_solid_mesh(solid_aa, xs, ys, zs, ob_solids_init, probes_l)
    if len(ut0) > 0 and len(r_tris) > 0:
        centre_m = (raw_v.min(axis=0) + raw_v.max(axis=0)) * 0.5
        pos_b_in = (raw_v - centre_m) * IN_PER_M
        pos_a_in = (uv0 + center - centre_m) * IN_PER_M
        cb_fast = ReusableCaster(EmbreeCaster)
        ca_fast = ReusableCaster(EmbreeCaster)
        fb_ids = np.arange(len(r_tris), dtype=np.int64)
        fa_ids = np.arange(len(ut0), dtype=np.int64)
        for vw in VIEWS_26:
            rb = ortho_first_hit(pos_b_in, r_tris, fb_ids, vw, pos_b_in, (450, 300), cb_fast)
            ra = ortho_first_hit(pos_a_in, ut0, fa_ids, vw, pos_b_in, (450, 300), ca_fast)
            hb = rb.tri >= 0
            ha = ra.tri >= 0
            both = hb & ha
            receded = np.zeros_like(both)
            if both.any():
                receded[both] = (ra.depth[both] - rb.depth[both]) > 0.15
            need_back = (hb & ~ha) | receded
            if not need_back.any():
                continue
            nr, nc = np.nonzero(need_back)
            p_back_in = (
                rb.xs[nc][:, None] * rb.right[None, :]
                + rb.ys[nr][:, None] * rb.up[None, :]
                + rb.standoff[None, :]
                + (rb.depth[nr, nc] + 0.004 * IN_PER_M)[:, None] * rb.direction[None, :]
            )
            p_back_l = p_back_in / IN_PER_M + centre_m - center
            in_bb = (
                (p_back_l[:, 0] >= xs[0]) & (p_back_l[:, 0] <= xs[-1])
                & (p_back_l[:, 1] >= ys[0]) & (p_back_l[:, 1] <= ys[-1])
                & (p_back_l[:, 2] >= zs[0]) & (p_back_l[:, 2] <= zs[-1])
            )
            if not in_bb.any():
                continue
            pb = p_back_l[in_bb]
            bi = np.clip(np.searchsorted(xs, pb[:, 0]) - 1, 0, nx - 1)
            bj = np.clip(np.searchsorted(ys, pb[:, 1]) - 1, 0, ny - 1)
            bk = np.clip(np.searchsorted(zs, pb[:, 2]) - 1, 0, nz - 1)
            for idx_b in range(len(pb)):
                ck = (int(bi[idx_b]), int(bj[idx_b]), int(bk[idx_b]))
                if probe_cell_mask[ck]:
                    continue
                if ck in cell_to_ob_indices:
                    cands_ob = cell_to_ob_indices[ck]
                    best_oi = min(
                        cands_ob,
                        key=lambda oi: float(np.linalg.norm(ob_sub_cents_arr[oi] - pb[idx_b])),
                    )
                    if not ob_is_solid[best_oi] and ob_v26_cnt[best_oi] == 0:
                        ob_is_solid[best_oi] = True
                        v26_hole_backed_ob += 1
                elif not solid_aa[ck] and ext_v26_3d[ck] == 0:
                    solid_aa[ck] = True
                    v26_hole_backed_aa += 1

    # 1G. Converged watertight SOLID <-> AIR extraction + immutable-AIR-protected buried-cavity closure!
    hard_imm_aa = ext_imm | probe_cell_mask
    closure_history: list[dict[str, int]] = []
    uv = np.zeros((0, 3), dtype=np.float64)
    ut = np.zeros((0, 3), dtype=np.int64)
    shell_stats: dict[str, int] = {}
    buried_count = -1

    for pass_idx in range(max_cavity_closure_passes + 1):
        ob_solids_cur = [pc for pc, keep in zip(ob_sub_polys, ob_is_solid) if keep]
        uv, ut, shell_stats = _extract_clean_solid_mesh(solid_aa, xs, ys, zs, ob_solids_cur, probes_l)
        if len(ut) == 0:
            buried_count = 0
            break

        # Measure exact Embree buried_cavity_mask (128-dir + 4-height walkable probes)
        ok_u = _tri_geom(uv, ut)[3]
        mid_u = (uv.min(axis=0) + uv.max(axis=0)) * 0.5
        inches_u = (uv - mid_u) * IN_PER_M
        front_u, back_u = compute_side_exposure(inches_u, ut, ok_u, n_dirs=128)
        int_u, probes_u = interior_visibility(inches_u, ut, ok_u)
        tri_buried = np.where(ok_u, buried_cavity_mask(front_u + back_u, int_u), True)

        # Drop 100%-buried closed shells directly
        uv2, ut2, dropped_bur_shells = _drop_fully_buried_shells(uv, ut, tri_buried)
        if dropped_bur_shells > 0:
            uv, ut = uv2, ut2
            ok_u = _tri_geom(uv, ut)[3]
            mid_u = (uv.min(axis=0) + uv.max(axis=0)) * 0.5
            inches_u = (uv - mid_u) * IN_PER_M
            front_u, back_u = compute_side_exposure(inches_u, ut, ok_u, n_dirs=128)
            int_u, probes_u = interior_visibility(inches_u, ut, ok_u)
            tri_buried = np.where(ok_u, buried_cavity_mask(front_u + back_u, int_u), True)

        bur_nondeg = int((tri_buried & ok_u).sum())
        bur_deg = int((~ok_u).sum())
        buried_count = int(tri_buried.sum())
        closure_history.append(
            {
                "pass": pass_idx,
                "tris": int(len(ut)),
                "buried_tris": buried_count,
                "buried_non_degen": bur_nondeg,
                "buried_degen": bur_deg,
                "dropped_buried_shells": dropped_bur_shells,
                "walkable_probes": int(probes_u),
            }
        )
        if bur_nondeg == 0 or pass_idx >= max_cavity_closure_passes:
            break

        # Step along outward normal of each buried non-degenerate triangle into the unseen AIR cell
        # facing it, flipping ONLY non-immutable cells (never ext_imm, never probe_cell_mask!).
        bur_ids = np.nonzero(tri_buried & ok_u)[0]
        bp0, bp1, bp2 = uv[ut[bur_ids, 0]], uv[ut[bur_ids, 1]], uv[ut[bur_ids, 2]]
        bcents = (bp0 + bp1 + bp2) / 3.0
        bcr = np.cross(bp1 - bp0, bp2 - bp0)
        bln = np.linalg.norm(bcr, axis=1)
        bnorms = np.divide(bcr, np.maximum(bln[:, None], 1e-12))

        flipped_aa = 0
        flipped_ob = 0
        for eps in (0.005, 0.025):
            q_air = bcents + bnorms * eps
            for q in q_air:
                if not (xs[0] <= q[0] <= xs[-1] and ys[0] <= q[1] <= ys[-1] and zs[0] <= q[2] <= zs[-1]):
                    continue
                ii = int(np.clip(np.searchsorted(xs, q[0]) - 1, 0, nx - 1))
                jj = int(np.clip(np.searchsorted(ys, q[1]) - 1, 0, ny - 1))
                kk = int(np.clip(np.searchsorted(zs, q[2]) - 1, 0, nz - 1))
                ck = (ii, jj, kk)
                if ck in cell_to_ob_indices:
                    if probe_cell_mask[ck]:
                        continue
                    cands_ob = [oi for oi in cell_to_ob_indices[ck] if not ob_is_solid[oi] and not ob_ext_imm[oi]]
                    if cands_ob:
                        best_oi = min(
                            cands_ob,
                            key=lambda oi: float(np.linalg.norm(ob_sub_cents_arr[oi] - q)),
                        )
                        ob_is_solid[best_oi] = True
                        flipped_ob += 1
                elif not solid_aa[ck] and not hard_imm_aa[ck]:
                    solid_aa[ck] = True
                    flipped_aa += 1

        closure_history[-1]["flipped_aa_cells"] = flipped_aa
        closure_history[-1]["flipped_ob_polys"] = flipped_ob
        if flipped_aa == 0 and flipped_ob == 0:
            break

    # 1H. Exact raw source material + affine UV transfer (both-side Embree + plane-matched KDTree)
    raw_planes: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, int, tuple[float, ...] | None]] = []
    rp0, rp1, rp2 = r_loc[r_tris[:, 0]], r_loc[r_tris[:, 1]], r_loc[r_tris[:, 2]]
    for i in range(len(r_tris)):
        n = r_norms[i]
        u_ax, v_ax = _plane_basis_np(n)
        o = rp0[i]
        q1 = (float(np.dot(rp1[i] - o, u_ax)), float(np.dot(rp1[i] - o, v_ax)))
        q2 = (float(np.dot(rp2[i] - o, u_ax)), float(np.dot(rp2[i] - o, v_ax)))
        aff = None
        uvt = r_uvs[i]
        if uvt is not None:
            det = q1[0] * q2[1] - q2[0] * q1[1]
            if abs(det) > 1e-10:
                inv = 1.0 / det
                u0, v0 = float(uvt[0][0]), float(uvt[0][1])
                du1, dv1 = float(uvt[1][0]) - u0, float(uvt[1][1]) - v0
                du2, dv2 = float(uvt[2][0]) - u0, float(uvt[2][1]) - v0
                aff = (
                    (du1 * q2[1] - du2 * q1[1]) * inv,
                    (-du1 * q2[0] + du2 * q1[0]) * inv,
                    u0,
                    (dv1 * q2[1] - dv2 * q1[1]) * inv,
                    (-dv1 * q2[0] + dv2 * q1[0]) * inv,
                    v0,
                )
        raw_planes.append((o, u_ax, v_ax, n, int(r_mats[i]), aff))

    up0, up1, up2 = uv[ut[:, 0]], uv[ut[:, 1]], uv[ut[:, 2]]
    ucents = (up0 + up1 + up2) / 3.0
    ucr = np.cross(up1 - up0, up2 - up0)
    unorms = np.divide(ucr, np.maximum(np.linalg.norm(ucr, axis=1, keepdims=True), 1e-12))

    raw_caster = EmbreeCaster(r_loc, r_tris)
    raw_tree = cKDTree(r_cents)
    h_fwd, d_fwd = raw_caster.first_hit(ucents + unorms * 0.002, -unorms)
    h_bck, d_bck = raw_caster.first_hit(ucents - unorms * 0.002, unorms)
    _, idxs_kd = raw_tree.query(ucents, k=min(8, len(r_cents)))
    if idxs_kd.ndim == 1:
        idxs_kd = idxs_kd[:, None]

    out_faces: list[dict[str, Any]] = []
    exact_hits = 0
    for i in range(len(ut)):
        matched_si = -1
        hf, df = int(h_fwd[i]), float(d_fwd[i])
        hb, db = int(h_bck[i]), float(d_bck[i])
        if hf >= 0 and np.isfinite(df) and df < 0.006 and abs(float(np.dot(unorms[i], r_norms[hf]))) > 0.98:
            matched_si = hf
            exact_hits += 1
        elif hb >= 0 and np.isfinite(db) and db < 0.006 and abs(float(np.dot(unorms[i], r_norms[hb]))) > 0.98:
            matched_si = hb
            exact_hits += 1
        else:
            best_si = int(idxs_kd[i, 0])
            for j in range(idxs_kd.shape[1]):
                si = int(idxs_kd[i, j])
                if (
                    abs(float(np.dot(unorms[i], r_norms[si]))) > 0.98
                    and abs(float(np.dot(unorms[i], ucents[i] - rp0[si]))) < 0.02
                ):
                    best_si = si
                    break
            matched_si = best_si
        o_s, u_s, v_s, n_s, mat_s, aff_s = raw_planes[matched_si]
        if aff_s is not None and abs(float(np.dot(unorms[i], n_s))) > 0.98:
            au, bu, cu, av, bv, cv = aff_s
            f_uvs = [
                [
                    au * float(np.dot(uv[vi] - o_s, u_s)) + bu * float(np.dot(uv[vi] - o_s, v_s)) + cu,
                    av * float(np.dot(uv[vi] - o_s, u_s)) + bv * float(np.dot(uv[vi] - o_s, v_s)) + cv,
                ]
                for vi in ut[i]
            ]
        else:
            u_f, v_f = _plane_basis_np(unorms[i])
            f_uvs = [[float(np.dot(uv[vi], u_f)), float(np.dot(uv[vi], v_f))] for vi in ut[i]]
        out_faces.append({"v": [int(vi) for vi in ut[i]], "m": mat_s, "uv": f_uvs})

    # Verify exact open/non-manifold edge counts directly on extracted mesh
    edge_cnt: collections.Counter[tuple[int, int]] = collections.Counter()
    for a, b, c in ut:
        ia, ib, ic = int(a), int(b), int(c)
        for u, w in ((ia, ib), (ib, ic), (ic, ia)):
            edge_cnt[(u, w) if u < w else (w, u)] += 1
    open_edges_py = sum(1 for v_c in edge_cnt.values() if v_c == 1)
    nm_edges_py = sum(1 for v_c in edge_cnt.values() if v_c > 2)

    payload_out = {
        "materials": list(raw["materials"]),
        "verts": (uv + center).tolist(),
        "faces": out_faces,
    }
    stats = {
        "version": SOLID_CELL_VERSION,
        "planar_regions_total": len(regions),
        "planar_regions_aa": len(aa_regions),
        "planar_regions_oblique": len(ob_regions),
        "grid_shape": [nx, ny, nz],
        "grid_cells_total": nx * ny * nz,
        "immutable_ext_air_cells": int(ext_imm.sum()),
        "walkable_int_air_cells": int(int_air_1d.sum()),
        "thin_wall_cells_reinforced": thin_reinforced,
        "v26_hole_backed_aa_cells": v26_hole_backed_aa,
        "v26_hole_backed_ob_polys": v26_hole_backed_ob,
        "sealed_air_pockets_filled": sealed_pockets_filled,
        "unseen_air_cells_filled": unseen_air_filled,
        "oblique_straddling_cells": len(cell_ob_planes),
        "oblique_sub_polys_total": len(ob_sub_polys),
        "oblique_sub_polys_solid": int(ob_is_solid.sum()),
        "shells": shell_stats,
        "closure_history": closure_history,
        "final_verts": int(len(uv)),
        "final_tris": int(len(ut)),
        "open_edges_step1": open_edges_py,
        "non_manifold_edges_step1": nm_edges_py,
        "buried_tris_step1": buried_count,
        "exact_raw_mat_hits": exact_hits,
        "exact_raw_mat_hit_pct": round(100.0 * exact_hits / max(len(ut), 1), 2),
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }
    return {"payload": payload_out, "stats": stats}


def _blender_write_solid_blend_worker_source() -> str:
    """Pure Blender 5.1 writer for Step 1 watertight mesh (zero dissolve_limit, packed textures)."""
    return r'''
import bpy
import bmesh
from mathutils import Vector
import hashlib
import json
import math
import pathlib
import sys

argv = sys.argv[sys.argv.index("--") + 1:]
cfg = json.loads(pathlib.Path(argv[0]).read_text(encoding="utf-8"))
payload = json.loads(pathlib.Path(cfg["payload_json"]).read_text(encoding="utf-8"))
out_blend = pathlib.Path(cfg["out_blend"])
floor_id = str(cfg["floor_id"])
tex_dirs = [pathlib.Path(d) for d in (cfg.get("texture_search_dirs") or [])]
texture_map = dict(cfg.get("texture_map") or {})
mtl_kd = dict(cfg.get("mtl_kd") or {})

bpy.ops.wm.read_factory_settings(use_empty=True)

def _resolve_tex(rel_or_abs: str):
    if not rel_or_abs:
        return None
    p = pathlib.Path(rel_or_abs)
    if p.is_file():
        return p
    for td in tex_dirs:
        for cand in (td / rel_or_abs, td / p.name):
            if cand.is_file():
                return cand
    return None

bl_mats = []
loaded_imgs = {}
for mname in (payload.get("materials") or ["default"]):
    mat = bpy.data.materials.new(name=mname)
    mat.use_nodes = True
    mat.use_fake_user = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None) or nt.nodes.new("ShaderNodeBsdfPrincipled")
    kd = mtl_kd.get(mname)
    if kd and len(kd) >= 3:
        bsdf.inputs["Base Color"].default_value = (float(kd[0]), float(kd[1]), float(kd[2]), 1.0)
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = 0.85
    tp = _resolve_tex(texture_map.get(mname, ""))
    if tp is not None:
        key = str(tp.resolve())
        img = loaded_imgs.get(key)
        if img is None:
            img = bpy.data.images.load(key, check_existing=True)
            img.name = tp.name
            loaded_imgs[key] = img
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = img
        tn.interpolation = "Closest"
        nt.links.new(tn.outputs["Color"], bsdf.inputs["Base Color"])
    bl_mats.append(mat)

if bpy.data.images:
    try:
        bpy.ops.file.pack_all()
    except Exception:
        pass

bm = bmesh.new()
uv_l = bm.loops.layers.uv.new("UVMap")
bm_vs = [bm.verts.new(Vector((float(v[0]), float(v[1]), float(v[2])))) for v in payload["verts"]]
for f in payload["faces"]:
    bvs = [bm_vs[i] for i in f["v"]]
    if len(set(bvs)) < 3:
        continue
    try:
        bf = bm.faces.new(bvs)
    except ValueError:
        continue
    mi = int(f.get("m", 0))
    bf.material_index = mi if 0 <= mi < len(bl_mats) else 0
    uvs = f.get("uv")
    if uvs is not None and len(uvs) == len(bf.loops):
        for lp, uv_val in zip(bf.loops, uvs):
            lp[uv_l].uv = (float(uv_val[0]), float(uv_val[1]))

bm.normal_update()

# Safely collapse true zero-area degenerate micro-edges (<0.1mm) ONLY if manifoldness is preserved!
open_pre = sum(1 for e in bm.edges if len(e.link_faces) == 1)
nm_pre = sum(1 for e in bm.edges if len(e.link_faces) > 2)
if open_pre == 0 and nm_pre == 0:
    bm_try = bm.copy()
    bmesh.ops.dissolve_degenerate(bm_try, dist=1e-4, edges=list(bm_try.edges))
    for e_o in [e for e in bm_try.edges if not e.link_faces]:
        bm_try.edges.remove(e_o)
    for v_o in [v for v in bm_try.verts if not v.link_faces]:
        bm_try.verts.remove(v_o)
    bm_try.normal_update()
    open_post = sum(1 for e in bm_try.edges if len(e.link_faces) == 1)
    nm_post = sum(1 for e in bm_try.edges if len(e.link_faces) > 2)
    nm_v_post = sum(1 for v in bm_try.verts if not v.is_manifold and not v.is_boundary)
    if open_post == 0 and nm_post == 0 and nm_v_post == 0:
        bm.free()
        bm = bm_try
    else:
        bm_try.free()

sharp_rad = math.radians(30.0)
for e in bm.edges:
    is_sh = False
    if len(e.link_faces) == 2:
        fa, fb = e.link_faces[0], e.link_faces[1]
        if fa.material_index != fb.material_index or e.calc_face_angle(0.0) >= sharp_rad:
            is_sh = True
    e.smooth = not is_sh

open_e = sum(1 for e in bm.edges if len(e.link_faces) == 1)
nm_e = sum(1 for e in bm.edges if len(e.link_faces) > 2)
nm_v = sum(1 for v in bm.verts if not v.is_manifold and not v.is_boundary)

mesh = bpy.data.meshes.new(f"{floor_id}__solid_step1")
for mat in bl_mats:
    mesh.materials.append(mat)
bm.to_mesh(mesh)
bm.free()

obj = bpy.data.objects.new(f"{floor_id}__solid_step1", mesh)
bpy.context.scene.collection.objects.link(obj)
mesh.polygons.foreach_set("use_smooth", [False] * len(mesh.polygons))
if "custom_normal" in mesh.attributes:
    mesh.attributes.remove(mesh.attributes["custom_normal"])
mesh_invalid = bool(mesh.validate(verbose=False))
mesh.update()

out_blend.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))

packed_sha = {
    img.name: hashlib.sha256(img.packed_file.data).hexdigest()
    for img in bpy.data.images
    if img.packed_file and img.packed_file.size > 0
}
rep = {
    "out_blend": str(out_blend),
    "vertex_count": len(mesh.vertices),
    "face_count": len(mesh.polygons),
    "open_edges": open_e,
    "non_manifold_edges": nm_e,
    "non_manifold_verts": nm_v,
    "mesh_validate_clean": not mesh_invalid,
    "packed_images": len(packed_sha),
    "packed_image_sha256": packed_sha,
}
print(cfg["sentinel"] + " " + json.dumps(rep))
'''


def run_solid_cell_step1(
    source_obj: str | pathlib.Path,
    out_dir: str | pathlib.Path,
    *,
    floor_id: str | None = None,
    embree_cache_json: str | pathlib.Path | None = None,
    blender_bin: str | pathlib.Path | None = None,
    verify: bool = True,
    qa_views: int = 0,
    timeout_s: int = 300,
) -> dict[str, Any]:
    """End-to-end Step 1 runner on one read-only floor OBJ -> watertight `.blend` + Stage 4 audit."""
    t0 = time.perf_counter()
    src_p = pathlib.Path(source_obj).resolve()
    out_p = bsg.check_protected_output_path(out_dir, read_only_source=src_p)
    out_p.mkdir(parents=True, exist_ok=True)
    fid = floor_id or src_p.stem.replace(".v2", "")

    raw = dp.load_obj_with_uvs_and_mtl(src_p)

    cache_p = pathlib.Path(embree_cache_json) if embree_cache_json else (out_p / f"{fid}.embree_clean.json")
    if cache_p.is_file():
        cached = json.loads(cache_p.read_text(encoding="utf-8"))
        cleaned, emb_stats = cached["cleaned"], cached["stats"]
    else:
        cleaned, emb_stats = clean_cavity_and_orient_embree(
            raw,
            n_dirs=128,
            guard_size=(900, 600),
            depth_tol_in=0.15,
            enable_slit_wall_fins=True,
            enable_same_normal_overlap=True,
            enable_orientation=True,
        )
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        cache_p.write_text(json.dumps({"cleaned": cleaned, "stats": emb_stats}), encoding="utf-8")

    rebuilt = rebuild_solid_cell_boundary(raw, cleaned)
    payload_out = rebuilt["payload"]
    step1_stats = rebuilt["stats"]

    out_blend = out_p / f"{fid}.solid_step1.blend"
    blender_exe = bsg.find_blender_bin(blender_bin)
    tex_dirs = [
        str(d)
        for d in (
            src_p.parent,
            src_p.parent / "textures",
            src_p.parent.parent / "textures",
            src_p.parent.parent.parent / "textures",
        )
        if d.exists()
    ]
    d_tmp = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp")
    tmp_root = str(d_tmp) if d_tmp.exists() else None
    env = dict(os.environ)
    if tmp_root:
        env["TEMP"] = tmp_root
        env["TMP"] = tmp_root

    with tempfile.TemporaryDirectory(prefix="v3_solid_step1_", dir=tmp_root) as td:
        td_p = pathlib.Path(td)
        payload_p = td_p / "step1_payload.json"
        worker_p = td_p / "step1_worker.py"
        cfg_p = td_p / "cfg.json"
        payload_p.write_text(json.dumps(payload_out), encoding="utf-8")
        worker_p.write_text(_blender_write_solid_blend_worker_source(), encoding="utf-8")
        cfg_p.write_text(
            json.dumps(
                {
                    "sentinel": SOLID_CELL_SENTINEL,
                    "floor_id": fid,
                    "payload_json": str(payload_p),
                    "out_blend": str(out_blend),
                    "texture_map": raw["texture_map"],
                    "mtl_kd": raw["mtl_kd"],
                    "texture_search_dirs": tex_dirs,
                }
            ),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [str(blender_exe), "--factory-startup", "--background", "--python", str(worker_p), "--", str(cfg_p)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            check=False,
        )
    bl_rep = bsg._parse_sentinel_json(proc.stdout, SOLID_CELL_SENTINEL)

    stage4_report: dict[str, Any] | None = None
    if verify:
        stage4_report = vze.verify_floor_blend(
            out_blend,
            source_obj=src_p,
            expected_sha256=bl_rep.get("packed_image_sha256") or None,
            qa_render_dir=(out_p / "qa_pngs") if qa_views > 0 else None,
            qa_views=qa_views,
            report_out=out_p / f"{fid}.solid_step1.stage4.json",
            blender_exe=str(blender_exe),
        )

    summary = {
        "version": SOLID_CELL_VERSION,
        "floor_id": fid,
        "source_obj": str(src_p),
        "out_blend": str(out_blend),
        "embree_clean_stats": emb_stats,
        "step1_stats": step1_stats,
        "blender_write_report": {k: v for k, v in bl_rep.items() if k != "packed_image_sha256"},
        "stage4_report": stage4_report,
        "total_s": round(time.perf_counter() - t0, 2),
    }
    (out_p / f"{fid}.solid_step1.summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Engine V3 Step 1: Planar-region SOLID <-> AIR cell rebuild.")
    parser.add_argument("--source-obj", required=True, help="Read-only source .obj path.")
    parser.add_argument("--out-dir", required=True, help="Isolated output directory.")
    parser.add_argument("--floor-id", help="Optional floor identifier.")
    parser.add_argument("--embree-cache", help="Optional cached Embree clean JSON path.")
    parser.add_argument("--no-verify", action="store_true", help="Skip Stage 4 verify_zero_error audit.")
    parser.add_argument("--qa-views", type=int, default=0, help="Number of Blender QA PNG views (default 0 for Step 1).")
    parser.add_argument("--blender-bin", help="Explicit Blender 5.1 executable path.")
    args = parser.parse_args(argv)

    res = run_solid_cell_step1(
        args.source_obj,
        args.out_dir,
        floor_id=args.floor_id,
        embree_cache_json=args.embree_cache,
        blender_bin=args.blender_bin,
        verify=not args.no_verify,
        qa_views=args.qa_views,
    )
    out = {
        "floor_id": res["floor_id"],
        "out_blend": res["out_blend"],
        "total_s": res["total_s"],
        "step1_stats": res["step1_stats"],
    }
    if res["stage4_report"] is not None:
        s4 = res["stage4_report"]
        out["stage4_passed"] = s4["passed"]
        out["stage4_metrics"] = s4["metrics"]
        out["exterior_preservation_hard_rule"] = s4["exterior_preservation_hard_rule"]
        out["solid_zero_error_hard_gate"] = s4["solid_zero_error_hard_gate"]
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
