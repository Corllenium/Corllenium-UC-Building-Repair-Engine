import pytest
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from tools.v3_engine.solid_rebuilder.rectilinear_quad_mesher import (
    Rect, conformal_rectilinear_split, greedy_rectilinear_quad_partition as partition,
)
from tools.v3_engine.solid_rebuilder.verify_zero_error import count_tjunctions


def check(rects, target):
    polys, verts, faces = [], [], []
    for rect in rects:
        poly = Polygon(rect.vertices)
        assert len(rect.vertices) == 4 and poly.area > 0 and poly.equals(box(*poly.bounds))
        polys.append(poly)
        faces.append({"v": list(range(len(verts), len(verts)+4))})
        verts.extend((x, y, 0) for x, y in rect.vertices)
    assert abs(sum(p.area for p in polys) - target.area) < 1e-6
    assert unary_union(polys).symmetric_difference(target).area < 1e-6
    assert count_tjunctions(verts, faces, tol=1e-7, t_margin=0) == 0
    assert conformal_rectilinear_split(rects) == rects


@pytest.mark.parametrize("ring", [
    [(0, 0), (5, 0), (5, 1), (2, 1), (2, 4), (0, 4)],
    [(0, 0), (1, 0), (1, 2), (2, 2), (2, 0), (4, 0), (4, 3), (0, 3)],
    [(0, 0), (8, 0), (8, .02), (0, .02)],
    [(-130.1234, 0), (-126, 0), (-126, 3), (-130.1234, 3)],
])
def test_conformal_partition(ring):
    rects = partition(ring, [])
    check(rects, Polygon(ring))
    assert partition(ring[::-1], []) == rects


def test_multiple_holes_and_material_stripes():
    outer = box(0, 0, 10, 4).exterior.coords
    holes = [box(x, 1, x+1, 3).exterior.coords for x in (1, 4, 7)]
    wall = Polygon(outer, holes)
    band = box(0, 0, 10, 1.25)
    rects = partition(outer, holes, [(band, "tile"), (box(0, 1.25, 10, 4), "paint")])
    check(rects, wall)
    tiles = unary_union([Polygon(r.vertices) for r in rects if r.material == "tile"])
    assert tiles.equals(wall.intersection(band))


def test_mandatory_lines_and_greedy_merge():
    ring = [(0, 0), (2, 0), (4, 0), (4, 4), (0, 4), (0, 1)]
    assert partition(ring, []) == [Rect(0, 0, 4, 4)]
    rects = partition(ring, [], mandatory_u=[1], mandatory_v=[3])
    assert len(rects) == 4
    assert all(not (r.u0 < 1 < r.u1 or r.v0 < 3 < r.v1) for r in rects)


def test_split_propagates_across_neighbors_only():
    rects = [Rect(0, 0, 3, 1), Rect(0, 1, 3, 2), Rect(0, 2, 1, 3, "glass"),
             Rect(0, 4, 3, 5)]
    result = conformal_rectilinear_split(rects)
    assert len(result) == 6 and rects[-1] in result and rects[2] in result
    check(result, unary_union([Polygon(r.vertices) for r in rects]))


def test_reject_diagonal():
    with pytest.raises(ValueError):
        partition([(0, 0), (2, 1), (0, 2)], [])


def test_material_seam_and_mandatory_cut_do_not_make_micro_rectangles():
    wall = box(0, 0, 3, 2)
    regions = [(box(0, 0, .3, 2), 1)]
    rects = partition(wall, [], regions, mandatory_u=[.1 + .2])
    assert len(rects) == 2
    check(rects, wall)


def test_boundary_doorway_and_interior_window():
    wall, door, window = box(0, 0, 8, 3), box(1, 0, 2, 2), box(4, 1, 6, 2)
    result = partition(wall, [door, window])
    check(result, wall.difference(door).difference(window))


def test_irregular_grid_multiple_propagation_paths():
    import random
    rng = random.Random(20261217)
    for _ in range(12):
        cells = [box(x, y, x+1, y+1) for x in range(7) for y in range(5)
                 if y == 0 or rng.random() > .28]
        shape = unary_union(cells)
        for poly in getattr(shape, "geoms", [shape]):
            result = partition(poly.exterior.coords, [h.coords for h in poly.interiors])
            check(result, poly)
