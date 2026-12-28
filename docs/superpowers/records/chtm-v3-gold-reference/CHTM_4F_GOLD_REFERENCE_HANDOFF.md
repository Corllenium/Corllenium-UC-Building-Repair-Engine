# CHTM 4F — LOCKED GOLD REFERENCE SPEC (All 12 CHTM Floors)

**Status:** `LOCKED_GOLD_REFERENCE_V2` (2026-12-28)
**Scope:** Strictly **per-floor** processing first (**do NOT combine floors/buildings yet**). **MAIN_INFRA remains ON HOLD / untouched.**

---

## 1. Locked `CHTM 4F` Gold Reference V3 Outputs & SHA256 Hashes

| Role | Path | SHA256 |
| :--- | :--- | :--- |
| Gold `.blend` | `E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\04_CHTM_STACKED_TRIAL\CHTM_4F_GOLD_FINAL\CHTM_4F_GOLD_REF.blend` | `d5309167ad024798e8fb9ba61a126bdb41d224f06f9d4771b6a8bd4426c9be3c` |
| Gold `.glb` | `E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\04_CHTM_STACKED_TRIAL\CHTM_4F_GOLD_FINAL\CHTM_4F_FINAL.glb` | `efa5037f84e62513a98aac9f5ac301563e3b68d6fe0c53208aaa059b103c63af` |
| Gold `.fbx` (Unity) | `E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\04_CHTM_STACKED_TRIAL\CHTM_4F_GOLD_FINAL\CHTM_4F_FINAL.fbx` | `81a0f7c3fea4990d93e5a69486042ffebb8a6eb21373c0f41995a599df0db53d` |
| Output A (`MAP_SYNC`) | `...\CHTM_FINAL_UNITY_READY\01_Mapping_and_Sync_A\Floor_4F\CHTM_4F_MAP_SYNC.glb` | `efa5037f84e62513a98aac9f5ac301563e3b68d6fe0c53208aaa059b103c63af` |
| Output B (`INDOOR_NAV`) | `...\CHTM_FINAL_UNITY_READY\02_Indoor_Navigation_B\Floor_4F\CHTM_4F_INDOOR_NAV.glb` | `efa5037f84e62513a98aac9f5ac301563e3b68d6fe0c53208aaa059b103c63af` |
| Manifest JSON | `...\CHTM_4F_GOLD_FINAL\REFERENCE_GOLD_CHTM_4F.json` | — |
| Build Scripts | `...\04_CHTM_STACKED_TRIAL\scripts\lock_gold_chtm4f_reference.py` → `finalize_chtm4f_GOLD_V3.py` | — |
| Live Three.js Inspector | `http://127.0.0.1:8765/viewer/chtm4f_inspector.html?v=17` | — |

---

## 2. Final Verified Metrics (`CHTM 4F` Gold V3 vs Untouched `B`)

| Metric | Untouched `B` | **Gold Reference V3 `CHTM 4F`** | Change |
| :--- | :---: | :---: | :---: |
| Material slots | `62` | **`13 / 62` (ALL 13 used, 0 empty)** | **`-79.0%`** |
| Vertices | — | **`2,608`** | `-54.6%` vs raw un-dissolved |
| Editable edges | `9,533` | **`4,192`** | **`-56.0%`** |
| Triangles | `17,081` | **`5,731`** | **`-66.4%`** |
| Render triangle edges | `24,726` | **`8,414`** | **`-66.0%`** |
| Edges shared by 3+ faces | `1,109` | **`301`** | **`-72.9%`** |
| Flat surface splits | `1,812` | **`902`** (`142` hole bridges + `760` mat borders) | **`-50.2%`** |
| Coplanar flat diagonals | `108` | **`124`** (true coplanar only; NOT real angled walls) | — |
| Cracks / Export open / Blender open | `0` | **`0` / `0` / `0`** | **HARD GATE** |
| Flicker (diff / same) / Coplanar Z-fight | — | **`0` / `0` / `0`** | **HARD GATE** |
| Wire edges / Loose verts / Reversed | — | **`0` / `0` / `0`** | **HARD GATE** |
| Zero-area slivers (`< 1e-6 m²`) | — | **`0`** | **HARD GATE** |
| Broken UVs (`zero_uv` / `collapsed` / `stretched`) | — | **`0` / `0` / `0`** | **HARD GATE** |
| BBox drift / Area delta | — | **`0.000 mm` / `-0.000659 m²`** | **HARD GATE** |

---

## 3. Mandatory 6-Rule Recipe for ALL Remaining 11 CHTM Floors (`1B, 2B, 3B, 4B, 5F, 6F, 7F, 8F, 9F, 9M, RF`)

1. **Preserve Compact `V3_NonDestruct_CleanPlanar` Mesh (DO NOT bypass!)**:
   - Bypassing `DECIMATE / DISSOLVE 0.5°` doubles vertices/edges/tris (`4,218 → 7,373` edit edges, `8,425 → 18,092` render edges).
   - If the modifier introduces any single open edge (like `CHTM 4F`'s `(-14.50, 1.4986, 4.7501) -> (-14.50, 1.0008, 4.7501)`), seal **that exact edge** by splitting the shared common face reusing the open edge — **never** revert to the raw base mesh and **never** run blind `remove_doubles` or `dissolve_verts`!
2. **True `FRONT`-Branch Canonical Material Deduplication**:
   - Resolve `MIX_RGB` `Backfacing` nodes explicitly (`Color1` = FRONT, `Color2` = BACK) and respect `Attribute`-driven `Tile finish` (`Color2` = `littletiles_ltcolored6_-1.png` bright white tile).
   - On `CHTM` floors, adapt old beige quartz flooring/stairs (`minecraft_quartz_block_top_-1.png`, `minecraft_quartz_block_side_-1.png`) to `littletiles_ltcolored6_-1.png`. Leave prismarine, dark concrete, glass, iron, and green trim untouched.
3. **Zero Z-Fight Skirts**:
   - Delete `0–3 mm` coplanar flooring wall skirts in a loop until `residual_zfight_skirts == 0` AND verify `count_coplanar_zfight == 0` across all 6 axes.
4. **Role Split & Watertight `open=0` Shell**:
   - `Output A` (`01_Mapping_and_Sync_A`): bare deck / minimap / interior cutaway / collider base.
   - `Output B` (`02_Indoor_Navigation_B`): walkable Unity mobile mesh — use the watertight `open=0` shell with unified flooring (never ship `347` exposed open edges).
5. **Exact UV & Texture Hygiene**:
   - Verify `zero_uv=0`, `collapsed=0`, `stretched (>3.5×)=0`.
   - Use `LinearFilter` + `LinearMipmapLinearFilter` + max anisotropy for `256×256` textures (keep `NearestFilter` ONLY for `16×16` pixel-art tiles).
   - In Three.js viewers, hide `GridHelper` below `Y = 0` (`position.y = -0.08; visible = cam.position.y >= 0.0`) so underside ceilings never show Z-fighting gridlines.
6. **Honest Metrics & Fresh Overlays**:
   - Count `Diagonals` **only** on coplanar 2-face edges (`len(link_faces)==2 and dot>=0.999 and is_diagonal`), NOT real angled walls/stairs.
   - Always regenerate `ov_A_*.glb` and `ov_GOLD_B_*.glb` + checklist JSON directly from the final exported mesh so zero stale lines appear.

## 4. Known CHTM Exceptions Still Queued (`UCBU-4` Action Items)
1. **`CHTM 5F`**: Panel `171` quartz return (`10.436 in`), reversed stair tri `2171` (`0.328 in²`), and **`4F ↔ 5F` `+0.250 m` vertical seam overlap**.
2. Process remaining 11 CHTM floors in order (`1B, 2B, 3B, 4B, 5F, 6F, 7F, 8F, 9F, 9M, RF`) keeping every floor **separate** (no building combine until owner approves).
3. **Never overwrite** originals in `V3 Game Assets`, `Z:\PC-4-STORAGE\UC MODELS\`, `03-Corllenium-UC-Game`, or `17-Corllenium-UC-Mobile-Game`.
