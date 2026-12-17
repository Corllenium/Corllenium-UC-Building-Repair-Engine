# Engine V3 — 18-Error Master Playbook (`E01`–`E18`)

> Canonical reference for `05-Corllenium-UC-Building-Repair-Engine`. Combines all **12 Siege Dashboard UI Error Rows (`E01`–`E12`)** plus **6 Engine V3 Structural, Texture-Isolation & Hard-Gate Invariants (`E13`–`E18`)**.

## 1. The 12 Siege Dashboard Error Rows (`E01`–`E12`)

| Code | Dashboard Row | Metric Key (`stage4.json` / Guard26) | Root Cause | Canonical Fix Recipe | Target Gate |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`E01`** | Flicker (Diff Material) | `flicker_diff` | Coplanar faces with distinct materials (`plane_dist <= 2 mm`, `\|dot\| > 0.999`) Z-fighting | Separate `SOLID <-> AIR` planes cleanly; clamp backing wall/recess by `2–4 mm`; align coplanar subregions in 2D (`rectilinear_quad_mesher`) | `== 0` |
| **`E02`** | Flicker (Same Material) | `flicker_same` | Coplanar overlapping faces sharing a material (twin SketchUp planes) | Merge coplanar planar regions in 2D via `Shapely` `unary_union` before extrusion/cell rebuild | `== 0` |
| **`E03`** | Hidden Inside (Buried Cavity Trash) | `buried_cavity_trash` | Faces trapped inside floor slabs, hollow wall cavities, or column cores (`ext_vis == 0` AND `int_vis == 0`), which cause downstream mesh hallucinations and thin-skin explosions | **Pre-rebuild purge + Volumetric Rebuild:** strip `ext_vis == 0 & int_vis == 0` via Embree 128-dir + 4-height walkable probes BEFORE rebuild; extract true `SOLID <-> AIR` boundary via `solid_cell_rebuild.py`; purge interior pockets via `_drop_fully_buried_shells` | `== 0` |
| **`E04`** | Reversed Normals | `reversed_normals` | Backwards/inward winding on visible shells (`shells_reversed`) | Embree 128-direction solid orientation + `SOLID <-> AIR` outward boundary extraction | `== 0` |
| **`E05`** | Loose / Needle Slivers | `needle_slivers` | Ultra-high aspect ratio triangles (`aspect > 12`) from Delaunay fans on long walls or welded railings | Keep `Railings`/`Stairs`/`Glass_Openings` separate from flat walls; use Greedy Rectilinear 2D quad partition (`rectilinear_quad_mesher.py`) | `== 0` |
| **`E06`** | Open Edges | `open_edges` | Uncapped boundary loops, single-sided planes, torn seams | Volumetric `SOLID <-> AIR` cell reconstruction + closed modular cuboid components for `Stairs`/`Railings` + `P-05` cap ownership | `== 0` |
| **`E07`** | Cracks / T-Junctions | `cracks_tjunc` | Vertex sitting on another edge within `1 mm` without topological split within the same object | Conformal grid propagation (`conformal_rectilinear_split`) inside structural solids + separate detail objects (`"o": obj_idx`) for posts/railings | `== 0` |
| **`E08`** | Missing Outer Facade | `missing_outer_facade` | Deleted/shrunk exterior windows, walls, trims, or angled facades in Guard26 comparison | Never drop thin exterior shells; clamp inward using `clamp_prism_back_verts`; enforce `enforce_exterior_preservation_rule` | `holes == 0` |
| **`E09`** | Missing Interior Visible | `missing_interior_visible` | Walkable interior room walls/beams culled during cleanup | Protect every triangle visible to 4-height interior walkable probes (`int_vis > 0`) | `== 0` |
| **`E10`** | Torn Outer Seams | `torn_outer_seams` | Exterior perimeter gaps/tears (`edge_flicker_hole > 0`) between structural and facade seams | Mandatory seam coalescing (`mandatory_u`/`mandatory_v` in `rectilinear_quad_mesher.py`) + exact exterior perimeter preservation | `== 0` |
| **`E11`** | Gridlines (Flat-Surface Lines) | `coplanar_same_mat_edges` | Redundant diagonal/grid edges separating coplanar same-material triangles | Orthogonal Greedy Rectilinear quad partitioning & planar face merge where safe without introducing T-junctions or non-quads (`max_fv <= 4`) | `== 0` |
| **`E12`** | Internal Surface Lines / T-Seams | `internal_surface_lines_tseams` | Uncontrolled N-gons (`max_fv > 4`) and SketchUp `.skp` internal planar partition scratches | Strict convex quad/tri output (`max_fv <= 4`) + conformal rectangle tiling | `== 0` |

## 2. The 6 Engine V3 Binding Invariants (`E13`–`E18`)

| Code | Invariant | Metric / Rule | Binding Enforcement |
| :--- | :--- | :--- | :--- |
| **`E13`** | Non-Manifold Edges | `non_manifold == 0` | Every structural & modular component is closed 2-manifold (`link_faces == 2` per edge). Never use `dissolve_degenerate` on `manifold3d` output. |
| **`E14`** | Degenerate Zero-Area Triangles | `degenerate_triangles == 0` | Quantize & snap vertices via `snap_and_clamp_verts(..., grid_m=0.00025)` and reject any `float32`-collapsed prism in `clamp_prism_back_verts`. |
| **`E15`** | Bounding Box & Floor-Bottom Drift | `max_bbox_delta_m <= 0.005` | Always extrude/thicken strictly **inward** inside source `[bmin, bmax]`. Never grow floor slabs downward or exterior walls outward. |
| **`E16`** | Packed Images & Bidirectional Affine UV Lock | `packed_images_intact == True`, UV error `< 1e-5` | Preserve all packed original image bytes verbatim; compute 6-coefficient UV transform from raw source faces via `fit_uv_affine_2d` / `eval_uv_affine_2d`. |
| **`E17`** | Zero Texture-Bleed Floor & Color/Material Grouping | `GroupingAudit.passed == True` | Every floor exports to collection `<FLOOR_ID>` split by `<FLOOR_ID>__<Category>__<MaterialSlug>` with isolated `MAT__<FLOOR_ID>__<Category>__<MaterialSlug>` slots cloning original textures. Changing a texture on one section NEVER bleeds onto another section, and newly built patches inherit exact owner + material (`v3_rebuilt_patch=True`). |
| **`E18`** | Owner Exterior Facade & Hard Zero-Error Gate | `enforce_exterior_preservation_rule` + `enforce_solid_zero_error_hard_gate` | Simultaneously requires: `holes == 0`, `fragment_removed == 0`, `moved_other <= 0.01%`, `material_changed <= 0.01%`, `grown <= 0.01%`, `open_edges == 0`, `buried_cavity_trash == 0`. |

## 3. Confirmed NEVER-DO Anti-Patterns (Measured Evidence)

1. **Per-Triangle Thin-Skin Extrusion (`v3-adaptive-zero-4f-v3`, `3–8 mm`):** Exploded `CHTM_Floor_4F` to `75,972` faces, `29,989` buried cavity trash, `21,537` cracks/T-junctions, `14,315` needle slivers, `141` flicker, `2 px` exterior holes.
2. **Global Minimum Region Thickness (`v3-adaptive-zero-4f-v2`, `min(max_safe) -> 6 mm`):** Shrank 20 m structural walls to 6 mm backskins, producing `12,893` buried cavity trash (`11,395` new inward backskins), `4,185` slivers, `944` degenerate triangles, and `0.0332 m` floor bbox drift.
3. **Welding Thin Railings/Balusters Into Flat Walls (`media_1797475618777_fda33051.jpg`):** Forces Delaunay into 40+ razor-thin spiderweb sliver fans across flat walls. Separate via `classify_detail_vs_structure_components` and `floor_component_grouper.py`.
4. **Calling `bmesh.ops.dissolve_degenerate` After `manifold3d`:** Tears open manifold edges and introduces non-manifold junctions.
5. **Recursive `_clear_slivers()` Inside Stage C `split_tjunction_edges` (`CHTM_Floor_4B` `fa1ac9fc`):** Triggered `20 -> 345 -> 22,877` Steiner blowup and `>300 s` timeout.
6. **Sharing One Material Datablock Across Exterior Facade, Interior Walls & Columns:** Swapping a wall/column/floor texture in Blender or Three.js mutates unrelated sections; isolate every `(Floor, Category, MaterialSlug)` datablock while keeping `v3_source_material` & packed image identical.
