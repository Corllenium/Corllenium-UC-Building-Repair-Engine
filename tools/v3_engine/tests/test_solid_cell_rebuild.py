"""Unit tests for Engine V3 Step 1: Planar-Region SOLID <-> AIR Cell Rebuild."""
from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

from tools.v3_engine.solid_rebuilder import solid_cell_rebuild as scr


def test_zero_sculta_and_zero_dissolve_limit_in_solid_cell_rebuild():
    src = Path(scr.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "sculta" not in alias.name.lower()
        elif isinstance(node, ast.ImportFrom):
            assert "sculta" not in (node.module or "").lower()
        elif isinstance(node, ast.Attribute):
            assert node.attr != "dissolve_limit"
    # Also ensure embedded Blender worker source contains zero dissolve_limit calls
    worker_src = scr._blender_write_solid_blend_worker_source()
    assert "dissolve_limit" not in worker_src


def test_solid_cell_step1_refuses_protected_read_only_output(tmp_path: Path):
    src = tmp_path / "src.obj"
    src.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="protected read-only path"):
        scr.run_solid_cell_step1(
            src,
            r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\bad_solid_cell",
            verify=False,
        )


def test_merge_coplanar_planar_regions_collapses_subdivided_wall():
    # A 4x2 wall on y=0 subdivided into 4 triangles -> 1 clean merged 2D region of 8.0 m^2
    verts = np.array(
        [
            [0.0, 0.0, 0.0],
            [2.0, 0.0, 0.0],
            [4.0, 0.0, 0.0],
            [0.0, 0.0, 2.0],
            [2.0, 0.0, 2.0],
            [4.0, 0.0, 2.0],
        ],
        dtype=np.float64,
    )
    tris = np.array([[0, 1, 4], [0, 4, 3], [1, 2, 5], [1, 5, 4]], dtype=np.int64)
    mats = np.array([0, 0, 1, 1], dtype=np.int64)
    norms = np.tile(np.array([0.0, -1.0, 0.0]), (4, 1))
    areas = np.full(4, 2.0, dtype=np.float64)

    regions = scr.merge_coplanar_planar_regions(verts, tris, mats, norms, areas)
    assert len(regions) == 1
    assert regions[0]["is_axis_aligned"] is True
    assert abs(regions[0]["area_m2"] - 8.0) < 1e-6
    assert set(regions[0]["mat_geoms_2d"].keys()) == {0, 1}


def _box_payload(ox: float, oy: float, oz: float, sx: float, sy: float, sz: float, *, invert: bool = False):
    verts = [
        [ox, oy, oz],
        [ox + sx, oy, oz],
        [ox + sx, oy + sy, oz],
        [ox, oy + sy, oz],
        [ox, oy, oz + sz],
        [ox + sx, oy, oz + sz],
        [ox + sx, oy + sy, oz + sz],
        [ox, oy + sy, oz + sz],
    ]
    quads = [
        (0, 3, 2, 1),  # -Z
        (4, 5, 6, 7),  # +Z
        (0, 1, 5, 4),  # -Y
        (1, 2, 6, 5),  # +X
        (2, 3, 7, 6),  # +Y
        (3, 0, 4, 7),  # -X
    ]
    faces = []
    for a, b, c, d in quads:
        if invert:
            a, b, c, d = a, d, c, b
        faces.append({"v": [a, b, c], "m": 0, "uv": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]})
        faces.append({"v": [a, c, d], "m": 0, "uv": [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]]})
    return verts, faces


def test_rebuild_solid_cell_boundary_closes_hollow_cavity_and_open_edges():
    # Outer 6x6x4 solid room shell + sealed 2x2x2 hollow buried cavity inside it!
    # Also remove 1 top triangle from outer box to simulate an open edge in raw input.
    v_out, f_out = _box_payload(-100.0, -500.0, 10.0, 6.0, 6.0, 4.0, invert=False)
    v_cav, f_cav = _box_payload(-98.0, -498.0, 11.0, 2.0, 2.0, 2.0, invert=True)
    off = len(v_out)
    verts = v_out + v_cav
    # Drop 1 triangle of top cap to create open edges in source
    faces_raw = f_out[:-1] + [{"v": [i + off for i in f["v"]], "m": 0, "uv": f["uv"]} for f in f_cav]
    # Cleaned visible surface (outer shell with open cap)
    cleaned = {"materials": ["Mat_Wall"], "verts": v_out, "faces": f_out[:-1]}
    raw = {"materials": ["Mat_Wall"], "verts": verts, "faces": faces_raw}

    res = scr.rebuild_solid_cell_boundary(raw, cleaned)
    st = res["stats"]
    assert st["open_edges_step1"] == 0
    assert st["non_manifold_edges_step1"] == 0
    assert st["buried_tris_step1"] == 0
    assert st["final_tris"] > 0
    assert st["immutable_ext_air_cells"] >= 0


def test_compute_views26_air_visibility_separates_exterior_from_enclosed_interior():
    # Closed 4x4x4 box centered at origin: exterior point sees VIEWS_26 cameras, interior center sees 0
    verts, faces = _box_payload(-2.0, -2.0, -2.0, 4.0, 4.0, 4.0, invert=False)
    v_arr = np.asarray(verts, dtype=np.float64)
    tris = np.asarray([f["v"] for f in faces], dtype=np.int64)
    rc = scr.EmbreeCaster(v_arr, tris)
    pts = np.array([[0.0, 0.0, 0.0], [5.0, 0.0, 0.0], [0.0, -4.0, 0.0]], dtype=np.float64)
    vis = scr.compute_views26_air_visibility(pts, rc)
    assert int(vis[0]) == 0
    assert int(vis[1]) > 0
    assert int(vis[2]) > 0


def test_step2_planar_cdt_material_seam_and_affine_uv_lock_live_blender(tmp_path: Path):
    """Milestone C live Blender 5.1 test: multi-material box at UC coords (-65, -615, 55)
    must rebuild watertight convex quads with material seam preserved and affine UVs locked."""
    ox, oy, oz = -65.0, -615.0, 55.0
    # 4x2x2 box where front wall (y=oy) splits into Mat_A (x in [0,2]) and Mat_B (x in [2,4])
    obj_lines = [
        f"v {ox} {oy} {oz}",
        f"v {ox+2} {oy} {oz}",
        f"v {ox+4} {oy} {oz}",
        f"v {ox+4} {oy+2} {oz}",
        f"v {ox} {oy+2} {oz}",
        f"v {ox} {oy} {oz+2}",
        f"v {ox+2} {oy} {oz+2}",
        f"v {ox+4} {oy} {oz+2}",
        f"v {ox+4} {oy+2} {oz+2}",
        f"v {ox} {oy+2} {oz+2}",
        "vt 0.0 0.0",
        "vt 0.5 0.0",
        "vt 1.0 0.0",
        "vt 1.0 1.0",
        "vt 0.5 1.0",
        "vt 0.0 1.0",
        "usemtl Mat_A",
        # Front left (Mat_A)
        "f 1/1 2/2 7/5", "f 1/1 7/5 6/6",
        # Bottom, top, back, left, right (Mat_A)
        "f 1/1 5/6 4/4", "f 1/1 4/4 3/3",
        "f 6/1 8/3 9/4", "f 6/1 9/4 10/6",
        "f 4/1 5/3 10/4", "f 4/1 10/4 9/6",
        "f 5/1 1/3 6/4", "f 5/1 6/4 10/6",
        "f 3/1 4/3 9/4", "f 3/1 9/4 8/6",
        "usemtl Mat_B",
        # Front right (Mat_B)
        "f 2/2 3/3 8/4", "f 2/2 8/4 7/5",
    ]
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    src_obj = src_dir / "uc_multimat_box.obj"
    src_obj.write_text("\n".join(obj_lines) + "\n", encoding="utf-8")
    out_dir = tmp_path / "out_step2"
    # Pre-seed clean Embree cache for this already-closed synthetic box so the test runs in ~3s
    raw_box = scr.dp.load_obj_with_uvs_and_mtl(src_obj)
    emb_cache = tmp_path / "box_embree.json"
    emb_cache.write_text(scr.json.dumps({"cleaned": raw_box, "stats": {"synthetic": True}}), encoding="utf-8")

    res = scr.run_solid_cell_step1(
        src_obj,
        out_dir,
        floor_id="UC_MM_BOX",
        embree_cache_json=emb_cache,
        enable_step2_cdt=True,
        verify=False,
        qa_views=0,
    )
    br = res["blender_write_report"]
    assert br["open_edges"] == 0
    assert br["non_manifold_edges"] == 0
    assert br["non_manifold_verts"] == 0
    assert br["ngon_count"] == 0
    assert br["mesh_validate_clean"] is True
    assert br["step2_stats"]["uv_affine_locked"] > 0
    assert Path(res["out_blend"]).is_file()


def test_extract_clean_planar_seams_flat_cap_linemerge():
    """Milestone D1 unit test: adjacent baseboard/wall material strips merge into one clean
    deduplicated seam line with zero parallel double lines and zero 5mm end-stub protrusions."""
    # Bottom strip (mat 0): x in [0, 4], y in [0, 0.5], split into 2 rectangles
    # Top strip (mat 1): x in [0, 4], y in [0.5, 2.0], split into 2 rectangles
    tri_entries = [
        {"p": [[0.0, 0.0], [2.0, 0.0], [2.0, 0.5]], "m": 0},
        {"p": [[0.0, 0.0], [2.0, 0.5], [0.0, 0.5]], "m": 0},
        {"p": [[2.0, 0.0], [4.0, 0.0], [4.0, 0.5]], "m": 0},
        {"p": [[2.0, 0.0], [4.0, 0.5], [2.0, 0.5]], "m": 0},
        {"p": [[0.0, 0.5], [2.0, 0.5], [2.0, 2.0]], "m": 1},
        {"p": [[0.0, 0.5], [2.0, 2.0], [0.0, 2.0]], "m": 1},
        {"p": [[2.0, 0.5], [4.0, 0.5], [4.0, 2.0]], "m": 1},
        {"p": [[2.0, 0.5], [4.0, 2.0], [2.0, 2.0]], "m": 1},
    ]
    seams = scr.extract_clean_planar_seams(tri_entries)
    assert len(seams) == 1
    x0, y0, x1, y1 = seams[0]
    assert abs(y0 - 0.5) < 1e-4 and abs(y1 - 0.5) < 1e-4
    assert abs(min(x0, x1) - 0.0) < 1e-4 and abs(max(x0, x1) - 4.0) < 1e-4


def test_build_oriented_plane_tables_separates_opposite_normals():
    """Milestone D1 unit test: +Z floor and -Z ceiling within 2mm must land in separate
    oriented plane buckets (`O:0,0,100,*` vs `O:0,0,-100,*`) without cross-contaminating."""
    import numpy as np

    payload = {
        "materials": ["FloorMat", "CeilMat"],
        "verts": [
            [0.0, 0.0, 0.0],
            [2.0, 0.0, 0.0],
            [2.0, 2.0, 0.0],
            [0.0, 2.0, 0.0],
            [0.0, 0.0, 0.001],
            [2.0, 0.0, 0.001],
            [2.0, 2.0, 0.001],
            [0.0, 2.0, 0.001],
        ],
        "faces": [
            # +Z floor (FloorMat = 0)
            {"v": [4, 5, 6], "m": 0},
            {"v": [4, 6, 7], "m": 0},
            # -Z ceiling 1mm below (CeilMat = 1)
            {"v": [0, 2, 1], "m": 1},
            {"v": [0, 3, 2], "m": 1},
        ],
    }
    tables = scr.build_oriented_plane_tables_from_payload(payload, payload, np.zeros(3))
    pos_keys = [k for k in tables if k.startswith("O:0,0,100,")]
    neg_keys = [k for k in tables if k.startswith("O:0,0,-100,")]
    assert len(pos_keys) == 1 and len(neg_keys) == 1
    assert {tr["m"] for tr in tables[pos_keys[0]]["tris"]} == {0}
    assert {tr["m"] for tr in tables[neg_keys[0]]["tris"]} == {1}


def test_deduplicate_oblique_regions_snaps_within_4mm():
    """Milestone D2 unit test: oblique stair-ramp planes separated by 1.6mm snap onto
    the area-dominant plane globally across grid cells to eliminate ramp flicker."""
    import numpy as np

    n = np.array([0.0, -0.303, 0.953], dtype=np.float64)
    n = n / np.linalg.norm(n)
    regs = [
        {"normal": n.copy(), "d": 1.0000, "area": 10.0},
        {"normal": n.copy(), "d": 1.0016, "area": 1.5},
        {"normal": (-n).copy(), "d": -1.0014, "area": 0.8},
        {"normal": n.copy(), "d": 1.0500, "area": 5.0},
    ]
    out = scr._deduplicate_oblique_regions(regs, normal_cos=0.999, plane_tol=0.004)
    assert abs(out[1]["d"] - 1.0000) < 1e-9
    assert abs(out[2]["d"] + 1.0000) < 1e-9
    assert abs(out[3]["d"] - 1.0500) < 1e-9


def test_v26_front_hull_protection_blocks_sky_and_allows_interior():
    """Milestone D2 unit test: `_pts_protrude_v26` protects points outside a cube's 26-view
    visual hull while permitting points strictly inside the cube (guaranteed grown_px == 0)."""
    import numpy as np

    # Closed 4x4x4 cube centered at origin
    verts = np.array(
        [
            [-2, -2, -2], [2, -2, -2], [2, 2, -2], [-2, 2, -2],
            [-2, -2, 2], [2, -2, 2], [2, 2, 2], [-2, 2, 2],
        ],
        dtype=np.float64,
    )
    tris = np.array(
        [
            [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
            [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
            [1, 2, 6], [1, 6, 5], [3, 0, 4], [3, 4, 7],
        ],
        dtype=np.int64,
    )
    centre_m, bufs = scr._render_v26_raw_buffers(verts, tris, size=(120, 80))
    pts = np.array(
        [
            [0.0, 0.0, 0.0],    # strictly interior -> NOT protected
            [0.5, -0.5, 0.5],   # strictly interior -> NOT protected
            [3.0, 0.0, 0.0],    # outside in sky -> PROTECTED
            [0.0, 0.0, 2.5],    # protruding above top -> PROTECTED
        ],
        dtype=np.float64,
    )
    prot = scr._pts_protrude_v26(pts, np.zeros(3), centre_m, bufs, depth_margin_in=0.12)
    assert list(prot) == [False, False, True, True]


def test_thin_sheet_oblique_backing_injects_4cm_solid_slab_watertight():
    """Milestone D3 unit test: a 0-thickness BOTH_AIR oblique parapet wing attached to a room
    box must be backed by a watertight 0.04m parallel solid slab (`open_edges == 0`,
    `non_manifold == 0`, `ob_thin_backing_regions >= 1`, zero missing exterior holes)."""
    v_box, f_box = _box_payload(0.0, 0.0, 0.0, 4.0, 4.0, 3.0, invert=False)
    # Single-sided oblique wing extending from (4, 0, 0) to (6, 2, 1) with normal ~ (+0.707, -0.707, 0)
    off = len(v_box)
    v_wing = [
        [4.0, 0.0, 0.0],
        [6.0, 2.0, 0.0],
        [6.0, 2.0, 1.0],
        [4.0, 0.0, 1.0],
    ]
    f_wing = [
        {"v": [off + 0, off + 1, off + 2], "m": 0, "uv": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]},
        {"v": [off + 0, off + 2, off + 3], "m": 0, "uv": [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]]},
    ]
    payload = {"materials": ["Mat_Wall"], "verts": v_box + v_wing, "faces": f_box + f_wing}
    res = scr.rebuild_solid_cell_boundary(payload, payload)
    st = res["stats"]
    assert st["open_edges_step1"] == 0
    assert st["non_manifold_edges_step1"] == 0
    assert st["ob_thin_backing_regions"] >= 1
    assert st["oblique_sub_polys_solid"] >= 1
    # Ensure rebuilt mesh covers the oblique wing (max x extends past 5.5m) with 0 open edges
    out_v = np.asarray(res["payload"]["verts"], dtype=np.float64)
    assert float(out_v[:, 0].max()) > 5.5


def test_step2_tj_monotonic_guard_and_bvert_fallback_present():
    """Milestone D3 unit test: Step 2 worker enforces strict TJ monotonicity on micro-collapse,
    dissolve_degenerate, and edge flips, and runs `_per_face_seam_fallback` on `seam_skip_bvert`."""
    worker_src = scr._blender_step2_cdt_uv_worker_source()
    assert "def _count_bm_tjunctions(" in worker_src
    assert "tj_mc <= tj_2d0" in worker_src
    assert "tj_dd <= tj_2d0" in worker_src
    assert "tj_fl <= tj_pre_fl" in worker_src
    assert "if cdt_res is None:\n            if _per_face_seam_fallback(" in worker_src

