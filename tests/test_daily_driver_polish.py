"""Tests for proactive ntfy reminders, morning briefing config, and Cloud Brain health."""

from __future__ import annotations

import json
from typing import Any

import httpx
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.ntfy_bridge import NtfyBridge
from brain.server import create_app


class _CaptureTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body_raw = request.content.decode("utf-8", errors="replace")
        try:
            body_json = json.loads(body_raw) if body_raw else {}
        except json.JSONDecodeError:
            body_json = {}
        self.requests.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "json": body_json,
            }
        )
        return httpx.Response(200, json={"id": "ntfy-test-1"})


def test_ntfy_auto_enables_from_topic_and_sends_test_alert(tmp_path) -> None:
    transport = _CaptureTransport()
    bridge = NtfyBridge(
        enabled=True,
        server_url="https://ntfy.sh",
        topic="jarvis-unit-test-secret-topic-987654",
        master_auth_token_getter=lambda: "super-secret-master-token",
        transport=transport,
    )
    settings = Settings(
        GEMINI_API_KEY="test-key",
        JARVIS_AUTH_TOKEN="super-secret-master-token",
        DATABASE_URL="",
        JARVIS_DB_PATH=str(tmp_path / "jarvis_polish.db"),
        NTFY_TOPIC="jarvis-unit-test-secret-topic-987654",
    )
    app = create_app(settings=settings, ntfy_bridge=bridge)
    headers = {"Authorization": "Bearer super-secret-master-token"}

    with TestClient(app) as client:
        # /health check
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        # Briefing config toggle + time persistence
        cfg_post = client.post(
            "/api/dashboard/briefing/config",
            headers=headers,
            json={"enabled": True, "time": "07:00"},
        )
        assert cfg_post.status_code == 200
        assert cfg_post.json()["enabled"] is True
        assert cfg_post.json()["time"] == "07:00"
        assert cfg_post.json()["ntfy_ready"] is True

        cfg_get = client.get("/api/dashboard/briefing/config", headers=headers)
        assert cfg_get.status_code == 200
        assert cfg_get.json()["enabled"] is True
        assert cfg_get.json()["time"] == "07:00"

        # Test Notification endpoint publishes to POST https://ntfy.sh/ with zero token leak
        test_res = client.post("/api/dashboard/ntfy/test", headers=headers)
        assert test_res.status_code == 200
        assert test_res.json()["ok"] is True

    assert len(transport.requests) == 1
    req = transport.requests[0]
    assert req["method"] == "POST"
    assert req["url"] == "https://ntfy.sh/"
    assert req["json"]["topic"] == "jarvis-unit-test-secret-topic-987654"
    assert "super-secret-master-token" not in json.dumps(req)


def test_briefing_run_pushes_ntfy_notification(tmp_path) -> None:
    transport = _CaptureTransport()
    bridge = NtfyBridge(
        enabled=True,
        server_url="https://ntfy.sh",
        topic="jarvis-briefing-test-topic-123456",
        master_auth_token_getter=lambda: "token-abc",
        transport=transport,
    )
    settings = Settings(
        GEMINI_API_KEY="test-key",
        JARVIS_AUTH_TOKEN="token-abc",
        DATABASE_URL="",
        JARVIS_DB_PATH=str(tmp_path / "jarvis_briefing.db"),
    )
    app = create_app(settings=settings, ntfy_bridge=bridge)
    headers = {"Authorization": "Bearer token-abc"}

    with TestClient(app) as client:
        res = client.post("/api/dashboard/briefing/run", headers=headers)
        assert res.status_code == 200
        assert res.json()["ok"] is True
        assert res.json()["ntfy"]["ok"] is True

    assert len(transport.requests) == 1
    assert transport.requests[0]["json"]["title"] == "JARVIS Morning Briefing"
