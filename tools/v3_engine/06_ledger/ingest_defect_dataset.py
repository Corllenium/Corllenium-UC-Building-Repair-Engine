#!/usr/bin/env python3
"""Engine V3 Visual Defect Memory Indexer & Query CLI (`05`).

Self-contained in `05-Corllenium-UC-Building-Repair-Engine`:
1. Migrates `studio-defect-kb.sqlite` (695 screenshots, 31 classes, 100 incidents,
   792 polish runs) into `05/tools/v3_engine/06_ledger/uc_v3_defect_memory.sqlite`.
2. Seeds the 8 Engine V3 systemic defect classes (`V3-01`..`V3-08`).
3. Indexes recent Antigravity `.user_uploaded/` screenshots (`d9594320`, `cf585ea4`)
   and `Z:/PC-4-STORAGE/UC-REFERENCE-MEDIA` as lightweight path pointers + 64-bit
   OpenCV dHash perceptual hashes (zero raw image copying onto C:).
4. Provides `--query <text>` and `--match-image <path>` for specialized agents.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import shutil
import sqlite3
import sys

import cv2
import numpy as np

LEGACY_KB = pathlib.Path(r"D:\PROJECTS\01-Corllenium-Agent-Hub\memory\studio-defect-kb.sqlite")
TARGET_DB = pathlib.Path(
    r"D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\tools\v3_engine\06_ledger\uc_v3_defect_memory.sqlite"
)

SCAN_SOURCES = [
    ("antigravity_d9594320", pathlib.Path(r"C:\Users\Future26\.gemini\antigravity\brain\d9594320-fd1c-4df3-acf9-f98ae5465c33\.user_uploaded")),
    ("antigravity_cf585ea4", pathlib.Path(r"C:\Users\Future26\.gemini\antigravity\brain\cf585ea4-a401-4f0b-9faa-0c7d80a5469c\.user_uploaded")),
    ("antigravity_2cc5ce3d_v13", pathlib.Path(r"C:\Users\Future26\.gemini\antigravity\brain\2cc5ce3d-3e2d-492f-8101-828caf20f032")),
    ("pc4_z_uc_ref_media", pathlib.Path(r"Z:\PC-4-STORAGE\UC-REFERENCE-MEDIA")),
]

V3_CLASSES = [
    ("V3-01", "Plinth 90-deg Corner White Slit & Bleed-Through", "geometry", "high", 1,
     "Razor-thin white vertical line along 90-deg dark-green plinth/baseboard corner",
     "scan_v3_interior_defects.py:plinth_v_open", "v3_plinth_corner_sealer.py: same-mat <=0.5mm weld + 2mm white backing recess",
     "03_corner_welder", ""),
    ("V3-02", "Comb/Dangling Interior Wall-Footprint Lines & Diagonal Slivers", "topology", "high", 1,
     "Dense comb/U-shaped Edit-Mode lines, radial fans, diagonal baseboard hairline cracks",
     "scan_v3_interior_defects.py:dangling_interior_edges,ngons", "v3_planar_line_cleaner.py: Shapely 2D unary_union + dominant-axis slicing",
     "02_planar_cleaner", ""),
    ("V3-03", "Floor Tile UV Direction Desync", "uv_texture", "medium", 1,
     "Ceramic floor tiles rotated or misaligned across adjacent slab seams",
     "scan_v3_interior_defects.py:uv_direction_outliers", "v3_texture_uv_audit.py: align Z-up floor UVs to dominant floor tangent",
     "04_texture_uv_auditor", ""),
    ("V3-04", "Ceiling Seam Cracks & Exposed Ceramic Ceiling Leaks", "geometry", "high", 1,
     "Exposed ceramic tiles or dark/white patch strips across Arch-Gym / Main ceiling seams",
     "apply_main_infra_whole_pbr_and_combine.py:exposed_cer_ceil", "Cross-building ceiling continuity bridge after Pass F/G",
     "v2_error_handlers", ""),
    ("V3-05", "Roof Fascia Wedge Misalignment / Parapet Overlap", "geometry", "medium", 1,
     "Slanted roof wedge Z-fighting or overhanging parapet edge",
     "facade_integrity.py:flicker_pairs", "Plane-snapped roof fascia alignment + coplanar overlap resolver",
     "02_planar_cleaner", ""),
    ("V3-06", "Protected Ground Texture Overwrite & Missing Balcony Skirt", "uv_texture", "high", 1,
     "Flat concrete patch replacing original ground texture or open balcony underside",
     "v3_texture_uv_audit.py:PROTECTED_GROUND_TOKENS", "Lock original ground materials and preserve edge skirts",
     "04_texture_uv_auditor", ""),
    ("V3-07", "Below-Ground Stray Slabs & Round-Pillar Curb Notches", "geometry", "medium", 1,
     "Hanging sub-terrain faces below floor slab or notched amber curb next to round pillar",
     "scan_v3_interior_defects.py:open_edges", "Ground-elevation plane clipper + pillar-curb boolean seal",
     "03_corner_welder", ""),
    ("V3-08", "BRS Small Vertical Wall-Edge / Column Openings", "geometry", "high", 1,
     "Narrow vertical gaps (0.02-0.60m) along BRS wall-to-column junctions",
     "scan_v3_interior_defects.py:open_edges", "Per-floor boundary-loop wall closer grouped into exact floor object",
     "03_corner_welder", ""),
    ("U3-01", "Unity Collision Pass-Through (Walls / Columns / Stairs / Floors)", "unity_collision", "critical", 1,
     "Player walks or falls through solid walls, columns, stairs, or floor slabs in Unity build",
     "Player.log:[StepThrough] + CampusSolidify.NoCleaning",
     "Set DoorStepThrough.allowLegacyWallTeleport=false, apply CampusSolidify.NoCleaning to MeshColliders, use BVH-safe twin emission",
     "unity_runtime_gate", ""),
    ("U3-02", "Coplanar Opposite-Normal Z-Fighting Twins & Sub-Slab Bleed", "geometry", "critical", 1,
     "Jagged black/green/grey Z-fighting flicker on stairs, roof beams, balcony eaves, court lines, or floor tiles",
     "export_v58_cleanreview_v11_unity.py:BVHTree_coplanar",
     "BVHTree.FromBMesh opposite-normal guard (dot < -0.88, plane_dist <= 10mm) + lower same-Z concrete sub-slab faces -14mm",
     "02_planar_cleaner", ""),
    ("U3-03", "3D Map Engine V2 Per-Floor Isolation Null Refs & Monolith Bleed", "unity_map", "high", 1,
     "Selecting a floor in 3D Campus Map shows tiny off-center chunk or floating monolith shell",
     "FloorManager:null_mapVisualMeshes",
     "Prune stale {fileID: 0} mapVisualMeshes across all 8 FloorManagers and exclude hidden RF monoliths in MapFocusView/WholeBounds",
     "unity_runtime_gate", ""),
    ("U3-04", "Coarse Sandpaper Noise vs Flat White Concrete Texture Clash", "uv_texture", "high", 1,
     "Bridge railings, Gym walls, or columns show coarse speckled dark-grey noise next to flat plastic white",
     "v3_texture_uv_audit.py:material_slots",
     "Default Mesh Texture Indicator: unify white concrete slots (PBR_ARCH_uc_ext_harrison_white*, UC_Harrison_Facade_White) to smooth 1024x1024 off-white plaster",
     "04_texture_uv_auditor", ""),
    ("U3-05", "Inverted Walkable Normals (-Z) & Overlapping Floor Slab", "geometry", "high", 1,
     "Basketball court sideline Z-fighting or purplish-pink overlapping floor slab",
     "scan_v3_interior_defects.py:inverted_normals",
     "Flip downward-normal (nz < -0.9) walkable court/floor polygons +Z and purge overlapping same-Z ceramic slab faces",
     "02_planar_cleaner", ""),
    ("U3-06", "Misassigned Corridor / Room Material Slot (Wood on Ceramic)", "uv_texture", "medium", 1,
     "Wrong texture strip (e.g. wood plank) on ceramic corridor or room floor",
     "v3_texture_uv_audit.py:material_slots",
     "Default Mesh Texture Indicator: reassign misplaced corridor/room polygons to verified floor ceramic tile preset",
     "04_texture_uv_auditor", ""),
    ("U3-07", "Indoor Upper Gallery Shows Outdoors / CAMPUS Minimap", "unity_minimap", "medium", 1,
     "Standing indoors on upper gallery/floor displays Floor: Outdoors and outdoor CAMPUS minimap",
     "FloorDetector.cs:IsRooftopCode",
     "Update FloorDetector.cs Y-elevation band so indoor upper galleries (y < roof_z) resolve to indoor floor code",
     "unity_runtime_gate", ""),
    ("U3-08", "Doorway Jamb End-Cap Strips (v14 BUG-11)", "geometry", "medium", 1,
     "Thin un-capped wall thickness edges visible inside SketchUp doorway cutouts",
     "scan_v3_interior_defects.py:open_edges",
     "Per-doorway jamb end-cap geometry bridger in 03_corner_welder",
     "03_corner_welder", ""),
    ("U3-09", "Staircase Stringer / Riser Open Faces (v14 BUG-13)", "geometry", "medium", 1,
     "Open or missing stair riser face beneath wooden handrail / stringer",
     "scan_v3_interior_defects.py:open_edges",
     "Targeted stair riser flight capper in 03_corner_welder",
     "03_corner_welder", ""),
]


def _compute_dhash(img_path: pathlib.Path) -> str:
    """Compute a fast 64-bit OpenCV difference hash (hex string) for visual matching."""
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


def init_and_ingest(hash_limit: int = 300) -> dict[str, object]:
    TARGET_DB.parent.mkdir(parents=True, exist_ok=True)
    if not TARGET_DB.exists() and LEGACY_KB.exists():
        shutil.copy2(LEGACY_KB, TARGET_DB)

    con = sqlite3.connect(str(TARGET_DB))
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS v3_screenshot_hashes (
            screenshot_id INTEGER PRIMARY KEY,
            dhash TEXT NOT NULL,
            indexed_at TEXT NOT NULL
        )
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS v3_lessons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lesson_code TEXT UNIQUE,
            defect_class TEXT NOT NULL,
            floor_name TEXT DEFAULT '',
            outcome TEXT NOT NULL,
            summary TEXT NOT NULL,
            evidence_png TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )

    # Seed V3-01..V3-08 classes
    for row in V3_CLASSES:
        con.execute(
            """
            INSERT OR IGNORE INTO defect_classes
            (id, name, category, severity, blocks_publish, visual_signature, geometric_detector, fix_recipe, loopback_target, primary_image)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            row,
        )

    now = dt.datetime.now(dt.timezone.utc).isoformat()
    added_by_source: dict[str, int] = {}
    hashed_count = 0

    for source_name, root in SCAN_SOURCES:
        added = 0
        if not root.exists():
            added_by_source[source_name] = 0
            continue
        for p in root.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
                continue
            unique_name = f"{source_name}__{p.name}"
            mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, tz=dt.timezone.utc).isoformat()
            cur = con.execute(
                """
                INSERT OR IGNORE INTO owner_error_screenshots
                (source, filename, abs_path, uploaded_at, fix_status)
                VALUES (?, ?, ?, ?, 'indexed_v3')
                """,
                (source_name, unique_name, str(p), mtime),
            )
            if cur.rowcount > 0:
                added += 1
                sid = cur.lastrowid
                if hashed_count < hash_limit and source_name.startswith("antigravity_"):
                    dh = _compute_dhash(p)
                    if dh:
                        con.execute(
                            "INSERT OR REPLACE INTO v3_screenshot_hashes (screenshot_id, dhash, indexed_at) VALUES (?, ?, ?)",
                            (sid, dh, now),
                        )
                        hashed_count += 1
        added_by_source[source_name] = added

    # Seed core Harness2 V3 lessons
    seed_lessons = [
        ("V3-L01", "V3-02", "ALL8", "FAIL_PREVENTED", "Never run blanket micro-island deletion; protects steel trusses, louvers, stairs, and Item 8 bridges.", ""),
        ("V3-L02", "V3-02", "Gymnasium_1st_Floor", "FIXED", "Use local plane group centroid as origin to eliminate 550m lever-arm drift.", ""),
        ("V3-L03", "V3-03", "Gymnasium_1st_Floor", "FIXED", "Snapshot polygon material_index BEFORE calling me.materials.clear() in Blender 5.1.", ""),
        ("U3-L01", "U3-01", "ALL8", "FIXED", "v13 ERR-01: Never enable legacy DoorStepThrough wall teleport; always set CampusSolidify.NoCleaning on MeshColliders.", ""),
        ("U3-L02", "U3-02", "ALL8", "FIXED", "v13 ERR-02: Always run BVHTree coplanar opposite-normal guard (dot < -0.88, <=10mm) before emitting twins (-424,351 Z-fighting tris).", ""),
        ("U3-L03", "U3-03", "ALL8", "FIXED", "v13 ERR-03: Prune null {fileID: 0} mapVisualMeshes across all 8 FloorManagers and exclude hidden RF monoliths during 3D map focus.", ""),
        ("U3-L04", "U3-04", "ALL8", "FIXED", "v13 ERR-04: Unify white architectural concrete slots to smooth 1024x1024 off-white plaster (albedo.png.025) to prevent sandpaper noise clash.", ""),
        ("U3-L05", "U3-05", "Gymnasium_4th_floor_obj", "FIXED", "v13 ERR-05: Flip downward-normal (-Z) court/floor faces +Z and purge overlapping same-Z ceramic slabs.", ""),
        ("U3-L06", "U3-06", "Arch_4F", "FIXED", "v13 ERR-06: Reassign misplaced corridor wood-plank polygons to floor default ceramic tile.", ""),
        ("U3-L07", "U3-07", "Gymnasium_5th_floor_and_roof", "FIXED", "v13 ERR-07: Resolve indoor upper galleries below roof elevation in FloorDetector.cs so indoor 2D minimap stays active.", ""),
    ]
    for lc, dc, fl, outc, summ, ev in seed_lessons:
        con.execute(
            """
            INSERT OR IGNORE INTO v3_lessons (lesson_code, defect_class, floor_name, outcome, summary, evidence_png, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (lc, dc, fl, outc, summ, ev, now),
        )

    con.commit()
    totals = {
        "db_path": str(TARGET_DB),
        "defect_classes": con.execute("SELECT COUNT(*) FROM defect_classes").fetchone()[0],
        "owner_error_screenshots": con.execute("SELECT COUNT(*) FROM owner_error_screenshots").fetchone()[0],
        "defect_incidents": con.execute("SELECT COUNT(*) FROM defect_incidents").fetchone()[0],
        "polish_runs": con.execute("SELECT COUNT(*) FROM polish_runs").fetchone()[0],
        "v3_screenshot_hashes": con.execute("SELECT COUNT(*) FROM v3_screenshot_hashes").fetchone()[0],
        "v3_lessons": con.execute("SELECT COUNT(*) FROM v3_lessons").fetchone()[0],
        "newly_indexed": added_by_source,
    }
    con.close()
    return totals


def query_text(term: str) -> dict[str, object]:
    con = sqlite3.connect(str(TARGET_DB))
    like = f"%{term}%"
    classes = [
        dict(zip(["id", "name", "severity", "fix_recipe", "loopback_target"], r))
        for r in con.execute(
            "SELECT id, name, severity, fix_recipe, loopback_target FROM defect_classes WHERE id LIKE ? OR name LIKE ? OR visual_signature LIKE ? OR fix_recipe LIKE ? LIMIT 10",
            (like, like, like, like),
        ).fetchall()
    ]
    lessons = [
        dict(zip(["lesson_code", "defect_class", "floor_name", "outcome", "summary"], r))
        for r in con.execute(
            "SELECT lesson_code, defect_class, floor_name, outcome, summary FROM v3_lessons WHERE defect_class LIKE ? OR summary LIKE ? OR floor_name LIKE ? LIMIT 10",
            (like, like, like),
        ).fetchall()
    ]
    con.close()
    return {"query": term, "matching_classes": classes, "matching_lessons": lessons}


def match_image(img_path: pathlib.Path, top_k: int = 5) -> dict[str, object]:
    qh = _compute_dhash(img_path)
    if not qh:
        return {"error": f"Could not hash {img_path}"}
    con = sqlite3.connect(str(TARGET_DB))
    rows = con.execute(
        """
        SELECT h.screenshot_id, h.dhash, s.source, s.filename, s.abs_path, s.defect_id
        FROM v3_screenshot_hashes h
        JOIN owner_error_screenshots s ON s.id = h.screenshot_id
        """
    ).fetchall()
    con.close()
    scored = []
    for sid, dh, src, fname, apath, did in rows:
        dist = _hamming(qh, dh)
        scored.append({"dist": dist, "id": sid, "source": src, "filename": fname, "abs_path": apath, "defect_id": did})
    scored.sort(key=lambda x: x["dist"])
    return {"query_image": str(img_path), "dhash": qh, "top_matches": scored[:top_k]}


def main() -> int:
    parser = argparse.ArgumentParser(description="Engine V3 Visual Defect Memory CLI.")
    parser.add_argument("--ingest", action="store_true", help="Migrate legacy KB and index recent/Z: screenshots.")
    parser.add_argument("--query", default="", help="Search defect classes and Harness2 lessons.")
    parser.add_argument("--match-image", default="", help="Find visually similar indexed screenshots via OpenCV dHash.")
    args = parser.parse_args()

    if args.ingest or (not args.query and not args.match_image):
        print(json.dumps(init_and_ingest(), indent=2))
    if args.query:
        print(json.dumps(query_text(args.query), indent=2))
    if args.match_image:
        print(json.dumps(match_image(pathlib.Path(args.match_image)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
