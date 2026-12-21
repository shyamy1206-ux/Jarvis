"""Hands-free single-word 'Jarvis' wake-word listener for Windows.

Features:
- Detects ONLY the single word "Jarvis" (NOT "Hey Jarvis") completely offline
  and locally so room audio never leaves the PC until "Jarvis" is triggered.
- Engine priority:
  1. ``sherpa-onnx`` offline KeywordSpotter (when a local KWS model directory is installed)
  2. ``faster-whisper`` local CPU VAD-gated spotter (offline, whole-word "jarvis")
- Supports both speaking styles:
  - Pause style: "Jarvis" -> soft chime -> speak command -> 1.3s silence auto-sends.
  - One-breath style: "Jarvis, open Notepad" -> strips "Jarvis", sends "open Notepad".
- Echo guard: pauses wake listening while J.A.R.V.I.S. speaks, resumes 0.5s after playback.
- Mic disconnect resilience: logs and retries on USB-C / Bluetooth mic unplug or device change.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import struct
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

from pc_agent.audio_io import pcm16_to_wav_bytes
from pc_agent.mic_client import (
    build_audio_payload,
    build_text_payload,
    default_ws_voice_url,
    send_voice_request,
)
from pc_agent.wake_word import WakeWordMatcher

logger = logging.getLogger(__name__)


class HandsFreeState(str, Enum):
    """Live hands-free state mirrored in the center orb status label."""

    WAITING = "waiting"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    PAUSED = "paused"


STATUS_LABELS: dict[HandsFreeState, str] = {
    HandsFreeState.WAITING: 'LISTENING FOR "JARVIS"',
    HandsFreeState.LISTENING: "LISTENING...",
    HandsFreeState.THINKING: "THINKING...",
    HandsFreeState.SPEAKING: "SPEAKING...",
    HandsFreeState.PAUSED: "MIC PAUSED",
}


def status_label_for(state: HandsFreeState) -> str:
    """Return the exact HUD status line label for a hands-free state."""
    return STATUS_LABELS.get(state, 'LISTENING FOR "JARVIS"')


@dataclass
class WakeWordConfig:
    """Settings for offline single-word 'Jarvis' + VAD hands-free loop."""

    wake_word: str = "jarvis"
    engine: str = "auto"  # "auto" | "sherpa_onnx" | "faster_whisper"
    sensitivity: float = 0.5  # 0.1 (strict) .. 1.0 (sensitive)
    sample_rate: int = 16000
    chunk_samples: int = 1280  # 80ms frames
    silence_seconds: float = 1.3
    max_record_seconds: float = 12.0
    min_speech_seconds: float = 0.16
    rms_threshold: float = 450.0
    echo_cooldown_seconds: float = 0.5
    sherpa_model_dir: str = ""
    whisper_model_size: str = "tiny.en"
    ws_url: str = ""
    auth_token: str = ""
    # Backward-compat alias fields
    model_name: str = "jarvis"
    threshold: float = 0.5

    @property
    def effective_rms_threshold(self) -> float:
        """Map sensitivity [0.1..1.0] to an RMS gate (higher sensitivity = lower gate)."""
        s = max(0.1, min(1.0, float(self.sensitivity)))
        # sensitivity 0.5 -> ~450 RMS; 1.0 -> ~225 RMS; 0.1 -> ~810 RMS
        return max(120.0, self.rms_threshold * (1.1 - 0.6 * s) / 0.8)

    @property
    def effective_kws_score(self) -> float:
        """Map sensitivity [0.1..1.0] to a sherpa-onnx keyword threshold."""
        s = max(0.1, min(1.0, float(self.sensitivity)))
        return round(max(0.15, min(0.9, 1.05 - 0.65 * s)), 2)

    @classmethod
    def from_env(cls) -> "WakeWordConfig":
        load_dotenv()
        sens = float(os.getenv("JARVIS_WAKEWORD_SENSITIVITY", os.getenv("JARVIS_WAKEWORD_THRESHOLD", "0.5")))
        silence = float(os.getenv("JARVIS_VAD_SILENCE_SECONDS", "1.3"))
        silence = max(0.8, min(3.0, silence))
        return cls(
            wake_word=os.getenv("JARVIS_WAKEWORD", "jarvis").strip().lower() or "jarvis",
            engine=os.getenv("JARVIS_WAKEWORD_ENGINE", "auto").strip().lower() or "auto",
            sensitivity=max(0.1, min(1.0, sens)),
            sample_rate=int(os.getenv("JARVIS_MIC_SAMPLE_RATE", "16000")),
            silence_seconds=silence,
            echo_cooldown_seconds=float(os.getenv("JARVIS_ECHO_COOLDOWN_SECONDS", "0.5")),
            sherpa_model_dir=os.getenv("JARVIS_SHERPA_KWS_DIR", "").strip(),
            whisper_model_size=os.getenv("JARVIS_WAKEWORD_WHISPER_MODEL", "tiny.en").strip() or "tiny.en",
            ws_url=default_ws_voice_url(),
            auth_token=os.getenv("JARVIS_AUTH_TOKEN", "").strip(),
            threshold=max(0.1, min(1.0, sens)),
        )


def compute_pcm16_rms(pcm_bytes: bytes) -> float:
    """Compute RMS energy for little-endian signed 16-bit PCM audio bytes."""
    count = len(pcm_bytes) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
    mean_sq = sum(s * s for s in samples) / count
    return math.sqrt(mean_sq)


class SilenceVADAccumulator:
    """Energy-based Voice Activity Detection accumulator.

    Buffers PCM16 chunks once speech starts and signals ``done=True`` after
    ``silence_seconds`` (default ~1.3s) of trailing silence or ``max_seconds``.
    Tiny background blips shorter than ``min_speech_seconds`` are ignored.
    """

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        silence_seconds: float = 1.3,
        max_seconds: float = 12.0,
        min_speech_seconds: float = 0.16,
        rms_threshold: float = 450.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.silence_seconds = silence_seconds
        self.max_seconds = max_seconds
        self.min_speech_seconds = min_speech_seconds
        self.rms_threshold = rms_threshold
        self._buffer = bytearray()
        self._speech_detected = False
        self._voiced_seconds = 0.0
        self._trailing_silence_s = 0.0
        self._elapsed_s = 0.0

    @property
    def speech_detected(self) -> bool:
        return self._speech_detected

    @property
    def voiced_seconds(self) -> float:
        return self._voiced_seconds

    @property
    def trailing_silence_seconds(self) -> float:
        return self._trailing_silence_s

    def reset(self) -> None:
        self._buffer.clear()
        self._speech_detected = False
        self._voiced_seconds = 0.0
        self._trailing_silence_s = 0.0
        self._elapsed_s = 0.0

    def feed(self, pcm_bytes: bytes) -> bool:
        """Feed one PCM16 audio chunk. Returns True when recording should stop."""
        if not pcm_bytes:
            return False
        self._buffer.extend(pcm_bytes)
        duration_s = (len(pcm_bytes) / 2) / self.sample_rate
        self._elapsed_s += duration_s

        rms = compute_pcm16_rms(pcm_bytes)
        if rms >= self.rms_threshold:
            self._voiced_seconds += duration_s
            self._trailing_silence_s = 0.0
            if self._voiced_seconds >= self.min_speech_seconds:
                self._speech_detected = True
        elif self._speech_detected:
            self._trailing_silence_s += duration_s

        if self._speech_detected and self._trailing_silence_s >= self.silence_seconds:
            return True
        if self._elapsed_s >= self.max_seconds:
            return True
        return False

    def raw_pcm_bytes(self) -> bytes:
        return bytes(self._buffer)

    def to_wav_bytes(self) -> bytes:
        return pcm16_to_wav_bytes(bytes(self._buffer), sample_rate=self.sample_rate, channels=1)


class HandsFreeStateMachine:
    """Deterministic state machine for single-word 'Jarvis' wake-word lifecycle.

    Transitions:
        WAITING -> (wake word only)           -> LISTENING
        WAITING -> (wake word + inline cmd)   -> THINKING (dispatch text immediately)
        LISTENING -> (silence ~1.3s)          -> THINKING (dispatch audio)
        THINKING -> (TTS playback starts)     -> SPEAKING (echo guard active)
        SPEAKING -> (playback ends + 0.5s)    -> WAITING
        Any -> (set_enabled(False))           -> PAUSED
        PAUSED -> (set_enabled(True))         -> WAITING
    """

    def __init__(
        self,
        *,
        wake_word: str = "jarvis",
        echo_cooldown_seconds: float = 0.5,
        enabled: bool = True,
        on_state_change: Callable[[HandsFreeState, str], None] | None = None,
    ) -> None:
        self.matcher = WakeWordMatcher(wake_word=wake_word)
        self.echo_cooldown_seconds = max(0.0, float(echo_cooldown_seconds))
        self._enabled = bool(enabled)
        self._state = HandsFreeState.WAITING if self._enabled else HandsFreeState.PAUSED
        self._speaking_active = False
        self._echo_resume_at: float = 0.0
        self._on_state_change = on_state_change
        self._lock = threading.Lock()

    @property
    def state(self) -> HandsFreeState:
        with self._lock:
            return self._state

    @property
    def status_label(self) -> str:
        return status_label_for(self.state)

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def _set_state(self, new_state: HandsFreeState) -> None:
        changed = False
        with self._lock:
            if self._state != new_state:
                self._state = new_state
                changed = True
        if changed and self._on_state_change is not None:
            try:
                self._on_state_change(new_state, status_label_for(new_state))
            except Exception as exc:  # noqa: BLE001
                logger.debug("State change callback failed: %s", exc)

    def set_enabled(self, enabled: bool) -> HandsFreeState:
        with self._lock:
            self._enabled = bool(enabled)
        if not self._enabled:
            self._set_state(HandsFreeState.PAUSED)
        elif not self._speaking_active:
            self._set_state(HandsFreeState.WAITING)
        return self.state

    def is_echo_guarded(self, now: float | None = None) -> bool:
        """Return True while speaking or within the post-speech echo cooldown (~0.5s)."""
        cur = time.monotonic() if now is None else now
        with self._lock:
            if self._speaking_active:
                return True
            return cur < self._echo_resume_at

    def on_speaking_started(self) -> HandsFreeState:
        with self._lock:
            self._speaking_active = True
            self._echo_resume_at = float("inf")
        self._set_state(HandsFreeState.SPEAKING)
        return self.state

    def on_speaking_finished(self, now: float | None = None) -> HandsFreeState:
        cur = time.monotonic() if now is None else now
        with self._lock:
            self._speaking_active = False
            self._echo_resume_at = cur + self.echo_cooldown_seconds
        if self.echo_cooldown_seconds <= 0.0:
            self._set_state(HandsFreeState.WAITING if self._enabled else HandsFreeState.PAUSED)
        return self.state

    def poll_echo_resume(self, now: float | None = None) -> HandsFreeState:
        """Transition SPEAKING -> WAITING once echo cooldown has elapsed."""
        cur = time.monotonic() if now is None else now
        should_resume = False
        with self._lock:
            if (
                not self._speaking_active
                and self._state == HandsFreeState.SPEAKING
                and cur >= self._echo_resume_at
            ):
                should_resume = True
        if should_resume:
            self._set_state(HandsFreeState.WAITING if self._enabled else HandsFreeState.PAUSED)
        return self.state

    def handle_transcript(self, text: str, now: float | None = None) -> dict[str, Any]:
        """Evaluate a local wake-spotter transcript against the current state.

        Returns a dict with ``action`` in:
        - ``"ignore"``: paused, echo-guarded, or wake word not present.
        - ``"await_command"``: single word "Jarvis" heard -> chime & record command.
        - ``"dispatch_text"``: one-breath "Jarvis, <cmd>" -> send ``command`` directly.
        """
        self.poll_echo_resume(now=now)
        if not self.enabled or self.is_echo_guarded(now=now):
            return {"action": "ignore", "command": ""}

        triggered, inline_cmd = self.matcher.extract_command(text)
        if not triggered:
            return {"action": "ignore", "command": ""}

        if inline_cmd:
            self._set_state(HandsFreeState.THINKING)
            return {"action": "dispatch_text", "command": inline_cmd}

        self._set_state(HandsFreeState.LISTENING)
        return {"action": "await_command", "command": ""}

    def on_wake_keyword(self, now: float | None = None) -> bool:
        """Called by binary KWS (sherpa-onnx) when the single word 'Jarvis' fires."""
        self.poll_echo_resume(now=now)
        if not self.enabled or self.is_echo_guarded(now=now):
            return False
        self._set_state(HandsFreeState.LISTENING)
        return True

    def on_silence_complete(self) -> HandsFreeState:
        """Called when trailing silence (~1.3s) finishes capturing a command."""
        self._set_state(HandsFreeState.THINKING)
        return self.state

    def on_turn_complete(self, now: float | None = None) -> HandsFreeState:
        """Return to WAITING (or PAUSED if disabled) when a turn finishes without TTS."""
        if self.is_echo_guarded(now=now):
            return self.state
        self._set_state(HandsFreeState.WAITING if self._enabled else HandsFreeState.PAUSED)
        return self.state


def play_chime() -> None:
    """Play a subtle soft wake chime on Windows without blocking long."""
    wav_path = Path(__file__).resolve().parent / "assets" / "sounds" / "wake.wav"
    if wav_path.is_file() and sys.platform == "win32":
        try:
            import winsound

            winsound.PlaySound(str(wav_path), winsound.SND_FILENAME | winsound.SND_ASYNC)
            return
        except Exception as exc:  # noqa: BLE001
            logger.debug("winsound wav chime unavailable: %s", exc)
    if sys.platform == "win32":
        try:
            import winsound

            winsound.Beep(880, 90)
            return
        except Exception as exc:  # noqa: BLE001
            logger.debug("winsound chime unavailable: %s", exc)
    print("\a", end="", flush=True)


def find_sherpa_kws_model_dir(explicit_dir: str = "") -> Path | None:
    """Locate a local sherpa-onnx KeywordSpotter model directory if present."""
    candidates: list[Path] = []
    if explicit_dir:
        candidates.append(Path(explicit_dir))
    repo_root = Path(__file__).resolve().parent.parent
    candidates.extend(
        [
            repo_root / "data" / "models" / "sherpa-onnx-kws-zipformer-gigaspeech-3.3M",
            repo_root / "data" / "models" / "sherpa-kws",
            Path.home() / ".jarvis" / "models" / "sherpa-kws",
        ]
    )
    for folder in candidates:
        if folder.is_dir() and (folder / "tokens.txt").is_file():
            encoders = list(folder.glob("encoder*.onnx"))
            decoders = list(folder.glob("decoder*.onnx"))
            joiners = list(folder.glob("joiner*.onnx"))
            if encoders and decoders and joiners:
                return folder
    return None


def resolve_wakeword_engine(config: WakeWordConfig) -> str:
    """Select the best available free offline single-word 'Jarvis' engine."""
    pref = (config.engine or "auto").strip().lower()
    if pref == "sherpa_onnx":
        if find_sherpa_kws_model_dir(config.sherpa_model_dir) is not None:
            return "sherpa_onnx"
        raise RuntimeError(
            "sherpa-onnx KWS model files not found. Place encoder/decoder/joiner ONNX + tokens.txt "
            "in data/models/sherpa-kws or set JARVIS_SHERPA_KWS_DIR."
        )
    if pref == "faster_whisper":
        return "faster_whisper"

    # Auto selection: prefer sherpa-onnx KWS if model files exist, else faster-whisper (offline CPU)
    if find_sherpa_kws_model_dir(config.sherpa_model_dir) is not None:
        try:
            import sherpa_onnx  # noqa: F401

            return "sherpa_onnx"
        except ImportError:
            pass
    try:
        import faster_whisper  # noqa: F401

        return "faster_whisper"
    except ImportError:
        pass
    raise RuntimeError(
        "No offline single-word wake-word engine available. Install 'faster-whisper' or 'sherpa-onnx'."
    )


def load_sherpa_kws_spotter(config: WakeWordConfig) -> Any:
    """Instantiate a local CPU sherpa-onnx KeywordSpotter for the single word 'JARVIS'."""
    import sherpa_onnx

    model_dir = find_sherpa_kws_model_dir(config.sherpa_model_dir)
    if model_dir is None:
        raise RuntimeError("No sherpa-onnx KWS model directory found.")
    encoder = str(sorted(model_dir.glob("encoder*.onnx"))[0])
    decoder = str(sorted(model_dir.glob("decoder*.onnx"))[0])
    joiner = str(sorted(model_dir.glob("joiner*.onnx"))[0])
    tokens = str(model_dir / "tokens.txt")

    keywords_file = model_dir / "keywords.txt"
    if not keywords_file.is_file():
        # Write a single-word JARVIS keyword file locally inside the model directory.
        keywords_file.write_text(f"J AA R V IH S @{config.wake_word.upper()}\n", encoding="utf-8")

    return sherpa_onnx.KeywordSpotter(
        tokens=tokens,
        encoder=encoder,
        decoder=decoder,
        joiner=joiner,
        num_threads=2,
        keywords_file=str(keywords_file),
        keywords_score=1.5,
        keywords_threshold=config.effective_kws_score,
        provider="cpu",
    )


def load_local_whisper_model(config: WakeWordConfig) -> Any:
    """Instantiate an offline local CPU faster-whisper model for single-word detection."""
    from faster_whisper import WhisperModel

    return WhisperModel(config.whisper_model_size, device="cpu", compute_type="int8")


def load_openwakeword_model(model_name: str):
    """Legacy helper retained for compatibility (note: built-in hey_jarvis requires 2 words)."""
    try:
        from openwakeword.model import Model
    except ImportError as exc:
        raise RuntimeError(
            "Optional package 'openwakeword' is not installed."
        ) from exc
    return Model(wakeword_models=[model_name], inference_framework="onnx")


class HandsFreeWakeWordClient:
    """Continuous offline single-word 'Jarvis' listener for Windows.

    Supports both pause style ("Jarvis" -> chime -> command) and one-breath style
    ("Jarvis, open Notepad") with ~1.3s silence auto-send, 0.5s post-speech echo guard,
    and automatic microphone disconnect recovery.
    """

    def __init__(
        self,
        config: WakeWordConfig | None = None,
        *,
        on_state_change: Callable[[HandsFreeState, str], None] | None = None,
        on_command_text: Callable[[str], Any] | None = None,
        on_command_wav: Callable[[bytes], Any] | None = None,
        enabled: bool = True,
    ) -> None:
        self.config = config or WakeWordConfig.from_env()
        self.state_machine = HandsFreeStateMachine(
            wake_word=self.config.wake_word,
            echo_cooldown_seconds=self.config.echo_cooldown_seconds,
            enabled=enabled,
            on_state_change=on_state_change,
        )
        self._on_command_text = on_command_text
        self._on_command_wav = on_command_wav
        self._active_engine_name = "uninitialized"
        self._stop_event = threading.Event()

    @property
    def active_engine(self) -> str:
        return self._active_engine_name

    def stop(self) -> None:
        self._stop_event.set()

    def set_enabled(self, enabled: bool) -> HandsFreeState:
        return self.state_machine.set_enabled(enabled)

    def notify_speaking_started(self) -> None:
        self.state_machine.on_speaking_started()

    def notify_speaking_finished(self) -> None:
        self.state_machine.on_speaking_finished()

    def record_until_silence(self, stream: Any | None = None) -> bytes:
        """Capture command audio until SilenceVADAccumulator detects ~1.3s quiet."""
        import numpy as np
        import sounddevice as sd

        vad = SilenceVADAccumulator(
            sample_rate=self.config.sample_rate,
            silence_seconds=self.config.silence_seconds,
            max_seconds=self.config.max_record_seconds,
            min_speech_seconds=self.config.min_speech_seconds,
            rms_threshold=self.config.effective_rms_threshold,
        )

        def _consume(active_stream: Any) -> None:
            while not self._stop_event.is_set():
                data, _overflowed = active_stream.read(self.config.chunk_samples)
                pcm_bytes = np.asarray(data, dtype=np.int16).tobytes()
                if vad.feed(pcm_bytes):
                    break

        if stream is not None:
            _consume(stream)
        else:
            with sd.InputStream(
                samplerate=self.config.sample_rate,
                channels=1,
                dtype="int16",
                blocksize=self.config.chunk_samples,
            ) as temp_stream:
                _consume(temp_stream)

        return vad.to_wav_bytes() if vad.speech_detected else b""

    async def _dispatch_text(self, command: str) -> None:
        logger.info("One-breath wake command: %r", command)
        if self._on_command_text is not None:
            res = self._on_command_text(command)
            if asyncio.iscoroutine(res):
                await res
            self.state_machine.on_turn_complete()
            return
        if not self.config.auth_token:
            logger.warning("JARVIS_AUTH_TOKEN missing; cannot dispatch voice command.")
            self.state_machine.on_turn_complete()
            return
        payload = build_text_payload(command, synthesize_audio=True)
        await self._send_with_echo_guard(payload)

    async def _dispatch_wav(self, wav_bytes: bytes) -> None:
        if not wav_bytes:
            self.state_machine.on_turn_complete()
            return
        if self._on_command_wav is not None:
            res = self._on_command_wav(wav_bytes)
            if asyncio.iscoroutine(res):
                await res
            self.state_machine.on_turn_complete()
            return
        if not self.config.auth_token:
            logger.warning("JARVIS_AUTH_TOKEN missing; cannot dispatch voice audio.")
            self.state_machine.on_turn_complete()
            return
        payload = build_audio_payload(wav_bytes, synthesize_audio=True)
        await self._send_with_echo_guard(payload)

    async def _send_with_echo_guard(self, payload: dict[str, Any]) -> None:
        try:
            self.state_machine.on_speaking_started()
            await send_voice_request(
                ws_url=self.config.ws_url,
                token=self.config.auth_token,
                payload=payload,
                play_audio=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Voice dispatch failed: %s", exc)
        finally:
            self.state_machine.on_speaking_finished()

    async def _run_sherpa_loop(self, stream: Any, spotter: Any) -> None:
        import numpy as np

        kws_stream = spotter.create_stream()
        while not self._stop_event.is_set():
            self.state_machine.poll_echo_resume()
            data, _overflowed = stream.read(self.config.chunk_samples)
            if not self.state_machine.enabled or self.state_machine.is_echo_guarded():
                await asyncio.sleep(0.02)
                continue
            samples = np.asarray(data, dtype=np.int16).reshape(-1).astype(np.float32) / 32768.0
            kws_stream.accept_waveform(self.config.sample_rate, samples.tolist())
            while spotter.is_ready(kws_stream):
                spotter.decode_stream(kws_stream)
            keyword = spotter.get_result(kws_stream)
            if keyword:
                spotter.reset_stream(kws_stream)
                if self.state_machine.on_wake_keyword():
                    logger.info("sherpa-onnx wake word '%s' triggered!", keyword)
                    play_chime()
                    wav_bytes = await asyncio.to_thread(self.record_until_silence, stream)
                    self.state_machine.on_silence_complete()
                    await self._dispatch_wav(wav_bytes)

    async def _run_whisper_loop(self, stream: Any, whisper_model: Any) -> None:
        import numpy as np

        pre_roll: deque[bytes] = deque(maxlen=4)  # ~320ms pre-roll so leading "J" isn't clipped
        utterance = SilenceVADAccumulator(
            sample_rate=self.config.sample_rate,
            silence_seconds=self.config.silence_seconds,
            max_seconds=6.5,
            min_speech_seconds=self.config.min_speech_seconds,
            rms_threshold=self.config.effective_rms_threshold,
        )
        capturing = False

        while not self._stop_event.is_set():
            self.state_machine.poll_echo_resume()
            data, _overflowed = stream.read(self.config.chunk_samples)
            pcm_bytes = np.asarray(data, dtype=np.int16).tobytes()

            if not self.state_machine.enabled or self.state_machine.is_echo_guarded():
                if capturing:
                    utterance.reset()
                    capturing = False
                await asyncio.sleep(0.02)
                continue

            rms = compute_pcm16_rms(pcm_bytes)
            if not capturing:
                pre_roll.append(pcm_bytes)
                if rms >= self.config.effective_rms_threshold:
                    capturing = True
                    utterance.reset()
                    for chunk in pre_roll:
                        utterance.feed(chunk)
                    pre_roll.clear()
                continue

            done = utterance.feed(pcm_bytes)
            if not done:
                continue

            capturing = False
            if not utterance.speech_detected:
                utterance.reset()
                continue

            pcm_all = utterance.raw_pcm_bytes()
            utterance.reset()
            audio_f32 = np.frombuffer(pcm_all, dtype=np.int16).astype(np.float32) / 32768.0

            def _transcribe_local() -> str:
                segments, _info = whisper_model.transcribe(
                    audio_f32,
                    language="en",
                    beam_size=1,
                    vad_filter=True,
                    without_timestamps=True,
                )
                return " ".join(seg.text.strip() for seg in segments).strip()

            transcript = await asyncio.to_thread(_transcribe_local)
            if not transcript:
                continue

            logger.debug("Local wake spotter heard: %r", transcript)
            outcome = self.state_machine.handle_transcript(transcript)
            action = outcome["action"]
            if action == "dispatch_text":
                play_chime()
                await self._dispatch_text(outcome["command"])
            elif action == "await_command":
                play_chime()
                wav_bytes = await asyncio.to_thread(self.record_until_silence, stream)
                self.state_machine.on_silence_complete()
                await self._dispatch_wav(wav_bytes)

    async def run_forever(self) -> None:
        """Listen continuously for single word 'Jarvis' with graceful mic-disconnect retries."""
        import sounddevice as sd

        self._stop_event.clear()
        engine = resolve_wakeword_engine(self.config)
        self._active_engine_name = engine
        logger.info(
            "Starting offline single-word '%s' wake-word engine: %s (sensitivity=%.2f, silence=%.1fs)",
            self.config.wake_word,
            engine,
            self.config.sensitivity,
            self.config.silence_seconds,
        )

        spotter = load_sherpa_kws_spotter(self.config) if engine == "sherpa_onnx" else None
        whisper_model = load_local_whisper_model(self.config) if engine == "faster_whisper" else None

        retry_delay = 1.0
        while not self._stop_event.is_set():
            try:
                with sd.InputStream(
                    samplerate=self.config.sample_rate,
                    channels=1,
                    dtype="int16",
                    blocksize=self.config.chunk_samples,
                ) as stream:
                    retry_delay = 1.0
                    logger.info("Microphone stream active — listening for '%s'.", self.config.wake_word)
                    if engine == "sherpa_onnx":
                        await self._run_sherpa_loop(stream, spotter)
                    else:
                        await self._run_whisper_loop(stream, whisper_model)
            except Exception as exc:  # noqa: BLE001
                if self._stop_event.is_set():
                    break
                logger.warning(
                    "Microphone error/disconnect (%s). Retrying in %.1fs...",
                    exc,
                    retry_delay,
                )
                await asyncio.sleep(retry_delay)
                retry_delay = min(5.0, retry_delay * 1.6)


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    client = HandsFreeWakeWordClient()
    asyncio.run(client.run_forever())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
