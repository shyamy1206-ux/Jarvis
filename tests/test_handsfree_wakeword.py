"""Unit tests for single-word 'Jarvis' hands-free wake-word detection and state flow."""

from __future__ import annotations

import struct
from pathlib import Path

from brain.app_settings import DEFAULT_FEATURE_TOGGLES, AppSettingsStore
from pc_agent.wake_word import WakeWordMatcher
from pc_agent.wakeword import (
    HandsFreeState,
    HandsFreeStateMachine,
    SilenceVADAccumulator,
    WakeWordConfig,
    status_label_for,
)


def _pcm16_frame(amplitude: int, samples: int = 1280) -> bytes:
    """Create a constant-amplitude PCM16 mono frame (1280 samples = 80ms @ 16kHz)."""
    return struct.pack(f"<{samples}h", *([amplitude] * samples))


def test_single_word_matcher_ignores_unrelated_and_substrings() -> None:
    matcher = WakeWordMatcher("jarvis")
    assert matcher.extract_command("open Chrome") == (False, "")
    assert matcher.extract_command("hello there friend") == (False, "")
    assert matcher.extract_command("jarvisly done") == (False, "")
    assert matcher.extract_command("my friend talked about jarvis yesterday") == (False, "")
    assert matcher.extract_command("") == (False, "")


def test_single_word_matcher_pause_and_one_breath_styles() -> None:
    matcher = WakeWordMatcher("jarvis")
    assert matcher.extract_command("Jarvis") == (True, "")
    assert matcher.extract_command("JARVIS!") == (True, "")
    assert matcher.extract_command("Jarvis, open Notepad") == (True, "open Notepad")
    assert matcher.extract_command("jarvis what time is it?") == (True, "what time is it?")
    assert matcher.extract_command("Hey Jarvis, play music") == (True, "play music")


def test_hands_free_state_flow_waiting_wake_silence_speaking_resume() -> None:
    transitions: list[tuple[HandsFreeState, str]] = []
    sm = HandsFreeStateMachine(
        wake_word="jarvis",
        echo_cooldown_seconds=0.5,
        enabled=True,
        on_state_change=lambda st, label: transitions.append((st, label)),
    )

    assert sm.state == HandsFreeState.WAITING
    assert sm.status_label == 'LISTENING FOR "JARVIS"'

    # 1. Unrelated words are ignored
    assert sm.handle_transcript("what is the weather", now=10.0) == {"action": "ignore", "command": ""}
    assert sm.state == HandsFreeState.WAITING

    # 2. Pause-style single word "Jarvis" triggers LISTENING...
    assert sm.handle_transcript("Jarvis", now=11.0) == {"action": "await_command", "command": ""}
    assert sm.state == HandsFreeState.LISTENING
    assert sm.status_label == "LISTENING..."

    # 3. Trailing silence completes recording -> THINKING...
    assert sm.on_silence_complete() == HandsFreeState.THINKING
    assert sm.status_label == "THINKING..."

    # 4. TTS starts speaking -> echo guard active (ignores self-speech)
    assert sm.on_speaking_started() == HandsFreeState.SPEAKING
    assert sm.status_label == "SPEAKING..."
    assert sm.is_echo_guarded(now=12.0) is True
    assert sm.handle_transcript("Jarvis, open Chrome", now=12.1) == {"action": "ignore", "command": ""}

    # 5. TTS finishes -> still guarded for 0.5s cooldown
    sm.on_speaking_finished(now=13.0)
    assert sm.is_echo_guarded(now=13.2) is True
    assert sm.handle_transcript("Jarvis", now=13.2) == {"action": "ignore", "command": ""}

    # 6. After 0.5s cooldown -> resumes WAITING automatically
    assert sm.poll_echo_resume(now=13.55) == HandsFreeState.WAITING
    assert sm.is_echo_guarded(now=13.55) is False
    assert sm.status_label == 'LISTENING FOR "JARVIS"'

    # 7. One-breath command strips leading "Jarvis" and dispatches immediately
    res = sm.handle_transcript("Jarvis, open Notepad", now=14.0)
    assert res == {"action": "dispatch_text", "command": "open Notepad"}
    assert sm.state == HandsFreeState.THINKING

    # 8. Pause toggle -> MIC PAUSED
    sm.set_enabled(False)
    assert sm.state == HandsFreeState.PAUSED
    assert status_label_for(sm.state) == "MIC PAUSED"
    assert sm.handle_transcript("Jarvis, open Notepad", now=15.0) == {"action": "ignore", "command": ""}

    # Verify key transitions occurred
    states_seen = [s for s, _ in transitions]
    assert HandsFreeState.LISTENING in states_seen
    assert HandsFreeState.THINKING in states_seen
    assert HandsFreeState.SPEAKING in states_seen
    assert HandsFreeState.WAITING in states_seen
    assert HandsFreeState.PAUSED in states_seen


def test_silence_vad_ignores_tiny_blip_and_triggers_after_silence() -> None:
    vad = SilenceVADAccumulator(
        sample_rate=16000,
        silence_seconds=1.2,
        max_seconds=10.0,
        min_speech_seconds=0.16,
        rms_threshold=400.0,
    )
    # Single 80ms loud blip (less than 0.16s min_speech_seconds) should NOT mark speech detected
    assert vad.feed(_pcm16_frame(2000)) is False
    assert vad.speech_detected is False
    for _ in range(20):
        assert vad.feed(_pcm16_frame(0)) is False

    # Real speech (240ms) followed by 1.28s of silence -> triggers done=True
    vad.reset()
    for _ in range(3):
        assert vad.feed(_pcm16_frame(2200)) is False
    assert vad.speech_detected is True

    stopped = False
    for _ in range(18):  # 18 * 0.08s = 1.44s
        if vad.feed(_pcm16_frame(0)):
            stopped = True
            break
    assert stopped is True
    assert vad.trailing_silence_seconds >= 1.2


def test_wake_word_settings_defaults_and_sensitivity_persistence(tmp_path: Path) -> None:
    assert DEFAULT_FEATURE_TOGGLES["wake_word"] is True
    store = AppSettingsStore(settings_path=tmp_path / "settings.json")
    assert store.data.features["wake_word"] is True
    assert store.data.wake_word_sensitivity == 0.5

    store.update({"wake_word_sensitivity": 0.85, "features": {"wake_word": False}})
    reloaded = AppSettingsStore(settings_path=tmp_path / "settings.json")
    assert reloaded.data.features["wake_word"] is False
    assert reloaded.data.wake_word_sensitivity == 0.85

    cfg_low = WakeWordConfig(sensitivity=0.2)
    cfg_high = WakeWordConfig(sensitivity=0.9)
    assert cfg_high.effective_rms_threshold < cfg_low.effective_rms_threshold
