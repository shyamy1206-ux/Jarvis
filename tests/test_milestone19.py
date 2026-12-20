"""Milestone 19 tests: offline MediaPipe hand-gesture control, hold/cooldown debouncing, and privacy toggle."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.device_hub import DeviceHub
from brain.llm import GUEST_ALLOWED_TOOLS, TEAMMATE_VOICE_ALLOWED_TOOLS, VoiceLLMAgent
from brain.server import create_app
from pc_agent.gestures import GestureConfig, GestureController, GestureDebouncer, load_gesture_config
from shared.protocol import ToolExecutionResult


def _fake_mp_result(name: str, score: float = 0.92) -> SimpleNamespace:
    return SimpleNamespace(gestures=[[SimpleNamespace(category_name=name, score=score)]])


class _FakeCapture:
    def __init__(self) -> None:
        self.opened = True
        self.released = False

    def isOpened(self) -> bool:
        return self.opened and not self.released

    def read(self):
        return False, None

    def release(self) -> None:
        self.released = True
        self.opened = False


class _FakeRecognizer:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)

    def generate_content(self, **_kwargs):
        return self._responses.pop(0)


class _FakeGenAIClient:
    def __init__(self, responses):
        self.models = _FakeModels(responses)


class _FakePCHub(DeviceHub):
    def __init__(self):
        super().__init__()
        self.executed: list[tuple[str, bool]] = []

    async def dispatch_tool(self, *, target, tool_name, arguments, safety_level, confirmed, timeout_seconds=30):
        self.executed.append((tool_name, confirmed))
        return ToolExecutionResult(
            request_id="gest-mock",
            tool_name=tool_name,
            ok=True,
            output={"done": True},
            device_id="pc",
        )


def test_gestures_json_loads_defaults_and_rejects_non_safe_binding(tmp_path: Path) -> None:
    cfg = load_gesture_config(Path(__file__).resolve().parent.parent / "gestures.json")
    assert set(cfg.bindings.keys()) == {
        "Open_Palm",
        "Thumbs_Up",
        "Thumbs_Down",
        "Victory",
        "Closed_Fist",
    }
    assert cfg.hold_seconds == 0.5
    assert cfg.cooldown_seconds == 1.5
    assert cfg.bindings["Open_Palm"].action == "pause_or_cancel_audio"
    assert cfg.bindings["Thumbs_Up"].action == "confirm_pending"
    assert cfg.bindings["Thumbs_Down"].action == "reject_pending"
    assert cfg.bindings["Victory"].action == "press_right_arrow"
    assert cfg.bindings["Closed_Fist"].action == "press_space"

    # Non-SAFE binding must be rejected
    bad_file = tmp_path / "bad_gestures.json"
    bad_file.write_text(
        json.dumps(
            {
                "gestures": {
                    "Thumbs_Up": {
                        "action": "run_powershell",
                        "safety_level": "CONFIRM_REQUIRED",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="SAFE"):
        load_gesture_config(bad_file)


def test_debouncer_enforces_half_second_hold_and_resets_on_noise() -> None:
    deb = GestureDebouncer(
        hold_seconds=0.5,
        cooldown_seconds=1.5,
        min_confidence=0.65,
        allowed_gestures={"Thumbs_Up", "Victory"},
    )
    # Brief movement (< 0.5s) does NOT trigger
    assert deb.update("Thumbs_Up", 0.9, timestamp=10.0) is None
    assert deb.update("Thumbs_Up", 0.9, timestamp=10.4) is None
    # Switching gesture resets hold timer
    assert deb.update("Victory", 0.9, timestamp=10.45) is None
    assert deb.update("Victory", 0.9, timestamp=10.85) is None
    # Low confidence resets hold timer
    assert deb.update("Victory", 0.3, timestamp=10.95) is None
    # Full 0.5s steady hold fires once
    assert deb.update("Victory", 0.9, timestamp=11.0) is None
    assert deb.update("Victory", 0.9, timestamp=11.5) == "Victory"


def test_debouncer_enforces_1_5s_cooldown_after_trigger() -> None:
    deb = GestureDebouncer(
        hold_seconds=0.5,
        cooldown_seconds=1.5,
        min_confidence=0.65,
        allowed_gestures={"Closed_Fist"},
    )
    assert deb.update("Closed_Fist", 0.95, timestamp=1.0) is None
    assert deb.update("Closed_Fist", 0.95, timestamp=1.5) == "Closed_Fist"

    # Inside 1.5s cooldown window (1.5 -> 3.0): never fires
    assert deb.update("Closed_Fist", 0.95, timestamp=2.0) is None
    assert deb.update("Closed_Fist", 0.95, timestamp=2.6) is None
    assert deb.update("Closed_Fist", 0.95, timestamp=2.99) is None

    # After cooldown expires (>= 3.0), must still hold steadily for 0.5s
    assert deb.update("Closed_Fist", 0.95, timestamp=3.1) is None
    assert deb.update("Closed_Fist", 0.95, timestamp=3.4) is None
    assert deb.update("Closed_Fist", 0.95, timestamp=3.6) == "Closed_Fist"


def test_gesture_controller_maps_all_default_gestures_and_confirmations() -> None:
    events: list[str] = []
    cfg = load_gesture_config(Path(__file__).resolve().parent.parent / "gestures.json")
    ctrl = GestureController(
        config=cfg,
        on_pause_or_cancel_audio=lambda: (events.append("pause_or_cancel"), {"ok": True})[1],
        on_confirm_pending=lambda: (events.append("confirm"), {"ok": True})[1],
        on_reject_pending=lambda: (events.append("reject"), {"ok": True})[1],
        on_key_press=lambda k: (events.append(f"key:{k}"), {"ok": True})[1],
    )

    # Privacy default: strictly OFF
    assert ctrl.enabled is False
    assert ctrl.camera_active is False

    # Thumbs_Up held for 0.5s -> confirms pending popup
    assert ctrl.handle_recognition_result(_fake_mp_result("Thumbs_Up"), timestamp=0.0) is None
    res1 = ctrl.handle_recognition_result(_fake_mp_result("Thumbs_Up"), timestamp=0.55)
    assert res1 is not None and res1["action"] == "confirm_pending" and res1["ok"] is True

    # Thumbs_Down after 1.5s cooldown -> rejects pending popup
    assert ctrl.handle_recognition_result(_fake_mp_result("Thumbs_Down"), timestamp=2.1) is None
    res2 = ctrl.handle_recognition_result(_fake_mp_result("Thumbs_Down"), timestamp=2.65)
    assert res2 is not None and res2["action"] == "reject_pending" and res2["ok"] is True

    # Open_Palm -> pause/cancel audio
    assert ctrl.handle_recognition_result(_fake_mp_result("Open_Palm"), timestamp=4.2) is None
    res3 = ctrl.handle_recognition_result(_fake_mp_result("Open_Palm"), timestamp=4.75)
    assert res3 is not None and res3["action"] == "pause_or_cancel_audio"

    # Victory -> Right Arrow
    assert ctrl.handle_recognition_result(_fake_mp_result("Victory"), timestamp=6.3) is None
    res4 = ctrl.handle_recognition_result(_fake_mp_result("Victory"), timestamp=6.85)
    assert res4 is not None and res4["action"] == "press_right_arrow"

    # Closed_Fist -> Space
    assert ctrl.handle_recognition_result(_fake_mp_result("Closed_Fist"), timestamp=8.4) is None
    res5 = ctrl.handle_recognition_result(_fake_mp_result("Closed_Fist"), timestamp=8.95)
    assert res5 is not None and res5["action"] == "press_space"

    assert events == ["confirm", "reject", "pause_or_cancel", "key:right", "key:space"]


def test_privacy_default_off_and_webcam_released_immediately_on_stop() -> None:
    created_caps: list[_FakeCapture] = []
    created_recs: list[_FakeRecognizer] = []

    def fake_cap(_idx: int) -> _FakeCapture:
        cap = _FakeCapture()
        created_caps.append(cap)
        return cap

    def fake_rec(_cfg: GestureConfig, _cb) -> _FakeRecognizer:
        rec = _FakeRecognizer()
        created_recs.append(rec)
        return rec

    ctrl = GestureController(capture_factory=fake_cap, recognizer_factory=fake_rec)
    assert ctrl.enabled is False
    assert ctrl.camera_active is False
    assert created_caps == []

    start_res = ctrl.start()
    assert start_res["ok"] is True
    assert ctrl.enabled is True
    assert ctrl.camera_active is True
    assert len(created_caps) == 1
    assert created_caps[0].released is False

    stop_res = ctrl.stop()
    assert stop_res["ok"] is True
    assert ctrl.enabled is False
    assert ctrl.camera_active is False
    assert created_caps[0].released is True
    assert created_recs[0].closed is True


def test_dashboard_gesture_toggle_and_role_restrictions(test_settings: Settings) -> None:
    fake_cap = _FakeCapture()
    fake_rec = _FakeRecognizer()
    ctrl = GestureController(
        capture_factory=lambda _idx: fake_cap,
        recognizer_factory=lambda _cfg, _cb: fake_rec,
    )
    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test"}),
        gesture_controller=ctrl,
    )
    with TestClient(app) as client:
        html = client.get("/dashboard").text
        assert "Hand-Gesture Control" in html
        assert "gestureStatusPill" in html

        # Default OFF
        s0 = client.get("/api/dashboard/gestures").json()
        assert s0["enabled"] is False
        assert s0["camera_active"] is False

        # Explicitly toggle ON
        s1 = client.post("/api/dashboard/gestures", json={"enabled": True}).json()
        assert s1["ok"] is True
        assert s1["camera_active"] is True

        # Explicitly toggle OFF -> webcam released
        s2 = client.post("/api/dashboard/gestures", json={"enabled": False}).json()
        assert s2["ok"] is True
        assert s2["camera_active"] is False
        assert fake_cap.released is True
        assert fake_rec.closed is True

    # Guest and teammate voices must not toggle Host webcam gesture mode
    assert "set_gesture_mode" not in GUEST_ALLOWED_TOOLS
    assert "set_gesture_mode" not in TEAMMATE_VOICE_ALLOWED_TOOLS


def test_server_wires_thumbs_up_and_thumbs_down_to_pending_confirmations(test_settings: Settings) -> None:
    hub = _FakePCHub()
    fake_gemini = _FakeGenAIClient(
        [
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="delete_file", args={"path": "C:\\temp\\g1.txt"})],
                text=None,
            ),
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="delete_file", args={"path": "C:\\temp\\g2.txt"})],
                text=None,
            ),
        ]
    )
    agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_gemini, device_hub=hub)
    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test"}),
        voice_agent=agent,
    )
    with TestClient(app) as client:
        # 1. Queue pending CONFIRM_REQUIRED action -> Thumbs_Up confirms it
        c1 = client.post("/api/dashboard/command", json={"text": "Delete g1.txt", "session_id": "g1"})
        assert c1.json()["confirmation_required"] is True
        assert hub.executed == []

        ctrl: GestureController = app.state.gestures
        assert ctrl.handle_recognition_result(_fake_mp_result("Thumbs_Up"), timestamp=0.0) is None
        res_up = ctrl.handle_recognition_result(_fake_mp_result("Thumbs_Up"), timestamp=0.6)
        assert res_up is not None and res_up["ok"] is True

        # Wait briefly for scheduled coroutine on TestClient event loop
        import time

        deadline = time.time() + 2.0
        while not hub.executed and time.time() < deadline:
            time.sleep(0.02)
        assert hub.executed == [("delete_file", True)]

        # 2. Queue second pending CONFIRM_REQUIRED action -> Thumbs_Down rejects it
        c2 = client.post("/api/dashboard/command", json={"text": "Delete g2.txt", "session_id": "g2"})
        assert c2.json()["confirmation_required"] is True
        assert ctrl.handle_recognition_result(_fake_mp_result("Thumbs_Down"), timestamp=2.5) is None
        res_down = ctrl.handle_recognition_result(_fake_mp_result("Thumbs_Down"), timestamp=3.1)
        assert res_down is not None and res_down["ok"] is True

        deadline = time.time() + 2.0
        while client.get("/api/dashboard/state").json()["approvals"] and time.time() < deadline:
            time.sleep(0.02)
        assert client.get("/api/dashboard/state").json()["approvals"] == []
        assert len(hub.executed) == 1  # Second action was rejected, never executed
