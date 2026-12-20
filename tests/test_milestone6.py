"""Milestone 6 tests: Wake-on-LAN packet formatting, /health endpoint, and lock-screen safety gating."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.device_hub import DeviceHub
from brain.llm import VoiceLLMAgent
from brain.memory import MemoryStore
from brain.server import create_app
from pc_agent.config import PCAgentSettings
from pc_agent.session import LOCK_ALLOWED_TOOLS, LOCKED_USER_MESSAGE
from pc_agent.tools import WindowsToolExecutor
from shared.protocol import ToolExecutionRequest, ToolExecutionResult
from shared.safety import ToolTier
from shared.wol import build_magic_packet, send_wake_packet


class _FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)

    def generate_content(self, **_kwargs):
        return self._responses.pop(0)


class _FakeGenAIClient:
    def __init__(self, responses):
        self.models = _FakeModels(responses)


class _RecordingHub(DeviceHub):
    def __init__(self) -> None:
        super().__init__()
        self.dispatched: list[str] = []

    async def dispatch_tool(self, *, target, tool_name, arguments, safety_level, confirmed, timeout_seconds=30):
        self.dispatched.append(tool_name)
        return ToolExecutionResult(
            request_id="mock",
            tool_name=tool_name,
            ok=True,
            output={"ok": True},
            device_id="pc",
        )


def test_wol_magic_packet_format_and_validation() -> None:
    mac = "AA:BB:CC:DD:EE:FF"
    packet = build_magic_packet(mac)
    assert len(packet) == 102
    assert packet[:6] == b"\xff" * 6
    assert packet[6:] == bytes.fromhex("AABBCCDDEEFF") * 16

    # Hyphenated MAC produces identical packet
    assert build_magic_packet("aa-bb-cc-dd-ee-ff") == packet

    with pytest.raises(ValueError, match="Invalid MAC"):
        build_magic_packet("NOT-A-MAC")


def test_send_wake_packet_uses_udp_broadcast_socket() -> None:
    sent = {}

    class _DummySock:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def setsockopt(self, level, opt, val):
            sent["broadcast"] = val

        def sendto(self, data, addr):
            sent["data"] = data
            sent["addr"] = addr
            return len(data)

    with patch("shared.wol.socket.socket", return_value=_DummySock()):
        info = send_wake_packet("11:22:33:44:55:66", "192.168.1.255", port=9)

    assert sent["broadcast"] == 1
    assert sent["addr"] == ("192.168.1.255", 9)
    assert len(sent["data"]) == 102
    assert info["bytes_sent"] == 102


def test_health_endpoint_responds_ok(test_settings: Settings) -> None:
    app = create_app(settings=test_settings)
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


async def test_lock_screen_blocks_gui_apps_browser_shell_but_allows_safe_info(test_settings: Settings) -> None:
    assert "get_current_time" in LOCK_ALLOWED_TOOLS
    assert "get_battery_and_cpu" in LOCK_ALLOWED_TOOLS
    assert "remember_fact" in LOCK_ALLOWED_TOOLS
    assert "open_application" not in LOCK_ALLOWED_TOOLS

    store = MemoryStore(test_settings.jarvis_db_path)
    hub = _RecordingHub()
    try:
        # 1. Locked: open_application, browser_open_url, gui_screenshot, run_powershell must be blocked
        for blocked_tool, args in (
            ("open_application", {"app_name": "chrome"}),
            ("browser_open_url", {"url": "https://example.com"}),
            ("gui_screenshot", {}),
            ("run_powershell", {"command": "Get-Date"}),
        ):
            gemini = _FakeGenAIClient(
                [SimpleNamespace(function_calls=[SimpleNamespace(name=blocked_tool, args=args)], text=None)]
            )
            agent = VoiceLLMAgent(
                settings=test_settings,
                genai_client=gemini,
                device_hub=hub,
                memory_store=store,
                is_locked_fn=lambda: True,
            )
            res = await agent.generate_reply(f"Run {blocked_tool}", session_id="s-lock")
            assert res.assistant_text == LOCKED_USER_MESSAGE
            assert res.error == LOCKED_USER_MESSAGE
            assert hub.dispatched == []

        # 2. Locked: get_current_time & remember_fact & get_battery_and_cpu still succeed
        time_gemini = _FakeGenAIClient(
            [
                SimpleNamespace(function_calls=[SimpleNamespace(name="get_current_time", args={})], text=None),
                SimpleNamespace(function_calls=[], text="It is 9 PM IST."),
            ]
        )
        agent_time = VoiceLLMAgent(
            settings=test_settings,
            genai_client=time_gemini,
            device_hub=hub,
            memory_store=store,
            is_locked_fn=lambda: True,
        )
        time_res = await agent_time.generate_reply("What time is it?", session_id="s-lock")
        assert time_res.error is None
        assert time_res.tool_calls[0]["ok"] is True

        bat_gemini = _FakeGenAIClient(
            [
                SimpleNamespace(function_calls=[SimpleNamespace(name="get_battery_and_cpu", args={})], text=None),
                SimpleNamespace(function_calls=[], text="Battery status fetched."),
            ]
        )
        agent_bat = VoiceLLMAgent(
            settings=test_settings,
            genai_client=bat_gemini,
            device_hub=hub,
            memory_store=store,
            is_locked_fn=lambda: True,
        )
        bat_res = await agent_bat.generate_reply("Battery status?", session_id="s-lock")
        assert bat_res.error is None
        assert "get_battery_and_cpu" in hub.dispatched
    finally:
        store.close()


def test_pc_executor_blocks_tools_when_windows_locked() -> None:
    executor = WindowsToolExecutor(PCAgentSettings(JARVIS_PC_DEVICE_ID="pc"), is_locked_fn=lambda: True)
    res = executor.execute(
        ToolExecutionRequest(
            tool_name="open_application",
            arguments={"app_name": "notepad"},
            safety_level=ToolTier.SAFE,
            confirmed=False,
        )
    )
    assert res.ok is False
    assert res.error == LOCKED_USER_MESSAGE


def test_wake_triggers_and_guide_exist() -> None:
    root = Path(__file__).resolve().parent.parent
    assert (root / "docs/wake_setup.md").is_file()
    fw_main = (root / "wristband_firmware/src/main.cpp").read_text(encoding="utf-8")
    assert "wake_laptop()" in fw_main
    assert "isDoublePress" in fw_main
    android_main = (root / "android_agent/app/src/main/java/com/jarvis/agent/MainActivity.kt").read_text(encoding="utf-8")
    assert "wake_laptop(" in android_main
    assert "PC Online." in android_main
