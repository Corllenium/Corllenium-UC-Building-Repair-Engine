"""Unit & pilot integration tests for Engine V3 Stage 1 (`MRE-2`) Blueprint Extractor."""
from __future__ import annotations

import json
import math
import pathlib
from typing import Any

import pytest
from shapely.geometry import Polygon

from tools.v3_engine import sculta_bridge
from tools.v3_engine.solid_rebuilder.blueprint_extractor import (
    SCHEMA_VERSION,
    extract_blueprint,
    extract_blueprint_from_payload,
    query_material_zone,
    summarize_blueprint,
)

PILOT_CHTM_4B = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\CHTM\Floor_4B\CHTM_Floor_4B.v2.obj"
)
PILOT_ARCHI_2F = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\ARCHI\Floor_2F\ARCHI_Floor_2F.polished.obj"
)


class _MeshBuilder:
    """Minimal synthetic triangle-mesh builder for deterministic unit tests."""

    def __init__(self) -> None:
        self.verts: list[list[float]] = []
        self.faces: list[dict[str, Any]] = []
        self.materials: list[str] = []
        self._mat_map: dict[str, int] = {}

    def mat(self, name: str) -> int:
        if name not in self._mat_map:
            self._mat_map[name] = len(self.materials)
            self.materials.append(name)
        return self._mat_map[name]

    def add_quad(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        p3: tuple[float, float, float],
        mat_name: str,
    ) -> None:
        mi = self.mat(mat_name)
        base = len(self.verts)
        self.verts.extend([list(p0), list(p1), list(p2), list(p3)])
        self.faces.append({"v": [base, base + 1, base + 2], "m": mi})
        self.faces.append({"v": [base, base + 2, base + 3], "m": mi})

    def add_box(
        self,
        x0: float,
        y0: float,
        z0: float,
        x1: float,
        y1: float,
        z1: float,
        *,
        top_mat: str = "floor_mat",
        bot_mat: str = "bottom_mat",
        side_mat: str = "wall_mat",
    ) -> None:
        # Bottom (-Z)
        self.add_quad((x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0), bot_mat)
        # Top (+Z)
        self.add_quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), top_mat)
        # -Y
        self.add_quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), side_mat)
        # +Y
        self.add_quad((x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1), side_mat)
        # -X
        self.add_quad((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1), side_mat)
        # +X
        self.add_quad((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1), side_mat)

    def add_oriented_wall_panel(
        self,
        origin_xy: tuple[float, float],
        angle_deg: float,
        u0: float,
        u1: float,
        v_offset: float,
        z0: float,
        z1: float,
        normal_sign: int,
        mat_name: str,
    ) -> None:
        """Add a vertical quad along tangent t=(-sin, cos) with normal n=(cos, sin)*sign."""
        rad = math.radians(angle_deg)
        nx, ny = math.cos(rad), math.sin(rad)
        tx, ty = -math.sin(rad), math.cos(rad)
        ox, oy = origin_xy

        def pt(u: float, v: float, z: float) -> tuple[float, float, float]:
            return (ox + u * tx + v * nx, oy + u * ty + v * ny, z)

        a = pt(u0, v_offset, z0)
        b = pt(u1, v_offset, z0)
        c = pt(u1, v_offset, z1)
        d = pt(u0, v_offset, z1)
        # Cross(b-a, d-a) points along (t x +z) = +n!
        if normal_sign > 0:
            self.add_quad(a, b, c, d, mat_name)
        else:
            self.add_quad(b, a, d, c, mat_name)

    def to_payload(self, mtl_defs: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
        return {
            "verts": self.verts,
            "faces": self.faces,
            "materials": self.materials,
            "mtl_defs": mtl_defs or {},
        }


def _build_synthetic_floor_payload(offset_xy: tuple[float, float] = (0.0, 0.0)) -> dict[str, Any]:
    """Synthetic architectural floor with jittered Z, oblique wall, doorway, window, 4 cols & stairs."""
    ox, oy = offset_xy
    mb = _MeshBuilder()

    # 1. Floor slab [35.20..36.20] with 4 mm LittleTiles Z jitter on second half
    mb.add_box(ox, oy, 35.200, ox + 10.0, oy + 12.0, 36.200, top_mat="quartz_top_-1", bot_mat="quartz_bottom_-1", side_mat="concrete_white_-146")
    mb.add_box(ox + 10.0, oy, 35.203, ox + 20.0, oy + 12.0, 36.204, top_mat="quartz_top_-1", bot_mat="quartz_bottom_-1", side_mat="concrete_white_-146")

    # 2. Ceiling cap [39.95..40.20]
    mb.add_box(ox, oy, 39.950, ox + 20.0, oy + 12.0, 40.200, top_mat="ceiling_mat", bot_mat="ceiling_mat", side_mat="concrete_white_-146")

    # 3. South wall along Y=0 (normal angle = 90 deg) with a doorway (u in [2..4], z in [36.2..38.4])
    #    and a window (u in [8..11], z in [37.2..39.0]) — built as solid wall sub-panels!
    #    Left pier [0..2], header above door [2..4, 38.4..40.2], middle pier [4..8],
    #    below window [8..11, 36.2..37.2], above window [8..11, 39.0..40.2], right pier [11..20]
    wall_y0, wall_y1 = oy, oy + 0.40
    south_panels = [
        (0.0, 2.0, 36.2, 40.2),
        (2.0, 4.0, 38.4, 40.2),
        (4.0, 8.0, 36.2, 40.2),
        (8.0, 11.0, 36.2, 37.2),
        (8.0, 11.0, 39.0, 40.2),
        (11.0, 20.0, 36.2, 40.2),
    ]
    for x0, x1, z0, z1 in south_panels:
        mb.add_box(ox + x0, wall_y0, z0, ox + x1, wall_y1, z1, top_mat="concrete_white_-146", bot_mat="concrete_white_-146", side_mat="concrete_white_-146")

    # 4. Oblique wing wall at 141.85 deg (38.15 deg wall tangent) with 10 mm LittleTiles stepped jitter!
    oblique_origin = (ox + 15.0, oy + 6.0)
    # 3 stepped sub-panels with +0 mm, +6 mm, +11 mm normal jitter on each side (thickness = 0.50 m)
    for step_idx, (ua, ub, dv) in enumerate([(0.0, 2.0, 0.0), (2.0, 4.0, 0.006), (4.0, 6.0, 0.011)]):
        mb.add_oriented_wall_panel(oblique_origin, 141.85, ua, ub, -0.25 + dv, 36.2, 40.2, -1, "concrete_white_-147")
        mb.add_oriented_wall_panel(oblique_origin, 141.85, ua, ub, +0.25 + dv, 36.2, 40.2, +1, "concrete_white_-147")

    # 5. Four identical rectangular columns (0.60 x 0.60 x 4.00 m) for `inst()` prototype verification
    for cx, cy in [(4.0, 6.0), (8.0, 6.0), (4.0, 9.0), (8.0, 9.0)]:
        mb.add_box(ox + cx - 0.3, oy + cy - 0.3, 36.2, ox + cx + 0.3, oy + cy + 0.3, 40.2, top_mat="col_mat", bot_mat="col_mat", side_mat="col_mat")

    # 6. Six-step stair flight (0.25 m risers from 36.20 to 37.70)
    for k in range(6):
        z0_s = 36.20 + k * 0.25
        z1_s = z0_s + 0.25
        x0_s = ox + 12.0 + k * 0.30
        mb.add_box(x0_s, oy + 2.0, z0_s, x0_s + 0.32, oy + 3.5, z1_s, top_mat="stair_tread", bot_mat="stair_tread", side_mat="stair_tread")

    mtl_defs = {
        "concrete_white_-146": {"kd": [0.9, 0.9, 0.9], "alpha": 1.0, "ns": 22.5, "texture_path": "textures/concrete_white_146.png"},
        "concrete_white_-147": {"kd": [0.2, 0.4, 0.3], "alpha": 1.0, "ns": 22.5, "texture_path": "textures/concrete_white_147.png"},
        "quartz_top_-1": {"kd": [0.85, 0.85, 0.82], "alpha": 1.0, "ns": 30.0, "texture_path": "textures/quartz_top.png"},
    }
    return mb.to_payload(mtl_defs=mtl_defs)


def test_deterministic_schema_and_z_bands():
    payload = _build_synthetic_floor_payload(offset_xy=(0.0, 0.0))
    bp1 = extract_blueprint_from_payload(payload, floor_id="SYNTH_1F", use_sculta=False)
    bp2 = extract_blueprint_from_payload(payload, floor_id="SYNTH_1F", use_sculta=False)

    assert bp1["schema_version"] == SCHEMA_VERSION
    assert bp1["blueprint_sha256"] == bp2["blueprint_sha256"]
    assert json.dumps(bp1, sort_keys=True) == json.dumps(bp2, sort_keys=True)

    zb = bp1["z_bands"]
    assert zb["z_bottom"] == pytest.approx(35.2, abs=0.01)
    assert zb["z_walkable"] == pytest.approx(36.2, abs=0.01)
    assert zb["z_top"] == pytest.approx(40.2, abs=0.01)
    assert zb["z_bottom"] < zb["z_walkable"] < zb["z_sill"] < zb["z_head"] < zb["z_top"]
    # 4 mm Z jitter on floor slab collapsed cleanly
    assert bp1["extraction_metrics"]["max_z_jitter_collapsed_mm"] >= 3.0


def test_far_from_origin_oblique_jitter_collapse():
    """Origin-independent normal bucketing must yield identical oblique walls at (-110, +75)."""
    bp_near = extract_blueprint_from_payload(
        _build_synthetic_floor_payload(offset_xy=(0.0, 0.0)),
        floor_id="NEAR",
        use_sculta=False,
    )
    bp_far = extract_blueprint_from_payload(
        _build_synthetic_floor_payload(offset_xy=(-115.0, 72.0)),
        floor_id="FAR",
        use_sculta=False,
    )

    ob_near = [w for w in bp_near["walls"] if w["is_oblique"]]
    ob_far = [w for w in bp_far["walls"] if w["is_oblique"]]
    assert len(ob_near) >= 1
    assert len(ob_far) == len(ob_near)

    w_near = max(ob_near, key=lambda w: w["length_m"])
    w_far = max(ob_far, key=lambda w: w["length_m"])
    assert w_far["angle_deg"] == pytest.approx(141.85, abs=0.25)
    assert w_far["length_m"] == pytest.approx(w_near["length_m"], abs=0.02)
    assert w_far["thickness_m"] == pytest.approx(0.50, abs=0.02)
    # 11 mm LittleTiles normal jitter collapsed into a single oblique wall plane
    assert w_far["jitter_collapsed_mm"] >= 9.0
    assert Polygon(w_far["footprint"]).is_valid


def test_openings_columns_stairs_and_sculta_partitions():
    bp = extract_blueprint_from_payload(
        _build_synthetic_floor_payload(offset_xy=(-100.0, 50.0)),
        floor_id="SYNTH_FULL",
        use_sculta=False,
    )

    # Doorway & window detected on south wall
    doorways = [o for o in bp["openings"] if o["kind"] == "doorway"]
    windows = [o for o in bp["openings"] if o["kind"] == "window"]
    assert len(doorways) >= 1
    assert len(windows) >= 1
    door = doorways[0]
    win = windows[0]
    assert door["clear_size"][0] == pytest.approx(2.0, abs=0.1)
    assert door["clear_size"][2] == pytest.approx(2.2, abs=0.1)
    # Non-coplanar CSG margin extends cutter cleanly through wall thickness
    assert door["size"][1] == pytest.approx(door["clear_size"][1] + door["cut_box_margin_m"], abs=1e-4)
    assert win["clear_size"][0] == pytest.approx(3.0, abs=0.1)
    assert win["z0"] == pytest.approx(37.2, abs=0.05)
    assert win["z1"] == pytest.approx(39.0, abs=0.05)

    # Verify coplanar-base overshoot when a wall starts at z_walkable (36.2) with a floor-level doorway
    mb_int = _MeshBuilder()
    mb_int.add_box(0.0, 0.0, 35.2, 10.0, 6.0, 36.2, top_mat="floor", bot_mat="bot", side_mat="skirt")
    # Interior wall at y=[2.8..3.1], z=[36.2..40.2] with doorway at x=[3..5, 36.2..38.4]
    mb_int.add_box(0.0, 2.8, 36.2, 3.0, 3.1, 40.2, top_mat="w", bot_mat="w", side_mat="w")
    mb_int.add_box(3.0, 2.8, 38.4, 5.0, 3.1, 40.2, top_mat="w", bot_mat="w", side_mat="w")
    mb_int.add_box(5.0, 2.8, 36.2, 10.0, 3.1, 40.2, top_mat="w", bot_mat="w", side_mat="w")
    bp_int = extract_blueprint_from_payload(mb_int.to_payload(), floor_id="INT_DOOR", use_sculta=False)
    int_doors = [o for o in bp_int["openings"] if o["kind"] == "doorway"]
    assert len(int_doors) == 1
    assert int_doors[0]["size"][2] > int_doors[0]["clear_size"][2]

    # 4 identical columns deduplicated into 1 Sculta inst() prototype
    assert len(bp["columns"]) == 4
    col_insts = [ins for ins in bp["sculta_scene_partitions"]["instances"] if ins["kind"] == "column"]
    assert len(col_insts) == 1
    assert col_insts[0]["count"] == 4
    assert col_insts[0]["source_group"] == "floor/columns"

    # 6-step staircase with 0.25 m risers
    assert len(bp["stairs"]) == 1
    st = bp["stairs"][0]
    assert st["step_count"] == 6
    assert st["riser_height_m"] == pytest.approx(0.25, abs=0.01)

    # Material slots sanitized cleanly (no double underscores) & BVH query works
    slot_names = {m["slot_name"] for m in bp["material_slots"]}
    assert "mat_concrete_white_146" in slot_names
    assert all("__" not in s for s in slot_names)
    queried_floor = query_material_zone(bp, (-95.0, 56.0, 36.2), (0.0, 0.0, 1.0))
    assert queried_floor == "mat_quartz_top_1"

    # Summary helper works
    summ = summarize_blueprint(bp)
    assert summ["floor_id"] == "SYNTH_FULL"
    assert summ["blueprint_sha256"] == bp["blueprint_sha256"]


def test_read_only_guard_refuses_writing_in_source_dir(tmp_path: pathlib.Path):
    obj_path = tmp_path / "mini.obj"
    obj_path.write_text(
        "\n".join(
            [
                "usemtl wall_a",
                "v 0 0 0",
                "v 2 0 0",
                "v 2 2 0",
                "v 0 2 0",
                "f 1 2 3 4",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="read-only reference mesh directory"):
        extract_blueprint(obj_path, out_json=tmp_path / "forbidden.json", use_sculta=False)

    out_dir = tmp_path / "isolated_out"
    bp = extract_blueprint(obj_path, out_json=out_dir / "mini.blueprint.json", use_sculta=False)
    assert (out_dir / "mini.blueprint.json").exists()
    assert bp["floor_id"] == "mini"


@pytest.mark.skipif(not PILOT_CHTM_4B.exists(), reason="CHTM_Floor_4B read-only reference archive not mounted")
def test_pilot_chtm_floor_4b_strict_and_sculta_ready(tmp_path: pathlib.Path):
    bp = extract_blueprint(PILOT_CHTM_4B, floor_id="CHTM_Floor_4B", use_sculta=True)
    zb = bp["z_bands"]
    assert zb["z_bottom"] == pytest.approx(35.2, abs=0.02)
    assert zb["z_walkable"] == pytest.approx(36.2, abs=0.02)
    assert zb["z_top"] == pytest.approx(40.2, abs=0.02)

    m = bp["extraction_metrics"]
    assert m["slab_count"] >= 2
    assert m["wall_count"] >= 20
    assert m["oblique_wall_count"] >= 4
    assert m["column_count"] >= 1
    assert m["opening_count"] >= 4
    assert m["stair_flight_count"] >= 1
    assert bp["sculta_inspection"]["enabled"] is True
    assert len(bp["sculta_inspection"]["sections"]) >= 3

    # All polygons must be strictly valid for Sculta extrude2d
    for s in bp["slabs"]:
        assert Polygon(s["outer_ring"], s["holes"]).is_valid
    for w in bp["walls"]:
        assert Polygon(w["footprint"]).is_valid

    # Live Sculta --strict compile smoke check on primary slab + 3 walls
    if sculta_bridge.find_sculta_bin().exists():
        mats = {ms["slot_name"]: ms for ms in bp["material_slots"]}
        s0 = bp["slabs"][0]
        m0 = mats[s0["material_slot"]]
        ring = ", ".join(f"({x}, {y})" for x, y in s0["outer_ring"])
        holes_s = ", ".join("[" + ", ".join(f"({x}, {y})" for x, y in h) + "]" for h in s0["holes"])
        h_arg = f", holes=[{holes_s}]" if s0["holes"] else ""
        script = (
            'units("m")\n'
            f'slab_0 = extrude2d([{ring}], {s0["z0"]}, {s0["z1"]}{h_arg}) | flat() '
            f'| mat("{m0["slot_name"]}", color=({m0["color_srgb"][0]}, {m0["color_srgb"][1]}, {m0["color_srgb"][2]})) '
            f'| group("{s0["group"]}")\n'
        )
        res = sculta_bridge.build_brep_solid(script, out_obj=tmp_path / "chtm_smoke.obj", scene=True)
        assert res["ok"] is True
        assert res["watertight"] is True
        assert res["non_manifold"] == 0
        assert res["boundary_edges"] == 0


@pytest.mark.skipif(not PILOT_ARCHI_2F.exists(), reason="ARCHI_Floor_2F read-only reference archive not mounted")
def test_pilot_archi_floor_2f_strict_oblique_and_jitter(tmp_path: pathlib.Path):
    bp = extract_blueprint(PILOT_ARCHI_2F, floor_id="ARCHI_Floor_2F", use_sculta=True)
    zb = bp["z_bands"]
    assert zb["z_bottom"] == pytest.approx(35.2, abs=0.02)
    assert zb["z_walkable"] == pytest.approx(36.2, abs=0.02)
    assert zb["z_top"] == pytest.approx(40.2, abs=0.02)

    m = bp["extraction_metrics"]
    assert m["slab_count"] >= 5
    assert m["wall_count"] >= 50
    assert m["oblique_wall_count"] >= 10
    assert m["column_count"] >= 5
    assert m["opening_count"] >= 10
    assert m["stair_flight_count"] >= 1
    assert m["max_z_jitter_collapsed_mm"] >= 5.0
    assert m["max_wall_jitter_collapsed_mm"] >= 10.0

    # Dominant ~141.7 deg oblique architecture wing detected cleanly
    oblique_angles = [a["angle_deg"] for a in bp["dominant_wall_angles"] if a["is_oblique"]]
    assert any(140.0 <= ang <= 143.0 for ang in oblique_angles)

    # All slabs, walls, columns strictly valid
    for s in bp["slabs"]:
        assert Polygon(s["outer_ring"], s["holes"]).is_valid
    for w in bp["walls"]:
        assert Polygon(w["footprint"]).is_valid
    for c in bp["columns"]:
        assert Polygon(c["footprint"]).is_valid

    # Live Sculta --strict compile smoke check on primary slab with cleared holes
    if sculta_bridge.find_sculta_bin().exists():
        mats = {ms["slot_name"]: ms for ms in bp["material_slots"]}
        s0 = bp["slabs"][0]
        m0 = mats[s0["material_slot"]]
        ring = ", ".join(f"({x}, {y})" for x, y in s0["outer_ring"])
        holes_s = ", ".join("[" + ", ".join(f"({x}, {y})" for x, y in h) + "]" for h in s0["holes"])
        h_arg = f", holes=[{holes_s}]" if s0["holes"] else ""
        script = (
            'units("m")\n'
            f'slab_0 = extrude2d([{ring}], {s0["z0"]}, {s0["z1"]}{h_arg}) | flat() '
            f'| mat("{m0["slot_name"]}", color=({m0["color_srgb"][0]}, {m0["color_srgb"][1]}, {m0["color_srgb"][2]})) '
            f'| group("{s0["group"]}")\n'
        )
        res = sculta_bridge.build_brep_solid(script, out_obj=tmp_path / "archi_smoke.obj", scene=True)
        assert res["ok"] is True
        assert res["watertight"] is True
        assert res["non_manifold"] == 0
        assert res["boundary_edges"] == 0


PILOT_CHTM_4F_ORIG_MINECRAFT = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\Exports\Unity-Buildings-20261014\ByBuilding\CHTM\Floor_4F\CHTM_5ft_floor_obj.obj"
)


def test_normalize_up_axis_rotates_yup_floor_to_zup_and_blocks_protected_writes(tmp_path: pathlib.Path):
    from tools.v3_engine.solid_rebuilder.blueprint_extractor import _normalize_up_axis, extract_blueprint

    # Synthetic Y-up floor: X=0..20, Y=55.2..60.2 (5m height), Z=580..600 (20m depth)
    payload = {
        "verts": [
            [0.0, 55.2, 580.0],
            [20.0, 55.2, 580.0],
            [20.0, 60.2, 600.0],
            [0.0, 60.2, 600.0],
        ],
        "faces": [],
        "materials": [],
        "mtl_defs": {},
    }
    norm = _normalize_up_axis(payload, up_axis="auto")
    assert norm["axis_normalized"] == "y_up_to_z_up"
    zs = [v[2] for v in norm["verts"]]
    ys = [v[1] for v in norm["verts"]]
    assert min(zs) == pytest.approx(55.2)
    assert max(zs) == pytest.approx(60.2)
    assert min(ys) == pytest.approx(-600.0)
    assert max(ys) == pytest.approx(-580.0)
    # Original input dict not mutated
    assert payload["verts"][0] == [0.0, 55.2, 580.0]

    # Protected 04 archive write guard (including nested subdirs)
    src_dir = tmp_path / "04-Corllenium-Building-Model-Repair" / "Floor_4F"
    src_dir.mkdir(parents=True)
    mini_obj = src_dir / "mini.obj"
    mini_obj.write_text("v 0 0 0\nv 4 0 0\nv 4 4 0\nv 0 4 0\nf 1 2 3 4\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Refusing to write"):
        extract_blueprint(mini_obj, out_json=src_dir / "nested" / "out.json", use_sculta=False)


@pytest.mark.skipif(
    not PILOT_CHTM_4F_ORIG_MINECRAFT.exists(),
    reason="Original Minecraft CHTM_5ft_floor_obj.obj not mounted",
)
def test_pilot_chtm_4f_original_minecraft_yup_auto_normalizes_to_zup():
    from tools.v3_engine.solid_rebuilder.blueprint_extractor import extract_blueprint

    bp = extract_blueprint(PILOT_CHTM_4F_ORIG_MINECRAFT, floor_id="CHTM_Floor_4F", use_sculta=False)
    assert bp["axis_normalized"] == "y_up_to_z_up"
    assert bp["z_bands"]["z_bottom"] == pytest.approx(55.2, abs=0.05)
    assert bp["z_bands"]["z_top"] == pytest.approx(60.2, abs=0.05)
    assert len(bp["slabs"]) >= 1
    assert len(bp["walls"]) >= 50
    assert len(bp["material_slots"]) >= 20
