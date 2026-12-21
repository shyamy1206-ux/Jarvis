"""Tests for multilingual detection, spoken reply sanitizer, and SQLite memory."""

from __future__ import annotations

from pathlib import Path

from brain.language import (
    detect_language,
    is_current_time_query,
    parse_confirmation_utterance,
    sanitize_spoken_reply,
    to_sarvam_tts_language,
)
from brain.memory import MemoryStore
from shared.protocol import LanguageCode


def test_language_detection_all_five_styles() -> None:
    assert detect_language("Open calculator on my PC") == LanguageCode.EN
    assert detect_language("मेरा लैपटॉप बंद कर दो कृपया") == LanguageCode.HI
    assert detect_language("माझा अलार्म सकाळी सात वाजता लावा") == LanguageCode.MR
    assert detect_language("Bhai laptop ka volume kam kardo please") == LanguageCode.HINGLISH
    assert detect_language("Mala Chrome ughadun de please aahe") == LanguageCode.MINGLISH


def test_current_time_query_shortcut_matches_english_and_minglish() -> None:
    assert is_current_time_query("What time is it?") is True
    assert is_current_time_query("Aajcha time kay ahe?") is True
    assert is_current_time_query("Explain time travel") is False


def test_sarvam_tts_language_mapping_never_uses_en_us() -> None:
    assert to_sarvam_tts_language(LanguageCode.EN) == "en-IN"
    assert to_sarvam_tts_language(LanguageCode.HI) == "hi-IN"
    assert to_sarvam_tts_language(LanguageCode.MR) == "mr-IN"
    assert to_sarvam_tts_language(LanguageCode.HINGLISH) == "hi-IN"
    assert to_sarvam_tts_language(LanguageCode.MINGLISH) == "mr-IN"


def test_sanitize_spoken_reply_strips_markdown() -> None:
    raw = "## **Status**: Done!\n- Opened `Chrome`\nCheck [docs](https://example.com) _now_."
    cleaned = sanitize_spoken_reply(raw)
    for bad in ("*", "#", "`", "_", "[", "]", "https://example.com"):
        assert bad not in cleaned
    assert "Status: Done!" in cleaned
    assert "Opened Chrome" in cleaned


def test_parse_confirmation_utterance_multilingual() -> None:
    assert parse_confirmation_utterance("Yes, proceed") is True
    assert parse_confirmation_utterance("Haan kar do") is True
    assert parse_confirmation_utterance("Ho kara") is True
    assert parse_confirmation_utterance("No cancel") is False
    assert parse_confirmation_utterance("Nahi mat karo") is False
    assert parse_confirmation_utterance("Nako rahu de") is False
    assert parse_confirmation_utterance("What time is it?") is None


def test_sqlite_memory_store_roundtrip(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "mem.db")
    try:
        store.add_message("s1", "user", "Hello", LanguageCode.EN)
        store.add_message("s1", "assistant", "Hi there", LanguageCode.EN)
        msgs = store.get_recent_messages("s1")
        assert len(msgs) == 2
        assert msgs[0]["content"] == "Hello"

        store.save_fact("user_name", "Vrush", category="profile")
        assert store.get_fact("user_name")["value"] == "Vrush"
        assert len(store.list_facts(query="vrush")) == 1
        assert store.delete_fact("user_name") is True
        assert store.get_fact("user_name") is None

        conf = store.create_confirmation(
            session_id="s1",
            tool_name="pc_delete_file",
            target="pc",
            arguments={"path": "C:\\temp\\a.txt"},
            reason="Sensitive",
            risk_tags=["file_deletion"],
            spoken_prompt="Confirm delete?",
            language=LanguageCode.EN,
            ttl_seconds=60,
        )
        assert store.get_latest_pending_confirmation("s1").confirmation_id == conf.confirmation_id
        resolved = store.resolve_confirmation(conf.confirmation_id, approved=False)
        assert resolved.status == "denied"
        assert store.get_latest_pending_confirmation("s1") is None
    finally:
        store.close()
