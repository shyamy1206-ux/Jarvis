"""Read-Only Screen Eyes: explicit, on-demand single-frame screen capture with immediate cleanup.

Privacy & safety guarantees:
- NEVER runs continuously in the background — only captures when explicitly called by a user request.
- Always shows a brief visible on-screen indicator ("Jarvis took a snapshot").
- Resizes images cleanly to save tokens before sending to the configured vision model.
- Stores encoded image data in a mutable bytearray that is wiped & cleared immediately after use.
"""

from __future__ import annotations

import io
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PIL import Image

logger = logging.getLogger(__name__)

SNAPSHOT_INDICATOR_TEXT = "Jarvis took a snapshot"
DEFAULT_MAX_WIDTH = 1280
DEFAULT_MAX_HEIGHT = 720
DEFAULT_JPEG_QUALITY = 82
DEFAULT_INDICATOR_DURATION_MS = 1400


@dataclass
class ScreenSnapshot:
    """In-memory resized screenshot with explicit immediate buffer wipe/cleanup."""

    buffer: bytearray
    mime_type: str
    width: int
    height: int
    original_width: int
    original_height: int
    indicator_message: str = SNAPSHOT_INDICATOR_TEXT
    indicator_shown: bool = False
    temp_file_path: Path | None = None
    captured_at: float = field(default_factory=time.time)
    cleared: bool = False

    def read_bytes(self) -> bytes:
        """Return immutable bytes copy for API transmission (raises if already cleared)."""
        if self.cleared:
            raise RuntimeError("ScreenSnapshot buffer has already been cleared.")
        return bytes(self.buffer)

    def cleanup(self) -> None:
        """Immediately wipe in-memory image buffer and remove any temporary file."""
        if self.buffer:
            for i in range(len(self.buffer)):
                self.buffer[i] = 0
            self.buffer.clear()
        if self.temp_file_path is not None:
            try:
                if self.temp_file_path.exists():
                    self.temp_file_path.unlink(missing_ok=True)
            except OSError as exc:  # noqa: PERF203
                logger.warning("Failed to delete temp screenshot file %s: %s", self.temp_file_path, exc)
            finally:
                self.temp_file_path = None
        self.cleared = True

    def __enter__(self) -> ScreenSnapshot:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.cleanup()


def _show_tk_indicator(message: str, duration_ms: int) -> None:
    """Display a brief borderless top-right on-screen indicator banner on Windows desktops."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        import tkinter as tk

        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", 0.92)
        except Exception:  # noqa: BLE001
            pass
        root.configure(bg="#111827")
        label = tk.Label(
            root,
            text=f"  {message}  ",
            bg="#111827",
            fg="#38bdf8",
            font=("Segoe UI", 11, "bold"),
            padx=12,
            pady=8,
        )
        label.pack()
        root.update_idletasks()
        screen_w = root.winfo_screenwidth()
        win_w = root.winfo_width()
        root.geometry(f"+{max(16, screen_w - win_w - 24)}+24")
        root.after(max(300, int(duration_ms)), root.destroy)
        root.mainloop()
    except Exception as exc:  # noqa: BLE001
        logger.info("On-screen snapshot indicator fallback (headless): %s (%s)", message, exc)


def show_snapshot_indicator(
    message: str = SNAPSHOT_INDICATOR_TEXT,
    *,
    duration_ms: int = DEFAULT_INDICATOR_DURATION_MS,
    indicator_callback: Callable[[str], None] | None = None,
    blocking: bool = False,
) -> bool:
    """Notify the user visually whenever Jarvis captures a screenshot."""
    if indicator_callback is not None:
        indicator_callback(message)
        return True

    logger.info("SCREEN EYES INDICATOR: %s", message)
    if blocking:
        _show_tk_indicator(message, duration_ms)
    else:
        thread = threading.Thread(
            target=_show_tk_indicator,
            args=(message, duration_ms),
            name="jarvis-snapshot-indicator",
            daemon=True,
        )
        thread.start()
    return True


def resize_image_for_vision(
    image: Image.Image,
    *,
    max_width: int = DEFAULT_MAX_WIDTH,
    max_height: int = DEFAULT_MAX_HEIGHT,
    image_format: str = "JPEG",
    jpeg_quality: int = DEFAULT_JPEG_QUALITY,
) -> tuple[bytearray, str, tuple[int, int], tuple[int, int]]:
    """Resize a PIL image cleanly while preserving aspect ratio to minimize token usage."""
    if max_width <= 0 or max_height <= 0:
        raise ValueError("max_width and max_height must be positive integers.")

    orig_size = (int(image.width), int(image.height))
    working = image.copy()

    resampling = getattr(Image, "Resampling", Image).LANCZOS
    if working.width > max_width or working.height > max_height:
        working.thumbnail((max_width, max_height), resampling)

    fmt = image_format.strip().upper()
    if fmt == "JPG":
        fmt = "JPEG"

    buf = io.BytesIO()
    try:
        if fmt == "JPEG":
            if working.mode not in ("RGB", "L"):
                working = working.convert("RGB")
            working.save(buf, format="JPEG", quality=int(jpeg_quality), optimize=True)
            mime_type = "image/jpeg"
        else:
            working.save(buf, format="PNG", optimize=True)
            mime_type = "image/png"
        raw = bytearray(buf.getvalue())
        new_size = (int(working.width), int(working.height))
    finally:
        buf.close()
        working.close()

    return raw, mime_type, new_size, orig_size


def _default_capture_screen() -> Image.Image:
    """Capture the active screen once using PyAutoGUI or Pillow ImageGrab."""
    try:
        import pyautogui

        return pyautogui.screenshot()
    except Exception:  # noqa: BLE001
        from PIL import ImageGrab

        return ImageGrab.grab()


def capture_screen_snapshot(
    *,
    max_width: int = DEFAULT_MAX_WIDTH,
    max_height: int = DEFAULT_MAX_HEIGHT,
    image_format: str = "JPEG",
    jpeg_quality: int = DEFAULT_JPEG_QUALITY,
    indicator_message: str = SNAPSHOT_INDICATOR_TEXT,
    show_indicator: bool = True,
    indicator_callback: Callable[[str], None] | None = None,
    capture_fn: Callable[[], Image.Image] | None = None,
) -> ScreenSnapshot:
    """Capture a single on-demand screenshot, show the indicator, and resize to save tokens.

    Always use with a ``with`` block (or call ``snapshot.cleanup()`` in ``finally``)
    so the in-memory image buffer is wiped immediately after the vision reply.
    """
    fn = capture_fn or _default_capture_screen
    raw_image = fn()
    indicator_shown = False
    if show_indicator:
        indicator_shown = show_snapshot_indicator(
            indicator_message,
            indicator_callback=indicator_callback,
        )
    try:
        buf, mime_type, (new_w, new_h), (orig_w, orig_h) = resize_image_for_vision(
            raw_image,
            max_width=max_width,
            max_height=max_height,
            image_format=image_format,
            jpeg_quality=jpeg_quality,
        )
    finally:
        try:
            raw_image.close()
        except Exception:  # noqa: BLE001
            pass

    return ScreenSnapshot(
        buffer=buf,
        mime_type=mime_type,
        width=new_w,
        height=new_h,
        original_width=orig_w,
        original_height=orig_h,
        indicator_message=indicator_message,
        indicator_shown=indicator_shown,
    )
