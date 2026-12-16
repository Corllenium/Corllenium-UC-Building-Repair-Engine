"""Indoor-Navigation Real-Model Engine v2 runner & candidate assembler.

Exports specified objects from a Blender Z-up metres baseline `.blend`
into CKPT-17 Z-up inches OBJ/MTL/textures, runs `build_real_v2_floor.py`
WITHOUT `--apply-solidifier` (preserving 100% of enclosed roofs, ceilings,
stairs, and facades), verifies `v2_integrity_report.json` gates, and
assembles `UC-Campus-Buildings-Only-IndoorNav-v2.0.0-20261207.blend`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

VENV_PY = Path(r"D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\.venv\Scripts\python.exe")
BLENDER_EXE = Path(r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe")
TOOLS_DIR = Path(__file__).resolve().parent
BUILD_V2_PY = TOOLS_DIR / "build_real_v2_floor.py"

DEFAULT_BASELINE = Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Campus-Buildings-Only-IndoorNav-v1.0.0-Baseline-20261207.blend"
)
DEFAULT_CANDIDATE = Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Campus-Buildings-Only-IndoorNav-v2.0.0-20261207.blend"
)
DEFAULT_ARCHI_V2 = Path(
    r"D:\PROJECTS\06-Environment-Authoring\BLENDER\BUILDINGS\ARCHI_EngineV2.blend"
)
DEFAULT_STAGE_ROOT = Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\indoor_nav_v2_stage")
DEFAULT_OUT_ROOT = Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\IndoorNav-EngineV2"
)
TEMP_ROOT = Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp")

BLENDER_EXPORT_SCRIPT = r'''
import json, os, pathlib, re, sys
import bmesh, bpy
from mathutils import Vector

INCH_TO_METRE = 0.0254
args = sys.argv[sys.argv.index("--") + 1:]
building, stage_root = args[0], pathlib.Path(args[1])
obj_names = args[2:]

def sanitize(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("_") or "tex"

def find_base_image(mat):
    if not mat or not mat.use_nodes or not mat.node_tree:
        return None
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf:
        bc = bsdf.inputs.get("Base Color")
        if bc and bc.is_linked:
            stack = [bc.links[0].from_node]
            seen = set()
            while stack:
                nd = stack.pop()
                if nd in seen:
                    continue
                seen.add(nd)
                if nd.type == "TEX_IMAGE" and nd.image is not None:
                    return nd.image
                for inp in nd.inputs:
                    if inp.is_linked:
                        stack.append(inp.links[0].from_node)
    for nd in mat.node_tree.nodes:
        if nd.type == "TEX_IMAGE" and nd.image is not None:
            return nd.image
    return None

def get_mat_color(mat):
    if not mat:
        return (0.8, 0.8, 0.8)
    if mat.use_nodes and mat.node_tree:
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf and not bsdf.inputs["Base Color"].is_linked:
            c = bsdf.inputs["Base Color"].default_value
            return (float(c[0]), float(c[1]), float(c[2]))
    c = mat.diffuse_color
    return (float(c[0]), float(c[1]), float(c[2]))

for nm in obj_names:
    obj = bpy.data.objects.get(nm)
    if obj is None or obj.type != "MESH":
        raise RuntimeError(f"Mesh object not found: {nm}")
    out_dir = stage_root / building / nm
    tex_dir = out_dir / "textures"
    if out_dir.exists():
        import shutil
        shutil.rmtree(out_dir)
    tex_dir.mkdir(parents=True, exist_ok=True)

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    uv_lay = bm.loops.layers.uv.active

    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    bbox_m = {
        "min": [round(min(xs), 5), round(min(ys), 5), round(min(zs), 5)],
        "max": [round(max(xs), 5), round(max(ys), 5), round(max(zs), 5)],
    }
    (out_dir / "baseline_bbox.json").write_text(json.dumps(bbox_m, indent=2), encoding="utf-8")

    # Write MTL + packed textures
    mtl_name = f"{nm}.mtl"
    mtl_lines = []
    mat_names = []
    written_imgs = {}
    for idx, slot in enumerate(obj.material_slots):
        mat = slot.material
        mname = sanitize(mat.name) if mat else f"slot_{idx}"
        if mname in mat_names:
            mname = f"{mname}_{idx}"
        mat_names.append(mname)
        r, g, b = get_mat_color(mat)
        mtl_lines.append(f"newmtl {mname}")
        mtl_lines.append(f"Kd {r:.4f} {g:.4f} {b:.4f}")
        mtl_lines.append("d 1.0")
        img = find_base_image(mat)
        if img is not None:
            raw_bytes = None
            ext = ".png"
            if img.filepath:
                _, e = os.path.splitext(img.filepath)
                if e.lower() in (".png", ".jpg", ".jpeg"):
                    ext = e.lower()
            if img.packed_file is not None:
                raw_bytes = bytes(img.packed_file.data)
            else:
                ap = bpy.path.abspath(img.filepath) if img.filepath else ""
                if ap and os.path.isfile(ap):
                    raw_bytes = pathlib.Path(ap).read_bytes()
            if raw_bytes:
                key = img.name
                if key not in written_imgs:
                    fn = sanitize(os.path.splitext(os.path.basename(img.name))[0]) + ext
                    (tex_dir / fn).write_bytes(raw_bytes)
                    written_imgs[key] = fn
                mtl_lines.append(f"map_Kd textures/{written_imgs[key]}")
        mtl_lines.append("")
    if not mat_names:
        mat_names = ["default_mat"]
        mtl_lines = ["newmtl default_mat", "Kd 0.8 0.8 0.8", ""]
    (out_dir / mtl_name).write_text("\n".join(mtl_lines), encoding="utf-8")

    obj_lines = [f"mtllib {mtl_name}", f"o {nm}"]
    for v in bm.verts:
        cx = -v.co.x / INCH_TO_METRE
        cy = -v.co.y / INCH_TO_METRE
        cz = v.co.z / INCH_TO_METRE
        obj_lines.append(f"v {cx:.6f} {cy:.6f} {cz:.6f}")

    uv_idx = 0
    face_records = []
    for f in bm.faces:
        if len(f.verts) != 3:
            continue
        mi = f.material_index if 0 <= f.material_index < len(mat_names) else 0
        mname = mat_names[mi]
        v_ids = [v.index + 1 for v in f.verts]
        vt_ids = []
        if uv_lay is not None:
            for lp in f.loops:
                u, w = lp[uv_lay].uv
                obj_lines.append(f"vt {u:.6f} {w:.6f}")
                uv_idx += 1
                vt_ids.append(uv_idx)
        face_records.append((mname, v_ids, vt_ids))

    cur_mat = None
    for mname, v_ids, vt_ids in face_records:
        if mname != cur_mat:
            obj_lines.append(f"usemtl {mname}")
            cur_mat = mname
        if vt_ids:
            obj_lines.append(
                f"f {v_ids[0]}/{vt_ids[0]} {v_ids[1]}/{vt_ids[1]} {v_ids[2]}/{vt_ids[2]}"
            )
        else:
            obj_lines.append(f"f {v_ids[0]} {v_ids[1]} {v_ids[2]}")
    (out_dir / f"{nm}.obj").write_text("\n".join(obj_lines) + "\n", encoding="utf-8")
    bm.free()
    print(f"EXPORTED_CKPT17: {nm} verts={len(xs)} faces={len(face_records)} imgs={len(written_imgs)}")
'''

BLENDER_ASSEMBLE_SCRIPT = r'''
import hashlib, json, math, os, pathlib, sys
import bmesh, bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
cfg_path = pathlib.Path(args[0])
cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

bpy.ops.wm.open_mainfile(filepath=cfg["baseline_blend"])

def world_bbox(obj):
    pts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    return (
        [round(min(p.x for p in pts), 4), round(min(p.y for p in pts), 4), round(min(p.z for p in pts), 4)],
        [round(max(p.x for p in pts), 4), round(max(p.y for p in pts), 4), round(max(p.z for p in pts), 4)],
    )

def max_bbox_drift(b1, b2):
    return max(abs(a - b) for p in (0, 1) for a, b in zip(b1[p], b2[p]))

def clip_object_copy(src_obj, new_name, keep_pred, target_col):
    bm = bmesh.new()
    bm.from_mesh(src_obj.data)
    bm.transform(src_obj.matrix_world)
    to_del = [f for f in bm.faces if not keep_pred(f.calc_center_median())]
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    if len(bm.faces) == 0:
        bm.free()
        return None
    me = bpy.data.meshes.new(new_name + "_mesh")
    for s in src_obj.material_slots:
        if s.material is not None:
            me.materials.append(s.material)
    bm.normal_update()
    bm.to_mesh(me)
    me.update()
    bm.free()
    obj = bpy.data.objects.new(new_name, me)
    target_col.objects.link(obj)
    return obj

drift_report = {}

# 1. Optional ARCHI Engine v2 import + Arch_Roof_V57Cap preservation
if cfg.get("import_archi_v2"):
    col_arch = bpy.data.collections["Architecture_Building"]
    src_arch7 = bpy.data.objects.get("Arch_7F")
    if src_arch7 is not None:
        clip_object_copy(src_arch7, "Arch_Roof_V57Cap", lambda p: p.z > 64.85, col_arch)
    old_bboxes = {}
    for fl in ("Arch_1F", "Arch_2F", "Arch_3F", "Arch_4F", "Arch_5F", "Arch_6F", "Arch_7F"):
        o = bpy.data.objects.get(fl)
        if o is not None:
            old_bboxes[fl] = world_bbox(o)
            bpy.data.objects.remove(o, do_unlink=True)
    with bpy.data.libraries.load(cfg["archi_v2_blend"], link=False) as (df, dt):
        dt.objects = [n for n in df.objects if n in old_bboxes]
    for o in dt.objects:
        if o is not None:
            col_arch.objects.link(o)
            new_bb = world_bbox(o)
            xy_drift = max(abs(old_bboxes[o.name][p][i] - new_bb[p][i]) for p in (0, 1) for i in (0, 1))
            drift_report[o.name] = {"xy_drift_m": round(xy_drift, 4)}
            if xy_drift > 0.05:
                raise RuntimeError(f"ARCHI xy drift too large for {o.name}: {xy_drift}")

# 2. Replace repaired v2.obj objects
for item in cfg.get("replace_objs", []):
    nm = item["object_name"]
    v2_obj_path = item["v2_obj"]
    old = bpy.data.objects.get(nm)
    if old is None:
        raise RuntimeError(f"Target object missing in baseline: {nm}")
    old_bb = world_bbox(old)
    target_cols = list(old.users_collection) or [bpy.context.scene.collection]
    bpy.data.objects.remove(old, do_unlink=True)

    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.wm.obj_import(filepath=v2_obj_path, forward_axis="Y", up_axis="Z")
    imported = [o for o in bpy.context.selected_objects if o.type == "MESH"]
    if not imported:
        raise RuntimeError(f"No mesh imported from {v2_obj_path}")
    if len(imported) > 1:
        bpy.context.view_layer.objects.active = imported[0]
        for x in imported:
            x.select_set(True)
        bpy.ops.object.join()
        new_obj = bpy.context.active_object
    else:
        new_obj = imported[0]
    new_obj.name = nm
    new_obj.data.name = f"{nm}_mesh"
    for c in list(new_obj.users_collection):
        c.objects.unlink(new_obj)
    for c in target_cols:
        c.objects.link(new_obj)
    new_bb = world_bbox(new_obj)
    drift = max_bbox_drift(old_bb, new_bb)
    drift_report[nm] = {"bbox_drift_m": round(drift, 4), "polys": len(new_obj.data.polygons)}
    if drift > 0.05:
        raise RuntimeError(f"BBox drift exceeded 0.05m for {nm}: {drift} (old={old_bb}, new={new_bb})")

# 3. Materials two-sided, image deduplication, pack, and mesh.validate()
for m in bpy.data.materials:
    if m is not None:
        m.use_backface_culling = False

img_by_sha = {}
for m in bpy.data.materials:
    if not m or not m.node_tree:
        continue
    for nd in m.node_tree.nodes:
        if nd.type == "TEX_IMAGE" and nd.image is not None:
            im = nd.image
            data = None
            if im.packed_file is not None:
                data = bytes(im.packed_file.data)
            else:
                ap = bpy.path.abspath(im.filepath) if im.filepath else ""
                if ap and os.path.isfile(ap):
                    data = pathlib.Path(ap).read_bytes()
            if data:
                sha = hashlib.sha256(data).hexdigest()[:16]
                if sha not in img_by_sha:
                    img_by_sha[sha] = im
                elif img_by_sha[sha] is not im:
                    nd.image = img_by_sha[sha]

for im in list(bpy.data.images):
    if im.users == 0:
        bpy.data.images.remove(im)

for im in bpy.data.images:
    if im.source == "FILE" and not im.packed_file:
        ap = bpy.path.abspath(im.filepath) if im.filepath else ""
        if ap and os.path.isfile(ap):
            im.pack()

invalid_meshes = []
for o in bpy.data.objects:
    if o.type == "MESH":
        if o.data.validate(verbose=False):
            invalid_meshes.append(o.name)

unpacked = [i.name for i in bpy.data.images if i.source == "FILE" and not i.packed_file]
for w in bpy.context.window_manager.windows:
    for a in w.screen.areas:
        if a.type == "VIEW_3D":
            sp = a.spaces.active
            sp.shading.color_type = "TEXTURE"
            sp.shading.type = "MATERIAL"
            sp.clip_start = 0.1
            sp.clip_end = 5000.0

out_path = pathlib.Path(cfg["out_blend"])
out_path.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(out_path))
print("ASSEMBLE_OK:", json.dumps({
    "out_blend": str(out_path),
    "mesh_count": sum(1 for o in bpy.data.objects if o.type == "MESH"),
    "invalid_meshes": invalid_meshes,
    "unpacked_images": len(unpacked),
    "drift": drift_report,
}))
'''


def _pinned_env() -> dict[str, str]:
    env = os.environ.copy()
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    env["TEMP"] = str(TEMP_ROOT)
    env["TMP"] = str(TEMP_ROOT)
    env["TMPDIR"] = str(TEMP_ROOT)
    return env


def export_objects(baseline_blend: Path, building: str, obj_names: list[str], stage_root: Path) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".py", dir=TEMP_ROOT, delete=False, encoding="utf-8") as tf:
        tf.write(BLENDER_EXPORT_SCRIPT)
        sc_path = Path(tf.name)
    try:
        cmd = [
            str(BLENDER_EXE),
            "-b",
            "--factory-startup",
            "--python-exit-code",
            "1",
            str(baseline_blend),
            "--python",
            str(sc_path),
            "--",
            building,
            str(stage_root),
            *obj_names,
        ]
        subprocess.run(cmd, env=_pinned_env(), check=True)
    finally:
        sc_path.unlink(missing_ok=True)


def run_engine_v2(building: str, obj_name: str, stage_root: Path, out_root: Path) -> dict[str, Any]:
    raw_dir = stage_root / building / obj_name
    cmd = [
        str(VENV_PY),
        str(BUILD_V2_PY),
        "--building",
        building,
        "--floor",
        obj_name,
        "--raw-dir",
        str(raw_dir),
        "--out-root",
        str(out_root),
    ]
    subprocess.run(cmd, cwd=str(TOOLS_DIR.parent), env=_pinned_env(), check=True)
    rep_path = out_root / building / obj_name / "v2_integrity_report.json"
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    v2 = rep["audits"]["real_v2"]
    errs = v2["errors"]
    checks = v2["checks"]
    summary = {
        "object": obj_name,
        "tris_raw": rep["audits"]["raw"]["tris"],
        "tris_v2": v2["tris"],
        "flicker": [errs["flicker_diff"], errs["flicker_same"]],
        "reversed": errs["reversed"],
        "phantoms": rep["v2_fixes"]["phantom_tris_remaining"],
        "outer_facade_pct": checks["outer_facade_completeness"]["numericValue"],
        "interior_pct": checks["interior_visible_retention"]["numericValue"],
        "floor_cracks": checks.get("zero_walkable_floor_cracks", {}).get("numericValue"),
    }
    print("V2_GATE_SUMMARY:", json.dumps(summary), flush=True)
    if errs["flicker_diff"] != 0 or errs["flicker_same"] != 0 or errs["reversed"] != 0 or rep["v2_fixes"]["phantom_tris_remaining"] != 0:
        raise RuntimeError(f"Engine v2 gate failed for {obj_name}: {summary}")
    if checks["outer_facade_completeness"]["numericValue"] < 100.0:
        raise RuntimeError(f"Outer facade < 100% for {obj_name}: {summary}")
    return rep


def assemble_candidate(
    baseline_blend: Path,
    out_blend: Path,
    out_root: Path,
    building: str,
    obj_names: list[str],
    import_archi_v2: bool,
    archi_v2_blend: Path,
) -> None:
    replace_objs = [
        {
            "object_name": nm,
            "v2_obj": str(out_root / building / nm / f"{building}_{nm}.v2.obj"),
        }
        for nm in obj_names
    ]
    cfg = {
        "baseline_blend": str(baseline_blend),
        "out_blend": str(out_blend),
        "import_archi_v2": import_archi_v2,
        "archi_v2_blend": str(archi_v2_blend),
        "replace_objs": replace_objs,
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", dir=TEMP_ROOT, delete=False, encoding="utf-8") as cf:
        cf.write(json.dumps(cfg, indent=2))
        cfg_path = Path(cf.name)
    with tempfile.NamedTemporaryFile("w", suffix=".py", dir=TEMP_ROOT, delete=False, encoding="utf-8") as sf:
        sf.write(BLENDER_ASSEMBLE_SCRIPT)
        sc_path = Path(sf.name)
    try:
        cmd = [
            str(BLENDER_EXE),
            "-b",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(sc_path),
            "--",
            str(cfg_path),
        ]
        subprocess.run(cmd, env=_pinned_env(), check=True)
    finally:
        cfg_path.unlink(missing_ok=True)
        sc_path.unlink(missing_ok=True)


def main() -> int:
    p = argparse.ArgumentParser(description="Run Indoor-Nav Real-Model Engine v2 + assemble candidate .blend")
    p.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    p.add_argument("--out-blend", type=Path, default=DEFAULT_CANDIDATE)
    p.add_argument("--building", default="MAIN_INFRA")
    p.add_argument("--objects", nargs="*", default=[])
    p.add_argument("--stage-root", type=Path, default=DEFAULT_STAGE_ROOT)
    p.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    p.add_argument("--import-archi-v2", action="store_true")
    p.add_argument("--archi-v2-blend", type=Path, default=DEFAULT_ARCHI_V2)
    p.add_argument("--assemble-only", action="store_true")
    args = p.parse_args()

    if args.objects and not args.assemble_only:
        export_objects(args.baseline, args.building, args.objects, args.stage_root)
        for nm in args.objects:
            run_engine_v2(args.building, nm, args.stage_root, args.out_root)

    if args.import_archi_v2 or args.objects:
        assemble_candidate(
            args.baseline,
            args.out_blend,
            args.out_root,
            args.building,
            args.objects,
            args.import_archi_v2,
            args.archi_v2_blend,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
