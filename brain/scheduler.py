"""Milestone 12: Persistent SQLite + APScheduler (3.11.x) reminder scheduler."""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from brain.postgres_store import PostgresConnection, is_postgres_url
from shared.protocol import utc_now_iso

logger = logging.getLogger(__name__)

LOCAL_TZ = timezone(timedelta(hours=5, minutes=30))  # IST default local timezone


def _parse_run_at(run_at_iso: str) -> datetime:
    cleaned = (run_at_iso or "").strip()
    if not cleaned:
        raise ValueError("run_at_iso must not be empty.")
    dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL_TZ)
    return dt


class ReminderScheduler:
    """Stores reminders in SQLite so they survive laptop restarts, scheduled via APScheduler 3.11.x."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        database_url: str | None = None,
        on_fire_speak: Callable[[dict[str, Any]], Any] | None = None,
        on_fire_notify: Callable[[dict[str, Any]], Any] | None = None,
        is_device_paused_fn: Callable[[str], bool] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.database_url = (database_url or "").strip()
        self._lock = threading.RLock()
        self._pg: PostgresConnection | None = None
        self._conn: sqlite3.Connection | None = None  # type: ignore[assignment]
        self._on_fire_speak = on_fire_speak
        self._on_fire_notify = on_fire_notify
        self._is_device_paused_fn = is_device_paused_fn or (lambda _dev: False)
        self._scheduler: Any | None = None
        if is_postgres_url(self.database_url):
            self.backend = "postgres"
            self._pg = PostgresConnection(self.database_url)
            self._init_pg_schema()
        else:
            self.backend = "sqlite"
            if str(self.db_path) != ":memory:" and self.db_path.parent:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._init_schema()

    def _init_pg_schema(self) -> None:
        assert self._pg is not None
        self._pg.execute_script(
            [
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    reminder_id TEXT PRIMARY KEY,
                    message TEXT NOT NULL,
                    run_at_iso TEXT NOT NULL,
                    target_device TEXT NOT NULL DEFAULT 'pc',
                    scope TEXT NOT NULL DEFAULT 'personal',
                    recurrence TEXT,
                    status TEXT NOT NULL DEFAULT 'scheduled',
                    created_at TEXT NOT NULL
                )
                """
            ]
        )

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS reminders (
                    reminder_id TEXT PRIMARY KEY,
                    message TEXT NOT NULL,
                    run_at_iso TEXT NOT NULL,
                    target_device TEXT NOT NULL DEFAULT 'pc',
                    scope TEXT NOT NULL DEFAULT 'personal',
                    recurrence TEXT,
                    status TEXT NOT NULL DEFAULT 'scheduled',
                    created_at TEXT NOT NULL
                );
                """
            )

    def start(self) -> bool:
        """Start APScheduler (3.11.x) and reload persisted scheduled reminders from SQLite."""
        try:
            from apscheduler.schedulers.background import BackgroundScheduler
        except ImportError:
            logger.info("APScheduler not installed; reminders remain persisted in SQLite.")
            return False

        if self._scheduler is None:
            self._scheduler = BackgroundScheduler(timezone=LOCAL_TZ)
        if not self._scheduler.running:
            self._scheduler.start()
        self._reload_jobs_into_apscheduler()
        return True

    def stop(self) -> None:
        if self._scheduler is not None and getattr(self._scheduler, "running", False):
            self._scheduler.shutdown(wait=False)
        self._scheduler = None

    def close(self) -> None:
        self.stop()
        with self._lock:
            if self._pg is not None:
                self._pg.close()
                self._pg = None
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _reload_jobs_into_apscheduler(self) -> None:
        if self._scheduler is None:
            return
        for rem in self.list_reminders(scope=None, include_fired=False):
            self._register_apscheduler_job(rem)

    def _register_apscheduler_job(self, rem: dict[str, Any]) -> None:
        if self._scheduler is None:
            return
        rid = rem["reminder_id"]
        recurrence = (rem.get("recurrence") or "").strip().lower()
        try:
            if recurrence.startswith("cron:"):
                from apscheduler.triggers.cron import CronTrigger

                expr = recurrence.split(":", 1)[1].strip()
                trigger = CronTrigger.from_crontab(expr, timezone=LOCAL_TZ)
            elif recurrence.startswith("interval:"):
                from apscheduler.triggers.interval import IntervalTrigger

                minutes = max(1, int(recurrence.split(":", 1)[1].strip()))
                trigger = IntervalTrigger(minutes=minutes, timezone=LOCAL_TZ)
            else:
                from apscheduler.triggers.date import DateTrigger

                trigger = DateTrigger(run_date=_parse_run_at(rem["run_at_iso"]))

            self._scheduler.add_job(
                self.fire_reminder,
                trigger=trigger,
                id=rid,
                args=[rid],
                replace_existing=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not register APScheduler job %s: %s", rid, exc)

    def set_reminder(
        self,
        message: str,
        run_at_iso: str,
        *,
        target_device: str = "pc",
        scope: str = "personal",
        recurrence: str | None = None,
    ) -> dict[str, Any]:
        """SAFE: Create and persist a reminder in SQLite (survives restarts)."""
        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ValueError("Reminder message must not be empty.")
        clean_scope = (scope or "personal").strip().lower()
        if clean_scope not in {"personal", "team"}:
            raise ValueError("scope must be 'personal' or 'team'.")
        parsed_dt = _parse_run_at(run_at_iso)

        rid = uuid4().hex[:10]
        record = {
            "reminder_id": rid,
            "message": clean_msg,
            "run_at_iso": parsed_dt.isoformat(),
            "target_device": (target_device or "pc").strip(),
            "scope": clean_scope,
            "recurrence": recurrence.strip() if recurrence else None,
            "status": "scheduled",
            "created_at": utc_now_iso(),
        }
        if self._pg is not None:
            self._pg.execute_commit(
                """
                INSERT INTO reminders (
                    reminder_id, message, run_at_iso, target_device, scope, recurrence, status, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    record["reminder_id"],
                    record["message"],
                    record["run_at_iso"],
                    record["target_device"],
                    record["scope"],
                    record["recurrence"],
                    record["status"],
                    record["created_at"],
                ),
            )
            self._register_apscheduler_job(record)
            return record
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO reminders (
                    reminder_id, message, run_at_iso, target_device, scope, recurrence, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["reminder_id"],
                    record["message"],
                    record["run_at_iso"],
                    record["target_device"],
                    record["scope"],
                    record["recurrence"],
                    record["status"],
                    record["created_at"],
                ),
            )
        self._register_apscheduler_job(record)
        return record

    def list_reminders(
        self,
        scope: str | None = "personal",
        *,
        include_fired: bool = False,
    ) -> list[dict[str, Any]]:
        """SAFE: List reminders filtered cleanly by scope (team never leaks personal)."""
        clauses: list[str] = []
        params: list[Any] = []
        if scope is not None:
            clean_scope = scope.strip().lower()
            if clean_scope not in {"personal", "team"}:
                raise ValueError("scope must be 'personal' or 'team'.")
            clauses.append("scope = ?")
            params.append(clean_scope)
        if not include_fired:
            clauses.append("status = 'scheduled'")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM reminders {where_sql} ORDER BY run_at_iso ASC"
        if self._pg is not None:
            return self._pg.fetchall(sql.replace("?", "%s"), tuple(params))
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def get_todays_reminders(self, scope: str | None = None, now: datetime | None = None) -> list[dict[str, Any]]:
        ref = (now or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ).date()
        results: list[dict[str, Any]] = []
        for rem in self.list_reminders(scope=scope, include_fired=False):
            try:
                if _parse_run_at(rem["run_at_iso"]).astimezone(LOCAL_TZ).date() == ref:
                    results.append(rem)
            except ValueError:
                continue
        return results

    def cancel_reminder(self, reminder_id: str) -> bool:
        """SAFE: Cancel a scheduled reminder in both SQLite and APScheduler."""
        rid = (reminder_id or "").strip()
        if self._scheduler is not None:
            try:
                self._scheduler.remove_job(rid)
            except Exception:  # noqa: BLE001
                pass
        if self._pg is not None:
            rc = self._pg.execute_commit(
                "UPDATE reminders SET status = 'cancelled' WHERE reminder_id = %s AND status = 'scheduled'",
                (rid,),
            )
            return rc > 0
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE reminders SET status = 'cancelled' WHERE reminder_id = ? AND status = 'scheduled'",
                (rid,),
            )
            return cur.rowcount > 0

    def fire_reminder(self, reminder_id: str) -> dict[str, Any]:
        """Deliver a due reminder via TTS (or silent notification if target device is paused)."""
        if self._pg is not None:
            row = self._pg.fetchone(
                "SELECT * FROM reminders WHERE reminder_id = %s",
                (reminder_id,),
            )
            if row is None or row["status"] != "scheduled":
                return {"reminder_id": reminder_id, "delivered": False, "mode": "skipped"}
            rem = dict(row)
            paused = bool(self._is_device_paused_fn(rem["target_device"]))
            if paused:
                mode = "notification"
                if self._on_fire_notify is not None:
                    self._on_fire_notify(rem)
            else:
                mode = "tts"
                if self._on_fire_speak is not None:
                    self._on_fire_speak(rem)
            if not rem.get("recurrence"):
                self._pg.execute_commit(
                    "UPDATE reminders SET status = 'fired' WHERE reminder_id = %s",
                    (reminder_id,),
                )
            return {"reminder_id": reminder_id, "delivered": True, "mode": mode, "message": rem["message"]}
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM reminders WHERE reminder_id = ?",
                (reminder_id,),
            ).fetchone()
        if row is None or row["status"] != "scheduled":
            return {"reminder_id": reminder_id, "delivered": False, "mode": "skipped"}

        rem = dict(row)
        paused = bool(self._is_device_paused_fn(rem["target_device"]))
        if paused:
            mode = "notification"
            if self._on_fire_notify is not None:
                self._on_fire_notify(rem)
        else:
            mode = "tts"
            if self._on_fire_speak is not None:
                self._on_fire_speak(rem)

        if not rem.get("recurrence"):
            with self._lock, self._conn:
                self._conn.execute(
                    "UPDATE reminders SET status = 'fired' WHERE reminder_id = ?",
                    (reminder_id,),
                )
        return {"reminder_id": reminder_id, "delivered": True, "mode": mode, "message": rem["message"]}
