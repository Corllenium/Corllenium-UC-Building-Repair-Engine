"""Ray casters against a triangle mesh. `trimesh`/`embreex` are imported ONLY in this module.

Callers must recentre `positions` (e.g. to the model's bbox centre) before constructing a
caster: coordinates in the real models sit near 24,000 inches, and `EmbreeCaster` stores
vertices as float32 internally, which loses precision far from the origin.
"""
from __future__ import annotations

from typing import Protocol

import numpy as np
import trimesh
from trimesh.ray.ray_pyembree import RayMeshIntersector

_CHUNK = 256
#: Prefilter block size for the coincident-hit recovery, in hit x face pairs.
_SEARCH_BLOCK = 4_000_000

#: Relative slack for the "is this hit point also inside THAT triangle" test that recovers hits
#: embree's multi-hit walk skips (see `EmbreeCaster.all_hits`), as a fraction of the mesh's
#: bounding-box diagonal. 1e-6 matches trimesh's own ray offset, so it is exactly the width of the
#: band embree steps over; the guard's own `depth_tol` is thousands of times larger.
_COINCIDENT_REL_TOL = 1e-6


class RayCaster(Protocol):
    def any_hit(self, origins: np.ndarray, directions: np.ndarray) -> np.ndarray:
        """origins, directions: (R,3). Returns bool (R,)."""
        ...

    def first_hit(self, origins: np.ndarray, directions: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """origins, directions: (R,3). Returns (tri int64 (R,) [-1 = miss], t float64 (R,) [inf = miss]).
        `tri` indexes into the `faces` array passed to the constructor."""
        ...

    def all_hits(self, origins: np.ndarray, directions: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """EVERY surface each ray meets, not just the nearest: three parallel arrays
        `(ray_index int64 (H,), tri int64 (H,), t float64 (H,))`, one entry per hit, `tri` indexing
        the `faces` passed to the constructor. A ray that hits nothing contributes no entry, so
        `H` is unrelated to `len(origins)`; the order within one ray is unspecified.

        Two triangles that overlap in the SAME plane are both reported, at the same `t` -- that
        ambiguity (which one a first-hit cast happens to return) is precisely what the guard's
        z-fight tie test reads."""
        ...


class EmbreeCaster:
    """Wraps `trimesh.ray.ray_pyembree.RayMeshIntersector`. `tri` in `first_hit` indexes into
    the `faces` passed here (the mesh is built with `process=False` so face order is preserved)."""

    def __init__(self, positions: np.ndarray, faces: np.ndarray):
        positions = np.asarray(positions, dtype=np.float64)
        self.faces = np.asarray(faces, dtype=np.int64)
        self._positions = positions
        mesh = trimesh.Trimesh(vertices=positions.astype(np.float32), faces=self.faces, process=False)
        self._rmi = RayMeshIntersector(mesh)
        extent = positions.max(axis=0) - positions.min(axis=0) if len(positions) else np.zeros(3)
        self._coincident_tol = max(1e-8, float(np.linalg.norm(extent)) * _COINCIDENT_REL_TOL)
        self._face_box = None   # built on first all_hits, never for a plain render
        self._face_grid = None  # 3D spatial hash built lazily on first all_hits

    def any_hit(self, origins: np.ndarray, directions: np.ndarray) -> np.ndarray:
        origins = np.asarray(origins, dtype=np.float64)
        directions = np.asarray(directions, dtype=np.float64)
        return np.asarray(self._rmi.intersects_any(origins, directions), dtype=np.bool_)

    def first_hit(self, origins: np.ndarray, directions: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        origins = np.asarray(origins, dtype=np.float64)
        directions = np.asarray(directions, dtype=np.float64)
        n = len(origins)
        tri = np.full(n, -1, dtype=np.int64)
        t = np.full(n, np.inf, dtype=np.float64)
        chunk = 65536
        for start in range(0, n, chunk):
            end = min(start + chunk, n)
            o_c = origins[start:end]
            d_c = directions[start:end]
            loc, iray, itri = self._rmi.intersects_location(o_c, d_c, multiple_hits=False)
            if len(iray):
                g_ray = iray + start
                tri[g_ray] = itri
                t[g_ray] = np.einsum("ij,ij->i", loc - o_c[iray], d_c[iray])
        return tri, t

    def all_hits(self, origins: np.ndarray, directions: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """See `RayCaster.all_hits`. Two passes, because embree alone cannot answer this:

        1. `intersects_location(multiple_hits=True)`, which walks the ray surface by surface.
        2. A recovery pass for the hits that walk SKIPS. It advances the ray past each hit by
           `max(1e-8, mesh.scale * 1e-6)`, so two triangles at the SAME depth can never both be
           reported -- it returns one of them and moves on. That is exactly the z-fight overlap
           the guard's tie test exists to recognise (measured on file B: faces 2654 and 73 lie in
           one plane, overlap, and carry different materials), so the rest are recovered
           ANALYTICALLY: each reported hit POINT is re-tested against every triangle of the mesh
           whose own plane contains it within `coincident_tol` and whose outline contains it
           (within the same tolerance), and each one is reported at the same `t`.

        The search is over ALL faces, with a bounding-box prefilter, not over the faces sharing a
        vertex with the one embree returned: a coincident pair welded from two independently
        drawn SketchUp loops shares no vertex at all, and a vertex-sharing lookup reported it as
        damage. Only pixels a guard is about to fail ever reach this code, so the prefilter's
        `hits x faces` mask is small; it is blocked anyway.

        MEASURED, and the reason the tolerance is NOT the guard's `depth_tol`: the walk reports
        both faces of this pair, at their own true depths, for every separation down to 0.001 in
        (its step on that mesh is 4e-5 in). Only an EXACT coincidence is stepped over. Widening
        the recovery would therefore find nothing new -- it would re-report a face embree had
        already returned, at the hit face's depth instead of its own, which is a depth it does
        not have. `_coincident_tol` is the width of the band the walk actually skips, and that
        is the only band this pass is for."""
        origins = np.asarray(origins, dtype=np.float64)
        directions = np.asarray(directions, dtype=np.float64)
        if not len(origins) or not len(self.faces):
            return (np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0, np.float64))

        loc, iray, itri = self._rmi.intersects_location(origins, directions, multiple_hits=True)
        iray = np.asarray(iray, dtype=np.int64)
        itri = np.asarray(itri, dtype=np.int64)
        if not len(iray):
            return iray, itri, np.zeros(0, np.float64)
        loc = np.asarray(loc, dtype=np.float64)
        t = np.einsum("ij,ij->i", loc - origins[iray], directions[iray])

        extra_hit, extra_tri = self._coincident_with(itri, loc, self._coincident_tol)
        if len(extra_hit):
            iray = np.concatenate([iray, iray[extra_hit]])
            itri = np.concatenate([itri, extra_tri])
            t = np.concatenate([t, t[extra_hit]])
        return iray, itri, t

    def _face_bounds(self) -> tuple[np.ndarray, np.ndarray]:
        """`(lo, hi)`, the per-face axis-aligned bounding box. Built once, on the first `all_hits`
        call -- a plain render never pays for it."""
        if self._face_box is None:
            tri = self._positions[self.faces]
            self._face_box = (tri.min(axis=1), tri.max(axis=1))
        return self._face_box

    def _ensure_face_grid(self, tol: float):
        """Build (or reuse) a 3D spatial hash over face bboxes expanded by `tol`."""
        if self._face_grid is not None and self._face_grid[0] >= tol:
            return self._face_grid
        lo, hi = self._face_bounds()
        n = len(self.faces)
        if n == 0:
            self._face_grid = (tol, 1.0, {}, np.zeros(0, dtype=np.int64), lo, hi)
            return self._face_grid
        ext = np.max(hi - lo, axis=1)
        pos_ext = ext[ext > 1e-9]
        med = float(np.median(pos_ext)) if len(pos_ext) else 1.0
        cell = max(med * 3.0, float(tol) * 16.0, 1e-3)
        inv = 1.0 / cell
        ix0 = np.floor((lo[:, 0] - tol) * inv).astype(np.int64)
        ix1 = np.floor((hi[:, 0] + tol) * inv).astype(np.int64)
        iy0 = np.floor((lo[:, 1] - tol) * inv).astype(np.int64)
        iy1 = np.floor((hi[:, 1] + tol) * inv).astype(np.int64)
        iz0 = np.floor((lo[:, 2] - tol) * inv).astype(np.int64)
        iz1 = np.floor((hi[:, 2] + tol) * inv).astype(np.int64)
        spans = (ix1 - ix0 + 1) * (iy1 - iy0 + 1) * (iz1 - iz0 + 1)

        grid: dict[tuple[int, int, int], list[int]] = {}
        large = np.flatnonzero(spans > 32).astype(np.int64)
        single = np.flatnonzero(spans == 1)
        if len(single) > 0:
            sx, sy, sz = ix0[single], iy0[single], iz0[single]
            ord_s = np.lexsort((sz, sy, sx))
            sx_s, sy_s, sz_s, tf_s = sx[ord_s], sy[ord_s], sz[ord_s], single[ord_s]
            chg = (sx_s[1:] != sx_s[:-1]) | (sy_s[1:] != sy_s[:-1]) | (sz_s[1:] != sz_s[:-1])
            splits = np.flatnonzero(chg) + 1
            starts = np.r_[0, splits]
            ends = np.r_[splits, len(sx_s)]
            for s_i, e_i in zip(starts.tolist(), ends.tolist()):
                grid[(int(sx_s[s_i]), int(sy_s[s_i]), int(sz_s[s_i]))] = tf_s[s_i:e_i].tolist()

        multi = np.flatnonzero((spans > 1) & (spans <= 32))
        if len(multi) > 0:
            for f, x0, x1, y0, y1, z0, z1 in zip(
                multi.tolist(),
                ix0[multi].tolist(), ix1[multi].tolist(),
                iy0[multi].tolist(), iy1[multi].tolist(),
                iz0[multi].tolist(), iz1[multi].tolist(),
            ):
                for gx in range(x0, x1 + 1):
                    for gy in range(y0, y1 + 1):
                        for gz in range(z0, z1 + 1):
                            key = (gx, gy, gz)
                            b = grid.get(key)
                            if b is None:
                                grid[key] = [f]
                            else:
                                b.append(f)

        grid_arr = {k: np.asarray(v, dtype=np.int64) for k, v in grid.items()}
        self._face_grid = (tol, cell, grid_arr, large, lo, hi)
        return self._face_grid

    def _coincident_with(self, itri: np.ndarray, points: np.ndarray, tol: float
                         ) -> tuple[np.ndarray, np.ndarray]:
        """`(hit_index, tri)` pairs: for each reported hit, every OTHER triangle of the mesh that
        contains its hit point within `tol`. `hit_index` indexes into `itri`/`points`.

        Uses a 3D spatial hash over face bounding boxes expanded by `tol` so every hit point only
        tests triangles in its own cell (+ large overflow triangles), preserving exact results in
        O(H) instead of O(H * F)."""
        if not len(points) or not len(self.faces):
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        _, cell, grid, large, lo, hi = self._ensure_face_grid(tol)
        inv = 1.0 / cell
        pc = np.floor(points * inv).astype(np.int64)
        ord_p = np.lexsort((pc[:, 2], pc[:, 1], pc[:, 0]))
        pc_s = pc[ord_p]
        chg = np.any(pc_s[1:] != pc_s[:-1], axis=1)
        splits = np.flatnonzero(chg) + 1
        starts = np.r_[0, splits]
        ends = np.r_[splits, len(pc_s)]

        cand_h_list: list[np.ndarray] = []
        cand_t_list: list[np.ndarray] = []
        for s_i, e_i in zip(starts.tolist(), ends.tolist()):
            key = (int(pc_s[s_i, 0]), int(pc_s[s_i, 1]), int(pc_s[s_i, 2]))
            tris_c = grid.get(key)
            if tris_c is None:
                continue
            pts_idx = ord_p[s_i:e_i]
            n_p = len(pts_idx)
            n_t = len(tris_c)
            if n_p * n_t <= _SEARCH_BLOCK:
                p_sub = points[pts_idx]
                lo_t = lo[tris_c] - tol
                hi_t = hi[tris_c] + tol
                near = ((p_sub[:, None, :] >= lo_t[None, :, :])
                        & (p_sub[:, None, :] <= hi_t[None, :, :])).all(axis=2)
                li, ti = np.nonzero(near)
                if len(li):
                    gh = pts_idx[li]
                    gt = tris_c[ti]
                    keep = gt != itri[gh]
                    if keep.any():
                        cand_h_list.append(gh[keep])
                        cand_t_list.append(gt[keep])
            else:
                step = max(1, _SEARCH_BLOCK // n_t)
                lo_t = lo[tris_c] - tol
                hi_t = hi[tris_c] + tol
                for off in range(0, n_p, step):
                    p_idx = pts_idx[off:off + step]
                    p_sub = points[p_idx]
                    near = ((p_sub[:, None, :] >= lo_t[None, :, :])
                            & (p_sub[:, None, :] <= hi_t[None, :, :])).all(axis=2)
                    li, ti = np.nonzero(near)
                    if len(li):
                        gh = p_idx[li]
                        gt = tris_c[ti]
                        keep = gt != itri[gh]
                        if keep.any():
                            cand_h_list.append(gh[keep])
                            cand_t_list.append(gt[keep])

        if len(large) > 0:
            lo_l = lo[large] - tol
            hi_l = hi[large] + tol
            step = max(1, _SEARCH_BLOCK // len(large))
            for start in range(0, len(points), step):
                p_sub = points[start:start + step]
                near = ((p_sub[:, None, :] >= lo_l[None, :, :])
                        & (p_sub[:, None, :] <= hi_l[None, :, :])).all(axis=2)
                li, ti = np.nonzero(near)
                if len(li):
                    gh = li + start
                    gt = large[ti]
                    keep = gt != itri[gh]
                    if keep.any():
                        cand_h_list.append(gh[keep])
                        cand_t_list.append(gt[keep])

        if not cand_h_list:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        cand_h = np.concatenate(cand_h_list).astype(np.int64)
        cand_t = np.concatenate(cand_t_list).astype(np.int64)
        inside = self._contains(cand_t, points[cand_h], tol)
        return cand_h[inside], cand_t[inside]

    def _contains(self, tri_index: np.ndarray, points: np.ndarray, tol: float) -> np.ndarray:
        """Is each point inside its triangle -- within `tol` of the triangle's plane AND no
        further than `tol` outside any of its three edges?"""
        T = self._positions[self.faces[tri_index]]                   # (C, 3, 3)
        a, b, c = T[:, 0], T[:, 1], T[:, 2]
        normal = np.cross(b - a, c - a)
        length = np.linalg.norm(normal, axis=1)
        good = length > 0.0
        unit = np.zeros_like(normal)
        unit[good] = normal[good] / length[good, None]
        on_plane = np.abs(np.einsum("ij,ij->i", points - a, unit)) <= tol

        out = good & on_plane
        for p0, p1 in ((a, b), (b, c), (c, a)):
            edge = p1 - p0
            edge_len = np.linalg.norm(edge, axis=1)
            side = np.einsum("ij,ij->i", np.cross(edge, points - p0), unit)
            with np.errstate(invalid="ignore", divide="ignore"):
                distance = np.where(edge_len > 0.0, side / np.where(edge_len > 0.0, edge_len, 1.0), -np.inf)
            out &= distance >= -tol
        return out


class ReusableCaster:
    """Wraps a `caster_factory` to build at most one underlying caster per distinct `(positions,
    faces)` array-object PAIR (identity, `is` -- not equality), returning the cached instance for
    repeat calls with the SAME objects. A caller that renders many views of the SAME geometry (a
    26-view guard pass, `guard_feedback`'s per-round `after` render, `one_sided_holes`) was
    building a fresh `EmbreeCaster` -- and its embree BVH -- once per view; that construction, not
    the ray casts themselves, was the dominant cost of the ~30s-per-object pipeline. A new pair of
    objects (a different round's kept faces, a different mesh) still builds fresh: this is a
    size-1 cache, not a general memoiser. Results are bit-identical to building fresh every call
    -- only construction is skipped, never a ray-cast."""

    def __init__(self, factory=EmbreeCaster):
        self._factory = factory
        self._positions = None
        self._faces = None
        self._caster = None

    def __call__(self, positions: np.ndarray, faces: np.ndarray):
        if positions is not self._positions or faces is not self._faces:
            self._positions, self._faces = positions, faces
            self._caster = self._factory(positions, faces)
        return self._caster


class BruteCaster:
    """Moller-Trumbore ray/triangle intersection, ported from `spike/04_front_hit_oracle.py`
    (`brute`) and generalised to a per-ray direction. float64, chunked by 256 rays, hit when
    `t > 1e-9`. Used as a correctness oracle for `EmbreeCaster`, not for performance."""

    def __init__(self, positions: np.ndarray, faces: np.ndarray):
        positions = np.asarray(positions, dtype=np.float64)
        self.faces = np.asarray(faces, dtype=np.int64)
        self._tri = positions[self.faces]  # (M, 3, 3)

    def any_hit(self, origins: np.ndarray, directions: np.ndarray) -> np.ndarray:
        tri, _t = self.first_hit(origins, directions)
        return tri >= 0

    def all_hits(self, origins: np.ndarray, directions: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """See `RayCaster.all_hits`. The analytic test needs no walk along the ray and so no
        recovery pass at all: two triangles overlapping in one plane both satisfy it, at the same
        `t`, whether or not they share a vertex."""
        origins = np.asarray(origins, dtype=np.float64)
        directions = np.asarray(directions, dtype=np.float64)
        rays, tris, ts = [], [], []
        T = self._tri
        e1, e2 = T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]
        for s in range(0, len(origins), _CHUNK):
            o, d = origins[s:s + _CHUNK], directions[s:s + _CHUNK]
            h = np.cross(d[:, None, :], e2[None, :, :])
            a = np.einsum("mk,rmk->rm", e1, h)
            good = np.abs(a) > 1e-12
            inv = np.where(good, 1.0 / np.where(good, a, 1.0), 0.0)
            sv = o[:, None, :] - T[None, :, 0, :]
            u = np.einsum("rmk,rmk->rm", sv, h) * inv
            q = np.cross(sv, e1[None, :, :])
            v = np.einsum("rmk,rmk->rm", q, d[:, None, :]) * inv
            t = np.einsum("rmk,mk->rm", q, e2) * inv
            hit = good & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-9)
            r_idx, m_idx = np.nonzero(hit)
            rays.append(r_idx + s)
            tris.append(m_idx)
            ts.append(t[r_idx, m_idx])
        return (np.concatenate(rays).astype(np.int64) if rays else np.zeros(0, np.int64),
                np.concatenate(tris).astype(np.int64) if tris else np.zeros(0, np.int64),
                np.concatenate(ts).astype(np.float64) if ts else np.zeros(0, np.float64))

    def first_hit(self, origins: np.ndarray, directions: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        origins = np.asarray(origins, dtype=np.float64)
        directions = np.asarray(directions, dtype=np.float64)
        n = len(origins)
        tri = np.full(n, -1, dtype=np.int64)
        t_out = np.full(n, np.inf, dtype=np.float64)
        T = self._tri
        e1, e2 = T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]
        for s in range(0, n, _CHUNK):
            o, d = origins[s:s + _CHUNK], directions[s:s + _CHUNK]
            h = np.cross(d[:, None, :], e2[None, :, :])  # (chunk, M, 3)
            a = np.einsum("mk,rmk->rm", e1, h)  # (chunk, M)
            good = np.abs(a) > 1e-12
            inv = np.where(good, 1.0 / np.where(good, a, 1.0), 0.0)
            sv = o[:, None, :] - T[None, :, 0, :]  # (chunk, M, 3)
            u = np.einsum("rmk,rmk->rm", sv, h) * inv
            q = np.cross(sv, e1[None, :, :])  # (chunk, M, 3)
            v = np.einsum("rmk,rmk->rm", q, d[:, None, :]) * inv
            t = np.einsum("rmk,mk->rm", q, e2) * inv
            hit = good & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-9)
            tt = np.where(hit, t, np.inf)
            idx = np.argmin(tt, axis=1)
            tmin = tt[np.arange(len(o)), idx]
            found = np.isfinite(tmin)
            t_out[s:s + _CHUNK] = tmin
            tri[s:s + _CHUNK] = np.where(found, idx, -1)
        return tri, t_out
