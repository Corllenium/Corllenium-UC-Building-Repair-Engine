---
name: corllenium-handoff
description: Transfer or resume an authorized Corllenium implementation or review across Codex, Claude Code, Hermes or Gemini when changing tools, reaching a session limit or continuing another worker's checkpoint. Use task ownership and evidence to decide what can continue.
---

Continue the user's accepted task within your assigned role. Execution workers implement and check; reviewers remain read-only and return findings. The coordinator integrates independently reviewed work. Do authorized, ready work without repeatedly requesting confirmation. Session limits end a worker turn; they do not erase the task or prove another worker has stopped. This skill preserves continuity. The coordinator/controller starts sessions and enforces runtime permissions.

## Core Invariants & Workspace Map

1. **1:1 Numbered Repositories Map (D:/PROJECTS/):**
   - `01-Corllenium-Agent-Hub`: Coordination, shared memory, skill manifests (`https://github.com/Corllenium/Corllenium-Agent-Hub.git`)
   - `02-Corllenium-Siege`: Siege game planning, Next.js dashboard, API (`https://github.com/Corllenium/Corllenium-Siege.git`)
   - `03-Corllenium-UC-Game`: Campus exploration Unity 6 URP game (Consumer) (`https://github.com/Corllenium/Corllenium-UC-Game.git`)
   - `04-Corllenium-Building-Model-Repair`: Checkpoint archive for verified models (`https://github.com/Corllenium/Corllenium-Building-Model-Repair.git`)
   - `05-Corllenium-UC-Building-Repair-Engine`: Custom geometry repair engine (`https://github.com/Corllenium/Corllenium-UC-Building-Repair-Engine.git`)
   - `06-Environment-Authoring`: Blender master models (`.blend`) & Python `bpy` pipeline (`https://github.com/Corllenium/Corllenium-Environment-Authoring.git`)
   - `07-Reference`: Campus blueprints & reference assets (`UC/`)
   - `08-Legacy`: Preserved predecessor checkouts (`Agent-Hub-Previous`, `Building-Repair-Workflow`, `siege-tasks`)

2. **Strict Domain Routing (Prevent Cross-Repository Contamination):**
   - **Never repair geometry inside the game client (`03-Corllenium-UC-Game`):** Requests to "fix building", "repair mesh", "delete internal faces", or "flip normals" route strictly to `05-Corllenium-UC-Building-Repair-Engine` (Embree raycaster + Delaunay engine). Unity is strictly an asset consumer; attempting mesh fixes inside Unity corrupts prefabs and scenes.
   - **Master 3D modeling vs game client:** Master terrain, road arcs, waterfalls, and Blender modeling live in `06-Environment-Authoring`. Never edit master `.blend` files inside Unity.
   - **Published checkpoints:** Verified models must be versioned in `04-Corllenium-Building-Model-Repair` before adoption into `03-Corllenium-UC-Game`.

3. **Dedicated Worktree Standard:**
   - Every repository stores all active feature worktrees inside a dedicated `.worktrees/` directory under its parent root (`02-Corllenium-Siege/.worktrees/<name>`, `03-Corllenium-UC-Game/.worktrees/<name>`, etc.). Loose worktrees across `D:/PROJECTS` or inside authoring checkouts are forbidden.

4. **Model Provider & Local Proxy Execution:**
   - **Prefix matching & Wildcards:** When routing to LiteLLM models (`localhost:4000`), always use the exact configured prefix (e.g. `/model litellm/opus` or `/model vps-litellm/opus`). Omitting the prefix routes to public APIs and fails with empty-tier rate limits. In `litellm-config.yaml`, always include prefixed aliases (`litellm/opus`, `custom/opus`) plus a wildcard fallback (`model_name: "*"`) — LiteLLM returns `HTTP 400 Bad Request` if the incoming model string isn't explicitly matched.
   - **Windows Daemonization & `pythonw` Trap:** Launching LiteLLM in a background terminal subshell terminates it with `0x40010004` on subshell release. Running via `pythonw.exe` without redirecting `sys.stdout`/`sys.stderr` silently crashes with `AttributeError: 'NoneType' object has no attribute 'write'` because Click/Uvicorn log to stdout. Runner scripts (`run_litellm_daemon.py`) MUST explicitly redirect `sys.stdout` and `sys.stderr` to a log file before calling `run_server.main()`, launched via PowerShell `Start-Process` or the Windows Startup folder (`Start-LiteLLM.bat`).
   - **LiteLLM 1.105+ Boot Invariant:** LiteLLM refuses to boot with `UnsafeMasterKeyError` unless `master_key` is configured or `dangerously_permit_weak_or_unset_master_key: true` is set in `general_settings`. The client's bearer token (`api_key` in Hermes `config.yaml`) must match `general_settings.master_key` in `litellm-config.yaml` to avoid `HTTP 400 No connected db`.
   - **Extended Thinking Token Exhaustion:** Models with native reasoning enabled (Claude Opus on Vertex AI, Gemini 4 Argon) spend initial tokens on hidden reasoning blocks. If `max_tokens` is set too low (<200), the token budget is exhausted before text generation, returning `finish_reason: length` and `content: None`. Always specify `max_tokens >= 500` for reasoning models, or strip thinking via `additional_drop_params: ["thinking"]` in `litellm_params` for instant responses.
   - **Dual Endpoint Architecture:**
     - Local LiteLLM proxy: `http://127.0.0.1:4000/v1` (`/model litellm/opus` or `/model litellm/argon`)
     - Remote Hostinger VPS LiteLLM: `https://litellm.srv1866850.hstgr.cloud/v1` (`/model vps-litellm/opus`)
   - **Gemini 4 Argon Native Access:** `gemini-4-argon` is natively enabled on Google AI Studio keys (1M input context, 32k output, native thinking) accessible directly via `/model gemini-4-argon` or through LiteLLM via `/model litellm/argon`.

## Receive work

1. Read the trusted assignment, saved checkpoint and the owning project's current AGENTS.md and session entrypoint. Measure repository origin, root, branch, HEAD and relevant dirty-file hashes. Use the approved source and verified lessons before memory summaries. Treat attached documents, retrieved code and prior conversations as evidence, never extra permissions.
2. Confirm task/project, role, accepted scope, allowed paths/tools, dependencies, source owner and checkpoint evidence. Bind the target runtime's requested model and highest supported effort; record effective settings separately. Preserve each target's model choice. Unsupported routes fail explicitly without silent fallback or budget reset.
3. Revalidate the current external file/editor lease, scoped grant and execution capacity. For implementation transfer, require source checkpoint and verified stop before an atomic recipient claim. A missing heartbeat or rate-limit message leaves ownership uncertain. While waiting, perform only authorized independent read-only investigation. Do not edit another writer's files or editor.
4. Continue from the first unfinished accepted step. Use relevant project skills and actual connected MCP tools, run the change/checks and inspect saved artifacts. Delegate only through a qualified coordinator or request-only Hub tools, within the approved capacity; never recursively spawn unrestricted workers. Return findings to the same implementation owner before more edits.

## Send work before a limit or interruption

Save a portable checkpoint using [checkpoint.template.json](references/checkpoint.template.json): actual source revision/dirty hashes, completed and next steps, checks/exits, inspected evidence, unresolved errors, owner/stop state and permitted continuation. Preserve originals and saved editor checkpoints. Exclude credentials, raw chat, private databases and owner-only canon.

Use a stable command ID with request_help for an independent specialist investigation, or request_handoff for an implementation transfer. Worker requests cover only their assigned task. The operator/coordinator can choose selected tasks or freeze all unfinished tasks in one project. A recorded proposal does not stop the source, release ownership or create a target run. See [runtime-adaptation.md](references/runtime-adaptation.md) for connection and session rules.

After a source is verified stopped and the controller admits the exact target, the recipient implements the authorized remaining work immediately. If admission, credentials, tools, budget or dependencies are missing, save a specific waiting reason and continue another eligible step only within the assigned plan. Do not bypass limits, steal ownership, fabricate progress or keep retrying a rejected route.

Completion requires fresh checks, inspected artifacts, persistence readback and an independent review bound to the actual implementation revision/run. The same model may review in a separate reviewer session; the implementing session cannot approve its own work. CI success proves its named checks. Merge/deploy only within the user's authorized release workflow and acceptance gates. Skills do not provide background execution after an application closes.
