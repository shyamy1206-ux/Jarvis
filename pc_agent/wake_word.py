"""Single-word wake-word matching utilities for the Windows PC client."""

from __future__ import annotations

import re


class WakeWordMatcher:
    """Case-insensitive whole-word wake detector for the single word 'Jarvis'.

    Supports both speaking styles naturally:
    - Pause style:      "Jarvis"                    -> (True, "")
    - One-breath style: "Jarvis, open Notepad"      -> (True, "open Notepad")
    - Unrelated speech: "open Chrome"               -> (False, "")
    - False substring:  "jarvisly" or "notjarvis"   -> (False, "")
    """

    def __init__(self, wake_word: str = "jarvis") -> None:
        self.wake_word = wake_word.strip().lower()
        if not self.wake_word:
            raise ValueError("wake_word must not be empty.")
        escaped = re.escape(self.wake_word)
        # Match standalone whole word anywhere, allowing optional leading "hey"/"ok"
        # and trailing punctuation/whitespace before an inline command.
        self._whole_word = re.compile(rf"\b{escaped}\b", re.IGNORECASE)
        self._leading_pattern = re.compile(
            rf"^(?:(?:hey|ok|okay|hi)\s+)?{escaped}[\s,:.!?;\-—–]*",
            re.IGNORECASE,
        )
        self._anywhere_pattern = re.compile(
            rf"\b{escaped}\b[\s,:.!?;\-—–]*",
            re.IGNORECASE,
        )

    def matches(self, text: str) -> bool:
        """Return True only if the wake word appears as a standalone whole word."""
        cleaned = (text or "").strip()
        if not cleaned:
            return False
        return bool(self._whole_word.search(cleaned))

    def strip_wake_word(self, text: str) -> str:
        """Remove leading (or first whole-word) wake word and return remaining command text."""
        cleaned = (text or "").strip()
        if not cleaned:
            return ""
        if self._leading_pattern.match(cleaned):
            return self._leading_pattern.sub("", cleaned, count=1).strip(" ,:.!?;—–-")
        return self._anywhere_pattern.sub("", cleaned, count=1).strip(" ,:.!?;—–-")

    def extract_command(self, text: str) -> tuple[bool, str]:
        """Parse a local transcript for the wake word.

        Returns ``(triggered, inline_command)``:
        - ``(False, "")`` when the wake word was not spoken.
        - ``(True, "")`` when only the wake word was spoken (pause style).
        - ``(True, "open Notepad")`` when a command followed immediately (one-breath style).
        """
        cleaned = (text or "").strip()
        if not self.matches(cleaned):
            return False, ""
        # Require wake word near the start of the phrase (within first 3 words)
        # to reduce false triggers from casual mid-sentence mentions.
        match = self._whole_word.search(cleaned)
        if match is None:
            return False, ""
        prefix_words = cleaned[: match.start()].strip().split()
        if len(prefix_words) > 2:
            return False, ""
        after = cleaned[match.end() :].lstrip(" ,:.!?;—–-").strip()
        return True, after


class OpenWakeWordListener:
    """Legacy optional wrapper retained for backward compatibility."""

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
