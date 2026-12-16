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

## Engine V3 Option A — Pure Blender 5.1 Zero-Error Solid Rebuild Pipeline (`tools/v3_engine/solid_rebuilder/`)

All 4 authoring & verification stages run **100% Pure Blender 5.1 + MESHmachine `0.21.1` + Embree 26-View** (ZERO Sculta in Stages 2–4, ZERO `bmesh.ops.dissolve_limit`, ZERO `.glb` authoring roundtrips, ZERO mutation of read-only `04-Corllenium-Building-Model-Repair` sources):

1. **Stage 1 (`blueprint_extractor.py`)** — Extracts deterministic architectural blueprints (Z-bands, snapped straight/oblique walls & slabs, doorway/window openings, column prisms, stair flights, Wavefront `.mtl` material slots & texture paths) from read-only source meshes.
2. **Stage 2 (`blender_solid_gen.py` + `manifold_planar_remesh.py`)** — Reconstructs `2 mm`-snapped watertight architectural prisms in headless Blender 5.1 `--factory-startup`, runs native C++ `BOOLEAN` `UNION` (`solver='MANIFOLD'`, `material_mode='TRANSFER'`), cancels opposite-facing touching faces via 2D CDT symmetric difference (`flicker=0`), resolves all T-junctions conformally (`cracks_or_tjunctions=0`), remeshes planar regions with 2D CDT + local `0.34 m` corridor Steiner refinement + strict convex-quad pairing (`needle_slivers=0`, `concave_faces=0`, `max_fv<=4`), and dissolves all redundant coplanar same-material edges atomically (`coplanar_same_mat_edges=0`).
3. **Stage 3 (`blender_quad_uv_transfer.py`)** — Applies origin-independent world-scale planar UVs (`0` inverted UVs), material-boundary & dihedral sharp edges (`25 deg`), flat shading, MESHmachine `0.21.1` attribute/normal finalization, and packs all referenced PNG textures into the native `.blend`.
4. **Stage 4 (`verify_zero_error.py`)** — Independent Maker != Checker verifier checking all **15/15 hard gates** (`open_edges=0`, `non_manifold=0`, `cracks_or_tjunctions=0`, `needle_slivers=0`, `coplanar_same_mat_edges=0`, `concave_faces=0`, `max_fv<=4`, `flicker=0`, `reversed_normals=0`, `buried_cavity_trash=0`, `area_ratio>=0.998`, `max_bbox_delta_m<=0.02`, `mesh_validate_clean=true`, `packed_images_intact=true`, `guard26_passed=true`) + **Embree 26-View visual parity** + **8-View Backface-Culled Workbench QA PNGs**.
5. **Unified Runner (`run_floor_v3.py`)** — Runs Stages 1 -> 2 -> 3 -> 4 in one command (`python -m tools.v3_engine.solid_rebuilder.run_floor_v3 --source-obj ... --out-dir ... --qa-views 8 [--export-glb]`). Optional `--export-glb` performs a strictly one-way consumer Y-UP `.glb` export AFTER Stage 4 for the Corllenium Siege Planning Dashboard (`02`).

## Directory Ownership Map (`05-Corllenium-UC-Building-Repair-Engine`)
- **`.venv/`** — Engine V3 Python runtime (`numpy`, `scipy`, `shapely`, `trimesh`, `manifold3d`, `mapbox_earcut`, `rtree`, `networkx`, `pymeshlab`, `cv2`, `PIL`, `skimage`, `fastapi`, `uvicorn`). Blender 5.1's embedded Python stays untouched.
- **`.agents/`** — 5 specialized agents (`agents/`), 14 synced skills (`skills/`), and local MCP config (`mcp_config.json` -> `rust-blender-mcp` + `loop-engineering`).
- **`plugin/`** — Antigravity `uc-building-repair` plugin, guardrails (`rules/AGENTS.md`), and hourly schedule sidecar (`sidecars/uc-repair-loop/sidecar.json`).
- **`n8n/`** — Importable n8n automation workflow (`uc-engine-v3-repair-loop.json`).
- **`tools/v3_engine/`** — ICM stages `01_triage/` through `06_ledger/` + `run_v3_floor_pilot.py`.
- **`api/` & `desktop/`** — FastAPI `/api/v3/*` router and Electron desktop shell.
- **`LOOP.md`, `STATE.md`, `gate.yaml`, `loop-budget.md`, `loop-run-log.md`** — Loop Engineering contracts and kill-switch (`loop-pause-all`).
