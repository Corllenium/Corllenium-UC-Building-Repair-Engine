#!/usr/bin/env python3
"""Dual-Backend Chunk RAG Playbook Router (PostgreSQL 13+ primary / SQLite FTS5 fallback).

Routes architectural mesh chunks and defect telemetry to canonical Engine V3 repair
micro-playbooks (`brain/wiki/patterns/P-01..P-05.md`) using:
  1. 8D geometry + material feature vector cosine similarity (NumPy, 0 cloud downloads)
  2. Full-text lexical matching (PostgreSQL `tsvector` + `ts_rank` or SQLite FTS5 + BM25)
  3. Closed-loop outcome prior (`PASS` boost / `FAIL` or `REJECTED` penalty from past runs)

When `V3_RAG_DATABASE_URL` or `dsn` is provided, connects to PostgreSQL 13+ via
`psycopg` v3 (`DOUBLE PRECISION[]` + `TSVECTOR` + `JSONB`). When offline or unset,
falls back seamlessly to local SQLite FTS5 (`uc_v3_defect_memory.sqlite` or `--db`).
"""

from __future__ import annotations

import argparse
import contextlib
from dataclasses import dataclass, field
import datetime as dt
import json
import math
import os
import pathlib
import re
import sqlite3
from typing import Any, Mapping, Sequence

import numpy as np

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
DEFAULT_WIKI_ROOT = _REPO_ROOT / "brain" / "wiki"
DEFAULT_DB_PATH = pathlib.Path(__file__).resolve().parent / "uc_v3_defect_memory.sqlite"
DEFAULT_ERROR_PLAYBOOK = DEFAULT_WIKI_ROOT / "defects" / "V3-18-ERROR-MASTER-PLAYBOOK.md"

VALID_OUTCOMES = frozenset({"PASS", "FAIL", "REJECTED"})

# 8D Geometry + Material Feature Vector layout:
# [axis_aligned_ratio, oblique_ratio, vertical_ratio, horizontal_ratio,
#  thickness_norm, open_edge_ratio, glass_or_opening_flag, detail_railing_or_stair_flag]
ZONE_PROTOTYPES: dict[str, tuple[float, ...]] = {
    "hollow_wall": (0.90, 0.10, 0.90, 0.10, 0.45, 0.35, 0.05, 0.05),
    "flat_slab": (0.95, 0.05, 0.05, 0.95, 0.35, 0.15, 0.02, 0.02),
    "oblique_exterior_glass": (0.25, 0.75, 0.70, 0.15, 0.15, 0.25, 0.95, 0.10),
    "modular_stairs_railings": (0.75, 0.25, 0.55, 0.35, 0.08, 0.40, 0.05, 0.95),
    "missing_mesh_cap": (0.65, 0.35, 0.50, 0.50, 0.20, 0.95, 0.15, 0.15),
}

_GLASS_WORDS = frozenset({"glass", "window", "transom", "curtain", "louver", "glazing"})
_DETAIL_WORDS = frozenset({"rail", "railing", "baluster", "picket", "handrail", "stair", "step", "riser", "tread", "wood", "iron"})


@dataclass(frozen=True)
class ChunkPlaybook:
    """Structured micro-playbook parsed from `brain/wiki/patterns/P-*.md`."""

    pattern_id: str
    title: str
    zone_type: str
    strategy_id: str
    error_tags: tuple[str, ...]
    material_tokens: tuple[str, ...]
    thickness_min_m: float
    thickness_max_m: float
    normal_profile: str
    target_component: str
    avoid_traps: tuple[str, ...]
    body_markdown: str
    source_path: str
    feature_vec: tuple[float, ...]


@dataclass(frozen=True)
class PlaybookMatch:
    """Ranked Chunk RAG match with hybrid vector/lexical/outcome breakdown."""

    playbook: ChunkPlaybook
    score: float
    vector_score: float
    lexical_score: float
    outcome_prior: float
    matched_reasons: list[str] = field(default_factory=list)


def _split_list_value(raw: str) -> tuple[str, ...]:
    cleaned = raw.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    parts = [p.strip().strip("'\"") for p in cleaned.split(",") if p.strip()]
    return tuple(parts)


def _parse_thickness_range(raw: str) -> tuple[float, float]:
    vals = _split_list_value(raw)
    if len(vals) >= 2:
        try:
            lo, hi = float(vals[0]), float(vals[1])
            return (min(lo, hi), max(lo, hi))
        except ValueError:
            pass
    return (0.01, 1.0)


def _normalize_vec(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-12:
        return np.zeros_like(vec, dtype=np.float64)
    return vec.astype(np.float64) / norm


def _prototype_for_zone(zone_type: str, thickness_range: tuple[float, float] = (0.01, 1.0)) -> tuple[float, ...]:
    base = np.asarray(ZONE_PROTOTYPES.get(zone_type, (0.5, 0.5, 0.5, 0.5, 0.3, 0.3, 0.2, 0.2)), dtype=np.float64)
    mid_t = 0.5 * (thickness_range[0] + thickness_range[1])
    base[4] = float(np.clip(mid_t / 0.50, 0.0, 1.0))
    normed = _normalize_vec(base)
    return tuple(float(round(x, 6)) for x in normed.tolist())


def parse_playbook_file(path: pathlib.Path) -> ChunkPlaybook:
    """Parse a markdown playbook with `---` frontmatter using stdlib only."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise ValueError(f"Playbook {path} missing YAML frontmatter header")
    lines = text.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise ValueError(f"Playbook {path} has unclosed frontmatter block")

    meta: dict[str, str] = {}
    for line in lines[1:end_idx]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        k, v = stripped.split(":", 1)
        meta[k.strip()] = v.strip()

    zone_type = meta.get("zone_type", "").strip()
    pattern_id = meta.get("pattern_id", "").strip()
    if not pattern_id or not zone_type:
        raise ValueError(f"Playbook {path} requires pattern_id and zone_type")

    t_range = _parse_thickness_range(meta.get("thickness_range_m", "[0.01, 1.0]"))
    body = "\n".join(lines[end_idx + 1 :]).strip()
    return ChunkPlaybook(
        pattern_id=pattern_id,
        title=meta.get("title", pattern_id),
        zone_type=zone_type,
        strategy_id=meta.get("strategy_id", zone_type),
        error_tags=_split_list_value(meta.get("error_tags", "")),
        material_tokens=tuple(t.lower() for t in _split_list_value(meta.get("material_tokens", ""))),
        thickness_min_m=t_range[0],
        thickness_max_m=t_range[1],
        normal_profile=meta.get("normal_profile", "mixed"),
        target_component=meta.get("target_component", "Wall_Interior"),
        avoid_traps=_split_list_value(meta.get("avoid_traps", "")),
        body_markdown=body,
        source_path=str(path),
        feature_vec=_prototype_for_zone(zone_type, t_range),
    )


def _as_tokens(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, str):
        raw = [value]
    elif isinstance(value, Sequence):
        raw = [str(v) for v in value]
    else:
        raw = [str(value)]
    tokens: set[str] = set()
    for item in raw:
        for part in re.split(r"[^a-zA-Z0-9_]+", item.lower()):
            if part:
                tokens.add(part)
                for sub in part.split("_"):
                    if sub:
                        tokens.add(sub)
    return tokens


def encode_chunk_signature(sig: Mapping[str, Any]) -> np.ndarray:
    """Encode mesh/defect telemetry into a unit-normalized 8D feature vector."""
    if bool(sig.get("is_missing_cap")):
        return _normalize_vec(np.asarray(ZONE_PROTOTYPES["missing_mesh_cap"], dtype=np.float64))

    mat_tokens = _as_tokens(sig.get("material_tokens"))
    err_tokens = _as_tokens(sig.get("error_tags"))
    query_tokens = _as_tokens(sig.get("query"))
    all_tokens = mat_tokens | err_tokens | query_tokens

    oblique = float(sig.get("oblique_ratio", 0.0) or 0.0)
    axis_aligned = float(sig.get("axis_aligned_ratio", max(0.0, 1.0 - oblique)) or 0.0)
    vert = float(sig.get("vertical_ratio", 0.5) or 0.0)
    horiz = float(sig.get("horizontal_ratio", max(0.0, 1.0 - vert) if "vertical_ratio" in sig else 0.5) or 0.0)
    if "horizontal_ratio" in sig and "vertical_ratio" not in sig:
        vert = max(0.0, 1.0 - horiz)

    thickness = float(sig.get("thickness_m", 0.20) or 0.20)
    thickness_norm = float(np.clip(thickness / 0.50, 0.0, 1.0))
    open_edge_ratio = float(np.clip(float(sig.get("open_edge_ratio", 0.20) or 0.0), 0.0, 1.0))

    glass_flag = 1.0 if (sig.get("is_glass") or (all_tokens & _GLASS_WORDS)) else 0.0
    detail_flag = 1.0 if (sig.get("is_detail") or (all_tokens & _DETAIL_WORDS) or (0.0 < thickness <= 0.06 and not glass_flag)) else 0.0

    vec = np.array(
        [axis_aligned, oblique, vert, horiz, thickness_norm, open_edge_ratio, glass_flag, detail_flag],
        dtype=np.float64,
    )
    return _normalize_vec(vec)


def _sqlite_connect(db_path: pathlib.Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    return con


def _pg_connect(dsn: str):
    import psycopg  # local import so pure offline SQLite users work if absent
    return psycopg.connect(dsn)


class ChunkRagRouter:
    """Dual PostgreSQL 13+ (`psycopg`) & SQLite FTS5 Chunk RAG playbook router."""

    def __init__(
        self,
        *,
        dsn: str | None = None,
        db_path: pathlib.Path | str | None = None,
        wiki_root: pathlib.Path | str | None = None,
    ) -> None:
        resolved_dsn = dsn if dsn is not None else os.environ.get("V3_RAG_DATABASE_URL", "").strip()
        self.dsn: str | None = resolved_dsn or None
        self.db_path = pathlib.Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.wiki_root = pathlib.Path(wiki_root) if wiki_root is not None else DEFAULT_WIKI_ROOT
        self._schema_ready = False

    @property
    def backend_name(self) -> str:
        return "postgresql" if self.dsn else "sqlite"

    def _ensure_sqlite_schema(self, con: sqlite3.Connection) -> None:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS v3_chunk_playbooks (
                pattern_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                zone_type TEXT NOT NULL,
                strategy_id TEXT NOT NULL,
                error_tags_json TEXT NOT NULL,
                material_tokens_json TEXT NOT NULL,
                thickness_min_m REAL NOT NULL,
                thickness_max_m REAL NOT NULL,
                normal_profile TEXT NOT NULL,
                target_component TEXT NOT NULL,
                avoid_traps_json TEXT NOT NULL,
                feature_vec_json TEXT NOT NULL,
                body_markdown TEXT NOT NULL,
                source_path TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        con.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS v3_chunk_playbooks_fts USING fts5(
                pattern_id UNINDEXED,
                title,
                zone_type,
                strategy_id,
                error_tags,
                material_tokens,
                avoid_traps,
                body_markdown
            )
            """
        )
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS v3_chunk_outcomes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pattern_id TEXT NOT NULL,
                floor_id TEXT NOT NULL,
                zone_id TEXT DEFAULT '',
                outcome TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )

    def _ensure_pg_schema(self, cur: Any) -> None:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS v3_chunk_playbooks (
                pattern_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                zone_type TEXT NOT NULL,
                strategy_id TEXT NOT NULL,
                error_tags TEXT[] NOT NULL,
                material_tokens TEXT[] NOT NULL,
                thickness_min_m DOUBLE PRECISION NOT NULL,
                thickness_max_m DOUBLE PRECISION NOT NULL,
                normal_profile TEXT NOT NULL,
                target_component TEXT NOT NULL,
                avoid_traps TEXT[] NOT NULL,
                feature_vec DOUBLE PRECISION[] NOT NULL,
                body_markdown TEXT NOT NULL,
                source_path TEXT NOT NULL,
                search_tsv TSVECTOR NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_v3_chunk_playbooks_tsv ON v3_chunk_playbooks USING GIN (search_tsv)"
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS v3_chunk_outcomes (
                id BIGSERIAL PRIMARY KEY,
                pattern_id TEXT NOT NULL,
                floor_id TEXT NOT NULL,
                zone_id TEXT NOT NULL DEFAULT '',
                outcome TEXT NOT NULL,
                metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                notes TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )

    def _load_wiki_playbooks(self) -> list[ChunkPlaybook]:
        patterns_dir = self.wiki_root / "patterns"
        if not patterns_dir.exists():
            return []
        return [parse_playbook_file(p) for p in sorted(patterns_dir.glob("P-*.md"))]

    def sync_playbooks(self) -> int:
        """Index all markdown micro-playbooks (`P-*.md`) into the active backend."""
        playbooks = self._load_wiki_playbooks()
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        if self.dsn:
            with _pg_connect(self.dsn) as con:
                with con.cursor() as cur:
                    self._ensure_pg_schema(cur)
                    for pb in playbooks:
                        search_blob = " ".join(
                            [pb.title, pb.zone_type, pb.strategy_id, *pb.error_tags, *pb.material_tokens, *pb.avoid_traps, pb.body_markdown]
                        )
                        cur.execute(
                            """
                            INSERT INTO v3_chunk_playbooks (
                                pattern_id, title, zone_type, strategy_id,
                                error_tags, material_tokens, thickness_min_m, thickness_max_m,
                                normal_profile, target_component, avoid_traps, feature_vec,
                                body_markdown, source_path, search_tsv, updated_at
                            ) VALUES (
                                %s, %s, %s, %s,
                                %s, %s, %s, %s,
                                %s, %s, %s, %s,
                                %s, %s, to_tsvector('english', %s), NOW()
                            )
                            ON CONFLICT (pattern_id) DO UPDATE SET
                                title = EXCLUDED.title,
                                zone_type = EXCLUDED.zone_type,
                                strategy_id = EXCLUDED.strategy_id,
                                error_tags = EXCLUDED.error_tags,
                                material_tokens = EXCLUDED.material_tokens,
                                thickness_min_m = EXCLUDED.thickness_min_m,
                                thickness_max_m = EXCLUDED.thickness_max_m,
                                normal_profile = EXCLUDED.normal_profile,
                                target_component = EXCLUDED.target_component,
                                avoid_traps = EXCLUDED.avoid_traps,
                                feature_vec = EXCLUDED.feature_vec,
                                body_markdown = EXCLUDED.body_markdown,
                                source_path = EXCLUDED.source_path,
                                search_tsv = EXCLUDED.search_tsv,
                                updated_at = NOW()
                            """,
                            (
                                pb.pattern_id, pb.title, pb.zone_type, pb.strategy_id,
                                list(pb.error_tags), list(pb.material_tokens),
                                pb.thickness_min_m, pb.thickness_max_m,
                                pb.normal_profile, pb.target_component,
                                list(pb.avoid_traps), list(pb.feature_vec),
                                pb.body_markdown, pb.source_path, search_blob,
                            ),
                        )
                con.commit()
            self._schema_ready = True
            return len(playbooks)

        with contextlib.closing(_sqlite_connect(self.db_path)) as con:
            self._ensure_sqlite_schema(con)
            con.execute("DELETE FROM v3_chunk_playbooks_fts")
            for pb in playbooks:
                con.execute(
                    """
                    INSERT OR REPLACE INTO v3_chunk_playbooks (
                        pattern_id, title, zone_type, strategy_id,
                        error_tags_json, material_tokens_json, thickness_min_m, thickness_max_m,
                        normal_profile, target_component, avoid_traps_json, feature_vec_json,
                        body_markdown, source_path, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pb.pattern_id, pb.title, pb.zone_type, pb.strategy_id,
                        json.dumps(list(pb.error_tags)), json.dumps(list(pb.material_tokens)),
                        pb.thickness_min_m, pb.thickness_max_m,
                        pb.normal_profile, pb.target_component,
                        json.dumps(list(pb.avoid_traps)), json.dumps(list(pb.feature_vec)),
                        pb.body_markdown, pb.source_path, now_iso,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO v3_chunk_playbooks_fts (
                        pattern_id, title, zone_type, strategy_id,
                        error_tags, material_tokens, avoid_traps, body_markdown
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pb.pattern_id, pb.title, pb.zone_type, pb.strategy_id,
                        " ".join(pb.error_tags), " ".join(pb.material_tokens),
                        " ".join(pb.avoid_traps), pb.body_markdown,
                    ),
                )
            con.commit()
        self._schema_ready = True
        return len(playbooks)

    def _fetch_all_playbooks_and_outcomes(self) -> tuple[list[ChunkPlaybook], dict[str, list[str]], dict[str, float]]:
        fts_ranks: dict[str, float] = {}
        if self.dsn:
            with _pg_connect(self.dsn) as con:
                with con.cursor() as cur:
                    self._ensure_pg_schema(cur)
                    cur.execute(
                        """
                        SELECT pattern_id, title, zone_type, strategy_id,
                               error_tags, material_tokens, thickness_min_m, thickness_max_m,
                               normal_profile, target_component, avoid_traps, feature_vec,
                               body_markdown, source_path
                        FROM v3_chunk_playbooks
                        ORDER BY pattern_id
                        """
                    )
                    rows = cur.fetchall()
                    cur.execute("SELECT pattern_id, outcome FROM v3_chunk_outcomes")
                    out_rows = cur.fetchall()
            playbooks = [
                ChunkPlaybook(
                    pattern_id=r[0],
                    title=r[1],
                    zone_type=r[2],
                    strategy_id=r[3],
                    error_tags=tuple(r[4] or ()),
                    material_tokens=tuple(r[5] or ()),
                    thickness_min_m=float(r[6]),
                    thickness_max_m=float(r[7]),
                    normal_profile=r[8],
                    target_component=r[9],
                    avoid_traps=tuple(r[10] or ()),
                    feature_vec=tuple(float(x) for x in (r[11] or ())),
                    body_markdown=r[12],
                    source_path=r[13],
                )
                for r in rows
            ]
            outcomes: dict[str, list[str]] = {}
            for pid, oc in out_rows:
                outcomes.setdefault(pid, []).append(oc)
            return playbooks, outcomes, fts_ranks

        with contextlib.closing(_sqlite_connect(self.db_path)) as con:
            self._ensure_sqlite_schema(con)
            rows = con.execute("SELECT * FROM v3_chunk_playbooks ORDER BY pattern_id").fetchall()
            out_rows = con.execute("SELECT pattern_id, outcome FROM v3_chunk_outcomes").fetchall()

        playbooks = [
            ChunkPlaybook(
                pattern_id=r["pattern_id"],
                title=r["title"],
                zone_type=r["zone_type"],
                strategy_id=r["strategy_id"],
                error_tags=tuple(json.loads(r["error_tags_json"])),
                material_tokens=tuple(json.loads(r["material_tokens_json"])),
                thickness_min_m=float(r["thickness_min_m"]),
                thickness_max_m=float(r["thickness_max_m"]),
                normal_profile=r["normal_profile"],
                target_component=r["target_component"],
                avoid_traps=tuple(json.loads(r["avoid_traps_json"])),
                feature_vec=tuple(float(x) for x in json.loads(r["feature_vec_json"])),
                body_markdown=r["body_markdown"],
                source_path=r["source_path"],
            )
            for r in rows
        ]
        outcomes_map: dict[str, list[str]] = {}
        for r in out_rows:
            outcomes_map.setdefault(r["pattern_id"], []).append(r["outcome"])
        return playbooks, outcomes_map, fts_ranks

    def _fts_lexical_boosts(self, query_terms: set[str]) -> dict[str, float]:
        if not query_terms:
            return {}
        fts_query = " OR ".join(sorted(t for t in query_terms if t.isalnum() or "_" in t)[:16])
        if not fts_query:
            return {}
        boosts: dict[str, float] = {}
        if self.dsn:
            pg_query = " ".join(sorted(t for t in query_terms if len(t) > 1)[:16])
            with _pg_connect(self.dsn) as con:
                with con.cursor() as cur:
                    cur.execute(
                        """
                        SELECT pattern_id, ts_rank(search_tsv, websearch_to_tsquery('english', %s)) AS rnk
                        FROM v3_chunk_playbooks
                        WHERE search_tsv @@ websearch_to_tsquery('english', %s)
                        """,
                        (pg_query, pg_query),
                    )
                    for pid, rnk in cur.fetchall():
                        boosts[pid] = float(min(1.0, max(0.0, rnk)))
            return boosts

        with contextlib.closing(_sqlite_connect(self.db_path)) as con:
            try:
                rows = con.execute(
                    """
                    SELECT pattern_id, bm25(v3_chunk_playbooks_fts) AS bscore
                    FROM v3_chunk_playbooks_fts
                    WHERE v3_chunk_playbooks_fts MATCH ?
                    """,
                    (fts_query,),
                ).fetchall()
                for r in rows:
                    # bm25 in SQLite is negative/smaller-is-better
                    boosts[r["pattern_id"]] = float(1.0 / (1.0 + math.exp(float(r["bscore"]))))
            except sqlite3.OperationalError:
                return {}
        return boosts

    def query_chunk_playbook(self, signature: Mapping[str, Any], *, top_k: int = 3) -> list[PlaybookMatch]:
        """Rank micro-playbooks via hybrid vector cosine + lexical FTS/tags + outcome prior."""
        playbooks, outcomes, _ = self._fetch_all_playbooks_and_outcomes()
        if not playbooks:
            self.sync_playbooks()
            playbooks, outcomes, _ = self._fetch_all_playbooks_and_outcomes()
        if not playbooks:
            return []

        q_vec = encode_chunk_signature(signature)
        mat_tokens = _as_tokens(signature.get("material_tokens"))
        err_tokens = _as_tokens(signature.get("error_tags"))
        query_tokens = _as_tokens(signature.get("query"))
        zone_hint = str(signature.get("zone_hint", "") or "").strip().lower()
        all_tokens = mat_tokens | err_tokens | query_tokens
        fts_boosts = self._fts_lexical_boosts(all_tokens)

        matches: list[PlaybookMatch] = []
        thickness = signature.get("thickness_m")
        is_missing_cap = bool(signature.get("is_missing_cap"))

        for pb in playbooks:
            p_vec = _normalize_vec(np.asarray(pb.feature_vec, dtype=np.float64))
            vec_score = float(np.clip(np.dot(q_vec, p_vec), 0.0, 1.0))

            pb_mats = _as_tokens(pb.material_tokens)
            pb_errs = _as_tokens(pb.error_tags)
            mat_overlap = len(mat_tokens & pb_mats) / max(len(mat_tokens), 1) if mat_tokens else 0.0
            err_overlap = len(err_tokens & pb_errs) / max(len(err_tokens), 1) if err_tokens else 0.0
            zone_bonus = 0.50 if zone_hint and zone_hint == pb.zone_type else 0.0
            cap_bonus = 0.55 if is_missing_cap and pb.pattern_id == "P-05" else 0.0
            thickness_bonus = 0.0
            if thickness is not None:
                t_val = float(thickness)
                if pb.thickness_min_m <= t_val <= pb.thickness_max_m:
                    thickness_bonus = 0.15

            lexical_score = float(min(1.0, 0.45 * mat_overlap + 0.40 * err_overlap + 0.25 * fts_boosts.get(pb.pattern_id, 0.0) + zone_bonus + cap_bonus + thickness_bonus))

            pb_outcomes = outcomes.get(pb.pattern_id, [])
            if pb_outcomes:
                pass_cnt = sum(1 for o in pb_outcomes if o == "PASS")
                fail_cnt = sum(1 for o in pb_outcomes if o in {"FAIL", "REJECTED"})
                net = (pass_cnt - 1.2 * fail_cnt) / (len(pb_outcomes) + 1.0)
                outcome_prior = float(np.clip(0.5 + 0.45 * net, 0.0, 1.0))
            else:
                outcome_prior = 0.5

            total_score = float(0.50 * vec_score + 0.35 * lexical_score + 0.15 * outcome_prior)

            reasons: list[str] = [f"vec={vec_score:.3f}"]
            if mat_tokens & pb_mats:
                reasons.append("materials=" + ",".join(sorted(mat_tokens & pb_mats)))
            if err_tokens & pb_errs:
                reasons.append("errors=" + ",".join(sorted(err_tokens & pb_errs)))
            if is_missing_cap and pb.pattern_id == "P-05":
                reasons.append("missing_mesh_cap_priority")
            if pb_outcomes:
                reasons.append(f"outcome_prior={outcome_prior:.2f} (n={len(pb_outcomes)})")

            matches.append(
                PlaybookMatch(
                    playbook=pb,
                    score=round(total_score, 6),
                    vector_score=round(vec_score, 6),
                    lexical_score=round(lexical_score, 6),
                    outcome_prior=round(outcome_prior, 6),
                    matched_reasons=reasons,
                )
            )

        matches.sort(key=lambda m: (-m.score, m.playbook.pattern_id))
        return matches[: max(1, top_k)]

    def record_chunk_outcome(
        self,
        pattern_id: str,
        floor_id: str,
        zone_id: str,
        outcome: str,
        metrics: Mapping[str, Any] | None = None,
        notes: str = "",
    ) -> int:
        """Persist PASS / FAIL / REJECTED evidence so future RAG rankings adapt."""
        norm_outcome = outcome.strip().upper()
        if norm_outcome not in VALID_OUTCOMES:
            raise ValueError(f"Invalid outcome {outcome!r}; expected one of {sorted(VALID_OUTCOMES)}")
        metrics_payload = json.dumps(dict(metrics or {}), sort_keys=True)
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()

        if self.dsn:
            with _pg_connect(self.dsn) as con:
                with con.cursor() as cur:
                    self._ensure_pg_schema(cur)
                    cur.execute(
                        """
                        INSERT INTO v3_chunk_outcomes (pattern_id, floor_id, zone_id, outcome, metrics_json, notes)
                        VALUES (%s, %s, %s, %s, %s::jsonb, %s)
                        RETURNING id
                        """,
                        (pattern_id, floor_id, zone_id, norm_outcome, metrics_payload, notes),
                    )
                    row_id = int(cur.fetchone()[0])
                con.commit()
            return row_id

        with contextlib.closing(_sqlite_connect(self.db_path)) as con:
            self._ensure_sqlite_schema(con)
            cur = con.execute(
                """
                INSERT INTO v3_chunk_outcomes (pattern_id, floor_id, zone_id, outcome, metrics_json, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (pattern_id, floor_id, zone_id, norm_outcome, metrics_payload, notes, now_iso),
            )
            con.commit()
            return int(cur.lastrowid)

    def get_error_playbook_summary(self) -> str:
        """Return the canonical 18-Error Master Playbook (`E01`..`E18`)."""
        playbook_path = self.wiki_root / "defects" / "V3-18-ERROR-MASTER-PLAYBOOK.md"
        if not playbook_path.exists():
            playbook_path = DEFAULT_ERROR_PLAYBOOK
        return playbook_path.read_text(encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Engine V3 Dual PostgreSQL/SQLite Chunk RAG Router")
    parser.add_argument("--dsn", default=None, help="PostgreSQL 13+ DSN (defaults to $V3_RAG_DATABASE_URL)")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite fallback DB path")
    parser.add_argument("--wiki-root", default=str(DEFAULT_WIKI_ROOT), help="Path to 05/brain/wiki")
    parser.add_argument("--sync", action="store_true", help="Sync P-*.md playbooks into active backend")
    parser.add_argument("--list", action="store_true", help="List indexed playbooks")
    parser.add_argument("--query-json", default="", help="JSON signature to query top playbooks")
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args(argv)

    router = ChunkRagRouter(dsn=args.dsn, db_path=args.db, wiki_root=args.wiki_root)
    if args.sync:
        count = router.sync_playbooks()
        print(json.dumps({"backend": router.backend_name, "synced": count}))
    if args.list:
        playbooks, _, _ = router._fetch_all_playbooks_and_outcomes()
        print(
            json.dumps(
                {
                    "backend": router.backend_name,
                    "playbooks": [
                        {
                            "pattern_id": p.pattern_id,
                            "zone_type": p.zone_type,
                            "strategy_id": p.strategy_id,
                            "target_component": p.target_component,
                        }
                        for p in playbooks
                    ],
                },
                indent=2,
            )
        )
    if args.query_json:
        sig = json.loads(args.query_json)
        hits = router.query_chunk_playbook(sig, top_k=args.top_k)
        print(
            json.dumps(
                {
                    "backend": router.backend_name,
                    "matches": [
                        {
                            "pattern_id": m.playbook.pattern_id,
                            "strategy_id": m.playbook.strategy_id,
                            "score": m.score,
                            "vector_score": m.vector_score,
                            "lexical_score": m.lexical_score,
                            "outcome_prior": m.outcome_prior,
                            "matched_reasons": m.matched_reasons,
                        }
                        for m in hits
                    ],
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
