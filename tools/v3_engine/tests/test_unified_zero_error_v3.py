"""Integration tests for Unified Zero-Error Engine V3 (`unified_zero_error_v3.py`)."""

from __future__ import annotations

import pathlib

import pytest

from tools.v3_engine.solid_rebuilder import unified_zero_error_v3 as uv3
from tools.v3_engine.tests.test_verify_zero_error import _write_tiny_png


def test_unified_zero_error_synthetic_floor_with_detail_and_scoped_materials(tmp_path: pathlib.Path):
    """End-to-end synthetic Blender 5.1 test: closed structure room + wooden railing post + isolated materials."""
    src_dir = tmp_path / "src"
    tex_dir = src_dir / "textures"
    tex_dir.mkdir(parents=True)
    _write_tiny_png(tex_dir / "wall.png", (210, 210, 210))
    _write_tiny_png(tex_dir / "wood.png", (140, 80, 40))

    mtl = src_dir / "unit.mtl"
    mtl.write_text(
        "newmtl Mat_Wall\nKd 0.8 0.8 0.8\nmap_Kd textures/wall.png\n"
        "newmtl Mat_Wood_Railing\nKd 0.5 0.3 0.15\nmap_Kd textures/wood.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib unit.mtl"]
    verts = []
    faces_lines = []

    def add_box(ox, oy, oz, sx, sy, sz, mat):
        base = len(verts)
        for z in (oz, oz + sz):
            for y in (oy, oy + sy):
                for x in (ox, ox + sx):
                    verts.append((x, y, z))
        quads = [
            (0, 2, 3, 1),
            (4, 5, 7, 6),
            (0, 1, 5, 4),
            (1, 3, 7, 5),
            (3, 2, 6, 7),
            (2, 0, 4, 6),
        ]
        faces_lines.append(f"usemtl {mat}")
        for a, b, c, d in quads:
            faces_lines.append(f"f {base+a+1}/1 {base+b+1}/2 {base+c+1}/3")
            faces_lines.append(f"f {base+a+1}/1 {base+c+1}/3 {base+d+1}/4")

    # Closed structural slab + closed railing post on top
    add_box(0.0, 0.0, 0.0, 4.0, 4.0, 0.2, "Mat_Wall")
    add_box(1.0, 1.0, 0.2, 0.05, 0.05, 0.9, "Mat_Wood_Railing")

    for x, y, z in verts:
        lines.append(f"v {x} {y} {z}")
    lines.extend(["vt 0 0", "vt 1 0", "vt 1 1", "vt 0 1"])
    lines.extend(faces_lines)

    obj = src_dir / "UNIT_FLOOR_4F.obj"
    obj.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_dir = tmp_path / "out"
    res = uv3.run_unified_zero_error_floor(
        obj,
        out_dir,
        floor_id="UNIT_FLOOR_4F",
        rag_db_path=tmp_path / "rag.sqlite",
        verify=True,
        qa_views=0,
    )
    assert res["grouping_audit"]["passed"] is True
    scoped_slots = [
        line for line in (out_dir / "UNIT_FLOOR_4F.unified.blueprint.json").read_text(encoding="utf-8").splitlines()
        if "Railings" in line
    ]
    assert scoped_slots, "Expected isolated Railings material slot in unified blueprint"
    assert res["blender_report"]["open_edges"] == 0
    assert res["blender_report"]["non_manifold_edges"] == 0
    assert res["blender_report"]["mesh_validate_clean"] is True
    assert res["blender_report"]["packed_images"] == 2
    s4 = res["stage4_report"]
    assert s4 is not None
    assert s4["metrics"]["open_edges"] == 0
    assert s4["metrics"]["non_manifold"] == 0
    assert s4["metrics"]["buried_cavity_trash"] == 0
    assert s4["metrics"]["reversed_normals"] == 0
    assert s4["solid_zero_error_hard_gate"]["passed"] is True
    check_md = out_dir / "check.md"
    assert check_md.is_file()
    assert check_md.read_text(encoding="utf-8").splitlines()[0] == "pass"
