"""Milestone 32 tests: checkpointed Overnight Delegation runner, hard caps, verification, and controls."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from brain.briefing import run_morning_briefing
from brain.config import Settings
from brain.llm import ALL_VOICE_TOOL_SPECS, VoiceLLMAgent
from brain.overnight import (
    LOCAL_TZ,
    OvernightEngine,
    OvernightSandboxRunner,
    assert_overnight_tool_allowed,
    build_overnight_docker_command,
    verify_findings,
)
from brain.server import create_app
from shared.safety import ToolTier


def _make_plan(num_steps: int = 4) -> list[dict]:
    return [
        {
            "step": i,
            "title": f"Sub-step {i}",
            "tool": "read_shared_file_readonly" if i != 2 else "run_analysis_script",
            "description": f"Execute sub-step {i}",
            "verify_criteria": "Must cite real file from JARVIS_SHARED_DIR.",
            "target_files": ["sensor_data.csv"],
        }
        for i in range(1, num_steps + 1)
    ]


def test_overnight_tool_tiers_and_sandbox_policy(tmp_path: Path) -> None:
    assert ALL_VOICE_TOOL_SPECS["schedule_overnight_job"].safety_level == ToolTier.CONFIRM_REQUIRED
    assert ALL_VOICE_TOOL_SPECS["get_overnight_job_status"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["cancel_overnight_job"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["pause_overnight_job"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["resume_overnight_job"].safety_level == ToolTier.SAFE

    for forbidden in (
        "run_powershell",
        "web_search_summary",
        "pc_send_email",
        "android_send_whatsapp",
        "delete_file",
        "ask_teammate_agent",
    ):
        with pytest.raises(PermissionError):
            assert_overnight_tool_allowed(forbidden)

    cmd = build_overnight_docker_command(tmp_path / "shared", tmp_path / "work", cpus="1", memory="256m")
    assert "--network=none" in cmd
    assert "--read-only" in cmd
    assert "--cpus=1" in cmd
    assert "--memory=256m" in cmd
    assert any(part.endswith(":/shared:ro") for part in cmd)

    # AST fallback blocks shell/network imports
    runner = OvernightSandboxRunner(shared_dir=tmp_path / "shared", prefer_docker=False)
    blocked = runner.execute_python("import socket\nsocket.socket()", use_docker=False)
    assert blocked["ok"] is False and blocked["blocked"] is True


def test_checkpoint_persists_in_sqlite_and_resumes_after_mid_run_crash(tmp_path: Path) -> None:
    db_file = tmp_path / "overnight.db"
    shared_dir = tmp_path / "shared"
    shared_dir.mkdir(parents=True)
    data_file = shared_dir / "sensor_data.csv"
    data_file.write_text("reading\n10\n20\n30\n", encoding="utf-8")

    executed_before: list[int] = []

    def crash_on_step_3(_job: dict, step: dict, _sdir: Path) -> dict:
        snum = int(step["step"])
        executed_before.append(snum)
        if snum == 3:
            raise RuntimeError("Simulated mid-run crash!")
        return {
            "step": snum,
            "title": step["title"],
            "tool": step["tool"],
            "summary": f"Completed step {snum}",
            "claims": [{"text": f"Observed row data in step {snum}.", "citations": ["sensor_data.csv"]}],
            "calculations": [],
            "missing_data": [],
            "charts": [],
        }

    eng1 = OvernightEngine(
        db_file,
        shared_dir=shared_dir,
        prefer_docker=False,
        planner_fn=lambda _goal, _files: _make_plan(4),
        step_executor_fn=crash_on_step_3,
        now_fn=lambda: datetime(2026, 12, 20, 2, 0, tzinfo=LOCAL_TZ),
    )
    job = eng1.schedule_overnight_job("Analyze Overnight Sensor Data")
    jid = job["job_id"]
    with pytest.raises(RuntimeError, match="Simulated mid-run crash"):
        eng1.run_job(jid)

    # Verify checkpoint saved steps 1 and 2 before crashing on step 3
    mid = eng1.get_overnight_job_status(jid)
    assert mid["current_step"] == 2
    assert executed_before == [1, 2, 3]
    eng1.close()

    # Create brand-new engine instance pointing at same SQLite DB (simulated restart)
    executed_after: list[int] = []

    def succeed_step(_job: dict, step: dict, _sdir: Path) -> dict:
        snum = int(step["step"])
        executed_after.append(snum)
        return {
            "step": snum,
            "title": step["title"],
            "tool": step["tool"],
            "summary": f"Recovered step {snum}",
            "claims": [{"text": f"Verified metric in step {snum}.", "citations": ["sensor_data.csv"]}],
            "calculations": [{"label": "mean", "expression": "(10 + 20 + 30) / 3", "reported_value": 20.0}],
            "missing_data": [],
            "charts": [],
        }

    eng2 = OvernightEngine(
        db_file,
        shared_dir=shared_dir,
        prefer_docker=False,
        planner_fn=lambda _goal, _files: _make_plan(4),
        step_executor_fn=succeed_step,
        now_fn=lambda: datetime(2026, 12, 20, 3, 15, tzinfo=LOCAL_TZ),
    )
    try:
        resumed = eng2.resume_overnight_job(jid)
        assert resumed["ok"] is True
        assert resumed["status"] == "completed"
        assert resumed["current_step"] == 4
        # Steps 1 & 2 were NOT re-run; only 3 & 4 executed
        assert executed_after == [3, 4]
        assert resumed["output_report_path"] == "overnight_reports/2026-12-20_analyze-overnight-sensor-data.md"

        report_path = (shared_dir / resumed["output_report_path"]).resolve()
        assert report_path.is_file()
        assert report_path.parent == (shared_dir / "overnight_reports").resolve()

        # Verify 1-sentence summary queued into Milestone 12 Morning Briefing
        brief = run_morning_briefing(
            overnight_engine=eng2,
            now=datetime(2026, 12, 20, 8, 0, tzinfo=LOCAL_TZ),
            language="en",
        )
        assert brief["overnight_count"] == 1
        assert "Analyze Overnight Sensor Data" in brief["spoken_text"]
        assert "completed with 6 verified claims" in brief["spoken_text"]
        assert "overnight_reports/2026-12-20_analyze-overnight-sensor-data.md" in brief["overnight_reports"]

        # Delivered summary is not repeated on next briefing
        brief2 = run_morning_briefing(
            overnight_engine=eng2,
            now=datetime(2026, 12, 21, 8, 0, tzinfo=LOCAL_TZ),
            language="en",
        )
        assert brief2["overnight_count"] == 0
    finally:
        eng2.close()


def test_aborts_cleanly_on_max_steps_and_max_minutes(tmp_path: Path) -> None:
    db_file = tmp_path / "caps.db"
    shared_dir = tmp_path / "shared"
    shared_dir.mkdir(parents=True)

    # 1. max_steps cap (plan has 6 steps, cap is 2)
    eng_steps = OvernightEngine(
        db_file,
        shared_dir=shared_dir,
        max_steps=2,
        max_minutes=45,
        prefer_docker=False,
        planner_fn=lambda _goal, _files: _make_plan(6),
        step_executor_fn=lambda _j, s, _d: {
            "step": s["step"],
            "title": s["title"],
            "tool": s["tool"],
            "summary": "ok",
            "claims": [],
            "calculations": [],
            "missing_data": [],
            "charts": [],
        },
    )
    try:
        j1 = eng_steps.schedule_overnight_job("Long step job", max_steps=10)  # clamped to engine cap 2
        assert j1["max_steps"] == 2
        res1 = eng_steps.run_job(j1["job_id"])
        assert res1["status"] == "aborted_max_steps"
        assert res1["current_step"] == 2
        assert "max_steps" in res1["verification_notes"]
    finally:
        eng_steps.close()

    # 2. max_minutes cap (fake clock jumps past 10 minutes after step 1)
    fake_time = {"t": 0.0}

    def slow_step(_j: dict, s: dict, _d: Path) -> dict:
        fake_time["t"] += 601.0  # > 10 minutes
        return {
            "step": s["step"],
            "title": s["title"],
            "tool": s["tool"],
            "summary": "slow ok",
            "claims": [],
            "calculations": [],
            "missing_data": [],
            "charts": [],
        }

    eng_time = OvernightEngine(
        db_file,
        shared_dir=shared_dir,
        max_steps=15,
        max_minutes=10,
        prefer_docker=False,
        planner_fn=lambda _goal, _files: _make_plan(5),
        step_executor_fn=slow_step,
        clock_fn=lambda: fake_time["t"],
    )
    try:
        j2 = eng_time.schedule_overnight_job("Long time job", max_minutes=60)  # clamped to 10
        assert j2["max_minutes"] == 10
        res2 = eng_time.run_job(j2["job_id"])
        assert res2["status"] == "aborted_max_minutes"
        assert res2["current_step"] == 1
        assert "max_minutes" in res2["verification_notes"]
    finally:
        eng_time.close()


def test_self_verify_catches_uncited_and_unsupported_claims_and_writes_report(tmp_path: Path) -> None:
    shared_dir = tmp_path / "shared"
    shared_dir.mkdir(parents=True)
    (shared_dir / "battery_log.csv").write_text("voltage\n11.8\n12.0\n", encoding="utf-8")

    # Unit check on verify_findings directly
    step_outputs = [
        {
            "step": 1,
            "title": "Analyze battery",
            "tool": "run_analysis_script",
            "summary": "Checked battery CSV",
            "claims": [
                {"text": "Measured voltage entries exist in CSV.", "citations": ["battery_log.csv"]},
                {"text": "Revenue jumped 94% overnight without a source file.", "citations": []},
                {"text": "Peak current was 4.2A.", "citations": ["nonexistent_log.csv"]},
                {"text": "Ambient humidity sensor data was missing.", "citations": [], "is_missing_data": True},
            ],
            "calculations": [
                {"label": "bad_avg", "expression": "(11.8 + 12.0) / 2", "reported_value": 15.0},
            ],
            "missing_data": [],
            "charts": [],
        }
    ]
    ver = verify_findings(step_outputs, shared_dir)
    assert ver["passed"] is False
    reasons = {f["reason"] for f in ver["flagged_claims"]}
    assert "uncited_numeric_claim" in reasons
    assert "missing_cited_file" in reasons
    assert "calculation_mismatch" in reasons
    assert any("humidity" in m.lower() for m in ver["missing_data"])
    assert len(ver["verified_claims"]) == 1

    # End-to-end report generation strictly inside JARVIS_SHARED_DIR/overnight_reports/
    eng = OvernightEngine(
        tmp_path / "verify.db",
        shared_dir=shared_dir,
        prefer_docker=False,
        planner_fn=lambda _g, _f: _make_plan(3),
        step_executor_fn=lambda _j, s, _d: (
            step_outputs[0]
            if s["step"] == 1
            else {
                "step": s["step"],
                "title": s["title"],
                "tool": s["tool"],
                "summary": "ok",
                "claims": [],
                "calculations": [],
                "missing_data": [],
                "charts": [],
            }
        ),
        now_fn=lambda: datetime(2026, 12, 20, 4, 30, tzinfo=LOCAL_TZ),
    )
    try:
        job = eng.schedule_overnight_job("Battery Overnight Audit")
        done = eng.run_job(job["job_id"])
        assert done["status"] == "completed"
        assert "FLAGGED:" in done["verification_notes"]
        assert "uncited_numeric_claim" in done["verification_notes"]
        assert "missing_cited_file" in done["verification_notes"]

        report_rel = done["output_report_path"]
        assert report_rel.startswith("overnight_reports/")
        report_file = (shared_dir / report_rel).resolve()
        assert report_file.is_file()
        assert report_file.is_relative_to((shared_dir / "overnight_reports").resolve())
        content = report_file.read_text(encoding="utf-8")
        assert "Flagged / Uncited Claims" in content
        assert "Missing Data (No Values Invented)" in content
        assert "battery_log.csv" in content
    finally:
        eng.close()


def test_voice_confirmation_and_dashboard_controls_for_overnight_job(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    import asyncio

    shared_dir = tmp_path / "shared"
    shared_dir.mkdir(parents=True)
    (shared_dir / "metrics.csv").write_text("value\n5\n10\n15\n", encoding="utf-8")

    # Fake Gemini returning schedule_overnight_job on first call
    class _FakeModels:
        def generate_content(self, **_kwargs):
            return SimpleNamespace(
                function_calls=[
                    SimpleNamespace(
                        name="schedule_overnight_job",
                        args={"goal": "Check metrics overnight", "start_time_iso": "2099-01-01T02:00:00+05:30"},
                    )
                ],
                candidates=[],
                text="",
            )

    fake_client = SimpleNamespace(models=_FakeModels())
    cfg = test_settings.model_copy(
        update={
            "jarvis_host": "test",
            "jarvis_db_path": str(tmp_path / "srv.db"),
            "jarvis_shared_dir": str(shared_dir),
            "overnight_max_steps": 12,
            "overnight_max_minutes": 30,
        }
    )
    app = create_app(settings=cfg, genai_client=fake_client)
    with TestClient(app) as client:
        # Voice turn MUST pause for CONFIRM_REQUIRED showing planned scope & time limit
        agent: VoiceLLMAgent = app.state.voice_agent
        res = asyncio.run(agent.generate_reply("Schedule overnight check metrics", session_id="s1"))
        assert res.confirmation_required is True
        assert res.pending_confirmation is not None
        assert res.pending_confirmation["tool_name"] == "schedule_overnight_job"
        assert "12 steps" in res.assistant_text or "12 steps" in res.pending_confirmation["reason"]
        assert "30 minutes" in res.assistant_text or "30 minutes" in res.pending_confirmation["reason"]
        assert "no internet or shell" in res.assistant_text.lower()

        # Dashboard pause / cancel controls
        eng: OvernightEngine = app.state.overnight
        job = eng.schedule_overnight_job("Dashboard control test", start_time_iso="2099-01-01T02:00:00+05:30")
        jid = job["job_id"]

        listed = client.get("/api/dashboard/overnight").json()
        assert listed["max_steps"] == 12
        assert listed["max_minutes"] == 30
        assert any(j["job_id"] == jid for j in listed["jobs"])

        p = client.post(f"/api/dashboard/overnight/{jid}/pause")
        assert p.status_code == 200 and p.json()["status"] == "paused"

        c = client.post(f"/api/dashboard/overnight/{jid}/cancel")
        assert c.status_code == 200 and c.json()["status"] == "cancelled"

        st = client.get(f"/api/dashboard/overnight/{jid}").json()
        assert st["status"] == "cancelled"
