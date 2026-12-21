"""Lightweight plain-English activity log for JARVIS.

Records one JSONL row per action:
- timestamp (ISO-8601 UTC)
- device ("brain" | "pc" | "android")
- command_summary (short plain-English summary; never raw secrets or banking screens)
- model
- tool_action
- latency_ms
- status ("PASS" | "FAIL")
- reason

Security invariants:
- Automatically redacts API keys, bearer tokens, and secret query values.
- Automatically masks sensitive banking / UPI / payment / password / OTP screen entries.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

DEFAULT_ACTIVITY_LOG_PATH = Path("logs/jarvis_activity.jsonl")

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z\-_]{12,}"),
    re.compile(r"\bsk[-_][0-9A-Za-z\-_]{10,}\b"),
    re.compile(r"(?i)(bearer\s+)[0-9A-Za-z\-_.]{10,}"),
    re.compile(r"(?i)((?:api[_-]?key|token|password|secret)\s*[=:]\s*)['\"]?[^\s'\",;]{6,}['\"]?"),
)

_SENSITIVE_SCREEN_RE = re.compile(
    r"\b(?:upi|gpay|google\s*pay|phonepe|paytm|bhim|hdfc|icici|sbi|axis\s*bank|kotak|"
    r"net\s*banking|bank\s*account|cvv|otp|pin\s*code|mpin|password\s*manager|"
    r"bitwarden|1password|authenticator|lastpass|credit\s*card|debit\s*card)\b",
    re.IGNORECASE,
)

_LOCK = threading.Lock()


def redact_activity_text(text: str, *, max_len: int = 120) -> str:
    """Redact secrets and mask sensitive banking/auth text for safe logging."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return ""
    if _SENSITIVE_SCREEN_RE.search(cleaned):
        return "[REDACTED_SENSITIVE_SCREEN]"
    for idx, pat in enumerate(_SECRET_PATTERNS):
        if idx in (2, 3):
            cleaned = pat.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pat.sub("[REDACTED]", cleaned)
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3] + "..."
    return cleaned


def is_sensitive_activity(text: str) -> bool:
    """Return True if ``text`` references banking, UPI, password, or OTP screens."""
    return bool(_SENSITIVE_SCREEN_RE.search(text or ""))


def record_activity(
    *,
    device: str,
    command_summary: str,
    model: str,
    tool_action: str,
    latency_ms: float,
    status: Literal["PASS", "FAIL"],
    reason: str = "",
    log_path: str | Path = DEFAULT_ACTIVITY_LOG_PATH,
) -> dict[str, Any]:
    """Append a single redacted plain-English activity entry to the JSONL log."""
    safe_summary = redact_activity_text(command_summary, max_len=100)
    if is_sensitive_activity(command_summary):
        safe_reason = "[REDACTED_SENSITIVE_SCREEN]"
    else:
        safe_reason = redact_activity_text(reason, max_len=160)
    entry: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "device": (device or "brain").strip().lower(),
        "command_summary": safe_summary,
        "model": (model or "").strip(),
        "tool_action": (tool_action or "reply").strip(),
        "latency_ms": round(max(0.0, float(latency_ms)), 1),
        "status": "PASS" if str(status).upper() == "PASS" else "FAIL",
        "reason": safe_reason,
    }
    path = Path(log_path)
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def read_recent_activity(
    *,
    limit: int = 50,
    log_path: str | Path = DEFAULT_ACTIVITY_LOG_PATH,
) -> list[dict[str, Any]]:
    """Return the most recent ``limit`` activity entries (newest last)."""
    path = Path(log_path)
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    out: list[dict[str, Any]] = []
    for raw in lines[-max(1, limit) :]:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                out.append(obj)
        except ValueError:
            continue
    return out
