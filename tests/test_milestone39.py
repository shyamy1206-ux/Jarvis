"""Milestone 39 tests: LangGraph SQLite time-travel checkpoints, replay, fork, and strict receipt safety."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.llm import ALL_VOICE_TOOL_SPECS, VoiceLLMAgent
from brain.server import create_app
from brain.time_travel import (
    StepExecutionContext,
    TimeTravelWorkflowEngine,
    WorkflowState,
)
from shared.safety import ToolTier


def test_time_travel_tool_specs_are_safe() -> None:
    assert "list_workflow_checkpoints" in ALL_VOICE_TOOL_SPECS
    assert "fork_workflow_from_step" in ALL_VOICE_TOOL_SPECS
    assert ALL_VOICE_TOOL_SPECS["list_workflow_checkpoints"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["fork_workflow_from_step"].safety_level == ToolTier.SAFE


def test_four_step_workflow_persists_checkpoints_to_sqlite_and_lists_history(tmp_path: Path) -> None:
    db_file = tmp_path / "tt_persist.db"
    engine = TimeTravelWorkflowEngine(db_file)
    res = engine.start_workflow("Design low-power ESP32 sensor node", thread_id="esp32-proj")

    assert res["ok"] is True
    assert res["thread_id"] == "esp32-proj"
    assert res["status"] == "completed"
    assert res["state"]["executed_steps"] == ["plan", "research", "draft", "verify"]
    assert res["head_checkpoint_id"]

    # Verify durable LangGraph get_state_history returns checkpoints for every node.
    raw_history = engine.get_state_history("esp32-proj")
    assert len(raw_history) >= 5
    next_nodes = {tuple(h.next or ()) for h in raw_history}
    assert ("plan",) in next_nodes
    assert ("research",) in next_nodes
    assert ("draft",) in next_nodes
    assert ("verify",) in next_nodes
    assert () in next_nodes
    engine.close()

    # Re-open a brand-new engine pointing at the same SQLite file to verify durability.
    reopened = TimeTravelWorkflowEngine(db_file)
    timeline = reopened.list_workflow_checkpoints("esp32-proj")
    assert timeline["ok"] is True
    assert [s["step_name"] for s in timeline["steps"]] == ["plan", "research", "draft", "verify"]
    assert all(s["checkpoint_id"] for s in timeline["steps"])
    assert all(s["status"] == "completed" for s in timeline["steps"])
    assert len(reopened.get_state_history("esp32-proj")) == len(raw_history)
    reopened.close()


def test_fork_from_step2_preserves_original_branch_without_rerunning_step1(tmp_path: Path) -> None:
    db_file = tmp_path / "tt_fork.db"
    call_log: list[str] = []

    def plan_fn(state: WorkflowState) -> dict[str, Any]:
        call_log.append("plan")
        return {"plan": f"PLAN({state['goal']})"}

    def research_fn(state: WorkflowState) -> dict[str, Any]:
        call_log.append("research")
        corrections = state.get("corrections") or []
        assumption = corrections[-1]["text"] if corrections else "Wi-Fi"
        return {"research": f"RESEARCH({state['plan']} | {assumption})"}

    def draft_fn(state: WorkflowState) -> dict[str, Any]:
        call_log.append("draft")
        return {"draft": f"DRAFT({state['research']})"}

    def verify_fn(state: WorkflowState) -> dict[str, Any]:
        call_log.append("verify")
        return {"verify": f"VERIFIED({state['draft']})", "status": "completed"}

    engine = TimeTravelWorkflowEngine(
        db_file,
        plan_fn=plan_fn,
        research_fn=research_fn,
        draft_fn=draft_fn,
        verify_fn=verify_fn,
    )

    run1 = engine.start_workflow("IoT telemetry", thread_id="fork-demo")
    assert run1["ok"] is True
    assert call_log == ["plan", "research", "draft", "verify"]
    assert "Wi-Fi" in run1["state"]["research"]

    # Fork from step 2 (Research) with changed assumption ("BLE 5.0").
    call_log.clear()
    fork_res = engine.fork_workflow_from_step("fork-demo", 2, "BLE 5.0")

    assert fork_res["ok"] is True
    assert fork_res["branch_label"] == "fork-1"
    assert fork_res["reused_steps"] == ["plan"]
    assert fork_res["rerun_steps"] == ["research", "draft", "verify"]
    # Step 1 (plan) MUST NOT re-run!
    assert call_log == ["research", "draft", "verify"]
    assert "plan" not in call_log

    # New branch reflects the updated assumption from step 2 onward.
    assert "BLE 5.0" in fork_res["new_result"]["research"]
    assert "BLE 5.0" in fork_res["new_result"]["draft"]
    assert "BLE 5.0" in fork_res["new_result"]["verify"]

    # Original branch remains completely intact for comparison!
    assert "Wi-Fi" in fork_res["original_result"]["research"]
    assert "Wi-Fi" in fork_res["original_result"]["verify"]
    assert "research" in fork_res["diff"]
    assert "draft" in fork_res["diff"]
    assert "verify" in fork_res["diff"]
    assert "plan" not in fork_res["diff"]

    timeline = engine.list_workflow_checkpoints("fork-demo")
    assert len(timeline["branches"]) == 2
    branch_map = {b["branch_label"]: b for b in timeline["branches"]}
    assert "Wi-Fi" in branch_map["main"]["state"]["research"]
    assert "BLE 5.0" in branch_map["fork-1"]["state"]["research"]
    engine.close()


def test_replay_past_confirm_required_tool_requires_fresh_approval_and_never_runs_twice(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "tt_safety.db"
    side_effect_calls: list[dict[str, Any]] = []
    plan_calls = 0

    def plan_fn(state: WorkflowState) -> dict[str, Any]:
        nonlocal plan_calls
        plan_calls += 1
        return {"plan": f"Plan for {state['goal']}"}

    def research_fn(state: WorkflowState) -> dict[str, Any]:
        return {"research": "Summary ready"}

    def draft_fn(state: WorkflowState, ctx: StepExecutionContext) -> dict[str, Any]:
        args = {"to": "team@example.com", "subject": "Status Update"}
        res = ctx.run_side_effect(
            "pc_send_email",
            args,
            lambda: side_effect_calls.append(dict(args)) or {"sent": True},
        )
        return {
            "draft": f"Email sent={res.get('executed')}",
            "side_effect_results": [res],
        }

    def verify_fn(state: WorkflowState) -> dict[str, Any]:
        return {"verify": f"Check({state['draft']})", "status": "completed"}

    engine = TimeTravelWorkflowEngine(
        db_file,
        plan_fn=plan_fn,
        research_fn=research_fn,
        draft_fn=draft_fn,
        verify_fn=verify_fn,
    )

    # 1. Initial run hits CONFIRM_REQUIRED side-effect tool in step 3 (draft) and pauses.
    run1 = engine.start_workflow("Send weekly report", thread_id="email-wf")
    assert run1["confirmation_required"] is True
    assert run1["status"] == "confirmation_required"
    assert plan_calls == 1
    assert len(side_effect_calls) == 0

    first_receipt_id = run1["pending_approval"]["receipt_id"]
    assert run1["pending_approval"]["safety_level"] == "CONFIRM_REQUIRED"
    assert run1["pending_approval"]["tool_name"] == "pc_send_email"

    # Approval receipt MUST NOT live inside LangGraph's rewindable state.
    assert first_receipt_id not in str(run1["state"])
    assert "approved" not in run1["state"]

    # 2. User approves the first receipt -> side effect executes EXACTLY ONCE.
    resumed = engine.resolve_approval_and_resume("email-wf", first_receipt_id, approved=True)
    assert resumed["status"] == "completed"
    assert resumed["confirmation_required"] is False
    assert len(side_effect_calls) == 1
    assert engine.receipts.get_receipt(first_receipt_id)["status"] == "consumed"  # type: ignore[index]

    # 3. Attempting to reuse the already-consumed receipt is strictly rejected.
    with pytest.raises(PermissionError, match="already consumed"):
        engine.resolve_approval_and_resume("email-wf", first_receipt_id, approved=True)
    assert len(side_effect_calls) == 1

    # 4. Replay from step 3 (draft) checkpoint MUST ask for FRESH approval and NOT auto-execute!
    timeline = engine.list_workflow_checkpoints("email-wf")
    draft_step = next(s for s in timeline["steps"] if s["step_name"] == "draft")
    assert draft_step["checkpoint_id"]

    replayed = engine.replay_from_checkpoint("email-wf", draft_step["checkpoint_id"])
    assert replayed["confirmation_required"] is True
    assert replayed["status"] == "confirmation_required"
    assert replayed["reused_steps"] == ["plan", "research"]
    assert plan_calls == 1  # Earlier expensive step did NOT re-run!
    assert len(side_effect_calls) == 1  # Side effect did NOT execute a second time!

    second_receipt_id = replayed["pending_approval"]["receipt_id"]
    assert second_receipt_id != first_receipt_id
    assert engine.receipts.get_receipt(second_receipt_id)["status"] == "pending"  # type: ignore[index]

    # 5. Denying the fresh replay approval keeps side-effect count strictly at 1.
    denied = engine.resolve_approval_and_resume("email-wf", second_receipt_id, approved=False)
    assert denied["status"] == "cancelled"
    assert len(side_effect_calls) == 1
    assert engine.receipts.get_receipt(second_receipt_id)["status"] == "denied"  # type: ignore[index]
    engine.close()


@pytest.mark.asyncio
async def test_voice_tools_and_dashboard_timeline_endpoints(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    db_file = tmp_path / "tt_server.db"
    cfg = test_settings.model_copy(update={"jarvis_host": "test", "jarvis_db_path": str(db_file)})
    app = create_app(settings=cfg)

    with TestClient(app) as client:
        # Dashboard HTML contains the Timeline Branch view and Fork From Here controls.
        html_resp = client.get("/dashboard")
        assert html_resp.status_code == 200
        assert "Timeline Branch" in html_resp.text
        assert "Fork From Here" in html_resp.text

        # Start workflow via dashboard API.
        start_resp = client.post(
            "/api/dashboard/time-travel/start",
            json={"goal": "Prepare demo pitch", "thread_id": "pitch-1"},
        )
        assert start_resp.status_code == 200
        assert start_resp.json()["thread_id"] == "pitch-1"

        # Verify /api/dashboard/state exposes time_travel_threads.
        state_resp = client.get("/api/dashboard/state")
        assert state_resp.status_code == 200
        assert any(t["thread_id"] == "pitch-1" for t in state_resp.json()["time_travel_threads"])

        # Fork from step 2 via dashboard API.
        fork_resp = client.post(
            "/api/dashboard/time-travel/threads/pitch-1/fork",
            json={"step_number": 2, "correction_text": "Focus on battery life metrics"},
        )
        assert fork_resp.status_code == 200
        fork_data = fork_resp.json()
        assert fork_data["reused_steps"] == ["plan"]
        assert "battery life metrics" in fork_data["new_result"]["research"]

        # Exercise both SAFE voice tools directly through VoiceLLMAgent.execute_tool.
        agent: VoiceLLMAgent = app.state.voice_agent
        list_res = await agent.execute_tool("list_workflow_checkpoints", {"thread_id": "pitch-1"})
        assert list_res["ok"] is True
        assert list_res["safety_level"] == "SAFE"
        assert len(list_res["output"]["steps"]) == 4
        assert len(list_res["output"]["branches"]) == 2

        fork_tool_res = await agent.execute_tool(
            "fork_workflow_from_step",
            {"thread_id": "pitch-1", "step_number": 3, "correction_text": "Keep slides under 5 minutes"},
        )
        assert fork_tool_res["ok"] is True
        assert fork_tool_res["safety_level"] == "SAFE"
        assert fork_tool_res["output"]["branch_label"] == "fork-2"
        assert fork_tool_res["output"]["reused_steps"] == ["plan", "research"]
