"""TDD tests for tools/v3_engine/sculta_bridge.py strict B-Rep export & multi-part parsing."""
from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

_V3_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_V3_DIR) not in sys.path:
    sys.path.insert(0, str(_V3_DIR))

import sculta_bridge  # noqa: E402


SAMPLE_MULTI_PART_STDOUT = """\
OK [4.33ms] parts=2
- slab: V=8 F=6 WT=ok NM=0 B=0 g=0 CW=OK vol=4.000 bbox=[-2.00,-2.00,-0.38]..[2.00,2.00,-0.12] size=[4.00,4.00,0.25]
  tags: back(1) bottom(1) front(1) left(1) right(1) top(1)
- wall_with_window: V=32 F=24 WT=ok NM=0 B=0 g=1 CW=OK vol=2.580 bbox=[-2.00,-0.12,-1.50]..[2.00,0.12,1.50] size=[4.00,0.25,3.00]
  tags: back(8) bottom(2) front(8) left(2) right(2) top(2)
query: uv: charts=6 util=73.0% stretch=1.000 inv=0
query: uv: charts=12 util=71.4% stretch=1.000 inv=0
"""


def test_parse_all_parts_extracts_every_part_genus_cw_and_uvs():
    parts = sculta_bridge._parse_all_parts(SAMPLE_MULTI_PART_STDOUT)
    assert len(parts) == 2
    assert parts[0]["name"] == "slab"
    assert parts[0]["watertight"] is True
    assert parts[0]["non_manifold"] == 0
    assert parts[0]["boundary_edges"] == 0
    assert parts[0]["genus"] == 0
    assert parts[0]["cw_ok"] is True

    assert parts[1]["name"] == "wall_with_window"
    assert parts[1]["genus"] == 1
    assert parts[1]["cw_ok"] is True

    uvs = sculta_bridge._parse_uv_queries(SAMPLE_MULTI_PART_STDOUT)
    assert len(uvs) == 2
    assert uvs[0] == {"charts": 6, "util_pct": 73.0, "stretch": 1.0, "inverted": 0}
    assert uvs[1] == {"charts": 12, "util_pct": 71.4, "stretch": 1.0, "inverted": 0}


def test_build_and_export_strict_flags_topology_uv_and_bbox_violations(tmp_path, monkeypatch):
    bad_stdout = """\
OK [2.00ms] parts=2
- good_slab: V=8 F=6 WT=ok NM=0 B=0 g=0 CW=OK vol=4.000 bbox=[0.00,0.00,0.00]..[4.00,4.00,0.25] size=[4.00,4.00,0.25]
- bad_wall: V=12 F=10 WT=BAD NM=2 B=4 g=3 CW=BAD vol=1.200 bbox=[0.00,0.00,0.00]..[4.10,0.20,3.00] size=[4.10,0.20,3.00]
query: uv: charts=6 util=50.0% stretch=1.200 inv=2
"""
    out_blend = tmp_path / "floor.blend"

    def fake_run(args, stdin_text=None, bin_path=None):
        out_blend.write_bytes(b"BLENDER-v501-stub")
        return subprocess.CompletedProcess(args=args, returncode=0, stdout=bad_stdout, stderr="")

    monkeypatch.setattr(sculta_bridge, "_run_sculta", fake_run)

    res = sculta_bridge.build_and_export_strict(
        'units("m")\n',
        out_blend=out_blend,
        reference_bbox=([0.0, 0.0, 0.0], [4.0, 4.0, 3.0]),
        bbox_tol=0.02,
        max_genus=1,
    )
    assert res["strict_ok"] is False
    assert res["ok"] is False
    joined = " | ".join(res["failures"])
    assert "bad_wall" in joined
    assert "WT" in joined
    assert "NM=2" in joined
    assert "B=4" in joined
    assert "CW=BAD" in joined
    assert "g=3" in joined
    assert "inv=2" in joined
    assert "bbox" in joined.lower()
    assert res["max_bbox_delta_m"] == pytest.approx(0.10, abs=1e-4)


def test_build_and_export_strict_passes_clean_mocked_multi_part_scene(tmp_path, monkeypatch):
    out_blend = tmp_path / "clean.blend"
    out_obj = tmp_path / "clean.obj"
    captured_args: list[str] = []

    def fake_run(args, stdin_text=None, bin_path=None):
        captured_args.extend(args)
        out_blend.write_bytes(b"BLENDER-v501-clean")
        out_obj.write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n", encoding="utf-8")
        return subprocess.CompletedProcess(
            args=args, returncode=0, stdout=SAMPLE_MULTI_PART_STDOUT, stderr=""
        )

    monkeypatch.setattr(sculta_bridge, "_run_sculta", fake_run)

    res = sculta_bridge.build_and_export_strict(
        'units("m")\n',
        out_blend=out_blend,
        out_obj=out_obj,
        reference_bbox=([-2.0, -2.0, -1.5], [2.0, 2.0, 1.5]),
        bbox_tol=0.02,
    )
    assert res["strict_ok"] is True
    assert res["ok"] is True
    assert res["failures"] == []
    assert res["part_count"] == 2
    assert res["bbox_preserved"] is True
    assert res["max_bbox_delta_m"] <= 0.02
    assert "--strict" in captured_args
    assert "--scene" in captured_args
    assert str(out_blend) in captured_args
    assert str(out_obj) in captured_args


@pytest.mark.skipif(
    not sculta_bridge.find_sculta_bin().exists(),
    reason="Native Sculta binary not available in this environment",
)
def test_build_and_export_strict_live_sculta_blend_obj_and_quads(tmp_path):
    script = """\
units("m")
slab = box(4.0, 4.0, 0.25) | translate(0, 0, -0.125) | mat("floor_tile", [0.65, 0.65, 0.68], roughness=0.5) | flat() | unwrap(angle=45, margin=0.01)
wall_window = box(4.0, 0.25, 3.0) | translate(0, -1.875, 1.5) | sub(box(1.2, 0.5, 1.4) | translate(0, -1.875, 1.6)) | mat("wall_plaster", [0.85, 0.82, 0.78], roughness=0.7) | flat() | unwrap(angle=45, margin=0.01)
"""
    out_blend = tmp_path / "pilot_solid.blend"
    out_obj = tmp_path / "pilot_solid.obj"
    out_png = tmp_path / "pilot_solid.png"

    res = sculta_bridge.build_and_export_strict(
        script,
        out_blend=out_blend,
        out_obj=out_obj,
        out_png=out_png,
        scene=True,
        unit="m",
        reference_bbox=([-2.0, -2.0, -0.25], [2.0, 2.0, 3.0]),
        bbox_tol=0.02,
    )
    assert res["strict_ok"] is True, f"Strict gate failed: {res['failures']} | stderr={res['stderr']}"
    assert res["part_count"] == 2
    assert out_blend.exists() and out_blend.stat().st_size > 1000
    assert out_obj.exists() and out_obj.stat().st_size > 200
    assert out_png.exists() and out_png.stat().st_size > 1000

    # Verify Sculta emitted native 4-vertex quads in OBJ (zero forced diagonal triangulation on box/wall faces)
    quad_faces = [
        line for line in out_obj.read_text(encoding="utf-8").splitlines()
        if line.startswith("f ") and len(line.split()) == 5
    ]
    assert len(quad_faces) >= 6
