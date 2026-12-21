"""Voice helpers wrapping Sarvam AI Saaras V4 STT, Gemini multimodal audio fallback, and Bulbul V4 Flash TTS."""

from __future__ import annotations

import base64
import io
import logging
import wave
from typing import Any

import httpx

from brain.config import Settings, get_settings
from brain.language import to_sarvam_tts_language
from brain.sarvam_stt import STTResult, SarvamSTTClient, SarvamSTTError
from brain.sarvam_tts import SUPPORTED_TTS_LANGUAGES, SarvamTTSClient, SarvamTTSError
from brain.voice_nokey import (
    load_indic_conformer_hook,
    synthesize_speech_nokey,
    transcribe_with_faster_whisper,
)
from shared.protocol import LanguageCode

logger = logging.getLogger(__name__)

# Sarvam REST /speech-to-text accepts clips up to ~30 seconds per request.
SARVAM_MAX_AUDIO_SECONDS = 29.0

__all__ = [
    "SARVAM_MAX_AUDIO_SECONDS",
    "STTResult",
    "SarvamSTTError",
    "SarvamTTSError",
    "ensure_wav_bytes",
    "get_wav_duration_seconds",
    "normalize_tts_language_code",
    "synthesize_speech",
    "transcribe_audio",
    "transcribe_audio_with_meta",
    "transcribe_with_gemini_audio",
]


def ensure_wav_bytes(audio_bytes: bytes, *, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Return WAV bytes unchanged if already RIFF/WAVE, else wrap raw PCM16 samples."""
    if not audio_bytes:
        return audio_bytes
    if len(audio_bytes) >= 12 and audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE":
        return audio_bytes
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(audio_bytes)
    return buf.getvalue()


def get_wav_duration_seconds(audio_bytes: bytes) -> float:
    """Inspect RIFF/WAVE bytes and return clip duration in seconds (0.0 if unreadable)."""
    if not audio_bytes or len(audio_bytes) < 44:
        return 0.0
    if audio_bytes[:4] != b"RIFF" or audio_bytes[8:12] != b"WAVE":
        return 0.0
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.getnframes()
            if rate <= 0:
                return 0.0
            return round(frames / float(rate), 3)
    except Exception:  # noqa: BLE001
        return 0.0


def normalize_tts_language_code(language_code: str | LanguageCode | None) -> str:
    """Normalize internal codes (en/hi/mr/hinglish/minglish) or BCP-47 tags for Bulbul V4 Flash."""
    if language_code is None:
        return "en-IN"
    if isinstance(language_code, LanguageCode):
        return to_sarvam_tts_language(language_code)
    cleaned = language_code.strip()
    if not cleaned:
        return "en-IN"
    lowered = cleaned.lower()
    aliases = {
        "en": "en-IN",
        "en-in": "en-IN",
        "hi": "hi-IN",
        "hi-in": "hi-IN",
        "mr": "mr-IN",
        "mr-in": "mr-IN",
        "hinglish": "hi-IN",
        "minglish": "mr-IN",
    }
    return aliases.get(lowered, cleaned)


async def transcribe_with_gemini_audio(
    audio_bytes: bytes,
    *,
    settings: Settings,
    mime_type: str = "audio/wav",
    language_code: str | None = None,
    http_client: httpx.AsyncClient | None = None,
    timeout_seconds: float = 35.0,
) -> STTResult:
    """Transcribe long or codemix English/Marathi/Hindi audio via Gemini multimodal API."""
    api_key = (settings.gemini_api_key or "").strip()
    if not api_key:
        raise SarvamSTTError("GEMINI_API_KEY is not configured for multimodal audio transcription.")
    if not audio_bytes:
        raise SarvamSTTError("Audio payload is empty.")

    from brain.model_router import DEFAULT_FAST_MODEL, normalize_gemini_model
    model = normalize_gemini_model(settings.gemini_model, default=DEFAULT_FAST_MODEL)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    lang_hint = f" Expected language hint: {language_code}." if language_code else ""
    prompt = (
        "Transcribe the spoken audio verbatim. It may be in English, Marathi, Hindi, "
        "or a natural code-mixed sentence combining them. Preserve every word accurately "
        "and return ONLY the transcript text with no quotes, labels, or explanation."
        f"{lang_hint}"
    )
    payload: dict[str, Any] = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {
                        "inlineData": {
                            "mimeType": mime_type or "audio/wav",
                            "data": base64.b64encode(audio_bytes).decode("ascii"),
                        }
                    },
                ]
            }
        ],
        "generationConfig": {"temperature": 0.0},
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout_seconds)
    try:
        resp = await client.post(url, params={"key": api_key}, json=payload)
    except httpx.HTTPError as exc:
        raise SarvamSTTError(f"Gemini audio STT network error: {exc}") from exc
    finally:
        if owns_client:
            await client.aclose()

    if resp.status_code >= 400:
        raise SarvamSTTError(
            f"Gemini audio STT failed with HTTP {resp.status_code}: {resp.text[:300]}"
        )

    try:
        body = resp.json()
        candidates = body.get("candidates") or []
        parts = candidates[0]["content"]["parts"]
        transcript = " ".join(str(p.get("text", "")).strip() for p in parts if p.get("text")).strip()
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise SarvamSTTError(f"Gemini audio STT returned unexpected payload: {exc}") from exc

    if not transcript:
        raise SarvamSTTError("Gemini audio STT returned an empty transcript.")

    return STTResult(transcript=transcript, language_code=language_code or "en-IN", raw_response=body)


async def transcribe_audio_with_meta(
    audio_bytes: bytes,
    *,
    settings: Settings | None = None,
    stt_client: SarvamSTTClient | None = None,
    filename: str = "audio.wav",
    content_type: str = "audio/wav",
    language_code: str | None = None,
    keyterms: list[str] | None = None,
    max_sarvam_seconds: float = SARVAM_MAX_AUDIO_SECONDS,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[STTResult, str, str]:
    """Smart STT router returning ``(STTResult, engine_used, fallback_reason)``.

    Priority:
    1. Sarvam AI STT when ``SARVAM_API_KEY`` is configured and clip duration <= ~29s.
    2. Gemini multimodal audio transcription when clip is too long for Sarvam,
       Sarvam fails, or ``SARVAM_API_KEY`` is missing.
    3. Local ``faster-whisper`` fallback when neither cloud key is available or both fail.
    """
    cfg = settings or get_settings()
    duration_s = get_wav_duration_seconds(audio_bytes)
    fallback_reason = ""
    too_long_for_sarvam = duration_s > max_sarvam_seconds

    if too_long_for_sarvam:
        fallback_reason = (
            f"Audio clip ({duration_s:.1f}s) exceeds Sarvam per-clip limit "
            f"({max_sarvam_seconds:.0f}s); routed to Gemini."
        )
        logger.info("[STT] %s", fallback_reason)
    elif cfg.sarvam_api_key or stt_client is not None:
        client = stt_client or SarvamSTTClient(cfg)
        try:
            res = await client.transcribe(
                audio_bytes,
                filename=filename,
                content_type=content_type,
                language_code=language_code,
                keyterms=keyterms,
            )
            return res, "sarvam", ""
        except Exception as exc:  # noqa: BLE001
            fallback_reason = f"Sarvam STT failed: {exc}"
            logger.warning("[STT] %s; trying Gemini multimodal fallback.", fallback_reason)
    else:
        fallback_reason = "missing SARVAM_API_KEY"
        logger.info("[STT] SARVAM_API_KEY not configured; trying Gemini multimodal fallback.")

    if (cfg.gemini_api_key or "").strip():
        try:
            res = await transcribe_with_gemini_audio(
                audio_bytes,
                settings=cfg,
                mime_type=content_type or "audio/wav",
                language_code=language_code,
                http_client=http_client,
            )
            return res, "gemini", fallback_reason
        except Exception as gem_exc:  # noqa: BLE001
            fallback_reason = f"{fallback_reason}; Gemini STT failed: {gem_exc}".strip("; ")
            logger.warning("[STT] Gemini audio fallback failed (%s); trying local faster-whisper.", gem_exc)

    hook = load_indic_conformer_hook(cfg.indic_conformer_onnx_path)
    res = transcribe_with_faster_whisper(
        audio_bytes,
        model_size=cfg.whisper_model,
        language=language_code,
        indic_conformer=hook,
    )
    return res, "faster_whisper", fallback_reason


async def transcribe_audio(
    audio_bytes: bytes,
    *,
    settings: Settings | None = None,
    stt_client: SarvamSTTClient | None = None,
    filename: str = "audio.wav",
    content_type: str = "audio/wav",
    language_code: str | None = None,
    keyterms: list[str] | None = None,
) -> STTResult:
    """Transcribe audio via Sarvam Saaras V4, Gemini multimodal audio fallback, or local faster-whisper."""
    res, _engine, _reason = await transcribe_audio_with_meta(
        audio_bytes,
        settings=settings,
        stt_client=stt_client,
        filename=filename,
        content_type=content_type,
        language_code=language_code,
        keyterms=keyterms,
    )
    return res


async def synthesize_speech(
    text: str,
    language_code: str | LanguageCode = "en-IN",
    *,
    settings: Settings | None = None,
    tts_client: SarvamTTSClient | None = None,
    speaker: str | None = None,
    codec: str | None = None,
    sample_rate: int | None = None,
) -> bytes:
    """Synthesize speech via Sarvam Bulbul TTS primary, falling back to edge-tts/pyttsx3 on any error."""
    tts_logger = logging.getLogger("jarvis.tts")
    cfg = settings or get_settings()
    if tts_client is None and not cfg.sarvam_api_key:
        tts_logger.warning(
            "[TTS] SARVAM_API_KEY is not configured; falling back to key-free edge-tts / offline pyttsx3."
        )
        audio_bytes, _codec, _engine = await synthesize_speech_nokey(text, language_code)
        return audio_bytes
    client = tts_client or SarvamTTSClient(cfg)
    normalized_lang = normalize_tts_language_code(language_code)
    if normalized_lang not in SUPPORTED_TTS_LANGUAGES:
        raise SarvamTTSError(
            f"Unsupported Sarvam TTS language_code '{normalized_lang}'. "
            "Use e.g. 'en-IN', 'hi-IN', or 'mr-IN' (en-US is rejected)."
        )
    try:
        result = await client.synthesize(
            text,
            language=normalized_lang,
            speaker=speaker,
            codec=codec,
            sample_rate=sample_rate,
        )
        return result.audio_bytes
    except Exception as exc:  # noqa: BLE001
        tts_logger.warning(
            "[TTS] Sarvam AI TTS failed (%s: %s); automatically falling back to edge-tts / offline pyttsx3.",
            type(exc).__name__,
            exc,
        )
        audio_bytes, _codec, _engine = await synthesize_speech_nokey(text, normalized_lang)
        return audio_bytes
