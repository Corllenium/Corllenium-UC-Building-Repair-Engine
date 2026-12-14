# Engine V3 Systemic Defect Classes (`V3-01`..`V3-08`)

> Derived from visual inspection of 15+ owner screenshots (`d9594320` + `cf585ea4`), 695 historical `studio-defect-kb.sqlite` records, and the live 67-floor `ALL8 v2.0.11` audit.

| Class | Symptom | Measured Root Cause (`ALL8 v2.0.11`) | Owning Engine V3 Stage |
| :--- | :--- | :--- | :--- |
| **`V3-01`** | Bright white vertical hairline slits at 90° dark-green plinth/column corners | `124,776` unwelded vertical plinth edges + flush white inner backing walls bleeding through | `03_corner_welder/v3_plinth_corner_sealer.py` (same-mat `<=0.5 mm` corner weld + `2 mm` white backing recess) |
| **`V3-02`** | Comb-shaped / U-shaped dangling interior wall-footprint lines, radial fans, diagonal baseboard slivers | `1,170,204` unwelded open edges + SketchUp wall footprints + uncontrolled N-gons | `02_planar_cleaner/v3_planar_line_cleaner.py` (2D `Shapely` `unary_union` + dominant-axis slicing) |
| **`V3-03`** | Floor ceramic tile UV grid rotated or misaligned across hallway seams | Per-slab local UV rotation instead of unified world-metric floor tangent | `04_texture_uv_auditor/v3_texture_uv_audit.py` (dominant floor tangent sync) |
| **`V3-04`** | Ceiling seam cracks, stray ceiling patches, Arch–Gym exposed ceramic strips (`z=35.185`) | Disconnected cross-building ceiling slabs after Pass F/G | `apply_main_infra_whole_pbr_and_combine.py` + cross-building ceiling bridge |
| **`V3-05`** | Slanted/misaligned roof fascia wedge Z-fighting with parapet edge | Unaligned sloped roof-parapet overlap | Plane-snapped fascia alignment + coplanar overlap resolver |
| **`V3-06`** | Ground/exterior texture accidentally replaced by flat concrete patch | Global material pass mutating protected ground polygons | `PROTECTED_GROUND_TOKENS` locklist in `04_texture_uv_audit.py` |
| **`V3-07`** | Hanging below-ground stray wall/floor slabs & brown curb notches beside round pillars | Sub-terrain leftover faces + boolean notches around 32-seg smooth pillars | Ground-elevation plane clipper + pillar-curb boolean seal |
| **`V3-08`** | Small vertical wall-edge / column-side openings in BRS floors | Missing narrow wall-closure quads (`0.02–0.60 m`) per BRS floor | Per-floor narrow boundary-loop wall closer (grouped into exact floor object) |
