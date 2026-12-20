"""Milestone 12 tests: persistent reminders, morning briefings, and safe multi-step scenes."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from brain.briefing import run_morning_briefing
from brain.llm import ALL_VOICE_TOOL_SPECS, AUTOMATION_TOOL_SPECS
from brain.memory import MemoryStore
from brain.scenes import SceneRunner, load_scenes
from brain.scheduler import LOCAL_TZ, ReminderScheduler
from shared.safety import SafetyGate, ToolTier


def test_milestone12_tools_are_tagged_safe() -> None:
    for name in (
        "set_reminder",
        "list_reminders",
        "cancel_reminder",
        "run_morning_briefing",
        "run_scene",
    ):
        assert AUTOMATION_TOOL_SPECS[name].safety_level == ToolTier.SAFE


def test_reminder_persists_across_restart_and_fires_respecting_pause(tmp_path: Path) -> None:
    db_file = tmp_path / "reminders.db"
    s1 = ReminderScheduler(db_file)
    rem = s1.set_reminder(
        "Submit robotics report",
        "2026-12-20T09:00:00+05:30",
        target_device="main_laptop",
        scope="personal",
    )
    team_rem = s1.set_reminder(
        "Team standup",
        "2026-12-20T10:30:00+05:30",
        target_device="main_laptop",
        scope="team",
    )
    s1.close()

    # Simulate laptop restart by creating a brand new ReminderScheduler on same SQLite DB
    spoken: list[str] = []
    notified: list[str] = []
    paused_flag = {"paused": False}
    s2 = ReminderScheduler(
        db_file,
        on_fire_speak=lambda r: spoken.append(r["message"]),
        on_fire_notify=lambda r: notified.append(r["message"]),
        is_device_paused_fn=lambda _dev: paused_flag["paused"],
    )
    try:
        personal_list = s2.list_reminders(scope="personal")
        assert [r["reminder_id"] for r in personal_list] == [rem["reminder_id"]]
        team_list = s2.list_reminders(scope="team")
        assert [r["reminder_id"] for r in team_list] == [team_rem["reminder_id"]]

        # Active device -> fires via TTS
        fired_tts = s2.fire_reminder(rem["reminder_id"])
        assert fired_tts["delivered"] is True
        assert fired_tts["mode"] == "tts"
        assert spoken == ["Submit robotics report"]

        # Paused device -> fires via silent notification
        paused_flag["paused"] = True
        fired_notif = s2.fire_reminder(team_rem["reminder_id"])
        assert fired_notif["delivered"] is True
        assert fired_notif["mode"] == "notification"
        assert notified == ["Team standup"]

        # Cancel a third reminder
        r3 = s2.set_reminder("Water plants", "2026-12-20T18:00:00+05:30")
        assert s2.cancel_reminder(r3["reminder_id"]) is True
        assert s2.list_reminders(scope="personal") == []
    finally:
        s2.close()


def test_morning_briefing_summarizes_time_battery_reminders_and_team_tasks(tmp_path: Path) -> None:
    db = tmp_path / "brief.db"
    mem = MemoryStore(db)
    sched = ReminderScheduler(db)
    try:
        now = datetime(2026, 12, 20, 8, 30, tzinfo=LOCAL_TZ)
        sched.set_reminder("ESP32 solder check", "2026-12-20T11:00:00+05:30", scope="personal")
        mem.remember_fact("demo_slides", "Ready by 5 PM", category="task", scope="team", owner_name="Vrush")
        mem.remember_fact("private_pin", "9999", category="secret", scope="personal", owner_name="Vrush")

        en = run_morning_briefing(memory_store=mem, scheduler=sched, battery_percent=84, now=now, language="en")
        assert "8:30 AM" in en["spoken_text"]
        assert "84 percent" in en["spoken_text"]
        assert "ESP32 solder check" in en["spoken_text"]
        assert "demo slides" in en["spoken_text"]
        assert "9999" not in en["spoken_text"]
        assert "*" not in en["spoken_text"]

        mr = run_morning_briefing(memory_store=mem, scheduler=sched, battery_percent=84, now=now, language="mr")
        assert "सुप्रभात" in mr["spoken_text"]

        hi = run_morning_briefing(memory_store=mem, scheduler=sched, battery_percent=84, now=now, language="hi")
        assert "सुप्रभात" in hi["spoken_text"]
    finally:
        sched.close()
        mem.close()


async def test_scene_runs_safe_steps_and_reports_skipped_offline_steps() -> None:
    scenes_path = Path(__file__).resolve().parent.parent / "scenes.json"
    scenes = load_scenes(scenes_path)
    assert {"study_mode", "project_mode", "sleep_mode"}.issubset(scenes.keys())

    runner = SceneRunner(scenes=scenes)
    gate = SafetyGate(ALL_VOICE_TOOL_SPECS)

    async def mock_exec(tool_name: str, _args: dict):
        if tool_name == "tv_media_control":
            return {"ok": False, "error": "TV device is offline"}
        return {"ok": True, "output": {"ran": tool_name}}

    res = await runner.run_scene("study_mode", safety_gate=gate, execute_step=mock_exec)
    assert res["confirmation_required"] is False
    statuses = {s["tool"]: s["status"] for s in res["steps"]}
    assert statuses["set_volume"] == "succeeded"
    assert statuses["open_application"] == "succeeded"
    assert statuses["tv_media_control"] == "skipped"


async def test_scene_cannot_bypass_confirm_required_gate() -> None:
    sneaky_scenes = {
        "danger_scene": {
            "description": "Contains a destructive step that MUST pause.",
            "steps": [
                {"tool": "set_volume", "arguments": {"level": 20}},
                {"tool": "delete_file", "arguments": {"path": "C:\\temp\\important.txt"}},
            ],
        }
    }
    runner = SceneRunner(scenes=sneaky_scenes)
    gate = SafetyGate(ALL_VOICE_TOOL_SPECS)
    executed: list[str] = []

    async def mock_exec(tool_name: str, _args: dict):
        executed.append(tool_name)
        return {"ok": True, "output": {}}

    res = await runner.run_scene("danger_scene", safety_gate=gate, execute_step=mock_exec)
    assert res["confirmation_required"] is True
    assert res["pending_step"]["tool"] == "delete_file"
    assert executed == ["set_volume"]  # delete_file MUST NEVER have executed
