"""Tests for auto-starting local PC Agent, auth token sync, reconnect endpoint, and UI polish."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import desktop_app
from brain.app_settings import AppSettingsStore
from brain.config import Settings
from brain.server import create_app
from pc_agent.client import PCAgentClient
from pc_agent.config import PCAgentSettings, resolve_active_auth_token


class _FakeService:
    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0
        self.is_running = False
        self.on_app_ready = None

    def start(self) -> None:
        self.started += 1
        self.is_running = True

    def stop(self, timeout: float = 3.0) -> None:
        self.stopped += 1
        self.is_running = False


def test_desktop_app_autostarts_and_stops_pc_agent(tmp_path: Path) -> None:
    store = AppSettingsStore(tmp_path / "settings.json")
    fake_server = _FakeService()
    fake_agent = _FakeService()

    app = desktop_app.JarvisDesktopApp(
        host="127.0.0.1",
        port=18999,
        enable_orb=False,
        enable_hotkey=False,
        enable_pc_agent=True,
        settings_store=store,
        server_factory=lambda host, port, logger: fake_server,
        pc_agent_factory=lambda host, port, logger: fake_agent,
        readiness_waiter=lambda *a, **kw: True,
        logger=logging.getLogger("test.desktop.autostart"),
    )

    assert app.start_background_services() is True
    assert fake_server.started == 1
    assert fake_agent.started == 1
    assert fake_agent.is_running is True

    # Trigger reconnect
    assert app.restart_pc_agent() is True
    assert fake_agent.stopped == 1
    assert fake_agent.started == 2

    # Clean shutdown stops PC agent with no orphan left behind
    app.shutdown()
    assert fake_agent.stopped == 2
    assert fake_server.stopped == 1


def test_resolve_active_auth_token_falls_back_to_settings_store(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("JARVIS_AUTH_TOKEN", raising=False)
    store = AppSettingsStore(tmp_path / "settings.json")
    store.data.jarvis_auth_token = "tok-from-store-123"
    store.save()

    with patch("brain.app_settings.AppSettingsStore", return_value=store):
        assert resolve_active_auth_token("") == "tok-from-store-123"
        assert resolve_active_auth_token("tok-from-env-456") == "tok-from-env-456"


@pytest.mark.asyncio
async def test_pc_agent_logs_clear_reason_on_empty_auth(caplog) -> None:
    settings = PCAgentSettings(
        JARVIS_AUTH_TOKEN="",
        JARVIS_BRAIN_WS_URL="ws://127.0.0.1:18999/ws/agent",
        JARVIS_BRAIN_HTTP_URL="http://127.0.0.1:18999",
    )
    client = PCAgentClient(settings=settings, refresh_auth_on_reconnect=False)
    stop_evt = asyncio.Event()

    async def _stop_soon() -> None:
        await asyncio.sleep(0.05)
        stop_evt.set()

    with caplog.at_level(logging.ERROR, logger="pc_agent.client"):
        task = asyncio.create_task(_stop_soon())
        await client.run_forever(stop_event=stop_evt, retry_interval=0.2)
        await task

    assert any("JARVIS_AUTH_TOKEN is empty" in r.message for r in caplog.records)


def test_dashboard_state_and_reconnect_endpoint(tmp_path: Path) -> None:
    cfg = Settings(
        JARVIS_AUTH_TOKEN="test-owner-token",
        JARVIS_DB_PATH=str(tmp_path / "jarvis.db"),
        JARVIS_SHARED_DIR=str(tmp_path / "shared"),
    )
    store = AppSettingsStore(tmp_path / "settings.json")
    app = create_app(settings=cfg, app_settings_store=store)

    called = {"count": 0}

    def _reconnect() -> bool:
        called["count"] += 1
        return True

    app.state.pc_agent_reconnect_callback = _reconnect

    with TestClient(app) as client:
        r_state = client.get("/api/dashboard/state")
        assert r_state.status_code == 200
        body = r_state.json()
        assert "pc_agent_connected" in body
        assert body["pc_agent_connected"] is False

        r_rec = client.post("/api/dashboard/pc-agent/reconnect")
        assert r_rec.status_code == 200
        rec_body = r_rec.json()
        assert rec_body["ok"] is True
        assert rec_body["triggered"] is True
        assert called["count"] == 1


def test_dashboard_css_enforces_hidden_and_js_fixes_tdz() -> None:
    css = Path("brain/dashboard/styles.css").read_text(encoding="utf-8")
    assert "[hidden]" in css
    assert "display: none !important" in css
    assert "#micIconSvg[hidden]" in css
    assert "#sendIconSvg[hidden]" in css
    assert ".approval-item" in css

    js = Path("brain/dashboard/app.js").read_text(encoding="utf-8")
    render_state_idx = js.index("function renderState(stateText)")
    snippet = js[render_state_idx : render_state_idx + 400]
    assert snippet.index("const lowered") < snippet.index("lowered.includes(")


def test_windows_app_resolution_finds_common_apps() -> None:
    from pc_agent.tools.apps import resolve_windows_app

    notepad_target, _ = resolve_windows_app("notepad")
    assert "notepad" in notepad_target.lower()
    calc_target, _ = resolve_windows_app("calculator")
    assert "calc" in calc_target.lower()
    word_target, _ = resolve_windows_app("microsoft word")
    assert "winword" in word_target.lower() or "word" in word_target.lower()


def test_session_history_keeps_recent_turns_for_followup(tmp_path: Path) -> None:
    from brain.llm import VoiceLLMAgent

    cfg = Settings(
        JARVIS_AUTH_TOKEN="tok",
        JARVIS_DB_PATH=str(tmp_path / "m.db"),
        JARVIS_SHARED_DIR=str(tmp_path / "s"),
    )
    agent = VoiceLLMAgent(settings=cfg)
    agent._record_session_turn("dash", "open notepad?", "Sure, should I open Notepad?")
    history = agent._get_session_history("dash")
    assert len(history) == 2
    assert history[0]["role"] == "user"
    assert history[1]["role"] == "model"
    assert "Notepad" in agent._format_recent_history("dash")

