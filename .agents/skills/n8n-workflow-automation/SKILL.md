---
name: n8n-workflow-automation
description: Use when managing n8n workflows, instances, or REST APIs.
version: 0.1.0
author: Future26, Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [n8n, automation, workflows, rest-api, integration]
    related_skills: []
---

# n8n Workflow Automation Skill

Manage, inspect, and interact with self-hosted and cloud n8n instances via the n8n REST API and webhook interfaces.

## When to Use

- Inspecting, listing, activating, or deactivating n8n workflows.
- Testing connectivity or authenticating against an n8n instance API.
- Creating or triggering webhook workflows.
- Auditing existing credentials metadata or execution logs.
- Backing up workflows and executing encrypted credential backups.

**Don't use for:**
- Writing JavaScript or Python transformations inside Code nodes when an MCP tool or native expression suffices.
- Storing unencrypted secret tokens directly in workflow JSON text fields.

## Prerequisites

- Base URL of the n8n instance (e.g. `https://n8n.example.com` or `http://localhost:5678`).
- Valid n8n Public API key generated from the n8n UI under **Settings → Public API** (or **API**).
- If the instance sits behind an auth proxy, HTTP Basic Auth credentials (`username:password`).

## Quick Reference

| Action | Method | Path | Header |
|---|---|---|---|
| Health Check | `GET` | `/healthz` | None |
| List Workflows | `GET` | `/api/v1/workflows` | `X-N8N-API-KEY: <key>` |
| Get Workflow | `GET` | `/api/v1/workflows/<id>` | `X-N8N-API-KEY: <key>` |
| Activate Workflow | `POST` | `/api/v1/workflows/<id>/activate` | `X-N8N-API-KEY: <key>` |
| Deactivate Workflow | `POST` | `/api/v1/workflows/<id>/deactivate` | `X-N8N-API-KEY: <key>` |
| List Credential Meta | `GET` | `/api/v1/credentials` | `X-N8N-API-KEY: <key>` |
| List Executions | `GET` | `/api/v1/executions` | `X-N8N-API-KEY: <key>` |

## Procedure

### 1. Verify Host Reachability and Proxy Layers
Check whether the target instance requires outer reverse-proxy authorization before attempting API calls.

```python
# Check health or status endpoint via terminal or execute_code
curl -s -o /dev/null -w "%{http_code}" https://<host>/healthz
```
- Completion criterion: HTTP status returned (200, 401, or 403). A 401 without hitting `/api/v1` indicates an outer proxy layer (e.g. Basic Auth) guarding the host.

### 2. Validate API Key Format
Audit the API key before dispatching requests.
- Verify the token is an active n8n API key, not a placeholder JWT (e.g. standard `jwt.io` payloads starting with `eyJ...` and claims like `John Doe`).
- Ensure the key is passed in the `X-N8N-API-KEY` header, NOT `Authorization: Bearer <key>` (unless using an OAuth/OIDC gateway).

### 3. Query Instance Workflows and Executions
Query the public REST API to verify authentication and retrieve active resources:

```python
# Query workflows with both proxy auth and n8n API key if proxy is present
curl -s -H "Authorization: Basic <base64-auth>" \
     -H "X-N8N-API-KEY: <n8n-api-key>" \
     "https://<host>/api/v1/workflows?limit=50"
```
- Completion criterion: JSON payload received with `"data": [...]` array and HTTP 200.

### 4. Manage Workflow Execution and Webhooks
When triggering workflows:
- Use `/webhook/<path>` for production triggers and `/webhook-test/<path>` for editor canvas testing.
- Forward expected authentication headers defined on the Webhook node (e.g. Basic Auth or Header Auth).

### 5. Export Workflows and Encrypted Credential Backups
For automated or manual backups:
- **Workflows (Remote/API):** Fetch all active and inactive workflows via `GET /api/v1/workflows` and save the JSON array or per-workflow objects.
- **Credentials (Container CLI):** Run `docker exec <container> n8n export:credentials --all --output=/data/credentials.json`. By default (without `--decrypted`), this produces an encrypted JSON export.
- **Preserve Encryption Key:** The encrypted backup is unusable without `N8N_ENCRYPTION_KEY` (stored in the container's environment or `/home/node/.n8n/config`). Always preserve `N8N_ENCRYPTION_KEY` alongside encrypted credential exports.

## Pitfalls

- **Do not attempt to read secret values via `/api/v1/credentials`** — n8n's REST API redacts secret fields by design and returns only metadata (`id`, `name`, `type`, `shared`). Secret keys cannot be retrieved through the REST API once saved.
- **Never rely on the REST API for credential backups** — `GET /api/v1/credentials` only dumps metadata, not encrypted or decrypted payloads. True credential backups require container CLI access (`n8n export:credentials --all`) or database volume backup, and are useless without the matching `N8N_ENCRYPTION_KEY`.
- **Distinguish reverse-proxy 401 from n8n 401** — An outer proxy returns HTML or generic 401 when basic auth is missing; n8n itself returns `{"message": "Unauthorized"}` JSON when `X-N8N-API-KEY` is invalid.
- **Never paste dummy or sample JWT tokens as live API credentials** — Strings starting with `eyJhbGciOi...` from online examples lack valid instance signatures and will be rejected immediately.
- **Webhook test vs production paths** — Calling `/webhook/<path>` when the workflow is inactive returns 404; active production workflows must be activated before production webhook endpoints listen.

## Verification

1. `GET /api/v1/workflows` returns HTTP 200 with valid JSON containing the workflow list.
2. Workflow activation toggle (`POST /api/v1/workflows/<id>/activate`) confirms `"active": true` in response.
3. Webhook calls produce recorded entries in `GET /api/v1/executions?workflowId=<id>`.
4. Exported workflow JSON parses cleanly and contains required node `parameters` and `connections` maps.
