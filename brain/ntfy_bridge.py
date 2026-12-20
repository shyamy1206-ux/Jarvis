"""Lightweight, private ``ntfy`` Push Notification & 1-Tap Approval Bridge.

Sends instant alerts, morning briefings, file attachments, and clickable
Allow/Deny approval buttons straight to the ``ntfy`` mobile app using ``httpx``.

Security & protocol rules:
- JSON notifications are ALWAYS published to ``POST {server_url}/`` with
  ``Content-Type: application/json`` and ``"topic"`` in the body (never to ``/{topic}``).
- ``actions`` is strictly capped at 3 buttons (ntfy specification limit).
- File attachments use ``PUT {server_url}/{topic}`` with a ``Filename`` header
  and enforce a size limit before reading/uploading.
- Resolved approvals are dismissed via ``PUT {server_url}/{topic}/{sequence_id}/clear``.
- The master ``JARVIS_AUTH_TOKEN`` is NEVER allowed inside any ``ntfy`` payload
  or header; any publish attempt containing it is refused immediately.
- Bridge is OFF by default and fails gracefully with a log message when offline.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import string
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlencode

import httpx

logger = logging.getLogger(__name__)

DEFAULT_NTFY_SERVER_URL = "https://ntfy.sh"
DEFAULT_MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024  # 15 MiB (matches public ntfy.sh limit)
MAX_NTFY_ACTIONS = 3
MIN_STRONG_TOPIC_LEN = 20

_TOPIC_ALPHABET = string.ascii_lowercase + string.digits
_SAFE_TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_COMMON_WEAK_TOPICS = frozenset(
    {
        "jarvis",
        "test",
        "alerts",
        "alert",
        "notify",
        "notifications",
        "phone",
        "home",
        "admin",
        "default",
        "mytopic",
        "jarvis-alerts",
        "jarvis-test",
    }
)


def generate_ntfy_topic(*, prefix: str = "jarvis", random_len: int = 24) -> str:
    """Generate a strong, unguessable topic name (e.g. ``jarvis-`` + 24 CSPRNG chars)."""
    clean_prefix = re.sub(r"[^a-z0-9_-]", "", (prefix or "jarvis").lower()).strip("-_") or "jarvis"
    length = max(24, int(random_len))
    suffix = "".join(secrets.choice(_TOPIC_ALPHABET) for _ in range(length))
    return f"{clean_prefix}-{suffix}"


def is_weak_ntfy_topic(topic: str) -> tuple[bool, str]:
    """Check whether an ``ntfy`` topic is short or guessable.

    Public ``ntfy.sh`` topic names act like passwords, so anything shorter than
    ``MIN_STRONG_TOPIC_LEN`` characters or matching common dictionary names is flagged.
    """
    cleaned = (topic or "").strip()
    if not cleaned:
        return True, "Topic is empty."
    if cleaned.lower() in _COMMON_WEAK_TOPICS:
        return True, "Topic name is too common/guessable. Generate a random secret topic."
    if len(cleaned) < MIN_STRONG_TOPIC_LEN:
        return (
            True,
            f"Topic is only {len(cleaned)} characters. Use at least {MIN_STRONG_TOPIC_LEN} random characters on public ntfy servers.",
        )
    if not _SAFE_TOPIC_RE.match(cleaned):
        return True, "Topic may only contain letters, digits, hyphens, and underscores (max 64 chars)."
    if len(set(cleaned.lower())) < 6:
        return True, "Topic has very low randomness. Generate a random secret topic."
    return False, ""


def normalize_ntfy_server_url(raw: str | None) -> str:
    """Normalize an ``ntfy`` server base URL (defaults to ``https://ntfy.sh``)."""
    url = (raw or "").strip().rstrip("/")
    if not url:
        return DEFAULT_NTFY_SERVER_URL
    if not (url.startswith("https://") or url.startswith("http://")):
        url = f"https://{url}"
    return url.rstrip("/")


def normalize_callback_base_url(raw: str | None) -> str:
    """Normalize the Jarvis callback base URL used for 1-tap approval buttons."""
    url = (raw or "").strip().rstrip("/")
    if not url:
        return ""
    if not (url.startswith("https://") or url.startswith("http://")):
        url = f"https://{url}"
    return url.rstrip("/")


def clamp_priority(priority: int | str | None, default: int = 3) -> int:
    """Clamp ntfy priority strictly to ``1..5``."""
    if isinstance(priority, str):
        mapping = {
            "min": 1,
            "low": 2,
            "default": 3,
            "normal": 3,
            "high": 4,
            "urgent": 5,
            "max": 5,
        }
        lowered = priority.strip().lower()
        if lowered in mapping:
            return mapping[lowered]
        try:
            priority = int(lowered)
        except ValueError:
            return default
    if priority is None:
        return default
    try:
        val = int(priority)
    except (TypeError, ValueError):
        return default
    return max(1, min(5, val))


def build_approval_actions(
    *,
    approval_id: str,
    callback_base_url: str,
    allow_token: str,
    deny_token: str,
    include_open_button: bool = True,
) -> list[dict[str, Any]]:
    """Build up to 3 ntfy action buttons for a ``CONFIRM_REQUIRED`` approval alert.

    Uses strictly single-use, short-lived ``X-Approval-Token`` headers bound to
    one ``approval_id`` and decision — NEVER the master ``JARVIS_AUTH_TOKEN``.
    """
    base = normalize_callback_base_url(callback_base_url)
    if not base or not approval_id:
        return []
    safe_id = quote(str(approval_id).strip(), safe="")
    allow_url = f"{base}/api/approvals/{safe_id}/ntfy-decision?{urlencode({'decision': 'allow'})}"
    deny_url = f"{base}/api/approvals/{safe_id}/ntfy-decision?{urlencode({'decision': 'deny'})}"
    actions: list[dict[str, Any]] = [
        {
            "action": "http",
            "label": "Allow",
            "url": allow_url,
            "method": "POST",
            "headers": {"X-Approval-Token": allow_token},
            "clear": True,
        },
        {
            "action": "http",
            "label": "Deny",
            "url": deny_url,
            "method": "POST",
            "headers": {"X-Approval-Token": deny_token},
            "clear": True,
        },
    ]
    if include_open_button:
        actions.append(
            {
                "action": "view",
                "label": "Open Jarvis",
                "url": f"{base}/dashboard",
            }
        )
    return actions[:MAX_NTFY_ACTIONS]


def make_approval_sequence_id(approval_id: str) -> str:
    """Return a stable, URL-safe ntfy ``sequence_id`` for an approval alert."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "-", str(approval_id or "").strip()).strip("-")
    return f"jarvis-apr-{cleaned}"[:64] if cleaned else ""


class NtfyBridge:
    """Async ``httpx`` publisher for private ``ntfy`` push alerts and approvals."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        server_url: str = DEFAULT_NTFY_SERVER_URL,
        topic: str = "",
        token: str = "",
        callback_base_url: str = "",
        master_auth_token_getter: Callable[[], str] | None = None,
        max_attachment_bytes: int = DEFAULT_MAX_ATTACHMENT_BYTES,
        timeout_seconds: float = 8.0,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.enabled: bool = bool(enabled)
        self.server_url: str = normalize_ntfy_server_url(server_url)
        self.topic: str = (topic or "").strip()
        self.token: str = (token or "").strip()
        self.callback_base_url: str = normalize_callback_base_url(callback_base_url)
        self._master_auth_token_getter = master_auth_token_getter
        self.max_attachment_bytes: int = max(1, int(max_attachment_bytes))
        self.timeout_seconds: float = max(1.0, float(timeout_seconds))
        self._http_client = http_client
        self._transport = transport
        # Track active sequence_ids per approval_id so we can clear them once resolved.
        self._approval_sequences: dict[str, str] = {}

    def configure(
        self,
        *,
        enabled: bool | None = None,
        server_url: str | None = None,
        topic: str | None = None,
        token: str | None = None,
        callback_base_url: str | None = None,
    ) -> None:
        """Update live bridge settings without restarting Jarvis."""
        if enabled is not None:
            self.enabled = bool(enabled)
        if server_url is not None:
            self.server_url = normalize_ntfy_server_url(server_url)
        if topic is not None:
            self.topic = (topic or "").strip()
        if token is not None:
            self.token = (token or "").strip()
        if callback_base_url is not None:
            self.callback_base_url = normalize_callback_base_url(callback_base_url)

    @property
    def is_ready(self) -> bool:
        """True when enabled and a non-empty topic is configured."""
        return bool(self.enabled and self.topic)

    def get_subscribe_url(self) -> str:
        """Return the mobile app subscription URL for QR code sharing."""
        if not self.topic:
            return ""
        return f"{self.server_url}/{quote(self.topic, safe='-_')}"

    def _auth_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _assert_no_master_token_leak(self, payload: Any, headers: dict[str, str]) -> None:
        """Hard security guard: refuse to transmit if ``JARVIS_AUTH_TOKEN`` appears anywhere."""
        master = ""
        if self._master_auth_token_getter is not None:
            try:
                master = (self._master_auth_token_getter() or "").strip()
            except Exception:  # noqa: BLE001
                master = ""
        if not master:
            return
        serialized_payload = json.dumps(payload, ensure_ascii=False) if not isinstance(payload, (str, bytes)) else str(payload)
        serialized_headers = json.dumps(headers, ensure_ascii=False)
        if master in serialized_payload or master in serialized_headers:
            raise ValueError("Refusing to send ntfy notification: master JARVIS_AUTH_TOKEN detected in payload or headers.")

    async def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        content: bytes | None = None,
    ) -> httpx.Response:
        if self._http_client is not None:
            return await self._http_client.request(
                method,
                url,
                headers=headers,
                json=json_body,
                content=content,
                timeout=self.timeout_seconds,
            )
        async with httpx.AsyncClient(timeout=self.timeout_seconds, transport=self._transport) as client:
            return await client.request(
                method,
                url,
                headers=headers,
                json=json_body,
                content=content,
            )

    async def publish(
        self,
        *,
        title: str,
        message: str,
        priority: int | str = 3,
        tags: list[str] | None = None,
        markdown: bool = True,
        sequence_id: str | None = None,
        actions: list[dict[str, Any]] | None = None,
        click: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Publish a JSON notification strictly to ``POST {server_url}/``.

        Returns a structured result dict and never raises on network/offline errors.
        """
        if not force and not self.enabled:
            return {"ok": False, "skipped": True, "reason": "ntfy_disabled"}
        if not self.topic:
            return {"ok": False, "skipped": True, "reason": "ntfy_topic_missing"}

        weak, warning = is_weak_ntfy_topic(self.topic)
        if weak:
            logger.warning("ntfy topic privacy warning: %s", warning)

        payload: dict[str, Any] = {
            "topic": self.topic,
            "title": (title or "JARVIS").strip()[:256],
            "message": (message or "").strip()[:4000],
            "priority": clamp_priority(priority),
            "markdown": bool(markdown),
        }
        if tags:
            payload["tags"] = [str(t).strip() for t in tags if str(t).strip()][:10]
        if sequence_id:
            payload["sequence_id"] = str(sequence_id).strip()[:64]
        if click:
            payload["click"] = str(click).strip()
        if actions:
            payload["actions"] = list(actions)[:MAX_NTFY_ACTIONS]

        headers = {"Content-Type": "application/json", **self._auth_headers()}

        # Critical security guard: never leak master JARVIS_AUTH_TOKEN to ntfy servers.
        self._assert_no_master_token_leak(payload, headers)

        root_url = f"{self.server_url}/"
        try:
            resp = await self._request("POST", root_url, headers=headers, json_body=payload)
            ok = 200 <= resp.status_code < 300
            if not ok:
                logger.warning("ntfy publish failed (HTTP %s): %s", resp.status_code, resp.text[:200])
                return {"ok": False, "status_code": resp.status_code, "error": resp.text[:200]}
            result: dict[str, Any] = {"ok": True, "status_code": resp.status_code, "url": root_url}
            if sequence_id:
                result["sequence_id"] = payload["sequence_id"]
            if weak:
                result["warning"] = warning
            return result
        except Exception as exc:  # noqa: BLE001
            logger.warning("ntfy publish offline/error (%s): %s", type(exc).__name__, exc)
            return {"ok": False, "offline": True, "error": str(exc)}

    async def send_file(
        self,
        file_path: str | Path,
        *,
        filename: str | None = None,
        title: str | None = None,
        message: str | None = None,
        priority: int | str = 3,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Upload a file attachment via ``PUT {server_url}/{topic}`` with ``Filename`` header."""
        if not self.enabled:
            return {"ok": False, "skipped": True, "reason": "ntfy_disabled"}
        if not self.topic:
            return {"ok": False, "skipped": True, "reason": "ntfy_topic_missing"}

        path = Path(file_path)
        if not path.is_file():
            return {"ok": False, "error": f"File not found: {path}"}

        size = path.stat().st_size
        if size > self.max_attachment_bytes:
            return {
                "ok": False,
                "error": (
                    f"File size ({size} bytes) exceeds ntfy attachment limit "
                    f"({self.max_attachment_bytes} bytes)."
                ),
            }

        data = path.read_bytes()
        safe_name = (filename or path.name).replace("\r", "").replace("\n", "").strip() or "attachment.bin"
        headers = {
            "Filename": safe_name,
            "Priority": str(clamp_priority(priority)),
            **self._auth_headers(),
        }
        if title:
            headers["Title"] = title.replace("\r", "").replace("\n", "").strip()[:256]
        if message:
            headers["Message"] = message.replace("\r", "").replace("\n", "").strip()[:512]
        if tags:
            headers["Tags"] = ",".join(str(t).strip() for t in tags if str(t).strip())

        self._assert_no_master_token_leak(safe_name + (title or "") + (message or ""), headers)

        upload_url = f"{self.server_url}/{quote(self.topic, safe='-_')}"
        try:
            resp = await self._request("PUT", upload_url, headers=headers, content=data)
            ok = 200 <= resp.status_code < 300
            if not ok:
                logger.warning("ntfy attachment upload failed (HTTP %s): %s", resp.status_code, resp.text[:200])
                return {"ok": False, "status_code": resp.status_code, "error": resp.text[:200]}
            return {"ok": True, "status_code": resp.status_code, "filename": safe_name, "bytes": size}
        except Exception as exc:  # noqa: BLE001
            logger.warning("ntfy attachment upload offline/error (%s): %s", type(exc).__name__, exc)
            return {"ok": False, "offline": True, "error": str(exc)}

    async def clear_notification(self, sequence_id: str) -> dict[str, Any]:
        """Dismiss/clear a previously published notification via ``PUT /{topic}/{sequence_id}/clear``."""
        if not self.enabled or not self.topic:
            return {"ok": False, "skipped": True, "reason": "ntfy_not_configured"}
        seq = (sequence_id or "").strip()
        if not seq:
            return {"ok": False, "skipped": True, "reason": "empty_sequence_id"}

        headers = self._auth_headers()
        self._assert_no_master_token_leak(seq, headers)

        clear_url = f"{self.server_url}/{quote(self.topic, safe='-_')}/{quote(seq, safe='-_')}/clear"
        try:
            resp = await self._request("PUT", clear_url, headers=headers)
            ok = 200 <= resp.status_code < 300
            if not ok:
                logger.warning("ntfy clear failed (HTTP %s): %s", resp.status_code, resp.text[:200])
                return {"ok": False, "status_code": resp.status_code, "error": resp.text[:200]}
            return {"ok": True, "status_code": resp.status_code, "sequence_id": seq}
        except Exception as exc:  # noqa: BLE001
            logger.warning("ntfy clear offline/error (%s): %s", type(exc).__name__, exc)
            return {"ok": False, "offline": True, "error": str(exc)}

    async def send_approval_request(
        self,
        *,
        approval_id: str,
        title: str,
        preview_text: str,
        allow_token: str,
        deny_token: str,
        callback_base_url: str | None = None,
    ) -> dict[str, Any]:
        """Send a ``CONFIRM_REQUIRED`` alert with Allow/Deny 1-tap buttons."""
        seq_id = make_approval_sequence_id(approval_id)
        base = callback_base_url if callback_base_url is not None else self.callback_base_url
        actions = build_approval_actions(
            approval_id=approval_id,
            callback_base_url=base,
            allow_token=allow_token,
            deny_token=deny_token,
            include_open_button=bool(base),
        )
        res = await self.publish(
            title=title or "Approval Required",
            message=preview_text or "A JARVIS action requires your confirmation.",
            priority=4,
            tags=["warning", "shield"],
            markdown=True,
            sequence_id=seq_id,
            actions=actions,
        )
        if res.get("ok") and seq_id:
            self._approval_sequences[str(approval_id)] = seq_id
        return res

    async def clear_approval(self, approval_id: str) -> dict[str, Any]:
        """Dismiss the phone alert for an approval that was resolved on the dashboard."""
        aid = str(approval_id or "").strip()
        seq_id = self._approval_sequences.pop(aid, "")
        if not seq_id:
            seq_id = make_approval_sequence_id(aid)
        return await self.clear_notification(seq_id)

    async def send_test_alert(self, *, force: bool = True) -> dict[str, Any]:
        """Send a quick test alert from the Settings UI."""
        return await self.publish(
            title="JARVIS Phone Alerts Connected",
            message="Your laptop JARVIS is now connected to **ntfy**. Urgent alerts, briefings, and 1-tap approvals will appear here.",
            priority=3,
            tags=["white_check_mark", "robot"],
            markdown=True,
            force=force,
        )
