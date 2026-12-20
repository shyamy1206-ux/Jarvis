"""Milestone 4 tests: wake-word VAD, SQLite persistent memory, prompt injection, and Ollama fallback."""

from __future__ import annotations

import io
import json
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

import httpx

from brain.config import Settings
from brain.llm import MEMORY_TOOL_SPECS, VoiceLLMAgent
from brain.memory import MemoryStore
from brain.offline import OFFLINE_SAFE_TOOLS, OfflineOllamaFallback
from pc_agent.wakeword import SilenceVADAccumulator, compute_pcm16_rms
from shared.safety import ToolTier


class _RecordingModels:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _FakeGenAIClient:
    def __init__(self, responses):
        self.models = _RecordingModels(responses)


def test_memory_crud_and_relevance_ranking(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "jarvis_memory.db")
    try:
        saved = store.remember_fact("project_root", "d:\\Jarvis\\jarvis", "path")
        assert saved["key"] == "project_root"
        store.remember_fact("favorite_music", "lofi beats", "preference")
        store.remember_fact("mom_phone", "+91-9000000000", "contact")

        assert len(store.recall_facts("jarvis")) == 1
        assert store.recall_facts("jarvis")[0]["value"] == "d:\\Jarvis\\jarvis"

        relevant = store.get_relevant_facts("Where is my Jarvis project path?", limit=2)
        assert relevant[0]["key"] == "project_root"

        prompt_block = store.format_memories_for_prompt("Jarvis project")
        assert "Known user memory:" in prompt_block
        assert "project_root" in prompt_block

        assert store.forget_fact("favorite_music") is True
        assert store.get_fact("favorite_music") is None
        assert store.forget_fact("nonexistent") is False
    finally:
        store.close()


async def test_memory_tools_and_automatic_prompt_injection(test_settings: Settings) -> None:
    assert MEMORY_TOOL_SPECS["remember_fact"].safety_level == ToolTier.SAFE
    assert MEMORY_TOOL_SPECS["recall_facts"].safety_level == ToolTier.SAFE
    assert MEMORY_TOOL_SPECS["forget_fact"].safety_level == ToolTier.CONFIRM_REQUIRED

    store = MemoryStore(test_settings.jarvis_db_path)
    try:
        store.remember_fact("editor", "VS Code", "preference")
        fake_gemini = _FakeGenAIClient(
            [
                SimpleNamespace(
                    function_calls=[
                        SimpleNamespace(
                            name="remember_fact",
                            args={"key": "city", "value": "Pune", "category": "preference"},
                        )
                    ],
                    text=None,
                ),
                SimpleNamespace(function_calls=[], text="Saved Pune as your city."),
                SimpleNamespace(
                    function_calls=[SimpleNamespace(name="forget_fact", args={"key": "editor"})],
                    text=None,
                ),
            ]
        )
        agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_gemini, memory_store=store)

        res1 = await agent.generate_reply("Remember my city is Pune", session_id="s-mem")
        assert res1.error is None
        assert store.get_fact("city")["value"] == "Pune"
        # Stored fact 'editor: VS Code' MUST be injected automatically in system_instruction
        first_sys = fake_gemini.models.calls[0]["config"]["system_instruction"]
        assert "Known user memory:" in first_sys
        assert "VS Code" in first_sys

        # forget_fact MUST pause for confirmation and keep the fact intact until confirmed
        paused = await agent.generate_reply("Forget my editor", session_id="s-mem")
        assert paused.confirmation_required is True
        assert store.get_fact("editor") is not None

        confirmed = await agent.generate_reply("yes", session_id="s-mem")
        assert confirmed.confirmation_required is False
        assert store.get_fact("editor") is None
    finally:
        store.close()


async def test_automatic_offline_fallback_on_gemini_connection_error(test_settings: Settings, caplog) -> None:
    captured = {}

    def ollama_handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "reply": "Offline mode: checking time now.",
                            "tool_name": "get_current_time",
                            "arguments": {},
                        }
                    )
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ollama_handler)) as http_client:
        fallback = OfflineOllamaFallback(test_settings, http_client=http_client)
        fake_gemini = _FakeGenAIClient([ConnectionError("Network unreachable")])
        agent = VoiceLLMAgent(
            settings=test_settings,
            genai_client=fake_gemini,
            offline_fallback=fallback,
        )
        res = await agent.generate_reply("What time is it?", session_id="s-off")

    assert res.offline_mode is True
    assert captured["url"].endswith("/api/chat")
    assert captured["body"]["model"] == test_settings.ollama_model
    assert len(res.tool_calls) == 1
    assert res.tool_calls[0]["name"] == "get_current_time"
    assert res.tool_calls[0]["ok"] is True
    assert "offline mode" in caplog.text.lower()


async def test_offline_fallback_blocks_confirm_required_tools(test_settings: Settings) -> None:
    assert "delete_file" not in OFFLINE_SAFE_TOOLS

    def ollama_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "reply": "Deleting file",
                            "tool_name": "delete_file",
                            "arguments": {"path": "C:\\temp\\a.txt"},
                        }
                    )
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ollama_handler)) as http_client:
        fallback = OfflineOllamaFallback(test_settings, http_client=http_client)
        fake_gemini = _FakeGenAIClient([ConnectionError("DNS resolution failed")])
        agent = VoiceLLMAgent(
            settings=test_settings,
            genai_client=fake_gemini,
            offline_fallback=fallback,
        )
        res = await agent.generate_reply("Delete file a.txt", session_id="s-off-block")

    assert res.offline_mode is True
    assert res.tool_calls == []
    assert "blocked" in (res.error or "").lower()


def test_vad_accumulator_stops_after_silence_and_builds_wav() -> None:
    sample_rate = 16000
    chunk_samples = 1600  # 0.1s per chunk
    loud_chunk = struct.pack(f"<{chunk_samples}h", *([4000] * chunk_samples))
    silent_chunk = struct.pack(f"<{chunk_samples}h", *([0] * chunk_samples))

    assert compute_pcm16_rms(loud_chunk) > 500
    assert compute_pcm16_rms(silent_chunk) == 0

    vad = SilenceVADAccumulator(sample_rate=sample_rate, silence_seconds=1.2, rms_threshold=500.0)
    # Initial silence before speech should NOT stop early
    assert vad.feed(silent_chunk) is False
    assert vad.speech_detected is False
    # Speech starts
    assert vad.feed(loud_chunk) is False
    assert vad.speech_detected is True
    # Feed 1.1s of silence (still recording)
    for _ in range(11):
        assert vad.feed(silent_chunk) is False
    # 1.2s chunk triggers automatic stop
    assert vad.feed(silent_chunk) is True

    wav_bytes = vad.to_wav_bytes()
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getframerate() == 16000
        assert wf.getnchannels() == 1
        assert wf.getnframes() > 0
