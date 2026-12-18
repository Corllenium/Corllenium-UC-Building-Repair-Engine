---
pattern_id: P-05
title: Missing-Mesh Synthesis, Open-Edge Capping & Zero Texture-Bleed Ownership
zone_type: missing_mesh_cap
strategy_id: boundary_cap_inherit_owner_uv
error_tags: [open_edges, torn_outer_seams, orphan_object, texture_bleed, missing_interior_visible, missing_outer_facade]
material_tokens: [all, default, cap, jamb, skirt, soffit, fallback]
thickness_range_m: [0.005, 0.80]
normal_profile: mixed_boundary_loop
target_component: inherit_from_boundary
avoid_traps: [spawn_orphan_cube_001, attach_cap_to_wrong_floor, share_raw_material_across_sections]
---

## Diagnosis
Whenever Engine V3 closes an open boundary loop, seals a doorway jamb (`U3-08`), closes a balcony underside skirt (`V3-06`), or rebuilds a missing visible strip (`E08`/`E09`), naive generators leave orphan Blender objects (`Cube.001`), cross-floor leaks, or shared SketchUp material slots where updating a texture later bleeds onto unrelated walls, floors, or columns.

## Recipe Steps
1. **Locate Exact Boundary Loop Owner (`floor_component_grouper.assign_rebuilt_patch_owner`):**
   - Step A (`shared_boundary_verts`): Match candidate vertices within `<= 2 mm` (`0.002 m`) of existing objects strictly within `collection_name == <FLOOR_ID>` and matching color/material.
   - Step B (`nearest_bbox_surface`): If no vertex within `2 mm`, match nearest compatible-normal surface within `<= 0.15 m` inside the same floor.
   - Step C (`fallback_floor_category`): Never spawn an orphan `Cube.001`; assign to `<FLOOR_ID>__Floor_Slab__<MaterialSlug>` (if `|nz| >= 0.85`) or `<FLOOR_ID>__Wall_Interior__<MaterialSlug>`.
2. **Inherit Original Texture & Affine UV:** Inherit the owner's `source_material`, clone or share ONLY its dedicated `MAT__<FLOOR_ID>__<Category>__<MaterialSlug>` datablock, and project UVs from neighbor source polygons via `fit_uv_affine_2d`.
3. **Stamp Traceability Metadata:** Record custom properties `v3_floor_id`, `v3_building`, `v3_semantic_role`, `v3_material_slug`, `v3_source_material`, `v3_scoped_material`, `v3_rebuilt_patch=True`, `v3_patch_reason`, and `v3_playbook_id="P-05"`.
4. **Purge Covered Interior Twins & Preserve Closed-Shell Incidence:** After capping, enforce two-pass `reserved_edges` + `global_edge_counts` during patch retriangulation (`V3-L13`), re-check Embree visibility (`buried_cavity_trash == 0`), and keep the centroid fallback normal-aligned (`dot > 0.7`, `uc-engine-v3-repair`).

## Verification Gates
- `open_edges == 0`, `non_manifold == 0`, `buried_cavity_trash == 0`, `GroupingAudit.passed == True` (`orphan_names == []`, `cross_floor_leaks == []`, `shared_material_bleeds == []`).
