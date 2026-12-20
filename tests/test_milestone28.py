"""Milestone 28 tests: SQLite Temporal Knowledge Graph, auto-expiration, timeline queries, and scope isolation."""

from __future__ import annotations

from pathlib import Path

from brain.graph_memory import TemporalGraphMemory
from brain.llm import ALL_VOICE_TOOL_SPECS, TEAMMATE_VOICE_ALLOWED_TOOLS
from shared.safety import ToolTier


def test_graph_tool_tiers_and_teammate_access() -> None:
    assert ALL_VOICE_TOOL_SPECS["record_fact_update"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["ask_fact_history"].safety_level == ToolTier.SAFE
    assert "record_fact_update" in TEAMMATE_VOICE_ALLOWED_TOOLS
    assert "ask_fact_history" in TEAMMATE_VOICE_ALLOWED_TOOLS


def test_updating_deadline_and_owner_expires_old_edge(tmp_path: Path) -> None:
    gm = TemporalGraphMemory(tmp_path / "kg.db", backend="sqlite")

    # Initial deadline
    r1 = gm.add_relation("Demo", "scheduled_for", "Tuesday", scope="team", now_iso="2026-12-10T10:00:00+00:00")
    assert r1["expired_previous_count"] == 0
    assert r1["valid_until"] is None

    # Update deadline -> automatically expires Tuesday edge
    r2 = gm.add_relation("Demo", "scheduled_for", "Thursday", scope="team", now_iso="2026-12-12T10:00:00+00:00")
    assert r2["expired_previous_count"] == 1
    assert r2["valid_until"] is None

    # Default query returns ONLY currently active fact (Thursday)
    curr = gm.ask_fact_history("Demo", include_past=False, scope="team")
    assert curr["count"] == 1
    assert curr["facts"][0]["target"] == "Thursday"
    assert curr["facts"][0]["active"] is True

    # include_past=True returns FULL timeline with Tuesday expired
    hist = gm.ask_fact_history("Demo", include_past=True, scope="team")
    assert hist["count"] == 2
    assert hist["facts"][0]["target"] == "Tuesday"
    assert hist["facts"][0]["valid_until"] == "2026-12-12T10:00:00+00:00"
    assert hist["facts"][0]["active"] is False
    assert hist["facts"][1]["target"] == "Thursday"
    assert hist["facts"][1]["active"] is True

    # Item owner update via natural-language record_fact_update
    u1 = gm.record_fact_update("Ultrasonic Sensor is held by Aman", scope="team")
    assert u1["ok"] is True
    u2 = gm.record_fact_update("Ultrasonic Sensor is held by Rohan", scope="team")
    assert u2["ok"] is True
    assert u2["updated"][0]["expired_previous_count"] == 1

    owner_now = gm.ask_fact_history("Ultrasonic Sensor", include_past=False, scope="team")
    assert owner_now["count"] == 1
    assert owner_now["facts"][0]["target"] == "Rohan"
    owner_all = gm.ask_fact_history("Ultrasonic Sensor", include_past=True, scope="team")
    assert [f["target"] for f in owner_all["facts"]] == ["Aman", "Rohan"]
    gm.close()


def test_personal_graph_facts_never_leak_to_team_queries(tmp_path: Path) -> None:
    gm = TemporalGraphMemory(tmp_path / "kg_scope.db", backend="mem0")
    assert gm.backend == "mem0"

    gm.record_fact_update("Host Diary is located at top drawer", scope="personal")
    gm.record_fact_update("Demo is scheduled for Friday", scope="team")

    # Team query sees ZERO personal nodes/edges
    team_res = gm.ask_fact_history("Host Diary", include_past=True, scope="team")
    assert team_res["count"] == 0
    assert team_res["facts"] == []

    # Personal query finds its own fact
    pers_res = gm.ask_fact_history("Host Diary", include_past=False, scope="personal")
    assert pers_res["count"] == 1
    assert pers_res["facts"][0]["target"] == "top drawer"
    gm.close()
