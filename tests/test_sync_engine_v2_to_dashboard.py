"""Unit tests for multi-building Real-Model Engine v2 dashboard sync tool."""
from __future__ import annotations

import json
from pathlib import Path

from tools.sync_engine_v2_to_dashboard import sync_buildings


def _make_stub_glb(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"glTF\x02\x00\x00\x00\x0c\x00\x00\x00")


def test_sync_main_infra_all_schemas_aliases_and_overlay(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    manifests = tmp_path / "manifests"
    dash_v2 = tmp_path / "dash_v2"
    manifests.mkdir()
    dash_v2.mkdir()

    # Existing index.json with legacy Main-Infrastructure + untouched CHTM & Science-A
    seed_index = {
        "generatedAt": "2026-11-27T21:35:00Z",
        "engineVersion": "v2",
        "totalBuildings": 2,
        "buildingsAllPassed": 1,
        "totalPassedFloors": 12,
        "totalFloors": 19,
        "buildings": [
            {"building": "CHTM", "allPassed": True, "passedFloors": 12, "totalFloors": 12},
            {"building": "Main-Infrastructure", "allPassed": False, "passedFloors": 0, "totalFloors": 7},
        ],
        "units": {
            "CHTM_1st_floor_obj": {"unitId": "CHTM_1st_floor_obj", "building": "CHTM", "allPassed": True, "engineMode": "real_model_v2"},
            "Main_Infrustructure_1st_floor": {
                "unitId": "Main_Infrustructure_1st_floor",
                "building": "Main-Infrastructure",
                "trisBefore": 4820,
                "minStructuralAltMm": 1.036,
                "variants": {"v1": {"glbUrl": "/old.glb"}, "raw": {"glbUrl": "/old_raw.glb"}},
            },
        },
        "aliases": {
            "CHTM_4B": "CHTM_1st_floor_obj",
            "MAIN_INFRA_1F": "Main_Infrustructure_1st_floor",
            "MAIN_INFRA_7F_RED_WING": "Main_Infrustructure_7th_floor",
            "legacy_custom_alias": "Main_Infrustructure_7th_floor",
        },
    }
    (dash_v2 / "index.json").write_text(json.dumps(seed_index), encoding="utf-8")
    # Legacy solid rebuild folder that must be cleaned up
    (dash_v2 / "Main-Infrastructure" / "Model-Floor_01").mkdir(parents=True)
    (dash_v2 / "Main-Infrastructure" / "Model-Floor_01" / "stale.glb").write_bytes(b"stale")
    (dash_v2 / "raw" / "Main-Infrastructure").mkdir(parents=True)

    # Manifest with all 7 floors
    manifest = {
        "building": "MAIN_INFRA",
        "floors": [
            {"floor": f"Floor_{i}F", "triangles": 1000 * i, "meshValidatePassed": True, "boundsZupMetres": {"min": [0, 0, float(i * 4)], "max": [10, 10, float(i * 4 + 3)]}, "flicker": [0, 0], "reversed": 0, "outerFacadePct": 100.0}
            for i in range(1, 8)
        ],
    }
    (manifests / "MAIN_INFRA_EngineV2.manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    mi = staging / "MAIN_INFRA"
    # Floor 1F & 2F: Schema A (full audits.real_v2) + existing v2_error_overlay.json
    for fl, failed_checks in [("Floor_1F", ["zero_walkable_floor_cracks"]), ("Floor_2F", [])]:
        fdir = mi / fl
        _make_stub_glb(fdir / f"MAIN_INFRA_{fl}.glb")
        rep = {
            "audits": {
                "raw": {"tris": 6000},
                "v1_export": {"tris": 5800},
                "real_v2": {
                    "tris": 5774 if fl == "Floor_1F" else 14867,
                    "errors": {"flicker_diff": 0, "flicker_same": 0, "reversed": 0, "hidden": 10, "loose": 0, "open_edges": 100, "cracks": 5},
                    "checks": {
                        "zero_walkable_floor_cracks": {"status": "fail" if failed_checks else "pass", "measured": "13", "numericValue": 13 if failed_checks else 0},
                        "outer_facade_completeness": {"status": "pass", "measured": "100.0%", "numericValue": 100.0},
                    },
                    "failed_checks": failed_checks,
                },
            },
            "v2_fixes": {"phantom_tris_dropped": 2, "floor_cracks_healed": 1},
            "blender_topology": {"valid": True, "packed_images": 5, "materials": 5, "opaque_materials": 5, "transparent_materials": 0},
            "unity_optimization": {"unique_materials": 5, "opaque_materials": 5, "transparent_materials": 0, "projected_mesh_baker_draw_calls": 1},
            "bounds_zup_metres": {"min": [0.0, 0.0, 30.2], "max": [10.0, 10.0, 35.2]},
        }
        (fdir / "v2_integrity_report.json").write_text(json.dumps(rep), encoding="utf-8")
        ov = {"version": 2, "v1": {"counts": {"reversed": 4}}, "v2": {"counts": {"flicker_diff": 0, "flicker_same": 0, "reversed": 0, "open_edges": 100}}}
        (fdir / "v2_error_overlay.json").write_text(json.dumps(ov), encoding="utf-8")

    # Floor 3F..6F: Schema B (engine_v2_candidate_verified_pack, no overlay)
    for idx_f in range(3, 7):
        fl = f"Floor_{idx_f}F"
        fdir = mi / fl
        _make_stub_glb(fdir / f"MAIN_INFRA_{fl}.glb")
        rep = {
            "version": "engine_v2_candidate_verified_pack",
            "tris_v2": 1000 * idx_f,
            "flicker": [0, 0],
            "reversed": 0,
            "blender_topology": {"valid": True, "packed_images": 6, "materials": 6, "opaque_materials": 5, "transparent_materials": 1, "mesh_baker_ready": True, "polygons": 1000 * idx_f},
        }
        (fdir / "v2_integrity_report.json").write_text(json.dumps(rep), encoding="utf-8")

    # Floor 7F: Schema C (minimal blender_topology, no overlay)
    fdir7 = mi / "Floor_7F"
    _make_stub_glb(fdir7 / "MAIN_INFRA_Floor_7F.glb")
    rep7 = {
        "building": "MAIN_INFRA",
        "floor": "Floor_7F",
        "unit_slug": "main_infra_7f",
        "blender_topology": {"valid": True, "packed_images": 8, "materials": 8, "opaque_materials": 8, "transparent_materials": 0, "mesh_baker_ready": True, "polygons": 20700},
    }
    (fdir7 / "v2_integrity_report.json").write_text(json.dumps(rep7), encoding="utf-8")

    res = sync_buildings(
        building_keys=["MAIN_INFRA"],
        staging_root=staging,
        manifests_dir=manifests,
        dash_v2=dash_v2,
    )
    assert res["totalSyncedFloors"] == 7
    assert res["syncedBuildings"]["MAIN_INFRA"]["passedFloors"] == 6  # Floor_1F failed_checks preserved factually!

    idx_out = json.loads((dash_v2 / "index.json").read_text(encoding="utf-8"))
    units = idx_out["units"]
    u1 = units["Main_Infrustructure_1st_floor"]
    assert u1["engineMode"] == "real_model_v2"
    assert u1["allPassed"] is False  # zero_walkable_floor_cracks failed factually
    assert "variants" not in u1
    assert u1["minStructuralAltMm"] == 1.036

    u7 = units["Main_Infrustructure_7th_floor"]
    assert u7["engineMode"] == "real_model_v2"
    assert u7["allPassed"] is True
    assert u7["trisV2"] == 7000  # from manifest Floor_7F
    assert (dash_v2 / u7["glbUrl"].lstrip("/").removeprefix("models/engine-v2/")).is_file()
    assert (dash_v2 / u7["overlayUrl"].lstrip("/").removeprefix("models/engine-v2/")).is_file()

    # Aliases preserved
    assert idx_out["aliases"]["CHTM_4B"] == "CHTM_1st_floor_obj"
    assert idx_out["aliases"]["MAIN_INFRA_1F"] == "Main_Infrustructure_1st_floor"
    assert idx_out["aliases"]["MAIN_INFRA_7F_RED_WING"] == "Main_Infrustructure_7th_floor"
    assert idx_out["aliases"]["legacy_custom_alias"] == "Main_Infrustructure_7th_floor"

    # Legacy folder cleaned up
    assert not (dash_v2 / "Main-Infrastructure" / "Model-Floor_01").exists()
    assert not (dash_v2 / "raw" / "Main-Infrastructure").exists()

    # Building summary & root counts updated
    mi_b = next(b for b in idx_out["buildings"] if b["building"] == "Main-Infrastructure")
    assert mi_b["passedFloors"] == 6
    assert mi_b["totalFloors"] == 7
    assert idx_out["totalPassedFloors"] == 18  # 12 CHTM + 6 MAIN_INFRA (Wait: seeded CHTM 12 is in buildings list, totalPassedFloors counts from buildings + units)
    assert idx_out["totalFloors"] == 19
