"""Unit tests for the Dual-Backend (PostgreSQL 13+ / SQLite FTS5) Chunk RAG Router."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types

import pytest

_ROUTER_PATH = Path(__file__).resolve().parents[1] / "06_ledger" / "chunk_rag_router.py"
_SPEC = importlib.util.spec_from_file_location("chunk_rag_router", _ROUTER_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
sys.modules["chunk_rag_router"] = _MOD
_SPEC.loader.exec_module(_MOD)

ChunkRagRouter = _MOD.ChunkRagRouter


def test_sync_and_18_error_summary(tmp_path):
    db = tmp_path / "rag.sqlite"
    router = ChunkRagRouter(db_path=db)
    assert router.backend_name == "sqlite"
    assert router.sync_playbooks() == 5

    summary = router.get_error_playbook_summary()
    for code in [f"E{i:02d}" for i in range(1, 19)]:
        assert code in summary


@pytest.mark.parametrize(
    "signature,expected_id",
    [
        (
            {
                "axis_aligned_ratio": 0.92,
                "vertical_ratio": 0.90,
                "thickness_m": 0.22,
                "open_edge_ratio": 0.35,
                "material_tokens": ["concrete", "wall"],
                "error_tags": ["open_edges", "buried_cavity_trash"],
            },
            "P-01",
        ),
        (
            {
                "axis_aligned_ratio": 0.96,
                "horizontal_ratio": 0.95,
                "thickness_m": 0.18,
                "material_tokens": ["ceramic", "floor"],
                "error_tags": ["bbox_drift", "gridlines"],
            },
            "P-02",
        ),
        (
            {
                "axis_aligned_ratio": 0.20,
                "oblique_ratio": 0.80,
                "thickness_m": 0.05,
                "material_tokens": ["uc_window_glass"],
                "error_tags": ["missing_outer_facade"],
            },
            "P-03",
        ),
        (
            {
                "axis_aligned_ratio": 0.75,
                "oblique_ratio": 0.25,
                "thickness_m": 0.03,
                "material_tokens": ["wood_railing"],
                "error_tags": ["needle_slivers", "cracks_tjunc"],
            },
            "P-04",
        ),
        (
            {
                "is_missing_cap": True,
                "open_edge_ratio": 0.95,
                "error_tags": ["open_edges", "orphan_object", "texture_bleed"],
            },
            "P-05",
        ),
    ],
)
def test_route_all_five_zone_archetypes(tmp_path, signature, expected_id):
    router = ChunkRagRouter(db_path=tmp_path / "rag.sqlite")
    assert router.sync_playbooks() == 5
    hits = router.query_chunk_playbook(signature, top_k=3)
    assert hits, "Expected non-empty matches"
    assert hits[0].playbook.pattern_id == expected_id
    assert all(len(h.playbook.avoid_traps) > 0 for h in hits)


def test_outcome_recording_adapts_prior_and_rejects_invalid(tmp_path):
    router = ChunkRagRouter(db_path=tmp_path / "rag.sqlite")
    router.sync_playbooks()
    sig = {
        "axis_aligned_ratio": 0.90,
        "vertical_ratio": 0.90,
        "thickness_m": 0.20,
        "material_tokens": ["concrete"],
        "error_tags": ["open_edges"],
    }
    base_score = next(m.score for m in router.query_chunk_playbook(sig, top_k=5) if m.playbook.pattern_id == "P-01")
    router.record_chunk_outcome("P-01", "CHTM_Floor_4F", "wall_north", "PASS", {"open_edges": 0})
    router.record_chunk_outcome("P-01", "CHTM_Floor_4F", "wall_south", "PASS", {"open_edges": 0})
    boosted_score = next(m.score for m in router.query_chunk_playbook(sig, top_k=5) if m.playbook.pattern_id == "P-01")
    assert boosted_score > base_score

    router.record_chunk_outcome("P-01", "CHTM_Floor_4F", "wall_bad", "FAIL", {"open_edges": 12})
    router.record_chunk_outcome("P-01", "CHTM_Floor_4F", "wall_bad2", "REJECTED", {"open_edges": 8})
    penalized_score = next(m.score for m in router.query_chunk_playbook(sig, top_k=5) if m.playbook.pattern_id == "P-01")
    assert penalized_score < boosted_score

    with pytest.raises(ValueError, match="Invalid outcome"):
        router.record_chunk_outcome("P-01", "CHTM_Floor_4F", "z", "MAYBE")


def test_postgresql_backend_schema_sync_query_and_outcome(monkeypatch):
    """Verify PostgreSQL 13+ (`psycopg` v3) SQL statements, vectors, and outcomes without needing a live daemon."""
    store_playbooks: dict[str, tuple] = {}
    store_outcomes: list[tuple[str, str]] = []
    executed_sql: list[str] = []

    class FakeCursor:
        def __init__(self):
            self._rows = []

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql, params=None):
            executed_sql.append(sql)
            s = " ".join(sql.split())
            if s.startswith("INSERT INTO v3_chunk_playbooks"):
                pid = params[0]
                store_playbooks[pid] = params[:14]
            elif "FROM v3_chunk_playbooks WHERE search_tsv" in s:
                self._rows = []
            elif "FROM v3_chunk_playbooks ORDER BY" in s:
                self._rows = [store_playbooks[k] for k in sorted(store_playbooks)]
            elif "FROM v3_chunk_outcomes" in s:
                self._rows = list(store_outcomes)
            elif s.startswith("INSERT INTO v3_chunk_outcomes"):
                store_outcomes.append((params[0], params[3]))
                self._rows = [(len(store_outcomes),)]

        def fetchall(self):
            return list(self._rows)

        def fetchone(self):
            return self._rows[0] if self._rows else None

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self):
            return FakeCursor()

        def commit(self):
            pass

    fake_psycopg = types.ModuleType("psycopg")
    fake_psycopg.connect = lambda dsn: FakeConn()
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)

    router = ChunkRagRouter(dsn="postgresql://postgres:test@127.0.0.1:54330/siege_test")
    assert router.backend_name == "postgresql"
    assert router.sync_playbooks() == 5
    assert any("TSVECTOR" in s for s in executed_sql)
    assert any("DOUBLE PRECISION[]" in s for s in executed_sql)
    assert router.record_chunk_outcome("P-04", "CHTM_Floor_4F", "stair_01", "PASS", {"needle_slivers": 0}) == 1
    matches = router.query_chunk_playbook(
        {"thickness_m": 0.03, "material_tokens": ["wood_railing"], "error_tags": ["needle_slivers"]},
        top_k=2,
    )
    assert matches[0].playbook.pattern_id == "P-04"
