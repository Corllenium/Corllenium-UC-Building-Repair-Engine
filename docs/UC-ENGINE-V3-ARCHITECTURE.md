# UC Building Repair Engine V3 — System Architecture (`05`)

> **Interactive Visual Diagram:** Open [`UC-ENGINE-V3-ARCHITECTURE.html`](file:///D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/docs/UC-ENGINE-V3-ARCHITECTURE.html) in any browser.  
> **Strict Repo Ownership:** 100% self-contained inside `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine`.  
> **Owner Edit-Mode Sign-Off Status:** **Awaiting Owner Blender 5.1 Edit-Mode Sign-Off** on rebuilt pilot `.blend` floors (`CHTM_Floor_4B`, `CHTM_Floor_4F`, `ARCHI_Floor_2F`) before any cutover to `03-Corllenium-UC-Game` or `01_DEPLOYED_PRODUCTION`.

## Architecture Overview (ICM 6-Stage Option A Solid Rebuild)

```mermaid
flowchart TD
    SRC["Read-Only Reference Archives (04 / CKPT-17)<br/>Dimensional & Material Blueprints Only (NEVER Mutated)"] --> S1["ICM Stage 1 · 01_triage / Blueprint Extraction (MRE-2)<br/>blueprint_extractor.py · Z-bands, snapped walls/slabs, openings, stairs, .mtl"]
    S1 --> S2["ICM Stage 2 · 02_solid_brep / Pure Blender 5.1 Solids (MRE-3)<br/>blender_solid_gen.py · 2 mm-snapped watertight prisms + MANIFOLD Boolean Union"]
    S2 --> S3["ICM Stage 3 · 03_quad_topology / Manifold Planar Remesh (MRE-3/4)<br/>manifold_planar_remesh.py · 2D CDT sym-diff, conformal T-stitch, convex quads <=4"]
    S3 --> S4["ICM Stage 4 · 04_material_uv / MESHmachine 0.21.1 & UVs (MRE-4)<br/>blender_quad_uv_transfer.py · World-scale planar UVs, flat/25° sharp, PNG packing"]
    S4 --> S5["ICM Stage 5 · 05_visual_qa / Dual Zero-Error Gate (MRE-5)<br/>verify_zero_error.py · 15/15 Hard Gates + Embree 26-View + 8-View QA PNGs"]
    S5 --> S6["ICM Stage 6 · 06_ledger / Calibrated Scorer & Honest Dashboard (MRE-6)<br/>ERRORS_VERSION=3 (navigable interior vs buried cavity) + 02 Siege Dashboard GLB"]
    S6 --> SIGN{"Owner Blender 5.1<br/>Edit-Mode Sign-Off"}
    SIGN -->|Approved| UNITY["Unity 6 URP Delivery (03)<br/>One-way export + gltfpack / Mesh Baker 3.40.2 (<= 2 draw calls)"]
```

## Engine V3 Option A — Pure Blender 5.1 Zero-Error Solid Rebuild Pipeline

Per the **2026-12-16 Owner Mandate**, Engine V3 Option A replaces destructive mesh-soup patching with **watertight architectural solid reconstruction** executed **100% in Pure Blender 5.1 + MESHmachine `0.21.1` + Embree 26-View Parity** (**ZERO Sculta** in Stages 2–4, **ZERO `bmesh.ops.dissolve_limit`**, **ZERO `.glb`/`.fbx` authoring roundtrips**, and **ZERO mutation** of read-only reference archives).

| ICM Stage | Multica Issue | Module(s) (`05`) | Responsibility & Hard Contract |
| :--- | :--- | :--- | :--- |
| **1. `01_triage` / Blueprint Extraction** | `MRE-2` | `tools/v3_engine/solid_rebuilder/blueprint_extractor.py` | Extracts deterministic JSON blueprints (`schema_version: "3.0.0"`): Z-bands (`z_bottom`..`z_top`), origin-independent straight & oblique wall/slab footprints (collapsing `1–15 mm` LittleTiles sub-voxel jitter), column prisms, 3D doorway/window cutouts, stair flights, Wavefront `.mtl` material slots, and BVH material zones. Auto-normalizes Y-up Minecraft OBJs to Z-up without touching read-only `04` sources. |
| **2. `02_solid_brep` / Pure Blender 5.1 Solid Gen** | `MRE-3` | `tools/v3_engine/solid_rebuilder/blender_solid_gen.py` | Reconstructs `2 mm`-snapped watertight architectural solids in headless Blender 5.1 (`--factory-startup --background`) via native C++ `BOOLEAN` `UNION` (`solver='MANIFOLD'`, `material_mode='TRANSFER'`), clamping footprints to `world_bbox` (`max_bbox_delta_m <= 0.02 m`) and preserving named `.mtl` material slots. |
| **3. `03_quad_topology` / Manifold Planar Remesh** | `MRE-3` / `MRE-4` | `tools/v3_engine/solid_rebuilder/manifold_planar_remesh.py` | Cancels opposite-facing touching faces via 2D CDT symmetric difference (`flicker = 0`), resolves all T-junctions conformally (`cracks_or_tjunctions = 0`), remeshes planar regions with 2D CDT + local `0.34 m` Steiner corridor refinement + strict convex-quad pairing (`needle_slivers = 0`, `concave_faces = 0`, `max_fv <= 4`), and atomically dissolves redundant coplanar same-material edges (`coplanar_same_mat_edges = 0`). |
| **4. `04_material_uv` / Planar UVs, Packing & MESHmachine** | `MRE-4` | `tools/v3_engine/solid_rebuilder/blender_quad_uv_transfer.py` | Creates optional MESHmachine `0.21.1` `orig_reference` stash, attaches & packs referenced PNG textures (`bpy.ops.file.pack_all()`, never calling `mesh.materials.clear()` after `bm.to_mesh()`), projects origin-independent world-scale architectural planar UVs aligned to cardinal & oblique wall tangents (`0` inverted UVs), runs `repair_mesh_attributes` + `clear_custom_loop_normals`, sets flat shading & `>= 25°` sharp edges, and validates `mesh.validate() == False`. |
| **5. `05_visual_qa` / Dual Zero-Error Verification Gate** | `MRE-5` | `tools/v3_engine/solid_rebuilder/verify_zero_error.py`, `tools/v3_engine/embree_cavity_guard.py` | Independent **Maker != Checker** verification across all **15/15 hard gates** plus **Embree 26-View visual parity** (`verify_final_vs_original_v1_guard`) and **Blender 5.1 8-View Backface-Culled + True-Edge QA PNGs**. |
| **6. `06_ledger` / Calibrated Scorer & Honest Dashboard** | `MRE-6` | `engine/vis/interior.py`, `engine/detectors/errors.py`, `engine/validate/checks.py`, `02-Corllenium-Siege` (`DualModelCanvas.tsx`, `BuildingPipelineView.tsx`) | Separates walkable interior rooms (`ext_vis == 0 AND int_vis > 0`) from buried cavity trash (`ext_vis == 0 AND int_vis == 0`) in `ERRORS_VERSION = 3` and `check_problems().hidden_calibration`, and enforces honest live-measured `AFTER` gridlines & error telemetry in the Siege Planning Dashboard (`02`). |

### Unified Runner (`run_floor_v3.py`)
Runs Stages 1 -> 2 -> 3 -> 4 in one deterministic command:
```powershell
python -m tools.v3_engine.solid_rebuilder.run_floor_v3 --source-obj <READONLY_04_OBJ> --out-dir <D_TEMP_DIR> --qa-views 8 [--export-glb]
```
Optional `--export-glb` executes strictly as a **one-way consumer export AFTER Stage 4** (Y-up `.glb` for the `02` Siege Dashboard); `.glb`/`.fbx` files are never re-imported into Blender authoring.

---

## Stage 4 Zero-Error Gate Contract (`15/15` Hard Assertions)

`verify_zero_error.py` evaluates unrounded measurements in fixed order; missing or `NaN` evidence never passes:

- **All Zero (`== 0`):** `open_edges`, `non_manifold`, `cracks_or_tjunctions`, `needle_slivers` (`q < 0.05` and `L > 0.5 m`), `coplanar_same_mat_edges`, `concave_faces`, `flicker`, `reversed_normals`, `buried_cavity_trash` (`ext_vis == 0 AND int_vis == 0`).
- **Bounds & Topology:** `max_fv <= 4`, `area_ratio >= 0.998`, `max_bbox_delta_m <= 0.02`.
- **Blender Integrity & Parity:** `mesh_validate_clean == True`, `packed_images_intact == True`, `guard26_passed == True`.

---

## Validator Scorer Calibration (`ERRORS_VERSION = 3`)

- **`engine/vis/interior.py`** defines two mutually exclusive masks over 4-height walkable interior room probes (`0.30 m`, `1.00 m`, `1.65 m`, `2.15 m`, `>= 1.25 m` clear headroom):
  - `buried_cavity_mask(ext_vis, int_vis)` -> `(ext_vis == 0) & (int_vis == 0)` (**true buried cavity trash**, counted in `counts["hidden"]`).
  - `navigable_interior_mask(ext_vis, int_vis)` -> `(ext_vis == 0) & (int_vis > 0)` (**valid walkable interior room surfaces**, preserved in `layers["navigable_interior"]` and NEVER penalized as hidden trash).
- **`engine/detectors/errors.py`** bumps `ERRORS_VERSION = 3` (automatically invalidating stale exterior-only reports) and records `exterior_hidden_raw`, `layers["navigable_interior"]`, `layer_counts["navigable_interior"]`, and `hidden_breakdown` (`buried_cavity_trash`, `navigable_interior`, `exterior_hidden_raw`).
- **`engine/validate/checks.py`** exposes `check_problems(...)["hidden_calibration"]` (`before` / `after` splits) while keeping `engine/validate/targets.json` owner-signed governance intact.

---

## Honest Dashboard Telemetry Contract (`02-Corllenium-Siege`)

Per Root Cause 5 of the 2026-12-16 forensic audit:
- `DualModelCanvas.tsx` measures and renders `AFTER` flat-surface gridlines honestly on both OBJ (`buildModelBaseParts` only disposes `gridlineGeom` when `gridlineCount === 0`) and GLB (`analyzeV2GroupEdges` live flat-surface gridlines & T-seam edges), eliminating hardcoded `-> 0 (AFTER)` labels.
- `BuildingPipelineView.tsx` reports real measured coplanar/error counts across `BEFORE`, `V1 ERR`, `V2/ACTIVE V3`, `V3 ERR`, `BLENDER`, and legacy `AFTER` columns, eliminating hardcoded `"0 (Merged)"` and `"0 (Dissolved)"` strings.
- Partial-pass V3 builds (e.g., `CHTM_Floor_4F` 12/15 topology PASS with remaining Embree/cavity/area items) report `allPassed: false` honestly until all 15/15 gates pass.

---

## Hard Guardrails & Protected Read-Only Paths

### Binding Owner Hard Rule (2026-12-17) — NEVER Destroy Exterior Facade, Original Form, or Original Textures
Every Engine V3 script MUST check `enforce_exterior_preservation_rule(...)` (`tools/v3_engine/solid_rebuilder/verify_zero_error.py`) and verify all **12 Siege Dashboard Error & Flat-Surface Filter rows** (`build_dashboard_12_error_summary(...)`):
- **NEVER EVER destroy, delete, seal, or replace the outside face of the mesh, the original architectural form** (exterior facade, framed windows, glass panels, railings, doorways, oblique walls, balconies, canopies, stairs), **or the original Minecraft/LittleTiles textures & UV placements** while fixing topology errors.
- **Hard failure limits (`exterior_preservation_hard_rule`):** `holes == 0` (`missing_outer_facade == 0`), `fragment_removed == 0` (`missing_interior_visible == 0`), `moved_other <= 0.01%` of model pixels, `grown <= 0.01%`, and `material_changed <= 0.01%`.
- **Default mode:** `run_floor_v3.py --mode preserve` (`direct_preserve_v3.py`) operates directly on the source mesh with Embree 128-dir + 4-height interior probes + 26-view strict guard + UV-safe Pure Blender 5.1 topology cleanup so every error (flicker diff/same, hidden inside, reversed, loose/slivers, open edges, cracks/T-junctions, missing outer facade, missing interior visible, torn outer seams, flat-surface gridlines, internal T-seams) is handled cleanly WITHOUT destroying the outside mesh or original textures.

### Never Do
- **NEVER** run `bmesh.ops.dissolve_limit` (creates concave N-gon spiderwebs across corridors/stairwells).
- **NEVER** import `*.fixed.ngon.obj` into Blender for textured authoring (`0` UVs + unguarded concave N-gons).
- **NEVER** roundtrip `.blend` authoring through `.glb`/`.fbx` (splits vertices and explodes open edges `4x–9.5x`).
- **NEVER** call `mesh.materials.clear()` after `bm.to_mesh()` or run global blind `remove_doubles` across material/sharp boundaries.
- **NEVER** hash plane distance `d = center @ n` in raw world coordinates (UC sits `~130 m` from origin; use origin-independent local-centroid buckets).
- **Note on MESHmachine `0.21.1` headless shutdown:** `MESHmachine/handlers.py:214` prints a benign `depsgraph_update_post.remove ValueError` at Blender `--background` exit — always assert stdout/JSON sentinels, not process exit code alone.

### Protected Read-Only Archives (Never Modify Without Explicit Owner Release Sign-Off)
- `D:/PROJECTS/04-Corllenium-Building-Model-Repair/` (source reference meshes)
- `D:/PROJECTS/03-Corllenium-UC-Game/Assets/Models/UC_V58_CleanReview_v11_20261214/`
- `E:/Corllenium model backup/01_DEPLOYED_PRODUCTION/`
- `D:/PROJECTS/06-Environment-Authoring/BLENDER/BUILDINGS/GYM_EngineV2.blend` & `ARCHI_EngineV2.blend`

---

## Directory Ownership Map (`05-Corllenium-UC-Building-Repair-Engine`)
- **`.venv/`** — Engine V3 Python runtime (`numpy`, `scipy`, `shapely`, `trimesh`, `embreex`, `manifold3d`, `mapbox_earcut`, `rtree`, `networkx`, `pymeshlab`, `cv2`, `PIL`, `skimage`, `fastapi`, `uvicorn`, `pytest`). Blender 5.1's embedded Python stays untouched.
- **`.agents/`** — Specialized agents (`agents/`), synced skills (`skills/`), and local MCP config (`mcp_config.json`).
- **`engine/`** — Core detector (`engine/detectors/errors.py`), walkable interior visibility (`engine/vis/interior.py`), Embree ray caster (`engine/rays/caster.py`), and validator (`engine/validate/checks.py`, `targets.json`).
- **`tools/v3_engine/`** — ICM stages `01_triage/` through `06_ledger/`, `solid_rebuilder/` (`blueprint_extractor.py`, `blender_solid_gen.py`, `manifold_planar_remesh.py`, `blender_quad_uv_transfer.py`, `verify_zero_error.py`, `run_floor_v3.py`), and `embree_cavity_guard.py`.
- **`api/` & `desktop/`** — FastAPI `/api/v3/*` + `/api/errors/*` routers and Electron desktop shell.
- **`plugin/` & `n8n/`** — Antigravity `uc-building-repair` plugin, guardrails, and n8n repair loop workflow.
- **`LOOP.md`, `STATE.md`, `gate.yaml`, `loop-budget.md`, `loop-run-log.md`** — Loop Engineering contracts and kill-switch (`loop-pause-all`).
