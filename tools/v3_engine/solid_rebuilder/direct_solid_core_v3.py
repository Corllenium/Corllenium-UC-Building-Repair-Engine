"""Solid-core union followed by exact coplanar material/UV subdivision."""

from __future__ import annotations

import collections
import math
from typing import Any, Mapping, Sequence

import manifold3d as m3d
import numpy as np
import shapely
from scipy.spatial import cKDTree
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union

from engine.rays.caster import EmbreeCaster
from engine.topo.planes import plane_basis
from engine.vis.exposure import compute_side_exposure
from engine.vis.interior import (
    IN_PER_M,
    _build_walkable_probes,
    _tri_geom,
    buried_cavity_mask,
    interior_visibility,
)

from . import direct_preserve_helpers as dph
from .planar_surface_v3 import subdivide_shell

DIRECT_CORE_VERSION = "v3.11.0-coplanar-subdivision"
_PRISM_TV = np.asarray(
    [
        [0, 1, 2],
        [5, 4, 3],
        [0, 3, 4],
        [0, 4, 1],
        [1, 4, 5],
        [1, 5, 2],
        [2, 5, 3],
        [2, 3, 0],
    ],
    dtype=np.uint64,
)
_PRISM_FIDS = np.asarray([0, 1, 2, 2, 2, 2, 2, 2], dtype=np.uint32)


def _safe_boolean_add_batch(batch: Sequence[m3d.Manifold]) -> m3d.Manifold | None:
    """Union a batch of manifolds, recursively splitting on empty/error boolean results."""
    valid = [m for m in batch if m is not None and not m.is_empty()]
    if not valid:
        return None
    if len(valid) == 1:
        return valid[0]
    res = m3d.Manifold.batch_boolean(valid, m3d.OpType.Add)
    if res.status() == m3d.Error.NoError and not res.is_empty():
        return res
    mid = len(valid) // 2
    left = _safe_boolean_add_batch(valid[:mid])
    right = _safe_boolean_add_batch(valid[mid:])
    if left is None or left.is_empty():
        return right
    if right is None or right.is_empty():
        return left
    comb = m3d.Manifold.batch_boolean([left, right], m3d.OpType.Add)
    if comb.status() == m3d.Error.NoError and not comb.is_empty():
        return comb
    return left if float(left.volume()) >= float(right.volume()) else right


def _chunked_union(manis: Sequence[m3d.Manifold], chunk_size: int = 64) -> m3d.Manifold | None:
    """Balanced binary/k-ary boolean union so large prism sets never stall manifold3d."""
    cur = [m for m in manis if m is not None and not m.is_empty()]
    if not cur:
        return None
    while len(cur) > 1:
        nxt: list[m3d.Manifold] = []
        for s in range(0, len(cur), chunk_size):
            batch = cur[s : s + chunk_size]
            res = batch[0] if len(batch) == 1 else _safe_boolean_add_batch(batch)
            if res is not None and not res.is_empty():
                nxt.append(res)
        if not nxt:
            return None
        cur = nxt
    return cur[0]


def _make_prism_manifold(
    f0: np.ndarray,
    f1: np.ndarray,
    f2: np.ndarray,
    b0: np.ndarray,
    b1: np.ndarray,
    b2: np.ndarray,
    *,
    tag_original: bool = False,
) -> m3d.Manifold | None:
    """Construct a closed 6-vertex wedge prism manifold; reject float64 collapsed bases."""
    vp = np.asarray([f0, f1, f2, b0, b1, b2], dtype=np.float64)
    if (
        np.all(vp[0] == vp[3])
        and np.all(vp[1] == vp[4])
        and np.all(vp[2] == vp[5])
    ):
        return None
    e1 = vp[1] - vp[0]
    e2 = vp[2] - vp[0]
    cr = np.cross(e1, e2)
    nl = float(np.linalg.norm(cr))
    if nl <= 1e-11:
        return None
    nn = cr / nl
    h = abs(float(np.dot((vp[3] + vp[4] + vp[5]) / 3.0 - vp[0], nn)))
    if h <= 1e-5:
        return None
    mesh = m3d.Mesh64(
        vert_properties=vp,
        tri_verts=_PRISM_TV,
        face_id=_PRISM_FIDS if tag_original else np.zeros((0,), dtype=np.uint32),
    )
    mani = m3d.Manifold(mesh)
    if mani.is_empty():
        return None
    return mani.as_original() if tag_original else mani


def _split_pos_shells(
    uv: np.ndarray,
    ut: np.ndarray,
    *,
    min_vol: float = 1e-9,
) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Split triangle mesh into edge-connected closed shells; return (pos_shells, neg_shells)."""
    if len(ut) == 0:
        return [], []
    e2t: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
    for ti, (a, b, c) in enumerate(ut):
        ia, ib, ic = int(a), int(b), int(c)
        for x, y in ((ia, ib), (ib, ic), (ic, ia)):
            e2t[(x, y) if x < y else (y, x)].append(ti)

    vis = np.zeros(len(ut), dtype=bool)
    pos_shells: list[np.ndarray] = []
    neg_shells: list[np.ndarray] = []
    for s in range(len(ut)):
        if vis[s]:
            continue
        comp: list[int] = []
        st = [s]
        vis[s] = True
        while st:
            cur = st.pop()
            comp.append(cur)
            a, b, c = int(ut[cur, 0]), int(ut[cur, 1]), int(ut[cur, 2])
            for x, y in ((a, b), (b, c), (c, a)):
                for nb in e2t[(x, y) if x < y else (y, x)]:
                    if not vis[nb]:
                        vis[nb] = True
                        st.append(nb)
        c_arr = np.asarray(comp, dtype=np.int64)
        ct = ut[c_arr]
        pts_u = uv[np.unique(ct)]
        centroid = pts_u.mean(axis=0)
        v0 = uv[ct[:, 0]] - centroid
        v1 = uv[ct[:, 1]] - centroid
        v2 = uv[ct[:, 2]] - centroid
        vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
        if vol > min_vol:
            pos_shells.append(c_arr)
        else:
            neg_shells.append(c_arr)
    return pos_shells, neg_shells


def _manifold_from_tris(uv: np.ndarray, kt: np.ndarray) -> tuple[m3d.Manifold, np.ndarray, np.ndarray]:
    used, inv = np.unique(kt, return_inverse=True)
    nv = np.asarray(uv[used], dtype=np.float64)
    nt = inv.reshape(-1, 3).astype(np.int64)
    mani = m3d.Manifold(
        m3d.Mesh64(
            vert_properties=nv.astype(np.float64),
            tri_verts=nt.astype(np.uint64),
        )
    )
    return mani, nv, nt


def _clean_degenerate_manifold_tris(
    uv: np.ndarray,
    ut: np.ndarray,
    *,
    micro_edge_tol: float = 1.5e-3,
    tri_oids: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    """Safely eliminate degenerate triangles (`_tri_geom` ~ok) on a closed 2-manifold.

    Preserves `tri_oids` material boundaries across flips and Link-Condition collapses.
    Uses chunk-verified commits so one local failure never rolls back other fixes.
    """
    if len(ut) == 0:
        return uv, ut, tri_oids

    verts = uv.astype(np.float64).copy()
    tris = ut.astype(np.int64).tolist()
    oids = tri_oids.astype(np.int64).tolist() if tri_oids is not None else None

    def _is_manifold_valid(t_list: list[list[int]]) -> bool:
        if not t_list:
            return False
        dc: dict[tuple[int, int], int] = collections.Counter()
        for t in t_list:
            dc[(t[0], t[1])] += 1
            dc[(t[1], t[2])] += 1
            dc[(t[2], t[0])] += 1
        if not all(c == 1 and dc.get((y, x), 0) == 1 for (x, y), c in dc.items()):
            return False
        arr_ck = np.asarray(t_list, dtype=np.int64)
        u_ck, inv_ck = np.unique(arr_ck, return_inverse=True)
        m_ck = m3d.Manifold(
            m3d.Mesh64(
                vert_properties=verts[u_ck].astype(np.float32),
                tri_verts=inv_ck.reshape(-1, 3).astype(np.uint64),
            )
        )
        return m_ck.status() == m3d.Error.NoError and not m_ck.is_empty()

    for _pass in range(10):
        arr = np.asarray(tris, dtype=np.int64)
        if len(arr) == 0:
            break
        ok = _tri_geom(verts, arr)[3]
        bad_ids = np.nonzero(~ok)[0]
        if len(bad_ids) == 0:
            break

        e2t: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
        v2n: dict[int, set[int]] = collections.defaultdict(set)
        for ti, (a, b, c) in enumerate(tris):
            for x, y in ((a, b), (b, c), (c, a)):
                e2t[(x, y) if x < y else (y, x)].append(ti)
                v2n[x].add(y)
                v2n[y].add(x)

        snap_verts = verts.copy()
        snap_tris = [list(t) for t in tris]
        snap_oids = list(oids) if oids is not None else None
        alive = [True] * len(tris)
        retired_v: set[int] = set()
        did = 0

        for ti in bad_ids.tolist():
            if not alive[ti]:
                continue
            a, b, c = tris[ti]
            if a in retired_v or b in retired_v or c in retired_v:
                continue
            pairs = ((a, b, c), (b, c, a), (c, a, b))
            lengths = [(float(np.linalg.norm(verts[u] - verts[v])), u, v, w) for u, v, w in pairs]
            lengths.sort(key=lambda item: item[0])
            short_len, sa, sb, _sopp = lengths[0]
            long_len, la, lb, lopp = lengths[-1]

            # 1. Same-material coplanar diagonal flip across longest edge
            if long_len > 1e-4:
                ekey_l = (la, lb) if la < lb else (lb, la)
                inc_l = [t_idx for t_idx in e2t.get(ekey_l, []) if alive[t_idx]]
                if len(inc_l) == 2:
                    t_nb = inc_l[0] if inc_l[1] == ti else inc_l[1]
                    if oids is None or oids[ti] == oids[t_nb]:
                        na, nb_v, nc = tris[t_nb]
                        if na not in retired_v and nb_v not in retired_v and nc not in retired_v:
                            opp_nb = next((x for x in (na, nb_v, nc) if x != la and x != lb), -1)
                            if opp_nb >= 0 and opp_nb != lopp and (lopp not in v2n[opp_nb]):
                                ti_dir = {(a, b), (b, c), (c, a)}
                                nb_dir = {(na, nb_v), (nb_v, nc), (nc, na)}
                                if (la, lb) in ti_dir and (lb, la) in nb_dir:
                                    t1_v = [lopp, la, opp_nb]
                                    t2_v = [opp_nb, lb, lopp]
                                elif (lb, la) in ti_dir and (la, lb) in nb_dir:
                                    t1_v = [lopp, lb, opp_nb]
                                    t2_v = [opp_nb, la, lopp]
                                else:
                                    t1_v = t2_v = None
                                if t1_v is not None:
                                    n0_v = np.cross(verts[nb_v] - verts[na], verts[nc] - verts[na])
                                    n0_len = float(np.linalg.norm(n0_v))
                                    if n0_len > 1e-10:
                                        n0_u = n0_v / n0_len
                                        cand_a = np.asarray([t1_v, t2_v], dtype=np.int64)
                                        ok_f = _tri_geom(verts, cand_a)[3]
                                        cr1n = np.cross(verts[t1_v[1]] - verts[t1_v[0]], verts[t1_v[2]] - verts[t1_v[0]])
                                        cr2n = np.cross(verts[t2_v[1]] - verts[t2_v[0]], verts[t2_v[2]] - verts[t2_v[0]])
                                        nl1, nl2 = float(np.linalg.norm(cr1n)), float(np.linalg.norm(cr2n))
                                        if (
                                            bool(np.all(ok_f))
                                            and nl1 > 1e-10
                                            and nl2 > 1e-10
                                            and float(np.dot(cr1n / nl1, n0_u)) > 0.98
                                            and float(np.dot(cr2n / nl2, n0_u)) > 0.98
                                        ):
                                            tris[ti] = t1_v
                                            tris[t_nb] = t2_v
                                            retired_v.update((la, lb, lopp, opp_nb))
                                            did += 1
                                            continue

            # 2. Strict Link-Condition manifold collapse (never collapse 4-face tetrahedra!)
            if short_len <= micro_edge_tol and len(v2n[sa]) >= 4 and len(v2n[sb]) >= 4:
                ekey = (sa, sb) if sa < sb else (sb, sa)
                inc = [t_idx for t_idx in e2t.get(ekey, []) if alive[t_idx]]
                if len(inc) == 2:
                    t_other = inc[0] if inc[1] == ti else inc[1]
                    if all(v not in retired_v for v in tris[t_other]):
                        common = v2n[sa] & v2n[sb]
                        if len(common) == 2 and all(len(v2n[cx]) >= 4 for cx in common):
                            verts[sa] = 0.5 * (verts[sa] + verts[sb])
                            alive[ti] = False
                            alive[t_other] = False
                            for mod_i in range(len(tris)):
                                if not alive[mod_i]:
                                    continue
                                r = tris[mod_i]
                                if sb in r:
                                    tris[mod_i] = [sa if v == sb else v for v in r]
                            retired_v.update(common | {sa, sb})
                            did += 1

        new_tris = [t for i, t in enumerate(tris) if alive[i] and len(set(t)) == 3]
        new_oids = [oids[i] for i, t in enumerate(tris) if alive[i] and len(set(t)) == 3] if oids is not None else None
        if did == 0:
            break
        if _is_manifold_valid(new_tris):
            tris = new_tris
            oids = new_oids
            continue

        # Fallback: commit individually from snapshot so 1 bad collapse never discards valid fixes
        verts = snap_verts.copy()
        tris = [list(t) for t in snap_tris]
        oids = list(snap_oids) if snap_oids is not None else None
        single_did = 0
        for ti in bad_ids.tolist():
            if ti >= len(tris):
                continue
            a, b, c = tris[ti]
            pairs = ((a, b, c), (b, c, a), (c, a, b))
            lengths = sorted([(float(np.linalg.norm(verts[u] - verts[v])), u, v, w) for u, v, w in pairs], key=lambda item: item[0])
            short_len, sa, sb, _ = lengths[0]
            if short_len > micro_edge_tol:
                continue
            cand_v = verts.copy()
            cand_v[sa] = 0.5 * (cand_v[sa] + cand_v[sb])
            cand_tris = []
            cand_oids = [] if oids is not None else None
            for mi_t, r in enumerate(tris):
                nr = [sa if v == sb else v for v in r]
                if len(set(nr)) == 3:
                    cand_tris.append(nr)
                    if cand_oids is not None:
                        cand_oids.append(oids[mi_t])
            dc_s: dict[tuple[int, int], int] = collections.Counter()
            for t in cand_tris:
                dc_s[(t[0], t[1])] += 1; dc_s[(t[1], t[2])] += 1; dc_s[(t[2], t[0])] += 1
            if cand_tris and all(cnt == 1 and dc_s.get((y, x), 0) == 1 for (x, y), cnt in dc_s.items()):
                arr_s = np.asarray(cand_tris, dtype=np.int64)
                u_s, inv_s = np.unique(arr_s, return_inverse=True)
                m_s = m3d.Manifold(
                    m3d.Mesh64(
                        vert_properties=cand_v[u_s].astype(np.float32),
                        tri_verts=inv_s.reshape(-1, 3).astype(np.uint64),
                    )
                )
                if m_s.status() == m3d.Error.NoError and not m_s.is_empty():
                    verts = cand_v
                    tris = cand_tris
                    oids = cand_oids
                    single_did += 1
        if single_did == 0:
            break

    arr_f = np.asarray(tris, dtype=np.int64)
    if len(arr_f) == 0:
        out_o = np.zeros((0,), dtype=np.int64) if oids is not None else None
        return verts[:0], arr_f, out_o
    used, inv = np.unique(arr_f, return_inverse=True)
    out_o = np.asarray(oids, dtype=np.int64) if oids is not None else None
    return verts[used], inv.reshape(-1, 3).astype(np.int64), out_o


def _views26_hit_mask(
    uv: np.ndarray,
    ut: np.ndarray,
    size: tuple[int, int] = (900, 600),
) -> np.ndarray:
    """Return bool mask of triangles hit by at least one pixel across all 26 orthographic guard views."""
    hit_mask = np.zeros(len(ut), dtype=bool)
    if len(uv) == 0 or len(ut) == 0:
        return hit_mask
    from engine.guard.views import VIEWS_26, ortho_first_hit
    from engine.rays.caster import ReusableCaster

    center = 0.5 * (uv.min(axis=0) + uv.max(axis=0))
    uv_in = np.ascontiguousarray((uv - center) * IN_PER_M, dtype=np.float64)
    ut_i64 = np.ascontiguousarray(ut, dtype=np.int64)
    face_ids = np.arange(len(ut_i64), dtype=np.int64)
    caster = ReusableCaster()
    for view in VIEWS_26:
        hb = ortho_first_hit(uv_in, ut_i64, face_ids, view, uv_in, size=size, caster_factory=caster)
        hits = hb.tri[hb.tri >= 0]
        if len(hits):
            hit_mask[hits] = True
    return hit_mask


def _extract_clean_positive_shells(
    mani: m3d.Manifold,
    *,
    drop_fully_buried: bool = False,
    min_vol: float = 1e-9,
) -> tuple[m3d.Manifold, np.ndarray, np.ndarray, dict[str, int]]:
    """Seal unseen negative void shells + drop 100%-buried positive islands WHILE preserving `run_original_id`."""
    um = mani.to_mesh64()
    uv = np.asarray(um.vert_properties, dtype=np.float64)[:, :3]
    ut = np.asarray(um.tri_verts, dtype=np.int64)
    pos_shells, neg_shells = _split_pos_shells(uv, ut, min_vol=min_vol)
    if not pos_shells:
        return mani, uv, ut, {"pos_shells": 0, "neg_shells_dropped": len(neg_shells), "buried_shells_dropped": 0}

    neg_dropped = 0
    buried_dropped = 0

    if neg_shells:
        ok_n = _tri_geom(uv, ut)[3]
        in_n = uv * IN_PER_M
        fn, bn = compute_side_exposure(in_n, ut, ok_n, n_dirs=128)
        intn, _ = interior_visibility(in_n, ut, ok_n)
        tb_n = np.where(ok_n, buried_cavity_mask(fn + bn, intn), True)
        tb_n = tb_n & ~_views26_hit_mask(uv, ut)
        neg_plugs: list[m3d.Manifold] = []
        for sh in neg_shells:
            if bool(np.all(tb_n[sh])):
                nt_s = ut[sh][:, ::-1]
                used_s, inv_s = np.unique(nt_s, return_inverse=True)
                p_mani = m3d.Manifold(
                    m3d.Mesh64(
                        vert_properties=uv[used_s].astype(np.float64),
                        tri_verts=inv_s.reshape(-1, 3).astype(np.uint64),
                    )
                )
                if not p_mani.is_empty() and float(p_mani.volume()) > 1e-9:
                    neg_plugs.append(p_mani)
                    neg_dropped += 1
        if neg_plugs:
            plug_u = _chunked_union(neg_plugs, chunk_size=32)
            if plug_u is not None and not plug_u.is_empty():
                cand_m = (mani + plug_u)
                if not cand_m.is_empty() and cand_m.status() == m3d.Error.NoError:
                    mani = cand_m

    if drop_fully_buried:
        um_d = mani.to_mesh64()
        uv_d = np.asarray(um_d.vert_properties, dtype=np.float64)[:, :3]
        ut_d = np.asarray(um_d.tri_verts, dtype=np.int64)
        pos_d, _ = _split_pos_shells(uv_d, ut_d, min_vol=min_vol)
        if len(pos_d) > 1:
            ok_d = _tri_geom(uv_d, ut_d)[3]
            in_d = uv_d * IN_PER_M
            fd, bd = compute_side_exposure(in_d, ut_d, ok_d, n_dirs=128)
            intd, _ = interior_visibility(in_d, ut_d, ok_d)
            tb_d = np.where(ok_d, buried_cavity_mask(fd + bd, intd), True)
            tb_d = tb_d & ~_views26_hit_mask(uv_d, ut_d)
            buried_bboxes: list[tuple[np.ndarray, np.ndarray]] = []
            for sh in pos_d:
                if bool(np.all(tb_d[sh])):
                    pts_s = uv_d[np.unique(ut_d[sh])]
                    buried_bboxes.append((pts_s.min(axis=0), pts_s.max(axis=0)))

            if buried_bboxes:
                parts = mani.decompose()
                kept_parts: list[m3d.Manifold] = []
                for pm in parts:
                    pm_v = np.asarray(pm.to_mesh64().vert_properties, dtype=np.float64)[:, :3]
                    if len(pm_v) > 0:
                        plo, phi = pm_v.min(axis=0), pm_v.max(axis=0)
                        if any(
                            float(np.max(np.abs(plo - slo))) < 1e-3 and float(np.max(np.abs(phi - shi))) < 1e-3
                            for slo, shi in buried_bboxes
                        ):
                            buried_dropped += 1
                            continue
                    kept_parts.append(pm)
                if kept_parts and len(kept_parts) < len(parts):
                    re_m = _chunked_union(kept_parts, chunk_size=32)
                    if re_m is not None and not re_m.is_empty() and re_m.status() == m3d.Error.NoError:
                        mani = re_m

    um_f = mani.to_mesh64()
    uv_f = np.asarray(um_f.vert_properties, dtype=np.float64)[:, :3]
    ut_f = np.asarray(um_f.tri_verts, dtype=np.int64)
    pos_f, _ = _split_pos_shells(uv_f, ut_f, min_vol=min_vol)
    return (
        mani,
        uv_f,
        ut_f,
        {
            "pos_shells": len(pos_f),
            "neg_shells_dropped": neg_dropped,
            "buried_shells_dropped": buried_dropped,
        },
    )


def rebuild_direct_solid_core(
    raw: Mapping[str, Any],
    cleaned: Mapping[str, Any],
    *,
    max_core_depth_m: float = 2.00,
    max_cavity_iters: int = 10,
) -> dict[str, Any]:
    """Build watertight positive-volume solid core preserving exact visible planes, materials, & UVs."""
    clean_verts = np.asarray(cleaned["verts"], dtype=np.float64)
    clean_faces = list(cleaned["faces"])
    mats = list(cleaned.get("materials") or raw.get("materials") or ["default"])
    if len(clean_verts) == 0 or not clean_faces:
        return {
            "payload": {"materials": mats, "verts": [], "faces": []},
            "stats": {"prisms_built": 0, "final_tris": 0},
        }

    raw_verts = np.asarray(raw["verts"], dtype=np.float64)
    bmin = raw_verts.min(axis=0)
    bmax = raw_verts.max(axis=0)
    center = 0.5 * (bmin + bmax)
    v_loc = clean_verts - center
    bmin_l = bmin - center
    bmax_l = bmax - center

    # 1. Triangulate cleaned visible faces & pre-fit exact 2D affine UVs
    tris: list[list[int]] = []
    tri_mat: list[int] = []
    tri_aff: list[tuple[np.ndarray, np.ndarray, np.ndarray, tuple[float, ...]] | None] = []
    for f in clean_faces:
        vs = f["v"]
        mi = int(f.get("m", 0))
        uvs = f.get("uv")
        has_uv = uvs is not None and len(uvs) == len(vs)
        for k in range(1, len(vs) - 1):
            t_idx = [int(vs[0]), int(vs[k]), int(vs[k + 1])]
            pts_t = v_loc[t_idx]
            cr = np.cross(pts_t[1] - pts_t[0], pts_t[2] - pts_t[0])
            nl = float(np.linalg.norm(cr))
            if nl <= 1e-10:
                continue
            nn = cr / nl
            u_ax, v_ax = plane_basis(nn)
            aff_entry = None
            if has_uv:
                uv3 = np.asarray([uvs[0], uvs[k], uvs[k + 1]], dtype=np.float64)
                orig = pts_t[0]
                xy2 = np.column_stack([((pts_t - orig) @ u_ax), ((pts_t - orig) @ v_ax)])
                try:
                    aff = dph.fit_uv_affine_2d(xy2, uv3)
                    if aff is not None:
                        aff_entry = (orig.copy(), u_ax.copy(), v_ax.copy(), aff)
                except Exception:
                    aff_entry = None
            tris.append(t_idx)
            tri_mat.append(mi)
            tri_aff.append(aff_entry)

    if not tris:
        return {
            "payload": {"materials": mats, "verts": [], "faces": []},
            "stats": {"prisms_built": 0, "final_tris": 0},
        }

    tri_arr = np.asarray(tris, dtype=np.int64)
    mat_arr = np.asarray(tri_mat, dtype=np.int64)
    p0 = v_loc[tri_arr[:, 0]]
    p1 = v_loc[tri_arr[:, 1]]
    p2 = v_loc[tri_arr[:, 2]]
    cr_all = np.cross(p1 - p0, p2 - p0)
    nl_all = np.linalg.norm(cr_all, axis=1)
    ok = nl_all > 1e-10
    n_all = np.zeros_like(cr_all)
    n_all[ok] = cr_all[ok] / nl_all[ok, None]
    cent = (p0 + p1 + p2) / 3.0

    # 2. Walkable interior probes & back-exposure on cleaned mesh
    c_clean = EmbreeCaster(v_loc.astype(np.float32), tri_arr.astype(np.int32))
    ok_c = _tri_geom(v_loc, tri_arr)[3]
    _c_front, c_back = compute_side_exposure(v_loc * IN_PER_M, tri_arr, ok_c, n_dirs=128)
    c_probe = EmbreeCaster((v_loc * IN_PER_M).astype(np.float32), tri_arr.astype(np.int32))
    probes_m = _build_walkable_probes(v_loc * IN_PER_M, tri_arr, ok_c, c_probe, bmax_l * IN_PER_M) / IN_PER_M
    probe_tree = cKDTree(probes_m) if len(probes_m) > 0 else None

    # 3. Probe inward depth per triangle (centroid + mid-corner + near-corner + edge-third rays along -n)
    n_tris = len(tri_arr)
    s_pts = np.stack(
        [
            cent,
            0.85 * p0 + 0.15 * cent,
            0.85 * p1 + 0.15 * cent,
            0.85 * p2 + 0.15 * cent,
            0.96 * p0 + 0.04 * cent,
            0.96 * p1 + 0.04 * cent,
            0.96 * p2 + 0.04 * cent,
            0.98 * ((2.0 * p0 + p1) / 3.0) + 0.02 * cent,
            0.98 * ((p0 + 2.0 * p1) / 3.0) + 0.02 * cent,
            0.98 * ((2.0 * p1 + p2) / 3.0) + 0.02 * cent,
            0.98 * ((p1 + 2.0 * p2) / 3.0) + 0.02 * cent,
            0.98 * ((2.0 * p2 + p0) / 3.0) + 0.02 * cent,
            0.98 * ((p2 + 2.0 * p0) / 3.0) + 0.02 * cent,
        ],
        axis=1,
    )
    hid, ht = c_clean.first_hit(
        (s_pts - 1e-3 * n_all[:, None, :]).reshape(-1, 3).astype(np.float32),
        np.broadcast_to(-n_all[:, None, :], (n_tris, 13, 3)).reshape(-1, 3).astype(np.float32),
    )
    hid = hid.reshape(n_tris, 13)
    ht = ht.reshape(n_tris, 13)

    mat_manis: dict[int, list[m3d.Manifold]] = collections.defaultdict(list)
    oid_to_mat: dict[int, int] = {}
    prisms_count = 0

    # Closed components retain their exact boundary regardless of material count.
    e2t_comp: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
    for ti, (a, b, c) in enumerate(tri_arr):
        ia, ib, ic = int(a), int(b), int(c)
        for x, y in ((ia, ib), (ib, ic), (ic, ia)):
            e2t_comp[(x, y) if x < y else (y, x)].append(ti)

    comp_vis = np.zeros(n_tris, dtype=bool)
    passthrough_mask = np.zeros(n_tris, dtype=bool)
    for start_t in range(n_tris):
        if comp_vis[start_t]:
            continue
        comp_tris: list[int] = []
        st = [start_t]
        comp_vis[start_t] = True
        while st:
            cur = st.pop()
            comp_tris.append(cur)
            ca, cb, cc = int(tri_arr[cur, 0]), int(tri_arr[cur, 1]), int(tri_arr[cur, 2])
            for x, y in ((ca, cb), (cb, cc), (cc, ca)):
                for nb in e2t_comp[(x, y) if x < y else (y, x)]:
                    if not comp_vis[nb]:
                        comp_vis[nb] = True
                        st.append(nb)

        c_arr = np.asarray(comp_tris, dtype=np.int64)
        if not bool(np.all(ok[c_arr])):
            continue
        comp_mats = set(int(mat_arr[ci]) for ci in comp_tris)
        ec_cnt: dict[tuple[int, int], int] = collections.Counter()
        for ci in comp_tris:
            ca, cb, cc = int(tri_arr[ci, 0]), int(tri_arr[ci, 1]), int(tri_arr[ci, 2])
            for x, y in ((ca, cb), (cb, cc), (cc, ca)):
                ec_cnt[(x, y) if x < y else (y, x)] += 1
        if not ec_cnt or any(cnt != 2 for cnt in ec_cnt.values()):
            continue

        ct = tri_arr[c_arr]
        c_pts = v_loc[np.unique(ct)]
        c_cent = c_pts.mean(axis=0)
        sv = float(
            np.sum(
                np.einsum(
                    "ij,ij->i",
                    v_loc[ct[:, 0]] - c_cent,
                    np.cross(v_loc[ct[:, 1]] - c_cent, v_loc[ct[:, 2]] - c_cent),
                )
            )
            / 6.0
        )
        if sv <= 1e-6:
            continue
        used_c, inv_c = np.unique(ct, return_inverse=True)
        comp_v = np.asarray(v_loc[used_c], dtype=np.float64)
        comp_t = inv_c.reshape(-1, 3).astype(np.uint64)
        c_mesh = m3d.Mesh64(vert_properties=comp_v, tri_verts=comp_t)
        c_mani = m3d.Manifold(c_mesh)
        if not c_mani.is_empty() and float(c_mani.volume()) > 1e-6:
            c_m_id = min(comp_mats)
            mat_manis[c_m_id].append(c_mani)
            prisms_count += 1
            passthrough_mask[c_arr] = True

    pos_to_tris: dict[tuple[int, int, int], list[int]] = collections.defaultdict(list)
    for t_idx in range(n_tris):
        if not ok[t_idx]:
            continue
        for k_v in range(3):
            pv = v_loc[int(tri_arr[t_idx, k_v])]
            vk = (
                int(round(float(pv[0]) * 1e4)),
                int(round(float(pv[1]) * 1e4)),
                int(round(float(pv[2]) * 1e4)),
            )
            pos_to_tris[vk].append(t_idx)

    for i in range(n_tris):
        if not ok[i] or passthrough_mask[i]:
            continue
        # Non-grazing bound from hitting rays + near-corner exit clamp + centroid opposing-wall measurement
        hit_ts = [
            float(ht[i, k]) + 1e-3
            for k in range(13)
            if int(hid[i, k]) >= 0 and int(hid[i, k]) != i
        ]
        corner_exit_ts = [
            float(ht[i, k]) + 1e-3
            for k in range(1, 7)
            if int(hid[i, k]) >= 0
            and int(hid[i, k]) != i
            and float(n_all[i] @ n_all[int(hid[i, k])]) < 0.5
        ]
        opposing_corner_ts = [
            float(ht[i, k]) + 1e-3
            for k in range(1, 7)
            if int(hid[i, k]) >= 0
            and int(hid[i, k]) != i
            and float(n_all[i] @ n_all[int(hid[i, k])]) < -0.15
            and 0.0011 < (float(ht[i, k]) + 1e-3) <= 0.012
        ]
        non_grazing = [t_m for t_m in hit_ts if t_m > 0.012] + [
            t_m for t_m in corner_exit_ts if 0.003 < t_m <= 0.012
        ]
        if non_grazing:
            best_max = min(float(max_core_depth_m), max(0.004, min(non_grazing) - 0.004))
        elif hit_ts:
            best_max = min(float(max_core_depth_m), max(0.004, max(hit_ts) - 0.004))
        else:
            best_max = float(max_core_depth_m)
        if opposing_corner_ts:
            best_max = min(best_max, max(0.002, min(opposing_corner_ts) - 0.0005))

        opp_ds: list[float] = []
        for k in range(4):
            h = int(hid[i, k])
            if h >= 0 and float(np.dot(n_all[i], n_all[h])) < -0.5:
                opp_ds.append(float(ht[i, k]) + 1e-3)
        if int(hid[i, 0]) >= 0 and float(np.dot(n_all[i], n_all[int(hid[i, 0])])) < -0.5:
            d_opp = float(ht[i, 0]) + 1e-3
        elif opp_ds:
            d_opp = float(np.median(opp_ds))
        else:
            d_opp = None

        if d_opp is not None:
            reach_frac = 0.70 if d_opp <= 0.35 else 0.65
            d_raw = min(max(reach_frac * d_opp, 0.015), best_max)
        else:
            d_raw = min(0.35, best_max)
        if c_back[i] > 0:
            d_raw = min(d_raw, 0.003)
        if d_raw >= 0.025:
            d_tier = min(math.floor(d_raw / 0.025) * 0.025, best_max)
            # Retain the computed reach when rounding alone would open a thin-wall gap.
            loses_overlap = d_opp is not None and d_raw > 0.5 * d_opp >= d_tier
            if d_tier >= 0.020 and not loses_overlap:
                d_raw = d_tier
        if probe_tree is not None and d_raw > 0.04:
            for frac in (0.5, 1.0):
                pd, _ = probe_tree.query(cent[i] - (frac * d_raw) * n_all[i])
                if float(pd) < 0.14:
                    d_raw = min(d_raw, max(0.004, frac * d_raw * 0.45))

        pts_i = np.stack([p0[i], p1[i], p2[i]], axis=0)
        acute_norms: list[list[np.ndarray]] = [[], [], []]
        for k_v in range(3):
            pk = pts_i[k_v]
            vk = (
                int(round(float(pk[0]) * 1e4)),
                int(round(float(pk[1]) * 1e4)),
                int(round(float(pk[2]) * 1e4)),
            )
            seen_nj: set[tuple[int, int, int]] = set()
            norms_k: list[np.ndarray] = []
            for j in pos_to_tris.get(vk, ()):
                if j == i or not ok[j]:
                    continue
                nj = n_all[j]
                if float(np.dot(n_all[i], nj)) >= -1e-4:
                    continue
                if float(np.dot(cent[j] - pk, n_all[i])) >= -1e-6:
                    continue
                if float(np.dot(cent[i] - pk, nj)) >= -1e-6:
                    continue
                nk_key = (
                    int(round(float(nj[0]) * 1e4)),
                    int(round(float(nj[1]) * 1e4)),
                    int(round(float(nj[2]) * 1e4)),
                )
                if nk_key not in seen_nj:
                    seen_nj.add(nk_key)
                    norms_k.append(nj)
            acute_norms[k_v] = norms_k

        def _project_back_pts(depth: float) -> np.ndarray:
            back_pts = pts_i - depth * n_all[i]
            for k_v in range(3):
                bk = back_pts[k_v]
                norms_k = acute_norms[k_v]
                pk = pts_i[k_v]
                for _ in range(4):
                    bk = np.minimum(np.maximum(bk, bmin_l), bmax_l)
                    for nj in norms_k:
                        ex = float(np.dot(bk - pk, nj))
                        if ex > 0.0:
                            bk = bk - ex * nj
                back_pts[k_v] = np.minimum(np.maximum(bk, bmin_l), bmax_l)
            return back_pts

        pm: m3d.Manifold | None = None
        depth_trials = [d_raw]
        if d_raw > 0.005:
            depth_trials.append(min(d_raw, 0.004))
        for d_try in depth_trials:
            if d_try < 3e-4:
                continue
            back_pts = _project_back_pts(d_try)
            inward_depths = (pts_i - back_pts) @ n_all[i]
            back_n = np.cross(back_pts[1] - back_pts[0], back_pts[2] - back_pts[0])
            if (
                float(inward_depths.min()) >= 1e-5
                and float(inward_depths.mean()) >= 1e-4
                and float(np.dot(back_n, n_all[i])) > 1e-10
            ):
                cand = _make_prism_manifold(
                    pts_i[0],
                    pts_i[1],
                    pts_i[2],
                    back_pts[0],
                    back_pts[1],
                    back_pts[2],
                    tag_original=False,
                )
                if (
                    cand is not None
                    and cand.status() == m3d.Error.NoError
                    and not cand.is_empty()
                    and float(cand.volume()) > 1e-9
                ):
                    pm = cand
                    break

        if pm is None and any(acute_norms):
            d_fallback = min(max(d_raw, 0.001), 0.002)
            bp_fb = np.minimum(np.maximum(pts_i - d_fallback * n_all[i], bmin_l), bmax_l)
            inw_fb = (pts_i - bp_fb) @ n_all[i]
            bn_fb = np.cross(bp_fb[1] - bp_fb[0], bp_fb[2] - bp_fb[0])
            if (
                float(inw_fb.min()) >= 1e-5
                and float(inw_fb.mean()) >= 1e-4
                and float(np.dot(bn_fb, n_all[i])) > 1e-10
            ):
                cand = _make_prism_manifold(
                    pts_i[0],
                    pts_i[1],
                    pts_i[2],
                    bp_fb[0],
                    bp_fb[1],
                    bp_fb[2],
                    tag_original=False,
                )
                if (
                    cand is not None
                    and cand.status() == m3d.Error.NoError
                    and not cand.is_empty()
                    and float(cand.volume()) > 1e-9
                ):
                    pm = cand

        if pm is None:
            # Bbox-flush single-sided sheet fallback: extrude strictly within [bmin_l, bmax_l]
            d_flip = 0.001
            for ax in range(3):
                c_ax = float(n_all[i, ax])
                if c_ax > 1e-6:
                    d_flip = min(d_flip, float(bmax_l[ax] - pts_i[:, ax].max()) / c_ax)
                elif c_ax < -1e-6:
                    d_flip = min(d_flip, float(pts_i[:, ax].min() - bmin_l[ax]) / (-c_ax))
            if d_flip >= 3e-4:
                front_pts = np.minimum(np.maximum(pts_i + d_flip * n_all[i], bmin_l), bmax_l)
                pm = _make_prism_manifold(
                    front_pts[0],
                    front_pts[1],
                    front_pts[2],
                    p0[i],
                    p1[i],
                    p2[i],
                    tag_original=False,
                )
        if pm is not None:
            mat_manis[int(mat_arr[i])].append(pm)
            prisms_count += 1

    per_mat_manis: list[m3d.Manifold] = []
    for m_id, m_list in sorted(mat_manis.items()):
        mm = _chunked_union(m_list, chunk_size=64)
        if mm is not None and not mm.is_empty():
            mm_orig = mm.as_original()
            oid_to_mat[int(mm_orig.original_id())] = int(m_id)
            per_mat_manis.append(mm_orig)

    cur_m = _chunked_union(per_mat_manis, chunk_size=32)
    if cur_m is None or cur_m.is_empty():
        return {
            "payload": {"materials": mats, "verts": [], "faces": []},
            "stats": {"prisms_built": prisms_count, "final_tris": 0},
        }

    cur_m, uv, ut, shell_stats = _extract_clean_positive_shells(cur_m, drop_fully_buried=True)
    source_uvs = []
    for f in clean_faces:
        values = f.get("uv")
        for k in range(1, len(f["v"]) - 1):
            idx = [int(f["v"][0]), int(f["v"][k]), int(f["v"][k + 1])]
            points = v_loc[idx]
            if np.linalg.norm(np.cross(points[1] - points[0], points[2] - points[0])) <= 1e-10:
                continue
            source_uvs.append([values[0], values[k], values[k + 1]]
                              if values is not None and len(values) == len(f["v"]) else None)
    uv, ut, source_ids, seam_stats = subdivide_shell(
        uv, ut, v_loc, tri_arr, mat_arr, source_uvs)
    final_ok = _tri_geom(uv, ut)[3]
    front, back = compute_side_exposure(uv * IN_PER_M, ut, final_ok, n_dirs=128)
    interior, _ = interior_visibility(uv * IN_PER_M, ut, final_ok)
    buried = int(np.where(final_ok, buried_cavity_mask(front + back, interior), True).sum())
    hull_stats = {**shell_stats, "hull_passes": 0,
                  "buried_before_fill": buried, "buried_after_fill": buried}

    uv_world = uv + center
    out_faces = []
    exact_hits = 0
    clean_tree = cKDTree(cent)
    uv_raw_n = np.cross(uv[ut[:, 1]] - uv[ut[:, 0]], uv[ut[:, 2]] - uv[ut[:, 0]])
    uv_len = np.linalg.norm(uv_raw_n, axis=1, keepdims=True)
    uv_normals = uv_raw_n / np.maximum(uv_len, 1e-12)
    k_cand = min(12, len(cent))
    for ti, (tri, source_id) in enumerate(zip(ut, source_ids)):
        matched = int(source_id)
        if matched < 0:
            _, cands = clean_tree.query(uv[tri].mean(axis=0), k=k_cand)
            cand_arr = [int(cands)] if k_cand == 1 or np.ndim(cands) == 0 else [int(c) for c in cands]
            tri_n = uv_normals[ti]
            matched = cand_arr[0]
            for c_idx in cand_arr:
                if float(tri_n @ n_all[c_idx]) > 0.7:
                    matched = c_idx
                    break
        else:
            exact_hits += 1
        aff_info = tri_aff[matched]
        points = uv[tri]
        if aff_info is not None:
            origin, u, v, affine = aff_info
            xy = np.column_stack(((points - origin) @ u, (points - origin) @ v))
            values = dph.eval_uv_affine_2d(xy, affine).tolist()
        else:
            values = None
        face = {"v": tri.tolist(), "m": int(mat_arr[matched])}
        if values is not None:
            face["uv"] = values
        out_faces.append(face)

    exact_pct = round(100.0 * exact_hits / max(len(out_faces), 1), 2)
    return {
        "payload": {
            "materials": mats,
            "verts": uv_world.tolist(),
            "faces": out_faces,
        },
        "stats": {
            "version": DIRECT_CORE_VERSION,
            "prisms_built": prisms_count,
            "exact_surface_mat_pct": exact_pct,
            "final_tris": len(out_faces),
            **hull_stats,
            **seam_stats,
        },
    }
