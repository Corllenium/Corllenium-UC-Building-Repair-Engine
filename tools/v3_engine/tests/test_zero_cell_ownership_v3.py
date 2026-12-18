from collections import Counter

import numpy as np
import pytest

from tools.v3_engine.solid_rebuilder import planar_surface_v3 as planar


def _zero_cell_fixture(safe=True):
    vertices = np.array([[0.,0.,0.],[.2,0.,0.],[0.,.1,0.],[.1,0.,0.],[.1,.025,0.]])
    triangles = [[0,1,2],[0,3,1],[0,2,3]]
    triangles += [[1,3,4],[3,2,4],[2,1,4]] if safe else [[1,3,2]]
    return vertices,np.asarray(triangles)


def test_zero_cell_collision_is_prevented_with_one_shared_edge_split():
    from tools.v3_engine.solid_rebuilder.zero_cell_ownership_v3 import prepare_zero_cell_edges
    vertices,triangles = _zero_cell_fixture()
    vv,tt,stats = prepare_zero_cell_edges(vertices,triangles)
    np.testing.assert_array_equal(vv[:len(vertices)],vertices)
    assert len(vv) == len(vertices)+1
    assert stats['zero_cell_ownership_splits'] == 1
    assert set(planar._edge_counts(tt).values()) == {2}
    assert (0,2) in planar._edge_counts(tt)
    assert (1,2) not in planar._edge_counts(tt)
    out,faces,labels,_ = planar.subdivide_shell(vv,tt,vertices,triangles,[0]*len(triangles),[None]*len(triangles))
    assert set(planar._edge_counts(faces).values()) == {2}
    before = sum(np.linalg.norm(np.cross(vertices[t[1]]-vertices[t[0]],vertices[t[2]]-vertices[t[0]]))/2 for t in triangles)
    after = sum(np.linalg.norm(np.cross(out[t[1]]-out[t[0]],out[t[2]]-out[t[0]]))/2 for t in faces)
    assert after == pytest.approx(before,rel=1e-14,abs=1e-16)


def test_finite_near_collinear_triangle_is_not_retired():
    from tools.v3_engine.solid_rebuilder.zero_cell_ownership_v3 import prepare_zero_cell_edges
    vertices,triangles = _zero_cell_fixture()
    vertices[3,2] = 1e-18
    vv,tt,stats = prepare_zero_cell_edges(vertices,triangles)
    np.testing.assert_array_equal(vv,vertices)
    np.testing.assert_array_equal(tt,triangles)
    assert stats['zero_cell_ownership_splits'] == 0


def test_collision_with_no_safe_neighbor_fails_closed():
    from tools.v3_engine.solid_rebuilder.zero_cell_ownership_v3 import prepare_zero_cell_edges
    vertices,triangles = _zero_cell_fixture(safe=False)
    with pytest.raises(ValueError,match='no safe representable shared-edge split'):
        prepare_zero_cell_edges(vertices,triangles)


def test_collapsed_midpoint_fails_closed():
    from tools.v3_engine.solid_rebuilder.zero_cell_ownership_v3 import prepare_zero_cell_edges
    vertices,triangles = _zero_cell_fixture()
    vertices[1] = [1.,0.,0.]
    vertices[2] = [1.,np.nextafter(0.,1.),0.]
    vertices[3] = [.5,0.,0.]
    vertices[4] = [.75,.2,.1]
    with pytest.raises(ValueError,match='no safe representable shared-edge split'):
        prepare_zero_cell_edges(vertices,triangles)


def test_multiple_hazards_recompute_edge_ownership():
    from tools.v3_engine.solid_rebuilder.zero_cell_ownership_v3 import prepare_zero_cell_edges
    vertices,triangles = _zero_cell_fixture()
    vv = np.vstack((vertices,vertices+[1.,0.,0.]))
    tt = np.vstack((triangles,triangles+len(vertices)))
    out,faces,stats = prepare_zero_cell_edges(vv,tt)
    np.testing.assert_array_equal(out[:len(vv)],vv)
    assert stats['zero_cell_ownership_splits'] == 2
    assert set(planar._edge_counts(faces).values()) == {2}


@pytest.mark.parametrize("offset", [[0.,0.,0.], [12.5,-8.,4.]])
def test_coincident_original_pinch_vertices_keep_their_zero_cell_separator(offset):
    vertices = np.array([[0.,0.,0.],[.4,0.,0.],[.2,0.,0.],
                         [.1,0.,0.],[.1,0.,0.],[0.,.2,0.],[0.,0.,.2]])
    vertices += offset
    triangles = np.array([[0,1,2],[0,2,3],[1,0,4],
                          [0,3,5],[3,2,5],[2,1,5],
                          [0,6,4],[4,6,1],[0,5,6],[1,6,5]])
    assert set(planar._edge_counts(triangles).values()) == {2}
    out, faces, labels, stats = planar.subdivide_shell(
        vertices, triangles, vertices, triangles,
        [0]*len(triangles), [None]*len(triangles))
    np.testing.assert_array_equal(out[:len(vertices)], vertices)
    assert set(planar._edge_counts(faces).values()) == {2}
    assert stats["retained_pinch_zero_cells"] == 3
    assert {3,4}.issubset(set(faces.ravel()))
    assert not any(3 in tri and 4 in tri for tri in faces)
    before = np.cross(vertices[triangles[:,1]]-vertices[triangles[:,0]],
                      vertices[triangles[:,2]]-vertices[triangles[:,0]])
    after = np.cross(out[faces[:,1]]-out[faces[:,0]], out[faces[:,2]]-out[faces[:,0]])
    np.testing.assert_allclose(np.linalg.norm(after,axis=1).sum(),
                               np.linalg.norm(before,axis=1).sum(), rtol=1e-14,atol=1e-16)


def _redundant_separator_fixture(height=0.):
    from fractions import Fraction
    vertices = np.array([[0.,0.,0.],[.4,0.,0.],[.2,0.,height],
                         [0.,.2,0.],[0.,0.,.2]])
    triangles = np.array([[0,1,2],[0,2,3],[2,1,3],
                          [0,4,1],[0,3,4],[1,4,3]])
    pool = planar._VertexPool(vertices)
    pool.edge_splits[(0,1)][Fraction(1,2)] = 2
    faces, labels = planar._split_original_triangles(pool,triangles,7)
    return vertices, triangles, np.asarray(faces), np.asarray(labels)


def test_existing_edge_chain_retires_redundant_exact_zero_separator():
    vertices, original, faces, labels = _redundant_separator_fixture()
    before_vertices = vertices.copy()
    assert Counter(planar._edge_counts(faces).values()) == {1:1,2:7,3:2}
    out, out_labels, retired = planar._retire_redundant_zero_cells(vertices,faces,labels)
    assert retired == 1
    assert set(planar._edge_counts(out).values()) == {2}
    keep = np.array([set(tri) != {0,1,2} for tri in faces])
    np.testing.assert_array_equal(out,faces[keep])
    np.testing.assert_array_equal(out_labels,labels[keep])
    np.testing.assert_array_equal(vertices,before_vertices)
    assert set(np.asarray(out).ravel()) == set(range(len(vertices)))


@pytest.mark.parametrize("height", [1e-18, 1e-200])
def test_redundant_separator_with_finite_area_is_retained(height):
    vertices, original, faces, labels = _redundant_separator_fixture(height=height)
    out, out_labels, retired = planar._retire_redundant_zero_cells(vertices,faces,labels)
    assert retired == 0
    np.testing.assert_array_equal(out,faces)
    np.testing.assert_array_equal(out_labels,labels)


def test_essential_exact_zero_separator_is_retained():
    vertices, original, faces, labels = _redundant_separator_fixture()
    assert set(planar._edge_counts(original).values()) == {2}
    labels = np.arange(len(original))
    out, out_labels, retired = planar._retire_redundant_zero_cells(vertices,original,labels)
    assert retired == 0
    np.testing.assert_array_equal(out,original)
    np.testing.assert_array_equal(out_labels,labels)


def test_redundant_zero_separator_requires_opposite_surviving_halfedges():
    vertices, original, faces, labels = _redundant_separator_fixture()
    fi = next(i for i,tri in enumerate(faces) if set(tri) == {0,2,3})
    faces[fi] = faces[fi,::-1]
    out, out_labels, retired = planar._retire_redundant_zero_cells(vertices,faces,labels)
    assert retired == 0
    np.testing.assert_array_equal(out,faces)
    np.testing.assert_array_equal(out_labels,labels)
