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
