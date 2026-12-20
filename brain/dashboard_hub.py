"""Real-time event hub backing the JARVIS Live Web Dashboard (/ws/dashboard)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote

from fastapi import WebSocket

from shared.protocol import utc_now_iso

logger = logging.getLogger(__name__)

JarvisLiveState = Literal["Idle", "Listening", "Thinking", "Speaking", "Offline Mode"]
DEFAULT_TELEMETRY_MIN_INTERVAL_S = 0.1  # Max 10 telemetry WebSocket updates/second


def list_safe_glb_models(shared_dir: str | Path) -> list[dict[str, str]]:
    """Return available .glb files strictly inside <shared_dir>/models/."""
    models_dir = (Path(shared_dir) / "models").resolve()
    if not models_dir.is_dir():
        return []
    items: list[dict[str, str]] = []
    for entry in sorted(models_dir.iterdir(), key=lambda p: p.name.lower()):
        try:
            resolved = entry.resolve()
        except OSError:
            continue
        if resolved.parent != models_dir or not resolved.is_file() or resolved.suffix.lower() != ".glb":
            continue
        items.append(
            {
                "filename": entry.name,
                "url": f"/api/dashboard/hud3d/models/{entry.name}",
            }
        )
    return items


def resolve_safe_glb_path(shared_dir: str | Path, filename: str) -> Path:
    """Resolve a .glb filename strictly inside <shared_dir>/models/, blocking traversal.

    Raises ValueError on invalid/traversal paths and FileNotFoundError if absent.
    """
    raw = unquote(filename or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("Invalid model filename.")
    if "/" in raw or "\\" in raw or ".." in raw or Path(raw).is_absolute():
        raise ValueError("Path traversal outside models/ directory is blocked.")

    models_dir = (Path(shared_dir) / "models").resolve()
    candidate = (models_dir / raw).resolve()
    if candidate.parent != models_dir or not candidate.is_relative_to(models_dir):
        raise ValueError("Path traversal outside models/ directory is blocked.")
    if candidate.suffix.lower() != ".glb":
        raise ValueError("Only .glb model files are allowed.")
    if not candidate.is_file():
        raise FileNotFoundError(f"Model '{raw}' not found.")
    return candidate


@dataclass
class DashboardApproval:
    """Clickable Allow/Deny card shown in the dashboard Approval Queue."""

    approval_id: str
    kind: Literal["confirmation", "join_request", "consent", "skill_approval", "routine_step", "plan_step"]
    title: str
    description: str
    requester: str
    target_device: str
    expires_at_epoch: float
    created_at: str = field(default_factory=utc_now_iso)
    exact_preview: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        remaining = max(0, int(round(self.expires_at_epoch - time.time())))
        data: dict[str, Any] = {
            "approval_id": self.approval_id,
            "kind": self.kind,
            "title": self.title,
            "description": self.description,
            "requester": self.requester,
            "target_device": self.target_device,
            "expires_at_epoch": self.expires_at_epoch,
            "remaining_seconds": remaining,
            "created_at": self.created_at,
        }
        if self.exact_preview is not None:
            data["exact_preview"] = dict(self.exact_preview)
            if not data["description"]:
                data["description"] = str(self.exact_preview.get("preview_text") or "")
        return data


class DashboardEventHub:
    """Broadcasts live Jarvis state, last 20 activity events, and approval cards over WebSocket."""

    def __init__(
        self,
        max_activity: int = 20,
        *,
        telemetry_min_interval_s: float = DEFAULT_TELEMETRY_MIN_INTERVAL_S,
    ) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()
        self.state: JarvisLiveState = "Idle"
        self.activity: deque[dict[str, Any]] = deque(maxlen=max_activity)
        self.approvals: dict[str, DashboardApproval] = {}
        self.wristband_online: bool = False
        self.gesture_mode_active: bool = False
        self.gesture_last_action: str = ""
        self.meeting_recording: bool = False
        self.meeting_title: str = ""
        self.active_plan: dict[str, Any] | None = None
        self.urgent_notifications: deque[dict[str, Any]] = deque(maxlen=10)
        self.telemetry_min_interval_s: float = max(0.05, float(telemetry_min_interval_s))
        self.telemetry: dict[str, dict[str, Any]] = {}
        self._pending_telemetry: dict[str, dict[str, Any]] = {}
        self._last_telemetry_emit_mono: float = 0.0
        self._telemetry_flush_task: asyncio.Task[None] | None = None
        self.telemetry_broadcast_count: int = 0
        self.on_approval_added: Any | None = None
        self.on_approval_removed: Any | None = None

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._clients.add(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        message = {"type": event_type, "payload": payload, "timestamp": utc_now_iso()}
        async with self._lock:
            clients = list(self._clients)
        stale: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_json(message)
            except Exception:  # noqa: BLE001
                stale.append(ws)
        if stale:
            async with self._lock:
                for ws in stale:
                    self._clients.discard(ws)

    async def set_state(self, new_state: JarvisLiveState, detail: str = "") -> None:
        self.state = new_state
        await self.broadcast("status", {"state": new_state, "detail": detail})

    async def set_gesture_mode(self, active: bool, detail: str = "", last_action: str | None = None) -> None:
        self.gesture_mode_active = bool(active)
        if last_action is not None:
            self.gesture_last_action = last_action
        await self.broadcast(
            "gesture_mode",
            {
                "active": self.gesture_mode_active,
                "detail": detail,
                "last_action": self.gesture_last_action,
            },
        )

    async def set_meeting_state(self, recording: bool, title: str = "") -> None:
        self.meeting_recording = bool(recording)
        self.meeting_title = title if recording else ""
        await self.broadcast(
            "meeting_state",
            {
                "recording": self.meeting_recording,
                "title": self.meeting_title,
            },
        )

    async def update_plan(self, plan: dict[str, Any] | None) -> None:
        """Store and broadcast live multi-step planner state over /ws/dashboard."""
        self.active_plan = dict(plan) if plan is not None else None
        await self.broadcast("plan_update", {"plan": self.active_plan})

    async def add_urgent_notification(self, notification: dict[str, Any]) -> dict[str, Any]:
        entry = {
            "id": notification.get("id"),
            "app_name": str(notification.get("app_name", "")),
            "title": str(notification.get("title", "")),
            "short_snippet": str(notification.get("short_snippet", "")),
            "spoken_alert": str(notification.get("spoken_alert", "")),
            "reason": str(notification.get("reason", "")),
            "timestamp": notification.get("timestamp"),
            "created_at": str(notification.get("created_at") or utc_now_iso()),
        }
        self.urgent_notifications.appendleft(entry)
        await self.broadcast(
            "urgent_notification",
            {"entry": entry, "items": list(self.urgent_notifications)},
        )
        return entry

    async def add_activity(
        self,
        *,
        user_text: str,
        assistant_text: str,
        device: str = "brain",
        tools: list[str] | None = None,
        language: str = "en",
        status: str = "completed",
    ) -> dict[str, Any]:
        entry = {
            "user_text": user_text,
            "assistant_text": assistant_text,
            "device": device,
            "tools": list(tools or []),
            "language": language,
            "status": status,
            "timestamp": utc_now_iso(),
        }
        self.activity.appendleft(entry)
        await self.broadcast("activity", {"entry": entry, "items": list(self.activity)})
        return entry

    async def add_approval(self, approval: DashboardApproval) -> dict[str, Any]:
        self.approvals[approval.approval_id] = approval
        data = approval.to_dict()
        await self.broadcast("approvals", {"items": self.list_approvals()})
        cb = self.on_approval_added
        if cb is not None:
            try:
                res = cb(approval)
                if asyncio.iscoroutine(res):
                    await res
            except Exception as exc:  # noqa: BLE001
                logger.warning("on_approval_added hook failed (%s): %s", type(exc).__name__, exc)
        return data

    async def remove_approval(self, approval_id: str) -> DashboardApproval | None:
        removed = self.approvals.pop(approval_id, None)
        await self.broadcast("approvals", {"items": self.list_approvals()})
        cb = self.on_approval_removed
        if cb is not None and removed is not None:
            try:
                res = cb(removed)
                if asyncio.iscoroutine(res):
                    await res
            except Exception as exc:  # noqa: BLE001
                logger.warning("on_approval_removed hook failed (%s): %s", type(exc).__name__, exc)
        return removed

    def list_approvals(self) -> list[dict[str, Any]]:
        now = time.time()
        expired = [aid for aid, item in self.approvals.items() if item.expires_at_epoch <= now]
        for aid in expired:
            self.approvals.pop(aid, None)
        return [item.to_dict() for item in self.approvals.values()]

    async def _emit_telemetry_batch(self, batch: dict[str, dict[str, Any]]) -> None:
        if not batch:
            return
        self._last_telemetry_emit_mono = time.monotonic()
        self.telemetry_broadcast_count += 1
        active_alerts = sum(1 for item in self.telemetry.values() if item.get("alert_active"))
        latest = list(batch.values())[-1]
        await self.broadcast(
            "telemetry",
            {
                "readings": list(batch.values()),
                "latest": latest,
                "active_alerts": active_alerts,
                "max_hz": round(1.0 / self.telemetry_min_interval_s, 1),
            },
        )

    async def _flush_pending_telemetry(self, delay_s: float) -> None:
        try:
            if delay_s > 0:
                await asyncio.sleep(delay_s)
            if not self._pending_telemetry:
                return
            batch = dict(self._pending_telemetry)
            self._pending_telemetry.clear()
            await self._emit_telemetry_batch(batch)
        except asyncio.CancelledError:
            pass

    async def publish_telemetry(self, reading: dict[str, Any], *, force: bool = False) -> bool:
        """Broadcast live sensor telemetry over /ws/dashboard throttled to <= 10 Hz.

        Returns True if emitted immediately, False if coalesced into the trailing flush window.
        """
        topic = str(reading.get("topic") or "unknown").strip()
        clean = dict(reading)
        clean["topic"] = topic
        self.telemetry[topic] = clean

        now = time.monotonic()
        elapsed = now - self._last_telemetry_emit_mono
        if force or self._last_telemetry_emit_mono == 0.0 or elapsed >= self.telemetry_min_interval_s:
            batch = dict(self._pending_telemetry)
            self._pending_telemetry.clear()
            batch[topic] = clean
            if self._telemetry_flush_task is not None and not self._telemetry_flush_task.done():
                self._telemetry_flush_task.cancel()
                self._telemetry_flush_task = None
            await self._emit_telemetry_batch(batch)
            return True

        self._pending_telemetry[topic] = clean
        if self._telemetry_flush_task is None or self._telemetry_flush_task.done():
            remaining = max(0.0, self.telemetry_min_interval_s - elapsed)
            self._telemetry_flush_task = asyncio.create_task(
                self._flush_pending_telemetry(remaining),
                name="jarvis-telemetry-flush",
            )
        return False

    async def stop(self) -> None:
        if self._telemetry_flush_task is not None and not self._telemetry_flush_task.done():
            self._telemetry_flush_task.cancel()
            try:
                await self._telemetry_flush_task
            except asyncio.CancelledError:
                pass
            self._telemetry_flush_task = None
        self._pending_telemetry.clear()

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "activity": list(self.activity),
            "approvals": self.list_approvals(),
            "wristband_online": self.wristband_online,
            "gesture_mode_active": self.gesture_mode_active,
            "gesture_last_action": self.gesture_last_action,
            "meeting_recording": self.meeting_recording,
            "meeting_title": self.meeting_title,
            "active_plan": self.active_plan,
            "urgent_notifications": list(self.urgent_notifications),
            "telemetry": list(self.telemetry.values()),
        }
