---
name: corllenium-coding-team
description: "Use when orchestrating Corllenium AI coding workers (Claude Code Argon 4, Vertex Opus 5.5, Anthropic Subscription Fable 5.1/Opus 5.5, Gemini 3.8 Flash, Codex Sol .1/Astra, Phone Codex Cloud) in Solo, Single-Worker, Swarm, or Phone modes."
version: 1.0.1
author: Corllenium Commander
platforms: [windows]
metadata:
  hermes:
    tags: [corllenium, orchestration, claude-code, codex, argon-4, vertex-opus, multi-agent, swarm]
    related_skills: [claude-code, codex, hermes-agent]
---

# Corllenium AI Coding Team Orchestration Skill

Use this skill whenever the user asks to build, fix, refactor, review, or coordinate tasks across the Corllenium repositories (`01`–`06`) or any target folder.

## 1. Dispatcher Tool (`team_dispatch.py`)

All worker spawning, mode switching, folder locking, window toggling, and live monitoring go through:

```bash
python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" <subcommand> [options]
```

### Subcommands
- **Check roster & live provider readiness:**
  ```bash
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" roster
  ```
- **Read or change active Execution Mode / Worker / Repo Lock / Window Mode:**
  ```bash
  # Read current state
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" config

  # Lock to Single-Worker Mode using Claude Code + Argon 4 on Repo 05 (Repair Engine)
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" config --mode single --worker claude-argon --repo 05

  # Pop open visible Windows Terminal tabs for workers
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" config --window-mode wt-tab

  # Switch to full Swarm Mode across auto-routed repos
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" config --mode swarm --repo auto
  ```
- **Spawn a Worker:**
  ```bash
  # Spawn and wait (ideal for Single-Worker mode)
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" spawn --worker claude-argon --repo 05 --wait "Inspect planar merge guard in repair engine"

  # Spawn in background (ideal for parallel Swarm mode)
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" spawn --worker claude-vertex-opus --repo 02 "Implement wave defense API endpoint"
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" spawn --worker codex-sol --repo 03 "Wire minimap camera controller in Unity"
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" spawn --worker claude-flash --repo 02 "Add unit tests for wave defense API"
  ```
- **Monitor Live Workers (Newest First):**
  ```bash
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" status
  ```
- **Review Worker Output & Git Diff (Review Gate):**
  ```bash
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" review <run_id>
  ```
- **Stop a Running Worker:**
  ```bash
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" stop <run_id>
  ```
- **Auto-Failover / Jump a Failed or Stuck Worker to Backup LLM:**
  ```bash
  # Immediately jump a specific run to its next fallback LLM (or --to <worker_id>)
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" failover <run_id>
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" failover <run_id> --to claude-sub-opus

  # Auto-heal all failed runs without a failover successor
  python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" heal
  ```
  *Note:* Every spawned worker embeds a multi-LLM `FALLBACK_CHAINS` supervisor inside `run_worker.py` (`claude-vertex-opus` → `claude-sub-opus` → `claude-sub-fable` → `codex-sol` → `claude-argon`) and `refresh_runs_status()` auto-heals failed runs automatically.

---

## 2. The 8 Worker Profiles & Credential Isolation

| Worker ID | CLI Wrapper on PATH | Model ID | Billing / Route | Best Task Fit |
| :--- | :--- | :--- | :--- | :--- |
| `claude-argon` | `claude-argon.cmd` | `gemini-4-argon` | LiteLLM (`127.0.0.1:4000`) | 1M-context analysis, 3D geometry math, Blender `bpy` pipelines, multi-file debugging |
| `claude-vertex-opus` | `claude-vertex-opus.cmd` | `claude-opus-5-5` | LiteLLM → GCP Vertex AI | Heavy architecture, complex backend/API engineering, deep refactors |
| `claude-sub-fable` | `claude-sub-fable.cmd` | `claude-fable-5-1` | Direct Anthropic Subscription OAuth (`~/.claude`) | Flagship coding & hardest reasoning on direct Anthropic Max subscription |
| `claude-sub-opus` | `claude-sub-opus.cmd` | `claude-opus-5-5` | Direct Anthropic Subscription OAuth (`~/.claude`) | Daily feature coding & independent PR reviews on direct subscription |
| `claude-flash` | `claude-flash.cmd` | `gemini-3.8-flash` | LiteLLM (`127.0.0.1:4000`) | Fast UI components, tests, documentation, quick single-folder fixes |
| `codex-sol` | `codex-sol.cmd` | `gpt-6.1-sol` (`ultra`) | Direct OpenAI Subscription (`~/.codex`) | Unity 6 C# systems (`03`), Embree C++/Python geometry repair engine (`05`) |
| `codex-astra` | `codex-astra.cmd` | `gpt-6-astra` (`high`) | Direct OpenAI Subscription (`~/.codex`) | Fast autonomous execution, refactoring, test verification |
| `phone-codex` | `team_dispatch.py spawn --worker phone-codex` | `codex-cloud` | Phone Codex Cloud Bridge (`memory/handoffs/`) | Remote async task assignments while working from one desktop session |

### Why Credential & Config Isolation Matters
- `claude-argon`, `claude-vertex-opus`, and `claude-flash` automatically set `CLAUDE_CONFIG_DIR=D:\SOFTWARE\CODEX DATA\corllenium-team\claude-profiles\litellm-worker` and `DISABLE_PROMPT_CACHING=1` (for Gemini models) so they never collide with your Anthropic OAuth token or 300+ MCP tools.
- `claude-sub-fable` and `claude-sub-opus` strip all `ANTHROPIC_BASE_URL` / `ANTHROPIC_API_KEY` / `ANTHROPIC_VERTEX_PROJECT_ID` variables so they use your paid Anthropic Pro/Max subscription directly.
- `codex-sol` and `codex-astra` invoke the native binary `D:\SOFTWARE\CODEX DATA\openai\Codex\bin\e78bad9887fa50cf\codex.exe` directly (avoiding `.cmd` argument splitting on multiline prompts) and isolate `CODEX_HOME=D:\SOFTWARE\CODEX DATA\corllenium-team\codex-fast-home` (syncing `D:\SOFTWARE\CODEX DATA\auth.json` + a clean `config.toml` with `[features]\nimage_generation = true\nview_image = true`). Never point non-interactive `codex exec` workers at the root `D:\SOFTWARE\CODEX DATA` config, which loads 10 MCP servers (`startup_timeout_sec = 120.0`) and 12 session-start hooks that hang background spawns.
- **Desktop `codex-sol` Takeover for Native Image Generation (`image_gen__imagegen`):** When `phone-codex` hits usage limits on visual generation pipelines (such as the 4+1 Floor Plan Generation Studio), switch to single-worker desktop mode (`team_dispatch.py config --mode single --worker codex-sol`) and spawn `codex-sol` with `--no-failover` (`--enable image_generation --enable view_image --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check`). Desktop `codex-sol` exposes the native `image_gen__imagegen` tool (`prompt`, `referenced_image_paths`) and saves generated PNGs under `D:\SOFTWARE\CODEX DATA\corllenium-team\codex-fast-home\generated_images\`; keep `--no-failover` enabled so the task never fails over to text-only Claude workers.

---

## 3. Execution Mode Playbook

### Mode A: `solo` (Hermes Direct in 1 Folder)
When the user says *"do it right here in this session"* or sets mode to `solo`:
1. Verify the target folder against `docs/DOMAIN-ROUTING.md`.
2. Edit and test directly using Hermes `read_file`, `patch`, `write_file`, and `terminal`.
3. Do NOT spawn external CLI workers.

### Mode B: `single` (1 Folder + 1 Chosen CLI Model)
When the user wants to work on a single folder/repo using one specific coding agent (e.g., *"use Claude Code with Argon 4 on folder 05 only"*):
1. Set or verify config: `team_dispatch.py config --mode single --worker <worker> --repo <repo>`.
2. Spawn that **single** worker without `--wait` (`team_dispatch.py spawn --session-id <sid> --worker <worker> --repo <repo> "<prompt>"`) so the session turn returns in `0.2s` and never blocks subsequent or parallel user requests in a queue.
3. Poll `team_dispatch.py status` and run `team_dispatch.py review <run_id>` to present the diff summary.

### Mode C: `swarm` (Parallel Multi-Agent Team)
When the user fires a multi-part mission (*"develop this feature and fix that module using the team"*):
1. Map each subtask to its strictly allowed repository (`01`–`06`) and optimal worker:
   - Architecture / Next.js / API (`02`) → `claude-vertex-opus` or `claude-sub-opus`
   - 3D Geometry Repair (`05`) → `codex-sol` or `claude-argon`
   - Blender Authoring (`06`) → `claude-argon`
   - Unity 6 Gameplay (`03`) → `codex-sol` or `codex-astra`
   - Fast UI / Tests / Docs → `claude-flash`
2. Launch all workers in parallel (without `--wait`).
3. Poll `team_dispatch.py status` until all workers finish.
4. Run `team_dispatch.py review <run_id>` on each completed run and optionally dispatch an independent reviewer (`claude-sub-fable` or `codex-sol`) before presenting the unified report.

### Mode D: `phone` (Phone Codex Cloud)
When the user says *"assign this to my phone Codex"* or mode is `phone`:
1. Run `team_dispatch.py spawn --worker phone-codex --repo <01..06> "<task>"`.
2. `assign_phone_codex()` automatically cancels superseded `waiting_phone` tasks and acknowledges older `phone` inbox messages on the VPS Coordination Broker (`https://corllenium-n8n.srv1866850.hstgr.cloud/corllenium-coordination/api`) so the new task sits at Queue Position `#1` on Page 1.

### Mode E: Autonomous Teamwork Loop & Blocker Takeover (Codex ↔ Hermes)
1. **The Continuous Loop (Plan → Execute → Review → Repeat):**
   - Phone Codex or Desktop Codex designs architecture, plans specs, or writes handoff packets, then queues the task via broker (`route: 'phone-to-hermes'`) or Paperclip `/api/handoffs`.
   - The coordination watcher (`python coordination/teamwork_watcher.py --check-only`) detects tasks queued for Hermes (`executor: 'hermes'`).
   - Hermes claims exclusive ownership via `task-claim`, creates an isolated worktree (`.worktrees/<task>`), checks out the exact checkpoint commit SHA, implements within allowed paths, and runs local tests (exit 0).
   - Hermes commits with task trailer, pushes feature branch, opens a draft PR, and broadcasts a review ping to Phone Codex and Desktop Codex via `corllenium_send`.
   - Codex independently reviews the PR (independent reviewer quality gate). If findings arise, Hermes resumes to fix; if approved, it merges and advances to the next task.
2. **Phone Codex Blocker Takeover Protocol:**
   - When Phone Codex hits a context limit (`confirmed_limit`) or cloud Linux sandbox obstacle (cannot run Windows tools/Unity, local browser tests, or test lease lock), Phone Codex pushes its branch (`git push origin <branch>`), saves a portable checkpoint with `blockers: [...]`, and releases ownership (`action: 'handoff'`, `reason: 'confirmed_limit'`, `released: true`).
   - Hermes detects the blocker via watcher, atomically claims `task-claim`, checks out the exact commit SHA, and immediately broadcasts a takeover ping so all agents remain aligned:
     `"Hermes taking over task <taskId>: Phone Codex blocker acknowledged (<blockers>). Branch <branch> at commit <sha> claimed for desktop execution."`
   - Hermes completes the work locally, verifies all tests, and delivers the PR back for Codex review.

---

## 4. Smart Provider-Aware Effort Scaling, 90% Subscription Auto-Switch, Direct App Coordination, Parallel Spawn & Storage Rules

- **90% Anthropic Subscription Usage Guard (`check_anthropic_sub_usage` -> Auto-Switch to `claude-vertex-opus`):**
  - `team_dispatch.py` polls `https://api.anthropic.com/api/oauth/usage` (30s cached) using `~/.claude/.credentials.json` to check real-time 5-hour, 7-day, and model-scoped (`Fable` / `Opus`) subscription usage percentages.
  - Whenever `claude-sub-fable` or `claude-sub-opus` reaches **>= 90%** usage:
    1. **Pre-Spawn Switch**: `spawn_worker()` automatically switches `claude-sub-fable` / `claude-sub-opus` to **`claude-vertex-opus`** (`vertex_ai/claude-opus-5-5` via LiteLLM → GCP Vertex `gcp-vertex-prod`) before launching.
    2. **Live Mid-Run Switch**: `refresh_runs_status(auto_heal=True)` (polled every 3s by `run_team_daemon.py`) detects any running `claude-sub-fable` or `claude-sub-opus` task whose usage hits `>= 90%`, stops the subscription worker, and immediately calls `failover_run(run_id, target_worker="claude-vertex-opus")` so Vertex Opus 5.5 seamlessly finishes the in-flight task in the same working directory.
    3. **Fallback Chain Priority**: Both `claude-sub-fable` and `claude-sub-opus` prioritize `claude-vertex-opus` first in `FALLBACK_CHAINS`.
- **Smart Provider-Aware Effort Policy (`classify_task_effort`):**
  - Unrestricted proxy/cloud workers (`claude-argon` / `gemini-4-argon` and `claude-vertex-opus` / `claude-opus-5-5` Vertex GCP) default to `max` (`ULTRA_MAX`) on all substantive engineering tasks (dropping to `medium` only on `<120`-character trivial pings).
  - Quota-metered Direct Subscription workers (`codex-sol`, `codex-astra`, `claude-sub-fable`, `claude-sub-opus`) conserve quota using minimum effective effort: `medium` default -> `high` for multi-file architecture/refactors -> `ultra`/`max` strictly for hardcore 3D computational geometry math (`embree`, `delaunay`, `128-dir`, `26-view`, `non-manifold`, `deadlock`, `ultrathink`).
- **Non-blocking parallel spawning across continuous requests:** Never run `claude.exe`, `codex.exe`, or `team_dispatch.py spawn --wait` in a blocking foreground `terminal` call when the user is sending continuous requests or mid-turn `[OUT-OF-BAND USER MESSAGE]` instructions — always spawn detached via `team_dispatch.py spawn --session-id <sid> ...` (`wait=False`, returns in `0.2s`) so multiple workers execute concurrently in AI Coding Team without queuing the chat input.
- **Direct external Codex/Claude App discovery & same-folder coordination (`discover_external_direct_agents`):**
  - When the user runs the standalone Codex App (`D:\SOFTWARE\CODEX DATA\state_5.sqlite` `threads` where `source != 'exec'` + `sessions/YYYY/MM/DD/rollout-*.jsonl`) or standalone Claude Code directly on a project folder (`01`–`06`), `refresh_runs_status()` registers it as `DIRECT-CODEX-<short_id>` in `active-workers.json` and `inject_team_mode_context` passes `external_direct_agents_on_project` into Hermes's turn context. Always check `git status`/`git diff` first and avoid overwriting files actively being patched by an external direct agent in the same repo.
  - Sweep existing `mode == "direct-app"` entries at the start of `discover_external_direct_agents()` and mark subagents (`"subagent" in source`) completed when their rollout file emits `"target":"/root"` or is idle for `>90s` (`>300s` for root threads) — otherwise subagents that finish and scroll past `ORDER BY updated_at DESC LIMIT 8` stay stuck as `running`.
- **Check worker PIDs via Win32 `GetExitCodeProcess`, never `tasklist.exe`:** Spawning `tasklist /FI "PID eq ..."` queries WMI across all processes and frequently times out (`>5s`) under heavy CPU load, returning `False` and prematurely marking active workers as `completed` before `exit_code.txt` exists. Use `ctypes.windll.kernel32.OpenProcess` + `GetExitCodeProcess` (`STILL_ACTIVE == 259`, `<0.1ms`) and recover any run whose process is still alive while `exit_code.txt` is absent.
- **Persist `last_log_lines` updates, never gate `.jsonl` extraction on `output.log` line count, and hot-reload the daemon:**
  - In `refresh_runs_status()`, set `changed = True` whenever `r["last_log_lines"]` changes on a running worker so `save_runs()` flushes live progress to `active-workers.json` on disk; in `extract_claude_live_lines()`, filter candidate `.jsonl` files in `projects/<encoded_workdir>/` by `w["model"]` so parallel Claude workers (`claude-argon` and `claude-vertex-opus`) sharing a worktree each stream their own transcript.
  - Never gate `extract_claude_live_lines()` on `len(lines) <= 2` in `output.log` — `claude --print` flushes early status lines to `stdout` while all subsequent tool calls and results stream only to `~/.claude/projects/<encoded_workdir>/*.jsonl`, so gating on `output.log` line count freezes the UI on early output.
  - Check `team_dispatch.py`'s `st_mtime` inside `run_team_daemon.py`'s 3-second loop and call `importlib.reload(td)` on change so the background daemon never overwrites `active-workers.json` with stale in-memory polling logic after `team_dispatch.py` is edited.
- **Use read-only SQLite connections and timestamp priority in `load_session_ledger()`:** Open `state.db` with `sqlite3.connect(f"file:{sdb}?mode=ro", uri=True)` so background polling never contends with live session writes, and deduplicate cross-profile session rows strictly by `last_activity_at` (`_ts_val`) rather than `message_count` so a freshly compacted session in `corllenium-commander/state.db` is never overwritten by an older uncompacted copy in `default/state.db`.
- **Protect active sessions from `Z:\` NAS/DAS tiering (`idle_guard.py` & `z-archive-index.json`):**
  - Never run `Z:\` auto-sync or SQLite backups while the user or any coding worker was active within the last 60 minutes (`check_llm_session_activity(idle_required_minutes=60.0)` in `D:\SOFTWARE\TS500 Config\idle_guard.py`).
  - Never call `sqlite3.backup()` or `sqlite3.connect("Z:\\...")` directly over SMB (causes 30s `session.resume` timeouts); copy SQLite DBs to local NVMe scratch first (`zero_lock_sqlite_snapshot_to_z`).
  - Never run `os.walk("Z:\\...")` during a live session; look up archived files in the local NVMe `O(1)` index (`D:\SOFTWARE\TS500 Config\z-archive-index.json`, `<13ms`) and copy only matched files back to `D:\` NVMe (`hydrate_archived_session_from_z`) before reading.
- **Keep the Desktop UI plugin standalone (`desktop-plugins/corllenium-team-commander/plugin.js`):**
  - Deploy the frontend plugin as a standalone folder (`desktop-plugins/corllenium-team-commander/plugin.js`, `id: 'corllenium-team-commander'`, `defaultEnabled: true`) with NO `plugins/*/desktop/` subfolder and NO `.hermes-package.json` marker, so Electron never marks it `defaultEnabled: false` on restart.
  - Read `mode-state.json`, `active-workers.json`, `session-ledger.json`, and `session-statuses.json` directly from `D:\SOFTWARE\CODEX DATA\corllenium-team\` via `window.hermesDesktop.readFileText` (`<1ms` sync) and route REST calls via `window.hermesDesktop.api({ path: '/api/plugins/corllenium-team-mod/...' })`.
- **Sidebar Session Status Tags & Status Report Popover (`SESSION_ROW_AREAS.trailing`):**
  - Every sidebar session row renders `SessionRowStatusBadge` on its right side (`SESSION_ROW_AREAS.trailing`) with 7 statuses: `working` (`WORKING`), `in_progress` (`IN PROGRESS`), `review` (`NEEDS REVIEW`), `waiting_next` (`WAITING NEXT TASK` / `NEXT TASK`), `completed` (`COMPLETED`), `blocked` (`BLOCKED`), and `planned` (`PLANNED`).
  - Clicking a session's status tag opens `SessionStatusReportPopover` (`data-row-actions=""`, `e.stopPropagation()`) to pin a status, save a status report note, or inspect live session telemetry.
  - Statuses persist on local NVMe `D:\SOFTWARE\CODEX DATA\corllenium-team\session-statuses.json`, `D:\PROJECTS\01-Corllenium-Agent-Hub\commander-setup\state-backup\session-statuses.json`, and `window.localStorage` (`corllenium.team.sessionStatuses.v1`, merged by `updated_at` timestamp so UI clicks never revert).
  - Run `python "D:/PROJECTS/01-Corllenium-Agent-Hub/bin/team_dispatch.py" session-status --session-id <sid> --status <status> --note "<note>"` or `corllenium_team(action='session-status', ...)` to update session status programmatically.
  - `D:/PROJECTS/01-Corllenium-Agent-Hub/commander-setup/run_team_daemon.py` runs 24/7 via `pythonw.exe` (and auto-starts via `Start-Corllenium-Team.vbs` in Windows Startup) to keep `D:/SOFTWARE/CODEX DATA/corllenium-team/` state files continuously updated without touching `Z:`.
- **Prevent flashing console and PowerShell windows on Windows (`CREATE_NO_WINDOW` & `wscript.exe`):**
  - When a headless `pythonw.exe` process (`run_team_daemon.py` or a detached worker runner) invokes console binaries (`git.exe`, `claude.exe`, `codex.exe`, `taskkill.exe`) without `creationflags=subprocess.CREATE_NO_WINDOW` (`0x08000000`), Windows allocates and flashes a visible `conhost.exe` window on every call. Globally wrap `subprocess.Popen.__init__` in headless daemons to bitwise-OR `CREATE_NO_WINDOW` onto all child processes (except explicit `wt.exe` when `window_mode == "wt-tab"`).
  - **Make `subprocess.Popen.__init__` monkey-patches strictly idempotent via `__globals__` (`_corllenium_orig_init`):** Because `~/.hermes/plugins/corllenium-team-mod/__init__.py` and `dashboard/plugin_api.py` dynamically load `team_dispatch.py` via `spec.loader.exec_module(mod)`, never write a naive `_orig_popen_init = subprocess.Popen.__init__` wrapper at module top-level (which nests one wrapper per reload until `subprocess.Popen` hits `RecursionError: maximum recursion depth exceeded` after ~1,000 reloads). Because module-level functions store module variables in `__globals__` (`__closure__` is `None`), always unwrap via `getattr(_cur, "__globals__", {}).get("_orig_popen_init")`, store the unwrapped method on `subprocess.Popen._corllenium_orig_init`, and cache `_load_dispatcher()` / `_td()` by `DISPATCH_PATH.stat().st_mtime`.
  - Never register recurring Windows Scheduled Tasks, Startup items, or child `Start-Process` calls inside PowerShell watchdogs (such as `commander-connection.ps1`) with `powershell.exe` directly (even with `-WindowStyle Hidden`), because `powershell.exe` is a console-subsystem binary (`IMAGE_SUBSYSTEM_WINDOWS_CUI`) that flashes a console window before parsing its flags. Launch recurring `.ps1` or daemon scripts via `wscript.exe //B //NoLogo <launcher.vbs>` (`CreateObject("WScript.Shell").Run cmd, 0, False`), which runs in the GUI subsystem with zero console allocation.
- **Sync `skills/` and global rules into isolated worker homes (`litellm-worker` & `codex-fast-home`):** Because `claude-argon`/`claude-vertex-opus`/`claude-flash` set `CLAUDE_CONFIG_DIR` to `claude-profiles/litellm-worker` and `codex-sol`/`codex-astra` set `CODEX_HOME` to `codex-fast-home`, junction or sync the full `skills/` directory and global `CLAUDE.md`/`AGENTS.md` into those isolated directories and prepend `build_skill_execution_header()` in `spawn_worker()` so isolated workers retain all skills and Caveman token-saving rules.
- **Windows cross-drive `unittest` path trap:** On Windows, Python's `unittest` CLI converts paths using `os.path.relpath(path, os.getcwd())`. When the active shell CWD is on `C:` and the target test file is on `D:` (or vice versa), `unittest` throws `ValueError: path is on mount 'D:', start on mount 'C:'`. Always change directory into the test directory first (`cd <dir> && python -m unittest <test_file>.py`) or invoke via module name.
- **Force-stage permitted outputs when `.gitignore` has broad folder matches:** When an assignment restricts output writes to a specific subfolder (e.g. `agent-team/runtime/*`) and strictly forbids modifying `.gitignore`, but root `.gitignore` matches a folder name globally (`runtime/`), use `git add -f <files>` to stage the required deliverables without mutating `.gitignore`.
- **Close `SessionDB` connections before tearing down temporary directories on Windows:** SQLite connections hold open OS file locks to `state.db`. When creating disposable test fixtures or temporary worktrees, `tempfile.TemporaryDirectory` cleanup raises `PermissionError: [WinError 32] The process cannot access the file` unless `db.close()` is explicitly called before context exit.

---

## 5. Mandatory Skill & Token-Saving Stack Across Hermes + All 8 Workers

Every turn in Hermes (`corllenium-commander` & `default`) and every spawned CLI worker (`claude-argon`, `claude-vertex-opus`, `claude-sub-fable`, `claude-sub-opus`, `claude-flash`, `codex-sol`, `codex-astra`, `phone-codex`) operates with the following shared skill stack:

1. **Caveman Token-Saving Suite (65–75% Output Token Compression)**:
   - `caveman` — Ultra-compressed communication mode (`lite` / `full` / `ultra`) for internal agent handoffs, worker logs, and status updates.
   - `cavecrew` — Subagent/worker delegation prompt compression (strips filler from worker prompts and structured handoff summaries).
   - `caveman-commit` — Concise, zero-noise conventional commit messages.
   - `caveman-review` — Ultra-compressed code review findings (`L<line>: <issue>. <fix>`).
   - `caveman-compress` — Compresses `CLAUDE.md`, memory files, and handoffs while keeping code blocks, paths, URLs, and commands intact.
   - `caveman-stats` — Tracks token usage and estimated savings per session.
2. **Headless & Non-Interactive Execution Stack (Zero Popups / Zero Prompts)**:
   - `corllenium-coding-team` — Enforces headless flags (`--print --dangerously-skip-permissions`, `codex exec --dangerously-bypass-approvals-and-sandbox`), `stdin=subprocess.DEVNULL`, `CREATE_NO_WINDOW (0x08000000)`, and `wscript.exe` GUI launchers (`run_hidden.vbs`) so zero interactive prompts or PowerShell windows ever block or interrupt the user.
   - `claude-code` & `codex` — Headless CLI delegation, worktree isolation (`.worktrees/<name>`), and structured diff verification.
3. **Token-Optimized Code Search & Graph Navigation (Read Less, Find Faster)**:
   - `ccc` (`cocoindex-code`) — AST-based semantic code search CLI (`ccc search "<query>"`) powered by local PyTorch embeddings (`Snowflake/snowflake-arctic-embed-xs`, CPU) without API credits or external keys. Installed universally across Hermes (`skill_view(name='ccc')`), Claude Code (`.claude/skills/ccc`), and Codex (`.agents/skills/ccc`). Run `ccc init -f && ccc index` once per project to index AST chunks, keeping `/.cocoindex_code/` in `.gitignore`.
   - `smart-explore` — Tree-sitter AST structural search before reading full files.
   - `codebase-memory` & `gitnexus-*` (`gitnexus-exploring`, `gitnexus-debugging`, `gitnexus-impact-analysis`, `gitnexus-refactoring`, `gitnexus-pr-review`, `gitnexus-pdg-query`, `gitnexus-taint-analysis`) — Graph-backed call-chain, symbol, and blast-radius queries across repos `01`–`06`.
4. **Domain-Specific Engineering Skills (Auto-Selected by Repo `01`–`06`)**:
   - **Repo `05` (`05-Corllenium-UC-Building-Repair-Engine`) & Repo `04`**: `architectural-mesh-fixing` (Embree 128-dir raycaster, Shapely Delaunay, 26-view orthographic guard, SketchUp gridline/internal-face removal, `.fixed.obj` & `.ngon.obj`).
   - **Repo `03` (`03-Corllenium-UC-Game`)**: `corllenium-unity-engineering`, `unity-game-development`, `unity-cli`, `floorplan-color-sync` (AnkleBreaker Unity MCP `:7890` for live scene/prefab work; headless `09-UNITY-CLI` for builds/tests).
   - **Repo `02` (`02-Corllenium-Siege`)**: `nextjs`, `postgresql`, `managing-cpanel-hosting`, `floorplan-color-sync`.
   - **Repo `01` (`01-Corllenium-Agent-Hub`)**: `corllenium-coordination`, `corllenium-handoff`, `mobile-ai-bridge`, `windows-disk-cleanup`.
5. **Global Quality & Memory Guardrails (Always Active)**:
   - `antislop` suite (`antislop`, `antislop-ui`, `antislop-code`, `antislop-copywriting`, `antislop-human`, `antislop-layoutmobile`).
   - `superpowers` suite (`systematic-debugging`, `test-driven-development`, `verification-before-completion`, `requesting-code-review`, `dispatching-parallel-agents`, `using-git-worktrees`).
   - `hindsight` suite (`hindsight-local`, `hindsight-self-hosted`, `hindsight-architect`) for persistent cross-session recall.

