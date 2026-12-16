"""Unit & headless Blender 5.1 integration tests for Engine V3 Stage 2 (`MRE-3`).

Covers:
  - Zero Sculta runtime dependency & zero `bmesh.ops.dissolve_limit` / `.glb` roundtrip
  - Read-only protection guard against `04` and production paths
  - Pure-Python structured quad-grid wall decomposition (straight, oblique, multi-opening, material bands)
  - Pure-Python Stage 2 gate evaluator (`assert_stage2_gates`)
  - Synthetic end-to-end headless Blender 5.1 `.blend` generation + independent re-open inspection
  - Full pilot verification on `CHTM_Floor_4B` and `ARCHI_Floor_2F` (all 8 hard Stage 2 gates)
"""

from __future__ import annotations

import ast
import json
import math
import pathlib
from typing import Any

import pytest

from tools.v3_engine.solid_rebuilder import blender_solid_gen as bsg
from tools.v3_engine.solid_rebuilder.blueprint_extractor import extract_blueprint

PILOT_CHTM_4F = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\CHTM\Floor_4F\CHTM_Floor_4F.v2.obj"
)
PILOT_CHTM_4B = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\CHTM\Floor_4B\CHTM_Floor_4B.v2.obj"
)
PILOT_ARCHI_2F = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\ARCHI\Floor_2F\ARCHI_Floor_2F.polished.obj"
)


def _has_blender() -> bool:
    try:
        bsg.find_blender_bin()
        return True
    except FileNotFoundError:
        return False


def _make_synthetic_blueprint() -> dict[str, Any]:
    """Build a compact Stage 1 blueprint dict covering slabs+hole, oblique wall+openings, column, stairs."""
    ox, oy = -100.0, 75.0
    # Oblique wall at normal angle 141.6561 deg (ARCHI wing angle!)
    theta = math.radians(141.6561)
    nx, ny = math.cos(theta), math.sin(theta)
    tx, ty = -math.sin(theta), math.cos(theta)
    # Centerline 6m long, thickness 0.30m, centered at (ox + 10, oy + 5)
    cx0, cy0 = ox + 10.0, oy + 5.0
    L = 6.0
    thk = 0.30
    half_t = 0.5 * thk

    def _uv(u: float, v: float) -> list[float]:
        return [round(cx0 + u * tx + v * nx, 4), round(cy0 + u * ty + v * ny, 4)]

    oblique_fp = [_uv(0.0, -half_t), _uv(0.0, half_t), _uv(L, half_t), _uv(L, -half_t)]
    op_fp = [_uv(2.0, -0.20), _uv(3.5, -0.20), _uv(3.5, 0.20), _uv(2.0, 0.20)]

    # Compute exact world_bbox across all synthetic elements
    all_x = [ox, ox + 12.0] + [p[0] for p in oblique_fp]
    all_y = [oy, oy + 10.0] + [p[1] for p in oblique_fp]
    wb_min = [round(min(all_x), 4), round(min(all_y), 4), 35.2]
    wb_max = [round(max(all_x), 4), round(max(all_y), 4), 40.2]

    return {
        "schema_version": "3.0.0",
        "floor_id": "SYNTH_STAGE2",
        "units": "m",
        "up_axis": "Z",
        "read_only_source": "<in-memory>",
        "blueprint_sha256": "deadbeef" * 8,
        "local_origin_xy": [ox, oy],
        "world_bbox": {
            "min": wb_min,
            "max": wb_max,
            "size": [round(wb_max[i] - wb_min[i], 4) for i in range(3)],
        },
        "z_bands": {
            "z_bottom": 35.2,
            "z_walkable": 36.2,
            "z_dado": 37.2,
            "z_sill": 37.45,
            "z_head": 39.2,
            "z_top": 40.2,
        },
        "material_slots": [
            {
                "slot_name": "mat_floor_quartz",
                "source_material": "material_floor_quartz_top",
                "texture_path": "textures/quartz_top.png",
                "color_srgb": [0.85, 0.85, 0.82],
                "metallic": 0.0,
                "roughness": 0.7,
                "alpha": 1.0,
                "transmission": 0.0,
                "double_sided": False,
                "is_transparent": False,
            },
            {
                "slot_name": "mat_wall_dado",
                "source_material": "material_wall_dado_clay",
                "texture_path": "textures/clay_silver.png",
                "color_srgb": [0.65, 0.68, 0.70],
                "metallic": 0.0,
                "roughness": 0.85,
                "alpha": 1.0,
                "transmission": 0.0,
                "double_sided": True,
                "is_transparent": False,
            },
            {
                "slot_name": "mat_wall_upper",
                "source_material": "material_wall_concrete_white",
                "texture_path": "textures/concrete_white.png",
                "color_srgb": [0.92, 0.92, 0.90],
                "metallic": 0.0,
                "roughness": 0.8,
                "alpha": 1.0,
                "transmission": 0.0,
                "double_sided": False,
                "is_transparent": False,
            },
        ],
        "slabs": [
            {
                "id": "slab_001",
                "role": "floor_slab",
                "z0": 35.2,
                "z1": 36.2,
                "outer_ring": [
                    [ox, oy],
                    [ox + 12.0, oy],
                    [ox + 12.0, oy + 6.0],
                    [ox + 8.0, oy + 6.0],
                    [ox + 8.0, oy + 10.0],
                    [ox, oy + 10.0],
                ],
                "holes": [
                    [
                        [ox + 2.0, oy + 2.0],
                        [ox + 2.0, oy + 4.0],
                        [ox + 4.0, oy + 4.0],
                        [ox + 4.0, oy + 2.0],
                    ]
                ],
                "material_slot": "mat_floor_quartz",
                "top_material_slot": "mat_floor_quartz",
                "bottom_material_slot": "mat_wall_dado",
                "group": "floor/slabs",
            },
            {
                "id": "slab_002",
                "role": "ceiling_cap",
                "z0": 39.95,
                "z1": 40.2,
                "outer_ring": [
                    [ox, oy],
                    [ox + 12.0, oy],
                    [ox + 12.0, oy + 0.30],
                    [ox, oy + 0.30],
                ],
                "holes": [],
                "material_slot": "mat_floor_quartz",
                "top_material_slot": "mat_floor_quartz",
                "bottom_material_slot": "mat_floor_quartz",
                "group": "floor/ceiling_caps",
            },
        ],
        "walls": [
            {
                "id": "wall_001",
                "kind": "exterior",
                "angle_deg": 90.0,
                "is_oblique": False,
                "centerline": [[ox, oy + 0.15], [ox + 12.0, oy + 0.15]],
                "length_m": 12.0,
                "thickness_m": 0.30,
                "z0": 35.2,
                "z1": 40.2,
                "footprint": [
                    [ox, oy],
                    [ox + 12.0, oy],
                    [ox + 12.0, oy + 0.30],
                    [ox, oy + 0.30],
                ],
                "material_slot": "mat_wall_upper",
                "material_zones": [
                    {"side": "neg", "z0": 36.2, "z1": 37.2, "material_slot": "mat_wall_dado", "area_m2": 12.0},
                    {"side": "neg", "z0": 37.2, "z1": 40.2, "material_slot": "mat_wall_upper", "area_m2": 36.0},
                    {"side": "pos", "z0": 36.2, "z1": 40.2, "material_slot": "mat_wall_upper", "area_m2": 48.0},
                ],
                "group": "floor/walls/exterior",
            },
            {
                "id": "wall_001b",
                "kind": "exterior",
                "angle_deg": 0.0,
                "is_oblique": False,
                "centerline": [[ox + 0.15, oy], [ox + 0.15, oy + 10.0]],
                "length_m": 10.0,
                "thickness_m": 0.30,
                "z0": 35.2,
                "z1": 40.2,
                "footprint": [
                    [ox, oy],
                    [ox + 0.30, oy],
                    [ox + 0.30, oy + 10.0],
                    [ox, oy + 10.0],
                ],
                "material_slot": "mat_wall_upper",
                "material_zones": [],
                "group": "floor/walls/exterior",
            },
            {
                "id": "wall_002",
                "kind": "interior",
                "angle_deg": 141.6561,
                "is_oblique": True,
                "centerline": [_uv(0.0, 0.0), _uv(L, 0.0)],
                "length_m": L,
                "thickness_m": thk,
                "z0": 36.2,
                "z1": 40.2,
                "footprint": oblique_fp,
                "material_slot": "mat_wall_upper",
                "material_zones": [
                    {"side": "neg", "z0": 36.2, "z1": 40.2, "material_slot": "mat_wall_upper", "area_m2": 20.0},
                ],
                "group": "floor/walls/oblique",
            },
        ],
        "openings": [
            {
                "id": "open_001",
                "kind": "doorway",
                "wall_id": "wall_001",
                "center": [ox + 3.0, oy + 0.15, 37.2],
                "size": [1.5, 0.36, 2.0],
                "clear_size": [1.5, 0.30, 2.0],
                "z0": 36.2,
                "z1": 38.2,
                "footprint_2d": [
                    [ox + 2.25, oy - 0.03],
                    [ox + 3.75, oy - 0.03],
                    [ox + 3.75, oy + 0.33],
                    [ox + 2.25, oy + 0.33],
                ],
            },
            {
                "id": "open_002",
                "kind": "window",
                "wall_id": "wall_001",
                "center": [ox + 8.0, oy + 0.15, 38.325],
                "size": [2.0, 0.36, 1.75],
                "clear_size": [2.0, 0.30, 1.75],
                "z0": 37.45,
                "z1": 39.2,
                "footprint_2d": [
                    [ox + 7.0, oy - 0.03],
                    [ox + 9.0, oy - 0.03],
                    [ox + 9.0, oy + 0.33],
                    [ox + 7.0, oy + 0.33],
                ],
            },
            {
                "id": "open_003",
                "kind": "window",
                "wall_id": "wall_002",
                "center": [_uv(2.75, 0.0)[0], _uv(2.75, 0.0)[1], 38.2],
                "size": [1.5, 0.36, 1.5],
                "clear_size": [1.5, 0.30, 1.5],
                "z0": 37.45,
                "z1": 38.95,
                "footprint_2d": op_fp,
            },
        ],
        "columns": [
            {
                "id": "col_001",
                "shape": "rect",
                "z0": 36.2,
                "z1": 40.2,
                "footprint": [
                    [ox + 5.5, oy + 5.5],
                    [ox + 6.1, oy + 5.5],
                    [ox + 6.1, oy + 6.1],
                    [ox + 5.5, oy + 6.1],
                ],
                "material_slot": "mat_wall_dado",
                "group": "floor/columns",
            }
        ],
        "stairs": [
            {
                "id": "stair_001",
                "z0": 36.2,
                "z1": 37.2,
                "step_count": 4,
                "material_slot": "mat_floor_quartz",
                "group": "floor/stairs",
                "treads": [
                    {
                        "step_index": i,
                        "z0": round(36.2 + i * 0.25, 4),
                        "z1": round(36.2 + (i + 1) * 0.25, 4),
                        "footprint_2d": [
                            [ox + 0.5 + i * 0.30, oy + 7.0],
                            [ox + 0.8 + i * 0.30, oy + 7.0],
                            [ox + 0.8 + i * 0.30, oy + 8.5],
                            [ox + 0.5 + i * 0.30, oy + 8.5],
                        ],
                    }
                    for i in range(4)
                ],
            }
        ],
    }


def test_zero_sculta_and_zero_dissolve_limit_in_blender_solid_gen():
    src_path = pathlib.Path(bsg.__file__).resolve()
    text = src_path.read_text(encoding="utf-8")
    tree = ast.parse(text)

    imported_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_names.add(alias.name.lower())
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module.lower())
            for alias in node.names:
                imported_names.add(alias.name.lower())

    assert not any("sculta" in name for name in imported_names), f"Sculta import forbidden: {imported_names}"
    assert "dissolve_limit" not in text.replace("`bmesh.ops.dissolve_limit`", ""), "bmesh.ops.dissolve_limit is forbidden"
    assert "export_scene.gltf" not in text and "import_scene.gltf" not in text, "GLB roundtrip is forbidden"


def test_read_only_guard_blocks_protected_paths(tmp_path: pathlib.Path):
    with pytest.raises(ValueError, match="protected read-only path"):
        bsg.check_protected_output_path(
            r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\bad.blend"
        )
    src_mesh = tmp_path / "source_dir" / "floor.obj"
    src_mesh.parent.mkdir(parents=True, exist_ok=True)
    src_mesh.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="read-only source directory"):
        bsg.check_protected_output_path(src_mesh.parent / "bad.blend", read_only_source=src_mesh)

    safe_out = bsg.check_protected_output_path(tmp_path / "isolated" / "ok.blend", read_only_source=src_mesh)
    assert safe_out.name == "ok.blend"


def test_decompose_wall_quad_grid_openings_and_material_bands():
    bp = _make_synthetic_blueprint()
    w1 = bp["walls"][0]
    ops1 = [o for o in bp["openings"] if o["wall_id"] == "wall_001"]
    grid = bsg.decompose_wall_quad_grid(w1, ops1)
    assert grid is not None
    assert grid["opening_count"] == 2

    solid = grid["solid"]
    nu = len(grid["u_breaks"]) - 1
    nz = len(grid["z_breaks"]) - 1
    solid_count = sum(1 for i in range(nu) for j in range(nz) if solid[i][j])
    void_count = sum(1 for i in range(nu) for j in range(nz) if not solid[i][j])
    assert solid_count > 0
    assert void_count >= 2  # Both doorway and window punched cleanly

    # Material zone band split preserved on neg side (dado below 37.2, upper above 37.2)
    assert "mat_wall_dado" in grid["neg_mats"]
    assert "mat_wall_upper" in grid["neg_mats"]
    assert all(m == "mat_wall_upper" for m in grid["pos_mats"])


def test_bbox_clamping_prevents_unpaired_wall_overshoot():
    # Mirrors CHTM_Floor_4F wall_119: unpaired exterior sheet extrapolated +0.3436m past world_bbox.max.x
    wb = {"min": [-65.8947, -615.8027, 55.2], "max": [-24.8948, -576.8035, 60.2]}
    wall = {
        "id": "wall_119",
        "angle_deg": 0.0,
        "z0": 55.2,
        "z1": 59.95,
        "footprint": [
            [-25.0198, -607.8043],
            [-24.5512, -607.8043],
            [-24.5512, -604.8044],
            [-25.0198, -604.8044],
        ],
        "material_slot": "mat_ext",
        "material_zones": [],
    }
    grid = bsg.decompose_wall_quad_grid(wall, [], world_bbox=wb)
    assert grid is not None
    xs = [p[0] for p in grid["clipped_footprint"]]
    assert max(xs) == pytest.approx(-24.8948, abs=1e-4)
    assert min(xs) == pytest.approx(-25.0198, abs=1e-4)
    assert (grid["v_max"] - grid["v_min"]) == pytest.approx(0.125, abs=1e-3)


def test_assert_stage2_gates_pass_and_fail_cases():
    clean = {
        "totals": {
            "face_count": 200,
            "open_edges": 0,
            "non_manifold": 0,
            "reversed_normals": 0,
            "max_fv": 4,
            "concave_faces": 0,
            "needle_slivers": 0,
            "coplanar_overlap_pairs": 0,
            "coplanar_overlap_area_m2": 0.0,
            "mesh_validate_errors": 0,
        },
        "max_bbox_delta_m": 0.0005,
        "material_slots": [{"slot_name": "mat_a"}],
    }
    ok, fails = bsg.assert_stage2_gates(clean, strict=True)
    assert ok is True
    assert fails == []

    bad = json.loads(json.dumps(clean))
    bad["totals"]["open_edges"] = 2
    bad["totals"]["concave_faces"] = 1
    bad["totals"]["max_fv"] = 6
    bad["totals"]["coplanar_overlap_pairs"] = 5
    bad["totals"]["coplanar_overlap_area_m2"] = 1.25
    bad["max_bbox_delta_m"] = 0.05
    ok2, fails2 = bsg.assert_stage2_gates(bad, strict=False)
    assert ok2 is False
    assert len(fails2) == 5
    with pytest.raises(AssertionError, match="Stage 2 hard gate failure"):
        bsg.assert_stage2_gates(bad, strict=True)


@pytest.mark.skipif(not _has_blender(), reason="Blender 5.1 binary not installed")
def test_synthetic_blueprint_end_to_end_pure_blender(tmp_path: pathlib.Path):
    bp = _make_synthetic_blueprint()
    bp_path = tmp_path / "synth.blueprint.json"
    bp_path.write_text(json.dumps(bp, indent=2), encoding="utf-8")

    out_blend = tmp_path / "synth.stage2.blend"
    out_report = tmp_path / "synth.stage2.report.json"
    gen_report = bsg.generate_blend_from_blueprint(bp_path, out_blend, out_report=out_report)
    assert out_blend.exists()
    assert out_report.exists()
    bsg.assert_stage2_gates(gen_report, strict=True)

    # Independent re-open verification in a fresh headless Blender 5.1 process
    insp = bsg.inspect_blend_file(out_blend, blueprint_path=bp_path)
    bsg.assert_stage2_gates(insp, strict=True)

    # Collections & architectural zones partitioned cleanly
    for col_name in ("SYNTH_STAGE2", "slabs", "walls", "columns", "stairs"):
        assert col_name in insp["collections"]

    # Named `.mtl` materials and `texture_path` metadata preserved for Stage 3
    by_src = {m["source_material"]: m for m in insp["material_slots"]}
    assert by_src["material_floor_quartz_top"]["texture_path"] == "textures/quartz_top.png"
    assert by_src["material_wall_dado_clay"]["texture_path"] == "textures/clay_silver.png"
    assert by_src["material_wall_concrete_white"]["texture_path"] == "textures/concrete_white.png"


@pytest.mark.skipif(
    not (_has_blender() and PILOT_CHTM_4F.exists()),
    reason="Blender 5.1 or CHTM_Floor_4F read-only reference not available",
)
def test_pilot_chtm_floor_4f_stage2_zero_error_and_zero_coplanar_overlaps(tmp_path: pathlib.Path):
    bp_path = tmp_path / "CHTM_Floor_4F.blueprint.json"
    extract_blueprint(PILOT_CHTM_4F, floor_id="CHTM_Floor_4F", out_json=bp_path, use_sculta=False)

    out_blend = tmp_path / "CHTM_Floor_4F.stage2.blend"
    gen_report = bsg.generate_blend_from_blueprint(bp_path, out_blend)
    bsg.assert_stage2_gates(gen_report, strict=True)

    insp = bsg.inspect_blend_file(out_blend, blueprint_path=bp_path)
    bsg.assert_stage2_gates(insp, strict=True)
    assert insp["totals"]["open_edges"] == 0
    assert insp["totals"]["non_manifold"] == 0
    assert insp["totals"]["reversed_normals"] == 0
    assert insp["totals"]["concave_faces"] == 0
    assert insp["totals"]["max_fv"] <= 4
    assert insp["totals"]["needle_slivers"] == 0
    assert insp["totals"]["coplanar_overlap_pairs"] == 0
    assert insp["totals"]["mesh_validate_errors"] == 0
    assert insp["max_bbox_delta_m"] <= 0.02
    assert len(insp["material_slots"]) >= 12


@pytest.mark.skipif(
    not (_has_blender() and PILOT_CHTM_4B.exists()),
    reason="Blender 5.1 or CHTM_Floor_4B read-only reference not available",
)
def test_pilot_chtm_floor_4b_stage2_zero_error_blend(tmp_path: pathlib.Path):
    bp_path = tmp_path / "CHTM_Floor_4B.blueprint.json"
    extract_blueprint(PILOT_CHTM_4B, floor_id="CHTM_Floor_4B", out_json=bp_path, use_sculta=False)

    out_blend = tmp_path / "CHTM_Floor_4B.stage2.blend"
    gen_report = bsg.generate_blend_from_blueprint(bp_path, out_blend)
    bsg.assert_stage2_gates(gen_report, strict=True)

    insp = bsg.inspect_blend_file(out_blend, blueprint_path=bp_path)
    bsg.assert_stage2_gates(insp, strict=True)
    assert insp["totals"]["open_edges"] == 0
    assert insp["totals"]["non_manifold"] == 0
    assert insp["totals"]["reversed_normals"] == 0
    assert insp["totals"]["concave_faces"] == 0
    assert insp["totals"]["max_fv"] <= 4
    assert insp["totals"]["needle_slivers"] == 0
    assert insp["totals"]["coplanar_overlap_pairs"] == 0
    assert insp["totals"]["mesh_validate_errors"] == 0
    assert insp["max_bbox_delta_m"] <= 0.02
    assert len(insp["material_slots"]) == 14


@pytest.mark.skipif(
    not (_has_blender() and PILOT_ARCHI_2F.exists()),
    reason="Blender 5.1 or ARCHI_Floor_2F read-only reference not available",
)
def test_pilot_archi_floor_2f_stage2_zero_error_blend(tmp_path: pathlib.Path):
    bp_path = tmp_path / "ARCHI_Floor_2F.blueprint.json"
    extract_blueprint(PILOT_ARCHI_2F, floor_id="ARCHI_Floor_2F", out_json=bp_path, use_sculta=False)

    out_blend = tmp_path / "ARCHI_Floor_2F.stage2.blend"
    gen_report = bsg.generate_blend_from_blueprint(bp_path, out_blend)
    bsg.assert_stage2_gates(gen_report, strict=True)

    insp = bsg.inspect_blend_file(out_blend, blueprint_path=bp_path)
    bsg.assert_stage2_gates(insp, strict=True)
    assert insp["totals"]["open_edges"] == 0
    assert insp["totals"]["non_manifold"] == 0
    assert insp["totals"]["reversed_normals"] == 0
    assert insp["totals"]["concave_faces"] == 0
    assert insp["totals"]["max_fv"] <= 4
    assert insp["totals"]["needle_slivers"] == 0
    assert insp["totals"]["coplanar_overlap_pairs"] == 0
    assert insp["totals"]["mesh_validate_errors"] == 0
    assert insp["max_bbox_delta_m"] <= 0.02
    assert len(insp["material_slots"]) == 14
