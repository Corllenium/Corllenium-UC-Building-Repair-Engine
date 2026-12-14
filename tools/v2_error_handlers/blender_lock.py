#!/usr/bin/env python3
"""Cross-process Single-Owner Blender Lock for UC Building Repair agents.

Prevents headless `blender -b` writes from colliding with live GUI Blender
(`rust-blender-mcp`) or concurrent repair loops, and pins temporary runtime
directories to D:/SOFTWARE/AI TOOLS SETUP/python-runtime.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys

LOCK_DIR = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\locks")
LOCK_FILE = LOCK_DIR / "blender-repair.lock"
STALE_SECONDS = 3600  # 1 hour default staleness threshold


def _detect_running_blender() -> list[dict[str, object]]:
    """Return running blender.exe processes (PID + command line) on Windows."""
    if os.name != "nt":
        return []
    ps_cmd = (
        "Get-CimInstance Win32_Process -Filter \"Name='blender.exe'\" "
        "| Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        raw = (proc.stdout or "").strip()
        if not raw:
            return []
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            parsed = [parsed]
        out: list[dict[str, object]] = []
        for item in parsed:
            cmd = str(item.get("CommandLine") or "")
            is_bg = (" -b " in f" {cmd} ") or ("--background" in cmd)
            out.append(
                {
                    "pid": int(item.get("ProcessId", 0)),
                    "mode": "headless" if is_bg else "gui",
                    "command_line": cmd[:240],
                }
            )
        return out
    except Exception as exc:
        return [{"pid": -1, "mode": "unknown", "error": str(exc)}]


def _read_lock() -> dict[str, object] | None:
    if not LOCK_FILE.exists():
        return None
    try:
        return json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"corrupt": True, "path": str(LOCK_FILE)}


def _is_stale(data: dict[str, object]) -> bool:
    ts = data.get("acquired_at_utc")
    if not isinstance(ts, str):
        return False
    try:
        acquired = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        age = (dt.datetime.now(dt.timezone.utc) - acquired).total_seconds()
        return age > STALE_SECONDS
    except Exception:
        return False


def cmd_status() -> int:
    lock = _read_lock()
    procs = _detect_running_blender()
    gui_procs = [p for p in procs if p.get("mode") == "gui"]
    bg_procs = [p for p in procs if p.get("mode") == "headless"]
    blocked = bool(lock and not _is_stale(lock)) or bool(gui_procs) or bool(bg_procs)
    payload = {
        "lock_file": str(LOCK_FILE),
        "locked": bool(lock),
        "lock_stale": bool(lock and _is_stale(lock)),
        "lock_data": lock,
        "blender_gui_processes": gui_procs,
        "blender_headless_processes": bg_procs,
        "safe_for_headless_write": not blocked,
    }
    print(json.dumps(payload, indent=2))
    return 0


def cmd_acquire(owner: str, target: str, force: bool) -> int:
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    existing = _read_lock()
    procs = _detect_running_blender()
    gui_procs = [p for p in procs if p.get("mode") == "gui"]
    bg_procs = [p for p in procs if p.get("mode") == "headless"]

    if not force:
        if existing and not _is_stale(existing):
            print(
                json.dumps(
                    {
                        "ok": False,
                        "reason": "lock_held",
                        "existing": existing,
                    },
                    indent=2,
                )
            )
            return 2
        if gui_procs or bg_procs:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "reason": "blender_process_active",
                        "blender_gui_processes": gui_procs,
                        "blender_headless_processes": bg_procs,
                    },
                    indent=2,
                )
            )
            return 2

    payload = {
        "owner": owner,
        "target": target,
        "pid": os.getpid(),
        "acquired_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    LOCK_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "lock_file": str(LOCK_FILE), "lock": payload}, indent=2))
    return 0


def cmd_release(owner: str | None) -> int:
    existing = _read_lock()
    if not existing:
        print(json.dumps({"ok": True, "released": False, "reason": "not_locked"}))
        return 0
    if owner and existing.get("owner") not in (None, owner):
        print(
            json.dumps(
                {
                    "ok": False,
                    "reason": "owner_mismatch",
                    "held_by": existing.get("owner"),
                    "requested_by": owner,
                },
                indent=2,
            )
        )
        return 2
    LOCK_FILE.unlink(missing_ok=True)
    print(json.dumps({"ok": True, "released": True, "lock_file": str(LOCK_FILE)}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Single-owner Blender lock helper.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--status", action="store_true", help="Print lock and Blender process status as JSON.")
    group.add_argument("--acquire", action="store_true", help="Acquire single-owner headless lock.")
    group.add_argument("--release", action="store_true", help="Release single-owner headless lock.")
    parser.add_argument("--owner", default="uc-repair-agent", help="Agent or script name owning the lock.")
    parser.add_argument("--target", default="ALL8/MAIN_INFRA", help="Target .blend or build scope.")
    parser.add_argument("--force", action="store_true", help="Override stale lock or active check (use with care).")
    args = parser.parse_args()

    if args.status:
        return cmd_status()
    if args.acquire:
        return cmd_acquire(args.owner, args.target, args.force)
    if args.release:
        return cmd_release(args.owner)
    return 1


if __name__ == "__main__":
    sys.exit(main())
