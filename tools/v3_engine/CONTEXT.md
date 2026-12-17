# Engine V3 Pipeline (`tools/v3_engine/`)

## Inputs
- Read-only source `.obj`/`.mtl` + packed textures (never mutated).
- Reference contracts & 18-error playbooks in [`../../brain/wiki/CONTEXT.md`](../../brain/wiki/CONTEXT.md).

## Process
1. [`01_triage/`](01_triage/scan_v3_interior_defects.py) & Embree cavity purge (`ext_vis == 0 & int_vis == 0` stripped pre-rebuild).
2. [`solid_rebuilder/CONTEXT.md`](solid_rebuilder/CONTEXT.md): Volumetric `SOLID <-> AIR` structural rebuild, modular detail isolation, conformal quads, and zero texture-bleed scoping.
3. [`06_ledger/CONTEXT.md`](06_ledger/CONTEXT.md): Dual PostgreSQL 13 / SQLite FTS5 Chunk RAG playbook routing & outcome memory.

## Outputs
- Isolated run folder under `D:/SOFTWARE/AI TOOLS SETUP/python-runtime/temp/<run>/`: `<FLOOR_ID>.unified_v3.blend`, `<FLOOR_ID>.unified.stage4.json`, `<FLOOR_ID>.v3_summary.json`, optional `<FLOOR_ID>.engine_v3.glb`.

## Check
- Every run writes `check.md` beside its output; line 1 MUST be `pass` (zero errors across Stage 4, Exterior Preservation Rule, Solid Hard Gate, and `GroupingAudit`).
