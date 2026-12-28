# CHTM Organized Gold Output (`A` = Full Floor Under Walls · `B` = 3D Model Only)

**Owner-Locked Definition (2026-12-28):**
Both **`A`** and **`B`** receive the **exact same** Gold V3 fixes, canonical materials (`13 / 62`, all used), unified bright white flooring/stairs (`littletiles_ltcolored6_-1.png`), `0` Z-fight skirts, `0` zero-area slivers, `0` wire edges, `0` loose verts, and `0 / 0 / 0` broken UVs.

The **only** difference between the two folders:

| Folder | Unity Game Usage | Contents per Floor |
| :--- | :--- | :--- |
| **`A_WITH_FULL_FLOOR_UNDER_WALLS\Floor_XX\`** | **Mapping / Specific Floorplan 3D Display inside Unity game** *(full continuous floor incl. under walls & columns)* | `CHTM_XX_Building` (exact `B` Gold V3 mesh, `open=0`) **+** `CHTM_XX_Flooring_UnderWalls` (cleaned continuous floor layer, `res_zf=0`, same white tile mat, `0` broken UV) |
| **`B_3D_MODEL_ONLY\Floor_XX\`** | **Indoor Navigation** *(Gold V3 structural 3D model only, no extra under-wall floor sheet)* | `CHTM_XX_B_3D_MODEL` (exact Gold V3 building, `open=0`, `13/62` mats, `0` Z-fight, `0` zero-A) |

## Locked `CHTM 4F` Reference Files & Metrics
- **`A_WITH_FULL_FLOOR_UNDER_WALLS/Floor_4F/CHTM_4F_A_FULL_FLOOR.{blend,glb,fbx}`**
  - `2` clean objects (`CHTM_4F_Building` + `CHTM_4F_Flooring_UnderWalls`), `13` unique materials, `7,059` tris, `5,529` edit edges, `385.840 m²` under-wall flooring (`582` Z-fight skirts removed, `res_zf = 0`), `0.000 mm` drift, `0/0/0` broken UV.
- **`B_3D_MODEL_ONLY/Floor_4F/CHTM_4F_B_3D_MODEL.{blend,glb,fbx}`**
  - `1` clean object (`CHTM_4F_GOLD_REF`), `13 / 62` materials (`-79.0%`, all used), `2,608` verts, `4,192` edit edges (`-56.0%`), `5,731` tris (`-66.4%`), `8,414` render edges (`-66.0%`), `open=0`, `cracks=0`, `zero_a=0`, `zfight=0`, `wire=0`, `loose=0`, `0/0/0` broken UV, `0.000 mm` drift, `-0.000659 m²` delta.
- Full manifest & hashes: `CHTM_4F_MANIFEST.json`, `SHA256SUMS.txt`
- Live inspector: `http://127.0.0.1:8765/viewer/chtm4f_inspector.html?v=18`

## Rules for Remaining 11 CHTM Floors (`1B, 2B, 3B, 4B, 5F, 6F, 7F, 8F, 9F, 9M, RF`)
1. Process **every floor separately** into `A_WITH_FULL_FLOOR_UNDER_WALLS/Floor_XX/` and `B_3D_MODEL_ONLY/Floor_XX/` (do **NOT** combine buildings yet).
2. **`MAIN_INFRA`** remains **ON HOLD / untouched**.
3. Never overwrite originals in `V3 Game Assets`, `Z:\PC-4-STORAGE\UC MODELS\`, `03-Corllenium-UC-Game`, or `17-Corllenium-UC-Mobile-Game`.
