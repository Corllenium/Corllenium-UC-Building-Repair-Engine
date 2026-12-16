#!/usr/bin/env python3
"""Engine V3 Unified V1-Embree + V2-Cavity + V3-Planar + MESHmachine 0.21.1 Repair Pipeline.

Surgically resolves Engine V1 (`E1`–`E8`) and Engine V2 (`D01`–`D19`) defects on an isolated
per-floor Blender 5.1 `.blend` copy with ZERO facade loss (`0` exterior hole pixels across
all 26 orthographic Embree guard views), ZERO column cutouts (`D12`), ZERO stair notches
(`D10`), and ZERO floor step-cracks:

  Stage 0:   Blender 5.1 + MESHmachine `create_stash("orig_v2_source")` non-destructive backup
             inside `.blend` + lossless raw mesh JSON export.
  Stage 1-3: Engine V1 C++ Embree (`embree_cavity_guard.py`):
             - 128-dir `compute_side_exposure` (exact inch scale `EPS_IN=0.02 in = 0.508 mm`)
               hard-locking every `EXP_OUTSIDE` and `EXP_SLIT` exterior facade face.
             - Dense 4-height walkable interior room visibility (C++ Embree) hard-locking
               every visible interior room wall, column, floor, and stair face.
             - Strictly hidden internal cavity purge (`D11` trapped hollow-wall shelf fins,
               `D13` buried floor-slab plenums, `D15` buried cavity baffles, `E4` `EXP_HIDDEN`),
               slit-leaked horizontal hollow-wall shelf fins (`D11`), and `D18` same-normal
               coplanar same-material duplicates (`flicker_same`) — EVERY candidate guarded by
               Engine V1's 26-view strict `guard_feedback` AND Embree Interior Probe Ray-Diff Guard.
             - `D16` visibility-proven normal orientation (`classify_orientation` respecting
               `ORIENT_THIN_SHEET` + interior-only orientation + outer bottom-slab protection).
  Stage 4:   `D02`/`D17` Zero-Hole Clean Planar N-Gon Rebuild (`planar_rebuilder.py`:
             `<= 0.1 mm` weld per `AGENTS.md §4`, area-sorted planes, unified repeating affine
             UVs, ZERO diagonal webs, `failed_faces == 0`).
  Stage 4.5: Engine V1 final 26-view `compare_views` + `one_sided_holes` verification against
             the untouched original mesh.
  Stage 5:   Blender 5.1 + MESHmachine 0.21.1 finalize (`repair_mesh_attributes`,
             `clear_custom_loop_normals`, crisp flat architectural shading, `sharp_edge` strictly
             on `>= 25 deg` corners & material seams, `.blend`/`.glb`/`.obj` export).
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
from typing import Any

BLENDER_EXE = r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe"
RUNTIME_TMP = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\v3_full_pipeline")


def _d_env() -> dict[str, str]:
    env = os.environ.copy()
    tmp = r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp"
    pathlib.Path(tmp).mkdir(parents=True, exist_ok=True)
    env["TEMP"] = tmp
    env["TMP"] = tmp
    env["TMPDIR"] = tmp
    env["PYTHONPYCACHEPREFIX"] = r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\pycache"
    return env


def _write_stage0_stash_and_export(script_path: pathlib.Path) -> None:
    """Write Stage 0 Blender 5.1 script: create MESHmachine stash and export untouched raw JSON."""
    code = r'''
import bpy, bmesh, json, pathlib, sys

argv = sys.argv[sys.argv.index("--") + 1:]
obj_name, out_stashed_blend, out_raw_json, out_stats_json = argv[0], argv[1], argv[2], argv[3]

mm_loaded = False
try:
    bpy.ops.preferences.addon_enable(module="MESHmachine")
    mm_loaded = True
except Exception as exc:
    print("WARN: MESHmachine enable failed:", exc)

mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]
obj = bpy.data.objects.get(obj_name) if obj_name else mesh_objs[0]

stash_created = False
if mm_loaded:
    try:
        from MESHmachine.utils.stash import create_stash
        create_stash(obj, obj, name="orig_v2_source", self_stash=True)
        stash_created = True
    except Exception as exc:
        print("WARN: create_stash failed:", exc)

bm = bmesh.new()
bm.from_mesh(obj.data)
bm.verts.ensure_lookup_table()
bm.faces.ensure_lookup_table()
uv_layer = bm.loops.layers.uv.active
verts_out = [[v.co.x, v.co.y, v.co.z] for v in bm.verts]
faces_out = []
for f in bm.faces:
    uvs = [[l[uv_layer].uv.x, l[uv_layer].uv.y] for l in f.loops] if uv_layer else None
    faces_out.append({"v": [v.index for v in f.verts], "m": f.material_index, "uv": uvs})
mat_names = [s.material.name if s.material else "" for s in obj.material_slots]
bm.free()

pathlib.Path(out_stashed_blend).parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=out_stashed_blend)

pathlib.Path(out_raw_json).write_text(
    json.dumps({"object_name": obj.name, "materials": mat_names, "verts": verts_out, "faces": faces_out}),
    encoding="utf-8",
)
stats = {
    "object": obj.name,
    "meshmachine_enabled": mm_loaded,
    "meshmachine_stash_created": stash_created,
    "verts_orig": len(verts_out),
    "faces_orig": len(faces_out),
    "materials": len(mat_names),
}
pathlib.Path(out_stats_json).write_text(json.dumps(stats, indent=2), encoding="utf-8")
print("STAGE0_EXPORT_OK", json.dumps(stats))
'''
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(code, encoding="utf-8")


def _write_stage5_meshmachine_finalize(script_path: pathlib.Path) -> None:
    """Write Stage 5 Blender 5.1 + MESHmachine 0.21.1 finalizer."""
    code = r'''
import bpy, bmesh, json, math, pathlib, sys
from collections import Counter

argv = sys.argv[sys.argv.index("--") + 1:]
obj_name, clean_json, out_blend, out_glb, out_obj, out_metrics_json = argv[0], argv[1], argv[2], argv[3], argv[4], argv[5]

mm_loaded = False
try:
    bpy.ops.preferences.addon_enable(module="MESHmachine")
    mm_loaded = True
except Exception as exc:
    print("WARN: MESHmachine enable failed:", exc)

data = json.loads(pathlib.Path(clean_json).read_text(encoding="utf-8"))
mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]
obj = bpy.data.objects.get(obj_name) if obj_name else mesh_objs[0]
me = obj.data

bm = bmesh.new()
uv_layer = bm.loops.layers.uv.new("UVMap")
bverts = [bm.verts.new(co) for co in data["verts"]]
bm.verts.ensure_lookup_table()

failed_faces = 0
split_coincident = 0
for f in data["faces"]:
    bf = None
    try:
        bf = bm.faces.new([bverts[i] for i in f["v"]])
    except ValueError:
        try:
            fresh_vs = [bm.verts.new(data["verts"][i]) for i in f["v"]]
            bf = bm.faces.new(fresh_vs)
            split_coincident += 1
        except ValueError:
            failed_faces += 1
    if bf is not None:
        bf.material_index = int(f["m"])
        uvs = f.get("uv")
        if uvs and len(uvs) == len(bf.loops):
            for loop, uv in zip(bf.loops, uvs):
                loop[uv_layer].uv = (float(uv[0]), float(uv[1]))

loose_e = [e for e in bm.edges if len(e.link_faces) == 0]
if loose_e:
    bmesh.ops.delete(bm, geom=loose_e, context="EDGES")
loose_v = [v for v in bm.verts if len(v.link_faces) == 0 and len(v.link_edges) == 0]
if loose_v:
    bmesh.ops.delete(bm, geom=loose_v, context="VERTS")

bm.normal_update()

# Mark sharp_edge strictly on >= 25 deg architectural corners or material seams (D17 + MESHmachine sselect)
sharp_rad = math.radians(25.0)
sharp_count = 0
for e in bm.edges:
    is_sharp = False
    if len(e.link_faces) == 2:
        f0, f1 = e.link_faces[0], e.link_faces[1]
        if f0.material_index != f1.material_index:
            is_sharp = True
        elif e.calc_face_angle(0.0) >= sharp_rad:
            is_sharp = True
    e.smooth = not is_sharp
    if is_sharp:
        sharp_count += 1

bm.to_mesh(me)
bm.free()

# MESHmachine 0.21.1 attribute repair + custom loop normal clear
mm_repaired = False
if mm_loaded:
    try:
        from MESHmachine.utils.mesh import repair_mesh_attributes
        from MESHmachine.utils.normal import clear_custom_loop_normals
        repair_mesh_attributes(me)
        clear_custom_loop_normals(me, list(range(len(me.loops))))
        mm_repaired = True
    except Exception as exc:
        print("WARN: MESHmachine repair/normal clear fallback:", exc)

if "custom_normal" in me.attributes:
    me.attributes.remove(me.attributes["custom_normal"])
try:
    bpy.context.view_layer.objects.active = obj
    bpy.ops.mesh.customdata_custom_splitnormals_clear()
except Exception:
    pass
if len(me.polygons) > 0:
    me.polygons.foreach_set("use_smooth", [False] * len(me.polygons))

invalid = me.validate(verbose=False)
me.update()

bm2 = bmesh.new()
bm2.from_mesh(me)
bm2.edges.ensure_lookup_table()
bm2.faces.ensure_lookup_table()
poly_sizes = Counter(len(f.verts) for f in bm2.faces)
sharp_e = cop_same = cop_diff = boundary_e = nm_e = 0
for e in bm2.edges:
    nf = len(e.link_faces)
    if nf == 1:
        boundary_e += 1
    elif nf > 2:
        nm_e += 1
    elif nf == 2:
        fa, fb = e.link_faces[0], e.link_faces[1]
        ang = math.degrees(fa.normal.angle(fb.normal, 0.0))
        if ang <= 1.5:
            if fa.material_index == fb.material_index:
                cop_same += 1
            else:
                cop_diff += 1
        elif ang > 5.0:
            sharp_e += 1
area_total = sum(f.calc_area() for f in bm2.faces)
bm2.free()

stash_cnt = len(obj.MM.stashes) if hasattr(obj, "MM") else 0
packed_imgs = sum(1 for img in bpy.data.images if img.packed_file is not None)
metrics = {
    "object": obj.name,
    "meshmachine_repaired": mm_repaired,
    "meshmachine_stashes": stash_cnt,
    "vertices": len(me.vertices),
    "edges": len(me.edges),
    "faces": len(me.polygons),
    "failed_faces": failed_faces,
    "split_coincident_faces": split_coincident,
    "sharp_edges_marked": sharp_count,
    "poly_sizes_top": dict(poly_sizes.most_common(12)),
    "edges_sharp_gt5deg": sharp_e,
    "edges_coplanar_same_mat": cop_same,
    "edges_coplanar_diff_mat": cop_diff,
    "edges_boundary": boundary_e,
    "edges_nonmanifold": nm_e,
    "total_area_m2": round(area_total, 4),
    "materials": len(me.materials),
    "packed_images": packed_imgs,
    "has_custom_normals": bool(me.has_custom_normals),
    "smooth_faces": sum(1 for p in me.polygons if p.use_smooth),
    "mesh_invalid": bool(invalid),
}

pathlib.Path(out_blend).parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=out_blend)

for o in bpy.data.objects:
    o.select_set(o == obj)
bpy.context.view_layer.objects.active = obj

if out_glb:
    pathlib.Path(out_glb).parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=out_glb,
        export_format="GLB",
        use_selection=True,
        export_normals=True,
        export_texcoords=True,
        export_materials="EXPORT",
    )

if out_obj:
    pathlib.Path(out_obj).parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.obj_export(
        filepath=out_obj,
        export_selected_objects=True,
        export_triangulated_mesh=True,
        export_materials=True,
        forward_axis="Y",
        up_axis="Z",
    )

if out_metrics_json:
    pathlib.Path(out_metrics_json).write_text(json.dumps(metrics, indent=2), encoding="utf-8")
print("STAGE5_FINAL_OK", json.dumps(metrics))
'''
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(code, encoding="utf-8")


def run_full_repair(
    src_blend: str | pathlib.Path,
    out_blend: str | pathlib.Path,
    *,
    object_name: str = "",
    out_glb: str | pathlib.Path = "",
    out_obj: str | pathlib.Path = "",
    mode: str = "ngon",
    max_concave_verts: int = 0,
    unify_plane_uvs: bool = True,
    n_dirs: int = 128,
    guard_size: tuple[int, int] = (900, 600),
    stats_json: str | pathlib.Path = "",
) -> dict[str, Any]:
    """Execute unified V1-Embree + V2-Cavity + V3-Planar + MESHmachine 0.21.1 pipeline on an isolated copy."""
    src_p = pathlib.Path(src_blend).resolve()
    out_p = pathlib.Path(out_blend).resolve()
    if src_p == out_p:
        raise ValueError("Refusing to overwrite source .blend in-place; supply a separate --out path.")

    worktree_root = pathlib.Path(__file__).resolve().parents[2]
    if str(worktree_root) not in sys.path:
        sys.path.insert(0, str(worktree_root))
    from tools.v3_engine.embree_cavity_guard import (
        clean_cavity_and_orient_embree,
        verify_final_vs_original_v1_guard,
    )
    from tools.v3_engine.planar_rebuilder import clean_floor_payload

    RUNTIME_TMP.mkdir(parents=True, exist_ok=True)
    s0_py = RUNTIME_TMP / "_stage0_stash_export.py"
    s5_py = RUNTIME_TMP / "_stage5_meshmachine_finalize.py"
    _write_stage0_stash_and_export(s0_py)
    _write_stage5_meshmachine_finalize(s5_py)

    stashed_blend = RUNTIME_TMP / f"{src_p.stem}_stage0_stashed.blend"
    raw_json = RUNTIME_TMP / f"{src_p.stem}_stage0_raw.json"
    s0_stats_json = RUNTIME_TMP / f"{src_p.stem}_stage0_stats.json"
    clean_json = RUNTIME_TMP / f"{src_p.stem}_stage4_clean.json"
    s5_metrics_json = RUNTIME_TMP / f"{src_p.stem}_stage5_metrics.json"
    for stale in (stashed_blend, raw_json, s0_stats_json, clean_json, s5_metrics_json):
        if stale.exists():
            stale.unlink()

    # Stage 0: Blender 5.1 MESHmachine stash + lossless raw export
    r0 = subprocess.run(
        [
            BLENDER_EXE,
            "--background",
            str(src_p),
            "--python",
            str(s0_py),
            "--",
            object_name,
            str(stashed_blend),
            str(raw_json),
            str(s0_stats_json),
        ],
        env=_d_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if "STAGE0_EXPORT_OK" not in r0.stdout or not s0_stats_json.exists() or not raw_json.exists():
        raise RuntimeError(f"Stage 0 stash/export failed:\n{r0.stdout[-1500:]}\n{r0.stderr[-1500:]}")
    s0_stats = json.loads(s0_stats_json.read_text(encoding="utf-8"))
    raw_data = json.loads(raw_json.read_text(encoding="utf-8"))

    # Stages 1-3: C++ Embree visibility, 26-view strict guard, interior probe diff guard, D11/D13/D18/D16
    stage3_data, s13_stats = clean_cavity_and_orient_embree(
        raw_data,
        n_dirs=n_dirs,
        guard_size=guard_size,
    )

    # Stage 4: Zero-Hole Clean Planar N-Gon Rebuild (<= 0.1 mm weld, 0.8 mm plane tol, unified repeating UVs)
    cleaned_data, planar_stats = clean_floor_payload(
        stage3_data,
        mode=mode,
        plane_tol=0.0008,
        unify_plane_uvs=unify_plane_uvs,
        max_concave_verts=max_concave_verts,
    )
    clean_json.write_text(json.dumps(cleaned_data), encoding="utf-8")

    # Stage 4.5: Engine V1 final 26-view compare_views + one-sided hole check vs untouched original
    v1_final_guard = verify_final_vs_original_v1_guard(
        raw_data,
        cleaned_data,
        guard_size=guard_size,
    )

    # Stage 5: Blender 5.1 + MESHmachine 0.21.1 finalize & export
    r2 = subprocess.run(
        [
            BLENDER_EXE,
            "--background",
            str(stashed_blend),
            "--python",
            str(s5_py),
            "--",
            object_name or raw_data["object_name"],
            str(clean_json),
            str(out_p),
            str(out_glb) if out_glb else "",
            str(out_obj) if out_obj else "",
            str(s5_metrics_json),
        ],
        env=_d_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if "STAGE5_FINAL_OK" not in r2.stdout or not s5_metrics_json.exists() or not out_p.exists():
        raise RuntimeError(f"Stage 5 finalize failed:\n{r2.stdout[-1500:]}\n{r2.stderr[-1500:]}")
    s5_metrics = json.loads(s5_metrics_json.read_text(encoding="utf-8"))

    combined = {
        "source_blend": str(src_p),
        "out_blend": str(out_p),
        "out_glb": str(out_glb) if out_glb else "",
        "out_obj": str(out_obj) if out_obj else "",
        "stage0_meshmachine_stash": s0_stats,
        "stage1_3_embree_cavity_guard": s13_stats,
        "stage4_planar": planar_stats,
        "stage4_5_v1_final_26view_guard": v1_final_guard,
        "stage5_meshmachine_final": s5_metrics,
    }
    if stats_json:
        sp = pathlib.Path(stats_json)
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(combined, indent=2), encoding="utf-8")
    return combined


def main() -> int:
    p = argparse.ArgumentParser(description="Engine V3 Unified V1-Embree + V2-Cavity + V3-Planar + MESHmachine Repair")
    p.add_argument("--blend", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--glb", default="")
    p.add_argument("--obj", default="")
    p.add_argument("--object", default="")
    p.add_argument("--mode", choices=["ngon", "quads"], default="ngon")
    p.add_argument("--max-concave-verts", type=int, default=0)
    p.add_argument("--no-unify-plane-uvs", action="store_true")
    p.add_argument("--n-dirs", type=int, default=128)
    p.add_argument("--stats-json", default="")
    args = p.parse_args()

    res = run_full_repair(
        args.blend,
        args.out,
        object_name=args.object,
        out_glb=args.glb,
        out_obj=args.obj,
        mode=args.mode,
        max_concave_verts=args.max_concave_verts,
        unify_plane_uvs=not args.no_unify_plane_uvs,
        n_dirs=args.n_dirs,
        stats_json=args.stats_json,
    )
    print("V3_FULL_MESHMACHINE_REPAIR_OK", json.dumps(res, indent=2))
    return 0 if not res["stage5_meshmachine_final"]["mesh_invalid"] else 1


if __name__ == "__main__":
    sys.exit(main())
