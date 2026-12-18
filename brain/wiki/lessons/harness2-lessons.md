# Harness² Contrastive Lessons — UC Building Repair Engine V3

> Mandatory reading for `uc-geometry-fixer` and `uc-pbr-uv-specialist` before every edit. Never repeat a recorded failure mode.

## Lesson V3-L01 (2026-12-12): Never Run Blanket Micro-Island Deletion
- **Failure observed (`d9594320` `v1.4.10`):** Filtering out small-area mesh islands globally discarded legitimate steel trusses, louvers, stairs, and Item 8 ceiling bridges (`100k+` architectural detail elements).
- **Mandatory rule:** Every removal must be spatially bounded, material-checked against `PROTECTED_MAT_TOKENS` (`glass`, `window`, `truss`, `louver`, `steel`, `railing`, `iron`, `smooth_pillar`), and verified by before/after triangle-count parity.

## Lesson V3-L02 (2026-12-12): Local Centroid Origin Prevents 550m Lever-Arm Drift
- **Failure observed (`Gymnasium_1st_Floor` pilot run #1):** Projecting coplanar faces using `origin = n_axis * avg_d` from world `(0, 0, 0)` when the building sits at `(x≈100, y≈-535)` (`~550 m` from origin) turned `0.005 rad` normal rounding into `2.7 m` planar drift.
- **Mandatory rule:** Always set `origin = np.mean(all_group_pts, axis=0)` (local group centroid), quantize normals to `0.001`, and verify `max_dev <= 0.002 m` relative to the local centroid.

## Lesson V3-L03 (2026-12-12): Capture `material_index` BEFORE `me.materials.clear()`
- **Failure observed (`Gymnasium_1st_Floor` pilot run #1):** Calling `me.materials.clear()` inside Blender 5.1 immediately resets every polygon's `material_index` to `0`, silently wiping dark-green plinth and ceramic floor slot assignments if remapped afterward.
- **Mandatory rule:** Always snapshot `old_indices = [p.material_index for p in me.polygons]` before clearing material slots, then remap from `old_indices`.

## Lesson V3-L04 (2026-12-12): Slice Rotated Buildings Along Dominant Floor Tangent, Not World XY
- **Failure observed (`Gymnasium_1st_Floor` pilot run #2):** `Gymnasium_1st_Floor` is rotated `18°` from world XY; world-axis slicing introduced `212` residual non-manifold junctions along diagonal room walls.
- **Adopted fix (Phase B):** Estimate the dominant horizontal edge angle per floor/plane and slice along that local orthogonal basis `(u_rot, v_rot)` so walls and slabs stay cleanly quad-aligned.

## Lesson V3-L05 (2026-12-10): RAW-Origin Planar Boolean Merge (`H2-001`)
- **Rule:** Never run triangle-level clipping or pin-patching after planar boolean reconstruction; always gate on `mesh.validate() == False`, `has_sharp_attr == 0`, and before/after visual PNG inspection via `read_file`.

## Lesson V3-L06 (2026-12-17): Never Use 3–8 mm Per-Triangle Thin-Skin Extrusion
- **Failure observed (`v3-adaptive-zero-4f-v2` & `v3-adaptive-zero-4f-v3`):** Using per-triangle `3–8 mm` inward extrusion or `min(max_safe[reg])` (`6 mm`) ballooned `CHTM_Floor_4F` to `75,972` faces with `29,989` buried cavity trash (`11,395` new inward backskins in `v2`), `21,537` T-junctions, `14,315` needle slivers, `141` flicker pairs, and `2 px` exterior holes.
- **Mandatory rule:** Pre-purge hidden faces via Embree (`ext_vis == 0 & int_vis == 0`), reconstruct structural volumes via true volumetric `SOLID <-> AIR` cell rebuilding (`solid_cell_rebuild.py`), and keep thin details isolated as closed components.

## Lesson V3-L07 (2026-12-17): Never Boolean-Weld Railings/Balusters/Stairs Into Flat Walls
- **Failure observed (`media_1797475618777_fda33051.jpg`):** Welding `2 cm` balusters and stair steps into `10 m` flat walls forced `delaunay_2d_cdt` to radiate 40+ razor-thin sliver fans across walls.
- **Mandatory rule:** Separate detail parts (`Railings`, `Stairs`, `Glass_Openings`) via `classify_detail_vs_structure_components` and `floor_component_grouper.py`, mesh them as clean closed modular cuboids, and tag distinct `"o": obj_idx` IDs for component-scoped crack checks.

## Lesson V3-L08 (2026-12-17): Never Call `bmesh.ops.dissolve_degenerate` on `manifold3d` Output
- **Failure observed:** Running `bmesh.ops.dissolve_degenerate` after `manifold3d` extraction ripped closed manifold loops back into `open_edges` and created `non_manifold` junctions.
- **Mandatory rule:** Snap vertex coordinates to float32-safe grids (`0.00025 m`) *before* `manifold3d` / quad construction (`snap_and_clamp_verts`), and reject collapsed prisms via `clamp_prism_back_verts`.

## Lesson V3-L09 (2026-12-17): Never Recurse `_clear_slivers()` Inside Stage C `split_tjunction_edges`
- **Failure observed (`CHTM_Floor_4B` `fa1ac9fc`):** Recursive sliver clearing inside Stage C exploded T-junction splits (`20 -> 345 -> 22,877`) and exceeded the `300 s` timeout.
- **Mandatory rule:** Cap Steiner growth and solve orthogonal planar faces via `greedy_rectilinear_quad_partition` + `conformal_rectilinear_split` so quads meet at exact shared corners with zero slivers.

## Lesson V3-L10 (2026-12-17): Clamp Inward Inside `[bmin, bmax]` & Isolate Materials by Section + Color
- **Failure observed:** Unclamped floor extrusions caused `max_bbox_delta_m = 0.033239 m` drift (`v3-adaptive-zero-4f-v2`), and shared raw SketchUp material slots caused exterior/interior/column texture edits to bleed across unrelated parts.
- **Mandatory rule:** Clamp every solidified vertex strictly inside source `[bmin, bmax]`, purge buried internal faces (`buried_cavity_trash == 0`), and isolate every section's material datablock under `<FLOOR_ID>__<Category>__<MaterialSlug>` -> `MAT__<FLOOR_ID>__<Category>__<MaterialSlug>`.

## Lesson V3-L11 (2026-12-18): Broadcast Source Charts to All Manifold-Drifted Sibling Micro-Planes
- **Failure observed (`ARCHI_Floor_4F` / `ARCHI_Floor_6F` pre-fix):** `manifold3d` float drift (`1e-6 .. 5e-6 m`, normal drift `1.5e-6 .. 1e-5`) shatters an angled wall into multiple strict `1e-9` supporting planes. Calling `find_plane()` matched only one exact plane and left drifted sibling planes at `source_id = -1`, causing pale-grey centroid bleed over exterior dark-green trim (`4,586 px` / `0.1346%` `material_changed`).
- **Mandatory rule (`planar_surface_v3.py` & `direct_solid_core_v3.py`):** Keep `find_plane()` strict (`1e-9`) for shell partitioning, broadcast every source chart across all matching drifted sibling planes via `find_matching_planes()` (`_DRIFT_BIN = 4e-3`, `tol_dist = 2e-5`, `tol_norm = 1e-4`), filter pure floating-point projection dust (`sliver_tol = min(1e-11, shell.area * 1e-9)` when `regions` is non-empty), and use normal-aligned `clean_tree.query(..., k=12)` fallback (`dot > 0.7`) for `matched < 0`.

## Lesson V3-L12 (2026-12-18): Clamp Thin Bevels, Louvers & Slanted Ramp Toes With Opposing Near-Corner Rays
- **Failure observed (`ARCHI_Floor_4F` `grown=692px`, `ARCHI_Floor_6F` `moved_other=513px`):** Center + `0.85 * p_k` inward rays miss thin outer edges, letting `25–75 mm` prisms poke sideways through slanted louvers/bevels or letting a `z=0` bottom plate extrude upward through a `1.7 mm` slanted ramp toe (`x = 8.4375..8.451`).
- **Mandatory rule (`direct_solid_core_v3.py`):** Cast 7 inward rays per triangle (`cent`, 3× `0.85 * p_k`, 3× `0.96 * p_k`) and clamp `best_max` with both `corner_exit_ts` (`0.003 < t <= 0.012`, `dot < 0.5`) and `opposing_corner_ts` (`0.0011 < t <= 0.012`, `dot < -0.15` -> `max(0.002, min - 0.0005)`).

## Lesson V3-L13 (2026-12-18): Two-Pass `reserved_edges` & `global_edge_counts` Closed-Shell Guard
- **Failure observed (`ARCHI_Floor_5F` crash):** Seeding `reserved_edges` only with original `triangles` edges missed split diagonals created on later patches by `_split_original_triangles` / `_triangulate_cells`, allowing an earlier patch's `_minimal_chart_triangles` to create a colliding `deg=4` edge (`ValueError: Planar subdivision changed closed-shell edge incidence`).
- **Mandatory rule (`planar_surface_v3.py`):** Run Pass 1 across all patches first to populate `reserved_edges` + `global_edge_counts` with every patch's post-split edges before running Pass 2 `_minimal_chart_triangles`.

## Lesson V3-L14 (2026-12-18): Per-Vertex Acute-Corner & Bbox Half-Space Projection for Slanted Louvers & `z=0` Ramps
- **Failure observed (`ARCHI_Floor_6F` `moved_other=595px` & `ARCHI_Floor_7F` `moved_other=3447px`):** (1) Scalar bbox clamping collapsed `d_raw = 0` whenever a single ramp edge touched `z = bmin[2]`, flipping the entire ramp `+2.5 mm` outward (`10.3 mm` horizontal shift at `14°`). (2) Blind `-d_raw * n_i` extrusion on slanted louver undersides meeting vertical fascias at acute solid angles extruded back corners `12–14 mm` past the fascia (`y=-48` / `y=-7`).
- **Mandatory rule (`direct_solid_core_v3.py`):** Keep slanted front faces at exact `0.000 mm` position via per-vertex POCS projection of back vertices into `[bmin_l, bmax_l]` and every shared-vertex acute neighbor half-space (`n_i · n_j < -1e-4`), tighten fallback `d_flip` to `0.001 m`, and use recursive split fallback in `_chunked_union`.

## Lesson V3-L15 (2026-12-18): Guard `buried_shells_dropped` Against `VIEWS_26`, Add Edge-Third Depth Rays & Zero-Delta Bbox Clamp
- **Failure observed (`ARCHI_Floor_6F` `moved_other=685px`, `max_bbox_delta_m=0.0005`):** (1) Detached exterior louver islands shadowed by upper ledges scored `front+back == 0` under coarse 128-ray exposure and were dropped as `buried_shells_dropped`, leaving `-8.3 mm` sub-shell holes visible to `VIEWS_26`. (2) Right-triangle exterior wall hypotenuses missed interior room openings via 7 corner-only rays and extruded `1.70 m` through the ceiling/floor. (3) Pinched `z=0/5` corners fell into `d_flip` with `0.0005 m` bbox padding.
- **Mandatory rule (`direct_solid_core_v3.py`):** Mask `tb_n` and `tb_d` with `~_views26_hit_mask(...)` before dropping shells, extend depth probe rays from `7` to `13` (adding `0.98 * edge_third + 0.02 * cent`), retry bbox-clamp-only inward prisms when `acute_norms` pinches a vertex, keep `d_flip` strictly inside `[bmin_l, bmax_l]` (`max_bbox_delta_m == 0.0`), and never call `mani.decompose()` or drop `pm.volume() <= min_vol` fragments in `_extract_clean_positive_shells` when `buried_bboxes` is empty.
