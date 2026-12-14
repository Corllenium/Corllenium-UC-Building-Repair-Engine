---
name: codex
description: "Delegate coding to OpenAI Codex CLI (features, PRs)."
version: 1.0.1
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Coding-Agent, Codex, OpenAI, Code-Review, Refactoring]
    related_skills: [claude-code, hermes-agent]
---

# Codex CLI

Delegate coding tasks to [Codex](https://github.com/openai/codex) via the Hermes terminal. Codex is OpenAI's autonomous coding agent CLI.

## When to use

- Building features
- Refactoring
- PR reviews
- Batch issue fixing

Requires the codex CLI and a git repository.

## Prerequisites

- Codex installed: `npm install -g @openai/codex`
- OpenAI auth configured: either `OPENAI_API_KEY` or Codex OAuth credentials
  from the Codex CLI login flow
- **Must run inside a git repository** — Codex refuses to run outside one
- Use `pty=true` in terminal calls — Codex is an interactive terminal app

For Hermes itself, `model.provider: openai-codex` uses Hermes-managed Codex
OAuth from `~/.hermes/auth.json` after `hermes auth add openai-codex`. For the
standalone Codex CLI, a valid CLI OAuth session may live under
`~/.codex/auth.json`; do not treat a missing `OPENAI_API_KEY` alone as proof
that Codex auth is missing.

## One-Shot Tasks

```
terminal(command="codex exec 'Add dark mode toggle to settings'", workdir="~/project", pty=true)
```

For scratch work (Codex needs a git repo):
```
terminal(command="cd $(mktemp -d) && git init && codex exec 'Build a snake game in Python'", pty=true)
```

## Background Mode (Long Tasks)

```
# Start in background with PTY
terminal(command="codex exec --sandbox workspace-write 'Refactor the auth module'", workdir="~/project", background=true, pty=true)
# Returns session_id

# Monitor progress
process(action="poll", session_id="<id>")
process(action="log", session_id="<id>")

# Send input if Codex asks a question
process(action="submit", session_id="<id>", data="yes")

# Kill if needed
process(action="kill", session_id="<id>")
```

## Key Flags

| Flag | Effect |
|------|--------|
| `exec "prompt"` | One-shot execution, exits when done |
| `--sandbox workspace-write` (`-s`) | Sandboxed but auto-approves file changes in the workspace (the recommended auto-build mode) |
| `--dangerously-bypass-approvals-and-sandbox` | No sandbox, no approvals (fastest, most dangerous; `--yolo` still works as a hidden alias) |
| `--sandbox danger-full-access` | No Codex sandbox; useful when the host service context breaks bubblewrap |

> **Deprecated:** `--full-auto` still works but the live CLI warns to use `--sandbox workspace-write` instead.

## Hermes Gateway Caveat

When invoking the Codex CLI from a Hermes gateway/service context (for example,
Telegram-driven agent sessions), Codex `workspace-write` sandboxing may fail even
when the same command works in the user's interactive shell. A typical symptom is
bubblewrap/user-namespace errors such as `setting up uid map: Permission denied`
or `loopback: Failed RTM_NEWADDR: Operation not permitted`.

In that context, prefer:

```
codex exec --sandbox danger-full-access "<task>"
```

Use process boundaries as the safety layer instead: explicit `workdir`, clean git
status before launch, narrow task prompts, `git diff` review, targeted tests, and
human/agent confirmation before committing broad changes.

## PR Reviews

Clone to a temp directory for safe review:

```
terminal(command="REVIEW=$(mktemp -d) && git clone https://github.com/user/repo.git $REVIEW && cd $REVIEW && gh pr checkout 42 && codex review --base origin/main", pty=true)
```

## Parallel Issue Fixing with Worktrees

```
# Create worktrees
terminal(command="git worktree add -b fix/issue-78 ~/.hermes/cache/scratch/issue-78 main", workdir="~/project")
terminal(command="git worktree add -b fix/issue-99 ~/.hermes/cache/scratch/issue-99 main", workdir="~/project")

# Launch Codex in each
terminal(command="codex --sandbox workspace-write exec 'Fix issue #78: <description>. Commit when done.'", workdir="~/.hermes/cache/scratch/issue-78", background=true, pty=true)
terminal(command="codex --sandbox workspace-write exec 'Fix issue #99: <description>. Commit when done.'", workdir="~/.hermes/cache/scratch/issue-99", background=true, pty=true)

# Monitor
process(action="list")

# After completion, push and create PRs
terminal(command="cd ~/.hermes/cache/scratch/issue-78 && git push -u origin fix/issue-78")
terminal(command="gh pr create --repo user/repo --head fix/issue-78 --title 'fix: ...' --body '...'")

# Cleanup
terminal(command="git worktree remove ~/.hermes/cache/scratch/issue-78", workdir="~/project")
```

## Batch PR Reviews

```
# Fetch all PR refs
terminal(command="git fetch origin '+refs/pull/*/head:refs/remotes/origin/pr/*'", workdir="~/project")

# Review multiple PRs in parallel
terminal(command="codex exec 'Review PR #86. git diff origin/main...origin/pr/86'", workdir="~/project", background=true, pty=true)
terminal(command="codex exec 'Review PR #87. git diff origin/main...origin/pr/87'", workdir="~/project", background=true, pty=true)

# Post results
terminal(command="gh pr comment 86 --body '<review>'", workdir="~/project")
```

## Diagnostics & Troubleshooting

- Run `codex doctor` to verify SQLite databases, rollout integrity, auth, and sandbox health.
- Inspect thread rollout vs database consistency with `codex migrate-rollouts --thread <ID>`.
- When `CODEX_HOME` is on external/junctioned storage and queries return SQLite error 266 (`SQLITE_IOERR_READ`), stale OS file handles caused by drive disconnects are the root cause — do not declare data lost; flush WAL, terminate stale background processes, and restart.
- See `references/troubleshooting.md` for store architecture, RestartManager lock inspection, and recovery workflows.

## Cross-Agent Handovers (Codex <-> Hermes / Multi-Agent Teams)

When receiving a handover from Codex or handing off to another agent:
- **Evidence over claims:** A handover packet (`HERMES-HANDOVER.md`, `checkpoint.json`) captures plans and historical test runs, not proof of currently stopped writers. Inspect active processes and locks independently before moving workspaces.
- **Never fabricate proof fields:** Do not set `verifiedStopped`, `linkedChatReviewed`, or release held leases without live verification.
- **Distinguish completed work from proposals:** Explicitly report 0 completed moves until renames are executed and verified on disk.
- **Preserve environment & storage invariants:** Keep the receiver agent's model/provider, credentials, and distinct storage partitions (`D:\SOFTWARE\CODEX DATA` for configs/DBs, `F:\PC 4\LLM SESSION` for heavy sessions/caches).
- **Repair worktree backlinks:** Moving repos hosting Git worktrees breaks `.git` path pointers. Always run `git worktree repair` across all affected repositories after folder relocation.

## Rules

1. **Always use `pty=true`** — Codex is an interactive terminal app and hangs without a PTY
2. **Git repo required** — Codex won't run outside a git directory. Use `mktemp -d && git init` for scratch
3. **Use `exec` for one-shots** — `codex exec "prompt"` runs and exits cleanly
4. **`--sandbox workspace-write` for building** — auto-approves changes within the sandbox (`--full-auto` is deprecated for this)
5. **Background for long tasks** — use `background=true` and monitor with `process` tool
6. **Don't interfere** — monitor with `poll`/`log`, be patient with long-running tasks
7. **Parallel is fine** — run multiple Codex processes at once for batch work
8. **Handovers require live verification** — verify writer stops and worktree backlinks before touching files; distinguish proposals from completed state
9. **Single working checkout = GitHub clone** — Work, commit, and push directly in the GitHub-connected clone; do not create duplicate staging checkouts solely for uploading
10. **Consult domain routing before editing** — In multi-repo ecosystems, check the hub's `project-map.json` / `DOMAIN-ROUTING.md` to ensure the task belongs in this repo (e.g. 3D geometry repair belongs in the repair engine, never the game client)
11. **Unattended / overnight runs require headless CLI** — Run `codex exec` in the background rather than driving the Electron Desktop UI to prevent display sleep throttling, WebContents IPC stalls, and renderer memory freezes
12. **Tiered storage for large stores** — Run active SQLite state and recent sessions directly on local NVMe SSD (`D:`); junction mass archives and attachments to secondary mass storage (`F:`) to eliminate mechanical seek lag and USB disconnect crashes
13. **Keep executable runtimes on internal storage** — Do not relocate `%LOCALAPPDATA%\OpenAI` or launcher binaries (`codex-code-mode-host.exe`) across junctions to external USB storage; Windows AppContainer and desktop security policies fail with device/path errors when launching binaries from removable media
14. **Close stdin and redirect stdout to a file when supervising `codex exec` via `subprocess.Popen`** — pass `stdin=subprocess.DEVNULL` so `codex exec` does not block on `Reading additional input from stdin...`, and write `stdout` directly to a log file (`stdout=log_file`) rather than reading `subprocess.PIPE` until EOF, because background MCP servers and hook daemons inherit pipe descriptors and keep `proc.stdout` open after `codex` exits
15. **Use minimum-effective `model_reasoning_effort` on subscription Codex and fail over on quota exhaustion** — because `codex-sol` and `codex-astra` share a direct ChatGPT subscription quota, default `-c model_reasoning_effort` to `"medium"` for routine coding, UI, routes, tests, and single-folder edits; scale to `"high"` for multi-file architecture or migrations; and reserve `"ultra"` on `gpt-6.1-sol` strictly for hardcore 3D computational geometry math (`embree`, `delaunay`, `128-dir`, `26-view`, `non-manifold`) or concurrency bugs (unlike cloud/API workers such as Gemini Argon 4 or GCP Vertex Opus 5.5, which can run at `max` effort freely). Configure supervisor failover to an available non-OpenAI worker when `codex exec` outputs `usage_limit_reached`, `You've hit your usage limit`, `insufficient_quota`, or `Too Many Requests`
