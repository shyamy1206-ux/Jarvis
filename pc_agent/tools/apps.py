"""SAFE Windows application launching and running-window inspection tools."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

# Default alias map (Chrome, VS Code, Office, Spotify, Notepad, File Explorer, Calculator, etc.)
APP_CONFIG_MAP: dict[str, list[str]] = {
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "vscode": ["code.cmd", "code.exe", "Code.exe"],
    "vs code": ["code.cmd", "code.exe", "Code.exe"],
    "visual studio code": ["code.cmd", "code.exe", "Code.exe"],
    "code": ["code.cmd", "code.exe", "Code.exe"],
    "spotify": ["spotify.exe"],
    "notepad": ["notepad.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "edge": ["msedge.exe"],
    "microsoft edge": ["msedge.exe"],
    "terminal": ["wt.exe"],
    "windows terminal": ["wt.exe"],
    "cmd": ["cmd.exe"],
    "command prompt": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "word": ["WINWORD.EXE"],
    "microsoft word": ["WINWORD.EXE"],
    "ms word": ["WINWORD.EXE"],
    "winword": ["WINWORD.EXE"],
    "excel": ["EXCEL.EXE"],
    "microsoft excel": ["EXCEL.EXE"],
    "ms excel": ["EXCEL.EXE"],
    "powerpoint": ["POWERPNT.EXE"],
    "microsoft powerpoint": ["POWERPNT.EXE"],
    "ms powerpoint": ["POWERPNT.EXE"],
    "outlook": ["OUTLOOK.EXE"],
    "onenote": ["ONENOTE.EXE"],
}

# Well-known Windows installation paths checked if PATH and App Paths registry miss.
_KNOWN_INSTALL_PATHS: dict[str, list[str]] = {
    "word": [
        r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE",
    ],
    "microsoft word": [
        r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE",
    ],
    "ms word": [
        r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE",
    ],
    "excel": [
        r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\EXCEL.EXE",
    ],
    "microsoft excel": [
        r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\EXCEL.EXE",
    ],
    "powerpoint": [
        r"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\POWERPNT.EXE",
    ],
    "microsoft powerpoint": [
        r"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\POWERPNT.EXE",
    ],
    "outlook": [
        r"C:\Program Files\Microsoft Office\root\Office16\OUTLOOK.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\OUTLOOK.EXE",
    ],
    "onenote": [
        r"C:\Program Files\Microsoft Office\root\Office16\ONENOTE.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\ONENOTE.EXE",
    ],
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ],
    "google chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ],
    "edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "vscode": [
        os.path.expandvars(r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
    ],
    "vs code": [
        os.path.expandvars(r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
    ],
    "code": [
        os.path.expandvars(r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
    ],
}


def _lookup_windows_app_path(exe_name: str) -> str | None:
    """Query HKCU/HKLM App Paths registry for an executable path."""
    if sys.platform != "win32" or not exe_name:
        return None
    try:
        import winreg
    except ImportError:
        return None

    candidates = [exe_name]
    if not exe_name.lower().endswith(".exe"):
        candidates.append(f"{exe_name}.exe")

    for name in candidates:
        subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, None)
                    if val:
                        cleaned = str(val).strip().strip('"')
                        if os.path.isfile(cleaned):
                            return cleaned
            except OSError:
                continue
    return None


def _lookup_start_menu_shortcut(query: str) -> str | None:
    """Search Windows Start Menu .lnk shortcuts matching ``query``."""
    if sys.platform != "win32":
        return None
    target = query.strip().lower()
    if not target:
        return None

    roots = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    exact_match: str | None = None
    partial_match: str | None = None
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for lnk in root.rglob("*.lnk"):
                stem = lnk.stem.strip().lower()
                if stem == target:
                    exact_match = str(lnk)
                    break
                if partial_match is None and target in stem:
                    partial_match = str(lnk)
        except OSError:
            continue
        if exact_match:
            return exact_match
    return partial_match


def resolve_windows_app(
    app_name: str,
    *,
    custom_map: dict[str, list[str]] | None = None,
) -> tuple[str, list[str] | None]:
    """Resolve an app name to a launchable target path/executable.

    Returns ``(target, cmd_list)``. When ``cmd_list`` is None, launch via ``os.startfile(target)``.
    """
    cleaned = (app_name or "").strip()
    lowered = cleaned.lower()

    # 1. Explicit existing file path
    if os.path.isfile(cleaned):
        if cleaned.lower().endswith(".lnk"):
            return cleaned, None
        return cleaned, [cleaned]

    merged: dict[str, list[str]] = dict(APP_CONFIG_MAP)
    if custom_map:
        for k, v in custom_map.items():
            merged[k.strip().lower()] = v

    candidates = merged.get(lowered, [cleaned])

    # 2. Check PATH via shutil.which
    for cand in candidates:
        found = shutil.which(cand)
        if found:
            return found, [found]

    # 3. Check Windows App Paths registry
    for cand in candidates:
        reg_path = _lookup_windows_app_path(cand)
        if reg_path:
            return reg_path, [reg_path]

    # 4. Check well-known Office 16 / Program Files paths
    for known in _KNOWN_INSTALL_PATHS.get(lowered, []):
        if known and os.path.isfile(known):
            return known, [known]

    # 5. Check Start Menu .lnk shortcuts
    shortcut = _lookup_start_menu_shortcut(cleaned)
    if shortcut:
        return shortcut, None

    # 6. Default fallback to first candidate
    return candidates[0], [candidates[0]]


def is_process_running(app_name: str, launched_target: str = "") -> bool:
    """Return True if a Windows process matching ``app_name`` or ``launched_target`` is running."""
    if sys.platform != "win32":
        return True
    exe_names: set[str] = set()
    if launched_target:
        base = os.path.basename(launched_target).lower()
        if base.endswith((".exe", ".cmd", ".bat")):
            exe_names.add(base)
            exe_names.add(base.rsplit(".", 1)[0])
    lowered = (app_name or "").strip().lower()
    for cand in APP_CONFIG_MAP.get(lowered, []):
        c = cand.lower()
        exe_names.add(c)
        exe_names.add(c.rsplit(".", 1)[0])
    if lowered:
        exe_names.add(lowered)
        exe_names.add(lowered.replace(" ", ""))
    if not exe_names:
        return False
    try:
        proc = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            return False
        out_low = (proc.stdout or "").lower()
        for name in exe_names:
            stem = name.rsplit(".", 1)[0]
            if f'"{name}"' in out_low or (len(stem) >= 3 and f'"{stem}.exe"' in out_low):
                return True
        return False
    except Exception:  # noqa: BLE001
        return False


def _launch_target(target: str, cmd: list[str] | None) -> None:
    if cmd is None and hasattr(os, "startfile"):
        os.startfile(target)  # type: ignore[attr-defined]
    else:
        launch_cmd = cmd if cmd is not None else [target]
        subprocess.Popen(launch_cmd, shell=False)


def _alternate_windows_lookup(app_name: str, primary_target: str) -> tuple[str, list[str] | None] | None:
    """Find an alternate launch path (App Paths registry or Start Menu shortcut)."""
    reg = _lookup_windows_app_path(app_name)
    if reg and os.path.normcase(reg) != os.path.normcase(primary_target):
        return reg, [reg]
    shortcut = _lookup_start_menu_shortcut(app_name)
    if shortcut and os.path.normcase(shortcut) != os.path.normcase(primary_target):
        return shortcut, None
    return None


def open_application(
    app_name: str,
    *,
    custom_map: dict[str, list[str]] | None = None,
    verify: bool = False,
    verify_timeout_s: float = 2.0,
    verify_fn: Any | None = None,
    retry_launch_fn: Any | None = None,
) -> dict[str, Any]:
    """Launch a Windows desktop application by friendly alias, registry, Start Menu, or path.

    When ``verify=True`` (or ``verify_fn`` is provided), verifies the target process appeared
    and retries once via an alternate lookup if it did not.
    """
    import time

    cleaned = (app_name or "").strip()
    if not cleaned:
        raise ValueError("Missing required 'app_name' argument.")

    target, cmd = resolve_windows_app(cleaned, custom_map=custom_map)
    try:
        _launch_target(target, cmd)
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"'{cleaned}' does not appear to be installed on this PC (tried '{target}')."
        ) from exc

    should_verify = verify or verify_fn is not None
    if not should_verify:
        return {"app_name": cleaned, "launched": target}

    checker = verify_fn or (lambda name, tgt: is_process_running(name, tgt))

    def _wait_verified(tgt: str, timeout_s: float) -> bool:
        deadline = time.monotonic() + max(0.0, timeout_s)
        while True:
            if checker(cleaned, tgt):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(0.25, max(0.01, deadline - time.monotonic())))

    verified = _wait_verified(target, verify_timeout_s)
    retried = False
    verification_note = "process_verified" if verified else "process_not_detected_after_launch"

    if not verified:
        retried = True
        if retry_launch_fn is not None:
            alt_target = retry_launch_fn(cleaned, target)
            if alt_target:
                target = str(alt_target)
        else:
            alt = _alternate_windows_lookup(cleaned, target)
            if alt is not None:
                alt_target, alt_cmd = alt
                try:
                    _launch_target(alt_target, alt_cmd)
                    target = alt_target
                except OSError:
                    pass
        verified = _wait_verified(target, verify_timeout_s)
        verification_note = (
            "verified_after_retry" if verified else "process_not_detected_after_retry"
        )

    return {
        "app_name": cleaned,
        "launched": target,
        "verified": verified,
        "retried": retried,
        "verification_note": verification_note,
    }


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
