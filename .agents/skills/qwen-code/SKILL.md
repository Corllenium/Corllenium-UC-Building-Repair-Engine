---
name: qwen-code
description: Delegate coding to Qwen Code CLI (features, PRs).
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Coding-Agent, Qwen, Gemini, Multi-Agent, Automation, CLI]
    related_skills: [claude-code, codex, opencode, hermes-agent]
---

# Qwen Code — Hermes Orchestration Guide

Delegate coding and autonomous refactoring tasks to Qwen Code CLI (`qwen`), part of the multi-agent coding suite alongside Claude Code and Codex. Qwen Code supports multiple backend protocols including Google Gemini (`gemini`), OpenAI, Anthropic, and DashScope.

## When to Use

- When delegating independent coding, bug fixes, or test authoring tasks to Qwen Code CLI.
- When configuring or switching Qwen Code models (e.g. Gemini 3.8 Flash, Gemini 2.5 Pro, local LiteLLM routes).
- When tuning Qwen Code for maximum autonomy ("Ultra Max") with zero permission prompts and high parallelism.
- When orchestrating multi-agent workstreams across Hermes, Claude Code, and Qwen Code.

## Prerequisites & Installation

- **Executable Location (Windows):** `%LOCALAPPDATA%\qwen-code\qwen-code\bin\qwen.cmd` (or bundled wrapper `%LOCALAPPDATA%\qwen-code\bin\qwen.cmd`).
- **Global Settings:** `~/.qwen/settings.json` (or `%USERPROFILE%\.qwen\settings.json`).
- **Desktop Launcher:** `Run_Qwen_Coder.bat` on the Desktop.
- **Check Version:** `qwen --version`.
- **Health / Help:** `qwen --help`.

---

## Two Orchestration Modes

### Mode 1: Non-Interactive Print Mode (`-p`) — PREFERRED for Hermes

Print mode executes a prompt, performs file operations autonomously, outputs the response, and exits immediately without hanging.

```bash
qwen -p "Refactor the database queries in src/db.ts to use connection pooling"
```

To run with an explicit model and auth protocol:
```bash
qwen --auth-type gemini --model gemini-3.8-flash -p "Add unit tests for auth service"
```

### Mode 2: Interactive / Launcher Mode

Interactive sessions run via the desktop launcher (`Run_Qwen_Coder.bat`) or direct CLI command.

In batch scripts on Windows, always ensure the `%*` arguments are passed so flags append cleanly:
```bat
@echo off
set "PATH=%LOCALAPPDATA%\qwen-code\bin;%PATH%"
call "%LOCALAPPDATA%\qwen-code\qwen-code\bin\qwen.cmd" --auth-type gemini --model gemini-3.8-flash %*
```

---

## Provider Authentication & Model Configuration

Qwen Code stores global settings in `~/.qwen/settings.json`.

Supported `auth-type` protocols:
- `gemini`: Uses `GEMINI_API_KEY` (direct Google Gemini API).
- `openai`: Uses `OPENAI_API_KEY` / `OPENAI_BASE_URL`.
- `anthropic`: Uses `ANTHROPIC_API_KEY` / `ANTHROPIC_BASE_URL` (compatible with LiteLLM proxy at `http://localhost:4000`).
- `vertex-ai`: Uses `GOOGLE_APPLICATION_CREDENTIALS` service account JSON.
- `qwen-oauth`: Alibaba DashScope OAuth.

---

## "Ultra Max" Performance Profile

To configure Qwen Code for maximum reasoning capability, zero approval friction, and high agent parallelism, apply this structure to `~/.qwen/settings.json`:

```json
{
  "$version": 4,
  "model": {
    "name": "gemini-3.8-flash",
    "reasoningEffort": "max",
    "maxSessionTurns": -1,
    "maxWallTimeSeconds": -1
  },
  "fastModel": "gemini-3.8-flash",
  "visionModel": "gemini-3.8-flash",
  "compactionModel": "gemini-3.8-flash",
  "security": {
    "auth": {
      "selectedType": "gemini"
    }
  },
  "tools": {
    "approvalMode": "yolo",
    "autoAccept": true
  },
  "agents": {
    "maxParallelAgents": 16,
    "builtin": {
      "exploreModel": "inherit"
    }
  },
  "advanced": {
    "autoConfigureMemory": true
  },
  "env": {
    "GEMINI_API_KEY": "<API_KEY>",
    "QWEN_CODE_SUPPRESS_YOLO_WARNING": "1"
  }
}
```

### Key Ultra Max Directives:
1. **`model.reasoningEffort: "max"`**: Activates the highest reasoning budget (rank 70) supported by the model for deep architectural problem solving.
2. **`security.auth.selectedType: "gemini"`**: Binds authentication globally in settings so headless/non-interactive calls (`qwen -p`) do not require the `--auth-type` CLI flag.
3. **`tools.approvalMode: "yolo"` & `tools.autoAccept: true`**: Completely eliminates confirmation prompts for shell execution, file writes, and code edits.
4. **`agents.maxParallelAgents: 16`**: Unlocks maximum concurrency for background subagents and task explore workers.
5. **`advanced.autoConfigureMemory: true`**: Instructs Node.js to raise heap limits automatically to accommodate large context windows.
6. **`env.QWEN_CODE_SUPPRESS_YOLO_WARNING: "1"`**: Suppresses the recurring startup warning in non-interactive/headless environments.

---

## Pitfalls & Rules

- **Headless non-interactive execution requires `security.auth.selectedType`** — running `qwen -p "..."` without `--auth-type` will fail immediately with `No auth type is selected` unless `security.auth.selectedType` is defined in `~/.qwen/settings.json`.
- **Reasoning effort normalization ranks** — Qwen Code normalizes reasoning effort strings (`low` = 20, `medium` = 30, `high` = 40, `xhigh` = 60, `max` = 70). Always use lowercase `"max"` in `settings.json`.
- **LiteLLM routing via Anthropic protocol** — to route Qwen Code through LiteLLM on `localhost:4000`, set `security.auth.selectedType: "anthropic"`, `env.ANTHROPIC_BASE_URL: "http://localhost:4000"`, and map models through the LiteLLM proxy config.
- **Windows CLI path resolution** — on Windows, the native executable is a batch wrapper (`qwen.cmd`). When invoking from Node, Python subprocess, or Git Bash, explicitly call `qwen.cmd` or invoke via shell execution (`shell=True`).
- **CLI wrappers override `settings.json` on PATH** — on Windows, typing `qwen` resolves to `%LOCALAPPDATA%\qwen-code\bin\qwen.cmd`. If this wrapper script hardcodes `--model <model>` (e.g. `--model gemini-3.6-flash`), CLI arguments take strict precedence over `~/.qwen/settings.json`, causing the CLI to silently ignore any new model configured in settings. When switching models, always inspect and update `%LOCALAPPDATA%\qwen-code\bin\qwen.cmd` and any desktop launchers (`Run_Qwen_Coder.bat`).
- **Verify actual active model via usage telemetry** — never assume a model switch succeeded just because `settings.json` was written. Verify by running `qwen -p "what is your model? Respond with one line."` and checking the latest session record in `~/.qwen/usage_record.jsonl` under `"models": { "<model-id>": ... }`.
- **Preserve existing env keys during JSON updates** — `~/.qwen/settings.json` often stores critical keys (`GEMINI_API_KEY`, `GOOGLE_APPLICATION_CREDENTIALS`, `ANTHROPIC_API_KEY`). Always load, merge in memory, and re-serialize rather than overwriting the entire file.
