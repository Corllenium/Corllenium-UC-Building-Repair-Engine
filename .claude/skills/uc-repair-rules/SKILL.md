---
name: uc-repair-rules
description: Use before writing or reviewing ANY change to the UC MODEL FIXER engine (engine/fixes, engine/guard, engine/campus, engine/validate, engine/detectors) — the pre-flight checklist against the binding rules, the blocked operations and the owner's strict "nothing visible deleted" rule.
---

# UC repair rules — pre-flight checklist

The rules are in `AGENTS.md`:
- §3 binding rules;
- §4 blocked operations and the two owner exceptions;
- §5 owner decisions;
- §6 the owner's validation rule.

This checklist makes you apply them before the first line of code, and again before you hand in.

## Before you start

1. **Blocked operations (§4).** Could this change come near one? Tolerance weld, interior-face
   selection, generic hole fill, Make Manifold, Decimate or remesh, dissolve above 5°, opposite pairs
   treated as duplicates, a whole-campus job.
   - If yes, stop and ask the controller (Claude) or the owner.
2. **Guards.** Does it change what a guard tolerates (`engine/guard/**`, `FixProfile` thresholds, an
   invariant)?
   - Then the change must be named and MEASURED, test-first, and stated in the report.
   - Never argue a guard looser.
3. **Vertices.** Does it invent or move a vertex?
   - Only `engine/fixes/solidify.py` may invent vertices.
   - The E5 cut may add points only on the winning face's border.
   - The E8 flat fill uses existing points only.
4. **The owner's visible rule (§5, §6).** Could anything visible be deleted or covered, from outside or
   from eye height inside a floor?
   - Then it is not allowed: list it with a picture instead.
5. **Inputs.**
   - Only frozen snapshots under `data/`.
   - Never the live export folder, except through `engine/io/snapshot.py`.
   - Never the CHECKPOINT-17 master.
   - The backup only as a verified copy.
6. **Tests.** Which test fails today and passes after your change? Write it first and see it fail.

## Before you hand in

- The full suite of the area you touched is green (paste the counts).
- If the change affects geometry, run the Validator on a golden unit (CHTM 5th floor and the sidewalks)
  and paste its verdict.
- Your report lists every rule from §3-6 that the change touches, and the measurement for each.

## Whole-Building Clean Planar Boolean v1.4.1 Laws (`engine/fixes/planar_architectural_clean.py`)

- **`EXP_OUTSIDE` + `_protect_axis_quad_pairs`**: Never purge `128`-dir `EXP_OUTSIDE` faces or drop one half-triangle of an axis-aligned 2-triangle quad sharing a diagonal edge (`east_tower_x49_diag_edges == 0`).
- **Mitre-Safe Snap Close (`_safe_snap_close`, `mitre_limit=5.0`)**: Only accept `buffer(+eps).buffer(-eps)` when `closed_area >= 0.95 * orig_area`, and never run `.simplify()` independently per piece after `_slice_polygon_hole_free` (`99.99–100.00%` outer facade, `0` torn seams).
- **Memory-Bounded Embree (`_ChunkedEmbreeCaster`, `chunk_size=131072`)**: Run `compute_whole_building_visibility` before allocating strict-visibility casters/sample arrays on `400k+`-tri intact buildings.
- **Smooth 32-Seg Circular Pillars & 4-Pass `flicker_pairs` Convergence**: Keep `use_smooth=True` strictly on `g SMOOTH_PILLARS`, inset healed floor-crack rings `-0.0002 m`, and converge `remove_coplanar_overlaps(rebuild=True, dist_tol=0.12, allow_same_plane_back_to_back=False)` + `flicker_pairs` victim resolver (`0` diff / `0` same, `0` reversed, `0` slivers, `0` floor cracks).
- **`1 mm` Weld + Exterior-Guarded Micro-Fragment Purge (`purge_loose_micro_fragments`)**: Always pass `weld_tol_m=0.001, protect_exterior=True` and invoke BEFORE `finalize_planar_parity_and_heal` so real `EXP_OUTSIDE` louver trim caps are never deleted and face winding is re-verified (`0` torn seams, `0` reversed normals).
- **Harness² Edit-Mode Gate + Mesh Baker 3.40.2 (Paid)**: Enforce `measure_clean_poly_edit_mode_probes`, `invalid=False`, `has_sharp_attr=0`, wireframe + PBR QA renders, live `JevDecider`, and Opaque Atlas + Transparent Glass bucketing (`<= 2` draw calls).
- **Post-Blender `zeux/meshoptimizer` (`gltfpack v1.3`) Boundary**: Use `D:/PROJECTS/01-Corllenium-Agent-Hub/bin/gltfpack.ps1` (`D:\SOFTWARE\MESHOPTIMIZER\gltfpack.exe`) **strictly post-Blender on exported `.glb` deliverables** (`web-compat`, `web-meshopt`, `unity-lod`); NEVER run pre-Blender on raw `.obj` or master `.blend` quads.
