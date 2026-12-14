---
name: postgresql
description: PostgreSQL 13 database design, migrations, indexing, SSH tunneling, and query patterns for Corllenium Siege. Covers numbered SQL migrations, case-folding invariants (emailKey vs SQL lower), sign-in failure accounting, connection pooling via pg, and local tunneling (5433 -> 5432). Use when creating database tables, writing SQL migrations, optimizing queries, or diagnosing database connection errors.
---

# PostgreSQL Patterns & Operations Guide

## Production Database Facts

- Version: PostgreSQL 13.23 on `sv70.ifastnet.com`.
- Database: `devenvir_Corllenium`, user `devenvir_Corllenium_Access`.
- Socket listens on `127.0.0.1:5432` and `/var/run/postgresql`.
- Remote PostgreSQL direct connections are refused by cPanel firewall: **all local connections must use the SSH tunnel**.

## Local Database Development & Test Database

- Local test database runs in Docker on port `54330`: `npm run db:up` from `dashboard/`.
- Local test database migrations run automatically on server boot.

## Critical Invariants

1. **Email Case Folding (`emailKey`)**:
   - PostgreSQL's `lower()` and JavaScript's `toLowerCase()` disagree on special characters (e.g. `İ` U+0130).
   - An email is folded by `emailKey` in `dashboard/server/db.ts` and **never** in SQL.
   - Always pass the pre-folded `emailKey` parameter to SQL queries.

2. **Automated Migrations**:
   - Numbered migration files live in `dashboard/server/migrations/` (e.g. `001_init.sql`, `002_signin_failures.sql`, `003_archive.sql`).
   - Migrations are applied in alphabetical order on application startup.
   - All migrations must be idempotent or guarded with `IF NOT EXISTS`.

3. **Sign-In Failure Limits**:
   - Per-account sign-in failures are stored as SHA-256 hashes in `signin_failures`.
   - Never store plain email addresses or client IP addresses in failure rows.

## SSH Tunnel Procedure to Live Database

```bash
# 1. Open tunnel in background or dedicated terminal:
ssh -i ~/.ssh/corllenium_siege_ed25519 -o IdentitiesOnly=yes -o BatchMode=yes \
    -o StrictHostKeyChecking=yes -o UserKnownHostsFile=deploy/known_hosts \
    -p 27015 -N -L 127.0.0.1:5433:127.0.0.1:5432 devenvir@sv70.ifastnet.com

# 2. Connect via Node.js script using 'pg' client targeting localhost:5433:
#    Host: 127.0.0.1, Port: 5433, User: devenvir_Corllenium_Access, Database: devenvir_Corllenium
```
