"""Windows system status, media/volume/brightness, and CONFIRM_REQUIRED system actions."""

from __future__ import annotations

import json
import platform
import subprocess
from pathlib import Path
from typing import Any

from shared.safety import check_permanent_denylist


def _exec_ps(command: str, timeout: int = 30) -> str:
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"PowerShell exited with code {proc.returncode}: {err}")
    return proc.stdout.strip()


def get_battery_and_cpu(timeout: int = 20) -> dict[str, Any]:
    """SAFE: Read Windows battery %, charging state, CPU %, RAM, and C: free space."""
    if platform.system() != "Windows":
        raise RuntimeError("get_battery_and_cpu requires Windows PowerShell.")
    script = (
        "$os = Get-CimInstance Win32_OperatingSystem; "
        "$cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average; "
        "$disk = Get-CimInstance Win32_LogicalDisk -Filter \"DeviceID='C:'\"; "
        "$bat = Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue; "
        "[PSCustomObject]@{"
        "cpu_percent=$cpu; "
        "free_ram_mb=[math]::Round($os.FreePhysicalMemory/1024,0); "
        "total_ram_mb=[math]::Round($os.TotalVisibleMemorySize/1024,0); "
        "free_c_gb=[math]::Round($disk.FreeSpace/1GB,2); "
        "battery_percent=if($bat){$bat.EstimatedChargeRemaining}else{$null}; "
        "battery_status=if($bat){$bat.BatteryStatus}else{$null}"
        "} | ConvertTo-Json -Compress"
    )
    return json.loads(_exec_ps(script, timeout=timeout))


def set_volume(level: int, timeout: int = 15) -> dict[str, Any]:
    """SAFE: Set Windows master volume percentage (0-100) via virtual key steps."""
    target = max(0, min(int(level), 100))
    # Resets to 0 via 50 volume-down presses then steps up proportionally (2% per press).
    up_presses = round(target / 2)
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "1..50 | ForEach-Object { $ws.SendKeys([char]174) }; "
        f"1..{up_presses} | ForEach-Object {{ $ws.SendKeys([char]175) }}"
    )
    if up_presses == 0:
        script = "$ws = New-Object -ComObject WScript.Shell; 1..50 | ForEach-Object { $ws.SendKeys([char]174) }"
    _exec_ps(script, timeout=timeout)
    return {"volume_level": target}


def media_control(action: str, timeout: int = 15) -> dict[str, Any]:
    """SAFE: Trigger Windows media keys (play, pause, next, prev, mute)."""
    act = (action or "").strip().lower()
    key_codes = {
        "play": 179,   # VK_MEDIA_PLAY_PAUSE
        "pause": 179,  # VK_MEDIA_PLAY_PAUSE
        "toggle": 179,
        "next": 176,   # VK_MEDIA_NEXT_TRACK
        "prev": 177,   # VK_MEDIA_PREV_TRACK
        "previous": 177,
        "mute": 173,   # VK_VOLUME_MUTE
    }
    code = key_codes.get(act)
    if code is None:
        raise ValueError(f"Unsupported media action '{action}'. Use play, pause, next, prev, or mute.")
    _exec_ps(f"$ws = New-Object -ComObject WScript.Shell; $ws.SendKeys([char]{code})", timeout=timeout)
    return {"action": act}


def set_brightness(level: int, timeout: int = 15) -> dict[str, Any]:
    """SAFE: Adjust Windows display brightness (0-100) via WMI."""
    target = max(0, min(int(level), 100))
    script = f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1, {target})"
    _exec_ps(script, timeout=timeout)
    return {"brightness_level": target}


def run_powershell(command: str, timeout: int = 30) -> dict[str, Any]:
    """CONFIRM_REQUIRED: Execute a PowerShell command after checking permanent deny-list."""
    cleaned = (command or "").strip()
    if not cleaned:
        raise ValueError("Missing required 'command' argument.")
    denied = check_permanent_denylist(cleaned)
    if denied:
        raise PermissionError(denied)
    stdout = _exec_ps(cleaned, timeout=timeout)
    return {"stdout": stdout[:4000]}


def _speak_before_power_action(phrase: str) -> None:
    """Speak a short confirmation and wait for playback to finish before sleeping/locking."""
    try:
        from brain.tts_queue import speak_reply

        speak_reply(phrase, language="en-IN", wait=True, timeout=10.0)
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        import pyttsx3

        engine = pyttsx3.init()
        engine.say(phrase)
        engine.runAndWait()
    except Exception:  # noqa: BLE001
        pass


def lock_or_shutdown(action: str, timeout: int = 30) -> dict[str, Any]:
    """Lock or sleep immediately (SAFE); restart or shut down require confirmation (CONFIRM_REQUIRED)."""
    act = (action or "").strip().lower()
    if act == "lock":
        _speak_before_power_action("Locking your PC now.")
        _exec_ps("rundll32.exe user32.dll,LockWorkStation", timeout=timeout)
        return {"action": "lock", "initiated": True}
    if act == "shutdown":
        _exec_ps("Stop-Computer", timeout=timeout)
        return {"action": "shutdown", "initiated": True}
    if act == "restart":
        _exec_ps("Restart-Computer", timeout=timeout)
        return {"action": "restart", "initiated": True}
    if act == "sleep":
        # Wait for the short voice confirmation to finish before suspending so audio is not cut off.
        _speak_before_power_action("Putting your PC to sleep.")
        _exec_ps("Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.Application]::SetSuspendState('Suspend', $false, $false)", timeout=timeout)
        return {"action": "sleep", "initiated": True}
    raise ValueError("action must be 'lock', 'sleep', 'restart', or 'shutdown'.")


def delete_file(path: str, *, allow_permanent_fallback: bool = False) -> dict[str, Any]:
    """CONFIRM_REQUIRED: Move a single file safely to the Windows Recycle Bin via ``send2trash``.

    Re-validates the exact path right at execution time and refuses recursive directory deletion.
    If ``send2trash`` is unavailable, refuses silent permanent deletion unless
    ``allow_permanent_fallback=True`` is explicitly passed after confirmation.
    """
    raw = (path or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("Missing or invalid 'path' argument.")
    target = Path(raw).expanduser().resolve()
    if not target.exists():
        raise FileNotFoundError(f"File does not exist: {target}")
    if target.is_dir():
        raise ValueError("Refusing to recursively delete a directory via delete_file.")

    try:
        from send2trash import send2trash  # type: ignore[import-not-found]
    except ImportError as exc:
        if allow_permanent_fallback:
            target.unlink()
            return {"deleted": str(target), "method": "permanent", "reversible": False}
        raise RuntimeError(
            "Safe Recycle Bin deletion requires 'send2trash'. "
            "Install it with: pip install send2trash (refusing permanent delete without explicit fallback)."
        ) from exc

    send2trash(str(target))
    return {"deleted": str(target), "method": "recycle_bin", "reversible": True}
