---
name: windows-disk-cleanup
description: Use when auditing Windows storage or tiering to NAS/drives.
version: 1.1.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [windows, storage, disk-cleanup, nas, smb, sqlite]
    related_skills: [hermes-agent, claude-code]
---

# Windows Disk Cleanup & Storage Audit

## When to Use

Use when `C:\` or local drives run low on space, when auditing Windows storage bloat (MSIX containers, package caches, logs), or when tiering cold agent data and SQLite backups to secondary drives or NAS/SMB shares.

Procedure for diagnosing full Windows drives (typically `C:\`), identifying hidden storage consumers, and categorizing targets into safe purges vs. secondary-drive transfers.

## 1. Quick Volume & Top-Level Triage

Run initial disk usage checks across mounted filesystems:

```bash
df -h /c /d
```

Check top-level root directories on `C:\` using Python with `os.scandir(follow_symlinks=False)` to avoid symlink loops and permission halts:

```python
import os
for item in os.listdir("C:/"):
    p = os.path.join("C:/", item)
    if item in ["System Volume Information", "$Recycle.Bin", "Recovery"] or os.path.islink(p):
        continue
    # measure size using os.scandir
```

Check pagefile and virtual memory configuration:
- Check if `pagefile.sys` is on `C:\` or already moved to a secondary drive (`D:\pagefile.sys`).
- Query via PowerShell: `Get-CimInstance Win32_PageFileUsage`.

## 2. High-Yield Target Audit

Do not scan the entire filesystem recursively; target the known primary bloat vectors in order:

### A. MSIX App Package Virtualization (`AppData\Local\Packages`)
Packaged Windows Store / MSIX apps (e.g., Claude Desktop, Teams) isolate file writes inside:
`C:\Users\<User>\AppData\Local\Packages\<PackageName>\LocalCache`
- Inspect `LocalCache\Local` and `LocalCache\Roaming` for runaway package caches (`uv`, `pip`, `npm-cache`, `Unity\Asset Store-5.x`).
- Agents running inside containerized desktop apps often download multi-gigabyte wheels (e.g. PyTorch) into virtualized `uv/cache`.
- Check `LocalCache\Roaming` for uncommitted `.premove` staging copies left from store migrations (e.g. `Claude.premove` holding duplicate 9+ GB `claudevm.bundle` virtual machines). Verify the target store on the secondary volume, then commit deletion.

### B. User Application Temp & Crash Dumps (`AppData\Local\Temp`)
- WSL crash dumps (`wsl-crashes`), agent scratch files, and orphaned `.vhdx` swap files.
- 3D/CAD application working dumps (e.g., Blender `copybuffer.blend`, SketchUp `.skp`/`.tmp` recovery files).

### C. Package Manager & Runtime Caches
- User root caches: `~/.gradle/caches`, `~/.cache` (`puppeteer`, `codex-runtimes`), `~/.bun/install`.
- AppData caches: `AppData\Local\uv\cache`, `AppData\Local\npm-cache`, `AppData\Local\pip\cache`.

### D. 3rd-Party Daemon & Background Service Logs (`C:\ProgramData`)
- Inspect vendor folders in `C:\ProgramData` (e.g. rendering engines, database servers, background sync tools).
- Look for rolled log files hoarding disk space (e.g. 500 MB `.log` rotations left unpurged).

### E. Leftover Installers & Update Staging
- `AppData\Local\Downloaded Installations`: Cached MSI installers left after software installation.
- `AppData\Local\<App>\updates*`: Old setup executables retained by auto-updaters (e.g. Ollama, Electron apps).
- `AppData\Local\Roblox\Versions`: Roblox leaves every historical client version folder permanently.
- `C:\Drivers`: On OEM laptops (Lenovo, Dell, HP), this is usually the factory driver extraction folder, not the active driver store (`C:\Windows\System32\DriverStore`).

### F. Browser On-Device AI Models
- `AppData\Local\Google\Chrome\User Data\OptGuideOnDeviceModel`: Chrome downloads local Gemini Nano model weights (`weights.bin` ~4 GB) automatically.

## 3. Storage Triage Classification

Detailed paths and remediation commands are cataloged in `references/windows-storage-hotspots.md`.

Always present findings to the user grouped into three distinct categories before taking destructive action:

1. **Safe Immediate Deletions:**
   - Rolled application logs in `ProgramData`.
   - Expired temporary files and crash dumps in `AppData\Local\Temp`.
   - Package manager download caches (`uv cache clean`, `npm cache clean --force`, Gradle caches).
   - Leftover installer staging directories (`Downloaded Installations`, updater `.exe` files).
   - Emptying `$Recycle.Bin`.

2. **Transfers to Secondary Drive or NAS Share (e.g., `D:\`, `Z:\`):**
   - OEM driver setup folders (`C:\Drivers` -> `D:\BACKUPS\Drivers`).
   - Active working copies or auto-saves of large 3D/CAD assets.
   - Large game installations or asset libraries (relocate to local secondary drive and link via NTFS junction `mklink /J`).
   - Cold LLM/agent archives (`~/.claude/downloads`, `~/.claude-mem/logs` >14d, old observer transcripts, and zero-lock NVMe scratch SQLite snapshots via `shutil.copy2` after >=60m session idle — never `sqlite3.Connection.backup()` over SMB) tiered to NAS/SMB storage (see `references/nas-smb-tiering-and-weline-api.md`).

3. **Optional Uninstalls / Feature Disables:**
   - Pre-installed OEM AI bundles (e.g. Lenovo AI Now local GGUF models).
   - Chrome on-device AI models.

## Pitfalls & Rules

- **Unlinking NTFS directory junctions cleanly** — never use PowerShell `Remove-Item -Path "<JunctionPath>" -Force` to remove directory junctions; on many Windows builds PowerShell throws `NullReferenceException: Object reference not set to an instance of an object`. Use native `cmd /c rmdir "<JunctionPath>"` or `[System.IO.Directory]::Delete("<JunctionPath>")`, which safely unlinks the reparse point instantly without touching the junction target.
- **Prefer native `cmd /c rmdir /s /q` over Python `shutil.rmtree` for massive directory trees** — `shutil.rmtree` walking tens of thousands of files with Python `os.walk`/`os.chmod` permission resets frequently hits command timeouts (180s+) on Windows SSDs when clearing bloated package caches or virtualized shadows. Native `cmd /c rmdir /s /q` or PowerShell `[System.IO.Directory]::Delete($p, $true)` executes in seconds.
- **Replacing virtualized MSIX container shadows with live junctions to mass storage** — when packaged desktop apps (like Claude Desktop) virtualize large runtime folders (`hermes`, `installs`, `tools`, `Unity`), deleting the shadow folder is only temporary if the app re-creates it. Purge the heavy shadow directory and immediately replace it with an NTFS directory junction (`cmd /c mklink /J "<ShadowPath>" "<StoragePath>"`) so containerized tools read and write directly to the secondary volume without re-bloating C:.
- **Batch approved deletions into a single script to minimize approval friction** — destructive commands (`Remove-Item`, `rmdir`) trigger desktop safety confirmations. Do not fire them in separate serial tool calls; compose an approved batch script so the user confirms once rather than timing out on subsequent prompts.
- **Never execute Windows GUI uninstallers synchronously** — vendor uninstallers (e.g. `Lenovo AINow Uninstall.exe`) launch interactive GUI/UAC prompts that block the terminal until timeout. Never run them foreground without a validated silent flag (`/S`, `/VERYSILENT`, `/qn`). Launch asynchronously via `Start-Process` or direct the user to `appwiz.cpl` / `ms-settings:appsfeatures`.
- **Handling locked active log files with running services** — if a daemon service (e.g. `swarm`) is running, the active log file (`swarm.log`) is write-locked. Delete the un-locked archive logs (`*.1.log`...`*.10.log`) first, and truncate (`Clear-Content`) the active log rather than attempting hard removal.
- **Single-elevation UAC dispatch for background service uninstalls & ProgramData purge** — background services generate multi-gigabyte runtime logs in `ProgramData` owned by `SYSTEM`/`Administrators`. Standard uninstallers do not remove runtime logs, and deleting them individually fails with permission errors or triggers multiple user prompts. Write a self-contained `.ps1` script (Stop-Service -> Remove-Item logs -> Run uninstaller -> Remove residual folder) and dispatch once with `Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File <script.ps1>'`. The user confirms a single UAC prompt on screen and all steps execute elevated.
- **Relocating MSIX container caches across drives via Junctions** — to move heavy caches (such as Claude desktop's virtualized `uv\cache` or `Asset Store-5.x`) to a secondary drive (e.g. `D:\SOFTWARE\CLAUDE DATA\uv`):
  1. Use `robocopy "Source" "Target" /E /NFL /NDL /NJH /NJS /R:0 /W:0 /MT:8`. Always pass `/NFL /NDL /NJH /NJS` when copying cache trees with tens of thousands of files to avoid generating millions of characters of stdout that cause terminal buffer overruns and timeouts. Passing `/R:0 /W:0` prevents hanging on files locked by active processes.
  2. If the agent/parent app is running, active MCP servers (e.g. `*-mcp.exe`, `.pyd`, `.dll` files) will be locked by Windows. Prune unlocked bulk archives (`archive-v0`), leaving active binaries intact, or close the host app before removing the directory.
  3. Create an NTFS junction: `cmd /c mklink /J "C:\Source" "D:\Target"`. MSIX container virtualization transparently honors directory junctions across drive letters.
- **Permanently redirect UV package cache via environment variable (local NTFS only, never SMB)** — after migrating UV caches to a local secondary drive, set the persistent user environment variable:
  `[Environment]::SetEnvironmentVariable('UV_CACHE_DIR', 'D:\SOFTWARE\CLAUDE DATA\uv\cache', 'User')`
  Keep `uv\python` (managed interpreter binaries) and `UV_CACHE_DIR` on a local NTFS drive (`D:\`), never on an SMB network share (`Z:\`): loading Python `.dll`/`.pyd` files over SMB slows every tool invocation, and `uv` relies on NTFS hardlinks from the cache into virtualenvs (which cannot cross SMB mounts). To reclaim space on `D:\` without breaking active hardlinks, run `uv cache prune --force --cache-dir "D:\SOFTWARE\CLAUDE DATA\uv\cache"`.
- **Stage multi-thousand-file archives via native `tar.exe` on local NVMe scratch before streaming to SMB** — writing a `.tar` directly to an SMB path (`tarfile.open("Z:\\...", "w")`) with Python's `tarfile` module on trees with tens of thousands of small files (`node_modules`, Unity assets, session logs) drops throughput to ~2–3 MB/s due to unbuffered per-file SMB writes. Pack to local NVMe scratch first using Windows's native C `tar.exe -cf <scratch.tar> -C <parent> <dir>`, then copy the single archive file to SMB in 16 MB blocks (`shutil.copyfileobj(fsrc, fdst, length=16*1024*1024)`).
- **Audit incoming NTFS junctions (`st_file_attributes & 0x400`) before offloading Reference or Backup folders** — folders named `07-Reference`, `BACKUP`, or `LLM_BACKUP` may contain live subdirectories targeted by NTFS junctions from active workspaces (e.g., `D:\PROJECTS\UC\01-UNITY` -> `D:\PROJECTS\07-Reference\UC\01-UNITY` or `C:\LLM-LINK` -> `D:\LLM_BACKUP\store`). Scan sibling project roots with `os.lstat(p).st_file_attributes & 0x400` and `os.path.realpath(p)` before moving or archiving, and delete disposable build caches inside reference copies (such as Unity `Library\` folders, which can exceed 50+ GB / 400k files) rather than archiving them to NAS.
- **Handling read-only git pack index files on Windows** — when deleting old backups or project clones containing `.git` directories, `shutil.rmtree` fails with `[WinError 5] Access is denied` on `.git/objects/pack/*.idx`. Pass an `onerror` handler (`def remove_readonly(func, path, exc): os.chmod(path, stat.S_IWRITE); func(path)`) to clear the read-only attribute before unlinking.
- **ProgramData system service logs require Administrator elevation** — background Windows services (e.g. Chaos Swarm) create logs owned by `SYSTEM`/`Administrators` where standard user tokens lack `Delete` rights. Instruct the user to delete via an elevated PowerShell prompt or trigger `Start-Process powershell -Verb RunAs` rather than repeatedly failing standard user deletion.
- **Pruning `npm-cache\_npx` directory hashes** — `npm cache clean --force` purges metadata and package tars but leaves orphaned `_npx\<hash>` tool distributions intact. Enumerate `_npx` subdirectories and delete inactive ones individually (locked ones in active use will safely throw `WinError 32`).
- **Never delete directly without category confirmation** — files in `AppData\Local` may include user settings or unsaved working files; always distinguish temporary caches from state files.
- **Never recurse into symlinks or junctions** — tools like Docker and Windows subsystem use junctions that can cause infinite loops or misattribute file sizes across drives. Use `follow_symlinks=False`.
- **Use Windows extended path handling (`\\?\`) or catch `OSError`** — Windows paths deeper than 260 characters in package caches (`torch`, `node_modules`) trigger `FileNotFoundError` or `PathTooLongException` if not handled safely.
- **Distinguish `C:\Drivers` from the active driver store** — active Windows drivers live in `C:\Windows\System32\DriverStore`. `C:\Drivers` is almost always safe to move to a secondary drive as a backup archive.
- **Verify active game processes and distinguish Studio vs Player in Roblox versions** — `AppData\Local\Roblox\Versions` stores both Roblox Player (`RobloxPlayerBeta.exe`, ~335 MB) and Roblox Studio (`RobloxStudioBeta.exe`, ~840 MB) under identical `version-<hash>` directory naming. Before deleting, inspect running processes via `(Get-Process -Name '*Roblox*' -ErrorAction SilentlyContinue).Path` to avoid deleting or crashing an active running game session, and verify whether a folder is Studio before purging. Additionally, purge `AppData\Local\Roblox\Downloads`, which indefinitely accumulates hundreds of megabytes of update archives.
- **Never place live WAL-mode SQLite databases directly on raw SMB network shares, and gate NAS backups on a 60-minute session idle check with zero-lock NVMe snapshots and an `O(1)` local archive index** — SMB byte-range locking and 4 KB sync write latency (~12+ ms) cause `SQLITE_BUSY` stalls under concurrent agent load, and running `sqlite3.Connection.backup(pages=400, sleep=0.025)` against a live `state.db` while sessions are writing forces `sqlite3_backup_step` to reset to page 1 on every write while holding a shared transaction lock, causing 30s `session.resume` timeouts in Hermes Desktop. Gate all scheduled NAS sync/tiering tasks on a 60-minute idle guard (`GetLastInputInfo` user input idle >= 60m, no running CLI workers, and no `.db-wal` writes within 60m), copy live `.db` + `-wal` files to local NVMe scratch in `<80ms` (`shutil.copy2`) before streaming the scratch snapshot to SMB with zero SQLite locks, never delete local Hermes sessions (`remove_local=False`), and maintain an `O(1)` local NVMe JSON index (`z-archive-index.json`) mapping archived filenames to their `Z:\` paths so hydration copies single matched files back to `D:\` NVMe in `<40ms` without ever running `os.walk("Z:\\...")` over SMB.
- **Launch recurring Windows Scheduled Tasks and Startup watchdogs via `wscript.exe` (`SW_HIDE = 0`) and `CREATE_NO_WINDOW`, never bare `powershell.exe`** — `powershell.exe` is a console-subsystem executable (`IMAGE_SUBSYSTEM_WINDOWS_CUI`), so Windows Task Scheduler allocates and flashes a visible console window on screen before `-WindowStyle Hidden` is parsed, and `pythonw.exe` daemons that call `subprocess.run` (`cmdkey`, `net use`, `git`) without `creationflags=subprocess.CREATE_NO_WINDOW` (`0x08000000`) pop open `conhost.exe` windows on every poll. Register scheduled tasks with `<Command>wscript.exe</Command>` and `<Arguments>//B //NoLogo "path\to\run_hidden.vbs" "powershell.exe ..."</Arguments>` (`CreateObject("WScript.Shell").Run cmd, 0, False`) and pass `creationflags=subprocess.CREATE_NO_WINDOW` on all child subprocess calls inside `pythonw.exe` watchdogs.
- **Respect Windows reparse-point limits on network shares (`mklink /J` vs `mklink /D`)** — `mklink /J` (NTFS directory junction) does not require elevation but only targets local NTFS volumes (not mapped SMB drives like `Z:\` or UNC paths), whereas `mklink /D` supports network paths but requires `SeCreateSymbolicLinkPrivilege` (Administrator). For unprivileged NAS offloading, either use age-based cold archival (verify target size on SMB before deleting local cold files) or mount a VHDX image on the SMB share as a local NTFS drive letter and junction to that drive.
- **Construct UNC paths safely when invoking `powershell.exe -Command` from MSYS/Git Bash** — the Windows C runtime (`CommandLineToArgvW`) collapses `\\server\share` inside double-quoted command strings to a single leading backslash (`\server\share`), causing `New-SmbMapping` and `net use` to fail with `System error 67` or `InvalidParameter`. Build the `\\` prefix dynamically in PowerShell (`$bs = [string][char]92; $unc = $bs + $bs + "ip\share"`) or execute from a `.ps1` script file.
- **Bypass vendor SDVN/relay virtual adapters when mounting local NAS over SMB** — vendor cloud clients (such as Weline's `Cifernet Virtual Adapter` on `198.18.0.0/16`) route traffic through remote cloud relays at 350+ ms latency. Always mount SMB shares directly against the NAS's physical LAN IP (`192.168.x.x:445`, ~1 ms ping) or a direct PC-to-NAS Ethernet link rather than the virtual adapter subnet.
- **Assign direct-cable NAS leases via an unprivileged UDP `:67` DHCP responder on Windows** — when a DHCP-configured NAS is plugged directly into a secondary PC Ethernet port to bypass a 100 Mbps router bottleneck, the Windows NIC falls back to `169.254.x.x/16` APIPA and the NAS broadcasts `DHCPDISCOVER`. Because Windows does not restrict ports `<1024` to elevated tokens, bind a standard-user Python UDP socket specifically to `<APIPA_IP>:67` (never `0.0.0.0:67` on a multi-NIC host, or Windows routes `255.255.255.255:68` broadcast replies out the default gateway NIC instead of the direct NAS cable) and offer a matching `169.254.x.y/16` lease (omitting Option 3 router/gateway so internet routing stays on the primary NIC), or mount via IPv6 link-local (`\\fe80--<eui64>s<ifIndex>.ipv6-literal.net\share`). This achieves full 1 Gbps SMB throughput (<0.5 ms latency) while keeping the NAS in DHCP mode so it never locks out if returned to a router.
- **Beat the Windows Explorer logon race on direct-cable SMB drives** — on fast NVMe systems, `explorer.exe` initializes at logon (~1.5s) before a 1000BASE-T Ethernet PHY completes link negotiation and APIPA assignment (~3–5s), causing persistent mapped drives (`Z:`) to fail initial reconnect or stay hidden under Windows 11's default "Home" view. Poll every 2s during the first 60s after logon in the startup watchdog, call `shell32.SHChangeNotify(SHCNE_DRIVEADD, SHCNF_PATHW, "Z:\\", None)` after `net use`, and set `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced\LaunchTo = 1` so File Explorer opens directly to **This PC** with all drives visible.
- **Anchor SMB shares in Explorer via `explorer.exe` shortcuts and `NetworkShortcuts` (`NetHood`)** — creating a standard `.lnk` with `TargetPath = "Z:\"` on a Linux Samba (`ext4`/`mergerfs`) share embeds an NTFS `VolumeID` / Link-Tracker block that fails validation when double-clicked (`"The drive or network connection that the shortcut refers to is unavailable"`). Set `TargetPath = "$env:SystemRoot\explorer.exe"`, `Arguments = "Z:\"`, and `IconLocation = "$env:SystemRoot\System32\imageres.dll,27"`. In addition, register a permanent Windows **Network Location** folder inside `[Environment]::GetFolderPath("NetworkShortcuts")` (`desktop.ini` with `CLSID2={0AFACED1-E828-11D1-9187-B532F1E9575D}`, `Flags=2`, plus `target.lnk` pointing to the UNC path) so the share remains permanently visible inside **This PC** across reboots even before drive letters initialize.
- **Check Quick Access membership before calling `InvokeVerb("pintohome")`** — in `shell32.dll`, `pintohome` is a toggle verb; invoking it on a folder already present in `shell:::{679f85cb-0220-4080-b29b-5540cc05aab6}` silently unpins it from the File Explorer sidebar.
- **Verify active `CustomWslDistroDir` before pruning nested Docker `docker_data.vhdx` files and use Hybrid NAS storage for Docker** — changing Docker Desktop's data root in the past often leaves orphaned 10–25+ GB `docker_data.vhdx` files in parent folders alongside the active nested `DockerDesktopWSL\DockerDesktopWSL\disk\docker_data.vhdx`. Always check `%APPDATA%\Docker\settings-store.json` (`CustomWslDistroDir`) and `HKCU\Software\Microsoft\Windows\CurrentVersion\Lxss` (`BasePath`) before deleting stale `.vhdx` files. Keep the active `docker_data.vhdx` on local NVMe (WSL2/Hyper-V cannot mount a live Linux `.vhdx` over SMB) and use NAS storage for `docker save`/`docker load` image tarballs and offline VHDX backups.
