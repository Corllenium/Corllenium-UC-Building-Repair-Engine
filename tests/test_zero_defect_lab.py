"""Tests for the Local Zero-Defect 3D Model Repair Lab."""

from __future__ import annotations

import pathlib

import numpy as np
import trimesh
from fastapi.testclient import TestClient

from tools.local_zero_defect_lab.server import _ensure_builtin_fixture, app
from tools.local_zero_defect_lab.zero_defect_engine import (
    RepairOptions,
    audit_mesh_zero_defect,
    repair_mesh_zero_defect,
)


def test_repair_wall_top_open_edge_tjunction_and_flipped_normal_hits_perfect_zero(tmp_path: pathlib.Path) -> None:
    fixture = _ensure_builtin_fixture()
    before_mesh = trimesh.load(str(fixture), force="mesh", process=False)
    before_audit = audit_mesh_zero_defect(before_mesh)
    assert before_audit["counts"]["open_edges"] > 0
    assert before_audit["counts"]["t_junction_cracks"] > 0
    assert before_audit["counts"]["perfect_zero_score"] is False

    out_dir = tmp_path / "job_01"
    report = repair_mesh_zero_defect(
        fixture,
        out_dir,
        options=RepairOptions(
            weld_mm=0.5,
            split_tjunctions=True,
            seal_open_edges=True,
            manifold_solidify=True,
            fix_coplanar_flicker=True,
        ),
    )

    after = report["after"]["counts"]
    assert after["open_edges"] == 0
    assert after["t_junction_cracks"] == 0
    assert after["non_manifold_edges"] == 0
    assert after["flicker_coplanar"] == 0
    assert after["reversed_normals"] == 0
    assert after["sliver_tris"] == 0
    assert after["outer_facade_retention_pct"] >= 99.5
    assert after["perfect_zero_score"] is True
    assert (out_dir / "before.glb").is_file()
    assert (out_dir / "after.glb").is_file()
    assert (out_dir / "after.obj").is_file()
    assert (out_dir / "report.json").is_file()


def test_repair_handles_split_vertex_unwelded_wall_top_diagonal_open_edge(tmp_path: pathlib.Path) -> None:
    """Reproduces media_1797415843456_a4eec0b7.jpg: two touching wall triangles with unshared top vertices."""
    # Closed box whose top face is split into 2 tris using DUPLICATE slightly-offset vertices (0.2 mm gap)
    box = trimesh.creation.box(extents=(2.0, 1.0, 0.4))
    tris = box.vertices[box.faces].copy()
    # Perturb vertices of the last triangle slightly within 0.25 mm and duplicate vertex array (unwelded!)
    flat_v = tris.reshape(-1, 3)
    flat_v[-1, 0] += 0.0002
    flat_f = np.arange(len(flat_v), dtype=np.int64).reshape(-1, 3)
    broken = trimesh.Trimesh(vertices=flat_v, faces=flat_f, process=False)

    obj_in = tmp_path / "split_wall.obj"
    broken.export(str(obj_in))
    report = repair_mesh_zero_defect(obj_in, tmp_path / "out", options=RepairOptions(weld_mm=0.5))
    after = report["after"]["counts"]
    assert after["open_edges"] == 0
    assert after["t_junction_cracks"] == 0
    assert after["non_manifold_edges"] == 0
    assert after["perfect_zero_score"] is True


def test_fastapi_sources_and_run_endpoints(tmp_path: pathlib.Path) -> None:
    client = TestClient(app)
    res_src = client.get("/api/sources")
    assert res_src.status_code == 200
    payload = res_src.json()
    assert any(s["id"] == "fixture::wall_top_open_edge" for s in payload["sources"])

    fixture_item = next(s for s in payload["sources"] if s["id"] == "fixture::wall_top_open_edge")
    res_run = client.post("/api/run", json={"source_path": fixture_item["path"]})
    assert res_run.status_code == 200
    rep = res_run.json()
    assert rep["after"]["counts"]["perfect_zero_score"] is True
    assert rep["after"]["counts"]["open_edges"] == 0
    assert client.get(rep["urls"]["beforeGlb"]).status_code == 200
    assert client.get(rep["urls"]["afterGlb"]).status_code == 200
