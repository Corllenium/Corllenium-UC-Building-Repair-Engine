---
name: blender-mcp
description: Live interactive Blender 5.1 viewport eyesight, typed scene/mesh/UV/material transactions, and multi-instance control over EL4CTEO/rust-blender-mcp (v0.5.5, bmcp_bridge.dll) with strict single-owner non-conflict rules.
---

# `blender-mcp` — Live Viewport & Typed Transactions (`EL4CTEO/rust-blender-mcp`)

Use **`EL4CTEO/rust-blender-mcp`** (`v0.5.5`) when inspecting or editing a live Blender 5.1 GUI scene interactively (26 typed tools with 1-step transactional undo, scene diff, auto-rollback, and viewport screenshots) instead of relying solely on headless `blender -b` scripts or slow raw-eval bridges.

## Installed Setup on This Machine
- **Runtime Package (D: drive)**: `D:\SOFTWARE\AI TOOLS SETUP\runtimes\rust-blender-mcp` (`@el4cteo/rust-blender-mcp` + `@el4cteo/rust-blender-mcp-win32-x64`)
- **MCP Binary**: `D:\SOFTWARE\AI TOOLS SETUP\runtimes\rust-blender-mcp\node_modules\@el4cteo\rust-blender-mcp-win32-x64\bin\rust-blender-mcp.exe`
- **Native Bridge**: `bmcp_bridge.dll` (`rust-blender-mcp doctor` -> `[ ok ] Blender 5.1.2`, extension installed, exec policy: `Guarded`)
- **Blender UI Tab**: Press **`N`** in 3D Viewport → **`MCP`** tab to view bridge status, active instance, and connected client.
- **Registrations**: `D:\SOFTWARE\CODEX DATA\config.toml` (`[mcp_servers.blender]`) and `C:\Users\Future26\.gemini\antigravity\mcp_config.json` (`"blender"`).
- **Backup Legacy Bridge (Kept on Disk Only)**: `D:\SOFTWARE\AI TOOLS SETUP\runtimes\codex-blender-mcp\Scripts\mcp-for-blender.exe` + Fix Monitor daemon (`blender_fix_monitor_addon.py`, TCP `127.0.0.1:9877`).

## Core Tool Groups (26 Typed Tools + Prompts/Resources)
- **See**: `scene` inspect, `look`, `measure`, docs check, resources (`blender://scene`, `blender://file`, `blender://instances`).
- **Build**: `object`, `modifier`, `mesh_edit`, `mesh_get`, `mesh_set`, `set`.
- **Shade**: `material`, `nodes`, `uv`, `bake`, `assets` (Poly Haven).
- **Animate / Render / Files**: `animate`, `stage`, `render`, `export`, `import`, `file`, `undo`, `session`.
- **Exec (Guarded)**: Python `bpy` fallback when typed tools cannot express a bulk operation (restrictable with `--exec off`).

Always inspect captured viewport / render PNGs directly via `read_file` so visual defects are judged with real eyesight.

## Strict Single-Owner Non-Conflict Law
1. **Never mix live GUI MCP and headless `blender -b` writes on the same `.blend` file**:
   - Close GUI Blender before running `blender -b` scripts that write/overwrite `.blend` files on disk.
   - Start GUI Blender **after** batch builds finish.
2. **One Exclusive Client per Blender Instance + Non-Conflicting Monitor Port**:
   - Never run two parallel subagents against the same live Blender instance (`higgsfield_blender` also connects on `:9876`).
   - Keep `blender_fix_monitor_addon.py` dedicated to TCP `127.0.0.1:9877`.
3. **Never touch `UC-ENVIRONMENT-MASTER.blend` unrequested**; work on reviewed feature-worktree `.blend` files and close/save cleanly when done.
