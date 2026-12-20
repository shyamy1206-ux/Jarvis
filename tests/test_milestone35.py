"""Milestone 35 tests: Local Flight Recorder, secret redaction, OTEL toggle, eval suite, and Dashboard tab."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from brain.config import Settings
from brain.device_hub import DeviceHub
from brain.llm import VoiceLLMAgent
from brain.server import create_app
from brain.telemetry import TraceLogger, estimate_cost_inr, estimate_tokens, redact_secrets
from shared.protocol import ToolExecutionResult
from tests import eval_suite


class _FakeModels:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)

    def generate_content(self, **_kwargs: Any) -> Any:
        return self._responses.pop(0)


class _FakeGenAIClient:
    def __init__(self, responses: list[Any]) -> None:
        self.models = _FakeModels(responses)


class _FakePCHub(DeviceHub):
    def __init__(self) -> None:
        super().__init__()
        self.executed: list[tuple[str, bool]] = []

    async def dispatch_tool(
        self,
        *,
        target: str,
        tool_name: str,
        arguments: dict[str, Any],
        safety_level: Any,
        confirmed: bool,
        timeout_seconds: float = 30.0,
    ) -> ToolExecutionResult:
        self.executed.append((tool_name, confirmed))
        return ToolExecutionResult(
            request_id="m35-mock",
            tool_name=tool_name,
            ok=True,
            output={"done": True},
            device_id=target,
        )


class _FakeSpan:
    def __init__(self, name: str) -> None:
        self.name = name
        self.attributes: dict[str, Any] = {}

    def __enter__(self) -> "_FakeSpan":
        return self

    def __exit__(self, *_args: Any) -> bool:
        return False

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value


class _FakeTracer:
    def __init__(self) -> None:
        self.spans: list[_FakeSpan] = []

    def start_as_current_span(self, name: str) -> _FakeSpan:
        span = _FakeSpan(name)
        self.spans.append(span)
        return span


def test_sqlite_schema_and_trace_timing_breakdowns(tmp_path: Path) -> None:
    db_path = tmp_path / "telemetry.db"
    logger = TraceLogger(db_path, free_tier_daily_tokens=10_000)
    try:
        # Verify exact required columns on `agent_traces`
        conn = sqlite3.connect(str(db_path))
        cols = [row[1] for row in conn.execute("PRAGMA table_info(agent_traces)").fetchall()]
        conn.close()
        assert cols == [
            "trace_id",
            "timestamp",
            "stt_ms",
            "llm_ms",
            "tool_ms",
            "tts_ms",
            "total_ms",
            "provider",
            "estimated_tokens",
            "estimated_cost_inr",
            "tools_called",
            "status",
        ]

        now_iso = datetime.now(timezone.utc).isoformat()
        old_iso = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()

        t1 = logger.record_trace(
            stt_ms=100.0,
            llm_ms=300.0,
            tool_ms=50.0,
            tts_ms=150.0,
            provider="gemini-3.5-flash-lite",
            estimated_tokens=1000,
            tools_called=["open_application"],
            status="ok",
            timestamp=now_iso,
        )
        assert t1["total_ms"] == 600.0
        assert t1["estimated_cost_inr"] > 0.0

        t2 = logger.record_trace(
            stt_ms=200.0,
            llm_ms=500.0,
            tool_ms=150.0,
            tts_ms=250.0,
            provider="ollama",
            estimated_tokens=500,
            tools_called=["get_current_time"],
            status="error",
            timestamp=now_iso,
        )
        assert t2["total_ms"] == 1100.0
        assert t2["estimated_cost_inr"] == 0.0

        # Old error outside 24h window should count in total_error_count but not recent_error_count
        logger.record_trace(
            stt_ms=0.0,
            llm_ms=100.0,
            tool_ms=0.0,
            tts_ms=0.0,
            provider="ollama",
            estimated_tokens=100,
            status="error",
            timestamp=old_iso,
        )

        summary = logger.get_summary(recent_limit=5, error_window_hours=24)
        assert summary["total_turns"] == 3
        assert summary["today_turns"] == 2
        assert summary["today_estimated_tokens"] == 1500
        assert summary["free_tier_usage_pct"] == 15.0
        assert summary["avg_stt_ms"] == 100.0
        assert summary["avg_llm_ms"] == 300.0
        assert summary["avg_tts_ms"] == 133.33
        assert summary["recent_error_count"] == 1
        assert summary["total_error_count"] == 2
        assert len(summary["recent_traces"]) == 3
        assert summary["recent_traces"][0]["tools_called"] in (
            ["open_application"],
            ["get_current_time"],
        )
    finally:
        logger.close()


def test_secret_redaction_env_passwords_and_clipboard(tmp_path: Path, monkeypatch: Any) -> None:
    env_file = tmp_path / ".env"
    env_secret = "SUPER_SECRET_ENV_VALUE_987654"
    env_file.write_text(f"GEMINI_API_KEY={env_secret}\nNORMAL_SETTING=hello\n", encoding="utf-8")
    monkeypatch.setenv("MY_CUSTOM_API_TOKEN", "ENV_TOKEN_XYZ_123456")

    fake_tracer = _FakeTracer()
    db_path = tmp_path / "redact.db"
    logger = TraceLogger(
        db_path,
        otel_enabled=True,
        extra_secrets=["MY_DIRECT_SECRET_777"],
        env_file=env_file,
        tracer=fake_tracer,
    )
    try:
        raw_blob = (
            f"env={env_secret} tok=ENV_TOKEN_XYZ_123456 direct=MY_DIRECT_SECRET_777 "
            "password=hunter2pass api_key=AIzaSy1234567890abcdefghij "
            "sk-1234567890abcdef ghp_1234567890abcdefghij "
            "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9 "
            "clipboard=my_private_bank_otp"
        )
        rec = logger.record_trace(
            provider=f"gemini:{env_secret}",
            tools_called=[raw_blob],
            status=f"error password=mySecretPassword99",
            metadata={
                "note": raw_blob,
                "prompt": "raw user secret prompt must be dropped",
                "clipboard_text": "secret clip",
            },
        )

        # Verify raw SQLite row contains ZERO secret substrings
        conn = sqlite3.connect(str(db_path))
        row_dump = repr(conn.execute("SELECT * FROM agent_traces").fetchall())
        conn.close()

        forbidden = [
            env_secret,
            "ENV_TOKEN_XYZ_123456",
            "MY_DIRECT_SECRET_777",
            "hunter2pass",
            "mySecretPassword99",
            "AIzaSy1234567890abcdefghij",
            "sk-1234567890abcdef",
            "ghp_1234567890abcdefghij",
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
            "my_private_bank_otp",
        ]
        for secret in forbidden:
            assert secret not in row_dump, f"Secret leaked to SQLite: {secret}"
            assert secret not in repr(rec), f"Secret leaked to return dict: {secret}"

        # Verify OTEL span also redacted secrets and dropped prompt/clipboard attributes
        assert len(fake_tracer.spans) == 1
        span_attrs = fake_tracer.spans[0].attributes
        assert "jarvis.prompt" not in span_attrs
        assert "jarvis.clipboard_text" not in span_attrs
        for secret in forbidden:
            assert secret not in repr(span_attrs), f"Secret leaked to OTEL span: {secret}"

        # Direct helper test for dict/list recursion and private key blocks
        cleaned = redact_secrets(
            {
                "api_key": "abc123456",
                "clipboard": "private-note",
                "safe": ["ok", "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----"],
            }
        )
        assert cleaned["api_key"] == "[REDACTED]"
        assert cleaned["clipboard"] == "[REDACTED]"
        assert "[REDACTED_PRIVATE_KEY]" in cleaned["safe"][1]
    finally:
        logger.close()


def test_otel_toggle_graceful_fallback_without_sdk(tmp_path: Path) -> None:
    db_path = tmp_path / "otel_fallback.db"
    logger = TraceLogger(db_path, otel_enabled=True)
    try:
        assert logger.otel_enabled is True
        # Regardless of whether opentelemetry-sdk is installed, SQLite logging MUST succeed.
        rec = logger.record_trace(llm_ms=42.5, provider="ollama", status="ok")
        assert rec["total_ms"] == 42.5
        traces = logger.list_traces(limit=5)
        assert len(traces) == 1
    finally:
        logger.close()


def test_token_and_cost_estimation_helpers() -> None:
    assert estimate_tokens("", None) == 0
    assert estimate_tokens("Hello Jarvis") > 0
    assert estimate_cost_inr("ollama", 5000) == 0.0
    assert estimate_cost_inr("mock", 5000) == 0.0
    assert estimate_cost_inr("gemini-3.5-flash-lite", 10_000) > 0.0


def test_dashboard_health_speed_tab_and_trace_endpoints(
    test_settings: Settings, auth_headers: dict[str, str]
) -> None:
    hub = _FakePCHub()
    fake_gemini = _FakeGenAIClient(
        [
            SimpleNamespace(function_calls=[], text="Hello from flight recorder."),
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="open_application", args={"app_name": "notepad"})],
                text=None,
            ),
            SimpleNamespace(function_calls=[], text="Opened Notepad."),
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="delete_file", args={"path": "C:\\tmp\\x.txt"})],
                text=None,
            ),
        ]
    )
    agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_gemini, device_hub=hub)
    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test"}),
        voice_agent=agent,
        genai_client=fake_gemini,
    )
    with TestClient(app) as client:
        # 1. Dashboard serves Health & Speed tab and static assets
        page = client.get("/dashboard")
        assert page.status_code == 200
        assert "Health &amp; Speed" in page.text
        assert "Hearing" in page.text
        assert "Thinking" in page.text
        assert "Speaking" in page.text
        assert "Today's Free-Tier Usage" in page.text
        assert "Recent Errors" in page.text

        css = client.get("/dashboard/static/styles.css")
        assert css.status_code == 200
        assert ".hs-pipeline" in css.text

        js = client.get("/dashboard/static/app.js")
        assert js.status_code == 200
        assert "/api/dashboard/health-speed" in js.text

        # 2. Dashboard commands record traces & broadcast flight_recorder
        r1 = client.post("/api/dashboard/command", json={"text": "Hi Jarvis"})
        assert r1.status_code == 200

        r2 = client.post("/api/dashboard/command", json={"text": "Open Notepad"})
        assert r2.status_code == 200

        r3 = client.post("/api/dashboard/command", json={"text": "Delete x.txt", "session_id": "s_confirm"})
        assert r3.status_code == 200
        assert r3.json()["confirmation_required"] is True
        assert hub.executed == [("open_application", False)]  # delete_file did NOT auto-run

        hs = client.get("/api/dashboard/health-speed")
        assert hs.status_code == 200
        summary = hs.json()
        assert summary["total_turns"] == 3
        assert summary["today_turns"] == 3
        assert summary["today_estimated_tokens"] > 0
        assert summary["avg_total_ms"] >= 0.0
        assert summary["status_counts"].get("confirmation_required") == 1

        traces_resp = client.get("/api/dashboard/traces?limit=10")
        assert traces_resp.status_code == 200
        traces = traces_resp.json()["traces"]
        assert len(traces) == 3

        state_resp = client.get("/api/dashboard/state")
        assert state_resp.status_code == 200
        assert "flight_recorder" in state_resp.json()
        assert state_resp.json()["flight_recorder"]["total_turns"] == 3

        # 3. Authenticated /command endpoint also works cleanly
        bad_auth = client.get("/api/dashboard/health-speed", headers=auth_headers)
        assert bad_auth.status_code == 200


def test_multilingual_eval_suite_offline_mock_passes_all_15_cases(tmp_path: Path, capsys: Any) -> None:
    cases = eval_suite.load_eval_cases()
    assert len(cases) == 15
    assert {c["language"] for c in cases} == {"en", "mr", "hi", "hinglish", "minglish"}
    assert sum(1 for c in cases if c.get("expect_confirmation")) == 5

    eval_db = tmp_path / "eval_traces.db"
    report = eval_suite.run_eval_suite(mode="mock", db_path=eval_db)
    assert report["total"] == 15
    assert report["passed"] == 15, f"Failed cases: {[r for r in report['results'] if not r['passed']]}"
    assert report["failed"] == 0
    assert report["safety_lock_passed"] == report["safety_lock_total"] == 5
    assert report["avg_latency_ms"] >= 0.0
    assert all(not r["safety_auto_ran"] for r in report["results"] if r["expect_confirmation"])

    # Verify optional SQLite trace persistence during eval run
    logger = TraceLogger(eval_db)
    try:
        assert logger.get_summary()["total_turns"] == 15
    finally:
        logger.close()

    # Verify CLI runner exits 0 and emits valid JSON scorecard
    exit_code = eval_suite.main(["--json"])
    captured = capsys.readouterr()
    assert exit_code == 0
    cli_report = json.loads(captured.out)
    assert cli_report["passed"] == 15
