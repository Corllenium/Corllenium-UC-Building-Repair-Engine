# PC 5 Handoff — Architecture (`ARCHI`) Engine V3 Gold Floor Repair

- **Date:** `2026-12-31`
- **From:** PC 1 (`LAPTOP-P5T9638M`) — Active program: `MAIN` → `BRS` → `GYM` → `PE`
- **Assigned To:** **PC 5** (alongside **`EDS`**, which PC 5 already owns)
- **Engine Baseline:** Repo `05` (`Corllenium-UC-Building-Repair-Engine`), branch `feat-dashboard`, **`CHTM` final baseline tag `v3.0.0-chtm-final`**
- **Scope:** All **8 `ARCHI` units** (`1F–3F`, `4F–6F`, `7F + Roof`, `Emergency Stairs`) → **Output A + Output B + `_COL` + `unity_mobile_ready.json` → Output C (`ARCHI_COMBINED_GOLD_V3`)**

> **Why `ARCHI` needs extra care:** `ARCHI` is a **split-lineage** building with legacy A/B inversion in older V3 folders (`4F–7F`). **Do NOT blindly overwrite `1F–3F` with raw CKPT-17**, and **do NOT blindly trust legacy V3 `A`/`B` labels** without checking which file actually carries the under-wall slab! Always recover missing/clipped geometry from the **untouched original source** listed per floor below.

---

## 0. Owner-Verified ARCHI Split Starting Pack (`ARCHI_PC5_STARTING_PACK`)

> **Owner Update (`2027-01-01`):** Verified directly against the original Corllenium Dashboard (`02-Corllenium-Siege`), current-game `UC_Buildings_v58.fbx`, and `capms r5.skp` (`skp_ref.obj`).
> - **`1F, 2F, 3F, STAIRS`** → Current-game V2 (`v5.8.14`) — exact match to `UC_Buildings_v58.fbx` & Dashboard Stage 4. Do **NOT** revert to raw CKPT-17 and do **NOT** use older `MapShowcaseV2` GLBs.
> - **`4F, 5F, 6F, 7F` + `7F Roof/Ceiling`** → Lossless clean SketchUp 5 (`capms r5.skp` / `architecture_r5_imported.blend`), rigidly transformed (`det=+1`, `(x,y,z) -> (-x+247.716, -y-562.911, z+30.200)`) to align `< 1 mm` directly on top of `1F–3F`. Exact millimeter & triangle match to Dashboard `skp_ref.obj`.
> - **`03_V2_PBR_MATERIAL_REF_4F_to_7F/`** → PBR material donor reference **ONLY** (`PBR_ARCH_*`). **NEVER** use these 4 `.blend` files for `4F–7F` geometry.

- **Primary Fetch Path — Google Drive (`userdeveloper554@gmail.com`):**
  - **Starting Pack Folder (`ARCHI_PC5_STARTING_PACK`, `32` verified files):** https://drive.google.com/drive/folders/1ApQzcZM49KnTAceQxWxFEq-VBXvPMi9w
  - **1-Click Full ZIP (`149.03 MB` / `156,270,400` bytes):** `1fTF-JArP_U2kptxKfLrkSbJKTJLFopQ9`
    - Download: `gdrive readonly download 1fTF-JArP_U2kptxKfLrkSbJKTJLFopQ9`
    - ZIP SHA-256: `ba54ab72335a5ab5cebfde29a8e0fa03eceec05bb60b05c87c5036af9d9fc28b`
  - **Manifest (`SHA256SUMS.txt`):** `1whB8Bq0RVPhYUFn0WDEVdbW-ctwfa0kV`
  - **Emergency Stair Textures (`04_SHARED_STAIR_TEXTURES`):** https://drive.google.com/drive/folders/1_VwTZMwWbwpcsphBxM5ZfHCFY3mlaVq7
    - `UC_Interior_EmergencyStair_Step.png`: `1bJp2xYiBTmHfYv3Trly1WDqswJ1qE6xN`
    - `UC_Interior_EmergencyStair_Landing.png`: `1olK6McHXboyVepiZNcVNojQZcHnNPmI8`
- **Return Drop Folders — Google Drive (`PC 5 → PC 4`):**
  - **Root (`PC5_FINISHED_V3_GOLD_OUTPUTS`):** https://drive.google.com/drive/folders/1dXXomUQgvhlJVy6wUrw9Ri_4P35CdacG
  - **Finished `EDS` (`EDS_V3_GOLD_FINAL`):** https://drive.google.com/drive/folders/13Ma5poia1y-Q23IjfF8YSGSd3jcveEAg
  - **Finished `ARCHI` (`ARCHI_V3_GOLD_FINAL`):** https://drive.google.com/drive/folders/1pjW_-iNJCqn9e6gvkKl7qhEbxUITrJum
- **LAN Mirror (Optional Fallback — NAS `Z:`, READ-ONLY):** `Z:\PC-4-STORAGE\Corllenium UC\shared_assets\ARCHI_PC5_STARTING_PACK\` (`Z_CHECKED=30 Z_MISMATCHES=0`)
- **Local-First Workflow (PC 5):** Fetch `ARCHI_PC5_STARTING_PACK.zip` + `SHA256SUMS.txt` + emergency stair PNGs from Google Drive to PC 5's **fast local SSD**, verify all entries against `SHA256SUMS.txt`, run ALL Blender 5.1 repairs / 6-dir ray parity / V3 Gold gates / Output A, B, C / QA reports **100% locally**, then upload verified final output ZIPs + manifests + QA reports straight into the Google Drive Return Drop folders above so **PC 4** can pull, verify, and archive them into `E:` & `Z:`.
- **VPS Mirror Status:** Temporarily held pending Hostinger VPS (`uc-model-output.dev-environment.site`) snapshot restore; use Google Drive above (or `Z:` LAN fallback) until PC 1 confirms VPS is back online.
- **Pack Contents:**
  - `01_V2_CURRENT_GAME_1F_to_3F_and_STAIRS/` — `ARCH_1F`, `ARCH_2F`, `ARCH_3F`, `ARCH_STAIRS` (`.blend` + `.glb`, `v5.8.14`)
  - `02_SKETCHUP5_CLEAN_IMPORT_4F_to_7F_AND_ROOF_CEILING/` — `ARCH_4F_r5_clean`, `ARCH_5F_r5_clean`, `ARCH_6F_r5_clean`, `ARCH_7F_r5_clean`, `ARCH_7F_ROOF_CEILING_r5_clean`, `ARCH_7F_FULL_WITH_ROOF_r5_clean` (`.blend` + `.glb`), `ARCH_4F_to_7F_ALL_UNMERGED_PARTS_r5_campus_aligned.blend` (`67` objs, `68,821` tris, `30` packed textures), and raw `capms_r5.skp` (`62.67 MB`)
  - `03_V2_PBR_MATERIAL_REF_4F_to_7F/` — `ARCH_4F..7F_v5.8.14.blend` (**MATERIAL DONOR ONLY**) + `README_MATERIAL_REF_ONLY.txt`
- *(Superseded folder `Z:\PC-4-STORAGE\Corllenium UC\shared_assets\ARCHI_V2_SOURCE_PACK\` has been cleared and holds only a redirect notice to `ARCHI_PC5_STARTING_PACK\`.)*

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

| Unit | Multica Ticket | Starting Folder in `ARCHI_PC5_STARTING_PACK` | Exact Starting Files | Tris / Mats / Objs | Campus Z (Height) | Exact Repair Instructions |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`1F`** | `UCBU-14` | `01_V2_CURRENT_GAME_1F_to_3F_and_STAIRS/` | `ARCH_1F_v5.8.14.blend` / `ARCH_1F.glb` | `6,429` tris · `6` PBR mats | `30.18..36.01 m` | Exact current-game `v5.8.14` V2 model (`UC_Buildings_v58.fbx` `Arch_1F`). Do **NOT** revert to raw CKPT-17 or use `MapShowcaseV2`. Run 6-dir ray parity vs untouched starting file; build V3 Gold A + B + `_COL` to TRUE `0/0/0/0`, `0` diagonal seams. |
| **`2F`** | `UCBU-14` | `01_V2_CURRENT_GAME_1F_to_3F_and_STAIRS/` | `ARCH_2F_v5.8.14.blend` / `ARCH_2F.glb` | `9,669` tris · `7` PBR mats | `34.18..40.95 m` | Same as `1F` — exact `v5.8.14` V2 model; TRUE `0/0/0/0`, `0` diagonal seams. |
| **`3F`** | `UCBU-14` | `01_V2_CURRENT_GAME_1F_to_3F_and_STAIRS/` | `ARCH_3F_v5.8.14.blend` / `ARCH_3F.glb` | `11,304` tris · `8` PBR mats | `40.18..45.95 m` | Same as `1F` — exact `v5.8.14` V2 model; TRUE `0/0/0/0`, `0` diagonal seams. |
| **`4F`** | `UCBU-13` | `02_SKETCHUP5_CLEAN_IMPORT_4F_to_7F_AND_ROOF_CEILING/` | `ARCH_4F_r5_clean.{blend,glb}` | `15,497` tris · `12` mats · `11` objs | `45.181..50.200 m` | Clean campus-aligned SketchUp 5 (`capms r5.skp`, exact mm match to Dashboard `skp_ref.obj`). Keep intact floor slabs, walls & ceiling soffits (`quartz_block_bottom`). Transfer `PBR_ARCH_*` materials from `03_V2_PBR_MATERIAL_REF_4F_to_7F/ARCH_4F_v5.8.14.blend` (material donor only!). Ensure **A = under-wall mapping**, **B = structural nav only**. |
| **`5F`** | `UCBU-13` | `02_SKETCHUP5_CLEAN_IMPORT_4F_to_7F_AND_ROOF_CEILING/` | `ARCH_5F_r5_clean.{blend,glb}` | `14,234` tris · `13` mats · `14` objs | `50.200..55.200 m` | Same as `4F` — clean SketchUp 5 geometry + PBR transfer from `03_V2_PBR_MATERIAL_REF_4F_to_7F/ARCH_5F_v5.8.14.blend`. 6-dir ray parity vs untouched `ARCH_5F_r5_clean`. |
| **`6F`** | `UCBU-13` | `02_SKETCHUP5_CLEAN_IMPORT_4F_to_7F_AND_ROOF_CEILING/` | `ARCH_6F_r5_clean.{blend,glb}` | `14,658` tris · `10` mats · `10` objs | `55.200..60.700 m` | Same as `4F` — clean SketchUp 5 geometry + PBR transfer from `03_V2_PBR_MATERIAL_REF_4F_to_7F/ARCH_6F_v5.8.14.blend`. 6-dir ray parity vs untouched `ARCH_6F_r5_clean`. |
| **`7F + Roof/Ceiling`** | `UCBU-12` | `02_SKETCHUP5_CLEAN_IMPORT_4F_to_7F_AND_ROOF_CEILING/` | `ARCH_7F_r5_clean.{blend,glb}` + `ARCH_7F_ROOF_CEILING_r5_clean.{blend,glb}` (or `ARCH_7F_FULL_WITH_ROOF_r5_clean.{blend,glb}`) | `7F`: `23,666t` (`24` objs, `12` mats) · `Roof`: `766t` (`8` objs, `2` mats) · `Full`: `24,432t` (`32` objs, `13` mats) | `7F`: `59.825..68.143 m` · `Roof`: `64.950..68.385 m` · `Full`: `59.825..68.385 m` | Clean SketchUp 5 geometry preserving all `8` exact roof/ceiling slabs (`Floor:Concrete 250mm:1672187` × 7 + `child_9`, `766` tris). Transfer `PBR_ARCH_*` materials from `03_V2_PBR_MATERIAL_REF_4F_to_7F/ARCH_7F_v5.8.14.blend` (material donor only!). 6-dir ray parity vs untouched `ARCH_7F_FULL_WITH_ROOF_r5_clean`. |
| **`Emergency Stairs`** | `UCBU-2` | `01_V2_CURRENT_GAME_1F_to_3F_and_STAIRS/` | `ARCH_STAIRS_v5.8.14.blend` / `ARCH_STAIRS.glb` | `33,484` tris · `5` mats | `38.74..62.09 m` | Preserve exact vertical alignment across `1F–7F` landings. Apply shared **emergency stair** textures (`UC_Interior_EmergencyStair_Step.png` & `UC_Interior_EmergencyStair_Landing.png`) — flooring/treads/landings ONLY, do NOT recolor stairwell walls! TRUE `0/0/0/0`, `0` diagonal stair-landing seams. |

**Existing PC 1 Audit Artifacts (read-only reference):**
- `D:\SOFTWARE\AI TOOLS SETUP\python-runtime\archi-ucbu16-audit-20261228\ARCHI_AB_REPAIR_BLUEPRINT.json`
- `D:\SOFTWARE\AI TOOLS SETUP\python-runtime\archi-ucbu16-audit-20261228\ARCHI_LIVE_MAPSHOWCASE_BVH_BASELINE.json`
- `D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\V3 Engine Out Rebuild\ARCHI\{4F,5F,6F,7F}\`

**Shared Stair Textures (same pack sent for `EDS` — READ-ONLY on `Z:`):**
- NAS (`Z:`): `Z:\PC-4-STORAGE\Corllenium UC\shared_textures\UC_Stair_Textures_v3\`
- Files: `UC_Interior_MainStair_{Step,Landing}.png`, `UC_Interior_EmergencyStair_{Step,Landing}.png` (use EmergencyStair PNGs on `ARCH_STAIRS` treads/landings ONLY)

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

## 4. Main Site, Dashboard & Return Submission Protocol (`EDS` + `ARCHI`)

- **Main Site & Live Roadmap Sync (`https://corllenium.ai.dev-environment.site/`):**
  - Update `/roadmap/` & `/tasks/` via `01-Corllenium-Agent-Hub/bin/report-work.ps1` and Multica (`UCBU-5` for **`EDS`**, `UCBU-2`/`UCBU-12`/`UCBU-13`/`UCBU-14` for **`ARCHI`**). If PC 5 lacks main-site / dashboard / Multica credentials, ask the owner immediately before closing out.
- **`EDS` Submission (Immediate — Already Finished on PC 5):**
  - Upload finished `EDS_ORGANIZED_GOLD_OUTPUT` (Outputs A, B, `_COL`, `unity_mobile_ready.json`, Output C combined, updated `EDS_GOLD_MANIFEST.json` with `floors_with_organized_ab: 11`, `reports/EDS_<FL>_qa.html`, `viewer_data/<FL>/qa_verdict.json`, `SHA256SUMS.txt`) straight into Google Drive folder **`EDS_V3_GOLD_FINAL`** (`13Ma5poia1y-Q23IjfF8YSGSd3jcveEAg`) so **PC 4** pulls it into `E:` & `Z:` and refreshes `EDS_ORGANIZED_GOLD_OUTPUT/index.html` & `ALL_BUILDINGS_GOLD_HUB/index.html`.
- **`ARCHI` Submission (When All 8/8 Units + Output C Pass):**
  - Update `ARCHI_ORGANIZED_GOLD_OUTPUT/ARCHI_GOLD_MANIFEST.json` (`has_organized_A`, `has_organized_B`, `a_files`, `b_files`, `metrics`, `floors_with_organized_ab`), per-floor HTML QA reports (`reports/ARCHI_<FL>_qa.html`), `viewer_data/<FL>/qa_verdict.json`, and `SHA256SUMS.txt`.
  - Upload verified `ARCHI_V3_GOLD_FINAL_<YYYYMMDD>.zip` + `ARCHI_GOLD_MANIFEST.json` + `SHA256SUMS.txt` straight into Google Drive folder **`ARCHI_V3_GOLD_FINAL`** (`1pjW_-iNJCqn9e6gvkKl7qhEbxUITrJum`) for **PC 4** to pull, verify, and archive to `E:` & `Z:\PC-4-STORAGE\Corllenium UC\outputs\ARCHI_V3_GOLD_FINAL_<DATE>\` (and tag **`v3.0.0-archi-final`**).
  - Publish to VPS `https://uc-model-output.dev-environment.site/ARCHI_ORGANIZED_GOLD_OUTPUT/index.html` (`MISMATCHES=0`) **once PC 1 confirms VPS snapshot restore is complete**.
- Note: Do **not** touch `MAIN`, `BRS`, `CHTM`, or `MAIN_INFRA`.
