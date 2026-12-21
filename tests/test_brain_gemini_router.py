"""Tests for Gemini 3.5 Flash Lite router, safety gate pausing, and verbal confirmation."""

from __future__ import annotations

import time
from types import SimpleNamespace

from brain.config import Settings
from brain.device_hub import DeviceHub
from brain.gemini_router import GeminiRouter
from brain.memory import MemoryStore
from brain.tools_registry import create_default_safety_gate
from shared.protocol import LanguageCode


class _FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)

    def generate_content(self, **_kwargs):
        return self._responses.pop(0)


class _FakeGenAIClient:
    def __init__(self, responses):
        self.models = _FakeModels(responses)


class _HangingModels:
    def generate_content(self, **_kwargs):
        time.sleep(2.0)
        return SimpleNamespace(function_calls=[], text="late")


class _HangingGenAIClient:
    models = _HangingModels()


async def test_router_answers_current_time_without_calling_gemini(test_settings: Settings) -> None:
    memory = MemoryStore(test_settings.jarvis_db_path)
    router = GeminiRouter(
        settings=test_settings,
        memory=memory,
        safety_gate=create_default_safety_gate(),
        device_hub=DeviceHub(),
    )
    try:
        result = await router.handle_command(text="What time is it?", session_id="s-time")
        assert result.status == "completed"
        assert result.error is None
        assert result.tool_calls[0]["tool_name"] == "get_current_time"
        assert "IST" in result.reply_text
    finally:
        memory.close()


async def test_router_times_out_a_hanging_gemini_call(test_settings: Settings) -> None:
    memory = MemoryStore(test_settings.jarvis_db_path)
    settings = test_settings.model_copy(update={"cloud_timeout_seconds": 1.0})
    router = GeminiRouter(
        settings=settings,
        memory=memory,
        safety_gate=create_default_safety_gate(),
        device_hub=DeviceHub(),
        genai_client=_HangingGenAIClient(),
    )
    started = time.perf_counter()
    try:
        result = await router.handle_command(text="Tell me something", session_id="s-timeout")
        elapsed = time.perf_counter() - started
        assert elapsed < 1.8
        assert result.status == "error"
        assert "timed out" in (result.error or "").lower()
    finally:
        memory.close()


async def test_router_executes_safe_brain_tool_and_strips_markdown(test_settings: Settings) -> None:
    memory = MemoryStore(test_settings.jarvis_db_path)
    fake_resp = SimpleNamespace(
        function_calls=[
            SimpleNamespace(name="memory_save_fact", args={"key": "city", "value": "Pune", "category": "profile"})
        ],
        text=None,
    )
    router = GeminiRouter(
        settings=test_settings,
        memory=memory,
        safety_gate=create_default_safety_gate(),
        device_hub=DeviceHub(),
        genai_client=_FakeGenAIClient([fake_resp]),
    )
    try:
        res = await router.handle_command(text="Mala majha city Pune save kar", session_id="s-mr")
        assert res.status == "completed"
        assert res.language == LanguageCode.MINGLISH
        assert memory.get_fact("city")["value"] == "Pune"
        assert "*" not in res.reply_text
    finally:
        memory.close()


async def test_router_pauses_confirm_required_and_resumes_on_verbal_decision(test_settings: Settings) -> None:
    memory = MemoryStore(test_settings.jarvis_db_path)
    memory.save_fact("temp_note", "old value")
    fake_resp = SimpleNamespace(
        function_calls=[SimpleNamespace(name="memory_delete_fact", args={"key": "temp_note"})],
        text=None,
    )
    router = GeminiRouter(
        settings=test_settings,
        memory=memory,
        safety_gate=create_default_safety_gate(),
        device_hub=DeviceHub(),
        genai_client=_FakeGenAIClient([fake_resp]),
    )
    try:
        paused = await router.handle_command(text="Delete temp_note", session_id="s-conf")
        assert paused.status == "confirmation_required"
        assert paused.pending_confirmation is not None
        # Fact MUST NOT be deleted before confirmation
        assert memory.get_fact("temp_note") is not None

        # Verbal approval executes the pending action
        approved = await router.handle_command(text="Yes proceed", session_id="s-conf")
        assert approved.status == "completed"
        assert memory.get_fact("temp_note") is None
    finally:
        memory.close()


async def test_router_never_fakes_offline_device_success(test_settings: Settings) -> None:
    memory = MemoryStore(test_settings.jarvis_db_path)
    fake_resp = SimpleNamespace(
        function_calls=[SimpleNamespace(name="android_open_app", args={"app": "youtube"})],
        text=None,
    )
    router = GeminiRouter(
        settings=test_settings,
        memory=memory,
        safety_gate=create_default_safety_gate(),
        device_hub=DeviceHub(),
        genai_client=_FakeGenAIClient([fake_resp]),
    )
    try:
        res = await router.handle_command(text="Open YouTube on my phone", session_id="s-offline")
        assert res.status == "error"
        assert "connected" in (res.error or "").lower()
    finally:
        memory.close()
