# V3 planar repair ledger

Job V3-PLANAR-CODEX-20261218; branch feat/v3-codex-planar-fix.

1. Read handoff and ran regressions: 2 failed, 3 passed. Preserved inherited scoped changes.
2. Reproduced and corrected opposite winding, canonical normal ties, and remaining single-material closed-component restriction.
3. Reproduced overlapping-chart rejection; added deterministic covered-region subtraction and explicit strict mode.
4. Replaced nonconvergent fan splitting with shared-edge templates; exposed residual sliver counts. Court and bleacher geometry/UV/topology regressions pass.
5. Ran actual Blender merge tests red (integer-offset, non-affine, crease), then green after full affine/coplanarity guard and removal of boundary simplification.
6. Reproduced 1e-13 plane-key boundary label loss, then verified neighbor lookup at unchanged 1e-9 tolerance. Float64 Boolean and edge-contact checks pass.
7. Full suite: 164 passed, 2 failed in 261.45s. Same failing Stage 2 pilots independently reproduce from base eedaac17. No failure hidden.
8. Generated and inspected court/bleacher JSON, guard26 reports, Blender files and renders. Preservation changes zero; Dashboard torn seams court=4, unified=3 remain documented.
9. Prepared scoped local commit and handoff. No push/merge and no real GYM acceptance.

Full evidence: docs/superpowers/records/2026-12-18-v3-planar-fix-review.md.

10. Real fixture follow-up: baseline crash reproduced in 117.321s, shell captured under D:/SOFTWARE/AI TOOLS SETUP/python-runtime/gym4f-real-smoke. 151,520 triangles, 294 below area cutoff, 3 floating-point zero-area; all 227,280 shell edges have incidence 2. Regression failures reproduced for shell/source degeneracy and finite-area singular UV solve. Exact predicate preserves finite slivers; five focused tests pass. Next real replay exposed LineString contact in GeometryCollection, now separately covered. No real acceptance or commit yet. Original nested output path rejected by protection guard; use sibling gym4f-real-smoke-out.
11. Finite slivers use exact geometric predicates below the unchanged 1e-14 cutoff. Local UV solves, four-dimensional neighbor bins, collision-safe plane storage and polygon-only overlay fix reproduced failures. Required two-file checkpoint: 26 passed in 113.76s. Further real-coordinate noding regression caught duplicate corner insertion and 2D/3D round-trip invalidity; five noding/plane checks now pass in 2.06s. Unmatched-area cutoff mutation rejected by automatic approval review; requested owner permission and left it unchanged. Real final topology/export still unverified.
12. Current required suite: 1 failed, 28 passed in 119.99s. Current full real CLI exited 1 in 275.223s at the unchanged closed-shell edge-incidence gate; sibling output directory is empty. No Stage 4/guard26/QA acceptance metrics exist. OBJ/MTL/cache hashes are unchanged. Exact-coordinate welding proof: original {2:227280}, identified {2:225942,4:647,6:12,8:2}. Cutoff approval remains pending. Changes are deliberately uncommitted; branch remains a339f8d9, no push/merge.

13. Owner explicitly approved positive-area retention and prescribed topological ownership. New corner/edge pinch and refinement regressions reproduce welding, with unmatched finite shell: 3 failed, 20 deselected in 1.65s. Continuing existing claimed job and branch.

14. Preserved indexed Manifold topology; pinch, shared-edge split, uniform-chart and refinement tests pass. First mandatory suite checkpoint: exit 0, 31 passed. Real shell exposed exterior/hole corner cross-insertion; isolated regression fails before polygon-wide ownership fix. Real end-to-end output still pending.

15. Independent review identified buffered coverage, oblique seams, collinear final ears and incomplete collapse link checks. Replaced divided-patch geometric reconstruction with exact rational clipping of original topological cells; retained uniform triangles. Mandatory suite checkpoint: 38 passed in 130.93s.
16. Real assembled shell: 266272 triangles, 399403 two-face edges and 10 one-face edges; all open edges localized to original zero-area cells. Added parent/child split propagation regression (red then green) and full link checks, batching 3260 measured zero-new-edge candidates. Actual required CLI and final checks running.

17. Final mandatory source suite: 38 passed in 138.54s, exit 0. Captured GYM shell replay8: exit 0 in 686.13s, 473280 triangles, {2:709920} edge incidence, zero long slivers. Saved pre-refinement artifact confirms all original 75020 vertex coordinates bit-identical. Full CLI still running.

18. Actual required CLI completed: exit 1; engine 1372.34s, wall 1374.327s. Saved blend, GLB, Stage4 JSON and eight inspected PNGs. Exterior hard rule passes; full Guard26/Stage4 reject candidate. Final faces 368583, slivers 115, coplanar edges 103544, cracks/T-junctions 59045, flicker 40, hidden faces 45687; open/non-manifold edges zero. Independent report readback agrees. All counts and quality blockers recorded; local source checkpoint only, no accepted floor or publication.

19. Local source/test commit 577ef7d4 created. All input SHA256 hashes and tested source bytes remain unchanged; GLB structure checked and all eight Blender renders inspected. Records capture the rejected floor verdict, all measurements and remaining blockers. No push/merge or owner publication.
