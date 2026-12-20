"""Milestone 26 tests: Field Mode QR payload, plain-English diagnostics, and rolling secret-free ZIP backups."""

from __future__ import annotations

import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from brain.backup import create_backup_zip
from brain.config import Settings
from brain.diagnostics import run_system_diagnostics
from brain.field_mode import FieldModeManager
from brain.llm import ALL_VOICE_TOOL_SPECS
from brain.server import create_app
from shared.safety import ToolTier


def test_diagnostics_reports_healthy_vs_broken_in_plain_english(tmp_path: Path) -> None:
    assert ALL_VOICE_TOOL_SPECS["run_system_diagnostics"].safety_level == ToolTier.SAFE

    healthy = run_system_diagnostics(
        gemini_configured=True,
        sarvam_configured=True,
        db_path=tmp_path / "ok.db",
        shared_dir=tmp_path / "shared",
        connected_devices=[{"online": True}],
        wristband_online=True,
        hass_configured=True,
        ollama_probe_fn=lambda _u: True,
        audio_probe_fn=lambda: {"name": "Audio Devices", "status": "green", "detail": "Mic and speaker ok."},
    )
    assert healthy["overall"] == "green"
    assert "green and ready" in healthy["summary"].lower()

    broken = run_system_diagnostics(
        gemini_configured=False,
        sarvam_configured=False,
        db_path=tmp_path / "bad.db",
        shared_dir=tmp_path / "shared2",
        connected_devices=[],
        wristband_online=False,
        hass_configured=False,
        ollama_probe_fn=lambda _u: False,
        audio_probe_fn=lambda: {"name": "Audio Devices", "status": "green", "detail": "Mic and speaker ok."},
    )
    assert broken["overall"] == "red"
    assert "AI Brain" in broken["summary"]


def test_field_mode_qr_payload_and_offline_recommendation(test_settings: Settings) -> None:
    fm = FieldModeManager(port=8000)
    st = fm.activate(True, ip_override="192.168.137.1", internet_check_fn=lambda: False)
    assert st["enabled"] is True
    assert st["server_url"] == "http://192.168.137.1:8000"
    assert st["qr"]["payload"] == "http://192.168.137.1:8000"
    assert st["offline_mode_recommended"] is True
    assert st["requires_host_approval"] is True

    app = create_app(settings=test_settings.model_copy(update={"jarvis_host": "test"}))
    with TestClient(app) as client:
        resp = client.post("/api/dashboard/field-mode", json={"enabled": True, "ip_override": "10.0.0.5"})
        assert resp.status_code == 200
        assert resp.json()["server_url"] == "http://10.0.0.5:8000"


def test_backup_zip_excludes_env_and_prunes_beyond_7(tmp_path: Path) -> None:
    db_file = tmp_path / "jarvis_memory.db"
    scenes = tmp_path / "scenes.json"
    personas = tmp_path / "personas.json"
    env_file = tmp_path / ".env"

    db_file.write_bytes(b"SQLITE_FAKE")
    scenes.write_text("{}", encoding="utf-8")
    personas.write_text("{}", encoding="utf-8")
    env_file.write_text("GEMINI_API_KEY=SECRET_MUST_NOT_BACKUP", encoding="utf-8")

    bdir = tmp_path / "backups"
    for day in range(1, 10):
        res = create_backup_zip(
            backup_dir=bdir,
            files_to_backup=[db_file, scenes, personas, env_file],
            keep_last=7,
            date_label=f"2026-12-0{day}",
        )
        assert ".env" in res["skipped_secrets"]

    remaining = sorted(p.name for p in bdir.glob("jarvis_backup_*.zip"))
    assert len(remaining) == 7
    assert remaining[0] == "jarvis_backup_2026-12-03.zip"
    assert remaining[-1] == "jarvis_backup_2026-12-09.zip"

    with zipfile.ZipFile(bdir / remaining[-1], "r") as zf:
        names = set(zf.namelist())
        assert "jarvis_memory.db" in names
        assert "scenes.json" in names
        assert "personas.json" in names
        assert ".env" not in names
