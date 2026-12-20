"""Windows desktop lock-screen awareness using standard ctypes Win32 APIs."""

from __future__ import annotations

import sys

LOCKED_USER_MESSAGE = "Your laptop is locked—please unlock it first."

# Cloud/background SAFE tools allowed even when the Windows desktop is locked.
LOCK_ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "get_current_time",
        "web_search_summary",
        "remember_fact",
        "recall_facts",
        "memory_save_fact",
        "memory_recall_facts",
        "get_battery_and_cpu",
        "pc_get_system_status",
        "list_connected_devices",
        "get_tv_status",
        "list_shared_files",
    }
)


def is_windows_locked() -> bool:
    """Return True if the Windows desktop session is currently locked.

    Uses Win32 user32.dll via ctypes:
    - Attempts OpenInputDesktop with DESKTOP_READOBJECTS | DESKTOP_SWITCHDESKTOP.
    - When locked, either OpenInputDesktop returns NULL (access denied to Winlogon)
      or SwitchDesktop returns False / desktop name is 'Winlogon'.
    Returns False on non-Windows platforms.
    """
    if sys.platform != "win32":
        return False

    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    desktop_readobjects = 0x0001
    desktop_switchdesktop = 0x0100
    uoi_name = 2

    h_desk = user32.OpenInputDesktop(0, False, desktop_readobjects | desktop_switchdesktop)
    if not h_desk:
        return True

    try:
        buf = ctypes.create_unicode_buffer(256)
        needed = ctypes.c_ulong(0)
        ok = user32.GetUserObjectInformationW(
            h_desk,
            uoi_name,
            buf,
            ctypes.sizeof(buf),
            ctypes.byref(needed),
        )
        if ok and buf.value.strip().lower() == "winlogon":
            return True
        if not user32.SwitchDesktop(h_desk):
            return True
        return False
    finally:
        user32.CloseDesktop(h_desk)


def is_tool_blocked_while_locked(tool_name: str, *, locked: bool | None = None) -> bool:
    """Return True when the session is locked and tool_name is not in LOCK_ALLOWED_TOOLS."""
    currently_locked = is_windows_locked() if locked is None else bool(locked)
    if not currently_locked:
        return False
    return tool_name not in LOCK_ALLOWED_TOOLS
