"""FastAPI router exposing Engine V3 Studio & VPS n8n endpoints inside `05/api`."""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import sqlite3
import subprocess
import sys

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

router = APIRouter(prefix="/api/v3", tags=["engine-v3"])

REPO_05 = pathlib.Path(__file__).resolve().parents[2]
V3_DIR = REPO_05 / "tools" / "v3_engine"
LEDGER_DIR = V3_DIR / "06_ledger"
DEFECT_DB = LEDGER_DIR / "uc_v3_defect_memory.sqlite"
LESSONS_MD = REPO_05 / "brain" / "wiki" / "lessons" / "harness2-lessons.md"
LOCK_SCRIPT = REPO_05 / "tools" / "v2_error_handlers" / "blender_lock.py"
STATE_MD = REPO_05 / "STATE.md"
QA_ROOT = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\qa_renders\v3_pilot")


def _d_env() -> dict[str, str]:
    env = os.environ.copy()
    tmp = r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\tmp"
    env["TEMP"] = tmp
    env["TMP"] = tmp
    env["TMPDIR"] = tmp
    env["PYTHONPYCACHEPREFIX"] = r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\pycache"
    return env


def _verify_token(x_v3_token: str | None) -> None:
    """Enforce X-V3-Token header when UC_V3_API_TOKEN is set in environment (for VPS n8n)."""
    expected = os.environ.get("UC_V3_API_TOKEN", "").strip()
    if expected and (x_v3_token or "").strip() != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing X-V3-Token header")


@router.get("/audit")
def get_floor_audit() -> dict[str, object]:
    p = LEDGER_DIR / "floor_audit_report.json"
    if not p.exists():
        raise HTTPException(status_code=404, detail="floor_audit_report.json not generated yet.")
    return json.loads(p.read_text(encoding="utf-8"))


@router.get("/ledger")
def get_floors_ledger() -> list[dict[str, object]]:
    p = LEDGER_DIR / "floors_ledger.json"
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding="utf-8"))


@router.get("/brain/stats")
def get_brain_stats() -> dict[str, object]:
    if not DEFECT_DB.exists():
        return {"exists": False}
    con = sqlite3.connect(str(DEFECT_DB))
    stats = {
        "exists": True,
        "defect_classes": con.execute("SELECT COUNT(*) FROM defect_classes").fetchone()[0],
        "owner_error_screenshots": con.execute("SELECT COUNT(*) FROM owner_error_screenshots").fetchone()[0],
        "v3_screenshot_hashes": con.execute("SELECT COUNT(*) FROM v3_screenshot_hashes").fetchone()[0],
        "v3_lessons": con.execute("SELECT COUNT(*) FROM v3_lessons").fetchone()[0],
    }
    con.close()
    return stats


@router.get("/lock")
def get_blender_lock_status() -> dict[str, object]:
    res = subprocess.run(
        [sys.executable, str(LOCK_SCRIPT), "--status"],
        env=_d_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise HTTPException(status_code=500, detail=res.stderr or "lock check failed")
    return json.loads(res.stdout)


@router.get("/state")
def get_loop_state() -> dict[str, object]:
    if not STATE_MD.exists():
        return {"exists": False, "paused": True, "content": ""}
    txt = STATE_MD.read_text(encoding="utf-8")
    return {
        "exists": True,
        "paused": "loop-pause-all: true" in txt,
        "content": txt,
    }


class TogglePauseRequest(BaseModel):
    paused: bool


@router.post("/toggle-pause")
def toggle_loop_pause(req: TogglePauseRequest, x_v3_token: str | None = Header(default=None)) -> dict[str, object]:
    _verify_token(x_v3_token)
    if not STATE_MD.exists():
        raise HTTPException(status_code=404, detail="STATE.md not found")
    txt = STATE_MD.read_text(encoding="utf-8")
    if "loop-pause-all: true" in txt and not req.paused:
        txt = txt.replace("loop-pause-all: true", "loop-pause-all: false", 1)
    elif "loop-pause-all: false" in txt and req.paused:
        txt = txt.replace("loop-pause-all: false", "loop-pause-all: true", 1)
    STATE_MD.write_text(txt, encoding="utf-8")
    return {"ok": True, "paused": "loop-pause-all: true" in txt}


class PilotRequest(BaseModel):
    object_name: str
    blend_path: str = r"E:\Corllenium model backup\01_DEPLOYED_PRODUCTION\01_Campus_Master_Blends\UC-Campus-v5.8.14-FullEnvironment.blend"


@router.post("/pilot/run")
def run_pilot_floor(req: PilotRequest, x_v3_token: str | None = Header(default=None)) -> dict[str, object]:
    """Run Engine V3 on an isolated copy of a single floor object (never mutates source)."""
    _verify_token(x_v3_token)
    res = subprocess.run(
        [
            sys.executable,
            str(V3_DIR / "run_v3_floor_pilot.py"),
            "--blend",
            req.blend_path,
            "--object",
            req.object_name,
        ],
        env=_d_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise HTTPException(status_code=500, detail=(res.stderr or res.stdout)[-1500:])
    idx = res.stdout.find("{")
    return json.loads(res.stdout[idx:]) if idx >= 0 else {"raw": res.stdout}


class ReviewDecision(BaseModel):
    object_name: str
    defect_class: str = "V3-01"
    note: str = ""
    evidence_png: str = ""


def _record_decision(req: ReviewDecision, status: str) -> dict[str, object]:
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    # 1. Update floors_ledger.json latest matching entry
    ledger_p = LEDGER_DIR / "floors_ledger.json"
    if ledger_p.exists():
        ledger = json.loads(ledger_p.read_text(encoding="utf-8"))
        for item in reversed(ledger):
            if item.get("object") == req.object_name:
                item["owner_verdict"] = status
                item["owner_note"] = req.note
                item["reviewed_at_utc"] = now
                break
        ledger_p.write_text(json.dumps(ledger, indent=2), encoding="utf-8")

    # 2. Log into uc_v3_defect_memory.sqlite (self-training Second Brain)
    if DEFECT_DB.exists():
        con = sqlite3.connect(str(DEFECT_DB))
        code = f"V3-REV-{req.object_name}-{int(dt.datetime.now(dt.timezone.utc).timestamp())}"
        con.execute(
            """
            INSERT OR IGNORE INTO v3_lessons (lesson_code, defect_class, floor_name, outcome, summary, evidence_png, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (code, req.defect_class, req.object_name, status, req.note or f"Owner marked {status}", req.evidence_png, now),
        )
        con.commit()
        con.close()

    # 3. On REJECTED, append contrastive lesson to Karpathy wiki
    if status == "REJECTED" and LESSONS_MD.exists():
        entry = f"\n## Lesson ({now[:10]}): {req.object_name} [{req.defect_class}] REJECTED\n- **Reason:** {req.note or 'Owner visual QA rejection'}\n"
        with LESSONS_MD.open("a", encoding="utf-8") as fh:
            fh.write(entry)

    return {"ok": True, "object": req.object_name, "verdict": status, "timestamp_utc": now}


@router.post("/approve")
def approve_floor(req: ReviewDecision, x_v3_token: str | None = Header(default=None)) -> dict[str, object]:
    _verify_token(x_v3_token)
    return _record_decision(req, "APPROVED")


@router.post("/reject")
def reject_floor(req: ReviewDecision, x_v3_token: str | None = Header(default=None)) -> dict[str, object]:
    _verify_token(x_v3_token)
    return _record_decision(req, "REJECTED")


class IntakeClassifyRequest(BaseModel):
    screenshot_path: str = ""
    comment: str = ""
    floor_name: str = "CHTM_1st_floor_obj"
    source: str = "unity"


@router.post("/intake/classify")
def classify_intake_endpoint(req: IntakeClassifyRequest, x_v3_token: str | None = Header(default=None)) -> dict[str, object]:
    _verify_token(x_v3_token)
    res = subprocess.run(
        [
            sys.executable,
            str(V3_DIR / "01_triage" / "classify_intake_screenshot.py"),
            "--screenshot",
            req.screenshot_path,
            "--comment",
            req.comment,
            "--floor",
            req.floor_name,
            "--source",
            req.source,
        ],
        env=_d_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise HTTPException(status_code=500, detail=(res.stderr or res.stdout)[-1000:])
    return json.loads(res.stdout)


class UnitySyncRequest(BaseModel):
    object_name: str
    unity_dir: str = r"E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\03_verified_outputs"
    stem: str = ""
    fbx: bool = True


@router.post("/floor/sync-unity")
def sync_floor_to_unity(req: UnitySyncRequest, x_v3_token: str | None = Header(default=None)) -> dict[str, object]:
    _verify_token(x_v3_token)
    pilot_blend = pathlib.Path(r"E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\02_job_workspaces") / f"{req.object_name}_V3_Pilot_Candidate.blend"
    if not pilot_blend.exists():
        pilot_blend = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\tmp\v3_pilot") / f"{req.object_name}_V3_Pilot_Candidate.blend"
    if not pilot_blend.exists():
        raise HTTPException(status_code=404, detail=f"Isolated pilot blend not found for {req.object_name}. Run pilot first.")
    cmd = [
        r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe",
        "--background",
        "--factory-startup",
        str(pilot_blend),
        "--python",
        str(V3_DIR / "05_visual_qa" / "export_floor_for_unity.py"),
        "--",
        "--object",
        req.object_name,
        "--out-dir",
        req.unity_dir,
    ]
    if req.stem:
        cmd.extend(["--stem", req.stem])
    if req.fbx:
        cmd.append("--fbx")
    res = subprocess.run(cmd, env=_d_env(), capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise HTTPException(status_code=500, detail=(res.stderr or res.stdout)[-1200:])
    for line in res.stdout.splitlines():
        if "V3_UNITY_EXPORT_OK" in line:
            return json.loads(line.split("V3_UNITY_EXPORT_OK", 1)[1].strip())
    return {"ok": True, "stdout": res.stdout[-500:]}


@router.get("/qa-image/{floor_name}/{filename}")
def get_qa_image(floor_name: str, filename: str):
    if ".." in floor_name or ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid path")
    p = QA_ROOT / floor_name / filename
    if not p.exists():
        raise HTTPException(status_code=404, detail="QA image not found")
    return FileResponse(str(p), media_type="image/png")
