"""Milestone 27 tests: self-learning Skills Library, approval gating, prompt injection, and tool safety."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.llm import ALL_VOICE_TOOL_SPECS, TEAMMATE_VOICE_ALLOWED_TOOLS, VoiceLLMAgent
from brain.server import create_app
from brain.skills_manager import SkillsManager
from shared.safety import ToolTier


class _CapturingModels:
    def __init__(self) -> None:
        self.last_system_instruction: str = ""

    def generate_content(self, **kwargs):
        self.last_system_instruction = str((kwargs.get("config") or {}).get("system_instruction", ""))
        return SimpleNamespace(function_calls=[], text="Done using skill.")


class _CapturingGenAIClient:
    def __init__(self) -> None:
        self.models = _CapturingModels()


def test_skill_tool_tiers() -> None:
    assert ALL_VOICE_TOOL_SPECS["draft_new_skill"].safety_level == ToolTier.CONFIRM_REQUIRED
    assert ALL_VOICE_TOOL_SPECS["list_skills"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["delete_skill"].safety_level == ToolTier.CONFIRM_REQUIRED
    assert "list_skills" in TEAMMATE_VOICE_ALLOWED_TOOLS
    assert "draft_new_skill" not in TEAMMATE_VOICE_ALLOWED_TOOLS
    assert "delete_skill" not in TEAMMATE_VOICE_ALLOWED_TOOLS


def test_unapproved_skill_ignored_until_approved(tmp_path: Path) -> None:
    sm = SkillsManager(
        skills_dir=tmp_path / "skills",
        registered_tools=ALL_VOICE_TOOL_SPECS.keys(),
        tool_tiers={k: v.safety_level for k, v in ALL_VOICE_TOOL_SPECS.items()},
    )
    drafted = sm.draft_new_skill(
        name="Lab Check",
        description="Read serial port and sensor readings.",
        steps_markdown="1. Call list_serial_ports.\n2. Call get_sensor_readings.",
        scope="team",
        trigger_phrases=["run lab check", "lab routine"],
        allowed_tools=["list_serial_ports", "get_sensor_readings"],
    )
    assert drafted["approved"] is False
    # Ignored in active index, list_skills(), and prompt matching until approved
    assert sm.active_index == {}
    assert sm.list_skills(scope="team") == []
    assert sm.match_skills("Please run lab check") == []

    # Approve -> immediately loaded and matched
    approved = sm.set_approved("Lab Check", True)
    assert approved["approved"] is True
    assert len(sm.list_skills(scope="team")) == 1
    assert len(sm.match_skills("Please run lab check")) == 1


@pytest.mark.asyncio
async def test_approved_skill_injected_into_llm_prompt_and_respects_scope(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    sm = SkillsManager(
        skills_dir=tmp_path / "skills",
        registered_tools=ALL_VOICE_TOOL_SPECS.keys(),
        tool_tiers={k: v.safety_level for k, v in ALL_VOICE_TOOL_SPECS.items()},
    )
    sm.draft_new_skill(
        name="Safe Cleanup",
        description="Check files before deleting.",
        steps_markdown="1. List shared files.\n2. Ask before deleting anything.",
        scope="personal",
        trigger_phrases=["cleanup routine"],
        allowed_tools=["list_shared_files", "delete_file"],
    )
    sm.set_approved("Safe Cleanup", True)

    fake_client = _CapturingGenAIClient()
    agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_client, skills_manager=sm)

    # Host gets personal skill injected WITH explicit CONFIRM_REQUIRED warning on delete_file
    await agent.generate_reply("Run my cleanup routine", speaker_role="host")
    assert "Skill: Safe Cleanup" in fake_client.models.last_system_instruction
    assert "delete_file [CONFIRM_REQUIRED" in fake_client.models.last_system_instruction

    # Teammate NEVER sees personal skills
    await agent.generate_reply("Run my cleanup routine", speaker_role="teammate", speaker_name="Aman")
    assert "Skill: Safe Cleanup" not in fake_client.models.last_system_instruction


def test_skills_reject_unregistered_and_blocked_shell_tools(tmp_path: Path) -> None:
    sm = SkillsManager(
        skills_dir=tmp_path / "skills",
        registered_tools=ALL_VOICE_TOOL_SPECS.keys(),
        tool_tiers={k: v.safety_level for k, v in ALL_VOICE_TOOL_SPECS.items()},
    )
    with pytest.raises(ValueError, match="blocked raw shell tool"):
        sm.draft_new_skill(
            name="Bad Shell Skill",
            description="Should fail.",
            steps_markdown="1. Run shell.",
            allowed_tools=["run_powershell"],
        )
    with pytest.raises(ValueError, match="unregistered tool"):
        sm.draft_new_skill(
            name="Fake Tool Skill",
            description="Should fail.",
            steps_markdown="1. Call imaginary tool.",
            allowed_tools=["hack_nasa_mainframe"],
        )


def test_dashboard_skills_approve_toggle_and_delete(tmp_path: Path, test_settings: Settings) -> None:
    sm = SkillsManager(
        skills_dir=tmp_path / "skills",
        registered_tools=ALL_VOICE_TOOL_SPECS.keys(),
        tool_tiers={k: v.safety_level for k, v in ALL_VOICE_TOOL_SPECS.items()},
    )
    sm.draft_new_skill(
        name="Demo Warmup",
        description="Check time and connected devices.",
        steps_markdown="1. Call get_current_time.\n2. Call list_connected_devices.",
        scope="team",
        allowed_tools=["get_current_time", "list_connected_devices"],
    )
    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test"}),
        skills_manager=sm,
    )
    with TestClient(app) as client:
        assert "Skills Library" in client.get("/dashboard").text
        s0 = client.get("/api/dashboard/skills").json()["skills"]
        assert len(s0) == 1 and s0[0]["approved"] is False

        # Approve
        a = client.post("/api/dashboard/skills/demo_warmup/approve").json()
        assert a["approved"] is True

        # Toggle off
        t = client.post("/api/dashboard/skills/demo_warmup/toggle", json={"approved": False}).json()
        assert t["approved"] is False

        # Delete
        d = client.delete("/api/dashboard/skills/demo_warmup").json()
        assert d["deleted"] == "demo_warmup"
        assert client.get("/api/dashboard/skills").json()["skills"] == []
