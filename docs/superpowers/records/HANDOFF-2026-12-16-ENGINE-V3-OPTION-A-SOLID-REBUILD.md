# Handoff — UC Building Repair Engine V3 Upgrade: Option A (Zero-Error Architectural Solid Rebuild with Sculta + Blender 5.1 + MESHmachine)

- **Date (UTC):** `2026-12-16T10:17:00Z`
- **Author / Outgoing Agent:** Antigravity
- **Target Repo (`05`):** `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine` (`https://github.com/Corllenium/Corllenium-UC-Building-Repair-Engine.git`)
- **Active Worktree & Branch:** `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/.worktrees/feat-sculta-planar-rebuilder` (`feat/sculta-planar-rebuilder`, HEAD `f454532b`, `141/141` `pytest` passing)
- **Hub Repo (`01`) Reference:** `D:/PROJECTS/01-Corllenium-Agent-Hub` (`7d6dd25`, Sculta plugin + MCP + Master Skill installed)
- **Live Roadmap Task:** `a81b9215-117d-43c2-8a1f-c79e8ae6d388` (under `UC-P10`)
- **Owner Decision:** **OPTION A APPROVED** — Stop chasing patch-on-patch fixes on raw Minecraft/LittleTiles triangle soup; build the upgraded **Perfect Engine V3** around **true `0`-error watertight architectural solid reconstruction** so Blender Edit Mode has ZERO triangulation spiderwebs, ZERO needle slivers, ZERO T-junctions, ZERO open seams, and clean distortion-free PBR/LittleTiles texturing.

---

## 1. Owner-Confirmed Strategic Mandate (Why Option A)

1. **Why mesh-patching cannot reach `0 / 0 / 0 / 0`:**
   - When the owner inspects any repaired floor in **Blender Edit Mode**, residual razor-thin needle slivers, stepped oblique edges, T-junction seams, and fragmented triangles **break clean texture/UV application and beveling**, even if shaded views look acceptable.
   - Pursuing a true score of **`0`** across all error classes by patching raw Minecraft/LittleTiles triangle soup is mathematically impossible under `05/AGENTS.md` (`<= 0.1 mm` weld ceiling, no blind remesh/fill/delete).
2. **Owner's chosen path (Option A):**
   - Treat the raw Minecraft / Engine V2 floor mesh **strictly as an exact dimensional & material reference blueprint** (not as the final topology).
   - Generate **true watertight CAD-grade architectural solids** (`WT=OK`, `NM=0`, `0` slivers, `0` T-junctions/cracks, `0` internal cavity junk, `0` flicker, `0` reversed normals, crisp quads/n-gons in Blender Edit Mode), transfer exact material zones & world-scale clean UVs, and validate geometric/visual parity against the original reference using our already-built **Sculta** + **C++ Embree 26-view guard** + **Blender 5.1 QA** stack.

---

## 2. Measured Forensic Proof (Original Minecraft vs V1 vs V2 OBJ vs Blender Import vs V3)

Direct byte-level measurements on `ARCHI_Floor_2F` and `CHTM_Floor_4B` proved **three critical facts**:

### Fact A — Blender's OBJ import did NOT create the bad geometry
Engine V2's `.polished.obj` and Blender's imported `.blend` are **bit-for-bit identical** (`27,927` verts, `13,824` triangles, `2,242` needle slivers, including the exact same 9 seven-meter razor needles `8721`–`8733` at `(-95.8, 79.11, 37.78)`).

| Stage / File | Verts | Faces | Non-Tri Faces | Needle Slivers (`q<0.05, L>0.5m`) | Notes |
| :--- | ---: | ---: | ---: | ---: | :--- |
| **Original Minecraft Export** (`Exports/Unity-Buildings-20261014/.../Architecture_dep_2nd_Floor_obj.obj`) | `88,969` | `54,337` | `0` | **`5,864`** | Raw LittleTiles sub-voxel oblique quantization & unconnected sheets |
| **Engine V1 Repaired** (`Exports/Repaired-Buildings-20261015/.../Architecture_dep_2nd_Floor_obj.fixed.ngon.obj`) | `34,892` | `20,343` | `0` | **`2,299`** | Still 100% triangles (`fixed.obj` had `43,659` tris / `5,511` slivers) |
| **Engine V2 Solidifier OBJ** (`PerFloor-EngineV2/ARCHI/Floor_2F/ARCHI_Floor_2F.polished.obj`) | `27,927` | `13,824` | `0` | **`2,242`** | Ran solidifier (`separated_coplanar_tris: 2,193`), never merged faces; `5,001` hidden, `2,466` reversed, `685` flicker |
| **Engine V2 Blender Import** (`PerFloor-EngineV2/ARCHI/Floor_2F/ARCHI_Floor_2F.blend`) | `27,927` | `13,824` | `0` | **`2,242`** | **100% identical to `.polished.obj`** |
| **CHTM 4B Dashboard Showcase** (`PerFloor-EngineV2/CHTM/Floor_4B/CHTM_Floor_4B.v2.obj`) | `1,059` | `1,878` | `0` | **`65`** | V2 report: `flicker=0`, `reversed=0`, `loose=0`, **but still** `hidden=748`, `open_edges=754`, `cracks=42`, `missing_interior=10` |
| **Engine V3 Mesh-Patching Ceiling (`f454532b`)** (`ARCHI_Floor_2F_V3_Full_MESHmachine.blend`) | `8,419` | `2,784` | `1,953` | **`315`** | Best achievable by patching: `0` exterior holes across `3.8M` px (26 views), coplanar same-mat edges `9,958 -> 93` (`-99.1%`), `3,973` cavity/D11/D18 faces purged, one-sided holes `-41.3%` — **yet still `315` sub-voxel slivers & non-watertight open seams** |

### Fact B — Why the 3 Remaining Error Classes Cannot Hit `0` via Mesh-Patching
1. **`hidden` (`748` on `CHTM_4B`, `1,223` on `ARCHI_2F`):** Engine V1's `find_errors()` defines `hidden` strictly as `EXP_HIDDEN` (`0` exterior sky rays), which mislabels **valid interior rooms, corridors, and stairs** as hidden trash. Deleting them to hit `0` causes `missing_interior` holes (`10–19`).
2. **`open_edges` (`754` on `CHTM_4B`, `8,724` on `ARCHI_2F`):** LittleTiles exports separate unconnected face sheets & material-band strips, not manifold shared-vertex solids.
3. **`cracks` / T-junctions (`42` on `CHTM_4B`, `1,151` on `ARCHI_2F`) & sub-voxel oblique slivers (`65`–`315`):** Angled walls (e.g., ARCHI's `38.15°` oblique wing `n = [-0.7863, 0.6178, 0]`) were quantized onto Minecraft `1/16`–`1/32` sub-voxels (`1–15 mm` steps), leaving jagged non-coplanar strips that cannot merge without re-authoring true architectural planes.

### Fact C — Specific Engine V2 Traps Found & Avoided (Do Not Re-Introduce)
- **`h05_fix_floor_slab_pokethrough`:** Hardcoded to UC-Campus-v1 PBR material names (`floor`, `ceramic`), NOT LittleTiles names (`minecraft_quartz_block_top_-23`), causing it to recess real walkable floors `-15 mm` downward (creating stair notches & horizontal floor cracks).
- **`h03_fix_zfight_and_normals`:** Pushes thin opposite faces `3.5–12 mm` out of plane, breaking coplanarity and re-creating diagonal lines.
- **Unguarded `h06_prune_trapped_wall_fins`:** Without `EXP_OUTSIDE` + 26-view guard, deletes thin exterior window spandrels and column return faces.
- **World-origin plane-distance hashing (`d = center @ n`):** UC models sit `~130 m` from world origin `(0, 0, 0)`; `0.05°` normal jitter on an oblique needle triangle shifts `d` by `> 100 mm`, breaking distance buckets. Fixed in `f454532b` by bucketing strictly on normal direction + area-weighted plane origin.

---

## 3. Native Rust Sculta (`0.4.8-dev`) Audit — Exact Role in Perfect Engine V3

### Installed & Verified Assets (Ready to Use Immediately)
- **Native Rust Binaries (`0.4.8-dev`):**
  - `D:/SOFTWARE/SCULTA/repo/target/release/sculta.exe` (`3.98 MB`)
  - `D:/SOFTWARE/SCULTA/repo/target/release/sculta-mcp.exe` (`3.98 MB`)
  - Rust toolchain cached on `D:`: `RUSTUP_HOME=D:\SOFTWARE\rust\.rustup`, `CARGO_HOME=D:\SOFTWARE\rust\.cargo`
- **Antigravity Plugin, MCP & Master Skill (`01` commit `7d6dd25`):**
  - Live MCP server `"sculta"` configured in `C:\Users\Future26\.gemini\antigravity\mcp_config.json` (`eval`, `inspect`, `tx`, `export`)
  - Master Skill: `D:/PROJECTS/01-Corllenium-Agent-Hub/.agents/skills/sculta/SKILL.md`
  - Python CLI wrapper: `tools/v3_engine/sculta_bridge.py` (`inspect`, `qa-sheet`, `compare`, `build_and_export_strict`)

### What Sculta DOES Great (Core Pillars of Option A Engine V3!)
1. **True Watertight B-Rep / CSG Solid Authoring (`--strict`):**
   - Sculta's native DSL (`extrude(polygon(...), h)`, `box`, `union`, `subtract`, `chamfer`, `fillet`, `mirror`, `array`) constructs **100% watertight, manifold, outward-wound solids (`WT=OK`, `NM=0`, `CW=OK`, `0` slivers, `0` T-junctions, `0` internal cavities)** in **`< 50 ms`**, failing fast if any boolean or topology error occurs under `--strict`.
2. **Sub-10 ms Blueprint Extraction (`section(part, z)`):**
   - Slices any imported Minecraft/V2 `.glb` at arbitrary elevations `z` (floor deck, dado trim height, window sill, window mid-height, door lintel, parapet top) to extract exact 2D polygon outlines, areas, and loop counts.
3. **Zero-GPU Sub-10 ms Geometric QA:**
   - `sculta inspect` (`WT`, `NM`, `B`, `NMV`, `CW`, `vol`, `bbox`), 4-view studio PNG renders (`--render`), dimensioned SVG architectural blueprints (`--draw`), and exact before/after `compare` (`max_bbox_delta_m`).

### Hard Sculta Limitations (Design Engine V3 Around These!)
1. **Cannot read `.blend` files directly** — operates on `.glb`, `.obj`, `.stl`, or native `.sculta` scripts.
2. **Export is triangle-only & strips PBR materials/UVs:** `.glb` export writes glTF 2.0 triangle primitives (mode 4) without original LittleTiles materials/UVs; `.obj` also omits materials/UVs.
3. **No coplanar N-gon merge operator** for imported triangle meshes (and `decimate()`/`remesh()` are blocked by `05/AGENTS.md §4`).
4. **Conclusion for Option A Engine V3:**
   - **Sculta = Blueprint Slicer + Strict Watertight B-Rep Solid Generator + Fast Geometric Linter/QA (`WT=OK`, `NM=0`).**
   - **Our `planar_rebuilder.py` + Blender 5.1 + MESHmachine `0.21.1` = Triangle-to-Clean-Quad/N-Gon Converter + Material-Band Slicer + Clean World-Scale Planar UV Authoring + Non-Destructive Stash & Normal Hygiene.**

---

## 4. Reusable Components Already Built & Verified on `feat/sculta-planar-rebuilder` (`f454532b`)

All **141/141 `pytest`** tests pass (`18` new V3 Engine tests + `123` existing `tools/tests`). Untouched source models in `04-Corllenium-Building-Model-Repair` were never modified.

| Component | Path | Status & Option A Reuse Role |
| :--- | :--- | :--- |
| **MESHmachine `0.21.1`** | `C:/Users/Future26/AppData/Roaming/Blender Foundation/Blender/5.1/scripts/addons/MESHmachine` | Installed & enabled in Blender 5.1 (`74` `bpy.ops.machin3.*` ops verified). **Note:** On `blender --background` shutdown, `MESHmachine/handlers.py:214` prints a benign `depsgraph_update_post.remove ValueError`; check stdout sentinels, not exit code alone. Reuse for `create_stash`, `repair_mesh_attributes`, `clear_custom_loop_normals`, bevels/chamfers. |
| **Sculta CLI Bridge** | `tools/v3_engine/sculta_bridge.py` | Reuse for `section(z)` blueprint extraction, `build_and_export_strict()` CSG solid generation, `inspect_glb()`, `render_qa_sheet()`, `compare_before_after()`. |
| **Clean Planar N-Gon / Quad Rebuilder** | `tools/v3_engine/planar_rebuilder.py` | Fixed in `f454532b` (origin-independent normal buckets, area-weighted plane origins, `<= 0.1 mm` weld, `failed_faces == 0`). Reuse to convert Sculta's triangulated watertight B-Rep solids into **0-diagonal architectural quads/n-gons** in Blender Edit Mode! |
| **C++ Embree Guard & Reference Audit** | `tools/v3_engine/embree_cavity_guard.py` | Reuse `verify_final_vs_original_v1_guard()` (`VIEWS_26` `compare_views` + `one_sided_holes`) and walkable interior probe visibility to prove that the Option A rebuilt CAD solid matches the original Minecraft/V2 building's exact exterior & interior geometry! |
| **Unified V3 Patching Runner (Reference Baseline)** | `tools/v3_engine/v3_meshmachine_full_repair.py` | Keep as fallback/reference baseline (and Stage 0/Stage 5 Blender+MESHmachine export boilerplate). |
| **Isolated Pilot Outputs (for Visual Diff)** | `D:/SOFTWARE/AI TOOLS SETUP/python-runtime/temp/v3_archi_2f_full/` | Contains `before_orig.glb`, `ARCHI_Floor_2F_V3_Full_MESHmachine.blend/.glb/.obj`, and before/after 8-view Blender QA PNGs. |
| **V3 Tests** | `tools/v3_engine/tests/test_clean_ngon_planar_rebuilder.py` & `test_embree_cavity_guard.py` | `18/18` passing (plus `123/123` in `tools/tests` = `141/141`). |

---

## 5. Recommended Blueprint for Perfect Engine V3 (Option A — True Zero-Error Solid Rebuilder)

Build the upgraded Engine V3 inside `tools/v3_engine/` (respecting `docs/UC-ENGINE-V3-ARCHITECTURE.md` and `05/AGENTS.md`):

### Stage 1 — Architectural Blueprint Extraction (From Raw Minecraft / V2 Reference)
- Input: Raw Minecraft export or V2 `.glb`/`.blend` (read-only reference — never overwritten).
- Extract exact architectural primitives automatically:
  1. **Dominant Floor & Ceiling Z-Bands:** Histogram of horizontal surface areas (`z_bottom_slab`, `z_walkable_deck`, `z_dado_trim`, `z_window_sill`, `z_window_head`, `z_door_head`, `z_wall_top`).
  2. **Clean 2D Wall & Slab Footprint Polygons:** Multi-elevation `sculta section(z)` slices + Shapely polygon regularization snapped to dominant building angles (e.g., `0°`, `90°`, and building-specific oblique wing angles such as ARCHI's `38.15°`), collapsing sub-voxel `1–15 mm` Minecraft jitter into **exact straight mathematical lines**!
  3. **Columns & Piers:** Detect closed rectangular/polygonal vertical prisms from wall-slice projections.
  4. **Window & Doorway Cutout Boxes:** Diff the solid wall slice at `z_sill - 0.1` / `z_head + 0.1` against the open wall slice at `z_mid_opening` to recover exact 3D boolean subtraction boxes for every window and doorway!
  5. **Stairs & Ramps:** Detect stepped horizontal tread sequences (`Δz ≈ 0.20–0.25 m`) and generate clean solid monolithic stair blocks (exact risers + treads + sloped soffit).
  6. **Material Zone Map:** Record spatial `(normal_dir, z_band, xy_region) -> material_id` lookup table from the untouched reference mesh (using C++ Embree BVH nearest-hit sampling).

### Stage 2 — Strict Watertight B-Rep Solid Construction (Sculta `--strict`)
- Emit a deterministic `.sculta` parametric script from the extracted Stage 1 blueprint:
  - Extrude solid floor slab (`z_bottom_slab .. z_walkable_deck`)
  - Extrude clean straight walls & columns (`z_walkable_deck .. z_wall_top`)
  - Extrude solid stair flights
  - Boolean `union` structural solids and `subtract` exact 3D window/doorway boxes (plus stairwells)
- Run `sculta --strict` (`sculta_bridge.build_and_export_strict`) and **HARD-ASSERT**:
  - `watertight == True` (`WT=OK`)
  - `non_manifold == 0` (`NM=0`)
  - `boundary_edges == 0` (`B=0`)
  - `clockwise_ok == True` (`CW=OK`)
  - `max_bbox_delta_m <= 0.02` vs original reference

### Stage 3 — Clean Zero-Diagonal Quad/N-Gon Topology & Material-Band Splitting (Blender 5.1)
- Import Sculta's watertight `.glb` into Blender 5.1 (or pass through `planar_rebuilder.py --mode quads` / `ngon`!):
  - Every flat wall, floor, ceiling, column face, window reveal, and stair tread merges into **1 clean quad / simple N-gon** (**ZERO diagonal triangulation lines in Edit Mode!**).
  - Slice wall faces cleanly with exact horizontal loop cuts ONLY at genuine architectural material-band elevations (e.g., `z = 37.45` floor base, `z = 38.45` green dado trim top) — preserving **100% shared manifold vertices (ZERO T-junctions, ZERO open edges!)**.
  - Assign exact materials per face via BVH lookup against the untouched original reference mesh (preserving all original packed LittleTiles textures or upgraded UC PBR materials!).

### Stage 4 — Distortion-Free World-Scale Planar UV Authoring & MESHmachine Finalize
- Project clean, consistent **world-scale box/planar UVs** aligned to each face's true architectural horizontal/vertical tangent basis (`u` horizontal along wall, `v` vertical up wall) — **zero stretched UVs, zero skewed oblique textures, zero sub-voxel UV seams!**
- Run **MESHmachine `0.21.1`**:
  - `create_stash("orig_reference_blueprint")` (keeping original reference stashed inside `.blend` for instant `Alt+Y` visual overlay/verification)
  - `repair_mesh_attributes(me)` + `clear_custom_loop_normals(me, ...)`
  - Flat architectural shading (`use_smooth = False`), `sharp_edge` strictly on `>= 25°` corners & material seams
  - Validate `me.validate() == False`, `Mesh Baker 3.40.2` atlas-ready (opaque submeshes normalized + glass separated).

### Stage 5 — True Zero-Error Verification Gate (Both Topology AND Architectural Parity)
1. **Topology & Edit-Mode Perfection Gate (Target: ALL ZERO):**
   - `flicker_diff == 0`, `flicker_same == 0`, `reversed == 0`, `loose == 0`, `needle_slivers == 0`
   - `open_edges == 0` (`WT=OK`), `non_manifold == 0` (`NM=0`), `cracks (T-junctions) == 0`
   - `coplanar_same_mat_edges == 0` (in Edit Mode — ONLY true architectural corners & material seams!)
   - `internal_hidden_trash == 0` (no hollow-wall `D11` shelf fins, no `D13` floor-slab sandwich sheets, no `D15` buried baffles!)
2. **Architectural & Visual Parity Gate:**
   - Run `embree_cavity_guard.verify_final_vs_original_v1_guard` (`VIEWS_26` against untouched original reference) + `sculta_bridge.compare_before_after` (`bbox`, `section(z)` floorplan area overlap `>= 98%`) + Blender 5.1 8-view Backface-Culled + True-Edge PNG inspection via `read_file`.
3. **Scorer Calibration (for `02` Dashboard / `05` Validator):**
   - Distinguish **valid navigable interior room surfaces** (visible from walkable interior probes) from **buried internal cavity trash** (`ext_vis == 0 AND int_vis == 0`), so a watertight interior-walkable floor cleanly scores **`0` errors across every single row**!

---

## 6. Immediate First Steps for the Next Agent

1. **Pilot Target:** Start Option A Engine V3 on **`ARCHI_Floor_2F`** (or **`CHTM_Floor_4B`** first as the simpler `1,878`-tri reference floor, then **`ARCHI_Floor_2F`** to stress-test the `38.15°` oblique wing and multi-flight stairs!).
2. **Create a clean Engine V3 Option A spec & prototype module** under `tools/v3_engine/solid_rebuilder/` (e.g., `blueprint_extractor.py` -> `sculta_solid_gen.py` -> `blender_quad_uv_transfer.py` -> `verify_zero_error.py`).
3. **Never overwrite `04-Corllenium-Building-Model-Repair` originals** until owner visually inspects the rebuilt `.blend` in Blender 5.1 Edit Mode and approves.
4. **Update `05/docs/UC-ENGINE-V3-ARCHITECTURE.md`** once the first floor hits **true `0 / 0 / 0 / 0` across all gates** in both Sculta and Blender Edit Mode.
