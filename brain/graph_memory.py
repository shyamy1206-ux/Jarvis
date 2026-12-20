"""Milestone 28: Local SQLite Temporal Knowledge Graph ('Spiderweb Memory') with optional Mem0/Graphiti hook."""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
VALID_SCOPES = frozenset({"personal", "team"})
VALID_BACKENDS = frozenset({"sqlite", "mem0", "graphiti"})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_relation(relation: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (relation or "").strip().lower()).strip("_")
    return cleaned or "related_to"


def extract_triples_rule_based(statement: str) -> list[tuple[str, str, str]]:
    """Lightweight fallback extracting (subject, relation, object) triples without an LLM call."""
    text = (statement or "").strip().rstrip(".")
    if not text:
        return []

    patterns: list[tuple[re.Pattern[str], str]] = [
        (re.compile(r"^(.+?)\s+(?:is\s+)?(?:scheduled\s+for|moved\s+to|rescheduled\s+to|postponed\s+to)\s+(.+)$", re.I), "scheduled_for"),
        (re.compile(r"^(.+?)\s+(?:is\s+)?(?:held\s+by|taken\s+by|with|assigned\s+to)\s+(.+)$", re.I), "held_by"),
        (re.compile(r"^(.+?)\s+deadline\s+is\s+(.+)$", re.I), "deadline"),
        (re.compile(r"^(.+?)\s+(?:uses|switched\s+to|now\s+uses)\s+(.+)$", re.I), "uses"),
        (re.compile(r"^(.+?)\s+is\s+located\s+(?:at|in)\s+(.+)$", re.I), "located_at"),
        (re.compile(r"^(.+?)\s+is\s+(.+)$", re.I), "is"),
    ]
    for pat, rel in patterns:
        m = pat.match(text)
        if m:
            subj = m.group(1).strip()
            obj = m.group(2).strip()
            if subj and obj:
                return [(subj, rel, obj)]
    return []


class TemporalGraphMemory:
    """SQLite-backed temporal knowledge graph tracking valid_from / valid_until per edge."""

    def __init__(
        self,
        db_path: str | Path = "data/jarvis_memory.db",
        *,
        backend: str = "sqlite",
        extractor_fn: Callable[[str], list[tuple[str, str, str]]] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        if self.db_path.parent and str(self.db_path.parent) not in {".", ""}:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        cleaned_backend = (backend or "sqlite").strip().lower()
        self.backend = cleaned_backend if cleaned_backend in VALID_BACKENDS else "sqlite"
        if self.backend in {"mem0", "graphiti"}:
            logger.info(
                "GRAPH_BACKEND='%s' configured; plug in external adapter when ready. Using local SQLite tables.",
                self.backend,
            )

        self._extractor_fn = extractor_fn
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kg_entities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    entity_type TEXT NOT NULL DEFAULT 'entity',
                    scope TEXT NOT NULL DEFAULT 'team',
                    UNIQUE(name, scope)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kg_relations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id INTEGER NOT NULL,
                    relation TEXT NOT NULL,
                    target_id INTEGER NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'team',
                    valid_from TEXT NOT NULL,
                    valid_until TEXT,
                    source_text TEXT DEFAULT '',
                    FOREIGN KEY(source_id) REFERENCES kg_entities(id),
                    FOREIGN KEY(target_id) REFERENCES kg_entities(id)
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_kg_rel_lookup ON kg_relations(source_id, relation, scope, valid_until)"
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _validate_scope(self, scope: str) -> str:
        clean = (scope or "team").strip().lower()
        if clean not in VALID_SCOPES:
            raise ValueError(f"Invalid graph scope '{scope}'. Must be 'personal' or 'team'.")
        return clean

    def _get_or_create_entity(self, name: str, entity_type: str, scope: str) -> int:
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Entity name must not be empty.")
        row = self._conn.execute(
            "SELECT id FROM kg_entities WHERE LOWER(name) = LOWER(?) AND scope = ?",
            (clean_name, scope),
        ).fetchone()
        if row is not None:
            return int(row["id"])
        cur = self._conn.execute(
            "INSERT INTO kg_entities (name, entity_type, scope) VALUES (?, ?, ?)",
            (clean_name, (entity_type or "entity").strip(), scope),
        )
        return int(cur.lastrowid)

    def add_relation(
        self,
        subject: str,
        relation: str,
        obj: str,
        *,
        scope: str = "team",
        source_text: str = "",
        subject_type: str = "entity",
        object_type: str = "entity",
        now_iso: str | None = None,
    ) -> dict[str, Any]:
        """Insert a new active relation and automatically expire (valid_until) older matching edges."""
        clean_scope = self._validate_scope(scope)
        norm_rel = _normalize_relation(relation)
        ts = now_iso or _utc_now_iso()

        with self._lock, self._conn:
            source_id = self._get_or_create_entity(subject, subject_type, clean_scope)
            target_id = self._get_or_create_entity(obj, object_type, clean_scope)

            # Archive any currently active edge with the same (source_id, relation, scope)
            cur_exp = self._conn.execute(
                """
                UPDATE kg_relations
                SET valid_until = ?
                WHERE source_id = ? AND relation = ? AND scope = ? AND valid_until IS NULL
                """,
                (ts, source_id, norm_rel, clean_scope),
            )
            expired_count = int(cur_exp.rowcount or 0)

            cur_ins = self._conn.execute(
                """
                INSERT INTO kg_relations (source_id, relation, target_id, scope, valid_from, valid_until, source_text)
                VALUES (?, ?, ?, ?, ?, NULL, ?)
                """,
                (source_id, norm_rel, target_id, clean_scope, ts, (source_text or "").strip()),
            )
            rel_id = int(cur_ins.lastrowid)

        return {
            "id": rel_id,
            "source": subject.strip(),
            "relation": norm_rel,
            "target": obj.strip(),
            "scope": clean_scope,
            "valid_from": ts,
            "valid_until": None,
            "expired_previous_count": expired_count,
        }

    def record_fact_update(self, statement: str, *, scope: str = "team") -> dict[str, Any]:
        """SAFE tool: extract (subject, relation, object) triples from natural text and update the graph."""
        clean_scope = self._validate_scope(scope)
        cleaned_stmt = (statement or "").strip()
        if not cleaned_stmt:
            raise ValueError("Statement must not be empty.")

        if self._extractor_fn is not None:
            triples = list(self._extractor_fn(cleaned_stmt) or [])
        else:
            triples = extract_triples_rule_based(cleaned_stmt)

        if not triples:
            return {
                "ok": False,
                "backend": self.backend,
                "scope": clean_scope,
                "updated": [],
                "error": "Could not extract a (subject, relation, object) fact from that statement.",
            }

        updated = [
            self.add_relation(s, r, o, scope=clean_scope, source_text=cleaned_stmt)
            for s, r, o in triples
        ]
        return {
            "ok": True,
            "backend": self.backend,
            "scope": clean_scope,
            "updated": updated,
            "count": len(updated),
        }

    def ask_fact_history(
        self,
        entity_name: str,
        *,
        include_past: bool = False,
        scope: str = "team",
    ) -> dict[str, Any]:
        """SAFE tool: query active relations (or full timeline when include_past=True) strictly inside scope."""
        clean_scope = self._validate_scope(scope)
        needle = (entity_name or "").strip()
        if not needle:
            raise ValueError("Entity name must not be empty.")

        where_active = "" if include_past else "AND r.valid_until IS NULL"
        sql = f"""
            SELECT
                r.id,
                s.name AS source_name,
                r.relation,
                t.name AS target_name,
                r.scope,
                r.valid_from,
                r.valid_until,
                r.source_text
            FROM kg_relations r
            JOIN kg_entities s ON r.source_id = s.id
            JOIN kg_entities t ON r.target_id = t.id
            WHERE r.scope = ?
              AND s.scope = ?
              AND t.scope = ?
              AND (LOWER(s.name) = LOWER(?) OR LOWER(t.name) = LOWER(?))
              {where_active}
            ORDER BY r.valid_from ASC, r.id ASC
        """
        with self._lock:
            rows = self._conn.execute(sql, (clean_scope, clean_scope, clean_scope, needle, needle)).fetchall()

        facts = [
            {
                "id": int(r["id"]),
                "source": r["source_name"],
                "relation": r["relation"],
                "target": r["target_name"],
                "scope": r["scope"],
                "valid_from": r["valid_from"],
                "valid_until": r["valid_until"],
                "active": r["valid_until"] is None,
                "source_text": r["source_text"],
            }
            for r in rows
        ]
        return {
            "entity": needle,
            "scope": clean_scope,
            "include_past": include_past,
            "backend": self.backend,
            "facts": facts,
            "count": len(facts),
        }
