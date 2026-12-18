# Bounded geometric contact and pinch ownership fix

**Goal:** Complete the five staged floors without recursive contact growth or welding original pinch vertices.
**Architecture:** Discover contacts on the immutable input edge set. Retriangulate each affected triangle using shared edge chains, validate each local result, and invalidate a rejected edge on both incident faces. Resolve zero-cell ownership before removing cells without aliasing original IDs.
**Tech Stack:** Python 3.12, NumPy, SciPy, Shapely, Blender, Embree.
**Spec:** Owner request in this session: both regressions, six V3 modules, all five staged floors, strict preservation, local commit only.

## Global Constraints
- Original coordinates and distinct topological pinch ownership remain unchanged.
- No guard or threshold loosening, no visible surface deletion.
- Shared indexed edges have incidence two; no non-manifold output.
- No commit until all required verification finishes.

## Tasks
1. Add a closed louver/contact regression in test_conformal_split_v3.py; run it red with max_passes=1 and check linear face growth, normals, area and original coordinates.
2. Replace recursive edge discovery in conformal_split_v3.py with one input-edge scan; compute local trial triangles, reject shared edge chains locally, and assemble once. Run the regression and existing conformal tests.
3. Add a same-parameter distinct-original-vertex regression in test_zero_cell_ownership_v3.py; run red, fix ownership propagation in planar_surface_v3.py, and verify closed incidence without aliasing originals.
4. Run direct_solid_core_v3, direct_solid_core_cavities_v3, planar_cell_quality_v3, zero_cell_ownership_v3, conformal_split_v3 and unified_zero_error_v3 test modules using -q -p no:cacheprovider.
5. Run unified_zero_error_v3 CLI for ARCHI 5F, 4F, 6F, 7F and GYM 5F with their staged Embree caches into archi-fix-smoke-out. Record source hashes, commands, exit codes, face counts, duration, hard-rule metrics, all 12 dashboard rows, and view QA PNGs. Have an independent agent inspect validation evidence.
6. Update progress, HANDOFF and session record. Review scoped diff, then commit locally on feat/v3-codex-planar-fix; no push or merge.
