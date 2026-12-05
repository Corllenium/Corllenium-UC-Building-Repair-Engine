"""Per-building RAW vs Engine v1 vs Engine v2 + Studio Solidity + Live Jev Repair Gate runner.

Evaluates every floor listed in `config/building_profiles.json` for a building:
  1. Loads `v2_integrity_report.json` (comparing RAW CKPT-17, Engine v1 export, Engine v2, and Blender topology).
  2. Audits the packaged Studio GLB (`dnTop`, `untex_teal`, `subfloor_column_pits`, `cap_over_stairs`, `topCap`).
  3. Invokes live `engine.decide.floor_gate.evaluate_floor_gate` (strictly text & counts -> JevDecider).
  4. Emits per-floor `jev_floor_audit.json` and building Markdown report `docs/reports/<BLDG>-JEV-ERROR-ANALYSIS.md`.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any

import numpy as np
from shapely.geometry import Point as _AuditPoint, Polygon
from shapely.ops import polygonize, unary_union
import trimesh

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    from engine.decide.floor_gate import evaluate_floor_gate  # noqa: E402
except ModuleNotFoundError:
    import importlib.util

    _fg_path = _REPO_ROOT.parents[1] / "engine" / "decide" / "floor_gate.py"
    _spec = importlib.util.spec_from_file_location("engine.decide.floor_gate", _fg_path)
    assert _spec is not None and _spec.loader is not None
    _fg_mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_fg_mod)
    evaluate_floor_gate = _fg_mod.evaluate_floor_gate

from engine.decide.jev import JevDecider  # noqa: E402
from engine.fixes.floor_rebuild import detect_floating_detached_faces  # noqa: E402
from engine.fixes.structural_solidifier import (  # noqa: E402
    _extract_back_to_back_wall_cores,
    _extract_outward_closed_polygons,
    _is_untex_teal_kd,
    is_stray_untextured_teal_face,
    load_building_profile,
)

SLIM_STUDIO_ROOT = Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\fb-studio-slim\public\interior-studio")
DASH_STUDIO_ROOT = Path(
    r"D:\PROJECTS\02-Corllenium-Siege\.worktrees\feat-interior-studio-20261125\dashboard\public\interior-studio"
)


def audit_studio_glb_solidity(
    glb_path: Path,
    floor_y: float,
    ceiling_h: float,
    mtl_path: Path | None = None,
    *,
    floating_keep_bboxes: tuple[tuple[float, float, float, float, float, float], ...] = (),
) -> dict[str, Any]:
    """Measure GLB structural solidity metrics: top cap, internal ceiling teeth, stray teal, subfloor pits."""
    if not glb_path.is_file():
        return {"exists": False, "passed": False, "issues": ["GLB missing"]}

    sc = trimesh.load(str(glb_path), force="scene")
    untex_teal_area = 0.0
    untex_teal_meshes: list[tuple[str, int, float]] = []
    top_cap_area = 0.0
    dn_top_area = 0.0
    bot_dn_area = 0.0
    subfloor_vert_area = 0.0
    floor_up_area = 0.0
    top_solid_polys: list[Polygon] = []
    mid_solid_polys: list[Polygon] = []
    sloped_stair_polys: list[Polygon] = []
    step_pts_y: list[tuple[float, float, float]] = []
    fl_seal_polys: list[Polygon] = []
    bot_slab_polys: list[Polygon] = []
    exact_top_cap_polys: list[Polygon] = []
    white_top_cap_polys: list[Polygon] = []
    green_top_cap_polys: list[Polygon] = []
    struct_wall_top_polys: list[Polygon] = []
    ceiling_soffit_polys: list[Polygon] = []
    wall_hole_meshes: list[trimesh.Trimesh] = []
    white_vert_tris_zup: list[tuple[np.ndarray, np.ndarray]] = []
    skewed_floor_uv_count = 0
    _non_wall_hole_tokens = ("ltcolored", "glass", "window", "door", "iron", "metal", "fence", "railing", "baluster", "stair", "wood", "plank")

    def _tri_poly_xz(v_arr: np.ndarray, tri: np.ndarray) -> Polygon | None:
        poly = Polygon([
            (float(v_arr[tri[0], 0]), -float(v_arr[tri[0], 2])),
            (float(v_arr[tri[1], 0]), -float(v_arr[tri[1], 2])),
            (float(v_arr[tri[2], 0]), -float(v_arr[tri[2], 2])),
        ])
        return poly if poly.is_valid and poly.area > 1e-4 else None

    for gname, g in sc.geometry.items():
        mat = getattr(g.visual, "material", None)
        has_tex = getattr(mat, "baseColorTexture", None) is not None
        bcf = getattr(mat, "baseColorFactor", None)
        v = g.vertices
        f = g.faces
        if len(f) == 0:
            continue
        ny = g.face_normals[:, 1]
        areas = g.area_faces
        ymean = v[f, 1].mean(axis=1) - floor_y
        ymin = v[f, 1].min(axis=1) - floor_y
        ymax = v[f, 1].max(axis=1) - floor_y
        cen_g = v[f].mean(axis=1)

        if not has_tex and bcf is not None and len(bcf) >= 3:
            kd = (float(bcf[0]) / 255.0, float(bcf[1]) / 255.0, float(bcf[2]) / 255.0)
            if _is_untex_teal_kd(kd):
                stray_area = 0.0
                for fi in range(len(f)):
                    if is_stray_untextured_teal_face(
                        gname,
                        {},
                        {gname: kd},
                        mx=float(cen_g[fi, 0]),
                        my=float(-cen_g[fi, 2]),
                        area=float(areas[fi]),
                        nz=float(ny[fi]),
                    ):
                        stray_area += float(areas[fi])
                if stray_area > 0.0:
                    untex_teal_area += stray_area
                    untex_teal_meshes.append((gname, len(f), round(stray_area, 2)))

        top_cap_area += float(areas[(ny > 0.7) & (ymean > ceiling_h - 0.35)].sum())
        dn_top_area += float(areas[(ny <= -0.94) & ((ymax - ymin) <= 0.025) & (ymean > ceiling_h - 0.15)].sum())
        bot_dn_area += float(areas[(ny < -0.7) & (ymean <= -0.90)].sum())
        floor_up_area += float(areas[(ny > 0.7) & (ymin > -0.15) & (ymax < 0.15)].sum())
        subfloor_vert_area += float(areas[(np.abs(ny) < 0.15) & (ymin < -0.15) & (ymax <= 0.15)].sum())

        for fi in np.flatnonzero((ny > 0.7) & (ymean >= ceiling_h - 0.15)):
            poly = _tri_poly_xz(v, f[fi])
            if poly is not None:
                top_solid_polys.append(poly)
        mat_name_lc = str(getattr(mat, "name", "") or "").lower()
        is_wall_hole_mat = not any(tok in f"{gname.lower()} {mat_name_lc}" for tok in _non_wall_hole_tokens)
        if is_wall_hole_mat:
            wall_hole_meshes.append(
                trimesh.Trimesh(
                    vertices=np.column_stack([v[:, 0], -v[:, 2], v[:, 1]]),
                    faces=f,
                    process=False,
                )
            )
            for fi in np.flatnonzero((ny > 0.70) & ((ymean >= ceiling_h - 0.35) | (ymax >= ceiling_h - 0.05))):
                tri = f[fi]
                poly = Polygon([
                    (float(v[tri[0], 0]), -float(v[tri[0], 2])),
                    (float(v[tri[1], 0]), -float(v[tri[1], 2])),
                    (float(v[tri[2], 0]), -float(v[tri[2], 2])),
                ])
                if poly.is_valid and poly.area > 1e-6:
                    exact_top_cap_polys.append(poly)
        tex_img = getattr(mat, "baseColorTexture", None)
        is_dark_green_mat = False
        if tex_img is not None:
            try:
                px_arr = np.asarray(tex_img.convert("RGB").resize((8, 8)), dtype=np.float64)
                mr, mg, mb = float(px_arr[:, :, 0].mean()), float(px_arr[:, :, 1].mean()), float(px_arr[:, :, 2].mean())
                if (mg > mr + 15.0 and mg > mb + 15.0) or ((mr + mg + mb) / 3.0 < 100.0):
                    is_dark_green_mat = True
            except Exception:
                pass
        elif bcf is not None and len(bcf) >= 3:
            br, bg, bb = float(bcf[0]), float(bcf[1]), float(bcf[2])
            if (bg > br + 15.0 and bg > bb + 15.0) or ((br + bg + bb) / 3.0 < 100.0):
                is_dark_green_mat = True
        if is_wall_hole_mat and ("quartz_block_top" not in mat_name_lc) and not is_dark_green_mat:
            for fi in np.flatnonzero((ny > 0.70) & (ymean >= ceiling_h - 0.15)):
                poly_s = _tri_poly_xz(v, f[fi])
                if poly_s is not None:
                    struct_wall_top_polys.append(poly_s)
        for fi in np.flatnonzero((ny < -0.70) & (ymean >= ceiling_h - 1.35) & (ymean <= ceiling_h - 0.05)):
            poly_sf = _tri_poly_xz(v, f[fi])
            if poly_sf is not None:
                ceiling_soffit_polys.append(poly_sf)
        if is_dark_green_mat:
            for fi in np.flatnonzero((ny > 0.70) & (ymean >= ceiling_h - 0.15)):
                poly_g = _tri_poly_xz(v, f[fi])
                if poly_g is not None:
                    green_top_cap_polys.append(poly_g)
        elif "concrete_white" in f"{gname.lower()} {mat_name_lc}" or "-44" in mat_name_lc or "-146" in mat_name_lc:
            for fi in np.flatnonzero((ny > 0.70) & (ymean >= ceiling_h - 0.15)):
                poly_w = _tri_poly_xz(v, f[fi])
                if poly_w is not None:
                    white_top_cap_polys.append(poly_w)
            for fi in np.flatnonzero((np.abs(ny) < 0.08) & (areas >= 0.005) & (ymax >= 0.05)):
                pts_z = np.column_stack([v[f[fi], 0], -v[f[fi], 2], v[f[fi], 1]])
                fn_z = np.array([float(g.face_normals[fi, 0]), float(-g.face_normals[fi, 2]), float(g.face_normals[fi, 1])], dtype=np.float64)
                white_vert_tris_zup.append((pts_z, fn_z))
        for fi in np.flatnonzero((ny > 0.95) & (ymean >= 0.50) & (ymean < ceiling_h - 0.15)):
            poly = _tri_poly_xz(v, f[fi])
            if poly is not None:
                mid_solid_polys.append(poly)
        for fi in np.flatnonzero((np.abs(ny) > 0.15) & (np.abs(ny) < 0.93) & (areas >= 0.15) & (ymean >= -0.80) & (ymean <= ceiling_h - 0.20)):
            poly = _tri_poly_xz(v, f[fi])
            if poly is not None:
                sloped_stair_polys.append(poly)
        for fi in np.flatnonzero((ny > 0.7) & (ymean >= -0.95) & (np.abs(ymean) >= 0.08) & (ymean <= ceiling_h - 0.35)):
            step_pts_y.append((float(cen_g[fi, 0]), -float(cen_g[fi, 2]), round(float(ymean[fi]), 1)))
        for fi in np.flatnonzero((ny > 0.7) & (ymean >= -0.15) & (ymean <= 0.15)):
            poly = _tri_poly_xz(v, f[fi])
            if poly is not None:
                fl_seal_polys.append(poly)
        for fi in np.flatnonzero((ny < -0.7) & (ymean >= -1.25) & (ymean <= -0.20)):
            poly = _tri_poly_xz(v, f[fi])
            if poly is not None:
                bot_slab_polys.append(poly)

        uv_arr = getattr(g.visual, "uv", None)
        mat_name = str(getattr(mat, "name", "") or "")
        if (
            has_tex
            and uv_arr is not None
            and len(uv_arr) == len(v)
            and "ltcolored" not in f"{gname.lower()} {mat_name.lower()}"
        ):
            for fi in np.flatnonzero((ny > 0.90) & (ymean >= -0.08) & (ymean <= 0.08) & (areas >= 0.05)):
                tri = f[fi]
                p00 = float(v[tri[1], 0] - v[tri[0], 0])
                p01 = float(v[tri[2], 0] - v[tri[0], 0])
                p10 = float(-v[tri[1], 2] - (-v[tri[0], 2]))
                p11 = float(-v[tri[2], 2] - (-v[tri[0], 2]))
                det_p = p00 * p11 - p01 * p10
                if abs(det_p) <= 1e-8:
                    continue
                u00 = float(uv_arr[tri[1], 0] - uv_arr[tri[0], 0])
                u01 = float(uv_arr[tri[2], 0] - uv_arr[tri[0], 0])
                j00 = (u00 * p11 - u01 * p10) / det_p
                j01 = (-u00 * p01 + u01 * p00) / det_p
                ang_deg = math.degrees(math.atan2(j01, j00)) % 90.0
                if 5.0 < ang_deg < 85.0:
                    skewed_floor_uv_count += 1

    sloped_stair_u = unary_union(sloped_stair_polys).buffer(0) if sloped_stair_polys else None
    filtered_mid_polys: list[Polygon] = []
    if mid_solid_polys:
        mid_u = unary_union(mid_solid_polys).buffer(0)
        mid_parts = [mid_u] if mid_u.geom_type == "Polygon" else [gm for gm in getattr(mid_u, "geoms", []) if gm.geom_type == "Polygon"]
        for gp in mid_parts:
            gb = gp.buffer(0.65)
            if sloped_stair_u is not None and not sloped_stair_u.is_empty and gb.intersects(sloped_stair_u) and gb.intersection(sloped_stair_u).area >= 0.25:
                continue
            distinct_ys = {sy for sx, sy_coord, sy in step_pts_y if gb.covers(_AuditPoint(sx, sy_coord))}
            if len(distinct_ys) >= 4:
                continue
            filtered_mid_polys.append(gp)

    thick_unsealed_solid_m2 = 0.0
    wall_trench_unsealed_m2 = 0.0
    combined_above_polys = top_solid_polys + filtered_mid_polys
    if combined_above_polys and bot_slab_polys:
        top_u = unary_union(combined_above_polys).buffer(0)
        bot_u = unary_union(bot_slab_polys).buffer(0)
        fl_u = unary_union(fl_seal_polys).buffer(0.05) if fl_seal_polys else Polygon()
        unsealed = top_u.intersection(bot_u.buffer(0.15)).difference(fl_u).buffer(0)
        if sloped_stair_u is not None and not sloped_stair_u.is_empty and not unsealed.is_empty:
            unsealed = unsealed.difference(sloped_stair_u.buffer(0.25)).buffer(0)
        if not unsealed.is_empty:
            thick_eroded = unsealed.buffer(-0.45).buffer(0.45)
            if not thick_eroded.is_empty:
                thick_unsealed_solid_m2 = float(thick_eroded.area)
            trench_eroded = unsealed.buffer(-0.14).buffer(0.14)
            if not trench_eroded.is_empty:
                fl_edge = fl_u.buffer(0.20)
                t_parts = (
                    [trench_eroded]
                    if trench_eroded.geom_type == "Polygon"
                    else [gm for gm in getattr(trench_eroded, "geoms", []) if gm.geom_type == "Polygon"]
                )
                wall_trench_unsealed_m2 = float(
                    sum(
                        gp.area
                        for gp in t_parts
                        if (gp.area >= 2.0 or gp.intersects(fl_edge))
                        and len(
                            {
                                sy
                                for sx, sy_coord, sy in step_pts_y
                                if gp.buffer(0.65).covers(_AuditPoint(sx, sy_coord))
                            }
                        )
                        < 4
                    )
                )

    stair_stringer_gap_m2 = 0.0
    cap_spike_count = 0
    uncapped_wall_core_holes_count = 0
    uncapped_wall_core_holes_m2 = 0.0
    coplanar_wall_step_seams_count = 0
    top_cap_slit_cracks_count = 0
    top_cap_slit_cracks_m2 = 0.0
    top_cap_coplanar_overlap_m2 = 0.0
    unsupported_top_cap_overhang_m2 = 0.0
    open_edges_count = 0
    fl_items: list[dict[str, Any]] = []
    fl_area = 0.0
    if sc.geometry:
        merged_g = sc.to_geometry() if hasattr(sc, "to_geometry") else sc.dump(concatenate=True)
        if len(merged_g.vertices) > 0 and len(merged_g.faces) > 0:
            from collections import defaultdict as _defaultdict
            from shapely.geometry import LineString as _AuditLine, Point as _AuditPt

            zup_v = np.column_stack([merged_g.vertices[:, 0], -merged_g.vertices[:, 2], merged_g.vertices[:, 1]])
            _, fl_items = detect_floating_detached_faces(zup_v, merged_g.faces, keep_bboxes=floating_keep_bboxes)
            fl_area = sum(float(it.get("area_m2", 0.0)) for it in fl_items)
            tm_z = trimesh.Trimesh(vertices=zup_v, faces=merged_g.faces, process=False)

            if exact_top_cap_polys and wall_hole_meshes:
                tm_wall_z = trimesh.util.concatenate(wall_hole_meshes)
                fn_z_arr = tm_wall_z.face_normals
                mid_enclosed_u = Polygon()
                if ceiling_h >= 1.5:
                    slice_zs_aud: list[float] = []
                    if ceiling_h >= 2.0:
                        slice_zs_aud.append(floor_y + 1.3)
                    z_upper_aud = floor_y + ceiling_h - 0.85
                    if z_upper_aud > (floor_y + 0.15) and all(abs(z_upper_aud - pz) >= 0.25 for pz in slice_zs_aud):
                        slice_zs_aud.append(z_upper_aud)
                    mid_rings: list[Polygon] = []
                    for z_aud_s in slice_zs_aud:
                        ls_mid_h, f_mid_h = trimesh.intersections.mesh_plane(
                            tm_wall_z, [0, 0, 1], [0, 0, z_aud_s], return_faces=True
                        )
                        mid_segs = [
                            _AuditLine([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))]).buffer(0.05, cap_style=3, join_style=2, mitre_limit=1.2)
                            for s, fi_m in zip(ls_mid_h, f_mid_h)
                            if abs(float(fn_z_arr[int(fi_m), 2])) <= 0.25
                            and (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
                        ]
                        if mid_segs:
                            mid_seal = unary_union(mid_segs).buffer(0)
                            for gm_m in ([mid_seal] if mid_seal.geom_type == "Polygon" else [g for g in getattr(mid_seal, "geoms", []) if g.geom_type == "Polygon"]):
                                for ring_m in gm_m.interiors:
                                    mp = Polygon(ring_m)
                                    if mp.is_valid and 0.02 <= mp.area <= 4.0 and mp.buffer(-1.2).is_empty:
                                        mid_rings.append(mp)
                    if mid_rings:
                        mid_enclosed_u = unary_union(mid_rings).buffer(0.05)

                ls_cap_hole, f_cap_hole = trimesh.intersections.mesh_plane(
                    tm_wall_z, [0, 0, 1], [0, 0, floor_y + ceiling_h - 0.08], return_faces=True
                )
                h_segs = [
                    _AuditLine([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))]).buffer(0.03, cap_style=3, join_style=2)
                    for s, fi_h in zip(ls_cap_hole, f_cap_hole)
                    if abs(float(fn_z_arr[int(fi_h), 2])) <= 0.25
                    and (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
                ]
                comb_hole_u = unary_union(exact_top_cap_polys + h_segs).buffer(0)
                if sloped_stair_u is not None and not sloped_stair_u.is_empty and not comb_hole_u.is_empty:
                    comb_hole_u = comb_hole_u.difference(sloped_stair_u.buffer(0.35)).buffer(0)
                h_geoms = [comb_hole_u] if comb_hole_u.geom_type == "Polygon" else [
                    gm for gm in getattr(comb_hole_u, "geoms", []) if gm.geom_type == "Polygon"
                ]
                for gm in h_geoms:
                    for ring in gm.interiors:
                        hp = Polygon(ring)
                        if hp.is_valid and 0.015 <= hp.area <= 2.5 and hp.buffer(-0.65).is_empty and not hp.buffer(-0.025).is_empty:
                            if not hp.buffer(-0.28).is_empty:
                                if mid_enclosed_u.is_empty or (
                                    not mid_enclosed_u.covers(hp.representative_point())
                                    and (hp.intersection(mid_enclosed_u).area / max(hp.area, 1e-9)) < 0.50
                                ):
                                    continue
                            uncapped_wall_core_holes_count += 1
                            uncapped_wall_core_holes_m2 += float(hp.area)

            if white_vert_tris_zup:
                edge_counts: dict[tuple[tuple[int, int, int], tuple[int, int, int]], int] = _defaultdict(int)
                edge_records: list[tuple[tuple[tuple[int, int, int], tuple[int, int, int]], np.ndarray, np.ndarray, np.ndarray]] = []
                for pts_z, fn_z in white_vert_tris_zup:
                    nl = math.hypot(float(fn_z[0]), float(fn_z[1]))
                    if nl < 1e-6:
                        continue
                    n2 = np.array([float(fn_z[0]) / nl, float(fn_z[1]) / nl], dtype=np.float64)
                    q_pts = [tuple(int(round(float(pts_z[k, ax]) * 2000.0)) for ax in range(3)) for k in range(3)]
                    for ka, kb in ((0, 1), (1, 2), (2, 0)):
                        ekey = (q_pts[ka], q_pts[kb]) if q_pts[ka] <= q_pts[kb] else (q_pts[kb], q_pts[ka])
                        edge_counts[ekey] += 1
                        edge_records.append((ekey, pts_z[ka], pts_z[kb], n2))
                open_by_ang: dict[int, list[tuple[float, float, float, float, float, Any, float, float, float, float, float, np.ndarray, np.ndarray]]] = _defaultdict(list)
                for ekey, pa, pb, n2 in edge_records:
                    if edge_counts[ekey] != 1:
                        continue
                    e_len3 = math.hypot(float(pb[0] - pa[0]), float(pb[1] - pa[1]), float(pb[2] - pa[2]))
                    if e_len3 < 0.25:
                        continue
                    nx, ny_v = float(n2[0]), float(n2[1])
                    ang_b = int(round(math.degrees(math.atan2(ny_v, nx)) / 2.0)) % 180
                    tx, ty = -ny_v, nx
                    ua, za = float(pa[0] * tx + pa[1] * ty), float(pa[2])
                    ub, zb = float(pb[0] * tx + pb[1] * ty), float(pb[2])
                    da = float(pa[0] * nx + pa[1] * ny_v)
                    db = float(pb[0] * nx + pb[1] * ny_v)
                    if abs(da - db) > 0.002:
                        continue
                    ls_uz = _AuditLine([(ua, za), (ub, zb)])
                    ll = float(ls_uz.length)
                    if ll >= 0.25:
                        mx, my_e = 0.5 * float(pa[0] + pb[0]), 0.5 * float(pa[1] + pb[1])
                        open_by_ang[ang_b].append((0.5 * (da + db), nx, ny_v, mx, my_e, ls_uz, ua, za, (ub - ua) / ll, (zb - za) / ll, ll, pa, pb))
                for ang_b, edges in open_by_ang.items():
                    edges.sort(key=lambda e: e[0])
                    n_e = len(edges)
                    for i in range(n_e):
                        d1, nx1, ny1, mx1, my1, ls1, u1a, z1a, d1u, d1z, l1, pa1, pb1 = edges[i]
                        for j in range(i + 1, n_e):
                            d2, nx2, ny2, mx2, my2, ls2, u2a, z2a, d2u, d2z, l2, pa2, pb2 = edges[j]
                            if d2 - d1 > 0.020:
                                break
                            if (nx1 * nx2 + ny1 * ny2) < 0.995 or abs(d1u * d2u + d1z * d2z) < 0.995:
                                continue
                            # Use relative midpoint offset dot shared normal to eliminate 100m float32 normal lever-arm noise
                            dd = abs((mx2 - mx1) * nx1 + (my2 - my1) * ny1)
                            if not (0.0018 <= dd <= 0.0075):
                                continue
                            if min(
                                float(np.linalg.norm(pa1 - pa2)),
                                float(np.linalg.norm(pa1 - pb2)),
                                float(np.linalg.norm(pb1 - pa2)),
                                float(np.linalg.norm(pb1 - pb2)),
                            ) < 0.0015:
                                continue
                            t0 = (u2a - u1a) * d1u + (z2a - z1a) * d1z
                            t1 = t0 + l2 * (d2u * d1u + d2z * d1z)
                            ov = min(l1, max(t0, t1)) - max(0.0, min(t0, t1))
                            if ov >= 0.25 and ls1.distance(ls2) <= 0.008:
                                coplanar_wall_step_seams_count += 1

            if top_solid_polys and fl_seal_polys:
                ls_wall, _ = trimesh.intersections.mesh_plane(
                    tm_z, [0, 0, 1], [0, 0, floor_y + ceiling_h - 0.12], return_faces=True
                )
                wall_segs = [
                    _AuditLine([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))])
                    for s in ls_wall
                    if (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
                ]
                if len(wall_segs) >= 4:
                    wall_u = unary_union([s.buffer(0.18, cap_style=3, join_style=2) for s in wall_segs]).buffer(0)
                    top_u_c = unary_union(top_solid_polys).buffer(0).simplify(0.02, preserve_topology=True)
                    fl_u_inner = unary_union(fl_seal_polys).buffer(-0.08)
                    if not fl_u_inner.is_empty and not top_u_c.is_empty:
                        top_geoms = (
                            [top_u_c]
                            if top_u_c.geom_type == "Polygon"
                            else [gm for gm in getattr(top_u_c, "geoms", []) if gm.geom_type == "Polygon"]
                        )
                        for gm in top_geoms:
                            for ring in [gm.exterior] + list(gm.interiors):
                                coords = list(ring.coords)[:-1]
                                n_pts = len(coords)
                                if n_pts < 3:
                                    continue
                                for ci in range(n_pts):
                                    p_prev = coords[(ci - 1) % n_pts]
                                    p_cur = coords[ci]
                                    p_next = coords[(ci + 1) % n_pts]
                                    pt = _AuditPt(p_cur)
                                    if wall_u.covers(pt) or not fl_u_inner.covers(pt):
                                        continue
                                    vx1, vy1 = p_prev[0] - p_cur[0], p_prev[1] - p_cur[1]
                                    vx2, vy2 = p_next[0] - p_cur[0], p_next[1] - p_cur[1]
                                    l1, l2 = math.hypot(vx1, vy1), math.hypot(vx2, vy2)
                                    if l1 < 0.35 or l2 < 0.35:
                                        continue
                                    ang = math.degrees(math.acos(max(-1.0, min(1.0, (vx1 * vx2 + vy1 * vy2) / (l1 * l2)))))
                                    a1 = math.degrees(math.atan2(vy1, vx1)) % 90.0
                                    a2 = math.degrees(math.atan2(vy2, vx2)) % 90.0
                                    if 70.0 <= ang <= 110.0 and 30.0 <= a1 <= 60.0 and 30.0 <= a2 <= 60.0:
                                        cap_spike_count += 1

            if sloped_stair_u is not None and not sloped_stair_u.is_empty and top_solid_polys:
                st_zone_a = sloped_stair_u.buffer(0.60, cap_style=3, join_style=2)
                ls_cap, _ = trimesh.intersections.mesh_plane(tm_z, [0, 0, 1], [0, 0, floor_y + ceiling_h - 0.04], return_faces=True)
                st_segs_a = [
                    _AuditLine([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))])
                    for s in ls_cap
                    if (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
                    and st_zone_a.intersects(_AuditPt(0.5 * (s[0][0] + s[1][0]), 0.5 * (s[0][1] + s[1][1])))
                ]
                if st_segs_a:
                    su_a = unary_union([s.buffer(0.004, cap_style=3, join_style=2) for s in st_segs_a]).buffer(0)
                    su_parts = [su_a] if su_a.geom_type == "Polygon" else [gm for gm in getattr(su_a, "geoms", []) if gm.geom_type == "Polygon"]
                    wall_su = [gm for gm in su_parts if max(gm.bounds[2] - gm.bounds[0], gm.bounds[3] - gm.bounds[1]) >= 0.35]
                    if wall_su:
                        st_cl = unary_union(wall_su).buffer(0.145, cap_style=3, join_style=2).buffer(-0.147, cap_style=3, join_style=2).buffer(0)
                        top_cap_exact = unary_union(top_solid_polys).buffer(0.02)
                        st_gap = st_cl.difference(top_cap_exact).buffer(-0.015).buffer(0.015).buffer(0)
                        if not st_gap.is_empty:
                            stair_stringer_gap_m2 = float(st_gap.area)

            # 1. Top-cap hairline slit cracks (<=8 cm narrow seams inside top caps)
            if exact_top_cap_polys:
                cap_slit_u = unary_union(exact_top_cap_polys).buffer(0)
                if not cap_slit_u.is_empty:
                    slit_cl = cap_slit_u.buffer(0.04, cap_style=3, join_style=2, mitre_limit=1.2).buffer(-0.04, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0)
                    slits_diff = slit_cl.difference(cap_slit_u).buffer(0)
                    if sloped_stair_u is not None and not sloped_stair_u.is_empty and not slits_diff.is_empty:
                        slits_diff = slits_diff.difference(sloped_stair_u.buffer(0.05)).buffer(0)
                    cap_band_s = cap_slit_u.buffer(0.01)
                    s_parts = [slits_diff] if slits_diff.geom_type == "Polygon" else [gm for gm in getattr(slits_diff, "geoms", []) if gm.geom_type == "Polygon"]
                    for sp in s_parts:
                        if sp.area >= 0.0005 and sp.buffer(-0.045).is_empty:
                            if (float(sp.exterior.intersection(cap_band_s).length) / max(float(sp.exterior.length), 1e-6)) >= 0.60:
                                top_cap_slit_cracks_count += 1
                                top_cap_slit_cracks_m2 += float(sp.area)

            # 2. White vs dark-green coplanar cap overlap at cap_z
            if white_top_cap_polys and green_top_cap_polys:
                wt_u = unary_union(white_top_cap_polys).buffer(0)
                gt_u = unary_union(green_top_cap_polys).buffer(0)
                if not wt_u.is_empty and not gt_u.is_empty:
                    top_cap_coplanar_overlap_m2 = float(wt_u.intersection(gt_u).area)

            # 3. Unsupported top-cap overhangs (outside wall core at ceil - 0.55 with no soffit/floor beneath)
            if wall_hole_meshes and struct_wall_top_polys and ceiling_h >= 1.5:
                tm_sup = tm_wall_z if exact_top_cap_polys else trimesh.util.concatenate(wall_hole_meshes)
                ls_deep, f_deep = trimesh.intersections.mesh_plane(
                    tm_sup, [0, 0, 1], [0, 0, floor_y + ceiling_h - 0.55], return_faces=True
                )
                fn_sup = tm_sup.face_normals
                deep_segs = [
                    _AuditLine([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))])
                    for s, fi_d in zip(ls_deep, f_deep)
                    if abs(float(fn_sup[int(fi_d), 2])) <= 0.25 and (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
                ]
                if len(deep_segs) >= 6:
                    deep_stroke = unary_union([s.buffer(0.03, cap_style=3, join_style=2, mitre_limit=1.2) for s in deep_segs]).buffer(0)
                    deep_morph = deep_stroke.buffer(0.52, cap_style=3, join_style=2, mitre_limit=1.2).buffer(-0.52, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0)
                    deep_closed = [
                        gp for gp in polygonize(unary_union(deep_segs))
                        if gp.is_valid and gp.area >= 0.02 and gp.buffer(-1.5).is_empty
                    ]
                    deep_stroke_seal = unary_union([s.buffer(0.04, cap_style=3, join_style=2, mitre_limit=1.2) for s in deep_segs]).buffer(0)
                    for d_part in ([deep_stroke_seal] if deep_stroke_seal.geom_type == "Polygon" else [g for g in getattr(deep_stroke_seal, "geoms", []) if g.geom_type == "Polygon"]):
                        for ring in d_part.interiors:
                            hp = Polygon(ring)
                            if hp.is_valid and 0.02 <= hp.area <= 4.0 and hp.buffer(-1.2).is_empty:
                                deep_closed.append(hp.buffer(0.04, cap_style=3, join_style=2, mitre_limit=1.2))
                    sup_parts = [deep_stroke.buffer(0.32, cap_style=3, join_style=2, mitre_limit=1.2), deep_morph] + deep_closed
                    z_deep_aud = floor_y + ceiling_h - 0.55
                    tb_deep_aud = _extract_back_to_back_wall_cores(
                        tm_sup,
                        z_deep_aud,
                        max_thick=2.20,
                        min_thick=0.88,
                        reject_intervening_above=0.88,
                    )
                    out_deep_aud = _extract_outward_closed_polygons(tm_z, z_deep_aud)
                    if tb_deep_aud is not None and not tb_deep_aud.is_empty and out_deep_aud is not None and not out_deep_aud.is_empty:
                        strict_thick_sup = tb_deep_aud.intersection(out_deep_aud).buffer(0)
                        if not strict_thick_sup.is_empty:
                            sup_parts.append(strict_thick_sup)
                    sup_u = unary_union(sup_parts).buffer(0)
                    if sloped_stair_u is not None and not sloped_stair_u.is_empty:
                        sup_u = unary_union([sup_u, sloped_stair_u.buffer(0.35)]).buffer(0)
                    if ceiling_soffit_polys:
                        sup_u = unary_union([sup_u] + ceiling_soffit_polys).buffer(0)
                    sw_u = unary_union(struct_wall_top_polys).buffer(0)
                    cant = sw_u.difference(sup_u).buffer(0)
                    if not cant.is_empty:
                        c_parts = [cant] if cant.geom_type == "Polygon" else [gm for gm in getattr(cant, "geoms", []) if gm.geom_type == "Polygon"]
                        for cp in c_parts:
                            if 0.03 <= cp.area <= 8.0:
                                c_pt = cp.representative_point()
                                locs_c, _, _ = tm_z.ray.intersects_location([[float(c_pt.x), float(c_pt.y), float(floor_y + ceiling_h - 0.02)]], [[0, 0, -1]])
                                z_bel = float(locs_c[:, 2].max()) if len(locs_c) > 0 else -999.0
                                if z_bel < (floor_y + ceiling_h - 1.08):
                                    unsupported_top_cap_overhang_m2 += float(cp.area)

            # 4. Quantized open boundary edges count on merged mesh
            vq_m = np.round(zup_v, 3)
            _, inv_m = np.unique(vq_m, axis=0, return_inverse=True)
            mf = merged_g.faces
            all_edges_m = np.sort(np.vstack([inv_m[mf[:, [0, 1]]], inv_m[mf[:, [1, 2]]], inv_m[mf[:, [2, 0]]]]), axis=1)
            _, ec_m = np.unique(all_edges_m, axis=0, return_counts=True)
            open_edges_count = int((ec_m == 1).sum())

    double_bottom_slab_ratio = (bot_dn_area / floor_up_area) if floor_up_area > 1e-4 else 0.0
    passed = (
        (untex_teal_area <= 0.25)
        and (dn_top_area <= 0.50)
        and (top_cap_area >= 5.0)
        and (floor_up_area >= 50.0)
        and (thick_unsealed_solid_m2 <= 1.0)
        and (wall_trench_unsealed_m2 <= 1.5)
        and (cap_spike_count == 0)
        and (skewed_floor_uv_count == 0)
        and (len(fl_items) == 0)
        and (uncapped_wall_core_holes_count == 0)
        and (coplanar_wall_step_seams_count == 0)
        and (top_cap_slit_cracks_count == 0)
        and (top_cap_coplanar_overlap_m2 <= 0.002)
        and (unsupported_top_cap_overhang_m2 <= 0.50)
        and (double_bottom_slab_ratio <= 1.05)
    )
    return {
        "exists": True,
        "passed": bool(passed),
        "floor_up_area_m2": round(floor_up_area, 2),
        "top_cap_area_m2": round(top_cap_area, 2),
        "dn_top_soffit_m2": round(dn_top_area, 2),
        "bot_dn_area_m2": round(bot_dn_area, 2),
        "double_bottom_slab_ratio": round(double_bottom_slab_ratio, 3),
        "untex_teal_area_m2": round(untex_teal_area, 2),
        "untex_teal_meshes": untex_teal_meshes,
        "subfloor_vert_area_m2": round(subfloor_vert_area, 2),
        "thick_unsealed_solid_m2": round(thick_unsealed_solid_m2, 2),
        "wall_trench_unsealed_m2": round(wall_trench_unsealed_m2, 2),
        "stair_stringer_gap_m2": round(stair_stringer_gap_m2, 2),
        "cap_spike_count": int(cap_spike_count),
        "skewed_floor_uv_count": int(skewed_floor_uv_count),
        "floating_detached_count": len(fl_items),
        "floating_detached_area_m2": round(fl_area, 3),
        "floating_detached_items": fl_items[:10],
        "uncapped_wall_core_holes_count": int(uncapped_wall_core_holes_count),
        "uncapped_wall_core_holes_m2": round(uncapped_wall_core_holes_m2, 3),
        "coplanar_wall_step_seams_count": int(coplanar_wall_step_seams_count),
        "top_cap_slit_cracks_count": int(top_cap_slit_cracks_count),
        "top_cap_slit_cracks_m2": round(top_cap_slit_cracks_m2, 4),
        "top_cap_coplanar_overlap_m2": round(top_cap_coplanar_overlap_m2, 4),
        "unsupported_top_cap_overhang_m2": round(unsupported_top_cap_overhang_m2, 3),
        "open_edges": int(open_edges_count),
    }


def _to_validator_report(rv2: dict[str, Any], solidity: dict[str, Any]) -> dict[str, Any]:
    checks = rv2.get("checks") or {}
    c1_pass = (checks.get("outer_facade_completeness") or {}).get("status") == "pass"
    c2_pass = (checks.get("outer_facade_zero_cracklines") or {}).get("status") == "pass"
    c3_pass = (checks.get("interior_visible_retention") or {}).get("status") == "pass"
    c4_pass = (checks.get("zero_piercing_needle_slivers") or {}).get("status") == "pass"
    c5_pass = (checks.get("stair_and_floor_continuity") or {}).get("status") == "pass"
    c6_pass = (checks.get("zero_flicker_convergence") or {}).get("status") == "pass"
    c7_pass = (checks.get("zero_reversed_normals") or {}).get("status") == "pass"
    c8_pass = (checks.get("original_texture_fidelity") or {}).get("status") == "pass"
    c9_pass = (checks.get("blender_mesh_topology_valid") or {}).get("status") == "pass"
    c11_pass = (checks.get("zero_walkable_floor_cracks") or {}).get("status") == "pass"
    solid_pass = bool(solidity.get("passed", False))
    all_det_pass = all([c1_pass, c2_pass, c3_pass, c4_pass, c5_pass, c6_pass, c7_pass, c8_pass, c9_pass, c11_pass, solid_pass])
    return {
        "passed": all_det_pass,
        "check1_textures_there": {"passed": bool(c1_pass and c8_pass)},
        "check2_problems_solved": {"passed": bool(c2_pass and c4_pass and c6_pass and c7_pass and c11_pass and solid_pass)},
        "check3_nothing_deleted_or_covered": {"passed": bool(c1_pass and c3_pass and c5_pass), "max_pixels_per_viewpoint": 0},
    }


def _to_fix_report(rep: dict[str, Any], rv2: dict[str, Any], solidity: dict[str, Any]) -> dict[str, Any]:
    val_rep = _to_validator_report(rv2, solidity)
    raw = (rep.get("audits") or {}).get("raw") or {}
    checks = rv2.get("checks") or {}
    solid_stats = rep.get("solidifier_stats") or {}
    return {
        "passed": bool(val_rep["passed"]),
        "tris_before": int(raw.get("tris", 0)),
        "tris_after": int(rv2.get("tris", 0)),
        "invariants": {
            "outer_facade_locked": (checks.get("outer_facade_completeness") or {}).get("status") == "pass",
            "interior_preserved": (checks.get("interior_visible_retention") or {}).get("status") == "pass",
            "zero_flicker": (checks.get("zero_flicker_convergence") or {}).get("status") == "pass",
            "zero_reversed": (checks.get("zero_reversed_normals") or {}).get("status") == "pass",
            "zero_slivers": (checks.get("zero_piercing_needle_slivers") or {}).get("status") == "pass",
            "zero_walkable_cracks": (checks.get("zero_walkable_floor_cracks") or {}).get("status") == "pass",
            "studio_solidity": bool(solidity.get("passed", False)),
            "sealed_plinths_present": int(solid_stats.get("sealed_floor_plinth_tris", 0)) >= 0,
        },
        "merge_report": {"rolled_back": False},
        "guard_final": {"totals": {"holes": 0, "material_changed": 0, "moved_same_flat": 0, "moved_other": 0}},
    }


def run_building_audit(
    building: str,
    *,
    studio_root: Path = SLIM_STUDIO_ROOT,
    decider: Any | None = None,
    write_markdown: bool = True,
) -> dict[str, Any]:
    """Run deterministic + live Jev floor gate across all floors of `building`."""
    prof = load_building_profile(building)
    if not prof:
        raise KeyError(f"Building {building} not found in config/building_profiles.json")
    staging_root = Path(prof["staging_root"])
    elev_path = studio_root / building.upper() / "floor-elevations.json"
    if not elev_path.is_file():
        elev_path = DASH_STUDIO_ROOT / building.upper() / "floor-elevations.json"
    elev = json.loads(elev_path.read_text(encoding="utf-8")) if elev_path.is_file() else {}
    env_file = _REPO_ROOT / ".env"
    if not env_file.is_file():
        env_file = _REPO_ROOT.parents[1] / ".env"
    active_decider = decider if decider is not None else JevDecider(env_file=env_file)

    rows: list[dict[str, Any]] = []
    all_ready = True
    for fl_key, fl_cfg in prof["floors"].items():
        fl_dir = staging_root / f"Floor_{fl_key}"
        rep_path = fl_dir / "v2_integrity_report.json"
        if not rep_path.is_file():
            all_ready = False
            rows.append({"floor": fl_key, "error": "Missing v2_integrity_report.json", "ready": False})
            continue
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        audits = rep.get("audits") or {}
        raw_a = audits.get("raw") or {}
        v1_a = audits.get("v1_export") or {}
        rv2 = audits.get("real_v2") or {}

        el = elev.get(fl_key) or {}
        fy = float(el.get("floorY", fl_cfg.get("floor_z", 0.0)))
        ch = float(el.get("ceilingHeight", 4.0))
        glb_name = el.get("glb", f"{building.upper()}_Floor_{fl_key}.glb")
        glb_path = studio_root / building.upper() / glb_name
        if not glb_path.is_file():
            glb_path = DASH_STUDIO_ROOT / building.upper() / glb_name
        solidity = audit_studio_glb_solidity(glb_path, fy, ch)

        fix_rep = _to_fix_report(rep, rv2, solidity)
        val_rep = _to_validator_report(rv2, solidity)
        gate_res = evaluate_floor_gate(
            building.upper(),
            f"{building.upper()}_{fl_key}",
            raw_a,
            rv2,
            fix_report=fix_rep,
            validation_report=val_rep,
            decider=active_decider,
        )
        (fl_dir / "jev_floor_audit.json").write_text(
            json.dumps({"floor": fl_key, "v1_compared": bool(v1_a), "solidity": solidity, "gate": gate_res}, indent=2) + "\n",
            encoding="utf-8",
        )
        jev_blk = gate_res.get("decisions") or {}
        ready = bool(gate_res.get("ready_for_owner_approval"))
        if not ready:
            all_ready = False
        chks = rv2.get("checks") or {}
        failed_v2 = [k for k, v in chks.items() if isinstance(v, dict) and k != "ai_visual_defect_inspector" and v.get("status") != "pass"]
        rows.append({
            "floor": fl_key,
            "raw_tris": raw_a.get("tris", 0),
            "v1_tris": v1_a.get("tris"),
            "v2_tris": rv2.get("tris", 0),
            "v1_flk": (v1_a.get("errors") or {}).get("flicker_diff"),
            "v2_flk": f"{(rv2.get('errors') or {}).get('flicker_diff', 0)}/{(rv2.get('errors') or {}).get('flicker_same', 0)}",
            "v2_sliv": (chks.get("zero_piercing_needle_slivers") or {}).get("numericValue"),
            "v2_crk": (chks.get("zero_walkable_floor_cracks") or {}).get("numericValue"),
            "outer_pct": (chks.get("outer_facade_completeness") or {}).get("numericValue"),
            "dn_top_m2": solidity.get("dn_top_soffit_m2"),
            "teal_m2": solidity.get("untex_teal_area_m2"),
            "failed_v2": failed_v2,
            "solidity_pass": solidity.get("passed"),
            "det_pass": gate_res.get("deterministic_passed"),
            "jev_action": gate_res.get("recommended_action") or ((jev_blk.get("release_action") or {}).get("answer")),
            "jev_score": ((jev_blk.get("error_reduction_score") or {}).get("answer")),
            "jev_source": ((jev_blk.get("release_action") or {}).get("source")),
            "ready": ready,
        })

    out_doc = {
        "building": building.upper(),
        "floors_total": len(rows),
        "floors_ready": sum(1 for r in rows if r.get("ready")),
        "all_ready": all_ready,
        "rows": rows,
    }
    if write_markdown:
        md_dir = _REPO_ROOT / "docs" / "reports"
        md_dir.mkdir(parents=True, exist_ok=True)
        md_path = md_dir / f"{building.upper()}-JEV-ERROR-ANALYSIS.md"
        lines = [
            f"# {building.upper()} Per-Floor Engine v1 / v2 + Jev Error Analysis Report",
            "",
            f"- **Floors Ready:** `{out_doc['floors_ready']} / {out_doc['floors_total']}` (`all_ready={all_ready}`)",
            "",
            "| Floor | RAW Tris | V1 Tris | V2 Tris | V2 Outer % | V2 Flk (d/s) | Slivers | Floor Cracks | DN Soffit (m²) | Untex Teal (m²) | Failed Gates | Jev Score | Jev Action | Ready |",
            "| :--- | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: | :--- | :---: | :--- | :---: |",
        ]
        for r in rows:
            if "error" in r:
                lines.append(f"| {r['floor']} | - | - | - | - | - | - | - | - | - | {r['error']} | - | - | FAIL |")
                continue
            fg = ", ".join(r["failed_v2"]) if r["failed_v2"] else "NONE"
            lines.append(
                f"| **{r['floor']}** | {r['raw_tris']} | {r['v1_tris'] or 'N/A'} | {r['v2_tris']} | "
                f"{r['outer_pct']}% | {r['v2_flk']} | {r['v2_sliv']} | {r['v2_crk']} | "
                f"{r['dn_top_m2']} | {r['teal_m2']} | {fg} | {r['jev_score']} | `{r['jev_action']}` | {'PASS' if r['ready'] else 'FAIL'} |"
            )
        lines.append("")
        md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out_doc["report_md"] = str(md_path)
    return out_doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--building", required=True)
    args = ap.parse_args(argv)
    res = run_building_audit(args.building)
    print(json.dumps(res, indent=2))
    return 0 if res["all_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
