"""Milestone 14 tests: offline Voice ID enrollment, similarity matching, and role permission switching."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from brain.config import Settings
from brain.device_hub import DeviceHub
from brain.llm import VoiceLLMAgent
from brain.memory import MemoryStore
from brain.speaker_id import SpeakerIDEngine, cosine_similarity
from shared.protocol import ToolExecutionResult


class _RecordingModels:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return self._responses.pop(0)


class _FakeGenAI:
    def __init__(self, responses):
        self.models = _RecordingModels(responses)


class _FakeHub(DeviceHub):
    def __init__(self):
        super().__init__()
        self.ran = []

    async def dispatch_tool(self, *, target, tool_name, arguments, safety_level, confirmed, timeout_seconds=30):
        self.ran.append(tool_name)
        return ToolExecutionResult(
            request_id="spk-mock",
            tool_name=tool_name,
            ok=True,
            output={"ran": tool_name},
            device_id="pc",
        )


def _make_fake_embedder():
    mapping = {
        b"host_1": [1.0, 0.0, 0.0],
        b"host_2": [0.98, 0.02, 0.0],
        b"host_3": [0.99, 0.01, 0.0],
        b"host_probe": [0.97, 0.05, 0.0],
        b"mate_1": [0.0, 1.0, 0.0],
        b"mate_2": [0.02, 0.98, 0.0],
        b"mate_3": [0.01, 0.99, 0.0],
        b"mate_probe": [0.04, 0.96, 0.0],
        b"stranger": [0.0, 0.0, 1.0],
    }
    return lambda audio: mapping[audio]


def test_speaker_enrollment_stores_only_averaged_embedding_and_identifies_roles(tmp_path: Path) -> None:
    engine = SpeakerIDEngine(
        tmp_path / "speakers.db",
        similarity_threshold=0.65,
        embedding_fn=_make_fake_embedder(),
    )
    try:
        host_prof = engine.enroll_samples("Vrush", "host", [b"host_1", b"host_2", b"host_3"])
        mate_prof = engine.enroll_samples("Aman", "teammate", [b"mate_1", b"mate_2", b"mate_3"])
        assert host_prof["sample_count"] == 3
        assert mate_prof["embedding_dim"] == 3

        # Ensure raw enrollment audio is NEVER stored in SQLite
        cols = {row["name"] for row in engine._conn.execute("PRAGMA table_info(speaker_profiles)").fetchall()}  # noqa: SLF001
        assert "audio" not in cols
        assert "raw_audio" not in cols
        assert "embedding_json" in cols

        # Identify Host
        id_host = engine.identify(b"host_probe")
        assert id_host.matched is True
        assert id_host.name == "Vrush"
        assert id_host.role == "host"
        assert id_host.score >= 0.65

        # Identify Teammate
        id_mate = engine.identify(b"mate_probe")
        assert id_mate.matched is True
        assert id_mate.name == "Aman"
        assert id_mate.role == "teammate"

        # Unknown voice -> falls back safely to 'guest'
        id_guest = engine.identify(b"stranger")
        assert id_guest.matched is False
        assert id_guest.role == "guest"
        assert id_guest.name == "Guest"

        assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    finally:
        engine.close()


async def test_permission_switching_host_teammate_and_guest(test_settings: Settings) -> None:
    store = MemoryStore(test_settings.jarvis_db_path)
    hub = _FakeHub()
    try:
        store.remember_fact("personal_diary", "my-private-secret", category="note", scope="personal", owner_name="Vrush")
        store.remember_fact("team_deadline", "Friday 5 PM", category="deadline", scope="team", owner_name="Vrush")

        # 1. HOST voice: sees personal + team memories and runs PC tools
        g_host = _FakeGenAI(
            [
                SimpleNamespace(function_calls=[SimpleNamespace(name="open_application", args={"app_name": "vscode"})], text=None),
                SimpleNamespace(function_calls=[], text="Opening VS Code."),
            ]
        )
        agent_host = VoiceLLMAgent(settings=test_settings, genai_client=g_host, device_hub=hub, memory_store=store)
        res_host = await agent_host.generate_reply("Open VS Code", speaker_role="host", speaker_name="Vrush")
        assert res_host.error is None
        assert "open_application" in hub.ran
        assert "my-private-secret" in g_host.models.calls[0]["config"]["system_instruction"]

        # 2. TEAMMATE voice: sees ONLY team memory, CANNOT run shell/app controls
        g_mate = _FakeGenAI(
            [
                SimpleNamespace(function_calls=[SimpleNamespace(name="run_powershell", args={"command": "Get-Date"})], text=None),
            ]
        )
        agent_mate = VoiceLLMAgent(settings=test_settings, genai_client=g_mate, device_hub=hub, memory_store=store)
        res_mate = await agent_mate.generate_reply("Run shell command", speaker_role="teammate", speaker_name="Aman")
        assert "cannot execute" in res_mate.assistant_text.lower()
        mate_sys = g_mate.models.calls[0]["config"]["system_instruction"]
        assert "my-private-secret" not in mate_sys
        assert "team_deadline" in mate_sys

        # 3. GUEST voice: zero memory injected, blocks device/file tools, allows harmless get_current_time
        g_guest_block = _FakeGenAI(
            [
                SimpleNamespace(function_calls=[SimpleNamespace(name="open_application", args={"app_name": "chrome"})], text=None),
            ]
        )
        agent_guest = VoiceLLMAgent(settings=test_settings, genai_client=g_guest_block, device_hub=hub, memory_store=store)
        res_guest_block = await agent_guest.generate_reply("Open Chrome", speaker_role="guest", speaker_name="Guest")
        assert "guest mode" in res_guest_block.assistant_text.lower()
        guest_sys = g_guest_block.models.calls[0]["config"]["system_instruction"]
        assert "my-private-secret" not in guest_sys
        assert "team_deadline" not in guest_sys

        # Guest CAN ask harmless Q&A like time
        g_guest_time = _FakeGenAI(
            [
                SimpleNamespace(function_calls=[SimpleNamespace(name="get_current_time", args={})], text=None),
                SimpleNamespace(function_calls=[], text="It is 9 PM IST."),
            ]
        )
        agent_guest_ok = VoiceLLMAgent(settings=test_settings, genai_client=g_guest_time, device_hub=hub, memory_store=store)
        res_guest_ok = await agent_guest_ok.generate_reply("What time is it?", speaker_role="guest", speaker_name="Guest")
        assert res_guest_ok.error is None
        assert res_guest_ok.tool_calls[0]["ok"] is True
    finally:
        store.close()
