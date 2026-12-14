---
name: unity-game-development
description: Use when developing Unity games via MCP or editor commands.
version: 1.0.0
author: Hermes Agent
---

# Unity Game Development (MCP & CLI)

## Architecture & Boundary
Unity automation is strictly divided into two execution lanes:
1. **Interactive Game Development (`unity` MCP):** Use for active scene hierarchy, GameObjects, transforms, components, serialized properties, materials, shader graphs, navmesh, physics, animations, screenshots, and in-editor C# evaluation (`unity_execute_code`). Powered by `anklebreaker-unity-mcp` connecting to the `com.anklebreaker.unity-mcp` Editor plugin.
2. **Headless Builds & Test Suites (`unity-cli`):** Use solely for `-batchmode -quit` automated builds, running NUnit test suites (`unity test`), and CI/CD pipelines. Do not use CLI for interactive scene editing when MCP is available.
3. **Post-Batchmode Visual Handoff (Standing User Preference):** After running headless `-batchmode -quit` asset imports or standalone player builds, do not leave the desktop closed when the user wants to see or verify the result. Launch the Unity Editor GUI on the active worktree (`Unity.exe -projectPath <worktree> -force-d3d11`), open the target gameplay scene via `unity_scene_open`, select/ping the updated asset in the Inspector via `unity_execute_code`, and launch the built standalone executable so the applied changes are immediately visible on screen.
4. **Batching Asset Imports in Headless Runs:** Calling `AssetDatabase.ImportAsset` + `TextureImporter.SaveAndReimport()` inside a per-texture loop triggers two full Asset Pipeline Refresh scans (~3–4s) per texture and times out on large batches. Pre-stage all texture files on disk first, run a single `AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport)`, and only call `SaveAndReimport()` when importer settings (`textureCompression`, `maxTextureSize`, `mipmapEnabled`, `wrapMode`, `npotScale`) actually differ from target values.

## Connection & Instance Discovery

### 1. Discover Running Instances
Running Unity Editor instances register in `$LOCALAPPDATA/UnityMCP/instances.json` (Windows) or `~/.local/share/UnityMCP/instances.json` (Linux/macOS).
```python
# List open instances
mcp__unity__unity_list_instances(refresh=True)
```
Default port is typically `7890` (allocated from range 7890–7900).

### 2. Select Instance & Parallel Safety
When multiple editors or agent sessions run concurrently, always select the project instance and pass the explicit `port` on every subsequent tool call:
```python
mcp__unity__unity_select_instance(port=7890, projectName="ProjectName")
# For parallel safety, supply port on every call:
mcp__unity__unity_editor_ping(port=7890)
mcp__unity__unity_execute_code(code='return "ok";', port=7890)
```

## Common Pitfalls & Workarounds

### 1. Claude.ai (Web) vs Claude Desktop / Claude Code
- **Symptom:** User attempts to add `http://127.0.0.1:7890` into Claude.ai Web ("Add custom connector") and gets `URL must start with https://`.
- **Cause:** Claude.ai Web only connects to public, remote HTTPS servers. Local stdio/HTTP servers cannot be added directly to the browser UI without an external HTTPS tunnel.
- **Fix:** Direct the user to **Claude Desktop** (`%APPDATA%\Claude\claude_desktop_config.json`) or **Claude Code** (`.mcp.json`). They run locally as stdio processes via `npx -y anklebreaker-unity-mcp@latest` with full local network and filesystem access.
- **Multi-Agent Configurations:**
  - **Claude Desktop (`claude_desktop_config.json`):**
    ```json
    "unity": {
      "command": "npx",
      "args": ["-y", "anklebreaker-unity-mcp@latest"],
      "env": { "UNITY_HUB_PATH": "D:\\SOFTWARE\\UNITY\\Unity Hub\\Unity Hub.exe" }
    }
    ```
  - **OpenAI Codex (`~/.codex/config.toml`):**
    ```toml
    [mcp_servers.unity]
    command = "npx"
    args = ["-y", "anklebreaker-unity-mcp@latest"]
    startup_timeout_sec = 120
    ```
  - **Hermes Agent (`~/.hermes/config.yaml`):**
    ```bash
    hermes mcp add unity --command npx --args -y anklebreaker-unity-mcp@latest
    ```

### 2. Editor Window Unfocused / Background Pause
- **Symptom:** Unity MCP commands time out (`Timeout waiting for Unity main thread after 30s`) or external edits to `manifest.json` / scripts do not trigger compilation.
- **Cause:** Unity Editor pauses its main update loop when unfocused unless "Run In Background" is active.
- **Fix:** Focus the Unity Editor window from the terminal to pump the main thread or trigger an asset refresh:
  ```powershell
  # Windows PowerShell
  $wshell = New-Object -ComObject WScript.Shell; $wshell.AppActivate("Unity"); Start-Sleep -Milliseconds 300; $wshell.SendKeys("^r")
  ```

### 3. Unity Hub ENOENT Error
- **Symptom:** `unity_hub_*` tools fail with `spawn C:\Program Files\Unity Hub\Unity Hub.exe ENOENT`.
- **Cause:** Unity Hub is installed on a non-default drive (e.g. `D:\SOFTWARE\UNITY\Unity Hub\Unity Hub.exe`).
- **Fix:** Set the `UNITY_HUB_PATH` environment variable in the agent MCP configuration or environment:
  ```json
  "env": {
    "UNITY_HUB_PATH": "D:\\SOFTWARE\\UNITY\\Unity Hub\\Unity Hub.exe"
  }
  ```

### 4. Opening Unity Package Manager & Triggering Package Imports
To open the Package Manager window (e.g. to download owned Asset Store packages from "My Assets"):
```csharp
// Execute via unity_execute_code:
UnityEditor.PackageManager.UI.Window.Open("");
return "Opened Package Manager";
```
Then activate the window with `AppActivate("Unity")`.

### 5. Tracking Asset Store Downloads & Triggering Import Dialog
Asset Store downloads write temporary streams (`.<PackageName>-content__<id>.tmp`) to:
`%APPDATA%\Unity\Asset Store-5.x\<Vendor>\<Category>\` (Windows)
When finished, Unity finalizes the file into `<PackageName>.unitypackage`.

Once finalized, the interactive import dialog can be triggered programmatically via `unity_execute_code`:
```csharp
string pkgPath = System.IO.Path.Combine(
    System.Environment.GetFolderPath(System.Environment.SpecialFolder.ApplicationData),
    @"Unity\Asset Store-5.x\Vendor\Category\PackageName.unitypackage"
);
if (System.IO.File.Exists(pkgPath)) {
    UnityEditor.AssetDatabase.ImportPackage(pkgPath, interactive: true);
    return "Triggered ImportPackage dialog";
}
return "Package not found";
```
Always pair this with `AppActivate("Unity")` so the user is immediately presented with the package component checklist.

## 6. Importing CAD & Architectural Meshes (SketchUp, BIM)
- **Multi-Repo Pipeline Rule (Strict Boundary):** The Unity game repository (`03-Corllenium-UC-Game`) is strictly an asset consumer. Never attempt to repair CAD meshes, strip interior faces, or flip inverted normals inside Unity. Mesh fixes belong in `05-Corllenium-UC-Building-Repair-Engine` (Embree raycaster + Delaunay engine). Master 3D Blender modeling belongs in `06-Environment-Authoring`. Unity only imports finalized `.fixed.obj` and `.fbx` models.
- **Pitfall with Black-Box Repair:** Never run standard watertight mesh repair tools (Blender `select_interior_faces`, Make Manifold, Remesh, Decimate) on architectural CAD models (e.g. SketchUp exports). Architectural models consist of open, non-manifold sheets; volume-based tools delete up to 80%+ of valid geometry and ruin UV coordinates.
- **Double-Sided Shader Pitfall (`_Cull = 0`):** Setting materials to double-sided hides flipped normals during modeling but doubles fragment shading cost and breaks PBR lighting. Invert back-facing geometry explicitly rather than relying on double-sided materials for production.
- **Visual Guard Validation:** Always validate geometry modifications with multi-angle orthographic renders (orthographic camera diffs) to guarantee zero visual pixel regression.
- **Reference Guide:** See `references/cad-mesh-import-repair.md` for the complete CAD repair pipeline, tolerances, and ray-casting visibility rules.

## 7. Version Control & Multi-Agent Workflows (GitFlow & Scene Modularization)
- **Git vs. Unity Version Control (Plastic SCM / Gluon):** Never run both version control systems simultaneously on the same root directory. Use Git + Git LFS as the primary codebase and pipeline authority; configure `UnityYAMLMerge` in `.gitconfig` and lockable rules in `.gitattributes`.
- **Parallel Subagent Scene Safety:** Never assign multiple subagents to edit the same monolithic `.unity` scene file concurrently. Decompose scenes into modular Prefab Variants or Subscenes before delegating, and isolate each subagent inside a dedicated Git worktree (`git worktree add .worktrees/feature-<id>`).
- **Unity Log Context Flood Protection:** Unity Editor and test logs frequently exceed 15MB+. Never allow agents to read raw full logs into context. Always filter via regex (`grep -E "Exception|Error|Build"`) or process output through context sandboxing.
- **Reference Guide:** See `references/version-control-and-agent-delegation.md` for the complete `.gitattributes` configuration, GitFlow setup, and worktree lifecycle scripts.

## 8. Game HUD, Indoor Wayfinding & Modal Input Gating
- **Modal Input Gating Pitfall:** Never allow on-screen touch controls (virtual joysticks, D-pads) to check device presence in isolation. When full-screen modal overlays (indoor maps, menus, inventories) open, virtual sticks will leak over UI buttons and block interaction. Bind touch overlay visibility directly to the modal UI state (`!modalManager.IsOpen && hasTouchscreen`).
- **Indoor Wayfinding Architecture (Planning vs Live):** Decouple map planning (Page 5: full-bleed canvas, route search, 2D/3D cutaway view) from live guidance (Page 6: minimal HUD, in-world glowing ribbon, arrival detector). 2D and 3D map views must share underlying graph state and never reset active route or origin/destination selections on toggle.
- **Elevation Rail over Button Grids:** Replace 3x4 or multi-row floor button grids with a vertical elevation rail on the viewport edge. The rail physically mirrors building elevation and displays You-Are-Here dots and destination pins simultaneously.
- **Reference Guide:** See `references/indoor-map-and-hud-architecture.md` for the complete indoor map and HUD architecture pattern.


