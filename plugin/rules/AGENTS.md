# UC Building Repair Plugin — Always-On Guardrails

These rules apply whenever working with the **UC Building Repair Suite** (`uc-repair-orchestrator`, `uc-defect-triager`, `uc-geometry-fixer`, `uc-pbr-uv-specialist`, `uc-visual-qa-verifier`) across `05-Corllenium-UC-Building-Repair-Engine` and `06-Environment-Authoring`.

1. **Strict Single-Owner Blender Non-Conflict Law:**
   - Never run headless `blender -b` builds that write `.blend` files while live GUI Blender (`rust-blender-mcp` / `:9876`) has the same `.blend` open, and never run two repair loops concurrently.
   - Always check and acquire the cross-process lock via `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/tools/v2_error_handlers/blender_lock.py` before any headless write.
2. **D: Drive Python Runtime Law:**
   - Pin `TEMP`, `TMP`, `TMPDIR`, `PIP_CACHE_DIR`, `UV_CACHE_DIR`, and `PYTHONPYCACHEPREFIX` to `D:/SOFTWARE/AI TOOLS SETUP/python-runtime` for every Python and Blender 5.1 invocation.
3. **Zero-Regression & Nothing-Visible-Deleted Law (`uc-repair-rules` §1–13):**
   - Never run blanket micro-island deletions (protects steel trusses, louvers, stairs, and Item 8 bridges).
   - Never overwrite original ground textures or `littletiles_*` exterior facades unless explicitly specified by a triaged defect ticket.
   - Never mutate `UC-ENVIRONMENT-MASTER.blend`, `CHECKPOINT-17`, or `engine/guard/**`.
4. **Maker / Checker Separation & Eyesight Proof:**
   - The agent that writes a fix (`uc-geometry-fixer` or `uc-pbr-uv-specialist`) may never self-approve.
   - `uc-visual-qa-verifier` must inspect every rendered before/after PNG via `read_file` and verify before/after triangle counts + `mesh.validate() == False` before marking any ticket `done`.
5. **Kill-Switch Respect (`loop-pause-all`):**
   - If `loop-pause-all` is present in `D:/PROJECTS/05-Corllenium-UC-Building-Repair-Engine/STATE.md`, all scheduled and autonomous repair cycles must halt immediately without modifying files.
