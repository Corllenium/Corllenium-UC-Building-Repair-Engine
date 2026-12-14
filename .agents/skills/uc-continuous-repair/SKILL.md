---
name: uc-continuous-repair
description: Master workflow skill for running bounded, Maker/Checker-verified UC campus building repair cycles using Engine V2, Blender 5.1 headless & rust-blender-mcp, single-owner lock, 11-gate validation, and visual PNG QA.
---

# `uc-continuous-repair` — Bounded UC Building Repair Loop

Use this skill whenever running a manual or scheduled UC Building Repair cycle in `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine`.

## Companion Skills & MCP Servers
- **Geometry & Engine V2:** `uc-repair-rules`, `architectural-mesh-fixing`, `uc-validate-floor`, `uc-floor-jev-audit`, `harness2`
- **Blender 5.1 & PBR:** `blender-core`, `blender-mcp` (`EL4CTEO/rust-blender-mcp` v0.5.5), `blender-pbr-materials`, `blender-asset-qa`
- **Loop Discipline:** `loop-engineering`, `minimal-fix`, `loop-verifier`

## 6-Stage Repair Cycle (1 Defect Per Run)

### Stage 1: Kill-Switch & Single-Owner Lock Check
1. Read `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/LOOP.md` and `STATE.md`.
2. If `STATE.md` contains `loop-pause-all: true` (or active kill-switch marker), **stop immediately** and report paused state.
3. Check the Blender lock and running GUI processes:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:/PROJECTS/01-Corllenium-Agent-Hub/bin/python-d.ps1 D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/tools/v2_error_handlers/blender_lock.py --status
   ```
   If locked or a concurrent GUI session holds the target `.blend`, **stop immediately** and log a skipped cycle.

### Stage 2: Triage Next Queued Defect (`uc-defect-triager`)
- Select the top `queued` or `in_progress` ticket in `STATE.md`.
- If exact `(x, y, z)` coordinates, objects, or material slots are missing, dispatch `uc-defect-triager` (read-only) to inspect the latest candidate `.blend` or live `rust-blender-mcp` viewport and enrich the ticket.

### Stage 3: Surgical Fix (`uc-geometry-fixer` or `uc-pbr-uv-specialist`)
- Acquire lock (`blender_lock.py --acquire --owner <agent>`).
- Edit **only** inside the active feature worktree (`D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/.worktrees/feat-solid-wall-groups-20261125`).
- Run the headless Blender 5.1 rebuild with D: runtime env vars (`TEMP`, `TMP`, `TMPDIR`, `PYTHONPYCACHEPREFIX` under `D:/SOFTWARE/AI TOOLS SETUP/python-runtime`).
- Release lock (`blender_lock.py --release`) as soon as the build completes.

### Stage 4: Independent Verification (`uc-visual-qa-verifier`)
- Dispatch `uc-visual-qa-verifier` (never the Maker) to verify:
  - `bin/loop-eng.ps1 gate check --gate-file D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/gate.yaml --json` exits `0`.
  - Before/after triangle counts confirm zero unintended deletions (trusses, louvers, stairs, Item 8 bridges, original ground).
  - `mesh.validate() == False`, `has_sharp_attr == 0`, packed images intact, and 11-gate `facade_integrity.py` / `harness2` Edit-Mode Hard-Probes PASS (when Engine V2 geometry changed).
  - Close-up before/after shaded + `0.008 m` wireframe PNGs rendered at the defect's `(x, y, z)` and visually inspected via `read_file`.

### Stage 5: Commit & Escalate Policy
- **On `PASS`:** Commit inside the feature worktree (`feat/solid-wall-groups-20261125`) — **never merge to `main`** without owner sign-off.
- **On `FAIL`:** Allow at most **1 retry**. On second `FAIL`, mark ticket `needs_owner_review` in `STATE.md` with the evidence PNG paths and stop.

### Stage 6: Remember & Report
- Update `STATE.md` and append a concise entry to `loop-run-log.md`.
- Push status to the live roadmap board via `D:/PROJECTS/01-Corllenium-Agent-Hub/bin/report-work.ps1`.
