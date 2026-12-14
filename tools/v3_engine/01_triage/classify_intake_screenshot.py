#!/usr/bin/env python3
"""Stage 2 — Second Brain Screenshot + Comment Defect Classifier (`05`).

Matches an uploaded Unity / Blender / Design Studio screenshot + owner comment
against `uc_v3_defect_memory.sqlite` (2,265+ indexed screenshots, 39 defect
classes, 197+ OpenCV 64-bit dHashes, and Harness² lessons) and recommends the
exact isolated Engine V3 repair stages for that floor.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sqlite3
import sys

import cv2
import numpy as np

DEFECT_DB = pathlib.Path(
    r"D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\tools\v3_engine\06_ledger\uc_v3_defect_memory.sqlite"
)

KEYWORD_CLASS_HINTS: list[tuple[str, str, tuple[str, ...], list[str]]] = [
    ("U3-01", "unity_runtime_gate", ("pass through", "walk through", "fall through", "collision", "collider", "stepthrough", "no wall collision"), ["03_unity_collider_gate", "05_visual_qa"]),
    ("U3-02", "engine_v3_geometry", ("z-fighting", "zfighting", "flicker", "jagged", "roof beam", "eaves", "sub-slab", "twin"), ["02_planar_cleaner", "05_visual_qa"]),
    ("U3-03", "unity_runtime_gate", ("3d map", "map focus", "floor isolation", "floating slab", "off-center chunk", "floormanager"), ["03_unity_map_isolation_gate", "05_visual_qa"]),
    ("U3-04", "default_mesh_texture_indicator", ("sandpaper", "speckled", "coarse grey", "plastic white", "texture clash", "railing texture", "concrete noise"), ["04_texture_uv_auditor", "05_visual_qa"]),
    ("U3-05", "engine_v3_geometry", ("court", "sideline", "purplish", "pink floor", "inverted normal", "basketball"), ["02_planar_cleaner", "04_texture_uv_auditor", "05_visual_qa"]),
    ("U3-06", "default_mesh_texture_indicator", ("wood plank", "wrong texture", "corridor texture", "wood strip", "misassigned"), ["04_texture_uv_auditor", "05_visual_qa"]),
    ("U3-07", "unity_runtime_gate", ("outdoors", "minimap", "campus minimap", "upper gallery", "floor detector"), ["03_unity_minimap_gate", "05_visual_qa"]),
    ("U3-08", "engine_v3_geometry", ("doorway", "jamb", "end-cap", "end cap", "cutout edge"), ["03_corner_welder", "05_visual_qa"]),
    ("U3-09", "engine_v3_geometry", ("stair riser", "stringer", "handrail", "staircase gap", "missing riser"), ["03_corner_welder", "05_visual_qa"]),
    ("V3-01", "engine_v3_geometry", ("plinth", "baseboard", "corner", "white line", "vertical slit", "bleed"), ["03_corner_welder", "05_visual_qa"]),
    ("V3-02", "engine_v3_geometry", ("lines", "wireframe", "comb", "ngon", "diagonal", "sliver", "radial", "fan", "too many lines"), ["02_planar_cleaner", "03_corner_welder", "05_visual_qa"]),
    ("V3-03", "default_mesh_texture_indicator", ("uv", "tile", "rotated", "direction", "flooring", "texture align", "sync"), ["04_texture_uv_auditor", "05_visual_qa"]),
    ("V3-04", "engine_v3_geometry", ("ceiling", "ceramic", "balcony ceiling", "soffit", "patch"), ["02_planar_cleaner", "04_texture_uv_auditor", "05_visual_qa"]),
    ("V3-05", "engine_v3_geometry", ("roof", "parapet", "fascia", "wedge", "slanted", "glitch"), ["02_planar_cleaner", "05_visual_qa"]),
    ("V3-06", "default_mesh_texture_indicator", ("ground", "grass", "asphalt", "overwrit", "original texture", "skirt"), ["04_texture_uv_auditor", "05_visual_qa"]),
    ("V3-07", "engine_v3_geometry", ("below ground", "under", "curb", "pillar", "slice gap", "hanging"), ["03_corner_welder", "05_visual_qa"]),
    ("V3-08", "engine_v3_geometry", ("brs", "hole", "opening", "missing wall", "gap", "not connected"), ["03_corner_welder", "05_visual_qa"]),
]


def _compute_dhash(img_path: pathlib.Path) -> str:
    try:
        data = np.fromfile(str(img_path), dtype=np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
        if img is None:
            return ""
        resized = cv2.resize(img, (9, 8), interpolation=cv2.INTER_AREA)
        diff = resized[:, 1:] > resized[:, :-1]
        bits = 0
        for b in diff.flatten():
            bits = (bits << 1) | int(bool(b))
        return f"{bits:016x}"
    except Exception:
        return ""


def _hamming(h1: str, h2: str) -> int:
    if not h1 or not h2 or len(h1) != len(h2):
        return 64
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def classify_intake(
    screenshot_path: str = "",
    comment: str = "",
    floor_name: str = "",
    source: str = "unity",
) -> dict[str, object]:
    text = f"{comment} {floor_name}".lower()
    scores: dict[str, float] = {}
    stage_map: dict[str, list[str]] = {}
    lane_map: dict[str, str] = {}
    for cls_id, lane, tokens, stages in KEYWORD_CLASS_HINTS:
        stage_map[cls_id] = stages
        lane_map[cls_id] = lane
        hits = sum(1 for t in tokens if t in text)
        if hits:
            scores[cls_id] = hits * 0.35

    similar: list[dict[str, object]] = []
    qh = ""
    if screenshot_path:
        p = pathlib.Path(screenshot_path)
        if p.exists():
            qh = _compute_dhash(p)

    classes_meta: dict[str, dict[str, str]] = {}
    lessons: list[dict[str, str]] = []
    if DEFECT_DB.exists():
        con = sqlite3.connect(str(DEFECT_DB))
        for cid, name, sev, recipe, target in con.execute(
            "SELECT id, name, severity, fix_recipe, loopback_target FROM defect_classes"
        ).fetchall():
            classes_meta[cid] = {
                "id": cid,
                "name": name,
                "severity": sev,
                "fix_recipe": recipe,
                "loopback_target": target,
            }

        if qh:
            rows = con.execute(
                """
                SELECT h.screenshot_id, h.dhash, s.source, s.filename, s.abs_path, s.defect_id
                FROM v3_screenshot_hashes h
                JOIN owner_error_screenshots s ON s.id = h.screenshot_id
                """
            ).fetchall()
            scored_imgs = []
            for sid, dh, src, fname, apath, did in rows:
                dist = _hamming(qh, dh)
                scored_imgs.append(
                    {
                        "hamming_dist": dist,
                        "similarity_pct": round((1.0 - dist / 64.0) * 100.0, 1),
                        "source": src,
                        "filename": fname,
                        "abs_path": apath,
                        "defect_id": did or "",
                    }
                )
            scored_imgs.sort(key=lambda x: x["hamming_dist"])
            similar = scored_imgs[:5]
            for m in similar[:3]:
                did = str(m["defect_id"])
                if did and m["hamming_dist"] <= 18:
                    scores[did] = scores.get(did, 0.0) + (1.0 - m["hamming_dist"] / 64.0)

        for lc, dc, fl, outc, summ in con.execute(
            "SELECT lesson_code, defect_class, floor_name, outcome, summary FROM v3_lessons ORDER BY id DESC LIMIT 12"
        ).fetchall():
            lessons.append(
                {
                    "lesson_code": lc,
                    "defect_class": dc,
                    "floor_name": fl,
                    "outcome": outc,
                    "summary": summ,
                }
            )
        con.close()

    if scores:
        best_class = max(scores.items(), key=lambda kv: kv[1])[0]
        confidence = min(0.96, round(0.55 + scores[best_class] * 0.25, 2))
    else:
        best_class = "V3-02"
        confidence = 0.50

    meta = classes_meta.get(best_class, {"id": best_class, "name": best_class, "severity": "medium", "fix_recipe": "", "loopback_target": "02_planar_cleaner"})
    recommended_stages = stage_map.get(best_class, ["02_planar_cleaner", "03_corner_welder", "04_texture_uv_auditor", "05_visual_qa"])
    relevant_lessons = [l for l in lessons if l["defect_class"] == best_class or l["floor_name"] in (floor_name, "ALL8")][:5]

    return {
        "source": source,
        "floor_name": floor_name,
        "comment": comment,
        "dhash": qh,
        "defect_class": best_class,
        "class_name": meta["name"],
        "severity": meta["severity"],
        "confidence": confidence,
        "target_lane": lane_map.get(best_class, "engine_v3_geometry"),
        "fix_recipe": meta["fix_recipe"],
        "recommended_stages": recommended_stages,
        "similar_screenshots": similar,
        "relevant_lessons": relevant_lessons,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Classify an intake screenshot + comment via Engine V3 Second Brain.")
    parser.add_argument("--screenshot", default="", help="Path to uploaded screenshot PNG/JPG.")
    parser.add_argument("--comment", default="", help="Owner defect description.")
    parser.add_argument("--floor", default="CHTM_1st_floor_obj", help="Target floor object name.")
    parser.add_argument("--source", default="unity", help="Origin: unity | blender | studio.")
    args = parser.parse_args()
    print(json.dumps(classify_intake(args.screenshot, args.comment, args.floor, args.source), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
