# Windows Storage Hotspots Reference

Diagnostic paths, growth mechanisms, and safe remediation commands for common Windows storage bloat.

## 1. Package Caches & Virtualized Runtimes

| Target | Path | Growth Mechanism | Cleanup Command |
| :--- | :--- | :--- | :--- |
| **MSIX Migration Staging (`.premove`)** | `AppData\Local\Packages\<Package>\LocalCache\Roaming\<App>.premove` | Relocated stores (e.g. Claude VM bundle) kept as pre-removal rollback backups | Check target volume file count/size equality, then execute `cmd /c rmdir /s /q "<path>"` to free 10+ GB cleanly without command timeout |
| **Abandoned System UV Cache** | `AppData\Local\uv\cache` | Lingering wheel cache on C: after `UV_CACHE_DIR` was permanently redirected to a secondary drive (e.g. D:) | Delete folder on C: (`Remove-Item -Recurse -Force AppData\Local\uv`) since active UV instances use the redirected directory |
| **MSIX Container Hermes Shadow** | `AppData\Local\Packages\Claude_*\LocalCache\Local\hermes` | Tools run inside Claude's container shadow an entire duplicate 13+ GB installation of Hermes on C: | Purge via `cmd /c rmdir /s /q "<path>"` and immediately create an NTFS directory junction (`cmd /c mklink /J "<path>" "C:\LLM-LINK\hermes-home"`) to avoid re-duplicating onto C: |
| **MSIX Claude UV Cache** | `AppData\Local\Packages\Claude_*\LocalCache\Local\uv\cache` | Subagents and python tools run inside Claude MSIX container | Relocate to `D:\SOFTWARE\CLAUDE DATA\uv` via robocopy (`/NFL /NDL /NJH /NJS /R:0 /W:0 /MT:8`), link with `mklink /J`, and set persistent `UV_CACHE_DIR` env var |
| **MSIX Codex UV Shadow** | `AppData\Local\Packages\OpenAI.Codex_*\LocalCache\Local\uv` | Windows Store Codex app creates a separate 5+ GB virtualized copy of `uv` on C: | Purge via `cmd /c rmdir /s /q "<path>"` and immediately link with `cmd /c mklink /J "<path>" "D:\SOFTWARE\CLAUDE DATA\uv"` |
| **Codex Runtime Staging** | `~/.cache/codex-runtimes` | Retains `.previous-<UUID>` runtime backups and `codex-runtime-install-*` staging directories (~1.5 GB) | Delete `.previous-*` and `codex-runtime-install-*` directories while leaving active `codex-primary-runtime` intact |
| **Orphaned Nested Docker VHDX Disks** | `D:\SOFTWARE\DOCKER\...\disk\docker_data.vhdx` | Changing Docker Desktop's `CustomWslDistroDir` nests `DockerDesktopWSL\DockerDesktopWSL`, leaving 10–25+ GB old `.vhdx` files in parent folders | Verify active path via `%APPDATA%\Docker\settings-store.json` (`CustomWslDistroDir`) and `HKCU\Software\Microsoft\Windows\CurrentVersion\Lxss` (`BasePath`), then delete older unreferenced `.vhdx` files |
| **MSIX Claude NPM Cache** | `AppData\Local\Packages\Claude_*\LocalCache\Local\npm-cache` | NPM packages fetched by tools inside sandbox | `rm -rf "AppData/Local/Packages/Claude_*/LocalCache/Local/npm-cache"` |
| **System UV Cache** | `AppData\Local\uv\cache` | Wheels downloaded by local UV / python environments | `uv cache clean` (redirect permanently to D: via `[Environment]::SetEnvironmentVariable('UV_CACHE_DIR', 'D:\...', 'User')`) |
| **System NPM Cache** | `AppData\Local\npm-cache` | Global npm cache and `_npx` standalone tool installs | `npm cache clean --force` + prune stale subdirectories in `AppData\Local\npm-cache\_npx` |
| **System PIP Cache** | `AppData\Local\pip\cache` | Pip wheel download cache | `python -m pip cache purge` |
| **Gradle Cache** | `~/.gradle/caches` | Android / Java Gradle dependency versions | `rm -rf ~/.gradle/caches` |
| **Bun Cache** | `~/.bun/install/cache` | Bun global package cache | `bun pm cache rm` |

## 2. Logs, Dumps & Temp Files

| Target | Path | Growth Mechanism | Remediation |
| :--- | :--- | :--- | :--- |
| **Chaos V-Ray Swarm Logs** | `C:\ProgramData\Chaos\V-Ray\Swarm 2\logs` | Unbounded 500 MB log rotations (`swarm.*.log`) | Stop 'swarm' service, purge logs via elevated PowerShell script (`Start-Process powershell -Verb RunAs`), then execute uninstaller |
| **WSL Crash Dumps** | `AppData\Local\Temp\wsl-crashes` | Core dumps from terminated or crashing WSL2 distros | Safe to delete content |
| **Orphaned Swap VHDX** | `AppData\Local\Temp\<GUID>\swap.vhdx` | Residual virtual machine swap disks | Verify no VM running, delete `.vhdx` |
| **Blender Buffers** | `AppData\Local\Temp\copybuffer.blend` | Blender clipboard and quit autosaves | Safe to delete |
| **SketchUp Temp Models** | `AppData\Local\Temp\*.skp`, `*.tmp` | Temporary export models and crash recovery files | Safe to delete after confirming work saved |
| **SketchUp Working Copies** | `AppData\Local\SketchUp\SketchUp 2026\SketchUp\working` | Autosaved working campus models | Move to secondary drive archive |

## 3. Leftover Installers & Bloatware

| Target | Path | Growth Mechanism | Remediation |
| :--- | :--- | :--- | :--- |
| **Downloaded Installations** | `AppData\Local\Downloaded Installations` | Staged `.msi` installers (e.g. SketchUp) | Safe to delete entire folder |
| **Ollama Update Staging** | `AppData\Local\Ollama\updates_v2` | Cached `OllamaSetup.exe` installers | Safe to delete updater directory |
| **Roblox Versions & Downloads** | `AppData\Local\Roblox\Versions`, `AppData\Local\Roblox\Downloads` | Retains all historical player builds indefinitely and leaves downloaded update archives | Check `(Get-Process *Roblox*).Path` to preserve active running build. Distinguish Player (`RobloxPlayerBeta.exe` ~335 MB) from Studio (`RobloxStudioBeta.exe` ~840 MB). Delete older duplicate Player builds, stale `RobloxStudioInstaller.exe`, and purge `Downloads/` directory |
| **Chrome Gemini Nano** | `AppData\Local\Google\Chrome\User Data\OptGuideOnDeviceModel` | Chrome built-in on-device AI model weights (`weights.bin` ~4 GB) | Delete model directory or disable in `chrome://flags` |
| **Lenovo AI Now / PFMService** | `C:\Program Files\Lenovo\Lenovo.PFMService\app\modelService` | Bundled local GGUF models (`Llama3_sft-*.gguf` ~4 GB) and runtime DLLs (~6.7 GB total) | Uninstall via `Lenovo AI Now 1.3` in Settings/appwiz.cpl |
| **Lenovo Factory Drivers** | `C:\Drivers` | Pre-extracted OEM installer media (not active drivers) | Move to `D:\BACKUPS\Drivers` |
