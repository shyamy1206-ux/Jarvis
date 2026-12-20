"""Milestone 40: Ultra-compact 3-line HUD formatter, live modes, and /ws/hud event hub."""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from uuid import uuid4

from fastapi import WebSocket

from brain.language import detect_language, sanitize_spoken_reply
from shared.protocol import utc_now_iso

logger = logging.getLogger(__name__)

HUD_MAX_LINES = 3
HUD_MAX_CHARS_PER_LINE = 28

_ELLIPSIS = "…"
_URGENT_KEYWORDS = frozenset({"urgent", "critical", "emergency", "high_alert", "sensor_alert", "alert"})
_URGENT_PREFIX_RE = re.compile(
    r"^\s*(?:\[\s*(urgent|critical|emergency|alert)\s*\]\s*[:\-!]?|(urgent|critical|emergency|alert)\s*[:\-!])",
    re.IGNORECASE,
)

# Devanagari combining vowel signs, anusvara, visarga, nukta, virama/halant, etc.
_DEV_COMBINING_RANGES = (
    (0x0900, 0x0903),
    (0x093A, 0x094F),
    (0x0951, 0x0957),
    (0x0962, 0x0963),
)

_EMOJI_OR_CTRL_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\u200B-\u200F"
    "\uFE0E-\uFE0F"
    "]+",
    flags=re.UNICODE,
)


class HudMode(str, Enum):
    """Voice-selectable live HUD operating modes."""

    LIVE_SUBTITLES = "live_subtitles"
    WORKBENCH_GUIDE = "workbench_guide"
    MINIMAL_ALERT = "minimal_alert"


class HudCardKind(str, Enum):
    """Semantic display card type for smart-glasses / phone HUD."""

    REPLY = "reply"
    SUBTITLE = "subtitle"
    GUIDE = "guide"
    ALERT = "alert"
    STATUS = "status"
    BLANK = "blank"


MODE_LABELS: dict[HudMode, str] = {
    HudMode.LIVE_SUBTITLES: "LIVE SUBTITLES",
    HudMode.WORKBENCH_GUIDE: "WORKBENCH GUIDE",
    HudMode.MINIMAL_ALERT: "MINIMAL ALERT",
}

_MODE_VOICE_PATTERNS: list[tuple[HudMode, re.Pattern[str]]] = [
    (
        HudMode.LIVE_SUBTITLES,
        re.compile(
            r"\b(live\s+subtitles?|subtitle\s+mode|captions?\s+mode|start\s+subtitles?|"
            r"hud\s+subtitles?|turn\s+on\s+subtitles?)\b|"
            r"(सबटाइटल|सबटायटल)\s*(मोड|चालू|सुरू)?",
            re.IGNORECASE,
        ),
    ),
    (
        HudMode.WORKBENCH_GUIDE,
        re.compile(
            r"\b(workbench\s+guide|workbench\s+mode|wiring\s+guide|guide\s+mode|"
            r"step\s+guide|hud\s+guide|start\s+guide)\b|"
            r"(वर्कबेंच|गाइड|गाईड)\s*(मोड|चालू|सुरू)?",
            re.IGNORECASE,
        ),
    ),
    (
        HudMode.MINIMAL_ALERT,
        re.compile(
            r"\b(minimal\s+alerts?|minimal\s+mode|alerts?\s+only|quiet\s+hud|"
            r"blank\s+hud|silent\s+hud|hud\s+minimal)\b|"
            r"(मिनिमल\s*(अलर्ट|मोड)|शांत\s*मोड)",
            re.IGNORECASE,
        ),
    ),
]

_NEXT_STEP_RE = re.compile(
    r"\b(next\s+step|advance\s+step|next\s+wiring\s+step|go\s+next|pudhch[aiy]\s+(step|payri|tappa)|agla\s+step)\b|"
    r"(पुढची\s*पायरी|पुढचा\s*टप्पा|पुढचा\s*स्टेप|अगला\s*स्टेप|अगला\s*कदम)",
    re.IGNORECASE,
)

_PREV_STEP_RE = re.compile(
    r"\b(prev(?:ious)?\s+step|back\s+step|go\s+back|step\s+back|magch[aiy]\s+(step|payri)|pichla\s+step)\b|"
    r"(मागील\s*पायरी|पिछला\s*स्टेप|पिछला\s*कदम)",
    re.IGNORECASE,
)

_REPEAT_STEP_RE = re.compile(
    r"\b(repeat\s+step|current\s+step|show\s+step|read\s+step)\b",
    re.IGNORECASE,
)


def _is_combining_mark(ch: str) -> bool:
    if unicodedata.combining(ch) != 0:
        return True
    cp = ord(ch)
    for lo, hi in _DEV_COMBINING_RANGES:
        if lo <= cp <= hi:
            return True
    return False


def _split_graphemes(text: str) -> list[str]:
    """Group base characters with trailing combining marks/Devanagari matras."""
    clusters: list[str] = []
    for ch in text:
        if clusters and _is_combining_mark(ch):
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


def clean_hud_text(text: str) -> str:
    """Strip markdown, emojis, and excess whitespace for clutter-free micro-displays."""
    cleaned = sanitize_spoken_reply(text or "")
    cleaned = _EMOJI_OR_CTRL_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def clean_hud_header(text: str) -> str:
    """Clean a compact HUD header while preserving structural arrows/underscores (e.g., MR->EN, BATT_TEMP)."""
    cleaned = _EMOJI_OR_CTRL_RE.sub("", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _truncate_single_line(
    text: str,
    max_chars: int = HUD_MAX_CHARS_PER_LINE,
    *,
    add_ellipsis: bool = True,
    preserve_header_symbols: bool = False,
) -> str:
    """Truncate a single line strictly within max_chars without splitting Devanagari clusters."""
    cleaned = clean_hud_header(text) if preserve_header_symbols else clean_hud_text(text)
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= 1:
        return _ELLIPSIS if add_ellipsis else cleaned[:max_chars]

    limit = max_chars - 1 if add_ellipsis else max_chars
    clusters = _split_graphemes(cleaned)
    out: list[str] = []
    used = 0
    for cluster in clusters:
        if used + len(cluster) > limit:
            break
        out.append(cluster)
        used += len(cluster)

    result = "".join(out).rstrip(" ,;:-")
    if add_ellipsis:
        if not result:
            return _ELLIPSIS
        return f"{result}{_ELLIPSIS}"
    return result


def wrap_to_hud_lines(
    text: str,
    *,
    max_lines: int = HUD_MAX_LINES,
    max_chars: int = HUD_MAX_CHARS_PER_LINE,
    header: str | None = None,
) -> list[str]:
    """Wrap and cleanly truncate text into at most `max_lines` lines of `max_chars` chars each.

    Strictly guarantees:
    - len(lines) <= max_lines
    - len(line) <= max_chars for every line
    - Devanagari combining marks are never orphaned at line starts
    """
    if max_lines <= 0 or max_chars <= 0:
        return []

    lines: list[str] = []
    remaining_lines = max_lines

    if header:
        header_clean = _truncate_single_line(
            header,
            max_chars=max_chars,
            add_ellipsis=True,
            preserve_header_symbols=True,
        )
        if header_clean:
            lines.append(header_clean)
            remaining_lines -= 1

    body = clean_hud_text(text)
    if not body or remaining_lines <= 0:
        return lines

    # Tokenize into whitespace-delimited words; break oversized words by grapheme cluster.
    chunks: list[str] = []
    for word in body.split(" "):
        if not word:
            continue
        if len(word) <= max_chars:
            chunks.append(word)
        else:
            current = ""
            for cluster in _split_graphemes(word):
                if current and len(current) + len(cluster) > max_chars:
                    chunks.append(current)
                    current = cluster
                else:
                    current += cluster
            if current:
                chunks.append(current)

    body_lines: list[str] = []
    current_line = ""
    idx = 0
    truncated = False

    while idx < len(chunks):
        word = chunks[idx]
        if not current_line:
            current_line = word
            idx += 1
        elif len(current_line) + 1 + len(word) <= max_chars:
            current_line = f"{current_line} {word}"
            idx += 1
        else:
            body_lines.append(current_line)
            current_line = ""
            if len(body_lines) == remaining_lines:
                truncated = True
                break

    if current_line and len(body_lines) < remaining_lines:
        body_lines.append(current_line)
    elif current_line and len(body_lines) == remaining_lines:
        truncated = True

    if truncated and body_lines:
        last = body_lines[-1]
        if not last.endswith(_ELLIPSIS):
            body_lines[-1] = _truncate_single_line(last, max_chars=max_chars, add_ellipsis=True)
            # If last already fit max_chars - 1, _truncate_single_line wouldn't append ellipsis; force it.
            if not body_lines[-1].endswith(_ELLIPSIS):
                trimmed = _truncate_single_line(last, max_chars=max_chars - 1, add_ellipsis=False).rstrip(" ,;:-")
                body_lines[-1] = f"{trimmed}{_ELLIPSIS}"

    lines.extend(body_lines[:remaining_lines])
    return lines


def is_urgent_notification(
    notification: dict[str, Any] | str,
    *,
    priority: str | None = None,
    is_urgent: bool = False,
) -> bool:
    """Determine whether a Milestone 33 notification or sensor alert qualifies as URGENT."""
    if is_urgent:
        return True
    if priority and priority.strip().lower() in _URGENT_KEYWORDS:
        return True

    if isinstance(notification, str):
        return bool(_URGENT_PREFIX_RE.search(notification))

    if bool(notification.get("is_urgent")) or bool(notification.get("is_sensor_alert")):
        return True
    for field_name in ("priority", "severity", "level", "category", "source"):
        val = str(notification.get(field_name) or "").strip().lower()
        if val in _URGENT_KEYWORDS:
            return True
    msg = str(notification.get("message") or notification.get("body") or notification.get("title") or "")
    return bool(_URGENT_PREFIX_RE.search(msg))


def normalize_hud_mode(value: HudMode | str) -> HudMode:
    """Parse a mode name or voice label into HudMode."""
    if isinstance(value, HudMode):
        return value
    raw = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "live_subtitles": HudMode.LIVE_SUBTITLES,
        "live_subtitle": HudMode.LIVE_SUBTITLES,
        "subtitles": HudMode.LIVE_SUBTITLES,
        "subtitle": HudMode.LIVE_SUBTITLES,
        "captions": HudMode.LIVE_SUBTITLES,
        "workbench_guide": HudMode.WORKBENCH_GUIDE,
        "workbench": HudMode.WORKBENCH_GUIDE,
        "guide": HudMode.WORKBENCH_GUIDE,
        "wiring_guide": HudMode.WORKBENCH_GUIDE,
        "minimal_alert": HudMode.MINIMAL_ALERT,
        "minimal": HudMode.MINIMAL_ALERT,
        "alert_only": HudMode.MINIMAL_ALERT,
        "silent": HudMode.MINIMAL_ALERT,
    }
    if raw in aliases:
        return aliases[raw]
    raise ValueError(
        f"Unsupported HUD mode '{value}'. Use 'live_subtitles', 'workbench_guide', or 'minimal_alert'."
    )


def parse_hud_voice_command(text: str) -> dict[str, Any] | None:
    """Recognize voice commands that switch HUD modes or advance Workbench Guide steps."""
    cleaned = (text or "").strip()
    if not cleaned:
        return None

    for mode, pattern in _MODE_VOICE_PATTERNS:
        if pattern.search(cleaned):
            return {"action": "set_mode", "mode": mode}

    if _NEXT_STEP_RE.search(cleaned):
        return {"action": "next_step"}
    if _PREV_STEP_RE.search(cleaned):
        return {"action": "prev_step"}
    if _REPEAT_STEP_RE.search(cleaned):
        return {"action": "repeat_step"}
    return None


@dataclass
class HudCard:
    """Wire-ready 3-line display card pushed over /ws/hud to Phone Simulator or BLE glasses."""

    mode: HudMode
    kind: HudCardKind
    lines: list[str]
    language: str = "en"
    priority: str = "normal"
    is_urgent: bool = False
    is_blank: bool = False
    source: str = "system"
    step_index: int | None = None
    step_total: int | None = None
    guide_title: str = ""
    guide_completed: bool = False
    ttl_seconds: float | None = None
    card_id: str = field(default_factory=lambda: uuid4().hex[:12])
    timestamp: str = field(default_factory=utc_now_iso)

    def __post_init__(self) -> None:
        if len(self.lines) > HUD_MAX_LINES:
            raise ValueError(f"HUD card exceeds {HUD_MAX_LINES} lines.")
        for line in self.lines:
            if len(line) > HUD_MAX_CHARS_PER_LINE:
                raise ValueError(f"HUD line exceeds {HUD_MAX_CHARS_PER_LINE} chars: {line!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "card_id": self.card_id,
            "mode": self.mode.value,
            "kind": self.kind.value,
            "lines": list(self.lines),
            "text": "\n".join(self.lines),
            "max_lines": HUD_MAX_LINES,
            "max_chars_per_line": HUD_MAX_CHARS_PER_LINE,
            "language": self.language,
            "priority": self.priority,
            "is_urgent": self.is_urgent,
            "is_blank": self.is_blank,
            "source": self.source,
            "step_index": self.step_index,
            "step_total": self.step_total,
            "guide_title": self.guide_title,
            "guide_completed": self.guide_completed,
            "ttl_seconds": self.ttl_seconds,
            "timestamp": self.timestamp,
        }


def blank_card(mode: HudMode = HudMode.MINIMAL_ALERT) -> HudCard:
    """Create an intentionally blank card (used by Minimal Alert when idle)."""
    return HudCard(
        mode=mode,
        kind=HudCardKind.BLANK,
        lines=[],
        language="en",
        priority="normal",
        is_urgent=False,
        is_blank=True,
        source="system",
    )


def format_status_card(mode: HudMode, detail: str = "") -> HudCard:
    """Create a crisp mode-confirmation card."""
    header = MODE_LABELS[mode]
    lines = wrap_to_hud_lines(detail, max_lines=HUD_MAX_LINES, max_chars=HUD_MAX_CHARS_PER_LINE, header=header)
    return HudCard(
        mode=mode,
        kind=HudCardKind.STATUS,
        lines=lines,
        language="en",
        priority="normal",
        is_urgent=False,
        is_blank=False,
        source="hud_mode",
        ttl_seconds=4.0,
    )


def format_reply_card(
    text: str,
    *,
    language: str | None = None,
    mode: HudMode = HudMode.LIVE_SUBTITLES,
    source: str = "reply",
) -> HudCard:
    """Format any English/Hindi/Marathi/code-mixed Jarvis reply into a 3-line HUD card."""
    detected_lang = language or detect_language(text).value
    lines = wrap_to_hud_lines(text, max_lines=HUD_MAX_LINES, max_chars=HUD_MAX_CHARS_PER_LINE)
    return HudCard(
        mode=mode,
        kind=HudCardKind.REPLY,
        lines=lines,
        language=detected_lang,
        priority="normal",
        is_urgent=False,
        is_blank=len(lines) == 0,
        source=source,
        ttl_seconds=8.0,
    )


def format_subtitle_card(
    text: str,
    *,
    source_language: str | None = None,
    target_language: str = "en",
    translated_text: str | None = None,
) -> HudCard:
    """Format a live spoken/translated caption into a crisp 3-line Live Subtitles card."""
    src_lang = (source_language or detect_language(text).value).lower()
    tgt_lang = (target_language or "en").lower()
    display_text = translated_text if translated_text is not None else text
    header = f"{src_lang.upper()[:2]}->{tgt_lang.upper()[:2]}" if translated_text and src_lang != tgt_lang else None
    lines = wrap_to_hud_lines(
        display_text,
        max_lines=HUD_MAX_LINES,
        max_chars=HUD_MAX_CHARS_PER_LINE,
        header=header,
    )
    return HudCard(
        mode=HudMode.LIVE_SUBTITLES,
        kind=HudCardKind.SUBTITLE,
        lines=lines,
        language=tgt_lang if translated_text else src_lang,
        priority="normal",
        is_urgent=False,
        is_blank=len(lines) == 0,
        source="live_subtitle",
        ttl_seconds=6.0,
    )


def format_urgent_alert_card(
    message: str,
    *,
    title: str = "URGENT",
    source: str = "notification_m33",
    sensor_topic: str | None = None,
    language: str | None = None,
    mode: HudMode = HudMode.MINIMAL_ALERT,
) -> HudCard:
    """Format an URGENT notification (Milestone 33) or sensor threshold alert."""
    cleaned_msg = _URGENT_PREFIX_RE.sub("", message or "").strip() or (message or "")
    detected_lang = language or detect_language(cleaned_msg).value
    if sensor_topic:
        short_topic = sensor_topic.split("/")[-1].upper()[:16]
        header = f"! ALERT {short_topic}"
    else:
        short_title = clean_hud_text(title).upper()
        header = f"! {short_title}" if not short_title.startswith("!") else short_title
        if "URGENT" not in header and "ALERT" not in header:
            header = f"! URGENT: {short_title}"
    lines = wrap_to_hud_lines(
        cleaned_msg,
        max_lines=HUD_MAX_LINES,
        max_chars=HUD_MAX_CHARS_PER_LINE,
        header=header,
    )
    return HudCard(
        mode=mode,
        kind=HudCardKind.ALERT,
        lines=lines,
        language=detected_lang,
        priority="urgent",
        is_urgent=True,
        is_blank=False,
        source=source,
        ttl_seconds=12.0,
    )


def format_workbench_step_card(
    title: str,
    step_text: str,
    *,
    step_index: int,
    step_total: int,
    language: str | None = None,
    completed: bool = False,
) -> HudCard:
    """Format a pinned Workbench Guide step card (header: '1/4 Title' + 2 wrapped lines)."""
    total = max(step_total, 1)
    idx = min(max(step_index, 0), total - 1)
    clean_title = clean_hud_text(title)
    if completed:
        header = f"DONE {total}/{total} {clean_title}".strip()
        body = step_text or "All steps complete"
    else:
        header = f"{idx + 1}/{total} {clean_title}".strip()
        body = step_text
    detected_lang = language or detect_language(body).value
    lines = wrap_to_hud_lines(
        body,
        max_lines=HUD_MAX_LINES,
        max_chars=HUD_MAX_CHARS_PER_LINE,
        header=header,
    )
    return HudCard(
        mode=HudMode.WORKBENCH_GUIDE,
        kind=HudCardKind.GUIDE,
        lines=lines,
        language=detected_lang,
        priority="normal",
        is_urgent=False,
        is_blank=False,
        source="workbench_guide",
        step_index=idx,
        step_total=total,
        guide_title=clean_title,
        guide_completed=completed,
        ttl_seconds=None,  # Pinned until user advances or switches mode
    )


class HudEventHub:
    """Manages active HUD mode, pinned Workbench Guide state, and /ws/hud WebSocket clients."""

    def __init__(self, *, max_history: int = 20, initial_mode: HudMode = HudMode.LIVE_SUBTITLES) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()
        self.mode: HudMode = initial_mode
        self.guide_title: str = ""
        self.guide_steps: list[str] = []
        self.guide_index: int = 0
        self.guide_completed: bool = False
        self.last_card: HudCard = (
            blank_card(HudMode.MINIMAL_ALERT)
            if initial_mode == HudMode.MINIMAL_ALERT
            else format_status_card(initial_mode, "HUD ready")
        )
        self.history: deque[HudCard] = deque(maxlen=max_history)

    # ---------------- Pure synchronous state transitions ----------------

    def set_mode(self, mode: HudMode | str) -> HudCard:
        new_mode = normalize_hud_mode(mode)
        self.mode = new_mode
        if new_mode == HudMode.MINIMAL_ALERT:
            card = blank_card(HudMode.MINIMAL_ALERT)
        elif new_mode == HudMode.WORKBENCH_GUIDE:
            if self.guide_steps:
                card = self._build_current_guide_card()
            else:
                card = format_status_card(new_mode, "No guide loaded")
        else:
            card = format_status_card(new_mode, "Captions active")
        self._record_card(card)
        return card

    def load_guide(
        self,
        title: str,
        steps: list[str],
        *,
        start_index: int = 0,
        activate: bool = True,
    ) -> HudCard:
        cleaned_steps = [clean_hud_text(s) for s in steps if clean_hud_text(s)]
        if not cleaned_steps:
            raise ValueError("Workbench guide requires at least one non-empty step.")
        self.guide_title = clean_hud_text(title) or "Guide"
        self.guide_steps = cleaned_steps
        self.guide_index = min(max(int(start_index), 0), len(cleaned_steps) - 1)
        self.guide_completed = False
        if activate:
            self.mode = HudMode.WORKBENCH_GUIDE
        card = self._build_current_guide_card()
        if activate:
            self._record_card(card)
        return card

    def _build_current_guide_card(self) -> HudCard:
        if not self.guide_steps:
            return format_status_card(HudMode.WORKBENCH_GUIDE, "No guide loaded")
        return format_workbench_step_card(
            self.guide_title,
            self.guide_steps[self.guide_index],
            step_index=self.guide_index,
            step_total=len(self.guide_steps),
            completed=self.guide_completed,
        )

    def next_step(self) -> HudCard:
        if not self.guide_steps:
            card = format_status_card(HudMode.WORKBENCH_GUIDE, "No guide loaded")
            self._record_card(card)
            return card
        self.mode = HudMode.WORKBENCH_GUIDE
        if self.guide_index < len(self.guide_steps) - 1:
            self.guide_index += 1
            self.guide_completed = False
        else:
            self.guide_completed = True
        card = self._build_current_guide_card()
        self._record_card(card)
        return card

    def prev_step(self) -> HudCard:
        if not self.guide_steps:
            card = format_status_card(HudMode.WORKBENCH_GUIDE, "No guide loaded")
            self._record_card(card)
            return card
        self.mode = HudMode.WORKBENCH_GUIDE
        self.guide_completed = False
        if self.guide_index > 0:
            self.guide_index -= 1
        card = self._build_current_guide_card()
        self._record_card(card)
        return card

    def current_guide_card(self) -> HudCard | None:
        if not self.guide_steps:
            return None
        return self._build_current_guide_card()

    def clear_alert(self) -> HudCard:
        """Restore the active mode's idle card after dismissing an urgent alert."""
        if self.mode == HudMode.MINIMAL_ALERT:
            card = blank_card(HudMode.MINIMAL_ALERT)
        elif self.mode == HudMode.WORKBENCH_GUIDE and self.guide_steps:
            card = self._build_current_guide_card()
        else:
            card = format_status_card(self.mode, "Captions active")
        self._record_card(card)
        return card

    def process_reply(
        self,
        text: str,
        *,
        language: str | None = None,
        source: str = "reply",
    ) -> HudCard | None:
        """Format a Jarvis reply unless Minimal Alert is silent or Workbench Guide is pinned."""
        if self.mode in {HudMode.MINIMAL_ALERT, HudMode.WORKBENCH_GUIDE}:
            return None
        card = format_reply_card(text, language=language, mode=self.mode, source=source)
        self._record_card(card)
        return card

    def process_subtitle(
        self,
        text: str,
        *,
        source_language: str | None = None,
        target_language: str = "en",
        translated_text: str | None = None,
    ) -> HudCard | None:
        """Format live multilingual subtitles only when in Live Subtitles mode."""
        if self.mode != HudMode.LIVE_SUBTITLES:
            return None
        card = format_subtitle_card(
            text,
            source_language=source_language,
            target_language=target_language,
            translated_text=translated_text,
        )
        self._record_card(card)
        return card

    def process_notification(
        self,
        message: str,
        *,
        title: str = "Notification",
        priority: str = "normal",
        is_urgent: bool = False,
        source: str = "notification_m33",
        sensor_topic: str | None = None,
        language: str | None = None,
    ) -> HudCard | None:
        """Route a Milestone 33 notification according to the active HUD mode.

        - Minimal Alert: completely silent (returns None) unless URGENT or sensor alert.
        - Workbench Guide: stays pinned on non-urgent updates; URGENT breaks through.
        - Live Subtitles: displays urgent as ALERT, non-urgent as compact reply card.
        """
        urgent = is_urgent_notification(message, priority=priority, is_urgent=is_urgent) or bool(sensor_topic)
        if urgent:
            card = format_urgent_alert_card(
                message,
                title=title,
                source=source,
                sensor_topic=sensor_topic,
                language=language,
                mode=self.mode,
            )
            self._record_card(card)
            return card

        if self.mode in {HudMode.MINIMAL_ALERT, HudMode.WORKBENCH_GUIDE}:
            return None

        combined = f"{title}: {message}" if title and title.lower() != "notification" else message
        card = format_reply_card(combined, language=language, mode=self.mode, source=source)
        self._record_card(card)
        return card

    def process_sensor_alert(
        self,
        spoken_message: str,
        event: dict[str, Any] | None = None,
    ) -> HudCard:
        """Always surface MQTT sensor threshold alerts across every HUD mode."""
        evt = event or {}
        topic = str(evt.get("topic") or evt.get("sensor_topic") or "sensor")
        card = format_urgent_alert_card(
            spoken_message,
            title="SENSOR ALERT",
            source="sensor_alert",
            sensor_topic=topic,
            mode=self.mode,
        )
        self._record_card(card)
        return card

    def handle_voice_command(self, text: str) -> dict[str, Any] | None:
        """Interpret and execute a hands-free HUD voice command, returning None if unrelated."""
        parsed = parse_hud_voice_command(text)
        if parsed is None:
            return None

        action = parsed["action"]
        if action == "set_mode":
            card = self.set_mode(parsed["mode"])
        elif action == "next_step":
            card = self.next_step()
        elif action == "prev_step":
            card = self.prev_step()
        elif action == "repeat_step":
            card = self._build_current_guide_card()
            self._record_card(card)
        else:
            return None

        return {
            "handled": True,
            "action": action,
            "mode": self.mode.value,
            "card": card,
        }

    def _record_card(self, card: HudCard) -> None:
        self.last_card = card
        self.history.appendleft(card)

    def snapshot(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "mode_label": MODE_LABELS[self.mode],
            "card": self.last_card.to_dict(),
            "guide": {
                "title": self.guide_title,
                "steps": list(self.guide_steps),
                "step_index": self.guide_index,
                "step_total": len(self.guide_steps),
                "completed": self.guide_completed,
            },
            "connected_clients": len(self._clients),
        }

    # ---------------- Async WebSocket transport ----------------

    async def connect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.add(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        message = {"type": event_type, "payload": payload, "timestamp": utc_now_iso()}
        async with self._lock:
            clients = list(self._clients)
        stale: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_json(message)
            except Exception:  # noqa: BLE001
                stale.append(ws)
        if stale:
            async with self._lock:
                for ws in stale:
                    self._clients.discard(ws)

    async def broadcast_card(self, card: HudCard) -> dict[str, Any]:
        payload = card.to_dict()
        await self.broadcast("hud_card", payload)
        return payload

    async def push_mode(self, mode: HudMode | str) -> dict[str, Any]:
        card = self.set_mode(mode)
        await self.broadcast_card(card)
        return card.to_dict()

    async def push_guide(
        self,
        title: str,
        steps: list[str],
        *,
        start_index: int = 0,
        activate: bool = True,
    ) -> dict[str, Any]:
        card = self.load_guide(title, steps, start_index=start_index, activate=activate)
        if activate:
            await self.broadcast_card(card)
        return card.to_dict()

    async def push_reply(
        self,
        text: str,
        *,
        language: str | None = None,
        source: str = "reply",
    ) -> dict[str, Any] | None:
        card = self.process_reply(text, language=language, source=source)
        if card is None:
            return None
        return await self.broadcast_card(card)

    async def push_subtitle(
        self,
        text: str,
        *,
        source_language: str | None = None,
        target_language: str = "en",
        translated_text: str | None = None,
    ) -> dict[str, Any] | None:
        card = self.process_subtitle(
            text,
            source_language=source_language,
            target_language=target_language,
            translated_text=translated_text,
        )
        if card is None:
            return None
        return await self.broadcast_card(card)

    async def push_notification(
        self,
        message: str,
        *,
        title: str = "Notification",
        priority: str = "normal",
        is_urgent: bool = False,
        source: str = "notification_m33",
        sensor_topic: str | None = None,
        language: str | None = None,
    ) -> dict[str, Any] | None:
        card = self.process_notification(
            message,
            title=title,
            priority=priority,
            is_urgent=is_urgent,
            source=source,
            sensor_topic=sensor_topic,
            language=language,
        )
        if card is None:
            return None
        return await self.broadcast_card(card)

    async def push_sensor_alert(
        self,
        spoken_message: str,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        card = self.process_sensor_alert(spoken_message, event=event)
        return await self.broadcast_card(card)

    async def push_voice_command(self, text: str) -> dict[str, Any] | None:
        res = self.handle_voice_command(text)
        if res is None:
            return None
        card: HudCard = res["card"]
        payload = await self.broadcast_card(card)
        return {
            "handled": True,
            "action": res["action"],
            "mode": res["mode"],
            "card": payload,
        }
