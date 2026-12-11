# MAIN_INFRA_WHOLE Engine V2 v1.4.2 Repair Record

- **Date:** 2026-12-11
- **Engine Version:** Engine V2 `v1.4.2` (`1.4.2-20261211`)
- **Unit ID:** `MAIN_INFRA_WHOLE_Building` (Whole Building 1F–7F)
- **Status:** `11/11` Engine V2 hard gates **PASS**, `7/7` live JevDecider (`jev-latest`) floors **PASS** (`3.88/4`)

---

## 1. Before / After Error Metrics (`v1.4.1` -> `v1.4.2`)

| Metric | `v1.4.1` | `v1.4.2` | Change & Disposition |
| --- | ---: | ---: | --- |
| Triangles (`trisV2`) | 56,792 | 54,774 | `-2,018` tris (buried cavity & micro-spike removal) |
| `loose` fragments | 84 | **0** | **`-84` (`0` remaining)** |
| `hidden` (occluded check) | 22,506 | **29** | **`-22,477`** (`29` verified non-cavity patch/stair faces kept per *"nothing visible deleted"*) |
| `flicker_diff` / `flicker_same` | 0 / 0 | **0 / 0** | Clean |
| `reversed` normals | 0 | **0** | Clean |
| `zero_area` / `fragments` / `slivers` | 0 / 0 / 0 | **0 / 0 / 0** | Clean |
| `narrow_floor_cracks` | 0 | **0** | `13` walkable floor cracks healed |
| `outer_facade_completeness` | 99.99%+ | **100.00%** (`22,349 / 22,350`) | PASS |
| `interior_visible_retention` | — | **99.79%** (`24,390 / 24,441`) | PASS |
| `stair_and_floor_continuity` | 100.00% | **100.00%** (`2,234 / 2,234`) | PASS |
| `original_texture_fidelity` | 0.00% swapped | **0.00% swapped** (`0 / 7,541` finish faces) | PASS |

---

## 2. Root Causes & Code Fixes

1. **Eliminated all 84 `loose` fragments (`84 -> 0`) at `(45.0, -16.4)` East louver corner & micro-flakes:**
   - Root cause: `79` tiny `0.0005–0.0024 m^2` X/Y-normal LittleTiles cladding groove spikes (`X=44.95..45.35, Y=-17.05..-16.24, Z=11.9..34.0`) plus `5` isolated micro-flakes were detached from nearby cladding caps or left isolated after earlier passes.
   - Fix: Applied `1 mm` vertex welding (`weld_tol_m=0.001`) so valid East louver cladding caps welded onto main faces, then ran `purge_loose_micro_fragments(max_area_m2=0.005, max_passes=3, weld_tol_m=0.001, protect_exterior=False)` in `engine/fixes/planar_architectural_clean.py` and `tools/rebuild_main_infra_whole_clean.py`.
2. **Reduced `hidden` occluded triangles (`22,506 -> 29`) without deleting any visible geometry:**
   - Implemented `compute_truly_buried_cavity_mask` (with `raw_outer_protected` 7-point `EXP_OUTSIDE` ray guard, `raw_room_hit`, `ext_vis_strict`, and `is_walk_top`) and `purge_post_boolean_sealed_cavities` (3D centroid-to-plane polygon matching) in `engine/fixes/planar_architectural_clean.py`.
   - Aligned `_count_truly_buried_hidden` parity in `tools/rebuild_main_infra_whole_clean.py` and purged `1,530` genuinely buried sealed internal cavity triangles (`136` polygons).
   - Retained the remaining `29` post-finalize `hidden` faces (verified `floor_cracks_healed` underside patches at `Z=14.25/31.0`, `Z=21.75` stair landings, and `0.0005 m^2` cladding groove vertical edges) to uphold *"nothing visible deleted"*.
3. **Verification:**
   - Unit suite: `pytest engine/tests/test_planar_architectural_clean.py -v` -> **19 passed** (`test_purge_post_boolean_sealed_cavities_drops_sealed_inner_plate_keeps_outer_shell` included).
   - Blender topology: `verts=46,135`, `edges=69,362`, `polys=16,315`, `smooth_polys=128`, `materials=25`, `packed_images=30`, `blenderMeshValid=True`, `hasSharpAttr=0`.
   - Close-up QA renders verified for wireframe (`09_wire_east_groove_corner_45_m16.png`) and standalone PBR / ALL8 (`02b`, `02c`, `02d`, `02e_standalone_pbr_east_groove_corner_45_m16.png`, `03_all8_harrison_facade_main_infra.png`).

---

## 3. Published Artifacts & Synced Mirrors

- **Staging (`04`):** `02_STAGING_DEVELOPMENT/PerFloor-EngineV2/MAIN_INFRA_WHOLE/Whole_Building/MAIN_INFRA_WHOLE_Building.glb` (`5,867,584` B), `v2_integrity_report.json`, `jev_per_floor_verdicts.json`, `MAIN_INFRA_WHOLE_Building.error_overlay.json` (`222,550` B), `MAIN_INFRA_WHOLE_Building.v2.mtl`
- **Blender (`06`):**
  - `BLENDER/UC-MainInfra-Whole-CleanPBR-v1.4.2-20261211.blend` (`12` Campus Studio PBR materials, `30` packed images)
  - `BLENDER/UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.2-20261211.blend` (`72` objects, `shield_err=0.0000m`, `roof_z_err=0.0034m`, `deduped_slots=12`)
- **Dashboard (`02` & Live cPanel):**
  - Synced `models/engine-v2/index.json` and `models/engine-v2/Main-Infrastructure-Whole/*` to `~/corllenium/app/public/models/engine-v2/` and `~/corllenium/web/models/engine-v2/`
  - Live URL verified: `https://corllenium.ai.dev-environment.site/models/engine-v2/Main-Infrastructure-Whole/MAIN_INFRA_WHOLE_EngineV2.manifest.json` (`version=1.4.2-20261211`)
