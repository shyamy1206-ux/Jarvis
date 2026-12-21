"""Thread-safe FIFO speech playback queue for Windows PC.

Primary voice: Sarvam AI TTS (supports ``bulbul:v4-flash`` / ``bulbul:v3`` via ``SARVAM_TTS_MODEL``).
Fallback: On any Sarvam error (missing key, no internet, timeout, HTTP 402 out-of-credits),
logs the exact error clearly and automatically falls back to offline ``pyttsx3``.

All queued replies play strictly in order without dropping or cutting each other off.
Pass ``wait=True`` for short confirmations (e.g. "Putting your PC to sleep") so audio
finishes playing before the action executes.
"""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import queue
import tempfile
import threading
from dataclasses import dataclass
from typing import Any, Callable

from brain.config import Settings, get_settings
from brain.language import sanitize_spoken_reply
from brain.sarvam_tts import SarvamTTSClient, SarvamTTSError

logger = logging.getLogger("jarvis.tts")


@dataclass
class _SpeechJob:
    text: str
    language: str
    done: threading.Event


def build_action_confirmation_phrase(tool_name: str, args: dict[str, Any] | None = None, lang: str = "en") -> str:
    """Return a concise spoken confirmation phrase to speak right before running a safe action."""
    a = args or {}
    t = (tool_name or "").strip().lower()
    if t in {"open_application", "pc_open_app"}:
        app = str(a.get("app_name") or a.get("app") or "the app").strip()
        return f"Opening {app} now."
    if t in {"pc_focus_window"}:
        title = str(a.get("title_contains") or "the window").strip()
        return f"Switching to {title}."
    if t in {"lock_or_shutdown", "pc_lock_or_shutdown"}:
        act = str(a.get("action") or a.get("mode") or "").strip().lower()
        if act == "sleep":
            return "Putting your PC to sleep."
        if act == "lock":
            return "Locking your PC now."
    if t in {"set_volume", "pc_set_volume"}:
        if "level" in a:
            return f"Setting volume to {a['level']} percent."
        act = str(a.get("action") or "").strip().lower()
        if act == "mute":
            return "Toggling mute."
        return f"Adjusting volume {act}."
    if t == "set_brightness":
        return f"Setting brightness to {a.get('level', '')} percent.".replace("  ", " ")
    if t == "media_control":
        act = str(a.get("action") or "").strip().lower()
        if act in {"play", "pause", "toggle"}:
            return "Toggling media playback."
        return f"Media {act}."
    return ""


def _play_audio_bytes_sync(audio_bytes: bytes, codec: str = "wav") -> None:
    """Play WAV bytes synchronously on Windows using built-in winsound."""
    if not audio_bytes:
        return
    if platform.system() != "Windows":
        logger.debug("Non-Windows platform: skipping winsound playback (%d bytes, %s).", len(audio_bytes), codec)
        return
    import winsound

    if codec.lower() == "wav":
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(audio_bytes)
            tmp_path = tmp.name
        try:
            winsound.PlaySound(tmp_path, winsound.SND_FILENAME)
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    else:
        raise RuntimeError(f"Unsupported codec '{codec}' for winsound playback; use 'wav'.")


def _speak_pyttsx3_sync(text: str) -> None:
    """Speak text synchronously offline using pyttsx3."""
    import pyttsx3

    engine = pyttsx3.init()
    engine.say(text)
    engine.runAndWait()


def synthesize_and_play_sync(
    text: str,
    *,
    language: str = "en-IN",
    settings: Settings | None = None,
    sarvam_synth_fn: Callable[[str, str], bytes] | None = None,
    play_fn: Callable[[bytes, str], None] | None = None,
    offline_speak_fn: Callable[[str], None] | None = None,
) -> str:
    """Speak text via Sarvam TTS primary, automatically falling back to offline pyttsx3.

    Returns the engine used: ``"sarvam"`` or ``"pyttsx3"`` or ``"skipped"``.
    """
    cleaned = sanitize_spoken_reply(text)
    if not cleaned:
        return "skipped"

    cfg = settings or get_settings()
    if getattr(cfg, "quiet_mode", False):
        logger.info("[TTS] Skipped (Quiet Mode / Mute is ON): %s", cleaned[:60])
        return "skipped"

    _play = play_fn or _play_audio_bytes_sync
    _offline = offline_speak_fn or _speak_pyttsx3_sync

    sarvam_error: str | None = None
    if sarvam_synth_fn is not None:
        try:
            audio = sarvam_synth_fn(cleaned, language)
            _play(audio, "wav")
            logger.info("[TTS] Spoken via sarvam (%s): %s", language, cleaned[:60])
            return "sarvam"
        except Exception as exc:  # noqa: BLE001
            sarvam_error = f"{type(exc).__name__}: {exc}"
    elif cfg.sarvam_api_key:
        try:
            client = SarvamTTSClient(cfg, timeout_seconds=10.0, max_retries=1)
            result = asyncio.run(
                client.synthesize(
                    cleaned,
                    language=language,
                    codec="wav",
                )
            )
            _play(result.audio_bytes, result.codec)
            logger.info("[TTS] Spoken via sarvam/%s (%s): %s", cfg.sarvam_tts_model, language, cleaned[:60])
            return "sarvam"
        except (SarvamTTSError, Exception) as exc:  # noqa: BLE001
            sarvam_error = f"{type(exc).__name__}: {exc}"
    else:
        sarvam_error = "SARVAM_API_KEY is not configured"

    logger.warning(
        "[TTS] Sarvam AI TTS failed (%s). Falling back to offline pyttsx3 voice.",
        sarvam_error,
    )
    try:
        _offline(cleaned)
        logger.info("[TTS] Spoken via offline pyttsx3 fallback: %s", cleaned[:60])
        return "pyttsx3"
    except Exception as exc:  # noqa: BLE001
        logger.error("[TTS] Offline pyttsx3 fallback ALSO failed (%s: %s).", type(exc).__name__, exc)
        return "error"


class SpeechQueue:
    """Thread-safe FIFO queue ensuring spoken replies play strictly in order."""

    def __init__(self) -> None:
        self._queue: queue.Queue[_SpeechJob | None] = queue.Queue()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, name="jarvis-tts-queue", daemon=True)
                self._worker.start()

    def _run(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                self._queue.task_done()
                return
            try:
                synthesize_and_play_sync(job.text, language=job.language)
            except Exception as exc:  # noqa: BLE001
                logger.error("[TTS] SpeechQueue worker error: %s", exc)
            finally:
                job.done.set()
                self._queue.task_done()

    def enqueue(
        self,
        text: str,
        *,
        language: str = "en-IN",
        wait: bool = False,
        timeout: float = 15.0,
    ) -> bool:
        """Add text to the FIFO speech queue.

        If ``wait=True``, blocks until this utterance has finished playing
        (useful before sleeping the PC so the audio doesn't get cut off).
        """
        cleaned = sanitize_spoken_reply(text)
        if not cleaned:
            return False
        cfg = get_settings()
        if getattr(cfg, "quiet_mode", False):
            logger.info("[TTS] Quiet Mode ON — skipping queued reply: %s", cleaned[:60])
            return False
        if not getattr(cfg, "always_speak_replies", True):
            return False
        self._ensure_worker()
        done = threading.Event()
        self._queue.put(_SpeechJob(text=cleaned, language=language, done=done))
        if wait:
            return done.wait(timeout=timeout)
        return True

    def wait_all(self, timeout: float = 15.0) -> None:
        """Wait until currently queued utterances have finished."""
        done = threading.Event()
        self._ensure_worker()
        self._queue.put(_SpeechJob(text="", language="en-IN", done=done))
        done.wait(timeout=timeout)


_GLOBAL_SPEECH_QUEUE = SpeechQueue()


def get_speech_queue() -> SpeechQueue:
    return _GLOBAL_SPEECH_QUEUE


def speak_reply(text: str, *, language: str = "en-IN", wait: bool = False, timeout: float = 15.0) -> bool:
    """Convenience helper to enqueue a spoken reply on the global Windows FIFO speech queue."""
    return _GLOBAL_SPEECH_QUEUE.enqueue(text, language=language, wait=wait, timeout=timeout)
