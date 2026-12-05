"""Native Engine v2 structural solidifier for walls, columns, floor plinths, soffits, and stray slabs.

Operates on Z-up metre meshes before final OBJ/Blender packaging while preserving
100% of authentic textures, MTL definitions, fractional UVs, and open stairwells.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from typing import Any

import numpy as np
from PIL import Image
from shapely import constrained_delaunay_triangles, difference as _shapely_difference
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, unary_union
from shapely.strtree import STRtree


def _safe_diff(a: Any, b: Any) -> Any:
    """Compute a.difference(b).buffer(0), snapping to 1e-4m grid on GEOS noding failure."""
    try:
        return a.difference(b).buffer(0)
    except Exception:
        return _shapely_difference(a, b, grid_size=1e-4).buffer(0)
import trimesh

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROFILES_PATH = _REPO_ROOT / "config" / "building_profiles.json"

_STAIR_TOKENS = ("quartz_block", "sandstone", "slab", "stair", "wood", "plank")
_TERRACE_TOKENS = (
    "quartz_block_top",
    "quartz_block_side",
    "sandstone_top",
    "grass_top",
    "dirt",
    "stone_slab",
    "cobblestone",
)
_NON_CAP_TOKENS = ("glass", "quartz_block_", "iron_block")


@dataclass
class SolidifierConfig:
    building: str = ""
    floor: str = ""
    floor_z: float | None = None
    strip_roof_z: float | None = None
    cap_walls_z: float | None = None
    columns_json: Path | None = None
    clip_bbox: tuple[float, float, float, float] | None = None
    strip_stray_untex_teal: bool = True
    fix_brs_facade_tiles: bool = False
    seal_floor_plinths: bool = True
    uniform_white_top_caps: bool = False
    smooth_underside_slab: bool = False
    underside_slab_depth_m: float = 1.0
    solidify_ground_walls: bool = True
    purge_degenerate: bool = True
    fix_streaked_uvs: bool = True
    fix_coplanar: bool = True
    purge_floating_detached: bool = False
    floating_keep_bboxes: tuple[tuple[float, float, float, float, float, float], ...] = ()
    cover_bays: tuple[dict[str, Any], ...] = ()
    stair_cut_boxes: tuple[dict[str, Any], ...] = ()


def load_building_profile(
    building: str,
    floor: str | None = None,
    profile_path: Path | None = None,
) -> dict[str, Any]:
    """Load building (or specific floor) entry from `config/building_profiles.json`."""
    path = profile_path or DEFAULT_PROFILES_PATH
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    bldg = data.get("buildings", {}).get(building.upper(), {})
    if not bldg or floor is None:
        return bldg
    fl_key = floor.replace("Floor_", "")
    fl = bldg.get("floors", {}).get(fl_key) or bldg.get("floors", {}).get(floor) or {}
    merged = {k: v for k, v in bldg.items() if k != "floors"}
    merged["floor_key"] = fl_key
    merged["floor_cfg"] = fl
    return merged


def align_vertices_zup_metres(
    pts: np.ndarray,
    alignment: dict[str, Any] | None,
) -> tuple[np.ndarray, float]:
    """Apply building-level upright rotation/flip in XY leaving +Z elevation intact; returns (pts, det)."""
    if not alignment or len(pts) == 0:
        return pts, 1.0
    out = pts.astype(np.float64, copy=True)
    mode = alignment.get("mode", "identity")
    if mode == "flip_xy":
        out[:, 0] = -out[:, 0]
        out[:, 1] = -out[:, 1]
        return out, 1.0
    if mode == "rotate_deg":
        rad = math.radians(float(alignment.get("rotate_deg", 0.0)))
        c, s = math.cos(rad), math.sin(rad)
        x = out[:, 0].copy()
        y = out[:, 1].copy()
        out[:, 0] = x * c - y * s
        out[:, 1] = x * s + y * c
        return out, 1.0
    return out, 1.0


def parse_mtl_maps(
    src_obj: Path,
    header_lines: list[str],
) -> tuple[dict[str, Path], dict[str, tuple[float, float, float]]]:
    """Parse map_Kd texture paths and diffuse Kd colors from all referenced MTLs."""
    mtl_candidates: list[Path] = []
    for hl in header_lines:
        if hl.startswith("mtllib "):
            mtl_candidates.append(src_obj.parent / hl.split(None, 1)[1].strip())
    mtl_candidates.append(src_obj.with_suffix(".mtl"))
    mtl_candidates.append(src_obj.parent / "materials.mtl")

    tex_by_mtl: dict[str, Path] = {}
    kd_by_mtl: dict[str, tuple[float, float, float]] = {}
    for mp in mtl_candidates:
        if not mp.is_file():
            continue
        cur_nm = ""
        for raw in mp.read_text(encoding="utf-8", errors="ignore").splitlines():
            st = raw.strip()
            if st.startswith("newmtl "):
                cur_nm = st.split(None, 1)[1].strip()
            elif cur_nm and st.startswith("Kd "):
                parts = st.split()
                if len(parts) >= 4:
                    kd_by_mtl[cur_nm] = (float(parts[1]), float(parts[2]), float(parts[3]))
            elif cur_nm and st.lower().startswith("map_kd "):
                rel_tex = st.split()[-1]
                tex_by_mtl[cur_nm] = mp.parent / rel_tex
    return tex_by_mtl, kd_by_mtl


def _mtl_name(umtl: str) -> str:
    return umtl.split(None, 1)[1].strip() if umtl.startswith("usemtl ") else umtl.strip()


def _is_untex_teal_kd(kd: tuple[float, float, float] | None) -> bool:
    if kd is None:
        return False
    r, g, b = kd
    is_bright_teal = abs(r - 0.23) < 0.08 and abs(g - 0.52) < 0.08 and abs(b - 0.42) < 0.08
    is_dark_teal = abs(r - 0.043) < 0.04 and abs(g - 0.231) < 0.06 and abs(b - 0.149) < 0.05
    return is_bright_teal or is_dark_teal


def is_stray_untextured_teal_face(
    umtl: str,
    tex_by_mtl: dict[str, Path],
    kd_by_mtl: dict[str, tuple[float, float, float]],
    *,
    mx: float,
    my: float,
    area: float,
    nz: float,
) -> bool:
    """Detect untextured teal/green stray filler or protruding sloped canopy wedges."""
    m_nm = _mtl_name(umtl)
    if tex_by_mtl.get(m_nm) is not None:
        return False
    kd = kd_by_mtl.get(m_nm)
    if not _is_untex_teal_kd(kd):
        return False
    if -76.80 <= mx <= -76.35 and 595.30 <= my <= 600.20 and area < 0.25:
        return False
    # For dark [11,59,38] flat filler (non-railing), strip sloped/large stray wedges or filler blobs
    assert kd is not None
    if kd[1] < 0.35 and abs(nz) > 0.96 and area < 2.0:
        return False
    return True


def _mtl_mean_rgb(
    m_nm: str,
    tex_by_mtl: dict[str, Path],
    kd_by_mtl: dict[str, tuple[float, float, float]],
    rgb_cache: dict[str, tuple[float, float, float] | None] | None = None,
) -> tuple[float, float, float] | None:
    """Return cached mean RGB (0..255) from map_Kd texture or Kd color."""
    if rgb_cache is not None and m_nm in rgb_cache:
        return rgb_cache[m_nm]
    rgb: tuple[float, float, float] | None = None
    tp = tex_by_mtl.get(m_nm)
    if tp is not None and tp.is_file():
        try:
            im = Image.open(tp).convert("RGB").resize((16, 16))
            arr = list(im.getdata())
            n_px = max(len(arr), 1)
            rgb = (
                sum(p[0] for p in arr) / n_px,
                sum(p[1] for p in arr) / n_px,
                sum(p[2] for p in arr) / n_px,
            )
        except Exception:
            rgb = None
    elif m_nm in kd_by_mtl:
        k = kd_by_mtl[m_nm]
        rgb = (k[0] * 255.0, k[1] * 255.0, k[2] * 255.0)
    if rgb_cache is not None:
        rgb_cache[m_nm] = rgb
    return rgb


def _is_dark_green_concrete_mtl(
    umtl: str,
    tex_by_mtl: dict[str, Path],
    kd_by_mtl: dict[str, tuple[float, float, float]],
    rgb_cache: dict[str, tuple[float, float, float] | None] | None = None,
) -> bool:
    """Return True if material is a dark-green concrete/dado surface (by suffix or pixel RGB)."""
    m_nm = _mtl_name(umtl)
    tp = tex_by_mtl.get(m_nm)
    tex_low = tp.name.lower() if tp is not None else ""
    hay = f"{m_nm.lower()} {tex_low}"
    if "-119" in hay or "-101" in hay or "concrete_green" in hay:
        return True
    if any(k in hay for k in ("iron", "glass", "wool", "carpet", "quartz", "plank", "wood", "clay")):
        return False
    rgb = _mtl_mean_rgb(m_nm, tex_by_mtl, kd_by_mtl, rgb_cache)
    if rgb is None:
        return False
    return rgb[1] >= 20.0 and rgb[1] > rgb[0] * 1.35 and rgb[1] > rgb[2] * 1.15 and max(rgb) < 130.0


def _is_non_wall_cap_mtl(
    umtl: str,
    tex_by_mtl: dict[str, Path],
    kd_by_mtl: dict[str, tuple[float, float, float]],
) -> bool:
    m_nm = _mtl_name(umtl)
    tp = tex_by_mtl.get(m_nm)
    tex_low = tp.name.lower() if tp is not None else ""
    hay = f"{m_nm.lower()} {tex_low}"
    if any(tok in hay for tok in _NON_CAP_TOKENS):
        return True
    if tp is None and _is_untex_teal_kd(kd_by_mtl.get(m_nm)):
        return True
    return False


def _is_terrace_ground_top(umtl: str, tex_by_mtl: dict[str, Path]) -> bool:
    m_nm = _mtl_name(umtl)
    tp = tex_by_mtl.get(m_nm)
    tex_low = tp.name.lower() if tp is not None else ""
    hay = f"{m_nm.lower()} {tex_low}"
    return any(tok in hay for tok in _TERRACE_TOKENS)


def pick_bright_concrete_mtl(
    tex_by_mtl: dict[str, Path],
    kd_by_mtl: dict[str, tuple[float, float, float]],
    raw_tris: list[tuple[str, str, list[tuple[int, int, int]]]],
) -> str:
    """Select the highest-priority speckled bright concrete material (`mean_v >= 165`, never `-119`)."""
    mtl_counts: dict[str, int] = {}
    fallback = ""
    for _, umtl, _ in raw_tris:
        if not umtl:
            continue
        mtl_counts[umtl] = mtl_counts.get(umtl, 0) + 1
        fallback = umtl

    candidates: list[tuple[int, int, float, str]] = []
    rgb_cache: dict[str, tuple[float, float, float] | None] = {}
    for umtl, cnt in mtl_counts.items():
        nm = _mtl_name(umtl)
        tp = tex_by_mtl.get(nm)
        has_tex = bool(tp and tp.is_file())
        rgb = _mtl_mean_rgb(nm, tex_by_mtl, kd_by_mtl, rgb_cache)
        if rgb is not None:
            r, g, b = rgb
            mn, mx = min(r, g, b), max(r, g, b)
            mean_v = (r + g + b) / 3.0
            if mn >= 165.0 and mean_v >= 165.0 and (mx - mn) <= 38.0:
                tex_low = tp.name.lower() if has_tex and tp else ""
                nm_low = nm.lower()
                if has_tex and ("concrete_white" in tex_low or "concrete_white" in nm_low) and "-119" not in tex_low and "-119" not in nm_low:
                    tier = 3
                elif has_tex and not any(k in tex_low or k in nm_low for k in ("ltcolored", "glass", "quartz", "iron", "wood", "plank", "wool", "carpet")):
                    tier = 2
                else:
                    tier = 1
                candidates.append((tier, cnt, mean_v, umtl))
    if candidates:
        candidates.sort(reverse=True)
        return candidates[0][3]
    for umtl in sorted(mtl_counts, key=lambda k: -mtl_counts[k]):
        low = umtl.lower()
        if "concrete_white" in low and "-119" not in low:
            return umtl
    return fallback


def _filter_stepped_treads(cands: list[tuple[Polygon, float]]) -> list[tuple[Polygon, float]]:
    """Keep only true stepped treads (offset vertical neighbor) + compact landings, excluding wall courses."""
    small = [(p, z) for p, z in cands if p.area <= 4.0]
    if len(small) < 3:
        return small
    c_polys = [p for p, _ in small]
    c_tree = STRtree(c_polys)
    real_steps: list[tuple[Polygon, float]] = []
    real_step_polys: list[Polygon] = []
    for idx_s, (pi, zi) in enumerate(small):
        has_step_nbr = False
        for idx_n in c_tree.query(pi.buffer(0.50, cap_style=3, join_style=2)):
            if idx_n == idx_s:
                continue
            pj, zj = small[int(idx_n)]
            if 0.10 <= abs(zj - zi) <= 0.90:
                inter_a = float(pi.intersection(pj).area) if pi.intersects(pj) else 0.0
                if (inter_a / max(min(float(pi.area), float(pj.area)), 1e-9)) < 0.50:
                    has_step_nbr = True
                    break
        if has_step_nbr:
            real_steps.append((pi, zi))
            real_step_polys.append(pi)
    if not real_steps:
        return []
    rs_band = unary_union([p.buffer(0.18, cap_style=3, join_style=2) for p in real_step_polys]).buffer(0)
    flat_by_z: dict[float, list[tuple[Polygon, float]]] = defaultdict(list)
    kept_ids = {id(p) for p in real_step_polys}
    for p, mz in cands:
        if id(p) not in kept_ids:
            flat_by_z[round(mz * 20.0) / 20.0].append((p, mz))
    for fitems in flat_by_z.values():
        fu = unary_union([p.buffer(0.05, cap_style=3, join_style=2) for p, _ in fitems]).buffer(0)
        f_comps = [fu] if fu.geom_type == "Polygon" else [g for g in getattr(fu, "geoms", []) if g.geom_type == "Polygon"]
        for fc in f_comps:
            if 0.25 <= fc.area <= 12.0 and not fc.buffer(-0.40).is_empty and fc.intersects(rs_band):
                for p, mz in fitems:
                    if fc.covers(p.centroid):
                        real_steps.append((p, mz))
    return real_steps


def _extract_stair_polys(
    up_records: list[tuple[Polygon, float, str]],
    floor_z: float,
    cap_z: float,
) -> tuple[Any, Any]:
    """Return `(stair_void_poly, stair_tread_exact_poly)` from upward stepped treads."""
    stair_cands = [
        (p, mz)
        for p, mz, hay_m in up_records
        if (floor_z + 0.25) <= mz <= (cap_z - 0.04)
        and any(tok in hay_m for tok in _STAIR_TOKENS)
    ]
    if stair_cands:
        by_z_bin: dict[float, list[tuple[Polygon, float]]] = defaultdict(list)
        for p, mz in stair_cands:
            by_z_bin[round(mz * 20.0) / 20.0].append((p, mz))
        filtered_stair_cands: list[tuple[Polygon, float]] = []
        for items in by_z_bin.values():
            z_u = unary_union([it[0].buffer(0.02, cap_style=3, join_style=2) for it in items]).buffer(0)
            z_comps = [z_u] if z_u.geom_type == "Polygon" else [g for g in getattr(z_u, "geoms", []) if g.geom_type == "Polygon"]
            big_slabs = [c for c in z_comps if c.area > 22.0]
            if big_slabs:
                big_u = unary_union(big_slabs)
                for p, mz in items:
                    if not big_u.covers(p.centroid):
                        filtered_stair_cands.append((p, mz))
            else:
                filtered_stair_cands.extend(items)
        stair_cands = _filter_stepped_treads(filtered_stair_cands)
    kept_voids: list[Any] = []
    kept_treads: list[Any] = []
    if len(stair_cands) >= 3:
        buf_u = unary_union([p.buffer(0.20, cap_style=3, join_style=2) for p, _ in stair_cands]).buffer(0)
        comps = [buf_u] if buf_u.geom_type == "Polygon" else [g for g in getattr(buf_u, "geoms", []) if g.geom_type == "Polygon"]
        for comp in comps:
            comp_tris = [(p, mz) for p, mz in stair_cands if comp.covers(p.centroid)]
            if len(comp_tris) < 3:
                continue
            step_zs = {round(mz * 20.0) / 20.0 for _, mz in comp_tris}
            if len(step_zs) >= 3 and (max(step_zs) - min(step_zs)) >= 0.75:
                raw_tread = unary_union([p for p, _ in comp_tris]).buffer(0)
                kept_treads.append(raw_tread)
                tread_u = raw_tread.buffer(0.05, cap_style=3, join_style=2)
                tread_sealed = tread_u.buffer(0.18, cap_style=3, join_style=2).buffer(-0.13, cap_style=3, join_style=2).buffer(0)
                kept_voids.append(tread_sealed)

    # Material-agnostic stepped flight detection (e.g. exterior iron/steel stairs with iron_block textures)
    step_cands = _filter_stepped_treads([
        (p, mz)
        for p, mz, hay_m in up_records
        if (floor_z + 0.25) <= mz <= (cap_z - 0.15)
        and 0.15 <= p.area <= 2.5
        and not any(bad in hay_m for bad in ("concrete_white", "kirosblocks", "ltcolored"))
    ])
    if len(step_cands) >= 4:
        s_buf = unary_union([p.buffer(0.20, cap_style=3, join_style=2) for p, _ in step_cands]).buffer(0)
        s_comps = [s_buf] if s_buf.geom_type == "Polygon" else [g for g in getattr(s_buf, "geoms", []) if g.geom_type == "Polygon"]
        for comp in s_comps:
            cw = float(comp.bounds[2] - comp.bounds[0])
            ch = float(comp.bounds[3] - comp.bounds[1])
            if min(cw, ch) < 1.2 or (max(cw, ch) / max(min(cw, ch), 1e-6)) > 4.5:
                continue
            comp_tris = [(p, mz) for p, mz in step_cands if comp.covers(p.centroid)]
            if len(comp_tris) < 4:
                continue
            sorted_zs = sorted({round(mz * 20.0) / 20.0 for _, mz in comp_tris})
            if len(sorted_zs) >= 4 and (sorted_zs[-1] - sorted_zs[0]) >= 1.0:
                diffs = [sorted_zs[i + 1] - sorted_zs[i] for i in range(len(sorted_zs) - 1)]
                med_rise = float(np.median(diffs)) if diffs else 0.0
                if med_rise >= 0.15:
                    raw_tread = unary_union([p for p, _ in comp_tris]).buffer(0)
                    kept_treads.append(raw_tread)
                    tread_u = raw_tread.buffer(0.05, cap_style=3, join_style=2)
                    tread_sealed = tread_u.buffer(0.18, cap_style=3, join_style=2).buffer(-0.13, cap_style=3, join_style=2).buffer(0)
                    kept_voids.append(tread_sealed)

    stair_void_poly = unary_union(kept_voids).buffer(0) if kept_voids else None
    stair_tread_exact = unary_union(kept_treads).buffer(0) if kept_treads else None
    return stair_void_poly, stair_tread_exact


def _pick_dominant_stringer_mtl(
    kept_tris: list[tuple[str, str, list[tuple[int, int, int]]]],
    verts: list[tuple[float, float, float]],
    poly: Polygon,
    cap_z_val: float,
    tex_by_mtl: dict[str, Path],
    kd_by_mtl: dict[str, tuple[float, float, float]],
    fallback_mtl: str,
) -> str:
    """Pick the highest-area vertical/sloped stair-wall material adjacent to `poly`."""
    poly_buf = poly.buffer(0.10, cap_style=3, join_style=2)
    minx, miny, maxx, maxy = poly_buf.bounds
    area_by_mtl: dict[str, float] = defaultdict(float)
    for _grp, umtl, tri_idx in kept_tris:
        if not umtl or _is_non_wall_cap_mtl(umtl, tex_by_mtl, kd_by_mtl) or _is_terrace_ground_top(umtl, tex_by_mtl):
            continue
        m_nm = _mtl_name(umtl)
        tp = tex_by_mtl.get(m_nm)
        tex_low = tp.name.lower() if tp is not None else ""
        hay = f"{m_nm.lower()} {tex_low}"
        if any(tok in hay for tok in _STAIR_TOKENS):
            continue
        p0, p1, p2 = verts[tri_idx[0][0]], verts[tri_idx[1][0]], verts[tri_idx[2][0]]
        if max(p0[2], p1[2], p2[2]) < (cap_z_val - 0.80):
            continue
        tx0, tx1 = min(p0[0], p1[0], p2[0]), max(p0[0], p1[0], p2[0])
        ty0, ty1 = min(p0[1], p1[1], p2[1]), max(p0[1], p1[1], p2[1])
        if tx1 < minx or tx0 > maxx or ty1 < miny or ty0 > maxy:
            continue
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        cnx, cny, cnz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        ln = math.sqrt(cnx * cnx + cny * cny + cnz * cnz)
        if ln <= 1e-12 or abs(cnz / ln) >= 0.70:
            continue
        t_xy = Polygon([(p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])]).buffer(0.01)
        if t_xy.intersects(poly_buf):
            area_by_mtl[umtl] += 0.5 * ln
    if not area_by_mtl:
        return fallback_mtl
    return max(area_by_mtl.items(), key=lambda kv: kv[1])[0]


def _detect_floor_z_and_polys(
    v_arr: np.ndarray,
    kept_tris: list[tuple[str, str, list[tuple[int, int, int]]]],
    cap_z: float,
    tex_by_mtl: dict[str, Path],
    kd_by_mtl: dict[str, tuple[float, float, float]],
    floor_z_hint: float | None = None,
) -> tuple[float, Any, Any, Any]:
    """Return `(floor_z, floor_up_poly, walkable_floor_poly, stair_void_poly)`."""
    if not kept_tris:
        fz = floor_z_hint if floor_z_hint is not None else (cap_z - 4.0)
        return fz, None, None, None

    z_bins: dict[float, float] = {}
    up_records: list[tuple[Polygon, float, str]] = []
    for _grp, umtl, tri_idx in kept_tris:
        m_nm = _mtl_name(umtl)
        tp = tex_by_mtl.get(m_nm)
        tex_low = tp.name.lower() if tp is not None else ""
        if "glass" in tex_low or "glass" in m_nm.lower() or (tp is None and _is_untex_teal_kd(kd_by_mtl.get(m_nm))):
            continue
        p0, p1, p2 = v_arr[tri_idx[0][0]], v_arr[tri_idx[1][0]], v_arr[tri_idx[2][0]]
        cr = np.cross(p1 - p0, p2 - p0)
        twice_a = float(np.linalg.norm(cr))
        if twice_a < 1e-8 or (cr[2] / twice_a) <= 0.70:
            continue
        mz = float((p0[2] + p1[2] + p2[2]) / 3.0)
        area = 0.5 * twice_a
        if mz < cap_z - 1.50:
            zb = round(mz, 2)
            z_bins[zb] = z_bins.get(zb, 0.0) + area
        poly = Polygon([(float(p0[0]), float(p0[1])), (float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1]))])
        if poly.is_valid and poly.area > 1e-4:
            up_records.append((poly, mz, f"{m_nm.lower()} {tex_low}"))

    if floor_z_hint is not None and any(abs(zb - floor_z_hint) <= 0.30 for zb in z_bins):
        nearby = [(zb, a) for zb, a in z_bins.items() if abs(zb - floor_z_hint) <= 0.30]
        floor_z = max(nearby, key=lambda kv: kv[1])[0]
    else:
        floor_z = max(z_bins.items(), key=lambda kv: kv[1])[0] if z_bins else (floor_z_hint or (cap_z - 4.0))

    floor_exact_polys = [p for p, mz, _ in up_records if (floor_z - 0.12) <= mz <= (floor_z + 0.12)]
    floor_up_poly = unary_union(floor_exact_polys).buffer(0) if floor_exact_polys else None

    walk_polys = [p for p, mz, _ in up_records if (floor_z - 0.25) <= mz <= (floor_z + 0.35)]
    walkable_floor_poly = unary_union(walk_polys).buffer(0) if walk_polys else None

    stair_void_poly, _ = _extract_stair_polys(up_records, float(floor_z), cap_z)
    return float(floor_z), floor_up_poly, walkable_floor_poly, stair_void_poly


def _apply_columns_json_to_cap(
    raw_cap: Any,
    stroke_u: Any,
    columns_json: Path | None,
    building: str,
    floor: str,
    stair_void_poly: Any,
) -> tuple[Any, int]:
    """Close hollow column pockets & corner V-notches around blueprint `columnStations`."""
    if raw_cap is None or raw_cap.is_empty or stroke_u is None or stroke_u.is_empty:
        return raw_cap, 0
    if columns_json is None or not columns_json.is_file():
        return raw_cap, 0

    data = json.loads(columns_json.read_text(encoding="utf-8"))
    key = f"{building.upper()}-{floor.upper()}"
    stations = data.get("floors", {}).get(key, {}).get("columnStations", [])
    if not stations:
        return raw_cap, 0

    additions: list[Any] = []
    for st in stations:
        cm = st.get("centerM")
        if not cm:
            continue
        cx = float(cm["x"] if isinstance(cm, dict) else cm[0])
        cy_raw = float((cm.get("z") or cm.get("y")) if isinstance(cm, dict) else cm[1])
        cy = abs(cy_raw)
        col_search = Point(cx, cy).buffer(1.38, cap_style=3, join_style=2)
        local_stroke = stroke_u.intersection(col_search)
        if local_stroke.is_empty:
            continue
        local_closed = local_stroke.buffer(0.88, cap_style=3, join_style=2).buffer(-0.884, cap_style=3, join_style=2).buffer(0)
        holes_fill: list[Polygon] = []
        for lp in ([local_closed] if local_closed.geom_type == "Polygon" else [g for g in getattr(local_closed, "geoms", []) if g.geom_type == "Polygon"]):
            for ring in lp.interiors:
                hp = Polygon(ring)
                if hp.is_valid and 0.002 <= hp.area <= 4.5:
                    holes_fill.append(hp)
        if holes_fill:
            local_closed = unary_union([local_closed] + holes_fill).buffer(0)
        local_closed = local_closed.intersection(Point(cx, cy).buffer(1.22, cap_style=3, join_style=2)).buffer(0)
        if stair_void_poly is not None and not stair_void_poly.is_empty:
            local_closed = local_closed.difference(stair_void_poly).buffer(0)
        center_zone = Point(cx, cy).buffer(0.55, cap_style=3, join_style=2)
        for lp in ([local_closed] if local_closed.geom_type == "Polygon" else [g for g in getattr(local_closed, "geoms", []) if g.geom_type == "Polygon"]):
            if not lp.is_empty and lp.intersects(center_zone) and 0.05 <= lp.area <= 5.5:
                additions.append(lp)

    if not additions:
        return raw_cap, 0
    return unary_union([raw_cap] + additions).buffer(0), len(additions)


def _extract_back_to_back_wall_cores(
    tmesh: Any,
    z_slice: float,
    *,
    max_thick: float = 0.88,
    min_thick: float = 0.06,
    reject_intervening_above: float | None = None,
) -> Any:
    """Pair opposing vertical wall skins facing away from each other (back-to-back) into solid 2D cores."""
    if tmesh is None or len(tmesh.faces) == 0:
        return Polygon()
    segs, fidx = trimesh.intersections.mesh_plane(tmesh, [0, 0, 1], [0, 0, z_slice], return_faces=True)
    if len(segs) == 0:
        return Polygon()
    items: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, float]] = []
    all_ls: list[LineString] = []
    fn_arr = tmesh.face_normals
    for s, fi in zip(segs, fidx):
        fn = fn_arr[int(fi)]
        if abs(float(fn[2])) > 0.35:
            continue
        nx, ny = float(fn[0]), float(fn[1])
        nl = math.hypot(nx, ny)
        if nl < 1e-6:
            continue
        n2 = np.array([nx / nl, ny / nl], dtype=np.float64)
        p0 = np.array([float(s[0][0]), float(s[0][1])], dtype=np.float64)
        p1 = np.array([float(s[1][0]), float(s[1][1])], dtype=np.float64)
        diff = p1 - p0
        seg_len = float(np.linalg.norm(diff))
        if seg_len < 0.02:
            continue
        t2 = diff / seg_len
        mid = 0.5 * (p0 + p1)
        items.append((p0, p1, mid, n2, t2, seg_len))
        if reject_intervening_above is not None:
            all_ls.append(LineString([(float(p0[0]), float(p0[1])), (float(p1[0]), float(p1[1]))]))
    wall_lines = unary_union(all_ls) if (reject_intervening_above is not None and all_ls) else None

    quads: list[Polygon] = []
    n_it = len(items)
    for i in range(n_it):
        p0, p1, m1, n1, t1, _ = items[i]
        u0 = float(np.dot(p0, t1))
        u1 = float(np.dot(p1, t1))
        if u0 > u1:
            u0, u1 = u1, u0
        d1 = float(np.dot(m1, n1))
        best_spans: list[tuple[float, float, float]] = []
        for j in range(n_it):
            if i == j:
                continue
            q0, q1, m2, n2, _t2, _ = items[j]
            if float(np.dot(n1, n2)) > -0.85:
                continue
            gap = float(np.dot(m1 - m2, n1))
            if not (0.06 <= gap <= max_thick):
                continue
            if float(np.dot(m2 - m1, n2)) < 0.05:
                continue
            v0 = float(np.dot(q0, t1))
            v1 = float(np.dot(q1, t1))
            if v0 > v1:
                v0, v1 = v1, v0
            ov0 = max(u0, v0)
            ov1 = min(u1, v1)
            if ov1 - ov0 < 0.03:
                continue
            best_spans.append((gap, ov0, ov1))
        if not best_spans:
            continue
        pts_u = sorted({u0, u1} | {x for _, a, b in best_spans for x in (a, b)})
        for a, b in zip(pts_u[:-1], pts_u[1:]):
            if b - a < 0.02:
                continue
            um = 0.5 * (a + b)
            hits = [gap for gap, s0, s1 in best_spans if s0 <= um <= s1]
            if not hits:
                continue
            gmin = min(hits)
            if gmin < min_thick:
                continue
            c0 = a * t1 + d1 * n1
            c1 = b * t1 + d1 * n1
            c2 = b * t1 + (d1 - gmin) * n1
            c3 = a * t1 + (d1 - gmin) * n1
            poly = Polygon([(float(c0[0]), float(c0[1])), (float(c1[0]), float(c1[1])), (float(c2[0]), float(c2[1])), (float(c3[0]), float(c3[1]))])
            if not (poly.is_valid and poly.area > 1e-4):
                continue
            if reject_intervening_above is not None and wall_lines is not None and gmin > reject_intervening_above:
                inner = poly.buffer(-0.08)
                if not inner.is_empty and inner.intersects(wall_lines):
                    continue
            quads.append(poly)
    return unary_union(quads).buffer(0) if quads else Polygon()


def _morph_cap_poly(
    lines: Any,
    *,
    mid_slices: list[Any] | None = None,
    stair_void_poly: Any = None,
    walkable_floor_poly: Any = None,
    b2b_cores: Any = None,
) -> Any:
    """Close thin wall skins & structural column rings at `cap_z` with 0.000m outer overhang."""
    def _to_segs(raw_lines: Any) -> list[LineString]:
        out: list[LineString] = []
        for seg in ([] if raw_lines is None else raw_lines):
            p0 = (float(seg[0][0]), float(seg[0][1]))
            p1 = (float(seg[1][0]), float(seg[1][1]))
            if (p0[0] - p1[0]) ** 2 + (p0[1] - p1[1]) ** 2 > 1e-6:
                out.append(LineString([p0, p1]))
        return out

    segs = _to_segs(lines)
    if not segs:
        return None
    noded = unary_union(segs)
    stroke_u = unary_union([s.buffer(0.004, cap_style=3, join_style=2) for s in segs]).buffer(0)
    seam_u = unary_union([s.buffer(0.06, cap_style=3, join_style=2) for s in segs]).buffer(0)
    morphed_wide = stroke_u.buffer(0.43, cap_style=3, join_style=2).buffer(-0.434, cap_style=3, join_style=2).buffer(0)
    morphed = morphed_wide
    if walkable_floor_poly is not None and not walkable_floor_poly.is_empty:
        # 0.22m closes <= 0.44m double-skin walls without bridging >= 0.50m corridors/pilasters.
        morphed_wall = stroke_u.buffer(0.22, cap_style=3, join_style=2).buffer(-0.224, cap_style=3, join_style=2).buffer(0)
        wf_inner = walkable_floor_poly.buffer(-0.02)
        wide_extra = _safe_diff(morphed_wide, morphed_wall)
        wide_parts = (
            [wide_extra]
            if wide_extra.geom_type == "Polygon"
            else [g for g in getattr(wide_extra, "geoms", []) if g.geom_type == "Polygon"]
        )
        kept_wide = [
            gp
            for gp in wide_parts
            if gp.area >= 0.01 and (gp.intersection(walkable_floor_poly).area / max(gp.area, 1e-9)) < 0.05
        ]
        if kept_wide:
            wide_clean = unary_union(kept_wide).buffer(0)
            if not wf_inner.is_empty:
                wide_clean = _safe_diff(wide_clean, wf_inner)
            morphed = unary_union([morphed_wall, wide_clean]).buffer(0) if not wide_clean.is_empty else morphed_wall
        else:
            morphed = morphed_wall

    def _overlaps_stair(poly: Polygon) -> bool:
        if stair_void_poly is None or stair_void_poly.is_empty:
            return False
        if stair_void_poly.covers(poly.representative_point()):
            return True
        if poly.intersects(stair_void_poly):
            return (poly.intersection(stair_void_poly).area / max(poly.area, 1e-9)) > 0.15
        return False

    def _is_walkable_room(poly: Polygon) -> bool:
        if poly.area < 1.2 or walkable_floor_poly is None or walkable_floor_poly.is_empty:
            return False
        if poly.intersects(walkable_floor_poly):
            return (poly.intersection(walkable_floor_poly).area / max(poly.area, 1e-9)) >= 0.15
        return False

    mid_col_union = None
    beam_merged_cols: list[Polygon] = []
    mid_slice_list = [s for s in (mid_slices or []) if s is not None and len(s) > 0]
    has_mid = len(mid_slice_list) > 0
    if has_mid:
        mid_cols: list[Polygon] = []
        for raw_ms in mid_slice_list:
            mid_segs = _to_segs(raw_ms)
            if not mid_segs:
                continue
            mid_noded = unary_union(mid_segs)
            mid_stroke = unary_union([s.buffer(0.004, cap_style=3, join_style=2) for s in mid_segs]).buffer(0)
            mid_seam = unary_union([s.buffer(0.06, cap_style=3, join_style=2) for s in mid_segs]).buffer(0)
            mid_morph = mid_stroke.buffer(0.43, cap_style=3, join_style=2).buffer(-0.434, cap_style=3, join_style=2).buffer(0)
            for ms in ([mid_stroke] if mid_stroke.geom_type == "Polygon" else [g for g in getattr(mid_stroke, "geoms", []) if g.geom_type == "Polygon"]):
                for ring in ms.interiors:
                    hp = Polygon(ring)
                    if 0.005 <= hp.area <= 4.6 and hp.buffer(-0.98).is_empty and not _overlaps_stair(hp):
                        mid_cols.append(hp.buffer(0.004, cap_style=3, join_style=2))
            for ms in ([mid_seam] if mid_seam.geom_type == "Polygon" else [g for g in getattr(mid_seam, "geoms", []) if g.geom_type == "Polygon"]):
                for ring in ms.interiors:
                    hp = Polygon(ring)
                    if 0.005 <= hp.area <= 4.6 and hp.buffer(-0.98).is_empty and not _overlaps_stair(hp):
                        mid_cols.append(hp.buffer(0.06, cap_style=3, join_style=2))
            for mp in ([mid_morph] if mid_morph.geom_type == "Polygon" else [g for g in getattr(mid_morph, "geoms", []) if g.geom_type == "Polygon"]):
                for ring in mp.interiors:
                    hp = Polygon(ring)
                    if 0.005 <= hp.area <= 5.0 and hp.buffer(-0.98).is_empty and not _overlaps_stair(hp):
                        mid_cols.append(hp)
            for p in polygonize(mid_noded):
                if 0.005 <= p.area <= 5.0 and p.buffer(-0.98).is_empty and not _overlaps_stair(p):
                    mid_cols.append(p)
        if mid_cols:
            mid_col_union = unary_union(mid_cols).buffer(0.06, join_style=2)
            top_wall_band = stroke_u.buffer(0.15)
            for p_item in mid_cols:
                for p in ([p_item] if p_item.geom_type == "Polygon" else [g for g in getattr(p_item, "geoms", []) if g.geom_type == "Polygon"]):
                    if 0.15 <= p.area <= 5.0 and p.buffer(-0.98).is_empty and not _overlaps_stair(p) and not _is_walkable_room(p):
                        perim = float(p.exterior.length)
                        if perim > 1e-4:
                            sup_len = float(p.exterior.intersection(top_wall_band).length)
                            min_sup = 0.80 if p.area > 4.2 else 0.55
                            if sup_len / perim >= min_sup:
                                beam_merged_cols.append(p)

    def _is_solid_core(poly: Polygon) -> bool:
        if _overlaps_stair(poly):
            return False
        if poly.buffer(-0.44).is_empty:
            return True
        if poly.area <= 6.0 and poly.buffer(-0.98).is_empty:
            if walkable_floor_poly is not None and not walkable_floor_poly.is_empty:
                if (poly.intersection(walkable_floor_poly).area / max(poly.area, 1e-9)) < 0.35:
                    return True
        if poly.area <= 4.2 and poly.buffer(-0.98).is_empty:
            if has_mid:
                return bool(mid_col_union is not None and mid_col_union.covers(poly.representative_point()))
            return not _is_walkable_room(poly)
        return False

    extra_solids: list[Polygon] = list(beam_merged_cols)
    for src_u, pad in ((stroke_u, 0.004), (seam_u, 0.06)):
        for sp in ([src_u] if src_u.geom_type == "Polygon" else [g for g in getattr(src_u, "geoms", []) if g.geom_type == "Polygon"]):
            for ring in sp.interiors:
                hole = Polygon(ring)
                if 0.005 <= hole.area <= 25.0 and _is_solid_core(hole):
                    extra_solids.append(hole.buffer(pad, cap_style=3, join_style=2))
    for poly in polygonize(noded):
        if 0.005 <= poly.area <= 25.0 and _is_solid_core(poly):
            extra_solids.append(poly)
    for mp in ([morphed] if morphed.geom_type == "Polygon" else [g for g in getattr(morphed, "geoms", []) if g.geom_type == "Polygon"]):
        for ring in mp.interiors:
            hole = Polygon(ring)
            if hole.area >= 0.002 and _is_solid_core(hole):
                extra_solids.append(hole)

    cap_parts: list[Any] = [morphed]
    if b2b_cores is not None and not b2b_cores.is_empty:
        cap_parts.append(b2b_cores)
    raw_cap = unary_union(cap_parts + extra_solids).buffer(0)

    if not raw_cap.is_empty:
        # Seal enclosed hollow wall/pier/angled-miter cavities at cap_z - 0.08 even when a continuous
        # sub-floor slab (e.g. ARCHI quartz_block_top) spans underneath walls.
        comb_cap = unary_union([raw_cap, stroke_u.buffer(0.025, cap_style=3, join_style=2)]).buffer(0)
        cavity_fills: list[Polygon] = []
        comb_geoms = [comb_cap] if comb_cap.geom_type == "Polygon" else [
            g for g in getattr(comb_cap, "geoms", []) if g.geom_type == "Polygon"
        ]
        for cg in comb_geoms:
            for ring in cg.interiors:
                hp = Polygon(ring)
                if hp.is_valid and 0.005 <= hp.area <= 12.0 and hp.buffer(-0.65).is_empty and not _overlaps_stair(hp):
                    cavity_fills.append(hp.buffer(0.03, cap_style=3, join_style=2))
        # Also seal small concave miter V-notches (>=65% surrounded by walls, width <= 0.44m).
        notch_closed = comb_cap.buffer(0.35, join_style=2).buffer(-0.354, join_style=2).buffer(0)
        ndiff = _safe_diff(notch_closed, comb_cap.buffer(0.005))
        n_geoms = [ndiff] if ndiff.geom_type == "Polygon" else [
            g for g in getattr(ndiff, "geoms", []) if g.geom_type == "Polygon"
        ]
        comb_band = comb_cap.buffer(0.04)
        for ng in n_geoms:
            if not (0.005 <= ng.area <= 0.45) or not ng.buffer(-0.22).is_empty or _overlaps_stair(ng):
                continue
            ext_len = float(ng.exterior.length)
            if ext_len > 1e-4 and (float(ng.exterior.intersection(comb_band).length) / ext_len) >= 0.65:
                cavity_fills.append(ng.buffer(0.02, cap_style=3, join_style=2))
        if cavity_fills:
            raw_cap = unary_union([raw_cap] + cavity_fills).buffer(0)

    if not raw_cap.is_empty and walkable_floor_poly is not None and not walkable_floor_poly.is_empty:
        pocket_closed = raw_cap.buffer(0.95, cap_style=3, join_style=2).buffer(-0.954, cap_style=3, join_style=2).buffer(0)
        p_diff = _safe_diff(pocket_closed, raw_cap.buffer(0.005))
        p_geoms = [p_diff] if p_diff.geom_type == "Polygon" else [g for g in getattr(p_diff, "geoms", []) if g.geom_type == "Polygon"]
        pocket_seals: list[Polygon] = []
        cap_edge_band = raw_cap.buffer(0.04)
        for pg in p_geoms:
            if not (0.05 <= pg.area <= 2.5) or _overlaps_stair(pg):
                continue
            per = float(pg.exterior.length)
            if per > 1e-4 and (pg.exterior.intersection(cap_edge_band).length / per) >= 0.70:
                if (pg.intersection(walkable_floor_poly).area / max(pg.area, 1e-9)) < 0.05:
                    pocket_seals.append(pg)
        if pocket_seals:
            raw_cap = unary_union([raw_cap] + pocket_seals).buffer(0)

    if stair_void_poly is not None and not stair_void_poly.is_empty and not raw_cap.is_empty:
        carve_protect = stroke_u.buffer(0.01)
        if b2b_cores is not None and not b2b_cores.is_empty:
            carve_protect = unary_union([carve_protect, b2b_cores]).buffer(0)
        stair_carve = _safe_diff(stair_void_poly, carve_protect)
        if not stair_carve.is_empty:
            raw_cap = _safe_diff(raw_cap, stair_carve)
    return None if raw_cap.is_empty else raw_cap


def _triangulate_cap_poly(
    raw_cap: Any,
    cap_z: float,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Triangulate a Shapely 2D polygon with strict +Z CCW winding at `cap_z`."""
    if raw_cap is None or raw_cap.is_empty:
        return []
    raw_polys = [raw_cap] if raw_cap.geom_type == "Polygon" else [g for g in getattr(raw_cap, "geoms", []) if g.geom_type == "Polygon"]
    clean_polys: list[Any] = []
    for rp in raw_polys:
        if rp.area < 1e-5:
            continue
        sp = rp.simplify(0.0005, preserve_topology=True).buffer(0)
        for sub in ([sp] if sp.geom_type == "Polygon" else [g for g in getattr(sp, "geoms", []) if g.geom_type == "Polygon"]):
            if sub.area >= 1e-5:
                clean_polys.append(sub)

    cap_tris: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
    for poly in clean_polys:
        cdt = constrained_delaunay_triangles(poly)
        tri_geoms = getattr(cdt, "geoms", [cdt]) if cdt.geom_type != "Polygon" else [cdt]
        for tri in tri_geoms:
            if tri.area < 1e-6:
                continue
            if poly.covers(tri.centroid) or poly.contains(tri.representative_point()):
                coords = list(tri.exterior.coords)[:3]
                if len(coords) < 3:
                    continue
                e0 = math.hypot(coords[1][0] - coords[0][0], coords[1][1] - coords[0][1])
                e1 = math.hypot(coords[2][0] - coords[1][0], coords[2][1] - coords[1][1])
                e2 = math.hypot(coords[0][0] - coords[2][0], coords[0][1] - coords[2][1])
                max_e = max(e0, e1, e2)
                if min(e0, e1, e2) < 1e-4 or (2.0 * tri.area / max(max_e, 1e-9)) < 2e-4:
                    continue
                p0_xy, p1_xy, p2_xy = coords[0], coords[1], coords[2]
                if ((p1_xy[0] - p0_xy[0]) * (p2_xy[1] - p0_xy[1]) - (p1_xy[1] - p0_xy[1]) * (p2_xy[0] - p0_xy[0])) < 0.0:
                    p1_xy, p2_xy = p2_xy, p1_xy
                cap_tris.append((
                    (float(p0_xy[0]), float(p0_xy[1]), float(cap_z)),
                    (float(p1_xy[0]), float(p1_xy[1]), float(cap_z)),
                    (float(p2_xy[0]), float(p2_xy[1]), float(cap_z)),
                ))
    return cap_tris


def _clip_tri_above_z(
    tri_idx: list[tuple[int, int, int]],
    verts: list[tuple[float, float, float]],
    vt_coords: list[tuple[float, float] | None],
    add_v: Any,
    add_vt: Any,
    z_plane: float,
) -> list[list[tuple[int, int, int]]]:
    """Clip a triangle to the half-space z >= z_plane, interpolating UVs and keeping winding."""
    eps = 1e-7
    poly_verts = list(tri_idx)
    if len(poly_verts) != 3:
        return []
    out_poly: list[tuple[int, int, int]] = []
    n_v = len(poly_verts)
    for i in range(n_v):
        a = poly_verts[i]
        b = poly_verts[(i + 1) % n_v]
        pa = verts[a[0]]
        pb = verts[b[0]]
        in_a = pa[2] >= (z_plane - eps)
        in_b = pb[2] >= (z_plane - eps)
        if in_a and in_b:
            out_poly.append(b)
        elif in_a and not in_b:
            dz = pb[2] - pa[2]
            t = 0.0 if abs(dz) <= 1e-12 else max(0.0, min(1.0, (z_plane - pa[2]) / dz))
            pt_new = (pa[0] + t * (pb[0] - pa[0]), pa[1] + t * (pb[1] - pa[1]), float(z_plane))
            vi_new = add_v(pt_new)
            uva = vt_coords[a[1]] if 0 <= a[1] < len(vt_coords) else None
            uvb = vt_coords[b[1]] if 0 <= b[1] < len(vt_coords) else None
            ti_new = add_vt((uva[0] + t * (uvb[0] - uva[0]), uva[1] + t * (uvb[1] - uva[1]))) if (uva is not None and uvb is not None) else -1
            ni_new = a[2] if a[2] >= 0 else b[2]
            out_poly.append((vi_new, ti_new, ni_new))
        elif (not in_a) and in_b:
            dz = pb[2] - pa[2]
            t = 0.0 if abs(dz) <= 1e-12 else max(0.0, min(1.0, (z_plane - pa[2]) / dz))
            pt_new = (pa[0] + t * (pb[0] - pa[0]), pa[1] + t * (pb[1] - pa[1]), float(z_plane))
            vi_new = add_v(pt_new)
            uva = vt_coords[a[1]] if 0 <= a[1] < len(vt_coords) else None
            uvb = vt_coords[b[1]] if 0 <= b[1] < len(vt_coords) else None
            ti_new = add_vt((uva[0] + t * (uvb[0] - uva[0]), uva[1] + t * (uvb[1] - uva[1]))) if (uva is not None and uvb is not None) else -1
            ni_new = a[2] if a[2] >= 0 else b[2]
            out_poly.append((vi_new, ti_new, ni_new))
            out_poly.append(b)
    if len(out_poly) < 3:
        return []
    res_tris: list[list[tuple[int, int, int]]] = []
    for k in range(1, len(out_poly) - 1):
        t_cand = [out_poly[0], out_poly[k], out_poly[k + 1]]
        q0 = np.array(verts[t_cand[0][0]], dtype=np.float64)
        q1 = np.array(verts[t_cand[1][0]], dtype=np.float64)
        q2 = np.array(verts[t_cand[2][0]], dtype=np.float64)
        cr_t = np.cross(q1 - q0, q2 - q0)
        twice_a = float(np.linalg.norm(cr_t))
        max_e = float(max(np.linalg.norm(q1 - q0), np.linalg.norm(q2 - q1), np.linalg.norm(q0 - q2)))
        min_alt = (twice_a / max_e) if max_e > 1e-12 else 0.0
        if (0.5 * twice_a) >= 5e-5 and min_alt >= 5e-4:
            res_tris.append(t_cand)
    return res_tris


def _clip_tri_below_z(
    tri_data: list[tuple[tuple[float, float, float], tuple[float, float] | None, tuple[float, float, float] | None]],
    z_cut: float,
) -> list[tuple[tuple[float, float, float], tuple[float, float] | None, tuple[float, float, float] | None]]:
    eps = 1e-5

    def inside(pt: tuple[float, float, float]) -> bool:
        return pt[2] <= z_cut + eps

    def interp(a: Any, b: Any) -> Any:
        pa, ta, na = a
        pb, tb, nb = b
        dz = pb[2] - pa[2]
        t = max(0.0, min(1.0, (z_cut - pa[2]) / dz if abs(dz) > 1e-12 else 0.0))
        p_new = (pa[0] + t * (pb[0] - pa[0]), pa[1] + t * (pb[1] - pa[1]), z_cut)
        t_new = (ta[0] + t * (tb[0] - ta[0]), ta[1] + t * (tb[1] - ta[1])) if (ta is not None and tb is not None) else ta
        if na is not None and nb is not None:
            nx, ny, nz = na[0] + t * (nb[0] - na[0]), na[1] + t * (nb[1] - na[1]), na[2] + t * (nb[2] - na[2])
            ln = math.sqrt(nx * nx + ny * ny + nz * nz)
            n_new = (nx / ln, ny / ln, nz / ln) if ln > 1e-12 else na
        else:
            n_new = na
        return (p_new, t_new, n_new)

    out: list[Any] = []
    n_pts = len(tri_data)
    for idx in range(n_pts):
        curr = tri_data[idx]
        nxt = tri_data[(idx + 1) % n_pts]
        c_in, n_in = inside(curr[0]), inside(nxt[0])
        if c_in:
            out.append(curr)
            if not n_in:
                out.append(interp(curr, nxt))
        elif n_in:
            out.append(interp(curr, nxt))
    return out


def _extract_outward_closed_polygons(tmesh: Any, z_slice: float) -> Any | None:
    """Return closed 2D polygons whose perimeter wall normals face outward (rejects hollow shafts)."""
    if tmesh is None or len(tmesh.faces) == 0:
        return None
    segs_raw, fidx = trimesh.intersections.mesh_plane(tmesh, [0, 0, 1], [0, 0, z_slice], return_faces=True)
    if len(segs_raw) == 0:
        return None
    fn_arr = tmesh.face_normals
    seg_items: list[tuple[LineString, float, float, float, float, float]] = []
    for s, fi in zip(segs_raw, fidx):
        fn = fn_arr[int(fi)]
        if abs(float(fn[2])) > 0.25:
            continue
        nx, ny = float(fn[0]), float(fn[1])
        nl = math.hypot(nx, ny)
        if nl < 1e-6:
            continue
        p0 = (round(float(s[0][0]), 5), round(float(s[0][1]), 5))
        p1 = (round(float(s[1][0]), 5), round(float(s[1][1]), 5))
        slen = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        if slen <= 1e-3:
            continue
        seg_items.append((LineString([p0, p1]), slen, 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1]), nx / nl, ny / nl))
    if not seg_items:
        return None

    noded = unary_union([it[0] for it in seg_items])
    kept: list[Polygon] = []
    for cand in polygonize(noded):
        geom = cand.buffer(0) if not cand.is_valid else cand
        subs = [geom] if geom.geom_type == "Polygon" else [g for g in getattr(geom, "geoms", []) if g.geom_type == "Polygon"]
        for sub in subs:
            if sub.area < 0.04:
                continue
            ext_band = sub.exterior.buffer(0.03)
            outward_len = 0.0
            inward_len = 0.0
            for _ls, slen, mx, my, ux, uy in seg_items:
                if not ext_band.covers(Point(mx, my)):
                    continue
                c_out = sub.contains(Point(mx + 0.05 * ux, my + 0.05 * uy))
                c_in = sub.contains(Point(mx - 0.05 * ux, my - 0.05 * uy))
                if (not c_out) and c_in:
                    outward_len += slen
                elif c_out and (not c_in):
                    inward_len += slen
            tot_len = outward_len + inward_len
            if tot_len > 1e-4 and (outward_len / tot_len) >= 0.60:
                kept.append(sub)
    return unary_union(kept).buffer(0) if kept else None


def seal_floor_level_column_and_wall_plinths(
    raw_cap: Any,
    floor_up_poly: Any,
    stair_void_poly: Any,
    floor_z: float,
    tmesh_at_floor: trimesh.Trimesh | None = None,
    *,
    top_solid_poly: Any | None = None,
    bottom_slab_poly: Any | None = None,
    overhead_soffit_poly: Any | None = None,
) -> tuple[Any, list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]]:
    """Seal open floor-slab cutouts underneath columns/walls/solid podiums at `floor_z + 0.004m` so `Floor` mode has zero `-1m` pits."""
    if floor_up_poly is None or floor_up_poly.is_empty:
        return None, []

    keep_floor_u = floor_up_poly.buffer(-0.002, cap_style=3, join_style=2)
    kept_plinths: list[Polygon] = []

    fl_solid_at_floor: Any | None = None
    if tmesh_at_floor is not None:
        z_fl_slice = floor_z + 0.25
        lines_fl, _ = trimesh.intersections.mesh_plane(tmesh_at_floor, [0, 0, 1], [0, 0, z_fl_slice], return_faces=True)
        fl_segs = [
            LineString([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))])
            for s in lines_fl
            if ((s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2) > 1e-6
        ] if len(lines_fl) > 0 else []
        fl_b2b = _extract_back_to_back_wall_cores(tmesh_at_floor, z_fl_slice, max_thick=2.50)
        fl_outward = _extract_outward_closed_polygons(tmesh_at_floor, z_fl_slice)
        fl_thin = (
            unary_union([ls.buffer(0.004, cap_style=3, join_style=2) for ls in fl_segs])
            .buffer(0.28, cap_style=3, join_style=2)
            .buffer(-0.282, cap_style=3, join_style=2)
            .buffer(0)
            if fl_segs
            else None
        )
        solid_parts = [p for p in (fl_b2b, fl_outward, fl_thin) if p is not None and not p.is_empty]
        fl_solid_at_floor = (
            unary_union(solid_parts).buffer(0.03, cap_style=3, join_style=2).buffer(0)
            if solid_parts
            else Polygon()
        )

    # Path A: freestanding & floor-anchored columns/walls from `raw_cap`
    if raw_cap is not None and not raw_cap.is_empty:
        target_footprint = raw_cap
        if fl_solid_at_floor is not None:
            target_footprint = target_footprint.intersection(fl_solid_at_floor).buffer(0)

        if not target_footprint.is_empty:
            unfloored = target_footprint.difference(keep_floor_u).buffer(0)
            if stair_void_poly is not None and not stair_void_poly.is_empty:
                unfloored = unfloored.difference(stair_void_poly.buffer(0.05)).buffer(0)
            if not unfloored.is_empty:
                floor_edge_band = floor_up_poly.buffer(0.18)
                parts = [unfloored] if unfloored.geom_type == "Polygon" else [g for g in getattr(unfloored, "geoms", []) if g.geom_type == "Polygon"]
                for p in parts:
                    if not (0.04 <= p.area <= 16.0):
                        continue
                    per = float(p.exterior.length)
                    if per <= 1e-4:
                        continue
                    # Require significant bordering floor slab (>= 35% of perimeter) so exterior-air edges are never slabbed over
                    border_ratio = float(p.exterior.intersection(floor_edge_band).length) / per
                    if border_ratio >= 0.35:
                        kept_plinths.append(p)

    # Path B: full-height closed solid volumes (podiums, perimeter walls & wall-connected columns) spanning bottom slab to top cap
    if (
        top_solid_poly is not None
        and not top_solid_poly.is_empty
        and bottom_slab_poly is not None
        and not bottom_slab_poly.is_empty
    ):
        solid_full = top_solid_poly.intersection(bottom_slab_poly.buffer(0.02, join_style=2)).buffer(0)
        if fl_solid_at_floor is not None and not solid_full.is_empty and stair_void_poly is not None and not stair_void_poly.is_empty:
            stair_overhang_guard = stair_void_poly.buffer(1.50, cap_style=3, join_style=2).difference(fl_solid_at_floor).buffer(0)
            if not stair_overhang_guard.is_empty:
                solid_full = solid_full.difference(stair_overhang_guard).buffer(0)
        if overhead_soffit_poly is not None and not overhead_soffit_poly.is_empty and not solid_full.is_empty:
            beam_overhang = (
                _safe_diff(overhead_soffit_poly, fl_solid_at_floor)
                if fl_solid_at_floor is not None and not fl_solid_at_floor.is_empty
                else overhead_soffit_poly
            )
            if not beam_overhang.is_empty:
                solid_full = _safe_diff(solid_full, beam_overhang)
        if not solid_full.is_empty:
            unfloored_solid = solid_full.difference(keep_floor_u).buffer(0)
            if stair_void_poly is not None and not stair_void_poly.is_empty:
                unfloored_solid = unfloored_solid.difference(stair_void_poly).buffer(0)
            if not unfloored_solid.is_empty:
                path_b_edge = floor_up_poly.buffer(0.20)
                parts_b = (
                    [unfloored_solid]
                    if unfloored_solid.geom_type == "Polygon"
                    else [g for g in getattr(unfloored_solid, "geoms", []) if g.geom_type == "Polygon"]
                )
                for p in parts_b:
                    if p.area < 0.04:
                        continue
                    if p.area < 2.0:
                        if not p.intersects(path_b_edge):
                            continue
                        per_b = max(float(p.exterior.length), 1e-4)
                        if p.area < 1.5 and (float(p.exterior.intersection(path_b_edge).length) / per_b) < 0.25:
                            continue
                    kept_plinths.append(p)

    # Path C: enclosed sub-floor slab bays (floor_z - 0.50 .. floor_z) missing their top floor face under overhangs
    if tmesh_at_floor is not None and top_solid_poly is not None and not top_solid_poly.is_empty and bottom_slab_poly is not None and not bottom_slab_poly.is_empty:
        sub_b2b = _extract_back_to_back_wall_cores(tmesh_at_floor, floor_z - 0.25, max_thick=3.0)
        if sub_b2b is not None and not sub_b2b.is_empty:
            sub_bay = sub_b2b.intersection(bottom_slab_poly).intersection(top_solid_poly).difference(keep_floor_u).buffer(0)
            if stair_void_poly is not None and not stair_void_poly.is_empty and not sub_bay.is_empty:
                sub_bay = sub_bay.difference(stair_void_poly.buffer(0.50)).buffer(0)
            if not sub_bay.is_empty:
                bay_edge = floor_up_poly.buffer(0.20)
                bay_parts = [sub_bay] if sub_bay.geom_type == "Polygon" else [g for g in getattr(sub_bay, "geoms", []) if g.geom_type == "Polygon"]
                for bp in bay_parts:
                    if 0.25 <= bp.area <= 16.0 and not bp.buffer(-0.20).is_empty and bp.intersects(bay_edge):
                        kept_plinths.append(bp)

    if not kept_plinths:
        return None, []
    plinth_poly = unary_union(kept_plinths).buffer(0)
    plinth_opened = plinth_poly.buffer(-0.035, join_style=2).buffer(0.045, join_style=2).buffer(0)
    if not plinth_opened.is_empty:
        plinth_poly = plinth_poly.intersection(plinth_opened).buffer(0)
    tris = _triangulate_cap_poly(plinth_poly, floor_z + 0.004)
    return plinth_poly, tris


def polish_zup_obj(
    src_obj: Path,
    dst_obj: Path,
    cfg: SolidifierConfig,
) -> dict[str, Any]:
    """Run all native Engine v2 Z-up metre structural solidity passes on `src_obj` -> `dst_obj`."""
    dst_obj.parent.mkdir(parents=True, exist_ok=True)
    verts: list[tuple[float, float, float]] = []
    vt_coords: list[tuple[float, float] | None] = []
    vts: list[str] = []
    vn_vecs: list[tuple[float, float, float] | None] = []
    vns: list[str] = []
    header_lines: list[str] = []
    raw_tris: list[tuple[str, str, list[tuple[int, int, int]]]] = []
    cur_grp = "g floor_mesh"
    cur_mtl = ""

    def p_idx(val: int, n: int) -> int:
        return val - 1 if val > 0 else n + val

    for raw in src_obj.read_text(encoding="utf-8", errors="ignore").splitlines():
        if raw.startswith("v "):
            p = raw.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif raw.startswith("vt "):
            vts.append(raw)
            p = raw.split()
            vt_coords.append((float(p[1]), float(p[2])) if len(p) >= 3 else None)
        elif raw.startswith("vn "):
            vns.append(raw)
            p = raw.split()
            vn_vecs.append((float(p[1]), float(p[2]), float(p[3])) if len(p) >= 4 else None)
        elif raw.startswith("mtllib ") or raw.startswith("o "):
            header_lines.append(raw)
        elif raw.startswith("g "):
            cur_grp = raw
        elif raw.startswith("usemtl "):
            cur_mtl = raw
        elif raw.startswith("f "):
            parts = raw.split()[1:]
            if len(parts) < 3:
                continue
            parsed = []
            for tok in parts:
                sp = tok.split("/")
                vi = p_idx(int(sp[0]), len(verts))
                ti = p_idx(int(sp[1]), len(vts)) if len(sp) > 1 and sp[1] else -1
                ni = p_idx(int(sp[2]), len(vns)) if len(sp) > 2 and sp[2] else -1
                parsed.append((vi, ti, ni))
            for i in range(1, len(parsed) - 1):
                raw_tris.append((cur_grp, cur_mtl, [parsed[0], parsed[i], parsed[i + 1]]))

    tex_by_mtl, kd_by_mtl = parse_mtl_maps(src_obj, header_lines)
    rgb_cache: dict[str, tuple[float, float, float] | None] = {}
    white_mtl = pick_bright_concrete_mtl(tex_by_mtl, kd_by_mtl, raw_tris)

    ltcolored0_mtl = ""
    iron30_mtls: set[str] = set()
    for _, umtl_cand, _ in raw_tris:
        m_nm = _mtl_name(umtl_cand)
        tp = tex_by_mtl.get(m_nm)
        t_low = tp.name.lower() if tp is not None else ""
        if not ltcolored0_mtl and "littletiles_ltcolored0" in t_low:
            ltcolored0_mtl = umtl_cand
        if "iron_block_-30" in t_low or "iron_block_-30" in m_nm.lower():
            iron30_mtls.add(umtl_cand)
    if not ltcolored0_mtl:
        for nm, tp in tex_by_mtl.items():
            if "littletiles_ltcolored0" in tp.name.lower():
                ltcolored0_mtl = f"usemtl {nm}"
                break

    def add_v(pt: tuple[float, float, float]) -> int:
        verts.append(pt)
        return len(verts) - 1

    def add_vt(uv: tuple[float, float] | None) -> int:
        if uv is None:
            return -1
        vts.append(f"vt {uv[0]:.6f} {uv[1]:.6f}")
        vt_coords.append(uv)
        return len(vts) - 1

    def add_vn(nrm: tuple[float, float, float] | None) -> int:
        if nrm is None:
            return -1
        vns.append(f"vn {nrm[0]:.6f} {nrm[1]:.6f} {nrm[2]:.6f}")
        vn_vecs.append(nrm)
        return len(vns) - 1

    def is_degenerate(p0: Any, p1: Any, p2: Any) -> bool:
        cr = np.cross(p1 - p0, p2 - p0)
        twice_area = float(np.linalg.norm(cr))
        max_e = float(max(np.linalg.norm(p1 - p0), np.linalg.norm(p2 - p1), np.linalg.norm(p0 - p2)))
        min_alt = (twice_area / max_e) if max_e > 1e-12 else 0.0
        return (0.5 * twice_area) < 5e-5 or min_alt < 5e-4

    stats: dict[str, int] = defaultdict(int)
    kept_tris: list[tuple[str, str, list[tuple[int, int, int]]]] = []
    v_arr = np.array(verts, dtype=np.float64) if verts else np.zeros((0, 3), dtype=np.float64)
    facade_min_z = (cfg.cap_walls_z - 3.0) if cfg.cap_walls_z is not None else ((float(v_arr[:, 2].min()) + 1.0) if len(v_arr) else 0.0)
    pre_room_guard: Any = None
    if cfg.strip_roof_z is not None and raw_tris:
        _, _, _pre_walk, _pre_stair = _detect_floor_z_and_polys(
            v_arr, raw_tris, float(cfg.strip_roof_z), tex_by_mtl, kd_by_mtl, floor_z_hint=cfg.floor_z
        )
        _guard_parts = [g for g in (_pre_walk, _pre_stair) if g is not None and not g.is_empty]
        if _guard_parts:
            pre_room_guard = unary_union(_guard_parts).buffer(0.25)

    for grp, umtl, tri_idx in raw_tris:
        p0, p1, p2 = v_arr[tri_idx[0][0]], v_arr[tri_idx[1][0]], v_arr[tri_idx[2][0]]
        cr = np.cross(p1 - p0, p2 - p0)
        twice_area = float(np.linalg.norm(cr))
        area = 0.5 * twice_area
        if cfg.purge_degenerate and is_degenerate(p0, p1, p2):
            stats["purged_degenerate"] += 1
            continue

        xs = (float(p0[0]), float(p1[0]), float(p2[0]))
        ys = (float(p0[1]), float(p1[1]), float(p2[1]))
        zs = (float(p0[2]), float(p1[2]), float(p2[2]))
        mx, my, mz = sum(xs) / 3.0, sum(ys) / 3.0, sum(zs) / 3.0

        if cfg.clip_bbox is not None:
            bx0, bx1, by0, by1 = cfg.clip_bbox
            if mx < bx0 or mx > bx1 or my < by0 or my > by1 or min(xs) < bx0 - 0.15 or max(xs) > bx1 + 0.15 or min(ys) < by0 - 0.15 or max(ys) > by1 + 0.15:
                stats["clipped_bbox"] += 1
                continue

        nz = float(cr[2] / twice_area) if twice_area > 1e-9 else 0.0
        if cfg.strip_stray_untex_teal and is_stray_untextured_teal_face(umtl, tex_by_mtl, kd_by_mtl, mx=mx, my=my, area=area, nz=nz):
            stats["stripped_untex_teal"] += 1
            continue

        if cfg.fix_brs_facade_tiles and ltcolored0_mtl and umtl in iron30_mtls:
            if abs(nz) < 0.25 and my >= 606.50 and mz >= facade_min_z:
                umtl = ltcolored0_mtl
                stats["fixed_facade_black"] += 1
                if any(tri_idx[k][1] < 0 for k in range(3)):
                    tri_idx = [(vi, add_vt((float(verts[vi][0]), float(verts[vi][2]))), ni) for vi, _ti, ni in tri_idx]

        if cfg.strip_roof_z is not None:
            z_cut = float(cfg.strip_roof_z)
            span_x, span_y = max(xs) - min(xs), max(ys) - min(ys)
            min_z, max_z = min(zs), max(zs)
            tri_dz = max_z - min_z
            if nz > 0.7 and mz <= z_cut + 0.05 and _is_terrace_ground_top(umtl, tex_by_mtl):
                kept_tris.append((grp, umtl, tri_idx))
                continue
            is_green_canopy = _is_dark_green_concrete_mtl(umtl, tex_by_mtl, kd_by_mtl, rgb_cache)
            is_sloped_green_canopy = (
                is_green_canopy
                and tri_dz >= 0.025
                and area <= 4.0
                and max_z <= z_cut + 0.02
            )
            is_roof_soffit = (
                (not is_sloped_green_canopy)
                and (
                    (nz < -0.7 and mz >= z_cut - 0.02)
                    or (nz <= -0.94 and tri_dz <= 0.025 and mz >= z_cut - 0.15)
                )
            )
            m_nm_r = _mtl_name(umtl)
            tp_r = tex_by_mtl.get(m_nm_r)
            hay_r = f"{m_nm_r.lower()} {tp_r.name.lower() if tp_r is not None else ''}"
            is_ceiling_bottom_at_roof = (
                "quartz_block_bottom" in hay_r
                and nz > 0.7
                and mz >= z_cut - 0.04
            )
            is_wide_slab = area > 2.5 and min(span_x, span_y) > 0.95
            strip_wide = is_wide_slab
            if is_wide_slab and nz > 0.7 and (z_cut - 0.02) <= mz < (z_cut + 0.02) and pre_room_guard is not None:
                tri_p_w = Polygon([(xs[0], ys[0]), (xs[1], ys[1]), (xs[2], ys[2])])
                if not tri_p_w.is_valid:
                    tri_p_w = tri_p_w.buffer(0)
                if tri_p_w.is_valid and tri_p_w.area > 1e-6:
                    strip_wide = (tri_p_w.intersection(pre_room_guard).area / tri_p_w.area) >= 0.15
                else:
                    strip_wide = False
            if (not is_sloped_green_canopy) and (
                min_z >= z_cut + 1e-4
                or is_roof_soffit
                or is_ceiling_bottom_at_roof
                or (nz > 0.7 and mz >= z_cut - 0.02 and (mz >= z_cut + 0.02 or strip_wide))
            ):
                stats["stripped_roof"] += 1
                continue
            if max_z > z_cut + 1e-4:
                if min_z >= z_cut - 1e-4:
                    stats["stripped_roof"] += 1
                    continue
                poly_in = [
                    (
                        verts[tri_idx[k][0]],
                        vt_coords[tri_idx[k][1]] if 0 <= tri_idx[k][1] < len(vt_coords) else None,
                        vn_vecs[tri_idx[k][2]] if 0 <= tri_idx[k][2] < len(vn_vecs) else None,
                    )
                    for k in range(3)
                ]
                poly_out = _clip_tri_below_z(poly_in, z_cut)
                if len(poly_out) < 3:
                    stats["stripped_roof"] += 1
                    continue
                stats["clipped_roof_crossing"] += 1
                new_corners = [(add_v(c[0]), add_vt(c[1]), add_vn(c[2])) for c in poly_out]
                for ci in range(1, len(new_corners) - 1):
                    c0, c1, c2 = new_corners[0], new_corners[ci], new_corners[ci + 1]
                    if cfg.purge_degenerate and is_degenerate(np.array(verts[c0[0]]), np.array(verts[c1[0]]), np.array(verts[c2[0]])):
                        continue
                    kept_tris.append((grp, umtl, [c0, c1, c2]))
                continue

        kept_tris.append((grp, umtl, tri_idx))

    stair_cut_caps: list[dict[str, Any]] = []
    if cfg.stair_cut_boxes and kept_tris:
        _stair_cut_tokens = ("quartz_block", "main_building-01", "main_building-02", "main_building-03")
        cut_specs = []
        for scb in cfg.stair_cut_boxes:
            c_toks = tuple(str(t).lower() for t in (scb.get("materials") or _stair_cut_tokens))
            cut_specs.append((
                float(scb["x_min"]),
                float(scb["x_max"]),
                float(scb["y_min"]),
                float(scb["y_max"]),
                float(scb["z_min"]),
                float(scb["z_max"]),
                c_toks,
            ))
            if isinstance(scb.get("end_cap"), dict):
                stair_cut_caps.append(dict(scb["end_cap"]))
        filtered_stair_tris: list[tuple[str, str, list[tuple[int, int, int]]]] = []
        for grp_s, umtl_s, tri_s in kept_tris:
            q0, q1, q2 = verts[tri_s[0][0]], verts[tri_s[1][0]], verts[tri_s[2][0]]
            cmx = (q0[0] + q1[0] + q2[0]) / 3.0
            cmy = (q0[1] + q1[1] + q2[1]) / 3.0
            cmz = (q0[2] + q1[2] + q2[2]) / 3.0
            m_nm_s = _mtl_name(umtl_s)
            tp_s = tex_by_mtl.get(m_nm_s)
            hay_cut = f"{m_nm_s.lower()} {tp_s.name.lower() if tp_s is not None else ''}"
            if any(
                x0_c <= cmx <= x1_c
                and y0_c <= cmy <= y1_c
                and z0_c <= cmz <= z1_c
                and any(tok in hay_cut for tok in toks_c)
                for x0_c, x1_c, y0_c, y1_c, z0_c, z1_c, toks_c in cut_specs
            ):
                stats["stair_cut_removed_tris"] += 1
                continue
            filtered_stair_tris.append((grp_s, umtl_s, tri_s))
        kept_tris = filtered_stair_tris

    if cfg.fix_brs_facade_tiles and ltcolored0_mtl and kept_tris:
        top_limit = float(cfg.cap_walls_z) if cfg.cap_walls_z is not None else max(v[2] for v in verts)
        lt_planes: dict[float, list[Polygon]] = defaultdict(list)
        v_np_f = np.array(verts, dtype=np.float64)
        for _g, umtl, t_idx in kept_tris:
            if umtl != ltcolored0_mtl:
                continue
            p0, p1, p2 = v_np_f[t_idx[0][0]], v_np_f[t_idx[1][0]], v_np_f[t_idx[2][0]]
            cr = np.cross(p1 - p0, p2 - p0)
            ln = float(np.linalg.norm(cr))
            if ln < 1e-9 or (cr[1] / ln) >= -0.90:
                continue
            my = float((p0[1] + p1[1] + p2[1]) / 3.0)
            if my < 606.50:
                continue
            poly_xz = Polygon([(float(p0[0]), float(p0[2])), (float(p1[0]), float(p1[2])), (float(p2[0]), float(p2[2]))])
            if poly_xz.is_valid and poly_xz.area > 1e-5:
                lt_planes[round(my, 2)].append(poly_xz)
        for y_plane, polys_xz in sorted(lt_planes.items()):
            if len(polys_xz) < 6:
                continue
            u_xz = unary_union(polys_xz).buffer(0)
            minx, _minz, maxx, maxz = u_xz.bounds
            if (maxx - minx) < 2.0 or maxz < top_limit - 0.50:
                continue
            top_strip = box(minx + 0.05, maxz - 1.25, maxx - 0.05, maxz)
            gaps = top_strip.difference(u_xz.buffer(0.01))
            gap_list = list(gaps.geoms) if hasattr(gaps, "geoms") else ([gaps] if not gaps.is_empty else [])
            for gap in gap_list:
                gx0, gz0, gx1, gz1 = gap.bounds
                if not (0.40 <= (gx1 - gx0) <= 1.25 and 0.40 <= (gz1 - gz0) <= 1.25 and 0.20 <= gap.area <= 1.40):
                    continue
                if (
                    u_xz.intersection(box(gx0 - 0.50, gz0, gx0, gz1)).area > 0.15
                    and u_xz.intersection(box(gx1, gz0, gx1 + 0.50, gz1)).area > 0.15
                    and u_xz.intersection(box(gx0, gz0 - 0.50, gx1, gz0)).area > 0.15
                ):
                    vn_ny = add_vn((0.0, -1.0, 0.0))
                    q_pts = [
                        ((gx0, y_plane, gz0), (0.0, 0.0)),
                        ((gx1, y_plane, gz0), (1.0, 0.0)),
                        ((gx1, y_plane, gz1), (1.0, 1.0)),
                        ((gx0, y_plane, gz1), (0.0, 1.0)),
                    ]
                    q_c = [(add_v(pt), add_vt(uv), vn_ny) for pt, uv in q_pts]
                    kept_tris.append(("g facade_tile_patches", ltcolored0_mtl, [q_c[0], q_c[1], q_c[2]]))
                    kept_tris.append(("g facade_tile_patches", ltcolored0_mtl, [q_c[0], q_c[2], q_c[3]]))
                    stats["patched_facade_holes"] += 2

    if cfg.purge_floating_detached and kept_tris:
        from engine.fixes.floor_rebuild import detect_floating_detached_faces

        v_np_fl = np.array(verts, dtype=np.float64)
        fv_fl = np.array([[t[0][0], t[1][0], t[2][0]] for _, _, t in kept_tris], dtype=np.int64)
        fl_mask, _ = detect_floating_detached_faces(
            v_np_fl,
            fv_fl,
            keep_bboxes=cfg.floating_keep_bboxes,
        )
        if fl_mask.any():
            kept_tris = [t for idx_t, t in enumerate(kept_tris) if not fl_mask[idx_t]]
            stats["purged_floating_detached"] = int(fl_mask.sum())

    if cfg.cap_walls_z is not None and kept_tris:
        cap_z_val = float(cfg.cap_walls_z)
        v_np_c = np.array(verts, dtype=np.float64)
        floor_z, floor_up_poly, walkable_floor_poly, stair_void_poly = _detect_floor_z_and_polys(
            v_np_c, kept_tris, cap_z_val, tex_by_mtl, kd_by_mtl, floor_z_hint=cfg.floor_z
        )
        stair_tread_exact = None
        if stair_void_poly is not None and not stair_void_poly.is_empty:
            up_stair_recs: list[tuple[Polygon, float, str]] = []
            for _grp, umtl, tri_idx in kept_tris:
                m_nm = _mtl_name(umtl)
                tp = tex_by_mtl.get(m_nm)
                tex_low = tp.name.lower() if tp is not None else ""
                hay_m = f"{m_nm.lower()} {tex_low}"
                if not any(tok in hay_m for tok in _STAIR_TOKENS):
                    continue
                p0, p1, p2 = v_np_c[tri_idx[0][0]], v_np_c[tri_idx[1][0]], v_np_c[tri_idx[2][0]]
                cr = np.cross(p1 - p0, p2 - p0)
                twice_a = float(np.linalg.norm(cr))
                if twice_a < 1e-8 or (cr[2] / twice_a) <= 0.70:
                    continue
                mz = float((p0[2] + p1[2] + p2[2]) / 3.0)
                poly = Polygon([(float(p0[0]), float(p0[1])), (float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1]))])
                if poly.is_valid and poly.area > 1e-4:
                    up_stair_recs.append((poly, mz, hay_m))
            _, stair_tread_exact = _extract_stair_polys(up_stair_recs, floor_z, cap_z_val)
        stair_buf = stair_void_poly.buffer(0.35, cap_style=3, join_style=2) if (stair_void_poly is not None and not stair_void_poly.is_empty) else None

        wall_faces: list[list[int]] = []
        for _, umtl, t in kept_tris:
            m_nm = _mtl_name(umtl)
            tp = tex_by_mtl.get(m_nm)
            tex_low = tp.name.lower() if tp is not None else ""
            hay_w = f"{m_nm.lower()} {tex_low}"
            if _is_non_wall_cap_mtl(umtl, tex_by_mtl, kd_by_mtl):
                # Include full-height vertical quartz_block_side wall skins (>= 0.50m tall) while
                # excluding horizontal quartz blocks, glass, iron mullions, and short stair risers.
                if "quartz_block_side" not in hay_w:
                    continue
                q0, q1, q2 = v_np_c[t[0][0]], v_np_c[t[1][0]], v_np_c[t[2][0]]
                cr_w = np.cross(q1 - q0, q2 - q0)
                ln_w = float(np.linalg.norm(cr_w))
                nz_w = abs(float(cr_w[2] / ln_w)) if ln_w > 1e-12 else 1.0
                dz_w = float(max(q0[2], q1[2], q2[2]) - min(q0[2], q1[2], q2[2]))
                max_z_w = float(max(q0[2], q1[2], q2[2]))
                if nz_w > 0.25 or (dz_w < 0.50 and max_z_w < (cap_z_val - 0.15)):
                    continue
            if stair_buf is not None and "ltcolored" in hay_w:
                p0, p1, p2 = v_np_c[t[0][0]], v_np_c[t[1][0]], v_np_c[t[2][0]]
                mx, my = float((p0[0] + p1[0] + p2[0]) / 3.0), float((p0[1] + p1[1] + p2[1]) / 3.0)
                if stair_buf.covers(Point(mx, my)):
                    continue
            wall_faces.append([t[0][0], t[1][0], t[2][0]])

        raw_cap = None
        tmesh = None
        thick_b2b_cores: Any = Polygon()
        if wall_faces:
            tmesh = trimesh.Trimesh(vertices=v_np_c, faces=np.array(wall_faces, dtype=np.int64), process=False)
            all_lines: list[Any] = []
            for dz in (0.08, 0.25):
                lines, _ = trimesh.intersections.mesh_plane(tmesh, [0, 0, 1], [0, 0, cap_z_val - dz], return_faces=True)
                if len(lines) > 0:
                    all_lines.extend(lines)
                    if dz == 0.08 and len(lines) >= 4:
                        break
            mid_slices: list[Any] = []
            for mid_dz in (2.35, 3.15):
                ml, _ = trimesh.intersections.mesh_plane(tmesh, [0, 0, 1], [0, 0, cap_z_val - mid_dz], return_faces=True)
                if len(ml) >= 4:
                    mid_slices.append(ml)
            if not mid_slices:
                for mid_dz in (1.80, 1.35):
                    ml, _ = trimesh.intersections.mesh_plane(tmesh, [0, 0, 1], [0, 0, cap_z_val - mid_dz], return_faces=True)
                    if len(ml) >= 4:
                        mid_slices.append(ml)
                        break

            b2b_cores = _extract_back_to_back_wall_cores(tmesh, cap_z_val - 0.08, max_thick=0.88)
            if b2b_cores is not None and not b2b_cores.is_empty:
                if stair_void_poly is not None and not stair_void_poly.is_empty:
                    stair_void_poly = _safe_diff(stair_void_poly, b2b_cores)
                    stair_buf = stair_void_poly.buffer(0.35, cap_style=3, join_style=2) if not stair_void_poly.is_empty else None
                if stair_tread_exact is not None and not stair_tread_exact.is_empty:
                    stair_tread_exact = _safe_diff(stair_tread_exact, b2b_cores)
            if cfg.uniform_white_top_caps and (cap_z_val - floor_z) >= 1.5:
                tb_top = _extract_back_to_back_wall_cores(
                    tmesh,
                    cap_z_val - 0.08,
                    max_thick=2.20,
                    min_thick=0.88,
                    reject_intervening_above=0.88,
                )
                tb_deep = _extract_back_to_back_wall_cores(
                    tmesh,
                    cap_z_val - 0.55,
                    max_thick=2.20,
                    min_thick=0.88,
                    reject_intervening_above=0.88,
                )
                tm_all_out = trimesh.Trimesh(
                    vertices=v_np_c,
                    faces=np.array([[t[0][0], t[1][0], t[2][0]] for _, _, t in kept_tris], dtype=np.int64),
                    process=False,
                )
                out_top = _extract_outward_closed_polygons(tm_all_out, cap_z_val - 0.08)
                out_deep = _extract_outward_closed_polygons(tm_all_out, cap_z_val - 0.55)
                if (
                    tb_top is not None and not tb_top.is_empty
                    and tb_deep is not None and not tb_deep.is_empty
                    and out_top is not None and not out_top.is_empty
                    and out_deep is not None and not out_deep.is_empty
                ):
                    thick_b2b_cores = (
                        tb_top.intersection(tb_deep)
                        .intersection(out_top)
                        .intersection(out_deep)
                        .buffer(0)
                    )
                    if not thick_b2b_cores.is_empty:
                        if stair_void_poly is not None and not stair_void_poly.is_empty:
                            thick_b2b_cores = _safe_diff(thick_b2b_cores, stair_void_poly)
                        if stair_tread_exact is not None and not stair_tread_exact.is_empty:
                            thick_b2b_cores = _safe_diff(thick_b2b_cores, stair_tread_exact)
            combined_b2b = (
                unary_union([g for g in (b2b_cores, thick_b2b_cores) if g is not None and not g.is_empty]).buffer(0)
                if (thick_b2b_cores is not None and not thick_b2b_cores.is_empty)
                else b2b_cores
            )
            raw_cap = _morph_cap_poly(
                all_lines,
                mid_slices=mid_slices if mid_slices else None,
                stair_void_poly=stair_void_poly,
                walkable_floor_poly=walkable_floor_poly,
                b2b_cores=combined_b2b,
            )
            top_segs = [
                LineString([(float(seg[0][0]), float(seg[0][1])), (float(seg[1][0]), float(seg[1][1]))])
                for seg in all_lines
                if (seg[0][0] - seg[1][0]) ** 2 + (seg[0][1] - seg[1][1]) ** 2 > 1e-6
            ]
            stroke_u = unary_union([s.buffer(0.004, cap_style=3, join_style=2) for s in top_segs]).buffer(0) if top_segs else None
            if raw_cap is not None and not raw_cap.is_empty and cfg.columns_json and cfg.building and cfg.floor and stroke_u is not None and not stroke_u.is_empty:
                raw_cap, n_cols = _apply_columns_json_to_cap(
                    raw_cap, stroke_u, cfg.columns_json, cfg.building, cfg.floor, stair_void_poly
                )
                stats["blueprint_columns_closed"] += n_cols

            mid_stair_excl = stair_void_poly.buffer(0.15) if (stair_void_poly is not None and not stair_void_poly.is_empty) else None
            stats["enclosed_mid_columns_capped"] = int(stats.get("enclosed_mid_columns_capped", 0))
            if stroke_u is not None and not stroke_u.is_empty:
                mid_polys: list[Polygon] = []
                for _grp, _umtl, tri_idx in kept_tris:
                    p0, p1, p2 = verts[tri_idx[0][0]], verts[tri_idx[1][0]], verts[tri_idx[2][0]]
                    ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                    vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                    cnx = uy * vz - uz * vy
                    cny = uz * vx - ux * vz
                    cnz = ux * vy - uy * vx
                    ln = math.sqrt(cnx * cnx + cny * cny + cnz * cnz)
                    if ln <= 1e-12 or (cnz / ln) <= 0.95:
                        continue
                    mz_t = (p0[2] + p1[2] + p2[2]) / 3.0
                    if not ((floor_z + 0.50) <= mz_t <= (cap_z_val - 0.10)):
                        continue
                    tp_m = Polygon([(p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])])
                    if tp_m.is_valid and tp_m.area > 1e-5:
                        mid_polys.append(tp_m)
                if mid_polys:
                    mid_u = unary_union(mid_polys).buffer(0)
                    if mid_stair_excl is not None and not mid_u.is_empty:
                        mid_u = mid_u.difference(mid_stair_excl).buffer(0)
                    if walkable_floor_poly is not None and not walkable_floor_poly.is_empty and not mid_u.is_empty:
                        mid_u = mid_u.difference(walkable_floor_poly.buffer(0.05)).buffer(0)
                    if raw_cap is not None and not raw_cap.is_empty and not mid_u.is_empty:
                        mid_u = mid_u.difference(raw_cap).buffer(0)
                    if not mid_u.is_empty:
                        stroke_buf = stroke_u.buffer(0.22)
                        mid_parts = [mid_u] if mid_u.geom_type == "Polygon" else [g for g in getattr(mid_u, "geoms", []) if g.geom_type == "Polygon"]
                        mid_cap_additions = [
                            mp.buffer(0.01, cap_style=3, join_style=2)
                            for mp in mid_parts
                            if 0.15 <= mp.area <= 16.0
                            and mp.exterior.length > 1e-4
                            and (mp.exterior.intersection(stroke_buf).length / mp.exterior.length) >= 0.70
                        ]
                        if mid_cap_additions:
                            raw_cap = unary_union(([raw_cap] if raw_cap is not None and not raw_cap.is_empty else []) + mid_cap_additions).buffer(0)
                            stats["enclosed_mid_columns_capped"] += len(mid_cap_additions)

        # Determine dominant UV scale on white concrete
        uv_ratios: list[float] = []
        for _grp, umtl, tri_idx in kept_tris:
            if umtl != white_mtl:
                continue
            t_idxs = [tri_idx[k][1] for k in range(3)]
            if any(not (0 <= ti < len(vt_coords) and vt_coords[ti] is not None) for ti in t_idxs):
                continue
            e3 = float(np.linalg.norm(
                np.array(verts[tri_idx[1][0]], dtype=np.float64) - np.array(verts[tri_idx[0][0]], dtype=np.float64)
            ))
            u0, u1 = vt_coords[t_idxs[0]], vt_coords[t_idxs[1]]
            assert u0 is not None and u1 is not None
            eu = math.hypot(u1[0] - u0[0], u1[1] - u0[1])
            if e3 > 0.1 and eu > 1e-4:
                uv_ratios.append(eu / e3)
                if len(uv_ratios) >= 200:
                    break
        cap_uv_scale = float(max(0.5, min(2.5, float(np.median(uv_ratios))))) if uv_ratios else 1.0

        if stair_cut_caps:
            st_cap_cnt = 0
            for ec in stair_cut_caps:
                axis = str(ec.get("axis", "x")).lower()
                coord = float(ec["coord"])
                nsign = -1.0 if float(ec.get("normal_sign", -1.0)) < 0 else 1.0
                if axis == "x":
                    y0_e, y1_e = float(ec["y_min"]), float(ec["y_max"])
                    z0_e, z1_e = float(ec["z_min"]), float(ec["z_max"])
                    nrm_e = (nsign, 0.0, 0.0)
                    if nsign < 0:
                        pts_q = [(coord, y1_e, z0_e), (coord, y0_e, z0_e), (coord, y0_e, z1_e), (coord, y1_e, z1_e)]
                    else:
                        pts_q = [(coord, y0_e, z0_e), (coord, y1_e, z0_e), (coord, y1_e, z1_e), (coord, y0_e, z1_e)]
                    u_span, v_span = abs(y1_e - y0_e), abs(z1_e - z0_e)
                else:
                    x0_e, x1_e = float(ec["x_min"]), float(ec["x_max"])
                    z0_e, z1_e = float(ec["z_min"]), float(ec["z_max"])
                    nrm_e = (0.0, nsign, 0.0)
                    if nsign < 0:
                        pts_q = [(x0_e, coord, z0_e), (x1_e, coord, z0_e), (x1_e, coord, z1_e), (x0_e, coord, z1_e)]
                    else:
                        pts_q = [(x1_e, coord, z0_e), (x0_e, coord, z0_e), (x0_e, coord, z1_e), (x1_e, coord, z1_e)]
                    u_span, v_span = abs(x1_e - x0_e), abs(z1_e - z0_e)
                vn_e = add_vn(nrm_e)
                c0 = (add_v(pts_q[0]), add_vt((0.0, 0.0)), vn_e)
                c1 = (add_v(pts_q[1]), add_vt((u_span * cap_uv_scale, 0.0)), vn_e)
                c2 = (add_v(pts_q[2]), add_vt((u_span * cap_uv_scale, v_span * cap_uv_scale)), vn_e)
                c3 = (add_v(pts_q[3]), add_vt((0.0, v_span * cap_uv_scale)), vn_e)
                kept_tris.append(("g stair_section_caps", white_mtl, [c0, c1, c2]))
                kept_tris.append(("g stair_section_caps", white_mtl, [c0, c2, c3]))
                st_cap_cnt += 2
            stats["stair_cut_cap_tris"] = st_cap_cnt
            v_np_c = np.array(verts, dtype=np.float64)

        canopy_excl: Any | None = None
        if raw_cap is not None and not raw_cap.is_empty:
            canopy_top_polys: list[Polygon] = []
            for _grp_c, umtl_c, tri_idx_c in kept_tris:
                is_lt_louver = "ltcolored" in _mtl_name(umtl_c).lower()
                if not is_lt_louver and not _is_dark_green_concrete_mtl(umtl_c, tex_by_mtl, kd_by_mtl, rgb_cache):
                    continue
                q0, q1, q2 = verts[tri_idx_c[0][0]], verts[tri_idx_c[1][0]], verts[tri_idx_c[2][0]]
                tri_dz_c = max(q0[2], q1[2], q2[2]) - min(q0[2], q1[2], q2[2])
                if tri_dz_c < 0.025:
                    continue
                mz_c = (q0[2] + q1[2] + q2[2]) / 3.0
                if not ((cap_z_val - 0.45) <= mz_c <= (cap_z_val + 0.02)):
                    continue
                ux, uy, uz = q1[0] - q0[0], q1[1] - q0[1], q1[2] - q0[2]
                vx, vy, vz = q2[0] - q0[0], q2[1] - q0[1], q2[2] - q0[2]
                cnx, cny, cnz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                ln_c = math.sqrt(cnx * cnx + cny * cny + cnz * cnz)
                max_canopy_area = 8.0 if is_lt_louver else 4.0
                if ln_c > 1e-12 and (cnz / ln_c) > 0.70 and (0.5 * ln_c) <= max_canopy_area:
                    cp = Polygon([(q0[0], q0[1]), (q1[0], q1[1]), (q2[0], q2[1])])
                    if cp.is_valid and cp.area > 1e-6:
                        canopy_top_polys.append(cp)
            if canopy_top_polys:
                canopy_excl = unary_union(canopy_top_polys).buffer(0)
                raw_cap = _safe_diff(raw_cap, canopy_excl)

        if raw_cap is not None and not raw_cap.is_empty:
            green_top_polys: list[Polygon] = []
            for _g, umtl, tri_idx in kept_tris:
                if not _is_dark_green_concrete_mtl(umtl, tex_by_mtl, kd_by_mtl, rgb_cache):
                    continue
                p0 = np.array(verts[tri_idx[0][0]], dtype=np.float64)
                p1 = np.array(verts[tri_idx[1][0]], dtype=np.float64)
                p2 = np.array(verts[tri_idx[2][0]], dtype=np.float64)
                cr = np.cross(p1 - p0, p2 - p0)
                ln = float(np.linalg.norm(cr))
                mean_z = float(p0[2] + p1[2] + p2[2]) / 3.0
                if ln > 1e-12 and (cr[2] / ln) > 0.90 and abs(mean_z - cap_z_val) <= 0.04:
                    gp = Polygon([(float(p0[0]), float(p0[1])), (float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1]))])
                    if gp.is_valid and gp.area > 1e-6:
                        green_top_polys.append(gp)
            wide_green_parts: list[Polygon] = []
            if green_top_polys:
                gu = unary_union(green_top_polys).buffer(0.01, join_style=2).buffer(-0.01, join_style=2).buffer(0)
                gu_parts = [gu] if gu.geom_type == "Polygon" else [gm for gm in getattr(gu, "geoms", []) if gm.geom_type == "Polygon"]
                wide_green_parts = [gm for gm in gu_parts if not gm.buffer(-0.25).is_empty]
            wide_green_cap = unary_union(wide_green_parts).buffer(0.02) if wide_green_parts else None

            cap_guard = raw_cap.buffer(0.015)
            wall_core_inner = raw_cap.buffer(-0.04)
            absorbed_polys: list[Any] = []
            preserved_polys: list[Any] = []
            preserved_green_items: list[tuple[Polygon, str]] = []
            filtered_tris: list[tuple[str, str, list[tuple[int, int, int]]]] = []
            for grp, umtl, tri_idx in kept_tris:
                p0 = np.array(verts[tri_idx[0][0]], dtype=np.float64)
                p1 = np.array(verts[tri_idx[1][0]], dtype=np.float64)
                p2 = np.array(verts[tri_idx[2][0]], dtype=np.float64)
                cr = np.cross(p1 - p0, p2 - p0)
                ln = float(np.linalg.norm(cr))
                mean_z = float(p0[2] + p1[2] + p2[2]) / 3.0
                max_z_tri = float(max(p0[2], p1[2], p2[2]))
                nz_tri = float(cr[2] / ln) if ln > 1e-12 else 0.0
                tri_dz_t = float(max_z_tri - min(p0[2], p1[2], p2[2]))
                is_sloped_green_t = (
                    _is_dark_green_concrete_mtl(umtl, tex_by_mtl, kd_by_mtl, rgb_cache)
                    and tri_dz_t >= 0.025
                    and (0.5 * ln) <= 4.0
                    and max_z_tri <= (cap_z_val + 0.02)
                )

                # Strip internal hollow wall-core downward soffit teeth trapped inside capped solid cores
                if (
                    not is_sloped_green_t
                    and nz_tri < -0.75
                    and ((cap_z_val - 0.16) if cfg.uniform_white_top_caps else (cap_z_val - 0.85)) <= mean_z <= (cap_z_val + 0.04)
                    and not _is_non_wall_cap_mtl(umtl, tex_by_mtl, kd_by_mtl)
                    and not _is_terrace_ground_top(umtl, tex_by_mtl)
                ):
                    mx, my = float(p0[0] + p1[0] + p2[0]) / 3.0, float(p0[1] + p1[1] + p2[1]) / 3.0
                    in_stair = stair_buf is not None and stair_buf.covers(Point(mx, my))
                    if not in_stair and wall_core_inner is not None and not wall_core_inner.is_empty:
                        if wall_core_inner.covers(Point(mx, my)):
                            stats["stripped_internal_wall_soffits"] += 1
                            continue

                is_dark_green_tri = _is_dark_green_concrete_mtl(umtl, tex_by_mtl, kd_by_mtl, rgb_cache)
                is_cap_level_green = (
                    is_dark_green_tri
                    and ln > 1e-12
                    and nz_tri > 0.65
                    and (abs(mean_z - cap_z_val) <= 0.04 or ((cap_z_val - 0.45) <= mean_z <= (cap_z_val + 0.04) and max_z_tri >= (cap_z_val - 0.04)))
                )
                if ln > 1e-12 and ((nz_tri > 0.90 and abs(mean_z - cap_z_val) <= 0.04) or is_cap_level_green):
                    tpoly = Polygon([(float(p0[0]), float(p0[1])), (float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1]))])
                    if tpoly.is_valid and tpoly.area > 1e-6:
                        m_nm = _mtl_name(umtl)
                        tp_m = tex_by_mtl.get(m_nm)
                        tex_low = tp_m.name.lower() if tp_m is not None else ""
                        is_stair_mtl = any(tok in f"{m_nm.lower()} {tex_low}" for tok in _STAIR_TOKENS)
                        if _is_terrace_ground_top(umtl, tex_by_mtl) or is_stair_mtl:
                            filtered_tris.append((grp, umtl, tri_idx))
                            preserved_polys.append(tpoly)
                            continue
                        is_bright_conc = (umtl == white_mtl) or (
                            "concrete_white" in tex_low and not is_dark_green_tri
                        )
                        if is_bright_conc and nz_tri > 0.90 and abs(mean_z - cap_z_val) <= 0.04:
                            absorbed_polys.append(tpoly)
                            continue
                        inter_a = tpoly.intersection(raw_cap).area if tpoly.intersects(raw_cap) else 0.0
                        if cap_guard.covers(tpoly.centroid) or ((inter_a / tpoly.area) >= 0.25) or is_cap_level_green:
                            if is_dark_green_tri:
                                if (
                                    cfg.uniform_white_top_caps
                                    and not is_sloped_green_t
                                    and nz_tri > 0.90
                                    and abs(mean_z - cap_z_val) <= 0.04
                                ):
                                    absorbed_polys.append(tpoly)
                                    continue
                                filtered_tris.append((grp, umtl, tri_idx))
                                preserved_polys.append(tpoly)
                                preserved_green_items.append((tpoly, umtl))
                                continue
                            if "ltcolored" in tex_low or "glass" in tex_low:
                                filtered_tris.append((grp, umtl, tri_idx))
                                continue
                            if (inter_a / tpoly.area) >= 0.90 and tpoly.area < 0.25:
                                continue
                            filtered_tris.append((grp, umtl, tri_idx))
                            preserved_polys.append(tpoly)
                            continue
                filtered_tris.append((grp, umtl, tri_idx))
            kept_tris = filtered_tris

            absorbed_cap_u = unary_union(absorbed_polys).buffer(0) if absorbed_polys else Polygon()
            if not absorbed_cap_u.is_empty:
                if canopy_excl is not None and not canopy_excl.is_empty:
                    absorbed_cap_u = _safe_diff(absorbed_cap_u, canopy_excl)
                if stair_tread_exact is not None and not stair_tread_exact.is_empty:
                    absorbed_cap_u = _safe_diff(absorbed_cap_u, stair_tread_exact.buffer(-0.02))
            if absorbed_polys:
                raw_cap = unary_union([raw_cap] + absorbed_polys).buffer(0)
            kept_top_init: list[Polygon] = []
            for _g_kt, _u_kt, t_kt in kept_tris:
                p0k, p1k, p2k = verts[t_kt[0][0]], verts[t_kt[1][0]], verts[t_kt[2][0]]
                mzk = (p0k[2] + p1k[2] + p2k[2]) / 3.0
                if mzk < (cap_z_val - 0.15):
                    continue
                uxk, uyk, uzk = p1k[0] - p0k[0], p1k[1] - p0k[1], p1k[2] - p0k[2]
                vxk, vyk, vzk = p2k[0] - p0k[0], p2k[1] - p0k[1], p2k[2] - p0k[2]
                cnxk, cnyk, cnzk = uyk * vzk - uzk * vyk, uzk * vxk - uxk * vzk, uxk * vyk - uyk * vxk
                lnk = math.sqrt(cnxk * cnxk + cnyk * cnyk + cnzk * cnzk)
                if lnk > 1e-12 and (cnzk / lnk) > 0.70:
                    pk = Polygon([(p0k[0], p0k[1]), (p1k[0], p1k[1]), (p2k[0], p2k[1])])
                    if pk.is_valid and pk.area > 1e-6:
                        kept_top_init.append(pk)
            if kept_top_init or preserved_polys:
                raw_cap = _safe_diff(raw_cap, unary_union(kept_top_init + preserved_polys).buffer(0))

            mid_enclosed_u = Polygon()
            if tmesh is not None and (cap_z_val - floor_z) >= 1.5:
                fn_mid = tmesh.face_normals
                slice_zs_mid: list[float] = []
                if (cap_z_val - floor_z) >= 2.0:
                    slice_zs_mid.append(floor_z + 1.3)
                z_upper_mid = cap_z_val - 0.85
                if z_upper_mid > (floor_z + 0.15) and all(abs(z_upper_mid - prev_z) >= 0.25 for prev_z in slice_zs_mid):
                    slice_zs_mid.append(z_upper_mid)
                mid_rings: list[Polygon] = []
                for z_msl in slice_zs_mid:
                    lines_mid, f_mid = trimesh.intersections.mesh_plane(
                        tmesh, [0, 0, 1], [0, 0, z_msl], return_faces=True
                    )
                    mid_segs = [
                        LineString([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))]).buffer(0.05, cap_style=3, join_style=2, mitre_limit=1.2)
                        for s, fi_m in zip(lines_mid, f_mid)
                        if abs(float(fn_mid[int(fi_m), 2])) <= 0.25 and (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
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

            def _is_valid_wall_pocket(hp: Polygon) -> bool:
                if hp.buffer(-0.28).is_empty:
                    return True
                if (not absorbed_cap_u.is_empty) and (hp.intersection(absorbed_cap_u).area / max(hp.area, 1e-9)) >= 0.50:
                    return True
                return (not mid_enclosed_u.is_empty) and (
                    mid_enclosed_u.covers(hp.representative_point())
                    or (hp.intersection(mid_enclosed_u).area / max(hp.area, 1e-9)) >= 0.50
                )

            # Close narrow hollow wall cavities next to stairwells/perimeter piers (even over continuous quartz slabs)
            if raw_cap is not None and not raw_cap.is_empty:
                thin_slot_fills: list[Polygon] = []
                comb_parts = [raw_cap] + list(preserved_polys)
                if stroke_u is not None and not stroke_u.is_empty:
                    comb_parts.append(stroke_u.buffer(0.03, cap_style=3, join_style=2, mitre_limit=1.2))
                comb_final = unary_union(comb_parts).buffer(0)
                rc_polys = [comb_final] if comb_final.geom_type == "Polygon" else [g for g in getattr(comb_final, "geoms", []) if g.geom_type == "Polygon"]
                st_guard_final = stair_tread_exact if (stair_tread_exact is not None and not stair_tread_exact.is_empty) else stair_void_poly
                for rp in rc_polys:
                    for ring in rp.interiors:
                        hp = Polygon(ring)
                        if not (0.005 <= hp.area <= 12.0) or not hp.buffer(-0.65).is_empty:
                            continue
                        if not _is_valid_wall_pocket(hp):
                            continue
                        if hp.area > 2.5 and st_guard_final is not None and not st_guard_final.is_empty and hp.intersects(st_guard_final):
                            if (hp.intersection(st_guard_final).area / max(hp.area, 1e-9)) >= 0.15:
                                continue
                        thin_slot_fills.append(hp.buffer(0.03, cap_style=3, join_style=2, mitre_limit=1.2))
                if thin_slot_fills:
                    fills_u = unary_union(thin_slot_fills).buffer(0)
                    if preserved_polys:
                        fills_u = _safe_diff(fills_u, unary_union(preserved_polys).buffer(0))
                    if not fills_u.is_empty:
                        raw_cap = unary_union([raw_cap, fills_u]).buffer(0)

            stair_stringer_poly = None
            stair_stringer_items: list[tuple[Polygon, str]] = []
            if stair_void_poly is not None and not stair_void_poly.is_empty:
                st_zone = stair_void_poly.buffer(0.85, cap_style=3, join_style=2)
                st_sx0, st_sy0, st_sx1, st_sy1 = st_zone.bounds
                st_wall_faces: list[list[int]] = []
                for _, umtl, tri_idx in kept_tris:
                    if _is_non_wall_cap_mtl(umtl, tex_by_mtl, kd_by_mtl) or _is_terrace_ground_top(umtl, tex_by_mtl):
                        continue
                    m_nm = _mtl_name(umtl)
                    tp_s = tex_by_mtl.get(m_nm)
                    tex_s = tp_s.name.lower() if tp_s is not None else ""
                    if any(tok in f"{m_nm.lower()} {tex_s}" for tok in _STAIR_TOKENS):
                        continue
                    p0, p1, p2 = v_np_c[tri_idx[0][0]], v_np_c[tri_idx[1][0]], v_np_c[tri_idx[2][0]]
                    if max(p0[2], p1[2], p2[2]) < (cap_z_val - 0.15):
                        continue
                    if max(p0[0], p1[0], p2[0]) < st_sx0 or min(p0[0], p1[0], p2[0]) > st_sx1 or max(p0[1], p1[1], p2[1]) < st_sy0 or min(p0[1], p1[1], p2[1]) > st_sy1:
                        continue
                    st_wall_faces.append([tri_idx[0][0], tri_idx[1][0], tri_idx[2][0]])
                if st_wall_faces:
                    st_mesh = trimesh.Trimesh(vertices=v_np_c, faces=np.array(st_wall_faces, dtype=np.int64), process=False)
                    st_lines, _ = trimesh.intersections.mesh_plane(st_mesh, [0, 0, 1], [0, 0, cap_z_val - 0.04], return_faces=True)
                    long_st_segs = [
                        LineString([(float(seg[0][0]), float(seg[0][1])), (float(seg[1][0]), float(seg[1][1]))])
                        for seg in st_lines
                        if (seg[0][0] - seg[1][0]) ** 2 + (seg[0][1] - seg[1][1]) ** 2 > 1e-6
                        and st_zone.intersects(Point(0.5 * (seg[0][0] + seg[1][0]), 0.5 * (seg[0][1] + seg[1][1])))
                    ]
                    if long_st_segs:
                        st_stroke = unary_union([s.buffer(0.004, cap_style=3, join_style=2) for s in long_st_segs]).buffer(0)
                        st_stroke_parts = [st_stroke] if st_stroke.geom_type == "Polygon" else [g for g in getattr(st_stroke, "geoms", []) if g.geom_type == "Polygon"]
                        # Keep only continuous wall/stringer runs (>= 0.35m span) so discrete baluster bars are not merged
                        wall_strokes = [
                            gp for gp in st_stroke_parts
                            if max(gp.bounds[2] - gp.bounds[0], gp.bounds[3] - gp.bounds[1]) >= 0.35
                        ]
                        if wall_strokes:
                            st_closed = unary_union(wall_strokes).buffer(0.145, cap_style=3, join_style=2, mitre_limit=1.2).buffer(-0.147, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0)
                            if stair_tread_exact is not None and not stair_tread_exact.is_empty:
                                st_closed = st_closed.difference(stair_tread_exact.buffer(-0.02)).buffer(0)
                            if preserved_polys:
                                st_closed = st_closed.difference(unary_union(preserved_polys).buffer(0)).buffer(0)
                            st_clean = st_closed.buffer(-0.015, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0.015, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0)
                            st_parts = [st_clean] if st_clean.geom_type == "Polygon" else [g for g in getattr(st_clean, "geoms", []) if g.geom_type == "Polygon"]
                            kept_st = [sp for sp in st_parts if sp.area >= 0.02]
                            if kept_st:
                                stair_stringer_poly = unary_union(kept_st).buffer(0)
                                for sp in kept_st:
                                    sp_mtl = (
                                        white_mtl
                                        if cfg.uniform_white_top_caps
                                        else _pick_dominant_stringer_mtl(
                                            kept_tris, verts, sp, cap_z_val, tex_by_mtl, kd_by_mtl, white_mtl
                                        )
                                    )
                                    stair_stringer_items.append((sp, sp_mtl))

                if stair_stringer_items:
                    # Merge white-concrete stair stringers seamlessly back into raw_cap to avoid hairline seams
                    white_str_polys = [sp for sp, m in stair_stringer_items if m == white_mtl]
                    colored_str_items = [(sp, m) for sp, m in stair_stringer_items if m != white_mtl]
                    if white_str_polys:
                        raw_cap = unary_union(([raw_cap] if (raw_cap is not None and not raw_cap.is_empty) else []) + white_str_polys).buffer(0)
                        seam_closed = raw_cap.buffer(0.025, join_style=2, mitre_limit=1.2).buffer(-0.025, join_style=2, mitre_limit=1.2).buffer(0)
                        if stair_tread_exact is not None and not stair_tread_exact.is_empty:
                            seam_closed = seam_closed.difference(stair_tread_exact.buffer(-0.005)).buffer(0)
                        if preserved_polys:
                            seam_closed = seam_closed.difference(unary_union(preserved_polys).buffer(0)).buffer(0)
                        raw_cap = seam_closed
                    stair_stringer_items = colored_str_items
                    stair_stringer_poly = unary_union([sp for sp, _ in colored_str_items]).buffer(0) if colored_str_items else None

            if stair_stringer_poly is not None and not stair_stringer_poly.is_empty:
                st_excl = stair_stringer_poly.buffer(0)
                if raw_cap is not None and not raw_cap.is_empty:
                    raw_cap = raw_cap.difference(st_excl).buffer(0)
                if stair_buf is not None and raw_cap is not None and not raw_cap.is_empty:
                    rc_parts = [raw_cap] if raw_cap.geom_type == "Polygon" else [g for g in getattr(raw_cap, "geoms", []) if g.geom_type == "Polygon"]
                    rc_kept = [
                        g for g in rc_parts
                        if not (stair_buf.intersects(g) and (g.area < 0.08 or g.buffer(-0.02).is_empty))
                    ]
                    raw_cap = unary_union(rc_kept).buffer(0) if rc_kept else Polygon()
                # Convert small white cap tips touching non-white stair stringers to match stringer material
                if raw_cap is not None and not raw_cap.is_empty:
                    st_adj_band = stair_stringer_poly.buffer(0.03)
                    rc_parts2 = [raw_cap] if raw_cap.geom_type == "Polygon" else [g for g in getattr(raw_cap, "geoms", []) if g.geom_type == "Polygon"]
                    rc_final: list[Polygon] = []
                    moved_to_str: list[Polygon] = []
                    for g in rc_parts2:
                        if g.area <= 0.35 and g.intersects(st_adj_band):
                            dom_mtl = _pick_dominant_stringer_mtl(kept_tris, verts, g, cap_z_val, tex_by_mtl, kd_by_mtl, white_mtl)
                            if dom_mtl != white_mtl:
                                stair_stringer_items.append((g, dom_mtl))
                                moved_to_str.append(g)
                                continue
                        rc_final.append(g)
                    if moved_to_str:
                        raw_cap = unary_union(rc_final).buffer(0) if rc_final else Polygon()
                        stair_stringer_poly = unary_union([stair_stringer_poly] + moved_to_str).buffer(0)
                st_strip_excl = stair_stringer_poly
                # Strip any pre-existing non-landing cap_z fragments overlapping non-white stair_stringer_poly
                cleaned_kept: list[tuple[str, str, list[tuple[int, int, int]]]] = []
                for grp, umtl, tri_idx in kept_tris:
                    m_nm_c = _mtl_name(umtl)
                    tp_c_mtl = tex_by_mtl.get(m_nm_c)
                    tex_c_low = tp_c_mtl.name.lower() if tp_c_mtl is not None else ""
                    if _is_terrace_ground_top(umtl, tex_by_mtl) or any(tok in f"{m_nm_c.lower()} {tex_c_low}" for tok in _STAIR_TOKENS):
                        cleaned_kept.append((grp, umtl, tri_idx))
                        continue
                    p0, p1, p2 = verts[tri_idx[0][0]], verts[tri_idx[1][0]], verts[tri_idx[2][0]]
                    mz_t = (p0[2] + p1[2] + p2[2]) / 3.0
                    ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                    vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                    cnx, cny, cnz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                    ln = math.sqrt(cnx * cnx + cny * cny + cnz * cnz)
                    if ln > 1e-12 and (cnz / ln) > 0.90 and abs(mz_t - cap_z_val) <= 0.04:
                        tp_c = Polygon([(p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])])
                        if tp_c.is_valid and tp_c.area > 1e-9 and tp_c.intersects(st_strip_excl):
                            if (tp_c.intersection(st_strip_excl).area / tp_c.area) >= 0.30:
                                continue
                    cleaned_kept.append((grp, umtl, tri_idx))
                kept_tris = cleaned_kept

            if raw_cap is not None and not raw_cap.is_empty and canopy_excl is not None:
                raw_cap = _safe_diff(raw_cap, canopy_excl)

            # Build exact kept top-cap polygons (matching audit exact_top_cap_polys) & real lintel soffits
            kept_top_cap_polys: list[Polygon] = []
            slit_ref_top_polys: list[Polygon] = []
            lintel_soffit_polys: list[Polygon] = []
            for _g_kt, _u_kt, t_kt in kept_tris:
                p0k, p1k, p2k = verts[t_kt[0][0]], verts[t_kt[1][0]], verts[t_kt[2][0]]
                mzk = (p0k[2] + p1k[2] + p2k[2]) / 3.0
                max_zk = max(p0k[2], p1k[2], p2k[2])
                uxk, uyk, uzk = p1k[0] - p0k[0], p1k[1] - p0k[1], p1k[2] - p0k[2]
                vxk, vyk, vzk = p2k[0] - p0k[0], p2k[1] - p0k[1], p2k[2] - p0k[2]
                cnxk, cnyk, cnzk = uyk * vzk - uzk * vyk, uzk * vxk - uxk * vzk, uxk * vyk - uyk * vxk
                lnk = math.sqrt(cnxk * cnxk + cnyk * cnyk + cnzk * cnzk)
                if lnk <= 1e-12:
                    continue
                nzk = cnzk / lnk
                m_nm_kt = _mtl_name(_u_kt)
                tp_kt = tex_by_mtl.get(m_nm_kt)
                hay_kt = f"{_g_kt.lower()} {m_nm_kt.lower()} {tp_kt.name.lower() if tp_kt is not None else ''}"
                is_wall_hole_kt = not any(tok in hay_kt for tok in ("glass", "ltcolored", "stair", "railing", "baluster"))
                if nzk > 0.70 and (mzk >= (cap_z_val - 0.35) or max_zk >= (cap_z_val - 0.05)):
                    pk = Polygon([(p0k[0], p0k[1]), (p1k[0], p1k[1]), (p2k[0], p2k[1])])
                    if pk.is_valid and pk.area > 1e-6:
                        if is_wall_hole_kt:
                            slit_ref_top_polys.append(pk)
                        if mzk >= (cap_z_val - 0.15) and (is_wall_hole_kt or not cfg.uniform_white_top_caps):
                            kept_top_cap_polys.append(pk)
                elif nzk < -0.70 and (cap_z_val - 1.05) <= mzk <= (cap_z_val - 0.05):
                    ps = Polygon([(p0k[0], p0k[1]), (p1k[0], p1k[1]), (p2k[0], p2k[1])])
                    if ps.is_valid and ps.area > 1e-6:
                        lintel_soffit_polys.append(ps)
            pres_u_final = unary_union(kept_top_cap_polys).buffer(0) if kept_top_cap_polys else Polygon()

            # Prune unsupported synthetic cap overhangs / sharp miter needles protruding over corridors/doorways BEFORE pocket/slit closure
            if (
                raw_cap is not None
                and not raw_cap.is_empty
                and tmesh is not None
                and (cap_z_val - floor_z) >= 1.2
            ):
                z_deep = cap_z_val - 0.55
                lines_deep, _ = trimesh.intersections.mesh_plane(tmesh, [0, 0, 1], [0, 0, z_deep], return_faces=True)
                if len(lines_deep) > 0:
                    deep_segs = [
                        LineString([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))])
                        for s in lines_deep
                        if (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
                    ]
                    if deep_segs:
                        from shapely.ops import polygonize as _poly_deep

                        deep_b2b = _extract_back_to_back_wall_cores(tmesh, z_deep, max_thick=0.95)
                        deep_out = _extract_outward_closed_polygons(tmesh, z_deep)
                        deep_stroke = unary_union([s.buffer(0.03, cap_style=3, join_style=2, mitre_limit=1.2) for s in deep_segs]).buffer(0)
                        deep_morph = deep_stroke.buffer(0.52, cap_style=3, join_style=2, mitre_limit=1.2).buffer(-0.52, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0)
                        deep_closed = [
                            gp for gp in _poly_deep(unary_union(deep_segs))
                            if gp.is_valid and gp.area >= 0.02 and gp.buffer(-1.5).is_empty and _is_valid_wall_pocket(gp)
                        ]
                        deep_stroke_seal = unary_union([s.buffer(0.04, cap_style=3, join_style=2, mitre_limit=1.2) for s in deep_segs]).buffer(0)
                        for d_part in ([deep_stroke_seal] if deep_stroke_seal.geom_type == "Polygon" else [g for g in getattr(deep_stroke_seal, "geoms", []) if g.geom_type == "Polygon"]):
                            for ring in d_part.interiors:
                                hp = Polygon(ring)
                                if hp.is_valid and 0.02 <= hp.area <= 4.0 and hp.buffer(-1.2).is_empty and _is_valid_wall_pocket(hp):
                                    deep_closed.append(hp.buffer(0.04, cap_style=3, join_style=2, mitre_limit=1.2))
                        mid_terrace_u = None
                        if cfg.uniform_white_top_caps:
                            mid_terrace_polys: list[Polygon] = []
                            for _g_mt, _u_mt, t_mt in kept_tris:
                                p0m, p1m, p2m = verts[t_mt[0][0]], verts[t_mt[1][0]], verts[t_mt[2][0]]
                                mzm = (p0m[2] + p1m[2] + p2m[2]) / 3.0
                                if not ((floor_z + 0.25) <= mzm <= (cap_z_val - 0.15)):
                                    continue
                                uxm, uym, uzm = p1m[0] - p0m[0], p1m[1] - p0m[1], p1m[2] - p0m[2]
                                vxm, vym, vzm = p2m[0] - p0m[0], p2m[1] - p0m[1], p2m[2] - p0m[2]
                                cxm, cym, czm = uym * vzm - uzm * vym, uzm * vxm - uxm * vzm, uxm * vym - uym * vxm
                                lnm = math.sqrt(cxm * cxm + cym * cym + czm * czm)
                                if lnm <= 1e-12 or (czm / lnm) <= 0.70:
                                    continue
                                m_nm_mt = _mtl_name(_u_mt)
                                tp_mt = tex_by_mtl.get(m_nm_mt)
                                hay_mt = f"{m_nm_mt.lower()} {tp_mt.name.lower() if tp_mt is not None else ''}"
                                if _is_terrace_ground_top(_u_mt, tex_by_mtl) or any(tok in hay_mt for tok in _STAIR_TOKENS):
                                    pm = Polygon([(p0m[0], p0m[1]), (p1m[0], p1m[1]), (p2m[0], p2m[1])])
                                    if pm.is_valid and pm.area > 1e-5:
                                        mid_terrace_polys.append(pm)
                            if mid_terrace_polys:
                                mid_terrace_u = unary_union(mid_terrace_polys).buffer(0.05)
                        if cfg.uniform_white_top_caps:
                            sup_parts = (
                                [
                                    g
                                    for g in (
                                        absorbed_cap_u,
                                        deep_b2b,
                                        thick_b2b_cores,
                                        deep_stroke.buffer(0.32, cap_style=3, join_style=2, mitre_limit=1.2),
                                        deep_morph,
                                    )
                                    if g is not None and not g.is_empty
                                ]
                                + deep_closed
                                + lintel_soffit_polys
                                + list(preserved_polys)
                            )
                        else:
                            sup_parts = (
                                [g for g in (absorbed_cap_u, deep_b2b, deep_out, deep_morph) if g is not None and not g.is_empty]
                                + deep_closed
                                + lintel_soffit_polys
                                + list(preserved_polys)
                            )
                        if stair_stringer_poly is not None and not stair_stringer_poly.is_empty:
                            sup_parts.append(stair_stringer_poly)
                        valid_cap_sup = unary_union(sup_parts).buffer(0.02, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0)
                        if mid_terrace_u is not None and not mid_terrace_u.is_empty:
                            # Protect enclosed wall/column cores + raw top caps even when raised terrace floors run underneath them
                            wall_core_protect: list[Any] = [
                                g for g in (absorbed_cap_u, deep_b2b, thick_b2b_cores, b2b_cores) if g is not None and not g.is_empty
                            ] + list(deep_closed)
                            if stroke_u is not None and not stroke_u.is_empty:
                                st_enc = stroke_u.buffer(0.03, cap_style=3, join_style=2)
                                for sg in ([st_enc] if st_enc.geom_type == "Polygon" else [g for g in getattr(st_enc, "geoms", []) if g.geom_type == "Polygon"]):
                                    for rg_s in sg.interiors:
                                        ps_enc = Polygon(rg_s)
                                        if ps_enc.is_valid and 0.01 <= ps_enc.area <= 8.0 and ps_enc.buffer(-0.65).is_empty:
                                            wall_core_protect.append(ps_enc.buffer(0.03, cap_style=3, join_style=2))
                            mid_terrace_cut = (
                                _safe_diff(mid_terrace_u, unary_union(wall_core_protect).buffer(0.02))
                                if wall_core_protect
                                else mid_terrace_u
                            )
                            # Keep direct thin wall strokes over mid-height landings, prune open cantilever bridge lids
                            keep_wall_rim = deep_stroke.buffer(0.18, cap_style=3, join_style=2, mitre_limit=1.2)
                            valid_cap_sup = unary_union([_safe_diff(valid_cap_sup, mid_terrace_cut), valid_cap_sup.intersection(keep_wall_rim)]).buffer(0)
                        raw_cap = raw_cap.intersection(valid_cap_sup).buffer(0)
                        raw_cap = raw_cap.buffer(-0.015, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0.015, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0)

            # Residual closed-pocket hole-closer bounded by stroke_u + remaining non-glass vertical framing at cap_z - 0.08
            if raw_cap is not None and not raw_cap.is_empty:
                z_chk = cap_z_val - 0.08
                chk_faces: list[list[int]] = []
                v_np_chk = np.array(verts, dtype=np.float64)
                for _g_c, umtl_c, t_c in kept_tris:
                    m_nm_k = _mtl_name(umtl_c)
                    tp_k = tex_by_mtl.get(m_nm_k)
                    hay_k = f"{m_nm_k.lower()} {tp_k.name.lower() if tp_k is not None else ''}"
                    if "glass" in hay_k:
                        continue
                    if not (_is_non_wall_cap_mtl(umtl_c, tex_by_mtl, kd_by_mtl) or "ltcolored" in hay_k):
                        continue
                    q0, q1, q2 = v_np_chk[t_c[0][0]], v_np_chk[t_c[1][0]], v_np_chk[t_c[2][0]]
                    if not (min(q0[2], q1[2], q2[2]) <= z_chk <= max(q0[2], q1[2], q2[2])):
                        continue
                    cr_k = np.cross(q1 - q0, q2 - q0)
                    ln_k = float(np.linalg.norm(cr_k))
                    if ln_k > 1e-12 and abs(float(cr_k[2] / ln_k)) <= 0.25:
                        chk_faces.append([t_c[0][0], t_c[1][0], t_c[2][0]])
                chk_segs: list[Any] = []
                if chk_faces:
                    chk_mesh = trimesh.Trimesh(vertices=v_np_chk, faces=np.array(chk_faces, dtype=np.int64), process=False)
                    chk_lines, _ = trimesh.intersections.mesh_plane(chk_mesh, [0, 0, 1], [0, 0, z_chk], return_faces=True)
                    chk_segs = [
                        LineString([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))]).buffer(0.03, cap_style=3, join_style=2)
                        for s in chk_lines
                        if (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
                    ]
                all_top_parts: list[Any] = [raw_cap]
                if stroke_u is not None and not stroke_u.is_empty:
                    all_top_parts.append(stroke_u.buffer(0.03, cap_style=3, join_style=2))
                if kept_top_cap_polys:
                    all_top_parts.extend(kept_top_cap_polys)
                if chk_segs:
                    all_top_parts.append(unary_union(chk_segs).buffer(0))
                if stair_stringer_poly is not None and not stair_stringer_poly.is_empty:
                    all_top_parts.append(stair_stringer_poly)
                comb_top = unary_union(all_top_parts).buffer(0)
                ct_polys = [comb_top] if comb_top.geom_type == "Polygon" else [g for g in getattr(comb_top, "geoms", []) if g.geom_type == "Polygon"]
                res_fills: list[Polygon] = []
                for rp in ct_polys:
                    for ring in rp.interiors:
                        hp = Polygon(ring)
                        if not (0.005 <= hp.area <= 2.5) or not hp.buffer(-0.65).is_empty:
                            continue
                        if not _is_valid_wall_pocket(hp):
                            continue
                        if canopy_excl is not None and hp.intersects(canopy_excl):
                            if (hp.intersection(canopy_excl).area / max(hp.area, 1e-9)) >= 0.15:
                                continue
                        res_fills.append(hp.buffer(0.03, cap_style=3, join_style=2, mitre_limit=1.2))
                if res_fills:
                    rf_u = unary_union(res_fills).buffer(0)
                    if not pres_u_final.is_empty:
                        rf_u = _safe_diff(rf_u, pres_u_final)
                    if stair_stringer_poly is not None and not stair_stringer_poly.is_empty:
                        rf_u = _safe_diff(rf_u, stair_stringer_poly)
                    if canopy_excl is not None and not canopy_excl.is_empty:
                        rf_u = _safe_diff(rf_u, canopy_excl)
                    if not rf_u.is_empty:
                        raw_cap = unary_union([raw_cap, rf_u]).buffer(0)

            # Post-res_fills audit-aligned cantilever guard when uniform_white_top_caps=True
            if (
                cfg.uniform_white_top_caps
                and raw_cap is not None
                and not raw_cap.is_empty
                and (cap_z_val - floor_z) >= 1.5
                and kept_tris
            ):
                v_np_chk2 = np.array(verts, dtype=np.float64)
                kept_faces_all: list[list[int]] = []
                wall_faces_aud: list[list[int]] = []
                sloped_st_aud: list[Polygon] = []
                for g_k2, u_k2, t_k2 in kept_tris:
                    kept_faces_all.append([t_k2[0][0], t_k2[1][0], t_k2[2][0]])
                    m_nm_k2 = _mtl_name(u_k2)
                    tp_k2 = tex_by_mtl.get(m_nm_k2)
                    hay_k2 = f"{g_k2.lower()} {m_nm_k2.lower()} {tp_k2.name.lower() if tp_k2 is not None else ''}"
                    if not any(tok in hay_k2 for tok in ("glass", "ltcolored", "stair", "railing", "baluster")):
                        wall_faces_aud.append([t_k2[0][0], t_k2[1][0], t_k2[2][0]])
                    q0, q1, q2 = v_np_chk2[t_k2[0][0]], v_np_chk2[t_k2[1][0]], v_np_chk2[t_k2[2][0]]
                    cr_a = np.cross(q1 - q0, q2 - q0)
                    ln_a = float(np.linalg.norm(cr_a))
                    if ln_a > 1e-12:
                        nz_a = float(cr_a[2] / ln_a)
                        mz_a = float((q0[2] + q1[2] + q2[2]) / 3.0)
                        if 0.15 < abs(nz_a) < 0.93 and (0.5 * ln_a) >= 0.15 and (floor_z - 0.80) <= mz_a <= (cap_z_val - 0.20):
                            sp_a = Polygon([(float(q0[0]), float(q0[1])), (float(q1[0]), float(q1[1])), (float(q2[0]), float(q2[1]))])
                            if sp_a.is_valid and sp_a.area > 1e-6:
                                sloped_st_aud.append(sp_a)
                if wall_faces_aud and kept_faces_all:
                    tm_wall_cur = trimesh.Trimesh(vertices=v_np_chk2, faces=np.array(wall_faces_aud, dtype=np.int64), process=False)
                    z_deep_a = cap_z_val - 0.55
                    ls_a, f_a = trimesh.intersections.mesh_plane(tm_wall_cur, [0, 0, 1], [0, 0, z_deep_a], return_faces=True)
                    fn_wall_a = tm_wall_cur.face_normals
                    deep_segs_a = [
                        LineString([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))])
                        for s, fi_a in zip(ls_a, f_a)
                        if abs(float(fn_wall_a[int(fi_a), 2])) <= 0.25
                        and (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
                    ]
                    if len(deep_segs_a) >= 6:
                        deep_stroke_a = unary_union([s.buffer(0.03, cap_style=3, join_style=2, mitre_limit=1.2) for s in deep_segs_a]).buffer(0)
                        deep_morph_a = deep_stroke_a.buffer(0.52, cap_style=3, join_style=2, mitre_limit=1.2).buffer(-0.52, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0)
                        deep_closed_a = [
                            gp for gp in polygonize(unary_union(deep_segs_a))
                            if gp.is_valid and gp.area >= 0.02 and gp.buffer(-1.5).is_empty
                        ]
                        deep_seal_a = unary_union([s.buffer(0.04, cap_style=3, join_style=2, mitre_limit=1.2) for s in deep_segs_a]).buffer(0)
                        for d_p in ([deep_seal_a] if deep_seal_a.geom_type == "Polygon" else [g for g in getattr(deep_seal_a, "geoms", []) if g.geom_type == "Polygon"]):
                            for ring_a in d_p.interiors:
                                hp_a = Polygon(ring_a)
                                if hp_a.is_valid and 0.02 <= hp_a.area <= 4.0 and hp_a.buffer(-1.2).is_empty:
                                    deep_closed_a.append(hp_a.buffer(0.04, cap_style=3, join_style=2, mitre_limit=1.2))
                        aud_parts: list[Any] = [
                            deep_stroke_a.buffer(0.32, cap_style=3, join_style=2, mitre_limit=1.2),
                            deep_morph_a,
                        ] + deep_closed_a + list(lintel_soffit_polys)
                        if thick_b2b_cores is not None and not thick_b2b_cores.is_empty:
                            aud_parts.append(thick_b2b_cores)
                        if sloped_st_aud:
                            aud_parts.append(unary_union(sloped_st_aud).buffer(0.35))
                        audit_sup_u = unary_union([p for p in aud_parts if p is not None and not p.is_empty]).buffer(0)
                        # Identify enclosed wall-core rings at cap_z - 0.08 so we never punch uncapped_wall_core_holes
                        ls_h_a, f_h_a = trimesh.intersections.mesh_plane(tm_wall_cur, [0, 0, 1], [0, 0, cap_z_val - 0.08], return_faces=True)
                        h_segs_a = [
                            LineString([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))]).buffer(0.03, cap_style=3, join_style=2)
                            for s, fi_h in zip(ls_h_a, f_h_a)
                            if abs(float(fn_wall_a[int(fi_h), 2])) <= 0.25 and (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
                        ]
                        enc_core_u = Polygon()
                        if h_segs_a:
                            wall_ring_u = unary_union(h_segs_a).buffer(0)
                            enc_rings_a: list[Polygon] = []
                            for gm_w in ([wall_ring_u] if wall_ring_u.geom_type == "Polygon" else [g for g in getattr(wall_ring_u, "geoms", []) if g.geom_type == "Polygon"]):
                                for rg_w in gm_w.interiors:
                                    pw = Polygon(rg_w)
                                    if pw.is_valid and 0.015 <= pw.area <= 2.5 and pw.buffer(-0.65).is_empty:
                                        if (
                                            pw.buffer(-0.28).is_empty
                                            or ((not absorbed_cap_u.is_empty) and (pw.intersection(absorbed_cap_u).area / max(pw.area, 1e-9)) >= 0.50)
                                            or ((not mid_enclosed_u.is_empty) and (mid_enclosed_u.covers(pw.representative_point()) or (pw.intersection(mid_enclosed_u).area / max(pw.area, 1e-9)) >= 0.50))
                                        ):
                                            enc_rings_a.append(pw.buffer(0.03, cap_style=3, join_style=2))
                            if enc_rings_a:
                                enc_core_u = unary_union(enc_rings_a).buffer(0)
                        cant_raw = _safe_diff(raw_cap, audit_sup_u)
                        if cant_raw is not None and not cant_raw.is_empty:
                            tm_kept_cur = trimesh.Trimesh(vertices=v_np_chk2, faces=np.array(kept_faces_all, dtype=np.int64), process=False)
                            cands_c = [cant_raw] if cant_raw.geom_type == "Polygon" else [g for g in getattr(cant_raw, "geoms", []) if g.geom_type == "Polygon"]
                            cant_drop: list[Polygon] = []
                            for cp_a in cands_c:
                                if 0.025 <= cp_a.area <= 8.0:
                                    cpt_a = cp_a.representative_point()
                                    if (not enc_core_u.is_empty) and enc_core_u.covers(cpt_a) and cp_a.buffer(-0.65).is_empty:
                                        continue
                                    locs_a, _, _ = tm_kept_cur.ray.intersects_location(
                                        [[float(cpt_a.x), float(cpt_a.y), float(cap_z_val - 0.02)]],
                                        [[0.0, 0.0, -1.0]],
                                    )
                                    z_bel_a = float(locs_a[:, 2].max()) if len(locs_a) > 0 else -999.0
                                    if z_bel_a < (cap_z_val - 1.08):
                                        from_absorbed = (
                                            not absorbed_cap_u.is_empty
                                            and (cp_a.intersection(absorbed_cap_u).area / max(cp_a.area, 1e-9)) >= 0.50
                                        )
                                        if from_absorbed:
                                            over_air = z_bel_a < (floor_z - 1.5)
                                            over_floor = (
                                                abs(z_bel_a - floor_z) <= 0.35
                                                or (
                                                    walkable_floor_poly is not None
                                                    and not walkable_floor_poly.is_empty
                                                    and (
                                                        walkable_floor_poly.covers(cpt_a)
                                                        or (cp_a.intersection(walkable_floor_poly).area / max(cp_a.area, 1e-9)) >= 0.25
                                                    )
                                                )
                                            )
                                            if not (over_air or over_floor):
                                                continue
                                        if h_segs_a and cp_a.buffer(-0.65).is_empty:
                                            rem_cap_a = _safe_diff(raw_cap, cp_a.buffer(0.005))
                                            comb_t = unary_union(([rem_cap_a] if rem_cap_a and not rem_cap_a.is_empty else []) + list(kept_top_cap_polys) + h_segs_a).buffer(0)
                                            creates_hole = False
                                            cp_hit = cp_a.buffer(0.03)
                                            for gm_t in ([comb_t] if comb_t.geom_type == "Polygon" else [g for g in getattr(comb_t, "geoms", []) if g.geom_type == "Polygon"]):
                                                for rg_t in gm_t.interiors:
                                                    hp_t = Polygon(rg_t)
                                                    if hp_t.is_valid and 0.015 <= hp_t.area <= 2.5 and hp_t.buffer(-0.65).is_empty and hp_t.intersects(cp_hit):
                                                        if (
                                                            hp_t.buffer(-0.28).is_empty
                                                            or ((not mid_enclosed_u.is_empty) and (mid_enclosed_u.covers(hp_t.representative_point()) or (hp_t.intersection(mid_enclosed_u).area / max(hp_t.area, 1e-9)) >= 0.50))
                                                        ):
                                                            creates_hole = True
                                                            break
                                                if creates_hole:
                                                    break
                                            if creates_hole:
                                                continue
                                        cant_drop.append(cp_a)
                            if cant_drop:
                                raw_cap = _safe_diff(raw_cap, unary_union(cant_drop).buffer(0.005))
                        if raw_cap is not None and not raw_cap.is_empty and absorbed_cap_u is not None and not absorbed_cap_u.is_empty:
                            tight_parts: list[Any] = [
                                deep_stroke_a.buffer(0.02, cap_style=3, join_style=2, mitre_limit=1.2),
                                deep_morph_a,
                            ] + deep_closed_a + list(lintel_soffit_polys)
                            if thick_b2b_cores is not None and not thick_b2b_cores.is_empty:
                                tight_parts.append(thick_b2b_cores)
                            if sloped_st_aud:
                                tight_parts.append(unary_union(sloped_st_aud).buffer(0.35))
                            if enc_core_u is not None and not enc_core_u.is_empty:
                                tight_parts.append(enc_core_u)
                            if mid_enclosed_u is not None and not mid_enclosed_u.is_empty:
                                tight_parts.append(mid_enclosed_u)
                            tight_sup_u = unary_union([p for p in tight_parts if p is not None and not p.is_empty]).buffer(0)
                            abs_collar_raw = _safe_diff(raw_cap.intersection(absorbed_cap_u), tight_sup_u)
                            if abs_collar_raw is not None and not abs_collar_raw.is_empty:
                                collar_cands = [abs_collar_raw] if abs_collar_raw.geom_type == "Polygon" else [g for g in getattr(abs_collar_raw, "geoms", []) if g.geom_type == "Polygon"]
                                collar_drop: list[Polygon] = []
                                for cp_k in collar_cands:
                                    if not (0.005 <= cp_k.area <= 8.0):
                                        continue
                                    cpt_k = cp_k.representative_point()
                                    if (not enc_core_u.is_empty) and enc_core_u.covers(cpt_k):
                                        continue
                                    locs_k, _, _ = tm_wall_cur.ray.intersects_location(
                                        [[float(cpt_k.x), float(cpt_k.y), float(cap_z_val - 0.02)]],
                                        [[0.0, 0.0, -1.0]],
                                    )
                                    z_bel_wall = float(locs_k[:, 2].max()) if len(locs_k) > 0 else -999.0
                                    if z_bel_wall >= (cap_z_val - 0.40):
                                        continue
                                    if h_segs_a and cp_k.buffer(-0.65).is_empty:
                                        rem_cap_k = _safe_diff(raw_cap, cp_k.buffer(0.005))
                                        comb_k = unary_union(([rem_cap_k] if rem_cap_k and not rem_cap_k.is_empty else []) + list(kept_top_cap_polys) + h_segs_a).buffer(0)
                                        creates_hole_k = False
                                        cp_hit_k = cp_k.buffer(0.03)
                                        for gm_k in ([comb_k] if comb_k.geom_type == "Polygon" else [g for g in getattr(comb_k, "geoms", []) if g.geom_type == "Polygon"]):
                                            for rg_k in gm_k.interiors:
                                                hp_k = Polygon(rg_k)
                                                if hp_k.is_valid and 0.015 <= hp_k.area <= 2.5 and hp_k.buffer(-0.65).is_empty and hp_k.intersects(cp_hit_k):
                                                    if (
                                                        hp_k.buffer(-0.28).is_empty
                                                        or ((not mid_enclosed_u.is_empty) and (mid_enclosed_u.covers(hp_k.representative_point()) or (hp_k.intersection(mid_enclosed_u).area / max(hp_k.area, 1e-9)) >= 0.50))
                                                    ):
                                                        creates_hole_k = True
                                                        break
                                            if creates_hole_k:
                                                break
                                        if creates_hole_k:
                                            continue
                                    collar_drop.append(cp_k)
                                if collar_drop:
                                    drop_collar_u = unary_union(collar_drop).buffer(0.005)
                                    raw_cap = _safe_diff(raw_cap, drop_collar_u)
                                    absorbed_cap_u = _safe_diff(absorbed_cap_u, drop_collar_u)
                                    stats["pruned_absorbed_collar_polys"] = len(collar_drop)

            # Unified top-cap slit closure: eliminate <=8 cm hairline seams while preserving exact stair/canopy cutouts
            if raw_cap is not None and not raw_cap.is_empty:
                if canopy_excl is not None and not canopy_excl.is_empty:
                    raw_cap = _safe_diff(raw_cap, canopy_excl)
                all_cap_parts = [raw_cap] + list(slit_ref_top_polys)
                if stair_stringer_poly is not None and not stair_stringer_poly.is_empty:
                    all_cap_parts.append(stair_stringer_poly)
                all_cap_u = unary_union(all_cap_parts).buffer(0)
                slit_closed = all_cap_u.buffer(0.04, cap_style=3, join_style=2, mitre_limit=1.2).buffer(-0.04, cap_style=3, join_style=2, mitre_limit=1.2).buffer(0)
                slits = _safe_diff(slit_closed, all_cap_u)
                st_tread_excl = stair_tread_exact.buffer(-0.005) if (stair_tread_exact is not None and not stair_tread_exact.is_empty) else None
                all_cap_band = all_cap_u.buffer(0.01)
                slit_fills: list[Polygon] = []
                for sp in ([slits] if slits.geom_type == "Polygon" else [g for g in getattr(slits, "geoms", []) if g.geom_type == "Polygon"]):
                    if not (1e-5 <= sp.area <= 0.50) or not sp.buffer(-0.045).is_empty:
                        continue
                    per_s = max(float(sp.exterior.length), 1e-6)
                    border_ratio = float(sp.exterior.intersection(all_cap_band).length) / per_s
                    if border_ratio < 0.55:
                        continue
                    is_enclosed_hairline = (border_ratio >= 0.80 and sp.area <= 0.05)
                    if not is_enclosed_hairline:
                        if st_tread_excl is not None and sp.intersects(st_tread_excl):
                            if (sp.intersection(st_tread_excl).area / max(sp.area, 1e-9)) >= 0.10:
                                continue
                        if canopy_excl is not None and not canopy_excl.is_empty and sp.intersects(canopy_excl):
                            if (sp.intersection(canopy_excl).area / max(sp.area, 1e-9)) >= 0.10:
                                continue
                    slit_fills.append(sp)
                    if slit_fills:
                        raw_cap = unary_union([raw_cap] + slit_fills).buffer(0)
                if cfg.uniform_white_top_caps and (raw_cap is not None) and (not raw_cap.is_empty) and (not mid_enclosed_u.is_empty):
                    notch_closed = (
                        raw_cap.buffer(0.45, join_style=2)
                        .buffer(-0.45, join_style=2)
                        .buffer(0)
                    )
                    notches = _safe_diff(notch_closed, raw_cap)
                    cap_band_n = raw_cap.buffer(0.03)
                    mid_band_n = unary_union([p for p in (mid_enclosed_u, absorbed_cap_u) if p is not None and not p.is_empty]).buffer(0.15)
                    notch_fills: list[Polygon] = []
                    for np_i in ([notches] if notches.geom_type == "Polygon" else [g for g in getattr(notches, "geoms", []) if g.geom_type == "Polygon"]):
                        if not (0.01 <= np_i.area <= 0.65):
                            continue
                        per_n = max(float(np_i.exterior.length), 1e-6)
                        perim_ratio = float(np_i.exterior.intersection(cap_band_n).length) / per_n
                        if perim_ratio < 0.55:
                            continue
                        if (np_i.intersection(mid_band_n).area / max(np_i.area, 1e-9)) < 0.50:
                            continue
                        if canopy_excl is not None and not canopy_excl.is_empty:
                            if (np_i.intersection(canopy_excl).area / max(np_i.area, 1e-9)) >= 0.15:
                                continue
                        if stair_tread_exact is not None and not stair_tread_exact.is_empty:
                            if (np_i.intersection(stair_tread_exact).area / max(np_i.area, 1e-9)) >= 0.15:
                                continue
                        notch_fills.append(np_i)
                    if notch_fills:
                        raw_cap = unary_union([raw_cap] + notch_fills).buffer(0)
                if not pres_u_final.is_empty:
                    raw_cap = _safe_diff(raw_cap, pres_u_final)
                if stair_stringer_poly is not None and not stair_stringer_poly.is_empty:
                    raw_cap = _safe_diff(raw_cap, stair_stringer_poly)

            if cfg.cover_bays:
                bay_cap_polys: list[Polygon] = []
                bay_specs: list[tuple[float, float, float, float, float, float]] = []
                for cb in cfg.cover_bays:
                    bx0, bx1 = float(cb["x_min"]), float(cb["x_max"])
                    by0, by1 = float(cb["y_min"]), float(cb["y_max"])
                    bz0 = float(cb.get("z_bottom", floor_z or 0.0))
                    bz1 = float(cb.get("z_top", cap_z_val))
                    if bx1 > bx0 and by1 > by0 and bz1 > bz0:
                        bay_cap_polys.append(box(bx0, by0, bx1, by1))
                        bay_specs.append((bx0, bx1, by0, by1, bz0, bz1))
                if bay_specs:
                    kept_tris = [
                        (g_b, u_b, t_b)
                        for (g_b, u_b, t_b) in kept_tris
                        if not any(
                            (bx0 + 0.05) <= ((verts[t_b[0][0]][0] + verts[t_b[1][0]][0] + verts[t_b[2][0]][0]) / 3.0) <= (bx1 - 0.05)
                            and (by0 + 0.05) <= ((verts[t_b[0][0]][1] + verts[t_b[1][0]][1] + verts[t_b[2][0]][1]) / 3.0) <= (by1 - 0.05)
                            and (bz0 + 0.05) <= ((verts[t_b[0][0]][2] + verts[t_b[1][0]][2] + verts[t_b[2][0]][2]) / 3.0) <= (bz1 - 0.05)
                            for bx0, bx1, by0, by1, bz0, bz1 in bay_specs
                        )
                    ]
                    raw_cap = unary_union(([raw_cap] if (raw_cap is not None and not raw_cap.is_empty) else []) + bay_cap_polys).buffer(0)
            else:
                bay_specs = []

            # Build dark-green vs white wall material zones at cap_z - 0.08 so synthesized wall caps inherit wall material
            preserved_green_u = unary_union([pg for pg, _ in preserved_green_items]).buffer(0) if preserved_green_items else Polygon()
            default_green_mtl = preserved_green_items[0][1] if preserved_green_items else ""
            green_vert_faces: list[list[int]] = []
            white_vert_faces: list[list[int]] = []
            z_mat_slice = cap_z_val - 0.08
            green_mtl_counts: dict[str, int] = defaultdict(int)
            for _g_m, umtl_m, t_m in kept_tris:
                if _is_non_wall_cap_mtl(umtl_m, tex_by_mtl, kd_by_mtl) or _is_terrace_ground_top(umtl_m, tex_by_mtl):
                    continue
                q0, q1, q2 = v_np_c[t_m[0][0]], v_np_c[t_m[1][0]], v_np_c[t_m[2][0]]
                if not (min(q0[2], q1[2], q2[2]) <= z_mat_slice <= max(q0[2], q1[2], q2[2])):
                    continue
                cr_m = np.cross(q1 - q0, q2 - q0)
                ln_m = float(np.linalg.norm(cr_m))
                if ln_m <= 1e-12 or abs(float(cr_m[2] / ln_m)) > 0.25:
                    continue
                if _is_dark_green_concrete_mtl(umtl_m, tex_by_mtl, kd_by_mtl, rgb_cache):
                    green_vert_faces.append([t_m[0][0], t_m[1][0], t_m[2][0]])
                    green_mtl_counts[umtl_m] += 1
                else:
                    m_nm_w = _mtl_name(umtl_m)
                    tp_w = tex_by_mtl.get(m_nm_w)
                    tex_w_low = tp_w.name.lower() if tp_w is not None else ""
                    if umtl_m == white_mtl or "concrete_white" in tex_w_low:
                        white_vert_faces.append([t_m[0][0], t_m[1][0], t_m[2][0]])
            if not default_green_mtl and green_mtl_counts:
                default_green_mtl = max(green_mtl_counts.items(), key=lambda kv: kv[1])[0]
            green_vert_u = Polygon()
            if green_vert_faces:
                gm_t = trimesh.Trimesh(vertices=v_np_c, faces=np.array(green_vert_faces, dtype=np.int64), process=False)
                gl_m, _ = trimesh.intersections.mesh_plane(gm_t, [0, 0, 1], [0, 0, z_mat_slice], return_faces=True)
                g_segs = [LineString([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))]).buffer(0.02, cap_style=3) for s in gl_m if (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6]
                if g_segs:
                    green_vert_u = unary_union(g_segs).buffer(0)
            white_vert_u = Polygon()
            if white_vert_faces:
                wm_t = trimesh.Trimesh(vertices=v_np_c, faces=np.array(white_vert_faces, dtype=np.int64), process=False)
                wl_m, _ = trimesh.intersections.mesh_plane(wm_t, [0, 0, 1], [0, 0, z_mat_slice], return_faces=True)
                w_segs = [LineString([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))]).buffer(0.02, cap_style=3) for s in wl_m if (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6]
                if w_segs:
                    white_vert_u = unary_union(w_segs).buffer(0)
            green_comp_u = Polygon()
            if raw_cap is not None and not raw_cap.is_empty and not preserved_green_u.is_empty:
                pg_band = preserved_green_u.buffer(0.03)
                g_comps: list[Polygon] = []
                for rc_p in ([raw_cap] if raw_cap.geom_type == "Polygon" else [g for g in getattr(raw_cap, "geoms", []) if g.geom_type == "Polygon"]):
                    per_rc = max(float(rc_p.exterior.length), 1e-6)
                    if rc_p.area <= 4.0 and (float(rc_p.exterior.intersection(pg_band).length) / per_rc) >= 0.35:
                        g_comps.append(rc_p)
                if g_comps:
                    green_comp_u = unary_union(g_comps).buffer(0)
            has_green_ref = (
                False
                if cfg.uniform_white_top_caps
                else bool(default_green_mtl and (not green_vert_u.is_empty or not preserved_green_u.is_empty or not green_comp_u.is_empty))
            )

            if raw_cap is not None and not raw_cap.is_empty:
                cap_cov_band = raw_cap.buffer(0.01)
                kept_tris_post_lt: list[tuple[str, str, list[tuple[int, int, int]]]] = []
                for _gl, _ul, _tl in kept_tris:
                    m_nm_l = _mtl_name(_ul)
                    tp_l = tex_by_mtl.get(m_nm_l)
                    hay_l = f"{m_nm_l.lower()} {tp_l.name.lower() if tp_l is not None else ''}"
                    if "ltcolored" in hay_l or "glass" in hay_l:
                        q0l, q1l, q2l = verts[_tl[0][0]], verts[_tl[1][0]], verts[_tl[2][0]]
                        mzl = (q0l[2] + q1l[2] + q2l[2]) / 3.0
                        if abs(mzl - cap_z_val) <= 0.04:
                            uxl, uyl, uzl = q1l[0] - q0l[0], q1l[1] - q0l[1], q1l[2] - q0l[2]
                            vxl, vyl, vzl = q2l[0] - q0l[0], q2l[1] - q0l[1], q2l[2] - q0l[2]
                            cnxl, cnyl, cnzl = uyl * vzl - uzl * vyl, uzl * vxl - uxl * vzl, uxl * vyl - uyl * vxl
                            lnl = math.sqrt(cnxl * cnxl + cnyl * cnyl + cnzl * cnzl)
                            if lnl > 1e-12 and (cnzl / lnl) > 0.90:
                                cpt_l = Point((q0l[0] + q1l[0] + q2l[0]) / 3.0, (q0l[1] + q1l[1] + q2l[1]) / 3.0)
                                if cap_cov_band.covers(cpt_l):
                                    continue
                    kept_tris_post_lt.append((_gl, _ul, _tl))
                kept_tris = kept_tris_post_lt

            cap_tris = _triangulate_cap_poly(raw_cap, cap_z_val)
            if cap_tris:
                cap_vn_i = add_vn((0.0, 0.0, 1.0))
                for p0, p1, p2 in cap_tris:
                    tri_mtl = white_mtl
                    if has_green_ref:
                        c_pt = Point((p0[0] + p1[0] + p2[0]) / 3.0, (p0[1] + p1[1] + p2[1]) / 3.0)
                        if (not green_comp_u.is_empty) and green_comp_u.covers(c_pt):
                            tri_mtl = default_green_mtl
                        else:
                            assigned_green = False
                            if not green_vert_u.is_empty:
                                tp_m2 = Polygon([(p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])])
                                if tp_m2.is_valid and tp_m2.area > 1e-8 and (tp_m2.intersection(green_vert_u).area / tp_m2.area) >= 0.70:
                                    tri_mtl = default_green_mtl
                                    assigned_green = True
                            if not assigned_green:
                                dg = min(
                                    green_vert_u.distance(c_pt) if not green_vert_u.is_empty else 99.0,
                                    preserved_green_u.distance(c_pt) if not preserved_green_u.is_empty else 99.0,
                                )
                                dw = white_vert_u.distance(c_pt) if not white_vert_u.is_empty else 99.0
                                if dg <= 0.45 and dg < (dw - 0.02):
                                    tri_mtl = default_green_mtl
                    corners = [(add_v(pt), add_vt((pt[0] * cap_uv_scale, pt[1] * cap_uv_scale)), cap_vn_i) for pt in (p0, p1, p2)]
                    kept_tris.append(("g wall_top_caps", tri_mtl, corners))
                stats["synthesized_wall_cap_tris"] = len(cap_tris)

            if cfg.cover_bays and bay_specs:
                bay_wall_cnt = 0
                for bx0, bx1, by0, by1, bz0, bz1 in bay_specs:
                    bay_walls = [
                        ((0.0, -1.0, 0.0), (bx0, by0, bz0), (bx1, by0, bz0), (bx1, by0, bz1), (bx0, by0, bz1), bx1 - bx0, bz1 - bz0),
                        ((1.0, 0.0, 0.0), (bx1, by0, bz0), (bx1, by1, bz0), (bx1, by1, bz1), (bx1, by0, bz1), by1 - by0, bz1 - bz0),
                        ((0.0, 1.0, 0.0), (bx1, by1, bz0), (bx0, by1, bz0), (bx0, by1, bz1), (bx1, by1, bz1), bx1 - bx0, bz1 - bz0),
                        ((-1.0, 0.0, 0.0), (bx0, by1, bz0), (bx0, by0, bz0), (bx0, by0, bz1), (bx0, by1, bz1), by1 - by0, bz1 - bz0),
                    ]
                    for b_nrm, q0, q1, q2, q3, u_len, v_len in bay_walls:
                        b_vn = add_vn(b_nrm)
                        c0 = (add_v(q0), add_vt((0.0, 0.0)), b_vn)
                        c1 = (add_v(q1), add_vt((u_len * cap_uv_scale, 0.0)), b_vn)
                        c2 = (add_v(q2), add_vt((u_len * cap_uv_scale, v_len * cap_uv_scale)), b_vn)
                        c3 = (add_v(q3), add_vt((0.0, v_len * cap_uv_scale)), b_vn)
                        kept_tris.append(("g wall_cover_bays", white_mtl, [c0, c1, c2]))
                        kept_tris.append(("g wall_cover_bays", white_mtl, [c0, c2, c3]))
                        bay_wall_cnt += 2
                stats["cover_bay_wall_tris"] = bay_wall_cnt

            if stair_stringer_items:
                st_vn_i = add_vn((0.0, 0.0, 1.0))
                st_tri_cnt = 0
                for sp, sp_mtl in stair_stringer_items:
                    for p0, p1, p2 in _triangulate_cap_poly(sp, cap_z_val):
                        corners = [(add_v(pt), add_vt((pt[0] * cap_uv_scale, pt[1] * cap_uv_scale)), st_vn_i) for pt in (p0, p1, p2)]
                        kept_tris.append(("g stair_stringer_caps", sp_mtl, corners))
                        st_tri_cnt += 1
                stats["synthesized_stair_stringer_caps"] = st_tri_cnt

            sub_fl_seal_u = floor_up_poly
            sub_wb_u = None
            sub_plinth_poly = None
            if cfg.seal_floor_plinths:
                fl_all_polys: list[Polygon] = []
                top_solid_polys: list[Polygon] = []
                bot_slab_polys: list[Polygon] = []
                subfloor_tread_polys: list[Polygon] = []
                sloped_ramp_polys: list[Polygon] = []
                overhead_soffit_polys: list[Polygon] = []
                fl_wall_faces: list[list[int]] = []
                stair_excl_for_plinth = (
                    stair_tread_exact.buffer(-0.02)
                    if (stair_tread_exact is not None and not stair_tread_exact.is_empty)
                    else stair_void_poly
                )
                plinth_stair_excl = stair_excl_for_plinth if (stair_excl_for_plinth is not None and not stair_excl_for_plinth.is_empty) else None
                # Build stairwell zone = stair_void_poly + sloped stair soffits + adjacent (<=16 m^2) upper stair landings
                stair_zone_parts: list[Polygon] = []
                if stair_void_poly is not None and not stair_void_poly.is_empty:
                    stair_zone_parts.append(stair_void_poly.buffer(0.50, cap_style=3, join_style=2))
                slope_soffit_polys: list[Polygon] = []
                walkable_cap_polys: list[Polygon] = []
                for _, _um, t_idx in kept_tris:
                    p0, p1, p2 = verts[t_idx[0][0]], verts[t_idx[1][0]], verts[t_idx[2][0]]
                    ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                    vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                    cnx = uy * vz - uz * vy
                    cny = uz * vx - ux * vz
                    cnz = ux * vy - uy * vx
                    ln = math.sqrt(cnx * cnx + cny * cny + cnz * cnz)
                    if ln <= 1e-12:
                        continue
                    nz_t = cnz / ln
                    mz_t = (p0[2] + p1[2] + p2[2]) / 3.0
                    m_nm_p = _mtl_name(_um)
                    tp_p = tex_by_mtl.get(m_nm_p)
                    tex_p = tp_p.name.lower() if tp_p is not None else ""
                    is_walkable_or_stair = _is_terrace_ground_top(_um, tex_by_mtl) or any(tok in f"{m_nm_p.lower()} {tex_p}" for tok in _STAIR_TOKENS)
                    if 0.15 < abs(nz_t) < 0.93 and (0.5 * ln) >= 0.15 and (floor_z - 0.50) <= mz_t <= (cap_z_val - 0.10):
                        sp_p = Polygon([(p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])])
                        if sp_p.is_valid and sp_p.area > 1e-5:
                            slope_soffit_polys.append(sp_p)
                    elif is_walkable_or_stair and nz_t > 0.70 and (floor_z + 0.35) <= mz_t <= (cap_z_val + 0.10):
                        wc_p = Polygon([(p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])])
                        if wc_p.is_valid and wc_p.area > 1e-5:
                            walkable_cap_polys.append(wc_p)
                if slope_soffit_polys:
                    stair_zone_parts.append(unary_union(slope_soffit_polys).buffer(0.15, cap_style=3, join_style=2))
                base_stair_zone = unary_union(stair_zone_parts).buffer(0) if stair_zone_parts else None
                if base_stair_zone is not None and not base_stair_zone.is_empty and walkable_cap_polys:
                    wc_u = unary_union(walkable_cap_polys).buffer(0)
                    wc_parts = [wc_u] if wc_u.geom_type == "Polygon" else [g for g in getattr(wc_u, "geoms", []) if g.geom_type == "Polygon"]
                    for wp in wc_parts:
                        if wp.area <= 16.0 and wp.intersects(base_stair_zone):
                            stair_zone_parts.append(wp.buffer(0.05, cap_style=3, join_style=2))
                stair_plinth_zone = unary_union(stair_zone_parts).buffer(0) if stair_zone_parts else None
                stair_void_inner = (
                    stair_void_poly.buffer(-0.05)
                    if (stair_void_poly is not None and not stair_void_poly.is_empty)
                    else None
                )
                if stair_void_inner is not None and stair_void_inner.is_empty:
                    stair_void_inner = None
                for _, _um, t_idx in kept_tris:
                    p0, p1, p2 = verts[t_idx[0][0]], verts[t_idx[1][0]], verts[t_idx[2][0]]
                    ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                    vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                    cnx = uy * vz - uz * vy
                    cny = uz * vx - ux * vz
                    cnz = ux * vy - uy * vx
                    ln = math.sqrt(cnx * cnx + cny * cny + cnz * cnz)
                    if ln <= 1e-12:
                        continue
                    nz_t = cnz / ln
                    mz_t = (p0[2] + p1[2] + p2[2]) / 3.0
                    m_nm_p = _mtl_name(_um)
                    tp_p = tex_by_mtl.get(m_nm_p)
                    tex_p = tp_p.name.lower() if tp_p is not None else ""
                    is_walkable_or_stair = _is_terrace_ground_top(_um, tex_by_mtl) or any(tok in f"{m_nm_p.lower()} {tex_p}" for tok in _STAIR_TOKENS)
                    in_stair_zone = bool(
                        is_walkable_or_stair
                        and stair_plinth_zone is not None
                        and stair_plinth_zone.covers(Point((p0[0] + p1[0] + p2[0]) / 3.0, (p0[1] + p1[1] + p2[1]) / 3.0))
                    )
                    if abs(nz_t) <= 0.25 and not _is_non_wall_cap_mtl(_um, tex_by_mtl, kd_by_mtl):
                        in_stair_interior = bool(
                            stair_void_inner is not None
                            and stair_void_inner.covers(Point((p0[0] + p1[0] + p2[0]) / 3.0, (p0[1] + p1[1] + p2[1]) / 3.0))
                        )
                        if not in_stair_interior:
                            fl_wall_faces.append([t_idx[0][0], t_idx[1][0], t_idx[2][0]])
                    is_non_struct_plinth = any(tok in f"{m_nm_p.lower()} {tex_p}" for tok in ("ltcolored", "iron_block", "glass", "railing", "baluster"))
                    in_fl = nz_t > 0.70 and (floor_z - 0.15) <= mz_t <= (floor_z + 0.15)
                    in_top_cap = (not in_stair_zone) and (not is_non_struct_plinth) and nz_t > 0.70 and abs(mz_t - cap_z_val) <= 0.10
                    in_top_mid = (not in_stair_zone) and (not is_non_struct_plinth) and nz_t > 0.95 and (floor_z + 0.35) <= mz_t < (cap_z_val - 0.10)
                    in_bot = (not is_non_struct_plinth) and nz_t < -0.70 and (floor_z - 1.30) <= mz_t <= (floor_z - 0.20)
                    in_subfloor_tread = nz_t > 0.70 and (floor_z - 1.15) <= mz_t < (floor_z - 0.15)
                    tri_zmin_p = min(p0[2], p1[2], p2[2])
                    tri_zmax_p = max(p0[2], p1[2], p2[2])
                    is_sloped_ramp = (
                        0.55 < nz_t < 0.996
                        and (tri_zmax_p - tri_zmin_p) >= 0.08
                        and (floor_z - 1.25) <= tri_zmin_p
                        and tri_zmax_p <= (floor_z + 1.25)
                        and (0.5 * ln) >= 0.20
                    )
                    in_overhead_soffit = nz_t < -0.70 and (floor_z + 0.15) <= mz_t < (cap_z_val - 0.35)
                    if not (in_fl or in_top_cap or in_top_mid or in_bot or in_subfloor_tread or is_sloped_ramp or in_overhead_soffit):
                        continue
                    if in_top_mid and not in_top_cap:
                        c_pt = Point((p0[0] + p1[0] + p2[0]) / 3.0, (p0[1] + p1[1] + p2[1]) / 3.0)
                        if (plinth_stair_excl is not None and plinth_stair_excl.covers(c_pt)) or (
                            walkable_floor_poly is not None and not walkable_floor_poly.is_empty and walkable_floor_poly.covers(c_pt)
                        ):
                            in_top_mid = False
                            if not (in_fl or in_bot or in_subfloor_tread or in_overhead_soffit):
                                continue
                    tp_xy = Polygon([(p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])])
                    if not tp_xy.is_valid or tp_xy.area <= 1e-5:
                        continue
                    if in_fl:
                        fl_all_polys.append(tp_xy)
                    if in_top_cap or in_top_mid:
                        top_solid_polys.append(tp_xy)
                    if in_bot:
                        bot_slab_polys.append(tp_xy)
                    if in_subfloor_tread:
                        subfloor_tread_polys.append(tp_xy)
                    if is_sloped_ramp:
                        sloped_ramp_polys.append(tp_xy)
                    if in_overhead_soffit:
                        overhead_soffit_polys.append(tp_xy)
                tmesh_walls_fl = (
                    trimesh.Trimesh(vertices=np.array(verts, dtype=np.float64), faces=np.array(fl_wall_faces, dtype=np.int64), process=False)
                    if fl_wall_faces
                    else None
                )
                wb_u = None
                if tmesh_walls_fl is not None:
                    wb_lines, _ = trimesh.intersections.mesh_plane(tmesh_walls_fl, [0, 0, 1], [0, 0, floor_z + 0.25], return_faces=True)
                    wb_segs = [
                        LineString([(float(s[0][0]), float(s[0][1])), (float(s[1][0]), float(s[1][1]))])
                        for s in wb_lines
                        if (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2 > 1e-6
                    ]
                    if wb_segs:
                        wb_u = unary_union([s.buffer(0.004, cap_style=3, join_style=2) for s in wb_segs]).buffer(0)
                        wb_closed = wb_u.buffer(0.28, cap_style=3, join_style=2).buffer(-0.282, cap_style=3, join_style=2).buffer(0)
                        if plinth_stair_excl is not None:
                            wb_closed = wb_closed.difference(plinth_stair_excl).buffer(0)
                        if walkable_floor_poly is not None and not walkable_floor_poly.is_empty:
                            wb_closed = wb_closed.difference(walkable_floor_poly).buffer(0)
                        if not wb_closed.is_empty:
                            top_solid_polys.append(wb_closed)
                fl_seal_u = unary_union(fl_all_polys).buffer(0) if fl_all_polys else floor_up_poly
                top_solid_u = unary_union(top_solid_polys).buffer(0) if top_solid_polys else None
                bot_slab_u = unary_union(bot_slab_polys).buffer(0) if bot_slab_polys else None
                if stair_void_poly is not None and not stair_void_poly.is_empty:
                    overhang_in_stair = (
                        stair_void_poly.difference(wb_u.buffer(0.28, cap_style=3, join_style=2)).buffer(0)
                        if wb_u is not None and not wb_u.is_empty
                        else stair_void_poly
                    )
                    if not overhang_in_stair.is_empty:
                        if top_solid_u is not None and not top_solid_u.is_empty:
                            top_solid_u = top_solid_u.difference(overhang_in_stair).buffer(0)
                        excl_parts = [p for p in (plinth_stair_excl, overhang_in_stair) if p is not None and not p.is_empty]
                        stair_excl_for_plinth = unary_union(excl_parts).buffer(0) if excl_parts else stair_excl_for_plinth
                if subfloor_tread_polys and stair_void_poly is not None and not stair_void_poly.is_empty:
                    sub_excl_u = (
                        unary_union(subfloor_tread_polys)
                        .buffer(0.15, cap_style=3, join_style=2)
                        .intersection(stair_void_poly.buffer(0.85, cap_style=3, join_style=2))
                        .buffer(0)
                    )
                    if not sub_excl_u.is_empty:
                        if top_solid_u is not None and not top_solid_u.is_empty:
                            top_solid_u = top_solid_u.difference(sub_excl_u).buffer(0)
                        excl_sub = [p for p in (stair_excl_for_plinth, sub_excl_u) if p is not None and not p.is_empty]
                        stair_excl_for_plinth = unary_union(excl_sub).buffer(0) if excl_sub else stair_excl_for_plinth
                if sloped_ramp_polys:
                    ramp_u = unary_union(sloped_ramp_polys).buffer(0)
                    ramp_parts = [ramp_u] if ramp_u.geom_type == "Polygon" else [g for g in getattr(ramp_u, "geoms", []) if g.geom_type == "Polygon"]
                    ramp_big = [rp.buffer(0.05, cap_style=3, join_style=2) for rp in ramp_parts if rp.area >= 2.0]
                    if ramp_big:
                        ramp_excl_u = unary_union(ramp_big).buffer(0)
                        if top_solid_u is not None and not top_solid_u.is_empty:
                            top_solid_u = _safe_diff(top_solid_u, ramp_excl_u)
                        excl_ramp = [p for p in (stair_excl_for_plinth, ramp_excl_u) if p is not None and not p.is_empty]
                        stair_excl_for_plinth = unary_union(excl_ramp).buffer(0) if excl_ramp else stair_excl_for_plinth
                overhead_soffit_u = unary_union(overhead_soffit_polys).buffer(0) if overhead_soffit_polys else None
                _plinth_poly, plinth_tris = seal_floor_level_column_and_wall_plinths(
                    raw_cap,
                    fl_seal_u,
                    stair_excl_for_plinth,
                    floor_z,
                    tmesh_at_floor=tmesh_walls_fl or tmesh,
                    top_solid_poly=top_solid_u,
                    bottom_slab_poly=bot_slab_u,
                    overhead_soffit_poly=overhead_soffit_u,
                )
                pit_tris: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
                if (
                    bot_slab_u is not None
                    and not bot_slab_u.is_empty
                    and stair_void_poly is not None
                    and not stair_void_poly.is_empty
                ):
                    bot_parts = [bot_slab_u] if bot_slab_u.geom_type == "Polygon" else [
                        g for g in getattr(bot_slab_u, "geoms", []) if g.geom_type == "Polygon"
                    ]
                    pit_bot_u = unary_union([bp for bp in bot_parts if bp.area >= 2.0]).buffer(0)
                    covered_fl_u = unary_union([p for p in (fl_seal_u, _plinth_poly) if p is not None and not p.is_empty]).buffer(0)
                    sub_u = unary_union(subfloor_tread_polys).buffer(0.35, cap_style=3, join_style=2) if subfloor_tread_polys else Polygon()
                    pit_cand = (
                        pit_bot_u.intersection(stair_void_poly.buffer(0.85, cap_style=3, join_style=2))
                        .difference(covered_fl_u)
                        .difference(sub_u)
                        .buffer(0)
                        if not pit_bot_u.is_empty
                        else Polygon()
                    )
                    pit_cand = pit_cand.buffer(-0.03, join_style=2).buffer(0.035, join_style=2).difference(sub_u).buffer(0)
                    border_parts = [p for p in (covered_fl_u, wb_u) if p is not None and not p.is_empty]
                    border_band = unary_union(border_parts).buffer(0.35) if border_parts else None
                    if not pit_cand.is_empty and border_band is not None and not border_band.is_empty:
                        pit_parts = [pit_cand] if pit_cand.geom_type == "Polygon" else [
                            g for g in getattr(pit_cand, "geoms", []) if g.geom_type == "Polygon"
                        ]
                        fl_main_parts = [
                            fp for fp in (
                                [covered_fl_u] if covered_fl_u.geom_type == "Polygon" else [g for g in getattr(covered_fl_u, "geoms", []) if g.geom_type == "Polygon"]
                            )
                            if fp.area >= 4.0
                        ] if (covered_fl_u is not None and not covered_fl_u.is_empty) else []
                        fl_adj_band = unary_union(fl_main_parts).buffer(0.35) if fl_main_parts else None
                        for pp in pit_parts:
                            if not (0.15 <= pp.area <= 40.0) or pp.buffer(-0.18).is_empty:
                                continue
                            if fl_adj_band is None or not pp.intersects(fl_adj_band):
                                continue
                            ext_len = max(pp.exterior.length, 1e-6)
                            if (pp.exterior.intersection(border_band).length / ext_len) < 0.60:
                                continue
                            pit_tris.extend(_triangulate_cap_poly(pp, floor_z + 0.004))

                all_plinth_tris = list(plinth_tris or []) + pit_tris
                if all_plinth_tris:
                    pl_vn_i = add_vn((0.0, 0.0, 1.0))
                    for p0, p1, p2 in all_plinth_tris:
                        corners = [(add_v(pt), add_vt((pt[0] * cap_uv_scale, pt[1] * cap_uv_scale)), pl_vn_i) for pt in (p0, p1, p2)]
                        kept_tris.append(("g column_floor_plinths", white_mtl, corners))
                    stats["sealed_floor_plinth_tris"] = len(all_plinth_tris)
                    if pit_tris:
                        stats["sealed_under_stair_pit_tris"] = len(pit_tris)
                sub_fl_seal_u = fl_seal_u
                sub_wb_u = wb_u
                sub_plinth_poly = _plinth_poly

            if cfg.smooth_underside_slab and floor_z is not None and kept_tris:
                z_bot = float(floor_z) - max(float(cfg.underside_slab_depth_m), 0.15)
                walk_fl_polys: list[Polygon] = []
                terrace_fl_polys: list[Polygon] = []
                orig_walk_fl_polys: list[Polygon] = []
                sub_stair_tread_polys: list[Polygon] = []
                raw_bot_polys: list[Polygon] = []
                raised_up_by_z: dict[float, list[Polygon]] = {}
                raised_dn_polys: list[tuple[float, Polygon]] = []
                above_solid_polys: list[Polygon] = []
                for _g_s, _u_s, t_s in kept_tris:
                    p0, p1, p2 = verts[t_s[0][0]], verts[t_s[1][0]], verts[t_s[2][0]]
                    ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                    vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                    cnx, cny, cnz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                    ln_s = math.sqrt(cnx * cnx + cny * cny + cnz * cnz)
                    if ln_s <= 1e-12:
                        continue
                    nz_s = cnz / ln_s
                    mz_s = (p0[2] + p1[2] + p2[2]) / 3.0
                    m_nm_s = _mtl_name(_u_s)
                    tp_mtl_s = tex_by_mtl.get(m_nm_s)
                    tex_s = tp_mtl_s.name.lower() if tp_mtl_s is not None else ""
                    hay_s = f"{m_nm_s.lower()} {tex_s}"
                    is_lt_s = "ltcolored" in m_nm_s.lower()
                    is_non_struct_s = any(tok in hay_s for tok in ("ltcolored", "iron_block", "glass", "railing", "baluster"))
                    tp_s = Polygon([(p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])])
                    if not tp_s.is_valid or tp_s.area <= 1e-5:
                        continue
                    if nz_s > 0.70:
                        if not is_non_struct_s and (floor_z + 0.40) <= mz_s <= (cap_z_val + 0.05):
                            above_solid_polys.append(tp_s)
                        if (floor_z - 0.15) <= mz_s <= (floor_z + 0.15):
                            walk_fl_polys.append(tp_s)
                            if _is_terrace_ground_top(_u_s, tex_by_mtl):
                                terrace_fl_polys.append(tp_s)
                            if _g_s != "g column_floor_plinths":
                                orig_walk_fl_polys.append(tp_s)
                        elif (floor_z - 1.25) <= mz_s <= (floor_z - 0.12):
                            if _is_terrace_ground_top(_u_s, tex_by_mtl) or any(tok in hay_s for tok in _STAIR_TOKENS):
                                sub_stair_tread_polys.append(tp_s)
                        elif (floor_z + 0.60) <= mz_s <= (floor_z + 1.80) and not is_non_struct_s:
                            raised_up_by_z.setdefault(round(mz_s - float(floor_z), 2), []).append(tp_s)
                    elif nz_s < -0.70 and not is_non_struct_s:
                        if mz_s <= (floor_z - 0.15):
                            raw_bot_polys.append(tp_s)
                        elif (floor_z + 0.35) <= mz_s <= (floor_z + 1.80):
                            raised_dn_polys.append((mz_s, tp_s))

                walk_fl_u = unary_union(walk_fl_polys).buffer(0) if walk_fl_polys else sub_fl_seal_u
                orig_walk_fl_u = unary_union(orig_walk_fl_polys).buffer(0) if orig_walk_fl_polys else walk_fl_u
                if walk_fl_u is not None and not walk_fl_u.is_empty:
                    foot_parts: list[Any] = [walk_fl_u]
                    if sub_plinth_poly is not None and not sub_plinth_poly.is_empty:
                        foot_parts.append(sub_plinth_poly)
                    if raw_bot_polys:
                        env_srcs = [p for p in (walk_fl_u, sub_plinth_poly) if p is not None and not p.is_empty]
                        if sub_wb_u is not None and not sub_wb_u.is_empty:
                            env_srcs.append(sub_wb_u.buffer(0.35, cap_style=3, join_style=2))
                        real_floor_wall_env = unary_union(env_srcs).buffer(0.20)
                        raw_bot_u = unary_union(raw_bot_polys).buffer(0)
                        walk_near = walk_fl_u.buffer(0.35)
                        rb_parts = (
                            [raw_bot_u]
                            if raw_bot_u.geom_type == "Polygon"
                            else [g for g in getattr(raw_bot_u, "geoms", []) if g.geom_type == "Polygon"]
                        )
                        for rb_p in rb_parts:
                            if rb_p.area >= 0.01 and rb_p.intersects(walk_near):
                                clipped_rb = rb_p.intersection(real_floor_wall_env).buffer(0)
                                if not clipped_rb.is_empty and clipped_rb.area >= 0.01 and (clipped_rb.area / max(rb_p.area, 1e-9)) >= 0.70:
                                    foot_parts.append(clipped_rb)

                    slab_foot_poly = (
                        unary_union(foot_parts)
                        .buffer(0.06, cap_style=3, join_style=2)
                        .buffer(-0.06, cap_style=3, join_style=2)
                        .buffer(0)
                    )
                    stair_keep_parts: list[Any] = []
                    if stair_void_poly is not None and not stair_void_poly.is_empty:
                        stair_keep_parts.append(stair_void_poly.buffer(0.35))
                    sub_st_u = None
                    if sub_stair_tread_polys:
                        sub_st_u = unary_union(sub_stair_tread_polys).buffer(0.20, cap_style=3, join_style=2).buffer(0)
                        if not sub_st_u.is_empty:
                            stair_keep_parts.append(sub_st_u.buffer(0.25))
                    stair_keep_band = unary_union(stair_keep_parts).buffer(0) if stair_keep_parts else None

                    def _finalize_footprint_holes(raw_u: Any, st_band: Any, extra_open_st: Any = None) -> Any:
                        out_list: list[Polygon] = []
                        parts_u = (
                            [raw_u]
                            if raw_u.geom_type == "Polygon"
                            else [g for g in getattr(raw_u, "geoms", []) if g.geom_type == "Polygon"]
                        )
                        for p_u in parts_u:
                            if p_u.area < 0.25:
                                continue
                            kept_rings = []
                            for ring in p_u.interiors:
                                hp = Polygon(ring)
                                if (
                                    st_band is not None
                                    and hp.is_valid
                                    and hp.area >= 2.0
                                    and hp.intersects(st_band)
                                ):
                                    kept_rings.append(ring)
                            out_list.append(Polygon(p_u.exterior, kept_rings))
                        if not out_list:
                            return Polygon()
                        res_u = unary_union(out_list).buffer(0)
                        st_open_srcs = [p for p in (stair_void_poly, sub_st_u, extra_open_st) if p is not None and not p.is_empty]
                        if st_open_srcs:
                            open_st = unary_union(st_open_srcs).difference(walk_fl_u).buffer(0)
                            if not open_st.is_empty:
                                st_holes = [
                                    g
                                    for g in (
                                        [open_st]
                                        if open_st.geom_type == "Polygon"
                                        else [gm for gm in getattr(open_st, "geoms", []) if gm.geom_type == "Polygon"]
                                    )
                                    if g.area >= 2.0 and not g.buffer(-0.12).is_empty
                                ]
                                if st_holes:
                                    res_u = _safe_diff(res_u, unary_union(st_holes).buffer(0))
                        return res_u.simplify(0.002, preserve_topology=True).buffer(0)

                    def _exterior_inset(fp_u: Any, inset_m: float = 0.45) -> Any:
                        if fp_u is None or fp_u.is_empty:
                            return Polygon()
                        fp_polys = (
                            [fp_u]
                            if fp_u.geom_type == "Polygon"
                            else [gm for gm in getattr(fp_u, "geoms", []) if gm.geom_type == "Polygon"]
                        )
                        insets = [
                            Polygon(gm.exterior).buffer(-float(inset_m), join_style=2).buffer(0)
                            for gm in fp_polys
                        ]
                        insets = [g for g in insets if not g.is_empty]
                        return fp_u.intersection(unary_union(insets).buffer(0)).buffer(0) if insets else Polygon()

                    def _strip_thin_slivers(fp_u: Any, erode_m: float = 0.08) -> Any:
                        if fp_u is None or fp_u.is_empty:
                            return Polygon()
                        opened = fp_u.buffer(-float(erode_m), join_style=2).buffer(float(erode_m) + 0.02, join_style=2).buffer(0)
                        if opened.is_empty:
                            return fp_u
                        return fp_u.intersection(opened).buffer(0)

                    slab_foot_poly = _finalize_footprint_holes(slab_foot_poly, stair_keep_band)
                    slab_foot_poly = _strip_thin_slivers(slab_foot_poly, 0.08)
                    if terrace_fl_polys and not slab_foot_poly.is_empty:
                        terrace_env = unary_union(terrace_fl_polys).buffer(1.60, cap_style=3, join_style=2).buffer(0)
                        ext_protrusion = _safe_diff(slab_foot_poly, terrace_env)
                        if not ext_protrusion.is_empty:
                            drop_ext = [
                                ep.buffer(0.02, cap_style=3, join_style=2)
                                for ep in ([ext_protrusion] if ext_protrusion.geom_type == "Polygon" else [g for g in getattr(ext_protrusion, "geoms", []) if g.geom_type == "Polygon"])
                                if ep.area < 12.0
                            ]
                            if drop_ext:
                                slab_foot_poly = _safe_diff(slab_foot_poly, unary_union(drop_ext).buffer(0))
                    sub_canopy_drop_poly = Polygon()
                    if not slab_foot_poly.is_empty:
                        sub_canopy_polys: list[Polygon] = []
                        slab_core_chk = slab_foot_poly.buffer(-0.05)
                        for _g_c, _u_c, t_c in kept_tris:
                            q0, q1, q2 = verts[t_c[0][0]], verts[t_c[1][0]], verts[t_c[2][0]]
                            qzmin = min(q0[2], q1[2], q2[2])
                            qzmax = max(q0[2], q1[2], q2[2])
                            if qzmax > (float(floor_z) - 0.15) or (qzmax - qzmin) < 0.08:
                                continue
                            m_nm_c = _mtl_name(_u_c)
                            tp_c = tex_by_mtl.get(m_nm_c)
                            tex_c = tp_c.name.lower() if tp_c is not None else ""
                            is_green_c = any(tok in f"{m_nm_c.lower()} {tex_c}" for tok in ("-147", "-154", "-178", "green"))
                            if not is_green_c:
                                continue
                            ux, uy, uz = q1[0] - q0[0], q1[1] - q0[1], q1[2] - q0[2]
                            vx, vy, vz = q2[0] - q0[0], q2[1] - q0[1], q2[2] - q0[2]
                            cnz = ux * vy - uy * vx
                            ln_c = math.sqrt((uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + cnz * cnz)
                            if ln_c <= 1e-12 or not (0.05 < abs(cnz / ln_c) < 0.995):
                                continue
                            cpt_c = Point((q0[0] + q1[0] + q2[0]) / 3.0, (q0[1] + q1[1] + q2[1]) / 3.0)
                            if (not slab_core_chk.is_empty) and slab_core_chk.covers(cpt_c):
                                continue
                            pg_c = Polygon([(q0[0], q0[1]), (q1[0], q1[1]), (q2[0], q2[1])])
                            if pg_c.is_valid and pg_c.area > 1e-5:
                                sub_canopy_polys.append(pg_c)
                        if sub_canopy_polys:
                            raw_can_drop = unary_union(sub_canopy_polys).buffer(0.18, join_style=2).buffer(0)
                            protect_fl = unary_union([p for p in (orig_walk_fl_u, *terrace_fl_polys) if p is not None and not p.is_empty]).buffer(0) if (orig_walk_fl_u is not None and not orig_walk_fl_u.is_empty) or terrace_fl_polys else Polygon()
                            sub_canopy_drop_poly = _safe_diff(raw_can_drop, protect_fl) if not protect_fl.is_empty else raw_can_drop
                            if not sub_canopy_drop_poly.is_empty:
                                slab_foot_poly = _safe_diff(slab_foot_poly, sub_canopy_drop_poly)
                    if not slab_foot_poly.is_empty:
                        slab_interior = _exterior_inset(slab_foot_poly)

                        deck_foot_poly = Polygon()
                        deck_interior = Polygon()
                        z_deck: float | None = None
                        z_deck_bot: float | None = None
                        if raised_up_by_z:
                            orig_slab_mask = (
                                orig_walk_fl_u.buffer(0.02)
                                if orig_walk_fl_u is not None and not orig_walk_fl_u.is_empty
                                else slab_foot_poly.buffer(0.02)
                            )
                            best_dz = 0.0
                            best_area = 0.0
                            for dz_cand in sorted(raised_up_by_z):
                                cands = [p for zk, ps in raised_up_by_z.items() if abs(zk - dz_cand) <= 0.12 for p in ps]
                                u_cand = unary_union(cands).buffer(0).difference(orig_slab_mask).buffer(0)
                                if u_cand.area > best_area:
                                    best_area = float(u_cand.area)
                                    best_dz = float(dz_cand)
                            if best_area >= 80.0:
                                best_dz = max(
                                    (zk for zk in raised_up_by_z if abs(zk - best_dz) <= 0.12),
                                    key=lambda zk: sum(p.area for p in raised_up_by_z[zk]),
                                )
                                z_deck = float(floor_z) + float(best_dz)
                                z_deck_bot = z_deck - 0.25
                                mid_stair_polys: list[Polygon] = []
                                sv_check_band = (
                                    stair_void_poly.buffer(1.0)
                                    if stair_void_poly is not None and not stair_void_poly.is_empty
                                    else None
                                )
                                for _gm_s, _um_s, tm_s in kept_tris:
                                    q0m, q1m, q2m = verts[tm_s[0][0]], verts[tm_s[1][0]], verts[tm_s[2][0]]
                                    mzm = (q0m[2] + q1m[2] + q2m[2]) / 3.0
                                    if not ((float(floor_z) + 0.05) <= mzm <= (z_deck - 0.08)):
                                        continue
                                    um_x, um_y, um_z = q1m[0] - q0m[0], q1m[1] - q0m[1], q1m[2] - q0m[2]
                                    vm_x, vm_y, vm_z = q2m[0] - q0m[0], q2m[1] - q0m[1], q2m[2] - q0m[2]
                                    cn_z = um_x * vm_y - um_y * vm_x
                                    ln_m = math.sqrt((um_y * vm_z - um_z * vm_y) ** 2 + (um_z * vm_x - um_x * vm_z) ** 2 + cn_z * cn_z)
                                    if ln_m <= 1e-12 or (cn_z / ln_m) <= 0.70:
                                        continue
                                    mm_nm = _mtl_name(_um_s)
                                    tp_mm = tex_by_mtl.get(mm_nm)
                                    tex_mm = tp_mm.name.lower() if tp_mm is not None else ""
                                    if _is_terrace_ground_top(_um_s, tex_by_mtl) or any(tok in f"{mm_nm.lower()} {tex_mm}" for tok in _STAIR_TOKENS):
                                        pm_st = Polygon([(q0m[0], q0m[1]), (q1m[0], q1m[1]), (q2m[0], q2m[1])])
                                        if (
                                            pm_st.is_valid
                                            and 1e-5 < pm_st.area < 1.5
                                            and sv_check_band is not None
                                            and pm_st.intersects(sv_check_band)
                                        ):
                                            mid_stair_polys.append(pm_st)
                                mid_stair_u = None
                                if mid_stair_polys:
                                    mid_stair_u = unary_union(mid_stair_polys).buffer(0.20, cap_style=3, join_style=2).buffer(0)
                                    if not mid_stair_u.is_empty:
                                        stair_keep_parts.append(mid_stair_u.buffer(0.25))
                                        stair_keep_band = unary_union(stair_keep_parts).buffer(0)
                                deck_parts = [p for zk, ps in raised_up_by_z.items() if abs(zk - best_dz) <= 0.12 for p in ps]
                                deck_parts.extend([p for mz_p, p in raised_dn_polys if (z_deck_bot - 0.15) <= mz_p <= (z_deck + 0.05)])
                                deck_closed = (
                                    unary_union(deck_parts)
                                    .buffer(0.65, cap_style=3, join_style=2)
                                    .buffer(-0.65, cap_style=3, join_style=2)
                                    .buffer(0)
                                )
                                raw_deck = deck_closed.difference(orig_slab_mask).buffer(0)
                                if mid_stair_u is not None and not mid_stair_u.is_empty:
                                    raw_deck = _safe_diff(raw_deck, mid_stair_u)
                                raw_deck = (
                                    raw_deck.buffer(0.06, cap_style=3, join_style=2)
                                    .buffer(-0.06, cap_style=3, join_style=2)
                                    .buffer(0)
                                )
                                deck_foot_poly = _finalize_footprint_holes(raw_deck, stair_keep_band, extra_open_st=mid_stair_u)
                                deck_foot_poly = _strip_thin_slivers(deck_foot_poly, 0.08)
                                if not deck_foot_poly.is_empty:
                                    d_big = [
                                        g
                                        for g in (
                                            [deck_foot_poly]
                                            if deck_foot_poly.geom_type == "Polygon"
                                            else [gm for gm in getattr(deck_foot_poly, "geoms", []) if gm.geom_type == "Polygon"]
                                        )
                                        if g.area >= 4.0
                                    ]
                                    deck_foot_poly = unary_union(d_big).buffer(0) if d_big else Polygon()
                                if not deck_foot_poly.is_empty:
                                    deck_interior = _exterior_inset(deck_foot_poly, inset_m=0.65)
                                    slab_reclaimed = _safe_diff(slab_foot_poly, deck_foot_poly.buffer(0.02))
                                    s_big = [
                                        g
                                        for g in (
                                            [slab_reclaimed]
                                            if slab_reclaimed.geom_type == "Polygon"
                                            else [gm for gm in getattr(slab_reclaimed, "geoms", []) if gm.geom_type == "Polygon"]
                                        )
                                        if g.area >= 5.0
                                    ]
                                    if s_big:
                                        slab_foot_poly = _strip_thin_slivers(unary_union(s_big).buffer(0), 0.08)
                                        slab_interior = _exterior_inset(slab_foot_poly)

                        deck_exposed_vert_idx: set[int] = set()
                        if z_deck is not None and z_deck_bot is not None and (not deck_interior.is_empty):
                            cand_rays: list[tuple[int, float, float, float, float, float]] = []
                            for t_idx, (_g_d, _u_d, tri_d) in enumerate(kept_tris):
                                q0, q1, q2 = verts[tri_d[0][0]], verts[tri_d[1][0]], verts[tri_d[2][0]]
                                qz0 = min(q0[2], q1[2], q2[2])
                                qz1 = max(q0[2], q1[2], q2[2])
                                if qz1 > (z_deck + 0.03) or qz0 >= (z_deck_bot - 0.03):
                                    continue
                                if not (qz0 <= (z_bot + 0.05) or qz1 >= (z_deck_bot - 0.03)):
                                    continue
                                ux, uy, uz = q1[0] - q0[0], q1[1] - q0[1], q1[2] - q0[2]
                                vx, vy, vz = q2[0] - q0[0], q2[1] - q0[1], q2[2] - q0[2]
                                cnx, cny, cnz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                                ln_d = math.sqrt(cnx * cnx + cny * cny + cnz * cnz)
                                if ln_d <= 1e-12 or abs(cnz / ln_d) > 0.35:
                                    continue
                                qcx = (q0[0] + q1[0] + q2[0]) / 3.0
                                qcy = (q0[1] + q1[1] + q2[1]) / 3.0
                                qzm = (q0[2] + q1[2] + q2[2]) / 3.0
                                qpt = Point(qcx, qcy)
                                if slab_foot_poly.covers(qpt):
                                    continue
                                if (stair_keep_band is not None) and stair_keep_band.covers(qpt):
                                    continue
                                if deck_interior.covers(qpt):
                                    l2 = math.hypot(cnx, cny)
                                    if l2 > 1e-9:
                                        nx_h, ny_h = cnx / l2, cny / l2
                                        zr = min(qz0 + 0.35, qzm)
                                        cand_rays.append((t_idx, qcx + 0.05 * nx_h, qcy + 0.05 * ny_h, zr, nx_h, ny_h))
                            if cand_rays:
                                ray_mesh = trimesh.Trimesh(
                                    vertices=np.asarray(verts, dtype=np.float64),
                                    faces=np.asarray([[t[2][0][0], t[2][1][0], t[2][2][0]] for t in kept_tris], dtype=np.int64),
                                    process=False,
                                )
                                origins = np.asarray([[r[1], r[2], r[3]] for r in cand_rays], dtype=np.float64)
                                dirs = np.asarray([[r[4], r[5], 0.0] for r in cand_rays], dtype=np.float64)
                                hit_mask = ray_mesh.ray.intersects_any(origins, dirs)
                                for k_idx, did_hit in enumerate(hit_mask):
                                    if not did_hit:
                                        deck_exposed_vert_idx.add(cand_rays[k_idx][0])

                        cleaned_tris: list[tuple[str, str, list[tuple[int, int, int]]]] = []
                        kept_vert_for_rim: list[tuple[LineString, float, float, str]] = []
                        above_vert_for_rim: list[tuple[LineString, str]] = []
                        removed_cnt = 0
                        clipped_cnt = 0
                        z_rim_max = (z_deck if z_deck is not None else float(floor_z)) - 0.02
                        for t_idx, (grp, umtl, tri_idx) in enumerate(kept_tris):
                            p0, p1, p2 = verts[tri_idx[0][0]], verts[tri_idx[1][0]], verts[tri_idx[2][0]]
                            ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                            vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                            cnx, cny, cnz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                            ln_s = math.sqrt(cnx * cnx + cny * cny + cnz * cnz)
                            if ln_s <= 1e-12:
                                removed_cnt += 1
                                continue
                            nz_s = cnz / ln_s
                            zmin = min(p0[2], p1[2], p2[2])
                            zmax = max(p0[2], p1[2], p2[2])
                            zm = (p0[2] + p1[2] + p2[2]) / 3.0
                            c_pt = Point((p0[0] + p1[0] + p2[0]) / 3.0, (p0[1] + p1[1] + p2[1]) / 3.0)
                            if (not sub_canopy_drop_poly.is_empty) and zmax <= (float(floor_z) - 0.10) and sub_canopy_drop_poly.covers(c_pt):
                                removed_cnt += 1
                                continue
                            in_foot = slab_foot_poly.covers(c_pt)
                            if z_deck is not None and grp == "g column_floor_plinths" and not in_foot:
                                removed_cnt += 1
                                continue
                            in_int = (not slab_interior.is_empty) and slab_interior.covers(c_pt)
                            m_nm_u = _mtl_name(umtl).lower()
                            is_lt_mtl = "ltcolored" in m_nm_u
                            in_stair_keep = (stair_keep_band is not None) and stair_keep_band.covers(c_pt)
                            in_deck = (
                                z_deck is not None
                                and z_deck_bot is not None
                                and (not deck_foot_poly.is_empty)
                                and (not in_foot)
                                and (not in_stair_keep)
                                and deck_foot_poly.covers(c_pt)
                            )
                            in_deck_int = in_deck and (not deck_interior.is_empty) and deck_interior.covers(c_pt)

                            emitted_tris: list[list[tuple[int, int, int]]] = [tri_idx]
                            if in_deck and z_deck is not None and z_deck_bot is not None:
                                if t_idx in deck_exposed_vert_idx:
                                    if zmax <= (z_bot + 0.015):
                                        removed_cnt += 1
                                        continue
                                    if zmin < (z_bot - 0.01) and zmax > (z_bot + 0.01):
                                        emitted_tris = _clip_tri_above_z(tri_idx, verts, vt_coords, add_v, add_vt, z_bot)
                                        clipped_cnt += 1
                                else:
                                    if in_deck_int and zmax <= (z_deck_bot + 0.015):
                                        removed_cnt += 1
                                        continue
                                    if (not in_deck_int) and zmax <= (z_bot + 0.015):
                                        removed_cnt += 1
                                        continue
                                    if nz_s < -0.50 and zm <= (z_deck + 0.02):
                                        removed_cnt += 1
                                        continue
                                    if nz_s > 0.50 and zm < (z_deck - 0.08):
                                        removed_cnt += 1
                                        continue
                                    if in_deck_int and zmax <= (z_deck + 0.03) and zmin < (z_deck_bot - 0.03):
                                        removed_cnt += 1
                                        continue
                                    if in_deck_int and zmin < (z_deck - 0.03) and zmax > (z_deck + 0.03):
                                        emitted_tris = _clip_tri_above_z(tri_idx, verts, vt_coords, add_v, add_vt, z_deck)
                                        clipped_cnt += 1
                                    elif in_deck_int and zmin < (z_deck_bot - 0.01) and zmax > (z_deck_bot + 0.01):
                                        emitted_tris = _clip_tri_above_z(tri_idx, verts, vt_coords, add_v, add_vt, z_deck_bot)
                                        clipped_cnt += 1
                                    elif (not in_deck_int) and zmin < (z_bot - 0.01) and zmax > (z_bot + 0.01):
                                        emitted_tris = _clip_tri_above_z(tri_idx, verts, vt_coords, add_v, add_vt, z_bot)
                                        clipped_cnt += 1
                            else:
                                if zmax <= (z_bot + 0.015):
                                    removed_cnt += 1
                                    continue
                                if in_foot and nz_s < -0.50 and zm <= (floor_z + 0.02):
                                    removed_cnt += 1
                                    continue
                                if nz_s > 0.50 and zm < (floor_z - 0.08) and in_foot:
                                    removed_cnt += 1
                                    continue
                                if in_int and zmax <= (floor_z + 0.03) and zmin < (floor_z - 0.03):
                                    removed_cnt += 1
                                    continue
                                if in_int and is_lt_mtl and zmax <= (floor_z + 0.06) and zm < (floor_z - 0.01):
                                    removed_cnt += 1
                                    continue
                                if in_int and zmin < (floor_z - 0.03) and zmax > (floor_z + 0.03):
                                    emitted_tris = _clip_tri_above_z(tri_idx, verts, vt_coords, add_v, add_vt, floor_z)
                                    clipped_cnt += 1
                                elif zmin < (z_bot - 0.01) and zmax > (z_bot + 0.01):
                                    emitted_tris = _clip_tri_above_z(tri_idx, verts, vt_coords, add_v, add_vt, z_bot)
                                    clipped_cnt += 1

                            for et in emitted_tris:
                                cleaned_tris.append((grp, umtl, et))
                                q0, q1, q2 = verts[et[0][0]], verts[et[1][0]], verts[et[2][0]]
                                qzmin = min(q0[2], q1[2], q2[2])
                                qzmax = max(q0[2], q1[2], q2[2])
                                qux, quy, quz = q1[0] - q0[0], q1[1] - q0[1], q1[2] - q0[2]
                                qvx, qvy, qvz = q2[0] - q0[0], q2[1] - q0[1], q2[2] - q0[2]
                                qnx = quy * qvz - quz * qvy
                                qny = quz * qvx - qux * qvz
                                qnz = qux * qvy - quy * qvx
                                qln = math.sqrt(qnx * qnx + qny * qny + qnz * qnz)
                                if qln > 1e-12 and abs(qnz / qln) <= 0.35:
                                    pts_2d = [(q0[0], q0[1]), (q1[0], q1[1]), (q2[0], q2[1])]
                                    best_pair = max(
                                        ((pts_2d[0], pts_2d[1]), (pts_2d[1], pts_2d[2]), (pts_2d[2], pts_2d[0])),
                                        key=lambda ab: (ab[0][0] - ab[1][0]) ** 2 + (ab[0][1] - ab[1][1]) ** 2,
                                    )
                                    if (best_pair[0][0] - best_pair[1][0]) ** 2 + (best_pair[0][1] - best_pair[1][1]) ** 2 > 1e-6:
                                        seg_v = LineString([best_pair[0], best_pair[1]])
                                        if qzmax > (z_bot + 0.02) and qzmin < z_rim_max:
                                            kept_vert_for_rim.append((seg_v, qzmin, qzmax, umtl))
                                        elif "iron_block" not in _mtl_name(umtl).lower() and "glass" not in _mtl_name(umtl).lower() and (float(floor_z) - 0.05) <= qzmin <= (float(floor_z) + 1.0):
                                            above_vert_for_rim.append((seg_v, umtl))

                        rim_segs = [item[0] for item in kept_vert_for_rim]
                        rim_tree = STRtree(rim_segs) if rim_segs else None
                        above_rim_segs = [item[0] for item in above_vert_for_rim]
                        above_rim_tree = STRtree(above_rim_segs) if above_rim_segs else None
                        bot_vn_i = add_vn((0.0, 0.0, -1.0))

                        def _emit_underside_slab_and_rim(fp_poly: Any, z_top_v: float, z_bot_v: float) -> tuple[int, int]:
                            slab_cnt = 0
                            rim_cnt = 0
                            dn_tris = _triangulate_cap_poly(fp_poly, z_bot_v)
                            if dn_tris:
                                for bp0, bp1, bp2 in dn_tris:
                                    corners_b = [
                                        (add_v(pt), add_vt((pt[0] * cap_uv_scale, pt[1] * cap_uv_scale)), bot_vn_i)
                                        for pt in (bp0, bp2, bp1)
                                    ]
                                    cleaned_tris.append(("g smooth_underside_slab", white_mtl, corners_b))
                                slab_cnt = len(dn_tris)
                            out_polys = (
                                [fp_poly]
                                if fp_poly.geom_type == "Polygon"
                                else [g for g in getattr(fp_poly, "geoms", []) if g.geom_type == "Polygon"]
                            )
                            for op in out_polys:
                                op_o = orient(op, sign=1.0)
                                rings = [list(op_o.exterior.coords)] + [list(r.coords) for r in op_o.interiors]
                                for r_coords in rings:
                                    for idx_e in range(len(r_coords) - 1):
                                        ex0, ey0 = float(r_coords[idx_e][0]), float(r_coords[idx_e][1])
                                        ex1, ey1 = float(r_coords[idx_e + 1][0]), float(r_coords[idx_e + 1][1])
                                        elen_full = math.hypot(ex1 - ex0, ey1 - ey0)
                                        if elen_full < 0.05:
                                            continue
                                        dx_e, dy_e = (ex1 - ex0) / elen_full, (ey1 - ey0) / elen_full
                                        n_sub = max(1, int(math.ceil(elen_full / 0.50)))
                                        for s_i in range(n_sub):
                                            t0 = s_i / n_sub
                                            t1_s = (s_i + 1) / n_sub
                                            x0 = ex0 + (ex1 - ex0) * t0
                                            y0 = ey0 + (ey1 - ey0) * t0
                                            x1 = ex0 + (ex1 - ex0) * t1_s
                                            y1 = ey0 + (ey1 - ey0) * t1_s
                                            elen = math.hypot(x1 - x0, y1 - y0)
                                            if elen < 0.05:
                                                continue
                                            mid_pt = Point(0.5 * (x0 + x1), 0.5 * (y0 + y1))
                                            z_cov_min = z_top_v
                                            cov_mtl_cand = None
                                            if rim_tree is not None:
                                                for hit_i in rim_tree.query(mid_pt.buffer(0.25)):
                                                    seg_r, rz0, rz1, r_mtl = kept_vert_for_rim[int(hit_i)]
                                                    if rz1 < (z_top_v - 0.15) or rz0 > (z_top_v - 0.03):
                                                        continue
                                                    sc = list(seg_r.coords)
                                                    slen = seg_r.length
                                                    if slen <= 1e-6:
                                                        continue
                                                    sdx, sdy = (sc[-1][0] - sc[0][0]) / slen, (sc[-1][1] - sc[0][1]) / slen
                                                    if abs(dx_e * sdx + dy_e * sdy) >= 0.70:
                                                        if rz0 < z_cov_min:
                                                            z_cov_min = rz0
                                                            cov_mtl_cand = r_mtl
                                            if z_cov_min <= (z_bot_v + 0.05):
                                                continue
                                            z_hi = min(float(z_top_v), float(z_cov_min)) if z_cov_min < (z_top_v - 0.03) else float(z_top_v)
                                            if (z_hi - z_bot_v) < 0.03:
                                                continue
                                            rim_mtl = cov_mtl_cand or white_mtl
                                            if cov_mtl_cand is None and above_rim_tree is not None:
                                                mtl_len: dict[str, float] = {}
                                                for hit_a in above_rim_tree.query(mid_pt.buffer(0.25)):
                                                    seg_a, a_mtl = above_vert_for_rim[int(hit_a)]
                                                    sc_a = list(seg_a.coords)
                                                    slen_a = seg_a.length
                                                    if slen_a <= 1e-6:
                                                        continue
                                                    sdx_a, sdy_a = (sc_a[-1][0] - sc_a[0][0]) / slen_a, (sc_a[-1][1] - sc_a[0][1]) / slen_a
                                                    if abs(dx_e * sdx_a + dy_e * sdy_a) >= 0.70:
                                                        mtl_len[a_mtl] = mtl_len.get(a_mtl, 0.0) + slen_a
                                                if mtl_len:
                                                    rim_mtl = max(mtl_len.items(), key=lambda kv: kv[1])[0]
                                            # Slightly inset synthetic rim (8mm inward from outer CCW / inner CW ring) so it never z-fights preserved facade faces
                                            inward_x = -dy_e * 0.008
                                            inward_y = dx_e * 0.008
                                            rx0, ry0 = x0 + inward_x, y0 + inward_y
                                            rx1, ry1 = x1 + inward_x, y1 + inward_y
                                            rn_i = add_vn((dy_e, -dx_e, 0.0))
                                            b0 = (rx0, ry0, z_bot_v)
                                            b1 = (rx1, ry1, z_bot_v)
                                            t1 = (rx1, ry1, z_hi)
                                            t0 = (rx0, ry0, z_hi)
                                            uv_b0 = (0.0, z_bot_v * cap_uv_scale)
                                            uv_b1 = (elen * cap_uv_scale, z_bot_v * cap_uv_scale)
                                            uv_t1 = (elen * cap_uv_scale, z_hi * cap_uv_scale)
                                            uv_t0 = (0.0, z_hi * cap_uv_scale)
                                            cleaned_tris.append((
                                                "g smooth_underside_rim",
                                                rim_mtl,
                                                [(add_v(b0), add_vt(uv_b0), rn_i), (add_v(b1), add_vt(uv_b1), rn_i), (add_v(t1), add_vt(uv_t1), rn_i)],
                                            ))
                                            cleaned_tris.append((
                                                "g smooth_underside_rim",
                                                rim_mtl,
                                                [(add_v(b0), add_vt(uv_b0), rn_i), (add_v(t1), add_vt(uv_t1), rn_i), (add_v(t0), add_vt(uv_t0), rn_i)],
                                            ))
                                            rim_cnt += 2
                            return slab_cnt, rim_cnt

                        main_slab_cnt, main_rim_cnt = _emit_underside_slab_and_rim(slab_foot_poly, float(floor_z), z_bot)
                        above_srcs = [g for g in (raw_cap, deck_foot_poly) if g is not None and not g.is_empty] + above_solid_polys
                        if above_srcs:
                            covered_fl_srcs = [g for g in (walk_fl_u, sub_plinth_poly) if g is not None and not g.is_empty]
                            covered_fl_mask = unary_union(covered_fl_srcs).buffer(0.02) if covered_fl_srcs else Polygon()
                            extra_bot_seal = _safe_diff(slab_foot_poly, covered_fl_mask)
                            if stair_keep_band is not None and not stair_keep_band.is_empty and not extra_bot_seal.is_empty:
                                extra_bot_seal = _safe_diff(extra_bot_seal, stair_keep_band)
                            if not extra_bot_seal.is_empty:
                                above_mask = unary_union(above_srcs).buffer(0.15)
                                extra_bot_seal = _strip_thin_slivers(extra_bot_seal.intersection(above_mask).buffer(0), 0.06)
                            if not extra_bot_seal.is_empty and extra_bot_seal.area >= 0.04:
                                extra_pl_tris = _triangulate_cap_poly(extra_bot_seal, float(floor_z) + 0.004)
                                if extra_pl_tris:
                                    epl_vn_i = add_vn((0.0, 0.0, 1.0))
                                    for ep0, ep1, ep2 in extra_pl_tris:
                                        corners_ep = [
                                            (add_v(pt), add_vt((pt[0] * cap_uv_scale, pt[1] * cap_uv_scale)), epl_vn_i)
                                            for pt in (ep0, ep1, ep2)
                                        ]
                                        cleaned_tris.append(("g column_floor_plinths", white_mtl, corners_ep))
                                    stats["smooth_underside_extra_plinth_tris"] = len(extra_pl_tris)
                        deck_slab_cnt = 0
                        deck_rim_cnt = 0
                        if z_deck is not None and z_deck_bot is not None and not deck_foot_poly.is_empty:
                            deck_slab_cnt, deck_rim_cnt = _emit_underside_slab_and_rim(deck_foot_poly, z_deck, z_deck_bot)
                            stats["smooth_underside_deck_z"] = round(z_deck, 3)
                            stats["smooth_underside_deck_slab_tris"] = deck_slab_cnt
                        stats["smooth_underside_slab_tris"] = main_slab_cnt + deck_slab_cnt
                        stats["smooth_underside_removed_tris"] = removed_cnt
                        stats["smooth_underside_clipped_tris"] = clipped_cnt
                        stats["smooth_underside_rim_tris"] = main_rim_cnt + deck_rim_cnt
                        kept_tris = cleaned_tris

    if cfg.purge_floating_detached and kept_tris:
        from engine.fixes.floor_rebuild import detect_floating_detached_faces

        v_np_fl2 = np.array(verts, dtype=np.float64)
        fv_fl2 = np.array([[t[0][0], t[1][0], t[2][0]] for _, _, t in kept_tris], dtype=np.int64)
        fl_mask2, _ = detect_floating_detached_faces(
            v_np_fl2,
            fv_fl2,
            keep_bboxes=cfg.floating_keep_bboxes,
        )
        if fl_mask2.any():
            kept_tris = [t for idx_t, t in enumerate(kept_tris) if not fl_mask2[idx_t]]
            stats["purged_floating_detached"] = int(stats.get("purged_floating_detached", 0)) + int(fl_mask2.sum())

    if cfg.fix_streaked_uvs and kept_tris:
        textured_mtls = set(tex_by_mtl.keys())

        def _horiz_xy_jacobian(pts_arr: np.ndarray, uvs_arr: list[tuple[float, float]]) -> tuple[float, float, float, float] | None:
            p00 = float(pts_arr[1, 0] - pts_arr[0, 0])
            p01 = float(pts_arr[2, 0] - pts_arr[0, 0])
            p10 = float(pts_arr[1, 1] - pts_arr[0, 1])
            p11 = float(pts_arr[2, 1] - pts_arr[0, 1])
            det_xy = p00 * p11 - p01 * p10
            if abs(det_xy) <= 1e-9:
                return None
            eu0 = uvs_arr[1][0] - uvs_arr[0][0]
            eu1 = uvs_arr[2][0] - uvs_arr[0][0]
            ev0 = uvs_arr[1][1] - uvs_arr[0][1]
            ev1 = uvs_arr[2][1] - uvs_arr[0][1]
            inv_xy = 1.0 / det_xy
            return (
                (eu0 * p11 - eu1 * p10) * inv_xy,
                (-eu0 * p01 + eu1 * p00) * inv_xy,
                (ev0 * p11 - ev1 * p10) * inv_xy,
                (-ev0 * p01 + ev1 * p00) * inv_xy,
            )

        scales_by_mtl: dict[str, list[float]] = defaultdict(list)
        for _grp, umtl, tri_idx in kept_tris:
            m_nm = _mtl_name(umtl)
            if textured_mtls and m_nm not in textured_mtls:
                continue
            pts = np.array([verts[tri_idx[k][0]] for k in range(3)], dtype=np.float64)
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            ln = float(np.linalg.norm(cr))
            if ln <= 1e-12 or (0.5 * ln) <= 0.02 or (cr[2] / ln) <= 0.90:
                continue
            if any(not (0 <= tri_idx[k][1] < len(vt_coords) and vt_coords[tri_idx[k][1]] is not None) for k in range(3)):
                continue
            uvs_s = [vt_coords[tri_idx[k][1]] for k in range(3)]
            assert uvs_s[0] is not None and uvs_s[1] is not None and uvs_s[2] is not None
            jxy = _horiz_xy_jacobian(pts, [uvs_s[0], uvs_s[1], uvs_s[2]])
            if jxy is None:
                continue
            j00, j01, j10, j11 = jxy
            ang_d = math.degrees(math.atan2(j01, j00)) % 90.0
            n0 = math.hypot(j00, j01)
            n1 = math.hypot(j10, j11)
            cos_sh = abs(j00 * j10 + j01 * j11) / max(n0 * n1, 1e-9)
            if (ang_d <= 5.0 or ang_d >= 85.0) and cos_sh <= 0.15 and 0.10 <= min(n0, n1) and max(n0, n1) <= 8.0:
                scales_by_mtl[umtl].append(0.5 * (n0 + n1))

        horiz_scale_by_mtl: dict[str, float] = {
            um: max(0.25, min(4.0, float(np.median(vals))))
            for um, vals in scales_by_mtl.items()
            if vals
        }

        for idx_t, (grp, umtl, tri_idx) in enumerate(kept_tris):
            m_nm = _mtl_name(umtl)
            if textured_mtls and m_nm not in textured_mtls:
                continue
            tp_uv = tex_by_mtl.get(m_nm)
            tlow_uv = tp_uv.name.lower() if tp_uv is not None else ""
            hay_uv = f"{m_nm.lower()} {tlow_uv}"
            pts = np.array([verts[tri_idx[k][0]] for k in range(3)], dtype=np.float64)
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            ln = float(np.linalg.norm(cr))
            area3d = 0.5 * ln
            if area3d <= 0.02 or ln <= 1e-12:
                continue
            un = cr / ln
            uvs: list[tuple[float, float]] = []
            bad_uv = False
            skewed_horiz = False
            for k in range(3):
                ti = tri_idx[k][1]
                uv = vt_coords[ti] if 0 <= ti < len(vt_coords) else None
                if uv is None:
                    bad_uv = True
                    break
                uvs.append(uv)
            if not bad_uv:
                e0_u, e0_v = uvs[1][0] - uvs[0][0], uvs[1][1] - uvs[0][1]
                e1_u, e1_v = uvs[2][0] - uvs[0][0], uvs[2][1] - uvs[0][1]
                area_uv = 0.5 * abs(e0_u * e1_v - e0_v * e1_u)
                max_uv_e = max(
                    math.hypot(uvs[1][0] - uvs[0][0], uvs[1][1] - uvs[0][1]),
                    math.hypot(uvs[2][0] - uvs[1][0], uvs[2][1] - uvs[1][1]),
                    math.hypot(uvs[0][0] - uvs[2][0], uvs[0][1] - uvs[2][1]),
                )
                if (area_uv / area3d) < 0.05 or (max_uv_e > 0.15 and (max_uv_e * max_uv_e) / max(area_uv, 1e-9) > 120.0):
                    bad_uv = True
                else:
                    e0_3 = pts[1] - pts[0]
                    e1_3 = pts[2] - pts[0]
                    e0_len = float(np.linalg.norm(e0_3))
                    if e0_len > 1e-9:
                        bx = e0_3 / e0_len
                        nrm = cr / ln
                        by = np.cross(nrm, bx)
                        p00, p01 = float(np.dot(e0_3, bx)), float(np.dot(e1_3, bx))
                        p10, p11 = float(np.dot(e0_3, by)), float(np.dot(e1_3, by))
                        det_p = p00 * p11 - p01 * p10
                        if abs(det_p) > 1e-9:
                            inv_det = 1.0 / det_p
                            j00 = (e0_u * p11 - e1_u * p10) * inv_det
                            j01 = (-e0_u * p01 + e1_u * p00) * inv_det
                            j10 = (e0_v * p11 - e1_v * p10) * inv_det
                            j11 = (-e0_v * p01 + e1_v * p00) * inv_det
                            sv = np.linalg.svd(np.array([[j00, j01], [j10, j11]], dtype=np.float64), compute_uv=False)
                            s_max, s_min = float(sv[0]), float(sv[1])
                            if (s_max / max(s_min, 1e-9)) > 6.0 or s_max > 8.0 or s_min < 0.10:
                                bad_uv = True
                if not bad_uv and abs(float(un[2])) > 0.90 and "ltcolored" not in hay_uv:
                    jxy = _horiz_xy_jacobian(pts, uvs)
                    if jxy is not None:
                        j00, j01, j10, j11 = jxy
                        ang_d = math.degrees(math.atan2(j01, j00)) % 90.0
                        cos_sh = abs(j00 * j10 + j01 * j11) / max(math.hypot(j00, j01) * math.hypot(j10, j11), 1e-9)
                        if (5.0 < ang_d < 85.0) or cos_sh > 0.15:
                            bad_uv = True
                            skewed_horiz = True
            if bad_uv:
                ax, ay, az = abs(float(un[0])), abs(float(un[1])), abs(float(un[2]))
                hscale = horiz_scale_by_mtl.get(umtl, 1.0) if az >= max(ax, ay) else 1.0
                new_corners = []
                for vi, _ti, ni in tri_idx:
                    px, py, pz = verts[vi]
                    proj = (px * hscale, py * hscale) if az >= max(ax, ay) else ((py, pz) if ax >= ay else (px, pz))
                    new_corners.append((vi, add_vt(proj), ni))
                kept_tris[idx_t] = (grp, umtl, new_corners)
                stats["streaked_uvs_healed"] += 1
                if skewed_horiz:
                    stats["skewed_floor_uvs_healed"] += 1

    if cfg.fix_coplanar and kept_tris:
        v_np = np.array(verts, dtype=np.float64)
        deduped: list[tuple[str, str, list[tuple[int, int, int]]]] = []
        seen_tri_keys: dict[tuple[Any, ...], Any] = {}
        seen_centroids: dict[tuple[int, int, int], list[tuple[float, Any]]] = defaultdict(list)
        for grp, umtl, tri_idx in kept_tris:
            pts = [v_np[tri_idx[0][0]], v_np[tri_idx[1][0]], v_np[tri_idx[2][0]]]
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            ln = float(np.linalg.norm(cr))
            if ln < 1e-12:
                stats["purged_degenerate"] += 1
                continue
            fn = cr / ln
            area = 0.5 * ln
            qpts = tuple(sorted((int(round(p[0] * 500.0)), int(round(p[1] * 500.0)), int(round(p[2] * 500.0))) for p in pts))
            if qpts in seen_tri_keys and float(np.dot(fn, seen_tri_keys[qpts])) > 0.95:
                stats["removed_duplicate_tris"] += 1
                continue
            c = (pts[0] + pts[1] + pts[2]) / 3.0
            ckey = (int(round(float(c[0]) * 500.0)), int(round(float(c[1]) * 500.0)), int(round(float(c[2]) * 500.0)))
            if any(abs(pa - area) <= 0.02 * max(pa, area, 1e-6) and float(np.dot(fn, pn)) > 0.98 for pa, pn in seen_centroids[ckey]):
                stats["removed_duplicate_tris"] += 1
                continue
            seen_tri_keys[qpts] = fn
            seen_centroids[ckey].append((area, fn))
            deduped.append((grp, umtl, tri_idx))
        kept_tris = deduped

        def _is_green_dado(umtl_s: str) -> bool:
            return _is_dark_green_concrete_mtl(umtl_s, tex_by_mtl, kd_by_mtl, rgb_cache)

        def _is_plain_or_floor_tile(umtl_s: str) -> bool:
            if _is_green_dado(umtl_s):
                return False
            m_nm_s = _mtl_name(umtl_s)
            tp_s = tex_by_mtl.get(m_nm_s)
            tlow = tp_s.name.lower() if tp_s is not None else ""
            hay = f"{m_nm_s.lower()} {tlow}"
            if (umtl_s == white_mtl) or ("concrete_white" in hay):
                return True
            return any(tok in hay for tok in ("quartz", "sandstone", "plank", "wood", "floor", "tile"))

        def _is_white_wall_finish(umtl_s: str) -> bool:
            if _is_green_dado(umtl_s):
                return False
            m_nm_s = _mtl_name(umtl_s)
            tp_s = tex_by_mtl.get(m_nm_s)
            tlow = tp_s.name.lower() if tp_s is not None else ""
            return (umtl_s == white_mtl) or ("concrete_white" in f"{m_nm_s.lower()} {tlow}")

        def _is_wall_backing_mtl(umtl_s: str) -> bool:
            if _is_green_dado(umtl_s) or _is_white_wall_finish(umtl_s):
                return False
            m_nm_s = _mtl_name(umtl_s)
            tp_s = tex_by_mtl.get(m_nm_s)
            tlow = tp_s.name.lower() if tp_s is not None else ""
            hay = f"{m_nm_s.lower()} {tlow}"
            return any(tok in hay for tok in ("quartz", "stone", "cobblestone", "brick", "planks", "wood", "terracotta", "clay"))

        for _ in range(2):
            planes: dict[tuple[int, int], list[tuple[float, float, float, float, int, str, float, int, tuple[tuple[float, float], ...], float]]] = defaultdict(list)
            angled_buckets: dict[tuple[int, int], list[tuple[float, float, float, float, int, str, float, int, tuple[tuple[float, float], ...], float, tuple[float, float], tuple[np.ndarray, ...]]]] = defaultdict(list)
            sloped_buckets: dict[tuple[int, int, int, int], list[tuple[float, float, float, float, int, str, float, int, tuple[tuple[float, float], ...], float, np.ndarray, tuple[np.ndarray, ...]]]] = defaultdict(list)
            tri_norms: list[Any] = []
            for idx_t, (_grp, umtl, tri_idx) in enumerate(kept_tris):
                pts = np.array([verts[tri_idx[0][0]], verts[tri_idx[1][0]], verts[tri_idx[2][0]]], dtype=np.float64)
                cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
                ln = float(np.linalg.norm(cr))
                fn = (cr / ln) if ln > 1e-12 else np.array([0.0, 0.0, 1.0])
                tri_norms.append(fn)
                area = 0.5 * ln
                if area < 0.002:
                    continue
                cent = pts.mean(axis=0)
                matched_axis = False
                for ax in (0, 1, 2):
                    if abs(fn[ax]) > 0.98:
                        uax, vax = [x for x in (0, 1, 2) if x != ax]
                        c_val = float(cent[ax])
                        p_coord = int(round(c_val / 0.004))
                        uv_pts = tuple((float(pts[k, uax]), float(pts[k, vax])) for k in range(3))
                        planes[(ax, p_coord)].append((
                            float(pts[:, uax].min()), float(pts[:, uax].max()),
                            float(pts[:, vax].min()), float(pts[:, vax].max()),
                            1 if fn[ax] > 0 else -1, umtl, area, idx_t, uv_pts, c_val,
                        ))
                        matched_axis = True
                        break
                if not matched_axis and abs(fn[2]) < 0.08:
                    n2l = math.hypot(float(fn[0]), float(fn[1]))
                    if n2l > 1e-6:
                        nx, ny = float(fn[0]) / n2l, float(fn[1]) / n2l
                        if nx > 1e-6 or (abs(nx) <= 1e-6 and ny > 0.0):
                            s_ang = 1
                            ncx, ncy = nx, ny
                        else:
                            s_ang = -1
                            ncx, ncy = -nx, -ny
                        ang_bin = int(round(math.degrees(math.atan2(ncy, ncx)) / 2.0))
                        d_val = float(cent[0] * ncx + cent[1] * ncy)
                        d_bin = int(round(d_val / 0.006))
                        tx, ty = -ncy, ncx
                        us = [float(pts[k, 0] * tx + pts[k, 1] * ty) for k in range(3)]
                        vs_z = [float(pts[k, 2]) for k in range(3)]
                        uv_pts = tuple((us[k], vs_z[k]) for k in range(3))
                        angled_buckets[(ang_bin, d_bin)].append((
                            min(us), max(us), min(vs_z), max(vs_z),
                            s_ang, umtl, area, idx_t, uv_pts, d_val, (ncx, ncy), (pts[0], pts[1], pts[2]),
                        ))
                elif not matched_axis:
                    if fn[2] > 1e-6 or (abs(fn[2]) <= 1e-6 and fn[0] > 0.0):
                        s_slp = 1
                        nc = fn
                    else:
                        s_slp = -1
                        nc = -fn
                    d_val_s = float(np.dot(cent, nc))
                    skey = (int(round(nc[0] / 0.03)), int(round(nc[1] / 0.03)), int(round(nc[2] / 0.03)), int(round(d_val_s / 0.006)))
                    t1_raw = np.cross(nc, np.array([0.0, 0.0, 1.0]))
                    t1_ln = float(np.linalg.norm(t1_raw))
                    t1_s = (t1_raw / t1_ln) if t1_ln > 1e-6 else np.array([1.0, 0.0, 0.0])
                    t2_s = np.cross(nc, t1_s)
                    us_s = [float(np.dot(pts[k], t1_s)) for k in range(3)]
                    vs_s = [float(np.dot(pts[k], t2_s)) for k in range(3)]
                    uv_s = tuple((us_s[k], vs_s[k]) for k in range(3))
                    sloped_buckets[skey].append((
                        min(us_s), max(us_s), min(vs_s), max(vs_s),
                        s_slp, umtl, area, idx_t, uv_s, d_val_s, nc, (pts[0], pts[1], pts[2]),
                    ))

            tri_offsets: dict[int, float] = {}
            poly_cache: dict[int, Polygon] = {}

            def _set_tri_offset(ti_k: int, val: float) -> None:
                prev = tri_offsets.get(ti_k)
                if prev is None or abs(val) > abs(prev):
                    tri_offsets[ti_k] = val

            def _apply_coplanar_pair(
                ax_val: int,
                ti1: int, s1: int, m1: str, a1: float, uv1: tuple[tuple[float, float], ...], c1: float,
                ti2: int, s2: int, m2: str, a2: float, uv2: tuple[tuple[float, float], ...], c2: float,
                sep_opposite: float, sep_same: float,
            ) -> None:
                p1_2d = poly_cache.get(ti1)
                if p1_2d is None:
                    p1_2d = Polygon(uv1)
                    poly_cache[ti1] = p1_2d
                p2_2d = poly_cache.get(ti2)
                if p2_2d is None:
                    p2_2d = Polygon(uv2)
                    poly_cache[ti2] = p2_2d
                if not (p1_2d.is_valid and p2_2d.is_valid):
                    return
                inter_a = float(p1_2d.intersection(p2_2d).area)
                if inter_a <= max(0.002, 0.05 * min(a1, a2)):
                    return
                if s1 != s2:
                    if ax_val == 2:
                        if s1 < 0:
                            _set_tri_offset(ti1, sep_opposite)
                        if s2 < 0:
                            _set_tri_offset(ti2, sep_opposite)
                    else:
                        # Never push primary visible wall finishes forward out of plane against hidden internal backing;
                        # push only internal backing inward along its own normal (+0.006/+0.009m into the wall core).
                        vis1 = _is_white_wall_finish(m1) or _is_green_dado(m1)
                        vis2 = _is_white_wall_finish(m2) or _is_green_dado(m2)
                        back1, back2 = _is_wall_backing_mtl(m1), _is_wall_backing_mtl(m2)
                        sep_back = max(sep_opposite * 2.4, 0.006)
                        if (vis1 and back2) or (_is_white_wall_finish(m1) and m1 != m2 and not vis2):
                            _set_tri_offset(ti2, sep_back)
                        elif (vis2 and back1) or (_is_white_wall_finish(m2) and m1 != m2 and not vis1):
                            _set_tri_offset(ti1, sep_back)
                        elif _is_white_wall_finish(m1) and _is_green_dado(m2):
                            _set_tri_offset(ti2, sep_back)
                        elif _is_white_wall_finish(m2) and _is_green_dado(m1):
                            _set_tri_offset(ti1, sep_back)
                        elif m1 == m2:
                            if _is_white_wall_finish(m1):
                                pass  # Never shift bright-white wall finish out of plane; single-sided backface culling prevents self-z-fight
                            elif abs(c1 - c2) <= 0.0025:
                                _set_tri_offset(ti1, 0.0015)
                                _set_tri_offset(ti2, 0.0015)
                        else:
                            _set_tri_offset(ti1, sep_opposite)
                            _set_tri_offset(ti2, sep_opposite)
                elif m1 != m2:
                    if _is_green_dado(m1) and _is_plain_or_floor_tile(m2):
                        _set_tri_offset(ti1, sep_same)
                    elif _is_green_dado(m2) and _is_plain_or_floor_tile(m1):
                        _set_tri_offset(ti2, sep_same)
                    elif ax_val != 2 and _is_white_wall_finish(m1) and _is_wall_backing_mtl(m2):
                        _set_tri_offset(ti2, -max(sep_opposite * 2.4, 0.006))
                    elif ax_val != 2 and _is_white_wall_finish(m2) and _is_wall_backing_mtl(m1):
                        _set_tri_offset(ti1, -max(sep_opposite * 2.4, 0.006))
                    elif ax_val != 2 and _is_white_wall_finish(m1):
                        _set_tri_offset(ti2, sep_same)
                    elif ax_val != 2 and _is_white_wall_finish(m2):
                        _set_tri_offset(ti1, sep_same)
                    else:
                        win = ti1 if a1 <= a2 else ti2
                        _set_tri_offset(win, sep_same)

            for (ax, p_coord), items in planes.items():
                if len(items) >= 2:
                    items.sort(key=lambda it: it[0])
                    for i in range(len(items)):
                        u10, u11, v10, v11, s1, m1, a1, ti1, uv1, c1 = items[i]
                        for j in range(i + 1, len(items)):
                            u20, u21, v20, v21, s2, m2, a2, ti2, uv2, c2 = items[j]
                            if u20 >= u11 - 0.03:
                                break
                            if abs(c1 - c2) > 0.005 or min(v11, v21) - max(v10, v20) <= 0.03:
                                continue
                            _apply_coplanar_pair(ax, ti1, s1, m1, a1, uv1, c1, ti2, s2, m2, a2, uv2, c2, 0.0025, 0.0020)
                nbr = planes.get((ax, p_coord + 1))
                if nbr:
                    for u10, u11, v10, v11, s1, m1, a1, ti1, uv1, c1 in items:
                        for u20, u21, v20, v21, s2, m2, a2, ti2, uv2, c2 in nbr:
                            if abs(c1 - c2) > 0.005:
                                continue
                            if min(u11, u21) - max(u10, u20) <= 0.03 or min(v11, v21) - max(v10, v20) <= 0.03:
                                continue
                            _apply_coplanar_pair(ax, ti1, s1, m1, a1, uv1, c1, ti2, s2, m2, a2, uv2, c2, 0.0025, 0.0020)

            for (ang_b, d_b), aitems in angled_buckets.items():
                cand_lists: list[tuple[bool, list[Any]]] = [(True, aitems)]
                for da, dd in ((0, 1), (1, -1), (1, 0), (1, 1)):
                    nb = angled_buckets.get((ang_b + da, d_b + dd))
                    if nb:
                        cand_lists.append((False, nb))
                for same_bucket, bitems in cand_lists:
                    n_b = len(aitems)
                    for i in range(n_b):
                        u10, u11, v10, v11, s1, m1, a1, ti1, uv1, d1, (ncx1, ncy1), pts1 = aitems[i]
                        j_start = i + 1 if same_bucket else 0
                        n_other = len(bitems)
                        for j in range(j_start, n_other):
                            _u20, _u21, v20, v21, s2, m2, a2, ti2, _uv2, d2, (ncx2, ncy2), pts2 = bitems[j]
                            if (ncx1 * ncx2 + ncy1 * ncy2) < 0.998 or abs(d1 - d2) > 0.008:
                                continue
                            if min(v11, v21) - max(v10, v20) <= 0.03:
                                continue
                            # Project pts2 into plane 1's tangent frame to prevent cross-bin coordinate skew
                            tx1, ty1 = -ncy1, ncx1
                            uv2_proj = tuple((float(p[0] * tx1 + p[1] * ty1), float(p[2])) for p in pts2)
                            if min(max(p[0] for p in uv2_proj), u11) - max(min(p[0] for p in uv2_proj), u10) <= 0.03:
                                continue
                            p1_2d = poly_cache.get(ti1)
                            if p1_2d is None:
                                p1_2d = Polygon(uv1)
                                poly_cache[ti1] = p1_2d
                            p2_2d = Polygon(uv2_proj)
                            if not (p1_2d.is_valid and p2_2d.is_valid):
                                continue
                            inter_a = float(p1_2d.intersection(p2_2d).area)
                            if inter_a <= max(0.002, 0.05 * min(a1, a2)):
                                continue
                            if s1 != s2:
                                vis1 = _is_white_wall_finish(m1) or _is_green_dado(m1)
                                vis2 = _is_white_wall_finish(m2) or _is_green_dado(m2)
                                back1, back2 = _is_wall_backing_mtl(m1), _is_wall_backing_mtl(m2)
                                if (vis1 and back2) or (_is_white_wall_finish(m1) and m1 != m2 and not vis2):
                                    _set_tri_offset(ti2, 0.009)
                                elif (vis2 and back1) or (_is_white_wall_finish(m2) and m1 != m2 and not vis1):
                                    _set_tri_offset(ti1, 0.009)
                                elif _is_white_wall_finish(m1) and _is_green_dado(m2):
                                    _set_tri_offset(ti2, 0.009)
                                elif _is_white_wall_finish(m2) and _is_green_dado(m1):
                                    _set_tri_offset(ti1, 0.009)
                                elif m1 == m2:
                                    if _is_white_wall_finish(m1):
                                        pass
                                    elif abs(d1 - d2) <= 0.003:
                                        _set_tri_offset(ti1, 0.0015)
                                        _set_tri_offset(ti2, 0.0015)
                                else:
                                    _set_tri_offset(ti1, 0.0030)
                                    _set_tri_offset(ti2, 0.0030)
                            elif m1 != m2:
                                if _is_green_dado(m1) and _is_plain_or_floor_tile(m2):
                                    _set_tri_offset(ti1, 0.0025)
                                elif _is_green_dado(m2) and _is_plain_or_floor_tile(m1):
                                    _set_tri_offset(ti2, 0.0025)
                                elif _is_white_wall_finish(m1) and _is_wall_backing_mtl(m2):
                                    _set_tri_offset(ti2, -0.009)
                                elif _is_white_wall_finish(m2) and _is_wall_backing_mtl(m1):
                                    _set_tri_offset(ti1, -0.009)
                                elif _is_white_wall_finish(m1):
                                    _set_tri_offset(ti2, 0.0025)
                                elif _is_white_wall_finish(m2):
                                    _set_tri_offset(ti1, 0.0025)
                                else:
                                    win = ti1 if a1 <= a2 else ti2
                                    _set_tri_offset(win, 0.0025)
            for _skey, sitems in sloped_buckets.items():
                if len(sitems) < 2:
                    continue
                for i in range(len(sitems)):
                    u10, u11, v10, v11, s1, m1, a1, ti1, uv1, d1, n1, _pts1 = sitems[i]
                    for j in range(i + 1, len(sitems)):
                        u20, u21, v20, v21, s2, m2, a2, ti2, uv2, d2, n2, _pts2 = sitems[j]
                        if abs(float(np.dot(n1, n2))) < 0.995 or abs(d1 - d2) > 0.008:
                            continue
                        if min(u11, u21) - max(u10, u20) <= 0.03 or min(v11, v21) - max(v10, v20) <= 0.03:
                            continue
                        p1_2d = poly_cache.get(ti1)
                        if p1_2d is None:
                            p1_2d = Polygon(uv1)
                            poly_cache[ti1] = p1_2d
                        p2_2d = poly_cache.get(ti2)
                        if p2_2d is None:
                            p2_2d = Polygon(uv2)
                            poly_cache[ti2] = p2_2d
                        if not (p1_2d.is_valid and p2_2d.is_valid):
                            continue
                        if float(p1_2d.intersection(p2_2d).area) <= max(0.002, 0.05 * min(a1, a2)):
                            continue
                        if s1 != s2:
                            if _is_green_dado(m1) and not _is_green_dado(m2):
                                _set_tri_offset(ti2, 0.006)
                            elif _is_green_dado(m2) and not _is_green_dado(m1):
                                _set_tri_offset(ti1, 0.006)
                            elif _is_white_wall_finish(m1) and _is_wall_backing_mtl(m2):
                                _set_tri_offset(ti2, 0.006)
                            elif _is_white_wall_finish(m2) and _is_wall_backing_mtl(m1):
                                _set_tri_offset(ti1, 0.006)
                            elif m1 != m2:
                                _set_tri_offset(ti1, 0.0025)
                                _set_tri_offset(ti2, 0.0025)
                        elif m1 != m2:
                            if _is_green_dado(m1):
                                _set_tri_offset(ti1, 0.0025)
                            elif _is_green_dado(m2):
                                _set_tri_offset(ti2, 0.0025)
                            elif _is_white_wall_finish(m1):
                                _set_tri_offset(ti2, 0.0025)
                            elif _is_white_wall_finish(m2):
                                _set_tri_offset(ti1, 0.0025)
                            else:
                                win = ti1 if a1 <= a2 else ti2
                                _set_tri_offset(win, 0.0025)
            if not tri_offsets:
                break
            stats["separated_coplanar_tris"] += len(tri_offsets)
            moved_v_cache: dict[tuple[float, float, float], int] = {}

            def _add_welded_v(pt: tuple[float, float, float]) -> int:
                vkey = (round(pt[0], 5), round(pt[1], 5), round(pt[2], 5))
                cached_vi = moved_v_cache.get(vkey)
                if cached_vi is not None:
                    return cached_vi
                new_vi = add_v(pt)
                moved_v_cache[vkey] = new_vi
                return new_vi

            new_kept: list[tuple[str, str, list[tuple[int, int, int]]]] = []
            for idx_t, (grp, umtl, tri_idx) in enumerate(kept_tris):
                d_off = tri_offsets.get(idx_t, 0.0)
                if abs(d_off) > 0.0:
                    fn = tri_norms[idx_t]
                    dx, dy, dz = float(fn[0] * d_off), float(fn[1] * d_off), float(fn[2] * d_off)
                    new_kept.append((grp, umtl, [(_add_welded_v((verts[vi][0] + dx, verts[vi][1] + dy, verts[vi][2] + dz)), ti, ni) for vi, ti, ni in tri_idx]))
                else:
                    new_kept.append((grp, umtl, tri_idx))
            kept_tris = new_kept

    if cfg.purge_floating_detached and kept_tris:
        from engine.fixes.floor_rebuild import detect_floating_detached_faces

        for _ in range(2):
            v_np_fl3 = np.array(verts, dtype=np.float64)
            fv_fl3 = np.array([[t[0][0], t[1][0], t[2][0]] for _, _, t in kept_tris], dtype=np.int64)
            fl_mask3, _ = detect_floating_detached_faces(
                v_np_fl3, fv_fl3, keep_bboxes=cfg.floating_keep_bboxes
            )
            if not fl_mask3.any():
                break
            kept_tris = [t for idx_t, t in enumerate(kept_tris) if not fl_mask3[idx_t]]
            stats["purged_floating_detached"] = int(stats.get("purged_floating_detached", 0)) + int(fl_mask3.sum())

    if cfg.purge_degenerate and kept_tris:
        v_np_end = np.array(verts, dtype=np.float64)
        non_degen: list[tuple[str, str, list[tuple[int, int, int]]]] = []
        for item_t in kept_tris:
            tri_i = item_t[2]
            p0, p1, p2 = v_np_end[tri_i[0][0]], v_np_end[tri_i[1][0]], v_np_end[tri_i[2][0]]
            if is_degenerate(p0, p1, p2):
                stats["purged_degenerate"] += 1
                continue
            non_degen.append(item_t)
        kept_tris = non_degen

    # Flatten smeared vertex normals across sharp (> ~26 deg) architectural corners while keeping genuine curved shading intact
    if kept_tris and vn_vecs:
        n_vns_orig = len(vn_vecs)
        desmeared_tris: list[tuple[str, str, list[tuple[int, int, int]]]] = []
        fixed_vn_cnt = 0
        for grp, umtl, tri_idx in kept_tris:
            p0, p1, p2 = verts[tri_idx[0][0]], verts[tri_idx[1][0]], verts[tri_idx[2][0]]
            ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            cnx, cny, cnz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            ln_n = math.sqrt(cnx * cnx + cny * cny + cnz * cnz)
            if ln_n > 1e-12:
                fn_t = (cnx / ln_n, cny / ln_n, cnz / ln_n)
                needs_flat_vn = False
                for _vi, _ti, ni in tri_idx:
                    if 0 <= ni < n_vns_orig:
                        vnv = vn_vecs[ni]
                        if vnv is not None and (fn_t[0] * vnv[0] + fn_t[1] * vnv[1] + fn_t[2] * vnv[2]) < 0.90:
                            needs_flat_vn = True
                            break
                if needs_flat_vn:
                    flat_ni = add_vn(fn_t)
                    tri_idx = [(vi, ti, flat_ni) for vi, ti, _ in tri_idx]
                    fixed_vn_cnt += 1
            desmeared_tris.append((grp, umtl, tri_idx))
        kept_tris = desmeared_tris
        if fixed_vn_cnt:
            stats["desmeared_sharp_corner_vns"] = fixed_vn_cnt

    v_map: dict[int, int] = {}
    vt_map: dict[int, int] = {}
    vn_map: dict[int, int] = {}
    compact_verts: list[str] = []
    compact_vts: list[str] = []
    compact_vns: list[str] = []
    compact_tris: list[tuple[str, str, list[tuple[int, int, int]]]] = []
    for grp, umtl, tri_idx in kept_tris:
        new_tri: list[tuple[int, int, int]] = []
        for vi, ti, ni in tri_idx:
            nvi = v_map.get(vi)
            if nvi is None:
                vx, vy, vz = verts[vi]
                nvi = len(compact_verts)
                v_map[vi] = nvi
                compact_verts.append(f"v {vx:.6f} {vy:.6f} {vz:.6f}")
            nti = -1
            if ti >= 0:
                nti = vt_map.get(ti, -1)
                if nti < 0:
                    nti = len(compact_vts)
                    vt_map[ti] = nti
                    compact_vts.append(vts[ti])
            nni = -1
            if ni >= 0:
                nni = vn_map.get(ni, -1)
                if nni < 0:
                    nni = len(compact_vns)
                    vn_map[ni] = nni
                    compact_vns.append(vns[ni])
            new_tri.append((nvi, nti, nni))
        compact_tris.append((grp, umtl, new_tri))

    out_lines = list(header_lines)
    out_lines.extend(compact_verts)
    out_lines.extend(compact_vts)
    out_lines.extend(compact_vns)

    def fmt_tok(vi: int, ti: int, ni: int) -> str:
        vs = str(vi + 1)
        if ti >= 0 and ni >= 0:
            return f"{vs}/{ti + 1}/{ni + 1}"
        if ti >= 0:
            return f"{vs}/{ti + 1}"
        if ni >= 0:
            return f"{vs}//{ni + 1}"
        return vs

    last_grp, last_mtl = "", ""
    for grp, umtl, tri_idx in compact_tris:
        if grp != last_grp:
            out_lines.append(grp)
            last_grp = grp
        if umtl and umtl != last_mtl:
            out_lines.append(umtl)
            last_mtl = umtl
        out_lines.append(f"f {' '.join(fmt_tok(vi, ti, ni) for vi, ti, ni in tri_idx)}")
    dst_obj.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return dict(stats)
