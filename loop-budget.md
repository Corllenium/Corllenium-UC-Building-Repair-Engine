# Loop Budget — 05-Corllenium-UC-Building-Repair-Engine

> Daily limits and kill-switch guardrails for the UC Building Repair Continuous Loop (`uc-repair-loop`).

## Daily Limits

| Loop | Max runs/day | Max tokens/day | Max sub-agent spawns/run |
| :--- | :--- | :--- | :--- |
| Hourly UC Repair Cycle (`uc-repair-loop`) | 8 | 400k | 3 (`triager` + `maker` + `verifier`) |
| Proactive Interior V3 Defect Scan (`scan_v3_interior_defects`) | 2 | 120k | 1 (`uc-defect-triager`) |
| Visual QA Verification (`uc-visual-qa-verifier`) | 8 | 200k | 1 (isolated checker) |

## On Budget Exceed

1. Downgrade immediately to L1 report-only mode (no `.blend` writes, no code edits).
2. Append event to `loop-run-log.md`.
3. Report current usage vs cap to the owner.

## Alerts This Period

- None.

## Kill Switch

- Flag / label: `loop-pause-all`
- Active: `true` (paused while active session `d9594320` finishes committing `v1.4.10` / `ALL8 v2.0.11`)
