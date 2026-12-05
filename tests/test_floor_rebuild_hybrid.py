"""Unit tests for Engine v2 per-floor specs, floating detached purge, and hybrid GLB audit."""
from __future__ import annotations

from pathlib import Path
import sys

import numpy as np
import pytest
import trimesh

_WORKTREE = Path(__file__).resolve().parents[1]
if str(_WORKTREE) not in sys.path:
    sys.path.insert(0, str(_WORKTREE))

from engine.fixes.floor_rebuild import (  # noqa: E402
    build_solidifier_config_from_spec,
    detect_floating_detached_faces,
    load_floor_spec,
)
from engine.fixes.structural_solidifier import polish_zup_obj  # noqa: E402
from engine.io.obj_reader import read_obj  # noqa: E402
from tools.run_jev_building_audit import audit_studio_glb_solidity  # noqa: E402


def test_load_floor_spec_brs_gf_and_10f() -> None:
    spec_gf = load_floor_spec("BRS", "GF")
    assert spec_gf["building"] == "BRS"
    assert spec_gf["floor_key"] == "GF"
    assert spec_gf["floor_cfg"]["floor_z"] == 39.20
    assert spec_gf["floor_cfg"]["cap_z"] == 43.20
    assert spec_gf["floor_cfg"]["clip_bbox"] == [-81.0, -47.05, 575.13, 616.0]
    assert "south_lightwell_y_605.59_608.36" in spec_gf["protected_voids"]
    assert spec_gf["floating_purge"]["enabled"] is True

    spec_10f = load_floor_spec("BRS", "10F")
    assert spec_10f["building"] == "BRS"
    assert spec_10f["floor_key"] == "10F"
    assert spec_10f["floor_cfg"]["subdir"] == "Model-Floor_11"
    assert spec_10f["floor_cfg"]["unit"] == "BRS_11th_floor_obj"
    assert spec_10f["floor_cfg"]["floor_z"] == 85.20
    assert spec_10f["floor_cfg"]["strip_z"] == 89.20
    assert "PUMP" in spec_10f["protected_voids"]

    cfg_10f = build_solidifier_config_from_spec(spec_10f)
    assert cfg_10f.purge_floating_detached is True
    assert cfg_10f.seal_floor_plinths is True


def test_detect_floating_detached_faces_purges_bar_and_cantilever_keeps_main_and_keep_box() -> None:
    main_box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [20.0, 20.0, 4.0]])
    # Detached floating 4.4m x 0.25m bar 0.5m outside main building
    floating_bar = trimesh.creation.box(bounds=[[5.0, -0.80, 1.5], [9.4, -0.55, 1.75]])
    # Thin cantilever scrap 0.04m away but jutting 1.6m out (<= 12 tris, <= 2.5 m^2)
    canti_v = np.array([[10.0, 20.04, 1.0], [10.2, 20.04, 1.0], [10.1, 21.64, 1.0]], dtype=np.float64)
    canti_f = np.array([[0, 1, 2]], dtype=np.int64)
    # Kept box in explicit keep_bboxes
    keep_bar = trimesh.creation.box(bounds=[[30.0, 30.0, 1.0], [31.0, 31.0, 2.0]])

    all_v = np.vstack([main_box.vertices, floating_bar.vertices, canti_v, keep_bar.vertices])
    o1 = len(main_box.vertices)
    o2 = o1 + len(floating_bar.vertices)
    o3 = o2 + len(canti_v)
    all_f = np.vstack([
        main_box.faces,
        floating_bar.faces + o1,
        canti_f + o2,
        keep_bar.faces + o3,
    ])

    mask_all, items_all = detect_floating_detached_faces(all_v, all_f)
    assert int(mask_all[: len(main_box.faces)].sum()) == 0
    assert int(mask_all[len(main_box.faces) : len(main_box.faces) + len(floating_bar.faces)].sum()) == len(floating_bar.faces)
    assert int(mask_all[len(main_box.faces) + len(floating_bar.faces)] ) == 1
    assert int(mask_all[-len(keep_bar.faces) :].sum()) == len(keep_bar.faces)
    assert len(items_all) == 3

    mask_keep, items_keep = detect_floating_detached_faces(
        all_v,
        all_f,
        keep_bboxes=[(29.5, 31.5, 29.5, 31.5, 0.0, 3.0)],
    )
    assert int(mask_keep[-len(keep_bar.faces) :].sum()) == 0
    assert len(items_keep) == 2


def test_polish_zup_obj_purges_floating_detached_while_keeping_podium_and_plinths(tmp_path: Path) -> None:
    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl quartz\nKd 0.9 0.9 0.8\nmap_Kd textures/minecraft_quartz_block_top.png\n"
        "newmtl green_band\nKd 0.1 0.3 0.1\nmap_Kd textures/minecraft_concrete_green_-1.png\n",
        encoding="utf-8",
    )
    room_floor = trimesh.creation.box(bounds=[[0.0, 0.0, 38.20], [10.0, 10.0, 39.20]])
    room_wall = trimesh.creation.box(bounds=[[0.0, 0.0, 39.20], [0.30, 10.0, 43.20]])
    floating_strip = trimesh.creation.box(bounds=[[2.0, -1.20, 40.50], [6.4, -0.95, 40.75]])

    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit(mesh: trimesh.Trimesh, mat_name: str) -> None:
        nonlocal v_off
        for vx, vy, vz in mesh.vertices:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"usemtl {mat_name}")
        for a, b, c in mesh.faces:
            lines.append(f"f {v_off + int(a)} {v_off + int(b)} {v_off + int(c)}")
        v_off += len(mesh.vertices)

    _emit(room_floor, "quartz")
    _emit(room_wall, "green_band")
    _emit(floating_strip, "green_band")

    src = tmp_path / "in.obj"
    dst = tmp_path / "out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    spec = load_floor_spec("BRS", "GF")
    cfg = build_solidifier_config_from_spec(spec)
    cfg.floor_z = 39.20
    cfg.strip_roof_z = None
    cfg.cap_walls_z = 43.20
    cfg.clip_bbox = None
    cfg.columns_json = None
    cfg.strip_stray_untex_teal = False
    cfg.fix_streaked_uvs = False
    cfg.purge_degenerate = False

    stats = polish_zup_obj(src, dst, cfg)
    assert stats["purged_floating_detached"] == len(floating_strip.faces)
    out_m = read_obj(str(dst))
    used_y = out_m.positions[out_m.face_v.ravel(), 1]
    assert float(used_y.min()) >= -0.05


def test_audit_studio_glb_solidity_rejects_and_passes_floating_detached(tmp_path: Path) -> None:
    floor = trimesh.creation.box(bounds=[[0.0, -1.0, -10.0], [10.0, 0.0, 0.0]])
    wall = trimesh.Trimesh(
        vertices=[[0, 0, 0], [0, 4, 0], [0, 4, -10], [0, 0, -10]],
        faces=[[0, 1, 2], [0, 2, 3]],
        process=False,
    )
    cap = trimesh.Trimesh(
        vertices=[[0, 4, 0], [2.5, 4, 0], [2.5, 4, -10], [0, 4, -10]],
        faces=[[0, 1, 2], [0, 2, 3]],
        process=False,
    )
    floating_bar = trimesh.creation.box(bounds=[[2.0, 1.5, 0.5], [6.4, 1.75, 0.75]])

    sc_bad = trimesh.Scene()
    sc_bad.add_geometry(floor, geom_name="floor")
    sc_bad.add_geometry(wall, geom_name="wall")
    sc_bad.add_geometry(cap, geom_name="cap")
    sc_bad.add_geometry(floating_bar, geom_name="floating")
    p_bad = tmp_path / "bad_floating.glb"
    sc_bad.export(str(p_bad))
    res_bad = audit_studio_glb_solidity(p_bad, floor_y=0.0, ceiling_h=4.0)
    assert res_bad["passed"] is False
    assert res_bad["floating_detached_count"] == 1

    sc_ok = trimesh.Scene()
    sc_ok.add_geometry(floor, geom_name="floor")
    sc_ok.add_geometry(wall, geom_name="wall")
    sc_ok.add_geometry(cap, geom_name="cap")
    p_ok = tmp_path / "clean.glb"
    sc_ok.export(str(p_ok))
    res_ok = audit_studio_glb_solidity(p_ok, floor_y=0.0, ceiling_h=4.0)
    assert res_ok["passed"] is True
    assert res_ok["floating_detached_count"] == 0


def test_mid_height_wall_connected_column_detected_capped_and_sealed_leaving_stairs_open(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl conc\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-119.png\n"
        "newmtl stair_mat\nKd 0.8 0.7 0.5\nmap_Kd textures/minecraft_quartz_block_top.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quads(quads: list[tuple[tuple[float, float, float], ...]], mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for q in quads:
            for vx, vy, vz in q:
                lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
            lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
            lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
            v_off += 4

    def _emit_mesh(mesh: trimesh.Trimesh, mat_name: str) -> None:
        nonlocal v_off
        for vx, vy, vz in mesh.vertices:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"usemtl {mat_name}")
        for a, b, c in mesh.faces:
            lines.append(f"f {v_off + int(a)} {v_off + int(b)} {v_off + int(c)}")
        v_off += len(mesh.vertices)

    # Bottom slab at z=9.0 (downward normal -Z) + perimeter skirt [0..12] x [0..12] EXCEPT open stairwell shaft [8.0..10.5, 4.0..7.0]
    _emit_mesh(trimesh.creation.box(bounds=[[0.0, 0.0, 9.0], [12.0, 0.2, 10.0]]), "conc")
    _emit_quads(
        [
            ((0.0, 0.0, 9.0), (0.0, 4.0, 9.0), (12.0, 4.0, 9.0), (12.0, 0.0, 9.0)),
            ((0.0, 7.0, 9.0), (0.0, 12.0, 9.0), (12.0, 12.0, 9.0), (12.0, 7.0, 9.0)),
            ((0.0, 4.0, 9.0), (0.0, 7.0, 9.0), (8.0, 7.0, 9.0), (8.0, 4.0, 9.0)),
            ((10.5, 4.0, 9.0), (10.5, 7.0, 9.0), (12.0, 7.0, 9.0), (12.0, 4.0, 9.0)),
        ],
        "conc",
    )

    # Walkable floor strips at z=10.0 (+Z) leaving cutouts:
    # - Cutout 1 (wall-connected mid-height core, 2.4m x 2.2m = 5.28 m^2 > 4.6 m^2 morph threshold):
    #   x in [3.0, 5.4], y in [4.0, 6.2]
    # - Cutout 2 (6-step stairwell): x in [8.0, 10.5], y in [4.0, 7.0]
    floor_rects = [
        (0.0, 0.0, 12.0, 4.0),
        (0.0, 7.0, 12.0, 12.0),
        (0.0, 4.0, 3.0, 7.0),
        (3.0, 6.2, 5.4, 7.0),
        (5.4, 4.0, 8.0, 7.0),
        (10.5, 4.0, 12.0, 7.0),
    ]
    _emit_quads(
        [((x0, y0, 10.0), (x1, y0, 10.0), (x1, y1, 10.0), (x0, y1, 10.0)) for x0, y0, x1, y1 in floor_rects],
        "conc",
    )

    # Solid reference wall with top cap at z=14.0 (area = 6.0 m^2 >= 5.0 m^2 audit threshold)
    _emit_mesh(trimesh.creation.box(bounds=[[0.0, 0.0, 10.0], [0.5, 12.0, 14.0]]), "conc")

    # Wall-connected core [3.0, 5.4] x [4.0, 6.2] split at z=10.0 & z=11.0 so vertices weld cleanly
    for z_lo, z_hi in ((9.0, 10.0), (10.0, 11.0), (11.0, 14.0)):
        for cw_b in (
            [[2.95, 4.0, z_lo], [3.05, 6.2, z_hi]],
            [[5.35, 4.0, z_lo], [5.45, 6.2, z_hi]],
            [[3.0, 3.95, z_lo], [5.4, 4.05, z_hi]],
            [[3.0, 6.15, z_lo], [5.4, 6.25, z_hi]],
            [[1.5, 4.0, z_lo], [3.0, 4.4, z_hi]],
            [[5.4, 5.8, z_lo], [6.8, 6.2, z_hi]],
        ):
            _emit_mesh(trimesh.creation.box(bounds=cw_b), "conc")
    _emit_quads([((3.05, 4.05, 11.0), (5.35, 4.05, 11.0), (5.35, 6.15, 11.0), (3.05, 6.15, 11.0))], "conc")

    # 6-step stairwell in Cutout 2 [8.0, 10.5] x [4.0, 7.0] with vertical risers starting at z=10.0
    prev_z = 10.0
    for step_i in range(6):
        y0 = 4.0 + step_i * 0.5
        y1 = y0 + 0.5
        z_s = 10.2 + step_i * 0.4
        _emit_quads([((8.0, y0, prev_z), (10.5, y0, prev_z), (10.5, y0, z_s), (8.0, y0, z_s))], "stair_mat")
        _emit_quads([((8.0, y0, z_s), (10.5, y0, z_s), (10.5, y1, z_s), (8.0, y1, z_s))], "stair_mat")
        prev_z = z_s
    _emit_quads([((8.0, 4.0, 10.0), (10.5, 4.0, 10.0), (10.5, 7.0, 12.2), (8.0, 7.0, 12.2))], "stair_mat")

    src_obj = tmp_path / "mid_col_raw.obj"
    dst_obj = tmp_path / "mid_col_fixed.obj"
    src_obj.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _obj_to_studio_glb(obj_path: Path, glb_path: Path) -> None:
        rm = read_obj(str(obj_path))
        yup_v = np.column_stack([rm.positions[:, 0], rm.positions[:, 2], -rm.positions[:, 1]])
        gm = trimesh.Trimesh(vertices=yup_v, faces=rm.face_v, process=False)
        sc = trimesh.Scene()
        sc.add_geometry(gm, geom_name="mesh")
        sc.export(str(glb_path))

    bad_glb = tmp_path / "bad.glb"
    _obj_to_studio_glb(src_obj, bad_glb)
    res_bad = audit_studio_glb_solidity(bad_glb, floor_y=10.0, ceiling_h=4.0)
    assert res_bad["passed"] is False
    assert res_bad["thick_unsealed_solid_m2"] >= 1.0

    cfg = SolidifierConfig(
        floor_z=10.0,
        strip_roof_z=None,
        cap_walls_z=14.0,
        strip_stray_untex_teal=False,
        fix_streaked_uvs=False,
        purge_degenerate=False,
        fix_coplanar=False,
    )
    stats = polish_zup_obj(src_obj, dst_obj, cfg)
    assert stats["enclosed_mid_columns_capped"] >= 1
    assert stats["sealed_floor_plinth_tris"] >= 1

    good_glb = tmp_path / "good.glb"
    _obj_to_studio_glb(dst_obj, good_glb)
    res_good = audit_studio_glb_solidity(good_glb, floor_y=10.0, ceiling_h=4.0)
    assert res_good["thick_unsealed_solid_m2"] == 0.0
    assert res_good["passed"] is True

    # Ensure stairwell cutout [8.0..10.5, 4.0..7.0] stayed unsealed at z=10.0
    fixed_m = read_obj(str(dst_obj))
    ft = fixed_m.positions[fixed_m.face_v]
    cx = ft[:, :, 0].mean(axis=1)
    cy = ft[:, :, 1].mean(axis=1)
    cz = ft[:, :, 2].mean(axis=1)
    stair_floor_hits = (
        (np.abs(cz - 10.0) < 0.05)
        & (cx > 8.1)
        & (cx < 10.4)
        & (cy > 4.1)
        & (cy < 6.9)
    )
    assert int(stair_floor_hits.sum()) == 0


def test_stair_stringer_gets_solid_matching_material_cap_leaving_treads_open(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl green_str\nKd 0.1 0.3 0.15\nmap_Kd textures/minecraft_concrete_white_-119.png\n"
        "newmtl quartz_tread\nKd 0.8 0.75 0.65\nmap_Kd textures/minecraft_quartz_block_top.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0, p1, p2, p3, mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for vx, vy, vz in (p0, p1, p2, p3):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    # Floor slab at z=10.0 around stairwell [3.95..7.0, 2.0..7.0]
    for x0, y0, x1, y1 in (
        (0.0, 0.0, 12.0, 2.0),
        (0.0, 7.0, 12.0, 12.0),
        (0.0, 2.0, 3.99, 7.0),
        (7.0, 2.0, 12.0, 7.0),
    ):
        _emit_quad((x0, y0, 10.0), (x1, y0, 10.0), (x1, y1, 10.0), (x0, y1, 10.0), "concrete_w")

    # 5 quartz stair treads [4.25..6.8, 2.5..6.5] rising z=10.4..13.6
    for i in range(5):
        y0 = 2.5 + i * 0.8
        y1 = y0 + 0.8
        z_t = 10.4 + i * 0.8
        _emit_quad((4.25, y0, z_t), (6.8, y0, z_t), (6.8, y1, z_t), (4.25, y1, z_t), "quartz_tread")

    # Hollow 0.21m thick dark-green stair stringer walls at x=[3.99..4.20], y=[2.0..7.0], z=[10.0..14.0], NO top cap
    _emit_quad((3.99, 2.0, 10.0), (3.99, 7.0, 10.0), (3.99, 7.0, 14.0), (3.99, 2.0, 14.0), "green_str")
    _emit_quad((4.20, 7.0, 10.0), (4.20, 2.0, 10.0), (4.20, 2.0, 14.0), (4.20, 7.0, 14.0), "green_str")
    _emit_quad((3.99, 2.0, 10.0), (4.20, 2.0, 10.0), (4.20, 2.0, 14.0), (3.99, 2.0, 14.0), "green_str")
    _emit_quad((4.20, 7.0, 10.0), (3.99, 7.0, 10.0), (3.99, 7.0, 14.0), (4.20, 7.0, 14.0), "green_str")

    src = tmp_path / "stair_str_in.obj"
    dst = tmp_path / "stair_str_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    stats = polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )
    assert stats["synthesized_stair_stringer_caps"] >= 1
    out_txt = dst.read_text(encoding="utf-8")
    assert "g stair_stringer_caps" in out_txt
    cur_grp, cur_mtl, cap_mtls = "", "", set()
    for ln in out_txt.splitlines():
        if ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split(None, 1)[1].strip()
        elif ln.startswith("f ") and cur_grp == "g stair_stringer_caps":
            cap_mtls.add(cur_mtl)
    assert cap_mtls == {"green_str"}

    m_out = read_obj(str(dst))
    ft = m_out.positions[m_out.face_v]
    cx, cy, cz = ft[:, :, 0].mean(axis=1), ft[:, :, 1].mean(axis=1), ft[:, :, 2].mean(axis=1)
    # Treads [4.3..6.7, 2.6..6.4] must have 0 cap/plinth faces
    assert int(((np.abs(cz - 14.0) < 0.05) & (cx > 4.3) & (cx < 6.7) & (cy > 2.6) & (cy < 6.4)).sum()) == 0
    assert int(((np.abs(cz - 10.0) < 0.05) & (cx > 4.3) & (cx < 6.7) & (cy > 2.6) & (cy < 6.4)).sum()) == 0


def test_exterior_window_wall_plinth_sealed_over_05m_pe_slab(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text("newmtl conc\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n", encoding="utf-8")
    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quads(quads, mat_name="conc"):
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for q in quads:
            for vx, vy, vz in q:
                lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
            lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
            lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
            v_off += 4

    def _emit_box(bmin, bmax):
        nonlocal v_off
        mesh = trimesh.creation.box(bounds=[bmin, bmax])
        for vx, vy, vz in mesh.vertices:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append("usemtl conc")
        for a, b, c in mesh.faces:
            lines.append(f"f {v_off + int(a)} {v_off + int(b)} {v_off + int(c)}")
        v_off += len(mesh.vertices)

    # 0.50m PE-style bottom slab (z=39.50 -> floor_z=40.00); walkable floor leaves [0.0..0.40, 0.0..10.0] unfloored!
    _emit_quads([((0.0, 0.0, 39.50), (0.0, 10.0, 39.50), (10.0, 10.0, 39.50), (10.0, 0.0, 39.50))])
    _emit_box([0.40, 0.0, 39.50], [10.0, 10.0, 40.00])
    # 0.40m exterior window wall: full base z=39.50..41.00 across y=[0..10], window cutout y=[2..8] above 41.00, solid piers at ends
    _emit_box([0.0, 0.0, 39.50], [0.40, 2.0, 44.00])
    _emit_box([0.0, 8.0, 39.50], [0.40, 10.0, 44.00])
    _emit_quads([
        ((0.0, 2.0, 39.50), (0.0, 8.0, 39.50), (0.0, 8.0, 41.00), (0.0, 2.0, 41.00)),
        ((0.40, 8.0, 39.50), (0.40, 2.0, 39.50), (0.40, 2.0, 41.00), (0.40, 8.0, 41.00)),
        ((0.0, 2.0, 41.00), (0.40, 2.0, 41.00), (0.40, 8.0, 41.00), (0.0, 8.0, 41.00)),
    ])
    # Extra solid pier for >= 5.0 m^2 top_cap_area
    _emit_box([0.40, 0.0, 40.00], [3.0, 2.5, 44.00])

    src = tmp_path / "pe_win_in.obj"
    dst = tmp_path / "pe_win_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _to_glb(obj_p: Path, glb_p: Path) -> None:
        rm = read_obj(str(obj_p))
        gm = trimesh.Trimesh(vertices=np.column_stack([rm.positions[:, 0], rm.positions[:, 2], -rm.positions[:, 1]]), faces=rm.face_v, process=False)
        sc = trimesh.Scene()
        sc.add_geometry(gm, geom_name="mesh")
        sc.export(str(glb_p))

    bad_glb = tmp_path / "bad_pe.glb"
    _to_glb(src, bad_glb)
    res_bad = audit_studio_glb_solidity(bad_glb, floor_y=40.0, ceiling_h=4.0)
    assert res_bad["wall_trench_unsealed_m2"] >= 1.5
    assert res_bad["passed"] is False

    stats = polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=40.0,
            cap_walls_z=44.0,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )
    assert stats["sealed_floor_plinth_tris"] >= 1

    good_glb = tmp_path / "good_pe.glb"
    _to_glb(dst, good_glb)
    res_good = audit_studio_glb_solidity(good_glb, floor_y=40.0, ceiling_h=4.0)
    assert res_good["wall_trench_unsealed_m2"] == 0.0
    assert res_good["passed"] is True


def test_fix_coplanar_preserves_adjacent_diagonal_quad_triangles(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl white_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl green_dado\nKd 0.1 0.3 0.15\nmap_Kd textures/minecraft_concrete_white_-119.png\n",
        encoding="utf-8",
    )
    # Single vertical wall quad split into 2 diagonal triangles sharing ONLY diagonal edge (same plane, inverted/diff mtls)
    src = tmp_path / "diag_in.obj"
    dst = tmp_path / "diag_out.obj"
    src.write_text(
        "mtllib m.mtl\n"
        "v 0.0 0.0 0.0\nv 4.0 0.0 0.0\nv 4.0 0.0 3.0\nv 0.0 0.0 3.0\n"
        "usemtl white_w\nf 1 2 3\n"
        "usemtl green_dado\nf 1 4 3\n",
        encoding="utf-8",
    )
    stats = polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            strip_stray_untex_teal=False,
            seal_floor_plinths=False,
            solidify_ground_walls=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=True,
        ),
    )
    assert stats.get("separated_coplanar_tris", 0) == 0
    m_diag = read_obj(str(dst))
    assert float(np.abs(m_diag.positions[m_diag.face_v.ravel(), 1]).max()) == 0.0


def test_polish_preserves_cap_z_quartz_landing_adjacent_to_stair_stringer(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl green_str\nKd 0.1 0.3 0.15\nmap_Kd textures/minecraft_concrete_white_-119.png\n"
        "newmtl quartz_tread\nKd 0.8 0.75 0.65\nmap_Kd textures/minecraft_quartz_block_top.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0, p1, p2, p3, mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for vx, vy, vz in (p0, p1, p2, p3):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    # Floor slab around stairwell [4.0..7.0, 2.0..7.0]
    for x0, y0, x1, y1 in (
        (0.0, 0.0, 12.0, 2.0),
        (0.0, 9.0, 12.0, 12.0),
        (0.0, 2.0, 4.0, 9.0),
        (7.0, 2.0, 12.0, 9.0),
    ):
        _emit_quad((x0, y0, 10.0), (x1, y0, 10.0), (x1, y1, 10.0), (x0, y1, 10.0), "concrete_w")

    # 5 quartz stair treads rising to landing at y=[6.5..9.0], z=14.0
    for i in range(5):
        y0 = 2.5 + i * 0.8
        y1 = y0 + 0.8
        z_t = 10.4 + i * 0.72
        _emit_quad((4.25, y0, z_t), (6.8, y0, z_t), (6.8, y1, z_t), (4.25, y1, z_t), "quartz_tread")

    # Upper quartz landing at cap_z=14.0 sharing exact edge x=4.21 with green stringer
    _emit_quad((4.21, 6.5, 14.0), (6.8, 6.5, 14.0), (6.8, 9.0, 14.0), (4.21, 9.0, 14.0), "quartz_tread")

    # Hollow 0.21m dark-green stair stringer walls at x=[4.00..4.21], y=[2.0..9.0], z=[10.0..14.0]
    _emit_quad((4.00, 2.0, 10.0), (4.00, 9.0, 10.0), (4.00, 9.0, 14.0), (4.00, 2.0, 14.0), "green_str")
    _emit_quad((4.21, 9.0, 10.0), (4.21, 2.0, 10.0), (4.21, 2.0, 14.0), (4.21, 9.0, 14.0), "green_str")
    _emit_quad((4.00, 2.0, 10.0), (4.21, 2.0, 10.0), (4.21, 2.0, 14.0), (4.00, 2.0, 14.0), "green_str")
    _emit_quad((4.21, 9.0, 10.0), (4.00, 9.0, 10.0), (4.00, 9.0, 14.0), (4.21, 9.0, 14.0), "green_str")

    src = tmp_path / "landing_str_in.obj"
    dst = tmp_path / "landing_str_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    out_txt = dst.read_text(encoding="utf-8")
    v_out: list[tuple[float, float, float]] = []
    cur_grp, cur_mtl = "", ""
    quartz_cap_area = 0.0
    white_end_tip_area = 0.0
    for ln in out_txt.splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split(None, 1)[1].strip()
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:]]
            pts = np.asarray([v_out[idx[0]], v_out[idx[1]], v_out[idx[2]]], dtype=float)
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            area = 0.5 * float(np.linalg.norm(cr))
            mz = float(pts[:, 2].mean())
            if abs(mz - 14.0) <= 0.05 and cr[2] > 0:
                if cur_mtl == "quartz_tread":
                    quartz_cap_area += area
                elif cur_mtl == "concrete_w" and cur_grp in ("g wall_top_caps", "g stair_stringer_caps"):
                    cx, cy = float(pts[:, 0].mean()), float(pts[:, 1].mean())
                    if 3.98 <= cx <= 4.23 and 2.0 <= cy <= 9.0:
                        white_end_tip_area += area

    expected_landing_area = (6.8 - 4.21) * (9.0 - 6.5)
    assert quartz_cap_area == pytest.approx(expected_landing_area, abs=0.01)
    assert white_end_tip_area == pytest.approx(0.0, abs=1e-4)


def test_polish_does_not_project_upper_stair_landing_to_floor_plinths(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl quartz_tread\nKd 0.8 0.75 0.65\nmap_Kd textures/minecraft_quartz_block_top.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0, p1, p2, p3, mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for vx, vy, vz in (p0, p1, p2, p3):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    def _emit_box(bmin, bmax, mat_name: str = "concrete_w") -> None:
        nonlocal v_off
        mesh = trimesh.creation.box(bounds=[bmin, bmax])
        for vx, vy, vz in mesh.vertices:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"usemtl {mat_name}")
        for a, b, c in mesh.faces:
            lines.append(f"f {v_off + int(a)} {v_off + int(b)} {v_off + int(c)}")
        v_off += len(mesh.vertices)

    # Bottom slab at z=9.0 across [0..14, 0..12] EXCEPT open stairwell shaft [7.0..10.5, 2.0..9.0]
    for x0, y0, x1, y1 in (
        (0.0, 0.0, 14.0, 2.0),
        (0.0, 9.0, 14.0, 12.0),
        (0.0, 2.0, 7.0, 9.0),
        (10.5, 2.0, 14.0, 9.0),
    ):
        _emit_quad((x0, y0, 9.0), (x0, y1, 9.0), (x1, y1, 9.0), (x1, y0, 9.0), "concrete_w")
    # Walkable floor at z=10.0 leaving cutouts for podium [0.2..1.8, 2.5..5.0], column [2.0..3.2, 2.0..3.2], AND stairwell [7.0..10.5, 2.0..9.0]
    for x0, y0, x1, y1 in (
        (0.0, 0.0, 14.0, 2.0),
        (0.0, 9.0, 14.0, 12.0),
        (0.0, 2.0, 0.2, 9.0),
        (0.2, 2.0, 1.8, 2.5),
        (0.2, 5.0, 2.0, 9.0),
        (1.8, 2.0, 2.0, 5.0),
        (3.2, 2.0, 7.0, 9.0),
        (2.0, 3.2, 3.2, 9.0),
        (10.5, 2.0, 14.0, 9.0),
    ):
        _emit_quad((x0, y0, 10.0), (x1, y0, 10.0), (x1, y1, 10.0), (x0, y1, 10.0), "concrete_w")

    # Real freestanding solid column at [2.0..3.2, 2.0..3.2], z=9.0..14.0
    _emit_box([2.0, 2.0, 9.0], [3.2, 3.2, 14.0], "concrete_w")

    # Non-stair quartz_block_top podium [0.2..1.8, 2.5..5.0] spanning bottom z=9.0 to z=14.0 outside stairwells
    _emit_box([0.2, 2.5, 9.0], [1.8, 5.0, 14.0], "quartz_tread")

    # Stair flight [7.2..10.3, 2.5..6.5], connected risers + 0.88-pitch sloped soffit + upper quartz landing [7.2..10.3, 6.5..8.8] at cap_z=14.0
    prev_z = 10.0
    for i in range(5):
        y0 = 2.5 + i * 0.8
        y1 = y0 + 0.8
        z_t = 10.4 + i * 0.72
        _emit_quad((7.2, y0, prev_z), (10.3, y0, prev_z), (10.3, y0, z_t), (7.2, y0, z_t), "quartz_tread")
        _emit_quad((7.2, y0, z_t), (10.3, y0, z_t), (10.3, y1, z_t), (7.2, y1, z_t), "quartz_tread")
        prev_z = z_t
    # Top riser from 13.28 to 14.0 + anchor stair soffit to floor/landing + upper quartz landing
    _emit_quad((7.2, 6.5, prev_z), (10.3, 6.5, prev_z), (10.3, 6.5, 14.0), (7.2, 6.5, 14.0), "quartz_tread")
    _emit_quad((7.2, 8.8, 14.0), (10.3, 8.8, 14.0), (10.3, 2.5, 10.0), (7.2, 2.5, 10.0), "concrete_w")
    _emit_quad((7.2, 6.5, 14.0), (10.3, 6.5, 14.0), (10.3, 8.8, 14.0), (7.2, 8.8, 14.0), "quartz_tread")
    # Anchor floor quad vertices at (7.2, 2.5, 10.0) and (10.3, 2.5, 10.0) into main floor strip [3.2..10.5, 0..2.5] -> add step to y=2.0..2.5
    _emit_quad((7.0, 2.0, 10.0), (10.5, 2.0, 10.0), (10.3, 2.5, 10.0), (7.2, 2.5, 10.0), "concrete_w")

    src = tmp_path / "plinth_stair_in.obj"
    dst = tmp_path / "plinth_stair_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    out_txt = dst.read_text(encoding="utf-8")
    v_out: list[tuple[float, float, float]] = []
    cur_grp = ""
    col_plinth_area = 0.0
    podium_plinth_area = 0.0
    stair_plinth_area = 0.0
    for ln in out_txt.splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f ") and cur_grp == "g column_floor_plinths":
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:]]
            pts = np.asarray([v_out[idx[0]], v_out[idx[1]], v_out[idx[2]]], dtype=float)
            area = 0.5 * float(np.linalg.norm(np.cross(pts[1] - pts[0], pts[2] - pts[0])))
            cx, cy = float(pts[:, 0].mean()), float(pts[:, 1].mean())
            if 2.0 <= cx <= 3.2 and 2.0 <= cy <= 3.2:
                col_plinth_area += area
            elif 0.2 <= cx <= 1.8 and 2.5 <= cy <= 5.0:
                podium_plinth_area += area
            elif 7.1 <= cx <= 10.4 and 2.1 <= cy <= 8.9:
                stair_plinth_area += area

    assert col_plinth_area == pytest.approx(1.44, abs=0.05)
    assert podium_plinth_area > 0.0
    assert stair_plinth_area == pytest.approx(0.0, abs=1e-4)

    rm_out = read_obj(str(dst))
    gm_out = trimesh.Trimesh(
        vertices=np.column_stack([rm_out.positions[:, 0], rm_out.positions[:, 2], -rm_out.positions[:, 1]]),
        faces=rm_out.face_v,
        process=False,
    )
    sc_out = trimesh.Scene()
    sc_out.add_geometry(gm_out, geom_name="mesh")
    glb_out = tmp_path / "plinth_stair_out.glb"
    sc_out.export(str(glb_out))
    res_audit = audit_studio_glb_solidity(glb_out, floor_y=10.0, ceiling_h=4.0)
    assert res_audit["thick_unsealed_solid_m2"] == 0.0
    assert res_audit["wall_trench_unsealed_m2"] == 0.0
    assert res_audit["passed"] is True


def test_polish_seals_rising_stair_foundation_pit_leaves_descending_stairs_open(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl quartz_tread\nKd 0.8 0.75 0.65\nmap_Kd textures/minecraft_quartz_block_top.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0, p1, p2, p3, mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for vx, vy, vz in (p0, p1, p2, p3):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    # Floor slab at z=10.0 around Bay A (rising-only over solid z=9.0 bottom [2.0..6.0, 2.0..7.0])
    # and Bay B (descending stair bay [7.5..10.5, 2.0..7.0])
    for x0, y0, x1, y1 in (
        (0.0, 0.0, 12.5, 2.0),
        (0.0, 7.0, 12.5, 10.0),
        (0.0, 2.0, 2.0, 7.0),
        (6.0, 2.0, 7.5, 7.0),
        (10.5, 2.0, 12.5, 7.0),
    ):
        _emit_quad((x0, y0, 10.0), (x1, y0, 10.0), (x1, y1, 10.0), (x0, y1, 10.0), "concrete_w")

    # Solid bottom slab at z=9.0 beneath Bay A (and surrounding floor), NO bottom slab under open part of Bay B
    _emit_quad((0.0, 0.0, 9.0), (0.0, 10.0, 9.0), (7.5, 10.0, 9.0), (7.5, 0.0, 9.0), "concrete_w")

    # 0.2m-thick hollow enclosure walls along Bay A (x=1.8..2.0, 6.0..6.2) and Bay B (x=7.3..7.5, 10.5..10.7), z=[9.0..14.0]
    for wx0, wx1 in ((1.8, 2.0), (6.0, 6.2), (7.3, 7.5), (10.5, 10.7)):
        _emit_quad((wx0, 2.0, 9.0), (wx0, 7.0, 9.0), (wx0, 7.0, 14.0), (wx0, 2.0, 14.0), "concrete_w")
        _emit_quad((wx1, 7.0, 9.0), (wx1, 2.0, 9.0), (wx1, 2.0, 14.0), (wx1, 7.0, 14.0), "concrete_w")
        _emit_quad((wx0, 2.0, 9.0), (wx1, 2.0, 9.0), (wx1, 2.0, 14.0), (wx0, 2.0, 14.0), "concrete_w")
        _emit_quad((wx1, 7.0, 9.0), (wx0, 7.0, 9.0), (wx0, 7.0, 14.0), (wx1, 7.0, 14.0), "concrete_w")

    # Bay A: rising quartz steps z=10.4..13.5, zero descending treads
    for i in range(5):
        y0 = 2.5 + i * 0.8
        y1 = y0 + 0.8
        z_t = 10.4 + i * 0.72
        _emit_quad((2.2, y0, z_t), (5.8, y0, z_t), (5.8, y1, z_t), (2.2, y1, z_t), "quartz_tread")

    # Bay B: descending treads below z=10.0 at z=9.5 and z=9.2 (even if partial z=9.0 bottom slab nearby)
    _emit_quad((7.6, 5.5, 9.0), (7.6, 7.0, 9.0), (10.4, 7.0, 9.0), (10.4, 5.5, 9.0), "concrete_w")
    _emit_quad((7.6, 3.0, 9.5), (10.4, 3.0, 9.5), (10.4, 4.2, 9.5), (7.6, 4.2, 9.5), "quartz_tread")
    _emit_quad((7.6, 4.2, 9.2), (10.4, 4.2, 9.2), (10.4, 5.4, 9.2), (7.6, 5.4, 9.2), "quartz_tread")

    src = tmp_path / "pit_stair_in.obj"
    dst = tmp_path / "pit_stair_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    stats = polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    assert stats.get("sealed_under_stair_pit_tris", 0) > 0
    v_out: list[tuple[float, float, float]] = []
    cur_grp = ""
    bay_a_plinth_area = 0.0
    bay_b_plinth_area = 0.0
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f ") and cur_grp == "g column_floor_plinths":
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:]]
            pts = np.asarray([v_out[idx[0]], v_out[idx[1]], v_out[idx[2]]], dtype=float)
            area = 0.5 * float(np.linalg.norm(np.cross(pts[1] - pts[0], pts[2] - pts[0])))
            cx, cy = float(pts[:, 0].mean()), float(pts[:, 1].mean())
            if 2.0 <= cx <= 6.0 and 2.0 <= cy <= 7.0:
                bay_a_plinth_area += area
            elif 7.5 <= cx <= 10.5 and 2.0 <= cy <= 7.0:
                bay_b_plinth_area += area

    assert bay_a_plinth_area >= 16.0
    assert bay_b_plinth_area == pytest.approx(0.0, abs=1e-4)


def test_polish_no_floating_collar_on_exterior_column_or_metal_stairs(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl iron_stair\nKd 0.2 0.25 0.22\nmap_Kd textures/minecraft_iron_block_-15571947.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0, p1, p2, p3, mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for vx, vy, vz in (p0, p1, p2, p3):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    def _emit_box(bmin, bmax, mat_name: str = "concrete_w") -> None:
        nonlocal v_off
        mesh = trimesh.creation.box(bounds=[bmin, bmax])
        for vx, vy, vz in mesh.vertices:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"usemtl {mat_name}")
        for a, b, c in mesh.faces:
            lines.append(f"f {v_off + int(a)} {v_off + int(b)} {v_off + int(c)}")
        v_off += len(mesh.vertices)

    # Interior floor slab [0..8, 0..10] at z=10.0 leaving cutout for interior column [2.0..3.0, 2.0..3.0]
    for x0, y0, x1, y1 in (
        (0.0, 0.0, 8.0, 2.0),
        (0.0, 3.0, 8.0, 10.0),
        (0.0, 2.0, 2.0, 3.0),
        (3.0, 2.0, 8.0, 3.0),
    ):
        _emit_quad((x0, y0, 10.0), (x1, y0, 10.0), (x1, y1, 10.0), (x0, y1, 10.0), "concrete_w")
    # Solid interior bottom slab at z=9.0 ONLY under interior [0..8, 0..10]
    _emit_quad((0.0, 0.0, 9.0), (0.0, 10.0, 9.0), (8.0, 10.0, 9.0), (8.0, 0.0, 9.0), "concrete_w")
    # Interior column [2.0..3.0, 2.0..3.0] -> MUST still be sealed
    _emit_box([2.0, 2.0, 9.0], [3.0, 3.0, 14.0], "concrete_w")

    # Freestanding exterior column at [10.0..10.6, 2.0..2.6] (>2m outside floor) with -0.5m bottom cap -> MUST get 0 plinth
    _emit_box([10.0, 2.0, 9.5], [10.6, 2.6, 14.0], "concrete_w")

    # Exterior steel staircase (iron_stair, NO "quartz"/"stair" token!) from x=[8.5..11.5], y=[4.5..7.5], z=9.4..13.8
    for i in range(6):
        y0 = 4.5 + i * 0.5
        _emit_box([8.8, y0, 9.4 + i * 0.7 - 0.15], [11.2, y0 + 0.5, 9.4 + i * 0.7], "iron_stair")
    # Exterior guardrail walls on both sides of metal stairs
    _emit_box([8.6, 4.5, 9.4], [8.8, 7.5, 14.0], "concrete_w")
    _emit_box([11.2, 4.5, 9.4], [11.4, 7.5, 14.0], "concrete_w")

    src = tmp_path / "ext_col_metal_stair_in.obj"
    dst = tmp_path / "ext_col_metal_stair_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    v_out: list[tuple[float, float, float]] = []
    cur_grp = ""
    int_col_area = 0.0
    ext_area = 0.0
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f ") and cur_grp == "g column_floor_plinths":
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:]]
            pts = np.asarray([v_out[idx[0]], v_out[idx[1]], v_out[idx[2]]], dtype=float)
            area = 0.5 * float(np.linalg.norm(np.cross(pts[1] - pts[0], pts[2] - pts[0])))
            cx = float(pts[:, 0].mean())
            if 2.0 <= cx <= 3.0:
                int_col_area += area
            elif cx >= 8.2:
                ext_area += area

    assert int_col_area == pytest.approx(1.0, abs=0.05)
    assert ext_area == pytest.approx(0.0, abs=1e-4)


def test_polish_merges_white_stair_stringer_cap_with_zero_seam(tmp_path: Path) -> None:
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl quartz_tread\nKd 0.8 0.75 0.65\nmap_Kd textures/minecraft_quartz_block_top.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0, p1, p2, p3, mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for vx, vy, vz in (p0, p1, p2, p3):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    # Floor slab around stairwell [4.0..7.0, 2.0..7.0]
    for x0, y0, x1, y1 in (
        (0.0, 0.0, 10.0, 2.0),
        (0.0, 7.0, 10.0, 10.0),
        (0.0, 2.0, 4.0, 7.0),
        (7.0, 2.0, 10.0, 7.0),
    ):
        _emit_quad((x0, y0, 10.0), (x1, y0, 10.0), (x1, y1, 10.0), (x0, y1, 10.0), "concrete_w")

    # 5 quartz treads inside [4.25..6.8, 2.5..6.5]
    for i in range(5):
        y0 = 2.5 + i * 0.8
        _emit_quad((4.25, y0, 10.4 + i * 0.72), (6.8, y0, 10.4 + i * 0.72), (6.8, y0 + 0.8, 10.4 + i * 0.72), (4.25, y0 + 0.8, 10.4 + i * 0.72), "quartz_tread")

    # White concrete stair wall [3.60..4.25, 2.0..7.0] adjoining wider wall core [3.00..3.60, 2.0..7.0]
    for x0, x1 in ((3.60, 4.25), (3.00, 3.60)):
        _emit_quad((x0, 2.0, 10.0), (x0, 7.0, 10.0), (x0, 7.0, 14.0), (x0, 2.0, 14.0), "concrete_w")
        _emit_quad((x1, 7.0, 10.0), (x1, 2.0, 10.0), (x1, 2.0, 14.0), (x1, 7.0, 14.0), "concrete_w")
        _emit_quad((x0, 2.0, 10.0), (x1, 2.0, 10.0), (x1, 2.0, 14.0), (x0, 2.0, 14.0), "concrete_w")
        _emit_quad((x1, 7.0, 10.0), (x0, 7.0, 10.0), (x0, 7.0, 14.0), (x1, 7.0, 14.0), "concrete_w")

    src = tmp_path / "white_str_in.obj"
    dst = tmp_path / "white_str_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    v_out: list[tuple[float, float, float]] = []
    cap_polys: list[Polygon] = []
    str_cap_area = 0.0
    cur_grp = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f ") and cur_grp in ("g wall_top_caps", "g stair_stringer_caps"):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:]]
            pts = np.asarray([v_out[idx[0]], v_out[idx[1]], v_out[idx[2]]], dtype=float)
            if cur_grp == "g stair_stringer_caps":
                str_cap_area += 0.5 * float(np.linalg.norm(np.cross(pts[1] - pts[0], pts[2] - pts[0])))
            else:
                p2 = Polygon([(p[0], p[1]) for p in pts])
                if p2.is_valid and p2.area > 1e-6:
                    cap_polys.append(p2)

    u_cap = unary_union(cap_polys).buffer(0)
    closed = u_cap.buffer(0.03, join_style=2).buffer(-0.03, join_style=2).buffer(0)
    seam_gap = closed.difference(u_cap).area
    assert str_cap_area == pytest.approx(0.0, abs=1e-4)
    assert u_cap.area == pytest.approx((4.25 - 3.00) * (7.0 - 2.0), abs=0.05)
    assert seam_gap == pytest.approx(0.0, abs=1e-3)


def test_polish_heals_anisotropic_streaked_wall_uvs(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n",
        encoding="utf-8",
    )
    # 4m x 3m vertical wall with aniso = 25:1 (u in [0, 0.2], v in [0, 15.0]) so area_uv/area3d = 0.25 >= 0.05
    # yet visually Venetian-blind streaked unless Jacobian detector triggers box-planar heal.
    src = tmp_path / "aniso_in.obj"
    dst = tmp_path / "aniso_out.obj"
    src.write_text(
        "\n".join(
            [
                "mtllib m.mtl",
                "usemtl concrete_w",
                "v 0.0 0.0 0.0",
                "v 4.0 0.0 0.0",
                "v 4.0 0.0 3.0",
                "v 0.0 0.0 3.0",
                "vt 0.0 0.0",
                "vt 0.2 0.0",
                "vt 0.2 15.0",
                "vt 0.0 15.0",
                "f 1/1 2/2 3/3",
                "f 1/1 3/3 4/4",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    stats = polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=0.0,
            cap_walls_z=None,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            purge_floating_detached=False,
            purge_degenerate=False,
            fix_coplanar=False,
            fix_streaked_uvs=True,
        ),
    )

    assert stats.get("streaked_uvs_healed", 0) >= 2
    vs, vts = [], []
    ratios = []
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            vs.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("vt "):
            p = ln.split()
            vts.append((float(p[1]), float(p[2])))
        elif ln.startswith("f "):
            toks = ln.split()[1:4]
            idx = [int(t.split("/")[0]) - 1 for t in toks]
            tidx = [int(t.split("/")[1]) - 1 for t in toks]
            pts = np.asarray([vs[idx[0]], vs[idx[1]], vs[idx[2]]], dtype=float)
            uvs = [vts[ti] for ti in tidx]
            e0 = pts[1] - pts[0]
            e1 = pts[2] - pts[0]
            cr = np.cross(e0, e1)
            bx = e0 / np.linalg.norm(e0)
            by = np.cross(cr / np.linalg.norm(cr), bx)
            p_mat = np.array([[np.dot(e0, bx), np.dot(e1, bx)], [np.dot(e0, by), np.dot(e1, by)]])
            u_mat = np.array([[uvs[1][0] - uvs[0][0], uvs[2][0] - uvs[0][0]], [uvs[1][1] - uvs[0][1], uvs[2][1] - uvs[0][1]]])
            sv = np.linalg.svd(u_mat @ np.linalg.inv(p_mat), compute_uv=False)
            ratios.append(float(sv[0]) / max(float(sv[1]), 1e-9))

    assert len(ratios) == 2
    assert max(ratios) <= 1.05


def test_preserves_wide_cantilevered_green_bracket_cap_and_avoids_under_bleacher_strip(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl conc_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl green_br\nKd 0.1 0.3 0.1\nmap_Kd textures/texture_0030_minecraft_concrete_white_-119.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quads(quads: list[tuple[tuple[float, float, float], ...]], mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for q in quads:
            for vx, vy, vz in q:
                lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
            lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
            lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
            v_off += 4

    def _emit_mesh(mesh: trimesh.Trimesh, mat_name: str) -> None:
        nonlocal v_off
        for vx, vy, vz in mesh.vertices:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"usemtl {mat_name}")
        for a, b, c in mesh.faces:
            lines.append(f"f {v_off + int(a)} {v_off + int(b)} {v_off + int(c)}")
        v_off += len(mesh.vertices)

    # Floor slab + North wall + wide 1.5m x 3.25m dark-green cantilevered bracket with +Z cap at z=14.0
    _emit_mesh(trimesh.creation.box(bounds=[[0.0, 0.0, 9.0], [10.0, 8.0, 10.0]]), "conc_w")
    _emit_mesh(trimesh.creation.box(bounds=[[0.0, 7.6, 10.0], [10.0, 8.0, 14.0]]), "conc_w")
    # Bracket sides + bottom + intact top cap (area = 4.875 m^2, each tri = 2.4375 m^2 >= 0.80 m^2)
    _emit_mesh(trimesh.creation.box(bounds=[[3.0, 8.0, 13.0], [4.5, 11.25, 14.0]]), "green_br")

    # Stepped bleacher rows inside [1..9] x [2..5] + lower under-bleacher partition wall stopping at z=13.45 (< cap_z)
    for step_i in range(4):
        y0 = 2.0 + step_i * 0.75
        y1 = y0 + 0.75
        z_top = 11.0 + step_i * 0.5
        _emit_quads([((1.0, y0, z_top), (9.0, y0, z_top), (9.0, y1, z_top), (1.0, y1, z_top))], "green_br")
    _emit_mesh(trimesh.creation.box(bounds=[[4.8, 2.0, 10.0], [5.05, 5.0, 13.45]]), "conc_w")

    src = tmp_path / "gym_case.obj"
    dst = tmp_path / "gym_case.polished.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_floating_detached=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    v_out: list[tuple[float, float, float]] = []
    bracket_green_top_area = 0.0
    bracket_white_sliver_area = 0.0
    bleacher_cap_area = 0.0
    cur_mtl = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split(None, 1)[1].strip()
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:]]
            pts = np.asarray([v_out[idx[0]], v_out[idx[1]], v_out[idx[2]]], dtype=float)
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            ln_c = float(np.linalg.norm(cr))
            if ln_c < 1e-8:
                continue
            nz = cr[2] / ln_c
            area = 0.5 * ln_c
            mz = float(pts[:, 2].mean())
            mx = float(pts[:, 0].mean())
            my = float(pts[:, 1].mean())
            if nz > 0.90 and abs(mz - 14.0) <= 0.05:
                if 2.95 <= mx <= 4.55 and 8.05 <= my <= 11.30:
                    if cur_mtl == "green_br":
                        bracket_green_top_area += area
                    elif cur_mtl == "conc_w":
                        bracket_white_sliver_area += area
                if 4.7 <= mx <= 5.15 and 2.0 <= my <= 5.0:
                    bleacher_cap_area += area

    assert bracket_green_top_area == pytest.approx(1.5 * 3.25, abs=0.05)
    assert bracket_white_sliver_area == pytest.approx(0.0, abs=1e-4)
    assert bleacher_cap_area == pytest.approx(0.0, abs=1e-4)


def test_narrow_corridor_pilaster_has_zero_cap_spikes(tmp_path: Path) -> None:
    from shapely.geometry import Polygon, box
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl conc_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl quartz_fl\nKd 0.95 0.95 0.9\nmap_Kd textures/minecraft_quartz_block_top_-1.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quads(quads: list[tuple[tuple[float, float, float], ...]], mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for q in quads:
            for vx, vy, vz in q:
                lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
            lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
            lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
            v_off += 4

    def _emit_mesh(mesh: trimesh.Trimesh, mat_name: str) -> None:
        nonlocal v_off
        for vx, vy, vz in mesh.vertices:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"usemtl {mat_name}")
        for a, b, c in mesh.faces:
            lines.append(f"f {v_off + int(a)} {v_off + int(b)} {v_off + int(c)}")
        v_off += len(mesh.vertices)

    # Walkable floor [0..14] x [0..8] at z=10.0; 0.75m corridor between y=5.00..5.75 with pilaster at x=[5..6], y=[5.75..6.00]
    _emit_mesh(trimesh.creation.box(bounds=[[0.0, 0.0, 9.0], [14.0, 8.0, 10.0]]), "conc_w")
    _emit_quads([((0.0, 0.0, 10.0), (14.0, 0.0, 10.0), (14.0, 8.0, 10.0), (0.0, 8.0, 10.0))], "quartz_fl")
    _emit_mesh(trimesh.creation.box(bounds=[[0.0, 4.75, 10.0], [14.0, 5.00, 14.0]]), "conc_w")
    _emit_mesh(trimesh.creation.box(bounds=[[0.0, 6.00, 10.0], [14.0, 6.25, 14.0]]), "conc_w")
    _emit_mesh(trimesh.creation.box(bounds=[[5.0, 5.75, 10.0], [6.0, 6.00, 14.0]]), "conc_w")

    src = tmp_path / "corridor_in.obj"
    dst = tmp_path / "corridor_out.polished.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_floating_detached=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    v_out: list[tuple[float, float, float]] = []
    spike_area = 0.0
    corridor_band = box(0.2, 5.05, 13.8, 5.70)
    cur_grp = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f ") and cur_grp == "g wall_top_caps":
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:]]
            pts = np.asarray([v_out[idx[0]], v_out[idx[1]], v_out[idx[2]]], dtype=float)
            p2 = Polygon([(pt[0], pt[1]) for pt in pts])
            if p2.is_valid and p2.intersects(corridor_band):
                spike_area += float(p2.intersection(corridor_band).area)

    assert spike_area == pytest.approx(0.0, abs=1e-4)


def test_heals_diagonal_skewed_floor_tile_uvs_and_keeps_green_dado_over_floor(tmp_path: Path) -> None:
    import math as _m
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl quartz_fl\nKd 0.95 0.95 0.9\nmap_Kd textures/minecraft_quartz_block_top_-1.png\n"
        "newmtl green_dado\nKd 0.1 0.3 0.1\nmap_Kd textures/minecraft_concrete_white_-119.png\n",
        encoding="utf-8",
    )

    src = tmp_path / "skew_in.obj"
    dst = tmp_path / "skew_out.polished.obj"
    # Tile 1 [0..2, 0..2]: axis-aligned 1:1 UV; Tile 2 [2..4, 0..2]: rotated 71.6 deg UV
    # Tile 3 [0..2, 0..1]: coplanar underside (-Z) + coplanar green_dado (+Z) at z=10.0
    th = _m.radians(71.6)
    ct, st = _m.cos(th), _m.sin(th)
    src.write_text(
        "\n".join(
            [
                "mtllib m.mtl",
                "v 0.0 0.0 10.0",
                "v 2.0 0.0 10.0",
                "v 2.0 2.0 10.0",
                "v 0.0 2.0 10.0",
                "v 4.0 0.0 10.0",
                "v 4.0 2.0 10.0",
                "v 0.0 1.0 10.0",
                "v 2.0 1.0 10.0",
                "vt 0.0 0.0",
                "vt 2.0 0.0",
                "vt 2.0 2.0",
                "vt 0.0 2.0",
                f"vt {2.0*ct:.5f} {2.0*st:.5f}",
                f"vt {4.0*ct:.5f} {4.0*st:.5f}",
                f"vt {4.0*ct - 2.0*st:.5f} {4.0*st + 2.0*ct:.5f}",
                f"vt {2.0*ct - 2.0*st:.5f} {2.0*st + 2.0*ct:.5f}",
                "usemtl quartz_fl",
                "f 1/1 2/2 3/3",
                "f 1/1 3/3 4/4",
                "f 2/5 5/6 6/7",
                "f 2/5 6/7 3/8",
                # Underside -Z coplanar with Tile 1
                "f 1/1 7/4 8/2",
                "usemtl green_dado",
                # Coplanar +Z green dado overlapping Tile 1 corner
                "f 1/1 2/2 8/3",
                "f 1/1 8/3 7/4",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    stats = polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=None,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            purge_floating_detached=False,
            purge_degenerate=False,
            fix_coplanar=True,
            fix_streaked_uvs=True,
        ),
    )

    assert stats.get("skewed_floor_uvs_healed", 0) >= 2
    vs, vts = [], []
    quartz_max_z = 0.0
    dado_min_z = 999.0
    under_max_z = 999.0
    skew_after = 0
    cur_m = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            vs.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("vt "):
            p = ln.split()
            vts.append((float(p[1]), float(p[2])))
        elif ln.startswith("usemtl "):
            cur_m = ln.split(None, 1)[1].strip()
        elif ln.startswith("f "):
            toks = ln.split()[1:4]
            idx = [int(t.split("/")[0]) - 1 for t in toks]
            tidx = [int(t.split("/")[1]) - 1 for t in toks]
            pts = np.asarray([vs[i] for i in idx], dtype=float)
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            nz = cr[2] / max(float(np.linalg.norm(cr)), 1e-9)
            if cur_m == "quartz_fl" and nz > 0.9:
                quartz_max_z = max(quartz_max_z, float(pts[:, 2].mean()))
                uvs = [vts[ti] for ti in tidx]
                p_mat = np.array([[pts[1, 0] - pts[0, 0], pts[2, 0] - pts[0, 0]], [pts[1, 1] - pts[0, 1], pts[2, 1] - pts[0, 1]]])
                u_mat = np.array([[uvs[1][0] - uvs[0][0], uvs[2][0] - uvs[0][0]], [uvs[1][1] - uvs[0][1], uvs[2][1] - uvs[0][1]]])
                J = u_mat @ np.linalg.inv(p_mat)
                ang = _m.degrees(_m.atan2(J[0, 1], J[0, 0])) % 90.0
                if 5.0 < ang < 85.0:
                    skew_after += 1
            elif cur_m == "quartz_fl" and nz < -0.9:
                under_max_z = min(under_max_z, float(pts[:, 2].mean()))
            elif cur_m == "green_dado" and nz > 0.9:
                dado_min_z = min(dado_min_z, float(pts[:, 2].mean()))

    assert skew_after == 0
    assert quartz_max_z == pytest.approx(10.0, abs=1e-5)
    assert under_max_z < 10.0
    assert dado_min_z > 10.0


def test_dark_green_concrete_detected_by_texture_rgb(tmp_path: Path) -> None:
    """Dark-green concrete named minecraft_concrete_white_-147 beats coplanar white and stays out of bright cap."""
    from PIL import Image
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    tex_dir = tmp_path / "textures"
    tex_dir.mkdir()
    Image.new("RGB", (8, 8), (180, 180, 180)).save(tex_dir / "minecraft_concrete_white_-146.png")
    Image.new("RGB", (8, 8), (12, 47, 20)).save(tex_dir / "minecraft_concrete_white_-147.png")
    Image.new("RGB", (8, 8), (175, 162, 148)).save(tex_dir / "minecraft_quartz_block_top.png")

    (tmp_path / "materials.mtl").write_text(
        "\n".join(
            [
                "newmtl minecraft_concrete_white_-146",
                "Kd 0.8 0.8 0.8",
                "map_Kd textures/minecraft_concrete_white_-146.png",
                "newmtl minecraft_concrete_white_-147",
                "Kd 0.8 0.8 0.8",
                "map_Kd textures/minecraft_concrete_white_-147.png",
                "newmtl quartz_fl",
                "Kd 0.8 0.8 0.8",
                "map_Kd textures/minecraft_quartz_block_top.png",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    src = tmp_path / "archi_green.obj"
    dst = tmp_path / "archi_green.polished.obj"
    # Vertical solid wall x in [0, 0.25], y in [0, 2], z in [10, 14]
    # Wide dark-green top cap at z=14 (x in [-0.6, 0.25]) must be preserved, not absorbed as bright white
    # Coplanar dark-green dado strip on x=0 (+X face wait: y=0 exterior face or z=10 top overlap with quartz_fl)
    src.write_text(
        "\n".join(
            [
                "mtllib materials.mtl",
                "v 0.0 0.0 10.0",
                "v 2.0 0.0 10.0",
                "v 2.0 2.0 10.0",
                "v 0.0 2.0 10.0",
                "v 0.0 0.0 14.0",
                "v 0.25 0.0 14.0",
                "v 0.25 2.0 14.0",
                "v 0.0 2.0 14.0",
                "v -0.8 0.0 14.0",
                "v -0.8 2.0 14.0",
                "v 0.25 0.0 10.0",
                "v 0.25 2.0 10.0",
                "vt 0.0 0.0",
                "vt 1.0 0.0",
                "vt 1.0 1.0",
                "vt 0.0 1.0",
                "usemtl quartz_fl",
                "f 1/1 2/2 3/3",
                "f 1/1 3/3 4/4",
                "usemtl minecraft_concrete_white_-146",
                # Wall vertical faces x=0 and x=0.25 (enclosing wall core at z=14)
                "f 1/1 4/4 8/3",
                "f 1/1 8/3 5/2",
                "f 11/1 6/2 7/3",
                "f 11/1 7/3 12/4",
                "usemtl minecraft_concrete_white_-147",
                # Wide cantilevered green cap at z=14: [-0.8, 0.25] x [0, 2]
                "f 9/1 6/2 7/3",
                "f 9/1 7/3 10/4",
                # Coplanar +Z dark-green dado strip overlapping quartz floor at z=10
                "f 1/1 2/2 3/3",
                "f 1/1 3/3 4/4",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            purge_floating_detached=False,
            purge_degenerate=False,
            fix_coplanar=True,
            fix_streaked_uvs=True,
        ),
    )

    vs = []
    cap_green_tris = 0
    dado_floor_min_z = 999.0
    quartz_floor_max_z = 0.0
    cur_m = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            vs.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("usemtl "):
            cur_m = ln.split(None, 1)[1].strip()
        elif ln.startswith("f "):
            idx = [int(t.split("/")[0]) - 1 for t in ln.split()[1:4]]
            pts = np.asarray([vs[i] for i in idx], dtype=float)
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            nz = cr[2] / max(float(np.linalg.norm(cr)), 1e-9)
            mz = float(pts[:, 2].mean())
            if cur_m == "minecraft_concrete_white_-147" and nz > 0.9:
                if abs(mz - 14.0) < 0.05:
                    cap_green_tris += 1
                elif mz < 10.5:
                    dado_floor_min_z = min(dado_floor_min_z, mz)
            elif cur_m == "quartz_fl" and nz > 0.9:
                quartz_floor_max_z = max(quartz_floor_max_z, mz)

    assert cap_green_tris >= 2
    assert quartz_floor_max_z == pytest.approx(10.0, abs=1e-5)
    assert dado_floor_min_z > 10.0


def test_thin_wall_over_continuous_floor_slab_keeps_solid_top_cap(tmp_path: Path) -> None:
    """A 0.25m double-skin wall with an unclosed end over a continuous floor slab retains a solid top cap."""
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    (tmp_path / "m.mtl").write_text(
        "newmtl conc_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl quartz_fl\nKd 0.95 0.95 0.9\nmap_Kd textures/minecraft_quartz_block_top_-1.png\n",
        encoding="utf-8",
    )

    lines = [
        "mtllib m.mtl",
        # Continuous floor slab [0..6] x [0..6] at z=10.0 under an interior wall at x=[2.0..2.25], y=[1.0..5.0]
        "v 0.0 0.0 10.0",
        "v 6.0 0.0 10.0",
        "v 6.0 6.0 10.0",
        "v 0.0 6.0 10.0",
        # U-shaped double-skin wall (unclosed at y=5.0) sitting directly on the continuous floor slab
        "v 2.0 1.0 10.0",
        "v 2.25 1.0 10.0",
        "v 2.25 5.0 10.0",
        "v 2.0 5.0 10.0",
        "v 2.0 1.0 14.0",
        "v 2.25 1.0 14.0",
        "v 2.25 5.0 14.0",
        "v 2.0 5.0 14.0",
        "usemtl quartz_fl",
        "f 1 2 3",
        "f 1 3 4",
        "usemtl conc_w",
        # Left outer wall x=2.0 (-X)
        "f 5 8 12",
        "f 5 12 9",
        # Right outer wall x=2.25 (+X)
        "f 6 7 11",
        "f 6 11 10",
        # South end y=1.0 (-Y), north end y=5.0 intentionally left unclosed
        "f 5 6 10",
        "f 5 10 9",
    ]
    src = tmp_path / "wall_over_slab.obj"
    dst = tmp_path / "wall_over_slab.polished.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            purge_floating_detached=False,
            purge_degenerate=False,
            fix_coplanar=False,
            fix_streaked_uvs=False,
        ),
    )

    vs = []
    cap_polys = []
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            vs.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("f "):
            idx = [int(t.split("/")[0]) - 1 for t in ln.split()[1:4]]
            pts = np.asarray([vs[i] for i in idx], dtype=float)
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            nz = cr[2] / max(float(np.linalg.norm(cr)), 1e-9)
            if nz > 0.9 and abs(float(pts[:, 2].mean()) - 14.0) < 0.05:
                poly = Polygon([(pts[0, 0], pts[0, 1]), (pts[1, 0], pts[1, 1]), (pts[2, 0], pts[2, 1])])
                if poly.is_valid and poly.area > 1e-6:
                    cap_polys.append(poly)

    cap_u = unary_union(cap_polys).buffer(0)
    assert cap_u.area == pytest.approx(1.0, abs=0.08)
    assert cap_u.covers(Point(2.125, 3.0))


def test_split_level_terrace_slab_not_classified_as_stair_void(tmp_path: Path) -> None:
    """Split-level quartz slabs (>22 m2 at a single Z) are excluded from stair_void_poly so room walls stay capped."""
    from shapely.geometry import Point, Polygon
    from engine.fixes.structural_solidifier import _detect_floor_z_and_polys, parse_mtl_maps

    (tmp_path / "m.mtl").write_text(
        "newmtl conc_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl quartz_fl\nKd 0.95 0.95 0.9\nmap_Kd textures/minecraft_quartz_block_top_-1.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0: tuple[float, float, float], p1: tuple[float, float, float], p2: tuple[float, float, float], p3: tuple[float, float, float], mat: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat}")
        for x, y, z in (p0, p1, p2, p3):
            lines.append(f"v {x:.5f} {y:.5f} {z:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    # Main floor at z=10.0
    _emit_quad((0.0, 0.0, 10.0), (12.0, 0.0, 10.0), (12.0, 12.0, 10.0), (0.0, 12.0, 10.0), "quartz_fl")
    # Split-level quartz room terrace (30 m2) at z=11.0 (x=[0..6], y=[0..5])
    _emit_quad((0.0, 0.0, 11.0), (6.0, 0.0, 11.0), (6.0, 5.0, 11.0), (0.0, 5.0, 11.0), "quartz_fl")
    # Real 5-step staircase (x=[8..10], y=[1..6], z=10.5..12.5)
    for si in range(5):
        y0, y1 = 1.0 + si * 0.5, 1.5 + si * 0.5
        sz = 10.5 + si * 0.5
        _emit_quad((8.0, y0, sz), (10.0, y0, sz), (10.0, y1, sz), (8.0, y1, sz), "quartz_fl")

    src = tmp_path / "split_terrace.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    verts, tris, hdr = [], [], []
    cm = ""
    for ln in src.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("mtllib "):
            hdr.append(ln)
        elif ln.startswith("usemtl "):
            cm = ln
        elif ln.startswith("f "):
            tris.append(("g", cm, [(int(t.split("/")[0]) - 1, -1, -1) for t in ln.split()[1:4]]))

    tex_by_mtl, kd_by_mtl = parse_mtl_maps(src, hdr)
    _, _, _, stair_void = _detect_floor_z_and_polys(np.asarray(verts, dtype=float), tris, 14.0, tex_by_mtl, kd_by_mtl, 10.0)
    assert stair_void is not None and not stair_void.is_empty
    assert stair_void.covers(Point(9.0, 2.25))
    assert not stair_void.covers(Point(3.0, 2.5))
    assert stair_void.area < 12.0


def test_back_to_back_angled_thick_wall_solidified_over_floor_and_corridor_stays_open(tmp_path: Path) -> None:
    """A 0.60m 141-deg angled hollow wall over a floor slab gets capped via outward-normal pairing while an adjacent corridor stays open."""
    import math
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    (tmp_path / "m.mtl").write_text(
        "newmtl conc_w\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl quartz_fl\nKd 0.95 0.95 0.9\nmap_Kd textures/minecraft_quartz_block_top_-1.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0: tuple[float, float, float], p1: tuple[float, float, float], p2: tuple[float, float, float], p3: tuple[float, float, float], mat: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat}")
        for x, y, z in (p0, p1, p2, p3):
            lines.append(f"v {x:.5f} {y:.5f} {z:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    # Continuous floor slab [0..14] x [0..14] at z=10.0
    _emit_quad((0.0, 0.0, 10.0), (14.0, 0.0, 10.0), (14.0, 14.0, 10.0), (0.0, 14.0, 10.0), "quartz_fl")

    # 141-deg angled frame: tangent t=(0.6, 0.8), outward-right normal n=(0.8, -0.6)
    tx, ty = 0.6, 0.8
    nx, ny = 0.8, -0.6

    def _pt(u: float, d: float, z: float) -> tuple[float, float, float]:
        return (2.0 + u * tx + d * nx, 2.0 + u * ty + d * ny, z)

    # Thick hollow angled wall: d in [0.0, 0.60], u in [0.0, 6.0], unclosed ends!
    # Skin A at d=0.0 facing -n (outward from wall into exterior): cross(t, +Z) = n -> flip vertex order for -n
    _emit_quad(_pt(0.0, 0.0, 10.0), _pt(0.0, 0.0, 14.0), _pt(6.0, 0.0, 14.0), _pt(6.0, 0.0, 10.0), "conc_w")
    # Skin B at d=0.60 facing +n (outward from wall into corridor): +t -> +Z gives +n
    _emit_quad(_pt(0.0, 0.60, 10.0), _pt(6.0, 0.60, 10.0), _pt(6.0, 0.60, 14.0), _pt(0.0, 0.60, 14.0), "conc_w")
    # Stepped quartz foundation shelves hidden INSIDE the [0.05..0.55] angled wall core (must NOT carve the cap)
    _emit_quad(_pt(1.0, 0.10, 11.0), _pt(2.0, 0.10, 11.0), _pt(2.0, 0.50, 11.0), _pt(1.0, 0.50, 11.0), "quartz_fl")
    _emit_quad(_pt(2.0, 0.10, 12.0), _pt(3.5, 0.10, 12.0), _pt(3.5, 0.50, 12.0), _pt(2.0, 0.50, 12.0), "quartz_fl")
    _emit_quad(_pt(3.5, 0.10, 13.0), _pt(5.0, 0.10, 13.0), _pt(5.0, 0.50, 13.0), _pt(3.5, 0.50, 13.0), "quartz_fl")

    # Open 0.65m corridor between d=0.60 and d=1.25 (skin C at d=1.25 faces -n INTO corridor, backed by skin D at d=1.50 facing +n)
    _emit_quad(_pt(0.0, 1.25, 10.0), _pt(0.0, 1.25, 14.0), _pt(6.0, 1.25, 14.0), _pt(6.0, 1.25, 10.0), "conc_w")
    _emit_quad(_pt(0.0, 1.50, 10.0), _pt(6.0, 1.50, 10.0), _pt(6.0, 1.50, 14.0), _pt(0.0, 1.50, 14.0), "conc_w")

    src = tmp_path / "angled_b2b.obj"
    dst = tmp_path / "angled_b2b.polished.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=14.0,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            purge_floating_detached=False,
            purge_degenerate=False,
            fix_coplanar=False,
            fix_streaked_uvs=False,
        ),
    )

    vs = []
    cap_polys = []
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            vs.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("f "):
            idx = [int(t.split("/")[0]) - 1 for t in ln.split()[1:4]]
            pts = np.asarray([vs[i] for i in idx], dtype=float)
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            nz = cr[2] / max(float(np.linalg.norm(cr)), 1e-9)
            if nz > 0.9 and abs(float(pts[:, 2].mean()) - 14.0) < 0.05:
                poly = Polygon([(pts[0, 0], pts[0, 1]), (pts[1, 0], pts[1, 1]), (pts[2, 0], pts[2, 1])])
                if poly.is_valid and poly.area > 1e-6:
                    cap_polys.append(poly)

    cap_u = unary_union(cap_polys).buffer(0)
    mid_thick_wall = _pt(3.0, 0.30, 14.0)[:2]
    mid_open_corridor = _pt(3.0, 0.925, 14.0)[:2]
    mid_thin_wall = _pt(3.0, 1.375, 14.0)[:2]
    assert cap_u.covers(Point(*mid_thick_wall))
    assert cap_u.covers(Point(*mid_thin_wall))
    assert not cap_u.covers(Point(*mid_open_corridor))


def test_angled_coplanar_green_dado_separated_from_white_wall(tmp_path: Path) -> None:
    """Overlapping 141-deg angled dark-green dado and white concrete faces are separated with dado proud."""
    from PIL import Image
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    tex_dir = tmp_path / "textures"
    tex_dir.mkdir()
    Image.new("RGB", (8, 8), (180, 180, 180)).save(tex_dir / "minecraft_concrete_white_-146.png")
    Image.new("RGB", (8, 8), (12, 47, 20)).save(tex_dir / "minecraft_concrete_white_-147.png")

    (tmp_path / "materials.mtl").write_text(
        "\n".join(
            [
                "newmtl w_conc",
                "Kd 0.8 0.8 0.8",
                "map_Kd textures/minecraft_concrete_white_-146.png",
                "newmtl g_dado",
                "Kd 0.8 0.8 0.8",
                "map_Kd textures/minecraft_concrete_white_-147.png",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    tx, ty = 0.6, 0.8
    nx, ny = 0.8, -0.6

    def _p(u: float, d: float, z: float) -> tuple[float, float, float]:
        return (u * tx + d * nx, u * ty + d * ny, z)

    src = tmp_path / "angled_coplanar.obj"
    dst = tmp_path / "angled_coplanar.polished.obj"
    pts_w = [_p(0.0, 0.0, 10.0), _p(4.0, 0.0, 10.0), _p(4.0, 0.0, 14.0), _p(0.0, 0.0, 14.0)]
    pts_g = [_p(0.0, 0.002, 10.0), _p(4.0, 0.002, 10.0), _p(4.0, 0.002, 11.0), _p(0.0, 0.002, 11.0)]
    lines = ["mtllib materials.mtl", "vt 0 0", "vt 1 0", "vt 1 1", "vt 0 1"]
    for p in pts_w + pts_g:
        lines.append(f"v {p[0]:.6f} {p[1]:.6f} {p[2]:.6f}")
    lines += [
        "usemtl w_conc",
        "f 1/1 2/2 3/3",
        "f 1/1 3/3 4/4",
        "usemtl g_dado",
        "f 5/1 6/2 7/3",
        "f 5/1 7/3 8/4",
    ]
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    stats = polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=10.0,
            cap_walls_z=None,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            purge_floating_detached=False,
            purge_degenerate=False,
            fix_coplanar=True,
            fix_streaked_uvs=False,
        ),
    )

    assert stats.get("separated_coplanar_tris", 0) >= 2
    vs = []
    max_d_w, min_d_g = -999.0, 999.0
    cm = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            q = ln.split()
            vs.append((float(q[1]), float(q[2]), float(q[3])))
        elif ln.startswith("usemtl "):
            cm = ln.split(None, 1)[1].strip()
        elif ln.startswith("f "):
            idx = [int(t.split("/")[0]) - 1 for t in ln.split()[1:4]]
            for vi in idx:
                dval = vs[vi][0] * nx + vs[vi][1] * ny
                if cm == "w_conc":
                    max_d_w = max(max_d_w, dval)
                elif cm == "g_dado":
                    min_d_g = min(min_d_g, dval)
    assert min_d_g > max_d_w + 0.002


def test_overhanging_upper_beam_over_stairwell_does_not_create_floor_plinth_flap(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text("newmtl concrete_w\nKd 0.9 0.9 0.9\n", encoding="utf-8")
    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0, p1, p2, p3) -> None:
        nonlocal v_off
        lines.append("usemtl concrete_w")
        for vx, vy, vz in (p0, p1, p2, p3):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    def _emit_box(bmin, bmax) -> None:
        nonlocal v_off
        mesh = trimesh.creation.box(bounds=[bmin, bmax])
        for vx, vy, vz in mesh.vertices:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append("usemtl concrete_w")
        for a, b, c in mesh.faces:
            lines.append(f"f {v_off + int(a)} {v_off + int(b)} {v_off + int(c)}")
        v_off += len(mesh.vertices)

    # Surrounding floor slab at z=44.2 around stairwell pit [4..10, 0..6] and column [1..2, 1..2]
    for x0, y0, x1, y1 in (
        (0.0, -2.0, 12.0, 0.0),
        (0.0, 6.0, 12.0, 9.0),
        (0.0, 0.0, 1.0, 6.0),
        (1.0, 0.0, 4.0, 1.0),
        (1.0, 2.0, 4.0, 6.0),
        (2.0, 1.0, 4.0, 2.0),
        (10.0, 0.0, 12.0, 6.0),
    ):
        _emit_quad((x0, y0, 44.2), (x1, y0, 44.2), (x1, y1, 44.2), (x0, y1, 44.2))
    # Bottom slab under entire footprint at z=43.2
    _emit_quad((0.0, -2.0, 43.2), (0.0, 9.0, 43.2), (12.0, 9.0, 43.2), (12.0, -2.0, 43.2))

    # Full-height interior 1x1 column [1..2, 1..2] and stairwell north wall [4..10, 5.5..6.0]
    _emit_box([1.0, 1.0, 43.2], [2.0, 2.0, 48.2])
    _emit_box([4.0, 5.5, 43.2], [10.0, 6.0, 48.2])

    # Overhanging L-shaped upper beam at z=[46.2..48.2] cantilevering over open pit (no wall at z=44.2!)
    _emit_box([4.0, 4.5, 46.2], [10.0, 5.5, 48.2])
    _emit_box([5.0, 3.5, 46.2], [6.0, 5.5, 48.2])

    src = tmp_path / "stair_l_beam_in.obj"
    dst = tmp_path / "stair_l_beam_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=44.2,
            cap_walls_z=48.2,
            seal_floor_plinths=True,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    v_out: list[tuple[float, float, float]] = []
    cur_grp = ""
    col_area = 0.0
    pit_flap_area = 0.0
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f ") and cur_grp == "g column_floor_plinths":
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:]]
            pts = np.asarray([v_out[idx[0]], v_out[idx[1]], v_out[idx[2]]], dtype=float)
            area = 0.5 * float(np.linalg.norm(np.cross(pts[1] - pts[0], pts[2] - pts[0])))
            cx, cy = float(pts[:, 0].mean()), float(pts[:, 1].mean())
            if 1.0 <= cx <= 2.0 and 1.0 <= cy <= 2.0:
                col_area += area
            elif 4.0 <= cx <= 10.0 and cy < 5.45:
                pit_flap_area += area

    assert col_area >= 0.9
    assert pit_flap_area == pytest.approx(0.0, abs=1e-4)


def test_sloped_dark_green_exterior_canopy_preserved_under_strip_roof_z_and_no_white_cap_bleed(tmp_path: Path) -> None:
    from PIL import Image
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj
    from engine.fixes.structural_solidifier import SolidifierConfig

    tex_dir = tmp_path / "textures"
    tex_dir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), (15, 58, 25)).save(tex_dir / "green_canopy.png")
    Image.new("RGB", (8, 8), (235, 235, 235)).save(tex_dir / "white_conc.png")

    mtl = tmp_path / "materials.mtl"
    mtl.write_text(
        "newmtl green_canopy\nKd 0.8 0.8 0.8\nmap_Kd textures/green_canopy.png\n"
        "newmtl white_conc\nKd 0.9 0.9 0.9\nmap_Kd textures/white_conc.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib materials.mtl"]
    v_off = 1

    def _emit_quad(p0, p1, p2, p3, mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for vx, vy, vz in (p0, p1, p2, p3):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    # Interior room floor [0..4, 0..6] at z=46.2 + walls up to z=50.20
    _emit_quad((0.0, 0.0, 46.2), (4.0, 0.0, 46.2), (4.0, 6.0, 46.2), (0.0, 6.0, 46.2), "white_conc")
    _emit_quad((0.0, 0.0, 46.2), (4.0, 0.0, 46.2), (4.0, 0.0, 50.2), (0.0, 0.0, 50.2), "white_conc")
    _emit_quad((4.0, 0.0, 46.2), (4.0, 6.0, 46.2), (4.0, 6.0, 50.2), (4.0, 0.0, 50.2), "white_conc")
    _emit_quad((0.0, 6.0, 46.2), (0.0, 0.0, 46.2), (0.0, 0.0, 50.2), (0.0, 6.0, 50.2), "white_conc")
    # Flat interior ceiling soffit (nz=-1.0, tri_dz=0) at z=50.10 -> MUST be stripped by strip_roof_z=50.20
    _emit_quad((0.5, 0.5, 50.10), (0.5, 5.5, 50.10), (3.5, 5.5, 50.10), (3.5, 0.5, 50.10), "white_conc")

    # Gently sloped dark-green exterior canopy [0..4, 6..9] split into <4 m^2 segments
    for sx0, sx1 in ((0.0, 2.0), (2.0, 4.0)):
        for sy0, sy1, z0_b, z1_b, z0_t, z1_t in (
            (6.0, 7.5, 50.16, 50.06, 50.20, 50.10),
            (7.5, 9.0, 50.06, 49.96, 50.10, 50.00),
        ):
            # Canopy topside (nz > 0.7)
            _emit_quad((sx0, sy0, z0_t), (sx1, sy0, z0_t), (sx1, sy1, z1_t), (sx0, sy1, z1_t), "green_canopy")
            # Canopy underside (nz < -0.7)
            _emit_quad((sx0, sy0, z0_b), (sx0, sy1, z1_b), (sx1, sy1, z1_b), (sx1, sy0, z0_b), "green_canopy")
    # Side fascia walls closing the canopy at x=0 and x=4
    _emit_quad((0.0, 6.0, 50.16), (0.0, 9.0, 49.96), (0.0, 9.0, 50.00), (0.0, 6.0, 50.20), "green_canopy")
    _emit_quad((4.0, 9.0, 49.96), (4.0, 6.0, 50.16), (4.0, 6.0, 50.20), (4.0, 9.0, 50.00), "green_canopy")
    _emit_quad((0.0, 9.0, 49.96), (4.0, 9.0, 49.96), (4.0, 9.0, 50.00), (0.0, 9.0, 50.00), "green_canopy")

    src = tmp_path / "canopy_in.obj"
    dst = tmp_path / "canopy_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=46.2,
            strip_roof_z=50.20,
            cap_walls_z=50.20,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    v_out: list[tuple[float, float, float]] = []
    cur_grp = ""
    cur_mtl = ""
    flat_soffit_kept = 0
    canopy_dn_area = 0.0
    canopy_up_area = 0.0
    canopy_white_cap_area = 0.0
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split(None, 1)[1].strip()
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            pts = np.asarray([v_out[idx[0]], v_out[idx[1]], v_out[idx[2]]], dtype=float)
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            ln_n = float(np.linalg.norm(cr))
            if ln_n < 1e-9:
                continue
            nz = float(cr[2] / ln_n)
            area = 0.5 * ln_n
            cy = float(pts[:, 1].mean())
            cz = float(pts[:, 2].mean())
            if cur_mtl == "white_conc" and nz < -0.7 and abs(cz - 50.10) < 0.02:
                flat_soffit_kept += 1
            if 6.0 <= cy <= 9.0:
                if cur_mtl == "green_canopy" and nz < -0.7:
                    canopy_dn_area += area
                elif cur_mtl == "green_canopy" and nz > 0.7:
                    canopy_up_area += area
                elif cur_grp == "g wall_top_caps":
                    canopy_white_cap_area += area

    assert flat_soffit_kept == 0
    assert canopy_dn_area >= 11.9
    assert canopy_up_area >= 11.9
    assert canopy_white_cap_area == pytest.approx(0.0, abs=1e-4)


def test_enclosed_pier_and_angled_miter_capped_over_quartz_subfloor_leaving_room_open(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_white\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-44.png\n"
        "newmtl quartz_top\nKd 0.9 0.88 0.8\nmap_Kd textures/minecraft_quartz_block_top_-23.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0, p1, p2, p3, mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for vx, vy, vz in (p0, p1, p2, p3):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    # Continuous quartz floor slab underneath BOTH room [0..10, 0..10] AND walls/pier
    _emit_quad((-2.0, -2.0, 31.2), (12.0, -2.0, 31.2), (12.0, 12.0, 31.2), (-2.0, 12.0, 31.2), "quartz_top")
    # Enclosed hollow 1.0m x 1.1m pier at [2.0..3.0, 4.0..5.1] (area 1.1 m^2)
    for (a, b) in [((2.0, 4.0), (3.0, 4.0)), ((3.0, 4.0), (3.0, 5.1)), ((3.0, 5.1), (2.0, 5.1)), ((2.0, 5.1), (2.0, 4.0))]:
        _emit_quad((a[0], a[1], 31.2), (b[0], b[1], 31.2), (b[0], b[1], 35.2), (a[0], a[1], 35.2), "concrete_white")
    # Angled 141-deg double-skin corner ring (~0.25 m^2) with hairline 2cm skin gap at vertex
    outer_pts = [(6.0, 2.0), (8.0, 2.0), (9.2, 3.0), (9.2, 3.01)]
    inner_pts = [(6.0, 2.3), (7.88, 2.3), (8.92, 3.16), (9.08, 3.0)]
    for p, q in ((outer_pts[0], outer_pts[1]), (outer_pts[1], outer_pts[2]), (inner_pts[0], inner_pts[1]), (inner_pts[1], inner_pts[2]), (outer_pts[0], inner_pts[0]), (outer_pts[2], inner_pts[2])):
        _emit_quad((p[0], p[1], 31.2), (q[0], q[1], 31.2), (q[0], q[1], 35.2), (p[0], p[1], 35.2), "concrete_white")

    src = tmp_path / "pier_in.obj"
    dst = tmp_path / "pier_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=31.2,
            strip_roof_z=35.2,
            cap_walls_z=35.2,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    v_out: list[tuple[float, float, float]] = []
    cap_polys: list[Polygon] = []
    cur_grp = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f ") and cur_grp == "g wall_top_caps":
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            pg = Polygon([(v_out[idx[0]][0], v_out[idx[0]][1]), (v_out[idx[1]][0], v_out[idx[1]][1]), (v_out[idx[2]][0], v_out[idx[2]][1])])
            if pg.is_valid and pg.area > 1e-5:
                cap_polys.append(pg)
    cap_u = unary_union(cap_polys).buffer(0)
    assert cap_u.covers(Point(2.5, 4.55))  # 1.1 m^2 enclosed pier capped!
    assert cap_u.covers(Point(7.92, 2.15))  # 141-deg miter wedge capped!
    assert not cap_u.covers(Point(5.0, 5.0))  # Open room untouched!


def test_fix_coplanar_keeps_visible_concrete_white_wall_flush_against_quartz_backface(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl white_wall\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-44.png\n"
        "newmtl quartz_back\nKd 0.8 0.78 0.72\nmap_Kd textures/minecraft_quartz_block_side_-23.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_quad(p0, p1, p2, p3, mat_name: str) -> None:
        nonlocal v_off
        lines.append(f"usemtl {mat_name}")
        for vx, vy, vz in (p0, p1, p2, p3):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4

    # Full-height flat white wall at Y=77.8515 facing -Y (lower z=[31.2..34.2], upper z=[34.2..35.2])
    _emit_quad((0.0, 77.8515, 31.2), (6.0, 77.8515, 31.2), (6.0, 77.8515, 34.2), (0.0, 77.8515, 34.2), "white_wall")
    _emit_quad((0.0, 77.8515, 34.2), (6.0, 77.8515, 34.2), (6.0, 77.8515, 35.2), (0.0, 77.8515, 35.2), "white_wall")
    # Internal opposite-facing quartz backface ONLY on lower z=[31.2..33.95] at exact same Y=77.8515 (facing +Y)
    _emit_quad((6.0, 77.8515, 31.2), (0.0, 77.8515, 31.2), (0.0, 77.8515, 33.95), (6.0, 77.8515, 33.95), "quartz_back")

    src = tmp_path / "coplanar_in.obj"
    dst = tmp_path / "coplanar_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=31.2,
            strip_roof_z=None,
            cap_walls_z=None,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=True,
        ),
    )

    v_out: list[tuple[float, float, float]] = []
    white_ys: list[float] = []
    quartz_ys: list[float] = []
    cur_mtl = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            v_out.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split(None, 1)[1].strip()
        elif ln.startswith("f "):
            for tok in ln.split()[1:4]:
                vi = int(tok.split("/")[0]) - 1
                if cur_mtl == "white_wall":
                    white_ys.append(v_out[vi][1])
                elif cur_mtl == "quartz_back":
                    quartz_ys.append(v_out[vi][1])

    assert max(white_ys) - min(white_ys) <= 1e-5  # Zero 5mm wall step!
    assert min(quartz_ys) >= 77.8565  # Backing shifted inward into wall core (>= +5mm)

    # Verify audit_studio_glb_solidity flags a synthetic 5mm stepped wall and passes the flat wall
    from tools.run_jev_building_audit import audit_studio_glb_solidity
    base_floor = trimesh.creation.box(bounds=[[0.0, -1.0, -5.0], [6.0, 0.0, 5.0]])
    base_cap = trimesh.Trimesh(vertices=[[0, 4, -5], [0, 4, -4.0], [6, 4, -4.0], [6, 4, -5]], faces=[[0, 1, 2], [0, 2, 3]], process=False)
    step_wall_lower = trimesh.Trimesh(vertices=[[0, 0, -5.005], [6, 0, -5.005], [6, 3, -5.005], [0, 3, -5.005]], faces=[[0, 1, 2], [0, 2, 3]], process=False)
    step_wall_upper = trimesh.Trimesh(vertices=[[0, 3, -5.0], [6, 3, -5.0], [6, 4, -5.0], [0, 4, -5.0]], faces=[[0, 1, 2], [0, 2, 3]], process=False)
    sc_step = trimesh.Scene()
    sc_step.add_geometry(base_floor, geom_name="floor")
    sc_step.add_geometry(base_cap, geom_name="cap")
    sc_step.add_geometry(step_wall_lower, geom_name="concrete_white_-44_low")
    sc_step.add_geometry(step_wall_upper, geom_name="concrete_white_-44_high")
    p_step = tmp_path / "step_5mm.glb"
    sc_step.export(str(p_step))
    res_step = audit_studio_glb_solidity(p_step, floor_y=0.0, ceiling_h=4.0)
    assert res_step["coplanar_wall_step_seams_count"] >= 1
    assert res_step["passed"] is False

    flat_wall_lower = trimesh.Trimesh(vertices=[[0, 0, -5.0], [6, 0, -5.0], [6, 3, -5.0], [0, 3, -5.0]], faces=[[0, 1, 2], [0, 2, 3]], process=False)
    sc_flat = trimesh.Scene()
    sc_flat.add_geometry(base_floor, geom_name="floor")
    sc_flat.add_geometry(base_cap, geom_name="cap")
    sc_flat.add_geometry(flat_wall_lower, geom_name="concrete_white_-44_low")
    sc_flat.add_geometry(step_wall_upper, geom_name="concrete_white_-44_high")
    p_flat = tmp_path / "flat_0mm.glb"
    sc_flat.export(str(p_flat))
    res_flat = audit_studio_glb_solidity(p_flat, floor_y=0.0, ceiling_h=4.0)
    assert res_flat["coplanar_wall_step_seams_count"] == 0
    assert res_flat["passed"] is True


def _zup_obj_to_yup_glb(obj_path: Path, glb_path: Path) -> None:
    """Convert a Z-up polished OBJ into a Y-up multi-material GLB matching Studio export."""
    from collections import defaultdict

    verts: list[tuple[float, float, float]] = []
    faces_by_mtl: dict[str, list[list[int]]] = defaultdict(list)
    cur_mtl = "concrete_white_-44"
    for ln in obj_path.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[3]), -float(p[2])))
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split(None, 1)[1].strip()
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            faces_by_mtl[cur_mtl].append(idx)

    v_arr = np.array(verts, dtype=np.float64)
    sc = trimesh.Scene()
    for mtl_name, flist in faces_by_mtl.items():
        if not flist:
            continue
        m = trimesh.Trimesh(vertices=v_arr, faces=np.array(flist, dtype=np.int64), process=False)
        sc.add_geometry(m, geom_name=mtl_name)
    sc.export(str(glb_path))


def _append_box_tris(
    lines: list[str],
    v_off: int,
    bmin: tuple[float, float, float],
    bmax: tuple[float, float, float],
    mat_name: str,
    *,
    skip_top: bool = False,
) -> int:
    """Append axis-aligned outward-wound Z-up box triangles to OBJ lines."""
    x0, y0, z0 = bmin
    x1, y1, z1 = bmax
    faces = [
        ((x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0)),  # -Z
        ((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)),  # -Y
        ((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)),  # +X
        ((x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)),  # +Y
        ((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)),  # -X
    ]
    if not skip_top:
        faces.append(((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)))  # +Z
    lines.append(f"usemtl {mat_name}")
    for q in faces:
        for vx, vy, vz in q:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4
    return v_off


def test_top_cap_zero_slit_crack_against_preserved_cap(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_white_-44\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-44.png\n"
        "newmtl concrete_green_-119\nKd 0.05 0.25 0.1\nmap_Kd textures/minecraft_concrete_green_-119.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1
    # Walkable floor slab (14m x 14m = 196 m^2)
    v_off = _append_box_tris(lines, v_off, (-2.0, -2.0, 30.2), (12.0, 12.0, 31.2), "concrete_white_-44")
    # Enclosed hollow outer walls (0.4m thick, >= 5.0 m^2 cap area, open top at cap_z=35.2)
    v_off = _append_box_tris(lines, v_off, (0.0, 0.0, 31.2), (10.0, 0.4, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.0, 9.6, 31.2), (10.0, 10.0, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.0, 0.4, 31.2), (0.4, 9.6, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (9.6, 0.4, 31.2), (10.0, 9.6, 35.2), "concrete_white_-44", skip_top=True)
    # Adjacent preserved dark-green wall cap flush against a hollow white wall pier at y=5.0
    v_off = _append_box_tris(lines, v_off, (2.0, 4.6, 31.2), (8.0, 5.0, 35.2), "concrete_green_-119", skip_top=False)
    v_off = _append_box_tris(lines, v_off, (2.0, 5.0, 31.2), (8.0, 5.4, 35.2), "concrete_white_-44", skip_top=True)

    src = tmp_path / "slit_in.obj"
    dst = tmp_path / "slit_out.obj"
    glb = tmp_path / "slit_out.glb"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=31.2,
            strip_roof_z=35.2,
            cap_walls_z=35.2,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )
    _zup_obj_to_yup_glb(dst, glb)
    res = audit_studio_glb_solidity(glb, floor_y=31.2, ceiling_h=4.0)
    assert res["top_cap_slit_cracks_count"] == 0
    assert res["top_cap_coplanar_overlap_m2"] <= 0.002
    assert res["passed"] is True


def test_synthesized_cap_over_dark_green_wall_inherits_dark_green_material(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_white_-44\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-44.png\n"
        "newmtl concrete_green_-119\nKd 0.05 0.25 0.1\nmap_Kd textures/minecraft_concrete_green_-119.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1
    v_off = _append_box_tris(lines, v_off, (-2.0, -2.0, 30.2), (12.0, 12.0, 31.2), "concrete_white_-44")
    # Hollow dark-green wall core missing top cap over y=[3.0..3.6], x=[2.0..8.0]
    v_off = _append_box_tris(lines, v_off, (2.0, 3.0, 31.2), (8.0, 3.6, 35.2), "concrete_green_-119", skip_top=True)
    # White wall well away from dark-green zone
    v_off = _append_box_tris(lines, v_off, (2.0, 7.0, 31.2), (8.0, 7.6, 35.2), "concrete_white_-44", skip_top=True)

    src = tmp_path / "green_cap_in.obj"
    dst = tmp_path / "green_cap_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=31.2,
            strip_roof_z=35.2,
            cap_walls_z=35.2,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    verts: list[tuple[float, float, float]] = []
    green_cap_tris = 0
    white_on_green_tris = 0
    cur_grp = ""
    cur_mtl = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split(None, 1)[1].strip()
        elif ln.startswith("f ") and cur_grp == "g wall_top_caps":
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            cx = sum(verts[i][0] for i in idx) / 3.0
            cy = sum(verts[i][1] for i in idx) / 3.0
            if 2.02 <= cx <= 7.98 and 3.02 <= cy <= 3.58:
                if cur_mtl == "concrete_green_-119":
                    green_cap_tris += 1
                else:
                    white_on_green_tris += 1
    assert green_cap_tris >= 2
    assert white_on_green_tris == 0


def test_unsupported_floating_top_cap_fin_pruned_over_corridor(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_white_-44\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-44.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1
    # Walkable floor slab (14m x 14m = 196 m^2)
    v_off = _append_box_tris(lines, v_off, (-2.0, -2.0, 30.2), (12.0, 12.0, 31.2), "concrete_white_-44")
    # Structural full-height walls + adjacent attached stub wall
    v_off = _append_box_tris(lines, v_off, (0.0, 0.0, 31.2), (10.0, 0.5, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.0, 9.5, 31.2), (10.0, 10.0, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.0, 0.5, 31.2), (0.5, 9.5, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.5, 4.50, 31.2), (3.5, 4.90, 35.2), "concrete_white_-44", skip_top=True)
    # Full-height jamb post at x=[0.5..0.75] split at z=34.80 so upper fin shares vertices with main building component
    v_off = _append_box_tris(lines, v_off, (0.5, 3.80, 31.2), (0.75, 4.00, 34.80), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.5, 3.80, 34.80), (0.75, 4.00, 35.20), "concrete_white_-44", skip_top=True)
    # Single vertical overhanging corridor fin ONLY at z=[34.80..35.20] (within 0.50m morph reach of stub, NO wall at z_deep=34.65 along x=[0.75..3.5])
    lines.append("usemtl concrete_white_-44")
    for vx, vy, vz in ((0.75, 4.00, 34.80), (3.5, 4.00, 34.80), (3.5, 4.00, 35.20), (0.75, 4.00, 35.20)):
        lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
    lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
    lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
    v_off += 4

    src = tmp_path / "overhang_in.obj"
    dst = tmp_path / "overhang_out.obj"
    glb = tmp_path / "overhang_out.glb"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=31.2,
            strip_roof_z=35.2,
            cap_walls_z=35.2,
            seal_floor_plinths=False,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    verts: list[tuple[float, float, float]] = []
    overhang_tris = 0
    cur_grp = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f ") and cur_grp == "g wall_top_caps":
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            cx = sum(verts[i][0] for i in idx) / 3.0
            cy = sum(verts[i][1] for i in idx) / 3.0
            if 0.55 <= cx <= 3.45 and 4.02 <= cy <= 4.33:
                overhang_tris += 1
    assert overhang_tris == 0

    _zup_obj_to_yup_glb(dst, glb)
    res = audit_studio_glb_solidity(glb, floor_y=31.2, ceiling_h=4.0)
    assert res["unsupported_top_cap_overhang_m2"] <= 0.50
    assert res["passed"] is True


def test_uniform_white_top_caps_solid_white_on_mixed_green_white_wall_preserves_sides_and_sloped_canopy(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_white_-44\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-44.png\n"
        "newmtl concrete_green_-119\nKd 0.05 0.25 0.1\nmap_Kd textures/minecraft_concrete_green_-119.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1
    v_off = _append_box_tris(lines, v_off, (-2.0, -2.0, 30.2), (14.0, 14.0, 31.2), "concrete_white_-44")
    # Enclosed outer walls: half white, half dark green at cap_z=35.2, plus an explicit flat green cap to override
    v_off = _append_box_tris(lines, v_off, (0.0, 0.0, 31.2), (12.0, 0.4, 35.2), "concrete_green_-119", skip_top=False)
    v_off = _append_box_tris(lines, v_off, (0.0, 11.6, 31.2), (12.0, 12.0, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.0, 0.4, 31.2), (0.4, 11.6, 35.2), "concrete_green_-119", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (11.6, 0.4, 31.2), (12.0, 11.6, 35.2), "concrete_white_-44", skip_top=True)
    # Mixed white/green interior column (x=4..5, y=4..5)
    v_off = _append_box_tris(lines, v_off, (4.0, 4.0, 31.2), (4.5, 5.0, 35.2), "concrete_green_-119", skip_top=False)
    v_off = _append_box_tris(lines, v_off, (4.5, 4.0, 31.2), (5.0, 5.0, 35.2), "concrete_white_-44", skip_top=False)
    # Sloped exterior dark-green canopy attaching to wall top (y=-0.8 -> 0.0, z=34.80 -> 35.20, outward +Z normal)
    lines.append("usemtl concrete_green_-119")
    for vx, vy, vz in ((2.0, -0.8, 34.80), (8.0, -0.8, 34.80), (8.0, 0.0, 35.20), (2.0, 0.0, 35.20)):
        lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
    lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
    lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
    v_off += 4

    src = tmp_path / "uni_in.obj"
    dst = tmp_path / "uni_out.obj"
    glb = tmp_path / "uni_out.glb"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=31.2,
            strip_roof_z=35.2,
            cap_walls_z=35.2,
            uniform_white_top_caps=True,
            seal_floor_plinths=True,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    verts: list[tuple[float, float, float]] = []
    cur_mtl = ""
    flat_cap_green = 0
    flat_cap_white = 0
    green_side_tris = 0
    sloped_canopy_green = 0
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split()[1]
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            p0, p1, p2 = [np.array(verts[i]) for i in idx]
            cr = np.cross(p1 - p0, p2 - p0)
            ln_c = float(np.linalg.norm(cr))
            if ln_c <= 1e-9:
                continue
            nz = float(cr[2] / ln_c)
            zm = float((p0[2] + p1[2] + p2[2]) / 3.0)
            my = float((p0[1] + p1[1] + p2[1]) / 3.0)
            if nz > 0.90 and abs(zm - 35.2) <= 0.04:
                if "green" in cur_mtl:
                    flat_cap_green += 1
                elif "white" in cur_mtl:
                    flat_cap_white += 1
            elif abs(nz) < 0.25 and "green" in cur_mtl:
                green_side_tris += 1
            elif 0.70 < nz < 0.95 and my < 0.0 and "green" in cur_mtl:
                sloped_canopy_green += 1

    assert flat_cap_green == 0
    assert flat_cap_white > 0
    assert green_side_tris > 0
    assert sloped_canopy_green == 2

    _zup_obj_to_yup_glb(dst, glb)
    res = audit_studio_glb_solidity(glb, floor_y=31.2, ceiling_h=4.0)
    assert res["passed"] is True


def test_smooth_underside_slab_removes_hanging_stubs_and_fills_ceiling_holes(tmp_path: Path) -> None:
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_white_-44\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-44.png\n"
        "newmtl concrete_white_-146\nKd 0.85 0.85 0.85\nmap_Kd textures/minecraft_concrete_white_-146.png\n"
        "newmtl ltcolored0_-54\nKd 0.95 0.95 0.95\nmap_Kd textures/littletiles_ltcolored0_-54.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1
    # Walkable floor strips around a 0.8m x 0.8m (< 2.0 m^2) non-stairwell interior ceiling cutout at [4.0..4.8, 4.0..4.8]
    v_off = _append_box_tris(lines, v_off, (0.0, 0.0, 30.2), (12.0, 4.0, 31.2), "concrete_white_-146")
    v_off = _append_box_tris(lines, v_off, (0.0, 4.8, 30.2), (12.0, 12.0, 31.2), "concrete_white_-146")
    v_off = _append_box_tris(lines, v_off, (0.0, 4.0, 30.2), (4.0, 4.8, 31.2), "concrete_white_-146")
    v_off = _append_box_tris(lines, v_off, (4.8, 4.0, 30.2), (12.0, 4.8, 31.2), "concrete_white_-146")
    # Hanging sub-floor column stub below z_bot=30.2 down to z=29.5
    v_off = _append_box_tris(lines, v_off, (6.0, 6.0, 29.5), (6.5, 6.5, 31.2), "concrete_white_-146")
    # Ceiling fluorescent light fixture box inside slab cavity (z=30.5..30.9)
    v_off = _append_box_tris(lines, v_off, (8.0, 8.0, 30.5), (9.5, 9.0, 30.9), "ltcolored0_-54")
    # Outer perimeter walls
    v_off = _append_box_tris(lines, v_off, (0.0, 0.0, 31.2), (12.0, 0.4, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.0, 11.6, 31.2), (12.0, 12.0, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.0, 0.4, 31.2), (0.4, 11.6, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (11.6, 0.4, 31.2), (12.0, 11.6, 35.2), "concrete_white_-44", skip_top=True)

    src = tmp_path / "sub_in.obj"
    dst = tmp_path / "sub_out.obj"
    glb = tmp_path / "sub_out.glb"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=31.2,
            strip_roof_z=35.2,
            cap_walls_z=35.2,
            smooth_underside_slab=True,
            underside_slab_depth_m=1.0,
            seal_floor_plinths=True,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    verts: list[tuple[float, float, float]] = []
    cur_mtl = ""
    min_z_all = 999.0
    lt_below_floor = 0
    sub_int_verts = 0
    bot_polys: list[Polygon] = []
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            z_v = float(p[3])
            verts.append((float(p[1]), float(p[2]), z_v))
            min_z_all = min(min_z_all, z_v)
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split()[1]
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            p0, p1, p2 = [np.array(verts[i]) for i in idx]
            cr = np.cross(p1 - p0, p2 - p0)
            ln_c = float(np.linalg.norm(cr))
            if ln_c <= 1e-9:
                continue
            nz = float(cr[2] / ln_c)
            zm = float((p0[2] + p1[2] + p2[2]) / 3.0)
            mx = float((p0[0] + p1[0] + p2[0]) / 3.0)
            my = float((p0[1] + p1[1] + p2[1]) / 3.0)
            if "ltcolored0" in cur_mtl and zm < 31.15:
                lt_below_floor += 1
            if abs(nz) < 0.35 and zm < 31.15 and 0.4 < mx < 11.6 and 0.4 < my < 11.6:
                sub_int_verts += 1
            if nz < -0.70 and abs(zm - 30.2) <= 0.05:
                tp = Polygon([(p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])])
                if tp.is_valid and tp.area > 1e-5:
                    bot_polys.append(tp)

    assert min_z_all >= 30.19
    assert lt_below_floor == 0
    assert sub_int_verts == 0
    bot_u = unary_union(bot_polys).buffer(0)
    assert bot_u.geom_type == "Polygon"
    assert len(list(bot_u.interiors)) == 0
    assert bot_u.area >= 143.0

    _zup_obj_to_yup_glb(dst, glb)
    res = audit_studio_glb_solidity(glb, floor_y=31.2, ceiling_h=4.0)
    assert res["passed"] is True


def test_smooth_underside_slab_preserves_exterior_rim_and_open_stairwell(tmp_path: Path) -> None:
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_white_-44\nKd 0.9 0.9 0.9\nmap_Kd textures/minecraft_concrete_white_-44.png\n"
        "newmtl quartz_block_side_-86\nKd 0.85 0.80 0.70\nmap_Kd textures/minecraft_quartz_block_side_-86.png\n"
        "newmtl quartz_block_top_-23\nKd 0.85 0.80 0.70\nmap_Kd textures/mumi_minecraft_quartz_block_top_-23.png\n",
        encoding="utf-8",
    )
    lines = ["mtllib m.mtl"]
    v_off = 1
    # Ring floor around a genuine 3.0m x 3.0m (9.0 m^2) stairwell void at [4.0..7.0, 4.0..7.0], depth=0.5m (z=30.7..31.2)
    v_off = _append_box_tris(lines, v_off, (0.0, 0.0, 30.7), (12.0, 4.0, 31.2), "quartz_block_side_-86")
    v_off = _append_box_tris(lines, v_off, (0.0, 7.0, 30.7), (12.0, 12.0, 31.2), "quartz_block_side_-86")
    v_off = _append_box_tris(lines, v_off, (0.0, 4.0, 30.7), (4.0, 7.0, 31.2), "quartz_block_side_-86")
    v_off = _append_box_tris(lines, v_off, (7.0, 4.0, 30.7), (12.0, 7.0, 31.2), "quartz_block_side_-86")
    # Walkable quartz floor top at z=31.2 around the stairwell
    for x0, y0, x1, y1 in ((0.0, 0.0, 12.0, 4.0), (0.0, 7.0, 12.0, 12.0), (0.0, 4.0, 4.0, 7.0), (7.0, 4.0, 12.0, 7.0)):
        lines.append("usemtl quartz_block_top_-23")
        for vx, vy, vz in ((x0, y0, 31.2), (x1, y0, 31.2), (x1, y1, 31.2), (x0, y1, 31.2)):
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"f {v_off} {v_off + 1} {v_off + 2}")
        lines.append(f"f {v_off} {v_off + 2} {v_off + 3}")
        v_off += 4
    # Descending stair treads connected to stairwell rim inside open stairwell [4.0..7.0, 4.0..7.0] above z_bot=30.70
    v_off = _append_box_tris(lines, v_off, (4.0, 4.0, 30.88), (5.5, 7.0, 31.02), "quartz_block_top_-23")
    v_off = _append_box_tris(lines, v_off, (5.5, 4.0, 30.75), (7.0, 7.0, 30.88), "quartz_block_top_-23")
    # Outer walls
    v_off = _append_box_tris(lines, v_off, (0.0, 0.0, 31.2), (12.0, 0.4, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.0, 11.6, 31.2), (12.0, 12.0, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (0.0, 0.4, 31.2), (0.4, 11.6, 35.2), "concrete_white_-44", skip_top=True)
    v_off = _append_box_tris(lines, v_off, (11.6, 0.4, 31.2), (12.0, 11.6, 35.2), "concrete_white_-44", skip_top=True)

    src = tmp_path / "stair_sub_in.obj"
    dst = tmp_path / "stair_sub_out.obj"
    glb = tmp_path / "stair_sub_out.glb"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=31.2,
            strip_roof_z=35.2,
            cap_walls_z=35.2,
            smooth_underside_slab=True,
            underside_slab_depth_m=0.5,
            seal_floor_plinths=True,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    verts: list[tuple[float, float, float]] = []
    cur_mtl = ""
    cur_grp = ""
    qside_rim_cnt = 0
    sub_tread_cnt = 0
    bot_polys: list[Polygon] = []
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split()[1]
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            p0, p1, p2 = [np.array(verts[i]) for i in idx]
            cr = np.cross(p1 - p0, p2 - p0)
            ln_c = float(np.linalg.norm(cr))
            if ln_c <= 1e-9:
                continue
            nz = float(cr[2] / ln_c)
            zm = float((p0[2] + p1[2] + p2[2]) / 3.0)
            if abs(nz) < 0.25 and "quartz_block_side" in cur_mtl and 30.65 <= zm <= 31.25:
                qside_rim_cnt += 1
            if nz > 0.70 and "quartz_block_top" in cur_mtl and 30.65 <= zm <= 31.05:
                sub_tread_cnt += 1
            if cur_grp == "g smooth_underside_slab" and nz < -0.70:
                tp = Polygon([(p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])])
                if tp.is_valid and tp.area > 1e-5:
                    bot_polys.append(tp)

    assert qside_rim_cnt >= 8
    assert sub_tread_cnt >= 4
    bot_u = unary_union(bot_polys).buffer(0)
    assert not bot_u.covers(Point(5.5, 5.5))

    _zup_obj_to_yup_glb(dst, glb)
    res = audit_studio_glb_solidity(glb, floor_y=31.2, ceiling_h=4.0)
    assert res["passed"] is True


def test_detect_floating_detached_includes_z_extrema_for_grounded_railing() -> None:
    """Grounded railings with few base-post faces and dense elevated bars must not be flagged."""
    from engine.fixes.floor_rebuild import detect_floating_detached_faces

    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []

    def add_quad(p0, p1, p2, p3):
        b = len(verts)
        verts.extend([p0, p1, p2, p3])
        faces.extend([(b, b + 1, b + 2), (b, b + 2, b + 3)])

    def make_railing(z_lift: float) -> tuple[np.ndarray, np.ndarray]:
        verts.clear()
        faces.clear()
        add_quad((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 10.0, 0.0), (0.0, 10.0, 0.0))
        add_quad((2.0, 2.0, 0.13 + z_lift), (2.1, 2.0, 0.13 + z_lift), (2.1, 2.0, 0.88 + z_lift), (2.0, 2.0, 0.88 + z_lift))
        add_quad((2.0, 2.0, z_lift), (2.1, 2.0, z_lift), (2.1, 2.0, 0.13 + z_lift), (2.0, 2.0, 0.13 + z_lift))
        for i in range(1, 40):
            x0 = 2.0 + i * 0.1
            add_quad((x0, 2.0, 0.13 + z_lift), (x0 + 0.1, 2.0, 0.13 + z_lift), (x0 + 0.1, 2.0, 0.88 + z_lift), (x0, 2.0, 0.88 + z_lift))
        return np.array(verts, dtype=np.float64), np.array(faces, dtype=np.int64)

    pos_g, fv_g = make_railing(0.0)
    mask_g, items_g = detect_floating_detached_faces(pos_g, fv_g)
    assert items_g == [] and not bool(mask_g.any())

    pos_f, fv_f = make_railing(0.12)
    mask_f, items_f = detect_floating_detached_faces(pos_f, fv_f)
    assert len(items_f) == 1 and bool(mask_f.any())


def test_smooth_underside_slab_closes_raw_bot_notches_strips_perimeter_stubs_and_smooths_split_deck(tmp_path: Path) -> None:
    """Smooth underside must close raw_bot wall overhangs, strip perimeter stubs, keep quartz fascia, and smooth split-level upper decks."""
    from PIL import Image
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    mtl = tmp_path / "materials.mtl"
    for name in ("concrete_white_-146", "concrete_white_-147", "quartz_block_side_-86", "quartz_block_top_-86"):
        Image.new("RGB", (4, 4), (200, 200, 200) if "147" not in name else (20, 70, 35)).save(tmp_path / f"{name}.png")
    mtl.write_text(
        "\n".join(
            [
                f"newmtl {name}\nKa 1 1 1\nKd 1 1 1\nmap_Kd {name}.png\n"
                for name in ("concrete_white_-146", "concrete_white_-147", "quartz_block_side_-86", "quartz_block_top_-86")
            ]
        ),
        encoding="utf-8",
    )

    lines = ["mtllib materials.mtl"]
    v_i = 1
    fz = 36.2

    def emit_quad(mtl_name: str, p0, p1, p2, p3):
        nonlocal v_i
        lines.append(f"usemtl {mtl_name}")
        for p in (p0, p1, p2, p3):
            lines.append(f"v {p[0]} {p[1]} {p[2]}")
        lines.append(f"f {v_i} {v_i + 1} {v_i + 2}")
        lines.append(f"f {v_i} {v_i + 2} {v_i + 3}")
        v_i += 4

    def emit_box(mtl_name: str, x0, x1, y0, y1, z0, z1):
        emit_quad(mtl_name, (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))
        emit_quad(mtl_name, (x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0))
        emit_quad(mtl_name, (x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1))
        emit_quad(mtl_name, (x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1))
        emit_quad(mtl_name, (x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1))
        emit_quad(mtl_name, (x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1))

    # Main floor at fz=36.2 (10x10 m -> 100 m2), plus exterior wall overhang raw_bot +0.5m along x=-0.5..0.0 (nz=-1)
    emit_box("concrete_white_-146", 0.0, 10.0, 0.0, 10.0, fz - 1.0, fz)
    emit_quad("concrete_white_-146", (-0.5, 4.0, fz - 0.5), (0.0, 4.0, fz - 0.5), (0.0, 0.0, fz - 0.5), (-0.5, 0.0, fz - 0.5))
    # Exterior wall above overhang
    emit_box("concrete_white_-147", -0.5, 0.0, 0.0, 10.0, fz, fz + 4.0)
    # Interior sub-floor green stub at x=8.50 (inside 0.45m interior -> must be stripped) & exterior green facade at x=9.95 + stone fascia at x=-0.50 (both preserved)
    emit_quad("concrete_white_-147", (8.50, 1.0, fz - 0.6), (8.50, 3.0, fz - 0.6), (8.50, 3.0, fz), (8.50, 1.0, fz))
    emit_quad("concrete_white_-147", (9.95, 0.0, fz - 0.6), (9.95, 2.0, fz - 0.6), (9.95, 2.0, fz), (9.95, 0.0, fz))
    emit_quad("quartz_block_side_-86", (-0.50, 5.0, fz - 0.5), (-0.50, 8.0, fz - 0.5), (-0.50, 8.0, fz), (-0.50, 5.0, fz))

    # Split-level east deck at fz+1.25 (x=10.5..20.5, y=0..9 -> 90 m2) with hanging white ribs below fz+1.0,
    # exterior-exposed cantilever wall at y=5.0 (+Y outward -> preserved) occluding interior y=4.0 (+Y -> stripped),
    # 0.50m-recessed exterior facade at x=20.0 (preserved below z_deck), + full-height outer facade wall at x=20.5
    emit_box("quartz_block_top_-86", 10.5, 20.5, 0.0, 9.0, fz + 1.0, fz + 1.25)
    emit_box("concrete_white_-146", 12.0, 18.0, 2.0, 2.4, fz, fz + 0.9)
    emit_quad("concrete_white_-146", (16.0, 5.0, fz - 1.0), (14.0, 5.0, fz - 1.0), (14.0, 5.0, fz + 1.0), (16.0, 5.0, fz + 1.0))
    emit_quad("concrete_white_-146", (16.0, 4.0, fz - 1.0), (14.0, 4.0, fz - 1.0), (14.0, 4.0, fz + 1.0), (16.0, 4.0, fz + 1.0))
    emit_quad("concrete_white_-147", (20.0, 1.0, fz), (20.0, 4.0, fz), (20.0, 4.0, fz + 2.0), (20.0, 1.0, fz + 2.0))
    emit_quad("concrete_white_-147", (20.5, 0.0, fz - 1.0), (20.5, 4.0, fz - 1.0), (20.5, 4.0, fz + 4.0), (20.5, 0.0, fz + 4.0))

    src = tmp_path / "split_raw.obj"
    dst = tmp_path / "split_pol.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=fz,
            cap_walls_z=fz + 4.0,
            smooth_underside_slab=True,
            underside_slab_depth_m=1.0,
            seal_floor_plinths=True,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    verts: list[tuple[float, float, float]] = []
    cur_mtl = ""
    cur_grp = ""
    int_green_sub = 0
    ext_green_kept = 0
    qside_kept = 0
    main_bot_polys: list[Polygon] = []
    deck_bot_polys: list[Polygon] = []
    rib_below_deck = 0
    deck_outer_low = 0
    deck_recessed_low = 0
    deck_exposed_cantilever_kept = 0
    deck_occluded_int_stripped = 0
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split()[1]
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            pts = [np.array(verts[i]) for i in idx]
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            lnc = float(np.linalg.norm(cr))
            if lnc <= 1e-9:
                continue
            nz = float(cr[2] / lnc)
            zm = float(sum(p[2] for p in pts) / 3.0)
            xm = float(sum(p[0] for p in pts) / 3.0)
            zmin_f = min(p[2] for p in pts)
            zmax_f = max(p[2] for p in pts)
            if "147" in cur_mtl and zmax_f <= fz + 0.02 and zmin_f < fz - 0.1 and xm < 10.2:
                if abs(xm - 8.50) < 0.1:
                    int_green_sub += 1
                elif abs(xm - 9.95) < 0.1:
                    ext_green_kept += 1
            if "147" in cur_mtl and abs(xm - 20.5) < 0.05 and zmin_f < fz:
                deck_outer_low += 1
            if "147" in cur_mtl and abs(xm - 20.0) < 0.05 and zmin_f < (fz + 0.2):
                deck_recessed_low += 1
            if "quartz_block_side" in cur_mtl and fz - 0.6 <= zm <= fz + 0.05:
                qside_kept += 1
            if cur_grp == "g smooth_underside_slab" and nz < -0.70:
                tp = Polygon([(pts[0][0], pts[0][1]), (pts[1][0], pts[1][1]), (pts[2][0], pts[2][1])])
                if tp.is_valid and tp.area > 1e-5:
                    if abs(zm - (fz - 1.0)) <= 0.05:
                        main_bot_polys.append(tp)
                    elif abs(zm - (fz + 1.0)) <= 0.05:
                        deck_bot_polys.append(tp)
            if 11.5 <= xm <= 19.5 and zmax_f <= fz + 0.95:
                rib_below_deck += 1
            ym = float(sum(p[1] for p in pts) / 3.0)
            if 13.5 <= xm <= 16.5 and abs(nz) < 0.2 and zmin_f < fz + 0.2:
                if abs(ym - 5.0) < 0.1:
                    deck_exposed_cantilever_kept += 1
                elif abs(ym - 4.0) < 0.1:
                    deck_occluded_int_stripped += 1

    assert int_green_sub == 0
    assert ext_green_kept >= 2
    assert deck_outer_low >= 2
    assert deck_recessed_low >= 2
    assert deck_exposed_cantilever_kept >= 2
    assert deck_occluded_int_stripped == 0
    assert qside_kept >= 2
    assert main_bot_polys and unary_union(main_bot_polys).buffer(0).covers(Point(-0.25, 2.0))
    assert deck_bot_polys and unary_union(deck_bot_polys).buffer(0).covers(Point(15.0, 4.5))
    assert rib_below_deck == 0


def test_uniform_white_top_caps_preserves_raw_caps_over_raised_tiled_floor(tmp_path: Path) -> None:
    """Raw wall/column top caps sitting over raised tiled floors must not be carved out into pits or slits."""
    from PIL import Image
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    mtl = tmp_path / "materials.mtl"
    for name in ("concrete_white_-146", "concrete_white_-147", "quartz_block_top_-86"):
        Image.new("RGB", (4, 4), (210, 210, 210) if "147" not in name else (20, 70, 35)).save(tmp_path / f"{name}.png")
    mtl.write_text(
        "\n".join(
            f"newmtl {n}\nKa 1 1 1\nKd 1 1 1\nmap_Kd {n}.png\n"
            for n in ("concrete_white_-146", "concrete_white_-147", "quartz_block_top_-86")
        ),
        encoding="utf-8",
    )
    lines = ["mtllib materials.mtl"]
    v_i = 1
    fz = 31.2
    cap_z = 35.2

    def emit_quad(mtl_name: str, p0, p1, p2, p3):
        nonlocal v_i
        lines.append(f"usemtl {mtl_name}")
        for p in (p0, p1, p2, p3):
            lines.append(f"v {p[0]} {p[1]} {p[2]}")
        lines.append(f"f {v_i} {v_i + 1} {v_i + 2}")
        lines.append(f"f {v_i} {v_i + 2} {v_i + 3}")
        v_i += 4

    def emit_box(mtl_name: str, x0, x1, y0, y1, z0, z1):
        emit_quad(mtl_name, (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))
        emit_quad(mtl_name, (x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0))
        emit_quad(mtl_name, (x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1))
        emit_quad(mtl_name, (x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1))
        emit_quad(mtl_name, (x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1))
        emit_quad(mtl_name, (x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1))

    # Base slab + continuous raised tiled terrace at z=33.95 spanning under walls and columns
    emit_box("concrete_white_-146", 0.0, 12.0, 0.0, 12.0, fz - 1.0, fz)
    emit_box("quartz_block_top_-86", 0.5, 11.5, 0.5, 11.5, fz, 33.95)
    # Thick hollow exterior wall with raw cap at cap_z=35.2 + solid column [4.0..5.0, 4.0..5.0] + 1.8x1.8m corner pier [8.5..10.3, 8.5..10.3]
    emit_box("concrete_white_-147", 1.0, 7.0, 1.0, 2.0, 33.95, cap_z)
    emit_box("concrete_white_-147", 4.0, 5.0, 4.0, 5.0, 33.95, cap_z)
    emit_box("concrete_white_-147", 8.5, 10.3, 8.5, 10.3, 33.95, cap_z)

    src = tmp_path / "raised_cap_in.obj"
    dst = tmp_path / "raised_cap_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")
    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=fz,
            cap_walls_z=cap_z,
            uniform_white_top_caps=True,
            smooth_underside_slab=True,
            underside_slab_depth_m=1.0,
            seal_floor_plinths=True,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    verts: list[tuple[float, float, float]] = []
    cap_polys: list[Polygon] = []
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            pts = [np.array(verts[i]) for i in idx]
            cr = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            lnc = float(np.linalg.norm(cr))
            if lnc > 1e-9 and (cr[2] / lnc) > 0.70 and abs(sum(p[2] for p in pts) / 3.0 - cap_z) <= 0.08:
                pg = Polygon([(pts[0][0], pts[0][1]), (pts[1][0], pts[1][1]), (pts[2][0], pts[2][1])])
                if pg.is_valid and pg.area > 1e-6:
                    cap_polys.append(pg)
    cap_u = unary_union(cap_polys).buffer(0)
    expected = unary_union([
        Polygon([(1.0, 1.0), (7.0, 1.0), (7.0, 2.0), (1.0, 2.0)]),
        Polygon([(4.0, 4.0), (5.0, 4.0), (5.0, 5.0), (4.0, 5.0)]),
        Polygon([(8.5, 8.5), (10.3, 8.5), (10.3, 10.3), (8.5, 10.3)]),
    ])
    assert expected.difference(cap_u.buffer(0.01)).area < 0.05


def test_smooth_underside_preserves_exterior_facade_and_avoids_overhang_boxes(tmp_path: Path) -> None:
    """Exterior stone/green/ltcolored cladding below floor_z must stay intact without hollow underside overhang boxes."""
    from PIL import Image
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    mtl = tmp_path / "materials.mtl"
    for name in ("concrete_white_-146", "concrete_white_-147", "quartz_block_side_-86", "quartz_block_top_-86", "littletiles_ltcolored0_-54"):
        Image.new("RGB", (4, 4), (210, 210, 210) if "147" not in name else (20, 70, 35)).save(tmp_path / f"{name}.png")
    mtl.write_text(
        "\n".join(
            f"newmtl {n}\nKa 1 1 1\nKd 1 1 1\nmap_Kd {n}.png\n"
            for n in ("concrete_white_-146", "concrete_white_-147", "quartz_block_side_-86", "quartz_block_top_-86", "littletiles_ltcolored0_-54")
        ),
        encoding="utf-8",
    )
    lines = ["mtllib materials.mtl"]
    v_i = 1
    fz = 56.2

    def emit_quad(mtl_name: str, p0, p1, p2, p3):
        nonlocal v_i
        lines.append(f"usemtl {mtl_name}")
        for p in (p0, p1, p2, p3):
            lines.append(f"v {p[0]} {p[1]} {p[2]}")
        lines.append(f"f {v_i} {v_i + 1} {v_i + 2}")
        lines.append(f"f {v_i} {v_i + 2} {v_i + 3}")
        v_i += 4

    def emit_box(mtl_name: str, x0, x1, y0, y1, z0, z1):
        emit_quad(mtl_name, (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))
        emit_quad(mtl_name, (x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0))
        emit_quad(mtl_name, (x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1))
        emit_quad(mtl_name, (x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1))
        emit_quad(mtl_name, (x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1))
        emit_quad(mtl_name, (x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1))

    # Main 10x10 tiled floor slab + full-height wall so cap_walls_z builds raw_cap + full exterior facades [fz-1.0..fz] + overhanging canopy at x=[-3..0, 2..5]
    emit_box("quartz_block_top_-86", 0.0, 10.0, 0.0, 10.0, fz - 0.1, fz)
    emit_box("concrete_white_-146", 0.0, 0.5, 0.0, 10.0, fz, fz + 4.0)
    emit_quad("concrete_white_-146", (0.0, 10.0, fz - 1.0), (10.0, 10.0, fz - 1.0), (10.0, 0.0, fz - 1.0), (0.0, 0.0, fz - 1.0))
    emit_quad("concrete_white_-147", (10.0, 2.0, fz - 1.0), (10.0, 6.0, fz - 1.0), (10.0, 6.0, fz), (10.0, 2.0, fz))
    emit_quad("littletiles_ltcolored0_-54", (10.0, 6.0, fz - 1.0), (10.0, 10.0, fz - 1.0), (10.0, 10.0, fz), (10.0, 6.0, fz))
    emit_quad("quartz_block_side_-86", (10.0, 0.0, fz - 1.0), (10.0, 2.0, fz - 1.0), (10.0, 2.0, fz), (10.0, 0.0, fz))
    # Interior ceiling light box below floor_z (x=4..6, y=4..6) -> must be removed
    emit_box("littletiles_ltcolored0_-54", 4.0, 6.0, 4.0, 6.0, fz - 0.6, fz - 0.06)
    # Overhanging exterior sloped canopy sticking out x=-3.0..0.0 -> must NOT get an underside slab/rim box
    emit_box("concrete_white_-147", -3.0, 0.0, 2.0, 5.0, fz - 0.05, fz + 0.8)

    src = tmp_path / "facade_canopy_in.obj"
    dst = tmp_path / "facade_canopy_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")
    st_out = polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=fz,
            cap_walls_z=fz + 4.0,
            smooth_underside_slab=True,
            underside_slab_depth_m=1.0,
            seal_floor_plinths=True,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )
    assert st_out.get("smooth_underside_slab_tris", 0) > 0

    verts: list[tuple[float, float, float]] = []
    cur_mtl = ""
    cur_grp = ""
    ext_green = ext_lt = ext_qside = int_lt = overhang_slab = rim_on_x10 = 0
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split()[1]
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            pts = [np.array(verts[i]) for i in idx]
            xm, ym, zm = float(sum(p[0] for p in pts) / 3.0), float(sum(p[1] for p in pts) / 3.0), float(sum(p[2] for p in pts) / 3.0)
            if abs(xm - 10.0) < 0.05 and zm < fz:
                if "147" in cur_mtl:
                    ext_green += 1
                elif "ltcolored0" in cur_mtl:
                    ext_lt += 1
                elif "quartz_block_side" in cur_mtl:
                    ext_qside += 1
                if cur_grp == "g smooth_underside_rim":
                    rim_on_x10 += 1
            if 4.0 <= xm <= 6.0 and 4.0 <= ym <= 6.0 and zm < fz - 0.05 and "ltcolored0" in cur_mtl:
                int_lt += 1
            if cur_grp == "g smooth_underside_slab" and xm < -0.5:
                overhang_slab += 1

    assert ext_green >= 2
    assert ext_lt >= 2
    assert ext_qside >= 2
    assert rim_on_x10 == 0
    assert int_lt == 0
    assert overhang_slab == 0


def test_cover_bays_vnotch_sliver_strip_and_sub_canopy_drop(tmp_path: Path) -> None:
    """Cover_bays seals open troughs, V-notches close cleanly, thin slivers strip, and sub-floor green canopy tips drop."""
    from PIL import Image
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    mtl = tmp_path / "materials.mtl"
    for name in ("concrete_white_-146", "concrete_white_-147", "quartz_block_top_-86"):
        Image.new("RGB", (4, 4), (210, 210, 210) if "147" not in name else (20, 70, 35)).save(tmp_path / f"{name}.png")
    mtl.write_text(
        "\n".join(
            f"newmtl {n}\nKa 1 1 1\nKd 1 1 1\nmap_Kd {n}.png\n"
            for n in ("concrete_white_-146", "concrete_white_-147", "quartz_block_top_-86")
        ),
        encoding="utf-8",
    )
    lines = ["mtllib materials.mtl"]
    v_i = 1
    fz = 31.2
    cap_z = 35.2

    def emit_quad(mtl_name: str, p0, p1, p2, p3):
        nonlocal v_i
        lines.append(f"usemtl {mtl_name}")
        for p in (p0, p1, p2, p3):
            lines.append(f"v {p[0]} {p[1]} {p[2]}")
        lines.append(f"f {v_i} {v_i + 1} {v_i + 2}")
        lines.append(f"f {v_i} {v_i + 2} {v_i + 3}")
        v_i += 4

    def emit_box(mtl_name: str, x0, x1, y0, y1, z0, z1):
        emit_quad(mtl_name, (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))
        emit_quad(mtl_name, (x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0))
        emit_quad(mtl_name, (x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1))
        emit_quad(mtl_name, (x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1))
        emit_quad(mtl_name, (x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1))
        emit_quad(mtl_name, (x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1))

    # Main floor [0..12, 0..10] with protruding 0.04m sliver finger [12.0..13.5, 4.00..4.04] at raw_bot
    emit_box("quartz_block_top_-86", 0.0, 12.0, 0.0, 10.0, fz - 0.1, fz)
    emit_quad("concrete_white_-146", (0.0, 10.0, fz - 1.0), (12.0, 10.0, fz - 1.0), (12.0, 0.0, fz - 1.0), (0.0, 0.0, fz - 1.0))
    emit_quad("concrete_white_-146", (12.0, 4.04, fz - 1.0), (13.5, 4.04, fz - 1.0), (13.5, 4.00, fz - 1.0), (12.0, 4.00, fz - 1.0))

    # Recessed trough at [1..4, 7..9] over tiled floor fz+0.5, bounded by solid walls around x=1..4, y=7..9
    emit_box("quartz_block_top_-86", 1.0, 4.0, 7.0, 9.0, fz, fz + 0.5)

    # Full-height wall [5..9, 2..3] with an acute concave V-notch cut out on y=2..3 at x=6.8..7.2
    emit_box("concrete_white_-147", 5.0, 9.0, 2.0, 3.0, fz, cap_z - 0.2)
    emit_quad("concrete_white_-146", (5.0, 2.0, cap_z), (6.8, 2.0, cap_z), (7.0, 2.7, cap_z), (5.0, 3.0, cap_z))
    emit_quad("concrete_white_-146", (7.0, 2.7, cap_z), (7.2, 2.0, cap_z), (9.0, 2.0, cap_z), (9.0, 3.0, cap_z))
    emit_quad("concrete_white_-146", (5.0, 3.0, cap_z), (7.0, 2.7, cap_z), (9.0, 3.0, cap_z), (9.0, 3.0, cap_z))

    # Sub-floor clipped dark-green canopy tip at x=[-1.2..0.0, 2..4], z=[fz-1.0..fz-0.4] -> must be removed
    emit_quad("concrete_white_-147", (-1.2, 2.0, fz - 1.0), (0.0, 2.0, fz - 0.4), (0.0, 4.0, fz - 0.4), (-1.2, 4.0, fz - 1.0))

    src = tmp_path / "bay_notch_canopy_in.obj"
    dst = tmp_path / "bay_notch_canopy_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")
    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=fz,
            cap_walls_z=cap_z,
            uniform_white_top_caps=True,
            smooth_underside_slab=True,
            underside_slab_depth_m=1.0,
            seal_floor_plinths=True,
            cover_bays=({"x_min": 1.0, "x_max": 4.0, "y_min": 7.0, "y_max": 9.0, "z_bottom": fz + 0.5, "z_top": cap_z},),
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    verts: list[tuple[float, float, float]] = []
    cur_grp = ""
    cur_mtl = ""
    cap_polys: list[Polygon] = []
    bay_walls = 0
    sliver_rim = 0
    sub_canopy = 0
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("usemtl "):
            cur_mtl = ln.split()[1]
        elif ln.startswith("f "):
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            pts = [verts[i] for i in idx]
            xm = sum(p[0] for p in pts) / 3.0
            ym = sum(p[1] for p in pts) / 3.0
            zm = sum(p[2] for p in pts) / 3.0
            if cur_grp == "g wall_top_caps":
                pg = Polygon([(p[0], p[1]) for p in pts])
                if pg.is_valid and pg.area > 1e-6:
                    cap_polys.append(pg)
            if cur_grp == "g wall_cover_bays":
                bay_walls += 1
            if cur_grp in ("g smooth_underside_rim", "g smooth_underside_slab") and xm > 12.1:
                sliver_rim += 1
            if "147" in cur_mtl and xm < -0.1 and 2.0 <= ym <= 4.0 and zm < fz - 0.15:
                sub_canopy += 1

    cap_u = unary_union(cap_polys).buffer(0)
    assert bay_walls >= 8
    assert cap_u.covers(Point(2.5, 8.0))
    assert cap_u.covers(Point(7.0, 2.25))
    assert sliver_rim == 0
    assert sub_canopy == 0

    from shapely.geometry import box as sbox
    from engine.fixes.structural_solidifier import seal_floor_level_column_and_wall_plinths

    floor_poly = sbox(0.0, 0.0, 10.0, 10.0).difference(sbox(3.0, 3.0, 4.0, 4.0)).buffer(0)
    needle_cap = unary_union([sbox(3.0, 3.0, 4.0, 4.0), sbox(4.0, 3.50, 4.35, 3.52)]).buffer(0)
    plinth_poly, plinth_tris = seal_floor_level_column_and_wall_plinths(needle_cap, floor_poly, None, fz)
    assert plinth_poly is not None and not plinth_poly.is_empty
    assert plinth_poly.covers(Point(3.5, 3.5))
    assert not plinth_poly.intersects(sbox(4.02, 3.45, 4.35, 3.55))
    assert len(plinth_tris) > 0


def test_sloped_walkable_ramp_excluded_from_floor_plinths(tmp_path: Path) -> None:
    """Sloped walkable ramps descending from floor_z under an overhead cap must never be bridged by column_floor_plinths."""
    from PIL import Image
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    mtl = tmp_path / "materials.mtl"
    for name in ("concrete_white_-146", "quartz_block_top_-86"):
        Image.new("RGB", (4, 4), (210, 210, 210)).save(tmp_path / f"{name}.png")
    mtl.write_text(
        "\n".join(f"newmtl {n}\nKa 1 1 1\nKd 1 1 1\nmap_Kd {n}.png\n" for n in ("concrete_white_-146", "quartz_block_top_-86")),
        encoding="utf-8",
    )
    lines = ["mtllib materials.mtl"]
    v_i = 1
    fz = 49.2
    cap_z = 54.2

    def emit_quad(mtl_name: str, p0, p1, p2, p3):
        nonlocal v_i
        lines.append(f"usemtl {mtl_name}")
        for p in (p0, p1, p2, p3):
            lines.append(f"v {p[0]} {p[1]} {p[2]}")
        lines.append(f"f {v_i} {v_i + 1} {v_i + 2}")
        lines.append(f"f {v_i} {v_i + 2} {v_i + 3}")
        v_i += 4

    # Surrounding floor slab [0..10, 0..10] with ramp void at x[3..6], y[2..7]
    emit_quad("quartz_block_top_-86", (0.0, 0.0, fz), (3.0, 0.0, fz), (3.0, 10.0, fz), (0.0, 10.0, fz))
    emit_quad("quartz_block_top_-86", (6.0, 0.0, fz), (10.0, 0.0, fz), (10.0, 10.0, fz), (6.0, 10.0, fz))
    emit_quad("quartz_block_top_-86", (3.0, 7.0, fz), (6.0, 7.0, fz), (6.0, 10.0, fz), (3.0, 10.0, fz))
    # Sloped ramp descending from (y=7, z=fz) down to (y=2, z=fz-1.0)
    emit_quad("quartz_block_top_-86", (3.0, 2.0, fz - 1.0), (6.0, 2.0, fz - 1.0), (6.0, 7.0, fz), (3.0, 7.0, fz))
    # Overhead ceiling + subfloor slab spanning over the ramp footprint x[3..6], y[2..7]
    emit_quad("concrete_white_-146", (2.5, 1.5, cap_z), (6.5, 1.5, cap_z), (6.5, 7.5, cap_z), (2.5, 7.5, cap_z))
    emit_quad("concrete_white_-146", (2.5, 7.5, fz - 1.0), (6.5, 7.5, fz - 1.0), (6.5, 1.5, fz - 1.0), (2.5, 1.5, fz - 1.0))

    src = tmp_path / "ramp_in.obj"
    dst = tmp_path / "ramp_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")
    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=fz,
            cap_walls_z=cap_z,
            seal_floor_plinths=True,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )
    verts: list[tuple[float, float, float]] = []
    cur_grp = ""
    ramp_plinth_tris = 0
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f ") and cur_grp == "g column_floor_plinths":
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            pts = [verts[i] for i in idx]
            xm = sum(p[0] for p in pts) / 3.0
            ym = sum(p[1] for p in pts) / 3.0
            if 3.05 <= xm <= 5.95 and 2.05 <= ym <= 6.95:
                ramp_plinth_tris += 1
    assert ramp_plinth_tris == 0


def test_thick_hollow_pier_capped_without_bridging_corridor(tmp_path: Path) -> None:
    """1.0m-2.0m outward-facing piers must cap solidly when uniform_white_top_caps=True, while adjacent 2.0m corridors remain open."""
    from PIL import Image
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    mtl = tmp_path / "materials.mtl"
    for name in ("concrete_white_-146", "quartz_block_top_-86"):
        Image.new("RGB", (4, 4), (210, 210, 210)).save(tmp_path / f"{name}.png")
    mtl.write_text(
        "\n".join(f"newmtl {n}\nKa 1 1 1\nKd 1 1 1\nmap_Kd {n}.png\n" for n in ("concrete_white_-146", "quartz_block_top_-86")),
        encoding="utf-8",
    )
    lines = ["mtllib materials.mtl"]
    v_i = 1
    fz = 49.2
    cap_z = 53.2

    def emit_quad(mtl_name: str, p0, p1, p2, p3):
        nonlocal v_i
        lines.append(f"usemtl {mtl_name}")
        for p in (p0, p1, p2, p3):
            lines.append(f"v {p[0]} {p[1]} {p[2]}")
        lines.append(f"f {v_i} {v_i + 1} {v_i + 2}")
        lines.append(f"f {v_i} {v_i + 2} {v_i + 3}")
        v_i += 4

    def emit_box_walls(x0: float, y0: float, x1: float, y1: float) -> None:
        # Outward-facing vertical box walls (no top cap!)
        emit_quad("concrete_white_-146", (x0, y0, fz), (x1, y0, fz), (x1, y0, cap_z), (x0, y0, cap_z))
        emit_quad("concrete_white_-146", (x1, y0, fz), (x1, y1, fz), (x1, y1, cap_z), (x1, y0, cap_z))
        emit_quad("concrete_white_-146", (x1, y1, fz), (x0, y1, fz), (x0, y1, cap_z), (x1, y1, cap_z))
        emit_quad("concrete_white_-146", (x0, y1, fz), (x0, y0, fz), (x0, y0, cap_z), (x0, y1, cap_z))

    # 2.0m x 2.0m hollow pier at x=[0..2], y=[0..2]
    emit_box_walls(0.0, 0.0, 2.0, 2.0)
    # Adjacent 2.0m-wide corridor x=[2..4], y=[0..6] bounded on the far side by thin wall x=[4..4.25], y=[0..6]
    emit_box_walls(4.0, 0.0, 4.25, 6.0)
    emit_quad("quartz_block_top_-86", (2.0, 0.0, fz), (4.0, 0.0, fz), (4.0, 6.0, fz), (2.0, 6.0, fz))

    src = tmp_path / "pier_in.obj"
    dst = tmp_path / "pier_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")
    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=fz,
            cap_walls_z=cap_z,
            uniform_white_top_caps=True,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )

    verts: list[tuple[float, float, float]] = []
    cap_polys: list[Polygon] = []
    cur_grp = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f ") and cur_grp == "g wall_top_caps":
            idx = [int(tok.split("/")[0]) - 1 for tok in ln.split()[1:4]]
            pg = Polygon([(verts[i][0], verts[i][1]) for i in idx])
            if pg.is_valid and pg.area > 1e-6:
                cap_polys.append(pg)
    cap_u = unary_union(cap_polys).buffer(0)
    assert cap_u.covers(Point(1.0, 1.0))
    assert not cap_u.covers(Point(3.0, 1.0))
    assert not cap_u.covers(Point(3.0, 3.0))


def test_strip_roof_z_removes_upward_quartz_block_bottom_ceiling_slivers(tmp_path: Path) -> None:
    """Stretched upward quartz_block_bottom ceiling slivers at strip_roof_z must be stripped while stair treads below are kept."""
    from PIL import Image
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    mtl = tmp_path / "materials.mtl"
    names = ("concrete_white_-146", "quartz_block_top_-86", "quartz_block_bottom_-37")
    for name in names:
        Image.new("RGB", (4, 4), (210, 210, 210)).save(tmp_path / f"{name}.png")
    mtl.write_text(
        "\n".join(f"newmtl {n}\nKa 1 1 1\nKd 1 1 1\nmap_Kd {n}.png\n" for n in names),
        encoding="utf-8",
    )
    lines = ["mtllib materials.mtl"]
    v_i = 1
    fz = 49.2
    cap_z = 53.2

    def emit_tri(mtl_name: str, p0, p1, p2):
        nonlocal v_i
        lines.append(f"usemtl {mtl_name}")
        for p in (p0, p1, p2):
            lines.append(f"v {p[0]} {p[1]} {p[2]}")
        lines.append(f"f {v_i} {v_i + 1} {v_i + 2}")
        v_i += 3

    # Floor + stair tread below strip_roof_z
    emit_tri("quartz_block_top_-86", (0.0, 0.0, fz), (6.0, 0.0, fz), (6.0, 6.0, fz))
    emit_tri("quartz_block_top_-86", (0.0, 0.0, fz), (6.0, 6.0, fz), (0.0, 6.0, fz))
    emit_tri("quartz_block_top_-86", (1.0, 1.0, 51.2), (3.0, 1.0, 51.2), (3.0, 2.0, 51.2))
    emit_tri("quartz_block_top_-86", (1.0, 1.0, 51.2), (3.0, 2.0, 51.2), (1.0, 2.0, 51.2))
    # Stretched upward quartz_block_bottom ceiling slivers at cap_z (area <= 2.5 m2)
    emit_tri("quartz_block_bottom_-37", (0.0, 0.0, cap_z), (10.0, 0.0, cap_z), (10.0, 0.4, cap_z))
    emit_tri("quartz_block_bottom_-37", (0.0, 0.0, cap_z), (10.0, 0.4, cap_z), (0.0, 0.4, cap_z))

    src = tmp_path / "roof_sliver_in.obj"
    dst = tmp_path / "roof_sliver_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")
    stats = polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=fz,
            strip_roof_z=cap_z,
            cap_walls_z=cap_z,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )
    assert stats["stripped_roof"] >= 2
    out_txt = dst.read_text(encoding="utf-8")
    cur_m = ""
    kept_bottom_at_cap = 0
    kept_top_treads = 0
    verts: list[tuple[float, float, float]] = []
    for ln in out_txt.splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("usemtl "):
            cur_m = ln.split()[1]
        elif ln.startswith("f "):
            idx = [int(t.split("/")[0]) - 1 for t in ln.split()[1:4]]
            zm = sum(verts[i][2] for i in idx) / 3.0
            if "quartz_block_bottom" in cur_m and abs(zm - cap_z) <= 0.1:
                kept_bottom_at_cap += 1
            if "quartz_block_top" in cur_m and abs(zm - 51.2) <= 0.1:
                kept_top_treads += 1
    assert kept_bottom_at_cap == 0
    assert kept_top_treads == 2


def test_absorbed_floating_cap_over_balcony_and_air_pruned_without_plinth_shadow(tmp_path: Path) -> None:
    """Pre-existing white overhangs over balconies/air must be pruned by cant_drop without leaving plinth shadows."""
    from PIL import Image
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    mtl = tmp_path / "materials.mtl"
    for name in ("concrete_white_-146", "quartz_block_top_-86"):
        Image.new("RGB", (4, 4), (210, 210, 210)).save(tmp_path / f"{name}.png")
    mtl.write_text(
        "\n".join(f"newmtl {n}\nKa 1 1 1\nKd 1 1 1\nmap_Kd {n}.png\n" for n in ("concrete_white_-146", "quartz_block_top_-86")),
        encoding="utf-8",
    )
    lines = ["mtllib materials.mtl"]
    v_i = 1
    fz = 49.2
    cap_z = 53.2

    def emit_quad(mtl_name: str, p0, p1, p2, p3):
        nonlocal v_i
        lines.append(f"usemtl {mtl_name}")
        for p in (p0, p1, p2, p3):
            lines.append(f"v {p[0]} {p[1]} {p[2]}")
        lines.append(f"f {v_i} {v_i + 1} {v_i + 2}")
        lines.append(f"f {v_i} {v_i + 2} {v_i + 3}")
        v_i += 4

    # Solid perimeter wall [0..8] x [0..0.4]
    for p0, p1, p2, p3 in [
        ((0.0, 0.0, fz), (8.0, 0.0, fz), (8.0, 0.0, cap_z), (0.0, 0.0, cap_z)),
        ((8.0, 0.0, fz), (8.0, 0.4, fz), (8.0, 0.4, cap_z), (8.0, 0.0, cap_z)),
        ((8.0, 0.4, fz), (0.0, 0.4, fz), (0.0, 0.4, cap_z), (8.0, 0.4, cap_z)),
        ((0.0, 0.4, fz), (0.0, 0.0, fz), (0.0, 0.0, cap_z), (0.0, 0.4, cap_z)),
    ]:
        emit_quad("concrete_white_-146", p0, p1, p2, p3)
    # Balcony floor [0..8] x [0.4..3.5] at floor_z + subfloor slab underneath so seal_floor_plinths triggers if cap survives
    emit_quad("quartz_block_top_-86", (0.0, 0.4, fz), (8.0, 0.4, fz), (8.0, 3.5, fz), (0.0, 3.5, fz))
    emit_quad("concrete_white_-146", (0.0, 4.5, fz - 1.0), (8.0, 4.5, fz - 1.0), (8.0, 0.0, fz - 1.0), (0.0, 0.0, fz - 1.0))
    # Pre-existing white floating overhangs: one over balcony [1..5]x[0.4..2.0], one over empty exterior air [1..5]x[4.8..6.2]
    emit_quad("concrete_white_-146", (1.0, 0.4, cap_z), (5.0, 0.4, cap_z), (5.0, 2.0, cap_z), (1.0, 2.0, cap_z))
    emit_quad("concrete_white_-146", (1.0, 4.8, cap_z), (5.0, 4.8, cap_z), (5.0, 6.2, cap_z), (1.0, 6.2, cap_z))

    src = tmp_path / "abs_over_in.obj"
    dst = tmp_path / "abs_over_out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")
    polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=fz,
            cap_walls_z=cap_z,
            uniform_white_top_caps=True,
            seal_floor_plinths=True,
            strip_stray_untex_teal=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
            fix_coplanar=False,
        ),
    )
    verts: list[tuple[float, float, float]] = []
    cap_polys: list[Polygon] = []
    plinth_polys: list[Polygon] = []
    cur_grp = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            cur_grp = ln.strip()
        elif ln.startswith("f "):
            idx = [int(t.split("/")[0]) - 1 for t in ln.split()[1:4]]
            pg = Polygon([(verts[i][0], verts[i][1]) for i in idx])
            if pg.is_valid and pg.area > 1e-6:
                if cur_grp == "g wall_top_caps":
                    cap_polys.append(pg)
                elif cur_grp == "g column_floor_plinths":
                    plinth_polys.append(pg)
    cap_u = unary_union(cap_polys).buffer(0)
    plinth_u = unary_union(plinth_polys).buffer(0) if plinth_polys else Polygon()
    assert cap_u.covers(Point(4.0, 0.2))
    assert not cap_u.covers(Point(3.0, 1.3))
    assert not cap_u.covers(Point(3.0, 5.5))
    assert not plinth_u.covers(Point(3.0, 1.3))





