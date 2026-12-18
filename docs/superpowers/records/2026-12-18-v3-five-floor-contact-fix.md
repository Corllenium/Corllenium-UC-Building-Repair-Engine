# Five-floor contact subdivision and pinch ownership repair

Branch: feat/v3-codex-planar-fix. Starting HEAD: a7b3d5c9. Queue job: V3-CONTACT-CODEX-20261218 (claimed by Codex).

## Implementation and regression evidence

Contact discovery now scans only immutable input edges. New triangulation diagonals are never added to the geometric search. Each triangle uses shared edge split chains and its original normal. Invalid trials withdraw the shared edge chain from both sides and retriangulate affected faces only; the final arrays are assembled once. The exact face bound is input triangles plus the sum of accepted chain lengths times their input edge incidences (two for a closed shell). No tolerance or guard changes.

A closed 8/32-slat fixture reproduced the old convergence exception: 2 failed, 17 deselected in 1.15s. After the fix: 19 passed in 0.99s. It asserts one discovery pass, linear growth, closed edge incidence, exact original coordinates, positive normals and per-parent area conservation. Logs: D:/SOFTWARE/AI TOOLS SETUP/python-runtime/v3-contact-regression-red.log and v3-contact-regression-green.log.

Distinct original vertices at one rational edge parameter now retain the zero-area separators that carry their indexed topology. Ambiguous zero-cell hierarchy components are not retired or aliased. A closed 10-triangle regression reproduced the original ValueError, then passed at the origin and under translation. Seven zero-cell tests passed in 0.79s.

## Verification in progress

The required six-module test run and actual CLI floor runs write exact commands, code/input hashes, exit codes and wall time under D:/SOFTWARE/AI TOOLS SETUP/python-runtime/archi-fix-smoke-out/. Final metrics and independent artifact review will be appended after completion. The runtime harness uses the main checkout .venv interpreter and PYTHONPATH pointing to this worktree, with TEMP/TMP on D:. A standalone py-spy 0.4.4 stack sampler was installed under the D: runtime directory for read-only diagnosis; project dependencies were not changed.

No commit, push, merge, live-service change, or owner-folder publication at this stage.

Six-module frozen result: `90 passed in 154.51s (0:02:34)`, exit 0, receipt wall 156.066s. All code hashes before/after match. Exact argv and full output are in `archi-fix-smoke-out/tests/execution.receipt.json` and `execution.log`.

Read-only conformal review found no bound, shared-edge, coordinate or winding defect. It confirmed that newly created diagonals can still have geometric contacts; the input-edge-only pass therefore does not assert zero cracks/T-junctions. Full measured rows below govern that result.

## ARCHI_Floor_5F — completed, preservation rejected

CLI exit 1; wall 1438.514s; engine 1435.37s. No crash or MemoryError. Core triangles 466640; input contact edges 561288; accepted splits 46224; one pass; exact triangle bound 466640. Saved faces 401499; independent triangulated count 466576. Open/non-manifold edges and vertices zero; reversed and concave zero.

| Dashboard row | Count |
|---|---:|
| flicker_diff | 10 |
| flicker_same | 0 |
| hidden_inside | 162507 |
| reversed | 0 |
| loose_slivers | 446 |
| open_edges | 0 |
| cracks_tjunc | 2625953 |
| missing_outer_facade | 0 |
| missing_interior_visible | 0 |
| torn_outer_seams | 0 |
| gridlines_flat_surface | 63657 |
| gridlines_flat_surface_total | 292333 |
| internal_surface_lines_tseams | 0 |

Exterior hard rule **FAIL**: holes 0, fragment_removed 0, moved_other 207 (0.006143%), material_changed 4243 (0.125920%), grown 528 (0.015670%). Original 0.01% limits retained.

Actual saved artifacts: D:/SOFTWARE/AI TOOLS SETUP/python-runtime/archi-fix-smoke-out/ARCHI_Floor_5F/ARCHI_Floor_5F.unified_v3.blend and .glb; standalone .unified.stage4.json equals summary.stage4_report. Full source/input hashes match before/after/current in independent-artifact-audit.json. All eight PNGs inspected by root; room partitions, stairs, white louvers, green trim, beige floor texture and railing detail visible; no stretched fan seen. Some views crop extremities. root-visual-review.json binds observations to image hashes. **No accepted-floor claim.** Material/growth discrepancy under investigation; four remaining floors continue.

## ARCHI4 first attempt and closure regression

First actual ARCHI4 CLI exited1 after693.259s at the closed-shell incidence guard; no saved candidate. The batch was stopped during ARCHI6 to preserve compute and fix this known defect. ARCHI6/7 and GYM5 remain unverified. All first-attempt artifacts retained.

A closed opposite-triangle pair plus a contacting tetra reproduced input incidence{2} becoming{2,4}. Regression RED:1 failed,19 deselected in0.98s. The splitter now protects edge contacts when the incident faces have a repeated opposite vertex ID, avoiding a fan diagonal shared four times. GREEN:20 passed in1.01s. Actual ARCHI4 pre-contact capture is underway to tie this case to the real input. Fresh full six-module run pending.

## Upstream preservation blocker — measured independently of both edits

Read-only source/cache and saved-payload diagnosis reproduces all4243 retained material changes and528 grown pixels. All26 scoped material slots map correctly; all13 packed images match source bytes; cached original vertices match axis-normalized raw OBJ exactly. Every changed pixel retains the correct original material in the cache.

All289 sampled changed-pixel triangles receive the material of the cached source triangle nearest their centroid, matching direct_solid_core_v3.py's source_id<0 fallback. Normal-direction source rays find the correct material in all289 samples, but22 triangle footprints span multiple source materials and61 span multiple UV charts: center-only relabeling would introduce bleed.

A diagnostic core-only capture stopped BEFORE either edited function, saving78310vertices/158440triangles in runtime/pinch-preservation-diagnosis/ARCHI5.upstream-shell.npz. None of289 affected source faces satisfies the unchanged1e-9 supporting-plane match on that upstream float64 shell; e.g a source z=1 front is already z=1.000000604..1.000002409 with normal error1.55e-6. All99 sampled growth pixels also hit upstream geometry. This is an upstream geometry/chart-ownership blocker, not a missing texture, wrong material table, or contact-split crash. No EPS/guard changes and no center-only material patch applied. Detailed ray/sample evidence is under runtime/pinch-preservation-diagnosis/.

## Actual ARCHI4 zero-cell correction

Frozen capture disproved the doubled-triangle cause for this floor: pre-contact input already had one incidence-1 edge and two incidence-3 edges around exact-zero cell [19521,20284,19609]. A narrow exact-predicate cleanup now retires only a redundant separator with a singleton long edge, an interior collinear midpoint, and two opposite remaining halfedge pairs. Finite cells (including 1e-200 height), essential separators, and incorrectly oriented neighborhoods are retained.

Actual saved-input replay: exactly one zero cell retired; 368,419 to 368,418 triangles. Surviving triangles/labels, coordinates, and all used vertex IDs are identical. Independent vertex-link audit: non-manifold vertices 3 to 0. Contact completion: 48.47s, 435,014 triangles equal the bound, 33,298 splits, one pass, every edge incidence two, zero winding inconsistencies. Evidence: runtime/archi4-closure-diagnosis/zero-retirement-replay.json and independent zero-retirement-audit.json. Full fresh suite/runs follow; no acceptance or commit claim.

Frozen full-suite result after both topology corrections: **96 passed in 194.92s (0:03:14)**, exit 0. Code hashes before/after match. Exact argv and output: archi-fix-smoke-out/tests-zero-cell-update/execution.receipt.json and execution.log. Fresh ARCHI4/6 CLI runs started on this snapshot; ARCHI7/GYM5 follow separately.

The ARCHI5 candidate above predates the two later topology corrections. Its receipt identifies that exact source snapshot; it is not a fresh CLI result from the 96-test snapshot. No all-five final-code pass is claimed.

### Further core diagnosis, without production changes

All 99 sampled growth rays hit ordinary inward-extrusion prism sidewalls. Of those samples, 68 came from the existing 75 mm depth; other depths ranged from 14.5 to 675 mm. This is upstream of the two edited modules. No extrusion depth, supporting-plane epsilon, or preservation threshold was changed.

Installed Manifold preserved explicit source IDs and separate UV charts through small Boolean fixtures, including 11 newly created intersection vertices with zero measured UV error. Existing `as_original()` calls and shell reconstruction discard this ancestry. Preserving it is feasible, but insufficient: of 289 localized material failures, the nearest generating faces were 257 sides, 20 source fronts, nine backs, and three shifted caps. For 33 samples, no generating-prism owner has the expected original material. Generated surfaces cover differently textured source surfaces, so provenance alone cannot satisfy preservation. Evidence: `runtime/pinch-preservation-diagnosis/provenance-feasibility.md` and its execution receipt.

The owner was asked whether to expand into core repair. With no response yet, production changes remain confined to the requested planar/contact modules and their tests. The remaining floor runs continue, and the required preservation gate still blocks committing.

## Fresh ARCHI4 and ARCHI6 completed CLI results

Both runs completed without an exception or MemoryError and returned exit 1 because Stage 4 rejected the saved candidate. Their code/input hashes are unchanged and their source manifests match the 96-test snapshot. No preservation limits were changed.

| Metric | ARCHI 4F | ARCHI 6F |
|---|---:|---:|
| Wall time (s) | 1685.636 | 1676.649 |
| Original source triangles | 59834 | 60612 |
| Contact input triangles | 368418 | 375732 |
| Accepted contact splits | 33298 | 46807 |
| Contact passes | 1 | 1 |
| Core triangles / exact contact bound | 435014 | 469346 |
| Pre-Blender triangles | 435010 | 469318 |
| Saved faces | 370192 | 404069 |
| Saved triangulated faces | 434942 | 469226 |
| Open edges | 0 | 0 |
| Non-manifold edges | 0 | 0 |
| Non-manifold vertices | 0 | 0 |
| Reversed faces | 0 | 0 |
| Concave faces | 0 | 0 |
| Holes (px) | 0 | 0 |
| Removed fragments (px) | 0 | 0 |
| Material changed (px) | 4586 | 5056 |
| Material changed (%) | 0.134554 | 0.152614 |
| Moved other (px) | 87 | 330 |
| Moved other (%) | 0.002553 | 0.009961 |
| Grown (px) | 692 | 585 |
| Grown (%) | 0.020303 | 0.017658 |

Both exterior hard rules are **FAIL**, due to material changes and growth. Full Stage 4 also rejects remaining T-junctions, slivers, coplanar edges, flicker and buried geometry.

| Dashboard row | ARCHI 4F | ARCHI 6F |
|---|---:|---:|
| flicker_diff | 13 | 6 |
| flicker_same | 0 | 0 |
| hidden_inside | 141652 | 166330 |
| reversed | 0 | 0 |
| loose_slivers | 381 | 493 |
| open_edges | 0 | 0 |
| cracks_tjunc | 275162 | 3358108 |
| missing_outer_facade | 0 | 0 |
| missing_interior_visible | 0 | 0 |
| torn_outer_seams | 0 | 1 |
| gridlines_flat_surface | 60250 | 60838 |
| gridlines_flat_surface_total | 284316 | 292414 |
| internal_surface_lines_tseams | 0 | 0 |

All eight QA PNGs from each candidate were inspected. Room partitions, tiled floors, stairs, white louvers, green trim and railings are visible, without large stretched triangle fans at contact-sheet resolution. Views crop some extremities. Independent review flags a detached block near ARCHI4 and pale patches along ARCHI6 outer green trim; their origin is unverified without corresponding before views. Visual inspection is not a preservation pass. Each floor has root-visual-review.json bound to image hashes.

Saved candidates and exact CLI/source receipts are under `archi-fix-smoke-out/ARCHI_Floor_4F/` and `ARCHI_Floor_6F/`. `root-batch-metrics.json` preserves every structure, baseline, saved-mesh, hard-rule and dashboard field. ARCHI7 is now running; GYM5 follows. No commit or publication.
