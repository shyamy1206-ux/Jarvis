"""Milestone 29: A2A Client Tool ('ask_teammate_agent') with AgentCard verification and privacy scrubbing."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from brain.a2a_server import A2APeerRegistry, sanitize_outgoing_a2a_reply

logger = logging.getLogger(__name__)


class A2AClient:
    """Communicates ONLY with explicitly trusted peer JARVIS instances listed in a2a_peers.json."""

    def __init__(
        self,
        peer_registry: A2APeerRegistry,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.registry = peer_registry
        self._http_client = http_client

    async def ask_teammate_agent(
        self,
        peer_name: str,
        question: str,
        *,
        skill: str = "check_project_status",
        bearer_token: str | None = None,
    ) -> dict[str, Any]:
        """SAFE tool: fetch peer's AgentCard, verify skill, submit task, and track task state."""
        peer = self.registry.get_peer(peer_name)
        if peer is None:
            return {
                "ok": False,
                "error": f"Peer '{peer_name}' is not in the trusted a2a_peers.json list.",
            }

        token = (bearer_token or peer.get("token") or "").strip()
        if not token:
            return {
                "ok": False,
                "error": f"No auth token configured for trusted peer '{peer['peer_name']}'.",
            }

        base_url = peer["base_url"]
        owns = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=15.0)
        try:
            # 1. Fetch peer's Agent Card
            card_resp = await client.get(f"{base_url}/.well-known/agent-card.json")
            card_resp.raise_for_status()
            card = card_resp.json()
            published_ids = {str(s.get("id") or "") for s in (card.get("skills") or [])}
            if skill not in published_ids:
                return {
                    "ok": False,
                    "error": f"Peer '{peer['peer_name']}' does not publish skill '{skill}'.",
                }

            # 2. Submit A2A task with Bearer auth and peer identity header
            task_url = str(card.get("url") or f"{base_url}/a2a/tasks")
            task_resp = await client.post(
                task_url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Jarvis-Peer": self.registry.self_agent_name,
                },
                json={"skill": skill, "message": question},
            )
            if task_resp.status_code in {401, 403}:
                return {
                    "ok": False,
                    "status_code": task_resp.status_code,
                    "error": f"Peer rejected A2A request ({task_resp.status_code}).",
                }
            task_resp.raise_for_status()
            data = task_resp.json()
            return {
                "ok": True,
                "peer": peer["peer_name"],
                "task_id": data.get("task_id"),
                "state": data.get("state"),
                "state_history": data.get("state_history", []),
                "reply": sanitize_outgoing_a2a_reply(str(data.get("reply") or "")),
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        finally:
            if owns:
                await client.aclose()
