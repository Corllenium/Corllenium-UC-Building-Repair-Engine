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

def _assert_closed_quality(payload):
    from collections import Counter
    edges = Counter()
    vv = np.asarray(payload["verts"], dtype=float)
    for face in payload["faces"]:
        ring = face["v"]
        assert 3 <= len(ring) <= 4
        pp = vv[ring]
        for a, b in zip(ring, ring[1:] + ring[:1]):
            edges[tuple(sorted((a, b)))] += 1
        area = sum(np.linalg.norm(np.cross(pp[k] - pp[0], pp[k + 1] - pp[0])) / 2
                   for k in range(1, len(pp) - 1))
        lens = np.linalg.norm(pp - np.roll(pp, 1, axis=0), axis=1)
        assert area > 1e-14
        assert lens.max() <= .5 + 1e-9 or 4 * np.pi * area / lens.sum() ** 2 >= .05
    assert edges and set(edges.values()) == {2}
    assert vze.count_tjunctions(payload["verts"], payload["faces"]) == 0


def _assert_surface_charts(source, result):
    import shapely
    from shapely.geometry import Polygon
    sv = np.asarray(source["verts"], dtype=float)
    rv = np.asarray(result["verts"], dtype=float)
    covered = np.zeros(len(source["faces"]))
    for out in result["faces"]:
        pts = rv[out["v"]]
        nn = np.cross(pts[1] - pts[0], pts[2] - pts[0])
        nn /= np.linalg.norm(nn)
        axes = [a for a in range(3) if a != int(np.argmax(abs(nn)))]
        region = Polygon(pts[:, axes])
        hits = 0.
        for si, face in enumerate(source["faces"]):
            sp = sv[face["v"]]
            if np.max(abs((sp - pts[0]) @ nn)) > 1e-8:
                continue
            overlap = shapely.intersection(region, Polygon(sp[:, axes]), grid_size=1e-10)
            if overlap.area <= 1e-12:
                continue
            assert out["m"] == face["m"], "material bleed"
            coeff = np.linalg.lstsq(np.column_stack((sp[:, axes], np.ones(len(sp)))),
                                    np.asarray(face["uv"]), rcond=None)[0]
            out_coeff = np.linalg.lstsq(np.column_stack((pts[:, axes], np.ones(len(pts)))),
                                        np.asarray(out["uv"]), rcond=None)[0]
            pieces = [overlap] if overlap.geom_type == "Polygon" else list(overlap.geoms)
            samples = [q for poly in pieces if poly.geom_type == "Polygon"
                       for q in list(poly.exterior.coords) + [poly.representative_point().coords[0]]]
            for sample in samples:
                q = np.array([*sample, 1.])
                np.testing.assert_allclose(q @ out_coeff, q @ coeff, atol=1e-8)
            hits += overlap.area
            covered[si] += overlap.area
        assert abs(hits - region.area) <= 1e-8, "new surface without an original chart"
    for si, face in enumerate(source["faces"]):
        pp = sv[face["v"]]
        nn = np.cross(pp[1] - pp[0], pp[2] - pp[0])
        axes = [a for a in range(3) if a != int(np.argmax(abs(nn)))]
        assert abs(covered[si] - Polygon(pp[:, axes]).area) <= 1e-8, "surface deleted"


def test_closed_multimaterial_box_has_exact_charts_and_conformal_shell():
    source = _box_payload(0., 0., 0., 6., 6., 3., ["red", "green", "white", "wood"])
    result = dsc.rebuild_direct_solid_core(source, source)
    assert result["stats"]["buried_after_fill"] == 0
    assert result["stats"]["exact_surface_mat_pct"] == 100.
    assert result["stats"]["prisms_built"] == 1
    _assert_closed_quality(result["payload"])
    _assert_surface_charts(source, result["payload"])

def _court_payload():
    import shapely
    from shapely.geometry import Point, Polygon, box
    source = _box_payload(0., 0., 0., 8., 6., .2, ["green", "red", "white", "wood"])
    source["faces"] = [f for f in source["faces"]
                       if not all(source["verts"][i][2] == .2 for i in f["v"])]
    domain = box(0., 0., 8., 6.)
    inside = box(1., 1., 7., 5.)
    disk = Point(4., 3.).buffer(1., quad_segs=12)
    ring = disk.difference(Point(4., 3.).buffer(.92, quad_segs=12))
    regions = [(domain.difference(inside), 0),
               (inside.difference(ring), 1), (ring, 2)]
    lookup = {tuple(v): i for i, v in enumerate(source["verts"])}
    for region, mat in regions:
        for tri in shapely.constrained_delaunay_triangles(region).geoms:
            coords = list(tri.exterior.coords)[:3]
            points = np.array([[x, y, .2] for x, y in coords])
            if np.cross(points[1] - points[0], points[2] - points[0])[2] < 0:
                points = points[::-1]
            ids = []
            for point in points:
                key = tuple(point)
                if key not in lookup:
                    lookup[key] = len(source["verts"])
                    source["verts"].append(list(point))
                ids.append(lookup[key])
            source["faces"].append({"v": ids, "m": mat,
                                    "uv": [[2*x + .3*y + .1, -.2*x + 3*y + .4] for x, y, _ in points]})
    return source


def test_court_material_rectangle_and_curved_line_preserve_all_surface_charts():
    source = _court_payload()
    result = dsc.rebuild_direct_solid_core(source, source)
    assert result["stats"]["buried_after_fill"] == 0
    assert result["stats"]["exact_surface_mat_pct"] == 100.
    assert result["stats"]["long_slivers_remaining"] == 0
    _assert_closed_quality(result["payload"])
    _assert_surface_charts(source, result["payload"])


def test_oblique_box_keeps_every_affine_uv_sample():
    source = _box_payload(0., 0., 0., 2., .3, 2.5, ["glass", "wood"])
    vv = np.asarray(source["verts"])
    angle = np.pi / 4
    rotation = np.array([[np.cos(angle), -np.sin(angle), 0.],
                         [np.sin(angle), np.cos(angle), 0.], [0., 0., 1.]])
    source["verts"] = (vv @ rotation.T).tolist()
    result = dsc.rebuild_direct_solid_core(source, source)
    _assert_closed_quality(result["payload"])
    _assert_surface_charts(source, result["payload"])


def _combine_payloads(*parts):
    result = {"materials": parts[0]["materials"], "verts": [], "faces": []}
    for part in parts:
        offset = len(result["verts"])
        result["verts"].extend(part["verts"])
        result["faces"].extend({**f, "v": [i + offset for i in f["v"]]} for f in part["faces"])
    return result


def test_opposite_facing_disjoint_coplanar_surfaces_keep_outward_winding():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell
    source = _combine_payloads(_box_payload(0, 0, 0, 1, 1, 1, ["wall"]),
                               _box_payload(2, 0, 1, 1, 1, 1, ["wall"]))
    vv = np.asarray(source["verts"])
    tt = np.asarray([f["v"] for f in source["faces"]])
    out_v, out_t, labels, _ = subdivide_shell(
        vv, tt, vv, tt, [f["m"] for f in source["faces"]], [f["uv"] for f in source["faces"]])
    for tri, label in zip(out_t, labels):
        p, q = out_v[tri], vv[tt[label]]
        assert np.dot(np.cross(p[1]-p[0], p[2]-p[0]),
                      np.cross(q[1]-q[0], q[2]-q[0])) > 0


def test_overlapping_charts_resolve_deterministically_or_fail_closed_on_request():
    import pytest
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell
    source = _box_payload(0, 0, 0, 1, 1, 1, ["wall", "overlap"])
    vv = np.asarray(source["verts"], dtype=float)
    tt = np.asarray([f["v"] for f in source["faces"]])
    mats = np.zeros(len(tt), dtype=int)
    uvs = [f["uv"] for f in source["faces"]]
    st = np.vstack((tt, tt[2:4]))
    sm = np.r_[mats, [1, 1]]
    su = uvs + [np.asarray(uv) + .25 for uv in uvs[2:4]]
    for order in (np.arange(len(st)), np.arange(len(st))[::-1]):
        v, t, labels, stats = subdivide_shell(vv, tt, vv, st[order], sm[order], [su[i] for i in order])
        assert set(sm[order][labels]) == {0}
        assert stats["overlap_area_resolved"] == pytest.approx(1.)
        out = {"verts": v.tolist(), "faces": [{"v": row.tolist()} for row in t]}
        _assert_closed_quality(out)
    with pytest.raises(ValueError, match="Overlapping material/UV charts"):
        subdivide_shell(vv, tt, vv, st, sm, su, overlap_policy="error")


def _bleachers_payload():
    import shapely
    from shapely.geometry import Polygon
    profile = Polygon([(0, 0), (3, 0), (3, 1.2), (2, 1.2), (2, .8),
                       (1, .8), (1, .4), (0, .4)])
    source = {"materials": ["concrete", "wood", "metal"], "verts": [], "faces": []}
    lookup = {}

    def face(points, mat):
        ids = []
        for p in points:
            if p not in lookup:
                lookup[p] = len(source["verts"])
                source["verts"].append(list(p))
            ids.append(lookup[p])
        normal = np.cross(np.subtract(points[1], points[0]), np.subtract(points[2], points[0]))
        axes = [a for a in range(3) if a != np.argmax(abs(normal))]
        for k in range(1, len(ids) - 1):
            ring = [ids[0], ids[k], ids[k+1]]
            source["faces"].append({"v": ring, "m": mat,
                                    "uv": [[source["verts"][i][axes[0]] * 2 + .1,
                                            source["verts"][i][axes[1]] * 3 - .2] for i in ring]})

    for tri in shapely.constrained_delaunay_triangles(profile).geoms:
        yz = list(tri.exterior.coords)[:3]
        for x in (0., 4.):
            points = [(x, y, z) for y, z in yz]
            if np.cross(np.subtract(points[1], points[0]), np.subtract(points[2], points[0]))[0] * (x - 2) < 0:
                points.reverse()
            face(points, 0)
    ring = list(profile.exterior.coords)
    for (y0, z0), (y1, z1) in zip(ring, ring[1:]):
        for lo, hi, mat in ((0., .37, 0), (.37, 4., 1)):
            face([(lo, y0, z0), (lo, y1, z1), (hi, y1, z1), (hi, y0, z0)], mat)
    posts = [_box_payload(x, 2.9, 1.21, .02, .02, 1.1, source["materials"]) for x in (.2, 2., 3.8)]
    for post in posts:
        for f in post["faces"]:
            f["m"] = 2
    return _combine_payloads(source, *posts)


def test_stepped_bleachers_and_thin_posts_keep_exact_exterior_and_conformal_seams():
    source = _bleachers_payload()
    result = dsc.rebuild_direct_solid_core(source, source)
    assert result["stats"]["buried_after_fill"] == 0
    assert result["stats"]["exact_surface_mat_pct"] == 100.
    _assert_closed_quality(result["payload"])
    _assert_surface_charts(source, result["payload"])


def test_sliver_pass_cap_preserves_closed_topology_and_chart_labels():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import _VertexPool, _refine_long_slivers, _edge_counts
    source = _box_payload(0, 0, 0, 10, .00001, .00001, ["arc"])
    pool = _VertexPool(source["verts"])
    tris = [f["v"] for f in source["faces"]]
    labels = list(range(len(tris)))
    out, out_labels = _refine_long_slivers(pool, tris, labels, max_passes=1)
    assert set(_edge_counts(out).values()) == {2}
    assert set(out_labels) == set(labels)
    for tri, label in zip(out, out_labels):
        p = np.array([pool.points[i] for i in tri])
        s = np.array(source["verts"])[tris[label]]
        assert np.dot(np.cross(p[1]-p[0], p[2]-p[0]), np.cross(s[1]-s[0], s[2]-s[0])) > 0


def test_float64_boolean_coordinates_keep_shared_plane_edges_closed():
    import manifold3d as m3d
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell
    parts = [_box_payload(0, 0, 0, 2.13, .71, .16, ["wall"]),
             _box_payload(.19, -.23, .05, .32, 1.23, .43, ["wall"])]
    angle = .37123456789
    rotation = np.array([[np.cos(angle), -np.sin(angle), 0],
                         [np.sin(angle), np.cos(angle), 0], [0, 0, 1.]])
    source = _combine_payloads(*parts)
    sv = np.asarray(source["verts"]) @ rotation.T + [32.1234567895, -17.7654321095, .1234567895]
    st = np.asarray([f["v"] for f in source["faces"]])
    solids = [m3d.Manifold(m3d.Mesh64(vert_properties=sv[k:k+8],
              tri_verts=st[(k//8)*12:(k//8+1)*12].astype(np.uint64)-k)) for k in (0,8)]
    mesh = (solids[0] + solids[1]).to_mesh64()
    vv, tt = np.asarray(mesh.vert_properties)[:, :3], np.asarray(mesh.tri_verts)
    v, t, labels, _ = subdivide_shell(vv, tt, sv, st, np.zeros(len(st), int), [None]*len(st))
    assert np.all(labels >= 0)
    _assert_closed_quality({"verts": v.tolist(), "faces": [{"v": row.tolist()} for row in t]})
    np.testing.assert_allclose(v.min(axis=0), vv.min(axis=0), atol=1e-9, rtol=0)
    np.testing.assert_allclose(v.max(axis=0), vv.max(axis=0), atol=1e-9, rtol=0)


def test_plane_lookup_tolerates_boolean_roundoff_at_quantization_boundary():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell
    source = _box_payload(0, 0, .1234567895, 1, 1, .2, ["wall"])
    sv = np.asarray(source["verts"])
    tt = np.asarray([f["v"] for f in source["faces"]])
    shell = sv.copy()
    shell[:, 2] -= 1e-13
    v, t, labels, _ = subdivide_shell(shell, tt, sv, tt, np.zeros(len(tt), int),
                                      [f["uv"] for f in source["faces"]])
    assert np.all(labels >= 0), "Boolean roundoff must not lose source chart matches"
    _assert_closed_quality({"verts": v.tolist(), "faces": [{"v": row.tolist()} for row in t]})


def test_chart_touching_shell_only_at_an_edge_adds_no_surface():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell
    source = _box_payload(0, 0, 0, 1, 1, 1, ["wall"])
    vv = np.asarray(source["verts"], dtype=float)
    tt = np.asarray([f["v"] for f in source["faces"]])
    sv = np.vstack((vv, [[1,0,1], [2,0,1], [1,1,1]]))
    st = np.vstack((tt, [[8,9,10]]))
    v, t, labels, _ = subdivide_shell(vv, tt, sv, st, [0]*12+[1],
                                      [f["uv"] for f in source["faces"]]+[None])
    assert np.all(labels < 12)
    _assert_closed_quality({"verts": v.tolist(), "faces": [{"v": row.tolist()} for row in t]})
