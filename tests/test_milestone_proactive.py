"""Tests for the 4-decision Proactive Briefing & Alert Engine."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from brain.app_settings import AppSettingsStore
from brain.config import Settings
from brain.memory import MemoryStore
from brain.proactive import (
    DIGEST,
    MAX_DIGEST_BULLETS,
    MAX_SPOKEN_SENTENCES,
    QUIET_DRAFT,
    SILENT,
    URGENT_NUDGE,
    ProactiveEngine,
    ProactiveItem,
    evaluate_quiet_hours,
)
from brain.scheduler import LOCAL_TZ, ReminderScheduler
from brain.server import create_app


def _write_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def test_four_decision_levels(tmp_path: Path) -> None:
    """Verify SILENT, DIGEST, URGENT_NUDGE, and QUIET_DRAFT routing."""
    notif_rules = _write_json(
        tmp_path / "notification_rules.json",
        {
            "vip_contacts": ["HOD"],
            "project_keywords": ["emergency", "server down"],
            "urgent_rules": ["exam cancelled"],
            "muted_apps": ["Instagram"],
        },
    )
    focus_rules = _write_json(tmp_path / "focus_rules.json", {"rules": {}})

    now = datetime(2026, 12, 20, 8, 30, tzinfo=LOCAL_TZ)
    alerts: list[dict] = []
    spoken_log: list[str] = []

    engine = ProactiveEngine(
        notification_rules_path=notif_rules,
        focus_rules_path=focus_rules,
        dnd_enabled=False,
        on_urgent_alert=alerts.append,
        on_speak=lambda text, _br: spoken_log.append(text),
    )

    items = [
        # 1. SILENT (unchanged)
        ProactiveItem(item_id="s1", source="memory", title="Old Note", summary="Same as yesterday", changed=False),
        # 1b. SILENT (muted app)
        ProactiveItem(
            item_id="s2",
            source="notification",
            title="Instagram: reel",
            summary="Someone liked a post",
            metadata={"app_name": "Instagram"},
        ),
        # 2. DIGEST
        ProactiveItem(item_id="d1", source="task", title="Lab Report Status", summary="Section 2 drafted"),
        # 3a. URGENT_NUDGE (deadline within 2 hours)
        ProactiveItem(
            item_id="u1",
            source="reminder",
            title="Submit Hardware Spec",
            summary="Final PDF upload",
            due_at=(now + timedelta(minutes=75)).isoformat(),
        ),
        # 3b. URGENT_NUDGE (matches notification_rules.json urgent_rules)
        ProactiveItem(
            item_id="u2",
            source="notification",
            title="Noticeboard",
            summary="Tomorrow exam cancelled due to weather",
            metadata={"app_name": "Classroom", "sender": "Dean"},
        ),
        # 4. QUIET_DRAFT (reply draft / checklist without interrupting)
        ProactiveItem(
            item_id="q1",
            source="notification",
            title="Teammate Note",
            summary="Please confirm if you can bring the sensor board",
            draft_kind="reply_draft",
            metadata={"app_name": "Slack", "sender": "Rohan"},
        ),
    ]

    briefing = engine.run_briefing(items=items, now=now, manual=True, speak=True)

    assert briefing["counts"][SILENT] == 2
    assert briefing["counts"][DIGEST] == 1
    assert briefing["counts"][URGENT_NUDGE] == 2
    assert briefing["counts"][QUIET_DRAFT] == 1

    # Immediate alerts sent only for the 2 URGENT_NUDGE items
    assert len(alerts) == 2
    urgent_ids = {d["item"]["item_id"] for d in briefing["urgent_nudges"]}
    assert urgent_ids == {"u1", "u2"}

    # Quiet draft prepared without interrupting
    assert len(briefing["quiet_drafts"]) == 1
    assert briefing["quiet_drafts"][0]["kind"] == "reply_draft"
    assert "Rohan" in briefing["quiet_drafts"][0]["content"]

    # Spoken summary was emitted because DND is off
    assert len(spoken_log) == 1

    # Re-running with the exact same unchanged non-urgent items marks them SILENT
    second = engine.run_briefing(
        items=[
            ProactiveItem(item_id="d1", source="task", title="Lab Report Status", summary="Section 2 drafted"),
            ProactiveItem(
                item_id="q1",
                source="notification",
                title="Teammate Note",
                summary="Please confirm if you can bring the sensor board",
                draft_kind="reply_draft",
                metadata={"app_name": "Slack", "sender": "Rohan"},
            ),
        ],
        now=now + timedelta(minutes=5),
        manual=False,
        speak=False,
    )
    assert second["counts"][SILENT] == 2
    assert second["counts"][DIGEST] == 0
    assert second["counts"][QUIET_DRAFT] == 0


def test_digest_caps_bullets_and_spoken_sentences(tmp_path: Path) -> None:
    """Morning summary is capped at max 5 bullets and max 3 short spoken sentences."""
    engine = ProactiveEngine(
        notification_rules_path=tmp_path / "missing_notif.json",
        focus_rules_path=tmp_path / "missing_focus.json",
        dnd_enabled=False,
    )
    now = datetime(2026, 12, 20, 8, 0, tzinfo=LOCAL_TZ)
    items = [
        ProactiveItem(item_id=f"d{i}", source="task", title=f"Update {i}", summary=f"Item details {i}")
        for i in range(9)
    ]

    briefing = engine.run_briefing(items=items, now=now, manual=True, speak=False)

    assert len(briefing["bullets"]) == MAX_DIGEST_BULLETS
    sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", briefing["spoken_text"]) if s.strip()]
    assert len(sentences) <= MAX_SPOKEN_SENTENCES


def test_quiet_hours_and_focus_rules_suppression(tmp_path: Path) -> None:
    """Suppress speech and urgent alerts during DND window, focus_rules.json class session, or deep focus."""
    focus_rules = _write_json(
        tmp_path / "focus_rules.json",
        {
            "class_sessions": [
                {"label": "DSP Lecture", "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], "start": "10:00", "end": "11:30"}
            ],
            "rules": {},
        },
    )
    notif_rules = _write_json(tmp_path / "notification_rules.json", {"urgent_rules": ["urgent"]})

    # 1. Overnight DND window (22:00 -> 07:00)
    late_night = datetime(2026, 12, 20, 23, 30, tzinfo=LOCAL_TZ)
    quiet, reason = evaluate_quiet_hours(
        late_night,
        dnd_enabled=True,
        dnd_start="22:00",
        dnd_end="07:00",
        focus_rules_path=focus_rules,
    )
    assert quiet is True
    assert "dnd_window" in reason

    early_morning = datetime(2026, 12, 20, 6, 15, tzinfo=LOCAL_TZ)
    quiet, _ = evaluate_quiet_hours(
        early_morning,
        dnd_enabled=True,
        dnd_start="22:00",
        dnd_end="07:00",
        focus_rules_path=focus_rules,
    )
    assert quiet is True

    # 2. Class session from focus_rules.json
    in_class = datetime(2026, 12, 20, 10, 45, tzinfo=LOCAL_TZ)
    quiet, reason = evaluate_quiet_hours(
        in_class,
        dnd_enabled=True,
        dnd_start="22:00",
        dnd_end="07:00",
        focus_rules_path=focus_rules,
    )
    assert quiet is True
    assert "DSP Lecture" in reason

    # 3. Verify engine suppresses voice and urgent alert callbacks during Quiet Hours
    spoken: list[str] = []
    alerts: list[dict] = []
    engine = ProactiveEngine(
        notification_rules_path=notif_rules,
        focus_rules_path=focus_rules,
        dnd_enabled=True,
        dnd_start="22:00",
        dnd_end="07:00",
        on_speak=lambda text, _br: spoken.append(text),
        on_urgent_alert=alerts.append,
    )
    briefing = engine.run_briefing(
        items=[
            ProactiveItem(
                item_id="u_night",
                source="reminder",
                title="Urgent late ping",
                summary="Check server",
                due_at=(late_night + timedelta(minutes=30)).isoformat(),
            )
        ],
        now=late_night,
        manual=False,
        speak=True,
    )
    assert briefing["voice_suppressed"] is True
    assert briefing["quiet_hours"]["active"] is True
    assert spoken == []
    assert alerts == []
    assert briefing["urgent_nudges"][0]["suppressed_reason"].startswith("quiet_hours:")

    # 4. Active deep focus shield suppresses even outside DND/class window
    afternoon = datetime(2026, 12, 20, 15, 0, tzinfo=LOCAL_TZ)
    focus_mock = SimpleNamespace(deep_focus_shield_active=True)
    engine_focus = ProactiveEngine(
        notification_rules_path=notif_rules,
        focus_rules_path=focus_rules,
        dnd_enabled=False,
        focus_sense=focus_mock,
    )
    q_focus, r_focus = engine_focus.is_quiet_hours(afternoon)
    assert q_focus is True
    assert r_focus == "deep_focus_active"


def test_briefing_generation_with_sqlite_deadlines_and_mcp(tmp_path: Path) -> None:
    """Pulls today's SQLite memories/deadlines, scheduler reminders, and read-only MCP summaries."""
    now = datetime(2026, 12, 20, 8, 0, tzinfo=LOCAL_TZ)
    db_path = tmp_path / "jarvis_test.db"
    memory = MemoryStore(db_path)
    scheduler = ReminderScheduler(db_path)

    # Personal deadline within 2 hours (should become URGENT_NUDGE)
    due_soon = (now + timedelta(minutes=90)).isoformat()
    memory.save_fact(
        "capstone_deadline",
        f"Submit capstone abstract before {due_soon}",
        category="deadline",
        scope="personal",
    )
    # Team task (should become DIGEST or QUIET_DRAFT)
    memory.save_fact(
        "pcb_revision",
        "Check silkscreen labels before fabrication",
        category="team_task",
        scope="team",
    )
    # Reminder later today
    scheduler.set_reminder("Call mentor about testing plan", (now + timedelta(hours=4)).isoformat())

    # Mock MCP manager exposing one enabled read-only plugin and one disabled plugin
    mcp_mock = SimpleNamespace(
        get_status_summary=lambda: [
            {"name": "calendar_ro", "enabled": True, "status": "connected", "tools": ["list_events", "get_today"]},
            {"name": "disabled_srv", "enabled": False, "status": "disabled", "tools": ["get_notes"]},
        ]
    )

    engine = ProactiveEngine(
        memory_store=memory,
        scheduler=scheduler,
        mcp_manager=mcp_mock,
        notification_rules_path=tmp_path / "notif.json",
        focus_rules_path=tmp_path / "focus.json",
        dnd_enabled=False,
    )

    try:
        # Scheduled tick runs once at 08:00 and skips duplicate run the same day
        first = engine.tick(now=now)
        assert first is not None
        assert engine.tick(now=now + timedelta(minutes=1)) is None

        assert first["counts"][URGENT_NUDGE] >= 1
        assert "calendar_ro" in first["mcp_summaries"]
        assert "disabled_srv" not in first["mcp_summaries"]
        assert any("Capstone" in b for b in first["bullets"])
        assert len(first["bullets"]) <= MAX_DIGEST_BULLETS
    finally:
        scheduler.close()
        memory.close()


def test_dashboard_briefing_api_and_settings(tmp_path: Path) -> None:
    """Test briefing endpoints and DND/briefing_time settings persistence via FastAPI."""
    cfg = Settings(
        JARVIS_HOST="test",
        JARVIS_DB_PATH=str(tmp_path / "api_test.db"),
        NOTIFICATION_RULES_PATH=str(tmp_path / "notification_rules.json"),
        FOCUS_RULES_PATH=str(tmp_path / "focus_rules.json"),
        GEMINI_API_KEY="",
        SARVAM_API_KEY="",
        JARVIS_AUTH_TOKEN="test-token-123",
    )
    settings_store = AppSettingsStore(tmp_path / "settings.json")
    app = create_app(settings=cfg, app_settings_store=settings_store)

    with TestClient(app) as client:
        # Save briefing time and DND window via dashboard settings endpoint
        res_set = client.post(
            "/api/dashboard/settings",
            json={
                "proactive_briefing_enabled": True,
                "briefing_time": "07:45",
                "dnd_enabled": True,
                "dnd_start": "23:00",
                "dnd_end": "06:30",
            },
        )
        assert res_set.status_code == 200
        body = res_set.json()
        assert body["briefing_time"] == "07:45"
        assert body["dnd_start"] == "23:00"
        assert body["dnd_end"] == "06:30"
        assert app.state.proactive.briefing_time == "07:45"

        # Run briefing manually
        res_run = client.post("/api/dashboard/briefing/run")
        assert res_run.status_code == 200
        run_data = res_run.json()
        assert run_data["ok"] is True
        assert run_data["briefing"]["manual"] is True
        assert run_data["briefing"]["dismissed"] is False

        # Fetch briefing state
        res_get = client.get("/api/dashboard/briefing")
        assert res_get.status_code == 200
        assert res_get.json()["latest"]["id"] == run_data["briefing"]["id"]

        # Play voice summary
        res_play = client.post("/api/dashboard/briefing/play")
        assert res_play.status_code == 200
        assert res_play.json()["ok"] is True
        assert res_play.json()["spoken_text"]

        # Dismiss briefing
        res_dis = client.post("/api/dashboard/briefing/dismiss")
        assert res_dis.status_code == 200
        assert res_dis.json()["dismissed"] is True
        assert client.get("/api/dashboard/briefing").json()["latest"]["dismissed"] is True
