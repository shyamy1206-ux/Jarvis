"""Milestone 2 tests: Windows PC tools, ToolTier, ConfirmationManager TTL, and deny-list."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from brain.config import Settings
from brain.device_hub import DeviceHub
from brain.llm import ALL_VOICE_TOOL_SPECS, VoiceLLMAgent
from pc_agent.config import PCAgentSettings
from pc_agent.tools import WindowsToolExecutor, browser
from shared.protocol import DeviceInfo, DeviceType, ToolExecutionResult
from shared.safety import (
    ConfirmationManager,
    ToolTier,
    check_permanent_denylist,
    is_explicit_confirmation,
)


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)

    def generate_content(self, **_kwargs):
        return self._responses.pop(0)


class _FakeGenAIClient:
    def __init__(self, responses):
        self.models = _FakeModels(responses)


class _FakeDeviceHub(DeviceHub):
    """Records real dispatches made to device_id='pc' without requiring a live socket."""

    def __init__(self) -> None:
        super().__init__()
        self.dispatched: list[dict] = []

    async def dispatch_tool(
        self,
        *,
        target: str,
        tool_name: str,
        arguments: dict,
        safety_level,
        confirmed: bool,
        timeout_seconds: int = 30,
    ) -> ToolExecutionResult:
        self.dispatched.append(
            {
                "target": target,
                "tool_name": tool_name,
                "arguments": arguments,
                "safety_level": safety_level,
                "confirmed": confirmed,
            }
        )
        return ToolExecutionResult(
            request_id="mock-pc-req",
            tool_name=tool_name,
            ok=True,
            output={"executed": tool_name, "args": arguments},
            device_id="pc",
        )


def test_tool_tier_assignments_match_milestone2_spec() -> None:
    safe_tools = [
        "open_application",
        "list_running_apps",
        "get_battery_and_cpu",
        "set_volume",
        "media_control",
        "set_brightness",
        "browser_open_url",
        "browser_search",
        "browser_extract_text",
        "gui_screenshot",
    ]
    confirm_tools = [
        "run_powershell",
        "lock_or_shutdown",
        "delete_file",
        "gui_type_text",
        "gui_click",
    ]
    for name in safe_tools:
        assert ALL_VOICE_TOOL_SPECS[name].safety_level == ToolTier.SAFE
    for name in confirm_tools:
        assert ALL_VOICE_TOOL_SPECS[name].safety_level == ToolTier.CONFIRM_REQUIRED


def test_explicit_confirmation_tokens() -> None:
    for ok in ("yes", "Yes!", "confirm", "haan", "ho", "kar", "हाँ", "हो", "कर"):
        assert is_explicit_confirmation(ok) is True, ok
    for bad in ("no", "cancel", "maybe", "wait", "what is the time", "nahi", "nako", ""):
        assert is_explicit_confirmation(bad) is False, bad


def test_permanent_denylist_blocks_catastrophic_commands() -> None:
    for bad_cmd in (
        "Format-Volume -DriveLetter C",
        "diskpart",
        "reg delete HKLM\\SOFTWARE\\Microsoft",
        "Stop-Computer -Force",
        "Restart-Computer -Force",
        "shutdown /s /f /t 0",
    ):
        assert check_permanent_denylist(bad_cmd) is not None, bad_cmd
    assert check_permanent_denylist("Get-Date") is None


def test_pc_executor_enforces_denylist_even_when_confirmed(tmp_path: Path) -> None:
    from shared.protocol import ToolExecutionRequest

    executor = WindowsToolExecutor(PCAgentSettings(JARVIS_PC_DEVICE_ID="pc"))
    req = ToolExecutionRequest(
        tool_name="run_powershell",
        arguments={"command": "Format-Volume -DriveLetter D"},
        safety_level=ToolTier.CONFIRM_REQUIRED,
        confirmed=True,
    )
    res = executor.execute(req)
    assert res.ok is False
    assert "permanently blocked" in (res.error or "").lower()

    # Safe real PowerShell after confirmation works
    ok_req = ToolExecutionRequest(
        tool_name="run_powershell",
        arguments={"command": "Write-Output 'm2-ok'"},
        safety_level=ToolTier.CONFIRM_REQUIRED,
        confirmed=True,
    )
    ok_res = executor.execute(ok_req)
    assert ok_res.ok is True
    assert ok_res.output["stdout"] == "m2-ok"

    # Unconfirmed delete_file is blocked
    f = tmp_path / "important.txt"
    f.write_text("keep", encoding="utf-8")
    blocked_del = executor.execute(
        ToolExecutionRequest(
            tool_name="delete_file",
            arguments={"path": str(f)},
            safety_level=ToolTier.CONFIRM_REQUIRED,
            confirmed=False,
        )
    )
    assert blocked_del.ok is False
    assert f.exists()


async def test_safe_tool_runs_immediately_over_pc_hub(test_settings: Settings) -> None:
    hub = _FakeDeviceHub()
    fake_gemini = _FakeGenAIClient(
        [
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="open_application", args={"app_name": "chrome"})],
                text=None,
            ),
            SimpleNamespace(function_calls=[], text="Opened Chrome for you."),
        ]
    )
    agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_gemini, device_hub=hub)

    res = await agent.generate_reply("Open Chrome please", session_id="s-safe")
    assert res.confirmation_required is False
    assert len(hub.dispatched) == 1
    assert hub.dispatched[0]["target"] == "pc"
    assert hub.dispatched[0]["tool_name"] == "open_application"
    assert hub.dispatched[0]["confirmed"] is False
    assert res.assistant_text == "Opened Chrome for you."


@pytest.mark.parametrize(
    ("utterance", "confirm_word", "expected_lang"),
    [
        ("Delete C:\\temp\\old.log", "yes", "en"),
        ("Maza C:\\temp\\old.log file delete kar", "ho", "minglish"),
        ("C:\\temp\\old.log delete kardo", "haan", "hinglish"),
    ],
)
async def test_confirm_required_waits_for_explicit_confirmation(
    test_settings: Settings,
    utterance: str,
    confirm_word: str,
    expected_lang: str,
) -> None:
    hub = _FakeDeviceHub()
    fake_gemini = _FakeGenAIClient(
        [
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="delete_file", args={"path": "C:\\temp\\old.log"})],
                text=None,
            )
        ]
    )
    agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_gemini, device_hub=hub)

    first = await agent.generate_reply(utterance, session_id="s-confirm")
    assert first.confirmation_required is True
    assert first.pending_confirmation is not None
    assert first.detected_language.value == expected_lang
    # MUST NOT have executed before explicit confirmation
    assert hub.dispatched == []

    second = await agent.generate_reply(confirm_word, session_id="s-confirm")
    assert second.confirmation_required is False
    assert len(hub.dispatched) == 1
    assert hub.dispatched[0]["tool_name"] == "delete_file"
    assert hub.dispatched[0]["confirmed"] is True


async def test_expired_and_rejected_confirmations_discarded_cleanly(test_settings: Settings) -> None:
    clock = _FakeClock()
    manager = ConfirmationManager(ttl_seconds=60.0, clock=clock)
    hub = _FakeDeviceHub()

    # 1. Expired confirmation must never execute
    gemini_1 = _FakeGenAIClient(
        [
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="lock_or_shutdown", args={"action": "shutdown"})],
                text=None,
            )
        ]
    )
    agent = VoiceLLMAgent(
        settings=test_settings,
        genai_client=gemini_1,
        device_hub=hub,
        confirmation_manager=manager,
    )
    paused = await agent.generate_reply("Shutdown my PC", session_id="s-exp")
    assert paused.confirmation_required is True
    clock.advance(61.0)
    after_ttl = await agent.generate_reply("yes", session_id="s-exp")
    assert "expired" in after_ttl.assistant_text.lower()
    assert hub.dispatched == []
    assert manager.get_pending("s-exp") is None

    # 2. Rejected / non-explicit input must discard without executing
    agent._client = _FakeGenAIClient(
        [
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="gui_type_text", args={"text": "hello"})],
                text=None,
            )
        ]
    )
    paused2 = await agent.generate_reply("Type hello in notepad", session_id="s-rej")
    assert paused2.confirmation_required is True
    cancelled = await agent.generate_reply("wait maybe later", session_id="s-rej")
    assert "cancel" in cancelled.assistant_text.lower()
    assert hub.dispatched == []
    assert manager.get_pending("s-rej") is None


def test_browser_search_url_builder() -> None:
    assert "youtube.com/results?search_query=lofi+beats" in browser.build_search_url("lofi beats", engine="youtube")
    assert "google.com/search?q=Pune+weather" in browser.build_search_url("Pune weather", engine="google")


async def test_device_hub_prefers_exact_device_id_pc() -> None:
    hub = DeviceHub()
    dev = DeviceInfo(device_id="pc", device_type=DeviceType.PC)

    class _DummyWS:
        async def send_text(self, _text: str) -> None:
            pass

    await hub.register(dev, _DummyWS())  # type: ignore[arg-type]
    found = await hub._find_device("pc")  # noqa: SLF001
    assert found is not None
    assert found.info.device_id == "pc"
