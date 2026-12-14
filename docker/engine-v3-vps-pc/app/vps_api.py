"""Standalone Online Engine V3 API + Web Studio + Second Brain for VPS Agent PC."""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import sqlite3
import subprocess

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

app = FastAPI(title="UC Engine V3 Online Agent PC", version="3.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

DATA_DIR = pathlib.Path(os.environ.get("V3_DATA_DIR", "/data"))
DEFECT_DB = DATA_DIR / "uc_v3_defect_memory.sqlite"
AUDIT_JSON = DATA_DIR / "floor_audit_report.json"
LEDGER_JSON = DATA_DIR / "floors_ledger.json"
STATE_JSON = DATA_DIR / "state.json"
QA_DIR = DATA_DIR / "qa_renders"
UI_HTML = pathlib.Path("/app/studio.html")


def _read_state() -> dict[str, object]:
    if STATE_JSON.exists():
        return json.loads(STATE_JSON.read_text(encoding="utf-8"))
    return {"paused": False, "active_floor": "CHTM_F01", "blender_gui": True}


@app.get("/", response_class=HTMLResponse)
def studio_home():
    if UI_HTML.exists():
        return HTMLResponse(UI_HTML.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>UC Engine V3 Online Agent PC</h1><p>API live at /api/v3/health</p>")


@app.get("/api/v3/health")
def health() -> dict[str, object]:
    return {
        "status": "ok",
        "service": "corllenium-engine-v3-pc",
        "novnc_ready": True,
        "blender_installed": pathlib.Path("/usr/bin/blender").exists(),
        "second_brain_db": DEFECT_DB.exists(),
    }


@app.get("/api/v3/state")
def get_state() -> dict[str, object]:
    return _read_state()


@app.get("/api/v3/lock")
def get_lock() -> dict[str, object]:
    return {
        "locked": False,
        "safe_for_headless_write": True,
        "agent_pc_isolated": True,
        "blender_gui_processes": [{"mode": "isolated_novnc_agent_pc"}],
    }


@app.get("/api/v3/audit")
def get_audit() -> dict[str, object]:
    if not AUDIT_JSON.exists():
        return {"floors_scanned": 0, "floors": []}
    return json.loads(AUDIT_JSON.read_text(encoding="utf-8"))


@app.get("/api/v3/ledger")
def get_ledger() -> list[dict[str, object]]:
    if not LEDGER_JSON.exists():
        return []
    return json.loads(LEDGER_JSON.read_text(encoding="utf-8"))


@app.get("/api/v3/brain/stats")
def get_brain_stats() -> dict[str, object]:
    if not DEFECT_DB.exists():
        return {"exists": False}
    con = sqlite3.connect(str(DEFECT_DB))
    out = {
        "exists": True,
        "defect_classes": con.execute("SELECT COUNT(*) FROM defect_classes").fetchone()[0],
        "owner_error_screenshots": con.execute("SELECT COUNT(*) FROM owner_error_screenshots").fetchone()[0],
        "v3_screenshot_hashes": con.execute("SELECT COUNT(*) FROM v3_screenshot_hashes").fetchone()[0],
        "v3_lessons": con.execute("SELECT COUNT(*) FROM v3_lessons").fetchone()[0],
    }
    con.close()
    return out


class ClassifyReq(BaseModel):
    comment: str = ""
    floor_name: str = "CHTM_1st_floor_obj"
    source: str = "unity"


@app.post("/api/v3/intake/classify")
def classify_intake(req: ClassifyReq) -> dict[str, object]:
    import sys
    sys.path.insert(0, "/app")
    from classify_intake_screenshot import classify_intake as _clf
    return _clf(screenshot_path="", comment=req.comment, floor_name=req.floor_name, source=req.source)


class OpenBlenderReq(BaseModel):
    floor_file: str = "CHTM_F01.blend"


@app.post("/api/v3/agent-pc/open-floor")
def open_floor_in_agent_blender(req: OpenBlenderReq) -> dict[str, object]:
    """Open a floor .blend live inside the AI Agent's noVNC Blender desktop."""
    target = DATA_DIR / "floors" / pathlib.Path(req.floor_file).name
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"Floor file {target.name} not staged in /data/floors/")
    env = os.environ.copy()
    env["DISPLAY"] = ":99"
    subprocess.Popen(["/usr/bin/blender", str(target)], env=env)
    return {"ok": True, "opened": target.name, "display": ":99", "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat()}


@app.get("/api/v3/qa-image/{floor_name}/{filename}")
def qa_image(floor_name: str, filename: str):
    p = QA_DIR / pathlib.Path(floor_name).name / pathlib.Path(filename).name
    if not p.exists():
        raise HTTPException(status_code=404, detail="QA image not found")
    return FileResponse(str(p), media_type="image/png")
