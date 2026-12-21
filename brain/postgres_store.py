"""PostgreSQL connection helper for Neon Postgres cloud deployments.

When ``DATABASE_URL`` is empty or not a Postgres URL, callers seamlessly fall
back to local SQLite/JSON files.
"""

from __future__ import annotations

import logging
import threading
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

logger = logging.getLogger(__name__)

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def is_postgres_url(url: str | None) -> bool:
    """Return True when ``url`` is a PostgreSQL connection string."""
    raw = (url or "").strip().lower()
    return raw.startswith("postgres://") or raw.startswith("postgresql://")


def normalize_postgres_url(url: str) -> str:
    """Normalize ``postgres://`` -> ``postgresql://`` and ensure SSL for remote hosts (Neon)."""
    cleaned = (url or "").strip()
    if cleaned.lower().startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    parts = urlsplit(cleaned)
    host = (parts.hostname or "").lower()
    query_items = dict(parse_qsl(parts.query, keep_blank_values=True))
    if host and host not in _LOCAL_HOSTS and "sslmode" not in {k.lower() for k in query_items}:
        query_items["sslmode"] = "require"
    new_query = urlencode(query_items)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


class PostgresConnection:
    """Thin thread-safe wrapper around ``psycopg`` (v3) or ``psycopg2`` dict rows."""

    def __init__(self, database_url: str) -> None:
        self.dsn = normalize_postgres_url(database_url)
        self._lock = threading.RLock()
        self._driver: str = ""
        self._conn: Any = self._connect()

    def _connect(self) -> Any:
        try:
            import psycopg
            from psycopg.rows import dict_row

            self._driver = "psycopg"
            return psycopg.connect(self.dsn, row_factory=dict_row, autocommit=False)
        except ImportError:
            pass

        try:
            import psycopg2
            from psycopg2.extras import RealDictCursor

            self._driver = "psycopg2"
            conn = psycopg2.connect(self.dsn, cursor_factory=RealDictCursor)
            conn.autocommit = False
            return conn
        except ImportError as exc:
            raise RuntimeError(
                "DATABASE_URL is set to PostgreSQL, but neither 'psycopg' nor 'psycopg2' is installed. "
                "Install psycopg[binary]>=3.2.0 (included in requirements.txt)."
            ) from exc

    def _ensure_alive(self) -> Any:
        if self._conn is None or getattr(self._conn, "closed", False):
            self._conn = self._connect()
        return self._conn

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        with self._lock:
            conn = self._ensure_alive()
            try:
                cur = conn.cursor()
                cur.execute(sql, params)
                return cur
            except Exception:
                conn.rollback()
                raise

    def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        with self._lock:
            cur = self.execute(sql, params)
            row = cur.fetchone()
            cur.close()
            return dict(row) if row is not None else None

    def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self._lock:
            cur = self.execute(sql, params)
            rows = cur.fetchall()
            cur.close()
            return [dict(r) for r in rows]

    def execute_commit(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self._lock:
            conn = self._ensure_alive()
            cur = conn.cursor()
            try:
                cur.execute(sql, params)
                rowcount = cur.rowcount
                conn.commit()
                return rowcount
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()

    def execute_script(self, statements: list[str]) -> None:
        with self._lock:
            conn = self._ensure_alive()
            cur = conn.cursor()
            try:
                for stmt in statements:
                    cleaned = stmt.strip()
                    if cleaned:
                        cur.execute(cleaned)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None and not getattr(self._conn, "closed", False):
                self._conn.close()
            self._conn = None
