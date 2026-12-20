"""Milestone 8 (updated): Auto-discovered, one-click tap-to-approve pairing, RBAC, pause, and consent."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from shared.protocol import utc_now_iso

# Safe collaboration actions permitted for teammates and cross-user execution
TEAMMATE_ALLOWED_ACTIONS: frozenset[str] = frozenset(
    {
        "list_project_files",
        "send_project_file",
        "open_project_url",
        "send_team_notification",
    }
)

# Actions strictly forbidden across DIFFERENT users' devices (even if requested by host or LLM)
CROSS_USER_FORBIDDEN_ACTIONS: frozenset[str] = frozenset(
    {
        "run_powershell",
        "pc_run_powershell",
        "delete_file",
        "pc_delete_file",
        "gui_click",
        "gui_type_text",
        "pc_type_text",
        "gui_screenshot",
        "pc_take_screenshot",
        "explain_my_screen",
        "lock_or_shutdown",
        "pc_shutdown_or_restart",
        "pc_send_email",
        "android_send_sms",
        "android_send_whatsapp",
        "android_place_call",
        "android_upi_payment",
        "android_tap_text",
    }
)


def hash_device_token(token: str, salt: str | None = None) -> str:
    """Hash a silently issued per-device token with a random salt using SHA-256."""
    token_salt = salt or secrets.token_hex(16)
    digest = hashlib.sha256(f"{token_salt}:{token}".encode("utf-8")).hexdigest()
    return f"{token_salt}${digest}"


def verify_hashed_token(stored_hash: str, candidate_token: str) -> bool:
    """Constant-time verification against a stored salt$digest hash."""
    if not stored_hash or "$" not in stored_hash or not candidate_token:
        return False
    salt, _expected_hex = stored_hash.split("$", 1)
    recomputed = hash_device_token(candidate_token, salt=salt)
    return hmac.compare_digest(stored_hash.encode("utf-8"), recomputed.encode("utf-8"))


@dataclass
class TeamDevice:
    """Metadata for an approved device (never exposes token_hash in API responses)."""

    device_name: str
    owner_name: str
    role: str
    is_paused: bool
    allowed_actions: list[str]
    created_at: str

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "device_name": self.device_name,
            "owner_name": self.owner_name,
            "role": self.role,
            "is_paused": self.is_paused,
            "allowed_actions": self.allowed_actions,
            "created_at": self.created_at,
        }


@dataclass
class JoinRequest:
    """Pending one-click join request waiting for Host Allow/Deny tap."""

    request_id: str
    device_name: str
    owner_name: str
    prompt_text: str
    timeout_seconds: float
    created_at: str

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "device_name": self.device_name,
            "owner_name": self.owner_name,
            "prompt_text": self.prompt_text,
            "timeout_seconds": self.timeout_seconds,
            "created_at": self.created_at,
        }


@dataclass
class ConsentPrompt:
    """Pending cross-user action awaiting Allow/Deny from the target device."""

    consent_id: str
    requester_name: str
    requester_device: str
    target_device: str
    target_owner: str
    action: str
    description: str
    arguments: dict[str, Any]
    timeout_seconds: float
    created_at: str


class TeamManager:
    """SQLite-backed one-click tap-to-approve pairing, RBAC, pause state, and consent coordinator."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:" and self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._pending_joins: dict[str, tuple[JoinRequest, asyncio.Future[bool]]] = {}
        self._pending_consents: dict[str, tuple[ConsentPrompt, asyncio.Future[bool]]] = {}
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS team_devices (
                    device_name TEXT PRIMARY KEY,
                    owner_name TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('host', 'teammate')),
                    token_hash TEXT NOT NULL,
                    is_paused INTEGER NOT NULL DEFAULT 0,
                    allowed_actions_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- Host & Teammate Device Identities ---

    def register_device_direct(
        self,
        *,
        device_name: str,
        owner_name: str,
        role: str = "host",
        allowed_actions: list[str] | None = None,
    ) -> str:
        """Silently create or rotate a device identity token (returns plaintext token once)."""
        if role not in {"host", "teammate"}:
            raise ValueError("role must be 'host' or 'teammate'.")
        actions = (
            list(allowed_actions)
            if allowed_actions is not None
            else (["*"] if role == "host" else sorted(TEAMMATE_ALLOWED_ACTIONS))
        )
        if role == "teammate":
            actions = [a for a in actions if a in TEAMMATE_ALLOWED_ACTIONS]

        token = secrets.token_urlsafe(32)
        token_hash = hash_device_token(token)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO team_devices (
                    device_name, owner_name, role, token_hash, is_paused, allowed_actions_json, created_at
                ) VALUES (?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(device_name) DO UPDATE SET
                    owner_name = excluded.owner_name,
                    role = excluded.role,
                    token_hash = excluded.token_hash,
                    allowed_actions_json = excluded.allowed_actions_json
                """,
                (
                    device_name.strip(),
                    owner_name.strip(),
                    role,
                    token_hash,
                    json.dumps(actions),
                    utc_now_iso(),
                ),
            )
        return token

    # --- One-Click Tap-to-Approve Pairing (No Codes / No Keys Typed) ---

    def list_pending_join_requests(self) -> list[dict[str, Any]]:
        """Return currently pending teammate join requests awaiting Host approval."""
        return [req.to_public_dict() for req, _fut in self._pending_joins.values()]

    def resolve_join_request(self, request_id: str, approved: bool) -> bool:
        """Host clicks Allow (True) or Deny (False) on a pending join request."""
        entry = self._pending_joins.pop(request_id, None)
        if entry is None:
            return False
        _req, future = entry
        if not future.done():
            future.set_result(bool(approved))
        return True

    async def request_join(
        self,
        *,
        device_name: str,
        owner_name: str,
        timeout_seconds: float = 30.0,
        notify_callback: Any | None = None,
    ) -> dict[str, Any]:
        """Submit a zero-code join request; auto-denies if ignored for timeout_seconds (30s).

        If Host clicks Allow, silently generates and persists a hashed device identity
        so the roommate never types a password or re-approves next time.
        """
        cleaned_device = (device_name or "").strip()
        cleaned_owner = (owner_name or "").strip()
        if not cleaned_device or not cleaned_owner:
            raise ValueError("device_name and owner_name are required.")

        request_id = uuid4().hex[:12]
        prompt_text = f"{cleaned_owner}'s {cleaned_device} wants to join. Allow / Deny?"
        join_req = JoinRequest(
            request_id=request_id,
            device_name=cleaned_device,
            owner_name=cleaned_owner,
            prompt_text=prompt_text,
            timeout_seconds=timeout_seconds,
            created_at=utc_now_iso(),
        )
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        self._pending_joins[request_id] = (join_req, future)

        if notify_callback is not None:
            await notify_callback(join_req)

        try:
            approved = await asyncio.wait_for(future, timeout=timeout_seconds)
        except asyncio.TimeoutError:
            self._pending_joins.pop(request_id, None)
            return {
                "approved": False,
                "status": "timeout_denied",
                "request_id": request_id,
                "error": f"Join request for {cleaned_owner}'s {cleaned_device} timed out and was blocked.",
            }

        if not approved:
            return {
                "approved": False,
                "status": "denied",
                "request_id": request_id,
                "error": f"Host denied {cleaned_owner}'s {cleaned_device}.",
            }

        token = self.register_device_direct(
            device_name=cleaned_device,
            owner_name=cleaned_owner,
            role="teammate",
            allowed_actions=sorted(TEAMMATE_ALLOWED_ACTIONS),
        )
        device = self.get_device(cleaned_device)
        assert device is not None
        return {
            "approved": True,
            "status": "approved",
            "request_id": request_id,
            "device": device.to_public_dict(),
            "token": token,
        }

    def authenticate_token(self, candidate_token: str) -> TeamDevice | None:
        """Verify a silently issued per-device token against hashed SQLite entries."""
        if not candidate_token:
            return None
        with self._lock:
            rows = self._conn.execute("SELECT * FROM team_devices").fetchall()
        for row in rows:
            if verify_hashed_token(row["token_hash"], candidate_token):
                return self._row_to_device(row)
        return None

    def _row_to_device(self, row: sqlite3.Row) -> TeamDevice:
        return TeamDevice(
            device_name=row["device_name"],
            owner_name=row["owner_name"],
            role=row["role"],
            is_paused=bool(row["is_paused"]),
            allowed_actions=json.loads(row["allowed_actions_json"]),
            created_at=row["created_at"],
        )

    def get_device(self, device_name: str) -> TeamDevice | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM team_devices WHERE device_name = ?",
                (device_name.strip(),),
            ).fetchone()
        return self._row_to_device(row) if row else None

    def list_devices(self) -> list[TeamDevice]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM team_devices ORDER BY created_at ASC").fetchall()
        return [self._row_to_device(r) for r in rows]

    def set_paused(self, device_name: str, paused: bool) -> TeamDevice:
        """Pause or resume incoming team actions on a device."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE team_devices SET is_paused = ? WHERE device_name = ?",
                (1 if paused else 0, device_name.strip()),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Unknown device '{device_name}'.")
        device = self.get_device(device_name)
        assert device is not None
        return device

    # --- RBAC & Cross-User Consent Enforcement ---

    def check_action_permission(
        self,
        *,
        requester: TeamDevice,
        target: TeamDevice,
        action: str,
    ) -> tuple[bool, str | None, bool]:
        """Return (allowed, error_message, needs_consent)."""
        is_cross_user = requester.owner_name.lower() != target.owner_name.lower()

        if is_cross_user:
            if action in CROSS_USER_FORBIDDEN_ACTIONS:
                return (
                    False,
                    f"Action '{action}' is strictly forbidden across different users' devices.",
                    False,
                )
            if action not in TEAMMATE_ALLOWED_ACTIONS:
                return (
                    False,
                    f"Cross-user action '{action}' is not in the safe collaboration allow-list.",
                    False,
                )
            if target.is_paused:
                return (
                    False,
                    f"{target.owner_name}'s device is currently paused.",
                    False,
                )
            return True, None, True

        if requester.role == "host":
            return True, None, False
        if action in requester.allowed_actions and action in TEAMMATE_ALLOWED_ACTIONS:
            return True, None, False
        return (
            False,
            f"Teammate role cannot execute '{action}'. Allowed: {', '.join(sorted(TEAMMATE_ALLOWED_ACTIONS))}.",
            False,
        )

    def create_consent_request(
        self,
        *,
        requester: TeamDevice,
        target: TeamDevice,
        action: str,
        description: str,
        arguments: dict[str, Any],
        timeout_seconds: float = 30.0,
    ) -> tuple[ConsentPrompt, asyncio.Future[bool]]:
        consent_id = uuid4().hex[:12]
        prompt = ConsentPrompt(
            consent_id=consent_id,
            requester_name=requester.owner_name,
            requester_device=requester.device_name,
            target_device=target.device_name,
            target_owner=target.owner_name,
            action=action,
            description=description,
            arguments=arguments,
            timeout_seconds=timeout_seconds,
            created_at=utc_now_iso(),
        )
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        self._pending_consents[consent_id] = (prompt, future)
        return prompt, future

    def resolve_consent(self, consent_id: str, approved: bool) -> bool:
        entry = self._pending_consents.pop(consent_id, None)
        if entry is None:
            return False
        _prompt, future = entry
        if not future.done():
            future.set_result(bool(approved))
        return True

    async def execute_cross_user_with_consent(
        self,
        *,
        requester: TeamDevice,
        target: TeamDevice,
        action: str,
        description: str,
        arguments: dict[str, Any],
        timeout_seconds: float = 30.0,
        notify_callback: Any | None = None,
    ) -> dict[str, Any]:
        """Enforce RBAC, pause status, and on-device Allow/Deny consent with 30s auto-deny."""
        allowed, err, needs_consent = self.check_action_permission(
            requester=requester,
            target=target,
            action=action,
        )
        if not allowed:
            return {"allowed": False, "status": "blocked", "error": err}

        if not needs_consent:
            return {"allowed": True, "status": "auto_allowed", "error": None}

        prompt, future = self.create_consent_request(
            requester=requester,
            target=target,
            action=action,
            description=description,
            arguments=arguments,
            timeout_seconds=timeout_seconds,
        )
        if notify_callback is not None:
            await notify_callback(prompt)

        try:
            approved = await asyncio.wait_for(future, timeout=timeout_seconds)
        except asyncio.TimeoutError:
            self._pending_consents.pop(prompt.consent_id, None)
            return {
                "allowed": False,
                "status": "timeout_denied",
                "consent_id": prompt.consent_id,
                "error": f"Request to {target.owner_name}'s device timed out after {int(timeout_seconds)}s and was denied.",
            }

        if not approved:
            return {
                "allowed": False,
                "status": "denied",
                "consent_id": prompt.consent_id,
                "error": f"{target.owner_name} denied the request.",
            }
        return {
            "allowed": True,
            "status": "approved",
            "consent_id": prompt.consent_id,
            "error": None,
        }
