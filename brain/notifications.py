"""Milestone 33: Privacy-first Smart Notification Filter & Priority Triage Engine."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from brain.language import sanitize_spoken_reply

logger = logging.getLogger(__name__)

PriorityLevel = Literal["DROPPED", "URGENT", "BATCH"]

DEFAULT_RETENTION_HOURS = 24
DEFAULT_MAX_SNIPPET_CHARS = 160

# Defense-in-depth local privacy filters (mirrors JarvisNotificationService.kt).
SENSITIVE_APP_PACKAGES: frozenset[str] = frozenset(
    {
        "com.google.android.apps.nbu.paisa.user",
        "com.phonepe.app",
        "net.one97.paytm",
        "in.org.npci.upiapp",
        "com.dreamplug.androidapp",
        "com.mobikwik_new",
        "com.freecharge.android",
        "com.sbi.lotusintouch",
        "com.sbi.sbifreedomplus",
        "com.snapwork.hdfc",
        "com.csam.icici.bank.imobile",
        "com.axis.mobile",
        "com.msf.kbank.mobile",
        "com.boi.ua.android",
        "com.pnb.mbanking",
        "com.canarabank.mobility",
        "com.indusind.mobile",
        "com.yesbank",
        "com.idfcfirstbank.optimus",
        "com.rblbank.mobank",
        "com.federalbank.fedmobile",
        "com.chase.sig.android",
        "com.wf.wellsfargomobile",
        "com.infonow.bofa",
        "com.citi.citimobile",
        "com.x8bit.bitwarden",
        "com.bitwarden.mobile",
        "com.agilebits.onepassword",
        "com.onepassword.android",
        "com.lastpass.lpandroid",
        "com.dashlane",
        "keepass2android.keepass2android",
        "com.kunzisoft.keepass.free",
        "com.google.android.apps.authenticator2",
        "com.authy.authy",
        "com.azure.authenticator",
        "com.duosecurity.duomobile",
        "com.nordpass.android.app.password.manager",
        "proton.android.pass",
        "me.proton.android.authenticator",
    }
)

_SENSITIVE_APP_RE = re.compile(
    r"\b(bank|banking|upi|gpay|google\s*pay|phonepe|paytm|bhim|cred|yono|"
    r"hdfc|icici|sbi|axis|kotak|netbanking|imobile|password|bitwarden|"
    r"1password|onepassword|lastpass|keepass|dashlane|nordpass|proton\s*pass|"
    r"authenticator|authy|keychain|vault|wallet)\b",
    re.IGNORECASE,
)

# Uses word boundaries so terms like "pinout" or "spinning" are NOT falsely dropped.
_SENSITIVE_CONTENT_RE = re.compile(
    r"(\botp\b|\bo\.t\.p\.\b|\bone[- ]time[- ]password\b|"
    r"\bverification\s*code\b|\bsecurity\s*code\b|\bsecret\s*code\b|"
    r"\bauth(?:entication)?\s*code\b|\bmpin\b|\bupi\s*pin\b|\batm\s*pin\b|"
    r"\bpin\b|\bpasscode\b|\bcvv\b|\b2fa\b|\bdo\s+not\s+share\b|ओटीपी|पिन)",
    re.IGNORECASE,
)

_MESSAGING_APPS = {
    "whatsapp",
    "whatsapp business",
    "telegram",
    "messages",
    "sms",
    "signal",
    "slack",
    "discord",
    "teams",
    "microsoft teams",
    "messenger",
}

_NOTICE_APPS = {
    "classroom",
    "google classroom",
    "moodle",
    "canvas",
    "erp",
    "college",
    "university",
    "noticeboard",
}

_NOTICE_KEYWORDS = (
    "college notice",
    "notice",
    "circular",
    "announcement",
    "exam schedule",
    "timetable",
    "assignment",
    "lecture",
    "seminar",
    "college",
    "campus",
)

_TOPIC_HINTS = (
    "wiring",
    "pcb",
    "battery",
    "sensor",
    "firmware",
    "motor",
    "chassis",
    "demo",
    "deadline",
    "submission",
    "viva",
    "slides",
    "report",
    "meeting",
    "code",
    "server",
)

_DISALLOWED_INPUT_KEYS = frozenset(
    {
        "pending_intent",
        "pendingintent",
        "content_intent",
        "delete_intent",
        "action_token",
        "action_tokens",
        "actions",
        "extras",
        "remote_views",
    }
)


def _default_rules() -> dict[str, Any]:
    return {
        "vip_contacts": [],
        "project_keywords": [],
        "muted_apps": [],
        "retention_hours": DEFAULT_RETENTION_HOURS,
        "max_snippet_chars": DEFAULT_MAX_SNIPPET_CHARS,
    }


def _clean_text(value: Any, max_len: int) -> str:
    raw = str(value or "")
    raw = re.sub(r"[\x00-\x1f\x7f]+", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    if len(raw) <= max_len:
        return raw
    return raw[:max_len].rstrip()


def _normalize_timestamp(ts: Any, fallback_epoch: float) -> float:
    """Normalize epoch seconds, epoch milliseconds, datetime, or ISO strings to UTC seconds."""
    if ts is None or ts == "":
        return fallback_epoch
    if isinstance(ts, datetime):
        dt = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    if isinstance(ts, (int, float)):
        val = float(ts)
        if val > 1e11:  # Android postTime is milliseconds
            return val / 1000.0
        return val
    try:
        numeric = float(str(ts).strip())
        return numeric / 1000.0 if numeric > 1e11 else numeric
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(str(ts).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return fallback_epoch


def is_sensitive_notification(
    app_name: str,
    title: str,
    short_snippet: str,
    package_name: str = "",
) -> tuple[bool, str]:
    """Return (True, reason) if the notification must be hard-dropped for privacy."""
    pkg = (package_name or "").strip().lower()
    if pkg:
        if pkg in SENSITIVE_APP_PACKAGES or any(
            token in pkg
            for token in (
                ".bank",
                "bank.",
                "upi",
                "authenticator",
                "bitwarden",
                "onepassword",
                "keepass",
                "lastpass",
                "password",
            )
        ):
            return True, "sensitive_app"

    if _SENSITIVE_APP_RE.search(app_name or ""):
        return True, "sensitive_app"

    if _SENSITIVE_CONTENT_RE.search(f"{title or ''} {short_snippet or ''}"):
        return True, "sensitive_keyword"

    return False, ""


def _contact_matches(title: str, contact: str) -> bool:
    t = (title or "").strip().lower()
    c = (contact or "").strip().lower()
    if not t or not c:
        return False
    if t == c:
        return True
    pattern = re.compile(rf"(?<!\w){re.escape(c)}(?!\w)", re.IGNORECASE)
    return bool(pattern.search(t))


def _keyword_matches(text: str, keyword: str) -> bool:
    hay = (text or "").lower()
    kw = (keyword or "").strip().lower()
    if not hay or not kw:
        return False
    if " " in kw:
        return kw in hay
    pattern = re.compile(rf"(?<!\w){re.escape(kw)}(?!\w)", re.IGNORECASE)
    return bool(pattern.search(hay))


class NotificationTriageEngine:
    """Classifies plain-text notifications, speaks URGENT alerts, and batches noise in SQLite."""

    def __init__(
        self,
        db_path: str | Path,
        rules_path: str | Path = "notification_rules.json",
        *,
        is_paused_fn: Callable[[], bool] | None = None,
        on_speak_urgent: Callable[[str, dict[str, Any]], Any] | None = None,
        on_dashboard_highlight: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:" and self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.rules_path = Path(rules_path)
        self._is_paused_fn = is_paused_fn or (lambda: False)
        self._on_speak_urgent = on_speak_urgent
        self._on_dashboard_highlight = on_dashboard_highlight
        self._quiet_batch_mode: bool = False
        self._quiet_batch_reason: str = ""
        self._lock = threading.RLock()
        self._rules_mtime: float | None = None
        self._rules: dict[str, Any] = _default_rules()
        self._load_rules(force=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    app_name TEXT NOT NULL,
                    title TEXT NOT NULL,
                    short_snippet TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    priority TEXT NOT NULL DEFAULT 'BATCH',
                    notification_timestamp REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    summarized INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_notifications_expires ON notifications(expires_at);
                CREATE INDEX IF NOT EXISTS idx_notifications_priority ON notifications(priority, summarized);
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------------- Rules file handling ----------------

    def _load_rules(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not self.rules_path.exists():
                if force or self._rules_mtime is not None:
                    self._rules = _default_rules()
                    self._rules_mtime = None
                return self._rules
            try:
                mtime = self.rules_path.stat().st_mtime
            except OSError:
                return self._rules
            if not force and self._rules_mtime == mtime:
                return self._rules
            try:
                loaded = json.loads(self.rules_path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict):
                    raise ValueError("notification_rules.json root must be a JSON object")
                rules = _default_rules()
                for key in ("vip_contacts", "project_keywords", "muted_apps"):
                    val = loaded.get(key, [])
                    if isinstance(val, list):
                        rules[key] = [str(item).strip() for item in val if str(item).strip()]
                retention = int(loaded.get("retention_hours", DEFAULT_RETENTION_HOURS))
                rules["retention_hours"] = max(1, min(168, retention))
                max_chars = int(loaded.get("max_snippet_chars", DEFAULT_MAX_SNIPPET_CHARS))
                rules["max_snippet_chars"] = max(40, min(500, max_chars))
                self._rules = rules
                self._rules_mtime = mtime
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to parse %s: %s", self.rules_path, exc)
            return self._rules

    def _save_rules(self, rules: dict[str, Any]) -> None:
        with self._lock:
            self.rules_path.parent.mkdir(parents=True, exist_ok=True)
            serialized = json.dumps(rules, indent=2, ensure_ascii=False) + "\n"
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self.rules_path.parent),
                prefix=".notification_rules_",
                suffix=".tmp",
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(serialized)
                os.replace(tmp_name, self.rules_path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            self._rules = rules
            try:
                self._rules_mtime = self.rules_path.stat().st_mtime
            except OSError:
                self._rules_mtime = None

    def get_rules(self) -> dict[str, Any]:
        """Return a copy of the active notification rules."""
        rules = self._load_rules()
        return {
            "vip_contacts": list(rules["vip_contacts"]),
            "project_keywords": list(rules["project_keywords"]),
            "muted_apps": list(rules["muted_apps"]),
            "retention_hours": int(rules["retention_hours"]),
            "max_snippet_chars": int(rules["max_snippet_chars"]),
        }

    # ---------------- Quiet Batch Mode (Milestone 44 Deep Focus Shield) ----------------

    @property
    def quiet_batch_mode(self) -> bool:
        """True when quiet batch mode is temporarily suppressing non-emergency speech."""
        with self._lock:
            return self._quiet_batch_mode

    def set_quiet_batch_mode(self, enabled: bool, reason: str = "") -> dict[str, Any]:
        """Enable or disable quiet batch mode (restoring normal triage when disabled)."""
        with self._lock:
            self._quiet_batch_mode = bool(enabled)
            self._quiet_batch_reason = str(reason or "").strip() if enabled else ""
            return {
                "quiet_batch_mode": self._quiet_batch_mode,
                "reason": self._quiet_batch_reason,
            }

    def quiet_batch_status(self) -> dict[str, Any]:
        """Return current quiet batch mode state."""
        with self._lock:
            return {
                "quiet_batch_mode": self._quiet_batch_mode,
                "reason": self._quiet_batch_reason,
            }

    # ---------------- SAFE rule mutation tools ----------------

    def add_vip_contact(self, name: str) -> dict[str, Any]:
        """SAFE tool: add a contact name to vip_contacts in notification_rules.json."""
        clean_name = _clean_text(name, 80)
        if not clean_name:
            raise ValueError("Contact name must not be empty.")
        rules = self.get_rules()
        existing_lower = {c.lower() for c in rules["vip_contacts"]}
        already_present = clean_name.lower() in existing_lower
        if not already_present:
            rules["vip_contacts"].append(clean_name)
            self._save_rules(rules)
        return {
            "ok": True,
            "added": clean_name,
            "already_present": already_present,
            "vip_contacts": list(rules["vip_contacts"]),
        }

    def mute_app_notifications(self, app_name: str) -> dict[str, Any]:
        """SAFE tool: mute an app so its alerts go straight to batched low-priority summaries."""
        clean_app = _clean_text(app_name, 80)
        if not clean_app:
            raise ValueError("App name must not be empty.")
        rules = self.get_rules()
        existing_lower = {a.lower() for a in rules["muted_apps"]}
        already_present = clean_app.lower() in existing_lower
        if not already_present:
            rules["muted_apps"].append(clean_app)
            self._save_rules(rules)
        return {
            "ok": True,
            "muted": clean_app,
            "already_present": already_present,
            "muted_apps": list(rules["muted_apps"]),
        }

    # ---------------- Pruning & Classification ----------------

    def prune_expired(self, now: float | None = None) -> int:
        """Delete notifications older than retention_hours (default 24h)."""
        rules = self._load_rules()
        retention_seconds = int(rules["retention_hours"]) * 3600
        now_ts = time.time() if now is None else float(now)
        cutoff_ts = now_ts - retention_seconds
        now_iso = datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM notifications WHERE notification_timestamp <= ? OR expires_at <= ?",
                (cutoff_ts, now_iso),
            )
            return int(cur.rowcount or 0)

    def _classify(
        self,
        *,
        app_name: str,
        title: str,
        short_snippet: str,
        package_name: str = "",
    ) -> tuple[PriorityLevel, str, str]:
        """Return (priority, category, reason)."""
        sensitive, sens_reason = is_sensitive_notification(
            app_name=app_name,
            title=title,
            short_snippet=short_snippet,
            package_name=package_name,
        )
        if sensitive:
            return "DROPPED", "sensitive", sens_reason

        rules = self._load_rules()
        app_lower = app_name.lower()

        # 1. Muted apps always batch silently as low-priority
        for muted in rules["muted_apps"]:
            if muted.lower() == app_lower or muted.lower() in app_lower:
                return "BATCH", "low_priority", f"muted_app:{muted}"

        # 2. VIP contact match -> URGENT
        for vip in rules["vip_contacts"]:
            if _contact_matches(title, vip):
                return "URGENT", self._infer_category(app_name, title, short_snippet), f"vip_contact:{vip}"

        # 3. Project / urgent keyword match -> URGENT
        combined = f"{title} {short_snippet}"
        for kw in rules["project_keywords"]:
            if _keyword_matches(combined, kw):
                return "URGENT", self._infer_category(app_name, title, short_snippet), f"project_keyword:{kw}"

        # 4. Everything else -> silent BATCH
        return "BATCH", self._infer_category(app_name, title, short_snippet), "default_batch"

    def _infer_category(self, app_name: str, title: str, short_snippet: str) -> str:
        app_lower = app_name.strip().lower()
        combined = f"{title} {short_snippet}".lower()
        if app_lower in _NOTICE_APPS or any(kw in combined for kw in _NOTICE_KEYWORDS):
            return "notice"
        if app_lower in _MESSAGING_APPS:
            return "message"
        return "general"

    def _extract_topic_hint(self, text: str) -> str:
        rules = self._load_rules()
        candidates = list(rules["project_keywords"]) + list(_TOPIC_HINTS)
        seen: set[str] = set()
        for kw in candidates:
            kw_low = kw.strip().lower()
            if not kw_low or kw_low in seen:
                continue
            seen.add(kw_low)
            if _keyword_matches(text, kw_low):
                return kw_low
        return ""

    def _build_urgent_alert(
        self,
        *,
        app_name: str,
        title: str,
        short_snippet: str,
        language: str = "en",
    ) -> str:
        sender = title or app_name
        body = short_snippet.rstrip(".!?")
        lang = (language or "en").strip().lower()
        if lang in ("mr", "minglish"):
            if body:
                msg = f"तातडीची सूचना: {app_name} वर {sender} चा संदेश, {body}."
            else:
                msg = f"तातडीची सूचना: {app_name} वर {sender} कडून संदेश आला आहे."
        elif lang in ("hi", "hinglish"):
            if body:
                msg = f"जरूरी सूचना: {app_name} पर {sender} का संदेश, {body}."
            else:
                msg = f"जरूरी सूचना: {app_name} पर {sender} का नया संदेश है."
        else:
            if body:
                msg = f"Urgent alert from {sender} on {app_name}: {body}."
            else:
                msg = f"Urgent alert from {sender} on {app_name}."
        return sanitize_spoken_reply(msg)

    # ---------------- Ingest pipeline ----------------

    def ingest(
        self,
        payload: dict[str, Any],
        *,
        language: str = "en",
        now: float | None = None,
    ) -> dict[str, Any]:
        """Process a single incoming plain-text notification from Android/PC."""
        now_ts = time.time() if now is None else float(now)
        self.prune_expired(now=now_ts)

        # Explicitly ignore any disallowed keys (PendingIntent, action tokens, etc.)
        safe_input = {k: v for k, v in payload.items() if k.lower() not in _DISALLOWED_INPUT_KEYS}

        rules = self._load_rules()
        max_len = int(rules["max_snippet_chars"])
        app_name = _clean_text(safe_input.get("app_name"), 80)
        title = _clean_text(safe_input.get("title"), 100)
        short_snippet = _clean_text(safe_input.get("short_snippet"), max_len)
        package_name = _clean_text(safe_input.get("package_name"), 140)
        notif_ts = _normalize_timestamp(safe_input.get("timestamp"), fallback_epoch=now_ts)

        if not app_name or (not title and not short_snippet):
            return {
                "priority": "DROPPED",
                "saved": False,
                "spoken": False,
                "dashboard_highlight": False,
                "reason": "empty_notification",
                "spoken_alert": None,
            }

        priority, category, reason = self._classify(
            app_name=app_name,
            title=title,
            short_snippet=short_snippet,
            package_name=package_name,
        )

        if priority == "DROPPED":
            return {
                "priority": "DROPPED",
                "saved": False,
                "spoken": False,
                "dashboard_highlight": False,
                "reason": reason,
                "spoken_alert": None,
            }

        retention_hours = int(rules["retention_hours"])
        created_iso = datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat()
        expires_iso = (
            datetime.fromtimestamp(notif_ts, tz=timezone.utc) + timedelta(hours=retention_hours)
        ).isoformat()

        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO notifications (
                    app_name, title, short_snippet, category, priority,
                    notification_timestamp, created_at, expires_at, summarized
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    app_name,
                    title,
                    short_snippet,
                    category,
                    priority,
                    notif_ts,
                    created_iso,
                    expires_iso,
                ),
            )
            row_id = int(cur.lastrowid or 0)

        record = {
            "id": row_id,
            "app_name": app_name,
            "title": title,
            "short_snippet": short_snippet,
            "category": category,
            "priority": priority,
            "timestamp": notif_ts,
            "created_at": created_iso,
            "expires_at": expires_iso,
            "reason": reason,
        }

        if priority == "URGENT":
            spoken_alert = self._build_urgent_alert(
                app_name=app_name,
                title=title,
                short_snippet=short_snippet,
                language=language,
            )
            record["spoken_alert"] = spoken_alert
            paused = bool(self._is_paused_fn())
            with self._lock:
                quiet_batch = self._quiet_batch_mode
                quiet_reason = self._quiet_batch_reason or "quiet_batch_mode"
            combined_text = f"{title} {short_snippet}"
            is_critical_override = reason in {
                "project_keyword:emergency",
                "project_keyword:server down",
            } or any(
                _keyword_matches(combined_text, kw) for kw in ("emergency", "server down")
            )
            spoken = False
            suppressed_reason: str | None = None
            dashboard_highlight = True
            if paused:
                suppressed_reason = "paused"
            elif quiet_batch and not is_critical_override:
                suppressed_reason = quiet_reason
                dashboard_highlight = False
                record["quiet_batched"] = True
            else:
                if self._on_speak_urgent is not None:
                    self._on_speak_urgent(spoken_alert, record)
                spoken = True

            if dashboard_highlight and self._on_dashboard_highlight is not None:
                self._on_dashboard_highlight(record)

            return {
                "priority": "URGENT",
                "saved": True,
                "spoken": spoken,
                "suppressed_reason": suppressed_reason,
                "quiet_batch_mode": quiet_batch,
                "dashboard_highlight": dashboard_highlight,
                "reason": reason,
                "spoken_alert": spoken_alert,
                "notification": record,
            }

        # BATCH: saved silently, no speech, no urgent highlight
        return {
            "priority": "BATCH",
            "saved": True,
            "spoken": False,
            "dashboard_highlight": False,
            "reason": reason,
            "spoken_alert": None,
            "notification": record,
        }

    # ---------------- Queries & Grouped Summary ----------------

    def list_notifications(
        self,
        *,
        priority: PriorityLevel | None = None,
        limit: int = 50,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        """Auto-prune expired items and list recent stored notifications."""
        self.prune_expired(now=now)
        with self._lock:
            if priority:
                rows = self._conn.execute(
                    """
                    SELECT id, app_name, title, short_snippet, category, priority,
                           notification_timestamp AS timestamp, created_at, expires_at, summarized
                    FROM notifications
                    WHERE priority = ?
                    ORDER BY notification_timestamp DESC, id DESC
                    LIMIT ?
                    """,
                    (priority, max(1, min(200, int(limit)))),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT id, app_name, title, short_snippet, category, priority,
                           notification_timestamp AS timestamp, created_at, expires_at, summarized
                    FROM notifications
                    ORDER BY notification_timestamp DESC, id DESC
                    LIMIT ?
                    """,
                    (max(1, min(200, int(limit))),),
                ).fetchall()
        return [dict(row) for row in rows]

    def summarize_missed_notifications(
        self,
        language: str = "en",
        *,
        mark_summarized: bool = False,
        now: float | None = None,
    ) -> dict[str, Any]:
        """SAFE tool: prune >24h alerts and return a crisp grouped summary in EN/MR/HI."""
        pruned_count = self.prune_expired(now=now)
        with self._lock:
            batch_rows = [
                dict(row)
                for row in self._conn.execute(
                    """
                    SELECT id, app_name, title, short_snippet, category,
                           notification_timestamp AS timestamp
                    FROM notifications
                    WHERE priority = 'BATCH'
                    ORDER BY notification_timestamp ASC, id ASC
                    """
                ).fetchall()
            ]
            urgent_count = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM notifications WHERE priority = 'URGENT'"
                ).fetchone()[0]
            )
            if mark_summarized and batch_rows:
                ids = [r["id"] for r in batch_rows]
                placeholders = ",".join("?" for _ in ids)
                self._conn.execute(
                    f"UPDATE notifications SET summarized = 1 WHERE id IN ({placeholders})",
                    ids,
                )

        # Group batched notifications cleanly
        message_groups: dict[tuple[str, str], int] = defaultdict(int)
        notice_count = 0
        college_notice_count = 0
        app_groups: Counter[str] = Counter()
        low_priority_count = 0

        for row in batch_rows:
            cat = row["category"]
            app_name = row["app_name"]
            title = row["title"] or app_name
            snippet = row["short_snippet"]
            if cat == "low_priority":
                low_priority_count += 1
            elif cat == "notice":
                notice_count += 1
                combined = f"{app_name} {title} {snippet}".lower()
                if any(w in combined for w in ("college", "classroom", "moodle", "canvas", "campus", "hod", "exam")):
                    college_notice_count += 1
            elif cat == "message":
                topic = self._extract_topic_hint(f"{title} {snippet}")
                message_groups[(title, topic)] += 1
            else:
                app_groups[app_name] += 1

        lang = (language or "en").strip().lower()
        phrases: list[str] = []
        structured_groups: list[dict[str, Any]] = []

        for (sender, topic), count in message_groups.items():
            structured_groups.append(
                {"kind": "message", "sender": sender, "topic": topic, "count": count}
            )
            if lang in ("mr", "minglish"):
                topic_part = f" {topic} बद्दल" if topic else ""
                word = "संदेश"
                phrases.append(f"{sender} कडून{topic_part} {count} {word}")
            elif lang in ("hi", "hinglish"):
                topic_part = f" {topic} के बारे में" if topic else ""
                word = "संदेश"
                phrases.append(f"{sender} के{topic_part} {count} {word}")
            else:
                word = "message" if count == 1 else "messages"
                topic_part = f" about {topic}" if topic else ""
                phrases.append(f"{count} {word} from {sender}{topic_part}")

        if notice_count > 0:
            is_college = college_notice_count > 0 and college_notice_count == notice_count
            structured_groups.append(
                {
                    "kind": "notice",
                    "label": "college notice" if is_college else "notice",
                    "count": notice_count,
                }
            )
            if lang in ("mr", "minglish"):
                label = "कॉलेज नोटीस" if is_college else "सूचना"
                phrases.append(f"{notice_count} {label}")
            elif lang in ("hi", "hinglish"):
                label = "कॉलेज नोटिस" if is_college else "नोटिस"
                phrases.append(f"{notice_count} {label}")
            else:
                noun = "college notice" if is_college else "notice"
                plural = noun if notice_count == 1 else f"{noun}s"
                phrases.append(f"{notice_count} {plural}")

        for app_name, count in app_groups.items():
            structured_groups.append({"kind": "general", "app_name": app_name, "count": count})
            if lang in ("mr", "minglish"):
                phrases.append(f"{app_name} वरून {count} अपडेट")
            elif lang in ("hi", "hinglish"):
                phrases.append(f"{app_name} से {count} अपडेट")
            else:
                noun = "alert" if count == 1 else "alerts"
                phrases.append(f"{count} {noun} from {app_name}")

        if low_priority_count > 0:
            structured_groups.append({"kind": "low_priority", "count": low_priority_count})
            if lang in ("mr", "minglish"):
                phrases.append(f"{low_priority_count} कमी महत्त्वाच्या सूचना वगळल्या")
            elif lang in ("hi", "hinglish"):
                phrases.append(f"{low_priority_count} कम जरूरी अलर्ट छोड़े गए")
            else:
                noun = "alert" if low_priority_count == 1 else "alerts"
                phrases.append(f"{low_priority_count} low-priority {noun} skipped")

        if not phrases:
            if lang in ("mr", "minglish"):
                spoken = "कोणत्याही नवीन सूचना नाहीत."
            elif lang in ("hi", "hinglish"):
                spoken = "कोई नई छूटी हुई सूचना नहीं है."
            else:
                spoken = "You have no missed notifications."
        else:
            if lang in ("mr", "minglish"):
                joined = self._join_list(phrases, "आणि")
                spoken = f"तुमच्याकडे {joined}."
            elif lang in ("hi", "hinglish"):
                joined = self._join_list(phrases, "और")
                spoken = f"आपके पास {joined}."
            else:
                joined = self._join_list(phrases, "and")
                spoken = f"You missed {joined}."

        spoken = sanitize_spoken_reply(spoken)
        return {
            "ok": True,
            "language": lang,
            "spoken_summary": spoken,
            "total_batched": len(batch_rows),
            "skipped_low_priority": low_priority_count,
            "notice_count": notice_count,
            "urgent_count": urgent_count,
            "pruned_count": pruned_count,
            "groups": structured_groups,
        }

    @staticmethod
    def _join_list(items: list[str], conjunction: str) -> str:
        if len(items) == 1:
            return items[0]
        if len(items) == 2:
            return f"{items[0]} {conjunction} {items[1]}"
        return f"{', '.join(items[:-1])}, {conjunction} {items[-1]}"
