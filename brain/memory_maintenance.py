"""Nightly Self-Cleaning Memory & Proactive Priority Review for JARVIS.

- Runs once per day when idle (and on-demand via the "Clean Up Memory" button).
- Always creates a WAL-safe secret-free SQLite backup FIRST via ``shared.backup_manager``.
- Detects and merges duplicate or outdated facts in SQLite WITHOUT deleting pinned
  or core/important facts.
- Tracks repeatedly dismissed proactive reminders and automatically lowers their priority.
- Writes a compact summary log of each cleanup pass.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from brain.memory import MemoryStore
from shared.backup_manager import export_brain_backup

logger = logging.getLogger(__name__)

PROTECTED_CATEGORIES = frozenset({"pinned", "core", "identity", "important", "safety", "emergency"})
TRANSIENT_CATEGORIES = frozenset({"temp", "temporary", "reminder", "deadline", "session", "cache", "ephemeral"})

_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_PUNCT_SPACE_RE = re.compile(r"[^a-z0-9]+")


def _normalize_text(value: str) -> str:
    return _PUNCT_SPACE_RE.sub(" ", (value or "").strip().lower()).strip()


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _is_protected_fact(fact: dict[str, Any]) -> bool:
    if bool(fact.get("pinned")):
        return True
    cat = str(fact.get("category") or "").strip().lower()
    if cat in PROTECTED_CATEGORIES:
        return True
    return False


def _has_expired_date(fact: dict[str, Any], now: datetime, grace_days: int = 14) -> bool:
    cat = str(fact.get("category") or "").strip().lower()
    if cat not in TRANSIENT_CATEGORIES:
        return False
    val = str(fact.get("value") or "")
    matches = _ISO_DATE_RE.findall(val)
    if not matches:
        return False
    cutoff = now - timedelta(days=max(0, grace_days))
    for date_str in matches:
        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            if dt < cutoff:
                return True
        except ValueError:
            continue
    return False


class MemoryMaintenance:
    """Lightweight daily idle-time memory reviewer and cleaner."""

    def __init__(
        self,
        memory_store: MemoryStore,
        *,
        db_path: str | Path | None = None,
        backup_dir: str | Path = "backups",
        log_path: str | Path = "data/memory_cleanup.log",
        stale_days: int = 90,
        expired_grace_days: int = 14,
        dismiss_threshold: int = 3,
        check_interval_seconds: float = 1800.0,
        is_idle_fn: Callable[[], bool] | None = None,
    ) -> None:
        self.memory = memory_store
        self.db_path = Path(db_path) if db_path is not None else memory_store.db_path
        self.backup_dir = Path(backup_dir)
        self.log_path = Path(log_path)
        self.stale_days = max(1, int(stale_days))
        self.expired_grace_days = max(0, int(expired_grace_days))
        self.dismiss_threshold = max(1, int(dismiss_threshold))
        self.check_interval_seconds = max(5.0, float(check_interval_seconds))
        self._is_idle_fn = is_idle_fn or (lambda: True)

        self._lock = threading.RLock()
        self._last_run_date: str | None = None
        self._last_summary: dict[str, Any] | None = None
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    # ---------------- Lifecycle ----------------

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="jarvis-memory-maintenance")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001
                logger.warning("MemoryMaintenance tick failed (continuing safely): %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.check_interval_seconds)
            except asyncio.TimeoutError:
                continue

    def _safe_is_idle(self) -> bool:
        try:
            return bool(self._is_idle_fn())
        except Exception:  # noqa: BLE001
            return False

    def tick(self, now: datetime | None = None) -> dict[str, Any] | None:
        """Run nightly cleanup at most once per calendar day when Jarvis is idle."""
        current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        today = current.strftime("%Y-%m-%d")
        with self._lock:
            if self._last_run_date == today:
                return None
        if not self._safe_is_idle():
            return None
        return self.run_cleanup(manual=False, now=current, create_backup=True)

    # ---------------- Feedback Tracking ----------------

    def track_reminder_dismissal(self, reminder_key: str, title: str = "") -> dict[str, Any]:
        """Record a dismissed proactive reminder and auto-lower priority after repeated dismissals."""
        return self.memory.record_reminder_dismissal(
            reminder_key,
            title=title,
            threshold=self.dismiss_threshold,
        )

    # ---------------- Core Cleanup ----------------

    def _backup_before_cleanup(self, now: datetime) -> dict[str, Any]:
        if str(self.db_path) == ":memory:" or not self.db_path.is_file():
            return {"ok": True, "skipped": True, "reason": "no_on_disk_db"}
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = now.strftime("%Y-%m-%d_%H%M%S")
        out_zip = self.backup_dir / f"jarvis_pre_cleanup_{stamp}.zip"
        return export_brain_backup(out_zip, db_path=self.db_path)

    def _append_summary_log(self, report: dict[str, Any]) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(
                {
                    "ran_at": report["ran_at"],
                    "manual": report["manual"],
                    "duplicates_merged": report["duplicates_merged"],
                    "outdated_removed": report["outdated_removed"],
                    "pinned_preserved": report["pinned_preserved"],
                    "reminders_lowered": len(report["reminders_lowered"]),
                    "backup_path": (report.get("backup") or {}).get("backup_path"),
                    "summary": report["summary"],
                },
                ensure_ascii=False,
            )
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError as exc:
            logger.warning("Could not write memory cleanup log %s: %s", self.log_path, exc)

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "last_run_date": self._last_run_date,
                "last_summary": dict(self._last_summary) if self._last_summary else None,
                "stale_days": self.stale_days,
                "dismiss_threshold": self.dismiss_threshold,
                "log_path": str(self.log_path),
            }

    def run_cleanup(
        self,
        *,
        manual: bool = False,
        now: datetime | None = None,
        create_backup: bool = True,
    ) -> dict[str, Any]:
        """Back up SQLite, merge duplicate facts, prune outdated non-pinned facts, and tune reminder priorities."""
        current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        today = current.strftime("%Y-%m-%d")

        # 1. Backup FIRST — abort cleanup if backup fails.
        backup_res: dict[str, Any]
        if create_backup:
            backup_res = self._backup_before_cleanup(current)
            if not backup_res.get("ok"):
                return {
                    "ok": False,
                    "manual": manual,
                    "ran_at": current.isoformat(),
                    "backup": backup_res,
                    "error": "Pre-cleanup backup failed; memory was not modified.",
                }
        else:
            backup_res = {"ok": True, "skipped": True, "reason": "disabled_by_caller"}

        # 2. Load all facts
        facts = self.memory.list_facts(limit=10000)
        pinned_preserved = sum(1 for f in facts if _is_protected_fact(f))

        # 3. Group duplicate facts by (scope, normalized_value)
        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for fact in facts:
            norm_val = _normalize_text(str(fact.get("value") or ""))
            if not norm_val:
                continue
            scope = str(fact.get("scope") or "personal").strip().lower()
            groups.setdefault((scope, norm_val), []).append(fact)

        deleted_keys: set[str] = set()
        merged_details: list[dict[str, Any]] = []

        for (scope, _norm_val), members in groups.items():
            if len(members) < 2:
                continue
            # Prefer keeping a pinned/protected fact first; then most recently updated.
            ranked = sorted(
                members,
                key=lambda f: (
                    1 if _is_protected_fact(f) else 0,
                    _parse_iso_utc(f.get("updated_at")) or datetime.min.replace(tzinfo=timezone.utc),
                    str(f.get("key") or ""),
                ),
                reverse=True,
            )
            keeper = ranked[0]
            keeper_key = str(keeper["key"])
            for dup in ranked[1:]:
                if _is_protected_fact(dup):
                    # NEVER delete a pinned/protected fact even if value matches another.
                    continue
                dup_key = str(dup["key"])
                if self.memory.delete_fact(dup_key, scope=scope):
                    deleted_keys.add(dup_key)
                    merged_details.append({"kept": keeper_key, "removed": dup_key, "scope": scope})

        # 4. Prune outdated non-pinned facts
        stale_cutoff = current - timedelta(days=self.stale_days)
        removed_outdated: list[str] = []
        for fact in facts:
            fkey = str(fact["key"])
            if fkey in deleted_keys:
                continue
            if _is_protected_fact(fact):
                continue
            updated_dt = _parse_iso_utc(fact.get("updated_at"))
            is_stale = updated_dt is not None and updated_dt < stale_cutoff
            is_expired = _has_expired_date(fact, current, grace_days=self.expired_grace_days)
            if is_stale or is_expired:
                scope = str(fact.get("scope") or "personal").strip().lower()
                if self.memory.delete_fact(fkey, scope=scope):
                    deleted_keys.add(fkey)
                    removed_outdated.append(fkey)

        # 5. Lower priority of repeatedly dismissed proactive reminders
        reminders_lowered: list[dict[str, Any]] = []
        for fb in self.memory.list_reminder_feedback(limit=200):
            count = int(fb.get("dismiss_count") or 0)
            rkey = str(fb.get("reminder_key") or "")
            if not rkey:
                continue
            target_level: str | None = None
            target_offset: int | None = None
            if count >= max(2, self.dismiss_threshold * 2):
                target_level, target_offset = "muted", -2
            elif count >= self.dismiss_threshold:
                target_level, target_offset = "low", -1
            if target_level is not None and target_offset is not None:
                if fb.get("priority_level") != target_level or int(fb.get("priority_offset") or 0) != target_offset:
                    self.memory.update_reminder_priority(
                        rkey,
                        priority_level=target_level,
                        priority_offset=target_offset,
                    )
                reminders_lowered.append(
                    {
                        "reminder_key": rkey,
                        "title": fb.get("title") or rkey,
                        "dismiss_count": count,
                        "priority_level": target_level,
                        "priority_offset": target_offset,
                    }
                )

        summary_parts = [
            f"Merged {len(merged_details)} duplicate(s)",
            f"removed {len(removed_outdated)} outdated fact(s)",
            f"preserved {pinned_preserved} pinned/core fact(s)",
        ]
        if reminders_lowered:
            summary_parts.append(f"lowered priority for {len(reminders_lowered)} dismissed reminder(s)")
        summary_text = "; ".join(summary_parts) + "."

        report: dict[str, Any] = {
            "ok": True,
            "manual": manual,
            "ran_at": current.isoformat(),
            "backup": backup_res,
            "duplicates_merged": len(merged_details),
            "outdated_removed": len(removed_outdated),
            "pinned_preserved": pinned_preserved,
            "merged_details": merged_details,
            "outdated_keys": removed_outdated,
            "reminders_lowered": reminders_lowered,
            "log_path": str(self.log_path),
            "summary": summary_text,
        }

        self._append_summary_log(report)
        with self._lock:
            self._last_run_date = today
            self._last_summary = report
        return report
