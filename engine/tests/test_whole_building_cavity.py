"""Tests for whole-building reachable-air visibility, registration cube removal, and sequential cavity cleanup."""
from __future__ import annotations

import numpy as np

from engine.fixes.whole_building_cavity import (
    clean_whole_building_cavities_sequential,
    compute_whole_building_visibility,
    strip_minecraft_registration_cubes,
)
from engine.model import MeshData


def _append_box(
    pos_list: list[list[float]],
    fv_list: list[list[int]],
    fmat_list: list[int],
    lo: tuple[float, float, float],
    hi: tuple[float, float, float],
    mat_id: int,
    *,
    inward: bool = False,
) -> list[int]:
    """Append an axis-aligned closed box (`inward=True` for interior room normals) and return face ids."""
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    base = len(pos_list)
    pos_list.extend([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ])
    quads = [
        (0, 3, 2, 1),  # -Z bottom
        (4, 5, 6, 7),  # +Z top
        (0, 1, 5, 4),  # -Y front
        (2, 3, 7, 6),  # +Y back
        (0, 4, 7, 3),  # -X left
        (1, 2, 6, 5),  # +X right
    ]
    fids: list[int] = []
    for a, b, c, d in quads:
        tris = ((a, c, b), (a, d, c)) if inward else ((a, b, c), (a, c, d))
        for i, j, k in tris:
            fids.append(len(fv_list))
            fv_list.append([base + i, base + j, base + k])
            fmat_list.append(mat_id)
    return fids


def _make_mesh(pos_list: list[list[float]], fv_list: list[list[int]], fmat_list: list[int], mats: list[str]) -> MeshData:
    n = len(fv_list)
    return MeshData(
        name="whole_building_test",
        positions=np.asarray(pos_list, dtype=np.float64),
        uvs=np.zeros((0, 2), dtype=np.float64),
        normals=np.zeros((0, 3), dtype=np.float64),
        face_v=np.asarray(fv_list, dtype=np.int64),
        face_vt=np.full((n, 3), -1, dtype=np.int64),
        face_vn=np.full((n, 3), -1, dtype=np.int64),
        face_material=np.asarray(fmat_list, dtype=np.int64),
        face_line=np.zeros(n, dtype=np.int64),
        materials=list(mats),
        mtllib=None,
        coord_decimals=5,
        sig_digits=5,
        units="metres",
    )


def test_strip_minecraft_registration_cubes_preserves_attached_orange() -> None:
    mats = ["concrete_white", "minecraft_wool_colored_orange_-1"]
    pos = [
        [0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [2.0, 0.0, 2.0], [0.0, 0.0, 2.0],  # attached white wall
        [2.0, 0.0, 2.0], [3.0, 0.0, 2.0], [3.0, 0.0, 3.0],                   # attached orange trim sharing [2,0,2]
    ]
    fv = [[0, 1, 2], [0, 2, 3], [2, 5, 6], [2, 6, 4]]
    pos[4] = [2.0, 0.0, 3.0]
    fmat = [0, 0, 1, 1]
    # Add floating isolated orange registration cube (12 tris) 3m away
    _append_box(pos, fv, fmat, (-4.0, -4.0, 5.0), (-3.5, -3.5, 5.5), 1, inward=False)

    mesh = _make_mesh(pos, fv, fmat, mats)
    out, n_drop = strip_minecraft_registration_cubes(mesh, unit_scale_m=1.0)
    assert n_drop == 12
    assert out.n_faces == 4
    assert int((out.face_material == 1).sum()) == 2


def test_whole_building_visibility_and_sequential_cavity_cleanup() -> None:
    mats = ["concrete_white", "minecraft_quartz_block_top", "minecraft_wool_colored_orange_-1"]
    pos: list[list[float]] = []
    fv: list[list[int]] = []
    fmat: list[int] = []

    # 1. Closed outer building envelope (12m x 12m x 8m)
    ext_fids = _append_box(pos, fv, fmat, (0.0, 0.0, 0.0), (12.0, 12.0, 8.0), 0, inward=False)

    # 2. Enclosed 1F & 2F walkable rooms inside 0.7m double walls (never visible from exterior)
    room1_fids = _append_box(pos, fv, fmat, (0.7, 0.7, 0.2), (11.3, 11.3, 3.8), 1, inward=True)
    room2_fids = _append_box(pos, fv, fmat, (0.7, 0.7, 4.2), (11.3, 11.3, 7.8), 1, inward=True)

    # 3. Sealed buried internal cavity boxes inside the 0.7m closed wall gap (between y=0 and y=0.7)
    cav1_fids = _append_box(pos, fv, fmat, (4.0, 0.15, 0.8), (8.0, 0.55, 3.2), 0, inward=False)
    cav2_fids = _append_box(pos, fv, fmat, (4.0, 0.15, 4.8), (8.0, 0.55, 7.2), 0, inward=False)

    # 4. Floating orange registration cube outside corner
    cube_fids = _append_box(pos, fv, fmat, (-3.0, -3.0, 9.0), (-2.4, -2.4, 9.6), 2, inward=False)

    mesh = _make_mesh(pos, fv, fmat, mats)
    bands = [("Floor_1F", 0.0, 4.0), ("Floor_2F", 4.0, 8.2)]

    vis = compute_whole_building_visibility(mesh, unit_scale_m=1.0, floor_bands_m=bands)
    assert vis["reachable_voxel_count"] > 0
    assert all(vis["visible"][f] for f in ext_fids), "Outer envelope must be visible"
    assert all(vis["visible"][f] for f in room1_fids), "Enclosed 1F room must be visible via reachable air"
    assert all(vis["visible"][f] for f in room2_fids), "Enclosed 2F room must be visible via reachable air"
    assert all(vis["buried_cavity"][f] for f in cav1_fids), "Sealed 1F wall cavity must be classified buried"
    assert all(vis["buried_cavity"][f] for f in cav2_fids), "Sealed 2F wall cavity must be classified buried"

    cleaned, stats = clean_whole_building_cavities_sequential(
        mesh,
        mesh,
        unit_scale_m=1.0,
        floor_bands_m=bands,
        n_int_dirs=32,
        n_ext_dirs=64,
    )
    assert stats["orange_cubes_dropped_v2"] == len(cube_fids)
    assert stats["buried_before"] >= len(cav1_fids) + len(cav2_fids)
    assert stats["buried_after"] == 0
    assert stats["total_cavity_removed"] >= len(cav1_fids) + len(cav2_fids)
    # Exterior envelope + 1F/2F enclosed room shells remain intact (12 + 12 + 12 = 36 tris)
    assert cleaned.n_faces == len(ext_fids) + len(room1_fids) + len(room2_fids)
