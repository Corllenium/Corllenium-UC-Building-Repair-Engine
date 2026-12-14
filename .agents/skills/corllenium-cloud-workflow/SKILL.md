---
name: corllenium-cloud-workflow
description: Prepare Corllenium code work in Codex cloud, verify environment publication and fresh-task restoration, or route a bounded cloud coding task with source and tool checks.
---

Use this for Corllenium cloud setup, publication checks and cloud code assignments.
For ordinary local implementation, use the project's engineering workflow.

## Establish the actual execution surface

Identify the repository, owner/task, checkout root, origin, branch, revision and
dirty state. Read the current project's instructions. In the Hub, use
`config/project-map.json` and `docs/DOMAIN-ROUTING.md`; older receipts are history.

Check which tools this caller actually exposes. Installed instructions, a plugin
toggle and a successful invocation are different states. Reuse current auth and
explicit model/effort choices; do not add a vault entry without a named required
secret or variable. Report unavailable capabilities without inventing IDs or APIs.

| Work | Supported route |
|---|---|
| Managed task runtime/network diagnosis | Existing `environment_status` tool, when exposed; follow the installed managed-runtime skill |
| Publish a configured environment | Supported environment configuration UI/tool; inspect the existing attempt before retrying |
| Start an isolated fresh cloud task | Supported cloud environment picker/task API, with the selected environment and publication identity |
| Continue an existing task | Connected task tool or its existing chat, within the owner's authorization |
| CLI cloud task operations | Inspect `codex cloud --help` and selectable environments; use only advertised commands |
| Browser configuration UI | Connected Browser MCP or this harness's documented browser controls; use semantic controls and bounded observations |

The desktop/cloud CLIs checked on 27 October 2026 exposed task operations but
no environment Publish command. Recheck installed help before assuming this is
still true. A managed runtime-instance ID is not a CLI-selectable environment ID.
The verified web task launcher is `https://chatgpt.com/codex/cloud`: select
Work in > Cloud and the published environment before sending the task. Record
that selection and the resulting new task ID as launch provenance.
`create_remote_task` attached to an existing executor does not itself prove a
new workspace was restored from a published snapshot.

If a required tool is missing, finish independent preparation and identify the
specific connection/reload/pairing needed. Do not repeatedly launch alternate
clients, reinstall working tools, copy credentials or guess internal endpoints.
Keep native sandboxing and scoped tools; a missing connection does not justify
sandbox bypass. Role prompts alone do not provide filesystem or MCP isolation.
Use one browser client at a time. Reuse standing authorization; request new
approval only when the action's scope or required permission actually changes.

## Verify publication and restoration separately

Inspect the current attempt and actual repository selection. Distinguish saved
draft, publishing, published, failed and unknown. A success banner is publication
UI evidence; a running setup VM is runtime evidence. Capture the result, selected
environment/version if exposed and a screenshot when the interface permits it.
On disconnection or timeout, inspect the existing attempt when reconnected;
do not blindly publish again or create a duplicate environment.

For fresh restoration, record a new task identity and how it was launched from
the selected published environment. Verify the task's own checkout SHA, restored
tools/files, versions and resource limits. If launch provenance is absent,
report readiness of that instance and leave restoration unverified. Never use
a repeat check in the setup VM as fresh-restoration evidence.

For repair setup, read [references/repair.md](references/repair.md).

## Assign and manage code work

Use the task's source revision and scoped writable paths. Preserve dirty work;
never reset to an expected revision to make a check pass. A cloud checkout does
not contain later desktop work unless it was explicitly transferred or committed
and selected. Reuse the workspace already isolated by the platform.

Load the relevant project skill and tests only. Supply a bounded task brief with
owner/task ID, allowed source, input/output paths, tools, dependencies and checks.
Preserve the coordinator/two-execution-worker/reviewer ceiling and one global
heavy job. A reviewer needs source/evidence; editor work needs exclusive ownership.
Paperclip remains operational authority when available; do not invent a second
queue or imply a local receipt acquired a lease. State effective sandbox/tool
settings separately from agent-role instructions.

Run the appropriate checks and review the resulting diff/artifacts. Deliver a
short receipt: task and environment IDs, source revision/dirty state, actual
tools and model settings when exposed, commands/exit codes, outputs, resource
measurements and remaining unknowns. Report tool or hook time separately from
model time when those measurements exist; do not invent cost or token savings.
Do not push, deploy or publish product changes merely because a worker finished.
