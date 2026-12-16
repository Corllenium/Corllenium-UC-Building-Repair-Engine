"""Autonomous Background AI Agent Worker for VPS Engine V3 PC.

Executes the 6-stage ICM pipeline in a background thread whenever an intake arrives
from Unity F9 or the Siege Dashboard /pipelines/engine-v3:
  Stage 1: Intake saved (PNG + 18-field telemetry)
  Stage 2: uc-defect-triager (Second Brain 48-class + Unity->Blender 3D target XYZ)
  Stage 3: Isolate floor model (/data/floors/<FLOOR_CODE>.blend or .obj)
  Stage 4: uc-geometry-fixer (headless Blender ICM cleanup -> repaired .blend + .glb)
  Stage 5: uc-visual-qa-verifier (Zero-Hole Safety Law & before/after gate -> needs_review)
  Stage 6: 06_ledger (updates /data/intakes/jobs/<job_id>.json & /data/floors_ledger.json)
"""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import threading
from typing import Any

DATA_DIR = pathlib.Path(os.environ.get("V3_DATA_DIR", "/data"))
FLOORS_DIR = DATA_DIR / "floors"
INTAKES_DIR = DATA_DIR / "intakes"
JOBS_DIR = INTAKES_DIR / "jobs"
OUTPUTS_DIR = DATA_DIR / "outputs"
QA_DIR = DATA_DIR / "qa_renders"
RUNNER_PY = pathlib.Path("/app/vps_floor_repair_runner.py")
PUBLIC_BASE = os.environ.get("V3_PUBLIC_BASE_URL", "https://corllenium-v3.srv1866850.hstgr.cloud").rstrip("/")


def _now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _save_job(job: dict[str, Any]) -> None:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    job["updated_utc"] = _now_utc()
    (JOBS_DIR / f"{job['job_id']}.json").write_text(json.dumps(job, indent=2), encoding="utf-8")


def _find_floor_asset(floor_code: str, object_name: str) -> pathlib.Path | None:
    # Always roll forward from the latest verified repaired .blend copy for this floor if one exists
    if OUTPUTS_DIR.exists():
        prev_repaired = sorted(
            OUTPUTS_DIR.glob(f"*/{floor_code}_repaired.blend"),
            key=lambda x: x.stat().st_mtime,
            reverse=True,
        )
        if prev_repaired:
            return prev_repaired[0]
    candidates = [
        FLOORS_DIR / f"{floor_code}.blend",
        FLOORS_DIR / f"{floor_code}.glb",
        FLOORS_DIR / f"{floor_code}.obj",
        FLOORS_DIR / f"{object_name}.blend",
        FLOORS_DIR / f"{object_name}.glb",
        FLOORS_DIR / f"{object_name}.obj",
    ]
    for c in candidates:
        if c.exists():
            return c
    return None


def _infer_floor_code_from_object(obj_name: str, fallback: str = "") -> str:
    """Resolve canonical UC floor code from a Blender/Unity mesh object name."""
    if not obj_name or obj_name.lower() in ("none", "unknown"):
        return fallback
    u = obj_name.upper()
    if "MAIN_INFRA" in u:
        return "MAIN_INFRA_WHOLE"
    if "BRIDGE" in u:
        return "SITE_BRIDGE"
    if "COURTYARD" in u:
        return "SITE_COURTYARD"
    if "EMERGENCY_STAIRS" in u:
        return "ARCH_STAIRS"
    if "MAIN_BUILDING" in u:
        return "MAIN_SHELL"
    import re
    m = re.search(r"(\d+)(?:ST|ND|RD|TH|FT|F)?", u)
    num = int(m.group(1)) if m else None
    if "CHTM" in u and num:
        return f"CHTM_F{num:02d}"
    if "BRS" in u and num:
        return f"BRS_{num}F"
    if "EDS" in u and num:
        return f"EDS_{num}F"
    if "ARCH" in u and num:
        return f"ARCH_{num}F"
    if "GYM" in u and num:
        return f"GYM_{num}F"
    if (u.startswith("PE_") or "PE_" in u) and num:
        return f"PE_{num}F"
    if "MAIN" in u and num:
        return f"MAIN_{num}F"
    return fallback


def _run_pipeline_sync(job: dict[str, Any]) -> None:
    try:
        # Stage 2: uc-defect-triager (Second Brain classification + Unity->Blender XYZ)
        job["stage"] = 2
        job["active_agent"] = "uc-defect-triager"
        job["status"] = "stage_2_triaging"
        _save_job(job)

        sys.path.insert(0, "/app")
        try:
            from classify_intake_screenshot import classify_intake as _clf

            triage = _clf(
                screenshot_path=job.get("saved_png", ""),
                comment=job.get("comment", ""),
                floor_name=job.get("object_name", ""),
                source=job.get("source", "unity"),
            )
            job["triage"] = triage
            job["defect_class"] = triage.get("defect_class", job.get("defect_class", "V3-02"))
        except Exception as exc:
            job["triage_warning"] = str(exc)

        wp = job.get("world_position")
        if isinstance(wp, dict) and all(k in wp for k in ("x", "y", "z")):
            # Verified v5.8.14 axis mapping: Unity (ux, uy, uz) -> Blender (+ux, +uz, +uy)
            job["blender_target_xyz"] = {
                "x": round(float(wp["x"]), 3),
                "y": round(float(wp["z"]), 3),
                "z": round(float(wp["y"]), 3),
            }

        # Cross-floor / connecting-floor detection (prefer feet raycast over FloorDetector, and crosshair hit for primary target)
        feet_obj = str(job.get("floor_under_feet_object") or "")
        standing_floor = _infer_floor_code_from_object(feet_obj, fallback=str(job.get("floor_code") or ""))
        hit_floor = _infer_floor_code_from_object(str(job.get("hit_object_name") or ""), fallback=standing_floor)
        affected: list[str] = []
        for fc in (hit_floor, standing_floor):
            if fc and fc not in affected:
                affected.append(fc)
        job["standing_floor_code"] = standing_floor
        job["hit_floor_code"] = hit_floor
        job["primary_repair_floor"] = hit_floor or standing_floor
        job["affected_floors"] = affected
        job["cross_floor"] = len(affected) > 1
        # Target the actual floor mesh hit by the crosshair/annotation
        if hit_floor:
            job["floor_code"] = hit_floor
            if job.get("hit_object_name") and str(job["hit_object_name"]).lower() not in ("none", "unknown"):
                job["object_name"] = str(job["hit_object_name"])

        job["status"] = "stage_2_triaged"
        _save_job(job)

        # Stage 3: Locate isolated floor model
        job["stage"] = 3
        job["active_agent"] = "uc-repair-orchestrator"
        job["status"] = "stage_3_isolating_floor"
        _save_job(job)

        asset = _find_floor_asset(job["floor_code"], job["object_name"])
        if asset is None:
            job["status"] = "awaiting_floor_blend"
            job["note"] = (
                f"Stage 2 triage complete ({job['defect_class']}). "
                f"Stage {job['floor_code']}.blend or .obj into /opt/corllenium-engine-v3-pc/data/floors/ to auto-run Blender repair."
            )
            _save_job(job)
            return

        job["staged_asset"] = str(asset)

        # Decide Tier 1 (strict local duplicate Z-fight only) vs Tier 2 Specialist 3D Agent (triage-only on VPS)
        comment_low = str(job.get("comment") or "").lower()
        specialist_keywords = (
            "texture", "textur", "sync", "wall", "ceiling", "celing", "celnig", "soffit",
            "hole", "hoel", "gap", "crack", "stair", "floor", "model", "shape", "shapping",
            "cover", "build", "broken", "broekn", "missing", "msising", "rail", "balcony",
            "facade", "exterior", "uv", "strip", "color", "white", "orange", "yellow", "pink",
        )
        zfight_only_keywords = ("z-fight", "zfight", "flicker", "double face", "coplanar")
        is_pure_zfight = any(k in comment_low for k in zfight_only_keywords) and not any(
            k in comment_low for k in specialist_keywords
        )
        triage_only = not is_pure_zfight

        # Stage 4: Per-Floor Isolated Blender Triage / Tier 1 Z-Fight Clean ONLY
        job["stage"] = 4
        job["active_agent"] = "uc-defect-triager" if triage_only else "uc-geometry-fixer"
        job["status"] = "stage_4_triaging_floor_blend" if triage_only else "stage_4_repairing_in_blender"
        job["triage_only"] = triage_only
        _save_job(job)

        out_dir = OUTPUTS_DIR / job["job_id"]
        qa_dir = QA_DIR / job["job_id"]
        cmd = [
            "/usr/bin/blender",
            "--background",
            "--python",
            str(RUNNER_PY),
            "--",
            "--input",
            str(asset),
            "--floor-code",
            job["floor_code"],
            "--job-id",
            job["job_id"],
            "--out-dir",
            str(out_dir),
            "--qa-dir",
            str(qa_dir),
            "--object-name",
            job["object_name"],
        ]
        if triage_only:
            cmd.append("--triage-only")
        if isinstance(wp, dict) and all(k in wp for k in ("x", "y", "z")):
            cmd += [
                "--target-x",
                str(wp["x"]),
                "--target-y",
                str(wp["y"]),
                "--target-z",
                str(wp["z"]),
            ]
        if isinstance(job.get("annotation_bounds"), dict):
            cmd += ["--annotation-json", json.dumps(job["annotation_bounds"])]
        if isinstance(job.get("camera_pose"), dict):
            cmd += ["--camera-json", json.dumps(job["camera_pose"])]

        env = os.environ.copy()
        env.setdefault("DISPLAY", ":99")
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, env=env)
        repair_result: dict[str, Any] | None = None
        for line in proc.stdout.splitlines():
            if line.startswith("V3_REPAIR_RESULT_JSON:"):
                repair_result = json.loads(line.split("V3_REPAIR_RESULT_JSON:", 1)[1])

        if proc.returncode != 0 or not repair_result:
            job["status"] = "stage_4_failed"
            job["blender_stderr"] = (proc.stderr or proc.stdout)[-1200:]
            _save_job(job)
            return

        job["repair_metrics"] = repair_result
        if job.get("saved_png"):
            fname = pathlib.Path(job["saved_png"]).name
            job["intake_image_url"] = f"{PUBLIC_BASE}/api/v3/intake-image/{fname}"
            # Show the REAL in-game F9 annotated screenshot in the BEFORE review slot!
            job["before_image_url"] = job["intake_image_url"]
        elif repair_result.get("before_png"):
            job["before_image_url"] = f"{PUBLIC_BASE}/api/v3/qa-image/{job['job_id']}/before.png"
        if repair_result.get("after_png"):
            job["after_image_url"] = f"{PUBLIC_BASE}/api/v3/qa-image/{job['job_id']}/after.png"

        # Stage 5: Honest Visual QA Gate (NEVER fake PASS on modeling/texture defects!)
        job["stage"] = 5
        job["active_agent"] = "uc-visual-qa-verifier"
        if repair_result.get("mesh_invalid"):
            job["status"] = "stage_5_rejected_invalid_mesh"
            job["qa_verdict"] = "REJECTED_INVALID_MESH"
        elif triage_only or not repair_result.get("auto_fix_applied"):
            job["status"] = "stage_4_needs_specialist_fix"
            job["qa_verdict"] = "NEEDS_SPECIALIST_3D_FIX"
            job["note"] = (
                f"Isolated per-floor raycast dossier ready ({repair_result.get('raycast_hits_count', 0)} hit polys). "
                "Routed to local Specialist 3D Agent on isolated per-floor .blend (zero exterior mutation)."
            )
        else:
            job["status"] = "stage_5_needs_review"
            job["qa_verdict"] = "TIER1_ZFIGHT_CLEANED_NEEDS_VISUAL_CHECK"
        _save_job(job)

    except Exception as exc:
        job["status"] = "worker_error"
        job["error"] = str(exc)
        _save_job(job)


def launch_agent_worker(job: dict[str, Any]) -> None:
    _save_job(job)
    t = threading.Thread(target=_run_pipeline_sync, args=(job,), daemon=True)
    t.start()


def get_job(job_id: str) -> dict[str, Any] | None:
    p = JOBS_DIR / f"{pathlib.Path(job_id).name}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))
