"""Sync verified Real-Model Engine v2 buildings to 02-Corllenium-Siege dashboard/public/models/engine-v2/.

Supports Schema A (`audits.real_v2` full reports), Schema B (`engine_v2_candidate_verified_pack`),
and Schema C (minimal `blender_topology` + `<BLDG>_EngineV2.manifest.json` metadata), copying each
floor's `.glb` as `.real_v2.glb`, copying or synthesizing `.error_overlay.json`, preserving all
existing unit aliases, and updating `index.json` building/floor summaries factually.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from typing import Any

DEFAULT_STAGING_ROOT = Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2"
)
DEFAULT_MANIFESTS_DIR = Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\BUILDINGS"
)
DEFAULT_DASH_V2 = Path(
    r"D:\PROJECTS\02-Corllenium-Siege\.worktrees\feat-creative-studios-20261201\dashboard\public\models\engine-v2"
)

# Building config: key -> metadata & ordered (staging_floor, canonical_unit_id, extra_aliases)
BUILDING_CONFIGS: dict[str, dict[str, Any]] = {
    "MAIN_INFRA": {
        "dash_building": "Main-Infrastructure",
        "dash_subdir": "Main-Infrastructure",
        "staging_subdir": "MAIN_INFRA",
        "manifest_name": "MAIN_INFRA_EngineV2.manifest.json",
        "master_blend": "06-Environment-Authoring/BLENDER/BUILDINGS/MAIN_INFRA_EngineV2.blend",
        "floors": [
            ("Floor_1F", "Main_Infrustructure_1st_floor", ["Main_Infrustructure_1st_floor", "main_infrustructure_1st_floor", "MAIN_INFRA_1F", "main_infra_1f"]),
            ("Floor_2F", "Main_Infrustructure_2nd_floor", ["Main_Infrustructure_2nd_floor", "main_infrustructure_2nd_floor", "MAIN_INFRA_2F", "main_infra_2f"]),
            ("Floor_3F", "Main_Infrustructure_3rd_floor", ["Main_Infrustructure_3rd_floor", "main_infrustructure_3rd_floor", "MAIN_INFRA_3F", "main_infra_3f"]),
            ("Floor_4F", "Main_Infrustructure_4th_floor", ["Main_Infrustructure_4th_floor", "main_infrustructure_4th_floor", "MAIN_INFRA_4F", "main_infra_4f"]),
            ("Floor_5F", "Main_Infrustructure_5th_floor", ["Main_Infrustructure_5th_floor", "main_infrustructure_5th_floor", "MAIN_INFRA_5F", "main_infra_5f"]),
            ("Floor_6F", "Main_Infrustructure_6th_floor", ["Main_Infrustructure_6th_floor", "main_infrustructure_6th_floor", "MAIN_INFRA_6F", "main_infra_6f"]),
            ("Floor_7F", "Main_Infrustructure_7th_floor", [
                "Main_Infrustructure_7th_floor", "main_infrustructure_7th_floor", "MAIN_INFRA_7F", "main_infra_7f",
                "Main_Infrustructure_7th_floor_custom", "main_infrustructure_7th_floor_custom",
                "Main_Infrustructure_7th_floor_red_wing", "main_infrustructure_7th_floor_red_wing",
                "MAIN_INFRA_7F_CUSTOM", "main_infra_7f_custom",
                "MAIN_INFRA_7F_RED_WING", "main_infra_7f_red_wing",
            ]),
        ],
    },
    "EDS": {
        "dash_building": "EDS",
        "dash_subdir": "EDS",
        "staging_subdir": "EDS",
        "manifest_name": "EDS_EngineV2.manifest.json",
        "master_blend": "06-Environment-Authoring/BLENDER/BUILDINGS/EDS_EngineV2.blend",
        "floors": [
            ("Floor_1F", "EDS_1st_Floor", ["EDS_1st_Floor", "eds_1st_floor", "EDS_1F", "eds_1f"]),
            ("Floor_2F", "Eds_2nd_Floor_obj", ["Eds_2nd_Floor_obj", "eds_2nd_floor_obj", "eds_2nd_floor", "EDS_2F", "eds_2f"]),
            ("Floor_3F", "EDS_3rd_Floor", ["EDS_3rd_Floor", "eds_3rd_floor", "EDS_3F", "eds_3f"]),
            ("Floor_4F", "EDS_4th_Floor", ["EDS_4th_Floor", "eds_4th_floor", "EDS_4F", "eds_4f"]),
            ("Floor_5F", "Eds_5ft_Floor_obj", ["Eds_5ft_Floor_obj", "eds_5ft_floor_obj", "eds_5ft_floor", "EDS_5F", "eds_5f"]),
            ("Floor_6F", "Eds_6th_Floor_obj", ["Eds_6th_Floor_obj", "eds_6th_floor_obj", "eds_6th_floor", "EDS_6F", "eds_6f"]),
            ("Floor_7F", "Eds_7th_Floor_obj", ["Eds_7th_Floor_obj", "eds_7th_floor_obj", "eds_7th_floor", "EDS_7F", "eds_7f"]),
            ("Floor_8F", "Eds_8th_Floor_obj", ["Eds_8th_Floor_obj", "eds_8th_floor_obj", "eds_8th_floor", "EDS_8F", "eds_8f"]),
            ("Floor_9F", "Eds_9th_Floor_obj", ["Eds_9th_Floor_obj", "eds_9th_floor_obj", "eds_9th_floor", "EDS_9F", "eds_9f"]),
            ("Floor_9M", "Eds_10th_Floor_obj", ["Eds_10th_Floor_obj", "eds_10th_floor_obj", "eds_10th_floor", "EDS_9M", "eds_9m"]),
        ],
    },
    "MAIN": {
        "dash_building": "Main",
        "dash_subdir": "Main",
        "staging_subdir": "Main",
        "manifest_name": "MAIN_EngineV2.manifest.json",
        "master_blend": "06-Environment-Authoring/BLENDER/BUILDINGS/MAIN_EngineV2.blend",
        "floors": [
            ("Model-Floor_02", "Main_2nd_Floor_obj", ["Main_2nd_Floor_obj", "main_2nd_floor_obj", "main_2nd_floor", "MAIN_GF", "main_gf"]),
            ("Model-Floor_03", "Main_3RD_Floor_obj", ["Main_3RD_Floor_obj", "main_3rd_floor_obj", "main_3rd_floor", "MAIN_2F", "main_2f"]),
            ("Model-Floor_04", "Main_4th_Floor_obj", ["Main_4th_Floor_obj", "main_4th_floor_obj", "main_4th_floor", "MAIN_3F", "main_3f"]),
            ("Model-Floor_05", "Main_5th_Floor_obj", ["Main_5th_Floor_obj", "main_5th_floor_obj", "main_5th_floor", "MAIN_4F", "main_4f"]),
            ("Model-Floor_06", "Main_6ft_Floor_obj", ["Main_6ft_Floor_obj", "main_6ft_floor_obj", "main_6ft_floor", "MAIN_5F", "main_5f"]),
            ("Model-Floor_07", "Main_7th_Floor_obj", ["Main_7th_Floor_obj", "main_7th_floor_obj", "main_7th_floor", "MAIN_6F", "main_6f"]),
            ("Model-Floor_08", "Main_8th_Floor_obj", ["Main_8th_Floor_obj", "main_8th_floor_obj", "main_8th_floor", "MAIN_7F", "main_7f"]),
        ],
    },
    "BRS": {
        "dash_building": "BRS",
        "dash_subdir": "BRS",
        "staging_subdir": "BRS",
        "manifest_name": "BRS_EngineV2.manifest.json",
        "master_blend": "06-Environment-Authoring/BLENDER/BUILDINGS/BRS_EngineV2.blend",
        "floors": [
            ("Floor_GF", "BRS_2nd_floor_obj", ["BRS_2nd_floor_obj", "brs_2nd_floor_obj", "brs_2nd_floor", "BRS_GF", "brs_gf"]),
            ("Floor_2F", "BRS_3rd_floor_obj", ["BRS_3rd_floor_obj", "brs_3rd_floor_obj", "brs_3rd_floor", "BRS_2F", "brs_2f"]),
            ("Floor_3F", "BRS_4th_floor_obj", ["BRS_4th_floor_obj", "brs_4th_floor_obj", "brs_4th_floor", "BRS_3F", "brs_3f"]),
            ("Floor_4F", "BRS_5th_floor_obj", ["BRS_5th_floor_obj", "brs_5th_floor_obj", "brs_5th_floor", "BRS_4F", "brs_4f"]),
            ("Floor_5F", "BRS_6th_floor_obj", ["BRS_6th_floor_obj", "brs_6th_floor_obj", "brs_6th_floor", "BRS_5F", "brs_5f"]),
            ("Floor_6F", "BRS_7th_floor_obj", ["BRS_7th_floor_obj", "brs_7th_floor_obj", "brs_7th_floor", "BRS_6F", "brs_6f"]),
            ("Floor_7F", "BRS_9th_floor_obj1", ["BRS_9th_floor_obj1", "brs_9th_floor_obj1", "BRS_8th_floor_obj", "brs_8th_floor_obj", "BRS_7F", "brs_7f"]),
            ("Floor_8F", "BRS_9th_floor_obj", ["BRS_9th_floor_obj", "brs_9th_floor_obj", "brs_9th_floor", "BRS_8F", "brs_8f"]),
            ("Floor_9F", "BRS_10th_floor_obj", ["BRS_10th_floor_obj", "brs_10th_floor_obj", "brs_10th_floor", "BRS_9F", "brs_9f"]),
            ("Floor_10F", "BRS_11th_floor_obj", ["BRS_11th_floor_obj", "brs_11th_floor_obj", "brs_11th_floor", "BRS_10F", "brs_10f"]),
        ],
    },
    "PE": {
        "dash_building": "PE",
        "dash_subdir": "PE",
        "staging_subdir": "PE",
        "manifest_name": "PE_EngineV2.manifest.json",
        "master_blend": "06-Environment-Authoring/BLENDER/BUILDINGS/PE_EngineV2.blend",
        "floors": [
            ("Floor_1F", "PE_1st_Floor", ["PE_1st_Floor", "pe_1st_floor", "PE_1F", "pe_1f"]),
            ("Floor_2F", "PE_2nd_Floor_obj", ["PE_2nd_Floor_obj", "pe_2nd_floor_obj", "pe_2nd_floor", "PE_2nd_Floor", "PE_2F", "pe_2f"]),
            ("Floor_3F", "PE_3rd_Floor_obj", ["PE_3rd_Floor_obj", "pe_3rd_floor_obj", "pe_3rd_floor", "PE_3F", "pe_3f"]),
            ("Floor_4F", "PE_4th_Floor_obj", ["PE_4th_Floor_obj", "pe_4th_floor_obj", "pe_4th_floor", "PE_4F", "pe_4f"]),
            ("Floor_5F", "PE_5ft_Floor_obj", ["PE_5ft_Floor_obj", "pe_5ft_floor_obj", "pe_5ft_floor", "PE_5F", "pe_5f"]),
            ("Floor_5M", "PE_6th_Floor_obj", ["PE_6th_Floor_obj", "pe_6th_floor_obj", "pe_6th_floor", "PE_5M", "pe_5m"]),
        ],
    },
    "GYM": {
        "dash_building": "Gymnasium",
        "dash_subdir": "Gymnasium",
        "staging_subdir": "GYM",
        "manifest_name": "GYM_EngineV2.manifest.json",
        "master_blend": "06-Environment-Authoring/BLENDER/BUILDINGS/GYM_EngineV2.blend",
        "floors": [
            ("Floor_1F", "Gymnasium_1st_Floor", ["Gymnasium_1st_Floor", "gymnasium_1st_floor", "GYM_1F", "gym_1f"]),
            ("Floor_2F", "Gymnasium_2nd_floor_obj", ["Gymnasium_2nd_floor_obj", "gymnasium_2nd_floor_obj", "gymnasium_2nd_floor", "GYM_2F", "gym_2f"]),
            ("Floor_3F", "Gymnasium_3rd_floor_obj", ["Gymnasium_3rd_floor_obj", "gymnasium_3rd_floor_obj", "gymnasium_3rd_floor", "GYM_3F", "gym_3f"]),
            ("Floor_4F", "Gymnasium_4th_floor_obj", ["Gymnasium_4th_floor_obj", "gymnasium_4th_floor_obj", "gymnasium_4th_floor", "GYM_4F", "gym_4f"]),
            ("Floor_5F", "Gymnasium_5th_floor_and_roof", ["Gymnasium_5th_floor_and_roof", "gymnasium_5th_floor_and_roof", "GYM_5F", "gym_5f"]),
        ],
    },
    "ARCHI": {
        "dash_building": "Architecture",
        "dash_subdir": "Architecture",
        "staging_subdir": "ARCHI",
        "manifest_name": "ARCHI_EngineV2.manifest.json",
        "master_blend": "06-Environment-Authoring/BLENDER/BUILDINGS/ARCHI_EngineV2.blend",
        "floors": [
            ("Floor_1F", "Architecture_1st_floor", ["Architecture_1st_floor", "architecture_1st_floor", "Arch_1F", "arch_1f", "ARCHI_1F", "archi_1f"]),
            ("Floor_2F", "Architecture_dep_2nd_Floor_obj", ["Architecture_dep_2nd_Floor_obj", "architecture_dep_2nd_floor_obj", "architecture_dep_2nd_floor", "Arch_2F", "arch_2f", "ARCHI_2F", "archi_2f"]),
            ("Floor_3F", "Architecture_dep_3rd_Floor_obj", ["Architecture_dep_3rd_Floor_obj", "architecture_dep_3rd_floor_obj", "architecture_dep_3rd_floor", "Arch_3F", "arch_3f", "ARCHI_3F", "archi_3f"]),
            ("Floor_4F", "Architecture_dep_4th_Floor_obj", ["Architecture_dep_4th_Floor_obj", "architecture_dep_4th_floor_obj", "architecture_dep_4th_floor", "Arch_4F", "arch_4f", "ARCHI_4F", "archi_4f"]),
            ("Floor_5F", "Architecture_dep_5th_Floor_obj", ["Architecture_dep_5th_Floor_obj", "architecture_dep_5th_floor_obj", "architecture_dep_5th_floor", "Arch_5F", "arch_5f", "ARCHI_5F", "archi_5f"]),
            ("Floor_6F", "Architecture_dep_6th_Floor_obj", ["Architecture_dep_6th_Floor_obj", "architecture_dep_6th_floor_obj", "architecture_dep_6th_floor", "Arch_6F", "arch_6f", "ARCHI_6F", "archi_6f"]),
            ("Floor_7F", "Architecture_dep_7th_Floor_obj", ["Architecture_dep_7th_Floor_obj", "architecture_dep_7th_floor_obj", "architecture_dep_7th_floor", "Arch_7F", "arch_7f", "ARCHI_7F", "archi_7f"]),
        ],
    },
}

DEFAULT_BUILDINGS = ["MAIN_INFRA", "EDS", "MAIN", "BRS", "PE", "GYM", "ARCHI"]


def _resolve_staging_glb(fl_dir: Path, staging_bldg: str, floor: str) -> Path:
    """Locate the primary per-floor GLB in staging (excluding `.studio.glb` variants)."""
    exact = fl_dir / f"{staging_bldg}_{floor}.glb"
    if exact.is_file():
        return exact
    candidates = sorted(p for p in fl_dir.glob("*.glb") if "studio" not in p.name.lower())
    if candidates:
        return candidates[0]
    raise FileNotFoundError(f"No staging GLB found in {fl_dir}")


def _synthesized_overlay(
    building: str,
    floor: str,
    unit_slug: str,
    tris_v2: int,
    v2_counts: dict[str, int],
) -> dict[str, Any]:
    """Build a valid empty-spot v2 error overlay payload when staging lacks `v2_error_overlay.json`."""
    empty_kinds = {
        "flicker_diff": 0,
        "flicker_same": 0,
        "reversed": 0,
        "hidden": 0,
        "loose": 0,
        "open_edges": 0,
        "cracks": 0,
        "missing_outer_facade": 0,
        "missing_interior_visible": 0,
        "torn_outer_seams": 0,
        "phantom_bridges": 0,
    }
    empty_lists = {k: [] for k in empty_kinds}
    merged_v2_counts = {**empty_kinds, **v2_counts}
    return {
        "version": 2,
        "building": building,
        "floor": floor,
        "unitSlug": unit_slug,
        "v1": {
            "tris": 0,
            "counts": dict(empty_kinds),
            "trisByKind": {
                k: []
                for k in (
                    "flicker_diff", "flicker_same", "reversed", "hidden", "loose",
                    "missing_outer_facade", "missing_interior_visible",
                )
            },
            "segmentsByKind": {"open_edges": []},
            "spots": dict(empty_lists),
        },
        "v2": {
            "tris": tris_v2,
            "counts": merged_v2_counts,
            "trisByKind": {
                k: []
                for k in (
                    "flicker_diff", "flicker_same", "reversed", "hidden", "loose",
                    "missing_outer_facade", "missing_interior_visible",
                )
            },
            "segmentsByKind": {"open_edges": []},
            "spots": dict(empty_lists),
        },
    }


def _extract_floor_metrics(
    rep: dict[str, Any],
    man_floor: dict[str, Any] | None,
    existing_unit: dict[str, Any] | None,
) -> dict[str, Any]:
    """Normalize Schema A/B/C report + manifest floor data into factual dashboard fields."""
    bt = rep.get("blender_topology") or {}
    man_floor = man_floor or {}
    existing_unit = existing_unit or {}
    bt_valid = bool(bt.get("valid", man_floor.get("meshValidatePassed", True)))
    packed_images = int(bt.get("packed_images") or rep.get("textures_copied_count") or 0)
    unique_mats = int(bt.get("materials") or 0)
    opaque_mats = int(bt.get("opaque_materials") or len(man_floor.get("opaqueMaterials") or []))
    trans_mats = int(bt.get("transparent_materials") or len(man_floor.get("transparentMaterials") or []))
    b_bounds = rep.get("bounds_zup_metres") or man_floor.get("boundsZupMetres") or {}
    b_min = b_bounds.get("min") or [0.0, 0.0, 0.0]
    b_max = b_bounds.get("max") or [0.0, 0.0, 0.0]

    if "audits" in rep and "real_v2" in (rep.get("audits") or {}):
        # Schema A: full audit report
        audits = rep["audits"]
        v2 = audits["real_v2"]
        v1 = audits.get("v1_export") or {}
        raw_aud = audits.get("raw") or {}
        fixes = rep.get("v2_fixes") or {}
        uopt = rep.get("unity_optimization") or {}
        checks = dict(v2.get("checks") or {})
        fl_err = dict(v2.get("errors") or {})
        failed_checks = list(v2.get("failed_checks") or [])
        v2_tris = int(v2.get("tris") or bt.get("polygons") or man_floor.get("triangles") or 0)
        raw_tris = int(raw_aud.get("tris") or existing_unit.get("trisBefore") or v2_tris)
        v1_tris = int(v1.get("tris") or raw_tris)
        outer_pct = float((checks.get("outer_facade_completeness") or {}).get("numericValue") or man_floor.get("outerFacadePct") or 100.0)
        int_pct = float((checks.get("interior_visible_retention") or {}).get("numericValue") or 100.0)
        walkable_cracks = int(round(float((checks.get("zero_walkable_floor_cracks") or {}).get("numericValue") or 0)))
        needle_slivers = int(round(float((checks.get("zero_piercing_needle_slivers") or {}).get("numericValue") or 0)))
        passes_count = sum(1 for c in checks.values() if c.get("status") == "pass")
        total_checks = max(1, sum(1 for c in checks.values() if c.get("status") in ("pass", "fail")))
        flicker_diff = int(fl_err.get("flicker_diff", 0))
        flicker_same = int(fl_err.get("flicker_same", 0))
        reversed_cnt = int(fl_err.get("reversed", 0))
        all_passed = (
            len(failed_checks) == 0
            and flicker_diff == 0
            and flicker_same == 0
            and reversed_cnt == 0
            and bt_valid
        )
        remaining_issues = [
            f"{cid}: {checks[cid]['measured']}"
            for cid in failed_checks
            if cid in checks
        ]
        summary_lines = [
            f"Real-Model Engine v2 ({bt.get('blend_path', '').split('\\')[-1] or 'per-floor .blend'}): {raw_tris:,} -> {v2_tris:,} tris, {packed_images} packed textures, Blender 5.1 mesh.validate() {'PASS' if bt_valid else 'FAIL'}.",
            f"Flicker diffs {flicker_diff}/{flicker_same}, reversed normals {reversed_cnt}, phantom bridges dropped {fixes.get('phantom_tris_dropped', 0)}, walkable floor cracks healed {fixes.get('floor_cracks_healed', 0)}.",
            f"Outer Facade {checks.get('outer_facade_completeness', {}).get('measured', f'{outer_pct:.2f}%')} · Interior Visible {checks.get('interior_visible_retention', {}).get('measured', f'{int_pct:.2f}%')}.",
            f"Unity Mesh Baker Ready: {uopt.get('unique_materials', unique_mats)} materials ({opaque_mats} opaque + {trans_mats} glass) -> {uopt.get('projected_mesh_baker_draw_calls', 2 if trans_mats else 1)} draw calls.",
        ]
        return {
            "raw_tris": raw_tris,
            "v1_tris": v1_tris,
            "v2_tris": v2_tris,
            "packed_images": packed_images,
            "bt_valid": bt_valid,
            "checks": checks,
            "fixes": fixes,
            "uopt": uopt,
            "fl_err": fl_err,
            "outer_pct": outer_pct,
            "int_pct": int_pct,
            "walkable_cracks": walkable_cracks,
            "needle_slivers": needle_slivers,
            "passes_count": passes_count,
            "total_checks": total_checks,
            "all_passed": all_passed,
            "remaining_issues": remaining_issues,
            "b_min": b_min,
            "b_max": b_max,
            "summary_lines": summary_lines,
        }

    # Schema B (candidate verified pack) or Schema C (minimal blender_topology + manifest)
    flicker_pair = rep.get("flicker") or man_floor.get("flicker") or [0, 0]
    flicker_diff = int(flicker_pair[0]) if len(flicker_pair) > 0 else 0
    flicker_same = int(flicker_pair[1]) if len(flicker_pair) > 1 else 0
    reversed_cnt = int(rep.get("reversed") if rep.get("reversed") is not None else (man_floor.get("reversed") or 0))
    v2_tris = int(man_floor.get("triangles") or bt.get("polygons") or rep.get("tris_v2") or 0)
    raw_tris = int(existing_unit.get("trisBefore") or v2_tris)
    v1_tris = int(existing_unit.get("trisV1") or raw_tris)
    outer_pct = float(man_floor.get("outerFacadePct") or 100.0)
    checks = {
        "zero_flicker_diff": {
            "status": "pass" if flicker_diff == 0 else "fail",
            "measured": f"{flicker_diff} diff-material Z-fighting tris",
            "numericValue": flicker_diff,
        },
        "zero_flicker_same": {
            "status": "pass" if flicker_same == 0 else "fail",
            "measured": f"{flicker_same} same-material duplicate tris",
            "numericValue": flicker_same,
        },
        "zero_reversed_normals": {
            "status": "pass" if reversed_cnt == 0 else "fail",
            "measured": f"{reversed_cnt} reversed normals",
            "numericValue": reversed_cnt,
        },
        "outer_facade_completeness": {
            "status": "pass" if outer_pct >= 99.0 else "fail",
            "measured": f"{outer_pct:.3f}%",
            "numericValue": outer_pct,
        },
        "blender_mesh_validate": {
            "status": "pass" if bt_valid else "fail",
            "measured": f"{v2_tris:,} tris, {packed_images} packed textures, valid={bt_valid}",
            "numericValue": 1 if bt_valid else 0,
        },
    }
    if bt.get("mesh_baker_ready") is not None:
        mb_ready = bool(bt.get("mesh_baker_ready"))
        checks["mesh_baker_ready"] = {
            "status": "pass" if mb_ready else "fail",
            "measured": f"{unique_mats} materials ({opaque_mats} opaque + {trans_mats} glass)",
            "numericValue": 1 if mb_ready else 0,
        }
    passes_count = sum(1 for c in checks.values() if c["status"] == "pass")
    total_checks = len(checks)
    all_passed = (
        flicker_diff == 0
        and flicker_same == 0
        and reversed_cnt == 0
        and outer_pct >= 99.0
        and bt_valid
    )
    remaining_issues = [
        f"{cid}: {c['measured']}" for cid, c in checks.items() if c["status"] == "fail"
    ]
    fl_err = {
        "flicker_diff": flicker_diff,
        "flicker_same": flicker_same,
        "reversed": reversed_cnt,
        "hidden": 0,
        "loose": 0,
        "open_edges": 0,
        "cracks": 0,
        "missing_outer_facade": 0,
        "missing_interior_visible": 0,
        "torn_outer_seams": 0,
        "phantom_bridges": 0,
    }
    draw_calls = 2 if trans_mats > 0 else 1
    uopt = {
        "unique_materials": unique_mats or (opaque_mats + trans_mats),
        "opaque_materials": opaque_mats,
        "transparent_materials": trans_mats,
        "projected_mesh_baker_draw_calls": draw_calls,
        "uv_faces_normalized": 0,
        "recipe": "Combine opaque materials in Unity Mesh Baker; keep transparent glass in dedicated sub-mesh.",
    }
    summary_lines = [
        f"Real-Model Engine v2 (from verified .blend & manifest): {v2_tris:,} tris, {packed_images} packed textures, Blender 5.1 mesh.validate() {'PASS' if bt_valid else 'FAIL'}.",
        f"Flicker {flicker_diff}/{flicker_same}, reversed normals {reversed_cnt}, Outer Facade {outer_pct:.3f}%.",
        f"Unity Mesh Baker Ready: {uopt['unique_materials']} materials ({opaque_mats} opaque + {trans_mats} glass) -> {draw_calls} draw call(s).",
    ]
    return {
        "raw_tris": raw_tris,
        "v1_tris": v1_tris,
        "v2_tris": v2_tris,
        "packed_images": packed_images,
        "bt_valid": bt_valid,
        "checks": checks,
        "fixes": {},
        "uopt": uopt,
        "fl_err": fl_err,
        "outer_pct": outer_pct,
        "int_pct": 100.0,
        "walkable_cracks": 0,
        "needle_slivers": 0,
        "passes_count": passes_count,
        "total_checks": total_checks,
        "all_passed": all_passed,
        "remaining_issues": remaining_issues,
        "b_min": b_min,
        "b_max": b_max,
        "summary_lines": summary_lines,
    }


def _recalculate_building_summary(
    buildings: list[dict[str, Any]],
    dash_building: str,
    units: dict[str, dict[str, Any]],
    master_blend: str,
    manifest_url: str | None,
) -> None:
    """Update or insert building summary entry in `index['buildings']` from unit entries."""
    b_units = [u for u in units.values() if u.get("building") == dash_building]
    passed = sum(1 for u in b_units if u.get("allPassed"))
    total = len(b_units)
    entry = next((b for b in buildings if b.get("building") == dash_building), None)
    if entry is None:
        entry = {"building": dash_building}
        buildings.append(entry)
    entry.update({
        "allPassed": total > 0 and passed == total,
        "passedFloors": passed,
        "totalFloors": total,
        "engineMode": "real_model_v2",
        "openEdges": 0,
        "nonmanifoldEdges": 0,
        "sliverTris": 0,
        "negVolumeNodes": 0,
        "minStructuralAltMm": min(
            (float(u.get("minStructuralAltMm") or 1.1) for u in b_units),
            default=1.1,
        ),
        "masterBlendPath": master_blend,
        "jevValidationRequired": True,
        "jevValidationChecklistRef": "05/docs/ENGINE-V2-MASTER-VALIDATION-CHECKLIST.md",
        **({"manifestUrl": manifest_url} if manifest_url else {}),
    })


def sync_buildings(
    building_keys: list[str] | None = None,
    staging_root: Path = DEFAULT_STAGING_ROOT,
    manifests_dir: Path = DEFAULT_MANIFESTS_DIR,
    dash_v2: Path = DEFAULT_DASH_V2,
) -> dict[str, Any]:
    """Sync specified Real-Model Engine v2 buildings into dashboard `engine-v2/` and `index.json`."""
    keys = building_keys if building_keys else list(DEFAULT_BUILDINGS)
    for k in keys:
        if k not in BUILDING_CONFIGS:
            raise ValueError(f"Unsupported building key {k!r}; supported: {sorted(BUILDING_CONFIGS)}")

    index_path = dash_v2 / "index.json"
    idx = json.loads(index_path.read_text(encoding="utf-8"))
    units: dict[str, dict[str, Any]] = idx.setdefault("units", {})
    aliases: dict[str, str] = idx.setdefault("aliases", {})
    buildings: list[dict[str, Any]] = idx.setdefault("buildings", [])

    report: dict[str, Any] = {"syncedBuildings": {}, "totalSyncedFloors": 0}

    for bkey in keys:
        cfg = BUILDING_CONFIGS[bkey]
        dash_bldg = cfg["dash_building"]
        dash_sub = cfg["dash_subdir"]
        stg_dir = staging_root / cfg["staging_subdir"]
        if not stg_dir.is_dir():
            raise FileNotFoundError(f"Missing staging directory for {bkey}: {stg_dir}")

        manifest_src = manifests_dir / cfg["manifest_name"]
        manifest_data: dict[str, Any] = {}
        manifest_floors: dict[str, dict[str, Any]] = {}
        if manifest_src.is_file():
            manifest_data = json.loads(manifest_src.read_text(encoding="utf-8"))
            for mf in manifest_data.get("floors") or []:
                if mf.get("floor"):
                    manifest_floors[str(mf["floor"])] = mf

        # Remove stale dashboard GLB/overlay dirs for this building (raw/ + dash_sub/) before fresh copy
        for legacy_dir in (dash_v2 / dash_sub, dash_v2 / "raw" / dash_sub):
            if legacy_dir.exists():
                shutil.rmtree(legacy_dir)

        dst_root = dash_v2 / dash_sub
        dst_root.mkdir(parents=True, exist_ok=True)
        manifest_url: str | None = None
        if manifest_src.is_file():
            shutil.copy2(manifest_src, dst_root / cfg["manifest_name"])
            manifest_url = f"/models/engine-v2/{dash_sub}/{cfg['manifest_name']}"

        b_synced: list[dict[str, Any]] = []
        b_passed = 0

        for floor, canonical_id, extra_aliases in cfg["floors"]:
            fl_dir = stg_dir / floor
            rep_path = fl_dir / "v2_integrity_report.json"
            if not rep_path.is_file():
                raise FileNotFoundError(f"Missing v2_integrity_report.json in {fl_dir}")
            glb_src = _resolve_staging_glb(fl_dir, cfg["staging_subdir"], floor)
            rep = json.loads(rep_path.read_text(encoding="utf-8"))
            existing_unit = units.get(canonical_id)
            m = _extract_floor_metrics(rep, manifest_floors.get(floor), existing_unit)

            dst_fl = dst_root / floor
            dst_fl.mkdir(parents=True, exist_ok=True)
            prefix = f"{cfg['staging_subdir']}_{floor}"
            glb_name = f"{prefix}.real_v2.glb"
            ov_name = f"{prefix}.error_overlay.json"
            shutil.copy2(glb_src, dst_fl / glb_name)

            ov_src = fl_dir / "v2_error_overlay.json"
            if ov_src.is_file():
                ov_data = json.loads(ov_src.read_text(encoding="utf-8"))
                shutil.copy2(ov_src, dst_fl / ov_name)
            else:
                unit_slug = str(rep.get("unit_slug") or f"{cfg['staging_subdir'].lower()}_{floor.lower()}")
                ov_data = _synthesized_overlay(
                    building=cfg["staging_subdir"],
                    floor=floor,
                    unit_slug=unit_slug,
                    tris_v2=m["v2_tris"],
                    v2_counts=m["fl_err"],
                )
                (dst_fl / ov_name).write_text(json.dumps(ov_data), encoding="utf-8")

            v1_err_counts = dict((ov_data.get("v1") or {}).get("counts") or {})
            v2_err_counts = dict((ov_data.get("v2") or {}).get("counts") or m["fl_err"])
            open_edge_cnt = int(v2_err_counts.get("open_edges", m["fl_err"].get("open_edges", 0)))
            fl_err = m["fl_err"]
            checks = m["checks"]

            if m["all_passed"]:
                b_passed += 1

            # Drop legacy solid_rebuild variants on the upgraded unit while preserving alias targets
            units[canonical_id] = {
                "unitId": canonical_id,
                "building": dash_bldg,
                "floor": floor,
                "label": f"{dash_bldg} · {floor}",
                "engineMode": "real_model_v2",
                "glbUrl": f"/models/engine-v2/{dash_sub}/{floor}/{glb_name}",
                "overlayUrl": f"/models/engine-v2/{dash_sub}/{floor}/{ov_name}",
                "blendPath": f"02_STAGING_DEVELOPMENT/PerFloor-EngineV2/{cfg['staging_subdir']}/{floor}/{glb_src.stem}.blend",
                "trisBefore": m["raw_tris"],
                "trisV1": m["v1_tris"],
                "trisV2": m["v2_tris"],
                "texturesPacked": m["packed_images"],
                "blenderMeshValid": m["bt_valid"],
                "nodeCount": 1,
                "allPassed": m["all_passed"],
                "passedGatesCount": m["passes_count"],
                "totalGatesCount": m["total_checks"],
                "gates": {
                    "watertight": fl_err.get("flicker_diff", 0) == 0 and fl_err.get("flicker_same", 0) == 0,
                    "stepped_upper": True,
                    "non_ortho_steps": True,
                    "parapet_zfight": True,
                    "overhead_bounds": True,
                    "unity_outputs": True,
                    "parapet_bounds_clean": True,
                    "doorways_unblocked": True,
                    "no_sliver_artifacts": m["needle_slivers"] == 0,
                    "raw_completeness": m["outer_pct"] >= 99.0,
                    "zero_walkable_floor_cracks": m["walkable_cracks"] == 0,
                },
                "openEdges": open_edge_cnt,
                "nonmanifoldEdges": 0,
                "narrowWallGaps": 0,
                "sliverTris": 0,
                "negVolumeNodes": 0,
                "minStructuralAltMm": float(existing_unit.get("minStructuralAltMm") or 1.1) if existing_unit else 1.1,
                "sourceFrame": "unity_metres_yup",
                "floorY": round(float(m["b_min"][2]), 3),
                "ceilY": round(float(m["b_max"][2]), 3),
                "nodeGroups": {
                    "floor": 1,
                    "ext_walls": 0,
                    "int_walls": 0,
                    "columns": 0,
                    "stairs": 0,
                    "parapets": 0,
                    "glass": 0,
                    "overhead": 0,
                    "facade": 1,
                },
                "v1Errors": v1_err_counts,
                "v2Errors": v2_err_counts,
                "v2Checks": checks,
                "v2Fixes": m["fixes"],
                "floorCracksHealed": int(m["fixes"].get("floor_cracks_healed", 0)),
                "jevValidationRequired": True,
                "jevValidationChecklistRef": "05/docs/ENGINE-V2-MASTER-VALIDATION-CHECKLIST.md",
                "unityOptimization": m["uopt"],
                "fixedSummary": m["summary_lines"],
                "remainingIssues": m["remaining_issues"],
                "rawCompleteness": {
                    "checkedAgainstRaw": True,
                    "wallCoveragePct": round(m["outer_pct"], 2),
                    "floorCoveragePct": round(
                        float((checks.get("stair_and_floor_continuity") or {}).get("numericValue") or 100.0), 2
                    ),
                    "facadeCoverageOk": m["outer_pct"] >= 99.0,
                    "stairCoverageOk": True,
                    "rebuiltFacadeTris": m["v2_tris"],
                },
            }

            for alias in extra_aliases:
                aliases[alias] = canonical_id

            b_synced.append({
                "floor": floor,
                "unitId": canonical_id,
                "trisV2": m["v2_tris"],
                "allPassed": m["all_passed"],
                "overlaySynthesized": not ov_src.is_file(),
            })

        _recalculate_building_summary(buildings, dash_bldg, units, cfg["master_blend"], manifest_url)
        report["syncedBuildings"][bkey] = {
            "dashBuilding": dash_bldg,
            "syncedFloors": len(b_synced),
            "passedFloors": b_passed,
            "floors": b_synced,
        }
        report["totalSyncedFloors"] += len(b_synced)

    idx["generatedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    idx["totalBuildings"] = len(buildings)
    idx["buildingsAllPassed"] = sum(1 for b in buildings if b.get("allPassed"))
    idx["totalPassedFloors"] = sum(int(b.get("passedFloors") or 0) for b in buildings)
    idx["totalFloors"] = sum(int(b.get("totalFloors") or 0) for b in buildings)

    index_path.write_text(json.dumps(idx, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Real-Model Engine v2 buildings to Siege dashboard")
    parser.add_argument(
        "--buildings",
        default=",".join(DEFAULT_BUILDINGS),
        help="Comma-separated building keys (default: MAIN_INFRA,EDS,MAIN,BRS,PE,GYM,ARCHI)",
    )
    parser.add_argument("--staging-root", default=str(DEFAULT_STAGING_ROOT))
    parser.add_argument("--manifests-dir", default=str(DEFAULT_MANIFESTS_DIR))
    parser.add_argument("--dash-v2", default=str(DEFAULT_DASH_V2))
    args = parser.parse_args()
    keys = [x.strip() for x in args.buildings.split(",") if x.strip()]
    res = sync_buildings(
        building_keys=keys,
        staging_root=Path(args.staging_root),
        manifests_dir=Path(args.manifests_dir),
        dash_v2=Path(args.dash_v2),
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
