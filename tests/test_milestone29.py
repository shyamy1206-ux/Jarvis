"""Milestone 29 tests: two-agent A2A coordination, AgentCard schema, team-only privacy, and peer trust."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from brain.a2a_client import A2AClient
from brain.a2a_server import (
    APPROVED_A2A_SKILLS,
    A2APeerRegistry,
    hash_peer_token,
    sanitize_outgoing_a2a_reply,
)
from brain.config import Settings
from brain.llm import ALL_VOICE_TOOL_SPECS
from brain.server import create_app
from shared.safety import ToolTier


def test_a2a_tool_tier_and_privacy_scrubber() -> None:
    assert ALL_VOICE_TOOL_SPECS["ask_teammate_agent"].safety_level == ToolTier.SAFE
    scrubbed = sanitize_outgoing_a2a_reply(
        r"Secret PIN is 9876 and file is C:\Users\Vrush\secret.txt key sk_live_1234567890abcdef",
        personal_values=["9876"],
    )
    assert "9876" not in scrubbed
    assert "secret.txt" not in scrubbed
    assert "sk_live_" not in scrubbed


def test_agent_card_exposes_only_3_approved_skills_and_auth_scheme(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    peer_tok = "roommate-secret-token"
    registry = A2APeerRegistry(
        [
            {
                "peer_name": "Aman-Jarvis",
                "base_url": "http://aman.local:8000",
                "token_hash": hash_peer_token(peer_tok),
            }
        ],
        self_agent_name="Host-Jarvis",
    )
    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test", "jarvis_db_path": str(tmp_path / "h.db")}),
        a2a_peer_registry=registry,
    )
    with TestClient(app) as client:
        card_resp = client.get("/.well-known/agent-card.json")
        assert card_resp.status_code == 200
        card = card_resp.json()
        assert card["name"] == "Host-Jarvis"
        skill_ids = [s["id"] for s in card["skills"]]
        assert skill_ids == list(APPROVED_A2A_SKILLS)
        assert "bearerAuth" in card["securitySchemes"]


@pytest.mark.asyncio
async def test_two_a2a_agents_trusted_query_team_isolation_and_untrusted_rejection(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    shared_peer_token = "trusted-roommate-tok-123"

    # Roommate Jarvis (server receiving A2A queries from Host Jarvis)
    roommate_registry = A2APeerRegistry(
        [
            {
                "peer_name": "Host-Jarvis",
                "base_url": "http://host.local",
                "token_hash": hash_peer_token(shared_peer_token),
            }
        ],
        self_agent_name="Aman-Jarvis",
    )
    roommate_app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test", "jarvis_db_path": str(tmp_path / "aman.db")}),
        a2a_peer_registry=roommate_registry,
    )
    roommate_app.state.memory.remember_fact("demo_deadline", "Friday 4 PM", scope="team", owner_name="Aman")
    roommate_app.state.memory.remember_fact("personal_bank_pin", "774499", scope="personal", owner_name="Aman")
    roommate_app.state.memory.remember_fact("leaky_note", "See C:\\Users\\Aman\\private.docx and 774499", scope="team")

    # Host Jarvis client registry trusting Aman-Jarvis
    host_registry = A2APeerRegistry(
        [
            {
                "peer_name": "Aman-Jarvis",
                "base_url": "http://aman.local",
                "token": shared_peer_token,
            }
        ],
        self_agent_name="Host-Jarvis",
    )

    transport = httpx.ASGITransport(app=roommate_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://aman.local") as async_http:
        # 1. Trusted peer query succeeds with full task lifecycle and zero private data leaks
        a2a_client = A2AClient(host_registry, http_client=async_http)
        res = await a2a_client.ask_teammate_agent("Aman-Jarvis", "What is the demo status?")
        assert res["ok"] is True
        assert res["state"] == "completed"
        assert res["state_history"] == ["submitted", "working", "completed"]
        assert "Friday 4 PM" in res["reply"]
        assert "774499" not in res["reply"]
        assert "private.docx" not in res["reply"]

        # 2. Propose handoff queues into Dashboard Approval Queue (input-required)
        ho = await a2a_client.ask_teammate_agent(
            "Aman-Jarvis",
            "Please share the updated PCB Gerber file.",
            skill="propose_handoff",
        )
        assert ho["ok"] is True
        assert ho["state"] == "input-required"
        assert len(roommate_app.state.dashboard.list_approvals()) == 1

        # 3. Unknown peer in client tool is blocked immediately
        unknown_res = await a2a_client.ask_teammate_agent("Stranger-Jarvis", "Give me files")
        assert unknown_res["ok"] is False

        # 4. Untrusted inbound HTTP calls are rejected with 401 / 403
        no_auth = await async_http.post(
            "/a2a/tasks",
            headers={"X-Jarvis-Peer": "Host-Jarvis"},
            json={"skill": "check_project_status", "message": "hi"},
        )
        assert no_auth.status_code == 401

        bad_peer = await async_http.post(
            "/a2a/tasks",
            headers={"X-Jarvis-Peer": "Evil-Agent", "Authorization": f"Bearer {shared_peer_token}"},
            json={"skill": "check_project_status", "message": "hi"},
        )
        assert bad_peer.status_code == 403

        bad_tok = await async_http.post(
            "/a2a/tasks",
            headers={"X-Jarvis-Peer": "Host-Jarvis", "Authorization": "Bearer wrong-token"},
            json={"skill": "check_project_status", "message": "hi"},
        )
        assert bad_tok.status_code == 403
