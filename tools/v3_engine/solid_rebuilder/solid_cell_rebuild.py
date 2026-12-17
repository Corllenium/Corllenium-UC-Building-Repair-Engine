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
from scipy.ndimage import binary_dilation, label as ndimage_label, minimum_filter
from scipy.spatial import cKDTree
from shapely.geometry import Polygon as ShapelyPolygon
from shapely.ops import linemerge, unary_union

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

SOLID_CELL_VERSION = "v3.8.0-solid-cell-milestone-d3-nonregressing-closure"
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


def _deduplicate_oblique_regions(
    ob_regions: list[dict[str, Any]],
    *,
    normal_cos: float = 0.999,
    plane_tol: float = 0.004,
) -> list[dict[str, Any]]:
    """Snap near-coplanar oblique planar regions within `plane_tol` (e.g., 1.43-1.75mm double
    stair-ramp planes) onto their area-weighted dominant plane `(n_dom, d_dom)` globally across
    all grid cells so adjacent cells never generate 1.5mm flicker pairs."""
    if len(ob_regions) <= 1:
        return ob_regions
    # Sort descending by total region area so dominant planes anchor clusters
    order = sorted(range(len(ob_regions)), key=lambda i: float(ob_regions[i].get("area", 0.0)), reverse=True)
    clusters: list[tuple[np.ndarray, float, list[int]]] = []
    for idx in order:
        reg = ob_regions[idx]
        n = np.asarray(reg["normal"], dtype=np.float64)
        d = float(reg["d"])
        matched = False
        for c_i, (cn, cd, members) in enumerate(clusters):
            dot = float(np.dot(n, cn))
            if abs(dot) >= normal_cos:
                d_al = d if dot >= 0.0 else -d
                if abs(d_al - cd) < plane_tol:
                    members.append(idx)
                    matched = True
                    break
        if not matched:
            clusters.append((n, d, [idx]))
    for cn, cd, members in clusters:
        if len(members) <= 1:
            continue
        for idx in members[1:]:
            reg = ob_regions[idx]
            n = np.asarray(reg["normal"], dtype=np.float64)
            sign = 1.0 if float(np.dot(n, cn)) >= 0.0 else -1.0
            reg["normal"] = cn * sign
            reg["d"] = cd * sign
    return ob_regions


def _render_v26_raw_buffers(
    raw_v: np.ndarray,
    r_tris: np.ndarray,
    *,
    size: tuple[int, int] = (900, 600),
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Render all 26 `VIEWS_26` orthographic first-hit buffers of the raw source mesh ONCE,
    including 1-pixel dilated sky masks & 3x3 min-depth maps for exact visual-hull protection."""
    centre_m = (raw_v.min(axis=0) + raw_v.max(axis=0)) * 0.5
    pos_b_in = (raw_v - centre_m) * IN_PER_M
    cb = ReusableCaster(EmbreeCaster)
    fb_ids = np.arange(len(r_tris), dtype=np.int64)
    bufs: list[dict[str, Any]] = []
    for vw in VIEWS_26:
        rb = ortho_first_hit(pos_b_in, r_tris, fb_ids, vw, pos_b_in, size, cb)
        sky = rb.tri < 0
        sky_dil = binary_dilation(sky, iterations=1)
        d_clean = np.where(sky, np.inf, rb.depth)
        min_d = minimum_filter(d_clean, size=3, mode="constant", cval=np.inf)
        bufs.append(
            {
                "vw": vw,
                "rb": rb,
                "sky": sky,
                "sky_dil": sky_dil,
                "min_d": min_d,
                "dx": float(rb.xs[1] - rb.xs[0]),
                "dy": float(rb.ys[1] - rb.ys[0]),
                "x0": float(rb.xs[0]),
                "y0": float(rb.ys[0]),
                "W": int(rb.tri.shape[1]),
                "H": int(rb.tri.shape[0]),
            }
        )
    return centre_m, bufs


def _pts_protrude_v26(
    pts_local: np.ndarray,
    center: np.ndarray,
    centre_m: np.ndarray,
    v26_bufs: Sequence[Mapping[str, Any]],
    *,
    depth_margin_in: float = 0.12,
    use_dilated_sky: bool = True,
) -> np.ndarray:
    """Return boolean mask `(N,)` True iff point `i` projects onto sky (`sky_dil` or un-dilated
    `sky`) OR strictly in front of `raw`'s 3x3 min-depth (`d < min_d - depth_margin_in`) in ANY view."""
    n = len(pts_local)
    if n == 0 or not v26_bufs:
        return np.zeros(n, dtype=bool)
    pts_in = (pts_local + (center - centre_m)[None, :]) * IN_PER_M
    prot = np.zeros(n, dtype=bool)
    sky_key = "sky_dil" if use_dilated_sky else "sky"
    for b in v26_bufs:
        rb = b["rb"]
        rem = np.nonzero(~prot)[0]
        if len(rem) == 0:
            break
        rel = pts_in[rem] - rb.standoff[None, :]
        u = rel @ rb.right
        v = rel @ rb.up
        d = rel @ rb.direction
        col = np.rint((u - b["x0"]) / b["dx"]).astype(np.int64)
        row = np.rint((v - b["y0"]) / b["dy"]).astype(np.int64)
        oob = (col < 0) | (col >= b["W"]) | (row < 0) | (row >= b["H"])
        hit_prot = oob.copy()
        inb = ~oob
        if inb.any():
            r_in = row[inb]
            c_in = col[inb]
            hit_prot[inb] = b[sky_key][r_in, c_in] | (d[inb] < b["min_d"][r_in, c_in] - depth_margin_in)
        prot[rem[hit_prot]] = True
    return prot


def _aa_cells_protrude_v26(
    cell_ijk: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
    zs: np.ndarray,
    center: np.ndarray,
    centre_m: np.ndarray,
    v26_bufs: Sequence[Mapping[str, Any]],
    *,
    depth_margin_in: float = 0.12,
    inset: float = 0.15,
    use_dilated_sky: bool = True,
) -> np.ndarray:
    """9-point (center + 8 inset corners) 26-view visual-hull protection check on AA cells.
    Insetting corners inward (`inset=0.15`) prevents interior crawlspace cells that touch an
    exterior wall from falsely triggering 1-px dilated sky while still blocking exterior air."""
    m = len(cell_ijk)
    if m == 0:
        return np.zeros(0, dtype=bool)
    ii, jj, kk = cell_ijk[:, 0], cell_ijk[:, 1], cell_ijk[:, 2]
    x0, x1 = xs[ii], xs[ii + 1]
    y0, y1 = ys[jj], ys[jj + 1]
    z0, z1 = zs[kk], zs[kk + 1]
    xc, yc, zc = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
    dx, dy, dz = (x1 - x0) * inset, (y1 - y0) * inset, (z1 - z0) * inset
    xa, xb = x0 + dx, x1 - dx
    ya, yb = y0 + dy, y1 - dy
    za, zb = z0 + dz, z1 - dz
    pts = np.vstack(
        [
            np.column_stack([xc, yc, zc]),
            np.column_stack([xa, ya, za]),
            np.column_stack([xb, ya, za]),
            np.column_stack([xa, yb, za]),
            np.column_stack([xb, yb, za]),
            np.column_stack([xa, ya, zb]),
            np.column_stack([xb, ya, zb]),
            np.column_stack([xa, yb, zb]),
            np.column_stack([xb, yb, zb]),
        ]
    )
    p9 = _pts_protrude_v26(
        pts,
        center,
        centre_m,
        v26_bufs,
        depth_margin_in=depth_margin_in,
        use_dilated_sky=use_dilated_sky,
    )
    return p9.reshape(9, m).any(axis=0)


def rebuild_solid_cell_boundary(
    raw: Mapping[str, Any],
    cleaned: Mapping[str, Any],
    *,
    plane_tol: float = 0.002,
    max_cavity_closure_passes: int = 14,
) -> dict[str, Any]:
    """Step 1 + Milestone D2 Core: Planar-region coplanar merge + global oblique plane snapping +
    exact 26-view visual-hull protection + non-protruding (900x600) AA/oblique hole & recede
    backing + converged crawlspace buried-cavity closure."""
    t0 = time.perf_counter()
    raw_v = np.asarray(raw["verts"], dtype=np.float64)
    center = raw_v.mean(axis=0)
    r_loc, r_tris, r_mats, r_uvs, r_norms, r_cents, _r_areas = _payload_to_tris(raw, center)
    vl, ctris, cmats, _cuvs, norms, cents, areas = _payload_to_tris(cleaned, center)

    # 1A. Coplanar planar-region merge + global oblique plane snapping (<2.5mm stair-ramp dedup!)
    regions = merge_coplanar_planar_regions(vl, ctris, cmats, norms, areas, plane_tol=plane_tol)
    aa_regions = [r for r in regions if r["is_axis_aligned"]]
    ob_regions = _deduplicate_oblique_regions(
        [r for r in regions if not r["is_axis_aligned"]],
        normal_cos=0.999,
        plane_tol=0.0025,
    )

    # 1A.5. Detect BOTH_AIR single-sided thin strips (AA + oblique) so we can inject exact 0.04m
    # parallel backing split planes inward toward the building core (`holes_px -> 0`, `grown_px ~ 0`).
    raw_caster = EmbreeCaster(r_loc, r_tris)
    caster = EmbreeCaster(vl, ctris)
    d14 = _dirs14()
    d64 = _fib_dirs(64)
    thin_backing_t = 0.04
    tri_both_air = np.zeros(len(ctris), dtype=bool)
    if len(ctris) > 0:
        p_pos = cents + norms * 0.015
        p_neg = cents - norms * 0.015
        ext_pos = compute_views26_air_visibility(p_pos, raw_caster) > 0
        ext_neg = compute_views26_air_visibility(p_neg, raw_caster) > 0
        s_pos, _, _, _ = _classify_points_embree(p_pos, caster, norms, dirs14=d14, dirs64=d64, miss_weight=0.45)
        s_neg, _, _, _ = _classify_points_embree(p_neg, caster, norms, dirs14=d14, dirs64=d64, miss_weight=0.45)
        tri_both_air = (ext_pos & ext_neg) | ((~s_pos) & (~s_neg))

    # 1B. Exact axis-aligned plane grid from merged planar regions + bbox + 0.04m AA thin-strip backs
    axis_vals: list[list[float]] = [[float(vl[:, ax].min()), float(vl[:, ax].max())] for ax in range(3)]
    for reg in aa_regions:
        n = reg["normal"]
        ax = int(np.argmax(np.abs(n)))
        sign = 1.0 if n[ax] >= 0 else -1.0
        axis_vals[ax].append(float(reg["d"] * sign))
    aa_base_coords = [
        _cluster_coords_1d(np.asarray(axis_vals[ax], dtype=np.float64), tol=plane_tol)
        for ax in range(3)
    ]
    aa_thin_planes_added = 0
    for reg in aa_regions:
        tids = reg["tri_indices"]
        ba_area = float(areas[tids][tri_both_air[tids]].sum()) if len(tids) else 0.0
        tot_area = float(areas[tids].sum()) if len(tids) else 0.0
        if tot_area <= 1e-6 or ba_area < 0.25 * tot_area:
            continue
        n = reg["normal"]
        ax = int(np.argmax(np.abs(n)))
        sign = 1.0 if n[ax] >= 0 else -1.0
        coord = float(reg["d"] * sign)
        reg_cent = cents[tids].mean(axis=0)
        # Shift 0.04m inward toward building center (local origin 0)
        inward_dir = -1.0 if float(reg_cent[ax]) > 0.0 else 1.0
        if abs(float(reg_cent[ax])) < 0.1:
            inward_dir = -sign
        back_coord = coord + inward_dir * thin_backing_t
        if float(vl[:, ax].min()) + 0.005 < back_coord < float(vl[:, ax].max()) - 0.005:
            # Only inject if no existing plane already provides a <= 0.08m backing slice
            dists_inward = (aa_base_coords[ax] - coord) * inward_dir
            has_close_back = bool(np.any((dists_inward > 0.005) & (dists_inward <= 0.085)))
            if not has_close_back:
                axis_vals[ax].append(back_coord)
                aa_thin_planes_added += 1

    ob_thin_regions = 0
    for reg in ob_regions:
        tids = reg["tri_indices"]
        ba_area = float(areas[tids][tri_both_air[tids]].sum()) if len(tids) else 0.0
        tot_area = float(areas[tids].sum()) if len(tids) else 0.0
        is_thin = tot_area > 1e-6 and ba_area >= 0.25 * tot_area
        reg["is_thin_sheet"] = is_thin
        if is_thin:
            reg_cent = cents[tids].mean(axis=0)
            # Local origin (0,0,0) is floor center; shift backing plane inward toward floor center
            dot_in = float(np.dot(-reg_cent, reg["normal"]))
            reg["back_sign"] = 1.0 if dot_in > 0.05 else -1.0
            # Ensure thin oblique parapet/wing top & bottom Z bounds exist in Z grid so the 4cm
            # backing slab never protrudes vertically past the thin strip's own Z span!
            pts_thin = vl[ctris[tids]].reshape(-1, 3)
            axis_vals[2].append(float(pts_thin[:, 2].min()))
            axis_vals[2].append(float(pts_thin[:, 2].max()))
            ob_thin_regions += 1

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

    # Ceiling-aware walkable probe headroom mask: walk upward up to 1.15m from each walkable probe
    # ONLY through contiguous interior-visible AIR cells (STOP at any ceiling/soffit slab so buried
    # attic/crawlspace pockets above ceilings are never falsely protected!).
    solid_emb_3d = solid_emb_1d.reshape(nx, ny, nz)
    int_air_3d = int_air_1d.reshape(nx, ny, nz)
    probe_headroom_mask = probe_cell_mask.copy()
    if len(probes_l):
        for idx_p in range(len(probes_l)):
            ci_p, cj_p, ck_p = int(pi[idx_p]), int(pj[idx_p]), int(pk[idx_p])
            z_top_req = float(probes_l[idx_p, 2]) + 1.15
            for kk_h in range(ck_p + 1, nz):
                if zs[kk_h] >= z_top_req:
                    break
                if solid_emb_3d[ci_p, cj_p, kk_h] or (not int_air_3d[ci_p, cj_p, kk_h] and not ext_imm[ci_p, cj_p, kk_h]):
                    break
                probe_headroom_mask[ci_p, cj_p, kk_h] = True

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
    # (+ 0.04m parallel backing split plane behind BOTH_AIR oblique thin strips!)
    cell_ob_planes: dict[tuple[int, int, int], list[tuple[np.ndarray, float]]] = collections.defaultdict(list)
    ob_thin_band_specs: list[tuple[np.ndarray, float, float, np.ndarray, np.ndarray]] = []
    for reg in ob_regions:
        n = reg["normal"]
        d = float(reg["d"])
        tids = reg["tri_indices"]
        pts_reg = vl[ctris[tids]].reshape(-1, 3)
        is_thin_reg = bool(reg.get("is_thin_sheet", False))
        pad_m = (thin_backing_t + 0.01) if is_thin_reg else 0.0
        reg_planes: list[tuple[np.ndarray, float]] = [(n, d)]
        if is_thin_reg:
            d_back = d + float(reg.get("back_sign", -1.0)) * thin_backing_t
            reg_planes.append((n, d_back))
            d_lo, d_hi = (d_back, d) if d_back < d else (d, d_back)
            ob_thin_band_specs.append(
                (n, d_lo - 0.003, d_hi + 0.003, pts_reg.min(axis=0) - 0.08, pts_reg.max(axis=0) + 0.08)
            )
        i0 = max(0, int(np.searchsorted(xs, float(pts_reg[:, 0].min()) - pad_m) - 1))
        i1 = min(nx, int(np.searchsorted(xs, float(pts_reg[:, 0].max()) + pad_m)))
        j0 = max(0, int(np.searchsorted(ys, float(pts_reg[:, 1].min()) - pad_m) - 1))
        j1 = min(ny, int(np.searchsorted(ys, float(pts_reg[:, 1].max()) + pad_m)))
        k0 = max(0, int(np.searchsorted(zs, float(pts_reg[:, 2].min()) - pad_m) - 1))
        k1 = min(nz, int(np.searchsorted(zs, float(pts_reg[:, 2].max()) + pad_m)))
        for ti in tids:
            tpts = vl[ctris[ti]]
            ti0 = max(i0, int(np.searchsorted(xs, float(tpts[:, 0].min()) - pad_m) - 1))
            ti1 = min(i1, int(np.searchsorted(xs, float(tpts[:, 0].max()) + pad_m)))
            tj0 = max(j0, int(np.searchsorted(ys, float(tpts[:, 1].min()) - pad_m) - 1))
            tj1 = min(j1, int(np.searchsorted(ys, float(tpts[:, 1].max()) + pad_m)))
            tk0 = max(k0, int(np.searchsorted(zs, float(tpts[:, 2].min()) - pad_m) - 1))
            tk1 = min(k1, int(np.searchsorted(zs, float(tpts[:, 2].max()) + pad_m)))
            for i in range(ti0, ti1):
                x0, x1 = xs[i], xs[i + 1]
                for j in range(tj0, tj1):
                    y0, y1 = ys[j], ys[j + 1]
                    for k in range(tk0, tk1):
                        z0, z1 = zs[k], zs[k + 1]
                        for pn, pd in reg_planes:
                            s_min = (
                                pn[0] * (x0 if pn[0] >= 0 else x1)
                                + pn[1] * (y0 if pn[1] >= 0 else y1)
                                + pn[2] * (z0 if pn[2] >= 0 else z1)
                            ) - pd
                            s_max = (
                                pn[0] * (x1 if pn[0] >= 0 else x0)
                                + pn[1] * (y1 if pn[1] >= 0 else y0)
                                + pn[2] * (z1 if pn[2] >= 0 else z0)
                            ) - pd
                            if s_min < -1e-4 and s_max > 1e-4:
                                cell_ob_planes[(i, j, k)].append((pn, pd))

    ob_sub_polys: list[m3d.Manifold] = []
    ob_sub_cents: list[np.ndarray] = []
    ob_sub_cells: list[tuple[int, int, int]] = []
    cell_to_ob_indices: dict[tuple[int, int, int], list[int]] = collections.defaultdict(list)
    cell_ob_uniq: dict[tuple[int, int, int], list[tuple[np.ndarray, float]]] = {}
    cell_sig_to_ob: dict[tuple[tuple[int, int, int], tuple[int, ...]], int] = {}
    for (i, j, k), plist in cell_ob_planes.items():
        uniq: list[tuple[np.ndarray, float]] = []
        for n, d in plist:
            dup = False
            for un, ud in uniq:
                if abs(float(np.dot(n, un))) > 0.9994:
                    d_cmp = ud if float(np.dot(n, un)) > 0 else -ud
                    if abs(d - d_cmp) < 0.0025:
                        dup = True
                        break
            if not dup:
                uniq.append((n, d))
        uniq = uniq[:8]
        cell_ob_uniq[(i, j, k)] = uniq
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
                c_new = vp.mean(axis=0)
                ob_sub_polys.append(pc)
                ob_sub_cents.append(c_new)
                ob_sub_cells.append((i, j, k))
                cell_to_ob_indices[(i, j, k)].append(oi_new)
                sig = tuple(1 if float(np.dot(c_new, un)) >= ud else -1 for un, ud in uniq)
                cell_sig_to_ob[((i, j, k), sig)] = oi_new

    def _lookup_containing_ob_poly(ck_q: tuple[int, int, int], pt_q: np.ndarray) -> int | None:
        uniq_q = cell_ob_uniq.get(ck_q)
        if not uniq_q:
            return None
        sig_q = tuple(1 if float(np.dot(pt_q, un)) >= ud else -1 for un, ud in uniq_q)
        return cell_sig_to_ob.get((ck_q, sig_q))

    solid_aa = solid.copy()
    for cell_key in cell_ob_planes:
        solid_aa[cell_key] = False

    ob_is_solid = np.zeros(len(ob_sub_polys), dtype=bool)
    ob_ext_imm = np.zeros(len(ob_sub_polys), dtype=bool)
    ob_v26_cnt = np.zeros(len(ob_sub_polys), dtype=np.int16)
    ob_is_thin_backing = np.zeros(len(ob_sub_polys), dtype=bool)
    ob_sub_cents_arr = np.asarray(ob_sub_cents, dtype=np.float64) if ob_sub_cents else np.zeros((0, 3), dtype=np.float64)
    if len(ob_sub_cents_arr):
        for tn, td_lo, td_hi, tmin, tmax in ob_thin_band_specs:
            proj_t = ob_sub_cents_arr @ tn
            in_band = (
                (proj_t >= td_lo) & (proj_t <= td_hi)
                & (ob_sub_cents_arr[:, 0] >= tmin[0]) & (ob_sub_cents_arr[:, 0] <= tmax[0])
                & (ob_sub_cents_arr[:, 1] >= tmin[1]) & (ob_sub_cents_arr[:, 1] <= tmax[1])
                & (ob_sub_cents_arr[:, 2] >= tmin[2]) & (ob_sub_cents_arr[:, 2] <= tmax[2])
            )
            ob_is_thin_backing |= in_band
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

    # 1F.4. Exact 26-view visual-hull protection (900x600 raw depth buffers + 15% inset corners!)
    # Inset corners keep exterior air blocked (0 grown_px) while unblocking interior buried chases!
    centre_m, v26_bufs = _render_v26_raw_buffers(raw_v, r_tris, size=(900, 600)) if len(r_tris) > 0 else (center, [])
    v26_prot_aa = np.zeros((nx, ny, nz), dtype=bool)
    v26_prot_aa_cent_undil = np.zeros((nx, ny, nz), dtype=bool)
    if v26_bufs:
        air_ijk = np.argwhere(~solid_aa)
        if len(air_ijk):
            v26_prot_aa[air_ijk[:, 0], air_ijk[:, 1], air_ijk[:, 2]] = _aa_cells_protrude_v26(
                air_ijk, xs, ys, zs, center, centre_m, v26_bufs, depth_margin_in=0.12, inset=0.15, use_dilated_sky=True
            )
            air_cents = np.column_stack([cx[air_ijk[:, 0]], cy[air_ijk[:, 1]], cz[air_ijk[:, 2]]])
            v26_prot_aa_cent_undil[air_ijk[:, 0], air_ijk[:, 1], air_ijk[:, 2]] = _pts_protrude_v26(
                air_cents, center, centre_m, v26_bufs, depth_margin_in=0.12, use_dilated_sky=False
            )
    v26_prot_ob = np.zeros(len(ob_sub_polys), dtype=bool)
    v26_prot_ob_strict = np.zeros(len(ob_sub_polys), dtype=bool)
    v26_prot_ob_cent_undil = np.zeros(len(ob_sub_polys), dtype=bool)
    if v26_bufs and len(ob_sub_polys):
        ob_v_list: list[np.ndarray] = []
        ob_v_owner: list[int] = []
        for oi, pc in enumerate(ob_sub_polys):
            mp = pc.to_mesh()
            vp = np.asarray(mp.vert_properties, dtype=np.float64)[:, :3]
            if len(vp):
                c_oi = ob_sub_cents_arr[oi]
                # 15% inset toward polytope centroid + centroid itself
                vp_in = np.vstack([c_oi[None, :], c_oi[None, :] + 0.85 * (vp - c_oi[None, :])])
                ob_v_list.append(vp_in)
                ob_v_owner.extend([oi] * len(vp_in))
        if ob_v_list:
            all_ob_v = np.vstack(ob_v_list)
            owners_arr = np.asarray(ob_v_owner, dtype=np.int64)
            ob_vp = _pts_protrude_v26(all_ob_v, center, centre_m, v26_bufs, depth_margin_in=0.12, use_dilated_sky=True)
            np.logical_or.at(v26_prot_ob, owners_arr, ob_vp)
            ob_vp_st = _pts_protrude_v26(all_ob_v, center, centre_m, v26_bufs, depth_margin_in=0.03, use_dilated_sky=True)
            np.logical_or.at(v26_prot_ob_strict, owners_arr, ob_vp_st)
        v26_prot_ob_cent_undil = _pts_protrude_v26(
            ob_sub_cents_arr, center, centre_m, v26_bufs, depth_margin_in=0.12, use_dilated_sky=False
        )

    # 1F.5. Non-protruding (900x600, 2-pass) VIEWS_26 hole/recede backing!
    # Uses exact containing-sub-poly lookup (`_lookup_containing_ob_poly`) so oblique backing NEVER
    # flips a neighboring air sub-poly across a plane (fixes west stair parapet cap 215px sliver!),
    # and allows 0.04m thin-sheet slabs (`ob_is_thin_backing` / thin AA cells <= 0.06m) to back
    # true `holes` (`hb & ~ha`) using un-dilated centroid check (`holes_px -> 0`, `grown_px <= 0.01%`)!
    v26_hole_backed_aa = 0
    v26_hole_backed_ob = 0
    if v26_bufs and len(r_tris) > 0:
        for _bpass in range(2):
            ob_solids_init = [pc for pc, keep in zip(ob_sub_polys, ob_is_solid) if keep]
            uv0, ut0, _ = _extract_clean_solid_mesh(solid_aa, xs, ys, zs, ob_solids_init, probes_l)
            if len(ut0) == 0:
                break
            pos_a_in = (uv0 + center - centre_m) * IN_PER_M
            pos_b_in = (raw_v - centre_m) * IN_PER_M
            ca_fast = ReusableCaster(EmbreeCaster)
            fa_ids = np.arange(len(ut0), dtype=np.int64)
            pass_backed = 0
            for b in v26_bufs:
                rb = b["rb"]
                ra = ortho_first_hit(pos_a_in, ut0, fa_ids, b["vw"], pos_b_in, (b["W"], b["H"]), ca_fast)
                hb = rb.tri >= 0
                ha = ra.tri >= 0
                is_hole = hb & ~ha
                both = hb & ha
                receded = np.zeros_like(both)
                if both.any():
                    receded[both] = (ra.depth[both] - rb.depth[both]) > 0.15
                need_back = is_hole | receded
                if not need_back.any():
                    continue
                nr, nc = np.nonzero(need_back)
                hole_flags = is_hole[nr, nc]
                for step_m in (0.004, 0.020, -0.015):
                    p_back_in = (
                        rb.xs[nc][:, None] * rb.right[None, :]
                        + rb.ys[nr][:, None] * rb.up[None, :]
                        + rb.standoff[None, :]
                        + (rb.depth[nr, nc] + step_m * IN_PER_M)[:, None] * rb.direction[None, :]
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
                    hf_in = hole_flags[in_bb]
                    bi = np.clip(np.searchsorted(xs, pb[:, 0]) - 1, 0, nx - 1)
                    bj = np.clip(np.searchsorted(ys, pb[:, 1]) - 1, 0, ny - 1)
                    bk = np.clip(np.searchsorted(zs, pb[:, 2]) - 1, 0, nz - 1)
                    for idx_b in range(len(pb)):
                        ck = (int(bi[idx_b]), int(bj[idx_b]), int(bk[idx_b]))
                        if probe_cell_mask[ck]:
                            continue
                        is_h = bool(hf_in[idx_b])
                        if step_m < 0.0 and not is_h:
                            continue
                        if ck in cell_to_ob_indices:
                            # Exact containing sub-poly only! Never flip a sibling sub-poly across the plane!
                            oi_hit = _lookup_containing_ob_poly(ck, pb[idx_b])
                            if oi_hit is None or ob_is_solid[oi_hit]:
                                continue
                            if step_m < 0.0:
                                allow_ob = bool(ob_is_thin_backing[oi_hit])
                            else:
                                allow_ob = (
                                    (not v26_prot_ob_strict[oi_hit])
                                    or (is_h and ob_is_thin_backing[oi_hit])
                                )
                            if allow_ob:
                                ob_is_solid[oi_hit] = True
                                v26_hole_backed_ob += 1
                                pass_backed += 1
                        elif step_m > 0.0 and not solid_aa[ck]:
                            min_cell_t = min(float(dx_arr[ck[0]]), float(dy_arr[ck[1]]), float(dz_arr[ck[2]]))
                            allow_aa = (
                                (not v26_prot_aa[ck])
                                or (is_h and min_cell_t <= 0.065 and not v26_prot_aa_cent_undil[ck])
                            )
                            if allow_aa:
                                solid_aa[ck] = True
                                v26_hole_backed_aa += 1
                                pass_backed += 1
            if pass_backed == 0:
                break

    # 1G. Converged watertight SOLID <-> AIR extraction + 2-phase buried-cavity closure!
    # Phase 1 protects 15%-inset visual hull + ceiling-aware probe headroom.
    # Phase 2 (once Phase 1 converges with residual buried chases) relaxes to exact centroid-only
    # un-dilated sky protection + probe headroom so interior wall/ceiling chases seal cleanly to 0!
    hard_imm_aa = v26_prot_aa | probe_headroom_mask
    hard_imm_ob = v26_prot_ob.copy()
    hard_imm_aa_p2 = v26_prot_aa_cent_undil | probe_headroom_mask
    hard_imm_ob_p2 = v26_prot_ob_cent_undil.copy()
    for oi, ck_o in enumerate(ob_sub_cells):
        if probe_headroom_mask[ck_o]:
            hard_imm_ob[oi] = True
            hard_imm_ob_p2[oi] = True
    closure_phase = 1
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
                "phase": closure_phase,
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

        # Step along outward normal of each buried non-degenerate triangle into the exact unseen AIR cell
        bur_ids = np.nonzero(tri_buried & ok_u)[0]
        bp0, bp1, bp2 = uv[ut[bur_ids, 0]], uv[ut[bur_ids, 1]], uv[ut[bur_ids, 2]]
        bcents = (bp0 + bp1 + bp2) / 3.0
        bcr = np.cross(bp1 - bp0, bp2 - bp0)
        bln = np.linalg.norm(bcr, axis=1)
        bnorms = np.divide(bcr, np.maximum(bln[:, None], 1e-12))

        imm_aa_cur = hard_imm_aa if closure_phase == 1 else hard_imm_aa_p2
        imm_ob_cur = hard_imm_ob if closure_phase == 1 else hard_imm_ob_p2
        flipped_aa = 0
        flipped_ob = 0
        for eps in (0.005, 0.03, 0.12, 0.30):
            q_air = bcents + bnorms * eps
            for q in q_air:
                if not (xs[0] <= q[0] <= xs[-1] and ys[0] <= q[1] <= ys[-1] and zs[0] <= q[2] <= zs[-1]):
                    continue
                ii = int(np.clip(np.searchsorted(xs, q[0]) - 1, 0, nx - 1))
                jj = int(np.clip(np.searchsorted(ys, q[1]) - 1, 0, ny - 1))
                kk = int(np.clip(np.searchsorted(zs, q[2]) - 1, 0, nz - 1))
                ck = (ii, jj, kk)
                if ck in cell_to_ob_indices:
                    oi_q = _lookup_containing_ob_poly(ck, q)
                    if oi_q is not None and not ob_is_solid[oi_q] and not imm_ob_cur[oi_q]:
                        ob_is_solid[oi_q] = True
                        flipped_ob += 1
                elif not solid_aa[ck] and not imm_aa_cur[ck]:
                    solid_aa[ck] = True
                    flipped_aa += 1

        closure_history[-1]["flipped_aa_cells"] = flipped_aa
        closure_history[-1]["flipped_ob_polys"] = flipped_ob
        if flipped_aa == 0 and flipped_ob == 0:
            if closure_phase == 1:
                closure_phase = 2
                continue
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
        "center": center.tolist(),
        "verts_local": uv.tolist(),
        "verts": (uv + center).tolist(),
        "faces": out_faces,
        "plane_tables": build_oriented_plane_tables_from_payload(cleaned, raw, center),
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
        "aa_thin_backing_planes_added": aa_thin_planes_added,
        "ob_thin_backing_regions": ob_thin_regions,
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


def _canon_unoriented_normal(n: np.ndarray) -> np.ndarray:
    nx, ny, nz = float(n[0]), float(n[1]), float(n[2])
    if (abs(nx) > 1e-4 and nx < 0) or (abs(nx) <= 1e-4 and abs(ny) > 1e-4 and ny < 0) or (
        abs(nx) <= 1e-4 and abs(ny) <= 1e-4 and nz < 0
    ):
        return -n
    return n


def _extract_lines_from_geom(geom: Any) -> list[list[float]]:
    segs: list[list[float]] = []
    if geom is None or geom.is_empty:
        return segs
    gtype = getattr(geom, "geom_type", "")
    if gtype == "LineString":
        coords = list(geom.coords)
        for k in range(len(coords) - 1):
            x0, y0 = float(coords[k][0]), float(coords[k][1])
            x1, y1 = float(coords[k + 1][0]), float(coords[k + 1][1])
            if math.hypot(x1 - x0, y1 - y0) > 1e-4:
                segs.append([x0, y0, x1, y1])
    elif hasattr(geom, "geoms"):
        for sub in geom.geoms:
            segs.extend(_extract_lines_from_geom(sub))
    return segs


def extract_clean_planar_seams(tri_entries: Sequence[Mapping[str, Any]]) -> list[list[float]]:
    """Extract clean, deduplicated, linemerged interior material-seam segments (`ma < mb`)
    from 2D raw source triangles on a single plane (flat-cap mitre buffer -> zero 5mm end stubs
    and zero parallel double lines)."""
    mat_polys: dict[int, list[Any]] = collections.defaultdict(list)
    for tr in tri_entries:
        p2 = tr.get("p")
        if not p2 or len(p2) < 3:
            continue
        try:
            pg = ShapelyPolygon(p2)
            if not pg.is_valid:
                pg = pg.buffer(0)
            if not pg.is_empty and pg.area > 1e-8:
                mat_polys[int(tr["m"])].append(pg)
        except Exception:
            continue
    if len(mat_polys) < 2:
        return []

    merged_by_mat: dict[int, Any] = {}
    bounds_by_mat: dict[int, tuple[float, float, float, float]] = {}
    for mi, plist in mat_polys.items():
        try:
            g = unary_union(plist)
            if not g.is_valid:
                g = g.buffer(0)
            # Close sub-mm hairline triangulation cracks within same material without growing outward
            g = g.buffer(0.0004, cap_style=2, join_style=2).buffer(-0.0004, cap_style=2, join_style=2)
            g = g.simplify(0.0005, preserve_topology=True)
            if not g.is_empty and g.area > 1e-8:
                merged_by_mat[mi] = g
                bounds_by_mat[mi] = g.bounds
        except Exception:
            continue
    if len(merged_by_mat) < 2:
        return []

    mat_keys = sorted(merged_by_mat.keys())
    seen_seg: set[tuple[int, int, int, int]] = set()
    seams: list[list[float]] = []
    for idx_a, ma in enumerate(mat_keys):
        ga = merged_by_mat[ma]
        ax0, ay0, ax1, ay1 = bounds_by_mat[ma]
        for mb in mat_keys[idx_a + 1 :]:
            bx0, by0, bx1, by1 = bounds_by_mat[mb]
            if ax1 + 0.004 < bx0 or bx1 + 0.004 < ax0 or ay1 + 0.004 < by0 or by1 + 0.004 < ay0:
                continue
            gb = merged_by_mat[mb]
            try:
                gb_buf = gb.buffer(0.0015, cap_style=2, join_style=2)
                seam_geom = ga.boundary.intersection(gb_buf)
                if seam_geom.is_empty:
                    continue
                if seam_geom.geom_type in ("MultiLineString", "GeometryCollection"):
                    try:
                        seam_geom = linemerge(seam_geom)
                    except Exception:
                        pass
                seam_geom = seam_geom.simplify(0.0005, preserve_topology=True)
                for seg in _extract_lines_from_geom(seam_geom):
                    x0, y0, x1, y1 = seg
                    if math.hypot(x1 - x0, y1 - y0) < 0.003:
                        continue
                    k1 = (int(round(x0 * 1000)), int(round(y0 * 1000)), int(round(x1 * 1000)), int(round(y1 * 1000)))
                    k2 = (k1[2], k1[3], k1[0], k1[1])
                    k_c = k1 if k1 < k2 else k2
                    if k_c not in seen_seg:
                        seen_seg.add(k_c)
                        seams.append(seg)
            except Exception:
                continue
    return seams


def build_planar_material_and_uv_tables(
    r_loc: np.ndarray,
    r_tris: np.ndarray,
    r_mats: np.ndarray,
    r_norms: np.ndarray,
    raw_planes: Sequence[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, int, tuple[float, ...] | None]],
    *,
    plane_tol: float = 0.004,
) -> dict[str, dict[str, Any]]:
    """Build per-ORIENTED-plane lookup tables (`O:kx,ky,kz,kd`) containing:
      - Canonical plane basis `(o, u, v, n)` in centered local coordinates
      - Compact 2D source triangles with exact `(mat_id, affine_uv_in_plane_basis)`
      - Clean interior material-seam line segments (`mat_a <-> mat_b`) for Step 2 2D CDT.
    Oriented bucketing prevents opposite-facing surfaces (e.g. +Z floor vs -Z ceiling within 4mm)
    from contaminating each other's materials or seams.
    """
    buckets: dict[tuple[int, int, int, int], list[int]] = collections.defaultdict(list)
    rp0 = r_loc[r_tris[:, 0]]
    for i in range(len(r_tris)):
        on = r_norms[i]
        d = float(np.dot(rp0[i], on))
        key = (
            int(round(float(on[0]) * 100.0)),
            int(round(float(on[1]) * 100.0)),
            int(round(float(on[2]) * 100.0)),
            int(round(d / max(plane_tol, 1e-4))),
        )
        buckets[key].append(i)

    tables: dict[str, dict[str, Any]] = {}
    for key, idxs in buckets.items():
        n_sum = np.zeros(3, dtype=np.float64)
        for si in idxs:
            n_sum += r_norms[si]
        nl = float(np.linalg.norm(n_sum))
        if nl < 1e-9:
            continue
        on = n_sum / nl
        d_med = float(np.median([float(np.dot(rp0[si], on)) for si in idxs]))
        origin_p = on * d_med
        u_p, v_p = _plane_basis_np(on)

        tri_entries: list[dict[str, Any]] = []
        for si in idxs:
            pts3 = r_loc[r_tris[si]]
            p2 = [
                [float(np.dot(pt - origin_p, u_p)), float(np.dot(pt - origin_p, v_p))]
                for pt in pts3
            ]
            o_s, u_s, v_s, _n_s, mat_s, aff_s = raw_planes[si]
            aff_p: list[float] | None = None
            if aff_s is not None:
                au_s, bu_s, cu_s, av_s, bv_s, cv_s = aff_s
                uv3 = [
                    (
                        au_s * float(np.dot(pt - o_s, u_s)) + bu_s * float(np.dot(pt - o_s, v_s)) + cu_s,
                        av_s * float(np.dot(pt - o_s, u_s)) + bv_s * float(np.dot(pt - o_s, v_s)) + cv_s,
                    )
                    for pt in pts3
                ]
                x0, y0 = p2[0]
                x1, y1 = p2[1]
                x2, y2 = p2[2]
                dx1, dy1 = x1 - x0, y1 - y0
                dx2, dy2 = x2 - x0, y2 - y0
                det = dx1 * dy2 - dx2 * dy1
                if abs(det) > 1e-10:
                    inv = 1.0 / det
                    u0, v0 = uv3[0]
                    du1, dv1 = uv3[1][0] - u0, uv3[1][1] - v0
                    du2, dv2 = uv3[2][0] - u0, uv3[2][1] - v0
                    au = (du1 * dy2 - du2 * dy1) * inv
                    bu = (-du1 * dx2 + du2 * dx1) * inv
                    av = (dv1 * dy2 - dv2 * dy1) * inv
                    bv = (-dv1 * dx2 + dv2 * dx1) * inv
                    aff_p = [
                        au,
                        bu,
                        u0 - au * x0 - bu * y0,
                        av,
                        bv,
                        v0 - av * x0 - bv * y0,
                    ]
            tri_entries.append({"p": p2, "m": int(mat_s), "a": aff_p})

        seams = extract_clean_planar_seams(tri_entries)
        key_str = f"O:{key[0]},{key[1]},{key[2]},{key[3]}"
        tables[key_str] = {
            "n": on.tolist(),
            "o": origin_p.tolist(),
            "u": u_p.tolist(),
            "v": v_p.tolist(),
            "tris": tri_entries,
            "seams": seams,
        }
    return tables


def build_oriented_plane_tables_from_payload(
    cleaned_payload: Mapping[str, Any],
    raw_payload: Mapping[str, Any],
    center: np.ndarray,
    *,
    plane_tol: float = 0.004,
) -> dict[str, dict[str, Any]]:
    """Build oriented `plane_tables` directly from Embree-cleaned & oriented visible triangles
    (excluding buried cavity trash and properly separating +N vs -N surfaces), with material
    indices remapped cleanly to `raw_payload["materials"]`."""
    center_arr = np.asarray(center, dtype=np.float64)
    c_loc, c_tris, c_mats, c_uvs_v, c_norms, _, _ = _payload_to_tris(cleaned_payload, center_arr)
    if len(c_tris) == 0:
        return {}
    raw_mats = list(raw_payload.get("materials") or [])
    c_mat_names = list(cleaned_payload.get("materials") or raw_mats)
    raw_idx_map = {name: idx for idx, name in enumerate(raw_mats)}
    c_to_raw = np.array(
        [raw_idx_map.get(c_mat_names[m], m) if 0 <= m < len(c_mat_names) else m for m in c_mats],
        dtype=np.int64,
    )
    cp0, cp1, cp2 = c_loc[c_tris[:, 0]], c_loc[c_tris[:, 1]], c_loc[c_tris[:, 2]]

    c_planes: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, int, tuple[float, ...] | None]] = []
    for i in range(len(c_tris)):
        n = c_norms[i]
        u_ax, v_ax = _plane_basis_np(n)
        o = cp0[i]
        q1 = (float(np.dot(cp1[i] - o, u_ax)), float(np.dot(cp1[i] - o, v_ax)))
        q2 = (float(np.dot(cp2[i] - o, u_ax)), float(np.dot(cp2[i] - o, v_ax)))
        aff = None
        uvt = c_uvs_v[i]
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
        c_planes.append((o, u_ax, v_ax, n, int(c_to_raw[i]), aff))
    return build_planar_material_and_uv_tables(c_loc, c_tris, c_to_raw, c_norms, c_planes, plane_tol=plane_tol)


def _blender_step2_cdt_uv_worker_source() -> str:
    """Pure Blender 5.1 Step 2 Worker: local-coord per-planar-region 2D CDT with constrained
    source material-seam edges, strict convex-quad merge (`max_fv <= 4`, `concave_faces == 0`),
    exact source affine UV lock (`A @ xy + b`), MESHmachine 0.21.1 finalize, packed PNGs.
    ZERO Sculta, ZERO `bmesh.ops.dissolve_limit`, NEVER `mesh.materials.clear()`.
    """
    return r'''
import bpy
import bmesh
from mathutils import Vector
from mathutils.geometry import delaunay_2d_cdt
import collections
import hashlib
import json
import math
import pathlib
import struct
import sys
import time

argv = sys.argv[sys.argv.index("--") + 1:]
cfg = json.loads(pathlib.Path(argv[0]).read_text(encoding="utf-8"))
payload = json.loads(pathlib.Path(cfg["payload_json"]).read_text(encoding="utf-8"))
out_blend = pathlib.Path(cfg["out_blend"])
_t_start = time.perf_counter()
_log_p = out_blend.with_suffix(".step2.log")
def _plog(msg):
    try:
        with _log_p.open("a", encoding="utf-8") as _lf:
            _lf.write(f"[{time.perf_counter()-_t_start:6.2f}s] {msg}\n")
    except Exception:
        pass
try:
    _log_p.parent.mkdir(parents=True, exist_ok=True)
    _log_p.write_text("", encoding="utf-8")
except Exception:
    pass
_plog("start worker")
floor_id = str(cfg["floor_id"])
tex_dirs = [pathlib.Path(d) for d in (cfg.get("texture_search_dirs") or [])]
texture_map = dict(cfg.get("texture_map") or {})
mtl_kd = dict(cfg.get("mtl_kd") or {})
enable_step2 = bool(cfg.get("enable_step2_cdt", True))

mpr_dir = str(cfg["mpr_dir"])
if mpr_dir not in sys.path:
    sys.path.insert(0, mpr_dir)
import manifold_planar_remesh as mpr

bpy.ops.wm.read_factory_settings(use_empty=True)

mm_loaded = False
try:
    bpy.ops.preferences.addon_enable(module="MESHmachine")
    mm_loaded = True
except Exception:
    mm_loaded = False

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

center_vec = Vector(tuple(float(c) for c in (payload.get("center") or [0.0, 0.0, 0.0])))
verts_local = payload.get("verts_local")
if verts_local is None:
    verts_local = [[v[0] - center_vec.x, v[1] - center_vec.y, v[2] - center_vec.z] for v in payload["verts"]]
plane_tables = payload.get("plane_tables") or {}

# Build BMesh in LOCAL centered coordinates (full 1-micron float32 precision!)
bm = bmesh.new()
uv_l = bm.loops.layers.uv.new("UVMap")
bm_vs = [bm.verts.new(Vector((float(v[0]), float(v[1]), float(v[2])))) for v in verts_local]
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

def _canon_n(n: Vector) -> Vector:
    if (abs(n.x) > 1e-4 and n.x < 0) or (abs(n.x) <= 1e-4 and abs(n.y) > 1e-4 and n.y < 0) or (
        abs(n.x) <= 1e-4 and abs(n.y) <= 1e-4 and n.z < 0
    ):
        return -n
    return n

def _lookup_plane_table(n: Vector, p0: Vector):
    nn = n.normalized()
    # 1. Exact ORIENTED plane lookup first (separates +Z floor from -Z ceiling!)
    d_o = nn.dot(p0)
    ox, oy, oz = int(round(nn.x * 100.0)), int(round(nn.y * 100.0)), int(round(nn.z * 100.0))
    od_i = int(round(d_o / 0.004))
    for dd in (0, -1, 1, -2, 2):
        entry = plane_tables.get(f"O:{ox},{oy},{oz},{od_i + dd}")
        if entry is not None:
            return entry
    # 2. Opposite-normal oriented fallback (for newly generated back-cap faces only)
    for dd in (0, -1, 1, -2, 2):
        entry = plane_tables.get(f"O:{-ox},{-oy},{-oz},{-od_i + dd}")
        if entry is not None:
            return entry
    # 3. Legacy unoriented key fallback
    cn = _canon_n(nn)
    d = cn.dot(p0)
    kx, ky, kz = int(round(cn.x * 100.0)), int(round(cn.y * 100.0)), int(round(cn.z * 100.0))
    kd_i = int(round(d / 0.004))
    for dd in (0, -1, 1, -2, 2):
        entry = plane_tables.get(f"{kx},{ky},{kz},{kd_i + dd}")
        if entry is not None:
            return entry
    return None

def _pt_in_tri_2d(px, py, p0, p1, p2, eps=-1e-4):
    ax, ay = p0; bx, by = p1; cx, cy = p2
    v0x, v0y = cx - ax, cy - ay
    v1x, v1y = bx - ax, by - ay
    v2x, v2y = px - ax, py - ay
    d00 = v0x * v0x + v0y * v0y
    d01 = v0x * v1x + v0y * v1y
    d11 = v1x * v1x + v1y * v1y
    den = d00 * d11 - d01 * d01
    if abs(den) < 1e-16:
        return False
    inv = 1.0 / den
    d02 = v0x * v2x + v0y * v2y
    d12 = v1x * v2x + v1y * v2y
    u = (d11 * d02 - d01 * d12) * inv
    v = (d00 * d12 - d01 * d02) * inv
    return u >= eps and v >= eps and (u + v) <= 1.0 - eps

def _build_plane_tri_grid(ptable, cell=1.0):
    grid = ptable.get("_grid")
    if grid is not None:
        return grid
    grid = collections.defaultdict(list)
    for tr in ptable["tris"]:
        p = tr["p"]
        x0 = min(p[0][0], p[1][0], p[2][0]); x1 = max(p[0][0], p[1][0], p[2][0])
        y0 = min(p[0][1], p[1][1], p[2][1]); y1 = max(p[0][1], p[1][1], p[2][1])
        for gx in range(int(math.floor(x0 / cell)), int(math.floor(x1 / cell)) + 1):
            for gy in range(int(math.floor(y0 / cell)), int(math.floor(y1 / cell)) + 1):
                grid[(gx, gy)].append(tr)
    ptable["_grid"] = grid
    return grid

def _query_raw_mat_and_uv(ptable, x2, y2, preferred_mat=None):
    """Exact 2D point-in-triangle lookup on plane P (spatially indexed!) -> nearest fallback."""
    grid = _build_plane_tri_grid(ptable, cell=1.0)
    gx, gy = int(math.floor(x2)), int(math.floor(y2))
    cands = grid.get((gx, gy)) or ptable["tris"]
    if preferred_mat is not None:
        for tr in cands:
            if tr["m"] == preferred_mat and _pt_in_tri_2d(x2, y2, tr["p"][0], tr["p"][1], tr["p"][2]):
                return tr["m"], tr["a"]
    for tr in cands:
        if _pt_in_tri_2d(x2, y2, tr["p"][0], tr["p"][1], tr["p"][2]):
            return tr["m"], tr["a"]
    # Nearest raw triangle centroid fallback (search local 3x3 cells first, then full plane)
    near_cands = []
    for ox in (-1, 0, 1):
        for oy in (-1, 0, 1):
            near_cands.extend(grid.get((gx + ox, gy + oy), ()))
    pool = near_cands if near_cands else ptable["tris"]
    best = None
    best_d2 = 1e30
    if preferred_mat is not None:
        for tr in pool:
            if tr["m"] != preferred_mat:
                continue
            p = tr["p"]
            cx_t = (p[0][0] + p[1][0] + p[2][0]) / 3.0
            cy_t = (p[0][1] + p[1][1] + p[2][1]) / 3.0
            d2 = (x2 - cx_t) ** 2 + (y2 - cy_t) ** 2
            if d2 < best_d2:
                best_d2 = d2; best = tr
    if best is None:
        for tr in pool:
            p = tr["p"]
            cx_t = (p[0][0] + p[1][0] + p[2][0]) / 3.0
            cy_t = (p[0][1] + p[1][1] + p[2][1]) / 3.0
            d2 = (x2 - cx_t) ** 2 + (y2 - cy_t) ** 2
            if d2 < best_d2:
                best_d2 = d2; best = tr
    if best is not None:
        return best["m"], best["a"]
    return 0, None

def _seg_seg_intersect_t(ax, ay, bx, by, cx, cy, dx, dy):
    rx, ry = bx - ax, by - ay
    sx, sy = dx - cx, dy - cy
    den = rx * sy - ry * sx
    if abs(den) < 1e-12:
        return None
    t = ((cx - ax) * sy - (cy - ay) * sx) / den
    u = ((cx - ax) * ry - (cy - ay) * rx) / den
    if 1e-4 < t < 1.0 - 1e-4 and -1e-3 <= u <= 1.0 + 1e-3:
        return t
    return None

def _pt_on_seg_t(px, py, ax, ay, bx, by, tol=2e-3):
    rx, ry = bx - ax, by - ay
    l2 = rx * rx + ry * ry
    if l2 < 1e-10:
        return None
    t = ((px - ax) * rx + (py - ay) * ry) / l2
    if t <= 1e-3 or t >= 1.0 - 1e-3:
        return None
    ex = px - (ax + t * rx)
    ey = py - (ay + t * ry)
    if ex * ex + ey * ey <= tol * tol:
        return t
    return None

def _f32(x):
    return struct.unpack("f", struct.pack("f", float(x)))[0]

def _seg_dist_sq_2d(px, py, ax, ay, bx, by):
    rx, ry = bx - ax, by - ay
    l2 = rx * rx + ry * ry
    if l2 < 1e-14:
        dx, dy = px - ax, py - ay
        return dx * dx + dy * dy, 0.0, ax, ay
    t = ((px - ax) * rx + (py - ay) * ry) / l2
    tc = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    qx, qy = ax + tc * rx, ay + tc * ry
    dx, dy = px - qx, py - qy
    return dx * dx + dy * dy, tc, qx, qy

def _seg_seg_intersect_t_ext(ax, ay, bx, by, cx, cy, dx, dy, ext=2e-3):
    rx, ry = bx - ax, by - ay
    sx, sy = dx - cx, dy - cy
    den = rx * sy - ry * sx
    if abs(den) < 1e-12:
        return None
    l_r = math.hypot(rx, ry)
    l_s = math.hypot(sx, sy)
    if l_r < 1e-9 or l_s < 1e-9:
        return None
    t = ((cx - ax) * sy - (cy - ay) * sx) / den
    u = ((cx - ax) * ry - (cy - ay) * rx) / den
    tr = ext / l_r
    ur = ext / l_s
    if -tr <= t <= 1.0 + tr and -ur <= u <= 1.0 + ur:
        return max(0.0, min(1.0, t))
    return None

def _tri_ok_pts(p0, p1, p2):
    e0 = p1 - p0
    e1 = p2 - p1
    e2 = p0 - p2
    cr = e0.cross(p2 - p0)
    area = 0.5 * cr.length
    longest = max(e0.length, e1.length, e2.length)
    return (area > 1e-8) and (area > 1e-7 * max(longest * longest, 1e-12))

def _is_face_concave_exact(face):
    if len(face.verts) < 4:
        return False
    n = face.normal
    if n.length < 1e-9:
        return True
    n = n.normalized()
    ref = Vector((1.0, 0.0, 0.0)) if abs(n.x) < 0.9 else Vector((0.0, 1.0, 0.0))
    u = (ref - n * ref.dot(n)).normalized()
    v = n.cross(u)
    origin = face.verts[0].co
    pts2 = [((vt.co - origin).dot(u), (vt.co - origin).dot(v)) for vt in face.verts]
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
        else:
            # Collinear or near-zero vertex angle fails strict quad convexity too
            return True
    return sign == 0.0

def _quad_fan_ok(face):
    if len(face.verts) != 4:
        return True
    p0, p1, p2, p3 = face.verts[0].co, face.verts[1].co, face.verts[2].co, face.verts[3].co
    return _tri_ok_pts(p0, p1, p2) and _tri_ok_pts(p0, p2, p3)

def _bm_health(bm):
    oe = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    nme = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    nmv = sum(1 for v in bm.verts if not v.is_manifold and not v.is_boundary)
    return oe, nme, nmv

def _triangulate_nonconvex_or_ngon_strict(bm, faces_subset=None, world_check=False):
    """Split any fv>4 polygon or concave/collinear/degenerate 4-gon with ZERO collinear chords,
    ZERO T-junction chords, ZERO non-manifold edges, and ZERO open edges:
      - 4-gons: best non-degenerate diagonal `(0,2)` or `(1,3)`, else corner-centroid fan.
      - fv>4 split polygons: if 3 corners and 1 split edge, fan from opposite corner; otherwise
        fan from the strict interior centroid of the non-collinear corners (guaranteed watertight!).
    """
    rem_ngons = []
    rem_quads = []
    pool = list(faces_subset) if faces_subset is not None else list(bm.faces)
    for f in pool:
        if not f.is_valid:
            continue
        fv = len(f.verts)
        if fv > 4:
            rem_ngons.append(f)
        elif fv == 4:
            if _is_face_concave_exact(f) or (world_check and not _quad_fan_ok(f)):
                rem_quads.append(f)
    total_bad = len(rem_quads) + len(rem_ngons)
    if total_bad == 0:
        return 0

    for f in rem_quads:
        if not f.is_valid:
            continue
        saved_vs = list(f.verts)
        mi = f.material_index
        p0, p1, p2, p3 = saved_vs[0].co, saved_vs[1].co, saved_vs[2].co, saved_vs[3].co
        diag_02_ok = _tri_ok_pts(p0, p1, p2) and _tri_ok_pts(p0, p2, p3) and bm.edges.get((saved_vs[0], saved_vs[2])) is None
        diag_13_ok = _tri_ok_pts(p1, p2, p3) and _tri_ok_pts(p1, p3, p0) and bm.edges.get((saved_vs[1], saved_vs[3])) is None
        chosen = None
        if diag_02_ok and diag_13_ok:
            a02 = min(0.5 * (p1 - p0).cross(p2 - p0).length, 0.5 * (p2 - p0).cross(p3 - p0).length)
            a13 = min(0.5 * (p2 - p1).cross(p3 - p1).length, 0.5 * (p3 - p1).cross(p0 - p1).length)
            chosen = ((0, 1, 2), (0, 2, 3)) if a02 >= a13 else ((1, 2, 3), (1, 3, 0))
        elif diag_02_ok:
            chosen = ((0, 1, 2), (0, 2, 3))
        elif diag_13_ok:
            chosen = ((1, 2, 3), (1, 3, 0))
        if chosen is not None:
            bm.faces.remove(f)
            created_q = []
            ok_q = True
            for t_idx in chosen:
                try:
                    nf = bm.faces.new([saved_vs[i] for i in t_idx])
                    nf.material_index = mi
                    created_q.append(nf)
                except ValueError:
                    ok_q = False
                    break
            if ok_q and all(len(e.link_faces) == 2 for nf in created_q for e in nf.edges):
                continue
            for nf in created_q:
                if nf.is_valid:
                    bm.faces.remove(nf)
            try:
                f = bm.faces.new(saved_vs)
                f.material_index = mi
            except ValueError:
                continue
        rem_ngons.append(f)

    # Collinear-safe fan for every remaining fv>=4 polygon (ZERO collinear tris, ZERO NM chords!)
    for f in rem_ngons:
        if not f.is_valid:
            continue
        fvs = list(f.verts)
        k = len(fvs)
        if k < 4:
            continue
        mi = f.material_index
        fn = f.normal.copy()
        # Identify true non-collinear corner indices
        corners = []
        for i in range(k):
            p_prev = fvs[(i - 1) % k].co
            p_cur = fvs[i].co
            p_next = fvs[(i + 1) % k].co
            e1 = p_cur - p_prev
            e2 = p_next - p_cur
            l1, l2 = e1.length, e2.length
            if l1 > 1e-8 and l2 > 1e-8:
                if e1.cross(e2).length > 1e-5 * l1 * l2:
                    corners.append(i)
        # Case 1: Triangle with split vertices along ONE edge only -> fan from opposite corner (0 new verts!)
        fan_from = None
        if len(corners) == 3:
            c0, c1, c2 = corners
            d01 = (c1 - c0) % k
            d12 = (c2 - c1) % k
            d20 = (c0 - c2) % k
            if d01 > 1 and d12 == 1 and d20 == 1:
                fan_from = c2
            elif d12 > 1 and d20 == 1 and d01 == 1:
                fan_from = c0
            elif d20 > 1 and d01 == 1 and d12 == 1:
                fan_from = c1
        if fan_from is not None:
            v_hub = fvs[fan_from]
            # Verify no existing interior chord collides with spokes (v_hub, fvs[j])
            chord_free = True
            for step in range(2, k - 1):
                vj = fvs[(fan_from + step) % k]
                if bm.edges.get((v_hub, vj)) is not None:
                    chord_free = False
                    break
            if chord_free:
                bm.faces.remove(f)
                created_f = []
                ok_f = True
                for step in range(1, k - 1):
                    v1 = fvs[(fan_from + step) % k]
                    v2 = fvs[(fan_from + step + 1) % k]
                    try:
                        nf = bm.faces.new([v_hub, v1, v2])
                        nf.material_index = mi
                        created_f.append(nf)
                    except ValueError:
                        ok_f = False
                        break
                if ok_f and all(len(e.link_faces) == 2 for nf in created_f for e in nf.edges):
                    continue
                for nf in created_f:
                    if nf.is_valid:
                        bm.faces.remove(nf)
                try:
                    f = bm.faces.new(fvs)
                    f.material_index = mi
                except ValueError:
                    continue

        # Case 2: Exact 2D delaunay_2d_cdt on this single face's boundary loop (0 interior verts,
        # handles BOTH convex & non-convex faces cleanly, 0 collinear tris, 0 folded flicker!)
        cdt_f_ok = False
        if fn.length >= 1e-9:
            fn_u = fn.normalized()
            _, u_f, v_f = mpr._plane_basis(fn_u)
            o_f = fvs[0].co
            pts2_f = [Vector(((vt.co - o_f).dot(u_f), (vt.co - o_f).dot(v_f))) for vt in fvs]
            c_e_f = [(i, (i + 1) % k) for i in range(k)]
            for eps_f in (1e-5, 1e-7):
                try:
                    ov_f, _oe_f, of_f, orig_v_f, orig_e_f, _ = delaunay_2d_cdt(pts2_f, c_e_f, [], 0, eps_f, True)
                except Exception:
                    continue
                omap_f = {}
                ok_mf = True
                for oi, ol in enumerate(orig_v_f):
                    if len(ol) == 1:
                        omap_f[oi] = fvs[ol[0]]
                    elif len(ol) > 1:
                        ok_mf = False
                        break
                if not ok_mf or len(omap_f) != k:
                    continue
                ec_f = collections.Counter()
                for oel in orig_e_f:
                    for ei in oel:
                        if ei < k:
                            ec_f[ei] += 1
                if any(ec_f[ei] != 1 for ei in range(k)):
                    continue
                lp2_f = [(p.x, p.y) for p in pts2_f]
                kept_f = []
                for tri in of_f:
                    if len(tri) != 3:
                        continue
                    a, b, c = tri[0], tri[1], tri[2]
                    if a not in omap_f or b not in omap_f or c not in omap_f:
                        continue
                    pa, pb, pc = ov_f[a], ov_f[b], ov_f[c]
                    cr2 = (pb.x - pa.x) * (pc.y - pa.y) - (pb.y - pa.y) * (pc.x - pa.x)
                    if abs(cr2) < 1e-12:
                        continue
                    cx2 = (pa.x + pb.x + pc.x) / 3.0
                    cy2 = (pa.y + pb.y + pc.y) / 3.0
                    if not mpr._pt_in_loops(cx2, cy2, [lp2_f]):
                        continue
                    if cr2 < 0.0:
                        a, b, c = a, c, b
                    kept_f.append((omap_f[a], omap_f[b], omap_f[c]))
                if not kept_f:
                    continue
                bm.faces.remove(f)
                created_f = []
                ok_cf = True
                for va_t, vb_t, vc_t in kept_f:
                    try:
                        nf = bm.faces.new([va_t, vb_t, vc_t])
                        nf.material_index = mi
                        created_f.append(nf)
                    except ValueError:
                        ok_cf = False
                        break
                if ok_cf and all(len(ee.link_faces) == 2 for nf in created_f for ee in nf.edges):
                    cdt_f_ok = True
                    break
                for nf in created_f:
                    if nf.is_valid:
                        bm.faces.remove(nf)
                try:
                    f = bm.faces.new(fvs)
                    f.material_index = mi
                except ValueError:
                    break
        if cdt_f_ok:
            continue
        # Last-resort fallback: Blender ear-clipping triangulate (with NM rollback to poke)
        if f.is_valid:
            res_t = bmesh.ops.triangulate(bm, faces=[f], quad_method="BEAUTY", ngon_method="EAR_CLIP")
            nfs = [nf for nf in res_t.get("faces", []) if nf.is_valid]
            if any(len(ee.link_faces) > 2 for nf in nfs for ee in nf.edges):
                for nf in nfs:
                    if nf.is_valid:
                        bm.faces.remove(nf)
                try:
                    rf = bm.faces.new(fvs)
                    rf.material_index = mi
                    bmesh.ops.poke(bm, faces=[rf])
                except ValueError:
                    pass
    mpr._clean_orphans(bm)
    bm.normal_update()
    return total_bad

def _count_bm_tjunctions(bm, tol=1e-3, t_margin=1e-3):
    """Exact BMesh mirror of verify_zero_error.count_tjunctions for strict TJ monotonicity guards."""
    bm.verts.index_update()
    vcoords = [(float(v.co.x), float(v.co.y), float(v.co.z)) for v in bm.verts]
    if not vcoords or len(bm.edges) == 0:
        return 0
    cell = max(tol * 20.0, 0.05)
    tol2 = tol * tol
    vgrid = collections.defaultdict(list)
    for vi, (x, y, z) in enumerate(vcoords):
        vgrid[(int(math.floor(x / cell)), int(math.floor(y / cell)), int(math.floor(z / cell)))].append(vi)
    hits = 0
    for e in bm.edges:
        if not e.is_valid:
            continue
        a, b = e.verts[0].index, e.verts[1].index
        if a == b:
            continue
        ax, ay, az = vcoords[a]
        bx, by, bz = vcoords[b]
        dx, dy, dz = bx - ax, by - ay, bz - az
        l2 = dx * dx + dy * dy + dz * dz
        if l2 <= tol2:
            continue
        gx0 = int(math.floor((min(ax, bx) - tol) / cell))
        gx1 = int(math.floor((max(ax, bx) + tol) / cell))
        gy0 = int(math.floor((min(ay, by) - tol) / cell))
        gy1 = int(math.floor((max(ay, by) + tol) / cell))
        gz0 = int(math.floor((min(az, bz) - tol) / cell))
        gz1 = int(math.floor((max(az, bz) + tol) / cell))
        if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) * (gz1 - gz0 + 1) > 4096:
            steps = max(2, int(math.sqrt(l2) / (cell * 0.5)) + 1)
            c_iter = set()
            for s in range(steps + 1):
                u = s / steps
                cx_ = int(math.floor((ax + u * dx) / cell))
                cy_ = int(math.floor((ay + u * dy) / cell))
                cz_ = int(math.floor((az + u * dz) / cell))
                for ox_ in (-1, 0, 1):
                    for oy_ in (-1, 0, 1):
                        for oz_ in (-1, 0, 1):
                            c_iter.add((cx_ + ox_, cy_ + oy_, cz_ + oz_))
        else:
            c_iter = (
                (gx, gy, gz)
                for gx in range(gx0, gx1 + 1)
                for gy in range(gy0, gy1 + 1)
                for gz in range(gz0, gz1 + 1)
            )
        checked = set()
        for ck in c_iter:
            for vi in vgrid.get(ck, ()):
                if vi == a or vi == b or vi in checked:
                    continue
                checked.add(vi)
                vx, vy, vz = vcoords[vi]
                rx, ry, rz = vx - ax, vy - ay, vz - az
                t = (rx * dx + ry * dy + rz * dz) / l2
                if t <= t_margin or t >= 1.0 - t_margin:
                    continue
                px, py, pz = ax + t * dx, ay + t * dy, az + t * dz
                if (vx - px) ** 2 + (vy - py) ** 2 + (vz - pz) ** 2 < tol2:
                    if (rx * rx + ry * ry + rz * rz) > tol2 and (
                        (vx - bx) ** 2 + (vy - by) ** 2 + (vz - bz) ** 2
                    ) > tol2:
                        hits += 1
    return hits

def _split_tjunctions_manifold_safe(bm, tol=1.5e-3, t_margin=1e-3, quant_f32=False, max_passes=4):
    """Per-edge manifold-safe conformal T-junction splitter (ZERO dissolve_degenerate!)."""
    total_splits = 0
    for _pass in range(max_passes):
        bm.verts.index_update()
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        cell = 0.25
        tol2 = tol * tol
        vgrid = collections.defaultdict(list)
        vcoords = [(float(v.co.x), float(v.co.y), float(v.co.z)) for v in bm.verts]
        for vi, (x, y, z) in enumerate(vcoords):
            vgrid[(int(math.floor(x / cell)), int(math.floor(y / cell)), int(math.floor(z / cell)))].append(vi)

        edge_splits = []
        for e in list(bm.edges):
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            if any(lf.normal.length < 1e-8 or lf.calc_area() < 1e-7 for lf in e.link_faces):
                continue
            va, vb = e.verts[0], e.verts[1]
            a, b = va.index, vb.index
            ax, ay, az = vcoords[a]
            bx, by, bz = vcoords[b]
            dx, dy, dz = bx - ax, by - ay, bz - az
            l2 = dx * dx + dy * dy + dz * dz
            if l2 <= tol2:
                continue
            gx0 = int(math.floor((min(ax, bx) - tol) / cell))
            gx1 = int(math.floor((max(ax, bx) + tol) / cell))
            gy0 = int(math.floor((min(ay, by) - tol) / cell))
            gy1 = int(math.floor((max(ay, by) + tol) / cell))
            gz0 = int(math.floor((min(az, bz) - tol) / cell))
            gz1 = int(math.floor((max(az, bz) + tol) / cell))
            cands = set()
            if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) * (gz1 - gz0 + 1) <= 512:
                for gx in range(gx0, gx1 + 1):
                    for gy in range(gy0, gy1 + 1):
                        for gz in range(gz0, gz1 + 1):
                            for vi in vgrid.get((gx, gy, gz), ()):
                                cands.add(vi)
            else:
                steps = max(2, int(math.sqrt(l2) / (cell * 0.5)) + 1)
                for s in range(steps + 1):
                    u = s / steps
                    cx = int(math.floor((ax + u * dx) / cell))
                    cy = int(math.floor((ay + u * dy) / cell))
                    cz = int(math.floor((az + u * dz) / cell))
                    for ox_ in (-1, 0, 1):
                        for oy_ in (-1, 0, 1):
                            for oz_ in (-1, 0, 1):
                                for vi in vgrid.get((cx + ox_, cy + oy_, cz + oz_), ()):
                                    cands.add(vi)
            hits = []
            e_face_vids = {v.index for lf in e.link_faces for v in lf.verts}
            for vi in cands:
                if vi in e_face_vids:
                    continue
                vx, vy, vz = vcoords[vi]
                rx, ry, rz = vx - ax, vy - ay, vz - az
                t = (rx * dx + ry * dy + rz * dz) / l2
                if t <= t_margin or t >= 1.0 - t_margin:
                    continue
                px, py, pz = ax + t * dx, ay + t * dy, az + t * dz
                if (vx - px) ** 2 + (vy - py) ** 2 + (vz - pz) ** 2 < tol2:
                    if (rx * rx + ry * ry + rz * rz) > tol2 and (
                        (vx - bx) ** 2 + (vy - by) ** 2 + (vz - bz) ** 2
                    ) > tol2:
                        hits.append((t, Vector((vx, vy, vz))))
            if hits:
                hits.sort(key=lambda x: x[0])
                dedup = []
                for t_val, co in hits:
                    if not dedup or (co - dedup[-1][1]).length > tol:
                        dedup.append((t_val, co))
                edge_splits.append((e, va, dedup))

        if not edge_splits:
            break
        pass_splits = 0
        touched_faces = set()
        for e, va, hits in edge_splits:
            if pass_splits >= 3000:
                break
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            cur_e = e
            cur_va = va
            for _t, target_co in hits:
                if not cur_e.is_valid or len(cur_e.link_faces) != 2:
                    break
                other_v = cur_e.other_vert(cur_va)
                seg = other_v.co - cur_va.co
                l2 = seg.length_squared
                if l2 < 4e-6:
                    break
                if (target_co - cur_va.co).length <= tol or (target_co - other_v.co).length <= tol:
                    continue
                fac = max(1e-4, min(1.0 - 1e-4, (target_co - cur_va.co).dot(seg) / l2))
                proj_co = cur_va.co + seg * fac
                if (proj_co - cur_va.co).length <= tol or (proj_co - other_v.co).length <= tol:
                    continue
                _ne, new_v = bmesh.utils.edge_split(cur_e, cur_va, fac)
                if quant_f32:
                    new_v.co = Vector((_f32(proj_co.x), _f32(proj_co.y), _f32(proj_co.z)))
                else:
                    new_v.co = proj_co
                pass_splits += 1
                for lf in new_v.link_faces:
                    touched_faces.add(lf)
                cur_e = bm.edges.get((new_v, other_v))
                cur_va = new_v
                if cur_e is None:
                    break
        total_splits += pass_splits
        if pass_splits == 0:
            break
        bm.normal_update()
        _triangulate_nonconvex_or_ngon_strict(bm, faces_subset=touched_faces, world_check=quant_f32)
    return total_splits

def _is_needle_sliver_strict(f, max_e_thresh=0.5, q_thresh=0.055):
    area = f.calc_area()
    if area <= 0.0:
        return False
    elens = [e.calc_length() for e in f.edges]
    max_e = max(elens, default=0.0)
    if max_e <= max_e_thresh:
        return False
    perim = sum(elens)
    q = (4.0 * math.pi * area) / (perim * perim) if perim > 1e-9 else 0.0
    return q < q_thresh

def _eliminate_needle_slivers_safe(bm, quant_f32=False, max_len=0.45, max_iters=3, max_total_splits=5000):
    """Manifold-safe edge subdivision on needle slivers (max_e > 0.5 & q < 0.05) down to <= max_len
    in one pass using collinear-safe opposite-corner/centroid fanning (0.0m surface shift, 0 TJ chords)."""
    total_splits = 0
    for _it in range(max_iters):
        if total_splits >= max_total_splits:
            break
        edges_to_split = set()
        for f in bm.faces:
            if not f.is_valid or not _is_needle_sliver_strict(f):
                continue
            for e in f.edges:
                if e.is_valid and len(e.link_faces) == 2 and e.calc_length() > max_len:
                    edges_to_split.add(e)
        if not edges_to_split:
            break
        touched_faces = set()
        pass_sp = 0
        for e in sorted(edges_to_split, key=lambda ee: ee.calc_length(), reverse=True):
            if total_splits + pass_sp >= max_total_splits:
                break
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            L = e.calc_length()
            if L <= max_len:
                continue
            nseg = min(16, max(2, int(math.ceil(L / max_len))))
            va, vb = e.verts[0], e.verts[1]
            pa, pb = va.co.copy(), vb.co.copy()
            cur_e = e
            cur_va = va
            for k in range(1, nseg):
                if not cur_e.is_valid or len(cur_e.link_faces) != 2:
                    break
                other_v = cur_e.other_vert(cur_va)
                target = pa.lerp(pb, k / nseg)
                seg = other_v.co - cur_va.co
                l2 = seg.length_squared
                if l2 < 1e-10:
                    break
                fac = max(1e-4, min(1.0 - 1e-4, (target - cur_va.co).dot(seg) / l2))
                _ne, nv = bmesh.utils.edge_split(cur_e, cur_va, fac)
                if quant_f32:
                    nv.co = Vector((_f32(target.x), _f32(target.y), _f32(target.z)))
                else:
                    nv.co = target
                pass_sp += 1
                for lf in nv.link_faces:
                    touched_faces.add(lf)
                cur_e = bm.edges.get((nv, other_v))
                cur_va = nv
                if cur_e is None:
                    break
        total_splits += pass_sp
        if pass_sp == 0:
            break
        bm.normal_update()
        _triangulate_nonconvex_or_ngon_strict(bm, faces_subset=touched_faces, world_check=quant_f32)
    return total_splits

def _collapse_micro_edges_manifold_safe(bm, min_len=5e-4, quant_f32=True):
    """Batched vertex-disjoint manifold-safe link-condition edge collapse for zero/micro edges (<0.5mm)."""
    collapsed = 0
    for _pass in range(4):
        batch = []
        used_vs = set()
        for e in bm.edges:
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            if e.calc_length() >= min_len:
                continue
            v0, v1 = e.verts[0], e.verts[1]
            if v0 in used_vs or v1 in used_vs:
                continue
            if (not v0.is_manifold) or (not v1.is_manifold):
                continue
            n0 = {ee.other_vert(v0) for ee in v0.link_edges if ee is not e}
            n1 = {ee.other_vert(v1) for ee in v1.link_edges if ee is not e}
            tri_opp = set()
            quad_ok = True
            for lf in e.link_faces:
                if len(lf.verts) == 3:
                    for v in lf.verts:
                        if v is not v0 and v is not v1:
                            tri_opp.add(v)
                elif len(lf.verts) == 4:
                    continue
                else:
                    quad_ok = False
                    break
            if not quad_ok or (n0 & n1) != tri_opp:
                continue
            used_vs.add(v0); used_vs.add(v1)
            batch.append(e)
        if not batch:
            break
        try:
            bmesh.ops.collapse(bm, edges=batch)
            collapsed += len(batch)
        except Exception:
            break
        if quant_f32:
            for v in bm.verts:
                if v.is_valid:
                    v.co = Vector((_f32(v.co.x), _f32(v.co.y), _f32(v.co.z)))
        mpr._clean_orphans(bm)
        bm.normal_update()
    return collapsed

def _collapse_degen_tri_edges_safe(bm, max_len=1.5e-3, quant_f32=True):
    """Per-edge manifold-safe link-condition collapse strictly on micro-edges of degenerate
    triangles (`~_tri_ok_pts`), guarding EVERY collapse locally so open=0 & non_manifold=0."""
    collapsed = 0
    for _pass in range(4):
        cand_edges = []
        seen_e = set()
        for f in bm.faces:
            if not f.is_valid or len(f.verts) != 3:
                continue
            if _tri_ok_pts(f.verts[0].co, f.verts[1].co, f.verts[2].co):
                continue
            e_min = min(f.edges, key=lambda ee: ee.calc_length())
            if e_min.is_valid and e_min not in seen_e and len(e_min.link_faces) == 2 and e_min.calc_length() < max_len:
                seen_e.add(e_min)
                cand_edges.append(e_min)
        if not cand_edges:
            break
        pass_c = 0
        for e in cand_edges:
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            if e.calc_length() >= max_len:
                continue
            v0, v1 = e.verts[0], e.verts[1]
            if (not v0.is_manifold) or (not v1.is_manifold):
                continue
            if any(len(lf.verts) != 3 for lf in e.link_faces):
                continue
            n0 = {ee.other_vert(v0) for ee in v0.link_edges if ee is not e}
            n1 = {ee.other_vert(v1) for ee in v1.link_edges if ee is not e}
            tri_opp = {v for lf in e.link_faces for v in lf.verts if v is not v0 and v is not v1}
            if len(tri_opp) != 2 or (n0 & n1) != tri_opp:
                continue
            # Also ensure collapsing e does not merge two existing faces on opposite sides of tri_opp
            f_pair = set(e.link_faces)
            other_f0 = {lf for lf in v0.link_faces if lf not in f_pair}
            other_f1 = {lf for lf in v1.link_faces if lf not in f_pair}
            if other_f0 & other_f1:
                continue
            keep_co = v0.co.copy() if len(v0.link_edges) >= len(v1.link_edges) else v1.co.copy()
            if quant_f32:
                keep_co = Vector((_f32(keep_co.x), _f32(keep_co.y), _f32(keep_co.z)))
            # Reject collapse if moving either endpoint onto keep_co would flatten ANY surviving
            # incident face into a zero-area/long ribbon chord (prevents 17m TJ ribbon regressions!).
            ribbon_bad = False
            for lf in (other_f0 | other_f1):
                if not lf.is_valid:
                    continue
                pts_after = [keep_co if (vt is v0 or vt is v1) else vt.co for vt in lf.verts]
                if len(pts_after) == 3:
                    a_after = 0.5 * (pts_after[1] - pts_after[0]).cross(pts_after[2] - pts_after[0]).length
                    max_l = max(
                        (pts_after[1] - pts_after[0]).length,
                        (pts_after[2] - pts_after[1]).length,
                        (pts_after[0] - pts_after[2]).length,
                    )
                    if a_after < 1e-6 or (max_l > 0.5 and a_after < 1e-4):
                        ribbon_bad = True
                        break
                elif len(pts_after) == 4:
                    a1 = 0.5 * (pts_after[1] - pts_after[0]).cross(pts_after[2] - pts_after[0]).length
                    a2 = 0.5 * (pts_after[2] - pts_after[0]).cross(pts_after[3] - pts_after[0]).length
                    if a1 < 1e-6 or a2 < 1e-6:
                        ribbon_bad = True
                        break
            if ribbon_bad:
                continue
            try:
                bmesh.ops.collapse(bm, edges=[e])
                if v0.is_valid:
                    v0.co = keep_co
                elif v1.is_valid:
                    v1.co = keep_co
                pass_c += 1
            except Exception:
                continue
        collapsed += pass_c
        if pass_c == 0:
            break
        mpr._clean_orphans(bm)
        bm.normal_update()
    return collapsed

def _flip_degenerate_coplanar_tris(bm):
    """Flip longest edge of any zero-area/obtuse degenerate triangle against a coplanar neighbor triangle."""
    flipped = 0
    for _pass in range(4):
        pass_f = 0
        for f in list(bm.faces):
            if not f.is_valid or len(f.verts) != 3:
                continue
            p0, p1, p2 = f.verts[0].co, f.verts[1].co, f.verts[2].co
            if _tri_ok_pts(p0, p1, p2):
                continue
            f_area = 0.5 * (p1 - p0).cross(p2 - p0).length
            e_max = max(f.edges, key=lambda ee: ee.calc_length())
            if len(e_max.link_faces) != 2:
                continue
            nb = e_max.link_faces[0] if e_max.link_faces[1] is f else e_max.link_faces[1]
            if not nb.is_valid or len(nb.verts) != 3:
                continue
            # Allow zero-area sliver (<1e-6 m^2) to inherit coplanar neighbor's material when flipping
            if nb.material_index != f.material_index and f_area >= 1e-6:
                continue
            if nb.normal.length < 1e-9:
                continue
            va, vb = e_max.verts[0], e_max.verts[1]
            vc = next((v for v in f.verts if v is not va and v is not vb), None)
            vd = next((v for v in nb.verts if v is not va and v is not vb), None)
            if vc is None or vd is None or vc is vd:
                continue
            if bm.edges.get((vc, vd)) is not None:
                continue
            nb_n = nb.normal.normalized()
            if abs((vc.co - vd.co).dot(nb_n)) > 1.5e-3:
                continue
            nb_vs = list(nb.verts)
            ia = nb_vs.index(va)
            if nb_vs[(ia + 1) % 3] is vb:
                t1 = [vd, va, vc]
                t2 = [vd, vc, vb]
            else:
                t1 = [vd, vb, vc]
                t2 = [vd, vc, va]
            if not (_tri_ok_pts(t1[0].co, t1[1].co, t1[2].co) and _tri_ok_pts(t2[0].co, t2[1].co, t2[2].co)):
                continue
            n1 = (t1[1].co - t1[0].co).cross(t1[2].co - t1[0].co)
            n2 = (t2[1].co - t2[0].co).cross(t2[2].co - t2[0].co)
            if n1.dot(nb_n) <= 0.0 or n2.dot(nb_n) <= 0.0:
                continue
            mi = nb.material_index
            saved_f = list(f.verts)
            saved_nb = list(nb.verts)
            bm.faces.remove(f)
            bm.faces.remove(nb)
            try:
                nf1 = bm.faces.new(t1); nf1.material_index = mi
                nf2 = bm.faces.new(t2); nf2.material_index = mi
                if all(len(ee.link_faces) == 2 for nf in (nf1, nf2) for ee in nf.edges):
                    pass_f += 1
                    continue
                bm.faces.remove(nf1); bm.faces.remove(nf2)
            except ValueError:
                pass
            try:
                bm.faces.new(saved_f).material_index = mi
                bm.faces.new(saved_nb).material_index = mi
            except ValueError:
                pass
        flipped += pass_f
        if pass_f == 0:
            break
        mpr._clean_orphans(bm)
        bm.normal_update()
    return flipped

def _greedy_convex_quad_merge_world(bm):
    """World-space strict greedy merge: merges dissolvable coplanar same-mat edges ONLY when resulting
    3..4-gon passes exact world-float32 convexity, non-degenerate fan tris, and non-sliver checks."""
    merged = 0
    for _pass in range(12):
        cands = []
        for e in bm.edges:
            ring = mpr.can_dissolve_coplanar_edge(e)
            if ring is not None:
                cands.append((e.calc_length(), e))
        if not cands:
            break
        cands.sort(key=lambda x: x[0], reverse=True)
        pass_m = 0
        for _l, e in cands:
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            ring = mpr.can_dissolve_coplanar_edge(e)
            if ring is None:
                continue
            # Extra world-float32 fan-tri & strict concavity check for quads
            if len(ring) == 4:
                p0, p1, p2, p3 = ring[0].co, ring[1].co, ring[2].co, ring[3].co
                if not (_tri_ok_pts(p0, p1, p2) and _tri_ok_pts(p0, p2, p3)):
                    continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            mi = f0.material_index
            s0, s1 = list(f0.verts), list(f1.verts)
            bm.faces.remove(f0)
            bm.faces.remove(f1)
            try:
                nf = bm.faces.new(ring)
                nf.material_index = mi
                nf.normal_update()
                if (
                    (len(nf.verts) == 4 and (_is_face_concave_exact(nf) or not _quad_fan_ok(nf)))
                    or _is_needle_sliver_strict(nf)
                    or any(len(ee.link_faces) != 2 for ee in nf.edges)
                ):
                    bm.faces.remove(nf)
                    bm.faces.new(s0).material_index = mi
                    bm.faces.new(s1).material_index = mi
                else:
                    pass_m += 1
            except ValueError:
                try:
                    bm.faces.new(s0).material_index = mi
                    bm.faces.new(s1).material_index = mi
                except ValueError:
                    pass
        merged += pass_m
        if pass_m == 0:
            break
        mpr._clean_orphans(bm)
        bm.normal_update()
    return merged

step2_stats = {
    "seam_regions_remeshed": 0,
    "seam_regions_skipped": 0,
    "seam_skip_pinch": 0,
    "seam_skip_cdt_err": 0,
    "seam_skip_bvert": 0,
    "seam_skip_bedge_lost": 0,
    "seam_skip_rollback": 0,
    "seam_bedge_conformal_splits": 0,
    "boundary_edges_presplit": 0,
    "single_mat_refreshed": 0,
    "planar_cdt_ok": 0,
    "planar_cdt_skip": 0,
    "sliver_crease_splits": 0,
    "sliver_bisect_splits": 0,
    "tj_splits": 0,
    "world_micro_collapses": 0,
    "world_degen_flips": 0,
    "world_concave_splits": 0,
    "greedy_merged": 0,
    "uv_affine_locked": 0,
    "uv_planar_fallback": 0,
}

if enable_step2 and plane_tables:
    # Step 2A: Constrained Material-Seam 2D CDT on every multi-material planar region!
    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    visited = set()
    coplanar_regions = []
    for f in bm.faces:
        if f.index in visited or f.normal.length < 1e-9:
            continue
        ref_n = f.normal.normalized()
        reg = []
        reg_verts = set()
        reg_vhash = collections.defaultdict(list)
        def _v_collides(vt):
            if vt in reg_verts:
                return False
            c = vt.co
            gx, gy, gz = int(round(c.x * 2000)), int(round(c.y * 2000)), int(round(c.z * 2000))
            for ox in (-1, 0, 1):
                for oy in (-1, 0, 1):
                    for oz in (-1, 0, 1):
                        for u in reg_vhash.get((gx + ox, gy + oy, gz + oz), ()):
                            if (u.co - c).length_squared < 4e-8:
                                return True
            return False
        def _add_f_verts(face_x):
            for vt in face_x.verts:
                if vt not in reg_verts:
                    reg_verts.add(vt)
                    c = vt.co
                    reg_vhash[(int(round(c.x * 2000)), int(round(c.y * 2000)), int(round(c.z * 2000)))].append(vt)
        st = [f]
        visited.add(f.index)
        _add_f_verts(f)
        while st:
            cur = st.pop()
            reg.append(cur)
            for e in cur.edges:
                if len(e.link_faces) != 2:
                    continue
                nb = e.link_faces[0] if e.link_faces[1] is cur else e.link_faces[1]
                if nb.index in visited or nb.normal.length < 1e-9:
                    continue
                if nb.normal.normalized().dot(ref_n) > 0.9999:
                    if any(_v_collides(vt) for vt in nb.verts):
                        continue
                    visited.add(nb.index)
                    _add_f_verts(nb)
                    st.append(nb)
        coplanar_regions.append((ref_n, reg))

    def _per_face_seam_fallback(reg_faces, seams_2d, ptable_f, o_pf, u_pf, v_pf_r, flip_s):
        """Manifold-safe per-face constrained seam CDT fallback for any skipped Step 2A region:
        clips seams to each face's 3-4 edges, splits crossed edges conformally, and remeshes that face."""
        def _pr(co):
            d = co - o_pf
            return (d.dot(u_pf), d.dot(v_pf_r))
        remeshed_f = 0
        for f in list(reg_faces):
            if not f.is_valid or len(f.verts) < 3:
                continue
            fvs0 = list(f.verts)
            fp2 = [_pr(vt.co) for vt in fvs0]
            fx0 = min(p[0] for p in fp2) - 0.005; fx1 = max(p[0] for p in fp2) + 0.005
            fy0 = min(p[1] for p in fp2) - 0.005; fy1 = max(p[1] for p in fp2) + 0.005
            local_seams = []
            e_splits = collections.defaultdict(list)
            kf0 = len(fvs0)
            for s0, s1 in seams_2d:
                if max(s0[0], s1[0]) < fx0 or min(s0[0], s1[0]) > fx1 or max(s0[1], s1[1]) < fy0 or min(s0[1], s1[1]) > fy1:
                    continue
                ts = [0.0, 1.0]
                for i in range(kf0):
                    pa, pb = fp2[i], fp2[(i + 1) % kf0]
                    t_i = _seg_seg_intersect_t_ext(s0[0], s0[1], s1[0], s1[1], pa[0], pa[1], pb[0], pb[1], ext=2e-3)
                    if t_i is not None:
                        ts.append(t_i)
                ts.sort()
                uts = []
                for tv in ts:
                    if not uts or tv - uts[-1] > 1e-4:
                        uts.append(tv)
                for ti in range(len(uts) - 1):
                    t0, t1 = uts[ti], uts[ti + 1]
                    q0 = (s0[0] + t0 * (s1[0] - s0[0]), s0[1] + t0 * (s1[1] - s0[1]))
                    q1 = (s0[0] + t1 * (s1[0] - s0[0]), s0[1] + t1 * (s1[1] - s0[1]))
                    if math.hypot(q1[0] - q0[0], q1[1] - q0[1]) < 2e-3:
                        continue
                    qm = (0.5 * (q0[0] + q1[0]), 0.5 * (q0[1] + q1[1]))
                    if not mpr._pt_in_loops(qm[0], qm[1], [fp2]):
                        continue
                    # Reject seams running collinear along face edge
                    if any(_seg_dist_sq_2d(qm[0], qm[1], fp2[i][0], fp2[i][1], fp2[(i + 1) % kf0][0], fp2[(i + 1) % kf0][1])[0] < 4e-6 for i in range(kf0)):
                        continue
                    sn = []
                    for ep in (q0, q1):
                        best_d2 = 9e-6; b_snap = ep; b_sp = None
                        for i in range(kf0):
                            va, vb = fvs0[i], fvs0[(i + 1) % kf0]
                            pa, pb = fp2[i], fp2[(i + 1) % kf0]
                            e_bm = bm.edges.get((va, vb))
                            if e_bm is None:
                                continue
                            d2a = (ep[0] - pa[0]) ** 2 + (ep[1] - pa[1]) ** 2
                            if d2a < best_d2:
                                best_d2 = d2a; b_snap = pa; b_sp = None
                            d2b = (ep[0] - pb[0]) ** 2 + (ep[1] - pb[1]) ** 2
                            if d2b < best_d2:
                                best_d2 = d2b; b_snap = pb; b_sp = None
                            d2e, tc, qx, qy = _seg_dist_sq_2d(ep[0], ep[1], pa[0], pa[1], pb[0], pb[1])
                            if d2e < best_d2 and 1e-3 < tc < 1.0 - 1e-3:
                                if (qx - pa[0]) ** 2 + (qy - pa[1]) ** 2 > 4e-6 and (qx - pb[0]) ** 2 + (qy - pb[1]) ** 2 > 4e-6:
                                    best_d2 = d2e; b_snap = (qx, qy)
                                    t_bm = tc if e_bm.verts[0] is va else (1.0 - tc)
                                    b_sp = (e_bm, t_bm)
                        sn.append(b_snap)
                        if b_sp is not None:
                            e_splits[b_sp[0]].append(b_sp[1])
                    if math.hypot(sn[1][0] - sn[0][0], sn[1][1] - sn[0][1]) > 2e-3:
                        local_seams.append((sn[0], sn[1]))
            if not local_seams:
                # Still refresh material against oriented plane table
                fc = f.calc_center_median()
                x2, y2 = _pr(fc)
                mi_t, _ = _query_raw_mat_and_uv(ptable_f, x2, -y2 if flip_s else y2)
                if 0 <= mi_t < len(bl_mats):
                    f.material_index = mi_t
                continue
            for e_bm, ts_l in e_splits.items():
                if not e_bm.is_valid or len(e_bm.link_faces) != 2:
                    continue
                uts_l = []
                for t in sorted(ts_l):
                    if not uts_l or t - uts_l[-1] > 1e-3:
                        uts_l.append(t)
                va0, vb0 = e_bm.verts[0], e_bm.verts[1]
                p0_3, p1_3 = va0.co.copy(), vb0.co.copy()
                cur_e, cur_va = e_bm, va0
                for t in uts_l:
                    if not cur_e.is_valid:
                        break
                    ov_v = cur_e.other_vert(cur_va)
                    tgt = p0_3.lerp(p1_3, t)
                    seg = ov_v.co - cur_va.co
                    l2 = seg.length_squared
                    if l2 < 1e-10:
                        break
                    fac = (tgt - cur_va.co).dot(seg) / l2
                    if fac <= 1e-3 or fac >= 1.0 - 1e-3:
                        continue
                    _ne, nv = bmesh.utils.edge_split(cur_e, cur_va, fac)
                    nv.co = tgt
                    cur_e = bm.edges.get((nv, ov_v))
                    cur_va = nv
                    if cur_e is None:
                        break
            if not f.is_valid:
                continue
            fvs = list(f.verts)
            kf = len(fvs)
            vc_f = [Vector(_pr(vt.co)) for vt in fvs]
            ce_f = [(i, (i + 1) % kf) for i in range(kf)]
            lp2_f = [(p.x, p.y) for p in vc_f]
            for s0, s1 in local_seams:
                def _fv(px, py):
                    for idx_v, vc in enumerate(vc_f):
                        if (vc.x - px) ** 2 + (vc.y - py) ** 2 < 9e-6:
                            return idx_v
                    vc_f.append(Vector((px, py)))
                    return len(vc_f) - 1
                ia = _fv(s0[0], s0[1]); ib = _fv(s1[0], s1[1])
                if ia != ib:
                    ce_f.append((ia, ib))
            cdt_f = None
            for eps_ff in (5e-5, 1e-6):
                try:
                    ov_f, oe_f, of_f, orig_v_f, orig_e_f, _ = delaunay_2d_cdt(vc_f, ce_f, [], 0, eps_ff, True)
                except Exception:
                    continue
                omap_f = {}
                ok_mf = True
                for oi, ol in enumerate(orig_v_f):
                    bh = [ii for ii in ol if ii < kf]
                    if len(bh) == 1:
                        omap_f[oi] = fvs[bh[0]]
                    elif len(bh) > 1:
                        ok_mf = False; break
                if ok_mf and len(omap_f) == kf:
                    cdt_f = (ov_f, oe_f, of_f, orig_v_f, orig_e_f, omap_f)
                    break
            if cdt_f is None:
                continue
            ov_f, oe_f, of_f, orig_v_f, orig_e_f, omap_f = cdt_f
            fe_out = collections.defaultdict(list)
            for oe_i, oel in enumerate(orig_e_f):
                for ei in oel:
                    if ei < kf:
                        fe_out[ei].append(oe_f[oe_i])
            if any(len(fe_out[ei]) == 0 for ei in range(kf)):
                continue
            bmv_to_oif = {bv: oi for oi, bv in omap_f.items()}
            b_chk = []
            conf_f_ok = True
            for ei in range(kf):
                va_f, vb_f = fvs[ei], fvs[(ei + 1) % kf]
                o_es = fe_out[ei]
                if len(o_es) == 1:
                    b_chk.append((va_f, vb_f))
                    continue
                eb_f = bm.edges.get((va_f, vb_f))
                if eb_f is None or len(eb_f.link_faces) != 2:
                    conf_f_ok = False; break
                oa_e = bmv_to_oif.get(va_f); ob_e = bmv_to_oif.get(vb_f)
                inter_f = set()
                for u_o, v_o in o_es:
                    if u_o != oa_e and u_o != ob_e:
                        inter_f.add(u_o)
                    if v_o != oa_e and v_o != ob_e:
                        inter_f.add(v_o)
                pa2f = _pr(va_f.co); pb2f = _pr(vb_f.co)
                dx2f, dy2f = pb2f[0] - pa2f[0], pb2f[1] - pa2f[1]
                l2f = dx2f * dx2f + dy2f * dy2f
                if l2f < 1e-12:
                    conf_f_ok = False; break
                inter_f_sorted = sorted(
                    inter_f,
                    key=lambda oi: ((ov_f[oi].x - pa2f[0]) * dx2f + (ov_f[oi].y - pa2f[1]) * dy2f) / l2f,
                )
                cur_ef, cur_vaf = eb_f, va_f
                ch_vs = [va_f]
                for oi in inter_f_sorted:
                    if oi in omap_f or not cur_ef.is_valid:
                        conf_f_ok = False; break
                    ov_ff = cur_ef.other_vert(cur_vaf)
                    tgt3f = o_pf + u_pf * ov_f[oi].x + v_pf_r * ov_f[oi].y
                    seg3f = ov_ff.co - cur_vaf.co
                    sl2f = seg3f.length_squared
                    if sl2f < 1e-10:
                        conf_f_ok = False; break
                    fac_f = max(1e-4, min(1.0 - 1e-4, (tgt3f - cur_vaf.co).dot(seg3f) / sl2f))
                    _nef, nvf = bmesh.utils.edge_split(cur_ef, cur_vaf, fac_f)
                    nvf.co = tgt3f
                    omap_f[oi] = nvf
                    bmv_to_oif[nvf] = oi
                    ch_vs.append(nvf)
                    cur_ef = bm.edges.get((nvf, ov_ff))
                    cur_vaf = nvf
                if not conf_f_ok:
                    break
                ch_vs.append(vb_f)
                for ci_f in range(len(ch_vs) - 1):
                    b_chk.append((ch_vs[ci_f], ch_vs[ci_f + 1]))
            if not conf_f_ok or not f.is_valid:
                continue
            kept_f = []
            for tri in of_f:
                if len(tri) != 3:
                    continue
                a, b, c = tri[0], tri[1], tri[2]
                pa, pb, pc = ov_f[a], ov_f[b], ov_f[c]
                cr2 = (pb.x - pa.x) * (pc.y - pa.y) - (pb.y - pa.y) * (pc.x - pa.x)
                if abs(cr2) < 1e-14:
                    continue
                cx2 = (pa.x + pb.x + pc.x) / 3.0; cy2 = (pa.y + pb.y + pc.y) / 3.0
                if not mpr._pt_in_loops(cx2, cy2, [lp2_f]):
                    continue
                if cr2 < 0.0:
                    a, b, c = a, c, b
                mi_t, _ = _query_raw_mat_and_uv(ptable_f, cx2, -cy2 if flip_s else cy2)
                kept_f.append((a, b, c, mi_t))
            if not kept_f:
                continue
            saved_f_vs = list(f.verts); saved_m = f.material_index
            bm.faces.remove(f)
            new_vs = {}; cr_fs = []; fl_f = False
            for a, b, c, mi_t in kept_f:
                tvs = []
                for oi in (a, b, c):
                    bv = omap_f.get(oi)
                    if bv is None:
                        bv = new_vs.get(oi)
                        if bv is None:
                            p2o = ov_f[oi]
                            bv = bm.verts.new(o_pf + u_pf * p2o.x + v_pf_r * p2o.y)
                            new_vs[oi] = bv
                    tvs.append(bv)
                if len(set(tvs)) < 3:
                    fl_f = True; break
                try:
                    nf = bm.faces.new(tvs)
                    nf.material_index = mi_t if 0 <= mi_t < len(bl_mats) else 0
                    cr_fs.append(nf)
                except ValueError:
                    fl_f = True; break
            if fl_f or any(bm.edges.get(bp) is None or len(bm.edges.get(bp).link_faces) != 2 for bp in b_chk) or any(len(ee.link_faces) != 2 for cf in cr_fs for ee in cf.edges):
                for cf in cr_fs:
                    if cf.is_valid:
                        bm.faces.remove(cf)
                for nv in new_vs.values():
                    if nv.is_valid:
                        bm.verts.remove(nv)
                try:
                    bm.faces.new(saved_f_vs).material_index = saved_m
                except ValueError:
                    pass
            else:
                remeshed_f += 1
        return remeshed_f

    for ref_n, reg in coplanar_regions:
        reg = [f for f in reg if f.is_valid]
        if not reg:
            continue
        ptable = _lookup_plane_table(ref_n, reg[0].verts[0].co)
        if ptable is None:
            continue

        o_p = Vector(ptable["o"])
        u_p = Vector(ptable["u"])
        v_p = Vector(ptable["v"])
        n_p = Vector(ptable["n"])
        flip_uv_sign = n_p.dot(ref_n) < 0.0
        v_p_r = (-v_p) if flip_uv_sign else v_p

        def _proj(co: Vector):
            d = co - o_p
            return (d.dot(u_p), d.dot(v_p_r))

        def _to_ptable_xy(x2, y2):
            return (x2, -y2 if flip_uv_sign else y2)

        def _from_ptable_xy(px, py):
            return (px, -py if flip_uv_sign else py)

        if not ptable["seams"]:
            # Single-material plane: still ensure face materials match exact raw source plane material
            for f in reg:
                if not f.is_valid:
                    continue
                fc = f.calc_center_median()
                x2, y2 = _proj(fc)
                px_t, py_t = _to_ptable_xy(x2, y2)
                mi_t, _aff_t = _query_raw_mat_and_uv(ptable, px_t, py_t)
                if 0 <= mi_t < len(bl_mats) and f.material_index != mi_t:
                    f.material_index = mi_t
                    step2_stats["single_mat_refreshed"] += 1
            continue

        # Collect directed boundary edges of region (handles pinch vertices natively!)
        reg_set = set(reg)
        b_edges = []
        for f in reg:
            fvs = list(f.verts)
            k = len(fvs)
            for i in range(k):
                va, vb = fvs[i], fvs[(i + 1) % k]
                e = bm.edges.get((va, vb))
                if e is not None and any(nf not in reg_set for nf in e.link_faces):
                    b_edges.append((va, vb, e))
        if not b_edges:
            continue

        b_segs_raw = [(_proj(va.co), _proj(vb.co), va, vb, e) for va, vb, e in b_edges]
        xmin = min(min(pa[0], pb[0]) for pa, pb, _, _, _ in b_segs_raw) - 0.01
        xmax = max(max(pa[0], pb[0]) for pa, pb, _, _, _ in b_segs_raw) + 0.01
        ymin = min(min(pa[1], pb[1]) for pa, pb, _, _, _ in b_segs_raw) - 0.01
        ymax = max(max(pa[1], pb[1]) for pa, pb, _, _, _ in b_segs_raw) + 0.01

        cand_seams = []
        for sx0, sy0, sx1, sy1 in ptable["seams"]:
            a0 = _from_ptable_xy(sx0, sy0)
            a1 = _from_ptable_xy(sx1, sy1)
            if max(a0[0], a1[0]) < xmin or min(a0[0], a1[0]) > xmax:
                continue
            if max(a0[1], a1[1]) < ymin or min(a0[1], a1[1]) > ymax:
                continue
            cand_seams.append((a0, a1))
        if not cand_seams:
            continue

        # Build Y-binned point-in-region test AND 1m spatial grid over boundary segments
        y_bin_h = 0.5
        y_bins = collections.defaultdict(list)
        b_cell = 1.0
        b_grid = collections.defaultdict(list)
        for bi_idx, (pa, pb, _va, _vb, _e) in enumerate(b_segs_raw):
            b0 = int(math.floor(min(pa[1], pb[1]) / y_bin_h))
            b1 = int(math.floor(max(pa[1], pb[1]) / y_bin_h))
            for b_i in range(b0, b1 + 1):
                y_bins[b_i].append((pa[0], pa[1], pb[0], pb[1]))
            gx0 = int(math.floor((min(pa[0], pb[0]) - 0.01) / b_cell))
            gx1 = int(math.floor((max(pa[0], pb[0]) + 0.01) / b_cell))
            gy0 = int(math.floor((min(pa[1], pb[1]) - 0.01) / b_cell))
            gy1 = int(math.floor((max(pa[1], pb[1]) + 0.01) / b_cell))
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    b_grid[(gx, gy)].append(bi_idx)

        def _fast_pt_in_region(px, py):
            inside = False
            for x1, y1, x2, y2 in y_bins.get(int(math.floor(py / y_bin_h)), ()):
                if (y1 > py) != (y2 > py):
                    if px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
                        inside = not inside
            return inside

        def _near_b_indices(x0, y0, x1, y1, pad=0.01):
            gx0 = int(math.floor((min(x0, x1) - pad) / b_cell))
            gx1 = int(math.floor((max(x0, x1) + pad) / b_cell))
            gy0 = int(math.floor((min(y0, y1) - pad) / b_cell))
            gy1 = int(math.floor((max(y0, y1) + pad) / b_cell))
            seen_bi = set()
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    for bi_i in b_grid.get((gx, gy), ()):
                        if bi_i not in seen_bi:
                            seen_bi.add(bi_i)
                            yield bi_i

        # Clip every candidate seam strictly to the region interior & snap endpoints onto boundary edges/verts!
        edge_splits_map = collections.defaultdict(list)
        clipped_seams = []
        for s0, s1 in cand_seams:
            ts = [0.0, 1.0]
            near_bis = list(_near_b_indices(s0[0], s0[1], s1[0], s1[1], pad=0.01))
            for bi_i in near_bis:
                pa, pb, _va, _vb, _e = b_segs_raw[bi_i]
                t_int = _seg_seg_intersect_t_ext(s0[0], s0[1], s1[0], s1[1], pa[0], pa[1], pb[0], pb[1], ext=3e-3)
                if t_int is not None:
                    ts.append(t_int)
            ts.sort()
            uniq_ts = []
            for tv in ts:
                if not uniq_ts or tv - uniq_ts[-1] > 1e-4:
                    uniq_ts.append(tv)
            for ti in range(len(uniq_ts) - 1):
                t0, t1 = uniq_ts[ti], uniq_ts[ti + 1]
                p0x = s0[0] + t0 * (s1[0] - s0[0]); p0y = s0[1] + t0 * (s1[1] - s0[1])
                p1x = s0[0] + t1 * (s1[0] - s0[0]); p1y = s0[1] + t1 * (s1[1] - s0[1])
                if math.hypot(p1x - p0x, p1y - p0y) < 3e-3:
                    continue
                pmx, pmy = 0.5 * (p0x + p1x), 0.5 * (p0y + p1y)
                if not _fast_pt_in_region(pmx, pmy):
                    continue
                # Reject sub-segments running collinearly along a boundary edge (< 2mm from boundary)
                min_d2_m = 1e30
                for bi_i in _near_b_indices(pmx, pmy, pmx, pmy, pad=0.01):
                    pa, pb, _, _, _ = b_segs_raw[bi_i]
                    d2_m, _, _, _ = _seg_dist_sq_2d(pmx, pmy, pa[0], pa[1], pb[0], pb[1])
                    if d2_m < min_d2_m:
                        min_d2_m = d2_m
                if min_d2_m < 4e-6:
                    continue
                # Snap endpoints to boundary verts/edges within 3mm and schedule exact edge_split!
                snapped = []
                for epx, epy in ((p0x, p0y), (p1x, p1y)):
                    best_d2 = 9e-6  # (3mm)^2
                    best_snap = None
                    best_split = None
                    for bi_i in _near_b_indices(epx, epy, epx, epy, pad=0.01):
                        pa, pb, va, vb, e_bm = b_segs_raw[bi_i]
                        # Check exact endpoints first
                        d2a = (epx - pa[0]) ** 2 + (epy - pa[1]) ** 2
                        if d2a < best_d2:
                            best_d2 = d2a; best_snap = pa; best_split = None
                        d2b = (epx - pb[0]) ** 2 + (epy - pb[1]) ** 2
                        if d2b < best_d2:
                            best_d2 = d2b; best_snap = pb; best_split = None
                        d2e, tc, qx, qy = _seg_dist_sq_2d(epx, epy, pa[0], pa[1], pb[0], pb[1])
                        if d2e < best_d2 and 1e-3 < tc < 1.0 - 1e-3:
                            # Make sure snapped point is > 2mm from both endpoints of e_bm
                            if (qx - pa[0]) ** 2 + (qy - pa[1]) ** 2 > 4e-6 and (qx - pb[0]) ** 2 + (qy - pb[1]) ** 2 > 4e-6:
                                best_d2 = d2e
                                best_snap = (qx, qy)
                                # Convert tc (along va -> vb) into parameter along e_bm.verts[0] -> e_bm.verts[1]
                                t_bm = tc if e_bm.verts[0] is va else (1.0 - tc)
                                best_split = (e_bm, t_bm)
                    if best_snap is not None:
                        snapped.append(best_snap)
                        if best_split is not None:
                            edge_splits_map[best_split[0]].append(best_split[1])
                    else:
                        snapped.append((epx, epy))
                if math.hypot(snapped[1][0] - snapped[0][0], snapped[1][1] - snapped[0][1]) > 3e-3:
                    clipped_seams.append((snapped[0], snapped[1]))

        if not clipped_seams:
            # No interior seam splits this region; still sync face materials with raw plane table
            for f in reg:
                if not f.is_valid:
                    continue
                fc = f.calc_center_median()
                x2, y2 = _proj(fc)
                px_t, py_t = _to_ptable_xy(x2, y2)
                mi_t, _aff_t = _query_raw_mat_and_uv(ptable, px_t, py_t)
                if 0 <= mi_t < len(bl_mats) and f.material_index != mi_t:
                    f.material_index = mi_t
                    step2_stats["single_mat_refreshed"] += 1
            continue

        # Execute exact boundary pre-splits on live BMesh (preserves manifold valence on both sides!)
        for e, ts in edge_splits_map.items():
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            ts_sorted = sorted(ts)
            uniq_ts = []
            for t in ts_sorted:
                if not uniq_ts or t - uniq_ts[-1] > 1e-3:
                    uniq_ts.append(t)
            va0, vb0 = e.verts[0], e.verts[1]
            p0_3, p1_3 = va0.co.copy(), vb0.co.copy()
            cur_e = e
            cur_va = va0
            for t in uniq_ts:
                if not cur_e.is_valid:
                    break
                other_v = cur_e.other_vert(cur_va)
                target = p0_3.lerp(p1_3, t)
                seg = other_v.co - cur_va.co
                l2 = seg.length_squared
                if l2 < 1e-10:
                    break
                fac = (target - cur_va.co).dot(seg) / l2
                if fac <= 1e-3 or fac >= 1.0 - 1e-3:
                    continue
                _ne, nv = bmesh.utils.edge_split(cur_e, cur_va, fac)
                nv.co = target
                step2_stats["boundary_edges_presplit"] += 1
                cur_e = bm.edges.get((nv, other_v))
                cur_va = nv
                if cur_e is None:
                    break

        # Refresh region faces & directed boundary edges after pre-splits (supports pinch verts!)
        reg = [f for f in reg if f.is_valid]
        reg_set = set(reg)
        b_dir = []
        for f in reg:
            fvs = list(f.verts)
            k = len(fvs)
            for i in range(k):
                va, vb = fvs[i], fvs[(i + 1) % k]
                e = bm.edges.get((va, vb))
                if e is not None and any(nf not in reg_set for nf in e.link_faces):
                    b_dir.append((va, vb))
        out_cnt = collections.Counter()
        in_cnt = collections.Counter()
        for va, vb in b_dir:
            out_cnt[va] += 1
            in_cnt[vb] += 1
        if not b_dir or any(out_cnt[v] != in_cnt[v] for v in set(out_cnt) | set(in_cnt)):
            if _per_face_seam_fallback(reg, clipped_seams, ptable, o_p, u_p, v_p_r, flip_uv_sign) > 0:
                step2_stats["seam_regions_remeshed"] += 1
            else:
                step2_stats["seam_regions_skipped"] += 1
                step2_stats["seam_skip_pinch"] += 1
            continue

        # Build unique boundary vertex table + boundary constraint edges (pinch-vertex safe!)
        b_v_list = []
        bv_to_idx = {}
        v_coords = []
        c_edges = []
        b_edge_set = set()
        for va, vb in b_dir:
            for bv in (va, vb):
                if bv not in bv_to_idx:
                    bv_to_idx[bv] = len(b_v_list)
                    b_v_list.append(bv)
                    v_coords.append(Vector(_proj(bv.co)))
            ui, vi = bv_to_idx[va], bv_to_idx[vb]
            c_edges.append((ui, vi))
            b_edge_set.add((min(ui, vi), max(ui, vi)))
        n_b = len(b_v_list)
        n_b_edges = len(b_dir)

        # Rebuild Y-bins on refreshed boundary edges
        y_bins = collections.defaultdict(list)
        for ui, vi in c_edges:
            x1, y1 = v_coords[ui].x, v_coords[ui].y
            x2, y2 = v_coords[vi].x, v_coords[vi].y
            b0 = int(math.floor(min(y1, y2) / y_bin_h))
            b1 = int(math.floor(max(y1, y2) / y_bin_h))
            for b_i in range(b0, b1 + 1):
                y_bins[b_i].append((x1, y1, x2, y2))

        def _fast_pt_in_loops(px, py):
            inside = False
            for x1, y1, x2, y2 in y_bins.get(int(math.floor(py / y_bin_h)), ()):
                if (y1 > py) != (y2 > py):
                    if px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
                        inside = not inside
            return inside

        # Vertex spatial hash (snap to boundary verts within 3mm first, else dedup interior within 1.5mm)
        v_hash = collections.defaultdict(list)
        for idx_v, vc in enumerate(v_coords):
            v_hash[(int(round(vc.x * 333)), int(round(vc.y * 333)))].append(idx_v)

        def _find_or_add_v(px, py):
            kx = int(round(px * 333)); ky = int(round(py * 333))
            best_b = None; best_b_d2 = 9e-6  # 3mm snap to existing boundary vert
            best_i = None; best_i_d2 = 2.25e-6  # 1.5mm dedup for interior vert
            for ox in (-1, 0, 1):
                for oy in (-1, 0, 1):
                    for idx_v in v_hash.get((kx + ox, ky + oy), ()):
                        vc = v_coords[idx_v]
                        d2 = (vc.x - px) ** 2 + (vc.y - py) ** 2
                        if idx_v < n_b:
                            if d2 < best_b_d2:
                                best_b_d2 = d2; best_b = idx_v
                        else:
                            if d2 < best_i_d2:
                                best_i_d2 = d2; best_i = idx_v
            if best_b is not None:
                return best_b
            if best_i is not None:
                return best_i
            idx_new = len(v_coords)
            v_coords.append(Vector((px, py)))
            v_hash[(kx, ky)].append(idx_new)
            return idx_new

        n_seam_added = 0
        seen_c_edges = set(b_edge_set)
        for s0, s1 in clipped_seams:
            ia = _find_or_add_v(s0[0], s0[1])
            ib = _find_or_add_v(s1[0], s1[1])
            if ia == ib:
                continue
            ek = (min(ia, ib), max(ia, ib))
            if ek in seen_c_edges:
                continue
            seen_c_edges.add(ek)
            c_edges.append((ia, ib))
            n_seam_added += 1
        if n_seam_added == 0:
            continue

        # Run 2D CDT (try 5e-5 first; retry 1e-6 if two close boundary verts merged)
        cdt_res = None
        for eps_cdt in (5e-5, 1e-6):
            try:
                ov, oe, of, orig_v, orig_e, _orig_f = delaunay_2d_cdt(v_coords, c_edges, [], 0, eps_cdt, True)
            except Exception:
                continue
            out_to_bmv = {}
            ok_map = True
            for oi, olist in enumerate(orig_v):
                b_hits = [idx_in for idx_in in olist if idx_in < n_b]
                if len(b_hits) == 1:
                    out_to_bmv[oi] = b_v_list[b_hits[0]]
                elif len(b_hits) > 1:
                    ok_map = False
                    break
            if ok_map and len(out_to_bmv) == n_b:
                cdt_res = (ov, oe, of, orig_v, orig_e, out_to_bmv)
                break
        if cdt_res is None:
            if _per_face_seam_fallback(reg, clipped_seams, ptable, o_p, u_p, v_p_r, flip_uv_sign) > 0:
                step2_stats["seam_regions_remeshed"] += 1
            else:
                step2_stats["seam_regions_skipped"] += 1
                step2_stats["seam_skip_bvert"] += 1
            continue
        ov, oe, of, orig_v, orig_e, out_to_bmv = cdt_res

        # Check boundary edge multiplicity in CDT output:
        #   - 0 -> boundary edge lost (skip safely)
        #   - >1 -> CONFORMALLY split the live BMesh boundary edge at CDT's intermediate verts!
        b_edge_out_edges = collections.defaultdict(list)
        for oe_i, oel in enumerate(orig_e):
            for e_in in oel:
                if e_in < n_b_edges:
                    b_edge_out_edges[e_in].append(oe[oe_i])
        if any(len(b_edge_out_edges[ei]) == 0 for ei in range(n_b_edges)):
            if _per_face_seam_fallback(reg, clipped_seams, ptable, o_p, u_p, v_p_r, flip_uv_sign) > 0:
                step2_stats["seam_regions_remeshed"] += 1
            else:
                step2_stats["seam_regions_skipped"] += 1
                step2_stats["seam_skip_bedge_lost"] += 1
            continue

        # Map each boundary BMVert -> its CDT output vertex index
        bmv_to_oi = {bv: oi for oi, bv in out_to_bmv.items()}
        b_pairs_check = []
        conformal_ok = True
        for ei in range(n_b_edges):
            va, vb = b_dir[ei]
            o_edges_ei = b_edge_out_edges[ei]
            if len(o_edges_ei) == 1:
                b_pairs_check.append((va, vb))
                continue
            # CDT subdivided boundary edge (va, vb) -> conformally split live BMesh edge!
            eb = bm.edges.get((va, vb))
            if eb is None or len(eb.link_faces) != 2:
                conformal_ok = False
                break
            oa_end = bmv_to_oi.get(va)
            ob_end = bmv_to_oi.get(vb)
            inter_ois = set()
            for u_o, v_o in o_edges_ei:
                if u_o != oa_end and u_o != ob_end:
                    inter_ois.add(u_o)
                if v_o != oa_end and v_o != ob_end:
                    inter_ois.add(v_o)
            pa2 = _proj(va.co); pb2 = _proj(vb.co)
            dx2, dy2 = pb2[0] - pa2[0], pb2[1] - pa2[1]
            l2_2 = dx2 * dx2 + dy2 * dy2
            if l2_2 < 1e-12:
                conformal_ok = False
                break
            inter_sorted = sorted(
                inter_ois,
                key=lambda oi: ((ov[oi].x - pa2[0]) * dx2 + (ov[oi].y - pa2[1]) * dy2) / l2_2,
            )
            cur_e = eb
            cur_va = va
            chain_vs = [va]
            for oi in inter_sorted:
                if oi in out_to_bmv:
                    # Already mapped to an existing boundary vert -> cannot split cleanly
                    conformal_ok = False
                    break
                if not cur_e.is_valid:
                    conformal_ok = False
                    break
                other_v = cur_e.other_vert(cur_va)
                target3 = o_p + u_p * ov[oi].x + v_p_r * ov[oi].y
                seg3 = other_v.co - cur_va.co
                sl2 = seg3.length_squared
                if sl2 < 1e-10:
                    conformal_ok = False
                    break
                fac = max(1e-4, min(1.0 - 1e-4, (target3 - cur_va.co).dot(seg3) / sl2))
                _ne, nv = bmesh.utils.edge_split(cur_e, cur_va, fac)
                nv.co = target3
                out_to_bmv[oi] = nv
                bmv_to_oi[nv] = oi
                chain_vs.append(nv)
                step2_stats["seam_bedge_conformal_splits"] += 1
                cur_e = bm.edges.get((nv, other_v))
                cur_va = nv
            if not conformal_ok:
                break
            chain_vs.append(vb)
            for ci in range(len(chain_vs) - 1):
                b_pairs_check.append((chain_vs[ci], chain_vs[ci + 1]))

        if not conformal_ok:
            if _per_face_seam_fallback(reg, clipped_seams, ptable, o_p, u_p, v_p_r, flip_uv_sign) > 0:
                step2_stats["seam_regions_remeshed"] += 1
            else:
                step2_stats["seam_regions_skipped"] += 1
                step2_stats["seam_skip_bedge_lost"] += 1
            continue

        # Refresh region faces after any conformal boundary splits
        reg = [f for f in reg if f.is_valid]

        # Filter kept interior triangles (keep all > 1e-14 so zero boundary holes!)
        kept_tris = []
        for tri in of:
            if len(tri) != 3:
                continue
            a, b, c = tri[0], tri[1], tri[2]
            pa, pb, pc = ov[a], ov[b], ov[c]
            cx2 = (pa.x + pb.x + pc.x) / 3.0
            cy2 = (pa.y + pb.y + pc.y) / 3.0
            if not _fast_pt_in_loops(cx2, cy2):
                continue
            cr2 = (pb.x - pa.x) * (pc.y - pa.y) - (pb.y - pa.y) * (pc.x - pa.x)
            if abs(cr2) < 1e-14:
                continue
            if cr2 < 0.0:
                a, b, c = a, c, b
            px_t, py_t = _to_ptable_xy(cx2, cy2)
            mi_t, _aff_t = _query_raw_mat_and_uv(ptable, px_t, py_t)
            kept_tris.append((a, b, c, mi_t))
        if not kept_tris:
            step2_stats["seam_regions_skipped"] += 1
            step2_stats["seam_skip_rollback"] += 1
            continue

        # Atomic region replacement with full rollback on ANY open or non-manifold edge
        saved = [(list(f.verts), f.material_index) for f in reg]
        for f in reg:
            if f.is_valid:
                bm.faces.remove(f)
        new_bmvs = {}
        created = []
        failed = False
        for a, b, c, mi_t in kept_tris:
            fvs = []
            for oi in (a, b, c):
                bv = out_to_bmv.get(oi)
                if bv is None:
                    bv = new_bmvs.get(oi)
                    if bv is None:
                        p2o = ov[oi]
                        bv = bm.verts.new(o_p + u_p * p2o.x + v_p_r * p2o.y)
                        new_bmvs[oi] = bv
                fvs.append(bv)
            if len(set(fvs)) < 3:
                failed = True
                break
            try:
                nf = bm.faces.new(fvs)
                nf.material_index = mi_t if 0 <= mi_t < len(bl_mats) else 0
                created.append(nf)
            except ValueError:
                failed = True
                break
        b_ok = True
        if not failed:
            for va, vb in b_pairs_check:
                eb = bm.edges.get((va, vb))
                if eb is None or len(eb.link_faces) != 2:
                    b_ok = False
                    break
        if failed or not b_ok or any(len(e.link_faces) != 2 for cf in created for e in cf.edges):
            for cf in created:
                if cf.is_valid:
                    bm.faces.remove(cf)
            for nv in new_bmvs.values():
                if nv.is_valid:
                    bm.verts.remove(nv)
            restored_reg = []
            for svs, sm in saved:
                try:
                    rf = bm.faces.new(svs)
                    rf.material_index = sm
                    restored_reg.append(rf)
                except ValueError:
                    pass
            if _per_face_seam_fallback(restored_reg, clipped_seams, ptable, o_p, u_p, v_p_r, flip_uv_sign) > 0:
                step2_stats["seam_regions_remeshed"] += 1
            else:
                step2_stats["seam_regions_skipped"] += 1
                step2_stats["seam_skip_rollback"] += 1
        else:
            step2_stats["seam_regions_remeshed"] += 1

    mpr._clean_orphans(bm)
    bm.normal_update()
    _plog(f"done 2A: faces={len(bm.faces)} verts={len(bm.verts)} stats={step2_stats}")

    # Step 2B-1: Per-same-material-region 2D CDT + initial quad merge
    _t0 = time.perf_counter()
    def _is_strict_quad(p0, p1, p2, p3):
        return mpr._is_convex_2d([p0, p1, p2, p3])

    ok0, skip0 = mpr._remesh_planar_regions(bm, _is_strict_quad, max_steiner_passes=1)
    step2_stats["planar_cdt_ok"] += ok0
    step2_stats["planar_cdt_skip"] += skip0
    _triangulate_nonconvex_or_ngon_strict(bm)
    step2_stats["greedy_merged"] += mpr.greedy_convex_quad_merge(bm)
    step2_stats["t_2b_remesh_s"] = round(time.perf_counter() - _t0, 2)
    _plog(f"done 2B-1: faces={len(bm.faces)} ok={ok0} skip={skip0}")

    # Step 2B-2: Per-edge manifold-safe conformal T-junction splitter (2D CDT face triangulator -> 0 flicker!)
    _t1 = time.perf_counter()
    step2_stats["tj_splits"] += _split_tjunctions_manifold_safe(bm, tol=1.02e-3, t_margin=1e-3, quant_f32=False, max_passes=2)
    step2_stats["greedy_merged"] += mpr.greedy_convex_quad_merge(bm)
    step2_stats["t_2b_tj_s"] = round(time.perf_counter() - _t1, 2)
    _plog(f"done 2B-2 tj: faces={len(bm.faces)} tj={step2_stats['tj_splits']} health={_bm_health(bm)}")

    # Step 2B-3: Steiner-point sliver cleanup ONLY on compact sliver regions (<= 120 faces -> 0 boundary TJs!)
    _t2 = time.perf_counter()
    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    sl_vis = set()
    compact_sliv_seeds = set()
    for sf in bm.faces:
        if not sf.is_valid or sf.index in sl_vis or not _is_needle_sliver_strict(sf) or sf.normal.length < 1e-9:
            continue
        rn = sf.normal.normalized()
        rm = sf.material_index
        comp_s = []
        stk = [sf]
        sl_vis.add(sf.index)
        while stk:
            cur = stk.pop()
            comp_s.append(cur)
            for ee in cur.edges:
                if len(ee.link_faces) != 2:
                    continue
                nb = ee.link_faces[0] if ee.link_faces[1] is cur else ee.link_faces[1]
                if nb.index in sl_vis or nb.normal.length < 1e-9:
                    continue
                if nb.material_index == rm and nb.normal.normalized().dot(rn) > 0.9999:
                    sl_vis.add(nb.index)
                    stk.append(nb)
        if len(comp_s) <= 120:
            compact_sliv_seeds.update(comp_s)
    if compact_sliv_seeds:
        ok_s, skip_s = mpr._remesh_planar_regions(bm, _is_strict_quad, seed_faces=compact_sliv_seeds, max_steiner_passes=4)
        step2_stats["planar_cdt_ok"] += ok_s
        step2_stats["planar_cdt_skip"] += skip_s
    step2_stats["t_2b_sliver_s"] = round(time.perf_counter() - _t2, 2)
    _plog(f"done 2B-3 steiner: faces={len(bm.faces)} compact_seeds={len(compact_sliv_seeds)} health={_bm_health(bm)}")

    mpr._purge_nested_void_shells(bm)
    _triangulate_nonconvex_or_ngon_strict(bm)
    step2_stats["greedy_merged"] += mpr.greedy_convex_quad_merge(bm)
    mpr._clean_orphans(bm)
    bm.normal_update()
    mpr._ensure_outward_shells(bm)
    _plog(f"done 2B-4: faces={len(bm.faces)} health={_bm_health(bm)}")

# Step 2D: Translate to exact IEEE-754 float32 WORLD coords & zero-out world-space topology defects!
_t3 = time.perf_counter()
for v in bm.verts:
    v.co = Vector((_f32(v.co.x + center_vec.x), _f32(v.co.y + center_vec.y), _f32(v.co.z + center_vec.z)))
bm.normal_update()

if enable_step2:
    # 1. Strict TJ-monotonic per-edge micro-collapse + guarded dissolve_degenerate
    # NEVER allows cracks_or_tjunctions to increase above pre-collapse baseline!
    tj_2d0 = _count_bm_tjunctions(bm, tol=1e-3, t_margin=1e-3)
    step2_stats["tj_before_2d"] = tj_2d0
    if _bm_health(bm) == (0, 0, 0):
        bm_mc = bm.copy()
        n_mc = _collapse_degen_tri_edges_safe(bm_mc, max_len=1.5e-3, quant_f32=True)
        tj_mc = _count_bm_tjunctions(bm_mc, tol=1e-3, t_margin=1e-3) if n_mc > 0 else tj_2d0
        if n_mc > 0 and _bm_health(bm_mc) == (0, 0, 0) and tj_mc <= tj_2d0:
            step2_stats["world_micro_collapses"] += n_mc
            bm.free()
            bm = bm_mc
            tj_2d0 = tj_mc
        else:
            bm_mc.free()
    if _bm_health(bm) == (0, 0, 0):
        bm_try = bm.copy()
        bmesh.ops.dissolve_degenerate(bm_try, dist=1e-4, edges=list(bm_try.edges))
        mpr._clean_orphans(bm_try)
        _triangulate_nonconvex_or_ngon_strict(bm_try, world_check=True)
        bm_try.normal_update()
        tj_dd = _count_bm_tjunctions(bm_try, tol=1e-3, t_margin=1e-3)
        if _bm_health(bm_try) == (0, 0, 0) and tj_dd <= tj_2d0:
            step2_stats["world_micro_collapses"] += max(0, len(bm.verts) - len(bm_try.verts))
            bm.free()
            bm = bm_try
            tj_2d0 = tj_dd
        else:
            bm_try.free()
    _plog(f"done 2D-1 micro_collapses={step2_stats['world_micro_collapses']} tj={tj_2d0} health={_bm_health(bm)}")
    # 2. Split any quad failing exact world-float32 convexity or fan-tri non-degeneracy
    step2_stats["world_concave_splits"] += _triangulate_nonconvex_or_ngon_strict(bm, world_check=True)
    # 3. Flip longest edge of degenerate obtuse triangles across coplanar neighbors (TJ-monotonic!)
    if _bm_health(bm) == (0, 0, 0):
        tj_pre_fl = _count_bm_tjunctions(bm, tol=1e-3, t_margin=1e-3)
        bm_fl = bm.copy()
        n_fl = _flip_degenerate_coplanar_tris(bm_fl)
        tj_fl = _count_bm_tjunctions(bm_fl, tol=1e-3, t_margin=1e-3) if n_fl > 0 else tj_pre_fl
        if n_fl > 0 and _bm_health(bm_fl) == (0, 0, 0) and tj_fl <= tj_pre_fl:
            step2_stats["world_degen_flips"] += n_fl
            bm.free()
            bm = bm_fl
        else:
            bm_fl.free()
    _plog(f"done 2D-2/3 concave={step2_stats['world_concave_splits']} flips={step2_stats['world_degen_flips']} health={_bm_health(bm)}")
    # 4. World-space conformal T-junction check (3 passes, TJ-monotonic!) + strict greedy merge
    tj_pre_sp = _count_bm_tjunctions(bm, tol=1e-3, t_margin=1e-3)
    bm_sp = bm.copy()
    n_sp = _split_tjunctions_manifold_safe(bm_sp, tol=1.02e-3, t_margin=1e-3, quant_f32=True, max_passes=3)
    tj_sp = _count_bm_tjunctions(bm_sp, tol=1e-3, t_margin=1e-3) if n_sp > 0 else tj_pre_sp
    if n_sp > 0 and _bm_health(bm_sp) == (0, 0, 0) and tj_sp <= tj_pre_sp:
        step2_stats["tj_splits"] += n_sp
        bm.free()
        bm = bm_sp
    else:
        bm_sp.free()
    _plog(f"done 2D-4a world tj_splits={step2_stats['tj_splits']} tj_after={_count_bm_tjunctions(bm, tol=1e-3, t_margin=1e-3)} faces={len(bm.faces)} health={_bm_health(bm)}")
    step2_stats["world_concave_splits"] += _triangulate_nonconvex_or_ngon_strict(bm, world_check=True)
    if _bm_health(bm) == (0, 0, 0):
        tj_pre_fl2 = _count_bm_tjunctions(bm, tol=1e-3, t_margin=1e-3)
        bm_fl2 = bm.copy()
        n_fl2 = _flip_degenerate_coplanar_tris(bm_fl2)
        tj_fl2 = _count_bm_tjunctions(bm_fl2, tol=1e-3, t_margin=1e-3) if n_fl2 > 0 else tj_pre_fl2
        if n_fl2 > 0 and _bm_health(bm_fl2) == (0, 0, 0) and tj_fl2 <= tj_pre_fl2:
            step2_stats["world_degen_flips"] += n_fl2
            bm.free()
            bm = bm_fl2
        else:
            bm_fl2.free()
    step2_stats["greedy_merged"] += _greedy_convex_quad_merge_world(bm)
    step2_stats["tj_after_2d"] = _count_bm_tjunctions(bm, tol=1e-3, t_margin=1e-3)
    _plog(f"done 2D-4b greedy={step2_stats['greedy_merged']} tj_final={step2_stats['tj_after_2d']} faces={len(bm.faces)} health={_bm_health(bm)}")
    mpr._clean_orphans(bm)
    bm.normal_update()
    mpr._ensure_outward_shells(bm)
step2_stats["t_2d_world_s"] = round(time.perf_counter() - _t3, 2)
_plog(f"done 2D: faces={len(bm.faces)} health={_bm_health(bm)}")

# Step 2C: Exact Source Affine UV Lock (A @ xy + b) on EVERY final quad/tri using local coords!
uv_l = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
for f in bm.faces:
    if f.normal.length < 1e-9:
        continue
    nn = f.normal.normalized()
    v0_loc = f.verts[0].co - center_vec
    ptable = _lookup_plane_table(nn, v0_loc) if plane_tables else None
    aff_hit = None
    if ptable is not None:
        o_p = Vector(ptable["o"])
        u_p = Vector(ptable["u"])
        v_p = Vector(ptable["v"])
        fc_loc = f.calc_center_median() - center_vec
        cx2 = (fc_loc - o_p).dot(u_p)
        cy2 = (fc_loc - o_p).dot(v_p)
        _m_matched, aff_hit = _query_raw_mat_and_uv(ptable, cx2, cy2, preferred_mat=f.material_index)
        if aff_hit is not None:
            au, bu, cu, av, bv, cv = aff_hit
            for lp in f.loops:
                d_v = (lp.vert.co - center_vec) - o_p
                x2 = d_v.dot(u_p)
                y2 = d_v.dot(v_p)
                lp[uv_l].uv = (au * x2 + bu * y2 + cu, av * x2 + bv * y2 + cv)
            step2_stats["uv_affine_locked"] += 1
            continue
    # Planar world-scale fallback if no raw source triangle existed on this plane (e.g. newly capped edge)
    _, u_ax, v_ax = mpr._plane_basis(nn)
    for lp in f.loops:
        loc_p = lp.vert.co - center_vec
        lp[uv_l].uv = (loc_p.dot(u_ax), loc_p.dot(v_ax))
    step2_stats["uv_planar_fallback"] += 1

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
tri_c = sum(1 for f in bm.faces if len(f.verts) == 3)
quad_c = sum(1 for f in bm.faces if len(f.verts) == 4)
ngon_c = sum(1 for f in bm.faces if len(f.verts) > 4)
sliv_c = sum(1 for f in bm.faces if mpr._is_sliver_face(f))

mesh = bpy.data.meshes.new(f"{floor_id}__solid_v3")
for mat in bl_mats:
    mesh.materials.append(mat)
bm.to_mesh(mesh)
bm.free()

obj = bpy.data.objects.new(f"{floor_id}__solid_v3", mesh)
bpy.context.scene.collection.objects.link(obj)
mesh.polygons.foreach_set("use_smooth", [False] * len(mesh.polygons))

mm_repaired = False
if mm_loaded:
    try:
        from MESHmachine.utils.mesh import repair_mesh_attributes
        from MESHmachine.utils.normal import clear_custom_loop_normals
        repair_mesh_attributes(mesh)
        clear_custom_loop_normals(mesh, list(range(len(mesh.loops))))
        mm_repaired = True
    except Exception:
        pass
if "custom_normal" in mesh.attributes:
    mesh.attributes.remove(mesh.attributes["custom_normal"])
mesh.polygons.foreach_set("use_smooth", [False] * len(mesh.polygons))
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
    "meshmachine_enabled": mm_loaded,
    "meshmachine_repaired": mm_repaired,
    "vertex_count": len(mesh.vertices),
    "face_count": len(mesh.polygons),
    "tri_count": tri_c,
    "quad_count": quad_c,
    "ngon_count": ngon_c,
    "open_edges": open_e,
    "non_manifold_edges": nm_e,
    "non_manifold_verts": nm_v,
    "needle_slivers": sliv_c,
    "step2_stats": step2_stats,
    "mesh_validate_clean": not mesh_invalid,
    "packed_images": len(packed_sha),
    "packed_image_sha256": packed_sha,
}
print(cfg["sentinel"] + " " + json.dumps(rep))
'''


def _blender_write_solid_blend_worker_source() -> str:
    """Backwards-compatible alias for the Pure Blender 5.1 Step 1/2 worker source."""
    return _blender_step2_cdt_uv_worker_source()


def run_solid_cell_step1(
    source_obj: str | pathlib.Path,
    out_dir: str | pathlib.Path,
    *,
    floor_id: str | None = None,
    embree_cache_json: str | pathlib.Path | None = None,
    step1_cache_json: str | pathlib.Path | None = None,
    enable_step2_cdt: bool = True,
    blender_bin: str | pathlib.Path | None = None,
    verify: bool = True,
    qa_views: int = 8,
    timeout_s: int = 360,
) -> dict[str, Any]:
    """End-to-end Step 1 + Step 2 runner on one read-only floor OBJ -> watertight quad `.blend` + Stage 4 audit."""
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

    s1_cache_p = pathlib.Path(step1_cache_json) if step1_cache_json else (out_p / f"{fid}.solid_step1_cache.json")
    if step1_cache_json and s1_cache_p.is_file():
        rebuilt = json.loads(s1_cache_p.read_text(encoding="utf-8"))
        # Rebuild oriented clean plane_tables directly from Embree-cleaned visible triangles
        # so +Z floors & -Z ceilings never contaminate each other and buried trash is excluded!
        pay_c = rebuilt.get("payload") or {}
        ctr_c = np.asarray(pay_c.get("center") or [0.0, 0.0, 0.0], dtype=np.float64)
        pay_c["plane_tables"] = build_oriented_plane_tables_from_payload(cleaned, raw, ctr_c)
    else:
        rebuilt = rebuild_solid_cell_boundary(raw, cleaned)
        s1_cache_p.write_text(json.dumps(rebuilt), encoding="utf-8")
    payload_out = rebuilt["payload"]
    step1_stats = rebuilt["stats"]

    suffix = "solid_v3" if enable_step2_cdt else "solid_step1"
    out_blend = out_p / f"{fid}.{suffix}.blend"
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

    with tempfile.TemporaryDirectory(prefix="v3_solid_step2_", dir=tmp_root) as td:
        td_p = pathlib.Path(td)
        payload_p = td_p / "step1_payload.json"
        worker_p = td_p / "step2_worker.py"
        cfg_p = td_p / "cfg.json"
        payload_p.write_text(json.dumps(payload_out), encoding="utf-8")
        worker_p.write_text(_blender_step2_cdt_uv_worker_source(), encoding="utf-8")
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
                    "mpr_dir": str(pathlib.Path(__file__).resolve().parent),
                    "enable_step2_cdt": enable_step2_cdt,
                }
            ),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [str(blender_exe), "--background", "--python", str(worker_p), "--", str(cfg_p)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            check=False,
        )
    try:
        bl_rep = bsg._parse_sentinel_json(proc.stdout, SOLID_CELL_SENTINEL)
    except RuntimeError as exc:
        raise RuntimeError(f"{exc}\nreturncode={proc.returncode}\nstderr:\n{proc.stderr[-2000:]}") from exc

    stage4_report: dict[str, Any] | None = None
    if verify:
        stage4_report = vze.verify_floor_blend(
            out_blend,
            source_obj=src_p,
            expected_sha256=bl_rep.get("packed_image_sha256") or None,
            qa_render_dir=(out_p / "qa_pngs") if qa_views > 0 else None,
            qa_views=qa_views,
            report_out=out_p / f"{fid}.{suffix}.stage4.json",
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
    (out_p / f"{fid}.{suffix}.summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Engine V3 Step 1+2: Planar-region SOLID <-> AIR + 2D CDT/UV rebuild.")
    parser.add_argument("--source-obj", required=True, help="Read-only source .obj path.")
    parser.add_argument("--out-dir", required=True, help="Isolated output directory.")
    parser.add_argument("--floor-id", help="Optional floor identifier.")
    parser.add_argument("--embree-cache", help="Optional cached Embree clean JSON path.")
    parser.add_argument("--step1-cache", help="Optional cached Step 1 payload JSON path.")
    parser.add_argument("--skip-step2", action="store_true", help="Skip Step 2 planar CDT/quad/UV pass.")
    parser.add_argument("--no-verify", action="store_true", help="Skip Stage 4 verify_zero_error audit.")
    parser.add_argument("--qa-views", type=int, default=8, help="Number of Blender QA PNG views (default 8).")
    parser.add_argument("--blender-bin", help="Explicit Blender 5.1 executable path.")
    args = parser.parse_args(argv)

    res = run_solid_cell_step1(
        args.source_obj,
        args.out_dir,
        floor_id=args.floor_id,
        embree_cache_json=args.embree_cache,
        step1_cache_json=args.step1_cache,
        enable_step2_cdt=not args.skip_step2,
        blender_bin=args.blender_bin,
        verify=not args.no_verify,
        qa_views=args.qa_views,
    )
    out = {
        "floor_id": res["floor_id"],
        "out_blend": res["out_blend"],
        "total_s": res["total_s"],
        "step1_stats": res["step1_stats"],
        "blender_write_report": res["blender_write_report"],
    }
    if res["stage4_report"] is not None:
        s4 = res["stage4_report"]
        out["stage4_passed"] = s4["passed"]
        out["stage4_failures"] = s4["failures"]
        out["stage4_metrics"] = s4["metrics"]
        out["exterior_preservation_hard_rule"] = s4["exterior_preservation_hard_rule"]
        out["solid_zero_error_hard_gate"] = s4["solid_zero_error_hard_gate"]
        out["qa_pngs"] = s4.get("diagnostics", {}).get("qa_pngs", [])
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
