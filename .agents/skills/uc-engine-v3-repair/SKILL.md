---
name: uc-engine-v3-repair
description: "Use when diagnosing, fixing, running, or verifying 3D UC campus building floors with Engine V3 Pure-Blender (`tools/v3_engine/solid_rebuilder/unified_zero_error_v3.py`, `direct_solid_core_v3.py`, `planar_surface_v3.py`, `conformal_split_v3.py`), including material bleed on angled walls, louver/bevel/ramp growth, closed-shell edge incidence errors, T-junction explosions, or publishing per-floor V3 telemetry."
---

# UC Engine V3 Pure-Blender Repair Playbook

Canonical repair workflow and root-cause playbook for **Engine V3** inside `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine`. Every specialized UC agent (`uc-defect-triager`, `uc-geometry-fixer`, `uc-pbr-uv-specialist`, `uc-visual-qa-verifier`, `uc-repair-orchestrator`) and Engine V3 runner loads this skill alongside Engine V3's runtime knowledge (`05/brain/wiki/index.md`, `tools/v3_engine/06_ledger/chunk_rag_router.py`).

---

## 1. Hard Boundaries & Locked Paths

1. **Zero Visible Surface Deletion Law (Non-Negotiable):** Never break, shrink, hole, or recolor exterior facades, angled walls, louvers, bevels, sills, stairs, railings, doorways, rooms, or original textures (`holes_px == 0`, `fragment_removed_px == 0`, `material_changed <= 0.01%`, `moved_other <= 0.01%`, `grown <= 0.01%`).
2. **Never Loosen Guards:** Never weaken thresholds in `tools/v3_engine/solid_rebuilder/verify_zero_error.py` (`0.01%` hard gate) or `engine/guard/**`. Fix upstream solid geometry and plane mapping instead.
3. **Read-Only Raw Source Lock:** Always ingest fresh raw Minecraft `.obj` exports strictly from `Z:\PC-4-STORAGE\UC MODELS\NEW FIX IMPORT\` (never overwrite or edit raw files).
4. **Never Touch Protected Output Archive:** Never delete or overwrite `Z:\PC-4-STORAGE\UC MODELS\FINALIZE FIX UC BUILDING MODELS V3 OUTPUT\`.
5. **Verified V3 Output Root:** Write per-floor Engine V3 outputs to `E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\03_verified_outputs\<BUILDING>\<Floor_XF>\`.
6. **D: Drive Python Runtime Storage:** Never write bulk caches or temp files to `C:`. For all Python / Blender runs set:
   - `TEMP`, `TMP`, `TMPDIR` -> `D:\SOFTWARE\AI TOOLS SETUP\python-runtime\tmp\<floor_or_task>` (separate dir per parallel worker)
   - `PYTHONPYCACHEPREFIX` -> `D:\SOFTWARE\AI TOOLS SETUP\python-runtime\pycache`

---

## 2. Canonical Engine V3 Execution Command

Run from the active `05-Corllenium-UC-Building-Repair-Engine` feature worktree using `.venv\Scripts\python.exe`:

```powershell
& "D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\.venv\Scripts\python.exe" `
  -m tools.v3_engine.solid_rebuilder.unified_zero_error_v3 `
  --source-obj "<RAW_OBJ_IN_NEW_FIX_IMPORT>" `
  --out-dir "E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\03_verified_outputs\<BUILDING>\Floor_<XF>" `
  --floor-id "<BUILDING>_Floor_<XF>" `
  --embree-cache "<OPTIONAL_EXISTING_EMBREE_CLEAN_JSON>" `
  --qa-views 8
```

Expected artifacts per floor:
- `<FLOOR_ID>.unified_v3.blend`, `<FLOOR_ID>.unified_v3.glb` (`< 45 MB` for Siege web delivery)
- `<FLOOR_ID>.unified.stage4.json`, `<FLOOR_ID>.unified.summary.json`, `<FLOOR_ID>.embree_clean.json`
- `qa_pngs\01_iso_ne.png` .. `08_low_cap_detail.png`, `check.md`

Note: `unified_zero_error_v3` exits `1` when any of the 15 full-grid gates (e.g., `coplanar_same_mat_edges` or `buried_cavity_trash`) remain non-zero; judge preservation pass/fail strictly from `exterior_preservation_hard_rule.passed` and `metrics` in `.unified.stage4.json` plus visual PNG inspection.

---

## 3. Verified Error-to-Fix Playbook

### Error 1: `material_changed > 0.01%` on Angled / Oblique Exterior Walls & Trim
- **Symptom:** Pale grey/white or neighboring material specks overwrite green trim or oblique concrete walls (`ARCHI_Floor_4F` `4586 px = 0.1346%`, `ARCHI_Floor_6F` `5056 px = 0.1526%`), while `exact_surface_mat_pct` drops around `~56%`.
- **Forensic Probe:** Run a 6-axis `EmbreeCaster` comparison between raw OBJ and `.unified_v3.glb` filtering normalized material mismatches with `abs(adist - bdist) < 5e-3`. Check whether mismatches sit at `dd <= 5e-6 m` and `normal_dot ~ 1.0`.
- **Root Cause:** `Manifold` shell boolean drift (`~1e-6 .. 5e-6 m`, normal drift `~1.5e-6 .. 1e-5`) shatters one angled wall into dozens of distinct `1e-9` supporting planes. `find_plane()` only matches one exact micro-plane and leaves drifted sibling micro-planes with `source_id = -1`, triggering nearest-centroid fallback across adjacent trim.
- **Canonical Fix (`planar_surface_v3.py` & `direct_solid_core_v3.py`):**
  1. Keep `find_plane()` strict (`_EPS = 1e-9`) for shell plane partitioning.
  2. For source-chart mapping, use `find_matching_planes()` backed by `_coarse_plane_bins` (`_DRIFT_BIN = 4e-3`) querying all `3^4 = 81` neighbor buckets (`tol_norm = 1e-4`, `tol_dist = 2e-5`, `tol_uv = 1e-4`) and broadcast each source chart across **all** matched drifted sibling micro-planes (`for plane in matched_planes:`).
  3. Discard only floating-point projection dust (`sliver_tol = min(1e-11, shell.area * 1e-9)` when `regions` is non-empty) in `shell.difference(covered)` so `2e-11 m` tilt slivers do not emit `-1` micro-triangles while finite boundary strips (`>= 1e-10 m^2`) stay intact.
  4. In `direct_solid_core_v3.py`, make the `matched < 0` centroid fallback normal-aware (`clean_tree.query(..., k=12)` picking the closest candidate with `tri_normal @ n_all[c] > 0.7`).

### Error 2: `grown > 0.01%` or `moved_other > 0.01%` on Thin Louvers, Bevels, Sills, or Slanted Ramps
- **Symptom:** Solidification prism sidewalls protrude `25–75 mm` through shallow tapered bevels, thin window louvers, or slanted ramp toes (`ARCHI_Floor_4F` `grown = 692 px`, `ARCHI_Floor_6F` `moved_other = 513 px` at a `z=0` bottom face extruding past a `1.7 mm` ramp toe).
- **Root Cause:** Casting only centroid + `0.85 * p_k + 0.15 * cent` misses shallow opposing faces near outer triangle corners, and ignoring `<= 12 mm` opposing hits lets thick-core depths shoot past thin edges.
- **Canonical Fix (`direct_solid_core_v3.py`):**
  - Cast **13** inward probe rays per triangle (`cent`, `0.85 * p_k + 0.15 * cent`, near-corner `0.96 * p_k + 0.04 * cent`, and 6 edge-third interior rays `0.98 * edge_third + 0.02 * cent` so right-triangle wall hypotenuses never poke past interior openings).
  - Clamp `best_max` across all 6 corner rays (`k in 1..6`, both `0.85 * p` and `0.96 * p`) with `corner_exit_ts` (`0.003 < t <= 0.012`, `dot < 0.5`) AND `opposing_corner_ts` (`0.0011 < t <= 0.012`, `dot < -0.15` -> `max(0.002, min - 0.0005)`), so zero-toe `< 1 mm` ramps cleared by `0.96 * p` are still caught by `0.85 * p`.
  - Use **per-vertex acute-corner & bbox half-space POCS projection** on prism back vertices (`_project_back_pts`) instead of scalar `d_raw` bbox collapse + outward `+n` flip, with strict `[bmin_l, bmax_l]` fallback clamp (`max_bbox_delta_m == 0.0`).
  - Protect every `VIEWS_26`-visible island/niche in `_extract_clean_positive_shells` (`~_views26_hit_mask(...)`) so coarse 128-ray `buried_shells_dropped` never deletes stacked exterior louvers or shadowed roof strips, and harden `_chunked_union` with recursive split fallback on failed/empty `batch_boolean` calls.

### Error 3: `ValueError: Planar subdivision changed closed-shell edge incidence` (`deg=4`)
- **Symptom:** `subdivide_shell` crashes at the final `set(_edge_counts(output).values()) != {2}` check with 1 or more `deg=4` edges.
- **Forensic Probe:** Cache `(uv, ut, v_loc, tri_arr, mat_arr, source_uvs)` right before `subdivide_shell` (`pre_subdivide.npz`, ~20s–570s to replay vs full Manifold rebuild) and log `Counter(_edge_counts(...).values())` after each of the 6 sub-stages (`prepare_zero_cell_edges`, patch loop + aliases, `_collapse_zero_length_new_edges`, `_refine_long_slivers`, `_retire_redundant_zero_cells`, `split_geometric_tjunctions`).
- **Root Cause:** Seeding `reserved_edges` with only original `triangles` edges misses split diagonals produced by `_split_original_triangles` / `_triangulate_cells` on later patches, allowing an earlier patch's `_minimal_chart_triangles` to create a colliding diagonal.
- **Canonical Fix (`planar_surface_v3.py`):** Two-pass patch finalization — Pass 1 computes `(patch, tt, ll, patch_ec)` and populates both `reserved_edges` and `global_edge_counts`; Pass 2 computes `owned = {e: count==2 and global_edge_counts[e]==2} | {orig_internal_e}` and runs `_minimal_chart_triangles` safely.

### Error 4: T-Junction Explosion (`MemoryError` / `15M+` Triangles) or Zero-Cell Collision
- **Canonical Fix (`conformal_split_v3.py` & `zero_cell_ownership_v3.py`):** Keep contact subdivision input-edge-only (`max_passes <= 32`, local per-face inversion trials) instead of recursive diagonal scanning, and retire redundant degenerate zero-cell triangles (`[1, 3, 3]` edge incidence) cleanly via `_retire_redundant_zero_cells`.

---

## 4. Specialized Agents & Engine Knowledge References

Always dispatch or consult the matching specialist role + Engine V3 knowledge base:
- **Triage (`uc-defect-triager`):** Read-only screenshot + Embree/Blender `.unified.stage4.json` + 6-axis GLB-vs-OBJ localization -> consults `05/brain/wiki/defects/V3-18-ERROR-MASTER-PLAYBOOK.md` and `tools/v3_engine/06_ledger/chunk_rag_router.py`.
- **Geometry Fixer (`uc-geometry-fixer`):** Bounded edits to `tools/v3_engine/solid_rebuilder/` (`direct_solid_core_v3.py`, `planar_surface_v3.py`, `conformal_split_v3.py`, `zero_cell_ownership_v3.py`) under `uc-repair-rules` + this skill + `05/brain/wiki/patterns/P-01..P-05.md` and `lessons/harness2-lessons.md`.
- **Visual QA Verifier (`uc-visual-qa-verifier`):** Independent gate check on `.unified.stage4.json`, `qa_pngs/01_iso_ne.png` & `02_iso_nw.png` via `read_file`, GLB size `< 45 MB`, and V3 pytest proof (`98–101+` tests).
- **Repair Orchestrator (`uc-repair-orchestrator`):** Runs parallel floor waves (separate D: `TEMP` per worker), tracks `STATE.md`, and publishes verified floors (`GYM_5F`, `ARCH_4F..7F`, etc.) via `02-Corllenium-Siege` PRs without modifying sibling floors' `V2 ERR` data.
