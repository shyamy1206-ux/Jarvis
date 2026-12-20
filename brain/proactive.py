"""Smart, non-spammy 4-decision Proactive Briefing & Alert engine for JARVIS.

Decision levels:
1. SILENT       — nothing important changed; do not notify or clutter the summary.
2. DIGEST       — include in the short 30-second morning summary (max 5 bullets,
                  or max 3 short spoken sentences in voice mode).
3. URGENT_NUDGE — send an immediate desktop/Android alert ONLY if a deadline is
                  within 2 hours or matches an urgent rule in notification_rules.json.
4. QUIET_DRAFT  — prepare a suggested checklist or reply draft quietly on the
                  dashboard without interrupting the user.

Quiet Hours & Focus respect:
- Honors configurable Do Not Disturb (DND) windows from Settings (handles overnight
  windows like 22:00 -> 07:00 as well as daytime windows like 13:00 -> 15:00).
- Honors focus_rules.json (optional quiet_hours / focus_windows / class_sessions
  and active deep focus shield) so JARVIS never speaks out loud late at night or
  during class/focus sessions.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, time as dt_time, timedelta
from pathlib import Path
from typing import Any, Callable, Literal
from uuid import uuid4

from brain.language import sanitize_spoken_reply
from brain.scheduler import LOCAL_TZ

logger = logging.getLogger(__name__)

DecisionLevel = Literal["SILENT", "DIGEST", "URGENT_NUDGE", "QUIET_DRAFT"]

SILENT: DecisionLevel = "SILENT"
DIGEST: DecisionLevel = "DIGEST"
URGENT_NUDGE: DecisionLevel = "URGENT_NUDGE"
QUIET_DRAFT: DecisionLevel = "QUIET_DRAFT"

MAX_DIGEST_BULLETS = 5
MAX_SPOKEN_SENTENCES = 3
URGENT_DEADLINE_WINDOW_SECONDS = 2 * 3600  # 2 hours

_WEEKDAY_MAP = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tuesday": 1,
    "wed": 2,
    "wednesday": 2,
    "thu": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}

_DRAFT_KEYWORDS = (
    "reply",
    "respond",
    "confirm",
    "checklist",
    "prepare",
    "prep",
    "review",
    "agenda",
    "slides",
    "presentation",
    "meeting",
    "viva",
    "exam",
    "assignment",
    "submission",
    "demo",
)

_DEADLINE_CATEGORIES = frozenset(
    {
        "deadline",
        "deadlines",
        "task",
        "tasks",
        "todo",
        "reminder",
        "schedule",
        "exam",
        "submission",
        "project",
    }
)

_ISO_DATE_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?)\b"
)


# ---------------------------------------------------------------------------
# Time & Quiet Hours helpers
# ---------------------------------------------------------------------------


def parse_hhmm(value: str | None, default: str = "08:00") -> dt_time:
    """Parse an HH:MM string (24-hour) safely into a ``datetime.time``."""
    raw = str(value or default).strip()
    match = re.match(r"^(\d{1,2}):(\d{2})$", raw)
    if not match:
        if raw != default:
            return parse_hhmm(default, "08:00")
        return dt_time(8, 0)
    hour = int(match.group(1))
    minute = int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        if raw != default:
            return parse_hhmm(default, "08:00")
        return dt_time(8, 0)
    return dt_time(hour, minute)


def format_hhmm(value: str | None, default: str = "08:00") -> str:
    """Normalize an HH:MM string to canonical ``HH:MM`` format."""
    t = parse_hhmm(value, default)
    return f"{t.hour:02d}:{t.minute:02d}"


def time_in_window(current: dt_time, start: dt_time, end: dt_time) -> bool:
    """Return True if ``current`` falls inside ``[start, end)``, handling overnight spans."""
    if start == end:
        return False
    if start < end:
        return start <= current < end
    # Overnight window (e.g. 22:00 -> 07:00)
    return current >= start or current < end


def _weekday_matches(current_weekday: int, days: Any) -> bool:
    if not days:
        return True
    if not isinstance(days, (list, tuple, set)):
        return True
    normalized = set()
    for d in days:
        if isinstance(d, int) and 0 <= d <= 6:
            normalized.add(d)
        elif isinstance(d, str):
            idx = _WEEKDAY_MAP.get(d.strip().lower())
            if idx is not None:
                normalized.add(idx)
    if not normalized:
        return True
    return current_weekday in normalized


def _parse_optional_datetime(raw: Any, fallback_tz: Any = LOCAL_TZ) -> datetime | None:
    """Parse an ISO datetime/date string safely into a timezone-aware datetime."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=fallback_tz)
    text = str(raw).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=fallback_tz)
        return dt.astimezone(fallback_tz)
    except ValueError:
        pass
    # Date-only YYYY-MM-DD fallback
    try:
        dt = datetime.strptime(text[:10], "%Y-%m-%d").replace(hour=9, minute=0, tzinfo=fallback_tz)
        return dt
    except ValueError:
        return None


def _extract_embedded_datetime(text: str, fallback_tz: Any = LOCAL_TZ) -> datetime | None:
    match = _ISO_DATE_RE.search(text or "")
    if not match:
        return None
    return _parse_optional_datetime(match.group(1), fallback_tz=fallback_tz)


def _keyword_matches(text: str, keyword: str) -> bool:
    hay = (text or "").lower()
    kw = (keyword or "").strip().lower()
    if not hay or not kw:
        return False
    if " " in kw:
        return kw in hay
    pattern = re.compile(rf"(?<!\w){re.escape(kw)}(?!\w)", re.IGNORECASE)
    return bool(pattern.search(hay))


def _truncate_sentences(text: str, max_sentences: int = MAX_SPOKEN_SENTENCES) -> str:
    """Keep at most ``max_sentences`` short spoken sentences."""
    cleaned = sanitize_spoken_reply(text or "")
    if not cleaned:
        return ""
    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+", cleaned) if p.strip()]
    if len(parts) <= max_sentences:
        return " ".join(parts)
    return " ".join(parts[:max_sentences])


# ---------------------------------------------------------------------------
# Rules loading
# ---------------------------------------------------------------------------


def load_urgent_rules(rules_path: str | Path = "notification_rules.json") -> dict[str, list[str]]:
    """Load urgent matching rules from notification_rules.json safely."""
    path = Path(rules_path)
    result: dict[str, list[str]] = {
        "urgent_rules": [],
        "project_keywords": [],
        "vip_contacts": [],
        "muted_apps": [],
    }
    if not path.is_file():
        return result
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return result
    except (OSError, ValueError) as exc:
        logger.warning("ProactiveEngine failed to read %s: %s", path, exc)
        return result

    for key in ("urgent_rules", "project_keywords", "vip_contacts", "muted_apps"):
        val = raw.get(key)
        if isinstance(val, list):
            for entry in val:
                if isinstance(entry, str) and entry.strip():
                    result[key].append(entry.strip())
                elif isinstance(entry, dict):
                    # Support structured rule objects like {"keyword": "exam", "urgent": true}
                    if entry.get("enabled", True) is False:
                        continue
                    kw = entry.get("keyword") or entry.get("pattern") or entry.get("match")
                    if isinstance(kw, str) and kw.strip():
                        result[key].append(kw.strip())
    return result


def evaluate_quiet_hours(
    now: datetime,
    *,
    dnd_enabled: bool = True,
    dnd_start: str = "22:00",
    dnd_end: str = "07:00",
    focus_rules_path: str | Path = "focus_rules.json",
    focus_active: bool = False,
) -> tuple[bool, str]:
    """Return ``(is_quiet, reason)`` checking DND window, focus shield, and focus_rules.json."""
    current = now.astimezone(LOCAL_TZ) if now.tzinfo is not None else now.replace(tzinfo=LOCAL_TZ)
    now_t = current.time().replace(second=0, microsecond=0)

    if dnd_enabled:
        start_t = parse_hhmm(dnd_start, "22:00")
        end_t = parse_hhmm(dnd_end, "07:00")
        if time_in_window(now_t, start_t, end_t):
            return True, f"dnd_window ({format_hhmm(dnd_start)}-{format_hhmm(dnd_end)})"

    if focus_active:
        return True, "deep_focus_active"

    path = Path(focus_rules_path)
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("ProactiveEngine failed to read %s: %s", path, exc)
            raw = None
        if isinstance(raw, dict):
            # Support optional top-level quiet_hours object: {"enabled": true, "start": "23:00", "end": "07:30"}
            qh = raw.get("quiet_hours")
            if isinstance(qh, dict) and qh.get("enabled", True):
                if _weekday_matches(current.weekday(), qh.get("days")):
                    s = parse_hhmm(qh.get("start"), "22:00")
                    e = parse_hhmm(qh.get("end"), "07:00")
                    if time_in_window(now_t, s, e):
                        return True, f"focus_quiet_hours ({format_hhmm(qh.get('start'))}-{format_hhmm(qh.get('end'))})"

            # Support optional class/focus session windows: focus_windows / class_sessions
            for list_key in ("focus_windows", "class_sessions"):
                windows = raw.get(list_key)
                if not isinstance(windows, list):
                    continue
                for win in windows:
                    if not isinstance(win, dict) or win.get("enabled", True) is False:
                        continue
                    if not _weekday_matches(current.weekday(), win.get("days")):
                        continue
                    s_raw = win.get("start")
                    e_raw = win.get("end")
                    if not s_raw or not e_raw:
                        continue
                    s = parse_hhmm(s_raw, "09:00")
                    e = parse_hhmm(e_raw, "10:00")
                    if time_in_window(now_t, s, e):
                        label = str(win.get("label") or win.get("name") or list_key).strip()
                        return True, f"focus_session:{label}"

            # Check rules.deep_focus_auto_shield.active if persisted
            rules = raw.get("rules")
            if isinstance(rules, dict):
                df = rules.get("deep_focus_auto_shield")
                if isinstance(df, dict) and df.get("active") is True:
                    return True, "deep_focus_auto_shield"

    return False, ""


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class ProactiveItem:
    """A single candidate item pulled from memory, tasks, scheduler, notifications, or MCP."""

    item_id: str
    source: str  # "memory" | "task" | "reminder" | "notification" | "mcp"
    title: str
    summary: str = ""
    due_at: str | None = None
    category: str = "general"
    changed: bool = True
    draft_kind: str | None = None  # "checklist" | "reply_draft" | None
    draft_content: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def fingerprint(self) -> str:
        raw = f"{self.source}|{self.item_id}|{self.title}|{self.summary}|{self.due_at or ''}|{self.category}"
        return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "source": self.source,
            "title": self.title,
            "summary": self.summary,
            "due_at": self.due_at,
            "category": self.category,
            "changed": self.changed,
            "draft_kind": self.draft_kind,
            "draft_content": self.draft_content,
            "metadata": dict(self.metadata),
        }


@dataclass
class ProactiveDecision:
    """Result of passing a ``ProactiveItem`` through the 4-decision filter."""

    item: ProactiveItem
    level: DecisionLevel
    reason: str
    draft: dict[str, Any] | None = None
    alert_sent: bool = False
    suppressed_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "reason": self.reason,
            "alert_sent": self.alert_sent,
            "suppressed_reason": self.suppressed_reason,
            "draft": dict(self.draft) if self.draft else None,
            "item": self.item.to_dict(),
        }


# ---------------------------------------------------------------------------
# Draft builder
# ---------------------------------------------------------------------------


def _build_quiet_draft(item: ProactiveItem) -> dict[str, Any]:
    """Generate a lightweight suggested checklist or reply draft for dashboard display."""
    if item.draft_content:
        kind = item.draft_kind or ("reply_draft" if item.source == "notification" else "checklist")
        return {
            "id": f"draft-{item.item_id}",
            "title": item.title,
            "kind": kind,
            "source": item.source,
            "content": item.draft_content.strip(),
            "steps": [ln.strip("- ").strip() for ln in item.draft_content.splitlines() if ln.strip()],
        }

    if item.source == "notification" or item.draft_kind == "reply_draft":
        sender = str(item.metadata.get("sender") or item.title or "sender").strip()
        content = f"Thanks for the update, {sender}. I saw your note and will get back to you shortly."
        return {
            "id": f"draft-{item.item_id}",
            "title": f"Reply draft: {item.title}",
            "kind": "reply_draft",
            "source": item.source,
            "content": content,
            "steps": [],
        }

    due_note = f" (due {item.due_at})" if item.due_at else ""
    steps = [
        f"Review details for {item.title}{due_note}",
        "Confirm materials or blockers needed",
        "Mark done once complete",
    ]
    return {
        "id": f"draft-{item.item_id}",
        "title": f"Checklist: {item.title}",
        "kind": "checklist",
        "source": item.source,
        "content": "\n".join(f"- {s}" for s in steps),
        "steps": steps,
    }


# ---------------------------------------------------------------------------
# Proactive Engine
# ---------------------------------------------------------------------------


class ProactiveEngine:
    """Smart 4-decision Proactive Briefing & Alert Engine."""

    def __init__(
        self,
        *,
        memory_store: Any | None = None,
        scheduler: Any | None = None,
        notification_engine: Any | None = None,
        mcp_manager: Any | None = None,
        mcp_summary_provider: Callable[[], list[ProactiveItem]] | None = None,
        focus_sense: Any | None = None,
        notification_rules_path: str | Path = "notification_rules.json",
        focus_rules_path: str | Path = "focus_rules.json",
        briefing_time: str = "08:00",
        enabled: bool = True,
        dnd_enabled: bool = True,
        dnd_start: str = "22:00",
        dnd_end: str = "07:00",
        check_interval_seconds: float = 60.0,
        on_urgent_alert: Callable[[dict[str, Any]], Any] | None = None,
        on_briefing_ready: Callable[[dict[str, Any]], Any] | None = None,
        on_speak: Callable[[str, dict[str, Any]], Any] | None = None,
    ) -> None:
        self._memory_store = memory_store
        self._scheduler = scheduler
        self._notification_engine = notification_engine
        self._mcp_manager = mcp_manager
        self._mcp_summary_provider = mcp_summary_provider
        self._focus_sense = focus_sense
        self.notification_rules_path = Path(notification_rules_path)
        self.focus_rules_path = Path(focus_rules_path)

        self.enabled = bool(enabled)
        self.briefing_time = format_hhmm(briefing_time, "08:00")
        self.dnd_enabled = bool(dnd_enabled)
        self.dnd_start = format_hhmm(dnd_start, "22:00")
        self.dnd_end = format_hhmm(dnd_end, "07:00")
        self.check_interval_seconds = max(5.0, float(check_interval_seconds))

        self._on_urgent_alert = on_urgent_alert
        self._on_briefing_ready = on_briefing_ready
        self._on_speak = on_speak

        self._lock = threading.RLock()
        self._seen_fingerprints: set[str] = set()
        self._sent_urgent_ids: set[str] = set()
        self._last_scheduled_date: str | None = None
        self._latest_briefing: dict[str, Any] | None = None
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    # ---------------- Config & Quiet Hours ----------------

    def configure(
        self,
        *,
        enabled: bool | None = None,
        briefing_time: str | None = None,
        dnd_enabled: bool | None = None,
        dnd_start: str | None = None,
        dnd_end: str | None = None,
    ) -> dict[str, Any]:
        """Update briefing schedule and DND window live without restart."""
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if briefing_time is not None:
                self.briefing_time = format_hhmm(briefing_time, self.briefing_time)
            if dnd_enabled is not None:
                self.dnd_enabled = bool(dnd_enabled)
            if dnd_start is not None:
                self.dnd_start = format_hhmm(dnd_start, self.dnd_start)
            if dnd_end is not None:
                self.dnd_end = format_hhmm(dnd_end, self.dnd_end)
            return self.get_config()

    def get_config(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "briefing_time": self.briefing_time,
                "dnd_enabled": self.dnd_enabled,
                "dnd_start": self.dnd_start,
                "dnd_end": self.dnd_end,
            }

    def _is_deep_focus_active(self) -> bool:
        fs = self._focus_sense
        if fs is None:
            return False
        if bool(getattr(fs, "deep_focus_shield_active", False)):
            return True
        return False

    def is_quiet_hours(self, now: datetime | None = None) -> tuple[bool, str]:
        current = (now or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ)
        with self._lock:
            dnd_enabled = self.dnd_enabled
            dnd_start = self.dnd_start
            dnd_end = self.dnd_end
        return evaluate_quiet_hours(
            current,
            dnd_enabled=dnd_enabled,
            dnd_start=dnd_start,
            dnd_end=dnd_end,
            focus_rules_path=self.focus_rules_path,
            focus_active=self._is_deep_focus_active(),
        )

    # ---------------- Lifecycle ----------------

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._schedule_loop(), name="jarvis-proactive-engine")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _schedule_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001
                logger.warning("ProactiveEngine tick failed (continuing safely): %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.check_interval_seconds)
            except asyncio.TimeoutError:
                continue

    def tick(self, now: datetime | None = None) -> dict[str, Any] | None:
        """Lightweight scheduled check: runs the daily morning briefing once at briefing_time."""
        if not self.enabled:
            return None
        current = (now or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ)
        today_str = current.strftime("%Y-%m-%d")
        target = parse_hhmm(self.briefing_time, "08:00")
        now_t = current.time().replace(second=0, microsecond=0)

        with self._lock:
            already_ran_today = self._last_scheduled_date == today_str

        if not already_ran_today and now_t >= target:
            with self._lock:
                self._last_scheduled_date = today_str
            return self.run_briefing(now=current, manual=False)
        return None

    # ---------------- Item Collection ----------------

    def collect_items(self, now: datetime | None = None) -> tuple[list[ProactiveItem], list[str]]:
        """Pull today's memories/deadlines, upcoming tasks, reminders, notifications, and read-only MCP summaries."""
        current = (now or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ)
        today_str = current.strftime("%Y-%m-%d")
        items: list[ProactiveItem] = []
        mcp_sources: list[str] = []

        # 1. SQLite memories & deadlines + upcoming team tasks
        if self._memory_store is not None:
            try:
                personal_facts = self._memory_store.list_facts(query="", limit=50, scope="personal")
            except TypeError:
                personal_facts = self._memory_store.list_facts(query="", limit=50)
            except Exception as exc:  # noqa: BLE001
                logger.warning("ProactiveEngine memory fetch failed: %s", exc)
                personal_facts = []

            for fact in personal_facts:
                key = str(fact.get("key") or "").strip()
                val = str(fact.get("value") or "").strip()
                cat = str(fact.get("category") or "general").strip().lower()
                updated = str(fact.get("updated_at") or "")
                combined = f"{key} {val}"
                due_dt = _extract_embedded_datetime(val, fallback_tz=LOCAL_TZ) or _extract_embedded_datetime(
                    key, fallback_tz=LOCAL_TZ
                )
                is_today = (
                    updated.startswith(today_str)
                    or (due_dt is not None and due_dt.strftime("%Y-%m-%d") == today_str)
                    or "today" in combined.lower()
                )
                is_deadline_or_task = cat in _DEADLINE_CATEGORIES or any(
                    w in combined.lower() for w in ("deadline", "due", "exam", "submit", "submission", "viva", "demo")
                )
                if is_today or is_deadline_or_task:
                    items.append(
                        ProactiveItem(
                            item_id=f"mem:{key}",
                            source="memory",
                            title=key.replace("_", " ").strip().title() or "Saved Memory",
                            summary=val,
                            due_at=due_dt.isoformat() if due_dt else None,
                            category=cat,
                            changed=True,
                            metadata={"raw_key": key, "scope": "personal"},
                        )
                    )

            try:
                team_facts = self._memory_store.list_facts(query="", limit=15, scope="team")
            except Exception:  # noqa: BLE001
                team_facts = []
            for task in team_facts:
                key = str(task.get("key") or "").strip()
                val = str(task.get("value") or "").strip()
                cat = str(task.get("category") or "team_task").strip().lower()
                due_dt = _extract_embedded_datetime(val, fallback_tz=LOCAL_TZ)
                items.append(
                    ProactiveItem(
                        item_id=f"task:{key}",
                        source="task",
                        title=key.replace("_", " ").strip().title() or "Team Task",
                        summary=val,
                        due_at=due_dt.isoformat() if due_dt else None,
                        category=cat,
                        changed=True,
                        metadata={"raw_key": key, "scope": "team"},
                    )
                )

        # 2. Scheduler reminders for today / next 24h
        if self._scheduler is not None:
            try:
                reminders = self._scheduler.get_todays_reminders(scope=None, now=current)
            except Exception as exc:  # noqa: BLE001
                logger.warning("ProactiveEngine scheduler fetch failed: %s", exc)
                reminders = []
            for rem in reminders:
                rid = str(rem.get("reminder_id") or uuid4().hex[:8])
                msg = str(rem.get("message") or "").strip()
                run_at = rem.get("run_at_iso")
                items.append(
                    ProactiveItem(
                        item_id=f"rem:{rid}",
                        source="reminder",
                        title=msg or "Reminder",
                        summary=f"Scheduled at {run_at}" if run_at else msg,
                        due_at=str(run_at) if run_at else None,
                        category="reminder",
                        changed=True,
                        metadata={"target_device": rem.get("target_device", "pc")},
                    )
                )

        # 3. Unsummarized recent notifications (quiet drafts or urgent rules)
        if self._notification_engine is not None:
            try:
                recent_notifs = self._notification_engine.list_notifications(limit=15)
            except Exception as exc:  # noqa: BLE001
                logger.warning("ProactiveEngine notification fetch failed: %s", exc)
                recent_notifs = []
            for n in recent_notifs:
                if n.get("summarized"):
                    continue
                nid = str(n.get("id") or uuid4().hex[:8])
                app_name = str(n.get("app_name") or "").strip()
                title = str(n.get("title") or app_name or "Notification").strip()
                snippet = str(n.get("short_snippet") or "").strip()
                cat = str(n.get("category") or "general").strip().lower()
                draft_kind = "reply_draft" if cat == "message" else None
                items.append(
                    ProactiveItem(
                        item_id=f"notif:{nid}",
                        source="notification",
                        title=f"{app_name}: {title}" if app_name and app_name != title else title,
                        summary=snippet,
                        category=cat,
                        changed=True,
                        draft_kind=draft_kind,
                        metadata={"app_name": app_name, "sender": title},
                    )
                )

        # 4. Enabled read-only MCP summaries
        if self._mcp_summary_provider is not None:
            try:
                provided = self._mcp_summary_provider() or []
                for it in provided:
                    items.append(it)
                    src_name = str(it.metadata.get("server") or it.title)
                    if src_name not in mcp_sources:
                        mcp_sources.append(src_name)
            except Exception as exc:  # noqa: BLE001
                logger.warning("ProactiveEngine mcp_summary_provider failed: %s", exc)

        if self._mcp_manager is not None:
            try:
                statuses = self._mcp_manager.get_status_summary()
            except Exception:  # noqa: BLE001
                statuses = []
            for srv in statuses:
                if not isinstance(srv, dict) or not srv.get("enabled"):
                    continue
                name = str(srv.get("name") or "").strip()
                if not name:
                    continue
                mcp_sources.append(name)
                ro_tools = [
                    str(t)
                    for t in (srv.get("tools") or [])
                    if any(str(t).startswith(p) for p in ("get_", "list_", "search_", "read_", "fetch_"))
                ]
                status_text = str(srv.get("status") or "enabled")
                if srv.get("error"):
                    summary = f"Read-only plugin status: {srv['error']}"
                elif ro_tools:
                    summary = f"Connected ({len(ro_tools)} read-only tools ready)."
                else:
                    summary = f"Status: {status_text}."
                items.append(
                    ProactiveItem(
                        item_id=f"mcp:{name}",
                        source="mcp",
                        title=f"MCP: {name}",
                        summary=summary,
                        category="mcp_summary",
                        changed=True,
                        metadata={"server": name, "read_only_tools": ro_tools[:5]},
                    )
                )

        return items, mcp_sources

    # ---------------- 4-Decision Classifier ----------------

    def classify_item(
        self,
        item: ProactiveItem,
        *,
        now: datetime | None = None,
        rules: dict[str, list[str]] | None = None,
        respect_seen: bool = True,
    ) -> ProactiveDecision:
        """Route a single item into SILENT, DIGEST, URGENT_NUDGE, or QUIET_DRAFT."""
        current = (now or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ)
        active_rules = rules if rules is not None else load_urgent_rules(self.notification_rules_path)
        combined = f"{item.title} {item.summary}"

        # 1. Explicit unchanged items or muted apps -> SILENT
        if not item.changed:
            return ProactiveDecision(item=item, level=SILENT, reason="unchanged")

        if item.source == "notification":
            app_name = str(item.metadata.get("app_name") or "").lower()
            for muted in active_rules["muted_apps"]:
                if muted.lower() and muted.lower() in app_name:
                    return ProactiveDecision(item=item, level=SILENT, reason=f"muted_app:{muted}")

        # 2. URGENT_NUDGE: deadline within 2 hours OR matches urgent rule in notification_rules.json
        if item.due_at:
            due_dt = _parse_optional_datetime(item.due_at, fallback_tz=LOCAL_TZ)
            if due_dt is not None:
                delta_s = (due_dt - current).total_seconds()
                if -1800 <= delta_s <= URGENT_DEADLINE_WINDOW_SECONDS:
                    mins = max(0, int(round(delta_s / 60.0)))
                    return ProactiveDecision(
                        item=item,
                        level=URGENT_NUDGE,
                        reason=f"deadline_within_2h:{mins}m",
                    )

        for rule_kw in active_rules["urgent_rules"]:
            if _keyword_matches(combined, rule_kw):
                return ProactiveDecision(item=item, level=URGENT_NUDGE, reason=f"urgent_rule:{rule_kw}")

        for kw in active_rules["project_keywords"]:
            if _keyword_matches(combined, kw):
                return ProactiveDecision(item=item, level=URGENT_NUDGE, reason=f"project_keyword:{kw}")

        if item.source == "notification":
            sender = str(item.metadata.get("sender") or item.title)
            for vip in active_rules["vip_contacts"]:
                if _keyword_matches(sender, vip):
                    return ProactiveDecision(item=item, level=URGENT_NUDGE, reason=f"vip_contact:{vip}")

        # Deduplicate unchanged non-urgent items across runs -> SILENT
        fp = item.fingerprint()
        if respect_seen:
            with self._lock:
                if fp in self._seen_fingerprints:
                    return ProactiveDecision(item=item, level=SILENT, reason="already_seen_unchanged")

        # 3. QUIET_DRAFT: needs a checklist or reply draft quietly on the dashboard
        if item.draft_kind or item.draft_content or any(_keyword_matches(combined, kw) for kw in _DRAFT_KEYWORDS):
            draft = _build_quiet_draft(item)
            return ProactiveDecision(
                item=item,
                level=QUIET_DRAFT,
                reason="suggested_draft_ready",
                draft=draft,
            )

        # 4. DIGEST: include in the 30-second morning summary
        return ProactiveDecision(
            item=item,
            level=DIGEST,
            reason="morning_digest",
        )

    # ---------------- Briefing Generation ----------------

    def run_briefing(
        self,
        *,
        items: list[ProactiveItem] | None = None,
        now: datetime | None = None,
        manual: bool = False,
        respect_seen: bool = True,
        speak: bool = True,
    ) -> dict[str, Any]:
        """Collect items, classify every item into 4 levels, and build the morning briefing."""
        current = (now or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ)
        rules = load_urgent_rules(self.notification_rules_path)
        quiet_active, quiet_reason = self.is_quiet_hours(current)

        if items is None:
            candidate_items, mcp_sources = self.collect_items(now=current)
        else:
            candidate_items = list(items)
            mcp_sources = sorted(
                {
                    str(it.metadata.get("server") or it.title)
                    for it in candidate_items
                    if it.source == "mcp"
                }
            )

        decisions: list[ProactiveDecision] = []
        counts: dict[str, int] = {SILENT: 0, DIGEST: 0, URGENT_NUDGE: 0, QUIET_DRAFT: 0}
        new_fps: list[str] = []

        for item in candidate_items:
            dec = self.classify_item(item, now=current, rules=rules, respect_seen=respect_seen)
            counts[dec.level] = counts.get(dec.level, 0) + 1
            if dec.level != SILENT:
                new_fps.append(item.fingerprint())
            decisions.append(dec)

        if respect_seen and new_fps:
            with self._lock:
                self._seen_fingerprints.update(new_fps)

        urgent_decisions = [d for d in decisions if d.level == URGENT_NUDGE]
        digest_decisions = [d for d in decisions if d.level == DIGEST]
        draft_decisions = [d for d in decisions if d.level == QUIET_DRAFT]

        # Dispatch urgent alerts ONLY if not already sent and respecting quiet hours for voice
        for dec in urgent_decisions:
            with self._lock:
                already_sent = dec.item.item_id in self._sent_urgent_ids
            if already_sent and not manual:
                dec.suppressed_reason = "already_alerted"
                continue
            if quiet_active:
                dec.suppressed_reason = f"quiet_hours:{quiet_reason}"
                dec.alert_sent = False
            else:
                dec.alert_sent = True
                with self._lock:
                    self._sent_urgent_ids.add(dec.item.item_id)
                _safe_call(self._on_urgent_alert, dec.to_dict())

        # Build concise bullets (max 5 total across urgent + digest)
        bullets: list[str] = []
        for dec in urgent_decisions:
            if len(bullets) >= MAX_DIGEST_BULLETS:
                break
            text = f"Urgent: {dec.item.title}"
            if dec.item.summary and dec.item.summary.lower() != dec.item.title.lower():
                text += f" — {dec.item.summary[:80]}"
            bullets.append(text)
        for dec in digest_decisions:
            if len(bullets) >= MAX_DIGEST_BULLETS:
                break
            text = dec.item.title
            if dec.item.summary and dec.item.summary.lower() != dec.item.title.lower():
                text += f" — {dec.item.summary[:80]}"
            bullets.append(text)

        # Build short spoken voice summary (max 3 short sentences)
        sentences: list[str] = []
        time_label = current.strftime("%I:%M %p").lstrip("0")
        if urgent_decisions:
            sentences.append(
                f"Good morning, it is {time_label} and you have {len(urgent_decisions)} urgent item"
                + ("s" if len(urgent_decisions) != 1 else "")
                + f", starting with {urgent_decisions[0].item.title}."
            )
        else:
            sentences.append(f"Good morning, it is {time_label}.")

        if digest_decisions:
            top_names = ", ".join(d.item.title for d in digest_decisions[:2])
            sentences.append(
                f"You have {len(digest_decisions)} update"
                + ("s" if len(digest_decisions) != 1 else "")
                + f" in your digest, including {top_names}."
            )
        elif not urgent_decisions:
            sentences.append("Nothing urgent changed since yesterday.")

        if draft_decisions:
            sentences.append(
                f"I prepared {len(draft_decisions)} quiet draft"
                + ("s" if len(draft_decisions) != 1 else "")
                + " on your dashboard whenever you are ready."
            )

        spoken_text = _truncate_sentences(" ".join(sentences), MAX_SPOKEN_SENTENCES)

        if not bullets and not draft_decisions:
            headline = "All clear — nothing important changed."
        elif urgent_decisions:
            headline = f"{len(urgent_decisions)} urgent item(s) need attention"
        else:
            headline = f"Morning briefing — {len(bullets)} update(s)"

        briefing: dict[str, Any] = {
            "id": uuid4().hex[:10],
            "generated_at": current.isoformat(),
            "date": current.strftime("%A, %d %B"),
            "time": time_label,
            "manual": bool(manual),
            "dismissed": False,
            "headline": headline,
            "bullets": bullets[:MAX_DIGEST_BULLETS],
            "spoken_text": spoken_text,
            "quiet_hours": {
                "active": quiet_active,
                "reason": quiet_reason,
            },
            "voice_suppressed": bool(quiet_active),
            "counts": counts,
            "urgent_nudges": [d.to_dict() for d in urgent_decisions],
            "digest_items": [d.to_dict() for d in digest_decisions[:MAX_DIGEST_BULLETS]],
            "quiet_drafts": [d.draft for d in draft_decisions if d.draft],
            "silent_count": counts[SILENT],
            "mcp_summaries": mcp_sources,
        }

        with self._lock:
            self._latest_briefing = briefing

        if speak and not quiet_active and (urgent_decisions or digest_decisions or manual):
            _safe_call(self._on_speak, spoken_text, briefing)

        _safe_call(self._on_briefing_ready, briefing)
        return briefing

    def dismiss_briefing(self) -> dict[str, Any]:
        """Mark the current briefing dismissed on the dashboard."""
        with self._lock:
            if self._latest_briefing is None:
                return {"ok": True, "dismissed": True, "briefing": None}
            self._latest_briefing["dismissed"] = True
            return {"ok": True, "dismissed": True, "briefing": dict(self._latest_briefing)}

    def get_voice_summary(self, *, force: bool = False, now: datetime | None = None) -> dict[str, Any]:
        """Return spoken summary payload, suppressing automatic speech during Quiet Hours."""
        with self._lock:
            briefing = dict(self._latest_briefing) if self._latest_briefing else None
        if briefing is None:
            briefing = self.run_briefing(now=now, manual=True, speak=False)
        quiet_active, quiet_reason = self.is_quiet_hours(now)
        spoken = str(briefing.get("spoken_text") or "")
        should_speak = bool(force or not quiet_active)
        if should_speak and spoken:
            _safe_call(self._on_speak, spoken, briefing)
        return {
            "ok": True,
            "spoken_text": spoken,
            "should_speak": should_speak,
            "suppressed": not should_speak,
            "quiet_hours": {"active": quiet_active, "reason": quiet_reason},
            "briefing_id": briefing.get("id"),
        }

    def get_state(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Return dashboard-ready briefing state + schedule config + quiet hours status."""
        quiet_active, quiet_reason = self.is_quiet_hours(now)
        with self._lock:
            latest = dict(self._latest_briefing) if self._latest_briefing else None
        return {
            "config": self.get_config(),
            "quiet_hours": {"active": quiet_active, "reason": quiet_reason},
            "latest": latest,
        }


def _safe_call(cb: Callable[..., Any] | None, *args: Any) -> None:
    if cb is None:
        return
    try:
        res = cb(*args)
        if asyncio.iscoroutine(res):
            try:
                asyncio.get_running_loop().create_task(res)
            except RuntimeError:
                res.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("ProactiveEngine callback error: %s", exc)
