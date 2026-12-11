from __future__ import annotations

from pathlib import Path
import tempfile

import numpy as np

from engine.fixes.planar_architectural_clean import (
    extend_overhang_facade_to_base,
    measure_clean_poly_edit_mode_probes,
    purge_buried_inner_shells_and_partitions,
    purge_loose_micro_fragments,
    purge_post_boolean_sealed_cavities,
    purge_raw_buried_and_cavity_faces,
    rebuild_clean_architectural_polygons,
    rebuild_clean_planar_boolean,
    repair_north_roof_ledge_and_parapet,
    smooth_circular_pillars,
    strip_redundant_grid_cladding_panels,
    write_polygonal_obj,
)
from engine.model import MeshData


def _make_mesh_from_tris(tris: list[tuple[list[tuple[float, float, float]], str]]) -> MeshData:
    pos_list: list[list[float]] = []
    uv_list: list[list[float]] = []
    norm_list: list[list[float]] = []
    fv: list[list[int]] = []
    fvt: list[list[int]] = []
    fvn: list[list[int]] = []
    fmat: list[int] = []
    mats: list[str] = []
    mat_idx: dict[str, int] = {}

    for tri_pts, mat_name in tris:
        if mat_name not in mat_idx:
            mat_idx[mat_name] = len(mats)
            mats.append(mat_name)
        mi = mat_idx[mat_name]
        p0, p1, p2 = (np.asarray(p, dtype=np.float64) for p in tri_pts)
        n = np.cross(p1 - p0, p2 - p0)
        nl = float(np.linalg.norm(n))
        n = (n / nl) if nl > 1e-12 else np.array([0.0, 0.0, 1.0])
        ni = len(norm_list)
        norm_list.append(n.tolist())
        vb = len(pos_list)
        for p in tri_pts:
            pos_list.append([float(p[0]), float(p[1]), float(p[2])])
            uv_list.append([float(p[0] + p[1]), float(p[2])])
        fv.append([vb, vb + 1, vb + 2])
        fvt.append([vb, vb + 1, vb + 2])
        fvn.append([ni, ni, ni])
        fmat.append(mi)

    return MeshData(
        name="TestMesh",
        positions=np.asarray(pos_list, dtype=np.float64),
        uvs=np.asarray(uv_list, dtype=np.float64),
        normals=np.asarray(norm_list, dtype=np.float64),
        face_v=np.asarray(fv, dtype=np.int64),
        face_vt=np.asarray(fvt, dtype=np.int64),
        face_vn=np.asarray(fvn, dtype=np.int64),
        face_material=np.asarray(fmat, dtype=np.int64),
        face_line=np.arange(1, len(fv) + 1, dtype=np.int64),
        materials=mats,
        mtllib=None,
        coord_decimals=5,
        sig_digits=5,
        units="metres",
    )


def _add_box(tris: list, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float, mat: str) -> None:
    # CCW outward faces
    quads = [
        ([(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)]),  # -Y
        ([(x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)]),  # +Y
        ([(x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)]),  # -X
        ([(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)]),  # +X
        ([(x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0)]),  # -Z
        ([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]),  # +Z
    ]
    for q in quads:
        tris.append(([q[0], q[1], q[2]], mat))
        tris.append(([q[0], q[2], q[3]], mat))


def test_grid_wall_and_buried_shell_collapse_to_single_quad() -> None:
    tris: list = []
    # 4x4 grid of 1x1 exterior wall quads on closed room box [0..4] x [0..4] x [0..4]
    # Front wall y=0 facing -Y
    for x in range(4):
        for z in range(4):
            tris.append(([(x, 0.0, z), (x + 1.0, 0.0, z), (x + 1.0, 0.0, z + 1.0)], "wall_white"))
            tris.append(([(x, 0.0, z), (x + 1.0, 0.0, z + 1.0), (x, 0.0, z + 1.0)], "wall_white"))
    # Remaining exterior walls of box + solid 3cm inner buried double-shell inside thickness y=0.03..0.25
    tris.append(([(4, 4, 0), (0, 4, 0), (0, 4, 4)], "wall_white"))
    tris.append(([(4, 4, 0), (0, 4, 4), (4, 4, 4)], "wall_white"))
    tris.append(([(0, 4, 0), (0, 0, 0), (0, 0, 4)], "wall_white"))
    tris.append(([(0, 4, 0), (0, 0, 4), (0, 4, 4)], "wall_white"))
    tris.append(([(4, 0, 0), (4, 4, 0), (4, 4, 4)], "wall_white"))
    tris.append(([(4, 0, 0), (4, 4, 4), (4, 0, 4)], "wall_white"))
    tris.append(([(0, 4, 0), (4, 4, 0), (4, 0, 0)], "wall_white"))
    tris.append(([(0, 4, 0), (4, 0, 0), (0, 0, 0)], "wall_white"))
    tris.append(([(0, 0, 4), (4, 0, 4), (4, 4, 4)], "wall_white"))
    tris.append(([(0, 0, 4), (4, 4, 4), (0, 4, 4)], "wall_white"))
    # Interior room-facing front wall at y=0.20 (forming a hollow 20cm thick wall [0.0..0.20])
    tris.append(([(4, 0.20, 0), (0, 0.20, 0), (0, 0.20, 4)], "wall_white"))
    tris.append(([(4, 0.20, 0), (0, 0.20, 4), (4, 0.20, 4)], "wall_white"))
    # Buried internal 3cm double-shell inside the 20cm wall thickness y=0.03..0.15
    _add_box(tris, 0.2, 0.03, 0.2, 3.8, 0.15, 3.8, "wall_white")

    m = _make_mesh_from_tris(tris)
    cleaned, stats = purge_buried_inner_shells_and_partitions(m, unit_scale_m=1.0, max_passes=2)
    assert stats["removed"] == 12  # All 12 buried internal triangles stripped; exterior + room wall preserved

    poly_mesh, tri_mesh, rstats = rebuild_clean_architectural_polygons(cleaned)
    assert len(poly_mesh.faces_v) == 7  # 6 outer faces + 1 interior room wall at y=0.20
    assert all(len(fv) == 4 for fv in poly_mesh.faces_v)
    assert rstats["polys"] == 7
    assert tri_mesh.n_faces == 14


def test_wall_with_two_windows_slices_without_diagonals() -> None:
    from shapely.geometry import box as sbox

    wall = sbox(0.0, 0.0, 10.0, 4.0)
    win1 = sbox(1.5, 1.0, 3.5, 2.8)
    win2 = sbox(6.0, 1.0, 8.0, 2.8)
    wall_with_holes = wall.difference(win1).difference(win2)

    from engine.fixes.planar_architectural_clean import _slice_polygon_hole_free

    parts = _slice_polygon_hole_free(wall_with_holes)
    assert all(len(p.interiors) == 0 for p in parts)
    assert np.isclose(sum(p.area for p in parts), wall_with_holes.area, atol=1e-5)
    # Every slice edge must be strictly horizontal or vertical (0 diagonals)
    for p in parts:
        coords = list(p.exterior.coords)
        for i in range(len(coords) - 1):
            dx = abs(coords[i + 1][0] - coords[i][0])
            dy = abs(coords[i + 1][1] - coords[i][1])
            assert min(dx, dy) < 1e-6


def test_sloped_pitched_roof_rows_merge_into_single_quad() -> None:
    tris: list = []
    # 8 rows of 1m blocks sloped smoothly at ~10 deg (dz/dx = 0.1)
    for ix in range(8):
        x0, x1 = float(ix), float(ix + 1)
        z0, z1 = 10.0 + 0.1 * x0, 10.0 + 0.1 * x1
        tris.append(([(x0, 0.0, z0), (x1, 0.0, z1), (x1, 4.0, z1)], "roof_white"))
        tris.append(([(x0, 0.0, z0), (x1, 4.0, z1), (x0, 4.0, z0)], "roof_white"))

    m = _make_mesh_from_tris(tris)
    poly_mesh, tri_mesh, _ = rebuild_clean_architectural_polygons(m)
    assert len(poly_mesh.faces_v) == 1
    assert len(poly_mesh.faces_v[0]) == 4
    assert tri_mesh.n_faces == 2


def test_write_polygonal_obj_and_area_parity() -> None:
    tris: list = []
    _add_box(tris, 0.0, 0.0, 0.0, 3.0, 2.0, 5.0, "conc")
    m = _make_mesh_from_tris(tris)
    poly_mesh, tri_mesh, _ = rebuild_clean_architectural_polygons(m)

    with tempfile.TemporaryDirectory() as tmpd:
        p = Path(tmpd) / "clean.obj"
        write_polygonal_obj(poly_mesh, p)
        txt = p.read_text(encoding="utf-8")
        face_lines = [ln for ln in txt.splitlines() if ln.startswith("f ")]
        assert len(face_lines) == 6
        assert all(len(ln.split()) == 5 for ln in face_lines)  # 'f' + 4 vertices per quad

    pts = tri_mesh.positions[tri_mesh.face_v]
    area = float(0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1).sum())
    assert np.isclose(area, 2.0 * (3 * 2 + 2 * 5 + 3 * 5), atol=1e-4)


def test_extend_overhang_facade_to_base_extrudes_cantilever() -> None:
    tris: list = []
    # Ground wing y in [-10, 0], x in [0, 10], z in [2.0, 4.75]
    _add_box(tris, 0.0, -10.0, 2.0, 10.0, 0.0, 4.75, "minecraft_concrete_white_-1")
    # Overhanging upper box x in [2, 8], y in [0, 5], z in [4.75, 8.0]
    _add_box(tris, 2.0, 0.0, 4.75, 8.0, 5.0, 8.0, "minecraft_concrete_white_-1")
    m = _make_mesh_from_tris(tris)

    extended, added = extend_overhang_facade_to_base(m, z_overhang=4.75, z_base=2.00, x_wing_max=10.0, y_wing_min=-10.0)
    assert added > 0
    # Verify vertical walls & bottom cap now reach Z=2.00 at y=5.0
    pos = extended.positions[extended.face_v]
    near_y5 = (np.abs(pos[:, :, 1].mean(axis=1) - 5.0) < 0.05) & (pos[:, :, 2].min(axis=1) < 2.1)
    assert near_y5.any()


def test_planar_boolean_resolves_cross_material_coplanar_without_diagonals() -> None:
    tris: list = []
    # Two coplanar opposing/overlapping faces on x=0 (+X exterior littletiles, -X concrete behind)
    # 4x4m outer concrete wall + 2x2m centered littletiles inlay on the exact same plane
    tris.append(([(0.0, 0.0, 0.0), (0.0, 4.0, 0.0), (0.0, 4.0, 4.0)], "minecraft_concrete_white_-1"))
    tris.append(([(0.0, 0.0, 0.0), (0.0, 4.0, 4.0), (0.0, 0.0, 4.0)], "minecraft_concrete_white_-1"))
    # Exact back-to-back overlapping inlay on x=0 with opposite normal (-X)
    tris.append(([(0.0, 1.0, 1.0), (0.0, 3.0, 3.0), (0.0, 3.0, 1.0)], "littletiles_ltcolored0_-1"))
    tris.append(([(0.0, 1.0, 1.0), (0.0, 1.0, 3.0), (0.0, 3.0, 3.0)], "littletiles_ltcolored0_-1"))
    m = _make_mesh_from_tris(tris)

    poly_mesh, tri_mesh, _ = rebuild_clean_planar_boolean(m, raw_ref=m)
    probe = measure_clean_poly_edit_mode_probes(poly_mesh)
    assert probe["axis_aligned_diag_edges"] == 0
    # Verify non-overlapping area sums to exact 16.0 m^2 (4x4) with 0 double coverage
    pts = tri_mesh.positions[tri_mesh.face_v]
    area = float(0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1).sum())
    assert np.isclose(area, 16.0, atol=1e-4)


def test_raw_solid_hole_autofill_eliminates_punched_slivers() -> None:
    # RAW wall is a clean 4x4 solid wall on y=0
    raw_tris = [
        ([(0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (4.0, 0.0, 4.0)], "wall_white"),
        ([(0.0, 0.0, 0.0), (4.0, 0.0, 4.0), (0.0, 0.0, 4.0)], "wall_white"),
    ]
    raw_m = _make_mesh_from_tris(raw_tris)

    # Damaged mesh missing an inner 1x1 triangle hole inside [1..2] x [1..2]
    from shapely.geometry import Polygon as SPoly
    outer = SPoly([(0, 0), (4, 0), (4, 4), (0, 4)], holes=[[(1.2, 1.2), (1.8, 1.3), (1.4, 2.0)]])
    import mapbox_earcut
    coords = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0), (1.2, 1.2), (1.8, 1.3), (1.4, 2.0)]
    tri_idx = mapbox_earcut.triangulate_float64(np.array(coords), np.array([4, 7], dtype=np.uint32)).reshape(-1, 3)
    dmg_tris = [([(coords[i][0], 0.0, coords[i][1]) for i in (a, b, c)], "wall_white") for a, b, c in tri_idx]
    dmg_m = _make_mesh_from_tris(dmg_tris)

    poly_mesh, tri_mesh, stats = rebuild_clean_planar_boolean(dmg_m, raw_ref=raw_m)
    assert stats["holes_autofilled"] >= 1
    assert len(poly_mesh.faces_v) == 1
    assert len(poly_mesh.faces_v[0]) == 4
    probe = measure_clean_poly_edit_mode_probes(poly_mesh)
    assert probe["axis_aligned_diag_edges"] == 0


def test_smooth_circular_pillars_upgrades_16gon_to_32_smooth_cylinder() -> None:
    import math

    tris: list = []
    segs = 16
    cx, cy, r, z0, z1 = 10.0, -10.0, 0.5, 2.0, 8.0
    # 16-sided cylinder split into 2 Z bands (creates mid-column ring like RAW)
    for za, zb in ((z0, 5.0), (5.0, z1)):
        for k in range(segs):
            a0 = 2.0 * math.pi * k / segs
            a1 = 2.0 * math.pi * ((k + 1) % segs) / segs
            p0 = (cx + r * math.cos(a0), cy + r * math.sin(a0), za)
            p1 = (cx + r * math.cos(a1), cy + r * math.sin(a1), za)
            p2 = (cx + r * math.cos(a1), cy + r * math.sin(a1), zb)
            p3 = (cx + r * math.cos(a0), cy + r * math.sin(a0), zb)
            tris.append(([p0, p1, p2], "minecraft_concrete_white_-1"))
            tris.append(([p0, p2, p3], "minecraft_concrete_white_-1"))
    m = _make_mesh_from_tris(tris)
    poly_mesh, tri_mesh, _ = rebuild_clean_planar_boolean(m, raw_ref=m)
    s_poly, s_tri, pstats = smooth_circular_pillars(poly_mesh, tri_mesh, segments=32)
    assert pstats["pillars_smoothed"] == 1
    assert len(s_poly.faces_v) == 32
    assert all(grp == "SMOOTH_PILLARS" for grp in (s_poly.face_groups or []))
    assert s_tri.n_faces == 64


def test_safe_snap_close_preserves_narrow_slanted_polygon() -> None:
    from shapely.geometry import Polygon as SPoly
    from engine.fixes.planar_architectural_clean import _safe_snap_close

    narrow = SPoly([(0.0, 0.0), (0.025, 0.0), (0.025, 1.0), (0.015, 1.01), (0.0, 1.0)])
    res = _safe_snap_close(narrow, 0.05)
    assert not res.is_empty
    assert res.area >= 0.95 * narrow.area


def test_protect_axis_quad_pairs_keeps_paired_diagonal_partner() -> None:
    from engine.fixes.planar_architectural_clean import _protect_axis_quad_pairs

    pos = np.array([
        [0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 1.0, 1.0],
        [0.0, 0.0, 1.0],
    ], dtype=np.float64)
    fv = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
    fn = np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64)
    fmat = np.array([0, 0], dtype=np.int64)

    # Deleting only one triangle of the pair must protect it
    drop_one = np.array([True, False], dtype=bool)
    protected = _protect_axis_quad_pairs(pos, fv, fn, fmat, drop_one)
    assert protected == 1
    assert not drop_one.any()

    # Deletable when both triangles of the pair are dropped
    drop_both = np.array([True, True], dtype=bool)
    protected_both = _protect_axis_quad_pairs(pos, fv, fn, fmat, drop_both)
    assert protected_both == 0
    assert drop_both.all()


def test_minimal_binary_hole_split_avoids_chessboard_on_3_windows() -> None:
    from shapely.geometry import box as sbox
    from engine.fixes.planar_architectural_clean import _slice_polygon_hole_free

    wall = sbox(0.0, 0.0, 12.0, 6.0)
    win_u1 = sbox(2.0, 3.5, 4.0, 5.0)
    win_u2 = sbox(8.0, 3.5, 9.5, 5.0)
    win_low = sbox(3.5, 1.0, 7.5, 2.5)
    wall_with_3 = wall.difference(win_u1).difference(win_u2).difference(win_low)

    parts = _slice_polygon_hole_free(wall_with_3)
    assert all(len(p.interiors) == 0 for p in parts)
    assert np.isclose(sum(p.area for p in parts), wall_with_3.area, atol=1e-5)
    # Minimal binary hole splits should yield <= 6 clean hole-free polygons (vs chessboard grid)
    assert len(parts) <= 6


def test_angled_wall_consolidates_4mm_drifted_coplanar_rows() -> None:
    tris: list = []
    # 10m angled facade along (cos a, sin a) at n=(0.31622777, 0.94868330, 0) with 3mm d-drift between Z rows
    nx, ny = 0.316227766, 0.948683298
    tx, ty = ny, -nx  # tangent along wall
    for iz in range(6):
        d = -11.858 + (0.003 if iz % 2 == 1 else 0.0)
        z0, z1 = float(iz), float(iz + 1)
        p0 = (d * nx + 0.0 * tx, d * ny + 0.0 * ty, z0)
        p1 = (d * nx + 10.0 * tx, d * ny + 10.0 * ty, z0)
        p2 = (d * nx + 10.0 * tx, d * ny + 10.0 * ty, z1)
        p3 = (d * nx + 0.0 * tx, d * ny + 0.0 * ty, z1)
        tris.append(([p0, p1, p2], "minecraft_concrete_white_-1"))
        tris.append(([p0, p2, p3], "minecraft_concrete_white_-1"))
    m = _make_mesh_from_tris(tris)
    poly_mesh, tri_mesh, _ = rebuild_clean_planar_boolean(m, raw_ref=m)
    assert len(poly_mesh.faces_v) == 1
    assert len(poly_mesh.faces_v[0]) == 4
    assert tri_mesh.n_faces == 2


def test_strip_redundant_grid_cladding_panels_keeps_backing_wall() -> None:
    tris: list = []
    # Continuous 6x6 solid backing wall at X=9.96875 (+X)
    _add_box(tris, 9.0, 0.0, 0.0, 9.96875, 6.0, 6.0, "littletiles_ltcolored0_-1")
    # 16 detached 0.9375x0.9375 cladding tiles 3.125cm in front at X=10.0 (+X)
    for iy in range(4):
        for iz in range(4):
            y0, y1 = iy * 1.2 + 0.03125, iy * 1.2 + 0.96875
            z0, z1 = iz * 1.2 + 0.03125, iz * 1.2 + 0.96875
            _add_box(tris, 9.96875, y0, z0, 10.0, y1, z1, "littletiles_ltcolored0_-1")

    m = _make_mesh_from_tris(tris)
    poly_mesh, tri_mesh, _ = rebuild_clean_planar_boolean(m, raw_ref=m)
    before_p = len(poly_mesh.faces_v)
    out_poly, out_tri, stats = strip_redundant_grid_cladding_panels(poly_mesh, tri_mesh)
    assert stats["cladding_layers_stripped"] == 1
    assert stats["cladding_polys_removed"] >= 16
    assert len(out_poly.faces_v) < before_p
    # Backing +X wall at X=9.96875 must still exist intact (area 36 m^2)
    pos = out_poly.positions
    has_backing = any(
        abs(pos[fv][:, 0].mean() - 9.96875) < 0.005
        for fv in out_poly.faces_v
    )
    assert has_backing
    assert out_tri.n_faces < tri_mesh.n_faces


def test_geom_to_polys_unpacks_nested_geometry_collection() -> None:
    from shapely.geometry import GeometryCollection, LineString, MultiPolygon, box as sbox
    from engine.fixes.planar_architectural_clean import _geom_to_polys

    p1 = sbox(0.0, 0.0, 2.0, 2.0)
    p2 = sbox(5.0, 0.0, 7.0, 2.0)
    nested = GeometryCollection([MultiPolygon([p1, p2]), LineString([(0.0, 0.0), (1.0, 1.0)])])
    polys = _geom_to_polys(nested)
    assert len(polys) == 2
    assert np.isclose(sum(p.area for p in polys), 8.0, atol=1e-6)


def test_far_from_origin_tilted_wall_has_zero_lever_arm_drift() -> None:
    # Two adjacent coplanar triangles 60m from the origin with 0.15 deg normal jitter
    p0 = (45.0, -40.0, 20.0)
    p1 = (46.0, -39.5, 20.0)
    p2 = (46.0, -39.5, 22.0)
    ang = float(np.radians(0.15))
    dx = float(np.sin(ang) * 1.0)
    p3 = (45.0 + dx, -40.0, 22.0)
    tris = [
        ([p0, p1, p2], "minecraft_concrete_white_-1"),
        ([p0, p2, p3], "minecraft_concrete_white_-1"),
    ]
    m = _make_mesh_from_tris(tris)
    poly_mesh, tri_mesh, _ = rebuild_clean_planar_boolean(m, raw_ref=m)
    assert len(poly_mesh.faces_v) >= 1
    assert tri_mesh.n_faces >= 2
    in_pts = np.asarray([p0, p1, p2, p3], dtype=np.float64)
    # Every emitted vertex must stay within < 0.5 mm of its original triangle vertex
    for v in np.asarray(tri_mesh.positions, dtype=np.float64):
        d_min_mm = float(np.min(np.linalg.norm(in_pts - v[None, :], axis=1)) * 1000.0)
        assert d_min_mm < 0.5


def test_repair_north_roof_ledge_and_parapet_closes_trough_and_slopes_parapet() -> None:
    nx, ny = 0.31622776601683794, 0.9486832980505138

    def _y_on(x: float, d: float) -> float:
        return (d - nx * x) / ny

    tris: list = []
    # Seed trough cover quad stopping 2.5cm shy of d=-13.282 and short at X=40.31
    p0 = (6.25, _y_on(6.25, -13.257), 29.75)
    p1 = (40.31, _y_on(40.31, -13.257), 29.75)
    p2 = (40.31, _y_on(40.31, -12.338), 29.75)
    p3 = (6.25, _y_on(6.25, -12.338), 29.75)
    tris.append(([p0, p2, p1], "minecraft_concrete_white_-1"))
    tris.append(([p0, p3, p2], "minecraft_concrete_white_-1"))
    # Seed coarse stepped white parapet top at Z=33.0 on X=[6..12]
    q0 = (6.0, _y_on(6.0, -13.282), 31.5)
    q1 = (12.0, _y_on(12.0, -13.282), 31.5)
    q2 = (12.0, _y_on(12.0, -13.282), 33.0)
    q3 = (6.0, _y_on(6.0, -13.282), 33.0)
    tris.append(([q0, q1, q2], "minecraft_concrete_white_-1"))
    tris.append(([q0, q2, q3], "minecraft_concrete_white_-1"))

    m = _make_mesh_from_tris(tris)
    out, stats = repair_north_roof_ledge_and_parapet(m)
    assert stats["trough_removed"] == 2
    assert stats["trough_added"] >= 12
    assert stats["parapet_clipped"] >= 1
    assert stats["parapet_added"] >= 16

    pos = np.asarray(out.positions, dtype=np.float64)
    fv = np.asarray(out.face_v, dtype=np.int64)
    pts = pos[fv]
    # Zero gap & flush inline extension to d=-13.756 (inner penthouse wall) and X=40.75 side shape
    trough_bot = pts[np.abs(pts[:, :, 2].mean(axis=1) - 29.75) < 0.01]
    assert trough_bot[:, :, 0].max() >= 40.749
    d_bot = trough_bot[:, :, 0] * nx + trough_bot[:, :, 1] * ny
    assert abs(float(d_bot.min()) - (-13.756)) < 0.002
    assert abs(float(d_bot.max()) - (-12.333)) < 0.002
    # Assert no face with Z_max <= 30.005 lies on d_pent_out=-13.282 with normal (+nx, +ny, 0)
    for fi in range(out.n_faces):
        fpts = pts[fi]
        if float(fpts[:, 2].max()) <= 30.005:
            df = fpts[:, 0] * nx + fpts[:, 1] * ny
            cr = np.cross(fpts[1] - fpts[0], fpts[2] - fpts[0])
            cl = float(np.linalg.norm(cr))
            if cl > 1e-9:
                fn = cr / cl
                is_old_step = abs(float(df.min()) - (-13.282)) < 0.002 and abs(float(df.max()) - (-13.282)) < 0.002
                assert not (is_old_step and (fn[0] * nx + fn[1] * ny) > 0.9), "Old d=-13.282 step face must not exist"
    # Ridge peak X=22.0 reaches Z=34.000 smoothly
    assert abs(float(pts[:, :, 2].max()) - 34.000) < 0.002


def test_purge_loose_micro_fragments_drops_only_tiny_scraps() -> None:
    tris: list = []
    # Main solid 4x4x4 box (should be 100% preserved)
    _add_box(tris, 0.0, 0.0, 0.0, 4.0, 4.0, 4.0, "minecraft_concrete_white_-1")
    # Floating tiny 2cm x 2cm micro-scrap quad (area ~0.0004 m^2, 2 tris)
    s0, s1, s2, s3 = (10.0, 10.0, 10.0), (10.02, 10.0, 10.0), (10.02, 10.02, 10.0), (10.0, 10.02, 10.0)
    tris.append(([s0, s1, s2], "littletiles_ltcolored0_-1"))
    tris.append(([s0, s2, s3], "littletiles_ltcolored0_-1"))

    m = _make_mesh_from_tris(tris)
    poly_m, tri_m, _ = rebuild_clean_planar_boolean(m, raw_ref=m)
    out_p, out_t, stats = purge_loose_micro_fragments(poly_m, tri_m, max_area_m2=0.005)
    assert stats["loose_tris_purged"] >= 2
    assert stats["loose_polys_purged"] >= 1
    assert out_t.n_faces == 12
    assert len(out_p.faces_v) == 6


def test_purge_loose_micro_fragments_welds_attached_trim_and_protects_exterior() -> None:
    tris: list = []
    # Main solid 4x4x4 box
    _add_box(tris, 0.0, 0.0, 0.0, 4.0, 4.0, 4.0, "minecraft_concrete_white_-1")
    # Small 3cm x 3cm trim cap sharing an edge with the box corner (4, 0, 0)-(4, 0.03, 0) within 0.4mm
    # (area = 0.0009 m^2 <= 0.005); 1mm weld attaches it cleanly so it must NEVER be deleted.
    t0 = (4.0004, 0.0, 0.0)
    t1 = (4.0304, 0.0, 0.0)
    t2 = (4.0304, 0.03, 0.0)
    t3 = (4.0004, 0.03, 0.0)
    tris.append(([t0, t1, t2], "littletiles_ltcolored0_-1"))
    tris.append(([t0, t2, t3], "littletiles_ltcolored0_-1"))
    # Detached exterior visible micro-scrap outside the box (protected when protect_exterior=True)
    e0, e1, e2, e3 = (10.0, 10.0, 10.0), (10.02, 10.0, 10.0), (10.02, 10.02, 10.0), (10.0, 10.02, 10.0)
    tris.append(([e0, e1, e2], "littletiles_ltcolored0_-1"))
    tris.append(([e0, e2, e3], "littletiles_ltcolored0_-1"))
    # Buried micro-scrap inside the closed 4x4x4 box (NOT exterior-visible -> must be purged)
    i0, i1, i2, i3 = (2.0, 2.0, 2.0), (2.02, 2.0, 2.0), (2.02, 2.02, 2.0), (2.0, 2.02, 2.0)
    tris.append(([i0, i1, i2], "littletiles_ltcolored0_-1"))
    tris.append(([i0, i2, i3], "littletiles_ltcolored0_-1"))

    m = _make_mesh_from_tris(tris)
    poly_m, tri_m, _ = rebuild_clean_planar_boolean(m, raw_ref=m)
    out_p, out_t, stats = purge_loose_micro_fragments(
        poly_m,
        tri_m,
        max_area_m2=0.005,
        weld_tol_m=0.001,
        protect_exterior=True,
    )
    assert stats["welded_verts_collapsed"] >= 1
    assert stats["exterior_protected"] >= 2
    assert stats["loose_tris_purged"] >= 2
    # Main box (12 tris) + attached trim cap (2 tris) + exterior protected scrap (2 tris) = 16 tris remain; buried scrap (2 tris) removed
    assert out_t.n_faces == 16
    assert len(out_p.faces_v) >= 7


def test_purge_post_boolean_sealed_cavities_drops_sealed_inner_plate_keeps_outer_shell() -> None:
    tris: list = []
    # Closed 4.0m x 0.6m x 1.2m solid wall/plenum cavity (height < 1.60m eye / 1.78m headroom so 0 room probes spawn inside)
    _add_box(tris, 0.0, 0.0, 0.0, 4.0, 0.6, 1.2, "minecraft_concrete_white_-1")
    # Inner vertical cavity plate sealed inside the cavity (Y=0.3, X=0.4..3.6, Z=0.2..1.0)
    p0, p1, p2, p3 = (0.4, 0.3, 0.2), (3.6, 0.3, 0.2), (3.6, 0.3, 1.0), (0.4, 0.3, 1.0)
    tris.append(([p0, p1, p2], "minecraft_concrete_white_-1"))
    tris.append(([p0, p2, p3], "minecraft_concrete_white_-1"))

    m = _make_mesh_from_tris(tris)
    poly_m, tri_m, _ = rebuild_clean_planar_boolean(m, raw_ref=m)
    out_p, out_t, stats = purge_post_boolean_sealed_cavities(poly_m, tri_m, raw_ref=m)
    assert stats["sealed_cavity_tris_purged"] >= 2
    assert stats["sealed_cavity_polys_purged"] >= 1
    assert out_t.n_faces == 12
    assert len(out_p.faces_v) == 6
