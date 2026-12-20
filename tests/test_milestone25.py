"""Milestone 25 tests: Alt+J Smart Clipboard secret detection, quick-action API, and team memory save."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from brain.config import Settings
from brain.llm import VoiceLLMAgent
from brain.server import create_app
from pc_agent.quick_bar import detect_clipboard_secret, send_quick_action


class _FakeModels:
    def __init__(self, text: str) -> None:
        self._text = text

    def generate_content(self, **_kwargs):
        return SimpleNamespace(function_calls=[], text=self._text)


class _FakeGenAIClient:
    def __init__(self, text: str) -> None:
        self.models = _FakeModels(text)


def test_clipboard_secret_detection_blocks_keys_and_passwords() -> None:
    assert detect_clipboard_secret("sk_test_1234567890abcdef") is not None
    assert detect_clipboard_secret("sk-proj-1234567890abcdef") is not None
    assert detect_clipboard_secret("AIzaSyFakeKeyValue1234567890abcdef") is not None
    assert detect_clipboard_secret("password = supersecret123") is not None
    assert detect_clipboard_secret("ghp_1234567890abcdefghij12345678") is not None
    # Normal code/text is allowed
    assert detect_clipboard_secret("TypeError: cannot unpack non-iterable NoneType object") is None

    # Local client guard blocks before sending over HTTP
    res = send_quick_action(action="explain", text="AIzaSyFakeKeyValue1234567890abcdef")
    assert res["ok"] is False
    assert res["blocked"] is True
    assert "AIza" in res["warning"]


def test_quick_bar_api_explain_blocks_secrets_and_saves_team_notes(test_settings: Settings) -> None:
    fake_llm = VoiceLLMAgent(
        settings=test_settings,
        genai_client=_FakeGenAIClient("That error means a function returned None instead of a tuple."),
    )
    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test"}),
        voice_agent=fake_llm,
    )
    with TestClient(app) as client:
        # 1. Server-side secret block
        blocked = client.post("/api/quick-bar", json={"action": "explain", "text": "sk_live_abcdefghijklmno"}).json()
        assert blocked["ok"] is False and blocked["blocked"] is True

        # 2. Explain Simply calls Brain LLM
        explained = client.post(
            "/api/quick-bar",
            json={"action": "explain", "text": "TypeError: cannot unpack NoneType"},
        ).json()
        assert explained["ok"] is True
        assert "None" in explained["reply"]

        # 3. Save to Team Notes persists strictly in scope='team'
        saved = client.post(
            "/api/quick-bar",
            json={"action": "save_team", "text": "ESP32 pin D2 is INMP441 SCK"},
        ).json()
        assert saved["ok"] is True
        team_notes = client.get("/api/dashboard/state").json()["team_memories"]
        assert any("INMP441 SCK" in m["value"] for m in team_notes)
