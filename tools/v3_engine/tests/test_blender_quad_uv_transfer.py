"""TDD tests for Stage 3 (MRE-4) Pure Blender 5.1 + MESHmachine 0.21.1 Quad/UV/Texture Pass."""
from __future__ import annotations

import pathlib
import struct
import subprocess
import sys
import zlib

import pytest

_V3_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_V3_DIR) not in sys.path:
    sys.path.insert(0, str(_V3_DIR))

from solid_rebuilder import blender_quad_uv_transfer as uv_mod  # noqa: E402


def _write_tiny_png(path: pathlib.Path, rgb: tuple[int, int, int] = (210, 195, 175)) -> None:
    """Write a valid 2x2 RGB PNG without external image dependencies."""
    w, h = 2, 2
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def test_refuses_inplace_overwrite_and_protected_paths(tmp_path):
    src = tmp_path / "floor.blend"
    src.write_bytes(b"stub")
    with pytest.raises(ValueError, match="in-place"):
        uv_mod.run_blender_quad_uv_transfer(src, src)

    protected = pathlib.Path(r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\test_out.blend")
    with pytest.raises(ValueError, match="protected"):
        uv_mod.run_blender_quad_uv_transfer(src, protected)


def test_evaluate_stage3_gates_catches_concave_open_uv_and_area_failures():
    bad_metrics = {
        "open_edges": 4,
        "non_manifold_edges": 1,
        "max_fv": 6,
        "concave_faces": 2,
        "area_ratio": 0.95,
        "inverted_uv_faces": 3,
        "mesh_invalid": True,
        "packed_images": 0,
        "expected_packed_images": 1,
        "has_custom_normals": True,
        "smooth_faces": 5,
    }
    ok, failures = uv_mod.evaluate_stage3_gates(bad_metrics)
    assert ok is False
    joined = " | ".join(failures)
    assert "open_edges" in joined
    assert "non_manifold_edges" in joined
    assert "max_fv" in joined
    assert "concave_faces" in joined
    assert "area_ratio" in joined
    assert "inverted_uv_faces" in joined
    assert "mesh_invalid" in joined
    assert "packed_images" in joined


def test_evaluate_stage3_gates_passes_clean_zero_error_metrics():
    good_metrics = {
        "open_edges": 0,
        "non_manifold_edges": 0,
        "max_fv": 4,
        "concave_faces": 0,
        "area_ratio": 1.0,
        "inverted_uv_faces": 0,
        "mesh_invalid": False,
        "packed_images": 2,
        "expected_packed_images": 2,
        "has_custom_normals": False,
        "smooth_faces": 0,
    }
    ok, failures = uv_mod.evaluate_stage3_gates(good_metrics)
    assert ok is True
    assert failures == []


@pytest.mark.skipif(
    not pathlib.Path(uv_mod.BLENDER_EXE).exists(),
    reason="Blender 5.1 binary not available in this environment",
)
def test_live_blender51_quad_uv_texture_pack_and_qa_render(tmp_path):
    """Build a watertight 2-part architectural floor+oblique wall .blend, run Stage 3, assert all gates."""
    src_blend = tmp_path / "stage2_solid.blend"
    out_blend = tmp_path / "stage3_textured.blend"
    qa_dir = tmp_path / "qa_renders"
    tex_wall = tmp_path / "wall_plaster.png"
    tex_slab = tmp_path / "floor_tile.png"
    _write_tiny_png(tex_wall, (220, 210, 195))
    _write_tiny_png(tex_slab, (150, 155, 165))

    # Create a clean watertight 2-part architectural .blend far from origin (~130m offset like UC!)
    setup_py = tmp_path / "make_fixture.py"
    setup_py.write_text(
        r'''
import bpy, bmesh, math, sys
from mathutils import Matrix

out_path = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)

def make_box(name, size_xyz, loc_xyz, rot_z_deg, mat_name):
    me = bpy.data.meshes.new(name + "_mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=size_xyz, verts=bm.verts)
    bmesh.ops.rotate(bm, cent=(0, 0, 0), matrix=Matrix.Rotation(math.radians(rot_z_deg), 3, "Z"), verts=bm.verts)
    bmesh.ops.translate(bm, vec=loc_xyz, verts=bm.verts)
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    me.materials.append(mat)
    obj = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(obj)
    return obj

make_box("Slab_Main", (6.0, 4.0, 0.25), (-130.0, 80.0, 35.2), 0.0, "uc_floor_tile")
make_box("Wall_Oblique", (5.0, 0.25, 3.0), (-129.0, 81.2, 36.825), 38.15, "uc_wall_plaster")
bpy.ops.wm.save_as_mainfile(filepath=out_path)
print("FIXTURE_CREATED_OK")
''',
        encoding="utf-8",
    )
    res_fix = subprocess.run(
        [uv_mod.BLENDER_EXE, "--factory-startup", "--background", "--python", str(setup_py), "--", str(src_blend)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert "FIXTURE_CREATED_OK" in res_fix.stdout, res_fix.stderr
    assert src_blend.exists() and src_blend.stat().st_size > 1000

    res = uv_mod.run_blender_quad_uv_transfer(
        src_blend,
        out_blend,
        texture_map={"uc_wall_plaster": str(tex_wall), "uc_floor_tile": str(tex_slab)},
        tile_scale=0.5,
        local_origin_xy=(-130.0, 80.0),
        qa_render_dir=qa_dir,
        qa_views=2,
    )
    assert res["strict_ok"] is True, f"Stage 3 gates failed: {res['failures']} | stderr={res.get('stderr')}"
    assert out_blend.exists() and out_blend.stat().st_size > 1000
    assert res["open_edges"] == 0
    assert res["non_manifold_edges"] == 0
    assert res["max_fv"] == 4
    assert res["concave_faces"] == 0
    assert res["inverted_uv_faces"] == 0
    assert res["area_ratio"] >= 0.999
    assert res["packed_images"] >= 2
    assert len(res["packed_image_sha256"]) >= 2
    assert all(len(d) == 64 for d in res["packed_image_sha256"].values())
    assert res["mesh_invalid"] is False
    assert res["has_custom_normals"] is False
    assert res["smooth_faces"] == 0
    assert len(res["qa_pngs"]) == 2
    for png in res["qa_pngs"]:
        p = pathlib.Path(png)
        assert p.exists() and p.stat().st_size > 1000
