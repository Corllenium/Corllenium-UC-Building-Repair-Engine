# NAS / SMB Storage Tiering & Weline OS API Reference

## 1. Hot NVMe + Cold NAS Split (Approach B) for AI Agents

When offloading multi-agent storage (Claude Code `~/.claude`, `~/.claude-mem`, Codex `CODEX_HOME`, Hermes `HERMES_HOME`) to a local LAN NAS over SMB (`Z:\`):

### A. Standardized Dedicated Root Layout on `Z:\`
Organize the root of the mapped NAS drive (`Z:\`) into dedicated, numbered top-level folders per agent system rather than burying them under a single generic subfolder:
```text
Z:\
├── 01-CLAUDE-CODE\
│   ├── db-backups\          (claude-mem.db + context-mode SQLite DBs + config-backups)
│   ├── sessions-archive\    (projects, file-history, observer-sessions-cold.tar)
│   ├── logs\                (claude-mem logs)
│   └── cache-offload\       (downloads, paste-cache)
├── 02-CODEX\
│   ├── db-backups\          (live-snapshots: thread_history_1, logs_2, state_5, queue_1 + historical)
│   ├── sessions-archive\    (completed session .jsonl transcripts & archived_sessions)
│   ├── logs\                (Codex logs)
│   └── cache-offload\       (sandbox & cache offload)
├── 03-HERMES\
│   ├── db-backups\          (live-snapshots: state.db, kanban.db, shared-state.db + state-snapshots)
│   ├── sessions-archive\    (completed sessions & curator-backups)
│   ├── logs\                (Hermes runtime & daemon logs)
│   └── cache-offload\       (superseded Hermes desktop installs)
└── 04-SHARED-HEAVY-STORAGE\
    ├── 3d-models-checkpoints\
    ├── docker-backups\
    └── llm-models-cache\
```

Label the mapped SMB drives in Windows File Explorer (`This PC`) via `MountPoints2` so the user can identify them immediately:
```powershell
$mpPub = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\MountPoints2\##169.254.157.119#public"
New-Item -Path $mpPub -Force | Out-Null
Set-ItemProperty -Path $mpPub -Name "_LabelFromReg" -Value "TS500 8TB Public"
```

### B. What Stays on Local NVMe (`< 0.05 ms` latency)
- Active WAL-mode SQLite databases:
  - `~/.claude-mem/claude-mem.db` (`+ -wal`, `-shm`), `~/.claude-mem/chroma/chroma.sqlite3`, `~/.claude/context-mode/**/*.db`
  - Codex `thread_history_1.sqlite`, `logs_2.sqlite`, `state_5.sqlite`, `queue_1.sqlite`
  - Hermes `state.db`, `kanban.db`, `shared-state.db`
- Active session locks, settings, hooks, skills, and `uv\python` runtime binaries (`D:\SOFTWARE\CLAUDE DATA\uv\python`).

### C. What Moves / Mirrors to NAS SMB Share (`Z:\`)
- **60-Minute Idle Guard & Zero-Lock NVMe SQLite Snapshots (via Scheduled Task `TS500-LLM-AutoSync`):**
  Never run `sqlite3.Connection.backup(..., sleep=0.025)` while agent sessions are active: in SQLite's C backup engine (`sqlite3_backup_step`), any write to `state.db` during the sleep window resets the backup to page 1 while holding a shared read lock, causing 30s `session.resume` timeouts in Hermes Desktop.
  1. Check that user input (`GetLastInputInfo`), CLI coding workers, and `.db-wal` files have all been idle for `>= 60` minutes before starting any scheduled NAS sync.
  2. Copy `src_db` (plus `-wal` and `-shm`) at native NVMe speed (`<80ms`, `shutil.copy2`) to a local scratch `.snap` file without opening a SQLite connection lock, then stream the scratch `.snap` file to `Z:\`.
  3. Never delete local Hermes `state.db` or `sessions/` files (`remove_local=False`), and keep recent (`<14d`) Claude/Codex transcripts on local NVMe; when offloading cold files (`>=14d`), leave an NTFS symlink (`os.symlink`) or local transcript fallback so every session stays continuously accessible.
  4. Exclude live Electron `hermes-app` (`Local Storage/leveldb`), `corllenium-team`, `desktop-plugins`, `plugins`, and `*.db`/`*.sqlite` files from `robocopy /MIR` in `mirror-to-nas.ps1` so live UI plugin state and SQLite WAL databases are never locked over SMB.
  5. Maintain a local NVMe `O(1)` lookup index (`D:\SOFTWARE\TS500 Config\z-archive-index.json`) mapping `filename -> Z:\ path` whenever files are archived to `Z:\`. Never run `os.walk("Z:\\...")` over SMB during live sessions (walking thousands of files over SMB takes 30–180+ seconds and times out); look up the archived path in `z-archive-index.json` on local NVMe (`<13ms`) and copy only the matched file back to local `D:\` NVMe before reading.
- **Cold Multi-Thousand-File Directories (Local NVMe `tar.exe` Stage -> 16 MB SMB Stream):**
  Never run Python's `tarfile.open("Z:\\...", "w")` directly over SMB on folders with tens of thousands of tiny files (`node_modules`, Unity assets, 3,800+ observer session `.jsonl` files) — unbuffered 512-byte header writes throttle SMB throughput to ~2.7 MB/s. Pack to local NVMe scratch with native C `tar.exe -cf <tmp_tar> -C <parent> <name>`, then stream to `Z:\` with `shutil.copyfileobj(fsrc, fdst, length=16*1024*1024)` at 25–52 MB/s.

---

## 2. Weline OS / ORICO MetaCube Pro (TS500) Local Control API (`:9898`)

ORICO/Weline ARM NAS units (Realtek RTD1619B) run an embedded Linux control daemon on `http://<NAS_LAN_IP>:9898` speaking JSON over HTTP `POST` (except `/version` which uses HTTP `GET`).

### A. Decoding Local Weline Logs (`nas_sdk.log`)
Weline client logs in `C:\ProgramData\Weline\Log\nas_sdk.log` and `WelineYYYYMMDD.log` are obfuscated with single-byte XOR `0x11` (leaving `\r` `0x0d` and `\n` `0x0a` unencoded):
```python
decoded = bytes((b if b in (0x0A, 0x0D) else (b ^ 0x11)) for b in raw_bytes)
```

### B. Local Session Authentication Flow
1. Extract the active `ticket` and `loginname` from decoded `nas_sdk.log` (or `C:\ProgramData\Weline\weline.db`).
2. Exchange the ticket for a short-lived NAS logon token:
   `POST https://he.weline.io:8445/v2/agapi/applylogontoken?partid=Y1DMATNYSMZPOKC3R8NJ&appid=CN6SDL3H5K4UL55YP77L`
   Body: `{"ticket": "<TICKET>", "loginname": "<EMAIL>"}` -> returns `data.token`.
3. Authenticate to the NAS over LAN (`:9898/user`):
   `POST http://<NAS_LAN_IP>:9898/user`
   Body: `{"method": "access", "params": {"token": "<TOKEN>"}}` -> returns `data.session` (`HS_...`).

### C. Two-Stage Disk Initialization (Avoiding `-40041` / `-40046` Deadlocks)
Weline's desktop UI (`nas_sdk.dll`) enforces a 10-second HTTP timeout on `:9898` requests. Because `/disk` `admin` operations (`format` and `create`) block for 25-45 seconds on multi-terabyte HDDs, the UI times out and leaves the daemon stuck in `status: "creating"` (`-40041 磁盘构建中...`) or `-40046` (`主磁盘错误`).

Always run disk initialization via `/disk` with a `>= 120s` HTTP timeout in two explicit stages:
1. If `admin_status` is stuck at `{"status": "creating", "progress": 0}`, clear the in-memory lock by calling `/sys` `{"session": "<SESS>", "method": "reboot"}` and waiting ~35 seconds.
2. **Stage 1 — Format raw block device:**
   `POST http://<NAS_LAN_IP>:9898/disk`
   `{"session": "<SESS>", "method": "admin", "params": {"cmd": "format", "mode": "none", "force": 1, "devices": ["/dev/sda"]}}`
   Poll `{"session": "<SESS>", "method": "admin_status"}` until `status == "ok"` (`progress: 100`).
3. **Stage 2 — Create `mergerfs` Main Disk pool:**
   `POST http://<NAS_LAN_IP>:9898/disk`
   `{"session": "<SESS>", "method": "admin", "params": {"cmd": "create", "mode": "mergerfs", "force": 1, "devices": ["/dev/sda"]}}`
   Poll `admin_status` until `status == "ok"` and verify `/status` reports `main_disk_status: 0`.

### D. Enabling Direct LAN Samba Shares (`/samba`)
The `/samba` endpoint uses `SambaManager` methods (`open`, `close`, `list_path`, `set_path`):
1. **Enable Samba & set password for user `docker`** (password must match `^(?![A-Za-z]+$)(?!\d+$)[A-Za-z0-9]{6,}$` — alphanumeric, >=6 chars, containing both letters and digits):
   `POST http://<NAS_LAN_IP>:9898/samba`
   `{"session": "<SESS>", "method": "open", "params": {"name": "samba", "password": "<AlnumPass>"}}`
2. **Expose My Space (`0`) and Public Space (`2`):**
   `POST http://<NAS_LAN_IP>:9898/samba`
   `{"session": "<SESS>", "method": "set_path", "params": {"paths": [{"path": "/", "share_path_type": 0, "groupid": 0}, {"path": "/", "share_path_type": 2, "groupid": 0}]}}`
3. **Map in Windows (`\\<NAS_LAN_IP>\public` and `\\<NAS_LAN_IP>\home`):**
   Authenticate as username `docker` with `<AlnumPass>`.

---

## 3. Direct PC-to-NAS 1 Gbps Ethernet Link (Bypassing 100 Mbps Router Ports Without Admin)

When a router's LAN switch ports cap a 1 GbE NAS at 100 Mbps (~11 MB/s), plugging the NAS's Ethernet cable directly into a spare Gigabit NIC on the Windows host (while keeping internet on a second NIC or Wi-Fi) negotiates a dedicated 1 Gbps full-duplex Auto-MDIX link (<0.5 ms TCP latency, ~52.5 MB/s sequential read, ~26.5 MB/s write).

Because the NAS defaults to DHCP (`{"method": "network", "params": {"name": "getipmode"}} -> {"mode": "dhcp"}`) and the isolated Windows NIC receives a `169.254.x.x/16` APIPA address:

### A. Immediate IPv6 Link-Local Discovery & SMB Mount (Zero DHCP Required)
1. Ping the IPv6 all-nodes multicast group on the direct NIC's interface index (`<ifIndex>`) and read the neighbor cache:
   ```powershell
   ping -6 ff02::1%<ifIndex> -n 2
   Get-NetNeighbor -InterfaceIndex <ifIndex>
   ```
2. Convert the NAS's `fe80::<a:b:c:d>%<ifIndex>` link-local address into Windows's `ipv6-literal.net` UNC hostname (replace `:` with `-` and `%<ifIndex>` with `s<ifIndex>`):
   `\\fe80--<a-b-c-d>s<ifIndex>.ipv6-literal.net\public`

### B. Non-Admin Python UDP `:67` DHCP Responder for Native IPv4 SMB
Windows allows standard (non-admin) user processes to bind UDP port `67`. Answer the NAS's `DHCPDISCOVER` (`option 53 = 1`) and `DHCPREQUEST` (`option 53 = 3`) on `<HOST_APIPA_IP>:67` with a matching `169.254.x.y/16` address and **no Option 3 gateway** (so Windows routing keeps default internet traffic on the router NIC, and the NAS stays in DHCP mode if ever moved back to a router):

```python
import socket, struct

SERVER_IP = "169.254.157.65"   # Host direct NIC APIPA IP
OFFER_IP  = "169.254.157.119"  # Assigned to NAS on same /16
SUBNET    = "255.255.0.0"

u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
u.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
u.bind((SERVER_IP, 67))
# Parse BOOTP/DHCP (magic 0x63825363), reply OFFER (2) to DISCOVER (1) and ACK (5) to REQUEST (3)
# with options: 53 (msg_type), 54 (server_id=SERVER_IP), 51 (lease=86400), 1 (subnet=SUBNET), 255
```
Once `DHCPACK` is sent, mount `\\169.254.157.119\public` and `\\169.254.157.119\home` via `New-SmbMapping -Persistent $true`.

### C. Why the Weline App & NAS Front LED Turn Red on an Isolated Direct Cable (`errcode: 10007`)
- When connected directly to a PC NIC without internet forwarding, the NAS cannot reach Weline's cloud servers (`he.weline.io`). This causes the hardware front LED to turn red and the Weline desktop app to fail with `errcode: 10007 (Offline)`, even though direct SMB drives (`Z:\`, `Y:\`) in Windows File Explorer are 100% healthy and online.
- If the user wants the Weline app to function alongside the direct cable, enable Windows Internet Connection Sharing (ICS) on the router NIC (`ncpa.cpl` -> `Ethernet 2` Properties -> Sharing -> Share to `Ethernet`) or bridge the two adapters.

---

## 4. Permanent Windows Explorer Visibility & Hybrid Docker Tiering

### A. Bypassing `ShellLink` NTFS VolumeID Errors on Linux Samba Shares
A `.lnk` shortcut whose `TargetPath` points directly to `Z:\` on a Linux `ext4`/`mergerfs` Samba volume stores a zeroed NTFS `VolumeID` in its `TrackerDataBlock`, causing Explorer to fail with `"The drive or network connection that the shortcut refers to is unavailable"`. Always point `.lnk` shortcuts at `explorer.exe` with `Z:\` as an argument:

```powershell
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut("$env:USERPROFILE\Desktop\TS500 8TB NAS (Z).lnk")
$lnk.TargetPath = "$env:SystemRoot\explorer.exe"
$lnk.Arguments = "Z:\"
$lnk.WorkingDirectory = "Z:\"
$lnk.IconLocation = "$env:SystemRoot\System32\imageres.dll,27"
$lnk.Save()
```

### B. Registering a Permanent Network Location in "This PC" (`NetworkShortcuts`)
Unlike mapped drive letters (`Z:`), a Folder Shortcut inside `%APPDATA%\Microsoft\Windows\Network Shortcuts` resides physically on `C:\` and never disappears from **This PC** across reboots or Ethernet link resets:

```powershell
$ws = New-Object -ComObject WScript.Shell
$netHood = [Environment]::GetFolderPath("NetworkShortcuts")
$locDir = Join-Path $netHood "TS500 8TB NAS Storage (Z)"
New-Item -ItemType Directory -Path $locDir -Force | Out-Null

$iniPath = Join-Path $locDir "desktop.ini"
if (Test-Path $iniPath) { attrib -h -s -r $iniPath }
Set-Content -Path $iniPath -Value "[.ShellClassInfo]`r`nCLSID2={0AFACED1-E828-11D1-9187-B532F1E9575D}`r`nFlags=2`r`n" -Encoding ASCII -Force
attrib +h +s $iniPath
attrib +r $locDir

$bs = [string][char]92
$targetLnk = $ws.CreateShortcut((Join-Path $locDir "target.lnk"))
$targetLnk.TargetPath = $bs + $bs + "169.254.157.119" + $bs + "public"
$targetLnk.Save()
```

### C. Hybrid Docker Storage (`D:\` Live WSL2 Engine + `Z:\` Cold Archives)
- **Live Engine:** Keep the active `docker_data.vhdx` (`CustomWslDistroDir` in `%APPDATA%\Docker\settings-store.json`) on local NVMe (`D:\`); Hyper-V/WSL2 cannot mount a live ext4 `.vhdx` over SMB, and container builds require NVMe IOPS.
- **Cold Archives on `Z:\04-SHARED-HEAVY-STORAGE\docker-backups\`:** Offload unused images as tarballs (`docker save <image> -o Z:\...\images\<name>.tar`) and reload on demand (`docker load -i Z:\...\images\<name>.tar` at ~52 MB/s over direct 1 Gbps cable), or back up `docker_data.vhdx` after `wsl --shutdown`.
