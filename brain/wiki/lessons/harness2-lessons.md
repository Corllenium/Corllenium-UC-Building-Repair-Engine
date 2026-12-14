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
