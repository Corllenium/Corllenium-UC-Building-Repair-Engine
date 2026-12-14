#!/usr/bin/env python3
"""Master Engine V3 Golden 1-Floor Pilot Runner (`05/.venv`).

Executes the full ICM pipeline on an ISOLATED COPY of one floor object from an
ALL8 `.blend` file without ever mutating the source `.blend`:
  01_triage (before) -> 02_planar_cleaner (Shapely 2D union + quads)
  -> 03_corner_welder -> 04_texture_uv_auditor -> 01_triage (after)
  -> 05_visual_qa (before & after shaded + wireframe PNGs + OpenCV/SSIM diff)
  -> 06_ledger/floors_ledger.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys

import cv2
import numpy as np
from skimage.metrics import structural_similarity as ssim

BLENDER_EXE = r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe"
REPO_05 = pathlib.Path(r"D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine")
V3_DIR = REPO_05 / "tools" / "v3_engine"
RUNTIME_TMP = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\tmp\v3_pilot")
QA_DIR = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\qa_renders\v3_pilot")


def _d_env() -> dict[str, str]:
    env = os.environ.copy()
    tmp = r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\tmp"
    env["TEMP"] = tmp
    env["TMP"] = tmp
    env["TMPDIR"] = tmp
    env["PYTHONPYCACHEPREFIX"] = r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\pycache"
    return env


def _run_blender(blend: pathlib.Path, script: pathlib.Path, extra_args: list[str]) -> str:
    cmd = [BLENDER_EXE, "--background", "--factory-startup", str(blend), "--python", str(script), "--", *extra_args]
    res = subprocess.run(cmd, env=_d_env(), capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"Blender failed ({script.name}):\n{res.stdout[-1500:]}\n{res.stderr[-1500:]}")
    return res.stdout


def _write_blender_bridge_scripts() -> tuple[pathlib.Path, pathlib.Path]:
    RUNTIME_TMP.mkdir(parents=True, exist_ok=True)
    export_py = RUNTIME_TMP / "_export_floor_json.py"
    import_py = RUNTIME_TMP / "_import_floor_json.py"

    export_py.write_text(
        """
import bpy, bmesh, json, sys, pathlib
argv = sys.argv[sys.argv.index('--') + 1:]
obj_name, out_json = argv[0], argv[1]
obj = bpy.data.objects[obj_name]
bm = bmesh.new()
bm.from_mesh(obj.data)
bm.verts.ensure_lookup_table()
bm.faces.ensure_lookup_table()
uv_layer = bm.loops.layers.uv.active
verts = [[v.co.x, v.co.y, v.co.z] for v in bm.verts]
faces = []
for f in bm.faces:
    uvs = [[l[uv_layer].uv.x, l[uv_layer].uv.y] for l in f.loops] if uv_layer else None
    faces.append({'v': [v.index for v in f.verts], 'm': f.material_index, 'uv': uvs})
mats = [s.material.name if s.material else '' for s in obj.material_slots]
bm.free()
pathlib.Path(out_json).write_text(json.dumps({'object_name': obj_name, 'materials': mats, 'verts': verts, 'faces': faces}), encoding='utf-8')
print('EXPORT_OK', len(verts), len(faces))
""",
        encoding="utf-8",
    )

    import_py.write_text(
        """
import bpy, bmesh, json, sys, pathlib
argv = sys.argv[sys.argv.index('--') + 1:]
obj_name, in_json, out_blend = argv[0], argv[1], argv[2]
data = json.loads(pathlib.Path(in_json).read_text(encoding='utf-8'))
obj = bpy.data.objects[obj_name]
me = obj.data
bm = bmesh.new()
uv_layer = bm.loops.layers.uv.new('UVMap')
bverts = [bm.verts.new(co) for co in data['verts']]
bm.verts.ensure_lookup_table()
for f in data['faces']:
    try:
        bf = bm.faces.new([bverts[i] for i in f['v']])
        bf.material_index = int(f['m'])
        uvs = f.get('uv')
        if uvs and len(uvs) == len(bf.loops):
            for loop, uv in zip(bf.loops, uvs):
                loop[uv_layer].uv = (float(uv[0]), float(uv[1]))
    except ValueError:
        pass
bm.normal_update()
bm.to_mesh(me)
bm.free()
me.validate(verbose=False)
bpy.ops.wm.save_as_mainfile(filepath=out_blend)
print('IMPORT_OK', len(me.vertices), len(me.polygons))
""",
        encoding="utf-8",
    )
    return export_py, import_py


def _score_images(before_png: pathlib.Path, after_png: pathlib.Path) -> dict[str, object]:
    img_b = cv2.imread(str(before_png))
    img_a = cv2.imread(str(after_png))
    if img_b is None or img_a is None:
        return {"error": "missing_png"}
    gb = cv2.cvtColor(img_b, cv2.COLOR_BGR2GRAY)
    ga = cv2.cvtColor(img_a, cv2.COLOR_BGR2GRAY)
    score = float(ssim(gb, ga))
    # Count high-contrast edge pixels (wireframe line density proxy)
    edges_b = int(np.count_nonzero(cv2.Canny(gb, 80, 180)))
    edges_a = int(np.count_nonzero(cv2.Canny(ga, 80, 180)))
    return {
        "ssim": round(score, 4),
        "canny_edge_pixels_before": edges_b,
        "canny_edge_pixels_after": edges_a,
        "edge_reduction_pct": round((1.0 - edges_a / max(edges_b, 1)) * 100.0, 2),
    }


def _latest_all8_blend() -> str:
    bdir = pathlib.Path(r"D:\PROJECTS\06-Environment-Authoring\BLENDER")
    cands = sorted(
        bdir.glob("UC-Campus-Repaired-Combined-ALL8-FullCampus-*.blend"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if cands:
        return str(cands[0])
    return str(bdir / "UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.18-20261212.blend")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Engine V3 on an isolated 1-floor pilot copy.")
    parser.add_argument("--blend", default=_latest_all8_blend())
    parser.add_argument("--object", default="CHTM_1st_floor_obj")
    args = parser.parse_args()

    src_blend = pathlib.Path(args.blend)
    obj_name = args.object
    RUNTIME_TMP.mkdir(parents=True, exist_ok=True)
    out_qa = QA_DIR / obj_name
    out_qa.mkdir(parents=True, exist_ok=True)

    # 1. Stage 01 Before Audit
    before_audit_json = RUNTIME_TMP / f"{obj_name}_before_audit.json"
    _run_blender(src_blend, V3_DIR / "01_triage" / "scan_v3_interior_defects.py", ["--only", obj_name, "--out", str(before_audit_json)])
    before_audit = json.loads(before_audit_json.read_text(encoding="utf-8"))["floors"][0]

    # 2. Render BEFORE visual QA PNGs
    _run_blender(src_blend, V3_DIR / "05_visual_qa" / "v3_visual_qa_runner.py", ["--object", obj_name, "--tag", "before", "--out-dir", str(out_qa)])

    # 3. Stage 02 Planar Line Cleaner (Export -> Shapely 2D Union -> Isolated Copy Blend)
    export_py, import_py = _write_blender_bridge_scripts()
    raw_json = RUNTIME_TMP / f"{obj_name}_raw.json"
    clean_json = RUNTIME_TMP / f"{obj_name}_clean.json"
    planar_stats_json = RUNTIME_TMP / f"{obj_name}_planar_stats.json"
    pilot_blend = RUNTIME_TMP / f"{obj_name}_V3_Pilot_Candidate.blend"

    _run_blender(src_blend, export_py, [obj_name, str(raw_json)])
    subprocess.run(
        [
            sys.executable,
            str(V3_DIR / "02_planar_cleaner" / "v3_planar_line_cleaner.py"),
            "--in-json",
            str(raw_json),
            "--out-json",
            str(clean_json),
            "--stats-json",
            str(planar_stats_json),
        ],
        env=_d_env(),
        check=True,
    )
    _run_blender(src_blend, import_py, [obj_name, str(clean_json), str(pilot_blend)])

    # 4. Stage 03 Plinth Corner Sealer
    corner_stats_json = RUNTIME_TMP / f"{obj_name}_corner_stats.json"
    _run_blender(
        pilot_blend,
        V3_DIR / "03_corner_welder" / "v3_plinth_corner_sealer.py",
        ["--object", obj_name, "--save-out", str(pilot_blend), "--stats-json", str(corner_stats_json)],
    )

    # 5. Stage 04 Texture & UV Auditor
    tex_stats_json = RUNTIME_TMP / f"{obj_name}_tex_stats.json"
    _run_blender(
        pilot_blend,
        V3_DIR / "04_texture_uv_auditor" / "v3_texture_uv_audit.py",
        ["--object", obj_name, "--save-out", str(pilot_blend), "--stats-json", str(tex_stats_json)],
    )

    # 6. Stage 01 After Audit + Stage 05 After Visual QA
    after_audit_json = RUNTIME_TMP / f"{obj_name}_after_audit.json"
    _run_blender(pilot_blend, V3_DIR / "01_triage" / "scan_v3_interior_defects.py", ["--only", obj_name, "--out", str(after_audit_json)])
    after_audit = json.loads(after_audit_json.read_text(encoding="utf-8"))["floors"][0]

    _run_blender(pilot_blend, V3_DIR / "05_visual_qa" / "v3_visual_qa_runner.py", ["--object", obj_name, "--tag", "after", "--out-dir", str(out_qa)])

    # 7. OpenCV + skimage SSIM visual diff scoring
    shaded_diff = _score_images(out_qa / "before_01_shaded_iso.png", out_qa / "after_01_shaded_iso.png")
    wire_diff = _score_images(out_qa / "before_02_wireframe_top.png", out_qa / "after_02_wireframe_top.png")

    area_diff = round(abs(float(after_audit["area_m2"]) - float(before_audit["area_m2"])), 4)
    result = {
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "source_blend": src_blend.name,
        "pilot_blend": str(pilot_blend),
        "object": obj_name,
        "before": before_audit,
        "after": after_audit,
        "area_diff_m2": area_diff,
        "stage_02_planar": json.loads(planar_stats_json.read_text(encoding="utf-8")),
        "stage_03_corner": json.loads(corner_stats_json.read_text(encoding="utf-8")),
        "stage_04_texture": json.loads(tex_stats_json.read_text(encoding="utf-8")),
        "visual_qa_shaded": shaded_diff,
        "visual_qa_wireframe": wire_diff,
        "qa_pngs": {
            "before_shaded": str(out_qa / "before_01_shaded_iso.png"),
            "after_shaded": str(out_qa / "after_01_shaded_iso.png"),
            "before_wireframe": str(out_qa / "before_02_wireframe_top.png"),
            "after_wireframe": str(out_qa / "after_02_wireframe_top.png"),
        },
    }

    ledger_path = V3_DIR / "06_ledger" / "floors_ledger.json"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger = []
    if ledger_path.exists():
        try:
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        except Exception:
            ledger = []
    ledger.append(result)
    ledger_path.write_text(json.dumps(ledger, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
