"""Wave 3: Live 1-FPS Camera Eyes Coach Bridge using Google's ``gemini-live-1`` model.

Bidirectionally streams:
  - Client -> Gemini Live: 16 kHz 16-bit mono PCM audio + 1 FPS JPEG camera frames
  - Gemini Live -> Client: 24 kHz 16-bit mono PCM audio + transcripts
  - Full-duplex barge-in: sustained user speech or explicit barge-in interrupts playback
    immediately and emits ``CANCEL_AUDIO`` so audio stops cleanly.

Strictly rejects retired Gemini 2.0 / 2.5 preview Live model identifiers.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from brain.config import Settings, get_settings
from brain.live_session import CANCEL_AUDIO_SIGNAL, SustainedSpeechDetector, create_gemini_live_client

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_LIVE_MODEL = "gemini-live-1"
INPUT_AUDIO_SAMPLE_RATE = 16000
OUTPUT_AUDIO_SAMPLE_RATE = 24000
LIVE_VIDEO_FPS = 1.0
MIN_VIDEO_FRAME_INTERVAL_S = 1.0 / LIVE_VIDEO_FPS

_RETIRED_MODEL_PREFIXES: tuple[str, ...] = (
    "gemini-2.0",
    "gemini-2.5",
    "gemini-1.5",
    "gemini-1.0",
)


def is_retired_live_model(model: str) -> bool:
    """Return True if a model name refers to a retired Gemini 2.0/2.5 or preview Live model."""
    low = (model or "").strip().lower()
    if not low:
        return False
    if any(low.startswith(prefix) for prefix in _RETIRED_MODEL_PREFIXES):
        return True
    if "preview" in low and "live" in low:
        return True
    return False


def resolve_live_model(model: str | None = None, *, settings: Settings | None = None, strict: bool = False) -> str:
    """Return the active Gemini Live model, never allowing retired 2.0/2.5 preview Live models."""
    cfg = settings or get_settings()
    candidate = (model if model is not None else getattr(cfg, "gemini_live_model", "")) or DEFAULT_GEMINI_LIVE_MODEL
    cleaned = candidate.strip()
    if not cleaned:
        return DEFAULT_GEMINI_LIVE_MODEL
    if is_retired_live_model(cleaned):
        if strict:
            raise ValueError(
                f"Model '{cleaned}' is retired for Gemini Live API. Use '{DEFAULT_GEMINI_LIVE_MODEL}' instead."
            )
        logger.warning("Overriding retired Live model '%s' with '%s'.", cleaned, DEFAULT_GEMINI_LIVE_MODEL)
        return DEFAULT_GEMINI_LIVE_MODEL
    return cleaned


@dataclass
class LiveFrameStats:
    """Diagnostics for an active Live Coach WebSocket session."""

    audio_chunks_in: int = 0
    audio_bytes_in: int = 0
    video_frames_in: int = 0
    video_frames_dropped_rate_limit: int = 0
    audio_chunks_out: int = 0
    audio_bytes_out: int = 0
    barge_in_count: int = 0
    last_video_ts: float = 0.0
    is_assistant_speaking: bool = False
    events: list[dict[str, Any]] = field(default_factory=list)


class LiveBridgeSession:
    """Manages one full-duplex 16 kHz audio-in / 1 FPS JPEG / 24 kHz audio-out Live session."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        model: str | None = None,
        genai_client: Any | None = None,
        min_speech_seconds: float = 0.2,
        rms_threshold: float = 700.0,
        frame_interval_s: float = MIN_VIDEO_FRAME_INTERVAL_S,
        clock: Callable[[], float] | None = None,
        system_instruction: str | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.model = resolve_live_model(model, settings=self.settings, strict=False)
        self._genai_client = genai_client
        self._clock = clock or time.monotonic
        self.frame_interval_s = max(0.25, float(frame_interval_s))
        self.system_instruction = system_instruction or (
            "You are JARVIS Live Coach. You see 1 FPS camera frames and hear 16 kHz live audio. "
            "Give crisp, practical step-by-step guidance in natural speech. Keep answers concise so the user can interrupt easily."
        )
        self.detector = SustainedSpeechDetector(
            sample_rate=INPUT_AUDIO_SAMPLE_RATE,
            min_speech_seconds=min_speech_seconds,
            rms_threshold=rms_threshold,
        )
        self.stats = LiveFrameStats()
        self._session: Any | None = None
        self._closed = False

    def build_live_config(self) -> dict[str, Any]:
        """Build Gemini Live session configuration requesting 24 kHz AUDIO output."""
        return {
            "response_modalities": ["AUDIO"],
            "system_instruction": self.system_instruction,
        }

    def should_accept_video_frame(self, now: float | None = None) -> bool:
        """Enforce 1 FPS pacing for JPEG frames sent to the Live session."""
        ts = self._clock() if now is None else now
        if self.stats.last_video_ts == 0.0 or (ts - self.stats.last_video_ts) >= self.frame_interval_s:
            self.stats.last_video_ts = ts
            return True
        return False

    async def send_audio_pcm16(
        self,
        pcm_bytes: bytes,
        *,
        sample_rate: int = INPUT_AUDIO_SAMPLE_RATE,
        emit_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Stream a 16 kHz 16-bit mono PCM audio chunk to Gemini Live and check barge-in."""
        if not pcm_bytes:
            return {"sent": False, "interrupted": False}

        interrupted = False
        if self.stats.is_assistant_speaking and self.detector.feed(pcm_bytes):
            interrupted = True
            await self.trigger_barge_in(reason="sustained_user_speech", emit_event=emit_event)

        if self._session is not None:
            mime = f"audio/pcm;rate={int(sample_rate)}"
            await self._session.send(
                input={"data": pcm_bytes, "mime_type": mime},
                end_of_turn=False,
            )

        self.stats.audio_chunks_in += 1
        self.stats.audio_bytes_in += len(pcm_bytes)
        return {"sent": True, "interrupted": interrupted, "sample_rate": int(sample_rate)}

    async def send_video_jpeg(
        self,
        jpeg_bytes: bytes,
        *,
        mime_type: str = "image/jpeg",
        force: bool = False,
    ) -> dict[str, Any]:
        """Send a JPEG camera frame rate-limited to 1 FPS."""
        if not jpeg_bytes:
            return {"sent": False, "reason": "empty_frame"}
        if not force and not self.should_accept_video_frame():
            self.stats.video_frames_dropped_rate_limit += 1
            return {"sent": False, "reason": "rate_limited_1fps"}

        if self._session is not None:
            await self._session.send(
                input={"data": jpeg_bytes, "mime_type": mime_type},
                end_of_turn=False,
            )

        self.stats.video_frames_in += 1
        return {"sent": True, "bytes": len(jpeg_bytes), "fps": LIVE_VIDEO_FPS}

    async def send_text_turn(self, text: str) -> dict[str, Any]:
        """Send a user text prompt into the active Live session."""
        cleaned = (text or "").strip()
        if not cleaned:
            return {"sent": False}
        if self._session is not None:
            await self._session.send(input=cleaned, end_of_turn=True)
        return {"sent": True, "text": cleaned}

    async def trigger_barge_in(
        self,
        *,
        reason: str = "user_barge_in",
        emit_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Interrupt active playback cleanly and emit CANCEL_AUDIO to stop device speakers."""
        self.stats.is_assistant_speaking = False
        self.stats.barge_in_count += 1
        self.detector.reset()
        event = {
            "type": "interrupted",
            "signal": CANCEL_AUDIO_SIGNAL,
            "reason": reason,
        }
        self.stats.events.append(event)
        if emit_event is not None:
            await emit_event(event)
        return event

    async def handle_server_message(
        self,
        msg: Any,
        *,
        emit_event: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        """Translate one Gemini Live SDK message into client WebSocket frames (24 kHz PCM audio + text)."""
        # Handle raw dict messages (convenient for tests/adapters)
        if isinstance(msg, dict):
            if msg.get("audio_bytes"):
                raw = bytes(msg["audio_bytes"])
                self.stats.is_assistant_speaking = True
                self.stats.audio_chunks_out += 1
                self.stats.audio_bytes_out += len(raw)
                await emit_event(
                    {
                        "type": "audio_output",
                        "audio_base64": base64.b64encode(raw).decode("ascii"),
                        "sample_rate": OUTPUT_AUDIO_SAMPLE_RATE,
                        "mime_type": f"audio/pcm;rate={OUTPUT_AUDIO_SAMPLE_RATE}",
                    }
                )
            if msg.get("text"):
                await emit_event({"type": "transcript", "role": "assistant", "text": str(msg["text"])})
            if msg.get("interrupted"):
                await self.trigger_barge_in(reason="model_interrupted", emit_event=emit_event)
            if msg.get("turn_complete"):
                self.stats.is_assistant_speaking = False
                await emit_event({"type": "turn_complete"})
            return

        # Handle google-genai LiveServerMessage objects
        server_content = getattr(msg, "server_content", None)
        if server_content is None:
            return
        if getattr(server_content, "interrupted", False):
            await self.trigger_barge_in(reason="model_interrupted", emit_event=emit_event)

        model_turn = getattr(server_content, "model_turn", None)
        if model_turn is not None:
            for part in getattr(model_turn, "parts", None) or []:
                inline_data = getattr(part, "inline_data", None)
                if inline_data is not None and getattr(inline_data, "data", None):
                    raw_audio = bytes(inline_data.data)
                    self.stats.is_assistant_speaking = True
                    self.stats.audio_chunks_out += 1
                    self.stats.audio_bytes_out += len(raw_audio)
                    await emit_event(
                        {
                            "type": "audio_output",
                            "audio_base64": base64.b64encode(raw_audio).decode("ascii"),
                            "sample_rate": OUTPUT_AUDIO_SAMPLE_RATE,
                            "mime_type": str(
                                getattr(inline_data, "mime_type", None)
                                or f"audio/pcm;rate={OUTPUT_AUDIO_SAMPLE_RATE}"
                            ),
                        }
                    )
                text_val = getattr(part, "text", None)
                if text_val:
                    await emit_event({"type": "transcript", "role": "assistant", "text": str(text_val)})

        if getattr(server_content, "turn_complete", False):
            self.stats.is_assistant_speaking = False
            await emit_event({"type": "turn_complete"})

    async def serve_websocket(self, websocket: Any) -> None:
        """Bridge a FastAPI WebSocket (`/ws/live`) with Gemini Live (`gemini-live-1`)."""
        client = self._genai_client
        if client is None:
            client = create_gemini_live_client(self.settings)

        async def emit(payload: dict[str, Any]) -> None:
            await websocket.send_json(payload)

        async with client.aio.live.connect(model=self.model, config=self.build_live_config()) as session:
            self._session = session
            await emit(
                {
                    "type": "live_ready",
                    "model": self.model,
                    "input_sample_rate": INPUT_AUDIO_SAMPLE_RATE,
                    "output_sample_rate": OUTPUT_AUDIO_SAMPLE_RATE,
                    "fps": LIVE_VIDEO_FPS,
                }
            )

            async def _recv_from_gemini() -> None:
                try:
                    async for server_msg in session.receive():
                        if self._closed:
                            break
                        await self.handle_server_message(server_msg, emit_event=emit)
                except asyncio.CancelledError:
                    pass
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Gemini Live receive loop ended: %s", exc)
                    try:
                        await emit({"type": "error", "error": str(exc)})
                    except Exception:  # noqa: BLE001
                        pass

            recv_task = asyncio.create_task(_recv_from_gemini())
            try:
                while True:
                    incoming = await websocket.receive()
                    if incoming.get("type") == "websocket.disconnect":
                        break

                    if incoming.get("bytes") is not None:
                        await self.send_audio_pcm16(incoming["bytes"], emit_event=emit)
                        continue

                    raw_text = incoming.get("text")
                    if raw_text is None:
                        continue
                    import json

                    try:
                        frame = json.loads(raw_text)
                    except ValueError as exc:
                        await emit({"type": "error", "error": f"Invalid JSON: {exc}"})
                        continue

                    msg_type = str(frame.get("type") or "").strip().lower()
                    if msg_type == "ping":
                        await emit({"type": "pong"})
                    elif msg_type == "stop":
                        break
                    elif msg_type == "barge_in":
                        await self.trigger_barge_in(reason="client_barge_in", emit_event=emit)
                    elif msg_type == "audio":
                        b64 = str(frame.get("audio_base64") or "").strip()
                        if not b64:
                            continue
                        try:
                            pcm = base64.b64decode(b64)
                        except ValueError as exc:
                            await emit({"type": "error", "error": f"Invalid audio base64: {exc}"})
                            continue
                        sr = int(frame.get("sample_rate") or INPUT_AUDIO_SAMPLE_RATE)
                        await self.send_audio_pcm16(pcm, sample_rate=sr, emit_event=emit)
                    elif msg_type == "video_frame":
                        b64 = str(frame.get("image_base64") or "").strip()
                        if not b64:
                            continue
                        try:
                            jpeg = base64.b64decode(b64)
                        except ValueError as exc:
                            await emit({"type": "error", "error": f"Invalid video base64: {exc}"})
                            continue
                        mime = str(frame.get("mime_type") or "image/jpeg")
                        await self.send_video_jpeg(jpeg, mime_type=mime)
                    elif msg_type == "text":
                        await self.send_text_turn(str(frame.get("text") or ""))
                    else:
                        await emit({"type": "error", "error": f"Unsupported live message type: '{msg_type}'."})
            finally:
                self._closed = True
                self._session = None
                recv_task.cancel()
                try:
                    await recv_task
                except asyncio.CancelledError:
                    pass
