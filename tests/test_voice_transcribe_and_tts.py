"""Unit tests for Brain /voice/transcribe, Sarvam->Gemini STT fallback, and TTS status reporting."""

from __future__ import annotations

import base64
import io
import wave
from unittest.mock import AsyncMock, patch

import pytest

from brain.config import Settings
from brain.sarvam_stt import STTResult, SarvamSTTError
from brain.voice import (
    SARVAM_MAX_AUDIO_SECONDS,
    get_wav_duration_seconds,
    transcribe_audio_with_meta,
)


def _make_wav(duration_seconds: float, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    frames = int(duration_seconds * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


def test_get_wav_duration_seconds() -> None:
    wav_2s = _make_wav(2.0)
    assert abs(get_wav_duration_seconds(wav_2s) - 2.0) < 0.05
    wav_35s = _make_wav(35.0)
    assert abs(get_wav_duration_seconds(wav_35s) - 35.0) < 0.05
    assert get_wav_duration_seconds(b"not-a-wav") == 0.0


@pytest.mark.asyncio
async def test_short_clip_uses_sarvam_primary() -> None:
    cfg = Settings(SARVAM_API_KEY="sk-test-sarvam", GEMINI_API_KEY="sk-test-gemini")
    fake_sarvam = AsyncMock()
    fake_sarvam.transcribe = AsyncMock(
        return_value=STTResult(transcript="Jarvis, kal morning 7 AM alarm lav", language_code="mr-IN")
    )
    wav_bytes = _make_wav(4.0)
    res, engine, reason = await transcribe_audio_with_meta(
        wav_bytes,
        settings=cfg,
        stt_client=fake_sarvam,
    )
    assert engine == "sarvam"
    assert reason == ""
    assert "alarm" in res.transcript
    fake_sarvam.transcribe.assert_awaited_once()


@pytest.mark.asyncio
async def test_long_clip_routes_directly_to_gemini() -> None:
    cfg = Settings(SARVAM_API_KEY="sk-test-sarvam", GEMINI_API_KEY="sk-test-gemini")
    fake_sarvam = AsyncMock()
    fake_sarvam.transcribe = AsyncMock()
    long_wav = _make_wav(SARVAM_MAX_AUDIO_SECONDS + 5.0)

    with patch(
        "brain.voice.transcribe_with_gemini_audio",
        new=AsyncMock(return_value=STTResult(transcript="Long mixed English Marathi message", language_code="en-IN")),
    ) as mock_gemini:
        res, engine, reason = await transcribe_audio_with_meta(
            long_wav,
            settings=cfg,
            stt_client=fake_sarvam,
        )
    assert engine == "gemini"
    assert "exceeds Sarvam" in reason
    assert "Long mixed" in res.transcript
    fake_sarvam.transcribe.assert_not_awaited()
    mock_gemini.assert_awaited_once()


@pytest.mark.asyncio
async def test_sarvam_failure_falls_back_to_gemini() -> None:
    cfg = Settings(SARVAM_API_KEY="sk-test-sarvam", GEMINI_API_KEY="sk-test-gemini")
    fake_sarvam = AsyncMock()
    fake_sarvam.transcribe = AsyncMock(side_effect=SarvamSTTError("HTTP 402 credits exhausted"))
    short_wav = _make_wav(3.0)

    with patch(
        "brain.voice.transcribe_with_gemini_audio",
        new=AsyncMock(return_value=STTResult(transcript="Gemini rescued transcript", language_code="hi-IN")),
    ) as mock_gemini:
        res, engine, reason = await transcribe_audio_with_meta(
            short_wav,
            settings=cfg,
            stt_client=fake_sarvam,
        )
    assert engine == "gemini"
    assert "402" in reason
    assert res.transcript == "Gemini rescued transcript"
    mock_gemini.assert_awaited_once()


def test_voice_transcribe_endpoint_accepts_json_and_multipart() -> None:
    from fastapi.testclient import TestClient
    from brain.server import create_app

    cfg = Settings(
        JARVIS_AUTH_TOKEN="test-token-123",
        SARVAM_API_KEY="sk-sarvam",
        GEMINI_API_KEY="sk-gemini",
    )
    app = create_app(settings=cfg)
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token-123"}
    wav_bytes = _make_wav(1.5)

    with patch(
        "brain.server.transcribe_audio_with_meta",
        new=AsyncMock(return_value=(STTResult(transcript="Hello Jarvis", language_code="en-IN"), "sarvam", "")),
    ):
        # Multipart upload
        r1 = client.post(
            "/voice/transcribe",
            headers=headers,
            files={"file": ("cmd.wav", wav_bytes, "audio/wav")},
        )
        assert r1.status_code == 200
        j1 = r1.json()
        assert j1["transcript"] == "Hello Jarvis"
        assert j1["engine_used"] == "sarvam"

        # JSON base64 upload
        r2 = client.post(
            "/voice/transcribe",
            headers=headers,
            json={"audio_base64": base64.b64encode(wav_bytes).decode("ascii")},
        )
        assert r2.status_code == 200
        assert r2.json()["transcript"] == "Hello Jarvis"
