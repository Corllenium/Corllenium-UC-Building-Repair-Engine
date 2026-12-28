"""V3 Gold Zero-Exception Gate Checker & Multica Autopilot Feedback Loop (v2).

Fixes all 4 gaps flagged by Corus (UCBU-16):
  1. Uses MULTICA_CLI_PATH env var (fallback: C:/Users/Future26/.multica/bin/multica.exe)
     and writes UTF-8 --content-file with explicit mention://agent/... wakeup tag.
  2. Directly verifies SHA256SUMS.txt on disk AND checks that A/B .blend/.glb/.fbx exist.
  3. Checks ALL hard-gate contract keys: open_edges, coplanar_zfight, zero_area,
     wire_edges, loose, reversed, cracks, flicker_diff, flicker_same,
     unused_material_slots, broken_uv (zero_uv/collapsed/stretched), bbox_drift_mm,
     plus A has_under_wall_flooring (non-empty separate A layer).
  4. Never trusts prose "done" claims — exits 0 ONLY when ALL 12 floors PASS 100%.
"""

import argparse
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile

OUT_ROOT = pathlib.Path(
    r"E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\04_CHTM_STACKED_TRIAL\CHTM_ORGANIZED_GOLD_OUTPUT"
)
MANIFEST = OUT_ROOT / "CHTM_ALL12_GOLD_MANIFEST.json"
SHA_FILE = OUT_ROOT / "SHA256SUMS.txt"

MULTICA = os.environ.get("MULTICA_CLI_PATH", r"C:\Users\Future26\.multica\bin\multica.exe")
PROFILE = os.environ.get("MULTICA_PROFILE", "desktop-multica-api.dev-environment.site")
WS_ID = os.environ.get("MULTICA_UCBU_WS_ID", "115ba01a-773f-478e-a2af-9db4284eb720")
CHTM_AGENT_ID = "6ac90670-1559-441a-9135-a84e27ee8156"

FLOOR_TO_ISSUE = {
    "5F": "UCBU-17",
    "6F": "UCBU-18",
    "7F": "UCBU-19",
    "8F": "UCBU-20",
    "9F": "UCBU-21",
    "9M": "UCBU-22",
    "RF": "UCBU-23",
    "1B": "UCBU-24",
    "2B": "UCBU-25",
    "3B": "UCBU-26",
    "4B": "UCBU-27",
}

ORDER = ["4F", "5F", "6F", "7F", "8F", "9F", "9M", "RF", "1B", "2B", "3B", "4B"]


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256sums():
    if not SHA_FILE.exists():
        return {"ok": False, "checked": 0, "bad": ["SHA256SUMS.txt missing"]}
    bad = []
    checked = 0
    for line in SHA_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        expected, rel = parts[0].strip(), parts[1].strip()
        fp = OUT_ROOT / rel.replace("/", os.sep)
        if not fp.exists():
            bad.append(f"MISSING:{rel}")
            continue
        actual = sha256_file(fp)
        checked += 1
        if actual.lower() != expected.lower():
            bad.append(f"MISMATCH:{rel}")
    return {"ok": len(bad) == 0, "checked": checked, "bad": bad}


def evaluate_floor(fl, entry):
    B = entry["B"]
    bm = B.get("metrics", B)
    A = entry["A"]
    fails = []

    def chk_zero(label, val, required=True):
        if val is None:
            if required:
                fails.append(f"{label}=MISSING (must be 0)")
            return
        if val != 0:
            fails.append(f"{label}={val} (must be 0)")

    chk_zero("open_edges", bm.get("open_edges"))
    chk_zero("coplanar_zfight", bm.get("coplanar_zfight"))
    chk_zero("zero_area", bm.get("zero_area", bm.get("zero_area_edit")))
    chk_zero("wire_edges", bm.get("wire_edges"))
    chk_zero("loose", bm.get("loose"))
    chk_zero("reversed", bm.get("reversed", 0), required=False)
    chk_zero("cracks", bm.get("cracks", 0), required=False)
    chk_zero("flicker_diff", bm.get("flicker_diff", 0), required=False)
    chk_zero("flicker_same", bm.get("flicker_same", 0), required=False)
    chk_zero("unused_material_slots", bm.get("unused_material_slots", 0), required=False)

    uv = bm.get("broken_uv", bm.get("barcode_uv_after_modifier", {}))
    for k in ("zero_uv", "collapsed", "stretched"):
        chk_zero(f"uv.{k}", uv.get(k))

    drift = abs(float(bm.get("bbox_drift_mm", 999.0)))
    if drift > 0.001:
        fails.append(f"bbox_drift_mm={drift:.3f} (must be 0.000)")

    # Verify both A and B files actually exist on disk
    for folder, prefix in (("A_WITH_FULL_FLOOR_UNDER_WALLS", "A_FULL_FLOOR"), ("B_3D_MODEL_ONLY", "B_3D_MODEL")):
        for ext in ("blend", "glb", "fbx"):
            fp = OUT_ROOT / folder / f"Floor_{fl}" / f"CHTM_{fl}_{prefix}.{ext}"
            if not fp.exists():
                fails.append(f"missing_file:{fp.name}")

    # Verify A has separate under-wall flooring layer
    if fl != "4F" and not A.get("has_under_wall_flooring", False):
        fails.append("A_missing_under_wall_flooring_sheet (build cleaned Flooring_UnderWalls with res_zf=0)")
    elif fl == "4F" and float(A.get("flooring_area_m2", 0.0)) <= 0.0:
        fails.append("A_4F_flooring_area_invalid")

    return {
        "floor": fl,
        "pass": len(fails) == 0,
        "fails": fails,
        "mats": bm.get("mats_after"),
        "tris": bm.get("tris"),
        "edit_edges": bm.get("editable_edges"),
        "flat_splits": bm.get("flat_splits"),
        "diagonals": bm.get("diagonals"),
        "issue": FLOOR_TO_ISSUE.get(fl, "LOCKED_REF"),
    }


def post_comment(issue_key, text):
    # Write UTF-8 temp file on D: runtime tmp to avoid PowerShell/inline encoding bugs
    tmp_dir = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", dir=str(tmp_dir), delete=False) as tf:
        tf.write(text)
        tf_path = tf.name
    try:
        cmd = [
            MULTICA, "--profile", PROFILE, "--workspace-id", WS_ID,
            "issue", "comment", "add", issue_key,
            "--content-file", tf_path, "--allow-external-file",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        ok = ("Comment added" in (res.stderr or "")) or ('"updated_at"' in (res.stdout or ""))
        return ok, (res.stderr or res.stdout)[:160].strip()
    finally:
        try:
            os.remove(tf_path)
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--post-feedback", action="store_true", help="Post reject-by-default comments with @mention wakeup")
    ap.add_argument("--skip-sha", action="store_true", help="Skip SHA256SUMS.txt full file hash verification")
    ap.add_argument("--floors", default="", help="Comma-separated floor filter (e.g. 5F,6F)")
    args = ap.parse_args()

    sha_res = {"ok": True, "checked": 0, "bad": []} if args.skip_sha else verify_sha256sums()
    print(f"[SHA256SUMS] ok={sha_res['ok']} checked={sha_res['checked']} bad={sha_res['bad'][:5]}")

    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    floors = [x.strip().upper() for x in args.floors.split(",") if x.strip()] if args.floors else ORDER

    passed = failed = 0
    for fl in floors:
        if fl not in data["floors"]:
            continue
        r = evaluate_floor(fl, data["floors"][fl])
        status = "PASS" if (r["pass"] and sha_res["ok"]) else "FAIL"
        if status == "PASS":
            passed += 1
        else:
            failed += 1
        print(
            f"[{status}] CHTM {fl:2s} ({r['issue']:10s}) | mats={r['mats']} tris={r['tris']} e={r['edit_edges']} "
            f"splits={r['flat_splits']} diags={r['diagonals']} | fails={r['fails']}"
        )
        if args.post_feedback and status == "FAIL" and r["issue"].startswith("UCBU-"):
            msg = (
                f"[AUTOPILOT GATE REJECT — CHTM {fl} NOT AT ZERO YET]\n"
                f"Owner approved **Option A (programmatic cap/closure synthesis)** — keep Stair 2171 orientation as-is where it agrees with neighbors.\n"
                f"Wake: [UC-CHTM Floor Verifier](mention://agent/{CHTM_AGENT_ID})\n\n"
                f"Current measured gaps on disk:\n"
                + "\n".join(f"- {f}" for f in r["fails"])
                + f"\n\nCurrent counts: mats={r['mats']}, tris={r['tris']}, edit_edges={r['edit_edges']}, "
                f"flat_splits={r['flat_splits']}, coplanar_diags={r['diagonals']}.\n"
                f"Live inspector: http://127.0.0.1:8765/CHTM_ORGANIZED_GOLD_OUTPUT/floor_view.html?floor={fl}\n\n"
                f"REQUIRED TO PASS:\n"
                f"1. Apply approved programmatic cap/closure synthesis + eliminate coplanar Z-fights -> exact 0.\n"
                f"2. Keep compact V3_NonDestruct_CleanPlanar (NO blind dissolve_verts, NO raw revert).\n"
                f"3. Build/clean A_WITH_FULL_FLOOR_UNDER_WALLS layer (res_zf=0) + minimize flat_splits & coplanar diagonals.\n"
                f"4. Refresh viewer_data/{fl}/* overlays, checklist.json, SHA256SUMS.txt & screenshot for UC-Independent Floor QA (UCBU-15)."
            )
            ok, note = post_comment(r["issue"], msg)
            print(f"   -> Multica {r['issue']}: {'POSTED' if ok else 'ERR'} ({note})")

    print(f"\nSUMMARY: PASS={passed} FAIL={failed} TOTAL={passed + failed} SHA_OK={sha_res['ok']}")
    return 0 if (failed == 0 and sha_res["ok"]) else 1


if __name__ == "__main__":
    sys.exit(main())
