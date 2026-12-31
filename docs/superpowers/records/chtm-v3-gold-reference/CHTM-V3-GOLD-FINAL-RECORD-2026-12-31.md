# CHTM Final V3 Gold Record — `v3.0.0-chtm-final`

- **Status:** **`OWNER_APPROVED_FINAL`** (locked & archived `2026-12-31`)
- **Approved At (UTC):** `2026-12-31T01:41:52Z`
- **Engine Repo / Branch / Commit:** `Corllenium/Corllenium-UC-Building-Repair-Engine` · `feat-dashboard` @ `1b69de2c`
- **Git Tag:** `v3.0.0-chtm-final`
- **Multica Tracking:** `UCBU-4` (`done`), `UCBU-17..27` (`done`), Autopilot `7dbdf05e` (`paused` — prevents stray reopens)
- **Seam Audit Gate (`V3-BAD-030`):** **`AUDIT_SEAMS_TOTAL=0`** across all 12 floors (`WALL_TOP_CAPS_TOTAL=2` non-walkable exterior wall caps classified separately: `3B` `z=5.0`, `4F` north `prismarine_dark` edge)
- **BVH Override Policy:** Strictly zero `--allow-bvh-override` used on final re-promotions (`1B`, `4F`, `5F`)

---

## 1. Three-Output Delivery Summary

| Output | Folder | Role in Unity (`6000.7.1f1`) | Status |
| :--- | :--- | :--- | :--- |
| **Output A** | `A_WITH_FULL_FLOOR_UNDER_WALLS/Floor_<FL>/` | Mapping / 3D floorplan cutaways (continuous under-wall flooring, lazy-loaded in `Resources/MapShowcaseV2`) | **12/12 PASS** |
| **Output B** | `B_3D_MODEL_ONLY/Floor_<FL>/` | Per-floor indoor navigation building blocks + low-poly `_COL.{fbx,glb}` + `unity_mobile_ready.json` | **12/12 PASS** |
| **Output C** | `C_COMBINED_BUILDING/` | Whole stacked 12-floor building + `_COL` proxy + hollow `VIEWS_26` `_EXTERIOR_SHELL` | **`PASS` (`74,743` tris · `193→30` mats)** |

---

## 2. Per-Floor Final Inventory (12/12 Floors)

| Floor | A GLB SHA-256 | B GLB SHA-256 | B Tris | Mats | Open | 5-pt BVH | `_COL` Tris | Slivers `<5cm²` | Mobile Gate |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- | ---: | ---: | :--- |
| `4B` | `fde236e4a4` | `b61da70587` | 1,007 | 15 | 0 | `0/0` | 809 | 0 | `PASS` |
| `3B` | `7d81f595a2` | `4c0fe10b5c` | 1,506 | 17 | 0 | `0/0` | 1,144 | 0 | `PASS` |
| `2B` | `0d1cdb0882` | `20b3f98591` | 12,797 | 18 | 0 | `0/0` | 10,090 | 0 | `PASS` |
| `1B` | `3555c2cfa0` | `fbd2c3ac6f` | 11,305 | 17 | 0 | `0/0` | 9,122 | 0 | `PASS` |
| `4F ★` | `ba78e4e0fe` | `5d59b0408e` | 5,697 | 15 | 0 | `0/0` | 4,160 | 0 | `PASS` |
| `5F` | `e593c129db` | `9d657dde0f` | 11,667 | 17 | 0 | `299/6` | 8,052 | 0 | `PASS` |
| `6F` | `7bd4853c5b` | `06ca29bb72` | 5,776 | 17 | 0 | `0/0` | 3,900 | 0 | `PASS` |
| `7F` | `1fcacb8401` | `3f78e7e9cb` | 6,002 | 17 | 0 | `0/0` | 3,819 | 0 | `PASS` |
| `8F` | `bba12059fa` | `187bd30d7c` | 5,580 | 17 | 0 | `0/0` | 3,525 | 0 | `PASS` |
| `9F` | `5d40581f40` | `db592a9a50` | 5,282 | 17 | 0 | `0/0` | 3,293 | 0 | `PASS` |
| `9M` | `315d7eb502` | `a25f4565a8` | 5,132 | 18 | 0 | `0/0` | 3,539 | 0 | `PASS` |
| `RF` | `ab46db136d` | `50022615f5` | 2,992 | 7 | 0 | `0/0` | 2,489 | 0 | `PASS` |

---

## 3. Output C (`C_COMBINED_BUILDING/`) Final Artifacts

- **Visual Tris:** `74,743`
- **Materials:** `193 → 30` shared materials (`double_sided_opaque_mats=0`, glass `BLEND` verified)
- **Hollow Exterior Shell (`VIEWS_26`):** `12,439` tris (`19` mats)
- **Combined `_COL` Proxy:** `54,539` tris (`0` slivers `<5 cm²`)
- **Material Mismatches / Outdoor Tokens / Drift:** `0` / `0` / `0.000 m`

| File | Size | SHA-256 |
| :--- | ---: | :--- |
| `CHTM_COMBINED_GOLD_V3.blend` | 6.20 MB | `8ac7b28a35bdd08bd83c1021ad121679e52cd08da6b5fd3ad9400fdf717cb2f1` |
| `CHTM_COMBINED_GOLD_V3.fbx` | 1.85 MB | `9bb427ba4217a87de0b508b769351734cda166bc57d2b3f9bcd8d4873af3ef72` |
| `CHTM_COMBINED_GOLD_V3.glb` | 7.66 MB | `4bb90e92ebe897c2e1ef2a656eae2f3527989a4c0273128bd1ba9904a0fcdc9d` |
| `CHTM_EXTERIOR_SHELL.fbx` | 0.38 MB | `bb0a7678021bd03f52bdec05a45cdeb913c205d1d3d5a414b39343d48ac9e111` |
| `CHTM_EXTERIOR_SHELL.glb` | 2.29 MB | `35e186030c3cbf90e521ab78f7dd22bdcf3a8754db5b62d0dd7b64aa062d1fdf` |
| `CHTM_COMBINED_GOLD_V3_COL.fbx` | 1.93 MB | `f5ea4b3f387d563d0973391535a6d1b7db7959bc69018acf84d7e716d64d9a45` |
| `CHTM_COMBINED_GOLD_V3_COL.glb` | 4.36 MB | `bdc07b85696d56eaa0242fe170824393d5c641b20034641e5f0f782ce11a4b82` |

---

## 4. Key Repairs Locked Into This Release

- Basement road rough concrete vs smooth ceramic sidewalk separation (`4B`, `3B`, `2B`, `1B`)
- Emergency stair landing/tread textures aligned to admin reference video without touching walls/columns
- Main stair treads, gold/black nosing, and uniform lobby ceramic tiles restored (`4F`, `5F` threshold split along straight `y=5.000`)
- **`V3-BAD-030`:** Diagonal floor/stair material seams eliminated (`4F`, `5F`, `1B` `fi=6568..6570`, north `0.00097 m²` sliver `fi=4329`) and enforced with reusable `tools/fix_chtm_floor_stair_seams.py --audit-only`
- Unity mobile lag-fix compliance across all 12 floors + Output C (`isReadable=0`, `meshCompression=2`, `generateMeshLods=1`, `boot_scene_excluded_A=true`)

---

## 5. Canonical Storage & Live Links

- **Live Gold Root (`E:`):** `E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\04_CHTM_STACKED_TRIAL\CHTM_ORGANIZED_GOLD_OUTPUT\`
- **Cold Archive (`Z:`):** `Z:\PC-4-STORAGE\Corllenium UC\outputs\CHTM_V3_GOLD_FINAL_20261230\`
- **Repo `05` Record:** `d:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\docs\superpowers\records\chtm-v3-gold-reference\CHTM-V3-GOLD-FINAL-RECORD-2026-12-31.md`
- **Repo `04` Local Record:** `d:\PROJECTS\04-Corllenium-Building-Model-Repair\03_REPAIR_RECORDS\2026-12-31-CHTM-V3-GOLD-FINAL\CHTM-V3-GOLD-FINAL-RECORD.md`
- **Live VPS Dashboards (SHA-256 parity verified `MISMATCHES=0`):**
  - All Buildings Hub: https://uc-model-output.dev-environment.site/ALL_BUILDINGS_GOLD_HUB/index.html
  - CHTM 12-Floor Hub: https://uc-model-output.dev-environment.site/CHTM_ORGANIZED_GOLD_OUTPUT/index.html
  - CHTM Output C 3D Viewer: https://uc-model-output.dev-environment.site/CHTM_ORGANIZED_GOLD_OUTPUT/C_COMBINED_BUILDING/combined_report.html

*(Do NOT edit this finalized release. Any future CHTM change requires a new version tag, e.g. `v3.1.0-chtm`.)*
