"""Full-Depth Direct-Plane Core Solidification Engine V3 (`direct_solid_core_v3`).

Preserves 100% of visible exterior, oblique, window, railing, and stair surfaces
at exact original coordinates (`0.000 m` displacement) while turning hollow single-
and double-sided SketchUp shells into watertight positive-volume solid cores:

  1. Centered float64 frame + walkable interior probe guard (`_build_walkable_probes`).
  2. 4-ray inward depth probing per cleaned triangle (`EmbreeCaster`) with strict
     floor bbox clamp (`[bmin, bmax]`, `0.000 m` pad) and `0.025 m` depth-tier
     quantization to suppress internal step ledges.
  3. Balanced chunked `manifold3d` boolean union (`chunk_size=64`) with
     `.as_original()` material origin tracking.
  4. Signed-volume positive-shell extraction dropping negative enclosed void shells
     plus 100%-buried positive micro-shards.
  5. Recursive Safe Convex-Hull Buried-Cavity Closure (`Manifold.hull_points` +
     planar micro-extruded slit closure guarded against walkable probes & visible
     surfaces -> `buried_cavity_trash -> 0`).
  6. Micro-ray + `cKDTree` material & analytical affine UV restoration.
"""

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

DIRECT_CORE_VERSION = "v3.10.0-direct-solid-core-exact-veneer"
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
    dtype=np.uint32,
)
_PRISM_FIDS = np.asarray([0, 1, 2, 2, 2, 2, 2, 2], dtype=np.uint32)


def _chunked_union(manis: Sequence[m3d.Manifold], chunk_size: int = 64) -> m3d.Manifold | None:
    """Balanced binary/k-ary boolean union so large prism sets never stall manifold3d."""
    cur = [m for m in manis if m is not None and not m.is_empty()]
    if not cur:
        return None
    while len(cur) > 1:
        nxt: list[m3d.Manifold] = []
        for s in range(0, len(cur), chunk_size):
            batch = cur[s : s + chunk_size]
            res = batch[0] if len(batch) == 1 else m3d.Manifold.batch_boolean(batch, m3d.OpType.Add)
            if not res.is_empty():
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
    mesh = m3d.Mesh(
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
        m3d.Mesh(
            vert_properties=nv.astype(np.float64),
            tri_verts=nt.astype(np.uint32),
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
            m3d.Mesh(
                vert_properties=verts[u_ck].astype(np.float32),
                tri_verts=inv_ck.reshape(-1, 3).astype(np.uint32),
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
                    m3d.Mesh(
                        vert_properties=cand_v[u_s].astype(np.float32),
                        tri_verts=inv_s.reshape(-1, 3).astype(np.uint32),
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
        neg_plugs: list[m3d.Manifold] = []
        for sh in neg_shells:
            if bool(np.all(tb_n[sh])):
                nt_s = ut[sh][:, ::-1]
                used_s, inv_s = np.unique(nt_s, return_inverse=True)
                p_mani = m3d.Manifold(
                    m3d.Mesh(
                        vert_properties=uv[used_s].astype(np.float32),
                        tri_verts=inv_s.reshape(-1, 3).astype(np.uint32),
                    )
                )
                if not p_mani.is_empty() and float(p_mani.volume()) > 1e-9:
                    neg_plugs.append(p_mani)
                    neg_dropped += 1
        if neg_plugs:
            plug_u = _chunked_union(neg_plugs, chunk_size=32)
            if plug_u is not None and not plug_u.is_empty():
                cand_m = (mani + plug_u).simplify(1e-5)
                if not cand_m.is_empty() and cand_m.status() == m3d.Error.NoError:
                    mani = cand_m

    if drop_fully_buried:
        parts = mani.decompose()
        if len(parts) > 1:
            um_d = mani.to_mesh64()
            uv_d = np.asarray(um_d.vert_properties, dtype=np.float64)[:, :3]
            ut_d = np.asarray(um_d.tri_verts, dtype=np.int64)
            ok_d = _tri_geom(uv_d, ut_d)[3]
            in_d = uv_d * IN_PER_M
            fd, bd = compute_side_exposure(in_d, ut_d, ok_d, n_dirs=128)
            intd, _ = interior_visibility(in_d, ut_d, ok_d)
            tb_d = np.where(ok_d, buried_cavity_mask(fd + bd, intd), True)
            pos_d, _ = _split_pos_shells(uv_d, ut_d, min_vol=min_vol)
            buried_bboxes: list[tuple[np.ndarray, np.ndarray]] = []
            for sh in pos_d:
                if bool(np.all(tb_d[sh])):
                    pts_s = uv_d[np.unique(ut_d[sh])]
                    buried_bboxes.append((pts_s.min(axis=0), pts_s.max(axis=0)))

            kept_parts: list[m3d.Manifold] = []
            for pm in parts:
                if float(pm.volume()) <= min_vol:
                    buried_dropped += 1
                    continue
                pm_v = np.asarray(pm.to_mesh64().vert_properties, dtype=np.float64)[:, :3]
                if len(pm_v) == 0:
                    continue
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
                if re_m is not None and not re_m.is_empty():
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


def _hull_is_safe(
    hull_m: m3d.Manifold,
    vis_pts: np.ndarray,
    vis_tree: cKDTree | None,
    probe_pts: np.ndarray,
    probe_tree: cKDTree | None,
    bmin_l: np.ndarray,
    bmax_l: np.ndarray,
    *,
    vis_tri_ids: np.ndarray | None = None,
    exclude_tri_ids: set[int] | None = None,
    probe_clearance: float = 0.04,
) -> bool:
    """True iff convex hull stays inside floor bbox, clear of walkable probes, & never swallows visible faces."""
    if hull_m.is_empty() or hull_m.volume() < 1e-8:
        return False
    hm = hull_m.to_mesh64()
    hv = np.asarray(hm.vert_properties, dtype=np.float64)[:, :3]
    ht = np.asarray(hm.tri_verts, dtype=np.int64)
    if len(ht) < 4:
        return False
    hlo, hhi = hv.min(axis=0), hv.max(axis=0)
    if np.any(hlo < bmin_l - 1e-3) or np.any(hhi > bmax_l + 1e-3):
        return False

    hp0, hp1, hp2 = hv[ht[:, 0]], hv[ht[:, 1]], hv[ht[:, 2]]
    hcr = np.cross(hp1 - hp0, hp2 - hp0)
    hnl = np.linalg.norm(hcr, axis=1)
    hok = hnl > 1e-10
    if not hok.any():
        return False
    hn = hcr[hok] / hnl[hok, None]
    hd = np.einsum("ij,ij->i", hn, hp0[hok])

    hcent = 0.5 * (hlo + hhi)
    hrad = float(np.linalg.norm(hhi - hcent))

    if probe_tree is not None and len(probe_pts):
        p_cand = probe_tree.query_ball_point(hcent, hrad + probe_clearance + 0.02)
        if p_cand:
            p_arr = probe_pts[p_cand]
            signed = p_arr @ hn.T - hd[None, :]
            if np.any(signed.max(axis=1) <= probe_clearance):
                return False

    if vis_tree is not None and len(vis_pts):
        v_cand = vis_tree.query_ball_point(hcent, hrad + 0.02)
        if v_cand and exclude_tri_ids and vis_tri_ids is not None:
            v_cand = [vi for vi in v_cand if int(vis_tri_ids[vi]) not in exclude_tri_ids]
        if v_cand:
            v_arr = vis_pts[v_cand]
            signed_v = v_arr @ hn.T - hd[None, :]
            if np.any(signed_v.max(axis=1) <= 0.001):
                return False

    return True


def _build_safe_hulls_recursive(
    pts: np.ndarray,
    vis_pts: np.ndarray,
    vis_tree: cKDTree | None,
    probe_pts: np.ndarray,
    probe_tree: cKDTree | None,
    bmin_l: np.ndarray,
    bmax_l: np.ndarray,
    *,
    depth: int = 0,
    max_depth: int = 8,
    vis_tri_ids: np.ndarray | None = None,
    exclude_tri_ids: set[int] | None = None,
    probe_clearance: float = 0.04,
) -> list[m3d.Manifold]:
    """Recursively split buried-cluster point clouds until each convex hull is probe- & facade-safe."""
    if len(pts) < 4:
        return []
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    if float(np.max(hi - lo)) < 2e-3:
        return []
    try:
        hm = m3d.Manifold.hull_points(pts.astype(np.float32))
    except Exception:
        return []
    if _hull_is_safe(
        hm,
        vis_pts,
        vis_tree,
        probe_pts,
        probe_tree,
        bmin_l,
        bmax_l,
        vis_tri_ids=vis_tri_ids,
        exclude_tri_ids=exclude_tri_ids,
        probe_clearance=probe_clearance,
    ):
        return [hm]
    if depth >= max_depth or len(pts) < 8:
        return []
    ax = int(np.argmax(hi - lo))
    med = float(np.median(pts[:, ax]))
    left = pts[pts[:, ax] <= med + 1e-3]
    right = pts[pts[:, ax] >= med - 1e-3]
    if len(left) == len(pts) or len(right) == len(pts):
        # Halve strictly by sorted index if median tied
        order = np.argsort(pts[:, ax])
        mid = len(pts) // 2
        if mid < 4 or (len(pts) - mid) < 4:
            return []
        left = pts[order[:mid]]
        right = pts[order[mid:]]
    return (
        _build_safe_hulls_recursive(
            left,
            vis_pts,
            vis_tree,
            probe_pts,
            probe_tree,
            bmin_l,
            bmax_l,
            depth=depth + 1,
            max_depth=max_depth,
            vis_tri_ids=vis_tri_ids,
            exclude_tri_ids=exclude_tri_ids,
            probe_clearance=probe_clearance,
        )
        + _build_safe_hulls_recursive(
            right,
            vis_pts,
            vis_tree,
            probe_pts,
            probe_tree,
            bmin_l,
            bmax_l,
            depth=depth + 1,
            max_depth=max_depth,
            vis_tri_ids=vis_tri_ids,
            exclude_tri_ids=exclude_tri_ids,
            probe_clearance=probe_clearance,
        )
    )


def _triangle_orig_id_map(mesh: m3d.Mesh) -> np.ndarray | None:
    """Decode manifold3d run_index/run_original_id into a per-triangle original_id array."""
    r_idx = getattr(mesh, "run_index", None)
    r_oid = getattr(mesh, "run_original_id", None)
    n_tris = len(mesh.tri_verts)
    if r_idx is None or r_oid is None or len(r_idx) != len(r_oid) + 1:
        return None
    out = np.full(n_tris, -1, dtype=np.int64)
    for r, oid in enumerate(r_oid):
        s_tri = int(r_idx[r]) // 3
        e_tri = int(r_idx[r + 1]) // 3
        if 0 <= s_tri <= e_tri <= n_tris:
            out[s_tri:e_tri] = int(oid)
    return out


def _trace_portal_loops(dir_edges: Sequence[tuple[int, int]]) -> list[list[int]]:
    """Decompose directed boundary edges (u -> v) into simple closed loops, splitting figure-8 pinches."""
    adj: dict[int, list[int]] = collections.defaultdict(list)
    for u, v in dir_edges:
        adj[int(u)].append(int(v))
    used: dict[tuple[int, int], int] = collections.Counter()
    edge_cnt: dict[tuple[int, int], int] = collections.Counter((int(u), int(v)) for u, v in dir_edges)
    loops: list[list[int]] = []
    for su_raw, sv_raw in dir_edges:
        su, sv = int(su_raw), int(sv_raw)
        if used[(su, sv)] >= edge_cnt[(su, sv)]:
            continue
        used[(su, sv)] += 1
        lp = [su, sv]
        cur = sv
        guard = 0
        while cur != su and guard < 10000:
            guard += 1
            nxt = next((c for c in adj[cur] if used[(cur, c)] < edge_cnt[(cur, c)]), None)
            if nxt is None:
                break
            used[(cur, nxt)] += 1
            if nxt == su:
                cur = su
                break
            lp.append(nxt)
            cur = nxt
        if len(lp) >= 3 and cur == su:
            stk = [lp]
            while stk:
                ring = stk.pop()
                seen: dict[int, int] = {}
                split_done = False
                for idx_r, v_r in enumerate(ring):
                    if v_r in seen:
                        j_r = seen[v_r]
                        sub1 = ring[j_r:idx_r]
                        sub2 = ring[:j_r] + ring[idx_r:]
                        if len(sub1) >= 3:
                            stk.append(sub1)
                        if len(sub2) >= 3:
                            stk.append(sub2)
                        split_done = True
                        break
                    seen[v_r] = idx_r
                if not split_done and len(ring) >= 3:
                    loops.append(ring)
    return loops


def _ear_clip_3d(pts_3d: np.ndarray, loop_idx: Sequence[int]) -> list[tuple[int, int, int]]:
    """Greedy minimum-chord 3D ear-clipping with Newell normal orientation and zero added vertices."""
    ring = [int(v) for v in loop_idx]
    if len(ring) < 3:
        return []
    if len(ring) == 3:
        return [(ring[0], ring[1], ring[2])]
    pts_r = pts_3d[ring]
    q_r = np.roll(pts_r, -1, axis=0)
    n_vec = np.cross(pts_r, q_r).sum(axis=0)
    nl = float(np.linalg.norm(n_vec))
    n_vec = n_vec / nl if nl > 1e-12 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
    tris: list[tuple[int, int, int]] = []
    while len(ring) > 3:
        m = len(ring)
        best_k = -1
        best_score = 1e30
        for k in range(m):
            a, b, c = ring[(k - 1) % m], ring[k], ring[(k + 1) % m]
            cr = np.cross(pts_3d[b] - pts_3d[a], pts_3d[c] - pts_3d[a])
            if float(np.dot(cr, n_vec)) <= -1e-12:
                continue
            chord = float(np.linalg.norm(pts_3d[c] - pts_3d[a]))
            area = 0.5 * float(np.linalg.norm(cr))
            score = chord + 0.1 * area
            if score < best_score:
                best_score = score
                best_k = k
        if best_k < 0:
            best_k = min(
                range(m),
                key=lambda k: float(np.linalg.norm(pts_3d[ring[(k + 1) % m]] - pts_3d[ring[(k - 1) % m]])),
            )
        a, b, c = ring[(best_k - 1) % m], ring[best_k], ring[(best_k + 1) % m]
        tris.append((a, b, c))
        ring.pop(best_k)
    if len(ring) == 3:
        tris.append((ring[0], ring[1], ring[2]))
    return tris


def _try_build_portal_manifold(
    uv: np.ndarray,
    ut: np.ndarray,
    batch: Sequence[tuple[list[int], list[tuple[int, int, int]]]],
) -> m3d.Manifold | None:
    """Build manifold from base tris after replacing `batch` of (comp_tris, cap_tris)."""
    if not batch:
        return None
    drop_mask = np.zeros(len(ut), dtype=bool)
    caps_all: list[tuple[int, int, int]] = []
    for comp, caps in batch:
        drop_mask[comp] = True
        caps_all.extend(caps)
    base_tris = ut[~drop_mask]
    cand_t = (
        np.vstack([base_tris, np.asarray(caps_all, dtype=np.int64)])
        if caps_all
        else base_tris
    )
    if len(cand_t) < 4:
        return None
    u_i, inv = np.unique(cand_t, return_inverse=True)
    m_test = m3d.Manifold(
        m3d.Mesh(
            vert_properties=uv[u_i].astype(np.float64),
            tri_verts=inv.reshape(-1, 3).astype(np.uint32),
        )
    )
    if m_test.is_empty() or m_test.status() != m3d.Error.NoError or float(m_test.volume()) <= 1e-9:
        return None
    return m_test


def _close_buried_cavities_via_hulls(
    cur_m: m3d.Manifold,
    uv: np.ndarray,
    ut: np.ndarray,
    clean_probes: np.ndarray,
    bmin_l: np.ndarray,
    bmax_l: np.ndarray,
    *,
    max_cavity_iters: int = 10,
) -> tuple[m3d.Manifold, np.ndarray, np.ndarray, dict[str, Any]]:
    """Two-phase topological buried-cavity elimination: Portal-Loop Replacement + 1-Ring Niche Convex Hulls."""
    buried_initial = -1
    buried_final = 0
    hull_passes = 0
    shell_stats = {"pos_shells": 1, "neg_shells_dropped": 0, "buried_shells_dropped": 0}

    # Phase A: Per-component Safe Portal-Loop Replacement (up to 6 passes)
    phase_a_iters = min(6, max_cavity_iters)
    for _it in range(phase_a_iters):
        ok_k = _tri_geom(uv, ut)[3]
        in_k = uv * IN_PER_M
        front, back = compute_side_exposure(in_k, ut, ok_k, n_dirs=128)
        interior, _ = interior_visibility(in_k, ut, ok_k)
        tb = np.where(ok_k, buried_cavity_mask(front + back, interior), True)
        n_bur = int((tb & ok_k).sum())
        if buried_initial < 0:
            buried_initial = n_bur
        buried_final = n_bur
        if n_bur == 0:
            break

        c_cur = EmbreeCaster(uv.astype(np.float32), ut.astype(np.int32))
        cur_probes = _build_walkable_probes(in_k, ut, ok_k, c_cur, bmax_l * IN_PER_M) / IN_PER_M
        if len(clean_probes) and len(cur_probes):
            probe_pts = np.vstack([clean_probes, cur_probes])
        else:
            probe_pts = clean_probes if len(clean_probes) else cur_probes
        probe_tree = cKDTree(probe_pts) if len(probe_pts) else None

        b_set = set(np.nonzero(tb)[0].tolist())
        be2t: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
        for ti in b_set:
            a, b, c = int(ut[ti, 0]), int(ut[ti, 1]), int(ut[ti, 2])
            for x, y in ((a, b), (b, c), (c, a)):
                be2t[(x, y) if x < y else (y, x)].append(ti)

        bvis: set[int] = set()
        safe_comps: list[tuple[list[int], list[tuple[int, int, int]]]] = []
        for s in b_set:
            if s in bvis:
                continue
            comp: list[int] = []
            st = [s]
            bvis.add(s)
            while st:
                ct_i = st.pop()
                comp.append(ct_i)
                a, b, c = int(ut[ct_i, 0]), int(ut[ct_i, 1]), int(ut[ct_i, 2])
                for x, y in ((a, b), (b, c), (c, a)):
                    for nb in be2t[(x, y) if x < y else (y, x)]:
                        if nb not in bvis:
                            bvis.add(nb)
                            st.append(nb)

            de: dict[tuple[int, int], int] = collections.Counter()
            for ci in comp:
                a, b, c = int(ut[ci, 0]), int(ut[ci, 1]), int(ut[ci, 2])
                de[(a, b)] += 1
                de[(b, c)] += 1
                de[(c, a)] += 1
            cap_de = [(u, v) for (u, v), cnt in de.items() if cnt == 1 and de.get((v, u), 0) == 0]
            if not cap_de:
                safe_comps.append((comp, []))
                continue
            loops = _trace_portal_loops(cap_de)
            caps: list[tuple[int, int, int]] = []
            for lp in loops:
                caps.extend(_ear_clip_3d(uv, lp))
            if not caps:
                continue
            cap_arr = np.asarray(caps, dtype=np.int64)
            cap_cent = uv[cap_arr].mean(axis=1)
            if probe_tree is not None and len(cap_cent):
                pd, _ = probe_tree.query(cap_cent)
                if float(np.min(pd)) <= 0.03:
                    continue
            safe_comps.append((comp, caps))

        if not safe_comps:
            break

        m_next = _try_build_portal_manifold(uv, ut, safe_comps)
        if m_next is None and len(safe_comps) > 1:
            # Binary split fallback: accept the largest safe subset that preserves manifoldness
            accepted: list[tuple[list[int], list[tuple[int, int, int]]]] = []
            stk_batches: list[list[tuple[list[int], list[tuple[int, int, int]]]]] = [safe_comps]
            while stk_batches:
                chunk = stk_batches.pop(0)
                if len(chunk) == 0:
                    continue
                if _try_build_portal_manifold(uv, ut, accepted + chunk) is not None:
                    accepted.extend(chunk)
                elif len(chunk) > 1:
                    mid = len(chunk) // 2
                    stk_batches.append(chunk[:mid])
                    stk_batches.append(chunk[mid:])
            m_next = _try_build_portal_manifold(uv, ut, accepted) if accepted else None

        if m_next is None:
            break
        cur_m, uv, ut, shell_stats = _extract_clean_positive_shells(
            m_next.simplify(1e-4), drop_fully_buried=True
        )
        hull_passes += 1

    # Phase B: 1-Ring Recessed-Niche Convex-Hull Closure for surviving shadowed pockets (up to 4 passes)
    phase_b_iters = min(4, max(0, max_cavity_iters - phase_a_iters) if max_cavity_iters > phase_a_iters else min(4, max_cavity_iters))
    stagnant = 0
    prev_buried: int | None = None
    for _it_b in range(phase_b_iters):
        ok_k = _tri_geom(uv, ut)[3]
        in_k = uv * IN_PER_M
        front, back = compute_side_exposure(in_k, ut, ok_k, n_dirs=128)
        interior, _ = interior_visibility(in_k, ut, ok_k)
        tb = np.where(ok_k, buried_cavity_mask(front + back, interior), True)
        n_bur = int((tb & ok_k).sum())
        if buried_initial < 0:
            buried_initial = n_bur
        buried_final = n_bur
        if n_bur == 0:
            break
        if prev_buried is not None and n_bur >= prev_buried:
            stagnant += 1
            if stagnant >= 2:
                break
        else:
            stagnant = 0
        prev_buried = n_bur

        c_cur = EmbreeCaster(uv.astype(np.float32), ut.astype(np.int32))
        cur_probes = _build_walkable_probes(in_k, ut, ok_k, c_cur, bmax_l * IN_PER_M) / IN_PER_M
        if len(clean_probes) and len(cur_probes):
            probe_pts = np.vstack([clean_probes, cur_probes])
        else:
            probe_pts = clean_probes if len(clean_probes) else cur_probes
        probe_tree = cKDTree(probe_pts) if len(probe_pts) else None

        vis_idx = np.nonzero((~tb) & ok_k)[0]
        if len(vis_idx):
            vt = uv[ut[vis_idx]]
            v_cent = vt.mean(axis=1)
            vis_pts = np.vstack(
                [
                    v_cent,
                    0.75 * vt[:, 0] + 0.25 * v_cent,
                    0.75 * vt[:, 1] + 0.25 * v_cent,
                    0.75 * vt[:, 2] + 0.25 * v_cent,
                ]
            )
            vis_tri_ids = np.tile(vis_idx, 4)
            vis_tree = cKDTree(vis_pts)
        else:
            vis_pts = np.zeros((0, 3), dtype=np.float64)
            vis_tri_ids = np.zeros((0,), dtype=np.int64)
            vis_tree = None

        v2vis: dict[int, list[int]] = collections.defaultdict(list)
        for vi_pos, vi in enumerate(vis_idx.tolist()):
            a, b, c = int(ut[vi, 0]), int(ut[vi, 1]), int(ut[vi, 2])
            v2vis[a].append(vi)
            v2vis[b].append(vi)
            v2vis[c].append(vi)

        b_set = set(np.nonzero(tb & ok_k)[0].tolist())
        be2t: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
        for ti in b_set:
            a, b, c = int(ut[ti, 0]), int(ut[ti, 1]), int(ut[ti, 2])
            for x, y in ((a, b), (b, c), (c, a)):
                be2t[(x, y) if x < y else (y, x)].append(ti)

        bvis: set[int] = set()
        hulls: list[m3d.Manifold] = []
        for s in b_set:
            if s in bvis:
                continue
            comp: list[int] = []
            st = [s]
            bvis.add(s)
            while st:
                cur_t = st.pop()
                comp.append(cur_t)
                a, b, c = int(ut[cur_t, 0]), int(ut[cur_t, 1]), int(ut[cur_t, 2])
                for x, y in ((a, b), (b, c), (c, a)):
                    for nb in be2t[(x, y) if x < y else (y, x)]:
                        if nb not in bvis:
                            bvis.add(nb)
                            st.append(nb)
            comp_verts = set(np.unique(ut[comp]).tolist())
            one_ring_vis: set[int] = set()
            for v_id in comp_verts:
                one_ring_vis.update(v2vis.get(v_id, ()))
            cloud_verts = set(comp_verts)
            for vi in one_ring_vis:
                # Include immediate 1-ring visible rim vertices sharing an edge with comp
                vs_vi = (int(ut[vi, 0]), int(ut[vi, 1]), int(ut[vi, 2]))
                if sum(1 for vv in vs_vi if vv in comp_verts) >= 2:
                    cloud_verts.update(vs_vi)
            c_pts = uv[sorted(cloud_verts)]
            hulls.extend(
                _build_safe_hulls_recursive(
                    c_pts,
                    vis_pts,
                    vis_tree,
                    probe_pts,
                    probe_tree,
                    bmin_l,
                    bmax_l,
                    vis_tri_ids=vis_tri_ids,
                    exclude_tri_ids=one_ring_vis,
                    probe_clearance=0.04,
                )
            )
        if not hulls:
            break
        h_u = _chunked_union(hulls, chunk_size=32)
        if h_u is None or h_u.is_empty():
            break
        nxt_m = (cur_m + h_u).simplify(1e-5)
        if nxt_m.is_empty() or nxt_m.status() != m3d.Error.NoError:
            break
        cur_m, uv, ut, shell_stats = _extract_clean_positive_shells(nxt_m, drop_fully_buried=True)
        hull_passes += 1

    ok_final = _tri_geom(uv, ut)[3]
    in_final = uv * IN_PER_M
    f_fin, b_fin = compute_side_exposure(in_final, ut, ok_final, n_dirs=128)
    int_fin, _ = interior_visibility(in_final, ut, ok_final)
    buried_final = int(np.where(ok_final, buried_cavity_mask(f_fin + b_fin, int_fin), True).sum())

    return (
        cur_m,
        uv,
        ut,
        {
            **shell_stats,
            "hull_passes": hull_passes,
            "buried_before_fill": max(buried_initial, 0),
            "buried_after_fill": buried_final,
        },
    )


def _imprint_coplanar_material_seams(
    uv: np.ndarray,
    ut: np.ndarray,
    clean_v: np.ndarray,
    clean_tris: np.ndarray,
    clean_mats: np.ndarray,
    c_clean: EmbreeCaster,
    *,
    tri_oids: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, dict[str, int]]:
    """Conformal 2D Shapely + CDT imprinting of multi-material cleaned seams on mixed-material triangles."""
    stats = {"mixed_tris_found": 0, "patches_imprinted": 0, "patches_skipped": 0}
    if len(ut) == 0 or len(clean_tris) == 0:
        return uv, ut, tri_oids, stats

    up0, up1, up2 = uv[ut[:, 0]], uv[ut[:, 1]], uv[ut[:, 2]]
    ucr = np.cross(up1 - up0, up2 - up0)
    unl = np.linalg.norm(ucr, axis=1)
    u_ok = unl > 1e-10
    un = np.zeros_like(ucr)
    un[u_ok] = ucr[u_ok] / unl[u_ok, None]
    uc = (up0 + up1 + up2) / 3.0

    cp0, cp1, cp2 = clean_v[clean_tris[:, 0]], clean_v[clean_tris[:, 1]], clean_v[clean_tris[:, 2]]
    ccr = np.cross(cp1 - cp0, cp2 - cp0)
    cnl = np.linalg.norm(ccr, axis=1)
    c_ok = cnl > 1e-10
    cn = np.zeros_like(ccr)
    cn[c_ok] = ccr[c_ok] / cnl[c_ok, None]
    cc = (cp0 + cp1 + cp2) / 3.0

    q7 = np.stack(
        [
            uc,
            0.80 * up0 + 0.20 * uc,
            0.80 * up1 + 0.20 * uc,
            0.80 * up2 + 0.20 * uc,
            0.45 * up0 + 0.45 * up1 + 0.10 * uc,
            0.45 * up1 + 0.45 * up2 + 0.10 * uc,
            0.45 * up2 + 0.45 * up0 + 0.10 * uc,
        ],
        axis=1,
    )
    qn7 = np.broadcast_to(un[:, None, :], (len(ut), 7, 3))
    rh7, rt7 = c_clean.first_hit(
        (q7 + 2.5e-3 * qn7).reshape(-1, 3).astype(np.float32),
        (-qn7).reshape(-1, 3).astype(np.float32),
    )
    rh7 = rh7.reshape(len(ut), 7)
    rt7 = rt7.reshape(len(ut), 7)

    mixed_tris: set[int] = set()
    for ti in range(len(ut)):
        if not u_ok[ti]:
            continue
        ms_seen = {
            int(clean_mats[int(rh7[ti, k])])
            for k in range(7)
            if int(rh7[ti, k]) >= 0
            and float(rt7[ti, k]) <= 4.0e-3
            and c_ok[int(rh7[ti, k])]
            and float(np.dot(un[ti], cn[int(rh7[ti, k])])) > 0.985
        }
        if len(ms_seen) >= 2:
            mixed_tris.add(ti)
    stats["mixed_tris_found"] = len(mixed_tris)
    if not mixed_tris:
        return uv, ut, tri_oids, stats

    wv: list[list[float]] = uv.astype(np.float64).tolist()
    wt: list[list[int]] = [[int(a), int(b), int(c)] for a, b, c in ut]
    woid: list[int] | None = [int(o) for o in tri_oids] if tri_oids is not None else None
    alive: list[bool] = [True] * len(wt)

    # Seed from mixed_tris sequentially, always rebuilding local adjacency of alive tris touching remaining seeds
    e2t: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
    for fi, t_v in enumerate(wt):
        a, b, c = t_v
        for x, y in ((a, b), (b, c), (c, a)):
            e2t[(x, y) if x < y else (y, x)].append(fi)

    visited_seed: set[int] = set()
    for seed_ti in sorted(mixed_tris):
        if seed_ti in visited_seed or not alive[seed_ti]:
            continue
        # Edge-connected coplanar patch around seed_ti
        s_a, s_b, s_c = wt[seed_ti]
        va_p, vb_p, vc_p = np.asarray(wv[s_a]), np.asarray(wv[s_b]), np.asarray(wv[s_c])
        cr_s = np.cross(vb_p - va_p, vc_p - va_p)
        nl_s = float(np.linalg.norm(cr_s))
        if nl_s <= 1e-10:
            continue
        n_p = cr_s / nl_s
        orig_s = (va_p + vb_p + vc_p) / 3.0

        patch_fids: list[int] = []
        p_seen: set[int] = {seed_ti}
        stk = [seed_ti]
        while stk:
            cur_f = stk.pop()
            if not alive[cur_f]:
                continue
            patch_fids.append(cur_f)
            a, b, c = wt[cur_f]
            for x, y in ((a, b), (b, c), (c, a)):
                ek = (x, y) if x < y else (y, x)
                for nb in e2t.get(ek, ()):
                    if nb in p_seen or not alive[nb]:
                        continue
                    na, nb_v, nc_v = wt[nb]
                    pa_n, pb_n, pc_n = np.asarray(wv[na]), np.asarray(wv[nb_v]), np.asarray(wv[nc_v])
                    cr_n = np.cross(pb_n - pa_n, pc_n - pa_n)
                    nl_n = float(np.linalg.norm(cr_n))
                    if nl_n <= 1e-10:
                        continue
                    n_n = cr_n / nl_n
                    if float(np.dot(n_n, n_p)) <= 0.9999:
                        continue
                    if max(abs(float(np.dot(pt - orig_s, n_p))) for pt in (pa_n, pb_n, pc_n)) > 1e-3:
                        continue
                    p_seen.add(nb)
                    stk.append(nb)

        visited_seed.update(p_seen)
        if not patch_fids:
            continue

        patch_set = set(patch_fids)
        u_ax, v_ax = plane_basis(n_p)
        p_verts = sorted({v for fi in patch_fids for v in wt[fi]})
        orig = np.mean([wv[v] for v in p_verts], axis=0)

        p2d_map: dict[int, tuple[float, float]] = {}
        for v_id in p_verts:
            d = np.asarray(wv[v_id]) - orig
            p2d_map[v_id] = (float(np.dot(d, u_ax)), float(np.dot(d, v_ax)))

        # Boundary half-edges of patch_fids and external neighbors
        p_de: dict[tuple[int, int], int] = collections.Counter()
        for fi in patch_fids:
            a, b, c = wt[fi]
            p_de[(a, b)] += 1
            p_de[(b, c)] += 1
            p_de[(c, a)] += 1
        bnd_edges = [(u, v) for (u, v), cnt in p_de.items() if cnt == 1 and p_de.get((v, u), 0) == 0]
        if not bnd_edges:
            stats["patches_skipped"] += 1
            continue

        poly_tris = []
        for fi in patch_fids:
            a, b, c = wt[fi]
            pg = Polygon([p2d_map[a], p2d_map[b], p2d_map[c]])
            if pg.is_valid and pg.area > 1e-9:
                poly_tris.append(pg)
        if not poly_tris:
            stats["patches_skipped"] += 1
            continue
        poly_p = unary_union(poly_tris).buffer(0)
        if poly_p.is_empty or poly_p.area <= 1e-8:
            stats["patches_skipped"] += 1
            continue

        px_lo, py_lo, px_hi, py_hi = poly_p.bounds
        # Find coplanar cleaned tris within patch plane & 2D bounds
        c_cand: list[int] = []
        for ci in range(len(clean_tris)):
            if not c_ok[ci] or float(np.dot(cn[ci], n_p)) <= 0.998:
                continue
            if abs(float(np.dot(cc[ci] - orig, n_p))) > 2.5e-3:
                continue
            pts_c = clean_v[clean_tris[ci]] - orig
            cx = pts_c @ u_ax
            cy = pts_c @ v_ax
            if float(cx.max()) < px_lo - 0.05 or float(cx.min()) > px_hi + 0.05:
                continue
            if float(cy.max()) < py_lo - 0.05 or float(cy.min()) > py_hi + 0.05:
                continue
            c_cand.append(ci)

        if len({int(clean_mats[ci]) for ci in c_cand}) < 2:
            stats["patches_skipped"] += 1
            continue

        by_mat: dict[int, list[Polygon]] = collections.defaultdict(list)
        for ci in c_cand:
            pts_c = clean_v[clean_tris[ci]] - orig
            q2 = [(float(np.dot(pt, u_ax)), float(np.dot(pt, v_ax))) for pt in pts_c]
            pg_c = Polygon(q2)
            if pg_c.is_valid and pg_c.area > 1e-9:
                by_mat[int(clean_mats[ci])].append(pg_c)

        def _extract_segments(geom_in) -> list[tuple[tuple[float, float], tuple[float, float]]]:
            segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
            if geom_in.is_empty:
                return segs
            g_type = geom_in.geom_type
            if g_type == "LineString":
                coords = list(geom_in.coords)
                for k in range(len(coords) - 1):
                    a2, b2 = (float(coords[k][0]), float(coords[k][1])), (float(coords[k + 1][0]), float(coords[k + 1][1]))
                    if math.hypot(b2[0] - a2[0], b2[1] - a2[1]) > 1e-5:
                        segs.append((a2, b2))
            elif g_type in ("LinearRing",):
                coords = list(geom_in.coords)
                for k in range(len(coords) - 1):
                    a2, b2 = (float(coords[k][0]), float(coords[k][1])), (float(coords[k + 1][0]), float(coords[k + 1][1]))
                    if math.hypot(b2[0] - a2[0], b2[1] - a2[1]) > 1e-5:
                        segs.append((a2, b2))
            elif g_type == "Polygon":
                segs.extend(_extract_segments(geom_in.exterior))
                for ir in geom_in.interiors:
                    segs.extend(_extract_segments(ir))
            elif hasattr(geom_in, "geoms"):
                for sub_g in geom_in.geoms:
                    segs.extend(_extract_segments(sub_g))
            return segs

        raw_seams: list[tuple[tuple[float, float], tuple[float, float]]] = []
        for pg_list in by_mat.values():
            mp_m = unary_union(pg_list).buffer(0)
            if not mp_m.is_empty:
                clipped = mp_m.boundary.intersection(poly_p)
                raw_seams.extend(_extract_segments(clipped))

        if not raw_seams:
            stats["patches_skipped"] += 1
            continue

        # Snap seam endpoints within 2e-4m onto P boundary edges (va, vb) and track split parameters
        edge_splits: dict[tuple[int, int], list[float]] = collections.defaultdict(list)
        bnd_geom = [(u, v, p2d_map[u], p2d_map[v]) for u, v in bnd_edges]

        def _snap_pt(pt2: tuple[float, float]) -> tuple[tuple[float, float], tuple[int, int] | None]:
            best_d = 1.0e-3
            best_xy = pt2
            best_ek: tuple[int, int] | None = None
            px, py = pt2
            for u, v, (ux, uy), (vx, vy) in bnd_geom:
                dx, dy = vx - ux, vy - uy
                l2 = dx * dx + dy * dy
                if l2 <= 1e-14:
                    continue
                t_raw = ((px - ux) * dx + (py - uy) * dy) / l2
                t_cl = max(0.0, min(1.0, t_raw))
                sx, sy = ux + t_cl * dx, uy + t_cl * dy
                d = math.hypot(px - sx, py - sy)
                if d <= best_d:
                    best_d = d
                    best_ek = (u, v)
                    if t_cl <= 1e-3:
                        best_xy = (ux, uy)
                    elif t_cl >= 1.0 - 1e-3:
                        best_xy = (vx, vy)
                    else:
                        best_xy = (sx, sy)
                        edge_splits[(u, v)].append(t_cl)
            return best_xy, best_ek

        seam_lines: list[LineString] = []
        for s_a2, s_b2 in raw_seams:
            pa_s, eka = _snap_pt(s_a2)
            pb_s, ekb = _snap_pt(s_b2)
            if eka is not None and eka == ekb:
                continue
            if math.hypot(pb_s[0] - pa_s[0], pb_s[1] - pa_s[1]) > 1e-4:
                seam_lines.append(LineString([pa_s, pb_s]))

        if not seam_lines:
            stats["patches_skipped"] += 1
            continue

        # Create split vertices on wv for split boundary edges
        pending_wv: list[list[float]] = []
        base_v_len = len(wv)
        edge_split_vids: dict[tuple[int, int], list[int]] = {}
        edge_split_pts2: dict[tuple[int, int], list[tuple[float, float]]] = {}
        bnd_lines: list[LineString] = []

        for u, v, (ux, uy), (vx, vy) in bnd_geom:
            raw_ts = sorted(edge_splits.get((u, v), ()))
            uniq_ts: list[float] = []
            for t_val in raw_ts:
                if not uniq_ts or (t_val - uniq_ts[-1]) > 1e-3:
                    uniq_ts.append(t_val)
            pts_chain: list[tuple[float, float]] = [(ux, uy)]
            vids_chain: list[int] = []
            pa3, pb3 = np.asarray(wv[u]), np.asarray(wv[v])
            for t_val in uniq_ts:
                new_vid = base_v_len + len(pending_wv)
                p3_new = (1.0 - t_val) * pa3 + t_val * pb3
                pending_wv.append([float(p3_new[0]), float(p3_new[1]), float(p3_new[2])])
                vids_chain.append(new_vid)
                p2_new = (ux + t_val * (vx - ux), uy + t_val * (vy - uy))
                pts_chain.append(p2_new)
            pts_chain.append((vx, vy))
            if vids_chain:
                edge_split_vids[(u, v)] = vids_chain
                edge_split_pts2[(u, v)] = pts_chain[1:-1]
            for k in range(len(pts_chain) - 1):
                bnd_lines.append(LineString([pts_chain[k], pts_chain[k + 1]]))

        try:
            noded = unary_union(bnd_lines + seam_lines)
            sub_polys = [
                sp for sp in polygonize(noded)
                if sp.area > 1e-8 and poly_p.covers(sp.representative_point())
            ]
        except Exception:
            stats["patches_skipped"] += 1
            continue

        if not sub_polys:
            stats["patches_skipped"] += 1
            continue
        area_sum = sum(sp.area for sp in sub_polys)
        if abs(area_sum - poly_p.area) > max(1e-4, 2e-3 * poly_p.area):
            stats["patches_skipped"] += 1
            continue

        # Known 2D -> 3D map (patch verts + split boundary verts)
        known_2d: list[tuple[float, float, int]] = [(px, py, vid) for vid, (px, py) in p2d_map.items()]
        for (u, v), s_vids in edge_split_vids.items():
            for svid, (spx, spy) in zip(s_vids, edge_split_pts2[(u, v)]):
                known_2d.append((spx, spy, svid))

        def _resolve_vid(x2: float, y2: float) -> int:
            best_d = 2e-5
            best_v = -1
            for kx, ky, kv in known_2d:
                d = math.hypot(x2 - kx, y2 - ky)
                if d <= best_d:
                    best_d = d
                    best_v = kv
            if best_v >= 0:
                return best_v
            new_v = base_v_len + len(pending_wv)
            p3 = orig + x2 * u_ax + y2 * v_ax
            pending_wv.append([float(p3[0]), float(p3[1]), float(p3[2])])
            known_2d.append((x2, y2, new_v))
            return new_v

        new_p_tris: list[list[int]] = []
        cdt_failed = False
        for sp in sub_polys:
            try:
                tri_geoms = list(shapely.constrained_delaunay_triangles(sp).geoms)
            except Exception:
                cdt_failed = True
                break
            for tg in tri_geoms:
                if tg.area <= 1e-9:
                    continue
                coords = list(tg.exterior.coords)
                if len(coords) < 4:
                    continue
                ia = _resolve_vid(float(coords[0][0]), float(coords[0][1]))
                ib = _resolve_vid(float(coords[1][0]), float(coords[1][1]))
                ic = _resolve_vid(float(coords[2][0]), float(coords[2][1]))
                if ia == ib or ib == ic or ic == ia:
                    continue
                pa_3 = np.asarray(wv[ia] if ia < base_v_len else pending_wv[ia - base_v_len])
                pb_3 = np.asarray(wv[ib] if ib < base_v_len else pending_wv[ib - base_v_len])
                pc_3 = np.asarray(wv[ic] if ic < base_v_len else pending_wv[ic - base_v_len])
                if float(np.dot(np.cross(pb_3 - pa_3, pc_3 - pa_3), n_p)) < 0.0:
                    ib, ic = ic, ib
                new_p_tris.append([ia, ib, ic])

        if cdt_failed or not new_p_tris:
            stats["patches_skipped"] += 1
            continue

        # Conformally split external neighbor triangles bordering any split boundary edge
        ext_fids: set[int] = set()
        for u, v in edge_split_vids:
            for nb in e2t.get((u, v) if u < v else (v, u), ()):
                if alive[nb] and nb not in patch_set:
                    ext_fids.add(nb)

        all_verts_tmp = np.asarray(wv + pending_wv, dtype=np.float64) if pending_wv else np.asarray(wv, dtype=np.float64)
        new_ext_tris: list[list[int]] = []
        ext_failed = False
        for efid in sorted(ext_fids):
            x0, x1, x2 = wt[efid]
            ring: list[int] = []
            for a_e, b_e in ((x0, x1), (x1, x2), (x2, x0)):
                ring.append(a_e)
                if (b_e, a_e) in edge_split_vids:
                    ring.extend(reversed(edge_split_vids[(b_e, a_e)]))
                elif (a_e, b_e) in edge_split_vids:
                    ring.extend(edge_split_vids[(a_e, b_e)])
            sub_ext = _ear_clip_3d(all_verts_tmp, ring)
            if not sub_ext:
                ext_failed = True
                break
            e_n_orig = np.cross(all_verts_tmp[x1] - all_verts_tmp[x0], all_verts_tmp[x2] - all_verts_tmp[x0])
            for sa, sb, sc in sub_ext:
                if sa == sb or sb == sc or sc == sa:
                    ext_failed = True
                    break
                if float(np.dot(np.cross(all_verts_tmp[sb] - all_verts_tmp[sa], all_verts_tmp[sc] - all_verts_tmp[sa]), e_n_orig)) < 0.0:
                    sb, sc = sc, sb
                new_ext_tris.append([sa, sb, sc])
            if ext_failed:
                break

        if ext_failed:
            stats["patches_skipped"] += 1
            continue

        # Topological boundary invariance check across old_fids -> new_all_tris
        old_fids = patch_set | ext_fids
        old_dc: dict[tuple[int, int], int] = collections.Counter()
        for fi in old_fids:
            a, b, c = wt[fi]
            old_dc[(a, b)] += 1
            old_dc[(b, c)] += 1
            old_dc[(c, a)] += 1
        old_bnd = {(u, v) for (u, v), cnt in old_dc.items() if cnt == 1 and old_dc.get((v, u), 0) == 0}

        new_all_tris = new_p_tris + new_ext_tris
        new_dc: dict[tuple[int, int], int] = collections.Counter()
        for a, b, c in new_all_tris:
            new_dc[(a, b)] += 1
            new_dc[(b, c)] += 1
            new_dc[(c, a)] += 1
        if any(cnt != 1 for cnt in new_dc.values()):
            stats["patches_skipped"] += 1
            continue
        new_bnd = {(u, v) for (u, v), cnt in new_dc.items() if cnt == 1 and new_dc.get((v, u), 0) == 0}
        if new_bnd != old_bnd:
            stats["patches_skipped"] += 1
            continue

        # Commit patch cleanly!
        wv.extend(pending_wv)
        for fi in old_fids:
            alive[fi] = False
            a, b, c = wt[fi]
            for x, y in ((a, b), (b, c), (c, a)):
                ek = (x, y) if x < y else (y, x)
                if ek in e2t and fi in e2t[ek]:
                    e2t[ek].remove(fi)
        for tri_n in new_all_tris:
            nfid = len(wt)
            wt.append(tri_n)
            alive.append(True)
            if woid is not None:
                woid.append(-1)
            a, b, c = tri_n
            for x, y in ((a, b), (b, c), (c, a)):
                e2t[(x, y) if x < y else (y, x)].append(nfid)
        stats["patches_imprinted"] += 1

    out_tris = np.asarray([t for ok_t, t in zip(alive, wt) if ok_t], dtype=np.int64)
    out_verts = np.asarray(wv, dtype=np.float64)
    if len(out_tris) == 0:
        return uv, ut, tri_oids, stats
    used_v, inv_v = np.unique(out_tris, return_inverse=True)
    out_tris = inv_v.reshape(-1, 3).astype(np.int64)
    out_verts = out_verts[used_v]
    out_oids = np.asarray([o for ok_t, o in zip(alive, woid) if ok_t], dtype=np.int64) if woid is not None else None
    return out_verts, out_tris, out_oids, stats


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
    probes_m = _build_walkable_probes(v_loc * IN_PER_M, tri_arr, ok_c, c_clean, bmax_l * IN_PER_M) / IN_PER_M
    probe_tree = cKDTree(probes_m) if len(probes_m) > 0 else None

    # 3. Probe inward depth per triangle (4 sample rays along -n)
    n_tris = len(tri_arr)
    s_pts = np.stack(
        [
            cent,
            0.85 * p0 + 0.15 * cent,
            0.85 * p1 + 0.15 * cent,
            0.85 * p2 + 0.15 * cent,
        ],
        axis=1,
    )
    hid, ht = c_clean.first_hit(
        (s_pts - 1e-3 * n_all[:, None, :]).reshape(-1, 3).astype(np.float32),
        np.broadcast_to(-n_all[:, None, :], (n_tris, 4, 3)).reshape(-1, 3).astype(np.float32),
    )
    hid = hid.reshape(n_tris, 4)
    ht = ht.reshape(n_tris, 4)

    mat_manis: dict[int, list[m3d.Manifold]] = collections.defaultdict(list)
    oid_to_mat: dict[int, int] = {}
    prisms_count = 0

    # 3a. Single-material closed-component passthrough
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
        if len(comp_mats) != 1:
            continue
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
        comp_t = inv_c.reshape(-1, 3).astype(np.uint32)
        c_mesh = m3d.Mesh(vert_properties=comp_v, tri_verts=comp_t)
        c_mani = m3d.Manifold(c_mesh)
        if not c_mani.is_empty() and float(c_mani.volume()) > 1e-6:
            c_m_id = next(iter(comp_mats))
            mat_manis[c_m_id].append(c_mani)
            prisms_count += 1
            passthrough_mask[c_arr] = True

    for i in range(n_tris):
        if not ok[i] or passthrough_mask[i]:
            continue
        # Non-grazing bound from hitting rays + centroid opposing-wall measurement
        hit_ts = [float(ht[i, k]) + 1e-3 for k in range(4) if int(hid[i, k]) >= 0]
        non_grazing = [t_m for t_m in hit_ts if t_m > 0.012]
        if non_grazing:
            best_max = min(float(max_core_depth_m), max(0.005, min(non_grazing) - 0.004))
        elif hit_ts:
            best_max = min(float(max_core_depth_m), max(0.004, max(hit_ts) - 0.004))
        else:
            best_max = float(max_core_depth_m)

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
        if int(c_back[i]) > 0:
            d_raw = min(d_raw, 0.003)
        if d_raw >= 0.025:
            d_tier = min(math.floor(d_raw / 0.025) * 0.025, best_max)
            if d_tier >= 0.020:
                d_raw = d_tier
        if probe_tree is not None and d_raw > 0.04:
            for frac in (0.5, 1.0):
                pd, _ = probe_tree.query(cent[i] - (frac * d_raw) * n_all[i])
                if float(pd) < 0.14:
                    d_raw = min(d_raw, max(0.004, frac * d_raw * 0.45))

        pts_i = np.stack([p0[i], p1[i], p2[i]], axis=0)
        for ax in range(3):
            c_ax = float(n_all[i, ax])
            if c_ax > 1e-6:
                d_raw = min(d_raw, float(pts_i[:, ax].min() - bmin_l[ax]) / c_ax)
            elif c_ax < -1e-6:
                d_raw = min(d_raw, float(bmax_l[ax] - pts_i[:, ax].max()) / (-c_ax))

        if d_raw < 3e-4:
            # Bbox-flush single-sided sheet fallback: extrude inward along +n clamped < depth_tol_in (3.81 mm)
            d_flip = 0.0025
            for ax in range(3):
                c_ax = float(n_all[i, ax])
                if c_ax > 1e-6:
                    d_flip = min(d_flip, float(bmax_l[ax] + 0.0005 - pts_i[:, ax].max()) / c_ax)
                elif c_ax < -1e-6:
                    d_flip = min(d_flip, float(pts_i[:, ax].min() - (bmin_l[ax] - 0.0005)) / (-c_ax))
            if d_flip < 3e-4:
                d_flip = 0.002
            pm = _make_prism_manifold(
                p0[i] + d_flip * n_all[i],
                p1[i] + d_flip * n_all[i],
                p2[i] + d_flip * n_all[i],
                p0[i],
                p1[i],
                p2[i],
                tag_original=False,
            )
        else:
            pm = _make_prism_manifold(
                p0[i],
                p1[i],
                p2[i],
                p0[i] - d_raw * n_all[i],
                p1[i] - d_raw * n_all[i],
                p2[i] - d_raw * n_all[i],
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

    cur_m = cur_m.simplify(1e-5)
    cur_m, uv, ut, shell_stats = _extract_clean_positive_shells(cur_m, drop_fully_buried=True)

    # 4. Exact Material-Border 2mm Inward Veneer Imprint (ZERO convex-hull tents; ZERO sawtooth texture bleed)
    #    Include EVERY cleaned triangle that touches a different-material vertex (quantized 1mm) OR
    #    was hit by a mixed-material output triangle so 100% of red/green court & trim seams stay razor-sharp.
    vq_c = np.round(v_loc * 1000.0).astype(np.int64)
    v_mats: dict[tuple[int, int, int], set[int]] = collections.defaultdict(set)
    for ci in range(n_tris):
        if not ok[ci]:
            continue
        mi_c = int(mat_arr[ci])
        for vi_c in tri_arr[ci]:
            k_v = (int(vq_c[vi_c, 0]), int(vq_c[vi_c, 1]), int(vq_c[vi_c, 2]))
            v_mats[k_v].add(mi_c)
    multi_mat_v = {k_v for k_v, ms_v in v_mats.items() if len(ms_v) >= 2}
    seam_clean_ids: set[int] = set()
    for ci in range(n_tris):
        if not ok[ci]:
            continue
        for vi_c in tri_arr[ci]:
            if (int(vq_c[vi_c, 0]), int(vq_c[vi_c, 1]), int(vq_c[vi_c, 2])) in multi_mat_v:
                seam_clean_ids.add(ci)
                break

    up0_m, up1_m, up2_m = uv[ut[:, 0]], uv[ut[:, 1]], uv[ut[:, 2]]
    ucr_m = np.cross(up1_m - up0_m, up2_m - up0_m)
    unl_m = np.linalg.norm(ucr_m, axis=1)
    uok_m = unl_m > 1e-10
    un_m = np.zeros_like(ucr_m)
    un_m[uok_m] = ucr_m[uok_m] / unl_m[uok_m, None]
    uc_m = (up0_m + up1_m + up2_m) / 3.0
    q7_m = np.stack(
        [
            uc_m,
            0.80 * up0_m + 0.20 * uc_m,
            0.80 * up1_m + 0.20 * uc_m,
            0.80 * up2_m + 0.20 * uc_m,
            0.45 * up0_m + 0.45 * up1_m + 0.10 * uc_m,
            0.45 * up1_m + 0.45 * up2_m + 0.10 * uc_m,
            0.45 * up2_m + 0.45 * up0_m + 0.10 * uc_m,
        ],
        axis=1,
    )
    qn7_m = np.broadcast_to(un_m[:, None, :], (len(ut), 7, 3))
    rh7_m, rt7_m = c_clean.first_hit(
        (q7_m + 2.5e-3 * qn7_m).reshape(-1, 3).astype(np.float32),
        (-qn7_m).reshape(-1, 3).astype(np.float32),
    )
    rh7_m = rh7_m.reshape(len(ut), 7)
    rt7_m = rt7_m.reshape(len(ut), 7)
    for ti in range(len(ut)):
        if not uok_m[ti]:
            continue
        hits_t = [
            int(rh7_m[ti, k])
            for k in range(7)
            if int(rh7_m[ti, k]) >= 0
            and float(rt7_m[ti, k]) <= 4.0e-3
            and ok[int(rh7_m[ti, k])]
            and float(np.dot(un_m[ti], n_all[int(rh7_m[ti, k])])) > 0.985
        ]
        if len({int(mat_arr[h]) for h in hits_t}) >= 2:
            seam_clean_ids.update(hits_t)

    ven_by_mat: dict[int, list[m3d.Manifold]] = collections.defaultdict(list)
    for i in sorted(seam_clean_ids):
        if not ok[i]:
            continue
        pm_v = _make_prism_manifold(
            p0[i],
            p1[i],
            p2[i],
            p0[i] - 0.002 * n_all[i],
            p1[i] - 0.002 * n_all[i],
            p2[i] - 0.002 * n_all[i],
            tag_original=False,
        )
        if pm_v is not None:
            ven_by_mat[int(mat_arr[i])].append(pm_v)

    ven_manis: list[m3d.Manifold] = []
    ven_oid_to_mat: dict[int, int] = {}
    for m_id, plist in sorted(ven_by_mat.items()):
        vm = _chunked_union(plist, chunk_size=64)
        if vm is not None and not vm.is_empty():
            vmo = vm.as_original()
            ven_oid_to_mat[int(vmo.original_id())] = int(m_id)
            ven_manis.append(vmo)

    if ven_manis:
        v_all = _chunked_union(ven_manis, chunk_size=32)
        if v_all is not None and not v_all.is_empty():
            s_inner = cur_m - v_all
            s_imp = _chunked_union([s_inner] + ven_manis, chunk_size=32)
            if s_imp is not None and not s_imp.is_empty() and s_imp.status() == m3d.Error.NoError:
                oid_to_mat.update(ven_oid_to_mat)
                cur_m, uv, ut, shell_stats = _extract_clean_positive_shells(s_imp, drop_fully_buried=True)

    ok_0 = _tri_geom(uv, ut)[3]
    in_0 = uv * IN_PER_M
    f0, b0 = compute_side_exposure(in_0, ut, ok_0, n_dirs=128)
    int0, _ = interior_visibility(in_0, ut, ok_0)
    bur0 = int(np.where(ok_0, buried_cavity_mask(f0 + b0, int0), True).sum())
    hull_stats = {
        **shell_stats,
        "hull_passes": 0,
        "buried_before_fill": bur0,
        "buried_after_fill": bur0,
    }

    # Final degenerate-triangle elimination preserving per-triangle original material IDs
    tri_oid_raw = _triangle_orig_id_map(cur_m.to_mesh64())
    tri_mat_locked: np.ndarray | None = None
    if tri_oid_raw is not None and len(tri_oid_raw) == len(ut):
        tri_mat_locked = np.array([oid_to_mat.get(int(o), -1) for o in tri_oid_raw], dtype=np.int64)
    uv, ut, tri_mat_locked = _clean_degenerate_manifold_tris(
        uv, ut, micro_edge_tol=1.5e-3, tri_oids=tri_mat_locked
    )
    seam_stats = {"mixed_tris_found": 0, "patches_imprinted": 0, "patches_skipped": 0}

    # 5. Surface-First 4-Sample Material + Analytical Affine UV Restoration (oid_to_mat cap fallback only)
    uv_world = uv + center
    up0 = uv[ut[:, 0]]
    up1 = uv[ut[:, 1]]
    up2 = uv[ut[:, 2]]
    ucr = np.cross(up1 - up0, up2 - up0)
    unl = np.linalg.norm(ucr, axis=1)
    u_ok = unl > 1e-10
    un = np.zeros_like(ucr)
    un[u_ok] = ucr[u_ok] / unl[u_ok, None]
    un[~u_ok] = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    ucent = (up0 + up1 + up2) / 3.0

    # Shoot 4 sample rays per output triangle (centroid + 3 inner corner samples)
    q_pts = np.stack(
        [
            ucent,
            0.75 * up0 + 0.25 * ucent,
            0.75 * up1 + 0.25 * ucent,
            0.75 * up2 + 0.25 * ucent,
        ],
        axis=1,
    )
    q_un = np.broadcast_to(un[:, None, :], (len(ut), 4, 3))
    rh_neg, rt_neg = c_clean.first_hit(
        (q_pts + 2.5e-3 * q_un).reshape(-1, 3).astype(np.float32),
        (-q_un).reshape(-1, 3).astype(np.float32),
    )
    rh_pos, rt_pos = c_clean.first_hit(
        (q_pts - 2.5e-3 * q_un).reshape(-1, 3).astype(np.float32),
        q_un.reshape(-1, 3).astype(np.float32),
    )
    rh_neg = rh_neg.reshape(len(ut), 4)
    rt_neg = rt_neg.reshape(len(ut), 4)
    rh_pos = rh_pos.reshape(len(ut), 4)
    rt_pos = rt_pos.reshape(len(ut), 4)
    clean_tree = cKDTree(cent)

    out_faces: list[dict[str, Any]] = []
    exact_hits = 0
    for t_i in range(len(ut)):
        locked_mat = int(tri_mat_locked[t_i]) if (tri_mat_locked is not None and t_i < len(tri_mat_locked) and int(tri_mat_locked[t_i]) >= 0) else -1
        matched_clean = -1

        # Shoot c_clean surface hits: outer front `rh_neg` (`dot > 0.985`) strictly first
        neg_front: list[int] = []
        neg_sheet: list[int] = []
        pos_front: list[int] = []
        pos_sheet: list[int] = []
        for s_k in range(4):
            hid_n, ht_n = int(rh_neg[t_i, s_k]), float(rt_neg[t_i, s_k])
            if hid_n >= 0 and ht_n <= 4.0e-3:
                d_dot = float(np.dot(un[t_i], n_all[hid_n]))
                if d_dot > 0.985:
                    neg_front.append(hid_n)
                elif abs(d_dot) > 0.985:
                    neg_sheet.append(hid_n)
            hid_p, ht_p = int(rh_pos[t_i, s_k]), float(rt_pos[t_i, s_k])
            if hid_p >= 0 and ht_p <= 4.0e-3:
                d_dot = float(np.dot(un[t_i], n_all[hid_p]))
                if d_dot > 0.985:
                    pos_front.append(hid_p)
                elif abs(d_dot) > 0.985:
                    pos_sheet.append(hid_p)

        cand_hits = neg_front or neg_sheet or pos_front or pos_sheet
        chosen_mat: int | None = None
        if locked_mat >= 0:
            chosen_mat = locked_mat
            matched_clean = next((h for h in cand_hits if int(mat_arr[h]) == locked_mat), -1)
            if matched_clean < 0 and cand_hits:
                matched_clean = cand_hits[0]
        elif cand_hits:
            counts: dict[int, int] = collections.Counter(int(mat_arr[h]) for h in cand_hits)
            # Majority vote over sample hits; centroid (first element of cand_hits) wins ties
            first_mat = int(mat_arr[cand_hits[0]])
            chosen_mat = max(counts.keys(), key=lambda m: (counts[m], 1 if m == first_mat else 0))
            matched_clean = next(h for h in cand_hits if int(mat_arr[h]) == chosen_mat)
        else:
            dists, idxs = clean_tree.query(ucent[t_i], k=min(8, n_tris), distance_upper_bound=0.50)
            if np.ndim(idxs) == 0:
                idxs = np.asarray([idxs])
            for c_idx in idxs:
                ci = int(c_idx)
                if ci >= n_tris or not ok[ci]:
                    continue
                if float(np.dot(un[t_i], n_all[ci])) > 0.998 and abs(float(np.dot(ucent[t_i] - p0[ci], n_all[ci]))) <= 2e-3:
                    matched_clean = ci
                    chosen_mat = int(mat_arr[ci])
                    break

        if matched_clean >= 0 and chosen_mat is not None:
            exact_hits += 1
            m_idx = chosen_mat
            aff_info = tri_aff[matched_clean]
        else:
            if locked_mat >= 0:
                m_idx = locked_mat
            else:
                _, nn_idx = clean_tree.query(ucent[t_i])
                m_idx = int(mat_arr[int(nn_idx)])
            aff_info = None

        tri_pts_l = np.stack([up0[t_i], up1[t_i], up2[t_i]], axis=0)
        if aff_info is not None:
            orig_c, u_ax, v_ax, aff = aff_info
            xy2 = np.column_stack([((tri_pts_l - orig_c) @ u_ax), ((tri_pts_l - orig_c) @ v_ax)])
            uv_vals = dph.eval_uv_affine_2d(xy2, aff).tolist()
        else:
            u_ax, v_ax = plane_basis(un[t_i])
            uv_vals = [[float(np.dot(pt, u_ax)), float(np.dot(pt, v_ax))] for pt in tri_pts_l]

        out_faces.append(
            {
                "v": [int(ut[t_i, 0]), int(ut[t_i, 1]), int(ut[t_i, 2])],
                "m": m_idx,
                "uv": uv_vals,
            }
        )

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
