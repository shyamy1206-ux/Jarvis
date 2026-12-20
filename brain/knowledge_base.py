"""Milestone 16: Local vector knowledge base ("Project Library") using SQLite + sqlite-vec + Ollama embeddings."""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import struct
import threading
from pathlib import Path
from typing import Any, Callable

import httpx

from pc_agent.tools.file_share import resolve_safe_shared_path
from pc_agent.tools.study_helper import extract_document_text
from shared.protocol import utc_now_iso

logger = logging.getLogger(__name__)

ALLOWED_INDEX_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".docx", ".txt", ".md", ".py", ".cpp", ".ino", ".json"}
)

IGNORED_SECRET_NAMES: frozenset[str] = frozenset(
    {".env", ".env.local", ".env.production", "secrets.json", "credentials.json"}
)
IGNORED_SECRET_EXTENSIONS: frozenset[str] = frozenset({".key", ".pem", ".keystore", ".jks", ".pfx"})


def is_indexable_file(file_path: Path) -> bool:
    """Allow only supported doc/code extensions and always skip .env or secret files."""
    name_lower = file_path.name.lower()
    if name_lower in IGNORED_SECRET_NAMES or name_lower.startswith(".env."):
        return False
    ext = file_path.suffix.lower()
    if ext in IGNORED_SECRET_EXTENSIONS:
        return False
    return ext in ALLOWED_INDEX_EXTENSIONS


def extract_indexable_text(file_path: Path) -> str:
    """Extract text from documents (.pdf/.docx/.txt/.md) and code (.py/.cpp/.ino/.json)."""
    ext = file_path.suffix.lower()
    if ext in {".py", ".cpp", ".ino", ".json", ".txt", ".md"}:
        return file_path.read_text(encoding="utf-8", errors="replace").strip()
    return extract_document_text(file_path)


def chunk_text_with_lines(
    text: str,
    *,
    chunk_chars: int = 800,
    overlap_chars: int = 150,
) -> list[dict[str, Any]]:
    """Split text into clean overlapping chunks while preserving exact line_start/line_end info."""
    lines = text.splitlines()
    if not lines:
        return []

    chunks: list[dict[str, Any]] = []
    start_idx = 0
    chunk_num = 0
    while start_idx < len(lines):
        buf: list[str] = []
        total_len = 0
        end_idx = start_idx
        while end_idx < len(lines):
            line = lines[end_idx]
            add_len = len(line) + 1
            if buf and total_len + add_len > chunk_chars:
                break
            buf.append(line)
            total_len += add_len
            end_idx += 1

        chunk_text = "\n".join(buf).strip()
        if chunk_text:
            chunks.append(
                {
                    "chunk_index": chunk_num,
                    "line_start": start_idx + 1,
                    "line_end": end_idx,
                    "text": chunk_text,
                }
            )
            chunk_num += 1

        if end_idx >= len(lines):
            break

        # Step backwards slightly so adjacent chunks overlap cleanly
        overlap_len = 0
        next_start = end_idx
        while next_start > start_idx + 1 and overlap_len < overlap_chars:
            next_start -= 1
            overlap_len += len(lines[next_start]) + 1
        start_idx = max(start_idx + 1, next_start)

    return chunks


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    na = math.sqrt(sum(a * a for a in vec_a))
    nb = math.sqrt(sum(b * b for b in vec_b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _pack_f32(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


class ProjectKnowledgeBase:
    """Local SQLite + sqlite-vec vector store powered by Ollama /api/embed (bge-m3)."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        ollama_base_url: str = "http://localhost:11434",
        embed_model: str = "bge-m3",
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:" and self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.ollama_base_url = ollama_base_url.rstrip("/")
        self.embed_model = embed_model
        self._embed_fn = embed_fn
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.sqlite_vec_loaded = self._try_load_sqlite_vec()
        self._init_schema()

    def _try_load_sqlite_vec(self) -> bool:
        try:
            import sqlite_vec

            self._conn.enable_load_extension(True)
            sqlite_vec.load(self._conn)
            self._conn.enable_load_extension(False)
            return True
        except Exception:  # noqa: BLE001
            # Graceful fallback when native sqlite-vec wheel is not yet installed
            return False

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS kb_chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    line_start INTEGER NOT NULL,
                    line_end INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    embedding_blob BLOB NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'team' CHECK(scope IN ('team', 'personal')),
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_kb_filename ON kb_chunks(filename);
                CREATE INDEX IF NOT EXISTS idx_kb_scope ON kb_chunks(scope);
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Generate multilingual embeddings via local Ollama /api/embed (bge-m3)."""
        if not texts:
            return []
        if self._embed_fn is not None:
            return self._embed_fn(texts)

        url = f"{self.ollama_base_url}/api/embed"
        payload = {"model": self.embed_model, "input": texts}
        try:
            with httpx.Client(timeout=60.0) as client:
                resp = client.post(url, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"Ollama /api/embed returned HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
        except httpx.HTTPError as exc:
            raise RuntimeError(
                f"Ollama embedding request failed at {url}: {exc}. "
                f"Run 'ollama pull {self.embed_model}' and ensure Ollama is running."
            ) from exc

        embeddings = data.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise RuntimeError("Ollama /api/embed returned malformed embeddings payload.")
        return [[float(x) for x in vec] for vec in embeddings]

    def index_file(
        self,
        relative_filename: str,
        *,
        shared_dir: str | Path,
        scope: str = "team",
    ) -> dict[str, Any]:
        """Chunk, embed, and atomically re-index one file strictly inside shared_dir."""
        clean_scope = (scope or "team").strip().lower()
        if clean_scope not in {"team", "personal"}:
            raise ValueError("scope must be 'team' or 'personal'.")

        safe_path = resolve_safe_shared_path(relative_filename, shared_dir=shared_dir)
        if not is_indexable_file(safe_path):
            return {"filename": relative_filename, "indexed": False, "chunks": 0, "reason": "ignored"}
        if not safe_path.is_file():
            return {"filename": relative_filename, "indexed": False, "chunks": 0, "reason": "missing"}

        text = extract_indexable_text(safe_path)
        rel_name = safe_path.relative_to(Path(shared_dir).expanduser().resolve()).as_posix()
        chunks = chunk_text_with_lines(text)
        if not chunks:
            self.remove_file(rel_name)
            return {"filename": rel_name, "indexed": False, "chunks": 0, "reason": "empty"}

        embeddings = self.embed_texts([c["text"] for c in chunks])
        now_iso = utc_now_iso()

        with self._lock, self._conn:
            # Replace prior chunks for this file atomically on edit
            self._conn.execute("DELETE FROM kb_chunks WHERE filename = ?", (rel_name,))
            for chunk, vec in zip(chunks, embeddings):
                self._conn.execute(
                    """
                    INSERT INTO kb_chunks (
                        filename, chunk_index, line_start, line_end,
                        text, embedding_json, embedding_blob, scope, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rel_name,
                        chunk["chunk_index"],
                        chunk["line_start"],
                        chunk["line_end"],
                        chunk["text"],
                        json.dumps(vec),
                        _pack_f32(vec),
                        clean_scope,
                        now_iso,
                    ),
                )

        return {"filename": rel_name, "indexed": True, "chunks": len(chunks), "scope": clean_scope}

    def remove_file(self, filename: str) -> int:
        """Remove all indexed chunks belonging to a deleted file."""
        normalized = filename.replace("\\", "/").strip().lstrip("/")
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM kb_chunks WHERE filename = ?", (normalized,))
            return cur.rowcount

    def search_project_knowledge(
        self,
        question: str,
        *,
        scope: str = "team",
        top_k: int = 5,
        min_score: float = 0.2,
    ) -> dict[str, Any]:
        """SAFE: Return top-5 relevant chunks with file & line citations, strictly honoring scope."""
        cleaned_q = (question or "").strip()
        if not cleaned_q:
            raise ValueError("Search question must not be empty.")
        clean_scope = (scope or "team").strip().lower()
        if clean_scope not in {"team", "personal"}:
            raise ValueError("scope must be 'team' or 'personal'.")

        with self._lock:
            if clean_scope == "team":
                rows = self._conn.execute(
                    "SELECT filename, chunk_index, line_start, line_end, text, embedding_json, scope "
                    "FROM kb_chunks WHERE scope = 'team'"
                ).fetchall()
            else:
                # Personal scope can see both personal and team project knowledge
                rows = self._conn.execute(
                    "SELECT filename, chunk_index, line_start, line_end, text, embedding_json, scope "
                    "FROM kb_chunks"
                ).fetchall()

        if not rows:
            return {
                "found": False,
                "results": [],
                "message": "I could not find anything relevant in the indexed project files.",
            }

        query_vec = self.embed_texts([cleaned_q])[0]
        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            vec = json.loads(row["embedding_json"])
            score = _cosine_similarity(query_vec, vec)
            if score >= min_score:
                scored.append(
                    (
                        score,
                        {
                            "filename": row["filename"],
                            "chunk_index": row["chunk_index"],
                            "line_start": row["line_start"],
                            "line_end": row["line_end"],
                            "score": round(score, 4),
                            "scope": row["scope"],
                            "text": row["text"],
                        },
                    )
                )

        if not scored:
            return {
                "found": False,
                "results": [],
                "message": "I could not find anything relevant in the indexed project files.",
            }

        scored.sort(key=lambda item: item[0], reverse=True)
        top_results = [item[1] for item in scored[:top_k]]
        return {
            "found": True,
            "query": cleaned_q,
            "scope": clean_scope,
            "results": top_results,
        }

    def list_indexed_files(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if scope:
                rows = self._conn.execute(
                    "SELECT filename, scope, COUNT(*) AS chunk_count FROM kb_chunks "
                    "WHERE scope = ? GROUP BY filename, scope ORDER BY filename ASC",
                    (scope,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT filename, scope, COUNT(*) AS chunk_count FROM kb_chunks "
                    "GROUP BY filename, scope ORDER BY filename ASC"
                ).fetchall()
        return [dict(r) for r in rows]
