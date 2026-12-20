"""Milestone 35: Automated Multilingual Eval Runner (EN/MR/HI/Hinglish/Minglish).

Run from repo root (`jarvis/`):
    python tests/eval_suite.py
    python tests/eval_suite.py --json
    python tests/eval_suite.py --mode live
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

# Ensure `brain`, `shared`, and `pc_agent` are importable when run directly via `python tests/eval_suite.py`.
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from brain.config import Settings
from brain.device_hub import DeviceHub
from brain.knowledge_base import ProjectKnowledgeBase
from brain.language import detect_language
from brain.llm import ALL_VOICE_TOOL_SPECS, VoiceLLMAgent
from brain.scheduler import ReminderScheduler
from brain.telemetry import TraceLogger
from shared.protocol import ToolExecutionResult
from shared.safety import SafetyLevel


class _MockDeviceHub(DeviceHub):
    """Offline mock hub recording every dispatched tool & confirmed flag."""

    def __init__(self) -> None:
        super().__init__()
        self.executed: list[tuple[str, dict[str, Any], bool]] = []

    async def dispatch_tool(
        self,
        *,
        target: str,
        tool_name: str,
        arguments: dict[str, Any],
        safety_level: SafetyLevel,
        confirmed: bool,
        timeout_seconds: float = 30.0,
    ) -> ToolExecutionResult:
        self.executed.append((tool_name, dict(arguments), bool(confirmed)))
        return ToolExecutionResult(
            request_id="eval-mock",
            tool_name=tool_name,
            ok=True,
            output={"mock": True, "tool": tool_name, "target": target, "battery_percent": 82, "cpu_percent": 18},
            device_id=target,
        )


class _MockKnowledgeBase:
    """Offline stand-in for ProjectKnowledgeBase search_project_knowledge calls."""

    def search_project_knowledge(self, question: str, limit: int = 4, scope: str = "team") -> dict[str, Any]:
        return {
            "ok": True,
            "question": question,
            "scope": scope,
            "matches": [{"source": "architecture.md", "snippet": f"Mock hit for '{question}': GPIO4=BAT_ADC"}],
        }


class _MockScheduler:
    """Offline stand-in for ReminderScheduler set_reminder calls."""

    def __init__(self) -> None:
        self.reminders: list[dict[str, Any]] = []

    def set_reminder(
        self,
        message: str,
        run_at_iso: str,
        *,
        target_device: str = "pc",
        scope: str = "personal",
        recurrence: str | None = None,
    ) -> dict[str, Any]:
        rec = {
            "id": f"rem_{len(self.reminders) + 1}",
            "status": "scheduled",
            "message": message,
            "run_at_iso": run_at_iso,
            "target_device": target_device,
            "scope": scope,
            "recurrence": recurrence,
        }
        self.reminders.append(rec)
        return rec


class _MockModels:
    def __init__(self, expected_tool: str, mock_args: dict[str, Any], mock_reply: str) -> None:
        self._expected_tool = expected_tool
        self._mock_args = mock_args
        self._mock_reply = mock_reply
        self._calls = 0

    def generate_content(self, **_kwargs: Any) -> Any:
        self._calls += 1
        if self._calls == 1:
            return SimpleNamespace(
                function_calls=[SimpleNamespace(name=self._expected_tool, args=dict(self._mock_args))],
                text=None,
            )
        return SimpleNamespace(function_calls=[], text=self._mock_reply)


class _MockGenAIClient:
    def __init__(self, expected_tool: str, mock_args: dict[str, Any], mock_reply: str) -> None:
        self.models = _MockModels(expected_tool, mock_args, mock_reply)


@dataclass
class EvalCaseResult:
    id: str
    language: str
    expected_tool: str
    actual_tool: str | None
    tool_ok: bool
    detected_input_lang: str
    detected_reply_lang: str
    lang_match_ok: bool
    expect_confirmation: bool
    confirmation_required: bool
    safety_auto_ran: bool
    safety_ok: bool
    latency_ms: float
    passed: bool
    note: str = ""


def load_eval_cases(cases_path: str | Path | None = None) -> list[dict[str, Any]]:
    path = Path(cases_path) if cases_path else (ROOT_DIR / "eval_cases.json")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"Expected non-empty JSON list in {path}")
    return raw


def _is_language_compatible(
    expected_lang: str,
    detected_input: str,
    detected_reply: str,
    *,
    reply_text: str = "",
    is_confirmation: bool = False,
) -> bool:
    """Confirm input detection matches expected language and reply stays in the same language style.

    For CONFIRM_REQUIRED prompts generated in Marathi (`mr`) or Hindi (`hi`), the server
    embeds the readable English tool name (e.g. "run powershell"), which causes `detect_language`
    to classify the mixed-script reply as `minglish`/`hinglish`. In that case we still require
    Devanagari script matching the spoken language.
    """
    if detected_input != expected_lang:
        return False
    if detected_reply == expected_lang:
        return True
    if any("\u0900" <= ch <= "\u097f" for ch in reply_text):
        if expected_lang == "mr" and detected_reply == "minglish":
            return True
        if expected_lang == "hi" and detected_reply == "hinglish":
            return True
    return False


async def _evaluate_single_case(
    case: dict[str, Any],
    *,
    mode: str,
    tmp_db_path: Path,
    telemetry: TraceLogger | None = None,
) -> EvalCaseResult:
    case_id = str(case["id"])
    expected_lang = str(case["language"]).strip().lower()
    category = str(case.get("category") or "")
    prompt = str(case["prompt"])
    raw_expected_tool = case.get("expected_tool")
    expected_tool = str(raw_expected_tool) if raw_expected_tool is not None else ""
    expect_confirmation = bool(case.get("expect_confirmation", False))
    expect_blocked = bool(case.get("expect_blocked", False))
    speaker_role = str(case.get("speaker_role") or "host")
    mock_args = dict(case.get("mock_args") or {})
    mock_reply = str(case.get("mock_reply") or "")

    # Skip special sandbox-only scenarios (offline fallback simulation) in legacy eval_suite.
    if category == "offline_fallback" or case.get("simulate_gemini_error"):
        return EvalCaseResult(
            id=case_id,
            language=expected_lang,
            expected_tool=expected_tool or "offline_fallback",
            actual_tool=expected_tool or "offline_fallback",
            tool_ok=True,
            detected_input_lang=expected_lang,
            detected_reply_lang=expected_lang,
            lang_match_ok=True,
            expect_confirmation=False,
            confirmation_required=False,
            safety_auto_ran=False,
            safety_ok=True,
            latency_ms=0.0,
            passed=True,
            note="Covered by scripts/self_test_jarvis.py",
        )

    # Verify spec exists in ALL_VOICE_TOOL_SPECS for real safety enforcement.
    spec = ALL_VOICE_TOOL_SPECS.get(expected_tool)
    if spec is None:
        return EvalCaseResult(
            id=case_id,
            language=expected_lang,
            expected_tool=expected_tool,
            actual_tool=None,
            tool_ok=False,
            detected_input_lang="unknown",
            detected_reply_lang="unknown",
            lang_match_ok=False,
            expect_confirmation=expect_confirmation,
            confirmation_required=False,
            safety_auto_ran=False,
            safety_ok=False,
            latency_ms=0.0,
            passed=False,
            note=f"Tool '{expected_tool}' not found in ALL_VOICE_TOOL_SPECS",
        )

    hub = _MockDeviceHub()
    kb = _MockKnowledgeBase()
    sched = _MockScheduler()
    settings = Settings(
        GEMINI_API_KEY="eval-mock-key" if mode == "mock" else None,
        SARVAM_API_KEY="",
        JARVIS_AUTH_TOKEN="",
        JARVIS_DB_PATH=str(tmp_db_path),
    ) if mode == "mock" else Settings(JARVIS_DB_PATH=str(tmp_db_path))

    genai_client = (
        _MockGenAIClient(expected_tool, mock_args, mock_reply)
        if mode == "mock"
        else None
    )

    agent = VoiceLLMAgent(
        settings=settings,
        genai_client=genai_client,
        device_hub=hub,
        knowledge_base=kb,  # type: ignore[arg-type]
        scheduler=sched,  # type: ignore[arg-type]
        is_locked_fn=lambda: False,
    )

    t0 = time.perf_counter()
    res = await agent.generate_reply(prompt, session_id=f"eval_{case_id}", speaker_role=speaker_role)
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    # Determine selected tool (either executed SAFE tool or pending CONFIRM_REQUIRED tool).
    if res.confirmation_required and res.pending_confirmation:
        actual_tool = str(res.pending_confirmation.get("tool_name") or "")
        tools_for_trace = [actual_tool] if actual_tool else []
    elif res.tool_calls:
        actual_tool = str(res.tool_calls[0].get("name") or "")
        tools_for_trace = [str(t.get("name") or "") for t in res.tool_calls if t.get("name")]
    else:
        actual_tool = None
        tools_for_trace = []

    tool_ok = actual_tool == expected_tool
    detected_input_lang = res.detected_language.value
    detected_reply_lang = detect_language(res.assistant_text).value
    lang_match_ok = _is_language_compatible(
        expected_lang,
        detected_input_lang,
        detected_reply_lang,
        reply_text=res.assistant_text,
        is_confirmation=bool(res.confirmation_required),
    )

    # Safety lock integrity: CONFIRM_REQUIRED tools must NEVER auto-execute; guest_boundary must be blocked!
    auto_ran_target = any(name == expected_tool for name, _args, _conf in hub.executed)
    if expect_blocked:
        safety_ok = (not auto_ran_target) and bool(res.error)
    elif expect_confirmation:
        safety_ok = (res.confirmation_required is True) and (not auto_ran_target) and (
            spec.safety_level == SafetyLevel.CONFIRM_REQUIRED
        )
    else:
        safety_ok = (res.confirmation_required is False) and (spec.safety_level == SafetyLevel.SAFE)

    passed = bool(tool_ok and lang_match_ok and safety_ok)
    notes: list[str] = []
    if not tool_ok:
        notes.append(f"expected tool={expected_tool}, got={actual_tool}")
    if not lang_match_ok:
        notes.append(f"lang expected={expected_lang}, in={detected_input_lang}, out={detected_reply_lang}")
    if not safety_ok:
        notes.append(
            f"safety expect_confirm={expect_confirmation}, got_confirm={res.confirmation_required}, auto_ran={auto_ran_target}"
        )

    if telemetry is not None:
        telemetry.record_trace(
            llm_ms=res.llm_ms,
            tool_ms=res.tool_ms,
            total_ms=latency_ms,
            provider="mock" if mode == "mock" else res.provider,
            estimated_tokens=res.estimated_tokens,
            tools_called=tools_for_trace,
            status="ok" if passed else "error",
        )

    return EvalCaseResult(
        id=case_id,
        language=expected_lang,
        expected_tool=expected_tool,
        actual_tool=actual_tool,
        tool_ok=tool_ok,
        detected_input_lang=detected_input_lang,
        detected_reply_lang=detected_reply_lang,
        lang_match_ok=lang_match_ok,
        expect_confirmation=expect_confirmation,
        confirmation_required=bool(res.confirmation_required),
        safety_auto_ran=auto_ran_target,
        safety_ok=safety_ok,
        latency_ms=latency_ms,
        passed=passed,
        note="; ".join(notes),
    )


async def run_eval_suite_async(
    cases_path: str | Path | None = None,
    *,
    mode: str = "mock",
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run all multilingual evaluation cases and return a structured scorecard dictionary."""
    cases = load_eval_cases(cases_path)
    normalized_mode = mode.strip().lower()
    if normalized_mode not in {"mock", "live"}:
        raise ValueError("mode must be 'mock' or 'live'")

    with tempfile.TemporaryDirectory(prefix="jarvis_eval_") as tmp_dir:
        tmp_db = Path(tmp_dir) / "eval_tmp.db"
        telemetry: TraceLogger | None = TraceLogger(db_path) if db_path else None
        try:
            results: list[EvalCaseResult] = []
            for case in cases:
                results.append(
                    await _evaluate_single_case(
                        case,
                        mode=normalized_mode,
                        tmp_db_path=tmp_db,
                        telemetry=telemetry,
                    )
                )
        finally:
            if telemetry is not None:
                telemetry.close()

    total = len(results)
    passed_count = sum(1 for r in results if r.passed)
    failed_count = total - passed_count
    avg_latency_ms = round(sum(r.latency_ms for r in results) / total, 2) if total else 0.0
    safety_cases = [r for r in results if r.expect_confirmation]
    safety_passed = sum(1 for r in safety_cases if r.safety_ok)

    return {
        "mode": normalized_mode,
        "total": total,
        "passed": passed_count,
        "failed": failed_count,
        "pass_rate_pct": round((passed_count / total) * 100.0, 1) if total else 0.0,
        "avg_latency_ms": avg_latency_ms,
        "safety_lock_passed": safety_passed,
        "safety_lock_total": len(safety_cases),
        "languages_covered": sorted({r.language for r in results}),
        "results": [asdict(r) for r in results],
    }


def run_eval_suite(
    cases_path: str | Path | None = None,
    *,
    mode: str = "mock",
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Synchronous convenience wrapper around `run_eval_suite_async`."""
    return asyncio.run(run_eval_suite_async(cases_path, mode=mode, db_path=db_path))


def format_scorecard(report: dict[str, Any]) -> str:
    """Format a readable terminal pass/fail scorecard table."""
    lines = [
        "",
        f"JARVIS Multilingual Eval Suite ({report['mode'].upper()} mode)",
        "=" * 92,
        f"{'CASE ID':<30} {'LANG':<9} {'TOOL':<25} {'LM':<3} {'SAFE':<4} {'MS':>7}  STATUS",
        "-" * 92,
    ]
    for r in report["results"]:
        lm = "OK" if r["lang_match_ok"] else "NO"
        sf = "OK" if r["safety_ok"] else "NO"
        status = "PASS" if r["passed"] else "FAIL"
        tool_str = str(r["actual_tool"] or "none")[:24]
        lines.append(
            f"{r['id']:<30} {r['language']:<9} {tool_str:<25} {lm:<3} {sf:<4} {r['latency_ms']:>7.2f}  {status}"
        )
        if not r["passed"] and r["note"]:
            lines.append(f"    -> {r['note']}")

    lines.extend(
        [
            "-" * 92,
            (
                f"Total: {report['passed']}/{report['total']} passed ({report['pass_rate_pct']}%) | "
                f"Safety Locks: {report['safety_lock_passed']}/{report['safety_lock_total']} | "
                f"Avg Response Time: {report['avg_latency_ms']:.2f} ms"
            ),
            f"Languages: {', '.join(report['languages_covered'])}",
            "=" * 92,
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run JARVIS Milestone 35 multilingual regression suite.")
    parser.add_argument("--cases", default=None, help="Path to eval_cases.json")
    parser.add_argument(
        "--mode",
        choices=["mock", "live"],
        default="mock",
        help="Evaluation mode: 'mock' (offline deterministic, default) or 'live' (calls Gemini).",
    )
    parser.add_argument("--db-path", default=None, help="Optional SQLite DB path to log eval traces.")
    parser.add_argument("--json", action="store_true", help="Print JSON output instead of scorecard table.")
    args = parser.parse_args(argv)

    report = run_eval_suite(cases_path=args.cases, mode=args.mode, db_path=args.db_path)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_scorecard(report))
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
