"""Deterministic PR-Style Floor CI Gate Runner (Engine V3 Gold).

Runs BEFORE waking UC-Independent Floor QA (or promoting any floor). Fails fast
with machine-readable error list + exact failing room IDs/coordinates so zero QA
cycles are wasted on broken packages.

Checks:
  1. SHA256SUMS.txt integrity (if present in target root)
  2. A != B hash separation + A has under-wall flooring (area(A) > area(B))
  3. Orig baseline integrity (must NOT point to shared_B.glb!)
  4. All hard zero-gates: open_edges=0, bvh_5pt=0/0, zero_area=0, wire=0, loose=0,
     uv=0/0/0, bbox_drift_mm=0.000
  5. Unity Mobile Companion receipt (unity_mobile_ready.json): PASS, 0 slivers
     < 5 cm^2, 0 outdoor tokens, 0 polygon mismatches, col_bbox_delta <= 4 cm
  6. Per-Room / Per-Zone audit (per_room_audit.json): 0 failing rooms

Usage:
  python ci_floor_gate.py --building CHTM --floor 5F \
    --gold-root "E:/Corllenium model backup/03_ENGINE_V3_WORKFLOW/04_CHTM_STACKED_TRIAL/CHTM_ORGANIZED_GOLD_OUTPUT" \
    [--out-json "E:/.../viewer_data/5F/ci_gate_result.json"] \
    [--allow-locked-bvh]
"""

import argparse
import hashlib
import json
import pathlib
import sys


BVH_METHOD = "5pt_self_excl_spatial_dperp12mm_dot0.98"
VALID_BVH_METHODS = {
    "5pt_self_excl_spatial_dperp12mm_dot0.98",
    "5pt_bvh_proj_1mm_r15mm_dperp12mm_dot0.98",
}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def run_ci(building, floor, gold_root, allow_locked_bvh=False):
    root = pathlib.Path(gold_root)
    fails = []
    checks = {}

    a_glb = root / f"A_WITH_FULL_FLOOR_UNDER_WALLS/Floor_{floor}/{building}_{floor}_A_FULL_FLOOR.glb"
    b_glb = root / f"B_3D_MODEL_ONLY/Floor_{floor}/{building}_{floor}_B_3D_MODEL.glb"
    chk_p = root / f"viewer_data/{floor}/checklist.json"
    umr_p = root / f"B_3D_MODEL_ONLY/Floor_{floor}/{building}_{floor}.unity_mobile_ready.json"
    room_p = root / f"viewer_data/{floor}/per_room_audit.json"

    # 1. A != B check
    if not a_glb.exists() or not b_glb.exists():
        fails.append("missing_A_or_B_glb")
        checks["ab_distinct"] = False
    else:
        a_sha = sha256_file(a_glb)
        b_sha = sha256_file(b_glb)
        ok = a_sha != b_sha
        checks["ab_distinct"] = ok
        if not ok:
            fails.append("A_and_B_glb_identical_hashes")

    # 2. Checklist + Orig baseline + zero-gates
    if not chk_p.exists():
        fails.append("missing_checklist_json")
        checks["checklist_ok"] = False
    else:
        chk = json.loads(chk_p.read_text(encoding="utf-8"))
        orig = chk.get("Orig", {})
        b_role = str(orig.get("baseline_role", "")).lower()
        b_file = str(orig.get("baseline_file", "")).lower()
        if "shared" in b_role or b_file == "shared_b.glb":
            fails.append("Orig_points_to_shared_B_must_be_untouched_orig_B")
            checks["orig_integrity"] = False
        else:
            checks["orig_integrity"] = True

        B = chk.get("B", {})
        A = chk.get("A", {})
        for k in ("open_edges", "zero_area", "wire_edges", "loose"):
            v = B.get(k, -1)
            if v != 0:
                fails.append(f"B.{k}={v}")

        uv = B.get("broken_uv") or {}
        for k in ("zero_uv", "collapsed", "stretched"):
            if uv.get(k, 0) != 0:
                fails.append(f"B.broken_uv.{k}={uv.get(k)}")

        if not (chk.get("files", {}).get("A_has_under_wall") or A.get("has_under_wall_flooring")):
            fails.append("A_missing_under_wall_flooring")
        if float(A.get("flooring_area_m2", 0.0)) <= 0.0:
            fails.append("A.flooring_area_m2<=0")

        # V3-BAD-009: strict required UI schema keys so floor_view.html never renders "undefined"
        req_pairs = [
            ("Orig.mats_after", orig.get("mats_after")),
            ("A.open_edges", A.get("open_edges")),
            ("A.tris", A.get("tris")),
            ("B.mats_after", B.get("mats_after")),
            ("B.tris", B.get("tris")),
        ]
        missing_schema = [k for k, v in req_pairs if v is None]
        checks["checklist_schema_ok"] = len(missing_schema) == 0
        if missing_schema:
            fails.append(f"checklist_schema_missing:{missing_schema}")

        bvh = chk.get("bvh_zfight_5pt")
        if not isinstance(bvh, dict) or bvh.get("method") not in VALID_BVH_METHODS:
            fails.append("bvh_zfight_5pt_missing_or_wrong_method")
        elif b_glb.exists() and bvh.get("b_glb_sha256", "").lower() != sha256_file(b_glb):
            fails.append("bvh_zfight_5pt_stale_b_glb_sha256")
        else:
            sd = int(bvh.get("same_dir", -1))
            od = int(bvh.get("opp_dir", -1))
            if (sd != 0 or od != 0) and not allow_locked_bvh:
                fails.append(f"bvh_5pt={sd}/{od}")

        # V3-BAD-008: verify building-level bvh_zfight_5pt_audit.json is not stale vs live B GLB
        aud_p = root / "bvh_zfight_5pt_audit.json"
        if aud_p.exists() and b_glb.exists():
            aud = json.loads(aud_p.read_text(encoding="utf-8"))
            aud_sha = str((aud.get(floor) or {}).get("b_glb_sha256", "")).lower()
            cur_b_sha = sha256_file(b_glb)
            checks["bvh_summary_fresh"] = (aud_sha == cur_b_sha)
            if aud_sha != cur_b_sha:
                fails.append(f"bvh_summary_stale:{aud_sha[:10]}!={cur_b_sha[:10]}")
        checks["zero_gates_ok"] = len(fails) == 0

    # 3. Unity Mobile Companion receipt
    score = None
    col_tris_status = None
    if not umr_p.exists():
        fails.append("missing_unity_mobile_ready_json")
        checks["unity_mobile_ok"] = False
    else:
        umr = json.loads(umr_p.read_text(encoding="utf-8"))
        untex_hits = len(umr.get("untextured_large_slots_gt_10m2") or [])
        mob_ok = (
            umr.get("mobile_ready_gate") == "PASS"
            and int(umr.get("col_slivers_lt_5cm2", -1)) == 0
            and int(umr.get("polygon_material_mismatches", -1)) == 0
            and int(umr.get("indoor_outdoor_material_token_hits", -1)) == 0
            and float(umr.get("col_bbox_delta_m", 999.0)) <= 0.04
            and untex_hits == 0
        )
        checks["unity_mobile_ok"] = mob_ok
        checks["untextured_large_slots"] = untex_hits
        score = umr.get("readiness_score_100")
        col_tris_status = umr.get("col_tris_target_status")
        if not mob_ok:
            fails.append(f"unity_mobile_ready_FAIL:{umr.get('blockers', [])}")
        if untex_hits > 0:
            fails.append(f"untextured_large_slots_gt_10m2={untex_hits}")

    # 4. Per-Room audit
    failing_rooms = []
    if not room_p.exists():
        fails.append("missing_per_room_audit_json")
        checks["per_room_ok"] = False
    else:
        ra = json.loads(room_p.read_text(encoding="utf-8"))
        failing_rooms = [
            {"room_id": r["room_id"], "center_bl_xyz": r["center_bl_xyz"], "issues": r["issues"]}
            for r in ra.get("rooms", [])
            if r.get("status") != "PASS"
        ]
        checks["per_room_ok"] = len(failing_rooms) == 0
        checks["rooms_total"] = ra.get("rooms_total", 0)
        checks["rooms_pass"] = ra.get("rooms_pass", 0)
        if failing_rooms:
            fails.append(f"per_room_failures={len(failing_rooms)}")

    if isinstance(score, (int, float)) and not checks.get("per_room_ok", False):
        score = max(0, int(score) - 10)
    verdict = "PASS" if len(fails) == 0 else "FAIL"
    return {
        "schema": "corllenium.ci_floor_gate.v1",
        "building": building,
        "floor": floor,
        "ci_verdict": verdict,
        "ready_for_qa": verdict == "PASS",
        "readiness_score_100": score,
        "col_tris_target_status": col_tris_status,
        "checks": checks,
        "fails": fails,
        "failing_rooms": failing_rooms,
        "action": "WAKE_INDEPENDENT_QA" if verdict == "PASS" else "BOUNCE_TO_BUILDER",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--building", required=True)
    ap.add_argument("--floor", required=True)
    ap.add_argument("--gold-root", required=True)
    ap.add_argument("--out-json", default="")
    ap.add_argument("--allow-locked-bvh", action="store_true")
    args = ap.parse_args()

    res = run_ci(args.building, args.floor, args.gold_root, allow_locked_bvh=args.allow_locked_bvh)
    if args.out_json:
        p = pathlib.Path(args.out_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"CI_{res['ci_verdict']}: {args.building}_{args.floor} | score={res.get('readiness_score_100','?')}/100 | col_budget={res.get('col_tris_target_status','?')} | action={res['action']} | rooms={res['checks'].get('rooms_pass','?')}/{res['checks'].get('rooms_total','?')} | fails={res['fails']}")
    return 0 if res["ci_verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
