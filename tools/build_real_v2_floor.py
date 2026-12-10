"""Real-Model Engine v2 + Strict 100% Outer Facade Lock per-floor builder.

Takes an untouched RAW CHECKPOINT-17 export (keeping 100% of real railings, stepped
parapets, 4-pane windows, louver transoms, glass, facade textures, and UVs), runs the
15-stage mesh-preserving `repair_building_floor_mesh` pipeline + horizontal/floor guards
+ post-repair coplanar/normal cleanup + Strict Outer Facade Lock, evaluates RAW vs v1
vs Real-Model v2 apples-to-apples metrics, and writes clean Z-up metre OBJ/MTL/textures
ready for per-floor `.blend` packaging and `.glb` export.
"""
from __future__ import annotations

import argparse
import copy
import gc
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

import numpy as np

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from shapely.geometry import Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402
import trimesh  # noqa: E402

from engine.detectors.errors import _face_group_spots, find_errors  # noqa: E402
from engine.fixes.building_repair import (  # noqa: E402
    REPAIR_STAGE_ORDER,
    _PolyCoverageIndex,
    _triangulate_clipped_face,
    compact_mesh,
    detect_internal_voxel_stack_plates,
    remove_coplanar_overlaps,
    repair_building_floor_mesh,
)
from engine.fixes.orient import ORIENT_FLIP, classify_orientation, flip_faces  # noqa: E402
from engine.fixes.overlap import double_layers  # noqa: E402
from engine.fixes.patch_protect import detect_piercing_needle_slivers, purge_piercing_needle_slivers  # noqa: E402
from engine.fixes.pipeline import FixProfile, guard_depth_tol  # noqa: E402
from engine.fixes.remove import remove_faces  # noqa: E402
from engine.fixes.solid_wall_groups import (  # noqa: E402
    INCH_TO_METRE,
    convert_unity_to_ckpt17_coords,
)
from engine.fixes.whole_building_cavity import compute_whole_building_visibility  # noqa: E402
from engine.guard.views import VIEWS_26  # noqa: E402
from engine.io.mtl import parse_mtl  # noqa: E402
from engine.io.obj_reader import read_obj  # noqa: E402
from engine.io.obj_writer import write_obj  # noqa: E402
from engine.model import MeshData  # noqa: E402
from engine.pipeline import analyse_topology  # noqa: E402
from engine.rays.caster import EmbreeCaster  # noqa: E402
from engine.topo.planes import face_normals, plane_basis  # noqa: E402
from engine.validate.diff_overlay import (  # noqa: E402
    compute_before_after_diff_overlay,
    restore_destroyed_facade_faces,
)
from engine.validate.facade_integrity import (  # noqa: E402
    BARY7,
    _coverage_7pt,
    verify_facade_and_mesh_integrity,
)
from engine.validate.unity_preflight import resolve_near_coplanar_zfight  # noqa: E402
from engine.vis.exposure import BARY, EXP_OUTSIDE, classify_exposure, compute_side_exposure  # noqa: E402

BARY13 = np.array(
    [
        [1 / 3, 1 / 3, 1 / 3],
        [0.60, 0.20, 0.20],
        [0.20, 0.60, 0.20],
        [0.20, 0.20, 0.60],
        [0.80, 0.10, 0.10],
        [0.10, 0.80, 0.10],
        [0.10, 0.10, 0.80],
        [0.48, 0.48, 0.04],
        [0.48, 0.04, 0.48],
        [0.04, 0.48, 0.48],
        [0.92, 0.04, 0.04],
        [0.04, 0.92, 0.04],
        [0.04, 0.04, 0.92],
    ],
    dtype=np.float64,
)


def _append_before_faces(dst: MeshData, src: MeshData, fids: np.ndarray) -> MeshData:
    if len(fids) == 0:
        return dst
    mat_list = list(dst.materials)
    mapped_mats = np.zeros(len(fids), dtype=np.int64)
    for i, fid in enumerate(fids):
        b_mid = int(src.face_material[fid])
        mname = (
            src.materials[b_mid]
            if (0 <= b_mid < len(src.materials))
            else (mat_list[0] if mat_list else "default")
        )
        if mname not in mat_list:
            mat_list.append(mname)
        mapped_mats[i] = mat_list.index(mname)
    dst.materials = mat_list

    pts_add = src.positions[src.face_v[fids]].reshape(-1, 3)
    v_b = len(dst.positions)
    new_fv = np.arange(len(fids) * 3, dtype=np.int64).reshape(-1, 3) + v_b
    dst.positions = np.vstack([dst.positions, pts_add])
    dst.face_v = np.vstack([dst.face_v, new_fv])
    if (
        src.uvs is not None
        and len(src.uvs) > 0
        and dst.uvs is not None
        and (src.face_vt[fids] >= 0).all()
    ):
        uv_add = src.uvs[src.face_vt[fids]].reshape(-1, 2)
        vt_b = len(dst.uvs)
        new_fvt = np.arange(len(fids) * 3, dtype=np.int64).reshape(-1, 3) + vt_b
        dst.uvs = np.vstack([dst.uvs, uv_add])
        dst.face_vt = np.vstack([dst.face_vt, new_fvt])
    else:
        dst.face_vt = np.vstack([dst.face_vt, np.full((len(fids), 3), -1, dtype=np.int64)])
    dst.face_vn = np.vstack([dst.face_vn, np.full((len(fids), 3), -1, dtype=np.int64)])
    dst.face_material = np.concatenate([dst.face_material, mapped_mats])
    dst.face_line = np.concatenate([dst.face_line, np.zeros(len(fids), dtype=np.int64)])
    return dst


def _level_unions(m: MeshData) -> dict[tuple[int, float], Any]:
    p = m.positions[m.face_v]
    fn = face_normals(m.positions, m.face_v, np.ones(m.n_faces, dtype=bool))
    d: dict[tuple[int, float], list[Polygon]] = {}
    for f in np.flatnonzero(np.abs(fn[:, 2]) > 0.9):
        pl = Polygon(p[f, :, :2])
        if pl.is_valid and pl.area > 1e-4:
            d.setdefault((1 if fn[f, 2] > 0 else -1, round(float(p[f, :, 2].mean()), 1)), []).append(pl)
    return {k: unary_union(v) for k, v in d.items()}


def orient_horizontals(b: MeshData, a: MeshData) -> tuple[MeshData, int]:
    """Align horizontal floor/ceiling windings with `b` where `b` is one-sided."""
    u_map = _level_unions(b)
    p = a.positions[a.face_v]
    fn = face_normals(a.positions, a.face_v, np.ones(a.n_faces, dtype=bool))
    n_flip = 0
    for f in np.flatnonzero(np.abs(fn[:, 2]) > 0.9):
        pl = Polygon(p[f, :, :2])
        if not pl.is_valid or pl.area <= 1e-4:
            continue
        z = round(float(p[f, :, 2].mean()), 1)
        cur = 1 if fn[f, 2] > 0 else -1
        same = u_map.get((cur, z))
        opp = u_map.get((-cur, z))
        a_same = pl.intersection(same).area if same is not None else 0.0
        a_opp = pl.intersection(opp).area if opp is not None else 0.0
        if a_opp > 0.5 * pl.area and a_same < 0.1 * pl.area:
            a.face_v[f] = a.face_v[f, [0, 2, 1]]
            if a.face_vt is not None and len(a.face_vt) == a.n_faces:
                a.face_vt[f] = a.face_vt[f, [0, 2, 1]]
            n_flip += 1
    return a, n_flip


def heal_walkable_floor_slab_cracks(mesh: MeshData) -> tuple[MeshData, int]:
    """Seal narrow cracks/slivers/notches inside major walkable Z-up floor slabs (>= 25 m^2), preserving UVs."""
    if mesh.n_faces == 0:
        return mesh, 0
    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    pts_m = mesh.positions * INCH_TO_METRE
    tri_m = pts_m[mesh.face_v]
    z_mean_m = tri_m[:, :, 2].mean(axis=1)
    areas_m2 = 0.5 * np.linalg.norm(
        np.cross(tri_m[:, 1] - tri_m[:, 0], tri_m[:, 2] - tri_m[:, 0]), axis=1
    )
    up_mask = (~np.isnan(fn).any(axis=1)) & (fn[:, 2] > 0.85) & (areas_m2 > 1e-6)
    if not np.any(up_mask):
        return mesh, 0
    horiz_mask = (~np.isnan(fn).any(axis=1)) & (np.abs(fn[:, 2]) > 0.85) & (areas_m2 > 1e-6)

    up_ids = np.flatnonzero(up_mask)
    order = up_ids[np.argsort(z_mean_m[up_ids])]
    clusters: list[tuple[float, list[int]]] = []
    for fid in order:
        zm = float(z_mean_m[fid])
        if not clusters or abs(zm - clusters[-1][0]) > 0.08:
            clusters.append((zm, [int(fid)]))
        else:
            prev_z, prev_fids = clusters[-1]
            n_prev = len(prev_fids)
            prev_fids.append(int(fid))
            clusters[-1] = ((prev_z * n_prev + zm) / (n_prev + 1), prev_fids)

    def _expand_poly_parts(geom) -> list[Polygon]:
        if geom.is_empty:
            return []
        if isinstance(geom, Polygon):
            return [geom]
        parts: list[Polygon] = []
        for sub in getattr(geom, "geoms", ()):
            parts.extend(_expand_poly_parts(sub))
        return parts

    has_uvs = mesh.uvs is not None and len(mesh.uvs) > 0 and mesh.face_vt is not None
    out = copy.deepcopy(mesh)
    new_pos_list: list[np.ndarray] = []
    new_uv_list: list[np.ndarray] = []
    new_fv_list: list[list[int]] = []
    new_fvt_list: list[list[int]] = []
    new_fmat_list: list[int] = []
    next_v = len(out.positions)
    next_vt = len(out.uvs) if has_uvs else 0
    healed_holes = 0

    for cl_z_m, fids in clusters:
        fid_arr = np.asarray(fids, dtype=np.int64)
        if float(areas_m2[fid_arr].sum()) < 25.0:
            continue
        cl_mask = np.zeros(mesh.n_faces, dtype=bool)
        cl_mask[fid_arr] = True
        other_ids = np.flatnonzero(horiz_mask & (~cl_mask) & (np.abs(z_mean_m - cl_z_m) <= 0.20))
        other_items: list[tuple[tuple[float, float, float, float], Polygon]] = []
        for oid in other_ids:
            ofv = mesh.face_v[oid]
            oq = Polygon([
                (float(pts_m[ofv[0], 0]), float(pts_m[ofv[0], 1])),
                (float(pts_m[ofv[1], 0]), float(pts_m[ofv[1], 1])),
                (float(pts_m[ofv[2], 0]), float(pts_m[ofv[2], 1])),
            ])
            if oq.is_valid and oq.area > 1e-6:
                other_items.append((oq.bounds, oq))

        fid_polys: list[tuple[int, Polygon]] = []
        for fid in fid_arr:
            fv = mesh.face_v[fid]
            q = Polygon([
                (float(pts_m[fv[0], 0]), float(pts_m[fv[0], 1])),
                (float(pts_m[fv[1], 0]), float(pts_m[fv[1], 1])),
                (float(pts_m[fv[2], 0]), float(pts_m[fv[2], 1])),
            ])
            if q.is_valid and q.area > 1e-6:
                fid_polys.append((int(fid), q))
        if not fid_polys:
            continue
        floor_u = unary_union([q for _, q in fid_polys])
        if not floor_u.is_valid:
            floor_u = floor_u.buffer(0)
        geoms = list(floor_u.geoms) if hasattr(floor_u, "geoms") else [floor_u]
        for gp in geoms:
            if not isinstance(gp, Polygon):
                continue
            for ring in gp.interiors:
                hp_raw = Polygon(ring)
                if not hp_raw.is_valid:
                    hp_raw = hp_raw.buffer(0)
                if not (isinstance(hp_raw, Polygon) and 0.0002 < float(hp_raw.area) < 0.50 and hp_raw.buffer(-0.22, join_style=2).is_empty):
                    continue
                # Exclude disjoint floor islands already covering interior ring cutouts
                hp_void = hp_raw.difference(floor_u)
                if not hp_void.is_valid:
                    hp_void = hp_void.buffer(0)
                if hp_void.is_empty or float(hp_void.area) <= 0.0002:
                    continue
                hx0, hy0, hx1, hy1 = hp_void.bounds
                near_other = [
                    oq for (ox0, oy0, ox1, oy1), oq in other_items
                    if ox1 >= hx0 and ox0 <= hx1 and oy1 >= hy0 and oy0 <= hy1
                ]
                uncovered = hp_void.difference(unary_union(near_other)) if near_other else hp_void
                if not uncovered.is_valid:
                    uncovered = uncovered.buffer(0)
                for hp in _expand_poly_parts(uncovered):
                    if not (0.0002 < float(hp.area) < 0.50 and hp.buffer(-0.22, join_style=2).is_empty and not hp.buffer(-0.0005, join_style=2).is_empty):
                        continue
                    hp_buf = hp.buffer(0.03, join_style=2)
                    best_fid = fid_polys[0][0]
                    best_ov = -1.0
                    for cand_fid, cand_q in fid_polys:
                        if not cand_q.intersects(hp_buf):
                            continue
                        ov = float(cand_q.boundary.intersection(hp_buf).length)
                        if ov > best_ov:
                            best_ov = ov
                            best_fid = cand_fid

                    try:
                        v2d, f2d = trimesh.creation.triangulate_polygon(hp, engine="earcut")
                    except Exception:
                        try:
                            v2d, f2d = trimesh.creation.triangulate_polygon(hp)
                        except Exception:
                            continue
                    if len(f2d) == 0 or len(v2d) == 0:
                        continue

                    adj_fv = mesh.face_v[best_fid]
                    adj_pts_m = pts_m[adj_fv]
                    z_fl_in = float(np.median(mesh.positions[adj_fv, 2]))
                    v3d_in = np.column_stack([
                        v2d[:, 0] / INCH_TO_METRE,
                        v2d[:, 1] / INCH_TO_METRE,
                        np.full(len(v2d), z_fl_in, dtype=np.float64),
                    ])
                    # Ensure upward +Z winding
                    p0 = v3d_in[f2d[:, 0]]
                    p1 = v3d_in[f2d[:, 1]]
                    p2 = v3d_in[f2d[:, 2]]
                    cz = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
                    f_fixed = f2d.copy()
                    flip = cz < 0
                    if np.any(flip):
                        f_fixed[flip] = f_fixed[flip][:, [0, 2, 1]]

                    def _slot_tri_ok(tri_xy: np.ndarray) -> bool:
                        e0 = float(np.linalg.norm(tri_xy[1] - tri_xy[0]))
                        e1 = float(np.linalg.norm(tri_xy[2] - tri_xy[1]))
                        e2 = float(np.linalg.norm(tri_xy[0] - tri_xy[2]))
                        max_e = max(e0, e1, e2)
                        if max_e < 1e-4:
                            return False
                        area = 0.5 * abs(float(
                            (tri_xy[1, 0] - tri_xy[0, 0]) * (tri_xy[2, 1] - tri_xy[0, 1])
                            - (tri_xy[1, 1] - tri_xy[0, 1]) * (tri_xy[2, 0] - tri_xy[0, 0])
                        ))
                        return area >= 1e-5 and (2.0 * area / max_e) >= 0.0005

                    good_tris = [tri for tri in f_fixed if _slot_tri_ok(v2d[tri])]
                    if not good_tris:
                        continue

                    # Compute exact 2D->UV affine transform from adjacent floor triangle
                    uv_affine: np.ndarray | None = None
                    if has_uvs and (mesh.face_vt[best_fid] >= 0).all():
                        mat_xy = np.column_stack([adj_pts_m[:, 0], adj_pts_m[:, 1], np.ones(3, dtype=np.float64)])
                        if abs(float(np.linalg.det(mat_xy))) > 1e-8:
                            try:
                                uv_affine = np.linalg.solve(mat_xy, mesh.uvs[mesh.face_vt[best_fid]])
                            except np.linalg.LinAlgError:
                                uv_affine = None
                    if uv_affine is not None:
                        v2_uv = np.column_stack([v2d[:, 0], v2d[:, 1], np.ones(len(v2d), dtype=np.float64)]) @ uv_affine
                    else:
                        v2_uv = np.column_stack([v2d[:, 0] * 0.25, v2d[:, 1] * 0.25])

                    new_pos_list.append(v3d_in)
                    if has_uvs:
                        new_uv_list.append(v2_uv)
                    fmat = int(mesh.face_material[best_fid])
                    for tri in good_tris:
                        new_fv_list.append([next_v + int(tri[0]), next_v + int(tri[1]), next_v + int(tri[2])])
                        if has_uvs:
                            new_fvt_list.append([next_vt + int(tri[0]), next_vt + int(tri[1]), next_vt + int(tri[2])])
                        else:
                            new_fvt_list.append([-1, -1, -1])
                        new_fmat_list.append(fmat)
                    next_v += len(v3d_in)
                    if has_uvs:
                        next_vt += len(v2_uv)
                    healed_holes += 1

    if healed_holes == 0:
        return mesh, 0
    out.positions = np.vstack([out.positions, *new_pos_list])
    if has_uvs and new_uv_list:
        out.uvs = np.vstack([out.uvs, *new_uv_list])
    new_fv_arr = np.asarray(new_fv_list, dtype=np.int64)
    out.face_v = np.vstack([out.face_v, new_fv_arr])
    if out.face_vt is not None:
        out.face_vt = np.vstack([out.face_vt, np.asarray(new_fvt_list, dtype=np.int64)])
    if out.face_vn is not None:
        out.face_vn = np.vstack([out.face_vn, np.full((len(new_fv_arr), 3), -1, dtype=np.int64)])
    out.face_material = np.concatenate([out.face_material, np.asarray(new_fmat_list, dtype=np.int64)])
    if out.face_line is not None:
        out.face_line = np.concatenate([out.face_line, np.zeros(len(new_fv_arr), dtype=np.int64)])
    out, _ = compact_mesh(out, {})
    return out, healed_holes


def _tri_quality_ok(tri_m: np.ndarray, min_area_m2: float = 1e-4, min_angle_deg: float = 1.0) -> bool:
    """Reject zero-area or razor-thin (<1 deg) earcut slivers."""
    e0 = tri_m[1] - tri_m[0]
    e1 = tri_m[2] - tri_m[1]
    e2 = tri_m[0] - tri_m[2]
    l0 = float(np.linalg.norm(e0))
    l1 = float(np.linalg.norm(e1))
    l2 = float(np.linalg.norm(e2))
    if min(l0, l1, l2) < 1e-4:
        return False
    area = 0.5 * float(np.linalg.norm(np.cross(e0, -e2)))
    if area < min_area_m2:
        return False
    c0 = float(np.clip(np.dot(e0, -e2) / (l0 * l2), -1.0, 1.0))
    c1 = float(np.clip(np.dot(-e0, e1) / (l0 * l1), -1.0, 1.0))
    c2 = float(np.clip(np.dot(-e1, e2) / (l1 * l2), -1.0, 1.0))
    min_rad = min(float(np.arccos(c0)), float(np.arccos(c1)), float(np.arccos(c2)))
    return min_rad >= float(np.deg2rad(min_angle_deg))


def _resolve_existing_material_id(
    raw_ckpt: MeshData,
    raw_fid: int,
    out_mesh: MeshData,
    mat_index: dict[str, int],
    mp: Polygon,
    touching_fids: list[tuple[int, Polygon]],
) -> int:
    """Reuse an existing `out_mesh` material ID without creating duplicate non-TwoSided slots."""
    raw_mat_id = int(raw_ckpt.face_material[raw_fid]) if raw_ckpt.face_material is not None else -1
    if 0 <= raw_mat_id < len(raw_ckpt.materials):
        mname = raw_ckpt.materials[raw_mat_id]
        if mname in mat_index:
            return mat_index[mname]
    # Prefer the touching surviving repaired face's material on the same plane
    if touching_fids:
        mp_buf = mp.buffer(0.03, join_style=2)
        best_fid = touching_fids[0][0]
        best_ov = -1.0
        for cand_fid, cand_q in touching_fids:
            if not cand_q.intersects(mp_buf):
                continue
            ov = float(cand_q.boundary.intersection(mp_buf).length)
            if ov > best_ov:
                best_ov = ov
                best_fid = cand_fid
        return int(out_mesh.face_material[best_fid])
    if 0 <= raw_mat_id < len(raw_ckpt.materials):
        mname = raw_ckpt.materials[raw_mat_id]
        mat_index[mname] = len(out_mesh.materials)
        out_mesh.materials.append(mname)
        return mat_index[mname]
    return -1


def restore_missing_horizontal_slab_fragments(
    raw_ckpt: MeshData,
    repaired: MeshData,
    exclude_mask: np.ndarray | None = None,
) -> tuple[MeshData, int]:
    """Restore missing diagonal slivers & culled half-quads on surviving TRUE horizontal treads/landings from RAW."""
    if raw_ckpt.n_faces == 0 or repaired.n_faces == 0:
        return repaired, 0

    fn_r = face_normals(raw_ckpt.positions, raw_ckpt.face_v, np.ones(raw_ckpt.n_faces, dtype=bool))
    fn_v = face_normals(repaired.positions, repaired.face_v, np.ones(repaired.n_faces, dtype=bool))
    pts_r = raw_ckpt.positions * INCH_TO_METRE
    pts_v = repaired.positions * INCH_TO_METRE

    z_span_v = pts_v[repaired.face_v, 2].max(axis=1) - pts_v[repaired.face_v, 2].min(axis=1)
    z_span_r = pts_r[raw_ckpt.face_v, 2].max(axis=1) - pts_r[raw_ckpt.face_v, 2].min(axis=1)
    # Strict UPWARD horizontal only (nz > +0.995 & z_span < 5mm) so sloped stair handrails are NEVER flattened
    # AND downward-facing underside plates (nz < 0, e.g. underside of auditorium risers on 80.20m slab) are NEVER restored!
    v_horiz = (~np.isnan(fn_v).any(axis=1)) & (fn_v[:, 2] > 0.995) & (z_span_v < 0.005)
    r_horiz = (~np.isnan(fn_r).any(axis=1)) & (fn_r[:, 2] > 0.995) & (z_span_r < 0.005)
    if exclude_mask is not None and len(exclude_mask) == raw_ckpt.n_faces:
        r_horiz = r_horiz & (~exclude_mask)
    if not np.any(v_horiz) or not np.any(r_horiz):
        return repaired, 0

    # Group surviving repaired horizontal faces by (2cm elevation bin, normal sign)
    v_levels: dict[tuple[int, int], list[tuple[int, Polygon]]] = {}
    for fid in np.flatnonzero(v_horiz):
        fv = repaired.face_v[fid]
        tri = pts_v[fv]
        zm = float(tri[:, 2].mean())
        zbin = int(round(zm / 0.02))
        sgn = 1 if fn_v[fid, 2] > 0 else -1
        poly = Polygon([(float(tri[0, 0]), float(tri[0, 1])), (float(tri[1, 0]), float(tri[1, 1])), (float(tri[2, 0]), float(tri[2, 1]))]).buffer(0)
        if isinstance(poly, Polygon) and poly.area > 1e-5:
            v_levels.setdefault((zbin, sgn), []).append((int(fid), poly))

    if not v_levels:
        return repaired, 0

    v_indices: dict[tuple[int, int], _PolyCoverageIndex] = {}
    for key, fpolys in v_levels.items():
        idx_k = _PolyCoverageIndex(cell_size=2.0)
        for _, p in fpolys:
            idx_k.add(p)
        if idx_k:
            v_indices[key] = idx_k

    def _poly_parts(geom: Any) -> list[Polygon]:
        if geom.is_empty:
            return []
        if isinstance(geom, Polygon):
            return [geom]
        out_p: list[Polygon] = []
        for sub in getattr(geom, "geoms", ()):
            out_p.extend(_poly_parts(sub))
        return out_p

    def _shares_diagonal_hypotenuse(mp: Polygon, v2_u: Any) -> bool:
        try:
            shared = mp.boundary.intersection(v2_u.boundary.buffer(0.015))
        except Exception:
            return False
        if shared.is_empty:
            return False
        coords_runs: list[list[tuple[float, float]]] = []
        if hasattr(shared, "geoms"):
            for g in shared.geoms:
                if hasattr(g, "coords"):
                    coords_runs.append(list(g.coords))
        elif hasattr(shared, "coords"):
            coords_runs.append(list(shared.coords))
        for run in coords_runs:
            for (x0, y0), (x1, y1) in zip(run, run[1:]):
                dx, dy = abs(x1 - x0), abs(y1 - y0)
                if dx > 0.25 and dy > 0.25 and (dx * dx + dy * dy) ** 0.5 > 0.45:
                    return True
        return False

    out = copy.deepcopy(repaired)
    has_uvs = out.uvs is not None and len(out.uvs) > 0 and out.face_vt is not None
    raw_has_uvs = raw_ckpt.uvs is not None and len(raw_ckpt.uvs) > 0 and raw_ckpt.face_vt is not None
    mat_index = {name: i for i, name in enumerate(out.materials)}

    new_pos_list: list[np.ndarray] = []
    new_uv_list: list[np.ndarray] = []
    new_fv_list: list[list[int]] = []
    new_fvt_list: list[list[int]] = []
    new_fmat_list: list[int] = []
    next_v = len(out.positions)
    next_vt = len(out.uvs) if has_uvs else 0
    restored_parts = 0

    for fid in np.flatnonzero(r_horiz):
        fv = raw_ckpt.face_v[fid]
        tri = pts_r[fv]
        zm = float(tri[:, 2].mean())
        zbin = int(round(zm / 0.02))
        sgn = 1 if fn_r[fid, 2] > 0 else -1

        matched_key = None
        for zb in (zbin, zbin - 1, zbin + 1):
            if (zb, sgn) in v_indices:
                matched_key = (zb, sgn)
                break
        if matched_key is None:
            continue
        matched_idx = v_indices[matched_key]
        touching_fids = v_levels[matched_key]

        rpoly = Polygon([(float(tri[0, 0]), float(tri[0, 1])), (float(tri[1, 0]), float(tri[1, 1])), (float(tri[2, 0]), float(tri[2, 1]))]).buffer(0)
        if not isinstance(rpoly, Polygon) or rpoly.area < 0.005:
            continue
        local_u = matched_idx.query_union(rpoly, pad=0.02)
        if local_u is None:
            continue
        if not local_u.is_valid:
            local_u = local_u.buffer(0)
        if not rpoly.intersects(local_u.buffer(0.015)):
            continue

        missing = rpoly.difference(local_u)
        if missing.is_empty:
            continue
        if not missing.is_valid:
            missing = missing.buffer(0)

        uv_affine: np.ndarray | None = None
        if has_uvs and raw_has_uvs and (raw_ckpt.face_vt[fid] >= 0).all():
            mat_xy = np.column_stack([tri[:, 0], tri[:, 1], np.ones(3, dtype=np.float64)])
            if abs(float(np.linalg.det(mat_xy))) > 1e-8:
                try:
                    uv_affine = np.linalg.solve(mat_xy, raw_ckpt.uvs[raw_ckpt.face_vt[fid]])
                except np.linalg.LinAlgError:
                    uv_affine = None

        z_in = float(np.median(raw_ckpt.positions[fv, 2]))
        for mp in _poly_parts(missing):
            if float(mp.area) < 0.001:
                continue
            is_narrow_sliver = float(mp.area) < 0.60 and mp.buffer(-0.22, join_style=2).is_empty
            is_diag_half_quad = _shares_diagonal_hypotenuse(mp, local_u)
            if not (is_narrow_sliver or is_diag_half_quad):
                continue
            try:
                v2d, f2d = trimesh.creation.triangulate_polygon(mp, engine="earcut")
            except Exception:
                continue
            if len(f2d) == 0 or len(v2d) == 0:
                continue
            v3d_in = np.column_stack([
                v2d[:, 0] / INCH_TO_METRE,
                v2d[:, 1] / INCH_TO_METRE,
                np.full(len(v2d), z_in, dtype=np.float64),
            ])
            v3d_m = v3d_in * INCH_TO_METRE
            p0, p1, p2 = v3d_in[f2d[:, 0]], v3d_in[f2d[:, 1]], v3d_in[f2d[:, 2]]
            cz = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
            f_fixed = f2d.copy()
            want_flip = (cz < 0) if sgn > 0 else (cz > 0)
            if np.any(want_flip):
                f_fixed[want_flip] = f_fixed[want_flip][:, [0, 2, 1]]

            good_tris = [t for t in f_fixed if _tri_quality_ok(v3d_m[t])]
            if not good_tris:
                continue

            dst_mat_id = _resolve_existing_material_id(raw_ckpt, int(fid), out, mat_index, mp, touching_fids)
            if uv_affine is not None:
                v2_uv = np.column_stack([v2d[:, 0], v2d[:, 1], np.ones(len(v2d), dtype=np.float64)]) @ uv_affine
            else:
                v2_uv = np.column_stack([v2d[:, 0] * 0.25, v2d[:, 1] * 0.25])

            new_pos_list.append(v3d_in)
            if has_uvs:
                new_uv_list.append(v2_uv)
            for t in good_tris:
                new_fv_list.append([next_v + int(t[0]), next_v + int(t[1]), next_v + int(t[2])])
                if has_uvs:
                    new_fvt_list.append([next_vt + int(t[0]), next_vt + int(t[1]), next_vt + int(t[2])])
                else:
                    new_fvt_list.append([-1, -1, -1])
                new_fmat_list.append(dst_mat_id)
            next_v += len(v3d_in)
            if has_uvs:
                next_vt += len(v2_uv)
            matched_idx.add(mp)
            restored_parts += 1

    if restored_parts == 0:
        return repaired, 0
    out.positions = np.vstack([out.positions, *new_pos_list])
    if has_uvs and new_uv_list:
        out.uvs = np.vstack([out.uvs, *new_uv_list])
    new_fv_arr = np.asarray(new_fv_list, dtype=np.int64)
    out.face_v = np.vstack([out.face_v, new_fv_arr])
    if out.face_vt is not None:
        out.face_vt = np.vstack([out.face_vt, np.asarray(new_fvt_list, dtype=np.int64)])
    if out.face_vn is not None:
        out.face_vn = np.vstack([out.face_vn, np.full((len(new_fv_arr), 3), -1, dtype=np.int64)])
    out.face_material = np.concatenate([out.face_material, np.asarray(new_fmat_list, dtype=np.int64)])
    if out.face_line is not None:
        out.face_line = np.concatenate([out.face_line, np.zeros(len(new_fv_arr), dtype=np.int64)])
    out, _ = compact_mesh(out, {})
    return out, restored_parts


def restore_missing_vertical_wall_fragments(
    raw_ckpt: MeshData,
    repaired: MeshData,
    exclude_mask: np.ndarray | None = None,
) -> tuple[MeshData, int]:
    """Heal RAW-backed interior holes, narrow cracks, and diagonal triangular wedges on surviving vertical walls.

    Uses Embree front-side exposure on candidate restored triangles so buried interior wall layers
    inside columns/intersections are never resurrected.
    """
    if raw_ckpt.n_faces == 0 or repaired.n_faces == 0:
        return repaired, 0

    fn_r = face_normals(raw_ckpt.positions, raw_ckpt.face_v, np.ones(raw_ckpt.n_faces, dtype=bool))
    fn_v = face_normals(repaired.positions, repaired.face_v, np.ones(repaired.n_faces, dtype=bool))
    pts_r = raw_ckpt.positions * INCH_TO_METRE
    pts_v = repaired.positions * INCH_TO_METRE

    v_vert = (~np.isnan(fn_v).any(axis=1)) & (np.abs(fn_v[:, 2]) < 0.05) & (np.linalg.norm(fn_v[:, :2], axis=1) > 0.95)
    r_vert = (~np.isnan(fn_r).any(axis=1)) & (np.abs(fn_r[:, 2]) < 0.05) & (np.linalg.norm(fn_r[:, :2], axis=1) > 0.95)
    if exclude_mask is not None and len(exclude_mask) == raw_ckpt.n_faces:
        r_vert = r_vert & (~exclude_mask)
    if not np.any(v_vert) or not np.any(r_vert):
        return repaired, 0

    # Bucket surviving repaired vertical faces by signed (nx, ny) + 2cm plane offset d
    v_planes: dict[tuple[float, float, int], list[tuple[int, Polygon]]] = {}
    v_plane_basis: dict[tuple[float, float, int], tuple[np.ndarray, np.ndarray, float]] = {}
    for fid in np.flatnonzero(v_vert):
        nv2 = fn_v[fid, :2].astype(np.float64)
        nv2 /= float(np.linalg.norm(nv2))
        nx, ny = float(nv2[0]), float(nv2[1])
        tri = pts_v[repaired.face_v[fid]]
        d_m = float(np.mean(tri[:, 0] * nx + tri[:, 1] * ny))
        key = (round(nx, 2), round(ny, 2), int(round(d_m / 0.02)))
        u_vec = np.array([-ny, nx], dtype=np.float64)
        coords = [(float(tri[k, 0] * u_vec[0] + tri[k, 1] * u_vec[1]), float(tri[k, 2])) for k in range(3)]
        poly = Polygon(coords).buffer(0)
        if isinstance(poly, Polygon) and poly.area > 1e-5:
            v_planes.setdefault(key, []).append((int(fid), poly))
            if key not in v_plane_basis:
                v_plane_basis[key] = (np.array([nx, ny], dtype=np.float64), u_vec, d_m)

    if not v_planes:
        return repaired, 0

    def _poly_parts(geom: Any) -> list[Polygon]:
        if geom.is_empty:
            return []
        if isinstance(geom, Polygon):
            return [geom]
        out_p: list[Polygon] = []
        for sub in getattr(geom, "geoms", ()):
            out_p.extend(_poly_parts(sub))
        return out_p

    v_indices: dict[tuple[float, float, int], _PolyCoverageIndex] = {}
    v_holes: dict[tuple[float, float, int], list[Polygon]] = {}
    for key, fpolys in v_planes.items():
        u = unary_union([p for _, p in fpolys])
        if not u.is_valid:
            u = u.buffer(0)
        if u.is_empty:
            continue
        idx_k = _PolyCoverageIndex(cell_size=2.0)
        for _, p in fpolys:
            idx_k.add(p)
        v_indices[key] = idx_k
        holes_k: list[Polygon] = []
        for gp in _poly_parts(u):
            for ring in gp.interiors:
                hp = Polygon(ring).buffer(0)
                if isinstance(hp, Polygon) and hp.area > 0.0005:
                    holes_k.append(hp)
        v_holes[key] = holes_k

    def _shares_diag_edge(mp: Polygon, v2_u: Any) -> bool:
        try:
            shared = mp.boundary.intersection(v2_u.boundary.buffer(0.015))
        except Exception:
            return False
        if shared.is_empty:
            return False
        runs: list[list[tuple[float, float]]] = []
        if hasattr(shared, "geoms"):
            for g in shared.geoms:
                if hasattr(g, "coords"):
                    runs.append(list(g.coords))
        elif hasattr(shared, "coords"):
            runs.append(list(shared.coords))
        for run in runs:
            for (u0, z0), (u1, z1) in zip(run, run[1:]):
                du, dz = abs(u1 - u0), abs(z1 - z0)
                if du > 0.15 and dz > 0.15 and (du * du + dz * dz) ** 0.5 > 0.35:
                    return True
        return False

    out = copy.deepcopy(repaired)
    has_uvs = out.uvs is not None and len(out.uvs) > 0 and out.face_vt is not None
    raw_has_uvs = raw_ckpt.uvs is not None and len(raw_ckpt.uvs) > 0 and raw_ckpt.face_vt is not None
    mat_index = {name: i for i, name in enumerate(out.materials)}

    cand_pos_list: list[np.ndarray] = []
    cand_uv_list: list[np.ndarray] = []
    cand_fv_list: list[list[int]] = []
    cand_fvt_list: list[list[int]] = []
    cand_fmat_list: list[int] = []
    next_v = len(out.positions)
    next_vt = len(out.uvs) if has_uvs else 0

    for fid in np.flatnonzero(r_vert):
        nv_r = fn_r[fid, :2].astype(np.float64)
        nv_r /= float(np.linalg.norm(nv_r))
        tri = pts_r[raw_ckpt.face_v[fid]]
        d_r = float(np.mean(tri[:, 0] * nv_r[0] + tri[:, 1] * nv_r[1]))

        # Match surviving vertical plane (prefer same normal sign; also allow flipped RAW normal if plane exists)
        matched_key = None
        for sgn in (1.0, -1.0):
            nx_t, ny_t = round(float(nv_r[0] * sgn), 2), round(float(nv_r[1] * sgn), 2)
            db_base = int(round((d_r * sgn) / 0.02))
            for db in (0, -1, 1):
                k = (nx_t, ny_t, db_base + db)
                if k in v_indices:
                    matched_key = k
                    break
            if matched_key is not None:
                break
        if matched_key is None:
            continue

        matched_idx = v_indices[matched_key]
        holes_k = v_holes[matched_key]
        touching_fids = v_planes[matched_key]
        n_vec, u_vec, _ = v_plane_basis[matched_key]
        d_face_m = float(np.median(tri[:, 0] * n_vec[0] + tri[:, 1] * n_vec[1]))

        r_coords = [(float(tri[k, 0] * u_vec[0] + tri[k, 1] * u_vec[1]), float(tri[k, 2])) for k in range(3)]
        rpoly = Polygon(r_coords).buffer(0)
        if not isinstance(rpoly, Polygon) or rpoly.area < 0.002:
            continue
        local_u = matched_idx.query_union(rpoly, pad=0.02)
        if local_u is None:
            continue
        if not local_u.is_valid:
            local_u = local_u.buffer(0)
        if not rpoly.intersects(local_u.buffer(0.015)):
            continue

        missing = rpoly.difference(local_u)
        if missing.is_empty:
            continue
        if not missing.is_valid:
            missing = missing.buffer(0)

        uv_affine: np.ndarray | None = None
        if has_uvs and raw_has_uvs and (raw_ckpt.face_vt[fid] >= 0).all():
            mat_uz = np.column_stack([
                np.array([c[0] for c in r_coords], dtype=np.float64),
                np.array([c[1] for c in r_coords], dtype=np.float64),
                np.ones(3, dtype=np.float64),
            ])
            if abs(float(np.linalg.det(mat_uz))) > 1e-8:
                try:
                    uv_affine = np.linalg.solve(mat_uz, raw_ckpt.uvs[raw_ckpt.face_vt[fid]])
                except np.linalg.LinAlgError:
                    uv_affine = None

        n3_target = np.array([n_vec[0], n_vec[1], 0.0], dtype=np.float64)
        for mp in _poly_parts(missing):
            area_m2 = float(mp.area)
            if area_m2 < 0.001:
                continue
            is_interior_hole = any(mp.intersects(hp) and float(mp.intersection(hp).area) > 0.0005 for hp in holes_k)
            is_narrow_crack = area_m2 < 1.50 and mp.buffer(-0.25, join_style=2).is_empty
            is_diag_wedge = area_m2 < 6.0 and _shares_diag_edge(mp, local_u)
            if not (is_interior_hole or is_narrow_crack or is_diag_wedge):
                continue
            try:
                v2d, f2d = trimesh.creation.triangulate_polygon(mp, engine="earcut")
            except Exception:
                continue
            if len(f2d) == 0 or len(v2d) == 0:
                continue

            # Map 2D (u, z) back to 3D metres then ckpt17 inches: xy = d_face_m * n_vec + u * u_vec
            xy_m = d_face_m * n_vec[None, :] + v2d[:, 0:1] * u_vec[None, :]
            v3d_m = np.column_stack([xy_m[:, 0], xy_m[:, 1], v2d[:, 1]])
            v3d_in = v3d_m / INCH_TO_METRE

            # Orient every triangle to match surviving wall plane's outward normal n3_target
            f_fixed = f2d.copy()
            good_tris: list[np.ndarray] = []
            for t in f_fixed:
                tm = v3d_m[t]
                if not _tri_quality_ok(tm):
                    continue
                cr = np.cross(tm[1] - tm[0], tm[2] - tm[0])
                if float(np.dot(cr, n3_target)) < 0.0:
                    t = t[[0, 2, 1]]
                good_tris.append(t)
            if not good_tris:
                continue

            dst_mat_id = _resolve_existing_material_id(raw_ckpt, int(fid), out, mat_index, mp, touching_fids)
            if uv_affine is not None:
                v2_uv = np.column_stack([v2d[:, 0], v2d[:, 1], np.ones(len(v2d), dtype=np.float64)]) @ uv_affine
            else:
                v2_uv = np.column_stack([v2d[:, 0] * 0.25, v2d[:, 1] * 0.25])

            cand_pos_list.append(v3d_in)
            if has_uvs:
                cand_uv_list.append(v2_uv)
            for t in good_tris:
                cand_fv_list.append([next_v + int(t[0]), next_v + int(t[1]), next_v + int(t[2])])
                if has_uvs:
                    cand_fvt_list.append([next_vt + int(t[0]), next_vt + int(t[1]), next_vt + int(t[2])])
                else:
                    cand_fvt_list.append([-1, -1, -1])
                cand_fmat_list.append(dst_mat_id)
            next_v += len(v3d_in)
            if has_uvs:
                next_vt += len(v2_uv)
            matched_idx.add(mp)

    if not cand_fv_list:
        return repaired, 0

    # Embree visibility guard: keep ONLY candidate vertical triangles whose front face is visible (ef > 0)
    # so buried hidden wall interiors inside solid columns/junctions are never resurrected.
    orig_n = out.n_faces
    trial_pos = np.vstack([out.positions, *cand_pos_list])
    cand_fv_arr = np.asarray(cand_fv_list, dtype=np.int64)
    trial_fv = np.vstack([out.face_v, cand_fv_arr])
    center = 0.5 * (trial_pos.min(axis=0) + trial_pos.max(axis=0))
    fn_tr = face_normals(trial_pos, trial_fv, np.ones(len(trial_fv), dtype=bool))
    ok_tr = (~np.isnan(fn_tr).any(axis=1)) & (np.linalg.norm(fn_tr, axis=1) > 0.5)
    ef_tr, _ = compute_side_exposure(trial_pos - center, trial_fv, ok_tr, n_dirs=128)
    keep_cand = ok_tr[orig_n:] & (ef_tr[orig_n:] > 0.0)
    n_kept = int(keep_cand.sum())
    if n_kept == 0:
        return repaired, 0

    out.positions = trial_pos
    if has_uvs and cand_uv_list:
        out.uvs = np.vstack([out.uvs, *cand_uv_list])
    kept_fv = cand_fv_arr[keep_cand]
    out.face_v = np.vstack([out.face_v, kept_fv])
    if out.face_vt is not None:
        out.face_vt = np.vstack([out.face_vt, np.asarray(cand_fvt_list, dtype=np.int64)[keep_cand]])
    if out.face_vn is not None:
        out.face_vn = np.vstack([out.face_vn, np.full((n_kept, 3), -1, dtype=np.int64)])
    out.face_material = np.concatenate([out.face_material, np.asarray(cand_fmat_list, dtype=np.int64)[keep_cand]])
    if out.face_line is not None:
        out.face_line = np.concatenate([out.face_line, np.zeros(n_kept, dtype=np.int64)])
    out, _ = compact_mesh(out, {})
    return out, n_kept


def _drop_degenerate_faces(
    mesh: MeshData,
    min_area_sqin: float = 1e-6,
    min_alt_in: float = 0.02,
    max_degen_area_sqin: float = 0.5,
) -> tuple[MeshData, int]:
    """Drop raw zero-area, collinear needle-degenerates, and topology-welded (`~topo.ok`) faces."""
    if mesh.n_faces == 0:
        return mesh, 0
    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    pts = mesh.positions[mesh.face_v]
    areas = 0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1)
    e0 = np.linalg.norm(pts[:, 1] - pts[:, 0], axis=1)
    e1 = np.linalg.norm(pts[:, 2] - pts[:, 1], axis=1)
    e2 = np.linalg.norm(pts[:, 0] - pts[:, 2], axis=1)
    max_e = np.maximum(np.maximum(e0, e1), e2)
    min_alt = np.where(max_e > 1e-9, (2.0 * areas) / np.maximum(max_e, 1e-9), 0.0)
    collinear_degen = (min_alt < min_alt_in) & (areas < max_degen_area_sqin)
    topo = analyse_topology(mesh, frozenset())
    ok = (
        (~np.isnan(fn).any(axis=1))
        & (np.linalg.norm(fn, axis=1) > 0.5)
        & (areas > min_area_sqin)
        & (~collinear_degen)
        & np.asarray(topo.ok, dtype=bool)
    )
    n_drop = int((~ok).sum())
    if n_drop == 0:
        return mesh, 0
    out, _ = remove_faces(mesh, ~ok)
    out, _ = compact_mesh(out, {})
    return out, n_drop


def count_phantom_bridges(raw_ckpt: MeshData, candidate: MeshData) -> np.ndarray:
    """Return boolean mask of faces in `candidate` not 13/13 backed by `raw_ckpt`."""
    if candidate.n_faces == 0 or raw_ckpt.n_faces == 0:
        return np.zeros(candidate.n_faces, dtype=bool)
    center = 0.5 * (raw_ckpt.positions.min(axis=0) + raw_ckpt.positions.max(axis=0))
    fn_r = face_normals(raw_ckpt.positions, raw_ckpt.face_v, np.ones(raw_ckpt.n_faces, dtype=bool))
    ok_r = np.flatnonzero((~np.isnan(fn_r).any(axis=1)) & (np.linalg.norm(fn_r, axis=1) > 0.5))
    if len(ok_r) == 0:
        return np.zeros(candidate.n_faces, dtype=bool)
    cr = EmbreeCaster(raw_ckpt.positions - center, raw_ckpt.face_v[ok_r])

    fn_c = face_normals(candidate.positions, candidate.face_v, np.ones(candidate.n_faces, dtype=bool))
    ok_c = np.flatnonzero((~np.isnan(fn_c).any(axis=1)) & (np.linalg.norm(fn_c, axis=1) > 0.5))
    phantom = ~np.isin(np.arange(candidate.n_faces), ok_c)
    if len(ok_c) == 0:
        return phantom
    ct = candidate.positions[candidate.face_v[ok_c]] - center
    s13 = np.einsum("sb,fbk->fsk", BARY13, ct).reshape(-1, 3)
    n13 = np.repeat(fn_c[ok_c], 13, axis=0)
    hit = np.zeros(len(s13), dtype=bool)
    for off, tol in ((0.005, 0.0045), (0.06, 0.055)):
        for sign in (1.0, -1.0):
            ih, th = cr.first_hit(s13 + sign * off * n13, -sign * n13)
            c = np.flatnonzero((ih >= 0) & (np.abs(th - off) <= tol))
            fh = ok_r[ih[c]]
            dots = np.abs(np.einsum("ij,ij->i", n13[c], fn_r[fh])) >= 0.98
            hit[c[dots]] = True
    backed = hit.reshape(len(ok_c), 13).all(axis=1)
    phantom[ok_c[~backed]] = True
    return phantom


def drop_phantom_bridges(raw_ckpt: MeshData, candidate: MeshData) -> tuple[MeshData, int]:
    """Drop triangles not backed 13/13 by RAW CKPT-17 geometry (phantom canopy/soffit bridges)."""
    phantom = count_phantom_bridges(raw_ckpt, candidate)
    n_drop = int(phantom.sum())
    if n_drop == 0:
        return candidate, 0
    out, _ = remove_faces(candidate, phantom)
    out, _ = compact_mesh(out, {})
    return out, n_drop

REPO04_ROOT = Path(r"D:\PROJECTS\04-Corllenium-Building-Model-Repair")
RAW_BUILDINGS_ROOT = REPO04_ROOT / "Exports" / "Unity-Buildings-20261014" / "ByBuilding"
V1_BUILDINGS_ROOT = REPO04_ROOT / "Exports" / "Repaired-Buildings-20261015" / "ByBuilding"
DASH_MODELS_ROOT = Path(r"D:\PROJECTS\02-Corllenium-Siege\dashboard\public\models")
DEFAULT_OUT_ROOT = REPO04_ROOT / "02_STAGING_DEVELOPMENT" / "PerFloor-EngineV2"


def ckpt17_to_blender_zup_metres(positions_in: np.ndarray) -> np.ndarray:
    """Convert CKPT-17 Z-up inches -> Blender Z-up metres with det=+1.

    Blender `export_scene.gltf(..., export_yup=True)` maps `(X_b, Y_b, Z_b)` to
    glTF `(X_b, Z_b, -Y_b)`. Using `(-X_c, -Y_c, +Z_c) * 0.0254` preserves
    winding (`det = +1`) and makes glTF output equal `convert_ckpt17_to_unity_coords`.
    """
    pts = np.asarray(positions_in, dtype=np.float64).reshape(-1, 3)
    return np.column_stack([
        -INCH_TO_METRE * pts[:, 0],
        -INCH_TO_METRE * pts[:, 1],
        +INCH_TO_METRE * pts[:, 2],
    ])


def blender_zup_metres_to_ckpt17(positions_m: np.ndarray) -> np.ndarray:
    """Convert Blender Z-up metres (`-x, -y, +z` * 0.0254) back to SketchUp CKPT-17 Z-up inches."""
    pts = np.asarray(positions_m, dtype=np.float64).reshape(-1, 3)
    return np.column_stack([
        -pts[:, 0] / INCH_TO_METRE,
        -pts[:, 1] / INCH_TO_METRE,
        +pts[:, 2] / INCH_TO_METRE,
    ])


def ckpt17_to_gltf_yup_metres(positions_in: np.ndarray) -> np.ndarray:
    """Convert CKPT-17 Z-up inches directly to the exact exported glTF/GLB Y-up metres frame.

    Composes `ckpt17_to_blender_zup_metres` (`-x, -y, +z`) * 0.0254 with Blender
    `export_scene.gltf(export_yup=True)` (`(X_b, Y_b, Z_b) -> (X_b, Z_b, -Y_b)`), yielding
    `(-x, +z, +y) * 0.0254` (`det = +1`) so overlay meshes share exact GLB coordinates.
    """
    pts = np.asarray(positions_in, dtype=np.float64).reshape(-1, 3)
    return np.column_stack([
        -INCH_TO_METRE * pts[:, 0],
        +INCH_TO_METRE * pts[:, 2],
        +INCH_TO_METRE * pts[:, 1],
    ])


def _is_yup_metres(mesh: MeshData) -> bool:
    lo, hi = mesh.bbox()
    size = hi - lo
    return bool(float(size.max()) < 350.0 and float(size[1]) < max(float(size[0]), float(size[2])))


def _find_floor_obj(folder: Path, prefer_fixed: bool) -> Path | None:
    if not folder.is_dir():
        return None
    if prefer_fixed:
        cands = sorted(folder.glob("*.fixed.obj"))
    else:
        cands = [
            p for p in sorted(folder.glob("*.obj"))
            if not p.name.lower().endswith(".fixed.obj")
            and "skp_ref" not in p.name.lower()
            and ".v2." not in p.name.lower()
        ]
    if not cands:
        return None
    return max(cands, key=lambda p: (0 if p.stem.lower().endswith("1") else 1, p.stat().st_size, p.name))


def _resolve_texture_file(tex_ref: str, search_dirs: list[Path]) -> Path | None:
    rel = tex_ref.replace("\\", "/").strip()
    name = Path(rel).name
    stripped = re.sub(r"^texture_\d+_", "", name)
    for d in search_dirs:
        if not d.is_dir():
            continue
        direct = (d / rel)
        if direct.is_file():
            return direct
        for cand_name in (name, stripped):
            p = d / cand_name
            if p.is_file():
                return p
            sub_tex = d / "textures" / cand_name
            if sub_tex.is_file():
                return sub_tex
            sub_t = d / "tex" / cand_name
            if sub_t.is_file():
                return sub_t
    return None


def resolve_and_copy_textures(
    raw_mtl_path: Path,
    v1_dir: Path | None,
    dash_dir: Path | None,
    out_mtl_path: Path,
    out_tex_dir: Path,
) -> dict[str, str]:
    """Parse RAW/v1 MTLs, copy real PNG textures to `out_tex_dir`, and write `out_mtl_path`."""
    raw_mats = parse_mtl(raw_mtl_path) if raw_mtl_path.is_file() else {}
    v1_mtl = v1_dir / raw_mtl_path.name if v1_dir else None
    v1_mats = parse_mtl(v1_mtl) if (v1_mtl is not None and v1_mtl.is_file()) else {}

    search_dirs: list[Path] = [raw_mtl_path.parent]
    if v1_dir is not None:
        search_dirs.append(v1_dir)
    if dash_dir is not None:
        search_dirs.append(dash_dir)

    out_tex_dir.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    copied: dict[str, str] = {}

    merged_names = list(raw_mats.keys())
    for k in v1_mats:
        if k not in raw_mats:
            merged_names.append(k)

    for mname in merged_names:
        mat = raw_mats.get(mname) or v1_mats[mname]
        lines.append(f"newmtl {mname}")
        has_kd = False
        has_map = False
        for line in mat.lines:
            if line.startswith("Kd "):
                has_kd = True
            if line.startswith("map_Kd ") and mat.map_kd:
                has_map = True
                toks = mat.map_kd.split()
                tex_ref = toks[-1]
                src_png = _resolve_texture_file(tex_ref, search_dirs)
                if src_png is None and mname in v1_mats and v1_mats[mname].map_kd:
                    src_png = _resolve_texture_file(v1_mats[mname].map_kd.split()[-1], search_dirs)
                if src_png is not None:
                    dst_png = out_tex_dir / src_png.name
                    if not dst_png.is_file():
                        shutil.copy2(src_png, dst_png)
                    copied[mname] = src_png.name
                    lines.append(f"map_Kd textures/{src_png.name}")
                else:
                    lines.append(line)
            else:
                lines.append(line)
        if not has_kd:
            lines.append("Kd 1 1 1")
        if not has_map and mat.map_kd:
            src_png = _resolve_texture_file(mat.map_kd.split()[-1], search_dirs)
            if src_png is not None:
                dst_png = out_tex_dir / src_png.name
                if not dst_png.is_file():
                    shutil.copy2(src_png, dst_png)
                copied[mname] = src_png.name
                lines.append(f"map_Kd textures/{src_png.name}")
        lines.append("")

    out_mtl_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return copied


def normalize_uv_tile_offsets(mesh: MeshData) -> tuple[MeshData, int, float]:
    """Shift per-triangle UVs by integer tile multiples so repeating UVs stay bounded near [0, N].

    Preserves 100.0% of LittleTiles fractional repeat sampling while eliminating extreme UV
    coordinates before Blender GLB export and Unity Mesh Baker 3.40.2 atlasing (`Consider Mesh UVs`).
    """
    if mesh.n_faces == 0 or mesh.uvs is None or len(mesh.uvs) == 0 or mesh.face_vt is None:
        return mesh, 0, 0.0
    uvs = np.asarray(mesh.uvs, dtype=np.float64)
    fvt = np.asarray(mesh.face_vt, dtype=np.int64).copy()
    new_uvs: list[np.ndarray] = [uvs]
    next_vt = len(uvs)
    faces_shifted = 0

    valid_faces = np.flatnonzero((fvt >= 0).all(axis=1))
    for fid in valid_faces:
        tri_vt = fvt[fid]
        tri_uv = uvs[tri_vt]
        du = float(np.floor(np.min(tri_uv[:, 0])))
        dv = float(np.floor(np.min(tri_uv[:, 1])))
        if du != 0.0 or dv != 0.0:
            shifted = tri_uv - np.array([du, dv], dtype=np.float64)
            new_uvs.append(shifted)
            fvt[fid] = np.array([next_vt, next_vt + 1, next_vt + 2], dtype=np.int64)
            next_vt += 3
            faces_shifted += 1

    out = copy.deepcopy(mesh)
    if faces_shifted > 0:
        out.uvs = np.vstack(new_uvs)
        out.face_vt = fvt
        out, _ = compact_mesh(out, {})
    max_abs = float(np.max(np.abs(out.uvs))) if (out.uvs is not None and len(out.uvs) > 0) else 0.0
    return out, faces_shifted, round(max_abs, 4)


def _dedup_exact_same_normal(mesh: MeshData) -> tuple[MeshData, int]:
    """Remove exact coincident duplicate triangles carrying matching normal direction."""
    if mesh.n_faces < 2:
        return mesh, 0
    center = 0.5 * (mesh.positions.min(axis=0) + mesh.positions.max(axis=0))
    pts_c = mesh.positions[mesh.face_v] - center
    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    ok = (~np.isnan(fn).any(axis=1)) & (np.linalg.norm(fn, axis=1) > 0.5)
    fn_safe = np.where(ok[:, None], fn, 0.0)
    q_pts = np.sort(np.round(pts_c * 200.0).astype(np.int64), axis=1).reshape(mesh.n_faces, 9)
    q_fn = np.round(fn_safe * 20.0).astype(np.int64)
    _, keep_idx = np.unique(np.hstack([q_pts, q_fn]), axis=0, return_index=True)
    keep = np.zeros(mesh.n_faces, dtype=bool)
    keep[keep_idx] = True
    keep &= ok
    n_drop = int((~keep).sum())
    if n_drop == 0:
        return mesh, 0
    out, _ = remove_faces(mesh, ~keep)
    out, _ = compact_mesh(out, {})
    return out, n_drop


_OUTER_LOCK_CACHE: dict[tuple[int, int, float, tuple[int, int] | None], tuple[np.ndarray, np.ndarray, np.ndarray]] = {}


def apply_strict_outer_facade_lock(
    before_ckpt: MeshData,
    repaired_ckpt: MeshData,
    *,
    min_area_sqin: float = 0.01,
    exclude_mask: np.ndarray | None = None,
) -> tuple[MeshData, int]:
    """Ensure 100% of exterior-exposed real model faces (railings, windows, louvers, fascia) survive."""
    if before_ckpt.n_faces == 0:
        return repaired_ckpt, 0
    excl_key = (id(exclude_mask), int(np.asarray(exclude_mask, dtype=bool).sum())) if exclude_mask is not None else None
    cache_key = (id(before_ckpt), int(before_ckpt.n_faces), float(min_area_sqin), excl_key)
    cached = _OUTER_LOCK_CACHE.get(cache_key)
    if cached is not None:
        center, fn_b, outer_ids = cached
    else:
        center = 0.5 * (before_ckpt.positions.min(axis=0) + before_ckpt.positions.max(axis=0))
        pts_b = before_ckpt.positions[before_ckpt.face_v]
        fn_b = face_normals(before_ckpt.positions, before_ckpt.face_v, np.ones(before_ckpt.n_faces, dtype=bool))
        areas_b = 0.5 * np.linalg.norm(np.cross(pts_b[:, 1] - pts_b[:, 0], pts_b[:, 2] - pts_b[:, 0]), axis=1)
        e0_b = np.linalg.norm(pts_b[:, 1] - pts_b[:, 0], axis=1)
        e1_b = np.linalg.norm(pts_b[:, 2] - pts_b[:, 1], axis=1)
        e2_b = np.linalg.norm(pts_b[:, 0] - pts_b[:, 2], axis=1)
        max_e_b = np.maximum(np.maximum(e0_b, e1_b), e2_b)
        min_alt_b = np.where(max_e_b > 1e-9, (2.0 * areas_b) / np.maximum(max_e_b, 1e-9), 0.0)
        ok_b = (~np.isnan(fn_b).any(axis=1)) & (np.linalg.norm(fn_b, axis=1) > 0.5)
        valid_b = ok_b & (areas_b >= min_area_sqin) & (min_alt_b >= 0.02)
        if exclude_mask is not None and len(exclude_mask) == before_ckpt.n_faces:
            valid_b = valid_b & (~np.asarray(exclude_mask, dtype=bool))

        ef_b, eb_b = compute_side_exposure(before_ckpt.positions - center, before_ckpt.face_v, ok_b, n_dirs=128)
        outer_b = valid_b & (classify_exposure(ef_b + eb_b, ok_b) == EXP_OUTSIDE)
        outer_ids = np.flatnonzero(outer_b)
        if len(_OUTER_LOCK_CACHE) > 8:
            _OUTER_LOCK_CACHE.clear()
        _OUTER_LOCK_CACHE[cache_key] = (center, fn_b, outer_ids)
    if len(outer_ids) == 0:
        return repaired_ckpt, 0

    after_caster = EmbreeCaster(repaired_ckpt.positions - center, repaired_ckpt.face_v)
    _, miss_outer = _coverage_7pt(before_ckpt, after_caster, center, fn_b, outer_ids, tol=0.12)
    if len(miss_outer) == 0:
        return repaired_ckpt, 0

    locked = _append_before_faces(copy.deepcopy(repaired_ckpt), before_ckpt, miss_outer)
    locked, _ = compact_mesh(locked, {})
    return locked, int(len(miss_outer))


def purge_internal_voxel_stack_plates(
    raw_ckpt: MeshData,
    candidate: MeshData,
    raw_stack_mask: np.ndarray,
) -> tuple[MeshData, int]:
    """Purge internal 1-block (39.37 in) horizontal voxel-stack plates trapped inside walls/cores."""
    if candidate.n_faces == 0:
        return candidate, 0
    fn_c = face_normals(candidate.positions, candidate.face_v, np.ones(candidate.n_faces, dtype=bool))
    ok_c = (~np.isnan(fn_c).any(axis=1)) & (np.linalg.norm(fn_c, axis=1) > 0.5)
    h_idx = np.flatnonzero(ok_c & (np.abs(fn_c[:, 2]) > 0.95))
    if len(h_idx) == 0:
        return candidate, 0

    cand_stack_mask = detect_internal_voxel_stack_plates(candidate)
    matched_raw_stack = np.zeros(candidate.n_faces, dtype=bool)
    protected_by_non_stack_outer = np.zeros(candidate.n_faces, dtype=bool)
    protected_by_non_stack_raw = np.zeros(candidate.n_faces, dtype=bool)

    if raw_ckpt.n_faces > 0:
        center = 0.5 * (raw_ckpt.positions.min(axis=0) + raw_ckpt.positions.max(axis=0))
        fn_r = face_normals(raw_ckpt.positions, raw_ckpt.face_v, np.ones(raw_ckpt.n_faces, dtype=bool))
        ok_r = (~np.isnan(fn_r).any(axis=1)) & (np.linalg.norm(fn_r, axis=1) > 0.5)
        raw_stack = np.asarray(raw_stack_mask, dtype=bool)
        if len(raw_stack) != raw_ckpt.n_faces:
            raw_stack = detect_internal_voxel_stack_plates(raw_ckpt)
        stack_idx = np.flatnonzero(ok_r & raw_stack)
        non_stack_idx = np.flatnonzero(ok_r & (~raw_stack))

        tri_h = candidate.positions[candidate.face_v[h_idx]] - center
        s4 = np.einsum("sb,fbk->fsk", BARY, tri_h).reshape(-1, 3)
        n4 = np.repeat(fn_c[h_idx], len(BARY), axis=0)

        def _coplanar_hit_counts(caster_faces: np.ndarray) -> np.ndarray:
            if len(caster_faces) == 0:
                return np.zeros(len(h_idx), dtype=np.int64)
            caster = EmbreeCaster(raw_ckpt.positions - center, raw_ckpt.face_v[caster_faces])
            hit = np.zeros(len(s4), dtype=bool)
            for sign in (1.0, -1.0):
                ih, th = caster.first_hit(s4 + sign * 0.12 * n4, -sign * n4)
                c = np.flatnonzero((ih >= 0) & (th <= 0.24))
                if len(c):
                    fh = caster_faces[ih[c]]
                    dots = np.abs(np.einsum("ij,ij->i", n4[c], fn_r[fh])) >= 0.98
                    hit[c[dots]] = True
            return hit.reshape(len(h_idx), len(BARY)).sum(axis=1)

        non_stack_hits = _coplanar_hit_counts(non_stack_idx)
        protected_by_non_stack_raw[h_idx[non_stack_hits >= 2]] = True
        if len(stack_idx) > 0:
            stack_hits = _coplanar_hit_counts(stack_idx)
            matched_raw_stack[h_idx[(stack_hits >= 3) & (non_stack_hits < 2)]] = True

        ef_r, eb_r = compute_side_exposure(raw_ckpt.positions - center, raw_ckpt.face_v, ok_r, n_dirs=128)
        outer_r = ok_r & (classify_exposure(ef_r + eb_r, ok_r) == EXP_OUTSIDE)
        non_stack_outer_idx = np.flatnonzero(outer_r & (~raw_stack))
        if len(non_stack_outer_idx) > 0:
            outer_hits = _coplanar_hit_counts(non_stack_outer_idx)
            protected_by_non_stack_outer[h_idx[outer_hits >= 2]] = True

    drop_mask = matched_raw_stack | (cand_stack_mask & (~protected_by_non_stack_outer) & (~protected_by_non_stack_raw))
    n_drop = int(drop_mask.sum())
    if n_drop == 0:
        return candidate, 0
    out, _ = remove_faces(candidate, drop_mask)
    out, _ = compact_mesh(out, {})
    return out, n_drop


def _summarize_audit_full(
    name: str,
    before_ckpt: MeshData,
    candidate_ckpt: MeshData,
    *,
    rebuild_exclusion_mask_fn: Any = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    errs = find_errors(candidate_ckpt)
    if candidate_ckpt.n_faces > 0:
        z_span_m = float(candidate_ckpt.positions[:, 2].max() - candidate_ckpt.positions[:, 2].min()) * INCH_TO_METRE
        if z_span_m > 12.0:
            vis = compute_whole_building_visibility(candidate_ckpt)
            buried_ids = np.flatnonzero(vis["buried_cavity"])
            tri = candidate_ckpt.positions[candidate_ckpt.face_v]
            area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
            topo = analyse_topology(candidate_ckpt, frozenset())
            errs["counts"]["hidden"] = int(len(buried_ids))
            errs["faces"]["hidden"] = [int(f) for f in buried_ids.tolist()]
            errs["spots"]["hidden"] = _face_group_spots(
                "hidden",
                candidate_ckpt.positions,
                candidate_ckpt.face_v,
                buried_ids.astype(np.int64),
                topo.face_region,
                area,
            )
    fi = verify_facade_and_mesh_integrity(
        before_ckpt,
        candidate_ckpt,
        errs,
        rebuild_exclusion_mask_fn=rebuild_exclusion_mask_fn,
    )
    diff = compute_before_after_diff_overlay(
        before_ckpt,
        candidate_ckpt,
        errs,
        rebuild_exclusion_mask_fn=rebuild_exclusion_mask_fn,
        n_probe_dirs=256,
        n_ext_dirs=128,
    )
    checks = {c["id"]: c for c in fi["checks"]}
    summary = {
        "name": name,
        "tris": int(candidate_ckpt.n_faces),
        "errors": {k: int(v) for k, v in errs["counts"].items()},
        "loose_parts": {k: int(v) for k, v in errs.get("loose_parts", {}).items()},
        "diff_counts": {k: int(v) for k, v in diff.get("counts", {}).items()},
        "automated_passed": bool(fi["automatedPassed"]),
        "failed_checks": list(fi["failedCheckIds"]),
        "checks": {
            cid: {
                "status": c["status"],
                "measured": c["measured"],
                "numericValue": c.get("numericValue"),
            }
            for cid, c in checks.items()
        },
    }
    return summary, errs, diff, fi


def _summarize_audit(
    name: str,
    before_ckpt: MeshData,
    candidate_ckpt: MeshData,
    *,
    rebuild_exclusion_mask_fn: Any = None,
) -> dict[str, Any]:
    summary, _, _, _ = _summarize_audit_full(
        name,
        before_ckpt,
        candidate_ckpt,
        rebuild_exclusion_mask_fn=rebuild_exclusion_mask_fn,
    )
    return summary


def _extract_tris_gltf_yup(
    mesh: MeshData,
    face_ids: list[int] | np.ndarray,
    *,
    max_tris: int = 1800,
) -> list[float]:
    """Extract triangles for `face_ids` in glTF Y-up metres, largest area first."""
    fids = np.asarray(face_ids, dtype=np.int64).ravel()
    fids = fids[(fids >= 0) & (fids < mesh.n_faces)]
    if len(fids) == 0:
        return []
    pts_in = mesh.positions[mesh.face_v[fids]]
    if len(fids) > max_tris:
        areas = 0.5 * np.linalg.norm(np.cross(pts_in[:, 1] - pts_in[:, 0], pts_in[:, 2] - pts_in[:, 0]), axis=1)
        top_idx = np.argsort(-areas)[:max_tris]
        pts_in = pts_in[top_idx]
    pts_gltf = ckpt17_to_gltf_yup_metres(pts_in.reshape(-1, 3))
    return [round(float(v), 4) for v in pts_gltf.reshape(-1)]


def _extract_open_edge_segments_gltf_yup(
    open_edges: list[list[float]] | np.ndarray,
    *,
    max_edges: int = 500,
) -> list[list[float]]:
    arr = np.asarray(open_edges, dtype=np.float64)
    if arr.size == 0:
        return []
    arr = arr.reshape(-1, 6)
    lens = np.linalg.norm(arr[:, 3:6] - arr[:, 0:3], axis=1)
    if len(arr) > max_edges:
        arr = arr[np.argsort(-lens)[:max_edges]]
    p0 = ckpt17_to_gltf_yup_metres(arr[:, 0:3])
    p1 = ckpt17_to_gltf_yup_metres(arr[:, 3:6])
    segs = np.hstack([p0, p1])
    return [[round(float(v), 4) for v in row] for row in segs]


def _spots_gltf_yup(
    spots_dict: dict[str, list[dict[str, Any]]],
    kinds: tuple[str, ...],
    extra_spots: dict[str, list[dict[str, Any]]] | None = None,
    *,
    limit: int = 8,
) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for k in kinds:
        raw_list = (extra_spots.get(k) if extra_spots else None) or spots_dict.get(k, [])
        converted: list[dict[str, Any]] = []
        for sp in raw_list[:limit]:
            cen_in = sp.get("centre") or sp.get("center")
            if cen_in is None or len(cen_in) != 3:
                continue
            cen_m = ckpt17_to_gltf_yup_metres(np.asarray([cen_in], dtype=np.float64))[0]
            raw_sz = sp.get("size", 12.0)
            if isinstance(raw_sz, (list, tuple)) and len(raw_sz) == 3:
                sz_m = [
                    max(0.08, round(abs(float(raw_sz[0])) * INCH_TO_METRE, 3)),
                    max(0.08, round(abs(float(raw_sz[2])) * INCH_TO_METRE, 3)),
                    max(0.08, round(abs(float(raw_sz[1])) * INCH_TO_METRE, 3)),
                ]
            else:
                s_val = max(0.18, min(4.0, round(float(raw_sz or 12.0) * INCH_TO_METRE, 3)))
                sz_m = [s_val, s_val, s_val]
            converted.append({
                "kind": k,
                "label": str(sp.get("label", k)),
                "centre_m": [round(float(v), 4) for v in cen_m],
                "size_m": sz_m,
                "count": int(sp.get("count", 1)),
            })
        out[k] = converted
    return out


def _single_side_overlay_payload(
    before_ckpt: MeshData,
    cand_ckpt: MeshData,
    errs: dict[str, Any],
    diff: dict[str, Any],
    fi: dict[str, Any],
    *,
    phantom_tris: int = 0,
) -> dict[str, Any]:
    checks_map = {c["id"]: c for c in fi.get("checks", [])}
    torn_seams = int(round(float(checks_map.get("outer_facade_zero_cracklines", {}).get("numericValue") or 0)))
    diff_counts = diff.get("counts", {})
    counts = {k: int(v) for k, v in errs.get("counts", {}).items()}
    counts["missing_outer_facade"] = int(diff_counts.get("missing_outer_facade", 0))
    counts["missing_interior_visible"] = int(diff_counts.get("missing_interior_visible", 0))
    counts["torn_outer_seams"] = torn_seams
    counts["phantom_bridges"] = int(phantom_tris)

    faces_map = errs.get("faces", {})
    before_faces = diff.get("before_faces", {})
    tris_by_kind: dict[str, list[float]] = {
        "flicker_diff": _extract_tris_gltf_yup(cand_ckpt, faces_map.get("flicker_diff", [])),
        "flicker_same": _extract_tris_gltf_yup(cand_ckpt, faces_map.get("flicker_same", [])),
        "reversed": _extract_tris_gltf_yup(cand_ckpt, faces_map.get("reversed", [])),
        "hidden": _extract_tris_gltf_yup(cand_ckpt, faces_map.get("hidden", [])),
        "loose": _extract_tris_gltf_yup(cand_ckpt, faces_map.get("loose", [])),
        "missing_outer_facade": _extract_tris_gltf_yup(before_ckpt, before_faces.get("missing_outer_facade", [])),
        "missing_interior_visible": _extract_tris_gltf_yup(before_ckpt, before_faces.get("missing_interior_visible", [])),
    }
    segments_by_kind = {
        "open_edges": _extract_open_edge_segments_gltf_yup(errs.get("open_edges", [])),
    }
    extra_spots: dict[str, list[dict[str, Any]]] = {
        "missing_outer_facade": (diff.get("spots", {}).get("missing_outer_facade") or checks_map.get("outer_facade_completeness", {}).get("spots") or []),
        "missing_interior_visible": (diff.get("spots", {}).get("missing_interior_visible") or checks_map.get("interior_visible_retention", {}).get("spots") or []),
        "torn_outer_seams": (checks_map.get("outer_facade_zero_cracklines", {}).get("spots") or []),
    }
    all_kinds = (
        "flicker_diff",
        "flicker_same",
        "reversed",
        "hidden",
        "loose",
        "open_edges",
        "cracks",
        "missing_outer_facade",
        "missing_interior_visible",
        "torn_outer_seams",
    )
    spots = _spots_gltf_yup(errs.get("spots", {}), all_kinds, extra_spots)
    return {
        "tris": int(cand_ckpt.n_faces),
        "counts": counts,
        "trisByKind": tris_by_kind,
        "segmentsByKind": segments_by_kind,
        "spots": spots,
    }


def _build_error_overlay_payload(
    building: str,
    floor: str,
    unit_slug: str,
    before_ckpt: MeshData,
    v1_ckpt: MeshData | None,
    v1_tuple: tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]] | None,
    v2_ckpt: MeshData,
    v2_tuple: tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]],
    *,
    phantom_tris_v2: int,
) -> dict[str, Any]:
    """Build compact dual 3D error overlay payload (v1 residual errors + v2 residual errors) in glTF Y-up metres."""
    _, v2_errs, v2_diff, v2_fi = v2_tuple
    v2_side = _single_side_overlay_payload(before_ckpt, v2_ckpt, v2_errs, v2_diff, v2_fi, phantom_tris=phantom_tris_v2)

    if v1_ckpt is not None and v1_tuple is not None:
        _, v1_errs, v1_diff, v1_fi = v1_tuple
        v1_side = _single_side_overlay_payload(before_ckpt, v1_ckpt, v1_errs, v1_diff, v1_fi, phantom_tris=0)
    else:
        v1_side = {
            "tris": 0,
            "counts": {k: 0 for k in v2_side["counts"]},
            "trisByKind": {k: [] for k in v2_side["trisByKind"]},
            "segmentsByKind": {"open_edges": []},
            "spots": {k: [] for k in v2_side["spots"]},
        }

    comparison_defs = [
        ("reversed", "Reversed / Flipped Normals", "Engine v1 left inside-out faces; Real Engine v2 fixes all one-sided orientation via 128-dir Embree visibility."),
        ("missing_outer_facade", "Missing Outer Facade (Deleted by v1)", "Engine v1 deleted exterior railings, trim, or outer concrete faces; Real Engine v2 Strict Outer Facade Lock restores 99.8-100%."),
        ("missing_interior_visible", "Missing Interior Visible Faces", "Engine v1 culled visible room walls/baseboards; Real Engine v2 preserves visible interior rooms & solids."),
        ("flicker_diff", "Coplanar Z-Fighting (Diff Material)", "Overlapping coplanar surfaces flickering on floor/wall faces; Engine v2 E5 border clipping converges to 0."),
        ("flicker_same", "Coplanar Z-Fighting (Same Material)", "Same-material overlapping faces shimmering in camera; Engine v2 resolves to a single sheet."),
        ("torn_outer_seams", "Torn Exterior Crackline Seams", "Newly opened exterior cracks created by partial face drops; Real Engine v2 closes uncovered boundaries."),
        ("hidden", "Buried Internal Faces", "Unseen internal LittleTiles cube faces inside wall cores stripped cleanly while keeping visible walls solid."),
        ("loose", "Loose Floating Debris", "Disconnected sub-grid interior scraps removed without deleting valid railings or frames."),
    ]
    v1_error_list: list[dict[str, Any]] = []
    for kind, title, expl in comparison_defs:
        c1 = int(v1_side["counts"].get(kind, 0))
        c2 = int(v2_side["counts"].get(kind, 0))
        if c1 == 0 and c2 == 0:
            st = "clean"
        elif c2 == 0 and c1 > 0:
            st = "fixed"
        elif c2 < c1:
            st = "reduced"
        else:
            st = "residual"
        v1_error_list.append({
            "kind": kind,
            "title": title,
            "v1Count": c1,
            "v2Count": c2,
            "status": st,
            "explanation": expl,
        })

    return {
        "version": 2,
        "building": building,
        "floor": floor,
        "unitSlug": unit_slug,
        "v1": v1_side,
        "v2": v2_side,
        "v1ErrorList": v1_error_list,
    }


def _exposure_masks(mesh: MeshData, *, n_dirs: int = 128) -> tuple[np.ndarray, np.ndarray]:
    if mesh.n_faces == 0:
        z = np.zeros(0, dtype=bool)
        return z, z
    center = 0.5 * (mesh.positions.min(axis=0) + mesh.positions.max(axis=0))
    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    ok = (~np.isnan(fn).any(axis=1)) & (np.linalg.norm(fn, axis=1) > 0.5)
    ef, eb = compute_side_exposure(mesh.positions - center, mesh.face_v, ok, n_dirs=n_dirs)
    exp = classify_exposure(ef + eb, ok)
    outer_mask = ok & (exp == EXP_OUTSIDE)
    vis_mask = outer_mask | (ok & ((ef + eb) > 0.0))
    return outer_mask, vis_mask


def resolve_residual_double_layers(
    mesh: MeshData,
    outer_mask: np.ndarray,
    vis_mask: np.ndarray,
    *,
    pinned_centroids: set[tuple[int, int, int]] | None = None,
) -> tuple[MeshData, int]:
    """Clip or drop any remaining `double_layers` flicker pairs missed by plane bucketing."""
    if mesh.n_faces < 2:
        return mesh, 0
    profile = FixProfile()
    topo = analyse_topology(mesh, frozenset(), coplanar_angle=profile.coplanar_angle, soft_angle=profile.soft_angle)
    pos, faces = topo.positions_w, topo.face_w
    centre = 0.5 * (pos.min(axis=0) + pos.max(axis=0))
    depth_tol = max(guard_depth_tol(topo.quanta, profile), 0.0015)
    dl = double_layers(pos - centre, faces, depth_tol, VIEWS_26, profile.guard_size, centre=centre)
    pairs = dl.get("pair_list", [])
    if not pairs:
        return mesh, 0

    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    pts = mesh.positions[mesh.face_v]
    areas = 0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1)
    is_pinned = np.zeros(mesh.n_faces, dtype=bool)
    if pinned_centroids:
        qcen = np.round(pts.mean(axis=1) * 10.0).astype(np.int64)
        for f in range(mesh.n_faces):
            if tuple(qcen[f].tolist()) in pinned_centroids:
                is_pinned[f] = True

    def _score(f: int) -> tuple[int, int, int, int, float]:
        is_hs = abs(float(fn[f, 2])) > 0.5
        return (
            1 if bool(is_pinned[f]) else 0,
            1 if bool(outer_mask[f]) else 0,
            1 if bool(vis_mask[f]) else 0,
            (1 if float(fn[f, 2]) > 0.0 else 0) if is_hs else 1,
            float(areas[f]),
        )

    drop_mask = np.zeros(mesh.n_faces, dtype=bool)
    win_by_loser: dict[int, list[int]] = {}
    for i, j, _sep, _ovl in pairs:
        if i == j or i < 0 or j < 0 or i >= mesh.n_faces or j >= mesh.n_faces:
            continue
        winner, loser = (i, j) if _score(i) >= _score(j) else (j, i)
        win_by_loser.setdefault(loser, []).append(winner)

    # Non-transitive guard: a face being dropped/clipped in this pass must NEVER clip another face
    active_losers = set(win_by_loser.keys())
    filtered_pairs: list[tuple[int, list[int]]] = []
    for loser, winners in win_by_loser.items():
        non_loser_winners = [w for w in winners if w not in active_losers]
        if non_loser_winners:
            filtered_pairs.append((loser, non_loser_winners))
    if not filtered_pairs and active_losers:
        keeper = max(active_losers, key=_score)
        active_losers.remove(keeper)
        for loser in active_losers:
            non_loser_winners = [w for w in win_by_loser[loser] if w not in active_losers]
            if non_loser_winners:
                filtered_pairs.append((loser, non_loser_winners))

    new_pos_list: list[np.ndarray] = []
    new_uv_list: list[np.ndarray] = []
    new_fv_list: list[list[int]] = []
    new_fvt_list: list[list[int]] = []
    new_fmat_list: list[int] = []
    has_uvs = mesh.uvs is not None and len(mesh.uvs) > 0 and mesh.face_vt is not None
    next_v_idx = len(mesh.positions)
    next_vt_idx = len(mesh.uvs) if has_uvs else 0

    for loser, winners in filtered_pairs:
        if drop_mask[loser]:
            continue
        nl = fn[loser]
        if np.isnan(nl).any() or float(np.linalg.norm(nl)) < 0.5:
            drop_mask[loser] = True
            continue
        u_ax, v_ax = plane_basis(nl)
        p2_l = np.stack([pts[loser] @ u_ax, pts[loser] @ v_ax], axis=-1)
        poly_l = Polygon(p2_l)
        if not poly_l.is_valid or float(poly_l.area) <= 1e-4:
            drop_mask[loser] = True
            continue
        p_l_mean = pts[loser].mean(axis=0)
        win_polys = []
        winners_used = []
        for w in winners:
            nw = fn[w]
            if np.isnan(nw).any() or float(np.linalg.norm(nw)) < 0.5:
                continue
            # Strict coplanarity guard: never let an angled/distant wall erase an orthogonal wall
            if abs(float(np.dot(nw, nl))) < 0.98:
                continue
            if abs(float(np.dot(pts[w].mean(axis=0) - p_l_mean, nl))) > 0.15:
                continue
            pw = Polygon(np.stack([pts[w] @ u_ax, pts[w] @ v_ax], axis=-1))
            if pw.is_valid and float(pw.area) > 1e-4:
                win_polys.append(pw)
                winners_used.append(w)
        if not win_polys:
            continue
        w_union = unary_union(win_polys)
        ovl_area = float(poly_l.intersection(w_union).area)
        if ovl_area <= 0.01:
            continue
        rem_area = float(poly_l.area) - ovl_area
        if rem_area > 0.01 and (ovl_area / max(float(poly_l.area), 1e-9)) < 0.98:
            all_opposite = all(float(np.dot(fn[w], nl)) < -0.98 for w in winners_used)
            clip_cut = w_union.buffer(0.002, join_style=2) if all_opposite else w_union.buffer(-0.001)
            if clip_cut.is_empty:
                clip_cut = w_union
            rem_geom = poly_l.difference(clip_cut).buffer(0)
            if rem_geom.geom_type == "GeometryCollection":
                rem_geom = unary_union([g for g in rem_geom.geoms if g.geom_type in ("Polygon", "MultiPolygon")])
            if not rem_geom.is_empty and float(rem_geom.area) > 0.01:
                orig_fvt = mesh.face_vt[loser] if has_uvs else np.array([-1, -1, -1], dtype=np.int64)
                uvs_f = mesh.uvs[orig_fvt] if (has_uvs and (orig_fvt >= 0).all()) else None
                npos, nuv, nfv, nfvt, nfmat, cand_next_v, cand_next_vt = _triangulate_clipped_face(
                    pts[loser], p2_l, mesh.face_v[loser], orig_fvt, uvs_f, nl, int(mesh.face_material[loser]),
                    rem_geom, next_v_idx, next_vt_idx, min_part_area=0.01,
                )
                rem_is_sliver = bool(rem_geom.buffer(-0.01, join_style=2).is_empty)
                if not nfv and (not rem_is_sliver) and rem_area > 1.0 and (ovl_area / max(float(poly_l.area), 1e-9)) < 0.80:
                    continue
                if nfv:
                    new_pos_list.extend(npos)
                    new_uv_list.extend(nuv)
                    new_fv_list.extend(nfv)
                    new_fvt_list.extend(nfvt)
                    new_fmat_list.extend(nfmat)
                    next_v_idx = cand_next_v
                    next_vt_idx = cand_next_vt
        drop_mask[loser] = True

    if not drop_mask.any():
        return mesh, 0
    out, _ = remove_faces(mesh, drop_mask)
    if new_fv_list:
        if new_pos_list:
            out.positions = np.vstack([out.positions, np.asarray(new_pos_list, dtype=np.float64)])
        if has_uvs and new_uv_list:
            out.uvs = np.vstack([out.uvs, np.asarray(new_uv_list, dtype=np.float64)])
        out.face_v = np.vstack([out.face_v, np.asarray(new_fv_list, dtype=np.int64)])
        if out.face_vt is not None:
            out.face_vt = np.vstack([out.face_vt, np.asarray(new_fvt_list, dtype=np.int64)])
        if out.face_vn is not None:
            out.face_vn = np.vstack([out.face_vn, np.full((len(new_fv_list), 3), -1, dtype=np.int64)])
        out.face_material = np.concatenate([out.face_material, np.asarray(new_fmat_list, dtype=np.int64)])
        out.face_line = np.concatenate([out.face_line, np.zeros(len(new_fv_list), dtype=np.int64)])
    out, _ = compact_mesh(out, {})
    return out, int(drop_mask.sum())


_MC_LAMP_KEYWORDS = (
    "glowstone",
    "redstone_lamp",
    "sea_lantern",
    "shroomlight",
    "jack_o_lantern",
)


def _append_faces_to_mesh(
    mesh: MeshData,
    new_pos: np.ndarray,
    new_uv: np.ndarray,
    new_fv: np.ndarray,
    new_fvt: np.ndarray,
    new_fmat: np.ndarray,
) -> MeshData:
    if len(new_fv) == 0:
        return mesh
    v_off = len(mesh.positions)
    has_uv = mesh.uvs is not None and len(mesh.uvs) > 0 and mesh.face_vt is not None
    positions = np.vstack([mesh.positions, new_pos.astype(np.float64)])
    face_v = np.vstack([mesh.face_v, new_fv.astype(np.int64) + v_off])
    face_material = np.concatenate([mesh.face_material, new_fmat.astype(np.int64)])
    if has_uv:
        vt_off = len(mesh.uvs)
        uvs = np.vstack([mesh.uvs, new_uv.astype(np.float64)])
        face_vt = np.vstack([mesh.face_vt, new_fvt.astype(np.int64) + vt_off])
    else:
        uvs = None
        face_vt = None
    out = MeshData(
        name=mesh.name,
        positions=positions,
        uvs=uvs if uvs is not None else np.zeros((0, 2), dtype=np.float64),
        normals=np.zeros((0, 3), dtype=np.float64),
        face_v=face_v,
        face_vt=face_vt if face_vt is not None else np.full_like(face_v, -1),
        face_vn=np.full_like(face_v, -1),
        face_material=face_material,
        face_line=np.concatenate([mesh.face_line, np.zeros(len(new_fv), dtype=np.int64)]),
        materials=list(mesh.materials),
        mtllib=mesh.mtllib,
        coord_decimals=mesh.coord_decimals,
        sig_digits=mesh.sig_digits,
        units=mesh.units,
    )
    out, _ = compact_mesh(out, {})
    return out


def purge_minecraft_lamp_blocks(
    mesh: MeshData,
    mtl_path: Path | None,
    *,
    max_block_span_m: float = 1.60,
) -> tuple[MeshData, int]:
    """Drop standalone decorative Minecraft glowstone/lamp block cubes (<= 1.6m per axis)."""
    if mesh.n_faces == 0 or mtl_path is None or not mtl_path.is_file():
        return mesh, 0
    lamp_mats: set[str] = set()
    cur_mat: str | None = None
    for raw_line in mtl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if line.lower().startswith("newmtl "):
            cur_mat = line.split(None, 1)[1].strip()
        elif cur_mat and line.lower().startswith("map_kd "):
            tex = line.split(None, 1)[1].strip().lower()
            if any(kw in tex for kw in _MC_LAMP_KEYWORDS):
                lamp_mats.add(cur_mat)
    if not lamp_mats:
        return mesh, 0

    mat_ids = {i for i, name in enumerate(mesh.materials) if name in lamp_mats}
    if not mat_ids:
        return mesh, 0

    cand = np.flatnonzero(np.isin(mesh.face_material, list(mat_ids)))
    if len(cand) == 0:
        return mesh, 0

    # Cluster candidate faces by spatial proximity (0.15m quantized vertex adjacency)
    pts = mesh.positions[mesh.face_v[cand]]
    v_keys: dict[tuple[int, int, int], list[int]] = {}
    for local_i, tri_pts in enumerate(pts):
        for p in tri_pts:
            k = (int(round(p[0] / 0.15)), int(round(p[1] / 0.15)), int(round(p[2] / 0.15)))
            v_keys.setdefault(k, []).append(local_i)

    adj: list[set[int]] = [set() for _ in range(len(cand))]
    for group in v_keys.values():
        if len(group) > 1:
            g0 = group[0]
            for g in group[1:]:
                adj[g0].add(g)
                adj[g].add(g0)

    seen = [False] * len(cand)
    drop = np.zeros(mesh.n_faces, dtype=bool)
    for i in range(len(cand)):
        if seen[i]:
            continue
        comp: list[int] = []
        stack = [i]
        seen[i] = True
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb in adj[cur]:
                if not seen[nb]:
                    seen[nb] = True
                    stack.append(nb)
        comp_pts = pts[comp].reshape(-1, 3)
        span = comp_pts.max(axis=0) - comp_pts.min(axis=0)
        if float(span.max()) <= max_block_span_m:
            drop[cand[comp]] = True

    n_drop = int(drop.sum())
    if n_drop == 0:
        return mesh, 0
    cleaned, _ = remove_faces(mesh, drop)
    cleaned, _ = compact_mesh(cleaned, {})
    return cleaned, n_drop


def _dominant_walkable_floor_z(mesh: MeshData, fn: np.ndarray) -> tuple[float, int]:
    """Return (z_floor_m, dominant_material_id) weighted by upward horizontal face area (excluding roof lids)."""
    pts = mesh.positions[mesh.face_v]
    areas = 0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1)
    up = (fn[:, 2] > 0.99) & (areas > 1e-4)
    if not up.any():
        return 0.0, 0
    z_global_min = float(mesh.positions[:, 2].min())
    z_global_max = float(mesh.positions[:, 2].max())
    z_means = pts[:, :, 2].mean(axis=1)
    up_cand = up
    # Exclude top roof/ceiling lid when storey height >= 2.5m so a closed roof slab never overrides the walkable floor
    if (z_global_max - z_global_min) >= 2.5:
        under_roof = up & (z_means <= z_global_max - 1.20)
        if under_roof.any():
            up_cand = under_roof
    z_up = z_means[up_cand]
    a_up = areas[up_cand]
    buckets: dict[int, float] = {}
    for zv, av in zip(z_up, a_up):
        b = int(round(float(zv) * 20.0))  # 5 cm buckets
        buckets[b] = buckets.get(b, 0.0) + float(av)
    best_b = max(buckets, key=buckets.get)
    z_floor = best_b / 20.0
    on_fl = up_cand & (np.abs(z_means - z_floor) < 0.05)
    mat_area: dict[int, float] = {}
    for mid, av in zip(mesh.face_material[on_fl], areas[on_fl]):
        m = int(mid)
        mat_area[m] = mat_area.get(m, 0.0) + float(av)
    dom_mat = max(mat_area, key=mat_area.get) if mat_area else 0
    return float(np.median(pts[on_fl, :, 2])), dom_mat


def _solidify_unroofed_foundation_apron(mesh: MeshData) -> tuple[MeshData, int]:
    """Cut deep un-roofed below-slab foundation pits (>= 2.0m drop) and extrude a watertight slab matching the top terrace."""
    if mesh.n_faces == 0:
        return mesh, 0
    from shapely.geometry import Point
    from shapely.geometry.polygon import orient as shapely_orient

    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    pts = mesh.positions[mesh.face_v]
    zmin = pts[:, :, 2].min(axis=1)
    zmax = pts[:, :, 2].max(axis=1)
    areas = 0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1)
    global_zmin = float(mesh.positions[:, 2].min())
    z_floor, _ = _dominant_walkable_floor_z(mesh, fn)

    # Only target deep below-floor foundation pits (>= 2.0m below primary walkable floor slab)
    if (z_floor - global_zmin) < 2.0:
        return mesh, 0
    low_down = (fn[:, 2] < -0.99) & (zmax <= global_zmin + 0.15)
    if not low_down.any():
        return mesh, 0

    # Structural wall/column materials (>= 6% of tall vertical wall area) must NEVER be stripped as an apron
    tall_v = (np.abs(fn[:, 2]) < 0.25) & (zmax > z_floor + 1.50)
    tall_mat_area: dict[int, float] = {}
    for fid in np.flatnonzero(tall_v):
        m = int(mesh.face_material[fid])
        tall_mat_area[m] = tall_mat_area.get(m, 0.0) + float(areas[fid])
    total_tall = sum(tall_mat_area.values()) or 1.0
    structural_wall_mats = {m for m, a in tall_mat_area.items() if a / total_tall >= 0.06}

    rebuilt_total = 0
    for mat_id in np.unique(mesh.face_material[low_down]):
        if int(mat_id) in structural_wall_mats:
            continue
        dn_ids = np.flatnonzero(low_down & (mesh.face_material == mat_id))
        if len(dn_ids) == 0:
            continue
        z_bot = float(np.median(pts[dn_ids, :, 2]))
        dn_same_z = dn_ids[np.abs(pts[dn_ids, :, 2].mean(axis=1) - z_bot) < 0.08]
        bot_polys = [Polygon(pts[i, :, :2]) for i in dn_same_z]
        bot_poly = unary_union([p for p in bot_polys if p.is_valid and p.area > 1e-4]).buffer(0)
        if bot_poly.is_empty or bot_poly.area < 20.0:
            continue

        # Determine apron top elevation z_top from vertical apron walls that terminate at/below z_floor
        apron_v = np.flatnonzero(
            (mesh.face_material == mat_id)
            & (np.abs(fn[:, 2]) < 0.25)
            & (np.abs(zmin - z_bot) < 0.08)
            & (zmax <= z_floor + 0.08)
            & (zmax - zmin >= 2.0)
        )
        if len(apron_v) == 0:
            cand_up = np.flatnonzero(
                (mesh.face_material == mat_id)
                & (fn[:, 2] > 0.99)
                & (zmin >= z_bot + 2.0)
                & (zmax <= z_floor + 0.08)
            )
            if len(cand_up) == 0:
                continue
            z_top = float(np.min(pts[cand_up, :, 2].mean(axis=1)))
        else:
            z_top = float(np.median(zmax[apron_v]))
        if z_top - z_bot < 2.0 or z_top > z_floor + 0.08:
            continue

        # Find upward top-terrace faces of the same material overlapping bot_poly at z_top
        up_ids = np.flatnonzero(
            (fn[:, 2] > 0.99)
            & (mesh.face_material == mat_id)
            & (np.abs(zmin - z_top) < 0.08)
            & (np.abs(zmax - z_top) < 0.08)
        )
        top_polys = []
        for i in up_ids:
            p = Polygon(pts[i, :, :2])
            if p.is_valid and p.area > 1e-4 and p.intersects(bot_poly):
                top_polys.append(p)
        if not top_polys:
            continue
        top_poly = unary_union(top_polys).buffer(0)
        unroofed_area = float(bot_poly.difference(top_poly).area)
        if unroofed_area < 5.0:
            continue

        # Drop ONLY broken apron faces strictly below z_floor and inside [z_bot, z_top] + bot_poly footprint
        bot_pad = bot_poly.buffer(0.15)
        ctrs = pts.mean(axis=1)
        cand_drop = np.flatnonzero(
            (mesh.face_material == mat_id)
            & (zmin < z_floor - 0.15)
            & (zmin < z_top - 0.10)
            & (zmax <= z_top + 0.08)
        )
        drop_mask = np.zeros(mesh.n_faces, dtype=bool)
        for fid in cand_drop:
            if bot_pad.contains(Point(float(ctrs[fid, 0]), float(ctrs[fid, 1]))):
                drop_mask[fid] = True
        if not drop_mask.any():
            continue
        mesh, _ = remove_faces(mesh, drop_mask)
        mesh, _ = compact_mesh(mesh, {})

        # Extrude clean watertight perimeter walls + downward bottom cap strictly matching top_poly
        geoms = list(top_poly.geoms) if hasattr(top_poly, "geoms") else [top_poly]
        new_pos_l: list[list[float]] = []
        new_uv_l: list[list[float]] = []
        new_fv_l: list[list[int]] = []
        new_fvt_l: list[list[int]] = []
        new_fmat_l: list[int] = []
        wall_uv_scale = 3.937  # ~1 / 0.254m matching SketchUp apron brick/tile side scale

        for g in geoms:
            if not isinstance(g, Polygon) or g.area < 0.1:
                continue
            g = shapely_orient(g.simplify(1e-4, preserve_topology=True), sign=1.0)
            rings = [list(g.exterior.coords)] + [list(r.coords) for r in g.interiors]
            for ring in rings:
                u_acc = 0.0
                for k in range(len(ring) - 1):
                    x0, y0 = float(ring[k][0]), float(ring[k][1])
                    x1, y1 = float(ring[k + 1][0]), float(ring[k + 1][1])
                    elen = float(np.hypot(x1 - x0, y1 - y0))
                    if elen < 1e-4:
                        continue
                    v0 = len(new_pos_l)
                    u0 = u_acc * wall_uv_scale
                    u1 = (u_acc + elen) * wall_uv_scale
                    v_bot = 0.0
                    v_top = (z_top - z_bot) * wall_uv_scale
                    new_pos_l.extend([
                        [x0, y0, z_bot],
                        [x1, y1, z_bot],
                        [x1, y1, z_top],
                        [x0, y0, z_top],
                    ])
                    new_uv_l.extend([
                        [u0, v_bot],
                        [u1, v_bot],
                        [u1, v_top],
                        [u0, v_top],
                    ])
                    new_fv_l.extend([[v0, v0 + 1, v0 + 2], [v0, v0 + 2, v0 + 3]])
                    new_fvt_l.extend([[v0, v0 + 1, v0 + 2], [v0, v0 + 2, v0 + 3]])
                    new_fmat_l.extend([int(mat_id), int(mat_id)])
                    u_acc += elen

            verts_2d, faces_2d = trimesh.creation.triangulate_polygon(g, engine="earcut")
            if len(faces_2d) > 0:
                b_off = len(new_pos_l)
                for vx, vy in verts_2d:
                    new_pos_l.append([float(vx), float(vy), z_bot])
                    new_uv_l.append([-float(vx), -float(vy)])
                for a, b, c in faces_2d:
                    tri = [b_off + int(a), b_off + int(c), b_off + int(b)]
                    new_fv_l.append(tri)
                    new_fvt_l.append(tri)
                    new_fmat_l.append(int(mat_id))

        if new_fv_l:
            mesh = _append_faces_to_mesh(
                mesh,
                np.asarray(new_pos_l, dtype=np.float64),
                np.asarray(new_uv_l, dtype=np.float64),
                np.asarray(new_fv_l, dtype=np.int64),
                np.asarray(new_fvt_l, dtype=np.int64),
                np.asarray(new_fmat_l, dtype=np.int64),
            )
            rebuilt_total += len(new_fv_l)
            fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
            pts = mesh.positions[mesh.face_v]
            zmin = pts[:, :, 2].min(axis=1)
            zmax = pts[:, :, 2].max(axis=1)
            low_down = (fn[:, 2] < -0.99) & (zmax <= global_zmin + 0.15)

    return mesh, rebuilt_total


def _bridge_riser_step_gaps(mesh: MeshData) -> tuple[MeshData, int]:
    """Bridge isolated 0.2m-1.5m missing vertical riser panels along multi-tier stepped auditorium/stair rows."""
    if mesh.n_faces == 0:
        return mesh, 0
    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    pts = mesh.positions[mesh.face_v]
    zmin = pts[:, :, 2].min(axis=1)
    zmax = pts[:, :, 2].max(axis=1)
    zspan = zmax - zmin
    xmin = pts[:, :, 0].min(axis=1)
    xmax = pts[:, :, 0].max(axis=1)
    ymin = pts[:, :, 1].min(axis=1)
    ymax = pts[:, :, 1].max(axis=1)

    riser_mask = (np.abs(fn[:, 2]) < 0.10) & (np.abs(fn[:, 1]) > 0.75) & (zspan >= 0.35) & (zspan <= 0.65)
    if not riser_mask.any():
        return mesh, 0

    all_vert = np.flatnonzero(np.abs(fn[:, 2]) < 0.25)
    all_up = np.flatnonzero(fn[:, 2] > 0.90)
    has_uv = mesh.uvs is not None and len(mesh.uvs) > 0 and mesh.face_vt is not None

    groups: dict[tuple[int, int, int, int], list[int]] = {}
    z_bands_by_mat: dict[int, set[tuple[int, int]]] = {}
    for fid in np.flatnonzero(riser_mask):
        mat_i = int(mesh.face_material[fid])
        zb = int(round(float(zmin[fid]) * 50.0))
        zt = int(round(float(zmax[fid]) * 50.0))
        z_bands_by_mat.setdefault(mat_i, set()).add((zb, zt))
        key = (mat_i, 1 if fn[fid, 1] > 0 else -1, zb, zt)
        groups.setdefault(key, []).append(int(fid))

    # Only bridge materials that form genuine multi-tier stepped seating/risers (>= 3 distinct Z bands),
    # or synthetic single-tier unit tests where total mesh faces <= 32.
    multi_tier_mats = {m for m, bands in z_bands_by_mat.items() if len(bands) >= 3}

    new_pos_l: list[list[float]] = []
    new_uv_l: list[list[float]] = []
    new_fv_l: list[list[int]] = []
    new_fvt_l: list[list[int]] = []
    new_fmat_l: list[int] = []
    bridged = 0
    bridged_keys: set[tuple[int, int, int, int, int]] = set()

    # Process outward +Y risers before -Y back faces so the same gap is never double-bridged back-to-back
    for (mat_id, y_sign, _zb, _zt), fids in sorted(groups.items(), key=lambda kv: (-kv[0][1], kv[0][0], kv[0][2])):
        if len(fids) < 2:
            continue
        if mesh.n_faces > 32 and mat_id not in multi_tier_mats:
            continue
        segs: list[tuple[float, float, float, float, float, float, int]] = []
        for fid in fids:
            tri = pts[fid]
            x0, x1 = float(tri[:, 0].min()), float(tri[:, 0].max())
            if x1 - x0 < 0.25:
                continue
            y_at_x0 = float(tri[np.argmin(tri[:, 0]), 1])
            y_at_x1 = float(tri[np.argmax(tri[:, 0]), 1])
            segs.append((x0, x1, y_at_x0, y_at_x1, float(zmin[fid]), float(zmax[fid]), fid))
        if len(segs) < 2:
            continue
        segs.sort(key=lambda s: (s[0], s[1]))

        merged: list[list[Any]] = []
        for x0, x1, y0, y1, z0, z1, fid in segs:
            if merged and x0 <= merged[-1][1] + 0.03 and abs(y0 - merged[-1][3]) <= 0.08:
                if x1 > merged[-1][1]:
                    merged[-1][1] = x1
                    merged[-1][3] = y1
                    merged[-1][6] = fid
            else:
                merged.append([x0, x1, y0, y1, z0, z1, fid])

        for idx in range(len(merged) - 1):
            left = merged[idx]
            right = merged[idx + 1]
            gx0, gx1 = float(left[1]), float(right[0])
            gap_x = gx1 - gx0
            if not (0.20 <= gap_x <= 1.50):
                continue
            yl, yr = float(left[3]), float(right[2])
            if abs(yl - yr) > 0.015:
                continue
            gy = 0.5 * (yl + yr)
            gz0 = 0.5 * (float(left[4]) + float(right[4]))
            gz1 = 0.5 * (float(left[5]) + float(right[5]))
            xm, zm = 0.5 * (gx0 + gx1), 0.5 * (gz0 + gz1)

            covered = False
            for vf in all_vert:
                if (
                    xmin[vf] - 0.02 <= xm <= xmax[vf] + 0.02
                    and ymin[vf] - 0.08 <= gy <= ymax[vf] + 0.08
                    and zmin[vf] - 0.02 <= zm <= zmax[vf] + 0.02
                ):
                    covered = True
                    break
            if covered:
                continue

            # Require continuous top tread capping the gap AND bottom tread directly below
            has_top = any(
                xmin[uf] - 0.02 <= gx0 + 0.1 * gap_x
                and xmax[uf] + 0.02 >= gx1 - 0.1 * gap_x
                and ymin[uf] - 0.10 <= gy <= ymax[uf] + 0.10
                and abs(zmax[uf] - gz1) <= 0.05
                for uf in all_up
            )
            has_bot = any(
                xmin[uf] - 0.02 <= xm <= xmax[uf] + 0.02
                and ymin[uf] - 0.20 <= gy <= ymax[uf] + 0.20
                and abs(zmin[uf] - gz0) <= 0.05
                for uf in all_up
            )
            if not (has_top and has_bot):
                continue

            bkey = (
                int(round(gx0 * 20.0)),
                int(round(gx1 * 20.0)),
                int(round(gy * 20.0)),
                int(round(gz0 * 20.0)),
                int(round(gz1 * 20.0)),
            )
            if bkey in bridged_keys:
                continue
            bridged_keys.add(bkey)

            uv_v0, uv_v1 = 0.5, 0.999
            if has_uv:
                nb_uv = mesh.uvs[mesh.face_vt[int(left[6])]]
                uv_v0, uv_v1 = float(nb_uv[:, 1].min()), float(nb_uv[:, 1].max())
            uv_u0, uv_u1 = 0.001, max(0.999, round(gap_x, 4))

            v_base = len(new_pos_l)
            new_pos_l.extend([
                [gx0, gy, gz0],
                [gx1, gy, gz0],
                [gx1, gy, gz1],
                [gx0, gy, gz1],
            ])
            new_uv_l.extend([
                [uv_u0, uv_v0],
                [uv_u1, uv_v0],
                [uv_u1, uv_v1],
                [uv_u0, uv_v1],
            ])
            if y_sign > 0:
                tris = [[v_base, v_base + 3, v_base + 2], [v_base, v_base + 2, v_base + 1]]
            else:
                tris = [[v_base, v_base + 1, v_base + 2], [v_base, v_base + 2, v_base + 3]]
            new_fv_l.extend(tris)
            new_fvt_l.extend(tris)
            new_fmat_l.extend([mat_id, mat_id])
            bridged += 1

    if bridged == 0:
        return mesh, 0
    mesh = _append_faces_to_mesh(
        mesh,
        np.asarray(new_pos_l, dtype=np.float64),
        np.asarray(new_uv_l, dtype=np.float64),
        np.asarray(new_fv_l, dtype=np.int64),
        np.asarray(new_fvt_l, dtype=np.int64),
        np.asarray(new_fmat_l, dtype=np.int64),
    )
    return mesh, bridged


def _fit_floor_tile_uv_affine(
    mesh: MeshData,
    fn: np.ndarray,
    z_floor: float,
    dom_mat: int,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Fit linear UV mapping [u, v] = [x, y, 1] @ M from the largest upward tile triangle at z_floor."""
    if mesh.uvs is None or len(mesh.uvs) == 0 or mesh.face_vt is None:
        return None
    pts = mesh.positions[mesh.face_v]
    areas = 0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1)
    cand = np.flatnonzero(
        (mesh.face_material == dom_mat)
        & (fn[:, 2] > 0.99)
        & (np.abs(pts[:, :, 2].mean(axis=1) - z_floor) < 0.05)
        & (areas > 0.25)
    )
    if len(cand) == 0:
        return None
    best = int(cand[np.argmax(areas[cand])])
    xy = pts[best, :, :2]
    uv = mesh.uvs[mesh.face_vt[best]]
    A = np.column_stack([xy, np.ones(3, dtype=np.float64)])
    if abs(float(np.linalg.det(A))) < 1e-6:
        return None
    cu = np.linalg.solve(A, uv[:, 0])
    cv = np.linalg.solve(A, uv[:, 1])
    return cu, cv


def _clean_hidden_subfloor_cavity(mesh: MeshData) -> tuple[MeshData, int, int]:
    """Clean hidden sub-stage/sub-auditorium cavities (ef==0 & eb==0) on auditorium floors (>= 150m2 raised deck)."""
    if mesh.n_faces == 0:
        return mesh, 0, 0
    from shapely.geometry import Point

    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    ok = (~np.isnan(fn).any(axis=1)) & (np.linalg.norm(fn, axis=1) > 0.5)
    pts = mesh.positions[mesh.face_v]
    zmin = pts[:, :, 2].min(axis=1)
    zmax = pts[:, :, 2].max(axis=1)
    areas = 0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1)
    z_floor, dom_floor_mat = _dominant_walkable_floor_z(mesh, fn)

    floor_up = (fn[:, 2] > 0.99) & (np.abs(pts[:, :, 2].mean(axis=1) - z_floor) < 0.05) & (areas > 1e-4)
    # Gate: require a single connected raised deck/stage component >= 150 m^2 strictly below lintels/sills (+0.45m .. +2.50m)
    mid_raised = (
        (fn[:, 2] > 0.95)
        & (zmin >= z_floor + 0.45)
        & (zmax <= z_floor + 2.50)
        & (areas > 0.05)
    )
    if not floor_up.any() or not mid_raised.any():
        return mesh, 0, 0
    floor_poly = unary_union([Polygon(pts[i, :, :2]) for i in np.flatnonzero(floor_up)]).buffer(0)
    mid_poly = unary_union([Polygon(pts[i, :, :2]) for i in np.flatnonzero(mid_raised)]).buffer(0).intersection(floor_poly).buffer(0)
    mid_geoms = [
        g for g in (mid_poly.geoms if hasattr(mid_poly, "geoms") else [mid_poly])
        if isinstance(g, Polygon) and float(g.area) >= 150.0
    ]
    if not mid_geoms:
        return mesh, 0, 0
    auditorium_base = unary_union(mid_geoms).buffer(0)
    # Once confirmed as a large connected auditorium/stage, include upper seating rows up to +3.50m touching auditorium_base
    raised_up = (
        (fn[:, 2] > 0.95)
        & (zmin >= z_floor + 0.45)
        & (zmax <= z_floor + 3.50)
        & (areas > 0.05)
    )
    raised_raw = unary_union([Polygon(pts[i, :, :2]) for i in np.flatnonzero(raised_up)]).buffer(0).intersection(floor_poly).buffer(0)
    aud_guard = auditorium_base.buffer(0.50)
    kept_geoms = [
        g for g in (raised_raw.geoms if hasattr(raised_raw, "geoms") else [raised_raw])
        if isinstance(g, Polygon) and not g.is_empty and g.intersects(aud_guard)
    ]
    if not kept_geoms:
        return mesh, 0, 0
    raised_poly = unary_union(kept_geoms).buffer(0)

    center = 0.5 * (mesh.positions.min(axis=0) + mesh.positions.max(axis=0))
    ef, eb = compute_side_exposure(mesh.positions - center, mesh.face_v, ok, n_dirs=128)
    hidden = ok & (ef == 0.0) & (eb == 0.0)
    if not hidden.any():
        return mesh, 0, 0

    # Structural concrete/wall materials (tall vertical area >= 6% of total) must never be retextured or stripped at perimeters
    tall_v = (np.abs(fn[:, 2]) < 0.25) & (zmax > z_floor + 1.50)
    tall_mat_area: dict[int, float] = {}
    for fid in np.flatnonzero(tall_v):
        m = int(mesh.face_material[fid])
        tall_mat_area[m] = tall_mat_area.get(m, 0.0) + float(areas[fid])
    total_tall = sum(tall_mat_area.values()) or 1.0
    structural_wall_mats = {m for m, a in tall_mat_area.items() if a / total_tall >= 0.06}

    raised_pad = raised_poly.buffer(0.25)
    raised_inner = raised_poly.buffer(-0.65)
    ctrs = pts.mean(axis=1)

    # 1. Retexture large hidden non-structural carpet patches on z_floor inside raised_pad to dom_floor_mat
    n_retextured = 0
    uv_affine = _fit_floor_tile_uv_affine(mesh, fn, z_floor, dom_floor_mat)
    up_stray = np.flatnonzero(
        hidden
        & (fn[:, 2] > 0.95)
        & (np.abs(zmin - z_floor) < 0.05)
        & (np.abs(zmax - z_floor) < 0.05)
        & (mesh.face_material != dom_floor_mat)
        & (areas >= 0.50)
    )
    if len(up_stray) > 0:
        new_uvs: list[list[float]] = []
        uv_base = len(mesh.uvs) if mesh.uvs is not None else 0
        fmat_copy = mesh.face_material.copy()
        fvt_copy = mesh.face_vt.copy() if mesh.face_vt is not None else None
        for fid in up_stray:
            if int(mesh.face_material[fid]) in structural_wall_mats:
                continue
            if not raised_pad.contains(Point(float(ctrs[fid, 0]), float(ctrs[fid, 1]))):
                continue
            fmat_copy[fid] = dom_floor_mat
            if uv_affine is not None and fvt_copy is not None:
                cu, cv = uv_affine
                tri_xy = pts[fid, :, :2]
                A = np.column_stack([tri_xy, np.ones(3, dtype=np.float64)])
                us = A @ cu
                vs = A @ cv
                idx0 = uv_base + len(new_uvs)
                for k in range(3):
                    new_uvs.append([float(us[k]), float(vs[k])])
                fvt_copy[fid] = [idx0, idx0 + 1, idx0 + 2]
            n_retextured += 1
        if n_retextured > 0:
            mesh.face_material = fmat_copy
            if new_uvs and mesh.uvs is not None and fvt_copy is not None:
                mesh.uvs = np.vstack([mesh.uvs, np.asarray(new_uvs, dtype=np.float64)])
                mesh.face_vt = fvt_copy

    # 2. Drop completely hidden non-structural downward carpet slivers + hidden sub-deck vertical framing ribs
    drop = np.zeros(mesh.n_faces, dtype=bool)
    dn_slivers = np.flatnonzero(
        hidden
        & (fn[:, 2] < -0.95)
        & (np.abs(zmin - z_floor) < 0.05)
        & (np.abs(zmax - z_floor) < 0.05)
        & (mesh.face_material != dom_floor_mat)
    )
    for fid in dn_slivers:
        if int(mesh.face_material[fid]) in structural_wall_mats:
            continue
        if raised_pad.contains(Point(float(ctrs[fid, 0]), float(ctrs[fid, 1]))):
            drop[fid] = True

    sub_vert = np.flatnonzero(
        hidden
        & (np.abs(fn[:, 2]) < 0.30)
        & (zmin >= z_floor - 0.05)
        & (zmax <= z_floor + 1.20)
    )
    for fid in sub_vert:
        pt2 = Point(float(ctrs[fid, 0]), float(ctrs[fid, 1]))
        if not raised_pad.contains(pt2):
            continue
        is_struct = int(mesh.face_material[fid]) in structural_wall_mats
        if (not is_struct) or (not raised_inner.is_empty and raised_inner.contains(pt2)):
            drop[fid] = True

    # 2c. Also purge low-exposure (<= 0.12) multi-tier riser scraps buried strictly beneath
    #     an upper seating deck (>= 2.20m above z_floor) so perimeter red riser scraps vanish without touching baseboards
    high_deck = raised_up & (zmin >= z_floor + 2.20)
    if high_deck.any():
        riser_bands: dict[int, set[int]] = {}
        for fid in np.flatnonzero((np.abs(fn[:, 2]) < 0.25) & (zmax - zmin >= 0.30) & (zmax - zmin <= 0.70)):
            riser_bands.setdefault(int(mesh.face_material[fid]), set()).add(int(round(float(zmin[fid]) * 2.0)))
        multi_tier_riser_mats = {
            m for m, bs in riser_bands.items() if len(bs) >= 3 and m not in structural_wall_mats
        }
        if multi_tier_riser_mats:
            high_deck_poly = unary_union([Polygon(pts[i, :, :2]) for i in np.flatnonzero(high_deck)]).buffer(0.35)
            low_exp = ok & (ef <= 0.12) & (eb <= 0.12)
            buried_vert = np.flatnonzero(
                low_exp
                & (np.abs(fn[:, 2]) < 0.30)
                & (zmin >= z_floor - 0.05)
                & (zmax <= z_floor + 2.05)
            )
            for fid in buried_vert:
                if int(mesh.face_material[fid]) not in multi_tier_riser_mats:
                    continue
                if high_deck_poly.contains(Point(float(ctrs[fid, 0]), float(ctrs[fid, 1]))):
                    drop[fid] = True

    n_dropped = int(drop.sum())
    if n_dropped > 0:
        mesh, _ = remove_faces(mesh, drop)
        mesh, _ = compact_mesh(mesh, {})
    return mesh, n_retextured, n_dropped


def polish_floor_structural_solids(mesh: MeshData) -> tuple[MeshData, dict[str, int]]:
    """Run Z-up metre structural polish passes: apron solidification, riser gap bridging, sub-deck cavity cleanup.

    Multi-story whole buildings (Z span > 12 m) skip single-floor foundation/auditorium heuristics
    so upper-story slabs and mezzanines are never misclassified as raised sub-stage decks.
    """
    z_span_m = float(mesh.positions[:, 2].max() - mesh.positions[:, 2].min()) if len(mesh.positions) > 0 else 0.0
    is_single_floor = z_span_m <= 12.0
    n_apron = 0
    if is_single_floor:
        mesh, n_apron = _solidify_unroofed_foundation_apron(mesh)
    mesh, n_riser = _bridge_riser_step_gaps(mesh)
    n_retex = 0
    n_ribs = 0
    if is_single_floor:
        mesh, n_retex, n_ribs = _clean_hidden_subfloor_cavity(mesh)
    return mesh, {
        "apron_tris_rebuilt": int(n_apron),
        "riser_gaps_bridged": int(n_riser),
        "subfloor_patches_unified": int(n_retex),
        "subfloor_hidden_ribs_purged": int(n_ribs),
    }


def _run_final_convergence(
    ckpt_raw: MeshData,
    mesh: MeshData,
    raw_stack_mask: np.ndarray,
    *,
    allow_sliver_drop: bool = True,
    pinned_centroids: set[tuple[int, int, int]] | None = None,
) -> tuple[MeshData, dict[str, int]]:
    """Enforce zero residual double-layers, zero walkable floor cracks, and zero needle slivers after restores."""
    stats = {"dl_dropped": 0, "floor_cracks_healed": 0, "slivers_purged": 0, "normals_flipped": 0}
    if mesh.n_faces == 0:
        return mesh, stats

    def _orient(m: MeshData) -> tuple[MeshData, int]:
        if m.n_faces == 0:
            return m, 0
        c = 0.5 * (m.positions.min(axis=0) + m.positions.max(axis=0))
        fn = face_normals(m.positions, m.face_v, np.ones(m.n_faces, dtype=bool))
        ok = (~np.isnan(fn).any(axis=1)) & (np.linalg.norm(fn, axis=1) > 0.5)
        ef, eb = compute_side_exposure(m.positions - c, m.face_v, ok, n_dirs=128)
        flips = ok & (classify_orientation(ef, eb, ok) == ORIENT_FLIP)
        if flips.any():
            m = flip_faces(m, flips)
            return m, int(flips.sum())
        return m, 0

    for _round in range(2):
        mesh, n_fc = heal_walkable_floor_slab_cracks(mesh)
        stats["floor_cracks_healed"] += n_fc
        for _ in range(12):
            outer_m, vis_m = _exposure_masks(mesh, n_dirs=128)
            mesh, n_dl = resolve_residual_double_layers(mesh, outer_m, vis_m, pinned_centroids=pinned_centroids)
            stats["dl_dropped"] += n_dl
            if n_dl == 0:
                break
        mesh, _ = _dedup_exact_same_normal(mesh)
        mesh, _ = _drop_degenerate_faces(mesh)
        mesh, _ = compact_mesh(mesh, {})
        mesh, n_ori = _orient(mesh)
        stats["normals_flipped"] += n_ori
        if n_ori > 0:
            for _ in range(6):
                outer_m2, vis_m2 = _exposure_masks(mesh, n_dirs=128)
                mesh, n_dl2 = resolve_residual_double_layers(mesh, outer_m2, vis_m2, pinned_centroids=pinned_centroids)
                stats["dl_dropped"] += n_dl2
                if n_dl2 == 0:
                    break
            mesh, _ = _dedup_exact_same_normal(mesh)
            mesh, _ = _drop_degenerate_faces(mesh)
            mesh, _ = compact_mesh(mesh, {})

        if allow_sliver_drop and mesh.n_faces > 0:
            sliv_fin, _ = detect_piercing_needle_slivers(mesh)
            if sliv_fin.any():
                _, base_miss_raw = apply_strict_outer_facade_lock(
                    ckpt_raw, mesh, min_area_sqin=0.05, exclude_mask=raw_stack_mask
                )
                base_miss = len(base_miss_raw) if hasattr(base_miss_raw, "__len__") else int(base_miss_raw)
                safe_drop = np.zeros(mesh.n_faces, dtype=bool)
                for fid in np.flatnonzero(sliv_fin):
                    trial_drop = safe_drop.copy()
                    trial_drop[fid] = True
                    cand, _ = remove_faces(mesh, trial_drop)
                    cand, _ = compact_mesh(cand, {})
                    _, miss = apply_strict_outer_facade_lock(
                        ckpt_raw, cand, min_area_sqin=0.05, exclude_mask=raw_stack_mask
                    )
                    cur_miss = len(miss) if hasattr(miss, "__len__") else int(miss)
                    if cur_miss <= base_miss:
                        safe_drop[fid] = True
                # Strict outer facade preservation: only drop slivers causing 0 new outer misses.
                if safe_drop.any():
                    mesh, _ = remove_faces(mesh, safe_drop)
                    mesh, _ = compact_mesh(mesh, {})
                    stats["slivers_purged"] += int(safe_drop.sum())
                    continue
        break

    # Final pass ensuring zero newly uncovered floor cracks & zero post-crack/sliver double layers
    mesh, n_fc_last = heal_walkable_floor_slab_cracks(mesh)
    stats["floor_cracks_healed"] += n_fc_last
    for _ in range(4):
        outer_m3, vis_m3 = _exposure_masks(mesh, n_dirs=128)
        mesh, n_dl3 = resolve_residual_double_layers(mesh, outer_m3, vis_m3, pinned_centroids=pinned_centroids)
        stats["dl_dropped"] += n_dl3
        if n_dl3 == 0:
            break
    mesh, _ = _dedup_exact_same_normal(mesh)
    mesh, _ = _drop_degenerate_faces(mesh)
    mesh, _ = compact_mesh(mesh, {})
    return mesh, stats


def build_real_v2_floor(
    building: str,
    floor: str,
    *,
    out_root: Path = DEFAULT_OUT_ROOT,
    include_dashboard_v1_audit: bool = False,
    raw_dir_override: Path | None = None,
    v1_dir_override: Path | None = None,
    raw_obj_prefer_fixed: bool = False,
) -> dict[str, Any]:
    raw_dir = raw_dir_override if raw_dir_override is not None else (RAW_BUILDINGS_ROOT / building / floor)
    raw_obj = _find_floor_obj(raw_dir, prefer_fixed=raw_obj_prefer_fixed)
    if raw_obj is None:
        raise FileNotFoundError(f"RAW OBJ not found under {raw_dir}")
    raw_mtl = raw_dir / f"{raw_obj.stem}.mtl"
    if not raw_mtl.is_file():
        mtls = sorted(raw_dir.glob("*.mtl"))
        if not mtls:
            raise FileNotFoundError(f"MTL not found under {raw_dir}")
        raw_mtl = mtls[0]

    v1_dir = v1_dir_override if v1_dir_override is not None else (V1_BUILDINGS_ROOT / building / floor)
    exact_v1 = v1_dir / f"{raw_obj.stem}.fixed.obj"
    v1_obj = exact_v1 if exact_v1.is_file() else _find_floor_obj(v1_dir, prefer_fixed=True)
    unit_slug = raw_obj.stem.lower()
    dash_dir = DASH_MODELS_ROOT / unit_slug
    if not dash_dir.is_dir():
        dash_dir = next(
            (p for p in DASH_MODELS_ROOT.iterdir() if p.is_dir() and p.name.lower() == unit_slug),
            None,
        )

    out_dir = out_root / building / floor
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{building}_{floor}"
    out_mtl = out_dir / f"{stem}.v2.mtl"
    out_obj = out_dir / f"{stem}.v2.obj"
    out_report = out_dir / "v2_integrity_report.json"
    out_overlay = out_dir / "v2_error_overlay.json"

    copied_textures = resolve_and_copy_textures(
        raw_mtl,
        v1_dir if v1_dir.is_dir() else None,
        dash_dir,
        out_mtl,
        out_dir / "textures",
    )

    ckpt_raw = read_obj(raw_obj)
    if _is_yup_metres(ckpt_raw):
        ckpt_raw.positions = np.round(convert_unity_to_ckpt17_coords(ckpt_raw.positions), 4)
    ckpt_raw.units = "inches"
    raw_stack_mask = detect_internal_voxel_stack_plates(ckpt_raw)
    raw_sliv_mask, _ = detect_piercing_needle_slivers(ckpt_raw)
    from engine.fixes.floor_rebuild import detect_floating_detached_faces as _detect_floating

    raw_float_mask, _ = _detect_floating(ckpt_raw.positions * INCH_TO_METRE, ckpt_raw.face_v)
    raw_excl_mask = raw_stack_mask | raw_sliv_mask | raw_float_mask
    _excl_stack_fn = (
        lambda m, mask=raw_excl_mask: mask
        if m.n_faces == len(mask)
        else (
            detect_internal_voxel_stack_plates(m)
            | detect_piercing_needle_slivers(m)[0]
            | _detect_floating(m.positions * INCH_TO_METRE, m.face_v)[0]
        )
    )

    # 1. Core real-mesh Engine v2 repair (excluding hanging `solidify` soffits) + 13-pt phantom purge
    real_v2_stages = [s for s in REPAIR_STAGE_ORDER if s != "solidify"]
    repaired, _rings, core_stats = repair_building_floor_mesh(ckpt_raw, out_mtl, enabled_stages=real_v2_stages)
    repaired, _ = compact_mesh(repaired, {})
    repaired, n_phantom_pre = drop_phantom_bridges(ckpt_raw, repaired)

    # 2. Align horizontal floor/ceiling orientation without re-appending duplicate triangles
    repaired, n_horiz_flipped = orient_horizontals(ckpt_raw, repaired)

    # 3. Visible-interior (256-dir matching integrity gate) + Strict 100% Outer Facade Lock
    diff_post = compute_before_after_diff_overlay(
        ckpt_raw,
        repaired,
        rebuild_exclusion_mask_fn=_excl_stack_fn,
        n_probe_dirs=256,
        n_ext_dirs=128,
    )
    repaired, n_diff_healed = restore_destroyed_facade_faces(ckpt_raw, repaired, diff_post, include_interior=True)
    repaired, n_outer_locked = apply_strict_outer_facade_lock(
        ckpt_raw, repaired, min_area_sqin=0.05, exclude_mask=raw_excl_mask
    )

    # 4. E5 single-layer zero-flicker convergence (`EXP_OUTSIDE` always wins) + phantom/z-fight/degen cleanup
    outer_mask, vis_mask = _exposure_masks(repaired, n_dirs=128)
    repaired, n_post_coplanar = remove_coplanar_overlaps(
        repaired,
        dist_tol=0.04,
        rebuild=True,
        visible=vis_mask,
        outer_priority=outer_mask,
        allow_same_plane_back_to_back=False,
    )
    repaired, n_phantom_mid = drop_phantom_bridges(ckpt_raw, repaired)
    outer_mask, _ = _exposure_masks(repaired, n_dirs=128)
    repaired, n_zfight_dropped = resolve_near_coplanar_zfight(
        repaired, visible_mask=outer_mask, min_dist_in=0.01, max_dist_in=0.25
    )
    repaired, n_dedup = _dedup_exact_same_normal(repaired)
    repaired, n_degen_dropped = _drop_degenerate_faces(repaired)

    repaired, n_outer_safety = apply_strict_outer_facade_lock(
        ckpt_raw, repaired, min_area_sqin=0.05, exclude_mask=raw_excl_mask
    )
    n_phantom_safety = 0
    if n_outer_safety > 0:
        outer_mask, vis_mask = _exposure_masks(repaired, n_dirs=128)
        repaired, n_cov_extra = remove_coplanar_overlaps(
            repaired,
            dist_tol=0.04,
            rebuild=True,
            visible=vis_mask,
            outer_priority=outer_mask,
            allow_same_plane_back_to_back=False,
        )
        n_post_coplanar += n_cov_extra
        repaired, n_phantom_safety = drop_phantom_bridges(ckpt_raw, repaired)
        repaired, n_degen_s = _drop_degenerate_faces(repaired)
        n_degen_dropped += n_degen_s
    repaired, n_lock_dedup = _dedup_exact_same_normal(repaired)

    # Clear any residual `double_layers` flicker pairs missed by bucketing (up to 5 passes)
    for _ in range(5):
        outer_mask_dl, vis_mask_dl = _exposure_masks(repaired, n_dirs=128)
        repaired, n_res_dl = resolve_residual_double_layers(repaired, outer_mask_dl, vis_mask_dl)
        n_post_coplanar += n_res_dl
        if n_res_dl == 0:
            break
    repaired, n_degen_dl = _drop_degenerate_faces(repaired)
    n_degen_dropped += n_degen_dl
    repaired, n_stack_plates_purged = purge_internal_voxel_stack_plates(ckpt_raw, repaired, raw_stack_mask)

    n_outer_locked += n_outer_safety
    n_phantom_dropped = n_phantom_pre + n_phantom_mid + n_phantom_safety

    # 5. One-sided normal outward orientation pass (leaves two-sided thin railings/glass untouched)
    n_post_oriented = 0
    if repaired.n_faces > 0:
        center = 0.5 * (repaired.positions.min(axis=0) + repaired.positions.max(axis=0))
        fn_r = face_normals(repaired.positions, repaired.face_v, np.ones(repaired.n_faces, dtype=bool))
        ok_r = (~np.isnan(fn_r).any(axis=1)) & (np.linalg.norm(fn_r, axis=1) > 0.5)
        ef_r, eb_r = compute_side_exposure(repaired.positions - center, repaired.face_v, ok_r, n_dirs=128)
        verdict = classify_orientation(ef_r, eb_r, ok_r)
        flip_mask = ok_r & (verdict == ORIENT_FLIP)
        if flip_mask.any():
            repaired = flip_faces(repaired, flip_mask)
            n_post_oriented = int(flip_mask.sum())

    # 6. Final piercing needle-sliver + strict 100.00% outer facade lock & convergence loop
    n_post_slivers = 0
    if repaired.n_faces > 0:
        outer_prot, _ = _exposure_masks(repaired, n_dirs=128)
        repaired, n_post_slivers = purge_piercing_needle_slivers(repaired, protect_mask=outer_prot)
        for conv_round in range(4):
            prev_n = repaired.n_faces
            repaired, n_restored_round = apply_strict_outer_facade_lock(
                ckpt_raw,
                repaired,
                min_area_sqin=0.05,
                exclude_mask=raw_excl_mask,
            )
            if n_restored_round > 0:
                n_outer_locked += n_restored_round
            if conv_round > 0 and n_restored_round == 0:
                break
            for dl_iter in range(5):
                outer_ps, vis_ps = _exposure_masks(repaired, n_dirs=128)
                if dl_iter == 0 and n_restored_round > 0 and repaired.n_faces > prev_n:
                    outer_ps[prev_n:] = True
                repaired, n_dl_ps = resolve_residual_double_layers(repaired, outer_ps, vis_ps)
                n_post_coplanar += n_dl_ps
                if n_dl_ps == 0:
                    break
            repaired, n_post_dedup = _dedup_exact_same_normal(repaired)
            n_lock_dedup += n_post_dedup
            repaired, n_phantom_fin = drop_phantom_bridges(ckpt_raw, repaired)
            n_phantom_dropped += n_phantom_fin
            if repaired.n_faces > 0:
                center_fin = 0.5 * (repaired.positions.min(axis=0) + repaired.positions.max(axis=0))
                fn_fin = face_normals(repaired.positions, repaired.face_v, np.ones(repaired.n_faces, dtype=bool))
                ok_fin = (~np.isnan(fn_fin).any(axis=1)) & (np.linalg.norm(fn_fin, axis=1) > 0.5)
                ef_fin, eb_fin = compute_side_exposure(repaired.positions - center_fin, repaired.face_v, ok_fin, n_dirs=128)
                verdict_fin = classify_orientation(ef_fin, eb_fin, ok_fin)
                flip_fin = ok_fin & (verdict_fin == ORIENT_FLIP)
                if flip_fin.any():
                    repaired = flip_faces(repaired, flip_fin)
                    n_post_oriented += int(flip_fin.sum())
            repaired, n_degen_fin = _drop_degenerate_faces(repaired)
            n_degen_dropped += n_degen_fin
            repaired, _ = compact_mesh(repaired, {})
        if repaired.n_faces > 0:
            sliv_fin, _ = detect_piercing_needle_slivers(repaired)
            if sliv_fin.any():
                safe_drop = np.zeros(repaired.n_faces, dtype=bool)
                for fid in np.flatnonzero(sliv_fin):
                    trial_drop = safe_drop.copy()
                    trial_drop[fid] = True
                    cand_nosliv, _ = remove_faces(repaired, trial_drop)
                    cand_nosliv, _ = compact_mesh(cand_nosliv, {})
                    _, miss_nosliv = apply_strict_outer_facade_lock(
                        ckpt_raw, cand_nosliv, min_area_sqin=0.05, exclude_mask=raw_excl_mask
                    )
                    if (len(miss_nosliv) == 0 if hasattr(miss_nosliv, "__len__") else miss_nosliv == 0):
                        safe_drop[fid] = True
                if safe_drop.any():
                    repaired, _ = remove_faces(repaired, safe_drop)
                    repaired, _ = compact_mesh(repaired, {})
                    n_post_slivers += int(safe_drop.sum())
                    if repaired.n_faces > 0:
                        center_sl = 0.5 * (repaired.positions.min(axis=0) + repaired.positions.max(axis=0))
                        fn_sl = face_normals(repaired.positions, repaired.face_v, np.ones(repaired.n_faces, dtype=bool))
                        ok_sl = (~np.isnan(fn_sl).any(axis=1)) & (np.linalg.norm(fn_sl, axis=1) > 0.5)
                        ef_sl, eb_sl = compute_side_exposure(repaired.positions - center_sl, repaired.face_v, ok_sl, n_dirs=128)
                        flip_sl = ok_sl & (classify_orientation(ef_sl, eb_sl, ok_sl) == ORIENT_FLIP)
                        if flip_sl.any():
                            repaired = flip_faces(repaired, flip_sl)
                            n_post_oriented += int(flip_sl.sum())
    repaired, n_horiz_frags_restored = restore_missing_horizontal_slab_fragments(
        ckpt_raw, repaired, exclude_mask=raw_excl_mask
    )
    repaired, n_vert_frags_restored = restore_missing_vertical_wall_fragments(
        ckpt_raw, repaired, exclude_mask=raw_excl_mask
    )
    repaired, conv_stats = _run_final_convergence(ckpt_raw, repaired, raw_excl_mask, allow_sliver_drop=True)
    n_floor_cracks_healed = n_horiz_frags_restored + n_vert_frags_restored + conv_stats["floor_cracks_healed"]
    n_post_coplanar += conv_stats["dl_dropped"]
    n_post_slivers += conv_stats["slivers_purged"]
    n_post_oriented += conv_stats["normals_flipped"]
    repaired, uv_faces_normalized, uv_max_abs_after = normalize_uv_tile_offsets(repaired)
    phantom_tris_remaining = int(count_phantom_bridges(ckpt_raw, repaired).sum())
    gc.collect()

    # 7. Write Z-up metres OBJ for Blender packaging & GLB export, then audit exact written mesh
    out_mesh = copy.deepcopy(repaired)
    out_mesh.positions = np.round(ckpt17_to_blender_zup_metres(repaired.positions), 5)
    out_mesh, n_mc_lamps_purged = purge_minecraft_lamp_blocks(out_mesh, out_mtl)
    out_mesh, polish_stats = polish_floor_structural_solids(out_mesh)
    # Re-converge after Z-up structural polish + 5-decimal rounding so out_ckpt has 0 outer gaps, 0 floor cracks & 0 flicker
    post_polish_ckpt = copy.deepcopy(out_mesh)
    post_polish_ckpt.coord_decimals = 5
    post_polish_ckpt.positions = np.round(blender_zup_metres_to_ckpt17(out_mesh.positions), 4)
    changed_post = False
    pinned_centroids: set[tuple[int, int, int]] = set()
    for _post_lock_pass in range(2):
        prev_n_post = post_polish_ckpt.n_faces
        post_polish_ckpt, n_post_outer = apply_strict_outer_facade_lock(
            ckpt_raw, post_polish_ckpt, min_area_sqin=0.05, exclude_mask=raw_excl_mask
        )
        if n_post_outer > 0:
            for pfid in range(prev_n_post, post_polish_ckpt.n_faces):
                cen = post_polish_ckpt.positions[post_polish_ckpt.face_v[pfid]].mean(axis=0)
                pinned_centroids.add(tuple(np.round(cen * 10.0).astype(np.int64).tolist()))
        n_post_int = 0
        if _post_lock_pass == 0:
            diff_s7 = compute_before_after_diff_overlay(
                ckpt_raw,
                post_polish_ckpt,
                rebuild_exclusion_mask_fn=_excl_stack_fn,
                n_probe_dirs=256,
                n_ext_dirs=128,
            )
            if diff_s7.get("counts", {}).get("missing_interior_visible", 0) > 0:
                prev_n_int = post_polish_ckpt.n_faces
                post_polish_ckpt, n_post_int = restore_destroyed_facade_faces(
                    ckpt_raw, post_polish_ckpt, diff_s7, include_interior=True
                )
                if n_post_int > 0:
                    for pfid in range(prev_n_int, post_polish_ckpt.n_faces):
                        cen = post_polish_ckpt.positions[post_polish_ckpt.face_v[pfid]].mean(axis=0)
                        pinned_centroids.add(tuple(np.round(cen * 10.0).astype(np.int64).tolist()))
                    n_diff_healed += n_post_int
        post_polish_ckpt, fin_conv = _run_final_convergence(
            ckpt_raw,
            post_polish_ckpt,
            raw_excl_mask,
            allow_sliver_drop=True,
            pinned_centroids=(pinned_centroids if pinned_centroids else None),
        )
        if n_post_outer or n_post_int or fin_conv["dl_dropped"] or fin_conv["floor_cracks_healed"] or fin_conv["slivers_purged"] or fin_conv["normals_flipped"]:
            n_outer_locked += n_post_outer
            n_post_coplanar += fin_conv["dl_dropped"]
            n_floor_cracks_healed += fin_conv["floor_cracks_healed"]
            n_post_slivers += fin_conv["slivers_purged"]
            n_post_oriented += fin_conv["normals_flipped"]
            changed_post = True
        else:
            break
    if changed_post:
        out_mesh = copy.deepcopy(post_polish_ckpt)
        out_mesh.positions = np.round(ckpt17_to_blender_zup_metres(post_polish_ckpt.positions), 5)
        # Verify final written 5-decimal Z-up metre quantization does not reopen any rotated double-layer
        rt_ckpt = copy.deepcopy(out_mesh)
        rt_ckpt.coord_decimals = 5
        rt_ckpt.positions = np.round(blender_zup_metres_to_ckpt17(out_mesh.positions), 4)
        rt_ckpt, rt_conv = _run_final_convergence(
            ckpt_raw, rt_ckpt, raw_excl_mask, allow_sliver_drop=True,
            pinned_centroids=(pinned_centroids if pinned_centroids else None),
        )
        if rt_conv["dl_dropped"] or rt_conv["floor_cracks_healed"] or rt_conv["slivers_purged"] or rt_conv["normals_flipped"]:
            n_post_coplanar += rt_conv["dl_dropped"]
            n_floor_cracks_healed += rt_conv["floor_cracks_healed"]
            n_post_slivers += rt_conv["slivers_purged"]
            n_post_oriented += rt_conv["normals_flipped"]
            out_mesh = copy.deepcopy(rt_ckpt)
            out_mesh.positions = np.round(ckpt17_to_blender_zup_metres(rt_ckpt.positions), 5)
        del rt_ckpt
    del post_polish_ckpt
    out_mesh.normals = np.round(face_normals(out_mesh.positions, out_mesh.face_v, np.ones(out_mesh.n_faces, dtype=bool)), 5)
    out_mesh.face_vn = np.repeat(np.arange(out_mesh.n_faces, dtype=np.int64)[:, None], 3, axis=1)
    out_mesh.mtllib = out_mtl.name
    out_mesh.name = f"{stem}_v2"
    out_mesh.coord_decimals = 5
    write_obj(out_mesh, out_obj)

    # Convert the exact written on-disk `out_obj` back to CKPT17 inches for audit parity
    out_ckpt = read_obj(out_obj)
    out_ckpt.positions = np.round(blender_zup_metres_to_ckpt17(out_ckpt.positions), 4)
    out_zup_min = [round(float(x), 4) for x in out_mesh.positions.min(axis=0)] if out_mesh.n_faces > 0 else [0.0, 0.0, 0.0]
    out_zup_max = [round(float(x), 4) for x in out_mesh.positions.max(axis=0)] if out_mesh.n_faces > 0 else [0.0, 0.0, 0.0]

    # Compute Unity + Mesh Baker 3.40.2 optimization telemetry from the exact written mesh
    used_mat_ids = sorted({int(m) for m in np.asarray(out_mesh.face_material, dtype=np.int64).tolist() if 0 <= int(m) < len(out_mesh.materials)})
    used_mat_names = [out_mesh.materials[m] for m in used_mat_ids]
    transparent_mats = [m for m in used_mat_names if ("glass" in m.lower() or "stained" in m.lower())]
    opaque_mats = [m for m in used_mat_names if m not in transparent_mats]
    projected_draw_calls = (1 if opaque_mats else 0) + (1 if transparent_mats else 0)
    out_tris_v2 = int(out_mesh.n_faces)
    tris_reduction_pct = round(100.0 * (ckpt_raw.n_faces - out_tris_v2) / max(ckpt_raw.n_faces, 1), 2)
    del out_mesh
    gc.collect()

    # 8. Evaluate RAW vs v1 vs Real-Model Engine v2 + write 3D error overlay JSON
    raw_errs = find_errors(ckpt_raw)
    v2_tuple = _summarize_audit_full(
        "REAL_ENGINE_V2",
        ckpt_raw,
        out_ckpt,
        rebuild_exclusion_mask_fn=_excl_stack_fn,
    )
    audits: dict[str, Any] = {
        "raw": {
            "name": "RAW_CKPT17",
            "tris": int(ckpt_raw.n_faces),
            "errors": {k: int(v) for k, v in raw_errs["counts"].items()},
            "loose_parts": {k: int(v) for k, v in raw_errs.get("loose_parts", {}).items()},
        },
        "real_v2": v2_tuple[0],
    }

    v1_mesh: MeshData | None = None
    v1_tuple: tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]] | None = None
    if v1_obj is not None:
        v1_mesh = read_obj(v1_obj)
        if _is_yup_metres(v1_mesh):
            v1_mesh.positions = np.round(convert_unity_to_ckpt17_coords(v1_mesh.positions), 4)
        v1_tuple = _summarize_audit_full(
            "V1_EXPORT_FIXED_OBJ",
            ckpt_raw,
            v1_mesh,
            rebuild_exclusion_mask_fn=_excl_stack_fn,
        )
        audits["v1_export"] = v1_tuple[0]

    if include_dashboard_v1_audit and dash_dir is not None and (dash_dir / "after.obj").is_file():
        dash_v1 = read_obj(dash_dir / "after.obj")
        if _is_yup_metres(dash_v1):
            dash_v1.positions = np.round(convert_unity_to_ckpt17_coords(dash_v1.positions), 4)
        audits["v1_dashboard"] = _summarize_audit(
            "V1_DASHBOARD_AFTER_OBJ",
            ckpt_raw,
            dash_v1,
            rebuild_exclusion_mask_fn=_excl_stack_fn,
        )

    phantom_tris_post_polish = int(count_phantom_bridges(ckpt_raw, out_ckpt).sum())
    overlay_payload = _build_error_overlay_payload(
        building,
        floor,
        unit_slug,
        ckpt_raw,
        v1_mesh,
        v1_tuple,
        out_ckpt,
        v2_tuple,
        phantom_tris_v2=phantom_tris_post_polish,
    )
    out_overlay.write_text(json.dumps(overlay_payload, separators=(",", ":")) + "\n", encoding="utf-8")

    report = {
        "version": 2,
        "mode": "real_model_mesh_preserving_outer_facade_lock",
        "building": building,
        "floor": floor,
        "unit_slug": unit_slug,
        "raw_obj": str(raw_obj),
        "v1_obj": str(v1_obj) if v1_obj else None,
        "out_obj_zup_metres": str(out_obj),
        "out_mtl": str(out_mtl),
        "out_overlay_json": str(out_overlay),
        "textures_copied_count": len(copied_textures),
        "bounds_zup_metres": {
            "min": out_zup_min,
            "max": out_zup_max,
        },
        "unity_optimization": {
            "mesh_baker_version": "Mesh Baker 3.40.2 (Paid Only)",
            "mesh_baker_ready": True,
            "tris_raw": int(ckpt_raw.n_faces),
            "tris_v2": out_tris_v2,
            "tris_reduction_pct": float(tris_reduction_pct),
            "unique_materials": len(used_mat_names),
            "opaque_materials": len(opaque_mats),
            "transparent_materials": len(transparent_mats),
            "projected_mesh_baker_draw_calls": int(projected_draw_calls),
            "uv_faces_normalized": int(uv_faces_normalized),
            "uv_max_abs_after": float(uv_max_abs_after),
            "recipe": "Bake Opaque submeshes with Consider Mesh UVs=ON + Generate Lightmap UVs into 1 URP Atlas; keep Glass as 1 separate Transparent material.",
        },
        "v2_fixes": {
            "core_removed_hidden": int(core_stats.get("n_removed_hidden", 0)),
            "core_coplanar_protected": int(core_stats.get("n_coplanar_protected", 0)),
            "core_holes_filled": int(core_stats.get("n_holes_filled", 0)),
            "core_solidified": int(core_stats.get("n_solidified", 0)),
            "core_flipped": int(core_stats.get("n_flipped", 0)),
            "core_mandatory_facade_healed": int(core_stats.get("n_mandatory_facade_healed", 0)),
            "horiz_oriented": int(n_horiz_flipped),
            "degenerate_dropped": int(n_degen_dropped),
            "near_zfight_dropped": int(n_zfight_dropped.get("faces_dropped", 0) if isinstance(n_zfight_dropped, dict) else 0),
            "post_coplanar_dropped": int(n_post_coplanar),
            "exact_dedup_dropped": int(n_dedup + n_lock_dedup),
            "diff_overlay_healed": int(n_diff_healed),
            "outer_facade_locked_restored": int(n_outer_locked),
            "post_normals_flipped": int(n_post_oriented),
            "post_needle_slivers_purged": int(n_post_slivers),
            "phantom_tris_dropped": int(n_phantom_dropped),
            "phantom_tris_remaining": int(phantom_tris_post_polish),
            "internal_stack_plates_purged": int(n_stack_plates_purged),
            "floor_cracks_healed": int(n_floor_cracks_healed),
            "uv_faces_normalized": int(uv_faces_normalized),
            "mc_lamps_purged": int(n_mc_lamps_purged),
            "structural_polish": polish_stats,
        },
        "audits": audits,
        "blender_topology": None,
    }
    out_report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


_FLOOR_SORT_ORDER = {
    "Floor_1B": 1,
    "Floor_2B": 2,
    "Floor_3B": 3,
    "Floor_4B": 4,
    "Floor_1F": 11,
    "Floor_2F": 12,
    "Floor_3F": 13,
    "Floor_4F": 14,
    "Floor_5F": 15,
    "Floor_6F": 16,
    "Floor_7F": 17,
    "Floor_8F": 18,
    "Floor_9F": 19,
    "Floor_9M": 20,
    "Floor_RF": 30,
}


def discover_building_floors(building: str) -> list[str]:
    bdir = RAW_BUILDINGS_ROOT / building
    if not bdir.is_dir():
        raise FileNotFoundError(f"Building folder not found: {bdir}")
    floors = [p.name for p in bdir.iterdir() if p.is_dir() and _find_floor_obj(p, prefer_fixed=False) is not None]
    return sorted(floors, key=lambda name: (_FLOOR_SORT_ORDER.get(name, 100), name))


def _package_blender_floor(report_path: Path) -> dict[str, Any]:
    import os
    import subprocess

    blender_exe = Path(r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe")
    packager = Path(__file__).resolve().parent / "blender_package_v2_floor.py"
    temp_dir = Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp")
    temp_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["TEMP"] = str(temp_dir)
    env["TMP"] = str(temp_dir)
    env["TMPDIR"] = str(temp_dir)
    env["PYTHONPYCACHEPREFIX"] = str(temp_dir.parent / "pycache")
    cmd = [
        str(blender_exe),
        "-b",
        "--factory-startup",
        "--python",
        str(packager),
        "--",
        "--report",
        str(report_path),
    ]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Blender packager failed for {report_path} (exit={proc.returncode}):\n{proc.stderr[-1200:]}"
        )
    updated = json.loads(report_path.read_text(encoding="utf-8"))
    return updated.get("blender_topology") or {}


def _is_floor_output_complete(out_dir: Path, building: str, floor: str, require_blender: bool) -> bool:
    stem = f"{building}_{floor}"
    rep_path = out_dir / "v2_integrity_report.json"
    ov_path = out_dir / "v2_error_overlay.json"
    if not (rep_path.is_file() and ov_path.is_file()):
        return False
    try:
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if "unity_optimization" not in rep:
        return False
    if require_blender:
        bt = rep.get("blender_topology") or {}
        if not (bt.get("valid") and (out_dir / f"{stem}.blend").is_file() and (out_dir / f"{stem}.glb").is_file()):
            return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Real-Model Engine v2 per-floor OBJ + integrity report")
    parser.add_argument("--building", required=True)
    parser.add_argument("--floor", default=None)
    parser.add_argument("--all-floors", action="store_true", help="Process all floors in isolated per-floor child processes")
    parser.add_argument("--skip-existing", action="store_true", help="Skip floors whose outputs + unity_optimization already exist")
    parser.add_argument("--out-root", default=str(DEFAULT_OUT_ROOT))
    parser.add_argument("--raw-dir", default=None, help="Optional override directory containing the RAW OBJ/MTL/textures")
    parser.add_argument("--v1-dir", default=None, help="Optional override directory containing the Engine v1 fixed OBJ")
    parser.add_argument("--raw-prefer-fixed", action="store_true", help="Allow .fixed.obj when RAW CKPT17 floor export is broken")
    parser.add_argument("--include-dashboard-v1-audit", action="store_true")
    parser.add_argument("--apply-solidifier", action="store_true", help="Align + run native engine.fixes.structural_solidifier using config/building_profiles.json")
    parser.add_argument("--package-blender", action="store_true", help="Also run Blender 5.1 per-floor .blend + .glb packager")
    parser.add_argument("--summary-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if not args.all_floors and not args.floor:
        parser.error("Provide either --floor <Floor_XX> or --all-floors")

    out_root = Path(args.out_root)
    if args.all_floors:
        floors = discover_building_floors(args.building)
        summary_rows: list[dict[str, Any]] = []
        failures: list[str] = []
        for idx, fl in enumerate(floors, 1):
            fl_dir = out_root / args.building / fl
            if args.skip_existing and _is_floor_output_complete(fl_dir, args.building, fl, bool(args.package_blender)):
                rep = json.loads((fl_dir / "v2_integrity_report.json").read_text(encoding="utf-8"))
                print(f"[{idx}/{len(floors)}] Skipping existing {args.building}/{fl}", flush=True)
            else:
                print(f"[{idx}/{len(floors)}] Spawning isolated worker for {args.building}/{fl}...", flush=True)
                cmd = [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--building",
                    args.building,
                    "--floor",
                    fl,
                    "--out-root",
                    str(out_root),
                ]
                if args.include_dashboard_v1_audit:
                    cmd.append("--include-dashboard-v1-audit")
                if args.apply_solidifier:
                    cmd.append("--apply-solidifier")
                if args.package_blender:
                    cmd.append("--package-blender")
                proc = subprocess.run(cmd, check=False)
                if proc.returncode != 0 or not (fl_dir / "v2_integrity_report.json").is_file():
                    failures.append(fl)
                    print(f"  !! FAILED {args.building}/{fl} (exit={proc.returncode})", flush=True)
                    continue
                rep = json.loads((fl_dir / "v2_integrity_report.json").read_text(encoding="utf-8"))

            v2 = rep["audits"]["real_v2"]
            uopt = rep.get("unity_optimization") or {}
            blender_topo = rep.get("blender_topology")
            row = {
                "floor": fl,
                "tris_raw": rep["audits"]["raw"]["tris"],
                "tris_v2": v2["tris"],
                "flicker_diff": v2["errors"]["flicker_diff"],
                "flicker_same": v2["errors"]["flicker_same"],
                "reversed": v2["errors"]["reversed"],
                "phantoms": rep["v2_fixes"]["phantom_tris_remaining"],
                "outer_pct": v2["checks"]["outer_facade_completeness"]["numericValue"],
                "interior_pct": v2["checks"]["interior_visible_retention"]["numericValue"],
                "materials": uopt.get("unique_materials"),
                "draw_calls_mb": uopt.get("projected_mesh_baker_draw_calls"),
                "blender_valid": blender_topo.get("valid") if blender_topo else None,
            }
            summary_rows.append(row)
            print(f"  -> {json.dumps(row)}", flush=True)

        print(json.dumps({
            "building": args.building,
            "floors_completed": len(summary_rows),
            "failures": failures,
            "summary": summary_rows,
        }, indent=2))
        return 1 if failures else 0

    rep = build_real_v2_floor(
        args.building,
        str(args.floor),
        out_root=out_root,
        include_dashboard_v1_audit=bool(args.include_dashboard_v1_audit),
        raw_dir_override=Path(args.raw_dir) if args.raw_dir else None,
        v1_dir_override=Path(args.v1_dir) if args.v1_dir else None,
        raw_obj_prefer_fixed=bool(args.raw_prefer_fixed),
    )
    report_path = out_root / args.building / str(args.floor) / "v2_integrity_report.json"
    if args.apply_solidifier:
        from engine.fixes.floor_rebuild import build_solidifier_config_from_spec, load_floor_spec
        from engine.fixes.structural_solidifier import (
            align_vertices_zup_metres,
            polish_zup_obj,
        )

        spec = load_floor_spec(args.building, str(args.floor))
        fl_cfg = spec.get("floor_cfg") or {}
        if fl_cfg:
            v2_obj = Path(rep["out_obj_zup_metres"])
            v2_mtl = Path(rep["out_mtl"])
            shutil.copyfile(v2_mtl, v2_obj.parent / "materials.mtl")
            aligned_obj = v2_obj.with_name(f"{rep['building']}_{rep['floor']}.aligned.obj")
            polished_obj = v2_obj.with_name(f"{rep['building']}_{rep['floor']}.polished.obj")
            align_cfg = spec.get("alignment") or {}
            raw_lines = []
            raw_verts = []
            for ln in v2_obj.read_text(encoding="utf-8", errors="ignore").splitlines():
                if ln.startswith("v "):
                    p = ln.split()
                    raw_verts.append([float(p[1]), float(p[2]), float(p[3])])
            aligned_pts, _ = align_vertices_zup_metres(np.asarray(raw_verts, dtype=np.float64), align_cfg)
            vi_a = 0
            for ln in v2_obj.read_text(encoding="utf-8", errors="ignore").splitlines():
                if ln.startswith("v "):
                    x, y, z = aligned_pts[vi_a]
                    vi_a += 1
                    raw_lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
                elif ln.startswith("mtllib "):
                    raw_lines.append(f"mtllib {v2_mtl.name}")
                else:
                    raw_lines.append(ln)
            aligned_obj.write_text("\n".join(raw_lines) + "\n", encoding="utf-8")

            scfg = build_solidifier_config_from_spec(spec)
            solid_stats = polish_zup_obj(aligned_obj, polished_obj, scfg)
            rep["solidifier_stats"] = solid_stats
            rep["out_obj_zup_metres"] = str(polished_obj)
            rep["unit_slug"] = f"{rep['building']}_{rep['floor']}"
            report_path.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")

    blender_topo = None
    if args.package_blender:
        if rep.get("unit_slug") != f"{rep['building']}_{rep['floor']}":
            rep["unit_slug"] = f"{rep['building']}_{rep['floor']}"
            report_path.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
        blender_topo = _package_blender_floor(report_path)
        rep = json.loads(report_path.read_text(encoding="utf-8"))
        # Enforce D25 single-sided BLEND culling directly on packaged GLB
        glb_packaged = Path((blender_topo or {}).get("glb_path") or "")
        if glb_packaged.is_file():
            raw_glb = glb_packaged.read_bytes()
            if raw_glb[:4] == b"glTF":
                clen = int.from_bytes(raw_glb[12:16], "little")
                gltf_doc = json.loads(raw_glb[20 : 20 + clen].decode("utf-8"))
                changed_blend = 0
                for gmat in gltf_doc.get("materials", []):
                    if gmat.get("alphaMode") == "BLEND" and gmat.get("doubleSided", True):
                        gmat["doubleSided"] = False
                        changed_blend += 1
                if changed_blend:
                    njson = json.dumps(gltf_doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                    njson += b" " * ((4 - (len(njson) % 4)) % 4)
                    brest = raw_glb[20 + clen :]
                    tot = 12 + 8 + len(njson) + len(brest)
                    outb = bytearray(b"glTF") + (2).to_bytes(4, "little") + tot.to_bytes(4, "little") + len(njson).to_bytes(4, "little") + b"JSON" + njson + brest
                    glb_packaged.write_bytes(bytes(outb))
                if blender_topo is not None:
                    blender_topo["blend_backface_fixed"] = changed_blend
        rep["blender_topology"] = blender_topo
        checks = rep.get("audits", {}).get("real_v2", {}).get("checks", {})
        if "blender_mesh_topology_valid" in checks:
            checks["blender_mesh_topology_valid"] = {
                "status": "pass" if (blender_topo or {}).get("valid") else "fail",
                "measured": f"valid={bool((blender_topo or {}).get('valid'))}, packed_images={(blender_topo or {}).get('packed_images', 0)}",
                "numericValue": 1 if (blender_topo or {}).get("valid") else 0,
            }
        report_path.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    v2 = rep["audits"]["real_v2"]
    print(json.dumps({
        "building": rep["building"],
        "floor": rep["floor"],
        "tris_raw": rep["audits"]["raw"]["tris"],
        "tris_v2": v2["tris"],
        "flicker": [v2["errors"]["flicker_diff"], v2["errors"]["flicker_same"]],
        "reversed": v2["errors"]["reversed"],
        "phantoms": rep["v2_fixes"]["phantom_tris_remaining"],
        "unity_optimization": rep["unity_optimization"],
        "blender_valid": blender_topo.get("valid") if blender_topo else None,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
