"""Unit tests for tools/package_real_v2_for_studio.py (Real-Model v2 -> Interior Studio GLB)."""

from __future__ import annotations

from pathlib import Path
import sys

import numpy as np
import trimesh
from trimesh.visual.material import PBRMaterial
from trimesh.visual.texture import TextureVisuals

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.package_real_v2_for_studio import package_real_v2_floor, slice_triangles_by_y


def test_slice_triangles_by_y_preserves_area_and_interpolated_uvs() -> None:
    # Vertical quad [0..2] x [0..4] split at y=1.25
    verts = np.array(
        [
            [0.0, 0.0, 0.0],
            [2.0, 0.0, 0.0],
            [2.0, 4.0, 0.0],
            [0.0, 4.0, 0.0],
        ],
        dtype=np.float64,
    )
    faces = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
    uvs = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float64)

    (bv, bf, bu), (av, af, au) = slice_triangles_by_y(verts, faces, uvs, 1.25)

    assert len(bf) >= 2 and len(af) >= 2
    assert bu is not None and au is not None
    assert np.isclose(bv[:, 1].max(), 1.25, atol=1e-5)
    assert np.isclose(av[:, 1].min(), 1.25, atol=1e-5)

    # At y = 1.25 out of 4.0, interpolated V must be 1.25 / 4.0 = 0.3125
    cut_b = np.isclose(bv[:, 1], 1.25, atol=1e-5)
    cut_a = np.isclose(av[:, 1], 1.25, atol=1e-5)
    assert np.allclose(bu[cut_b, 1], 0.3125, atol=1e-4)
    assert np.allclose(au[cut_a, 1], 0.3125, atol=1e-4)

    # Total area preserved exactly (2.0 * 4.0 = 8.0)
    bm = trimesh.Trimesh(vertices=bv, faces=bf, process=False)
    am = trimesh.Trimesh(vertices=av, faces=af, process=False)
    assert np.isclose(bm.area + am.area, 8.0, atol=1e-5)


def test_package_real_v2_floor_synthetic_room_creates_semantic_tiers_and_caps(tmp_path: Path) -> None:
    # Build a synthetic room: 10m x 8m slab at y=56.2, perimeter walls + 1 interior partition to y=59.95, ceiling at y=59.95
    mat_wall = PBRMaterial(name="mat_wall_real", baseColorFactor=[0.85, 0.85, 0.82, 1.0], doubleSided=True)
    mat_floor = PBRMaterial(name="mat_floor_real", baseColorFactor=[0.70, 0.72, 0.70, 1.0], doubleSided=True)

    slab = trimesh.creation.box(extents=[10.0, 0.4, 8.0])
    slab.apply_translation([0.0, 56.0, 0.0])
    slab.visual = TextureVisuals(uv=np.zeros((len(slab.vertices), 2)), material=mat_floor)

    wall_w = trimesh.creation.box(extents=[0.2, 3.75, 8.0])
    wall_w.apply_translation([-4.9, 58.075, 0.0])
    wall_e = trimesh.creation.box(extents=[0.2, 3.75, 8.0])
    wall_e.apply_translation([4.9, 58.075, 0.0])
    wall_n = trimesh.creation.box(extents=[10.0, 3.75, 0.2])
    wall_n.apply_translation([0.0, 58.075, 3.9])
    wall_s = trimesh.creation.box(extents=[10.0, 3.75, 0.2])
    wall_s.apply_translation([0.0, 58.075, -3.9])
    wall_in = trimesh.creation.box(extents=[0.2, 3.75, 6.0])
    wall_in.apply_translation([0.0, 58.075, 0.0])
    ceil = trimesh.creation.box(extents=[10.0, 0.15, 8.0])
    ceil.apply_translation([0.0, 59.925, 0.0])

    walls = trimesh.util.concatenate([wall_w, wall_e, wall_n, wall_s, wall_in, ceil])
    walls.visual = TextureVisuals(uv=np.zeros((len(walls.vertices), 2)), material=mat_wall)

    sc = trimesh.Scene()
    sc.add_geometry(slab, node_name="real_floor_mesh", geom_name="real_floor_mesh")
    sc.add_geometry(walls, node_name="real_walls_mesh", geom_name="real_walls_mesh")

    in_glb = tmp_path / "SYNTH_Floor_4F.glb"
    out_glb = tmp_path / "SYNTH_Floor_4F.real_v2.studio.glb"
    sc.export(in_glb, file_type="glb")

    mf = package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building="SYNTH",
        floor="Floor_4F",
        floor_y=56.2,
        lintel_y=58.68,
        ceil_y=59.95,
    )

    assert mf["qa_passed"] is True
    assert mf["max_bbox_delta_m"] <= 0.02
    assert mf["overhead_top_area_m2"] <= 65.0
    assert mf["preserved_materials_count"] == 2
    assert mf["group_triangles"].get("Floor_Slab", 0) > 0
    assert mf["group_triangles"].get("Wall_Ext_W_01", 0) > 0
    assert mf["group_triangles"].get("Wall_Interior_01", 0) > 0
    assert mf["cutcap_triangles"].get("CutCap_Interior", 0) > 0


def test_solid_cutcap_fills_1m_hollow_wall_and_column_without_bridging_doorway(tmp_path: Path) -> None:
    # Hollow 0.8m thick perimeter/interior wall shell (only 4 vertical outer skins, open at y=cut_y)
    # with a 1.0m doorway + hollow 1.0m x 1.0m square column shell inside the room.
    mat_wall = PBRMaterial(name="mat_wall_real", baseColorFactor=[0.85, 0.85, 0.82, 1.0], doubleSided=True)
    mat_floor = PBRMaterial(name="mat_floor_real", baseColorFactor=[0.70, 0.72, 0.70, 1.0], doubleSided=True)

    slab = trimesh.creation.box(extents=[14.0, 0.2, 12.0])
    slab.apply_translation([0.0, -0.1, 0.0])
    slab.visual = TextureVisuals(uv=np.zeros((len(slab.vertices), 2)), material=mat_floor)

    def _open_box_sides(cx: float, cz: float, sx: float, sz: float, h: float = 3.75) -> trimesh.Trimesh:
        b = trimesh.creation.box(extents=[sx, h, sz])
        b.apply_translation([cx, h * 0.5, cz])
        keep = np.abs(b.face_normals[:, 1]) < 0.5  # hollow shell (no top/bottom caps!)
        return trimesh.Trimesh(vertices=b.vertices, faces=b.faces[keep], process=False)

    # Interior 0.8m thick wall split by a 1.0m doorway z in [-0.5, +0.5], plus 1.0m x 1.0m hollow column
    w_s = _open_box_sides(0.0, -3.0, 0.8, 5.0)   # z=[-5.5, -0.5]
    w_n = _open_box_sides(0.0, +3.0, 0.8, 5.0)   # z=[+0.5, +5.5]
    col = _open_box_sides(3.5, 0.0, 1.0, 1.0)    # 1.0m x 1.0m hollow square column
    walls = trimesh.util.concatenate([w_s, w_n, col])
    walls.visual = TextureVisuals(uv=np.zeros((len(walls.vertices), 2)), material=mat_wall)

    sc = trimesh.Scene()
    sc.add_geometry(slab, node_name="floor", geom_name="floor")
    sc.add_geometry(walls, node_name="walls", geom_name="walls")

    in_glb = tmp_path / "HOLLOW_4F.glb"
    out_glb = tmp_path / "HOLLOW_4F.real_v2.studio.glb"
    sc.export(in_glb, file_type="glb")

    mf = package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building="HOLLOW",
        floor="Floor_4F",
        floor_y=0.0,
        lintel_y=2.5,
        ceil_y=3.75,
    )
    assert mf["qa_passed"] is True
    out_sc = trimesh.load(out_glb, force="scene")
    caps = [g for k, g in out_sc.geometry.items() if k.startswith("CutCap_")]
    assert caps
    cap_u = trimesh.util.concatenate(caps)
    # Expected solid XZ area: two 0.8x5.0 walls (8.0 m^2) + 1.0x1.0 column (1.0 m^2) = 9.0 m^2
    assert float(cap_u.area) >= 0.95 * 9.0
    # 1.0m doorway center (x=0, z=0) must remain 100% open (no cap triangle near x in [-0.3,0.3], z in [-0.3,0.3])
    cc = cap_u.vertices[cap_u.faces].mean(axis=1)
    in_door = (np.abs(cc[:, 0]) < 0.30) & (np.abs(cc[:, 2]) < 0.30)
    assert not np.any(in_door)


def test_slanted_exterior_wall_stays_unified_without_stair_contamination(tmp_path: Path) -> None:
    mat_wall = PBRMaterial(name="mat_wall_real", baseColorFactor=[0.85, 0.85, 0.82, 1.0], doubleSided=True)
    mat_floor = PBRMaterial(name="mat_floor_real", baseColorFactor=[0.70, 0.72, 0.70, 1.0], doubleSided=True)

    # Diagonal-right pentagon floor with a 45-degree slanted exterior wall from (10,-5) to (2,-5) -> wait:
    # Make main slab [0..10] x [-5..5] plus slanted east wing to (14, 0):
    from shapely.geometry import Polygon as SPoly
    fp = SPoly([(0.0, -5.0), (10.0, -5.0), (14.0, 0.0), (10.0, 5.0), (0.0, 5.0)])
    fv2d, ff2d = trimesh.creation.triangulate_polygon(fp, engine="earcut")
    slab = trimesh.Trimesh(
        vertices=np.column_stack([fv2d[:, 0], np.zeros(len(fv2d)), fv2d[:, 1]]),
        faces=ff2d,
        process=False,
    )
    slab.visual = TextureVisuals(uv=np.zeros((len(slab.vertices), 2)), material=mat_floor)

    # Slanted exterior wall along (10,-5)->(14,0)->(10,5), including a slanted window sill
    pts_ext = [(10.0, -5.0), (14.0, 0.0), (10.0, 5.0)]
    wall_meshes = []
    for (x0, z0), (x1, z1) in zip(pts_ext[:-1], pts_ext[1:]):
        wv = np.array([
            [x0, 0.0, z0], [x1, 0.0, z1], [x1, 3.75, z1], [x0, 3.75, z0],
        ], dtype=np.float64)
        wf = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
        wall_meshes.append(trimesh.Trimesh(vertices=wv, faces=wf, process=False))
    # Also an interior sloped diagonal strut far inside (x=5..6)
    sloped_ext = trimesh.Trimesh(
        vertices=np.array([[10.0, 0.5, -5.0], [14.0, 0.5, 0.0], [12.0, 2.0, -2.5]]),
        faces=np.array([[0, 1, 2]]),
        process=False,
    )
    walls = trimesh.util.concatenate(wall_meshes + [sloped_ext])
    walls.visual = TextureVisuals(uv=np.zeros((len(walls.vertices), 2)), material=mat_wall)

    sc = trimesh.Scene()
    sc.add_geometry(slab, node_name="floor", geom_name="floor")
    sc.add_geometry(walls, node_name="walls", geom_name="walls")

    in_glb = tmp_path / "SLANT_4F.glb"
    out_glb = tmp_path / "SLANT_4F.real_v2.studio.glb"
    sc.export(in_glb, file_type="glb")

    mf = package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building="SLANT",
        floor="Floor_4F",
        floor_y=0.0,
        lintel_y=2.5,
        ceil_y=3.75,
    )
    assert mf["group_triangles"].get("Stairs_Upper_01", 0) == 0
    assert mf["group_triangles"].get("Wall_Interior_01", 0) == 0
    assert mf["group_triangles"].get("Wall_Ext_E_01", 0) > 0


def test_2m_capped_solid_pier_gets_filled_while_room_stays_open(tmp_path: Path) -> None:
    mat_wall = PBRMaterial(name="mat_wall_pier", baseColorFactor=[0.85, 0.85, 0.82, 1.0], doubleSided=True)
    mat_floor = PBRMaterial(name="mat_floor_pier", baseColorFactor=[0.70, 0.72, 0.70, 1.0], doubleSided=True)

    # Walkable floor ONLY around the outside & inside the 3x3 room (leaving [1..3]x[1..3] pier core without walkable floor)
    from shapely.geometry import Polygon as SPoly

    pier_box = trimesh.creation.box(extents=[2.0, 3.75, 2.0])
    pier_box.apply_translation([2.0, 1.875, 2.0])  # [1..3] x [0..3.75] x [1..3], capped at y=3.75
    pier_box.visual = TextureVisuals(uv=np.zeros((len(pier_box.vertices), 2)), material=mat_wall)

    # 3m x 3m closed-loop room walls around [5..8] x [0..3] with an open walkable floor at y=0
    room_walls = []
    for cx, cz, sx, sz in [
        (6.5, 0.05, 3.0, 0.10),
        (6.5, 2.95, 3.0, 0.10),
        (5.05, 1.5, 0.10, 3.0),
        (7.95, 1.5, 0.10, 3.0),
    ]:
        wb = trimesh.creation.box(extents=[sx, 3.75, sz])
        wb.apply_translation([cx, 1.875, cz])
        room_walls.append(wb)
    all_walls = trimesh.util.concatenate([pier_box, *room_walls])
    all_walls.visual = TextureVisuals(uv=np.zeros((len(all_walls.vertices), 2)), material=mat_wall)

    fp = SPoly([(0.0, -1.0), (9.0, -1.0), (9.0, 4.0), (0.0, 4.0)], holes=[[(1.05, 1.05), (2.95, 1.05), (2.95, 2.95), (1.05, 2.95)]])
    fv2d, ff2d = trimesh.creation.triangulate_polygon(fp, engine="earcut")
    slab = trimesh.Trimesh(
        vertices=np.column_stack([fv2d[:, 0], np.zeros(len(fv2d)), fv2d[:, 1]]),
        faces=ff2d[:, ::-1],
        process=False,
    )
    slab.visual = TextureVisuals(uv=np.zeros((len(slab.vertices), 2)), material=mat_floor)

    sc = trimesh.Scene()
    sc.add_geometry(slab, node_name="floor", geom_name="floor")
    sc.add_geometry(all_walls, node_name="walls", geom_name="walls")

    in_glb = tmp_path / "PIER_4F.glb"
    out_glb = tmp_path / "PIER_4F.real_v2.studio.glb"
    sc.export(in_glb, file_type="glb")

    mf = package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building="PIER",
        floor="Floor_4F",
        floor_y=0.0,
        lintel_y=2.5,
        ceil_y=3.75,
    )
    assert mf["qa_passed"] is True

    reloaded = trimesh.load(out_glb, force="scene")
    caps = [g for k, g in reloaded.geometry.items() if k.startswith("CutCap_") and "__Lower__" not in k]
    cap_u = trimesh.util.concatenate(caps)
    cap_polys = [
        SPoly([(float(cap_u.vertices[v, 0]), float(cap_u.vertices[v, 2])) for v in f]).buffer(0)
        for f in cap_u.faces
    ]
    from shapely.ops import unary_union
    cap_2d = unary_union(cap_polys).buffer(0)
    pier_2d = SPoly([(1.0, 1.0), (3.0, 1.0), (3.0, 3.0), (1.0, 3.0)])
    room_core = SPoly([(5.5, 0.5), (7.5, 0.5), (7.5, 2.5), (5.5, 2.5)])
    assert cap_2d.intersection(pier_2d).area / pier_2d.area >= 0.90
    assert cap_2d.intersection(room_core).area / room_core.area == 0.0

    # Full mode: 2m x 2m pier top cap (y ~= 3.75) stays on Wall_*__Upper__* (not stripped by wide_ceil_core or OverheadBeams)
    upper_caps = []
    for k, g in reloaded.geometry.items():
        if "__Upper__" not in k or k.startswith("OverheadBeams_"):
            continue
        up = (g.face_normals[:, 1] > 0.70) & (g.vertices[g.faces].mean(axis=1)[:, 1] >= 3.70)
        for f in g.faces[up]:
            upper_caps.append(SPoly([(float(g.vertices[v, 0]), float(g.vertices[v, 2])) for v in f]).buffer(0))
    assert upper_caps, "Expected Wall_*__Upper__ top cap over 2m x 2m pier in Full mode"
    upper_cap_2d = unary_union(upper_caps).buffer(0)
    assert upper_cap_2d.intersection(pier_2d).area / pier_2d.area >= 0.90

    # Floor mode: Wall_*__Plinth__cut_cap covers >= 90% of pier at y ~= plinth_y + 0.002 and 0% of room core
    pl_caps = [g for k, g in reloaded.geometry.items() if k.endswith("__Plinth__cut_cap")]
    assert len(pl_caps) >= 1
    pl_u = trimesh.util.concatenate(pl_caps)
    assert np.allclose(pl_u.vertices[:, 1], 0.062, atol=0.01)
    pl_polys = [
        SPoly([(float(pl_u.vertices[v, 0]), float(pl_u.vertices[v, 2])) for v in f]).buffer(0)
        for f in pl_u.faces
    ]
    pl_2d = unary_union(pl_polys).buffer(0)
    assert pl_2d.intersection(pier_2d).area / pier_2d.area >= 0.90
    assert pl_2d.intersection(room_core).area / room_core.area == 0.0


def test_coplanar_slanted_wall_and_t_junction_never_split_channels(tmp_path: Path) -> None:
    mat_wall = PBRMaterial(name="mat_wall_tj", baseColorFactor=[0.85, 0.85, 0.82, 1.0], doubleSided=True)
    mat_floor = PBRMaterial(name="mat_floor_tj", baseColorFactor=[0.70, 0.72, 0.70, 1.0], doubleSided=True)
    from shapely.geometry import Polygon as SPoly

    # Slab [0..14] x [-5..5] with slanted east wing to (14,0)
    fp = SPoly([(0.0, -5.0), (10.0, -5.0), (14.0, 0.0), (10.0, 5.0), (0.0, 5.0)])
    fv2d, ff2d = trimesh.creation.triangulate_polygon(fp, engine="earcut")
    slab = trimesh.Trimesh(
        vertices=np.column_stack([fv2d[:, 0], np.zeros(len(fv2d)), fv2d[:, 1]]),
        faces=ff2d[:, ::-1],
        process=False,
    )
    slab.visual = TextureVisuals(uv=np.zeros((len(slab.vertices), 2)), material=mat_floor)

    # 10m-span slanted exterior wall along (10,-5)->(14,0)->(10,5) PLUS perpendicular 8m interior T-junction wall from x=4 to x=14 at z=0
    ext_seg = trimesh.Trimesh(
        vertices=np.array([[10.0, 0.0, -5.0], [14.0, 0.0, 0.0], [14.0, 3.75, 0.0], [10.0, 3.75, -5.0]], dtype=np.float64),
        faces=np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64),
        process=False,
    )
    ext_seg2 = trimesh.Trimesh(
        vertices=np.array([[14.0, 0.0, 0.0], [10.0, 0.0, 5.0], [10.0, 3.75, 5.0], [14.0, 3.75, 0.0]], dtype=np.float64),
        faces=np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64),
        process=False,
    )
    t_junc = trimesh.Trimesh(
        vertices=np.array([[4.0, 0.0, 0.0], [14.0, 0.0, 0.0], [14.0, 3.75, 0.0], [4.0, 3.75, 0.0]], dtype=np.float64),
        faces=np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64),
        process=False,
    )
    walls = trimesh.util.concatenate([ext_seg, ext_seg2, t_junc])
    walls.visual = TextureVisuals(uv=np.zeros((len(walls.vertices), 2)), material=mat_wall)

    sc = trimesh.Scene()
    sc.add_geometry(slab, node_name="floor", geom_name="floor")
    sc.add_geometry(walls, node_name="walls", geom_name="walls")

    in_glb = tmp_path / "TJ_4F.glb"
    out_glb = tmp_path / "TJ_4F.real_v2.studio.glb"
    sc.export(in_glb, file_type="glb")

    package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building="TJ",
        floor="Floor_4F",
        floor_y=0.0,
        lintel_y=2.5,
        ceil_y=3.75,
    )

    reloaded = trimesh.load(out_glb, force="scene")
    upper_ext_e = [g for k, g in reloaded.geometry.items() if k.startswith("Wall_Ext_E_01__Upper__")]
    upper_ext_other = [
        g for k, g in reloaded.geometry.items()
        if any(k.startswith(p) for p in ("Wall_Ext_W_01__Upper__", "Wall_Ext_N_01__Upper__", "Wall_Ext_S_01__Upper__"))
    ]
    upper_int = [g for k, g in reloaded.geometry.items() if k.startswith("Wall_Interior_01__Upper__")]

    assert sum(len(g.faces) for g in upper_ext_e) >= 4
    assert sum(len(g.faces) for g in upper_ext_other) == 0
    assert sum(len(g.faces) for g in upper_int) >= 2
    # Every Interior Upper triangle must lie strictly on z ~= 0 (the T-junction wall), never on the slanted exterior wall
    int_u = trimesh.util.concatenate(upper_int)
    assert np.all(np.abs(int_u.vertices[int_u.faces, 2]) < 1e-4)


def test_walkable_corridor_never_gets_filled_by_plinth_or_lower_cutcap(tmp_path: Path) -> None:
    from shapely.geometry import Polygon as SPoly
    from shapely.ops import unary_union

    mat_wall = PBRMaterial(name="mat_wall_corr", baseColorFactor=[0.85, 0.85, 0.82, 1.0], doubleSided=True)
    mat_floor = PBRMaterial(name="mat_floor_corr", baseColorFactor=[0.70, 0.72, 0.70, 1.0], doubleSided=True)

    # Closed walkable floor [0..10] x [0..10]
    fp = SPoly([(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)])
    fv2d, ff2d = trimesh.creation.triangulate_polygon(fp, engine="earcut")
    slab = trimesh.Trimesh(
        vertices=np.column_stack([fv2d[:, 0], np.zeros(len(fv2d)), fv2d[:, 1]]),
        faces=ff2d[:, ::-1],
        process=False,
    )
    slab.visual = TextureVisuals(uv=np.zeros((len(slab.vertices), 2)), material=mat_floor)

    # Two parallel interior walls (0.4m thick) enclosing a 1.4m-wide open walkable corridor [4.3..5.7] x [1..9]
    w1 = trimesh.creation.box(extents=[0.4, 3.75, 8.0])
    w1.apply_translation([4.1, 1.875, 5.0])
    w2 = trimesh.creation.box(extents=[0.4, 3.75, 8.0])
    w2.apply_translation([5.9, 1.875, 5.0])
    # Cross walls at ends leaving narrow pinch openings (< 0.4m -> polygonize sees a narrow 1.4m-wide corridor loop!)
    w3 = trimesh.creation.box(extents=[2.2, 3.75, 0.4])
    w3.apply_translation([5.0, 1.875, 1.0])
    w4 = trimesh.creation.box(extents=[2.2, 3.75, 0.4])
    w4.apply_translation([5.0, 1.875, 9.0])
    walls = trimesh.util.concatenate([w1, w2, w3, w4])
    walls.visual = TextureVisuals(uv=np.zeros((len(walls.vertices), 2)), material=mat_wall)

    sc = trimesh.Scene()
    sc.add_geometry(slab, node_name="floor", geom_name="floor")
    sc.add_geometry(walls, node_name="walls", geom_name="walls")

    in_glb = tmp_path / "CORR_6F.glb"
    out_glb = tmp_path / "CORR_6F.real_v2.studio.glb"
    sc.export(in_glb, file_type="glb")

    mf = package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building="CORR",
        floor="Floor_6F",
        floor_y=0.0,
        lintel_y=2.5,
        ceil_y=3.75,
    )
    assert mf["qa_passed"] is True
    assert mf["studio_qa_gates"]["S1_corridor_cutcap_leak_m2"] <= 0.05

    reloaded = trimesh.load(out_glb, force="scene")
    corridor_zone = SPoly([(4.4, 1.4), (5.6, 1.4), (5.6, 8.6), (4.4, 8.6)])
    for suffix in ("CutCap_", "__Plinth__cut_cap"):
        caps = [g for k, g in reloaded.geometry.items() if (suffix in k and "__Lower__" not in k)]
        if caps:
            cu = trimesh.util.concatenate(caps)
            cu_2d = unary_union([
                SPoly([(float(cu.vertices[v, 0]), float(cu.vertices[v, 2])) for v in f]).buffer(0)
                for f in cu.faces
            ]).buffer(0)
            assert cu_2d.intersection(corridor_zone).area < 0.05


def test_2m_thick_exterior_wall_stays_solid_in_auto_with_sealed_vertical_cut_end(tmp_path: Path) -> None:
    from shapely.geometry import Polygon as SPoly

    mat_wall = PBRMaterial(name="mat_wall_thick", baseColorFactor=[0.85, 0.85, 0.82, 1.0], doubleSided=True)
    mat_floor = PBRMaterial(name="mat_floor_thick", baseColorFactor=[0.70, 0.72, 0.70, 1.0], doubleSided=True)

    # 12m x 12m floor with 2.0m-thick exterior walls around West (x=0..2), East (x=10..12), North (z=10..12), South (z=0..2)
    fp = SPoly([(0.0, 0.0), (12.0, 0.0), (12.0, 12.0), (0.0, 12.0)])
    fv2d, ff2d = trimesh.creation.triangulate_polygon(fp, engine="earcut")
    slab = trimesh.Trimesh(
        vertices=np.column_stack([fv2d[:, 0], np.zeros(len(fv2d)), fv2d[:, 1]]),
        faces=ff2d[:, ::-1],
        process=False,
    )
    slab.visual = TextureVisuals(uv=np.zeros((len(slab.vertices), 2)), material=mat_floor)

    ext_s = trimesh.creation.box(extents=[12.0, 3.75, 2.0])
    ext_s.apply_translation([6.0, 1.875, 1.0])
    ext_n = trimesh.creation.box(extents=[12.0, 3.75, 2.0])
    ext_n.apply_translation([6.0, 1.875, 11.0])
    ext_w = trimesh.creation.box(extents=[2.0, 3.75, 8.0])
    ext_w.apply_translation([1.0, 1.875, 6.0])
    ext_e = trimesh.creation.box(extents=[2.0, 3.75, 8.0])
    ext_e.apply_translation([11.0, 1.875, 6.0])
    walls = trimesh.util.concatenate([ext_s, ext_n, ext_w, ext_e])
    walls.visual = TextureVisuals(uv=np.zeros((len(walls.vertices), 2)), material=mat_wall)

    sc = trimesh.Scene()
    sc.add_geometry(slab, node_name="floor", geom_name="floor")
    sc.add_geometry(walls, node_name="walls", geom_name="walls")

    in_glb = tmp_path / "THICK_4F.glb"
    out_glb = tmp_path / "THICK_4F.real_v2.studio.glb"
    sc.export(in_glb, file_type="glb")

    mf = package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building="THICK",
        floor="Floor_4F",
        floor_y=0.0,
        lintel_y=2.5,
        ceil_y=3.75,
    )
    assert mf["qa_passed"] is True
    assert mf["studio_qa_gates"]["S2_max_zone_overhang_m"] <= 0.08
    assert mf["studio_qa_gates"]["S3_quadrant_mismatch"] == 0

    reloaded = trimesh.load(out_glb, force="scene")
    # Inner face of 2m-thick South wall (z=2.0, y in [1.25, 3.75], x in [4..8]) must belong to Wall_Ext_S_01__Upper, NOT Wall_Interior_01!
    int_up = [g for k, g in reloaded.geometry.items() if k.startswith("Wall_Interior_01__Upper__")]
    if int_up:
        iu = trimesh.util.concatenate(int_up)
        assert not np.any((iu.vertices[iu.faces, 0].mean(axis=1) > 4.0) & (iu.vertices[iu.faces, 0].mean(axis=1) < 8.0) & (np.abs(iu.vertices[iu.faces, 2].mean(axis=1) - 2.0) < 0.2))
    # Vertical cut end-caps must exist on Wall_Ext_*__Upper__cut_cap to seal the diagonal 45-deg corner seams
    up_caps = [g for k, g in reloaded.geometry.items() if k.endswith("__Upper__cut_cap")]
    assert len(up_caps) == 4


def test_verify_watertight_manifold3d_passes_closed_box_and_flags_open_shell(tmp_path: Path) -> None:
    from tools.package_real_v2_for_studio import _verify_watertight_manifold3d

    mat = PBRMaterial(name="mat_solid_test", baseColorFactor=[0.8, 0.8, 0.8, 1.0], doubleSided=True)
    closed_box = trimesh.creation.box(extents=[2.0, 2.5, 0.4])
    closed_box.visual = TextureVisuals(uv=np.zeros((len(closed_box.vertices), 2)), material=mat)
    sc_ok = trimesh.Scene()
    sc_ok.add_geometry(closed_box, node_name="Wall_Ext_W_01__Lower__tex_a", geom_name="Wall_Ext_W_01__Lower__tex_a")
    ok_glb = tmp_path / "closed.glb"
    sc_ok.export(ok_glb, file_type="glb")
    res_ok = _verify_watertight_manifold3d(ok_glb)
    assert res_ok["manifold3d_verified"] is True
    assert res_ok["total_open_edges"] == 0
    assert res_ok["total_nonmanifold_edges"] == 0

    open_shell = closed_box.copy()
    open_shell.faces = open_shell.faces[:-2]  # remove one end face so the shell is hollow/open
    open_shell.visual = TextureVisuals(uv=np.zeros((len(open_shell.vertices), 2)), material=mat)
    sc_bad = trimesh.Scene()
    sc_bad.add_geometry(open_shell, node_name="Wall_Ext_W_01__Lower__tex_a", geom_name="Wall_Ext_W_01__Lower__tex_a")
    bad_glb = tmp_path / "open.glb"
    sc_bad.export(bad_glb, file_type="glb")
    res_bad = _verify_watertight_manifold3d(bad_glb)
    assert res_bad["manifold3d_verified"] is False
    assert res_bad["total_open_edges"] > 0


def test_measure_v2_coverage_gate_detects_missing_balcony_vs_full_cover(tmp_path: Path) -> None:
    from tools.package_real_v2_for_studio import _measure_v2_coverage

    mat = PBRMaterial(name="mat_cov_test", baseColorFactor=[0.8, 0.8, 0.8, 1.0], doubleSided=True)
    main_slab = trimesh.creation.box(extents=[10.0, 0.4, 10.0])
    main_slab.apply_translation([5.0, -0.2, 5.0])
    balcony = trimesh.creation.box(extents=[6.0, 0.25, 2.0])
    balcony.apply_translation([5.0, -0.125, -1.0])

    ref_mesh = trimesh.util.concatenate([main_slab, balcony])
    ref_mesh.visual = TextureVisuals(uv=np.zeros((len(ref_mesh.vertices), 2)), material=mat)
    ref_glb = tmp_path / "ref.glb"
    ref_sc = trimesh.Scene()
    ref_sc.add_geometry(ref_mesh, node_name="Floor_Slab", geom_name="Floor_Slab")
    ref_sc.export(ref_glb, file_type="glb")

    main_only = main_slab.copy()
    main_only.visual = TextureVisuals(uv=np.zeros((len(main_only.vertices), 2)), material=mat)
    partial_glb = tmp_path / "partial.glb"
    p_sc = trimesh.Scene()
    p_sc.add_geometry(main_only, node_name="Floor_Slab", geom_name="Floor_Slab")
    p_sc.export(partial_glb, file_type="glb")

    h_partial, _ = _measure_v2_coverage(ref_glb, partial_glb)
    assert h_partial < 92.0

    h_full, v_full = _measure_v2_coverage(ref_glb, ref_glb)
    assert h_full >= 99.5
    assert v_full >= 99.5


def test_strip_exterior_studio_clutter_removes_canopies_fins_and_trims_protrusions_watertight(tmp_path: Path) -> None:
    from tools.package_real_v2_for_studio import _strip_exterior_studio_clutter, _verify_watertight_manifold3d

    mat = PBRMaterial(name="mat_test", baseColorFactor=[0.8, 0.8, 0.8, 1.0], doubleSided=True)

    def _box(extents: list[float], center: list[float]) -> trimesh.Trimesh:
        m = trimesh.creation.box(extents=extents)
        m.apply_translation(center)
        m.visual = TextureVisuals(uv=np.zeros((len(m.vertices), 2)), material=mat)
        return m

    sc = trimesh.Scene()
    # Keep: Floor_Slab + regular solid wall
    sc.add_geometry(_box([10.0, 0.5, 10.0], [0.0, -0.25, 0.0]), node_name="Floor_Slab", geom_name="Floor_Slab")
    sc.add_geometry(_box([6.0, 1.1, 0.5], [0.0, 0.55, 5.0]), node_name="Wall_Ext_N_01__Lower__tex_a", geom_name="Wall_Ext_N_01__Lower__tex_a")
    sc.add_geometry(_box([6.0, 2.6, 0.5], [0.0, 2.4, 5.0]), node_name="Wall_Ext_N_01__Upper__tex_a", geom_name="Wall_Ext_N_01__Upper__tex_a")
    # Strip: exterior canopy + exterior facade + glass
    sc.add_geometry(_box([8.0, 0.5, 4.0], [0.0, 3.0, 7.5]), node_name="Facade_Canopy_N", geom_name="Facade_Canopy_N")
    sc.add_geometry(_box([6.0, 2.0, 0.3], [0.0, 2.0, -5.5]), node_name="Facade_Ext_S", geom_name="Facade_Ext_S")
    sc.add_geometry(_box([6.0, 1.0, 0.1], [0.0, 1.6, -5.0]), node_name="Glass_Openings", geom_name="Glass_Openings")
    # Strip: detached narrow sawtooth fin with 1.0m vertical gap between Lower and Upper
    sc.add_geometry(_box([0.25, 1.1, 1.12], [-2.0, 0.55, -5.5]), node_name="Wall_Ext_S_02__Lower__tex_a", geom_name="Wall_Ext_S_02__Lower__tex_a")
    sc.add_geometry(_box([0.25, 1.6, 1.12], [-2.0, 2.9, -5.5]), node_name="Wall_Ext_S_02__Upper", geom_name="Wall_Ext_S_02__Upper")
    # Trim: Wall_Ext_S_05 Lower protrudes 1.12m South past Upper (Z=[-5.0..-4.5])
    sc.add_geometry(_box([4.0, 1.1, 1.62], [2.0, 0.55, -5.31]), node_name="Wall_Ext_S_05__Lower__tex_a", geom_name="Wall_Ext_S_05__Lower__tex_a")
    sc.add_geometry(_box([4.0, 2.6, 0.50], [2.0, 2.40, -4.75]), node_name="Wall_Ext_S_05__Upper__tex_a", geom_name="Wall_Ext_S_05__Upper__tex_a")

    res = _strip_exterior_studio_clutter(sc)
    out_sc = res["scene"]
    assert "Facade_Canopy_N" in res["stripped_groups"]
    assert "Facade_Ext_S" in res["stripped_groups"]
    assert "Glass_Openings" in res["stripped_groups"]
    assert "Wall_Ext_S_02" in res["stripped_groups"]
    assert "Wall_Ext_S_05" in res["trimmed_groups"]
    assert "Floor_Slab" in out_sc.geometry
    assert "Wall_Ext_N_01__Lower__tex_a" in out_sc.geometry
    assert "Wall_Ext_S_05__Lower__tex_a" in out_sc.geometry
    assert float(out_sc.geometry["Wall_Ext_S_05__Lower__tex_a"].bounds[0][2]) >= -5.01

    out_glb = tmp_path / "stripped_watertight.glb"
    out_sc.export(out_glb, file_type="glb")
    wt = _verify_watertight_manifold3d(out_glb)
    assert wt["manifold3d_verified"] is True
    assert wt["total_open_edges"] == 0


def test_protected_platform_zone_preserves_auditorium_and_cuts_enclosing_walls(tmp_path: Path) -> None:
    from tools.package_real_v2_for_studio import _get_protected_platform_zone, package_real_v2_floor

    h_poly, v_poly, max_y = _get_protected_platform_zone("EDS", "Floor_9F", 80.2, 84.2)
    assert h_poly is not None and not h_poly.is_empty
    assert v_poly is not None and not v_poly.is_empty
    assert max_y >= 84.2

    # Build a synthetic EDS 9F slice: flat floor slab, enclosing concrete wall outside traced box,
    # and a 2.5m-tall stepped auditorium platform strictly inside the traced box.
    mat_floor = PBRMaterial(name="mat_floor", baseColorFactor=[0.9, 0.9, 0.85, 1.0], doubleSided=True)
    mat_wall = PBRMaterial(name="mat_wall", baseColorFactor=[0.8, 0.8, 0.8, 1.0], doubleSided=True)
    mat_encl = PBRMaterial(name="mat_encl", baseColorFactor=[0.6, 0.6, 0.6, 1.0], doubleSided=True)
    mat_tier = PBRMaterial(name="mat_tier_red", baseColorFactor=[0.7, 0.2, 0.2, 1.0], doubleSided=True)

    slab = trimesh.creation.box(extents=[30.0, 0.5, 40.0])
    slab.apply_translation([-6.0, 79.95, 586.0])
    slab.visual = TextureVisuals(uv=np.zeros((len(slab.vertices), 2)), material=mat_floor)

    # Outer 9F wall strictly outside auditorium enclosure box (X in [6.0, 7.0])
    wall = trimesh.creation.box(extents=[1.0, 4.0, 30.0])
    wall.apply_translation([6.5, 82.2, 586.0])
    wall.visual = TextureVisuals(uv=np.zeros((len(wall.vertices), 2)), material=mat_wall)

    # Auditorium-enclosing boundary wall inside Full-only zone (X in [3.15, 4.15])
    encl_wall = trimesh.creation.box(extents=[1.0, 4.0, 30.0])
    encl_wall.apply_translation([3.65, 82.2, 586.0])
    encl_wall.visual = TextureVisuals(uv=np.zeros((len(encl_wall.vertices), 2)), material=mat_encl)

    # Stepped red platform strictly inside traced box (X in [-10, -2], Z in [582, 598], Y up to 83.2m)
    tier = trimesh.creation.box(extents=[8.0, 3.0, 16.0])
    tier.apply_translation([-6.0, 81.7, 590.0])
    tier.visual = TextureVisuals(uv=np.zeros((len(tier.vertices), 2)), material=mat_tier)

    in_glb = tmp_path / "EDS_Floor_9F.glb"
    sc = trimesh.Scene()
    sc.add_geometry(slab, node_name="slab", geom_name="slab")
    sc.add_geometry(wall, node_name="wall", geom_name="wall")
    sc.add_geometry(encl_wall, node_name="encl_wall", geom_name="encl_wall")
    sc.add_geometry(tier, node_name="tier", geom_name="tier")
    sc.export(in_glb, file_type="glb")

    out_glb = tmp_path / "EDS_Floor_9F.real_v2.studio.glb"
    mf = package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building="EDS",
        floor="Floor_9F",
        floor_y=80.2,
        lintel_y=82.2,
        ceil_y=84.2,
        prefer_watertight_solid=False,
    )
    assert mf["qa_passed"] is True
    out_sc = trimesh.load(out_glb, force="scene")
    # Every red tier triangle must live inside Floor_Slab (0 in Wall_*)
    tier_in_slab = sum(len(g.faces) for k, g in out_sc.geometry.items() if k.startswith("Floor_Slab") and "mat_tier_red" in k)
    tier_in_wall = sum(len(g.faces) for k, g in out_sc.geometry.items() if k.startswith("Wall_") and "mat_tier_red" in k)
    assert tier_in_slab >= 12
    assert tier_in_wall == 0
    # Outer 9F wall must slice into Wall_* tiers with CutCap
    wall_tiered = sum(len(g.faces) for k, g in out_sc.geometry.items() if k.startswith(("Wall_Ext_", "Wall_Interior_")) and "mat_wall" in k)
    assert wall_tiered > 0
    # Auditorium-enclosing boundary wall (Z >= 579.60) must route to Floor_Slab so it stays present in Floor mode
    encl_slab = sum(len(g.faces) for k, g in out_sc.geometry.items() if k.startswith("Floor_Slab") and "mat_encl" in k)
    encl_cut = sum(len(g.faces) for k, g in out_sc.geometry.items() if k.startswith(("Wall_Ext_", "Wall_Interior_")) and "mat_encl" in k)
    assert encl_slab > 0
    assert encl_cut == 0


def test_outward_normal_solid_core_fills_thick_walls_over_continuous_floor_slab(tmp_path: Path) -> None:
    from tools.package_real_v2_for_studio import package_real_v2_floor

    mat_floor = PBRMaterial(name="mat_floor", baseColorFactor=[0.9, 0.9, 0.85, 1.0], doubleSided=True)
    mat_wall = PBRMaterial(name="mat_wall", baseColorFactor=[0.8, 0.8, 0.8, 1.0], doubleSided=True)

    # Continuous floor slab running underneath ALL walls (like MAIN & EDS)
    slab = trimesh.creation.box(extents=[24.0, 0.5, 24.0])
    slab.apply_translation([0.0, -0.25, 0.0])
    slab.visual = TextureVisuals(uv=np.zeros((len(slab.vertices), 2)), material=mat_floor)

    # Thick 1.8m x 16m (>28 m^2!) wall with OPEN top (no top cap in raw mesh)
    thick_wall = trimesh.creation.box(extents=[16.0, 4.0, 1.8])
    thick_wall.apply_translation([0.0, 2.0, -4.0])
    # Delete upward top faces to simulate hollow open-top wall in raw SketchUp mesh
    keep_f = thick_wall.face_normals[:, 1] < 0.7
    thick_wall = trimesh.Trimesh(vertices=thick_wall.vertices, faces=thick_wall.faces[keep_f], process=False)
    thick_wall.visual = TextureVisuals(uv=np.zeros((len(thick_wall.vertices), 2)), material=mat_wall)

    # 1.6m x 1.6m column with real top cap (must NOT be deleted by wide_ceil_core!)
    col = trimesh.creation.box(extents=[1.6, 4.0, 1.6])
    col.apply_translation([0.0, 2.0, 4.0])
    col.visual = TextureVisuals(uv=np.zeros((len(col.vertices), 2)), material=mat_wall)

    in_glb = tmp_path / "TEST_Floor_GF.glb"
    sc = trimesh.Scene()
    sc.add_geometry(slab, node_name="slab", geom_name="slab")
    sc.add_geometry(thick_wall, node_name="thick_wall", geom_name="thick_wall")
    sc.add_geometry(col, node_name="col", geom_name="col")
    sc.export(in_glb, file_type="glb")

    out_glb = tmp_path / "TEST_Floor_GF.real_v2.studio.glb"
    mf = package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building="TEST",
        floor="Floor_GF",
        floor_y=0.0,
        lintel_y=2.5,
        ceil_y=4.0,
        prefer_watertight_solid=False,
    )
    assert mf["qa_passed"] is True
    assert mf["studio_qa_gates"]["S10_hollow_wall_core_pct"] <= 1.0
    assert mf["group_triangles"].get("Upper_TopCap", 0) > 0
    # Verify CutCap area covers both the 28.8 m^2 thick wall and 2.56 m^2 column (>= 30 m^2)
    out_sc = trimesh.load(out_glb, force="scene")
    cutcap_area = sum(float(g.area) for k, g in out_sc.geometry.items() if k.startswith("CutCap_"))
    assert cutcap_area >= 30.0


def test_slice_triangles_by_y_never_drops_triangle_when_vertex_within_eps_of_plane() -> None:
    from tools.package_real_v2_for_studio import slice_triangles_by_y

    y_plane = 1.25
    # One vertex sits at +2e-6 (inside eps=1e-5), one below at 0.0, one above at 2.5
    verts = np.array([
        [0.0, 0.0, 0.0],
        [2.0, y_plane + 2e-6, 0.0],
        [0.0, 2.5, 0.0],
    ], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int64)
    uvs = np.array([[0.0, 0.0], [1.0, 0.5], [0.0, 1.0]], dtype=np.float64)
    orig_area = float(trimesh.Trimesh(vertices=verts, faces=faces, process=False).area)

    (bv, bf, _), (av, af, _) = slice_triangles_by_y(verts, faces, uvs, y_plane, eps=1e-5)
    b_area = float(trimesh.Trimesh(vertices=bv, faces=bf, process=False).area) if len(bf) else 0.0
    a_area = float(trimesh.Trimesh(vertices=av, faces=af, process=False).area) if len(af) else 0.0
    assert abs((b_area + a_area) - orig_area) < 1e-6


def test_cutcap_has_zero_outward_overhang_and_internal_solid_core_liner(tmp_path: Path) -> None:
    from tools.package_real_v2_for_studio import package_real_v2_floor

    mat_floor = PBRMaterial(name="mat_floor", baseColorFactor=[0.9, 0.9, 0.85, 1.0], doubleSided=True)
    mat_wall = PBRMaterial(name="mat_wall", baseColorFactor=[0.8, 0.8, 0.8, 1.0], doubleSided=True)

    slab = trimesh.creation.box(extents=[16.0, 0.5, 16.0])
    slab.apply_translation([0.0, -0.25, 0.0])
    slab.visual = TextureVisuals(uv=np.zeros((len(slab.vertices), 2)), material=mat_floor)

    wall = trimesh.creation.box(extents=[6.0, 4.0, 1.0])
    wall.apply_translation([0.0, 2.0, 0.0])
    wall.visual = TextureVisuals(uv=np.zeros((len(wall.vertices), 2)), material=mat_wall)

    in_glb = tmp_path / "OVERHANG_TEST.glb"
    sc = trimesh.Scene()
    sc.add_geometry(slab, node_name="slab", geom_name="slab")
    sc.add_geometry(wall, node_name="wall", geom_name="wall")
    sc.export(in_glb, file_type="glb")

    out_glb = tmp_path / "OVERHANG_TEST.real_v2.studio.glb"
    mf = package_real_v2_floor(
        input_glb=in_glb,
        output_glb=out_glb,
        building="OVERHANG_TEST",
        floor="Floor_GF",
        floor_y=0.0,
        lintel_y=2.5,
        ceil_y=4.0,
        prefer_watertight_solid=False,
    )
    assert mf["qa_passed"] is True
    assert mf["studio_qa_gates"]["S12_max_cutcap_overhang_m"] <= 0.01
    assert mf["group_triangles"].get("SolidCore_Liner", 0) > 0

    out_sc = trimesh.load(out_glb, force="scene")
    cap_nodes = [g for k, g in out_sc.geometry.items() if k.startswith("CutCap_")]
    cap_v = np.vstack([g.vertices for g in cap_nodes])
    assert float(cap_v[:, 0].min()) >= -3.005 and float(cap_v[:, 0].max()) <= 3.005
    assert float(cap_v[:, 2].min()) >= -0.505 and float(cap_v[:, 2].max()) <= 0.505
    liner_nodes = [g for k, g in out_sc.geometry.items() if "__solid_core" in k]
    assert len(liner_nodes) > 0


def test_detect_elevations_picks_dominant_slab_over_lower_apron() -> None:
    from tools.package_real_v2_for_studio import _detect_elevations

    mat = PBRMaterial(name="mat_test", baseColorFactor=[0.9, 0.9, 0.85, 1.0], doubleSided=True)
    # 360 m^2 lower apron at 39.20m + 1625 m^2 main floor at 39.70m + 400 m^2 ceiling at 43.20m
    apron = trimesh.creation.box(extents=[18.0, 0.2, 20.0])
    apron.apply_translation([0.0, 39.10, 0.0])
    apron.visual = TextureVisuals(uv=np.zeros((len(apron.vertices), 2)), material=mat)

    main_fl = trimesh.creation.box(extents=[40.625, 0.2, 40.0])
    main_fl.apply_translation([0.0, 39.60, 0.0])
    main_fl.visual = TextureVisuals(uv=np.zeros((len(main_fl.vertices), 2)), material=mat)

    ceil_sl = trimesh.creation.box(extents=[20.0, 0.2, 20.0])
    ceil_sl.apply_translation([0.0, 43.10, 0.0])
    ceil_sl.visual = TextureVisuals(uv=np.zeros((len(ceil_sl.vertices), 2)), material=mat)

    sc = trimesh.Scene()
    sc.add_geometry(apron, node_name="apron", geom_name="apron")
    sc.add_geometry(main_fl, node_name="main_fl", geom_name="main_fl")
    sc.add_geometry(ceil_sl, node_name="ceil_sl", geom_name="ceil_sl")

    el = _detect_elevations(sc, "EDS", "Floor_1F", None, None, None, use_solid_manifest=False)
    assert abs(el["floor_y"] - 39.70) <= 0.05
    assert abs(el["ceil_y"] - 43.20) <= 0.05


def test_measure_v2_coverage_y_min_excludes_subfloor_apron(tmp_path: Path) -> None:
    from tools.package_real_v2_for_studio import _measure_v2_coverage

    mat = PBRMaterial(name="mat_cov", baseColorFactor=[0.9, 0.9, 0.85, 1.0], doubleSided=True)
    # Ref has main floor at y=0.0 plus a 20m x 20m subfloor apron at y=-3.0
    ref_main = trimesh.creation.box(extents=[10.0, 0.2, 10.0])
    ref_main.apply_translation([0.0, -0.1, 0.0])
    ref_main.visual = TextureVisuals(uv=np.zeros((len(ref_main.vertices), 2)), material=mat)

    ref_sub = trimesh.creation.box(extents=[20.0, 0.2, 20.0])
    ref_sub.apply_translation([25.0, -3.1, 0.0])
    ref_sub.visual = TextureVisuals(uv=np.zeros((len(ref_sub.vertices), 2)), material=mat)

    ref_sc = trimesh.Scene([ref_main, ref_sub])
    ref_p = tmp_path / "ref.glb"
    out_p = tmp_path / "out.glb"
    ref_sc.export(ref_p, file_type="glb")
    trimesh.Scene([ref_main]).export(out_p, file_type="glb")

    h_all, _ = _measure_v2_coverage(ref_p, out_p)
    h_above, _ = _measure_v2_coverage(ref_p, out_p, y_min=-0.2)
    assert h_all < 30.0
    assert h_above >= 99.0


def test_eds_9f_protects_seating_and_stage_deck_only_excluding_surrounding_walls() -> None:
    import pytest
    from tools.package_real_v2_for_studio import _get_protected_platform_zone, package_real_v2_floor

    in_glb = Path(r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\EDS\Floor_9F\EDS_Floor_9F.glb")
    if not in_glb.is_file():
        pytest.skip("Real EDS_Floor_9F.glb not present")

    hz, vz, max_y = _get_protected_platform_zone("EDS", "Floor_9F", 80.2, 84.2)
    assert hz is not None and max_y > 84.0

    import tempfile
    with tempfile.TemporaryDirectory() as td:
        out_glb = Path(td) / "EDS_9F_test.glb"
        mf = package_real_v2_floor(
            input_glb=in_glb,
            output_glb=out_glb,
            building="EDS",
            floor="Floor_9F",
            prefer_watertight_solid=False,
        )
        assert mf["qa_passed"] is True
        sc = trimesh.load(out_glb, force="scene")
        # Stray dark-green roof/truss (-24-) must NOT stay in Floor_Slab above 81.2m
        high_24_in_slab = [
            k for k, g in sc.geometry.items()
            if k.startswith("Floor_Slab") and "-24-" in k and g.bounds[1][1] > 81.2
        ]
        assert not high_24_in_slab
        # Curved brown stage backdrop wall (-02-) above stage deck (81.20m) must route ONLY to Wall_FullOnly_01 (Full-only);
        # retaining base <= 81.20m stays in Floor_Slab so the raised stage floor sits level & enclosed in Floor mode.
        above_02_non_full = [
            k for k, g in sc.geometry.items()
            if not k.startswith("Wall_FullOnly_") and "-02-" in k and g.bounds[1][1] > 81.25
        ]
        assert not above_02_non_full
        assert any(k.startswith("Wall_FullOnly_") and "-02-" in k for k in sc.geometry)
        # Curved stage front apron rim (-23-, y=81.20..81.325) must stay 100% in Floor_Slab (0 cracks in Floor/Invisible)
        assert not any(k.startswith("Wall_FullOnly_") and "-23-" in k for k in sc.geometry)
        assert any(k.startswith("Floor_Slab") and "-23-" in k for k in sc.geometry)
        # Stray dark-green roof/truss (-24-) above 80.25m routes to Facade_Ext_N (hidden in Studio)
        assert not any(not k.startswith("Facade_Ext_") and "-24-" in k and g.bounds[1][1] > 80.25 for k, g in sc.geometry.items())
        # Auditorium/stage enclosing walls ([-16.98, 4.2] x [569.2, 603.9], excl. West service-corridor trim -14-/-16-/-26-)
        # must NOT reside in cutaway Wall_* tiers, and auditorium concrete walls (-01-) stay present in Floor_Slab.
        aud_wall_hits = []
        for k, g in sc.geometry.items():
            if any(t in k for t in ("-14-", "-16-", "-26-")):
                continue
            if k.startswith(("Wall_Ext_", "Wall_Interior_", "Wall_Int_")) and len(g.faces) > 0:
                cen = g.vertices[g.faces].mean(axis=1)
                if ((cen[:, 0] >= -16.9) & (cen[:, 0] <= 4.1) & (cen[:, 2] >= 569.3) & (cen[:, 2] <= 603.8) & (cen[:, 1] > 80.25)).any():
                    aud_wall_hits.append(k)
        assert not aud_wall_hits
        assert any(k.startswith("Floor_Slab") and "-01-" in k and g.bounds[1][1] >= 83.5 for k in sc.geometry)
        # 100% of auditorium seating (-07-/-08- incl. top-left corner X=[0.11..3.11], Z=[594.8..602.8]) stays in Floor_Slab
        seating_in_slab = [
            k for k, g in sc.geometry.items()
            if k.startswith("Floor_Slab") and ("-07-" in k or "-08-" in k) and g.bounds[1][1] >= 83.5
        ]
        assert seating_in_slab
        assert not any(k.startswith("Wall_FullOnly_") and ("-07-" in k or "-08-" in k) for k in sc.geometry)


def test_eds_9f_path_a_solid_hybrid_watertight_with_auditorium_and_stage() -> None:
    import pytest
    from tools.package_real_v2_for_studio import package_real_v2_floor

    in_glb = Path(r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\EDS\Floor_9F\EDS_Floor_9F.glb")
    if not in_glb.is_file():
        pytest.skip("Real EDS_Floor_9F.glb not present")

    import tempfile
    with tempfile.TemporaryDirectory() as td:
        out_glb = Path(td) / "EDS_9F_solid_hybrid.glb"
        mf = package_real_v2_floor(
            input_glb=in_glb,
            output_glb=out_glb,
            building="EDS",
            floor="Floor_9F",
            prefer_watertight_solid=True,
            force_solid=False,
            strip_exterior_clutter=True,
        )
        assert mf["qa_passed"] is True
        assert mf["studio_qa_gates"]["S7_open_edges"] == 0
        assert mf["studio_qa_gates"]["S8_manifold3d_verified"] is True

        sc = trimesh.load(out_glb, force="scene")
        # Watertight auditorium enclosing walls (East/West/North) & Stage retaining base
        for side in ("East", "West", "North"):
            assert any(k.startswith(f"Floor_Deck_Supp_AudWall_{side}_") for k in sc.geometry)
        assert any(k.startswith("Floor_Deck_Supp_StageBase_") for k in sc.geometry)
        # Stepped auditorium seating (-07-/-08-) and crack-free curved stage lip (-23-)
        assert any(k.startswith("Floor_Deck_Supp_Aud__") and ("-07-" in k or "-08-" in k) for k in sc.geometry)
        assert any(k.startswith("Floor_Deck_Supp_Aud__") and "-23-" in k for k in sc.geometry)
        assert not any(k.startswith("Wall_FullOnly_") and "-23-" in k for k in sc.geometry)
        # Upper curved brown stage backdrop (-02- > 81.20m) stays strictly FullOnly
        assert any(k.startswith("Wall_FullOnly_01__") and "-02-" in k for k in sc.geometry)
        # Stray top-right 13cm floating fins (max_x < -24.5, min_z > 602.0) stripped
        stray_fins = [
            k for k, g in sc.geometry.items()
            if k.startswith(("Wall_", "Column_")) and g.bounds[1][0] < -24.5 and g.bounds[0][2] > 602.0
        ]
        assert not stray_fins
        # Zero concrete_green on Wall_ / Column_ / Stairs_Parapet_*
        assert not [
            k for k in sc.geometry
            if k.startswith(("Wall_", "Column_", "Stairs_Parapet_")) and "concrete_green" in k.lower()
        ]







