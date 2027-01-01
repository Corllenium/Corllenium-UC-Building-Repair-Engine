# PC 5 Handoff — Architecture (`ARCHI`) Engine V3 Gold Floor Repair

- **Date:** `2026-12-31`
- **From:** PC 1 (`LAPTOP-P5T9638M`) — Active program: `MAIN` → `BRS` → `GYM` → `PE`
- **Assigned To:** **PC 5** (alongside **`EDS`**, which PC 5 already owns)
- **Engine Baseline:** Repo `05` (`Corllenium-UC-Building-Repair-Engine`), branch `feat-dashboard`, **`CHTM` final baseline tag `v3.0.0-chtm-final`**
- **Scope:** All **8 `ARCHI` units** (`1F–3F`, `4F–6F`, `7F + Roof`, `Emergency Stairs`) → **Output A + Output B + `_COL` + `unity_mobile_ready.json` → Output C (`ARCHI_COMBINED_GOLD_V3`)**

> **Why `ARCHI` needs extra care:** `ARCHI` is a **split-lineage** building with legacy A/B inversion in older V3 folders (`4F–7F`). **Do NOT blindly overwrite `1F–3F` with raw CKPT-17**, and **do NOT blindly trust legacy V3 `A`/`B` labels** without checking which file actually carries the under-wall slab! Always recover missing/clipped geometry from the **untouched original source** listed per floor below.

---

## 0. Owner-Locked ARCHI V2 Source Pack (All 8 Units: `1F–7F` + `STAIRS` + Whole Building)

> **Owner Update (`2027-01-01`):** Start **ALL `ARCHI` floors (`1F–7F` + `STAIRS`)** from the verified **Corllenium Dashboard V2 source pack** below (with `UC_Buildings_v58.fbx` kept as the untouched 6-direction ray-parity truth). Do **NOT** revert any floor to raw CKPT-17 or older inverted V3 trials.

- **Download Page (Individual Files + Checksums):** https://uc-model-output.dev-environment.site/ALL_BUILDINGS_GOLD_HUB/archi_v2_source_pack/index.html
- **1-Click Full ZIP (`86.45 MB` · `24` model files):** https://uc-model-output.dev-environment.site/ALL_BUILDINGS_GOLD_HUB/archi_v2_source_pack/ARCHI_V2_SOURCE_PACK.zip
  - ZIP SHA-256: `ecef1aa506bdfbdf5a8acbd0de27dfb23600c8bfab3b9003fd5479e389149ded`
- **SHA-256 Manifest:** https://uc-model-output.dev-environment.site/ALL_BUILDINGS_GOLD_HUB/archi_v2_source_pack/SHA256SUMS.txt
- **NAS Mirror (`Z:`):** `Z:\PC-4-STORAGE\Corllenium UC\shared_assets\ARCHI_V2_SOURCE_PACK\`
- **VPS Upload Parity:** Verified `VPS_CHECKED=29 MISMATCHES=0`
- **Contents:**
  - `v2_dashboard_per_floor_glb/` — `ARCH_1F.glb`..`ARCH_7F.glb`, `ARCH_STAIRS.glb` (`v5.8.14`, identical to `01_input_floors/` & `05_ENGINE_V3_AND_SIEGE_DISPLAY/01_engine_v3_display_glbs/`)
  - `v2_dashboard_per_floor_blend/` — `ARCH_1F.blend`..`ARCH_7F.blend`, `ARCH_STAIRS.blend`
  - `v2_dashboard_whole/` — `ARCHI.glb` (`sha10 2914a740ff`, `112,705` tris, `14` mats — Siege / Corllenium Dashboard whole building)
  - `mapshowcase_v2_glb/` — `ARCHI_Floor_1F.glb`..`ARCHI_Floor_7F.glb` (`MapShowcaseV2` parity references)

---

## 1. Quick Start on PC 5 (Pull Latest Engine V3 First)

```powershell
cd <path-to-05-Corllenium-UC-Building-Repair-Engine>
git fetch origin --tags
git checkout feat-dashboard
git pull origin feat-dashboard
git show --stat v3.0.0-chtm-final
```

Read these skills/rules in `01-Corllenium-Agent-Hub` before touching any mesh:
- `uc-engine-v3-repair` (`SKILL.md`)
- `v3-gold-zero-gate-autopilot` (`SKILL.md`)
- `bad-md-gardener` (`SKILL.md`) + `05/BAD.md` (especially `V3-BAD-030`: 0 walkable diagonal floor/stair seams)

---

## 2. Exact Per-Floor Source & Recovery Matrix (8 Units)

Untouched current-game master FBX:
- `UC_Buildings_v58.fbx` (SHA-256 `12d6e4180600f4973c13f08ee462de01552cb52047602b0cbe4a2b72075f873b`)
- PC 1 copy: `E:\Corllenium model backup\01_DEPLOYED_PRODUCTION\03_Unity_FBX_And_Textures\UC_Buildings_v58.fbx`

| Unit | Multica Ticket | Source Rule | Untouched `UC_Buildings_v58.fbx` Object | `01_input_floors` (v5.8.14) | `MapShowcaseV2` GLB | Exact Recovery & Repair Instructions |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`1F`** | `UCBU-14` | **`v2_custom_modeled`** (keep V2!) | `Arch_1F` (`10,807` tris, `Z=30.18..36.01 m`) | `ARCH_1F.{blend,glb}` (`sha10 fb3a4e2990`, `6,429` tris) | `ARCHI_Floor_1F.glb` (`sha10 17e669e0ce`, `16,440` tris) | **Do NOT revert to raw CKPT-17.** Start from the custom-modeled V2 game floor; verify 6-dir ray parity vs untouched `Arch_1F`; run Engine V3 directly to TRUE `0/0/0/0`, compact A under-wall slab, 0 diagonal seams. |
| **`2F`** | `UCBU-14` | **`v2_custom_modeled`** (keep V2!) | `Arch_2F` (`15,565` tris, `Z=34.18..40.95 m`) | `ARCH_2F.{blend,glb}` (`sha10 48c6fc9bb2`, `9,669` tris) | `ARCHI_Floor_2F.glb` (`sha10 fff0092c01`, `13,824` tris) | Same as `1F` — keep custom V2 model, do NOT revert to CKPT-17; run Engine V3 to TRUE `0/0/0/0`. |
| **`3F`** | `UCBU-14` | **`v2_custom_modeled`** (keep V2!) | `Arch_3F` (`19,538` tris, `Z=40.18..45.95 m`) | `ARCH_3F.{blend,glb}` (`sha10 a7a0a6106a`, `11,304` tris) | `ARCHI_Floor_3F.glb` (`sha10 8174a9c177`, `11,875` tris) | Same as `1F` — keep custom V2 model, do NOT revert to CKPT-17; run Engine V3 to TRUE `0/0/0/0`. |
| **`4F`** | `UCBU-13` | **Original `Arch_4F` recovery + V3** | `Arch_4F` (`21,564` tris, `Z=45.18..51.18 m`) | `ARCH_4F.{blend,glb}` (`sha10 e8147d2ff5`, `12,415` tris) | `ARCHI_Floor_4F.glb` (`sha10 d4ef8b74ab`, `12,223` tris) | Survey OBJ: `05/data/v3pairs24/trials19/survey/ARCHI-4F/source.obj`. Reference prior trial `4F t17` (`archi-4f6f-20261228/archi-4f/t17`) ONLY after recovering any missing/clipped original faces against untouched `Arch_4F`. **Un-invert legacy A/B** so **A = under-wall mapping**, **B = structural nav only**. |
| **`5F`** | `UCBU-13` | **Original `Arch_5F` recovery + V3** | `Arch_5F` (`20,622` tris, `Z=50.20..56.20 m`) | `ARCH_5F.{blend,glb}` (`sha10 83b66a4487`, `11,681` tris) | `ARCHI_Floor_5F.glb` (`sha10 ecdbd99123`, `12,070` tris) | Survey OBJ: `05/data/v3pairs24/trials19/survey/ARCHI-5F/source.obj`. Reference `5F p7-04-verified` (`archi-4f6f-20261228/archi-5f/p7-04-verified`) with 6-dir ray parity against untouched `Arch_5F`. **Un-invert legacy A/B**. |
| **`6F`** | `UCBU-13` | **Original `Arch_6F` recovery + V3** | `Arch_6F` (`19,766` tris, `Z=55.20..61.20 m`) | `ARCH_6F.{blend,glb}` (`sha10 ef1952086a`, `11,533` tris) | `ARCHI_Floor_6F.glb` (`sha10 94ca2038b0`, `11,534` tris) | Survey OBJ: `05/data/v3pairs24/trials19/survey/ARCHI-6F/source.obj`. Reference `6F t14` (`archi-4f6f-20261228/archi-6f/t14`) with 6-dir ray parity against untouched `Arch_6F`. **Un-invert legacy A/B**. |
| **`7F + Roof`** | `UCBU-12` | **Original `Arch_7F` recovery + `t17` fixes** | `Arch_7F` (`28,997` tris, `Z=59.82..68.38 m`) | `ARCH_7F.{blend,glb}` (`sha10 984b6456c4`, `16,190` tris) | `ARCHI_Floor_7F.glb` (`sha10 46683c8806`, `15,177` tris) | Survey OBJ: `05/data/v3pairs24/trials19/survey/ARCHI-7F/source.obj`. Preserve exact roof silhouette + verified `t17` fixes (`05/V3 Engine Out Rebuild/Floor isolation/cells/ARCHI-7F/data/v3pairs24/trials24/archi-7f/t17`: `D1` `33,807→0` gap px, `D2` `6→0` cracks, `D3` UVs). Resolve the **34 remaining dual-exposure front reversals** (`21 P9_DECK` + `13 walls`) cleanly, **un-invert legacy A/B**, and hit TRUE `0/0/0/0`. |
| **`Emergency Stairs`** | `UCBU-2` | **Shared stairwell (`ARCH_STAIRS`)** | `Architecture_emergency_stairs` (`61,432` tris, `Z=38.74..62.09 m`) | `ARCH_STAIRS.{blend,glb}` (`sha10 a89412eef7`, `33,484` tris) | Not in `MapShowcaseV2` | Preserve exact vertical alignment across `1F–7F` landings. Apply CHTM shared **emergency stair** textures (`UC_Interior_EmergencyStair_Step.png` & `UC_Interior_EmergencyStair_Landing.png`) — flooring/treads/landings ONLY, do NOT recolor stairwell walls! TRUE `0/0/0/0`, `0` diagonal stair-landing seams. |

**Existing PC 1 Audit Artifacts (read-only reference):**
- `D:\SOFTWARE\AI TOOLS SETUP\python-runtime\archi-ucbu16-audit-20261228\ARCHI_AB_REPAIR_BLUEPRINT.json`
- `D:\SOFTWARE\AI TOOLS SETUP\python-runtime\archi-ucbu16-audit-20261228\ARCHI_LIVE_MAPSHOWCASE_BVH_BASELINE.json`
- `D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\V3 Engine Out Rebuild\ARCHI\{4F,5F,6F,7F}\`

**Shared Stair Textures (same pack sent for `EDS`):**
- VPS: `https://uc-model-output.dev-environment.site/ALL_BUILDINGS_GOLD_HUB/shared_stair_textures/index.html`
- NAS (`Z:`): `Z:\PC-4-STORAGE\Corllenium UC\shared_textures\UC_Stair_Textures_v3\`
- Files: `UC_Interior_MainStair_{Step,Landing}.png`, `UC_Interior_EmergencyStair_{Step,Landing}.png`

**Cold Archive (READ-ONLY — NEVER MODIFY):**
- `Z:\PC-4-STORAGE\UC MODELS\FINALIZE FIX UC BUILDING MODELS V3 OUTPUT\ARCHI\`

---

## 3. Universal V3 Gold 3-Output Contract (Match `CHTM v3.0.0-chtm-final`)

1. **Output A (`A_WITH_FULL_FLOOR_UNDER_WALLS/Floor_<FL>/`):** Continuous compact 2D-grid under-wall flooring (`6 cm` inset, `res_zf=0`), `area(A) > area(B)`, `SHA256(A) != SHA256(B)`, `broken_uv=0/0/0`, `open_edges=0`, `bvh=0/0`.
2. **Output B (`B_3D_MODEL_ONLY/Floor_<FL>/`):** NO under-wall sheet; **TRUE `0/0/0/0`** (`open_edges=0`, `zero_area=0`, canonical 5-pt BVH `same/opp=0/0`) promoted **WITHOUT `--allow-bvh-override`**; **`0` walkable diagonal floor/stair seams (`V3-BAD-030`)**; `broken_uv=0/0/0`; `unused_mats=0`; `doubleSided=False` on opaque solids; `BLEND` on glass; `0` outdoor material tokens; `0.000 m` world-origin drift; `_COL.{fbx,glb}` (`0` slivers `<5 cm²`); `unity_mobile_ready.json` (`mobile_ready_gate: PASS`).
3. **Output C (`C_COMBINED_BUILDING/`):** Unlocked **only after `8/8` pass A & B**. Run `tools/build_combined_building_v3.py --building ARCHI` → `ARCHI_COMBINED_GOLD_V3.{blend,fbx,glb}`, `_COL.{fbx,glb}`, `_EXTERIOR_SHELL.{fbx,glb}`, `unity_mobile_ready.json`, `SHA256SUMS.txt`, live `combined_report.html`.
4. **Mandatory Ray-Parity & Visual QA:** Never accept `0/0/0/0` alone — run **6-direction ray parity against the untouched original source** (catches missing/clipped slabs, stairs, railings, and aprons bounded by closed meshes, as caught on `MAIN 5F`).
5. **Blender Hygiene:** Single-owner lock (`max_concurrent_tasks=1`), Blender 5.1 `--factory-startup --python-exit-code 1`, `TEMP/TMP/TMPDIR/PYTHONPYCACHEPREFIX` on D: drive. Keep authentic `ARCHI` textures (only apply shared emergency stair textures to `ARCH_STAIRS` treads/landings).

---

## 4. Dashboard & Reporting Protocol

- Update `ARCHI_ORGANIZED_GOLD_OUTPUT/ARCHI_GOLD_MANIFEST.json` (`has_organized_A`, `has_organized_B`, `a_files`, `b_files`, `metrics`, `floors_with_organized_ab`).
- Publish per-floor self-contained HTML QA reports (`reports/ARCHI_<FL>_qa.html`) and `viewer_data/<FL>/qa_verdict.json` to VPS `https://uc-model-output.dev-environment.site/ARCHI_ORGANIZED_GOLD_OUTPUT/index.html` (`MISMATCHES=0`).
- Archive verified final output to `Z:\PC-4-STORAGE\Corllenium UC\outputs\ARCHI_V3_GOLD_FINAL_<DATE>\` and tag **`v3.0.0-archi-final`**.
- Note: Do **not** touch `MAIN`, `BRS`, `CHTM`, or `MAIN_INFRA`.
