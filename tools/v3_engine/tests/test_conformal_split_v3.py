from collections import Counter

import numpy as np
import pytest

from tools.v3_engine.solid_rebuilder import verify_zero_error as vze


def _box(origin, size):
    x, y, z = origin
    dx, dy, dz = size
    vertices = np.array([[a, b, c] for c in (z, z+dz) for b in (y, y+dy)
                         for a in (x, x+dx)], dtype=float)
    triangles = np.array([[0,2,3], [0,3,1], [4,5,7], [4,7,6],
                          [0,1,5], [0,5,4], [1,3,7], [1,7,5],
                          [3,2,6], [3,6,7], [2,0,4], [2,4,6]])
    return vertices, triangles


def _touching_boxes():
    a, ta = _box((0,0,0), (2,2,2))
    b, tb = _box((.5,-1,-1), (1,1,1))
    return np.vstack((a,b)), np.vstack((ta,tb+len(a)))


def _faces(triangles):
    return [{"v": t.tolist()} for t in triangles]


def _assert_preserved(v, t, out_v, out_t, labels):
    np.testing.assert_array_equal(out_v[:len(v)], v)
    counts = Counter(tuple(sorted((int(a),int(b)))) for tri in out_t
                     for a,b in zip(tri,np.roll(tri,-1)))
    assert set(counts.values()) == {2}
    before = np.cross(v[t[:,1]]-v[t[:,0]], v[t[:,2]]-v[t[:,0]])
    after = np.cross(out_v[out_t[:,1]]-out_v[out_t[:,0]],
                     out_v[out_t[:,2]]-out_v[out_t[:,0]])
    assert np.all(np.einsum('ij,ij->i', after, before[labels]) > 0)
    for i in range(len(t)):
        np.testing.assert_allclose(after[labels == i].sum(axis=0), before[i], atol=1e-12)
    assert vze.count_tjunctions(out_v.tolist(), _faces(out_t), tol=1e-6) == 0
    assert vze.count_tjunctions(out_v.tolist(), _faces(out_t)) == 0


def test_touching_solid_edges_split_with_local_vertex_copies():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    v, t = _touching_boxes()
    assert vze.count_tjunctions(v.tolist(), _faces(t), tol=1e-6) > 0
    out_v, out_t, labels, stats = split_geometric_tjunctions(v,t,np.arange(len(t)))
    _assert_preserved(v,t,out_v,out_t,labels)
    assert stats['geometric_edge_splits'] >= 2
    for vertex in (14,15):
        copies = np.flatnonzero(np.all(out_v == v[vertex],axis=1))
        assert len(copies) >= 2
        assert vertex in copies
        assert any(index >= len(v) for index in copies)
    assert all(set(tri).isdisjoint(range(8,16)) for tri in out_t[labels<12])


def test_contacts_on_multiple_triangle_edges_remain_closed_and_conformal():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    pieces = [_box((0,0,0),(2,2,2)), _box((-1,.5,-1),(1,1,1)),
              _box((.5,2,-1),(1,1,1))]
    v = np.vstack([piece[0] for piece in pieces])
    t = np.vstack([piece[1]+8*i for i,piece in enumerate(pieces)])
    out_v,out_t,labels,_ = split_geometric_tjunctions(v,t,np.arange(len(t)))
    _assert_preserved(v,t,out_v,out_t,labels)


def test_already_conformal_shell_is_unchanged():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    v,t = _box((0,0,0),(2,2,2))
    labels = np.arange(len(t))
    out_v,out_t,out_labels,stats = split_geometric_tjunctions(v,t,labels)
    np.testing.assert_array_equal(out_v,v)
    np.testing.assert_array_equal(out_t,t)
    np.testing.assert_array_equal(out_labels,labels)
    assert stats['geometric_edge_splits'] == 0


def test_nearby_surfaces_outside_contact_tolerance_are_not_joined():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    v,t = _touching_boxes()
    v[8:,1] -= 2e-4
    out_v,out_t,labels,stats = split_geometric_tjunctions(v,t,np.arange(len(t)))
    np.testing.assert_array_equal(out_v,v)
    np.testing.assert_array_equal(out_t,t)
    assert stats['geometric_edge_splits'] == 0
    assert vze.count_tjunctions(out_v.tolist(),_faces(out_t),tol=1e-6) == 0
    assert vze.count_tjunctions(out_v.tolist(),_faces(out_t)) > 0


def test_finite_sliver_opposite_corner_is_not_copied_onto_its_own_edge():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    v = np.array([[0,0,0],[2,0,0],[1,5e-7,0],[0,0,1]],dtype=float)
    t = np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])
    out_v,out_t,labels,stats = split_geometric_tjunctions(v,t,np.arange(len(t)))
    before = np.linalg.norm(np.cross(v[t[:,1]]-v[t[:,0]],v[t[:,2]]-v[t[:,0]]),axis=1)
    after = np.linalg.norm(np.cross(out_v[out_t[:,1]]-out_v[out_t[:,0]],
                                   out_v[out_t[:,2]]-out_v[out_t[:,0]]),axis=1)
    for i in range(len(t)):
        np.testing.assert_allclose(after[labels==i].sum(),before[i],rtol=1e-12,atol=1e-14)
    assert np.all(after>0)


def test_unused_coordinates_do_not_subdivide_surfaces():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    v,t = _box((0,0,0),(2,2,2))
    v = np.vstack((v,[[1,0,0]]))
    out_v,out_t,labels,stats = split_geometric_tjunctions(v,t,np.arange(len(t)))
    np.testing.assert_array_equal(out_v,v)
    np.testing.assert_array_equal(out_t,t)
    assert stats['geometric_edge_splits'] == 0


def test_split_uses_exact_contact_coordinates_without_moving_originals():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    v,t = _touching_boxes()
    rotation = np.array([[1.,2.,3.],[-2.,1.,0.],[-3.,-6.,5.]])
    rotation /= np.linalg.norm(rotation,axis=1)[:,None]
    v = v @ rotation + np.array([20.4,-16.8,11.2])
    out_v,out_t,labels,_ = split_geometric_tjunctions(v,t,np.arange(len(t)))
    _assert_preserved(v,t,out_v,out_t,labels)
    assert all(any(np.array_equal(p,q) for q in v) for p in out_v[len(v):])


def _tetra_at(point):
    v = np.asarray(point)+np.array([[0,0,0],[.13,-.12,-.16],[-.11,-.13,-.12],[.03,-.21,-.09]])
    t = np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])
    return v,t


def _assert_positive_orientation(v,t,out_v,out_t,labels):
    before = np.cross(v[t[:,1]]-v[t[:,0]],v[t[:,2]]-v[t[:,0]])
    after = np.cross(out_v[out_t[:,1]]-out_v[out_t[:,0]],out_v[out_t[:,2]]-out_v[out_t[:,0]])
    assert np.all(np.einsum('ij,ij->i',after,before[labels])>0)


def test_same_fraction_contacts_do_not_create_a_transverse_zero_area_chain():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    a,ta = _box((0,0,0),(2,2,2))
    b,tb = _tetra_at((1,0,0))
    c,tc = _tetra_at((1,5e-7,0))
    v,t = np.vstack((a,b,c)),np.vstack((ta,tb+8,tc+12))
    out_v,out_t,labels,_ = split_geometric_tjunctions(v,t,np.arange(len(t)))
    _assert_positive_orientation(v,t,out_v,out_t,labels)


def test_near_collinear_contact_cannot_reverse_finite_triangles():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    a = np.array([[0,0,0],[2,0,0],[1,5e-7,0],[0,0,1]],dtype=float)
    ta = np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])
    b,tb = _tetra_at((1,8e-7,0))
    v,t = np.vstack((a,b)),np.vstack((ta,tb+4))
    out_v,out_t,labels,_ = split_geometric_tjunctions(v,t,np.arange(len(t)))
    _assert_positive_orientation(v,t,out_v,out_t,labels)


def test_one_contact_near_two_edges_cannot_collapse_a_finite_cell():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    a = np.array([[0,0,0],[2,0,0],[0,5e-7,0],[0,0,1]],dtype=float)
    ta = np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])
    b,tb = _tetra_at((.5,1e-7,0))
    v,t = np.vstack((a,b)),np.vstack((ta,tb+4))
    out_v,out_t,labels,_ = split_geometric_tjunctions(v,t,np.arange(len(t)))
    _assert_positive_orientation(v,t,out_v,out_t,labels)


def test_rejected_trial_copies_do_not_leave_new_loose_vertices():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    a,ta = _touching_boxes()
    b = np.array([[0,0,0],[2,0,0],[0,5e-7,0],[0,0,1]],dtype=float)+[10,0,0]
    tb = np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])
    c,tc = _tetra_at((10.5,1e-7,0))
    v,t = np.vstack((a,b,c)),np.vstack((ta,tb+16,tc+20))
    out_v,out_t,labels,_ = split_geometric_tjunctions(v,t,np.arange(len(t)))
    assert set(range(len(v),len(out_v))).issubset(set(out_t.ravel()))
    np.testing.assert_array_equal(out_v[:len(v)],v)


def test_near_contact_is_projected_without_bending_receiving_surfaces():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    v,t = _touching_boxes()
    v[8:,1] -= 5e-7
    out_v,out_t,labels,stats = split_geometric_tjunctions(v,t,np.arange(len(t)))
    assert stats['geometric_edge_splits'] > 0
    _assert_preserved(v,t,out_v,out_t,labels)
    assert np.any(np.all(out_v[len(v):] == [.5,0,0],axis=1))


def test_sliver_opposite_corner_projects_to_edge_without_losing_finite_area():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    v = np.array([[0,0,0],[2,0,0],[1,5e-7,0],[0,0,1]],dtype=float)
    t = np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])
    before_contacts = vze.count_tjunctions(v.tolist(),_faces(t))
    out_v,out_t,labels,stats = split_geometric_tjunctions(v,t,np.arange(len(t)))
    assert stats['geometric_edge_splits'] > 0
    assert vze.count_tjunctions(out_v.tolist(),_faces(out_t)) < before_contacts
    _assert_preserved(v,t,out_v,out_t,labels)


def test_near_endpoint_projection_does_not_create_sub_tolerance_edge():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    v = np.array([[0,0,0],[2,0,0],[0,1,0],
                  [5e-7,9e-7,0],[-1,-1,-1],[-2,-1,-1]],dtype=float)
    t = np.array([[0,1,2],[3,4,5]])
    out_v,out_t,labels,stats = split_geometric_tjunctions(v,t,np.arange(len(t)))
    assert stats['geometric_edge_splits'] == 0
    np.testing.assert_array_equal(out_v,v)
    np.testing.assert_array_equal(out_t,t)


def test_neighboring_contact_projections_do_not_create_sub_tolerance_chain():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions
    v = np.array([[0,0,0],[2,0,0],[0,1,0],
                  [1,5e-7,0],[1+5e-7,-5e-7,0],[1,-1,-1]],dtype=float)
    t = np.array([[0,1,2],[3,4,5]])
    out_v,out_t,labels,stats = split_geometric_tjunctions(v,t,np.arange(len(t)))
    projected = out_v[len(v):]
    on_receiving_edge = projected[(projected[:,1] == 0) & (projected[:,2] == 0)]
    assert len(on_receiving_edge) == 1
    np.testing.assert_array_equal(out_v[:len(v)],v)
    _assert_positive_orientation(v,t,out_v,out_t,labels)


@pytest.mark.parametrize("contact_alias_offset", [None, 1e-7])
def test_projected_contacts_do_not_cascade_across_thin_triangle_fan_edges(contact_alias_offset):
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions

    v = np.array([
        [11.609294468987509, 5.565576676922157, -1.125],
        [11.604166674154254, 5.5625000000222045, -1.125],
        [11.81250000745058, 5.6874980000000015, -1.125],
        [11.779294468987509, 5.795576676922157, -.555],
    ])
    t = np.array([[0,2,1], [0,1,3], [1,2,3], [2,0,3]])
    contacts = [
        [11.624999174139468, 5.574999500013333, -1.125],
        [11.62500000745058, 5.575000833288891, -1.125],
        [11.708333340783915, 5.625, -1.125],
        [11.708336673903927, 5.625001999872008, -1.125],
        [11.718748007514577, 5.6312488000383984, -1.125],
        [11.71875000745058, 5.63125, -1.125],
    ]
    if contact_alias_offset is not None:
        contacts += [[x+contact_alias_offset,y,z] for x,y,z in contacts]
    vertices, triangles = [v], [t]
    for i, point in enumerate(contacts, start=1):
        vv, tt = _tetra_at(point)
        vertices.append(vv)
        triangles.append(tt + 4*i)
    v, t = np.vstack(vertices), np.vstack(triangles)
    out_v, out_t, labels, stats = split_geometric_tjunctions(v,t,np.arange(len(t)))

    np.testing.assert_array_equal(out_v[:len(v)], v)
    counts = Counter(tuple(sorted((int(a),int(b)))) for tri in out_t
                     for a,b in zip(tri,np.roll(tri,-1)))
    assert set(counts.values()) == {2}
    _assert_positive_orientation(v,t,out_v,out_t,labels)
    before = np.cross(v[t[:,1]]-v[t[:,0]], v[t[:,2]]-v[t[:,0]])
    after = np.cross(out_v[out_t[:,1]]-out_v[out_t[:,0]],
                     out_v[out_t[:,2]]-out_v[out_t[:,0]])
    for i in range(len(t)):
        np.testing.assert_allclose(after[labels == i].sum(axis=0), before[i], atol=1e-12)
        np.testing.assert_allclose(np.linalg.norm(after[labels == i],axis=1).sum(),
                                   np.linalg.norm(before[i]), rtol=1e-12, atol=1e-14)
    assert stats['geometric_split_passes'] < 32


@pytest.mark.parametrize("slat_count", [8, 32])
def test_louver_contacts_are_split_once_with_linear_triangle_growth(slat_count):
    from time import perf_counter
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions

    vertices, triangles = [], []
    for i in range(slat_count):
        base = np.array([0., 0., float(i)])
        v = base + np.array([[0,0,0],[2,0,0],[.1,2e-6,0],[0,0,.1]])
        t = np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])
        pieces = [(v,t)] + [_tetra_at(base+[x,y,0]) for x,y in
                           ((.25,1e-7),(.5,5e-7),(1.,8e-7),(1.5,2e-7))]
        for vv,tt in pieces:
            triangles.append(tt + sum(len(p) for p in vertices))
            vertices.append(vv)
    v,t = np.vstack(vertices),np.vstack(triangles)
    started = perf_counter()
    out_v,out_t,labels,stats = split_geometric_tjunctions(v,t,np.arange(len(t)),max_passes=1)
    assert perf_counter()-started < 10
    assert stats['geometric_split_passes'] == 1
    assert stats['geometric_edge_splits'] > 0
    assert len(out_t) == len(t) + 2*stats['geometric_edge_splits']
    assert len(out_t) < 8*len(t)
    np.testing.assert_array_equal(out_v[:len(v)],v)
    counts = Counter(tuple(sorted((int(a),int(b)))) for tri in out_t
                     for a,b in zip(tri,np.roll(tri,-1)))
    assert set(counts.values()) == {2}
    _assert_positive_orientation(v,t,out_v,out_t,labels)
    before = np.cross(v[t[:,1]]-v[t[:,0]],v[t[:,2]]-v[t[:,0]])
    after = np.cross(out_v[out_t[:,1]]-out_v[out_t[:,0]],out_v[out_t[:,2]]-out_v[out_t[:,0]])
    for i in range(len(t)):
        np.testing.assert_allclose(after[labels==i].sum(axis=0),before[i],atol=1e-12)
        np.testing.assert_allclose(np.linalg.norm(after[labels==i],axis=1).sum(),
                                   np.linalg.norm(before[i]),rtol=1e-12,atol=1e-14)


def test_opposite_indexed_triangles_do_not_share_a_new_fan_diagonal():
    from tools.v3_engine.solid_rebuilder.conformal_split_v3 import split_geometric_tjunctions

    sheet = np.array([[0.,0.,0.],[2.,0.,0.],[0.,2.,0.]])
    tetra, tetra_tris = _tetra_at((1.,0.,0.))
    vertices = np.vstack((sheet,tetra))
    triangles = np.vstack(([[0,1,2],[0,2,1]],tetra_tris+3))
    out, faces, labels, stats = split_geometric_tjunctions(
        vertices,triangles,np.arange(len(triangles)))

    counts = Counter(tuple(sorted((int(a),int(b)))) for tri in faces
                     for a,b in zip(tri,np.roll(tri,-1)))
    assert set(counts.values()) == {2}
    np.testing.assert_array_equal(out[:len(vertices)],vertices)
    _assert_positive_orientation(vertices,triangles,out,faces,labels)
    before = np.cross(vertices[triangles[:,1]]-vertices[triangles[:,0]],
                      vertices[triangles[:,2]]-vertices[triangles[:,0]])
    after = np.cross(out[faces[:,1]]-out[faces[:,0]],out[faces[:,2]]-out[faces[:,0]])
    for i in range(len(triangles)):
        np.testing.assert_allclose(after[labels==i].sum(axis=0),before[i],atol=1e-12)
    assert stats['geometric_protected_contacts'] > 0
