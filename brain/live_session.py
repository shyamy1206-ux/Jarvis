"""Milestone 15: Full-duplex interruptible voice conversation ("barge-in") engine."""

from __future__ import annotations

import asyncio
import logging
import math
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from brain.config import Settings, get_settings

logger = logging.getLogger(__name__)

CANCEL_AUDIO_SIGNAL = "CANCEL_AUDIO"


def _pcm16_rms(pcm_bytes: bytes) -> float:
    count = len(pcm_bytes) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
    return math.sqrt(sum(s * s for s in samples) / count)


class SustainedSpeechDetector:
    """Requires sustained speech (>= 0.2s default) before triggering barge-in.

    Short coughs, keyboard clicks, or transient spikes reset the timer and do
    NOT falsely interrupt JARVIS while speaking.
    """

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        min_speech_seconds: float = 0.2,
        rms_threshold: float = 700.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.min_speech_seconds = min_speech_seconds
        self.rms_threshold = rms_threshold
        self._active_speech_s = 0.0

    def reset(self) -> None:
        self._active_speech_s = 0.0

    def feed(self, pcm_bytes: bytes, *, dynamic_threshold: float | None = None) -> bool:
        """Feed one PCM16 chunk; returns True once sustained speech reaches threshold."""
        if not pcm_bytes:
            return False
        duration_s = (len(pcm_bytes) / 2) / self.sample_rate
        threshold = self.rms_threshold if dynamic_threshold is None else dynamic_threshold
        rms = _pcm16_rms(pcm_bytes)
        if rms >= threshold:
            self._active_speech_s += duration_s
            if self._active_speech_s >= self.min_speech_seconds:
                self._active_speech_s = 0.0
                return True
        else:
            # Reset immediately on silence so isolated clicks never accumulate into a false stop
            self._active_speech_s = 0.0
        return False


@dataclass
class LiveTurnRecord:
    """Tracks spoken output and whether the assistant was interrupted mid-sentence."""

    role: str
    text: str
    interrupted: bool = False


class LiveSessionController:
    """Manages interruptible LLM/TTS streaming with CANCEL_AUDIO and preserved partial context."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        min_speech_seconds: float = 0.2,
        rms_threshold: float = 700.0,
        on_cancel_audio: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.detector = SustainedSpeechDetector(
            sample_rate=16000,
            min_speech_seconds=min_speech_seconds,
            rms_threshold=rms_threshold,
        )
        self._on_cancel_audio = on_cancel_audio
        self._active_task: asyncio.Task[Any] | None = None
        self.is_speaking: bool = False
        self.partial_spoken_text: str = ""
        self.history: list[LiveTurnRecord] = field(default_factory=list)  # type: ignore[assignment]
        self.history = []
        self.interruption_count: int = 0

    async def emit_cancel_audio(self, reason: str = "user_barge_in") -> None:
        """Broadcast CANCEL_AUDIO immediately to stop playback on PC/Android/wristband."""
        if self._on_cancel_audio is not None:
            await self._on_cancel_audio({"type": CANCEL_AUDIO_SIGNAL, "reason": reason})

    async def trigger_barge_in(self, reason: str = "sustained_speech") -> bool:
        """Immediately stop playback, abort active LLM/TTS task, and save partial context."""
        if not self.is_speaking and (self._active_task is None or self._active_task.done()):
            return False

        self.interruption_count += 1
        self.is_speaking = False
        partial = self.partial_spoken_text.strip()
        if partial:
            self.history.append(LiveTurnRecord(role="assistant", text=partial, interrupted=True))
        self.partial_spoken_text = ""

        # 1. Stop speaker playback immediately
        await self.emit_cancel_audio(reason=reason)

        # 2. Cancel in-flight LLM text stream and TTS generator
        task = self._active_task
        self._active_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        logger.info("Barge-in triggered (%s); saved partial context (%d chars).", reason, len(partial))
        return True

    async def feed_mic_pcm(
        self,
        pcm_bytes: bytes,
        *,
        dynamic_threshold: float | None = None,
    ) -> bool:
        """Feed live mic PCM16 audio; returns True if a barge-in interruption fired."""
        if not self.is_speaking:
            self.detector.reset()
            return False
        if self.detector.feed(pcm_bytes, dynamic_threshold=dynamic_threshold):
            return await self.trigger_barge_in(reason="sustained_user_speech")
        return False

    async def run_local_barge_in_turn(
        self,
        *,
        user_text: str,
        chunk_stream: AsyncIterator[str],
        on_speak_chunk: Callable[[str], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Run one interruptible local turn (Ollama/Sarvam/edge-tts) yielding text/audio chunks."""
        self.history.append(LiveTurnRecord(role="user", text=user_text, interrupted=False))
        self.partial_spoken_text = ""
        self.is_speaking = True
        self.detector.reset()

        collected: list[str] = []

        async def _stream_worker() -> None:
            async for chunk in chunk_stream:
                collected.append(chunk)
                self.partial_spoken_text = "".join(collected)
                if on_speak_chunk is not None:
                    await on_speak_chunk(chunk)

        self._active_task = asyncio.create_task(_stream_worker())
        try:
            await self._active_task
            final_text = "".join(collected).strip()
            if final_text:
                self.history.append(LiveTurnRecord(role="assistant", text=final_text, interrupted=False))
            self.is_speaking = False
            self.partial_spoken_text = ""
            return {"interrupted": False, "text": final_text, "history_len": len(self.history)}
        except asyncio.CancelledError:
            return {
                "interrupted": True,
                "partial_text": self.history[-1].text if self.history and self.history[-1].interrupted else "",
                "history_len": len(self.history),
            }
        finally:
            if self._active_task is not None and self._active_task.done():
                self._active_task = None


def create_gemini_live_client(settings: Settings | None = None, *, genai_module: Any | None = None) -> Any:
    """Create a google-genai Client pinned to api_version='v1beta' for Gemini Live API."""
    cfg = settings or get_settings()
    if genai_module is None:
        if not cfg.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is required for LIVE_MODE=gemini_live.")
        from google import genai

        genai_module = genai

    return genai_module.Client(
        api_key=cfg.gemini_api_key,
        http_options={"api_version": "v1beta"},
    )


async def run_gemini_live_bridge(
    *,
    settings: Settings | None = None,
    genai_client: Any | None = None,
    initial_audio_pcm: bytes | None = None,
    model: str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Connect bidirectionally via client.aio.live.connect(...) with 16kHz PCM audio."""
    cfg = settings or get_settings()
    client = genai_client or create_gemini_live_client(cfg)
    live_model = model or getattr(cfg, "gemini_live_model", "gemini-live-1") or "gemini-live-1"
    live_cfg = config or {"response_modalities": ["AUDIO"]}

    received_chunks = 0
    async with client.aio.live.connect(model=live_model, config=live_cfg) as session:
        if initial_audio_pcm:
            await session.send(
                input={"data": initial_audio_pcm, "mime_type": "audio/pcm;rate=16000"},
                end_of_turn=True,
            )
        async for _msg in session.receive():
            received_chunks += 1
            break

    return {"mode": "gemini_live", "model": live_model, "received_chunks": received_chunks}
