# Engine V3 Factory Reference Wiki (`brain/wiki/`)

## Inputs
- Verified PASS/FAIL run metrics, Harness² lessons, and owner screenshot triage records.

## Process
- Store durable, tool-agnostic markdown knowledge shelves (never run outputs or raw PNG binaries):
  - 18-Error Master Playbook (`E01`..`E18`): [`defects/V3-18-ERROR-MASTER-PLAYBOOK.md`](defects/V3-18-ERROR-MASTER-PLAYBOOK.md)
  - Contrastive Failure Traps (`V3-L01`..`V3-L10`): [`lessons/harness2-lessons.md`](lessons/harness2-lessons.md)
  - Zone Micro-Playbooks (`P-01`..`P-05`): [`patterns/P-01-hollow-wall-full-thickness.md`](patterns/P-01-hollow-wall-full-thickness.md), [`patterns/P-02-flat-slab-and-plinth.md`](patterns/P-02-flat-slab-and-plinth.md), [`patterns/P-03-oblique-exterior-glass-facade.md`](patterns/P-03-oblique-exterior-glass-facade.md), [`patterns/P-04-stairs-and-railings-modular.md`](patterns/P-04-stairs-and-railings-modular.md), [`patterns/P-05-missing-mesh-and-cap-ownership.md`](patterns/P-05-missing-mesh-and-cap-ownership.md)
  - Campus Floor Ledger: [`buildings/CAMPUS-INDEX.md`](buildings/CAMPUS-INDEX.md)

## Outputs
- Indexed knowledge shelves ingested by [`../../tools/v3_engine/06_ledger/CONTEXT.md`](../../tools/v3_engine/06_ledger/CONTEXT.md).

## Check
- Walk test [`../../tools/v3_engine/tests/test_icm_contracts.py`](../../tools/v3_engine/tests/test_icm_contracts.py) confirms every relative link resolves and every `CONTEXT.md` stays concise.
