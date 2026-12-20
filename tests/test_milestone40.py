"""Milestone 40 tests: Wearable HUD formatter, live modes, /ws/hud bridge, and Android HUD adapters."""

from __future__ import annotations

import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from brain.config import Settings
from brain.hud_formatter import (
    HUD_MAX_CHARS_PER_LINE,
    HUD_MAX_LINES,
    HudCardKind,
    HudEventHub,
    HudMode,
    format_reply_card,
    format_subtitle_card,
    format_urgent_alert_card,
    is_urgent_notification,
    parse_hud_voice_command,
    wrap_to_hud_lines,
)
from brain.notifications import NotificationTriageEngine
from brain.server import create_app

ANDROID_ROOT = Path(__file__).resolve().parent.parent / "android_agent"
HUD_DIR = ANDROID_ROOT / "hud"


def _is_devanagari_combining(ch: str) -> bool:
    if unicodedata.combining(ch) != 0:
        return True
    cp = ord(ch)
    return any(
        lo <= cp <= hi
        for lo, hi in (
            (0x0900, 0x0903),
            (0x093A, 0x094F),
            (0x0951, 0x0957),
            (0x0962, 0x0963),
        )
    )


def _assert_card_bounds(lines: list[str]) -> None:
    assert len(lines) <= HUD_MAX_LINES, f"Expected <= {HUD_MAX_LINES} lines, got {len(lines)}: {lines}"
    for line in lines:
        assert len(line) <= HUD_MAX_CHARS_PER_LINE, (
            f"Line exceeds {HUD_MAX_CHARS_PER_LINE} chars ({len(line)}): {line!r}"
        )
        if line:
            assert not _is_devanagari_combining(line[0]), f"Line starts with dangling combining mark: {line!r}"


def test_long_english_reply_wraps_and_truncates_without_clutter() -> None:
    raw = (
        "### **Battery Check** ⚡\n"
        "- The LiPo pack is currently at `11.4V` across three cells, "
        "which is well below nominal threshold. Please reconnect the balance charger "
        "and verify MOSFET temperatures before running the motor test sequence again!"
    )
    card = format_reply_card(raw)
    assert card.kind == HudCardKind.REPLY
    assert card.language == "en"
    _assert_card_bounds(card.lines)
    assert len(card.lines) == HUD_MAX_LINES
    joined = " ".join(card.lines)
    assert "#" not in joined
    assert "**" not in joined
    assert "`" not in joined
    assert "⚡" not in joined
    assert card.lines[-1].endswith("…")


@pytest.mark.parametrize(
    "sample",
    [
        "कृपया ESP32 बोर्डवरील GPIO 18 पिन थेट सर्वो मोटरच्या सिग्नल वायरला जोडा आणि ग्राउंड कॉमन ठेवा नाहीतर नियंत्रण अस्थिर होऊ शकते.",
        "आज का मौसम बहुत अच्छा है लेकिन बैटरी का वोल्टेज कम हो रहा है इसलिए कृपया चार्जर कनेक्ट करें और तापमान की जांच तुरंत कर लीजिए।",
        "SupercalifragilisticexpialidociousAndExtremelyLongUnbrokenTokenWithMarathiमात्राकृपयाजपा",
        "Bhai motor driver ka GND aur ESP32 ka GND common connect karo nahi toh PWM signal properly kaam nahi karega.",
    ],
)
def test_multilingual_wrapping_respects_bounds_and_devanagari_clusters(sample: str) -> None:
    card = format_reply_card(sample)
    _assert_card_bounds(card.lines)
    assert len(card.lines) == HUD_MAX_LINES
    assert card.lines[-1].endswith("…")


def test_live_subtitle_card_shows_translation_header() -> None:
    card = format_subtitle_card(
        "पाणी गरम झाले आहे कृपया गॅस बंद करा आणि सेन्सर तपासा",
        source_language="mr",
        target_language="en",
        translated_text="Water is hot, please turn off the gas and check the thermal sensor immediately.",
    )
    assert card.mode == HudMode.LIVE_SUBTITLES
    assert card.kind == HudCardKind.SUBTITLE
    _assert_card_bounds(card.lines)
    assert card.lines[0].startswith("MR->EN")
    assert card.language == "en"


def test_workbench_guide_pins_step_and_advances_via_voice_commands() -> None:
    hub = HudEventHub()
    first = hub.load_guide(
        "ESP32 Wiring",
        [
            "Connect 5V rail to buck output",
            "Tie GND pins together on breadboard",
            "Wire GPIO 18 to servo signal pin",
        ],
    )
    assert hub.mode == HudMode.WORKBENCH_GUIDE
    assert first.step_index == 0
    assert first.step_total == 3
    assert first.lines[0].startswith("1/3")
    _assert_card_bounds(first.lines)

    # Regular replies and non-urgent updates must NOT knock the pinned wiring step off screen.
    assert hub.process_reply("Sure, it is sunny today outside.") is None
    assert hub.process_subtitle("Hello everyone in the room") is None
    assert hub.process_notification("Team chat: lunch at 1pm", priority="BATCH") is None
    assert hub.last_card.step_index == 0

    # Hands-free voice advance (English, Marathi, Hindi)
    r1 = hub.handle_voice_command("next step")
    assert r1 is not None and r1["action"] == "next_step"
    assert r1["card"].step_index == 1
    assert r1["card"].lines[0].startswith("2/3")
    _assert_card_bounds(r1["card"].lines)

    r2 = hub.handle_voice_command("पुढची पायरी")
    assert r2 is not None and r2["action"] == "next_step"
    assert r2["card"].step_index == 2
    assert r2["card"].lines[0].startswith("3/3")
    assert r2["card"].guide_completed is False

    # Advancing past last step clamps cleanly and marks completed
    r3 = hub.handle_voice_command("अगला स्टेप")
    assert r3 is not None and r3["action"] == "next_step"
    assert r3["card"].step_index == 2
    assert r3["card"].guide_completed is True
    assert r3["card"].lines[0].startswith("DONE 3/3")

    # Stepping back works cleanly
    back = hub.handle_voice_command("previous step")
    assert back is not None and back["action"] == "prev_step"
    assert back["card"].step_index == 1
    assert back["card"].guide_completed is False

    # Urgent alert breaks through even Workbench Guide for safety
    urgent = hub.process_notification("Battery overtemp 68C!", priority="URGENT", title="BMS")
    assert urgent is not None
    assert urgent.is_urgent is True
    assert urgent.kind == HudCardKind.ALERT
    _assert_card_bounds(urgent.lines)

    # Clearing alert restores the pinned guide step
    restored = hub.clear_alert()
    assert restored.kind == HudCardKind.GUIDE
    assert restored.step_index == 1


def test_minimal_alert_stays_blank_until_urgent_or_sensor_alert() -> None:
    hub = HudEventHub()
    blank = hub.set_mode(HudMode.MINIMAL_ALERT)
    assert blank.is_blank is True
    assert blank.lines == []

    # Non-urgent traffic must be completely suppressed
    assert hub.process_reply("Good morning! Your schedule is clear today.") is None
    assert hub.process_subtitle("Random background conversation in the lab") is None
    assert hub.process_notification("New email from newsletter", priority="normal") is None
    assert hub.process_notification("Casual chat message", priority="BATCH") is None
    assert hub.process_notification("Filtered OTP dropped", priority="DROPPED") is None
    assert hub.last_card.is_blank is True
    assert hub.last_card.lines == []

    # URGENT Milestone 33 notification breaks through immediately
    alert = hub.process_notification(
        "Demo starts in 5 minutes in Lab 3!",
        title="Rohan",
        priority="URGENT",
    )
    assert alert is not None
    assert alert.is_blank is False
    assert alert.is_urgent is True
    assert alert.kind == HudCardKind.ALERT
    assert "URGENT" in alert.lines[0]
    _assert_card_bounds(alert.lines)

    # Clearing returns to completely blank Minimal Alert
    cleared = hub.clear_alert()
    assert cleared.is_blank is True
    assert cleared.lines == []

    # MQTT sensor threshold alert always breaks through
    sensor_card = hub.process_sensor_alert(
        "Warning: battery temperature exceeded 60 C",
        {"topic": "lab/sensors/batt_temp"},
    )
    assert sensor_card.is_urgent is True
    assert sensor_card.kind == HudCardKind.ALERT
    assert "BATT_TEMP" in sensor_card.lines[0]
    _assert_card_bounds(sensor_card.lines)


def test_voice_command_parser_all_modes_and_urgent_helper() -> None:
    assert parse_hud_voice_command("switch to live subtitles")["mode"] == HudMode.LIVE_SUBTITLES
    assert parse_hud_voice_command("enable workbench guide")["mode"] == HudMode.WORKBENCH_GUIDE
    assert parse_hud_voice_command("minimal alert mode")["mode"] == HudMode.MINIMAL_ALERT
    assert parse_hud_voice_command("next step")["action"] == "next_step"
    assert parse_hud_voice_command("previous step")["action"] == "prev_step"
    assert parse_hud_voice_command("what time is it") is None

    assert is_urgent_notification({"priority": "URGENT", "message": "Call now"}) is True
    assert is_urgent_notification({"priority": "BATCH", "message": "Sticker"}) is False
    assert is_urgent_notification("[URGENT] Smoke sensor triggered") is True
    assert is_urgent_notification("Normal reminder text") is False


def test_ws_hud_auth_streaming_and_minimal_alert_silence(
    tmp_path: Path,
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    class _DummyVoiceAgent:
        async def generate_reply(self, text: str, **_kwargs):
            return SimpleNamespace(
                assistant_text="This is a simulated voice reply pushed directly to the HUD glasses display.",
                detected_language=SimpleNamespace(value="en"),
                language_code="en-IN",
                tool_calls=[],
                confirmation_required=False,
                pending_confirmation=None,
                offline_mode=False,
                error=None,
            )

    cfg = test_settings.model_copy(
        update={
            "jarvis_host": "test",
            "jarvis_db_path": str(tmp_path / "hud.db"),
            "notification_rules_path": str(tmp_path / "notif_rules.json"),
        }
    )
    app = create_app(settings=cfg, voice_agent=_DummyVoiceAgent())

    with TestClient(app) as client:
        # 1. Auth enforcement: missing token rejected with 1008
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/hud") as ws:
                ws.receive_json()

        # 2. Authenticated HUD client receives initial snapshot
        with client.websocket_connect("/ws/hud", headers=auth_headers) as hud_ws:
            snap = hud_ws.receive_json()
            assert snap["type"] == "hud_snapshot"
            assert snap["payload"]["mode"] == "live_subtitles"

            # Ping/pong
            hud_ws.send_json({"type": "ping"})
            assert hud_ws.receive_json()["type"] == "pong"

            # Load workbench guide over REST -> pushed over /ws/hud
            resp = client.post(
                "/api/hud/guide",
                headers=auth_headers,
                json={
                    "title": "Servo",
                    "steps": ["Mount horn", "Connect 5V power", "Flash PWM firmware"],
                },
            )
            assert resp.status_code == 200
            msg = hud_ws.receive_json()
            assert msg["type"] == "hud_card"
            assert msg["payload"]["kind"] == "guide"
            assert msg["payload"]["step_index"] == 0
            _assert_card_bounds(msg["payload"]["lines"])

            # Voice command over /ws/hud advances step hands-free
            hud_ws.send_json({"type": "voice_command", "text": "next step"})
            adv = hud_ws.receive_json()
            assert adv["type"] == "hud_card"
            assert adv["payload"]["step_index"] == 1
            cmd_ack = hud_ws.receive_json()
            assert cmd_ack["type"] == "hud_command_result"
            assert cmd_ack["payload"]["handled"] is True

            # Switch to Minimal Alert via /ws/voice hands-free
            with client.websocket_connect("/ws/voice", headers=auth_headers) as voice_ws:
                voice_ws.send_json({"type": "text", "text": "minimal alert mode", "synthesize_audio": False})
                v_resp = voice_ws.receive_json()
                assert v_resp["hud_command"]["mode"] == "minimal_alert"

                blank_frame = hud_ws.receive_json()
                assert blank_frame["type"] == "hud_card"
                assert blank_frame["payload"]["is_blank"] is True
                assert blank_frame["payload"]["lines"] == []

                # Normal voice reply must NOT emit a HUD card while in Minimal Alert
                voice_ws.send_json({"type": "text", "text": "hello jarvis", "synthesize_audio": False})
                _ = voice_ws.receive_json()

            # Non-urgent push via REST reports delivered=False
            suppressed = client.post(
                "/api/hud/push",
                headers=auth_headers,
                json={"kind": "notification", "text": "Meme in group chat", "priority": "BATCH"},
            )
            assert suppressed.status_code == 200
            assert suppressed.json()["delivered"] is False

            # Urgent notification MUST break through and arrive next (proving nothing non-urgent leaked ahead!)
            urgent = client.post(
                "/api/hud/push",
                headers=auth_headers,
                json={"kind": "notification", "title": "Mom", "text": "Call back urgent!", "priority": "URGENT"},
            )
            assert urgent.status_code == 200
            assert urgent.json()["delivered"] is True

            received = hud_ws.receive_json()
            assert received["type"] == "hud_card"
            assert received["payload"]["is_urgent"] is True
            assert received["payload"]["kind"] == "alert"
            _assert_card_bounds(received["payload"]["lines"])


def test_milestone33_engine_integration_respects_minimal_alert(
    tmp_path: Path,
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    rules_path = tmp_path / "rules.json"
    rules_path.write_text(
        '{"vip_contacts": ["Prof Rao"], "project_keywords": ["PCB"], "muted_apps": []}',
        encoding="utf-8",
    )
    cfg = test_settings.model_copy(
        update={
            "jarvis_host": "test",
            "jarvis_db_path": str(tmp_path / "m33_hud.db"),
            "notification_rules_path": str(rules_path),
        }
    )
    app = create_app(settings=cfg)
    engine: NotificationTriageEngine = app.state.notifications

    with TestClient(app) as client:
        with client.websocket_connect("/ws/hud", headers=auth_headers) as hud_ws:
            _ = hud_ws.receive_json()  # snapshot
            hud_ws.send_json({"type": "set_mode", "mode": "minimal_alert"})
            blank = hud_ws.receive_json()
            assert blank["payload"]["is_blank"] is True

            # BATCH notification -> stays silent
            batch_res = engine.ingest(
                {"app_name": "WhatsApp", "title": "Friends", "short_snippet": "Anyone up for coffee?"}
            )
            assert batch_res["priority"] == "BATCH"

            # URGENT VIP notification -> triggers /ws/hud alert card directly
            urgent_res = engine.ingest(
                {"app_name": "WhatsApp", "title": "Prof Rao", "short_snippet": "Lab inspection in 10 mins"}
            )
            assert urgent_res["priority"] == "URGENT"

            pushed = hud_ws.receive_json()
            assert pushed["type"] == "hud_card"
            assert pushed["payload"]["is_urgent"] is True
            assert pushed["payload"]["source"] == "notification_m33"
            _assert_card_bounds(pushed["payload"]["lines"])


def test_android_hud_adapter_structure_and_ble_stub() -> None:
    required = [
        HUD_DIR / "HudModels.kt",
        HUD_DIR / "HudDisplayAdapter.kt",
        HUD_DIR / "PhoneHudSimulator.kt",
        HUD_DIR / "BleGlassesStub.kt",
        HUD_DIR / "HudWebSocketClient.kt",
    ]
    for path in required:
        assert path.is_file(), f"Missing Android HUD file: {path}"

    sim_kt = (HUD_DIR / "PhoneHudSimulator.kt").read_text(encoding="utf-8")
    assert "HudDisplayAdapter" in sim_kt
    assert "0xFF000000" in sim_kt  # pure black background
    assert "0xFF38BDF8" in sim_kt  # crisp HUD blue
    assert "0xFFFFFFFF" in sim_kt  # crisp white
    assert "scaleX = if (isMirrored) -1f else 1f" in sim_kt  # pepper's ghost reflection toggle

    ble_kt = (HUD_DIR / "BleGlassesStub.kt").read_text(encoding="utf-8")
    assert "HudDisplayAdapter" in ble_kt
    assert "frame.display.text" in ble_kt
    assert "frame.display.show()" in ble_kt
    assert "chunkLuaCommand" in ble_kt
    assert "FRAME_SERVICE_UUID" in ble_kt

    ws_kt = (HUD_DIR / "HudWebSocketClient.kt").read_text(encoding="utf-8")
    assert "Authorization" in ws_kt
    assert "Bearer" in ws_kt
    assert "hud_card" in ws_kt

    gradle = (ANDROID_ROOT / "app/build.gradle.kts").read_text(encoding="utf-8")
    assert "../hud" in gradle

    manifest = (ANDROID_ROOT / "app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    assert "PhoneHudSimulatorActivity" in manifest


def test_wrap_helper_handles_empty_and_header_only() -> None:
    assert wrap_to_hud_lines("") == []
    assert wrap_to_hud_lines("", header="MINIMAL ALERT") == ["MINIMAL ALERT"]
    long_header = wrap_to_hud_lines("Body text line", header="A" * 50)
    _assert_card_bounds(long_header)
    assert long_header[0].endswith("…")
    card = format_urgent_alert_card("[URGENT] Overheat!", title="BMS")
    _assert_card_bounds(card.lines)
    assert card.is_urgent is True
