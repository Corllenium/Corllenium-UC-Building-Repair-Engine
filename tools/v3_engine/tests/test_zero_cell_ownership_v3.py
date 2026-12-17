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
