"""Per-floor Engine v2 specification loader and floating detached geometry purge."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import trimesh

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FLOORS_DIR = _REPO_ROOT / "config" / "floors"

_DEFAULT_FLOATING_PURGE: dict[str, Any] = {
    "enabled": True,
    "weld_m": 0.02,
    "min_gap_m": 0.08,
    "max_component_area_m2": 18.0,
    "cantilever_gap_m": 0.03,
    "cantilever_far_m": 0.40,
    "cantilever_max_tris": 12,
    "cantilever_max_area_m2": 2.5,
    "keep_bboxes": [],
}

_DEFAULT_SOLID_REBUILD: dict[str, Any] = {
    "seal_floor_plinths": True,
    "strip_stray_untex_teal": True,
    "fix_brs_facade_tiles": False,
    "preserve_non_walkable_podium_tops": True,
    "uniform_white_top_caps": False,
    "smooth_underside_slab": False,
    "underside_slab_depth_m": 1.0,
}


def load_floor_spec(
    building: str,
    floor: str,
    *,
    profile_path: Path | None = None,
    floors_dir: Path | None = None,
) -> dict[str, Any]:
    """Load building defaults and deep-merge `config/floors/<BLDG>/<FLOOR>.json` if present."""
    from engine.fixes.structural_solidifier import load_building_profile

    bldg = building.upper()
    fl_key = floor.replace("Floor_", "").upper()
    base = load_building_profile(bldg, fl_key, profile_path=profile_path)
    fl_cfg = dict(base.get("floor_cfg") or {})

    root_dir = floors_dir or DEFAULT_FLOORS_DIR
    spec_path = root_dir / bldg / f"{fl_key}.json"
    file_spec: dict[str, Any] = {}
    if spec_path.is_file():
        file_spec = json.loads(spec_path.read_text(encoding="utf-8"))

    for key in ("subdir", "unit", "v1_subdir", "floor_z", "strip_z", "cap_z", "clip_bbox", "raw_from_v1_obj", "expected_max_x", "source_zup_obj"):
        if key in file_spec:
            fl_cfg[key] = file_spec[key]

    solid_rebuild = dict(_DEFAULT_SOLID_REBUILD)
    for key in ("seal_floor_plinths", "strip_stray_untex_teal", "fix_brs_facade_tiles", "uniform_white_top_caps", "smooth_underside_slab"):
        if key in fl_cfg:
            solid_rebuild[key] = bool(fl_cfg[key])
    if "underside_slab_depth_m" in fl_cfg and fl_cfg["underside_slab_depth_m"] is not None:
        solid_rebuild["underside_slab_depth_m"] = float(fl_cfg["underside_slab_depth_m"])
    if isinstance(file_spec.get("solid_rebuild"), dict):
        solid_rebuild.update(file_spec["solid_rebuild"])
    for key in ("seal_floor_plinths", "strip_stray_untex_teal", "fix_brs_facade_tiles", "uniform_white_top_caps", "smooth_underside_slab"):
        fl_cfg[key] = bool(solid_rebuild.get(key, fl_cfg.get(key, False)))
    fl_cfg["underside_slab_depth_m"] = float(solid_rebuild.get("underside_slab_depth_m", fl_cfg.get("underside_slab_depth_m", 1.0)))
    fl_cfg["cover_bays"] = list(solid_rebuild.get("cover_bays") or fl_cfg.get("cover_bays") or [])
    fl_cfg["stair_cut_boxes"] = list(solid_rebuild.get("stair_cut_boxes") or fl_cfg.get("stair_cut_boxes") or [])

    floating_purge = copy.deepcopy(_DEFAULT_FLOATING_PURGE)
    if isinstance(file_spec.get("floating_purge"), dict):
        floating_purge.update(file_spec["floating_purge"])

    out = dict(base)
    out["building"] = bldg
    out["floor_key"] = fl_key
    out["floor_cfg"] = fl_cfg
    out["spec_path"] = str(spec_path) if spec_path.is_file() else None
    out["protected_voids"] = list(file_spec.get("protected_voids") or [])
    out["floating_purge"] = floating_purge
    out["solid_rebuild"] = solid_rebuild
    out["qa_views"] = list(file_spec.get("qa_views") or ["overview"])
    return out


def detect_floating_detached_faces(
    positions: np.ndarray,
    face_v: np.ndarray,
    *,
    weld_m: float = 0.02,
    min_gap_m: float = 0.08,
    max_component_area_m2: float = 18.0,
    cantilever_gap_m: float = 0.03,
    cantilever_far_m: float = 0.40,
    cantilever_max_tris: int = 12,
    cantilever_max_area_m2: float = 2.5,
    keep_bboxes: Sequence[Sequence[float]] = (),
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Identify disconnected floating islands and detached cantilever scraps via pure numpy + closest_point."""
    pos = np.asarray(positions, dtype=np.float64)
    fv = np.asarray(face_v, dtype=np.int64)
    n_faces = len(fv)
    if n_faces == 0 or len(pos) == 0:
        return np.zeros(n_faces, dtype=bool), []

    tris = pos[fv]
    cr = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    areas = 0.5 * np.linalg.norm(cr, axis=1)

    vq = np.round(pos / max(float(weld_m), 1e-4)).astype(np.int64)
    _, inv = np.unique(vq, axis=0, return_inverse=True)
    n_uniq = int(inv.max()) + 1
    parent = list(range(n_uniq))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, c in inv[fv]:
        ra, rb, rc = _find(int(a)), _find(int(b)), _find(int(c))
        if ra != rb:
            parent[rb] = ra
        if ra != rc:
            parent[rc] = ra

    roots = np.array([_find(int(v)) for v in inv[fv[:, 0]]], dtype=np.int64)
    uniq, _ = np.unique(roots, return_counts=True)
    if len(uniq) <= 1:
        return np.zeros(n_faces, dtype=bool), []

    comp_areas = {int(r): float(areas[roots == r].sum()) for r in uniq}
    main_r = max(comp_areas, key=comp_areas.get)
    main_tris = tris[roots == main_r]
    t_min = main_tris.min(axis=1)
    t_max = main_tris.max(axis=1)

    keep_boxes = [tuple(float(v) for v in b[:6]) for b in (keep_bboxes or ()) if len(b) >= 6]
    flag_mask = np.zeros(n_faces, dtype=bool)
    items: list[dict[str, Any]] = []

    for r in uniq:
        r_i = int(r)
        if r_i == main_r:
            continue
        fm = roots == r_i
        comp_area = comp_areas[r_i]
        comp_tris = int(fm.sum())
        pts = tris[fm].reshape(-1, 3)
        cmin = pts.min(axis=0)
        cmax = pts.max(axis=0)
        cen = 0.5 * (cmin + cmax)

        if any(x0 <= cen[0] <= x1 and y0 <= cen[1] <= y1 and z0 <= cen[2] <= z1 for x0, x1, y0, y1, z0, z1 in keep_boxes):
            continue

        extrema = np.vstack(
            [
                pts[np.argmin(pts[:, 0])],
                pts[np.argmax(pts[:, 0])],
                pts[np.argmin(pts[:, 1])],
                pts[np.argmax(pts[:, 1])],
                pts[np.argmin(pts[:, 2])],
                pts[np.argmax(pts[:, 2])],
            ]
        )
        sample = np.vstack([pts[::max(1, len(pts) // 24)], extrema])
        dists: list[float] = []
        for pt in sample:
            d_pt = 99.0
            for pad in (0.25, 1.0, 4.0):
                sub = np.flatnonzero(
                    (t_max[:, 0] >= pt[0] - pad) & (t_min[:, 0] <= pt[0] + pad)
                    & (t_max[:, 1] >= pt[1] - pad) & (t_min[:, 1] <= pt[1] + pad)
                    & (t_max[:, 2] >= pt[2] - pad) & (t_min[:, 2] <= pt[2] + pad)
                )
                if len(sub) > 0:
                    cp = trimesh.triangles.closest_point(main_tris[sub], np.broadcast_to(pt, (len(sub), 3)))
                    d_pt = float(np.linalg.norm(cp - pt, axis=1).min())
                    break
            dists.append(d_pt)

        dmin = min(dists) if dists else 99.0
        dmax = max(dists) if dists else 99.0

        is_detached = (dmin >= min_gap_m) and (comp_area <= max_component_area_m2)
        is_cantilever = (
            (dmin >= cantilever_gap_m)
            and (dmax >= cantilever_far_m)
            and (comp_tris <= cantilever_max_tris)
            and (comp_area <= cantilever_max_area_m2)
        )
        if is_detached or is_cantilever:
            flag_mask |= fm
            items.append({
                "tris": comp_tris,
                "area_m2": round(comp_area, 3),
                "dmin_m": round(dmin, 3),
                "dmax_m": round(dmax, 3),
                "bbox": [round(float(x), 3) for x in (*cmin.tolist(), *cmax.tolist())],
                "reason": "detached" if is_detached else "cantilever_scrap",
            })

    items.sort(key=lambda d: (-d["area_m2"], -d["dmin_m"]))
    return flag_mask, items


def build_solidifier_config_from_spec(spec: dict[str, Any]) -> Any:
    """Build a `SolidifierConfig` from a merged per-floor spec dict."""
    from engine.fixes.structural_solidifier import SolidifierConfig

    fl_cfg = spec.get("floor_cfg") or {}
    cols_raw = spec.get("columns_json")
    clip_raw = fl_cfg.get("clip_bbox")
    fp = spec.get("floating_purge") or {}
    keep_raw = fp.get("keep_bboxes") or ()
    return SolidifierConfig(
        building=str(spec.get("building") or ""),
        floor=str(spec.get("floor_key") or ""),
        floor_z=float(fl_cfg["floor_z"]) if fl_cfg.get("floor_z") is not None else None,
        strip_roof_z=float(fl_cfg["strip_z"]) if fl_cfg.get("strip_z") is not None else None,
        cap_walls_z=float(fl_cfg["cap_z"]) if fl_cfg.get("cap_z") is not None else None,
        columns_json=Path(cols_raw) if cols_raw else None,
        clip_bbox=tuple(float(c) for c in clip_raw) if clip_raw else None,
        strip_stray_untex_teal=bool(fl_cfg.get("strip_stray_untex_teal", True)),
        fix_brs_facade_tiles=bool(fl_cfg.get("fix_brs_facade_tiles", False)),
        seal_floor_plinths=bool(fl_cfg.get("seal_floor_plinths", True)),
        uniform_white_top_caps=bool(fl_cfg.get("uniform_white_top_caps", False)),
        smooth_underside_slab=bool(fl_cfg.get("smooth_underside_slab", False)),
        underside_slab_depth_m=float(fl_cfg.get("underside_slab_depth_m", 1.0)),
        cover_bays=tuple(dict(cb) for cb in (fl_cfg.get("cover_bays") or ())),
        stair_cut_boxes=tuple(dict(sb) for sb in (fl_cfg.get("stair_cut_boxes") or ())),
        purge_floating_detached=bool(fp.get("enabled", True)),
        floating_keep_bboxes=tuple(tuple(float(x) for x in b[:6]) for b in keep_raw if len(b) >= 6),
    )
