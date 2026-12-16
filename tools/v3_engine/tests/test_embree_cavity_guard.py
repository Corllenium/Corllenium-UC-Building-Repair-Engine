"""TDD regression tests for Engine V3 Embree Cavity Guard, D11/D13/D16/D18 cleanup, and V1 26-view guard."""
from __future__ import annotations

import pathlib
import sys
import numpy as np
import pytest

_WORKTREE_ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(_WORKTREE_ROOT) not in sys.path:
    sys.path.insert(0, str(_WORKTREE_ROOT))

from tools.v3_engine.embree_cavity_guard import (
    clean_cavity_and_orient_embree,
    verify_final_vs_original_v1_guard,
)
from tools.v3_engine.planar_rebuilder import clean_floor_payload
from tools.v3_engine.v3_meshmachine_full_repair import run_full_repair


def _make_box_tris(
    lo: tuple[float, float, float],
    hi: tuple[float, float, float],
    *,
    mat: int = 0,
    flip_faces: set[str] | None = None,
) -> tuple[list[list[float]], list[dict]]:
    """Create a closed axis-aligned box with outward-pointing normals (12 triangles)."""
    flip_faces = flip_faces or set()
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    verts = [
        [x0, y0, z0],  # 0
        [x1, y0, z0],  # 1
        [x1, y1, z0],  # 2
        [x0, y1, z0],  # 3
        [x0, y0, z1],  # 4
        [x1, y0, z1],  # 5
        [x1, y1, z1],  # 6
        [x0, y1, z1],  # 7
    ]
    quads = {
        "-Z": (0, 3, 2, 1),
        "+Z": (4, 5, 6, 7),
        "-Y": (0, 1, 5, 4),
        "+Y": (2, 3, 7, 6),
        "-X": (0, 4, 7, 3),
        "+X": (1, 2, 6, 5),
    }
    faces: list[dict] = []
    for side, (a, b, c, d) in quads.items():
        tris = [(a, b, c), (a, c, d)]
        if side in flip_faces:
            tris = [(t[0], t[2], t[1]) for t in tris]
        for v0, v1, v2 in tris:
            p0, p1, p2 = verts[v0], verts[v1], verts[v2]
            if side in ("-Z", "+Z"):
                uv = [[p0[0], p0[1]], [p1[0], p1[1]], [p2[0], p2[1]]]
            elif side in ("-Y", "+Y"):
                uv = [[p0[0], p0[2]], [p1[0], p1[2]], [p2[0], p2[2]]]
            else:
                uv = [[p0[1], p0[2]], [p1[1], p1[2]], [p2[1], p2[2]]]
            faces.append({"v": [v0, v1, v2], "m": mat, "uv": uv})
    return verts, faces


def _append_quad(
    verts: list[list[float]],
    faces: list[dict],
    pts: list[list[float]],
    mat: int = 0,
) -> None:
    base = len(verts)
    verts.extend(pts)
    uv_a = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]
    uv_b = [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
    faces.append({"v": [base, base + 1, base + 2], "m": mat, "uv": uv_a})
    faces.append({"v": [base, base + 2, base + 3], "m": mat, "uv": uv_b})


def test_sealed_hollow_wall_purges_trapped_d11_fin_with_zero_exterior_loss() -> None:
    """D11 trapped horizontal shelf fin + vertical baffle inside a sealed hollow wall must be
    100% removed while keeping all 6 outer wall faces intact (`holes == 0`)."""
    verts, faces = _make_box_tris((0.0, 0.0, 0.0), (4.0, 0.4, 3.0), mat=0)
    # Trapped horizontal D11 shelf fin inside hollow wall at z = 2.5m
    _append_quad(
        verts,
        faces,
        [[0.2, 0.05, 2.5], [3.8, 0.05, 2.5], [3.8, 0.35, 2.5], [0.2, 0.35, 2.5]],
        mat=0,
    )
    # Trapped internal vertical baffle inside hollow wall at x = 2.0m
    _append_quad(
        verts,
        faces,
        [[2.0, 0.05, 0.2], [2.0, 0.35, 0.2], [2.0, 0.35, 2.8], [2.0, 0.05, 2.8]],
        mat=0,
    )
    payload = {"object_name": "HollowWall", "materials": ["concrete_white"], "verts": verts, "faces": faces}

    stage3, stats = clean_cavity_and_orient_embree(payload, n_dirs=64, guard_size=(160, 120))
    assert stats["confirmed_hidden_purged"] == 4
    assert stats["faces_after_stage3"] == 12

    cleaned, pstats = clean_floor_payload(stage3, mode="ngon", plane_tol=0.0008, unify_plane_uvs=True)
    assert len(cleaned["faces"]) == 6
    assert pstats["planes_fallback"] == 0

    v1_guard = verify_final_vs_original_v1_guard(payload, cleaned, guard_size=(160, 120))
    assert v1_guard["guard26_passed"] is True
    assert v1_guard["totals"]["holes"] == 0
    assert v1_guard["totals"]["material_changed"] == 0


def test_buried_d13_floor_slab_sandwich_purged_and_bottom_slab_stays_downward() -> None:
    """D13 buried plenum inside a closed floor slab must be purged; bottom slab stays -Z."""
    verts, faces = _make_box_tris((0.0, 0.0, 0.0), (6.0, 6.0, 1.0), mat=0)
    # Buried D13 horizontal sandwich sheet at z = 0.5m
    _append_quad(
        verts,
        faces,
        [[0.2, 0.2, 0.5], [5.8, 0.2, 0.5], [5.8, 5.8, 0.5], [0.2, 5.8, 0.5]],
        mat=0,
    )
    payload = {"object_name": "FloorSlab", "materials": ["quartz_floor"], "verts": verts, "faces": faces}

    stage3, stats = clean_cavity_and_orient_embree(payload, n_dirs=64, guard_size=(160, 120))
    assert stats["confirmed_hidden_purged"] == 2
    assert stats["faces_after_stage3"] == 12

    # Check bottom slab faces still point -Z downward
    pos = np.asarray(stage3["verts"], dtype=np.float64)
    bottom_normals = []
    for f in stage3["faces"]:
        pts = pos[f["v"]]
        if np.all(pts[:, 2] < 0.05):
            n = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            n /= np.linalg.norm(n)
            bottom_normals.append(float(n[2]))
    assert len(bottom_normals) == 2
    assert all(nz < -0.99 for nz in bottom_normals)


def test_d16_reversed_outer_wall_flipped_while_front_facing_walls_stay_locked() -> None:
    """D16 reversed exterior wall face must be flipped outward, closing 100% of one-sided holes
    without ever flipping already-outward faces."""
    verts, faces = _make_box_tris((0.0, 0.0, 0.0), (3.0, 2.0, 3.0), mat=0, flip_faces={"+X"})
    payload = {"object_name": "ReversedWallBox", "materials": ["concrete_white"], "verts": verts, "faces": faces}

    stage3, stats = clean_cavity_and_orient_embree(payload, n_dirs=64, guard_size=(160, 120))
    assert stats["d16_reversed_normals_flipped"] == 2
    assert stats["one_sided_holes_before_px"] > 0
    assert stats["one_sided_holes_after_orient_px"] == 0
    assert stats["faces_after_stage3"] == 12


def test_d18_same_normal_coplanar_duplicate_stripped_without_vertex_shift() -> None:
    """D18 same-normal coplanar duplicate on an outer wall must be removed cleanly with 0 holes."""
    verts, faces = _make_box_tris((0.0, 0.0, 0.0), (4.0, 1.0, 3.0), mat=0)
    # Add exact coplanar same-normal duplicate triangle on the -Y face (normal [0, -1, 0])
    base = len(verts)
    verts.extend([[0.5, 0.0, 0.5], [3.5, 0.0, 0.5], [3.5, 0.0, 2.5]])
    faces.append({"v": [base, base + 1, base + 2], "m": 0, "uv": [[0.5, 0.5], [3.5, 0.5], [3.5, 2.5]]})
    payload = {"object_name": "DupWall", "materials": ["concrete_white"], "verts": verts, "faces": faces}

    orig_verts_snapshot = [list(v) for v in payload["verts"]]
    stage3, stats = clean_cavity_and_orient_embree(payload, n_dirs=64, guard_size=(160, 120))
    assert stats["confirmed_overlap_purged"] == 1
    assert stats["faces_after_stage3"] == 12
    assert stage3["verts"] == orig_verts_snapshot  # Vertices NEVER shifted!


def test_glass_material_protected_from_cavity_purge() -> None:
    """Faces with glass material token must never be removed by hidden-cavity purge."""
    verts, faces = _make_box_tris((0.0, 0.0, 0.0), (4.0, 0.4, 3.0), mat=0)
    _append_quad(
        verts,
        faces,
        [[0.2, 0.05, 1.5], [3.8, 0.05, 1.5], [3.8, 0.35, 1.5], [0.2, 0.35, 1.5]],
        mat=1,
    )
    payload = {
        "object_name": "GlassWall",
        "materials": ["concrete_white", "stained_glass_pane"],
        "verts": verts,
        "faces": faces,
    }
    stage3, stats = clean_cavity_and_orient_embree(payload, n_dirs=64, guard_size=(160, 120))
    assert stats["confirmed_hidden_purged"] == 0
    assert stats["faces_after_stage3"] == 14


def test_run_full_repair_refuses_inplace_overwrite(tmp_path: pathlib.Path) -> None:
    """Pipeline must refuse to overwrite the source .blend file in-place."""
    fake = tmp_path / "source.blend"
    fake.write_bytes(b"BLENDER")
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        run_full_repair(fake, fake)
