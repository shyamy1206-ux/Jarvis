"""Safe app-data folder and PyInstaller bundle resource path helpers for JARVIS.

Design goals:
- ``get_resource_path(relative_path)`` resolves read-only bundled assets
  (dashboard HTML/CSS/JS, JSON defaults, etc.) via ``sys._MEIPASS`` when
  running inside a PyInstaller executable, falling back to the repository root
  during development.
- ``get_app_data_dir()`` resolves all user-writable files
  (``jarvis_memory.db``, ``settings.json``, ``logs/``, ``backups/``,
  ``skills/``, ``ProjectFiles/``) inside ``%LOCALAPPDATA%\\Jarvis`` when
  running as a packaged app (``sys.frozen`` is True) or when explicitly opted
  in, while keeping backward compatibility with the local repo directory in
  developer mode so existing workflows and ``.env`` setups continue working.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Jarvis"
ENV_APP_DATA_OVERRIDE = "JARVIS_APP_DATA_DIR"


def is_packaged() -> bool:
    """Return True when running from a PyInstaller / frozen executable."""
    return bool(getattr(sys, "frozen", False))


def get_repo_root() -> Path:
    """Return the JARVIS repository root directory during development."""
    return Path(__file__).resolve().parent.parent


def get_resource_path(relative_path: str | Path = "") -> Path:
    """Resolve a read-only bundled asset path safely in dev and PyInstaller builds.

    Uses ``sys._MEIPASS`` when packaged with PyInstaller, otherwise falls back
    to the repository root (parent of ``shared/``).
    """
    base_raw = getattr(sys, "_MEIPASS", None)
    base = Path(base_raw) if base_raw else get_repo_root()
    if not relative_path:
        return base
    rel = Path(relative_path)
    if rel.is_absolute():
        return rel
    return base / rel


def get_app_data_dir(*, force_localappdata: bool = False, create: bool = True) -> Path:
    """Return the writable base directory for user data.

    Priority:
    1. Explicit ``JARVIS_APP_DATA_DIR`` environment override (useful for tests
       or custom installs).
    2. ``%LOCALAPPDATA%\\Jarvis`` on Windows (or ``~/.local/share/Jarvis`` on
       POSIX) when packaged with PyInstaller (``sys.frozen``) or when
       ``force_localappdata=True``.
    3. Repository root directory during normal development for backward
       compatibility with local ``.env``, ``data/``, ``logs/``, ``skills/``,
       and ``backups/``.
    """
    override = os.environ.get(ENV_APP_DATA_OVERRIDE, "").strip()
    if override:
        target = Path(override)
    elif is_packaged() or force_localappdata:
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            target = Path(local_app_data) / APP_NAME
        elif os.name == "nt":
            target = Path.home() / "AppData" / "Local" / APP_NAME
        else:
            target = Path.home() / ".local" / "share" / APP_NAME
    else:
        target = get_repo_root()

    if create:
        target.mkdir(parents=True, exist_ok=True)
    return target


def get_settings_path(*, force_localappdata: bool = False, create_parent: bool = True) -> Path:
    """Return path to ``settings.json`` in the writable app-data directory."""
    base = get_app_data_dir(force_localappdata=force_localappdata, create=create_parent)
    return base / "settings.json"


def get_db_path(*, force_localappdata: bool = False, create_parent: bool = True) -> Path:
    """Return path to ``jarvis_memory.db``.

    In packaged / ``%LOCALAPPDATA%\\Jarvis`` mode, stores directly at
    ``%LOCALAPPDATA%\\Jarvis\\jarvis_memory.db``. In dev mode, preserves
    ``<repo>/data/jarvis_memory.db``.
    """
    base = get_app_data_dir(force_localappdata=force_localappdata, create=create_parent)
    if is_packaged() or force_localappdata or os.environ.get(ENV_APP_DATA_OVERRIDE, "").strip():
        path = base / "jarvis_memory.db"
    else:
        path = base / "data" / "jarvis_memory.db"
    if create_parent:
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def get_logs_dir(*, force_localappdata: bool = False, create: bool = True) -> Path:
    """Return path to the writable ``logs/`` directory."""
    path = get_app_data_dir(force_localappdata=force_localappdata, create=create) / "logs"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_backups_dir(*, force_localappdata: bool = False, create: bool = True) -> Path:
    """Return path to the writable ``backups/`` directory."""
    path = get_app_data_dir(force_localappdata=force_localappdata, create=create) / "backups"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_skills_dir(*, force_localappdata: bool = False, create: bool = True) -> Path:
    """Return path to the writable ``skills/`` directory."""
    path = get_app_data_dir(force_localappdata=force_localappdata, create=create) / "skills"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_project_files_dir(*, force_localappdata: bool = False, create: bool = True) -> Path:
    """Return path to the writable ``ProjectFiles/`` directory."""
    path = get_app_data_dir(force_localappdata=force_localappdata, create=create) / "ProjectFiles"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_shared_dir(*, force_localappdata: bool = False, create: bool = True) -> Path:
    """Return path to the writable shared transfer directory."""
    base = get_app_data_dir(force_localappdata=force_localappdata, create=create)
    if is_packaged() or force_localappdata or os.environ.get(ENV_APP_DATA_OVERRIDE, "").strip():
        path = base / "shared"
    else:
        path = base / "data" / "shared"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_app_data_layout(*, force_localappdata: bool = False) -> dict[str, Path]:
    """Ensure all standard user-writable directories exist and return their paths."""
    base = get_app_data_dir(force_localappdata=force_localappdata, create=True)
    return {
        "app_data_dir": base,
        "db_path": get_db_path(force_localappdata=force_localappdata, create_parent=True),
        "settings_path": get_settings_path(force_localappdata=force_localappdata, create_parent=True),
        "logs_dir": get_logs_dir(force_localappdata=force_localappdata, create=True),
        "backups_dir": get_backups_dir(force_localappdata=force_localappdata, create=True),
        "skills_dir": get_skills_dir(force_localappdata=force_localappdata, create=True),
        "project_files_dir": get_project_files_dir(force_localappdata=force_localappdata, create=True),
        "shared_dir": get_shared_dir(force_localappdata=force_localappdata, create=True),
    }
