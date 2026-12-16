"""Unit tests for unified Engine V3 Pure Blender 5.1 runner (`run_floor_v3.py`)."""
from __future__ import annotations

import pathlib

import pytest

from tools.v3_engine.solid_rebuilder import blueprint_extractor as s1
from tools.v3_engine.solid_rebuilder import run_floor_v3 as runner
from tools.v3_engine.solid_rebuilder import verify_zero_error as s4


def test_parse_mtl_strips_wavefront_map_kd_options(tmp_path: pathlib.Path):
    mtl = tmp_path / "sample.mtl"
    mtl.write_text(
        "newmtl Mat_Brick\n"
        "Kd 0.8 0.4 0.3\n"
        "map_Kd -s 1 1 1 -o 0 0 0 ../../../textures/brick_red.png\n"
        "newmtl Mat_Plain\n"
        "map_Kd textures/plain.png\n",
        encoding="utf-8",
    )
    parsed = s1._parse_mtl(mtl)
    assert parsed["Mat_Brick"]["texture_path"] == "../../../textures/brick_red.png"
    assert parsed["Mat_Plain"]["texture_path"] == "textures/plain.png"


def test_load_obj_payload_axis_normalized_y_up_to_z_up(tmp_path: pathlib.Path):
    obj = tmp_path / "yup.obj"
    obj.write_text(
        "v 1.0 2.0 3.0\n"
        "v 2.0 2.0 3.0\n"
        "v 2.0 2.0 4.0\n"
        "f 1 2 3\n",
        encoding="utf-8",
    )
    zup = s4.load_obj_payload(obj, axis_normalized="y_up_to_z_up")
    assert zup["verts"][0] == [1.0, -3.0, 2.0]
    assert zup["verts"][2] == [2.0, -4.0, 2.0]


def test_runner_refuses_protected_read_only_out_dir(tmp_path: pathlib.Path):
    src = tmp_path / "src.obj"
    src.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="protected read-only path"):
        runner.run_floor_pipeline(
            src,
            r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\bad_out",
        )


def test_runner_orchestrates_all_four_stages_with_mocked_stages(tmp_path: pathlib.Path, monkeypatch):
    src = tmp_path / "source" / "UNIT_TEST_4F.obj"
    src.parent.mkdir(parents=True)
    src.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    calls: list[str] = []

    def fake_extract(source_obj, *, floor_id, out_json, use_sculta):
        calls.append("stage1")
        assert use_sculta is False
        out_json.write_text('{"floor_id": "UNIT_TEST_4F"}', encoding="utf-8")
        return {"floor_id": floor_id, "slabs": [], "walls": [], "openings": [], "columns": [], "stairs": [], "material_slots": []}

    def fake_s2(bp_path, out_blend, *, out_report, blender_bin):
        calls.append("stage2")
        out_blend.write_bytes(b"BLENDER")
        return {"totals": {"face_count": 6, "open_edges": 0, "non_manifold": 0, "reversed_normals": 0, "max_fv": 4, "concave_faces": 0, "needle_slivers": 0, "coplanar_overlap_pairs": 0, "mesh_validate_errors": 0}, "max_bbox_delta_m": 0.0, "material_slots": [{"slot_name": "m0"}]}

    def fake_s3(in_blend, out_blend, *, blueprint_json, texture_search_dirs, create_stash, qa_views, blender_exe):
        calls.append("stage3")
        out_blend.write_bytes(b"BLENDER3")
        return {"ok": True}

    def fake_s4(blend_path, *, source_obj, blueprint_json, qa_render_dir, qa_views, report_out, blender_exe):
        calls.append("stage4")
        return {"passed": True, "failures": [], "pending": [], "metrics": {"open_edges": 0}, "diagnostics": {"qa_pngs": []}}

    monkeypatch.setattr(runner.stage1, "extract_blueprint", fake_extract)
    monkeypatch.setattr(runner.stage1, "summarize_blueprint", lambda bp: {"slabs": 0})
    monkeypatch.setattr(runner.stage2, "generate_blend_from_blueprint", fake_s2)
    monkeypatch.setattr(runner.stage2, "find_blender_bin", lambda b=None: pathlib.Path("blender.exe"))
    monkeypatch.setattr(runner.stage3, "run_blender_quad_uv_transfer", fake_s3)
    monkeypatch.setattr(runner.stage3, "evaluate_stage3_gates", lambda rep: (True, []))
    monkeypatch.setattr(runner.stage4, "verify_floor_blend", fake_s4)

    summary = runner.run_floor_pipeline(src, out_dir, floor_id="UNIT_TEST_4F", qa_views=0)
    assert calls == ["stage1", "stage2", "stage3", "stage4"]
    assert summary["all_passed"] is True
    assert (out_dir / "UNIT_TEST_4F.v3_summary.json").exists()
