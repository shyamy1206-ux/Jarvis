"""SAFE Read-Only Screen Eyes tool ("Look at my screen").

Only executes on explicit user request — never captures continuously in the background.
Resizes the single screenshot to save tokens, displays a brief visible indicator
("Jarvis took a snapshot"), sends it to the configured vision model
(`gemini-3.5-flash-lite` or `gemini-4-hydrogen`), and immediately clears the image buffer.
"""

from __future__ import annotations

import base64
import logging
from typing import Any, Callable

from PIL import Image

from brain.config import Settings, get_settings
from brain.language import detect_language, sanitize_spoken_reply
from pc_agent.screen_eyes import (
    DEFAULT_MAX_HEIGHT,
    DEFAULT_MAX_WIDTH,
    SNAPSHOT_INDICATOR_TEXT,
    ScreenSnapshot,
    capture_screen_snapshot,
)
from shared.safety import SafetyLevel, ToolSpec

logger = logging.getLogger(__name__)

SUPPORTED_VISION_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
)
DEFAULT_VISION_MODEL = "gemini-3.5-flash-lite"


class ScreenEyesError(RuntimeError):
    """Raised when Read-Only Screen Eyes cannot capture or analyze the active screen."""


def build_look_at_screen_tool_spec() -> ToolSpec:
    """Return canonical SAFE ToolSpec for Read-Only Screen Eyes."""
    return ToolSpec(
        name="look_at_screen",
        description=(
            "Look at my screen (read-only snapshot). Captures the active screen ONCE on explicit "
            "user request, shows 'Jarvis took a snapshot', analyzes errors, UI, or documents, "
            "and immediately deletes the temporary image buffer."
        ),
        target="brain",
        safety_level=SafetyLevel.SAFE,
        parameters_schema={
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "What the user wants to know about what is on their screen.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional vision model override (gemini-3.5-flash-lite or gemini-4-hydrogen).",
                },
            },
            "required": ["question"],
        },
    )


def resolve_vision_model(requested: str | None = None, settings: Settings | None = None) -> str:
    """Resolve the configured Gemini vision model for Screen Eyes."""
    cfg = settings or get_settings()
    candidate = (
        (requested or "").strip()
        or str(getattr(cfg, "vision_model", "") or "").strip()
        or str(getattr(cfg, "gemini_model", "") or "").strip()
        or DEFAULT_VISION_MODEL
    )
    return candidate


def _call_gemini_vision(
    *,
    image_bytes: bytes,
    mime_type: str,
    prompt: str,
    model: str,
    cfg: Settings,
    genai_client: Any | None = None,
) -> str:
    client = genai_client
    if client is None:
        if not cfg.gemini_api_key:
            raise ScreenEyesError("GEMINI_API_KEY is not configured for Read-Only Screen Eyes.")
        from google import genai

        client = genai.Client(api_key=cfg.gemini_api_key)

    try:
        from google.genai import types

        image_part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
        contents: list[Any] = [prompt, image_part]
    except Exception:  # noqa: BLE001
        contents = [
            prompt,
            {
                "inline_data": {
                    "mime_type": mime_type,
                    "data": base64.b64encode(image_bytes).decode("ascii"),
                }
            },
        ]

    try:
        resp = client.models.generate_content(model=model, contents=contents)
    except Exception as exc:  # noqa: BLE001
        raise ScreenEyesError(f"Vision model '{model}' request failed: {exc}") from exc

    raw_text = str(getattr(resp, "text", "") or "").strip()
    if not raw_text:
        raise ScreenEyesError(f"Vision model '{model}' returned an empty response.")
    return raw_text


def look_at_screen(
    question: str = "What is currently on my screen?",
    *,
    model: str | None = None,
    settings: Settings | None = None,
    genai_client: Any | None = None,
    capture_fn: Callable[[], Image.Image] | None = None,
    indicator_callback: Callable[[str], None] | None = None,
    max_width: int = DEFAULT_MAX_WIDTH,
    max_height: int = DEFAULT_MAX_HEIGHT,
    image_format: str = "JPEG",
) -> dict[str, Any]:
    """Capture a single read-only screen snapshot on explicit request and answer a question.

    Temporary image buffers are ALWAYS wiped and cleared immediately before returning.
    """
    cfg = settings or get_settings()
    cleaned_q = (question or "").strip() or "Describe any errors, UI state, or document shown on screen."
    chosen_model = resolve_vision_model(model, cfg)
    lang = detect_language(cleaned_q)

    prompt = (
        f"You are Jarvis Read-Only Screen Eyes. Answer the user's question about their screen in {lang.value}. "
        "Focus strictly on errors, UI elements, or documents visible in the snapshot. "
        "Be concise, plain text only, and never claim to click or modify anything.\n"
        f"Question: {cleaned_q}"
    )

    snapshot: ScreenSnapshot | None = None
    try:
        snapshot = capture_screen_snapshot(
            max_width=max_width,
            max_height=max_height,
            image_format=image_format,
            indicator_message=SNAPSHOT_INDICATOR_TEXT,
            show_indicator=True,
            indicator_callback=indicator_callback,
            capture_fn=capture_fn,
        )
        raw_answer = _call_gemini_vision(
            image_bytes=snapshot.read_bytes(),
            mime_type=snapshot.mime_type,
            prompt=prompt,
            model=chosen_model,
            cfg=cfg,
            genai_client=genai_client,
        )
        return {
            "ok": True,
            "tool": "look_at_screen",
            "safety_level": SafetyLevel.SAFE.value,
            "provider": "gemini",
            "model": chosen_model,
            "language": lang.value,
            "answer": sanitize_spoken_reply(raw_answer),
            "indicator_message": snapshot.indicator_message,
            "indicator_shown": snapshot.indicator_shown,
            "image_size": [snapshot.width, snapshot.height],
            "original_size": [snapshot.original_width, snapshot.original_height],
            "mime_type": snapshot.mime_type,
            "buffer_cleared": True,
        }
    finally:
        if snapshot is not None:
            snapshot.cleanup()
