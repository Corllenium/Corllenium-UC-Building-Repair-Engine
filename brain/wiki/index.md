# UC Engine V3 Second Brain — Master Wiki Index (`05/brain/wiki/`)

> Karpathy-style interlinked Markdown knowledge base for `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine`.
> Every specialized agent (`uc-defect-triager`, `uc-geometry-fixer`, `uc-pbr-uv-specialist`, `uc-visual-qa-verifier`, `uc-repair-orchestrator`) queries this wiki + `uc_v3_defect_memory.sqlite` before editing and appends verified lessons after every PASS/FAIL cycle.

## Core Wiki Sections
- **Engine V3 Master Agent Skill (`SKILL.md`):** [uc-engine-v3-repair](../../.agents/skills/uc-engine-v3-repair/SKILL.md)
- **ICM Wiki Contract:** [CONTEXT.md](CONTEXT.md) · **Engine V3 Pipeline Contract:** [tools/v3_engine/CONTEXT.md](../../tools/v3_engine/CONTEXT.md)
- **18-Error Master Playbook (`E01`..`E18`):** [V3-18-ERROR-MASTER-PLAYBOOK.md](defects/V3-18-ERROR-MASTER-PLAYBOOK.md)
- **Chunk RAG Micro-Playbooks (`P-01`..`P-05`):**
  - [P-01: Hollow Wall Full-Thickness Rebuild](patterns/P-01-hollow-wall-full-thickness.md)
  - [P-02: Flat Floor Slab & Plinth](patterns/P-02-flat-slab-and-plinth.md)
  - [P-03: Oblique Exterior Facade & Glass](patterns/P-03-oblique-exterior-glass-facade.md)
  - [P-04: Modular Stairs & Railings](patterns/P-04-stairs-and-railings-modular.md)
  - [P-05: Missing-Mesh Ownership & Zero Texture-Bleed](patterns/P-05-missing-mesh-and-cap-ownership.md)
- **Defect Classes (`V3-01`..`V3-08`):** [V3-CLASSES.md](defects/V3-CLASSES.md)
- **Campus Buildings (8 Buildings / 67 Floor Objects):** [CAMPUS-INDEX.md](buildings/CAMPUS-INDEX.md)
- **Harness² Contrastive Lessons (`V3-L01`..`V3-L10`):** [harness2-lessons.md](lessons/harness2-lessons.md)
- **Dual Postgres/SQLite Chunk RAG Router:** `../tools/v3_engine/06_ledger/chunk_rag_router.py`
- **Zero Texture-Bleed Floor & Color Grouper:** `../tools/v3_engine/solid_rebuilder/floor_component_grouper.py`
- **Visual Defect Memory SQLite:** `../tools/v3_engine/06_ledger/uc_v3_defect_memory.sqlite`
- **AST Code Graph:** `../graph/code_graph.json`
- **System Architecture:** `../../docs/UC-ENGINE-V3-ARCHITECTURE.html`

## Ground Rules for Updating This Wiki
1. Never store raw image binaries inside `05/brain/` — store verified file path pointers (`Z:/PC-4-STORAGE/...`, `.user_uploaded/...`, `D:/SOFTWARE/AI TOOLS SETUP/python-runtime/qa_renders/...`).
2. Every new Harness² failure or visual QA rejection appends a numbered contrastive lesson to `lessons/harness2-lessons.md`.
3. Every approved floor records its commit SHA, before/after metrics, and shaded SSIM in `buildings/CAMPUS-INDEX.md` and `floors_ledger.json`.
