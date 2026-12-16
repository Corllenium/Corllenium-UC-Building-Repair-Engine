"""TDD tests for Engine V3 Clean Planar N-Gon / Quad Rebuilder & Sculta Bridge."""
from __future__ import annotations

import importlib.util
import math
import pathlib
import sys
import types
import pytest


def _tri_area_3d(a, b, c) -> float:
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    cx = uy * vz - uz * vy
    cy = uz * vx - ux * vz
    cz = ux * vy - uy * vx
    return 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)


def _poly_area_3d(verts: list[list[float]], idxs: list[int]) -> float:
    """Exact Newell area for any planar simple polygon (convex or concave)."""
    if len(idxs) < 3:
        return 0.0
    nx = ny = nz = 0.0
    k = len(idxs)
    for i in range(k):
        p0 = verts[idxs[i]]
        p1 = verts[idxs[(i + 1) % k]]
        nx += (p0[1] - p1[1]) * (p0[2] + p1[2])
        ny += (p0[2] - p1[2]) * (p0[0] + p1[0])
        nz += (p0[0] - p1[0]) * (p0[1] + p1[1])
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


def _make_grid_wall_with_tjunctions() -> dict:
    """4m x 3m flat vertical wall at y=0 (normal -Y) split into diagonal tris + T-junctions + 0.05mm dupes."""
    verts: list[list[float]] = []
    faces: list[dict] = []

    def add_tri(p0, p1, p2, mat=0, dup_eps=0.0):
        base = len(verts)
        pts = [
            [p0[0] + dup_eps, p0[1], p0[2]],
            [p1[0], p1[1], p1[2]],
            [p2[0], p2[1], p2[2]],
        ]
        verts.extend(pts)
        uvs = [[0.5 * p[0] + 0.25, 0.5 * p[2] - 0.1] for p in pts]
        faces.append({"v": [base, base + 1, base + 2], "m": mat, "uv": uvs})

    # Left half: 2x2 grid -> 8 tris with split dupes (0.04mm)
    xs_l = [0.0, 1.0, 2.0]
    zs_l = [0.0, 1.5, 3.0]
    for ix in range(2):
        for iz in range(2):
            a = (xs_l[ix], 0.0, zs_l[iz])
            b = (xs_l[ix + 1], 0.0, zs_l[iz])
            c = (xs_l[ix + 1], 0.0, zs_l[iz + 1])
            d = (xs_l[ix], 0.0, zs_l[iz + 1])
            add_tri(a, b, c, dup_eps=0.00004)
            add_tri(a, c, d, dup_eps=0.0)

    # Right half: 1x3 vertical strips creating T-junctions along x=2.0 (z=1.0, z=2.0 vs z=1.5!)
    zs_r = [0.0, 1.0, 2.0, 3.0]
    for iz in range(3):
        a = (2.0, 0.0, zs_r[iz])
        b = (4.0, 0.0, zs_r[iz])
        c = (4.0, 0.0, zs_r[iz + 1])
        d = (2.0, 0.0, zs_r[iz + 1])
        add_tri(a, b, c, dup_eps=0.00003)
        add_tri(a, c, d, dup_eps=0.0)

    return {
        "object_name": "TestWall",
        "materials": ["minecraft_concrete_white_-146"],
        "verts": verts,
        "faces": faces,
    }


def _make_l_shaped_floor() -> dict:
    """L-shaped floor at z=37.45 (area = 4*4 - 2*2 = 12 m2) triangulated into fan tris."""
    # Outer polygon: (0,0)-(4,0)-(4,2)-(2,2)-(2,4)-(0,4)
    tris = [
        ((0, 0), (2, 0), (2, 2)),
        ((0, 0), (2, 2), (0, 2)),
        ((2, 0), (4, 0), (4, 2)),
        ((2, 0), (4, 2), (2, 2)),
        ((0, 2), (2, 2), (2, 4)),
        ((0, 2), (2, 4), (0, 4)),
        # Extra diagonal splits inside first quad
    ]
    verts: list[list[float]] = []
    faces: list[dict] = []
    z = 37.45
    for a, b, c in tris:
        base = len(verts)
        pts = [[float(a[0]), float(a[1]), z], [float(b[0]), float(b[1]), z], [float(c[0]), float(c[1]), z]]
        verts.extend(pts)
        uvs = [[p[0] * 0.25 + 1.1, p[1] * 0.25 - 0.3] for p in pts]
        faces.append({"v": [base, base + 1, base + 2], "m": 0, "uv": uvs})
    return {
        "object_name": "TestLFloor",
        "materials": ["mumi_minecraft_quartz_block_top_-23"],
        "verts": verts,
        "faces": faces,
    }


def _make_wall_with_window() -> dict:
    """6m x 3m wall at y=0 with 2m x 1m window opening [2..4]x[1..2], triangulated."""
    quads = [
        # Bottom strip [0..6] x [0..1]
        ((0, 0), (6, 0), (6, 1), (0, 1)),
        # Top strip [0..6] x [2..3]
        ((0, 2), (6, 2), (6, 3), (0, 3)),
        # Left pier [0..2] x [1..2]
        ((0, 1), (2, 1), (2, 2), (0, 2)),
        # Right pier [4..6] x [1..2]
        ((4, 1), (6, 1), (6, 2), (4, 2)),
    ]
    verts: list[list[float]] = []
    faces: list[dict] = []
    for a, b, c, d in quads:
        for t in ((a, b, c), (a, c, d)):
            base = len(verts)
            pts = [[float(p[0]), 0.0, float(p[1])] for p in t]
            verts.extend(pts)
            uvs = [[p[0] * 0.5, p[2] * 0.5] for p in pts]
            faces.append({"v": [base, base + 1, base + 2], "m": 0, "uv": uvs})
    return {
        "object_name": "TestWindowWall",
        "materials": ["minecraft_concrete_white_-146"],
        "verts": verts,
        "faces": faces,
    }


def test_flat_wall_with_tjunctions_merges_to_single_quad():
    from tools.v3_engine.planar_rebuilder import clean_floor_payload

    payload = _make_grid_wall_with_tjunctions()
    cleaned, stats = clean_floor_payload(payload)

    assert len(cleaned["faces"]) == 1, f"Expected 1 clean quad, got {len(cleaned['faces'])}"
    face = cleaned["faces"][0]
    assert len(face["v"]) == 4, f"Expected 4-vertex rectangle, got {len(face['v'])} verts"
    area = _poly_area_3d(cleaned["verts"], face["v"])
    assert abs(area - 12.0) < 2e-4  # <= 0.04mm synthetic weld jitter over 3m height

    # Exact affine UV verification at every surviving vertex
    for vi, uv in zip(face["v"], face["uv"]):
        x, _y, z = cleaned["verts"][vi]
        exp_u = 0.5 * x + 0.25
        exp_v = 0.5 * z - 0.1
        assert abs(uv[0] - exp_u) < 1e-4, f"UV u mismatch at ({x},{z}): {uv[0]} vs {exp_u}"
        assert abs(uv[1] - exp_v) < 1e-4, f"UV v mismatch at ({x},{z}): {uv[1]} vs {exp_v}"
    assert stats["planes_fallback"] == 0


def test_l_shaped_corridor_merges_to_single_clean_ngon_and_quads_mode():
    from tools.v3_engine.planar_rebuilder import clean_floor_payload

    payload = _make_l_shaped_floor()
    cleaned, _stats = clean_floor_payload(payload, mode="ngon")

    assert len(cleaned["faces"]) == 1, f"Expected 1 clean L-shaped N-gon, got {len(cleaned['faces'])}"
    face = cleaned["faces"][0]
    assert len(face["v"]) == 6, f"Expected 6-corner L-shape, got {len(face['v'])}"
    assert abs(_poly_area_3d(cleaned["verts"], face["v"]) - 12.0) < 1e-5

    for vi, uv in zip(face["v"], face["uv"]):
        x, y, _z = cleaned["verts"][vi]
        assert abs(uv[0] - (x * 0.25 + 1.1)) < 1e-4
        assert abs(uv[1] - (y * 0.25 - 0.3)) < 1e-4

    # Optional quads-only mode produces clean rectangles with zero diagonals
    cleaned_q, _ = clean_floor_payload(payload, mode="quads")
    assert 2 <= len(cleaned_q["faces"]) <= 3
    total_area_q = sum(_poly_area_3d(cleaned_q["verts"], f["v"]) for f in cleaned_q["faces"])
    assert abs(total_area_q - 12.0) < 1e-5
    for f in cleaned_q["faces"]:
        assert len(f["v"]) == 4


def test_wall_with_window_hole_uses_orthogonal_bridges_zero_diagonals():
    from tools.v3_engine.planar_rebuilder import clean_floor_payload

    payload = _make_wall_with_window()
    cleaned, _stats = clean_floor_payload(payload, mode="ngon")

    assert 2 <= len(cleaned["faces"]) <= 4, f"Expected 2-4 clean hole-free faces, got {len(cleaned['faces'])}"
    total_area = sum(_poly_area_3d(cleaned["verts"], f["v"]) for f in cleaned["faces"])
    assert abs(total_area - 16.0) < 1e-5

    # Every edge must be strictly horizontal or vertical (ZERO diagonal edges!)
    for f in cleaned["faces"]:
        vs = [cleaned["verts"][i] for i in f["v"]]
        for i in range(len(vs)):
            a, b = vs[i], vs[(i + 1) % len(vs)]
            dx = abs(b[0] - a[0])
            dz = abs(b[2] - a[2])
            assert dx < 1e-4 or dz < 1e-4, f"Diagonal edge detected: {a} -> {b}"


def test_uv_discontinuous_coplanar_regions_keep_seam_and_preserve_uvs():
    from tools.v3_engine.planar_rebuilder import clean_floor_payload

    verts: list[list[float]] = []
    faces: list[dict] = []

    def add_tri(pts, uv_fn):
        base = len(verts)
        verts.extend([[float(p[0]), float(p[1]), 0.0] for p in pts])
        faces.append({"v": [base, base + 1, base + 2], "m": 0, "uv": [uv_fn(p[0], p[1]) for p in pts]})

    # Left tile [0..2]x[0..2]: uv = (x, y)
    add_tri([(0, 0), (2, 0), (2, 2)], lambda x, y: [x, y])
    add_tri([(0, 0), (2, 2), (0, 2)], lambda x, y: [x, y])
    # Right tile [2..4]x[0..2]: rotated 90 deg uv = (y, -x)
    add_tri([(2, 0), (4, 0), (4, 2)], lambda x, y: [y, -x])
    add_tri([(2, 0), (4, 2), (2, 2)], lambda x, y: [y, -x])

    payload = {
        "object_name": "TestUVSeam",
        "materials": ["minecraft_quartz_block_top_-98"],
        "verts": verts,
        "faces": faces,
    }
    cleaned, _stats = clean_floor_payload(payload)
    assert len(cleaned["faces"]) == 2, f"Expected 2 quads preserving UV seam, got {len(cleaned['faces'])}"
    for f in cleaned["faces"]:
        assert len(f["v"]) == 4
        xs = [cleaned["verts"][i][0] for i in f["v"]]
        is_left = max(xs) <= 2.001
        for vi, uv in zip(f["v"], f["uv"]):
            x, y, _z = cleaned["verts"][vi]
            exp = [x, y] if is_left else [y, -x]
            assert abs(uv[0] - exp[0]) < 1e-4
            assert abs(uv[1] - exp[1]) < 1e-4


def test_oblique_angled_wall_merges_cleanly():
    from tools.v3_engine.planar_rebuilder import clean_floor_payload

    # Normal matching ARCHI_Floor_2F real oblique wall: (-0.79, 0.62, 0.0)
    nx, ny = -0.79, 0.62
    nlen = math.hypot(nx, ny)
    nx, ny = nx / nlen, ny / nlen
    ux, uy = -ny, nx  # tangent along wall horizontal

    def pt(s, z):
        return [10.0 + s * ux, 20.0 + s * uy, 37.0 + z]

    verts: list[list[float]] = []
    faces: list[dict] = []
    # Split 5m x 3m oblique wall into 10 triangles across 5 columns
    for i in range(5):
        a, b, c, d = pt(i, 0), pt(i + 1, 0), pt(i + 1, 3), pt(i, 3)
        for tri in ((a, b, c), (a, c, d)):
            base = len(verts)
            verts.extend(tri)
            uvs = [[(p[0] - 10.0) * ux + (p[1] - 20.0) * uy, p[2] - 37.0] for p in tri]
            faces.append({"v": [base, base + 1, base + 2], "m": 0, "uv": uvs})

    payload = {
        "object_name": "TestObliqueWall",
        "materials": ["minecraft_concrete_white_-146"],
        "verts": verts,
        "faces": faces,
    }
    cleaned, _stats = clean_floor_payload(payload)
    assert len(cleaned["faces"]) == 1
    assert len(cleaned["faces"][0]["v"]) == 4
    assert abs(_poly_area_3d(cleaned["verts"], cleaned["faces"][0]["v"]) - 15.0) < 1e-4


def test_protected_materials_passthrough_untouched():
    from tools.v3_engine.planar_rebuilder import clean_floor_payload

    payload = {
        "object_name": "TestProtected",
        "materials": ["littletiles_glass_pane"],
        "verts": [[0, 0, 0], [1, 0, 0], [1, 0, 1], [0, 0, 1]],
        "faces": [
            {"v": [0, 1, 2], "m": 0, "uv": [[0, 0], [1, 0], [1, 1]]},
            {"v": [0, 2, 3], "m": 0, "uv": [[0, 0], [1, 1], [0, 1]]},
        ],
    }
    cleaned, stats = clean_floor_payload(payload)
    assert len(cleaned["faces"]) == 2
    assert stats["passthrough_faces"] == 2


def test_zero_hole_area_gate_fallback_preserves_original(monkeypatch):
    from tools.v3_engine import planar_rebuilder

    payload = _make_grid_wall_with_tjunctions()
    # Force _build_clean_polygons to drop half the area -> gate MUST reject and fall back!
    monkeypatch.setattr(planar_rebuilder, "_build_clean_polygons", lambda poly, mode="ngon": [])
    cleaned, stats = planar_rebuilder.clean_floor_payload(payload)
    assert stats["planes_fallback"] >= 1
    total_area = sum(_poly_area_3d(cleaned["verts"], f["v"]) for f in cleaned["faces"])
    assert abs(total_area - 12.0) < 1e-4


def test_planar_merge_seam_weld_default_clamped_to_agents_rule(monkeypatch):
    """AGENTS.md §4 forbids welding above 0.1 mm (0.0001 m) by default."""
    for mod in ("bpy", "bmesh", "mathutils", "mathutils.geometry"):
        if mod not in sys.modules:
            stub = types.ModuleType(mod)
            if mod == "mathutils":
                stub.Vector = object
            if mod == "mathutils.geometry":
                stub.intersect_point_tri_2d = object
                stub.tessellate_polygon = object
            monkeypatch.setitem(sys.modules, mod, stub)
    cleaner_path = (
        pathlib.Path(__file__).resolve().parents[1] / "planar_merge_and_seam_cleaner.py"
    )
    spec = importlib.util.spec_from_file_location("_cleaner_test_mod", cleaner_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)

    monkeypatch.setattr(sys, "argv", ["blender", "--", "--blend", "dummy.blend"])
    args = mod.parse_args()
    assert args.seam_weld <= 0.0001, f"Default seam_weld {args.seam_weld} violates AGENTS.md §4 (<= 0.0001m)"


def test_sculta_bridge_build_inspect_and_qa_sheet():
    from tools.v3_engine.sculta_bridge import (
        build_brep_solid,
        find_sculta_bin,
        inspect_glb,
        render_qa_sheet,
    )

    sculta_exe = find_sculta_bin()
    assert sculta_exe.exists(), f"Native sculta binary missing at {sculta_exe}"

    out_dir = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\sculta_test_smoke")
    out_dir.mkdir(parents=True, exist_ok=True)
    glb_path = out_dir / "wall_opening.glb"
    png_path = out_dir / "wall_opening_quad.png"
    svg_path = out_dir / "wall_opening_blueprint.svg"

    script = 'units("m")\nwall = box(4.0, 0.3, 3.0, z0=0.0) | cut(box(1.2, 0.5, 1.5, at=(0.0, 0.0, 1.25)))\n'
    build_res = build_brep_solid(script, out_glb=glb_path)
    assert build_res["ok"] is True
    assert glb_path.exists() and glb_path.stat().st_size > 100

    insp = inspect_glb(glb_path, section_zs=[0.2, 1.25])
    assert insp["watertight"] is True
    assert insp["non_manifold"] == 0
    assert insp["bbox_size"][0] == pytest.approx(4.0, abs=0.01)
    assert insp["bbox_size"][2] == pytest.approx(3.0, abs=0.01)
    assert len(insp["sections"]) == 2
    # Bottom slice at z=0.2 is solid 4.0*0.3=1.2m2; window slice at z=1.25 is (4.0-1.2)*0.3=0.84m2
    assert insp["sections"][0]["area"] == pytest.approx(1.2, abs=0.05)
    assert insp["sections"][1]["area"] == pytest.approx(0.84, abs=0.05)

    qa = render_qa_sheet(glb_path, out_png=png_path, out_svg=svg_path)
    assert qa["ok"] is True
    assert png_path.exists() and png_path.stat().st_size > 1000
    assert svg_path.exists() and svg_path.stat().st_size > 500


def test_integer_uv_tile_shift_and_sliver_first_ordering_merge_cleanly():
    """Sliver with 0.4deg float noise appearing first + integer-shifted repeating UVs must still merge to 1 quad."""
    from tools.v3_engine.planar_rebuilder import clean_floor_payload

    verts = [
        # Tiny sliver first (with 0.0002m Z wobble ~ 0.4 deg tilt)
        [0.0, 0.0, 0.0],
        [0.03, 0.0, 0.0],
        [0.0, 0.03, 0.0002],
        # Big quad half 1 (base UVs)
        [0.0, 0.0, 0.0],
        [10.0, 0.0, 0.0],
        [10.0, 5.0, 0.0],
        # Big quad half 2 (integer-shifted repeating UVs: u+78, v-12)
        [0.0, 0.0, 0.0],
        [10.0, 5.0, 0.0],
        [0.0, 5.0, 0.0],
    ]
    faces = [
        {"v": [0, 1, 2], "m": 0, "uv": [[0.0, 0.0], [0.03, 0.0], [0.0, 0.03]]},
        {"v": [3, 4, 5], "m": 0, "uv": [[0.0, 0.0], [10.0, 0.0], [10.0, 5.0]]},
        {"v": [6, 7, 8], "m": 0, "uv": [[78.0, -12.0], [88.0, -7.0], [78.0, -7.0]]},
    ]
    payload = {"object_name": "SliverFirst", "materials": ["minecraft_concrete_white_-146"], "verts": verts, "faces": faces}
    cleaned, _stats = clean_floor_payload(payload)
    assert len(cleaned["faces"]) == 1
    assert len(cleaned["faces"][0]["v"]) == 4
    assert abs(_poly_area_3d(cleaned["verts"], cleaned["faces"][0]["v"]) - 50.0) < 1e-4


def test_unify_plane_uvs_merges_solidifier_fractured_wall_onto_dominant_uv():
    """--unify-plane-uvs merges solidifier-patched UV-fractured triangles onto the dominant wall UV matrix."""
    from tools.v3_engine.planar_rebuilder import clean_floor_payload

    verts = [
        [0.0, 0.0, 0.0], [8.0, 0.0, 0.0], [8.0, 0.0, 3.0], [0.0, 0.0, 3.0],
        [8.0, 0.0, 0.0], [10.0, 0.0, 0.0], [10.0, 0.0, 3.0], [8.0, 0.0, 3.0],
    ]
    faces = [
        # Dominant 8x3=24m2 region: uv = (0.5*x, 0.5*z)
        {"v": [0, 1, 2], "m": 0, "uv": [[0.0, 0.0], [4.0, 0.0], [4.0, 1.5]]},
        {"v": [0, 2, 3], "m": 0, "uv": [[0.0, 0.0], [4.0, 1.5], [0.0, 1.5]]},
        # Small 2x3=6m2 solidifier-patched region with different world-meter UV scale (1.0*x, 1.0*z)
        {"v": [4, 5, 6], "m": 0, "uv": [[8.0, 0.0], [10.0, 0.0], [10.0, 3.0]]},
        {"v": [4, 6, 7], "m": 0, "uv": [[8.0, 0.0], [10.0, 3.0], [8.0, 3.0]]},
    ]
    payload = {"object_name": "FracturedWall", "materials": ["minecraft_concrete_white_-146"], "verts": verts, "faces": faces}
    cleaned, _stats = clean_floor_payload(payload, unify_plane_uvs=True)
    assert len(cleaned["faces"]) == 1
    assert len(cleaned["faces"][0]["v"]) == 4
    # Dominant UV scale (0.5*x, 0.5*z) applied uniformly across the full 10x3 wall!
    for vi, uv in zip(cleaned["faces"][0]["v"], cleaned["faces"][0]["uv"]):
        x, _y, z = cleaned["verts"][vi]
        assert abs(uv[0] - 0.5 * x) < 1e-4
        assert abs(uv[1] - 0.5 * z) < 1e-4


def test_oblique_wall_far_from_origin_merges_jittered_needles():
    """An oblique angled wall 130 m from world origin with 0.5 mm-wide jittered needle triangles
    (0.05-0.2 deg normal noise) must merge cleanly into a single 4-vertex quad."""
    from tools.v3_engine.planar_rebuilder import clean_floor_payload

    # Oblique wall normal [-0.7863, 0.6178, 0.0], tangent u = [0.6178, 0.7863, 0.0], v = [0, 0, 1]
    u = (0.617828, 0.786313, 0.0)
    n = (-0.786313, 0.617828, 0.0)
    origin = (-98.0, 76.0, 37.45)  # ~130 m from world origin, matching ARCHI_Floor_2F

    def pt(s: float, z: float, dn: float = 0.0) -> list[float]:
        return [
            origin[0] + u[0] * s + n[0] * dn,
            origin[1] + u[1] * s + n[1] * dn,
            origin[2] + z,
        ]

    # Main 8m x 1m wall split into 2 tris + a 7m-long 0.002m-wide needle strip along the bottom edge
    # with 0.00008 m normal jitter (which at 130m from origin shifts raw d = c@n by > 50 mm!)
    verts = [
        pt(0.0, 0.002), pt(8.0, 0.002), pt(8.0, 1.0), pt(0.0, 1.0),
        pt(0.0, 0.0), pt(8.0, 0.0), pt(8.0, 0.002, dn=0.00005), pt(0.0, 0.002, dn=-0.00004),
    ]
    faces = [
        {"v": [0, 1, 2], "m": 0, "uv": [[0.0, 0.002], [8.0, 0.002], [8.0, 1.0]]},
        {"v": [0, 2, 3], "m": 0, "uv": [[0.0, 0.002], [8.0, 1.0], [0.0, 1.0]]},
        {"v": [4, 5, 6], "m": 0, "uv": [[0.0, 0.0], [8.0, 0.0], [8.0, 0.002]]},
        {"v": [4, 6, 7], "m": 0, "uv": [[0.0, 0.0], [8.0, 0.002], [0.0, 0.002]]},
    ]
    payload = {"object_name": "ObliqueWall130m", "materials": ["minecraft_concrete_white_-147"], "verts": verts, "faces": faces}
    cleaned, stats = clean_floor_payload(payload, plane_tol=0.0008, unify_plane_uvs=True)
    assert len(cleaned["faces"]) == 1
    assert len(cleaned["faces"][0]["v"]) == 4
    assert stats["planes_fallback"] == 0
    assert abs(_poly_area_3d(cleaned["verts"], cleaned["faces"][0]["v"]) - 8.0) < 1e-3


