"""SQLite persistence for JARVIS memory, confirmations, and audit logs."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from brain.file_index import sanitize_fts5_query
from shared.protocol import ConfirmationRecord, LanguageCode, utc_now_iso


class MemoryStore:
    """Thread-safe SQLite store for conversations, facts, confirmations, and tool audits."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:" and self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA busy_timeout=5000;
                PRAGMA synchronous=NORMAL;

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'en',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

                CREATE TABLE IF NOT EXISTS facts (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    scope TEXT NOT NULL DEFAULT 'personal',
                    owner_name TEXT NOT NULL DEFAULT 'host',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reminder_feedback (
                    reminder_key TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    dismiss_count INTEGER NOT NULL DEFAULT 0,
                    priority_offset INTEGER NOT NULL DEFAULT 0,
                    priority_level TEXT NOT NULL DEFAULT 'normal',
                    last_dismissed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS confirmations (
                    confirmation_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    target TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    risk_tags_json TEXT NOT NULL,
                    spoken_prompt TEXT NOT NULL,
                    language TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    resolved_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_confirm_session ON confirmations(session_id, status);

                CREATE TABLE IF NOT EXISTS tool_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    target TEXT NOT NULL,
                    safety_level TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    ok INTEGER NOT NULL,
                    output_json TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Safe schema migration for pre-Milestone-8 databases
            cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(facts)").fetchall()}
            if "scope" not in cols:
                self._conn.execute("ALTER TABLE facts ADD COLUMN scope TEXT NOT NULL DEFAULT 'personal'")
            if "owner_name" not in cols:
                self._conn.execute("ALTER TABLE facts ADD COLUMN owner_name TEXT NOT NULL DEFAULT 'host'")
            if "pinned" not in cols:
                self._conn.execute("ALTER TABLE facts ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")

            # FTS5 keyword index for crash-proof BM25 memory search
            self._conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
                    key UNINDEXED,
                    value,
                    category,
                    scope UNINDEXED,
                    tokenize = 'unicode61'
                )
                """
            )
            fts_count = self._conn.execute("SELECT COUNT(*) FROM facts_fts").fetchone()[0]
            fact_count = self._conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
            if fact_count > 0 and fts_count == 0:
                self._conn.execute(
                    "INSERT INTO facts_fts (key, value, category, scope) "
                    "SELECT key, value, category, scope FROM facts"
                )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- Conversation History ---

    def add_message(self, session_id: str, role: str, content: str, language: LanguageCode | str = LanguageCode.EN) -> None:
        lang_val = language.value if isinstance(language, LanguageCode) else str(language)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO messages (session_id, role, content, language, created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, lang_val, utc_now_iso()),
            )

    def get_recent_messages(self, session_id: str, limit: int = 12) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT role, content, language, created_at
                FROM messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    # --- Persistent Facts ---

    def save_fact(
        self,
        key: str,
        value: str,
        category: str = "general",
        scope: str = "personal",
        owner_name: str = "host",
        pinned: bool | None = None,
    ) -> None:
        normalized_key = key.strip().lower()
        normalized_scope = scope.strip().lower()
        if normalized_scope not in {"personal", "team"}:
            raise ValueError("scope must be 'personal' or 'team'.")
        with self._lock, self._conn:
            if pinned is None:
                row = self._conn.execute("SELECT pinned FROM facts WHERE key = ?", (normalized_key,)).fetchone()
                pin_val = int(row["pinned"]) if row else 0
            else:
                pin_val = 1 if pinned else 0
            self._conn.execute(
                """
                INSERT INTO facts (key, value, category, scope, owner_name, pinned, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    category = excluded.category,
                    scope = excluded.scope,
                    owner_name = excluded.owner_name,
                    pinned = excluded.pinned,
                    updated_at = excluded.updated_at
                """,
                (
                    normalized_key,
                    value.strip(),
                    category.strip(),
                    normalized_scope,
                    owner_name.strip(),
                    pin_val,
                    utc_now_iso(),
                ),
            )
            self._conn.execute("DELETE FROM facts_fts WHERE key = ?", (normalized_key,))
            self._conn.execute(
                "INSERT INTO facts_fts (key, value, category, scope) VALUES (?, ?, ?, ?)",
                (normalized_key, value.strip(), category.strip(), normalized_scope),
            )

    def set_fact_pinned(self, key: str, pinned: bool) -> bool:
        """Mark or unmark a fact as pinned so nightly cleanup never deletes it."""
        normalized_key = key.strip().lower()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE facts SET pinned = ? WHERE key = ?",
                (1 if pinned else 0, normalized_key),
            )
            return cur.rowcount > 0

    def get_fact(self, key: str, *, scope: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            if scope is not None:
                row = self._conn.execute(
                    "SELECT key, value, category, scope, owner_name, pinned, updated_at FROM facts WHERE key = ? AND scope = ?",
                    (key.strip().lower(), scope.strip().lower()),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT key, value, category, scope, owner_name, pinned, updated_at FROM facts WHERE key = ?",
                    (key.strip().lower(),),
                ).fetchone()
        return dict(row) if row else None

    def list_facts(
        self,
        query: str = "",
        limit: int = 50,
        *,
        scope: str | None = None,
        owner_name: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope is not None:
            normalized_scope = scope.strip().lower()
            if normalized_scope not in {"personal", "team"}:
                raise ValueError("scope must be 'personal' or 'team'.")
            clauses.append("scope = ?")
            params.append(normalized_scope)
        if owner_name is not None and scope != "team":
            clauses.append("lower(owner_name) = ?")
            params.append(owner_name.strip().lower())
        if query.strip():
            like = f"%{query.strip().lower()}%"
            clauses.append("(lower(key) LIKE ? OR lower(value) LIKE ? OR lower(category) LIKE ?)")
            params.extend([like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT key, value, category, scope, owner_name, pinned, updated_at "
            f"FROM facts {where_sql} ORDER BY updated_at DESC LIMIT ?"
        )
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def search_facts_fts(
        self,
        query: str,
        *,
        limit: int = 20,
        scope: str | None = None,
    ) -> list[dict[str, Any]]:
        """BM25 keyword search over saved facts using sanitized FTS5 queries."""
        safe_q = sanitize_fts5_query(query)
        if not safe_q:
            return self.list_facts(limit=limit, scope=scope)
        with self._lock:
            try:
                if scope is not None:
                    rows = self._conn.execute(
                        """
                        SELECT f.key, f.value, f.category, f.scope, f.owner_name, f.pinned, f.updated_at,
                               bm25(facts_fts) AS rank_score
                        FROM facts_fts
                        JOIN facts f ON f.key = facts_fts.key
                        WHERE facts_fts MATCH ? AND f.scope = ?
                        ORDER BY rank_score ASC
                        LIMIT ?
                        """,
                        (safe_q, scope.strip().lower(), limit),
                    ).fetchall()
                else:
                    rows = self._conn.execute(
                        """
                        SELECT f.key, f.value, f.category, f.scope, f.owner_name, f.pinned, f.updated_at,
                               bm25(facts_fts) AS rank_score
                        FROM facts_fts
                        JOIN facts f ON f.key = facts_fts.key
                        WHERE facts_fts MATCH ?
                        ORDER BY rank_score ASC
                        LIMIT ?
                        """,
                        (safe_q, limit),
                    ).fetchall()
                return [dict(r) for r in rows]
            except sqlite3.OperationalError:
                return self.list_facts(query=query, limit=limit, scope=scope)

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]).lower() if row else ""

    def delete_fact(self, key: str, *, scope: str | None = None) -> bool:
        with self._lock, self._conn:
            if scope is not None:
                cur = self._conn.execute(
                    "DELETE FROM facts WHERE key = ? AND scope = ?",
                    (key.strip().lower(), scope.strip().lower()),
                )
            else:
                cur = self._conn.execute("DELETE FROM facts WHERE key = ?", (key.strip().lower(),))
            self._conn.execute("DELETE FROM facts_fts WHERE key = ?", (key.strip().lower(),))
            return cur.rowcount > 0

    # Canonical Milestone 4/8 aliases
    def remember_fact(
        self,
        key: str,
        value: str,
        category: str = "general",
        scope: str = "personal",
        owner_name: str = "host",
    ) -> dict[str, str]:
        self.save_fact(key, value, category, scope=scope, owner_name=owner_name)
        return {
            "key": key.strip().lower(),
            "value": value.strip(),
            "category": category.strip(),
            "scope": scope.strip().lower(),
            "owner_name": owner_name.strip(),
        }

    def recall_facts(
        self,
        query: str = "",
        limit: int = 20,
        *,
        scope: str | None = None,
        owner_name: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.list_facts(query=query, limit=limit, scope=scope, owner_name=owner_name)

    def forget_fact(self, key: str, *, scope: str | None = None) -> bool:
        return self.delete_fact(key, scope=scope)

    def get_relevant_facts(
        self,
        query: str,
        limit: int = 8,
        *,
        scope: str | None = None,
        owner_name: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return top stored facts relevant to query, respecting strict scope isolation."""
        all_facts = self.list_facts(query="", limit=100, scope=scope, owner_name=owner_name)
        if not all_facts:
            return []
        terms = {t for t in (query or "").lower().replace(",", " ").replace("?", " ").split() if len(t) >= 3}
        if not terms:
            return all_facts[:limit]

        scored: list[tuple[int, int, dict[str, Any]]] = []
        for idx, fact in enumerate(all_facts):
            haystack = f"{fact['key']} {fact['value']} {fact['category']}".lower()
            score = sum(1 for term in terms if term in haystack)
            scored.append((score, -idx, fact))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored[:limit]]

    def format_memories_for_prompt(
        self,
        query: str,
        limit: int = 8,
        *,
        scope: str | None = None,
        owner_name: str | None = None,
    ) -> str:
        """Render top relevant SQLite facts as concise system-prompt context."""
        facts = self.get_relevant_facts(query, limit=limit, scope=scope, owner_name=owner_name)
        if not facts:
            return ""
        lines = [f"- [{f['scope']}:{f['category']}] {f['key']}: {f['value']}" for f in facts]
        return "Known user memory:\n" + "\n".join(lines)

    # --- Confirmations ---

    def create_confirmation(
        self,
        *,
        session_id: str,
        tool_name: str,
        target: str,
        arguments: dict[str, Any],
        reason: str,
        risk_tags: list[str],
        spoken_prompt: str,
        language: LanguageCode,
        ttl_seconds: int = 120,
    ) -> ConfirmationRecord:
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).isoformat()
        record = ConfirmationRecord(
            session_id=session_id,
            tool_name=tool_name,
            target=target,  # type: ignore[arg-type]
            arguments=arguments,
            reason=reason,
            risk_tags=risk_tags,
            spoken_prompt=spoken_prompt,
            language=language,
            status="pending",
            expires_at=expires_at,
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO confirmations (
                    confirmation_id, session_id, tool_name, target, arguments_json,
                    reason, risk_tags_json, spoken_prompt, language, status,
                    created_at, expires_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.confirmation_id,
                    record.session_id,
                    record.tool_name,
                    record.target,
                    json.dumps(record.arguments),
                    record.reason,
                    json.dumps(record.risk_tags),
                    record.spoken_prompt,
                    record.language.value,
                    record.status,
                    record.created_at,
                    record.expires_at,
                    None,
                ),
            )
        return record

    def _row_to_confirmation(self, row: sqlite3.Row) -> ConfirmationRecord:
        status_val = row["status"]
        expires_at = datetime.fromisoformat(row["expires_at"])
        if status_val == "pending" and datetime.now(timezone.utc) > expires_at:
            status_val = "expired"
            with self._lock, self._conn:
                self._conn.execute(
                    "UPDATE confirmations SET status = 'expired', resolved_at = ? WHERE confirmation_id = ?",
                    (utc_now_iso(), row["confirmation_id"]),
                )
        return ConfirmationRecord(
            confirmation_id=row["confirmation_id"],
            session_id=row["session_id"],
            tool_name=row["tool_name"],
            target=row["target"],
            arguments=json.loads(row["arguments_json"]),
            reason=row["reason"],
            risk_tags=json.loads(row["risk_tags_json"]),
            spoken_prompt=row["spoken_prompt"],
            language=LanguageCode(row["language"]),
            status=status_val,
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            resolved_at=row["resolved_at"],
        )

    def get_confirmation(self, confirmation_id: str) -> ConfirmationRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM confirmations WHERE confirmation_id = ?",
                (confirmation_id,),
            ).fetchone()
        return self._row_to_confirmation(row) if row else None

    def get_latest_pending_confirmation(self, session_id: str) -> ConfirmationRecord | None:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM confirmations
                WHERE session_id = ? AND status = 'pending'
                ORDER BY created_at DESC
                """,
                (session_id,),
            ).fetchall()
        for row in rows:
            record = self._row_to_confirmation(row)
            if record.status == "pending":
                return record
        return None

    def resolve_confirmation(self, confirmation_id: str, approved: bool) -> ConfirmationRecord | None:
        current = self.get_confirmation(confirmation_id)
        if current is None or current.status != "pending":
            return current
        new_status = "approved" if approved else "denied"
        resolved_at = utc_now_iso()
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE confirmations SET status = ?, resolved_at = ? WHERE confirmation_id = ?",
                (new_status, resolved_at, confirmation_id),
            )
        return self.get_confirmation(confirmation_id)

    # --- Tool Audit Log ---

    def log_tool_audit(
        self,
        *,
        session_id: str,
        tool_name: str,
        target: str,
        safety_level: str,
        arguments: dict[str, Any],
        ok: bool,
        output: Any = None,
        error: str | None = None,
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO tool_audit (
                    session_id, tool_name, target, safety_level, arguments_json,
                    ok, output_json, error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    tool_name,
                    target,
                    safety_level,
                    json.dumps(arguments, default=str),
                    1 if ok else 0,
                    json.dumps(output, default=str) if output is not None else None,
                    error,
                    utc_now_iso(),
                ),
            )

    # --- Proactive Reminder Feedback ---

    def record_reminder_dismissal(
        self,
        reminder_key: str,
        title: str = "",
        *,
        threshold: int = 3,
    ) -> dict[str, Any]:
        """Increment dismissal count for a proactive reminder and lower priority after threshold."""
        key = (reminder_key or "").strip().lower()
        if not key:
            raise ValueError("reminder_key cannot be empty.")
        now_iso = utc_now_iso()
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT dismiss_count, title FROM reminder_feedback WHERE reminder_key = ?",
                (key,),
            ).fetchone()
            new_count = (int(row["dismiss_count"]) if row else 0) + 1
            eff_title = title.strip() or (str(row["title"]) if row else key)
            if new_count >= max(2, threshold * 2):
                level = "muted"
                offset = -2
            elif new_count >= max(1, threshold):
                level = "low"
                offset = -1
            else:
                level = "normal"
                offset = 0
            self._conn.execute(
                """
                INSERT INTO reminder_feedback (
                    reminder_key, title, dismiss_count, priority_offset, priority_level, last_dismissed_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(reminder_key) DO UPDATE SET
                    title = excluded.title,
                    dismiss_count = excluded.dismiss_count,
                    priority_offset = excluded.priority_offset,
                    priority_level = excluded.priority_level,
                    last_dismissed_at = excluded.last_dismissed_at
                """,
                (key, eff_title, new_count, offset, level, now_iso),
            )
            return {
                "reminder_key": key,
                "title": eff_title,
                "dismiss_count": new_count,
                "priority_offset": offset,
                "priority_level": level,
                "last_dismissed_at": now_iso,
            }

    def get_reminder_priority(self, reminder_key: str) -> dict[str, Any] | None:
        key = (reminder_key or "").strip().lower()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM reminder_feedback WHERE reminder_key = ?",
                (key,),
            ).fetchone()
        return dict(row) if row else None

    def list_reminder_feedback(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM reminder_feedback ORDER BY dismiss_count DESC, last_dismissed_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def update_reminder_priority(self, reminder_key: str, *, priority_level: str, priority_offset: int) -> bool:
        key = (reminder_key or "").strip().lower()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE reminder_feedback SET priority_level = ?, priority_offset = ? WHERE reminder_key = ?",
                (priority_level, priority_offset, key),
            )
            return cur.rowcount > 0

    def get_tool_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tool_audit ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
