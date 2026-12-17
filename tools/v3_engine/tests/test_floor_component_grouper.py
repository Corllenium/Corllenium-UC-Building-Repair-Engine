"""Unit tests for Zero Texture-Bleed Floor & Color/Material-Scoped Sub-Object Grouper."""

from __future__ import annotations

import numpy as np

from tools.v3_engine.solid_rebuilder.floor_component_grouper import (
    ComponentRecord,
    assign_rebuilt_patch_owner,
    classify_component,
    group_floor_components,
    split_mesh_by_role_and_material,
    validate_floor_grouping,
)


def _box(ox: float, oy: float, oz: float, sx: float, sy: float, sz: float):
    verts = np.array(
        [
            [ox, oy, oz],
            [ox + sx, oy, oz],
            [ox + sx, oy + sy, oz],
            [ox, oy + sy, oz],
            [ox, oy, oz + sz],
            [ox + sx, oy, oz + sz],
            [ox + sx, oy + sy, oz + sz],
            [ox, oy + sy, oz + sz],
        ],
        dtype=np.float64,
    )
    faces = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (1, 2, 6, 5),
        (2, 3, 7, 6),
        (3, 0, 4, 7),
    ]
    return verts, faces


FLOOR_BBOX = ([0.0, 0.0, 0.0], [20.0, 15.0, 3.5])


def test_classify_all_seven_semantic_categories():
    v_slab, f_slab = _box(0.0, 0.0, 0.0, 20.0, 15.0, 0.2)
    r_slab = classify_component(v_slab, f_slab, ["Ceramic_Tile"], FLOOR_BBOX, floor_id="CHTM_Floor_4F")
    assert r_slab.category == "Floor_Slab"
    assert r_slab.object_name == "CHTM_Floor_4F__Floor_Slab__Ceramic_Tile"

    v_ext, f_ext = _box(0.0, 0.0, 0.2, 10.0, 0.25, 3.0)
    r_ext = classify_component(v_ext, f_ext, ["UC_Dark_Green"], FLOOR_BBOX, floor_id="CHTM_Floor_4F")
    assert r_ext.category == "Wall_Exterior"
    assert r_ext.object_name == "CHTM_Floor_4F__Wall_Exterior__Dark_Green"
    assert r_ext.scoped_material_name == "MAT__CHTM_Floor_4F__Wall_Exterior__Dark_Green"

    v_int, f_int = _box(5.0, 5.0, 0.2, 6.0, 0.2, 3.0)
    r_int = classify_component(v_int, f_int, ["White_Plaster"], FLOOR_BBOX, floor_id="CHTM_Floor_4F")
    assert r_int.category == "Wall_Interior"

    v_col, f_col = _box(4.0, 4.0, 0.2, 0.5, 0.5, 3.0)
    r_col = classify_component(v_col, f_col, ["Concrete_White"], FLOOR_BBOX, floor_id="CHTM_Floor_4F")
    assert r_col.category == "Columns"

    v_stair, f_stair = _box(8.0, 6.0, 0.2, 1.5, 2.5, 1.8)
    r_stair = classify_component(v_stair, f_stair, ["Stair_Tread_Wood"], FLOOR_BBOX, floor_id="CHTM_Floor_4F")
    assert r_stair.category == "Stairs"

    v_rail, f_rail = _box(8.0, 6.0, 1.0, 0.04, 0.04, 0.95)
    r_rail = classify_component(v_rail, f_rail, ["Color_A01"], FLOOR_BBOX, floor_id="CHTM_Floor_4F")
    assert r_rail.category == "Railings"

    v_glass, f_glass = _box(1.0, 0.0, 1.0, 2.0, 0.02, 1.4)
    r_glass = classify_component(v_glass, f_glass, ["UC_Window_Glass"], FLOOR_BBOX, floor_id="CHTM_Floor_4F")
    assert r_glass.category == "Glass_Openings"


def test_zero_texture_bleed_shared_raw_material_isolated_per_section():
    """Same raw `Concrete_White` on Exterior Wall, Interior Wall, and Column stays 100% isolated."""
    v1, f1 = _box(0.0, 0.0, 0.2, 8.0, 0.25, 3.0)
    v2, f2 = _box(6.0, 6.0, 0.2, 5.0, 0.2, 3.0)
    v3, f3 = _box(10.0, 6.0, 0.2, 0.5, 0.5, 3.0)

    verts = np.vstack([v1, v2, v3])
    faces = [*f1, *[tuple(i + 8 for i in r) for r in f2], *[tuple(i + 16 for i in r) for r in f3]]
    face_mats = ["Concrete_White"] * len(faces)
    face_ext = [True] * len(f1) + [False] * (len(f2) + len(f3))

    comps = split_mesh_by_role_and_material(verts, faces, face_mats, face_ext, FLOOR_BBOX, floor_id="CHTM_Floor_4F")
    grouped = group_floor_components(comps)
    assert set(grouped.keys()) == {
        "CHTM_Floor_4F__Wall_Exterior__Concrete_White",
        "CHTM_Floor_4F__Wall_Interior__Concrete_White",
        "CHTM_Floor_4F__Columns__Concrete_White",
    }
    scoped_mats = {c.scoped_material_name for c in comps}
    assert len(scoped_mats) == 3
    assert all(c.source_material == "Concrete_White" for c in comps)
    assert validate_floor_grouping(comps, "CHTM_Floor_4F").passed is True


def test_rebuilt_patch_ownership_and_cross_floor_isolation():
    v_ext, f_ext = _box(0.0, 0.0, 0.2, 10.0, 0.25, 3.0)
    v_other, f_other = _box(0.0, 0.0, 0.2, 10.0, 0.25, 3.0)
    c_ext = classify_component(v_ext, f_ext, ["UC_Dark_Green"], FLOOR_BBOX, floor_id="CHTM_Floor_4F", is_exterior_touching=True)
    c_3f = classify_component(v_other, f_other, ["UC_Dark_Green"], FLOOR_BBOX, floor_id="CHTM_Floor_3F", is_exterior_touching=True)

    # Patch sharing boundary edge on CHTM_Floor_4F exterior dark-green wall must NEVER attach to 3F
    patch_v = np.array([[0.0, 0.0, 0.2], [1.0, 0.0, 0.2], [1.0, 0.0, 3.2], [0.0, 0.0, 3.2]])
    own = assign_rebuilt_patch_owner(patch_v, [0.0, -1.0, 0.0], [c_3f, c_ext], floor_id="CHTM_Floor_4F", preferred_material="UC_Dark_Green")
    assert own.owner_collection == "CHTM_Floor_4F"
    assert own.owner_object_name == "CHTM_Floor_4F__Wall_Exterior__Dark_Green"
    assert own.scoped_material_name == "MAT__CHTM_Floor_4F__Wall_Exterior__Dark_Green"
    assert own.inherited_source_material == "UC_Dark_Green"
    assert own.match_method == "shared_boundary_verts"
    assert own.custom_props["v3_rebuilt_patch"] is True

    # Audit rejects orphan Cube.001, cross-floor leak, and shared material bleed
    bad_orphan = ComponentRecord(
        component_id="orphan", floor_id="CHTM_Floor_4F", building_id="CHTM",
        category="Wall_Interior", material_slug="White", source_material="White",
        scoped_material_name="MAT__Shared", object_name="Cube.001", collection_name="CHTM_Floor_4F",
        side="interior", verts=v_ext, faces=tuple(f_ext), materials=("White",),
    )
    bad_bleed = classify_component(v_other, f_other, ["Concrete_White"], FLOOR_BBOX, floor_id="CHTM_Floor_4F")
    bad_bleed_mut = ComponentRecord(**{**bad_bleed.__dict__, "scoped_material_name": "MAT__Shared"})
    audit = validate_floor_grouping([c_ext, c_3f, bad_orphan, bad_bleed_mut], "CHTM_Floor_4F")
    assert audit.passed is False
    assert "Cube.001" in audit.orphan_names
    assert any("CHTM_Floor_3F" in x for x in audit.cross_floor_leaks)
    assert any("MAT__Shared" in x for x in audit.shared_material_bleeds)
