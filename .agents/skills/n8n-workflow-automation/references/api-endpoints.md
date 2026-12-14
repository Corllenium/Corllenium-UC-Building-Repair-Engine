# n8n Public REST API Endpoints & Usage

## Authentication Headers

- `X-N8N-API-KEY: <api-key>` (standard header for all `/api/v1/*` requests)
- `Authorization: Basic <base64>` (when instance is fronted by an HTTP Basic Auth reverse proxy)

## Core Endpoints

### 1. Workflows (`/api/v1/workflows`)
- **GET `/api/v1/workflows`**: List workflows.
  - Query parameters:
    - `limit`: Number of items (default 100, max 250).
    - `cursor`: Pagination cursor string for subsequent pages.
    - `tags`: Filter by tag name.
    - `active`: Boolean filter (`true` or `false`).
- **GET `/api/v1/workflows/{id}`**: Get full workflow definition including nodes and connections.
- **POST `/api/v1/workflows`**: Create a new workflow. Payload expects `{ name: string, nodes: [], connections: {}, settings: {} }`.
- **PUT `/api/v1/workflows/{id}`**: Update an existing workflow.
- **DELETE `/api/v1/workflows/{id}`**: Delete a workflow.
- **POST `/api/v1/workflows/{id}/activate`**: Activate workflow triggers.
- **POST `/api/v1/workflows/{id}/deactivate`**: Deactivate workflow triggers.

### 2. Credentials (`/api/v1/credentials`)
- **GET `/api/v1/credentials`**: List metadata of saved credentials.
  - Output fields: `id`, `name`, `type`, `createdAt`, `updatedAt`, `shared`.
  - *Note:* Secret values (API keys, passwords, client secrets) are redacted and never returned. Cannot be used for credential backups.
- **POST `/api/v1/credentials`**: Create credential with encrypted secret data.
- **DELETE `/api/v1/credentials/{id}`**: Delete credential by ID.

### 3. Executions (`/api/v1/executions`)
- **GET `/api/v1/executions`**: List past workflow executions.
  - Query parameters:
    - `workflowId`: Filter by workflow ID.
    - `status`: `success`, `error`, `running`, or `waiting`.
    - `limit`: Number of executions.
- **GET `/api/v1/executions/{id}`**: Get execution details and node output data.
- **DELETE `/api/v1/executions/{id}`**: Delete execution record.
