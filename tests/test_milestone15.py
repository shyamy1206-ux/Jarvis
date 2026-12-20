"""Milestone 15 tests: full-duplex barge-in, 0.2s threshold, CANCEL_AUDIO, echo guard, and Gemini Live."""

from __future__ import annotations

import asyncio
import struct
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from brain.config import Settings
from brain.live_session import (
    CANCEL_AUDIO_SIGNAL,
    LiveSessionController,
    create_gemini_live_client,
    run_gemini_live_bridge,
)
from pc_agent.audio_duplex import CancellablePlayback, EchoGuard


def _pcm_chunk(amplitude: int, duration_ms: int, sample_rate: int = 16000) -> bytes:
    samples = int(sample_rate * (duration_ms / 1000.0))
    return struct.pack(f"<{samples}h", *([amplitude] * samples))


async def test_short_noise_spike_does_not_cancel_playback() -> None:
    signals: list[dict] = []

    async def on_cancel(evt: dict) -> None:
        signals.append(evt)

    ctrl = LiveSessionController(min_speech_seconds=0.2, rms_threshold=700.0, on_cancel_audio=on_cancel)
    ctrl.is_speaking = True

    # 80ms loud cough/click (< 0.2s) followed by silence
    spike = _pcm_chunk(amplitude=5000, duration_ms=80)
    silence = _pcm_chunk(amplitude=0, duration_ms=100)

    assert await ctrl.feed_mic_pcm(spike) is False
    assert await ctrl.feed_mic_pcm(silence) is False
    # Another isolated 80ms spike still resets because silence intervened
    assert await ctrl.feed_mic_pcm(spike) is False
    assert signals == []
    assert ctrl.is_speaking is True


async def test_sustained_speech_triggers_cancel_audio_aborts_stream_and_preserves_context() -> None:
    signals: list[dict] = []
    playback = CancellablePlayback()

    async def on_cancel(evt: dict) -> None:
        signals.append(evt)
        playback.cancel()

    ctrl = LiveSessionController(min_speech_seconds=0.2, rms_threshold=700.0, on_cancel_audio=on_cancel)
    playback.start()

    spoken_chunks: list[str] = []

    async def long_stream():
        for part in ("Sure, here is ", "a long explanation ", "that gets cut off ", "before finishing."):
            yield part
            await asyncio.sleep(0.05)

    turn_task = asyncio.create_task(
        ctrl.run_local_barge_in_turn(
            user_text="Explain quantum computing",
            chunk_stream=long_stream(),
            on_speak_chunk=lambda c: _append_async(spoken_chunks, c),
        )
    )

    # Wait until first chunk has begun speaking
    await asyncio.sleep(0.02)
    assert ctrl.is_speaking is True

    # Feed 250ms of sustained user speech (>= 0.2s threshold)
    loud_100 = _pcm_chunk(amplitude=4000, duration_ms=100)
    assert await ctrl.feed_mic_pcm(loud_100) is False
    assert await ctrl.feed_mic_pcm(loud_100) is True  # Reaches 0.2s -> barge-in!

    first_res = await turn_task
    assert first_res["interrupted"] is True
    assert playback.is_cancelled is True
    assert len(signals) == 1
    assert signals[0]["type"] == CANCEL_AUDIO_SIGNAL
    # Partial spoken context MUST be preserved in history
    assert any(h.role == "assistant" and h.interrupted and "Sure, here is" in h.text for h in ctrl.history)

    # Follow-up command after barge-in runs cleanly
    async def short_stream():
        yield "Got it, stopping that and telling the time."

    second_res = await ctrl.run_local_barge_in_turn(
        user_text="Actually just tell me the time",
        chunk_stream=short_stream(),
    )
    assert second_res["interrupted"] is False
    assert "telling the time" in second_res["text"]


async def _append_async(target: list[str], item: str) -> None:
    target.append(item)


def test_echo_guard_suppresses_speaker_bleed_and_allows_headset_mode() -> None:
    guard = EchoGuard(enabled=True, headset_mode=False, base_rms_threshold=700.0, echo_gain=0.75)
    speaker_audio = _pcm_chunk(amplitude=3000, duration_ms=100)
    guard.update_speaker_playback(speaker_audio)

    # Moderate echo bleed (2000 RMS) is suppressed because threshold rose to 700 + 0.75*3000 = 2950
    bleed = _pcm_chunk(amplitude=2000, duration_ms=100)
    assert guard.is_likely_self_echo(bleed) is True

    # Loud intentional user voice (4500 RMS) breaks through
    loud_user = _pcm_chunk(amplitude=4500, duration_ms=100)
    assert guard.is_likely_self_echo(loud_user) is False

    # Headset mode disables echo inflation completely
    guard.headset_mode = True
    assert guard.effective_threshold() == 700.0
    assert guard.is_likely_self_echo(bleed) is False


async def test_gemini_live_client_pins_v1beta_and_connects(tmp_path: Path) -> None:
    captured = {}

    class _FakeLiveSession:
        async def send(self, input, end_of_turn=False):
            captured["sent_mime"] = input["mime_type"]
            captured["end_of_turn"] = end_of_turn

        async def receive(self):
            yield {"data": b"audio"}

    class _FakeLive:
        @asynccontextmanager
        async def connect(self, model, config):
            captured["model"] = model
            captured["config"] = config
            yield _FakeLiveSession()

    class _FakeClient:
        def __init__(self, api_key, http_options):
            captured["api_key"] = api_key
            captured["http_options"] = http_options
            self.aio = SimpleNamespace(live=_FakeLive())

    fake_genai = SimpleNamespace(Client=_FakeClient)
    cfg = Settings(GEMINI_API_KEY="test-live-key", JARVIS_DB_PATH=str(tmp_path / "live.db"))
    client = create_gemini_live_client(cfg, genai_module=fake_genai)
    assert captured["http_options"] == {"api_version": "v1beta"}

    res = await run_gemini_live_bridge(
        settings=cfg,
        genai_client=client,
        initial_audio_pcm=_pcm_chunk(1000, 100),
    )
    assert res["mode"] == "gemini_live"
    assert res["received_chunks"] == 1
    assert captured["sent_mime"] == "audio/pcm;rate=16000"
