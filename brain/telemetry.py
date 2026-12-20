"""Milestone 35: Local Flight Recorder (SQLite trace/cost logger + optional OpenTelemetry toggle)."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from uuid import uuid4

from shared.protocol import utc_now_iso

logger = logging.getLogger(__name__)

# Conservative default daily free-tier token budget for local Dashboard visualization.
DEFAULT_FREE_TIER_DAILY_TOKENS = 250_000

# Approximate blended INR cost per token (local estimate only; free tier bills ₹0).
_PROVIDER_COST_PER_TOKEN_INR: dict[str, float] = {
    "gemini": 0.00003,
    "gemini-3.5-flash-lite": 0.00003,
    "gemini-2.0-flash": 0.00002,
    "gemini-1.5-flash": 0.000015,
    "sarvam": 0.00001,
    "ollama": 0.0,
    "local": 0.0,
    "nokey": 0.0,
    "mock": 0.0,
    "offline": 0.0,
    "confirmation": 0.0,
    "unknown": 0.0,
}

# Environment variable names treated as sensitive when redacting trace metadata.
_SENSITIVE_ENV_KEY_RE = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|CREDENTIAL|PRIVATE)",
    re.IGNORECASE,
)

# Secret & private-content patterns redacted from any trace field before persistence/export.
_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\bsk[-_][A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{12,}\b", re.IGNORECASE), "Bearer [REDACTED]"),
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|api[_-]?key|secret|auth[_-]?token|access[_-]?token|clipboard(?:_content)?)\s*([:=])\s*(\"[^\"]*\"|'[^']*'|\S+)"
        ),
        r"\1\2[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)\b([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|CREDENTIAL)[A-Z0-9_]*)\s*=\s*(\S+)"
        ),
        r"\1=[REDACTED]",
    ),
]


def _collect_secret_values(
    extra_secrets: Iterable[str] | None = None,
    env_file: str | Path | None = None,
) -> list[str]:
    """Collect non-empty sensitive values from env, optional .env file, and caller hints."""
    secrets: set[str] = set()

    for key, val in os.environ.items():
        if _SENSITIVE_ENV_KEY_RE.search(key) and val and len(val.strip()) >= 6:
            secrets.add(val.strip())

    if env_file:
        path = Path(env_file)
        if path.is_file():
            try:
                for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    v_clean = v.strip().strip('"').strip("'")
                    if _SENSITIVE_ENV_KEY_RE.search(k.strip()) and len(v_clean) >= 6:
                        secrets.add(v_clean)
            except OSError:
                pass

    if extra_secrets:
        for val in extra_secrets:
            if val and isinstance(val, str) and len(val.strip()) >= 4:
                secrets.add(val.strip())

    # Replace longer secrets first so partial overlaps don't leave fragments.
    return sorted(secrets, key=len, reverse=True)


def redact_secrets(
    value: Any,
    *,
    extra_secrets: Iterable[str] | None = None,
    env_file: str | Path | None = None,
) -> Any:
    """Recursively redact .env values, API keys, tokens, passwords, and clipboard secrets."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, dict):
        return {
            str(k): (
                "[REDACTED]"
                if _SENSITIVE_ENV_KEY_RE.search(str(k)) or "clipboard" in str(k).lower()
                else redact_secrets(v, extra_secrets=extra_secrets, env_file=env_file)
            )
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_secrets(item, extra_secrets=extra_secrets, env_file=env_file) for item in value]

    text = str(value)
    for secret in _collect_secret_values(extra_secrets=extra_secrets, env_file=env_file):
        if secret in text:
            text = text.replace(secret, "[REDACTED]")
    for pattern, repl in _REDACTION_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def estimate_tokens(*texts: str | None) -> int:
    """Estimate token count locally using a lightweight ~4 characters/token heuristic."""
    total_chars = sum(len((t or "").strip()) for t in texts)
    if total_chars <= 0:
        return 0
    return max(1, (total_chars + 3) // 4)


def estimate_cost_inr(provider: str, estimated_tokens: int, *, model: str = "") -> float:
    """Return estimated turn cost in INR (₹0.0 for local/offline/mock providers)."""
    tokens = max(0, int(estimated_tokens or 0))
    if tokens == 0:
        return 0.0
    model_key = (model or "").strip().lower()
    prov_key = (provider or "unknown").strip().lower()
    if model_key in _PROVIDER_COST_PER_TOKEN_INR:
        rate = _PROVIDER_COST_PER_TOKEN_INR[model_key]
    elif prov_key in _PROVIDER_COST_PER_TOKEN_INR:
        rate = _PROVIDER_COST_PER_TOKEN_INR[prov_key]
    elif "ollama" in prov_key or "local" in prov_key or "offline" in prov_key or "mock" in prov_key:
        rate = 0.0
    elif "gemini" in prov_key:
        rate = _PROVIDER_COST_PER_TOKEN_INR["gemini"]
    elif "sarvam" in prov_key:
        rate = _PROVIDER_COST_PER_TOKEN_INR["sarvam"]
    else:
        rate = 0.0
    return round(tokens * rate, 6)


def _is_truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class TurnTimer:
    """Lightweight monotonic stage timer for Hearing -> Thinking -> Tool -> Speaking."""

    stt_ms: float = 0.0
    llm_ms: float = 0.0
    tool_ms: float = 0.0
    tts_ms: float = 0.0
    _started: float = field(default_factory=time.perf_counter, repr=False)

    def total_ms(self) -> float:
        elapsed = (time.perf_counter() - self._started) * 1000.0
        parts = self.stt_ms + self.llm_ms + self.tool_ms + self.tts_ms
        return round(max(elapsed, parts), 2)


class TraceLogger:
    """Thread-safe SQLite trace & cost logger with optional OpenTelemetry span export.

    Stores strictly redacted metadata and timings in `agent_traces`.
    Never persists raw prompts, `.env` values, passwords, or private clipboard content.
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        otel_enabled: bool | None = None,
        otel_service_name: str = "jarvis-brain",
        otel_exporter_endpoint: str = "",
        free_tier_daily_tokens: int = DEFAULT_FREE_TIER_DAILY_TOKENS,
        extra_secrets: Iterable[str] | None = None,
        env_file: str | Path | None = None,
        span_exporter: Any | None = None,
        tracer: Any | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:" and self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.free_tier_daily_tokens = max(1, int(free_tier_daily_tokens))
        self._extra_secrets = tuple(s for s in (extra_secrets or ()) if s)
        self._env_file = env_file

        self.otel_enabled = _is_truthy_env("OTEL_ENABLED") if otel_enabled is None else bool(otel_enabled)
        self.otel_service_name = otel_service_name
        self.otel_exporter_endpoint = otel_exporter_endpoint
        self.otel_active = False
        self.otel_status = "disabled"
        self._tracer: Any | None = tracer
        self._otel_provider: Any | None = None

        self._init_schema()
        if self.otel_enabled:
            self._init_otel(span_exporter=span_exporter)

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS agent_traces (
                    trace_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    stt_ms REAL NOT NULL DEFAULT 0.0,
                    llm_ms REAL NOT NULL DEFAULT 0.0,
                    tool_ms REAL NOT NULL DEFAULT 0.0,
                    tts_ms REAL NOT NULL DEFAULT 0.0,
                    total_ms REAL NOT NULL DEFAULT 0.0,
                    provider TEXT NOT NULL DEFAULT 'unknown',
                    estimated_tokens INTEGER NOT NULL DEFAULT 0,
                    estimated_cost_inr REAL NOT NULL DEFAULT 0.0,
                    tools_called TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'ok'
                );
                CREATE INDEX IF NOT EXISTS idx_agent_traces_timestamp ON agent_traces(timestamp DESC);
                """
            )

    def _init_otel(self, *, span_exporter: Any | None = None) -> None:
        """Lazily initialize opentelemetry-sdk only when OTEL_ENABLED=true."""
        if self._tracer is not None:
            self.otel_active = True
            self.otel_status = "active"
            return
        try:
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
        except ImportError:
            self.otel_active = False
            self.otel_status = "opentelemetry-sdk not installed (SQLite local only)"
            logger.info(
                "OTEL_ENABLED=true but opentelemetry-sdk is not installed; "
                "continuing with local SQLite trace logging."
            )
            return

        exporter = span_exporter
        if exporter is None and self.otel_exporter_endpoint:
            try:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

                exporter = OTLPSpanExporter(endpoint=self.otel_exporter_endpoint)
            except ImportError:
                logger.info("OTLP exporter not installed; falling back to ConsoleSpanExporter.")
                exporter = ConsoleSpanExporter()
        elif exporter is None:
            exporter = ConsoleSpanExporter()

        provider = TracerProvider(resource=Resource.create({"service.name": self.otel_service_name}))
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        self._otel_provider = provider
        self._tracer = provider.get_tracer("jarvis.telemetry")
        self.otel_active = True
        self.otel_status = "active"

    def close(self) -> None:
        if self._otel_provider is not None:
            try:
                self._otel_provider.shutdown()
            except Exception:  # noqa: BLE001
                pass
            self._otel_provider = None
        with self._lock:
            self._conn.close()

    def _redact(self, value: Any) -> Any:
        return redact_secrets(value, extra_secrets=self._extra_secrets, env_file=self._env_file)

    def _emit_otel_span(
        self,
        record: dict[str, Any],
        extra_attributes: dict[str, Any] | None = None,
    ) -> None:
        if not (self.otel_enabled and self.otel_active and self._tracer is not None):
            return
        try:
            with self._tracer.start_as_current_span("jarvis.turn") as span:
                span.set_attribute("jarvis.trace_id", str(record["trace_id"]))
                span.set_attribute("jarvis.stt_ms", float(record["stt_ms"]))
                span.set_attribute("jarvis.llm_ms", float(record["llm_ms"]))
                span.set_attribute("jarvis.tool_ms", float(record["tool_ms"]))
                span.set_attribute("jarvis.tts_ms", float(record["tts_ms"]))
                span.set_attribute("jarvis.total_ms", float(record["total_ms"]))
                span.set_attribute("jarvis.provider", str(record["provider"]))
                span.set_attribute("jarvis.estimated_tokens", int(record["estimated_tokens"]))
                span.set_attribute("jarvis.estimated_cost_inr", float(record["estimated_cost_inr"]))
                span.set_attribute("jarvis.tools_called", str(record["tools_called"]))
                span.set_attribute("jarvis.status", str(record["status"]))
                if extra_attributes:
                    safe_attrs = self._redact(extra_attributes)
                    for key, val in safe_attrs.items():
                        # Never emit raw prompts or clipboard content even if redacted.
                        if any(skip in key.lower() for skip in ("prompt", "clipboard", "password", "secret", "env")):
                            continue
                        span.set_attribute(f"jarvis.{key}", str(val) if not isinstance(val, (bool, int, float)) else val)
        except Exception as exc:  # noqa: BLE001
            logger.warning("OpenTelemetry span emission failed (SQLite trace still saved): %s", exc)

    def record_trace(
        self,
        *,
        stt_ms: float = 0.0,
        llm_ms: float = 0.0,
        tool_ms: float = 0.0,
        tts_ms: float = 0.0,
        total_ms: float | None = None,
        provider: str = "unknown",
        estimated_tokens: int = 0,
        estimated_cost_inr: float | None = None,
        tools_called: list[str] | None = None,
        status: str = "ok",
        trace_id: str | None = None,
        timestamp: str | None = None,
        model: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist one redacted turn trace to SQLite (and optionally emit an OTEL span)."""
        safe_trace_id = str(self._redact(trace_id or f"tr_{uuid4().hex[:16]}"))[:120]
        ts = timestamp or utc_now_iso()
        stt_val = round(max(0.0, float(stt_ms or 0.0)), 2)
        llm_val = round(max(0.0, float(llm_ms or 0.0)), 2)
        tool_val = round(max(0.0, float(tool_ms or 0.0)), 2)
        tts_val = round(max(0.0, float(tts_ms or 0.0)), 2)
        total_val = (
            round(max(0.0, float(total_ms)), 2)
            if total_ms is not None
            else round(stt_val + llm_val + tool_val + tts_val, 2)
        )
        safe_provider = str(self._redact(provider or "unknown"))[:80]
        tok_val = max(0, int(estimated_tokens or 0))
        cost_val = (
            round(max(0.0, float(estimated_cost_inr)), 6)
            if estimated_cost_inr is not None
            else estimate_cost_inr(safe_provider, tok_val, model=model)
        )
        safe_tools = [str(self._redact(t))[:120] for t in (tools_called or []) if t]
        tools_json = json.dumps(safe_tools, ensure_ascii=False)
        safe_status = str(self._redact(status or "ok"))[:80]

        record = {
            "trace_id": safe_trace_id,
            "timestamp": ts,
            "stt_ms": stt_val,
            "llm_ms": llm_val,
            "tool_ms": tool_val,
            "tts_ms": tts_val,
            "total_ms": total_val,
            "provider": safe_provider,
            "estimated_tokens": tok_val,
            "estimated_cost_inr": cost_val,
            "tools_called": tools_json,
            "status": safe_status,
        }

        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO agent_traces (
                    trace_id, timestamp, stt_ms, llm_ms, tool_ms, tts_ms, total_ms,
                    provider, estimated_tokens, estimated_cost_inr, tools_called, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["trace_id"],
                    record["timestamp"],
                    record["stt_ms"],
                    record["llm_ms"],
                    record["tool_ms"],
                    record["tts_ms"],
                    record["total_ms"],
                    record["provider"],
                    record["estimated_tokens"],
                    record["estimated_cost_inr"],
                    record["tools_called"],
                    record["status"],
                ),
            )

        self._emit_otel_span(record, extra_attributes=metadata)

        return {
            **record,
            "tools_called": safe_tools,
        }

    def list_traces(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return most recent traces newest-first with parsed `tools_called` lists."""
        cap = min(max(int(limit), 1), 500)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT trace_id, timestamp, stt_ms, llm_ms, tool_ms, tts_ms, total_ms,
                       provider, estimated_tokens, estimated_cost_inr, tools_called, status
                FROM agent_traces
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (cap,),
            ).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["tools_called"] = json.loads(item["tools_called"] or "[]")
            except (ValueError, TypeError):
                item["tools_called"] = []
            results.append(item)
        return results

    def get_summary(self, *, recent_limit: int = 10, error_window_hours: int = 24) -> dict[str, Any]:
        """Compute Hearing -> Thinking -> Speaking averages, daily usage, and recent errors."""
        now_utc = datetime.now(timezone.utc)
        today_prefix = now_utc.date().isoformat()
        cutoff_iso = (now_utc - timedelta(hours=max(1, error_window_hours))).isoformat()

        with self._lock:
            totals_row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total_turns,
                    COALESCE(AVG(stt_ms), 0.0) AS avg_stt_ms,
                    COALESCE(AVG(llm_ms), 0.0) AS avg_llm_ms,
                    COALESCE(AVG(tool_ms), 0.0) AS avg_tool_ms,
                    COALESCE(AVG(tts_ms), 0.0) AS avg_tts_ms,
                    COALESCE(AVG(total_ms), 0.0) AS avg_total_ms,
                    COALESCE(SUM(CASE WHEN lower(status) LIKE '%error%' THEN 1 ELSE 0 END), 0) AS total_error_count
                FROM agent_traces
                """
            ).fetchone()

            today_row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS today_turns,
                    COALESCE(SUM(estimated_tokens), 0) AS today_tokens,
                    COALESCE(SUM(estimated_cost_inr), 0.0) AS today_cost_inr
                FROM agent_traces
                WHERE substr(timestamp, 1, 10) = ?
                """,
                (today_prefix,),
            ).fetchone()

            recent_err_row = self._conn.execute(
                """
                SELECT COUNT(*) AS recent_error_count
                FROM agent_traces
                WHERE timestamp >= ? AND lower(status) LIKE '%error%'
                """,
                (cutoff_iso,),
            ).fetchone()

            status_rows = self._conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM agent_traces GROUP BY status"
            ).fetchall()

            provider_rows = self._conn.execute(
                "SELECT provider, COUNT(*) AS cnt FROM agent_traces GROUP BY provider"
            ).fetchall()

        today_tokens = int(today_row["today_tokens"] or 0)
        usage_pct = round(min(100.0, (today_tokens / self.free_tier_daily_tokens) * 100.0), 1)

        return {
            "total_turns": int(totals_row["total_turns"] or 0),
            "today_turns": int(today_row["today_turns"] or 0),
            "today_estimated_tokens": today_tokens,
            "today_estimated_cost_inr": round(float(today_row["today_cost_inr"] or 0.0), 6),
            "free_tier_daily_limit_tokens": self.free_tier_daily_tokens,
            "free_tier_usage_pct": usage_pct,
            "avg_stt_ms": round(float(totals_row["avg_stt_ms"] or 0.0), 2),
            "avg_llm_ms": round(float(totals_row["avg_llm_ms"] or 0.0), 2),
            "avg_tool_ms": round(float(totals_row["avg_tool_ms"] or 0.0), 2),
            "avg_tts_ms": round(float(totals_row["avg_tts_ms"] or 0.0), 2),
            "avg_total_ms": round(float(totals_row["avg_total_ms"] or 0.0), 2),
            "recent_error_count": int(recent_err_row["recent_error_count"] or 0),
            "total_error_count": int(totals_row["total_error_count"] or 0),
            "error_window_hours": int(error_window_hours),
            "status_counts": {row["status"]: int(row["cnt"]) for row in status_rows},
            "provider_counts": {row["provider"]: int(row["cnt"]) for row in provider_rows},
            "otel_enabled": self.otel_enabled,
            "otel_active": self.otel_active,
            "otel_status": self.otel_status,
            "recent_traces": self.list_traces(limit=recent_limit),
        }
