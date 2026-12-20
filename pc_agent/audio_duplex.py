"""Milestone 15: Echo protection and cancellable playback controller for PC full-duplex audio."""

from __future__ import annotations

import math
import struct
import threading

HEADSET_RECOMMENDATION = (
    "For the cleanest barge-in experience without speaker echo, wear a headset or USB-C earphones."
)


def compute_rms(pcm_bytes: bytes) -> float:
    count = len(pcm_bytes) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
    return math.sqrt(sum(s * s for s in samples) / count)


class EchoGuard:
    """Prevents JARVIS's own speaker output leaking into the mic from triggering self-interruption.

    - When `headset_mode=True`, keeps the base mic threshold untouched (best experience).
    - When using open speakers (`headset_mode=False`), raises the required mic RMS threshold
      proportionally to the current speaker playback RMS (`base + echo_gain * speaker_rms`).
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        headset_mode: bool = False,
        base_rms_threshold: float = 700.0,
        echo_gain: float = 0.75,
    ) -> None:
        self.enabled = enabled
        self.headset_mode = headset_mode
        self.base_rms_threshold = base_rms_threshold
        self.echo_gain = echo_gain
        self._speaker_rms = 0.0

    def update_speaker_playback(self, pcm_bytes: bytes) -> None:
        """Record the energy level of audio currently playing out of the laptop speakers."""
        self._speaker_rms = compute_rms(pcm_bytes)

    def clear_speaker_playback(self) -> None:
        self._speaker_rms = 0.0

    def effective_threshold(self) -> float:
        """Return dynamic mic RMS threshold adjusted for speaker bleed."""
        if not self.enabled or self.headset_mode:
            return self.base_rms_threshold
        return self.base_rms_threshold + (self.echo_gain * self._speaker_rms)

    def is_likely_self_echo(self, mic_pcm_bytes: bytes) -> bool:
        """Return True when mic signal is low enough during playback to be speaker bleed."""
        if not self.enabled or self.headset_mode or self._speaker_rms <= 0.0:
            return False
        return compute_rms(mic_pcm_bytes) < self.effective_threshold()


class CancellablePlayback:
    """Tracks active speaker playback so CANCEL_AUDIO stops output instantly."""

    def __init__(self) -> None:
        self._cancel_event = threading.Event()
        self.is_playing = False

    def start(self) -> None:
        self._cancel_event.clear()
        self.is_playing = True

    def cancel(self) -> None:
        """Called immediately when CANCEL_AUDIO arrives from Brain."""
        self._cancel_event.set()
        self.is_playing = False

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def finish(self) -> None:
        self.is_playing = False
