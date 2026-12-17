---
pattern_id: P-04
title: Modular Stairs, Handrails & Balusters Independent Closed-Cuboid Reconstruction
zone_type: modular_stairs_railings
strategy_id: isolated_closed_cuboid_component
error_tags: [needle_slivers, cracks_tjunc, open_edges, buried_cavity_trash]
material_tokens: [wood, rail, railing, baluster, picket, handrail, stair, step, riser, tread, stringer, iron, steel]
thickness_range_m: [0.015, 0.35]
normal_profile: thin_detail_or_stepped
target_component: Railings|Stairs
avoid_traps: [weld_balusters_into_flat_walls, delaunay_fan_across_stair_landing, leave_open_stair_riser]
---

## Diagnosis
Thin stair pickets/balusters (`1.5 cm`–`8 cm` cross-section), handrails, and stair risers trigger `40+` hairline spiderweb Delaunay slivers (`E05`) and T-junctions (`E07`) when merged directly into adjacent `10 m` landing walls (`media_1797475618777_fda33051.jpg`), or leave open undersides beneath risers (`open_edges`).

## Recipe Steps
1. **Isolate Detail Components Early:** Run `classify_detail_vs_structure_components` (protects any part with `thin <= 0.12 m`, `width <= 0.45 m`, or `span < 1.0 m`) and separate `Railings` and `Stairs` from structural walls/slabs.
2. **Close Every Modular Cuboid / Riser Flight:** Rebuild each railing post, rail bar, and stair tread/riser as an independent watertight 6-quad prism / stepped manifold shell, capping any open stair riser undersides cleanly.
3. **Component Object Tagging (`"o": obj_idx`):** Export as distinct semantic sub-objects (`<FLOOR_ID>__Railings__<MaterialSlug>`, `<FLOOR_ID>__Stairs__<MaterialSlug>`) so resting cleanly on a landing floor does NOT count as a wall/floor T-junction crack (`verify_zero_error.count_tjunctions(..., same_component_only=True)`).
4. **Zero Buried Post-Stubs:** Ensure any hidden overlapping faces trapped inside fused stair stringers are removed before export (`buried_cavity_trash == 0`).

## Grouping & Zero Texture-Bleed Rule
Group strictly under `<FLOOR_ID>__Railings__<MaterialSlug>` and `<FLOOR_ID>__Stairs__<MaterialSlug>` with isolated `MAT__...` datablocks so wood/iron stain changes only affect that stair/railing group.

## Verification Gates
- `needle_slivers == 0`, `cracks_tjunc == 0`, `open_edges == 0`, `buried_cavity_trash == 0`, `GroupingAudit.passed == True`.
