"""Hybrid SQLite search (FTS5 BM25 + optional sqlite-vec vec0 cosine) merged with RRF.

Design goals:
- Always runs with ``PRAGMA journal_mode=WAL;`` and ``busy_timeout=5000`` so reads
  never stall during background indexing.
- Strictly sanitizes FTS5 queries so characters like ``C++``, quotes, colons, or
  boolean operators never break ``MATCH``.
- Gracefully falls back to FTS5-only when ``sqlite-vec`` is unavailable or when
  no embedding vector is provided.
- Always attaches source citations (filename + page/section) to every match.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import struct
import threading
from pathlib import Path
from typing import Any

from shared.protocol import utc_now_iso

logger = logging.getLogger(__name__)

_FTS5_RESERVED = frozenset({"and", "or", "not", "near"})
_TOKEN_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F][A-Za-z0-9\u0900-\u097F_+#.\-]*")


def sanitize_fts5_query(raw_query: str) -> str:
    """Sanitize arbitrary user input into a crash-proof SQLite FTS5 MATCH string.

    Quotes every token literally so inputs like ``C++``, ``"unclosed``,
    ``GPIO-4:ADC``, or ``NOT *`` never raise ``sqlite3.OperationalError``.
    """
    text = (raw_query or "").strip()
    if not text:
        return ""
    tokens = _TOKEN_RE.findall(text)
    safe_terms: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        cleaned = tok.strip(".-")
        if not cleaned:
            continue
        low = cleaned.lower()
        if low in _FTS5_RESERVED or low in seen:
            continue
        seen.add(low)
        escaped = cleaned.replace('"', '""')
        safe_terms.append(f'"{escaped}"')
    return " OR ".join(safe_terms)


def pack_embedding_f32(vector: list[float]) -> bytes:
    """Pack a float list into little-endian float32 bytes for sqlite-vec."""
    return struct.pack(f"<{len(vector)}f", *[float(x) for x in vector])


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def reciprocal_rank_fusion(
    ranked_lists: list[list[str]],
    *,
    k: int = 60,
) -> list[tuple[str, float]]:
    """Merge multiple ranked ID lists via Reciprocal Rank Fusion (RRF)."""
    scores: dict[str, float] = {}
    for ranking in ranked_lists:
        for rank_idx, doc_id in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + (1.0 / (k + rank_idx))
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


def format_citations(results: list[dict[str, Any]]) -> str:
    """Format unique source citations (filename + page/section) cleanly."""
    seen: list[str] = []
    for item in results:
        cit = str(item.get("citation") or "").strip()
        if not cit and item.get("filename"):
            page = str(item.get("page_or_section") or "").strip()
            cit = f"{item['filename']} ({page})" if page else str(item["filename"])
        if cit and cit not in seen:
            seen.append(cit)
    return ", ".join(seen)


class HybridFileIndex:
    """WAL-enabled SQLite index combining FTS5 BM25 + optional sqlite-vec cosine via RRF."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        embedding_dim: int | None = None,
        enable_sqlite_vec: bool = True,
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:" and self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.embedding_dim = embedding_dim
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.sqlite_vec_enabled = False
        if enable_sqlite_vec:
            self.sqlite_vec_enabled = self._try_load_sqlite_vec()
        self._init_schema()

    def _try_load_sqlite_vec(self) -> bool:
        try:
            import sqlite_vec

            self._conn.enable_load_extension(True)
            sqlite_vec.load(self._conn)
            self._conn.enable_load_extension(False)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug("sqlite-vec unavailable (%s); using FTS5-only mode.", exc)
            return False

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS project_files_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    page_or_section TEXT NOT NULL DEFAULT 'p.1',
                    chunk_index INTEGER NOT NULL DEFAULT 0,
                    text TEXT NOT NULL,
                    embedding_json TEXT,
                    scope TEXT NOT NULL DEFAULT 'team',
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pf_filename ON project_files_chunks(filename);

                CREATE VIRTUAL TABLE IF NOT EXISTS project_files_fts USING fts5(
                    chunk_id UNINDEXED,
                    filename,
                    page_or_section,
                    text,
                    tokenize = 'unicode61'
                );
                """
            )
            if self.sqlite_vec_enabled and self.embedding_dim:
                self._ensure_vec_table(self.embedding_dim)

    def _ensure_vec_table(self, dim: int) -> bool:
        if not self.sqlite_vec_enabled or dim <= 0:
            return False
        try:
            with self._lock, self._conn:
                self._conn.execute(
                    f"""
                    CREATE VIRTUAL TABLE IF NOT EXISTS project_files_vec USING vec0(
                        chunk_id TEXT PRIMARY KEY,
                        embedding float[{int(dim)}]
                    );
                    """
                )
            self.embedding_dim = int(dim)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug("Could not initialize vec0 table (%s); falling back to JSON cosine / FTS5.", exc)
            return False

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]).lower() if row else ""

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def index_document(
        self,
        filename: str,
        text: str,
        *,
        page_or_section: str = "p.1",
        chunk_index: int = 0,
        embedding: list[float] | None = None,
        scope: str = "team",
    ) -> dict[str, Any]:
        """Upsert one document chunk into chunks table, FTS5, and optional vec0 index."""
        clean_file = (filename or "").strip()
        clean_text = (text or "").strip()
        clean_page = (page_or_section or "p.1").strip()
        if not clean_file or not clean_text:
            raise ValueError("filename and text must be non-empty.")

        chunk_id = f"{clean_file}::{clean_page}::{int(chunk_index)}"
        emb_json = json.dumps([float(x) for x in embedding]) if embedding else None
        now = utc_now_iso()

        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO project_files_chunks (
                    chunk_id, filename, page_or_section, chunk_index, text, embedding_json, scope, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chunk_id) DO UPDATE SET
                    text = excluded.text,
                    embedding_json = excluded.embedding_json,
                    scope = excluded.scope,
                    updated_at = excluded.updated_at
                """,
                (chunk_id, clean_file, clean_page, int(chunk_index), clean_text, emb_json, scope, now),
            )
            self._conn.execute("DELETE FROM project_files_fts WHERE chunk_id = ?", (chunk_id,))
            self._conn.execute(
                "INSERT INTO project_files_fts (chunk_id, filename, page_or_section, text) VALUES (?, ?, ?, ?)",
                (chunk_id, clean_file, clean_page, clean_text),
            )

        if embedding and self.sqlite_vec_enabled:
            if self._ensure_vec_table(len(embedding)):
                try:
                    blob = pack_embedding_f32(embedding)
                    with self._lock, self._conn:
                        self._conn.execute("DELETE FROM project_files_vec WHERE chunk_id = ?", (chunk_id,))
                        self._conn.execute(
                            "INSERT INTO project_files_vec (chunk_id, embedding) VALUES (?, ?)",
                            (chunk_id, blob),
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("vec0 upsert skipped for %s: %s", chunk_id, exc)

        return {"chunk_id": chunk_id, "filename": clean_file, "page_or_section": clean_page}

    def remove_file(self, filename: str) -> int:
        with self._lock, self._conn:
            ids = [
                row["chunk_id"]
                for row in self._conn.execute(
                    "SELECT chunk_id FROM project_files_chunks WHERE filename = ?",
                    (filename,),
                ).fetchall()
            ]
            self._conn.execute("DELETE FROM project_files_chunks WHERE filename = ?", (filename,))
            for cid in ids:
                self._conn.execute("DELETE FROM project_files_fts WHERE chunk_id = ?", (cid,))
                if self.sqlite_vec_enabled and self.embedding_dim:
                    try:
                        self._conn.execute("DELETE FROM project_files_vec WHERE chunk_id = ?", (cid,))
                    except Exception:  # noqa: BLE001
                        pass
            return len(ids)

    def _fts5_rank(self, raw_query: str, *, limit: int) -> list[str]:
        safe_q = sanitize_fts5_query(raw_query)
        if not safe_q:
            return []
        try:
            with self._lock:
                rows = self._conn.execute(
                    """
                    SELECT chunk_id, bm25(project_files_fts) AS score
                    FROM project_files_fts
                    WHERE project_files_fts MATCH ?
                    ORDER BY score ASC
                    LIMIT ?
                    """,
                    (safe_q, limit),
                ).fetchall()
            return [str(r["chunk_id"]) for r in rows]
        except sqlite3.OperationalError as exc:
            logger.warning("FTS5 MATCH fallback for '%s': %s", raw_query, exc)
            return []

    def _vector_rank(self, query_embedding: list[float], *, limit: int) -> list[str]:
        if not query_embedding:
            return []
        # Prefer native sqlite-vec vec0 search when available
        if self.sqlite_vec_enabled and self.embedding_dim == len(query_embedding):
            try:
                blob = pack_embedding_f32(query_embedding)
                with self._lock:
                    rows = self._conn.execute(
                        """
                        SELECT chunk_id, distance
                        FROM project_files_vec
                        WHERE embedding MATCH ?
                        ORDER BY distance ASC
                        LIMIT ?
                        """,
                        (blob, limit),
                    ).fetchall()
                return [str(r["chunk_id"]) for r in rows]
            except Exception as exc:  # noqa: BLE001
                logger.debug("vec0 query failed (%s); falling back to JSON cosine.", exc)

        # Portable pure-Python cosine ranking fallback over stored embeddings
        scored: list[tuple[str, float]] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT chunk_id, embedding_json FROM project_files_chunks WHERE embedding_json IS NOT NULL"
            ).fetchall()
        for r in rows:
            try:
                vec = json.loads(r["embedding_json"])
            except Exception:  # noqa: BLE001
                continue
            if len(vec) == len(query_embedding):
                sim = cosine_similarity(query_embedding, vec)
                scored.append((str(r["chunk_id"]), sim))
        scored.sort(key=lambda item: item[1], reverse=True)
        return [cid for cid, _ in scored[:limit]]

    def search(
        self,
        query: str,
        *,
        limit: int = 5,
        query_embedding: list[float] | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Run hybrid FTS5 BM25 + optional sqlite-vec search merged via RRF with citations."""
        pool = max(limit * 4, 20)
        fts_ids = self._fts5_rank(query, limit=pool)
        vec_ids = self._vector_rank(query_embedding, limit=pool) if query_embedding else []

        rankings = [r for r in (fts_ids, vec_ids) if r]
        match_mode = "hybrid_rrf" if (fts_ids and vec_ids) else ("vector_only" if vec_ids else "fts5_only")
        if not rankings:
            return {"query": query, "match_mode": match_mode, "citations": "", "results": []}

        fused = reciprocal_rank_fusion(rankings)
        results: list[dict[str, Any]] = []
        with self._lock:
            for cid, rrf_score in fused:
                row = self._conn.execute(
                    """
                    SELECT chunk_id, filename, page_or_section, chunk_index, text, scope
                    FROM project_files_chunks
                    WHERE chunk_id = ?
                    """,
                    (cid,),
                ).fetchone()
                if row is None:
                    continue
                if scope and str(row["scope"]).lower() != scope.strip().lower():
                    continue
                citation = f"{row['filename']} ({row['page_or_section']})"
                results.append(
                    {
                        "chunk_id": row["chunk_id"],
                        "filename": row["filename"],
                        "page_or_section": row["page_or_section"],
                        "citation": citation,
                        "snippet": str(row["text"])[:400],
                        "rrf_score": round(rrf_score, 6),
                        "match_mode": match_mode,
                        "scope": row["scope"],
                    }
                )
                if len(results) >= limit:
                    break

        return {
            "query": query,
            "match_mode": match_mode,
            "citations": format_citations(results),
            "results": results,
        }
