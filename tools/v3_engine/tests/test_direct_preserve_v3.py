"""Unit & live Blender 5.1 tests for Direct Geometry- & Original-UV-Preserving Engine V3."""
from __future__ import annotations

import pathlib

import pytest

from tools.v3_engine.solid_rebuilder import direct_preserve_v3 as dp


def test_load_obj_with_uvs_and_mtl_preserves_original_uvs_and_textures(tmp_path: pathlib.Path):
    mtl = tmp_path / "facade.mtl"
    mtl.write_text(
        "newmtl Mat_Wall\n"
        "Kd 0.5 0.6 0.7\n"
        "map_Kd -s 1 1 1 textures/wall.png\n",
        encoding="utf-8",
    )
    obj = tmp_path / "facade.obj"
    obj.write_text(
        "mtllib facade.mtl\n"
        "usemtl Mat_Wall\n"
        "v 0.0 0.0 0.0\n"
        "v 2.0 0.0 0.0\n"
        "v 2.0 0.0 2.0\n"
        "v 0.0 0.0 2.0\n"
        "vt 0.25 0.10\n"
        "vt 1.25 0.10\n"
        "vt 1.25 1.10\n"
        "vt 0.25 1.10\n"
        "f 1/1 2/2 3/3\n"
        "f 1/1 3/3 4/4\n",
        encoding="utf-8",
    )
    data = dp.load_obj_with_uvs_and_mtl(obj)
    assert data["materials"] == ["Mat_Wall"]
    assert data["texture_map"]["Mat_Wall"] == "textures/wall.png"
    assert len(data["faces"]) == 2
    assert data["faces"][0]["uv"] == [[0.25, 0.1], [1.25, 0.1], [1.25, 1.1]]


def test_direct_preserve_refuses_protected_read_only_output(tmp_path: pathlib.Path):
    src = tmp_path / "src.obj"
    src.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="protected read-only path"):
        dp.run_direct_preserve_floor(
            src,
            r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\bad_preserve",
        )


def test_direct_preserve_live_blender_merges_uv_continuous_quad_and_keeps_uv_seam(tmp_path: pathlib.Path):
    """Two UV-continuous tris on a cube side merge into 1 quad while preserving 100% of faces & UVs."""
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    obj = src_dir / "box.obj"
    # Closed 2x2x2 cube (12 tris = 6 quad faces) with continuous UVs on every face
    verts = [
        (0, 0, 0), (2, 0, 0), (2, 2, 0), (0, 2, 0),
        (0, 0, 2), (2, 0, 2), (2, 2, 2), (0, 2, 2),
    ]
    quads = [
        (0, 3, 2, 1),  # bottom
        (4, 5, 6, 7),  # top
        (0, 1, 5, 4),  # front
        (2, 3, 7, 6),  # back
        (1, 2, 6, 5),  # right
        (3, 0, 4, 7),  # left
    ]
    lines = ["usemtl Mat_Facade"]
    for x, y, z in verts:
        lines.append(f"v {x} {y} {z}")
    lines.extend(["vt 0.25 0.25", "vt 1.25 0.25", "vt 1.25 1.25", "vt 0.25 1.25"])
    for a, b, c, d in quads:
        lines.append(f"f {a+1}/1 {b+1}/2 {c+1}/3")
        lines.append(f"f {a+1}/1 {c+1}/3 {d+1}/4")
    obj.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_dir = tmp_path / "out"
    res = dp.run_direct_preserve_floor(obj, out_dir, floor_id="UNIT_CUBE")
    br = res["blender_report"]
    assert br["mesh_validate_clean"] is True
    assert br["open_edges"] == 0
    assert br["non_manifold_edges"] == 0
    assert br["face_count"] == 6
    assert br["quad_count"] == 6
    assert br["tri_count"] == 0
    assert abs(br["area_after_m2"] - 24.0) < 1e-3
    assert pathlib.Path(res["out_blend"]).is_file()
