"""Tests for Sarvam AI Saaras V4 STT and Bulbul V4 Flash TTS clients."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from brain.config import Settings
from brain.sarvam_stt import SarvamSTTClient, SarvamSTTError
from brain.sarvam_tts import SarvamTTSClient, SarvamTTSError
from shared.protocol import LanguageCode


async def test_sarvam_stt_sends_saaras_v4_codemix(test_settings: Settings) -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["key"] = request.headers.get("api-subscription-key")
        captured["body"] = request.content.decode("latin1")
        return httpx.Response(200, json={"transcript": "Bhai chrome kholo", "language_code": "hi-IN"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        stt = SarvamSTTClient(test_settings, http_client=http_client)
        res = await stt.transcribe(b"RIFFfakewav", keyterms=["JARVIS", "Chrome"])

    assert captured["url"] == "https://api.sarvam.ai/speech-to-text"
    assert captured["key"] == "test-sarvam-key"
    assert "saaras:v4" in captured["body"]
    assert "codemix" in captured["body"]
    assert res.transcript == "Bhai chrome kholo"
    assert res.language_code == "hi-IN"


async def test_sarvam_stt_fails_without_api_key(tmp_path) -> None:
    cfg = Settings(SARVAM_API_KEY="", JARVIS_DB_PATH=str(tmp_path / "x.db"))
    stt = SarvamSTTClient(cfg)
    with pytest.raises(SarvamSTTError, match="SARVAM_API_KEY"):
        await stt.transcribe(b"RIFFdata")


async def test_sarvam_tts_sends_bulbul_v4_flash_and_strips_markdown(test_settings: Settings) -> None:
    fake_wav = b"RIFF1234WAVE"
    fake_b64 = base64.b64encode(fake_wav).decode("ascii")
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["key"] = request.headers.get("api-subscription-key")
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"audios": [fake_b64]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        tts = SarvamTTSClient(test_settings, http_client=http_client)
        res = await tts.synthesize("**Chrome** `khol` diya!", language=LanguageCode.HINGLISH)

    assert captured["url"] == "https://api.sarvam.ai/text-to-speech"
    assert captured["key"] == "test-sarvam-key"
    assert captured["payload"]["model"] == "bulbul:v4-flash"
    assert captured["payload"]["language_code"] == "hi-IN"
    assert captured["payload"]["text"] == "Chrome khol diya!"
    assert res.audio_bytes == fake_wav


async def test_sarvam_tts_rejects_en_us(test_settings: Settings) -> None:
    tts = SarvamTTSClient(test_settings)
    with pytest.raises(SarvamTTSError, match="en-US"):
        await tts.synthesize("Hello", language="en-US")
