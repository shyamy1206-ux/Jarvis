"""Milestone 22: Multilingual Roommate Meeting Scribe with speaker tagging, privacy cleanup, and confirmation-gated task sync."""

from __future__ import annotations

import asyncio
import inspect
import io
import logging
import math
import re
import shutil
import struct
import tempfile
import uuid
import wave
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from brain.memory import MemoryStore
from brain.scheduler import ReminderScheduler
from brain.speaker_id import SpeakerIDEngine
from brain.voice import ensure_wav_bytes

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
START_NOTICE_TEXT = "Meeting recording started"
UNKNOWN_SPEAKER = "Unknown Speaker"


def _slugify_title(title: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (title or "meeting").strip().lower()).strip("_")
    return cleaned[:60] or "meeting"


def split_pcm_turns_vad(
    pcm16_bytes: bytes,
    *,
    sample_rate: int = 16000,
    frame_ms: int = 30,
    energy_threshold: float = 350.0,
    min_silence_ms: int = 600,
    min_speech_ms: int = 240,
) -> list[bytes]:
    """Split raw 16kHz mono PCM16 audio into spoken turns using RMS energy VAD; returns WAV byte clips."""
    if not pcm16_bytes:
        return []
    frame_samples = max(1, int(sample_rate * frame_ms / 1000))
    frame_bytes = frame_samples * 2
    silence_frames_limit = max(1, int(min_silence_ms / frame_ms))
    min_speech_frames = max(1, int(min_speech_ms / frame_ms))

    turns: list[bytes] = []
    active_frames: list[bytes] = []
    speech_frames = 0
    silent_run = 0

    for offset in range(0, len(pcm16_bytes) - frame_bytes + 1, frame_bytes):
        chunk = pcm16_bytes[offset : offset + frame_bytes]
        samples = struct.unpack(f"<{frame_samples}h", chunk)
        rms = math.sqrt(sum(s * s for s in samples) / frame_samples)
        is_speech = rms >= energy_threshold

        if is_speech:
            active_frames.append(chunk)
            speech_frames += 1
            silent_run = 0
        elif active_frames:
            active_frames.append(chunk)
            silent_run += 1
            if silent_run >= silence_frames_limit:
                if speech_frames >= min_speech_frames:
                    turns.append(ensure_wav_bytes(b"".join(active_frames), sample_rate=sample_rate, channels=1))
                active_frames = []
                speech_frames = 0
                silent_run = 0

    if active_frames and speech_frames >= min_speech_frames:
        turns.append(ensure_wav_bytes(b"".join(active_frames), sample_rate=sample_rate, channels=1))
    return turns


@dataclass
class MeetingTurn:
    speaker: str
    text: str
    language: str = "auto"
    timestamp: str = field(default_factory=lambda: datetime.now(IST).strftime("%H:%M:%S"))


@dataclass
class ActionItem:
    owner: str
    task: str
    deadline: str | None = None
    deadline_iso: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "owner": self.owner,
            "task": self.task,
            "deadline": self.deadline,
            "deadline_iso": self.deadline_iso,
        }


_DECISION_MARKERS = re.compile(
    r"\b(decided|agreed|finalized|approved|confirmed|let'?s use|we will use|fix|निर्णय|ठरले|तय)\b",
    re.IGNORECASE,
)
_DEADLINE_RE = re.compile(
    r"\b(by\s+[A-Za-z0-9 ,:-]+|before\s+[A-Za-z0-9 ,:-]+|tomorrow|tonight|friday|monday|tuesday|wednesday|thursday|saturday|sunday|उद्या|कल|सोमवार|शुक्रवार)\b",
    re.IGNORECASE,
)
_TASK_VERB_RE = re.compile(
    r"\b(will|should|needs? to|need to|going to|finish|build|wire|test|submit|upload|prepare|fix|check|send|करणार|करेगा|करना है|बनवायचा|करेन)\b",
    re.IGNORECASE,
)


def extract_structured_notes_fallback(title: str, turns: list[MeetingTurn]) -> dict[str, Any]:
    """Deterministic multilingual fallback extractor when no LLM summarizer is attached."""
    summary_bullets: list[str] = []
    decisions: list[str] = []
    action_items: list[ActionItem] = []
    open_questions: list[str] = []

    for t in turns:
        txt = t.text.strip()
        if not txt:
            continue
        if len(summary_bullets) < 5:
            summary_bullets.append(f"{t.speaker}: {txt}")
        if _DECISION_MARKERS.search(txt):
            decisions.append(f"{t.speaker}: {txt}")
        if "?" in txt:
            open_questions.append(f"{t.speaker}: {txt}")
        if _TASK_VERB_RE.search(txt) and "?" not in txt:
            dl_match = _DEADLINE_RE.search(txt)
            dl_text = dl_match.group(0).strip() if dl_match else None
            action_items.append(ActionItem(owner=t.speaker, task=txt, deadline=dl_text))

    if not summary_bullets:
        summary_bullets.append(f"Meeting '{title}' ended with no spoken transcript recorded.")

    return {
        "quick_summary": summary_bullets[:5],
        "key_decisions": decisions,
        "action_items": [item.to_dict() for item in action_items],
        "open_questions": open_questions,
    }


def render_meeting_markdown(
    *,
    title: str,
    meeting_date: str,
    notes: dict[str, Any],
    turns: list[MeetingTurn],
) -> str:
    """Render clean Markdown meeting notes with the 4 required sections + transcript."""
    lines: list[str] = [f"# {title}", "", f"**Date:** {meeting_date}", ""]

    lines.append("## Quick Summary")
    summary_items = notes.get("quick_summary") or ["No summary available."]
    for bullet in summary_items[:5]:
        lines.append(f"- {bullet}")
    lines.append("")

    lines.append("## Key Decisions Made")
    decisions = notes.get("key_decisions") or []
    if decisions:
        for dec in decisions:
            lines.append(f"- {dec}")
    else:
        lines.append("- No formal decisions recorded.")
    lines.append("")

    lines.append("## Who Is Doing What")
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in notes.get("action_items") or []:
        owner = str(item.get("owner") or UNKNOWN_SPEAKER).strip()
        grouped.setdefault(owner, []).append(item)
    if grouped:
        for owner, items in grouped.items():
            lines.append(f"### {owner}")
            for it in items:
                dl = f" *(Deadline: {it['deadline']})*" if it.get("deadline") else ""
                lines.append(f"- [ ] {it.get('task', '')}{dl}")
    else:
        lines.append("- No action items extracted.")
    lines.append("")

    lines.append("## Open Questions")
    questions = notes.get("open_questions") or []
    if questions:
        for q in questions:
            lines.append(f"- {q}")
    else:
        lines.append("- None.")
    lines.append("")

    lines.append("## Speaker-Tagged Transcript")
    for t in turns:
        lines.append(f"- **[{t.timestamp}] {t.speaker}** ({t.language}): {t.text}")
    lines.append("")
    return "\n".join(lines)


class MeetingScribe:
    """Records multilingual team meetings with audible notice, speaker tagging, and privacy-first cleanup."""

    def __init__(
        self,
        *,
        shared_dir: str | Path = "data/shared",
        speaker_id: SpeakerIDEngine | None = None,
        memory_store: MemoryStore | None = None,
        scheduler: ReminderScheduler | None = None,
        transcribe_fn: Callable[[bytes], Any] | None = None,
        summarizer_fn: Callable[[str, list[MeetingTurn]], Any] | None = None,
        announce_fn: Callable[[str], Any] | None = None,
        on_recording_state: Callable[[bool, str], Any] | None = None,
    ) -> None:
        self.shared_dir = Path(shared_dir)
        self.meetings_dir = self.shared_dir / "meetings"
        self.speaker_id = speaker_id
        self.memory = memory_store
        self.scheduler = scheduler
        self._transcribe_fn = transcribe_fn
        self._summarizer_fn = summarizer_fn
        self._announce_fn = announce_fn
        self._on_recording_state = on_recording_state

        self.recording: bool = False
        self.current_meeting_id: str | None = None
        self.current_title: str = ""
        self.current_turns: list[MeetingTurn] = []
        self._temp_dir: Path | None = None
        self._temp_audio_files: list[Path] = []
        self.pending_meetings: dict[str, dict[str, Any]] = {}

    def status(self) -> dict[str, Any]:
        return {
            "recording": self.recording,
            "meeting_id": self.current_meeting_id,
            "title": self.current_title,
            "turn_count": len(self.current_turns),
            "pending_confirmations": list(self.pending_meetings.keys()),
        }

    async def _maybe_await(self, value: Any) -> Any:
        if inspect.isawaitable(value):
            return await value
        return value

    async def start_meeting(self, title: str) -> dict[str, Any]:
        """SAFE tool: announce audibly, show dashboard banner, then start recording."""
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Meeting title must not be empty.")
        if self.recording:
            return {
                "ok": False,
                "error": f"Meeting '{self.current_title}' is already recording. Stop it first.",
                **self.status(),
            }

        # 1. Speak audible notice BEFORE recording begins
        announced = False
        if self._announce_fn is not None:
            await self._maybe_await(self._announce_fn(START_NOTICE_TEXT))
            announced = True

        # 2. Initialize isolated session + temp audio directory
        self.current_meeting_id = f"mtg_{uuid.uuid4().hex[:8]}"
        self.current_title = clean_title
        self.current_turns = []
        self._temp_audio_files = []
        self._temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_meeting_"))
        self.recording = True

        # 3. Light up bright Dashboard indicator
        if self._on_recording_state is not None:
            await self._maybe_await(self._on_recording_state(True, clean_title))

        return {
            "ok": True,
            "notice_spoken": START_NOTICE_TEXT,
            "announced": announced,
            **self.status(),
        }

    def add_transcript_turn(self, speaker: str, text: str, *, language: str = "auto") -> MeetingTurn:
        """Append a speaker-tagged transcript turn to the active meeting."""
        if not self.recording:
            raise RuntimeError("No active meeting. Call start_meeting(title) first.")
        turn = MeetingTurn(
            speaker=(speaker or UNKNOWN_SPEAKER).strip() or UNKNOWN_SPEAKER,
            text=(text or "").strip(),
            language=(language or "auto").strip(),
        )
        self.current_turns.append(turn)
        return turn

    def _identify_speaker_safe(self, audio_bytes: bytes) -> str:
        if self.speaker_id is None:
            return UNKNOWN_SPEAKER
        try:
            identity = self.speaker_id.identify(audio_bytes)
            if identity.matched and identity.name:
                return identity.name
        except Exception as exc:  # noqa: BLE001
            logger.debug("Speaker ID fallback to Unknown Speaker: %s", exc)
        return UNKNOWN_SPEAKER

    async def add_audio_chunk(self, audio_bytes: bytes, *, save_temp: bool = True) -> list[MeetingTurn]:
        """Split an audio chunk via VAD, save temporary raw chunks, tag speakers, and transcribe."""
        if not self.recording:
            raise RuntimeError("No active meeting. Call start_meeting(title) first.")

        wav_bytes = ensure_wav_bytes(audio_bytes, sample_rate=16000, channels=1)
        if save_temp and self._temp_dir is not None:
            tmp_file = self._temp_dir / f"chunk_{uuid.uuid4().hex[:8]}.wav"
            tmp_file.write_bytes(wav_bytes)
            self._temp_audio_files.append(tmp_file)

        # Split raw PCM16 body via VAD if multiple turns exist; fall back to full clip
        clips = [wav_bytes]
        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                if wf.getnchannels() == 1 and wf.getsampwidth() == 2:
                    vad_turns = split_pcm_turns_vad(wf.readframes(wf.getnframes()), sample_rate=wf.getframerate())
                    if vad_turns:
                        clips = vad_turns
        except Exception:  # noqa: BLE001
            clips = [wav_bytes]

        added: list[MeetingTurn] = []
        for clip in clips:
            speaker = self._identify_speaker_safe(clip)
            transcript = ""
            lang = "auto"
            if self._transcribe_fn is not None:
                res = await self._maybe_await(self._transcribe_fn(clip))
                if isinstance(res, dict):
                    transcript = str(res.get("transcript") or res.get("text") or "").strip()
                    lang = str(res.get("language_code") or "auto")
                else:
                    transcript = str(res or "").strip()
            if transcript:
                added.append(self.add_transcript_turn(speaker, transcript, language=lang))
        return added

    def _cleanup_temp_audio(self) -> int:
        deleted_count = 0
        for fp in list(self._temp_audio_files):
            try:
                if fp.exists():
                    fp.unlink()
                    deleted_count += 1
            except OSError as exc:
                logger.warning("Failed to delete temp meeting audio %s: %s", fp, exc)
        self._temp_audio_files.clear()

        if self._temp_dir is not None and self._temp_dir.exists():
            shutil.rmtree(self._temp_dir, ignore_errors=True)
        self._temp_dir = None
        return deleted_count

    async def stop_meeting(self) -> dict[str, Any]:
        """SAFE tool: stop recording, save Markdown summary, delete raw temp audio, and request confirmation for tasks."""
        if not self.recording:
            return {"ok": False, "error": "No meeting is currently recording."}

        meeting_id = self.current_meeting_id or f"mtg_{uuid.uuid4().hex[:8]}"
        title = self.current_title
        turns = list(self.current_turns)
        self.recording = False

        if self._on_recording_state is not None:
            await self._maybe_await(self._on_recording_state(False, ""))

        today_str = datetime.now(IST).strftime("%Y-%m-%d")
        safe_slug = _slugify_title(title)
        self.meetings_dir.mkdir(parents=True, exist_ok=True)
        report_path = self.meetings_dir / f"{today_str}_{safe_slug}.md"

        try:
            if self._summarizer_fn is not None:
                notes = await self._maybe_await(self._summarizer_fn(title, turns))
            else:
                notes = extract_structured_notes_fallback(title, turns)

            md = render_meeting_markdown(title=title, meeting_date=today_str, notes=notes, turns=turns)
            report_path.write_text(md, encoding="utf-8")
        finally:
            # Privacy rule: ALWAYS delete temporary raw audio chunks after saving summary
            deleted_audio_files = self._cleanup_temp_audio()
            self.current_meeting_id = None
            self.current_title = ""
            self.current_turns = []

        action_items = list(notes.get("action_items") or [])
        if action_items:
            self.pending_meetings[meeting_id] = {
                "title": title,
                "report_path": str(report_path),
                "action_items": action_items,
            }

        return {
            "ok": True,
            "meeting_id": meeting_id,
            "title": title,
            "report_path": str(report_path),
            "temp_audio_deleted": deleted_audio_files,
            "action_items": action_items,
            "confirmation_required": bool(action_items),
            "message": (
                f"Meeting notes saved to {report_path.name}. "
                f"Should I copy {len(action_items)} action items to the shared team board and set reminders?"
                if action_items
                else f"Meeting notes saved to {report_path.name}."
            ),
        }

    def apply_meeting_actions(
        self,
        meeting_id: str,
        *,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """CONFIRM_REQUIRED: copy extracted meeting action items to SQLite 'team' board and create reminders."""
        if not confirmed:
            raise PermissionError(
                "Copying meeting action items to the team board requires explicit confirmation (CONFIRM_REQUIRED)."
            )
        pending = self.pending_meetings.pop(meeting_id, None)
        if pending is None:
            raise KeyError(f"No pending meeting action items found for '{meeting_id}'.")

        saved_tasks: list[dict[str, Any]] = []
        created_reminders: list[dict[str, Any]] = []

        for idx, item in enumerate(pending["action_items"], start=1):
            owner = str(item.get("owner") or UNKNOWN_SPEAKER).strip()
            task_text = str(item.get("task") or "").strip()
            deadline = item.get("deadline")
            deadline_iso = item.get("deadline_iso")
            key = f"mtg_{meeting_id}_task_{idx}"
            value = f"{owner}: {task_text}" + (f" (Due: {deadline})" if deadline else "")

            if self.memory is not None:
                saved = self.memory.remember_fact(
                    key,
                    value,
                    category="task",
                    scope="team",
                    owner_name=owner,
                )
                saved_tasks.append(saved)
            if self.scheduler is not None and deadline_iso:
                rem = self.scheduler.set_reminder(
                    f"[{owner}] {task_text}",
                    str(deadline_iso),
                    target_device="pc",
                    scope="team",
                )
                created_reminders.append(rem)

        return {
            "ok": True,
            "meeting_id": meeting_id,
            "saved_team_tasks": len(saved_tasks),
            "created_reminders": len(created_reminders),
        }
