# Next-Buildings Engine V3 Gold Plan (`MAIN` → `BRS` → `GYM` → `PE`) · PC 5: `EDS` + `ARCHI`

- **Date:** `2026-12-31`
- **CHTM Baseline:** **`v3.0.0-chtm-final`** (OWNER APPROVED — 12/12 A+B + Output C PASS, `AUDIT_SEAMS_TOTAL=0`, `UCBU-4` + `UCBU-17..27` ALL `done`, Autopilot `7dbdf05e` paused)
- **Out-of-Scope / Delegated / Protected:**
  - **`EDS` (`UCBU-5` / `UCBU-28..38`):** Removed/cancelled from PC 1 Multica & `UC-EDS Floor Verifier` archived — **handled exclusively on PC 5**.
  - **`ARCHI` (`UCBU-2` / `UCBU-12..14`):** **Delegated to PC 5** — full per-floor recovery & handoff spec at [`docs/superpowers/handoffs/2026-12-31-pc5-archi-v3-gold-handoff.md`](../handoffs/2026-12-31-pc5-archi-v3-gold-handoff.md).
  - **`MAIN_INFRA` (`UCBU-8`):** Strictly **ON HOLD** (read-only canonical PBR texture reference for `MAIN` `01–08`).
  - **Cold Source Archives:** NEVER modify `Z:\PC-4-STORAGE\UC MODELS\FINALIZE FIX UC BUILDING MODELS V3 OUTPUT\`.

---

## 1. Universal 3-Output Standard (Mandatory for EVERY Building)

Every building MUST ship all three outputs matching the finalized `CHTM v3.0.0-chtm-final` standard before being tagged `v3.0.0-<bld>-final`:

| Output | Folder | Unity `6000.7.1f1` Role | Mandatory Hard Gates |
| :--- | :--- | :--- | :--- |
| **Output A** | `A_WITH_FULL_FLOOR_UNDER_WALLS/Floor_<FL>/` | Mapping & 3D floorplan cutaways (lazy-loaded in `Resources/MapShowcaseV2`, 0 MB boot cost) | Continuous compact 2D-grid under-wall flooring (`6 cm` inset, `res_zf=0`), `area(A) > area(B)`, `SHA256(A) != SHA256(B)`, `broken_uv=0/0/0`, `open_edges=0` on building shell, `bvh=0/0` |
| **Output B** | `B_3D_MODEL_ONLY/Floor_<FL>/` | Per-floor indoor navigation blocks + low-poly `_COL` physics proxy | **NO** under-wall sheet; `open_edges=0`, `zero_area=0`, canonical 5-pt BVH `same/opp = 0/0` promoted **WITHOUT `--allow-bvh-override`**, `broken_uv=0/0/0`, `unused_mats=0`, **0 walkable diagonal floor/stair seams (`V3-BAD-030`)**, `doubleSided=False` on opaque solids, `BLEND` on glass, `0` outdoor material tokens (`sidewalk/road/asphalt/tarmac/grass/water`), `0.000 m` world-origin drift, `_COL.{fbx,glb}` with `0` slivers `<5 cm²`, `unity_mobile_ready.json` (`mobile_ready_gate: PASS`), `CI_PASS` |
| **Output C** | `C_COMBINED_BUILDING/` | Whole stacked building for indoor nav + hollow `VIEWS_26` exterior shell for outdoor rendering | Unlocked **only after N/N floors pass A & B**. Built via `tools/build_combined_building_v3.py`: `<BLD>_COMBINED_GOLD_V3.{blend,fbx,glb}`, `<BLD>_COMBINED_GOLD_V3_COL.{fbx,glb}`, `<BLD>_EXTERIOR_SHELL.{fbx,glb}`, `<BLD>_COMBINED.unity_mobile_ready.json`, `SHA256SUMS.txt`, live `combined_report.html`, updated `ALL_BUILDINGS_GOLD_HUB`, VPS `MISMATCHES=0`, `Z:` cold archive, Git tag `v3.0.0-<bld>-final` |

---

## 2. Per-Floor Execution Rules & Quality Gates

1. **Single-Owner Blender Lock:** `max_concurrent_tasks=1` on Blender jobs. Always run Blender 5.1 with `--factory-startup --python-exit-code 1` and D: drive `TEMP/TMP/TMPDIR/PYTHONPYCACHEPREFIX`.
2. **Nothing Visible Deleted:** Always run 6-direction ray parity vs untouched floor baseline before promotion. Reject any `solid_rebuild` fallback that drops walls, canopies, beams, or stairs (as caught on `MAIN 1F`).
3. **Engine V3 + `BAD.md` Loop:** Any recurring defect or probe blind spot gets logged in `05/BAD.md` (`OPEN → GATED → FIXED`) with a deterministic check first (e.g. `V3-BAD-030` diagonal floor/stair seam audit).
4. **Maker / Checker Cross-Model QA:**
   - **Maker:** Building verifier (`UC-<BLD> Floor Verifier`) builds, polishes, promotes, updates `<BLD>_GOLD_MANIFEST.json`, renders EEVEE QA PNGs (`iso_se`, `iso_nw`, `top`, `A_underwall_top`, stair/seam close-ups).
   - **Checker:** `UC-Independent Floor QA` (`325dcb06`, now running online **Codex `794dc67b`** after Claude subscription auth block was fixed) independently audits PNGs + GLB metrics before closing `done`.
5. **Manifest Hygiene:** Always update top-level `has_organized_A`, `has_organized_B`, `a_files`, `b_files`, `metrics`, and `floors_with_organized_ab` so VPS dashboards stay accurate automatically.

---

## 3. Building-by-Building Execution Plan

### Phase 1 — `MAIN` (ACTIVE NOW · `UCBU-7` · `UC-MAIN Floor Verifier` · 8 Floors)

- **Texture Rule:** ALL floors `01–08` adapt unified **`MAIN_INFRA`** PBR textures (`PBR_ARCH_uc_ext_harrison_white`, `uc_floor_ceramic_40cm`, `uc_plinth_uc_darkgreen`, `uc_ceiling_6f_cove_drywall`, `uc_stone_granite_grey`, `glass_architectural_clear`). Zero `ltcolored6`. Keep `MAIN_INFRA` itself read-only / ON HOLD.

| Floor | Issue | Current Status | Source / Required Fix | Required Outputs |
| :--- | :--- | :--- | :--- | :--- |
| `01` (`1F`) | `UCBU-39` | **`done` (GOLD_READY)** | Rebuilt from untouched `MAIN_1F.glb` (`ac7d9cb04c`); `CI_PASS 100/100`, TRUE `0/0/0/0`, `A=8b9c6f091d`, `B=1a38a3fc7d`, `COL=d171ab2c26` | A + B + `_COL` live on VPS |
| `02` (`2F`) | `UCBU-7` | **`done` (GOLD_READY)** | `CI_PASS 100/100`, TRUE `0/0/0/0`, `A=a818fa5444`, `B=e0338d8115` | A + B + `_COL` live on VPS |
| `03` (`3F`) | `UCBU-40` | **`done` (GOLD_READY)** | `CI_PASS 95/100`, TRUE `0/0/0/0`, `A=77f9ffd784`, `B=398062aa19`, `COL=365c892249` (minor note: west red-clay canopy & north parapet `+17mm` logged) | A + B + `_COL` live on VPS |
| `04` (`4F★`) | `UCBU-7` | **`done` (GOLD_REF)** | Golden Reference locked: `CI_PASS 95/100`, TRUE `0/0/0/0`, `A=f20f54ac6e`, `B=26e98c2c2f` | A + B + `_COL` live on VPS |
| `05` (`5F`) | `UCBU-41` | **`todo` (LIVE NOW)** | Source `01_input_floors/MAIN_5F.glb` (`2.24 MB`). Check any `solid_v2` against ray parity, apply unified `MAIN_INFRA` PBR, 0 diagonal seams, TRUE `0/0/0/0` | A + B + `_COL` + receipt + QA |
| `06` (`6F`) | `UCBU-42` | `backlog` | Source `MAIN_6F.{blend,glb}` + existing staged report; apply unified `MAIN_INFRA` PBR, TRUE `0/0/0/0`, 0 diagonal seams | A + B + `_COL` + receipt + QA |
| `07` (`7F`) | `UCBU-43` | `backlog` | Source `MAIN_7F.{blend,glb}`; apply unified `MAIN_INFRA` PBR, TRUE `0/0/0/0`, 0 diagonal seams | A + B + `_COL` + receipt + QA |
| `08` (Roof) | `UCBU-44` | `backlog` (SOURCE LOCKED) | **MANDATORY current-game source:** `UC_Buildings_v58.fbx` (`12d6e418...`) → **`Main_8th_Floor_obj`** (`10,113` tris, `Z=68.20..78.35 m`). `01_input_floors/MAIN_8F.glb` (`5,971` tris, `757e127140`) is quad-simplified secondary ref only. Keep `Main_8th_Floor_Hall_Roof_Lighting` (`269,292` tris) OUT of structural `Floor_08`. Unified `MAIN_INFRA` PBR, TRUE `0/0/0/0` | A + B + `_COL` + receipt + QA |
| **Output C** | `UCBU-7` | Locked until `8/8` | Run `build_combined_building_v3.py --building MAIN` across `01..08`, verify stack alignment, VPS `MISMATCHES=0`, archive to `Z:`, tag **`v3.0.0-main-final`** | `MAIN_COMBINED_GOLD_V3` + `_EXTERIOR_SHELL` + `_COL` |

---

### Phase 2 — `BRS` (PREPARED & NEXT AFTER `MAIN` · `UCBU-3` / `UCBU-45..56` · `UC-BRS Floor Verifier` · 12 Floors)

- **Golden Reference Floor:** **`BRS 5F ★` (`UCBU-50`)** — updated from earlier `GF` candidate!
- **Inventory:** All `12/12` inputs (`.blend` + `.glb`) and `12/12` legacy comparison reports staged; all 12 Multica tickets (`UCBU-45..56`, **`backlog`** until `MAIN` finishes) updated with exact verified source mapping; live QA dashboard at `https://uc-model-output.dev-environment.site/BRS_ORGANIZED_GOLD_OUTPUT/index.html`.
- **CRITICAL `+1` Source Offset Warning:** In `UC_Buildings_v58.fbx` (`12d6e418...`) and `01_input_floors/BRS_*`, **every floor from `GF`–`10F` is numbered `+1` higher than its display label!** For example, `01_input_floors/BRS_5F.glb` is **`4F`** (`BRS_5th_floor_obj`), while **`BRS 5F ★` Golden Reference** is **`BRS_6th_floor_obj`** (`01_input_floors/BRS_6F.glb` / `MapShowcaseV2/BRS/BRS_Floor_5F.glb`). Always follow the table below!
- **Texture Rule:** Keep authentic BRS textures; preserve `GAME01` alignment with deployed game coordinates.

| Floor | Issue | Exact `UC_Buildings_v58.fbx` Object | `01_input_floors` | `MapShowcaseV2` GLB | Z Range (m) | Tris | Role / Status |
| :--- | :--- | :--- | :--- | :--- | :--- | ---: | :--- |
| **`GF`** | `UCBU-45` | `BRS_2nd_floor_obj` | `BRS_2F` | `BRS_Floor_GF.glb` (`00236b8ace`) | `38.20..43.20` | `13,891` | `backlog` · G23 baseline (follows `5F ★`) |
| **`GAME01`** | `UCBU-46` | `BRS_1st_floor_obj` | `BRS_1F` | — (sub-GF) | `32.20..38.20` | `2,932` | `backlog` · Sub-GF game-source floor |
| `2F` | `UCBU-47` | `BRS_3rd_floor_obj` | `BRS_3F` | `BRS_Floor_2F.glb` (`a08db02232`) | `43.20..53.45` | `16,596` | `backlog` |
| `3F` | `UCBU-48` | `BRS_4th_floor_obj` | `BRS_4F` | `BRS_Floor_3F.glb` (`5e963eeab9`) | `48.09..54.20` | `18,759` | `backlog` |
| `4F` | `UCBU-49` | `BRS_5th_floor_obj` | **`BRS_5F`** (trap!) | `BRS_Floor_4F.glb` (`0073ad9c53`) | `54.20..59.20` | `20,288` | `backlog` |
| **`5F ★`** | **`UCBU-50`** | **`BRS_6th_floor_obj`** | **`BRS_6F`** (`69096663e5`) | **`BRS_Floor_5F.glb`** (`bb285324c9`) | **`59.19..64.20`** | **`16,061`** | **`backlog` · ★ GOLDEN REFERENCE** |
| `6F` | `UCBU-51` | `BRS_7th_floor_obj` | `BRS_7F` | `BRS_Floor_6F.glb` (`4d7727db82`) | `64.18..69.20` | `17,944` | `backlog` |
| `7F` | `UCBU-52` | `BRS_8th_floor_obj` | `BRS_8F` | `BRS_Floor_7F.glb` (`2b311a9b17`) | `69.18..74.20` | `17,783` | `backlog` |
| `8F` | `UCBU-53` | `BRS_9th_floor_obj` | `BRS_9F` | `BRS_Floor_8F.glb` (`078881e513`) | `74.17..79.20` | `18,411` | `backlog` |
| `9F` | `UCBU-54` | `BRS_10th_floor_obj` | `BRS_10F` | `BRS_Floor_9F.glb` (`0e2c220f1b`) | `79.17..84.20` | `18,696` | `backlog` |
| `10F` | `UCBU-55` | `BRS_11th_floor_obj` | `BRS_11F` | `BRS_Floor_10F.glb` (`c1816efb66`) | `84.20..90.20` | `11,208` | `backlog` |
| `12F` | `UCBU-56` | `BRS_12th_floor_obj` | `BRS_12F` | — (roof) | `90.20..96.79` | `4,036` | `backlog` · Roof / top floor |
| **Output C** | `UCBU-3` | All `12/12` combined | — | — | — | — | Locked until `12/12` → tag **`v3.0.0-brs-final`** |

---

### Phase 3 — `GYM` (`UCBU-6` / `UCBU-15` · `UC-GYM Floor Verifier` · 5 Floors)

- **Why:** Small stack (`5` floors), all `5/5` inputs & `5/5` comparison reports already staged, and isolated `gym-fix-20261227` exists for audit (`UCBU-15`).
- **Texture Rule:** Keep authentic GYM textures (court floor, bleachers/balcony, walls, roof). Never swap to CHTM white tiles.

| Floor | Current State | Key Fix / Audit Focus | Required Outputs |
| :--- | :--- | :--- | :--- |
| `1F` | `REPORT_STAGED` | Audit `gym-fix-20261227` vs untouched baseline; establish GYM Golden Ref floor (usually `1F` or `2F`); fix open edges, court/wall Z-fighting, stair seams | A + B + `_COL` + receipt + QA |
| `2F` | `REPORT_STAGED` | Preserve balcony/bleacher rails & opening cutouts; TRUE `0/0/0/0`, 0 outdoor tokens | A + B + `_COL` + receipt + QA |
| `3F` | `REPORT_STAGED` | Align floor-to-floor perimeter & stairwells; TRUE `0/0/0/0`, 0 diagonal seams | A + B + `_COL` + receipt + QA |
| `4F` | `REPORT_STAGED` | Check mezzanine/upper trusses (no deleted visible struts); TRUE `0/0/0/0` | A + B + `_COL` + receipt + QA |
| `5F` | `REPORT_STAGED` | Roof/ceiling cap watertightness & exterior silhouette parity; TRUE `0/0/0/0` | A + B + `_COL` + receipt + QA |
| **Output C** | Locked until `5/5` | `build_combined_building_v3.py --building GYM`, VPS `MISMATCHES=0`, archive `Z:`, tag **`v3.0.0-gym-final`** | `GYM_COMBINED_GOLD_V3` + `_EXTERIOR_SHELL` + `_COL` |

---

### Phase 4 — `PE` (`UCBU-9` · `UC-PE Floor Verifier` · 6 Floors)

- **Inventory:** All `6/6` inputs ready; R3 comparison reports already staged for `3F`, `4F`, `5F`.
- **Texture Rule:** Keep authentic PE textures (never swap to CHTM white tiles). Pay special attention to **0 outdoor material tokens** on open courts/decks so Unity `FloorDetector` never triggers false aerial view.

| Floor | Current State | Key Fix / Audit Focus | Required Outputs |
| :--- | :--- | :--- | :--- |
| `1F` | `INPUT_READY` | Full baseline audit vs untouched source; ground-floor thresholds & stair bases; TRUE `0/0/0/0` | A + B + `_COL` + receipt + QA |
| `2F` | `INPUT_READY` | Stair landings & corridor floor uniformity; 0 diagonal seams; TRUE `0/0/0/0` | A + B + `_COL` + receipt + QA |
| `3F` | `REPORT_STAGED` | Consume R3 comparison findings; lock as candidate PE Golden Reference floor | A + B + `_COL` + receipt + QA |
| `4F` | `REPORT_STAGED` | Consume R3 comparison findings; court/deck/wall parity; TRUE `0/0/0/0` | A + B + `_COL` + receipt + QA |
| `5F` | `REPORT_STAGED` | Consume R3 comparison findings; upper deck/railing integrity; TRUE `0/0/0/0` | A + B + `_COL` + receipt + QA |
| `6F` | `INPUT_READY` | Roof/top enclosure watertightness & silhouette parity; TRUE `0/0/0/0` | A + B + `_COL` + receipt + QA |
| **Output C** | Locked until `6/6` | `build_combined_building_v3.py --building PE`, VPS `MISMATCHES=0`, archive `Z:`, tag **`v3.0.0-pe-final`** | `PE_COMBINED_GOLD_V3` + `_EXTERIOR_SHELL` + `_COL` |

---

### Phase 5 — `ARCHI` (DELEGATED TO PC 5 · `UCBU-2` / `UCBU-12..14` · 8 Units)

- **Owner:** **PC 5** (alongside `EDS`). Complete per-floor recovery, source lineage, legacy A/B un-inversion, and V3 Gold contract live at [`docs/superpowers/handoffs/2026-12-31-pc5-archi-v3-gold-handoff.md`](../handoffs/2026-12-31-pc5-archi-v3-gold-handoff.md).
- **Critical Source-Lineage Rule:** `1F–3F` retain V2 custom-modeled game models (`UCBU-14`, do NOT revert to CKPT-17); `4F–7F` recover against untouched `UC_Buildings_v58.fbx` `Arch_{4F..7F}` and un-invert legacy A/B; `Emergency Stairs` (`Architecture_emergency_stairs`, `61,432` tris) uses shared emergency-stair step/landing textures.
- **PC 1 Queue:** PC 1 focuses strictly on `MAIN` → `BRS` → `GYM` → `PE`.

---

---

### Phase 6 — Campus Assembly (`06`) & Unity Mobile Import (`17`)

After each building reaches `v3.0.0-<bld>-final` (including `EDS` from PC 5):
1. Integrate **Output C** + **`_EXTERIOR_SHELL`** + **`_COL`** into `06-Environment-Authoring` and trim exterior sidewalk/road `_COL` to a clean **`2–5 cm` seam** (or `5 cm` drop under ramps) at every doorway threshold.
2. Import **Output A** strictly per-floor (lazy-loaded in Unity `Resources/MapShowcaseV2`, `boot_scene_excluded_A=true`).
3. Verify Unity import flags: `isReadable=0`, `meshCompression=2`, `generateMeshLods=1`, zero `VoidNet` kicks, and green `FloorDetector` indoor/outdoor transitions.
