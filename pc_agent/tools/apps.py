"""SAFE Windows application launching and running-window inspection tools."""

from __future__ import annotations

import json
import subprocess
from typing import Any

# Default alias map (Chrome, VS Code, Spotify, Notepad, File Explorer, Calculator, etc.)
APP_CONFIG_MAP: dict[str, list[str]] = {
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "vscode": ["code.cmd"],
    "vs code": ["code.cmd"],
    "code": ["code.cmd"],
    "spotify": ["spotify.exe"],
    "notepad": ["notepad.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "edge": ["msedge.exe"],
    "terminal": ["wt.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
}


def open_application(
    app_name: str,
    *,
    custom_map: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Launch a Windows desktop application by friendly alias or executable path."""
    cleaned = (app_name or "").strip()
    if not cleaned:
        raise ValueError("Missing required 'app_name' argument.")

    merged: dict[str, list[str]] = dict(APP_CONFIG_MAP)
    if custom_map:
        for k, v in custom_map.items():
            merged[k.strip().lower()] = v

    cmd = merged.get(cleaned.lower(), [cleaned])
    subprocess.Popen(cmd, shell=False)
    return {"app_name": cleaned, "launched": cmd[0]}


def list_running_apps(timeout: int = 15) -> dict[str, Any]:
    """List currently running Windows applications with visible main window titles."""
    script = (
        "Get-Process | Where-Object { $_.MainWindowTitle -ne '' } | "
        "Select-Object -Property ProcessName, Id, MainWindowTitle | "
        "ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to list running apps: {(proc.stderr or proc.stdout).strip()}")

    raw = proc.stdout.strip()
    if not raw:
        return {"apps": []}
    parsed = json.loads(raw)
    if isinstance(parsed, dict):
        parsed = [parsed]
    return {"apps": parsed[:100]}
