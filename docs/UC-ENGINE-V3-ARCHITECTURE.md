# UC Building Repair Engine V3 — System Architecture (`05`)

> **Interactive Visual Diagram:** Open [`UC-ENGINE-V3-ARCHITECTURE.html`](file:///D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/docs/UC-ENGINE-V3-ARCHITECTURE.html) in any browser.  
> **Strict Repo Ownership:** 100% self-contained inside `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine`.

## Architecture Overview

```mermaid
flowchart TD
    UI["UC Engine V3 Studio (05/desktop/)<br/>Electron + Three.js 3D Pins + QA Slider"] <--> API["FastAPI Local Backend (05/api/routers/v3_engine.py :8055)"]
    N8N["n8n Automation Bus (05/n8n/uc-engine-v3-repair-loop.json)<br/>Schedule/Webhook · 0-Token Lock/Pause Poll · Human Approval Wait"] <--> API
    N8N --> AG["5 Specialized AI Agents (05/.agents/agents/)<br/>triager · geometry-fixer · pbr-uv · visual-qa · orchestrator"]
    API --> ICM["6-Stage ICM Engine V3 Core (05/tools/v3_engine/)<br/>01_triage -> 02_planar -> 03_corner -> 04_texture -> 05_visual_qa -> 06_ledger"]
    AG --> ICM
    ICM --> LOCK["Safety Zone: blender_lock.py · gate.yaml · Harness² Probes · Blender 5.1 (-b)"]
    LOCK --> MEM["Visual Defect Memory (uc_v3_defect_memory.sqlite)<br/>695 KB records + 195 d9594320 PNGs + Z:/PC-4-STORAGE pointers"]
    LOCK --> UNITY["Unity 6 URP Delivery (03)<br/>gltfpack v1.3 + Mesh Baker 3.40.2 (<= 2 draw calls)"]
```

## Directory Ownership Map (`05-Corllenium-UC-Building-Repair-Engine`)
- **`.venv/`** — Engine V3 Python runtime (`numpy`, `scipy`, `shapely`, `trimesh`, `manifold3d`, `mapbox_earcut`, `rtree`, `networkx`, `pymeshlab`, `cv2`, `PIL`, `skimage`, `fastapi`, `uvicorn`). Blender 5.1's embedded Python stays untouched.
- **`.agents/`** — 5 specialized agents (`agents/`), 14 synced skills (`skills/`), and local MCP config (`mcp_config.json` -> `rust-blender-mcp` + `loop-engineering`).
- **`plugin/`** — Antigravity `uc-building-repair` plugin, guardrails (`rules/AGENTS.md`), and hourly schedule sidecar (`sidecars/uc-repair-loop/sidecar.json`).
- **`n8n/`** — Importable n8n automation workflow (`uc-engine-v3-repair-loop.json`).
- **`tools/v3_engine/`** — ICM stages `01_triage/` through `06_ledger/` + `run_v3_floor_pilot.py`.
- **`api/` & `desktop/`** — FastAPI `/api/v3/*` router and Electron desktop shell.
- **`LOOP.md`, `STATE.md`, `gate.yaml`, `loop-budget.md`, `loop-run-log.md`** — Loop Engineering contracts and kill-switch (`loop-pause-all`).
