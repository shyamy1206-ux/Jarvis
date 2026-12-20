"""Tests for the private ntfy Push Notification & 1-Tap Approval Bridge."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from brain.app_settings import AppSettingsStore
from brain.config import Settings
from brain.dashboard_hub import DashboardApproval
from brain.ntfy_bridge import (
    MAX_NTFY_ACTIONS,
    NtfyBridge,
    generate_ntfy_topic,
    is_weak_ntfy_topic,
    make_approval_sequence_id,
)
from brain.safety import OneTimeApprovalTokenStore
from brain.server import create_app


class _MemoryKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.store.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.store[(service_name, username)] = password

    def delete_password(self, service_name: str, username: str) -> None:
        self.store.pop((service_name, username), None)


def test_generate_strong_topic_and_weak_detection() -> None:
    topic = generate_ntfy_topic()
    assert topic.startswith("jarvis-")
    assert len(topic) == len("jarvis-") + 24
    weak, warning = is_weak_ntfy_topic(topic)
    assert weak is False
    assert warning == ""

    assert is_weak_ntfy_topic("jarvis")[0] is True
    assert is_weak_ntfy_topic("short")[0] is True
    assert is_weak_ntfy_topic("")[0] is True


@pytest.mark.asyncio
async def test_json_publish_posts_to_root_and_caps_actions_at_3() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"id": "msg-1"})

    topic = generate_ntfy_topic()
    bridge = NtfyBridge(
        enabled=True,
        server_url="https://ntfy.example.com",
        topic=topic,
        token="tk_private_token",
        transport=httpx.MockTransport(handler),
    )

    actions = [
        {"action": "view", "label": f"Btn {i}", "url": f"https://example.com/{i}"}
        for i in range(5)
    ]
    res = await bridge.publish(
        title="Build Finished",
        message="**All green**",
        priority=4,
        tags=["white_check_mark"],
        sequence_id="seq-123",
        actions=actions,
    )
    assert res["ok"] is True
    assert len(captured) == 1
    req = captured[0]
    # MUST post JSON strictly to root `/`, NEVER to `/{topic}`.
    assert req.method == "POST"
    assert str(req.url) == "https://ntfy.example.com/"
    assert req.headers["content-type"].startswith("application/json")
    assert req.headers["authorization"] == "Bearer tk_private_token"

    body = json.loads(req.content.decode("utf-8"))
    assert body["topic"] == topic
    assert body["title"] == "Build Finished"
    assert body["markdown"] is True
    assert body["priority"] == 4
    assert body["tags"] == ["white_check_mark"]
    assert body["sequence_id"] == "seq-123"
    assert len(body["actions"]) == MAX_NTFY_ACTIONS


@pytest.mark.asyncio
async def test_master_auth_token_never_leaks_in_payload_or_headers() -> None:
    master_token = "SUPER_SECRET_MASTER_JARVIS_TOKEN_987654"
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"id": "ok"})

    bridge = NtfyBridge(
        enabled=True,
        server_url="https://ntfy.sh",
        topic=generate_ntfy_topic(),
        callback_base_url="https://laptop.tailnet.ts.net",
        master_auth_token_getter=lambda: master_token,
        transport=httpx.MockTransport(handler),
    )

    # Normal approval alert must succeed and NEVER contain master_token.
    res = await bridge.send_approval_request(
        approval_id="apr-42",
        title="Confirm: delete temp",
        preview_text="About to delete temp.log",
        allow_token="one_time_allow_tok",
        deny_token="one_time_deny_tok",
    )
    assert res["ok"] is True
    assert len(captured) == 1
    raw_body = captured[0].content.decode("utf-8")
    raw_headers = json.dumps(dict(captured[0].headers))
    assert master_token not in raw_body
    assert master_token not in raw_headers

    # Guard must actively refuse if master_token ever slips into payload.
    with pytest.raises(ValueError, match="JARVIS_AUTH_TOKEN"):
        await bridge.publish(title="Oops", message=f"Leak {master_token}")


@pytest.mark.asyncio
async def test_file_attachment_upload_and_size_limit(tmp_path: Path) -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"id": "file-1"})

    topic = generate_ntfy_topic()
    bridge = NtfyBridge(
        enabled=True,
        server_url="https://ntfy.sh",
        topic=topic,
        max_attachment_bytes=32,
        transport=httpx.MockTransport(handler),
    )

    small_file = tmp_path / "report.txt"
    small_file.write_bytes(b"hello jarvis")
    res = await bridge.send_file(small_file, title="Report")
    assert res["ok"] is True
    assert captured[0].method == "PUT"
    assert str(captured[0].url) == f"https://ntfy.sh/{topic}"
    assert captured[0].headers["filename"] == "report.txt"
    assert captured[0].content == b"hello jarvis"

    big_file = tmp_path / "big.bin"
    big_file.write_bytes(b"x" * 100)
    res_big = await bridge.send_file(big_file)
    assert res_big["ok"] is False
    assert "exceeds" in res_big["error"]


@pytest.mark.asyncio
async def test_offline_failure_is_graceful() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network unreachable", request=request)

    bridge = NtfyBridge(
        enabled=True,
        topic=generate_ntfy_topic(),
        transport=httpx.MockTransport(handler),
    )
    res = await bridge.publish(title="Ping", message="Offline test")
    assert res["ok"] is False
    assert res["offline"] is True


def test_one_time_approval_token_single_use_scope_and_expiry() -> None:
    now = [1000.0]
    store = OneTimeApprovalTokenStore(default_ttl_seconds=300.0, clock=lambda: now[0])

    pair = store.issue_pair("apr-1")
    # Wrong decision must fail.
    ok, reason = store.consume(pair["allow"], approval_id="apr-1", decision="deny")
    assert ok is False and reason == "scope_mismatch"

    # Wrong approval_id must fail.
    ok, reason = store.consume(pair["allow"], approval_id="apr-other", decision="allow")
    assert ok is False and reason == "scope_mismatch"

    # Correct call succeeds once.
    ok, reason = store.consume(pair["allow"], approval_id="apr-1", decision="allow")
    assert ok is True and reason == "ok"

    # Replay of allow AND opposite deny token are both immediately invalidated.
    ok, reason = store.consume(pair["allow"], approval_id="apr-1", decision="allow")
    assert ok is False and reason == "invalid_token"
    ok, reason = store.consume(pair["deny"], approval_id="apr-1", decision="deny")
    assert ok is False and reason == "invalid_token"

    # Expired token is rejected.
    pair2 = store.issue_pair("apr-2")
    now[0] += 301.0
    ok, reason = store.consume(pair2["deny"], approval_id="apr-2", decision="deny")
    assert ok is False and reason == "expired_token"


def test_server_ntfy_approval_flow_and_clear_on_dashboard_resolve(tmp_path: Path) -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"id": "ok"})

    topic = generate_ntfy_topic()
    master_token = "MASTER_JARVIS_SECRET_TOKEN_XYZ"
    cfg = Settings(
        JARVIS_AUTH_TOKEN=master_token,
        JARVIS_DB_PATH=str(tmp_path / "test.db"),
        JARVIS_SHARED_DIR=str(tmp_path / "shared"),
    )
    settings_store = AppSettingsStore(settings_path=tmp_path / "settings.json")
    bridge = NtfyBridge(
        enabled=True,
        server_url="https://ntfy.example.com",
        topic=topic,
        callback_base_url="https://laptop.tailnet.ts.net",
        master_auth_token_getter=lambda: master_token,
        transport=httpx.MockTransport(handler),
    )
    app = create_app(settings=cfg, app_settings_store=settings_store, ntfy_bridge=bridge)

    with TestClient(app) as client:
        # 1) Queue an approval -> triggers ntfy POST to root `/` with 3 actions & no master token.
        import asyncio

        asyncio.run(
            app.state.dashboard.add_approval(
                DashboardApproval(
                    approval_id="apr-100",
                    kind="confirmation",
                    title="Confirm: restart service",
                    description="Restart local service",
                    requester="Dashboard",
                    target_device="pc",
                    expires_at_epoch=time.time() + 120.0,
                )
            )
        )
        assert len(captured) == 1
        post_req = captured[0]
        assert post_req.method == "POST"
        assert str(post_req.url) == "https://ntfy.example.com/"
        payload = json.loads(post_req.content.decode("utf-8"))
        assert master_token not in post_req.content.decode("utf-8")
        assert len(payload["actions"]) == 3
        allow_btn = payload["actions"][0]
        deny_btn = payload["actions"][1]
        view_btn = payload["actions"][2]
        assert allow_btn["action"] == "http" and allow_btn["label"] == "Allow"
        assert deny_btn["action"] == "http" and deny_btn["label"] == "Deny"
        assert view_btn["action"] == "view" and view_btn["url"] == "https://laptop.tailnet.ts.net/dashboard"
        allow_token = allow_btn["headers"]["X-Approval-Token"]
        assert allow_token != master_token

        # 2) Resolve on dashboard -> automatically triggers PUT /{topic}/{sequence_id}/clear.
        resp = client.post("/api/dashboard/approvals/apr-100", json={"approved": True})
        assert resp.status_code == 200
        assert len(captured) == 2
        clear_req = captured[1]
        expected_seq = make_approval_sequence_id("apr-100")
        assert clear_req.method == "PUT"
        assert str(clear_req.url) == f"https://ntfy.example.com/{topic}/{expected_seq}/clear"

        # 3) Using the phone button token after dashboard resolution is rejected (revoked).
        cb = client.post(
            "/api/approvals/apr-100/ntfy-decision?decision=allow",
            headers={"X-Approval-Token": allow_token},
        )
        assert cb.status_code == 403

        # 4) Fresh approval resolved directly via 1-tap ntfy callback succeeds once and rejects replay.
        captured.clear()
        asyncio.run(
            app.state.dashboard.add_approval(
                DashboardApproval(
                    approval_id="apr-200",
                    kind="confirmation",
                    title="Confirm: open app",
                    description="Open Notepad",
                    requester="Dashboard",
                    target_device="pc",
                    expires_at_epoch=time.time() + 120.0,
                )
            )
        )
        p2 = json.loads(captured[0].content.decode("utf-8"))
        deny_tok = p2["actions"][1]["headers"]["X-Approval-Token"]

        r_ok = client.post(
            "/api/approvals/apr-200/ntfy-decision?decision=deny",
            headers={"X-Approval-Token": deny_tok},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["approved"] is False

        r_replay = client.post(
            "/api/approvals/apr-200/ntfy-decision?decision=deny",
            headers={"X-Approval-Token": deny_tok},
        )
        assert r_replay.status_code == 403


def test_secrets_store_persists_ntfy_secrets_in_keyring_not_json(tmp_path: Path) -> None:
    from shared.secrets_store import SecretsStore

    backend = _MemoryKeyring()
    secrets = SecretsStore(use_keyring=True, keyring_backend=backend)
    settings_path = tmp_path / "settings.json"
    store = AppSettingsStore(settings_path=settings_path, secrets_store=secrets)

    # Off by default.
    assert store.data.ntfy_enabled is False

    topic = generate_ntfy_topic()
    store.update({"ntfy_topic": topic, "ntfy_token": "tk_secret_123"})

    raw_json = json.loads(settings_path.read_text(encoding="utf-8"))
    assert raw_json["ntfy_topic"] == ""
    assert raw_json["ntfy_token"] == ""

    reloaded = AppSettingsStore(settings_path=settings_path, secrets_store=secrets)
    assert reloaded.data.ntfy_topic == topic
    assert reloaded.data.ntfy_token == "tk_secret_123"
