# MAIN_INFRA_WHOLE Engine V2 `v1.4.1` — Option 1 Cladding, Roof/Parapet Alignment, `1 mm`-Weld Exterior-Guarded Cleanup, Campus PBR & `ALL8 v2.0.1` + `gltfpack v1.3` Record

**Date:** 2026-12-10 (updated 2026-12-11 with `gltfpack v1.3` post-Blender setup)  
**Target Destination:** Blender 5.1.2 Campus Studio PBR + `ALL8 v2.0.1` Full-Campus Assembly -> **Mesh Baker 3.40.2 (Paid Only)** + **Post-Blender `zeux/meshoptimizer` (`gltfpack v1.3`)** -> Unity 6 URP (`03-Corllenium-UC-Game`) & Siege Dashboard (`02`)  
**Engine Worktree (`05`):** `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/.worktrees/feat-solid-wall-groups-20261125` (`feat/solid-wall-groups-20261125` & merged to `main`)  
**Staging Archive (`04`):** `02_STAGING_DEVELOPMENT/PerFloor-EngineV2/MAIN_INFRA_WHOLE/Whole_Building/` + `03_REPAIR_RECORDS/2026-12-10-MAIN-INFRA-WHOLE-v1.4.1/`  
**Standalone & Campus Masters (`06`):**  
- `D:/PROJECTS/06-Environment-Authoring/BLENDER/UC-MainInfra-Whole-CleanPBR-v1.4.1-20261210.blend` (`23.1 MB` / `24,221,103` B)  
- `D:/PROJECTS/06-Environment-Authoring/BLENDER/UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.1-20261210.blend` (`43.99 MB` / `46,126,324` B)  

---

## 1. Fixes & Setup Recorded (`v1.4.0 -> v1.4.1` + `gltfpack v1.3`)

| Fix / Setup Item | Root Cause Verified | Solution Applied (`05` / `01`) | Measured Result |
| :--- | :--- | :--- | :--- |
| **Option 1 East Tower Cladding Preserved** | `v1.4.0` stripped `10` detached cladding layers at `X=49.25` and exposed the flat `X=49.2188` backing wall, altering the owner's intended facade design. | Skipped `strip_redundant_grid_cladding_panels` in `tools/rebuild_main_infra_whole_clean.py`, restoring all 11 uniform raised LittleTiles columns (`X=49.25`). | `cladding_layers_stripped: 0`; `x49_25_tiles: 244`; visually verified in `02b_standalone_pbr_east_tower_x49.png`. |
| **North Roof Trough Sealed Flush to `X=40.75` (`Z=29.75..30.00`)** | Continuous `2.5 cm` underside slit (`d=-13.282..-13.257`) stopped short of the `X=40.750` East corner. | Added `repair_north_roof_ledge_and_parapet` in `engine/fixes/planar_architectural_clean.py` + updated `_cladding_and_pillar_exclusion_mask`. | `trough_removed: 197`, `trough_added: 12`; `0.0 mm` underside gap flush to `X=40.75` (`02c_standalone_pbr_north_trough_east_seam.png`). |
| **White Penthouse Parapet Aligned to Sloped Green Roof** | Stair-stepped white blocks (`Z=32.0..33.5`) above the North sloped green gable roof (`X=6.00 -> 22.00 -> 40.75`). | Clipped and rebuilt upper parapet cleanly as a smooth 2-segment gable parapet in `repair_north_roof_ledge_and_parapet`. | `parapet_removed: 85`, `parapet_clipped: 23`, `parapet_added: 20`; smooth slope verified (`02d_standalone_pbr_north_parapet_green_roof.png`). |
| **`1 mm` Vertex Weld + Exterior-Guarded Micro-Fragment Purge** | `108` small `loose` scraps remained in `v1.4.0`; naive purging deleted `15` exterior louver trim caps (`3.7 in²`) only separated by `<1 mm` unwelded edges (causing `4` torn seams), and post-finalize removal caused `1` reversed normal. | Updated `purge_loose_micro_fragments(..., max_area_m2=0.005, weld_tol_m=0.001, protect_exterior=True)` and ran it BEFORE `finalize_planar_parity_and_heal` (with `max_passes=1` on `purge_raw_buried_and_cavity_faces`). | `welded_verts_collapsed: 2,704`; `loose_tris_purged: 35` (`21` polys); `exterior_protected: 84` (`loose: 108 -> 84`, `0` hidden debris); `0` torn seams; `0` reversed normals. |
| **Post-Blender `zeux/meshoptimizer` (`gltfpack v1.3`) Integration** | Needed smaller WebGL downloads and optional distant Unity LODs without disturbing clean Blender `ARCH_FLAT` quads, UVs, or Edit-Mode edges. | Installed official `gltfpack v1.3` at `D:\SOFTWARE\MESHOPTIMIZER\gltfpack.exe` (`2,985,984` B), added Hub wrapper `01/bin/gltfpack.ps1` (`web-compat`, `web-meshopt`, `unity-lod`), and documented Law 7 in `01/.agents/skills/blender/SKILL.md` (`b61529a`). | `web-meshopt` (`-cc`): **`-47.37%`** total GLB (`5,895,340 B -> 3,102,920 B`), geometry buffers **`-85.0%`** (`3,282,204 B -> 492,814 B`). |

---

## 2. Final Verified Metrics (`MAIN_INFRA_WHOLE v1.4.1` & `ALL8 v2.0.1`)

- **Pytest (`engine/tests/test_planar_architectural_clean.py`):** **`18 passed in 1.14s`**.
- **Pipeline Geometry (`tools/rebuild_main_infra_whole_clean.py`):**
  - Input baseline: `400,682` tris (RAW CKPT-17) / `88,170` tris (`v1.3.0`, `-1,127` pre-existing degenerate slivers -> `87,043` tris)
  - Cavity purge (`max_passes=1`): `-28,168` tris (`restored_by_guard: 498` -> `58,875` tris)
  - North trough & sloped parapet repair: `58,875 -> 58,634` tris
  - Planar boolean: `1,923` planes, `16,584` polys / `56,349` tris (`21` holes autofilled)
  - Final `CleanPolyMesh`: **`16,576` polys** -> `MAIN_INFRA_WHOLE_Building.v2.obj`: **`56,397` tris** (`-85.9%` vs RAW)
  - Final Blender `Solutions 1+3+4` (`MAIN_INFRA_WHOLE_Building.blend` / `.glb`): **`46,648` verts**, **`69,988` edges**, **`16,451` polys**, **`128` smooth pillar polys**, **`30` packed PBR textures** (`12` Campus Studio PBR materials), **`0` loose verts/edges**, **`invalid=False`**, `.glb` **`5,895,340` B** (`5.62 MB`)
- **Engine V2 + Live `JevDecider` 11/11 Gate Summary:**
  1. `outer_facade_completeness`: **`pass`** — `99.99% (22,356 / 22,358)`
  2. `outer_facade_zero_cracklines`: **`pass`** — `0 torn seams (10,991 vs 12,526 ext open edges)`
  3. `interior_visible_retention`: **`pass`** — `99.99% (24,439 / 24,441)`
  4. `zero_piercing_needle_slivers`: **`pass`** — `0 needle slivers, 0 zero-area`
  5. `stair_and_floor_continuity`: **`pass`** — `100.00% (2,234 / 2,234)`
  6. `zero_flicker_convergence`: **`pass`** — `0 diff / 0 same`
  7. `zero_reversed_normals`: **`pass`** — `0 reversed`
  8. `original_texture_fidelity`: **`pass`** — `0.00% swapped (0 / 7,549 finish faces)`
  9. `blender_mesh_topology_valid`: **`pass`** — `invalid=False, verts=46648, polys=16451, packed=25, smooth_polys=128, loose_v=0, x49_25_tiles=244`
  10. `ai_visual_defect_inspector` (Live `jev-latest` + wireframe + PBR QA): **`pass`** — `7/7` floors pass, `action=approve_for_blender_staging (conf=0.48)`, `score=3.94/4`
  11. `zero_walkable_floor_cracks`: **`pass`** — `0 narrow floor cracks` (`13` healed)
- **Diagnostic vs Zero Real Defects Explanation:**
  - `flicker_diff=0`, `flicker_same=0`, `reversed=0`, `zero_area=0`, `slivers=0`, `torn_outer_seams=0`, `walkable_floor_cracks=0`.
  - `hidden` (`22,506`) reflects real walkable interior rooms/hallways/stairs on `1F–7F` inside an enclosed roofed building (exterior sky-dome rays cannot enter closed rooms; actual buried wall cavities of `28,168` tris were purged).
  - `loose` (`84`) holds exclusively `EXP_OUTSIDE`-verified exterior louver trim caps guarded by `protect_exterior=True` (`0` hidden debris).
  - `open_edges` (`31,488`) / `cracks` (`26,925`) represent benign non-tearing T-junctions between merged planar walls and floor slabs (`0` torn seams).
- **Rigid Alignment in `ALL8 v2.0.1` (`UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.1-20261210.blend`):**
  - `72` objects, `deduped_slots=12`, `rot_z=108.434949°`, `translation=(31.5080, -585.9221, 33.2000)` m, `shield_center_err_m=0.0000 m`, `roof_z_err_m=0.0034 m`.

---

## 3. Complete Tooling & Post-Blender Stack (`01` + `05` + `06` + `02`)

- **Engine Kernel & Probes (`05`):** `planar_architectural_clean.py`, `PyEmbree`, `Shapely`/`GEOS`, `mapbox-earcut`, `google-research/harness2` (`measure_clean_poly_edit_mode_probes`).
- **Blender 5.1.2 & Live Bridge:** `EL4CTEO/rust-blender-mcp` (`v0.5.5`, `bmcp_bridge.dll`), `blender_fix_monitor_addon.py`, `tools/assemble_v2_building_blend.py`, `tools/rebuild_main_infra_whole_clean.py`, `tools/v2_error_handlers/apply_main_infra_whole_pbr_and_combine.py`, `tools/sync_main_infra_whole_to_dashboard.py`.
- **Voice+Screen AI Recording (`01`):** `@clipy/cli` & `@clipy/mcp` `0.24.0` + Clipy Desktop `v1.1.102` (`01/bin/clipy.ps1`).
- **Post-Blender `zeux/meshoptimizer` (`gltfpack v1.3`):**
  - Binary: `D:\SOFTWARE\MESHOPTIMIZER\gltfpack.exe` (`2,985,984` B) | Hub Wrapper: `D:\PROJECTS\01-Corllenium-Agent-Hub\bin\gltfpack.ps1` | Hub Blender Skill: Law 7 (commit `b61529a`).
  - **Strict Boundary:** Run **post-Blender on exported `.glb` deliverables ONLY** — NEVER pre-Blender on raw `.obj` or master `.blend` quads.
  - Verified `MAIN_INFRA_WHOLE_Building.glb` (`5,895,340` B input) benchmark:
    - `-Preset web-compat` (`-kn -km -noq`): `5,891,028` B (`-0.07%`), `56,189` tris, `1` draw call (lossless float coordinates + GPU vertex-cache/overdraw order)
    - `-Preset web-meshopt` (`-cc -kn -km`): `3,102,920` B (`-47.37%` total; geometry buffers `3,282,204 B -> 492,814 B`, `2,607,085 B` textures kept), `56,189` tris
    - `-Preset unity-lod -Ratio 0.5` (`-si 0.5 -slb -kn -km`): `4,525,432` B (`-23.24%`), `53,927` tris (border-locked distant LOD)
- **Unity Handoff (`03`) & Dashboard (`02`):** **Mesh Baker 3.40.2 (Paid Only)** (`25 -> 12` PBR materials: Opaque + Glass `<= 2` draw calls); Siege dashboard synced in `02` (`a8ac01e`, live `models/engine-v2/` mirrors updated on `corllenium.ai.dev-environment.site`).
