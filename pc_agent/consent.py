"""On-device Allow/Deny consent popup (30s auto-deny) and Pause/Resume toggle for PC agent."""

from __future__ import annotations

import threading


class PauseController:
    """Thread-safe local Pause/Resume toggle for incoming team requests."""

    def __init__(self, initial_paused: bool = False) -> None:
        self._lock = threading.Lock()
        self._paused = bool(initial_paused)

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def pause(self) -> bool:
        with self._lock:
            self._paused = True
            return self._paused

    def resume(self) -> bool:
        with self._lock:
            self._paused = False
            return self._paused

    def toggle(self) -> bool:
        with self._lock:
            self._paused = not self._paused
            return self._paused


def format_consent_message(requester_name: str, action_description: str) -> str:
    """Human-readable prompt displaying WHO requested the action and WHAT it will do."""
    return (
        f"{requester_name} is requesting permission via JARVIS:\n\n"
        f"{action_description}\n\n"
        f"Allow this action? (Auto-denies after 30 seconds)"
    )


def show_consent_popup(
    requester_name: str,
    action_description: str,
    *,
    timeout_seconds: int = 30,
) -> bool:
    """Display a Windows tkinter Allow/Deny dialog that auto-denies on timeout.

    Returns True ONLY if the user explicitly clicks Allow before timeout_seconds.
    """
    message = format_consent_message(requester_name, action_description)
    result = {"approved": False}

    try:
        import tkinter as tk
    except ImportError:
        # Fail closed when GUI toolkit is unavailable
        return False

    try:
        root = tk.Tk()
        root.title("JARVIS Roommate Request")
        root.attributes("-topmost", True)
        root.geometry("420x200")
        root.resizable(False, False)

        label = tk.Label(root, text=message, wraplength=380, justify="left", padx=16, pady=14)
        label.pack(fill="both", expand=True)

        btn_frame = tk.Frame(root, pady=10)
        btn_frame.pack()

        def _allow() -> None:
            result["approved"] = True
            root.destroy()

        def _deny() -> None:
            result["approved"] = False
            root.destroy()

        tk.Button(btn_frame, text="Allow", width=12, command=_allow).pack(side="left", padx=10)
        tk.Button(btn_frame, text="Deny", width=12, command=_deny).pack(side="left", padx=10)

        root.protocol("WM_DELETE_WINDOW", _deny)
        root.after(max(1, int(timeout_seconds)) * 1000, _deny)
        root.mainloop()
    except Exception:  # noqa: BLE001
        return False

    return result["approved"]


def show_join_approval_popup(
    owner_name: str,
    device_name: str,
    *,
    timeout_seconds: int = 30,
) -> bool:
    """Host one-click Allow/Deny popup when a roommate taps 'Join Project'."""
    return show_consent_popup(
        requester_name=owner_name,
        action_description=f"{owner_name}'s {device_name} wants to join.",
        timeout_seconds=timeout_seconds,
    )
