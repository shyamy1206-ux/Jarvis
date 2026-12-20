"""Milestone 17 tests: non-blocking specialist workers, read-only safety, step limits, and cancellation."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from brain.knowledge_base import ProjectKnowledgeBase
from brain.llm import ALL_VOICE_TOOL_SPECS
from brain.memory import MemoryStore
from brain.workers import (
    BackgroundJobManager,
    WORKER_FORBIDDEN_TOOLS,
    assert_worker_tool_allowed,
)
from shared.safety import ToolTier


def test_worker_tools_are_safe_and_forbidden_tools_blocked() -> None:
    for name in ("start_background_job", "check_background_jobs", "cancel_background_job"):
        assert ALL_VOICE_TOOL_SPECS[name].safety_level == ToolTier.SAFE

    for bad in ("run_powershell", "delete_file", "gui_click", "gui_screenshot", "edit_file"):
        assert bad in WORKER_FORBIDDEN_TOOLS
        with pytest.raises(PermissionError, match="forbidden"):
            assert_worker_tool_allowed(bad)


async def test_start_slow_job_returns_immediately_and_cancels_cleanly(tmp_path: Path) -> None:
    shared = tmp_path / "JarvisShared"
    shared.mkdir()
    mgr = BackgroundJobManager(tmp_path / "jobs.db", shared_dir=shared, timeout_seconds=10.0)
    try:
        async def slow_runner(_goal: str) -> str:
            await asyncio.sleep(5.0)
            return "reports/never.md"

        t0 = time.perf_counter()
        started = mgr.start_background_job(
            "researcher",
            "Slow background research",
            owner_name="Vrush",
            custom_runner=slow_runner,
        )
        elapsed = time.perf_counter() - t0
        assert elapsed < 0.2, "start_background_job must return immediately without blocking"
        assert "Researcher" in started["reply"]
        job_id = started["job_id"]

        await asyncio.sleep(0.05)
        running = mgr.get_job(job_id)
        assert running is not None and running["status"] == "running"

        cancelled = await mgr.cancel_background_job(job_id)
        assert cancelled["ok"] is True
        assert cancelled["job"]["status"] == "failed"
        assert "cancelled" in cancelled["job"]["progress_note"].lower()
    finally:
        mgr.close()


async def test_code_reviewer_researcher_and_planner_are_read_only_and_scoped(tmp_path: Path) -> None:
    shared = tmp_path / "JarvisShared"
    shared.mkdir()
    src = shared / "sample.py"
    original_code = "def bad():\n    try:\n        return eval('1+1')\n    except:\n        return 0\n"
    src.write_text(original_code, encoding="utf-8")

    db_path = tmp_path / "workers.db"
    mem = MemoryStore(db_path)
    mem.remember_fact("wiring_doc", "Finish ESP32 diagram", category="task", scope="team", owner_name="Aman")
    kb = ProjectKnowledgeBase(db_path, embed_fn=lambda texts: [[1.0, 0.0] for _ in texts])
    kb.index_file("sample.py", shared_dir=shared, scope="team")

    notifications: list[dict] = []

    async def on_complete(evt: dict) -> None:
        notifications.append(evt)

    mgr = BackgroundJobManager(
        db_path,
        shared_dir=shared,
        knowledge_base=kb,
        memory_store=mem,
        on_complete=on_complete,
        is_paused_fn=lambda owner: owner == "MutedUser",
    )
    try:
        # 1. Code Reviewer writes report inside reports/ and NEVER edits sample.py
        rev = mgr.start_background_job("code_reviewer", "Review sample.py", owner_name="Vrush")
        await asyncio.sleep(0.15)
        rev_job = mgr.get_job(rev["job_id"])
        assert rev_job is not None and rev_job["status"] == "done"
        assert rev_job["result_path"].startswith("reports/")
        assert src.read_text(encoding="utf-8") == original_code  # Untouched!
        report_text = (shared / rev_job["result_path"]).read_text(encoding="utf-8")
        assert "eval()" in report_text
        assert "except:" in report_text

        # 2. Researcher compiles brief (muted user skips voice announcement)
        res = mgr.start_background_job("researcher", "Find eval usage", owner_name="MutedUser")
        await asyncio.sleep(0.15)
        res_job = mgr.get_job(res["job_id"])
        assert res_job is not None and res_job["status"] == "done"

        # 3. Project Planner turns team facts into checklist
        pln = mgr.start_background_job("project_planner", "Sprint checklist", owner_name="Vrush")
        await asyncio.sleep(0.15)
        pln_job = mgr.get_job(pln["job_id"])
        assert pln_job is not None and pln_job["status"] == "done"
        plan_text = (shared / pln_job["result_path"]).read_text(encoding="utf-8")
        assert "wiring_doc" in plan_text

        assert len(notifications) == 3
        by_owner = {n["job"]["owner_name"]: n["announce_voice"] for n in notifications}
        assert by_owner["Vrush"] is True
        assert by_owner["MutedUser"] is False
    finally:
        mgr.close()
        kb.close()
        mem.close()
