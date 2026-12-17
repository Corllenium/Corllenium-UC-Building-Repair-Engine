#!/usr/bin/env python3
"""Engine V3 Stage 1 (`MRE-2`): Architectural Solid Blueprint Extractor.

Extracts a deterministic, Sculta `0.4.8-dev`-ready JSON blueprint from a
read-only UC reference floor mesh (`.obj` + `.mtl`, `.glb`, or in-memory
payload).

Key guarantees:
1. **Strictly read-only on reference archives:** never writes or mutates files
   inside `04-Corllenium-Building-Model-Repair` or any input directory.
2. **Origin-independent normal bucketing:** all wall/plane projections subtract
   the floor XY centroid before computing plane offsets, eliminating
   far-from-origin leverage error (`~130 m` UC campus offsets).
3. **1–15 mm LittleTiles sub-voxel jitter collapse:** clusters stepped oblique
   and cardinal wall sheets plus jittered horizontal Z elevations into clean,
   architecturally snapped planes and valid CCW 2D polygons.
4. **Direct Sculta `0.4.8-dev` Stage 2 (`MRE-3`) consumption:** emits exact
   Z-bands (`z_bottom`, `z_walkable`, `z_dado`, `z_sill`, `z_head`, `z_top`),
   snapped 2D slab/wall polygons, column prisms, 3D doorway/window subtraction
   boxes, monolithic stair flights, named `mat(...)` slots, a spatial BVH
   material-zone lookup map, and `group()` / `inst()` scene partitions.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import pathlib
import re
import sys
from typing import Any

import numpy as np
from shapely.geometry import MultiPolygon, Polygon, box as shapely_box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

try:
    from tools.v3_engine import sculta_bridge
except ImportError:  # pragma: no cover - direct script execution fallback
    _repo_root = pathlib.Path(__file__).resolve().parents[3]
    if str(_repo_root) not in sys.path:
        sys.path.insert(0, str(_repo_root))
    from tools.v3_engine import sculta_bridge

SCHEMA_VERSION = "3.0.0"

_GLASS_TOKENS = ("glass", "window", "pane", "water", "transp", "ice")
_METAL_TOKENS = ("iron", "metal", "steel", "aluminum", "aluminium", "chrome", "grate")
_SAN_RE = re.compile(r"[^a-zA-Z0-9]+")


def _r(val: float, digits: int = 4) -> float:
    out = round(float(val), digits)
    return 0.0 if out == 0.0 else out


def _r_pt2(pt: tuple[float, float] | list[float], digits: int = 4) -> list[float]:
    return [_r(pt[0], digits), _r(pt[1], digits)]


def _r_pt3(pt: tuple[float, float, float] | list[float], digits: int = 4) -> list[float]:
    return [_r(pt[0], digits), _r(pt[1], digits), _r(pt[2], digits)]


def _sanitize_slot_name(source_name: str, used: set[str]) -> str:
    base = _SAN_RE.sub("_", source_name.strip()).strip("_").lower()
    if not base:
        base = "default"
    if base[0].isdigit():
        base = f"m_{base}"
    if not base.startswith("mat_"):
        base = f"mat_{base}"
    cand = base
    idx = 2
    while cand in used:
        cand = f"{base}_{idx}"
        idx += 1
    used.add(cand)
    return cand


def _parse_mtl(mtl_path: pathlib.Path) -> dict[str, dict[str, Any]]:
    """Parse a Wavefront .mtl file (read-only) for Kd, alpha, roughness, and map_Kd."""
    defs: dict[str, dict[str, Any]] = {}
    if not mtl_path.exists():
        return defs
    cur: str | None = None
    with mtl_path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            key = parts[0].lower()
            val = parts[1].strip() if len(parts) > 1 else ""
            if key == "newmtl" and val:
                cur = val
                defs[cur] = {
                    "kd": [0.8, 0.8, 0.8],
                    "alpha": 1.0,
                    "ns": 20.0,
                    "texture_path": None,
                }
            elif cur is not None:
                if key == "kd":
                    toks = val.split()
                    if len(toks) >= 3:
                        defs[cur]["kd"] = [
                            max(0.0, min(1.0, float(toks[0]))),
                            max(0.0, min(1.0, float(toks[1]))),
                            max(0.0, min(1.0, float(toks[2]))),
                        ]
                elif key == "d":
                    try:
                        defs[cur]["alpha"] = max(0.0, min(1.0, float(val.split()[0])))
                    except ValueError:
                        pass
                elif key == "tr":
                    try:
                        defs[cur]["alpha"] = max(0.0, min(1.0, 1.0 - float(val.split()[0])))
                    except ValueError:
                        pass
                elif key == "ns":
                    try:
                        defs[cur]["ns"] = float(val.split()[0])
                    except ValueError:
                        pass
                elif key == "map_kd" and val:
                    # Strip Wavefront MTL option flags (-s sx sy sz, -o ox oy oz, -mm base gain, etc.)
                    toks = val.split()
                    ti = 0
                    while ti < len(toks) and toks[ti].startswith("-"):
                        flag = toks[ti].lower()
                        if flag in ("-s", "-o", "-t"):
                            ti += 4
                        elif flag in ("-mm",):
                            ti += 3
                        elif flag in ("-blendu", "-blendv", "-cc", "-clamp", "-imfchan", "-bm", "-texres"):
                            ti += 2
                        else:
                            ti += 1
                    tex_val = " ".join(toks[ti:]) if ti < len(toks) else toks[-1]
                    defs[cur]["texture_path"] = tex_val.replace("\\", "/")
    return defs


def _load_obj(obj_path: pathlib.Path) -> dict[str, Any]:
    """Read a Wavefront .obj (and optional sibling .mtl) strictly read-only."""
    verts: list[list[float]] = []
    faces: list[dict[str, Any]] = []
    materials: list[str] = []
    mat_to_idx: dict[str, int] = {}
    mtl_defs: dict[str, dict[str, Any]] = {}
    cur_mat_idx = -1

    def _get_mat_idx(name: str) -> int:
        if name not in mat_to_idx:
            mat_to_idx[name] = len(materials)
            materials.append(name)
        return mat_to_idx[name]

    with obj_path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("v "):
                parts = line.split()
                if len(parts) >= 4:
                    verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
            elif line.startswith("mtllib "):
                mtl_rel = line.split(None, 1)[1].strip()
                mtl_file = obj_path.parent / mtl_rel
                if mtl_file.exists():
                    mtl_defs.update(_parse_mtl(mtl_file))
            elif line.startswith("usemtl "):
                mname = line.split(None, 1)[1].strip()
                cur_mat_idx = _get_mat_idx(mname)
            elif line.startswith("f "):
                toks = line.split()[1:]
                if len(toks) < 3:
                    continue
                if cur_mat_idx < 0:
                    cur_mat_idx = _get_mat_idx("default")
                idxs: list[int] = []
                nv = len(verts)
                for tok in toks:
                    vi = int(tok.split("/")[0])
                    idxs.append(vi - 1 if vi > 0 else nv + vi)
                for i in range(1, len(idxs) - 1):
                    faces.append({"v": [idxs[0], idxs[i], idxs[i + 1]], "m": cur_mat_idx})

    # Fallback: check sibling materials.mtl if mtllib was absent
    if not mtl_defs:
        for cand_name in (f"{obj_path.stem}.mtl", "materials.mtl"):
            cand = obj_path.parent / cand_name
            if cand.exists():
                mtl_defs.update(_parse_mtl(cand))
                break

    return {
        "source_path": str(obj_path),
        "verts": verts,
        "faces": faces,
        "materials": materials,
        "mtl_defs": mtl_defs,
    }


def _normalize_up_axis(payload: dict[str, Any], up_axis: str = "auto") -> dict[str, Any]:
    """Normalize Unity/Minecraft Y-up floor exports to Blender Z-up via (x, y, z) -> (x, -z, y).

    Returns a new payload dict (never mutates input in place).
    """
    verts = payload.get("verts") or []
    if not verts or up_axis == "z":
        return {**payload, "axis_normalized": "z_up_native"}
    arr = np.asarray(verts, dtype=np.float64)
    spans = arr.max(axis=0) - arr.min(axis=0)
    sx, sy, sz = float(spans[0]), float(spans[1]), float(spans[2])
    is_y_up = (
        up_axis == "y"
        or (
            up_axis == "auto"
            and 0.5 <= sy <= 15.0
            and sx >= sy * 1.8
            and sz >= sy * 1.8
        )
    )
    if not is_y_up:
        return {**payload, "axis_normalized": "z_up_native"}
    rotated = np.column_stack([arr[:, 0], -arr[:, 2], arr[:, 1]]).tolist()
    return {**payload, "verts": rotated, "axis_normalized": "y_up_to_z_up"}


def load_reference_mesh(mesh_path: str | pathlib.Path, *, up_axis: str = "auto") -> dict[str, Any]:
    """Load `.obj` or `.glb`/`.gltf`/`.stl` strictly read-only into normalized Z-up payload."""
    p = pathlib.Path(mesh_path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"Reference mesh not found: {p}")
    ext = p.suffix.lower()
    if ext == ".obj":
        return _normalize_up_axis(_load_obj(p), up_axis=up_axis)

    # Generic fallback via trimesh for .glb/.gltf/.stl
    import trimesh

    loaded = trimesh.load(str(p), process=False)
    verts_all: list[list[float]] = []
    faces_all: list[dict[str, Any]] = []
    materials: list[str] = []
    mat_to_idx: dict[str, int] = {}

    def _get_m(name: str) -> int:
        if name not in mat_to_idx:
            mat_to_idx[name] = len(materials)
            materials.append(name)
        return mat_to_idx[name]

    geoms = (
        list(loaded.geometry.items())
        if isinstance(loaded, trimesh.Scene)
        else [(p.stem, loaded)]
    )
    for gname, mesh in geoms:
        if not hasattr(mesh, "vertices") or not hasattr(mesh, "faces"):
            continue
        base_v = len(verts_all)
        verts_all.extend(np.asarray(mesh.vertices, dtype=np.float64).tolist())
        mname = getattr(getattr(mesh.visual, "material", None), "name", None) or gname
        mi = _get_m(str(mname))
        for tri in np.asarray(mesh.faces, dtype=np.int64):
            faces_all.append(
                {"v": [int(tri[0]) + base_v, int(tri[1]) + base_v, int(tri[2]) + base_v], "m": mi}
            )
    return _normalize_up_axis(
        {
            "source_path": str(p),
            "verts": verts_all,
            "faces": faces_all,
            "materials": materials,
            "mtl_defs": {},
        },
        up_axis=up_axis,
    )


def _iter_polygons(geom: Any) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return [g for g in geom.geoms if isinstance(g, Polygon) and not g.is_empty]
    if hasattr(geom, "geoms"):
        out: list[Polygon] = []
        for g in geom.geoms:
            out.extend(_iter_polygons(g))
        return out
    return []


def _clean_ring_coords(
    coords: list[tuple[float, float]],
    *,
    collinear_deg: float = 0.75,
    min_edge_m: float = 0.005,
) -> list[list[float]]:
    """Return open CCW/CW ring coordinates without repeated closing vertex or collinear spikes."""
    pts = list(coords)
    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-7:
        pts = pts[:-1]
    if len(pts) < 3:
        return []

    # Remove near-duplicate adjacent vertices
    dedup: list[tuple[float, float]] = []
    for p in pts:
        if not dedup or math.hypot(p[0] - dedup[-1][0], p[1] - dedup[-1][1]) >= min_edge_m:
            dedup.append((float(p[0]), float(p[1])))
    if len(dedup) >= 2 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) < min_edge_m:
        dedup.pop()
    if len(dedup) < 3:
        return []

    # Remove near-collinear mid-edge vertices
    cos_thr = math.cos(math.radians(collinear_deg))
    cleaned: list[tuple[float, float]] = []
    n = len(dedup)
    for i in range(n):
        p_prev = dedup[(i - 1) % n]
        p_cur = dedup[i]
        p_next = dedup[(i + 1) % n]
        v1 = (p_cur[0] - p_prev[0], p_cur[1] - p_prev[1])
        v2 = (p_next[0] - p_cur[0], p_next[1] - p_cur[1])
        l1 = math.hypot(*v1)
        l2 = math.hypot(*v2)
        if l1 < 1e-8 or l2 < 1e-8:
            continue
        dot = (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)
        if dot > cos_thr:
            continue
        cleaned.append(p_cur)
    if len(cleaned) < 3:
        cleaned = dedup
    return [_r_pt2(p, 4) for p in cleaned]


def _poly_to_rings(
    poly: Polygon,
    *,
    simplify_tol: float = 0.015,
    min_hole_area: float = 0.04,
) -> tuple[list[list[float]], list[list[list[float]]]] | None:
    """Convert a Shapely Polygon into strictly valid Sculta `extrude2d` CCW outer + CW holes."""
    if poly.is_empty or poly.area < 1e-4:
        return None
    fixed = poly if poly.is_valid else poly.buffer(0.0)
    polys = _iter_polygons(fixed)
    if not polys:
        return None
    best = max(polys, key=lambda g: g.area)
    if simplify_tol > 0:
        simp = best.simplify(simplify_tol, preserve_topology=True)
        if simp.is_valid and not simp.is_empty and simp.area >= 0.90 * best.area:
            best = simp
    best = orient(best, sign=1.0)
    outer = _clean_ring_coords(list(best.exterior.coords))
    if len(outer) < 3:
        return None
    outer_poly = Polygon(outer)
    if not outer_poly.is_valid or outer_poly.area <= 1e-4:
        repaired_outer = outer_poly.buffer(0.0)
        cands = _iter_polygons(repaired_outer)
        if not cands:
            return None
        outer_poly = orient(max(cands, key=lambda g: g.area), sign=1.0)
        outer = _clean_ring_coords(list(outer_poly.exterior.coords), collinear_deg=0.0, min_edge_m=0.001)
        if len(outer) < 3:
            return None
        outer_poly = Polygon(outer)
        if not outer_poly.is_valid or outer_poly.area <= 1e-4:
            return None

    holes: list[list[list[float]]] = []
    accepted_hole_polys: list[Polygon] = []
    outer_bnd = outer_poly.boundary
    min_clearance_m = 0.015

    for interior in best.interiors:
        hpoly = Polygon(interior)
        if not hpoly.is_valid:
            hpoly = hpoly.buffer(0.0)
        if hpoly.is_empty or hpoly.area < min_hole_area:
            continue
        # B-Rep strictness: a hole touching/grazing the outer ring or another hole creates a
        # non-manifold pinch in 3D extrusion. Inset grazing holes by min_clearance_m or skip.
        if outer_bnd.distance(hpoly.boundary) < min_clearance_m or any(
            prev.boundary.distance(hpoly.boundary) < min_clearance_m for prev in accepted_hole_polys
        ):
            shrunk = hpoly.buffer(-min_clearance_m, join_style=2)
            cands_h = [g for g in _iter_polygons(shrunk) if g.area >= min_hole_area]
            if not cands_h:
                continue
            hpoly = max(cands_h, key=lambda g: g.area)
            if outer_bnd.distance(hpoly.boundary) < 0.005 or any(
                prev.boundary.distance(hpoly.boundary) < 0.005 for prev in accepted_hole_polys
            ):
                continue

        # Orient interior CW (-1.0) for Sculta extrude2d holes
        hpoly = orient(hpoly, sign=-1.0)
        hring = _clean_ring_coords(list(hpoly.exterior.coords))
        if len(hring) < 3:
            continue
        h_clean = Polygon(hring)
        if not h_clean.is_valid or h_clean.area < min_hole_area:
            continue
        if outer_bnd.distance(h_clean.boundary) < 0.005 or any(
            prev.boundary.distance(h_clean.boundary) < 0.005 for prev in accepted_hole_polys
        ):
            continue
        test_poly = Polygon(outer, holes + [hring])
        if test_poly.is_valid and test_poly.area > 1e-4:
            holes.append(hring)
            accepted_hole_polys.append(h_clean)
    return outer, holes


def _prepare_triangles(payload: dict[str, Any]) -> dict[str, Any]:
    """Vectorized triangle pre-computation using centroid-shifted XY coordinates."""
    verts = np.asarray(payload["verts"], dtype=np.float64)
    faces = payload["faces"]
    materials = list(payload.get("materials") or ["default"])
    if len(verts) == 0 or len(faces) == 0:
        raise ValueError("Reference mesh contains zero vertices or faces")

    tri_idx = np.asarray([f["v"][:3] for f in faces], dtype=np.int64)
    tri_mat = np.asarray([int(f["m"]) for f in faces], dtype=np.int64)

    p0 = verts[tri_idx[:, 0]]
    p1 = verts[tri_idx[:, 1]]
    p2 = verts[tri_idx[:, 2]]
    cross = np.cross(p1 - p0, p2 - p0)
    norm_len = np.linalg.norm(cross, axis=1)
    area = 0.5 * norm_len
    valid = area > 1e-8

    tri_idx = tri_idx[valid]
    tri_mat = tri_mat[valid]
    p0, p1, p2 = p0[valid], p1[valid], p2[valid]
    area = area[valid]
    normals = cross[valid] / norm_len[valid, None]
    centroids = (p0 + p1 + p2) / 3.0

    bmin = verts.min(axis=0)
    bmax = verts.max(axis=0)
    origin_xy = np.array([0.5 * (bmin[0] + bmax[0]), 0.5 * (bmin[1] + bmax[1])], dtype=np.float64)

    zs = np.stack([p0[:, 2], p1[:, 2], p2[:, 2]], axis=1)
    tri_zmin = zs.min(axis=1)
    tri_zmax = zs.max(axis=1)

    return {
        "verts": verts,
        "materials": materials,
        "mtl_defs": dict(payload.get("mtl_defs") or {}),
        "tri_idx": tri_idx,
        "tri_mat": tri_mat,
        "p0": p0,
        "p1": p1,
        "p2": p2,
        "area": area,
        "normals": normals,
        "centroids": centroids,
        "tri_zmin": tri_zmin,
        "tri_zmax": tri_zmax,
        "bbox_min": bmin,
        "bbox_max": bmax,
        "origin_xy": origin_xy,
    }


def _build_material_slots(geom: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[int, str]]:
    """Build deterministic Sculta `mat(...)` slot definitions from mesh & .mtl metadata."""
    materials: list[str] = geom["materials"]
    mtl_defs: dict[str, dict[str, Any]] = geom["mtl_defs"]
    tri_mat = geom["tri_mat"]
    area = geom["area"]
    tri_zmin = geom["tri_zmin"]
    tri_zmax = geom["tri_zmax"]

    used_slots: set[str] = set()
    slots: list[dict[str, Any]] = []
    idx_to_slot: dict[int, str] = {}

    # Stable ordering by source material name
    order = sorted(range(len(materials)), key=lambda i: materials[i])
    for m_idx in order:
        mask = tri_mat == m_idx
        if not np.any(mask):
            continue
        src = materials[m_idx]
        slot = _sanitize_slot_name(src, used_slots)
        idx_to_slot[m_idx] = slot
        mdef = mtl_defs.get(src, {})
        kd = mdef.get("kd") or [0.8, 0.8, 0.8]
        alpha = float(mdef.get("alpha", 1.0))
        ns = float(mdef.get("ns", 20.0))
        tex = mdef.get("texture_path")
        lower_sig = f"{src} {tex or ''}".lower()

        is_glass = alpha < 0.99 or any(tok in lower_sig for tok in _GLASS_TOKENS)
        is_metal = any(tok in lower_sig for tok in _METAL_TOKENS)
        roughness = 0.08 if is_glass else (0.30 if is_metal else max(0.25, min(0.92, 1.0 - min(ns, 100.0) / 140.0)))
        metallic = 0.85 if is_metal else 0.0
        transmission = 0.75 if is_glass else 0.0
        if is_glass and alpha >= 0.99:
            alpha = 0.35

        # Deterministic subtle tint if Kd is pure white so unmapped Sculta preview is readable
        if kd == [1.0, 1.0, 1.0] and not is_glass:
            h = int(hashlib.sha256(src.encode("utf-8")).hexdigest()[:6], 16)
            base_l = 0.76 + ((h & 0x1F) / 255.0)
            r_c = min(0.95, base_l + (((h >> 5) & 0x0F) - 7) * 0.008)
            g_c = min(0.95, base_l + (((h >> 9) & 0x0F) - 7) * 0.008)
            b_c = min(0.95, base_l + (((h >> 13) & 0x0F) - 7) * 0.008)
            color_srgb = [_r(r_c, 3), _r(g_c, 3), _r(b_c, 3)]
        else:
            color_srgb = [_r(kd[0], 3), _r(kd[1], 3), _r(kd[2], 3)]

        slots.append(
            {
                "slot_name": slot,
                "source_material": src,
                "texture_path": tex,
                "color_srgb": color_srgb,
                "metallic": _r(metallic, 3),
                "roughness": _r(roughness, 3),
                "alpha": _r(alpha, 3),
                "transmission": _r(transmission, 3),
                "double_sided": "twosided" in lower_sig or is_glass,
                "is_transparent": is_glass,
                "total_area_m2": _r(float(area[mask].sum()), 4),
                "face_count": int(mask.sum()),
                "z_range": [_r(float(tri_zmin[mask].min()), 4), _r(float(tri_zmax[mask].max()), 4)],
            }
        )

    slots.sort(key=lambda s: (-s["total_area_m2"], s["slot_name"]))
    return slots, idx_to_slot


def _snap_z_value(z_weighted: float) -> float:
    """Snap area-weighted Z to nearest 25 mm architectural grid when within 6 mm."""
    grid = round(z_weighted / 0.025) * 0.025
    if abs(z_weighted - grid) <= 0.006:
        return _r(grid, 4)
    return _r(z_weighted, 4)


def _cluster_horizontal_elevations(
    geom: dict[str, Any],
    idx_to_slot: dict[int, str],
    *,
    z_jitter_tol_m: float = 0.015,
) -> list[dict[str, Any]]:
    """Cluster horizontal faces collapsing 1-15 mm sub-voxel Z jitter."""
    normals = geom["normals"]
    area = geom["area"]
    centroids = geom["centroids"]
    tri_mat = geom["tri_mat"]

    horiz_mask = np.abs(normals[:, 2]) >= 0.90
    h_indices = np.nonzero(horiz_mask)[0]
    if len(h_indices) == 0:
        return []

    zs = centroids[h_indices, 2]
    order = np.argsort(zs)
    h_indices = h_indices[order]
    zs = zs[order]

    # Single-linkage 1D clustering within z_jitter_tol_m (15 mm)
    clusters_idx: list[list[int]] = []
    cur: list[int] = [int(h_indices[0])]
    cur_anchor = float(zs[0])
    for pos in range(1, len(h_indices)):
        z_val = float(zs[pos])
        if z_val - cur_anchor <= z_jitter_tol_m:
            cur.append(int(h_indices[pos]))
        else:
            clusters_idx.append(cur)
            cur = [int(h_indices[pos])]
            cur_anchor = z_val
    clusters_idx.append(cur)

    elevations: list[dict[str, Any]] = []
    for idxs in clusters_idx:
        arr = np.asarray(idxs, dtype=np.int64)
        c_areas = area[arr]
        total_a = float(c_areas.sum())
        if total_a < 0.01:
            continue
        c_zs = centroids[arr, 2]
        z_weighted = float(np.sum(c_zs * c_areas) / total_a)
        z_snap = _snap_z_value(z_weighted)
        jitter_mm = float((c_zs.max() - c_zs.min()) * 1000.0)
        up_mask = normals[arr, 2] > 0
        up_area = float(c_areas[up_mask].sum())
        dn_area = float(c_areas[~up_mask].sum())

        mat_area: dict[str, float] = collections.defaultdict(float)
        for ti, a_val in zip(arr, c_areas):
            slot = idx_to_slot.get(int(tri_mat[ti]), "mat_default")
            mat_area[slot] += float(a_val)
        dom_mat = max(mat_area.items(), key=lambda kv: (kv[1], kv[0]))[0]

        elevations.append(
            {
                "z": z_snap,
                "z_raw_weighted": _r(z_weighted, 5),
                "z_min_raw": _r(float(c_zs.min()), 5),
                "z_max_raw": _r(float(c_zs.max()), 5),
                "jitter_collapsed_mm": _r(jitter_mm, 3),
                "up_area_m2": _r(up_area, 4),
                "down_area_m2": _r(dn_area, 4),
                "total_area_m2": _r(total_a, 4),
                "dominant_material_slot": dom_mat,
                "face_indices": idxs,
            }
        )

    elevations.sort(key=lambda e: e["z"])
    return elevations


def _identify_z_bands(
    geom: dict[str, Any],
    elevations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Identify canonical Z-bands (z_bottom, z_walkable, z_dado, z_sill, z_head, z_top)."""
    z_bbox_min = _snap_z_value(float(geom["bbox_min"][2]))
    z_bbox_max = _snap_z_value(float(geom["bbox_max"][2]))
    total_h = max(z_bbox_max - z_bbox_min, 0.1)

    max_area = max((e["total_area_m2"] for e in elevations), default=1.0)
    sig_thr = max(1.0, 0.05 * max_area)

    # z_bottom: lowest major downward plane near bbox_min
    bottom_cands = [e for e in elevations if e["z"] <= z_bbox_min + 0.15 and e["total_area_m2"] >= sig_thr]
    z_bottom = bottom_cands[0]["z"] if bottom_cands else z_bbox_min

    # z_top: highest major plane near bbox_max
    top_cands = [e for e in elevations if e["z"] >= z_bbox_max - 0.15 and e["total_area_m2"] >= sig_thr]
    z_top = top_cands[-1]["z"] if top_cands else z_bbox_max

    # z_walkable: largest upward plane in the lower half above z_bottom
    walk_cands = [
        e
        for e in elevations
        if (z_bottom + 0.05) <= e["z"] <= (z_bottom + 0.55 * total_h) and e["up_area_m2"] >= sig_thr
    ]
    if walk_cands:
        # Prefer the lowest plane with >= 50% of the peak lower-half upward area (true ground/floor slab)
        peak_up = max(e["up_area_m2"] for e in walk_cands)
        major_walk = [e for e in walk_cands if e["up_area_m2"] >= 0.50 * peak_up]
        z_walkable = major_walk[0]["z"]
    else:
        z_walkable = _snap_z_value(z_bottom + min(1.0, 0.2 * total_h))

    clear_h = max(z_top - z_walkable, 0.5)

    # z_dado: raised deck / wainscoting / material transition in [z_walkable + 0.5, z_walkable + 1.5]
    dado_cands = [
        e
        for e in elevations
        if (z_walkable + 0.50) <= e["z"] <= min(z_walkable + 1.50, z_top - 0.50)
        and e["total_area_m2"] >= max(2.0, 0.015 * max_area)
    ]
    if dado_cands:
        z_dado = max(dado_cands, key=lambda e: e["total_area_m2"])["z"]
    else:
        z_dado = _snap_z_value(z_walkable + min(1.0, 0.25 * clear_h))

    # Initial z_sill & z_head from horizontal ledges/soffits (later refined by detected openings!)
    sill_cands = [
        e
        for e in elevations
        if (z_walkable + 0.70) <= e["z"] <= min(z_walkable + 1.65, z_top - 0.80)
        and e["up_area_m2"] >= 1.5
    ]
    z_sill = max(sill_cands, key=lambda e: e["up_area_m2"])["z"] if sill_cands else _snap_z_value(z_walkable + min(1.0, 0.30 * clear_h))

    head_cands = [
        e
        for e in elevations
        if (z_walkable + 1.80) <= e["z"] <= (z_top - 0.15)
        and e["down_area_m2"] >= 1.0
    ]
    if head_cands:
        z_head = max(head_cands, key=lambda e: e["down_area_m2"])["z"]
    else:
        z_head = _snap_z_value(min(z_walkable + 2.50, z_top - min(0.50, 0.15 * clear_h)))

    # Enforce strict monotonic order where physically distinct
    z_sill = max(z_walkable + 0.10, min(z_sill, z_top - 0.20))
    z_head = max(z_sill + 0.10, min(z_head, z_top - 0.05)) if z_top - z_sill > 0.20 else z_top

    # Tag roles on elevations
    for e in elevations:
        z = e["z"]
        if abs(z - z_bottom) <= 0.02:
            e["role"] = "z_bottom"
        elif abs(z - z_walkable) <= 0.02:
            e["role"] = "z_walkable"
        elif abs(z - z_top) <= 0.02:
            e["role"] = "z_top"
        elif abs(z - z_dado) <= 0.02:
            e["role"] = "z_dado"
        elif abs(z - z_sill) <= 0.02:
            e["role"] = "z_sill"
        elif abs(z - z_head) <= 0.02:
            e["role"] = "z_head"
        elif e["up_area_m2"] > 0 and e["total_area_m2"] < 15.0:
            e["role"] = "tread_or_ledge"
        else:
            e["role"] = "intermediate_deck"

    return {
        "z_bottom": _r(z_bottom, 4),
        "z_walkable": _r(z_walkable, 4),
        "z_dado": _r(z_dado, 4),
        "z_sill": _r(z_sill, 4),
        "z_head": _r(z_head, 4),
        "z_top": _r(z_top, 4),
    }


def _build_z_intervals(z_bands: dict[str, float]) -> list[dict[str, Any]]:
    """Build ordered vertical interval slices across canonical Z-bands."""
    key_levels = [
        ("z_bottom", z_bands["z_bottom"]),
        ("z_walkable", z_bands["z_walkable"]),
        ("z_dado", z_bands["z_dado"]),
        ("z_sill", z_bands["z_sill"]),
        ("z_head", z_bands["z_head"]),
        ("z_top", z_bands["z_top"]),
    ]
    # Deduplicate levels closer than 5 cm while keeping canonical names
    merged: list[tuple[list[str], float]] = []
    for name, z in sorted(key_levels, key=lambda kv: kv[1]):
        if merged and abs(z - merged[-1][1]) < 0.05:
            merged[-1][0].append(name)
        else:
            merged.append(([name], z))

    intervals: list[dict[str, Any]] = []
    for i in range(len(merged) - 1):
        names0, z0 = merged[i]
        names1, z1 = merged[i + 1]
        z_mid = _r(0.5 * (z0 + z1), 4)
        if "z_bottom" in names0 and "z_walkable" in names1:
            band_name = "slab_band"
        elif "z_walkable" in names0:
            band_name = "lower_wall_band"
        elif "z_top" in names1:
            band_name = "header_band"
        else:
            band_name = f"mid_wall_band_{i}"
        intervals.append(
            {
                "name": band_name,
                "z0": _r(z0, 4),
                "z1": _r(z1, 4),
                "z_mid": z_mid,
                "from_levels": names0,
                "to_levels": names1,
                "sculta_section": None,
            }
        )
    return intervals


def _extract_slabs(
    geom: dict[str, Any],
    elevations: list[dict[str, Any]],
    z_bands: dict[str, float],
    idx_to_slot: dict[int, str],
) -> tuple[list[dict[str, Any]], Polygon]:
    """Extract clean snapped 2D horizontal slab polygons + floor outer footprint."""
    p0, p1, p2 = geom["p0"], geom["p1"], geom["p2"]
    normals = geom["normals"]
    area = geom["area"]
    tri_mat = geom["tri_mat"]

    z_bottom = z_bands["z_bottom"]
    z_walkable = z_bands["z_walkable"]
    z_top = z_bands["z_top"]
    slab_thickness = max(0.15, _r(z_walkable - z_bottom, 4))

    slabs: list[dict[str, Any]] = []
    floor_footprint_polys: list[Polygon] = []

    def _union_faces_2d(face_idxs: list[int], up_only: bool | None = None) -> tuple[Any, str]:
        polys: list[Polygon] = []
        mat_a: dict[str, float] = collections.defaultdict(float)
        for ti in face_idxs:
            if up_only is True and normals[ti, 2] <= 0:
                continue
            if up_only is False and normals[ti, 2] >= 0:
                continue
            poly = Polygon([(p0[ti, 0], p0[ti, 1]), (p1[ti, 0], p1[ti, 1]), (p2[ti, 0], p2[ti, 1])])
            if not poly.is_valid:
                poly = poly.buffer(0.0)
            if not poly.is_empty and poly.area > 1e-4:
                polys.append(poly)
                mat_a[idx_to_slot.get(int(tri_mat[ti]), "mat_default")] += float(area[ti])
        if not polys:
            return None, "mat_default"
        # Close sub-15mm LittleTiles micro-cracks between adjacent floor triangles safely
        u = unary_union(polys).buffer(0.012, join_style=2, mitre_limit=5.0).buffer(-0.012, join_style=2, mitre_limit=5.0)
        dom = max(mat_a.items(), key=lambda kv: (kv[1], kv[0]))[0]
        return u, dom

    # Find dominant bottom material
    bottom_mat = "mat_default"
    for e in elevations:
        if abs(e["z"] - z_bottom) <= 0.03 and e["down_area_m2"] > 0:
            bottom_mat = e["dominant_material_slot"]
            break

    slab_counter = 0
    for e in elevations:
        z = e["z"]
        idxs = e["face_indices"]
        is_main_floor = abs(z - z_walkable) <= 0.03 and e["up_area_m2"] >= 4.0
        is_bottom_only = abs(z - z_bottom) <= 0.03 and e["down_area_m2"] >= 4.0
        is_ceiling = abs(z - z_top) <= 0.03 and e["total_area_m2"] >= 8.0
        is_raised_deck = (
            (z_walkable + 0.15) < z < (z_top - 0.15)
            and e["up_area_m2"] >= 8.0
        )

        if is_bottom_only:
            u_bot, _ = _union_faces_2d(idxs, up_only=False)
            floor_footprint_polys.extend(_iter_polygons(u_bot))
            continue

        if not (is_main_floor or is_ceiling or is_raised_deck):
            continue

        u_geom, dom_mat = _union_faces_2d(idxs, up_only=True if not is_ceiling else None)
        if u_geom is None or u_geom.is_empty:
            continue

        if is_main_floor:
            role = "floor_slab"
            z0_s, z1_s = z_bottom, z
            group_path = "floor/slabs"
        elif is_ceiling:
            role = "ceiling_cap"
            z0_s, z1_s = _r(max(z_walkable + 0.5, z - 0.25), 4), z
            group_path = "floor/ceiling_caps"
        else:
            role = "raised_deck"
            z0_s, z1_s = _r(max(z_walkable, z - 0.25), 4), z
            group_path = "floor/slabs/raised_decks"

        for poly in sorted(_iter_polygons(u_geom), key=lambda g: (-g.area, g.centroid.x, g.centroid.y)):
            if poly.area < 1.0:
                continue
            if is_main_floor:
                floor_footprint_polys.append(poly)
            rings = _poly_to_rings(poly, simplify_tol=0.015, min_hole_area=0.08)
            if rings is None:
                continue
            outer, holes = rings
            slab_counter += 1
            slabs.append(
                {
                    "id": f"slab_{slab_counter:03d}",
                    "role": role,
                    "z0": _r(z0_s, 4),
                    "z1": _r(z1_s, 4),
                    "thickness_m": _r(z1_s - z0_s, 4),
                    "area_m2": _r(poly.area, 4),
                    "outer_ring": outer,
                    "holes": holes,
                    "material_slot": dom_mat,
                    "top_material_slot": dom_mat,
                    "bottom_material_slot": bottom_mat if is_main_floor else dom_mat,
                    "group": group_path,
                }
            )

    # Fallback: if no upward walkable slab polygons existed, emit bbox floor slab
    if not any(s["role"] == "floor_slab" for s in slabs):
        bmin, bmax = geom["bbox_min"], geom["bbox_max"]
        fp = shapely_box(bmin[0], bmin[1], bmax[0], bmax[1])
        floor_footprint_polys.append(fp)
        outer, holes = _poly_to_rings(fp, simplify_tol=0.0) or (
            [_r_pt2((bmin[0], bmin[1])), _r_pt2((bmax[0], bmin[1])), _r_pt2((bmax[0], bmax[1])), _r_pt2((bmin[0], bmax[1]))],
            [],
        )
        slab_counter += 1
        slabs.insert(
            0,
            {
                "id": f"slab_{slab_counter:03d}",
                "role": "floor_slab",
                "z0": _r(z_bottom, 4),
                "z1": _r(z_walkable, 4),
                "thickness_m": _r(slab_thickness, 4),
                "area_m2": _r(fp.area, 4),
                "outer_ring": outer,
                "holes": holes,
                "material_slot": bottom_mat,
                "top_material_slot": bottom_mat,
                "bottom_material_slot": bottom_mat,
                "group": "floor/slabs",
            },
        )

    floor_union = unary_union(floor_footprint_polys)
    if floor_union.is_empty:
        bmin, bmax = geom["bbox_min"], geom["bbox_max"]
        floor_union = shapely_box(bmin[0], bmin[1], bmax[0], bmax[1])
    elif not isinstance(floor_union, Polygon):
        floor_union = max(_iter_polygons(floor_union), key=lambda g: g.area)

    return slabs, floor_union


def _cluster_dominant_wall_angles(
    angles_deg: np.ndarray,
    areas: np.ndarray,
    *,
    cardinal_snap_deg: float = 2.5,
    oblique_merge_deg: float = 3.0,
) -> tuple[list[dict[str, Any]], np.ndarray]:
    """Origin-independent clustering of vertical face normal angles (mod 180 deg).

    Snaps cardinal normals to exact `0.0°` / `90.0°` and merges LittleTiles
    oblique angle jitter (e.g. `141.0°..142.0°`) into area-weighted canonical axes.
    """
    if len(angles_deg) == 0:
        return [], np.array([], dtype=np.int64)

    # 0.25 deg circular histogram in [0, 180)
    n_bins = 720
    hist = np.zeros(n_bins, dtype=np.float64)
    bins = np.floor((angles_deg % 180.0) / 0.25).astype(np.int64) % n_bins
    np.add.at(hist, bins, areas)

    def _ang_dist(a: float, b: float) -> float:
        d = abs((a - b) % 180.0)
        return min(d, 180.0 - d)

    # Start with cardinal axes if supported
    axes: list[dict[str, Any]] = []
    used_mask = np.zeros(len(angles_deg), dtype=bool)
    axis_assign = np.full(len(angles_deg), -1, dtype=np.int64)

    for cardinal in (0.0, 90.0):
        d = np.minimum(np.abs((angles_deg - cardinal) % 180.0), 180.0 - np.abs((angles_deg - cardinal) % 180.0))
        sel = (~used_mask) & (d <= cardinal_snap_deg)
        if np.any(sel) and float(areas[sel].sum()) >= 0.05:
            aid = len(axes)
            axis_assign[sel] = aid
            used_mask |= sel
            axes.append(
                {
                    "axis_id": aid,
                    "angle_deg": cardinal,
                    "is_oblique": False,
                    "area_m2": _r(float(areas[sel].sum()), 4),
                    "face_count": int(sel.sum()),
                    "max_angular_jitter_deg": _r(float(d[sel].max()), 3),
                }
            )

    # Greedily extract dominant oblique peaks by area
    while True:
        rem = ~used_mask
        if not np.any(rem):
            break
        rem_bins = np.floor((angles_deg[rem] % 180.0) / 0.25).astype(np.int64) % n_bins
        rem_hist = np.zeros(n_bins, dtype=np.float64)
        np.add.at(rem_hist, rem_bins, areas[rem])
        peak_bin = int(np.argmax(rem_hist))
        if rem_hist[peak_bin] < 0.05:
            break
        peak_deg = (peak_bin + 0.5) * 0.25
        d = np.minimum(np.abs((angles_deg - peak_deg) % 180.0), 180.0 - np.abs((angles_deg - peak_deg) % 180.0))
        sel = rem & (d <= oblique_merge_deg)
        if not np.any(sel):
            break

        # Circular mean in 2*theta space (mod 180 deg) weighted by face area
        rad2 = np.radians(angles_deg[sel] * 2.0)
        w = areas[sel]
        mean_deg = (0.5 * math.degrees(math.atan2(float(np.sum(w * np.sin(rad2))), float(np.sum(w * np.cos(rad2)))))) % 180.0
        # Snap to clean exact architectural angles (45, 135, arctan(2)=63.4349, 116.5651) if within 0.35 deg
        for ref_ang in (30.0, 45.0, 60.0, 63.4349, 116.5651, 120.0, 135.0, 150.0):
            if _ang_dist(mean_deg, ref_ang) <= 0.35:
                mean_deg = ref_ang
                break
        mean_deg = _r(mean_deg, 4)

        d_final = np.minimum(np.abs((angles_deg - mean_deg) % 180.0), 180.0 - np.abs((angles_deg - mean_deg) % 180.0))
        aid = len(axes)
        axis_assign[sel] = aid
        used_mask |= sel
        axes.append(
            {
                "axis_id": aid,
                "angle_deg": mean_deg,
                "is_oblique": True,
                "area_m2": _r(float(w.sum()), 4),
                "face_count": int(sel.sum()),
                "max_angular_jitter_deg": _r(float(d_final[sel].max()), 3),
            }
        )

    return axes, axis_assign


def _merge_1d_intervals(intervals: list[tuple[float, float]], gap_tol: float = 0.03) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda iv: (iv[0], iv[1]))
    out = [ordered[0]]
    for a, b in ordered[1:]:
        if a <= out[-1][1] + gap_tol:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _extract_walls_columns_openings(
    geom: dict[str, Any],
    z_bands: dict[str, float],
    floor_footprint: Polygon,
    idx_to_slot: dict[int, str],
    *,
    jitter_tol_m: float = 0.015,
    min_wall_thickness_m: float = 0.08,
    max_wall_thickness_m: float = 1.30,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract snapped straight/oblique walls, columns/piers, and 3D window/doorway openings."""
    p0, p1, p2 = geom["p0"], geom["p1"], geom["p2"]
    normals = geom["normals"]
    area = geom["area"]
    tri_mat = geom["tri_mat"]
    origin_xy = geom["origin_xy"]

    z_walkable = z_bands["z_walkable"]
    z_top = z_bands["z_top"]

    vert_mask = np.abs(normals[:, 2]) <= 0.15
    v_indices = np.nonzero(vert_mask)[0]
    if len(v_indices) == 0:
        return [], [], [], []

    v_normals = normals[v_indices]
    v_areas = area[v_indices]
    v_angles = np.degrees(np.arctan2(v_normals[:, 1], v_normals[:, 0])) % 180.0

    axes, axis_assign = _cluster_dominant_wall_angles(v_angles, v_areas)
    if not axes:
        return [], [], [], []

    # Build sheets per axis using centroid-shifted (u, v) coordinates (origin-independent!)
    sheets_by_axis: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    for ax in axes:
        aid = ax["axis_id"]
        theta = math.radians(ax["angle_deg"])
        n_vec = np.array([math.cos(theta), math.sin(theta)], dtype=np.float64)
        t_vec = np.array([-math.sin(theta), math.cos(theta)], dtype=np.float64)

        sel_local = np.nonzero(axis_assign == aid)[0]
        if len(sel_local) == 0:
            continue
        sel_tris = v_indices[sel_local]

        # Shift all 3 vertices by origin_xy BEFORE dot product!
        pts0_xy = p0[sel_tris, :2] - origin_xy
        pts1_xy = p1[sel_tris, :2] - origin_xy
        pts2_xy = p2[sel_tris, :2] - origin_xy

        u0 = pts0_xy @ t_vec
        u1 = pts1_xy @ t_vec
        u2 = pts2_xy @ t_vec
        v0 = pts0_xy @ n_vec
        v1 = pts1_xy @ n_vec
        v2 = pts2_xy @ n_vec

        u_min = np.minimum(np.minimum(u0, u1), u2)
        u_max = np.maximum(np.maximum(u0, u1), u2)
        v_mid = (v0 + v1 + v2) / 3.0
        z_min = np.minimum(np.minimum(p0[sel_tris, 2], p1[sel_tris, 2]), p2[sel_tris, 2])
        z_max = np.maximum(np.maximum(p0[sel_tris, 2], p1[sel_tris, 2]), p2[sel_tris, 2])
        signs = np.where((normals[sel_tris, 0] * n_vec[0] + normals[sel_tris, 1] * n_vec[1]) >= 0.0, 1, -1)

        # Group by (sign, v_cluster within jitter_tol_m = 15 mm)
        for sign_val in (-1, 1):
            sm = np.nonzero(signs == sign_val)[0]
            if len(sm) == 0:
                continue
            ord_s = sm[np.argsort(v_mid[sm])]
            clusters: list[list[int]] = []
            cur = [int(ord_s[0])]
            anchor_v = float(v_mid[ord_s[0]])
            for k in range(1, len(ord_s)):
                loc_i = int(ord_s[k])
                if float(v_mid[loc_i]) - anchor_v <= jitter_tol_m:
                    cur.append(loc_i)
                else:
                    clusters.append(cur)
                    cur = [loc_i]
                    anchor_v = float(v_mid[loc_i])
            clusters.append(cur)

            for cl in clusters:
                cl_arr = np.asarray(cl, dtype=np.int64)
                cl_areas = area[sel_tris[cl_arr]]
                tot_a = float(cl_areas.sum())
                if tot_a < 0.05:
                    continue
                v_w = float(np.sum(v_mid[cl_arr] * cl_areas) / tot_a)
                jitter_mm = float((v_mid[cl_arr].max() - v_mid[cl_arr].min()) * 1000.0)
                u_ivs = _merge_1d_intervals(
                    [(float(u_min[i]), float(u_max[i])) for i in cl_arr if (u_max[i] - u_min[i]) > 0.01],
                    gap_tol=0.05,
                )
                for ua, ub in u_ivs:
                    if ub - ua < 0.15:
                        continue
                    sub_mask = (u_max[cl_arr] >= ua - 0.01) & (u_min[cl_arr] <= ub + 0.01)
                    sub_loc = cl_arr[sub_mask]
                    if len(sub_loc) == 0:
                        continue
                    sub_a = float(area[sel_tris[sub_loc]].sum())
                    if sub_a < 0.08:
                        continue
                    rects = [
                        (
                            float(u_min[i]),
                            float(z_min[i]),
                            float(u_max[i]),
                            float(z_max[i]),
                            idx_to_slot.get(int(tri_mat[sel_tris[i]]), "mat_default"),
                            float(area[sel_tris[i]]),
                        )
                        for i in sub_loc
                    ]
                    sheets_by_axis[aid].append(
                        {
                            "axis_id": aid,
                            "angle_deg": ax["angle_deg"],
                            "is_oblique": ax["is_oblique"],
                            "sign": sign_val,
                            "v": v_w,
                            "u0": ua,
                            "u1": ub,
                            "z0": float(z_min[sub_loc].min()),
                            "z1": float(z_max[sub_loc].max()),
                            "area": sub_a,
                            "jitter_mm": jitter_mm,
                            "rects": rects,
                            "n_vec": n_vec,
                            "t_vec": t_vec,
                        }
                    )

    # Pair opposing sheets (-1 and +1) into solid walls, plus preserve unpaired perimeter sheets
    walls: list[dict[str, Any]] = []
    openings: list[dict[str, Any]] = []
    column_candidates: list[dict[str, Any]] = []
    detected_thicknesses: list[float] = []

    def _uv_to_world(u: float, v: float, t_vec: np.ndarray, n_vec: np.ndarray) -> list[float]:
        xy = origin_xy + u * t_vec + v * n_vec
        return [_r(float(xy[0]), 4), _r(float(xy[1]), 4)]

    def _summarize_material_zones(rects: list[tuple[float, float, float, float, str, float]], side: str, z_cuts: list[float]) -> list[dict[str, Any]]:
        zones: list[dict[str, Any]] = []
        for i in range(len(z_cuts) - 1):
            za, zb = z_cuts[i], z_cuts[i + 1]
            if zb - za < 0.05:
                continue
            mc: dict[str, float] = collections.defaultdict(float)
            for _, rz0, _, rz1, slot, ra in rects:
                ov = min(zb, rz1) - max(za, rz0)
                if ov > 0.01:
                    frac = ov / max(rz1 - rz0, 1e-4)
                    mc[slot] += ra * frac
            if mc:
                dom = max(mc.items(), key=lambda kv: (kv[1], kv[0]))[0]
                zones.append(
                    {
                        "side": side,
                        "z0": _r(za, 4),
                        "z1": _r(zb, 4),
                        "material_slot": dom,
                        "area_m2": _r(mc[dom], 4),
                    }
                )
        return zones

    def _detect_wall_openings(
        wall_id: str,
        u0: float,
        u1: float,
        v_mid: float,
        thickness: float,
        z0_w: float,
        z1_w: float,
        angle_deg: float,
        t_vec: np.ndarray,
        n_vec: np.ndarray,
        rects: list[tuple[float, float, float, float, str, float]],
    ) -> list[dict[str, Any]]:
        """Detect 3D window and doorway subtraction boxes from (u, z) coverage gaps."""
        wall_len = u1 - u0
        wall_h = z1_w - z0_w
        if wall_len < 1.0 or wall_h < 1.5:
            return []
        z_base = max(z0_w, z_walkable)
        if z1_w - z_base < 1.5:
            return []
        # Union covered (u, z) rectangles
        boxes = [
            shapely_box(ru0, rz0, ru1, rz1)
            for ru0, rz0, ru1, rz1, _, _ in rects
            if (ru1 - ru0) > 0.02 and (rz1 - rz0) > 0.02
        ]
        if not boxes:
            return []
        covered = unary_union(boxes).buffer(0.02, join_style=2).buffer(-0.02, join_style=2)
        full_wall = shapely_box(u0, z_base, u1, z1_w)
        # Skip empty slab-skirt + ceiling-rim edges that have no actual wall body between z_walkable and z_top
        if full_wall.intersection(covered).area < 0.20 * full_wall.area:
            return []
        voids = full_wall.difference(covered)
        found: list[dict[str, Any]] = []
        for vp in sorted(_iter_polygons(voids), key=lambda g: (g.bounds[0], g.bounds[1])):
            vu0, vz0, vu1, vz1 = vp.bounds
            ow = vu1 - vu0
            oh = vz1 - vz0
            if ow < 0.45 or oh < 0.60:
                continue
            # Reject open wall ends unless framed at top by a lintel/header
            touches_u_edge = (abs(vu0 - u0) < 0.05) or (abs(vu1 - u1) < 0.05)
            has_header = vz1 < (z1_w - 0.12)
            if touches_u_edge and not has_header:
                continue
            # Reject wide unframed gaps open all the way to z1_w (e.g. open courtyard above slab skirt)
            if not has_header and (ow > 6.0 or ow > 0.65 * wall_len):
                continue
            # Require void to be reasonably rectangular (fills >= 60% of its bounding box)
            if vp.area / max(ow * oh, 1e-6) < 0.60:
                continue

            kind = "doorway" if vz0 <= (z_walkable + 0.25) else "window"
            cut_margin = 0.06
            # Avoid coplanar grazing in strict B-Rep boolean CSG by overshooting faces that touch wall bounds
            cut_vu0 = (vu0 - 0.02) if abs(vu0 - u0) <= 0.02 else vu0
            cut_vu1 = (vu1 + 0.02) if abs(vu1 - u1) <= 0.02 else vu1
            cut_vz0 = (vz0 - 0.02) if abs(vz0 - z0_w) <= 0.02 else vz0
            cut_vz1 = (vz1 + 0.02) if abs(vz1 - z1_w) <= 0.02 else vz1
            cut_ow = cut_vu1 - cut_vu0
            cut_oh = cut_vz1 - cut_vz0
            u_center = 0.5 * (cut_vu0 + cut_vu1)
            z_center = 0.5 * (cut_vz0 + cut_vz1)
            c_xy = origin_xy + u_center * t_vec + v_mid * n_vec
            cut_depth = thickness + cut_margin
            half_d = 0.5 * cut_depth
            fp2d = [
                _uv_to_world(vu0, v_mid - half_d, t_vec, n_vec),
                _uv_to_world(vu1, v_mid - half_d, t_vec, n_vec),
                _uv_to_world(vu1, v_mid + half_d, t_vec, n_vec),
                _uv_to_world(vu0, v_mid + half_d, t_vec, n_vec),
            ]
            # Snap dimensions to 50 mm for clean prototype grouping
            w_key = _r(round(cut_ow / 0.05) * 0.05, 2)
            h_key = _r(round(cut_oh / 0.05) * 0.05, 2)
            d_key = _r(round(cut_depth / 0.05) * 0.05, 2)
            found.append(
                {
                    "id": "",  # assigned after global sort
                    "kind": kind,
                    "wall_id": wall_id,
                    "center": _r_pt3((float(c_xy[0]), float(c_xy[1]), z_center), 4),
                    "size": [_r(cut_ow, 4), _r(cut_depth, 4), _r(cut_oh, 4)],
                    "clear_size": [_r(ow, 4), _r(thickness, 4), _r(oh, 4)],
                    "angle_deg": _r((angle_deg + 90.0) % 180.0, 4),
                    "z0": _r(vz0, 4),
                    "z1": _r(vz1, 4),
                    "cut_box_margin_m": cut_margin,
                    "footprint_2d": fp2d,
                    "prototype_key": f"open_{kind}_{w_key:.2f}x{d_key:.2f}x{h_key:.2f}",
                    "group": f"floor/openings_cutters/{kind}s",
                }
            )
        return found

    z_cuts = sorted(
        {
            z_bands["z_bottom"],
            z_bands["z_walkable"],
            z_bands["z_dado"],
            z_bands["z_sill"],
            z_bands["z_head"],
            z_bands["z_top"],
        }
    )

    wall_records_raw: list[dict[str, Any]] = []
    for aid, slist in sorted(sheets_by_axis.items()):
        neg_sheets = sorted([s for s in slist if s["sign"] == -1], key=lambda s: (s["v"], s["u0"]))
        pos_sheets = sorted([s for s in slist if s["sign"] == 1], key=lambda s: (s["v"], s["u0"]))
        used_pos: set[int] = set()
        used_neg: set[int] = set()

        # Pair each -n sheet with closest +n sheet forming a solid wall thickness [min_t, max_t]
        for ni, ns in enumerate(neg_sheets):
            best_pi = -1
            best_score = 1e9
            for pi, ps in enumerate(pos_sheets):
                if pi in used_pos:
                    continue
                thick = ps["v"] - ns["v"]
                if not (min_wall_thickness_m <= thick <= max_wall_thickness_m):
                    continue
                ov_u = min(ns["u1"], ps["u1"]) - max(ns["u0"], ps["u0"])
                if ov_u < 0.20:
                    continue
                ov_z = min(ns["z1"], ps["z1"]) - max(ns["z0"], ps["z0"])
                if ov_z < 0.25:
                    continue
                score = thick - 0.05 * ov_u
                if score < best_score:
                    best_score = score
                    best_pi = pi
            if best_pi >= 0:
                ps = pos_sheets[best_pi]
                used_neg.add(ni)
                used_pos.add(best_pi)
                thick = ps["v"] - ns["v"]
                detected_thicknesses.append(thick)
                ua = min(ns["u0"], ps["u0"])
                ub = max(ns["u1"], ps["u1"])
                z0_w = _snap_z_value(min(ns["z0"], ps["z0"]))
                z1_w = _snap_z_value(max(ns["z1"], ps["z1"]))
                wall_records_raw.append(
                    {
                        "axis_id": aid,
                        "angle_deg": ns["angle_deg"],
                        "is_oblique": ns["is_oblique"],
                        "u0": ua,
                        "u1": ub,
                        "v0": ns["v"],
                        "v1": ps["v"],
                        "z0": z0_w,
                        "z1": z1_w,
                        "thickness": thick,
                        "paired": True,
                        "jitter_mm": max(ns["jitter_mm"], ps["jitter_mm"]),
                        "t_vec": ns["t_vec"],
                        "n_vec": ns["n_vec"],
                        "neg_rects": ns["rects"],
                        "pos_rects": ps["rects"],
                    }
                )

        # Preserve major unpaired sheets (e.g. one-sided V2 perimeter walls) with nominal thickness
        nom_t = float(np.median(detected_thicknesses)) if detected_thicknesses else 0.25
        nom_t = max(0.15, min(0.50, nom_t))
        for is_pos, sheets_group, used_set in ((False, neg_sheets, used_neg), (True, pos_sheets, used_pos)):
            for idx_s, sh in enumerate(sheets_group):
                if idx_s in used_set:
                    continue
                span = sh["u1"] - sh["u0"]
                height = sh["z1"] - sh["z0"]
                if span < 0.80 or height < 0.80 or sh["area"] < 1.0:
                    continue
                if is_pos:
                    v0_w, v1_w = sh["v"] - nom_t, sh["v"]
                else:
                    v0_w, v1_w = sh["v"], sh["v"] + nom_t
                wall_records_raw.append(
                    {
                        "axis_id": aid,
                        "angle_deg": sh["angle_deg"],
                        "is_oblique": sh["is_oblique"],
                        "u0": sh["u0"],
                        "u1": sh["u1"],
                        "v0": v0_w,
                        "v1": v1_w,
                        "z0": _snap_z_value(sh["z0"]),
                        "z1": _snap_z_value(sh["z1"]),
                        "thickness": nom_t,
                        "paired": False,
                        "jitter_mm": sh["jitter_mm"],
                        "t_vec": sh["t_vec"],
                        "n_vec": sh["n_vec"],
                        "neg_rects": [] if is_pos else sh["rects"],
                        "pos_rects": sh["rects"] if is_pos else [],
                    }
                )

    # Sort deterministically and split compact square piers into columns vs elongated walls
    wall_records_raw.sort(key=lambda w: (w["angle_deg"], round(w["v0"], 2), round(w["u0"], 2)))
    fp_boundary = floor_footprint.boundary

    wall_counter = 0
    for rec in wall_records_raw:
        length = rec["u1"] - rec["u0"]
        thick = rec["thickness"]
        height = rec["z1"] - rec["z0"]
        t_vec, n_vec = rec["t_vec"], rec["n_vec"]
        u0, u1, v0, v1 = rec["u0"], rec["u1"], rec["v0"], rec["v1"]
        vmid = 0.5 * (v0 + v1)

        # CCW 4-vertex footprint in world XY (note t x n = -z, so order (u0,v0),(u0,v1),(u1,v1),(u1,v0) is CCW)
        fp_pts = [
            _uv_to_world(u0, v0, t_vec, n_vec),
            _uv_to_world(u0, v1, t_vec, n_vec),
            _uv_to_world(u1, v1, t_vec, n_vec),
            _uv_to_world(u1, v0, t_vec, n_vec),
        ]
        wpoly = Polygon(fp_pts)
        if wpoly.is_valid and not wpoly.is_empty:
            wpoly = orient(wpoly, sign=1.0)
            fp_pts = _clean_ring_coords(list(wpoly.exterior.coords)) or fp_pts

        all_rects = rec["neg_rects"] + rec["pos_rects"]
        mat_totals: dict[str, float] = collections.defaultdict(float)
        for _, _, _, _, slot, ra in all_rects:
            mat_totals[slot] += ra
        dom_mat = max(mat_totals.items(), key=lambda kv: (kv[1], kv[0]))[0] if mat_totals else "mat_default"

        # Classify compact isolated piers as columns (0.20..1.60m on both axes, aspect <= 2.2, tall >= 1.5m)
        if (
            rec["paired"]
            and 0.20 <= length <= 1.60
            and 0.20 <= thick <= 1.60
            and max(length, thick) / max(min(length, thick), 1e-4) <= 2.2
            and height >= 1.50
        ):
            cx_xy = origin_xy + (0.5 * (u0 + u1)) * t_vec + vmid * n_vec
            column_candidates.append(
                {
                    "center_xy": _r_pt2((float(cx_xy[0]), float(cx_xy[1])), 4),
                    "size_xy": [_r(length, 4), _r(thick, 4)],
                    "angle_deg": _r((rec["angle_deg"] + 90.0) % 180.0, 4),
                    "z0": _r(rec["z0"], 4),
                    "z1": _r(rec["z1"], 4),
                    "footprint": fp_pts,
                    "material_slot": dom_mat,
                    "poly": wpoly,
                }
            )
            continue

        wall_counter += 1
        wall_id = f"wall_{wall_counter:03d}"
        dist_ext = float(wpoly.distance(fp_boundary)) if not wpoly.is_empty else 99.0
        is_ext = dist_ext <= 0.65
        if height <= 1.35 and rec["z0"] >= z_walkable - 0.10:
            kind = "parapet"
        elif is_ext:
            kind = "exterior"
        else:
            kind = "interior"

        mat_zones = _summarize_material_zones(rec["neg_rects"], "neg", z_cuts) + _summarize_material_zones(
            rec["pos_rects"], "pos", z_cuts
        )
        group_path = (
            "floor/walls/oblique"
            if rec["is_oblique"]
            else f"floor/walls/{kind}"
        )

        walls.append(
            {
                "id": wall_id,
                "kind": kind,
                "angle_deg": _r(rec["angle_deg"], 4),
                "tangent_angle_deg": _r((rec["angle_deg"] + 90.0) % 180.0, 4),
                "is_oblique": bool(rec["is_oblique"]),
                "paired_double_sided": bool(rec["paired"]),
                "centerline": [
                    _uv_to_world(u0, vmid, t_vec, n_vec),
                    _uv_to_world(u1, vmid, t_vec, n_vec),
                ],
                "length_m": _r(length, 4),
                "thickness_m": _r(thick, 4),
                "z0": _r(rec["z0"], 4),
                "z1": _r(rec["z1"], 4),
                "footprint": fp_pts,
                "jitter_collapsed_mm": _r(rec["jitter_mm"], 3),
                "material_slot": dom_mat,
                "material_zones": mat_zones,
                "group": group_path,
            }
        )

        # Extract 3D doorway/window subtraction boxes for this wall
        wall_ops = _detect_wall_openings(
            wall_id,
            u0,
            u1,
            vmid,
            thick,
            rec["z0"],
            rec["z1"],
            rec["angle_deg"],
            t_vec,
            n_vec,
            all_rects,
        )
        openings.extend(wall_ops)

    # Deduplicate overlapping column candidates (the same square column can be paired on both 0° and 90° axes!)
    columns: list[dict[str, Any]] = []
    column_candidates.sort(key=lambda c: (round(c["center_xy"][0], 2), round(c["center_xy"][1], 2), -c["z1"] + c["z0"]))
    accepted_col_polys: list[Polygon] = []
    for cand in column_candidates:
        poly = cand["poly"]
        if any(poly.intersects(prev) and poly.intersection(prev).area > 0.30 * min(poly.area, prev.area) for prev in accepted_col_polys):
            continue
        accepted_col_polys.append(poly)
        cid = len(columns) + 1
        sx, sy = sorted(cand["size_xy"])
        h_c = cand["z1"] - cand["z0"]
        pkey = f"col_rect_{round(sx/0.05)*0.05:.2f}x{round(sy/0.05)*0.05:.2f}_h{round(h_c/0.10)*0.10:.2f}_{cand['material_slot']}"
        columns.append(
            {
                "id": f"col_{cid:03d}",
                "shape": "rect",
                "center_xy": cand["center_xy"],
                "size_xy": cand["size_xy"],
                "angle_deg": cand["angle_deg"],
                "z0": cand["z0"],
                "z1": cand["z1"],
                "footprint": cand["footprint"],
                "material_slot": cand["material_slot"],
                "prototype_key": pkey,
                "group": "floor/columns",
            }
        )

    # Assign deterministic IDs to openings
    openings.sort(key=lambda o: (o["kind"], o["wall_id"], o["center"][0], o["center"][1], o["z0"]))
    for idx_o, op in enumerate(openings, start=1):
        op["id"] = f"open_{idx_o:03d}"

    return axes, walls, columns, openings


def _extract_stairs(
    geom: dict[str, Any],
    elevations: list[dict[str, Any]],
    z_bands: dict[str, float],
    idx_to_slot: dict[int, str],
) -> list[dict[str, Any]]:
    """Extract monolithic stair flights from stepped horizontal treads (`0.10..0.35 m` risers)."""
    p0, p1, p2 = geom["p0"], geom["p1"], geom["p2"]
    normals = geom["normals"]
    area = geom["area"]
    tri_mat = geom["tri_mat"]

    z_bottom = z_bands["z_bottom"]
    z_top = z_bands["z_top"]

    # Collect candidate tread polygons at intermediate elevations
    treads: list[dict[str, Any]] = []
    for e in elevations:
        z = e["z"]
        if z <= z_bottom + 0.10 or z >= z_top - 0.10:
            continue
        if e["role"] in ("z_bottom", "z_walkable", "z_top"):
            continue
        up_polys: list[Polygon] = []
        mat_a: dict[str, float] = collections.defaultdict(float)
        for ti in e["face_indices"]:
            if normals[ti, 2] <= 0.90:
                continue
            poly = Polygon([(p0[ti, 0], p0[ti, 1]), (p1[ti, 0], p1[ti, 1]), (p2[ti, 0], p2[ti, 1])])
            if not poly.is_valid:
                poly = poly.buffer(0.0)
            if not poly.is_empty and poly.area > 1e-4:
                up_polys.append(poly)
                mat_a[idx_to_slot.get(int(tri_mat[ti]), "mat_default")] += float(area[ti])
        if not up_polys:
            continue
        dom_mat = max(mat_a.items(), key=lambda kv: (kv[1], kv[0]))[0]
        u = unary_union(up_polys).buffer(0.01, join_style=2).buffer(-0.01, join_style=2)
        for comp in _iter_polygons(u):
            if 0.12 <= comp.area <= 12.0:
                treads.append(
                    {
                        "z": z,
                        "poly": comp,
                        "cx": float(comp.centroid.x),
                        "cy": float(comp.centroid.y),
                        "area": float(comp.area),
                        "material_slot": dom_mat,
                    }
                )

    if len(treads) < 3:
        return []

    # Connected components linking adjacent risers (0.10 <= dz <= 0.35 m, xy distance <= 0.45 m)
    n = len(treads)
    adj: list[list[int]] = [[] for _ in range(n)]
    for i in range(n):
        ti = treads[i]
        for j in range(i + 1, n):
            tj = treads[j]
            dz = abs(tj["z"] - ti["z"])
            if 0.10 <= dz <= 0.35:
                if ti["poly"].distance(tj["poly"]) <= 0.45:
                    adj[i].append(j)
                    adj[j].append(i)

    visited = [False] * n
    flights: list[dict[str, Any]] = []
    for i in range(n):
        if visited[i]:
            continue
        comp_idxs: list[int] = []
        queue = collections.deque([i])
        visited[i] = True
        while queue:
            cur = queue.popleft()
            comp_idxs.append(cur)
            for nxt in adj[cur]:
                if not visited[nxt]:
                    visited[nxt] = True
                    queue.append(nxt)
        distinct_zs = sorted({treads[k]["z"] for k in comp_idxs})
        if len(distinct_zs) < 3:
            continue

        flight_treads = sorted([treads[k] for k in comp_idxs], key=lambda t: (t["z"], t["cx"], t["cy"]))
        risers = [distinct_zs[k + 1] - distinct_zs[k] for k in range(len(distinct_zs) - 1)]
        riser_h = float(np.median(risers))

        # Fit run direction from lowest tread centroid to highest tread centroid
        dx = flight_treads[-1]["cx"] - flight_treads[0]["cx"]
        dy = flight_treads[-1]["cy"] - flight_treads[0]["cy"]
        run_len = math.hypot(dx, dy)
        if run_len > 1e-4:
            dir_xy = [dx / run_len, dy / run_len]
            ang_deg = math.degrees(math.atan2(dy, dx)) % 360.0
        else:
            dir_xy = [1.0, 0.0]
            ang_deg = 0.0

        flight_union = unary_union([t["poly"] for t in flight_treads]).buffer(0.02, join_style=2).buffer(-0.02, join_style=2)
        mrr = flight_union.minimum_rotated_rectangle
        mrr_coords = list(mrr.exterior.coords)
        if len(mrr_coords) >= 4:
            e1 = math.hypot(mrr_coords[1][0] - mrr_coords[0][0], mrr_coords[1][1] - mrr_coords[0][1])
            e2 = math.hypot(mrr_coords[2][0] - mrr_coords[1][0], mrr_coords[2][1] - mrr_coords[1][1])
            width_m = min(e1, e2)
            total_run = max(e1, e2)
        else:
            width_m = 1.2
            total_run = max(run_len, 1.0)
        tread_depth = total_run / max(len(distinct_zs), 1)

        mat_votes: dict[str, float] = collections.defaultdict(float)
        tread_out: list[dict[str, Any]] = []
        for idx_t, t in enumerate(flight_treads):
            mat_votes[t["material_slot"]] += t["area"]
            rings = _poly_to_rings(t["poly"], simplify_tol=0.01, min_hole_area=0.05)
            if rings:
                tread_out.append(
                    {
                        "step_index": idx_t,
                        "z0": _r(t["z"] - riser_h, 4),
                        "z1": _r(t["z"], 4),
                        "footprint_2d": rings[0],
                    }
                )

        dom_mat = max(mat_votes.items(), key=lambda kv: (kv[1], kv[0]))[0]
        fp_rings = _poly_to_rings(flight_union, simplify_tol=0.015, min_hole_area=0.10)
        flights.append(
            {
                "id": "",  # assigned after sort
                "origin_xy": _r_pt2((flight_treads[0]["cx"], flight_treads[0]["cy"]), 4),
                "direction_xy": [_r(dir_xy[0], 4), _r(dir_xy[1], 4)],
                "angle_deg": _r(ang_deg, 3),
                "width_m": _r(width_m, 4),
                "z0": _r(distinct_zs[0] - riser_h, 4),
                "z1": _r(distinct_zs[-1], 4),
                "step_count": len(distinct_zs),
                "riser_height_m": _r(riser_h, 4),
                "tread_depth_m": _r(tread_depth, 4),
                "footprint_2d": fp_rings[0] if fp_rings else [],
                "treads": tread_out,
                "material_slot": dom_mat,
                "group": "floor/stairs",
            }
        )

    flights.sort(key=lambda f: (f["z0"], f["origin_xy"][0], f["origin_xy"][1]))
    for idx_f, fl in enumerate(flights, start=1):
        fl["id"] = f"stair_{idx_f:03d}"
    return flights


def _normal_bucket_label(n: np.ndarray) -> str:
    if n[2] >= 0.85:
        return "up"
    if n[2] <= -0.85:
        return "down"
    if abs(n[2]) <= 0.25:
        if abs(n[0]) >= 0.90:
            return "wall_x"
        if abs(n[1]) >= 0.90:
            return "wall_y"
        return "wall_oblique"
    return "sloped"


def _build_material_zone_bvh(
    geom: dict[str, Any],
    z_intervals: list[dict[str, Any]],
    idx_to_slot: dict[int, str],
    *,
    cell_size_xy_m: float = 2.0,
) -> dict[str, Any]:
    """Build deterministic Z-band material map + compact spatial BVH cell lookup."""
    normals = geom["normals"]
    area = geom["area"]
    centroids = geom["centroids"]
    tri_mat = geom["tri_mat"]
    materials = geom["materials"]
    origin_xy = geom["origin_xy"]

    # 1. Z-band dominant material slots by orientation category
    z_band_materials: list[dict[str, Any]] = []
    for iv in z_intervals:
        z0, z1 = iv["z0"], iv["z1"]
        sel = (centroids[:, 2] >= z0 - 0.02) & (centroids[:, 2] <= z1 + 0.02)
        buckets: dict[str, dict[str, float]] = collections.defaultdict(lambda: collections.defaultdict(float))
        for ti in np.nonzero(sel)[0]:
            lbl = _normal_bucket_label(normals[ti])
            slot = idx_to_slot.get(int(tri_mat[ti]), "mat_default")
            buckets[lbl][slot] += float(area[ti])
        dom_by_orient = {
            lbl: max(mc.items(), key=lambda kv: (kv[1], kv[0]))[0]
            for lbl, mc in sorted(buckets.items())
            if mc
        }
        z_band_materials.append(
            {
                "band_name": iv["name"],
                "z0": z0,
                "z1": z1,
                "dominant_by_orientation": dom_by_orient,
            }
        )

    # 2. Compact spatial BVH leaf cells indexed by (cx_cell, cy_cell, z_band_idx, normal_bucket)
    cell_votes: dict[tuple[int, int, int, str], dict[int, float]] = collections.defaultdict(
        lambda: collections.defaultdict(float)
    )
    cell_bounds: dict[tuple[int, int, int, str], list[float]] = {}

    z_edges = [iv["z0"] for iv in z_intervals] + ([z_intervals[-1]["z1"]] if z_intervals else [float(geom["bbox_max"][2])])

    for ti in range(len(area)):
        cx, cy, cz = float(centroids[ti, 0]), float(centroids[ti, 1]), float(centroids[ti, 2])
        gx = int(math.floor((cx - origin_xy[0]) / cell_size_xy_m))
        gy = int(math.floor((cy - origin_xy[1]) / cell_size_xy_m))
        gz = 0
        for bi in range(max(len(z_edges) - 1, 1)):
            if z_edges[bi] - 0.02 <= cz <= z_edges[bi + 1] + 0.02:
                gz = bi
                break
        lbl = _normal_bucket_label(normals[ti])
        key = (gx, gy, gz, lbl)
        cell_votes[key][int(tri_mat[ti])] += float(area[ti])
        if key not in cell_bounds:
            cell_bounds[key] = [cx, cy, cz, cx, cy, cz]
        else:
            b = cell_bounds[key]
            b[0] = min(b[0], cx); b[1] = min(b[1], cy); b[2] = min(b[2], cz)
            b[3] = max(b[3], cx); b[4] = max(b[4], cy); b[5] = max(b[5], cz)

    bvh_cells: list[dict[str, Any]] = []
    for key in sorted(cell_votes.keys()):
        votes = cell_votes[key]
        win_mi = max(votes.items(), key=lambda kv: (kv[1], -kv[0]))[0]
        b = cell_bounds[key]
        bvh_cells.append(
            {
                "cell_key": [key[0], key[1], key[2]],
                "normal_bucket": key[3],
                "bbox_min": _r_pt3((b[0], b[1], b[2]), 3),
                "bbox_max": _r_pt3((b[3], b[4], b[5]), 3),
                "material_slot": idx_to_slot.get(win_mi, "mat_default"),
                "source_material": materials[win_mi] if 0 <= win_mi < len(materials) else "default",
                "area_m2": _r(votes[win_mi], 4),
            }
        )

    return {
        "cell_size_xy_m": cell_size_xy_m,
        "z_band_materials": z_band_materials,
        "bvh_cells": bvh_cells,
    }


def query_material_zone(
    blueprint: dict[str, Any],
    point: tuple[float, float, float] | list[float],
    normal: tuple[float, float, float] | list[float],
) -> str:
    """Deterministic BVH material-zone lookup `(point, normal) -> material_slot`."""
    mz = blueprint.get("material_zones") or {}
    cells = mz.get("bvh_cells") or []
    if not cells:
        slots = blueprint.get("material_slots") or []
        return slots[0]["slot_name"] if slots else "mat_default"

    n_arr = np.asarray(normal, dtype=np.float64)
    n_len = float(np.linalg.norm(n_arr))
    if n_len > 1e-9:
        n_arr = n_arr / n_len
    lbl = _normal_bucket_label(n_arr)
    px, py, pz = float(point[0]), float(point[1]), float(point[2])

    best_slot: str | None = None
    best_dist = float("inf")
    for prefer_same_bucket in (True, False):
        for cell in cells:
            if prefer_same_bucket and cell["normal_bucket"] != lbl:
                continue
            b0 = cell["bbox_min"]
            b1 = cell["bbox_max"]
            dx = max(b0[0] - px, 0.0, px - b1[0])
            dy = max(b0[1] - py, 0.0, py - b1[1])
            dz = max(b0[2] - pz, 0.0, pz - b1[2])
            d2 = dx * dx + dy * dy + dz * dz
            if d2 < best_dist:
                best_dist = d2
                best_slot = cell["material_slot"]
        if best_slot is not None:
            return best_slot
    return "mat_default"


def _build_sculta_scene_partitions(
    slabs: list[dict[str, Any]],
    walls: list[dict[str, Any]],
    columns: list[dict[str, Any]],
    openings: list[dict[str, Any]],
    stairs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Emit Sculta `group()` hierarchy and `inst()` prototype partitions for Stage 2 (`MRE-3`)."""
    group_members: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    group_z: dict[tuple[str, str], list[float]] = {}
    group_cat: dict[tuple[str, str], str] = {}

    def _reg(gpath: str, mat_slot: str, cat: str, mid: str, z0: float, z1: float) -> None:
        k = (gpath, mat_slot)
        group_members[k].append(mid)
        group_cat[k] = cat
        if k not in group_z:
            group_z[k] = [z0, z1]
        else:
            group_z[k][0] = min(group_z[k][0], z0)
            group_z[k][1] = max(group_z[k][1], z1)

    for s in slabs:
        _reg(s["group"], s["material_slot"], "slab", s["id"], s["z0"], s["z1"])
    for w in walls:
        _reg(w["group"], w["material_slot"], "wall", w["id"], w["z0"], w["z1"])
    for c in columns:
        _reg(c["group"], c["material_slot"], "column", c["id"], c["z0"], c["z1"])
    for o in openings:
        _reg(o["group"], "_cutter", "opening_cutter", o["id"], o["z0"], o["z1"])
    for st in stairs:
        _reg(st["group"], st["material_slot"], "stair", st["id"], st["z0"], st["z1"])

    groups: list[dict[str, Any]] = []
    for k in sorted(group_members.keys()):
        gpath, mslot = k
        groups.append(
            {
                "group_path": gpath,
                "category": group_cat[k],
                "material_slot": mslot,
                "z_range": [_r(group_z[k][0], 4), _r(group_z[k][1], 4)],
                "member_ids": sorted(group_members[k]),
            }
        )

    # Deduplicated `inst()` prototypes for columns and opening cutters
    proto_buckets: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    proto_meta: dict[str, dict[str, Any]] = {}

    for c in columns:
        pk = c["prototype_key"]
        proto_buckets[pk].append(
            {
                "id": c["id"],
                "at": _r_pt3((c["center_xy"][0], c["center_xy"][1], c["z0"]), 4),
                "rot": [0.0, 0.0, _r(c["angle_deg"], 4)],
                "scale": [1.0, 1.0, 1.0],
            }
        )
        proto_meta[pk] = {
            "kind": "column",
            "source_group": c["group"],
            "material_slot": c["material_slot"],
            "shape_spec": {
                "primitive": "box" if c["shape"] == "rect" else "cyl",
                "size_xy": c["size_xy"],
                "height": _r(c["z1"] - c["z0"], 4),
                "pivot": "base",
            },
        }

    for o in openings:
        pk = o["prototype_key"]
        proto_buckets[pk].append(
            {
                "id": o["id"],
                "at": o["center"],
                "rot": [0.0, 0.0, _r(o["angle_deg"], 4)],
                "scale": [1.0, 1.0, 1.0],
            }
        )
        proto_meta[pk] = {
            "kind": f"opening_cutter_{o['kind']}",
            "source_group": o["group"],
            "material_slot": "_cutter",
            "shape_spec": {
                "primitive": "box",
                "size": o["size"],
                "pivot": "center",
            },
        }

    instances: list[dict[str, Any]] = []
    for pk in sorted(proto_buckets.keys()):
        meta = proto_meta[pk]
        placements = sorted(proto_buckets[pk], key=lambda p: p["id"])
        instances.append(
            {
                "prototype_id": pk,
                "kind": meta["kind"],
                "source_group": meta["source_group"],
                "material_slot": meta["material_slot"],
                "shape_spec": meta["shape_spec"],
                "count": len(placements),
                "placements": placements,
            }
        )

    return {
        "groups": groups,
        "instances": instances,
    }


def extract_blueprint_from_payload(
    payload: dict[str, Any],
    *,
    floor_id: str = "FLOOR",
    source_mesh_path: str | pathlib.Path | None = None,
    use_sculta: bool = True,
    jitter_tol_m: float = 0.015,
) -> dict[str, Any]:
    """Extract a deterministic Stage 1 blueprint dict from a normalized mesh payload."""
    geom = _prepare_triangles(payload)
    material_slots, idx_to_slot = _build_material_slots(geom)
    elevations = _cluster_horizontal_elevations(geom, idx_to_slot, z_jitter_tol_m=jitter_tol_m)
    z_bands = _identify_z_bands(geom, elevations)

    slabs, floor_footprint = _extract_slabs(geom, elevations, z_bands, idx_to_slot)
    wall_axes, walls, columns, openings = _extract_walls_columns_openings(
        geom,
        z_bands,
        floor_footprint,
        idx_to_slot,
        jitter_tol_m=jitter_tol_m,
    )

    # Refine z_sill and z_head from actual detected window/doorway boxes when available
    win_sills = [o["z0"] for o in openings if o["kind"] == "window"]
    op_heads = [o["z1"] for o in openings]
    if win_sills:
        z_bands["z_sill"] = _snap_z_value(float(np.median(win_sills)))
    if op_heads:
        z_bands["z_head"] = _snap_z_value(float(np.median(op_heads)))

    z_intervals = _build_z_intervals(z_bands)
    stairs = _extract_stairs(geom, elevations, z_bands, idx_to_slot)

    # Run native Rust Sculta `inspect` + `section(part, z_mid)` read-only telemetry if file exists
    sculta_info: dict[str, Any] = {"enabled": False, "sections": []}
    mesh_file = pathlib.Path(source_mesh_path) if source_mesh_path else (
        pathlib.Path(payload["source_path"]) if payload.get("source_path") else None
    )
    if use_sculta and mesh_file and mesh_file.exists():
        section_zs = [iv["z_mid"] for iv in z_intervals]
        try:
            insp = sculta_bridge.inspect_glb(mesh_file, section_zs=section_zs)
            sec_by_z = {round(s["z"], 3): s for s in insp.get("sections", [])}
            for iv in z_intervals:
                iv["sculta_section"] = sec_by_z.get(round(iv["z_mid"], 3))
            sculta_info = {
                "enabled": True,
                "ok": bool(insp.get("ok")),
                "vertices": insp.get("vertices"),
                "faces": insp.get("faces"),
                "watertight": insp.get("watertight"),
                "non_manifold": insp.get("non_manifold"),
                "boundary_edges": insp.get("boundary_edges"),
                "volume": insp.get("volume"),
                "sections": insp.get("sections", []),
            }
        except Exception as exc:  # pragma: no cover - graceful offline fallback
            sculta_info = {"enabled": False, "error": str(exc), "sections": []}

    material_zones = _build_material_zone_bvh(geom, z_intervals, idx_to_slot)
    scene_partitions = _build_sculta_scene_partitions(slabs, walls, columns, openings, stairs)

    # Strip internal face_indices from serialized elevations
    elev_out = [
        {k: v for k, v in e.items() if k != "face_indices"}
        for e in elevations
    ]

    max_z_jitter_mm = max((e["jitter_collapsed_mm"] for e in elev_out), default=0.0)
    max_wall_jitter_mm = max((w["jitter_collapsed_mm"] for w in walls), default=0.0)

    blueprint: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "floor_id": floor_id,
        "units": "m",
        "up_axis": "Z",
        "read_only_source": str(mesh_file) if mesh_file else "<in-memory>",
        "world_bbox": {
            "min": _r_pt3(geom["bbox_min"].tolist(), 4),
            "max": _r_pt3(geom["bbox_max"].tolist(), 4),
            "size": _r_pt3((geom["bbox_max"] - geom["bbox_min"]).tolist(), 4),
        },
        "local_origin_xy": _r_pt2(geom["origin_xy"].tolist(), 4),
        "jitter_collapse_tol_m": jitter_tol_m,
        "z_bands": {
            **z_bands,
            "all_elevations": elev_out,
            "z_intervals": z_intervals,
        },
        "dominant_wall_angles": wall_axes,
        "slabs": slabs,
        "walls": walls,
        "columns": columns,
        "openings": openings,
        "stairs": stairs,
        "material_slots": material_slots,
        "material_zones": material_zones,
        "sculta_scene_partitions": scene_partitions,
        "sculta_inspection": sculta_info,
        "extraction_metrics": {
            "raw_vertices": int(len(geom["verts"])),
            "raw_triangles": int(len(geom["area"])),
            "material_slot_count": len(material_slots),
            "elevation_cluster_count": len(elev_out),
            "slab_count": len(slabs),
            "wall_count": len(walls),
            "oblique_wall_count": sum(1 for w in walls if w["is_oblique"]),
            "column_count": len(columns),
            "opening_count": len(openings),
            "doorway_count": sum(1 for o in openings if o["kind"] == "doorway"),
            "window_count": sum(1 for o in openings if o["kind"] == "window"),
            "stair_flight_count": len(stairs),
            "bvh_cell_count": len(material_zones["bvh_cells"]),
            "sculta_group_count": len(scene_partitions["groups"]),
            "sculta_instance_prototype_count": len(scene_partitions["instances"]),
            "max_z_jitter_collapsed_mm": _r(max_z_jitter_mm, 3),
            "max_wall_jitter_collapsed_mm": _r(max_wall_jitter_mm, 3),
        },
    }

    # Deterministic content SHA-256 excluding source path & external sculta runtime diagnostics
    hash_payload = {
        k: v
        for k, v in blueprint.items()
        if k not in ("read_only_source", "sculta_inspection")
    }
    canonical = json.dumps(hash_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    blueprint["blueprint_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return blueprint


def extract_blueprint(
    mesh_path: str | pathlib.Path,
    *,
    floor_id: str | None = None,
    out_json: str | pathlib.Path | None = None,
    use_sculta: bool = True,
    jitter_tol_m: float = 0.015,
    up_axis: str = "auto",
) -> dict[str, Any]:
    """Extract a deterministic blueprint from a read-only mesh file and optionally write JSON."""
    p = pathlib.Path(mesh_path).resolve()
    payload = load_reference_mesh(p, up_axis=up_axis)
    fid = floor_id or p.stem.split(".")[0]
    bp = extract_blueprint_from_payload(
        payload,
        floor_id=fid,
        source_mesh_path=p,
        use_sculta=use_sculta,
        jitter_tol_m=jitter_tol_m,
    )
    bp["axis_normalized"] = payload.get("axis_normalized", "z_up_native")
    if out_json:
        out_p = pathlib.Path(out_json).resolve()
        out_norm = str(out_p).replace("\\", "/").lower()
        if (
            out_p.parent == p.parent
            or "04-corllenium-building-model-repair" in out_norm
            or "01_deployed_production" in out_norm
        ):
            raise ValueError(
                f"Refusing to write output inside read-only reference mesh directory: {p.parent}"
            )
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(bp, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return bp


def summarize_blueprint(blueprint: dict[str, Any]) -> dict[str, Any]:
    """Return a concise QA summary of a blueprint suitable for reports & review attachments."""
    zb = blueprint["z_bands"]
    return {
        "schema_version": blueprint["schema_version"],
        "floor_id": blueprint["floor_id"],
        "blueprint_sha256": blueprint["blueprint_sha256"],
        "world_bbox": blueprint["world_bbox"],
        "z_bands": {
            k: zb[k]
            for k in ("z_bottom", "z_walkable", "z_dado", "z_sill", "z_head", "z_top")
        },
        "dominant_wall_angles": blueprint["dominant_wall_angles"],
        "extraction_metrics": blueprint["extraction_metrics"],
        "sculta_sections": [
            {
                "band": iv["name"],
                "z_mid": iv["z_mid"],
                "sculta_section": iv["sculta_section"],
            }
            for iv in zb.get("z_intervals", [])
        ],
        "top_material_slots": [
            {
                "slot_name": m["slot_name"],
                "source_material": m["source_material"],
                "texture_path": m["texture_path"],
                "total_area_m2": m["total_area_m2"],
            }
            for m in blueprint.get("material_slots", [])[:8]
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Engine V3 Stage 1 (MRE-2): Architectural Solid Blueprint Extractor"
    )
    parser.add_argument("mesh", help="Read-only path to reference .obj or .glb floor mesh")
    parser.add_argument("--floor-id", default="", help="Canonical floor identifier (e.g. CHTM_Floor_4B)")
    parser.add_argument("--out", default="", help="Output path for blueprint JSON (must be outside reference dir)")
    parser.add_argument("--summary-out", default="", help="Optional output path for concise summary JSON")
    parser.add_argument("--jitter-tol", type=float, default=0.015, help="Sub-voxel jitter collapse tolerance in metres (default: 0.015)")
    parser.add_argument("--no-sculta", action="store_true", help="Skip external Sculta CLI section(z) inspection")
    args = parser.parse_args(argv)

    bp = extract_blueprint(
        args.mesh,
        floor_id=args.floor_id or None,
        out_json=args.out or None,
        use_sculta=not args.no_sculta,
        jitter_tol_m=args.jitter_tol,
    )
    summary = summarize_blueprint(bp)
    if args.summary_out:
        sp = pathlib.Path(args.summary_out).resolve()
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
