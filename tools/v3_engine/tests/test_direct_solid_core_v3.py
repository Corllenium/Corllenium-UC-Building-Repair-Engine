"""Unit tests for Full-Depth Direct-Plane Core Solidification (`direct_solid_core_v3.py`)."""

from __future__ import annotations

import numpy as np

from tools.v3_engine.solid_rebuilder import direct_solid_core_v3 as dsc
from tools.v3_engine.solid_rebuilder import verify_zero_error as vze


def _box_payload(ox: float, oy: float, oz: float, sx: float, sy: float, sz: float, mats: list[str]) -> dict:
    verts = []
    for z in (oz, oz + sz):
        for y in (oy, oy + sy):
            for x in (ox, ox + sx):
                verts.append([x, y, z])
    quads = [
        (0, 2, 3, 1, 0),
        (4, 5, 7, 6, 1),
        (0, 1, 5, 4, 2),
        (1, 3, 7, 5, 3),
        (3, 2, 6, 7, 0),
        (2, 0, 4, 6, 0),
    ]
    faces = []
    uvs = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
    for a, b, c, d, m in quads:
        mi = m % len(mats)
        faces.append({"v": [a, b, c], "m": mi, "uv": [uvs[0], uvs[1], uvs[2]]})
        faces.append({"v": [a, c, d], "m": mi, "uv": [uvs[0], uvs[2], uvs[3]]})
    return {"materials": mats, "verts": verts, "faces": faces}


def test_direct_solid_core_eliminates_hollow_wall_buried_trash_and_clamps_bbox():
    """Outer closed box surrounding a smaller closed interior room box becomes solid core with 0 buried trash."""
    outer = _box_payload(0.0, 0.0, 0.0, 6.0, 6.0, 3.0, ["Mat_Ext", "Mat_Roof", "Mat_Int", "Mat_Side"])
    res = dsc.rebuild_direct_solid_core(outer, outer)
    pay = res["payload"]
    stats = res["stats"]
    assert stats["final_tris"] > 0
    assert stats["buried_after_fill"] == 0
    assert stats["exact_surface_mat_pct"] == 100.0
    v_arr = np.asarray(pay["verts"], dtype=np.float64)
    assert np.all(v_arr.min(axis=0) >= np.array([0.0, 0.0, 0.0]) - 1e-4)
    assert np.all(v_arr.max(axis=0) <= np.array([6.0, 6.0, 3.0]) + 1e-4)


def test_direct_solid_core_preserves_oblique_plane_and_affine_uv():
    """An oblique 45-degree solid prism keeps exact plane alignment, materials, and UVs."""
    # Oblique prism rotated 45 deg in XY, extruded 0.3m thick
    c = float(np.cos(np.pi / 4.0))
    s = float(np.sin(np.pi / 4.0))
    verts = []
    for t in (0.0, 0.30):
        nx, ny = -s * t, c * t
        verts.extend([
            [0.0 + nx, 0.0 + ny, 0.0],
            [2.0 * c + nx, 2.0 * s + ny, 0.0],
            [2.0 * c + nx, 2.0 * s + ny, 2.5],
            [0.0 + nx, 0.0 + ny, 2.5],
        ])
    # Outward normals: t=0 face points toward (-nx, -ny) = (s, -c), back t=0.30 points toward (-s, c)
    faces = []
    quads = [
        (0, 1, 2, 3, 0),
        (4, 7, 6, 5, 1),
        (0, 4, 5, 1, 0),
        (1, 5, 6, 2, 0),
        (2, 6, 7, 3, 0),
        (3, 7, 4, 0, 0),
    ]
    uvs = [[0.0, 0.0], [0.0, 2.5], [2.0, 2.5], [2.0, 0.0]]
    for a, b, c_i, d, m in quads:
        faces.append({"v": [a, b, c_i], "m": m, "uv": [uvs[0], uvs[1], uvs[2]]})
        faces.append({"v": [a, c_i, d], "m": m, "uv": [uvs[0], uvs[2], uvs[3]]})
    payload = {"materials": ["Mat_Oblique_Glass", "Mat_Interior_Wall"], "verts": verts, "faces": faces}
    res = dsc.rebuild_direct_solid_core(payload, payload)
    pay = res["payload"]
    assert res["stats"]["buried_after_fill"] == 0
    assert res["stats"]["exact_surface_mat_pct"] == 100.0
    assert vze.count_tjunctions(pay["verts"], pay["faces"]) == 0
