# UC Building Repair Continuous Loop (`05-Corllenium-UC-Building-Repair-Engine`)

## Mission
Move from one-off coordinate patching to **Engine V3 Systemic Defect-Class Repair + Automated Visual Inspection**: every recurring micro-defect (vertical corner plinth slits, diagonal baseboard slivers, floor UV desyncs, ceiling ceramic leaks, wall holes) is detected across the whole building, fixed at the class/algorithmic level inside the active feature worktree, and independently verified with hard gates + eye-height visual PNG inspection before commit.

## Active Targets & Worktree
- **Active Feature Worktree:** `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/.worktrees/feat-solid-wall-groups-20261125`
- **Active Branch:** `feat/solid-wall-groups-20261125`
- **Active Master Pipeline Script:** `tools/v2_error_handlers/apply_main_infra_whole_pbr_and_combine.py`
- **Engine V2/V3 Core:** `engine/fixes/planar_architectural_clean.py`, `tools/v2_error_handlers/h01..h06`, `tools/v2_error_handlers/v3_detectors/` (Engine V3 class detectors)
- **Protected (NEVER TOUCH):** `main` branch merges, `engine/guard/**`, `CHECKPOINT-17`, `D:/PROJECTS/06-Environment-Authoring/BLENDER/UC-ENVIRONMENT-MASTER.blend`

## Roles (Strict Maker / Checker Separation)
1. **`uc-repair-orchestrator`** — Enforces `loop-pause-all`, checks `blender_lock.py`, selects 1 defect/class per cycle, dispatches workers, updates `STATE.md` & `report-work.ps1`.
2. **`uc-defect-triager`** (Read-only) — Ingests owner screenshots + runs proactive Blender/mesh scans to classify defects into systemic **Engine V3 Defect Classes** (`V3-01`..`V3-06`) with exact `(x, y, z)` witness coordinates.
3. **`uc-geometry-fixer`** (Maker) — Fixes 1 geometry defect or Engine V3 class per cycle under `uc-repair-rules` §1–13 (Zero-Hole Safety Law, no blanket micro-island deletions).
4. **`uc-pbr-uv-specialist`** (Maker) — Fixes UV direction alignment, flat shading/custom normals, original ground texture preservation, and Mesh Baker 3.40.2 readiness.
5. **`uc-visual-qa-verifier`** (Independent Checker) — Runs `gate.yaml`, triangle-count regression check, `mesh.validate() == False`, 11-gate `facade_integrity.py` / `harness2` probes, and renders + visually inspects (`read_file`) before/after close-up + wireframe PNGs at witness coordinates. Rejects by default.

## Engine V3 Systemic Defect Classes (Fix the Class, Not Just 1 Corner)
- **`V3-01` Vertical 90° Plinth / Column Corner Slits & White Bleed-Through:** Razor-thin white vertical lines along 90° dark-green baseboard/column corners caused by 0.5–5 mm unwelded corner gaps or flush inner white wall faces bleeding through. *Class fix:* corner edge snap-weld within same material + clip/recess concealed white backing faces `>= 2 mm` behind dark-green plinth corners.
- **`V3-02` Diagonal Baseboard / Wall T-Junction Hairline Slivers:** Diagonal white streaks across flat dark-green baseboards or walls caused by T-junctions or sliver triangles. *Class fix:* colinear T-junction vertex insertion + coplanar same-material planar merge without introducing diagonal splits.
- **`V3-03` Floor / Wall Metric UV Direction Desync:** Adjacent walkable slabs or balconies tiled in mismatched directions. *Class fix:* unified world-axis metric UV projection per planar orientation while preserving original ground area textures.
- **`V3-04` Shading Seam Lines & Corrupt Custom Normals:** Visible dark/light triangulation lines on flat walls/floors. *Class fix:* `use_smooth=True` strictly on `SMOOTH_PILLARS`, `False` on flat architecture, strip `"sharp_edge"` / stale custom split normals.
- **`V3-05` Cross-Building Ceiling / Floor Seam & Exposed Ceramic Leaks:** Residual exposed ceramic ceiling hits (e.g., Arch–Gym `FL1` `z=35.185`) or roof/parapet misalignment.
- **`V3-06` Per-Floor Wall Holes & Below-Ground Stray Geometry:** BRS/campus floor wall openings (seal & group by floor without deleting walls) and below-ground stray slabs.

## Cycle Budget & Safety
- **Autonomy Level:** L2 (auto-commit verified single-defect/class fixes to feature worktree only; never merge to `main`).
- **Max Retries per Ticket:** 1 retry after `FAIL`; second `FAIL` marks ticket `needs_owner_review`.
- **Single-Owner Lock:** Mandatory `tools/v2_error_handlers/blender_lock.py` check/acquire around every headless `blender -b` run.
- **Kill Switch:** Setting `loop-pause-all: true` in `STATE.md` halts all scheduled runs immediately.
