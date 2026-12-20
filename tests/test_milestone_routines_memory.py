"""Tests for Teachable Routines and Nightly Self-Cleaning Memory."""

from __future__ import annotations

import json
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.memory import MemoryStore
from brain.memory_maintenance import MemoryMaintenance
from brain.routines import RoutineManager, try_parse_routine_command
from brain.server import create_app
from brain.tools_registry import create_default_safety_gate


def _write_seed_scenes(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "scenes": {
                    "study_mode": {
                        "description": "Existing scene",
                        "steps": [{"tool": "set_volume", "arguments": {"level": 20}, "target": "pc"}],
                    }
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def test_routine_crud_persists_in_scenes_json(tmp_path: Path) -> None:
    scenes_file = tmp_path / "scenes.json"
    _write_seed_scenes(scenes_file)

    mgr = RoutineManager(scenes_path=scenes_file)
    assert any(r["key"] == "study_mode" for r in mgr.list_routines())

    created = mgr.create_routine(
        "Start Project Mode",
        [
            {"tool": "open_application", "arguments": {"app_name": "vscode"}, "target": "pc"},
            {"tool": "focus_set_mode", "arguments": {"mode": "deep_focus", "enabled": True}, "target": "brain"},
            {"tool": "memory_recall_facts", "arguments": {"query": "project deadlines"}, "target": "brain"},
            {"tool": "play_chime", "arguments": {"sound": "ready"}, "target": "pc"},
        ],
        description="Open editor, enable focus, check deadlines, play chime.",
    )
    assert created["key"] == "start_project_mode"
    assert created["step_count"] == 4

    # Reload from disk to verify persistence and existing scene preservation
    mgr2 = RoutineManager(scenes_path=scenes_file)
    keys = {r["key"] for r in mgr2.list_routines()}
    assert "study_mode" in keys
    assert "start_project_mode" in keys

    # Update
    updated = mgr2.update_routine(
        "Start Project Mode",
        description="Updated description",
        steps=[{"tool": "play_chime", "arguments": {"sound": "ready"}, "target": "pc"}],
    )
    assert updated["description"] == "Updated description"
    assert updated["step_count"] == 1

    # Delete
    assert mgr2.delete_routine("Start Project Mode") is True
    assert mgr2.get_routine("start_project_mode") is None
    assert mgr2.delete_routine("Start Project Mode") is False


def test_try_parse_routine_commands() -> None:
    cmd_list = try_parse_routine_command("list routines")
    assert cmd_list == {"action": "list"}

    cmd_create = try_parse_routine_command(
        "Create routine Start Project Mode: open vscode, enable focus rules, search project deadlines, play ready chime"
    )
    assert cmd_create is not None
    assert cmd_create["action"] == "create"
    assert cmd_create["name"] == "Start Project Mode"
    assert [s["tool"] for s in cmd_create["steps"]] == [
        "open_application",
        "focus_set_mode",
        "memory_recall_facts",
        "play_chime",
    ]

    cmd_run = try_parse_routine_command("run routine Start Project Mode")
    assert cmd_run == {"action": "run", "name": "Start Project Mode"}

    cmd_del = try_parse_routine_command("delete routine Start Project Mode")
    assert cmd_del == {"action": "delete", "name": "Start Project Mode"}


@pytest.mark.asyncio
async def test_routine_pauses_on_confirm_required_step(tmp_path: Path) -> None:
    scenes_file = tmp_path / "scenes.json"
    _write_seed_scenes(scenes_file)
    mgr = RoutineManager(scenes_path=scenes_file)
    gate = create_default_safety_gate()

    mgr.create_routine(
        "Risky Cleanup",
        [
            {"tool": "memory_recall_facts", "arguments": {"query": "temp"}, "target": "brain"},
            {"tool": "pc_delete_file", "arguments": {"path": "C:/tmp/old.log"}, "target": "pc"},
            {"tool": "memory_recall_facts", "arguments": {"query": "done"}, "target": "brain"},
        ],
    )

    executed: list[str] = []

    async def fake_exec(tool: str, args: dict[str, Any]) -> dict[str, Any]:
        executed.append(tool)
        return {"ok": True, "output": {"tool": tool, "args": args}}

    # Step 1 runs; Step 2 (CONFIRM_REQUIRED) must PAUSE without executing!
    res = await mgr.run_routine("Risky Cleanup", safety_gate=gate, execute_step=fake_exec)
    assert res["ok"] is False
    assert res["paused"] is True
    assert res["confirmation_required"] is True
    assert res["pending_step"]["tool"] == "pc_delete_file"
    assert executed == ["memory_recall_facts"]

    pause_id = res["pause_id"]
    assert pause_id

    # Deny -> risky step is NOT executed
    denied = await mgr.resume_routine(pause_id, approved=False, safety_gate=gate, execute_step=fake_exec)
    assert denied["cancelled"] is True
    assert executed == ["memory_recall_facts"]

    # Run again and approve -> executes risky step and completes remaining step
    executed.clear()
    res2 = await mgr.run_routine("Risky Cleanup", safety_gate=gate, execute_step=fake_exec)
    assert res2["confirmation_required"] is True
    approved = await mgr.resume_routine(res2["pause_id"], approved=True, safety_gate=gate, execute_step=fake_exec)
    assert approved["ok"] is True
    assert approved["confirmation_required"] is False
    assert executed == ["memory_recall_facts", "pc_delete_file", "memory_recall_facts"]


def test_memory_cleanup_backs_up_merges_duplicates_preserves_pinned_and_logs(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis_memory.db"
    backup_dir = tmp_path / "backups"
    log_path = tmp_path / "memory_cleanup.log"

    mem = MemoryStore(db_path)
    try:
        # Duplicate facts (one pinned, one regular) -> regular duplicate merged/removed, pinned kept
        mem.save_fact("editor_pref", "Use VS Code for Python projects.", category="general", pinned=True)
        mem.save_fact("editor_duplicate", "use vs code for python projects!", category="general", pinned=False)

        # Two regular duplicates -> keep one, remove one
        mem.save_fact("coffee_old", "Prefers black coffee", category="general", pinned=False)
        mem.save_fact("coffee_new", "Prefers black coffee.", category="general", pinned=False)

        # Outdated facts: one pinned (must stay), one regular (must be removed)
        mem.save_fact("old_temp_note", "Temporary cache note", category="temp", pinned=False)
        mem.save_fact("old_pinned_fact", "User allergy: peanuts", category="general", pinned=True)
        mem.save_fact("old_core_fact", "Primary name is Vrushabh", category="core", pinned=False)

        # Backdate those three rows in SQLite to 120 days ago
        old_iso = (datetime.now(timezone.utc) - timedelta(days=120)).isoformat()
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                "UPDATE facts SET updated_at = ? WHERE key IN ('old_temp_note', 'old_pinned_fact', 'old_core_fact')",
                (old_iso,),
            )

        maint = MemoryMaintenance(
            mem,
            db_path=db_path,
            backup_dir=backup_dir,
            log_path=log_path,
            stale_days=90,
            dismiss_threshold=3,
        )

        # Track repeated dismissals of a proactive reminder
        fb1 = maint.track_reminder_dismissal("rem_stretch", "Stretch break")
        assert fb1["priority_level"] == "normal"
        maint.track_reminder_dismissal("rem_stretch", "Stretch break")
        fb3 = maint.track_reminder_dismissal("rem_stretch", "Stretch break")
        assert fb3["priority_level"] == "low"
        assert fb3["priority_offset"] == -1

        report = maint.run_cleanup(manual=True, create_backup=True)
        assert report["ok"] is True
        assert report["duplicates_merged"] == 2
        assert report["outdated_removed"] == 1
        assert report["pinned_preserved"] >= 3

        # Backup ZIP created before cleanup using backup_manager
        bpath = Path(report["backup"]["backup_path"])
        assert bpath.is_file()
        with zipfile.ZipFile(bpath, "r") as zf:
            assert "jarvis_memory.db" in zf.namelist()

        # Verify pinned/core/kept facts survived and duplicates/stale were removed
        assert mem.get_fact("editor_pref") is not None
        assert mem.get_fact("editor_duplicate") is None
        assert mem.get_fact("old_pinned_fact") is not None
        assert mem.get_fact("old_core_fact") is not None
        assert mem.get_fact("old_temp_note") is None

        # Reminder feedback included in cleanup report
        assert any(r["reminder_key"] == "rem_stretch" and r["priority_level"] == "low" for r in report["reminders_lowered"])

        # Summary log written
        assert log_path.is_file()
        lines = [ln for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(lines) == 1
        entry = json.loads(lines[0])
        assert entry["duplicates_merged"] == 2
        assert entry["outdated_removed"] == 1

        # Daily idle tick respects busy state & runs at most once per day
        busy_maint = MemoryMaintenance(
            mem,
            db_path=db_path,
            backup_dir=backup_dir,
            log_path=log_path,
            is_idle_fn=lambda: False,
        )
        assert busy_maint.tick() is None

        idle_maint = MemoryMaintenance(
            mem,
            db_path=db_path,
            backup_dir=backup_dir,
            log_path=log_path,
            is_idle_fn=lambda: True,
        )
        first = idle_maint.tick()
        assert first is not None and first["ok"] is True
        assert idle_maint.tick() is None  # already ran today
    finally:
        mem.close()


def test_dashboard_api_routines_and_memory_cleanup(tmp_path: Path) -> None:
    db_path = tmp_path / "api_test.db"
    scenes_file = tmp_path / "scenes.json"
    _write_seed_scenes(scenes_file)

    cfg = Settings(
        jarvis_host="test",
        jarvis_db_path=str(db_path),
        jarvis_auth_token="",
    )
    app = create_app(
        settings=cfg,
        routine_manager=RoutineManager(scenes_path=scenes_file),
    )

    with TestClient(app) as client:
        # 1. Create & list routine via REST
        r_create = client.post(
            "/api/dashboard/routines",
            json={
                "name": "Morning Focus",
                "description": "Quick focus routine",
                "steps": [
                    {"tool": "memory_recall_facts", "arguments": {"query": "deadline"}, "target": "brain"},
                    {"tool": "play_chime", "arguments": {"sound": "ready"}, "target": "pc"},
                ],
            },
        )
        assert r_create.status_code == 200
        assert r_create.json()["routine"]["key"] == "morning_focus"

        r_list = client.get("/api/dashboard/routines")
        assert r_list.status_code == 200
        assert any(r["key"] == "morning_focus" for r in r_list.json()["routines"])

        # 2. Run routine via REST
        r_run = client.post("/api/dashboard/routines/morning_focus/run")
        assert r_run.status_code == 200
        assert r_run.json()["ok"] is True

        # 3. Chat command routing for routines
        r_chat = client.post("/api/dashboard/command", json={"text": "list routines"})
        assert r_chat.status_code == 200
        assert "Morning Focus" in r_chat.json()["assistant_text"]

        # 4. Pin memory & run manual cleanup
        assert client.post("/api/dashboard/memories", json={"key": "k1", "value": "Same value"}).status_code == 200
        assert client.post("/api/dashboard/memories", json={"key": "k2", "value": "same value"}).status_code == 200
        assert client.post("/api/dashboard/memories/k1/pin", json={"pinned": True}).status_code == 200

        r_clean = client.post("/api/dashboard/memories/cleanup")
        assert r_clean.status_code == 200
        body = r_clean.json()
        assert body["ok"] is True
        assert body["duplicates_merged"] == 1
        assert app.state.memory.get_fact("k1") is not None
        assert app.state.memory.get_fact("k2") is None

        # 5. Reminder dismissal feedback
        for _ in range(3):
            rd = client.post("/api/dashboard/reminders/daily_water/dismiss", json={"title": "Drink water"})
            assert rd.status_code == 200
        assert rd.json()["feedback"]["priority_level"] == "low"
