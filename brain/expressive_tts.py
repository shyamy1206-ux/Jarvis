"""Milestone 31: Expressive, emotion-aware local Indian-language TTS (Marathi, Hindi, English).

Supports three backends selectable via ``EXPRESSIVE_TTS_BACKEND``:
- ``indic_parler``: wraps ``ai4bharat/indic-parler-tts`` (``parler_tts`` + ``transformers``)
  using CUDA when free VRAM is sufficient, else CPU, conditioned on both ``text`` and a
  tone ``caption`` derived from the active preset, persona mode, or hardware alert state.
- ``indicf5`` (optional plugin): wraps ``ai4bharat/IndicF5`` using a local 5-10s reference
  clip + transcript configured in ``.env``. Strictly refuses to load or run unless
  ``VOICE_CLONE_CONSENT_CONFIRMED=true``.
- ``edge_tts``: zero-cloud-billing key-free fallback (Microsoft Edge neural Indian voices).

Includes smart sentence chunking (max 2 sentences and bounded character count per chunk to
stay well below Indic Parler-TTS's 30-second limit), an in-memory LRU cache for common short
phrases (<50ms playback), and automatic fallback to ``edge-tts`` or ``Sarvam`` on tight GPU
memory or synthesis timeout.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import sqlite3
import struct
import threading
import time
import wave
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from brain.config import Settings, get_settings
from brain.language import sanitize_spoken_reply, to_sarvam_tts_language
from brain.sarvam_tts import SarvamTTSClient, SarvamTTSError
from brain.voice_nokey import _synthesize_edge_tts, select_edge_voice
from shared.protocol import LanguageCode, utc_now_iso

logger = logging.getLogger(__name__)

VALID_BACKENDS = ("indic_parler", "indicf5", "edge_tts")

# Common short replies explicitly targeted for instant (<50ms) LRU playback
COMMON_SHORT_PHRASES: tuple[str, ...] = (
    "Got it",
    "Thamb",
    "Confirm karaycha ka?",
    "PC online",
)

# Dashboard Voice / Tone preset selector options
VOICE_PRESETS: dict[str, dict[str, str]] = {
    "calm": {
        "preset": "calm",
        "label": "Calm",
        "description": "Warm, calm, relaxed delivery ideal for everyday chat and studying.",
        "caption": (
            "A calm, warm Indian speaker delivers the message clearly at a gentle, "
            "relaxed pace with very clear studio audio and no background noise."
        ),
    },
    "energetic": {
        "preset": "energetic",
        "label": "Energetic",
        "description": "Upbeat, lively, expressive delivery with bright intonation.",
        "caption": (
            "An energetic, upbeat, friendly Indian speaker speaks expressively with "
            "lively intonation, crisp articulation, and clear high-quality audio."
        ),
    },
    "formal": {
        "preset": "formal",
        "label": "Formal",
        "description": "Crisp, confident, presentation-ready tone with zero filler.",
        "caption": (
            "A crisp, confident, formal Indian speaker delivers the message clearly "
            "at a steady, professional pace with clean studio-quality audio."
        ),
    },
    "alert": {
        "preset": "alert",
        "label": "Alert",
        "description": "Urgent, crystal-clear warning tone for hardware and safety alerts.",
        "caption": (
            "An urgent, serious, crystal-clear Indian speaker speaks slightly faster "
            "with firm, direct emphasis to communicate an important alert clearly."
        ),
    },
}

# Persona / mood -> tone preset & tailored Indic Parler-TTS caption
PERSONA_TO_PRESET: dict[str, str] = {
    "default": "calm",
    "study_buddy": "calm",
    "demo_mode": "formal",
}

PERSONA_CAPTIONS: dict[str, str] = {
    "default": (
        "A friendly, clear Indian speaker speaks naturally at a moderate pace "
        "with warm intonation and very clear audio."
    ),
    "study_buddy": (
        "A calm, warm, patient Indian teacher speaks clearly and gently at an easy "
        "pace with encouraging intonation and clean studio audio."
    ),
    "demo_mode": (
        "A crisp, confident, presentation-ready Indian speaker speaks clearly at a "
        "steady, polished pace with sharp articulation and zero background noise."
    ),
}

ALERT_MOOD_NAMES = frozenset({"alert", "urgent", "hardware_alert", "sensor_alert", "warning", "critical"})

# Abbreviations that should not trigger sentence splits
_ABBREV_RE = re.compile(
    r"\b(?:Dr|Mr|Mrs|Ms|Prof|Sr|Jr|St|No|vs|etc|e\.g|i\.e)\.$",
    re.IGNORECASE,
)

# Sentence terminators for English + Devanagari (Marathi / Hindi)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।॥])\s+")
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[,;:—–])\s+")


class ExpressiveTTSError(RuntimeError):
    """Base error for expressive local TTS failures."""


class VoiceCloneConsentError(ExpressiveTTSError):
    """Raised when IndicF5 voice cloning is attempted without explicit consent."""


class LowGPUMemoryError(ExpressiveTTSError):
    """Raised when available CUDA VRAM is below the configured safety threshold."""


@dataclass
class ExpressiveTTSResult:
    """Result returned by ExpressiveTTSEngine.synthesize()."""

    audio_bytes: bytes
    codec: str
    sample_rate: int
    language_code: str
    backend_used: str
    preset: str
    caption: str
    chunks: list[str] = field(default_factory=list)
    cached: bool = False
    fallback_used: bool = False
    fallback_reason: str = ""
    latency_ms: float = 0.0


def normalize_tts_lang(language_code: str | LanguageCode | None) -> str:
    """Normalize internal codes or BCP-47 tags to en-IN / hi-IN / mr-IN."""
    if isinstance(language_code, LanguageCode):
        return to_sarvam_tts_language(language_code)
    cleaned = (language_code or "en-IN").strip().lower()
    if cleaned in {"mr", "mr-in", "minglish", "marathi"}:
        return "mr-IN"
    if cleaned in {"hi", "hi-in", "hinglish", "hindi"}:
        return "hi-IN"
    return "en-IN"


def normalize_voice_preset(preset: str | None) -> str:
    """Validate and normalize a dashboard voice preset name."""
    cleaned = (preset or "").strip().lower().replace(" ", "_")
    aliases = {
        "warm": "calm",
        "relaxed": "calm",
        "patient": "calm",
        "excited": "energetic",
        "upbeat": "energetic",
        "lively": "energetic",
        "crisp": "formal",
        "professional": "formal",
        "confident": "formal",
        "urgent": "alert",
        "warning": "alert",
        "hardware_alert": "alert",
    }
    resolved = aliases.get(cleaned, cleaned)
    if resolved not in VOICE_PRESETS:
        valid = ", ".join(VOICE_PRESETS.keys())
        raise ValueError(f"Unknown voice preset '{preset}'. Valid presets: {valid}.")
    return resolved


def select_tone_caption(
    *,
    preset: str | None = None,
    persona_mode: str | None = None,
    mood: str | None = None,
    is_alert: bool = False,
    custom_caption: str | None = None,
    default_preset: str = "calm",
) -> tuple[str, str]:
    """Select ``(effective_preset, caption)`` from alert state, mood, preset, or persona.

    Priority order:
    1. Hardware/safety alert flag or urgent mood -> ``alert`` caption.
    2. Explicit ``mood`` matching a persona or voice preset.
    3. Explicit ``preset`` (dashboard picker override).
    4. Active ``persona_mode`` (``study_buddy``, ``demo_mode``, ``default``).
    5. Configured ``default_preset`` (fallback ``calm``).
    """
    if custom_caption and custom_caption.strip():
        eff = "calm"
        if is_alert:
            eff = "alert"
        elif preset:
            try:
                eff = normalize_voice_preset(preset)
            except ValueError:
                eff = "calm"
        elif persona_mode:
            eff = PERSONA_TO_PRESET.get(persona_mode.strip().lower(), "calm")
        return eff, custom_caption.strip()

    mood_norm = (mood or "").strip().lower().replace(" ", "_")
    if is_alert or mood_norm in ALERT_MOOD_NAMES:
        return "alert", VOICE_PRESETS["alert"]["caption"]

    if mood_norm:
        if mood_norm in PERSONA_CAPTIONS:
            return PERSONA_TO_PRESET.get(mood_norm, "calm"), PERSONA_CAPTIONS[mood_norm]
        if mood_norm in VOICE_PRESETS:
            return mood_norm, VOICE_PRESETS[mood_norm]["caption"]

    if preset and preset.strip():
        norm_preset = normalize_voice_preset(preset)
        return norm_preset, VOICE_PRESETS[norm_preset]["caption"]

    persona_norm = (persona_mode or "").strip().lower().replace(" ", "_")
    if persona_norm in PERSONA_CAPTIONS and persona_norm != "default":
        return PERSONA_TO_PRESET.get(persona_norm, "calm"), PERSONA_CAPTIONS[persona_norm]

    fallback = "calm"
    try:
        fallback = normalize_voice_preset(default_preset)
    except ValueError:
        pass
    if fallback == "calm" and persona_norm == "default":
        return "calm", PERSONA_CAPTIONS["default"]
    return fallback, VOICE_PRESETS[fallback]["caption"]


def _split_sentences(text: str) -> list[str]:
    """Split English, Hindi, and Marathi text into clean individual sentences."""
    # Ensure a space after Devanagari danda or ?/! when followed immediately by text
    normalized = re.sub(r"([।॥])(?=[^\s।॥])", r"\1 ", text)
    normalized = re.sub(r"([!?])(?=[\u0900-\u097FA-Za-z])", r"\1 ", normalized)
    parts = _SENTENCE_SPLIT_RE.split(normalized.strip())
    sentences: list[str] = []
    for part in parts:
        piece = part.strip()
        if not piece:
            continue
        if sentences and _ABBREV_RE.search(sentences[-1]):
            sentences[-1] = f"{sentences[-1]} {piece}"
        else:
            sentences.append(piece)
    return sentences


def _split_long_sentence(sentence: str, max_chars: int) -> list[str]:
    """Split a single overly long sentence on clause boundaries, then word boundaries."""
    if len(sentence) <= max_chars:
        return [sentence]

    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(sentence) if c.strip()]
    chunks: list[str] = []
    current = ""
    for clause in clauses:
        candidate = f"{current} {clause}".strip() if current else clause
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(clause) <= max_chars:
            current = clause
            continue
        # Clause itself is too long; split cleanly on words
        word_buf = ""
        for word in clause.split():
            cand = f"{word_buf} {word}".strip() if word_buf else word
            if len(cand) <= max_chars:
                word_buf = cand
            else:
                if word_buf:
                    chunks.append(word_buf)
                word_buf = word
        if word_buf:
            current = word_buf
    if current:
        chunks.append(current)
    return chunks


def split_into_sentence_chunks(
    text: str,
    *,
    max_sentences_per_chunk: int = 2,
    max_chars_per_chunk: int = 220,
) -> list[str]:
    """Split replies longer than 2 sentences into short Indic Parler-safe chunks.

    Handles English (``. ! ?``), Hindi/Marathi Devanagari danda (``। ॥``), and
    code-mixed Hinglish/Minglish text while keeping every chunk comfortably under
    Indic Parler-TTS's 30-second audio generation limit.
    """
    cleaned = sanitize_spoken_reply(text)
    if not cleaned:
        return []

    max_sents = max(1, int(max_sentences_per_chunk))
    max_chars = max(40, int(max_chars_per_chunk))

    raw_sentences = _split_sentences(cleaned)
    sentences: list[str] = []
    for sent in raw_sentences:
        sentences.extend(_split_long_sentence(sent, max_chars))

    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for sent in sentences:
        add_len = len(sent) + (1 if buf else 0)
        if buf and (len(buf) >= max_sents or buf_len + add_len > max_chars):
            chunks.append(" ".join(buf))
            buf = [sent]
            buf_len = len(sent)
        else:
            buf.append(sent)
            buf_len += add_len
    if buf:
        chunks.append(" ".join(buf))
    return chunks


def _float_samples_to_wav(samples: Any, sample_rate: int = 24000) -> bytes:
    """Convert a 1D iterable/tensor/numpy array of [-1, 1] floats to 16-bit PCM WAV bytes."""
    if hasattr(samples, "detach"):
        samples = samples.detach().cpu()
    if hasattr(samples, "squeeze"):
        samples = samples.squeeze()
    if hasattr(samples, "tolist"):
        values = samples.tolist()
    else:
        values = list(samples)

    if not values:
        return b""
    # Handle accidentally nested 2D single-channel list
    if isinstance(values[0], (list, tuple)):
        values = list(values[0])

    pcm = bytearray(len(values) * 2)
    for idx, val in enumerate(values):
        clamped = max(-1.0, min(1.0, float(val)))
        struct.pack_into("<h", pcm, idx * 2, int(round(clamped * 32767.0)))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(bytes(pcm))
    return buf.getvalue()


def concat_wav_chunks(wav_chunks: list[bytes], *, pause_ms: int = 120) -> tuple[bytes, int]:
    """Concatenate RIFF/WAVE chunks cleanly with a brief silence pause between chunks."""
    valid = [c for c in wav_chunks if c]
    if not valid:
        return b"", 24000
    if len(valid) == 1:
        try:
            with wave.open(io.BytesIO(valid[0]), "rb") as wf:
                return valid[0], wf.getframerate()
        except wave.Error:
            return valid[0], 24000

    params = None
    frames_parts: list[bytes] = []
    sample_rate = 24000
    for chunk in valid:
        try:
            with wave.open(io.BytesIO(chunk), "rb") as wf:
                if params is None:
                    params = wf.getparams()
                    sample_rate = wf.getframerate()
                    silence = b"\x00" * (
                        int(sample_rate * max(0, pause_ms) / 1000.0)
                        * wf.getnchannels()
                        * wf.getsampwidth()
                    )
                else:
                    if silence and (
                        wf.getnchannels() == params.nchannels
                        and wf.getsampwidth() == params.sampwidth
                        and wf.getframerate() == params.framerate
                    ):
                        frames_parts.append(silence)
                frames_parts.append(wf.readframes(wf.getnframes()))
        except wave.Error:
            # Non-WAV bytes (e.g., mock payload or MP3): fall back to raw join
            return b"".join(valid), sample_rate

    if params is None:
        return b"".join(valid), sample_rate

    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(params.nchannels)
        wf.setsampwidth(params.sampwidth)
        wf.setframerate(params.framerate)
        for part in frames_parts:
            wf.writeframes(part)
    return out.getvalue(), sample_rate


def _build_cache_key(
    text: str,
    language_code: str,
    caption: str,
    backend: str,
) -> tuple[str, str, str, str]:
    norm_text = re.sub(r"\s+", " ", text.strip().lower())
    cap_hash = hashlib.blake2b(caption.strip().lower().encode("utf-8"), digest_size=8).hexdigest()
    return (norm_text, language_code, cap_hash, backend)


@dataclass(frozen=True)
class _CacheEntry:
    audio_bytes: bytes
    codec: str
    sample_rate: int
    backend_used: str
    preset: str
    caption: str


class LRUAudioCache:
    """Thread-safe in-memory LRU cache for common short spoken replies."""

    def __init__(self, max_entries: int = 128, *, max_phrase_chars: int = 160) -> None:
        self.max_entries = max(0, int(max_entries))
        self.max_phrase_chars = max(16, int(max_phrase_chars))
        self._store: OrderedDict[tuple[str, str, str, str], _CacheEntry] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def is_cacheable(self, text: str) -> bool:
        return self.max_entries > 0 and 0 < len(text.strip()) <= self.max_phrase_chars

    def get(
        self,
        text: str,
        language_code: str,
        caption: str,
        backend: str,
    ) -> _CacheEntry | None:
        if not self.is_cacheable(text):
            return None
        key = _build_cache_key(text, language_code, caption, backend)
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.misses += 1
                return None
            self._store.move_to_end(key)
            self.hits += 1
            return entry

    def put(
        self,
        text: str,
        language_code: str,
        caption: str,
        backend: str,
        entry: _CacheEntry,
    ) -> None:
        if not self.is_cacheable(text) or not entry.audio_bytes:
            return
        key = _build_cache_key(text, language_code, caption, backend)
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = entry
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)
                self.evictions += 1

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "size": len(self._store),
                "max_entries": self.max_entries,
                "hits": self.hits,
                "misses": self.misses,
                "evictions": self.evictions,
            }


def _check_cuda_free_mb() -> int | None:
    """Return free CUDA VRAM in MB if torch+CUDA are available, else None."""
    try:
        import torch  # type: ignore[import-not-found]
    except ImportError:
        return None
    if not getattr(torch, "cuda", None) or not torch.cuda.is_available():
        return None
    try:
        free_bytes, _total_bytes = torch.cuda.mem_get_info()
        return int(free_bytes // (1024 * 1024))
    except Exception:  # noqa: BLE001
        return None


class IndicParlerBackend:
    """Wraps ``ai4bharat/indic-parler-tts`` via ``parler_tts`` + ``transformers``."""

    def __init__(
        self,
        model_id: str = "ai4bharat/indic-parler-tts",
        *,
        min_free_vram_mb: int = 1024,
        device: str | None = None,
        model: Any | None = None,
        tokenizer: Any | None = None,
        description_tokenizer: Any | None = None,
        synth_fn: Callable[[str, str], tuple[bytes, int]] | None = None,
        free_vram_fn: Callable[[], int | None] | None = None,
    ) -> None:
        self.model_id = model_id
        self.min_free_vram_mb = max(0, int(min_free_vram_mb))
        self._explicit_device = device
        self.device = device or "cpu"
        self._model = model
        self._tokenizer = tokenizer
        self._desc_tokenizer = description_tokenizer
        self._synth_fn = synth_fn
        self._free_vram_fn = free_vram_fn or _check_cuda_free_mb
        self._load_lock = threading.Lock()

    def ensure_vram_ok(self) -> None:
        """Raise LowGPUMemoryError when CUDA is present but free VRAM is tight."""
        if self.min_free_vram_mb <= 0:
            return
        free_mb = self._free_vram_fn()
        if free_mb is not None and free_mb < self.min_free_vram_mb:
            raise LowGPUMemoryError(
                f"GPU free VRAM ({free_mb} MB) is below EXPRESSIVE_TTS_MIN_FREE_VRAM_MB "
                f"({self.min_free_vram_mb} MB)."
            )

    def _select_device(self) -> str:
        if self._explicit_device:
            return self._explicit_device
        free_mb = self._free_vram_fn()
        if free_mb is not None:
            if free_mb < self.min_free_vram_mb:
                raise LowGPUMemoryError(
                    f"GPU free VRAM ({free_mb} MB) is below minimum ({self.min_free_vram_mb} MB)."
                )
            return "cuda"
        return "cpu"

    def _ensure_loaded(self) -> None:
        if self._model is not None and self._tokenizer is not None and self._desc_tokenizer is not None:
            return
        with self._load_lock:
            if self._model is not None and self._tokenizer is not None and self._desc_tokenizer is not None:
                return
            self.device = self._select_device()
            try:
                from parler_tts import ParlerTTSForConditionalGeneration  # type: ignore[import-not-found]
                from transformers import AutoTokenizer  # type: ignore[import-not-found]
            except ImportError as exc:
                raise ExpressiveTTSError(
                    "Indic Parler-TTS backend requires 'parler_tts' and 'transformers'. "
                    "Install optional deps or set EXPRESSIVE_TTS_BACKEND=edge_tts."
                ) from exc

            logger.info("Loading Indic Parler-TTS model '%s' on %s...", self.model_id, self.device)
            model = ParlerTTSForConditionalGeneration.from_pretrained(self.model_id).to(self.device)
            tokenizer = AutoTokenizer.from_pretrained(self.model_id)
            desc_name = getattr(getattr(model, "config", None), "text_encoder", None)
            desc_model_id = getattr(desc_name, "_name_or_path", None) or self.model_id
            desc_tokenizer = AutoTokenizer.from_pretrained(desc_model_id)
            self._model = model
            self._tokenizer = tokenizer
            self._desc_tokenizer = desc_tokenizer

    def synthesize_chunk(self, text: str, caption: str) -> tuple[bytes, int]:
        """Synthesize one short chunk with a natural-language tone caption."""
        self.ensure_vram_ok()
        if self._synth_fn is not None:
            return self._synth_fn(text, caption)

        self._ensure_loaded()
        assert self._model is not None
        assert self._tokenizer is not None
        assert self._desc_tokenizer is not None

        desc_inputs = self._desc_tokenizer(caption, return_tensors="pt")
        prompt_inputs = self._tokenizer(text, return_tensors="pt")
        if hasattr(desc_inputs, "to"):
            desc_inputs = desc_inputs.to(self.device)
        if hasattr(prompt_inputs, "to"):
            prompt_inputs = prompt_inputs.to(self.device)

        generation = self._model.generate(
            input_ids=desc_inputs["input_ids"],
            attention_mask=desc_inputs.get("attention_mask"),
            prompt_input_ids=prompt_inputs["input_ids"],
            prompt_attention_mask=prompt_inputs.get("attention_mask"),
        )
        sample_rate = int(getattr(getattr(self._model, "config", None), "sampling_rate", 24000))
        wav_bytes = _float_samples_to_wav(generation, sample_rate=sample_rate)
        if not wav_bytes:
            raise ExpressiveTTSError("Indic Parler-TTS returned empty audio.")
        return wav_bytes, sample_rate


class IndicF5Backend:
    """Optional plugin wrapping ``ai4bharat/IndicF5`` with strict consent gating.

    Requires ``VOICE_CLONE_CONSENT_CONFIRMED=true`` and a local 5-10s reference clip
    plus its exact transcript before loading any model weights or running inference.
    """

    def __init__(
        self,
        model_id: str = "ai4bharat/IndicF5",
        *,
        ref_audio_path: str = "",
        ref_text: str = "",
        consent_confirmed: bool = False,
        model: Any | None = None,
        synth_fn: Callable[[str, str, str], tuple[bytes, int]] | None = None,
    ) -> None:
        self.model_id = model_id
        self.ref_audio_path = (ref_audio_path or "").strip()
        self.ref_text = (ref_text or "").strip()
        self.consent_confirmed = consent_confirmed is True
        self._model = model
        self._synth_fn = synth_fn
        self._load_lock = threading.Lock()

    def verify_consent(self) -> None:
        """Refuse to load or synthesize unless explicit voice-clone consent is confirmed."""
        if self.consent_confirmed is not True:
            raise VoiceCloneConsentError(
                "IndicF5 voice cloning is blocked. Set VOICE_CLONE_CONSENT_CONFIRMED=true "
                "in .env only after confirming the speaker's explicit permission."
            )

    def _validate_reference_clip(self) -> Path:
        if not self.ref_audio_path:
            raise ExpressiveTTSError("INDICF5_REF_AUDIO_PATH is not configured in .env.")
        clip = Path(self.ref_audio_path)
        if not clip.is_file():
            raise ExpressiveTTSError(f"IndicF5 reference audio file not found: {clip}")
        if not self.ref_text:
            raise ExpressiveTTSError("INDICF5_REF_TEXT transcript is required for IndicF5.")
        if clip.suffix.lower() == ".wav":
            try:
                with wave.open(str(clip), "rb") as wf:
                    duration_s = wf.getnframes() / max(1, wf.getframerate())
                if duration_s < 4.5 or duration_s > 12.0:
                    logger.warning(
                        "IndicF5 reference clip duration %.1fs is outside the recommended 5-10s window.",
                        duration_s,
                    )
            except wave.Error:
                pass
        return clip

    def load(self) -> None:
        """Load the IndicF5 model (always checks consent flag first)."""
        self.verify_consent()
        self._validate_reference_clip()
        if self._model is not None or self._synth_fn is not None:
            return
        with self._load_lock:
            if self._model is not None:
                return
            try:
                from transformers import AutoModel  # type: ignore[import-not-found]
            except ImportError as exc:
                raise ExpressiveTTSError(
                    "IndicF5 backend requires 'transformers' (and IndicF5 optional dependencies)."
                ) from exc
            logger.info("Loading consent-confirmed IndicF5 model '%s'...", self.model_id)
            self._model = AutoModel.from_pretrained(self.model_id, trust_remote_code=True)

    def synthesize_chunk(self, text: str) -> tuple[bytes, int]:
        """Synthesize one chunk using the speaker-consented local reference clip."""
        self.verify_consent()
        clip = self._validate_reference_clip()
        if self._synth_fn is not None:
            return self._synth_fn(text, str(clip), self.ref_text)

        self.load()
        assert self._model is not None
        audio = self._model(text, ref_audio_path=str(clip), ref_text=self.ref_text)
        sample_rate = 24000
        if isinstance(audio, tuple) and len(audio) == 2:
            samples, sample_rate = audio[0], int(audio[1])
        else:
            samples = audio
        wav_bytes = _float_samples_to_wav(samples, sample_rate=sample_rate)
        if not wav_bytes:
            raise ExpressiveTTSError("IndicF5 returned empty audio.")
        return wav_bytes, sample_rate


class ExpressiveTTSEngine:
    """Orchestrates expressive local Indian-language TTS, chunking, caching, and fallbacks."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        db_path: str | Path | None = None,
        indic_parler: IndicParlerBackend | None = None,
        indicf5: IndicF5Backend | None = None,
        edge_synth_fn: Callable[[str, str], Any] | None = None,
        sarvam_tts_client: SarvamTTSClient | None = None,
        cache: LRUAudioCache | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.cache = cache or LRUAudioCache(max_entries=self.settings.expressive_tts_cache_size)
        self.indic_parler = indic_parler or IndicParlerBackend(
            model_id=self.settings.indic_parler_model,
            min_free_vram_mb=self.settings.expressive_tts_min_free_vram_mb,
        )
        self.indicf5 = indicf5 or IndicF5Backend(
            model_id=self.settings.indicf5_model,
            ref_audio_path=self.settings.indicf5_ref_audio_path,
            ref_text=self.settings.indicf5_ref_text,
            consent_confirmed=self.settings.voice_clone_consent_confirmed,
        )
        self._edge_synth_fn = edge_synth_fn
        self._sarvam_tts_client = sarvam_tts_client
        self._db_path = Path(db_path) if db_path else None
        self._conn: sqlite3.Connection | None = None
        self._db_lock = threading.Lock()
        try:
            self._active_preset = normalize_voice_preset(self.settings.expressive_tts_default_preset)
        except ValueError:
            self._active_preset = "calm"
        if self._db_path is not None:
            self._init_db()

    def _init_db(self) -> None:
        assert self._db_path is not None
        if self._db_path.parent and str(self._db_path.parent) not in {".", ""}:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._db_lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_preferences (
                    pref_key TEXT PRIMARY KEY,
                    pref_value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            row = self._conn.execute(
                "SELECT pref_value FROM app_preferences WHERE pref_key = 'voice_preset'"
            ).fetchone()
            if row and row["pref_value"] in VOICE_PRESETS:
                self._active_preset = str(row["pref_value"])

    def close(self) -> None:
        with self._db_lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @staticmethod
    def list_presets() -> list[dict[str, str]]:
        return [dict(v) for v in VOICE_PRESETS.values()]

    def get_active_preset(self) -> str:
        return self._active_preset

    def set_active_preset(self, preset: str) -> dict[str, Any]:
        resolved = normalize_voice_preset(preset)
        self._active_preset = resolved
        if self._conn is not None:
            with self._db_lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO app_preferences (pref_key, pref_value, updated_at)
                    VALUES ('voice_preset', ?, ?)
                    ON CONFLICT(pref_key) DO UPDATE SET
                        pref_value = excluded.pref_value,
                        updated_at = excluded.updated_at
                    """,
                    (resolved, utc_now_iso()),
                )
        return {"ok": True, **VOICE_PRESETS[resolved]}

    def status(self) -> dict[str, Any]:
        return {
            "active": self._active_preset,
            "backend": self._resolve_backend(None),
            "presets": self.list_presets(),
            "cache": self.cache.stats(),
            "voice_clone_consent_confirmed": bool(self.indicf5.consent_confirmed),
        }

    def _resolve_backend(self, override: str | None) -> str:
        raw = (override or self.settings.expressive_tts_backend or "edge_tts").strip().lower()
        aliases = {
            "parler": "indic_parler",
            "indic-parler": "indic_parler",
            "indic_parler_tts": "indic_parler",
            "f5": "indicf5",
            "indic-f5": "indicf5",
            "edge": "edge_tts",
            "edge-tts": "edge_tts",
        }
        resolved = aliases.get(raw, raw)
        if resolved not in VALID_BACKENDS:
            raise ExpressiveTTSError(
                f"Unknown EXPRESSIVE_TTS_BACKEND '{raw}'. Valid options: {', '.join(VALID_BACKENDS)}."
            )
        return resolved

    async def _run_indic_parler(self, chunks: list[str], caption: str) -> tuple[bytes, str, int]:
        def _sync() -> tuple[bytes, int]:
            wav_parts: list[bytes] = []
            sample_rate = 24000
            for chunk in chunks:
                wav, sr = self.indic_parler.synthesize_chunk(chunk, caption)
                wav_parts.append(wav)
                sample_rate = sr
            return concat_wav_chunks(wav_parts) if len(wav_parts) > 1 else (wav_parts[0], sample_rate)

        audio, sr = await asyncio.to_thread(_sync)
        return audio, "wav", sr

    async def _run_indicf5(self, chunks: list[str]) -> tuple[bytes, str, int]:
        # Fail fast on missing speaker consent BEFORE thread dispatch or fallback
        self.indicf5.verify_consent()

        def _sync() -> tuple[bytes, int]:
            wav_parts: list[bytes] = []
            sample_rate = 24000
            for chunk in chunks:
                wav, sr = self.indicf5.synthesize_chunk(chunk)
                wav_parts.append(wav)
                sample_rate = sr
            return concat_wav_chunks(wav_parts) if len(wav_parts) > 1 else (wav_parts[0], sample_rate)

        audio, sr = await asyncio.to_thread(_sync)
        return audio, "wav", sr

    async def _run_edge_tts(self, text: str, language_code: str) -> tuple[bytes, str, int]:
        _bcp47, voice = select_edge_voice(language_code)
        if self._edge_synth_fn is not None:
            audio = await self._edge_synth_fn(text, voice)
        else:
            audio = await _synthesize_edge_tts(text, voice)
        if not audio:
            raise ExpressiveTTSError("edge-tts returned empty audio.")
        return bytes(audio), "mp3", 24000

    async def _run_sarvam_fallback(self, text: str, language_code: str) -> tuple[bytes, str, int]:
        if self._sarvam_tts_client is None and not self.settings.sarvam_api_key:
            raise ExpressiveTTSError("Sarvam fallback unavailable: SARVAM_API_KEY is not configured.")
        client = self._sarvam_tts_client or SarvamTTSClient(self.settings)
        res = await client.synthesize(text, language=language_code)
        return res.audio_bytes, res.codec, res.sample_rate

    async def synthesize(
        self,
        text: str,
        language_code: str | LanguageCode = "en-IN",
        *,
        preset: str | None = None,
        persona_mode: str | None = None,
        mood: str | None = None,
        is_alert: bool = False,
        custom_caption: str | None = None,
        backend_override: str | None = None,
        timeout_seconds: float | None = None,
        use_cache: bool = True,
    ) -> ExpressiveTTSResult:
        """Synthesize Marathi, Hindi, or English speech with tone control, chunking, and caching."""
        start = time.perf_counter()
        cleaned = sanitize_spoken_reply(text)
        if not cleaned:
            raise ExpressiveTTSError("Cannot synthesize empty text.")

        norm_lang = normalize_tts_lang(language_code)
        backend = self._resolve_backend(backend_override)

        # Resolve tone caption: alert/mood > explicit preset > persona mode > active dashboard preset
        effective_preset, caption = select_tone_caption(
            preset=preset,
            persona_mode=persona_mode,
            mood=mood,
            is_alert=is_alert,
            custom_caption=custom_caption,
            default_preset=self._active_preset,
        )

        # If using indicf5, enforce consent immediately before cache lookup or fallback
        if backend == "indicf5":
            self.indicf5.verify_consent()

        chunks = split_into_sentence_chunks(
            cleaned,
            max_sentences_per_chunk=2,
            max_chars_per_chunk=self.settings.indic_parler_max_chars_per_chunk,
        )

        # 1. Fast in-memory LRU cache lookup for short phrases
        if use_cache:
            cached = self.cache.get(cleaned, norm_lang, caption, backend)
            if cached is not None:
                return ExpressiveTTSResult(
                    audio_bytes=cached.audio_bytes,
                    codec=cached.codec,
                    sample_rate=cached.sample_rate,
                    language_code=norm_lang,
                    backend_used=cached.backend_used,
                    preset=cached.preset,
                    caption=cached.caption,
                    chunks=chunks,
                    cached=True,
                    latency_ms=(time.perf_counter() - start) * 1000.0,
                )

        timeout_s = (
            float(timeout_seconds)
            if timeout_seconds is not None
            else float(self.settings.expressive_tts_timeout_seconds)
        )

        fallback_used = False
        fallback_reason = ""
        backend_used = backend
        audio_bytes = b""
        codec = "wav"
        sample_rate = 24000

        # 2. Primary backend execution with configurable timeout
        try:
            if backend == "indic_parler":
                audio_bytes, codec, sample_rate = await asyncio.wait_for(
                    self._run_indic_parler(chunks, caption),
                    timeout=timeout_s,
                )
            elif backend == "indicf5":
                audio_bytes, codec, sample_rate = await asyncio.wait_for(
                    self._run_indicf5(chunks),
                    timeout=timeout_s,
                )
            else:
                audio_bytes, codec, sample_rate = await asyncio.wait_for(
                    self._run_edge_tts(cleaned, norm_lang),
                    timeout=timeout_s,
                )
        except VoiceCloneConsentError:
            # Never mask missing voice-cloning consent behind a fallback
            raise
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, asyncio.TimeoutError):
                fallback_reason = f"{backend} timed out after {timeout_s:.1f}s"
            else:
                fallback_reason = f"{backend} failed: {exc}"
            logger.warning("Expressive TTS fallback triggered (%s).", fallback_reason)
            fallback_used = True

            # 3. Fallback chain: edge-tts (zero cloud billing) -> Sarvam AI
            last_err: Exception = exc
            if backend != "edge_tts":
                try:
                    audio_bytes, codec, sample_rate = await self._run_edge_tts(cleaned, norm_lang)
                    backend_used = "edge_tts"
                except Exception as edge_exc:  # noqa: BLE001
                    last_err = edge_exc
                    logger.warning("edge-tts fallback failed (%s); trying Sarvam fallback.", edge_exc)
                    audio_bytes, codec, sample_rate = await self._try_sarvam_or_raise(
                        cleaned, norm_lang, last_err, fallback_reason
                    )
                    backend_used = "sarvam"
            else:
                audio_bytes, codec, sample_rate = await self._try_sarvam_or_raise(
                    cleaned, norm_lang, last_err, fallback_reason
                )
                backend_used = "sarvam"

        # 4. Cache short replies under primary backend key (only when primary succeeded)
        if use_cache and not fallback_used and audio_bytes:
            self.cache.put(
                cleaned,
                norm_lang,
                caption,
                backend,
                _CacheEntry(
                    audio_bytes=audio_bytes,
                    codec=codec,
                    sample_rate=sample_rate,
                    backend_used=backend_used,
                    preset=effective_preset,
                    caption=caption,
                ),
            )

        return ExpressiveTTSResult(
            audio_bytes=audio_bytes,
            codec=codec,
            sample_rate=sample_rate,
            language_code=norm_lang,
            backend_used=backend_used,
            preset=effective_preset,
            caption=caption,
            chunks=chunks,
            cached=False,
            fallback_used=fallback_used,
            fallback_reason=fallback_reason,
            latency_ms=(time.perf_counter() - start) * 1000.0,
        )

    async def _try_sarvam_or_raise(
        self,
        text: str,
        language_code: str,
        prior_exc: Exception,
        reason: str,
    ) -> tuple[bytes, str, int]:
        try:
            return await self._run_sarvam_fallback(text, language_code)
        except (ExpressiveTTSError, SarvamTTSError) as sarvam_exc:
            raise ExpressiveTTSError(
                f"All TTS backends failed ({reason}; prior={prior_exc}; sarvam={sarvam_exc})."
            ) from sarvam_exc
