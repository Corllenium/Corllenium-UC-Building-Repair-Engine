# Master Handoff — Perfect UC Building Repair Engine V3 (Option A: Zero-Error Solid Rebuild · ICM Architecture · Sculta + Blender 5.1 + MESHmachine)

- **Date (UTC):** `2026-12-16T11:08:00Z`
- **Owner Mandate:** **Option A** — Build the upgraded **Perfect Engine V3** around **true `0`-error watertight architectural solids** (so Blender Edit Mode has **0** triangulation spiderwebs, **0** needle slivers, **0** T-junctions/cracks, **0** open edges, **0** concave N-gons, **0** hidden internal trash, **0** flicker, **0** reversed normals, and clean distortion-free PBR/LittleTiles texturing).
- **Multica Workspace:** **`Mastered Repair Engine V3`** (`id: edd54ca6-b885-4226-ada3-36cae758ce41`, `slug: mastered-repair-engine-v3`, `prefix: MRE`, URL: `https://multica.dev-environment.site/mastered-repair-engine-v3`)
- **Active Team (ONLY Codex + Antigravity; NO Claude Code, NO Hermes):**
  - **Squad:** `ENGINE V3 SOLID REBUILD ORCHESTRATOR` (`cb89ca31-24e0-42fc-9d5e-f7fa8b3526bb`)
  - **`Antigravity`** (`032b6688`, local PC 1 `80e42c5b`, Squad Leader) — Sculta `--strict` B-Rep solids (`MRE-3`), Blender 5.1 quad/material-band/UV/MESHmachine (`MRE-4`), visual QA, & independent checker for Codex builds.
  - **`Desktop Codex`** (`fe2ed795`, local PC 1 `4aefabbd`, **running `MRE-2`**) — Blueprint extraction (`MRE-2`), dual zero-error verification gate (`MRE-5`), dashboard/scorer calibration (`MRE-6`), & primary independent checker for Antigravity builds.
  - **`Mika`** (`5e090b28`, Antigravity runtime `gemini-4-neon-high`) — Chief of Staff for Multica Desktop chat & coordination.
  - *(Claude Code & Hermes Coordinator are removed from the squad and archived in this workspace.)*
- **Repositories & Active Baseline:**
  - **`05-Corllenium-UC-Building-Repair-Engine`:** `https://github.com/Corllenium/Corllenium-UC-Building-Repair-Engine.git` · Active worktree `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/.worktrees/feat-sculta-planar-rebuilder` · Pushed branch **`origin/feat/sculta-planar-rebuilder`** (`141/141` `pytest` passing)
  - **`02-Corllenium-Siege`:** `https://github.com/Corllenium/Corllenium-Siege-Planning-Dashboard.git` (for Stage 5 `MRE-6` honest dashboard telemetry fix)
  - **`01-Corllenium-Agent-Hub`:** `D:/PROJECTS/01-Corllenium-Agent-Hub` (`7d6dd25` Sculta plugin/MCP/skill + memory handoff mirror)

---

## 1. Unified Forensic Proof (Both `2026-12-16` Audits Combined)

### A. Original Minecraft → V1 → V2 → Blender Import Lineage (`ARCHI_Floor_2F` & `CHTM_Floor_4B`)
| Stage / File | Verts | Faces | Non-Tri | Needle Slivers (`q<0.05, L>0.5m`) | Key Findings |
| :--- | ---: | ---: | ---: | ---: | :--- |
| **Original Minecraft Export** (`Exports/Unity-Buildings-20261014/.../Architecture_dep_2nd_Floor_obj.obj`) | `88,969` | `54,337` | `0` | **`5,864`** | Raw LittleTiles sub-voxel oblique quantization (`1–15 mm` steps) & unconnected sheets |
| **Engine V1 Repaired** (`.../Architecture_dep_2nd_Floor_obj.fixed.ngon.obj`) | `34,892` | `20,343` | `0` | **`2,299`** | `.fixed.obj` (`43,659` tris / `5,511` slivers); `.fixed.ngon.obj` strips all UVs/normals & emits `max_fv=66..90` concave spiderwebs |
| **Engine V2 OBJ** (`PerFloor-EngineV2/ARCHI/Floor_2F/ARCHI_Floor_2F.polished.obj`) | `27,927` | `13,824` | `0` | **`2,242`** | Solidifier (`separated_coplanar_tris: 2,193`); never merged faces (`5,001` hidden, `2,466` reversed, `685` flicker) |
| **Engine V2 Blender Import** (`PerFloor-EngineV2/ARCHI/Floor_2F/ARCHI_Floor_2F.blend`) | `27,927` | `13,824` | `0` | **`2,242`** | **Bit-for-bit identical to `.polished.obj`** (exact same 9 seven-meter razor needles `8721`–`8733` at `(-95.8, 79.1, 37.8)`) |
| **CHTM 4B Dashboard Showcase** (`PerFloor-EngineV2/CHTM/Floor_4B/CHTM_Floor_4B.v2.obj`) | `1,059` | `1,878` | `0` | **`65`** | V2 report: `flicker=0`, `reversed=0`, `loose=0`, **yet still** `hidden=748`, `open_edges=754`, `cracks=42`, `missing_interior=10` |
| **V3 Mesh-Patching Ceiling** (`ARCHI_Floor_2F_V3_Full_MESHmachine.blend`, `f454532b`) | `8,419` | `2,784` | `1,953` | **`315`** | `0` exterior holes across `3.8M` px (26 Embree views), coplanar same-mat edges `9,958 -> 93` (`-99.1%`), `3,973` cavity/D11/D18 faces purged, one-sided holes `-41.3%` — proves patching ceiling cannot hit `0` Edit-Mode errors |

### B. Companion Blender Import & Dashboard Audit (`01/memory/handoffs/2026-12-16-blender-import-gridlines-and-mesh-errors-handoff.md`) — 5 Root Causes
1. **`engine/fixes/merge.py` (L1–14):** Re-triangulates merged polygons back into `n + 2h - 2` triangles for `*.fixed.obj`.
2. **`*.fixed.ngon.obj` (`obj_writer.py:42–92`, `blender_staging.py:96`, `bpy_apply_repaired_floors_to_staging.py:371`):** Strips all `vt`/`vn` and emits unguarded concave N-gons (`max_fv = 66..90`), so Blender staging skips it.
3. **`.glb`/`.fbx` roundtrips split vertices & explode open edges `4×–9.5×`:** `CHTM_4B` (`780 -> 3,705`), `GYM_4F` (`4,227 -> 40,193` open edges, `39,435` verts), `ARCHI_4F` (`23,457` open edges for `12,223` tris).
4. **Post-V2 solidifier & UV-tile resets:** Re-inject unmerged triangles (`GYM 4F`: `1,168` UV-jump coplanar seams, `120` interior flat verts, `340` collinear mid-edge verts).
5. **Dishonest `02` Siege Dashboard Telemetry:** `DualModelCanvas.tsx` (L793–808, L2175–2178) calls `gridlineGeom.dispose()` on `mode === "after"` and hardcodes `-> 0 (AFTER)`; `BuildingPipelineView.tsx` (L1527–1576) hardcodes `"0 (Merged)"` and `"0 (Dissolved)"`.

### C. Why Patching Cannot Reach `0 / 0 / 0 / 0` (and Why Option A Wins)
- **`hidden`:** V1 `EXP_HIDDEN` flags valid interior rooms/corridors/stairs as hidden trash.
- **`open_edges` & `cracks`:** LittleTiles exports disconnected sheets + `1–15 mm` sub-voxel stepped oblique walls that cannot stitch cleanly under `<= 0.1 mm` weld caps.
- **Texture corruption:** Residual needles, T-junctions, and split seams in Blender Edit Mode break clean PBR/LittleTiles texturing, UVs, and beveling.

---

## 2. Engine V3 Architecture: ICM 6-Stage + Sculta `0.4.8-dev` + Dedicated Blender 5.1 + MESHmachine `0.21.1`

### Exact Division of Labor (Live-Tested!)
| Layer | Tool | Exact Verified Role in Perfect Engine V3 |
| :--- | :--- | :--- |
| **1. Blueprint & Solid Geometry Core (~90% of geometry work)** | **Native Rust Sculta `0.4.8-dev`** (`D:/SOFTWARE/SCULTA/repo/target/release/sculta.exe` & `sculta-mcp.exe`, live-tested `4.33 ms`) | • `section(part, z)` sub-10ms 2D blueprint slicing from `.glb`/`.obj`<br>• `--strict` watertight B-Rep CSG solid authoring (**`WT=ok`, `NM=0`, `B=0`, `g=0`**)<br>• Native **4-vertex quads** (`f 5 6 7 8` in `.obj`, zero diagonals!)<br>• Built-in `mat(name, color, metallic, roughness, alpha, transmission)` named slots, `flat()` normals, `group()`/`inst()`/`pivot()`, pure-Rust LSCM `unwrap()` + MikkTSpace tangents (`stretch=1.000, inv=0`)<br>• Direct `.blend`, `.glb`, `.obj`, `.step`, `.3mf`, 4-view studio PNG & dimensioned SVG export |
| **2. Dedicated V3 Texturing, UV, Packaging & Visual QA Workbench** | **Blender 5.1 + MESHmachine `0.21.1`** (`C:/Program Files/Blender Foundation/Blender 5.1/blender.exe`, `74` `bpy.ops.machin3.*` ops enabled) | • Dedicated strictly to Engine V3 authoring polish (ZERO destructive soup-patching!)<br>• Attach & pack LittleTiles / UC 4K PNG image textures onto Sculta's named material slots<br>• Manifold horizontal material-band loop cuts (zero T-junctions, **strictly convex quads `max_fv <= 4`, `concave_faces == 0`**)<br>• Repeating world-scale architectural planar UVs aligned to horizontal/vertical wall tangents<br>• MESHmachine `0.21.1` `create_stash("orig_reference")`, `repair_mesh_attributes`, `clear_custom_loop_normals`, flat shading, `>= 25°` sharp edges, Mesh Baker 3.40.2 readiness, & 8-view Backface-Culled + True-Edge QA renders |
| **3. Architectural Parity & Verification Guard** | **Engine V1 C++ Embree** (`tools/v3_engine/embree_cavity_guard.py`) + **`planar_rebuilder.py`** + **`sculta_bridge.py`** | • `verify_final_vs_original_v1_guard()` (`VIEWS_26` pixel comparison + `one_sided_holes`) + 4-height walkable interior room visibility (`1,416` probes) proving exact exterior/interior parity against untouched Minecraft/V2 references |

### ICM 6-Stage Folder-as-Architecture Pipeline (`icm-architect`, `05/tools/v3_engine/`)
1. **`01_triage` / Blueprint Extraction (`MRE-2` — Stage 1, `Desktop Codex`, ACTIVE NOW):**
   - `tools/v3_engine/solid_rebuilder/blueprint_extractor.py`: Extract Z-bands (`z_bottom`, `z_walkable`, `z_dado`, `z_sill`, `z_head`, `z_top`), snapped straight & oblique 2D wall/slab polygons (collapsing `1–15 mm` Minecraft sub-voxel jitter into exact architectural angles like `0°`, `90°`, `38.15°`), column prisms, 3D window/door subtraction boxes, monolithic stair flights, and BVH material-zone lookup. Pilot on **`CHTM_Floor_4B`** first, then **`ARCHI_Floor_2F`**.
2. **`02_solid_brep` / Strict Watertight Solid Generation (`MRE-3` — Stage 2, `Antigravity`):**
   - `tools/v3_engine/solid_rebuilder/sculta_solid_gen.py`: Emit deterministic `.sculta` script from Stage 1 blueprint, build via `sculta --strict` (`sculta_bridge.py`), and hard-assert **`WT=ok`, `NM=0`, `B=0`, `CW=ok`, `max_bbox_delta <= 0.02 m`**.
3. **`03_quad_topology` + `04_material_uv` / Blender 5.1 Dedicated Finishing Pass (`MRE-4` — Stage 3, `Antigravity`):**
   - `tools/v3_engine/solid_rebuilder/blender_quad_uv_transfer.py`: Keep strictly-convex quads (`max_fv <= 4`, `concave_faces == 0`), manifold material-band loop cuts (zero T-junctions, no `.glb` split-vertex roundtrip), BVH material assignment (never `mesh.materials.clear()` after `bm.to_mesh()`), clean world-scale planar UVs, MESHmachine `0.21.1` finalize (`orig_reference` stash, custom normal clear, flat shading, `>= 25°` sharp edges). Hard gates: `area_ratio >= 0.998`, `concave_faces == 0`, `mesh.validate() == False`, packed PNGs preserved.
4. **`05_visual_qa` / Dual Zero-Error Verification Gate (`MRE-5` — Stage 4, `Desktop Codex`, Maker ≠ Checker):**
   - `tools/v3_engine/solid_rebuilder/verify_zero_error.py`: Hard-assert **ALL ZERO** (`open_edges=0`, `non_manifold=0`, `cracks=0`, `needle_slivers=0`, `coplanar_same_mat_edges=0`, `concave_faces=0`, `flicker=0`, `reversed=0`, `buried_cavity_trash=0`) + Embree 26-view parity + Sculta `compare` + Blender 8-view Backface-Culled & True-Edge PNG inspection via `read_file`.
5. **`06_ledger` / Honest Dashboard Telemetry & Scorer Calibration (`MRE-6` — Stage 5, `Desktop Codex`):**
   - Fix `02-Corllenium-Siege` `DualModelCanvas.tsx` (L793–808, L2175–2178) & `BuildingPipelineView.tsx` (L1527–1576) to display real measured `AFTER` coplanar/error counts instead of hiding `AFTER` gridlines and hardcoding `"0 (Merged)"` / `"0 (Dissolved)"`.
   - Calibrate `05` validator so walkable interior rooms (`int_vis > 0`) are separated from buried internal cavity trash (`ext_vis == 0 AND int_vis == 0`).
   - Update `05/docs/UC-ENGINE-V3-ARCHITECTURE.md` after owner approves the rebuilt `.blend` in Blender 5.1 Edit Mode.

---

## 3. Multica Workspace Configuration (Live & Verified on PC 1 `LAPTOP-P5T9638M`)

- **Desktop Daemon:** `desktop-multica-api.dev-environment.site` running (`v0.9.0`, watching all `3` workspaces; `Antigravity` and `Codex` local runtimes `online`).
- **8 MCP Servers Installed & Bound to `Antigravity`, `Desktop Codex`, `Mika`:**
  `sculta` (`fb65f49e`), `rust-blender-mcp` (`ec978826`), `forma-blender` (`41bf3b07`), `loop-engineering` (`625604d3`), `ai-memory` (`ed24ae4e`), `codebase-memory` (`18142367`), `agy-fast` (`be0f04e9`), `context-mode` (`c901a4c8`).
- **24 Skills Uploaded & Bound to `Antigravity`, `Desktop Codex`, `Mika`:**
  `icm-architect`, `sculta`, `uc-repair-rules`, `uc-continuous-repair`, `uc-validate-floor`, `uc-run-unit`, `uc-floor-jev-audit`, `architectural-mesh-fixing`, `blender-core`, `blender-mcp`, `blender-model-autofix`, `blender-pbr-materials`, `blender-asset-qa`, `forma-blender`, `visual-3d-workflow`, `harness2`, `loop-engineering`, `verification-before-completion`, `test-driven-development`, `multica`, `ai-memory-retrieval`, `ai-memory-handoff`, `codebase-memory`, `agy-fast`.
- **Board State:**
  - `MRE-1`: `in_progress` → `squad:ENGINE V3 SOLID REBUILD ORCHESTRATOR` (contains full handoff + companion handoff ack + Sculta live-test note)
  - `MRE-2` (Stage 1): **`todo` / RUNNING NOW** → `Desktop Codex` (run `01a27e73`)
  - `MRE-3` (Stage 2): `backlog` → `Antigravity`
  - `MRE-4` (Stage 3): `backlog` → `Antigravity`
  - `MRE-5` (Stage 4): `backlog` → `Desktop Codex`
  - `MRE-6` (Stage 5): `backlog` → `Desktop Codex`

---

## 4. Hard Guardrails, Protected Paths & Known Pitfalls

### NEVER DO
- **NEVER** run `bmesh.ops.dissolve_limit` (causes concave N-gon spiderweb ribbons across corridors/stairwells).
- **NEVER** import `*.fixed.ngon.obj` into Blender for textured authoring (0 UVs + `max_fv = 66..90` concave N-gons).
- **NEVER** run global blind `remove_doubles` across materials/sharp corners or call `mesh.materials.clear()` after `bm.to_mesh()`.
- **NEVER** run `h05_fix_floor_slab_pokethrough` (recesses Minecraft floors `-15 mm`), `h03_fix_zfight_and_normals` (pushes walls out of plane), or unguarded `h06_prune_trapped_wall_fins` (punches exterior window-wall holes).
- **NEVER** trust Siege Dashboard `"0 (Merged)"` / `"0 (Dissolved)"` labels without measuring actual meshes in headless Blender 5.1 (`--factory-startup --background`).
- **NEVER** hash plane distance `d = center @ n` in raw world coordinates (UC sits `~130 m` from origin; always use origin-independent normal buckets).
- **Note on MESHmachine `0.21.1` headless shutdown:** `MESHmachine/handlers.py:214` prints a benign `depsgraph_update_post.remove ValueError` at Blender `--background` exit — always assert stdout sentinels, not exit code alone.

### PROTECTED READ-ONLY PATHS (NEVER MODIFY WITHOUT EXPLICIT OWNER RELEASE SIGN-OFF)
- `D:/PROJECTS/03-Corllenium-UC-Game/Assets/Models/UC_V58_CleanReview_v11_20261214/`
- `E:/Corllenium model backup/01_DEPLOYED_PRODUCTION/01_Campus_Master_Blends/` & `02_PerFloor_And_Unified_Blends/`
- `D:/PROJECTS/06-Environment-Authoring/BLENDER/BUILDINGS/GYM_EngineV2.blend` & `ARCHI_EngineV2.blend`
- `D:/PROJECTS/04-Corllenium-Building-Model-Repair/` originals (always export isolated outputs under `D:/SOFTWARE/AI TOOLS SETUP/python-runtime/temp/` or `E:/Corllenium model backup/PerFloor-EngineV3/` working copies).
