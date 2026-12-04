"""Regression test: roof-capped floor must not misidentify roof as z_floor or strip columns/walls."""
from __future__ import annotations

import numpy as np

from engine.model import MeshData
from engine.topo.planes import face_normals
from tools.build_real_v2_floor import (
    _dominant_walkable_floor_z,
    blender_zup_metres_to_ckpt17,
    ckpt17_to_blender_zup_metres,
    polish_floor_structural_solids,
)


def test_roof_capped_floor_preserves_columns_and_picks_walkable_z():
    """Synthetic 10F layout: bottom soffit Z=84.2, walkable slab Z=85.2, roof lid Z=90.0 (larger), tall white-concrete columns Z=[85.2, 90.0]."""
    pos: list[list[float]] = []
    fv: list[list[int]] = []
    fmat: list[int] = []

    def add_box(x0, x1, y0, y1, z0, z1, mat_id):
        b = len(pos)
        pos.extend([
            [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
            [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
        ])
        quads = [
            (0, 3, 2, 1),  # bottom -Z
            (4, 5, 6, 7),  # top +Z
            (0, 1, 5, 4),  # south -Y
            (1, 2, 6, 5),  # east +X
            (2, 3, 7, 6),  # north +Y
            (3, 0, 4, 7),  # west -X
        ]
        for a, b0, c, d in quads:
            fv.append([b + a, b + b0, b + c])
            fv.append([b + a, b + c, b + d])
            fmat.extend([mat_id, mat_id])

    # Walkable floor slab (10x10m = 100 m2 at Z=85.2, down bottom at Z=84.2, mat 1 = concrete)
    add_box(0.0, 10.0, 0.0, 10.0, 84.2, 85.2, 1)
    # Larger closed roof lid (12x12m = 144 m2 at Z=90.0, mat 1 = concrete)
    add_box(-1.0, 11.0, -1.0, 11.0, 89.2, 90.0, 1)
    # Tall vertical structural columns using mat 1 from Z=85.2 to 89.2
    for cx in (2.0, 7.0):
        add_box(cx, cx + 1.0, 3.0, 4.0, 85.2, 89.2, 1)

    mesh = MeshData(
        positions=np.asarray(pos, dtype=np.float64),
        face_v=np.asarray(fv, dtype=np.int64),
        uvs=np.zeros((1, 2), dtype=np.float64),
        face_vt=np.zeros((len(fv), 3), dtype=np.int64),
        normals=np.zeros((0, 3), dtype=np.float64),
        face_vn=np.full((len(fv), 3), -1, dtype=np.int64),
        materials=["unused", "conc_white"],
        face_material=np.asarray(fmat, dtype=np.int64),
        face_line=np.arange(len(fv), dtype=np.int64),
        name="synthetic_roof_floor",
        mtllib="synthetic.mtl",
        coord_decimals=5,
        sig_digits=5,
    )

    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    z_fl, dom_m = _dominant_walkable_floor_z(mesh, fn)
    assert abs(z_fl - 85.2) < 0.05, f"Expected walkable floor 85.2, got {z_fl} (dom_m={dom_m})"

    before_n = mesh.n_faces
    out_m, stats = polish_floor_structural_solids(mesh)
    assert stats["apron_tris_rebuilt"] == 0
    assert out_m.n_faces == before_n

    # Verify coordinate round-trip bijection between CKPT17 inches and Blender Z-up metres
    pts_in = np.array([[100.0, -250.0, 3354.33]], dtype=np.float64)
    rt = blender_zup_metres_to_ckpt17(ckpt17_to_blender_zup_metres(pts_in))
    assert np.allclose(rt, pts_in, atol=1e-9)


def test_disconnected_terrace_and_sills_do_not_trigger_subfloor_cavity_purge():
    """Stepped 100m2 terrace (32.2m) + disconnected 80m2 sills (33.95m) + 350m2 top deck (35.2m) must NOT purge lower walls."""
    pos: list[list[float]] = []
    fv: list[list[int]] = []
    fmat: list[int] = []

    def add_box(x0, x1, y0, y1, z0, z1, mat_id):
        b = len(pos)
        pos.extend([
            [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
            [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
        ])
        for a, b0, c, d in [
            (0, 3, 2, 1), (4, 5, 6, 7),
            (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7),
        ]:
            fv.append([b + a, b + b0, b + c])
            fv.append([b + a, b + c, b + d])
            fmat.extend([mat_id, mat_id])

    # Walkable slab 40x40m at Z=31.20
    add_box(0.0, 40.0, 0.0, 40.0, 30.20, 31.20, 1)
    # Disconnected 10x10m (100m2) stepped terrace at Z=32.20
    add_box(1.0, 11.0, 1.0, 11.0, 31.20, 32.20, 1)
    # Disconnected 10x8m (80m2) sill/ledge at Z=33.95 (would sum to 180m2 >= 150m2 without connected check)
    add_box(20.0, 30.0, 20.0, 28.0, 33.70, 33.95, 2)
    # Upper terrace/ceiling deck 20x18m (360m2) at Z=35.20
    add_box(1.0, 21.0, 12.0, 30.0, 35.00, 35.20, 1)
    # Vertical baseboard wall under 35.20m deck at Z=[31.20, 32.40]
    add_box(4.0, 18.0, 15.0, 15.4, 31.20, 32.40, 2)

    mesh = MeshData(
        positions=np.asarray(pos, dtype=np.float64),
        face_v=np.asarray(fv, dtype=np.int64),
        uvs=np.zeros((1, 2), dtype=np.float64),
        face_vt=np.zeros((len(fv), 3), dtype=np.int64),
        normals=np.zeros((0, 3), dtype=np.float64),
        face_vn=np.full((len(fv), 3), -1, dtype=np.int64),
        materials=["unused", "quartz_top", "conc_white"],
        face_material=np.asarray(fmat, dtype=np.int64),
        face_line=np.arange(len(fv), dtype=np.int64),
        name="synthetic_gym1f",
        mtllib="synthetic.mtl",
        coord_decimals=5,
        sig_digits=5,
    )

    before_n = mesh.n_faces
    out_m, stats = polish_floor_structural_solids(mesh)
    assert stats["subfloor_hidden_ribs_purged"] == 0, stats
    assert out_m.n_faces == before_n
