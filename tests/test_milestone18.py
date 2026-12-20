"""Milestone 18 tests: /ws/vision, temp image privacy cleanup, whiteboard confirmation, and auth/pause guards."""

from __future__ import annotations

import base64
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.server import create_app
from brain.team import TeamManager
from brain.vision_camera import CameraVisionProcessor, classify_camera_mode


def _mock_ollama_client(reply_text: str) -> httpx.AsyncClient:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": reply_text}})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_camera_mode_classification() -> None:
    assert classify_camera_mode("Check this ESP32 wiring pinout") == "hardware_inspection"
    assert classify_camera_mode("Extract tasks from this whiteboard") == "whiteboard_to_tasks"
    assert classify_camera_mode("Explain this textbook diagram in Marathi") == "diagram_explainer"


def test_ws_vision_answers_and_deletes_temp_image(
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    cfg = test_settings.model_copy(update={"jarvis_host": "test", "vision_provider": "ollama"})
    http_mock = _mock_ollama_client("I see an **ESP32** board connected to a microphone.")
    processor = CameraVisionProcessor(cfg, http_client=http_mock)
    app = create_app(settings=cfg, camera_vision=processor)

    fake_jpeg = b"\xff\xd8\xff\xe0FAKEJPEG"
    with TestClient(app) as client:
        with client.websocket_connect("/ws/vision", headers=auth_headers) as ws:
            ws.send_json(
                {
                    "type": "snap",
                    "device_name": "my_phone",
                    "owner_name": "Vrush",
                    "question": "Check this ESP32 wiring",
                    "image_base64": base64.b64encode(fake_jpeg).decode("ascii"),
                    "save_photo": False,
                }
            )
            resp = ws.receive_json()

    assert resp["type"] == "vision_response"
    assert resp["ok"] is True
    assert resp["mode"] == "hardware_inspection"
    assert "*" not in resp["answer"]
    assert resp["saved_path"] is None
    assert resp["temp_deleted"] is True
    assert processor.last_temp_path is not None
    assert not processor.last_temp_path.exists()


def test_ws_vision_whiteboard_requires_confirmation_before_team_memory(
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    cfg = test_settings.model_copy(update={"jarvis_host": "test", "vision_provider": "ollama"})
    http_mock = _mock_ollama_client("Finish soldering mic.\nUpdate slides by Friday.")
    processor = CameraVisionProcessor(cfg, http_client=http_mock)
    app = create_app(settings=cfg, camera_vision=processor)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/vision", headers=auth_headers) as ws:
            ws.send_json(
                {
                    "type": "snap",
                    "question": "Read tasks from this whiteboard",
                    "image_base64": base64.b64encode(b"\xff\xd8\xff\xe0WB").decode("ascii"),
                }
            )
            resp = ws.receive_json()

        assert resp["type"] == "vision_response"
        assert resp["mode"] == "whiteboard_to_tasks"
        assert resp["confirmation_required"] is True
        assert len(resp["pending_tasks"]) >= 1

        # Team memory MUST NOT be overwritten automatically before confirmation
        mem = client.get("/team/memory", headers=auth_headers).json()["facts"]
        assert mem == []


def test_ws_vision_rejects_unauthenticated_and_paused_device(
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    cfg = test_settings.model_copy(update={"jarvis_host": "test", "vision_provider": "ollama"})
    tm = TeamManager(cfg.jarvis_db_path)
    tm.register_device_direct(device_name="aman_phone", owner_name="Aman", role="teammate")
    tm.set_paused("aman_phone", True)

    app = create_app(settings=cfg, team_manager=tm)
    with TestClient(app) as client:
        # 1. Unauthenticated connection closed with 1008
        with client.websocket_connect("/ws/vision", headers={"Authorization": "Bearer wrong"}) as ws:
            msg = ws.receive()
            assert msg["type"] == "websocket.close"
            assert msg["code"] == 1008

        # 2. Paused device request rejected immediately
        with client.websocket_connect("/ws/vision", headers=auth_headers) as ws:
            ws.send_json(
                {
                    "type": "snap",
                    "device_name": "aman_phone",
                    "owner_name": "Aman",
                    "question": "Explain this diagram",
                    "image_base64": base64.b64encode(b"\xff\xd8\xff\xe0IMG").decode("ascii"),
                }
            )
            err = ws.receive_json()
            assert err["type"] == "error"
            assert err["blocked"] is True
            assert "Aman's device is currently paused." in err["error"]


def test_android_show_jarvis_button_and_live_indicator() -> None:
    root = Path(__file__).resolve().parent.parent
    manifest = (root / "android_agent/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    assert "android.permission.CAMERA" in manifest

    compose_kt = (
        root / "android_agent/app/src/main/java/com/jarvis/agent/ShowJarvisComposeControls.kt"
    ).read_text(encoding="utf-8")
    assert "Show Jarvis" in compose_kt
    assert "CAMERA LIVE" in compose_kt
    assert "Push to Talk" in compose_kt

    layout = (root / "android_agent/app/src/main/res/layout/activity_main.xml").read_text(encoding="utf-8")
    assert "showJarvisButton" in layout
    assert "cameraLiveBanner" in layout
