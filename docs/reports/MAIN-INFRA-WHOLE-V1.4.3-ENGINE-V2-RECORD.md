# MAIN_INFRA_WHOLE Engine V2 v1.4.3 Repair Record

- **Date:** 2026-12-11
- **Engine Version:** Engine V2 `v1.4.3` (`1.4.3-20261211`) & `ALL8 Full-Campus v2.0.3`
- **Unit ID:** `MAIN_INFRA_WHOLE_Building` (Unified 1F–7F)
- **Status:** `11/11` Engine V2 hard gates **PASS**, `7/7` live JevDecider (`jev-latest`) floors **PASS** (`3.88/4`), `12/12` Campus Studio PBR materials verified active, Engine V2 1st floor (`Main_Infrustructure_1st_floor`, `Z=30.20..35.20 m`) merged at `0.0000 m` alignment

---

## 1. Fixes Applied in `v1.4.3` / `ALL8 v2.0.3`

### A. Restored All 25 Original Material Assignments onto 12 Campus Studio PBR Materials
- **Root Cause Fixed:** In `tools/v2_error_handlers/apply_main_infra_whole_pbr_and_combine.py`, calling `obj.data.materials.clear()` after remapping polygon `material_index` values caused Blender `bpy` to reset every polygon's `material_index` to `0` (`PBR_ARCH_uc_ext_harrison_white`), silently hiding the green roof, dark green plinth, dark anodized frames/railings, ceramic floor tiles, wood, granite, amber, charcoal, sage green, and clear glass.
- **Fix:** Re-imported authoritative `2F–7F` geometry from `MAIN_INFRA_WHOLE_Building.clean_poly.obj` (which preserves all `25` original `usemtl` assignments across `16,436` raw polygons), saved remapped `new_indices` before `materials.clear()`, restored them via `foreach_set("material_index", new_indices)`, and enforced hard assertions on `pbr_poly_counts` and `apply_local_metric_box_uvs(...)`.
- **Verified Polygon Distribution Across All 12 Campus PBR Materials (`17,814` combined 1F–7F polygons):**
  - `PBR_ARCH_uc_ext_harrison_white`: `7,553`
  - `PBR_ARCH_uc_metal_anodized_dark`: `5,169`
  - `PBR_ARCH_uc_plinth_uc_darkgreen`: `4,034`
  - `PBR_ARCH_uc_floor_ceramic_40cm`: `358`
  - `PBR_GYM_uc_accent_uc_sagegreen`: `285`
  - `PBR_ARCH_uc_ceiling_6f_cove_drywall`: `126`
  - `PBR_ARCH_uc_stone_granite_grey`: `63`
  - `PBR_ARCH_uc_ext_harrison_charcoal`: `61`
  - `PBR_GYM_railing_safety_amber`: `54`
  - `PBR_ARCH_uc_room_wood_plank_warm`: `42`
  - `PBR_ARCH_glass_architectural_clear`: `41`
  - `PBR_GYM_steel_truss_darkgreen`: `28`

### B. Fetched & Combined Engine V2 1st Floor (`Main_Infrustructure_1st_floor`) & Replaced Old Broken 1F
- Fetched `Main_Infrustructure_1st_floor` from `D:\PROJECTS\06-Environment-Authoring\BLENDER\BUILDINGS\MAIN_INFRA_EngineV2.blend` (`5,774` tris -> cleaned via `0.001 m` remove-doubles + `0.5°` material-delimited limited dissolve to `2,371` verts / `1,500` clean polygons across all 5 original materials).
- Transformed into local coordinates using exact campus matrix `M_CAMPUS_EXACT` (`rot_deg=108.4349°`, `t=(31.7474, -585.2528, 33.2000)`, matching all 7 `MAIN_INFRA_EngineV2` floors), joined cleanly into `MAIN_INFRA_WHOLE_Building`, and welded `Z=2.00 m` seam vertices at `0.001 m` while protecting all `128` smooth circular pillar polygons.
- Removed the old broken `Main_Infrustructure_1st_floor` (which had the North wall hole and floating checkered strip) from `ALL8` in `UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.3-20261211.blend` (`world_z=[30.200, 67.200]`, `roof_z_err=0.0034 m`).

### C. Forensic Breakdown of `open_edges` (`30,606`) & `cracks` (`26,379`)
- `open_edges` (`69,777 -> 30,606`, `-56%`) and `cracks` (`92,856 -> 26,379`, `-72%`) in `engine/detectors/errors.py` measure **unshared triangle edges (`EDGE_OPEN`)** and **T-junction vertices (`topo.t_vertices`)**, NOT visible mesh gaps.
- Out of `30,606` open edges on `MAIN_INFRA_WHOLE_Building.v2.obj` (`54,774` tris), **`20,834` (`68.1%`)** touch a T-junction vertex where a perpendicular wall, floor slab, louver slat, or window mullion meets a large flat quad (`open_edge` lengths up to `36.63 m`).
- Forcing T-junctions/open edges to `0` would require re-splitting clean single-quad walls back into dense diagonal triangle grids. Actual visible seam integrity is verified independently as **`0 torn seams`** (`outer_facade_zero_cracklines`) and **`0 narrow floor cracks`** (`zero_walkable_floor_cracks`).

---

## 2. Published Artifacts & Synced Mirrors

- **Staging (`04`):** `02_STAGING_DEVELOPMENT/PerFloor-EngineV2/MAIN_INFRA_WHOLE/Whole_Building/MAIN_INFRA_WHOLE_Building.glb` (`25,959,704` B with `12` PBR primitives & `30` packed textures)
- **Blender (`06`):**
  - `BLENDER/UC-MainInfra-Whole-CleanPBR-v1.4.3-20261211.blend` (`48,428` verts, `73,731` edges, `17,814` polys, `128` smooth polys, `12` PBR materials, `30` packed images, `local Z=[-3.000, 34.000]`)
  - `BLENDER/UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.3-20261211.blend` (`71` objects, `world Z=[30.200, 67.200]`, `roof_z_err=0.0034 m`, `deduped_slots=12`)
- **Dashboard (`02` & Live cPanel):**
  - Synced `models/engine-v2/index.json` and `models/engine-v2/Main-Infrastructure-Whole/*` to `~/corllenium/app/public/models/engine-v2/` and `~/corllenium/web/models/engine-v2/`
  - Live HTTP verified: `https://corllenium.ai.dev-environment.site/models/engine-v2/Main-Infrastructure-Whole/MAIN_INFRA_WHOLE_EngineV2.manifest.json` (`version=1.4.3-20261211`)
