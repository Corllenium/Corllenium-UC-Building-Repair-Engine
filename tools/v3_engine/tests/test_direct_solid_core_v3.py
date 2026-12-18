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


def test_degenerate_boolean_shell_faces_preserve_closed_surface():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    source = _box_payload(0, 0, 0, 1, 1, 1, ["wall"])
    sv = np.asarray(source["verts"], dtype=float)
    st = np.asarray([f["v"] for f in source["faces"]])
    a, b, c = st[0]
    for offset in (0., 1e-15):
        midpoint = (sv[a] + sv[b]) / 2 + offset * (sv[c] - sv[a])
        vv = np.vstack((sv, midpoint))
        tt = np.vstack((st[1:], [[a, b, 8], [b, c, 8], [c, a, 8]]))
        assert set(_edge_counts(tt).values()) == {2}
        assert np.linalg.norm(np.cross(vv[b] - vv[a], vv[8] - vv[a])) <= 1e-14
        v, t, labels, stats = subdivide_shell(
            vv, tt, sv, st, [f["m"] for f in source["faces"]],
            [f["uv"] for f in source["faces"]])
        assert set(_edge_counts(t).values()) == {2}
        assert np.all(labels >= 0)
        p = v[t]
        areas = np.linalg.norm(np.cross(p[:, 1]-p[:, 0], p[:, 2]-p[:, 0]), axis=1) / 2
        np.testing.assert_allclose(areas.sum(), 6., atol=1e-12)
        assert np.all(areas > 0)
        np.testing.assert_allclose(v.min(axis=0), sv.min(axis=0), atol=1e-12)
        np.testing.assert_allclose(v.max(axis=0), sv.max(axis=0), atol=1e-12)


def test_degenerate_source_uv_chart_does_not_poison_valid_surface():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    source = _box_payload(0, 0, 0, 1, 1, 1, ["wall"])
    vv = np.asarray(source["verts"], dtype=float)
    tt = np.asarray([f["v"] for f in source["faces"]])
    sv = np.vstack((vv, [[0, 0, 1], [.5, .5, 1], [1, 1, 1]]))
    st = np.vstack((tt, [[8, 9, 10]]))
    uvs = [f["uv"] for f in source["faces"]] + [[[0, 0], [1, 0], [0, 1]]]
    assert np.linalg.det(np.column_stack((sv[st[-1], :2], np.ones(3)))) == 0
    v, t, labels, _ = subdivide_shell(vv, tt, sv, st, [0]*12+[1], uvs)
    assert np.all((labels >= 0) & (labels < 12))
    assert set(_edge_counts(t).values()) == {2}
    p = v[t]
    np.testing.assert_allclose(np.linalg.norm(np.cross(p[:, 1]-p[:, 0], p[:, 2]-p[:, 0]), axis=1).sum(), 12.)


def test_plane_lookup_crosses_distance_floor_bin_boundary():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    for z in (.123456789, .1234567895):
        source = _box_payload(0, 0, z, 1, 1, .2, ["wall"])
        sv = np.asarray(source["verts"], dtype=float)
        tt = np.asarray([f["v"] for f in source["faces"]])
        shell = sv.copy()
        shell[:, 2] -= 1e-13
        v, t, labels, _ = subdivide_shell(shell, tt, sv, tt, [0]*len(tt),
                                          [f["uv"] for f in source["faces"]])
        assert np.all(labels >= 0)
        assert set(_edge_counts(t).values()) == {2}


def test_source_uv_solve_uses_local_coordinates_at_large_translation():
    import pytest
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    source = _box_payload(-1000005., 1000000., 0., 5., 5., 1., ["wall"])
    vv = np.asarray(source["verts"], dtype=float)
    tt = np.asarray([f["v"] for f in source["faces"]])
    xy = np.array([[1e6, 1e6], [1e6+2, 1e6+2],
                   [1e6+4, 1e6+4+np.spacing(1e6)]])
    uv = np.array([[0., 0.], [1., 1.], [2., 2.]])
    with pytest.raises(np.linalg.LinAlgError):
        np.linalg.solve(np.column_stack((xy, np.ones(3))), uv)
    points = np.column_stack((-xy[:, 1], xy[:, 0], np.ones(3)))
    sv = np.vstack((vv, points))
    st = np.vstack((tt, [[8, 9, 10]]))
    v, t, labels, _ = subdivide_shell(
        vv, tt, sv, st, [0]*12+[1], [f["uv"] for f in source["faces"]]+[uv])
    assert np.all(labels >= 0)
    assert set(_edge_counts(t).values()) == {2}


def test_finite_micro_shell_keeps_every_surface_and_vertex():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    vv = np.array([[0., 0., 0.], [1e-8, 0., 0.], [0., 1e-8, 0.], [0., 0., 1e-8]])
    tt = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    v, t, labels, _ = subdivide_shell(vv, tt, vv, tt, [0]*4, [None]*4)
    assert set(_edge_counts(t).values()) == {2}
    assert set(labels) == set(range(4))
    assert len(t) == 4
    for point in vv:
        assert np.min(np.linalg.norm(v - point, axis=1)) < 1e-20


def test_planar_intersection_keeps_polygons_and_ignores_line_point_contacts():
    from shapely.geometry import GeometryCollection, LineString, Point, Polygon
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import _polygons
    polygon = Polygon([(0, 0), (1, 0), (0, 1)])
    contact = GeometryCollection([polygon, LineString([(2, 0), (3, 0)]), Point(4, 0)])
    assert _polygons(contact) == [polygon]


def test_rounded_plane_key_collision_keeps_distinct_supporting_planes():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    parts = []
    for angle, offset in ((.3, 0.), (.3 + 1e-10, 1000.)):
        box = _box_payload(0, offset, 0, 1, 1, 1, ["wall"])
        rotation = np.array([[np.cos(angle), -np.sin(angle), 0.],
                             [np.sin(angle), np.cos(angle), 0.], [0., 0., 1.]])
        box["verts"] = (np.asarray(box["verts"]) @ rotation.T).tolist()
        parts.append(box)
    source = _combine_payloads(*parts)
    vv = np.asarray(source["verts"])
    tt = np.asarray([f["v"] for f in source["faces"]])
    v, t, labels, _ = subdivide_shell(vv, tt, vv, tt, [0]*len(tt), [None]*len(tt))
    assert set(_edge_counts(t).values()) == {2}
    assert np.all(labels >= 0)
    for point in vv:
        assert np.min(np.linalg.norm(v - point, axis=1)) <= 1e-9


def test_finite_micro_shell_without_chart_is_not_discarded():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    vv = np.array([[0., 0., 0.], [1e-8, 0., 0.], [0., 1e-8, 0.], [0., 0., 1e-8]])
    tt = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    v, t, labels, _ = subdivide_shell(vv, tt, vv, [], [], [])
    assert len(t) == 4
    assert np.all(labels == -1)
    assert set(_edge_counts(t).values()) == {2}
    for point in vv:
        assert np.min(np.linalg.norm(v - point, axis=1)) < 1e-20


def test_noding_does_not_insert_existing_corners_on_other_edges():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    xy = np.array([[22.50000017142858, 22.33333309254942],
                   [22.508144352347454, 22.33333309254942],
                   [22.508144352347454, 22.323831548687014],
                   [23., 21.74999999254942], [22.5, 22.33333329254942]])
    vv = np.vstack([np.column_stack((xy, np.full(5, z))) for z in (0., .1)])
    bottom = np.array([[0, 1, 2], [2, 3, 4], [4, 0, 2]])
    triangles = bottom.tolist() + (bottom[:, ::-1] + 5).tolist()
    for a in range(5):
        b = (a + 1) % 5
        triangles.extend([[a, a+5, b+5], [a, b+5, b]])
    tt = np.asarray(triangles)
    assert set(_edge_counts(tt).values()) == {2}
    v, t, labels, _ = subdivide_shell(vv, tt, vv, tt, [0]*len(tt), [None]*len(tt))
    assert set(_edge_counts(t).values()) == {2}
    assert np.all(labels >= 0)
    for point in vv:
        assert np.min(np.linalg.norm(v - point, axis=1)) < 1e-12


def test_kissing_solids_preserve_original_pinch_vertex_ids():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    for offset in ((.2, .2, .2), (.2, .2, 0.)):
        source = _combine_payloads(_box_payload(0, 0, 0, .2, .2, .2, ["wall"]),
                                   _box_payload(*offset, .2, .2, .2, ["wall"]))
        vv = np.asarray(source["verts"])
        tt = np.asarray([f["v"] for f in source["faces"]])
        v, t, labels, stats = subdivide_shell(vv, tt, vv, tt, [0]*len(tt), [None]*len(tt))
        assert set(_edge_counts(t).values()) == {2}
        np.testing.assert_array_equal(v[:len(vv)], vv)
        assert set(map(tuple, t)) == set(map(tuple, tt))
        assert np.all(labels >= 0)
        assert stats["patches_skipped"] == 12


def test_sliver_refinement_never_welds_distinct_coincident_edges():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import _VertexPool, _refine_long_slivers, _edge_counts
    source = _combine_payloads(_box_payload(0, 0, 0, 2, .01, .01, ["wall"]),
                               _box_payload(0, .01, .01, 2, .01, .01, ["wall"]))
    vv = np.asarray(source["verts"])
    tt = np.asarray([f["v"] for f in source["faces"]])
    pool = _VertexPool(vv)
    out, labels = _refine_long_slivers(pool, tt, list(range(len(tt))), max_passes=1)
    np.testing.assert_array_equal(pool.points[:len(vv)], vv)
    assert set(_edge_counts(out).values()) == {2}
    first = {i for tri, label in zip(out, labels) if label < 12 for i in tri}
    second = {i for tri, label in zip(out, labels) if label >= 12 for i in tri}
    assert first.isdisjoint(second)


def test_chart_splits_propagate_by_edge_id_at_kissing_solids():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    source = _combine_payloads(_box_payload(0, 0, 0, .2, .2, .2, ["wall"]),
                               _box_payload(.2, .2, 0, .2, .2, .2, ["wall"]))
    vv = np.asarray(source["verts"])
    tt = np.asarray([f["v"] for f in source["faces"]])
    sv, st, mats = vv.tolist(), [], []
    for tri in tt:
        if not np.all(vv[tri, 0] == .2):
            st.append(tri.tolist())
            mats.append(0)
    for y0, reverse in ((0., False), (.2, True)):
        for z0, z1, material in ((0., .08, 1), (.08, .2, 2)):
            points = [[.2, y0, z0], [.2, y0+.2, z0], [.2, y0+.2, z1], [.2, y0, z1]]
            if reverse:
                points.reverse()
            base = len(sv)
            sv.extend(points)
            st.extend([[base, base+1, base+2], [base, base+2, base+3]])
            mats.extend([material, material])
    v, t, labels, _ = subdivide_shell(vv, tt, sv, st, mats, [None]*len(st))
    np.testing.assert_array_equal(v[:len(vv)], vv)
    assert set(_edge_counts(t).values()) == {2}
    split_ids = np.flatnonzero(np.linalg.norm(v - [.2, .2, .08], axis=1) < 1e-14)
    assert len(split_ids) == 2, "Each kissing edge must own its own split vertex"
    assert np.all(labels >= 0)
    for tri, label in zip(t, labels):
        p = v[tri]
        if np.all(p[:, 0] == .2):
            assert mats[label] == (1 if p[:, 2].mean() < .08 else 2)


def test_uniform_chart_does_not_absorb_finite_unmatched_boundary_strip():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    source = _box_payload(0, 0, 0, .2, .2, .2, ["wall"])
    vv = np.asarray(source["verts"])
    tt = np.asarray([f["v"] for f in source["faces"]])
    sv = np.vstack((vv, [[0., 0., .2], [.2-5e-10, 0., .2], [.2-5e-10, .2, .2], [0., .2, .2]]))
    st = np.vstack(([tri for tri in tt if not np.all(vv[tri, 2] == .2)], [[8, 9, 10], [8, 10, 11]]))
    v, t, labels, _ = subdivide_shell(vv, tt, sv, st, [0]*len(st), [None]*len(st))
    assert set(_edge_counts(t).values()) == {2}
    assert np.any(labels == -1)
    p = v[t[labels == -1]]
    area = np.linalg.norm(np.cross(p[:, 1]-p[:, 0], p[:, 2]-p[:, 0]), axis=1).sum()/2
    np.testing.assert_allclose(area, .2*5e-10, rtol=1e-7, atol=0.)
    np.testing.assert_array_equal(v[:len(vv)], vv)


def test_oblique_chart_seams_share_original_edge_split_ids():
    from scipy.spatial.transform import Rotation
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    source = _box_payload(0, 0, 0, .2, .2, .2, ["wall"])
    v = np.asarray(source["verts"])
    t = np.asarray([f["v"] for f in source["faces"]])
    sv, st, mats = v.tolist(), [], []
    for tri in t:
        if not (np.all(v[tri, 2] == .2) or np.all(v[tri, 1] == 0)):
            st.append(tri.tolist())
            mats.append(0)
    for x0, x1, material in ((0., .08, 1), (.08, .2, 2)):
        for points in ([[x0, 0, .2], [x1, 0, .2], [x1, .2, .2], [x0, .2, .2]],
                       [[x0, 0, 0], [x1, 0, 0], [x1, 0, .2], [x0, 0, .2]]):
            base = len(sv)
            sv.extend(points)
            st.extend([[base, base+1, base+2], [base, base+2, base+3]])
            mats.extend([material, material])
    rotation = Rotation.from_euler("xyz", [.371, .533, .219]).as_matrix()
    for shift in (np.zeros(3), np.array([32.123456789, -17.7654321, .123456789])):
        vv = v @ rotation.T + shift
        source_verts = np.asarray(sv) @ rotation.T + shift
        out, triangles, labels, _ = subdivide_shell(vv, t, source_verts, st, mats, [None]*len(st))
        np.testing.assert_array_equal(out[:len(vv)], vv)
        assert set(_edge_counts(triangles).values()) == {2}
        from tools.v3_engine.solid_rebuilder.planar_surface_v3 import _plane
        for points in out[triangles]:
            _plane(points)


def test_connected_coplanar_patch_preserves_pinches_linked_by_a_bridge():
    import manifold3d as m3d
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    dimensions = [(0, 0, 0, .2, .2, .1), (.2, .2, 0, .2, .2, .1),
                  (0, .1, 0, .08, .24, .1), (0, .28, 0, .28, .08, .1)]
    boxes = [_box_payload(*dims, ["wall"]) for dims in dimensions]
    solids = [m3d.Manifold(m3d.Mesh64(vert_properties=np.asarray(box["verts"]),
               tri_verts=np.asarray([f["v"] for f in box["faces"]], dtype=np.uint64))) for box in boxes]
    solid = solids[0]
    for other in solids[1:]:
        solid = solid + other
    mesh = solid.to_mesh64()
    vv, tt = np.asarray(mesh.vert_properties)[:, :3], np.asarray(mesh.tri_verts)
    assert len(np.unique(vv, axis=0)) < len(vv)
    source = _combine_payloads(*boxes)
    st = np.asarray([f["v"] for f in source["faces"]])
    out, triangles, labels, _ = subdivide_shell(vv, tt, source["verts"], st,
                                                np.repeat(np.arange(4), 12), [None]*len(st))
    np.testing.assert_array_equal(out[:len(vv)], vv)
    assert set(_edge_counts(triangles).values()) == {2}


def test_exact_cell_triangulation_retains_collinear_boundary_nodes_without_zero_faces():
    from fractions import Fraction
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import _VertexPool, _triangulate_cells
    outer = [(Fraction(-1), Fraction(-1)), (Fraction(4), Fraction(-1)), (Fraction(-1), Fraction(4))]
    ring = [(Fraction(0), Fraction(0)), (Fraction(2), Fraction(0)), (Fraction(2), Fraction(1)),
            (Fraction(0), Fraction(1)), (Fraction(0), Fraction(1, 2))]
    pool = _VertexPool([[float(x), float(y), 0.] for x, y in outer + ring])
    points = dict(enumerate(outer + ring))
    patch = {"cells": [{"tri": np.array([0, 1, 2]), "polygon": outer, "points": points,
                        "rings": [(list(zip(range(3, 8), ring)), 7)]}]}
    triangles, labels = _triangulate_cells(patch, pool)
    p = np.asarray(pool.points)[triangles]
    doubled_area = np.linalg.norm(np.cross(p[:, 1]-p[:, 0], p[:, 2]-p[:, 0]), axis=1)
    assert np.all(doubled_area > 0)
    assert doubled_area.sum() == 4
    assert {i for tri in triangles for i in tri} == set(range(3, 8))
    assert set(labels) == {7}


def test_zero_length_new_edge_collapse_does_not_create_duplicate_faces():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import _VertexPool, _collapse_zero_length_new_edges
    pool = _VertexPool([[0., 0., 0.], [0., 0., 0.], [1., 0., 0.], [0., 1., 0.]])
    triangles = [[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]]
    out, labels = _collapse_zero_length_new_edges(pool, triangles, range(4), 0)
    assert len({tuple(sorted(tri)) for tri in out}) == len(out)
    assert len(out) == 4


def test_chart_splits_propagate_across_removed_zero_area_shell_cells():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts, _plane
    source = _box_payload(0, 0, 0, .2, .2, .2, ["wall"])
    base = np.asarray(source["verts"])
    tt = np.asarray([f["v"] for f in source["faces"]])
    a, b, c = tt[0]
    vv = np.vstack((base, (base[a]+base[b])/2))
    shell = np.vstack((tt[1:], [[a,b,8],[b,c,8],[c,a,8]]))
    sv, st, mats = base.tolist(), [], []
    for tri in tt:
        if not (np.all(base[tri, 2] == 0) or np.all(base[tri, 0] == 0)):
            st.append(tri.tolist()); mats.append(0)
    for side, split in ((False, .08), (True, .12)):
        for y0, y1, material in ((0., split, 1), (split, .2, 2)):
            points = ([[0.,y0,0.],[0.,y0,.2],[0.,y1,.2],[0.,y1,0.]] if side else
                      [[0.,y0,0.],[0.,y1,0.],[.2,y1,0.],[.2,y0,0.]])
            offset = len(sv); sv.extend(points)
            st.extend([[offset,offset+1,offset+2],[offset,offset+2,offset+3]])
            mats.extend([material,material])
    out, triangles, labels, _ = subdivide_shell(vv, shell, sv, st, mats, [None]*len(st))
    assert set(_edge_counts(triangles).values()) == {2}
    np.testing.assert_array_equal(out[:len(vv)], vv)
    for p in out[triangles]:
        _plane(p)


def test_merged_chart_regions_do_not_reimprint_raw_source_grid():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    shell = _box_payload(0, 0, 0, .2, .2, .2, ["wall"])
    vv = np.asarray(shell["verts"])
    tt = np.asarray([f["v"] for f in shell["faces"]])
    counts = []
    for divisions in (1, 8):
        sv = vv.tolist()
        st = [tri.tolist() for tri in tt if not np.all(vv[tri, 2] == .2)]
        mats = [0]*len(st)
        for side in range(2):
            for x in range(divisions):
                for y in range(divisions):
                    x0 = (side + x/divisions)*.1
                    x1 = (side + (x+1)/divisions)*.1
                    y0, y1 = y/divisions*.2, (y+1)/divisions*.2
                    base = len(sv)
                    sv.extend([[x0,y0,.2], [x1,y0,.2], [x1,y1,.2], [x0,y1,.2]])
                    st.extend([[base,base+1,base+2], [base,base+2,base+3]])
                    mats.extend([side+1]*2)
        out, triangles, labels, _ = subdivide_shell(vv, tt, sv, st, mats, [None]*len(st))
        assert set(_edge_counts(triangles).values()) == {2}
        np.testing.assert_array_equal(out[:len(vv)], vv)
        p = out[triangles]
        area = np.linalg.norm(np.cross(p[:,1]-p[:,0], p[:,2]-p[:,0]),axis=1)/2
        np.testing.assert_allclose(area.sum(), .24, atol=1e-14)
        for tri, label in zip(triangles, labels):
            if np.all(out[tri,2] == .2):
                assert np.max(out[tri,0]) <= .1+1e-15 if mats[label] == 1 else np.min(out[tri,0]) >= .1-1e-15
        counts.append(len(triangles))
    assert counts[1] == counts[0], "Same-chart raw gridlines must not increase output triangles"


def test_divided_chart_patch_uses_minimal_constrained_triangles():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    source = _box_payload(0, 0, 0, .2, .2, .2, ["wall"])
    vv = np.asarray(source["verts"])
    tt = np.asarray([f["v"] for f in source["faces"]])
    sv = vv.tolist()
    st = [tri.tolist() for tri in tt if not np.all(vv[tri,2] == .2)]
    mats = [0]*len(st)
    for x0,x1,material in ((0.,.1,1),(.1,.2,2)):
        base = len(sv)
        sv.extend([[x0,0,.2],[x1,0,.2],[x1,.2,.2],[x0,.2,.2]])
        st.extend([[base,base+1,base+2],[base,base+2,base+3]])
        mats.extend([material]*2)
    out, tris, labels, _ = subdivide_shell(vv,tt,sv,st,mats,[None]*len(st))
    top = np.all(out[tris,2] == .2,axis=1)
    assert top.sum() == 4, "Each rectangular chart needs only two constrained triangles"
    assert set(_edge_counts(tris).values()) == {2}
    np.testing.assert_array_equal(out[:len(vv)],vv)
    assert np.all(labels >= 0)


def test_minimal_chart_triangulation_never_flattens_finite_surface_detail():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import _VertexPool, _minimal_chart_triangles
    points = np.array([[0.,0.,0.],[1.,0.,0.],[1.,1.,0.],[0.,1.,0.],[.5,.5,1e-11]])
    triangles = [[0,1,4],[1,2,4],[2,3,4],[3,0,4]]
    patch = {"plane":{"u":np.array([1.,0.,0.]),"v":np.array([0.,1.,0.])}}
    out, labels = _minimal_chart_triangles(patch,_VertexPool(points),triangles,[0]*4)
    assert {i for tri in out for i in tri} == set(range(5))
    assert len(out) == 4


def test_subdivision_conforms_touching_solids_without_welding_pinch_vertices():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    source = _combine_payloads(_box_payload(0,0,0,.2,.2,.2,["wall"]),
                               _box_payload(.2,.2,.08,.2,.2,.04,["wall"]))
    vv = np.asarray(source["verts"])
    tt = np.asarray([f["v"] for f in source["faces"]])
    assert vze.count_tjunctions(vv,source["faces"]) > 0
    out,tris,labels,_ = subdivide_shell(vv,tt,vv,tt,[0]*len(tt),[None]*len(tt))
    assert vze.count_tjunctions(out,[{"v":t.tolist()} for t in tris]) == 0
    np.testing.assert_array_equal(out[:len(vv)],vv)
    assert set(_edge_counts(tris).values()) == {2}
    first = {int(i) for t,label in zip(tris,labels) if label < 12 for i in t}
    second = {int(i) for t,label in zip(tris,labels) if label >= 12 for i in t}
    assert first.isdisjoint(second)


def test_sliver_refinement_batches_geometry_within_runtime_budget():
    import time
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import _VertexPool, _refine_long_slivers, _edge_counts
    source = _combine_payloads(*[_box_payload(0,j*.03,0,8,.01,.01,["wall"]) for j in range(80)])
    vv = np.asarray(source["verts"])
    tt = np.asarray([f["v"] for f in source["faces"]])
    pool = _VertexPool(vv)
    start = time.perf_counter()
    triangles,labels = _refine_long_slivers(pool,tt,list(range(len(tt))),max_passes=5)
    elapsed = time.perf_counter()-start
    assert elapsed < 5., f"Shared-edge sliver refinement exceeded 5s: {elapsed:.3f}s"
    assert len(triangles) == 145600
    assert len(labels) == len(triangles)
    assert set(_edge_counts(triangles).values()) == {2}
    np.testing.assert_array_equal(pool.points[:len(vv)],vv)


def test_minimal_chart_does_not_claim_another_patch_internal_edge():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import _VertexPool, _minimal_chart_triangles
    points = [[0.,0.,0.],[1.,0.,0.],[1.,1.,0.],[0.,1.,0.],[.5,.5,0.]]
    triangles = [[0,1,4],[1,2,4],[2,3,4],[3,0,4]]
    patch = {"plane":{"u":np.array([1.,0.,0.]),"v":np.array([0.,1.,0.])}}
    out,labels = _minimal_chart_triangles(patch,_VertexPool(points),triangles,[0]*4,
                                          forbidden_edges={(0,2),(1,3)})
    assert out == triangles
    assert labels == [0]*4


def test_closed_patches_do_not_reuse_a_reserved_bottom_diagonal():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    vv = np.array([[0.,0.,0.],[.2,0.,0.],[.2,.2,0.],[0.,.2,0.],[.1,.1,0.],
                   [.15,.15,-.1],[.05,.05,-.1]])
    tt = np.array([[0,1,4],[1,2,4],[2,3,4],[3,0,4],[1,5,2],[2,5,3],
                   [3,5,1],[1,6,3],[3,6,0],[0,6,1]])
    assert set(_edge_counts(tt).values()) == {2}
    out,tris,labels,_ = subdivide_shell(vv,tt,vv,tt,[0]*len(tt),[None]*len(tt))
    assert set(_edge_counts(tris).values()) == {2}
    np.testing.assert_array_equal(out[:len(vv)],vv)
    p,q = out[tris],vv[tt]
    np.testing.assert_allclose(np.linalg.norm(np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]),axis=1).sum(),
                               np.linalg.norm(np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]),axis=1).sum(),atol=1e-15)


def test_subdivision_recovers_source_chart_under_small_manifold_drift():
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts
    box = _box_payload(0.0, 0.0, 0.0, 0.2, 0.2, 0.2, ["side", "top"])
    vv = np.asarray(box["verts"], dtype=np.float64)
    tt = np.asarray([f["v"] for f in box["faces"]], dtype=np.int64)
    mats = [int(f["m"]) for f in box["faces"]]
    sv = vv.copy()
    top_mask = sv[:, 2] > 0.1
    # Apply Manifold-scale coplanar + normal drift (~2.4e-6 m / 1.5e-6 rad) that misses 1e-9 bins.
    sv[top_mask, 2] += 2.1e-6 + 1.5e-6 * (sv[top_mask, 0] - 0.1)
    out, tris, labels, _ = subdivide_shell(vv, tt, sv, tt, mats, [None] * len(tt))
    assert set(_edge_counts(tris).values()) == {2}
    top_tris = np.all(out[tris, 2] > 0.19, axis=1)
    assert int(top_tris.sum()) == 2
    assert np.all(labels >= 0)
    assert np.all(np.asarray(mats)[labels[top_tris]] == 1), (
        f"Expected top chart material 1, got {np.asarray(mats)[labels[top_tris]]}"
    )


def test_direct_solid_core_clamps_angled_thin_lip_prism_growth():
    """Near-corner rays (0.96*p + 0.04*c) clamp prisms above thin bevel lips outside 0.85*p reach."""
    verts = [
        [0.0, 0.0, 0.02],   # 0 top front-left
        [1.0, 0.0, 0.02],   # 1 top front-right
        [0.5, 1.0, 0.02],   # 2 top thin tip
        [0.0, 0.0, -0.12],  # 3 deep base left
        [1.0, 0.0, -0.12],  # 4 deep base right
        [0.2, 0.92, -0.12], # 5 deep shelf edge left
        [0.8, 0.92, -0.12], # 6 deep shelf edge right
        [0.3, 0.92, 0.011], # 7 thin lip step left
        [0.7, 0.92, 0.011], # 8 thin lip step right
        [0.5, 1.0, 0.011],  # 9 thin lip underside tip
    ]
    faces = [
        {"v": [0, 1, 2], "m": 0, "uv": [[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]]},
        {"v": [4, 3, 5], "m": 0, "uv": [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]]},
        {"v": [4, 5, 6], "m": 0, "uv": [[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]},
        {"v": [8, 7, 9], "m": 0, "uv": [[1.0, 0.0], [0.0, 0.0], [0.5, 1.0]]},
    ]
    src = {"materials": ["Trim"], "verts": verts, "faces": faces}
    res = dsc.rebuild_direct_solid_core(src, src, max_core_depth_m=0.075)
    v_out = np.asarray(res["payload"]["verts"], dtype=np.float64)
    tip_verts = v_out[v_out[:, 1] >= 0.95]
    assert len(tip_verts) > 0
    assert float(tip_verts[:, 2].min()) >= 0.009, (
        f"Prism sidewall extruded past thin 9mm underside lip: min z={float(tip_verts[:, 2].min())}"
    )


def test_subdivision_broadcasts_source_chart_to_all_drifted_sibling_planes():
    """Exact source chart hits must still broadcast to drifted sibling shell micro-planes."""
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts

    box = _box_payload(0.0, 0.0, 0.0, 0.4, 0.4, 0.4, ["other", "angled_front"])
    sv = np.asarray(box["verts"], dtype=np.float64)
    # Rotate around Z so front face normal matches oblique exterior wall (~[-0.7772, 0.6292, 0]).
    c, s = np.cos(0.68), np.sin(0.68)
    rot = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    sv = sv @ rot.T
    st = np.asarray([f["v"] for f in box["faces"]], dtype=np.int64)
    # Tag both triangles on local x=0 front face (quad 5: verts 2,0,4,6) as material 1 ("angled_front").
    front_tris = np.array([all(v_idx in (0, 2, 4, 6) for v_idx in t) for t in st], dtype=bool)
    mats = [1 if bool(is_f) else 0 for is_f in front_tris]

    # Drift ONE vertex (index 6) along the angled normal by +3e-6 m in the shell mesh so one front
    # triangle matches the source plane at 0m while its sibling sits 3e-6m away as a separate 1e-9 plane.
    vv = sv.copy()
    p0, p1, p2 = sv[st[np.flatnonzero(front_tris)[0]]]
    n_front = np.cross(p1 - p0, p2 - p0)
    n_front /= np.linalg.norm(n_front)
    vv[6] += 3e-6 * n_front

    out, tris, labels, stats = subdivide_shell(vv, st, sv, st, mats, [None] * len(st))
    assert set(_edge_counts(tris).values()) == {2}
    # Find output triangles near front corner vertex 6 & vertex 2 (both drifted & undrifted halves).
    out_cents = out[tris].mean(axis=1)
    out_front_tris = []
    for ti, t in enumerate(tris):
        tri_n = np.cross(out[t[1]] - out[t[0]], out[t[2]] - out[t[0]])
        tri_n /= np.linalg.norm(tri_n)
        if float(tri_n @ n_front) > 0.999 and abs(float((out_cents[ti] - p0) @ n_front)) < 1e-4:
            out_front_tris.append(ti)
    assert len(out_front_tris) >= 2
    assert np.all(labels[out_front_tris] >= 0), f"Sibling drifted micro-plane dropped to -1: {labels[out_front_tris]}"
    assert np.all(np.asarray(mats)[labels[out_front_tris]] == 1)


def test_direct_solid_core_clamps_bottom_prism_under_shallow_slanted_ramp():
    """Opposing corner hits between 1.1mm and 3mm (z=0 bottom under shallow ramp) must clamp extrusion."""
    # Ramp slopes z=0..0.06m (normal ~ [-0.287, 0, 0.958]) above a z=0 bottom plate, so at the
    # shallow thin corner (0.96*p + 0.04*c) the ramp sits ~1.7mm above z=0 (below the old 3mm floor).
    verts = [
        [0.0, 0.0, 0.0],    # 0 thin front-left
        [0.0, 1.0, 0.0],    # 1 thin front-right
        [0.2, 0.5, 0.0],    # 2 deep inner corner
        [0.0, 0.0, 0.0005], # 3 ramp toe left (above z=0)
        [0.0, 1.0, 0.0005], # 4 ramp toe right
        [0.2, 0.5, 0.06],   # 5 ramp upper edge (dot(n_bottom, n_ramp) ~ -0.958)
    ]
    faces = [
        {"v": [0, 2, 1], "m": 0, "uv": [[0.0, 0.0], [0.2, 0.5], [0.0, 1.0]]},  # bottom n=(0,0,-1)
        {"v": [3, 4, 5], "m": 0, "uv": [[0.0, 0.0], [0.0, 1.0], [0.2, 0.5]]},  # ramp top n=(-0.287,0,0.958)
    ]
    src = {"materials": ["Ramp"], "verts": verts, "faces": faces}
    res = dsc.rebuild_direct_solid_core(src, src, max_core_depth_m=0.075)
    v_out = np.asarray(res["payload"]["verts"], dtype=np.float64)
    thin_edge = v_out[v_out[:, 0] <= 0.02]
    assert len(thin_edge) > 0
    assert float(thin_edge[:, 2].max()) <= 0.005, (
        f"Bottom prism extruded past thin slanted ramp toe: max z={float(thin_edge[:, 2].max())}"
    )


def test_two_pass_reserved_edges_blocks_diagonal_colliding_with_later_patch_split_edge():
    """Patch 1 retriangulation must not pick a split diagonal already created by a later patch."""
    from tools.v3_engine.solid_rebuilder.planar_surface_v3 import subdivide_shell, _edge_counts

    vv = np.array([
        [0.0, 0.0, 0.0],   # 0
        [0.4, 0.0, 0.0],   # 1
        [0.25, 0.2, 0.0],  # 2
        [0.0, 0.2, 0.0],   # 3
        [0.15, 0.1, 0.0],  # 4 interior vertex on top patch
    ], dtype=np.float64)
    # Top patch (tris 0..3, z=+0) precedes bottom patch (tris 4..5, z=-0).
    tt = np.array([
        [0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4],
        [1, 0, 2], [2, 0, 3],
    ], dtype=np.int64)
    assert set(_edge_counts(tt).values()) == {2}

    # Source charts split top edge (0, 1) at m=(0.2, 0, 0) via triangle (0, m, 3) vs (m, 1, 2, 3),
    # which splits bottom tri [1, 0, 2] along new edge (m, 2) on the later patch.
    sv = np.array([
        [0.0, 0.0, 0.0],
        [0.2, 0.0, 0.0],
        [0.4, 0.0, 0.0],
        [0.25, 0.2, 0.0],
        [0.0, 0.2, 0.0],
    ], dtype=np.float64)
    st = np.array([
        [0, 1, 4],   # mat 1
        [1, 2, 3],   # mat 0
        [1, 3, 4],   # mat 0
    ], dtype=np.int64)
    out, tris, labels, _ = subdivide_shell(vv, tt, sv, st, [1, 0, 0], [None] * 3)
    assert set(_edge_counts(tris).values()) == {2}
    assert np.all(labels >= -1)


def test_direct_solid_core_clamps_zero_toe_ramp_via_085_opposing_ray():
    """When ramp starts at z=0.0, 0.96*p clears the <1mm toe while 0.85*p hits ~3mm and must clamp."""
    # Ramp spans x=0..0.3, z=0..0.06 (slope 0.2 -> at 0.96*p (x=0.012) z=0.0024? Make slope shallow
    # enough (x=0..0.3, z=0..0.02 -> z=0.0008 at x=0.012, z=0.003 at x=0.045) so 0.96*p starts above it).
    verts = [
        [0.0, 0.0, 0.0],    # 0 ramp toe left (z=0.0 exact)
        [0.0, 1.0, 0.0],    # 1 ramp toe right
        [0.3, 0.5, 0.0],    # 2 deep bottom inner corner
        [0.3, 0.5, 0.02],   # 3 ramp upper inner corner (slope = 0.02/0.3 = 0.0667 -> at x=0.045 z=0.003)
    ]
    faces = [
        {"v": [0, 2, 1], "m": 0, "uv": [[0.0, 0.0], [0.3, 0.5], [0.0, 1.0]]},  # bottom n=(0,0,-1)
        {"v": [0, 1, 3], "m": 0, "uv": [[0.0, 0.0], [0.0, 1.0], [0.3, 0.5]]},  # ramp top n=(-0.0665,0,0.9978)
    ]
    src = {"materials": ["Ramp"], "verts": verts, "faces": faces}
    res = dsc.rebuild_direct_solid_core(src, src, max_core_depth_m=0.075)
    v_out = np.asarray(res["payload"]["verts"], dtype=np.float64)
    thin_edge = v_out[v_out[:, 0] <= 0.03]
    assert len(thin_edge) > 0
    assert float(thin_edge[:, 2].max()) <= 0.005, (
        f"Bottom prism extruded past zero-toe slanted ramp: max z={float(thin_edge[:, 2].max())}"
    )


def test_slanted_louver_acute_corner_never_protrudes_past_fascia():
    """Slanted underside face meeting vertical front fascia must project back vertices inside fascia."""
    # Fascia plane y = -48.0, z in [2.125, 2.25], normal (0, -1, 0).
    # Slanted louver underside slopes up/inward from y=-48.0, z=2.125 to y=-47.0, z=2.375
    # with normal ~ (0, +0.2425, -0.9701), making an acute corner with the vertical fascia.
    verts = [
        [0.0, -48.0, 2.125],  # 0 front-left bottom
        [1.0, -48.0, 2.125],  # 1 front-right bottom
        [0.0, -48.0, 2.250],  # 2 front-left top fascia
        [1.0, -48.0, 2.250],  # 3 front-right top fascia
        [0.0, -47.0, 2.375],  # 4 back-left underside
        [1.0, -47.0, 2.375],  # 5 back-right underside
        [0.0, -47.0, 2.500],  # 6 back-left top
        [1.0, -47.0, 2.500],  # 7 back-right top
    ]
    faces = [
        # Front vertical fascia n = (0, -1, 0)
        {"v": [0, 1, 3], "m": 0, "uv": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]},
        {"v": [0, 3, 2], "m": 0, "uv": [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]]},
        # Slanted underside n = (0, +0.2425, -0.9701)
        {"v": [1, 0, 4], "m": 0, "uv": [[1.0, 0.0], [0.0, 0.0], [0.0, 1.0]]},
        {"v": [1, 4, 5], "m": 0, "uv": [[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]},
        # Slanted top n = (0, -0.2425, +0.9701)
        {"v": [2, 3, 7], "m": 0, "uv": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]},
        {"v": [2, 7, 6], "m": 0, "uv": [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]]},
    ]
    src = {"materials": ["Louver"], "verts": verts, "faces": faces}
    res = dsc.rebuild_direct_solid_core(src, src, max_core_depth_m=0.05)
    v_out = np.asarray(res["payload"]["verts"], dtype=np.float64)
    assert len(v_out) > 0
    assert float(v_out[:, 1].min()) >= -48.0 - 1e-5, (
        f"Acute slanted louver underside protruded past fascia y=-48.0: min y={float(v_out[:, 1].min())}"
    )


def test_slanted_ramp_touching_z_min_preserves_front_plane():
    """A slanted z=0 ramp must clamp back vertices into bbox rather than flipping +2.5mm outward."""
    # Ramp edge (0,1) lies on bmin_l[2] = 0.0 while rising to z=0.125 at y=0.5 (n ~ (0, -0.2425, +0.9701)).
    verts = [
        [0.0, 0.0, 0.0],    # 0 ramp toe left on z=0
        [1.0, 0.0, 0.0],    # 1 ramp toe right on z=0
        [1.0, 0.5, 0.125],  # 2 ramp top right
        [0.0, 0.5, 0.125],  # 3 ramp top left
        [0.0, 0.5, 0.0],    # 4 back-bottom left
        [1.0, 0.5, 0.0],    # 5 back-bottom right
    ]
    faces = [
        {"v": [0, 1, 2], "m": 0, "uv": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]},
        {"v": [0, 2, 3], "m": 0, "uv": [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]]},
        {"v": [4, 5, 1], "m": 0, "uv": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]},
        {"v": [4, 1, 0], "m": 0, "uv": [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]]},
    ]
    src = {"materials": ["Ramp"], "verts": verts, "faces": faces}
    res = dsc.rebuild_direct_solid_core(src, src, max_core_depth_m=0.05)
    v_out = np.asarray(res["payload"]["verts"], dtype=np.float64)
    f_out = np.asarray([f["v"] for f in res["payload"]["faces"]], dtype=np.int64)
    assert len(v_out) > 0 and len(f_out) > 0
    # Ramp upper surface z(y) = 0.25 * y; no output vertex should exceed z(y) + 0.0005m.
    excess = v_out[:, 2] - (0.25 * v_out[:, 1])
    assert float(excess.max()) <= 5e-4, (
        f"Slanted z=0 ramp flipped outward along +n: max plane overshoot={float(excess.max()):.6f}m"
    )
    assert float(v_out[:, 2].min()) >= -1e-5, (
        f"Ramp back vertices escaped z=0 bbox min: min z={float(v_out[:, 2].min()):.6f}m"
    )


def test_extract_clean_positive_shells_preserves_views26_visible_shadowed_island(monkeypatch):
    """Positive islands seen by any of VIEWS_26 must never be dropped as buried_shells_dropped."""
    import manifold3d as m3d

    # Large exterior overhang cube + small positive louver island underneath it.
    overhang = m3d.Manifold.cube([2.0, 2.0, 0.2]).translate([0.0, 0.0, 1.0])
    louver = m3d.Manifold.cube([0.5, 0.5, 0.1]).translate([0.75, 0.0, 0.5])
    combined = m3d.Manifold.batch_boolean([overhang, louver], m3d.OpType.Add)

    # Simulate 128-ray exposure falsely classifying all faces as hidden / buried (front+back == 0, interior == 0).
    monkeypatch.setattr(dsc, "compute_side_exposure", lambda _v, t, *_a, **_k: (np.zeros(len(t)), np.zeros(len(t))))
    monkeypatch.setattr(dsc, "interior_visibility", lambda _v, t, *_a, **_k: (np.zeros(len(t), dtype=bool), 0))

    _res_m, _uv, _ut, stats = dsc._extract_clean_positive_shells(combined, drop_fully_buried=True)
    assert stats["buried_shells_dropped"] == 0, f"VIEWS_26 visible island was falsely dropped: {stats}"
    assert stats["pos_shells"] == 2


def test_edge_third_ray_clamps_wall_hypotenuse_before_interior_opening():
    """Edge-third probes catch interior opening walls missed by 0.85*p and 0.96*p corner rays."""
    # Wall at y=-48.2 facing -Y as a 1m x 1m triangle in x=[34..35], z=[0..1]:
    # (34,-48.2,1), (35,-48.2,0), (35,-48.2,1) -> 0.85*p and 0.96*p sit near the top-right/corners,
    # while edge-third points along the hypotenuse enter the room opening behind y=-47.0 at x<34.75, z<0.5.
    verts = [
        [34.0, -48.2, 1.0],  # 0 wall top-left
        [35.0, -48.2, 0.0],  # 1 wall bottom-right
        [35.0, -48.2, 1.0],  # 2 wall top-right
        # Interior opening wall at y=-47.0 facing +Y (opposing wall hit when extruding +Y from -48.2)
        [34.0, -47.0, 0.0],  # 3
        [34.75, -47.0, 0.0], # 4
        [34.75, -47.0, 0.5], # 5
        [34.0, -47.0, 0.5],  # 6
        # Far back wall at y=-44.0 so max_core_depth=2.0 would blow past y=-47.0 if unclamped
        [34.0, -44.0, 0.0],  # 7
        [35.0, -44.0, 0.0],  # 8
        [35.0, -44.0, 1.0],  # 9
        [34.0, -44.0, 1.0],  # 10
    ]
    faces = [
        {"v": [0, 1, 2], "m": 0, "uv": [[0.0, 1.0], [1.0, 0.0], [1.0, 1.0]]},   # n = (0, -1, 0)
        {"v": [3, 5, 4], "m": 0, "uv": [[0.0, 0.0], [1.0, 1.0], [1.0, 0.0]]},   # n = (0, +1, 0)
        {"v": [3, 6, 5], "m": 0, "uv": [[0.0, 0.0], [0.0, 1.0], [1.0, 1.0]]},   # n = (0, +1, 0)
        {"v": [7, 8, 9], "m": 0, "uv": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]},   # n = (0, +1, 0)
        {"v": [7, 9, 10], "m": 0, "uv": [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]]},  # n = (0, +1, 0)
    ]
    src = {"materials": ["Wall"], "verts": verts, "faces": faces}
    res = dsc.rebuild_direct_solid_core(src, src, max_core_depth_m=2.0)
    v_out = np.asarray(res["payload"]["verts"], dtype=np.float64)
    assert len(v_out) > 0
    # Front wall at y=-48.2 must stop strictly before interior opening y=-47.0 (none between -47.0 and -46.0).
    protruding = v_out[(v_out[:, 0] < 34.74) & (v_out[:, 2] < 0.49) & (v_out[:, 1] > -47.0 + 1e-4) & (v_out[:, 1] < -46.0)]
    assert len(protruding) == 0, f"Wall prism protruded past interior opening y=-47.0: {protruding}"


def test_extract_clean_positive_shells_skips_decompose_when_no_buried_positive_shells(monkeypatch):
    """When buried_bboxes is empty, skip decompose() and never drop pm.volume() <= min_vol slivers."""
    import manifold3d as m3d

    c1 = m3d.Manifold.cube([1.0, 1.0, 1.0])
    # Tiny visible island whose volume (8e-6) is below min_vol=1e-4; must survive when not buried!
    c_tiny = m3d.Manifold.cube([0.02, 0.02, 0.02]).translate([2.0, 0.0, 0.0])
    combined = m3d.Manifold.batch_boolean([c1, c_tiny], m3d.OpType.Add)

    def _forbid_chunked_union(*_args, **_kwargs):
        raise AssertionError("_chunked_union() must not run when buried_bboxes is empty")

    monkeypatch.setattr(dsc, "_chunked_union", _forbid_chunked_union)
    res_m, uv, ut, stats = dsc._extract_clean_positive_shells(combined, drop_fully_buried=True, min_vol=1e-4)
    assert stats["buried_shells_dropped"] == 0
    assert float(uv[:, 0].max()) >= 2.01, "Visible island with vol <= min_vol was falsely dropped"
    assert len(ut) > 0 and res_m.status() == m3d.Error.NoError
