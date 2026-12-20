"""User-level Windows Startup (HKCU Run registry key) toggle for JARVIS.

No Administrator privileges are required because entries are managed strictly
under ``HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Run``.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Protocol

logger = logging.getLogger(__name__)

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "JarvisAssistant"


class _RegistryKeyLike(Protocol):
    def __enter__(self) -> "_RegistryKeyLike": ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Any: ...


class RegistryBackend(Protocol):
    """Minimal protocol matching Python's stdlib ``winreg`` functions used here."""

    HKEY_CURRENT_USER: int
    KEY_READ: int
    KEY_SET_VALUE: int
    REG_SZ: int

    def OpenKey(self, key: int, sub_key: str, reserved: int = 0, access: int = 0) -> Any: ...
    def CreateKeyEx(self, key: int, sub_key: str, reserved: int = 0, access: int = 0) -> Any: ...
    def QueryValueEx(self, key: Any, value_name: str) -> tuple[Any, int]: ...
    def SetValueEx(self, key: Any, value_name: str, reserved: int, reg_type: int, value: str) -> None: ...
    def DeleteValue(self, key: Any, value_name: str) -> None: ...


def _load_winreg() -> RegistryBackend | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg  # type: ignore[import-not-found]

        return winreg
    except ImportError:
        return None


def is_autostart_supported(*, registry_backend: RegistryBackend | None = None) -> bool:
    """Return True when HKCU Run registry operations are available."""
    backend = registry_backend if registry_backend is not None else _load_winreg()
    return backend is not None


def build_launch_command(
    *,
    executable: str | Path | None = None,
    script_path: str | Path | None = None,
    frozen: bool | None = None,
    prefer_pythonw: bool = True,
) -> str:
    """Build the command string written to the HKCU Run registry value.

    - When running as a packaged/frozen executable (PyInstaller), returns the
      quoted executable path.
    - In dev mode, prefers ``pythonw.exe`` beside ``sys.executable`` so JARVIS
      launches cleanly at login with zero PowerShell/console windows.
    """
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    exe_path = Path(executable if executable is not None else sys.executable)

    if is_frozen:
        return f'"{exe_path}"'

    if prefer_pythonw and exe_path.name.lower() == "python.exe":
        pythonw = exe_path.with_name("pythonw.exe")
        if pythonw.is_file():
            exe_path = pythonw

    entry = (
        Path(script_path)
        if script_path is not None
        else Path(__file__).resolve().parent.parent / "desktop_app.py"
    )
    return f'"{exe_path}" "{entry}"'


def get_autostart_command(
    *,
    value_name: str = AUTOSTART_VALUE_NAME,
    key_path: str = RUN_KEY_PATH,
    registry_backend: RegistryBackend | None = None,
) -> str | None:
    """Return the registered HKCU Run command string, or None if not enabled."""
    backend = registry_backend if registry_backend is not None else _load_winreg()
    if backend is None:
        return None
    try:
        with backend.OpenKey(backend.HKEY_CURRENT_USER, key_path, 0, backend.KEY_READ) as reg_key:
            val, _reg_type = backend.QueryValueEx(reg_key, value_name)
            cleaned = str(val or "").strip()
            return cleaned or None
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.debug("Could not read HKCU Run entry '%s': %s", value_name, exc)
        return None


def is_autostart_enabled(
    *,
    value_name: str = AUTOSTART_VALUE_NAME,
    key_path: str = RUN_KEY_PATH,
    registry_backend: RegistryBackend | None = None,
) -> bool:
    """Return True if JARVIS currently has an HKCU Run auto-start entry."""
    return bool(
        get_autostart_command(
            value_name=value_name,
            key_path=key_path,
            registry_backend=registry_backend,
        )
    )


def enable_autostart(
    command: str | None = None,
    *,
    value_name: str = AUTOSTART_VALUE_NAME,
    key_path: str = RUN_KEY_PATH,
    registry_backend: RegistryBackend | None = None,
) -> dict[str, Any]:
    """Create or update the user-level HKCU Run entry (no Admin rights required)."""
    backend = registry_backend if registry_backend is not None else _load_winreg()
    if backend is None:
        return {
            "ok": False,
            "supported": False,
            "enabled": False,
            "value_name": value_name,
            "command": None,
            "error": "Windows auto-start is only supported on Windows.",
        }

    launch_cmd = (command or "").strip() or build_launch_command()
    try:
        with backend.CreateKeyEx(backend.HKEY_CURRENT_USER, key_path, 0, backend.KEY_SET_VALUE) as reg_key:
            backend.SetValueEx(reg_key, value_name, 0, backend.REG_SZ, launch_cmd)
        logger.info("Enabled Windows auto-start HKCU\\...\\Run\\%s = %s", value_name, launch_cmd)
        return {
            "ok": True,
            "supported": True,
            "enabled": True,
            "value_name": value_name,
            "key_path": f"HKCU\\{key_path}",
            "command": launch_cmd,
            "error": None,
        }
    except OSError as exc:
        logger.warning("Failed to enable Windows auto-start: %s", exc)
        return {
            "ok": False,
            "supported": True,
            "enabled": False,
            "value_name": value_name,
            "key_path": f"HKCU\\{key_path}",
            "command": launch_cmd,
            "error": str(exc),
        }


def disable_autostart(
    *,
    value_name: str = AUTOSTART_VALUE_NAME,
    key_path: str = RUN_KEY_PATH,
    registry_backend: RegistryBackend | None = None,
) -> dict[str, Any]:
    """Remove the user-level HKCU Run entry safely (idempotent if already absent)."""
    backend = registry_backend if registry_backend is not None else _load_winreg()
    if backend is None:
        return {
            "ok": False,
            "supported": False,
            "enabled": False,
            "value_name": value_name,
            "command": None,
            "error": "Windows auto-start is only supported on Windows.",
        }

    try:
        with backend.OpenKey(backend.HKEY_CURRENT_USER, key_path, 0, backend.KEY_SET_VALUE) as reg_key:
            try:
                backend.DeleteValue(reg_key, value_name)
            except FileNotFoundError:
                pass
        logger.info("Disabled Windows auto-start HKCU\\...\\Run\\%s", value_name)
        return {
            "ok": True,
            "supported": True,
            "enabled": False,
            "value_name": value_name,
            "key_path": f"HKCU\\{key_path}",
            "command": None,
            "error": None,
        }
    except FileNotFoundError:
        return {
            "ok": True,
            "supported": True,
            "enabled": False,
            "value_name": value_name,
            "key_path": f"HKCU\\{key_path}",
            "command": None,
            "error": None,
        }
    except OSError as exc:
        logger.warning("Failed to disable Windows auto-start: %s", exc)
        return {
            "ok": False,
            "supported": True,
            "enabled": is_autostart_enabled(
                value_name=value_name,
                key_path=key_path,
                registry_backend=backend,
            ),
            "value_name": value_name,
            "key_path": f"HKCU\\{key_path}",
            "command": None,
            "error": str(exc),
        }


def set_autostart_enabled(
    enabled: bool,
    *,
    command: str | None = None,
    value_name: str = AUTOSTART_VALUE_NAME,
    key_path: str = RUN_KEY_PATH,
    registry_backend: RegistryBackend | None = None,
) -> dict[str, Any]:
    """Enable or disable the user-level Windows Startup entry."""
    if enabled:
        return enable_autostart(
            command=command,
            value_name=value_name,
            key_path=key_path,
            registry_backend=registry_backend,
        )
    return disable_autostart(
        value_name=value_name,
        key_path=key_path,
        registry_backend=registry_backend,
    )
