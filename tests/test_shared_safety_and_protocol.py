"""Tests for shared protocol schemas and SafetyGate rules."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from brain.tools_registry import build_default_tool_specs, create_default_safety_gate
from shared.protocol import DeviceInfo, DeviceType, MessageType, WSFrame
from shared.safety import SafetyLevel, ToolSpec, is_destructive_shell_command


def test_every_registered_tool_has_valid_safety_tag() -> None:
    specs = build_default_tool_specs()
    assert len(specs) >= 20
    for spec in specs.values():
        assert spec.safety_level in {SafetyLevel.SAFE, SafetyLevel.CONFIRM_REQUIRED}


def test_destructive_tool_names_cannot_be_marked_safe() -> None:
    for bad_name in ("pc_delete_notes", "android_upi_payment", "send_email_now", "send_whatsapp_msg"):
        with pytest.raises(ValidationError):
            ToolSpec(
                name=bad_name,
                description="Must fail validation if marked SAFE.",
                target="pc",
                safety_level=SafetyLevel.SAFE,
            )


def test_safety_gate_dynamic_powershell_classification() -> None:
    gate = create_default_safety_gate()

    safe_decision = gate.evaluate("pc_run_powershell", {"command": "Get-Date"})
    assert safe_decision.safety_level == SafetyLevel.SAFE
    assert safe_decision.requires_confirmation is False

    for dangerous in (
        "Remove-Item C:\\temp\\foo.txt -Force",
        "rm -rf ./data",
        "Stop-Process -Name chrome",
        "Restart-Computer",
        "Send-MailMessage -To a@b.com -Subject Hi",
        "Format-Volume -DriveLetter D",
    ):
        assert is_destructive_shell_command(dangerous), dangerous
        decision = gate.evaluate("pc_run_powershell", {"command": dangerous})
        assert decision.safety_level == SafetyLevel.CONFIRM_REQUIRED
        assert decision.requires_confirmation is True


def test_safety_gate_blocks_payment_urls_and_unknown_tools() -> None:
    gate = create_default_safety_gate()
    pay_dec = gate.evaluate("pc_open_url", {"url": "upi://pay?pa=test@upi&am=500"})
    assert pay_dec.requires_confirmation is True

    unknown_dec = gate.evaluate("mystery_tool", {})
    assert unknown_dec.requires_confirmation is True
    assert "unknown_tool" in unknown_dec.risk_tags


def test_ws_frame_roundtrip() -> None:
    info = DeviceInfo(device_id="pc-1", device_type=DeviceType.PC, hostname="WORKSTATION")
    frame = WSFrame(type=MessageType.REGISTER, payload=info.model_dump(mode="json"))
    parsed = WSFrame.model_validate_json(frame.model_dump_json())
    assert parsed.type == MessageType.REGISTER
    assert parsed.payload["device_id"] == "pc-1"
