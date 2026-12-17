---
pattern_id: P-01
title: Hollow Wall Full-Thickness Volumetric Rebuild & Conformal Rectilinear Quads
zone_type: hollow_wall
strategy_id: full_thickness_cluster_rectilinear_quad
error_tags: [open_edges, buried_cavity_trash, cracks_tjunc, needle_slivers, flicker_diff, flicker_same]
material_tokens: [concrete, wall, plaster, brick, plinth, green, white, wall_ext, wall_int]
thickness_range_m: [0.12, 0.80]
normal_profile: axis_aligned_vertical
target_component: Wall_Exterior|Wall_Interior
avoid_traps: [thin_skin_3_to_8mm_extrusion, weld_railing_into_wall, dissolve_degenerate_after_manifold3d]
---

## Diagnosis
Hollow double-skin SketchUp walls (`0.12 m`–`0.80 m` thick) contain open doorway/window reveals, coplanar Z-fighting twins, and trapped faces (`ext_vis == 0 & int_vis == 0`) inside the wall core. Shrinking walls to `6 mm`–`8 mm` thin skins creates tens of thousands of new buried backskins (`E03`) and needle slivers (`E05`).

## Recipe Steps
1. **Purge Buried Faces First (`E03`):** Strip raw triangles with `ext_vis == 0 & int_vis == 0` via Embree 128-dir + 4-height walkable probe visibility so internal cavity trash cannot hallucinate false walls.
2. **True Volumetric `SOLID <-> AIR` Boundary:** Classify solid wall regions along source `(xs, ys, zs)` planes (`solid_cell_rebuild.py`) and extract only the clean closed `SOLID <-> AIR` outer/inner skin with zero internal faces inside the wall core.
3. **Conformal Rectilinear Quad Partitioning:** Merge coplanar regions into 2D `Shapely` polygons with doorway cutouts and run `greedy_rectilinear_quad_partition` + `conformal_rectilinear_split` with `mandatory_u`/`mandatory_v` at seams.
4. **Inward Clamp & Affine UV Lock:** Snap vertices with `snap_and_clamp_verts(..., grid_m=0.00025)` inside `[bmin, bmax]` and transfer original source UVs via `fit_uv_affine_2d` / `eval_uv_affine_2d`.

## Grouping & Zero Texture-Bleed Rule
Separate exterior wall faces (`ext_vis > 0` or perimeter-touching) from interior wall faces (`int_only`) and split by color/material slug into `<FLOOR_ID>__Wall_Exterior__<MaterialSlug>` and `<FLOOR_ID>__Wall_Interior__<MaterialSlug>` with isolated `MAT__...` slots.

## Verification Gates
- `open_edges == 0`, `non_manifold == 0`, `buried_cavity_trash == 0`, `cracks_tjunc == 0`, `needle_slivers == 0`, `max_bbox_delta_m <= 0.005`, `enforce_exterior_preservation_rule == PASS`.
