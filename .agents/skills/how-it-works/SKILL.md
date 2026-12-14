---
name: how-it-works
description: Explain how claude-mem captures observations, when memory injection kicks in, and where data lives. Use when the user asks "how does claude-mem work?" or "what is this thing doing?".
---

# How claude-mem works

## What it does

Every Read, Edit, and Bash that Claude makes turns into a compressed observation. Observations get summarized at session end. Relevant ones get auto-injected into future prompts so the next session starts with context from the last one — no re-explaining the codebase, no re-discovering decisions.

## When it kicks in

Memory injection starts on your second session in a project.

The first session in a fresh project seeds memory; subsequent sessions receive auto-injected context for relevant past work. Run `/learn-codebase` if you want to front-load the entire repo into memory in a single pass (~5 minutes, optional).

## Where data lives

Everything stays in ~/.claude-mem on this machine.

Nothing leaves your machine except calls to whichever AI provider you configured for compression (Claude / OpenRouter / Gemini). The SQLite database, vector index, logs, and settings all live under that directory and are removed cleanly on `npx claude-mem uninstall`.

## Compression Providers & Quota Management

`claude-mem` runs an observer worker (`http://127.0.0.1:37777`) that compresses raw tool events into memory observations.

### Avoiding "Inference Allowance Exhausted"
- **Claude Subscription Quota**: When `CLAUDE_MEM_PROVIDER` is set to `claude` with subscription auth, heavy agent runs exhaust Anthropic's rolling 7-day allowance (`Provider reported the inference allowance exhausted`). The worker enters a quota cooldown, stops compressing memories, and forces agents to fall back to Git-backed markdown records.
- **Recommended Backend (Gemini)**: Use Google Gemini (`gemini-2.5-flash-lite`) for background compression to preserve Claude subscription tokens exclusively for coding tasks:
  1. Set in `~/.claude-mem/settings.json`:
     ```json
     {
       "CLAUDE_MEM_PROVIDER": "gemini",
       "CLAUDE_MEM_GEMINI_API_KEY": "<GEMINI_API_KEY>",
       "CLAUDE_MEM_GEMINI_MODEL": "gemini-2.5-flash-lite"
     }
     ```
  2. Clear quota cooldown lock: Write `[]` to `~/.claude-mem/quota-cooldown.json` and reset `consecutiveFailures` in `~/.claude-mem/observer-health.json`.
  3. Reload worker without CLI restart: `curl -s -X POST http://127.0.0.1:37777/api/admin/restart`. Verify status via `curl -s http://127.0.0.1:37777/health`.
