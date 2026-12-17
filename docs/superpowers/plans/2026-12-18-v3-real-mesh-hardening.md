# V3 real-mesh hardening implementation plan

Goal: run the supplied GYM_Floor_4F through planar subdivision without losing visible geometry or UVs.

Spec: owner's real-mesh failure report and mandatory gates, 18 December 2026. Branch feat/v3-codex-planar-fix, baseline a339f8d9. Continue claimed job V3-PLANAR-CODEX-20261218 (holder Codex). Main queue updates are sandbox-blocked; retain its ownership and record progress locally.

- [x] Capture actual Boolean shell and reproduce the crash.
- [x] In test_direct_solid_core_v3.py add failing closed-shell tests for zero/near-zero-area faces and degenerate/singular source charts; assert edge incidence, coverage and labels.
- [x] Fix only demonstrated planar_surface_v3.py failures. Preserve surface geometry; no hull, voxel, portal triangulation, 3D veneer or threshold changes.
- [x] Test floor(distance / _EPS) neighbor lookup with both distance boundary cases and opposite winding.
- [x] Replay captured real input to check polygon validity, CDT and closed-shell incidence.
- [x] Run both owner-named pytest files to 100% pass.
- [x] Run unified_zero_error_v3 using original source/cache and sibling output gym4f-real-smoke-out (the supplied nested output is rejected by the existing protection guard).
- [x] Inspect saved stage4 JSON and every QA image. Record all 12 rows, guard26 totals, face/sliver/coplanar-edge counts and elapsed time. No successful repair claim without gates.
- [x] Update ledger, HANDOFF and session history; make the requested local source commit after test and artifact verification. Preserve the failed Stage4 verdict; no push/merge.

Prior checkpoint: required suite 28 passed / 1 failed; prior real CLI failed topology after 275.223s. Superseded by the owner-approved continuation below. See ../records/2026-12-18-v3-real-mesh-hardening.md.


## Owner-approved continuation: topological patch and edge ownership

18 December 2026: retain every unmatched positive-area region (area > 0), explicitly approved by owner. Preserve all original Manifold vertex IDs. Partition by shared indexed edges and supporting plane; retain uniform/uncharted patch triangles; clip divided patches with patch-local interiors and an original-edge split table. Propagate splits to every incident triangle before topological red/green refinement. No global coordinate welding or boundary projection roundtrips.

- [x] Reproduce pinch identity, coincident-edge refinement and unmatched finite-surface failures: 3 failed, 20 deselected in 1.65s (gym4f-topology-red.log).
- [x] Implement ownership and run focused regressions.
- [x] Replay captured real shell; verify indexed incidence two.
- [x] Run both required test files and actual sibling-output CLI.
- [x] Inspect saved artifacts and PNGs, report all required measurements, update records and commit source locally after required checks; keep floor acceptance rejected.


Final verification outcome: source tests pass (38); actual CLI completes all requested artifacts but exits1 because Stage4 rejects the floor. All12 rows and all Guard26 totals are in the final evidence record. Local source commit is separate from floor acceptance; owner publication remains prohibited.

Local source commit: 577ef7d4. The source/test checkpoint is complete; the floor remains rejected by Stage4.
