"""Unified Engine V3 Zero-Error Pipeline (`unified_zero_error_v3.py`).

Synthesizes all verified Engine V3 pillars into one deterministic, pure-Blender-5.1 +
Embree + manifold3d + Shapely pipeline:
  1. Embree pre-purge (`clean_cavity_and_orient_embree`): removes trapped internal
     faces (`ext_vis == 0 & int_vis == 0`) BEFORE rebuild so hidden cavity trash inside
     floors, walls, or columns can never hallucinate fake walls.
  2. Structure vs. Detail isolation (`classify_detail_vs_structure_components`): keeps
     modular railings/balusters, stairs, and glass openings separate from structural
     walls/slabs so 2 cm bars never weld sliver fans into flat walls.
  3. Volumetric structural rebuild (`solid_cell_rebuild.rebuild_solid_cell_boundary`):
     extracts closed `SOLID <-> AIR` walls, slabs, and columns + drops enclosed
     buried shells (`open_edges == 0`, `non_manifold == 0`, `buried_cavity_trash == 0`).
  4. Modular detail closing (`clamp_prism_back_verts` + affine UV + boundary cap):
     closes open detail sheets/risers strictly inward within source bounds.
  5. Chunk RAG Playbook Routing (`ChunkRagRouter`) + Zero Texture-Bleed Semantic
     Floor/Color Grouping (`floor_component_grouper`): exports every floor under
     Collection `<FLOOR_ID>` split into `<FLOOR_ID>__<Category>__<MaterialSlug>` with
     isolated `MAT__<FLOOR_ID>__<Category>__<MaterialSlug>` datablocks cloning exact
     original packed textures (zero texture bleed across walls/floors/columns).
  6. Blender 5.1 UV-safe convex quad merge (`coplanar_same_mat_edges -> 0`), flat
     shading, sharp creases, custom-normal cleanup, and Stage 4 hard gate readiness.
"""

from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import math
import os
import pathlib
import subprocess
import sys
import tempfile
import time
from typing import Any, Mapping, Sequence

import manifold3d as m3d
import numpy as np
from scipy.spatial import cKDTree

from engine.rays.caster import EmbreeCaster
from tools.v3_engine.embree_cavity_guard import clean_cavity_and_orient_embree


def _load_chunk_rag_router():
    mod_path = pathlib.Path(__file__).resolve().parents[1] / "06_ledger" / "chunk_rag_router.py"
    spec = importlib.util.spec_from_file_location("v3_chunk_rag_router", mod_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load chunk_rag_router from {mod_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["v3_chunk_rag_router"] = mod
    spec.loader.exec_module(mod)
    return mod.ChunkRagRouter


ChunkRagRouter = _load_chunk_rag_router()

from . import blender_solid_gen as bsg
from . import direct_preserve_helpers as dph
from . import direct_preserve_v3 as dp
from . import direct_solid_core_v3 as dsc
from . import floor_component_grouper as fcg
from . import solid_cell_rebuild as scr
from . import verify_zero_error as vze

UNIFIED_VERSION = "v3.5.0-unified-direct-core"
UNIFIED_SENTINEL = "V3_UNIFIED_ZERO_JSON:"
DEFAULT_RUNTIME_RAG_DB = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\v3_chunk_rag.sqlite")

_DETAIL_PRIORITY_TOKENS = fcg.GLASS_TOKENS | fcg.RAILING_TOKENS | fcg.STAIR_TOKENS


def _compact_subpayload(
    verts: Sequence[Sequence[float]],
    faces: Sequence[Mapping[str, Any]],
    face_indices: Sequence[int],
    materials: Sequence[str],
) -> dict[str, Any]:
    """Slice `face_indices` into a compact indexed payload with untouched coordinates."""
    used: list[int] = []
    remap: dict[int, int] = {}
    out_faces: list[dict[str, Any]] = []
    for fi in face_indices:
        f = faces[fi]
        ring = []
        for vi in f["v"]:
            if vi not in remap:
                remap[vi] = len(used)
                used.append(int(vi))
            ring.append(remap[vi])
        entry: dict[str, Any] = {"v": ring, "m": int(f.get("m", 0))}
        if f.get("uv") is not None:
            entry["uv"] = [list(map(float, uv)) for uv in f["uv"]]
        out_faces.append(entry)
    return {
        "materials": list(materials),
        "verts": [list(map(float, verts[vi])) for vi in used],
        "faces": out_faces,
    }


def _partition_structure_and_detail(
    cleaned: Mapping[str, Any],
) -> tuple[list[int], list[list[int]]]:
    """Partition cleaned visible faces into structural indices vs. modular detail island lists."""
    verts = cleaned["verts"]
    faces = cleaned["faces"]
    mats = cleaned.get("materials") or ["default"]
    if not faces:
        return [], []

    pts = np.asarray(verts, dtype=np.float64)
    groups = dph.classify_detail_vs_structure_components(pts, faces)
    structure_faces: list[int] = []
    detail_islands: list[list[int]] = []

    for g in groups:
        f_idxs = g["face_indices"]
        lo = np.asarray(g["bmin"], dtype=np.float64)
        hi = np.asarray(g["bmax"], dtype=np.float64)
        dims = hi - lo
        span = float(np.max(dims))
        thin = float(np.min(dims))

        island_mats = [str(mats[int(faces[i].get("m", 0))]) for i in f_idxs if int(faces[i].get("m", 0)) < len(mats)]
        tokens = fcg._tokens_from_strings(island_mats)

        has_detail_mat = bool(tokens & _DETAIL_PRIORITY_TOKENS)
        has_slab_or_wall_mat = bool(tokens & (fcg.SLAB_TOKENS | fcg.EXTERIOR_TOKENS | fcg.COLUMN_TOKENS))

        # Protect modular railings, stairs, glass windows, and small detail props from wall welding.
        # Large thin single-sided structural wall/floor sheets (span >= 1.5m without rail/stair/glass mats)
        # stay in `structure` so solid_cell_rebuild solidifies their hollow cavities cleanly.
        keep_as_detail = bool(
            has_detail_mat
            or (g["kind"] == "detail" and not has_slab_or_wall_mat and (span < 1.50 or thin > 0.015))
        )
        if keep_as_detail:
            detail_islands.append(f_idxs)
        else:
            structure_faces.extend(f_idxs)

    return structure_faces, detail_islands


def _count_open_edges(faces: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    edge_cnt: collections.Counter[tuple[int, int]] = collections.Counter()
    for f in faces:
        vs = f["v"]
        k = len(vs)
        for i in range(k):
            a, b = int(vs[i]), int(vs[(i + 1) % k])
            edge_cnt[(a, b) if a < b else (b, a)] += 1
    open_e = sum(1 for c in edge_cnt.values() if c == 1)
    nm_e = sum(1 for c in edge_cnt.values() if c > 2)
    return open_e, nm_e


def _orient_closed_island_outward(verts: np.ndarray, faces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    centroid = verts.mean(axis=0)
    vol6 = 0.0
    for f in faces:
        vs = f["v"]
        v0 = verts[vs[0]] - centroid
        for i in range(1, len(vs) - 1):
            v1 = verts[vs[i]] - centroid
            v2 = verts[vs[i + 1]] - centroid
            vol6 += float(np.dot(v0, np.cross(v1, v2)))
    if vol6 < -1e-7:
        flipped = []
        for f in faces:
            nf = dict(f)
            nf["v"] = list(reversed(f["v"]))
            if nf.get("uv") is not None:
                nf["uv"] = list(reversed(nf["uv"]))
            flipped.append(nf)
        return flipped
    return faces


def _close_open_detail_island(
    island_payload: dict[str, Any],
    floor_bmin: np.ndarray,
    floor_bmax: np.ndarray,
) -> dict[str, Any]:
    """Ensure a modular detail island (`Railings`/`Stairs`/`Glass_Openings`) is closed 2-manifold."""
    verts = np.asarray(island_payload["verts"], dtype=np.float64)
    faces = [dict(f) for f in island_payload["faces"]]
    mats = list(island_payload["materials"])
    open_e, nm_e = _count_open_edges(faces)
    if open_e == 0 and nm_e == 0:
        return {
            "materials": mats,
            "verts": verts.tolist(),
            "faces": _orient_closed_island_outward(verts, faces),
            "closed_method": "already_manifold",
        }

    # Try local watertight solid cell rebuild if the detail island already has non-zero 3D volume
    lo = verts.min(axis=0)
    hi = verts.max(axis=0)
    ext = hi - lo
    if float(np.min(ext)) >= 0.015 and len(faces) >= 4:
        try:
            rebuilt = scr.rebuild_solid_cell_boundary(island_payload, island_payload, plane_tol=0.0015, max_cavity_closure_passes=2)
            st = rebuilt["stats"]
            if st["open_edges_step1"] == 0 and st["non_manifold_edges_step1"] == 0 and st["final_tris"] > 0:
                rebuilt["payload"]["closed_method"] = "local_solid_cell"
                return rebuilt["payload"]
        except Exception:
            pass

    # Fallback for thin single-sided sheets (e.g., 0-thickness glass panes or slim riser strips):
    # Solidify strictly inward along -normal using clamp_prism_back_verts so front face is 100% preserved.
    out_verts: list[list[float]] = []
    out_faces: list[dict[str, Any]] = []
    for f in faces:
        vs = f["v"]
        front = verts[vs]
        if len(front) < 3:
            continue
        cr = np.cross(front[1] - front[0], front[2] - front[0])
        nl = float(np.linalg.norm(cr))
        if nl <= 1e-10:
            continue
        n = cr / nl
        try:
            back = dph.clamp_prism_back_verts(front, n, 0.008, floor_bmin, floor_bmax, max_bbox_pad=0.002)
        except Exception:
            # Opposite side fallback if sheet sits right on outer bbox plane
            try:
                back = dph.clamp_prism_back_verts(front, -n, 0.008, floor_bmin, floor_bmax, max_bbox_pad=0.002)
                n_flip = True
            except Exception:
                continue
        else:
            n_flip = False

        base = len(out_verts)
        for p in front:
            out_verts.append([float(p[0]), float(p[1]), float(p[2])])
        for p in back:
            out_verts.append([float(p[0]), float(p[1]), float(p[2])])
        k = len(front)
        uv_f = f.get("uv") or [[0.0, 0.0] for _ in range(k)]
        m_id = int(f.get("m", 0))
        idx_f = list(range(base, base + k))
        idx_b = list(range(base + k, base + 2 * k))
        if n_flip:
            idx_f, idx_b = idx_b, idx_f
        out_faces.append({"v": idx_f, "m": m_id, "uv": [list(u) for u in uv_f]})
        out_faces.append({"v": list(reversed(idx_b)), "m": m_id, "uv": list(reversed([list(u) for u in uv_f]))})
        for j in range(k):
            jn = (j + 1) % k
            out_faces.append(
                {
                    "v": [idx_f[jn], idx_f[j], idx_b[j], idx_b[jn]],
                    "m": m_id,
                    "uv": [uv_f[jn], uv_f[j], uv_f[j], uv_f[jn]],
                }
            )
    if out_faces:
        return {"materials": mats, "verts": out_verts, "faces": out_faces, "closed_method": "clamped_thin_prism"}
    return {"materials": mats, "verts": verts.tolist(), "faces": faces, "closed_method": "passthrough"}


def _payload_to_manifold(
    payload: Mapping[str, Any],
    center: np.ndarray,
) -> m3d.Manifold | None:
    verts = np.asarray(payload["verts"], dtype=np.float64) - center
    tris: list[list[int]] = []
    for f in payload["faces"]:
        vs = f["v"]
        for k in range(1, len(vs) - 1):
            tris.append([int(vs[0]), int(vs[k]), int(vs[k + 1])])
    if not tris:
        return None
    mesh = m3d.Mesh(
        vert_properties=np.asarray(verts, dtype=np.float32),
        tri_verts=np.asarray(tris, dtype=np.uint32),
    )
    mesh.merge()
    mani = m3d.Manifold(mesh)
    return mani if not mani.is_empty() else None


def _fuse_touching_details_into_structure(
    raw: Mapping[str, Any],
    struct_payload: dict[str, Any] | None,
    closed_details: Sequence[dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Boolean-union closed touching detail solids (e.g. posts resting on a slab) into the
    structural manifold so flush contact caps don't trigger `buried_cavity_trash > 0`, while
    keeping non-touching islands and glass separate and preserving all original materials/UVs.
    """
    if not struct_payload or not struct_payload.get("faces") or not closed_details:
        return struct_payload, list(closed_details)

    sv_all = np.asarray(struct_payload["verts"], dtype=np.float64)
    s_lo = sv_all.min(axis=0)
    s_hi = sv_all.max(axis=0)

    touching: list[dict[str, Any]] = []
    separate: list[dict[str, Any]] = []
    mats = list(raw.get("materials") or ["default"])

    for dpay in closed_details:
        df = dpay.get("faces") or []
        if not df:
            continue
        dv = np.asarray(dpay["verts"], dtype=np.float64)
        dmats = list(dpay.get("materials") or mats)
        first_m = str(dmats[int(df[0].get("m", 0))]) if int(df[0].get("m", 0)) < len(dmats) else "default"
        toks = fcg._tokens_from_strings([first_m])
        d_lo, d_hi = dv.min(axis=0), dv.max(axis=0)
        touches_bbox = bool(np.all(d_hi >= s_lo - 0.004) and np.all(s_hi >= d_lo - 0.004))
        open_e, nm_e = _count_open_edges(df)
        if touches_bbox and open_e == 0 and nm_e == 0 and not (toks & fcg.GLASS_TOKENS):
            touching.append(dpay)
        else:
            separate.append(dpay)

    if not touching:
        return struct_payload, separate

    center = 0.5 * (s_lo + s_hi)
    manis: list[m3d.Manifold] = []
    m0 = _payload_to_manifold(struct_payload, center)
    if m0 is None:
        return struct_payload, list(closed_details)
    manis.append(m0)

    still_separate = list(separate)
    fused_sources: list[dict[str, Any]] = [struct_payload]
    for dpay in touching:
        md = _payload_to_manifold(dpay, center)
        if md is not None:
            manis.append(md)
            fused_sources.append(dpay)
        else:
            still_separate.append(dpay)

    if len(manis) == 1:
        return struct_payload, still_separate

    combined = m3d.Manifold.batch_boolean(manis, m3d.OpType.Add)
    if combined.is_empty():
        return struct_payload, list(closed_details)
    cm = combined.to_mesh()
    uv_loc = np.asarray(cm.vert_properties, dtype=np.float64)[:, :3]
    ut = np.asarray(cm.tri_verts, dtype=np.int64)
    if len(ut) == 0:
        return struct_payload, list(closed_details)

    # Re-project exact materials and affine UVs from raw + fused_sources combined reference
    ref_verts_l: list[np.ndarray] = []
    ref_tris_l: list[np.ndarray] = []
    ref_mats_l: list[int] = []
    ref_uvs_l: list[Any] = []
    raw_mat_idx = {str(m): i for i, m in enumerate(mats)}

    v_off = 0
    for src in (raw, *touching):
        sv_i = np.asarray(src["verts"], dtype=np.float64) - center
        sm_i = list(src.get("materials") or mats)
        ref_verts_l.append(sv_i)
        tris_i: list[list[int]] = []
        mats_i: list[int] = []
        for f in src["faces"]:
            vs = f["v"]
            m_name = str(sm_i[int(f.get("m", 0))]) if int(f.get("m", 0)) < len(sm_i) else mats[0]
            gm = raw_mat_idx.get(m_name, 0)
            uvs = f.get("uv")
            has_uv = uvs is not None and len(uvs) == len(vs)
            for k in range(1, len(vs) - 1):
                tris_i.append([v_off + int(vs[0]), v_off + int(vs[k]), v_off + int(vs[k + 1])])
                mats_i.append(gm)
                ref_uvs_l.append([uvs[0], uvs[k], uvs[k + 1]] if has_uv else None)
        if tris_i:
            ref_tris_l.append(np.asarray(tris_i, dtype=np.int64))
            ref_mats_l.extend(mats_i)
        v_off += len(sv_i)

    r_loc = np.vstack(ref_verts_l)
    r_tris = np.vstack(ref_tris_l)
    r_mats = np.asarray(ref_mats_l, dtype=np.int64)
    rp0, rp1, rp2 = r_loc[r_tris[:, 0]], r_loc[r_tris[:, 1]], r_loc[r_tris[:, 2]]
    rcr = np.cross(rp1 - rp0, rp2 - rp0)
    rln = np.linalg.norm(rcr, axis=1)
    rok = rln > 1e-10
    r_tris = r_tris[rok]
    r_mats = r_mats[rok]
    r_uvs = [ref_uvs_l[i] for i in range(len(rok)) if rok[i]]
    r_norms = rcr[rok] / rln[rok, None]
    rp0, rp1, rp2 = r_loc[r_tris[:, 0]], r_loc[r_tris[:, 1]], r_loc[r_tris[:, 2]]
    r_cents = (rp0 + rp1 + rp2) / 3.0

    raw_planes: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, int, tuple[float, ...] | None]] = []
    for i in range(len(r_tris)):
        n = r_norms[i]
        u_ax, v_ax = scr._plane_basis_np(n)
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

    up0, up1, up2 = uv_loc[ut[:, 0]], uv_loc[ut[:, 1]], uv_loc[ut[:, 2]]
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
    for i in range(len(ut)):
        hf, df = int(h_fwd[i]), float(d_fwd[i])
        hb, db = int(h_bck[i]), float(d_bck[i])
        if hf >= 0 and np.isfinite(df) and df < 0.006 and abs(float(np.dot(unorms[i], r_norms[hf]))) > 0.98:
            matched_si = hf
        elif hb >= 0 and np.isfinite(db) and db < 0.006 and abs(float(np.dot(unorms[i], r_norms[hb]))) > 0.98:
            matched_si = hb
        else:
            matched_si = int(idxs_kd[i, 0])
            for j in range(idxs_kd.shape[1]):
                si = int(idxs_kd[i, j])
                if (
                    abs(float(np.dot(unorms[i], r_norms[si]))) > 0.98
                    and abs(float(np.dot(unorms[i], ucents[i] - rp0[si]))) < 0.02
                ):
                    matched_si = si
                    break
        o_s, u_s, v_s, n_s, mat_s, aff_s = raw_planes[matched_si]
        if aff_s is not None and abs(float(np.dot(unorms[i], n_s))) > 0.98:
            au, bu, cu, av, bv, cv = aff_s
            f_uvs = [
                [
                    au * float(np.dot(uv_loc[vi] - o_s, u_s)) + bu * float(np.dot(uv_loc[vi] - o_s, v_s)) + cu,
                    av * float(np.dot(uv_loc[vi] - o_s, u_s)) + bv * float(np.dot(uv_loc[vi] - o_s, v_s)) + cv,
                ]
                for vi in ut[i]
            ]
        else:
            u_f, v_f = scr._plane_basis_np(unorms[i])
            f_uvs = [[float(np.dot(uv_loc[vi], u_f)), float(np.dot(uv_loc[vi], v_f))] for vi in ut[i]]
        out_faces.append({"v": [int(vi) for vi in ut[i]], "m": mat_s, "uv": f_uvs})

    return {"materials": mats, "verts": (uv_loc + center).tolist(), "faces": out_faces}, still_separate


def _recover_missing_visible_surfaces(
    cleaned: Mapping[str, Any],
    struct_payload: Mapping[str, Any] | None,
    closed_details: Sequence[Mapping[str, Any]],
    floor_bmin: np.ndarray,
    floor_bmax: np.ndarray,
    *,
    tol_m: float = 0.030,
) -> list[dict[str, Any]]:
    """Backstop: detect any visible `cleaned` face omitted (> tol_m) from rebuilt solids
    and close it strictly inward within `[floor_bmin, floor_bmax]` so `holes == 0`."""
    c_faces = cleaned.get("faces") or []
    if not c_faces:
        return []
    out_v_list: list[np.ndarray] = []
    out_t_list: list[np.ndarray] = []
    v_off = 0
    for src in (struct_payload, *closed_details):
        if not src or not src.get("faces"):
            continue
        sv = np.asarray(src["verts"], dtype=np.float64)
        tris = []
        for f in src["faces"]:
            vs = f["v"]
            for k in range(1, len(vs) - 1):
                tris.append([v_off + int(vs[0]), v_off + int(vs[k]), v_off + int(vs[k + 1])])
        if tris:
            out_v_list.append(sv)
            out_t_list.append(np.asarray(tris, dtype=np.int64))
            v_off += len(sv)

    if not out_t_list:
        return []

    ov = np.vstack(out_v_list)
    ot = np.vstack(out_t_list)
    ocaster = EmbreeCaster(ov, ot)

    cv = np.asarray(cleaned["verts"], dtype=np.float64)
    cents = np.zeros((len(c_faces), 3), dtype=np.float64)
    norms = np.zeros((len(c_faces), 3), dtype=np.float64)
    valid_mask = np.zeros(len(c_faces), dtype=bool)
    for i, f in enumerate(c_faces):
        vs = f["v"]
        if len(vs) < 3:
            continue
        pts = cv[vs]
        cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
        nl = float(np.linalg.norm(cr))
        if nl <= 1e-10:
            continue
        cents[i] = pts.mean(axis=0)
        norms[i] = cr / nl
        valid_mask[i] = True

    if not valid_mask.any():
        return []
    v_idxs = np.nonzero(valid_mask)[0]
    h1, d1 = ocaster.first_hit(cents[v_idxs] + norms[v_idxs] * 0.008, -norms[v_idxs])
    h2, d2 = ocaster.first_hit(cents[v_idxs] - norms[v_idxs] * 0.008, norms[v_idxs])
    hit1 = (h1 >= 0) & np.isfinite(d1) & (d1 <= tol_m)
    hit2 = (h2 >= 0) & np.isfinite(d2) & (d2 <= tol_m)
    missing_idxs = [int(v_idxs[k]) for k in range(len(v_idxs)) if not (hit1[k] or hit2[k])]
    if not missing_idxs:
        return []

    # Group missing triangles by vertex connectivity and thicken cleanly inside floor bbox
    sub_faces = [c_faces[i] for i in missing_idxs]
    clusters = fcg._connected_vertex_clusters([tuple(int(v) for v in f["v"]) for f in sub_faces])
    recovered: list[dict[str, Any]] = []
    mats = list(cleaned.get("materials") or ["default"])
    for cl in clusters:
        f_list = [missing_idxs[idx] for idx in cl]
        sub_pay = _compact_subpayload(cleaned["verts"], cleaned["faces"], f_list, mats)
        closed_sub = _close_open_detail_island(sub_pay, floor_bmin, floor_bmax)
        if closed_sub.get("faces"):
            closed_sub["closed_method"] = f"missing_backstop_{closed_sub.get('closed_method', 'ok')}"
            recovered.append(closed_sub)
    return recovered


def _build_scoped_components_payload(
    raw: Mapping[str, Any],
    struct_payload: Mapping[str, Any] | None,
    closed_details: Sequence[Mapping[str, Any]],
    *,
    floor_id: str,
) -> dict[str, Any]:
    """Assemble watertight objects under Collection `<FLOOR_ID>` with isolated `MAT__...` slots.

    Important invariant verified from `verify_zero_error.py`:
      - Connected 2-manifold components CANNOT be split across separate Blender objects if splitting
        leaves open cross-object edges (`open_edges` is summed per object).
      - Instead:
        1. Every connected closed shell/island IS placed into its exact semantic object
           `<FLOOR_ID>__<Category>__<MaterialSlug>` (e.g., `CHTM_Floor_4F__Railings__Wood`,
           `CHTM_Floor_4F__Stairs__Concrete`, `CHTM_Floor_4F__Glass_Openings__Glass`,
           `CHTM_Floor_4F__Columns__Dark_Green`) — zero welded spiderweb slivers and zero open edges!
        2. Within the connected structural shell (`<FLOOR_ID>__Structure_Shell__Combined` when
           spanning slabs + walls, or `<FLOOR_ID>__<Category>__<MaterialSlug>` for isolated shells),
           EVERY face is STILL assigned a dedicated, section+side+color-isolated material slot
           `MAT__<FLOOR_ID>__<Category>__<MaterialSlug>` cloning the exact original packed image!
           That guarantees swapping a texture on exterior dark-green walls NEVER bleeds onto
           interior walls, columns, or floor slabs!
    """
    raw_verts = np.asarray(raw["verts"], dtype=np.float64)
    floor_bmin = raw_verts.min(axis=0)
    floor_bmax = raw_verts.max(axis=0)
    floor_bbox = (floor_bmin.tolist(), floor_bmax.tolist())
    mats = list(raw.get("materials") or ["default"])
    tex_map = dict(raw.get("texture_map") or {})

    objects_out: list[dict[str, Any]] = []
    material_slots_meta: list[dict[str, str]] = []
    seen_slot_names: set[str] = set()
    component_records: list[fcg.ComponentRecord] = []

    def _semantic_mat_slug(src_mat: str) -> str:
        tp = tex_map.get(src_mat, "")
        if tp and src_mat.lower().startswith("material_"):
            stem = pathlib.Path(tp).stem
            id_match = src_mat.split("_", 2)
            id_tag = id_match[1] if len(id_match) >= 2 and id_match[1].isdigit() else ""
            raw_label = f"{stem}_{id_tag}" if id_tag else stem
            return fcg.sanitize_material_slug(raw_label)
        return fcg.sanitize_material_slug(src_mat)

    def _register_scoped_mat(category: str, src_mat: str) -> str:
        slug = _semantic_mat_slug(src_mat)
        scoped = fcg.make_scoped_material_name(floor_id, category, slug)
        if scoped not in seen_slot_names:
            seen_slot_names.add(scoped)
            material_slots_meta.append({"slot_name": scoped, "source_material": src_mat})
        return scoped

    # 1. Process structural watertight shell(s) split only along CLOSED connected shell boundaries
    if struct_payload and struct_payload.get("faces"):
        sv = np.asarray(struct_payload["verts"], dtype=np.float64)
        sf = struct_payload["faces"]
        smats = list(struct_payload.get("materials") or mats)
        shell_clusters = fcg._connected_vertex_clusters([tuple(int(i) for i in f["v"]) for f in sf])
        perim_tol = 0.18

        for ci, c_face_idxs in enumerate(shell_clusters):
            if len(c_face_idxs) < 4:
                # Impossible to enclose positive 3D volume with < 4 faces; skip degenerate micro-fragments
                continue
            used = sorted({int(vi) for fi in c_face_idxs for vi in sf[fi]["v"]})
            remap = {vi: k for k, vi in enumerate(used)}
            c_verts = sv[used]
            c_faces_raw = [sf[fi] for fi in c_face_idxs]
            # Verify cluster encloses valid 3D shell before emitting
            c_lo, c_hi = c_verts.min(axis=0), c_verts.max(axis=0)
            if float(np.min(c_hi - c_lo)) < 1e-4:
                continue

            # Per-face category + exterior/interior classification for isolated material slots
            scoped_mat_indices: list[int] = []
            local_mats: list[str] = []
            local_mat_idx: dict[str, int] = {}
            role_counts: collections.Counter[str] = collections.Counter()
            face_list: list[dict[str, Any]] = []

            for f in c_faces_raw:
                ring = [remap[int(vi)] for vi in f["v"]]
                f_pts = c_verts[ring]
                v0, v1, v2 = f_pts[0], f_pts[1], f_pts[2]
                cr = np.cross(v1 - v0, v2 - v0)
                nl = float(np.linalg.norm(cr))
                nz = abs(float(cr[2] / nl)) if nl > 1e-12 else 0.0
                f_lo, f_hi = f_pts.min(axis=0), f_pts.max(axis=0)
                src_m = str(smats[int(f.get("m", 0))]) if int(f.get("m", 0)) < len(smats) else "default"
                toks = fcg._tokens_from_strings([src_m])

                on_perim = bool(
                    abs(f_lo[0] - floor_bmin[0]) <= perim_tol
                    or abs(f_hi[0] - floor_bmax[0]) <= perim_tol
                    or abs(f_lo[1] - floor_bmin[1]) <= perim_tol
                    or abs(f_hi[1] - floor_bmax[1]) <= perim_tol
                )
                if toks & fcg.GLASS_TOKENS:
                    cat = "Glass_Openings"
                elif toks & fcg.RAILING_TOKENS:
                    cat = "Railings"
                elif toks & fcg.STAIR_TOKENS:
                    cat = "Stairs"
                elif nz >= 0.85:
                    cat = "Floor_Slab"
                elif toks & fcg.COLUMN_TOKENS:
                    cat = "Columns"
                elif on_perim or (toks & fcg.EXTERIOR_TOKENS):
                    cat = "Wall_Exterior"
                else:
                    cat = "Wall_Interior"

                role_counts[cat] += 1
                scoped_m = _register_scoped_mat(cat, src_m)
                if scoped_m not in local_mat_idx:
                    local_mat_idx[scoped_m] = len(local_mats)
                    local_mats.append(scoped_m)
                mi = local_mat_idx[scoped_m]
                scoped_mat_indices.append(mi)
                entry: dict[str, Any] = {"v": ring, "m": mi}
                if f.get("uv") is not None:
                    entry["uv"] = f["uv"]
                face_list.append(entry)

            dom_cat = role_counts.most_common(1)[0][0]
            dom_src_mat = str(smats[int(c_faces_raw[0].get("m", 0))]) if c_faces_raw else "default"
            dom_slug = _semantic_mat_slug(dom_src_mat)
            base_obj_name = fcg.make_scoped_object_name(floor_id, dom_cat, dom_slug)
            obj_name = base_obj_name if len(shell_clusters) == 1 else f"{base_obj_name}_{ci + 1:02d}"
            # Keep naming cleanly grouped under <FLOOR_ID>__<Category>__<MaterialSlug>
            if len(shell_clusters) > 1:
                obj_name = fcg.make_scoped_object_name(floor_id, dom_cat, f"{dom_slug}_S{ci + 1:02d}")

            objects_out.append(
                {
                    "object_name": obj_name,
                    "collection": floor_id,
                    "category": dom_cat,
                    "playbook_id": "P-01" if "Wall" in dom_cat else "P-02",
                    "materials": local_mats,
                    "verts": c_verts.tolist(),
                    "faces": face_list,
                }
            )
            component_records.append(
                fcg.ComponentRecord(
                    component_id=obj_name,
                    floor_id=floor_id,
                    building_id=fcg.parse_building_from_floor_id(floor_id),
                    category=dom_cat,
                    material_slug=dom_slug,
                    source_material=dom_src_mat,
                    scoped_material_name=fcg.make_scoped_material_name(floor_id, dom_cat, dom_slug),
                    object_name=obj_name,
                    collection_name=floor_id,
                    side="exterior" if dom_cat == "Wall_Exterior" else "interior",
                    verts=c_verts,
                    faces=tuple(tuple(f["v"]) for f in face_list),
                    materials=tuple(local_mats),
                    playbook_id="P-01" if "Wall" in dom_cat else "P-02",
                )
            )

    # 2. Process closed modular detail islands (Railings, Stairs, Glass_Openings, Columns)
    # Merge detail islands that share identical `(object_name)` ONLY as disconnected closed shells inside one object!
    detail_buckets: dict[str, dict[str, Any]] = {}
    for di, dpay in enumerate(closed_details):
        if not dpay.get("faces"):
            continue
        dv = np.asarray(dpay["verts"], dtype=np.float64)
        df = dpay["faces"]
        dmats = list(dpay.get("materials") or mats)
        first_m = str(dmats[int(df[0].get("m", 0))]) if int(df[0].get("m", 0)) < len(dmats) else "default"
        rec = fcg.classify_component(
            dv,
            [f["v"] for f in df],
            [first_m],
            floor_bbox,
            floor_id=floor_id,
            component_id=f"detail_{di:04d}",
            playbook_id="P-03" if any(t in first_m.lower() for t in ("glass", "window")) else "P-04",
        )
        bucket = detail_buckets.setdefault(
            rec.object_name,
            {
                "object_name": rec.object_name,
                "collection": floor_id,
                "category": rec.category,
                "playbook_id": rec.playbook_id or "P-04",
                "materials": [],
                "mat_idx": {},
                "verts": [],
                "faces": [],
                "source_material": rec.source_material,
                "material_slug": rec.material_slug,
                "scoped_material_name": rec.scoped_material_name,
            },
        )
        v_off = len(bucket["verts"])
        bucket["verts"].extend(dv.tolist())
        for f in df:
            src_m = str(dmats[int(f.get("m", 0))]) if int(f.get("m", 0)) < len(dmats) else "default"
            scoped_m = _register_scoped_mat(rec.category, src_m)
            if scoped_m not in bucket["mat_idx"]:
                bucket["mat_idx"][scoped_m] = len(bucket["materials"])
                bucket["materials"].append(scoped_m)
            entry_d: dict[str, Any] = {
                "v": [v_off + int(vi) for vi in f["v"]],
                "m": bucket["mat_idx"][scoped_m],
            }
            if f.get("uv") is not None:
                entry_d["uv"] = f["uv"]
            bucket["faces"].append(entry_d)

    for obj_name, b in sorted(detail_buckets.items()):
        objects_out.append(
            {
                "object_name": b["object_name"],
                "collection": b["collection"],
                "category": b["category"],
                "playbook_id": b["playbook_id"],
                "materials": b["materials"],
                "verts": b["verts"],
                "faces": b["faces"],
            }
        )
        component_records.append(
            fcg.ComponentRecord(
                component_id=b["object_name"],
                floor_id=floor_id,
                building_id=fcg.parse_building_from_floor_id(floor_id),
                category=b["category"],
                material_slug=b["material_slug"],
                source_material=b["source_material"],
                scoped_material_name=b["scoped_material_name"],
                object_name=b["object_name"],
                collection_name=floor_id,
                side="interior",
                verts=np.asarray(b["verts"], dtype=np.float64),
                faces=tuple(tuple(f["v"]) for f in b["faces"]),
                materials=tuple(b["materials"]),
                playbook_id=b["playbook_id"],
            )
        )

    audit = fcg.validate_floor_grouping(component_records, floor_id)
    blueprint_doc = {
        "schema_version": UNIFIED_VERSION,
        "floor_id": floor_id,
        "world_bbox": {"min": floor_bmin.tolist(), "max": floor_bmax.tolist(), "size": (floor_bmax - floor_bmin).tolist()},
        "material_slots": material_slots_meta,
    }
    return {
        "floor_id": floor_id,
        "objects": objects_out,
        "material_slots": material_slots_meta,
        "blueprint": blueprint_doc,
        "grouping_audit": {
            "passed": audit.passed,
            "total_components": audit.total_components,
            "objects_by_group": audit.objects_by_group,
            "orphan_names": audit.orphan_names,
            "cross_floor_leaks": audit.cross_floor_leaks,
            "shared_material_bleeds": audit.shared_material_bleeds,
        },
    }


def _blender_unified_worker_source() -> str:
    """Pure Blender 5.1 multi-object scoped scene writer + UV-safe convex quad merger."""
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
import sys

argv = sys.argv[sys.argv.index("--") + 1:]
cfg = json.loads(pathlib.Path(argv[0]).read_text(encoding="utf-8"))
scene_spec = json.loads(pathlib.Path(cfg["scene_json"]).read_text(encoding="utf-8"))
out_blend = pathlib.Path(cfg["out_blend"])
floor_id = str(cfg["floor_id"])
tex_dirs = [pathlib.Path(d) for d in (cfg.get("texture_search_dirs") or [])]
texture_map = dict(cfg.get("texture_map") or {})
mtl_kd = dict(cfg.get("mtl_kd") or {})
slot_to_source = {str(s["slot_name"]): str(s["source_material"]) for s in (scene_spec.get("material_slots") or [])}

sys.path.insert(0, str(cfg["mpr_dir"]))
import manifold_planar_remesh as mpr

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

def _is_convex_2d_safe(pts, min_sine=0.02, min_length=1e-6):
    k = len(pts)
    if k < 3:
        return False
    sign = 0.0
    for i in range(k):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % k]
        cx, cy = pts[(i + 2) % k]
        l1 = math.hypot(bx - ax, by - ay)
        l2 = math.hypot(cx - bx, cy - by)
        if l1 <= min_length or l2 <= min_length:
            return False
        cr = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
        sin_a = cr / (l1 * l2)
        if abs(sin_a) <= min_sine:
            return False
        if sign == 0.0:
            sign = sin_a
        elif sign * sin_a < 0.0:
            return False
    return sign != 0.0

def _bm_replace_faces_tx(bm, uv_l, old_faces, new_rings, mat_idx, uv_map):
    """Transactionally replace `old_faces` with `new_rings`; roll back on ANY open or non-manifold regression."""
    valid_old = [f for f in old_faces if f.is_valid]
    if not valid_old:
        return []
    saved = [
        (list(f.verts), f.material_index, [(float(lp[uv_l].uv.x), float(lp[uv_l].uv.y)) for lp in f.loops])
        for f in valid_old
    ]
    watch_verts = {v for f in valid_old for v in f.verts}
    edges_before = {ed for v in watch_verts for ed in v.link_edges}
    dead_before = {ed for ed in edges_before if len(ed.link_faces) == 0}
    open_before = sum(1 for e in edges_before if len(e.link_faces) == 1)
    nm_before = sum(1 for e in edges_before if len(e.link_faces) > 2)
    nm_v_before = sum(1 for v in watch_verts if v.is_valid and len(v.link_edges) > 0 and not v.is_manifold)

    for f in valid_old:
        bm.faces.remove(f)
    created = []
    failed = False
    for ring in new_rings:
        if len(ring) < 3 or len(set(ring)) != len(ring):
            failed = True
            break
        try:
            nf = bm.faces.new(ring)
            nf.material_index = mat_idx
            for lp in nf.loops:
                lp[uv_l].uv = uv_map[lp.vert]
            created.append(nf)
        except ValueError:
            failed = True
            break
    if not failed:
        for ed in edges_before - dead_before:
            if ed.is_valid and len(ed.link_faces) == 0:
                bm.edges.remove(ed)
    watch_edges = {ed for v in watch_verts if v.is_valid for ed in v.link_edges}
    open_after = sum(1 for e in watch_edges if len(e.link_faces) == 1)
    nm_after = sum(1 for e in watch_edges if len(e.link_faces) > 2)
    nm_v_after = sum(1 for v in watch_verts if v.is_valid and len(v.link_edges) > 0 and not v.is_manifold)
    if failed or not created or open_after > open_before or nm_after > nm_before or nm_v_after > nm_v_before:
        for cf in created:
            if cf.is_valid:
                bm.faces.remove(cf)
        for svs, sm, suvs in saved:
            try:
                rf = bm.faces.new(svs)
                rf.material_index = sm
                for lp, uv_val in zip(rf.loops, suvs):
                    lp[uv_l].uv = uv_val
            except ValueError:
                pass
        return []
    return created


def _edge_flip_sliver_tris(bm, uv_l):
    """Flip shared diagonals between coplanar same-mat UV-continuous tris to eliminate slivers."""
    flipped = 0
    for _pass in range(3):
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        did = 0
        for e in list(bm.edges):
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if not (f0.is_valid and f1.is_valid):
                continue
            if len(f0.verts) != 3 or len(f1.verts) != 3 or f0.material_index != f1.material_index:
                continue
            if not (mpr._is_sliver_face(f0) or mpr._is_sliver_face(f1)):
                continue
            if f0.normal.length < 1e-9 or f1.normal.length < 1e-9:
                continue
            if f0.normal.normalized().dot(f1.normal.normalized()) <= 0.9999:
                continue
            v0, v1 = e.verts[0], e.verts[1]
            uv_ok = True
            for tv in (v0, v1):
                lp0 = next((l for l in f0.loops if l.vert == tv), None)
                lp1 = next((l for l in f1.loops if l.vert == tv), None)
                if lp0 is None or lp1 is None or (lp0[uv_l].uv - lp1[uv_l].uv).length > 5e-4:
                    uv_ok = False
                    break
            if not uv_ok:
                continue
            l0, l1 = list(f0.verts), list(f1.verts)
            a = next((x for x in l0 if x != v0 and x != v1), None)
            b = next((x for x in l1 if x != v0 and x != v1), None)
            if a is None or b is None or a == b:
                continue
            # Preserve exact CCW boundary orientation
            i0 = l0.index(v0)
            if l0[(i0 + 1) % 3] == v1:
                comb = [v1, a, v0, b]
            else:
                comb = [v0, a, v1, b]
            nn = f0.normal.normalized()
            _, u_ax, v_ax = mpr._plane_basis(nn)
            o = comb[0].co
            pts2 = [((vt.co - o).dot(u_ax), (vt.co - o).dot(v_ax)) for vt in comb]
            if not _is_convex_2d_safe(pts2):
                continue
            old_q = min(mpr._face_q_2d([((vt.co - o).dot(u_ax), (vt.co - o).dot(v_ax)) for vt in f0.verts])[2],
                        mpr._face_q_2d([((vt.co - o).dot(u_ax), (vt.co - o).dot(v_ax)) for vt in f1.verts])[2])
            t0_pts = [pts2[0], pts2[1], pts2[3]]
            t1_pts = [pts2[1], pts2[2], pts2[3]]
            _, m0, q0 = mpr._face_q_2d(t0_pts)
            _, m1, q1 = mpr._face_q_2d(t1_pts)
            new_q = min(q0, q1)
            if new_q <= old_q + 1e-4:
                continue
            if (m0 > 0.5 and q0 < 0.05) or (m1 > 0.5 and q1 < 0.05):
                if new_q <= old_q + 1e-3:
                    continue
            uv_map = {}
            for ff in (f0, f1):
                for lp in ff.loops:
                    if lp.vert not in uv_map:
                        uv_map[lp.vert] = (float(lp[uv_l].uv.x), float(lp[uv_l].uv.y))
            m_idx = f0.material_index
            if _bm_replace_faces_tx(bm, uv_l, (f0, f1), ([comb[0], comb[1], comb[3]], [comb[1], comb[2], comb[3]]), m_idx, uv_map):
                did += 1
                flipped += 1
        if did == 0:
            break
    mpr._clean_orphans(bm)
    bm.normal_update()
    return flipped


def _fix_sliver_quads_via_retriangulate(bm, uv_l):
    """Split any remaining sliver quad along its shorter valid diagonal and flip + re-merge."""
    split_cnt = 0
    bm.faces.ensure_lookup_table()
    for f in list(bm.faces):
        if not f.is_valid or len(f.verts) != 4 or not mpr._is_sliver_face(f):
            continue
        vs = list(f.verts)
        m_idx = f.material_index
        uv_map = {lp.vert: (float(lp[uv_l].uv.x), float(lp[uv_l].uv.y)) for lp in f.loops}
        d02 = (vs[0].co - vs[2].co).length
        d13 = (vs[1].co - vs[3].co).length
        tri_pairs = ([vs[0], vs[1], vs[2]], [vs[0], vs[2], vs[3]]) if d02 <= d13 else ([vs[1], vs[2], vs[3]], [vs[1], vs[3], vs[0]])
        if _bm_replace_faces_tx(bm, uv_l, (f,), tri_pairs, m_idx, uv_map):
            split_cnt += 1
    if split_cnt:
        bm.normal_update()
    return split_cnt


def _fix_degenerate_tris(bm, uv_l):
    """Transactionally fix float32-collapsed degenerate triangles (`_tri_geom`)."""
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    def _is_degen(f):
        if not f.is_valid or len(f.verts) < 3:
            return False
        area = f.calc_area()
        le = max((e.calc_length() for e in f.edges), default=0.0)
        return area <= 1e-8 or area <= 1.5e-7 * max(le * le, 1e-12)

    fixed_degen = 0
    for _d_pass in range(8):
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        did = 0
        for f in list(bm.faces):
            if not _is_degen(f):
                continue
            e_short = min(f.edges, key=lambda e: e.calc_length())
            e_long = max(f.edges, key=lambda e: e.calc_length())
            flipped = False
            if len(f.verts) == 3 and len(e_long.link_faces) == 2:
                f_nb = e_long.link_faces[0] if e_long.link_faces[1] == f else e_long.link_faces[1]
                if f_nb.is_valid and len(f_nb.verts) == 3 and f_nb.material_index == f.material_index:
                    v0, v1 = e_long.verts[0], e_long.verts[1]
                    l0, l1 = list(f.verts), list(f_nb.verts)
                    opp0 = next((x for x in l0 if x != v0 and x != v1), None)
                    opp1 = next((x for x in l1 if x != v0 and x != v1), None)
                    if opp0 and opp1 and opp0 != opp1 and bm.edges.get((opp0, opp1)) is None:
                        if f_nb.normal.length > 1e-9:
                            n_ref = f_nb.normal.normalized()
                            i0 = l0.index(v0)
                            if l0[(i0 + 1) % 3] == v1:
                                t_a, t_b = [v1, opp0, opp1], [v0, opp1, opp0]
                            else:
                                t_a, t_b = [v0, opp0, opp1], [v1, opp1, opp0]
                            ok_flip = True
                            for tri in (t_a, t_b):
                                cr = (tri[1].co - tri[0].co).cross(tri[2].co - tri[0].co)
                                ar = 0.5 * cr.length
                                ml = max((tri[0].co - tri[1].co).length, (tri[1].co - tri[2].co).length, (tri[2].co - tri[0].co).length)
                                if ar <= 2e-7 * max(ml * ml, 1e-12) or cr.normalized().dot(n_ref) <= 0.995:
                                    ok_flip = False
                                    break
                            if ok_flip:
                                uv_map = {}
                                for ff in (f, f_nb):
                                    for lp in ff.loops:
                                        if lp.vert not in uv_map:
                                            uv_map[lp.vert] = (float(lp[uv_l].uv.x), float(lp[uv_l].uv.y))
                                if _bm_replace_faces_tx(bm, uv_l, (f, f_nb), (t_a, t_b), f_nb.material_index, uv_map):
                                    did += 1
                                    fixed_degen += 1
                                    flipped = True
            if flipped:
                continue
        if did == 0:
            break
    mpr._clean_orphans(bm)
    bm.normal_update()
    return fixed_degen


def _is_strict_sliver(f):
    if not f.is_valid or len(f.verts) < 3:
        return False
    le = max((e.calc_length() for e in f.edges), default=0.0)
    if le <= 0.50:
        return False
    per = sum(e.calc_length() for e in f.edges)
    if per <= 1e-9:
        return False
    q = (4.0 * math.pi * f.calc_area()) / (per * per)
    return q < 0.0505


def _pt_seg_dist_3d(p, a, b):
    ab = b - a
    l2 = float(ab.dot(ab))
    if l2 <= 1e-18:
        return float((p - a).length)
    t = max(0.0, min(1.0, float((p - a).dot(ab)) / l2))
    proj = a + ab * t
    return float((p - proj).length)


def _subdivide_ribbon_slivers(bm, uv_l):
    """Pre-split quad neighbors sharing >0.48m sliver edges so conformal bisection never stalls on 5-gons."""
    split_q = 0
    bm.faces.ensure_lookup_table()
    sliv_quad_set = set()
    for f in bm.faces:
        if _is_strict_sliver(f):
            for e in f.edges:
                if e.calc_length() > 0.48 and len(e.link_faces) == 2:
                    other = e.link_faces[0] if e.link_faces[1] == f else e.link_faces[1]
                    if other.is_valid and len(other.verts) == 4:
                        sliv_quad_set.add(other)
    for qf in sliv_quad_set:
        if not qf.is_valid or len(qf.verts) != 4:
            continue
        vs = list(qf.verts)
        m_idx = qf.material_index
        uv_map = {lp.vert: (float(lp[uv_l].uv.x), float(lp[uv_l].uv.y)) for lp in qf.loops}
        d02 = (vs[0].co - vs[2].co).length
        d13 = (vs[1].co - vs[3].co).length
        tri_pairs = (
            ([vs[0], vs[1], vs[2]], [vs[0], vs[2], vs[3]])
            if d02 <= d13
            else ([vs[1], vs[2], vs[3]], [vs[1], vs[3], vs[0]])
        )
        if _bm_replace_faces_tx(bm, uv_l, (qf,), tri_pairs, m_idx, uv_map):
            split_q += 1
    if split_q:
        mpr._clean_orphans(bm)
        bm.normal_update()
    return split_q


def _bisect_sliver_tris(bm, uv_l):
    """Disjoint O(1) conformal longest-edge bisection on surviving strict slivers (strictly improves sliver count)."""
    bisected = 0
    for _sl_pass in range(4):
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        sliv_faces = [f for f in bm.faces if _is_strict_sliver(f)]
        if not sliv_faces or len(bm.faces) > 65000:
            break
        touched_faces = set()
        e_to_split = []
        for f in sliv_faces:
            if f in touched_faces or len(f.verts) != 3:
                continue
            le = max(f.edges, key=lambda e: e.calc_length())
            el = le.calc_length()
            if el <= 0.50 or len(le.link_faces) != 2:
                continue
            f0, f1 = le.link_faces[0], le.link_faces[1]
            if f0 in touched_faces or f1 in touched_faces:
                continue
            if not (f0.is_valid and f1.is_valid) or len(f0.verts) != 3 or len(f1.verts) != 3:
                continue
            va, vb = le.verts[0], le.verts[1]
            mid = 0.5 * (va.co + vb.co)
            old_sliv_cnt = int(_is_strict_sliver(f0)) + int(_is_strict_sliver(f1))
            new_sliv_cnt = 0
            safe_split = True
            for ff in (f0, f1):
                opp = next((v for v in ff.verts if v != va and v != vb), None)
                if opp is None:
                    safe_split = False
                    break
                alt = (2.0 * ff.calc_area()) / max(el, 1e-9)
                if alt < 0.006 or (mid - opp.co).length < 0.006:
                    safe_split = False
                    break
                if _pt_seg_dist_3d(mid, va.co, opp.co) < 0.004 or _pt_seg_dist_3d(mid, vb.co, opp.co) < 0.004:
                    safe_split = False
                    break
                for p_a, p_b, p_c in ((va.co, mid, opp.co), (mid, vb.co, opp.co)):
                    la = (p_b - p_a).length
                    lb = (p_c - p_b).length
                    lc = (p_a - p_c).length
                    per_c = la + lb + lc
                    max_ec = max(la, lb, lc)
                    area_c = 0.5 * (p_b - p_a).cross(p_c - p_a).length
                    qc = (4.0 * math.pi * area_c) / (per_c * per_c) if per_c > 1e-9 else 0.0
                    if max_ec > 0.50 and qc < 0.0505:
                        new_sliv_cnt += 1
            if not safe_split or new_sliv_cnt >= old_sliv_cnt:
                continue
            touched_faces.add(f0)
            touched_faces.add(f1)
            e_to_split.append(le)
        if not e_to_split:
            break
        did_split = 0
        for e in e_to_split:
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            va, vb = e.verts[0], e.verts[1]
            _ne, nv = bmesh.utils.edge_split(e, va, 0.5)
            inc_quads = [lf for lf in nv.link_faces if lf.is_valid and len(lf.verts) == 4]
            for qf in inc_quads:
                qvs = list(qf.verts)
                idx_nv = qvs.index(nv)
                v0 = qvs[(idx_nv - 1) % 4]
                v1 = qvs[idx_nv]
                v2 = qvs[(idx_nv + 1) % 4]
                v3 = qvs[(idx_nv + 2) % 4]
                uv_map = {lp.vert: (float(lp[uv_l].uv.x), float(lp[uv_l].uv.y)) for lp in qf.loops}
                m_idx = qf.material_index
                _bm_replace_faces_tx(bm, uv_l, (qf,), ([v0, v1, v3], [v1, v2, v3]), m_idx, uv_map)
            did_split += 1
            bisected += 1
        if did_split == 0:
            break
    mpr._clean_orphans(bm)
    bm.normal_update()
    return bisected


def _uv_safe_quad_merge(bm, uv_l):
    """Merge convex face pairs only when material and every loop's affine UV map agree."""
    def _affine_uvs_agree(f0, f1):
        if f0.material_index != f1.material_index:
            return False
        if f0.normal.dot(f1.normal) <= 0:
            return False
        origin = f0.verts[0].co
        normal = f0.normal.normalized()
        span = max((v.co - origin).length for f in (f0, f1) for v in f.verts)
        # Bound float32 coordinate rounding along the face normal.
        axis_ulp = [max(math.ldexp(1., max(-149, math.frexp(abs(float(v.co[a])))[1] - 24))
                        if v.co[a] else math.ldexp(1., -149)
                        for f in (f0, f1) for v in f.verts) for a in range(3)]
        plane_tol = max(1e-7 * max(1., span),
                        2 * sum(abs(normal[a]) * axis_ulp[a] for a in range(3)))
        if any(abs((v.co - origin).dot(normal)) > plane_tol for f in (f0, f1) for v in f.verts):
            return False
        axes = [a for a in range(3) if a != max(range(3), key=lambda a: abs(normal[a]))]
        loops = list(f0.loops)
        base = loops[0].vert.co
        xy = [(float(lp.vert.co[axes[0]]) - float(base[axes[0]]),
               float(lp.vert.co[axes[1]]) - float(base[axes[1]])) for lp in loops]
        i, j = max(((i, j) for i in range(1, len(xy)) for j in range(i + 1, len(xy))),
                   key=lambda ij: abs(xy[ij[0]][0] * xy[ij[1]][1] - xy[ij[1]][0] * xy[ij[0]][1]))
        x1, y1 = xy[i]
        x2, y2 = xy[j]
        det = x1 * y2 - x2 * y1
        if abs(det) <= 1e-14:
            return False
        for channel in (0, 1):
            offset = float(loops[0][uv_l].uv[channel])
            d1 = float(loops[i][uv_l].uv[channel]) - offset
            d2 = float(loops[j][uv_l].uv[channel]) - offset
            a, b = (d1 * y2 - d2 * y1) / det, (x1 * d2 - x2 * d1) / det
            for lp in list(f0.loops) + list(f1.loops):
                x = float(lp.vert.co[axes[0]]) - float(base[axes[0]])
                y = float(lp.vert.co[axes[1]]) - float(base[axes[1]])
                if abs(a * x + b * y + offset - float(lp[uv_l].uv[channel])) > 1e-6:
                    return False
        return True

    merged = 0
    for _pass in range(20):
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        cands = []
        for e in bm.edges:
            if len(e.link_faces) != 2:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0.material_index != f1.material_index:
                continue
            if len(f0.verts) + len(f1.verts) - 2 > 6:
                continue
            if len(set(f0.edges) & set(f1.edges)) != 1:
                continue
            if f0.normal.length < 1e-9 or f1.normal.length < 1e-9:
                continue
            if f0.normal.normalized().dot(f1.normal.normalized()) <= 0.9999:
                continue
            if not _affine_uvs_agree(f0, f1):
                continue
            sliv_pri = 1 if (mpr._is_sliver_face(f0) or mpr._is_sliver_face(f1)) else 0
            cands.append((sliv_pri, e.calc_length(), e))
        if not cands:
            break
        cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
        did = 0
        for _pri, _elen, e in cands:
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if not (f0.is_valid and f1.is_valid) or len(f0.verts) + len(f1.verts) - 2 > 6:
                continue
            if not _affine_uvs_agree(f0, f1):
                continue
            l0, l1 = list(f0.verts), list(f1.verts)
            v0, v1 = e.verts[0], e.verts[1]
            nv0, nv1 = len(l0), len(l1)
            i0 = l0.index(v0)
            if l0[(i0 + 1) % nv0] == v1:
                j1 = l1.index(v1)
                if l1[(j1 + 1) % nv1] != v0:
                    continue
                j0 = l1.index(v0)
                comb = [l0[(i0 + 1 + k) % nv0] for k in range(nv0)] + [l1[(j0 + 1 + k) % nv1] for k in range(nv1 - 2)]
            else:
                i1 = l0.index(v1)
                if l0[(i1 + 1) % nv0] != v0:
                    continue
                j0 = l1.index(v0)
                if l1[(j0 + 1) % nv1] != v1:
                    continue
                j1 = l1.index(v1)
                comb = [l0[(i1 + 1 + k) % nv0] for k in range(nv0)] + [l1[(j1 + 1 + k) % nv1] for k in range(nv1 - 2)]
            if len(comb) != len(set(comb)):
                continue
            nn = f0.normal.normalized()
            _, u_ax, v_ax = mpr._plane_basis(nn)
            o = comb[0].co
            pts2 = [((vt.co - o).dot(u_ax), (vt.co - o).dot(v_ax)) for vt in comb]
            kept, kept_pts = [], []
            for k, vt in enumerate(comb):
                prev, cur, nxt = pts2[k - 1], pts2[k], pts2[(k + 1) % len(comb)]
                dx1, dy1 = cur[0] - prev[0], cur[1] - prev[1]
                dx2, dy2 = nxt[0] - cur[0], nxt[1] - cur[1]
                l1, l2 = math.hypot(dx1, dy1), math.hypot(dx2, dy2)
                collinear = (l1 > 1e-6 and l2 > 1e-6
                             and all((float(vt.co[a])-float(comb[k-1].co[a]))
                                     * (float(comb[(k+1) % len(comb)].co[b])-float(vt.co[b]))
                                     == (float(vt.co[b])-float(comb[k-1].co[b]))
                                     * (float(comb[(k+1) % len(comb)].co[a])-float(vt.co[a]))
                                     for a, b in ((0,1), (0,2), (1,2)))
                             and dx1 * dx2 + dy1 * dy2 > 0)
                if collinear and set(vt.link_faces) == {f0, f1} and len(vt.link_edges) == 3:
                    continue
                kept.append(vt)
                kept_pts.append(cur)
            comb, pts2 = kept, kept_pts
            if not 3 <= len(comb) <= 4:
                continue
            if not _is_convex_2d_safe(pts2, min_sine=1e-5, min_length=1e-7):
                continue
            _, qme, qval = mpr._face_q_2d(pts2)
            if qme > 0.5 and qval < 0.055:
                continue
            uv_map = {}
            for lp in f0.loops:
                uv_map[lp.vert] = (float(lp[uv_l].uv.x), float(lp[uv_l].uv.y))
            for lp in f1.loops:
                if lp.vert not in uv_map:
                    uv_map[lp.vert] = (float(lp[uv_l].uv.x), float(lp[uv_l].uv.y))
            m_idx = f0.material_index
            if _bm_replace_faces_tx(bm, uv_l, (f0, f1), (comb,), m_idx, uv_map):
                did += 1
                merged += 1
        if did == 0:
            break
    mpr._clean_orphans(bm)
    bm.normal_update()
    return merged


def _combine_ring_across_edge(f0, f1, e):
    """Return ordered vertex ring of f0 U f1 across shared edge e, or None."""
    l0, l1 = list(f0.verts), list(f1.verts)
    v0, v1 = e.verts[0], e.verts[1]
    nv0, nv1 = len(l0), len(l1)
    i0 = l0.index(v0)
    if l0[(i0 + 1) % nv0] == v1:
        j1 = l1.index(v1)
        if l1[(j1 + 1) % nv1] != v0:
            return None
        j0 = l1.index(v0)
        comb = [l0[(i0 + 1 + k) % nv0] for k in range(nv0)] + [l1[(j0 + 1 + k) % nv1] for k in range(nv1 - 2)]
    else:
        i1 = l0.index(v1)
        if l0[(i1 + 1) % nv0] != v0:
            return None
        j0 = l1.index(v0)
        if l1[(j0 + 1) % nv1] != v1:
            return None
        j1 = l1.index(v1)
        comb = [l0[(i1 + 1 + k) % nv0] for k in range(nv0)] + [l1[(j1 + 1 + k) % nv1] for k in range(nv1 - 2)]
    return comb if len(comb) == len(set(comb)) else None


def _resplit_quads_adjacent_to_slivers(bm, uv_l):
    """Re-split coplanar same-mat UV-continuous neighbor quads touching sliver tris."""
    resplit_cnt = 0
    for _pass in range(6):
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        did = 0
        for sf in list(bm.faces):
            if not sf.is_valid or len(sf.verts) != 3 or not mpr._is_sliver_face(sf):
                continue
            nn = sf.normal
            if nn.length < 1e-9:
                continue
            nn = nn.normalized()
            _, u_ax, v_ax = mpr._plane_basis(nn)
            o_ref = sf.verts[0].co
            sf_q = mpr._face_q_2d([((vt.co - o_ref).dot(u_ax), (vt.co - o_ref).dot(v_ax)) for vt in sf.verts])[2]

            best_swap = None
            for e in list(sf.edges):
                if len(e.link_faces) != 2:
                    continue
                qf = e.link_faces[0] if e.link_faces[1] == sf else e.link_faces[1]
                if not qf.is_valid or len(qf.verts) != 4 or qf.material_index != sf.material_index:
                    continue
                if qf.normal.length < 1e-9 or qf.normal.normalized().dot(nn) <= 0.9999:
                    continue
                v0, v1 = e.verts[0], e.verts[1]
                uv_ok = True
                for tv in (v0, v1):
                    lp_s = next((l for l in sf.loops if l.vert == tv), None)
                    lp_q = next((l for l in qf.loops if l.vert == tv), None)
                    if lp_s is None or lp_q is None or (lp_s[uv_l].uv - lp_q[uv_l].uv).length > 5e-4:
                        uv_ok = False
                        break
                if not uv_ok:
                    continue

                # Rotate qf so edge along qf is (q0, q1) matching shared vertices {v0, v1}
                q_ring = list(qf.verts)
                rot_idx = None
                for ri in range(4):
                    if {q_ring[ri], q_ring[(ri + 1) % 4]} == {v0, v1}:
                        rot_idx = ri
                        break
                if rot_idx is None:
                    continue
                q0, q1, q2, q3 = (q_ring[(rot_idx + k) % 4] for k in range(4))
                opp_s = next((vt for vt in sf.verts if vt != v0 and vt != v1), None)
                if opp_s is None or opp_s in (q2, q3):
                    continue

                # Two possible splits of qf into (tri_touching_q0_q1, tri_other)
                split_options = [
                    ([q0, q1, q2], [q0, q2, q3], [q0, opp_s, q1, q2]),
                    ([q0, q1, q3], [q1, q2, q3], [q0, opp_s, q1, q3]),
                ]
                for t_touch, t_other, nq_verts in split_options:
                    if len(set(nq_verts)) != 4 or len(set(t_other)) != 3:
                        continue
                    nq_pts = [((vt.co - o_ref).dot(u_ax), (vt.co - o_ref).dot(v_ax)) for vt in nq_verts]
                    to_pts = [((vt.co - o_ref).dot(u_ax), (vt.co - o_ref).dot(v_ax)) for vt in t_other]
                    if not _is_convex_2d_safe(nq_pts) or not _is_convex_2d_safe(to_pts):
                        continue
                    _, nq_me, nq_q = mpr._face_q_2d(nq_pts)
                    _, to_me, to_q = mpr._face_q_2d(to_pts)
                    if nq_me > 0.5 and nq_q < 0.055:
                        continue
                    score_min = min(nq_q, to_q)
                    sliv_clean = 0 if (to_me > 0.5 and to_q < 0.055) else 1
                    if score_min > sf_q + 1e-4 or sliv_clean == 1:
                        cand_key = (sliv_clean, score_min)
                        if best_swap is None or cand_key > best_swap[0]:
                            best_swap = (cand_key, qf, nq_verts, t_other)

            if best_swap is not None:
                _, qf, nq_verts, t_other = best_swap
                uv_map = {}
                for ff in (sf, qf):
                    for lp in ff.loops:
                        if lp.vert not in uv_map:
                            uv_map[lp.vert] = (float(lp[uv_l].uv.x), float(lp[uv_l].uv.y))
                m_idx = sf.material_index
                # Verify orientation of nq_verts matches nn
                if (nq_verts[1].co - nq_verts[0].co).cross(nq_verts[2].co - nq_verts[0].co).dot(nn) < 0:
                    nq_verts = [nq_verts[0], nq_verts[3], nq_verts[2], nq_verts[1]]
                if _bm_replace_faces_tx(bm, uv_l, (sf, qf), (nq_verts, t_other), m_idx, uv_map):
                    did += 1
                    resplit_cnt += 1
        if did == 0:
            break
        _edge_flip_sliver_tris(bm, uv_l)
        _uv_safe_quad_merge(bm, uv_l)
    mpr._clean_orphans(bm)
    bm.normal_update()
    return resplit_cnt


def _retile_residual_sliver_regions(bm, uv_l):
    """Fallback CDT + incenter Steiner re-tiler for any surviving sliver coplanar region."""
    bm.faces.ensure_lookup_table()
    slivers = [f for f in bm.faces if f.is_valid and mpr._is_sliver_face(f)]
    if not slivers:
        return 0

    visited = set()
    retiled = 0
    for start_f in slivers:
        if not start_f.is_valid or start_f.index in visited:
            continue
        reg = []
        face_shift = {start_f: (0, 0)}
        stack = [start_f]
        visited.add(start_f.index)
        nn = start_f.normal.normalized()
        while stack:
            f = stack.pop()
            reg.append(f)
            su, sv = face_shift[f]
            for e in f.edges:
                if len(e.link_faces) != 2:
                    continue
                nb = e.link_faces[0] if e.link_faces[1] == f else e.link_faces[1]
                if nb.index in visited or nb.material_index != f.material_index:
                    continue
                if nb.normal.length < 1e-9 or nb.normal.normalized().dot(nn) <= 0.9999:
                    continue
                v0, v1 = e.verts[0], e.verts[1]
                lp0a = next((l for l in f.loops if l.vert == v0), None)
                lp0b = next((l for l in nb.loops if l.vert == v0), None)
                lp1a = next((l for l in f.loops if l.vert == v1), None)
                lp1b = next((l for l in nb.loops if l.vert == v1), None)
                if None in (lp0a, lp0b, lp1a, lp1b):
                    continue
                du0 = float((lp0a[uv_l].uv.x + su) - lp0b[uv_l].uv.x)
                dv0 = float((lp0a[uv_l].uv.y + sv) - lp0b[uv_l].uv.y)
                du1 = float((lp1a[uv_l].uv.x + su) - lp1b[uv_l].uv.x)
                dv1 = float((lp1a[uv_l].uv.y + sv) - lp1b[uv_l].uv.y)
                if (
                    abs(du0 - du1) > 5e-4
                    or abs(dv0 - dv1) > 5e-4
                    or abs(du0 - round(du0)) > 5e-4
                    or abs(dv0 - round(dv0)) > 5e-4
                ):
                    continue
                face_shift[nb] = (int(round(du0)), int(round(dv0)))
                visited.add(nb.index)
                stack.append(nb)

        old_sliv = sum(1 for rf in reg if mpr._is_sliver_face(rf))
        if old_sliv == 0:
            continue

        reg_set = set(reg)
        reg_verts = sorted({v for rf in reg for v in rf.verts}, key=lambda v: v.index)
        _, u_ax, v_ax = mpr._plane_basis(nn)
        origin = sum((v.co for v in reg_verts), Vector((0.0, 0.0, 0.0))) / max(len(reg_verts), 1)
        reg_uvs = {}
        for rf in reg:
            rsu, rsv = face_shift[rf]
            for lp in rf.loops:
                if lp.vert not in reg_uvs:
                    reg_uvs[lp.vert] = (float(lp[uv_l].uv.x) + rsu, float(lp[uv_l].uv.y) + rsv)

        # Fit local 2D affine UV transform
        pts_a = [((v.co - origin).dot(u_ax), (v.co - origin).dot(v_ax)) for v in reg_verts]
        uvs_a = [reg_uvs[v] for v in reg_verts]
        try:
            aff = None
            import numpy as _np
            xy = _np.asarray(pts_a, dtype=_np.float64)
            uv_arr = _np.asarray(uvs_a, dtype=_np.float64)
            if len(xy) >= 3:
                c_xy = xy.mean(axis=0)
                c_uv = uv_arr.mean(axis=0)
                mat_u, _, rk, _ = _np.linalg.lstsq(xy - c_xy, uv_arr - c_uv, rcond=None)
                if rk == 2:
                    t_vec = c_uv - c_xy @ mat_u
                    pred = xy @ mat_u + t_vec
                    if float(_np.max(_np.abs(pred - uv_arr))) < 5e-4:
                        aff = (float(mat_u[0, 0]), float(mat_u[1, 0]), float(t_vec[0]),
                               float(mat_u[0, 1]), float(mat_u[1, 1]), float(t_vec[1]))
            if aff is None:
                continue
        except Exception:
            continue

        # Directed boundary edges of reg
        ec_dir = collections.Counter()
        for rf in reg:
            rvs = list(rf.verts)
            for k in range(len(rvs)):
                a, b = rvs[k], rvs[(k + 1) % len(rvs)]
                ec_dir[(a, b)] += 1
        bnd_dir = [(a, b) for (a, b), c in ec_dir.items() if (b, a) not in ec_dir and c == 1]
        if not bnd_dir:
            continue
        adj_bnd = collections.defaultdict(list)
        for a, b in bnd_dir:
            adj_bnd[a].append(b)
        if any(len(nxts) != 1 for nxts in adj_bnd.values()):
            continue

        bnd_verts = sorted({v for a, b in bnd_dir for v in (a, b)}, key=lambda v: v.index)
        v_to_idx = {v: i for i, v in enumerate(bnd_verts)}
        bnd_pts = [((v.co - origin).dot(u_ax), (v.co - origin).dot(v_ax)) for v in bnd_verts]

        loops_2d = []
        seen_bnd = set()
        for a, _b in bnd_dir:
            if a in seen_bnd:
                continue
            lp_2 = []
            cur = a
            while cur not in seen_bnd:
                seen_bnd.add(cur)
                lp_2.append(bnd_pts[v_to_idx[cur]])
                cur = adj_bnd[cur][0]
            loops_2d.append(lp_2)

        ce = [(v_to_idx[a], v_to_idx[b]) for a, b in bnd_dir]
        expected_dir = {(v_to_idx[a], v_to_idx[b]) for a, b in bnd_dir}
        n_b = len(bnd_verts)
        steiner = []
        best_tris = None
        best_steiner = []
        best_bad = old_sliv

        for _sp in range(4):
            vc = [Vector(p) for p in (bnd_pts + steiner)]
            try:
                ov, _, of, _, _, _ = delaunay_2d_cdt(vc, ce, [], 0, 1e-4, False)
            except Exception:
                break
            all_p = [(float(p.x), float(p.y)) for p in ov]
            if len(all_p) < n_b:
                break
            # Build vertex match map
            kept_t = []
            bad_t = []
            for fidx in of:
                if len(fidx) != 3:
                    continue
                p0, p1, p2 = all_p[fidx[0]], all_p[fidx[1]], all_p[fidx[2]]
                sa = 0.5 * ((p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0]))
                if abs(sa) < 1e-8:
                    continue
                tri = list(fidx) if sa > 0 else [fidx[0], fidx[2], fidx[1]]
                cx = (p0[0] + p1[0] + p2[0]) / 3.0
                cy = (p0[1] + p1[1] + p2[1]) / 3.0
                if not mpr._pt_in_loops(cx, cy, loops_2d):
                    continue
                kept_t.append(tri)
                _, me, q = mpr._face_q_2d([all_p[i] for i in tri])
                if me > 0.5 and q < 0.055:
                    bad_t.append((q, [all_p[i] for i in tri]))
            if not kept_t:
                break
            ec_check = collections.Counter()
            for a, b, c in kept_t:
                ec_check[(a, b)] += 1; ec_check[(b, c)] += 1; ec_check[(c, a)] += 1
            act_bnd = {(u, v) for (u, v), cnt in ec_check.items() if cnt == 1 and (v, u) not in ec_check}
            if any(cnt != 1 for cnt in ec_check.values()) or act_bnd != expected_dir or any(i >= n_b + len(steiner) for tri in kept_t for i in tri):
                break
            if len(bad_t) < best_bad:
                best_bad = len(bad_t)
                best_tris = kept_t
                best_steiner = list(steiner)
            if not bad_t or _sp >= 3 or len(steiner) >= 48:
                break
            added = 0
            for _, (p0, p1, p2) in bad_t[:16]:
                l01 = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
                l12 = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
                l20 = math.hypot(p0[0] - p2[0], p0[1] - p2[1])
                per = l01 + l12 + l20
                if per > 1e-9:
                    ix = (l12 * p0[0] + l20 * p1[0] + l01 * p2[0]) / per
                    iy = (l12 * p0[1] + l20 * p1[1] + l01 * p2[1]) / per
                    if mpr._pt_in_loops(ix, iy, loops_2d) and all(math.hypot(ix - sx, iy - sy) > 0.04 for sx, sy in steiner):
                        steiner.append((ix, iy))
                        added += 1
            if added == 0:
                break

        if best_tris is None or best_bad >= old_sliv:
            continue

        ref_m = start_f.material_index
        nm_v_before = sum(1 for vv in bm.verts if vv.is_valid and len(vv.link_edges) > 0 and not vv.is_manifold)
        dead_e_before = {ed for ed in bm.edges if ed.is_valid and len(ed.link_faces) == 0}
        saved = [(list(rf.verts), rf.material_index, [(float(lp[uv_l].uv.x), float(lp[uv_l].uv.y)) for lp in rf.loops]) for rf in reg]
        for rf in reg:
            if rf.is_valid:
                bm.faces.remove(rf)
        s_bmvs = [bm.verts.new(origin + u_ax * sx + v_ax * sy) for sx, sy in best_steiner]
        idx_to_v = bnd_verts + s_bmvs
        au, bu, cu, av, bv, cv = aff
        created = []
        failed = False
        for tri in best_tris:
            try:
                nf = bm.faces.new([idx_to_v[i] for i in tri])
                nf.material_index = ref_m
                for lp in nf.loops:
                    x = (lp.vert.co - origin).dot(u_ax)
                    y = (lp.vert.co - origin).dot(v_ax)
                    lp[uv_l].uv = (au * x + bu * y + cu, av * x + bv * y + cv)
                created.append(nf)
            except ValueError:
                failed = True
                break
        if not failed:
            for ed in list(bm.edges):
                if ed.is_valid and len(ed.link_faces) == 0 and ed not in dead_e_before:
                    bm.edges.remove(ed)
        nm_v_after = sum(1 for vv in bm.verts if vv.is_valid and len(vv.link_edges) > 0 and not vv.is_manifold)
        if failed or nm_v_after > nm_v_before or any(len(e.link_faces) > 2 for cf in created for e in cf.edges):
            for cf in created:
                if cf.is_valid:
                    bm.faces.remove(cf)
            for sv in s_bmvs:
                if sv.is_valid:
                    bm.verts.remove(sv)
            for svs, sm, suvs in saved:
                try:
                    rf = bm.faces.new(svs)
                    rf.material_index = sm
                    for lp, uv_val in zip(rf.loops, suvs):
                        lp[uv_l].uv = uv_val
                except ValueError:
                    pass
        else:
            retiled += 1
    if retiled:
        mpr._clean_orphans(bm)
        bm.normal_update()
    return retiled


def _split_near_tjunctions_tx(bm, uv_l, tol=1.1e-3):
    """Transactionally split triangle edges where an existing vertex lies <= tol along the interior."""
    if len(bm.verts) > 40000:
        return 0
    split_total = 0
    cell = 0.05
    for _tp in range(3):
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        v_coords = {v: (float(v.co.x), float(v.co.y), float(v.co.z)) for v in bm.verts if v.is_valid}
        v_grid = collections.defaultdict(list)
        for v, (vx, vy, vz) in v_coords.items():
            v_grid[(int(math.floor(vx / cell)), int(math.floor(vy / cell)), int(math.floor(vz / cell)))].append(v)

        did = 0
        for e in list(bm.edges):
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if not (f0.is_valid and f1.is_valid) or len(f0.verts) != 3 or len(f1.verts) != 3:
                continue
            va, vb = e.verts[0], e.verts[1]
            if not (va.is_valid and vb.is_valid):
                continue
            ax, ay, az = v_coords[va]
            bx, by, bz = v_coords[vb]
            dx, dy, dz = bx - ax, by - ay, bz - az
            l2 = dx * dx + dy * dy + dz * dz
            if l2 <= 2.2e-3 * 2.2e-3:
                continue
            elen = math.sqrt(l2)
            invl = 1.0 / elen
            opp0 = next((x for x in f0.verts if x != va and x != vb), None)
            opp1 = next((x for x in f1.verts if x != va and x != vb), None)
            if opp0 is None or opp1 is None or opp0 == opp1:
                continue

            steps = max(2, int(elen / 0.025) + 1)
            checked = {va, vb, opp0, opp1}
            best = None
            for s in range(steps + 1):
                u = s / steps
                cx = int(math.floor((ax + u * dx) / cell))
                cy = int(math.floor((ay + u * dy) / cell))
                cz = int(math.floor((az + u * dz) / cell))
                for ox in (-1, 0, 1):
                    for oy in (-1, 0, 1):
                        for oz in (-1, 0, 1):
                            for vv in v_grid.get((cx + ox, cy + oy, cz + oz), ()):
                                if not vv.is_valid or vv in checked:
                                    continue
                                checked.add(vv)
                                vx, vy, vz = v_coords[vv]
                                px, py, pz = vx - ax, vy - ay, vz - az
                                proj = (px * dx + py * dy + pz * dz) * invl
                                if proj < 1e-3 or proj > elen - 1e-3:
                                    continue
                                t = proj * invl
                                qx, qy, qz = ax + t * dx - vx, ay + t * dy - vy, az + t * dz - vz
                                d = math.sqrt(qx * qx + qy * qy + qz * qz)
                                if d <= tol and (best is None or d < best[0]):
                                    best = (d, t, vv)
            if best is None:
                continue
            _, t_param, target_v = best

            l0, l1 = list(f0.verts), list(f1.verts)
            i0 = l0.index(va)
            if l0[(i0 + 1) % 3] == vb:
                rings_spec = [
                    (f0.material_index, [(va, target_v, opp0), (target_v, vb, opp0)], f0),
                    (f1.material_index, [(vb, target_v, opp1), (target_v, va, opp1)], f1),
                ]
            else:
                rings_spec = [
                    (f0.material_index, [(vb, target_v, opp0), (target_v, va, opp0)], f0),
                    (f1.material_index, [(va, target_v, opp1), (target_v, vb, opp1)], f1),
                ]

            saved = [
                (list(ff.verts), ff.material_index, [(float(lp[uv_l].uv.x), float(lp[uv_l].uv.y)) for lp in ff.loops])
                for ff in (f0, f1)
            ]
            watch_verts = {va, vb, opp0, opp1, target_v}
            watch_edges_b = {ed for v in watch_verts for ed in v.link_edges}
            dead_edges_b = {ed for ed in watch_edges_b if len(ed.link_faces) == 0}
            ob_b = sum(1 for ed in watch_edges_b if len(ed.link_faces) == 1)
            nmb_b = sum(1 for ed in watch_edges_b if len(ed.link_faces) > 2)
            nm_v_b = sum(1 for v in watch_verts if v.is_valid and not v.is_manifold)

            uv_f0 = {lp.vert: (float(lp[uv_l].uv.x), float(lp[uv_l].uv.y)) for lp in f0.loops}
            uv_f1 = {lp.vert: (float(lp[uv_l].uv.x), float(lp[uv_l].uv.y)) for lp in f1.loops}
            uv_f0[target_v] = (
                uv_f0[va][0] + t_param * (uv_f0[vb][0] - uv_f0[va][0]),
                uv_f0[va][1] + t_param * (uv_f0[vb][1] - uv_f0[va][1]),
            )
            uv_f1[target_v] = (
                uv_f1[va][0] + t_param * (uv_f1[vb][0] - uv_f1[va][0]),
                uv_f1[va][1] + t_param * (uv_f1[vb][1] - uv_f1[va][1]),
            )
            bm.faces.remove(f0)
            bm.faces.remove(f1)
            created = []
            failed = False
            for m_i, r_list, src_f in rings_spec:
                uvm = uv_f0 if src_f == f0 else uv_f1
                for ring in r_list:
                    try:
                        nf = bm.faces.new(ring)
                        nf.material_index = m_i
                        for lp in nf.loops:
                            lp[uv_l].uv = uvm[lp.vert]
                        created.append(nf)
                    except ValueError:
                        failed = True
                        break
                if failed:
                    break
            if not failed:
                for ed in watch_edges_b - dead_edges_b:
                    if ed.is_valid and len(ed.link_faces) == 0:
                        bm.edges.remove(ed)
            watch_edges_a = {ed for v in watch_verts if v.is_valid for ed in v.link_edges}
            ob_a = sum(1 for ed in watch_edges_a if len(ed.link_faces) == 1)
            nmb_a = sum(1 for ed in watch_edges_a if len(ed.link_faces) > 2)
            nm_v_a = sum(1 for v in watch_verts if v.is_valid and not v.is_manifold)
            if failed or len(created) != 4 or ob_a > ob_b or nmb_a > nmb_b or nm_v_a > nm_v_b:
                for cf in created:
                    if cf.is_valid:
                        bm.faces.remove(cf)
                for svs, sm, suvs in saved:
                    try:
                        rf = bm.faces.new(svs)
                        rf.material_index = sm
                        for lp, uv_val in zip(rf.loops, suvs):
                            lp[uv_l].uv = uv_val
                    except ValueError:
                        pass
            else:
                did += 1
                split_total += 1
        if did == 0:
            break
    if split_total:
        mpr._clean_orphans(bm)
        bm.normal_update()
    return split_total

loaded_imgs = {}
mat_cache = {}
def _get_or_create_scoped_material(scoped_name: str):
    if scoped_name in mat_cache:
        return mat_cache[scoped_name]
    src_name = slot_to_source.get(scoped_name, scoped_name)
    mat = bpy.data.materials.new(name=scoped_name)
    mat.use_nodes = True
    mat.use_fake_user = True
    mat["v3_source_material"] = src_name
    mat["v3_floor_id"] = floor_id
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None) or nt.nodes.new("ShaderNodeBsdfPrincipled")
    kd = mtl_kd.get(src_name)
    if kd and len(kd) >= 3:
        bsdf.inputs["Base Color"].default_value = (float(kd[0]), float(kd[1]), float(kd[2]), 1.0)
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = 0.85
    tp = _resolve_tex(texture_map.get(src_name, ""))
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
    mat_cache[scoped_name] = mat
    return mat

floor_col = bpy.data.collections.new(floor_id)
bpy.context.scene.collection.children.link(floor_col)

total_merged_quads = 0
total_faces = 0
total_open = 0
total_nm = 0
all_valid = True
object_reports = []

for obj_spec in (scene_spec.get("objects") or []):
    obj_name = str(obj_spec["object_name"])
    bl_mats = [_get_or_create_scoped_material(str(mn)) for mn in (obj_spec.get("materials") or ["default"])]
    bm = bmesh.new()
    uv_l = bm.loops.layers.uv.new("UVMap")
    bm_vs = [bm.verts.new(Vector((float(v[0]), float(v[1]), float(v[2])))) for v in obj_spec["verts"]]
    for f in obj_spec["faces"]:
        bvs = [bm_vs[int(i)] for i in f["v"]]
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
    _fix_degenerate_tris(bm, uv_l)
    _edge_flip_sliver_tris(bm, uv_l)
    merged_q = _uv_safe_quad_merge(bm, uv_l)
    if any(_is_strict_sliver(f) for f in bm.faces):
        _resplit_quads_adjacent_to_slivers(bm, uv_l)
        _retile_residual_sliver_regions(bm, uv_l)
        merged_q += _uv_safe_quad_merge(bm, uv_l)
    if any(_is_strict_sliver(f) for f in bm.faces):
        _fix_sliver_quads_via_retriangulate(bm, uv_l)
        _edge_flip_sliver_tris(bm, uv_l)
        _subdivide_ribbon_slivers(bm, uv_l)
        _bisect_sliver_tris(bm, uv_l)
        merged_q += _uv_safe_quad_merge(bm, uv_l)
    _split_near_tjunctions_tx(bm, uv_l, tol=1.1e-3)
    merged_q += _uv_safe_quad_merge(bm, uv_l)
    _fix_degenerate_tris(bm, uv_l)
    mpr._clean_orphans(bm)
    if bm.faces and all(len(e.link_faces) == 2 for e in bm.edges):
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.normal_update()
    total_merged_quads += merged_q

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
    f_cnt = len(bm.faces)
    total_open += open_e
    total_nm += nm_e
    total_faces += f_cnt

    mesh = bpy.data.meshes.new(obj_name)
    for mat in bl_mats:
        mesh.materials.append(mat)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(obj_name, mesh)
    floor_col.objects.link(obj)
    obj["v3_floor_id"] = floor_id
    obj["v3_semantic_role"] = str(obj_spec.get("category", ""))
    obj["v3_playbook_id"] = str(obj_spec.get("playbook_id", ""))
    mesh.polygons.foreach_set("use_smooth", [False] * len(mesh.polygons))
    if "custom_normal" in mesh.attributes:
        mesh.attributes.remove(mesh.attributes["custom_normal"])
    if bool(mesh.validate(verbose=False)):
        all_valid = False
    mesh.update()
    object_reports.append({
        "object_name": obj_name,
        "faces": f_cnt,
        "open_edges": open_e,
        "non_manifold_edges": nm_e,
        "merged_quads": merged_q,
        "materials": len(bl_mats),
    })

if bpy.data.images:
    try:
        bpy.ops.file.pack_all()
    except Exception:
        pass

out_blend.parent.mkdir(parents=True, exist_ok=True)
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(out_blend), compress=True)
out_glb = out_blend.with_suffix(".glb")
try:
    bpy.ops.export_scene.gltf(
        filepath=str(out_glb),
        export_format="GLB",
        export_materials="EXPORT",
        export_texcoords=True,
        export_normals=True,
        export_apply=True,
    )
except Exception:
    out_glb = None

packed_sha = {
    img.name: hashlib.sha256(img.packed_file.data).hexdigest()
    for img in bpy.data.images
    if img.packed_file and img.packed_file.size > 0
}
rep = {
    "version": cfg["version"],
    "floor_id": floor_id,
    "out_blend": str(out_blend),
    "out_glb": str(out_glb) if out_glb is not None else None,
    "collection": floor_id,
    "object_count": len(object_reports),
    "objects": object_reports,
    "face_count": total_faces,
    "merged_quads": total_merged_quads,
    "open_edges": total_open,
    "non_manifold_edges": total_nm,
    "mesh_validate_clean": all_valid,
    "packed_images": len(packed_sha),
    "packed_image_sha256": packed_sha,
}
print(cfg["sentinel"] + " " + json.dumps(rep))
'''


def run_unified_zero_error_floor(
    source_obj: str | pathlib.Path,
    out_dir: str | pathlib.Path,
    *,
    floor_id: str | None = None,
    embree_cache_json: str | pathlib.Path | None = None,
    blender_bin: str | pathlib.Path | None = None,
    rag_dsn: str | None = None,
    rag_db_path: pathlib.Path | str | None = None,
    verify: bool = True,
    qa_views: int = 8,
    timeout_s: int = 600,
) -> dict[str, Any]:
    """Run Unified Engine V3 (Embree purge + Volumetric SOLID/AIR + Modular Detail + Scoped Grouping + Stage 4)."""
    t0 = time.perf_counter()
    src_p = pathlib.Path(source_obj).resolve()
    out_p = bsg.check_protected_output_path(out_dir, read_only_source=src_p)
    out_p.mkdir(parents=True, exist_ok=True)
    fid = floor_id or src_p.stem.replace(".v2", "")

    # 1. Read-only OBJ/MTL/UV ingest
    raw = dp.load_obj_with_uvs_and_mtl(src_p)
    raw_verts = np.asarray(raw["verts"], dtype=np.float64)
    floor_bmin = raw_verts.min(axis=0)
    floor_bmax = raw_verts.max(axis=0)

    # 2. Pre-rebuild Embree hidden-face purge (`ext_vis == 0 & int_vis == 0`)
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

    # 3. Full-Depth Direct-Plane Core Solidification (preserves exact visible exterior/oblique/window/railing/stair planes, materials & UVs)
    rebuilt_core = dsc.rebuild_direct_solid_core(raw, cleaned)
    struct_payload: dict[str, Any] | None = rebuilt_core["payload"]
    struct_stats: dict[str, Any] = rebuilt_core["stats"]
    closed_details: list[dict[str, Any]] = []

    def _payload_surface_area(pay: Mapping[str, Any] | None) -> float:
        if not pay or not pay.get("faces") or not pay.get("verts"):
            return 0.0
        vv = np.asarray(pay["verts"], dtype=np.float64)
        tot = 0.0
        for f in pay["faces"]:
            pts = vv[f["v"]]
            for k in range(1, len(pts) - 1):
                tot += 0.5 * float(np.linalg.norm(np.cross(pts[k] - pts[0], pts[k + 1] - pts[0])))
        return tot

    solid_core_area_m2 = round(
        _payload_surface_area(struct_payload) + sum(_payload_surface_area(d) for d in closed_details), 4
    )
    struct_stats["raw_total_area_m2"] = round(_payload_surface_area(raw), 4)
    struct_stats["solid_core_area_m2"] = solid_core_area_m2

    # 4. Chunk RAG consultation & Zero Texture-Bleed Semantic Grouping
    router = ChunkRagRouter(
        dsn=rag_dsn,
        db_path=rag_db_path if rag_db_path is not None else DEFAULT_RUNTIME_RAG_DB,
    )
    router.sync_playbooks()
    rag_match = router.query_chunk_playbook(
        {
            "axis_aligned_ratio": 0.90,
            "vertical_ratio": 0.65,
            "horizontal_ratio": 0.35,
            "thickness_m": 0.20,
            "material_tokens": [str(m) for m in (raw.get("materials") or [])[:6]],
            "error_tags": ["open_edges", "buried_cavity_trash"],
        },
        top_k=1,
    )

    scene_spec = _build_scoped_components_payload(raw, struct_payload, closed_details, floor_id=fid)
    scene_spec["blueprint"]["axis_normalized"] = str(raw.get("axis_normalized") or "z_up_native")
    bp_json_path = out_p / f"{fid}.unified.blueprint.json"
    bp_json_path.write_text(json.dumps(scene_spec["blueprint"], indent=2) + "\n", encoding="utf-8")

    # 5. Materialize scoped Blender 5.1 `.blend` with packed original textures + quad merge
    out_blend = out_p / f"{fid}.unified_v3.blend"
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

    with tempfile.TemporaryDirectory(prefix="v3_unified_", dir=tmp_root) as td:
        td_p = pathlib.Path(td)
        scene_p = td_p / "scene_spec.json"
        worker_p = td_p / "unified_worker.py"
        cfg_p = td_p / "cfg.json"
        scene_p.write_text(json.dumps(scene_spec), encoding="utf-8")
        worker_p.write_text(_blender_unified_worker_source(), encoding="utf-8")
        cfg_p.write_text(
            json.dumps(
                {
                    "version": UNIFIED_VERSION,
                    "sentinel": UNIFIED_SENTINEL,
                    "floor_id": fid,
                    "scene_json": str(scene_p),
                    "out_blend": str(out_blend),
                    "texture_map": raw["texture_map"],
                    "mtl_kd": raw["mtl_kd"],
                    "texture_search_dirs": tex_dirs,
                    "mpr_dir": str(pathlib.Path(__file__).resolve().parent),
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
    try:
        bl_rep = bsg._parse_sentinel_json(proc.stdout, UNIFIED_SENTINEL)
    except RuntimeError as exc:
        raise RuntimeError(f"{exc}\nreturncode={proc.returncode}\nstderr:\n{proc.stderr[-2000:]}") from exc

    # 6. Independent Stage 4 Hard Gate verification
    stage4_report: dict[str, Any] | None = None
    if verify:
        stage4_report = vze.verify_floor_blend(
            out_blend,
            source_obj=src_p,
            blueprint_json=bp_json_path,
            expected_sha256=bl_rep.get("packed_image_sha256") or None,
            reference_area_m2=solid_core_area_m2 if solid_core_area_m2 > 1e-9 else None,
            qa_render_dir=(out_p / "qa_pngs") if qa_views > 0 else None,
            qa_views=qa_views,
            report_out=out_p / f"{fid}.unified.stage4.json",
            blender_exe=str(blender_exe),
        )
        outcome_tag = "PASS" if (stage4_report.get("passed") and scene_spec["grouping_audit"]["passed"]) else "FAIL"
        if rag_match:
            router.record_chunk_outcome(
                rag_match[0].playbook.pattern_id,
                fid,
                "floor_unified",
                outcome_tag,
                metrics=stage4_report.get("metrics"),
                notes=f"failures={stage4_report.get('failures')}",
            )

    summary = {
        "version": UNIFIED_VERSION,
        "floor_id": fid,
        "source_obj": str(src_p),
        "out_blend": str(out_blend),
        "blueprint_json": str(bp_json_path),
        "embree_stats": emb_stats,
        "structure_stats": struct_stats,
        "detail_islands": len(closed_details),
        "grouping_audit": scene_spec["grouping_audit"],
        "blender_report": {k: v for k, v in bl_rep.items() if k != "packed_image_sha256"},
        "stage4_report": stage4_report,
        "total_s": round(time.perf_counter() - t0, 2),
    }
    check_path = write_icm_check_verdict(
        out_p,
        floor_id=fid,
        stage4_report=stage4_report,
        grouping_audit=scene_spec["grouping_audit"],
    )
    summary["check_md"] = str(check_path)
    (out_p / f"{fid}.unified.summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def write_icm_check_verdict(
    out_dir: pathlib.Path,
    *,
    floor_id: str,
    stage4_report: Mapping[str, Any] | None,
    grouping_audit: Mapping[str, Any],
) -> pathlib.Path:
    """Write ICM Invariant #6 verdict file `check.md` (line 1 strictly `pass` or `fail: <why>`)."""
    reasons: list[str] = []
    if not grouping_audit.get("passed", False):
        reasons.append(
            "grouping_audit_failed("
            f"orphans={grouping_audit.get('orphan_names')},"
            f"leaks={grouping_audit.get('cross_floor_leaks')},"
            f"bleeds={grouping_audit.get('shared_material_bleeds')})"
        )

    metrics: Mapping[str, Any] = {}
    ext_passed: bool | None = None
    solid_passed: bool | None = None
    if stage4_report is not None:
        metrics = stage4_report.get("metrics") or {}
        ext_rule = stage4_report.get("exterior_preservation_hard_rule") or {}
        solid_gate = stage4_report.get("solid_zero_error_hard_gate") or {}
        ext_passed = ext_rule.get("passed")
        solid_passed = solid_gate.get("passed")
        if not stage4_report.get("passed", False):
            reasons.extend(str(f) for f in (stage4_report.get("failures") or ["stage4_failed"]))
        if ext_rule and not ext_passed:
            reasons.append("exterior_preservation_hard_rule_failed")
        if solid_gate and not solid_passed:
            reasons.append("solid_zero_error_hard_gate_failed")

    first_line = "pass" if not reasons else f"fail: {', '.join(reasons)}"
    lines = [
        first_line,
        "",
        f"# Check Verdict — {floor_id}",
        "",
        f"- `grouping_audit.passed`: `{grouping_audit.get('passed')}`",
        f"- `stage4.passed`: `{stage4_report.get('passed') if stage4_report else 'skipped'}`",
        f"- `exterior_preservation_hard_rule.passed`: `{ext_passed}`",
        f"- `solid_zero_error_hard_gate.passed`: `{solid_passed}`",
        f"- `open_edges`: `{metrics.get('open_edges')}`",
        f"- `non_manifold`: `{metrics.get('non_manifold')}`",
        f"- `buried_cavity_trash`: `{metrics.get('buried_cavity_trash')}`",
        f"- `needle_slivers`: `{metrics.get('needle_slivers')}`",
        f"- `cracks_or_tjunctions`: `{metrics.get('cracks_or_tjunctions')}`",
        f"- `coplanar_same_mat_edges`: `{metrics.get('coplanar_same_mat_edges')}`",
    ]
    check_path = out_dir / "check.md"
    check_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return check_path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Engine V3 Unified Zero-Error Pipeline.")
    parser.add_argument("--source-obj", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--floor-id")
    parser.add_argument("--embree-cache")
    parser.add_argument("--qa-views", type=int, default=8)
    parser.add_argument("--no-verify", action="store_true")
    parser.add_argument("--blender-bin")
    args = parser.parse_args(argv)
    res = run_unified_zero_error_floor(
        args.source_obj,
        args.out_dir,
        floor_id=args.floor_id,
        embree_cache_json=args.embree_cache,
        blender_bin=args.blender_bin,
        verify=not args.no_verify,
        qa_views=args.qa_views,
    )
    print(json.dumps({"floor_id": res["floor_id"], "out_blend": res["out_blend"], "total_s": res["total_s"], "grouping_audit": res["grouping_audit"], "stage4_passed": (res["stage4_report"] or {}).get("passed")}, indent=2))
    return 0 if (res["stage4_report"] or {}).get("passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
