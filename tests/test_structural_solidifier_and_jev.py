"""Unit tests for Engine v2 structural_solidifier + Jev per-floor building audit gate."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import numpy as np
from shapely.geometry import Polygon
import trimesh

_WORKTREE = Path(__file__).resolve().parents[1]
if str(_WORKTREE) not in sys.path:
    sys.path.insert(0, str(_WORKTREE))

from engine.decide.jev import Decision  # noqa: E402
from engine.fixes.structural_solidifier import (  # noqa: E402
    SolidifierConfig,
    _is_untex_teal_kd,
    is_stray_untextured_teal_face,
    polish_zup_obj,
    seal_floor_level_column_and_wall_plinths,
)
from tools.run_jev_building_audit import _to_fix_report, _to_validator_report  # noqa: E402


class _FakeJevDecider:
    def __init__(self, answer_action: str = "approve_for_unity_checkpoint") -> None:
        self._action = answer_action

    def ask(self, state, questions):
        return {
            "invariants_intact": Decision(True, 0.99, {"True": 0.99}, "jev", True),
            "facade_preserved": Decision(True, 0.99, {"True": 0.99}, "jev", True),
            "error_reduction_score": Decision(9, 0.95, {"9": 0.95}, "jev", True),
            "release_action": Decision(self._action, 0.96, {self._action: 0.96}, "jev", True),
        }


def test_strip_stray_untextured_teal_removes_10f_protrusion(tmp_path: Path) -> None:
    mtl = tmp_path / "test.mtl"
    mtl.write_text(
        "newmtl concrete\nKd 0.8 0.8 0.8\nmap_Kd textures/white.png\n"
        "newmtl teal_bright\nKd 0.2296 0.5183 0.4222\n"
        "newmtl teal_dark_10f\nKd 0.0431 0.2314 0.1490\n",
        encoding="utf-8",
    )
    obj = tmp_path / "in.obj"
    obj.write_text(
        "mtllib test.mtl\n"
        # Floor quad
        "v 0 0 0\nv 4 0 0\nv 4 4 0\nv 0 4 0\n"
        # Bright teal sloped stairwell wedge
        "v 1 1 0.5\nv 3 1 0.5\nv 3 2 1.2\n"
        # Dark teal 10F sloped corner protrusion (-0.19, 0.98 normal style wedge)
        "v -2 0 -0.25\nv 0 0 -0.25\nv 0 5 1.0\n"
        "usemtl concrete\nf 1 2 3\nf 1 3 4\n"
        "usemtl teal_bright\nf 5 6 7\n"
        "usemtl teal_dark_10f\nf 8 9 10\n",
        encoding="utf-8",
    )
    out = tmp_path / "out.obj"
    stats = polish_zup_obj(obj, out, SolidifierConfig(building="BRS", floor="10F", strip_stray_untex_teal=True))
    assert stats["stripped_untex_teal"] == 2
    txt = out.read_text(encoding="utf-8")
    assert "teal_bright" not in txt
    assert "teal_dark_10f" not in txt
    assert _is_untex_teal_kd((0.0431, 0.2314, 0.1490))
    assert is_stray_untextured_teal_face("usemtl teal_dark_10f", {}, {"teal_dark_10f": (0.0431, 0.2314, 0.1490)}, mx=-1.0, my=2.0, area=5.0, nz=0.2)


def test_seal_floor_level_column_plinths_closes_square_pit_leaves_room_open() -> None:
    # Solid 10x10 floor slab with a 2x2 square pit at [4..6, 4..6], while raw_cap has solid column at [4..6, 4..6]
    outer_floor = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)], holes=[[(4, 4), (6, 4), (6, 6), (4, 6)]])
    col_cap = Polygon([(4, 4), (6, 4), (6, 6), (4, 6)])
    plinth_poly, tris = seal_floor_level_column_and_wall_plinths(col_cap, outer_floor, None, floor_z=85.2)
    assert plinth_poly is not None
    assert abs(plinth_poly.area - 4.0) < 0.05
    assert len(tris) >= 2
    assert all(abs(pt[2] - 85.204) < 1e-4 for tri in tris for pt in tri)


def test_polish_zup_obj_solidifies_columns_seals_plinth_and_leaves_stairs_open(tmp_path: Path) -> None:
    tex = tmp_path / "textures"
    tex.mkdir()
    from PIL import Image
    Image.new("RGB", (8, 8), (220, 220, 220)).save(tex / "minecraft_concrete_white_-1.png")
    Image.new("RGB", (8, 8), (210, 200, 180)).save(tex / "quartz_block_top_-1.png")
    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl concrete_w\nKd 0.85 0.85 0.85\nmap_Kd textures/minecraft_concrete_white_-1.png\n"
        "newmtl quartz_tread\nKd 0.8 0.78 0.7\nmap_Kd textures/quartz_block_top_-1.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib m.mtl"]
    vs: list[tuple[float, float, float]] = []
    fs: list[tuple[str, tuple[int, int, int]]] = []

    def add_quad(mtl_name: str, p0, p1, p2, p3):
        b = len(vs) + 1
        vs.extend([p0, p1, p2, p3])
        fs.append((mtl_name, (b, b + 1, b + 2)))
        fs.append((mtl_name, (b, b + 2, b + 3)))

    # Floor [0..10, 0..10] at z=0 WITH a 2x2 cutout pit [4..6, 4..6] around hollow column!
    add_quad("quartz_tread", (0, 0, 0), (4, 0, 0), (4, 10, 0), (0, 10, 0))
    add_quad("quartz_tread", (6, 0, 0), (10, 0, 0), (10, 10, 0), (6, 10, 0))
    add_quad("quartz_tread", (4, 0, 0), (6, 0, 0), (6, 4, 0), (4, 4, 0))
    add_quad("quartz_tread", (4, 6, 0), (6, 6, 0), (6, 10, 0), (4, 10, 0))

    # Hollow 2x2 column walls from z=0 to z=4 at [4..6, 4..6]
    add_quad("concrete_w", (4, 4, 0), (6, 4, 0), (6, 4, 4), (4, 4, 4))
    add_quad("concrete_w", (6, 4, 0), (6, 6, 0), (6, 6, 4), (6, 4, 4))
    add_quad("concrete_w", (6, 6, 0), (4, 6, 0), (4, 6, 4), (6, 6, 4))
    add_quad("concrete_w", (4, 6, 0), (4, 4, 0), (4, 4, 4), (4, 6, 4))
    # Internal hollow-core downward tooth trapped inside column near cap_z=4
    add_quad("concrete_w", (4.5, 4.5, 3.85), (5.5, 4.5, 3.85), (5.5, 5.5, 3.85), (4.5, 5.5, 3.85))  # note winding: check flipped to DN
    vs[-4:] = [(4.5, 5.5, 3.85), (5.5, 5.5, 3.85), (5.5, 4.5, 3.85), (4.5, 4.5, 3.85)]

    # Multi-step stair shaft in [1..3, 1..3] (z=0.6, 1.4, 2.2) bordered by two thin walls
    for idx, sz in enumerate((0.6, 1.4, 2.2)):
        add_quad("quartz_tread", (1.2, 1.2 + idx * 0.5, sz), (2.8, 1.2 + idx * 0.5, sz), (2.8, 1.7 + idx * 0.5, sz), (1.2, 1.7 + idx * 0.5, sz))
    add_quad("concrete_w", (1.0, 1.0, 0), (1.0, 3.0, 0), (1.0, 3.0, 4), (1.0, 1.0, 4))
    add_quad("concrete_w", (1.1, 1.0, 0), (1.1, 3.0, 0), (1.1, 3.0, 4), (1.1, 1.0, 4))
    add_quad("concrete_w", (2.9, 1.0, 0), (2.9, 3.0, 0), (2.9, 3.0, 4), (2.9, 1.0, 4))
    add_quad("concrete_w", (3.0, 1.0, 0), (3.0, 3.0, 0), (3.0, 3.0, 4), (3.0, 1.0, 4))

    for vx, vy, vz in vs:
        lines.append(f"v {vx:.4f} {vy:.4f} {vz:.4f}")
    cur = ""
    for mnm, (a, b, c) in fs:
        if mnm != cur:
            lines.append(f"usemtl {mnm}")
            cur = mnm
        lines.append(f"f {a} {b} {c}")
    src_obj = tmp_path / "col_stair.obj"
    src_obj.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_obj = tmp_path / "col_stair.polished.obj"
    stats = polish_zup_obj(
        src_obj,
        out_obj,
        SolidifierConfig(building="BRS", floor="10F", floor_z=0.0, cap_walls_z=4.0, seal_floor_plinths=True),
    )
    assert stats["synthesized_wall_cap_tris"] > 0
    assert stats["sealed_floor_plinth_tris"] > 0
    assert stats["stripped_internal_wall_soffits"] >= 2

    # Load polished OBJ with trimesh: top cap covers column center (5,5,4), floor plinth seals (5,5,0), stair center (2,2,4) stays open
    tm = trimesh.load(str(out_obj), force="mesh")
    up = tm.face_normals[:, 2] > 0.85
    caps = tm.triangles[up & (tm.triangles_center[:, 2] > 3.9)]
    plinths = tm.triangles[up & (tm.triangles_center[:, 2] > 0.001) & (tm.triangles_center[:, 2] < 0.02)]
    assert any(Polygon(t[:, :2]).buffer(0.05).covers(trimesh.PointCloud([[5.0, 5.0]]).vertices[0] if False else Point_xy(5.0, 5.0)) for t in caps)
    assert not any(Polygon(t[:, :2]).covers(Point_xy(2.0, 2.0)) for t in caps)
    assert any(Polygon(t[:, :2]).buffer(0.05).covers(Point_xy(5.0, 5.0)) for t in plinths)


def Point_xy(x: float, y: float):
    from shapely.geometry import Point
    return Point(x, y)


def test_jev_gate_flags_failing_engine_checks() -> None:
    rv2_bad = {
        "tris": 1000,
        "checks": {
            "outer_facade_completeness": {"status": "pass"},
            "outer_facade_zero_cracklines": {"status": "pass"},
            "interior_visible_retention": {"status": "pass"},
            "zero_piercing_needle_slivers": {"status": "fail"},
            "stair_and_floor_continuity": {"status": "pass"},
            "zero_flicker_convergence": {"status": "pass"},
            "zero_reversed_normals": {"status": "pass"},
            "original_texture_fidelity": {"status": "pass"},
            "blender_mesh_topology_valid": {"status": "pass"},
            "zero_walkable_floor_cracks": {"status": "fail"},
        },
    }
    solidity_ok = {"passed": True}
    val = _to_validator_report(rv2_bad, solidity_ok)
    assert val["passed"] is False
    fix = _to_fix_report({"audits": {"raw": {"tris": 2000}}}, rv2_bad, solidity_ok)
    assert fix["passed"] is False
    assert fix["invariants"]["zero_slivers"] is False
    assert fix["invariants"]["zero_walkable_cracks"] is False


def test_island_inside_floor_ring_not_flagged_as_crack_while_real_hole_healed() -> None:
    from engine.fixes.patch_protect import detect_piercing_needle_slivers
    from engine.fixes.solid_wall_groups import INCH_TO_METRE
    from engine.model import MeshData
    from engine.validate.facade_integrity import count_walkable_floor_cracks
    from tools.build_real_v2_floor import heal_walkable_floor_slab_cracks

    # 6m x 6m floor slab with three interior cutouts: [1.0..1.4]^2 covered by an island,
    # [4.0..4.2]^2 truly open, and a 0.025m x 3.8m narrow slot (area=0.095 m^2, angle ~0.38 deg).
    outer = Polygon(
        [(0.0, 0.0), (6.0, 0.0), (6.0, 6.0), (0.0, 6.0)],
        holes=[
            [(1.0, 1.0), (1.4, 1.0), (1.4, 1.4), (1.0, 1.4)],
            [(4.0, 4.0), (4.2, 4.0), (4.2, 4.2), (4.0, 4.2)],
            [(0.5, 4.5), (4.3, 4.5), (4.3, 4.525), (0.5, 4.525)],
        ],
    )
    island = Polygon([(1.0, 1.0), (1.4, 1.0), (1.4, 1.4), (1.0, 1.4)])

    verts_xy: list[list[float]] = []
    tris: list[list[int]] = []
    for poly in (outer, island):
        v2d, f2d = trimesh.creation.triangulate_polygon(poly, engine="earcut")
        base = len(verts_xy)
        verts_xy.extend(v2d.tolist())
        for t in f2d:
            tris.append([base + int(t[0]), base + int(t[1]), base + int(t[2])])

    pos_in = np.array([[x / INCH_TO_METRE, y / INCH_TO_METRE, 0.0] for x, y in verts_xy], dtype=np.float64)
    fv = np.asarray(tris, dtype=np.int64)
    p0, p1, p2 = pos_in[fv[:, 0]], pos_in[fv[:, 1]], pos_in[fv[:, 2]]
    cz = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
    fv[cz < 0] = fv[cz < 0][:, [0, 2, 1]]

    n_f = len(fv)
    mesh = MeshData(
        name="island_test",
        positions=pos_in,
        uvs=np.zeros((0, 2), dtype=np.float64),
        normals=np.zeros((0, 3), dtype=np.float64),
        face_v=fv,
        face_vt=np.full((n_f, 3), -1, dtype=np.int64),
        face_vn=np.full((n_f, 3), -1, dtype=np.int64),
        face_material=np.zeros((n_f,), dtype=np.int64),
        face_line=np.arange(1, n_f + 1, dtype=np.int64),
        materials=["floor_tile"],
        mtllib=None,
        coord_decimals=4,
        sig_digits=4,
    )

    n_cracks, cracks = count_walkable_floor_cracks(mesh)
    assert n_cracks == 2
    assert "0.0950 m^2" in cracks[0]["label"]

    healed, n_healed = heal_walkable_floor_slab_cracks(mesh)
    assert n_healed == 2
    n_after, _ = count_walkable_floor_cracks(healed)
    assert n_after == 0
    sliv_after, _ = detect_piercing_needle_slivers(healed)
    assert int(sliv_after.sum()) == 0


def test_detect_piercing_needle_slivers_preserves_flush_multimaterial_trim_and_catches_floating_needle() -> None:
    from engine.detectors.errors import find_errors
    from engine.fixes.patch_protect import detect_piercing_needle_slivers
    from engine.fixes.pipeline import FixProfile
    from engine.model import MeshData

    # Wall panel on X=0 (mat 0, 20x20 in), flush cross-material trim sliver touching Y=10..21.6 edge (mat 1, alt=0.035 in),
    # and a protruding orthogonal needle jutting out in X=[0..12] at Y=30 (mat 1, alt=0.035 in).
    pos_in = np.array([
        [0.0, 0.0, 0.0], [0.0, 20.0, 0.0], [0.0, 20.0, 20.0], [0.0, 0.0, 20.0],
        [0.0, 10.0, 20.0], [0.0, 21.6, 20.0], [0.0, 15.2, 20.035],
        [0.0, 30.0, 5.0], [12.0, 30.0, 5.0], [6.0, 30.0, 5.035],
    ], dtype=np.float64)
    fv = np.array([
        [0, 1, 2], [0, 2, 3],
        [4, 5, 6],
        [7, 8, 9],
    ], dtype=np.int64)
    mesh = MeshData(
        name="trim_sliver_test",
        positions=pos_in,
        uvs=np.zeros((0, 2), dtype=np.float64),
        normals=np.zeros((0, 3), dtype=np.float64),
        face_v=fv,
        face_vt=np.full((4, 3), -1, dtype=np.int64),
        face_vn=np.full((4, 3), -1, dtype=np.int64),
        face_material=np.array([0, 0, 1, 1], dtype=np.int64),
        face_line=np.arange(1, 5, dtype=np.int64),
        materials=["wall_concrete", "trim_stone"],
        mtllib=None,
        coord_decimals=4,
        sig_digits=4,
    )
    sliv, _ = detect_piercing_needle_slivers(mesh)
    assert bool(sliv[2]) is False  # flush multi-material coplanar trim preserved
    assert bool(sliv[3]) is True   # floating piercing needle still caught
    errs = find_errors(mesh, profile=FixProfile())
    assert errs["counts"]["flicker_same"] == 0


def test_sub_mm_floor_seam_ignored_anchored_cheek_preserved_and_99pct_dl_dropped() -> None:
    from engine.fixes.patch_protect import detect_piercing_needle_slivers
    from engine.fixes.solid_wall_groups import INCH_TO_METRE
    from engine.model import MeshData
    from engine.validate.facade_integrity import count_walkable_floor_cracks
    from tools.build_real_v2_floor import resolve_residual_double_layers

    # 1. 0.3 mm float seam over 1.2 m (area = 0.00036 m^2) inside 6m x 6m floor should not trigger walkable crack.
    outer = Polygon(
        [(0.0, 0.0), (6.0, 0.0), (6.0, 6.0), (0.0, 6.0)],
        holes=[[(1.0, 1.0), (2.2, 1.0), (2.2, 1.0003), (1.0, 1.0003)]],
    )
    v2d, f2d = trimesh.creation.triangulate_polygon(outer, engine="earcut")
    pos_f = np.array([[x / INCH_TO_METRE, y / INCH_TO_METRE, 0.0] for x, y in v2d], dtype=np.float64)
    p0, p1, p2 = pos_f[f2d[:, 0]], pos_f[f2d[:, 1]], pos_f[f2d[:, 2]]
    cz = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
    f2d[cz < 0] = f2d[cz < 0][:, [0, 2, 1]]
    m_seam = MeshData(
        name="submm_seam", positions=pos_f, uvs=np.zeros((0, 2)), normals=np.zeros((0, 3)),
        face_v=f2d.astype(np.int64), face_vt=np.full((len(f2d), 3), -1, dtype=np.int64),
        face_vn=np.full((len(f2d), 3), -1, dtype=np.int64), face_material=np.zeros(len(f2d), dtype=np.int64),
        face_line=np.arange(1, len(f2d) + 1, dtype=np.int64), materials=["floor"], mtllib=None, coord_decimals=4, sig_digits=4,
    )
    assert count_walkable_floor_cracks(m_seam)[0] == 0

    # 2. Flush 3-vertex-anchored cheek connecting 2 non-coplanar faces (area>=1) is preserved; jutting tip needle flagged.
    pos_c = np.array([
        [0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [10.0, 10.0, 0.0],
        [0.0, 10.0, 10.0], [10.0, 10.0, 10.0], [10.0, 20.0, 10.0],
        [10.0, 10.0, 0.0], [10.0, 0.0, 0.0], [10.0, 10.0, 0.028],  # all 3 verts match structural (face0 & face1)? wait v8 is near v2/v3
        [0.0, 30.0, 0.0], [12.0, 30.0, 0.0], [6.0, 30.0, 0.03],
    ], dtype=np.float64)
    # Anchor all 3 vertices of face 2 exactly to structural faces 0 and 1:
    pos_c[6] = pos_c[1]   # [10, 0, 0] on face 0
    pos_c[7] = pos_c[2]   # [10, 10, 0] on face 0
    pos_c[8] = [10.0, 5.0, 0.03]  # Wait: to share with face 1, set face 1 vertex [10,5,0.03]:
    pos_c[3] = pos_c[8]
    fv_c = np.array([[0, 1, 2], [2, 3, 5], [6, 7, 8], [9, 10, 11]], dtype=np.int64)
    m_chk = MeshData(
        name="anchored_cheek", positions=pos_c, uvs=np.zeros((0, 2)), normals=np.zeros((0, 3)),
        face_v=fv_c, face_vt=np.full((4, 3), -1, dtype=np.int64),
        face_vn=np.full((4, 3), -1, dtype=np.int64), face_material=np.zeros(4, dtype=np.int64),
        face_line=np.arange(1, 5, dtype=np.int64), materials=["stair"], mtllib=None, coord_decimals=4, sig_digits=4,
    )
    sliv_c, _ = detect_piercing_needle_slivers(m_chk)
    assert bool(sliv_c[2]) is False  # 3-vertex anchored bridge preserved
    assert bool(sliv_c[3]) is True   # jutting-tip floating spike still caught

    # 3. 99.88% overlapped opposite-normal double-layer drops loser rather than skipping via continue.
    pos_dl = np.array([
        [0.0, 0.0, 0.0], [40.0, 0.0, 0.0], [0.0, 20.0, 0.0],          # +Z winner (400 sq in)
        [0.0, 0.002, 0.0], [40.0, 0.002, 0.0], [-0.01, 20.002, 0.0],  # -Z loser slightly offset edge (>99% overlapped)
    ], dtype=np.float64)
    fv_dl = np.array([[0, 1, 2], [3, 5, 4]], dtype=np.int64)
    m_dl = MeshData(
        name="dl_99pct", positions=pos_dl, uvs=np.zeros((0, 2)), normals=np.zeros((0, 3)),
        face_v=fv_dl, face_vt=np.full((2, 3), -1, dtype=np.int64),
        face_vn=np.full((2, 3), -1, dtype=np.int64), face_material=np.array([0, 1], dtype=np.int64),
        face_line=np.arange(1, 3, dtype=np.int64), materials=["floor_top", "ceil_bot"], mtllib=None, coord_decimals=4, sig_digits=4,
    )
    res_dl, n_dl = resolve_residual_double_layers(m_dl, np.array([True, False]), np.array([True, False]))
    assert n_dl >= 1
    assert res_dl.n_faces == 1


def test_audit_studio_glb_solidity_allows_stair_balustrade_and_sloped_stair_soffit(tmp_path: Path) -> None:
    from tools.run_jev_building_audit import audit_studio_glb_solidity

    def _export_scene(extra_meshes: list[trimesh.Trimesh], out_glb: Path) -> None:
        # Continuous building slab spanning [-80..10] x [-605..10] at Y=0 (+Y up), wall, and top cap at Y=4.0m
        floor = trimesh.Trimesh(
            vertices=[[-80, 0, -605], [10, 0, -605], [10, 0, 10], [-80, 0, 10]],
            faces=[[0, 2, 1], [0, 3, 2]],
            process=False,
        )
        cap = trimesh.Trimesh(
            vertices=[[0, 4, 0], [2, 4, 0], [2, 4, 3], [0, 4, 3]],
            faces=[[0, 2, 1], [0, 3, 2]],
            process=False,
        )
        wall = trimesh.Trimesh(
            vertices=[[0, 0, 0], [0, 4, 0], [0, 4, 3], [0, 0, 3]],
            faces=[[0, 1, 2], [0, 2, 3]],
            process=False,
        )
        sc = trimesh.Scene()
        sc.add_geometry(floor, geom_name="floor")
        sc.add_geometry(wall, geom_name="wall")
        sc.add_geometry(cap, geom_name="cap")
        for idx, gm in enumerate(extra_meshes):
            sc.add_geometry(gm, geom_name=f"extra_{idx}")
        sc.export(str(out_glb))

    # Case A: legitimate stairwell teal balustrade (area < 0.25 at glTF x=-76.55, z=-597.5 -> Zup y=597.5)
    # + 28 deg sloped stair underside attached to building slab (ny ~ -0.88 at Y=3.92m) -> PASS
    teal_rail = trimesh.Trimesh(
        vertices=[[-76.6, 0.0, -597.6], [-76.5, 0.0, -597.6], [-76.5, 1.0, -597.6]],
        faces=[[0, 1, 2]],
        process=False,
    )
    teal_rail.visual = trimesh.visual.TextureVisuals(
        material=trimesh.visual.material.PBRMaterial(baseColorFactor=[59, 132, 108, 255])
    )
    sloped_stair = trimesh.Trimesh(
        vertices=[[3.0, 3.85, -3.0], [5.0, 4.0, -3.5], [3.0, 4.0, -3.5]],
        faces=[[0, 1, 2]],
        process=False,
    )
    stair_post = trimesh.Trimesh(
        vertices=[[3.0, 0.0, -3.5], [5.0, 0.0, -3.5], [5.0, 4.0, -3.5], [3.0, 4.0, -3.5]],
        faces=[[0, 1, 2], [0, 2, 3]],
        process=False,
    )
    glb_ok = tmp_path / "ok.glb"
    _export_scene([teal_rail, sloped_stair, stair_post], glb_ok)
    res_ok = audit_studio_glb_solidity(glb_ok, floor_y=0.0, ceiling_h=4.0)
    assert res_ok["passed"] is True
    assert res_ok["untex_teal_area_m2"] == 0.0
    assert res_ok["dn_top_soffit_m2"] == 0.0

    # Case B: stray horizontal ceiling tooth (ny = -1.0, 1.0 m^2 at Y=3.95) -> FAIL
    ceil_tooth = trimesh.Trimesh(
        vertices=[[4, 3.95, 4], [5, 3.95, 4], [5, 3.95, 5], [4, 3.95, 5]],
        faces=[[0, 1, 2], [0, 2, 3]],
        process=False,
    )
    glb_bad = tmp_path / "bad.glb"
    _export_scene([ceil_tooth], glb_bad)
    res_bad = audit_studio_glb_solidity(glb_bad, floor_y=0.0, ceiling_h=4.0)
    assert res_bad["passed"] is False
    assert res_bad["dn_top_soffit_m2"] >= 0.99


def test_polish_zup_obj_strips_horizontal_soffits_within_15cm_below_strip_z(tmp_path: Path) -> None:
    from engine.io.obj_reader import read_obj

    mtl = tmp_path / "m.mtl"
    mtl.write_text("newmtl conc\nKd 0.8 0.8 0.8\nmap_Kd textures/white.png\n", encoding="utf-8")
    obj = tmp_path / "in.obj"
    obj.write_text(
        "mtllib m.mtl\n"
        # Floor quad at Z=46.2
        "v 0 0 46.2\nv 6 0 46.2\nv 6 6 46.2\nv 0 6 46.2\n"
        # Horizontal downward soffit (nz=-1.0) at Z=50.10 (0.10m below strip_roof_z=50.20 -> strip)
        "v 1 1 50.10\nv 3 1 50.10\nv 3 3 50.10\n"
        # Sloped downward face (nz=-0.707) near Z=50.10 -> keep (below z_cut-0.02 and not <= -0.94)
        "v 4 1 50.00\nv 5 1 50.00\nv 5 2 50.10\n"
        # Lower horizontal ceiling soffit at Z=49.80 (below strip_roof_z - 0.15 -> keep)
        "v 1 4 49.80\nv 3 4 49.80\nv 3 5 49.80\n"
        "usemtl conc\nf 1 2 3\nf 1 3 4\n"
        "f 5 7 6\n"
        "f 8 10 9\n"
        "f 11 13 12\n",
        encoding="utf-8",
    )
    out_obj = tmp_path / "out.obj"
    stats = polish_zup_obj(
        obj,
        out_obj,
        SolidifierConfig(
            strip_roof_z=50.20,
            cap_walls_z=None,
            strip_stray_untex_teal=False,
            fix_brs_facade_tiles=False,
            seal_floor_plinths=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
        ),
    )
    assert stats["stripped_roof"] == 1
    out_m = read_obj(str(out_obj))
    assert out_m.n_faces == 4
    z_means = sorted(float(out_m.positions[fv, 2].mean()) for fv in out_m.face_v)
    assert not any(abs(zm - 50.10) < 1e-3 for zm in z_means)


def test_facade_integrity_and_drop_degenerate_handle_collinear_needles() -> None:
    from engine.model import MeshData
    from engine.validate.facade_integrity import verify_facade_and_mesh_integrity
    from tools.build_real_v2_floor import _drop_degenerate_faces, apply_strict_outer_facade_lock

    # Valid outer box (100x100x40 in) + 236 in x 0.00056 in collinear exterior needle
    box = trimesh.creation.box(extents=(100.0, 100.0, 40.0))
    box_v = np.asarray(box.vertices, dtype=np.float64) + np.array([50.0, 50.0, 20.0])
    box_f = np.asarray(box.faces, dtype=np.int64)
    needle_v = np.array([[0.0, 0.0, 45.0], [236.0, 0.0, 45.0], [118.0, 0.00056, 45.0]], dtype=np.float64)
    all_v = np.vstack([box_v, needle_v])
    all_f = np.vstack([box_f, np.array([[len(box_v), len(box_v) + 1, len(box_v) + 2]], dtype=np.int64)])

    m_raw = MeshData(
        name="raw_with_needle",
        positions=all_v,
        uvs=np.zeros((0, 2), dtype=np.float64),
        normals=np.zeros((0, 3), dtype=np.float64),
        face_v=all_f,
        face_vt=np.full_like(all_f, -1),
        face_vn=np.full_like(all_f, -1),
        face_material=np.zeros(len(all_f), dtype=np.int64),
        face_line=np.arange(1, len(all_f) + 1, dtype=np.int64),
        materials=["conc"],
        mtllib=None,
        coord_decimals=4,
        sig_digits=4,
    )
    m_clean, n_drop = _drop_degenerate_faces(m_raw)
    assert n_drop == 1
    assert m_clean.n_faces == len(box_f)

    m_locked, n_locked = apply_strict_outer_facade_lock(m_raw, m_clean, min_area_sqin=0.05)
    assert n_locked == 0
    assert m_locked.n_faces == len(box_f)

    res = verify_facade_and_mesh_integrity(m_raw, m_clean, blender_mesh_valid=True)
    by_id = {c["id"]: c for c in res["checks"]}
    assert by_id["outer_facade_completeness"]["status"] == "pass"
    assert by_id["outer_facade_zero_cracklines"]["status"] == "pass"


def test_resolve_residual_double_layers_drops_collinear_un_triangulatable_remainder() -> None:
    from engine.model import MeshData
    from tools.build_real_v2_floor import resolve_residual_double_layers

    # Large slab [0..300] x [0..100] at z=0 (+Z) + overlapping collinear needle [-120..180] width=0.012 in (+Z)
    pos = np.array([
        [0.0, 0.0, 0.0], [300.0, 0.0, 0.0], [0.0, 100.0, 0.0],
        [300.0, 0.0, 0.0], [300.0, 100.0, 0.0], [0.0, 100.0, 0.0],
        [-120.0, 10.0, 0.0], [180.0, 10.0, 0.0], [30.0, 10.012, 0.0],
    ], dtype=np.float64)
    fv = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8]], dtype=np.int64)
    m = MeshData(
        name="dl_collinear_rem",
        positions=pos,
        uvs=np.zeros((0, 2), dtype=np.float64),
        normals=np.zeros((0, 3), dtype=np.float64),
        face_v=fv,
        face_vt=np.full_like(fv, -1),
        face_vn=np.full_like(fv, -1),
        face_material=np.zeros(3, dtype=np.int64),
        face_line=np.arange(1, 4, dtype=np.int64),
        materials=["floor_top"],
        mtllib=None,
        coord_decimals=4,
        sig_digits=4,
    )
    res, n_dl = resolve_residual_double_layers(m, np.array([True, True, True]), np.array([True, True, True]))
    assert n_dl >= 1
    assert res.n_faces == 2


def test_polish_zup_obj_preserves_non_walkable_podium_top_and_seals_at_floor_z(tmp_path: Path) -> None:
    from engine.io.obj_reader import read_obj

    mtl = tmp_path / "m.mtl"
    mtl.write_text(
        "newmtl quartz\nKd 0.9 0.9 0.8\nmap_Kd textures/minecraft_quartz_block_top.png\n"
        "newmtl ltstone\nKd 0.7 0.7 0.7\nmap_Kd textures/littletiles_ltstone_-29.png\n"
        "newmtl white_conc\nKd 0.8 0.8 0.8\nmap_Kd textures/minecraft_concrete_white_-1.png\n",
        encoding="utf-8",
    )
    # 6x6m room floor [0..6]x[0..6] at z=39.20 + walls up to 43.20 + ceiling at 43.20,
    # 2m open-air lightwell gap [0..6]x[6..8],
    # and closed 10x6m solid retaining podium [0..10]x[8..14] spanning z=38.20..43.20 (no floor inside!)
    room_floor = trimesh.creation.box(bounds=[[0.0, 0.0, 38.20], [6.0, 6.0, 39.20]])
    room_wall = trimesh.creation.box(bounds=[[0.0, 0.0, 39.20], [0.25, 6.0, 43.20]])
    room_ceil = trimesh.creation.box(bounds=[[0.0, 0.0, 43.10], [6.0, 6.0, 43.20]])
    podium = trimesh.creation.box(bounds=[[0.0, 8.0, 38.20], [10.0, 14.0, 43.20]])

    lines = ["mtllib m.mtl"]
    v_off = 1

    def _emit_box(mesh: trimesh.Trimesh, mat_name: str) -> None:
        nonlocal v_off
        for vx, vy, vz in mesh.vertices:
            lines.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        lines.append(f"usemtl {mat_name}")
        for a, b, c in mesh.faces:
            lines.append(f"f {v_off + int(a)} {v_off + int(b)} {v_off + int(c)}")
        v_off += len(mesh.vertices)

    _emit_box(room_floor, "quartz")
    _emit_box(room_wall, "white_conc")
    _emit_box(room_ceil, "white_conc")
    _emit_box(podium, "ltstone")

    src = tmp_path / "in.obj"
    dst = tmp_path / "out.obj"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    stats = polish_zup_obj(
        src,
        dst,
        SolidifierConfig(
            floor_z=39.20,
            strip_roof_z=43.20,
            cap_walls_z=43.20,
            seal_floor_plinths=True,
            strip_stray_untex_teal=False,
            fix_brs_facade_tiles=False,
            fix_streaked_uvs=False,
            purge_degenerate=False,
        ),
    )
    assert stats["sealed_floor_plinth_tris"] > 0
    m = read_obj(str(dst))
    pts = m.positions[m.face_v]
    cr = np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0])
    la = np.linalg.norm(cr, axis=1)
    areas = 0.5 * la
    nz = np.where(la > 1e-12, cr[:, 2] / np.maximum(la, 1e-12), 0.0)
    ym = pts[:, :, 1].mean(axis=1)
    zm = pts[:, :, 2].mean(axis=1)

    # Podium top at 43.20 preserved (60 m^2) even under strip_roof_z=43.20
    podium_top_area = float(areas[(nz > 0.7) & (ym >= 8.0) & (np.abs(zm - 43.20) <= 0.05)].sum())
    assert podium_top_area >= 55.0

    # Podium sealed solid at floor_z + 0.004 (~60 m^2)
    podium_fl_seal = float(areas[(nz > 0.7) & (ym >= 8.0) & (np.abs(zm - 39.204) <= 0.02)].sum())
    assert podium_fl_seal >= 55.0

    # Lightwell [0..6]x[6..8] stays open air (0 m^2 sealed)
    lightwell_seal = float(areas[(nz > 0.7) & (ym > 6.1) & (ym < 7.9) & (np.abs(zm - 39.204) <= 0.02)].sum())
    assert lightwell_seal == 0.0


def test_audit_studio_glb_solidity_rejects_unsealed_thick_solid_podium(tmp_path: Path) -> None:
    from tools.run_jev_building_audit import audit_studio_glb_solidity

    def _export_with_podium(seal_at_floor: bool, out_glb: Path) -> None:
        # Walkable floor [0..10]x[0..10] at Y=0, wall top cap at Y=4, and podium [0..10]x[12..18] (Z in Z-up -> -z in glTF)
        floor = trimesh.Trimesh(
            vertices=[[0, 0, 0], [10, 0, 0], [10, 0, -10], [0, 0, -10]],
            faces=[[0, 1, 2], [0, 2, 3]],
            process=False,
        )
        cap = trimesh.Trimesh(
            vertices=[[0, 4, 0], [2, 4, 0], [2, 4, -5], [0, 4, -5]],
            faces=[[0, 1, 2], [0, 2, 3]],
            process=False,
        )
        wall = trimesh.Trimesh(
            vertices=[[0, 0, 0], [0, 4, 0], [0, 4, -5], [0, 0, -5]],
            faces=[[0, 1, 2], [0, 2, 3]],
            process=False,
        )
        podium_top = trimesh.Trimesh(
            vertices=[[0, 4, -12], [10, 4, -12], [10, 4, -18], [0, 4, -18]],
            faces=[[0, 1, 2], [0, 2, 3]],
            process=False,
        )
        podium_bot = trimesh.Trimesh(
            vertices=[[0, -1, -12], [10, -1, -12], [10, -1, -18], [0, -1, -18]],
            faces=[[0, 2, 1], [0, 3, 2]],
            process=False,
        )
        sc = trimesh.Scene()
        sc.add_geometry(floor, geom_name="floor")
        sc.add_geometry(wall, geom_name="wall")
        sc.add_geometry(cap, geom_name="cap")
        sc.add_geometry(podium_top, geom_name="podium_top")
        sc.add_geometry(podium_bot, geom_name="podium_bot")
        if seal_at_floor:
            seal = trimesh.Trimesh(
                vertices=[[0, 0.004, -12], [10, 0.004, -12], [10, 0.004, -18], [0, 0.004, -18]],
                faces=[[0, 1, 2], [0, 2, 3]],
                process=False,
            )
            sc.add_geometry(seal, geom_name="podium_floor_seal")
        sc.export(str(out_glb))

    bad_glb = tmp_path / "podium_unsealed.glb"
    _export_with_podium(False, bad_glb)
    res_bad = audit_studio_glb_solidity(bad_glb, floor_y=0.0, ceiling_h=4.0)
    assert res_bad["passed"] is False
    assert res_bad["thick_unsealed_solid_m2"] >= 40.0

    ok_glb = tmp_path / "podium_sealed.glb"
    _export_with_podium(True, ok_glb)
    res_ok = audit_studio_glb_solidity(ok_glb, floor_y=0.0, ceiling_h=4.0)
    assert res_ok["passed"] is True
    assert res_ok["thick_unsealed_solid_m2"] == 0.0


def test_absorbed_cap_tight_collar_prunes_pier_overhang_and_plinth_shard(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    mtl_path = tmp_path / "materials.mtl"
    mtl_path.write_text(
        "newmtl concrete_white_-1\nKd 0.9 0.9 0.9\n\nnewmtl concrete_white_-119\nKd 0.05 0.15 0.05\n",
        encoding="utf-8",
    )
    verts: list[str] = []
    faces: list[str] = []

    def add_quad(p0, p1, p2, p3, mtl="concrete_white_-1"):
        base = len(verts) + 1
        for p in (p0, p1, p2, p3):
            verts.append(f"v {p[0]:.4f} {p[1]:.4f} {p[2]:.4f}")
        faces.append(f"usemtl {mtl}\nf {base} {base+1} {base+2}\nf {base} {base+2} {base+3}")

    # Floor slab [0..6]x[0..6] at z=49.20 and z=48.20
    add_quad((0, 0, 49.2), (6, 0, 49.2), (6, 6, 49.2), (0, 6, 49.2))
    add_quad((0, 0, 48.2), (0, 6, 48.2), (6, 6, 48.2), (6, 0, 48.2))
    # 1m x 1m pier walls [2..3]x[2..3] up to z=53.20 (deep wall support ONLY inside [2..3]x[2..3])
    for (a, b) in [((2, 2), (3, 2)), ((3, 2), (3, 3)), ((3, 3), (2, 3)), ((2, 3), (2, 2))]:
        add_quad((a[0], a[1], 49.2), (b[0], b[1], 49.2), (b[0], b[1], 53.2), (a[0], a[1], 53.2), "concrete_white_-119")
    # Pier top + jagged 0.25m absorbed collar overhanging [3.00..3.25]x[2.50..3.25] at z=53.20
    add_quad((2.0, 2.0, 53.2), (3.0, 2.0, 53.2), (3.0, 3.0, 53.2), (2.0, 3.0, 53.2))
    add_quad((3.0, 2.5, 53.2), (3.25, 2.5, 53.2), (3.25, 3.25, 53.2), (3.0, 3.25, 53.2))

    src = tmp_path / "src.obj"
    src.write_text("mtllib materials.mtl\n" + "\n".join(verts) + "\n" + "\n".join(faces) + "\n", encoding="utf-8")
    dst = tmp_path / "dst.obj"
    cfg = SolidifierConfig(
        floor_z=49.2,
        strip_roof_z=53.2,
        cap_walls_z=53.2,
        uniform_white_top_caps=True,
        seal_floor_plinths=True,
    )
    stats = polish_zup_obj(src, dst, cfg)
    assert stats.get("pruned_absorbed_collar_polys", 0) >= 1

    # Check wall_top_caps and column_floor_plinths have no triangles centered beyond x > 3.06 or y > 3.06
    dv: list[tuple[float, float, float]] = []
    bad_tris = 0
    grp = ""
    for ln in dst.read_text(encoding="utf-8").splitlines():
        if ln.startswith("v "):
            p = ln.split()
            dv.append((float(p[1]), float(p[2]), float(p[3])))
        elif ln.startswith("g "):
            grp = ln.strip()
        elif ln.startswith("f ") and grp in ("g wall_top_caps", "g column_floor_plinths"):
            idx = [int(t.split("/")[0]) - 1 for t in ln.split()[1:]]
            cx = sum(dv[i][0] for i in idx) / 3.0
            cy = sum(dv[i][1] for i in idx) / 3.0
            if cx > 3.08 or cy > 3.08:
                bad_tris += 1
    assert bad_tris == 0


def test_stair_cut_boxes_removes_orphaned_soffit_and_caps_section(tmp_path: Path) -> None:
    from engine.fixes.structural_solidifier import SolidifierConfig, polish_zup_obj

    mtl_path = tmp_path / "materials.mtl"
    mtl_path.write_text(
        "newmtl concrete_white_-1\nKd 0.9 0.9 0.9\n\nnewmtl MAIN_BUILDING-03-TwoSided\nKd 0.7 0.7 0.6\n\nnewmtl MAIN_BUILDING-01-TwoSided\nKd 0.8 0.7 0.5\n",
        encoding="utf-8",
    )
    verts: list[str] = []
    faces: list[str] = []

    def add_quad(p0, p1, p2, p3, mtl="concrete_white_-1"):
        base = len(verts) + 1
        for p in (p0, p1, p2, p3):
            verts.append(f"v {p[0]:.4f} {p[1]:.4f} {p[2]:.4f}")
        faces.append(f"usemtl {mtl}\nf {base} {base+1} {base+2}\nf {base} {base+2} {base+3}")

    # Floor slab and wall that must be preserved even inside cut box
    add_quad((0, 0, 49.2), (6, 0, 49.2), (6, 6, 49.2), (0, 6, 49.2))
    add_quad((0, 4, 49.2), (5, 4, 49.2), (5, 4, 53.2), (0, 4, 53.2), "concrete_white_-1")
    # Real upper stair tread at x=[3.0..3.5], z=52.95 (kept)
    add_quad((3.0, 1.0, 52.95), (3.5, 1.0, 52.95), (3.5, 3.8, 52.95), (3.0, 3.8, 52.95), "MAIN_BUILDING-01-TwoSided")
    # Dangling riser at x=3.0, z=[52.95..53.20] + orphaned soffit in x=[1.0..3.0], z=[51.95..52.95] (removed)
    add_quad((3.0, 1.0, 52.95), (3.0, 3.8, 52.95), (3.0, 3.8, 53.2), (3.0, 1.0, 53.2), "MAIN_BUILDING-01-TwoSided")
    add_quad((1.0, 1.0, 52.2), (2.5, 1.0, 52.2), (2.5, 3.8, 52.2), (1.0, 3.8, 52.2), "MAIN_BUILDING-03-TwoSided")

    src = tmp_path / "src.obj"
    src.write_text("mtllib materials.mtl\n" + "\n".join(verts) + "\n" + "\n".join(faces) + "\n", encoding="utf-8")
    dst = tmp_path / "dst.obj"
    cfg = SolidifierConfig(
        floor_z=49.2,
        strip_roof_z=53.2,
        cap_walls_z=53.2,
        uniform_white_top_caps=True,
        stair_cut_boxes=(
            {
                "x_min": 0.9,
                "x_max": 3.02,
                "y_min": 0.8,
                "y_max": 4.2,
                "z_min": 51.68,
                "z_max": 53.22,
                "end_cap": {
                    "axis": "x",
                    "coord": 3.0,
                    "normal_sign": -1,
                    "y_min": 1.0,
                    "y_max": 3.8,
                    "z_min": 51.70,
                    "z_max": 52.95,
                },
            },
        ),
    )
    stats = polish_zup_obj(src, dst, cfg)
    assert stats.get("stair_cut_removed_tris", 0) == 4
    assert stats.get("stair_cut_cap_tris", 0) == 2

    txt = dst.read_text(encoding="utf-8")
    assert "MAIN_BUILDING-03-TwoSided" not in txt
    assert "g stair_section_caps" in txt
    assert "MAIN_BUILDING-01-TwoSided" in txt
