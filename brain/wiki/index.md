# UC Engine V3 Second Brain — Master Wiki Index (`05/brain/wiki/`)

> Karpathy-style interlinked Markdown knowledge base for `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine`.
> Every specialized agent (`uc-defect-triager`, `uc-geometry-fixer`, `uc-pbr-uv-specialist`, `uc-visual-qa-verifier`, `uc-repair-orchestrator`) queries this wiki + `uc_v3_defect_memory.sqlite` before editing and appends verified lessons after every PASS/FAIL cycle.

## Core Wiki Sections
- **Defect Classes (`V3-01`..`V3-08`):** [V3-CLASSES.md](defects/V3-CLASSES.md)
- **Campus Buildings (8 Buildings / 67 Floor Objects):** [CAMPUS-INDEX.md](buildings/CAMPUS-INDEX.md)
- **Harness² Contrastive Lessons (Never Repeat Regressions):** [harness2-lessons.md](lessons/harness2-lessons.md)
- **Visual Defect Memory SQLite:** `../tools/v3_engine/06_ledger/uc_v3_defect_memory.sqlite`
- **AST Code Graph:** `../graph/code_graph.json`
- **System Architecture:** `../../docs/UC-ENGINE-V3-ARCHITECTURE.html`

## Ground Rules for Updating This Wiki
1. Never store raw image binaries inside `05/brain/` — store verified file path pointers (`Z:/PC-4-STORAGE/...`, `.user_uploaded/...`, `D:/SOFTWARE/AI TOOLS SETUP/python-runtime/qa_renders/...`).
2. Every new Harness² failure or visual QA rejection appends a numbered contrastive lesson to `lessons/harness2-lessons.md`.
3. Every approved floor records its commit SHA, before/after metrics, and shaded SSIM in `buildings/CAMPUS-INDEX.md` and `floors_ledger.json`.
