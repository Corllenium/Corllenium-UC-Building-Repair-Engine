# Engine V3 ICM Ledger (`06_ledger/`)

Stores read-only per-floor triage audits (`floor_audit_report.json`) and Harness² Propose–Probe–Compose before/after pilot records (`floors_ledger.json`).

- **Stage 01 (`01_triage/`)**: `scan_v3_interior_defects.py`
- **Stage 02 (`02_planar_cleaner/`)**: `v3_planar_line_cleaner.py`
- **Stage 03 (`03_corner_welder/`)**: `v3_plinth_corner_sealer.py`
- **Stage 04 (`04_texture_uv_auditor/`)**: `v3_texture_uv_audit.py`
- **Stage 05 (`05_visual_qa/`)**: `v3_visual_qa_runner.py`
- **Master Pilot Runner**: `../run_v3_floor_pilot.py`
