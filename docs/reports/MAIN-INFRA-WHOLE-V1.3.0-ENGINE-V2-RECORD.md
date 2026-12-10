# MAIN_INFRA_WHOLE Engine V2 `v1.3.0` — Defect Resolution Record, Skills, Conditions & Tooling Stack

**Date:** 2026-12-10  
**Target Destination:** Blender 5.1.2 Texture Processing → **Mesh Baker 3.40.2 (Paid Only)** → Unity 6 URP (`03-Corllenium-UC-Game`)  
**Engine Branch / Commit (`05`):** `feat/solid-wall-groups-20261125` (`ed3c0853035d22576c42fcb5db9d45fc39327373`)  
**Dashboard Sync Commit (`02`):** `feat/creative-studios-20261201` (`f6cc30e238298f06803b1095aed874d5f758de77`, live at `https://corllenium.ai.dev-environment.site/`)  
**Agent Hub Commits (`01`):** Harness² `3a6bf2b747ed265321b7e12078b83f70d83865df` · Skills/Rust-MCP `dfe8ed3d8a6d75dd66f52c6e3e559aa627d26f7b`

---

## 1. End-to-End Pass 1 → Pass 5 Root Causes & Fixes (`engine/fixes/planar_architectural_clean.py`)

| Problem / Defect | Root Cause Verified on Raw & Intermediate Meshes | Code Fix Applied (`05`) | Measured Before → After |
| :--- | :--- | :--- | :--- |
| **Spiderweb diagonal triangulation on East Tower Wall (`x=49.2188`) & curved louver breaks** | Individual half-triangles of 2-triangle axis-aligned quads were deleted by `purge_raw_buried_and_cavity_faces`, leaving 45° diagonal notches in `+X` walls behind panels (`poly 461..468`) and letting 54 half-triangle panel back-faces leak through 2D boolean subtraction. | Added `EXP_OUTSIDE` 128-dir protection + `_protect_axis_quad_pairs(pos_c, fv, fn, fmat, drop)` before & after guard restore; refuses to drop half of any axis-aligned quad sharing a non-axis diagonal edge. | `east_tower_x49_diag_edges`: `2,695` (`v1.2.0`) / `65` (Pass 3) → **`0`** (Pass 5). |
| **Outer facade torn seams & missing `x=6.25` iron railing (`D03`/`D04`)** | GEOS `buffer(+0.0005, join_style=2).buffer(-0.0005, join_style=2)` silently collapsed a valid `0.597 m²` MultiPolygon component of `minecraft_iron_block_-15586018` at `x=6.25` down to `0.0 m²`. | Added `_safe_snap_close(geom, snap_buffer_m)`: keeps buffered close only when `closed_area >= 0.95 * comp.area`, falling back to `comp` unchanged. | `53 torn seams` → **`0`** on `x=6.25`; outer facade completeness `99.95%` → **`100.00%`** on `x=6.25`. |
| **Remaining single missing iron lattice face (`faceId=279903` at `x=7.625`, `27 torn seams`)** | `mitre_limit=2.0` beveled 45° iron lattice corners (`1/sin(22.5°) = 2.613 > 2.0`) from `26.375` to `26.37467`/`26.37477`, plus redundant independent `hf.simplify(...)` after `_slice_polygon_hole_free` opened a `0.2–0.3 mm` crack along cut seams. | Changed `_safe_snap_close` to `mitre_limit=5.0` and removed post-slice independent `hf.simplify(...)` in `rebuild_clean_planar_boolean` and `rebuild_clean_planar_mesh`. | `outer_facade_completeness`: `64,566 / 64,567` → **`64,567 / 64,567 (100.00%)`**; `outer_facade_zero_cracklines`: `27` → **`0 torn seams`**. |
| **Residual coplanar Z-fighting (`flicker_diff` / `flicker_same`)** | Single-pass `drop_only=True` (`dist_tol=0.03`) left overlapping same-plane polygons within `0.12 in` (e.g. tiny `0.062 m²` opposite-normal sliver `fi=45964` at `Y=-34.0`). | Replaced with 4-iteration convergence loop calling `remove_coplanar_overlaps(overlap_ratio=0.05, dist_tol=0.12, rebuild=True, allow_same_plane_back_to_back=False)`, `purge_piercing_needle_slivers`, reversed-face flip, and `flicker_pairs` victim resolver (`deg`/smaller area, mirrored to `CleanPolyMesh`). | `flicker_diff`: `82,490` (RAW) / `159` (Pass 2) → **`0`**; `flicker_same`: `150,582` (RAW) / `288` (Pass 2) / `3` (Pass 3) → **`0`**. |
| **Walkable floor cracks & reversed normals** | Narrow floor slits `0.0002 < area < 0.50 m²` abutting tile edges re-triggered boundary overlap checks; inverted windings missed on single pass. | `_heal_walkable_floor_cracks_dual` insets healed rings `-0.0002 m` (`join_style=2`, `earcut` + UV fit); mirror-flips `reversed` faces on both `tri_mesh` & `CleanPolyMesh`. | `zero_walkable_floor_cracks`: **`0`** (`61` healed); `zero_reversed_normals`: **`0`** (`107` flipped); `needle_slivers`: **`0`**. |
| **Faceted 16-sided circular arcade pillars & West soffit/roof gaps** | East arcade concrete pillars (`X=45.50`: `Y=-8.5, -18.0, -28.0, -36.5`) had ragged `0.4419..0.5154 m` 16-gon radii + mid-height ring seams; `Z=30` roof trough was open and West wing overhang stopped at `Z=4.75`. | `smooth_circular_pillars(..., segments=32)` emits clean 32-segment cylinders under `g SMOOTH_PILLARS` (`use_smooth=True` only on pillars, `False` on `ARCH_FLAT`); `build_roof_ledge_cover` (`+212` tris) & `extend_overhang_facade_to_base` (`+37` tris, `Z=4.75→2.00`) close structural volumes without walling tall windows (`X=7.50..7.75`). | **4/4** pillars smoothed (`r=0.505 m`, `segments=32`, `128` smooth polys); `has_sharp_attr=0`; `mesh.validate() -> invalid=False`. |
| **400k-tri Commit Memory Spike (`ArrayMemoryError`)** | `_compute_front_strict_visibility` held its full 400k-tri `EmbreeCaster` & `(400k,7,3)` sample arrays concurrently with `compute_whole_building_visibility`. | Reordered `compute_whole_building_visibility` FIRST (`del` + `gc.collect()` before building strict caster), plus added `_ChunkedEmbreeCaster(chunk_size=131072)`. | Zero memory errors; full rebuild completes cleanly in **`1019.1s`**. |

---

## 2. Final Verified Metrics (`MAIN_INFRA_WHOLE` v1.3.0 — 11/11 Gates PASS)

- **Pytest (`engine/tests/`):** `test_planar_architectural_clean.py`, `test_whole_building_cavity.py`, `test_building_repair.py`, `test_caster.py`, `test_guard.py` → **`103 passed in 4.82s`**.
- **Triangle & Polygon Reduction:**
  - `RAW CKPT-17` (`before.obj`): `400,694` tris (`24` orange blocks stripped → `400,670` tris)
  - Buried cavity purge: `-96,437` tris (`restored_by_guard: 0`, `304,233` remaining)
  - Final `CleanPolyMesh` (`MAIN_INFRA_WHOLE_Building.clean_poly.obj`): **`30,651` polys**
  - Final Triangulated (`MAIN_INFRA_WHOLE_Building.v2.obj`): **`88,170` tris (`-78.0%`)**
- **Engine V2 + Blender + Live `JevDecider` 11/11 Gate Summary:**
  1. `outer_facade_completeness`: **`pass`** — `100.00% (64,567 / 64,567)`
  2. `outer_facade_zero_cracklines`: **`pass`** — `0 torn seams (12,134 vs 13,428 ext open edges)`
  3. `interior_visible_retention`: **`pass`** — `99.86% (98,651 / 98,785)`
  4. `zero_piercing_needle_slivers`: **`pass`** — `0 needle slivers, 0 zero-area`
  5. `stair_and_floor_continuity`: **`pass`** — `100.00% (19,559 / 19,559)`
  6. `zero_flicker_convergence`: **`pass`** — `0 diff / 0 same`
  7. `zero_reversed_normals`: **`pass`** — `0 reversed`
  8. `original_texture_fidelity`: **`pass`** — `0.42% swapped (133 / 31,658 finish faces)`
  9. `blender_mesh_topology_valid`: **`pass`** — `invalid=False, verts=78,778, edges=121,195, polys=30,875, packed=25, smooth_polys=128, nonmanifold_edges=4,359, has_sharp_attr=0`
  10. `ai_visual_defect_inspector` (Live `jev-latest` + 6-view wireframe QA): **`pass`** — `7/7` floors PASS, `recommended_action = approve_for_blender_staging (conf=0.8)`, `6/6` close-up wireframe PNGs inspected clean (`01_east_tower_louvers.png` … `06_west_north_base_skirt.png`)
  11. `zero_walkable_floor_cracks`: **`pass`** — `0 narrow floor cracks` (`61` healed)
- **Harness² Edit-Mode Hard Probe (`measure_clean_poly_edit_mode_probes`):**
  - `axis_aligned_faces`: `26,741`, `east_tower_x49_diag_edges`: **`0`**

---

## 3. Conditions, Skills, Error-Fixing Rules & Plugins Stack (Pre-Unity Pipeline)

| Category | Exact Component / Package / Skill | Binding Condition / Role |
| :--- | :--- | :--- |
| **Geometry Repair Kernels** | `engine/fixes/planar_architectural_clean.py`, `PyEmbree` (`_ChunkedEmbreeCaster`), `Shapely`/`GEOS` (`_safe_snap_close`), `mapbox-earcut`, `trimesh`, `manifold3d` | Strict `EXP_OUTSIDE` 128-dir lock, quad-pair diagonal coherence, `mitre_limit=5.0`, pure 2D Shapely boolean union/difference without re-simplifying post-slice pieces. |
| **Recursive Optimization & Hard Probes** | **`google-research/harness2`** (`D:/SOFTWARE/HARNESS2`, `01/bin/harness2.ps1`), `measure_clean_poly_edit_mode_probes` | Propose–Probe–Compose optimization; blocks promotion whenever `east_tower_x49_diag_edges > 0` or any automated gate fails. |
| **AI Decision & Validation Gates** | `engine/validate/facade_integrity.py`, **TypeSafe `JevDecider` (`jev-latest`)** | Text- & count-only Jev state (`errors_before` vs `errors_after`, topology summary, resolved 6-view QA, no `"pending"` self-entry). |
| **Live & Headless Blender 5.1 + Addons** | **`EL4CTEO/rust-blender-mcp` (`v0.5.5`, `bmcp_bridge.dll`)**, `blender_fix_monitor_addon.py` (`:9877`), `uc_model_inspector_addon.py`, `forma-blender`/`agent_3d`, `higgsfield_blender` (`:9876` single-owner), `BlenderGIS`, `supratex` | Interactive 26-tool typed MCP bridge with 1-step undo/diff/rollback + headless `blender -b` `use_split_groups=True` packaging, `use_smooth=True` on `SMOOTH_PILLARS` only, `"sharp_edge"` strip, `pack_all()`, `mesh.validate()`, and `0.008 m` `WIREFRAME` modifier 6-view visual QA. |
| **Workspace & Agent Skills (`01`)** | **`icm-architect`** (`D:\SOFTWARE\BLENDER-SKILLS\icm-workspace\`), `blender`, `blender-core`, `blender-pbr-materials`, `blender-asset-qa`, `blender-mcp`, `architectural-mesh-fixing`, `uc-repair-rules`, `uc-floor-jev-audit`, `uc-validate-floor`, `harness2` | Enforces numbered ICM stages, never blind-recalc normals, never `use_dissolve_boundaries=True`, building-local metric UVs, zero visible deletions. |
| **Pre-Unity Atlas Baking (`03`)** | **Mesh Baker 3.40.2 (Paid Only)** | Bake Opaque submeshes with `Consider Mesh UVs = ON` + `Generate Lightmap UVs = ON` into 1 Opaque URP Atlas (`2048`/`4096`); keep Transparent (`Glass`) separate (`<= 2` draw calls per building/floor). Never install `Mesh Baker Free 3.40.1` alongside Paid. |
