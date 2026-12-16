"""MRE-5 gate contracts. No native programs or model files required."""
import json
import math

import pytest

from tools.v3_engine.solid_rebuilder import verify_zero_error as gate


GOOD = dict(open_edges=0, non_manifold=0, cracks_or_tjunctions=0, needle_slivers=0,
            coplanar_same_mat_edges=0, concave_faces=0, flicker=0, reversed_normals=0,
            buried_cavity_trash=0, max_fv=4, area_ratio=0.998, max_bbox_delta_m=0.02,
            mesh_validate_clean=True, packed_images_intact=True, guard26_passed=True)


def test_exact_limits_and_repeatable_json():
    report = gate.evaluate_zero_error_gate(GOOD)
    assert report.passed and not report.failures
    assert json.loads(report.to_json())["metrics"] == GOOD
    assert gate.evaluate_zero_error_gate(dict(reversed(GOOD.items()))).to_json() == report.to_json()


@pytest.mark.parametrize("key", GOOD)
def test_each_failure_and_missing_measurement(key):
    bad = dict(max_fv=5, area_ratio=math.nextafter(.998, 0),
               max_bbox_delta_m=math.nextafter(.02, 1), mesh_validate_clean=False, packed_images_intact=False, guard26_passed=False)
    report = gate.evaluate_zero_error_gate({**GOOD, key: bad.get(key, 1)})
    assert not report.passed and report.failures == (key,)
    incomplete = GOOD.copy()
    del incomplete[key]
    report = gate.evaluate_zero_error_gate(incomplete)
    assert not report.passed and report.pending == (key,)


@pytest.mark.parametrize("key,value", [
    ("open_edges", False), ("open_edges", -1), ("non_manifold", 0.0), ("flicker", "0"),
    ("area_ratio", math.nan), ("area_ratio", math.inf), ("max_bbox_delta_m", -1),
    ("max_fv", None), ("mesh_validate_clean", 1), ("packed_images_intact", 1), ("guard26_passed", 1),
])
def test_invalid_evidence(key, value):
    report = gate.evaluate_zero_error_gate({**GOOD, key: value})
    assert not report.passed and report.invalid == (key,)
    assert key not in json.loads(report.to_json())["metrics"]


def test_returns_all_errors():
    report = gate.evaluate_zero_error_gate(dict(GOOD, flicker=2, open_edges=1, max_fv=6))
    assert report.failures == ("open_edges", "flicker", "max_fv")


@pytest.mark.parametrize("q,length,expected", [(.05, 1, False), (.01, .5, False),
                                               (.049, .501, True), (.05, .5, False)])
def test_strict_needle_thresholds(q, length, expected):
    assert gate.is_needle_sliver(q, length) is expected


def test_cli(tmp_path, capsys):
    path = tmp_path / "metrics.json"
    path.write_text(json.dumps(GOOD))
    assert gate.main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["passed"]
    path.write_text(json.dumps(dict(GOOD, flicker=1)))
    assert gate.main([str(path)]) == 1
    path.write_text("{}")
    assert gate.main([str(path)]) == 2


def test_unavailable_pc1_evidence(tmp_path, capsys):
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(GOOD))
    assert gate.main([str(path), "--pc1", "orig.json", "final.json"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert not report["passed"] and "guard26_passed" in report["pending"]


def test_guard26_is_binding_when_supplied():
    result = gate.evaluate_zero_error_gate(dict(GOOD, guard26_passed=False))
    assert result.failures == ("guard26_passed",)


def test_cli_counts_samples(tmp_path, capsys):
    audit = GOOD.copy()
    del audit["needle_slivers"]
    audit["needle_samples"] = [[.01, .5], [.049, .501], [.05, 1]]
    path = tmp_path / "samples.json"
    path.write_text(json.dumps(audit))
    assert gate.main([str(path)]) == 1
    assert json.loads(capsys.readouterr().out)["metrics"]["needle_slivers"] == 1


def test_pc1_live_results_override_audit(monkeypatch, tmp_path, capsys):
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(GOOD))
    monkeypatch.setattr(gate, "_embree", lambda *_: dict(buried_cavity_trash=1, guard26_passed=False))
    assert gate.main([str(path), "--pc1", "a.json", "b.json"]) == 1
    assert json.loads(capsys.readouterr().out)["failures"] == ["buried_cavity_trash", "guard26_passed"]


def test_blender_checks_override_stale_audit(monkeypatch, tmp_path, capsys):
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(GOOD))
    monkeypatch.setattr(gate, "_blender", lambda *_: dict(mesh_validate_clean=False,
                                                          packed_images_intact=False))
    assert gate.main([str(path), "--blend", "floor.blend"]) == 1
    assert json.loads(capsys.readouterr().out)["failures"] == ["mesh_validate_clean", "packed_images_intact"]


def test_missing_blender_cannot_pass(tmp_path, capsys):
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(dict(GOOD, packed_image_sha256={"wall": "a"*64})))
    assert gate.main([str(path), "--blend", "floor.blend", "--blender", "missing-blender"]) == 2
    assert json.loads(capsys.readouterr().out)["pending"] == ["mesh_validate_clean", "packed_images_intact"]


@pytest.mark.parametrize("packed,expected", [({"wall": "a"*64}, True), ({}, False),
                                              ({"wall": "b"*64}, False)])
def test_headless_blender_image_comparison(monkeypatch, tmp_path, packed, expected):
    def fake_run(args, **kwargs):
        assert "--background" in args and "--disable-autoexec" in args
        compile(args[-1], "<blender-check>", "exec")
        return gate.subprocess.CompletedProcess(args, 0, stdout="log\nMRE5=" + json.dumps([True, packed]))

    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    flags = gate._blender("blender", tmp_path / "final.blend", {"wall": "a"*64})
    assert flags == dict(mesh_validate_clean=True, packed_images_intact=expected)


def test_needle_sample_count_does_not_accept_bool(tmp_path):
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(dict(GOOD, needle_slivers=False, needle_samples=[[.1, .2]])))
    with pytest.raises(SystemExit) as error:
        gate.main([str(path)])
    assert error.value.code == 2
