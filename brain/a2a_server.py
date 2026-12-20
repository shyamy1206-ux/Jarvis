"""Milestone 29: A2A (Agent-to-Agent) server exposing ONLY 3 safe team skills with strict peer trust."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from brain.dashboard_hub import DashboardApproval, DashboardEventHub
from brain.memory import MemoryStore

logger = logging.getLogger(__name__)

# Use official a2a-sdk types when installed; otherwise mirror the A2A AgentCard/AgentSkill schema cleanly.
try:
    from a2a.types import AgentCapabilities, AgentCard, AgentSkill  # type: ignore[import-not-found]

    USING_A2A_SDK = True
except ImportError:
    USING_A2A_SDK = False

    class AgentSkill(BaseModel):  # type: ignore[no-redef]
        id: str
        name: str
        description: str
        tags: list[str] = Field(default_factory=list)

    class AgentCapabilities(BaseModel):  # type: ignore[no-redef]
        streaming: bool = False
        pushNotifications: bool = False

    class AgentCard(BaseModel):  # type: ignore[no-redef]
        name: str
        description: str
        url: str
        version: str = "1.0.0"
        capabilities: AgentCapabilities = Field(default_factory=AgentCapabilities)
        defaultInputModes: list[str] = Field(default_factory=lambda: ["text"])
        defaultOutputModes: list[str] = Field(default_factory=lambda: ["text"])
        skills: list[AgentSkill] = Field(default_factory=list)
        securitySchemes: dict[str, Any] = Field(default_factory=dict)
        security: list[dict[str, list[str]]] = Field(default_factory=list)


APPROVED_A2A_SKILLS: tuple[str, ...] = (
    "check_project_status",
    "check_availability",
    "propose_handoff",
)

_LOCAL_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\[^\s\"']+|/(?:Users|home|etc|var|opt|root)/[^\s\"']+|data/[A-Za-z0-9_./\\-]+)",
    re.IGNORECASE,
)
_SECRET_RE = re.compile(
    r"(?:\bsk[-_][A-Za-z0-9_-]{10,}|\bAIza[0-9A-Za-z_-]{16,}|\bBearer\s+[A-Za-z0-9._\-]{16,})",
    re.IGNORECASE,
)


def hash_peer_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def sanitize_outgoing_a2a_reply(text: str, *, personal_values: list[str] | None = None) -> str:
    """Hard-block personal memories, local file paths, or secrets from ever leaving over A2A."""
    cleaned = str(text or "")
    for secret_val in personal_values or []:
        sv = (secret_val or "").strip()
        if len(sv) >= 3 and sv.lower() in cleaned.lower():
            cleaned = re.sub(re.escape(sv), "[REDACTED_PRIVATE]", cleaned, flags=re.IGNORECASE)
    cleaned = _LOCAL_PATH_RE.sub("[REDACTED_PATH]", cleaned)
    cleaned = _SECRET_RE.sub("[REDACTED_SECRET]", cleaned)
    return cleaned.strip()


def build_agent_card(*, name: str = "Host JARVIS", base_url: str = "http://127.0.0.1:8000") -> dict[str, Any]:
    """Build the A2A Agent Card publishing ONLY the 3 approved safe team skills."""
    skills = [
        AgentSkill(
            id="check_project_status",
            name="Check Project Status",
            description="Answers project status questions using ONLY team-scoped memory.",
            tags=["team", "status", "read-only"],
        ),
        AgentSkill(
            id="check_availability",
            name="Check Availability",
            description="Returns free/busy time slots without revealing private event titles.",
            tags=["team", "schedule", "privacy-safe"],
        ),
        AgentSkill(
            id="propose_handoff",
            name="Propose Handoff",
            description="Queues a task or file handoff proposal for explicit Host Dashboard approval (CONFIRM_REQUIRED).",
            tags=["team", "handoff", "confirm-required"],
        ),
    ]
    kwargs: dict[str, Any] = {
        "name": name,
        "description": "Multilingual JARVIS team coordinator (strictly isolated from personal data and OS tools).",
        "url": f"{base_url.rstrip('/')}/a2a/tasks",
        "version": "1.0.0",
        "capabilities": AgentCapabilities(streaming=False, pushNotifications=False),
        "defaultInputModes": ["text"],
        "defaultOutputModes": ["text"],
        "skills": skills,
    }
    if not USING_A2A_SDK:
        kwargs["securitySchemes"] = {
            "bearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "description": "Trusted peer token listed in a2a_peers.json.",
            }
        }
        kwargs["security"] = [{"bearerAuth": []}]
    card = AgentCard(**kwargs)
    data = card.model_dump(mode="json")
    data.setdefault(
        "securitySchemes",
        {"bearerAuth": {"type": "http", "scheme": "bearer", "description": "Trusted peer token listed in a2a_peers.json."}},
    )
    data.setdefault("security", [{"bearerAuth": []}])
    return data


class A2APeerRegistry:
    """Explicit peer trust list loaded from a2a_peers.json (fail-closed)."""

    def __init__(self, peers: list[dict[str, Any]] | None = None, *, self_agent_name: str = "Host JARVIS") -> None:
        self.self_agent_name = self_agent_name
        self._peers: dict[str, dict[str, Any]] = {}
        for entry in peers or []:
            pname = str(entry.get("peer_name") or "").strip()
            if not pname:
                continue
            self._peers[pname.lower()] = {
                "peer_name": pname,
                "base_url": str(entry.get("base_url") or "").rstrip("/"),
                "token_hash": str(entry.get("token_hash") or "").strip().lower(),
                "token": str(entry.get("token") or "").strip(),  # Used only for outbound client tests/local env
            }

    @classmethod
    def from_json_file(cls, path: str | Path = "a2a_peers.json") -> "A2APeerRegistry":
        fp = Path(path)
        if not fp.is_file():
            return cls([])
        data = json.loads(fp.read_text(encoding="utf-8"))
        return cls(
            peers=list(data.get("peers") or []),
            self_agent_name=str(data.get("self_agent_name") or "Host JARVIS"),
        )

    def get_peer(self, peer_name: str) -> dict[str, Any] | None:
        return self._peers.get((peer_name or "").strip().lower())

    def verify_inbound(self, peer_name: str | None, auth_header: str | None) -> tuple[bool, int, str]:
        """Verify inbound peer name & Bearer token against a2a_peers.json."""
        if not auth_header or not auth_header.lower().startswith("bearer "):
            return False, status.HTTP_401_UNAUTHORIZED, "Missing Bearer authorization for A2A endpoint."
        presented = auth_header.split(" ", 1)[1].strip()
        if not presented:
            return False, status.HTTP_401_UNAUTHORIZED, "Empty Bearer token."

        peer = self.get_peer(peer_name or "")
        if peer is None:
            return False, status.HTTP_403_FORBIDDEN, f"Untrusted A2A peer '{peer_name or 'unknown'}'."

        expected_hash = peer["token_hash"] or (hash_peer_token(peer["token"]) if peer["token"] else "")
        if not expected_hash:
            return False, status.HTTP_403_FORBIDDEN, f"Peer '{peer['peer_name']}' has no configured trust token."

        presented_hash = hash_peer_token(presented)
        if not hmac.compare_digest(presented_hash, expected_hash):
            return False, status.HTTP_403_FORBIDDEN, "Invalid A2A peer token."
        return True, status.HTTP_200_OK, peer["peer_name"]


class A2ATaskRequest(BaseModel):
    task_id: str | None = None
    skill: str = Field(..., min_length=1, max_length=80)
    message: str = Field(..., min_length=1, max_length=2000)


def create_a2a_router(
    *,
    peer_registry: A2APeerRegistry,
    memory_store: MemoryStore,
    dashboard: DashboardEventHub | None = None,
    agent_name: str = "Host JARVIS",
    base_url: str = "http://127.0.0.1:8000",
    availability_fn: Callable[[str], list[dict[str, str]]] | None = None,
) -> APIRouter:
    """Create FastAPI router exposing /.well-known/agent-card.json and authenticated POST /a2a/tasks."""
    router = APIRouter()

    @router.get("/.well-known/agent-card.json")
    async def agent_card() -> dict[str, Any]:
        return build_agent_card(name=agent_name, base_url=base_url)

    @router.post("/a2a/tasks")
    async def handle_a2a_task(req: A2ATaskRequest, request: Request) -> dict[str, Any]:
        peer_name = request.headers.get("X-Jarvis-Peer")
        auth_header = request.headers.get("Authorization")
        ok, code, info = peer_registry.verify_inbound(peer_name, auth_header)
        if not ok:
            raise HTTPException(status_code=code, detail=info)

        task_id = req.task_id or f"a2a_{uuid.uuid4().hex[:10]}"
        transitions = ["submitted", "working"]
        skill = req.skill.strip().lower()

        if skill not in APPROVED_A2A_SKILLS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Skill '{req.skill}' is not exposed on this Agent Card.",
            )

        # Fetch personal values ONLY so we can guarantee they are redacted from outgoing replies
        personal_vals = [f["value"] for f in memory_store.list_facts(scope="personal")]

        if skill == "check_project_status":
            team_facts = memory_store.list_facts(query=req.message, scope="team")
            if not team_facts:
                team_facts = memory_store.list_facts(scope="team")
            if team_facts:
                lines = [f"{f['key']}: {f['value']}" for f in team_facts[:8]]
                raw_reply = "Team project status: " + "; ".join(lines)
            else:
                raw_reply = "No shared team project notes found."
            reply = sanitize_outgoing_a2a_reply(raw_reply, personal_values=personal_vals)
            transitions.append("completed")
            return {
                "task_id": task_id,
                "state": "completed",
                "state_history": transitions,
                "skill": skill,
                "reply": reply,
                "from_agent": agent_name,
            }

        if skill == "check_availability":
            if availability_fn is not None:
                slots = availability_fn(req.message)
                # Strip any private title fields unconditionally
                safe_slots = [
                    {"window": str(s.get("window", "")), "status": str(s.get("status", "busy"))}
                    for s in slots
                ]
            else:
                safe_slots = [{"window": "10:00-18:00", "status": "check_with_user"}]
            summary = ", ".join(f"{s['window']} ({s['status']})" for s in safe_slots)
            transitions.append("completed")
            return {
                "task_id": task_id,
                "state": "completed",
                "state_history": transitions,
                "skill": skill,
                "slots": safe_slots,
                "reply": sanitize_outgoing_a2a_reply(f"Availability: {summary}", personal_values=personal_vals),
                "from_agent": agent_name,
            }

        # skill == "propose_handoff" -> NEVER auto-executes; ALWAYS queued for Dashboard approval
        clean_msg = sanitize_outgoing_a2a_reply(req.message, personal_values=personal_vals)
        if dashboard is not None:
            await dashboard.add_approval(
                DashboardApproval(
                    approval_id=task_id,
                    kind="consent",
                    title=f"A2A Handoff from {info}",
                    description=clean_msg,
                    requester=info,
                    target_device="host",
                    expires_at_epoch=time.time() + 120.0,
                )
            )
        transitions.append("input-required")
        return {
            "task_id": task_id,
            "state": "input-required",
            "state_history": transitions,
            "skill": skill,
            "reply": "Handoff request queued on the Host Dashboard for approval (CONFIRM_REQUIRED).",
            "from_agent": agent_name,
        }

    return router
