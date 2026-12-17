# Solid Rebuilder & Gatekeeper (`tools/v3_engine/solid_rebuilder/`)

## Inputs
- Pre-purged Embree payload + read-only source OBJ/MTL (`../embree_cavity_guard.py`).
- Zone strategy playbooks routed by [`../06_ledger/CONTEXT.md`](../06_ledger/CONTEXT.md).

## Process
1. Partition visible faces (`unified_zero_error_v3.py`) via `direct_preserve_helpers.py` (`classify_detail_vs_structure_components`).
2. Rebuild structural volumes via [`solid_cell_rebuild.py`](solid_cell_rebuild.py) (`SOLID <-> AIR` + `_drop_fully_buried_shells`), closing modular details inward strictly inside `[bmin, bmax]` via `rectilinear_quad_mesher.py` + `direct_preserve_helpers.py`.
3. Scope every section/color into `<FLOOR_ID>__<Category>__<MaterialSlug>` and `MAT__...` via [`floor_component_grouper.py`](floor_component_grouper.py), then merge coplanar UV-continuous quads in Blender 5.1.

## Outputs
- Watertight Blender 5.1 `<FLOOR_ID>.unified_v3.blend`, `<FLOOR_ID>.unified.blueprint.json`, and Stage 4 audit via [`verify_zero_error.py`](verify_zero_error.py) / [`run_floor_v3.py`](run_floor_v3.py).

## Check
- `verify_floor_blend` + `validate_floor_grouping` MUST write `check.md` starting with `pass`; `fail: <reason>` blocks GLB publish.
