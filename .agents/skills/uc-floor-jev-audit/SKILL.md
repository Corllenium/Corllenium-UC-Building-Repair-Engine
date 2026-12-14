---
name: uc-floor-jev-audit
description: Dedicated per-floor error analysis and Engine-First repair verification skill combining RAW CKPT-17, Engine v1 baseline, Engine v2 11 hard gates, Studio 4-mode cutaway solidity, and live JevDecider (jev-latest) on every floor before moving to the next building.
---

# UC Per-Floor Jev Error Analysis & Engine-First Repair Protocol

Use this protocol for **every single floor** of any building (`BRS GF–10F`, `PE 1F–5M`, `CHTM`, `EDS`, `GYM`, `MAIN`, `MAIN_INFRA`, `ARCHI`, `SCI-A`). Never advance to another building until the active building reaches **100% pass** across Engine v1 parity, all 11 Engine v2 gates, live Jev gating, and 4-mode visual QA.

## Mandatory References Before Inspecting or Modifying

1. **Raw Source & Engine v1 Baseline:**
   - Raw CKPT-17 OBJ/MTL/textures: `D:\PROJECTS\04-Corllenium-Building-Model-Repair\Exports\Unity-Buildings-20261014\ByBuilding\<BLDG>\Model-Floor_XX`
   - Engine v1 checkpoint baseline: `D:\PROJECTS\04-Corllenium-Building-Model-Repair\Exports\Repaired-Buildings-20261015\ByBuilding\<BLDG>\Model-Floor_XX`
2. **Authoritative Blueprints & Structural Stations:**
   - Colored room/circulation plans & measured blueprints: `D:\PROJECTS\02-Corllenium-Siege\.worktrees\feat-interior-studio-20261125\dashboard\public\model-floorplan-series\<series>\<BLDG>-<LVL>\` (`2d-colored.png`, `measured-blueprint.png`)
   - Structural column/wall blueprint JSON (`model-series-brs-pe.json`, etc.)
3. **Defect Taxonomy & Engine Standards:**
   - Canonical visual defects `D01`–`D16` & Studio `D17`–`D31`: `D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\docs\defect-reference-kb\DEFECT-TAXONOMY.json` and `D:\PROJECTS\01-Corllenium-Agent-Hub\memory\studio-defect-kb.sqlite`
   - Engine v2 Master Checklist (`11` Engine gates + `S1`–`S9` + Jev gate): `D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\.worktrees\feat-solid-wall-groups-20261125\docs\ENGINE-V2-MASTER-VALIDATION-CHECKLIST.md`

---

## The 7-Stage Per-Floor Protocol

1. **Gather All References & Building Profile:**
   Confirm `05/config/building_profiles.json` maps the floor's RAW dir, Engine v1 dir, upright orientation angle, `strip_z`, `cap_z`, `expected_floor_y`, `columns_json`, and building-specific architectural bounds.
2. **Engine v1 vs Engine v2 Comparative Census (`build_real_v2_floor.py`):**
   Always pass `--v1-dir-override` (or `--profile`) so `v2_integrity_report.json` evaluates **RAW vs V1 vs V2** side-by-side across all 11 Engine v2 hard gates:
   - `outer_facade_completeness == 100.00%`
   - `outer_facade_zero_cracklines == 0`
   - `interior_visible_retention >= 99.0%`
   - `zero_piercing_needle_slivers == 0` (`slivers == 0`, `zero_area == 0`)
   - `stair_and_floor_continuity >= 99.5%`
   - `zero_flicker_convergence == 0` (`0 diff / 0 same`)
   - `zero_reversed_normals == 0`
   - `original_texture_fidelity <= 1.0%`
   - `blender_mesh_topology_valid == pass` (`invalid == False`, packed textures)
   - `ai_visual_defect_inspector` (`0` blocking `D01`–`D31` visual defects)
   - `zero_walkable_floor_cracks == 0`
3. **Structural Cutaway & `Full`/`Floor` Solidity Audit:**
   Verify inside the exported `.glb`:
   - `dnTop == 0.0 m²` (no hanging ceiling/top soffits near `ceilY` outside stairs)
   - `untex_teal == 0.0 m²` (no stray untextured teal/green filler slabs)
   - `subfloor_column_pits == 0` (column & wall footprints sealed flush at `floor_z` so `Floor` filter shows `0` `-1.0 m` square pits)
   - `cap_over_stairs <= 0.10 m²` (active stair shafts carved cleanly open)
   - `100%` of walls and structural piers/columns solid both at top cap (`Full` mode) and floor trace (`Floor` mode).
4. **Live Jev Evaluation (`tools/run_jev_building_audit.py` & Whole-Building `JevDecider`):**
   Run `engine.decide.floor_gate.evaluate_floor_gate(...)` with live `JevDecider()` (`jev-latest`, text & counts only — never meshes, coordinates, or pixels) on **every floor**, producing `jev_floor_audit.json` and `docs/reports/<BLDG>-JEV-ERROR-ANALYSIS.md`. Verify `release_action == "approve_for_unity_checkpoint"` (per-floor Unity) or `"approve_for_blender_staging"` (whole-building Blender/Mesh Baker) and `error_reduction_score >= 8` (or `>= 3/4` on 0–4 whole-building rubric). Always supply **both `errors_before` and `errors_after`**, resolved 6-view wireframe visual QA results, Blender topology (`invalid=False`, `packed_images`, `smooth_polys`), and filter out any self-referential `"pending"` placeholder checks from `completed_checks` so Jev evaluates actual verified state. For **Mesh Baker 3.40.2 (Paid)** readiness, confirm `unique_materials`, `opaque_materials` + `transparent_materials` (`<= 2` projected draw calls), `uv_faces_normalized`, and `uv_max_abs_after`.
5. **Engine-First Loopback Law:**
   If **any** of the 11 Engine v2 gates fails, **any** structural solidity metric fails, or Jev recommends `needs_engine_tuning` / `reject_regression`:
   - **NEVER** hotfix an exported OBJ or `.glb` by hand.
   - Trace the root cause to `05/engine/fixes/`, `05/tools/build_real_v2_floor.py`, or `05/tools/package_real_v2_for_studio.py` (or `InteriorStudioCanvas.tsx` for viewer cut-cap slicing).
   - Write a failing unit test reproducing the defect, fix the engine module cleanly, verify tests pass, and re-run the engine on the building.
6. **4-Mode Visual QA (`Full`, `Auto`, `Low`, `Floor`) on `:3099`:**
   Render Playwright views across **every floor** in **Full** and **Floor** modes (plus **Auto**/**Low** close-ups of columns, stairwells, facade tiles, and wall junctions). Inspect **every PNG via `read_file`** and confirm `0` console/network/WebGL errors.
7. **Evidence Ledger & Knowledge Base Update:**
   Commit findings only locally (or per owner gate): publish `05/docs/reports/<BLDG>-JEV-ERROR-ANALYSIS.md`, record verified screenshots in `studio-defect-kb.sqlite`, regenerate the Owner Defect PDF, and update `STATE.md` / `loop-run-log.md`.
