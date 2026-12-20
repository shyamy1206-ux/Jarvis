"""Windows microphone recording and audio playback utilities."""

from __future__ import annotations

import base64
import io
import wave


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Wrap raw 16-bit PCM frames into a WAV byte buffer."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def record_wav_bytes(duration_seconds: float = 5.0, sample_rate: int = 16000) -> bytes:
    """Record audio from the default Windows microphone into WAV bytes.

    Raises RuntimeError if sounddevice/numpy or a mic device is unavailable.
    """
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError(
            "Microphone recording requires 'sounddevice' and 'numpy'. "
            "Install them via: pip install sounddevice numpy"
        ) from exc

    frames = int(duration_seconds * sample_rate)
    if frames <= 0:
        raise ValueError("duration_seconds must be positive.")

    recording = sd.rec(frames, samplerate=sample_rate, channels=1, dtype="int16")
    sd.wait()
    pcm_data = np.asarray(recording, dtype=np.int16).tobytes()
    return pcm16_to_wav_bytes(pcm_data, sample_rate=sample_rate, channels=1)


def play_wav_base64(audio_base64: str) -> None:
    """Play a base64-encoded WAV audio reply on Windows speakers."""
    if not audio_base64:
        raise ValueError("audio_base64 is empty.")
    wav_bytes = base64.b64decode(audio_base64)
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError(
            "Audio playback requires 'sounddevice' and 'numpy'. "
            "Install them via: pip install sounddevice numpy"
        ) from exc

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sample_rate = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        raise RuntimeError(f"Unsupported WAV sample width: {sampwidth} bytes (expected 16-bit PCM).")

    audio_array = np.frombuffer(frames, dtype=np.int16)
    if channels > 1:
        audio_array = audio_array.reshape(-1, channels)
    sd.play(audio_array, samplerate=sample_rate)
    sd.wait()
