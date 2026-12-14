---
name: rea-research-wiki
description: Use when researching an existing app or website with REA and compiling source-backed findings into a project wiki for feature discovery or an independent implementation.
---

# REA research wiki

Combine REA's runtime and artifact Evidence with the installed llm-wiki workflow.
Read the installed reverse-engineer-anything skill for the tool-specific contract.
Use the existing wiki skill; this skill adds the REA-to-wiki handoff and the
lifecycle conventions from the user's LLM Wiki v2 source.

## Begin

Read the project's AGENTS.md, wiki/SCHEMA.md, wiki/index.md, recent wiki/log.md,
and research/rea.json when present. Use the configured project wiki rather
than the wiki skill's home-directory default. Follow the user's current scope:
configuration, research, and product implementation are distinct deliverables.

Find REA in the active tool inventory. When no live MCP tools are exposed,
use the installed CLI from the project configuration. Registration and doctor
success alone do not prove a live client connection. Use the pinned package;
do not rerun setup or install native decompilers for ordinary website research.

## Observe the website

Use a dedicated browser profile with loopback CDP and an explicit port.
Prefer public pages and documentation first. For authenticated workflows,
use a user-authorized session and synthetic examples. Do not submit tax
filings, payments, account changes, or customer messages as research.

For a project with research/rea.json, a CLI capture uses:

```powershell
$config = Get-Content ./research/rea.json -Raw | ConvertFrom-Json
& $config.runtime.node $config.runtime.entry list-browser-targets $config.browser.cdp_endpoint --allowed-origins https://taxumo.com --json
& $config.runtime.node $config.runtime.entry inspect-web-page $config.browser.cdp_endpoint TARGET_ID --allowed-origins https://taxumo.com --include-accessibility-text --include-script-sources --json
```

Replace the example origin with the authorized target's exact origin and
TARGET_ID with the actual discovery result. CLI array flags take values such
as a single origin, not a JSON array string. MCP uses its advertised array
schema. Check installed --help when supplying multiple values.

Save complete Evidence JSON. Use capture-web-screenshot for a visual artifact,
analyze-web-bundle for delivered script evidence, and export-web-scripts then
analyze-javascript-application for static analysis when needed. Inspect output
coverage and limitations before describing a result. REA's passive CDP tools
observe; browser/user controls perform navigation and interactions.

## Compile and maintain

Keep immutable snapshots in wiki/raw/ and raw REA output in evidence/. Record
source URL, UTC capture time, access scope, SHA-256, and collection method.
Private captures and financial records stay excluded from Git and public
summaries. Never retain cookies, authorization headers, or tokens in the wiki.

Give every feature or architecture claim one evidence label:
observed, documented, inferred, proposed, or unknown. Marketing is documented
evidence of an advertised capability, not proof of working behavior.
A public website's stack does not establish its signed-in app or backend.

Compile a feature matrix, screen/workflow map, record-field inventory, observed
technical signals, unknowns, and implementation options appropriate to the
request. Attach evidence IDs or source paths to each nontrivial claim.

Maintain created/updated dates, confidence with a reason, typed relationships,
and supersedes links for changed claims. Confidence is editorial, not a
measured probability. Preserve contradictions until stronger evidence resolves
them. Mark stale findings for recheck; do not delete tax records under a
retention heuristic. Update the index and append the research log.

Use Markdown and ordinary search at this scale. Add graph databases, vector
search, hooks, or automated ingestion only for a demonstrated need. Reuse the
user's existing memory tooling; do not install another memory service because
the gist mentions one. Verify tax rules against current official jurisdiction
sources before implementing calculations or compliance claims.
