"""Comprehensive tests for MRE-5 Stage 4 Pure Blender 5.1 Zero-Error Verification Gate.

Pure-Python / JSON gate tests run in any cloud environment (no Blender/Embree required).
Headless Blender 5.1 integration tests run automatically on PC 1 when Blender 5.1 is present.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import zlib

import numpy as np
import pytest

from engine.vis.interior import buried_cavity_mask
from tools.v3_engine.solid_rebuilder import verify_zero_error as gate


BLENDER_51 = Path(gate.DEFAULT_BLENDER_EXE)
HAS_BLENDER_51 = BLENDER_51.exists()

GOOD = dict(
    open_edges=0,
    non_manifold=0,
    cracks_or_tjunctions=0,
    needle_slivers=0,
    coplanar_same_mat_edges=0,
    concave_faces=0,
    flicker=0,
    reversed_normals=0,
    buried_cavity_trash=0,
    max_fv=4,
    area_ratio=0.998,
    max_bbox_delta_m=0.02,
    mesh_validate_clean=True,
    packed_images_intact=True,
    guard26_passed=True,
)


# ---------------------------------------------------------------------------
# Cloud-Testable Pure-Python / JSON Gate Contracts (Phone Codex #1 + MRE-5)
# ---------------------------------------------------------------------------

def test_exact_limits_and_repeatable_json():
    report = gate.evaluate_zero_error_gate(GOOD)
    assert report.passed and not report.failures
    assert json.loads(report.to_json())["metrics"] == GOOD
    assert gate.evaluate_zero_error_gate(dict(reversed(GOOD.items()))).to_json() == report.to_json()


@pytest.mark.parametrize("key", GOOD)
def test_each_failure_and_missing_measurement(key):
    bad = dict(
        max_fv=5,
        area_ratio=math.nextafter(0.998, 0),
        max_bbox_delta_m=math.nextafter(0.02, 1),
        mesh_validate_clean=False,
        packed_images_intact=False,
        guard26_passed=False,
    )
    report = gate.evaluate_zero_error_gate({**GOOD, key: bad.get(key, 1)})
    assert not report.passed and report.failures == (key,)
    incomplete = GOOD.copy()
    del incomplete[key]
    report = gate.evaluate_zero_error_gate(incomplete)
    assert not report.passed and report.pending == (key,)


@pytest.mark.parametrize(
    "key,value",
    [
        ("open_edges", False),
        ("open_edges", -1),
        ("non_manifold", 0.0),
        ("flicker", "0"),
        ("area_ratio", math.nan),
        ("area_ratio", math.inf),
        ("max_bbox_delta_m", -1),
        ("max_fv", None),
        ("mesh_validate_clean", 1),
        ("packed_images_intact", 1),
        ("guard26_passed", 1),
    ],
)
def test_invalid_evidence(key, value):
    report = gate.evaluate_zero_error_gate({**GOOD, key: value})
    assert not report.passed and report.invalid == (key,)
    assert key not in json.loads(report.to_json())["metrics"]


def test_returns_all_errors():
    report = gate.evaluate_zero_error_gate(dict(GOOD, flicker=2, open_edges=1, max_fv=6))
    assert report.failures == ("open_edges", "flicker", "max_fv")


@pytest.mark.parametrize(
    "q,length,expected",
    [(0.05, 1, False), (0.01, 0.5, False), (0.049, 0.501, True), (0.05, 0.5, False)],
)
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
    audit["needle_samples"] = [[0.01, 0.5], [0.049, 0.501], [0.05, 1]]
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
    monkeypatch.setattr(
        gate, "_blender", lambda *_: dict(mesh_validate_clean=False, packed_images_intact=False)
    )
    assert gate.main([str(path), "--blend", "floor.blend"]) == 1
    assert json.loads(capsys.readouterr().out)["failures"] == [
        "mesh_validate_clean",
        "packed_images_intact",
    ]


def test_missing_blender_cannot_pass(tmp_path, capsys):
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(dict(GOOD, packed_image_sha256={"wall": "a" * 64})))
    assert gate.main([str(path), "--blend", "floor.blend", "--blender", "missing-blender"]) == 2
    assert json.loads(capsys.readouterr().out)["pending"] == [
        "mesh_validate_clean",
        "packed_images_intact",
    ]


@pytest.mark.parametrize(
    "packed,expected",
    [({"wall": "a" * 64}, True), ({}, False), ({"wall": "b" * 64}, False)],
)
def test_headless_blender_image_comparison(monkeypatch, tmp_path, packed, expected):
    def fake_run(args, **kwargs):
        assert "--background" in args and "--disable-autoexec" in args
        compile(args[-1], "<blender-check>", "exec")
        return gate.subprocess.CompletedProcess(args, 0, stdout="log\nMRE5=" + json.dumps([True, packed]))

    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    flags = gate._blender("blender", tmp_path / "final.blend", {"wall": "a" * 64})
    assert flags == dict(mesh_validate_clean=True, packed_images_intact=expected)


def test_needle_sample_count_does_not_accept_bool(tmp_path):
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(dict(GOOD, needle_slivers=False, needle_samples=[[0.1, 0.2]])))
    with pytest.raises(SystemExit) as error:
        gate.main([str(path)])
    assert error.value.code == 2


# ---------------------------------------------------------------------------
# Pure-Python Direct Geometry & Guardrail Tests (Zero Sculta)
# ---------------------------------------------------------------------------

def _write_tiny_png(path: Path, rgb: tuple[int, int, int] = (200, 210, 220)) -> str:
    """Write a valid 2x2 RGB PNG and return its SHA-256 hex digest."""
    w, h = 2, 2
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)
    return hashlib.sha256(png).hexdigest()


def _unit_box_mesh(
    ox: float = -130.0,
    oy: float = -600.0,
    oz: float = 35.0,
    sx: float = 4.0,
    sy: float = 4.0,
    sz: float = 3.0,
):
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
    faces = [
        {"v": [0, 3, 2, 1], "m": 0},  # bottom -Z
        {"v": [4, 5, 6, 7], "m": 0},  # top +Z
        {"v": [0, 1, 5, 4], "m": 0},  # front -Y
        {"v": [1, 2, 6, 5], "m": 0},  # right +X
        {"v": [2, 3, 7, 6], "m": 0},  # back +Y
        {"v": [3, 0, 4, 7], "m": 0},  # left -X
    ]
    return verts, faces


def test_zero_sculta_dependency_in_verify_zero_error():
    src_path = Path(gate.__file__)
    text = src_path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "sculta" not in alias.name.lower()
        elif isinstance(node, ast.ImportFrom):
            assert "sculta" not in (node.module or "").lower()


def test_protected_read_only_paths_refused():
    for bad in (
        r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\out.json",
        r"E:\Corllenium model backup\01_DEPLOYED_PRODUCTION\foo.png",
        r"D:\PROJECTS\03-Corllenium-UC-Game\UC_V58_CleanReview_v11_20261214\a.blend",
        r"D:\PROJECTS\06-Environment-Authoring\ARCHI_EngineV2.blend",
    ):
        with pytest.raises(ValueError, match="protected read-only"):
            gate.check_protected_output_path(bad)


def test_walkable_interior_rooms_never_flagged_as_buried_cavity():
    ext_vis = np.array([0, 0, 1, 5], dtype=np.int64)
    int_vis = np.array([0, 3, 0, 2], dtype=np.int64)
    mask = buried_cavity_mask(ext_vis, int_vis)
    assert mask.tolist() == [True, False, False, False]


def test_obj_loader_and_material_alignment(tmp_path):
    obj = tmp_path / "orig.obj"
    obj.write_text(
        "v 0 0 0\nv 2 0 0\nv 2 2 0\nv 0 2 0\nusemtl minecraft_concrete_white\nf 1 2 3 4\n",
        encoding="utf-8",
    )
    before = gate.load_obj_payload(obj)
    assert before["materials"] == ["default", "minecraft_concrete_white"]
    assert math.isclose(before["total_area_m2"], 4.0, rel_tol=1e-6)
    assert before["world_bbox"]["size"] == [2.0, 2.0, 0.0]

    blueprint = {
        "material_slots": [
            {"slot_name": "M01_White_Concrete", "source_material": "minecraft_concrete_white"},
        ]
    }
    after = {
        "materials": ["M01_White_Concrete.001"],
        "verts": before["verts"],
        "faces": [{"v": [0, 1, 2, 3], "m": 0}],
    }
    aligned = gate.align_payload_materials(before, after, blueprint=blueprint)
    assert aligned["faces"][0]["m"] == 1


def test_tjunction_detector_clean_vs_cracked_at_uc_offset():
    verts, faces = _unit_box_mesh(ox=-130.0, oy=-600.0, oz=35.0)
    assert gate.count_tjunctions(verts, faces) == 0

    verts_bad = list(verts) + [
        [-128.0, -600.0, 35.0],
        [-128.0, -602.0, 35.0],
        [-126.0, -602.0, 35.0],
        [-126.0, -600.0, 35.0],
    ]
    faces_bad = list(faces) + [{"v": [8, 9, 10, 11], "m": 0}]
    assert gate.count_tjunctions(verts_bad, faces_bad) >= 1


def test_coplanar_flicker_detector_clean_vs_overlapping_caps_at_uc_offset():
    verts, faces = _unit_box_mesh(ox=-130.0, oy=-600.0, oz=35.0)
    res_clean = gate.count_coplanar_flicker_pairs(verts, faces)
    assert res_clean["flicker_pairs"] == 0
    assert res_clean["overlap_area_m2"] == 0.0
    assert res_clean["opposite_normal_kiss_pairs"] == 0

    # Same-normal overlapping cap (+Z on +Z top face) -> TRUE Z-fighting flicker!
    verts_bad = list(verts) + [
        [-129.0, -599.0, 38.0],
        [-127.0, -599.0, 38.0],
        [-127.0, -597.0, 38.0],
        [-129.0, -597.0, 38.0],
    ]
    faces_bad = list(faces) + [{"v": [8, 9, 10, 11], "m": 0}]
    res_bad = gate.count_coplanar_flicker_pairs(verts_bad, faces_bad)
    assert res_bad["flicker_pairs"] == 1
    assert math.isclose(res_bad["overlap_area_m2"], 4.0, abs_tol=1e-3)
    assert res_bad["opposite_normal_kiss_pairs"] == 0

    # Opposite-normal flush kiss (-Z touching +Z top face of disjoint box) -> 0 flicker, 1 kiss!
    faces_kiss = list(faces) + [{"v": [8, 11, 10, 9], "m": 0}]
    res_kiss = gate.count_coplanar_flicker_pairs(verts_bad, faces_kiss)
    assert res_kiss["flicker_pairs"] == 0
    assert res_kiss["opposite_normal_kiss_pairs"] == 1
    assert math.isclose(res_kiss["opposite_normal_kiss_area_m2"], 4.0, abs_tol=1e-3)


@pytest.mark.skipif(not HAS_BLENDER_51, reason="Headless Blender 5.1 not installed")
def test_headless_blender_direct_measurement_clean_and_defective(tmp_path):
    tex_path = tmp_path / "wall_white.png"
    tex_sha = _write_tiny_png(tex_path)
    clean_blend = tmp_path / "clean_box.blend"
    bad_blend = tmp_path / "bad_box.blend"
    qa_dir = tmp_path / "qa_pngs"

    verts, faces = _unit_box_mesh(ox=-130.0, oy=-600.0, oz=35.0, sx=6.0, sy=6.0, sz=4.0)
    src_obj = tmp_path / "clean_box.obj"
    lines = ["usemtl Mat_Wall"]
    for x, y, z in verts:
        lines.append(f"v {x} {y} {z}")
    for f in faces:
        lines.append("f " + " ".join(str(i + 1) for i in f["v"]))
    src_obj.write_text("\n".join(lines) + "\n", encoding="utf-8")

    creator_py = tmp_path / "make_fixtures.py"
    creator_py.write_text(
        f"""
import bpy, bmesh
from mathutils import Vector

def make_scene(out_path, defective=False):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mat = bpy.data.materials.new("Mat_Wall")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tex = nt.nodes.new("ShaderNodeTexImage")
    img = bpy.data.images.load(r"{tex_path}")
    tex.image = img
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    bpy.ops.file.pack_all()

    me = bpy.data.meshes.new("BoxMesh")
    obj = bpy.data.objects.new("BoxObj", me)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)

    bm = bmesh.new()
    vs = [bm.verts.new(Vector(p)) for p in {verts!r}]
    for f in {faces!r}:
        bm.faces.new([vs[i] for i in f["v"]])
    if defective:
        vs2 = [bm.verts.new(Vector((p[0], p[1], p[2]))) for p in [
            (-129.0, -599.0, 39.0), (-125.0, -599.0, 39.0),
            (-125.0, -595.0, 39.0), (-129.0, -595.0, 39.0),
        ]]
        bm.faces.new(vs2)
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    bpy.ops.wm.save_as_mainfile(filepath=out_path)

make_scene(r"{clean_blend}", defective=False)
make_scene(r"{bad_blend}", defective=True)
print("FIXTURES_READY")
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [str(BLENDER_51), "--background", "--factory-startup", "--python-exit-code", "1", "--python", str(creator_py)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "FIXTURES_READY" in proc.stdout

    clean_report = gate.verify_floor_blend(
        clean_blend,
        source_obj=src_obj,
        expected_sha256={"wall_white.png": tex_sha},
        qa_render_dir=qa_dir,
        qa_views=2,
        blender_exe=str(BLENDER_51),
    )
    m = clean_report["metrics"]
    assert m["open_edges"] == 0
    assert m["non_manifold"] == 0
    assert m["cracks_or_tjunctions"] == 0
    assert m["needle_slivers"] == 0
    assert m["coplanar_same_mat_edges"] == 0
    assert m["concave_faces"] == 0
    assert m["max_fv"] == 4
    assert m["flicker"] == 0
    assert m["reversed_normals"] == 0
    assert m["mesh_validate_clean"] is True
    assert m["packed_images_intact"] is True
    assert m["max_bbox_delta_m"] <= 0.001
    assert m["area_ratio"] >= 0.999
    assert len(clean_report["diagnostics"]["qa_pngs"]) == 2
    assert all(Path(p).exists() and Path(p).stat().st_size > 0 for p in clean_report["diagnostics"]["qa_pngs"])

    bad_report = gate.verify_floor_blend(
        bad_blend,
        source_obj=src_obj,
        expected_sha256={"wall_white.png": tex_sha},
        qa_views=0,
        blender_exe=str(BLENDER_51),
    )
    assert not bad_report["passed"]
    assert bad_report["metrics"]["open_edges"] == 4
    assert bad_report["metrics"]["flicker"] == 1
    assert "open_edges" in bad_report["failures"]
    assert "flicker" in bad_report["failures"]


def test_exterior_preservation_hard_rule_blocks_facade_form_and_texture_destruction():
    """Owner Hard Rule (2026-12-17): schematic rebuilds that drop facade pixels, shift form,
    seal openings, or swap original textures MUST fail the exterior preservation gate."""
    schematic_destructive = {
        "model_px": 5_759_475,
        "holes": 10_830,
        "fragment_removed": 0,
        "material_changed": 1_358_689,
        "moved_other": 512_068,
        "grown": 186_941,
    }
    bad = gate.enforce_exterior_preservation_rule(schematic_destructive)
    assert bad["passed"] is False
    assert any(v.startswith("exterior_facade_destroyed:") for v in bad["violations"])
    assert any(v.startswith("original_textures_destroyed:") for v in bad["violations"])
    assert any(v.startswith("original_form_shifted:") for v in bad["violations"])
    assert any(v.startswith("openings_or_exterior_grown:") for v in bad["violations"])

    preserve_ok = {
        "model_px": 5_759_475,
        "holes": 0,
        "fragment_removed": 0,
        "material_changed": 6,
        "moved_other": 0,
        "grown": 1,
    }
    good = gate.enforce_exterior_preservation_rule(preserve_ok)
    assert good["passed"] is True
    assert good["violations"] == []

    dash12 = gate.build_dashboard_12_error_summary(
        {
            "flicker": 0,
            "buried_cavity_trash": 0,
            "reversed_normals": 0,
            "needle_slivers": 0,
            "open_edges": 0,
            "cracks_or_tjunctions": 0,
            "coplanar_same_mat_edges": 0,
            "non_manifold": 0,
        },
        {"guard26_totals": {"holes": 0, "fragment_removed": 0, "edge_flicker_hole": 0}},
        total_coplanar_same_mat_edges=0,
    )
    assert set(dash12.keys()) >= {
        "flicker_diff",
        "flicker_same",
        "hidden_inside",
        "reversed",
        "loose_slivers",
        "open_edges",
        "cracks_tjunc",
        "missing_outer_facade",
        "missing_interior_visible",
        "torn_outer_seams",
        "gridlines_flat_surface",
        "internal_surface_lines_tseams",
    }
    assert all(v == 0 for v in dash12.values())


def test_closed_post_on_landing_is_not_a_crack():
    verts, faces = _unit_box_mesh()
    post, sides = _unit_box_mesh(ox=-128, oz=38, sx=.08, sy=.08, sz=1)
    tagged = [dict(f, o=0) for f in faces] + [
        dict(f, v=[i + len(verts) for i in f["v"]], o=1) for f in sides
    ]
    points = verts + post
    assert gate.count_tjunctions(points, tagged) == 0
    legacy = [{"v": f["v"]} for f in tagged]
    count = gate.count_tjunctions(points, legacy)
    assert count > 0
    assert gate.count_tjunctions(points, tagged, same_component_only=False) == count
    assert gate.count_tjunctions(points, [legacy[0], *tagged[1:]]) == count


def test_component_filter_keeps_real_cracks_and_custom_tolerance():
    pts = [[0, 0, 0], [2, 0, 0], [0, 2, 0], [1, -.0004, 0], [1, -1, 0], [2, -1, 0]]
    faces = [{"v": [0, 1, 2], "o": 7}, {"v": [3, 4, 5], "o": 7}]
    assert gate.count_tjunctions(pts, faces) == 1
    assert gate.count_tjunctions(pts, faces, tol=.0001) == 0
    faces[1]["o"] = 42
    assert gate.count_tjunctions(pts, faces) == 0


def test_measurement_worker_includes_object_on_every_face():
    source = gate._blender_measure_worker_source()
    compile(source, "<worker>", "exec")
    assert "for obj_idx, obj in enumerate(mesh_objs)" in source
    assert '"o": obj_idx' in source


def test_solid_zero_error_hard_gate_requires_exterior_open_edges_and_buried_cavity_zero():
    """Milestone A Hard Gate: reject unless exterior_preservation_hard_rule.passed == True
    AND open_edges == 0 AND buried_cavity_trash == 0."""
    ext_ok = gate.enforce_exterior_preservation_rule(
        {
            "model_px": 5_759_475,
            "holes": 0,
            "fragment_removed": 0,
            "material_changed": 6,
            "moved_other": 0,
            "grown": 1,
        }
    )
    ext_bad = gate.enforce_exterior_preservation_rule(
        {
            "model_px": 5_759_475,
            "holes": 2,
            "fragment_removed": 0,
            "material_changed": 3699,
            "moved_other": 9595,
            "grown": 0,
        }
    )

    ok_res = gate.enforce_solid_zero_error_hard_gate(
        {"open_edges": 0, "buried_cavity_trash": 0},
        ext_ok,
    )
    assert ok_res["passed"] is True
    assert ok_res["violations"] == []
    assert ok_res["exterior_preservation_passed"] is True
    assert ok_res["open_edges"] == 0
    assert ok_res["buried_cavity_trash"] == 0

    # Rejects --mode preserve pattern (ext ok, but open_edges > 0 and buried > 0)
    pres_res = gate.enforce_solid_zero_error_hard_gate(
        {"open_edges": 3520, "buried_cavity_trash": 170},
        ext_ok,
    )
    assert pres_res["passed"] is False
    assert any(v.startswith("open_edges_nonzero:") for v in pres_res["violations"])
    assert any(v.startswith("buried_cavity_trash_nonzero:") for v in pres_res["violations"])

    # Rejects thin-skin adaptive pattern (open_edges == 0, but ext failed and buried > 0)
    thin_res = gate.enforce_solid_zero_error_hard_gate(
        {"open_edges": 0, "buried_cavity_trash": 29989},
        ext_bad,
    )
    assert thin_res["passed"] is False
    assert any(v.startswith("exterior_preservation_hard_rule_failed:") for v in thin_res["violations"])
    assert any(v.startswith("buried_cavity_trash_nonzero:") for v in thin_res["violations"])

    # Rejects missing / non-int metrics (never silently passes)
    missing_res = gate.enforce_solid_zero_error_hard_gate({"open_edges": 0}, ext_ok)
    assert missing_res["passed"] is False
    assert any(v.startswith("buried_cavity_trash_nonzero:") for v in missing_res["violations"])


def _box_payload(
    verts_origin=(0.0, 0.0, 0.0),
    size=(2.0, 2.0, 2.0),
    omit_top: bool = False,
    omit_bottom: bool = False,
    side_mat: int = 0,
    top_mat: int = 0,
):
    ox, oy, oz = verts_origin
    sx, sy, sz = size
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
        (0, 1, 5, 4, side_mat),  # -Y
        (1, 2, 6, 5, side_mat),  # +X
        (2, 3, 7, 6, side_mat),  # +Y
        (3, 0, 4, 7, side_mat),  # -X
    ]
    if not omit_bottom:
        quads.append((0, 3, 2, 1, side_mat))  # bottom (-Z)
    if not omit_top:
        quads.append((4, 5, 6, 7, top_mat))  # top (+Z)
    faces = []
    for a, b, c, d, m in quads:
        faces.append({"v": [a, b, c], "m": m})
        faces.append({"v": [a, c, d], "m": m})
    return {"materials": ["Mat_Wall", "Mat_Cap"], "verts": verts, "faces": faces}


def test_guard26_exempts_open_hollow_cap_while_blocking_real_damage():
    from tools.v3_engine.embree_cavity_guard import verify_final_vs_original_v1_guard

    before_open = _box_payload(omit_top=True, side_mat=0)
    # 1. Capping the open top solidly (even with Cap material) passes cleanly
    after_capped = _box_payload(omit_top=False, side_mat=0, top_mat=1)
    rep_cap = verify_final_vs_original_v1_guard(before_open, after_capped, guard_size=(120, 80))
    assert rep_cap["totals"]["open_cap_repaired_px"] > 0
    assert rep_cap["totals"]["holes"] == 0
    assert rep_cap["totals"]["moved_other"] == 0
    assert rep_cap["totals"]["material_changed"] == 0
    assert rep_cap["guard26_passed"] is True

    # 2. Swapping material on intact front wall still FAILS material_changed
    before_closed = _box_payload(omit_top=False, side_mat=0, top_mat=0)
    after_mat_swap = _box_payload(omit_top=False, side_mat=1, top_mat=1)
    rep_swap = verify_final_vs_original_v1_guard(before_closed, after_mat_swap, guard_size=(120, 80))
    assert rep_swap["totals"]["material_changed"] > 0
    assert rep_swap["guard26_passed"] is False

    # 3. Deleting an exterior face (both top-only receded cavity AND through-hole to sky) still FAILS
    after_receded = _box_payload(omit_top=True, side_mat=0)
    rep_rec = verify_final_vs_original_v1_guard(before_closed, after_receded, guard_size=(120, 80))
    assert rep_rec["totals"]["moved_other"] > 0
    assert rep_rec["guard26_passed"] is False

    after_hole = _box_payload(omit_top=True, omit_bottom=True, side_mat=0)
    rep_hole = verify_final_vs_original_v1_guard(before_closed, after_hole, guard_size=(120, 80))
    assert rep_hole["totals"]["holes"] > 0
    assert rep_hole["guard26_passed"] is False

    # 4. Growing outside original silhouette still FAILS grown
    after_grown = _box_payload(size=(2.6, 2.0, 2.0), omit_top=False, side_mat=0, top_mat=0)
    rep_grown = verify_final_vs_original_v1_guard(before_closed, after_grown, guard_size=(120, 80))
    assert rep_grown["totals"]["grown"] > 0
    assert rep_grown["guard26_passed"] is False
