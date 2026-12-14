# Adapt the portable handoff to your runtime

The same SKILL.md and references work across coding tools. Project rules remain
scoped to the verified project; a global skill does not grant access to other roots.
The Hub operational authority is Paperclip. Git-backed setup packets and the fixture
gateway are continuity/proposal records, not another writable task/run authority.

## Discovery

- Codex: project .agents/skills/corllenium-handoff or installed skills under the
  current CODEX_HOME. Invoke $corllenium-handoff when explicit selection helps.
- Claude Code: .claude/skills/corllenium-handoff in the project or user home.
  Invoke /corllenium-handoff; the skill may also be selected by its description.
- Gemini CLI: .agents/skills/corllenium-handoff is the documented interoperable
  alias; .gemini/skills is also supported. Refresh skills in an existing session.
- Hermes: skills/corllenium-handoff in the exact isolated HERMES_HOME. The coordinator
  profile builder selects it with the task's other role skills. Do not inherit all
  global skills/plugins/MCP servers into a restricted execution profile.

Global installation makes files available. Discovery/readback, tool connection and
actual model execution must be measured separately. Do not claim another device
has the skill merely because a GitHub packet or branch is published. Phone users
fetch the approved branch and read the project skill before their scoped assignment.

## Task-scoped tools

Reuse agent-team/skills-pack/tools/worker_scope_mcp.py from the verified Hub revision.
The trusted assignment file must stay outside worker write scope. The coordinator
supplies handoffRequests: true, bounded limits and a private scoped worker grant.
The builder includes list_handoffs, request_help and request_handoff only for that
opt-in. They record the assigned task's request; they do not launch, stop or release.
Use the existing private gateway binding; credentials never belong in the checkpoint,
prompt, shared skill, Git or receipts. Never substitute the operator token.

Each runtime's native MCP configuration must bind that same stdio server to the
exact assignment and private child environment. A skill cannot create a missing
MCP connection or enforce a filesystem boundary. Existing editor/native integrations
require separately verified project identity and exclusive ownership. Direct Unity
HTTP bridge access is forbidden. Do not duplicate the established memory/index stack.

## New or existing session

Default to a new isolated session with a compact task packet. Existing reuse requires
an exact coordinator-registered idle ID with the same project, role, runtime and
profile/home/store. Never use latest, titles, ID prefixes, unrelated current chats,
foreign-session imports or a fake session ID supplied by a prompt. Hermes can follow
compression lineage: validate the current tip and actual final persisted result ID.
Stored model/provider restoration must match the approved target contract. Native
ended_at alone does not mean the operational task is complete.

Source transport contracts are in Hub docs/handoffs/multi-runtime-handoffs.md and
hermes-session-contract.md. The native isolated launcher currently supports fresh
sessions; existing resume delivery is a separate HERMES-01 adapter assignment.
At the 2026-10-14 source checkpoint, all six live runtime delivery adapters remained
pending qualification. Read the current task-bound qualification receipt before
continuing; this historical status cannot override a later verified adapter. The Gemini
pilot's ten attempts are exhausted; a handoff does not reopen that pilot budget.

## Dual-Endpoint Model Proxy Configuration (Local & Hostinger VPS)

Corllenium uses dual-endpoint LiteLLM routing for high-reasoning models across all 6 seats:
1. **Local LiteLLM Proxy (`localhost:4000`):**
   - Config: `D:/PROJECTS/01-Corllenium-Agent-Hub/hermes-opus-setup/litellm-config.yaml`
   - Daemon runner: `run_litellm_daemon.py` (redirects `sys.stdout`/`sys.stderr` to `daemon_out.log` to prevent `pythonw` `NoneType` crashes).
   - Startup: Auto-starts via `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Start-LiteLLM.bat`.
   - Manual Desktop Shortcut: `C:\Users\Future26\Desktop\Start-LiteLLM-Opus.bat`.
   - Health check: `GET http://127.0.0.1:4000/health/liveliness` -> `"I'm alive!"`
   - Master Key Invariant: `general_settings.master_key: sk-litellm-master-proxy` with `dangerously_permit_weak_or_unset_master_key: true`.
2. **Hostinger VPS LiteLLM (`litellm.srv1866850.hstgr.cloud`):**
   - Endpoint: `https://litellm.srv1866850.hstgr.cloud/v1`
   - Used for remote/cloud stability and phone bridge offloading.
   - Verified models: `opus`, `claude-opus-5-5`.
3. **Model Selection in Hermes:**
   - Local Opus: `/model litellm/opus`
   - VPS Opus: `/model vps-litellm/opus`
   - Gemini 4 Argon: `/model gemini-4-argon` (direct) or `/model litellm/argon` (proxy)
   - Gemini Flash: `/model gemini-3.8-flash`

## Receiver prompt

Use corllenium-handoff. Read the trusted task packet and checkpoint at the supplied
source reference. Measure the actual checkout. Validate scope, source stop, ownership,
model route and limits. Continue the authorized unfinished steps and run/inspect their
checks. Return a sanitized receipt and exact revision for an independent review. If a
required binding is unavailable, preserve the checkpoint and report its waiting reason.

## Reviewer prompt

Use corllenium-handoff in an independent read-only reviewer session. Review the actual
submitted revision and evidence against acceptance checks. Report actionable path/line
findings to its owner and distinguish verified checks from missing runtime or visual
proof. Do not fix source, approve your own prior implementation or fabricate evidence.
