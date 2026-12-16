"""MRE-5 gate contracts. No native programs or model files required."""
import json
import math

import pytest

from tools.v3_engine.solid_rebuilder import verify_zero_error as gate


GOOD = dict(open_edges=0, non_manifold=0, cracks_or_tjunctions=0, needle_slivers=0,
            coplanar_same_mat_edges=0, concave_faces=0, flicker=0, reversed_normals=0,
            buried_cavity_trash=0, max_fv=4, area_ratio=0.998, max_bbox_delta_m=0.02,
            sculta_watertight=True)


def test_exact_limits_and_repeatable_json():
    report = gate.evaluate_zero_error_gate(GOOD)
    assert report.passed and not report.failures
    assert json.loads(report.to_json())["metrics"] == GOOD
    assert gate.evaluate_zero_error_gate(dict(reversed(GOOD.items()))).to_json() == report.to_json()


@pytest.mark.parametrize("key", GOOD)
def test_each_failure_and_missing_measurement(key):
    bad = dict(max_fv=5, area_ratio=math.nextafter(.998, 0),
               max_bbox_delta_m=math.nextafter(.02, 1), sculta_watertight=False)
    report = gate.evaluate_zero_error_gate({**GOOD, key: bad.get(key, 1)})
    assert not report.passed and report.failures == (key,)
    incomplete = GOOD.copy()
    del incomplete[key]
    report = gate.evaluate_zero_error_gate(incomplete)
    assert not report.passed and report.pending == (key,)


@pytest.mark.parametrize("key,value", [
    ("open_edges", False), ("open_edges", -1), ("non_manifold", 0.0), ("flicker", "0"),
    ("area_ratio", math.nan), ("area_ratio", math.inf), ("max_bbox_delta_m", -1),
    ("max_fv", None), ("sculta_watertight", 1),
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
    assert gate.main([str(path), "--pc1", "a.obj", "b.obj", "orig.json", "final.json"]) == 2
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


def test_sculta_limits_before_rounding(monkeypatch):
    from tools.v3_engine import sculta_bridge
    part = dict(ok=True, bbox_min=[0, 0, 0], bbox_max=[1, 1, 1],
                watertight=True, non_manifold=0, boundary_edges=0)
    result = dict(before=part, after=dict(part, bbox_min=[.0200001, 0, 0]), max_bbox_delta_m=.02)
    monkeypatch.setattr(sculta_bridge, "compare_before_after", lambda *a, **kw: result)
    metrics = gate._sculta("a.obj", "b.obj")
    assert gate.evaluate_zero_error_gate(GOOD | metrics).failures == ("max_bbox_delta_m",)
    result["after"]["boundary_edges"] = 1
    assert not gate._sculta("a.obj", "b.obj")["sculta_watertight"]
    result["after"]["bbox_max"] = []
    with pytest.raises(ValueError):
        gate._sculta("a.obj", "b.obj")


def test_pc1_live_results_override_audit(monkeypatch, tmp_path, capsys):
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(GOOD))
    monkeypatch.setattr(gate, "_sculta", lambda *_: dict(sculta_watertight=True, max_bbox_delta_m=0))
    monkeypatch.setattr(gate, "_embree", lambda *_: dict(buried_cavity_trash=1, guard26_passed=False))
    assert gate.main([str(path), "--pc1", "a.obj", "b.obj", "a.json", "b.json"]) == 1
    assert json.loads(capsys.readouterr().out)["failures"] == ["buried_cavity_trash", "guard26_passed"]


def test_strict_script_failure_is_binding(monkeypatch, tmp_path, capsys):
    from tools.v3_engine import sculta_bridge

    audit = tmp_path / "audit.json"
    audit.write_text(json.dumps(GOOD))
    script = tmp_path / "part.sculta"
    script.write_text("part")
    monkeypatch.setattr(gate, "_sculta", lambda *_: dict(sculta_watertight=True, max_bbox_delta_m=0))
    monkeypatch.setattr(gate, "_embree", lambda *_: dict(buried_cavity_trash=0, guard26_passed=True))
    monkeypatch.setattr(sculta_bridge, "build_brep_solid", lambda source: dict(ok=False))
    assert gate.main([str(audit), "--pc1", "a.obj", "b.obj", "a.json", "b.json",
                      "--strict-script", str(script)]) == 1
    assert json.loads(capsys.readouterr().out)["failures"] == ["sculta_watertight"]
