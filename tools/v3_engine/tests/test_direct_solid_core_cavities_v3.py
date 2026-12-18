import numpy as np

from tools.v3_engine.solid_rebuilder import direct_solid_core_v3 as dsc


def test_back_visible_sheet_keeps_core_within_three_millimeters():
    payload = {
        "materials": ["sheet"],
        "verts": [[0., 0., 1.], [1., 0., 1.], [1., 1., 1.], [0., 1., 1.],
                  [3., 0., 0.], [4., 0., 0.], [4., 1., 0.], [3., 1., 0.]],
        "faces": [{"v": [0, 1, 2], "m": 0}, {"v": [0, 2, 3], "m": 0},
                  {"v": [4, 5, 6], "m": 0}, {"v": [4, 6, 7], "m": 0}],
    }
    result = dsc.rebuild_direct_solid_core(payload, payload)
    vertices = np.asarray(result["payload"]["verts"])
    upper_sheet = vertices[vertices[:, 0] < 2.]
    assert upper_sheet[:, 2].min() >= 1. - .003 - 1e-10
    assert upper_sheet[:, 2].max() == 1.


def test_low_ceiling_probes_use_the_same_units_as_the_ray_caster(monkeypatch):
    payload = {
        "materials": ["room"],
        "verts": [[0., 0., 0.], [2., 0., 0.], [2., 2., 0.], [0., 2., 0.],
                  [0., 0., .5], [2., 0., .5], [2., 2., .5], [0., 2., .5]],
        "faces": [{"v": [0, 1, 2], "m": 0}, {"v": [0, 2, 3], "m": 0},
                  {"v": [4, 6, 5], "m": 0}, {"v": [4, 7, 6], "m": 0}],
    }
    observed = []
    build_probes = dsc._build_walkable_probes

    def record_probes(*args, **kwargs):
        probes = build_probes(*args, **kwargs)
        observed.append(probes)
        return probes

    monkeypatch.setattr(dsc, "_build_walkable_probes", record_probes)
    dsc.rebuild_direct_solid_core(payload, payload)
    assert len(observed) == 1
    assert len(observed[0]) == 0


def test_depth_tiering_keeps_opposing_thin_wall_prisms_overlapping(monkeypatch):
    payload = {
        "materials": ["wall"],
        "verts": [[0., 0., 0.], [10., 0., 0.], [10., 10., 0.], [0., 10., 0.],
                  [0., 0., .0625], [10., 0., .0625], [10., 10., .0625], [0., 10., .0625]],
        "faces": [{"v": [0, 2, 1], "m": 0}, {"v": [0, 3, 2], "m": 0},
                  {"v": [4, 5, 6], "m": 0}, {"v": [4, 6, 7], "m": 0}],
    }
    monkeypatch.setattr(dsc, "compute_side_exposure",
                        lambda _v, t, *_a, **_k: (np.ones(len(t)), np.zeros(len(t))))
    result = dsc.rebuild_direct_solid_core(payload, payload)
    assert result["stats"]["pos_shells"] == 1
    vertices = np.asarray(result["payload"]["verts"])
    np.testing.assert_allclose(vertices.min(axis=0), [0., 0., 0.], atol=1e-12)
    np.testing.assert_allclose(vertices.max(axis=0), [10., 10., .0625], atol=1e-12)


def test_depth_tiering_keeps_existing_cap_driven_nonoverlap(monkeypatch):
    payload = {
        "materials": ["wall"],
        "verts": [[0., 0., 0.], [10., 0., 0.], [10., 10., 0.], [0., 10., 0.],
                  [0., 0., .2], [10., 0., .2], [10., 10., .2], [0., 10., .2]],
        "faces": [{"v": [0, 2, 1], "m": 0}, {"v": [0, 3, 2], "m": 0},
                  {"v": [4, 5, 6], "m": 0}, {"v": [4, 6, 7], "m": 0}],
    }
    monkeypatch.setattr(dsc, "compute_side_exposure",
                        lambda _v, t, *_a, **_k: (np.ones(len(t)), np.zeros(len(t))))
    result = dsc.rebuild_direct_solid_core(payload, payload, max_core_depth_m=.04)
    heights = np.unique(np.round(np.asarray(result["payload"]["verts"])[:, 2], 12))
    np.testing.assert_allclose([heights[heights < .1].max(), heights[heights > .1].min()],
                               [.025, .175], atol=1e-12)
