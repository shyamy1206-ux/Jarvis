"""Milestone 31 tests: Expressive local Indian-language TTS, chunking, caching, consent gate, and dashboard picker."""

from __future__ import annotations

import asyncio
import io
import time
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.expressive_tts import (
    COMMON_SHORT_PHRASES,
    ExpressiveTTSEngine,
    IndicF5Backend,
    IndicParlerBackend,
    LRUAudioCache,
    VoiceCloneConsentError,
    concat_wav_chunks,
    select_tone_caption,
    split_into_sentence_chunks,
)
from brain.sarvam_tts import TTSResult
from brain.server import create_app


def _make_dummy_wav(duration_s: float = 0.05, sample_rate: int = 16000) -> bytes:
    """Create a tiny valid RIFF/WAVE PCM16 clip for mocked TTS backends."""
    n_frames = max(1, int(duration_s * sample_rate))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x01\x00" * n_frames)
    return buf.getvalue()


def test_long_marathi_hindi_english_text_splits_into_clean_chunks() -> None:
    # English: 5 sentences -> max 2 sentences per chunk -> 3 chunks
    en_text = (
        "Dr. Sharma checked the sensor board today. "
        "The voltage reading is 3.3 volts. "
        "All connections look clean and stable! "
        "Next we will test the wireless relay. "
        "Are you ready to run the demo?"
    )
    en_chunks = split_into_sentence_chunks(en_text, max_sentences_per_chunk=2, max_chars_per_chunk=220)
    assert len(en_chunks) == 3
    # Abbreviation and decimal must NOT cause premature splits
    assert "Dr. Sharma" in en_chunks[0]
    assert "3.3 volts" in en_chunks[0]
    assert all(len(c) <= 220 for c in en_chunks)

    # Marathi (Devanagari danda + question mark)
    mr_text = (
        "आज हवामान खूप छान आहे। "
        "आपण प्रोजेक्ट डेमोची तयारी पूर्ण करूया। "
        "तुमचा पीसी सध्या ऑनलाइन आहे? "
        "सर्व सेन्सर्स व्यवस्थित काम करत आहेत! "
        "चला पुढे जाऊया।"
    )
    mr_chunks = split_into_sentence_chunks(mr_text, max_sentences_per_chunk=2, max_chars_per_chunk=220)
    assert len(mr_chunks) == 3
    assert "आज हवामान खूप छान आहे।" in mr_chunks[0]
    assert "तुमचा पीसी सध्या ऑनलाइन आहे?" in mr_chunks[1]

    # Hindi (Devanagari danda without trailing spaces still splits cleanly)
    hi_text = (
        "आपका सिस्टम अभी ऑनलाइन है।सभी सेंसर सामान्य हैं।"
        "क्या मैं रिपोर्ट तैयार करूँ?हम पाँच मिनट में शुरू करेंगे।धन्यवाद!"
    )
    hi_chunks = split_into_sentence_chunks(hi_text, max_sentences_per_chunk=2, max_chars_per_chunk=220)
    assert len(hi_chunks) == 3
    assert all(len(c) <= 220 for c in hi_chunks)

    # Overly long single sentence splits cleanly on clause/word boundaries
    long_sentence = "The telemetry module logged readings, " + ", ".join(
        f"channel {i} is nominal" for i in range(18)
    ) + "."
    long_chunks = split_into_sentence_chunks(long_sentence, max_sentences_per_chunk=2, max_chars_per_chunk=120)
    assert len(long_chunks) >= 3
    assert all(len(c) <= 120 for c in long_chunks)


def test_persona_and_alert_moods_select_matching_tone_caption() -> None:
    p_study, cap_study = select_tone_caption(persona_mode="study_buddy")
    assert p_study == "calm"
    assert "calm" in cap_study.lower() and "warm" in cap_study.lower()

    p_demo, cap_demo = select_tone_caption(persona_mode="demo_mode")
    assert p_demo == "formal"
    assert "crisp" in cap_demo.lower() and "confident" in cap_demo.lower()

    p_alert, cap_alert = select_tone_caption(persona_mode="study_buddy", is_alert=True)
    assert p_alert == "alert"
    assert "urgent" in cap_alert.lower() and "clear" in cap_alert.lower()

    p_hw_mood, cap_hw_mood = select_tone_caption(mood="hardware_alert")
    assert p_hw_mood == "alert"
    assert "urgent" in cap_hw_mood.lower()

    p_energetic, cap_energetic = select_tone_caption(preset="energetic", persona_mode="demo_mode")
    assert p_energetic == "energetic"
    assert "energetic" in cap_energetic.lower()


@pytest.mark.asyncio
async def test_lru_cache_hits_instantly_and_skips_resynthesis(test_settings: Settings) -> None:
    calls: list[tuple[str, str]] = []
    dummy_wav = _make_dummy_wav(0.05)

    def _mock_parler(chunk: str, caption: str) -> tuple[bytes, int]:
        calls.append((chunk, caption))
        return dummy_wav, 16000

    parler = IndicParlerBackend(synth_fn=_mock_parler, free_vram_fn=lambda: 4096)
    cfg = test_settings.model_copy(update={"expressive_tts_backend": "indic_parler"})
    engine = ExpressiveTTSEngine(cfg, indic_parler=parler, cache=LRUAudioCache(max_entries=16))

    for phrase in COMMON_SHORT_PHRASES:
        first = await engine.synthesize(phrase, language_code="mr-IN", persona_mode="study_buddy")
        assert first.cached is False
        assert first.backend_used == "indic_parler"
        assert first.audio_bytes[:4] == b"RIFF"

        t0 = time.perf_counter()
        second = await engine.synthesize(phrase, language_code="mr-IN", persona_mode="study_buddy")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert second.cached is True
        assert second.audio_bytes == first.audio_bytes
        assert elapsed_ms < 50.0

    # Each of the 4 common phrases was synthesized strictly once
    assert len(calls) == len(COMMON_SHORT_PHRASES)
    assert engine.cache.stats()["hits"] == len(COMMON_SHORT_PHRASES)


@pytest.mark.asyncio
async def test_indic_parler_chunks_multisentence_and_concatenates_wav(test_settings: Settings) -> None:
    seen_chunks: list[str] = []
    seen_captions: list[str] = []
    sample_wav = _make_dummy_wav(0.04, sample_rate=16000)

    def _mock_parler(chunk: str, caption: str) -> tuple[bytes, int]:
        seen_chunks.append(chunk)
        seen_captions.append(caption)
        return sample_wav, 16000

    parler = IndicParlerBackend(synth_fn=_mock_parler, free_vram_fn=lambda: 4096)
    cfg = test_settings.model_copy(update={"expressive_tts_backend": "indic_parler"})
    engine = ExpressiveTTSEngine(cfg, indic_parler=parler)

    text = "पहिलं वाक्य आहे। दुसरं वाक्य आहे। तिसरं वाक्य आहे।"
    res = await engine.synthesize(text, language_code="mr-IN", persona_mode="demo_mode")
    assert len(seen_chunks) == 2
    assert res.chunks == seen_chunks
    assert all("crisp" in c.lower() and "confident" in c.lower() for c in seen_captions)
    assert res.audio_bytes[:4] == b"RIFF"

    # Merged WAV should be longer than a single chunk because of both chunks + pause
    assert len(res.audio_bytes) > len(sample_wav) * 2
    merged_direct, sr = concat_wav_chunks([sample_wav, sample_wav], pause_ms=100)
    assert sr == 16000 and len(merged_direct) > len(sample_wav) * 2


@pytest.mark.asyncio
async def test_indicf5_refuses_to_load_without_explicit_consent(tmp_path: Path, test_settings: Settings) -> None:
    clip = tmp_path / "ref_voice.wav"
    clip.write_bytes(_make_dummy_wav(6.0, sample_rate=16000))

    # 1. Direct backend check: consent False blocks both load() and synthesize_chunk()
    blocked_backend = IndicF5Backend(
        ref_audio_path=str(clip),
        ref_text="Namaskar, mi demo boltoy.",
        consent_confirmed=False,
    )
    with pytest.raises(VoiceCloneConsentError):
        blocked_backend.load()
    with pytest.raises(VoiceCloneConsentError):
        blocked_backend.synthesize_chunk("Hello world")

    # 2. Through engine: must raise VoiceCloneConsentError (never silently fall back)
    cfg_blocked = test_settings.model_copy(
        update={
            "expressive_tts_backend": "indicf5",
            "indicf5_ref_audio_path": str(clip),
            "indicf5_ref_text": "Namaskar, mi demo boltoy.",
            "voice_clone_consent_confirmed": False,
        }
    )
    edge_called = False

    async def _edge_stub(_t: str, _v: str) -> bytes:
        nonlocal edge_called
        edge_called = True
        return b"ID3-fake-mp3"

    engine_blocked = ExpressiveTTSEngine(cfg_blocked, edge_synth_fn=_edge_stub)
    with pytest.raises(VoiceCloneConsentError):
        await engine_blocked.synthesize("Thamb", language_code="mr-IN")
    assert edge_called is False

    # 3. With explicit VOICE_CLONE_CONSENT_CONFIRMED=true, mocked IndicF5 succeeds
    synth_calls: list[tuple[str, str, str]] = []
    dummy_wav = _make_dummy_wav(0.05)

    def _mock_f5(text: str, ref_path: str, ref_text: str) -> tuple[bytes, int]:
        synth_calls.append((text, ref_path, ref_text))
        return dummy_wav, 16000

    allowed_backend = IndicF5Backend(
        ref_audio_path=str(clip),
        ref_text="Namaskar, mi demo boltoy.",
        consent_confirmed=True,
        synth_fn=_mock_f5,
    )
    cfg_allowed = cfg_blocked.model_copy(update={"voice_clone_consent_confirmed": True})
    engine_allowed = ExpressiveTTSEngine(cfg_allowed, indicf5=allowed_backend)
    res = await engine_allowed.synthesize("PC online", language_code="en-IN")
    assert res.backend_used == "indicf5"
    assert res.audio_bytes == dummy_wav
    assert len(synth_calls) == 1
    assert synth_calls[0][1] == str(clip)


@pytest.mark.asyncio
async def test_fallback_to_edge_tts_and_sarvam_on_low_vram_and_timeout(test_settings: Settings) -> None:
    # A. Tight GPU memory -> automatic fallback to edge-tts
    low_vram_parler = IndicParlerBackend(
        min_free_vram_mb=1024,
        synth_fn=lambda _t, _c: (_make_dummy_wav(0.05), 16000),
        free_vram_fn=lambda: 256,
    )

    async def _edge_ok(_t: str, _v: str) -> bytes:
        return b"ID3-edge-fallback"

    cfg = test_settings.model_copy(update={"expressive_tts_backend": "indic_parler"})
    engine_vram = ExpressiveTTSEngine(cfg, indic_parler=low_vram_parler, edge_synth_fn=_edge_ok)
    res_vram = await engine_vram.synthesize("Got it", language_code="en-IN")
    assert res_vram.fallback_used is True
    assert res_vram.backend_used == "edge_tts"
    assert "VRAM" in res_vram.fallback_reason
    assert res_vram.audio_bytes == b"ID3-edge-fallback"

    # B. Timeout + edge-tts failure -> automatic fallback to Sarvam
    def _slow_parler(_t: str, _c: str) -> tuple[bytes, int]:
        time.sleep(0.5)
        return _make_dummy_wav(0.05), 16000

    async def _edge_fail(_t: str, _v: str) -> bytes:
        raise RuntimeError("offline")

    class _FakeSarvam:
        async def synthesize(self, _text: str, language: str = "en-IN") -> TTSResult:
            return TTSResult(
                audio_base64="",
                audio_bytes=_make_dummy_wav(0.05),
                codec="wav",
                language_code=language,
                sample_rate=22050,
            )

    slow_parler = IndicParlerBackend(synth_fn=_slow_parler, free_vram_fn=lambda: 4096)
    engine_to = ExpressiveTTSEngine(
        cfg.model_copy(update={"expressive_tts_timeout_seconds": 0.1}),
        indic_parler=slow_parler,
        edge_synth_fn=_edge_fail,
        sarvam_tts_client=_FakeSarvam(),  # type: ignore[arg-type]
    )
    res_to = await engine_to.synthesize("PC online", language_code="en-IN", timeout_seconds=0.05)
    assert res_to.fallback_used is True
    assert res_to.backend_used == "sarvam"
    assert "timed out" in res_to.fallback_reason


def test_dashboard_voice_preset_picker_and_expressive_api(
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    parler = IndicParlerBackend(
        synth_fn=lambda _t, _c: (_make_dummy_wav(0.04), 16000),
        free_vram_fn=lambda: 4096,
    )
    cfg = test_settings.model_copy(
        update={
            "jarvis_host": "test",
            "expressive_tts_backend": "indic_parler",
        }
    )
    engine = ExpressiveTTSEngine(cfg, db_path=cfg.jarvis_db_path, indic_parler=parler)
    app = create_app(settings=cfg, expressive_tts=engine)

    with TestClient(app) as client:
        # Dashboard HTML contains the 4 voice preset options
        page = client.get("/dashboard")
        assert page.status_code == 200
        assert 'id="voicePresetSelect"' in page.text
        for label in ("Calm", "Energetic", "Formal", "Alert"):
            assert label in page.text

        # Default preset and state endpoint
        assert client.get("/api/dashboard/voice-preset").json()["active"] == "calm"
        assert client.get("/api/dashboard/state").json()["voice_preset"] == "calm"

        # Switching preset updates API, dashboard state, and WebSocket clients
        with client.websocket_connect("/ws/dashboard") as ws:
            _ = ws.receive_json()  # initial snapshot
            r = client.post("/api/dashboard/voice-preset", json={"preset": "energetic"})
            assert r.status_code == 200
            assert r.json()["preset"] == "energetic"
            evt = ws.receive_json()
            assert evt["type"] == "voice_preset"
            assert evt["payload"]["preset"] == "energetic"

        assert client.get("/api/dashboard/state").json()["voice_preset"] == "energetic"

        bad = client.post("/api/dashboard/voice-preset", json={"preset": "robot_demon"})
        assert bad.status_code == 400

        # /voice/expressive-tts uses active preset and caches short phrase
        resp1 = client.post(
            "/voice/expressive-tts",
            headers=auth_headers,
            json={"text": "Got it", "language": "en-IN"},
        )
        assert resp1.status_code == 200
        body1 = resp1.json()
        assert body1["preset"] == "energetic"
        assert body1["backend_used"] == "indic_parler"
        assert body1["cached"] is False

        resp2 = client.post(
            "/voice/expressive-tts",
            headers=auth_headers,
            json={"text": "Got it", "language": "en-IN"},
        )
        assert resp2.status_code == 200
        assert resp2.json()["cached"] is True

        # Alert override selects urgent tone caption
        resp_alert = client.post(
            "/voice/expressive-tts",
            headers=auth_headers,
            json={"text": "Temperature high!", "language": "en-IN", "is_alert": True},
        )
        assert resp_alert.status_code == 200
        assert resp_alert.json()["preset"] == "alert"
        assert "urgent" in resp_alert.json()["caption"].lower()
