"""Milestone 38 tests: ESP32 + HLK-LD2410 radar firmware & ambient presence automation."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from brain.ambient_presence import AmbientPresenceManager, save_presence_rules
from brain.config import Settings
from brain.server import create_app


ROOT = Path(__file__).resolve().parent.parent


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


class _FakeProtocolVersion:
    V311 = "MQTT_3_1_1"
    V5 = "MQTT_5_0"


class _FakeAsyncMessages:
    def __init__(self, items: list[SimpleNamespace]) -> None:
        self._items = list(items)

    def __aiter__(self):
        return self

    async def __anext__(self) -> SimpleNamespace:
        await asyncio.sleep(0)
        if not self._items:
            raise StopAsyncIteration
        return self._items.pop(0)


class _FakeAioMQTTClient:
    def __init__(self, log: list[dict], messages: list[SimpleNamespace], **kwargs) -> None:
        self.log = log
        self.kwargs = kwargs
        self.messages = _FakeAsyncMessages(messages)

    async def __aenter__(self):
        self.log.append({"event": "enter", **self.kwargs})
        return self

    async def __aexit__(self, *_args):
        self.log.append({"event": "exit"})

    async def subscribe(self, topic: str) -> None:
        self.log.append({"event": "subscribe", "topic": topic})


class _FakeAioMQTT:
    ProtocolVersion = _FakeProtocolVersion

    def __init__(self, messages: list[SimpleNamespace]) -> None:
        self.log: list[dict] = []
        self._messages = messages

    def Client(self, **kwargs) -> _FakeAioMQTTClient:
        return _FakeAioMQTTClient(self.log, self._messages, **kwargs)


def _write_rules(tmp_path: Path, overrides: dict | None = None) -> Path:
    base = json.loads((ROOT / "presence_rules.json").read_text(encoding="utf-8"))
    if overrides:
        for rule_name, patch in overrides.items():
            base["rules"][rule_name].update(patch)
    path = tmp_path / "presence_rules.json"
    path.write_text(json.dumps(base, indent=2), encoding="utf-8")
    return path


def test_firmware_structure_and_wiring_safety_docs() -> None:
    fw_dir = ROOT / "radar_node_firmware"
    assert (fw_dir / "platformio.ini").is_file()
    cfg_example = (fw_dir / "include" / "config.h.example").read_text(encoding="utf-8")
    main_cpp = (fw_dir / "src" / "main.cpp").read_text(encoding="utf-8")
    readme = (fw_dir / "README.md").read_text(encoding="utf-8")

    # Config template & topic/baud requirements
    assert "project/room/presence" in cfg_example
    assert "256000" in cfg_example
    assert "PUBLISH_INTERVAL_MS" in cfg_example
    assert "1000" in cfg_example

    # Firmware handles empty/moving/stationary, distance_cm, stillness_confidence, reconnect
    assert '"empty"' in main_cpp
    assert '"moving"' in main_cpp
    assert '"stationary"' in main_cpp
    assert '"distance_cm"' in main_cpp
    assert '"occupied"' in main_cpp
    assert '"stillness_confidence"' in main_cpp
    assert "ensureWiFiConnected" in main_cpp
    assert "ensureMqttConnected" in main_cpp
    assert "LD2410_MAX_RANGE_CM" in main_cpp
    assert "LD2410_MIN_RANGE_CM" in main_cpp

    # Wiring safety guide mentions 5V LD2410 power and 3.3V ESP32 RX/TX logic
    assert "5V" in readme
    assert "3.3V" in readme
    assert "256000" in readme
    assert "project/room/presence" in readme


def test_presence_rules_file_defaults() -> None:
    rules_doc = json.loads((ROOT / "presence_rules.json").read_text(encoding="utf-8"))
    assert rules_doc["privacy"]["camera_free"] is True
    assert rules_doc["privacy"]["in_memory_only"] is True
    assert rules_doc["privacy"]["store_occupancy_history"] is False

    rules = rules_doc["rules"]
    assert rules["desk_arrival"]["max_distance_cm"] == 120
    assert rules["desk_arrival"]["min_empty_seconds"] == 300
    assert rules["quiet_study_guard"]["min_stationary_seconds"] == 1200
    assert rules["room_empty_timeout"]["min_empty_seconds"] == 600


def test_full_cycle_empty_moving_stationary_empty_without_rapid_retrigger(
    tmp_path: Path, test_settings: Settings
) -> None:
    clock = _FakeClock(start=1_000.0)
    greetings: list[dict] = []
    silent_notes: list[dict] = []
    mic_events: list[tuple[bool, str]] = []
    idle_scenes: list[dict] = []
    wol_calls: list[dict] = []

    rules_path = _write_rules(
        tmp_path,
        {
            "desk_arrival": {
                "enabled": True,
                "wake_laptop": True,
                "laptop_mac": "AA:BB:CC:DD:EE:FF",
                "play_chime": True,
            },
            "quiet_study_guard": {"enabled": True, "suppress_non_urgent_voice": True},
            "room_empty_timeout": {
                "enabled": True,
                "pause_mic_listener": True,
                "trigger_room_idle_scene": True,
                "idle_tv_entity": "media_player.bedroom_tv",
                "idle_light_entity": "light.desk_lamp",
            },
        },
    )

    cfg = test_settings.model_copy(update={"radar_mock": True})
    mgr = AmbientPresenceManager(
        cfg,
        rules_path=rules_path,
        clock=clock,
        wol_sender=lambda mac, broadcast_ip="255.255.255.255", port=9: (
            wol_calls.append({"mac": mac, "broadcast_ip": broadcast_ip, "port": port}),
            {"mac_address": mac, "bytes_sent": 102},
        )[1],
        on_greeting=lambda evt: greetings.append(evt),
        on_silent_notification=lambda evt: silent_notes.append(evt),
        on_mic_pause=lambda paused, reason: mic_events.append((paused, reason)),
        on_room_idle_scene=lambda rule: idle_scenes.append(rule),
    )

    # 1. Start empty at t=1000, stay empty for 5+ min (305s)
    assert mgr.ingest_message("project/room/presence", '{"state":"empty","distance_cm":0,"occupied":false}') == []
    clock.advance(305)
    assert mgr.ingest_message("project/room/presence", '{"state":"empty","distance_cm":0,"occupied":false}') == []

    # 2. Person enters room at doorway (280 cm) -> eligible, not yet at desk (< 120 cm)
    clock.advance(1)
    evts = mgr.ingest_message(
        "project/room/presence",
        json.dumps({"state": "moving", "distance_cm": 280, "occupied": True}),
    )
    assert evts == []
    assert greetings == []
    assert wol_calls == []

    # 3. Person reaches desk (105 cm < 120 cm) -> Desk Arrival triggers ONCE + WoL + chime
    clock.advance(3)
    evts = mgr.ingest_message(
        "project/room/presence",
        json.dumps({"state": "moving", "distance_cm": 105, "occupied": True}),
    )
    assert len(evts) == 1 and evts[0]["rule"] == "desk_arrival"
    assert len(greetings) == 1
    assert len(wol_calls) == 1 and wol_calls[0]["mac"] == "AA:BB:CC:DD:EE:FF"

    # 4. Rapid moving <-> stationary jitter at desk -> MUST NOT re-trigger Desk Arrival
    for dist, st in [(95, "stationary"), (110, "moving"), (100, "stationary"), (115, "stationary")]:
        clock.advance(5)
        jitter_evts = mgr.ingest_message(
            "project/room/presence",
            json.dumps({"state": st, "distance_cm": dist, "occupied": True, "stillness_confidence": 90}),
        )
        assert all(e["rule"] != "desk_arrival" for e in jitter_evts)
    assert len(greetings) == 1
    assert len(wol_calls) == 1

    # 5. Stay stationary for 19 min -> Quiet Study Guard NOT yet active
    clock.advance(19 * 60)
    assert mgr.ingest_message(
        "project/room/presence",
        json.dumps({"state": "stationary", "distance_cm": 115, "occupied": True, "stillness_confidence": 92}),
    ) == []
    assert mgr.quiet_study_active is False
    assert mgr.should_silence_voice(urgent=False) is False

    # 6. Cross 20+ min stationary -> Quiet Study Guard activates ONCE
    clock.advance(90)
    qsg_evts = mgr.ingest_message(
        "project/room/presence",
        json.dumps({"state": "stationary", "distance_cm": 115, "occupied": True, "stillness_confidence": 94}),
    )
    assert len(qsg_evts) == 1 and qsg_evts[0]["rule"] == "quiet_study_guard"
    assert mgr.quiet_study_active is True
    assert mgr.should_silence_voice(urgent=False) is True
    assert mgr.should_silence_voice(urgent=True) is False  # urgent still speaks!

    # Repeated stationary frames MUST NOT re-trigger Quiet Study Guard
    clock.advance(60)
    assert mgr.ingest_message(
        "project/room/presence",
        json.dumps({"state": "stationary", "distance_cm": 115, "occupied": True, "stillness_confidence": 95}),
    ) == []
    assert len(silent_notes) == 1

    # Non-urgent notification routes silently; urgent still uses voice
    spoken: list[str] = []
    r_non_urgent = mgr.route_notification("Reminder", "Stretch break", urgent=False, speak_fn=spoken.append)
    assert r_non_urgent["channel"] == "silent_dashboard"
    assert spoken == []
    assert len(silent_notes) == 2

    r_urgent = mgr.route_notification("Timer", "Solder iron check!", urgent=True, speak_fn=spoken.append)
    assert r_urgent["channel"] == "voice"
    assert spoken == ["Solder iron check!"]

    # 7. Moving clears Quiet Study Guard cleanly
    clock.advance(5)
    mv_evts = mgr.ingest_message(
        "project/room/presence",
        json.dumps({"state": "moving", "distance_cm": 150, "occupied": True}),
    )
    assert any(e["rule"] == "quiet_study_guard" and e["action"] == "deactivated" for e in mv_evts)
    assert mgr.quiet_study_active is False
    assert mgr.should_silence_voice(urgent=False) is False

    # 8. Room becomes empty -> < 10 min does NOT trigger timeout
    clock.advance(5)
    assert mgr.ingest_message("project/room/presence", '{"state":"empty","distance_cm":0,"occupied":false}') == []
    clock.advance(9 * 60)
    assert mgr.ingest_message("project/room/presence", '{"state":"empty","distance_cm":0,"occupied":false}') == []
    assert mgr.mic_paused is False
    assert mgr.room_idle_active is False

    # 9. Cross 10+ min empty -> Room Empty Timeout triggers ONCE (auto-pause mic + idle scene)
    clock.advance(90)
    empty_evts = mgr.ingest_message("project/room/presence", '{"state":"empty","distance_cm":0,"occupied":false}')
    assert len(empty_evts) == 1 and empty_evts[0]["rule"] == "room_empty_timeout"
    assert mgr.mic_paused is True
    assert mgr.room_idle_active is True
    assert mic_events == [(True, "room_empty_timeout")]
    assert len(idle_scenes) == 1
    assert idle_scenes[0]["idle_tv_entity"] == "media_player.bedroom_tv"

    # Subsequent empty ticks MUST NOT re-trigger
    clock.advance(120)
    assert mgr.ingest_message("project/room/presence", '{"state":"empty","distance_cm":0,"occupied":false}') == []
    assert len(mic_events) == 1
    assert len(idle_scenes) == 1

    # 10. Person returns after empty timeout -> mic resumes & Desk Arrival fires once
    clock.advance(5)
    ret_evts = mgr.ingest_message(
        "project/room/presence",
        json.dumps({"state": "moving", "distance_cm": 110, "occupied": True}),
    )
    assert any(e["rule"] == "room_empty_timeout" and e["action"] == "room_resumed" for e in ret_evts)
    assert any(e["rule"] == "desk_arrival" and e["action"] == "triggered" for e in ret_evts)
    assert mgr.mic_paused is False
    assert mgr.room_idle_active is False
    assert mic_events[-1] == (False, "presence_returned")
    assert len(greetings) == 2

    # Privacy guarantee: status exposes ONLY current state (no history list)
    snap = mgr.status()
    assert snap["privacy"]["in_memory_only"] is True
    assert snap["privacy"]["history_stored"] is False
    assert "history" not in snap
    assert not hasattr(mgr, "history")


def test_short_absence_does_not_retrigger_desk_arrival(tmp_path: Path, test_settings: Settings) -> None:
    clock = _FakeClock(start=500.0)
    greetings: list[dict] = []
    rules_path = _write_rules(tmp_path)
    mgr = AmbientPresenceManager(
        test_settings.model_copy(update={"radar_mock": True}),
        rules_path=rules_path,
        clock=clock,
        on_greeting=greetings.append,
    )

    mgr.inject_mock_reading(state="empty", distance_cm=0)
    clock.advance(120)  # only 2 min empty (< 5 min required)
    mgr.inject_mock_reading(state="empty", distance_cm=0)
    clock.advance(2)
    evts = mgr.inject_mock_reading(state="moving", distance_cm=95)
    assert evts == []
    assert greetings == []


@pytest.mark.asyncio
async def test_aiomqtt_subscription_and_mock_mode(tmp_path: Path, test_settings: Settings) -> None:
    rules_path = _write_rules(tmp_path)

    # Mock mode must NOT touch broker
    fake_mock_mqtt = _FakeAioMQTT([])
    mock_mgr = AmbientPresenceManager(
        test_settings.model_copy(update={"radar_mock": True}),
        rules_path=rules_path,
        aiomqtt_module=fake_mock_mqtt,
    )
    await mock_mgr.start_listener()
    await asyncio.sleep(0)
    assert fake_mock_mqtt.log == []
    await mock_mgr.stop()

    # Live mode subscribes to project/room/presence via aiomqtt and ingests payload
    fake_live_mqtt = _FakeAioMQTT(
        [
            SimpleNamespace(
                topic="project/room/presence",
                payload=b'{"state":"stationary","distance_cm":115,"occupied":true,"stillness_confidence":88}',
            ),
            SimpleNamespace(topic="project/sensors/temp", payload=b'{"temp":24.5}'),
        ]
    )
    live_cfg = test_settings.model_copy(
        update={
            "radar_mock": False,
            "mqtt_broker_host": "127.0.0.1",
            "mqtt_broker_port": 1883,
            "mqtt_protocol_version": "5.0",
        }
    )
    live_mgr = AmbientPresenceManager(
        live_cfg,
        rules_path=rules_path,
        aiomqtt_module=fake_live_mqtt,
    )
    await live_mgr.start_listener()
    await asyncio.sleep(0.05)
    await live_mgr.stop()

    assert fake_live_mqtt.log[0]["protocol"] == "MQTT_5_0"
    assert {"event": "subscribe", "topic": "project/room/presence"} in fake_live_mqtt.log
    assert live_mgr.current.state == "stationary"
    assert live_mgr.current.distance_cm == 115
    assert live_mgr.current.stillness_confidence == 88


@pytest.mark.asyncio
async def test_dashboard_api_presence_toggles_and_mock_endpoint(
    tmp_path: Path, test_settings: Settings
) -> None:
    rules_path = _write_rules(tmp_path)
    cfg = test_settings.model_copy(
        update={
            "radar_mock": True,
            "presence_rules_path": str(rules_path),
            "jarvis_host": "test",
        }
    )
    clock = _FakeClock(start=2_000.0)
    mgr = AmbientPresenceManager(cfg, rules_path=rules_path, clock=clock)
    app = create_app(settings=cfg, ambient_presence=mgr)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r_get = await client.get("/api/dashboard/presence")
        assert r_get.status_code == 200
        body = r_get.json()
        assert body["mock_mode"] is True
        assert body["rules"]["desk_arrival"]["enabled"] is True

        # Toggle Quiet Study Guard off and confirm persistence in presence_rules.json
        r_toggle = await client.post(
            "/api/dashboard/presence/rules/quiet_study_guard",
            json={"enabled": False},
        )
        assert r_toggle.status_code == 200
        assert r_toggle.json()["config"]["enabled"] is False
        reloaded = json.loads(rules_path.read_text(encoding="utf-8"))
        assert reloaded["rules"]["quiet_study_guard"]["enabled"] is False

        # Unknown rule -> 404
        r_404 = await client.post("/api/dashboard/presence/rules/nonexistent", json={"enabled": True})
        assert r_404.status_code == 404

        # Inject mock reading when RADAR_MOCK=true
        r_mock = await client.post(
            "/api/dashboard/presence/mock",
            json={"state": "stationary", "distance_cm": 110, "stillness_confidence": 82},
        )
        assert r_mock.status_code == 200
        assert r_mock.json()["presence"]["current"]["state"] == "stationary"

        # /api/dashboard/state exposes presence snapshot
        r_state = await client.get("/api/dashboard/state")
        assert r_state.status_code == 200
        assert r_state.json()["presence"]["current"]["distance_cm"] == 110

    # Verify save_presence_rules roundtrip and disabling mock endpoint when live
    save_presence_rules(rules_path, mgr.get_rules())
    live_cfg = cfg.model_copy(update={"radar_mock": False})
    live_mgr = AmbientPresenceManager(live_cfg, rules_path=rules_path)
    live_app = create_app(settings=live_cfg, ambient_presence=live_mgr)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=live_app), base_url="http://test") as client:
        r_blocked = await client.post(
            "/api/dashboard/presence/mock",
            json={"state": "moving", "distance_cm": 100},
        )
        assert r_blocked.status_code == 400
