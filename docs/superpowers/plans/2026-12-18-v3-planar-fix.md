# V3 Planar Surface Repair Implementation Plan

> **For agentic workers:** Use executing-plans to implement each task inline, with a failing regression before each implementation change.

**Goal:** Replace 3D material veneers with conformal subdivision of existing supporting planes, preserving geometry and affine texture charts.

**Architecture:** Union valid closed source components directly in float64. Rebuild shell planes using intersections with source material/UV regions and constrained Delaunay triangulation. Share edge splits globally, refine long slivers conformally, and merge only convex triangles with matching affine UV maps.

**Tech Stack:** Python, NumPy, Shapely 2.1, manifold3d, Blender 5.1.

**Spec:** Owner mission in this session, 2026-12-18; AGENTS.md sections 3–6 remain binding.

## Global Constraints

- No hull closure, portal ear clipping, voxel remeshing, or 3D veneer subtraction/re-union.
- Preserve original supporting planes, silhouettes, material seams, creases and affine UVs. Resolve overlapping charts by descending area and deterministic chart key; callers can request strict rejection.
- Do not change guard thresholds, live exports, owner models, servers or databases.
- Test with the main checkout interpreter; keep temporary artifacts on D:.
- Commit locally on feat/v3-codex-planar-fix only. Do not merge or push; the desktop orchestrator owns integration.

### Task 1: Closed components and planar transfer

**Files:** direct_solid_core_v3.py, new planar_surface_v3.py, test_direct_solid_core_v3.py.

- [x] Run the two existing regressions: buried counts reproduce at 15 and 2.
- [x] Extend the closed-box regression with edge incidence, T-junction, face quality and affine UV assertions.
- [x] Accept multi-material closed components using Mesh64, without extruding their surfaces.
- [x] Replace veneer CSG with per-plane source-region intersections and constrained triangulation, carrying source chart indices explicitly.
- [x] Run focused regressions; record output and commit named files.

### Task 2: Material seams, arcs and thin details

**Files:** planar_surface_v3.py, test_direct_solid_core_v3.py.

- [x] Add a court slab with an inner rectangle and polygonal curved marking; assert source-region coverage, UVs, topology and quality.
- [x] Insert all shared boundary vertices before triangulation; refine long slivers by shared-edge subdivision.
- [x] Add stepped bleachers and thin posts; assert exact original exterior coverage and no new tents/shards.
- [x] Run focused tests and commit the verified result.

### Task 3: Blender finishing and delivery

**Files:** unified_zero_error_v3.py, test_unified_zero_error_v3.py, session records.

- [x] Test UV-discontinuous and non-affine adjacent triangles before changing Blender merging.
- [x] Permit convex quad merging only when the entire affine UV map agrees; preserve all boundary positions.
- [x] Run the complete tools/v3_engine/tests suite and inspect saved synthetic render/mesh artifacts.
- [x] Record exact results, preservation-gate status and any unverified real-model claims.
- [x] Commit named files locally and report SHA, exact test counts, and baseline failures.

## Acceptance limitation

- [ ] Whole tools/v3_engine/tests suite passes 100%: blocked by two pre-existing Stage 2 pilot failures, reproduced from eedaac17. Final result: 164 passed, 2 failed. See ../records/2026-12-18-v3-planar-fix-review.md.
- [ ] Real GYM_Floor_4F desktop validation and orchestrator integration (owner-assigned follow-up).
