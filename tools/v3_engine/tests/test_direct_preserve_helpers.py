import numpy as np
import pytest

from tools.v3_engine.solid_rebuilder.direct_preserve_helpers import (
    snap_and_clamp_verts, fit_uv_affine_2d, eval_uv_affine_2d,
    clamp_prism_back_verts, classify_detail_vs_structure_components,
)


def test_local_snap_float32_and_non_grid_bbox():
    points = np.array([[-130.008, 1.00013, 3.01], [-129.99896, 1.00018, 3.01],
                       [-129.999, 1.00018, 3.01]], dtype=np.float32)
    before = points.copy()
    snapped = snap_and_clamp_verts(points, [-130, 1, 2], [-129, 2, 3.00007])
    np.testing.assert_array_equal(points, before)
    np.testing.assert_allclose(snapped[0], [-130, 1.00025, 3.00007], atol=1e-12, rtol=0)
    np.testing.assert_array_equal(snapped[1], snapped[2])


def test_affine_roundtrip_across_new_corners():
    pts = np.array([[-130., -600], [-129, -600], [-128, -600], [-128, -599.98]])
    def uv(p):
        return p @ [[-2.35, 4.2], [7.9, .08]] + [.125, .75]
    affine = fit_uv_affine_2d(pts, uv(pts))
    new = np.vstack((pts, [-129.7, -599.99]))
    np.testing.assert_allclose(eval_uv_affine_2d(new, affine), uv(new), rtol=0, atol=1e-8)


def test_reject_collinear_and_warped_uv_fit():
    points = [(0, 0), (1, 0), (2, 1e-14)]
    assert fit_uv_affine_2d(points, points) is None
    square = [(0, 0), (1, 0), (1, 1), (0, 1)]
    assert fit_uv_affine_2d(square, square[:3] + [(0, 1.1)]) is None


FRONT = [[0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]]


def test_back_clamped_without_skew():
    back = clamp_prism_back_verts(FRONT, [0, 0, 2], 2, [0, 0, 0], [1, 1, 1])
    assert np.min(back[:, 2]) >= -.004
    np.testing.assert_allclose(back[:, 2], -.004)
    np.testing.assert_array_equal(back[:, :2], np.array(FRONT)[:, :2])


@pytest.mark.parametrize("points,normal,depth", [
    (FRONT, [0, 0, 0], 1), (FRONT, [0, 0, 1], 0), (FRONT, [1, 0, 0], .1),
    (FRONT, [0, 0, -1], 1), (FRONT, [0, 0, 1], 1e-12),
    ([[0, 0, 1], [.5, 0, 1], [1, 0, 1]], [0, 0, 1], .1),
])
def test_degenerate_prisms_rejected(points, normal, depth):
    with pytest.raises(ValueError):
        clamp_prism_back_verts(points, normal, depth, [0, 0, 0], [1, 1, 1], max_bbox_pad=0)


def test_wall_stairs_six_pickets_and_slab_share_positions_but_not_indices():
    verts, faces = [], []
    def add_box(origin, size):
        base = len(verts)
        verts.extend(np.array(origin) + np.array(size) * np.array([x, y, z])
                     for z in (0, 1) for y in (0, 1) for x in (0, 1))
        for ring in ((0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4),
                     (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)):
            faces.append({"v": [base+i for i in ring]})
    add_box([0, 0, 0], [8, .2, 3])
    for i in range(3):
        add_box([0, i*.3, i*.18], [1.5, .3, .18])
    for i in range(6):
        add_box([i*.2, .2, 0], [.12, .08, 1.3])
    add_box([0, 0, -.2], [8, 6, .2])
    groups = classify_detail_vs_structure_components(verts, faces)
    assert [g["kind"] for g in groups] == ["structure"] + ["detail"]*9 + ["structure"]
    assert [g["face_indices"] for g in groups] == [list(range(i, i+6)) for i in range(0, 66, 6)]


def test_package_exports():
    from tools.v3_engine import solid_rebuilder as package
    for name in ("Rect", "greedy_rectilinear_quad_partition", "conformal_rectilinear_split",
                 "fit_uv_affine_2d", "eval_uv_affine_2d", "snap_and_clamp_verts",
                 "clamp_prism_back_verts", "classify_detail_vs_structure_components"):
        assert name in package.__all__
        assert getattr(package, name) is not None


def test_oblique_extrusion_preserves_parallel_faces():
    front = np.array([[1, 1, 0], [0, 2, 0], [0, 2, 2], [1, 1, 2]])
    back = clamp_prism_back_verts(front, [1, 1, 0], .2, [0, 0, 0], [2, 2, 2])
    np.testing.assert_allclose(back, front - [.004, .004, 0], atol=1e-12)


def test_float32_extrusion_at_uc_offset():
    front = np.array(FRONT) + [0, 0, 129]
    with pytest.raises(ValueError):
        clamp_prism_back_verts(front, [0, 0, 1], 1e-6, [0, 0, 129], [1, 1, 130])


def test_flat_stair_step_and_long_mullion_stay_separate():
    verts = [[-130, 0, 0], [-127, 0, 0], [-127, .12, 0], [-130, .12, 0],
             [-130, 0, 0], [-129, 0, 0], [-129, .3, .2], [-130, .3, .2]]
    groups = classify_detail_vs_structure_components(verts, [[0, 1, 2, 3], [4, 5, 6, 7]])
    assert [g['kind'] for g in groups] == ['detail', 'detail']
