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
from brain.tts_stream import SARVAM_STREAM_MODEL, SarvamTTSStreamClient, split_sentences_for_streaming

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


def _play_audio_bytes_sync(
    audio_bytes: bytes,
    codec: str = "wav",
    *,
    cancel_event: threading.Event | None = None,
) -> None:
    """Play WAV bytes synchronously on Windows using built-in winsound (cancellable)."""
    if not audio_bytes or (cancel_event is not None and cancel_event.is_set()):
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


def _stop_active_audio_sync() -> None:
    """Immediately stop any active Windows winsound playback."""
    if platform.system() != "Windows":
        return
    try:
        import winsound

        winsound.PlaySound(None, 0)
    except Exception:  # noqa: BLE001
        pass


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
    sarvam_stream_fn: Callable[[list[str], str], list[bytes]] | None = None,
    play_fn: Callable[[bytes, str], None] | None = None,
    offline_speak_fn: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> str:
    """Speak text via Sarvam streaming WebSocket primary, falling back to REST then offline pyttsx3.

    Returns the engine used: ``"sarvam_stream"``, ``"sarvam"``, ``"pyttsx3"``, ``"cancelled"``, or ``"skipped"``.
    """
    cleaned = sanitize_spoken_reply(text)
    if not cleaned:
        return "skipped"
    if cancel_event is not None and cancel_event.is_set():
        return "cancelled"

    cfg = settings or get_settings()
    if getattr(cfg, "quiet_mode", False):
        logger.info("[TTS] Skipped (Quiet Mode / Mute is ON): %s", cleaned[:60])
        return "skipped"

    _play = play_fn or _play_audio_bytes_sync
    _offline = offline_speak_fn or _speak_pyttsx3_sync
    sentences = split_sentences_for_streaming(cleaned)

    sarvam_error: str | None = None
    # 1. Preferred low-latency WebSocket streaming (bulbul:v4-flash)
    if sarvam_stream_fn is not None:
        try:
            chunks = sarvam_stream_fn(sentences, language)
            for chunk in chunks:
                if cancel_event is not None and cancel_event.is_set():
                    _stop_active_audio_sync()
                    return "cancelled"
                _play(chunk, "wav")
            logger.info("[TTS] Streamed via sarvam_stream (%s): %s", language, cleaned[:60])
            return "sarvam_stream"
        except Exception as exc:  # noqa: BLE001
            sarvam_error = f"WS {type(exc).__name__}: {exc}"
            logger.info("[TTS] Sarvam WebSocket streaming unavailable (%s); falling back to REST.", sarvam_error)
    elif sarvam_synth_fn is None and cfg.sarvam_api_key and (cfg.sarvam_tts_model or "").strip().lower() == SARVAM_STREAM_MODEL:
        try:
            async def _run_stream() -> list[bytes]:
                ws_client = SarvamTTSStreamClient(cfg, timeout_seconds=10.0)
                async_cancel = asyncio.Event()
                out: list[bytes] = []
                async for audio_chunk in ws_client.stream_audio(
                    sentences,
                    language=language,
                    codec="wav",
                    cancel_event=async_cancel,
                ):
                    if cancel_event is not None and cancel_event.is_set():
                        async_cancel.set()
                        break
                    out.append(audio_chunk)
                return out

            chunks = asyncio.run(_run_stream())
            if cancel_event is not None and cancel_event.is_set():
                return "cancelled"
            if chunks:
                for chunk in chunks:
                    if cancel_event is not None and cancel_event.is_set():
                        _stop_active_audio_sync()
                        return "cancelled"
                    _play(chunk, "wav")
                logger.info("[TTS] Streamed via sarvam/%s WS (%s): %s", cfg.sarvam_tts_model, language, cleaned[:60])
                return "sarvam_stream"
        except Exception as exc:  # noqa: BLE001
            sarvam_error = f"WS {type(exc).__name__}: {exc}"
            logger.info("[TTS] Sarvam WS streaming failed (%s); falling back to REST.", sarvam_error)

    if cancel_event is not None and cancel_event.is_set():
        return "cancelled"

    # 2. Standard Sarvam REST TTS fallback
    if sarvam_synth_fn is not None:
        try:
            audio = sarvam_synth_fn(cleaned, language)
            if cancel_event is not None and cancel_event.is_set():
                return "cancelled"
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
            if cancel_event is not None and cancel_event.is_set():
                return "cancelled"
            _play(result.audio_bytes, result.codec)
            logger.info("[TTS] Spoken via sarvam/%s (%s): %s", cfg.sarvam_tts_model, language, cleaned[:60])
            return "sarvam"
        except (SarvamTTSError, Exception) as exc:  # noqa: BLE001
            sarvam_error = f"{type(exc).__name__}: {exc}"
    else:
        sarvam_error = "SARVAM_API_KEY is not configured"

    if cancel_event is not None and cancel_event.is_set():
        return "cancelled"

    # 3. Local offline pyttsx3 fallback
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
        self._cancel_event = threading.Event()

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, name="jarvis-tts-queue", daemon=True)
                self._worker.start()

    def interrupt(self) -> int:
        """Immediately cancel active TTS playback and drain any queued speech jobs."""
        self._cancel_event.set()
        _stop_active_audio_sync()
        drained = 0
        while True:
            try:
                job = self._queue.get_nowait()
            except queue.Empty:
                break
            if job is not None:
                job.done.set()
                drained += 1
            self._queue.task_done()
        return drained

    def _run(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                self._queue.task_done()
                return
            try:
                self._cancel_event.clear()
                synthesize_and_play_sync(job.text, language=job.language, cancel_event=self._cancel_event)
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
