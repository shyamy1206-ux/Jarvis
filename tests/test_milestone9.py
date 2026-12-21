"""Milestone 9 tests: Live Web Dashboard, WebSocket broadcasts, approval queue, and team board isolation."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from brain.config import Settings
from brain.device_hub import DeviceHub
from brain.llm import VoiceLLMAgent
from brain.memory import MemoryStore
from brain.server import create_app
from shared.protocol import ToolExecutionResult


class _FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)

    def generate_content(self, **_kwargs):
        return self._responses.pop(0)


class _FakeGenAIClient:
    def __init__(self, responses):
        self.models = _FakeModels(responses)


class _FakePCHub(DeviceHub):
    def __init__(self):
        super().__init__()
        self.executed: list[tuple[str, bool]] = []

    async def dispatch_tool(self, *, target, tool_name, arguments, safety_level, confirmed, timeout_seconds=30):
        self.executed.append((tool_name, confirmed))
        return ToolExecutionResult(
            request_id="dash-mock",
            tool_name=tool_name,
            ok=True,
            output={"done": True},
            device_id="pc",
        )


def test_dashboard_loads_http_200_and_serves_static_assets(test_settings: Settings) -> None:
    app = create_app(settings=test_settings.model_copy(update={"jarvis_host": "test"}))
    with TestClient(app) as client:
        page = client.get("/dashboard")
        assert page.status_code == 200
        assert "JARVIS" in page.text
        assert "Live Voice &amp; Activity Feed" in page.text
        assert "Shared Team Board" in page.text

        css = client.get("/dashboard/static/styles.css")
        assert css.status_code == 200
        assert "#040812" in css.text.lower()

        js = client.get("/dashboard/static/app.js")
        assert js.status_code == 200
        assert "/ws/dashboard" in js.text


def test_dashboard_websocket_broadcasts_live_status_and_activity(test_settings: Settings) -> None:
    fake_gemini = _FakeGenAIClient([SimpleNamespace(function_calls=[], text="Hello from dashboard.")])
    agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_gemini)
    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test"}),
        voice_agent=agent,
    )
    with TestClient(app) as client:
        with client.websocket_connect("/ws/dashboard") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"
            assert snap["payload"]["state"] == "Idle"

            resp = client.post("/api/dashboard/command", json={"text": "Hi Jarvis"})
            assert resp.status_code == 200
            assert resp.json()["assistant_text"] == "Hello from dashboard."

            seen_states: list[str] = []
            seen_activity = False
            for _ in range(3):
                evt = ws.receive_json()
                if evt["type"] == "status":
                    seen_states.append(evt["payload"]["state"])
                elif evt["type"] == "activity":
                    seen_activity = True
            assert "Thinking" in seen_states
            assert "Idle" in seen_states
            assert seen_activity is True


def test_dashboard_approval_allow_and_deny_resolve_pending_confirmation(test_settings: Settings) -> None:
    hub = _FakePCHub()
    fake_gemini = _FakeGenAIClient(
        [
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="delete_file", args={"path": "C:\\temp\\a.txt"})],
                text=None,
            ),
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="delete_file", args={"path": "C:\\temp\\b.txt"})],
                text=None,
            ),
        ]
    )
    agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_gemini, device_hub=hub)
    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test"}),
        voice_agent=agent,
    )
    with TestClient(app) as client:
        # 1. Trigger CONFIRM_REQUIRED action -> queued on dashboard, NOT executed yet
        c1 = client.post("/api/dashboard/command", json={"text": "Delete a.txt", "session_id": "s1"})
        assert c1.status_code == 200
        assert c1.json()["confirmation_required"] is True
        aid1 = c1.json()["pending_confirmation"]["confirmation_id"]
        assert hub.executed == []

        # Click ALLOW via dashboard API -> executes with confirmed=True
        allow_resp = client.post(f"/api/dashboard/approvals/{aid1}", json={"approved": True})
        assert allow_resp.status_code == 200
        assert allow_resp.json()["approved"] is True
        assert hub.executed == [("delete_file", True)]

        # 2. Trigger another CONFIRM_REQUIRED action -> click DENY -> NOT executed
        c2 = client.post("/api/dashboard/command", json={"text": "Delete b.txt", "session_id": "s2"})
        aid2 = c2.json()["pending_confirmation"]["confirmation_id"]
        deny_resp = client.post(f"/api/dashboard/approvals/{aid2}", json={"approved": False})
        assert deny_resp.status_code == 200
        assert deny_resp.json()["approved"] is False
        assert len(hub.executed) == 1  # Still only the first approved call


def test_dashboard_team_board_add_delete_and_excludes_personal(test_settings: Settings) -> None:
    store = MemoryStore(test_settings.jarvis_db_path)
    store.remember_fact("personal_secret", "never-show", scope="personal", owner_name="Vrush")
    store.close()

    app = create_app(settings=test_settings.model_copy(update={"jarvis_host": "test"}))
    with TestClient(app) as client:
        add = client.post(
            "/api/dashboard/team-memory",
            json={"key": "demo_date", "value": "Friday 4 PM", "category": "deadline"},
        )
        assert add.status_code == 200

        state = client.get("/api/dashboard/state").json()
        keys = {m["key"] for m in state["team_memories"]}
        assert "demo_date" in keys
        assert "personal_secret" not in keys

        deleted = client.delete("/api/dashboard/team-memory/demo_date")
        assert deleted.status_code == 200
        state_after = client.get("/api/dashboard/state").json()
        assert all(m["key"] != "demo_date" for m in state_after["team_memories"])
