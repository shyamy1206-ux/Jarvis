"""Tests for Multi-Step Task Planner ("Whole Job Mode")."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.llm import VoiceLLMAgent
from brain.planner import (
    MAX_PLAN_STEPS,
    TaskPlanner,
    parse_plan_json,
    should_use_planner,
)
from brain.resilience import MAX_TOOL_STEPS_PER_REQUEST
from brain.server import create_app
from shared.safety import SafetyGate, ToolSpec, ToolTier


def _make_safety_gate() -> SafetyGate:
    return SafetyGate(
        {
            "get_current_time": ToolSpec(
                name="get_current_time",
                description="Time",
                target="brain",
                safety_level=ToolTier.SAFE,
            ),
            "web_search_summary": ToolSpec(
                name="web_search_summary",
                description="Search",
                target="brain",
                safety_level=ToolTier.SAFE,
            ),
            "pc_read_file": ToolSpec(
                name="pc_read_file",
                description="Read file",
                target="pc",
                safety_level=ToolTier.SAFE,
            ),
            "pc_list_files": ToolSpec(
                name="pc_list_files",
                description="List files",
                target="pc",
                safety_level=ToolTier.SAFE,
            ),
            "search_project_knowledge": ToolSpec(
                name="search_project_knowledge",
                description="Search project KB",
                target="brain",
                safety_level=ToolTier.SAFE,
            ),
            "recall_facts": ToolSpec(
                name="recall_facts",
                description="Recall facts",
                target="brain",
                safety_level=ToolTier.SAFE,
            ),
            "pc_delete_file": ToolSpec(
                name="pc_delete_file",
                description="Delete file",
                target="pc",
                safety_level=ToolTier.CONFIRM_REQUIRED,
            ),
        }
    )


def test_should_use_planner_detection() -> None:
    assert should_use_planner("Plan and do: check time, search Python, and verify notes") is True
    assert should_use_planner("Whole job: read report.txt and then summarize it") is True
    assert should_use_planner("Open VS Code and then search project deadlines") is True
    assert should_use_planner("What time is it?") is False
    assert should_use_planner("Open Chrome") is False
    assert should_use_planner("Set volume to 50") is False


def test_max_six_step_safety_ceiling() -> None:
    assert MAX_PLAN_STEPS == MAX_TOOL_STEPS_PER_REQUEST == 6
    eight_steps = {
        "steps": [
            {"title": f"Step {i}", "tool": "get_current_time", "arguments": {}}
            for i in range(1, 9)
        ]
    }
    steps, capped, original = parse_plan_json(json.dumps(eight_steps))
    assert capped is True
    assert original == 8
    assert len(steps) == 6
    assert [s.index for s in steps] == [1, 2, 3, 4, 5, 6]


@pytest.mark.asyncio
async def test_three_step_plan_execution_and_live_stream() -> None:
    events: list[dict[str, Any]] = []
    planner = TaskPlanner(on_update=lambda p: events.append(p))
    gate = _make_safety_gate()

    plan = planner.create_plan_from_steps(
        "Plan and do: check time, search FastAPI, and summarize",
        [
            {"title": "Check current time", "tool": "get_current_time", "arguments": {}},
            {"title": "Search FastAPI", "tool": "web_search_summary", "arguments": {"query": "FastAPI"}},
            {"title": "Recall project notes", "tool": "recall_facts", "arguments": {"query": "FastAPI"}},
        ],
    )

    executed: list[str] = []

    async def fake_exec(tool: str, args: dict[str, Any], *, confirmed: bool = False) -> dict[str, Any]:
        executed.append(tool)
        if tool == "get_current_time":
            return {"ok": True, "output": {"ist_time": "08:00 PM"}, "error": None}
        if tool == "web_search_summary":
            return {
                "ok": True,
                "output": {"summary": "FastAPI is a modern web framework.", "source_url": "https://fastapi.tiangolo.com"},
                "error": None,
            }
        return {"ok": True, "output": {"summary": "Project uses FastAPI 0.115"}, "error": None}

    result = await planner.execute_plan(
        plan,
        safety_gate=gate,
        execute_step=fake_exec,
        verify_fn=lambda p: f"Verified all {p.completed_count()} steps completed.",
    )

    assert result.status == "completed"
    assert executed == ["get_current_time", "web_search_summary", "recall_facts"]
    assert all(s.status == "Done" for s in result.steps)
    assert "https://fastapi.tiangolo.com" in result.sources
    assert "Verified all 3 steps completed." in result.summary
    assert "Sources:" in result.summary

    # Verify live status stream saw Running -> Done transitions
    step1_statuses = [e["steps"][0]["status"] for e in events]
    assert "Running" in step1_statuses
    assert "Done" in step1_statuses


@pytest.mark.asyncio
async def test_one_step_failure_recovery_missing_file_and_double_fail() -> None:
    planner = TaskPlanner(available_tools={"pc_read_file", "pc_list_files", "search_project_knowledge", "web_search_summary"})
    gate = _make_safety_gate()

    plan = planner.create_plan_from_steps(
        "Read notes and check web",
        [
            {"title": "Read missing notes", "tool": "pc_read_file", "arguments": {"path": "notes.txt"}},
            {"title": "Temporary timeout step", "tool": "web_search_summary", "arguments": {"query": "ESP32"}},
            {"title": "Unrecoverable step", "tool": "get_current_time", "arguments": {}},
        ],
    )

    calls: list[str] = []

    async def fake_exec(tool: str, args: dict[str, Any], *, confirmed: bool = False) -> dict[str, Any]:
        calls.append(tool)
        if tool == "pc_read_file":
            return {"ok": False, "output": None, "error": "FileNotFoundError: notes.txt not found"}
        if tool == "pc_list_files":
            return {"ok": True, "output": {"summary": "Found notes_v2.txt", "source": "notes_v2.txt"}, "error": None}
        if tool == "web_search_summary":
            # Fail once with timeout, succeed on single retry
            if calls.count("web_search_summary") == 1:
                return {"ok": False, "output": None, "error": "Request timed out"}
            return {"ok": True, "output": {"summary": "ESP32 datasheet ok"}, "error": None}
        return {"ok": False, "output": None, "error": "Timeout every time"}

    res = await planner.execute_plan(plan, safety_gate=gate, execute_step=fake_exec)

    assert res.status == "completed"
    # Step 1 recovered via missing-file fallback (pc_list_files)
    assert res.steps[0].status == "Recovered"
    assert res.steps[0].fallback_used is True
    assert res.steps[0].fallback_tool == "pc_list_files"
    # Step 2 recovered via single retry on timeout
    assert res.steps[1].status == "Recovered"
    assert res.steps[1].fallback_used is True
    assert calls.count("web_search_summary") == 2
    # Step 3 failed after at most 1 retry (2 total calls max)
    assert res.steps[2].status == "Failed"
    assert res.steps[2].fallback_used is True
    assert calls.count("get_current_time") == 2


@pytest.mark.asyncio
async def test_mid_plan_cancellation_stops_remaining_steps() -> None:
    planner = TaskPlanner()
    gate = _make_safety_gate()

    plan = planner.create_plan_from_steps(
        "Three step job to cancel",
        [
            {"title": "Step one", "tool": "get_current_time", "arguments": {}},
            {"title": "Step two", "tool": "web_search_summary", "arguments": {"query": "hello"}},
            {"title": "Step three", "tool": "recall_facts", "arguments": {"query": "world"}},
        ],
    )

    ran: list[str] = []

    async def fake_exec(tool: str, args: dict[str, Any], *, confirmed: bool = False) -> dict[str, Any]:
        ran.append(tool)
        if len(ran) == 1:
            await planner.cancel_plan(plan.plan_id)
        return {"ok": True, "output": {"summary": "ok"}, "error": None}

    res = await planner.execute_plan(plan, safety_gate=gate, execute_step=fake_exec)

    assert res.status == "cancelled"
    assert ran == ["get_current_time"]
    assert res.steps[0].status == "Done"
    assert res.steps[1].status == "Cancelled"
    assert res.steps[2].status == "Cancelled"


@pytest.mark.asyncio
async def test_confirm_required_step_pauses_and_resumes_on_approval() -> None:
    planner = TaskPlanner()
    gate = _make_safety_gate()

    plan = planner.create_plan_from_steps(
        "Check time, delete temp, recall notes",
        [
            {"title": "Check time", "tool": "get_current_time", "arguments": {}},
            {"title": "Delete temp file", "tool": "pc_delete_file", "arguments": {"path": "temp.log"}},
            {"title": "Recall notes", "tool": "recall_facts", "arguments": {"query": "cleanup"}},
        ],
    )

    ran: list[tuple[str, bool]] = []

    async def fake_exec(tool: str, args: dict[str, Any], *, confirmed: bool = False) -> dict[str, Any]:
        ran.append((tool, confirmed))
        return {"ok": True, "output": {"summary": f"ran {tool}"}, "error": None}

    paused = await planner.execute_plan(plan, safety_gate=gate, execute_step=fake_exec)
    assert paused.status == "waiting_for_approval"
    assert paused.active_approval_id is not None
    assert paused.steps[0].status == "Done"
    assert paused.steps[1].status == "Waiting for Approval"
    assert paused.steps[2].status == "Pending"
    assert ran == [("get_current_time", False)]

    resumed = await planner.resume_plan(
        paused.active_approval_id,
        approved=True,
        safety_gate=gate,
        execute_step=fake_exec,
    )
    assert resumed is not None
    assert resumed.status == "completed"
    assert all(s.status == "Done" for s in resumed.steps)
    assert ran == [
        ("get_current_time", False),
        ("pc_delete_file", True),
        ("recall_facts", False),
    ]


@pytest.mark.asyncio
async def test_voice_agent_routes_plan_and_do_through_planner() -> None:
    responses = [
        SimpleNamespace(
            text=json.dumps(
                {
                    "steps": [
                        {"title": "Get current time", "tool": "get_current_time", "arguments": {}},
                        {"title": "Get UTC again", "tool": "get_current_time", "arguments": {}},
                    ]
                }
            )
        ),
        SimpleNamespace(text="Both time checks succeeded and match your request."),
    ]
    call_idx = {"i": 0}

    def fake_generate_content(**kwargs: Any) -> Any:
        resp = responses[call_idx["i"]]
        call_idx["i"] += 1
        return resp

    fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate_content))
    agent = VoiceLLMAgent(
        settings=Settings(gemini_api_key="test-key", gemini_store_interactions=False),
        genai_client=fake_client,
    )

    res = await agent.generate_reply("Plan and do: check the time twice and confirm it")
    assert res.plan is not None
    assert res.plan["status"] == "completed"
    assert res.plan["completed_steps"] == 2
    assert "Both time checks succeeded" in res.assistant_text


def test_dashboard_planner_api_and_cancel(tmp_path: Path) -> None:
    cfg = Settings(
        jarvis_db_path=str(tmp_path / "jarvis.db"),
        jarvis_shared_dir=str(tmp_path / "shared"),
        jarvis_auth_token="",
        gemini_api_key="",
        hass_mock=True,
        mqtt_mock=True,
        radar_mock=True,
    )
    app = create_app(settings=cfg)
    client = TestClient(app)

    # Dashboard HTML contains compact checklist card and Cancel Plan button
    html = client.get("/dashboard").text
    assert 'id="plannerCard"' in html
    assert 'id="cancelPlanBtn"' in html
    assert "Cancel Plan" in html

    # Planner API works cleanly even when idle
    state = client.get("/api/dashboard/planner").json()
    assert state["active_plan"] is None
    assert state["plans"] == []

    cancel_idle = client.post("/api/dashboard/planner/cancel").json()
    assert cancel_idle["ok"] is False
