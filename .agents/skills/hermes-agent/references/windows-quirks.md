# Windows-Specific Quirks

Hermes runs natively on Windows (PowerShell, cmd, Windows Terminal, git-bash
mintty, VS Code integrated terminal). Most of it just works, but a handful
of differences between Win32 and POSIX have bitten us — document new ones
here as you hit them so the next person (or the next session) doesn't
rediscover them from scratch.

### Input / Keybindings

**Alt+Enter doesn't insert a newline** — Windows Terminal (and mintty) grab it
for fullscreen before prompt_toolkit sees it. Use **Ctrl+Enter** instead (the
CLI binds it to newline on Windows; raw Ctrl+J does the same, harmlessly).
To inspect how your terminal reports a keystroke, run
`python scripts/keystroke_diagnostic.py` from the repo root.

### Config / Files

**HTTP 400 "No models provided" on first run** — `config.yaml` was saved with
a UTF-8 BOM (Notepad does this). Re-save as UTF-8 without BOM;
`hermes config edit` writes correctly.

### `execute_code` / Sandbox

**WinError 10106** from the sandbox child process — it can't create an
`AF_INET` socket. Root cause is usually Hermes's env scrubber dropping
`SYSTEMROOT`/`WINDIR`/`COMSPEC` (Python's `socket` needs `SYSTEMROOT` to find
`mswsock.dll`), not a broken Winsock LSP. The `_WINDOWS_ESSENTIAL_ENV_VARS`
allowlist in `tools/code_execution_env.py` covers it; if you still hit it,
echo `os.environ` inside an `execute_code` block to confirm `SYSTEMROOT` is set.

### Testing on Windows

Prepare the checkout through PM first. With its Python 3.14, build an independent
test environment at a fresh path:

```powershell
python -m pm.build_env --source . --out .venv --group dev --group test
```

The output must not exist. Before regeneration, stop its processes and explicitly
remove only that disposable environment. Do not install into the application
payload or modify a selected dependency generation.

Run the canonical runner through Git Bash:

```bash
scripts/run_tests.sh tests/foo/test_bar.py -v --tb=short
```

The runner discovers `.venv/Scripts/python.exe`, clears credentials and
`PYTHONPATH`, and isolates each test file. For an external test environment,
set `HERMES_PYTHON` to its Python executable. PM shell activation alone does
not supply pytest after the runner clears `PYTHONPATH`.

### Path / Filesystem

**Line endings.** Git may warn `LF will be replaced by CRLF`. Cosmetic — the
repo's `.gitattributes` normalizes. Don't let editors auto-convert committed
POSIX-newline files to CRLF.

**Forward slashes work almost everywhere.** `C:/Users/...` is accepted by
every Hermes tool and most Windows APIs. Prefer forward slashes in code
and logs — avoids shell-escaping backslashes in bash.

### Case-Insensitive Parent Directory Collision during Moves

On Windows (NTFS), filesystem paths are case-insensitive. If an existing directory `D:/PROJECTS/CORLLENIUM` is being reorganized under a new grouping parent `D:/PROJECTS/Corllenium/UC-Game`, attempting to create or move directly into `D:/PROJECTS/Corllenium` collides with the existing `D:/PROJECTS/CORLLENIUM` directory. Windows treats `Corllenium` and `CORLLENIUM` as the same folder, so moving `CORLLENIUM` into `Corllenium/UC-Game` without staging fails because the destination is treated as a subfolder of the source (`cannot move a folder inside itself` / `destination occupied`).

**Safe two-stage move pattern:**
1. Rename/stage the source repository outside the collision path (e.g. `D:/PROJECTS/.corllenium-migration/UC-Game`).
2. Create the desired casing parent directory (`D:/PROJECTS/Corllenium`).
3. Move the staged repository into its final target path (`D:/PROJECTS/Corllenium/UC-Game`).
4. Always verify git repository root, remotes, and worktree registrations before and after the move.

### `pythonw.exe` Silent Click/Uvicorn Crash & Flashing `conhost.exe` Child Windows

- **Redirect `sys.stdout` / `sys.stderr`:** Running a background server or CLI proxy (like LiteLLM, FastAPI, or Uvicorn) via `pythonw.exe` without an attached console causes `sys.stdout` and `sys.stderr` to be `None`. When Click, Uvicorn, or Rich attempts to write log statements or banners, the process silently terminates with `AttributeError: 'NoneType' object has no attribute 'write'`. Always redirect `sys.stdout` and `sys.stderr` to a log file (`open(log_path, 'a', encoding='utf-8', buffering=1)`) at the very top of the launcher script before importing or invoking the CLI/server entrypoint.
- **Pass `CREATE_NO_WINDOW` (`0x08000000`) on Child Subprocesses:** Because `pythonw.exe` runs in the Windows GUI subsystem with no console attached, any child console binary it spawns (`git.exe`, `claude.exe`, `codex.exe`, `cmdkey.exe`, `net.exe`, `taskkill.exe`) without `creationflags=subprocess.CREATE_NO_WINDOW` causes Windows to allocate and flash a visible `conhost.exe` terminal window on screen on every poll. If monkey-patching `subprocess.Popen.__init__` in a module that may be reloaded via `spec.loader.exec_module` (such as a Hermes `pre_llm_call` plugin or FastAPI route), store the true stdlib `__init__` on `subprocess.Popen._orig_init` once and cache the loaded module by `mtime` so repeated reloads never nest closures into `RecursionError: maximum recursion depth exceeded`.
- **Check Process Liveness via Win32 `GetExitCodeProcess`, Not `tasklist.exe`:** Spawning `tasklist /FI "PID eq ..."` queries WMI across all processes and frequently exceeds 5s timeouts under heavy CPU load. Use `ctypes.windll.kernel32.OpenProcess(0x101000, False, pid)` + `GetExitCodeProcess` (`STILL_ACTIVE == 259`), which completes in `<0.1ms` with zero subprocess allocation.

### Windows Subprocess Persistence vs Session 0/1 Boundaries

- **Terminal Tool Cleanup:** Background processes started in terminal subshells receive `0x40010004` (CTRL_CLOSE / terminate) when the terminal subshell lifecycle cleans up unless started with `persist_on_release=True`. In Hermes Desktop, `terminal(background=true)` also opens a read-only terminal tab in the UI; call `close_terminal(process_id=...)` to hide daemon tabs while keeping the process running.
- **Session Isolation:** Non-interactive or background subprocesses calling `cmd.exe /c start` to open visible desktop console windows are blocked by Windows with `Access is denied` (Session 0/1 desktop boundary). Provide a clickable desktop shortcut so the user can open an interactive window directly in Session 1.
- **Zero-Window Scheduled Tasks & Unprivileged Auto-start (`wscript.exe`):** Registering Windows Scheduled Tasks or Startup items with `<Command>powershell.exe</Command>` or a `.bat` file flashes a visible console window before `-WindowStyle Hidden` is parsed because `powershell.exe` and `cmd.exe` are console-subsystem binaries (`IMAGE_SUBSYSTEM_WINDOWS_CUI`). Always launch recurring `.ps1` tasks and Startup daemons via `wscript.exe //B //NoLogo "path\to\launcher.vbs"` containing `CreateObject("WScript.Shell").Run cmd, 0, False` inside `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\` or Task Scheduler so execution stays strictly in the GUI subsystem (`SW_HIDE = 0`) with zero console window allocation.

### `uv` Trampoline Executable Failure & Relocated `HERMES_HOME` Junctions

- **`pyvenv.cfg` Hardcoded `%LOCALAPPDATA%\hermes` Path:** `uv`-created virtual environments inside Hermes (`hermes-agent/venv/pyvenv.cfg` and `installs/<id>/environments/<env_id>/venv/pyvenv.cfg`) hardcode `home = C:\Users\<user>\AppData\Local\hermes\...` to locate the base Python interpreter. When `HERMES_HOME` is relocated to a secondary drive (e.g. `D:\...`), removing `C:\Users\<user>\AppData\Local\hermes` causes every `uv` C-trampoline executable (`python.exe`, `hermes.exe`, `litellm.exe`) to fail with `error: uv trampoline failed to spawn Python child process (Caused by: entity not found os error 2)`. Always maintain a Windows directory junction (`mklink /J "%LOCALAPPDATA%\hermes" "<HERMES_HOME>"`) so `pyvenv.cfg` paths resolve cleanly, or invoke modules directly via the base interpreter:
  ```bat
  python.exe -c "from <module> import <cli>; <cli>.main(['--arg', 'val'])"
  ```
- **Live Install-Root Security Check (`dependency environment is missing or outside this install`):** At startup, Hermes caches the `os.path.realpath()` of `HERMES_HOME/installs/<install_id>` and the active `environments/<env_id>/venv`. Repointing the `installs` junction to another drive mid-session—or linking `<env_id>` to a differently named directory via a junction—causes `os.path.realpath()` to diverge from the cached startup path and triggers `RuntimeError: dependency environment is missing or outside this install` on subsequent tool calls. When migrating `HERMES_HOME` across drives, rename the target environment folder to the exact expected `<env_id>` (do not junction one `<env_id>` to another) and restart Hermes immediately after repointing `installs`.



