"""Milestone 33 tests: privacy-first Smart Notification Filter (Android + PC triage engine)."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.llm import ALL_VOICE_TOOL_SPECS, VoiceLLMAgent
from brain.notifications import NotificationTriageEngine
from brain.server import create_app
from shared.protocol import MessageType
from shared.safety import ToolTier

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ANDROID_ROOT = PROJECT_ROOT / "android_agent"


def _write_rules(path: Path, rules: dict) -> Path:
    path.write_text(json.dumps(rules, indent=2), encoding="utf-8")
    return path


def _row_count(db_path: Path) -> int:
    conn = sqlite3.connect(str(db_path))
    try:
        return int(conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0])
    finally:
        conn.close()


def test_android_notification_listener_privacy_contract() -> None:
    manifest = (ANDROID_ROOT / "app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    assert "BIND_NOTIFICATION_LISTENER_SERVICE" in manifest
    assert "JarvisNotificationService" in manifest
    assert "android.service.notification.default_filter_types" in manifest
    assert "conversations|alerting" in manifest

    kt_path = ANDROID_ROOT / "app/src/main/java/com/jarvis/agent/JarvisNotificationService.kt"
    assert kt_path.is_file()
    kt = kt_path.read_text(encoding="utf-8")
    assert "NotificationListenerService" in kt
    assert "META_DATA_DEFAULT_FILTER_TYPES" in kt
    assert "FLAG_FILTER_TYPE_CONVERSATIONS" in kt
    assert "FLAG_FILTER_TYPE_ALERTING" in kt

    # Strictly plain-text fields in PlainNotificationPayload.toJson()
    for field in ('"app_name"', '"title"', '"short_snippet"', '"timestamp"'):
        assert field in kt
    for forbidden in ("put(\"pending_intent\"", "put(\"action_token\"", "put(\"actions\"", "contentIntent", "deleteIntent"):
        assert forbidden not in kt

    # Sensitive categories hard-ignored locally
    for token in ("com.google.android.apps.nbu.paisa.user", "com.phonepe.app", "net.one97.paytm", "bitwarden", "otp", "pin"):
        assert token in kt.lower()


def test_milestone33_tools_are_registered_as_safe() -> None:
    for tool_name in ("summarize_missed_notifications", "add_vip_contact", "mute_app_notifications"):
        assert tool_name in ALL_VOICE_TOOL_SPECS
        assert ALL_VOICE_TOOL_SPECS[tool_name].safety_level == ToolTier.SAFE


def test_otp_banking_upi_and_password_messages_are_dropped_never_saved_or_spoken(tmp_path: Path) -> None:
    db_path = tmp_path / "notif.db"
    rules_path = _write_rules(
        tmp_path / "rules.json",
        {
            "vip_contacts": ["HDFC Bank", "Mom"],
            "project_keywords": ["urgent", "wiring"],
            "muted_apps": [],
            "retention_hours": 24,
        },
    )
    spoken: list[str] = []
    highlighted: list[dict] = []
    engine = NotificationTriageEngine(
        db_path,
        rules_path=rules_path,
        on_speak_urgent=lambda msg, _evt: spoken.append(msg),
        on_dashboard_highlight=lambda evt: highlighted.append(evt),
    )
    try:
        sensitive_samples = [
            {"app_name": "Messages", "title": "Mom", "short_snippet": "Urgent OTP is 482910. Do not share."},
            {"app_name": "HDFC Bank", "title": "Alert", "short_snippet": "Rs 500 debited from account"},
            {"app_name": "Google Pay", "title": "UPI", "short_snippet": "Payment request from Aman"},
            {"app_name": "PhonePe", "title": "Wallet", "short_snippet": "Cashback unlocked"},
            {"app_name": "Bitwarden", "title": "Vault", "short_snippet": "Vault unlocked"},
            {
                "app_name": "WhatsApp",
                "title": "Aman",
                "short_snippet": "My ATM PIN is 1234",
                "pending_intent": "SECRET_TOKEN",
                "action_token": "RAW_ACTION",
            },
            {
                "app_name": "CustomApp",
                "title": "Team",
                "short_snippet": "Quick ping",
                "package_name": "com.phonepe.app",
            },
        ]
        for sample in sensitive_samples:
            res = engine.ingest(sample)
            assert res["priority"] == "DROPPED"
            assert res["saved"] is False
            assert res["spoken"] is False
            assert res["dashboard_highlight"] is False

        assert _row_count(db_path) == 0
        assert spoken == []
        assert highlighted == []

        # Engineering word "pinout" must NOT be falsely dropped as a secret PIN
        ok_res = engine.ingest(
            {"app_name": "WhatsApp", "title": "Rohan", "short_snippet": "Check ESP32 pinout diagram"}
        )
        assert ok_res["priority"] == "BATCH"
        assert ok_res["saved"] is True
        assert _row_count(db_path) == 1
    finally:
        engine.close()


def test_vip_and_keywords_trigger_urgent_while_normal_stays_batch(tmp_path: Path) -> None:
    db_path = tmp_path / "notif.db"
    rules_path = _write_rules(
        tmp_path / "rules.json",
        {
            "vip_contacts": ["Mom", "Aman"],
            "project_keywords": ["wiring", "deadline"],
            "muted_apps": ["Instagram"],
            "retention_hours": 24,
        },
    )
    paused = {"value": False}
    spoken: list[str] = []
    highlighted: list[dict] = []
    engine = NotificationTriageEngine(
        db_path,
        rules_path=rules_path,
        is_paused_fn=lambda: paused["value"],
        on_speak_urgent=lambda msg, _evt: spoken.append(msg),
        on_dashboard_highlight=lambda evt: highlighted.append(evt),
    )
    try:
        # 1. VIP contact triggers URGENT, speaks & highlights
        vip_res = engine.ingest(
            {
                "app_name": "WhatsApp",
                "title": "Mom",
                "short_snippet": "Call me when you reach home",
                "pending_intent": "MUST_BE_IGNORED",
            }
        )
        assert vip_res["priority"] == "URGENT"
        assert vip_res["spoken"] is True
        assert vip_res["dashboard_highlight"] is True
        assert len(spoken) == 1
        assert "Mom" in spoken[0]
        assert len(highlighted) == 1
        assert "pending_intent" not in vip_res["notification"]

        # 2. Project keyword triggers URGENT even from non-VIP
        kw_res = engine.ingest(
            {"app_name": "Slack", "title": "Lab Bot", "short_snippet": "Demo deadline moved to 5 PM"}
        )
        assert kw_res["priority"] == "URGENT"
        assert kw_res["spoken"] is True
        assert len(spoken) == 2

        # 3. When Paused, URGENT still highlights on Dashboard but does NOT speak
        paused["value"] = True
        paused_res = engine.ingest(
            {"app_name": "WhatsApp", "title": "Aman", "short_snippet": "Bring multimeter"}
        )
        assert paused_res["priority"] == "URGENT"
        assert paused_res["spoken"] is False
        assert paused_res["suppressed_reason"] == "paused"
        assert paused_res["dashboard_highlight"] is True
        assert len(spoken) == 2
        assert len(highlighted) == 3

        # 4. Normal message stays silently in BATCH
        norm_res = engine.ingest(
            {"app_name": "WhatsApp", "title": "Rohan", "short_snippet": "Let's grab tea later"}
        )
        assert norm_res["priority"] == "BATCH"
        assert norm_res["saved"] is True
        assert norm_res["spoken"] is False
        assert norm_res["dashboard_highlight"] is False
        assert len(spoken) == 2
        assert len(highlighted) == 3

        # 5. add_vip_contact and mute_app_notifications update rules file & take effect
        paused["value"] = False
        added = engine.add_vip_contact("Rohan")
        assert added["ok"] is True
        assert "Rohan" in added["vip_contacts"]
        vip_rohan = engine.ingest(
            {"app_name": "WhatsApp", "title": "Rohan", "short_snippet": "Coming downstairs"}
        )
        assert vip_rohan["priority"] == "URGENT"
        assert vip_rohan["spoken"] is True

        muted = engine.mute_app_notifications("Telegram")
        assert muted["ok"] is True
        assert "Telegram" in muted["muted_apps"]
        muted_res = engine.ingest(
            {"app_name": "Telegram", "title": "Tech News", "short_snippet": "Daily digest"}
        )
        assert muted_res["priority"] == "BATCH"
        assert muted_res["notification"]["category"] == "low_priority"
    finally:
        engine.close()


def test_summarize_groups_batched_alerts_multilingual_and_prunes_older_than_24h(tmp_path: Path) -> None:
    db_path = tmp_path / "notif.db"
    rules_path = _write_rules(
        tmp_path / "rules.json",
        {
            "vip_contacts": [],
            "project_keywords": [],
            "muted_apps": ["Instagram", "YouTube"],
            "retention_hours": 24,
        },
    )
    engine = NotificationTriageEngine(db_path, rules_path=rules_path)
    try:
        now = time.time()
        old_ts = now - (25 * 3600)

        # 3 fresh messages from Aman about wiring
        for snippet in ("Check wiring harness", "Bring red wiring tape", "Wiring test ready"):
            engine.ingest({"app_name": "WhatsApp", "title": "Aman", "short_snippet": snippet, "timestamp": now - 60}, now=now)

        # 1 college notice
        engine.ingest(
            {"app_name": "Classroom", "title": "HOD Notice", "short_snippet": "College notice: lab opens at 10 AM", "timestamp": now - 30},
            now=now,
        )

        # 12 low-priority alerts from muted apps
        for i in range(12):
            app = "Instagram" if i % 2 == 0 else "YouTube"
            engine.ingest({"app_name": app, "title": f"Feed {i}", "short_snippet": "New post", "timestamp": now - 10}, now=now)

        # Insert a stale (>24h) notification directly to verify auto-pruning on summarize
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                """
                INSERT INTO notifications (
                    app_name, title, short_snippet, category, priority,
                    notification_timestamp, created_at, expires_at, summarized
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    "WhatsApp",
                    "OldSender",
                    "Yesterday's message",
                    "message",
                    "BATCH",
                    old_ts,
                    "2020-01-01T00:00:00+00:00",
                    "2020-01-02T00:00:00+00:00",
                ),
            )

        summary_en = engine.summarize_missed_notifications(language="en", now=now)
        assert summary_en["pruned_count"] == 1
        assert summary_en["total_batched"] == 16
        assert summary_en["skipped_low_priority"] == 12
        assert summary_en["notice_count"] == 1
        spoken_en = summary_en["spoken_summary"]
        assert "3 messages from Aman about wiring" in spoken_en
        assert "1 college notice" in spoken_en
        assert "12 low-priority alerts skipped" in spoken_en
        assert "OldSender" not in spoken_en

        # Marathi & Hindi summaries
        summary_mr = engine.summarize_missed_notifications(language="mr", now=now)
        assert "Aman" in summary_mr["spoken_summary"]
        assert "12" in summary_mr["spoken_summary"]
        assert "कॉलेज नोटीस" in summary_mr["spoken_summary"]

        summary_hi = engine.summarize_missed_notifications(language="hi", now=now)
        assert "Aman" in summary_hi["spoken_summary"]
        assert "12" in summary_hi["spoken_summary"]
        assert "कॉलेज नोटिस" in summary_hi["spoken_summary"]
    finally:
        engine.close()


def test_voice_agent_and_server_ws_notification_integration(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    import asyncio

    db_path = tmp_path / "srv.db"
    rules_path = _write_rules(
        tmp_path / "rules.json",
        {
            "vip_contacts": ["Mom"],
            "project_keywords": ["wiring"],
            "muted_apps": ["Instagram"],
            "retention_hours": 24,
        },
    )
    app = create_app(
        settings=test_settings.model_copy(
            update={
                "jarvis_host": "test",
                "jarvis_db_path": str(db_path),
                "notification_rules_path": str(rules_path),
            }
        ),
    )
    agent: VoiceLLMAgent = app.state.voice_agent
    headers = {"Authorization": f"Bearer {test_settings.jarvis_auth_token}"}

    # Direct SAFE tool execution through VoiceLLMAgent
    vip_out = asyncio.run(agent.execute_tool("add_vip_contact", {"name": "Prof Kulkarni"}))
    assert vip_out["ok"] is True
    assert vip_out["safety_level"] == "SAFE"
    assert "Prof Kulkarni" in vip_out["output"]["vip_contacts"]

    mute_out = asyncio.run(agent.execute_tool("mute_app_notifications", {"app_name": "Snapchat"}))
    assert mute_out["ok"] is True
    assert "Snapchat" in mute_out["output"]["muted_apps"]

    with TestClient(app) as client:
        # 1. HTTP ingest drops OTP cleanly
        r_otp = client.post(
            "/api/notifications/ingest",
            headers=headers,
            json={"app_name": "Messages", "title": "Bank", "short_snippet": "OTP 998811"},
        )
        assert r_otp.status_code == 200
        assert r_otp.json()["priority"] == "DROPPED"
        assert r_otp.json()["saved"] is False

        # 2. HTTP ingest marks VIP as URGENT
        r_vip = client.post(
            "/api/notifications/ingest",
            headers=headers,
            json={"app_name": "WhatsApp", "title": "Mom", "short_snippet": "Dinner at 9"},
        )
        assert r_vip.status_code == 200
        assert r_vip.json()["priority"] == "URGENT"
        assert r_vip.json()["dashboard_highlight"] is True

        # 3. WebSocket /ws/agent notification_event batches normal message & drops banking
        with client.websocket_connect("/ws/agent", headers=headers) as ws:
            ws.send_json(
                {
                    "type": MessageType.NOTIFICATION_EVENT.value,
                    "payload": {
                        "app_name": "WhatsApp",
                        "title": "Dev",
                        "short_snippet": "Meet at canteen",
                        "timestamp": int(time.time() * 1000),
                    },
                }
            )
            ws.send_json(
                {
                    "type": MessageType.NOTIFICATION_EVENT.value,
                    "payload": {
                        "app_name": "Google Pay",
                        "title": "Payment",
                        "short_snippet": "Paid Rs 50",
                        "timestamp": int(time.time() * 1000),
                    },
                }
            )

        # Allow event loop to process queued dashboard tasks
        state_resp = client.get("/api/dashboard/state")
        assert state_resp.status_code == 200
        assert len(state_resp.json()["urgent_notifications"]) >= 1

        sum_resp = client.post("/api/dashboard/notifications/summarize", json={"language": "en"})
        assert sum_resp.status_code == 200
        assert "1 message from Dev" in sum_resp.json()["spoken_summary"]
        assert "Google Pay" not in sum_resp.json()["spoken_summary"]

        sum_out = asyncio.run(agent.execute_tool("summarize_missed_notifications", {"language": "en"}))
        assert sum_out["ok"] is True
        assert "1 message from Dev" in sum_out["output"]["spoken_summary"]
        assert "Google Pay" not in sum_out["output"]["spoken_summary"]
