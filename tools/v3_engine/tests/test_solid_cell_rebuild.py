"""Unit tests for Engine V3 Step 1: Planar-Region SOLID <-> AIR Cell Rebuild."""
from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

from tools.v3_engine.solid_rebuilder import solid_cell_rebuild as scr


def test_zero_sculta_and_zero_dissolve_limit_in_solid_cell_rebuild():
    src = Path(scr.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "sculta" not in alias.name.lower()
        elif isinstance(node, ast.ImportFrom):
            assert "sculta" not in (node.module or "").lower()
        elif isinstance(node, ast.Attribute):
            assert node.attr != "dissolve_limit"
    # Also ensure embedded Blender worker source contains zero dissolve_limit calls
    worker_src = scr._blender_write_solid_blend_worker_source()
    assert "dissolve_limit" not in worker_src


def test_solid_cell_step1_refuses_protected_read_only_output(tmp_path: Path):
    src = tmp_path / "src.obj"
    src.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="protected read-only path"):
        scr.run_solid_cell_step1(
            src,
            r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\bad_solid_cell",
            verify=False,
        )


def test_merge_coplanar_planar_regions_collapses_subdivided_wall():
    # A 4x2 wall on y=0 subdivided into 4 triangles -> 1 clean merged 2D region of 8.0 m^2
    verts = np.array(
        [
            [0.0, 0.0, 0.0],
            [2.0, 0.0, 0.0],
            [4.0, 0.0, 0.0],
            [0.0, 0.0, 2.0],
            [2.0, 0.0, 2.0],
            [4.0, 0.0, 2.0],
        ],
        dtype=np.float64,
    )
    tris = np.array([[0, 1, 4], [0, 4, 3], [1, 2, 5], [1, 5, 4]], dtype=np.int64)
    mats = np.array([0, 0, 1, 1], dtype=np.int64)
    norms = np.tile(np.array([0.0, -1.0, 0.0]), (4, 1))
    areas = np.full(4, 2.0, dtype=np.float64)

    regions = scr.merge_coplanar_planar_regions(verts, tris, mats, norms, areas)
    assert len(regions) == 1
    assert regions[0]["is_axis_aligned"] is True
    assert abs(regions[0]["area_m2"] - 8.0) < 1e-6
    assert set(regions[0]["mat_geoms_2d"].keys()) == {0, 1}


def _box_payload(ox: float, oy: float, oz: float, sx: float, sy: float, sz: float, *, invert: bool = False):
    verts = [
        [ox, oy, oz],
        [ox + sx, oy, oz],
        [ox + sx, oy + sy, oz],
        [ox, oy + sy, oz],
        [ox, oy, oz + sz],
        [ox + sx, oy, oz + sz],
        [ox + sx, oy + sy, oz + sz],
        [ox, oy + sy, oz + sz],
    ]
    quads = [
        (0, 3, 2, 1),  # -Z
        (4, 5, 6, 7),  # +Z
        (0, 1, 5, 4),  # -Y
        (1, 2, 6, 5),  # +X
        (2, 3, 7, 6),  # +Y
        (3, 0, 4, 7),  # -X
    ]
    faces = []
    for a, b, c, d in quads:
        if invert:
            a, b, c, d = a, d, c, b
        faces.append({"v": [a, b, c], "m": 0, "uv": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]})
        faces.append({"v": [a, c, d], "m": 0, "uv": [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]]})
    return verts, faces


def test_rebuild_solid_cell_boundary_closes_hollow_cavity_and_open_edges():
    # Outer 6x6x4 solid room shell + sealed 2x2x2 hollow buried cavity inside it!
    # Also remove 1 top triangle from outer box to simulate an open edge in raw input.
    v_out, f_out = _box_payload(-100.0, -500.0, 10.0, 6.0, 6.0, 4.0, invert=False)
    v_cav, f_cav = _box_payload(-98.0, -498.0, 11.0, 2.0, 2.0, 2.0, invert=True)
    off = len(v_out)
    verts = v_out + v_cav
    # Drop 1 triangle of top cap to create open edges in source
    faces_raw = f_out[:-1] + [{"v": [i + off for i in f["v"]], "m": 0, "uv": f["uv"]} for f in f_cav]
    # Cleaned visible surface (outer shell with open cap)
    cleaned = {"materials": ["Mat_Wall"], "verts": v_out, "faces": f_out[:-1]}
    raw = {"materials": ["Mat_Wall"], "verts": verts, "faces": faces_raw}

    res = scr.rebuild_solid_cell_boundary(raw, cleaned)
    st = res["stats"]
    assert st["open_edges_step1"] == 0
    assert st["non_manifold_edges_step1"] == 0
    assert st["buried_tris_step1"] == 0
    assert st["final_tris"] > 0
    assert st["immutable_ext_air_cells"] >= 0


def test_compute_views26_air_visibility_separates_exterior_from_enclosed_interior():
    # Closed 4x4x4 box centered at origin: exterior point sees VIEWS_26 cameras, interior center sees 0
    verts, faces = _box_payload(-2.0, -2.0, -2.0, 4.0, 4.0, 4.0, invert=False)
    v_arr = np.asarray(verts, dtype=np.float64)
    tris = np.asarray([f["v"] for f in faces], dtype=np.int64)
    rc = scr.EmbreeCaster(v_arr, tris)
    pts = np.array([[0.0, 0.0, 0.0], [5.0, 0.0, 0.0], [0.0, -4.0, 0.0]], dtype=np.float64)
    vis = scr.compute_views26_air_visibility(pts, rc)
    assert int(vis[0]) == 0
    assert int(vis[1]) > 0
    assert int(vis[2]) > 0
