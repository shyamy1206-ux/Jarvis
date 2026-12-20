"""Milestone 1 voice helpers wrapping Sarvam AI Saaras V4 STT and Bulbul V4 Flash TTS."""

from __future__ import annotations

import io
import wave

from brain.config import Settings, get_settings
from brain.language import to_sarvam_tts_language
from brain.sarvam_stt import STTResult, SarvamSTTClient, SarvamSTTError
from brain.sarvam_tts import SarvamTTSClient, SarvamTTSError
from brain.voice_nokey import (
    load_indic_conformer_hook,
    synthesize_speech_nokey,
    transcribe_with_faster_whisper,
)
from shared.protocol import LanguageCode

__all__ = [
    "STTResult",
    "SarvamSTTError",
    "SarvamTTSError",
    "ensure_wav_bytes",
    "normalize_tts_language_code",
    "synthesize_speech",
    "transcribe_audio",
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
    """Transcribe audio via Sarvam Saaras V4 if SARVAM_API_KEY is set, else local faster-whisper."""
    cfg = settings or get_settings()
    if stt_client is None and not cfg.sarvam_api_key:
        hook = load_indic_conformer_hook(cfg.indic_conformer_onnx_path)
        return transcribe_with_faster_whisper(
            audio_bytes,
            model_size=cfg.whisper_model,
            language=language_code,
            indic_conformer=hook,
        )
    client = stt_client or SarvamSTTClient(cfg)
    return await client.transcribe(
        audio_bytes,
        filename=filename,
        content_type=content_type,
        language_code=language_code,
        keyterms=keyterms,
    )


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
    """Synthesize speech via Sarvam Bulbul V4 Flash if SARVAM_API_KEY is set, else key-free edge-tts."""
    cfg = settings or get_settings()
    if tts_client is None and not cfg.sarvam_api_key:
        audio_bytes, _codec, _engine = await synthesize_speech_nokey(text, language_code)
        return audio_bytes
    client = tts_client or SarvamTTSClient(cfg)
    normalized_lang = normalize_tts_language_code(language_code)
    result = await client.synthesize(
        text,
        language=normalized_lang,
        speaker=speaker,
        codec=codec,
        sample_rate=sample_rate,
    )
    return result.audio_bytes
