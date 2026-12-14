# n8n Backup & Recovery Guide

## Workflow vs Credential Backup Boundary

| Artifact | Export Mechanism | Data Format | Encryption Key Required? |
|---|---|---|---|
| **Workflows** | REST API (`/api/v1/workflows`) or CLI | Plaintext JSON | No |
| **Credential Metadata** | REST API (`/api/v1/credentials`) | Metadata JSON (`id`, `name`, `type`) | No (secrets omitted) |
| **Credential Vault** | Container CLI (`n8n export:credentials`) | Encrypted JSON | **Yes** (`N8N_ENCRYPTION_KEY`) |
| **Full Instance DB** | Volume backup (`/home/node/.n8n/database.sqlite`) | SQLite / Postgres dump | **Yes** (`N8N_ENCRYPTION_KEY`) |

## 1. Remote Workflows Backup (via REST API)

Export all workflows remotely without container/host shell access:

```python
import json, urllib.request

HOST = "https://<n8n-host>"
API_KEY = "<n8n-api-key>"

req = urllib.request.Request(
    f"{HOST}/api/v1/workflows?limit=250",
    headers={"X-N8N-API-KEY": API_KEY, "Accept": "application/json"}
)
with urllib.request.urlopen(req) as resp:
    data = json.loads(resp.read().decode())

with open("workflows-backup.json", "w", encoding="utf-8") as f:
    json.dump(data["data"], f, indent=2)
```

## 2. Container CLI Credential Backup (Encrypted)

Inside the Docker host or via `docker exec`:

```bash
# Encrypted export (safe for backups; requires N8N_ENCRYPTION_KEY to restore)
docker exec -it <n8n-container> n8n export:credentials --all --output=/data/credentials-backup.json

# Copy backup out of volume to host
docker cp <n8n-container>:/data/credentials-backup.json ./credentials-backup.json
```

## 3. Preserving N8N_ENCRYPTION_KEY

The credential backup is encrypted using `N8N_ENCRYPTION_KEY`.
- If set in Docker Compose / `.env`, record that exact string securely in your primary password manager.
- If not set explicitly, n8n generated it automatically in the data volume at:
  `/home/node/.n8n/config` -> `encryptionKey`
- **Rule:** Without this key, encrypted backups cannot be decrypted or restored on any new instance.

## 4. Restoring Credentials and Workflows

```bash
# Set identical N8N_ENCRYPTION_KEY on target instance, then:
docker cp ./credentials-backup.json <n8n-container>:/data/credentials-backup.json
docker exec -it <n8n-container> n8n import:credentials --input=/data/credentials-backup.json

# Restore workflows:
docker cp ./workflows-backup.json <n8n-container>:/data/workflows-backup.json
docker exec -it <n8n-container> n8n import:workflow --input=/data/workflows-backup.json
```
