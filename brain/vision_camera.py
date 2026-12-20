"""Milestone 18: Real-world camera vision ("Show Jarvis") with strict privacy cleanup."""

from __future__ import annotations

import logging
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

from brain.config import Settings
from brain.language import detect_language
from brain.vision import analyze_image
from pc_agent.tools.file_share import resolve_safe_shared_path

logger = logging.getLogger(__name__)

CameraMode = Literal["hardware_inspection", "whiteboard_to_tasks", "diagram_explainer"]

_WHITEBOARD_RE = re.compile(
    r"\b(whiteboard|task|tasks|todo|to-do|bullet|board|notes|checklist|action items)\b",
    re.IGNORECASE,
)
_HARDWARE_RE = re.compile(
    r"\b(wire|wiring|pin|pinout|esp32|arduino|board|circuit|pcb|resistor|sensor|mic|amp|led|chip|solder|component|object)\b",
    re.IGNORECASE,
)


def classify_camera_mode(question: str) -> CameraMode:
    """Automatically choose one of the 3 specialized real-world vision modes."""
    q = (question or "").strip()
    if _WHITEBOARD_RE.search(q):
        return "whiteboard_to_tasks"
    if _HARDWARE_RE.search(q):
        return "hardware_inspection"
    return "diagram_explainer"


def build_camera_prompt(mode: CameraMode, question: str, language: str) -> str:
    """Build specialized vision instructions tailored to the detected camera mode."""
    q = (question or "").strip() or "Describe what you see concisely."
    if mode == "hardware_inspection":
        return (
            f"Inspect this hardware or object photo and reply in {language} (no markdown, 2-4 short sentences). "
            "Describe visible components, labels, or obvious physical wiring issues. "
            "If the photo is too blurry or dark to be sure, say so clearly instead of guessing.\n"
            f"User question: {q}"
        )
    if mode == "whiteboard_to_tasks":
        return (
            f"Extract the handwritten bullet points and action items from this whiteboard photo as short lines "
            f"in {language} (no markdown bullets like * or #). Do not guess unreadable words.\n"
            f"User question: {q}"
        )
    return (
        f"Explain this diagram, book page, or scene in simple everyday {language} "
        "(plain spoken text, 2-4 short sentences, no markdown).\n"
        f"User question: {q}"
    )


class CameraVisionProcessor:
    """Processes Snap & Ask and 1-fps Live Vision frames with immediate temp-image deletion."""

    def __init__(
        self,
        settings: Settings,
        *,
        shared_dir: str | Path | None = None,
        is_device_paused_fn: Any | None = None,
        http_client: Any | None = None,
        genai_client: Any | None = None,
    ) -> None:
        self.settings = settings
        self.shared_dir = shared_dir or settings.jarvis_shared_dir
        self._is_device_paused_fn = is_device_paused_fn or (lambda _dev: False)
        self._http_client = http_client
        self._genai_client = genai_client
        self.last_temp_path: Path | None = None

    async def process_frame(
        self,
        image_bytes: bytes,
        question: str,
        *,
        device_name: str = "my_phone",
        owner_name: str = "User",
        save_to_project_files: bool = False,
        mime_type: str = "image/jpeg",
    ) -> dict[str, Any]:
        """Analyze one camera frame and delete temp image immediately unless explicitly saved."""
        if self._is_device_paused_fn(device_name):
            return {
                "ok": False,
                "blocked": True,
                "error": f"{owner_name}'s device is currently paused.",
                "saved_path": None,
                "temp_deleted": True,
            }

        if not image_bytes:
            return {
                "ok": False,
                "blocked": False,
                "error": "Camera image payload is empty.",
                "saved_path": None,
                "temp_deleted": True,
            }

        mode = classify_camera_mode(question)
        lang = detect_language(question).value
        prompt = build_camera_prompt(mode, question, lang)
        # Explicit opt-in only: phrase "save this photo to projectfiles"
        should_save = save_to_project_files or ("save this photo" in (question or "").lower())

        saved_rel: str | None = None
        temp_path: Path | None = None
        temp_deleted = True

        try:
            with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
                tmp.write(image_bytes)
                temp_path = Path(tmp.name)
            self.last_temp_path = temp_path

            analysis = await analyze_image(
                image_bytes,
                prompt,
                settings=self.settings,
                http_client=self._http_client,
                genai_client=self._genai_client,
                mime_type=mime_type,
            )

            if should_save:
                rel = f"photos/show_jarvis_{int(time.time())}.jpg"
                dest = resolve_safe_shared_path(rel, shared_dir=self.shared_dir)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(image_bytes)
                saved_rel = rel
        finally:
            # Privacy guarantee: ALWAYS delete temporary camera file immediately after answering
            if temp_path is not None and temp_path.exists():
                try:
                    temp_path.unlink()
                    temp_deleted = not temp_path.exists()
                except OSError as exc:
                    logger.warning("Failed to delete temp camera image: %s", exc)
                    temp_deleted = False

        answer = analysis["answer"]
        confirmation_required = mode == "whiteboard_to_tasks"
        pending_tasks = (
            [line.strip() for line in answer.splitlines() if line.strip()]
            if confirmation_required
            else []
        )

        return {
            "ok": True,
            "mode": mode,
            "provider": analysis["provider"],
            "model": analysis["model"],
            "language": lang,
            "answer": answer,
            "confirmation_required": confirmation_required,
            "pending_tasks": pending_tasks,
            "saved_path": saved_rel,
            "temp_deleted": temp_deleted,
            "error": None,
        }
