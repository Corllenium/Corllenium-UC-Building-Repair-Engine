---
pattern_id: P-03
title: Oblique Exterior Facade & Glass Openings Exact-Plane Preservation
zone_type: oblique_exterior_glass
strategy_id: exact_plane_preserve_affine_uv
error_tags: [missing_outer_facade, torn_outer_seams, material_changed, flipped_uv, open_edges]
material_tokens: [glass, window, transom, curtain, louver, truss, harrison, exterior, facade]
thickness_range_m: [0.004, 0.25]
normal_profile: oblique_or_perimeter
target_component: Glass_Openings|Wall_Exterior
avoid_traps: [voxel_manhattanize_oblique_wall, delete_thin_glass_island, overwrite_original_packed_uv]
---

## Diagnosis
Angled exterior facades (`oblique_ratio > 0.05`) and framed glass windows/transoms are destroyed whenever Manhattan voxelization snaps oblique planes to X/Y axes or thin-island cleaners discard `4 mm`–`20 mm` mullions and glass panes (`E08`, `E10`).

## Recipe Steps
1. **Protect Glass & Exterior Facade Tokens:** Match `PROTECTED_MAT_TOKENS` (`glass`, `window`, `transom`, `louver`, `truss`, `harrison`) and keep oblique planes un-snapped to world X/Y.
2. **Exact Half-Space Splitting & Planar Preservation:** For oblique exterior structures, split `manifold3d.Manifold` along exact source oblique planes (`split_by_plane`) with local centroid origin (`V3-L02`), or solidify thin glass/trim openings strictly inward (`clamp_prism_back_verts` with float32 check).
3. **Seam Locking & Drifted Sibling-Plane Chart Broadcast:** Include perimeter junction coordinates in `mandatory_u`/`mandatory_v` so angled curtain walls meet orthogonal slabs with `torn_outer_seams == 0`. Broadcast every source chart across all `manifold3d`-drifted sibling micro-planes (`find_matching_planes` with `_DRIFT_BIN = 4e-3`, `tol_dist = 2e-5`, `tol_norm = 1e-4`), filter only sub-`1e-11` tilt dust, and clamp thin louvers/ramps with 7-ray opposing near-corner probes (`V3-L11`, `V3-L12`).
4. **Original Texture & Affine UV Lock:** Keep 100% of original packed image hashes intact and map UVs through `fit_uv_affine_2d` / `eval_uv_affine_2d`.

## Grouping & Zero Texture-Bleed Rule
Assign windows/transoms to `<FLOOR_ID>__Glass_Openings__<MaterialSlug>` and exterior walls to `<FLOOR_ID>__Wall_Exterior__<MaterialSlug>` inside Collection `<FLOOR_ID>`.

## Verification Gates
- `enforce_exterior_preservation_rule`: `holes == 0`, `fragment_removed == 0`, `moved_other <= 0.01%`, `material_changed <= 0.01%`, `grown <= 0.01%`, `packed_images_intact == True`.
