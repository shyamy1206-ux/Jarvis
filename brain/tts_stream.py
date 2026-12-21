"""Streaming Sarvam AI Bulbul V4 Flash WebSocket TTS client with barge-in cancellation."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from typing import Any, AsyncIterator, Callable, Iterable

from brain.config import Settings
from brain.language import sanitize_spoken_reply, to_sarvam_tts_language
from shared.protocol import LanguageCode

import re

logger = logging.getLogger(__name__)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+")


def split_sentences_for_streaming(text: str) -> list[str]:
    """Split spoken text into sentence chunks so the first sentence starts speaking immediately."""
    cleaned = sanitize_spoken_reply(text)
    if not cleaned:
        return []
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(cleaned) if p.strip()]
    return parts if parts else [cleaned]

SARVAM_STREAM_MODEL = "bulbul:v4-flash"
DEFAULT_V4_FLASH_SPEAKER = "roopa_hi_companion"

# Legacy short speaker names valid only on older v2/v3 endpoints — NEVER send these to bulbul:v4-flash.
LEGACY_V2_V3_SPEAKERS: frozenset[str] = frozenset(
    {
        "anushka",
        "abhilash",
        "manisha",
        "vidya",
        "arya",
        "karun",
        "hitesh",
        "shubh",
        "ritu",
        "priya",
        "neha",
        "rahul",
        "pooja",
        "rohan",
        "simran",
        "kavya",
        "amit",
        "dev",
        "ishita",
        "shreya",
        "ratan",
        "varun",
        "manan",
        "sumit",
        "roopa",
        "kabir",
        "aayan",
        "advait",
        "amelia",
        "sophia",
        "anand",
        "tanya",
        "tarun",
        "sunny",
        "mani",
        "gokul",
        "vijay",
        "shruti",
        "suhani",
        "mohit",
        "kavitha",
        "rehan",
        "soham",
        "rupali",
    }
)


def is_valid_v4_flash_speaker(speaker: str | None) -> bool:
    """Return True if ``speaker`` looks like a valid ``bulbul:v4-flash`` persona ID."""
    cleaned = (speaker or "").strip().lower()
    if not cleaned:
        return False
    if cleaned in LEGACY_V2_V3_SPEAKERS:
        return False
    # v4-flash persona IDs use descriptive underscore-qualified identifiers (e.g. roopa_hi_companion)
    return "_" in cleaned and len(cleaned) >= 6


def resolve_v4_flash_speaker(
    speaker: str | None,
    *,
    default: str = DEFAULT_V4_FLASH_SPEAKER,
) -> str:
    """Return a safe ``bulbul:v4-flash`` persona speaker ID, rejecting legacy short names."""
    candidate = (speaker or "").strip().lower()
    if is_valid_v4_flash_speaker(candidate):
        return candidate
    if candidate:
        logger.warning(
            "Ignoring legacy/invalid bulbul:v4-flash speaker '%s'; using persona ID '%s'.",
            candidate,
            default,
        )
    return default


def build_sarvam_tts_ws_url(
    base_url: str = "https://api.sarvam.ai",
    *,
    model: str = SARVAM_STREAM_MODEL,
    send_completion_event: bool = True,
) -> str:
    """Build the Sarvam TTS WebSocket URL with ``model`` and ``send_completion_event``."""
    root = (base_url or "https://api.sarvam.ai").strip().rstrip("/")
    if root.startswith("https://"):
        ws_root = "wss://" + root[len("https://") :]
    elif root.startswith("http://"):
        ws_root = "ws://" + root[len("http://") :]
    elif root.startswith(("wss://", "ws://")):
        ws_root = root
    else:
        ws_root = "wss://" + root
    flag = "true" if send_completion_event else "false"
    return f"{ws_root}/text-to-speech/ws?model={model}&send_completion_event={flag}"


class SarvamTTSStreamClient:
    """Streams text chunks to Sarvam ``bulbul:v4-flash`` WebSocket and yields audio bytes."""

    def __init__(
        self,
        settings: Settings,
        *,
        ws_connector: Callable[..., Any] | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.settings = settings
        self._ws_connector = ws_connector
        self.timeout_seconds = timeout_seconds

    def resolve_speaker(self, speaker_override: str | None = None) -> str:
        raw = speaker_override if speaker_override is not None else getattr(self.settings, "sarvam_tts_speaker", "")
        return resolve_v4_flash_speaker(raw)

    async def stream_audio(
        self,
        text_chunks: Iterable[str],
        *,
        language: LanguageCode | str = LanguageCode.EN,
        speaker: str | None = None,
        sample_rate: int | None = None,
        codec: str | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> AsyncIterator[bytes]:
        """Stream text chunks -> send ``{"type": "flush"}`` -> yield decoded audio bytes.

        Closing/setting ``cancel_event`` aborts playback immediately and closes the WS cleanly.
        """
        if not self.settings.sarvam_api_key:
            raise RuntimeError("SARVAM_API_KEY is not configured.")

        safe_speaker = self.resolve_speaker(speaker)
        lang_code = to_sarvam_tts_language(language) if isinstance(language, LanguageCode) else str(language)
        ws_url = build_sarvam_tts_ws_url(
            self.settings.sarvam_base_url,
            model=SARVAM_STREAM_MODEL,
            send_completion_event=True,
        )
        headers = {"api-subscription-key": self.settings.sarvam_api_key}

        if self._ws_connector is not None:
            ws_ctx = self._ws_connector(ws_url, additional_headers=headers)
        else:
            import websockets

            ws_ctx = websockets.connect(
                ws_url,
                additional_headers=headers,
                open_timeout=self.timeout_seconds,
            )

        async with ws_ctx as ws:
            config_frame = {
                "type": "config",
                "data": {
                    "target_language_code": lang_code,
                    "speaker": safe_speaker,
                    "speech_sample_rate": sample_rate or self.settings.sarvam_tts_sample_rate,
                    "output_audio_codec": (codec or self.settings.sarvam_tts_codec).lower(),
                },
            }
            await ws.send(json.dumps(config_frame))

            for raw_chunk in text_chunks:
                if cancel_event is not None and cancel_event.is_set():
                    await ws.close()
                    return
                cleaned = sanitize_spoken_reply(raw_chunk)
                if not cleaned:
                    continue
                await ws.send(json.dumps({"type": "text", "data": {"text": cleaned}}))

            # Always send flush so bulbul:v4-flash emits trailing audio + completion event
            await ws.send(json.dumps({"type": "flush"}))

            while True:
                if cancel_event is not None and cancel_event.is_set():
                    await ws.close()
                    return
                try:
                    raw_msg = await asyncio.wait_for(ws.recv(), timeout=self.timeout_seconds)
                except asyncio.TimeoutError:
                    logger.warning("Sarvam TTS stream receive timed out; closing stream.")
                    await ws.close()
                    return
                except Exception:  # noqa: BLE001
                    return

                if isinstance(raw_msg, (bytes, bytearray)):
                    yield bytes(raw_msg)
                    continue

                try:
                    msg = json.loads(raw_msg)
                except ValueError:
                    continue

                mtype = str(msg.get("type") or "").lower()
                data = msg.get("data") or {}
                if mtype == "audio":
                    audio_b64 = data.get("audio") or msg.get("audio")
                    if audio_b64:
                        yield base64.b64decode(audio_b64)
                elif mtype == "event" and str(data.get("event_type") or "").lower() == "final":
                    return
                elif mtype == "error":
                    logger.warning("Sarvam TTS stream error: %s", data.get("message") or msg.get("message"))
                    return
