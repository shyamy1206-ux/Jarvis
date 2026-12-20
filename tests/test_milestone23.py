"""Milestone 23 tests: Voice Orb state machine, pure-Python chimes, and SQLite-persisted personas."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.llm import ALL_VOICE_TOOL_SPECS
from brain.personas import PersonaManager
from brain.server import create_app
from pc_agent.orb_hud import OrbChimePlayer, OrbStateMachine, ensure_default_chimes
from shared.safety import ToolTier


def test_persona_switching_persistence_and_invalid_mode(tmp_path: Path) -> None:
    assert ALL_VOICE_TOOL_SPECS["set_personality_mode"].safety_level == ToolTier.SAFE
    db = tmp_path / "personas.db"

    pm1 = PersonaManager(db, personas_path=Path(__file__).resolve().parent.parent / "personas.json")
    assert pm1.get_active_mode() == "default"
    res = pm1.set_personality_mode("study_buddy")
    assert res["ok"] is True and res["mode"] == "study_buddy"
    assert "patient" in pm1.get_prompt_addon().lower()
    pm1.close()

    # Re-open SQLite -> mode persisted cleanly
    pm2 = PersonaManager(db, personas_path=Path(__file__).resolve().parent.parent / "personas.json")
    assert pm2.get_active_mode() == "study_buddy"
    res2 = pm2.set_personality_mode("demo")
    assert res2["mode"] == "demo_mode"

    with pytest.raises(ValueError, match="Unknown personality mode"):
        pm2.set_personality_mode("evil_hacker_mode")
    pm2.close()


def test_orb_state_machine_ws_updates_and_chime_generation(tmp_path: Path) -> None:
    sm = OrbStateMachine()
    assert sm.state == "Idle"
    assert sm.current_style()["animation"] == "idle"

    sm.apply_ws_message({"type": "status", "payload": {"state": "Listening"}})
    sm.apply_ws_message({"type": "mic_level", "payload": {"level": 0.8}})
    assert sm.state == "Listening"
    assert sm.current_style()["animation"] == "pulse"
    assert sm.current_style()["ring_scale"] > 1.0

    sm.apply_ws_message({"type": "status", "payload": {"state": "Thinking"}})
    assert sm.current_style()["animation"] == "spin"

    sm.apply_ws_message({"type": "status", "payload": {"state": "Speaking"}})
    assert sm.current_style()["animation"] == "ripple"

    sm.apply_ws_message({"type": "status", "payload": {"state": "Paused"}})
    assert sm.current_style()["animation"] == "dim"

    sm.apply_ws_message({"type": "persona", "payload": {"mode": "demo_mode"}})
    assert sm.persona_mode == "demo_mode"

    # Chime WAVs generated cleanly in pure Python
    paths = ensure_default_chimes(tmp_path / "sounds")
    assert set(paths.keys()) == {"wake", "done", "alert"}
    for fp in paths.values():
        assert fp.is_file() and fp.read_bytes()[:4] == b"RIFF"

    player = OrbChimePlayer(tmp_path / "sounds", muted=True)
    assert player.play("wake") is False


def test_dashboard_persona_api_roundtrip(test_settings: Settings) -> None:
    app = create_app(settings=test_settings.model_copy(update={"jarvis_host": "test"}))
    with TestClient(app) as client:
        assert client.get("/api/dashboard/persona").json()["active"] == "default"
        r = client.post("/api/dashboard/persona", json={"mode": "study_buddy"})
        assert r.status_code == 200
        assert r.json()["mode"] == "study_buddy"
        assert client.get("/api/dashboard/persona").json()["active"] == "study_buddy"

        bad = client.post("/api/dashboard/persona", json={"mode": "invalid_mode"})
        assert bad.status_code == 400
