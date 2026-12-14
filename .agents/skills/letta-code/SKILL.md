---
name: letta-code
description: "Use when delegating coding to Letta Code CLI (stateful)."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Coding-Agent, Letta, Letta-Code, Memory, Autonomous, Frontier-Models]
    related_skills: [claude-code, codex, opencode, hermes-agent]
---

# Letta Code CLI — Hermes Orchestration Guide

Delegate coding tasks to [Letta Code](https://github.com/letta-ai/letta-code) (`@letta-ai/letta-code`), an open-source, memory-first coding agent CLI built on the Letta (MemGPT) architecture. Unlike stateless coding agents that start cold each session, Letta Code retains persistent memory across runs and supports dynamic model swapping across frontier providers (OpenAI GPT-6 Astra, Anthropic Claude Fable 5.1, Claude Opus).

## When to Use

- User asks to run or orchestrate Letta Code (`letta`).
- You need a stateful coding agent that retains project memory, past design decisions, and learned context across sessions.
- You need to dynamically switch models (e.g. from Astra to Fable or Opus) during a development session without losing accumulated context.
- You are routing coding tasks through a local LiteLLM gateway (`localhost:4000`) or direct BYOK providers.

## Prerequisites

- **Install:** `npm install -g @letta-ai/letta-code` (Node v20+ required; native binary `letta` available in PATH)
- **Verify:** `terminal(command="letta --version")`
- **Auth & Provider Setup:**
  - Direct Anthropic (Fable 5.1 / Opus): `letta connect anthropic <ANTHROPIC_API_KEY>`
  - Direct OpenAI (GPT-6 Astra): `letta connect openai <OPENAI_API_KEY>`
  - ChatGPT / Codex Subscription: `letta connect codex` (interactive OAuth flow)
  - LiteLLM Gateway (local router): `letta connect openai-compatible --base-url http://127.0.0.1:4000/v1 --api-key <KEY>`
- **Check Connected Providers:** Run `/connect` in interactive mode to inspect active backends.

## Two Orchestration Modes

### Mode 1: One-Shot Bounded Execution (`letta run`) — Preferred for Automation

Use `letta run` for discrete, non-interactive tasks. Does not require PTY.

```python
# Bounded coding task
terminal(command="letta run 'Implement JWT token refresh rotation in src/auth.ts and update tests'", workdir="/path/to/project")

# Attach context files
terminal(command="letta run 'Audit configuration for secret leakage' -f config.yaml -f .env.example", workdir="/path/to/project")
```

### Mode 2: Interactive Stateful Session (Background PTY)

For iterative sessions where the agent learns project context, remembers past refactors, or switches models mid-task:

```python
# Launch background interactive session with PTY
terminal(command="letta", workdir="/path/to/project", background=true, pty=true)
# Returns session_id

# Submit initial task
process(action="submit", session_id="<id>", data="Analyze the user auth flow")

# Monitor progress
process(action="poll", session_id="<id>")
process(action="log", session_id="<id>")

# Swap model dynamically mid-session (persists memory blocks)
process(action="submit", session_id="<id>", data="/model claude-fable-5.1")

# Clean exit
process(action="write", session_id="<id>", data="\x03")  # Ctrl+C
# Or kill process
process(action="kill", session_id="<id>")
```

## Model Selection & Swapping

Letta Code decouples agent state from the underlying LLM. Switching models mid-session preserves accumulated memory blocks and project knowledge:

| Model | Command / Identifier | Best For |
|---|---|---|
| **Claude Fable 5.1** | `/model claude-fable-5.1` | Complex problem solving, science/math, deep reasoning |
| **GPT-6 Astra** | `/model gpt-6-astra` | High-throughput coding, 3D/simulation logic, visual UI |
| **Claude Opus** | `/model claude-opus-5` | High-assurance architectural refactoring, verification |

When routing via local LiteLLM (`localhost:4000`), map custom aliases inside your LiteLLM `config.yaml` to ensure tool-calling and reasoning parameters translate cleanly.

## Key Slash Commands (Interactive Mode)

| Command | Purpose |
|---|---|
| `/connect <provider>` | Connect API keys or subscription accounts |
| `/model <model-name>` | Switch active model without resetting agent memory |
| `/clear` | Start a new conversation thread while preserving long-term memory |
| `/memory` | Inspect or edit persistent agent memory blocks |
| `/context` | View active context window usage and memory consumption |

## Pitfalls & Best Practices

1. **Interactive sessions require `pty=true`** — Letta Code uses an Ink/React TUI; running interactive `letta` without PTY hangs the terminal.
2. **Prefer `letta run` for automation** — Avoid interactive PTY overhead when running automated pipelines or single-step edits.
3. **Always scope working directories** — Always set `workdir` to prevent agents from polluting parent directories with memory cache stores.
4. **Clean termination** — Do not leave background TUI sessions hanging; send Ctrl+C (`\x03`) or call `process(action="kill")` when finished.
