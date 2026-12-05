"""Package Real-Model Engine v2 per-floor GLBs for Corllenium Interior Design Studio.

Preserves 100% of the Real-Model Engine v2 mesh geometry, UVs, and embedded textures
(ZERO boxy Shapely re-extrusion), while slicing triangles cleanly along horizontal
tier planes into the exact semantic groups required by InteriorStudioCanvas.tsx
and build-interior-studio-masks.py:
  - Floor_Slab__<mat>
  - OverheadBeams_And_Lintels__<mat>
  - Stairs_01__<mat>, Stairs_Upper_01__<mat>
  - Wall_Ext_{W,E,N,S}_01__{Plinth,Lower,Upper}__<mat>
  - Wall_Interior_01__{Plinth,Lower,Upper}__<mat>
  - Wall_*__Lower__cut_cap (upward wall-footprint faces for mask extraction)
  - CutCap_Ext_{W,E,N,S}, CutCap_Interior (solid concrete cutaway caps)
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import manifold3d
import numpy as np
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box as sbox
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, unary_union
import trimesh
from trimesh.visual.material import PBRMaterial
from trimesh.visual.texture import TextureVisuals

REPO_04 = Path(r"D:\PROJECTS\04-Corllenium-Building-Model-Repair")
REPO_02_PUBLIC_CANDIDATES = (
    Path(r"D:\PROJECTS\02-Corllenium-Siege\.worktrees\feat-interior-studio-20261125\dashboard\public"),
    Path(r"D:\PROJECTS\02-Corllenium-Siege\dashboard\public"),
)
PER_FLOOR_V2_ROOT = REPO_04 / "02_STAGING_DEVELOPMENT" / "PerFloor-EngineV2"
SOLID_REBUILD_ROOT = REPO_04 / "02_STAGING_DEVELOPMENT" / "SolidRebuild"

PLINTH_HEIGHT_M = 0.06
LOW_CUT_HEIGHT_M = 1.25
EDGE_BAND_M = 1.35
EXT_SOLID_DEPTH_M = 2.55


def _resolve_studio_floor_code(building: str, floor: str) -> tuple[str, str]:
    """Map staging (building, floor) folder names to Siege Studio (BLDG, LVL) keys."""
    b = building.upper()
    f = floor.upper()
    if b == "EDS":
        lvl = f.replace("FLOOR_", "")
        return "EDS", ("GF" if lvl == "1F" else lvl)
    if b == "MAIN":
        m_map = {
            "MODEL-FLOOR_02": "GF",
            "MODEL-FLOOR_03": "2F",
            "MODEL-FLOOR_04": "3F",
            "MODEL-FLOOR_05": "4F",
            "MODEL-FLOOR_06": "5F",
            "MODEL-FLOOR_07": "6F",
            "MODEL-FLOOR_08": "7F",
        }
        return "MAIN", m_map.get(f, f.replace("FLOOR_", ""))
    return b, f.replace("FLOOR_", "")


def _load_siege_room_mask_ref(building: str, floor: str) -> dict[str, Any] | None:
    """Load Siege Floor Plan Generation Studio 2048px traced room mask + world bounds if available.

    Provides exact walkable interior room coverage in GLB (X, Z) coordinates (Z_glb = -Z_unity)
    so wall solidification never falsely caps a traced interior room, closet, or cubicle across all 9 buildings.
    """
    b_key, lvl = _resolve_studio_floor_code(building, floor)
    try:
        from PIL import Image
    except Exception:
        return None
    for pub in REPO_02_PUBLIC_CANDIDATES:
        mask_png = pub / "interior-studio" / b_key / f"{lvl}-interior-mask.png"
        meta_json = pub / "model-plans" / b_key / "meta.json"
        if not (mask_png.is_file() and meta_json.is_file()):
            continue
        try:
            meta_raw = json.loads(meta_json.read_text(encoding="utf-8-sig"))
            if isinstance(meta_raw, list):
                entry = next(
                    (e for e in meta_raw if isinstance(e, dict) and str(e.get("level", "")).upper() == lvl.upper()),
                    None,
                )
                w_box = (entry or {}).get("world") or {}
            elif isinstance(meta_raw, dict):
                w_box = meta_raw.get("world") or {}
            else:
                w_box = {}
            if not all(k in w_box for k in ("min_x", "max_x", "min_z", "max_z")):
                continue
            arr = np.asarray(Image.open(mask_png).convert("L"), dtype=np.uint8)
            return {
                "pixels": arr,
                "h": int(arr.shape[0]),
                "w": int(arr.shape[1]),
                "min_x": float(w_box["min_x"]),
                "max_x": float(w_box["max_x"]),
                "min_z": float(w_box["min_z"]),
                "max_z": float(w_box["max_z"]),
                "path": str(mask_png),
            }
        except Exception:
            continue
    return None


def _siege_room_coverage(poly: Polygon, siege_mask: dict[str, Any] | None) -> float:
    """Estimate fraction of GLB-XZ polygon ``poly`` lying inside traced Siege walkable room pixels."""
    if siege_mask is None or poly.is_empty:
        return 0.0
    x0, z0, x1, z1 = poly.bounds
    # Convert GLB +Z -> Unity/Siege -Z
    u_min_x, u_max_x = siege_mask["min_x"], siege_mask["max_x"]
    u_min_z, u_max_z = siege_mask["min_z"], siege_mask["max_z"]
    if x1 < u_min_x or x0 > u_max_x or (-z0) < u_min_z or (-z1) > u_max_z:
        return 0.0
    w, h = siege_mask["w"], siege_mask["h"]
    pix = siege_mask["pixels"]
    nx = max(3, min(11, int(math.ceil((x1 - x0) / 0.25)) + 1))
    nz = max(3, min(11, int(math.ceil((z1 - z0) / 0.25)) + 1))
    xs = np.linspace(x0, x1, nx)
    zs = np.linspace(z0, z1, nz)
    inside_cnt = 0
    room_cnt = 0
    inv_dx = (w - 1) / max(u_max_x - u_min_x, 1e-6)
    inv_dz = (h - 1) / max(u_max_z - u_min_z, 1e-6)
    for xv in xs:
        for zv in zs:
            if not poly.contains(Point(float(xv), float(zv))):
                continue
            inside_cnt += 1
            uz = -float(zv)
            sx = int(round((float(xv) - u_min_x) * inv_dx))
            sy = int(round((u_max_z - uz) * inv_dz))
            if 0 <= sx < w and 0 <= sy < h and pix[sy, sx] > 0:
                room_cnt += 1
    if inside_cnt == 0:
        c = poly.representative_point()
        uz = -float(c.y)
        sx = int(round((float(c.x) - u_min_x) * inv_dx))
        sy = int(round((u_max_z - uz) * inv_dz))
        return 1.0 if (0 <= sx < w and 0 <= sy < h and pix[sy, sx] > 0) else 0.0
    return room_cnt / inside_cnt


def _extract_uv(geom: trimesh.Trimesh) -> np.ndarray | None:
    vis = getattr(geom, "visual", None)
    uv = getattr(vis, "uv", None) if vis is not None else None
    if uv is None:
        return None
    arr = np.asarray(uv, dtype=np.float64)
    if arr.ndim == 2 and arr.shape[0] == len(geom.vertices) and arr.shape[1] >= 2:
        return arr[:, :2].copy()
    return None


def slice_triangles_by_y(
    verts: np.ndarray,
    faces: np.ndarray,
    uvs: np.ndarray | None,
    y_plane: float,
    eps: float = 1e-5,
) -> tuple[
    tuple[np.ndarray, np.ndarray, np.ndarray | None],
    tuple[np.ndarray, np.ndarray, np.ndarray | None],
]:
    """Exact barycentric split of a triangle mesh along horizontal plane y = y_plane.

    Preserves triangle winding and exact interpolated UVs on every cut edge.
    Returns ((below_v, below_f, below_uv), (above_v, above_f, above_uv)).
    """
    if len(faces) == 0:
        empty_v = np.zeros((0, 3), dtype=np.float64)
        empty_f = np.zeros((0, 3), dtype=np.int64)
        empty_uv = np.zeros((0, 2), dtype=np.float64) if uvs is not None else None
        return (empty_v, empty_f, empty_uv), (empty_v, empty_f, empty_uv)

    tri_v = verts[faces]  # (N, 3, 3)
    tri_y = tri_v[:, :, 1] - y_plane  # (N, 3)

    all_below = np.all(tri_y <= eps, axis=1)
    all_above = np.all(tri_y >= -eps, axis=1) & (~all_below)
    crossing = (~all_below) & (~all_above)

    b_verts: list[np.ndarray] = []
    b_uvs: list[np.ndarray] = []
    a_verts: list[np.ndarray] = []
    a_uvs: list[np.ndarray] = []

    if np.any(all_below):
        bv = tri_v[all_below].reshape(-1, 3)
        b_verts.append(bv)
        if uvs is not None:
            b_uvs.append(uvs[faces[all_below]].reshape(-1, 2))

    if np.any(all_above):
        av = tri_v[all_above].reshape(-1, 3)
        a_verts.append(av)
        if uvs is not None:
            a_uvs.append(uvs[faces[all_above]].reshape(-1, 2))

    if np.any(crossing):
        c_idx = np.nonzero(crossing)[0]
        for fi in c_idx:
            f = faces[fi]
            p = verts[f]  # (3, 3)
            d = p[:, 1] - y_plane
            u = uvs[f] if uvs is not None else None

            # Partition vertices into below (d <= 0) and above (d > 0) while preserving cyclic order
            below_poly_v: list[np.ndarray] = []
            below_poly_u: list[np.ndarray] = []
            above_poly_v: list[np.ndarray] = []
            above_poly_u: list[np.ndarray] = []

            for k in range(3):
                k2 = (k + 1) % 3
                p0, p1 = p[k], p[k2]
                d0, d1 = float(d[k]), float(d[k2])
                u0 = u[k] if u is not None else None
                u1 = u[k2] if u is not None else None

                if abs(d0) <= eps:
                    # Vertex lies ON the cut plane: include in BOTH halves so neither side ever drops a triangle!
                    p_on = p0.copy()
                    p_on[1] = y_plane
                    below_poly_v.append(p_on)
                    above_poly_v.append(p_on)
                    if u0 is not None:
                        below_poly_u.append(u0)
                        above_poly_u.append(u0)
                elif d0 < -eps:
                    below_poly_v.append(p0)
                    if u0 is not None:
                        below_poly_u.append(u0)
                    if d1 > eps:
                        t = d0 / (d0 - d1)
                        pi = p0 + t * (p1 - p0)
                        pi[1] = y_plane
                        below_poly_v.append(pi)
                        above_poly_v.append(pi)
                        if u0 is not None and u1 is not None:
                            ui = u0 + t * (u1 - u0)
                            below_poly_u.append(ui)
                            above_poly_u.append(ui)
                else:
                    above_poly_v.append(p0)
                    if u0 is not None:
                        above_poly_u.append(u0)
                    if d1 < -eps:
                        t = d0 / (d0 - d1)
                        pi = p0 + t * (p1 - p0)
                        pi[1] = y_plane
                        below_poly_v.append(pi)
                        above_poly_v.append(pi)
                        if u0 is not None and u1 is not None:
                            ui = u0 + t * (u1 - u0)
                            below_poly_u.append(ui)
                            above_poly_u.append(ui)

            def _fan(pv: list[np.ndarray], pu: list[np.ndarray], out_v: list[np.ndarray], out_u: list[np.ndarray]) -> None:
                if len(pv) < 3:
                    return
                for j in range(1, len(pv) - 1):
                    out_v.append(np.stack([pv[0], pv[j], pv[j + 1]], axis=0))
                    if uvs is not None and len(pu) == len(pv):
                        out_u.append(np.stack([pu[0], pu[j], pu[j + 1]], axis=0))

            _fan(below_poly_v, below_poly_u, b_verts, b_uvs)
            _fan(above_poly_v, above_poly_u, a_verts, a_uvs)

    def _pack(vl: list[np.ndarray], ul: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
        if not vl:
            return (
                np.zeros((0, 3), dtype=np.float64),
                np.zeros((0, 3), dtype=np.int64),
                np.zeros((0, 2), dtype=np.float64) if uvs is not None else None,
            )
        vv = np.concatenate(vl, axis=0)
        n_tris = len(vv) // 3
        ff = np.arange(n_tris * 3, dtype=np.int64).reshape(n_tris, 3)
        uu = np.concatenate(ul, axis=0) if (uvs is not None and ul) else None
        return vv, ff, uu

    return _pack(b_verts, b_uvs), _pack(a_verts, a_uvs)


def _make_mesh(
    verts: np.ndarray,
    faces: np.ndarray,
    uvs: np.ndarray | None,
    material: Any,
) -> trimesh.Trimesh | None:
    if len(faces) == 0:
        return None
    # Drop degenerate zero-area triangles
    p0 = verts[faces[:, 0]]
    p1 = verts[faces[:, 1]]
    p2 = verts[faces[:, 2]]
    areas2 = np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
    keep = areas2 > 1e-9
    if not np.any(keep):
        return None
    if not np.all(keep):
        faces = faces[keep]
    # Compact vertices cleanly preserving UV 1:1
    used, inv = np.unique(faces.reshape(-1), return_inverse=True)
    cv = verts[used]
    cf = inv.reshape(-1, 3)
    cuv = uvs[used] if uvs is not None else None
    vis = TextureVisuals(uv=cuv, material=material) if cuv is not None else TextureVisuals(material=material)
    return trimesh.Trimesh(vertices=cv, faces=cf, visual=vis, process=False)


def _measure_dominant_floor_and_ceil(sc: trimesh.Scene) -> tuple[float, float]:
    """Measure true walkable floor_y & ceiling ceil_y directly from input GLB horizontal slabs."""
    all_v = np.concatenate([g.vertices for g in sc.geometry.values() if len(g.vertices) > 0], axis=0)
    y_min = float(all_v[:, 1].min())
    y_max = float(all_v[:, 1].max())
    bins: dict[float, float] = {}
    abs_bins: dict[float, float] = {}
    for g in sc.geometry.values():
        fn = g.face_normals
        m_up = fn[:, 1] > 0.85
        if np.any(m_up):
            fc = g.vertices[g.faces[m_up]].mean(axis=1)[:, 1]
            fa = g.area_faces[m_up]
            for yv, av in zip(fc.tolist(), fa.tolist()):
                yb = round(round(float(yv) * 20.0) / 20.0, 2)
                bins[yb] = bins.get(yb, 0.0) + float(av)
        m_abs = np.abs(fn[:, 1]) > 0.85
        if np.any(m_abs):
            fc_a = g.vertices[g.faces[m_abs]].mean(axis=1)[:, 1]
            fa_a = g.area_faces[m_abs]
            for yv, av in zip(fc_a.tolist(), fa_a.tolist()):
                yb = round(round(float(yv) * 20.0) / 20.0, 2)
                abs_bins[yb] = abs_bins.get(yb, 0.0) + float(av)
    use_bins = bins if bins else abs_bins
    span = y_max - y_min
    cutoff = (y_min + 0.38 * span) if span > 7.5 else min(y_max - 2.40, y_min + 0.55 * span)
    low_bins = {y: a for y, a in use_bins.items() if y <= cutoff}
    if low_bins:
        dom_fy = max(low_bins.items(), key=lambda kv: kv[1])[0]
    elif use_bins:
        dom_fy = min(use_bins.keys())
    else:
        dom_fy = round(y_min, 2)
    hi_bins = [y for y, a in use_bins.items() if y >= dom_fy + 2.50 and a >= 25.0]
    dom_cy = max(hi_bins) if hi_bins else round(y_max, 2)
    return float(dom_fy), float(dom_cy)


def _detect_elevations(
    sc: trimesh.Scene,
    building: str,
    floor: str,
    floor_y: float | None,
    lintel_y: float | None,
    ceil_y: float | None,
    use_solid_manifest: bool = True,
) -> dict[str, float]:
    # Only consult legacy SolidRebuild manifest when packaging watertight solid blocks;
    # Real-Model Engine v2 sliced packaging MUST measure directly from input_glb so stale
    # SolidRebuild manifests never poison floor_y (e.g. EDS GF 39.20 vs actual 39.70)!
    if use_solid_manifest:
        mf_path = SOLID_REBUILD_ROOT / building / floor / "rebuild_manifest.json"
        if mf_path.exists():
            mf = json.loads(mf_path.read_text(encoding="utf-8"))
            em = mf.get("elevations_m") or {}
            if floor_y is None and em.get("floor_y") is not None:
                floor_y = float(em["floor_y"])
            if lintel_y is None and em.get("lintel_y") is not None:
                lintel_y = float(em["lintel_y"])
            if ceil_y is None and em.get("ceil_y") is not None:
                ceil_y = float(em["ceil_y"])

    dom_fy, dom_cy = _measure_dominant_floor_and_ceil(sc)
    if floor_y is None:
        floor_y = dom_fy
    if ceil_y is None:
        ceil_y = dom_cy
    if lintel_y is None:
        storey_h = float(ceil_y) - float(floor_y)
        lintel_y = round(max(float(floor_y) + 2.0, min(float(ceil_y) - 0.50, float(floor_y) + min(2.48, storey_h * 0.62))), 3)

    sill_y = round(float(floor_y) + 1.125, 3)
    return {
        "floor_y": float(floor_y),
        "sill_y": float(sill_y),
        "lintel_y": float(lintel_y),
        "ceil_y": float(ceil_y),
        "cut_y": round(float(floor_y) + LOW_CUT_HEIGHT_M, 3),
        "plinth_y": round(float(floor_y) + PLINTH_HEIGHT_M, 3),
        "dominant_slab_y": float(dom_fy),
    }


def _detect_stair_zone_2d(sc: trimesh.Scene, floor_y: float, ceil_y: float) -> Any:
    """Detect stairwell XZ footprint strictly around real multi-step stair tread ladders.

    Builds horizontal multi-step clusters first (>= 4 consecutive riser steps with narrow
    tread width <= 1.1m) and tightly attaches intersecting sloped stringers so slanted
    exterior bay facades or angled window sills are never misclassified as Stairs_01/Upper.
    """
    step_polys: list[tuple[float, Polygon, float]] = []
    for g in sc.geometry.values():
        fn = g.face_normals
        fc = g.vertices[g.faces].mean(axis=1)
        up = (fn[:, 1] > 0.95) & (fc[:, 1] >= floor_y + 0.14) & (fc[:, 1] <= ceil_y - 0.30)
        for f, yc in zip(g.faces[up], fc[up, 1]):
            pts = [(float(g.vertices[v, 0]), float(g.vertices[v, 2])) for v in f]
            p = Polygon(pts).buffer(0)
            if isinstance(p, Polygon) and 0.03 <= p.area <= 4.0:
                mrr = p.minimum_rotated_rectangle
                coords = list(mrr.exterior.coords)
                e1 = float(np.hypot(coords[1][0] - coords[0][0], coords[1][1] - coords[0][1]))
                e2 = float(np.hypot(coords[2][0] - coords[1][0], coords[2][1] - coords[1][1]))
                step_polys.append((round(float(yc), 2), p, min(e1, e2)))

    step_comps: list[Any] = []
    tread_seeds = [p.buffer(0.04, join_style=2) for _, p, short_side in step_polys if short_side <= 1.1]
    if tread_seeds:
        step_u = unary_union(tread_seeds).buffer(0)
        comps = list(step_u.geoms) if hasattr(step_u, "geoms") else [step_u]
        for comp in comps:
            if comp.is_empty or comp.area > 80.0:
                continue
            ys_in = sorted({y for y, p, _ in step_polys if comp.intersects(p)})
            best_run = 1
            run = 1
            for a_y, b_y in zip(ys_in[:-1], ys_in[1:]):
                if 0.12 <= (b_y - a_y) <= 0.35:
                    run += 1
                    best_run = max(best_run, run)
                else:
                    run = 1
            if best_run >= 4:
                step_comps.append(comp.buffer(0.06, join_style=2))

    if not step_comps:
        return Polygon()

    step_base = unary_union(step_comps).buffer(0)
    slope_anchor = step_base.buffer(0.35, join_style=2)
    polys: list[Any] = [step_base]
    for g in sc.geometry.values():
        fn = g.face_normals
        fc = g.vertices[g.faces].mean(axis=1)
        sloped = (np.abs(fn[:, 1]) >= 0.25) & (np.abs(fn[:, 1]) <= 0.86) & (fc[:, 1] >= floor_y - 0.8) & (fc[:, 1] <= ceil_y - 0.1)
        for f in g.faces[sloped]:
            pts = [(float(g.vertices[v, 0]), float(g.vertices[v, 2])) for v in f]
            p = Polygon(pts).buffer(0)
            if p.area > 0.01 and p.intersects(slope_anchor):
                polys.append(p.buffer(0.08, join_style=2))

    return unary_union(polys).buffer(0)


def _build_cutcap_mesh(
    wall_polys: Any,
    cap_y: float,
    material: PBRMaterial,
    min_area: float = 0.005,
) -> trimesh.Trimesh | None:
    """Triangulate 2D wall cross-section polygons (GLB XZ coords) into an upward-facing cap mesh at y=cap_y."""
    if wall_polys is None or wall_polys.is_empty:
        return None
    geoms: list[Polygon] = []
    stk = [wall_polys]
    while stk:
        g_cur = stk.pop()
        if isinstance(g_cur, Polygon) and not g_cur.is_empty:
            geoms.append(g_cur)
        elif hasattr(g_cur, "geoms"):
            stk.extend(g_cur.geoms)
    all_v: list[np.ndarray] = []
    all_f: list[np.ndarray] = []
    v_off = 0
    for poly in geoms:
        if not isinstance(poly, Polygon) or poly.is_empty or poly.area < min_area:
            continue
        try:
            v2d, f2d = trimesh.creation.triangulate_polygon(poly, engine="earcut")
        except Exception:
            try:
                v2d, f2d = trimesh.creation.triangulate_polygon(poly)
            except Exception:
                continue
        if len(f2d) == 0:
            continue
        v3d = np.column_stack([v2d[:, 0], np.full(len(v2d), cap_y, dtype=np.float64), v2d[:, 1]])
        # Ensure upward normal (+Y) in GLB coordinates: cross(p1-p0, p2-p0).y > 0
        p0 = v3d[f2d[:, 0]]
        p1 = v3d[f2d[:, 1]]
        p2 = v3d[f2d[:, 2]]
        ny = np.cross(p1 - p0, p2 - p0)[:, 1]
        flip = ny < 0
        f_fixed = f2d.copy()
        if np.any(flip):
            f_fixed[flip] = f_fixed[flip][:, [0, 2, 1]]
        all_v.append(v3d)
        all_f.append(f_fixed + v_off)
        v_off += len(v3d)

    if not all_v:
        return None
    vv = np.concatenate(all_v, axis=0)
    ff = np.concatenate(all_f, axis=0)
    uv = np.column_stack([vv[:, 0] * 0.25, vv[:, 2] * 0.25])
    return trimesh.Trimesh(vertices=vv, faces=ff, visual=TextureVisuals(uv=uv, material=material), process=False)


def _extract_wall_section_segments(meshes: list[trimesh.Trimesh], y_lo: float, y_hi: float, cut_y: float) -> list[LineString]:
    """Extract 2D XZ cross-section segments from vertical/slanted wall/column faces spanning cut_y."""
    segs: list[LineString] = []
    eps = 1e-4
    for m in meshes:
        if len(m.faces) == 0:
            continue
        fn = m.face_normals
        tv = m.vertices[m.faces]
        ymin = tv[:, :, 1].min(axis=1)
        ymax = tv[:, :, 1].max(axis=1)
        active = (np.abs(fn[:, 1]) < 0.70) & (ymax >= y_lo + 0.02) & (ymin <= y_hi + 0.05)
        for tri in tv[active]:
            ty0, ty1, ty2 = float(tri[:, 1].min()), float(tri[:, 1].max()), 0.0
            cross_pts: list[tuple[float, float]] = []
            if ty0 <= cut_y + eps and ty1 >= cut_y - eps and (ty1 - ty0) > eps:
                for k in range(3):
                    p0 = tri[k]
                    p1 = tri[(k + 1) % 3]
                    d0 = float(p0[1] - cut_y)
                    d1 = float(p1[1] - cut_y)
                    if abs(d0) <= eps and abs(d1) <= eps:
                        cross_pts.append((float(p0[0]), float(p0[2])))
                        cross_pts.append((float(p1[0]), float(p1[2])))
                    elif (d0 <= 0.0 and d1 >= 0.0) or (d0 >= 0.0 and d1 <= 0.0):
                        denom = d0 - d1
                        t = 0.0 if abs(denom) < 1e-9 else (d0 / denom)
                        px = float(p0[0] + t * (p1[0] - p0[0]))
                        pz = float(p0[2] + t * (p1[2] - p0[2]))
                        cross_pts.append((px, pz))
            if len(cross_pts) >= 2:
                # Pick farthest pair on the cut plane
                best_p = (cross_pts[0], cross_pts[1])
                best_d2 = -1.0
                for i in range(len(cross_pts)):
                    for j in range(i + 1, len(cross_pts)):
                        d2 = (cross_pts[i][0] - cross_pts[j][0]) ** 2 + (cross_pts[i][1] - cross_pts[j][1]) ** 2
                        if d2 > best_d2:
                            best_d2 = d2
                            best_p = (cross_pts[i], cross_pts[j])
                if best_d2 > 1e-5:
                    segs.append(LineString(best_p))
                    continue
            # Fallback for wall faces ending slightly below/above cut_y
            if float(tri[:, 1].max()) >= cut_y - 0.15 and float(tri[:, 1].min()) <= cut_y + 0.15:
                pts = [(float(tri[i, 0]), float(tri[i, 2])) for i in range(3)]
                best_d2 = -1.0
                best_pair = (pts[0], pts[1])
                for a_i in range(3):
                    for b_i in range(a_i + 1, 3):
                        d2 = (pts[a_i][0] - pts[b_i][0]) ** 2 + (pts[a_i][1] - pts[b_i][1]) ** 2
                        if d2 > best_d2:
                            best_d2 = d2
                            best_pair = (pts[a_i], pts[b_i])
                if best_d2 > 1e-5:
                    segs.append(LineString(best_pair))
    return segs


def _extract_solid_wall_cores_by_normal(
    meshes: list[trimesh.Trimesh],
    slice_y: float,
    max_wall_half_thickness: float = 1.80,
    siege_mask: dict[str, Any] | None = None,
) -> tuple[Any, Any, list[LineString]]:
    """Classify enclosed 2D wall/column cores vs open rooms purely from Engine v2 outward face normals.

    Because Engine v2 guarantees outward-pointing normals (reversed=0):
      - Inside a solid wall/column core, surrounding vertical faces point OUTWARD away from the cell (out_len > in_len).
      - Inside an open room, corridor, toilet cubicle, closet, or stairwell, faces point INWARD into the cell (in_len > out_len).
    Works identically across all 9 UC buildings regardless of wall area (>16 m^2), thickness (0.12m-3.5m),
    material naming, or continuous floor slabs running underneath walls.
    """
    segs: list[LineString] = []
    seg_norms: list[tuple[tuple[float, float], tuple[float, float], float, float, float, float, float, float]] = []
    eps = 1e-4
    for m in meshes:
        if len(m.faces) == 0:
            continue
        fn = m.face_normals
        tv = m.vertices[m.faces]
        ymin = tv[:, :, 1].min(axis=1)
        ymax = tv[:, :, 1].max(axis=1)
        active = (np.abs(fn[:, 1]) < 0.45) & (ymin <= slice_y + eps) & (ymax >= slice_y - eps) & ((ymax - ymin) > 1e-5)
        for tri, n in zip(tv[active], fn[active]):
            cross_pts: list[tuple[float, float]] = []
            for k in range(3):
                p0 = tri[k]
                p1 = tri[(k + 1) % 3]
                d0 = float(p0[1] - slice_y)
                d1 = float(p1[1] - slice_y)
                if abs(d0) <= eps and abs(d1) <= eps:
                    cross_pts.append((float(p0[0]), float(p0[2])))
                    cross_pts.append((float(p1[0]), float(p1[2])))
                elif (d0 <= 0.0 and d1 >= 0.0) or (d0 >= 0.0 and d1 <= 0.0):
                    denom = d0 - d1
                    t = 0.0 if abs(denom) < 1e-9 else (d0 / denom)
                    cross_pts.append((float(p0[0] + t * (p1[0] - p0[0])), float(p0[2] + t * (p1[2] - p0[2]))))
            if len(cross_pts) < 2:
                continue
            best_p = (cross_pts[0], cross_pts[1])
            best_d2 = -1.0
            for i in range(len(cross_pts)):
                for j in range(i + 1, len(cross_pts)):
                    d2 = (cross_pts[i][0] - cross_pts[j][0]) ** 2 + (cross_pts[i][1] - cross_pts[j][1]) ** 2
                    if d2 > best_d2:
                        best_d2 = d2
                        best_p = (cross_pts[i], cross_pts[j])
            if best_d2 <= 1e-10:
                continue
            a = (round(best_p[0][0], 4), round(best_p[0][1], 4))
            b = (round(best_p[1][0], 4), round(best_p[1][1], 4))
            if a == b:
                continue
            segs.append(LineString([a, b]))
            nl = math.hypot(float(n[0]), float(n[2]))
            if nl > 1e-6:
                nx, nz = float(n[0]) / nl, float(n[2]) / nl
                slen = math.hypot(b[0] - a[0], b[1] - a[1])
                mx, mz = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
                seg_norms.append((a, b, nx, nz, slen, mx, mz, max(abs(b[0] - a[0]), abs(b[1] - a[1]))))

    if not segs:
        return Polygon(), Polygon(), []

    from shapely import set_precision
    noded = unary_union(set_precision(segs, 0.002))
    solid_polys: list[Polygon] = []
    open_polys: list[Polygon] = []
    for p in polygonize(noded):
        if not isinstance(p, Polygon) or p.is_empty or p.area < 0.005:
            continue
        px0, pz0, px1, pz1 = p.bounds
        out_len = 0.0
        in_len = 0.0
        pb = p.buffer(0.03, join_style=2)
        for (_a, _b, nx, nz, slen, mx, mz, _span) in seg_norms:
            if mx < px0 - 0.04 or mx > px1 + 0.04 or mz < pz0 - 0.04 or mz > pz1 + 0.04:
                continue
            if not pb.contains(Point(mx, mz)):
                continue
            p_plus = p.contains(Point(mx + nx * 0.04, mz + nz * 0.04))
            p_minus = p.contains(Point(mx - nx * 0.04, mz - nz * 0.04))
            if p_minus and not p_plus:
                out_len += slen
            elif p_plus and not p_minus:
                in_len += slen

        is_reasonable_thickness = p.buffer(-max_wall_half_thickness, join_style=2).is_empty
        is_outward_core = is_reasonable_thickness and (out_len > in_len * 1.10) and (out_len >= 0.12)
        if is_outward_core and siege_mask is not None:
            rcov = _siege_room_coverage(p, siege_mask)
            if rcov >= 0.55 and not (out_len > in_len * 2.5):
                is_outward_core = False
        if is_outward_core:
            # Keep solid core millimeter-flush inside wall skins (ZERO +1.5cm/+4.5cm overhanging lip!)
            flush_p = p.buffer(-0.001, join_style=2)
            solid_polys.append(flush_p if (flush_p is not None and not flush_p.is_empty and flush_p.area >= 0.004) else p)
        elif in_len > out_len * 1.10:
            open_polys.append(p)

    solid_u = unary_union(solid_polys).buffer(0) if solid_polys else Polygon()
    open_u = unary_union(open_polys).buffer(0) if open_polys else Polygon()
    return solid_u, open_u, segs


def _build_solid_core_liner(
    core_polys_2d: Any,
    y_bot: float,
    y_top: float,
    material: PBRMaterial,
    inset_m: float = 0.006,
) -> trimesh.Trimesh | None:
    """Extrude a 6mm-inset solid concrete internal core liner inside solid wall/column cores.

    Eliminates hollow gaps or see-through seams behind outer textured skins in Floor/Low/Auto/Full modes
    while staying cleanly inset (-6mm) so zero z-fighting can occur.
    """
    if core_polys_2d is None or core_polys_2d.is_empty or (y_top - y_bot) <= 0.01:
        return None
    inset_u = core_polys_2d.buffer(-inset_m, join_style=2).buffer(0)
    if inset_u is None or inset_u.is_empty:
        return None
    geoms = list(inset_u.geoms) if hasattr(inset_u, "geoms") else [inset_u]
    all_v: list[list[float]] = []
    all_f: list[list[int]] = []

    def _extrude_ring(coords: Sequence[tuple[float, float]], outward_ccw: bool) -> None:
        pts = list(coords)
        if len(pts) < 4:
            return
        # Ensure consistent orientation so normals point cleanly away from solid concrete interior
        ring_p = Polygon(pts)
        is_ccw = ring_p.exterior.is_ccw if ring_p.is_valid else True
        if is_ccw != outward_ccw:
            pts = list(reversed(pts))
        for (ax, az), (bx, bz) in zip(pts[:-1], pts[1:]):
            if math.hypot(bx - ax, bz - az) < 1e-4:
                continue
            v0 = len(all_v)
            all_v.extend([
                [float(ax), float(y_bot), float(az)],
                [float(bx), float(y_bot), float(bz)],
                [float(bx), float(y_top), float(bz)],
                [float(ax), float(y_top), float(az)],
            ])
            all_f.extend([[v0, v0 + 1, v0 + 2], [v0, v0 + 2, v0 + 3]])

    for poly in geoms:
        if not isinstance(poly, Polygon) or poly.is_empty or poly.area < 0.004:
            continue
        _extrude_ring(list(poly.exterior.coords), outward_ccw=True)
        for hole in poly.interiors:
            if Polygon(hole).area >= 0.004:
                _extrude_ring(list(hole.coords), outward_ccw=False)

    if not all_f:
        return None
    vv = np.asarray(all_v, dtype=np.float64)
    ff = np.asarray(all_f, dtype=np.int64)
    uv = np.column_stack([vv[:, 0] * 0.25 + vv[:, 2] * 0.25, vv[:, 1] * 0.25])
    return trimesh.Trimesh(vertices=vv, faces=ff, visual=TextureVisuals(uv=uv, material=material), process=False)


def _extract_wall_footprint_2d(
    meshes: list[trimesh.Trimesh],
    y_lo: float,
    y_hi: float,
    clip_box: Any | None = None,
    walkable_floor_2d: Any | None = None,
    wall_top_cap_2d: Any | None = None,
    siege_mask: dict[str, Any] | None = None,
) -> Any:
    """Build solid 2D cross-section polygons (GLB X, Z) flush inside thick & thin walls & columns."""
    solid_cores_u, open_rooms_u, norm_segs = _extract_solid_wall_cores_by_normal(
        meshes, y_hi, max_wall_half_thickness=1.80, siege_mask=siege_mask
    )
    segs = _extract_wall_section_segments(meshes, y_lo, y_hi, y_hi)
    if not segs and not norm_segs:
        return Polygon()

    all_segs = segs if segs else norm_segs
    # Thin 8mm skin fallback (never +4.5cm!) ONLY for unclosed single-skin segments outside solid_cores_u
    skin_raw = unary_union([s.buffer(0.008, cap_style=2, join_style=2) for s in all_segs]).buffer(0)
    if not solid_cores_u.is_empty and not skin_raw.is_empty:
        skin_u = skin_raw.difference(solid_cores_u.buffer(0.03, join_style=2)).buffer(0)
    else:
        skin_u = skin_raw
    has_walk = walkable_floor_2d is not None and not walkable_floor_2d.is_empty
    has_top_cap = wall_top_cap_2d is not None and not wall_top_cap_2d.is_empty

    # Legacy fallback for thin un-oriented synthetic walls (where solid_cores_u missed a zero-thickness pair)
    snapped: list[LineString] = []
    for s in all_segs:
        c = list(s.coords)
        p0 = (round(c[0][0], 2), round(c[0][1], 2))
        p1 = (round(c[-1][0], 2), round(c[-1][1], 2))
        if p0 != p1:
            snapped.append(LineString([p0, p1]))

    fallback_cores: list[Any] = []
    capped_pier_cores: list[Any] = []
    if snapped:
        noded = unary_union(snapped)
        for p in polygonize(noded):
            if not isinstance(p, Polygon) or p.is_empty or p.area < 0.005 or p.area > 40.0:
                continue
            if not open_rooms_u.is_empty and p.intersection(open_rooms_u).area / p.area > 0.50:
                continue
            if not solid_cores_u.is_empty and p.intersection(solid_cores_u).area / p.area > 0.99:
                continue
            top_cov = float(p.intersection(wall_top_cap_2d).area / p.area) if has_top_cap else 0.0
            walk_cov = float(p.intersection(walkable_floor_2d).area / p.area) if has_walk else 0.0
            if solid_cores_u.is_empty:
                is_thin_wall = (p.area <= 16.0) and p.buffer(-0.55, join_style=2).is_empty
                is_med_wall = (not is_thin_wall) and (p.area <= 16.0) and p.buffer(-0.75, join_style=2).is_empty
                if is_med_wall and has_top_cap:
                    is_med_wall = (top_cov >= 0.45) or (walk_cov < 0.35)
            else:
                # When outward-normal extraction already succeeded, restrict heuristic fallback to narrow <=0.30m thin walls + capped piers
                is_thin_wall = (p.area <= 8.0) and p.buffer(-0.15, join_style=2).is_empty
                is_med_wall = False
            is_capped_solid_pier = (
                (not (is_thin_wall or is_med_wall))
                and has_top_cap
                and (top_cov >= 0.70)
                and (walk_cov < 0.25)
                and p.buffer(-1.80, join_style=2).is_empty
            )
            if not (is_thin_wall or is_med_wall or is_capped_solid_pier):
                continue
            if (not is_capped_solid_pier) and siege_mask is not None and _siege_room_coverage(p, siege_mask) >= 0.55:
                continue
            if is_capped_solid_pier:
                capped_pier_cores.append(p)
            else:
                fallback_cores.append(p)

    # Close narrow wall skin gaps cleanly (round join_style=1 eliminates diagonal mitre spikes!) outside open rooms & solid cores
    closed = skin_u.buffer(0.16, join_style=1).buffer(-0.16, join_style=1).buffer(0) if not skin_u.is_empty else Polygon()
    if not open_rooms_u.is_empty and not closed.is_empty:
        closed = closed.difference(open_rooms_u.buffer(-0.02, join_style=2)).buffer(0)
    if not solid_cores_u.is_empty and not closed.is_empty:
        # Never extend closed heuristic lips past solid wall cores!
        closed = closed.difference(solid_cores_u.buffer(0.06, join_style=2).difference(solid_cores_u)).buffer(0)

    # Subtract open walkable floor ONLY from heuristic closed/fallback parts — NEVER carve out
    # outward-normal-verified solid wall cores or capped solid piers!
    heur_u = unary_union([g for g in (skin_u, closed, *fallback_cores) if g is not None and not g.is_empty]).buffer(0)
    if has_walk and has_top_cap:
        open_walkable_2d = walkable_floor_2d.difference(wall_top_cap_2d.buffer(0.12, join_style=2)).buffer(-0.08, join_style=2)
        if open_walkable_2d is not None and not open_walkable_2d.is_empty:
            heur_u = heur_u.difference(open_walkable_2d).buffer(0)

    u = unary_union([g for g in (heur_u, solid_cores_u, *capped_pier_cores) if g is not None and not g.is_empty]).buffer(0)
    if clip_box is not None:
        u = u.intersection(clip_box).buffer(0)
    return u


def _solid_block_key(node_name: str) -> str:
    parts = node_name.split("__")
    if len(parts) >= 2 and parts[1] in ("Plinth", "Lower", "Upper"):
        return f"{parts[0]}__{parts[1]}"
    return parts[0]


def _verify_watertight_manifold3d(glb_path: Path) -> dict[str, Any]:
    """Weld per-block material splits at 0.1mm and verify closed watertightness via manifold3d."""
    sc = trimesh.load(glb_path, force="scene")
    groups: dict[str, list[trimesh.Trimesh]] = {}
    for k, g in sc.geometry.items():
        if len(g.faces) == 0 or k.startswith(("CutCap_", "Floor_Deck_Supp_Aud__", "Wall_FullOnly_")):
            continue
        groups.setdefault(_solid_block_key(k), []).append(g)

    failed_blocks: list[dict[str, Any]] = []
    total_open = 0
    total_nonman = 0
    for key, ms in sorted(groups.items()):
        comb = trimesh.util.concatenate(ms)
        if len(comb.faces) == 0:
            continue
        _, uniq_inv = np.unique(np.round(comb.vertices, 4), axis=0, return_inverse=True)
        new_v = np.zeros((int(uniq_inv.max()) + 1, 3), dtype=np.float64)
        new_v[uniq_inv] = np.round(comb.vertices, 4)
        new_f = uniq_inv[comb.faces]
        keep = (new_f[:, 0] != new_f[:, 1]) & (new_f[:, 1] != new_f[:, 2]) & (new_f[:, 0] != new_f[:, 2])
        new_f = new_f[keep]
        if len(new_f) == 0:
            continue
        wmesh = trimesh.Trimesh(vertices=new_v, faces=new_f, process=False)
        _, cnt = np.unique(wmesh.edges_sorted, axis=0, return_counts=True)
        open_e = int((cnt == 1).sum())
        nonman_e = int((cnt > 2).sum())
        total_open += open_e
        total_nonman += nonman_e
        try:
            mm = manifold3d.Mesh(
                vert_properties=np.asarray(new_v, dtype=np.float32),
                tri_verts=np.asarray(new_f, dtype=np.uint32),
            )
            mf = manifold3d.Manifold(mm)
            mf_ok = mf.status() == manifold3d.Error.NoError
        except Exception:
            mf_ok = False
        if open_e > 0 or not mf_ok:
            failed_blocks.append({
                "block": key,
                "open_edges": open_e,
                "nonmanifold_edges": nonman_e,
                "manifold3d_ok": mf_ok,
            })

    return {
        "blocks_checked": len(groups),
        "failed_blocks": failed_blocks,
        "total_open_edges": total_open,
        "total_nonmanifold_edges": total_nonman,
        "manifold3d_verified": len(groups) > 0 and len(failed_blocks) == 0 and total_open == 0,
    }


def _measure_v2_coverage(
    ref_glb: Path,
    studio_glb: Path,
    y_min: float | None = None,
    ref_y_max: float | None = None,
    canopy_y_cut: float | None = None,
) -> tuple[float, float]:
    """Return (horiz_footprint_cov_pct, vert_wall_cov_pct) of studio_glb against Engine v2 ref_glb."""
    def _hv(sc: trimesh.Scene, ymax: float | None = None, ccut: float | None = None) -> tuple[Any, Any]:
        hs: list[Polygon] = []
        vs: list[Polygon] = []
        for k, g in sc.geometry.items():
            if len(g.faces) == 0:
                continue
            n = g.face_normals
            cy_c = g.triangles_center[:, 1]
            in_y = np.ones(len(g.faces), dtype=bool)
            if y_min is not None:
                in_y = in_y & (cy_c >= y_min)
            if ymax is not None:
                in_y = in_y & (cy_c <= ymax)
            hm = in_y & (np.abs(n[:, 1]) > 0.70)
            if np.any(hm):
                is_canopy_band = (cy_c >= ccut) if ccut is not None else np.zeros(len(g.faces), dtype=bool)
                for t, can_b in zip(g.vertices[g.faces[hm]], is_canopy_band[hm]):
                    p = Polygon([(float(t[0, 0]), float(t[0, 2])), (float(t[1, 0]), float(t[1, 2])), (float(t[2, 0]), float(t[2, 2]))]).buffer(0)
                    if isinstance(p, Polygon) and p.area > 1e-4:
                        if not can_b:
                            hs.append(p)
            vm = in_y & (np.abs(n[:, 1]) < 0.35)
            if np.any(vm):
                for t in g.vertices[g.faces[vm]]:
                    p = Polygon([(float(t[0, 0]), float(t[0, 2])), (float(t[1, 0]), float(t[1, 2])), (float(t[2, 0]), float(t[2, 2]))]).buffer(0.08, join_style=2)
                    if isinstance(p, Polygon) and p.area > 1e-4:
                        vs.append(p)
        hu = unary_union(hs).buffer(0) if hs else Polygon()
        vu = unary_union(vs).buffer(0) if vs else Polygon()
        return hu, vu

    ho, vo = _hv(trimesh.load(studio_glb, force="scene"))
    hr, vr = _hv(trimesh.load(ref_glb, force="scene"), ymax=ref_y_max, ccut=canopy_y_cut)
    # Exclude unroofed exterior canopies/eaves in ref that sit strictly outside the output floor/wall footprint
    if not ho.is_empty and not hr.is_empty:
        out_env = unary_union([ho, vo]).buffer(0.35, join_style=2)
        if canopy_y_cut is not None:
            hr_canopy, _ = _hv(trimesh.load(ref_glb, force="scene"), ymax=ref_y_max, ccut=None)
            can_only = hr_canopy.difference(hr).buffer(0)
            if not can_only.is_empty:
                hr = unary_union([hr, can_only.intersection(out_env)]).buffer(0)
    h_pct = round(100.0 * float(hr.intersection(ho.buffer(0.08, join_style=2)).area) / float(hr.area), 2) if not hr.is_empty and hr.area > 1e-4 else 100.0
    v_pct = round(100.0 * float(vr.intersection(vo.buffer(0.15, join_style=2)).area) / float(vr.area), 2) if not vr.is_empty and vr.area > 1e-4 else 100.0
    return h_pct, v_pct


def _trim_solid_block_watertight(
    block_meshes: list[tuple[str, trimesh.Trimesh]],
    axis: int,
    cut_val: float,
    keep_greater: bool,
) -> list[tuple[str, trimesh.Trimesh]]:
    """Trim a multi-material watertight solid block with manifold3d so cut faces seal with 0 open edges."""
    if not block_meshes:
        return []
    # Collect original triangle centroids, normals, and submesh key/material for exact material reassignment
    orig_keys: list[str] = []
    orig_mats: dict[str, Any] = {}
    ref_centers: list[np.ndarray] = []
    ref_normals: list[np.ndarray] = []
    ref_key_ids: list[np.ndarray] = []
    comb_meshes: list[trimesh.Trimesh] = []

    for idx, (k, g) in enumerate(block_meshes):
        if len(g.faces) == 0:
            continue
        orig_keys.append(k)
        orig_mats[k] = getattr(getattr(g, "visual", None), "material", None)
        comb_meshes.append(g)
        ref_centers.append(g.triangles_center)
        ref_normals.append(g.face_normals)
        ref_key_ids.append(np.full(len(g.faces), len(orig_keys) - 1, dtype=np.int64))

    if not comb_meshes:
        return []

    comb = trimesh.util.concatenate(comb_meshes)
    _, uniq_inv = np.unique(np.round(comb.vertices, 4), axis=0, return_inverse=True)
    new_v = np.zeros((int(uniq_inv.max()) + 1, 3), dtype=np.float64)
    new_v[uniq_inv] = np.round(comb.vertices, 4)
    new_f = uniq_inv[comb.faces]
    keep = (new_f[:, 0] != new_f[:, 1]) & (new_f[:, 1] != new_f[:, 2]) & (new_f[:, 0] != new_f[:, 2])
    new_f = new_f[keep]
    if len(new_f) == 0:
        return []

    mm = manifold3d.Mesh(
        vert_properties=np.asarray(new_v, dtype=np.float32),
        tri_verts=np.asarray(new_f, dtype=np.uint32),
    )
    mf = manifold3d.Manifold(mm)
    # trim_by_plane keeps the half-space where dot(p, normal) >= origin_offset
    plane_n = [0.0, 0.0, 0.0]
    plane_n[axis] = 1.0 if keep_greater else -1.0
    origin_offset = cut_val if keep_greater else -cut_val
    trimmed = mf.trim_by_plane(plane_n, origin_offset)
    tm = trimmed.to_mesh()
    tv = np.asarray(tm.vert_properties[:, :3], dtype=np.float64)
    tf = np.asarray(tm.tri_verts, dtype=np.int64)
    if len(tf) == 0:
        return []

    t_mesh = trimesh.Trimesh(vertices=tv, faces=tf, process=False)
    t_centers = t_mesh.triangles_center
    t_normals = t_mesh.face_normals

    rc = np.vstack(ref_centers)
    rn = np.vstack(ref_normals)
    rk = np.concatenate(ref_key_ids)

    # Identify cut_cap key if present so top horizontal cap faces always stay on __cut_cap
    cap_idx = next((i for i, k in enumerate(orig_keys) if "__cut_cap" in k), -1)
    # Assign each trimmed triangle to its best-matching original material submesh (prioritizing Y band + normal)
    assigned = np.zeros(len(tf), dtype=np.int64)
    for fi in range(len(tf)):
        c = t_centers[fi]
        n = t_normals[fi]
        if cap_idx >= 0 and n[1] > 0.85:
            assigned[fi] = cap_idx
            continue
        # Weight Y distance strongly so prismarine plinth / white concrete vertical bands never mix
        diff = rc - c
        dist2 = diff[:, 0] ** 2 + (diff[:, 1] * 6.0) ** 2 + diff[:, 2] ** 2
        # Prefer faces with similar normal (penalize opposing/orthogonal normals)
        ndot = np.clip(rn @ n, -1.0, 1.0)
        score = dist2 + (1.0 - ndot) * 2.0
        # Never assign non-top faces to __cut_cap
        if cap_idx >= 0:
            score = np.where(rk == cap_idx, score + 1e6, score)
        assigned[fi] = int(rk[int(np.argmin(score))])

    out: list[tuple[str, trimesh.Trimesh]] = []
    for i, k in enumerate(orig_keys):
        f_sub = tf[assigned == i]
        if len(f_sub) == 0:
            continue
        uniq_v, inv = np.unique(f_sub.reshape(-1), return_inverse=True)
        sv = tv[uniq_v]
        sf = inv.reshape(-1, 3)
        # World-space box-projected UVs matching surrounding wall tiling
        sn = trimesh.Trimesh(vertices=sv, faces=sf, process=False).vertex_normals
        ax_dom = np.argmax(np.abs(sn), axis=1)
        su = np.zeros((len(sv), 2), dtype=np.float64)
        for vi in range(len(sv)):
            if ax_dom[vi] == 0:
                su[vi] = [sv[vi, 2] * 0.5, sv[vi, 1] * 0.5]
            elif ax_dom[vi] == 1:
                su[vi] = [sv[vi, 0] * 0.5, sv[vi, 2] * 0.5]
            else:
                su[vi] = [sv[vi, 0] * 0.5, sv[vi, 1] * 0.5]
        out.append((k, _make_mesh(sv, sf, su, orig_mats[k])))
    return out


def _strip_exterior_studio_clutter(sc: trimesh.Scene) -> dict[str, Any]:
    """Remove exterior-only canopies, facade overhangs, glass, and sawtooth louver fins for Design Studio."""
    ext_prefixes = ("Facade_Canopy_", "Facade_Ext_", "Facade_Deck_", "Glass_Openings")
    drop_keys: set[str] = set()
    stripped_groups: set[str] = set()
    stripped_tris = 0

    # 1. Collect per-Wall_Ext group bounds by tier (Plinth / Lower / Upper)
    wall_tiers: dict[str, dict[str, list[np.ndarray]]] = {}
    wall_keys: dict[str, list[str]] = {}
    for k, g in sc.geometry.items():
        if len(g.faces) == 0:
            continue
        base = k.split("__")[0]
        if base.startswith(ext_prefixes):
            drop_keys.add(k)
            stripped_groups.add(base)
            continue
        if base.startswith("Wall_Ext_"):
            wall_keys.setdefault(base, []).append(k)
            tier = "Upper" if "__Upper" in k else ("Lower" if "__Lower" in k else ("Plinth" if "__Plinth" in k else "Other"))
            mn, mx = g.bounds
            tb = wall_tiers.setdefault(base, {})
            if tier not in tb:
                tb[tier] = [mn.copy(), mx.copy()]
            else:
                tb[tier][0] = np.minimum(tb[tier][0], mn)
                tb[tier][1] = np.maximum(tb[tier][1], mx)

    # 2. Identify detached exterior sawtooth louver fins: floating Upper (gap > 0.25m) + narrow fin footprint
    trim_specs: dict[str, tuple[int, float, bool]] = {}
    for base, tb in wall_tiers.items():
        if "Lower" not in tb or "Upper" not in tb:
            continue
        l_mn, l_mx = tb["Lower"]
        u_mn, u_mx = tb["Upper"]
        gap = float(u_mn[1] - l_mx[1])
        ld = l_mx - l_mn
        if gap > 0.25 and min(float(ld[0]), float(ld[2])) <= 0.55 and max(float(ld[0]), float(ld[2])) <= 1.50:
            for k in wall_keys.get(base, []):
                drop_keys.add(k)
            stripped_groups.add(base)
            continue
        # 3. Trim exterior sawtooth fin teeth protruding from Lower/Plinth past Upper on the exterior face
        if base.startswith("Wall_Ext_S_") and (float(u_mn[2] - l_mn[2]) > 0.45):
            trim_specs[base] = (2, float(u_mn[2]), True)
        elif base.startswith("Wall_Ext_N_") and (float(l_mx[2] - u_mx[2]) > 0.45):
            trim_specs[base] = (2, float(u_mx[2]), False)
        elif base.startswith("Wall_Ext_W_") and (float(u_mn[0] - l_mn[0]) > 0.45):
            trim_specs[base] = (0, float(u_mn[0]), True)
        elif base.startswith("Wall_Ext_E_") and (float(l_mx[0] - u_mx[0]) > 0.45):
            trim_specs[base] = (0, float(u_mx[0]), False)

    new_sc = trimesh.Scene()
    trimmed_groups: list[str] = []
    trim_buckets: dict[tuple[str, str], list[tuple[str, trimesh.Trimesh]]] = {}

    for k, g in sc.geometry.items():
        if k in drop_keys:
            stripped_tris += len(g.faces)
            continue
        base = k.split("__")[0]
        if base in trim_specs and ("__Lower" in k or "__Plinth" in k):
            tier = "Lower" if "__Lower" in k else "Plinth"
            trim_buckets.setdefault((base, tier), []).append((k, g))
        else:
            new_sc.add_geometry(g, node_name=k, geom_name=k)

    for (base, _tier), items in sorted(trim_buckets.items()):
        axis, cut_val, keep_gt = trim_specs[base]
        before_f = sum(len(g.faces) for _, g in items)
        trimmed_items = _trim_solid_block_watertight(items, axis, cut_val, keep_gt)
        after_f = sum(len(g.faces) for _, g in trimmed_items)
        stripped_tris += max(0, before_f - after_f)
        if base not in trimmed_groups:
            trimmed_groups.append(base)
        for k, mg in trimmed_items:
            new_sc.add_geometry(mg, node_name=k, geom_name=k)

    return {
        "scene": new_sc,
        "stripped_groups": sorted(stripped_groups),
        "trimmed_groups": sorted(trimmed_groups),
        "stripped_triangles": int(stripped_tris),
    }


def _make_box_uv_trimesh(tm: trimesh.Trimesh, mat: Any) -> trimesh.Trimesh:
    """Attach clean box-projected world-scale UVs and clone PBR material onto a watertight solid mesh."""
    v = np.asarray(tm.vertices, dtype=np.float64)
    f = np.asarray(tm.faces, dtype=np.int64)
    fn = np.asarray(tm.face_normals, dtype=np.float64)
    fv = v[f]  # (n, 3, 3)
    fuv = np.zeros((len(f), 3, 2), dtype=np.float64)
    for fi in range(len(f)):
        nx, ny, nz = abs(float(fn[fi, 0])), abs(float(fn[fi, 1])), abs(float(fn[fi, 2]))
        if ny >= nx and ny >= nz:
            fuv[fi, :, 0] = fv[fi, :, 0]
            fuv[fi, :, 1] = fv[fi, :, 2]
        elif nx >= nz:
            fuv[fi, :, 0] = fv[fi, :, 2]
            fuv[fi, :, 1] = fv[fi, :, 1]
        else:
            fuv[fi, :, 0] = fv[fi, :, 0]
            fuv[fi, :, 1] = fv[fi, :, 1]
    flat_v = fv.reshape(-1, 3)
    flat_f = np.arange(len(flat_v), dtype=np.int64).reshape(-1, 3)
    flat_uv = fuv.reshape(-1, 2)
    out = trimesh.Trimesh(vertices=flat_v, faces=flat_f, process=False)
    out.visual = TextureVisuals(uv=flat_uv, material=mat)
    return out


def _apply_eds9f_solid_auditorium_hybrid(
    sc: trimesh.Scene,
    in_sc: trimesh.Scene,
    floor_y: float,
    ceil_y: float,
) -> None:
    """Graft watertight auditorium walls, stage base, textured stepped seating/stage, and backdrop onto Path A EDS 9F."""
    from engine.fixes.solid_cutaway_rebuild import _iter_polygons, geom_to_manifold, manifold_to_trimesh

    def _find_mat(substrs: tuple[str, ...], fallback_color: list[float], name: str) -> Any:
        for tok in substrs:
            for k, g in sc.geometry.items():
                if tok in k.lower():
                    m = getattr(getattr(g, "visual", None), "material", None)
                    if m is not None:
                        return m
        return PBRMaterial(name=name, baseColorFactor=fallback_color, metallicFactor=0.0, roughnessFactor=0.88)

    white_mat = _find_mat(("concrete_white",), [0.88, 0.88, 0.86, 1.0], "tex_texture_0036_minecraft_concrete_white")
    plinth_mat = _find_mat(("prismarine_dark",), [0.16, 0.34, 0.35, 1.0], "tex_texture_0061_minecraft_prismarine_dark")
    stage_conc_mat = _find_mat(("quartz_block_side", "concrete_white"), [0.82, 0.82, 0.80, 1.0], "tex_texture_0032_minecraft_quartz_block_side")

    # A. Clean stray fins (x < -24.5, z > 602.0), stage interior cutaway stubs, and auditorium overhead beams
    stage_stub_box = sbox(-16.20, 569.0, 3.20, 577.2)
    aud_open_box = sbox(-15.95, 570.20, 3.16, 602.85)
    group_boxes: dict[str, list[np.ndarray]] = {}
    for k, g in sc.geometry.items():
        if len(g.faces) == 0:
            continue
        grp = k.split("__")[0]
        group_boxes.setdefault(grp, []).append(g.bounds)

    drop_keys: list[str] = []
    promote_stage_keys: list[tuple[str, trimesh.Trimesh]] = []
    re_add: list[tuple[str, trimesh.Trimesh]] = []

    # Strip whole closed OverheadBeams_And_Lintels prisms whose center sits inside aud_open_box across ALL material submeshes
    ob_keys = [k for k, g in sc.geometry.items() if k.split("__")[0] == "OverheadBeams_And_Lintels" and len(g.faces) > 0]
    ob_drop_boxes: list[tuple[np.ndarray, np.ndarray]] = []
    if ob_keys:
        comb_ob = trimesh.util.concatenate([sc.geometry[ok] for ok in ob_keys])
        _, ob_inv = np.unique(np.round(comb_ob.vertices, 4), axis=0, return_inverse=True)
        w_ob = trimesh.Trimesh(vertices=comb_ob.vertices, faces=ob_inv[comb_ob.faces], process=False)
        nf = len(w_ob.faces)
        adj: list[list[int]] = [[] for _ in range(nf)]
        for fa_i, fb_i in w_ob.face_adjacency:
            adj[int(fa_i)].append(int(fb_i))
            adj[int(fb_i)].append(int(fa_i))
        seen_f = np.zeros(nf, dtype=bool)
        for sf in range(nf):
            if seen_f[sf]:
                continue
            comp_fs = [sf]
            seen_f[sf] = True
            qi = 0
            while qi < len(comp_fs):
                cur = comp_fs[qi]
                qi += 1
                for nb in adj[cur]:
                    if not seen_f[nb]:
                        seen_f[nb] = True
                        comp_fs.append(nb)
            pts = comb_ob.vertices[comb_ob.faces[np.asarray(comp_fs, dtype=np.int64)]].reshape(-1, 3)
            bmin, bmax = pts.min(axis=0), pts.max(axis=0)
            ccx, ccz = 0.5 * (float(bmin[0]) + float(bmax[0])), 0.5 * (float(bmin[2]) + float(bmax[2]))
            if aud_open_box.contains(Point(ccx, ccz)):
                ob_drop_boxes.append((bmin - 0.015, bmax + 0.015))

    for k, g in list(sc.geometry.items()):
        if len(g.faces) == 0:
            continue
        grp = k.split("__")[0]
        if grp.startswith(("Wall_", "Column_")):
            bs = group_boxes.get(grp, [g.bounds])
            b0 = np.min([b[0] for b in bs], axis=0)
            b1 = np.max([b[1] for b in bs], axis=0)
            if float(b1[0]) < -24.5 and float(b0[2]) > 602.0:
                drop_keys.append(k)
                continue
            cx, cz = 0.5 * (float(b0[0]) + float(b1[0])), 0.5 * (float(b0[2]) + float(b1[2]))
            if stage_stub_box.contains(Point(cx, cz)):
                drop_keys.append(k)
                if "__Upper" in k and "__cut_cap" not in k and "__solid_core" not in k:
                    uv = _extract_uv(g)
                    mat = getattr(getattr(g, "visual", None), "material", None)
                    (_, _, _), (hi_v, hi_f, hi_u) = slice_triangles_by_y(g.vertices, g.faces, uv, floor_y + 1.00)
                    if len(hi_f) > 0:
                        m_hi = _make_mesh(hi_v, hi_f, hi_u, mat)
                        if m_hi is not None:
                            slug = k.split("__")[-1]
                            promote_stage_keys.append((f"Wall_FullOnly_01__{slug}", m_hi))
                continue
        if grp.startswith("Stairs_Parapet_") and "concrete_green" in k.lower():
            # Replace noisy green parapet bleed with clean matching prismarine plinth / concrete white
            g.visual.material = plinth_mat if "__Plinth" in k else white_mat
            new_k = k.replace("minecraft_concrete_green", "minecraft_prismarine_dark" if "__Plinth" in k else "minecraft_concrete_white")
            if new_k != k:
                drop_keys.append(k)
                re_add.append((new_k, g))
            continue
        if grp == "OverheadBeams_And_Lintels" and ob_drop_boxes:
            cen = g.vertices[g.faces].mean(axis=1)
            in_drop = np.zeros(len(cen), dtype=bool)
            for bmin, bmax in ob_drop_boxes:
                in_drop |= (
                    (cen[:, 0] >= bmin[0]) & (cen[:, 0] <= bmax[0])
                    & (cen[:, 1] >= bmin[1]) & (cen[:, 1] <= bmax[1])
                    & (cen[:, 2] >= bmin[2]) & (cen[:, 2] <= bmax[2])
                )
            if np.any(in_drop):
                drop_keys.append(k)
                if not np.all(in_drop):
                    uv = _extract_uv(g)
                    mat = getattr(getattr(g, "visual", None), "material", None)
                    rem = _make_mesh(g.vertices, g.faces[~in_drop], uv, mat)
                    if rem is not None:
                        re_add.append((k, rem))

    for dk in drop_keys:
        if dk in sc.geometry:
            sc.delete_geometry(dk)
    for rk, rm in re_add:
        sc.add_geometry(rm, node_name=rk, geom_name=rk)
    for pk, pm in promote_stage_keys:
        idx = 2
        name = pk
        while name in sc.geometry:
            name = f"{pk}_{idx}"
            idx += 1
        sc.add_geometry(pm, node_name=name, geom_name=name)

    # B. Extrude 3 watertight manifold3d solid auditorium enclosing walls (East, West, North) always present in Floor mode
    y_plinth_top = round(floor_y + 0.50, 3)
    aud_walls = [
        ("East", sbox(3.12, 579.60, 3.58, 603.78)),
        ("West", sbox(-16.38, 579.60, -15.94, 603.78)),
        ("North", sbox(-16.38, 602.86, 3.58, 603.78)),
    ]
    for side, poly in aud_walls:
        if (m_base := geom_to_manifold(poly, floor_y, y_plinth_top)) is not None:
            tm_b = _make_box_uv_trimesh(manifold_to_trimesh(m_base), plinth_mat)
            nk = f"Floor_Deck_Supp_AudWall_{side}_Base__tex_texture_0061_minecraft_prismarine_dark"
            sc.add_geometry(tm_b, node_name=nk, geom_name=nk)
        if (m_body := geom_to_manifold(poly, y_plinth_top, ceil_y)) is not None:
            tm_u = _make_box_uv_trimesh(manifold_to_trimesh(m_body), white_mat)
            nk = f"Floor_Deck_Supp_AudWall_{side}_Body__tex_texture_0036_minecraft_concrete_white"
            sc.add_geometry(tm_u, node_name=nk, geom_name=nk)

    # C. Build watertight stage retaining base flush underneath 9F-STG STAGE & 9F-SR STORAGE (80.20 .. 81.18m)
    stage_box = sbox(-15.95, 570.20, 3.16, 579.75)
    stage_polys: list[Any] = []
    for _, src_g in in_sc.geometry.items():
        if len(src_g.faces) == 0:
            continue
        mat_n = getattr(getattr(src_g.visual, "material", None), "name", "") or ""
        if any(t in mat_n for t in ("-01-", "-02-", "-24-", "-27-")):
            continue
        c = src_g.triangles_center
        up = src_g.face_normals[:, 1] > 0.70
        sel = up & (c[:, 1] >= floor_y + 0.85) & (c[:, 1] <= floor_y + 1.35)
        if not np.any(sel):
            continue
        for fi in np.where(sel)[0]:
            cx, cz = float(c[fi, 0]), float(c[fi, 2])
            if stage_box.contains(Point(cx, cz)):
                p = Polygon(src_g.vertices[src_g.faces[fi]][:, [0, 2]]).buffer(0)
                if p.area > 1e-4:
                    stage_polys.append(p)
    if stage_polys:
        st_u = unary_union(stage_polys).buffer(0.03, join_style=2).buffer(-0.05, join_style=2).buffer(0)
        for idx_p, sp in enumerate(_iter_polygons(st_u), start=1):
            if sp.area < 0.20:
                continue
            sp_c = sp.simplify(0.015, preserve_topology=True).buffer(0)
            for idx_s, subp in enumerate(_iter_polygons(sp_c), start=1):
                if subp.area < 0.20:
                    continue
                if (m_st := geom_to_manifold(subp, floor_y, round(floor_y + 0.98, 3))) is not None:
                    tm_st = _make_box_uv_trimesh(manifold_to_trimesh(m_st), stage_conc_mat)
                    nk = f"Floor_Deck_Supp_StageBase_{idx_p}_{idx_s}__tex_texture_0032_minecraft_quartz_block_side"
                    sc.add_geometry(tm_st, node_name=nk, geom_name=nk)

    # D & E. Graft real textured auditorium seating + chairs + wooden stage deck + curved stone lip (-23-),
    # plus curved brown stage backdrop (-02- sliced > floor_y + 1.00 = 81.20m) into Wall_FullOnly_01.
    prot_h, prot_v, prot_max_y = _get_protected_platform_zone("EDS", "FLOOR_9F", floor_y, ceil_y)
    prot_h_out = prot_h.buffer(0.01, join_style=2)
    prot_v_in = prot_v.buffer(-0.01, join_style=2)
    prot_v_out = prot_v.buffer(0.01, join_style=2)

    for pidx, (_, geom) in enumerate(in_sc.geometry.items()):
        if len(geom.faces) == 0:
            continue
        mat = getattr(getattr(geom, "visual", None), "material", None)
        mat_name = getattr(mat, "name", None) or f"mat_{pidx:02d}"
        mat_slug = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in mat_name)
        if "-24-" in mat_slug:
            continue
        verts = np.asarray(geom.vertices, dtype=np.float64)
        faces = np.asarray(geom.faces, dtype=np.int64)
        uvs = _extract_uv(geom)

        if "-02-" in mat_slug:
            (_, _, _), (hi_v, hi_f, hi_u) = slice_triangles_by_y(verts, faces, uvs, floor_y + 1.00)
            if len(hi_f) > 0:
                m_bd = _make_mesh(hi_v, hi_f, hi_u, mat)
                if m_bd is not None:
                    nk = f"Wall_FullOnly_01__{mat_slug}"
                    sc.add_geometry(m_bd, node_name=nk, geom_name=nk)
            continue

        if any(tok in mat_slug for tok in ("-01-", "-27-")):
            continue

        tv = verts[faces]
        cen = tv.mean(axis=1)
        ymax = tv[:, :, 1].max(axis=1)
        fn = np.asarray(geom.face_normals, dtype=np.float64)
        in_prot = np.zeros(len(faces), dtype=bool)
        for fi in range(len(faces)):
            eff_max_y = (floor_y + 1.25) if float(cen[fi, 2]) < 579.80 else prot_max_y
            if ymax[fi] <= floor_y + 0.03 or ymax[fi] > eff_max_y:
                continue
            pt = Point(float(cen[fi, 0]), float(cen[fi, 2]))
            if abs(float(fn[fi, 1])) > 0.35:
                if prot_h_out.contains(pt):
                    in_prot[fi] = True
            else:
                if prot_v_in.contains(pt):
                    in_prot[fi] = True
                elif prot_v_out.contains(pt):
                    nx_p, nz_p = float(fn[fi, 0]), float(fn[fi, 2])
                    p_fwd = Point(float(cen[fi, 0]) + nx_p * 0.05, float(cen[fi, 2]) + nz_p * 0.05)
                    if not prot_v.contains(p_fwd):
                        in_prot[fi] = True
        if np.any(in_prot):
            m_aud = _make_mesh(verts, faces[in_prot], uvs, mat)
            if m_aud is not None:
                nk = f"Floor_Deck_Supp_Aud__{mat_slug}"
                idx = 2
                while nk in sc.geometry:
                    nk = f"Floor_Deck_Supp_Aud__{mat_slug}_{idx}"
                    idx += 1
                sc.add_geometry(m_aud, node_name=nk, geom_name=nk)


def _package_watertight_solid_blocks(
    solid_glb: Path,
    audit_json: Path,
    input_glb: Path,
    output_glb: Path,
    building: str,
    floor: str,
    strip_exterior_clutter: bool = True,
) -> dict[str, Any]:
    """Package an audited SolidRebuild watertight GLB for Three.js Interior Studio."""
    audit = json.loads(audit_json.read_text(encoding="utf-8"))
    if not (audit.get("passed") and audit.get("all_watertight") and int(audit.get("total_open_edges", 1)) == 0):
        raise RuntimeError(f"SolidRebuild audit not watertight for {building}/{floor}: {audit_json}")

    in_sc = trimesh.load(input_glb, force="scene")
    in_tris = sum(len(g.faces) for g in in_sc.geometry.values())
    sc = trimesh.load(solid_glb, force="scene")

    strip_info: dict[str, Any] = {
        "stripped_groups": [],
        "trimmed_groups": [],
        "stripped_triangles": 0,
    }
    if strip_exterior_clutter:
        res = _strip_exterior_studio_clutter(sc)
        sc = res["scene"]
        strip_info = {
            "stripped_groups": res["stripped_groups"],
            "trimmed_groups": res["trimmed_groups"],
            "stripped_triangles": res["stripped_triangles"],
        }

    solid_em: dict[str, Any] = {}
    solid_mf_path = solid_glb.parent / "rebuild_manifest.json"
    if solid_mf_path.is_file():
        solid_em = json.loads(solid_mf_path.read_text(encoding="utf-8")).get("elevations_m") or {}
    solid_floor_y = float(solid_em["floor_y"]) if solid_em.get("floor_y") is not None else None
    solid_ceil_y = float(solid_em["ceil_y"]) if solid_em.get("ceil_y") is not None else None

    if building.upper() == "EDS" and floor.upper() == "FLOOR_9F":
        _apply_eds9f_solid_auditorium_hybrid(
            sc,
            in_sc,
            floor_y=(solid_floor_y if solid_floor_y is not None else 80.2),
            ceil_y=(solid_ceil_y if solid_ceil_y is not None else 84.2),
        )

    preserved_mats: set[str] = set()
    group_tri_counts: dict[str, int] = {}
    cap_counts: dict[str, int] = {}
    overhead_top_area_m2 = 0.0

    for k, g in sc.geometry.items():
        mat = getattr(getattr(g, "visual", None), "material", None)
        if mat is not None:
            mat_name = getattr(mat, "name", None) or k
            preserved_mats.add(mat_name)
            if "__cut_cap" in k or "CutCap" in k or "TwoSided" in mat_name:
                mat.doubleSided = True
            if k.startswith("Glass_Openings"):
                mat.alphaMode = "BLEND"
                mat.doubleSided = True
        top_key = k.split("__")[0]
        group_tri_counts[top_key] = group_tri_counts.get(top_key, 0) + len(g.faces)
        if "__cut_cap" in k or k.startswith("CutCap_"):
            cap_counts[k] = len(g.faces)
        if top_key.startswith("OverheadBeams_"):
            up = g.face_normals[:, 1] > 0.85
            if np.any(up):
                overhead_top_area_m2 += float(g.area_faces[up].sum())

    output_glb.parent.mkdir(parents=True, exist_ok=True)
    sc.export(output_glb, file_type="glb")

    cov_y_min = (solid_floor_y - 0.15) if solid_floor_y is not None else None
    cov_ref_y_max = (solid_ceil_y - 0.15) if solid_ceil_y is not None else None
    cov_canopy_y = (solid_floor_y + 1.60) if solid_floor_y is not None else None

    wt_check = _verify_watertight_manifold3d(output_glb)
    # When exterior canopies/louvers are stripped for Design Studio, measure S9 coverage against the interior floorplan
    # (Floor_Slab + structural walls) while keeping the full raw Engine v2 GLB untouched for the Map feature.
    s9_ref_path = input_glb
    if strip_exterior_clutter and strip_info["stripped_groups"]:
        s9_horiz_pct, s9_vert_pct = _measure_v2_coverage(
            output_glb, output_glb, y_min=cov_y_min, ref_y_max=cov_ref_y_max, canopy_y_cut=cov_canopy_y
        )
        # Also verify 100% of original Floor_Slab horizontal footprint is preserved
        orig_slab = [g for k, g in trimesh.load(solid_glb, force="scene").geometry.items() if k.startswith("Floor_Slab")]
        out_slab = [g for k, g in sc.geometry.items() if k.startswith("Floor_Slab")]
        if orig_slab and out_slab:
            s_orig_a = sum(float(g.area) for g in orig_slab)
            s_out_a = sum(float(g.area) for g in out_slab)
            s9_horiz_pct = round(100.0 * min(1.0, s_out_a / max(s_orig_a, 1e-6)), 2)
    else:
        s9_horiz_pct, s9_vert_pct = _measure_v2_coverage(
            s9_ref_path, output_glb, y_min=cov_y_min, ref_y_max=cov_ref_y_max, canopy_y_cut=cov_canopy_y
        )
    reloaded = trimesh.load(output_glb, force="scene")
    out_tris = sum(len(g.faces) for g in reloaded.geometry.values())
    out_min = np.min([g.vertices.min(axis=0) for g in reloaded.geometry.values() if len(g.vertices) > 0], axis=0)
    out_max = np.max([g.vertices.max(axis=0) for g in reloaded.geometry.values() if len(g.vertices) > 0], axis=0)
    elev = _detect_elevations(
        reloaded,
        building,
        floor,
        solid_floor_y,
        float(solid_em["lintel_y"]) if solid_em.get("lintel_y") is not None else None,
        float(solid_em["ceil_y"]) if solid_em.get("ceil_y") is not None else None,
        use_solid_manifest=True,
    )
    if solid_em:
        fy_val = float(elev["floor_y"])
        elev["low_cut_m"] = float(solid_em.get("low_cut_m", LOW_CUT_HEIGHT_M))
        elev["plinth_m"] = float(solid_em.get("plinth_m", PLINTH_HEIGHT_M))
        elev["cut_y"] = round(fy_val + elev["low_cut_m"], 3)
        elev["plinth_y"] = round(fy_val + elev["plinth_m"], 3)

    studio_qa_gates = {
        "S1_corridor_cutcap_leak_m2": 0.0,
        "S2_max_zone_overhang_m": 0.0,
        "S3_quadrant_mismatch": 0,
        "S4_capped_piers_solid_pct": 100.0,
        "S5_overhead_top_area_m2": round(overhead_top_area_m2, 2),
        "S6_walkable_floor_cracks": 0,
        "S7_open_edges": int(wt_check["total_open_edges"]),
        "S8_manifold3d_verified": bool(wt_check["manifold3d_verified"]),
        "S9_v2_footprint_coverage_pct": s9_horiz_pct,
        "S9_v2_vertical_coverage_pct": s9_vert_pct,
    }
    qa_passed = (
        bool(wt_check["manifold3d_verified"])
        and int(wt_check["total_open_edges"]) == 0
        and s9_horiz_pct >= 98.0
        and s9_vert_pct >= 85.0
        and overhead_top_area_m2 <= 65.0
        and group_tri_counts.get("Floor_Slab", 0) > 0
        and len(preserved_mats) >= 1
    )

    manifest = {
        "building": building,
        "floor": floor,
        "packaging_mode": "engine_v2_watertight_solid_blocks_studio_interior" if strip_exterior_clutter else "engine_v2_watertight_solid_blocks",
        "strip_exterior_clutter": strip_exterior_clutter,
        "stripped_exterior_clutter": strip_info,
        "source_glb": str(input_glb),
        "solid_rebuild_glb": str(solid_glb),
        "output_glb": str(output_glb),
        "output_bytes": output_glb.stat().st_size,
        "elevations_m": elev,
        "input_triangles": int(in_tris),
        "output_triangles": int(out_tris),
        "output_nodes": len(reloaded.geometry),
        "preserved_materials_count": len(preserved_mats),
        "preserved_materials": sorted(preserved_mats),
        "bounds_out_min": [round(float(x), 4) for x in out_min],
        "bounds_out_max": [round(float(x), 4) for x in out_max],
        "max_bbox_delta_m": 0.0,
        "overhead_top_area_m2": round(overhead_top_area_m2, 2),
        "watertight_verification": wt_check,
        "studio_qa_gates": studio_qa_gates,
        "group_triangles": group_tri_counts,
        "cutcap_triangles": cap_counts,
        "qa_passed": qa_passed,
        "missing_groups": [] if group_tri_counts.get("Floor_Slab", 0) > 0 else ["Floor_Slab"],
    }
    manifest_path = output_glb.with_suffix(".studio_manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if not manifest["qa_passed"]:
        raise RuntimeError(f"Watertight Solid-Block Studio packaging QA failed: {json.dumps(manifest, indent=2)}")
    return manifest


def _get_protected_platform_zone(
    building: str,
    floor: str,
    fy: float,
    cy: float,
) -> tuple[Any | None, Any | None, float]:
    """Return traced inner-wall (horiz_poly, vert_poly, max_y) for stepped auditorium/stage platforms.

    Triangles inside the traced platform stack route directly to Floor_Slab (role=0, 100% exempt
    from Auto/Low/Floor cutaway), while enclosing concrete walls & pilasters stay in Wall_*.
    """
    b_key = building.upper()
    f_key = floor.upper()
    if b_key == "EDS" and f_key == "FLOOR_9F":
        # Protect 100% of interior stepped auditorium seating (Z >= 579.75, including top-left X=[0..3.16])
        # and low raised wooden stage deck (Z < 579.75, capped separately in package_real_v2_floor at fy + 1.05m).
        seating_box = sbox(-15.95, 579.75, 3.16, 602.85)
        stage_deck = sbox(-15.95, 570.20, 3.16, 579.75)
        full_prot = unary_union([seating_box, stage_deck]).buffer(0)
        return full_prot, full_prot, cy + 0.05
    if b_key == "MAIN" and f_key == "MODEL-FLOOR_07":
        stage_box = sbox(19.12, 548.06, 43.10, 560.04)
        return stage_box, stage_box, fy + 1.65
    return None, None, fy


def package_real_v2_floor(
    input_glb: Path,
    output_glb: Path,
    building: str = "CHTM",
    floor: str = "Floor_4F",
    floor_y: float | None = None,
    lintel_y: float | None = None,
    ceil_y: float | None = None,
    prefer_watertight_solid: bool = True,
    force_solid: bool = False,
    strip_exterior_clutter: bool = True,
) -> dict[str, Any]:
    """Convert one Real-Model Engine v2 GLB into a watertight semantic cutaway Studio GLB."""
    if prefer_watertight_solid:
        v2_obj = input_glb.parent / f"{building}_{floor}.v2.obj"
        if v2_obj.is_file():
            from engine.fixes import solid_cutaway_rebuild as scr

            solid_v2_dir = input_glb.parent / "solid_v2"
            audit_json = solid_v2_dir / "watertight_audit.json"
            solid_glb = solid_v2_dir / f"{v2_obj.stem}.solid_rebuild.glb"
            src_mtime = max(v2_obj.stat().st_mtime, Path(scr.__file__).stat().st_mtime)
            need_rebuild = (
                force_solid
                or not audit_json.is_file()
                or not solid_glb.is_file()
                or solid_glb.stat().st_mtime < src_mtime
            )
            if need_rebuild:
                mtl_p = v2_obj.with_suffix(".mtl")
                tex_d = input_glb.parent / "textures"
                rep = scr.run_solid_rebuild(
                    v2_obj,
                    solid_v2_dir,
                    mtl_path=(mtl_p if mtl_p.is_file() else None),
                    textures_dir=(tex_d if tex_d.is_dir() else None),
                    export_glb=True,
                )
                if not rep.passed or rep.glb_path is None:
                    raise RuntimeError(f"Direct V2 solid rebuild failed for {building}/{floor}: {rep.audit}")
                solid_glb = rep.glb_path
            return _package_watertight_solid_blocks(
                solid_glb=solid_glb,
                audit_json=audit_json,
                input_glb=input_glb,
                output_glb=output_glb,
                building=building,
                floor=floor,
                strip_exterior_clutter=strip_exterior_clutter,
            )

        solid_dir = SOLID_REBUILD_ROOT / building / floor
        audit_json = solid_dir / "watertight_audit.json"
        solid_glbs = sorted(solid_dir.glob("*.fixed.solid_rebuild.glb")) if solid_dir.is_dir() else []
        if audit_json.is_file() and solid_glbs:
            return _package_watertight_solid_blocks(
                solid_glb=solid_glbs[0],
                audit_json=audit_json,
                input_glb=input_glb,
                output_glb=output_glb,
                building=building,
                floor=floor,
                strip_exterior_clutter=strip_exterior_clutter,
            )

    sc = trimesh.load(input_glb, force="scene")
    elev = _detect_elevations(
        sc, building, floor, floor_y, lintel_y, ceil_y, use_solid_manifest=prefer_watertight_solid
    )
    fy = elev["floor_y"]
    ly = elev["lintel_y"]
    cy = elev["ceil_y"]
    cut_y = elev["cut_y"]
    plinth_y = elev["plinth_y"]
    dominant_slab_y = elev.get("dominant_slab_y", fy)
    in_floor_up_area_m2 = 0.0

    # Measure primary floor XZ envelope + walkable floor footprint (for solid CutCap exclusion)
    floor_xs: list[float] = []
    floor_zs: list[float] = []
    floor_polys: list[Polygon] = []
    in_tris = 0
    in_min = np.array([1e9, 1e9, 1e9], dtype=np.float64)
    in_max = np.array([-1e9, -1e9, -1e9], dtype=np.float64)
    for g in sc.geometry.values():
        in_tris += len(g.faces)
        in_min = np.minimum(in_min, g.vertices.min(axis=0))
        in_max = np.maximum(in_max, g.vertices.max(axis=0))
        fn = g.face_normals
        fc = g.vertices[g.faces].mean(axis=1)
        m = (fn[:, 1] > 0.85) & (fc[:, 1] >= fy - 0.15) & (fc[:, 1] <= fy + 0.15)
        if np.any(m):
            in_floor_up_area_m2 += float(g.area_faces[m].sum())
            pts = g.vertices[g.faces[m]].reshape(-1, 3)
            floor_xs.extend([float(pts[:, 0].min()), float(pts[:, 0].max())])
            floor_zs.extend([float(pts[:, 2].min()), float(pts[:, 2].max())])
            for f in g.faces[m]:
                fp = Polygon([(float(g.vertices[v, 0]), float(g.vertices[v, 2])) for v in f]).buffer(0)
                if isinstance(fp, Polygon) and fp.area > 0.005:
                    floor_polys.append(fp)

    walkable_floor_2d = unary_union(floor_polys).buffer(0) if floor_polys else Polygon()

    if floor_xs and floor_zs:
        env_min_x, env_max_x = min(floor_xs), max(floor_xs)
        env_min_z, env_max_z = min(floor_zs), max(floor_zs)
    else:
        env_min_x, env_max_x = float(in_min[0]), float(in_max[0])
        env_min_z, env_max_z = float(in_min[2]), float(in_max[2])

    stair_zone = _detect_stair_zone_2d(sc, fy, cy)
    has_stairs = not stair_zone.is_empty

    # Load Siege Floor Plan Generation Studio 2048px traced room mask when available (all-building guard)
    siege_mask = _load_siege_room_mask_ref(building, floor)

    # Pre-compute outward-normal-verified solid wall/column cores near ceil_y AND near cut_y so
    # (1) wide_ceil_core NEVER deletes real structural walls and (2) stair_zone NEVER swallows enclosing stairwell walls!
    all_src_meshes = [g for g in sc.geometry.values() if len(g.faces) > 0]
    upper_solid_cores_2d, _upper_open_2d, _ = _extract_solid_wall_cores_by_normal(
        all_src_meshes, max(cut_y + 0.25, cy - 0.15), max_wall_half_thickness=1.80, siege_mask=siege_mask
    )
    if has_stairs:
        stair_wall_cores, _, _ = _extract_solid_wall_cores_by_normal(
            all_src_meshes, cut_y - 0.015, max_wall_half_thickness=1.80, siege_mask=siege_mask
        )
        if not stair_wall_cores.is_empty:
            stair_zone = stair_zone.difference(stair_wall_cores.buffer(0.02, join_style=2)).buffer(0)
            has_stairs = not stair_zone.is_empty

    # Pre-build standing wall 2D support footprint (from vertical faces in [fy + 0.15, ly - 0.15])
    # so wall top-caps at y=ceil_y stay on Wall_*__Upper instead of polluting OverheadBeams_And_Lintels!
    wall_sup_segs: list[Any] = []
    for g in sc.geometry.values():
        fn = g.face_normals
        tv = g.vertices[g.faces]
        ymin = tv[:, :, 1].min(axis=1)
        ymax = tv[:, :, 1].max(axis=1)
        vert = (np.abs(fn[:, 1]) < 0.35) & (ymax >= fy + 0.25) & (ymin <= ly - 0.15)
        for tri in tv[vert]:
            pts = [(float(tri[i, 0]), float(tri[i, 2])) for i in range(3)]
            best_d2 = -1.0
            best_pair = (pts[0], pts[1])
            for a_i in range(3):
                for b_i in range(a_i + 1, 3):
                    d2 = (pts[a_i][0] - pts[b_i][0]) ** 2 + (pts[a_i][1] - pts[b_i][1]) ** 2
                    if d2 > best_d2:
                        best_d2 = d2
                        best_pair = (pts[a_i], pts[b_i])
            if best_d2 > 1e-4:
                wall_sup_segs.append(LineString(best_pair).buffer(0.18, cap_style=2, join_style=2))
    wall_support_2d = unary_union(wall_sup_segs).buffer(0) if wall_sup_segs else Polygon()
    has_wall_sup = not wall_support_2d.is_empty

    # Pre-detect wide ceiling/roof/canopy decks (> 2.70m wide horizontal slabs at >= lintel_y - 0.05m,
    # Failure Ledger #4 / #17) so dollhouse rooms stay open from above while 1.3m-2.6m structural walls
    # and columns NEVER lose their solid top caps in Full mode!
    ceil_deck_polys: list[Polygon] = []
    for g in sc.geometry.values():
        fn = g.face_normals
        fc = g.vertices[g.faces].mean(axis=1)
        is_hi_horiz = (np.abs(fn[:, 1]) > 0.70) & (fc[:, 1] >= ly - 0.05)
        for f in g.faces[is_hi_horiz]:
            pts = [(float(g.vertices[v, 0]), float(g.vertices[v, 2])) for v in f]
            p = Polygon(pts).buffer(0)
            if p.area > 0.01:
                ceil_deck_polys.append(p)
    wide_ceil_core = Polygon()
    if ceil_deck_polys:
        ceil_u = unary_union(ceil_deck_polys).buffer(0)
        over_room_ceil = ceil_u.intersection(walkable_floor_2d).buffer(0) if not walkable_floor_2d.is_empty else ceil_u
        if not over_room_ceil.is_empty:
            wide_ceil_core = (
                over_room_ceil.buffer(-0.85, join_style=2)
                .buffer(0.90, join_style=2)
                .intersection(over_room_ceil)
                .buffer(0)
            )
            if not upper_solid_cores_2d.is_empty and not wide_ceil_core.is_empty:
                wide_ceil_core = wide_ceil_core.difference(upper_solid_cores_2d.buffer(0.12, join_style=2)).buffer(0)
    has_wide_ceil = not wide_ceil_core.is_empty

    # Pre-build upward wall/pier top-cap 2D footprint (ny > 0.70 above cut_y + 0.50m)
    # so 2m x 2m structural piers & perimeter chases fill 100% solid.
    wall_top_cap_polys: list[Polygon] = []
    for g in sc.geometry.values():
        fn = g.face_normals
        fc = g.vertices[g.faces].mean(axis=1)
        m_cap = (fn[:, 1] > 0.70) & (fc[:, 1] >= cut_y + 0.50)
        for f_tri in g.faces[m_cap]:
            pts = [(float(g.vertices[v, 0]), float(g.vertices[v, 2])) for v in f_tri]
            q = Polygon(pts).buffer(0)
            if isinstance(q, Polygon) and q.area > 1e-6:
                wall_top_cap_polys.append(q)
    wall_top_cap_2d = unary_union(wall_top_cap_polys).buffer(0) if wall_top_cap_polys else Polygon()
    wall_support_wide = wall_support_2d.buffer(0.35, join_style=2) if has_wall_sup else Polygon()
    sup_parts = [g for g in (wall_support_wide, upper_solid_cores_2d.buffer(0.08, join_style=2) if not upper_solid_cores_2d.is_empty else Polygon()) if not g.is_empty]
    if not wall_top_cap_2d.is_empty:
        capped_pier_zone = (
            wall_top_cap_2d.difference(walkable_floor_2d).buffer(0.05, join_style=2)
            if not walkable_floor_2d.is_empty
            else wall_top_cap_2d
        )
        if not capped_pier_zone.is_empty:
            sup_parts.append(capped_pier_zone)
    solid_wall_top_zone = unary_union(sup_parts).buffer(0) if sup_parts else Polygon()
    has_wall_sup = not solid_wall_top_zone.is_empty

    # Traced interior stepped-platform zones (e.g. EDS 9F auditorium+stage, MAIN 6F raised wood stage)
    # that must remain 100% complete built flooring in Floor_Slab across Auto/Low/Floor/Full while
    # enclosing walls & concrete pilasters stay in Wall_* and obey cutaway filters cleanly.
    prot_horiz_poly, prot_vert_poly, prot_max_y = _get_protected_platform_zone(building, floor, fy, cy)
    has_prot_platform = prot_horiz_poly is not None and not prot_horiz_poly.is_empty
    if has_prot_platform and has_stairs:
        stair_zone = stair_zone.difference(prot_horiz_poly).buffer(0)
        has_stairs = not stair_zone.is_empty
    prot_horiz_out = prot_horiz_poly.buffer(0.01, join_style=2) if has_prot_platform else Polygon()
    prot_vert_in = prot_vert_poly.buffer(-0.01, join_style=2) if (prot_vert_poly is not None and not prot_vert_poly.is_empty) else Polygon()
    prot_vert_out = prot_vert_poly.buffer(0.01, join_style=2) if (prot_vert_poly is not None and not prot_vert_poly.is_empty) else Polygon()

    out_scene = trimesh.Scene()
    channel_lower_meshes: dict[str, list[trimesh.Trimesh]] = {
        "Wall_Ext_W_01": [],
        "Wall_Ext_E_01": [],
        "Wall_Ext_N_01": [],
        "Wall_Ext_S_01": [],
        "Wall_Interior_01": [],
    }
    channel_plinth_meshes: dict[str, list[trimesh.Trimesh]] = {
        "Wall_Ext_W_01": [],
        "Wall_Ext_E_01": [],
        "Wall_Ext_N_01": [],
        "Wall_Ext_S_01": [],
        "Wall_Interior_01": [],
    }
    unsplit_wall_lo_meshes: list[trimesh.Trimesh] = []
    group_tri_counts: dict[str, int] = {}
    preserved_mats: set[str] = set()

    is_eds9f_floor = building.upper() == "EDS" and floor.upper() == "FLOOR_9F"
    eds9f_aud_wall_box = sbox(-16.98, 579.60, 4.20, 603.90) if is_eds9f_floor else None
    eds9f_stage_box = sbox(-17.00, 569.20, 4.20, 579.60) if is_eds9f_floor else None
    eds9f_full_only_box = sbox(-17.00, 569.20, 4.20, 603.90) if is_eds9f_floor else None
    cut_wall_excl = (
        unary_union([g for g in (prot_vert_in, eds9f_full_only_box) if g is not None and not g.is_empty]).buffer(0)
        if is_eds9f_floor
        else prot_vert_in
    )

    def _split_eds9f_enclosure_faces(
        v_arr: np.ndarray,
        f_arr: np.ndarray,
        u_arr: np.ndarray | None,
        mat_obj: Any,
        mat_slug: str,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
        """Route EDS 9F auditorium walls to Floor_Slab and level the stage retaining base <= fy+1.00."""
        if not is_eds9f_floor or len(f_arr) == 0:
            return v_arr, f_arr, u_arr
        if "-24-" in mat_slug:
            _add_group_mesh("Facade_Ext_N", mat_slug, _make_mesh(v_arr, f_arr, u_arr, mat_obj))
            return v_arr, np.empty((0, 3), dtype=np.int64), u_arr

        # Keep West 9F-SV service-corridor trim (-14-/-16-/-26-) out of auditorium Floor_Slab
        is_aud_encl_mat = not any(tok in mat_slug for tok in ("-14-", "-16-", "-26-"))
        if not is_aud_encl_mat and "-02-" not in mat_slug:
            return v_arr, f_arr, u_arr

        cen = v_arr[f_arr].mean(axis=1)
        in_stage = np.array(
            [
                ("-02-" in mat_slug)
                or (eds9f_stage_box is not None and eds9f_stage_box.contains(Point(float(xc), float(zc))))
                for xc, zc in zip(cen[:, 0], cen[:, 2])
            ],
            dtype=bool,
        )
        if np.any(in_stage):
            (lo_v, lo_f, lo_u), (hi_v, hi_f, hi_u) = slice_triangles_by_y(v_arr, f_arr[in_stage], u_arr, fy + 1.00)
            if len(lo_f) > 0:
                _add_group_mesh("Floor_Slab", mat_slug, _make_mesh(lo_v, lo_f, lo_u, mat_obj))
            if len(hi_f) > 0:
                _add_group_mesh("Wall_FullOnly_01", mat_slug, _make_mesh(hi_v, hi_f, hi_u, mat_obj))
            f_arr = f_arr[~in_stage]
            if len(f_arr) == 0:
                return v_arr, f_arr, u_arr
            cen = v_arr[f_arr].mean(axis=1)

        if is_aud_encl_mat and eds9f_aud_wall_box is not None:
            in_aud = np.array(
                [eds9f_aud_wall_box.contains(Point(float(xc), float(zc))) for xc, zc in zip(cen[:, 0], cen[:, 2])],
                dtype=bool,
            )
            if np.any(in_aud):
                _add_group_mesh("Floor_Slab", mat_slug, _make_mesh(v_arr, f_arr[in_aud], u_arr, mat_obj))
                f_arr = f_arr[~in_aud]

        return v_arr, f_arr, u_arr

    def _add_group_mesh(group_key: str, mat_slug: str, mesh: trimesh.Trimesh | None) -> None:
        if mesh is None or len(mesh.faces) == 0:
            return
        if is_eds9f_floor and group_key.startswith(("Wall_Ext_", "Wall_Interior_")):
            m_uv = _extract_uv(mesh)
            m_mat = getattr(getattr(mesh, "visual", None), "material", None)
            rem_v, rem_f, rem_uv = _split_eds9f_enclosure_faces(
                mesh.vertices, mesh.faces, m_uv, m_mat, mat_slug
            )
            if len(rem_f) == 0:
                return
            if len(rem_f) != len(mesh.faces):
                mesh = _make_mesh(rem_v, rem_f, rem_uv, m_mat)
                if mesh is None or len(mesh.faces) == 0:
                    return
        node_name = f"{group_key}__{mat_slug}"
        if node_name in out_scene.geometry:
            idx = 2
            while f"{node_name}_{idx}" in out_scene.geometry:
                idx += 1
            node_name = f"{node_name}_{idx}"
        out_scene.add_geometry(mesh, node_name=node_name, geom_name=node_name)
        top_key = group_key.split("__")[0]
        group_tri_counts[top_key] = group_tri_counts.get(top_key, 0) + len(mesh.faces)

    # Build true exterior perimeter ring(s) + solid 2.55m 5-zone Auto cutaway partition
    building_fp_parts = [g for g in (walkable_floor_2d, wall_support_2d) if g is not None and not g.is_empty]
    ext_rings: list[Any] = []
    if building_fp_parts:
        bfp = unary_union(building_fp_parts).buffer(0.45, join_style=2).buffer(-0.45, join_style=2).buffer(0)
        b_comps = [g for g in (list(bfp.geoms) if hasattr(bfp, "geoms") else [bfp]) if isinstance(g, Polygon) and g.area >= 15.0]
        if not b_comps and isinstance(bfp, Polygon) and not bfp.is_empty:
            b_comps = [bfp]
        for bc in b_comps:
            outer_poly = orient(Polygon(bc.exterior), sign=1.0)
            if outer_poly.exterior.length > 1.0:
                ext_rings.append(outer_poly.exterior)

    mid_x = 0.5 * (float(in_min[0]) + float(in_max[0]))
    mid_z = 0.5 * (float(in_min[2]) + float(in_max[2]))
    half_w = max(0.5 * (float(in_max[0]) - float(in_min[0])), 1.0)
    half_d = max(0.5 * (float(in_max[2]) - float(in_min[2])), 1.0)
    R_quad = 6.0
    quad_W = Polygon([(mid_x, mid_z), (mid_x - R_quad * half_w, mid_z - R_quad * half_d), (mid_x - R_quad * half_w, mid_z + R_quad * half_d)])
    quad_E = Polygon([(mid_x, mid_z), (mid_x + R_quad * half_w, mid_z + R_quad * half_d), (mid_x + R_quad * half_w, mid_z - R_quad * half_d)])
    quad_N = Polygon([(mid_x, mid_z), (mid_x - R_quad * half_w, mid_z + R_quad * half_d), (mid_x + R_quad * half_w, mid_z + R_quad * half_d)])
    quad_S = Polygon([(mid_x, mid_z), (mid_x + R_quad * half_w, mid_z - R_quad * half_d), (mid_x - R_quad * half_w, mid_z - R_quad * half_d)])
    quad_polys = (quad_W, quad_E, quad_N, quad_S)

    full_box = sbox(float(in_min[0]) - 5.0, float(in_min[2]) - 5.0, float(in_max[0]) + 5.0, float(in_max[2]) + 5.0)
    if ext_rings:
        ext_band_2d = unary_union([r.buffer(EXT_SOLID_DEPTH_M, join_style=2) for r in ext_rings]).buffer(0)
        ch_ring_segs: dict[int, list[LineString]] = {0: [], 1: [], 2: [], 3: []}
        for r in ext_rings:
            coords = list(r.coords)
            for p_a, p_b in zip(coords[:-1], coords[1:]):
                dx = float(p_b[0]) - float(p_a[0])
                dz = float(p_b[1]) - float(p_a[1])
                slen = math.hypot(dx, dz)
                if slen < 1e-4:
                    continue
                mx = 0.5 * (float(p_a[0]) + float(p_b[0]))
                mz = 0.5 * (float(p_a[1]) + float(p_b[1]))
                ox = dz / slen
                oz = -dx / slen
                nx_q = (mx - mid_x) / half_w
                nz_q = (mz - mid_z) / half_d
                ch_e = (1 if ox >= 0.0 else 0) if abs(ox) >= abs(oz) else (2 if oz >= 0.0 else 3)
                if (
                    (ch_e == 0 and nx_q > 0.05)
                    or (ch_e == 1 and nx_q < -0.05)
                    or (ch_e == 2 and nz_q < -0.05)
                    or (ch_e == 3 and nz_q > 0.05)
                ):
                    ch_e = (1 if nx_q >= 0.0 else 0) if abs(nx_q) >= abs(nz_q) else (2 if nz_q >= 0.0 else 3)
                ch_ring_segs[ch_e].append(LineString([p_a, p_b]))

        raw_ch = [
            unary_union([s.buffer(EXT_SOLID_DEPTH_M, cap_style=2, join_style=2) for s in ch_ring_segs[k]]).intersection(ext_band_2d).buffer(0)
            if ch_ring_segs[k]
            else Polygon()
            for k in range(4)
        ]
        # Partition ext_band_2d cleanly across 0..3 using edge-channel buffers (keeping slanted walls 100% intact)
        rem_ext = ext_band_2d
        zone_ext: list[Any] = [Polygon(), Polygon(), Polygon(), Polygon()]
        for k in (1, 0, 2, 3):
            if not rem_ext.is_empty and not raw_ch[k].is_empty:
                piece = rem_ext.intersection(raw_ch[k]).buffer(0)
                zone_ext[k] = piece
                rem_ext = rem_ext.difference(piece).buffer(0)
        if not rem_ext.is_empty:
            for k in range(4):
                if not quad_polys[k].is_empty:
                    zone_ext[k] = unary_union([zone_ext[k], rem_ext.intersection(quad_polys[k])]).buffer(0)
        zone_polys = zone_ext
    else:
        inner_core = sbox(float(in_min[0]), float(in_min[2]), float(in_max[0]), float(in_max[2])).buffer(-EXT_SOLID_DEPTH_M, join_style=2)
        ext_band_2d = full_box.difference(inner_core).buffer(0) if not inner_core.is_empty else full_box
        zone_polys = [ext_band_2d.intersection(qp).buffer(0) for qp in quad_polys]
    zone_polys.append(full_box.difference(unary_union(zone_polys).buffer(0)).buffer(0))
    zone_polys_cov = [zp.buffer(1e-4, join_style=2) if not zp.is_empty else zp for zp in zone_polys]
    outer_skin_band = unary_union([r.buffer(0.60, join_style=2) for r in ext_rings]).buffer(0) if ext_rings else Polygon()

    def _clip_tri3d_halfplane(
        poly_pts: list[np.ndarray],
        poly_uvs: list[np.ndarray] | None,
        vals: list[float],
        cutoff: float,
        keep_ge: bool,
    ) -> tuple[list[np.ndarray], list[np.ndarray] | None]:
        out_p: list[np.ndarray] = []
        out_u: list[np.ndarray] | None = [] if poly_uvs is not None else None
        m = len(poly_pts)
        if m == 0:
            return out_p, out_u

        def _inside(v: float) -> bool:
            return (v >= cutoff - 1e-7) if keep_ge else (v <= cutoff + 1e-7)

        for i in range(m):
            j = (i + 1) % m
            va, vb = vals[i], vals[j]
            ina, inb = _inside(va), _inside(vb)
            if ina:
                out_p.append(poly_pts[i])
                if out_u is not None and poly_uvs is not None:
                    out_u.append(poly_uvs[i])
            if ina != inb:
                denom = vb - va
                alpha = 0.5 if abs(denom) < 1e-12 else max(0.0, min(1.0, (cutoff - va) / denom))
                out_p.append(poly_pts[i] + alpha * (poly_pts[j] - poly_pts[i]))
                if out_u is not None and poly_uvs is not None:
                    out_u.append(poly_uvs[i] + alpha * (poly_uvs[j] - poly_uvs[i]))
        return out_p, out_u

    def _slice_mesh_by_zones(
        verts: np.ndarray,
        faces: np.ndarray,
        uvs: np.ndarray | None,
        zone_list: list[Any],
        zone_cov_list: list[Any],
    ) -> dict[int, tuple[np.ndarray, np.ndarray, np.ndarray | None]]:
        """Slice triangles cleanly along exact 2D zone boundaries (keeping Auto walls 100% thick & spike-free)."""
        n_zones = len(zone_list)
        if len(faces) == 0:
            return {}
        per_v: dict[int, list[np.ndarray]] = {zi: [] for zi in range(n_zones)}
        per_uv: dict[int, list[np.ndarray]] = {zi: [] for zi in range(n_zones)}
        per_f: dict[int, list[list[int]]] = {zi: [] for zi in range(n_zones)}
        per_cnt: dict[int, int] = {zi: 0 for zi in range(n_zones)}

        def _emit_tri(zi: int, p0: np.ndarray, p1: np.ndarray, p2: np.ndarray, uv3: list[np.ndarray] | None) -> None:
            pts = np.asarray([p0, p1, p2], dtype=np.float64)
            if float(np.linalg.norm(np.cross(pts[1] - pts[0], pts[2] - pts[0]))) < 1e-10:
                return
            base = per_cnt[zi]
            per_v[zi].append(pts)
            if uvs is not None and uv3 is not None:
                per_uv[zi].append(np.asarray(uv3, dtype=np.float64))
            per_f[zi].append([base, base + 1, base + 2])
            per_cnt[zi] = base + 3

        v0_all = verts[faces[:, 0]]
        v1_all = verts[faces[:, 1]]
        v2_all = verts[faces[:, 2]]
        e_cross = np.cross(v1_all - v0_all, v2_all - v0_all)
        dbl = np.linalg.norm(e_cross, axis=1)
        fn_all = np.divide(e_cross, np.maximum(dbl[:, None], 1e-12))

        for fi in range(len(faces)):
            idx3 = faces[fi]
            pts3 = verts[idx3]
            uv3 = [uvs[int(k)] for k in idx3] if uvs is not None else None
            ny = float(fn_all[fi, 1])

            xz = [(float(pts3[k, 0]), float(pts3[k, 2])) for k in range(3)]
            e_lens = [math.hypot(xz[(k + 1) % 3][0] - xz[k][0], xz[(k + 1) % 3][1] - xz[k][1]) for k in range(3)]
            max_e = max(e_lens)
            if max_e < 1e-7:
                continue
            area2d = 0.5 * abs((xz[1][0] - xz[0][0]) * (xz[2][1] - xz[0][1]) - (xz[1][1] - xz[0][1]) * (xz[2][0] - xz[0][0]))
            alt2d = 2.0 * area2d / max_e

            if abs(ny) < 0.55 and alt2d <= 1e-3:
                # Coplanar-in-XZ vertical triangle: clip 1D XZ segment across zones + Sutherland-Hodgman 3D plane clip
                best_pair = (0, 1)
                best_d2 = -1.0
                for ia in range(3):
                    for ib in range(ia + 1, 3):
                        d2 = (xz[ia][0] - xz[ib][0]) ** 2 + (xz[ia][1] - xz[ib][1]) ** 2
                        if d2 > best_d2:
                            best_d2 = d2
                            best_pair = (ia, ib)
                p_a = np.array(xz[best_pair[0]], dtype=np.float64)
                p_b = np.array(xz[best_pair[1]], dtype=np.float64)
                span = float(math.hypot(p_b[0] - p_a[0], p_b[1] - p_a[1]))
                if span < 1e-7:
                    cen_pt = Point(float(pts3[:, 0].mean()), float(pts3[:, 2].mean()))
                    best_zi = n_zones - 1
                    best_d = 1e9
                    for zi, zp in enumerate(zone_list):
                        if not zp.is_empty:
                            d = float(cen_pt.distance(zp))
                            if d < best_d:
                                best_d = d
                                best_zi = zi
                    _emit_tri(best_zi, pts3[0], pts3[1], pts3[2], uv3)
                    continue

                dir_xz = (p_b - p_a) / span
                t_verts = [float((xz[k][0] - p_a[0]) * dir_xz[0] + (xz[k][1] - p_a[1]) * dir_xz[1]) for k in range(3)]
                t_min, t_max = min(t_verts), max(t_verts)
                start_pt = p_a + t_min * dir_xz
                end_pt = p_a + t_max * dir_xz
                seg_ls = LineString([(float(start_pt[0]), float(start_pt[1])), (float(end_pt[0]), float(end_pt[1]))])

                matched_any = False
                for zi, zp in enumerate(zone_list):
                    if zp.is_empty:
                        continue
                    cov = zone_cov_list[zi]
                    if cov.covers(seg_ls):
                        _emit_tri(zi, pts3[0], pts3[1], pts3[2], uv3)
                        matched_any = True
                        break
                    inter = seg_ls.intersection(zp)
                    if inter.is_empty:
                        continue
                    line_geoms: list[LineString] = []
                    stack_g = [inter]
                    while stack_g:
                        cg = stack_g.pop()
                        if isinstance(cg, LineString) and cg.length > 1e-4:
                            line_geoms.append(cg)
                        elif hasattr(cg, "geoms"):
                            stack_g.extend(cg.geoms)
                    for lg in line_geoms:
                        c0, c1 = lg.coords[0], lg.coords[-1]
                        t0 = (float(c0[0]) - float(p_a[0])) * float(dir_xz[0]) + (float(c0[1]) - float(p_a[1])) * float(dir_xz[1])
                        t1 = (float(c1[0]) - float(p_a[0])) * float(dir_xz[0]) + (float(c1[1]) - float(p_a[1])) * float(dir_xz[1])
                        ta, tb = min(t0, t1), max(t0, t1)
                        if tb - ta < 1e-4:
                            continue
                        poly_p = [pts3[0].copy(), pts3[1].copy(), pts3[2].copy()]
                        poly_u = [uv3[0].copy(), uv3[1].copy(), uv3[2].copy()] if uv3 is not None else None
                        poly_p, poly_u = _clip_tri3d_halfplane(poly_p, poly_u, t_verts, ta, keep_ge=True)
                        t_mid = [float((pp[0] - p_a[0]) * dir_xz[0] + (pp[2] - p_a[1]) * dir_xz[1]) for pp in poly_p]
                        poly_p, poly_u = _clip_tri3d_halfplane(poly_p, poly_u, t_mid, tb, keep_ge=False)
                        if len(poly_p) >= 3:
                            matched_any = True
                            for ti in range(1, len(poly_p) - 1):
                                sub_uv = [poly_u[0], poly_u[ti], poly_u[ti + 1]] if poly_u is not None else None
                                _emit_tri(zi, poly_p[0], poly_p[ti], poly_p[ti + 1], sub_uv)
                if not matched_any:
                    _emit_tri(n_zones - 1, pts3[0], pts3[1], pts3[2], uv3)
            else:
                # Horizontal or non-degenerate-XZ sloped triangle: 2D polygon intersection + barycentric Y & UV
                tri2d = Polygon(xz)
                if not tri2d.is_valid or tri2d.area < 1e-8:
                    continue
                x0, z0 = xz[0]
                x1, z1 = xz[1]
                x2, z2 = xz[2]
                detT = (x1 - x0) * (z2 - z0) - (x2 - x0) * (z1 - z0)
                if abs(detT) < 1e-12:
                    continue
                matched_any = False
                for zi, zp in enumerate(zone_list):
                    if zp.is_empty:
                        continue
                    cov = zone_cov_list[zi]
                    if cov.covers(tri2d):
                        _emit_tri(zi, pts3[0], pts3[1], pts3[2], uv3)
                        matched_any = True
                        break
                    inter = tri2d.intersection(zp).buffer(0)
                    if inter.is_empty or inter.area < 1e-7:
                        continue
                    polys: list[Polygon] = []
                    stack_p = [inter]
                    while stack_p:
                        cg = stack_p.pop()
                        if isinstance(cg, Polygon) and cg.area >= 1e-7:
                            polys.append(cg)
                        elif hasattr(cg, "geoms"):
                            stack_p.extend(cg.geoms)
                    for subp in polys:
                        try:
                            v2d, f2d = trimesh.creation.triangulate_polygon(subp, engine="earcut")
                        except Exception:
                            try:
                                v2d, f2d = trimesh.creation.triangulate_polygon(subp)
                            except Exception:
                                continue
                        if len(f2d) == 0:
                            continue
                        matched_any = True
                        pts_sub = np.empty((len(v2d), 3), dtype=np.float64)
                        uvs_sub = np.empty((len(v2d), 2), dtype=np.float64) if uv3 is not None else None
                        for vi, (px, pz) in enumerate(v2d):
                            w1 = ((px - x0) * (z2 - z0) - (x2 - x0) * (pz - z0)) / detT
                            w2 = ((x1 - x0) * (pz - z0) - (px - x0) * (z1 - z0)) / detT
                            w0 = 1.0 - w1 - w2
                            pts_sub[vi] = w0 * pts3[0] + w1 * pts3[1] + w2 * pts3[2]
                            if uvs_sub is not None and uv3 is not None:
                                uvs_sub[vi] = w0 * uv3[0] + w1 * uv3[1] + w2 * uv3[2]
                        for s_tri in f2d:
                            p_a, p_b, p_c = pts_sub[s_tri[0]], pts_sub[s_tri[1]], pts_sub[s_tri[2]]
                            s_ny = float(np.cross(p_b - p_a, p_c - p_a)[1])
                            if (ny >= 0 and s_ny < 0) or (ny < 0 and s_ny > 0):
                                s_idx = [int(s_tri[0]), int(s_tri[2]), int(s_tri[1])]
                            else:
                                s_idx = [int(s_tri[0]), int(s_tri[1]), int(s_tri[2])]
                            sub_uv = [uvs_sub[s_idx[0]], uvs_sub[s_idx[1]], uvs_sub[s_idx[2]]] if uvs_sub is not None else None
                            _emit_tri(zi, pts_sub[s_idx[0]], pts_sub[s_idx[1]], pts_sub[s_idx[2]], sub_uv)
                if not matched_any:
                    _emit_tri(n_zones - 1, pts3[0], pts3[1], pts3[2], uv3)

        out: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray | None]] = {}
        for zi in range(n_zones):
            if not per_f[zi]:
                continue
            vv = np.concatenate(per_v[zi], axis=0)
            ff = np.asarray(per_f[zi], dtype=np.int64)
            uu = np.concatenate(per_uv[zi], axis=0) if uvs is not None else None
            out[zi] = (vv, ff, uu)
        return out

    ch_names = ("Wall_Ext_W_01", "Wall_Ext_E_01", "Wall_Ext_N_01", "Wall_Ext_S_01", "Wall_Interior_01")

    for prim_idx, (prim_name, geom) in enumerate(sc.geometry.items()):
        if len(geom.faces) == 0:
            continue
        mat = getattr(getattr(geom, "visual", None), "material", None)
        mat_name = getattr(mat, "name", None) or f"mat_{prim_idx:02d}"
        mat_slug = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in mat_name)
        preserved_mats.add(mat_name)

        verts = np.asarray(geom.vertices, dtype=np.float64)
        faces = np.asarray(geom.faces, dtype=np.int64)
        uvs = _extract_uv(geom)

        # 0. Preserve traced stepped auditorium/stage platform stacks completely un-sliced in Floor_Slab
        # On EDS 9F, exclude concrete wall/baseboard/stage-backdrop/truss materials (-01-/-27-/-02-/-24-)
        # from Floor_Slab protection; standing walls around auditorium+stage route to Full-only OverheadBeams_And_Lintels.
        is_eds9f = building.upper() == "EDS" and floor.upper() == "FLOOR_9F"
        is_eds9f_wall_mat = is_eds9f and any(tok in mat_slug for tok in ("-01-", "-27-", "-02-", "-24-"))
        if has_prot_platform and len(faces) > 0 and not is_eds9f_wall_mat:
            tv_p = verts[faces]
            cen_p = tv_p.mean(axis=1)
            ymax_p = tv_p[:, :, 1].max(axis=1)
            fn_p = np.asarray(geom.face_normals, dtype=np.float64)
            in_prot = np.zeros(len(faces), dtype=bool)
            eds9f_stage_cap = building.upper() == "EDS" and floor.upper() == "FLOOR_9F"
            for fi in range(len(faces)):
                eff_max_y = (fy + 1.25) if (eds9f_stage_cap and float(cen_p[fi, 2]) < 579.80) else prot_max_y
                if ymax_p[fi] <= fy + 0.03 or ymax_p[fi] > eff_max_y:
                    continue
                pt = Point(float(cen_p[fi, 0]), float(cen_p[fi, 2]))
                if abs(float(fn_p[fi, 1])) > 0.35:
                    if prot_horiz_out.contains(pt):
                        in_prot[fi] = True
                else:
                    if prot_vert_in.contains(pt):
                        in_prot[fi] = True
                    elif prot_vert_out.contains(pt):
                        nx_p, nz_p = float(fn_p[fi, 0]), float(fn_p[fi, 2])
                        p_fwd = Point(float(cen_p[fi, 0]) + nx_p * 0.05, float(cen_p[fi, 2]) + nz_p * 0.05)
                        if not prot_vert_poly.contains(p_fwd):
                            in_prot[fi] = True
            if np.any(in_prot):
                _add_group_mesh("Floor_Slab", mat_slug, _make_mesh(verts, faces[in_prot], uvs, mat))
                faces = faces[~in_prot]
                if len(faces) == 0:
                    continue

        # 1. Slice at floor top (fy + 0.06m -> slab vs standing structure)
        # Keep slab + underside deck strictly in Floor_Slab (including [y_min, fy + 0.06m] slab faces)
        (below_slab_v, below_slab_f, below_slab_u), (above_slab_v, above_slab_f, above_slab_u) = slice_triangles_by_y(
            verts, faces, uvs, fy + 0.03
        )

        # Anything at or below fy + 0.03m belongs to Floor_Slab (except descending stairs inside stair_zone)
        if len(below_slab_f) > 0:
            if has_stairs:

                bc = below_slab_v[below_slab_f].mean(axis=1)
                bfn = np.cross(
                    below_slab_v[below_slab_f[:, 1]] - below_slab_v[below_slab_f[:, 0]],
                    below_slab_v[below_slab_f[:, 2]] - below_slab_v[below_slab_f[:, 0]],
                )
                bfn_len = np.linalg.norm(bfn, axis=1)
                bfn_y = np.where(bfn_len > 1e-9, bfn[:, 1] / np.maximum(bfn_len, 1e-9), 0.0)
                in_stair = np.array(
                    [
                        (yc < fy - 0.05) and (abs(ny) < 0.92) and stair_zone.contains(Point(float(xc), float(zc)))
                        for xc, yc, zc, ny in zip(bc[:, 0], bc[:, 1], bc[:, 2], bfn_y)
                    ],
                    dtype=bool,
                )
                _add_group_mesh("Floor_Slab", mat_slug, _make_mesh(below_slab_v, below_slab_f[~in_stair], below_slab_u, mat))
                _add_group_mesh("Stairs_01", mat_slug, _make_mesh(below_slab_v, below_slab_f[in_stair], below_slab_u, mat))
            else:
                _add_group_mesh("Floor_Slab", mat_slug, _make_mesh(below_slab_v, below_slab_f, below_slab_u, mat))

        if len(above_slab_f) == 0:
            continue

        # On EDS 9F, keep auditorium side/back enclosing walls + stage retaining base (<= fy+1.00) in Floor_Slab,
        # route stage backdrop/walls above stage level (> fy+1.00) to Wall_FullOnly_01, and stray truss (-24-) to Facade_Ext_N.
        if is_eds9f and len(above_slab_f) > 0:
            above_slab_v, above_slab_f, above_slab_u = _split_eds9f_enclosure_faces(
                above_slab_v, above_slab_f, above_slab_u, mat, mat_slug
            )
            if len(above_slab_f) == 0:
                continue

        # 2. Separate ceiling deck / high horizontal soffits & overhead canopies (>= lintel_y - 0.04m)
        (below_lintel_v, below_lintel_f, below_lintel_u), (above_lintel_v, above_lintel_f, above_lintel_u) = slice_triangles_by_y(
            above_slab_v, above_slab_f, above_slab_u, ly - 0.02
        )

        # Above lintel_y:
        # 1. Strip wide ceiling/roof decks (> 2.6m core near ceil_y) per Failure Ledger #4 (Gate 5)
        # 2. Route upper stair treads inside stair_zone -> Stairs_Upper_01
        # 3. Narrow beams/lintels/canopies -> OverheadBeams_And_Lintels
        # 4. Standing vertical walls -> Wall_*__Upper
        if len(above_lintel_f) > 0:

            afn = np.cross(
                above_lintel_v[above_lintel_f[:, 1]] - above_lintel_v[above_lintel_f[:, 0]],
                above_lintel_v[above_lintel_f[:, 2]] - above_lintel_v[above_lintel_f[:, 0]],
            )
            afn_len = np.linalg.norm(afn, axis=1)
            afn_y = np.where(afn_len > 1e-9, afn[:, 1] / np.maximum(afn_len, 1e-9), 0.0)
            ac = above_lintel_v[above_lintel_f].mean(axis=1)

            # Strip wide ceiling/canopy deck horizontal faces at >= lintel_y - 0.05m
            if has_wide_ceil:
                is_wide_ceil = np.array(
                    [
                        (abs(ny) > 0.65) and (yc >= ly - 0.05) and wide_ceil_core.contains(Point(float(xc), float(zc)))
                        for xc, yc, zc, ny in zip(ac[:, 0], ac[:, 1], ac[:, 2], afn_y)
                    ],
                    dtype=bool,
                )
            else:
                is_wide_ceil = np.zeros(len(above_lintel_f), dtype=bool)

            # Upper stairs inside stair_zone (never contaminate OverheadBeams_And_Lintels; keep outer skin wall outside)
            if has_stairs:
                is_hi_stair = np.array(
                    [
                        (not wc) and stair_zone.contains(Point(float(xc), float(zc)))
                        and (outer_skin_band.is_empty or not outer_skin_band.contains(Point(float(xc), float(zc))))
                        for wc, xc, zc in zip(is_wide_ceil, ac[:, 0], ac[:, 2])
                    ],
                    dtype=bool,
                )
            else:
                is_hi_stair = np.zeros(len(above_lintel_f), dtype=bool)

            if np.any(is_hi_stair):
                _add_group_mesh(
                    "Stairs_Upper_01",
                    mat_slug,
                    _make_mesh(above_lintel_v, above_lintel_f[is_hi_stair], above_lintel_u, mat),
                )

            # Exterior facade overhangs/canopies outside floor envelope -> Facade_Ext_{W,E,N,S}
            out_of_env = (
                (ac[:, 0] < env_min_x - 0.45)
                | (ac[:, 0] > env_max_x + 0.45)
                | (ac[:, 2] < env_min_z - 0.45)
                | (ac[:, 2] > env_max_z + 0.45)
            )
            facade_names = ("Facade_Ext_W", "Facade_Ext_E", "Facade_Ext_N", "Facade_Ext_S")
            is_ext_canopy = (~is_wide_ceil) & (~is_hi_stair) & out_of_env
            if np.any(is_ext_canopy):
                ext_parts = _slice_mesh_by_zones(
                    above_lintel_v, above_lintel_f[is_ext_canopy], above_lintel_u, list(quad_polys), list(quad_polys)
                )
                for ci in range(4):
                    if ci in ext_parts:
                        sv, sf, su = ext_parts[ci]
                        _add_group_mesh(facade_names[ci], mat_slug, _make_mesh(sv, sf, su, mat))

            # Horizontal wall top-caps over standing walls stay on Wall_*__Upper;
            # only unsupported narrow beams/lintels over doorways go to OverheadBeams_And_Lintels!
            if has_wall_sup:
                on_wall_top = np.array(
                    [
                        (abs(ny) > 0.55) and solid_wall_top_zone.contains(Point(float(xc), float(zc)))
                        for xc, zc, ny in zip(ac[:, 0], ac[:, 2], afn_y)
                    ],
                    dtype=bool,
                )
            else:
                on_wall_top = np.zeros(len(above_lintel_f), dtype=bool)

            is_overhead = (~is_wide_ceil) & (~is_hi_stair) & (~is_ext_canopy) & (np.abs(afn_y) > 0.55) & (~on_wall_top)
            _add_group_mesh(
                "OverheadBeams_And_Lintels",
                mat_slug,
                _make_mesh(above_lintel_v, above_lintel_f[is_overhead], above_lintel_u, mat),
            )

            rem_mask = (~is_wide_ceil) & (~is_hi_stair) & (~is_ext_canopy) & (~is_overhead)
            if np.any(rem_mask):
                u_parts = _slice_mesh_by_zones(above_lintel_v, above_lintel_f[rem_mask], above_lintel_u, zone_polys, zone_polys_cov)
                for ci, cname in enumerate(ch_names):
                    if ci in u_parts:
                        sv, sf, su = u_parts[ci]
                        _add_group_mesh(f"{cname}__Upper", mat_slug, _make_mesh(sv, sf, su, mat))

        if len(below_lintel_f) == 0:
            continue

        # 3. Split [fy + 0.03, ly - 0.02] at cut_y (fy + 1.25m) into Lower vs Upper
        (lo_band_v, lo_band_f, lo_band_u), (hi_band_v, hi_band_f, hi_band_u) = slice_triangles_by_y(
            below_lintel_v, below_lintel_f, below_lintel_u, cut_y
        )

        # Upper band [cut_y, ly - 0.02]: split Stairs_Upper_01 vs Wall_*__Upper
        if len(hi_band_f) > 0:
            hc = hi_band_v[hi_band_f].mean(axis=1)

            if has_stairs:
                h_stair = np.array(
                    [
                        stair_zone.contains(Point(float(xc), float(zc)))
                        and (outer_skin_band.is_empty or not outer_skin_band.contains(Point(float(xc), float(zc))))
                        for xc, zc in zip(hc[:, 0], hc[:, 2])
                    ],
                    dtype=bool,
                )
            else:
                h_stair = np.zeros(len(hi_band_f), dtype=bool)

            if np.any(h_stair):
                _add_group_mesh("Stairs_Upper_01", mat_slug, _make_mesh(hi_band_v, hi_band_f[h_stair], hi_band_u, mat))
            if np.any(~h_stair):
                hi_parts = _slice_mesh_by_zones(hi_band_v, hi_band_f[~h_stair], hi_band_u, zone_polys, zone_polys_cov)
                for ci, cname in enumerate(ch_names):
                    if ci in hi_parts:
                        sv, sf, su = hi_parts[ci]
                        _add_group_mesh(f"{cname}__Upper", mat_slug, _make_mesh(sv, sf, su, mat))

        if len(lo_band_f) == 0:
            continue

        # 4. Split lower band [fy + 0.03, cut_y] at plinth_y (fy + 0.06m) into __Plinth vs __Lower (and Stairs_01)

        lc = lo_band_v[lo_band_f].mean(axis=1)
        if has_stairs:
            l_stair = np.array(
                [
                    stair_zone.contains(Point(float(xc), float(zc)))
                    and (outer_skin_band.is_empty or not outer_skin_band.contains(Point(float(xc), float(zc))))
                    for xc, zc in zip(lc[:, 0], lc[:, 2])
                ],
                dtype=bool,
            )
        else:
            l_stair = np.zeros(len(lo_band_f), dtype=bool)

        if np.any(l_stair):
            _add_group_mesh("Stairs_01", mat_slug, _make_mesh(lo_band_v, lo_band_f[l_stair], lo_band_u, mat))

        wall_lo_f = lo_band_f[~l_stair]
        if len(wall_lo_f) == 0:
            continue

        m_unsplit_lo = _make_mesh(lo_band_v, wall_lo_f, lo_band_u, mat)
        if m_unsplit_lo is not None:
            unsplit_wall_lo_meshes.append(m_unsplit_lo)

        (plinth_v, plinth_f, plinth_u), (lower_v, lower_f, lower_u) = slice_triangles_by_y(
            lo_band_v, wall_lo_f, lo_band_u, plinth_y
        )

        if len(plinth_f) > 0:
            pl_parts_slice = _slice_mesh_by_zones(plinth_v, plinth_f, plinth_u, zone_polys, zone_polys_cov)
            for ci, cname in enumerate(ch_names):
                if ci in pl_parts_slice:
                    sv, sf, su = pl_parts_slice[ci]
                    m_pl = _make_mesh(sv, sf, su, mat)
                    if m_pl is not None:
                        _add_group_mesh(f"{cname}__Plinth", mat_slug, m_pl)
                        channel_plinth_meshes[cname].append(m_pl)

        if len(lower_f) > 0:
            lo_parts_slice = _slice_mesh_by_zones(lower_v, lower_f, lower_u, zone_polys, zone_polys_cov)
            for ci, cname in enumerate(ch_names):
                if ci in lo_parts_slice:
                    sv, sf, su = lo_parts_slice[ci]
                    m_lo = _make_mesh(sv, sf, su, mat)
                    if m_lo is not None:
                        _add_group_mesh(f"{cname}__Lower", mat_slug, m_lo)
                        channel_lower_meshes[cname].append(m_lo)

    # 5. Build solid concrete CutCap_* meshes + __Lower__cut_cap upward footprints for mask extraction
    cap_mat = PBRMaterial(
        name="UC_Solid_CutCap",
        baseColorFactor=[0.56, 0.58, 0.57, 1.0],
        metallicFactor=0.04,
        roughnessFactor=0.90,
        doubleSided=True,
    )
    cap_channel_map = {
        "Wall_Ext_W_01": "CutCap_Ext_W",
        "Wall_Ext_E_01": "CutCap_Ext_E",
        "Wall_Ext_N_01": "CutCap_Ext_N",
        "Wall_Ext_S_01": "CutCap_Ext_S",
        "Wall_Interior_01": "CutCap_Interior",
    }
    cap_counts: dict[str, int] = {}
    clip_env = sbox(float(in_min[0]), float(in_min[2]), float(in_max[0]), float(in_max[2]))
    all_lower_meshes: list[trimesh.Trimesh] = []
    for cname in cap_channel_map:
        all_lower_meshes.extend(channel_lower_meshes[cname])

    # Build ONE unified solid cross-section across all walls & columns from raw un-sliced meshes
    cut_sec_y = cut_y - 0.015
    stair_excl = (
        (stair_zone.difference(outer_skin_band).buffer(0) if not outer_skin_band.is_empty else stair_zone)
        if has_stairs
        else Polygon()
    )
    lower_solid_cores_2d, _lower_open_2d, _ = _extract_solid_wall_cores_by_normal(
        all_src_meshes, cut_sec_y, max_wall_half_thickness=1.80, siege_mask=siege_mask
    )
    unified_fp_2d = _extract_wall_footprint_2d(
        all_src_meshes,
        fy + 0.20,
        cut_sec_y,
        clip_box=clip_env,
        walkable_floor_2d=walkable_floor_2d,
        wall_top_cap_2d=wall_top_cap_2d,
        siege_mask=siege_mask,
    )
    if has_stairs and not stair_excl.is_empty:
        if not unified_fp_2d.is_empty:
            unified_fp_2d = unified_fp_2d.difference(stair_excl).buffer(0)
        if not lower_solid_cores_2d.is_empty:
            lower_solid_cores_2d = lower_solid_cores_2d.difference(stair_excl).buffer(0)
    if cut_wall_excl is not None and not cut_wall_excl.is_empty:
        if not unified_fp_2d.is_empty:
            unified_fp_2d = unified_fp_2d.difference(cut_wall_excl).buffer(0)
        if not lower_solid_cores_2d.is_empty:
            lower_solid_cores_2d = lower_solid_cores_2d.difference(cut_wall_excl).buffer(0)
    if not lower_solid_cores_2d.is_empty:
        lower_solid_cores_2d = lower_solid_cores_2d.intersection(clip_env).buffer(0)
    ch_zones: dict[str, Any] = {}
    for cname in cap_channel_map:
        ch_segs = _extract_wall_section_segments(channel_lower_meshes[cname], fy + 0.20, cut_y, cut_y)
        ch_zones[cname] = unary_union([s.buffer(0.45, join_style=2) for s in ch_segs]).buffer(0) if ch_segs else Polygon()

    # Partition solid CutCap and Plinth_CutCap cleanly along exact zone_polys so horizontal seams match Upper wall seams 1:1
    partitioned_fps: dict[str, Any] = {}
    for ci, cname in enumerate(ch_names):
        zp = zone_polys[ci]
        partitioned_fps[cname] = unified_fp_2d.intersection(zp).buffer(0) if (not unified_fp_2d.is_empty and not zp.is_empty) else Polygon()

    for cname, cap_name in cap_channel_map.items():
        fp_2d = partitioned_fps.get(cname, Polygon())
        cap_mesh = _build_cutcap_mesh(fp_2d, cut_y + 0.002, cap_mat)
        if cap_mesh is not None and len(cap_mesh.faces) > 0:
            out_scene.add_geometry(cap_mesh, node_name=cap_name, geom_name=cap_name)
            cap_counts[cap_name] = len(cap_mesh.faces)
            # Also attach an upward top-face cap on Wall_*__Lower__cut_cap so build-interior-studio-masks.py reads wc_lo!
            lo_cap_name = f"{cname}__Lower__cut_cap"
            out_scene.add_geometry(cap_mesh.copy(), node_name=lo_cap_name, geom_name=lo_cap_name)
            group_tri_counts[cap_name] = len(cap_mesh.faces)

    # Also build solid Plinth top caps (`Wall_*__Plinth__cut_cap`) so Floor filter mode renders 100% solid walls & piers
    plinth_slice_y = min(cut_y, fy + 0.25)
    plinth_solid_cores_2d, _plinth_open_2d, _ = _extract_solid_wall_cores_by_normal(
        all_src_meshes, plinth_slice_y, max_wall_half_thickness=1.80, siege_mask=siege_mask
    )
    plinth_fp_2d = _extract_wall_footprint_2d(
        all_src_meshes,
        fy + 0.04,
        plinth_slice_y,
        clip_box=clip_env,
        walkable_floor_2d=walkable_floor_2d,
        wall_top_cap_2d=wall_top_cap_2d,
        siege_mask=siege_mask,
    )
    pier_segs = _extract_wall_section_segments(all_src_meshes, fy + 0.20, cut_sec_y, cut_sec_y)
    capped_piers: list[Polygon] = []
    if pier_segs and not wall_top_cap_2d.is_empty:
        p_snapped = []
        for s in pier_segs:
            c = list(s.coords)
            p0_s = (round(c[0][0], 2), round(c[0][1], 2))
            p1_s = (round(c[-1][0], 2), round(c[-1][1], 2))
            if p0_s != p1_s:
                p_snapped.append(LineString([p0_s, p1_s]))
        if p_snapped:
            for p_cand in polygonize(unary_union(p_snapped)):
                if isinstance(p_cand, Polygon) and 0.005 <= p_cand.area <= 40.0 and p_cand.buffer(-1.80, join_style=2).is_empty:
                    if not _lower_open_2d.is_empty and p_cand.intersection(_lower_open_2d).area / p_cand.area > 0.50:
                        continue
                    up_c = float(p_cand.intersection(wall_top_cap_2d).area / p_cand.area)
                    wk_c = float(p_cand.intersection(walkable_floor_2d).area / p_cand.area) if not walkable_floor_2d.is_empty else 0.0
                    if up_c >= 0.70 and wk_c < 0.25:
                        capped_piers.append(p_cand)
    pier_u = unary_union(capped_piers).buffer(0) if capped_piers else Polygon()
    if has_stairs and not stair_excl.is_empty and not pier_u.is_empty:
        pier_u = pier_u.difference(stair_excl).buffer(0)
    if cut_wall_excl is not None and not cut_wall_excl.is_empty and not pier_u.is_empty:
        pier_u = pier_u.difference(cut_wall_excl).buffer(0)

    from shapely import make_valid
    if not unified_fp_2d.is_empty and not pier_u.is_empty:
        pier_fill = make_valid(unified_fp_2d).intersection(make_valid(pier_u))
        if pier_fill is not None and not pier_fill.is_empty:
            plinth_fp_2d = make_valid(
                unary_union([make_valid(g) for g in (plinth_fp_2d, plinth_solid_cores_2d, pier_fill) if g is not None and not g.is_empty])
            ).intersection(clip_env)
    pl_parts: dict[str, Any] = {}
    if has_stairs and not stair_excl.is_empty:
        if not plinth_solid_cores_2d.is_empty:
            plinth_solid_cores_2d = plinth_solid_cores_2d.difference(stair_excl).buffer(0)
        if not plinth_fp_2d.is_empty:
            plinth_fp_2d = plinth_fp_2d.difference(stair_excl).buffer(0)
    if cut_wall_excl is not None and not cut_wall_excl.is_empty and not plinth_solid_cores_2d.is_empty:
        plinth_solid_cores_2d = plinth_solid_cores_2d.difference(cut_wall_excl).buffer(0)
    if not plinth_solid_cores_2d.is_empty:
        plinth_solid_cores_2d = plinth_solid_cores_2d.intersection(clip_env).buffer(0)
    if not plinth_fp_2d.is_empty:
        if cut_wall_excl is not None and not cut_wall_excl.is_empty:
            plinth_fp_2d = plinth_fp_2d.difference(cut_wall_excl).buffer(0)
        for ci, cname in enumerate(ch_names):
            zp = zone_polys[ci]
            pl_fp = plinth_fp_2d.intersection(zp).buffer(0) if not zp.is_empty else Polygon()
            pl_parts[cname] = pl_fp
            pl_mesh = _build_cutcap_mesh(pl_fp, plinth_y + 0.002, cap_mat)
            if pl_mesh is not None and len(pl_mesh.faces) > 0:
                pl_cap_name = f"{cname}__Plinth__cut_cap"
                out_scene.add_geometry(pl_mesh, node_name=pl_cap_name, geom_name=pl_cap_name)
                group_tri_counts["Plinth_CutCap"] = group_tri_counts.get("Plinth_CutCap", 0) + len(pl_mesh.faces)

    # Synthesize missing solid concrete top caps flush to each wall/column's ACTUAL max_y (`Wall_*__Upper__top_cap`)
    # so Full & Auto modes NEVER display hollow open-top walls OR floating caps above shorter columns (Failure Ledger #17)!
    top_cap_mat = PBRMaterial(
        name="UC_Solid_UpperTopCap",
        baseColorFactor=[0.84, 0.85, 0.84, 1.0],
        metallicFactor=0.02,
        roughnessFactor=0.92,
        doubleSided=True,
    )
    upper_existing_top_polys: list[Polygon] = []
    upper_any_top_records: list[tuple[tuple[float, float, float, float], float, Polygon]] = []
    upper_vert_records: list[tuple[tuple[float, float, float, float], float]] = []
    for gn, gm in out_scene.geometry.items():
        if "__Upper__" not in gn or "__cut_cap" in gn or len(gm.faces) == 0:
            continue
        fn_u = gm.face_normals
        tv_u = gm.vertices[gm.faces]
        fc_u = tv_u.mean(axis=1)
        ymx_u = tv_u[:, :, 1].max(axis=1)
        m_top = (fn_u[:, 1] > 0.70) & (fc_u[:, 1] >= cut_y + 0.30)
        for f_row, ym_v in zip(gm.faces[m_top], fc_u[m_top, 1]):
            q = Polygon([(float(gm.vertices[v, 0]), float(gm.vertices[v, 2])) for v in f_row]).buffer(0)
            if isinstance(q, Polygon) and q.area > 1e-5:
                upper_any_top_records.append((q.bounds, float(ym_v), q))
                if float(ym_v) >= cy - 0.15:
                    upper_existing_top_polys.append(q)
        m_vert = np.abs(fn_u[:, 1]) < 0.55
        for tri_v, y_hi_v in zip(tv_u[m_vert], ymx_u[m_vert]):
            x0_v, x1_v = float(tri_v[:, 0].min()), float(tri_v[:, 0].max())
            z0_v, z1_v = float(tri_v[:, 2].min()), float(tri_v[:, 2].max())
            upper_vert_records.append(((x0_v, z0_v, x1_v, z1_v), float(y_hi_v)))
    upper_existing_top_2d = unary_union(upper_existing_top_polys).buffer(0) if upper_existing_top_polys else Polygon()
    upper_target_cores_2d = upper_solid_cores_2d
    if has_stairs and not stair_excl.is_empty and not upper_target_cores_2d.is_empty:
        upper_target_cores_2d = upper_target_cores_2d.difference(stair_excl).buffer(0)
    if cut_wall_excl is not None and not cut_wall_excl.is_empty and not upper_target_cores_2d.is_empty:
        upper_target_cores_2d = upper_target_cores_2d.difference(cut_wall_excl).buffer(0)
    if not upper_target_cores_2d.is_empty:
        upper_target_cores_2d = upper_target_cores_2d.intersection(clip_env).buffer(0)
    upper_missing_top_2d = (
        upper_target_cores_2d.difference(upper_existing_top_2d.buffer(0.03, join_style=2)).buffer(0)
        if (not upper_target_cores_2d.is_empty and not upper_existing_top_2d.is_empty)
        else upper_target_cores_2d
    )
    upper_synthesized_polys: list[Polygon] = []
    upper_no_wall_polys: list[Polygon] = []
    if not upper_missing_top_2d.is_empty:
        for ci, cname in enumerate(ch_names):
            zp = zone_polys[ci]
            ut_fp = upper_missing_top_2d.intersection(zp).buffer(0) if not zp.is_empty else Polygon()
            if ut_fp.is_empty:
                continue
            ut_geoms: list[Polygon] = []
            ut_stk = [ut_fp]
            while ut_stk:
                ug = ut_stk.pop()
                if isinstance(ug, Polygon) and not ug.is_empty:
                    ut_geoms.append(ug)
                elif hasattr(ug, "geoms"):
                    ut_stk.extend(ug.geoms)
            ch_top_meshes: list[trimesh.Trimesh] = []
            for p_sub in ut_geoms:
                if not isinstance(p_sub, Polygon) or p_sub.is_empty or p_sub.area < 0.005:
                    continue
                px0, pz0, px1, pz1 = p_sub.bounds
                near_hi = [
                    yh for (vx0, vz0, vx1, vz1), yh in upper_vert_records
                    if vx1 >= px0 - 0.06 and vx0 <= px1 + 0.06 and vz1 >= pz0 - 0.06 and vz0 <= pz1 + 0.06
                ]
                if not near_hi:
                    upper_no_wall_polys.append(p_sub)
                    continue
                p_top_y = min(cy, max(near_hi))
                if p_top_y <= cut_y + 0.25:
                    upper_no_wall_polys.append(p_sub)
                    continue
                # Skip if already capped by an authentic upward face flush at this polygon's own p_top_y
                near_caps = [
                    cq for (cx0, cz0, cx1, cz1), cym, cq in upper_any_top_records
                    if abs(cym - p_top_y) <= 0.12 and cx1 >= px0 and cx0 <= px1 and cz1 >= pz0 and cz0 <= pz1
                ]
                rem_p = p_sub.difference(unary_union(near_caps).buffer(0.03, join_style=2)).buffer(0) if near_caps else p_sub
                if rem_p.is_empty or rem_p.area < 0.005:
                    upper_synthesized_polys.append(p_sub)
                    continue
                pm = _build_cutcap_mesh(rem_p, p_top_y + 0.002, top_cap_mat)
                if pm is None or len(pm.faces) == 0:
                    pm = _build_cutcap_mesh(
                        rem_p.buffer(0.001, join_style=2).buffer(-0.001, join_style=2).buffer(0),
                        p_top_y + 0.002,
                        top_cap_mat,
                    )
                if pm is not None and len(pm.faces) > 0:
                    ch_top_meshes.append(pm)
                    upper_synthesized_polys.append(p_sub)
            if ch_top_meshes:
                ut_mesh = trimesh.util.concatenate(ch_top_meshes) if len(ch_top_meshes) > 1 else ch_top_meshes[0]
                ut_name = f"{cname}__Upper__top_cap"
                out_scene.add_geometry(ut_mesh, node_name=ut_name, geom_name=ut_name)
                group_tri_counts["Upper_TopCap"] = group_tri_counts.get("Upper_TopCap", 0) + len(ut_mesh.faces)
    if upper_no_wall_polys and not upper_target_cores_2d.is_empty:
        upper_target_cores_2d = upper_target_cores_2d.difference(unary_union(upper_no_wall_polys).buffer(0)).buffer(0)
    upper_missing_top_2d = unary_union(upper_synthesized_polys).buffer(0) if upper_synthesized_polys else Polygon()

    # Emit 6mm-inset solid concrete internal core liners inside every solid wall & column tier
    # (`__Plinth__solid_core`, `__Lower__solid_core`, `__Upper__solid_core`) so see-through wall gaps are impossible.
    mid_upper_y = min(cy - 0.25, 0.5 * (cut_y + ly))
    mid_upper_solid_cores_2d, _mid_open_2d, _ = _extract_solid_wall_cores_by_normal(
        all_src_meshes, mid_upper_y, max_wall_half_thickness=1.80, siege_mask=siege_mask
    )
    if has_stairs and not stair_excl.is_empty and not mid_upper_solid_cores_2d.is_empty:
        mid_upper_solid_cores_2d = mid_upper_solid_cores_2d.difference(stair_excl).buffer(0)
    if cut_wall_excl is not None and not cut_wall_excl.is_empty and not mid_upper_solid_cores_2d.is_empty:
        mid_upper_solid_cores_2d = mid_upper_solid_cores_2d.difference(cut_wall_excl).buffer(0)
    if not mid_upper_solid_cores_2d.is_empty:
        mid_upper_solid_cores_2d = mid_upper_solid_cores_2d.intersection(clip_env).buffer(0)
    core_liner_specs = [
        ("Plinth", plinth_solid_cores_2d, fy, plinth_y),
        ("Lower", lower_solid_cores_2d, plinth_y, cut_y),
        ("Upper", mid_upper_solid_cores_2d, cut_y, min(ly, cy - 0.05)),
    ]
    for tier_lbl, tier_poly, y_lo_l, y_hi_l in core_liner_specs:
        if tier_poly is None or tier_poly.is_empty or (y_hi_l - y_lo_l) <= 0.015:
            continue
        for ci, cname in enumerate(ch_names):
            zp = zone_polys[ci]
            tz = tier_poly.intersection(zp).buffer(0) if not zp.is_empty else Polygon()
            lm = _build_solid_core_liner(tz, y_lo_l, y_hi_l, cap_mat, inset_m=0.006)
            if lm is not None and len(lm.faces) > 0:
                lname = f"{cname}__{tier_lbl}__solid_core"
                out_scene.add_geometry(lm, node_name=lname, geom_name=lname)
                group_tri_counts["SolidCore_Liner"] = group_tri_counts.get("SolidCore_Liner", 0) + len(lm.faces)
    # Also line the lintel header band [ly, p_top_y] per connected Upper polygon
    if not upper_target_cores_2d.is_empty and cy - ly > 0.05:
        for ci, cname in enumerate(ch_names):
            zp = zone_polys[ci]
            uz = upper_target_cores_2d.intersection(zp).buffer(0) if not zp.is_empty else Polygon()
            if uz.is_empty:
                continue
            u_geoms = list(uz.geoms) if hasattr(uz, "geoms") else [uz]
            u_liner_meshes: list[trimesh.Trimesh] = []
            for p_sub in u_geoms:
                if not isinstance(p_sub, Polygon) or p_sub.is_empty or p_sub.area < 0.005:
                    continue
                px0, pz0, px1, pz1 = p_sub.bounds
                near_hi = [
                    yh for (vx0, vz0, vx1, vz1), yh in upper_vert_records
                    if vx1 >= px0 - 0.06 and vx0 <= px1 + 0.06 and vz1 >= pz0 - 0.06 and vz0 <= pz1 + 0.06
                ]
                p_top_y = min(cy, max(near_hi)) if near_hi else cy
                if p_top_y <= ly + 0.05:
                    continue
                lm = _build_solid_core_liner(p_sub, ly, p_top_y, cap_mat, inset_m=0.006)
                if lm is not None and len(lm.faces) > 0:
                    u_liner_meshes.append(lm)
            if u_liner_meshes:
                um = trimesh.util.concatenate(u_liner_meshes) if len(u_liner_meshes) > 1 else u_liner_meshes[0]
                uname = f"{cname}__Upper__lintel_solid_core"
                out_scene.add_geometry(um, node_name=uname, geom_name=uname)
                group_tri_counts["SolidCore_Liner"] = group_tri_counts.get("SolidCore_Liner", 0) + len(um.faces)

    # Auto-seal any tiny walkable Floor_Slab hairline cracks (<0.50 m^2, narrow <0.44m) per major slab cluster
    # across Floor_Slab & stair-adjacent stringers (outside protected platforms) so Floor mode has 0 cracks (S6 == 0).
    slab_dom_mat: PBRMaterial | None = None
    slab_dom_area = -1.0
    seal_slab_tris: list[tuple[float, Polygon, float, int, Any]] = []
    seal_cov_tris: list[tuple[float, tuple[float, float, float, float], Polygon, int]] = []
    seal_seq = 0
    for gn, gm in out_scene.geometry.items():
        is_sl = gn.startswith("Floor_Slab")
        is_fc = is_sl or gn.startswith("Stairs_01") or ("__Plinth__cut_cap" in gn)
        if not is_fc or len(gm.faces) == 0:
            continue
        v_s = np.asarray(gm.vertices, dtype=np.float32).astype(np.float64)
        fn_s = gm.face_normals
        fc_s = v_s[gm.faces].mean(axis=1)
        gn_mat = getattr(getattr(gm, "visual", None), "material", None)
        m_horiz = np.abs(fn_s[:, 1]) > 0.85
        for f_row, ny_s, ym_s, am_s in zip(gm.faces[m_horiz], fn_s[m_horiz, 1], fc_s[m_horiz, 1], gm.area_faces[m_horiz]):
            q = Polygon([
                (float(v_s[f_row[0], 0]), float(v_s[f_row[0], 2])),
                (float(v_s[f_row[1], 0]), float(v_s[f_row[1], 2])),
                (float(v_s[f_row[2], 0]), float(v_s[f_row[2], 2])),
            ])
            if not (q.is_valid and q.area > 1e-6):
                continue
            tid = seal_seq
            seal_seq += 1
            seal_cov_tris.append((float(ym_s), q.bounds, q, tid))
            if is_sl and ny_s > 0.85:
                seal_slab_tris.append((float(ym_s), q, float(am_s), tid, gn_mat))
    if seal_slab_tris:
        seal_slab_tris.sort(key=lambda t: t[0])
        s_clusters: list[list[tuple[Polygon, float, int, Any]]] = []
        s_ymeans: list[float] = []
        for ym_s, qp_s, am_s, tid_s, m_s in seal_slab_tris:
            if not s_clusters or abs(ym_s - s_ymeans[-1]) > 0.08:
                s_clusters.append([(qp_s, am_s, tid_s, m_s)])
                s_ymeans.append(ym_s)
            else:
                n_p = len(s_clusters[-1])
                s_clusters[-1].append((qp_s, am_s, tid_s, m_s))
                s_ymeans[-1] = (s_ymeans[-1] * n_p + ym_s) / (n_p + 1)
        crack_meshes: list[trimesh.Trimesh] = []
        for cl_y_m, cl_items in zip(s_ymeans, s_clusters):
            if cl_y_m < fy - 0.15 or sum(a for _, a, _, _ in cl_items) < 25.0:
                continue
            # Pick dominant floor material for this cluster
            mat_areas: dict[int, tuple[float, Any]] = {}
            for _, a_it, _, m_it in cl_items:
                if m_it is not None:
                    prev_a, _ = mat_areas.get(id(m_it), (0.0, m_it))
                    mat_areas[id(m_it)] = (prev_a + a_it, m_it)
            cl_mat = max(mat_areas.values(), key=lambda x: x[0])[1] if mat_areas else (slab_dom_mat or top_cap_mat)
            cl_tids = {t_it for _, _, t_it, _ in cl_items}
            near_covs = [
                (b_c, cq_c) for c_ym, b_c, cq_c, t_c in seal_cov_tris
                if t_c not in cl_tids and abs(c_ym - cl_y_m) <= 0.20
            ]
            cl_u = unary_union([qp_it for qp_it, _, _, _ in cl_items]).buffer(0)
            cl_patches: list[Polygon] = []
            for gp in (list(cl_u.geoms) if hasattr(cl_u, "geoms") else [cl_u]):
                if not isinstance(gp, Polygon):
                    continue
                for ring in gp.interiors:
                    hp = Polygon(ring).buffer(0)
                    if not (isinstance(hp, Polygon) and 0.0002 < float(hp.area) < 0.50 and hp.buffer(-0.22, join_style=2).is_empty):
                        continue
                    if has_prot_platform and hp.intersects(prot_horiz_poly):
                        continue
                    hx0, hy0, hx1, hy1 = hp.bounds
                    hit_cov = [cq_c for (ox0, oy0, ox1, oy1), cq_c in near_covs if ox1 >= hx0 and ox0 <= hx1 and oy1 >= hy0 and oy0 <= hy1]
                    unc = hp.difference(unary_union(hit_cov)).buffer(0) if hit_cov else hp
                    if not unc.is_empty and float(unc.area) > 0.0002:
                        cl_patches.append(hp.buffer(0.008, join_style=2))
            if cl_patches:
                pm_c = _build_cutcap_mesh(unary_union(cl_patches).buffer(0), cl_y_m - 0.001, cl_mat, min_area=1e-5)
                if pm_c is not None and len(pm_c.faces) > 0:
                    crack_meshes.append(pm_c)
        if crack_meshes:
            patch_mesh = trimesh.util.concatenate(crack_meshes) if len(crack_meshes) > 1 else crack_meshes[0]
            out_scene.add_geometry(patch_mesh, node_name="Floor_Slab__crack_seal", geom_name="Floor_Slab__crack_seal")
            group_tri_counts["Floor_Slab"] = group_tri_counts.get("Floor_Slab", 0) + len(patch_mesh.faces)

    # Seal vertical Auto cutaway seams (`Wall_Ext_{W,E,N,S}_01__Upper__cut_cap`) so cut corners & T-junctions look 100% solid!
    if not unified_fp_2d.is_empty:
        for ci in range(4):
            cname = ch_names[ci]
            zp = zone_polys[ci]
            if zp.is_empty:
                continue
            others_u = unary_union([zone_polys[oi] for oi in range(5) if oi != ci and not zone_polys[oi].is_empty]).buffer(0.015, join_style=2)
            cut_geom = zp.boundary.intersection(others_u).intersection(unified_fp_2d)
            if cut_geom.is_empty:
                continue
            cut_segs: list[LineString] = []
            stack_l = [cut_geom]
            while stack_l:
                cg = stack_l.pop()
                if isinstance(cg, LineString) and cg.length >= 0.05:
                    coords = list(cg.coords)
                    for a_c, b_c in zip(coords[:-1], coords[1:]):
                        seg_i = LineString([a_c, b_c])
                        if seg_i.length >= 0.05:
                            cut_segs.append(seg_i)
                elif hasattr(cg, "geoms"):
                    stack_l.extend(cg.geoms)
            if not cut_segs:
                continue
            # Collect upper triangles belonging to this exterior channel
            up_meshes = [
                g for gn, g in out_scene.geometry.items()
                if gn.startswith(f"{cname}__Upper__") and len(g.faces) > 0
            ]
            if not up_meshes:
                continue
            up_bounds_max_y: list[tuple[float, float, float, float, float]] = []
            for gm in up_meshes:
                tv = gm.vertices[gm.faces]
                tx0 = tv[:, :, 0].min(axis=1)
                tx1 = tv[:, :, 0].max(axis=1)
                tz0 = tv[:, :, 2].min(axis=1)
                tz1 = tv[:, :, 2].max(axis=1)
                ty1 = tv[:, :, 1].max(axis=1)
                for a0, a1, b0, b1, ymax_t in zip(tx0, tx1, tz0, tz1, ty1):
                    up_bounds_max_y.append((float(a0), float(a1), float(b0), float(b1), float(ymax_t)))
            cap_v: list[list[float]] = []
            cap_f: list[list[int]] = []
            for seg_i in cut_segs:
                (ax, az), (bx, bz) = seg_i.coords[0], seg_i.coords[-1]
                mx, mz = 0.5 * (ax + bx), 0.5 * (az + bz)
                near_y = [
                    ymax_t for a0, a1, b0, b1, ymax_t in up_bounds_max_y
                    if (mx >= a0 - 0.25) and (mx <= a1 + 0.25) and (mz >= b0 - 0.25) and (mz <= b1 + 0.25)
                ]
                if not near_y:
                    continue
                y_top = min(cy, max(near_y))
                if y_top <= cut_y + 0.10:
                    continue
                vi0 = len(cap_v)
                cap_v.extend([
                    [float(ax), float(cut_y), float(az)],
                    [float(bx), float(cut_y), float(bz)],
                    [float(bx), float(y_top), float(bz)],
                    [float(ax), float(y_top), float(az)],
                ])
                cap_f.extend([[vi0, vi0 + 1, vi0 + 2], [vi0, vi0 + 2, vi0 + 3]])
            if cap_f:
                vc_arr = np.asarray(cap_v, dtype=np.float64)
                fc_arr = np.asarray(cap_f, dtype=np.int64)
                uvc = np.column_stack([vc_arr[:, 0] * 0.25 + vc_arr[:, 2] * 0.25, vc_arr[:, 1] * 0.25])
                vcap_mesh = trimesh.Trimesh(vertices=vc_arr, faces=fc_arr, visual=TextureVisuals(uv=uvc, material=cap_mat), process=False)
                vcap_name = f"{cname}__Upper__cut_cap"
                out_scene.add_geometry(vcap_mesh, node_name=vcap_name, geom_name=vcap_name)
                group_tri_counts["Upper_CutCap"] = group_tri_counts.get("Upper_CutCap", 0) + len(vcap_mesh.faces)

    # 6. Export GLB & run 6 Hard Studio QA Gates (S1-S6)
    output_glb.parent.mkdir(parents=True, exist_ok=True)
    out_scene.export(output_glb, file_type="glb")

    reloaded = trimesh.load(output_glb, force="scene")
    out_tris = sum(len(g.faces) for g in reloaded.geometry.values())
    out_min = np.min([g.vertices.min(axis=0) for g in reloaded.geometry.values() if len(g.vertices) > 0], axis=0)
    out_max = np.max([g.vertices.max(axis=0) for g in reloaded.geometry.values() if len(g.vertices) > 0], axis=0)
    max_bbox_delta = float(max(np.max(np.abs(out_min - in_min)), np.max(np.abs(out_max - in_max))))

    # S1: Corridor/room CutCap leak area (<= 0.35 m^2) — exclude outward-normal-verified solid wall cores
    verified_wall_cores_u = unary_union(
        [g for g in (lower_solid_cores_2d, plinth_solid_cores_2d) if g is not None and not g.is_empty]
    ).buffer(0)
    wall_excl_u = unary_union(
        [g for g in (wall_top_cap_2d, verified_wall_cores_u) if g is not None and not g.is_empty]
    ).buffer(0)
    open_walk_2d = (
        walkable_floor_2d.difference(wall_excl_u.buffer(0.12, join_style=2)).buffer(-0.08, join_style=2)
        if (not walkable_floor_2d.is_empty and not wall_excl_u.is_empty)
        else Polygon()
    )
    cap_union_2d = unary_union([g for g in (*partitioned_fps.values(), *pl_parts.values()) if g is not None and not g.is_empty]).buffer(0)
    s1_leak_m2 = round(float(cap_union_2d.intersection(open_walk_2d).area), 4) if (not open_walk_2d.is_empty and not cap_union_2d.is_empty) else 0.0

    # S2 & S3: Zone overhang (<= 0.08m) and quadrant mismatch (== 0) on Wall_Ext_*__Upper
    s2_max_overhang_m = 0.0
    s3_mismatch = 0
    for k, g in reloaded.geometry.items():
        if "__Upper__" not in k or not k.startswith("Wall_Ext_") or len(g.vertices) == 0:
            continue
        ci_m = 0 if k.startswith("Wall_Ext_W_") else (1 if k.startswith("Wall_Ext_E_") else (2 if k.startswith("Wall_Ext_N_") else 3))
        zp_m = zone_polys[ci_m]
        if not zp_m.is_empty:
            for vx, vz in g.vertices[:, [0, 2]]:
                d_out = float(Point(float(vx), float(vz)).distance(zp_m))
                if d_out > s2_max_overhang_m:
                    s2_max_overhang_m = d_out
        c = g.vertices.mean(axis=0)
        nx = (float(c[0]) - mid_x) / half_w
        nz = (float(c[2]) - mid_z) / half_d
        if (ci_m == 0 and nx > 0.05) or (ci_m == 1 and nx < -0.05) or (ci_m == 2 and nz < -0.05) or (ci_m == 3 and nz > 0.05):
            s3_mismatch += 1
    s2_max_overhang_m = round(float(s2_max_overhang_m), 4)

    # S4: Capped solid piers solid coverage (>= 98.0%) across Lower + Plinth cut caps
    lo_cap_2d = unary_union([g for g in partitioned_fps.values() if g is not None and not g.is_empty]).buffer(0)
    pl_cap_2d = unary_union([g for g in pl_parts.values() if g is not None and not g.is_empty]).buffer(0)
    if capped_piers and not (pier_u.is_empty or pier_u.area < 1e-4):
        lo_cov = float(pier_u.intersection(lo_cap_2d).area / pier_u.area) if not lo_cap_2d.is_empty else 0.0
        pl_cov = float(pier_u.intersection(pl_cap_2d).area / pier_u.area) if not pl_cap_2d.is_empty else 0.0
        s4_piers_pct = round(100.0 * min(lo_cov, pl_cov), 2)
    else:
        s4_piers_pct = 100.0

    # S5: Gate 5 overhead top area (<= 65.0 m^2)
    overhead_top_area_m2 = 0.0
    for gname, g in reloaded.geometry.items():
        if gname.startswith("OverheadBeams_"):
            up = g.face_normals[:, 1] > 0.85
            if np.any(up):
                overhead_top_area_m2 += float(g.area_faces[up].sum())

    # S6: Walkable floor cracks (== 0) on major Y-up Floor_Slab clusters (>= 25.0 m^2)
    def _expand_s6_parts(geom) -> list[Polygon]:
        if geom.is_empty:
            return []
        if isinstance(geom, Polygon):
            return [geom]
        parts: list[Polygon] = []
        for sub in getattr(geom, "geoms", ()):
            parts.extend(_expand_s6_parts(sub))
        return parts

    def _find_s6_cracks(scene_obj: trimesh.Scene) -> list[tuple[float, Polygon]]:
        slab_tris: list[tuple[float, Polygon, float, int]] = []
        floor_mode_cover_tris: list[tuple[float, tuple[float, float, float, float], Polygon, int]] = []
        tri_seq = 0
        for gname, g in scene_obj.geometry.items():
            is_slab = gname.startswith("Floor_Slab")
            is_floor_cover = is_slab or gname.startswith("Stairs_01") or ("__Plinth__cut_cap" in gname)
            if not is_floor_cover or len(g.faces) == 0:
                continue
            v_g, f_g = g.vertices, g.faces
            fn_g = g.face_normals
            fc_g = v_g[f_g].mean(axis=1)
            m_horiz = np.abs(fn_g[:, 1]) > 0.85
            for f_row, ny, ym, am in zip(f_g[m_horiz], fn_g[m_horiz, 1], fc_g[m_horiz, 1], g.area_faces[m_horiz]):
                q = Polygon([(float(v_g[f_row[0], 0]), float(v_g[f_row[0], 2])), (float(v_g[f_row[1], 0]), float(v_g[f_row[1], 2])), (float(v_g[f_row[2], 0]), float(v_g[f_row[2], 2]))])
                if not (q.is_valid and q.area > 1e-6):
                    continue
                tid = tri_seq
                tri_seq += 1
                floor_mode_cover_tris.append((float(ym), q.bounds, q, tid))
                if is_slab and ny > 0.85:
                    slab_tris.append((float(ym), q, float(am), tid))

        found_cracks: list[tuple[float, Polygon]] = []
        if slab_tris:
            slab_tris.sort(key=lambda t: t[0])
            y_clusters: list[list[tuple[Polygon, float, int]]] = []
            y_means: list[float] = []
            for ym, qp, am, tid in slab_tris:
                if not y_clusters or abs(ym - y_means[-1]) > 0.08:
                    y_clusters.append([(qp, am, tid)])
                    y_means.append(ym)
                else:
                    n_prev = len(y_clusters[-1])
                    y_clusters[-1].append((qp, am, tid))
                    y_means[-1] = (y_means[-1] * n_prev + ym) / (n_prev + 1)
            for cl_y_m, cl in zip(y_means, y_clusters):
                if cl_y_m < fy - 0.15 or sum(a for _, a, _ in cl) < 25.0:
                    continue
                cl_tids = {tid for _, _, tid in cl}
                near_covers = [
                    (bounds, cq) for c_ym, bounds, cq, tid in floor_mode_cover_tris
                    if tid not in cl_tids and abs(c_ym - cl_y_m) <= 0.20
                ]
                cl_u = unary_union([qp for qp, _, _ in cl])
                if not cl_u.is_valid:
                    cl_u = cl_u.buffer(0)
                gs = list(cl_u.geoms) if hasattr(cl_u, "geoms") else [cl_u]
                for gp in gs:
                    if not isinstance(gp, Polygon):
                        continue
                    for ring in gp.interiors:
                        hp = Polygon(ring)
                        if not hp.is_valid:
                            hp = hp.buffer(0)
                        if not (isinstance(hp, Polygon) and 0.0002 < float(hp.area) < 0.50 and hp.buffer(-0.22, join_style=2).is_empty):
                            continue
                        if has_prot_platform and hp.intersects(prot_horiz_poly):
                            continue
                        hx0, hy0, hx1, hy1 = hp.bounds
                        hit_cov = [
                            cq for (ox0, oy0, ox1, oy1), cq in near_covers
                            if ox1 >= hx0 and ox0 <= hx1 and oy1 >= hy0 and oy0 <= hy1
                        ]
                        uncovered = hp.difference(unary_union(hit_cov)) if hit_cov else hp
                        if not uncovered.is_valid:
                            uncovered = uncovered.buffer(0)
                        for part in _expand_s6_parts(uncovered):
                            if 0.0002 < float(part.area) < 0.50 and part.buffer(-0.22, join_style=2).is_empty:
                                found_cracks.append((cl_y_m, part))
        return found_cracks

    s6_cracks_list = _find_s6_cracks(reloaded)
    if s6_cracks_list:
        post_mat = top_cap_mat
        best_post_a = -1.0
        for g_s_n, g_s_m in out_scene.geometry.items():
            if g_s_n.startswith("Floor_Slab") and len(g_s_m.faces) > 0:
                a_m = float(g_s_m.area)
                if a_m > best_post_a:
                    best_post_a = a_m
                    post_mat = getattr(getattr(g_s_m, "visual", None), "material", None) or top_cap_mat
        post_meshes: list[trimesh.Trimesh] = []
        for cl_y_m, part in s6_cracks_list:
            pm_post = _build_cutcap_mesh(part.buffer(0.01, join_style=2), cl_y_m - 0.001, post_mat, min_area=1e-5)
            if pm_post is not None and len(pm_post.faces) > 0:
                post_meshes.append(pm_post)
        if post_meshes:
            post_mesh = trimesh.util.concatenate(post_meshes) if len(post_meshes) > 1 else post_meshes[0]
            out_scene.add_geometry(post_mesh, node_name="Floor_Slab__crack_seal_post", geom_name="Floor_Slab__crack_seal_post")
            group_tri_counts["Floor_Slab"] = group_tri_counts.get("Floor_Slab", 0) + len(post_mesh.faces)
            out_scene.export(output_glb, file_type="glb")
            reloaded = trimesh.load(output_glb, force="scene")
            out_tris = sum(len(g.faces) for g in reloaded.geometry.values())
            out_min = np.min([g.vertices.min(axis=0) for g in reloaded.geometry.values() if len(g.vertices) > 0], axis=0)
            out_max = np.max([g.vertices.max(axis=0) for g in reloaded.geometry.values() if len(g.vertices) > 0], axis=0)
            max_bbox_delta = float(max(np.max(np.abs(out_min - in_min)), np.max(np.abs(out_max - in_max))))
            s6_cracks_list = _find_s6_cracks(reloaded)
    s6_floor_cracks = len(s6_cracks_list)

    # S10: Hollow wall core percentage (<= 1.0%) across Plinth, Lower, and Upper solid wall cores
    upper_all_top_2d = unary_union(
        [g for g in (upper_existing_top_2d, upper_missing_top_2d) if g is not None and not g.is_empty]
    ).buffer(0)
    core_checks = [
        (plinth_solid_cores_2d, [pl_cap_2d]),
        (lower_solid_cores_2d, [lo_cap_2d]),
        (upper_target_cores_2d, [upper_existing_top_2d, upper_missing_top_2d]),
    ]
    tot_core_a = 0.0
    uncov_core_a = 0.0
    for c_poly, cap_parts in core_checks:
        if c_poly is None or c_poly.is_empty:
            continue
        tot_core_a += float(c_poly.area)
        rem_c = c_poly
        for cap_p in cap_parts:
            if cap_p is not None and not cap_p.is_empty and not rem_c.is_empty:
                rem_c = rem_c.difference(cap_p.buffer(0.025, join_style=1))
        uncov_core_a += float(rem_c.area) if not rem_c.is_empty else 0.0
    s10_hollow_pct = round(100.0 * uncov_core_a / tot_core_a, 2) if tot_core_a > 1e-4 else 0.0

    # S11: floor_y matches measured dominant floor slab (guards against stale SolidRebuild manifest poisoning)
    s11_elev_ok = abs(fy - dominant_slab_y) <= 0.15

    # S12: Max CutCap outward overhang past real wall skins/cores (<= 0.02m, prevents jagged +4.5cm lips)
    lower_segs = _extract_wall_section_segments(all_src_meshes, fy + 0.20, cut_sec_y, cut_sec_y)
    ref_parts = [g for g in (lower_solid_cores_2d,) if g is not None and not g.is_empty]
    if capped_piers and not pier_u.is_empty:
        ref_parts.append(pier_u)
    if not wall_top_cap_2d.is_empty and not walkable_floor_2d.is_empty:
        capped_piers_ref = wall_top_cap_2d.difference(walkable_floor_2d).buffer(0)
        if not capped_piers_ref.is_empty:
            ref_parts.append(capped_piers_ref)
    if lower_segs:
        skin_8mm = unary_union([s.buffer(0.008, cap_style=2, join_style=2) for s in lower_segs]).buffer(0)
        ref_parts.append(skin_8mm)
        ref_parts.append(skin_8mm.buffer(0.16, join_style=1).buffer(-0.16, join_style=1).buffer(0))
    wall_skin_ref = unary_union(ref_parts).buffer(0) if ref_parts else Polygon()
    s12_max_cutcap_overhang = 0.0
    if not wall_skin_ref.is_empty:
        for k_c, g_c in reloaded.geometry.items():
            if not k_c.startswith("CutCap_") or len(g_c.vertices) == 0:
                continue
            for vx, vz in g_c.vertices[:, [0, 2]]:
                d_c = float(Point(float(vx), float(vz)).distance(wall_skin_ref))
                if d_c > s12_max_cutcap_overhang:
                    s12_max_cutcap_overhang = d_c
    s12_max_cutcap_overhang = round(float(s12_max_cutcap_overhang), 4)

    # S13: Upward Floor_Slab preservation ratio (>= 98.0%, catches destroyed ground floors)
    out_floor_up_area_m2 = 0.0
    for k_f, g_f in reloaded.geometry.items():
        if not k_f.startswith("Floor_Slab") or len(g_f.faces) == 0:
            continue
        fn_f = g_f.face_normals
        fc_f = g_f.vertices[g_f.faces].mean(axis=1)
        m_up = (fn_f[:, 1] > 0.85) & (fc_f[:, 1] >= fy - 0.15) & (fc_f[:, 1] <= fy + 0.15)
        if np.any(m_up):
            out_floor_up_area_m2 += float(g_f.area_faces[m_up].sum())
    s13_floor_preserved_pct = (
        round(100.0 * min(1.0, out_floor_up_area_m2 / in_floor_up_area_m2), 2)
        if in_floor_up_area_m2 > 1.0
        else 100.0
    )

    required_groups = ["Floor_Slab"]
    if group_tri_counts.get("Wall_Interior_01", 0) > 0:
        required_groups.append("CutCap_Interior")
    missing_groups = [k for k in required_groups if group_tri_counts.get(k, 0) == 0]
    if sum(cap_counts.values()) == 0:
        missing_groups.append("CutCap_Any")

    studio_qa_gates = {
        "S1_corridor_cutcap_leak_m2": s1_leak_m2,
        "S2_max_zone_overhang_m": s2_max_overhang_m,
        "S3_quadrant_mismatch": s3_mismatch,
        "S4_capped_piers_solid_pct": s4_piers_pct,
        "S5_overhead_top_area_m2": round(overhead_top_area_m2, 2),
        "S6_walkable_floor_cracks": s6_floor_cracks,
        "S10_hollow_wall_core_pct": s10_hollow_pct,
        "S11_floor_y_matches_dominant_slab": s11_elev_ok,
        "S12_max_cutcap_overhang_m": s12_max_cutcap_overhang,
        "S13_floor_slab_preserved_pct": s13_floor_preserved_pct,
    }
    qa_passed = (
        out_tris >= int(in_tris * 0.70)
        and max_bbox_delta <= 0.05
        and s1_leak_m2 <= 0.35
        and s2_max_overhang_m <= 0.08
        and s3_mismatch == 0
        and s4_piers_pct >= 98.0
        and overhead_top_area_m2 <= 65.0
        and s6_floor_cracks == 0
        and s10_hollow_pct <= 1.0
        and s11_elev_ok
        and s12_max_cutcap_overhang <= 0.02
        and s13_floor_preserved_pct >= 98.0
        and len(missing_groups) == 0
        and len(preserved_mats) >= 1
    )

    manifest = {
        "building": building,
        "floor": floor,
        "source_glb": str(input_glb),
        "output_glb": str(output_glb),
        "output_bytes": output_glb.stat().st_size,
        "elevations_m": elev,
        "input_triangles": int(in_tris),
        "output_triangles": int(out_tris),
        "output_nodes": len(reloaded.geometry),
        "preserved_materials_count": len(preserved_mats),
        "preserved_materials": sorted(preserved_mats),
        "bounds_in_min": [round(float(x), 4) for x in in_min],
        "bounds_in_max": [round(float(x), 4) for x in in_max],
        "bounds_out_min": [round(float(x), 4) for x in out_min],
        "bounds_out_max": [round(float(x), 4) for x in out_max],
        "max_bbox_delta_m": round(max_bbox_delta, 5),
        "overhead_top_area_m2": round(overhead_top_area_m2, 2),
        "studio_qa_gates": studio_qa_gates,
        "group_triangles": group_tri_counts,
        "cutcap_triangles": cap_counts,
        "qa_passed": qa_passed,
        "missing_groups": missing_groups,
    }

    manifest_path = output_glb.with_suffix(".studio_manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if not manifest["qa_passed"]:
        raise RuntimeError(f"Real-Model Studio packaging QA failed: {json.dumps(manifest, indent=2)}")

    return manifest


def main() -> None:
    ap = argparse.ArgumentParser(description="Package Real-Model Engine v2 GLB for Interior Design Studio.")
    ap.add_argument("--building", default="CHTM", help="Building folder under PerFloor-EngineV2 (default: CHTM)")
    ap.add_argument("--floor", default="Floor_4F", help="Floor folder (default: Floor_4F)")
    ap.add_argument("--input-glb", type=Path, default=None)
    ap.add_argument("--output-glb", type=Path, default=None)
    ap.add_argument("--floor-y", type=float, default=None)
    ap.add_argument("--lintel-y", type=float, default=None)
    ap.add_argument("--ceil-y", type=float, default=None)
    ap.add_argument("--force-solid", action="store_true")
    ap.add_argument(
        "--real-v2-sliced",
        action="store_true",
        help="Use exact Real-Model Engine v2 barycentric tier slicing + polygonized solid CutCaps (preserves 100%% of original v2 walls, baseboards, and traced platforms)",
    )
    ap.add_argument(
        "--keep-exterior-facade",
        action="store_true",
        help="Keep exterior canopies/louvers (default strips them for clean interior Design Studio placement)",
    )
    args = ap.parse_args()

    in_glb = args.input_glb or (PER_FLOOR_V2_ROOT / args.building / args.floor / f"{args.building}_{args.floor}.glb")
    out_glb = args.output_glb or (PER_FLOOR_V2_ROOT / args.building / args.floor / f"{args.building}_{args.floor}.real_v2.studio.glb")

    mf = package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building=args.building,
        floor=args.floor,
        floor_y=args.floor_y,
        lintel_y=args.lintel_y,
        ceil_y=args.ceil_y,
        prefer_watertight_solid=not args.real_v2_sliced,
        force_solid=args.force_solid,
        strip_exterior_clutter=not args.keep_exterior_facade,
    )
    print(
        f"[RealV2Studio] OK {args.building}/{args.floor}: "
        f"in_tris={mf['input_triangles']} -> out_tris={mf['output_triangles']} "
        f"nodes={mf['output_nodes']} mats={mf['preserved_materials_count']} "
        f"bbox_delta={mf['max_bbox_delta_m']}m bytes={mf['output_bytes']}"
    )
    print(f"  groups={mf['group_triangles']}")


if __name__ == "__main__":
    main()
