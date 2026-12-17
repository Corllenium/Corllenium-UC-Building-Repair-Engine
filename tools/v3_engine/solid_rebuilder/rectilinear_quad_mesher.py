"""Conformal quad grids in a single solid's local orthogonal (u, v) plane."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import pairwise
from math import fsum, isfinite, ulp
from typing import NamedTuple

import numpy as np
from shapely import Polygon, contains_xy, set_precision


class Rect(NamedTuple):
    u0: float
    v0: float
    u1: float
    v1: float
    material: object = None

    @property
    def vertices(self):
        """Four corners in counterclockwise order, without a closing duplicate."""
        return ((self.u0, self.v0), (self.u1, self.v0),
                (self.u1, self.v1), (self.u0, self.v1))


def _cuts(index, a, b, lo, hi):
    cuts = {lo, hi}
    for side in (a, b):
        points = index[side]
        cuts.update(points[bisect_right(points, lo):bisect_left(points, hi)])
    return sorted(cuts)


def conformal_rectilinear_split(rects):
    """Propagate edge endpoints through touching rectangles until all edges match."""
    current = [Rect(*r) for r in rects]
    while True:
        horizontal, vertical = defaultdict(set), defaultdict(set)
        for r in current:
            if not (r.u0 < r.u1 and r.v0 < r.v1 and all(map(isfinite, r[:4]))):
                raise ValueError("Expected finite positive rectangle bounds")
            for u, v in r.vertices:
                horizontal[v].add(u)
                vertical[u].add(v)
        rows = {k: sorted(v) for k, v in horizontal.items()}
        cols = {k: sorted(v) for k, v in vertical.items()}
        result = []
        for r in current:
            xs = _cuts(rows, r.v0, r.v1, r.u0, r.u1)
            ys = _cuts(cols, r.u0, r.u1, r.v0, r.v1)
            result.extend(Rect(x, y, right, top, r.material)
                          for y, top in pairwise(ys) for x, right in pairwise(xs))
        # Every split strictly increases count and uses only existing grid lines.
        if len(result) == len(current):
            return result
        current = result


def _polygon(ring, snap):
    poly = ring if isinstance(ring, Polygon) else Polygon(ring)
    if poly.is_empty or not poly.is_valid or poly.has_z:
        raise ValueError("Expected a valid nonempty 2D polygon")
    if snap:
        candidate = set_precision(poly, snap)
        if (isinstance(candidate, Polygon) and not candidate.is_empty
                and len(candidate.interiors) == len(poly.interiors)
                and poly.symmetric_difference(candidate).area < 1e-9):
            poly = candidate
    for boundary in (poly.exterior, *poly.interiors):
        for (x, y), (u, v) in pairwise(boundary.coords):
            if x != u and y != v:
                raise ValueError("Expected axis-aligned edges")
    return poly


def _axis(lines, mandatory, low, high):
    """Share a single line for round-off variants of the same coordinate."""
    values, fixed = [], set()
    for value in sorted(lines | mandatory):
        if not isfinite(value):
            raise ValueError("Non-finite cut coordinate")
        if not low <= value <= high:
            continue
        if not values or value - values[-1] > 8 * ulp(max(1., abs(value))):
            values.append(value)
        if value in mandatory:
            fixed.add(values[-1])
    # Keep the exact outer bound even when a cut was just below it.
    if values:
        values[-1] = high
    return values, fixed


def greedy_rectilinear_quad_partition(outer_ring, holes, material_subregions=None,
                                      mandatory_u=(), mandatory_v=(), snap_m=0.0005):
    """Return conformal Rects. Subregions are (polygon or ring, material) pairs.

    Later regions take precedence. Uncovered cells have material None.
    Snapping canonicalizes numerical noise only. Cuts and genuine offsets survive.
    Holes may meet the boundary, e.g. a doorway reaching the floor.
    """
    if not isfinite(snap_m) or snap_m < 0:
        raise ValueError("Invalid snap spacing")
    holes = list(holes) if holes is not None else []
    original = outer_ring if isinstance(outer_ring, Polygon) else Polygon(outer_ring)
    wall = _polygon(outer_ring, snap_m)
    for hole in holes:
        original = original.difference(hole if isinstance(hole, Polygon) else Polygon(hole))
        wall = wall.difference(_polygon(hole, snap_m))
    if wall.is_empty:
        return []
    regions = [(_polygon(p, snap_m), m) for p, m in (material_subregions or ())]
    left, bottom, right, top = wall.bounds
    xs, ys = set(), set()
    for poly in (*getattr(wall, "geoms", (wall,)), *(p for p, _ in regions)):
        for ring in (poly.exterior, *poly.interiors):
            for x, y in ring.coords:
                xs.add(x)
                ys.add(y)
    xs, fixed_x = _axis(xs, set(mandatory_u), left, right)
    ys, fixed_y = _axis(ys, set(mandatory_v), bottom, top)
    mid = np.array([(a+b)/2 for a, b in pairwise(xs)])
    active, done = {}, []
    for y, y1 in pairwise(ys):
        center = (y+y1)/2
        occupied = contains_xy(wall, mid, center)
        labels = [None] * len(mid)
        for poly, mat in regions:
            for i in np.flatnonzero(contains_xy(poly, mid, center)):
                labels[i] = mat
        # Merge horizontal runs, then extend identical runs in the previous row.
        following = {}
        i = 0
        while i < len(mid):
            if not occupied[i]:
                i += 1
                continue
            j = i + 1
            while (j < len(mid) and occupied[j] and xs[j] not in fixed_x
                   and labels[j] == labels[i]):
                j += 1
            prev = active.get((i, j))
            start = y
            if prev and y not in fixed_y and prev.material == labels[i]:
                start = active.pop((i, j)).v0
            following[i, j] = Rect(xs[i], start, xs[j], y1, labels[i])
            i = j
        done.extend(active.values())
        active = following
    result = conformal_rectilinear_split([*done, *active.values()])
    if abs(fsum((r.u1-r.u0)*(r.v1-r.v0) for r in result) - original.area) >= 1e-6:
        raise ValueError("Partition exceeded area tolerance")
    return result
