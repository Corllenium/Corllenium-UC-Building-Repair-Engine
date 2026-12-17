# Chunk RAG & Defect Ledger (`tools/v3_engine/06_ledger/`)

## Inputs
- Micro-playbooks `P-01`..`P-05` & 18-Error Master Playbook in [`../../../brain/wiki/CONTEXT.md`](../../../brain/wiki/CONTEXT.md).
- Per-zone geometry/error signatures + verified `PASS`/`FAIL`/`REJECTED` Stage 4 telemetry.

## Process
- [`chunk_rag_router.py`](chunk_rag_router.py) computes an 8D geometry/material vector + full-text lexical rank + historical outcome prior over **PostgreSQL 13+** (`$V3_RAG_DATABASE_URL`, `tsvector` + `DOUBLE PRECISION[]` + `JSONB`) with offline **SQLite FTS5** fallback.
- [`ingest_defect_dataset.py`](ingest_defect_dataset.py) indexes screenshot dHashes and systemic defect classes (never commits `.sqlite` binaries to git).

## Outputs
- Ranked `PlaybookMatch` recommendations (`P-01`..`P-05`) and persisted closed-loop outcome records.

## Check
- Unit gate [`../tests/test_chunk_rag_router.py`](../tests/test_chunk_rag_router.py) passes (`PASS` boosts rank, `FAIL` lowers rank, both Postgres & SQLite backends verified).
