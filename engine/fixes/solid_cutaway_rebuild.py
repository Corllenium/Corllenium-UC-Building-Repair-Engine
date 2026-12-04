"""Engine v2 — Deterministic Manifold Solid Architectural Rebuilder (`solid-rebuild`).

Reads a raw architectural floor OBJ (Unity Y-up metres or CKPT-17 Z-up inches)
as exact 3D structural truth and reconstructs 100% watertight, zero-glitch,
stackable solid cutaway geometry via ``manifold3d`` + ``mapbox-earcut``:

- ``Floor_Slab``: continuous solid floor slab (+ genuine raised floor steps), 0 wall stubs.
- ``Stairs``: watertight solid stepped stair treads/risers (0 diagonal spiderwebs).
- ``Column_XX__Plinth / __Lower / __Upper``: isolated compact structural columns.
- ``Wall_Ext_{W,E,N,S}_XX__Plinth / __Lower / __Upper``: exterior perimeter walls
  cleanly split by outward side so Auto cutaway lowers camera-facing walls cleanly.
- ``Wall_Int_XX__Plinth / __Lower / __Upper``: interior partition walls with exact doorways & windows.
- ``Glass_Openings``: solid thin glazed panes inside real window openings.
- ``OverheadBeams_And_Lintels``: door/window header lintels (hidden in interior cutaway).

Designed generically across all UC buildings and floors (auto-detects units,
floor/slab/ceiling/sill/lintel elevations, columns, walls, stairs, and trim).
Never modifies raw ``building_repair.py`` or ``CHECKPOINT-17`` facade guards.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import re
from typing import Any, Sequence

import manifold3d as m3d
import numpy as np
from PIL import Image
from shapely import set_precision
from shapely.affinity import scale as shapely_scale, translate as shapely_translate
from shapely.errors import GEOSException
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiPolygon,
    Point,
    Polygon,
    box as shapely_box,
)
from shapely.geometry.polygon import orient as shapely_orient
from shapely.ops import nearest_points, polygonize, unary_union
from shapely.prepared import prep
import trimesh


_DEFAULT_ORTHO_SNAP_M = 0.005
_MIN_POLY_AREA = 0.035


@dataclass
class MtlInfo:
    name: str
    map_kd: str | None = None
    kd: tuple[float, float, float] = (0.85, 0.85, 0.82)
    alpha: float = 1.0
    category: str = "structural"


@dataclass
class RawFloorMesh:
    positions: np.ndarray          # (V, 3) float64 in Unity Y-up metres
    faces: np.ndarray              # (F, 3) int64
    face_mats: list[str]
    materials: dict[str, MtlInfo]
    source_frame: str
    floor_y: float
    slab_bottom_y: float
    ceil_y: float
    baseboard_h: float
    sill_y: float
    lintel_y: float
    raised_levels: list[tuple[float, Any]]


@dataclass
class RebuildReport:
    out_dir: Path
    glb_path: Path | None
    obj_path: Path
    manifest: dict[str, Any]
    audit: dict[str, Any]
    passed: bool


# --------------------------------------------------------------------------- OBJ + MTL I/O


def _is_non_floor_metal_key(mkey: str) -> bool:
    """Return True for stair/railing iron/metal textures that must never bleed onto Floor_Slab."""
    low = mkey.lower()
    return "iron_block" in low or "metal_block" in low


def _classify_material_category(name: str, tex_rel: str | None) -> str:
    joined = f"{name} {tex_rel or ''}".lower()
    if "glass" in joined:
        return "glass"
    if "littletiles" in joined:
        return "littletiles_trim"
    if "prismarine_dark" in joined:
        return "baseboard"
    if "concrete_green" in joined:
        return "exterior_accent"
    if "quartz_block_top" in joined:
        return "floor_tile"
    if "quartz_block" in joined or "iron_block" in joined or "metal_block" in joined:
        return "stair_mat"
    return "structural"


def _extract_map_kd_path(raw_val: str) -> str:
    """Strip OBJ MTL options like ``-s 1 1 1 -o 0 0 0 path/to/tex.png``."""
    tokens = raw_val.strip().split()
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in ("-o", "-s", "-t") and i + 3 < len(tokens):
            i += 4
        elif t in ("-mm",) and i + 2 < len(tokens):
            i += 3
        elif t in ("-clamp", "-imfchan", "-type", "-bm", "-texres") and i + 1 < len(tokens):
            i += 2
        else:
            return " ".join(tokens[i:]).strip()
    return tokens[-1] if tokens else raw_val.strip()


def parse_mtl_file(mtl_path: Path | None) -> dict[str, MtlInfo]:
    mats: dict[str, MtlInfo] = {}
    if mtl_path is None or not mtl_path.is_file():
        return mats
    cur: MtlInfo | None = None
    for line in mtl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("newmtl "):
            mname = s.split(None, 1)[1].strip()
            cur = MtlInfo(name=mname)
            mats[mname] = cur
        elif cur is not None:
            if s.startswith("map_Kd "):
                cur.map_kd = _extract_map_kd_path(s.split(None, 1)[1])
            elif s.startswith("Kd "):
                parts = s.split()
                if len(parts) >= 4:
                    try:
                        cur.kd = (float(parts[1]), float(parts[2]), float(parts[3]))
                    except ValueError:
                        pass
            elif s.startswith("d "):
                parts = s.split()
                if len(parts) >= 2:
                    try:
                        cur.alpha = float(parts[1])
                    except ValueError:
                        pass
    for m in mats.values():
        m.category = _classify_material_category(m.name, m.map_kd)
    return mats


def load_raw_floor_obj(
    obj_path: Path,
    mtl_path: Path | None = None,
) -> RawFloorMesh:
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    fmats: list[str] = []
    cur_mat = "default"
    discovered_mtl: str | None = None

    with obj_path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.startswith("v "):
                p = line.split()
                if len(p) >= 4:
                    verts.append((float(p[1]), float(p[2]), float(p[3])))
            elif line.startswith("mtllib ") and discovered_mtl is None:
                discovered_mtl = line.split(None, 1)[1].strip()
            elif line.startswith("usemtl "):
                cur_mat = line.split(None, 1)[1].strip()
            elif line.startswith("f "):
                idx = [int(tok.split("/")[0]) - 1 for tok in line.split()[1:]]
                for k in range(1, len(idx) - 1):
                    if idx[0] != idx[k] and idx[k] != idx[k + 1] and idx[0] != idx[k + 1]:
                        faces.append((idx[0], idx[k], idx[k + 1]))
                        fmats.append(cur_mat)

    pos = np.asarray(verts, dtype=np.float64)
    fa = np.asarray(faces, dtype=np.int64)
    if mtl_path is None:
        base_stem = obj_path.name[:-len(".fixed.obj")] if obj_path.name.lower().endswith(".fixed.obj") else obj_path.stem
        mtl_cands: list[Path] = []
        if discovered_mtl:
            mtl_cands.append(obj_path.parent / discovered_mtl)
        mtl_cands.append(obj_path.parent / f"{base_stem}.mtl")
        mtl_cands.append(obj_path.parent / f"{obj_path.stem}.mtl")
        for cand in mtl_cands:
            if cand.is_file():
                mtl_path = cand
                break
        if mtl_path is None:
            sib_mtls = sorted(
                obj_path.parent.glob("*.mtl"),
                key=lambda p: (
                    0 if p.stem.lower() == base_stem.lower() else 1,
                    0 if p.stem.lower().startswith(base_stem.lower()) else 1,
                    0 if not p.stem.endswith("1") else 1,
                    p.name,
                ),
            )
            if sib_mtls:
                mtl_path = sib_mtls[0]
    materials = parse_mtl_file(mtl_path)
    for m in set(fmats):
        if m not in materials:
            materials[m] = MtlInfo(name=m, category=_classify_material_category(m, None))

    # Detect inches Z-up (CKPT-17), Engine v2 metres Z-up, vs metres Y-up (Unity export)
    span = pos.max(axis=0) - pos.min(axis=0)
    if span[2] < span[1] * 0.45 and np.abs(pos).max() > 800.0 and max(span[0], span[1]) > 200.0:
        # CKPT-17 inches Z-up -> Unity metres Y-up: (-X*0.0254, Z*0.0254, Y*0.0254)
        INCH_TO_M = 0.0254
        pos_m = np.column_stack([-pos[:, 0] * INCH_TO_M, pos[:, 2] * INCH_TO_M, pos[:, 1] * INCH_TO_M])
        fa = fa[:, [0, 2, 1]]  # maintain outward winding across single axis negation
        source_frame = "ckpt17_inches_zup"
    elif span[2] < span[1] * 0.45 and span[2] < span[0] * 0.45:
        # Engine v2 Blender Z-up metres -> Y-up metres: (X, Z, -Y), det=+1 preserves winding
        pos_m = np.column_stack([pos[:, 0], pos[:, 2], -pos[:, 1]])
        source_frame = "engine_v2_metres_zup"
    else:
        pos_m = pos
        source_frame = "unity_metres_yup"

    # Compute normals and areas to auto-detect architectural elevation planes
    p0, p1, p2 = pos_m[fa[:, 0]], pos_m[fa[:, 1]], pos_m[fa[:, 2]]
    cr = np.cross(p1 - p0, p2 - p0)
    norms_len = np.linalg.norm(cr, axis=1)
    areas = 0.5 * norms_len
    unit_n = cr / np.maximum(norms_len[:, None], 1e-12)
    yc = pos_m[fa].mean(axis=1)[:, 1]
    y_lo, y_hi = float(pos_m[:, 1].min()), float(pos_m[:, 1].max())
    y_span = max(y_hi - y_lo, 1.0)

    up_mask = unit_n[:, 1] > 0.85
    dn_mask = unit_n[:, 1] < -0.85

    up_hist: dict[float, float] = defaultdict(float)
    for yv, a in zip(np.round(yc[up_mask] / 0.005) * 0.005, areas[up_mask]):
        up_hist[round(float(yv), 3)] += float(a)
    dn_hist: dict[float, float] = defaultdict(float)
    for yv, a in zip(np.round(yc[dn_mask] / 0.005) * 0.005, areas[dn_mask]):
        dn_hist[round(float(yv), 3)] += float(a)

    # Exclude ceiling/roof (>= y_hi - 2.60m, e.g. MAIN 7F roof deck at 73.20m) without letting a deep foundation/basement drop (y_lo) cut off the true main floor.
    floor_cands = [(y, a) for y, a in up_hist.items() if y <= y_hi - 2.60]
    if not floor_cands:
        floor_cands = [(y, a) for y, a in up_hist.items() if y <= y_hi - 1.80]
    if not floor_cands:
        floor_cands = [(y, a) for y, a in up_hist.items() if y <= y_lo + 0.45 * y_span]
    floor_y = max(floor_cands, key=lambda kv: kv[1])[0] if floor_cands else y_lo + 0.5

    bot_cands = [(y, a) for y, a in dn_hist.items() if y <= floor_y - 0.15]
    slab_bottom_y = max(bot_cands, key=lambda kv: kv[1])[0] if bot_cands else floor_y - 0.50

    ceil_cands = [(y, a) for y, a in up_hist.items() if y >= floor_y + 2.40]
    ceil_y = max(ceil_cands, key=lambda kv: kv[1])[0] if ceil_cands else max(y_hi, floor_y + 3.75)

    # Detect genuine raised floor platforms (area >= 2.0 m^2 in [floor_y + 0.05, floor_y + 0.45])
    # Exclude bottom stair treads overlapped by >= 20% of higher stair treads right above them.
    raised_levels: list[tuple[float, Any]] = []
    stair_top_mask = up_mask & np.array([materials[m].category in ("floor_tile", "stair_mat") for m in fmats])
    for y_plat, a_plat in sorted(up_hist.items()):
        if floor_y + 0.05 <= y_plat <= floor_y + 0.45 and a_plat >= 2.0:
            pmask = up_mask & (np.abs(yc - y_plat) < 0.025)
            polys = []
            for f in fa[pmask]:
                poly = Polygon(pos_m[f][:, [0, 2]]).buffer(0)
                if poly.area > 1e-4:
                    polys.append(poly)
            if polys:
                above_mask = stair_top_mask & (yc >= y_plat + 0.15) & (yc <= y_plat + 0.65)
                above_polys = [Polygon(pos_m[f][:, [0, 2]]).buffer(0) for f in fa[above_mask]]
                above_valid = [q for q in above_polys if q.area > 1e-4]
                above_stair_u = unary_union(above_valid) if above_valid else Polygon()
                u = _clean_shapely(unary_union(polys), 0.01)
                big_comps = [
                    p for p in _iter_polygons(u)
                    if p.area >= 2.2
                    and min(p.bounds[2] - p.bounds[0], p.bounds[3] - p.bounds[1]) >= 1.2
                    and (
                        above_stair_u.is_empty
                        or p.intersection(above_stair_u).area / max(p.area, 1e-6) < 0.20
                    )
                ]
                if big_comps:
                    raised_levels.append((y_plat, unary_union(big_comps)))

    # Baseboard height (prismarine_dark top strictly above floor_y, else 0.50m)
    bb_mask = (
        np.array([materials[m].category == "baseboard" for m in fmats])
        & (np.abs(unit_n[:, 1]) < 0.3)
        & (pos_m[fa, 1].max(axis=1) > floor_y + 0.05)
    )
    if bb_mask.any():
        bb_ymax = float(pos_m[fa[bb_mask], 1].max())
        baseboard_h = max(0.25, min(0.75, bb_ymax - floor_y))
    else:
        baseboard_h = 0.50

    # Window sill height from glass
    gl_mask = np.array([materials[m].category == "glass" for m in fmats])
    if gl_mask.any():
        gl_ymin = float(pos_m[fa[gl_mask], 1].min())
        sill_y = max(floor_y + 0.75, min(floor_y + 1.45, gl_ymin))
    else:
        sill_y = floor_y + 1.125

    # Door/window header lintel soffit
    lintel_cands = [(y, a) for y, a in dn_hist.items() if floor_y + 1.85 <= y <= floor_y + 2.55]
    lintel_y = max(lintel_cands, key=lambda kv: kv[1])[0] if lintel_cands else floor_y + 2.125

    return RawFloorMesh(
        positions=pos_m,
        faces=fa,
        face_mats=fmats,
        materials=materials,
        source_frame=source_frame,
        floor_y=floor_y,
        slab_bottom_y=slab_bottom_y,
        ceil_y=ceil_y,
        baseboard_h=baseboard_h,
        sill_y=sill_y,
        lintel_y=lintel_y,
        raised_levels=raised_levels,
    )


# --------------------------------------------------------------------------- Shapely & Manifold helpers


def _safe_unary_union(geoms: Sequence[Any]) -> Any:
    """Robust unary_union with grid-precision fallback on GEOS TopologyException."""
    valid = [g.buffer(0) for g in geoms if g is not None and not g.is_empty]
    if not valid:
        return Polygon()
    try:
        return unary_union(valid)
    except GEOSException:
        snapped = [set_precision(g, 0.001).buffer(0) for g in valid]
        snapped = [g for g in snapped if g is not None and not g.is_empty]
        return unary_union(snapped) if snapped else Polygon()


def _iter_polygons(geom: Any) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area >= 1e-6 else []
    if isinstance(geom, (MultiPolygon, GeometryCollection)):
        out: list[Polygon] = []
        for g in geom.geoms:
            out.extend(_iter_polygons(g))
        return out
    return []


def _fill_small_holes(geom: Any, max_hole_area: float = 0.35) -> Any:
    """Close tiny interior chase/void pinholes inside solid wall or landing polygons."""
    polys: list[Polygon] = []
    for p in _iter_polygons(geom):
        kept_holes = [h for h in p.interiors if Polygon(h).area >= max_hole_area]
        polys.append(Polygon(p.exterior, kept_holes).buffer(0))
    if not polys:
        return Polygon()
    return unary_union(polys).buffer(0)


def _clean_shapely(geom: Any, eps: float = 0.008) -> Any:
    if geom is None or geom.is_empty:
        return Polygon()
    g = geom.buffer(0)
    if eps > 0:
        g = g.buffer(eps, join_style=2).buffer(-eps, join_style=2).buffer(0)
    polys = [p for p in _iter_polygons(g) if p.area >= _MIN_POLY_AREA * 0.5]
    if not polys:
        return Polygon()
    return _safe_unary_union(polys).buffer(0)


def _bridge_narrow_wall_gaps(
    geom: Any,
    min_gap_m: float = 0.0005,
    max_gap_m: float = 0.12,
) -> Any:
    """Seal unintentional <12cm structural wall/column seams while preserving real doorways."""
    cur = geom
    for _ in range(4):
        polys = [p for p in _iter_polygons(cur) if not p.is_empty and p.area >= 1e-4]
        if len(polys) < 2:
            break
        bridges: list[Any] = []
        for i in range(len(polys)):
            pa = polys[i]
            ax0, az0, ax1, az1 = pa.bounds
            for j in range(i + 1, len(polys)):
                pb = polys[j]
                bx0, bz0, bx1, bz1 = pb.bounds
                if (
                    ax1 + max_gap_m < bx0
                    or bx1 + max_gap_m < ax0
                    or az1 + max_gap_m < bz0
                    or bz1 + max_gap_m < az0
                ):
                    continue
                d = float(pa.distance(pb))
                if not (min_gap_m < d < max_gap_m):
                    continue
                pt_a, pt_b = nearest_points(pa, pb)
                half_w = min(0.11, max(0.04, 0.5 * d + 0.035))
                seg = LineString([(float(pt_a.x), float(pt_a.y)), (float(pt_b.x), float(pt_b.y))]).buffer(
                    half_w, cap_style=3, join_style=2
                )
                hull = unary_union([pa, pb]).convex_hull.buffer(0.015, join_style=2)
                cand = seg.intersection(hull)
                if cand.is_empty or cand.area < 1e-5:
                    ov_buf = pa.buffer(0.5 * d + 0.03, join_style=2).intersection(
                        pb.buffer(0.5 * d + 0.03, join_style=2)
                    )
                    cand = ov_buf if not ov_buf.is_empty else seg
                if not cand.is_empty:
                    bridges.append(cand)
        if not bridges:
            break
        cur = _clean_shapely(unary_union(polys + bridges), 0.0)
    return cur


def _regularize_polygon(poly: Polygon, snap_m: float = 0.005) -> Polygon:
    """Snap near-orthogonal coordinates cleanly without losing genuine angled walls."""
    def _ring(coords: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for x, z in coords[:-1]:
            sx = round(float(x) / snap_m) * snap_m
            sz = round(float(z) / snap_m) * snap_m
            if not out or (abs(sx - out[-1][0]) > 1e-5 or abs(sz - out[-1][1]) > 1e-5):
                out.append((sx, sz))
        if len(out) >= 3:
            out.append(out[0])
        return out

    ext = _ring(list(poly.exterior.coords))
    if len(ext) < 4:
        return Polygon()
    holes = []
    for h in poly.interiors:
        hr = _ring(list(h.coords))
        if len(hr) >= 4:
            holes.append(hr)
    p = Polygon(ext, holes).buffer(0)
    if isinstance(p, MultiPolygon):
        p = max(p.geoms, key=lambda g: g.area)
    if not isinstance(p, Polygon) or p.area < _MIN_POLY_AREA:
        return Polygon()
    return p.simplify(0.004, preserve_topology=True)


def _dedup_ring(coords: Sequence[tuple[float, float]], min_dist: float = 2e-3) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for x, z in coords[:-1]:
        fx, fz = float(x), float(z)
        if not pts or math.hypot(fx - pts[-1][0], fz - pts[-1][1]) >= min_dist:
            pts.append((fx, fz))
    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < min_dist:
        pts.pop()
    # Prune collinear ring vertices so cap triangulation never emits zero-area triangles
    changed = True
    while changed and len(pts) >= 4:
        changed = False
        keep_pts: list[tuple[float, float]] = []
        n = len(pts)
        for i in range(n):
            a = pts[(i - 1) % n]
            b = pts[i]
            c = pts[(i + 1) % n]
            ab_len = math.hypot(b[0] - a[0], b[1] - a[1])
            bc_len = math.hypot(c[0] - b[0], c[1] - b[1])
            cross = abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]))
            if cross <= 1e-6 * max(ab_len * bc_len, 1e-9):
                changed = True
                continue
            keep_pts.append(b)
        if len(keep_pts) >= 3:
            pts = keep_pts
        else:
            break
    return pts


def _extrude_polygon_earcut_yup(poly: Polygon, y_min: float, y_max: float) -> trimesh.Trimesh | None:
    if y_max - y_min <= 1e-4 or poly.is_empty or poly.area < 1e-4:
        return None
    poly = poly.simplify(0.004, preserve_topology=True)
    if poly.is_empty or poly.area < 1e-4:
        return None
    op = shapely_orient(poly, 1.0)
    ext = _dedup_ring(list(op.exterior.coords))
    if len(ext) < 3:
        return None
    holes = []
    for h in op.interiors:
        if Polygon(h).area >= 1e-4:
            hr = _dedup_ring(list(h.coords))
            if len(hr) >= 3:
                holes.append(hr)
    clean_p = Polygon(ext, holes).buffer(0)
    if isinstance(clean_p, MultiPolygon):
        parts = [_extrude_polygon_earcut_yup(g, y_min, y_max) for g in clean_p.geoms]
        valid = [p for p in parts if p is not None]
        return trimesh.util.concatenate(valid) if valid else None
    if not isinstance(clean_p, Polygon) or clean_p.is_empty:
        return None
    tm_z = trimesh.creation.extrude_polygon(clean_p, float(y_max - y_min), engine="earcut")
    vp = tm_z.vertices
    verts_yup = np.column_stack([vp[:, 0], vp[:, 2] + float(y_min), vp[:, 1]])
    faces_yup = tm_z.faces[:, [0, 2, 1]]
    tm = trimesh.Trimesh(vertices=verts_yup, faces=faces_yup, process=False)
    if tm.volume < 0:
        tm.faces = tm.faces[:, [0, 2, 1]]
    return tm


def _polygon_to_manifold(poly: Polygon, y_min: float, y_max: float) -> m3d.Manifold | None:
    if y_max - y_min <= 1e-4 or poly.is_empty or poly.area < 1e-4:
        return None
    poly_s = poly.simplify(0.012, preserve_topology=True)
    if isinstance(poly_s, Polygon) and not poly_s.is_empty and poly_s.area >= 0.99 * poly.area:
        poly = poly_s
    else:
        poly = poly.simplify(0.004, preserve_topology=True)
    if poly.is_empty or poly.area < 1e-4:
        return None

    def _extrude_op(src_poly: Polygon, cs_tol: float = 0.004) -> m3d.Manifold | None:
        op = shapely_orient(src_poly, 1.0)
        ext_pts = _dedup_ring(list(op.exterior.coords), min_dist=0.008)
        if len(ext_pts) < 3:
            return None
        rings = [np.asarray(ext_pts, dtype=np.float64)]
        for hole in op.interiors:
            if Polygon(hole).area >= 1e-4:
                h_pts = _dedup_ring(list(hole.coords), min_dist=0.008)
                if len(h_pts) >= 3:
                    rings.append(np.asarray(h_pts, dtype=np.float64))
        cs = m3d.CrossSection(rings).simplify(cs_tol)
        if cs.is_empty():
            return None
        m_out = m3d.Manifold.extrude(cs, float(y_max - y_min))
        if m_out.is_empty() or m_out.num_tri() == 0:
            return None
        return m_out

    def _extrude_geom_cand(cand_geom: Any, cs_tol: float = 0.004) -> m3d.Manifold | None:
        parts = []
        for pg in _iter_polygons(cand_geom):
            mp = _extrude_op(pg, cs_tol=cs_tol)
            if mp is not None:
                parts.append(mp)
        if not parts:
            return None
        return m3d.Manifold.batch_boolean(parts, m3d.OpType.Add) if len(parts) > 1 else parts[0]

    man = _extrude_op(poly)
    if man is None:
        return None
    cur_alt = _trimesh_min_altitude_mm(_raw_manifold_to_trimesh(man))
    if cur_alt < 1.0:
        op_open = _clean_shapely(poly.buffer(-0.015, join_style=2).buffer(0.015, join_style=2), 0.006)
        op_open2 = _clean_shapely(poly.buffer(-0.025, join_style=2).buffer(0.025, join_style=2), 0.008)
        op_close = _clean_shapely(poly.buffer(0.015, join_style=2).buffer(-0.015, join_style=2), 0.006)
        best_man, best_alt = man, cur_alt
        cands_with_tol: list[tuple[Any, float]] = [
            (poly, 0.008),
            (poly, 0.015),
            (poly, 0.025),
            (poly.simplify(0.02, preserve_topology=True), 0.008),
            (poly.simplify(0.04, preserve_topology=True), 0.008),
            (poly.simplify(0.06, preserve_topology=True), 0.012),
            (set_precision(poly, 0.01), 0.008),
            (set_precision(poly, 0.02), 0.012),
            (set_precision(poly, 0.005), 0.008),
            (op_open.simplify(0.015, preserve_topology=True) if not op_open.is_empty else Polygon(), 0.008),
            (op_open2.simplify(0.02, preserve_topology=True) if not op_open2.is_empty else Polygon(), 0.012),
            (op_close.simplify(0.015, preserve_topology=True) if not op_close.is_empty else Polygon(), 0.008),
        ]
        for op_cand, cs_tol in cands_with_tol:
            if not op_cand.is_empty and 0.88 * poly.area <= op_cand.area <= 1.08 * poly.area:
                man2 = _extrude_geom_cand(op_cand, cs_tol=cs_tol)
                if man2 is not None:
                    alt2 = _trimesh_min_altitude_mm(_raw_manifold_to_trimesh(man2))
                    if alt2 > best_alt:
                        best_man, best_alt = man2, alt2
                    if best_alt >= 1.0:
                        break
        man = best_man
    # Rotate from Manifold Z-up (x, z_2d, y_ext) to Unity Y-up (x, y_ext + y_min, z_2d).
    # Note: 3D axis swap (x, y, z) -> (x, z, y) reverses handedness; manifold_to_trimesh handles orientation cleanly.
    return man.translate((0.0, 0.0, float(y_min)))


def geom_to_manifold(geom: Any, y_min: float, y_max: float) -> m3d.Manifold | None:
    parts: list[m3d.Manifold] = []
    for p in _iter_polygons(geom):
        m = _polygon_to_manifold(p, y_min, y_max)
        if m is not None:
            parts.append(m)
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return m3d.Manifold.batch_boolean(parts, m3d.OpType.Add)


def _raw_manifold_to_trimesh(man: m3d.Manifold) -> trimesh.Trimesh:
    mesh = man.to_mesh()
    vp = np.asarray(mesh.vert_properties, dtype=np.float64)[:, :3]
    fa = np.asarray(mesh.tri_verts, dtype=np.int64)
    # Map (x, z_2d, y_height) -> (x, y_height, z_2d) and flip winding to restore +volume
    verts_yup = np.column_stack([vp[:, 0], vp[:, 2], vp[:, 1]])
    faces_yup = fa[:, [0, 2, 1]]
    tm = trimesh.Trimesh(vertices=verts_yup, faces=faces_yup, process=False)
    if len(tm.faces) > 0 and tm.volume < 0:
        tm.faces = tm.faces[:, [0, 2, 1]]
    return tm


def manifold_to_trimesh(man: m3d.Manifold, max_simplify_tol: float = 0.08) -> trimesh.Trimesh:
    """Convert Z-up Manifold (where Z = height, Y = Z_world) to Unity Y-up Trimesh with positive volume and no sub-mm slivers."""
    tm = _raw_manifold_to_trimesh(man)
    cur_alt = _trimesh_min_altitude_mm(tm) if len(tm.faces) > 0 else 1e9
    if len(tm.faces) > 0 and cur_alt < 1.0:
        min_vol = 0.95 * max(float(tm.volume), 1e-6)
        best_tm, best_alt = tm, cur_alt
        for tol in (0.002, 0.004, 0.008, 0.015, 0.025, 0.05, 0.08):
            if tol > max_simplify_tol and best_alt >= 0.65:
                break
            man_s = man.simplify(tol)
            if man_s.is_empty() or man_s.num_tri() == 0:
                continue
            tm_s = _raw_manifold_to_trimesh(man_s)
            if tm_s.is_watertight and float(tm_s.volume) >= min_vol:
                alt_s = _trimesh_min_altitude_mm(tm_s)
                if alt_s > best_alt:
                    best_tm, best_alt = tm_s, alt_s
                if alt_s >= 1.0:
                    return tm_s
        return best_tm
    return tm


def _clean_trimesh_slivers(tm: trimesh.Trimesh, max_simplify_tol: float = 0.12) -> trimesh.Trimesh:
    """Collapse sub-mm boolean/concatenation slivers in an already-watertight Trimesh via Manifold simplify."""
    cur_alt = _trimesh_min_altitude_mm(tm)
    if len(tm.faces) == 0 or cur_alt >= 1.0:
        return tm
    best_tm, best_alt = tm, cur_alt
    try:
        center = tm.vertices.mean(axis=0)
        local_v = np.ascontiguousarray(tm.vertices - center, dtype=np.float32)
        mgl = m3d.Mesh(
            vert_properties=local_v,
            tri_verts=np.ascontiguousarray(tm.faces, dtype=np.uint32),
        )
        mgl.merge()
        man = m3d.Manifold(mgl)
        min_vol = 0.92 * max(float(tm.volume), 1e-6)
        for tol in (0.002, 0.005, 0.01, 0.02, 0.04, 0.06, 0.08, 0.10, 0.12):
            if tol > max_simplify_tol and best_alt >= 0.65:
                break
            man_s = man.simplify(tol)
            if man_s.is_empty() or man_s.num_tri() == 0:
                continue
            m2 = man_s.to_mesh()
            tm_s = trimesh.Trimesh(
                vertices=np.asarray(m2.vert_properties, dtype=np.float64)[:, :3] + center,
                faces=np.asarray(m2.tri_verts, dtype=np.int64),
                process=False,
            )
            if len(tm_s.faces) > 0 and tm_s.volume < 0:
                tm_s.faces = tm_s.faces[:, [0, 2, 1]]
            if tm_s.is_watertight and float(tm_s.volume) >= min_vol:
                alt_s = _trimesh_min_altitude_mm(tm_s)
                if alt_s > best_alt:
                    best_tm, best_alt = tm_s, alt_s
                if alt_s >= 1.0:
                    return tm_s
    except Exception:
        pass
    return best_tm


def _extrude_vertical_slab_to_manifold(
    poly_2d: Polygon,
    t0: float,
    t1: float,
    axis: str,
) -> m3d.Manifold | None:
    """Extrude a 2D elevation profile (Z,Y along X or X,Y along Z) into a watertight Manifold in Z-up space."""
    if t1 - t0 < 0.05 or poly_2d.is_empty or poly_2d.area < 0.04:
        return None
    poly_s = poly_2d.simplify(0.015, preserve_topology=True)
    if poly_s.is_empty or poly_s.area < 0.04:
        return None
    op = shapely_orient(poly_s, 1.0)
    ext = _dedup_ring(list(op.exterior.coords))
    if len(ext) < 3:
        return None
    rings = [np.asarray(ext, dtype=np.float64)]
    for h in op.interiors:
        if Polygon(h).area >= 0.04:
            hp = _dedup_ring(list(h.coords))
            if len(hp) >= 3:
                rings.append(np.asarray(hp, dtype=np.float64))
    cs = m3d.CrossSection(rings).simplify(0.012)
    if cs.is_empty():
        return None
    man = m3d.Manifold.extrude(cs, float(t1 - t0))
    if man.is_empty() or man.num_tri() == 0:
        return None
    if axis == "x":
        m_xform = np.array([[0.0, 0.0, 1.0, float(t0)], [1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]], dtype=np.float64)
    else:
        m_xform = np.array([[1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, float(t0)], [0.0, 1.0, 0.0, 0.0]], dtype=np.float64)
    return man.transform(m_xform)


def _trimesh_min_altitude_mm(tm: trimesh.Trimesh) -> float:
    if len(tm.faces) == 0:
        return 0.0
    p = tm.vertices[tm.faces]
    el = np.stack([
        np.linalg.norm(p[:, 1] - p[:, 0], axis=1),
        np.linalg.norm(p[:, 2] - p[:, 1], axis=1),
        np.linalg.norm(p[:, 0] - p[:, 2], axis=1),
    ], axis=1)
    ar = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    return float((2.0 * ar / np.maximum(el.max(axis=1), 1e-9)).min() * 1000.0)


def _canon_raw_mat_key(mname: str, minfo: MtlInfo) -> str:
    tex_base = Path(minfo.map_kd).name if minfo.map_kd else ""
    if minfo.category == "glass":
        return "glass"
    if tex_base:
        return "tex_" + re.sub(r"[^a-zA-Z0-9_]+", "_", Path(tex_base).stem).strip("_")
    return f"mat_raw_{re.sub(r'[^a-zA-Z0-9_]+', '_', mname).strip('_')}"


def _split_manifold_at_y(
    man: m3d.Manifold,
    y_split: float,
    offsets: Sequence[float] = (0.0, 0.013, 0.032, -0.017, 0.051),
) -> tuple[m3d.Manifold | None, m3d.Manifold | None]:
    """Split Z-up Manifold cleanly across ``y_split`` without producing sub-mm sliver triangles."""
    best: tuple[m3d.Manifold | None, m3d.Manifold | None] = (None, None)
    for dy in offsets:
        yp = float(y_split + dy)
        m_hi, m_lo = man.split_by_plane((0.0, 0.0, 1.0), yp)
        ok = True
        lo_res: m3d.Manifold | None = None
        hi_res: m3d.Manifold | None = None
        for is_hi, mm in ((False, m_lo), (True, m_hi)):
            if mm.is_empty() or mm.num_tri() == 0:
                continue
            tm_chk = manifold_to_trimesh(mm)
            if tm_chk.volume <= 1e-4 or (tm_chk.vertices[:, 1].max() - tm_chk.vertices[:, 1].min()) < 0.04:
                continue
            if _trimesh_min_altitude_mm(tm_chk) < 1.0:
                ok = False
                break
            if is_hi:
                hi_res = mm
            else:
                lo_res = mm
        if ok and (lo_res is not None or hi_res is not None):
            return lo_res, hi_res
        best = (lo_res or best[0], hi_res or best[1])
    return best


def _extract_slanted_stair_parapets(
    raw: RawFloorMesh,
    comp_poly: Polygon,
    S_base: Any,
    y_stair_split: float,
    emitted_slabs: set[tuple[str, float, float, str]] | None = None,
    lower_support_xz: Any = None,
) -> tuple[trimesh.Trimesh | None, trimesh.Trimesh | None, list[Polygon]]:
    """Reconstruct true slanted railings/handrails (separated by material) and slanted concrete spines."""
    pos, fa, mats, fmats = raw.positions, raw.faces, raw.materials, raw.face_mats
    p0, p1, p2 = pos[fa[:, 0]], pos[fa[:, 1]], pos[fa[:, 2]]
    cr = np.cross(p1 - p0, p2 - p0)
    lens = np.linalg.norm(cr, axis=1)
    unit_n = cr / np.maximum(lens[:, None], 1e-12)
    fc = pos[fa].mean(axis=1)

    parapet_roi = comp_poly.buffer(0.55, join_style=2)
    rx0, rz0, rx1, rz1 = parapet_roi.bounds
    cx0, cz0, cx1, cz1 = comp_poly.bounds
    keep_p = np.array([mats[m].category not in ("glass", "littletiles_trim") for m in fmats])
    roi_mask = (
        keep_p
        & (fc[:, 0] >= rx0)
        & (fc[:, 0] <= rx1)
        & (fc[:, 2] >= rz0)
        & (fc[:, 2] <= rz1)
        & (fc[:, 1] >= raw.slab_bottom_y)
    )
    if not roi_mask.any():
        return None, None, []

    if emitted_slabs is None:
        emitted_slabs = set()

    # Precompute vertical & top/slanted categories per face
    face_rail_grp: list[str | None] = [None] * len(fmats)
    face_mkey: list[str] = [""] * len(fmats)
    grp_to_mkey: dict[str, str] = {}
    grp_top_mkeys: dict[str, list[str]] = defaultdict(list)

    for fi in np.where(roi_mask)[0]:
        mi = mats[fmats[fi]]
        mk = _canon_raw_mat_key(fmats[fi], mi)
        face_mkey[fi] = mk
        tex_low = (mi.map_kd or fmats[fi]).lower()
        rg: str | None = None
        if mi.category == "exterior_accent":
            rg = "concrete_green"
        elif "iron_block" in tex_low:
            rg = "iron_block"
        elif "-15574983" in tex_low:
            rg = "quartz_15574983"
        if rg is not None:
            face_rail_grp[fi] = rg
            if rg == "quartz_15574983":
                if "quartz_block_side" in tex_low:
                    grp_to_mkey[rg] = mk
                else:
                    grp_to_mkey.setdefault(rg, mk)
                    grp_top_mkeys[rg].append(mk)
            else:
                grp_to_mkey.setdefault(rg, mk)

    lo_tms: list[trimesh.Trimesh] = []
    hi_tms: list[trimesh.Trimesh] = []
    lo_forced: list[str | None] = []
    hi_forced: list[str | None] = []
    spine_footprints: list[Polygon] = []

    y_bb_cut = raw.floor_y + raw.baseboard_h

    def _emit_slab_piece(
        op: Polygon,
        a: float,
        b: float,
        axis: str,
        forced_key: str | None,
    ) -> None:
        ms = _extrude_vertical_slab_to_manifold(op, a, b, axis)
        if ms is None:
            return
        _, m_hi = _split_manifold_at_y(ms, y_stair_split)
        m_lo: m3d.Manifold | None = None
        if lower_support_xz is not None and not lower_support_xz.is_empty:
            ou0, _, ou1, _ = op.bounds
            slab_xz = shapely_box(a, ou0, b, ou1) if axis == "x" else shapely_box(ou0, a, ou1, b)
            sup_xz = slab_xz.intersection(lower_support_xz)
            u_boxes: list[Polygon] = []
            for gp in _iter_polygons(sup_xz):
                su0, su1 = (gp.bounds[1], gp.bounds[3]) if axis == "x" else (gp.bounds[0], gp.bounds[2])
                if su1 - su0 >= 0.25:
                    u_boxes.append(shapely_box(su0, raw.slab_bottom_y - 0.5, su1, y_stair_split + 0.5))
            if u_boxes:
                op_lo = _clean_shapely(op.intersection(unary_union(u_boxes)), 0.004)
                lo_parts = [
                    gp for gp in _iter_polygons(op_lo)
                    if gp.area >= 0.04 and (gp.bounds[2] - gp.bounds[0]) >= 0.35
                ]
                if lo_parts:
                    ms_lo_parts = [
                        mm for gp in lo_parts
                        if (mm := _extrude_vertical_slab_to_manifold(gp, a, b, axis)) is not None
                    ]
                    if ms_lo_parts:
                        ms_lo = (
                            m3d.Manifold.batch_boolean(ms_lo_parts, m3d.OpType.Add)
                            if len(ms_lo_parts) > 1
                            else ms_lo_parts[0]
                        )
                        m_lo, _ = _split_manifold_at_y(ms_lo, y_stair_split)
        else:
            m_lo, _ = _split_manifold_at_y(ms, y_stair_split)
        for is_lo, dest_tms, dest_fk, mm in ((True, lo_tms, lo_forced, m_lo), (False, hi_tms, hi_forced, m_hi)):
            if mm is None or mm.is_empty() or mm.num_tri() == 0:
                continue
            tm_s = manifold_to_trimesh(mm)
            if (
                tm_s.is_watertight
                and tm_s.volume > 1e-4
                and (tm_s.vertices[:, 1].max() - tm_s.vertices[:, 1].min()) >= 0.04
                and _trimesh_min_altitude_mm(tm_s) >= 1.0
            ):
                if is_lo and forced_key is None:
                    tm_s = _slice_trimesh_at_y(tm_s, y_bb_cut)
                dest_tms.append(tm_s)
                dest_fk.extend([forced_key] * len(tm_s.faces))

    # --- Pre-identify Slanted Structural Concrete Spine Spans so occluded railings never extrude INTO a wall ---
    is_struct_spine = np.array([mats[m].category in ("structural", "baseboard") for m in fmats])
    slant_conc_mask = (
        roi_mask
        & np.array([mats[m].category == "structural" for m in fmats])
        & (unit_n[:, 1] > 0.15)
        & (unit_n[:, 1] < 0.96)
    )
    slant_polys_xz = [Polygon(pos[f][:, [0, 2]]).buffer(0) for f in fa[slant_conc_mask]]
    slant_env_xz = _clean_shapely(unary_union([p for p in slant_polys_xz if p.area > 0.01]), 0.005)
    spine_candidates: list[tuple[str, float, float, Any]] = []
    spine_span_keys: set[tuple[str, float, float]] = set()

    if not slant_env_xz.is_empty and slant_env_xz.area >= 0.20:
        for axis, ax_i, u_i, v_i in (("x", 0, 2, 1), ("z", 2, 0, 1)):
            neg_d_sp: dict[float, list[Polygon]] = defaultdict(list)
            pos_d_sp: dict[float, list[Polygon]] = defaultdict(list)
            for idx in np.where(roi_mask & is_struct_spine & (np.abs(unit_n[:, ax_i]) > 0.85))[0]:
                kr = round(round(float(fc[idx, ax_i]) / 0.01) * 0.01, 3)
                poly = Polygon(pos[fa[idx]][:, [u_i, v_i]]).buffer(0)
                if poly.area > 1e-4:
                    (pos_d_sp if unit_n[idx, ax_i] > 0.0 else neg_d_sp)[kr].append(poly)

            neg_u_sp = {k: _clean_shapely(unary_union(v), 0.005) for k, v in neg_d_sp.items()}
            pos_u_sp = {k: _clean_shapely(unary_union(v), 0.005) for k, v in pos_d_sp.items()}
            sp_pairs = []
            for a in neg_u_sp:
                for b in pos_u_sp:
                    th = b - a
                    if 0.18 <= th <= 0.32:
                        sp_pairs.append((round(th, 3), a, b))
            sp_pairs.sort(key=lambda it: (abs(it[0] - 0.25), it[1]))

            used_a: set[float] = set()
            used_b: set[float] = set()
            for th, a, b in sp_pairs:
                if a in used_a or b in used_b:
                    continue
                pa, pb = neg_u_sp[a], pos_u_sp[b]
                ov_check = pa.intersection(pb)
                if ov_check.is_empty or ov_check.area < 0.50:
                    continue
                pu0, _, pu1, _ = ov_check.bounds
                slab_xz = shapely_box(a, pu0, b, pu1) if axis == "x" else shapely_box(pu0, a, pu1, b)
                if not parapet_roi.intersects(slab_xz) or slab_xz.intersection(slant_env_xz).area < 0.15:
                    continue
                used_a.add(a)
                used_b.add(b)
                spine_span_keys.add((axis, round(a, 2), round(b, 2)))
                comb = _clean_shapely(unary_union([pa, pb]).intersection(shapely_box(pu0, raw.floor_y, pu1, raw.ceil_y + 2.0)), 0.005)
                comb = _fill_small_holes(comb, 0.35)
                spine_candidates.append((axis, a, b, comb))

    # --- Phase A: Dedicated Railing / Handrail Materials (NEVER mixed with concrete walls!) ---
    for axis, ax_i, u_i, v_i in (("x", 0, 2, 1), ("z", 2, 0, 1)):
        # Build unioned 2D (U, Y) profiles per (rail_group, sign, plane_1cm)
        rg_faces: dict[str, tuple[dict[float, list[Polygon]], dict[float, list[Polygon]]]] = defaultdict(
            lambda: (defaultdict(list), defaultdict(list))
        )
        rg_caps_pts: dict[str, list[np.ndarray]] = defaultdict(list)

        ax_idxs = np.where(roi_mask & (np.abs(unit_n[:, ax_i]) > 0.85))[0]
        for idx in ax_idxs:
            rg = face_rail_grp[idx]
            if rg is None:
                continue
            kr = round(round(float(fc[idx, ax_i]) / 0.01) * 0.01, 3)
            poly = Polygon(pos[fa[idx]][:, [u_i, v_i]]).buffer(0)
            if poly.area > 1e-4:
                neg_d, pos_d = rg_faces[rg]
                (pos_d if unit_n[idx, ax_i] > 0.0 else neg_d)[kr].append(poly)

        cap_idxs = np.where(roi_mask & (unit_n[:, 1] > 0.15))[0]
        for idx in cap_idxs:
            rg = face_rail_grp[idx]
            if rg is not None:
                rg_caps_pts[rg].append(pos[fa[idx]])

        # Precompute combined 2D iron silhouette per slab key so balustrade subtracts iron cleanly (0 overlap)
        slab_profiles: list[tuple[str, float, float, Any]] = []  # (rg, a, b, 2d_poly)
        iron_slabs_by_span: dict[tuple[float, float], list[Any]] = defaultdict(list)

        # Emit iron_block first, then quartz_15574983, then concrete_green
        for rg in sorted(rg_faces.keys(), key=lambda k: (0 if k == "iron_block" else 1, k)):
            neg_d, pos_d = rg_faces[rg]
            neg_u = {k: _clean_shapely(unary_union(v), 0.005) for k, v in neg_d.items()}
            pos_u = {k: _clean_shapely(unary_union(v), 0.005) for k, v in pos_d.items()}

            matched_neg: set[float] = set()
            matched_pos: set[float] = set()
            cands: list[tuple[float, float, float, Any]] = []

            # 1. Exact opposing pairs of the SAME railing material within single-slab thickness [0.14 .. 0.32 m]
            pairs: list[tuple[float, float, float]] = []
            for a in neg_u:
                for b in pos_u:
                    th = b - a
                    if 0.14 <= th <= 0.32:
                        pairs.append((round(th, 3), a, b))
            pairs.sort(key=lambda it: (abs(it[0] - 0.25), it[1]))
            for th, a, b in pairs:
                if a in matched_neg or b in matched_pos:
                    continue
                pa, pb = neg_u[a], pos_u[b]
                # Require real overlap in (U, Y) span (envelope or buffered intersection)
                if not pa.buffer(0.05, join_style=2).intersects(pb):
                    continue
                # Union preserves outer crisp silhouette even when inner staircase faces are partially covered!
                comb = _clean_shapely(unary_union([pa, pb]), 0.005)
                if comb.area >= 0.08:
                    matched_neg.add(a)
                    matched_pos.add(b)
                    cands.append((a, b, th, comb))

            # 2. Occluded-back railings (outer face exposed against backing concrete wall, inner face hidden)
            caps_all = np.vstack(rg_caps_pts[rg]) if rg_caps_pts.get(rg) else np.zeros((0, 3), dtype=np.float64)
            for sign, umap, matched in ((-1, neg_u, matched_neg), (1, pos_u, matched_pos)):
                for plane_a, pa in sorted(umap.items()):
                    if plane_a in matched or pa.area < 0.08:
                        continue
                    pu0, py0, pu1, py1 = pa.bounds
                    # Measure thickness from upward railing cap triangles touching plane_a
                    th_est = 0.25
                    if len(caps_all) > 0:
                        in_u = (caps_all[:, u_i] >= pu0 - 0.15) & (caps_all[:, u_i] <= pu1 + 0.15)
                        near_a = np.abs(caps_all[:, ax_i] - plane_a) <= 0.29
                        in_y = (caps_all[:, 1] >= py0 - 0.15) & (caps_all[:, 1] <= py1 + 0.15)
                        sub = caps_all[in_u & near_a & in_y, ax_i]
                        if len(sub) >= 3:
                            span_th = float(sub.max() - sub.min())
                            if 0.18 <= span_th <= 0.30:
                                th_est = round(span_th, 2)
                    a = round(plane_a, 3) if sign < 0 else round(plane_a - th_est, 3)
                    b = round(plane_a + th_est, 3) if sign < 0 else round(plane_a, 3)
                    # Never let a small inner railing patch extrude into a structural concrete spine/wall
                    if (axis, round(a, 2), round(b, 2)) in spine_span_keys:
                        continue
                    cands.append((a, b, th_est, pa))

            cu0, cu1 = (cz0, cz1) if axis == "x" else (cx0, cx1)
            u_clip_box = shapely_box(cu0 - 0.15, raw.slab_bottom_y, cu1 + 0.15, raw.ceil_y + 0.05)

            for a, b, _th, comb in cands:
                comb = _clean_shapely(comb.intersection(u_clip_box), 0.004)
                if comb.is_empty:
                    continue
                # Check if iron_block or quartz sits on same [a, b] and avoid concrete overlap / ceiling belly soffits
                if rg == "iron_block":
                    iron_slabs_by_span[(round(a, 2), round(b, 2))].append(comb)
                elif rg == "quartz_15574983":
                    ov_iron = iron_slabs_by_span.get((round(a, 2), round(b, 2)))
                    if ov_iron:
                        comb = _clean_shapely(comb.difference(unary_union(ov_iron).buffer(0.002, join_style=2)), 0.004)
                        band_pieces: list[Any] = []
                        for iron_p in ov_iron:
                            for iron_u in _iter_polygons(iron_p):
                                if iron_u.area < 0.40:
                                    continue
                                min_band_y = (
                                    raw.floor_y - 0.25
                                    if iron_u.bounds[1] >= raw.floor_y
                                    else max(raw.slab_bottom_y, iron_u.bounds[1] - 0.85)
                                )
                                swept = unary_union(
                                    [shapely_translate(iron_u, yoff=-dy) for dy in (0.0, 0.22, 0.44, 0.66, 0.88, 1.10, 1.32)]
                                ).buffer(0.03, join_style=2)
                                iu0, _, iu1, iy1 = iron_u.bounds
                                band_pieces.append(
                                    swept.intersection(
                                        shapely_box(iu0 - 0.05, min_band_y, iu1 + 0.05, iy1 + 0.03)
                                    )
                                )
                        comb = _clean_shapely(comb.intersection(unary_union(band_pieces)), 0.004) if band_pieces else Polygon()
                    else:
                        kept_raw_q: list[Any] = []
                        for qp in _iter_polygons(comb):
                            _, qy0, _, qy1 = qp.bounds
                            if qy1 >= raw.ceil_y - 0.08 and qy0 >= raw.floor_y + 0.50 and (qy1 - qy0) > 1.50:
                                continue
                            kept_raw_q.append(qp)
                        comb = _clean_shapely(unary_union(kept_raw_q), 0.004) if kept_raw_q else Polygon()

                    # Unified sanitization for ALL quartz_15574983 parapets: strip ceiling soffit hangs & cap per-column height <= 1.38m
                    if not comb.is_empty:
                        sanitized_q: list[Any] = []
                        for qp in _iter_polygons(comb):
                            qu0, qy0, qu1, qy1 = qp.bounds
                            cols: list[tuple[float, float, float, float, Any]] = []
                            u_cur = qu0
                            ceil_touch_span = 0.0
                            while u_cur < qu1 - 1e-4:
                                u_nxt = min(qu1, u_cur + 0.25)
                                c_slice = _clean_shapely(qp.intersection(shapely_box(u_cur, qy0 - 0.05, u_nxt, qy1 + 0.05)), 0.002)
                                for cp in _iter_polygons(c_slice):
                                    cu_a, cy0, cu_b, cy1 = cp.bounds
                                    if cy1 >= raw.ceil_y - 0.08 and cy0 >= raw.floor_y + 0.50:
                                        ceil_touch_span += (cu_b - cu_a)
                                    cols.append((cu_a, cy0, cu_b, cy1, cp))
                                u_cur = u_nxt
                            strip_kept: list[Any] = []
                            for cu_a, cy0, cu_b, cy1, cp in cols:
                                if ceil_touch_span >= 1.00 and cy1 >= raw.ceil_y - 0.08 and cy0 >= raw.floor_y + 0.50:
                                    if cy0 >= raw.ceil_y - 1.60:
                                        continue
                                    cp = _clean_shapely(cp.intersection(shapely_box(cu_a, cy0, cu_b, raw.ceil_y - 0.12)), 0.002)
                                    if cp.is_empty:
                                        continue
                                    cu_a, cy0, cu_b, cy1 = cp.bounds
                                if (cy1 - cy0) > 1.38:
                                    y_clip_lo = cy0 if cy1 >= raw.ceil_y - 0.12 else max(cy0, cy1 - 1.35)
                                    y_clip_hi = min(cy1, cy0 + 1.35) if cy1 >= raw.ceil_y - 0.12 else cy1
                                    cp = _clean_shapely(cp.intersection(shapely_box(cu_a, y_clip_lo, cu_b, y_clip_hi)), 0.002)
                                if not cp.is_empty and cp.area >= 0.004:
                                    strip_kept.append(cp)
                            if strip_kept:
                                sanitized_q.extend(_iter_polygons(_clean_shapely(unary_union(strip_kept), 0.004)))
                        comb = _clean_shapely(unary_union(sanitized_q), 0.004) if sanitized_q else Polygon()
                if not comb.is_empty:
                    slab_profiles.append((rg, a, b, comb))

        for rg, a, b, prof in slab_profiles:
            mkey = grp_to_mkey.get(rg)
            if not mkey or prof.is_empty:
                continue
            dedup_key = (axis, round(a, 2), round(b, 2), rg)
            if dedup_key in emitted_slabs:
                continue
            emitted_items: list[Polygon] = []
            for op in _iter_polygons(prof):
                if op.area < 0.08 or op.buffer(-0.04, join_style=2).is_empty:
                    continue
                ou0, oy0, ou1, oy1 = op.bounds
                if (ou1 - ou0) < 0.45:
                    continue
                if (oy1 - oy0) <= 0.26 and (ou1 - ou0) >= 1.5 and rg == "concrete_green":
                    continue
                slab_xz = shapely_box(a, ou0, b, ou1) if axis == "x" else shapely_box(ou0, a, ou1, b)
                if not parapet_roi.intersects(slab_xz):
                    continue
                emitted_items.append(op)
            if emitted_items:
                emitted_slabs.add(dedup_key)
                for op in emitted_items:
                    ou0, _, ou1, _ = op.bounds
                    rbox = (
                        shapely_box(a - 0.02, ou0 - 0.02, b + 0.02, ou1 + 0.02)
                        if axis == "x"
                        else shapely_box(ou0 - 0.02, a - 0.02, ou1 + 0.02, b + 0.02)
                    )
                    if not rbox.is_empty:
                        spine_footprints.append(rbox)
                    _emit_slab_piece(op, a, b, axis, mkey)

    # --- Phase B: Emit Pre-Identified Slanted Structural Concrete Spines ---
    for axis, a, b, comb in spine_candidates:
        dedup_key = (axis, round(a, 2), round(b, 2), "spine")
        if dedup_key in emitted_slabs:
            continue
        emitted_slabs.add(dedup_key)
        for op in _iter_polygons(comb):
            if op.area < 0.25 or op.buffer(-0.05, join_style=2).is_empty:
                continue
            ou0, _, ou1, _ = op.bounds
            sbox = shapely_box(a - 0.05, ou0 - 0.05, b + 0.05, ou1 + 0.05) if axis == "x" else shapely_box(ou0 - 0.05, a - 0.05, ou1 + 0.05, b + 0.05)
            if not sbox.is_empty:
                spine_footprints.append(sbox)
            _emit_slab_piece(op, a, b, axis, None)

    comb_lo = trimesh.util.concatenate(lo_tms) if len(lo_tms) > 1 else (lo_tms[0] if lo_tms else None)
    if comb_lo is not None:
        comb_lo.metadata["forced_face_keys"] = lo_forced
    comb_hi = trimesh.util.concatenate(hi_tms) if len(hi_tms) > 1 else (hi_tms[0] if hi_tms else None)
    if comb_hi is not None:
        comb_hi.metadata["forced_face_keys"] = hi_forced
    return comb_lo, comb_hi, spine_footprints


def _build_exterior_side_wedges(S_base: Any, floor_fp: Any) -> dict[str, Polygon]:
    """Build the 4 Voronoi exterior directional wedges (W, E, N, S) around building center."""
    outer_src = floor_fp if not floor_fp.is_empty else S_base
    if isinstance(outer_src, MultiPolygon):
        outer_src = max(outer_src.geoms, key=lambda g: g.area)
    bx0, bz0, bx1, bz1 = (S_base if not S_base.is_empty else outer_src).bounds
    cx, cz = 0.5 * (bx0 + bx1), 0.5 * (bz0 + bz1)
    M = max(max(bx1 - bx0, 1.0), max(bz1 - bz0, 1.0)) * 2.0 + 10.0
    return {
        "W": Polygon([(bx0 - M, bz0 - M), (bx0 - M, bz1 + M), (cx, cz)]),
        "E": Polygon([(bx1 + M, bz0 - M), (cx, cz), (bx1 + M, bz1 + M)]),
        "N": Polygon([(bx0 - M, bz1 + M), (bx1 + M, bz1 + M), (cx, cz)]),
        "S": Polygon([(bx0 - M, bz0 - M), (cx, cz), (bx1 + M, bz0 - M)]),
    }


def _extract_exterior_facade_meshes(
    raw: RawFloorMesh,
    S_base: Any,
    floor_fp: Any,
) -> list[tuple[str, str, trimesh.Trimesh]]:
    """Reconstruct watertight exterior architectural facades, louvers, and window grilles (littletiles_trim)."""
    pos, fa, mats, fmats = raw.positions, raw.faces, raw.materials, raw.face_mats
    lt_mask = np.array([mats[m].category == "littletiles_trim" for m in fmats])
    if not lt_mask.any():
        return []

    lt_fa = fa[lt_mask]
    lt_tm = trimesh.Trimesh(vertices=pos, faces=lt_fa, process=False)
    side_wedges = _build_exterior_side_wedges(S_base, floor_fp)
    wall_env = _clean_shapely(unary_union([floor_fp, S_base]), 0.01).buffer(0.25, join_style=2)

    def _keep_facade_poly(poly: Polygon) -> bool:
        bx0, bz0, bx1, bz1 = poly.bounds
        if poly.area > 4.0 and min(bx1 - bx0, bz1 - bz0) > 1.2:
            return False
        if not wall_env.is_empty:
            if poly.intersection(wall_env).area / max(poly.area, 1e-6) < 0.70:
                return False
        return True

    canopy_meshes = _extract_exterior_canopy_meshes(
        raw, lt_tm, pos, lt_fa, S_base, floor_fp, side_wedges, wall_env, _keep_facade_poly
    )

    # Try progressive Y/XZ snap levels so complex stacked LittleTiles louvers stay watertight with min_alt >= 1.0 mm
    for min_y_gap, snap_m in ((0.03, 0.01), (0.045, 0.02), (0.06, 0.03)):
        raw_ys = sorted({round(round(float(y) / snap_m) * snap_m, 3) for y in pos[lt_fa].reshape(-1, 3)[:, 1]})
        y_lvls: list[float] = []
        for y in raw_ys:
            if not y_lvls or (y - y_lvls[-1]) >= min_y_gap:
                y_lvls.append(y)
        if len(y_lvls) < 2:
            continue

        parts_by_side: dict[str, list[m3d.Manifold]] = defaultdict(list)
        for j in range(len(y_lvls) - 1):
            y0, y1 = y_lvls[j], y_lvls[j + 1]
            if y1 - y0 < 0.02:
                continue
            ym = 0.5 * (y0 + y1)
            segs = trimesh.intersections.mesh_plane(lt_tm, [0.0, 1.0, 0.0], [0.0, ym, 0.0])
            if len(segs) == 0:
                continue

            lines: list[LineString] = []
            for s in segs:
                a = (round(round(float(s[0, 0]) / snap_m) * snap_m, 3), round(round(float(s[0, 2]) / snap_m) * snap_m, 3))
                b = (round(round(float(s[1, 0]) / snap_m) * snap_m, 3), round(round(float(s[1, 2]) / snap_m) * snap_m, 3))
                if a != b:
                    lines.append(LineString([a, b]))
            if not lines:
                continue

            noded = unary_union(lines)
            polys = [p for p in polygonize(noded) if p.area >= 0.002]
            poly_u = unary_union(polys).buffer(0.02, join_style=2) if polys else Polygon()
            rem = noded.difference(poly_u) if not poly_u.is_empty else noded

            band_geoms = list(polys)
            if not rem.is_empty and rem.length >= 0.08:
                blades = rem.buffer(0.025, cap_style=2, join_style=2)
                for bp in _iter_polygons(blades):
                    if bp.area >= 0.002:
                        band_geoms.append(bp)
            if not band_geoms:
                continue

            u_band = _clean_shapely(unary_union(band_geoms), 0.003)
            for p in _iter_polygons(u_band):
                if p.area < 0.003:
                    continue
                p_s = _regularize_polygon(p, snap_m).simplify(snap_m, preserve_topology=True)
                if p_s.is_empty or p_s.area < 0.003 or p_s.buffer(-0.008, join_style=2).is_empty:
                    continue
                if not _keep_facade_poly(p_s):
                    continue
                # Assign to side wedge(s)
                c_pt = p_s.centroid
                assigned = False
                for side, wedge in side_wedges.items():
                    if wedge.covers(c_pt):
                        m = geom_to_manifold(p_s, y0, y1)
                        if m is not None:
                            parts_by_side[side].append(m)
                        assigned = True
                        break
                if not assigned:
                    m = geom_to_manifold(p_s, y0, y1)
                    if m is not None:
                        parts_by_side["N" if c_pt.y >= 0 else "S"].append(m)

        if not parts_by_side:
            return canopy_meshes

        results: list[tuple[str, str, trimesh.Trimesh]] = []
        all_ok = True
        for side in sorted(parts_by_side.keys()):
            plist = parts_by_side[side]
            # Fuse parts cleanly, filtering any boolean combination that degrades min altitude < 1.0 mm
            fused = plist[0]
            for pm in plist[1:]:
                cand = fused + pm
                tm_chk = manifold_to_trimesh(cand)
                if _trimesh_min_altitude_mm(tm_chk) >= 1.0:
                    fused = cand
                else:
                    # Keep slight 0.001 m safety or snap check at coarser pass
                    all_ok = False
                    break
            if not all_ok:
                break
            tm_side = manifold_to_trimesh(fused)
            if tm_side.is_watertight and tm_side.volume > 1e-4 and _trimesh_min_altitude_mm(tm_side) >= 1.0:
                results.append((f"Facade_Ext_{side}", f"facade_ext_{side}", tm_side))
            else:
                all_ok = False
                break
        if all_ok and results:
            return results + canopy_meshes

    # Fallback: concatenate per-band non-merged watertight prisms if boolean fusion created sub-mm steps
    raw_ys = sorted({round(round(float(y) / 0.02) * 0.02, 3) for y in pos[lt_fa].reshape(-1, 3)[:, 1]})
    y_lvls = []
    for y in raw_ys:
        if not y_lvls or (y - y_lvls[-1]) >= 0.04:
            y_lvls.append(y)
    tms_by_side: dict[str, list[trimesh.Trimesh]] = defaultdict(list)
    for j in range(len(y_lvls) - 1):
        y0, y1 = y_lvls[j], y_lvls[j + 1]
        if y1 - y0 < 0.03:
            continue
        segs = trimesh.intersections.mesh_plane(lt_tm, [0.0, 1.0, 0.0], [0.0, 0.5 * (y0 + y1), 0.0])
        if len(segs) == 0:
            continue
        lines = [
            LineString([(round(float(s[0, 0]), 2), round(float(s[0, 2]), 2)), (round(float(s[1, 0]), 2), round(float(s[1, 2]), 2))])
            for s in segs
            if (round(float(s[0, 0]), 2), round(float(s[0, 2]), 2)) != (round(float(s[1, 0]), 2), round(float(s[1, 2]), 2))
        ]
        if not lines:
            continue
        noded = unary_union(lines)
        polys = [p for p in polygonize(noded) if p.area >= 0.003]
        poly_u = unary_union(polys).buffer(0.02, join_style=2) if polys else Polygon()
        rem = noded.difference(poly_u) if not poly_u.is_empty else noded
        geoms = list(polys) + ([bp for bp in _iter_polygons(rem.buffer(0.025, cap_style=2, join_style=2)) if bp.area >= 0.003] if not rem.is_empty else [])
        u_band = _clean_shapely(unary_union(geoms), 0.004)
        for p in _iter_polygons(u_band):
            p_s = _regularize_polygon(p, 0.015).simplify(0.015, preserve_topology=True)
            if p_s.is_empty or p_s.area < 0.003 or p_s.buffer(-0.008, join_style=2).is_empty:
                continue
            if not _keep_facade_poly(p_s):
                continue
            m = geom_to_manifold(p_s, y0 + 0.0005, y1 - 0.0005)
            if m is None:
                continue
            tm_p = manifold_to_trimesh(m)
            if not tm_p.is_watertight or tm_p.volume <= 1e-4 or _trimesh_min_altitude_mm(tm_p) < 1.0:
                continue
            c_pt = p_s.centroid
            side_hit = next((sd for sd, wd in side_wedges.items() if wd.covers(c_pt)), "N")
            tms_by_side[side_hit].append(tm_p)

    return [
        (f"Facade_Ext_{sd}", f"facade_ext_{sd}", trimesh.util.concatenate(tl) if len(tl) > 1 else tl[0])
        for sd, tl in sorted(tms_by_side.items())
        if tl
    ] + canopy_meshes


def _extract_exterior_canopy_meshes(
    raw: RawFloorMesh,
    lt_tm: trimesh.Trimesh,
    pos: np.ndarray,
    lt_fa: np.ndarray,
    S_base: Any,
    floor_fp: Any,
    side_wedges: dict[str, Polygon],
    wall_env: Any,
    keep_facade_poly: Any,
) -> list[tuple[str, str, trimesh.Trimesh]]:
    """Reconstruct attached exterior LittleTiles canopies/veranda overhangs without leaking interior roofs."""
    snap_m = 0.02
    raw_ys = sorted({round(round(float(y) / snap_m) * snap_m, 3) for y in pos[lt_fa].reshape(-1, 3)[:, 1]})
    y_lvls: list[float] = []
    for y in raw_ys:
        if not y_lvls or (y - y_lvls[-1]) >= 0.05:
            y_lvls.append(y)
    if len(y_lvls) < 2:
        return []

    floor_raw = _clean_shapely(floor_fp, 0.01) if not floor_fp.is_empty else Polygon()
    floor_buf = floor_raw.buffer(0.25, join_style=2) if not floor_raw.is_empty else Polygon()
    min_canopy_y = raw.slab_bottom_y - 0.05
    low_deck_cutoff_y = raw.floor_y + 0.55
    canopy_cands: list[tuple[float, float, Polygon, bool]] = []

    for j in range(len(y_lvls) - 1):
        y0, y1 = y_lvls[j], y_lvls[j + 1]
        if y0 < min_canopy_y or (y1 - y0) < 0.03:
            continue
        is_low_deck = y1 <= low_deck_cutoff_y
        if not is_low_deck and y0 < raw.floor_y + 0.80:
            continue
        segs = trimesh.intersections.mesh_plane(lt_tm, [0.0, 1.0, 0.0], [0.0, 0.5 * (y0 + y1), 0.0])
        if len(segs) == 0:
            continue
        lines = [
            LineString([
                (round(round(float(s[0, 0]) / snap_m) * snap_m, 3), round(round(float(s[0, 2]) / snap_m) * snap_m, 3)),
                (round(round(float(s[1, 0]) / snap_m) * snap_m, 3), round(round(float(s[1, 2]) / snap_m) * snap_m, 3)),
            ])
            for s in segs
            if (round(round(float(s[0, 0]) / snap_m) * snap_m, 3), round(round(float(s[0, 2]) / snap_m) * snap_m, 3))
            != (round(round(float(s[1, 0]) / snap_m) * snap_m, 3), round(round(float(s[1, 2]) / snap_m) * snap_m, 3))
        ]
        if not lines:
            continue
        noded = unary_union(lines)
        polys = [p for p in polygonize(noded) if p.area >= 0.02]
        poly_u = unary_union(polys).buffer(0.02, join_style=2) if polys else Polygon()
        rem = noded.difference(poly_u) if not poly_u.is_empty else noded
        geoms = list(polys) + (
            [bp for bp in _iter_polygons(rem.buffer(0.025, cap_style=2, join_style=2)) if bp.area >= 0.02]
            if not rem.is_empty
            else []
        )
        u_band = _clean_shapely(unary_union(geoms), 0.006)
        for p in _iter_polygons(u_band):
            p_s = _regularize_polygon(p, snap_m).simplify(snap_m, preserve_topology=True)
            if is_low_deck and not floor_raw.is_empty:
                p_s = _clean_shapely(p_s.difference(floor_raw.buffer(0.01, join_style=2)), 0.004)
            for p_part in _iter_polygons(p_s):
                if p_part.is_empty or p_part.area > 350.0:
                    continue
                if is_low_deck:
                    if p_part.area < 0.50 or p_part.buffer(-0.20, join_style=2).is_empty:
                        continue
                else:
                    if p_part.area < 0.08 or p_part.buffer(-0.015, join_style=2).is_empty:
                        continue
                if keep_facade_poly(p_part):
                    continue
                if not floor_buf.is_empty and not is_low_deck:
                    ext_ratio = p_part.difference(floor_buf).area / max(p_part.area, 1e-6)
                    if ext_ratio < 0.20:
                        continue
                canopy_cands.append((y0, y1, p_part, is_low_deck))

    if not canopy_cands:
        return []

    comp_union = _clean_shapely(unary_union([p for _, _, p, _ in canopy_cands]).buffer(0.15, join_style=2), 0.01)
    anchor_env = wall_env.buffer(0.35, join_style=2) if not wall_env.is_empty else Polygon()
    attached_comps = [
        cp for cp in _iter_polygons(comp_union)
        if anchor_env.is_empty or cp.intersects(anchor_env)
    ]
    if not attached_comps:
        return []
    attached_u = unary_union(attached_comps)

    deck_by_side: dict[str, list[m3d.Manifold]] = defaultdict(list)
    canopy_by_side: dict[str, list[m3d.Manifold]] = defaultdict(list)
    for y0, y1, p_s, is_low_deck in canopy_cands:
        if not attached_u.intersects(p_s):
            continue
        m = geom_to_manifold(p_s, y0 + 0.0005, y1 - 0.0005)
        if m is None:
            continue
        tm_p = manifold_to_trimesh(m)
        if not tm_p.is_watertight or tm_p.volume <= 1e-4 or _trimesh_min_altitude_mm(tm_p) < 1.0:
            continue
        c_pt = p_s.centroid
        side_hit = next((sd for sd, wd in side_wedges.items() if wd.covers(c_pt)), "N" if c_pt.y >= 0 else "S")
        if is_low_deck:
            deck_by_side[side_hit].append(m)
        else:
            canopy_by_side[side_hit].append(m)

    out_meshes: list[tuple[str, str, trimesh.Trimesh]] = []
    for sd, ml in sorted(canopy_by_side.items()):
        if ml:
            out_meshes.extend(_fuse_manifold_list(f"Facade_Canopy_{sd}", f"facade_canopy_{sd}", ml))
    for sd, ml in sorted(deck_by_side.items()):
        if ml:
            out_meshes.extend(_fuse_manifold_list(f"Facade_Deck_{sd}", f"facade_deck_{sd}", ml))
    return out_meshes


def _slice_trimesh_at_y(tm: trimesh.Trimesh, y_cut: float) -> trimesh.Trimesh:
    """Split every straddling triangle horizontally at ``y_cut`` while keeping 100% watertightness."""
    verts = tm.vertices
    y_vals = verts[:, 1]
    if float(y_vals.min()) >= y_cut - 1e-5 or float(y_vals.max()) <= y_cut + 1e-5:
        return tm

    new_verts = list(verts)
    edge_cache: dict[tuple[int, int], int] = {}

    def _interp(ia: int, ib: int) -> int:
        key = (ia, ib) if ia < ib else (ib, ia)
        cached = edge_cache.get(key)
        if cached is not None:
            return cached
        pa, pb = verts[ia], verts[ib]
        t = (y_cut - pa[1]) / (pb[1] - pa[1])
        pt = pa + t * (pb - pa)
        pt[1] = y_cut
        vid = len(new_verts)
        new_verts.append(pt)
        edge_cache[key] = vid
        return vid

    new_faces: list[tuple[int, int, int]] = []
    eps = 1e-6
    for a, b, c in tm.faces:
        ya, yb, yc_v = float(y_vals[a] - y_cut), float(y_vals[b] - y_cut), float(y_vals[c] - y_cut)
        above = [abs(ya) > eps and ya > 0, abs(yb) > eps and yb > 0, abs(yc_v) > eps and yc_v > 0]
        below = [abs(ya) > eps and ya < 0, abs(yb) > eps and yb < 0, abs(yc_v) > eps and yc_v < 0]
        if not (any(above) and any(below)):
            new_faces.append((int(a), int(b), int(c)))
            continue
        # Rotate cyclic order so vertices[0] is on the lone side (or on y_cut)
        idx = [int(a), int(b), int(c)]
        dy = [ya, yb, yc_v]
        # Find lone non-zero vertex (either 1 above and 1/2 below, or 1 below and 2 above)
        n_ab = sum(above)
        n_bl = sum(below)
        if n_ab == 1 and n_bl == 1:
            # One vertex is ON y_cut! Rotate so that on-plane vertex is first
            k0 = next(k for k in range(3) if not above[k] and not below[k])
            v0, v1, v2 = idx[k0], idx[(k0 + 1) % 3], idx[(k0 + 2) % 3]
            pm = _interp(v1, v2)
            new_faces.append((v0, v1, pm))
            new_faces.append((v0, pm, v2))
        else:
            # 1 vertex on one side, 2 on the other -> split into 1 tri + 1 quad (2 tris)
            lone_flag = (n_ab == 1)
            k0 = next(k for k in range(3) if above[k] == lone_flag)
            v0, v1, v2 = idx[k0], idx[(k0 + 1) % 3], idx[(k0 + 2) % 3]
            p01 = _interp(v0, v1)
            p02 = _interp(v0, v2)
            new_faces.append((v0, p01, p02))
            new_faces.append((p01, v1, v2))
            new_faces.append((p01, v2, p02))

    return trimesh.Trimesh(
        vertices=np.asarray(new_verts, dtype=np.float64),
        faces=np.asarray(new_faces, dtype=np.int64),
        process=False,
    )


# --------------------------------------------------------------------------- 2D Slice Extraction


def _extract_solid_slice(
    struct_tm: trimesh.Trimesh,
    y_plane: float,
    any_cap: Any,
    max_room_area: float = 24.0,
    caps_above_y: Any | None = None,
) -> Any:
    """Slice ``struct_tm`` at ``y_plane``, polygonize, and filter empty air vs solid structure.

    When raw SketchUp/Minecraft meshes have missing vertical seams (open polyline loops at
    ``y_plane``), ``caps_above_y`` guides recovery of genuine narrow walls/columns (<= 2.6m wide)
    only where supported by vertical slice segments at ``y_plane``, leaving doorways and windows open.
    """
    segs = trimesh.intersections.mesh_plane(struct_tm, [0.0, 1.0, 0.0], [0.0, y_plane, 0.0])
    if len(segs) == 0:
        return Polygon()
    lines: list[LineString] = []
    for s in segs:
        p0 = (round(float(s[0, 0]), 3), round(float(s[0, 2]), 3))
        p1 = (round(float(s[1, 0]), 3), round(float(s[1, 2]), 3))
        if p0 != p1:
            lines.append(LineString([p0, p1]))
    if not lines:
        return Polygon()

    noded = unary_union(lines)
    polys = [p for p in polygonize(noded) if p.area >= _MIN_POLY_AREA]
    solids: list[Polygon] = []
    for p in polys:
        # Reject wide empty rooms (interior width > 2.7m), but keep long continuous narrow perimeter wall loops.
        if p.area > max_room_area and p.buffer(-1.35, join_style=2).area >= 1.5:
            continue
        rov = p.intersection(any_cap).area / max(p.area, 1e-9)
        if rov > 0.45:
            rp = _regularize_polygon(p)
            if not rp.is_empty:
                solids.append(rp)
    base_solid = _clean_shapely(unary_union(solids), 0.005) if solids else Polygon()

    if caps_above_y is not None and not caps_above_y.is_empty:
        # Exclude wide horizontal slabs (> 2.6m wide) so ceilings/parking decks never become walls
        wide_core = caps_above_y.buffer(-1.30, join_style=2)
        narrow_caps = (
            caps_above_y.difference(wide_core.buffer(1.40, join_style=2))
            if not wide_core.is_empty
            else caps_above_y
        )
        missing_caps = _clean_shapely(
            narrow_caps.difference(base_solid.buffer(0.02, join_style=2)), 0.008
        )
        if not missing_caps.is_empty:
            cap_lines: list[Any] = []
            for cp in _iter_polygons(missing_caps):
                cap_lines.append(cp.exterior)
                cap_lines.extend(list(cp.interiors))
            noded_combo = unary_union(lines + cap_lines)
            seg_buf = noded.buffer(0.08, join_style=2)
            fresh_noded = noded.difference(base_solid.buffer(0.06, join_style=2)) if not base_solid.is_empty else noded
            fresh_buf = fresh_noded.buffer(0.08, join_style=2) if not fresh_noded.is_empty else Polygon()
            recovered: list[Polygon] = []
            for p in polygonize(noded_combo):
                if p.area < 0.015 or (p.area > max_room_area and p.buffer(-1.35, join_style=2).area >= 1.5):
                    continue
                if p.intersection(missing_caps).area / max(p.area, 1e-9) < 0.70:
                    continue
                perim = max(p.boundary.length, 1e-9)
                has_total_support = p.boundary.intersection(seg_buf).length / perim >= 0.42
                has_fresh_walls = (not fresh_buf.is_empty) and (p.boundary.intersection(fresh_buf).length / perim >= 0.30)
                if has_total_support and has_fresh_walls:
                    rp = _regularize_polygon(p)
                    if not rp.is_empty:
                        recovered.append(rp)
            if recovered:
                base_solid = _clean_shapely(_safe_unary_union([base_solid] + recovered), 0.005)
    return base_solid


def _detect_open_doorway_pockets_at_y(
    wall_tm: trimesh.Trimesh,
    y_chk: float,
    caps_hi: Any,
    base_no_cap: Any,
) -> Any:
    """Return XZ pockets under lintels that are open doorways (fresh_ratio < 0.15) at y_chk."""
    if caps_hi is None or caps_hi.is_empty:
        return Polygon()
    segs_r = trimesh.intersections.mesh_plane(wall_tm, [0.0, 1.0, 0.0], [0.0, y_chk, 0.0])
    if len(segs_r) == 0:
        return Polygon()
    lines_r = [
        LineString([
            (round(float(s[0, 0]), 3), round(float(s[0, 2]), 3)),
            (round(float(s[1, 0]), 3), round(float(s[1, 2]), 3)),
        ])
        for s in segs_r
        if (round(float(s[0, 0]), 3), round(float(s[0, 2]), 3))
        != (round(float(s[1, 0]), 3), round(float(s[1, 2]), 3))
    ]
    if not lines_r:
        return Polygon()
    noded_r = unary_union(lines_r)
    wide_c = caps_hi.buffer(-1.30, join_style=2)
    narrow_c = caps_hi.difference(wide_c.buffer(1.40, join_style=2)) if not wide_c.is_empty else caps_hi
    miss_c = _clean_shapely(narrow_c.difference(base_no_cap.buffer(0.02, join_style=2)), 0.008)
    if miss_c.is_empty:
        return Polygon()
    cap_lr: list[Any] = []
    for g in _iter_polygons(miss_c):
        cap_lr.append(g.exterior)
        cap_lr.extend(list(g.interiors))
    fresh_r_noded = noded_r.difference(base_no_cap.buffer(0.06, join_style=2)) if not base_no_cap.is_empty else noded_r
    fresh_r_buf = fresh_r_noded.buffer(0.08, join_style=2) if not fresh_r_noded.is_empty else Polygon()
    open_pockets: list[Polygon] = []
    for p in polygonize(unary_union(lines_r + cap_lr)):
        if not (0.25 <= p.area <= 2.50):
            continue
        if p.intersection(miss_c).area / max(p.area, 1e-9) < 0.70:
            continue
        fresh_ratio = (
            p.boundary.intersection(fresh_r_buf).length / max(p.boundary.length, 1e-9)
            if not fresh_r_buf.is_empty
            else 0.0
        )
        if fresh_ratio < 0.15:
            open_pockets.append(p)
    return _clean_shapely(unary_union(open_pockets), 0.004) if open_pockets else Polygon()


def _count_non_ortho_edges(poly: Polygon, tol: float = 0.02) -> int:
    coords = list(poly.exterior.coords)
    return sum(
        1
        for k in range(len(coords) - 1)
        if abs(coords[k + 1][0] - coords[k][0]) > tol and abs(coords[k + 1][1] - coords[k][1]) > tol
    )


def _axis_aligned_length_ratio(poly: Polygon, tol: float = 0.02) -> float:
    coords = list(poly.exterior.coords)
    ortho_len = 0.0
    for k in range(len(coords) - 1):
        dx = abs(coords[k + 1][0] - coords[k][0])
        dz = abs(coords[k + 1][1] - coords[k][1])
        if dx <= tol or dz <= tol:
            ortho_len += math.hypot(dx, dz)
    return ortho_len / max(float(poly.exterior.length), 1e-9)


def _is_clean_angled_tread(poly: Polygon, min_edge: float = 0.12) -> bool:
    """Return True only for genuine architectural 3-gon winder triangles or 4-gon parallelograms."""
    if poly.is_empty or len(poly.interiors) > 0 or poly.area < 0.20:
        return False
    pts = list(poly.exterior.coords)[:-1]
    n = len(pts)
    if n == 3:
        for k in range(3):
            dx = pts[(k + 1) % 3][0] - pts[k][0]
            dz = pts[(k + 1) % 3][1] - pts[k][1]
            if math.hypot(dx, dz) < min_edge:
                return False
        return True
    if n == 4:
        vecs = [
            (pts[(k + 1) % 4][0] - pts[k][0], pts[(k + 1) % 4][1] - pts[k][1])
            for k in range(4)
        ]
        lens = [math.hypot(vx, vz) for vx, vz in vecs]
        if any(ln < min_edge for ln in lens):
            return False
        for i, j in ((0, 2), (1, 3)):
            if abs(lens[i] - lens[j]) > 0.04:
                return False
            dot_u = (vecs[i][0] * vecs[j][0] + vecs[i][1] * vecs[j][1]) / (lens[i] * lens[j])
            if dot_u > -0.995:
                return False
        return True
    return False


def _snap_near_ortho_tread_edges(poly: Polygon, max_drift: float = 0.035, check_tol: float = 0.012) -> Polygon:
    """Snap near-axis-aligned stair tread segments (<= max_drift off axis) cleanly to orthogonal."""
    cur = poly
    for _ in range(3):
        cur_no = _count_non_ortho_edges(cur, check_tol)
        if cur_no == 0 or _is_clean_angled_tread(cur):
            break
        pts = list(cur.exterior.coords)[:-1]
        n = len(pts)
        best_cand: Polygon | None = None
        best_no = cur_no
        for k in range(n):
            p0 = pts[k]
            p1 = pts[(k + 1) % n]
            dx = abs(p1[0] - p0[0])
            dz = abs(p1[1] - p0[1])
            snap_candidates: list[tuple[int, float]] = []
            if 0.005 < dx <= max_drift and dz >= 0.12:
                mid_x = round(0.5 * (p0[0] + p1[0]), 4)
                snap_candidates = [(0, p0[0]), (0, p1[0]), (0, mid_x)]
            elif 0.005 < dz <= max_drift and dx >= 0.12:
                mid_z = round(0.5 * (p0[1] + p1[1]), 4)
                snap_candidates = [(1, p0[1]), (1, p1[1]), (1, mid_z)]
            else:
                continue
            for coord_idx, target_val in snap_candidates:
                new_pts = list(pts)
                if coord_idx == 0:
                    new_pts[k] = (target_val, p0[1])
                    new_pts[(k + 1) % n] = (target_val, p1[1])
                else:
                    new_pts[k] = (p0[0], target_val)
                    new_pts[(k + 1) % n] = (p1[0], target_val)
                cand_raw = _clean_shapely(Polygon(new_pts), 0.004)
                cands = _iter_polygons(cand_raw)
                if len(cands) != 1:
                    continue
                cand = cands[0]
                if cand.is_empty or len(cand.interiors) > 0 or cand.area < 0.90 * cur.area:
                    continue
                c_no = _count_non_ortho_edges(cand, check_tol)
                if c_no < best_no:
                    best_cand = cand
                    best_no = c_no
        if best_cand is not None:
            cur = best_cand
        else:
            break
    return cur


def _heal_short_corner_bevels(kp: Polygon, blockers_union: Any, rect_box: Polygon, tol: float = 0.02) -> Polygon:
    """Snap isolated short diagonal corner bevels on orthogonal steps to exact axis-aligned corners."""
    cur = kp
    for _ in range(4):
        if _count_non_ortho_edges(cur, tol) == 0:
            break
        pts = list(cur.exterior.coords)[:-1]
        n = len(pts)
        improved = False
        for k in range(n):
            p0 = pts[k]
            p1 = pts[(k + 1) % n]
            dx = abs(p1[0] - p0[0])
            dz = abs(p1[1] - p0[1])
            if not (tol - 1e-4 <= dx < 0.40 and tol - 1e-4 <= dz < 0.40):
                continue
            cur_no = _count_non_ortho_edges(cur, tol)
            best_cand: Polygon | None = None
            for corner in ((p0[0], p1[1]), (p1[0], p0[1])):
                new_pts = list(pts)
                new_pts.insert((k + 1) % n if (k + 1) % n > 0 else n, corner)
                cand_raw = _clean_shapely(Polygon(new_pts), 0.004)
                cands = _iter_polygons(cand_raw)
                if len(cands) != 1:
                    continue
                cand = _regularize_polygon(cands[0], 0.01)
                if (
                    cand.is_empty
                    or len(cand.interiors) > 0
                    or _count_non_ortho_edges(cand, tol) >= cur_no
                    or not cand.within(rect_box)
                    or not (0.95 * cur.area <= cand.area <= 1.25 * cur.area)
                    or cand.difference(blockers_union).area < 0.98 * cand.area
                ):
                    continue
                if best_cand is None or _count_non_ortho_edges(cand, tol) < _count_non_ortho_edges(best_cand, tol):
                    best_cand = cand
            if best_cand is not None:
                cur = best_cand
                improved = True
                break
        if not improved:
            break
    return cur


def _repair_notched_stair_treads(
    accepted: list[tuple[float, Polygon]],
    excl_low: Any,
    excl_high: Any,
    floor_y: float,
) -> list[tuple[float, Polygon]]:
    """Restore missing rectangular corners & micro-kinks on stair treads damaged by Embree culling."""
    repaired: list[tuple[float, Polygon]] = []
    for yr, kp in sorted(accepted, key=lambda item: -item[0]):
        if _is_clean_angled_tread(kp):
            repaired.append((yr, kp))
            continue

        # Heal Embree V-notches / narrow slits on angled ramp treads back to their clean convex hull when unobstructed
        if _count_non_ortho_edges(kp) > 0:
            hull = kp.convex_hull
            hs = hull.simplify(0.035, preserve_topology=True) if isinstance(hull, Polygon) else None
            use_hs = (
                isinstance(hs, Polygon)
                and not hs.is_empty
                and (len(hs.exterior.coords) - 1) == 3
                and _is_clean_angled_tread(hs)
                and float(hs.area) <= 1.05 * float(hull.area)
            )
            target_hull = hs if use_hs else (hull if isinstance(hull, Polygon) and _is_clean_angled_tread(hull) else None)
            if (
                target_hull is not None
                and 0.80 <= (kp.area / max(float(target_hull.area), 1e-9)) < (1.02 if use_hs else 0.999)
            ):
                excl = excl_high if yr >= floor_y + 1.15 else excl_low
                hull_blockers = unary_union([excl] + [
                    p_hi.buffer(0.004, join_style=2)
                    for y_hi, p_hi in repaired
                    if abs(y_hi - yr) < 0.04 or 0.05 <= (y_hi - yr) <= 1.35
                ])
                hcands = _iter_polygons(_clean_shapely(target_hull.difference(hull_blockers), 0.004))
                if hcands:
                    hcp = max(hcands, key=lambda p: p.intersection(kp).area)
                    if not _is_clean_angled_tread(hcp):
                        hcp_s = hcp.simplify(0.035, preserve_topology=True)
                        if (
                            isinstance(hcp_s, Polygon)
                            and not hcp_s.is_empty
                            and (len(hcp_s.exterior.coords) - 1) == 3
                            and _is_clean_angled_tread(hcp_s)
                            and hcp_s.intersection(hull_blockers).area < 1e-4
                        ):
                            hcp = hcp_s
                    if hcp.intersection(kp).area >= 0.95 * kp.area and _is_clean_angled_tread(hcp):
                        repaired.append((yr, hcp))
                        continue

        # Heal tiny micro-kinks (e.g. 6mm bevels & 2cm wall-edge steps) into clean low-vertex faces
        for simp_tol in (0.015, 0.035):
            kp_s = kp.simplify(simp_tol, preserve_topology=True)
            if (
                isinstance(kp_s, Polygon)
                and not kp_s.is_empty
                and len(kp_s.exterior.coords) < len(kp.exterior.coords)
                and kp_s.area >= 0.97 * kp.area
                and _count_non_ortho_edges(kp_s, tol=0.012) <= _count_non_ortho_edges(kp, tol=0.012)
            ):
                kp = kp_s
                if _is_clean_angled_tread(kp) or _count_non_ortho_edges(kp, tol=0.012) == 0:
                    break

        # Collapse isolated short corner bevel or near-collinear midpoint on 4..6-gon treads regardless of ring start
        if 4 <= len(kp.exterior.coords) - 1 <= 6 and not _is_clean_angled_tread(kp):
            excl = excl_high if yr >= floor_y + 1.15 else excl_low
            blk_u_bev = unary_union([excl] + [
                p_hi.buffer(0.004, join_style=2)
                for y_hi, p_hi in repaired
                if abs(y_hi - yr) < 0.04 or 0.05 <= (y_hi - yr) <= 1.35
            ])
            pts_bev = list(kp.exterior.coords)[:-1]
            n_bev = len(pts_bev)
            healed_bev: Polygon | None = None
            best_sym = float("inf")
            for drop_idx in range(n_bev):
                rem = [pts_bev[j] for j in range(n_bev) if j != drop_idx]
                if len(rem) < 3:
                    continue
                cand_raw = Polygon(rem).buffer(0)
                if not (isinstance(cand_raw, Polygon) and not cand_raw.is_empty and _is_clean_angled_tread(cand_raw)):
                    continue
                if not (0.95 * kp.area <= cand_raw.area <= 1.03 * kp.area):
                    continue
                sym_diff = float(cand_raw.symmetric_difference(kp).area)
                if sym_diff <= 0.04 * kp.area and cand_raw.difference(kp).intersection(blk_u_bev).area < 1e-4:
                    if sym_diff < best_sym:
                        best_sym = sym_diff
                        healed_bev = cand_raw
            if healed_bev is not None:
                repaired.append((yr, healed_bev))
                continue

        if _is_clean_angled_tread(kp):
            repaired.append((yr, kp))
            continue

        minx, minz, maxx, maxz = kp.bounds
        dx, dz = maxx - minx, maxz - minz
        bbox_area = max(dx * dz, 1e-9)
        excl = excl_high if yr >= floor_y + 1.15 else excl_low
        blockers_base = [excl] + [
            p_hi.buffer(0.004, join_style=2)
            for y_hi, p_hi in repaired
            if abs(y_hi - yr) < 0.04 or 0.05 <= (y_hi - yr) <= 1.35
        ]
        if (
            min(dx, dz) <= 1.25
            and kp.area <= 4.5
            and len(kp.exterior.coords) - 1 >= 4
            and _count_non_ortho_edges(kp) > 0
            and _axis_aligned_length_ratio(kp) < 0.40
        ):
            mrr = kp.minimum_rotated_rectangle
            if isinstance(mrr, Polygon) and mrr.area > 0.20:
                blk_u = unary_union(blockers_base)
                spill_area = float(mrr.difference(kp).intersection(blk_u).area)
                if spill_area <= 0.04 * float(mrr.area) and _is_clean_angled_tread(mrr):
                    kp = mrr
                    repaired.append((yr, kp))
                    continue
                cand_m = _clean_shapely(mrr.difference(blk_u), 0.004)
                mcands = _iter_polygons(cand_m)
                if mcands:
                    cp = max(mcands, key=lambda p: p.intersection(kp).area)
                    if (
                        cp.intersection(kp).area >= 0.90 * kp.area
                        and (kp.area / max(float(cp.area), 1e-9)) >= 0.75
                        and _is_clean_angled_tread(cp)
                    ):
                        kp = cp
                        repaired.append((yr, kp))
                        continue
        if (
            min(dx, dz) <= 1.25
            and kp.area <= 4.5
            and len(kp.exterior.coords) - 1 >= 4
            and _count_non_ortho_edges(kp) > 0
            and _axis_aligned_length_ratio(kp) >= 0.45
            and 0.30 <= (kp.area / bbox_area) <= 1.001
        ):
            rect = shapely_box(minx, minz, maxx, maxz)
            blockers_union = unary_union(blockers_base)
            cand = _clean_shapely(rect.difference(blockers_union), 0.004)
            cands = _iter_polygons(cand)
            if cands:
                cp = max(cands, key=lambda p: p.intersection(kp).area)
                if (
                    cp.intersection(kp).area >= 0.95 * kp.area
                    and cp.area <= bbox_area + 1e-3
                    and _count_non_ortho_edges(cp) < _count_non_ortho_edges(kp)
                ):
                    kp_new = _regularize_polygon(cp, 0.01)
                    if not kp_new.is_empty:
                        kp = kp_new
            if _count_non_ortho_edges(kp) > 0:
                kp = _heal_short_corner_bevels(
                    kp,
                    blockers_union,
                    shapely_box(minx - 0.01, minz - 0.01, maxx + 0.01, maxz + 0.01),
                )
            if _count_non_ortho_edges(kp) > 0:
                snapped = _snap_near_ortho_tread_edges(kp)
                if snapped.difference(blockers_union).area >= 0.98 * snapped.area:
                    kp = snapped
        elif (
            min(dx, dz) <= 1.25
            and kp.area <= 4.5
            and len(kp.exterior.coords) - 1 > 4
            and _count_non_ortho_edges(kp) == 0
            and 0.985 <= (kp.area / bbox_area) < 0.9999
        ):
            rect = shapely_box(minx, minz, maxx, maxz)
            blockers_union = unary_union(blockers_base)
            added = rect.difference(kp)
            if not added.is_empty and added.intersection(blockers_union).area <= 0.015 * bbox_area:
                kp = rect
        if min(dx, dz) <= 1.25 and kp.area <= 4.5 and not _is_clean_angled_tread(kp) and _count_non_ortho_edges(kp, tol=0.012) > 0:
            blockers_union = unary_union(blockers_base)
            snapped = _snap_near_ortho_tread_edges(kp)
            if snapped.difference(blockers_union).area >= 0.98 * snapped.area:
                kp = snapped
        repaired.append((yr, kp))

    # Maintain >= 10mm separation between distinct same-elevation 3-gon winder treads so 4mm union closing never bridges tips
    for idx_a in range(len(repaired)):
        ya, pa = repaired[idx_a]
        if not (isinstance(pa, Polygon) and _is_clean_angled_tread(pa) and len(pa.exterior.coords) - 1 == 3):
            continue
        for idx_b in range(len(repaired)):
            if idx_a == idx_b:
                continue
            yb, pb = repaired[idx_b]
            if abs(ya - yb) >= 0.04 or pa.distance(pb) >= 0.010:
                continue
            pts_a = list(pa.exterior.coords)[:-1]
            from shapely.geometry import Point as _ShPt
            v_idx = min(range(3), key=lambda k: pb.distance(_ShPt(pts_a[k])))
            if pb.distance(_ShPt(pts_a[v_idx])) >= 0.010:
                continue
            for dx_s, dz_s in ((0.0, 0.012), (0.0, -0.012), (0.012, 0.0), (-0.012, 0.0)):
                cand_pts = list(pts_a)
                cand_pts[v_idx] = (pts_a[v_idx][0] + dx_s, pts_a[v_idx][1] + dz_s)
                cand = Polygon(cand_pts)
                if (
                    cand.is_valid
                    and _is_clean_angled_tread(cand)
                    and cand.intersection(pa).area >= 0.96 * pa.area
                    and cand.area <= pa.area + 1e-5
                    and cand.distance(pb) >= 0.010
                ):
                    pa = cand
                    repaired[idx_a] = (ya, pa)
                    break
    return repaired


def _extract_floor_and_stairs(
    raw: RawFloorMesh,
    standing_walls_low: Any,
    standing_walls_mid: Any | None = None,
) -> tuple[Any, Any, list[tuple[int, Polygon, list[tuple[float, float, Any]]]]]:
    """Build solid Floor_Slab footprint, underside pit footprint, and per-cluster quantized Stair steps."""
    pos, fa, mats, fmats = raw.positions, raw.faces, raw.materials, raw.face_mats
    p0, p1, p2 = pos[fa[:, 0]], pos[fa[:, 1]], pos[fa[:, 2]]
    cr = np.cross(p1 - p0, p2 - p0)
    lens = np.linalg.norm(cr, axis=1)
    unit_n = cr / np.maximum(lens[:, None], 1e-12)
    yc = pos[fa].mean(axis=1)[:, 1]
    keep = np.array([mats[m].category not in ("littletiles_trim", "glass") for m in fmats])

    # Build top walkable slab separately from underside pit footprint so descending stairwells stay open up to floor_y
    bot_mask = keep & (unit_n[:, 1] < -0.85) & (np.abs(yc - raw.slab_bottom_y) < 0.05)
    top_mask = keep & (unit_n[:, 1] > 0.85) & (np.abs(yc - raw.floor_y) < 0.04)

    bot_polys = [Polygon(pos[f][:, [0, 2]]).buffer(0) for f in fa[bot_mask]]
    bot_fp = _clean_shapely(unary_union([p for p in bot_polys if p.area > 1e-4]), 0.015)

    top_polys = [Polygon(pos[f][:, [0, 2]]).buffer(0) for f in fa[top_mask]]
    top_fp = _clean_shapely(unary_union([p for p in top_polys if p.area > 1e-4]), 0.015)
    floor_seed = unary_union([top_fp, standing_walls_low]) if not top_fp.is_empty else unary_union([bot_fp, standing_walls_low])
    reg_floors = [_regularize_polygon(p, 0.01) for p in _iter_polygons(_clean_shapely(floor_seed, 0.015))]
    floor_fp = _clean_shapely(unary_union([p for p in reg_floors if not p.is_empty]), 0.005)
    support_env = _clean_shapely(unary_union([floor_fp, bot_fp]), 0.015)

    # Height-aware wall exclusion (low walls exclude < floor_y+1.15m; mid walls allow upper landings above storage walls)
    raised_union = unary_union([rp for _, rp in raw.raised_levels]) if raw.raised_levels else Polygon()
    excl_low = unary_union([standing_walls_low.buffer(0.015, join_style=2), raised_union.buffer(0.015, join_style=2)])
    if standing_walls_mid is not None and not standing_walls_mid.is_empty:
        excl_high = standing_walls_mid.buffer(0.015, join_style=2)
    else:
        excl_high = standing_walls_low.buffer(0.015, join_style=2)

    # Isolate real quartz/stair tread surfaces across descending & ascending flights (strip concrete/green walls)
    keep_stair = np.array([mats[m].category in ("floor_tile", "stair_mat") for m in fmats])
    step_mask = (
        keep_stair
        & (unit_n[:, 1] > 0.85)
        & (
            ((yc >= raw.floor_y + 0.08) & (yc <= raw.ceil_y - 0.12))
            | ((yc >= raw.slab_bottom_y + 0.10) & (yc <= raw.floor_y - 0.05))
        )
    )
    treads_by_y: dict[float, list[Polygon]] = defaultdict(list)
    for f, yy in zip(fa[step_mask], yc[step_mask]):
        yr = round(round(float(yy) / 0.05) * 0.05, 3)
        p = Polygon(pos[f][:, [0, 2]]).buffer(0)
        if p.area < 1e-4:
            continue
        excl = excl_high if yr >= raw.floor_y + 1.15 else excl_low
        diff = p.difference(excl)
        for dp in _iter_polygons(diff):
            # Stair treads sit over or adjacent to the slab (avoid distant exterior awnings)
            if dp.area >= 0.04 and (support_env.is_empty or support_env.buffer(1.8).intersects(dp)):
                treads_by_y[yr].append(dp)

    # Strip < 28 cm handrail/baluster curbs cleanly while keeping >= 30 cm stair treads & large landings intact
    max_stair_area = max(60.0, float(support_env.area) * 0.25 if not support_env.is_empty else 60.0)
    tread_levels: list[tuple[float, Any]] = []
    for yr, plist in sorted(treads_by_y.items()):
        u = _clean_shapely(unary_union(plist), 0.01)
        for p in _iter_polygons(u):
            p_open = _clean_shapely(p.buffer(-0.14, join_style=2).buffer(0.14, join_style=2), 0.005)
            for op in _iter_polygons(p_open):
                rp = _regularize_polygon(op, 0.01)
                if not rp.is_empty and 0.30 <= rp.area <= max_stair_area:
                    tread_levels.append((yr, rp))

    if not tread_levels:
        return floor_fp, bot_fp, []

    # Top-down headroom deduplication: higher unobstructed treads/landings beat lower inner-shell shelves within 0.05..1.35 m
    accepted: list[tuple[float, Polygon]] = []
    for yr, rp in sorted(tread_levels, key=lambda item: -item[0]):
        highers = [p_hi.buffer(0.004, join_style=2) for y_hi, p_hi in accepted if 0.05 <= (y_hi - yr) <= 1.35]
        rp_eff = _clean_shapely(rp.difference(unary_union(highers)), 0.005) if highers else rp
        for kp in _iter_polygons(rp_eff):
            if kp.area >= 0.30 and not kp.buffer(-0.10, join_style=2).is_empty:
                accepted.append((yr, kp))

    # Pass 2: Recover horizontal stair treads whose top face had a flipped normal (ny < -0.98)
    # and directly bridge an accepted lower tread (or floor_y) to an accepted higher tread (~0.25m risers).
    flip_mask = (
        keep_stair
        & (unit_n[:, 1] < -0.98)
        & (
            ((yc >= raw.floor_y + 0.08) & (yc <= raw.ceil_y - 0.12))
            | ((yc >= raw.slab_bottom_y + 0.10) & (yc <= raw.floor_y - 0.05))
        )
    )
    if flip_mask.any():
        flips_by_y: dict[float, list[Polygon]] = defaultdict(list)
        for f, yy in zip(fa[flip_mask], yc[flip_mask]):
            yr = round(round(float(yy) / 0.05) * 0.05, 3)
            p = Polygon(pos[f][:, [0, 2]]).buffer(0)
            if p.area < 1e-4:
                continue
            excl = excl_high if yr >= raw.floor_y + 1.15 else excl_low
            diff = p.difference(excl)
            for dp in _iter_polygons(diff):
                if dp.area >= 0.04 and (support_env.is_empty or support_env.buffer(1.8).intersects(dp)):
                    flips_by_y[yr].append(dp)
        flip_levels: list[tuple[float, Polygon]] = []
        for yr, plist in sorted(flips_by_y.items()):
            u = _clean_shapely(unary_union(plist), 0.01)
            for p in _iter_polygons(u):
                p_open = _clean_shapely(p.buffer(-0.14, join_style=2).buffer(0.14, join_style=2), 0.005)
                for op in _iter_polygons(p_open):
                    rp = _regularize_polygon(op, 0.01)
                    if not rp.is_empty and 0.30 <= rp.area <= 12.0:
                        flip_levels.append((yr, rp))
        recovered_flips: list[tuple[float, Polygon]] = []
        for yr, rp in sorted(flip_levels, key=lambda item: -item[0]):
            highers = [
                p_hi.buffer(0.004, join_style=2)
                for y_hi, p_hi in accepted
                if abs(y_hi - yr) < 0.04 or 0.05 <= (y_hi - yr) <= 1.35
            ]
            rp_eff = _clean_shapely(rp.difference(unary_union(highers)), 0.005) if highers else rp
            for kp in _iter_polygons(rp_eff):
                if kp.area >= 0.30 and not kp.buffer(-0.10, join_style=2).is_empty:
                    kp_buf = kp.buffer(0.22, join_style=2)
                    has_low = any(
                        0.15 <= (yr - y_lo) <= 0.35 and kp_buf.intersects(p_lo)
                        for y_lo, p_lo in accepted
                    ) or (0.15 <= (yr - raw.floor_y) <= 0.35 and kp_buf.intersects(floor_fp))
                    has_high = any(
                        0.15 <= (y_hi - yr) <= 0.35 and kp_buf.intersects(p_hi)
                        for y_hi, p_hi in accepted
                    )
                    if has_low and has_high:
                        recovered_flips.append((yr, kp))
        if recovered_flips:
            re_accepted: list[tuple[float, Polygon]] = []
            for yr, rp in sorted(accepted + recovered_flips, key=lambda item: -item[0]):
                highers = [p_hi.buffer(0.004, join_style=2) for y_hi, p_hi in re_accepted if 0.05 <= (y_hi - yr) <= 1.35]
                rp_eff = _clean_shapely(rp.difference(unary_union(highers)), 0.005) if highers else rp
                for kp in _iter_polygons(rp_eff):
                    if kp.area >= 0.30 and not kp.buffer(-0.10, join_style=2).is_empty:
                        re_accepted.append((yr, kp))
            accepted = re_accepted

    if not accepted:
        return floor_fp, bot_fp, []

    accepted = _repair_notched_stair_treads(accepted, excl_low, excl_high, raw.floor_y)

    all_tread_union = _clean_shapely(unary_union([p for _, p in accepted]), 0.35)
    raw_clusters: list[tuple[Polygon, list[tuple[float, float, Any]]]] = []
    all_below_steps: list[Any] = []
    for comp in _iter_polygons(all_tread_union):
        comp_steps = [(yr, p) for yr, p in accepted if comp.intersects(p)]
        distinct_y = sorted({round(yr, 2) for yr, _ in comp_steps})
        if len(distinct_y) >= 2:
            csteps: list[tuple[float, float, Any]] = []
            for yr, p in comp_steps:
                if yr < raw.floor_y - 0.04:
                    all_below_steps.append(p)
                    y0 = raw.slab_bottom_y
                else:
                    y0 = raw.floor_y
                csteps.append((y0, yr, p))
            raw_clusters.append((comp, csteps))

    raw_clusters.sort(key=lambda item: (round(item[0].centroid.x, 1), round(item[0].centroid.y, 1)))
    stair_clusters = [(idx, comp, csteps) for idx, (comp, csteps) in enumerate(raw_clusters, start=1)]

    # Open Floor_Slab across descending stairwell pits and strip razor-thin pit-edge floor slivers
    below_u = Polygon()
    if all_below_steps:
        below_u = unary_union(all_below_steps).buffer(0.025, join_style=2).buffer(-0.02, join_style=2)
        floor_fp = _clean_shapely(floor_fp.difference(below_u), 0.008)
        opened_fp = _clean_shapely(floor_fp.buffer(-0.14, join_style=2).buffer(0.14, join_style=2), 0.005)
        slivers = _clean_shapely(floor_fp.difference(opened_fp), 0.004)
        wall_env = standing_walls_low.buffer(0.03, join_style=2)
        pit_env = below_u.buffer(0.55, join_style=2)
        drop_slivers = [
            sp
            for sp in _iter_polygons(slivers)
            if pit_env.intersects(sp) and sp.difference(wall_env).area > 0.002
        ]
        if drop_slivers:
            floor_fp = _clean_shapely(floor_fp.difference(unary_union(drop_slivers).buffer(0.005, join_style=2)), 0.008)

    # Fill any non-stairwell interior holes in floor_fp where bot_fp proves the underside slab is solid
    if not bot_fp.is_empty and not floor_fp.is_empty:
        fill_holes: list[Polygon] = []
        for fp_p in _iter_polygons(floor_fp):
            for h in fp_p.interiors:
                hp = Polygon(h)
                if hp.area < 0.02:
                    continue
                if not below_u.is_empty and below_u.intersects(hp):
                    continue
                if bot_fp.intersection(hp).area / max(hp.area, 1e-6) >= 0.85:
                    fill_holes.append(hp.buffer(0.005, join_style=2))
        if fill_holes:
            floor_fp = _clean_shapely(unary_union([floor_fp] + fill_holes), 0.005)

    return floor_fp, bot_fp, stair_clusters


def _align_mid_to_base(p_base: Any, raw_mid: Any) -> Any:
    """Keep only genuine window openings (>= 6 cm deep) in p_mid; align wall edges cleanly to p_base."""
    if raw_mid is None or raw_mid.is_empty:
        return Polygon()
    inside = _clean_shapely(raw_mid.intersection(p_base), 0.002)
    if inside.is_empty:
        return Polygon()
    # Any tiny edge jitter between S_base and S_mid (< 8 cm thick) is NOT a real window opening
    real_gaps = _clean_shapely(p_base.difference(inside).buffer(-0.04, join_style=2).buffer(0.04, join_style=2), 0.002)
    if real_gaps.is_empty:
        return p_base
    return _clean_shapely(p_base.difference(real_gaps), 0.002)


def _separate_columns_and_split_walls(
    S_base: Any,
    S_mid: Any,
    floor_fp: Any,
    column_min_width_m: float = 0.56,
) -> tuple[list[tuple[str, Polygon]], list[tuple[str, str, Polygon, Polygon]]]:
    """Isolate compact columns vs thick/thin walls; tag Ext_W/E/N/S vs Int cleanly."""
    if S_base is None or S_base.is_empty:
        return [], []
    r = max(0.20, column_min_width_m * 0.5)
    opened = S_base.buffer(-r, join_style=2).buffer(r, join_style=2).intersection(S_base)
    columns: list[tuple[str, Polygon]] = []
    col_geoms: list[Polygon] = []

    for cand in _iter_polygons(_clean_shapely(opened, 0.005)):
        bx0, bz0, bx1, bz1 = cand.bounds
        w, d = bx1 - bx0, bz1 - bz0
        fill = cand.area / max(w * d, 1e-6)
        if w <= 3.25 and d <= 3.25 and cand.area <= 9.0 and fill >= 0.65:
            col_geoms.append(cand)

    col_geoms.sort(key=lambda p: (round(p.centroid.x, 2), round(p.centroid.y, 2)))
    for i, cg in enumerate(col_geoms, start=1):
        columns.append((f"Column_{i:02d}", cg))

    col_union = unary_union(col_geoms) if col_geoms else Polygon()
    walls_base = _clean_shapely(S_base.difference(col_union), 0.0)
    walls_mid = _clean_shapely(S_mid.difference(col_union), 0.0) if (S_mid is not None and not S_mid.is_empty) else Polygon()
    if walls_base.is_empty:
        return columns, []

    # True perimeter band (from actual building footprint exterior, not convex hull, so recessed walls stay exact)
    outer_src = floor_fp if not floor_fp.is_empty else S_base
    if isinstance(outer_src, MultiPolygon):
        outer_src = max(outer_src.geoms, key=lambda g: g.area)
    outer_ring = outer_src.exterior
    outer_band = outer_ring.buffer(1.65, join_style=2)
    bx0, bz0, bx1, bz1 = S_base.bounds
    cx, cz = 0.5 * (bx0 + bx1), 0.5 * (bz0 + bz1)
    span_x = max(bx1 - bx0, 1.0)
    span_z = max(bz1 - bz0, 1.0)

    # Partition exterior bounding frame into 4 angular Voronoi wedges (W, E, N, S)
    # so long connected perimeter walls get split cleanly by outward camera side!
    M = max(span_x, span_z) * 2.0 + 10.0
    side_wedges = {
        "W": Polygon([(bx0 - M, bz0 - M), (bx0 - M, bz1 + M), (cx, cz)]),
        "E": Polygon([(bx1 + M, bz0 - M), (cx, cz), (bx1 + M, bz1 + M)]),
        "N": Polygon([(bx0 - M, bz1 + M), (bx1 + M, bz1 + M), (cx, cz)]),
        "S": Polygon([(bx0 - M, bz0 - M), (cx, cz), (bx1 + M, bz0 - M)]),
    }

    wall_groups: list[tuple[str, str, Polygon, Polygon]] = []
    ext_idx = {"W": 0, "E": 0, "N": 0, "S": 0}
    int_idx = 0
    dropped_frags: list[Polygon] = []

    for wp in sorted(_iter_polygons(walls_base), key=lambda p: (round(p.centroid.x, 2), round(p.centroid.y, 2))):
        ext_part = _clean_shapely(wp.intersection(outer_band), 0.0)
        int_part = _clean_shapely(wp.difference(outer_band), 0.0)

        for sp_ext in _iter_polygons(ext_part):
            if sp_ext.area < 0.04 or sp_ext.buffer(-0.02, join_style=2).is_empty:
                if sp_ext.area >= 1e-4:
                    dropped_frags.append(sp_ext)
                continue
            for side, wedge in side_wedges.items():
                sub_b = _clean_shapely(sp_ext.intersection(wedge), 0.0)
                for sp in _iter_polygons(sub_b):
                    if sp.area < 0.04 or sp.buffer(-0.02, join_style=2).is_empty:
                        if sp.area >= 1e-4:
                            dropped_frags.append(sp)
                        continue
                    ext_idx[side] += 1
                    gname = f"Wall_Ext_{side}_{ext_idx[side]:02d}"
                    sm = _align_mid_to_base(sp, walls_mid)
                    wall_groups.append((gname, f"ext_{side}", sp, sm))

        for sp_int in _iter_polygons(int_part):
            if sp_int.area < 0.04 or sp_int.buffer(-0.02, join_style=2).is_empty:
                if sp_int.area >= 1e-4:
                    dropped_frags.append(sp_int)
                continue
            int_idx += 1
            gname = f"Wall_Int_{int_idx:02d}"
            sm = _align_mid_to_base(sp_int, walls_mid)
            wall_groups.append((gname, "interior", sp_int, sm))

    # Re-absorb tiny split slivers back into adjacent wall/column pieces so splitting never opens <12cm seams
    for frag in dropped_frags:
        best_col_i = max(
            (i for i, (_, cg) in enumerate(columns) if cg.distance(frag) < 0.02),
            key=lambda i: columns[i][1].area,
            default=None,
        )
        if best_col_i is not None:
            cn, cg = columns[best_col_i]
            columns[best_col_i] = (cn, _clean_shapely(unary_union([cg, frag]), 0.0))
            continue
        best_wg_i = max(
            (i for i, (_, _, wp_b, _) in enumerate(wall_groups) if wp_b.distance(frag) < 0.02),
            key=lambda i: wall_groups[i][2].area,
            default=None,
        )
        if best_wg_i is not None:
            gn, gk, wb, wm = wall_groups[best_wg_i]
            wb_new = _clean_shapely(unary_union([wb, frag]), 0.0)
            wall_groups[best_wg_i] = (gn, gk, wb_new, _align_mid_to_base(wb_new, walls_mid))

    # Final topological seam closure: ensure splitting by outer_band / col_union / side_wedges never
    # leaves an accidental (0.5mm .. 12cm) gap between two adjacent column/wall groups
    for _ in range(3):
        pcs: list[tuple[str, int, Any]] = (
            [("col", i, cg) for i, (_, cg) in enumerate(columns)]
            + [("wall", i, wb) for i, (_, _, wb, _) in enumerate(wall_groups)]
        )
        changed = False
        for i in range(len(pcs)):
            ka, ia, pa = pcs[i]
            ax0, az0, ax1, az1 = pa.bounds
            for j in range(i + 1, len(pcs)):
                kb, ib, pb = pcs[j]
                if (
                    ax1 + 0.12 < pb.bounds[0]
                    or pb.bounds[2] + 0.12 < ax0
                    or az1 + 0.12 < pb.bounds[1]
                    or pb.bounds[3] + 0.12 < az0
                ):
                    continue
                d = float(pa.distance(pb))
                if not (0.0005 < d < 0.12):
                    continue
                pt_a, pt_b = nearest_points(pa, pb)
                half_w = min(0.11, max(0.04, 0.5 * d + 0.035))
                seg = LineString([(float(pt_a.x), float(pt_a.y)), (float(pt_b.x), float(pt_b.y))]).buffer(
                    half_w, cap_style=3, join_style=2
                )
                cand = seg.intersection(unary_union([pa, pb]).convex_hull.buffer(0.015, join_style=2))
                if cand.is_empty or cand.area < 1e-5:
                    ov_buf = pa.buffer(0.5 * d + 0.03, join_style=2).intersection(
                        pb.buffer(0.5 * d + 0.03, join_style=2)
                    )
                    cand = ov_buf if not ov_buf.is_empty else seg
                if cand.is_empty:
                    continue
                # Attach seam connector to wall piece (prefer wall over column)
                if kb == "wall":
                    gn, gk, wb, _ = wall_groups[ib]
                    wb_new = _clean_shapely(unary_union([wb, cand]).buffer(0), 0.002)
                    if wb_new.is_empty:
                        wb_new = _clean_shapely(unary_union([wb, cand]), 0.0)
                    wall_groups[ib] = (gn, gk, wb_new, _align_mid_to_base(wb_new, walls_mid))
                elif ka == "wall":
                    gn, gk, wb, _ = wall_groups[ia]
                    wb_new = _clean_shapely(unary_union([wb, cand]).buffer(0), 0.002)
                    if wb_new.is_empty:
                        wb_new = _clean_shapely(unary_union([wb, cand]), 0.0)
                    wall_groups[ia] = (gn, gk, wb_new, _align_mid_to_base(wb_new, walls_mid))
                else:
                    cn, cg = columns[ia]
                    columns[ia] = (cn, _clean_shapely(unary_union([cg, cand]).buffer(0), 0.002))
                changed = True
                break
            if changed:
                break
        if not changed:
            break

    return columns, wall_groups


# --------------------------------------------------------------------------- Texturing & GLB Export


def _load_texture_image(tex_dir: Path | None, filename_substr: str) -> Image.Image | None:
    if tex_dir is None or not tex_dir.is_dir():
        return None
    exact = tex_dir / filename_substr
    if exact.is_file():
        try:
            return Image.open(exact).convert("RGBA")
        except Exception:
            return None
    low = filename_substr.lower()
    for p in sorted(tex_dir.iterdir()):
        if low in p.name.lower() and p.suffix.lower() in (".png", ".jpg", ".jpeg"):
            try:
                return Image.open(p).convert("RGBA")
            except Exception:
                return None
    return None


def _find_textures_dir(obj_path: Path, raw_ref_obj: Path | None = None) -> Path | None:
    search_bases = [obj_path]
    if raw_ref_obj is not None:
        search_bases.append(raw_ref_obj)
    for base in search_bases:
        for cand in [
            base.parent / "tex",
            base.parent / "textures",
            base.parent.parent / "textures",
            base.parent.parent.parent / "textures",
            base.parent.parent.parent.parent / "textures",
        ]:
            if cand.is_dir():
                return cand
    return None


def _build_raw_pbr_palette(
    raw: RawFloorMesh,
    textures_dir: Path | None,
    extra_materials: dict[str, MtlInfo] | None = None,
) -> tuple[dict[str, trimesh.visual.material.PBRMaterial], dict[str, str], dict[str, str]]:
    """Build real PBR materials matching EVERY original raw MTL texture + alias/category maps."""
    mat_defs: dict[str, trimesh.visual.material.PBRMaterial] = {
        "cut_cap": trimesh.visual.material.PBRMaterial(
            name="UC_Solid_CutCap",
            baseColorFactor=[64, 76, 70, 255],
            metallicFactor=0.04,
            roughnessFactor=0.92,
            doubleSided=False,
        ),
    }
    raw_to_key: dict[str, str] = {}
    key_to_cat: dict[str, str] = {"cut_cap": "cut_cap"}
    tex_cache: dict[str, Image.Image | None] = {}

    merged_materials = dict(raw.materials)
    if extra_materials:
        for ek, ev in extra_materials.items():
            merged_materials.setdefault(ek, ev)

    for rname, minfo in merged_materials.items():
        tex_base = Path(minfo.map_kd).name if minfo.map_kd else ""
        if minfo.category == "glass":
            mkey = "glass"
            if mkey not in mat_defs:
                timg = _load_texture_image(textures_dir, tex_base or "glass_white")
                mat_defs[mkey] = trimesh.visual.material.PBRMaterial(
                    name="UC_Glass",
                    baseColorFactor=[180, 225, 240, 105],
                    baseColorTexture=timg,
                    metallicFactor=0.10,
                    roughnessFactor=0.18,
                    alphaMode="BLEND",
                    doubleSided=False,
                )
            raw_to_key[rname] = mkey
            key_to_cat[mkey] = "glass"
            continue

        if tex_base:
            mkey = "tex_" + re.sub(r"[^a-zA-Z0-9_]+", "_", Path(tex_base).stem).strip("_")
            if mkey not in mat_defs:
                if tex_base not in tex_cache:
                    tex_cache[tex_base] = _load_texture_image(textures_dir, tex_base)
                timg = tex_cache[tex_base]
                is_lt = minfo.category == "littletiles_trim"
                cf_rgb = (
                    ([192, 196, 192, 255] if "ltcolored6" in tex_base.lower() else [232, 234, 230, 255])
                    if is_lt
                    else (
                        [242, 242, 240, 255]
                        if timg is not None
                        else [
                            int(round(max(0.0, min(1.0, minfo.kd[0])) * 255)),
                            int(round(max(0.0, min(1.0, minfo.kd[1])) * 255)),
                            int(round(max(0.0, min(1.0, minfo.kd[2])) * 255)),
                            255,
                        ]
                    )
                )
                mat_defs[mkey] = trimesh.visual.material.PBRMaterial(
                    name=mkey,
                    baseColorFactor=cf_rgb,
                    baseColorTexture=timg,
                    metallicFactor=0.08 if is_lt else 0.04,
                    roughnessFactor=0.82 if is_lt else 0.86,
                    doubleSided=False,
                )
        else:
            mkey = _canon_raw_mat_key(rname, minfo)
            if mkey not in mat_defs:
                mat_defs[mkey] = trimesh.visual.material.PBRMaterial(
                    name=rname,
                    baseColorFactor=[
                        int(round(max(0.0, min(1.0, minfo.kd[0])) * 255)),
                        int(round(max(0.0, min(1.0, minfo.kd[1])) * 255)),
                        int(round(max(0.0, min(1.0, minfo.kd[2])) * 255)),
                        255,
                    ],
                    metallicFactor=0.04,
                    roughnessFactor=0.86,
                    doubleSided=False,
                )
        raw_to_key[rname] = mkey
        if mkey not in key_to_cat or minfo.category != "structural":
            key_to_cat[mkey] = minfo.category

    if "fallback_wall" not in mat_defs:
        tex_w = _load_texture_image(textures_dir, "concrete_white_-1.") or _load_texture_image(textures_dir, "concrete_white")
        mat_defs["fallback_wall"] = trimesh.visual.material.PBRMaterial(
            name="UC_Fallback_Wall",
            baseColorFactor=[238, 240, 236, 255],
            baseColorTexture=tex_w,
            metallicFactor=0.04,
            roughnessFactor=0.86,
            doubleSided=False,
        )
    key_to_cat.setdefault("fallback_wall", "structural")
    if "fallback_floor" not in mat_defs:
        tex_f = _load_texture_image(textures_dir, "quartz_block_top")
        mat_defs["fallback_floor"] = trimesh.visual.material.PBRMaterial(
            name="UC_Fallback_Floor",
            baseColorFactor=[225, 218, 204, 255],
            baseColorTexture=tex_f,
            metallicFactor=0.04,
            roughnessFactor=0.86,
            doubleSided=False,
        )
    key_to_cat.setdefault("fallback_floor", "floor_tile")
    return mat_defs, raw_to_key, key_to_cat


def _area_vote_key(keys: Sequence[str], areas: np.ndarray, mask: np.ndarray, default: str) -> str:
    idxs = np.where(mask)[0]
    if len(idxs) == 0:
        return default
    totals: dict[str, float] = defaultdict(float)
    for idx in idxs:
        totals[keys[int(idx)]] += float(areas[int(idx)])
    return max(totals.items(), key=lambda kv: kv[1])[0]


def _assign_clean_raw_materials(
    t_verts: np.ndarray,
    t_faces: np.ndarray,
    fc: np.ndarray,
    fn: np.ndarray,
    raw_up_pts: np.ndarray,
    raw_up_keys: list[str],
    raw_up_cats: np.ndarray,
    raw_up_areas: np.ndarray,
    raw_vert_pts: np.ndarray,
    raw_vert_n_xz: np.ndarray,
    raw_vert_keys: list[str],
    raw_vert_cats: np.ndarray,
    raw_vert_areas: np.ndarray,
    key_to_cat: dict[str, str],
    dom_floor_top_key: str,
    dom_floor_side_key: str,
    dom_baseboard_key: str | None,
    dom_wall_key: str,
    floor_y: float,
    y_bb_cut: float,
    kind: str,
    is_plinth: bool,
    is_lower: bool,
    tier_top: float,
    raw_slanted_up_pts: np.ndarray | None = None,
    raw_slanted_up_keys: list[str] | None = None,
    raw_slanted_up_areas: np.ndarray | None = None,
    raw_lt_pts: np.ndarray | None = None,
    raw_lt_keys: list[str] | None = None,
    raw_lt_areas: np.ndarray | None = None,
    dom_lt_key: str = "fallback_wall",
    forced_face_keys: Sequence[str | None] | None = None,
) -> list[str]:
    """Semantic + normal-aligned + planar-face texture assignment (0 bleed across floor/wall bands)."""
    n = len(fc)
    if kind == "glass":
        return ["glass"] * n
    if kind.startswith("facade_ext_") or kind.startswith("facade_canopy_") or kind.startswith("facade_deck_"):
        if raw_lt_pts is None or len(raw_lt_pts) == 0 or not raw_lt_keys or raw_lt_areas is None:
            return [dom_lt_key] * n
        out_lt = [dom_lt_key] * n
        for gi in range(n):
            dists = np.linalg.norm(raw_lt_pts - fc[gi], axis=1)
            for tol in (0.25, 0.75, 2.0):
                hit = dists <= tol
                if hit.any():
                    out_lt[gi] = _area_vote_key(raw_lt_keys, raw_lt_areas, hit, dom_lt_key)
                    break
        return out_lt

    out = [""] * n
    up_mask = fn[:, 1] > 0.70
    dn_mask = fn[:, 1] < -0.70
    horiz_mask = up_mask | dn_mask

    # 1. Floor_Slab / Floor_Deck_Supp: uniform category-filtered upward flooring + clean slab edge
    if kind in ("floor", "floor_deck"):
        if kind == "floor_deck":
            for gi in range(n):
                if len(raw_up_pts) > 0 and up_mask[gi]:
                    dists = np.linalg.norm(raw_up_pts - fc[gi], axis=1)
                    hit = dists <= 0.45
                    if hit.any():
                        out[gi] = _area_vote_key(raw_up_keys, raw_up_areas, hit, dom_floor_top_key)
                        continue
                if len(raw_vert_pts) > 0 and not horiz_mask[gi]:
                    dists = np.linalg.norm(raw_vert_pts - fc[gi], axis=1)
                    hit = dists <= 0.45
                    if hit.any():
                        out[gi] = _area_vote_key(raw_vert_keys, raw_vert_areas, hit, dom_floor_side_key)
                        continue
                out[gi] = dom_floor_top_key if up_mask[gi] else dom_floor_side_key
            return out
        for gi in np.where(dn_mask | (~horiz_mask))[0]:
            out[int(gi)] = dom_floor_side_key
        up_by_y: dict[float, list[int]] = defaultdict(list)
        for gi in np.where(up_mask)[0]:
            up_by_y[round(float(fc[int(gi), 1]), 2)].append(int(gi))
        for y_lvl, idxs in up_by_y.items():
            if abs(y_lvl - floor_y) <= 0.06 or y_lvl < floor_y - 0.06 or len(raw_up_pts) == 0:
                mkey = dom_floor_top_key
            else:
                no_metal = np.array([("iron_block" not in k.lower() and "metal_block" not in k.lower()) for k in raw_up_keys])
                cmask = np.isin(raw_up_cats, ("floor_tile", "stair_mat")) & no_metal & (np.abs(raw_up_pts[:, 1] - y_lvl) <= 0.15)
                mkey = _area_vote_key(raw_up_keys, raw_up_areas, cmask, dom_floor_top_key)
            for gi in idxs:
                out[gi] = mkey
        return out

    # 2. Stairs / Stairs_Upper: uniform architectural quartz top/side materials (zero diagonal side splits)
    if kind in ("stairs", "stairs_upper"):
        for gi in range(n):
            out[gi] = dom_floor_top_key if up_mask[gi] else dom_floor_side_key
        return out

    # 3. Walls, Columns, Parapets, Overhead: cutaway caps + planar side voting + slanted handrail voting
    is_parapet = kind == "parapet"
    if is_parapet and is_lower:
        cap_mask = (fn[:, 1] > 0.95) & (fc[:, 1] >= tier_top - 0.015)
        for gi in np.where(cap_mask)[0]:
            out[int(gi)] = "cut_cap"
    elif is_plinth or is_lower:
        cap_mask = (fn[:, 1] > 0.85) & (fc[:, 1] >= tier_top - 0.015)
        for gi in np.where(cap_mask)[0]:
            out[int(gi)] = "cut_cap"
    else:
        cap_mask = np.zeros(n, dtype=bool)

    if forced_face_keys is not None and len(forced_face_keys) == n:
        su_pts = raw_slanted_up_pts if raw_slanted_up_pts is not None else np.zeros((0, 3), dtype=np.float64)
        su_keys = raw_slanted_up_keys or []
        su_areas = raw_slanted_up_areas if raw_slanted_up_areas is not None else np.zeros(0, dtype=np.float64)
        for gi, fk in enumerate(forced_face_keys):
            if fk is None or out[gi]:
                continue
            if fn[gi, 1] > 0.15 and "15574983" in fk and len(su_pts) > 0:
                dists = np.linalg.norm(su_pts - fc[gi], axis=1)
                hit = dists <= 0.25
                if hit.any():
                    cand = _area_vote_key(su_keys, su_areas, hit, fk)
                    if "iron_block" in cand.lower() or "15574983" in cand.lower():
                        out[gi] = cand
                        continue
            out[gi] = fk

    slant_up = (fn[:, 1] > 0.15) & (~cap_mask) if is_parapet else np.zeros(n, dtype=bool)
    if slant_up.any():
        su_pts = raw_slanted_up_pts if raw_slanted_up_pts is not None else np.zeros((0, 3), dtype=np.float64)
        su_keys = raw_slanted_up_keys or []
        su_areas = raw_slanted_up_areas if raw_slanted_up_areas is not None else np.zeros(0, dtype=np.float64)
        for gi in np.where(slant_up)[0]:
            if out[int(gi)]:
                continue
            mkey = dom_wall_key
            if len(su_pts) > 0:
                dists = np.linalg.norm(su_pts - fc[gi], axis=1)
                for tol in (0.18, 0.45):
                    hit = dists <= tol
                    if hit.any():
                        mkey = _area_vote_key(su_keys, su_areas, hit, dom_wall_key)
                        break
            out[int(gi)] = mkey

    for gi in np.where((horiz_mask & (~cap_mask) & (~slant_up)))[0]:
        if not out[int(gi)]:
            out[int(gi)] = dom_wall_key

    need_vert = np.array([gi for gi in np.where((~horiz_mask) & (~slant_up))[0] if not out[int(gi)]], dtype=np.int64)
    if len(need_vert) == 0:
        return out

    is_ext_wall = kind.startswith("ext_")
    exclude_cats = (
        ("baseboard", "floor_tile", "glass", "littletiles_trim")
        if is_parapet
        else (
            ("baseboard", "floor_tile", "stair_mat", "glass", "littletiles_trim")
            if is_ext_wall
            else ("baseboard", "floor_tile", "stair_mat", "glass", "littletiles_trim", "exterior_accent")
        )
    )
    body_raw_mask = (
        ~np.isin(raw_vert_cats, exclude_cats)
        & (raw_vert_pts[:, 1] > y_bb_cut + 0.05)
    ) if len(raw_vert_pts) > 0 else np.zeros(0, dtype=bool)

    plane_buckets: dict[tuple[float, float, float], list[int]] = defaultdict(list)
    for gi in need_vert:
        nx, nz = float(fn[gi, 0]), float(fn[gi, 2])
        nlen = math.hypot(nx, nz)
        if nlen > 1e-8:
            nx, nz = nx / nlen, nz / nlen
        plane_d = float(fc[gi, 0]) * nx + float(fc[gi, 2]) * nz
        pkey = (round(nx, 1), round(nz, 1), round(plane_d, 2))
        plane_buckets[pkey].append(int(gi))

    for idxs in plane_buckets.values():
        mean_n = fn[idxs][:, [0, 2]].mean(axis=0)
        nlen = float(np.linalg.norm(mean_n))
        face_n = (mean_n / nlen) if nlen > 1e-8 else np.array([1.0, 0.0], dtype=np.float64)
        face_t = np.array([-face_n[1], face_n[0]], dtype=np.float64)

        tri_pts = t_verts[t_faces[idxs]].reshape(-1, 3)
        tri_xz = tri_pts[:, [0, 2]]
        d_vals = tri_xz @ face_n
        t_vals = tri_xz @ face_t
        d_mid = float(d_vals.mean())
        t_min, t_max = float(t_vals.min()), float(t_vals.max())

        body_key = dom_wall_key
        if len(raw_vert_pts) > 0 and body_raw_mask.any():
            raw_xz = raw_vert_pts[:, [0, 2]]
            aligned = body_raw_mask & ((raw_vert_n_xz @ face_n) > 0.70)
            if aligned.any():
                raw_d = raw_xz @ face_n
                raw_t = raw_xz @ face_t
                for tol in (0.08, 0.22, 0.55):
                    hit = aligned & (np.abs(raw_d - d_mid) <= tol) & (raw_t >= t_min - 0.25) & (raw_t <= t_max + 0.25)
                    if hit.any():
                        body_key = _area_vote_key(raw_vert_keys, raw_vert_areas, hit, dom_wall_key)
                        if (
                            not is_parapet
                            and is_ext_wall
                            and key_to_cat.get(body_key) == "exterior_accent"
                            and (t_max - t_min) < 0.35
                        ):
                            non_ext = hit & (raw_vert_cats != "exterior_accent")
                            body_key = _area_vote_key(raw_vert_keys, raw_vert_areas, non_ext, dom_wall_key)
                        break

        keep_accent = key_to_cat.get(body_key) in (("exterior_accent", "stair_mat") if is_parapet else ("exterior_accent",))
        for gi in idxs:
            if float(fc[gi, 1]) <= y_bb_cut + 0.002 and not keep_accent and dom_baseboard_key is not None:
                out[gi] = dom_baseboard_key
            else:
                out[gi] = body_key

    return out


def _box_projected_uvs(verts: np.ndarray, face_normal: np.ndarray, tile_m: float = 1.0) -> np.ndarray:
    nx, ny, nz = abs(float(face_normal[0])), abs(float(face_normal[1])), abs(float(face_normal[2]))
    if ny >= nx and ny >= nz:
        return np.column_stack([verts[:, 0] / tile_m, verts[:, 2] / tile_m])
    if nx >= ny and nx >= nz:
        return np.column_stack([verts[:, 2] / tile_m, verts[:, 1] / tile_m])
    return np.column_stack([verts[:, 0] / tile_m, verts[:, 1] / tile_m])


def _split_mesh_by_material_and_flat_uvs(
    tm: trimesh.Trimesh,
    face_keys: Sequence[str],
    mat_defs: dict[str, trimesh.visual.material.PBRMaterial],
) -> list[tuple[str, trimesh.Trimesh]]:
    """Split a guaranteed-watertight Trimesh into crisp flat-normal, box-UV primitives per material."""
    verts = tm.vertices
    faces = tm.faces
    p0, p1, p2 = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
    cr = np.cross(p1 - p0, p2 - p0)
    fn = cr / np.maximum(np.linalg.norm(cr, axis=1, keepdims=True), 1e-12)

    buckets: dict[str, list[int]] = defaultdict(list)
    for fi in range(len(faces)):
        buckets[face_keys[fi]].append(fi)

    out: list[tuple[str, trimesh.Trimesh]] = []
    for mkey, fidx in buckets.items():
        new_verts: list[np.ndarray] = []
        new_uvs: list[np.ndarray] = []
        new_faces: list[tuple[int, int, int]] = []
        vert_map: dict[tuple[Any, ...], int] = {}

        for fi in fidx:
            nvec = fn[fi]
            nkey = (round(float(nvec[0]), 2), round(float(nvec[1]), 2), round(float(nvec[2]), 2))
            tri = faces[fi]
            tri_pts = verts[tri]
            tri_uvs = _box_projected_uvs(tri_pts, nvec, tile_m=1.0)
            out_tri = []
            for k in range(3):
                pt = tri_pts[k]
                uv = tri_uvs[k]
                key = (round(float(pt[0]), 6), round(float(pt[1]), 6), round(float(pt[2]), 6), nkey)
                vid = vert_map.get(key)
                if vid is None:
                    vid = len(new_verts)
                    new_verts.append(pt)
                    new_uvs.append(uv)
                    vert_map[key] = vid
                out_tri.append(vid)
            if out_tri[0] != out_tri[1] and out_tri[1] != out_tri[2] and out_tri[2] != out_tri[0]:
                new_faces.append((out_tri[0], out_tri[1], out_tri[2]))

        if not new_faces:
            continue
        pbr = mat_defs[mkey]
        vis = trimesh.visual.TextureVisuals(uv=np.asarray(new_uvs, dtype=np.float64), material=pbr)
        sub_tm = trimesh.Trimesh(
            vertices=np.asarray(new_verts, dtype=np.float64),
            faces=np.asarray(new_faces, dtype=np.int64),
            visual=vis,
            process=False,
        )
        out.append((mkey, sub_tm))
    return out


# --------------------------------------------------------------------------- Main Rebuild Orchestrator


def _apply_overrides_2d(
    S_base: Any,
    S_mid: Any,
    overrides_path: Path | None,
) -> tuple[Any, Any]:
    if overrides_path is None or not overrides_path.is_file():
        return S_base, S_mid
    data = json.loads(overrides_path.read_text(encoding="utf-8"))
    for box in data.get("remove_boxes", []):
        b = shapely_box(box["min_x"], box["min_z"], box["max_x"], box["max_z"])
        S_base = S_base.difference(b)
        S_mid = S_mid.difference(b)
    for w in data.get("add_walls", []):
        b = shapely_box(w["min_x"], w["min_z"], w["max_x"], w["max_z"])
        S_base = unary_union([S_base, b])
        if not w.get("low_only", False):
            S_mid = unary_union([S_mid, b])
    return _clean_shapely(S_base, 0.004), _clean_shapely(S_mid, 0.004)


def _extract_structural_slices(raw: RawFloorMesh) -> dict[str, Any]:
    """Extract clean wall, lintel, floor, and stair slices from a loaded RawFloorMesh."""
    pos, fa, mats, fmats = raw.positions, raw.faces, raw.materials, raw.face_mats
    p0, p1, p2 = pos[fa[:, 0]], pos[fa[:, 1]], pos[fa[:, 2]]
    cr = np.cross(p1 - p0, p2 - p0)
    lens = np.linalg.norm(cr, axis=1)
    unit_n = cr / np.maximum(lens[:, None], 1e-12)
    yc = pos[fa].mean(axis=1)[:, 1]
    keep_struct = np.array([mats[m].category not in ("littletiles_trim", "glass") for m in fmats])
    # Wall/column cross-sections ONLY slice real wall materials (never swallow stairs/floors into phantom walls!)
    keep_wall = np.array([mats[m].category in ("structural", "baseboard", "exterior_accent") for m in fmats])
    # Exclude green stair parapets inside stairwells so slanted parapets never leak thin stubs into Wall_*
    stair_hint_mask = (
        np.array([mats[m].category == "stair_mat" for m in fmats])
        & (yc > raw.floor_y + 0.15)
        & (yc < raw.ceil_y - 0.15)
    )
    if stair_hint_mask.any():
        stair_hint_polys = [
            p
            for p in (Polygon(pos[f][:, [0, 2]]).buffer(0) for f in fa[stair_hint_mask])
            if p.area > 1e-4
        ]
        if stair_hint_polys:
            stair_hint_roi = _clean_shapely(unary_union(stair_hint_polys), 0.01).buffer(0.65, join_style=2)
            if not stair_hint_roi.is_empty:
                prep_stair_roi = prep(stair_hint_roi)
                ext_acc_idxs = np.where(keep_wall & np.array([mats[m].category == "exterior_accent" for m in fmats]))[0]
                if len(ext_acc_idxs) > 0:
                    fa_mid = pos[fa[ext_acc_idxs]].mean(axis=1)
                    for fi, mid_pt in zip(ext_acc_idxs, fa_mid):
                        if prep_stair_roi.contains(Point(float(mid_pt[0]), float(mid_pt[2]))):
                            keep_wall[fi] = False
    wall_tm = trimesh.Trimesh(vertices=pos, faces=fa[keep_wall], process=False)

    def _caps_ge(ymin: float) -> Any:
        polys: list[Polygon] = []
        for f, ok in zip(fa, keep_wall & (unit_n[:, 1] > 0.85) & (yc >= ymin)):
            if not ok:
                continue
            p = Polygon(pos[f][:, [0, 2]]).buffer(0)
            if p.area > 1e-5:
                polys.append(p)
        return _clean_shapely(unary_union(polys), 0.005) if polys else Polygon()

    # Cap footprint >= floor_y + 0.45m captures real 0.5-1.0m sill/parapet walls while excluding floor/stairs
    any_cap = _caps_ge(raw.floor_y + 0.45)

    # 4 architectural elevation cross-sections (including +0.85m 1.0m-tall counter walls)
    # so both full-height columns, low-sill stairwell walls, and kitchen/service counters stay solid
    S_30 = _extract_solid_slice(
        wall_tm, raw.floor_y + 0.30, any_cap, caps_above_y=_caps_ge(raw.floor_y + 0.28)
    )
    S_60 = _extract_solid_slice(
        wall_tm, raw.floor_y + 0.60, any_cap, caps_above_y=_caps_ge(raw.floor_y + 0.58)
    )
    S_85 = _extract_solid_slice(
        wall_tm, raw.floor_y + 0.85, any_cap, caps_above_y=_caps_ge(raw.floor_y + 0.83)
    )
    h_mid = min(raw.ceil_y - raw.floor_y - 0.35, max(1.50, (raw.sill_y - raw.floor_y) + 0.25))
    S_mid_raw = _extract_solid_slice(
        wall_tm, raw.floor_y + h_mid, any_cap, caps_above_y=_caps_ge(raw.floor_y + h_mid - 0.02)
    )
    # Subtract open doorway pockets at y = floor_y + 0.60 from (S_30 & S_mid_raw) and (S_30 & S_85)
    # so lintels + low doorway thresholds never brick open doorways while columns/counters stay solid
    caps_hi_60 = _caps_ge(raw.floor_y + 0.58)
    s30_smid = _clean_shapely(S_30.intersection(S_mid_raw), 0.004)
    s30_s85 = _clean_shapely(S_30.intersection(S_85), 0.004)
    base_no_cap_60 = _extract_solid_slice(wall_tm, raw.floor_y + 0.60, any_cap, caps_above_y=None)
    open_door_60 = _detect_open_doorway_pockets_at_y(wall_tm, raw.floor_y + 0.60, caps_hi_60, base_no_cap_60)
    if not open_door_60.is_empty:
        door_cut_60 = _clean_shapely(open_door_60.buffer(0.02, join_style=2).difference(S_60), 0.004)
        if not door_cut_60.is_empty:
            s30_smid = _clean_shapely(s30_smid.difference(door_cut_60), 0.004)
            s30_s85 = _clean_shapely(s30_s85.difference(door_cut_60), 0.004)

    S_base = _clean_shapely(
        unary_union([
            S_30.intersection(S_60),
            S_60.intersection(S_mid_raw),
            s30_smid,
            s30_s85,
        ]),
        0.004,
    )
    if S_base.is_empty:
        S_base = S_60
    S_mid = _clean_shapely(S_mid_raw.intersection(S_base.buffer(0.02, join_style=2)), 0.004)

    # Weld sub-12.4cm raw wall micro-slits, fill <0.35m2 pinholes, and seal <12cm corner/column seams
    S_base = _bridge_narrow_wall_gaps(_fill_small_holes(_clean_shapely(S_base, 0.062), 0.35))
    S_mid = _fill_small_holes(_clean_shapely(S_mid, 0.062).intersection(S_base), 0.35)

    floor_fp, bot_fp, stair_clusters = _extract_floor_and_stairs(raw, S_base, S_mid)
    stair_steps = [step for _, _, csteps in stair_clusters for step in csteps]
    stair_zone = (
        _clean_shapely(unary_union([p for _, _, p in stair_steps]), 0.05)
        if stair_steps
        else Polygon()
    )

    y_hi_low = min(raw.ceil_y - 0.15, max(raw.lintel_y + 0.25, raw.ceil_y - 0.85))
    S_high_raw = _clean_shapely(
        unary_union([
            _extract_solid_slice(
                wall_tm, raw.ceil_y - 0.25, any_cap, max_room_area=120.0,
                caps_above_y=_caps_ge(raw.ceil_y - 0.27),
            ),
            _extract_solid_slice(
                wall_tm, raw.ceil_y - 0.50, any_cap, max_room_area=120.0,
                caps_above_y=_caps_ge(raw.ceil_y - 0.52),
            ),
            _extract_solid_slice(
                wall_tm, y_hi_low, any_cap, max_room_area=120.0,
                caps_above_y=_caps_ge(y_hi_low - 0.02),
            ),
        ]),
        0.005,
    )
    S_high = _clean_shapely(S_high_raw.intersection(S_base.buffer(1.45, join_style=2)), 0.005)
    lintel_excl = S_base.buffer(0.02, join_style=2)
    if not stair_zone.is_empty:
        lintel_excl = unary_union([lintel_excl, stair_zone.buffer(0.05, join_style=2)])
    lintel_only = _clean_shapely(S_high.difference(lintel_excl), 0.005)
    lintel_kept = unary_union(
        [p for p in _iter_polygons(lintel_only) if p.area <= 8.0 and min(p.bounds[2] - p.bounds[0], p.bounds[3] - p.bounds[1]) <= 2.2]
    )
    S_high_wall = _clean_shapely(unary_union([S_base.intersection(S_high_raw), lintel_kept]), 0.004)
    return {
        "pos": pos,
        "fa": fa,
        "mats": mats,
        "fmats": fmats,
        "unit_n": unit_n,
        "lens": lens,
        "yc": yc,
        "keep_struct": keep_struct,
        "keep_wall": keep_wall,
        "S_base": S_base,
        "S_mid": S_mid,
        "S_high_raw": S_high_raw,
        "lintel_kept": lintel_kept,
        "S_high_wall": S_high_wall,
        "floor_fp": floor_fp,
        "bot_fp": bot_fp,
        "stair_clusters": stair_clusters,
        "stair_steps": stair_steps,
        "stair_zone": stair_zone,
    }


def _extract_glass_mesh(raw: RawFloorMesh, S_base: Any, S_mid: Any, y_cut: float) -> trimesh.Trimesh | None:
    """Build solid glazed panes inside window openings backed by raw glass triangles."""
    gl_mask = np.array([raw.materials[m].category == "glass" for m in raw.face_mats])
    if not gl_mask.any():
        return None
    gl_pts_xz = raw.positions[raw.faces[gl_mask]].mean(axis=1)[:, [0, 2]]
    win_gaps = _clean_shapely(S_base.difference(S_mid), 0.002)
    glass_parts: list[m3d.Manifold] = []
    for gp in _iter_polygons(win_gaps):
        if gp.area < 0.05:
            continue
        dists = np.linalg.norm(gl_pts_xz - np.array([gp.centroid.x, gp.centroid.y]), axis=1)
        if float(dists.min()) <= 0.85:
            thin_pane = gp.buffer(-min(0.10, max(0.02, gp.area / max(gp.length, 0.5) * 0.45)), join_style=2)
            pane_2d = thin_pane if not thin_pane.is_empty else gp
            gm = geom_to_manifold(pane_2d, max(raw.sill_y, y_cut), min(raw.lintel_y, raw.ceil_y - 0.1))
            if gm is not None:
                glass_parts.append(gm)
    if not glass_parts:
        return None
    g_man = m3d.Manifold.batch_boolean(glass_parts, m3d.OpType.Add) if len(glass_parts) > 1 else glass_parts[0]
    return manifold_to_trimesh(g_man)


def _fuse_manifold_list(
    prefix: str,
    kind: str,
    mans: list[m3d.Manifold],
) -> list[tuple[str, str, trimesh.Trimesh]]:
    """Convert/fuse Manifold Z-up parts into watertight Y-up Trimesh nodes with zero open/nonmanifold edges."""
    clean_pairs: list[tuple[m3d.Manifold, trimesh.Trimesh]] = []
    for m in mans:
        if m is None or m.is_empty() or m.num_tri() == 0:
            continue
        tm_c = _clean_trimesh_slivers(manifold_to_trimesh(m))
        if not tm_c.is_watertight or float(tm_c.volume) <= 1e-4 or _trimesh_min_altitude_mm(tm_c) < 1.0:
            continue
        edges = tm_c.edges_sorted
        _, counts_e = np.unique(edges, axis=0, return_counts=True)
        if int((counts_e == 1).sum()) == 0 and int((counts_e > 2).sum()) == 0:
            clean_pairs.append((m, tm_c))
    if not clean_pairs:
        return []
    if len(clean_pairs) == 1:
        return [(prefix, kind, clean_pairs[0][1])]
    try:
        fused_m = m3d.Manifold.batch_boolean([p[0] for p in clean_pairs], m3d.OpType.Add)
        fused_tm = _clean_trimesh_slivers(manifold_to_trimesh(fused_m))
        if fused_tm.is_watertight and float(fused_tm.volume) > 1e-4 and _trimesh_min_altitude_mm(fused_tm) >= 1.0:
            _, counts_f = np.unique(fused_tm.edges_sorted, axis=0, return_counts=True)
            if int((counts_f == 1).sum()) == 0 and int((counts_f > 2).sum()) == 0:
                return [(prefix, kind, fused_tm)]
    except Exception:
        pass
    out: list[tuple[str, str, trimesh.Trimesh]] = []
    for idx, (_, part) in enumerate(clean_pairs, start=1):
        name = prefix if idx == 1 and "__" not in prefix else (f"{prefix}_{idx:02d}" if "__" not in prefix else f"{prefix.split('__')[0]}_{idx:02d}__{prefix.split('__', 1)[1]}")
        out.append((name, kind, part))
    return out


def _recover_uncovered_v2_solid_blocks(
    raw: RawFloorMesh,
    solid_nodes: list[tuple[str, str, trimesh.Trimesh]],
    floor_fp: Any,
    S_base: Any,
    y_cut: float,
    stair_zone: Any | None = None,
) -> list[tuple[str, str, trimesh.Trimesh]]:
    """Recover wide uncovered V2 horizontal exterior balconies/terraces as watertight Floor_Deck_Supp solids."""
    pos, fa, mats, fmats = raw.positions, raw.faces, raw.materials, raw.face_mats
    p0, p1, p2 = pos[fa[:, 0]], pos[fa[:, 1]], pos[fa[:, 2]]
    cr = np.cross(p1 - p0, p2 - p0)
    lens = np.linalg.norm(cr, axis=1)
    unit_n = cr / np.maximum(lens[:, None], 1e-12)
    yc = pos[fa].mean(axis=1)[:, 1]
    keep_non_glass = np.array([mats[m].category != "glass" for m in fmats])

    cov_h_polys: list[Polygon] = []
    for _, nkind, tm in solid_nodes:
        if len(tm.faces) == 0 or nkind == "glass":
            continue
        fn = tm.face_normals
        hm = np.abs(fn[:, 1]) > 0.70
        if np.any(hm):
            for t in tm.vertices[tm.faces[hm]]:
                q = Polygon([(float(t[0, 0]), float(t[0, 2])), (float(t[1, 0]), float(t[1, 2])), (float(t[2, 0]), float(t[2, 2]))]).buffer(0)
                if isinstance(q, Polygon) and q.area > 1e-4:
                    cov_h_polys.append(q)

    excl_parts: list[Any] = []
    if cov_h_polys:
        excl_parts.append(_clean_shapely(unary_union(cov_h_polys), 0.01).buffer(0.03, join_style=2))
    if S_base is not None and not S_base.is_empty:
        excl_parts.append(S_base.buffer(0.02, join_style=2))
    if stair_zone is not None and not stair_zone.is_empty:
        excl_parts.append(stair_zone.buffer(0.50, join_style=2))
    cov_horiz = _clean_shapely(unary_union(excl_parts), 0.0) if excl_parts else Polygon()

    floor_supp_mans: list[m3d.Manifold] = []
    max_deck_y = raw.floor_y + 0.55

    # Recover ONLY wide, solid walkable exterior balconies & terraces (no thin strips or vertical triangle buffering)
    h_idx = np.where(keep_non_glass & (np.abs(unit_n[:, 1]) > 0.85))[0]
    by_ytop: dict[float, list[Polygon]] = defaultdict(list)
    for fi in h_idx:
        yt = round(round((float(yc[fi]) if unit_n[fi, 1] > 0 else float(yc[fi]) + 0.25) / 0.05) * 0.05, 3)
        if yt < raw.slab_bottom_y + 0.15 or yt > max_deck_y:
            continue
        f = fa[fi]
        p = Polygon([(float(pos[f[0], 0]), float(pos[f[0], 2])), (float(pos[f[1], 0]), float(pos[f[1], 2])), (float(pos[f[2], 0]), float(pos[f[2], 2]))]).buffer(0)
        if not isinstance(p, Polygon) or p.area < 0.01:
            continue
        diff = p if cov_horiz.is_empty else p.difference(cov_horiz)
        for dp in _iter_polygons(diff):
            if dp.area >= 0.02:
                by_ytop[yt].append(dp)

    for y_top in sorted(by_ytop.keys(), reverse=True):
        u = _clean_shapely(unary_union(by_ytop[y_top]), 0.01)
        if not cov_horiz.is_empty:
            u = _clean_shapely(u.difference(cov_horiz), 0.004)
        for p in _iter_polygons(u):
            p_s = _regularize_polygon(p, 0.01).simplify(0.01, preserve_topology=True)
            if p_s.is_empty or p_s.area < 0.80 or p_s.buffer(-0.20, join_style=2).is_empty:
                continue
            if y_top <= raw.floor_y + 0.06:
                y_bot = min(float(raw.slab_bottom_y), y_top - 0.15)
            else:
                y_bot = min(float(raw.floor_y), y_top - 0.15)
            m = geom_to_manifold(p_s, y_bot, y_top)
            if m is None:
                continue
            tm = manifold_to_trimesh(m)
            if not tm.is_watertight or float(tm.volume) <= 1e-4 or _trimesh_min_altitude_mm(tm) < 1.0:
                continue
            cov_horiz = _clean_shapely(unary_union([cov_horiz, p_s.buffer(0.04, join_style=2)]), 0.0)
            floor_supp_mans.append(m)

    if not floor_supp_mans:
        return []
    return _fuse_manifold_list("Floor_Deck_Supp", "floor_deck", floor_supp_mans)


def run_solid_rebuild(
    obj_path: Path,
    out_dir: Path,
    *,
    mtl_path: Path | None = None,
    textures_dir: Path | None = None,
    overrides_path: Path | None = None,
    raw_ref_obj: Path | None = None,
    raw_ref_cache: dict[str, Any] | None = None,
    low_cut_m: float = 1.25,
    plinth_m: float = 0.04,
    column_min_width_m: float = 0.56,
    export_glb: bool = True,
) -> RebuildReport:
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = load_raw_floor_obj(obj_path, mtl_path=mtl_path)

    if textures_dir is None:
        textures_dir = _find_textures_dir(obj_path, raw_ref_obj)

    sl = _extract_structural_slices(raw)
    S_base = sl["S_base"]
    S_mid = sl["S_mid"]
    floor_fp = sl["floor_fp"]
    bot_fp = sl["bot_fp"]
    stair_clusters = sl["stair_clusters"]
    stair_steps = sl["stair_steps"]
    lintel_kept = sl["lintel_kept"]
    S_high_wall = sl["S_high_wall"]

    # Optional Hybrid v1 + RAW completeness recovery: rescue severe v1 corruption or missing walls/floor/stairs/facades
    ref_raw: RawFloorMesh | None = None
    stair_raw_source = raw
    raw_recovery: dict[str, Any] = {
        "enabled": False,
        "used_raw_structural_fallback": False,
        "recovered_wall_m2": 0.0,
        "recovered_floor_m2": 0.0,
        "recovered_stairs": False,
        "facade_nodes_from_raw": [],
        "recovered_glass_from_raw": False,
    }
    if raw_ref_obj is not None and raw_ref_obj.is_file() and raw_ref_obj.resolve() != obj_path.resolve():
        cache_entry = raw_ref_cache.get(str(raw_ref_obj)) if raw_ref_cache is not None else None
        if cache_entry is None:
            cand_ref = load_raw_floor_obj(raw_ref_obj)
            cand_sl = _extract_structural_slices(cand_ref)
            cache_entry = {"ref_raw": cand_ref, "ref_sl": cand_sl}
            if raw_ref_cache is not None:
                raw_ref_cache[str(raw_ref_obj)] = cache_entry
        cand_ref = cache_entry["ref_raw"]
        src_c = 0.5 * (raw.positions.min(axis=0) + raw.positions.max(axis=0))
        ref_c = 0.5 * (cand_ref.positions.min(axis=0) + cand_ref.positions.max(axis=0))
        if float(np.linalg.norm(src_c - ref_c)) <= 25.0 or len(raw.faces) < 100:
            ref_raw = cand_ref
            raw_recovery["enabled"] = True
            ref_sl = cache_entry["ref_sl"]
            v1_fl_a = float(floor_fp.area) if not floor_fp.is_empty else 0.0
            ref_fl_a = float(ref_sl["floor_fp"].area) if not ref_sl["floor_fp"].is_empty else 0.0
            v1_w_a = float(S_base.area) if not S_base.is_empty else 0.0
            ref_w_a = float(ref_sl["S_base"].area) if not ref_sl["S_base"].is_empty else 0.0
            v1_missing_floor = ref_fl_a >= 20.0 and v1_fl_a < 0.70 * ref_fl_a
            v1_missing_walls = ref_w_a >= 5.0 and v1_w_a < 0.60 * ref_w_a
            v1_floor_y_degraded = abs(raw.floor_y - ref_raw.floor_y) > 0.25 and (
                (ref_fl_a >= 20.0 and v1_fl_a < 0.85 * ref_fl_a)
                or (ref_w_a >= 5.0 and v1_w_a < 0.80 * ref_w_a)
            )
            if v1_missing_floor or v1_missing_walls or v1_floor_y_degraded:
                raw = ref_raw
                stair_raw_source = ref_raw
                sl = ref_sl
                S_base = sl["S_base"]
                S_mid = sl["S_mid"]
                floor_fp = sl["floor_fp"]
                bot_fp = sl["bot_fp"]
                stair_clusters = sl["stair_clusters"]
                stair_steps = sl["stair_steps"]
                lintel_kept = sl["lintel_kept"]
                S_high_wall = sl["S_high_wall"]
                raw_recovery["used_raw_structural_fallback"] = True
            else:
                # Targeted recovery of missing walls, floor slabs, headers, and stairs culled by v1
                missing_w = _clean_shapely(ref_sl["S_base"].difference(S_base.buffer(0.05, join_style=2)), 0.005)
                kept_missing_w = [
                    p for p in _iter_polygons(missing_w)
                    if p.area >= 0.40 and not p.buffer(-0.10, join_style=2).is_empty
                ]
                mw_u_cand = unary_union(kept_missing_w) if kept_missing_w else Polygon()
                if not mw_u_cand.is_empty and float(mw_u_cand.area) >= 0.80:
                    mw_u = mw_u_cand
                    raw_recovery["recovered_wall_m2"] = round(float(mw_u.area), 2)
                    S_base = _bridge_narrow_wall_gaps(
                        _fill_small_holes(_clean_shapely(_safe_unary_union([S_base, mw_u]), 0.062), 0.35)
                    )
                    mw_mid = _clean_shapely(ref_sl["S_mid"].intersection(mw_u.buffer(0.08, join_style=2)), 0.004)
                    if not mw_mid.is_empty:
                        S_mid = _fill_small_holes(_clean_shapely(unary_union([S_mid, mw_mid]), 0.005).intersection(S_base), 0.35)
                    mw_hi = _clean_shapely(ref_sl["S_high_wall"].intersection(mw_u.buffer(0.15, join_style=2)), 0.004)
                    if not mw_hi.is_empty:
                        S_high_wall = _clean_shapely(unary_union([S_high_wall, mw_hi]), 0.004)
                    mw_lin = _clean_shapely(ref_sl["lintel_kept"].intersection(mw_u.buffer(1.45, join_style=2)), 0.004)
                    if not mw_lin.is_empty:
                        lintel_kept = _clean_shapely(unary_union([lintel_kept, mw_lin]), 0.004)

                missing_fl = _clean_shapely(ref_sl["floor_fp"].difference(floor_fp.buffer(0.05, join_style=2)), 0.005)
                desc_u = (
                    unary_union([p for _, yr, p in stair_steps if yr < raw.floor_y - 0.04]).buffer(0.05, join_style=2)
                    if stair_steps
                    else Polygon()
                )
                if not desc_u.is_empty and not missing_fl.is_empty:
                    missing_fl = _clean_shapely(missing_fl.difference(desc_u), 0.005)
                kept_missing_fl = [p for p in _iter_polygons(missing_fl) if p.area >= 0.25]
                if kept_missing_fl:
                    mf_u = unary_union(kept_missing_fl)
                    raw_recovery["recovered_floor_m2"] = round(float(mf_u.area), 2)
                    floor_fp = _clean_shapely(unary_union([floor_fp, mf_u]), 0.008)

                if not stair_clusters and ref_sl["stair_clusters"]:
                    stair_clusters = ref_sl["stair_clusters"]
                    stair_steps = ref_sl["stair_steps"]
                    stair_raw_source = ref_raw
                    raw_recovery["recovered_stairs"] = True

    S_base, S_mid = _apply_overrides_2d(S_base, S_mid, overrides_path)
    pos, fa, mats, fmats = sl["pos"], sl["fa"], sl["mats"], sl["fmats"]
    unit_n, lens, keep_struct = sl["unit_n"], sl["lens"], sl["keep_struct"]

    # Align cutaway cleanly to sill_y (above baseboard) so __Lower stays flat without sill pockets
    y_cut = min(raw.floor_y + low_cut_m, max(raw.floor_y + 0.95, raw.sill_y))

    # Extract Stairwell Railings + Slanted Concrete Spines BEFORE wall splitting so spines aren't duplicated as boxy pillars
    parapet_nodes: list[tuple[str, str, trimesh.Trimesh]] = []
    spine_claim_boxes: list[Polygon] = []
    stair_nodes_list: list[tuple[str, str, trimesh.Trimesh]] = []
    if stair_clusters:
        y_stair_split = y_cut + 0.25
        desc_union = unary_union([sp for _, yr, sp in stair_steps if yr < raw.floor_y - 0.04])
        emitted_slabs: set[tuple[str, float, float, str]] = set()

        def _fuse_stair_tier(span_map: dict[tuple[float, float], list[Any]]) -> trimesh.Trimesh | None:
            parts: list[m3d.Manifold] = []
            for (yb, yt), plist in sorted(span_map.items()):
                if yt - yb < 0.02:
                    continue
                u = _clean_shapely(unary_union(plist), 0.008)
                for p_s in _iter_polygons(u):
                    m_st = geom_to_manifold(p_s, yb, yt)
                    if m_st is not None:
                        parts.append(m_st)
            if not parts:
                return None
            fused = m3d.Manifold.batch_boolean(parts, m3d.OpType.Add) if len(parts) > 1 else parts[0]
            return manifold_to_trimesh(fused, max_simplify_tol=0.008)

        for ci, comp_poly, csteps in stair_clusters:
            norm_steps: list[tuple[float, Any]] = []
            for _, yr, sp in csteps:
                if _is_clean_angled_tread(sp) and _count_non_ortho_edges(sp) > 0:
                    sp_r = sp
                else:
                    sp_r = _clean_shapely(_regularize_polygon(sp, 0.01), 0.008)
                if not sp_r.is_empty:
                    norm_steps.append((round(float(yr), 3), sp_r))
            lo_by_span: dict[tuple[float, float], list[Any]] = defaultdict(list)
            hi_by_span: dict[tuple[float, float], list[Any]] = defaultdict(list)

            for y_top, sp_r in norm_steps:
                if y_top < raw.floor_y - 0.04:
                    y_bot = round(float(raw.slab_bottom_y), 3)
                    lo_by_span[(y_bot, y_top)].append(sp_r)
                else:
                    if y_top <= raw.floor_y + 1.05 and (desc_union.is_empty or not desc_union.intersects(sp_r)):
                        y_bot = round(float(raw.floor_y), 3)
                    else:
                        y_bot = round(
                            max(float(raw.floor_y) if y_top > raw.floor_y + 0.08 else float(raw.slab_bottom_y), y_top - 0.30),
                            3,
                        )
                        sp_buf = sp_r.buffer(0.15, join_style=2)
                        adj_lowers = [
                            yo for yo, so in norm_steps
                            if (y_top - 0.55) <= yo <= (y_top - 0.28) and sp_buf.intersects(so)
                        ]
                        if adj_lowers:
                            y_bot = round(max(float(raw.floor_y), min(y_bot, max(adj_lowers) - 0.02)), 3)
                    if y_top <= y_stair_split:
                        lo_by_span[(y_bot, y_top)].append(sp_r)
                    else:
                        hi_by_span[(y_bot, y_top)].append(sp_r)

            if (tm_lo_st := _fuse_stair_tier(lo_by_span)) is not None:
                stair_nodes_list.append((f"Stairs_{ci:02d}", "stairs", tm_lo_st))
            if (tm_hi_st := _fuse_stair_tier(hi_by_span)) is not None:
                stair_nodes_list.append((f"Stairs_Upper_{ci:02d}", "stairs_upper", tm_hi_st))

        # Build lower solid support footprint so cutaway lower parapets never hang floating over empty stairwell pits
        lower_stair_polys: list[Polygon] = [
            Polygon(tm_st.vertices[f][:, [0, 2]]).buffer(0)
            for nm_st, kd_st, tm_st in stair_nodes_list
            if kd_st == "stairs"
            for f in tm_st.faces[tm_st.face_normals[:, 1] > 0.85]
        ]
        lower_support_xz = _clean_shapely(unary_union([floor_fp] + [p for p in lower_stair_polys if p.area > 1e-4]).buffer(0.22, join_style=2), 0.005)

        # Extract parapets from largest stair cluster down so tiny auxiliary flights don't fracture continuous U-parapets
        parapet_by_ci: list[tuple[int, str, str, trimesh.Trimesh]] = []
        for ci, comp_poly, _ in sorted(stair_clusters, key=lambda it: -it[1].area):
            roi_poly = unary_union(
                [comp_poly] + [cp for oci, cp, _ in stair_clusters if oci != ci and comp_poly.distance(cp) <= 1.2]
            )
            tm_lo_p, tm_hi_p, sp_boxes = _extract_slanted_stair_parapets(
                stair_raw_source, roi_poly, S_base, y_stair_split, emitted_slabs=emitted_slabs, lower_support_xz=lower_support_xz
            )
            spine_claim_boxes.extend(sp_boxes)
            if tm_lo_p is not None:
                parapet_by_ci.append((ci, f"Stairs_Parapet_{ci:02d}__Lower", "parapet", tm_lo_p))
            if tm_hi_p is not None:
                parapet_by_ci.append((ci, f"Stairs_Parapet_{ci:02d}__Upper", "parapet", tm_hi_p))
        parapet_by_ci.sort(key=lambda item: (item[0], item[1]))
        parapet_nodes.extend((nm, kd, tm_p) for _, nm, kd, tm_p in parapet_by_ci)

    if spine_claim_boxes:
        claim_u = _clean_shapely(unary_union(spine_claim_boxes), 0.004)
        S_base = _bridge_narrow_wall_gaps(_clean_shapely(S_base.difference(claim_u), 0.004))
        S_mid = _clean_shapely(S_mid.difference(claim_u), 0.004)
        S_high_wall = _clean_shapely(S_high_wall.difference(claim_u), 0.004)
        lintel_kept = _clean_shapely(lintel_kept.difference(claim_u), 0.004)

    columns, wall_groups = _separate_columns_and_split_walls(
        S_base, S_mid, floor_fp, column_min_width_m=column_min_width_m
    )

    # ------------------------------------------------- Watertight Manifold Assembly
    solid_nodes: list[tuple[str, str, trimesh.Trimesh]] = []  # (node_name, semantic_kind, watertight_trimesh)

    # 1. Floor_Slab (+ raised steps extruded cleanly via manifold3d)
    floor_fp_s = _clean_shapely(
        floor_fp.buffer(0.04, join_style=2).buffer(-0.08, join_style=2).buffer(0.04, join_style=2),
        0.0,
    )
    floor_fp_s = _clean_shapely(
        unary_union([_regularize_polygon(p, 0.05).simplify(0.04, preserve_topology=True) for p in _iter_polygons(floor_fp_s) if not p.is_empty]),
        0.0,
    )
    slab_tms: list[trimesh.Trimesh] = []
    pit_polys: list[Any] = []
    for fp_poly in _iter_polygons(floor_fp_s):
        if (m_fp := geom_to_manifold(fp_poly, raw.slab_bottom_y, raw.floor_y)) is not None:
            slab_tms.append(manifold_to_trimesh(m_fp))
        for h in fp_poly.interiors:
            hole_poly = Polygon(h).buffer(-0.002, join_style=2)
            for hp in _iter_polygons(hole_poly):
                if hp.area >= 0.15:
                    pit_polys.append(hp)
    if not bot_fp.is_empty:
        bot_open = _clean_shapely(bot_fp.difference(floor_fp_s.buffer(0.005, join_style=2)), 0.008)
        for bp in _iter_polygons(bot_open):
            if bp.area >= 0.25 and not bp.buffer(-0.10, join_style=2).is_empty:
                pit_polys.append(bp)
    if pit_polys:
        pit_cover = _clean_shapely(unary_union(pit_polys), 0.012)
        for hp in _iter_polygons(pit_cover):
            hp_r = _regularize_polygon(hp, 0.01).simplify(0.015, preserve_topology=True)
            if not hp_r.is_empty and hp_r.area >= 0.25 and not hp_r.buffer(-0.08, join_style=2).is_empty:
                if (m_pit := geom_to_manifold(hp_r, raw.slab_bottom_y - 0.12, raw.slab_bottom_y - 0.002)) is not None:
                    slab_tms.append(manifold_to_trimesh(m_pit))
    for ry, rp in raw.raised_levels:
        rp_clean = _clean_shapely(
            unary_union([_regularize_polygon(p, 0.01).simplify(0.015, preserve_topology=True) for p in _iter_polygons(rp) if not p.is_empty]).intersection(
                floor_fp_s.buffer(-0.005, join_style=2)
            ),
            0.005,
        )
        for rp_poly in _iter_polygons(rp_clean):
            if (m_rt := geom_to_manifold(rp_poly, raw.floor_y, ry)) is not None:
                slab_tms.append(manifold_to_trimesh(m_rt))

    # Recover split-level decks bridging an open void (0 floor_y slab underneath, e.g. MAIN 2F South deck)
    if not floor_fp_s.is_empty:
        r_pos, r_fa, r_mats, r_fmats = raw.positions, raw.faces, raw.materials, raw.face_mats
        rp0, rp1, rp2 = r_pos[r_fa[:, 0]], r_pos[r_fa[:, 1]], r_pos[r_fa[:, 2]]
        r_cr = np.cross(rp1 - rp0, rp2 - rp0)
        r_lens = np.linalg.norm(r_cr, axis=1)
        r_un = r_cr / np.maximum(r_lens[:, None], 1e-12)
        r_areas = 0.5 * r_lens
        r_yc = r_pos[r_fa].mean(axis=1)[:, 1]
        r_xc = r_pos[r_fa].mean(axis=1)[:, 0]
        r_zc = r_pos[r_fa].mean(axis=1)[:, 2]
        deck_keep = np.array([r_mats[m].category in ("floor_tile", "stair_mat", "structural") for m in r_fmats])
        up_deck = deck_keep & (r_un[:, 1] > 0.85) & (r_yc >= raw.floor_y + 0.50) & (r_yc <= raw.ceil_y - 0.80)
        dn_deck = deck_keep & (r_un[:, 1] < -0.85) & (r_yc >= raw.floor_y + 0.05) & (r_yc <= raw.ceil_y - 0.90)
        if up_deck.any():
            decks_by_y: dict[float, list[Any]] = defaultdict(list)
            for f, yy in zip(r_fa[up_deck], r_yc[up_deck]):
                yr = round(round(float(yy) / 0.05) * 0.05, 3)
                dp = Polygon(r_pos[f][:, [0, 2]]).buffer(0)
                if dp.area > 1e-4:
                    decks_by_y[yr].append(dp)
            slab_env = floor_fp_s.buffer(0.05, join_style=2)
            conn_env = floor_fp_s.buffer(2.0, join_style=2)
            dn_idxs = np.where(dn_deck)[0]
            for yr, plist in sorted(decks_by_y.items()):
                du = _clean_shapely(unary_union(plist).difference(slab_env), 0.01)
                for dp in _iter_polygons(du):
                    dp_c = _clean_shapely(_regularize_polygon(dp, 0.02).simplify(0.02, preserve_topology=True), 0.005)
                    if dp_c.is_empty or dp_c.area < 4.0:
                        continue
                    bx0, bz0, bx1, bz1 = dp_c.bounds
                    if min(bx1 - bx0, bz1 - bz0) < 1.5 or not conn_env.intersects(dp_c):
                        continue
                    y_bot = round(max(float(raw.slab_bottom_y), yr - 1.00), 3)
                    if len(dn_idxs) > 0:
                        dp_buf = dp_c.buffer(0.20, join_style=2)
                        bot_votes: dict[float, float] = defaultdict(float)
                        for di in dn_idxs:
                            dy = float(r_yc[di])
                            if (yr - 1.50) <= dy <= (yr - 0.15) and dp_buf.contains(Point(float(r_xc[di]), float(r_zc[di]))):
                                bot_votes[round(round(dy / 0.05) * 0.05, 3)] += float(r_areas[di])
                        if bot_votes:
                            y_bot = max(bot_votes.items(), key=lambda kv: kv[1])[0]
                    for dp_part in _iter_polygons(dp_c):
                        if (m_dk := geom_to_manifold(dp_part, y_bot, yr)) is not None:
                            slab_tms.append(manifold_to_trimesh(m_dk))

    if slab_tms:
        comb_slab = trimesh.util.concatenate(slab_tms) if len(slab_tms) > 1 else slab_tms[0]
        solid_nodes.append(("Floor_Slab", "floor", comb_slab))

    # 2. Per-cluster Stairs + Real Stairwell Parapets/Balustrades
    solid_nodes.extend(stair_nodes_list)
    solid_nodes.extend(parapet_nodes)

    # 3. Tiered Solid Prisms (__Plinth, __Lower, __Upper) for every Column & Wall
    y_plinth_top = raw.floor_y + plinth_m

    y_bb_cut = raw.floor_y + raw.baseboard_h

    def _add_tiered_solid(gname: str, kind: str, p_base: Any, p_mid: Any) -> None:
        # __Plinth: flush 4 cm solid footprint trace
        if (m_plinth := geom_to_manifold(p_base, raw.floor_y, y_plinth_top)) is not None:
            solid_nodes.append((f"{gname}__Plinth", kind, manifold_to_trimesh(m_plinth)))

        # __Lower: [y_plinth_top .. y_cut] uniform solid wall base (zero recessed railing/sill pockets)
        if (m_lo := geom_to_manifold(p_base, y_plinth_top, y_cut)) is not None:
            solid_nodes.append((f"{gname}__Lower", kind, _slice_trimesh_at_y(manifold_to_trimesh(m_lo), y_bb_cut)))

        # __Upper: [y_cut .. ceil_y] respecting window openings & wall headers; standing mid-height walls never chop at lintel_y
        hi_hdr = _clean_shapely(p_base.intersection(S_high_wall.buffer(0.02, join_style=2)), 0.002)
        up_top = _clean_shapely(unary_union([p_mid, hi_hdr]), 0.002)
        up_top_eff = up_top if not up_top.is_empty else p_base
        m_hi1 = geom_to_manifold(p_mid, y_cut, raw.ceil_y)
        hdr_extra = (
            _clean_shapely(up_top_eff.difference(p_mid), 0.006)
            if not p_mid.is_empty
            else up_top_eff
        )
        # Overlap hdr_extra cleanly 1.5cm into up_top_eff so boolean union avoids sub-mm corner boundary slivers
        hdr_solid = (
            _clean_shapely(hdr_extra.buffer(0.015, join_style=2).intersection(up_top_eff), 0.004)
            if (not hdr_extra.is_empty and hdr_extra.area >= 0.008)
            else Polygon()
        )
        m_hi2 = (
            geom_to_manifold(hdr_solid if not hdr_solid.is_empty else hdr_extra, raw.lintel_y, raw.ceil_y)
            if (not hdr_extra.is_empty and hdr_extra.area >= 0.008 and raw.lintel_y < raw.ceil_y - 0.02)
            else None
        )
        parts_hi = [m for m in (m_hi1, m_hi2) if m is not None]
        if parts_hi:
            m_hi = m3d.Manifold.batch_boolean(parts_hi, m3d.OpType.Add) if len(parts_hi) > 1 else parts_hi[0]
            tm_hi = _clean_trimesh_slivers(manifold_to_trimesh(m_hi))
            if len(parts_hi) > 1 and _trimesh_min_altitude_mm(tm_hi) < 1.0:
                best_tm, best_alt = tm_hi, _trimesh_min_altitude_mm(tm_hi)
                for grid_m, simp_m in ((0.01, 0.01), (0.01, 0.02), (0.02, 0.02), (0.02, 0.04)):
                    p_mid_c = (
                        _clean_shapely(set_precision(p_mid.simplify(simp_m, preserve_topology=True), grid_m), 0.004)
                        if not p_mid.is_empty
                        else Polygon()
                    )
                    hi_hdr_c = (
                        _clean_shapely(set_precision(hi_hdr.simplify(simp_m, preserve_topology=True), grid_m), 0.004)
                        if not hi_hdr.is_empty
                        else Polygon()
                    )
                    up_top_c = _clean_shapely(set_precision(unary_union([p_mid_c, hi_hdr_c]), grid_m), 0.004)
                    if up_top_c.is_empty:
                        up_top_c = _clean_shapely(set_precision(p_base.simplify(simp_m, preserve_topology=True), grid_m), 0.004)
                    cands_m: list[m3d.Manifold] = []
                    ma = geom_to_manifold(p_mid_c, y_cut, min(raw.lintel_y, raw.ceil_y))
                    mb = geom_to_manifold(up_top_c, raw.lintel_y, raw.ceil_y) if raw.lintel_y < raw.ceil_y - 0.02 else None
                    if ma is not None and mb is not None:
                        cands_m.append(m3d.Manifold.batch_boolean([ma, mb], m3d.OpType.Add))
                    elif ma is not None:
                        cands_m.append(ma)
                    elif mb is not None:
                        cands_m.append(mb)
                    mc1 = geom_to_manifold(p_mid_c, y_cut, raw.ceil_y)
                    mc2 = geom_to_manifold(up_top_c, raw.lintel_y, raw.ceil_y) if raw.lintel_y < raw.ceil_y - 0.02 else None
                    if mc1 is not None and mc2 is not None:
                        cands_m.append(m3d.Manifold.batch_boolean([mc1, mc2], m3d.OpType.Add))
                    for m_cand in cands_m:
                        tm_cand = _clean_trimesh_slivers(manifold_to_trimesh(m_cand))
                        if tm_cand.is_watertight and float(tm_cand.volume) > 0.0:
                            alt_c = _trimesh_min_altitude_mm(tm_cand)
                            if alt_c > best_alt:
                                best_tm, best_alt = tm_cand, alt_c
                            if best_alt >= 1.0:
                                break
                    if best_alt >= 1.0:
                        break
                tm_hi = best_tm
            solid_nodes.append((f"{gname}__Upper", kind, tm_hi))

    for cname, cpoly in columns:
        _add_tiered_solid(cname, "column", cpoly, _align_mid_to_base(cpoly, S_mid))

    for wname, wkind, w_base, w_mid in wall_groups:
        _add_tiered_solid(wname, wkind, w_base, w_mid)

    # 4. Glass_Openings: thin solid panes inside real window openings verified by raw glass triangles (with RAW fallback)
    glass_tm = _extract_glass_mesh(raw, S_base, S_mid, y_cut)
    if ref_raw is not None:
        ref_glass_tm = _extract_glass_mesh(ref_raw, S_base, S_mid, y_cut)
        if ref_glass_tm is not None and (glass_tm is None or float(ref_glass_tm.area) > float(glass_tm.area) * 1.35):
            glass_tm = ref_glass_tm
            raw_recovery["recovered_glass_from_raw"] = True
    if glass_tm is not None:
        solid_nodes.append(("Glass_Openings", "glass", glass_tm))

    # 5. OverheadBeams_And_Lintels: solid header lintels above doors/windows
    if not lintel_kept.is_empty:
        ov_man = geom_to_manifold(lintel_kept, raw.lintel_y, raw.ceil_y)
        if ov_man is not None:
            solid_nodes.append(("OverheadBeams_And_Lintels", "overhead", manifold_to_trimesh(ov_man)))

    # 6. Facade_Ext_{W,E,N,S} & Facade_Canopy_{W,E,N,S}: complete exterior facade & canopies (v1 + RAW guard)
    v1_fac_map = {nname: (nkind, tm) for nname, nkind, tm in _extract_exterior_facade_meshes(raw, S_base, floor_fp)}
    ref_facade_nodes: set[str] = set()
    if ref_raw is not None:
        ref_fac_map = {nname: (nkind, tm) for nname, nkind, tm in _extract_exterior_facade_meshes(ref_raw, S_base, floor_fp)}
        for nname in sorted(set(v1_fac_map) | set(ref_fac_map)):
            v1_entry = v1_fac_map.get(nname)
            ref_entry = ref_fac_map.get(nname)
            if ref_entry is not None and (v1_entry is None or float(ref_entry[1].area) > float(v1_entry[1].area) * 1.05):
                solid_nodes.append((nname, ref_entry[0], ref_entry[1]))
                ref_facade_nodes.add(nname)
            elif v1_entry is not None:
                solid_nodes.append((nname, v1_entry[0], v1_entry[1]))
    else:
        for nname in sorted(v1_fac_map):
            nkind, tm = v1_fac_map[nname]
            solid_nodes.append((nname, nkind, tm))
    raw_recovery["facade_nodes_from_raw"] = sorted(ref_facade_nodes)

    # 7. Recover any remaining uncovered V2 wide horizontal balconies/terraces
    if raw.source_frame == "engine_v2_metres_zup":
        extra_v2_nodes = _recover_uncovered_v2_solid_blocks(
            raw, solid_nodes, floor_fp, S_base, y_cut, stair_zone=sl.get("stair_zone")
        )
        solid_nodes.extend(extra_v2_nodes)
        raw_recovery["recovered_v2_extra_nodes"] = [n[0] for n in extra_v2_nodes]

    # ------------------------------------------------- Hard Watertight Audit BEFORE Export
    audit_nodes: list[dict[str, Any]] = []
    passed = True
    for idx, (nname, nkind, tm) in enumerate(solid_nodes):
        if nkind in ("stairs", "stairs_upper"):
            tm = _clean_trimesh_slivers(tm, max_simplify_tol=0.008)
        else:
            tm = _clean_trimesh_slivers(tm)
        solid_nodes[idx] = (nname, nkind, tm)
        edges = tm.edges_sorted
        unique_e, counts_e = np.unique(edges, axis=0, return_counts=True)
        open_e = int((counts_e == 1).sum())
        nonman_e = int((counts_e > 2).sum())
        vol = float(tm.volume)
        p_t = tm.vertices[tm.faces]
        elens = np.stack([
            np.linalg.norm(p_t[:, 1] - p_t[:, 0], axis=1),
            np.linalg.norm(p_t[:, 2] - p_t[:, 1], axis=1),
            np.linalg.norm(p_t[:, 0] - p_t[:, 2], axis=1),
        ], axis=1)
        areas_t = 0.5 * np.linalg.norm(np.cross(p_t[:, 1] - p_t[:, 0], p_t[:, 2] - p_t[:, 0]), axis=1)
        zero_tris = int((areas_t <= 1e-10).sum())
        max_e = np.maximum(elens.max(axis=1), 1e-9)
        min_alt_mm = float((2.0 * areas_t / max_e).min() * 1000.0) if len(areas_t) else 0.0
        ok = (open_e == 0) and (nonman_e == 0) and (vol > 0.0) and (zero_tris == 0) and (min_alt_mm >= 1.0)
        if not ok:
            passed = False
        audit_nodes.append({
            "node": nname,
            "kind": nkind,
            "tris": int(len(tm.faces)),
            "open_edges": open_e,
            "nonmanifold_edges": nonman_e,
            "signed_volume": round(vol, 5),
            "zero_area": zero_tris,
            "min_altitude_mm": round(min_alt_mm, 2),
            "watertight": bool(tm.is_watertight),
            "passed": ok,
        })

    # Check zero unintended narrow gaps (0.5mm .. 12cm) between wall/column pieces
    piece_list: list[tuple[str, Polygon]] = [(cname, cpoly) for cname, cpoly in columns] + [
        (wname, w_base) for wname, _, w_base, _ in wall_groups
    ]
    narrow_gap_pairs: list[dict[str, Any]] = []
    for i in range(len(piece_list)):
        na, pa = piece_list[i]
        for j in range(i + 1, len(piece_list)):
            nb, pb = piece_list[j]
            d = float(pa.distance(pb))
            if 0.0005 < d < 0.12:
                narrow_gap_pairs.append({"a": na, "b": nb, "gap_m": round(d, 4)})
    if narrow_gap_pairs:
        passed = False
    # ------------------------------------------------- Material Setup & GLB/OBJ Export
    mat_defs, raw_to_key, key_to_cat = _build_raw_pbr_palette(
        raw, textures_dir, extra_materials=(ref_raw.materials if ref_raw is not None else None)
    )
    raw_fc = pos[fa].mean(axis=1)
    raw_areas = 0.5 * lens
    valid_raw_idx = np.where(keep_struct & np.array([m in raw_to_key for m in fmats]))[0]
    raw_up_idx = valid_raw_idx[unit_n[valid_raw_idx, 1] > 0.70]
    raw_slanted_up_idx = valid_raw_idx[unit_n[valid_raw_idx, 1] > 0.15]
    raw_vert_idx = valid_raw_idx[np.abs(unit_n[valid_raw_idx, 1]) <= 0.70]

    raw_up_pts = raw_fc[raw_up_idx]
    raw_up_keys = [raw_to_key[fmats[i]] for i in raw_up_idx]
    raw_up_cats = np.asarray([key_to_cat[k] for k in raw_up_keys], dtype=object)
    raw_up_areas = raw_areas[raw_up_idx]

    raw_slanted_up_pts = raw_fc[raw_slanted_up_idx]
    raw_slanted_up_keys = [raw_to_key[fmats[i]] for i in raw_slanted_up_idx]
    raw_slanted_up_areas = raw_areas[raw_slanted_up_idx]

    lt_raw_idx = np.where(np.array([mats[m].category == "littletiles_trim" and m in raw_to_key for m in fmats]))[0]
    raw_lt_pts = raw_fc[lt_raw_idx]
    raw_lt_keys = [raw_to_key[fmats[i]] for i in lt_raw_idx]
    raw_lt_areas = raw_areas[lt_raw_idx]
    dom_lt_key = _area_vote_key(raw_lt_keys, raw_lt_areas, np.ones(len(lt_raw_idx), dtype=bool), "fallback_wall") if len(lt_raw_idx) > 0 else "fallback_wall"

    ref_lt_pts, ref_lt_keys, ref_lt_areas, ref_dom_lt_key = raw_lt_pts, raw_lt_keys, raw_lt_areas, dom_lt_key
    if ref_raw is not None and ref_facade_nodes:
        rp0, rp1, rp2 = ref_raw.positions[ref_raw.faces[:, 0]], ref_raw.positions[ref_raw.faces[:, 1]], ref_raw.positions[ref_raw.faces[:, 2]]
        ref_areas = 0.5 * np.linalg.norm(np.cross(rp1 - rp0, rp2 - rp0), axis=1)
        ref_fc = ref_raw.positions[ref_raw.faces].mean(axis=1)
        rlt_idx = np.where(np.array([ref_raw.materials[m].category == "littletiles_trim" and m in raw_to_key for m in ref_raw.face_mats]))[0]
        if len(rlt_idx) > 0:
            ref_lt_pts = ref_fc[rlt_idx]
            ref_lt_keys = [raw_to_key[ref_raw.face_mats[i]] for i in rlt_idx]
            ref_lt_areas = ref_areas[rlt_idx]
            ref_dom_lt_key = _area_vote_key(ref_lt_keys, ref_lt_areas, np.ones(len(rlt_idx), dtype=bool), dom_lt_key)

    raw_vert_pts = raw_fc[raw_vert_idx]
    rn_xz = unit_n[raw_vert_idx][:, [0, 2]] if len(raw_vert_idx) > 0 else np.zeros((0, 2), dtype=np.float64)
    rn_len = np.maximum(np.linalg.norm(rn_xz, axis=1, keepdims=True), 1e-12) if len(raw_vert_idx) > 0 else np.zeros((0, 1), dtype=np.float64)
    raw_vert_n_xz = rn_xz / rn_len
    raw_vert_keys = [raw_to_key[fmats[i]] for i in raw_vert_idx]
    raw_vert_cats = np.asarray([key_to_cat[k] for k in raw_vert_keys], dtype=object)
    raw_vert_areas = raw_areas[raw_vert_idx]

    # Compute area-weighted per-floor dominant category keys
    up_floor_band = np.abs(raw_up_pts[:, 1] - raw.floor_y) <= 0.15 if len(raw_up_pts) > 0 else np.zeros(0, dtype=bool)
    up_no_metal = np.array([not _is_non_floor_metal_key(k) for k in raw_up_keys], dtype=bool) if len(raw_up_keys) > 0 else np.zeros(0, dtype=bool)
    dom_floor_top_key = _area_vote_key(
        raw_up_keys,
        raw_up_areas,
        up_floor_band & (raw_up_cats == "floor_tile") & up_no_metal,
        _area_vote_key(
            raw_up_keys,
            raw_up_areas,
            up_floor_band & ~np.isin(raw_up_cats, ("baseboard", "glass")) & up_no_metal,
            "fallback_floor",
        ),
    )

    slab_edge_band = (
        (raw_vert_pts[:, 1] >= raw.slab_bottom_y - 0.10) & (raw_vert_pts[:, 1] <= raw.floor_y + 0.10)
    ) if len(raw_vert_pts) > 0 else np.zeros(0, dtype=bool)
    slab_side_pref = np.array(
        [
            ("quartz_block_side" in k.lower())
            or (
                key_to_cat[k] == "stair_mat"
                and "iron_block" not in k.lower()
                and "metal_block" not in k.lower()
            )
            for k in raw_vert_keys
        ],
        dtype=bool,
    )
    dom_floor_side_key = _area_vote_key(
        raw_vert_keys,
        raw_vert_areas,
        slab_edge_band & slab_side_pref,
        dom_floor_top_key,
    )

    dom_baseboard_key: str | None = None
    if len(raw_vert_pts) > 0 and (raw_vert_cats == "baseboard").any():
        dom_baseboard_key = _area_vote_key(raw_vert_keys, raw_vert_areas, raw_vert_cats == "baseboard", "fallback_wall")

    wall_body_band = (raw_vert_pts[:, 1] > y_bb_cut + 0.05) if len(raw_vert_pts) > 0 else np.zeros(0, dtype=bool)
    dom_wall_key = _area_vote_key(
        raw_vert_keys,
        raw_vert_areas,
        wall_body_band & (raw_vert_cats == "structural"),
        "fallback_wall",
    )

    scene = trimesh.Scene()
    obj_lines = [f"# Solid Architectural Rebuild ({raw.source_frame})", "mtllib materials.mtl"]
    v_offset = 1
    vt_offset = 1
    used_mkeys: set[str] = set()
    group_list: list[dict[str, Any]] = []

    for nname, kind, tm in solid_nodes:
        is_plinth = nname.endswith("__Plinth")
        is_lower = nname.endswith("__Lower")
        tier_top = float(tm.vertices[:, 1].max())
        t_verts, t_faces = tm.vertices, tm.faces
        tp0, tp1, tp2 = t_verts[t_faces[:, 0]], t_verts[t_faces[:, 1]], t_verts[t_faces[:, 2]]
        t_cr = np.cross(tp1 - tp0, tp2 - tp0)
        t_fn = t_cr / np.maximum(np.linalg.norm(t_cr, axis=1, keepdims=True), 1e-12)
        t_fc = (tp0 + tp1 + tp2) / 3.0
        use_ref_lt = nname in ref_facade_nodes
        face_keys = _assign_clean_raw_materials(
            t_verts,
            t_faces,
            t_fc,
            t_fn,
            raw_up_pts,
            raw_up_keys,
            raw_up_cats,
            raw_up_areas,
            raw_vert_pts,
            raw_vert_n_xz,
            raw_vert_keys,
            raw_vert_cats,
            raw_vert_areas,
            key_to_cat,
            dom_floor_top_key,
            dom_floor_side_key,
            dom_baseboard_key,
            dom_wall_key,
            raw.floor_y,
            y_bb_cut,
            kind,
            is_plinth,
            is_lower,
            tier_top,
            raw_slanted_up_pts=raw_slanted_up_pts,
            raw_slanted_up_keys=raw_slanted_up_keys,
            raw_slanted_up_areas=raw_slanted_up_areas,
            raw_lt_pts=(ref_lt_pts if use_ref_lt else raw_lt_pts),
            raw_lt_keys=(ref_lt_keys if use_ref_lt else raw_lt_keys),
            raw_lt_areas=(ref_lt_areas if use_ref_lt else raw_lt_areas),
            dom_lt_key=(ref_dom_lt_key if use_ref_lt else dom_lt_key),
            forced_face_keys=tm.metadata.get("forced_face_keys"),
        )

        prims = _split_mesh_by_material_and_flat_uvs(tm, face_keys, mat_defs)
        single = len(prims) == 1
        obj_lines.append(f"g {nname}")
        for mkey, sub_tm in prims:
            used_mkeys.add(mkey)
            geom_name = nname if single else f"{nname}__{mkey}"
            if single:
                scene.add_geometry(sub_tm, node_name=nname, geom_name=geom_name)
            else:
                if nname not in scene.graph.nodes:
                    scene.graph.update(frame_to=nname, frame_from=scene.graph.base_frame)
                scene.add_geometry(sub_tm, node_name=geom_name, geom_name=geom_name, parent_node_name=nname)

            # Export textured vertices, UVs, and material assignment to Unity OBJ
            obj_lines.append(f"usemtl {mkey}")
            for vx, vy, vz in sub_tm.vertices:
                obj_lines.append(f"v {vx:.6f} {vy:.6f} {vz:.6f}")
            uvs = getattr(sub_tm.visual, "uv", None)
            if uvs is not None and len(uvs) == len(sub_tm.vertices):
                for uvx, uvy in uvs:
                    obj_lines.append(f"vt {float(uvx):.6f} {float(uvy):.6f}")
            else:
                for _ in range(len(sub_tm.vertices)):
                    obj_lines.append("vt 0.000000 0.000000")
            for i0, i1, i2 in sub_tm.faces:
                a, b, c = int(i0), int(i1), int(i2)
                obj_lines.append(
                    f"f {v_offset + a}/{vt_offset + a} {v_offset + b}/{vt_offset + b} {v_offset + c}/{vt_offset + c}"
                )
            v_offset += len(sub_tm.vertices)
            vt_offset += len(sub_tm.vertices)

        group_list.append({"node": nname, "kind": kind, "tris": int(len(tm.faces))})

    mtl_lines = ["# Solid Architectural Rebuild Materials"]
    tex_out_dir = out_dir / "textures"
    for mkey in sorted(used_mkeys):
        pbr = mat_defs[mkey]
        cf = getattr(pbr, "baseColorFactor", None)
        if cf is None:
            r, g, b, a = 0.85, 0.85, 0.82, 1.0
        else:
            r, g, b, a = (float(cf[0]) / 255.0, float(cf[1]) / 255.0, float(cf[2]) / 255.0, float(cf[3]) / 255.0)
        mtl_lines.append(f"newmtl {mkey}")
        mtl_lines.append(f"Kd {r:.4f} {g:.4f} {b:.4f}")
        mtl_lines.append(f"d {a:.4f}")
        mtl_lines.append("illum 2")
        btex = getattr(pbr, "baseColorTexture", None)
        if btex is not None:
            tex_out_dir.mkdir(parents=True, exist_ok=True)
            tex_file = tex_out_dir / f"{mkey}.png"
            btex.save(tex_file)
            mtl_lines.append(f"map_Kd textures/{mkey}.png")
    (out_dir / "materials.mtl").write_text("\n".join(mtl_lines) + "\n", encoding="utf-8")

    stem = obj_path.stem
    out_obj = out_dir / f"{stem}.solid_rebuild.unity.obj"
    out_obj.write_text("\n".join(obj_lines) + "\n", encoding="utf-8")

    out_glb: Path | None = None
    if export_glb:
        out_glb = out_dir / f"{stem}.solid_rebuild.glb"
        out_glb.write_bytes(scene.export(file_type="glb"))

    manifest = {
        "schema": "uc_solid_rebuild_v2",
        "source_obj": str(obj_path),
        "raw_ref_obj": str(raw_ref_obj) if raw_ref_obj is not None else None,
        "raw_recovery": raw_recovery,
        "source_frame": raw.source_frame,
        "elevations_m": {
            "slab_bottom_y": raw.slab_bottom_y,
            "floor_y": raw.floor_y,
            "baseboard_h": round(raw.baseboard_h, 3),
            "sill_y": round(raw.sill_y, 3),
            "lintel_y": round(raw.lintel_y, 3),
            "ceil_y": raw.ceil_y,
            "low_cut_m": low_cut_m,
            "plinth_m": plinth_m,
        },
        "counts": {
            "columns": len(columns),
            "wall_groups": len(wall_groups),
            "stair_steps": len(stair_steps),
            "total_nodes": len(solid_nodes),
            "total_tris": sum(len(t.faces) for _, _, t in solid_nodes),
        },
        "groups": group_list,
    }
    audit = {
        "passed": passed,
        "all_watertight": all(n["watertight"] for n in audit_nodes),
        "total_open_edges": sum(n["open_edges"] for n in audit_nodes),
        "total_nonmanifold_edges": sum(n["nonmanifold_edges"] for n in audit_nodes),
        "narrow_wall_gaps": len(narrow_gap_pairs),
        "narrow_wall_gap_pairs": narrow_gap_pairs,
        "negative_volume_nodes": [n["node"] for n in audit_nodes if n["signed_volume"] <= 0.0],
        "nodes": audit_nodes,
    }
    (out_dir / "rebuild_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out_dir / "watertight_audit.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
    return RebuildReport(out_dir=out_dir, glb_path=out_glb, obj_path=out_obj, manifest=manifest, audit=audit, passed=passed)
