"""Wake word detection utilities for the Windows PC client."""

from __future__ import annotations

import re


class WakeWordMatcher:
    """Simple case-insensitive wake word detector for transcribed or push-to-talk input."""

    def __init__(self, wake_word: str = "jarvis") -> None:
        self.wake_word = wake_word.strip().lower()
        if not self.wake_word:
            raise ValueError("wake_word must not be empty.")
        self._pattern = re.compile(rf"\b{re.escape(self.wake_word)}\b[,:\s]*", re.IGNORECASE)

    def matches(self, text: str) -> bool:
        """Return True if the wake word appears as a standalone word."""
        return bool(self._pattern.search(text or ""))

    def strip_wake_word(self, text: str) -> str:
        """Remove leading wake word phrase and return the remaining command text."""
        cleaned = (text or "").strip()
        return self._pattern.sub("", cleaned, count=1).strip()


class OpenWakeWordListener:
    """Optional wrapper around openwakeword for continuous hands-free mic wake word detection."""

    def __init__(self, wake_word: str = "jarvis", threshold: float = 0.5) -> None:
        self.wake_word = wake_word
        self.threshold = threshold

    def ensure_available(self) -> None:
        try:
            import openwakeword  # noqa: F401
        except ImportError as exc:
            raise RuntimeError(
                "Continuous wake-word detection requires optional package 'openwakeword'. "
                "Install it with: pip install openwakeword"
            ) from exc
