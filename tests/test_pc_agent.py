"""Tests for Windows PC agent safety checks, wake word, WAV packing, and real PowerShell execution."""

from __future__ import annotations

import io
import wave
from pathlib import Path

from pc_agent.audio_io import pcm16_to_wav_bytes
from pc_agent.config import PCAgentSettings
from pc_agent.safety import verify_local_execution_allowed
from pc_agent.tools import WindowsToolExecutor
from pc_agent.wake_word import WakeWordMatcher
from shared.protocol import ToolExecutionRequest
from shared.safety import SafetyLevel


def test_wake_word_matcher_and_strip() -> None:
    matcher = WakeWordMatcher("jarvis")
    assert matcher.matches("Jarvis, open Chrome") is True
    assert matcher.matches("Hey open Chrome") is False
    assert matcher.strip_wake_word("Jarvis, open Chrome") == "open Chrome"


def test_pcm16_to_wav_bytes_produces_valid_wav() -> None:
    pcm = b"\x00\x00" * 1600
    wav_bytes = pcm16_to_wav_bytes(pcm, sample_rate=16000, channels=1)
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 16000
        assert wf.getsampwidth() == 2
        assert wf.getnframes() == 1600


def test_pc_local_safety_blocks_unconfirmed_destructive_commands() -> None:
    allowed, err = verify_local_execution_allowed(
        "pc_run_powershell",
        {"command": "Remove-Item C:\\temp\\secret.txt -Force"},
        safety_level=SafetyLevel.SAFE,
        confirmed=False,
    )
    assert allowed is False
    assert "file_deletion" in (err or "")

    allowed_ok, _ = verify_local_execution_allowed(
        "pc_delete_file",
        {"path": "C:\\temp\\secret.txt"},
        safety_level=SafetyLevel.CONFIRM_REQUIRED,
        confirmed=True,
    )
    assert allowed_ok is True


def test_pc_executor_runs_real_safe_powershell_and_real_delete(tmp_path: Path) -> None:
    cfg = PCAgentSettings(JARVIS_PC_DEVICE_ID="pc-pytest")
    executor = WindowsToolExecutor(cfg)

    ps_req = ToolExecutionRequest(
        tool_name="pc_run_powershell",
        arguments={"command": "Write-Output 'jarvis-ok'"},
        safety_level=SafetyLevel.SAFE,
        confirmed=False,
    )
    ps_res = executor.execute(ps_req)
    assert ps_res.ok is True
    assert ps_res.output["stdout"] == "jarvis-ok"

    # Unconfirmed delete must be blocked and leave file intact
    target_file = tmp_path / "keep_me.txt"
    target_file.write_text("hello", encoding="utf-8")
    blocked_req = ToolExecutionRequest(
        tool_name="pc_delete_file",
        arguments={"path": str(target_file)},
        safety_level=SafetyLevel.CONFIRM_REQUIRED,
        confirmed=False,
    )
    blocked_res = executor.execute(blocked_req)
    assert blocked_res.ok is False
    assert target_file.exists()

    # Confirmed delete performs real deletion
    confirmed_req = ToolExecutionRequest(
        tool_name="pc_delete_file",
        arguments={"path": str(target_file)},
        safety_level=SafetyLevel.CONFIRM_REQUIRED,
        confirmed=True,
    )
    del_res = executor.execute(confirmed_req)
    assert del_res.ok is True
    assert not target_file.exists()
