"""Milestone 5 tests: ESP32-S3 wristband firmware structure and raw 16kHz PCM /ws/voice streaming."""

from __future__ import annotations

import base64
import io
import json
import re
import wave
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.llm import VoiceLLMAgent
from brain.sarvam_stt import SarvamSTTClient
from brain.sarvam_tts import SarvamTTSClient
from brain.server import create_app
from brain.voice import ensure_wav_bytes

FW_ROOT = Path(__file__).resolve().parent.parent / "wristband_firmware"


class _FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)

    def generate_content(self, **_kwargs):
        return self._responses.pop(0)


class _FakeGenAIClient:
    def __init__(self, responses):
        self.models = _FakeModels(responses)


def test_ensure_wav_bytes_wraps_raw_pcm16_and_preserves_wav() -> None:
    raw_pcm = b"\x00\x00" * 1600  # 0.1s at 16kHz mono
    wrapped = ensure_wav_bytes(raw_pcm, sample_rate=16000, channels=1)
    assert wrapped[:4] == b"RIFF"
    with wave.open(io.BytesIO(wrapped), "rb") as wf:
        assert wf.getframerate() == 16000
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getnframes() == 1600

    # Passing already-valid WAV should return it unchanged
    assert ensure_wav_bytes(wrapped) == wrapped


def test_ws_voice_wristband_accepts_raw_pcm_and_returns_16khz_wav(
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    captured: dict = {}

    def stt_handler(request: httpx.Request) -> httpx.Response:
        # Ensure server wrapped raw PCM16 binary frame into valid RIFF/WAVE header
        captured["stt_has_riff"] = b"RIFF" in request.content and b"WAVE" in request.content
        return httpx.Response(200, json={"transcript": "Hello Jarvis", "language_code": "en-IN"})

    fake_wav_16k = ensure_wav_bytes(b"\x01\x00" * 800, sample_rate=16000, channels=1)
    fake_b64 = base64.b64encode(fake_wav_16k).decode("ascii")

    def tts_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        captured["tts_sample_rate"] = payload["speech_sample_rate"]
        captured["tts_codec"] = payload["output_audio_codec"]
        return httpx.Response(200, json={"audios": [fake_b64]})

    stt = SarvamSTTClient(test_settings, http_client=httpx.AsyncClient(transport=httpx.MockTransport(stt_handler)))
    tts = SarvamTTSClient(test_settings, http_client=httpx.AsyncClient(transport=httpx.MockTransport(tts_handler)))
    agent = VoiceLLMAgent(
        settings=test_settings,
        genai_client=_FakeGenAIClient([SimpleNamespace(function_calls=[], text="Hello from Brain.")]),
    )
    app = create_app(settings=test_settings, stt_client=stt, tts_client=tts, voice_agent=agent)

    raw_pcm = b"\x00\x00" * 3200  # 0.2s raw 16kHz mono PCM16 (no RIFF header)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/voice?client=wristband", headers=auth_headers) as ws:
            ws.send_bytes(raw_pcm)
            resp = ws.receive_json()

    assert captured["stt_has_riff"] is True
    assert captured["tts_sample_rate"] == 16000
    assert captured["tts_codec"] == "wav"
    assert resp["type"] == "voice_response"
    assert resp["transcript"] == "Hello Jarvis"
    assert resp["audio_sample_rate"] == 16000
    assert resp["audio_codec"] == "wav"
    assert base64.b64decode(resp["audio_base64"]) == fake_wav_16k


def test_wristband_firmware_config_pins_and_architecture() -> None:
    pio_ini = (FW_ROOT / "platformio.ini").read_text(encoding="utf-8")
    assert "seeed_xiao_esp32s3" in pio_ini
    assert "BOARD_HAS_PSRAM" in pio_ini
    assert "links2004/WebSockets@2.6.1" in pio_ini
    assert "bblanchon/ArduinoJson@7.2.1" in pio_ini

    cfg_h = (FW_ROOT / "include/config.h.example").read_text(encoding="utf-8")
    pin_matches = re.findall(r"#define\s+(PIN_\w+)\s+(\d+)", cfg_h)
    pin_map = {name: int(num) for name, num in pin_matches}
    assert len(pin_map) == 10
    # Every GPIO assignment must be unique (zero pin conflicts)
    assert len(set(pin_map.values())) == len(pin_map)
    # PTT button uses RTC-capable GPIO 1 (D0)
    assert pin_map["PIN_PTT_BUTTON"] == 1
    assert pin_map["PIN_ONBOARD_LED"] == 21

    main_cpp = (FW_ROOT / "src/main.cpp").read_text(encoding="utf-8")
    assert "xTaskCreatePinnedToCore(networkTask" in main_cpp
    assert "xTaskCreatePinnedToCore(audioTask" in main_cpp
    assert "MALLOC_CAP_SPIRAM" in main_cpp
    assert "I2S_NUM_0" in main_cpp and "I2S_NUM_1" in main_cpp
    assert "esp_sleep_enable_ext0_wakeup" in main_cpp
    assert "esp_deep_sleep_start" in main_cpp
    assert "hapticRecordStart" in main_cpp
    assert "hapticReplyStart" in main_cpp
    assert "hapticError" in main_cpp
