"""Milestone 34 tests: FSRS Study & Viva Coach, SQLite persistence, mocked LLM feedback, and Dashboard card."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fsrs import Rating

from brain.config import Settings
from brain.knowledge_base import ProjectKnowledgeBase
from brain.llm import ALL_VOICE_TOOL_SPECS, VoiceLLMAgent
from brain.server import create_app
from brain.study_coach import StudyCoach
from shared.safety import ToolTier


def _keyword_embedder(texts: list[str]) -> list[list[float]]:
    """Deterministic local embedder matching project notes for Milestone 16 search."""
    vecs: list[list[float]] = []
    for t in texts:
        low = t.lower()
        vecs.append(
            [
                1.0 if any(k in low for k in ("esp32", "gpio", "i2s", "mic", "inmp441", "wiring")) else 0.0,
                1.0 if any(k in low for k in ("fsrs", "memory", "spaced", "repetition", "interval")) else 0.0,
                1.0 if any(k in low for k in ("mqtt", "broker", "sensor", "topic", "temp")) else 0.0,
            ]
        )
    return vecs


def test_study_coach_tools_are_registered_as_safe() -> None:
    for name in ("generate_study_cards", "start_viva_session", "get_study_progress"):
        assert name in ALL_VOICE_TOOL_SPECS
        assert ALL_VOICE_TOOL_SPECS[name].safety_level == ToolTier.SAFE
        assert ALL_VOICE_TOOL_SPECS[name].target == "brain"


def test_generate_study_cards_from_kb_with_citations(tmp_path: Path) -> None:
    shared = tmp_path / "ProjectFiles"
    shared.mkdir()
    wiring = shared / "esp32_wiring.md"
    wiring.write_text(
        "INMP441 SCK pin connects to GPIO 3.\n"
        "INMP441 WS pin connects to GPIO 4.\n"
        "INMP441 SD pin connects to GPIO 5.\n",
        encoding="utf-8",
    )

    kb = ProjectKnowledgeBase(tmp_path / "study.db", embed_fn=_keyword_embedder)
    kb.index_file("esp32_wiring.md", shared_dir=shared, scope="team")

    def fake_llm(prompt: str) -> str:
        assert "esp32_wiring.md:1-3" in prompt
        return json.dumps(
            [
                {
                    "question": "Which GPIO pin connects to INMP441 SCK?",
                    "answer": "GPIO 3 connects to INMP441 SCK.",
                    "citation": "esp32_wiring.md:1-3",
                },
                {
                    "question": "Which GPIO pin connects to INMP441 WS?",
                    "answer": "GPIO 4 connects to INMP441 WS.",
                    "citation": "esp32_wiring.md:1-3",
                },
            ]
        )

    coach = StudyCoach(tmp_path / "study.db", knowledge_base=kb, llm_fn=fake_llm)
    try:
        res = coach.generate_study_cards("ESP32 wiring", count=2, scope="team")
        assert res["ok"] is True
        assert res["created"] == 2
        assert res["cards"][0]["citation"] == "esp32_wiring.md:1-3"
        assert "GPIO 3" in res["cards"][0]["answer"]

        # Unmatched topic returns honest not-found instead of fabricating cards
        empty_res = coach.generate_study_cards("quantum entanglement", count=3, scope="team")
        assert empty_res["ok"] is False
        assert empty_res["created"] == 0
    finally:
        coach.close()
        kb.close()


def test_fsrs_due_dates_again_vs_easy_and_sqlite_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "fsrs_deck.db"
    now = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)

    coach = StudyCoach(db_path)
    card_again = coach.add_card(
        topic="I2S Audio",
        question="What is the SCK pin for INMP441?",
        answer="GPIO 3",
        citation="esp32_wiring.md:1",
        due=now,
    )
    card_easy = coach.add_card(
        topic="I2S Audio",
        question="What is the WS pin for INMP441?",
        answer="GPIO 4",
        citation="esp32_wiring.md:2",
        due=now,
    )

    res_again = coach.review_card(
        card_again["id"],
        Rating.Again,
        user_answer="GPIO 9",
        feedback="Close, but not quite right. The SCK pin is GPIO 3.",
        review_datetime=now,
    )
    res_easy = coach.review_card(
        card_easy["id"],
        Rating.Easy,
        user_answer="GPIO 4",
        feedback="Spot on, GPIO 4 is exact. Nice recall!",
        review_datetime=now,
    )

    due_again = datetime.fromisoformat(res_again["next_due"])
    due_easy = datetime.fromisoformat(res_easy["next_due"])
    assert due_again > now
    assert due_easy > due_again
    assert (due_easy - now) >= timedelta(days=1)
    assert (due_again - now) < timedelta(hours=1)
    assert res_again["difficulty"] > res_easy["difficulty"]
    assert res_easy["stability"] > res_again["stability"]
    coach.close()

    # Reopen from SQLite and verify both flashcards and review_logs persisted cleanly
    reopened = StudyCoach(db_path)
    try:
        persisted_again = reopened.get_card(card_again["id"])
        persisted_easy = reopened.get_card(card_easy["id"])
        assert persisted_again is not None and persisted_easy is not None
        assert persisted_again["due"] == res_again["next_due"]
        assert persisted_easy["due"] == res_easy["next_due"]

        logs = reopened.list_review_logs()
        assert len(logs) == 2
        assert {l["rating_label"] for l in logs} == {"Again", "Easy"}

        # Confirm raw SQLite tables exist with expected names
        conn = sqlite3.connect(str(db_path))
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()
        assert "flashcards" in tables
        assert "review_logs" in tables

        # Only card_again should be due today; card_easy is pushed out several days
        progress = reopened.get_study_progress(as_of=now)
        assert progress["total_cards"] == 2
        assert progress["due_today"] == 1
        assert progress["reviewed_today"] == 2
        assert progress["streak_days"] == 1
        assert progress["weak_topics"][0]["topic"] == "I2S Audio"
        assert progress["weak_topics"][0]["lapses"] == 1
    finally:
        reopened.close()


@pytest.mark.asyncio
async def test_spoken_viva_session_mocked_llm_feedback_and_streak(tmp_path: Path) -> None:
    db_path = tmp_path / "viva.db"
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    yesterday = now - timedelta(days=1)

    prompts_seen: list[str] = []

    def mocked_llm(prompt: str) -> str:
        prompts_seen.append(prompt)
        if "Marathi" in prompt:
            return json.dumps(
                {
                    "rating": "Good",
                    "feedback": "छान उत्तर दिले आहे, मुख्य संकल्पना अचूक आहे. अजून एक उदाहरण जोडल्यास उत्तर पूर्ण होईल. अतिरिक्त तिसरे वाक्य गाळले जाईल.",
                }
            )
        return json.dumps(
            {
                "rating": "Easy",
                "feedback": "Great recall on the MQTT port! You clearly know the default broker setup. Extra third sentence should be trimmed.",
            }
        )

    coach = StudyCoach(db_path, llm_fn=mocked_llm)
    try:
        c1 = coach.add_card(
            topic="MQTT",
            question="What is the default MQTT TCP port?",
            answer="Port 1883",
            citation="mqtt_notes.md:1",
            due=yesterday,
        )
        # Seed a review yesterday to verify multi-day streak calculation
        coach.review_card(c1["id"], Rating.Again, user_answer="wrong", feedback="Retry.", review_datetime=yesterday)

        c2 = coach.add_card(
            topic="Sensors",
            question="ESP32 मध्ये तापमान सेन्सर कोणत्या पिनवर आहे?",
            answer="GPIO 34",
            citation="sensors.md:4",
            language="mr",
            due=now,
        )

        spoken_log: list[tuple[str, str]] = []
        replies = iter(["Port 1883", "GPIO 34"])

        async def fake_speak(text: str, lang: str) -> None:
            spoken_log.append((lang, text))

        async def fake_listen(_lang: str, _card: dict) -> str:
            return next(replies)

        # English viva session on MQTT
        en_res = await coach.start_viva_session(
            topic="MQTT",
            max_questions=5,
            language="en",
            speak_fn=fake_speak,
            listen_fn=fake_listen,
            review_datetime=now,
        )
        assert en_res["ok"] is True
        assert en_res["completed"] == 1
        assert en_res["results"][0]["rating_label"] == "Easy"
        fb_en = en_res["results"][0]["feedback"]
        assert "Great recall" in fb_en
        assert "Extra third sentence" not in fb_en  # Strictly capped to 2 sentences

        # Marathi viva session on Sensors
        mr_res = await coach.start_viva_session(
            topic="Sensors",
            max_questions=5,
            language="mr",
            speak_fn=fake_speak,
            listen_fn=fake_listen,
            review_datetime=now,
        )
        assert mr_res["ok"] is True
        assert mr_res["completed"] == 1
        assert mr_res["results"][0]["rating_label"] == "Good"
        fb_mr = mr_res["results"][0]["feedback"]
        assert "छान उत्तर" in fb_mr
        assert "तिसरे वाक्य" not in fb_mr  # Strictly capped to 2 sentences
        assert any(lang == "mr" for lang, _ in spoken_log)

        # Streak should now be 2 consecutive days (yesterday + today)
        progress = coach.get_study_progress(as_of=now)
        assert progress["streak_days"] == 2
        assert progress["due_today"] == 1  # Sensors (Good ~10m) still due today; MQTT (Easy ~8d) pushed out
        assert len(prompts_seen) == 2

        # Verify VoiceLLMAgent dispatches get_study_progress SAFE tool cleanly
        agent = VoiceLLMAgent(study_coach=coach)
        tool_out = await agent.execute_tool("get_study_progress", {})
        assert tool_out["ok"] is True
        assert tool_out["output"]["streak_days"] == 2
        assert c2["id"] is not None
    finally:
        coach.close()


def test_dashboard_study_card_and_quiz_endpoints(tmp_path: Path, test_settings: Settings) -> None:
    db_path = tmp_path / "dash_study.db"
    cfg = test_settings.model_copy(update={"jarvis_host": "test", "jarvis_db_path": str(db_path)})

    coach = StudyCoach(
        db_path,
        llm_fn=lambda _p: json.dumps(
            {
                "rating": "Easy",
                "feedback": "Exact match on the GPIO pin. Next review moved out several days.",
            }
        ),
    )
    coach.add_card(
        topic="Hardware",
        question="Which pin carries the microphone clock?",
        answer="GPIO 3",
        citation="wiring.md:1-2",
    )

    app = create_app(settings=cfg, study_coach=coach)
    with TestClient(app) as client:
        # 1. Dashboard HTML contains Study & Viva card and Start 5-Min Quiz button
        page = client.get("/dashboard")
        assert page.status_code == 200
        assert "Study &amp; Viva" in page.text
        assert "Start 5-Min Quiz" in page.text

        # 2. /api/dashboard/state exposes study progress
        state_resp = client.get("/api/dashboard/state")
        assert state_resp.status_code == 200
        study = state_resp.json()["study"]
        assert study["total_cards"] == 1
        assert study["due_today"] == 1
        assert study["weak_topics"][0]["topic"] == "Hardware"

        # 3. Start 5-Min Quiz -> returns interactive session & first card
        start_resp = client.post("/api/dashboard/study/start", json={"max_questions": 5, "language": "en"})
        assert start_resp.status_code == 200
        sdata = start_resp.json()
        assert sdata["mode"] == "interactive"
        assert sdata["current_card"]["citation"] == "wiring.md:1-2"

        # 4. Submit answer -> receives 2-sentence feedback + rating and schedules next due date
        ans_resp = client.post(
            "/api/dashboard/study/answer",
            json={"session_id": sdata["session_id"], "answer": "GPIO 3"},
        )
        assert ans_resp.status_code == 200
        adata = ans_resp.json()
        assert adata["done"] is True
        assert adata["rating"] == "Easy"
        assert "Exact match" in adata["feedback"]
        assert adata["progress"]["due_today"] == 0
        assert adata["progress"]["streak_days"] == 1
