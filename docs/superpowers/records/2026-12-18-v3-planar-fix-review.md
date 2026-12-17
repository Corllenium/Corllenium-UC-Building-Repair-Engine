# V3 planar repair: Tasks 2–3 and desktop hardening

Date: 2026-12-18
Branch: feat/v3-codex-planar-fix
Base: eedaac1700c5438fee0e8312b48438ad19df5642
Job: V3-PLANAR-CODEX-20261218 (Codex; owner-assigned worktree)

## Delivery status

The scoped implementation is ready for desktop review. The requested whole-suite 100% pass is NOT achieved: **164 passed, 2 failed**. Both failing Stage 2 pilot tests also fail in an extracted, untouched base-commit snapshot. No tests were skipped, marked xfail, or weakened to hide those failures. No guard thresholds changed. No merge or push.

## Changes

- Preserved the supplied uncommitted Task 1 implementation, including removal of the 3D veneer path. Removed the remaining single-material restriction so a closed multi-material component takes the Mesh64 path directly (one solid rather than twelve triangle extrusions in the box regression).
- Supporting-plane keys now include outward sign. Canonical normal ties are stable. Neighbor-bin lookup verifies normal and point-to-plane distance using the existing 1e-9 tolerance; a 1e-13 Boolean-coordinate shift at a rounding boundary no longer loses source-chart labels. Vertex pooling remains at 1e-9; no weld tolerance was increased.
- Overlapping chart regions are processed by descending source-chart area with a deterministic chart-key tie break, then subtract covered regions. overlap_policy="error" retains explicit strict rejection. overlap_area_resolved records the measured overlap.
- Shared-edge red/green refinement templates replace order-dependent sequential splitting. Pass-cap exhaustion returns the conformal triangulation rather than raising; long_slivers_remaining exposes unfinished quality work. Court and bleacher regressions finish with zero long slivers.
- Blender quad merging now requires two same-material triangles, coplanarity, strict convexity and full affine UV agreement across both triangles. Integer UV translations are no longer accepted. Boundary simplification was removed; existing boundary coordinates and retained UV values stay unchanged. Blender's float32 UV comparison uses 1e-6 absolute tolerance.
- Added/finished court rectangle and polygonal circular marking, stepped bleachers and 2 cm posts, outward-winding, overlap-order/strict-mode, pass-cap, float64 Boolean, plane-rounding and edge-only-contact coverage. Actual Blender tests exercise affine, discontinuous, integer-shifted, non-affine, different-material, creased and concave pairs.

## Test evidence

Working directory: D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/.worktrees/v3-codex-sol
Executable: D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/.venv/Scripts/python.exe

Final command: -m pytest tools/v3_engine/tests/ -q
Environment: PYTHONPATH=worktree root; PYTHONDONTWRITEBYTECODE=1; TEMP and TMP under D:/SOFTWARE/AI TOOLS SETUP/python-runtime/v3-planar-review; PYTEST_ADDOPTS='-p no:cacheprovider --basetemp="D:/SOFTWARE/AI TOOLS SETUP/python-runtime/v3-planar-review/final-pytest"'.

Actual final output (exit 1):

    FAILED tools/v3_engine/tests/test_blender_solid_gen.py::test_pilot_chtm_floor_4b_stage2_zero_error_blend
    FAILED tools/v3_engine/tests/test_blender_solid_gen.py::test_pilot_archi_floor_2f_stage2_zero_error_blend
    2 failed, 164 passed in 261.45s (0:04:21)

All 20 tests in the two scoped modules passed (12 direct-core, 8 unified including the Blender integration).
Final Stage 2 failures: CHTM open_edges=2, non_manifold=5, needle_slivers=960; ARCHI needle_slivers=115, coplanar_overlap_pairs=1, overlap_area=0.0127 m2. These generator outputs vary across runs.

Untouched-base reproduction: git archive of eedaac17 for engine/ and tools/v3_engine/, extracted only under the D: runtime folder; PYTHONPATH and cwd point to that snapshot. Command: -m pytest tools/v3_engine/tests/test_blender_solid_gen.py -k 'pilot_chtm or pilot_archi' -q -p no:cacheprovider --basetemp 'D:/SOFTWARE/AI TOOLS SETUP/python-runtime/v3-planar-review/baseline-confirm'.

Actual base output (exit 1): same two failed test names; CHTM 947 slivers, ARCHI 118 slivers; 2 failed, 1 passed, 6 deselected in 45.96s. The selected third test passed. These failures are outside the requested planar/unified source files; the owner was asked whether to expand scope.

Red/green evidence: initial handoff had 2 failed, 3 passed (court pass cap and oblique UV mismatch). Outward-winding regression failed with normal dot product -1 before sign separation. Closed multi-material regression failed with 12 solids instead of 1. Overlap regression failed with the original ValueError before deterministic subtraction. Blender regressions failed for integer-offset UVs, non-affine UVs and a crease before the merge gate change. Plane-boundary regression failed with four unmatched chart labels before neighbor lookup. All now pass in the final suite.

## Saved synthetic evidence

Root: D:/SOFTWARE/AI TOOLS SETUP/python-runtime/v3-planar-review/

- final-suite.txt and baseline-confirm.txt: complete runner output (PowerShell UTF-16).
- evidence/court.before.json, court.after.json, court.report.json, court.png, court.review.blend.
- evidence/bleachers.before.json, bleachers.after.json, bleachers.report.json, bleachers.png, bleachers.review.blend.
- final-pytest/test_unified_zero_error_synthe0/out/UNIT_FLOOR_4F.unified.stage4.json and UNIT_FLOOR_4F.unified_v3.blend.

Both synthetic parity runs call enforce_exterior_preservation_rule on measured guard26 totals. Court: 5,847,036 model pixels; bleachers: 6,199,136. Both report holes=0, fragment_removed=0, material_changed=0, moved_other=0, grown=0. Court: 14,590 triangles, 100% source-chart assignments, 0 buried faces, 0 long slivers. Bleachers: 272 triangles, 100% source-chart assignments, 0 buried faces, 0 long slivers. Tests also check closed edge incidence, T-junctions, full per-face surface coverage and affine UV samples. The coverage oracle uses a 1e-10 overlay grid to avoid GEOS roundoff artifacts; model coordinates are not snapped by that oracle.

The unified integration's saved Stage 4 report passes its preservation and solid gates: 6,401,839 model pixels and all five preservation changes zero; max_bbox_delta_m=0.0, area_ratio=1.0, packed textures intact. The individual Blender merge tests retain all vertex coordinates exactly and evaluate the resulting affine UV map.

All 12 Dashboard rows (null means unmeasured; it does not mean zero):

| Row | Court before Blender finishing | Bleachers before Blender finishing | Unified integration |
| --- | ---: | ---: | ---: |
| flicker_diff | null | null | 0 |
| flicker_same | null | null | 0 |
| hidden_inside | 0 | 0 | 0 |
| reversed | null | null | 0 |
| loose_slivers | 0 | 0 | 0 |
| open_edges | 0 | 0 | 0 |
| cracks_tjunc | 0 | 0 | 0 |
| missing_outer_facade | 0 | 0 | 0 |
| missing_interior_visible | 0 | 0 | 0 |
| torn_outer_seams | 4 | 0 | 3 |
| gridlines_flat_surface | null | null | 0 |
| internal_surface_lines_tseams | 0 | 0 | 0 |

Unified gridlines_flat_surface_total is 967. Its filtered gridline metric is zero; this is not a claim that all mesh edges disappeared. Nonzero torn_outer_seams rows remain reported even though the existing preservation and solid gates pass. No threshold was relaxed.

Visual readback: viewed both saved Blender renders in this session. Original court rectangle, polygonal circular white marking and slab outline remain; all three bleacher steps and three thin posts remain. The pre-finishing court triangulation is dense. The review .blend files contain explicit wire curves for visualization; they are not publishable repaired owner models.

Limitations: no real GYM_Floor_4F run or independent real-floor Validator acceptance. The solid court fixture has no interior room; the generic interior-probe checker rejects it, so its evidence uses the direct 26-view parity checker plus analytic whole-surface tests. This delivery does not certify every Dashboard row as zero or satisfy the full-suite green requirement. Desktop review and any expansion into the separate Stage 2 generator remain outstanding.
