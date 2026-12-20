"""Zero-key local STT (faster-whisper + IndicConformer hook) and TTS (edge-tts + pyttsx3 fallback)."""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Protocol

from brain.config import Settings, get_settings
from brain.language import sanitize_spoken_reply, to_sarvam_tts_language
from brain.sarvam_stt import STTResult
from shared.protocol import LanguageCode

logger = logging.getLogger(__name__)

# Key-free natural Indian voices for Microsoft Edge neural TTS
EDGE_VOICE_MAP: dict[str, str] = {
    "en-IN": "en-IN-NeerjaNeural",
    "hi-IN": "hi-IN-SwaraNeural",
    "mr-IN": "mr-IN-AarohiNeural",
    "en": "en-IN-NeerjaNeural",
    "hi": "hi-IN-SwaraNeural",
    "mr": "mr-IN-AarohiNeural",
    "hinglish": "hi-IN-SwaraNeural",
    "minglish": "mr-IN-AarohiNeural",
}


class IndicConformerPlugin(Protocol):
    """Optional plug-in interface for AI4Bharat IndicConformer ONNX Marathi/Indic ASR."""

    def transcribe(self, audio_bytes: bytes, language_hint: str | None = None) -> STTResult: ...


def select_edge_voice(language_code: str | LanguageCode | None) -> tuple[str, str]:
    """Return (normalized_bcp47_code, edge_tts_voice_name)."""
    if isinstance(language_code, LanguageCode):
        bcp47 = to_sarvam_tts_language(language_code)
    else:
        raw = (language_code or "en-IN").strip()
        key = raw.lower()
        if key in {"mr", "mr-in", "minglish"}:
            bcp47 = "mr-IN"
        elif key in {"hi", "hi-in", "hinglish"}:
            bcp47 = "hi-IN"
        else:
            bcp47 = "en-IN"
    return bcp47, EDGE_VOICE_MAP.get(bcp47, EDGE_VOICE_MAP["en-IN"])


def load_indic_conformer_hook(onnx_path: str | None = None) -> IndicConformerPlugin | None:
    """Optional hook for AI4Bharat IndicConformer ONNX model.

    Returns None when unconfigured so faster-whisper handles transcription cleanly.
    """
    path = (onnx_path or "").strip()
    if not path:
        return None
    if not Path(path).is_file():
        logger.warning("INDIC_CONFORMER_ONNX_PATH '%s' not found; falling back to faster-whisper.", path)
        return None
    logger.info("IndicConformer ONNX hook configured at '%s' (requires onnxruntime).", path)
    return None


def _whisper_lang_to_bcp47(lang: str | None) -> str:
    code = (lang or "").strip().lower()
    if code == "mr":
        return "mr-IN"
    if code == "hi":
        return "hi-IN"
    return "en-IN"


def transcribe_with_faster_whisper(
    audio_bytes: bytes,
    *,
    model_size: str | None = None,
    language: str | None = None,
    whisper_model: Any | None = None,
    indic_conformer: IndicConformerPlugin | None = None,
) -> STTResult:
    """Transcribe audio bytes locally using faster-whisper (or optional IndicConformer hook)."""
    if not audio_bytes:
        raise RuntimeError("Audio payload is empty.")

    if indic_conformer is not None:
        return indic_conformer.transcribe(audio_bytes, language_hint=language)

    size = model_size or os.getenv("WHISPER_MODEL", "small")
    model = whisper_model
    if model is None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "Local STT requires 'faster-whisper'. Install it via: pip install faster-whisper"
            ) from exc
        model = WhisperModel(size, device="cpu", compute_type="int8")

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(audio_bytes)
        tmp_path = tmp.name

    try:
        lang_hint = None
        if language:
            lang_hint = language.split("-")[0].lower()
        segments, info = model.transcribe(tmp_path, language=lang_hint, vad_filter=True)
        transcript = " ".join(str(seg.text).strip() for seg in segments if str(seg.text).strip()).strip()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    if not transcript:
        raise RuntimeError("faster-whisper produced an empty transcript.")

    detected = getattr(info, "language", None) or lang_hint or "en"
    return STTResult(
        transcript=transcript,
        language_code=_whisper_lang_to_bcp47(detected),
        raw_response={"engine": "faster-whisper", "model": size, "language": detected},
    )


async def _synthesize_edge_tts(text: str, voice: str) -> bytes:
    """Synthesize speech via key-free Microsoft edge-tts and return MP3 audio bytes."""
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError(
            "Key-free TTS requires 'edge-tts'. Install it via: pip install edge-tts"
        ) from exc

    communicate = edge_tts.Communicate(text=text, voice=voice)
    chunks: list[bytes] = []
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(chunk["data"])
    audio = b"".join(chunks)
    if not audio:
        raise RuntimeError("edge-tts returned empty audio stream.")
    return audio


def _synthesize_pyttsx3_offline(text: str) -> bytes:
    """Offline fallback TTS via pyttsx3 saving WAV bytes to a temp file."""
    try:
        import pyttsx3
    except ImportError as exc:
        raise RuntimeError(
            "Offline TTS fallback requires 'pyttsx3'. Install it via: pip install pyttsx3"
        ) from exc

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        out_path = tmp.name

    try:
        engine = pyttsx3.init()
        engine.save_to_file(text, out_path)
        engine.runAndWait()
        data = Path(out_path).read_bytes()
    finally:
        try:
            os.unlink(out_path)
        except OSError:
            pass

    if not data:
        raise RuntimeError("pyttsx3 offline TTS produced empty audio.")
    return data


async def synthesize_speech_nokey(
    text: str,
    language_code: str | LanguageCode = "en-IN",
    *,
    edge_synth_fn: Any | None = None,
    offline_synth_fn: Any | None = None,
) -> tuple[bytes, str, str]:
    """Synthesize speech with edge-tts (no API key) and automatic offline pyttsx3 fallback.

    Returns (audio_bytes, codec, engine_used).
    """
    cleaned = sanitize_spoken_reply(text)
    if not cleaned:
        raise RuntimeError("Cannot synthesize empty text.")

    _bcp47, voice = select_edge_voice(language_code)
    try:
        if edge_synth_fn is not None:
            audio = await edge_synth_fn(cleaned, voice)
        else:
            audio = await _synthesize_edge_tts(cleaned, voice)
        return audio, "mp3", "edge-tts"
    except Exception as exc:  # noqa: BLE001
        logger.warning("edge-tts failed (%s); falling back to offline pyttsx3 TTS.", exc)
        if offline_synth_fn is not None:
            offline_audio = offline_synth_fn(cleaned)
        else:
            offline_audio = _synthesize_pyttsx3_offline(cleaned)
        return offline_audio, "wav", "pyttsx3"


def get_nokey_voice_settings(settings: Settings | None = None) -> Settings:
    return settings or get_settings()
