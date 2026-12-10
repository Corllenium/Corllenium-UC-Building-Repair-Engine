from __future__ import annotations

from pathlib import Path
import tempfile

import numpy as np

from engine.fixes.planar_architectural_clean import (
    extend_overhang_facade_to_base,
    purge_buried_inner_shells_and_partitions,
    rebuild_clean_architectural_polygons,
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
