"""Milestone 22 tests: multilingual Meeting Scribe, speaker tagging, privacy cleanup, and team task confirmation gate."""

from __future__ import annotations

import math
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.llm import ALL_VOICE_TOOL_SPECS
from brain.meeting_scribe import (
    START_NOTICE_TEXT,
    UNKNOWN_SPEAKER,
    MeetingScribe,
    split_pcm_turns_vad,
)
from brain.memory import MemoryStore
from brain.scheduler import ReminderScheduler
from brain.server import create_app
from shared.safety import ToolTier


def _make_tone_pcm16(amplitude: int, duration_ms: int, sample_rate: int = 16000) -> bytes:
    n = int(sample_rate * duration_ms / 1000)
    samples = [int(amplitude * math.sin(2.0 * math.pi * 440.0 * i / sample_rate)) for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


class _FakeSpeakerID:
    def __init__(self, identities: list[SimpleNamespace]) -> None:
        self._identities = list(identities)

    def identify(self, _audio_bytes: bytes) -> SimpleNamespace:
        if self._identities:
            return self._identities.pop(0)
        return SimpleNamespace(name="Guest", role="guest", score=0.1, matched=False)


def test_meeting_tool_tiers() -> None:
    assert ALL_VOICE_TOOL_SPECS["start_meeting"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["stop_meeting"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["save_meeting_action_items"].safety_level == ToolTier.CONFIRM_REQUIRED


def test_vad_splits_two_spoken_turns_with_silence() -> None:
    speech1 = _make_tone_pcm16(4000, 360)
    silence = _make_tone_pcm16(0, 750)
    speech2 = _make_tone_pcm16(4500, 360)
    combined = silence[:3200] + speech1 + silence + speech2 + silence
    turns = split_pcm_turns_vad(combined, sample_rate=16000, energy_threshold=350.0, min_silence_ms=600)
    assert len(turns) == 2
    assert all(clip[:4] == b"RIFF" for clip in turns)


@pytest.mark.asyncio
async def test_3_speaker_multilingual_meeting_report_privacy_and_confirmation_gate(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    shared_dir = tmp_path / "shared"
    db_path = tmp_path / "meeting_test.db"
    memory = MemoryStore(db_path)
    scheduler = ReminderScheduler(db_path)

    events: list[tuple[str, object]] = []

    speaker_id = _FakeSpeakerID(
        [
            SimpleNamespace(name="Vrushabh", role="host", score=0.91, matched=True),
            SimpleNamespace(name="Aman", role="teammate", score=0.84, matched=True),
            SimpleNamespace(name="Guest", role="guest", score=0.20, matched=False),  # Unenrolled -> Unknown Speaker
        ]
    )

    transcripts = [
        {"transcript": "We decided to finish the ESP32 wiring by Friday.", "language_code": "en-IN"},
        {"transcript": "Mi udya MQTT dashboard test करणार.", "language_code": "mr-IN"},
        {"transcript": "क्या हम demo slides कल शाम तक final करें?", "language_code": "hi-IN"},
    ]

    async def fake_transcribe(_wav: bytes) -> dict:
        return transcripts.pop(0)

    def fake_summarizer(title: str, turns) -> dict:
        return {
            "quick_summary": [
                f"{title} covered ESP32 wiring, MQTT testing, and demo slides.",
                "Team agreed to finalize wiring by Friday.",
                "Aman will test the MQTT dashboard tomorrow.",
            ],
            "key_decisions": ["Finalize ESP32 wiring by Friday."],
            "action_items": [
                {
                    "owner": "Vrushabh",
                    "task": "Finish ESP32 wiring",
                    "deadline": "Friday",
                    "deadline_iso": "2026-12-25T17:00:00+05:30",
                },
                {
                    "owner": "Aman",
                    "task": "Test MQTT dashboard",
                    "deadline": "tomorrow",
                    "deadline_iso": None,
                },
            ],
            "open_questions": ["Should demo slides be finalized tomorrow evening?"],
        }

    scribe = MeetingScribe(
        shared_dir=shared_dir,
        speaker_id=speaker_id,  # type: ignore[arg-type]
        memory_store=memory,
        scheduler=scheduler,
        transcribe_fn=fake_transcribe,
        summarizer_fn=fake_summarizer,
        announce_fn=lambda msg: events.append(("announce", msg)),
        on_recording_state=lambda rec, t: events.append(("state", (rec, t))),
    )

    # 1. Start meeting -> audible notice spoken BEFORE recording banner & flag
    start_res = await scribe.start_meeting("Sprint Sync")
    assert start_res["ok"] is True
    assert start_res["announced"] is True
    assert events[0] == ("announce", START_NOTICE_TEXT)
    assert events[1] == ("state", (True, "Sprint Sync"))

    # 2. Feed 3 multilingual audio turns (saves temp raw WAV chunks)
    clip = _make_tone_pcm16(3500, 300)
    await scribe.add_audio_chunk(clip, save_temp=True)
    await scribe.add_audio_chunk(clip, save_temp=True)
    await scribe.add_audio_chunk(clip, save_temp=True)
    temp_dir = scribe._temp_dir  # noqa: SLF001
    temp_files = list(scribe._temp_audio_files)  # noqa: SLF001
    assert temp_dir is not None and len(temp_files) == 3
    assert all(fp.exists() for fp in temp_files)

    # Verify speaker tags including Unknown Speaker fallback
    assert [t.speaker for t in scribe.current_turns] == ["Vrushabh", "Aman", UNKNOWN_SPEAKER]

    # 3. Stop meeting -> saves Markdown report inside JARVIS_SHARED_DIR/meetings/ and deletes temp raw audio
    stop_res = await scribe.stop_meeting()
    assert stop_res["ok"] is True
    assert stop_res["confirmation_required"] is True
    assert stop_res["temp_audio_deleted"] == 3
    assert events[-1] == ("state", (False, ""))

    # Privacy check: every raw audio chunk and temp dir is deleted
    assert all(not fp.exists() for fp in temp_files)
    assert not temp_dir.exists()

    # Markdown report check
    report_path = Path(stop_res["report_path"])
    assert report_path.parent == shared_dir / "meetings"
    assert report_path.name.endswith("_sprint_sync.md")
    md = report_path.read_text(encoding="utf-8")
    assert "## Quick Summary" in md
    assert "## Key Decisions Made" in md
    assert "## Who Is Doing What" in md
    assert "### Vrushabh" in md and "### Aman" in md
    assert "## Open Questions" in md
    assert "Vrushabh" in md and "Aman" in md and UNKNOWN_SPEAKER in md
    assert "करणार" in md and "demo slides" in md

    # 4. Team board MUST remain empty until explicit confirmation
    assert memory.list_facts(scope="team") == []
    with pytest.raises(PermissionError, match="CONFIRM_REQUIRED"):
        scribe.apply_meeting_actions(stop_res["meeting_id"], confirmed=False)
    assert memory.list_facts(scope="team") == []

    # 5. Confirmed -> writes tasks into SQLite 'team' board and creates deadline reminder
    applied = scribe.apply_meeting_actions(stop_res["meeting_id"], confirmed=True)
    assert applied["ok"] is True
    assert applied["saved_team_tasks"] == 2
    assert applied["created_reminders"] == 1
    assert len(memory.list_facts(scope="team")) == 2
    assert len(scheduler.list_reminders(scope="team")) == 1

    scheduler.close()
    memory.close()


def test_dashboard_includes_meeting_recording_banner(test_settings: Settings) -> None:
    app = create_app(settings=test_settings.model_copy(update={"jarvis_host": "test"}))
    with TestClient(app) as client:
        html = client.get("/dashboard").text
        assert "meetingBanner" in html
        assert "MEETING RECORDING" in html
        st = client.get("/api/dashboard/meetings/status").json()
        assert st["recording"] is False
