"""Integration tests for Unified Zero-Error Engine V3 (`unified_zero_error_v3.py`)."""

from __future__ import annotations

import pathlib

import pytest

from tools.v3_engine.solid_rebuilder import unified_zero_error_v3 as uv3
from tools.v3_engine.tests.test_verify_zero_error import _write_tiny_png


def test_unified_zero_error_synthetic_floor_with_detail_and_scoped_materials(tmp_path: pathlib.Path):
    """End-to-end synthetic Blender 5.1 test: closed structure room + wooden railing post + isolated materials."""
    src_dir = tmp_path / "src"
    tex_dir = src_dir / "textures"
    tex_dir.mkdir(parents=True)
    _write_tiny_png(tex_dir / "wall.png", (210, 210, 210))
    _write_tiny_png(tex_dir / "wood.png", (140, 80, 40))

    mtl = src_dir / "unit.mtl"
    mtl.write_text(
        "newmtl Mat_Wall\nKd 0.8 0.8 0.8\nmap_Kd textures/wall.png\n"
        "newmtl Mat_Wood_Railing\nKd 0.5 0.3 0.15\nmap_Kd textures/wood.png\n",
        encoding="utf-8",
    )

    lines = ["mtllib unit.mtl"]
    verts = []
    faces_lines = []

    def add_box(ox, oy, oz, sx, sy, sz, mat):
        base = len(verts)
        for z in (oz, oz + sz):
            for y in (oy, oy + sy):
                for x in (ox, ox + sx):
                    verts.append((x, y, z))
        quads = [
            (0, 2, 3, 1),
            (4, 5, 7, 6),
            (0, 1, 5, 4),
            (1, 3, 7, 5),
            (3, 2, 6, 7),
            (2, 0, 4, 6),
        ]
        faces_lines.append(f"usemtl {mat}")
        for a, b, c, d in quads:
            faces_lines.append(f"f {base+a+1}/1 {base+b+1}/2 {base+c+1}/3")
            faces_lines.append(f"f {base+a+1}/1 {base+c+1}/3 {base+d+1}/4")

    # Closed structural slab + closed railing post on top
    add_box(0.0, 0.0, 0.0, 4.0, 4.0, 0.2, "Mat_Wall")
    add_box(1.0, 1.0, 0.2, 0.05, 0.05, 0.9, "Mat_Wood_Railing")

    for x, y, z in verts:
        lines.append(f"v {x} {y} {z}")
    lines.extend(["vt 0 0", "vt 1 0", "vt 1 1", "vt 0 1"])
    lines.extend(faces_lines)

    obj = src_dir / "UNIT_FLOOR_4F.obj"
    obj.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_dir = tmp_path / "out"
    res = uv3.run_unified_zero_error_floor(
        obj,
        out_dir,
        floor_id="UNIT_FLOOR_4F",
        rag_db_path=tmp_path / "rag.sqlite",
        verify=True,
        qa_views=0,
    )
    assert res["grouping_audit"]["passed"] is True
    scoped_slots = [
        line for line in (out_dir / "UNIT_FLOOR_4F.unified.blueprint.json").read_text(encoding="utf-8").splitlines()
        if "Railings" in line
    ]
    assert scoped_slots, "Expected isolated Railings material slot in unified blueprint"
    assert res["blender_report"]["open_edges"] == 0
    assert res["blender_report"]["non_manifold_edges"] == 0
    assert res["blender_report"]["mesh_validate_clean"] is True
    assert res["blender_report"]["packed_images"] == 2
    s4 = res["stage4_report"]
    assert s4 is not None
    assert s4["metrics"]["open_edges"] == 0
    assert s4["metrics"]["non_manifold"] == 0
    assert s4["metrics"]["buried_cavity_trash"] == 0
    assert s4["metrics"]["reversed_normals"] == 0
    assert s4["solid_zero_error_hard_gate"]["passed"] is True
    check_md = out_dir / "check.md"
    assert check_md.is_file()
    assert check_md.read_text(encoding="utf-8").splitlines()[0] == "pass"


@pytest.fixture(scope="module")
def quad_merge_cases(tmp_path_factory):
    import json
    import subprocess
    folder = tmp_path_factory.mktemp("affine_quad_merge")
    source = folder / "worker_source.py"
    source.write_text(uv3._blender_unified_worker_source(), encoding="utf-8")
    output = folder / "results.json"
    script = folder / "check_merge.py"
    script.write_text(r'''
import ast
import bmesh
import collections
import json
import math
import pathlib
import sys
from mathutils import Vector
sys.path.insert(0, sys.argv[-3])
import manifold_planar_remesh as mpr
source = pathlib.Path(sys.argv[-2]).read_text(encoding="utf-8")
module = ast.parse(source)
exec(compile(ast.Module(body=[n for n in module.body if isinstance(n, ast.FunctionDef)], type_ignores=[]), "worker", "exec"))
results = {}
for case in ("affine", "discontinuous", "integer_offset", "non_affine", "material", "crease", "concave"):
    bm = bmesh.new()
    uv_l = bm.loops.layers.uv.new("UVMap")
    coords = [(0,0,0), (1,0,0), (1,1,0), (0,1,0)]
    if case == "crease":
        coords[3] = (0,1,.001)
    if case == "concave":
        coords[3] = (.6,.4,0)
    verts = [bm.verts.new(p) for p in coords]
    for fi, ids in enumerate(((0,1,2), (0,2,3))):
        f = bm.faces.new([verts[i] for i in ids])
        f.material_index = int(case == "material" and fi == 1)
        for lp, vi in zip(f.loops, ids):
            x,y,_ = coords[vi]
            u,v = 2*x+.3*y+.1, -.2*x+3*y+.4
            if fi == 1 and case in ("discontinuous", "integer_offset"):
                u += .25 if case == "discontinuous" else 1.
            if fi == 1 and vi == 3 and case == "non_affine":
                v += .75
            lp[uv_l].uv = (u,v)
    before = sorted(tuple(v.co) for v in bm.verts)
    def face_data():
        return sorted((f.material_index, sorted((tuple(lp.vert.co), tuple(lp[uv_l].uv)) for lp in f.loops)) for f in bm.faces)
    uv_before = face_data()
    merged = _uv_safe_quad_merge(bm, uv_l)
    after = sorted(tuple(v.co) for v in bm.verts)
    results[case] = {"merged": merged, "faces": len(bm.faces), "positions_exact": before == after,
                     "uv_unchanged": uv_before == face_data(),
                     "max_bbox_delta_m": max(abs(min(p[a] for p in before)-min(p[a] for p in after)) for a in range(3))}
    if case == "affine":
        results[case]["uv_affine_error"] = max(max(abs(lp[uv_l].uv.x-(2*lp.vert.co.x+.3*lp.vert.co.y+.1)),
            abs(lp[uv_l].uv.y-(-.2*lp.vert.co.x+3*lp.vert.co.y+.4))) for f in bm.faces for lp in f.loops)
    bm.free()
for case in ("world_offset", "world_offset_crease", "world_offset_small_crease", "tri_quad", "quad_quad", "quad_non_affine", "protected_midpoint", "shallow_convex", "near_collinear_boundary"):
    bm = bmesh.new()
    uv_l = bm.loops.layers.uv.new("UVMap")
    if case.startswith("world_offset"):
        origin = (50.123, -31.234, 12.345)
        u, v = (.731, .283, .197), (.179, .953, .431)
        coords = [Vector(tuple(origin[a]+s*u[a]+t*v[a] for a in range(3)))
                  for s,t in ((0,0),(1,0),(1,1),(0,1))]
        if case in ("world_offset_crease", "world_offset_small_crease"):
            height = .001 if case == "world_offset_crease" else 2e-5
            coords[3] += Vector(u).cross(Vector(v)).normalized() * height
        rings = ((0,1,2), (0,2,3))
    elif case == "shallow_convex":
        coords = [(0,0,0), (1,-.005,0), (2,0,0), (1,1,0)]
        rings = ((0,1,3), (1,2,3))
    elif case in ("tri_quad", "near_collinear_boundary"):
        coords = [(0,0,0), (1,0,0), (2,0,0), (2,1,0), (0,1,0)]
        rings = ((0,1,4), (1,2,3,4))
        if case == "near_collinear_boundary":
            coords[1] = (1,-2e-5,0)
    else:
        coords = [(0,0,0), (1,0,0), (2,0,0), (2,1,0), (1,1,0), (0,1,0)]
        rings = ((0,1,4,5), (1,2,3,4))
        if case == "protected_midpoint":
            coords.append((1,0,-1))
            rings += ((1,0,6),)
    verts = [bm.verts.new(p) for p in coords]
    for fi, ids in enumerate(rings):
        f = bm.faces.new([verts[i] for i in ids])
        f.material_index = int(fi == 2)
        for lp, vi in zip(f.loops, ids):
            x,y = float(lp.vert.co.x)-float(verts[0].co.x), float(lp.vert.co.y)-float(verts[0].co.y)
            uv = (x*.25+y*.125, y*.25-x*.125)
            if case == "quad_non_affine" and vi == 5:
                uv = (uv[0]+.25, uv[1])
            lp[uv_l].uv = uv
    bm.normal_update()
    plane_error = max(abs((v.co-verts[0].co).dot(next(iter(bm.faces)).normal)) for v in verts)
    before = {tuple(v.co) for v in bm.verts}
    uv_before = {(tuple(lp.vert.co), tuple(lp[uv_l].uv)) for f in bm.faces for lp in f.loops}
    area_before = sum(f.calc_area() for f in bm.faces)
    merged = _uv_safe_quad_merge(bm, uv_l)
    after = {tuple(v.co) for v in bm.verts}
    results[case] = {"merged": merged, "faces": len(bm.faces), "vertices": len(bm.verts),
        "no_moved_vertices": after <= before, "positions_exact": after == before,
        "uv_preserved": all((tuple(lp.vert.co), tuple(lp[uv_l].uv)) in uv_before for f in bm.faces for lp in f.loops),
        "area_delta": abs(sum(f.calc_area() for f in bm.faces)-area_before), "plane_error": plane_error}
    bm.free()
pathlib.Path(sys.argv[-1]).write_text(json.dumps(results), encoding="utf-8")
''', encoding="utf-8")
    proc = subprocess.run([str(uv3.bsg.find_blender_bin(None)), "--background", "--factory-startup",
                           "--python-exit-code", "1", "--python", str(script), "--",
                           str(pathlib.Path(uv3.__file__).parent), str(source), str(output)],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(output.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", ["discontinuous", "integer_offset", "non_affine", "material", "crease", "concave"])
def test_quad_merge_rejects_changed_uv_maps_material_or_geometry(quad_merge_cases, case):
    result = quad_merge_cases[case]
    assert result["merged"] == 0
    assert result["faces"] == 2
    assert result["uv_unchanged"]
    assert result["positions_exact"]
    assert result["max_bbox_delta_m"] == 0


def test_quad_merge_removes_only_affine_same_material_diagonal(quad_merge_cases):
    result = quad_merge_cases["affine"]
    assert result["merged"] == 1
    assert result["faces"] == 1
    assert result["positions_exact"]
    assert result["max_bbox_delta_m"] <= .002
    assert result["uv_affine_error"] < 1e-6


def test_quad_merge_accepts_float32_world_offset_plane(quad_merge_cases):
    result = quad_merge_cases["world_offset"]
    assert result["plane_error"] > 1e-7
    assert result["merged"] == 1
    assert result["faces"] == 1
    assert result["positions_exact"]
    assert result["uv_preserved"]
    assert result["area_delta"] < 1e-5


@pytest.mark.parametrize("case", ["tri_quad", "quad_quad"])
def test_quad_merge_removes_only_unowned_collinear_midpoints(quad_merge_cases, case):
    result = quad_merge_cases[case]
    assert result["merged"] == 1
    assert result["faces"] == 1
    assert result["vertices"] == 4
    assert result["no_moved_vertices"]
    assert result["uv_preserved"]
    assert result["area_delta"] == 0


@pytest.mark.parametrize("case", ["world_offset_crease", "world_offset_small_crease", "quad_non_affine", "protected_midpoint"])
def test_quad_merge_preserves_crease_non_affine_quad_and_neighbor_contacts(quad_merge_cases, case):
    result = quad_merge_cases[case]
    assert result["merged"] == 0
    assert result["positions_exact"]
    assert result["uv_preserved"]


def test_quad_merge_accepts_shallow_convex_corner_without_simplifying(quad_merge_cases):
    result = quad_merge_cases["shallow_convex"]
    assert result["merged"] == 1
    assert result["faces"] == 1
    assert result["positions_exact"]
    assert result["uv_preserved"]
    assert result["area_delta"] < 1e-6


def test_quad_merge_preserves_near_collinear_boundary_area(quad_merge_cases):
    result = quad_merge_cases["near_collinear_boundary"]
    assert result["merged"] == 0
    assert result["positions_exact"]
    assert result["area_delta"] == 0
    assert result["uv_preserved"]
