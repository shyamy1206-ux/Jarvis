"""Milestone 25: Silent 'Everywhere' Alt+J Smart Clipboard Popup with secret detection."""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Callable

import httpx

logger = logging.getLogger(__name__)

DEFAULT_QUICK_BAR_HOTKEY = os.environ.get("JARVIS_QUICK_BAR_HOTKEY", "alt+j")

_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI/API secret key (sk_ / sk-)", re.compile(r"\bsk[-_][A-Za-z0-9_-]{12,}\b")),
    ("Google/Gemini API key (AIza...)", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("GitHub token (ghp_...)", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("AWS access key (AKIA...)", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Bearer token", re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{20,}\b", re.IGNORECASE)),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Password assignment", re.compile(r"(?:password|passwd|pwd)\s*[:=]\s*\S{4,}", re.IGNORECASE)),
]


def detect_clipboard_secret(text: str) -> str | None:
    """Return warning reason if clipboard text looks like a secret/key/password; None if safe."""
    sample = text or ""
    for label, pattern in _SECRET_PATTERNS:
        if pattern.search(sample):
            return f"Blocked for privacy: clipboard appears to contain a {label}."
    return None


def build_quick_action_prompt(action: str, text: str, custom_question: str = "", target_language: str = "mr") -> str:
    """Construct concise prompt for the 4 one-click Smart Clipboard actions."""
    act = (action or "explain").strip().lower()
    if act == "translate":
        lang_map = {"mr": "Marathi", "hi": "Hindi", "en": "English"}
        target = lang_map.get(target_language.lower(), "Marathi")
        return f"Translate this cleanly into {target} while keeping technical terms accurate:\n\n{text}"
    if act == "fix":
        return f"Fix or polish this text/code and explain any bug briefly:\n\n{text}"
    if act == "custom" and custom_question.strip():
        return f"{custom_question.strip()}\n\nContext:\n{text}"
    return f"Explain this simply in plain, easy words:\n\n{text}"


def send_quick_action(
    *,
    action: str,
    text: str,
    http_base_url: str = "http://127.0.0.1:8000",
    custom_question: str = "",
    target_language: str = "mr",
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Send snippet to Brain quick-bar API (refuses secrets locally before leaving PC)."""
    secret_warning = detect_clipboard_secret(text)
    if secret_warning:
        return {"ok": False, "blocked": True, "warning": secret_warning, "reply": ""}

    cleaned = (text or "").strip()
    if not cleaned:
        return {"ok": False, "blocked": False, "warning": "Clipboard is empty.", "reply": ""}

    owns = http_client is None
    client = http_client or httpx.Client(timeout=30.0)
    try:
        resp = client.post(
            f"{http_base_url.rstrip('/')}/api/quick-bar",
            json={
                "action": action,
                "text": cleaned,
                "custom_question": custom_question,
                "target_language": target_language,
            },
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "blocked": False, "warning": str(exc), "reply": ""}
    finally:
        if owns:
            client.close()


def read_clipboard_on_demand() -> str:
    """Read clipboard ONLY when the user explicitly presses Alt+J (never polled in background)."""
    try:
        import pyperclip

        return str(pyperclip.paste() or "")
    except Exception as exc:  # noqa: BLE001
        logger.warning("pyperclip clipboard read failed: %s", exc)
        return ""


def open_quick_bar_popup(
    *,
    http_base_url: str = "http://127.0.0.1:8000",
    on_read_clipboard: Callable[[], str] | None = None,
) -> None:
    """Open minimal blue-and-white popup near cursor when Alt+J is pressed (Esc closes)."""
    import tkinter as tk

    clip_text = (on_read_clipboard or read_clipboard_on_demand)()
    warning = detect_clipboard_secret(clip_text)

    root = tk.Tk()
    root.title("JARVIS Quick Bar")
    root.attributes("-topmost", True)
    root.configure(bg="#f4f7fb")
    px, py = root.winfo_pointerxy()
    root.geometry(f"420x320+{px + 12}+{py + 12}")
    root.bind("<Escape>", lambda _e: root.destroy())

    header = tk.Label(root, text="JARVIS Quick Bar (Esc to close)", bg="#2563eb", fg="#ffffff", font=("Segoe UI", 10, "bold"), pady=6)
    header.pack(fill="x")

    out_box = tk.Text(root, height=8, wrap="word", bg="#ffffff", fg="#0f172a", font=("Segoe UI", 9))
    out_box.pack(fill="both", expand=True, padx=10, pady=8)

    if warning:
        out_box.insert("1.0", f"⚠️ {warning}")
    else:
        preview = clip_text[:180].replace("\n", " ")
        out_box.insert("1.0", f"Snippet ready ({len(clip_text)} chars):\n{preview}")

    q_entry = tk.Entry(root, font=("Segoe UI", 9))
    q_entry.pack(fill="x", padx=10, pady=(0, 6))
    q_entry.insert(0, "Optional custom question...")

    def _run(action: str, lang: str = "mr") -> None:
        custom_q = q_entry.get().strip()
        if custom_q == "Optional custom question...":
            custom_q = ""
        res = send_quick_action(
            action=action,
            text=clip_text,
            http_base_url=http_base_url,
            custom_question=custom_q,
            target_language=lang,
        )
        out_box.delete("1.0", "end")
        if not res.get("ok"):
            out_box.insert("1.0", f"⚠️ {res.get('warning') or res.get('error') or 'Action failed.'}")
        else:
            out_box.insert("1.0", str(res.get("reply") or "Done."))

    btn_row = tk.Frame(root, bg="#f4f7fb")
    btn_row.pack(fill="x", padx=10, pady=(0, 8))
    for label, act in [
        ("Explain Simply", "explain"),
        ("Translate (MR)", "translate"),
        ("Fix / Rewrite", "fix"),
        ("Save to Team", "save_team"),
    ]:
        tk.Button(btn_row, text=label, bg="#2563eb", fg="#fff", relief="flat", command=lambda a=act: _run(a)).pack(side="left", padx=2, expand=True, fill="x")

    def _copy_reply() -> None:
        try:
            import pyperclip

            pyperclip.copy(out_box.get("1.0", "end").strip())
        except Exception:  # noqa: BLE001
            pass

    tk.Button(root, text="Copy Reply", bg="#dbeafe", fg="#1d4ed8", relief="flat", command=_copy_reply).pack(fill="x", padx=10, pady=(0, 8))
    root.mainloop()


def register_quick_bar_hotkey(
    hotkey: str = DEFAULT_QUICK_BAR_HOTKEY,
    *,
    http_base_url: str = "http://127.0.0.1:8000",
) -> bool:
    """Register global Alt+J hotkey via 'keyboard' (optional dependency)."""
    import threading

    try:
        import keyboard
    except ImportError:
        logger.info("Install 'keyboard' and 'pyperclip' to enable the global %s Quick Bar.", hotkey)
        return False

    def _launch_popup() -> None:
        threading.Thread(
            target=open_quick_bar_popup,
            kwargs={"http_base_url": http_base_url},
            name="jarvis-quick-bar-popup",
            daemon=True,
        ).start()

    try:
        keyboard.add_hotkey(hotkey, _launch_popup)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not register global hotkey '%s': %s", hotkey, exc)
        return False
    return True


def unregister_quick_bar_hotkey(hotkey: str = DEFAULT_QUICK_BAR_HOTKEY) -> bool:
    """Unregister the global Alt+J hotkey cleanly on app shutdown."""
    try:
        import keyboard
    except ImportError:
        return False
    try:
        keyboard.remove_hotkey(hotkey)
        return True
    except Exception:  # noqa: BLE001
        return False
