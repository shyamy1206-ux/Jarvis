"""Milestone 36 tests: Interactive 3D HUD tab, safe .glb lookup, and throttled telemetry stream."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.dashboard_hub import DashboardEventHub, list_safe_glb_models, resolve_safe_glb_path
from brain.iot_mqtt import MQTTBridge
from brain.server import create_app


def _make_settings(test_settings: Settings, tmp_path: Path) -> Settings:
    shared_dir = tmp_path / "shared"
    shared_dir.mkdir(parents=True, exist_ok=True)
    return test_settings.model_copy(
        update={
            "jarvis_host": "test",
            "jarvis_shared_dir": str(shared_dir),
            "mqtt_mock": True,
        }
    )


def test_hud3d_route_and_assets_return_http_200(test_settings: Settings, tmp_path: Path) -> None:
    cfg = _make_settings(test_settings, tmp_path)
    app = create_app(settings=cfg)

    with TestClient(app) as client:
        # Milestone 9 dashboard includes link to 3D HUD tab
        overview = client.get("/dashboard")
        assert overview.status_code == 200
        assert "/dashboard/hud3d" in overview.text
        assert "3D HUD" in overview.text

        # Dedicated 3D HUD tab route returns HTTP 200
        page = client.get("/dashboard/hud3d")
        assert page.status_code == 200
        assert "JARVIS — 3D HUD" in page.text
        assert "Low Power / 2D Only" in page.text
        assert "/dashboard/static/hud3d/scene.js" in page.text
        assert "/dashboard/static/hud3d/hud3d.css" in page.text
        assert "three" in page.text.lower()

        # Static CSS & JS bundle load cleanly
        css = client.get("/dashboard/static/hud3d/hud3d.css")
        assert css.status_code == 200
        assert "#f4f7fb" in css.text.lower()
        assert "#2563eb" in css.text.lower()

        js = client.get("/dashboard/static/hud3d/scene.js")
        assert js.status_code == 200
        assert "OrbitControls" in js.text
        assert "GLTFLoader" in js.text
        assert "/ws/dashboard" in js.text
        assert "/api/dashboard/hud3d/models" in js.text


def test_glb_lookup_strictly_sandboxed_and_blocks_traversal(test_settings: Settings, tmp_path: Path) -> None:
    cfg = _make_settings(test_settings, tmp_path)
    shared_dir = Path(cfg.jarvis_shared_dir)
    models_dir = shared_dir / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    # Valid prototype model inside JARVIS_SHARED_DIR/models/
    valid_bytes = b"glTF\x02\x00\x00\x00test-glb-payload"
    (models_dir / "project.glb").write_bytes(valid_bytes)
    # Non-glb file should be ignored by listing and blocked by serving
    (models_dir / "notes.txt").write_text("not a model", encoding="utf-8")

    # Secret file placed outside models/ directory
    outside_secret = shared_dir / "secret.glb"
    outside_secret.write_bytes(b"SECRET_OUTSIDE_MODELS")
    parent_secret = tmp_path / "escape.glb"
    parent_secret.write_bytes(b"SECRET_PARENT")

    # Direct helper checks
    listed = list_safe_glb_models(shared_dir)
    assert [m["filename"] for m in listed] == ["project.glb"]
    assert resolve_safe_glb_path(shared_dir, "project.glb") == (models_dir / "project.glb").resolve()

    for bad_name in [
        "../secret.glb",
        "../../escape.glb",
        "..%2Fsecret.glb",
        "..\\secret.glb",
        "sub/project.glb",
        "/etc/passwd.glb",
        "notes.txt",
        "project.glb\x00.png",
    ]:
        with pytest.raises(ValueError):
            resolve_safe_glb_path(shared_dir, bad_name)

    with pytest.raises(FileNotFoundError):
        resolve_safe_glb_path(shared_dir, "missing.glb")

    # HTTP endpoint checks
    app = create_app(settings=cfg)
    with TestClient(app) as client:
        listing = client.get("/api/dashboard/hud3d/models")
        assert listing.status_code == 200
        data = listing.json()
        assert data["default_model"]["filename"] == "project.glb"
        assert [m["filename"] for m in data["models"]] == ["project.glb"]

        ok_resp = client.get("/api/dashboard/hud3d/models/project.glb")
        assert ok_resp.status_code == 200
        assert ok_resp.content == valid_bytes
        assert "model/gltf-binary" in ok_resp.headers.get("content-type", "")

        missing_resp = client.get("/api/dashboard/hud3d/models/missing.glb")
        assert missing_resp.status_code == 404

        for payload_path in [
            "../secret.glb",
            "..%2Fsecret.glb",
            "..%252Fsecret.glb",
            "..\\secret.glb",
            "../../escape.glb",
            "notes.txt",
            "sub/project.glb",
        ]:
            resp = client.get(f"/api/dashboard/hud3d/models/{payload_path}")
            assert resp.status_code in {400, 404}, f"Traversal path not blocked: {payload_path} -> {resp.status_code}"
            assert b"SECRET_" not in resp.content


@pytest.mark.asyncio
async def test_dashboard_hub_throttles_telemetry_to_max_10_hz() -> None:
    hub = DashboardEventHub(telemetry_min_interval_s=0.1)
    emitted: list[dict] = []

    class _FakeWS:
        async def send_json(self, msg: dict) -> None:
            emitted.append({"t": time.monotonic(), "msg": msg})

    hub._clients.add(_FakeWS())  # noqa: SLF001

    # Burst 25 rapid sensor readings in < 10 ms
    results: list[bool] = []
    for i in range(25):
        sent_now = await hub.publish_telemetry(
            {
                "topic": "project/sensors/esp32/temp",
                "value_numeric": float(20 + i),
                "value_raw": str(20 + i),
                "alert_active": i >= 20,
                "alert_label": "ALERT: above 39.0" if i >= 20 else "",
            }
        )
        results.append(sent_now)

    # First reading emits immediately; remaining 24 are throttled/coalesced
    assert results[0] is True
    assert results.count(True) == 1
    assert len(emitted) == 1
    assert emitted[0]["msg"]["type"] == "telemetry"
    assert emitted[0]["msg"]["payload"]["max_hz"] == 10.0

    # After the 100 ms throttle window, a single trailing flush delivers the latest reading (44.0)
    await asyncio.sleep(0.16)
    assert len(emitted) == 2
    trailing_reading = emitted[1]["msg"]["payload"]["readings"][0]
    assert trailing_reading["value_numeric"] == 44.0
    assert trailing_reading["alert_active"] is True
    assert emitted[1]["msg"]["payload"]["active_alerts"] == 1

    # Spacing between consecutive emitted frames obeys >= ~0.09 s (<= 10 updates/sec)
    dt = emitted[1]["t"] - emitted[0]["t"]
    assert dt >= 0.09

    await hub.stop()


def test_websocket_streams_throttled_telemetry_and_alert_flags(test_settings: Settings, tmp_path: Path) -> None:
    cfg = _make_settings(test_settings, tmp_path)
    mqtt = MQTTBridge(cfg)
    mqtt.set_sensor_alert("project/sensors/esp32/temp", threshold=35.0, condition="above")

    app = create_app(settings=cfg, mqtt_bridge=mqtt)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/dashboard") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"
            assert "telemetry" in snap["payload"]

            # Push a rapid burst of readings over HTTP telemetry ingest endpoint
            emitted_flags: list[bool] = []
            for val in (28.0, 29.5, 31.0, 34.0, 36.2, 37.8, 39.4):
                resp = client.post(
                    "/api/dashboard/telemetry",
                    json={"topic": "project/sensors/esp32/temp", "payload": {"temp": val}},
                )
                assert resp.status_code == 200
                emitted_flags.append(bool(resp.json()["emitted"]))

            # Only the first reading should emit immediately; subsequent burst readings coalesce
            assert emitted_flags[0] is True
            assert emitted_flags.count(True) == 1

            # Wait briefly so trailing coalesced frame flushes
            time.sleep(0.16)

            seen_telemetry: list[dict] = []
            seen_alerts: list[dict] = []
            # Read first immediate telemetry frame + sensor_alert + trailing flushed telemetry frame
            for _ in range(3):
                evt = ws.receive_json()
                if evt["type"] == "telemetry":
                    seen_telemetry.append(evt["payload"])
                elif evt["type"] == "sensor_alert":
                    seen_alerts.append(evt["payload"])

            assert len(seen_telemetry) == 2
            assert seen_telemetry[0]["latest"]["value_numeric"] == 28.0
            assert seen_telemetry[0]["latest"]["alert_active"] is False

            assert seen_telemetry[1]["latest"]["value_numeric"] == 39.4
            assert seen_telemetry[1]["latest"]["alert_active"] is True
            assert "above 35.0" in seen_telemetry[1]["latest"]["alert_label"]
            assert len(seen_alerts) == 1

        # Snapshot endpoint reflects latest enriched telemetry reading
        state = client.get("/api/dashboard/state").json()
        assert any(
            r["topic"] == "project/sensors/esp32/temp" and r["alert_active"] is True
            for r in state["telemetry"]
        )
