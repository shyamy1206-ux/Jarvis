"""Tests for FastAPI Brain server, Bearer auth, and WebSocket agent hub."""

from __future__ import annotations

from fastapi.testclient import TestClient

from brain.config import Settings
from brain.server import create_app
from shared.protocol import DeviceType, MessageType, ToolExecutionResult, WSFrame


def test_health_endpoint_is_public_and_accurate(test_settings: Settings) -> None:
    app = create_app(settings=test_settings)
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["auth_configured"] is True
    assert body["registered_tools"] >= 20
    assert body["connected_devices"] == 0


def test_http_routes_reject_missing_or_wrong_token(test_settings: Settings) -> None:
    app = create_app(settings=test_settings)
    with TestClient(app) as client:
        assert client.get("/tools").status_code == 401
        assert client.get("/tools", headers={"Authorization": "Bearer wrong"}).status_code == 401
        ok_resp = client.get("/tools", headers={"Authorization": "Bearer test-bearer-token-123"})
        assert ok_resp.status_code == 200
        assert len(ok_resp.json()["tools"]) >= 20


def test_http_routes_fail_closed_when_token_unconfigured(tmp_path) -> None:
    cfg = Settings(JARVIS_AUTH_TOKEN="", JARVIS_DB_PATH=str(tmp_path / "noauth.db"))
    app = create_app(settings=cfg)
    with TestClient(app) as client:
        resp = client.get("/tools", headers={"Authorization": "Bearer anything"})
    assert resp.status_code == 503


def test_websocket_agent_register_heartbeat_and_auth(test_settings: Settings, auth_headers: dict[str, str]) -> None:
    app = create_app(settings=test_settings)
    with TestClient(app) as client:
        # Unauthorized WS should close cleanly with 1008
        with client.websocket_connect("/ws/agent", headers={"Authorization": "Bearer bad"}) as ws:
            msg = ws.receive()
            assert msg["type"] == "websocket.close"
            assert msg["code"] == 1008

        # Authorized WS registers and responds to heartbeat
        with client.websocket_connect("/ws/agent", headers=auth_headers) as ws:
            reg = WSFrame(
                type=MessageType.REGISTER,
                payload={"device_id": "main_laptop", "device_type": DeviceType.PC.value},
            )
            ws.send_text(reg.model_dump_json())
            ack = WSFrame.model_validate_json(ws.receive_text())
            assert ack.type == MessageType.REGISTERED
            assert ack.payload["device_id"] == "main_laptop"

            devices = client.get("/devices", headers=auth_headers).json()["devices"]
            assert len(devices) == 1
            assert devices[0]["device_id"] == "main_laptop"

            hb = WSFrame(type=MessageType.HEARTBEAT, payload={})
            ws.send_text(hb.model_dump_json())
            pong = WSFrame.model_validate_json(ws.receive_text())
            assert pong.type == MessageType.HEARTBEAT
            assert pong.payload["status"] == "alive"

            # Uncorrelated tool_result should be accepted without crashing
            tr = WSFrame(
                type=MessageType.TOOL_RESULT,
                payload=ToolExecutionResult(request_id="x", tool_name="pc_open_app", ok=True).model_dump(mode="json"),
            )
            ws.send_text(tr.model_dump_json())
