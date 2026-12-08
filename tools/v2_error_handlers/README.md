# V2 Engine & Blender Architectural Defect Handlers

Modular scripts under `D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\tools\v2_error_handlers\` mapped to [`DEFECT-TAXONOMY.json`](../../docs/defect-reference-kb/DEFECT-TAXONOMY.json) (`D01`–`D15`) plus Blender post-export defects (`D16`–`D19`). Each handler can be tuned or re-run independently, invoked per building via `--building <ARCHI|GYM|...>`, or enabled inside V2 Engine staging via `--run-v2-handlers`.

## Handler Modules

| Script | Handles Defect Classes | What It Fixes |
|---|---|---|
| `h01_graft_missing_exterior.py` | `D04`, `D06`, `D12`, `D14` | Grafts missing exterior wall/corner blocks from verified `PerFloor-EngineV2` donors using building-local clip boxes and existing PBR slots without importing raw terrain below `z_min`. |
| `h06_prune_trapped_wall_fins.py` | `D11` | Runs a 26-ray building-local BVH enclosure test from both sides of small cavity strips (`<= 1.2 m^2`, `<= 0.55 m` cavity width) to delete trapped internal hollow-wall shelf fins safely (`< 3%` area cap). Accepts building `object_prefixes` & `local_angle_rad`. |
| `h02_clean_flat_walls_and_tetris_seams.py` | `D02`, `D03`, `D11`, `D15`, `D17` | Splits T-junction edges, welds same-hemisphere coplanar plane vertices (`0.5 mm`), detaches non-manifold perpendicular T-faces, purges slivers (`< 1e-5 m^2`), dissolves stepped Tetris coplanar edges, removes straight-line collinear dots on both boundaries and 2-face seams, and flags `sharp_edge` strictly on `>= 25 deg` corners or material seams. |
| `h03_fix_zfight_and_normals.py` | `D08`, `D15`, `D16`, `D18` | Strips same-normal overlapping duplicate faces (`<= 2.5 mm`) and separates opposite-winding thin two-sided sheets (`< 2.5 mm`) to `3.5 mm` via true 2D point-in-polygon checks. Never blind-calls `recalc_face_normals`. |
| `h05_fix_floor_slab_pokethrough.py` | `D09`, `D15` | Resolves within-floor and cross-floor (`Floor_N` vs `Floor_(N+1)`) upward horizontal floor/wall-cap overlaps within `+-20 mm` in Z, deleting `>= 85%`-covered buried caps (`<= 20 m^2`) and splitting+recessing partial/large overlaps `-15 mm` below slabs to stop sawtooth floor bleed. |
| `h04_local_uvs_and_solid_colors.py` | `D01`, `D09`, `D19` | Re-projects building-local `M_local` box UVs per `UC-Campus-v1` `material.json` `tileSizeMeters`, enforces `sRGB`/`Non-Color` + `use_backface_culling=False`, and syncs `mat.diffuse_color` to albedo RGB. |
| `run_v2_handlers.py` | End-to-End Runner & QA | Loads building profiles (`ARCHI`, `GYM`) from `registry.json`, exposes `run_building_handler_chain(...)`, runs `blender-asset-qa` checks (`0` custom normals, `0` loose verts, `0` missing mats, `0` unpacked images), saves a `.blend`, and renders QA views. |

## Usage

```powershell
# Standalone per-building Blender pass (--building ARCHI | GYM)
& "C:\Program Files\Blender Foundation\Blender 5.1\blender.exe" -b --python-exit-code 1 --python `
  "D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\tools\v2_error_handlers\run_v2_handlers.py" -- `
  --building ARCHI `
  --input-blend "D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Architecture-Only-BaselineV1-CleanEdges-PBR-v2.1.0-20261208.blend" `
  --output-blend "D:\PROJECTS\06-Environment-Authoring\BLENDER\UC-Architecture-Only-BaselineV1-PatchedClean-PBR-v2.3.0-20261208.blend"

# Integrated V2 Engine staging assembly with modular defect handlers enabled
& "C:\Program Files\Blender Foundation\Blender 5.1\blender.exe" -b --python `
  "D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\engine\campus\bpy_apply_repaired_floors_to_staging.py" -- `
  --repair-repo "D:\PROJECTS\04-Corllenium-Building-Model-Repair" --building GYM --bucket GYM --receipt-out "..." --run-v2-handlers
```
