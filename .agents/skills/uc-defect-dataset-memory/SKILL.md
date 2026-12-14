---
name: uc-defect-dataset-memory
description: Query and update the self-contained Engine V3 Second Brain (`05/brain/wiki/` + `05/tools/v3_engine/06_ledger/uc_v3_defect_memory.sqlite` + `05/brain/graph/code_graph.json`) across 695+ historical owner error screenshots, 195 d9594320 screenshots, and Z:/PC-4-STORAGE media pointers before and after any UC building repair.
---

# `uc-defect-dataset-memory` — Engine V3 Second Brain Skill

Use this skill at the start and end of every UC Building Repair cycle in `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine`.

## Second Brain Assets (Self-Contained in `05`)
1. **Visual Defect SQLite DB:** `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/tools/v3_engine/06_ledger/uc_v3_defect_memory.sqlite`
2. **Karpathy LLM Wiki:** `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/brain/wiki/index.md`
3. **AST Code Graph:** `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/brain/graph/code_graph.json`

## Pre-Repair Protocol (Read Before Touching Code)
1. Read `brain/wiki/lessons/harness2-lessons.md` to confirm zero regression against known failure modes.
2. Query `uc_v3_defect_memory.sqlite` by defect class (`V3-01`..`V3-08`) or floor name (or match an incoming screenshot's OpenCV perceptual hash) to retrieve proven fixes and past failed attempts:
   ```powershell
   D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\.venv\Scripts\python.exe D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\tools\v3_engine\06_ledger\ingest_defect_dataset.py --query "plinth"
   ```
3. Check `brain/graph/code_graph.json` to inspect symbol dependencies before modifying `engine/` or `tools/v3_engine/`.

## Post-Repair Protocol (Self-Training After Visual QA)
1. On **PASS** or **FAIL**, record the floor, defect class, before/after PNG paths, shaded SSIM, and outcome into `uc_v3_defect_memory.sqlite` (`v3_lessons` / `v3_runs` tables).
2. On **FAIL**, append a concise contrastive lesson to `brain/wiki/lessons/harness2-lessons.md` so no subsequent agent repeats the mistake.
3. Never copy heavy image files onto `C:` — store only verified path pointers and 64-bit OpenCV perceptual hashes.
