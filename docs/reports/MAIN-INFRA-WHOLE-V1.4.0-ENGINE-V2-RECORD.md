# MAIN_INFRA_WHOLE Engine V2 `v1.4.0` — Clean-Topology Rebuild, Campus PBR & `ALL8 v2.0.0` Integration Record

**Date:** 2026-12-10  
**Target Destination:** Blender 5.1.2 Campus Studio PBR + `ALL8 v2.0.0` Full-Campus Assembly -> **Mesh Baker 3.40.2 (Paid Only)** -> Unity 6 URP (`03-Corllenium-UC-Game`)  
**Engine Worktree (`05`):** `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/.worktrees/feat-solid-wall-groups-20261125` (`engine/fixes/planar_architectural_clean.py`)  
**Staging Archive (`04`):** `02_STAGING_DEVELOPMENT/PerFloor-EngineV2/MAIN_INFRA_WHOLE/Whole_Building/` + `03_REPAIR_RECORDS/2026-12-10-MAIN-INFRA-WHOLE-v1.4.0/`  
**Standalone & Campus Masters (`06`):**  
- `D:/PROJECTS/06-Environment-Authoring/BLENDER/UC-MainInfra-Whole-CleanPBR-v1.4.0-20261210.blend`  
- `D:/PROJECTS/06-Environment-Authoring/BLENDER/UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.0-20261210.blend`

---

## 1. Root Causes Resolved in `v1.4.0` (`v1.3.0 -> v1.4.0`)

| Problem / Defect | Root Cause Verified | Fix Applied (`05`) | Measured Before -> After |
| :--- | :--- | :--- | :--- |
| **Edit-Mode gridlines inside walls (especially North diagonal facade)** | `v1.3.0` (`88,170` tris) still carried `28,168+` buried internal Minecraft block-slice triangles inside closed wall cavities (`include_all_whole_buried=False` + skipped in rebuild), whose edges touched exterior skins. | Updated `purge_raw_buried_and_cavity_faces(..., include_all_whole_buried=True)` with exact 3-height `viewpoints.interior_probes` (`256` dirs) + `EXP_OUTSIDE` (`128` dirs) protection + `_protect_axis_quad_pairs`, stripping buried wall internals prior to planar boolean. | Buried internal cavity slices purged: **`-28,168`** (`restored_by_guard: 498`); North diag wireframe verified crisp & spiderweb-free (`03_wire_north_diag_facade.png`). |
| **Checkerboard & spiderweb wall fragmentation** | `_slice_polygon_hole_free` split on an all-holes global grid, while `Pass 2` had no angled-wall merge and stored scalar `d_w` instead of 3D centroid sum `c_sum`, causing up to `3–4 mm` lever-arm drift 55 m from the origin. | Replaced with minimal recursive `_split_binary_hole_free` + `_greedy_merge_hole_free_polys`; fixed `geom_planes` to store 3D centroid sum `c_sum` (`d = n · (c_sum / a_sum)`), enforced exact merged vertex deviation guard (`<= 1.35 mm` tilted / `<= 1.505 mm` parallel), and tightened `plane_tol_m=0.0011`, `louver_plane_tol_m=0.0011`. | Blender polygons: `30,875` (`v1.3.0`) -> **`15,037`** (`v1.4.0`, **`-51.3%`**); Tris: `400,682` RAW / `88,170` `v1.3.0` -> **`53,189`** (**`-86.7%`** vs RAW). |
| **Redundant `3.125 cm` LittleTiles facade cladding shells** | Detached cladding tiles (`X=49.25`, `X=48.0`, `X=47.25`, `X=42.25`, `Y=-39.0`, `Y=-38.5`, plus diagonal tower slats) overlapped solid backing walls right behind them, doubling Edit-Mode lines. | Added `strip_redundant_grid_cladding_panels` (`planar_architectural_clean.py`), removing detached panel layers where backing wall continuity holds, with WKT exclusion regions in `rebuild_main_infra_whole_clean.py`. | **`10`** redundant cladding layers stripped (**`-1,490`** polys / **`-3,443`** tris); `east_tower_x49_diag_edges: 0`; `x49_2188_faces: 2`. |
| **Residual `0.0070 m²` walkable floor crack (`Z=31.0`) & post-overlap reversed normals** | `_geom_to_polys` did not recurse into nested `GeometryCollection` parts, leaving 1 floor crack unhealed; running `_heal_walkable_floor_cracks_dual` outside the overlap/flip loop left `5` reversed patch triangles. | Made `_geom_to_polys` recursive and moved `_heal_walkable_floor_cracks_dual` inside the outer parity/overlap/reversed convergence loop in `finalize_planar_parity_and_heal`. | `floor_cracks_healed: 14`; `zero_walkable_floor_cracks`: **`0`**; `zero_reversed_normals`: **`0`**; `zero_flicker_convergence`: **`0 diff / 0 same`**. |
| **Pre-existing `v1.3.0` `>=200:1` ear-clipper sliver artifacts (`X=46.8125`)** | `v1.3.0` contained `1,127` extreme aspect-ratio (`3,308:1`–`16,012:1`) sliver triangles not present in RAW `before.obj`. | Added `_drop_v13_degenerate_slivers` (`max_edge >= 2.0 m`, `min_alt < 0.005 m`, `aspect >= 200.0`) before rebuild in `tools/rebuild_main_infra_whole_clean.py`. | `v13_degenerate_slivers_dropped: 1,127`; `outer_facade_completeness`: **`100.00% (18,604 / 18,604)`**; `outer_facade_zero_cracklines`: **`0 torn seams`**. |
| **Legacy Minecraft flat colors -> Campus Studio PBR & Full-Campus Integration** | Standalone model used flat RAW Minecraft PNGs; needed official Campus PBR materials faithful to the 25 original textures and rigid placement into `ALL8`. | `tools/v2_error_handlers/apply_main_infra_whole_pbr_and_combine.py` maps all `25 -> 12` shared `PBR_ARCH_*`/`PBR_GYM_*` materials with building-local metric box UVs, packs `30` PBR images, and integrates into `ALL8 v2.0.0`. | `shield_center_err_m: 0.0000 m`, `roof_z_err_m: 0.0034 m`, `objs: 72`, `deduped_slots: 12`, `Mesh.validate(): False`, `loose_v: 0`. |

---

## 2. Final Verified Metrics (`MAIN_INFRA_WHOLE` `v1.4.0`)

- **Pytest (`engine/tests/`):** `test_planar_architectural_clean.py`, `test_whole_building_cavity.py`, `test_building_repair.py`, `test_caster.py`, `test_guard.py` -> **`108 passed in 8.32s`**.
- **Pipeline Geometry (`tools/rebuild_main_infra_whole_clean.py`):**
  - Input baseline: `400,682` tris (RAW CKPT-17) / `88,170` tris (`v1.3.0`, `-1,127` pre-existing `>=200:1` slivers -> `87,043` tris)
  - Cavity purge: `-28,168` tris (`restored_by_guard: 498` -> `58,875` tris)
  - Planar boolean: `1,961` planes, `16,646` polys / `56,554` tris (`23` holes autofilled)
  - Cladding strip: `-1,490` polys / `-3,443` tris across `10` layers
  - Final `CleanPolyMesh`: **`15,170` polys** (`49,836` verts)
  - Final `MAIN_INFRA_WHOLE_Building.v2.obj`: **`53,189` tris** (**`-86.7%`** vs RAW `400,682`)
  - Final Blender `Solutions 1+3+4` (`MAIN_INFRA_WHOLE_Building.blend`): **`44,737` verts**, **`66,800` edges**, **`15,037` polys**, **`128` smooth pillar polys**, **`0` loose verts**, **`0` loose edges**, **`invalid=False`**
- **Engine V2 + Live `JevDecider` 11/11 Gate Summary:**
  1. `outer_facade_completeness`: **`pass`** — `100.00% (18,604 / 18,604)`
  2. `outer_facade_zero_cracklines`: **`pass`** — `0 torn seams (11,659 vs 10,384 ext open edges)`
  3. `interior_visible_retention`: **`pass`** — `99.99% (24,451 / 24,453)`
  4. `zero_piercing_needle_slivers`: **`pass`** — `0 needle slivers, 0 zero-area`
  5. `stair_and_floor_continuity`: **`pass`** — `100.00% (2,234 / 2,234)`
  6. `zero_flicker_convergence`: **`pass`** — `0 diff / 0 same`
  7. `zero_reversed_normals`: **`pass`** — `0 reversed`
  8. `original_texture_fidelity`: **`pass`** — `0.00% swapped (0 / 5,203 finish faces)`
  9. `blender_mesh_topology_valid`: **`pass`** — `invalid=False, verts=44737, polys=15037, packed=25, smooth_polys=128, loose_v=0, x49_25_tiles=40`
  10. `ai_visual_defect_inspector` (Live `jev-latest` + 6-view wireframe QA + 6-view PBR/Campus QA): **`pass`** — `7/7` floors PASS, `recommended_action = approve_for_blender_staging (conf=0.4)`, `overall_score_level = 3.94/4`
  11. `zero_walkable_floor_cracks`: **`pass`** — `0 narrow floor cracks` (`14` healed)
- **Rigid Alignment in `ALL8 v2.0.0` (`UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.0-20261210.blend`):**
  - Replaced old `BLD_MAIN_INFRA` superstructure (`Main_Infrustructure_2nd_floor`, `Main_Infrustructure_Building`, `Main_Infra_Shield_Frontage`, `Main_Infra_Roof_Ceiling`, `Sciene_A_Floor_plan_2..6_obj`) while keeping `Main_Infrustructure_1st_floor`, `Main_Infrustructure_West_Connector`, `SKP_Bridge_Only`, and `Courtyard_Center_Ground_Tiles`.
  - Rigid transform: `rot_z = 108.434949°` (`90° + atan(1/3)`), `translation = (31.5080, -585.9221, 33.2000)` m.
  - Alignment parity: `shield_center_err_m = 0.0000 m`, `roof_z_err_m = 0.0034 m`.

---

## 3. Tooling & MCP Stack Verified in `v1.4.0`

- **Engine Kernel & Probes:** `planar_architectural_clean.py`, `PyEmbree` (`EmbreeCaster`), `Shapely`/`GEOS`, `mapbox-earcut`, `google-research/harness2` (`measure_clean_poly_edit_mode_probes`).
- **Blender 5.1.2 & Live Bridge:** `EL4CTEO/rust-blender-mcp` (`v0.5.5`, `bmcp_bridge.dll`, wired in Antigravity/Codex/Claude), headless Blender Solutions 1+3+4 packaging (`remove_doubles(0.001)`, `dissolve_limit(1.0 deg, delimit={'MATERIAL'})`, `dissolve_degenerate(0.0005)`), official `PBR_ARCH_*` & `PBR_GYM_*` shader transfer (`30` packed textures), and dual-object `WIREFRAME` + `BLENDER_EEVEE` visual QA.
- **Voice+Screen AI Recording (`01-Corllenium-Agent-Hub`):** `@clipy/cli` & `@clipy/mcp` `0.24.0` installed on D: with wrapper `01/bin/clipy.ps1`, skill `.agents/skills/clipy/SKILL.md`, and `"clipy"` MCP wired across Antigravity, Codex, and Claude Code.
- **Unity Handoff:** **Mesh Baker 3.40.2 (Paid Only)** ready (`25 -> 12` PBR materials: Opaque + Glass `<= 2` draw calls).
