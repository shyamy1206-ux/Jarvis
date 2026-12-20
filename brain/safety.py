"""Brain-layer safety helpers for MCP plug-ins and untrusted external outputs.

Re-exports canonical policy primitives from ``shared.safety`` and adds:
- Prefix-based read-only classification for external MCP tools
  (``get_``, ``list_``, ``search_``, ``read_``, ``fetch_`` -> ``SAFE``;
  everything else -> ``CONFIRM_REQUIRED``).
- Plain-English confirmation previews showing the exact arguments before running.
- Untrusted external content wrapping so prompt injections inside emails,
  calendar invites, GitHub issues, or docs can never trigger actions.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from brain.resilience import wrap_untrusted_text
from shared.safety import (
    ConfirmationManager,
    PendingAction,
    SafetyDecision,
    SafetyGate,
    SafetyLevel,
    ToolSpec,
    ToolTier,
    _ALWAYS_CONFIRM_TOOL_KEYWORDS,
    build_approval_preview,
    check_permanent_denylist,
    classify_command_risk,
    is_destructive_shell_command,
    is_explicit_confirmation,
    revalidate_tool_arguments,
)

# Only MCP tools starting with one of these prefixes are auto-classified as SAFE.
READ_ONLY_MCP_PREFIXES: tuple[str, ...] = (
    "get_",
    "list_",
    "search_",
    "read_",
    "fetch_",
)

_MAX_PREVIEW_VALUE_LEN = 240
_SECRET_ARG_KEY_RE = re.compile(
    r"(token|secret|password|passwd|api_?key|authorization|bearer|cookie|credential)",
    re.IGNORECASE,
)


def _matches_always_confirm_keyword(tool_name: str) -> bool:
    """Return True if ``tool_name`` matches a mandatory CONFIRM_REQUIRED keyword."""
    lowered = (tool_name or "").strip().lower()
    for keyword in _ALWAYS_CONFIRM_TOOL_KEYWORDS:
        if keyword == "kill":
            if re.search(r"(?:^|_)(?:task|t)?kill(?:_|$)", lowered):
                return True
        elif keyword in lowered:
            return True
    return False


def is_read_only_mcp_tool(tool_name: str) -> bool:
    """Return True only for read-only MCP tool names starting with safe prefixes.

    Any tool containing a mandatory confirmation keyword (e.g. ``delete``,
    ``send_email``, ``payment``, ``kill``) is never considered read-only even
    if it starts with a read-only prefix.
    """
    cleaned = (tool_name or "").strip().lower()
    if not cleaned:
        return False
    if _matches_always_confirm_keyword(cleaned):
        return False
    return cleaned.startswith(READ_ONLY_MCP_PREFIXES)


def classify_mcp_tool_safety(tool_name: str) -> ToolTier:
    """Classify an external MCP tool as ``SAFE`` or ``CONFIRM_REQUIRED``.

    - Names starting with ``get_``, ``list_``, ``search_``, ``read_``, ``fetch_``
      (and free of mandatory confirmation keywords) -> ``ToolTier.SAFE``.
    - ALL other MCP tools -> ``ToolTier.CONFIRM_REQUIRED``.
    """
    if is_read_only_mcp_tool(tool_name):
        return ToolTier.SAFE
    return ToolTier.CONFIRM_REQUIRED


def _format_preview_value(key: str, value: Any) -> str:
    """Format an argument value for a human-readable confirmation preview."""
    if _SECRET_ARG_KEY_RE.search(key):
        return "[REDACTED]"
    if isinstance(value, (dict, list)):
        try:
            rendered = json.dumps(value, ensure_ascii=False)
        except TypeError:
            rendered = str(value)
    else:
        rendered = str(value)
    rendered = rendered.replace("\r\n", " ").replace("\n", " ").strip()
    if len(rendered) > _MAX_PREVIEW_VALUE_LEN:
        return rendered[: _MAX_PREVIEW_VALUE_LEN - 3] + "..."
    return rendered


def _humanize_tool_action(server_name: str, tool_name: str) -> str:
    """Convert an MCP server + tool name into a plain-English action phrase."""
    label = (tool_name or "action").strip().replace("_", " ").replace("-", " ")
    server_label = (server_name or "app").strip().replace("_", " ").replace("-", " ")
    if not label:
        return f"Run an action on {server_label}"
    return f"{label[0].upper()}{label[1:]} on {server_label}"


def build_mcp_confirmation_preview(
    server_name: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    description: str = "",
) -> dict[str, Any]:
    """Build a clear plain-English confirmation preview with exact arguments."""
    args = dict(arguments or {})
    action_title = _humanize_tool_action(server_name, tool_name)
    safe_args = {str(k): _format_preview_value(str(k), v) for k, v in args.items()}

    lines = [
        f"About to run: {action_title} ({server_name}.{tool_name})",
    ]
    if description.strip():
        lines.append(f"What it does: {description.strip()}")
    if safe_args:
        lines.append("Exact details:")
        for key, rendered in safe_args.items():
            lines.append(f"  - {key}: {rendered}")
    else:
        lines.append("Exact details: (no arguments)")
    lines.append("Approve only if these details look right. This action may change external data.")

    change_summary = (
        f"{action_title} with "
        + (", ".join(f"{k}={v}" for k, v in safe_args.items()) if safe_args else "no arguments")
    )
    return {
        "server": server_name,
        "tool": tool_name,
        "tool_name": f"mcp_{server_name}_{tool_name}",
        "target": f"mcp:{server_name}",
        "action_title": action_title,
        "exact_target": f"{server_name}.{tool_name}",
        "exact_arguments": safe_args,
        "change_summary": change_summary,
        "reversible": False,
        "preview_text": "\n".join(lines),
    }


def _serialize_mcp_content(content: Any) -> str:
    """Convert raw MCP tool output into a deterministic text string before wrapping."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    try:
        return json.dumps(content, ensure_ascii=False, indent=2, default=str)
    except TypeError:
        return str(content)


def wrap_mcp_untrusted_content(server_name: str, tool_name: str, content: Any) -> str:
    """Wrap any data returned by an MCP tool as untrusted external content.

    Uses Jarvis's canonical ``<untrusted_external_data source="..." trust="none">``
    envelope (stripping forged closing tags) so prompt-injection text inside
    emails, calendar invites, GitHub issues, or files cannot trigger actions.
    """
    source = f"mcp:{server_name}:{tool_name}"
    serialized = _serialize_mcp_content(content)
    return wrap_untrusted_text(source, serialized)


DEFAULT_ONE_TIME_TOKEN_TTL_SECONDS = 300.0  # 5 minutes
VALID_ONE_TIME_DECISIONS: frozenset[str] = frozenset({"allow", "deny"})


@dataclass
class _OneTimeTokenEntry:
    token: str
    approval_id: str
    decision: str
    expires_at: float
    used: bool = False


class OneTimeApprovalTokenStore:
    """Single-use, short-lived (5-minute) callback tokens for 1-tap ``ntfy`` approvals.

    Each token is cryptographically random and bound strictly to one
    ``(approval_id, decision)`` pair. Consuming a token for an approval
    immediately invalidates BOTH tokens for that ``approval_id`` so an alert
    can never be replayed or flipped after a single tap.
    """

    def __init__(
        self,
        *,
        default_ttl_seconds: float = DEFAULT_ONE_TIME_TOKEN_TTL_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.default_ttl_seconds = max(1.0, float(default_ttl_seconds))
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._entries: dict[str, _OneTimeTokenEntry] = {}

    def _purge_expired_unlocked(self, now: float) -> None:
        expired = [tok for tok, entry in self._entries.items() if entry.used or now >= entry.expires_at]
        for tok in expired:
            self._entries.pop(tok, None)

    def issue_pair(
        self,
        approval_id: str,
        *,
        ttl_seconds: float | None = None,
    ) -> dict[str, str]:
        """Issue a fresh ``{"allow": token, "deny": token}`` pair for ``approval_id``."""
        aid = str(approval_id or "").strip()
        if not aid:
            raise ValueError("approval_id must be non-empty.")
        ttl = self.default_ttl_seconds if ttl_seconds is None else max(1.0, float(ttl_seconds))
        now = self._clock()
        expires_at = now + ttl
        allow_tok = secrets.token_urlsafe(32)
        deny_tok = secrets.token_urlsafe(32)
        with self._lock:
            self._purge_expired_unlocked(now)
            # Invalidate any previously issued tokens for the same approval_id.
            stale = [t for t, e in self._entries.items() if e.approval_id == aid]
            for t in stale:
                self._entries.pop(t, None)
            self._entries[allow_tok] = _OneTimeTokenEntry(
                token=allow_tok,
                approval_id=aid,
                decision="allow",
                expires_at=expires_at,
            )
            self._entries[deny_tok] = _OneTimeTokenEntry(
                token=deny_tok,
                approval_id=aid,
                decision="deny",
                expires_at=expires_at,
            )
        return {"allow": allow_tok, "deny": deny_tok}

    def consume(self, token: str | None, *, approval_id: str, decision: str) -> tuple[bool, str]:
        """Validate and immediately consume a single-use token.

        Returns ``(ok, reason)`` where ``reason`` is ``"ok"`` on success, or one
        of ``"missing_token"``, ``"invalid_decision"``, ``"invalid_token"``,
        ``"expired_token"``, ``"scope_mismatch"``.
        """
        cand = (token or "").strip()
        if not cand:
            return False, "missing_token"
        dec = (decision or "").strip().lower()
        if dec not in VALID_ONE_TIME_DECISIONS:
            return False, "invalid_decision"
        aid = str(approval_id or "").strip()
        now = self._clock()

        with self._lock:
            matched: _OneTimeTokenEntry | None = None
            for stored_tok, entry in self._entries.items():
                if secrets.compare_digest(stored_tok.encode("utf-8"), cand.encode("utf-8")):
                    matched = entry
                    break
            if matched is None or matched.used:
                self._purge_expired_unlocked(now)
                return False, "invalid_token"
            if now >= matched.expires_at:
                matched.used = True
                self._purge_expired_unlocked(now)
                return False, "expired_token"
            if matched.approval_id != aid or matched.decision != dec:
                return False, "scope_mismatch"

            # Single-use: invalidate BOTH allow and deny tokens for this approval_id immediately.
            to_remove = [t for t, e in self._entries.items() if e.approval_id == aid]
            for t in to_remove:
                self._entries[t].used = True
                self._entries.pop(t, None)
            self._purge_expired_unlocked(now)
            return True, "ok"

    def revoke_for_approval(self, approval_id: str) -> int:
        """Invalidate any unused tokens for ``approval_id`` (e.g. answered on dashboard)."""
        aid = str(approval_id or "").strip()
        if not aid:
            return 0
        removed = 0
        with self._lock:
            to_remove = [t for t, e in self._entries.items() if e.approval_id == aid]
            for t in to_remove:
                self._entries.pop(t, None)
                removed += 1
        return removed


__all__ = [
    "ConfirmationManager",
    "DEFAULT_ONE_TIME_TOKEN_TTL_SECONDS",
    "OneTimeApprovalTokenStore",
    "PendingAction",
    "READ_ONLY_MCP_PREFIXES",
    "SafetyDecision",
    "SafetyGate",
    "SafetyLevel",
    "ToolSpec",
    "ToolTier",
    "VALID_ONE_TIME_DECISIONS",
    "build_approval_preview",
    "build_mcp_confirmation_preview",
    "check_permanent_denylist",
    "classify_command_risk",
    "classify_mcp_tool_safety",
    "is_destructive_shell_command",
    "is_explicit_confirmation",
    "is_read_only_mcp_tool",
    "revalidate_tool_arguments",
    "wrap_mcp_untrusted_content",
]
