"""Building-Agnostic Engine V3 Zero-Coplanar + Convex-Quad Polish CLI.

Reusable across CHTM, MAIN, EDS, PC 5, and Multica UCBU V3 engine agents to
polish Output 1 (A: Mapping Mode / full floor under walls) and Output 2
(B: Unity 3D model) BEFORE atomic promotion via `tools/promote_floor.py` and
Output 3 (C: Combined Building) via `tools/build_combined_building_v3.py`.

Reuses the hardened V5 Engine V3 passes from `fix_chtm_zero_coplanar_and_edges.py`:
  1. `_triangulate_all_for_clean` (expose half-tris before Rule P/K).
  2. `_clean_zero_dist_opp_pairs_and_slivers` (Rule P manifold patch delete +
     collinear sliver elim w/ fan-split & OE-guarded poke + local-collision-tested Rule K).
  3. `pass3_safe_convex_quads` (strictly convex join_triangles + `_split_quads_at_max_angle`
     for ~180 deg collinear quads + bit-exact float32 triangulated feedback loop).
  4. Strict GLB verification via `promote_floor.canonical_5pt_bvh_glb()`.

Usage (Blender 5.1 headless, always with --factory-startup --python-exit-code 1):
  blender -b --factory-startup --python-exit-code 1 \
    --python tools/v3_zero_coplanar_polish.py -- \
    --building MAIN --gold-root "E:/.../MAIN_ORGANIZED_GOLD_OUTPUT" \
    --stage-dir "D:/.../main_zero_v5" --floors 4F,5F --strict
"""

import argparse
import json
import pathlib
import sys
import traceback

import bmesh
import bpy

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fix_chtm_zero_coplanar_and_edges as zc
import promote_floor as pf


def parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1 :] if "--" in argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--building", required=True, help="Building code, e.g. CHTM, MAIN, EDS")
    ap.add_argument("--gold-root", default="", help="Organized gold output root directory (optional when --in-dir is set)")
    ap.add_argument("--in-dir", default="", help="Optional flat input staging dir containing Floor_<FL>/<BLD>_<FL>_{A_FULL_FLOOR,B_3D_MODEL}.blend")
    ap.add_argument("--stage-dir", required=True, help="Isolated staging output directory")
    ap.add_argument("--floors", required=True, help="Comma-separated floor codes, e.g. 4F,5F,6F")
    ap.add_argument("--strict", action="store_true", help="Fail if GLB is not 0/0/0/0")
    ap.add_argument("--max-iters", type=int, default=6, help="Max Rule K iterations per variant")
    return ap.parse_args(argv)


def _export_selected(obj, out_blend):
    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    bpy.ops.object.select_all(action="DESELECT")
    for o in bpy.data.objects:
        if o.type == "MESH":
            o.select_set(True)
    bpy.context.view_layer.objects.active = obj
    out_fbx = out_blend.with_suffix(".fbx")
    out_glb = out_blend.with_suffix(".glb")
    bpy.ops.export_scene.fbx(
        filepath=str(out_fbx),
        use_selection=True,
        apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z",
        axis_up="Y",
        bake_space_transform=False,
        mesh_smooth_type="OFF",
    )
    bpy.ops.export_scene.gltf(
        filepath=str(out_glb),
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_materials="EXPORT",
    )
    return out_glb


def process_variant(blend_path, out_blend, bld, fl, is_a, max_iters=6, strict=False):
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    main_objs = [o for o in bpy.data.objects if o.type == "MESH" and "Flooring_UnderWalls" not in o.name]
    if not main_objs:
        raise RuntimeError(f"No primary building mesh found in {blend_path}")
    obj = main_objs[0]

    rep = {"building": bld, "floor": fl, "variant": "A" if is_a else "B"}
    rep["tri_all"] = zc._triangulate_all_for_clean(obj)
    rep["pass2_rules"] = zc._clean_zero_dist_opp_pairs_and_slivers(obj, max_iters=max_iters)
    rep["pass3_quads"] = zc.pass3_safe_convex_quads(obj)

    out_glb = _export_selected(obj, out_blend)
    if not is_a:
        bvh_res = pf.canonical_5pt_bvh_glb(out_glb)
        rep["glb_5pt_bvh"] = bvh_res
        if strict and (
            bvh_res["open_edges"] != 0
            or bvh_res["zero_area"] != 0
            or bvh_res["same_dir"] != 0
            or bvh_res["opp_dir"] != 0
        ):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.ops.import_scene.gltf(filepath=str(out_glb))
            objs = [o for o in bpy.data.objects if o.type == "MESH"]
            if objs:
                bm_dbg = bmesh.new()
                for o in objs:
                    tmp = bmesh.new()
                    tmp.from_mesh(o.data)
                    bmesh.ops.transform(tmp, matrix=o.matrix_world, verts=tmp.verts)
                    tmp.to_mesh(o.data)
                    tmp.free()
                    bm_dbg.from_mesh(o.data)
                bmesh.ops.remove_doubles(bm_dbg, verts=bm_dbg.verts, dist=5e-4)
                for h in zc._find_5pt_hits(bm_dbg)[:25]:
                    fi, gi, kind, dp, area, garea, c, n = h
                    print(
                        f"REM_HIT {bld}_{fl}: fi={fi} gi={gi} {kind} dp={dp*1000:.2f}mm "
                        f"area={area:.5f} garea={garea:.5f} c=({c.x:.3f},{c.y:.3f},{c.z:.3f}) "
                        f"n=({n.x:.3f},{n.y:.3f},{n.z:.3f})"
                    )
                bm_dbg.free()
            raise RuntimeError(f"STRICT 0/0 FAIL {bld}_{fl} B: {bvh_res}")
    return rep


def main():
    args = parse_args()
    bld = args.building.strip().upper()
    if not args.in_dir and not args.gold_root:
        raise RuntimeError("Either --gold-root or --in-dir must be provided")
    gold_root = pathlib.Path(args.gold_root) if args.gold_root else None
    in_dir = pathlib.Path(args.in_dir) if args.in_dir else None
    stage_dir = pathlib.Path(args.stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)
    floors = [f.strip() for f in args.floors.split(",") if f.strip()]

    results = []
    for fl in floors:
        if in_dir is not None:
            src_a = in_dir / f"Floor_{fl}" / f"{bld}_{fl}_A_FULL_FLOOR.blend"
            src_b = in_dir / f"Floor_{fl}" / f"{bld}_{fl}_B_3D_MODEL.blend"
        else:
            src_a = gold_root / "A_WITH_FULL_FLOOR_UNDER_WALLS" / f"Floor_{fl}" / f"{bld}_{fl}_A_FULL_FLOOR.blend"
            src_b = gold_root / "B_3D_MODEL_ONLY" / f"Floor_{fl}" / f"{bld}_{fl}_B_3D_MODEL.blend"
        dst_a = stage_dir / f"Floor_{fl}" / f"{bld}_{fl}_A_FULL_FLOOR.blend"
        dst_b = stage_dir / f"Floor_{fl}" / f"{bld}_{fl}_B_3D_MODEL.blend"
        ra = process_variant(src_a, dst_a, bld, fl, True, max_iters=args.max_iters, strict=False)
        rb = process_variant(src_b, dst_b, bld, fl, False, max_iters=args.max_iters, strict=args.strict)
        results.extend([ra, rb])
        print(f"V3_ZERO_DONE {bld}_{fl} B: {json.dumps(rb)}")
        print(f"V3_ZERO_DONE {bld}_{fl} A: {json.dumps(ra)}")

    report_path = stage_dir / f"v3_zero_report_{bld}_{'_'.join(floors)}.json"
    report_path.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
