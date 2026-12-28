"""V3 Gold Zero-Exception Gate Checker & Multica Autopilot Feedback Loop.

Compares EVERY CHTM floor in CHTM_ALL12_GOLD_MANIFEST.json strictly against the
locked CHTM 4F* V3 Gold hard gates (NO exceptions allowed!):
  open_edges == 0, coplanar_zfight == 0, zero_area == 0, wire_edges == 0,
  loose == 0, broken_uv == 0/0/0, bbox_drift_mm == 0.000.

With --post-feedback, automatically posts crisp reject-by-default feedback
comments to every failing Multica sub-issue (UCBU-17..27) so agents keep fixing
until every single floor hits 0 across all hard gates!
"""

import argparse
import json
import pathlib
import subprocess
import sys

MANIFEST = pathlib.Path(
    r"E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\04_CHTM_STACKED_TRIAL\CHTM_ORGANIZED_GOLD_OUTPUT\CHTM_ALL12_GOLD_MANIFEST.json"
)
MULTICA = r"C:\Users\Future26\.multica\bin\multica.exe"
PROFILE = "desktop-multica-api.dev-environment.site"
WS_ID = "115ba01a-773f-478e-a2af-9db4284eb720"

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


def evaluate_floor(fl, entry):
    B = entry["B"]
    bm = B.get("metrics", B)
    A = entry["A"]
    fails = []

    def chk_zero(label, val):
        if val != 0:
            fails.append(f"{label}={val} (must be 0)")

    chk_zero("open_edges", bm.get("open_edges", -1))
    chk_zero("coplanar_zfight", bm.get("coplanar_zfight", -1))
    chk_zero("zero_area", bm.get("zero_area", bm.get("zero_area_edit", -1)))
    chk_zero("wire_edges", bm.get("wire_edges", -1))
    chk_zero("loose", bm.get("loose", -1))

    uv = bm.get("broken_uv", bm.get("barcode_uv_after_modifier", {}))
    for k in ("zero_uv", "collapsed", "stretched"):
        chk_zero(f"uv.{k}", uv.get(k, -1))

    drift = abs(float(bm.get("bbox_drift_mm", 999.0)))
    if drift > 0.001:
        fails.append(f"bbox_drift_mm={drift:.3f} (must be 0.000)")

    if fl != "4F" and not A.get("has_under_wall_flooring", False):
        fails.append("A_missing_under_wall_flooring_sheet (verify/build cleaned Flooring_UnderWalls with res_zf=0)")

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
    cmd = [
        MULTICA, "--profile", PROFILE, "--workspace-id", WS_ID,
        "issue", "comment", "add", issue_key, "--content", text,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    # Note: multica.exe prints success status on stderr and JSON on stdout
    ok = ("Comment added" in (res.stderr or "")) or ('"updated_at"' in (res.stdout or ""))
    return ok, (res.stderr or res.stdout)[:160].strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--post-feedback", action="store_true", help="Post reject-by-default comments to failing Multica issues")
    ap.add_argument("--floors", default="", help="Comma-separated floor filter (e.g. 5F,6F)")
    args = ap.parse_args()

    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    floors = [x.strip().upper() for x in args.floors.split(",") if x.strip()] if args.floors else ORDER

    passed = failed = 0
    for fl in floors:
        if fl not in data["floors"]:
            continue
        r = evaluate_floor(fl, data["floors"][fl])
        status = "PASS" if r["pass"] else "FAIL"
        if r["pass"]:
            passed += 1
        else:
            failed += 1
        print(
            f"[{status}] CHTM {fl:2s} ({r['issue']:10s}) | mats={r['mats']} tris={r['tris']} e={r['edit_edges']} "
            f"splits={r['flat_splits']} diags={r['diagonals']} | fails={r['fails']}"
        )
        if args.post_feedback and not r["pass"] and r["issue"].startswith("UCBU-"):
            msg = (
                f"[AUTOPILOT GATE REJECT — CHTM {fl} NOT AT ZERO YET]\n"
                f"CHTM 4F* V3 Gold rule has ZERO exceptions. Current measured gaps on disk:\n"
                + "\n".join(f"- {f}" for f in r["fails"])
                + f"\n\nCurrent counts: mats={r['mats']}, tris={r['tris']}, edit_edges={r['edit_edges']}, "
                f"flat_splits={r['flat_splits']}, coplanar_diags={r['diagonals']}.\n"
                f"Live inspector: http://127.0.0.1:8765/CHTM_ORGANIZED_GOLD_OUTPUT/floor_view.html?floor={fl}\n\n"
                f"REQUIRED TO PASS (do NOT report finished until ALL = 0):\n"
                f"1. Seal every open edge & eliminate every coplanar Z-fight to EXACT 0.\n"
                f"2. Reduce flat_splits & coplanar diagonals as far as mathematically possible while keeping open=0 & area_delta~0.\n"
                f"3. Keep compact V3_NonDestruct_CleanPlanar (NO blind dissolve_verts, NO raw revert).\n"
                f"4. Refresh A/B organized exports, viewer_data/{fl}/* overlays, checklist.json, SHA256s & screenshot for @UC-Independent Floor QA (UCBU-15)."
            )
            ok, note = post_comment(r["issue"], msg)
            print(f"   -> Multica {r['issue']}: {'POSTED' if ok else 'ERR'} ({note})")

    print(f"\nSUMMARY: PASS={passed} FAIL={failed} TOTAL={passed + failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
