# MAIN_INFRA_WHOLE Engine V2 v1.4.4 Repair Record

- **Date:** 2026-12-11
- **Engine Version:** Engine V2 `v1.4.4` (`1.4.4-20261211`) & `ALL8 Full-Campus v2.0.4`
- **Unit ID:** `MAIN_INFRA_WHOLE_Building` (Unified 1F–7F)
- **Status:** `11/11` Engine V2 hard gates **PASS**, `7/7` live JevDecider (`jev-latest`) floors **PASS** (`3.88/4`), `19/19` unit tests **PASS**, `12/12` Campus Studio PBR materials active

---

## 1. Fix Applied in `v1.4.4` / `ALL8 v2.0.4`

### Extended North Roof Trough Concrete Cover Flush to Inline Inner Edge (`d = -13.756 m`)
- **Geometry Defect Resolved:** Under the North diagonal roof trough (`Z = 29.750 .. 30.000 m`, spanning `X = 6.00 .. 40.75 m`, `normal_xy = (0.316228, 0.948683)`), the underside concrete soffit (`Z = 29.750`) previously stopped at `d_pent_out = -13.282 m`, leaving a `0.474 m` wide, `0.25 m` recessed step (`d = -13.756 .. -13.282 m`) in front of the tall penthouse wall (`d_pent_in = -13.756 m`, `Z = 30.00 .. 34.00 m`).
- **Engine V2 + Blender Fix:**
  - Updated `repair_north_roof_ledge_and_parapet()` in `engine/fixes/planar_architectural_clean.py` and added `_extend_north_trough_cover_inline_bmesh()` in `tools/v2_error_handlers/apply_main_infra_whole_pbr_and_combine.py` (`removed=3, added_quads=5`) before `Solutions 1+3+4` welding and dissolve.
  - Extended the `Z = 29.750 m` concrete bottom soffit all the way from `d_parapet_in = -12.333 m` to **`d_pent_in = -13.756 m`**, placed the vertical drop face (`Z = 29.750 .. 30.000 m`) coplanar with the inner penthouse wall at `d_pent_in = -13.756 m`, and kept the exterior `Z = 30.000 m` top cap strictly on `[d_pent_out, d_parapet_in]` (`-13.282 .. -12.333 m`).
- **Verification:**
  - Unit suite: `python -m pytest engine/tests/test_planar_architectural_clean.py -v` -> **19 passed in 4.62s**.
  - Visual Workbench cavity renders `02i_standalone_concrete_angle_x30_to_x38.png` and `02j_standalone_concrete_angle_x34_to_x40.png` confirmed a single flush 90° concrete corner with zero recessed step and zero gap across the span.
  - Standalone PBR (`48,428` verts, `73,736` edges, `17,816` polys, `128` smooth pillar polys, `12` Campus PBR materials, `30` packed images, `local Z = [-3.000, 34.000] m`) and `ALL8` (`71` objects, `world Z = [30.200, 67.200] m`, `roof_z_err = 0.0034 m`) exported cleanly.

### Retains All `v1.4.3` / `v1.4.2` Deliverables
- Combined Engine V2 `Main_Infrustructure_1st_floor` (`Z = 30.20..35.20 m`) at `0.0000 m` alignment and removed old broken `Main_Infrustructure_1st_floor` from `ALL8`.
- Fixed `materials.clear()` wipe bug so all `25` original material assignments map onto all `12` Campus Studio PBR materials (`PBR_ARCH_uc_ext_harrison_white=7555`, `PBR_ARCH_uc_metal_anodized_dark=5169`, `PBR_ARCH_uc_plinth_uc_darkgreen=4034`, `PBR_ARCH_uc_floor_ceramic_40cm=358`, `PBR_GYM_uc_accent_uc_sagegreen=285`, `PBR_ARCH_uc_ceiling_6f_cove_drywall=126`, `PBR_ARCH_uc_stone_granite_grey=63`, `PBR_ARCH_uc_ext_harrison_charcoal=61`, `PBR_GYM_railing_safety_amber=54`, `PBR_ARCH_uc_room_wood_plank_warm=42`, `PBR_ARCH_glass_architectural_clear=41`, `PBR_GYM_steel_truss_darkgreen=28`).
- Geometry errors: `flicker_diff=0`, `flicker_same=0`, `reversed=0`, `loose=0`, `hidden=29` (verified non-cavity), `open_edges=30,606` (`-56.1%`), `cracks=26,379` T-junction vertices (`-71.6%`), `0 torn seams`, `0 narrow floor cracks`.

---

## 2. Published Artifacts & Synced Mirrors

- **Staging (`04`):** `02_STAGING_DEVELOPMENT/PerFloor-EngineV2/MAIN_INFRA_WHOLE/Whole_Building/MAIN_INFRA_WHOLE_Building.glb`
- **Blender (`06`):**
  - `BLENDER/UC-MainInfra-Whole-CleanPBR-v1.4.4-20261211.blend`
  - `BLENDER/UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.4-20261211.blend`
- **Dashboard (`02` & Live cPanel):**
  - Synced `models/engine-v2/index.json` and `models/engine-v2/Main-Infrastructure-Whole/*` to `~/corllenium/app/public/models/engine-v2/` and `~/corllenium/web/models/engine-v2/`
  - Live HTTP verified: `https://corllenium.ai.dev-environment.site/models/engine-v2/Main-Infrastructure-Whole/MAIN_INFRA_WHOLE_EngineV2.manifest.json` (`version=1.4.4-20261211`)
