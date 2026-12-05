"""Profile-driven per-floor Engine v2 + Solidifier + Blender Packaging + Studio Sync runner.

Reads `config/building_profiles.json` for a building (`BRS`, `PE`, etc.), runs each floor
sequentially through `build_real_v2_floor.py --apply-solidifier --package-blender`, checks
bounds parity against `meta.json`, updates `floor-elevations.json`, runs `studio_defect_kb.py scan`,
and syncs GLBs to dashboard `public/`, `out/`, and `:3099` preview `SLIM_PUB`.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

import numpy as np
import trimesh

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from engine.fixes.structural_solidifier import load_building_profile  # noqa: E402

VENV_PY = Path(r"D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\.venv\Scripts\python.exe")
HUB_PY = Path(r"D:\PROJECTS\01-Corllenium-Agent-Hub\bin\studio_defect_kb.py")
BUILD_V2_PY = Path(__file__).resolve().parent / "build_real_v2_floor.py"

DASH_PUB = Path(r"D:\PROJECTS\02-Corllenium-Siege\.worktrees\feat-interior-studio-20261125\dashboard\public")
DASH_OUT = Path(r"D:\PROJECTS\02-Corllenium-Siege\.worktrees\feat-interior-studio-20261125\dashboard\out")
SLIM_PUB = Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\fb-studio-slim\public")
TEMP_ROOT = Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp")
PYCACHE_ROOT = Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\pycache")


def _pinned_env() -> dict[str, str]:
    env = os.environ.copy()
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    PYCACHE_ROOT.mkdir(parents=True, exist_ok=True)
    env["TEMP"] = str(TEMP_ROOT)
    env["TMP"] = str(TEMP_ROOT)
    env["TMPDIR"] = str(TEMP_ROOT)
    env["PYTHONPYCACHEPREFIX"] = str(PYCACHE_ROOT)
    return env


def stage_raw_floor(
    building: str,
    lvl: str,
    fl_cfg: dict[str, Any],
    prof: dict[str, Any],
) -> tuple[Path, Path]:
    """Stage RAW (or V1 fallback if `raw_from_v1_obj` is true) + resolved textures under TEMP_ROOT."""
    use_v1 = bool(fl_cfg.get("raw_from_v1_obj"))
    src_root = Path(prof["v1_root"] if use_v1 else prof["raw_root"])
    src_dir = src_root / fl_cfg["subdir"]
    unit = fl_cfg["unit"]
    if use_v1:
        cand = src_dir / f"{unit}.fixed.obj"
        src_obj = cand if cand.is_file() else (src_dir / f"{unit}.obj")
    else:
        src_obj = src_dir / f"{unit}.obj"
    src_mtl = src_dir / f"{unit}.mtl"
    if not src_obj.is_file() or not src_mtl.is_file():
        raise FileNotFoundError(f"Missing OBJ/MTL: {src_obj} / {src_mtl}")

    stage_dir = TEMP_ROOT / f"{building.lower()}_raw_stage" / f"Floor_{lvl}"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    tex_dir = stage_dir / "textures"
    tex_dir.mkdir(parents=True, exist_ok=True)

    shutil.copyfile(src_obj, stage_dir / src_obj.name)
    raw_tex_root = Path(prof["raw_tex_root"])
    local_tex_dir = src_dir / "textures"
    mtl_lines: list[str] = []
    copied = 0
    for line in src_mtl.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.strip().lower().startswith("map_kd "):
            m = re.search(r"((?:[^\s/\\]+/)*([^\s/\\]+\.(?:png|jpg|jpeg)))$", line.strip(), re.I)
            if m:
                tex_name = m.group(2)
                cand_tex = (local_tex_dir / tex_name) if (local_tex_dir / tex_name).is_file() else (raw_tex_root / tex_name)
                if cand_tex.is_file():
                    shutil.copyfile(cand_tex, tex_dir / tex_name)
                    copied += 1
                line = re.sub(r"(?:\.\./)+textures/", "textures/", line)
        mtl_lines.append(line)
    (stage_dir / src_mtl.name).write_text("\n".join(mtl_lines) + "\n", encoding="utf-8")
    v1_dir = Path(prof["v1_root"]) / str(fl_cfg.get("v1_subdir") or fl_cfg["subdir"])
    print(f"  [{building} {lvl}] Staged {src_obj.name} + {copied} textures -> {stage_dir}", flush=True)
    return stage_dir, v1_dir


def measure_floor_elevations(glb_path: Path, hint_floor_z: float | None, hint_cap_z: float | None) -> tuple[float, float]:
    sc = trimesh.load(str(glb_path), force="scene")
    m = sc.to_geometry() if hasattr(sc, "to_geometry") else sc.dump(concatenate=True)
    fn = m.face_normals
    areas = m.area_faces
    ymid = m.triangles_center[:, 1]
    up_mask = (fn[:, 1] > 0.7) & (areas > 0.01)
    if hint_floor_z is not None:
        up_mask = up_mask & (ymid <= hint_floor_z + 1.5)
    up_bins: dict[float, float] = {}
    for yval, a in zip(ymid[up_mask], areas[up_mask]):
        yb = round(float(yval), 2)
        up_bins[yb] = up_bins.get(yb, 0.0) + float(a)
    floor_y = max(up_bins.items(), key=lambda kv: kv[1])[0] if up_bins else float(hint_floor_z or 0.0)
    ceil_y = float(hint_cap_z) if hint_cap_z is not None else round(float(m.bounds[1][1]), 3)
    return float(floor_y), float(ceil_y)


def run_building_pipeline(
    building: str,
    floors_arg: list[str],
    *,
    env: dict[str, str],
) -> int:
    bldg = building.upper()
    prof = load_building_profile(bldg)
    if not prof:
        raise KeyError(f"Building {bldg} missing in building_profiles.json")
    all_floors = list(prof["floors"].items())
    selected = all_floors if floors_arg == ["ALL"] else [(k, v) for k, v in all_floors if k in floors_arg]
    if not selected:
        raise ValueError(f"No matching floors in {bldg} for {floors_arg}")

    meta_path = Path(prof["meta_json"])
    meta_by_lvl = {}
    if meta_path.is_file():
        meta_list = json.loads(meta_path.read_text(encoding="utf-8"))
        meta_by_lvl = {m["level"]: m["world"] for m in meta_list}

    elev_path_pub = DASH_PUB / "interior-studio" / bldg / "floor-elevations.json"
    elev = json.loads(elev_path_pub.read_text(encoding="utf-8")) if elev_path_pub.is_file() else {}
    staging_root = Path(prof["staging_root"])

    for lvl, fl_cfg in selected:
        print(f"\n=== {bldg} {lvl} (Engine v2 -> Native Solidifier -> Blender -> Scan -> Sync) ===", flush=True)
        stage_dir, v1_dir = stage_raw_floor(bldg, lvl, fl_cfg, prof)
        cmd = [
            str(VENV_PY), "-u", str(BUILD_V2_PY),
            "--building", bldg,
            "--floor", f"Floor_{lvl}",
            "--raw-dir", str(stage_dir),
            "--v1-dir", str(v1_dir),
            "--apply-solidifier",
            "--package-blender",
        ]
        if fl_cfg.get("raw_from_v1_obj"):
            cmd.append("--raw-prefer-fixed")
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            print(proc.stdout, flush=True)
            print(proc.stderr, file=sys.stderr, flush=True)
            raise RuntimeError(f"build_real_v2_floor.py failed on {bldg} {lvl}")

        rep_path = staging_root / f"Floor_{lvl}" / "v2_integrity_report.json"
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        topo = rep.get("blender_topology") or {}
        glb_src = Path(topo.get("glb_path") or "")
        if not topo.get("valid") or not glb_src.is_file():
            raise RuntimeError(f"Invalid Blender topology or missing GLB on {bldg} {lvl}: {topo}")

        if lvl in meta_by_lvl:
            sc = trimesh.load(str(glb_src), force="scene")
            gmin, gmax = sc.bounds[0], sc.bounds[1]
            mw = meta_by_lvl[lvl]
            clip_bb = fl_cfg.get("clip_bbox")
            exp_max_x = min(mw["max_x"], float(clip_bb[1])) if clip_bb else mw["max_x"]
            exp_min_z = max(mw["min_z"], float(clip_bb[2])) if clip_bb else mw["min_z"]
            max_delta = max(
                abs(float(gmin[0]) - mw["min_x"]),
                abs(float(gmax[0]) - exp_max_x),
                abs((-float(gmax[2])) - exp_min_z),
                abs((-float(gmin[2])) - mw["max_z"]),
            )
            print(f"  [{bldg} {lvl}] GLB={glb_src.name} ({glb_src.stat().st_size//1024}KB) imgs={topo.get('packed_images')} max_meta_delta={max_delta:.3f}m", flush=True)
            if max_delta > 0.45:
                raise RuntimeError(f"{bldg} {lvl} GLB bounds mismatch meta.json by {max_delta:.3f}m")

        fy, cy = measure_floor_elevations(glb_src, fl_cfg.get("floor_z"), fl_cfg.get("cap_z"))
        elev[lvl] = {
            "floorY": round(fy, 3),
            "ceilY": round(cy, 3),
            "ceilingHeight": round(cy - fy, 3),
            "sillY": round(fy + 1.125, 3),
            "lintelY": round(fy + 2.0, 3),
            "glb": glb_src.name,
        }
        ordered_elev = {k: elev[k] for k, _ in all_floors if k in elev}
        for dst_root in (DASH_PUB, DASH_OUT, SLIM_PUB):
            bdir = dst_root / "interior-studio" / bldg
            bdir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(glb_src, bdir / glb_src.name)
            (bdir / "floor-elevations.json").write_text(json.dumps(ordered_elev, indent=2) + "\n", encoding="utf-8")

        scan_proc = subprocess.run(
            [str(VENV_PY), "-u", str(HUB_PY), "scan", str(glb_src), "--building", bldg, "--floor", lvl, "--elev-json", str(elev_path_pub), "--pass-num", "2", "--log"],
            env=env, capture_output=True, text=True, check=False,
        )
        print(f"  [{bldg} {lvl}] SCAN ({scan_proc.returncode}): {scan_proc.stdout.strip().splitlines()[-1] if scan_proc.stdout else ''}", flush=True)
        if scan_proc.returncode != 0:
            print(scan_proc.stdout, flush=True)
            print(scan_proc.stderr, file=sys.stderr, flush=True)
            raise RuntimeError(f"Defect KB scan failed on {bldg} {lvl}")
        gc.collect()

    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--building", required=True)
    ap.add_argument("--floors", nargs="+", default=["ALL"])
    args = ap.parse_args(argv)
    return run_building_pipeline(args.building, args.floors, env=_pinned_env())


if __name__ == "__main__":
    raise SystemExit(main())
