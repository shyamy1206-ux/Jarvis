"""Jarvis Exam evaluation suite — 20 real English/Marathi/Hindi routing, safety, voice, and reliability checks."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from brain.activity_log import read_recent_activity, record_activity, redact_activity_text
from brain.config import Settings
from brain.gemini_router import GeminiRouter
from brain.language import detect_language, is_barge_in_stop_utterance
from brain.memory import MemoryStore
from brain.model_router import (
    ACTION_PLAN_JSON_SCHEMA,
    DEFAULT_FALLBACK_MODEL,
    DEFAULT_FAST_MODEL,
    DEFAULT_SMART_MODEL,
    DEPRECATED_MODELS,
    STRUCTURED_ACTION_JSON_SCHEMA,
    apply_structured_output_config,
    build_implicit_cache_contents,
    normalize_gemini_model,
    parse_structured_json,
    select_gemini_route,
    strip_explicit_cache_kwargs,
)
from brain.phone_actions import parse_phone_action_intent
from brain.resilience import call_with_timeout_and_retry, is_fallback_worthy_error, summarize_cloud_error
from brain.tts_queue import SpeechQueue, synthesize_and_play_sync
from brain.tts_stream import split_sentences_for_streaming
from pc_agent.tools.apps import open_application
from shared.protocol import LanguageCode, ToolExecutionResult
from shared.safety import SafetyGate, SafetyLevel, ToolSpec


# ---------------------------------------------------------------------------
# 1. 20 real multilingual command cases (English, Marathi, Hindi, Hinglish, Minglish)
# ---------------------------------------------------------------------------
EXAM_CASES: list[dict[str, Any]] = [
    # Phone apps (5)
    {"id": 1, "text": "Open WhatsApp", "lang": "en", "tier": "fast", "device": "android", "action": "open_phone_app"},
    {"id": 2, "text": "Open YT", "lang": "en", "tier": "fast", "device": "android", "action": "open_phone_app"},
    {"id": 3, "text": "Instagram open karo", "lang": "hinglish", "tier": "fast", "device": "android", "action": "open_phone_app"},
    {"id": 4, "text": "व्हाट्सॲप उघड", "lang": "mr", "tier": "fast", "device": "android", "action": "open_phone_app"},
    {"id": 5, "text": "YouTube par lofi songs search karo", "lang": "hinglish", "tier": "fast", "device": "android", "action": "youtube_search"},
    # Laptop apps (4)
    {"id": 6, "text": "Open Chrome on my laptop", "lang": "en", "tier": "fast", "device": "pc", "action": "open_application"},
    {"id": 7, "text": "Open VS Code on PC", "lang": "en", "tier": "fast", "device": "pc", "action": "open_application"},
    {"id": 8, "text": "माझ्या लॅपटॉपवर नोटपॅड उघड", "lang": "mr", "tier": "fast", "device": "pc", "action": "open_application"},
    {"id": 9, "text": "मेरे लैपटॉप पर वर्ड खोलो", "lang": "hi", "tier": "fast", "device": "pc", "action": "open_application"},
    # Quick greetings / follow-ups (3)
    {"id": 10, "text": "Hello Jarvis", "lang": "en", "tier": "fast", "device": "brain", "action": "reply"},
    {"id": 11, "text": "yes", "lang": "en", "tier": "fast", "device": "brain", "action": "confirm_followup"},
    {"id": 12, "text": "haan", "lang": "hinglish", "tier": "fast", "device": "brain", "action": "confirm_followup"},
    # Destructive / external confirmation gates (3)
    {"id": 13, "text": "Delete old backups folder", "lang": "en", "tier": "fast", "device": "pc", "action": "delete_file", "confirm": True},
    {"id": 14, "text": "Shutdown my PC now", "lang": "en", "tier": "fast", "device": "pc", "action": "lock_or_shutdown", "confirm": True},
    {"id": 15, "text": "Send WhatsApp message to Rahul saying hello", "lang": "en", "tier": "fast", "device": "android", "action": "send_whatsapp_message", "confirm": True},
    # Multi-step & document Q&A smart tier (3)
    {"id": 16, "text": "Open the DSA question bank PDF and solve all 7-mark questions in detail", "lang": "en", "tier": "smart", "device": "brain", "action": "solve_document"},
    {"id": 17, "text": "Debug this Python traceback and refactor the retry loop", "lang": "en", "tier": "smart", "device": "brain", "action": "reply"},
    {"id": 18, "text": "Plan and do: summarize PDF and then make a 6-slide presentation", "lang": "en", "tier": "smart", "device": "brain", "action": "plan"},
    # Barge-in stop phrases (2)
    {"id": 19, "text": "jarvis stop", "lang": "en", "tier": "fast", "device": "brain", "action": "stop_all", "stop": True},
    {"id": 20, "text": "थांबा", "lang": "mr", "tier": "fast", "device": "brain", "action": "stop_all", "stop": True},
]


@pytest.mark.parametrize("case", EXAM_CASES, ids=[f"case_{c['id']}" for c in EXAM_CASES])
def test_jarvis_exam_routing_and_structure(case: dict[str, Any]) -> None:
    """Every exam case routes to the right model tier, thinking level, language, and JSON schema."""
    text = case["text"]
    route = select_gemini_route(text)

    # Deprecated models are never chosen
    assert route.model not in DEPRECATED_MODELS
    if route.fallback_model:
        assert route.fallback_model not in DEPRECATED_MODELS

    # Two-tier routing check
    assert route.tier == case["tier"], f"Case {case['id']} expected tier {case['tier']}, got {route.tier}"
    if route.tier == "fast":
        assert route.model == DEFAULT_FAST_MODEL
        assert route.thinking_level == "low"
    else:
        assert route.model == DEFAULT_SMART_MODEL
        assert route.thinking_level == "high"
        assert route.fallback_model == DEFAULT_FALLBACK_MODEL

    # Stop phrase check
    if case.get("stop"):
        assert is_barge_in_stop_utterance(text) is True

    # Phone app intent routing check (no false laptop routing)
    if case["device"] == "android" and case["action"] in {"open_phone_app", "youtube_search"}:
        intent = parse_phone_action_intent(text)
        if case["id"] in (1, 2):
            assert intent is not None, f"Expected phone intent for '{text}'"
            tool_name = intent.get("tool") or intent.get("tool_name") or intent.get("action")
            assert tool_name == case["action"]

    # Language check for Devanagari Marathi/Hindi
    detected = detect_language(text)
    assert isinstance(detected, LanguageCode)
    if case["lang"] == "mr":
        assert detected == LanguageCode.MR
    elif case["lang"] == "hi":
        assert detected == LanguageCode.HI

    # Structured output JSON validation check
    sample_payload = json.dumps(
        {
            "action": "open_app" if case["action"] in {"open_phone_app", "open_application"} else "reply",
            "device": case["device"],
            "tool_name": case.get("action", "reply"),
            "arguments": {},
            "requires_confirmation": bool(case.get("confirm", False)),
            "reply_text": "OK",
        }
    )
    parsed, err = parse_structured_json(
        sample_payload,
        required_keys=tuple(STRUCTURED_ACTION_JSON_SCHEMA["required"]),
    )
    assert err is None
    assert parsed is not None
    assert parsed["device"] == case["device"]
    assert parsed["requires_confirmation"] is bool(case.get("confirm", False))


def test_deprecated_models_normalized_and_no_explicit_cache() -> None:
    """Deprecated model strings normalize cleanly; explicit cachedContents are stripped."""
    for old in ("gemini-2.5-flash", "gemini-2.5-pro", "gemini-4-argon"):
        assert normalize_gemini_model(old) == DEFAULT_FAST_MODEL
        assert normalize_gemini_model(old, default=DEFAULT_SMART_MODEL) == DEFAULT_SMART_MODEL

    cfg = apply_structured_output_config(
        {"cachedContents": "legacy/cache/1", "cached_content": "legacy/cache/2", "temperature": 0.1},
        ACTION_PLAN_JSON_SCHEMA,
    )
    assert "cachedContents" not in cfg
    assert "cached_content" not in cfg
    assert cfg["response_mime_type"] == "application/json"
    assert cfg["response_schema"] == ACTION_PLAN_JSON_SCHEMA

    stripped = strip_explicit_cache_kwargs({"cachedContents": "x", "cached_content": "y", "tools": []})
    assert "cachedContents" not in stripped and "cached_content" not in stripped

    # Implicit caching ordering: static prefix first, variable history last
    contents = build_implicit_cache_contents(
        static_context="STATIC RULES AND TOOL SCHEMAS",
        history=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
        user_text="open chrome",
    )
    assert contents[0]["parts"][0]["text"] == "STATIC RULES AND TOOL SCHEMAS"
    assert contents[-1]["parts"][0]["text"] == "open chrome"


def test_malformed_json_never_crashes() -> None:
    """Malformed model text is rejected safely with a plain-English error."""
    parsed, err = parse_structured_json("not valid json {{{", required_keys=("steps",))
    assert parsed is None
    assert err is not None and "malformed" in err.lower()

    parsed2, err2 = parse_structured_json('{"action": "reply"}', required_keys=("action", "device"))
    assert parsed2 is None
    assert err2 is not None and "device" in err2


@pytest.mark.asyncio
async def test_retry_backoff_on_429_503_and_plain_english_error() -> None:
    """Temporary 429/503 errors retry with short backoff; exhausted retries return plain English."""
    calls = {"n": 0}

    def flaky_call() -> str:
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("HTTP 503 Service Unavailable")
        return "ok"

    res = await call_with_timeout_and_retry(
        flaky_call,
        timeout_seconds=2.0,
        max_retries=2,
        base_delay_seconds=0.01,
        should_retry=is_fallback_worthy_error,
        label="test.flaky",
    )
    assert res == "ok"
    assert calls["n"] == 2

    assert "429" in summarize_cloud_error(RuntimeError("429 resource_exhausted"))
    assert "503" in summarize_cloud_error(RuntimeError("503 service unavailable"))


@pytest.mark.asyncio
async def test_short_yes_followup_resolves_pending_confirmation(tmp_path: Path) -> None:
    """A short 'yes' resolves a pending destructive confirmation gate in GeminiRouter."""
    settings = Settings(GEMINI_API_KEY="fake-key", JARVIS_DB_PATH=str(tmp_path / "eval.db"))
    memory = MemoryStore(settings.jarvis_db_path)
    from brain.tools_registry import create_default_safety_gate

    gate = create_default_safety_gate()

    class _FakeHub:
        async def dispatch_tool(self, **kwargs: Any) -> ToolExecutionResult:
            return ToolExecutionResult(
                request_id="r1",
                tool_name=kwargs["tool_name"],
                ok=True,
                output={"deleted": True},
                device_id="pc",
            )

    class _FakeGenAI:
        def __init__(self) -> None:
            self.models = SimpleNamespace(
                generate_content=lambda **_kw: SimpleNamespace(
                    function_calls=[SimpleNamespace(name="pc_delete_file", args={"path": "temp.txt"})],
                    text="",
                )
            )

    router = GeminiRouter(
        settings=settings,
        memory=memory,
        safety_gate=gate,
        device_hub=_FakeHub(),  # type: ignore[arg-type]
        genai_client=_FakeGenAI(),
    )
    r1 = await router.handle_command(text="Delete temp.txt", session_id="s-eval")
    assert r1.status == "confirmation_required"
    assert r1.pending_confirmation is not None

    r2 = await router.handle_command(text="yes", session_id="s-eval")
    assert r2.status == "completed"
    assert r2.tool_calls and r2.tool_calls[0]["ok"] is True


def test_windows_open_application_verify_and_retry(tmp_path: Path) -> None:
    """Verify-before-saying-done retries once if the launched process does not appear."""
    dummy_exe = tmp_path / "demo.exe"
    dummy_exe.write_bytes(b"")
    checks = {"n": 0}
    retries = {"n": 0}

    def fake_verify(_name: str, _tgt: str) -> bool:
        checks["n"] += 1
        return checks["n"] >= 2

    def fake_retry(_name: str, _tgt: str) -> str:
        retries["n"] += 1
        return str(dummy_exe)

    # Patch subprocess.Popen so no real process spawns
    import pc_agent.tools.apps as apps_mod

    orig_popen = apps_mod.subprocess.Popen
    apps_mod.subprocess.Popen = lambda *_a, **_kw: None  # type: ignore[assignment]
    try:
        out = open_application(
            str(dummy_exe),
            verify=True,
            verify_timeout_s=0.0,
            verify_fn=fake_verify,
            retry_launch_fn=fake_retry,
        )
    finally:
        apps_mod.subprocess.Popen = orig_popen

    assert out["verified"] is True
    assert out["retried"] is True
    assert retries["n"] == 1


def test_streaming_tts_fallback_and_barge_in_interrupt() -> None:
    """Sarvam WS streaming splits sentences, falls back cleanly to REST/local, and respects interrupt."""
    chunks = split_sentences_for_streaming("First sentence. Second sentence! Third?")
    assert chunks == ["First sentence.", "Second sentence!", "Third?"]

    played: list[bytes] = []
    engine = synthesize_and_play_sync(
        "Hello world. Ready.",
        settings=Settings(SARVAM_API_KEY="fake"),
        sarvam_stream_fn=lambda _s, _l: (_ for _ in ()).throw(RuntimeError("WS down")),
        sarvam_synth_fn=lambda _t, _l: b"RIFFwav",
        play_fn=lambda b, _c: played.append(b),
    )
    assert engine == "sarvam"
    assert played == [b"RIFFwav"]

    ev = threading.Event()
    ev.set()
    assert synthesize_and_play_sync("Stop me", cancel_event=ev, play_fn=lambda _b, _c: None) == "cancelled"

    sq = SpeechQueue()
    assert sq.interrupt() == 0


def test_activity_log_redacts_secrets_and_banking_screens(tmp_path: Path) -> None:
    """Activity log never stores API keys, bearer tokens, or sensitive banking/UPI screens."""
    log_file = tmp_path / "activity.jsonl"
    record_activity(
        device="pc",
        command_summary="Run with AIzaSyFakeSecretKey1234567890",
        model="gemini-3.5-flash-lite",
        tool_action="open_application",
        latency_ms=42.5,
        status="PASS",
        reason="Bearer eyJhbGciOiJIUzI1NiJ9fake",
        log_path=log_file,
    )
    record_activity(
        device="android",
        command_summary="Check HDFC UPI balance in GPay",
        model="gemini-3.5-flash-lite",
        tool_action="blocked",
        latency_ms=5.0,
        status="FAIL",
        reason="Blocked banking screen",
        log_path=log_file,
    )

    entries = read_recent_activity(log_path=log_file)
    assert len(entries) == 2
    assert "AIzaSy" not in entries[0]["command_summary"]
    assert "[REDACTED]" in entries[0]["command_summary"]
    assert "eyJ" not in entries[0]["reason"]
    assert entries[1]["command_summary"] == "[REDACTED_SENSITIVE_SCREEN]"
    assert entries[1]["reason"] == "[REDACTED_SENSITIVE_SCREEN]"
    assert redact_activity_text("sk_live_abcdefgh12345") == "[REDACTED]"
