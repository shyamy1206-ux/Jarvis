"""PyAutoGUI fallback helpers: SAFE screenshot capture and CONFIRM_REQUIRED clicks/typing."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any


def capture_screenshot(filename: str | None = None, *, output_dir: Path | None = None) -> dict[str, Any]:
    """SAFE: Capture the active screen using PyAutoGUI and return the saved path."""
    try:
        import pyautogui
    except ImportError as exc:
        raise RuntimeError("PyAutoGUI is not installed. Run: pip install PyAutoGUI") from exc

    raw_name = (filename or "").strip() or f"jarvis_{int(time.time())}.png"
    safe_name = os.path.basename(raw_name)
    if not safe_name.lower().endswith(".png"):
        safe_name = f"{safe_name}.png"
    target_dir = output_dir or (Path("data") / "screenshots")
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / safe_name
    img = pyautogui.screenshot()
    img.save(str(out_path))
    return {"path": str(out_path.resolve())}


def type_text(text: str, *, press_enter: bool = False) -> dict[str, Any]:
    """CONFIRM_REQUIRED: Type text into the focused Windows control via PyAutoGUI."""
    try:
        import pyautogui
    except ImportError as exc:
        raise RuntimeError("PyAutoGUI is not installed. Run: pip install PyAutoGUI") from exc

    content = str(text or "")
    pyautogui.write(content, interval=0.01)
    if press_enter:
        pyautogui.press("enter")
    return {"typed_chars": len(content), "pressed_enter": press_enter}


def click_at(x: int, y: int, *, button: str = "left") -> dict[str, Any]:
    """CONFIRM_REQUIRED: Click screen coordinates using PyAutoGUI."""
    try:
        import pyautogui
    except ImportError as exc:
        raise RuntimeError("PyAutoGUI is not installed. Run: pip install PyAutoGUI") from exc

    pyautogui.click(x=int(x), y=int(y), button=button)
    return {"clicked": [int(x), int(y)], "button": button}
