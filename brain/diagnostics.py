"""Milestone 26: Plain-English Self-Diagnostics checklist ('Jarvis, run system check')."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from typing import Any, Callable

import httpx


def _check_sqlite_writable(db_path: str | Path) -> dict[str, Any]:
    path = Path(db_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=2.0)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS _diag_ping (id INTEGER PRIMARY KEY)")
            conn.execute("DELETE FROM _diag_ping")
            conn.commit()
        finally:
            conn.close()
        return {"name": "SQLite Database", "status": "green", "detail": f"Writable at {path}"}
    except Exception as exc:  # noqa: BLE001
        return {"name": "SQLite Database", "status": "red", "detail": str(exc)}


def _check_shared_dir_writable(shared_dir: str | Path) -> dict[str, Any]:
    path = Path(shared_dir)
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".diag_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return {"name": "Shared Folder", "status": "green", "detail": f"Writable at {path}"}
    except Exception as exc:  # noqa: BLE001
        return {"name": "Shared Folder", "status": "red", "detail": str(exc)}


def _check_ollama(base_url: str, *, timeout_s: float = 1.5) -> bool:
    try:
        resp = httpx.get(f"{base_url.rstrip('/')}/api/tags", timeout=timeout_s)
        return resp.status_code == 200
    except Exception:  # noqa: BLE001
        return False


def _check_audio_devices() -> dict[str, Any]:
    try:
        import sounddevice as sd

        devs = list(sd.query_devices())
        has_in = any(d.get("max_input_channels", 0) > 0 for d in devs)
        has_out = any(d.get("max_output_channels", 0) > 0 for d in devs)
        if has_in and has_out:
            return {"name": "Audio Devices", "status": "green", "detail": "Microphone and speaker detected."}
        return {
            "name": "Audio Devices",
            "status": "yellow",
            "detail": f"Mic={'ok' if has_in else 'missing'}, Speaker={'ok' if has_out else 'missing'}.",
        }
    except Exception:  # noqa: BLE001
        return {
            "name": "Audio Devices",
            "status": "yellow",
            "detail": "Install 'sounddevice' to probe PC microphone and speaker.",
        }


def run_system_diagnostics(
    *,
    gemini_configured: bool,
    sarvam_configured: bool,
    ollama_base_url: str = "http://localhost:11434",
    db_path: str | Path = "data/jarvis_memory.db",
    shared_dir: str | Path = "data/shared",
    connected_devices: list[dict[str, Any]] | None = None,
    wristband_online: bool = False,
    hass_configured: bool = False,
    ollama_probe_fn: Callable[[str], bool] | None = None,
    audio_probe_fn: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run SAFE health check across Brain, Voice, Audio, Storage, and Devices with spoken summary."""
    probe_ollama = ollama_probe_fn or _check_ollama
    ollama_ok = bool(probe_ollama(ollama_base_url))

    checks: list[dict[str, Any]] = []

    # 1. AI Brain
    if gemini_configured or ollama_ok:
        brain_detail = []
        if gemini_configured:
            brain_detail.append("Gemini configured")
        if ollama_ok:
            brain_detail.append("Ollama reachable")
        checks.append({"name": "AI Brain", "status": "green", "detail": ", ".join(brain_detail)})
    else:
        checks.append({"name": "AI Brain", "status": "red", "detail": "Neither Gemini API key nor local Ollama is ready."})

    # 2. Voice STT/TTS
    if sarvam_configured:
        checks.append({"name": "Voice STT/TTS", "status": "green", "detail": "Sarvam cloud voice configured."})
    else:
        checks.append({"name": "Voice STT/TTS", "status": "yellow", "detail": "Zero-Key local voice mode (faster-whisper + edge-tts)."})

    # 3. Audio Devices
    checks.append((audio_probe_fn or _check_audio_devices)())

    # 4. Storage
    checks.append(_check_sqlite_writable(db_path))
    checks.append(_check_shared_dir_writable(shared_dir))

    # 5. Connected Devices
    devs = list(connected_devices or [])
    online_count = sum(1 for d in devs if d.get("online"))
    if online_count > 0 or wristband_online:
        checks.append(
            {
                "name": "Devices",
                "status": "green",
                "detail": f"{online_count} paired device(s) online, wristband={'online' if wristband_online else 'offline'}.",
            }
        )
    else:
        checks.append(
            {
                "name": "Devices",
                "status": "yellow",
                "detail": "No phone, roommate PC, or wristband connected right now.",
            }
        )

    # 6. Home Assistant
    checks.append(
        {
            "name": "Home Assistant",
            "status": "green" if hass_configured else "yellow",
            "detail": "Configured or mock mode active." if hass_configured else "Not configured.",
        }
    )

    # Build crisp plain-English summary
    issues = [c for c in checks if c["status"] != "green"]
    if not issues:
        summary = "Everything is green and ready."
    else:
        red = [c["name"] for c in issues if c["status"] == "red"]
        yellow = [c["name"] for c in issues if c["status"] == "yellow"]
        parts = []
        if red:
            parts.append(f"Attention needed on {', '.join(red)}")
        if yellow:
            parts.append(f"heads up on {', '.join(yellow)}")
        summary = "Everything is green except " + " and ".join(parts) + "."

    overall = "red" if any(c["status"] == "red" for c in checks) else ("yellow" if issues else "green")
    return {"overall": overall, "checks": checks, "summary": summary}
