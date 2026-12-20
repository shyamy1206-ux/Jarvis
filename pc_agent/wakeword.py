"""Hands-free local openWakeWord listener with Voice Activity Detection (VAD) for Windows PC."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import struct
import sys
from dataclasses import dataclass

from dotenv import load_dotenv

from pc_agent.audio_io import pcm16_to_wav_bytes
from pc_agent.mic_client import build_audio_payload, default_ws_voice_url, send_voice_request

logger = logging.getLogger(__name__)


@dataclass
class WakeWordConfig:
    """Settings for local openWakeWord + VAD hands-free loop."""

    model_name: str = "hey_jarvis"
    threshold: float = 0.5
    sample_rate: int = 16000
    chunk_samples: int = 1280  # 80ms frames recommended by openWakeWord
    silence_seconds: float = 1.2
    max_record_seconds: float = 12.0
    rms_threshold: float = 500.0
    ws_url: str = ""
    auth_token: str = ""

    @classmethod
    def from_env(cls) -> "WakeWordConfig":
        load_dotenv()
        return cls(
            model_name=os.getenv("JARVIS_WAKEWORD_MODEL", "hey_jarvis").strip() or "hey_jarvis",
            threshold=float(os.getenv("JARVIS_WAKEWORD_THRESHOLD", "0.5")),
            sample_rate=int(os.getenv("JARVIS_MIC_SAMPLE_RATE", "16000")),
            silence_seconds=float(os.getenv("JARVIS_VAD_SILENCE_SECONDS", "1.2")),
            ws_url=default_ws_voice_url(),
            auth_token=os.getenv("JARVIS_AUTH_TOKEN", "").strip(),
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

    Buffers PCM16 chunks once speech starts and signals `done=True` after
    `silence_seconds` (default ~1.2s) of trailing silence or `max_seconds`.
    """

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        silence_seconds: float = 1.2,
        max_seconds: float = 12.0,
        rms_threshold: float = 500.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.silence_seconds = silence_seconds
        self.max_seconds = max_seconds
        self.rms_threshold = rms_threshold
        self._buffer = bytearray()
        self._speech_detected = False
        self._trailing_silence_s = 0.0
        self._elapsed_s = 0.0

    @property
    def speech_detected(self) -> bool:
        return self._speech_detected

    def feed(self, pcm_bytes: bytes) -> bool:
        """Feed one PCM16 audio chunk. Returns True when recording should stop."""
        if not pcm_bytes:
            return False
        self._buffer.extend(pcm_bytes)
        duration_s = (len(pcm_bytes) / 2) / self.sample_rate
        self._elapsed_s += duration_s

        rms = compute_pcm16_rms(pcm_bytes)
        if rms >= self.rms_threshold:
            self._speech_detected = True
            self._trailing_silence_s = 0.0
        elif self._speech_detected:
            self._trailing_silence_s += duration_s

        if self._speech_detected and self._trailing_silence_s >= self.silence_seconds:
            return True
        if self._elapsed_s >= self.max_seconds:
            return True
        return False

    def to_wav_bytes(self) -> bytes:
        return pcm16_to_wav_bytes(bytes(self._buffer), sample_rate=self.sample_rate, channels=1)


def play_chime() -> None:
    """Play a short subtle wake chime on Windows."""
    if sys.platform == "win32":
        try:
            import winsound

            winsound.Beep(880, 110)
            return
        except Exception as exc:  # noqa: BLE001
            logger.debug("winsound chime unavailable: %s", exc)
    # Fallback terminal bell
    print("\a", end="", flush=True)


def load_openwakeword_model(model_name: str):
    """Instantiate local CPU openWakeWord model; raises clearly if package missing."""
    try:
        from openwakeword.model import Model
    except ImportError as exc:
        raise RuntimeError(
            "Hands-free wake word requires 'openwakeword'. "
            "Install it with: pip install openwakeword"
        ) from exc
    return Model(wakeword_models=[model_name], inference_framework="onnx")


class HandsFreeWakeWordClient:
    """Continuous CPU openWakeWord loop: wake -> chime -> VAD record -> /ws/voice."""

    def __init__(self, config: WakeWordConfig | None = None) -> None:
        self.config = config or WakeWordConfig.from_env()

    def record_until_silence(self) -> bytes:
        """Capture mic audio using sounddevice until SilenceVADAccumulator stops."""
        try:
            import numpy as np
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError(
                "Microphone recording requires 'sounddevice' and 'numpy'. "
                "Install them with: pip install sounddevice numpy"
            ) from exc

        vad = SilenceVADAccumulator(
            sample_rate=self.config.sample_rate,
            silence_seconds=self.config.silence_seconds,
            max_seconds=self.config.max_record_seconds,
            rms_threshold=self.config.rms_threshold,
        )
        with sd.InputStream(
            samplerate=self.config.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.config.chunk_samples,
        ) as stream:
            while True:
                data, _overflowed = stream.read(self.config.chunk_samples)
                pcm_bytes = np.asarray(data, dtype=np.int16).tobytes()
                if vad.feed(pcm_bytes):
                    break
        return vad.to_wav_bytes()

    async def run_forever(self) -> None:
        """Listen continuously for the wake word and dispatch captured speech to /ws/voice."""
        if not self.config.auth_token:
            raise RuntimeError("JARVIS_AUTH_TOKEN is missing. Configure it in .env.")

        try:
            import numpy as np
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError(
                "Wake-word listening requires 'sounddevice' and 'numpy'. "
                "Install them with: pip install sounddevice numpy"
            ) from exc

        oww = load_openwakeword_model(self.config.model_name)
        logger.info(
            "Listening hands-free for wake word '%s' (threshold=%.2f, silence=%.1fs)",
            self.config.model_name,
            self.config.threshold,
            self.config.silence_seconds,
        )

        with sd.InputStream(
            samplerate=self.config.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.config.chunk_samples,
        ) as stream:
            while True:
                data, _overflowed = stream.read(self.config.chunk_samples)
                frame = np.asarray(data, dtype=np.int16).reshape(-1)
                scores = oww.predict(frame)
                score = max(scores.values()) if scores else 0.0
                if score >= self.config.threshold:
                    logger.info("Wake word triggered (score=%.2f)!", score)
                    play_chime()
                    wav_bytes = await asyncio.to_thread(self.record_until_silence)
                    payload = build_audio_payload(wav_bytes, synthesize_audio=True)
                    await send_voice_request(
                        ws_url=self.config.ws_url,
                        token=self.config.auth_token,
                        payload=payload,
                        play_audio=True,
                    )
                    if hasattr(oww, "reset"):
                        oww.reset()


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    client = HandsFreeWakeWordClient()
    asyncio.run(client.run_forever())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
