---
name: harness2
description: Use when running recursive agent optimization (Propose-Probe-Compose + persistent improvement harness) via D:/SOFTWARE/HARNESS2 or applying the mandatory Corllenium 3D Edit-Mode Hard-Probe Gate on Engine V2 / Blender repairs.
---

# Harness² Integration & Recursive Verification Protocol

Upstream framework: [google-research/harness2](https://github.com/google-research/harness2) installed at `D:/SOFTWARE/HARNESS2` with dedicated Python 3.12 virtualenv at `D:/SOFTWARE/AI TOOLS SETUP/python-runtime/harness2-venv` and Hub launcher `D:/PROJECTS/01-Corllenium-Agent-Hub/bin/harness2.ps1`.

## 1. Two Levels of Recursion

1. **Task-Level Recursion (`Propose -> Probe -> Compose`):**
   - **Propose:** Form candidate harness or repair changes across explicit hypotheses instead of blind retries.
   - **Probe:** Run deterministic, measurable probes directly against the actual output artifact (not intermediate proxies).
   - **Compose:** Keep only verified improvements grounded in observed contrastive probe evidence; reject any regression.
2. **Harnessing-Level Recursion (`Improvement Harness`):**
   - Persist durable, verified architectural rules and failure modes in `D:/PROJECTS/01-Corllenium-Agent-Hub/memory/harness2-improvement-harness.md` across the 8 editable harness components:
     1. System prompt
     2. Guardrails
     3. Memory
     4. Tool guidance
     5. Subagents
     6. Skills
     7. Scripts
     8. Plugins

## 2. Mandatory Corllenium 3D Edit-Mode Hard-Probe Gate

Before ANY repaired 3D building (`05` Engine V2 -> `04` staging -> `06` Blender `.blend` -> `02` dashboard) may be declared complete or deployed:

1. **RAW-Origin Rule:** Never reconstruct final architectural planar walls/roofs from pre-triangulated `.v2.obj` patch artifacts (`apply_pin_safe_exterior_seam_patch` or triangle-level clipping). Start from clean RAW Minecraft/SketchUp planar faces so zero spiderweb triangulation is baked into the 2D union.
2. **Auto-Fill Non-RAW Spurious Holes:** During 2D planar boolean union, compare every interior polygon hole against the RAW union on that same plane — any hole that was solid in RAW must be automatically filled solid so missing/buried face pruning never punches holes or spawns horizontal strip cuts across walls, ceilings, or floors.
3. **Required Automated Mesh Probes (measured directly on the final `clean_poly` / `.blend` output):**
   - `axis_aligned_diag_edges`: diagonal half-edges on axis-aligned architectural faces (must be `< 200` building-wide and `0` on major flat tower walls such as East Tower Wall `x=49.219`).
   - `non_raw_spurious_holes`: `0` holes punched where RAW was solid.
   - `buried_wall_cavity_faces`: `0` unreachable internal faces inside solid wall/column cavities.
   - `circular_pillar_uniformity`: `100%` of round pillars converted to smooth 32-segment mathematical cylinders (`use_smooth = True` on pillar sides in Blender, `0` mid-column horizontal rings/slivers).
4. **Blender Edit-Mode Wireframe Proof:** Render close-up Workbench Solid + Wireframe screenshots of every user-flagged region directly from the final `.blend` and visually inspect every PNG via `read_file`.

## 3. CLI Usage on Windows

- Launcher: `powershell -NoProfile -ExecutionPolicy Bypass -File D:/PROJECTS/01-Corllenium-Agent-Hub/bin/harness2.ps1 --help`
- Python module access (cross-platform core): `harness2.ps1 python -c "import harness2.core; ..."`
- **Windows Runtime Note:** `harness2.core.schedule` imports POSIX `fcntl` for file locking (`Operating System :: POSIX`), so multi-worker CLI benchmark sweeps (`harness2-demo`, `harness2 --bench ...`) require WSL2 / Linux, while the Python 3.12 package, `harness2.core` modules, and the Hub recursive workflow operate natively on Windows D:.
