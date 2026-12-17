---
pattern_id: P-02
title: Flat Floor Slab & Plinth Clamped-Inward Orthogonal Quad Rebuild
zone_type: flat_slab
strategy_id: clamped_inward_rectilinear_slab
error_tags: [bbox_drift, gridlines, buried_cavity_trash, internal_surface_lines_tseams, reversed_normals]
material_tokens: [ceramic, tile, floor, slab, ceiling, concrete_floor, plinth, corridor]
thickness_range_m: [0.08, 0.60]
normal_profile: axis_aligned_horizontal
target_component: Floor_Slab
avoid_traps: [unclamped_floor_bottom_drift, recursive_clear_slivers_stage_c, leave_hidden_subslab_faces]
---

## Diagnosis
Large horizontal floor/ceiling slabs (`1 m`–`60 m` span) accumulate SketchUp diagonal gridlines (`E11`), N-gons (`E12`), trapped sub-slab duplicate faces inside the floor thickness (`E03`), and downward `-Z` drift (`E15`: measured `0.0332 m` when unclamped).

## Recipe Steps
1. **Remove All Hidden Sub-Slab Faces (`E03`):** Any horizontal or internal face enclosed inside the slab core (`ext_vis == 0 & int_vis == 0`) or negative-volume void shell (`_drop_fully_buried_shells`) is purged before final export so ceiling/floor thickness stays empty air-free solid volume with zero trapped triangles.
2. **Orthogonal Rectangle Merge:** Union coplanar slab surfaces by `(z_band, material)` and tile with `greedy_rectilinear_quad_partition` using `snap_m=0.0005` so gridlines disappear without N-gons (`max_fv <= 4`) or recursive Stage C Steiner blowups (`V3-L09`).
3. **Strict `[bmin, bmax]` Clamp:** Clamp slab thickness strictly inward inside source `[bmin, bmax]` (`clamp_prism_back_verts`), guaranteeing `max_bbox_delta_m <= 0.005 m`.
4. **UV Tangent Lock:** Reproject tile UVs cleanly via `fit_uv_affine_2d` / `eval_uv_affine_2d` so corridor/room ceramic grid stays aligned.

## Grouping & Zero Texture-Bleed Rule
Emit into `<FLOOR_ID>__Floor_Slab__<MaterialSlug>` with dedicated `MAT__<FLOOR_ID>__Floor_Slab__<MaterialSlug>` so floor tile edits never bleed onto plinths or ceilings of another material.

## Verification Gates
- `buried_cavity_trash == 0`, `coplanar_same_mat_edges == 0`, `max_fv <= 4`, `max_bbox_delta_m <= 0.005`, `reversed_normals == 0`.
