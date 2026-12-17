"""Local metre-space operations for the direct preservation worker. No Blender imports."""
from collections import defaultdict
from collections.abc import Mapping

import numpy as np
from shapely import Polygon


def _points(values, dim):
    points = np.asarray(values, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != dim or not np.isfinite(points).all():
        raise ValueError(f"Expected a finite N by {dim} coordinate array")
    return points


def _bounds(bmin, bmax):
    lo, hi = _points([bmin, bmax], 3)
    if np.any(lo > hi):
        raise ValueError("Inverted bounds")
    return lo, hi


def snap_and_clamp_verts(verts, bmin, bmax, grid_m=0.00025):
    """Round local coordinates to a grid, then clamp even off-grid bounds.

    Retain index order. Coincident outputs must be checked by the caller before
    constructing faces, since this operation has no topology or UV information.
    """
    if not np.isfinite(grid_m) or grid_m <= 0:
        raise ValueError("Expected positive finite grid spacing")
    lo, hi = _bounds(bmin, bmax)
    return np.clip(np.rint(_points(verts, 3) / grid_m) * grid_m, lo, hi)


def fit_uv_affine_2d(pts_2d, uvs_2d):
    """Return (au, bu, cu, av, bv, cv) or None for singular or non-affine faces."""
    xy, uv = _points(pts_2d, 2), _points(uvs_2d, 2)
    if len(xy) != len(uv):
        raise ValueError("One UV per corner required")
    if len(xy) < 3:
        return None
    origin = xy.mean(axis=0)
    local = xy - origin
    # Use the widest independent pair relative to a long radius. The first
    # three vertices may be collinear on a valid subdivided edge.
    x, y = local[np.argmax(np.linalg.norm(local, axis=1))]
    if np.max(np.abs(x * local[:, 1] - y * local[:, 0])) < 1e-10:
        return None
    center = uv.mean(axis=0)
    matrix, _, rank, _ = np.linalg.lstsq(local, uv - center, rcond=None)
    if rank < 2:
        return None
    affine = tuple(np.column_stack((matrix.T, center - origin @ matrix)).ravel().tolist())
    if np.max(np.abs(eval_uv_affine_2d(xy, affine) - uv)) >= 1e-5:
        return None
    return affine


def eval_uv_affine_2d(pts_2d, affine):
    """Apply a six-coefficient transform without wrapping repeating tile UVs."""
    matrix = np.asarray(affine, dtype=np.float64).reshape(2, 3)
    return _points(pts_2d, 2) @ matrix[:, :2].T + matrix[:, 2]


def clamp_prism_back_verts(front_pts, normal, depth, bmin, bmax, max_bbox_pad=0.004):
    """Extrude along -normal to the first bbox limit. Reject collapsed prisms."""
    front = _points(front_pts, 3)
    lo, hi = _bounds(bmin, bmax)
    n = _points([normal], 3)[0]
    length = np.linalg.norm(n)
    if (len(front) < 3 or not np.isfinite([length, max_bbox_pad, depth]).all()
            or length <= 1e-12 or depth <= 0 or max_bbox_pad < 0):
        raise ValueError("Invalid extrusion parameters")
    n = n / length
    lo, hi = lo - max_bbox_pad, hi + max_bbox_pad
    if np.any(front < lo) or np.any(front > hi):
        raise ValueError("Front outside padded bounds")
    local = front - front[0]
    if np.max(np.abs(local @ n)) > 1e-6:
        raise ValueError("Non-planar face or incompatible normal")
    profile = Polygon(np.delete(local, np.argmax(np.abs(n)), axis=1))
    if not profile.is_valid or profile.area <= 1e-12:
        raise ValueError("Degenerate prism profile")
    for axis, component in enumerate(n):
        if component > 0:
            depth = min(depth, (front[:, axis].min() - lo[axis]) / component)
        elif component < 0:
            depth = min(depth, (hi[axis] - front[:, axis].max()) / -component)
    back = np.clip(front - depth*n, lo, hi)
    # Blender stores float32 positions. Reject even a single collapsed side.
    single = np.float32
    if (depth <= 1e-9 or np.any(np.all(front.astype(single) == back.astype(single), axis=1))
            or any(np.any(np.all(p == np.roll(p, 1, axis=0), axis=1))
                   for p in (front.astype(single), back.astype(single)))):
        raise ValueError("Extrusion collapses at mesh precision")
    return back


def classify_detail_vs_structure_components(verts, faces):
    """Group face indices by shared vertex index, in first-face order.

    Separate objects with coincident positions stay separate. A thin axis
    (<=12 cm), a narrow cross-section (<=45 cm), or a compact part (longest
    extent <1 m) protects a component as detail. Thresholds are in metres.
    """
    points = _points(verts, 3)
    parent = list(range(len(points)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    rings = []
    for face in faces:
        ring = list(face["v"] if isinstance(face, Mapping) else face)
        if len(ring) < 3 or min(ring) < 0 or max(ring) >= len(points):
            raise ValueError("Invalid face indices")
        rings.append(ring)
        for v in ring[1:]:
            parent[root(v)] = root(ring[0])
    groups = defaultdict(list)
    for i, ring in enumerate(rings):
        groups[root(ring[0])].append(i)
    result = []
    for indices in groups.values():
        corners = points[[v for i in indices for v in rings[i]]]
        lo, hi = corners.min(axis=0), corners.max(axis=0)
        thin, width, span = sorted(hi - lo)
        detail = thin <= .12 + 1e-9 or width <= .45 + 1e-9 or span < 1.
        result.append(dict(kind="detail" if detail else "structure", face_indices=indices,
                           bmin=lo.tolist(), bmax=hi.tolist()))
    return result
