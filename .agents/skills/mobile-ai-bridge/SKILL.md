---
name: mobile-ai-bridge
description: "Use when debugging mobile-to-desktop AI session bridges."
version: 1.0.0
---

# Mobile AI Bridge

Procedures and diagnostics for operating and debugging mobile-to-desktop AI session bridges (such as mobile ChatGPT/Claude communicating with PC tools, Remote Desktop Commander, or Hermes Phone Sessions).

## Multi-Component Architecture

A mobile-to-desktop bridge spans five distinct component boundaries:
1. **Mobile Chat Client (Cloud LLM)**: Receives user text and camera/gallery uploads; executes actions/tools against the remote endpoint.
2. **Remote Desktop Connector**: Executes commands and file tools on the PC as the host user.
3. **Ingestion Queue (`incoming/`)**: Staging directory for message JSON payloads and receipts.
4. **Archive Engine**: Validates SHA-256 digests, converts payloads to receipts, and indexes messages and assets under `chats/<dated-folder>/`.
5. **Desktop Surface (Hermes Plugin)**: Polls archive REST endpoints and renders conversation timelines, images, and command job runners.

## Diagnostic Procedure

When a message, attachment, or command fails to reflect in desktop session records, trace sequentially through the component boundaries:

### Step 1: Verify Remote Connector Daemon Liveness & Reconnection
Verify that the host remote connector daemon is actually running and connected to the remote hub:
- Check for running processes with `desktop-commander` or `remote-desktop` in their command line.
- **Process Inspection in MSYS Bash (CommandLine & Variable Expansion Trap)**: In Windows environments running under MSYS bash, standard `Get-Process | Select-Object CommandLine` frequently returns empty command lines. Use `Get-CimInstance Win32_Process`. However, passing inline PowerShell code containing `$_` through bash causes bash parameter expansion to replace `$_` with the last argument of the preceding shell command, resulting in command-not-found errors (`The term '/d/PROJECTS/...' is not recognized`). Execute WMI/CIM queries inside a Python script via `subprocess.run` or avoid `$_` by using named variables.
- **Daemon Lifecycle & Silent Exit**: If the background daemon terminates (e.g. from terminal closure or system idle), ChatGPT on the mobile app silently loses connectivity to the device (`LAPTOP-P5T9638M`).
- **Restarting the Daemon**: Relaunch via `npx -y @wonderwhy-er/desktop-commander@latest remote --disable-no-sleep` in the background with `persist_on_release=true`. Credentials persist under `~/.desktop-commander-device/device.json`, allowing the daemon to automatically restore the session (`Session restored`, `Channel subscribed`, `Device marked as online`) without re-authentication.
- **Reconnecting the Mobile Chat**: Once the daemon is online, ChatGPT on mobile does not automatically detect the recovery mid-thread until prompted. Instruct the mobile assistant:
  `@Remote Desktop Commander On <DeviceName>, resume recording for <Title> (<chatId>). Save my messages and replies.`

### Step 2: Trace Remote Tool Call Execution & Turn Gaps
Inspect the connector's raw tool history to observe what the mobile LLM actually attempted:
- Check `~/.claude-server-commander/tool-history.jsonl` or the bridge process logs.
- Note whether the model called file-writing or process-starting tools, and verify the exact arguments passed.
- **Uncommitted Assistant Replies (Turn Gap)**: Mobile LLMs frequently save the user's turn (`role: "user"`) and even read context files (`conversation.md`), but fail to execute the final save command for their own generated reply. If the desktop session ends on a user turn with no subsequent assistant record, check whether the assistant tool call was executed. If missing, prompt the mobile assistant: *"Save your completed reply to this session."*
- **Session Registration Check**: Conversations only appear in desktop views after `response-inbox.mjs new --title ...` creates `chat.json`. Unregistered chats cannot be discovered by the desktop scanner.

### Step 3: Inspect Ingestion Payloads
Verify the state of the payload in the `incoming/` directory:
- If `incoming/<eventId>.json` exists as a receipt (`"kind": "phone-response-save-receipt"`), the archive engine processed it.
- If it contains `"attachments": []`, the model explicitly omitted attachments.
- If the payload is unparsed or missing, check tool call outputs for syntax or write-permission errors.

### Step 4: Check Mobile Multimodal Attachment Boundaries
- **Cloud CDN Sandbox & User Misconception**: When a user attaches a photo via the paperclip in a mobile app (e.g. ChatGPT), the image resides in the provider's private cloud CDN (`files.oaiusercontent.com`). Users often assume this automatically uploads to their external storage (such as Supabase). In reality, the mobile app does NOT push in-chat attachments to Supabase, and the LLM has no local device filesystem access to upload them. The bridge is strictly a downstream consumer (Option A downloader or Option B file reader), not a mobile upload hook.
- **Supabase Storage Confusion**: Even if a Supabase project/bucket is configured in `bridge-config.json`, the bridge downloader is purely reactive — it cannot pull assets unless an explicit public or signed HTTPS URL is pasted directly into the chat prompt. It does not auto-poll or sync the bucket.
- **Hallucinated Base64 Trap**: LLMs asked to send image bytes will often generate synthetic base64 containing valid magic headers (`/9j/...`) followed by hallucinated text. Enforce rules requiring real public/signed HTTPS URLs or explicit local file paths rather than inline model base64.
- **Valid Attachment Intake Paths**:
  - *Option A (Cloud / Supabase URL)*: The user uploads to an accessible URL (e.g. Supabase Storage bucket) and pastes the link in chat. The bridge downloads it via `fetch-to-pc.ps1`.
  - *Option B (Local Sync)*: The user syncs the photo to a local PC folder (e.g. `incoming/` via Phone Link, Quick Share, or cloud drive) and references the local path in `sourceFile`.
  - *Option C (Companion Capture)*: An on-device companion app (such as Phone Bridge with MediaProjection) captures the screen directly and transmits the frame to the bridge daemon.

### Step 5: Validate Asset Hashes and Storage Invariants
Verify that stored assets meet desktop reader constraints:
- Path must reside in `chats/<chat-folder>/assets/<sha256>.<ext>`.
- File name must strictly match `<sha256>.<png|jpg|gif|webp>`.
- Computed `sha256(bytes)` must match the filename and metadata digest; mismatched hashes trigger immediate validation rejections (`stored_photo_changed`).
- **Archive Message Content Storage Invariant (`response.md` vs `message.json`)**: In the phone response archive schema (`chats/<folder>/messages/<messageId>/`), `message.json` contains metadata only (`version`, `chatId`, `messageId`, `sequence`, `role`, `createdAt`, `digest`, `textSha256`, `attachments`). The message text is stored separately in `response.md` (or compiled into `hermes-session.json`). Reading `.get('text')` from `message.json` returns `None`/empty, falsely suggesting that captured turns are blank. Inspect `response.md` or parse `hermes-session.json` directly.
- **Path Semantics for Native Windows Utilities**: When executing Python or Node scripts against archive paths from MSYS bash, pass native forward-slash paths (`D:/...`), not MSYS virtual drive paths (`/d/...`), which cause immediate `FileNotFoundError: [WinError 3]`.

### Step 6: Verify Desktop Plugin API & Configuration State
Confirm the archive engine and plugin API serve the record:
- **Missing State / Config Directory Crash Trap**: If `%LOCALAPPDATA%\PhoneSessionControl\config.json` is missing or purged (e.g. during disk cleanups or profile migrations), `Control.__init__` raises `FileNotFoundError`. The FastAPI server catches this and returns `409 Conflict: Archive or configuration unavailable: FileNotFoundError`, crashing the entire desktop UI (`Connection unavailable`). Re-run `scripts/install-session-control.py` to regenerate the runner config and restore permissions.
- Query the REST endpoint: `GET /api/plugins/phone-session-control/sessions/<chatId>`
- Query the asset endpoint: `GET /api/plugins/phone-session-control/sessions/<chatId>/assets/<assetFile>`
- If testing route endpoints via Python script, use `fastapi.testclient.TestClient(app)` rather than invoking route functions directly — parameters with FastAPI defaults like `before: Optional[int] = Query(None, ge=1)` retain their `Query` object rather than `None` when called directly in Python, resulting in type errors during comparison (`int < Query`).
- If the API returns HTTP 400/409, inspect server logs (`~/.hermes/logs/gui.log` or `agent.log`) for validation error codes (`invalid_asset_name`, `unsupported_asset_storage`).

### Step 7: Desktop UI Polling, Ordering & Deployment Pitfalls
When inspecting and updating desktop companion plugins (e.g. Hermes Phone Session Control):
- **Opt-In Marker File Trap (`.hermes-package.json`)**: In Hermes Desktop runtime loader, if a folder in `desktop-plugins/<id>/` contains a `.hermes-package.json` marker, Electron classifies it as an opt-in agent package (`defaultEnabled: false`), keeping it dormant until toggled in Settings → Plugins. Removing `.hermes-package.json` treats it as a standalone plugin that is active by default.
- **Session List Recency & "Stuck on Yesterday" Perception**: Displaying `session.createdAt` on session list buttons makes ongoing multi-day conversations look dead or un-updated (displaying e.g. "9/28/2026" even when active today). Always derive `lastMessageAt` and `messageCount` by scanning `messages/`, display relative active times ("Active just now", `X msgs`), and sort the session list by `lastMessageAt` descending so the phone conversation actively receiving turns jumps to the top.
- **Dual-Path Plugin Deployment Trap**: In Hermes desktop, unified plugins have their package source under `~/.hermes/plugins/<id>/desktop/plugin.js`, but the Electron renderer exclusively reads and hot-reloads from `~/.hermes/desktop-plugins/<id>/plugin.js`. Editing only the `plugins/<id>/desktop/` copy will result in the app continuing to serve stale JavaScript. Always copy or write the updated code directly into `~/.hermes/desktop-plugins/<id>/plugin.js`, then notify the user to press `Ctrl+R` (or Cmd/Ctrl+K → *Reload desktop plugins*).
- **Omit `document.hidden` in Local Polling**: In Electron apps, navigating between panes or switching focus often leaves `document.hidden === true`. Gating the polling loop on `document.hidden` silently kills background updates and leaves the conversation blank. Polling a local loopback REST API every 2s is virtually zero-cost; drop `document.hidden` and always provide a manual `↻ Refresh` button.
- **Avoid Stale Delta Cursors**: Polling via `?after=<max_seq>` prevents retro-attached assets, metadata updates, and out-of-order replies from reflecting on already-fetched sequences. For standard session lengths, request the latest complete window (`limit=100`) so edits to existing messages propagate immediately without requiring component remounts.
- **Newest-First (Descending) Display Hierarchy**: Chronological (ascending) order pushes the active turn to the bottom, forcing tedious scrolling and making new replies appear missing. Default to descending sequence order (`b.sequence - a.sequence`) so the latest prompt and response sit immediately visible at the top.
- **Multi-Level Search Requirements**: Provide search filtering at both levels: a sidebar input to filter sessions by title or ID, and an inline conversation toolbar to filter message text across turns.
- **Live Connection & Recording State Indicators & Backend Stale-Module Fallback**: Mobile assistants easily lose track of remote recording between conversations. Provide real-time bridge indicators (Green: connected/active within recent threshold, Amber: server live but idle, Red: connector offline) calculated from connector process state and `tool-history.jsonl` event freshness. Include a one-click "Copy Activation Prompt" button bound to the session's `chatId` so users can instantly paste the prompt into their mobile chat to resume or backfill unrecorded turns.
  *Backend Reload Invariant*: When adding new backend endpoints or status properties to `dashboard/plugin_api.py`, remember that the host Python web server (`hermes serve`) loads modules at boot and does NOT hot-reload on disk edits. If the UI strictly checks `bridge?.connected` without a fallback, an un-restarted backend returns `undefined`, causing the UI to falsely render a red "Disconnected" status. Always provide a client-side fallback (evaluating existing session/message activity recency or count) so the indicator remains accurate before a server restart.
- **Private Repository CI/CD Startup Failures**: On GitHub Actions, runs on private repositories fail immediately at `startup_failure` (0s duration, no runner logs generated) when account Actions compute minutes are exhausted or unconfigured. Verify test execution locally (`npm test`) to confirm code validity before troubleshooting workflow yaml syntax.

### Step 8: Cross-Account Mobile Pairing & Direct QR Bridging
When bridging mobile assistants (e.g. mobile Codex) running under Account A to a desktop running under Account B (or headless):
- **Official Pairing Identity Lock & Codex Scanner Trap**: Official OpenAI/Codex QR pairing uses an Auth0 Device Authorization Grant (`RFC 8628`) bound to the scanning user's Auth0 session. If Account A scans a code generated on Account B, it fails with an identity mismatch. Furthermore, the built-in "Pair" scanner inside the Codex mobile app strictly expects official `auth0.openai.com` URLs — scanning any custom QR with the Codex app's "Pair" button immediately fails. Instruct the user to scan custom bridge QR codes using their phone's native **Camera app**, Google Lens, or mobile browser, never the Codex in-app pair scanner.
- **Account-Agnostic QR Companion Architecture**: Instead of attempting Auth0 credential forging, use a local/LAN QR companion bridge:
  1. Resolve local outbound LAN IP programmatically (e.g. via UDP probe to `8.8.8.8:80`, avoiding loopback `127.0.0.1` which phones cannot reach).
  2. Desktop spins up a lightweight HTTP server on `0.0.0.0:<port>` and renders a QR code encoding `http://<lan-ip>:<port>/?token=<token>`. Deliver the QR inline to Hermes chat via `MEDIA:/absolute/path/to/qr.png` or an interactive widget `::preview{file="path.html"}`.
  3. Mobile device scans the QR code in camera/browser.
  4. The phone connects via direct HTTP/WebSocket, allowing prompts and raw camera/gallery uploads to stream directly into the active Hermes session, bypassing OpenAI's cloud CDN attachment lock and cross-account restrictions entirely.
- **Automated Cloud Bucket Sync (Supabase Storage Daemon)**: For hands-free intake of design assets (e.g. character renders from Leonardo.ai or 3D models) without pasting URLs turn-by-turn:
  - Run a lightweight background sync daemon (`supabase-sync-daemon.mjs`) that polls the designated Supabase bucket (e.g. `character-designs`), downloads new objects into `chats/<active>/assets/`, records SHA-256 transfer receipts, and runs `inbox.organize()`.
  - Provide a one-click `[ ☁ Sync Supabase ]` button in the desktop UI so users can trigger an immediate on-demand sync cycle.
- **Remote Configuration Engine**: Allow mobile Codex to safely transmit and apply desktop presets, build scripts, or workspace settings through validated JSON payloads (`src/config-applier.mjs`) targeting `%LOCALAPPDATA%\PhoneSessionControl\config.json` without requiring desktop login credentials.
- **Inbox Storage Integrity Invariant**: In `ResponseInbox.save()`:
  - When saving photo uploads, pass `{ name, mimeType, base64: buffer.toString('base64') }` into `attachments`. Incomplete or mock JPEGs fail `invalid_photo_bytes` because JPEG magic verification strictly checks both `FF D8` header and `FF D9` footer bytes.
  - Never pre-create an empty directory under `chats/<folder>/messages/<eventId>/` before writing `message.json`. `readChat()` scans all subdirectories and fails with `message_storage_incomplete` if any folder lacks `message.json`.

### Step 9: Desktop Codex Sandbox Provisioning & Marker Invariants
When configuring or relocating desktop Codex workers (e.g. `runtime/desktop-codex` or `PHONE RUNNER` under `D:\SOFTWARE\CODEX DATA`):
- **Sandbox Setup Marker Corruption Trap (`setup_marker.json`)**: On Windows, Codex sandboxed execution (`--sandbox workspace-write`) requires `.sandbox/setup_marker.json`. If this file is missing or reduced to 0 bytes, Codex attempts full provisioning (`codex-windows-sandbox-setup.exe`), which attempts a destructive lock on `.sandbox-bin` that fails with:
  `helper_sandbox_lock_failed: lock sandbox bin dir \\?\... failed: open directory ...`
  This leaves `setup_marker.json` empty, causing all subsequent shell commands in Codex to hang at `PreToolUse` or abort with `sandbox setup required: sandbox setup marker missing or incompatible`.
- **Reconciliation & Incremental ACL Recovery**:
  1. Confirm local accounts `CodexSandboxOffline` and `CodexSandboxOnline` exist (`net user CodexSandboxOffline`).
  2. Ensure `.sandbox-secrets/sandbox_users.json` contains encrypted password credentials for both users.
  3. Populate `.sandbox/setup_marker.json` with valid metadata:
     ```json
     {
       "version": 5,
       "offline_username": "CodexSandboxOffline",
       "online_username": "CodexSandboxOnline",
       "created_at": "2026-10-01T00:00:00.000000000+00:00",
       "proxy_ports": [],
       "allow_local_binding": false,
       "read_roots": [],
       "write_roots": []
     }
     ```
  4. Remove any stale `.sandbox/setup_error.json`.
  5. With a valid marker present, Codex skips the destructive directory lock and executes in `read-acls-only` refresh mode, dynamically granting write ACEs to the workspace/worktree without failing.

### Step 10: Multi-Channel Coordination & Cloud Queue vs Direct Commander Fallback
When coordinating work between a mobile assistant (e.g. Phone Codex / Astra) and a desktop executor (Hermes):
- **Differentiate Active Transport Routes**: Do not mistake a missing cloud database table for total bridge failure. The mobile assistant often has access to multiple parallel routes:
  1. *Direct Remote Connector*: The `@wonderwhy-er/desktop-commander` connection operates independently of cloud databases. Check `~/.claude-server-commander/tool-history.jsonl` to see live inspection probes, file reads, or commands executed by the mobile client in real time.
  2. *Cloud Coordination Queue (Supabase / HTTPS Broker)*: Automated pollers (`phone-agent-poller`, `coordination-cli.mjs`) require dedicated schema tables (`phone_bridge_coordination`, `phone_bridge_agent_jobs`). If legacy Supabase mirror scripts return `cloud_http_404` or `cloud_http_402` (paused project) or `cloud_images_not_configured`, fall back in `refresh_cloud()` to the active HTTPS coordination broker (`inspect_gateway_and_broker()`) and return an `'empty'` state for unconfigured image cloud sync rather than raising HTTP 400 errors on UI Refresh clicks.
  3. *File-Based & Continuous Daemon Exchange*: Run a persistent background daemon (`persist_on_release=true`) that polls both the online HTTPS coordination broker (`queuedForHermes` / `blockedPhoneTasks`) and local trigger queues (`phone-trigger-queue.json`) every few seconds, claims tasks (`broadcast_takeover`), spawns local CLI workers with automatic complexity effort scaling and quota failover, and posts completion receipts back to the broker so cloud-side Phone Codex continues working even when the mobile device disconnects.
  4. *Surfacing Live Cloud-Side & Remote Desktop Commander Progress in Desktop Team Supervisors*: When a desktop session dispatches an async task to a cloud mobile worker (`phone-codex`), keep the newest active run per session in `status = "running"` (rather than a static `"queued_phone"` state that is excluded from active-worker filters) until its completion receipt (`*-result.md`) lands on disk. Stream both `origin == "phone"` progress messages from the coordination broker `inbox` and recent tool calls from `~/.claude-server-commander/tool-history.jsonl` directly into the run's `last_log_lines`. If `tool-history.jsonl` was modified within the last 15 minutes and no `phone-codex` run is currently marked `"running"`, auto-register a live `"running"` entry so mobile activity appears in desktop team views without manual packet creation. Additionally, whenever a desktop session starts or changes project/mode/workers, send a rate-limited sync ping to the coordination broker (`operation: "send"`) so the mobile session sees live desktop state immediately.
- **Enforce Single Implementation Ownership**:
  - The mobile assistant (Phone Codex / Phone Astra) acts as **planner and reviewer** (setting acceptance criteria, reading current repo context, checking test evidence).
  - The desktop agent (Hermes) acts as **isolated executor** (working in an isolated worktree/profile, executing TDD, running builds/tests, and generating verifiable receipts with command outputs and commit SHAs).
  - Never allow both agents to modify the same branch or uncommitted checkout concurrently.
- **Live Verification Procedure for Mobile Session Ingestion**:
  When asked to confirm that a new mobile ChatGPT/Codex conversation is actively landing and recording in Phone Sessions:
  1. *Daemon Liveness*: Inspect PID and running status via `remote-device-status.json` or `Get-CimInstance Win32_Process` for `desktop-commander`.
  2. *Live Tool Telemetry*: Read the tail of `~/.claude-server-commander/tool-history.jsonl` to check for recent `response-inbox.mjs new` and `save` operations.
  3. *Chat Manifest Discovery*: List `chats/` sorted by directory modified time descending; read the newest `chat.json` to extract `chatId`, `title`, and `createdAt`.
  4. *Turn Completeness Check*: Verify the total count in `hermes-session.json`. Check the newest entry in `messages/<latest>/response.md` to confirm the assistant's reply was committed after the user's turn (closing the turn gap).
  5. *Sync Independence*: Distinguish local disk archive success (which is authoritative for desktop reading) from downstream cloud/Supabase sync (which may fail independently without invalidating local session capture).

## Recovery Actions

### Retro-Attaching an Unlinked Asset
When an image exists on disk or was received without being linked to the chat message:
1. Copy or move the verified image into `chats/<session-folder>/assets/<sha256>.<ext>`.
2. Edit `chats/<session-folder>/messages/<messageId>/message.json` to include the attachment object:
   ```json
   {
     "name": "photo.jpg",
     "file": "<sha256>.jpg",
     "storage": "chat-assets",
     "mimeType": "image/jpeg",
     "bytes": <file-size>,
     "sha256": "<sha256>"
   }
   ```
3. Run the archive organizer (e.g. `response-inbox.mjs organize`) to rebuild `conversation.html`, `conversation.md`, and `hermes-session.json`.

### Step 11: Multi-Repo Pipeline Routing & Hub-Centric Handoff
When the mobile assistant receives a task prompt (e.g. "fix this building", "update terrain", "tweak gameplay"):
- **Anti-Contamination Rule:** Never assume a 3D model repair or asset edit belongs in the consumer game repo (`03-Corllenium-UC-Game`). Hacking meshes inside Unity corrupts game scenes and prefabs.
- **Consult `01-Corllenium-Agent-Hub` First:** Always read `config/project-map.json` and `docs/DOMAIN-ROUTING.md` from `Corllenium-Agent-Hub`:
  - *Building / Geometry Repair (internal faces, gridlines, normals)* $\rightarrow$ `05-Corllenium-UC-Building-Repair-Engine`
  - *Blender 3D Authoring (master .blend, terrain, roads, bpy scripts)* $\rightarrow$ `06-Environment-Authoring`
  - *Unity Game Client (gameplay, tour UI, WebGL build)* $\rightarrow$ `03-Corllenium-UC-Game` (consumes verified assets only)
  - *Siege Game Planning / Dashboard* $\rightarrow$ `02-Corllenium-Siege`
  - *Cross-session memory and coordination* $\rightarrow$ `01-Corllenium-Agent-Hub`
- **Scope Mobile Handoff to the Exact Repository:** Specify the canonical numbered directory (`01` through `08`) and GitHub repository in the handoff brief or task queue payload. When the desktop agent (Hermes or Desktop Codex) wakes up, it claims the task and works strictly in the designated workspace.
