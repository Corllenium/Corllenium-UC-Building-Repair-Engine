# Codex Diagnostics and Store Troubleshooting

## Storage Architecture
Codex session state is located under `$CODEX_HOME` (default `~/.codex`):
- `state_5.sqlite`: Thread metadata (`threads`), project mapping, rollout paths, and tool attachments.
- `thread_history_1.sqlite`: Paginated thread turns, items, and events.
- `queue_1.sqlite`: Queued prompt items and revisions.
- `logs_2.sqlite`: Diagnostic and telemetry logs.
- `sqlite/codex-dev.db`: Desktop thread catalog and sync state (`local_thread_catalog_sync_state`, `local_thread_catalog`).
- `sessions/YYYY/MM/DD/rollout-*.jsonl`: Active rollout transcripts.
- `thread-writer-locks/`: Concurrency locks (`<thread-id>.lock`) ensuring single-writer access per thread.

### Hybrid Storage Architecture Pattern
Never place active SQLite databases or executable runtimes on external USB storage volumes:
- **Transactional state on internal SSD**: Place SQLite databases (`*.sqlite`, `*.db`, `-wal`, `-shm`) and `.env` configs on local NVMe/SSD storage (e.g. `D:\SOFTWARE\CODEX DATA` or local user profile). SQLite WAL memory mapping (`-shm`) cannot tolerate USB bus power dips, sleep states, or re-enumeration (`Delayed Write Failed`, `A device which does not exist was specified`).
- **Executable runtimes on internal SSD**: `%LOCALAPPDATA%\OpenAI` hosts binary executables (`codex.exe`, `codex-code-mode-host.exe`, `codex-command-runner.exe`, `codex-windows-sandbox-setup.exe`). Never redirect this store across junctions to an external USB drive (`F:`): Windows AppContainer sandboxes and Desktop launcher tools block cross-volume execution from removable media with `Windows device/path errors`. Keep `%LOCALAPPDATA%\OpenAI` on internal SSD (`D:\SOFTWARE\CODEX DATA\openai`).
- **Dynamic runtime binary resolution**: Codex client auto-updates rotate the bin directory hash (e.g. `bin\2e5e00daee91c61d` -> `bin\9614f1d9b40d9c4f`). Custom wrapper scripts and terminal shims must dynamically resolve the newest directory (`for /f %%I in ('dir /b /s /od ...\bin\*\codex.exe') do set CODEX_BIN=%%I` or `ls -td .../bin/*/codex.exe | head -n 1`) rather than hardcoding static hash subfolders.
- **Bulk data on mass storage**: Bulk payload folders (`sessions/` rollout JSONL files, `attachments/`, `cache/`, `generated_images/`, `archived_sessions/`) represent 95%+ of total disk volume. Relocate or junction these heavy directories to secondary mass storage (e.g. `F:\PC 4\LLM SESSION\store\codex`) while keeping the database files on local SSD.

## Diagnostic Commands
- **Full health check**: `codex doctor`
  Validates SQLite integrity across all databases, checks active vs archived rollout counts, verifies rollout files and state DB inventory match, inspects MCP health, and validates sandbox provisioning.
- **Thread rollout verification**: `codex migrate-rollouts --thread <THREAD_ID>`
  Safe, read-only inspection verifying that a thread's rollout JSONL and SQLite paginated state agree.

## Resolving SQLite Error 266 (`SQLITE_IOERR_READ`) & Desktop `readSyncState` Crashes
SQLite extended code 266 indicates a failed `ReadFile()` at the OS level:
1. **Root cause**: Temporary bus, USB, or power disconnects when `CODEX_HOME` is relocated via junction or symlink to external or removable drives. Windows re-enumerates the volume device (`\Device\HarddiskVolumeX`), invalidating existing file descriptors (`STATUS_DEVICE_DOES_NOT_EXIST`).
2. **Desktop Electron Crash (`SqliteError: disk I/O error at Nle.readSyncState`)**:
   In the Codex Desktop / ChatGPT app (`OpenAI.Codex`), the main Electron process holds a singleton `better-sqlite3` handle to `sqlite/codex-dev.db`. Periodic background timers execute `readSyncState()` querying `local_thread_catalog_sync_state`. If the underlying drive drops, this query throws an unhandled `SqliteError`, causing a modal JavaScript error dialog. Simply dismissing the dialog leaves zombie processes (`ChatGPT.exe`, `codex.exe`) holding broken descriptors and active `.lock` files.
3. **Identifying lock holders on Windows**:
   When a thread is locked (`thread-writer-locks/<thread-id>.lock`), inspect the holding process via Windows Restart Manager (`rstrtmgr.dll`):
   ```python
   import ctypes
   from ctypes import wintypes
   rm = ctypes.windll.rstrtmgr
   session, key = wintypes.DWORD(), (ctypes.c_wchar * 256)()
   rm.RmStartSession(ctypes.byref(session), 0, key)
   paths = (ctypes.c_wchar_p * 1)(r"<path-to-lock-file>")
   rm.RmRegisterResources(session, 1, paths, 0, None, 0, None)
   n_needed, n_proc, reasons = wintypes.UINT(), wintypes.UINT(0), wintypes.UINT()
   rm.RmGetList(session, ctypes.byref(n_needed), ctypes.byref(n_proc), None, ctypes.byref(reasons))
   # If n_needed > 0, re-call RmGetList with allocated RM_PROCESS_INFO array to extract locking PIDs
   rm.RmEndSession(session)
   ```
4. **Recovery procedure**:
   - Verify integrity of all SQLite databases: `PRAGMA integrity_check;`
   - If telemetry database `logs_2.sqlite` fails integrity check after an ungraceful crash, move `logs_2.sqlite*` aside (`.bak`); Codex regenerates a clean log DB automatically without losing thread history.
   - If `codex migrate-rollouts` reports `missing its SQLite metadata` for interrupted threads, move the unindexed `.jsonl` rollout files from `sessions/` to `archived_sessions/`.
   - Checkpoint WAL logs cleanly: `PRAGMA wal_checkpoint(PASSIVE);`
   - Terminate all parent and child processes holding dead device handles: `taskkill /F /IM codex.exe /IM ChatGPT.exe`.
   - Verify stale lock files in `thread-writer-locks/` are freed.
   - Relaunching re-acquires valid OS file handles to the re-mounted volume and clears stale lock states.

## Unattended & Overnight Execution Stability
When running long autonomous tasks overnight, two failure modes cause "System Not Responding" or stalled execution:
1. **Windows USB & Disk Power Throttling**:
   - Windows USB Selective Suspend cuts power to external USB bridges when idle. Disable on AC wall power:
     ```cmd
     powercfg /setacvalueindex SCHEME_CURRENT 2a737441-1930-4402-8d77-b2bebba308a3 48e6b7a6-50f5-4782-a5d4-53bb8f07e226 0
     powercfg /setacvalueindex SCHEME_CURRENT 0012ee47-9041-4b5d-9b77-535fba8b1442 6738e2c4-e8a5-4a42-b16a-e040e769756e 0
     powercfg /setactive SCHEME_CURRENT
     ```
   - In Windows Power & Battery settings, set *When plugged in, put my device to sleep after:* to **Never**.
2. **Headless CLI vs Desktop GUI**:
   - The Electron Desktop app throttles background JavaScript timers, accumulates DOM memory across 100+ turns, and freezes ("Application Not Responding") when the monitor shuts down or locks.
   - For overnight or multi-hour batch runs, **always run headless CLI** (`codex exec --sandbox workspace-write "<task>"`) in the terminal/background rather than driving the Electron Desktop UI.

## Tiered Storage Pipeline (Hot NVMe + Cold Mass Storage)
To prevent disk seek lag and avoid I/O bottlenecks:
- **Hot Tier (`D:\SOFTWARE\CODEX DATA`)**: Keep active SQLite state, configuration, and recent session rollouts (`sessions/`) directly on local NVMe SSD.
- **Cold Tier (`F:\PC 4\LLM SESSION\store\codex`)**: Host mass archives (`archived_sessions/`, `attachments/`, `cache/`, `visualizations/`) on secondary mass storage via directory junctions.
- **Archive Pipeline**: Periodically run a non-blocking archival script (`archive_pipeline.py`) that mirrors new rollouts and moves completed sessions older than 30 days to cold storage, keeping the local SSD lean and fast.

## Claude-mem "Inference Allowance Exhausted" Fallback
In multi-agent setups with `claude-mem` installed:
- `claude-mem` worker process (port 37777) uses an LLM to compress background tool observations. When configured with `CLAUDE_MEM_PROVIDER = "claude"` (subscription auth), heavy turn volume exhausts Anthropic's rolling 7-day inference allowance (`Provider reported the inference allowance exhausted`).
- **Repository Fallback**: When quota is exhausted, agents fall back to saving progress notes directly in Git-backed markdown files (`docs/AI/SESSION.md`, `memory/handoffs/`).
- **Remediation**: Reconfigure `~/.claude-mem/settings.json` to use Google Gemini (`"CLAUDE_MEM_PROVIDER": "gemini"` with `"CLAUDE_MEM_GEMINI_MODEL": "gemini-2.5-flash-lite"`) using `GEMINI_API_KEY`, and delete `~/.claude-mem/quota-cooldown.json` so memory compression resumes without consuming Claude coding allowance.
