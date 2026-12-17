# GYM_Floor_4F real-mesh hardening

Status: owner-approved continuation in progress; real acceptance and local commit pending. Branch feat/v3-codex-planar-fix, starting commit a339f8d9. Continue claimed job V3-PLANAR-CODEX-20261218, holder Codex. Main queue lock is outside sandbox write access, so its awaiting-review state is unchanged.

## Inputs and execution

Source: D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-real-smoke/Gymnasium 4th floor.obj. SHA256: 3242738c6fef131f6e488bee780af980e9f7d90cee154d5d0d220a3d37e22c45.

Cache: D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-real-smoke/GYM_Floor_4F.embree_clean.json. SHA256: 675d9522d505d2c312ed41f7dd76156b80f1c53fbb64e7f248272153fafeb4de.

The supplied nested output path is rejected by check_protected_output_path before processing. The unchanged guard permits the sibling D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-real-smoke-out. The original source, cache, MTL and textures remain untouched. All diagnostics, captures and logs are under the supplied python-runtime directory.

Interpreter: D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/.venv/Scripts/python.exe. Working directory and PYTHONPATH: this worktree. TEMP/TMP/TMPDIR: D:/SOFTWARE/AI TOOLS SETUP/python-runtime/tmp; PYTHONPYCACHEPREFIX: D:/SOFTWARE/AI TOOLS SETUP/python-runtime/pycache.

CLI arguments: -m tools.v3_engine.solid_rebuilder.unified_zero_error_v3 --source-obj "D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-real-smoke/Gymnasium 4th floor.obj" --out-dir "D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-real-smoke-out" --floor-id GYM_Floor_4F --embree-cache "D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-real-smoke/GYM_Floor_4F.embree_clean.json".

## Measured failures and changes

Baseline real run reproduces Degenerate supporting plane after 117.321 seconds. Captured shell: 75,020 vertices, 151,520 triangles; 227,280 edges all with incidence two. Of 294 faces below the unchanged 1e-14 cross-product cutoff, exact arithmetic confirms 291 finite faces and 3 collinear faces. The source triangulation passed to subdivision has 49,040 triangles and no below-cutoff faces.

Implemented in planar_surface_v3.py: exact predicate fallback for small finite triangles; exclusion of exactly collinear zero-area polygon inputs; local UV solve; distance floor bins with adjacent-bin search; geometric validation and collision-safe storage of rounded plane keys; polygon-only handling of mixed-dimensional intersections; prevention of duplicate corner insertion; retention of original planar coordinates through noding; exclusion of triangles reduced to repeated output vertex IDs. All changes remain uncommitted.

The first polygon failure was a valid GeometryCollection containing line contacts, rejected by GEOS when intersecting an empty polygon. A later valid polygon became invalid during noding: repeated corners created retraced edges. Another valid polygon became self-intersecting after its 2D-to-3D-to-2D round trip. Captured original polygons triangulate successfully; their coordinates are in failure diagnostics. No make-valid, hole fill, convex hull, voxel remesh, portal ear clipping, or 3D veneer was added.

The current real replay reaches triangulation but still fails closed-shell topology. Before refinement: 98,754 triangles; edge incidence histogram 2:144731, 4:1297, 1:746, 3:234, 7:2, 6:19, 5:4, 8:2. The input has 531 coordinate-duplicate vertex groups with distinct indices, none crossing connected components. Global coordinate pooling cannot by itself retain those topological distinctions. These are diagnostic counts, not Stage 4 acceptance metrics.

## Required measurements

Stage 4 has not been reached. All twelve Dashboard rows are NOT MEASURED: flicker_diff, flicker_same, hidden_inside, reversed, loose_slivers, open_edges, cracks_tjunc, missing_outer_facade, missing_interior_visible, torn_outer_seams, gridlines_flat_surface, internal_surface_lines_tseams.

Guard26 totals (model_px, holes, fragment_removed, moved_other, grown, material_changed): NOT MEASURED. Final face_count, needle_slivers, coplanar_same_mat_edges, reversed_normals and concave_faces: NOT MEASURED. No saved candidate, Stage 4 JSON or QA PNG can be accepted or visually inspected. The preservation gate remains unchanged and is not claimed to have passed.

## Prior approval hold (resolved by owner on 18 December)

Automatic approval review rejected replacing the unmatched-region discard condition area > 1e-14 with area > 0, describing it as a prohibited threshold change. The intended change would retain finite surfaces rather than discard them. The mutation was not applied; an owner approval question is pending. The new finite-micro-shell-without-chart regression demonstrates that the unchanged cutoff discards the entire shell and reaches an empty spatial index. No alternative was used to bypass this rejection.

## Evidence

Logs and artifacts: D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-real-smoke/. Baseline: baseline-shell.log and shell-input.pkl. Focused red/green runs: regressions-red.log, singular-red.log, micro-red.log, exact-regressions.log, contacts-red.log, plane-collision-red.log, collision-green.log, noding-red.log, noding-green-3.log, unmapped-micro-red.log. A checkpoint of both required files passed 26 tests in 113.76s (scoped-suite.log). Current full-suite and current CLI terminal results will be appended below.

## Current test result and topology proof

The current required-file command (with -p no:cacheprovider to keep test artifacts out of the repository) exited 1: **1 failed, 28 passed in 119.99s**. The sole failing test is test_finite_micro_shell_without_chart_is_not_discarded; its production change remains held pending approval. Full output is required-suite-current.log.

Captured-shell replay with current code exited 1 after 190.386s: Planar subdivision changed closed-shell edge incidence. A diagnostic that changes only vertex identity, merging exact coordinate duplicates in the untouched Manifold shell, changes incidence from {2:227280} to {2:225942, 4:647, 6:12, 8:2}. This isolates a topology limitation of global coordinate pooling independently of polygon clipping and sliver refinement. Preserving shell vertex/edge ownership through planar subdivision is required; generic manifoldization or threshold widening is not an acceptable remedy. See coordinate-welding-diagnostic.json and real-topology-diagnostic.json.

## Final CLI receipt

The full current CLI invocation above exited **1 after 275.223 seconds** with ValueError: Planar subdivision changed closed-shell edge incidence (planar_surface_v3.py:288). Log: D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-real-smoke/real-current-cli.log. The engine never reached Stage 4, so no engine total_s summary exists; 275.223 seconds is measured process wall time. The sibling output directory is empty: no .blend, .glb, .unified.stage4.json or qa_pngs artifacts. There are no QA images to inspect; no visual preservation claim is made.

Final OBJ, MTL and cached-clean JSON hashes match the recorded inputs. git diff --check passes. No commit was made because both mandatory gates fail. No push or merge. Work is retained as scoped uncommitted source/tests and records.

## Owner-approved topological continuation

Owner explicitly approved retaining every positive-area unmatched region and required original Manifold vertex/edge ownership. No original vertex IDs are globally welded. Edge-connected coplanar patches retain their original indexed boundary loops. Uniform patches retain original triangles. Divided patches clip source charts against original triangle cells with exact rational half-plane predicates; all indexed cell edges share split tables, and interior vertices remain local to a cell within its patch. Exact-zero original cells register their existing middle vertex and propagate subsequent splits through parent/child edge ownership. New zero-length edges contract only with a simplicial link check and disjoint closed-star batches; original-original vertex pairs are never contracted.

Independent source review reproduced oblique seam failures, finite unmatched strips hidden by buffered coverage, collinear final ears and a collapsed-tetrahedron duplicate-face failure. All have added regressions. Buffered coverage was removed; chart footprints align only for identical source/shell topology with a common displacement inside the existing plane tolerance. Exact area, rather than cancellation-prone floating cross products, distinguishes tiny finite faces from true collinearity.

Checkpoints: topology red 3 failed/20 deselected; mandatory suite 1: 31 passed in 112.64s; mandatory suite 2: 38 passed in 130.93s. Polygon-based reconstruction and its three internal-only tests were superseded by exact cell clipping; end-to-end precision tests remain. Ear regression red/green; link regression red/green; split hierarchy regression red/green (four focused checks passed in 1.53s).

Captured real shell before hierarchy propagation: 266,272 triangles; incidence {2:399403, 1:10}. All ten one-face edges localize to the original zero-area cells. Measured 3,260 new zero-length edges motivated batched contractions. These are intermediate diagnostics, not final Stage 4 metrics. Current captured replay 8, mandatory suite 3 and actual required CLI are running. Logs and exact command receipts are under D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-topology/.

## Final source-test and captured-shell gates

Mandatory exact two-file command exited 0: 38 passed in 138.54s (139.332s measured process wall time). Receipt: required-suite-3.json. Captured real-shell replay exited 0 in 686.1307946s: 473280 triangles, all 709920 edges incident to two faces, long_slivers_remaining=0. Saved result.pkl contains the final arrays and statistics. Before-refinement artifact readback independently confirmed all original 75020 vertices bit-identical and incidence {2:391644}. verified-code-sha256.json records tested source/test bytes. Actual full CLI and Stage 4 remain pending.

## Final required real CLI: candidate rejected

The exact required invocation completed and produced GYM_Floor_4F.unified_v3.blend (12,370,469 bytes), GYM_Floor_4F.unified_v3.glb (24,118,920 bytes), GYM_Floor_4F.unified.stage4.json, the summary JSON, check.md and all eight QA PNGs in D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-real-smoke-out/.

CLI exit: 1. Engine total_s: 1372.34. Measured process wall time: 1374.327 seconds. Stage4 passed=false. No missing/pending/invalid measurements. The standalone Stage4 JSON equals the summary's embedded report (independently checked). The exterior-preservation hard rule passed; raw Guard26, final Guard26 and the solid-zero-error gate failed. The floor candidate is REJECTED / NOT accepted. This local source-hardening checkpoint is not publication of a repaired floor.

| Dashboard row | Actual count |
|---|---:|
| flicker_diff | 40 |
| flicker_same | 0 |
| hidden_inside | 45687 |
| reversed | 0 |
| loose_slivers | 115 |
| open_edges | 0 |
| cracks_tjunc | 59045 |
| missing_outer_facade | 0 |
| missing_interior_visible | 0 |
| torn_outer_seams | 0 |
| gridlines_flat_surface | 103544 |
| internal_surface_lines_tseams | 0 |

Final exported face_count=368583; needle_slivers=115; coplanar_same_mat_edges=103544. Total flat-surface edges (including irreducible partitions)=484196. Open edges=0, non_manifold=0, concave_faces=0, area_ratio=1, max_bbox_delta_m=0. Packed images are intact. Embree degenerate_triangles=19260.

### All Guard26 totals

| Counter | Actual total |
|---|---:|
| model_px | 5707520 |
| holes | 0 |
| material_changed | 230 |
| moved_same_flat | 0 |
| moved_other | 198 |
| zfight_tie | 8 |
| crack_closed | 579 |
| edge_flicker | 4843 |
| fragment_removed | 0 |
| edge_flicker_hole | 0 |
| edge_flicker_moved | 4728 |
| edge_flicker_material | 109 |
| border_shift | 0 |
| grown | 432 |
| edge_flicker_grown | 6 |
| grown_base | 438 |
| border_shift_grown | 0 |
| crack_closed_grown | 0 |
| zfight_tie_grown | 0 |
| moved_other_raw | 28218 |
| material_changed_raw | 1797 |
| open_cap_repaired_moved | 28020 |
| open_cap_repaired_material | 1567 |
| open_cap_repaired_px | 29587 |

The hard-rule ratios are material_changed=0.00004030, moved_other=0.00003469, grown=0.00007569; holes=0 and fragment_removed=0. These effective hard-rule counters do not turn the failed full Guard26 verdict into a pass.

### Visual inspection and independent audit

Root opened all eight actual PNGs: 01_iso_ne, 02_iso_nw, 03_iso_se, 04_iso_sw, 05_top_ortho, 06_front_south, 07_side_east and 08_low_cap_detail. Wood court texture and white court markings, green tiered seating, yellow railings, white facade panels and side-room compartments are visible. The top view crops outer ends. These images do not override the failed measurements.

A separate validator read final reports and the saved shell arrays. All 75020 original vertex IDs and all 1087 IDs in 531 coordinate-duplicate groups remain separate and used, with byte-identical coordinates. Captured shell edges all have incidence two and reported total area remains 9507.72875384919. Captured-shell triangle/sliver numbers are not the exported Blender measurements above.

### Remaining precise quality blocker

The saved pre-export shell has 915 exactly zero-area triangles: 339 distinct collinear faces and 576 faces containing equal-coordinate corners. A diagnostic-only cleanup copy reduces this to 10 while retaining indexed closure and original vertices, but introduces 20 long slivers. Four zero-length-edge contractions fail the full link condition because of extra common original neighbors; two collinear zero-area faces also remain. No guard was loosened, no positive-area face was deleted to hide these failures, and the diagnostic cleanup was not adopted into production. Full-floor zero-error acceptance therefore remains unresolved; the required actual output and all measurements are saved.

Commit scope: planar_surface_v3.py, its direct-core regression tests, and the continuing plan/ledger/handoff/session/evidence records on feat/v3-codex-planar-fix. No push, merge, server restart, live database write or owner-folder publication.

## Local source checkpoint

Source and regression tests committed locally as 577ef7d4 (fix(v3): preserve Manifold vertex and edge ownership). Tested source/test hashes remained unchanged through the actual CLI and commit. Input OBJ/MTL/cache SHA256 hashes were rechecked and unchanged. The GLB v2 header, JSON asset version and declared byte length match the saved file; Blender read the saved model to produce all eight renders. Stage4 rejection remains explicit. No push or merge.
