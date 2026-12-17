from fractions import Fraction

import numpy as np

from tools.v3_engine.solid_rebuilder import planar_surface_v3 as planar


def _square_cell():
    xy = ([(x,0.) for x in np.arange(0.,4.,.25)]
          + [(4.,y) for y in np.arange(0.,4.,.25)]
          + [(x,4.) for x in np.arange(4.,0.,-.25)]
          + [(0.,y) for y in np.arange(4.,0.,-.25)])
    points = np.array([[x,y,0.] for x,y in xy]+[[10.,0.,0.],[0.,10.,0.]])
    ring = [(i,tuple(Fraction(float(x)) for x in p)) for i,p in enumerate(xy)]
    patch = {'cells':[{'tri':[0,64,65],
                      'polygon':[(Fraction(0),Fraction(0)),(Fraction(10),Fraction(0)),(Fraction(0),Fraction(10))],
                      'points':dict(ring),'rings':[(ring,7)]}]}
    return points,ring,patch


def test_exact_cell_quality_avoids_refinement_face_bloat():
    points,ring,patch = _square_cell()
    pool = planar._VertexPool(points)
    triangles,labels = planar._triangulate_cells(patch,pool)
    assert len(triangles) == 62
    assert labels == [7]*62
    coords = dict(ring)
    assert sum(planar._exact_area([coords[vi] for vi in tri]) for tri in triangles) == 32
    expected_boundary = {tuple(sorted((a[0],b[0]))) for a,b in zip(ring,ring[1:]+ring[:1])}
    counts = planar._edge_counts(triangles)
    assert {edge for edge,count in counts.items() if count==1} == expected_boundary
    assert set(counts.values()) == {1,2}
    np.testing.assert_array_equal(pool.points,points)
    refined,_ = planar._refine_long_slivers(pool,triangles,labels)
    assert len(refined) == 62


def test_float_collision_uses_exact_ear_fallback():
    ring = [(0,(Fraction(0),Fraction(0))), (1,(Fraction(1),Fraction(0))),
            (2,(Fraction(1)+Fraction(1,2**60),Fraction(0))),
            (3,(Fraction(1),Fraction(1))), (4,(Fraction(0),Fraction(1)))]
    pool = planar._VertexPool([[float(x),float(y),0.] for _,(x,y) in ring])
    assert planar._constrained_cell_triangles(ring,pool) is None


def test_finite_nonplanar_ring_uses_original_triangulation():
    ring = [(0,(Fraction(0),Fraction(0))), (1,(Fraction(1),Fraction(0))),
            (2,(Fraction(1),Fraction(1))), (3,(Fraction(0),Fraction(1)))]
    pool = planar._VertexPool([[0.,0.,0.],[1.,0.,0.],[1.,1.,1e-14],[0.,1.,0.]])
    assert planar._constrained_cell_triangles(ring,pool) is None


def test_constrained_cell_preserves_negative_winding():
    points,ring,_ = _square_cell()
    triangles = planar._constrained_cell_triangles(ring[::-1],planar._VertexPool(points))
    coords = dict(ring)
    assert len(triangles) == 62
    assert all(planar._exact_area([coords[vi] for vi in tri])<0 for tri in triangles)


def test_actual_coordinate_collision_cannot_create_degenerate_triangles():
    points,ring,_ = _square_cell()
    points[1] = points[0]
    assert planar._constrained_cell_triangles(ring,planar._VertexPool(points)) is None
