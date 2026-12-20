"""Milestone 32: Checkpointed, sandboxed Overnight Delegation runner."""

from __future__ import annotations

import ast
import asyncio
import csv
import json
import logging
import math
import operator
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import uuid4

from brain.sandbox import _is_docker_available, validate_script_ast
from pc_agent.tools.file_share import resolve_safe_shared_path
from shared.protocol import utc_now_iso

logger = logging.getLogger(__name__)

LOCAL_TZ = timezone(timedelta(hours=5, minutes=30))

DEFAULT_OVERNIGHT_MAX_STEPS = 15
DEFAULT_OVERNIGHT_MAX_MINUTES = 45
MIN_PLAN_STEPS = 3
MAX_PLAN_STEPS = 8

# Strictly locked tool allowlist inside the overnight execution box
OVERNIGHT_ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "list_shared_files_readonly",
        "read_shared_file_readonly",
        "run_analysis_script",
    }
)

# Explicit high-risk tools that must never run inside overnight jobs
OVERNIGHT_FORBIDDEN_TOOLS: frozenset[str] = frozenset(
    {
        "run_powershell",
        "pc_run_powershell",
        "delete_file",
        "pc_delete_file",
        "web_search_summary",
        "browser_open_url",
        "browser_search",
        "browser_extract_text",
        "pc_open_url",
        "pc_browser_navigate",
        "pc_send_email",
        "android_send_sms",
        "android_send_whatsapp",
        "android_place_call",
        "android_upi_payment",
        "gui_click",
        "gui_type_text",
        "pc_type_text",
        "lock_or_shutdown",
        "pc_shutdown_or_restart",
        "publish_device_command",
        "send_serial_command",
        "ask_teammate_agent",
    }
)

_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"completed", "failed", "cancelled", "aborted_max_steps", "aborted_max_minutes"}
)

_SAFE_BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_SAFE_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?%?\b")
_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "from", "into", "about", "over", "that", "this",
        "analyze", "analysis", "report", "summary", "check", "review", "overnight",
        "project", "data", "files", "file", "find", "make", "create", "build", "all",
    }
)


def assert_overnight_tool_allowed(tool_name: str) -> None:
    """Enforce zero shell/internet/external-message access inside the overnight box."""
    clean = (tool_name or "").strip()
    if clean in OVERNIGHT_FORBIDDEN_TOOLS or clean not in OVERNIGHT_ALLOWED_TOOLS:
        raise PermissionError(
            f"Overnight sandbox blocks tool '{clean}'. "
            "Only read-only JARVIS_SHARED_DIR files and Milestone 24 math/chart tools are allowed."
        )


def slugify_goal(goal: str, max_len: int = 40) -> str:
    """Create a filesystem-safe lowercase slug for report filenames."""
    slug = re.sub(r"[^a-z0-9]+", "-", (goal or "").lower()).strip("-")
    if not slug:
        slug = "overnight-job"
    return slug[:max_len].strip("-") or "overnight-job"


def _parse_start_time(start_time_iso: str | None) -> datetime | None:
    if not start_time_iso or not start_time_iso.strip():
        return None
    dt = datetime.fromisoformat(start_time_iso.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL_TZ)
    return dt


def _safe_eval_arithmetic(expr: str) -> float:
    """Evaluate a pure arithmetic expression via AST allowlist (never uses eval())."""
    tree = ast.parse(expr, mode="eval")

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
            return _SAFE_UNARY_OPS[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 10:
                raise ValueError("Exponent too large in verification expression.")
            return _SAFE_BIN_OPS[type(node.op)](left, right)
        raise ValueError(f"Unsupported expression node in verification check: {type(node).__name__}")

    val = _eval(tree)
    if not math.isfinite(val):
        raise ValueError("Verification expression produced non-finite value.")
    return val


def build_overnight_docker_command(
    shared_dir: Path,
    work_dir: Path,
    *,
    script_name: str = "task.py",
    cpus: str = "1",
    memory: str = "256m",
    image: str = "python:3.12-slim",
) -> list[str]:
    """Build the locked Docker command: zero network, read-only root & shared dir, CPU/RAM caps."""
    return [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        f"--cpus={cpus}",
        f"--memory={memory}",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",
        "-v",
        f"{shared_dir.resolve()}:/shared:ro",
        "-v",
        f"{work_dir.resolve()}:/work:rw",
        "-w",
        "/work",
        image,
        "python",
        script_name,
    ]


def list_readonly_shared_files(shared_dir: str | Path) -> list[str]:
    """List readable project files inside JARVIS_SHARED_DIR (excluding overnight_reports/ and charts/)."""
    root = Path(shared_dir).expanduser().resolve()
    if not root.is_dir():
        return []
    files: list[str] = []
    for entry in sorted(root.rglob("*")):
        if not entry.is_file():
            continue
        resolved = entry.resolve()
        if not resolved.is_relative_to(root):
            continue
        rel = resolved.relative_to(root).as_posix()
        if rel.startswith("overnight_reports/") or rel.startswith("charts/"):
            continue
        files.append(rel)
    return files


def _select_relevant_files(goal: str, available_files: list[str]) -> list[str]:
    keywords = {
        tok
        for tok in re.findall(r"[a-z0-9_]+", (goal or "").lower())
        if len(tok) >= 3 and tok not in _STOPWORDS
    }
    if not keywords:
        return list(available_files)
    scored: list[tuple[int, str]] = []
    for rel in available_files:
        low = rel.lower()
        score = sum(1 for kw in keywords if kw in low)
        if score > 0:
            scored.append((score, rel))
    if scored:
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [rel for _, rel in scored]
    return list(available_files)


def default_plan_goal(goal: str, available_files: list[str]) -> list[dict[str, Any]]:
    """Break a goal into 3-8 concrete, verifiable sub-steps using only allowed read-only/sandbox tools."""
    relevant = _select_relevant_files(goal, available_files)
    tabular = [f for f in relevant if Path(f).suffix.lower() in {".csv", ".json"}]
    text_docs = [f for f in relevant if Path(f).suffix.lower() in {".md", ".txt", ".log", ".py"}]

    steps: list[dict[str, Any]] = [
        {
            "step": 1,
            "title": "Inventory read-only project files",
            "tool": "list_shared_files_readonly",
            "description": f"Scan JARVIS_SHARED_DIR for read-only files relevant to: {goal}",
            "verify_criteria": "Every referenced file path exists inside JARVIS_SHARED_DIR.",
            "target_files": relevant[:10],
        },
        {
            "step": 2,
            "title": "Read and extract source evidence",
            "tool": "read_shared_file_readonly",
            "description": "Extract raw facts, notes, and headers from matching read-only project files.",
            "verify_criteria": "Every extracted fact cites its exact relative source file; missing files are flagged.",
            "target_files": (text_docs + tabular)[:8] or relevant[:5],
        },
    ]

    if tabular:
        steps.append(
            {
                "step": 3,
                "title": "Run sandboxed numeric and chart analysis",
                "tool": "run_analysis_script",
                "description": f"Compute descriptive statistics (and optional PNG chart) in the locked sandbox for {', '.join(tabular[:3])}.",
                "verify_criteria": "Calculations match source CSV/JSON rows and run with zero network/shell access.",
                "target_files": tabular[:3],
            }
        )
    else:
        steps.append(
            {
                "step": 3,
                "title": "Compute text and data coverage metrics",
                "tool": "run_analysis_script",
                "description": "Run a locked sandbox check counting matched records/lines and flagging missing structured data.",
                "verify_criteria": "Counts are computed strictly from real files with no invented values.",
                "target_files": relevant[:5],
            }
        )

    steps.append(
        {
            "step": 4,
            "title": "Cross-check findings and missing data",
            "tool": "read_shared_file_readonly",
            "description": "Audit all collected claims for valid JARVIS_SHARED_DIR citations and numeric consistency.",
            "verify_criteria": "Zero uncited numeric/factual claims remain unflagged.",
            "target_files": relevant[:5],
        }
    )

    steps.append(
        {
            "step": 5,
            "title": "Synthesize verified findings summary",
            "tool": "read_shared_file_readonly",
            "description": "Assemble structured findings and chart references ready for the final report.",
            "verify_criteria": "All claims trace back to verified files or are explicitly flagged missing.",
            "target_files": relevant[:5],
        }
    )

    return steps[:MAX_PLAN_STEPS]


class OvernightSandboxRunner:
    """Executes Milestone 24-compatible Python analysis scripts inside a locked overnight box."""

    def __init__(
        self,
        *,
        shared_dir: str | Path = "data/shared",
        timeout_seconds: float = 20.0,
        prefer_docker: bool = True,
        cpus: str = "1",
        memory: str = "256m",
    ) -> None:
        self.shared_dir = Path(shared_dir).expanduser().resolve()
        self.charts_dir = self.shared_dir / "charts"
        self.timeout_seconds = min(float(timeout_seconds), 60.0)
        self.prefer_docker = prefer_docker
        self.cpus = cpus
        self.memory = memory

    def execute_python(
        self,
        code: str,
        *,
        input_filenames: list[str] | None = None,
        use_docker: bool | None = None,
    ) -> dict[str, Any]:
        """Validate AST strictly and execute inside Docker (--network=none --read-only) or temp fallback."""
        ok, err = validate_script_ast(code)
        if not ok:
            return {
                "ok": False,
                "blocked": True,
                "runner": "ast_guard",
                "stdout": "",
                "stderr": err or "Blocked by overnight AST sandbox policy.",
                "chart_paths": [],
            }

        self.shared_dir.mkdir(parents=True, exist_ok=True)
        self.charts_dir.mkdir(parents=True, exist_ok=True)
        tmp_root = Path(tempfile.mkdtemp(prefix="jarvis_overnight_"))
        try:
            copied_files: list[str] = []
            for rel in input_filenames or []:
                src = resolve_safe_shared_path(rel, shared_dir=self.shared_dir)
                if not src.is_file():
                    raise FileNotFoundError(f"Input file not found in JARVIS_SHARED_DIR: '{rel}'")
                dst = tmp_root / src.name
                shutil.copy2(src, dst)
                copied_files.append(rel)

            script_path = tmp_root / "task.py"
            script_path.write_text(code, encoding="utf-8")

            docker_enabled = (
                (self.prefer_docker and _is_docker_available())
                if use_docker is None
                else bool(use_docker)
            )
            if docker_enabled:
                cmd = build_overnight_docker_command(
                    self.shared_dir,
                    tmp_root,
                    script_name="task.py",
                    cpus=self.cpus,
                    memory=self.memory,
                )
                runner = "docker"
            else:
                cmd = [sys.executable, "-I", str(script_path)]
                runner = "ast_temp_sandbox"

            proc = subprocess.run(
                cmd,
                cwd=str(tmp_root),
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
            )

            saved_charts: list[str] = []
            for png in sorted(tmp_root.glob("*.png")):
                dest_name = f"overnight_{uuid4().hex[:8]}_{png.name}"
                dest = self.charts_dir / dest_name
                shutil.copy2(png, dest)
                saved_charts.append(dest.relative_to(self.shared_dir).as_posix())

            return {
                "ok": proc.returncode == 0,
                "blocked": False,
                "runner": runner,
                "command": cmd if docker_enabled else [],
                "returncode": proc.returncode,
                "stdout": (proc.stdout or "").strip(),
                "stderr": (proc.stderr or "").strip(),
                "chart_paths": saved_charts,
                "copied_inputs": copied_files,
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "blocked": False,
                "runner": "timeout",
                "stdout": "",
                "stderr": f"Overnight sandbox step timed out after {self.timeout_seconds:.0f}s.",
                "chart_paths": [],
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "blocked": False,
                "runner": "error",
                "stdout": "",
                "stderr": str(exc),
                "chart_paths": [],
            }
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)


def verify_findings(
    step_results: list[dict[str, Any]],
    shared_dir: str | Path,
) -> dict[str, Any]:
    """Independent verification pass checking citations, real files, calculations, and missing data."""
    root = Path(shared_dir).expanduser().resolve()
    verified_claims: list[dict[str, Any]] = []
    flagged_claims: list[dict[str, Any]] = []
    missing_data: list[str] = []
    all_valid_citations: set[str] = set()

    for step in step_results:
        step_num = step.get("step")
        for miss in step.get("missing_data") or []:
            text = str(miss).strip()
            if text and text not in missing_data:
                missing_data.append(text)

        # Check structured calculations (pure AST arithmetic — zero eval())
        for calc in step.get("calculations") or []:
            expr = str(calc.get("expression", "")).strip()
            reported = calc.get("reported_value")
            tol = float(calc.get("tolerance", 1e-3))
            label = str(calc.get("label") or expr)
            if not expr or reported is None:
                continue
            try:
                expected = _safe_eval_arithmetic(expr)
                reported_f = float(reported)
                if abs(expected - reported_f) > tol:
                    flagged_claims.append(
                        {
                            "step": step_num,
                            "reason": "calculation_mismatch",
                            "claim": f"{label}: reported {reported_f}, recomputed {expected}",
                            "detail": f"Expression '{expr}' evaluated to {expected:.6g}, not {reported_f:.6g}.",
                        }
                    )
                else:
                    verified_claims.append(
                        {
                            "step": step_num,
                            "claim": f"{label} = {reported_f}",
                            "citations": [],
                            "check": "calculation_verified",
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                flagged_claims.append(
                    {
                        "step": step_num,
                        "reason": "calculation_error",
                        "claim": label,
                        "detail": str(exc),
                    }
                )

        for claim_obj in step.get("claims") or []:
            if isinstance(claim_obj, str):
                claim_text = claim_obj.strip()
                raw_citations: list[str] = []
                is_missing = False
            elif isinstance(claim_obj, dict):
                claim_text = str(claim_obj.get("text") or "").strip()
                raw_citations = [str(c).strip() for c in (claim_obj.get("citations") or []) if str(c).strip()]
                is_missing = bool(claim_obj.get("is_missing_data", False))
            else:
                continue

            if not claim_text:
                continue
            if is_missing:
                if claim_text not in missing_data:
                    missing_data.append(claim_text)
                continue

            valid_cites: list[str] = []
            bad_cites: list[str] = []
            for cite in raw_citations:
                try:
                    resolved = resolve_safe_shared_path(cite, shared_dir=root)
                    if resolved.is_file():
                        rel = resolved.relative_to(root).as_posix()
                        valid_cites.append(rel)
                        all_valid_citations.add(rel)
                    else:
                        bad_cites.append(cite)
                        flagged_claims.append(
                            {
                                "step": step_num,
                                "reason": "missing_cited_file",
                                "claim": claim_text,
                                "detail": f"Cited file does not exist inside JARVIS_SHARED_DIR: '{cite}'.",
                            }
                        )
                except (PermissionError, ValueError) as exc:
                    bad_cites.append(cite)
                    flagged_claims.append(
                        {
                            "step": step_num,
                            "reason": "invalid_citation_path",
                            "claim": claim_text,
                            "detail": f"Citation blocked: '{cite}' ({exc})",
                        }
                    )

            if valid_cites and not bad_cites:
                verified_claims.append(
                    {
                        "step": step_num,
                        "claim": claim_text,
                        "citations": valid_cites,
                        "check": "file_cited",
                    }
                )
            elif not raw_citations:
                # Flag any uncited factual/numeric claim honestly
                has_number = bool(_NUMBER_RE.search(claim_text))
                reason = "uncited_numeric_claim" if has_number else "uncited_claim"
                flagged_claims.append(
                    {
                        "step": step_num,
                        "reason": reason,
                        "claim": claim_text,
                        "detail": "Claim lacks any verified file citation from JARVIS_SHARED_DIR.",
                    }
                )

    passed = len(flagged_claims) == 0
    lines: list[str] = []
    if passed:
        lines.append(f"PASS: Verified {len(verified_claims)} claim(s) against real files in JARVIS_SHARED_DIR.")
    else:
        lines.append(
            f"FLAGGED: {len(flagged_claims)} unsupported/uncited issue(s) found; "
            f"{len(verified_claims)} claim(s) verified."
        )
        for item in flagged_claims:
            lines.append(f"- [Step {item['step']}] ({item['reason']}) {item['claim']} — {item['detail']}")

    if missing_data:
        lines.append(f"MISSING DATA ({len(missing_data)} item(s) flagged honestly; no numbers invented):")
        for miss in missing_data:
            lines.append(f"- {miss}")

    return {
        "passed": passed,
        "verified_claims": verified_claims,
        "flagged_claims": flagged_claims,
        "missing_data": missing_data,
        "valid_citations": sorted(all_valid_citations),
        "notes": "\n".join(lines),
    }


def _make_one_sentence_summary(
    goal: str,
    status: str,
    verification: dict[str, Any],
    report_rel: str,
) -> str:
    clean_goal = re.sub(r"\s+", " ", (goal or "").strip()).rstrip(".")
    verified_count = len(verification.get("verified_claims") or [])
    flagged_count = len(verification.get("flagged_claims") or [])
    missing_count = len(verification.get("missing_data") or [])
    if status == "completed":
        if flagged_count > 0:
            return (
                f"Overnight job on {clean_goal} finished with {verified_count} verified claims, "
                f"{flagged_count} flagged claims, and saved the report to {report_rel}."
            )
        if missing_count > 0:
            return (
                f"Overnight job on {clean_goal} finished with {verified_count} verified claims, "
                f"{missing_count} missing data notes, and saved the report to {report_rel}."
            )
        return (
            f"Overnight job on {clean_goal} completed with {verified_count} verified claims "
            f"and saved the report to {report_rel}."
        )
    return f"Overnight job on {clean_goal} ended with status {status.replace('_', ' ')}."


def render_markdown_report(
    job: dict[str, Any],
    step_results: list[dict[str, Any]],
    verification: dict[str, Any],
    charts: list[str],
    *,
    now: datetime,
) -> str:
    """Render a polished Markdown report citing real files and flagging missing/uncited data."""
    goal = str(job["goal"])
    status = str(job["status"])
    plan = json.loads(job.get("plan_json") or "[]")
    summary = _make_one_sentence_summary(
        goal,
        status,
        verification,
        str(job.get("output_report_path") or "pending"),
    )
    lines = [
        f"# Overnight Report: {goal}",
        "",
        f"- **Job ID:** `{job['job_id']}`",
        f"- **Status:** `{status}`",
        f"- **Generated:** {now.strftime('%Y-%m-%d %H:%M IST')}",
        f"- **Steps Completed:** {job['current_step']} / {len(plan)} (cap: {job['max_steps']})",
        f"- **Time Budget:** {job.get('elapsed_seconds', 0.0):.1f}s / {job['max_minutes'] * 60}s",
        f"- **Verification:** {'PASSED' if verification.get('passed') else 'FLAGGED — review notes below'}",
        "",
        "## Executive Summary",
        "",
        summary,
        "",
        "## Execution Plan & Findings",
        "",
    ]

    by_step = {int(s.get("step", idx + 1)): s for idx, s in enumerate(step_results)}
    for item in plan:
        snum = int(item.get("step", 0))
        title = item.get("title", f"Step {snum}")
        tool = item.get("tool", "unknown")
        lines.append(f"### Step {snum}: {title}")
        lines.append(f"- **Tool:** `{tool}`")
        res = by_step.get(snum)
        if not res:
            lines.append("- **Result:** Not executed (stopped before this step).")
            lines.append("")
            continue
        lines.append(f"- **Summary:** {res.get('summary', '').strip() or 'Completed.'}")
        if res.get("runner"):
            lines.append(f"- **Sandbox Runner:** `{res['runner']}`")
        if res.get("sandbox_stdout"):
            lines.append(f"- **Sandbox Output:** `{res['sandbox_stdout'][:400]}`")
        claims = res.get("claims") or []
        if claims:
            lines.append("- **Claims:**")
            for c in claims:
                if isinstance(c, dict):
                    cites = ", ".join(f"`{x}`" for x in (c.get("citations") or [])) or "NONE"
                    lines.append(f"  - {c.get('text', '')} (sources: {cites})")
                else:
                    lines.append(f"  - {c} (sources: NONE)")
        lines.append("")

    if charts:
        lines.append("## Generated Charts")
        lines.append("")
        for ch in charts:
            lines.append(f"- `../{ch}`")
            lines.append(f"  ![Chart](../{ch})")
        lines.append("")

    lines.append("## Independent Self-Verification")
    lines.append("")
    if verification.get("verified_claims"):
        lines.append(f"### Verified Claims ({len(verification['verified_claims'])})")
        for vc in verification["verified_claims"]:
            cites = ", ".join(f"`{x}`" for x in (vc.get("citations") or []))
            cite_note = f" — cited {cites}" if cites else f" — {vc.get('check', 'verified')}"
            lines.append(f"- [Step {vc['step']}] {vc['claim']}{cite_note}")
        lines.append("")

    if verification.get("flagged_claims"):
        lines.append(f"### Flagged / Uncited Claims ({len(verification['flagged_claims'])})")
        for fc in verification["flagged_claims"]:
            lines.append(f"- [Step {fc['step']}] **{fc['reason']}**: {fc['claim']} ({fc['detail']})")
        lines.append("")

    if verification.get("missing_data"):
        lines.append("### Missing Data (No Values Invented)")
        for miss in verification["missing_data"]:
            lines.append(f"- {miss}")
        lines.append("")

    lines.append("## Cited Files (`JARVIS_SHARED_DIR`)")
    lines.append("")
    if verification.get("valid_citations"):
        for path in verification["valid_citations"]:
            lines.append(f"- `{path}`")
    else:
        lines.append("- None cited.")
    lines.append("")

    return "\n".join(lines)


class OvernightEngine:
    """SQLite-checkpointed autonomous overnight research/analysis runner."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        shared_dir: str | Path = "data/shared",
        max_steps: int = DEFAULT_OVERNIGHT_MAX_STEPS,
        max_minutes: int = DEFAULT_OVERNIGHT_MAX_MINUTES,
        prefer_docker: bool = True,
        planner_fn: Callable[[str, list[str]], list[dict[str, Any]]] | None = None,
        step_executor_fn: Callable[[dict[str, Any], dict[str, Any], Path], dict[str, Any]] | None = None,
        verifier_fn: Callable[[list[dict[str, Any]], Path], dict[str, Any]] | None = None,
        clock_fn: Callable[[], float] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        on_update: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:" and self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.shared_dir = Path(shared_dir).expanduser().resolve()
        self.reports_dir = self.shared_dir / "overnight_reports"
        self.max_steps = max(1, int(max_steps))
        self.max_minutes = max(1, int(max_minutes))
        self.sandbox = OvernightSandboxRunner(shared_dir=self.shared_dir, prefer_docker=prefer_docker)
        self._planner_fn = planner_fn or default_plan_goal
        self._step_executor_fn = step_executor_fn
        self._verifier_fn = verifier_fn or verify_findings
        self._clock_fn = clock_fn or time.monotonic
        self._now_fn = now_fn or (lambda: datetime.now(LOCAL_TZ))
        self._on_update = on_update

        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS overnight_jobs (
                    job_id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    plan_json TEXT NOT NULL DEFAULT '[]',
                    current_step INTEGER NOT NULL DEFAULT 0,
                    max_steps INTEGER NOT NULL DEFAULT 15,
                    max_minutes INTEGER NOT NULL DEFAULT 45,
                    status TEXT NOT NULL DEFAULT 'scheduled',
                    verification_notes TEXT NOT NULL DEFAULT '',
                    output_report_path TEXT,
                    start_time_iso TEXT,
                    step_results_json TEXT NOT NULL DEFAULT '[]',
                    charts_json TEXT NOT NULL DEFAULT '[]',
                    briefing_summary TEXT NOT NULL DEFAULT '',
                    briefing_delivered INTEGER NOT NULL DEFAULT 0,
                    elapsed_seconds REAL NOT NULL DEFAULT 0.0,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_overnight_status ON overnight_jobs(status, created_at);
                """
            )

    def close(self) -> None:
        for task in list(self._tasks.values()):
            if not task.done():
                task.cancel()
        with self._lock:
            self._conn.close()

    def preview_job_scope(
        self,
        goal: str,
        *,
        start_time_iso: str | None = None,
        max_steps: int | None = None,
        max_minutes: int | None = None,
    ) -> dict[str, Any]:
        """Build the scope and time limit preview shown before CONFIRM_REQUIRED scheduling."""
        clean_goal = (goal or "").strip()
        eff_steps = min(max(1, int(max_steps or self.max_steps)), self.max_steps)
        eff_minutes = min(max(1, int(max_minutes or self.max_minutes)), self.max_minutes)
        available = list_readonly_shared_files(self.shared_dir)
        plan = self._planner_fn(clean_goal, available)
        parsed_start = _parse_start_time(start_time_iso)
        return {
            "goal": clean_goal,
            "start_time_iso": parsed_start.isoformat() if parsed_start else None,
            "planned_steps": len(plan),
            "step_titles": [str(s.get("title", f"Step {i+1}")) for i, s in enumerate(plan)],
            "max_steps": eff_steps,
            "max_minutes": eff_minutes,
            "sandbox_policy": "docker --network=none --read-only (or AST temp fallback); read-only JARVIS_SHARED_DIR + Milestone 24 math/chart tools only",
        }

    def _row_to_dict(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["plan"] = json.loads(d.get("plan_json") or "[]")
        d["step_results"] = json.loads(d.get("step_results_json") or "[]")
        d["charts"] = json.loads(d.get("charts_json") or "[]")
        d["briefing_delivered"] = bool(d.get("briefing_delivered", 0))
        return d

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM overnight_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._row_to_dict(row)

    def get_overnight_job_status(self, job_id: str) -> dict[str, Any]:
        """SAFE: Return checkpoint status, plan, verification notes, and report path for a job."""
        job = self.get_job((job_id or "").strip())
        if job is None:
            raise KeyError(f"Overnight job '{job_id}' not found.")
        return {
            "job_id": job["job_id"],
            "goal": job["goal"],
            "status": job["status"],
            "current_step": job["current_step"],
            "total_steps": len(job["plan"]),
            "max_steps": job["max_steps"],
            "max_minutes": job["max_minutes"],
            "elapsed_seconds": round(float(job.get("elapsed_seconds") or 0.0), 2),
            "verification_notes": job["verification_notes"],
            "output_report_path": job["output_report_path"],
            "briefing_summary": job["briefing_summary"],
            "charts": job["charts"],
            "plan": job["plan"],
            "start_time_iso": job["start_time_iso"],
            "error": job["error"],
            "updated_at": job["updated_at"],
        }

    def list_jobs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM overnight_jobs ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows if r is not None]

    def _update_fields(self, job_id: str, **fields: Any) -> dict[str, Any]:
        fields["updated_at"] = utc_now_iso()
        assignments = ", ".join(f"{k} = ?" for k in fields)
        params = list(fields.values()) + [job_id]
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE overnight_jobs SET {assignments} WHERE job_id = ?", tuple(params))
        return self.get_job(job_id) or {}

    def schedule_overnight_job(
        self,
        goal: str,
        start_time_iso: str | None = None,
        *,
        max_steps: int | None = None,
        max_minutes: int | None = None,
    ) -> dict[str, Any]:
        """Persist a new overnight job in SQLite with hard caps clamped to configured limits."""
        clean_goal = (goal or "").strip()
        if not clean_goal:
            raise ValueError("Overnight job goal must not be empty.")
        parsed_start = _parse_start_time(start_time_iso)
        eff_steps = min(max(1, int(max_steps if max_steps is not None else self.max_steps)), self.max_steps)
        eff_minutes = min(max(1, int(max_minutes if max_minutes is not None else self.max_minutes)), self.max_minutes)

        available = list_readonly_shared_files(self.shared_dir)
        plan = self._planner_fn(clean_goal, available)
        if not isinstance(plan, list) or len(plan) == 0:
            raise ValueError("Planner produced an empty plan.")

        normalized_plan: list[dict[str, Any]] = []
        for idx, step in enumerate(plan[:MAX_PLAN_STEPS], start=1):
            tool = str(step.get("tool") or "read_shared_file_readonly")
            assert_overnight_tool_allowed(tool)
            normalized_plan.append(
                {
                    "step": int(step.get("step", idx)),
                    "title": str(step.get("title") or f"Step {idx}"),
                    "tool": tool,
                    "description": str(step.get("description") or ""),
                    "verify_criteria": str(step.get("verify_criteria") or "Cite real files from JARVIS_SHARED_DIR."),
                    "target_files": list(step.get("target_files") or []),
                }
            )

        job_id = f"ovn_{uuid4().hex[:8]}"
        now_iso = utc_now_iso()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO overnight_jobs (
                    job_id, goal, plan_json, current_step, max_steps, max_minutes,
                    status, verification_notes, output_report_path, start_time_iso,
                    step_results_json, charts_json, briefing_summary, briefing_delivered,
                    elapsed_seconds, error, created_at, updated_at
                ) VALUES (?, ?, ?, 0, ?, ?, 'scheduled', '', NULL, ?, '[]', '[]', '', 0, 0.0, NULL, ?, ?)
                """,
                (
                    job_id,
                    clean_goal,
                    json.dumps(normalized_plan),
                    eff_steps,
                    eff_minutes,
                    parsed_start.isoformat() if parsed_start else None,
                    now_iso,
                    now_iso,
                ),
            )
        return self.get_overnight_job_status(job_id)

    def pause_overnight_job(self, job_id: str) -> dict[str, Any]:
        """SAFE: Pause a job cleanly at the latest SQLite checkpoint."""
        job = self.get_job((job_id or "").strip())
        if job is None:
            return {"ok": False, "error": f"Overnight job '{job_id}' not found."}
        if job["status"] in _TERMINAL_STATUSES:
            return {"ok": False, "error": f"Cannot pause job in status '{job['status']}'."}
        updated = self._update_fields(job["job_id"], status="paused")
        return {
            "ok": True,
            "job_id": updated["job_id"],
            "status": updated["status"],
            "current_step": updated["current_step"],
        }

    def cancel_overnight_job(self, job_id: str) -> dict[str, Any]:
        """SAFE: Instantly cancel a scheduled, running, or paused overnight job."""
        clean_id = (job_id or "").strip()
        job = self.get_job(clean_id)
        if job is None:
            return {"ok": False, "error": f"Overnight job '{clean_id}' not found."}
        task = self._tasks.pop(clean_id, None)
        if task is not None and not task.done():
            task.cancel()
        if job["status"] in _TERMINAL_STATUSES:
            return {"ok": False, "error": f"Job '{clean_id}' is already '{job['status']}'."}
        updated = self._update_fields(clean_id, status="cancelled", error="Cancelled by user.")
        return {
            "ok": True,
            "job_id": updated["job_id"],
            "status": updated["status"],
            "current_step": updated["current_step"],
        }

    def resume_overnight_job(self, job_id: str) -> dict[str, Any]:
        """SAFE: Resume a paused or interrupted job from its last saved SQLite checkpoint."""
        clean_id = (job_id or "").strip()
        job = self.get_job(clean_id)
        if job is None:
            return {"ok": False, "error": f"Overnight job '{clean_id}' not found."}
        if job["status"] in _TERMINAL_STATUSES:
            return {"ok": False, "error": f"Cannot resume job in status '{job['status']}'."}
        res = self.run_job(clean_id)
        return {"ok": True, **res}

    def _default_execute_step(self, job: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
        """Execute a single step strictly inside the read-only + Milestone 24 sandbox."""
        tool = str(step.get("tool") or "read_shared_file_readonly")
        assert_overnight_tool_allowed(tool)
        targets: list[str] = list(step.get("target_files") or [])
        claims: list[dict[str, Any]] = []
        missing: list[str] = []
        calculations: list[dict[str, Any]] = []
        charts: list[str] = []
        sandbox_stdout = ""
        runner = "readonly_fs"

        if tool == "list_shared_files_readonly":
            files = list_readonly_shared_files(self.shared_dir)
            relevant = _select_relevant_files(job["goal"], files)
            if relevant:
                for rel in relevant[:5]:
                    claims.append({"text": f"Located read-only project file '{rel}'.", "citations": [rel]})
                summary = f"Found {len(relevant)} relevant read-only file(s) in JARVIS_SHARED_DIR."
            else:
                msg = f"No matching files found in JARVIS_SHARED_DIR for goal: {job['goal']}"
                missing.append(msg)
                summary = msg

        elif tool == "read_shared_file_readonly":
            read_ok = 0
            for rel in targets[:5]:
                try:
                    resolved = resolve_safe_shared_path(rel, shared_dir=self.shared_dir)
                    if not resolved.is_file():
                        missing.append(f"Referenced file '{rel}' is missing from JARVIS_SHARED_DIR.")
                        continue
                    text = resolved.read_text(encoding="utf-8", errors="replace")
                    line_count = len(text.splitlines())
                    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
                    snippet = first_line[:120]
                    claims.append(
                        {
                            "text": f"File '{rel}' contains {line_count} line(s); preview: {snippet}" if snippet else f"File '{rel}' is empty ({line_count} lines).",
                            "citations": [rel],
                        }
                    )
                    read_ok += 1
                except (PermissionError, ValueError) as exc:
                    missing.append(f"Blocked unsafe file reference '{rel}': {exc}")
            if read_ok == 0 and not missing:
                missing.append(f"No readable source files provided for step {step.get('step')}.")
            summary = f"Inspected {read_ok} read-only file(s) from JARVIS_SHARED_DIR."

        else:  # run_analysis_script (Milestone 24 sandboxed math/chart)
            tabular = [rel for rel in targets if Path(rel).suffix.lower() in {".csv", ".json"}]
            if tabular:
                rel = tabular[0]
                src = resolve_safe_shared_path(rel, shared_dir=self.shared_dir)
                if not src.is_file():
                    missing.append(f"Data file '{rel}' not found for sandbox analysis.")
                    summary = f"Skipped analysis; '{rel}' is missing."
                else:
                    code = (
                        "import csv, json, statistics\n"
                        f"fname = {src.name!r}\n"
                        "vals = []\n"
                        "if fname.lower().endswith('.csv'):\n"
                        "    with open(fname, 'r', encoding='utf-8', errors='replace') as f:\n"
                        "        reader = csv.DictReader(f)\n"
                        "        for row in reader:\n"
                        "            for k, v in row.items():\n"
                        "                try:\n"
                        "                    vals.append(float(v))\n"
                        "                except (TypeError, ValueError):\n"
                        "                    pass\n"
                        "else:\n"
                        "    with open(fname, 'r', encoding='utf-8', errors='replace') as f:\n"
                        "        data = json.load(f)\n"
                        "    def collect(obj):\n"
                        "        if isinstance(obj, (int, float)) and not isinstance(obj, bool):\n"
                        "            vals.append(float(obj))\n"
                        "        elif isinstance(obj, list):\n"
                        "            for x in obj: collect(x)\n"
                        "        elif isinstance(obj, dict):\n"
                        "            for x in obj.values(): collect(x)\n"
                        "    collect(data)\n"
                        "summary = {'count': len(vals), 'mean': round(statistics.mean(vals), 4) if vals else None, 'total': round(sum(vals), 4) if vals else None}\n"
                        "print(json.dumps(summary))\n"
                    )
                    res = self.sandbox.execute_python(code, input_filenames=[rel])
                    runner = str(res.get("runner") or "ast_temp_sandbox")
                    sandbox_stdout = str(res.get("stdout") or "")
                    charts.extend(res.get("chart_paths") or [])
                    if res.get("ok") and sandbox_stdout:
                        try:
                            stats = json.loads(sandbox_stdout.splitlines()[-1])
                            if stats.get("count", 0) > 0:
                                mean_val = stats["mean"]
                                total_val = stats["total"]
                                count_val = stats["count"]
                                claims.append(
                                    {
                                        "text": f"Numeric analysis of '{rel}' found count={count_val}, total={total_val}, mean={mean_val}.",
                                        "citations": [rel],
                                    }
                                )
                                calculations.append(
                                    {
                                        "label": f"{rel} mean",
                                        "expression": f"{total_val} / {count_val}",
                                        "reported_value": mean_val,
                                        "tolerance": 0.01,
                                    }
                                )
                            else:
                                missing.append(f"No numeric values found inside '{rel}'.")
                            summary = f"Sandbox ({runner}) analyzed '{rel}'."
                        except ValueError:
                            summary = f"Sandbox ({runner}) ran on '{rel}'."
                    else:
                        missing.append(f"Sandbox execution failed on '{rel}': {res.get('stderr', 'error')}")
                        summary = f"Sandbox analysis failed on '{rel}'."
            else:
                # Safe non-tabular count check inside the sandbox
                existing = []
                for rel in targets[:5]:
                    try:
                        p = resolve_safe_shared_path(rel, shared_dir=self.shared_dir)
                        if p.is_file():
                            existing.append(rel)
                    except (PermissionError, ValueError):
                        continue
                if existing:
                    names = [Path(x).name for x in existing]
                    code = (
                        "import json\n"
                        f"files = {names!r}\n"
                        "counts = {}\n"
                        "for fn in files:\n"
                        "    with open(fn, 'r', encoding='utf-8', errors='replace') as f:\n"
                        "        counts[fn] = len(f.read().splitlines())\n"
                        "print(json.dumps(counts))\n"
                    )
                    res = self.sandbox.execute_python(code, input_filenames=existing)
                    runner = str(res.get("runner") or "ast_temp_sandbox")
                    sandbox_stdout = str(res.get("stdout") or "")
                    if res.get("ok"):
                        for rel in existing:
                            claims.append({"text": f"Verified readable file '{rel}' inside sandbox.", "citations": [rel]})
                        summary = f"Sandbox ({runner}) verified {len(existing)} text file(s)."
                    else:
                        missing.append(f"Sandbox check failed: {res.get('stderr', '')}")
                        summary = "Sandbox file check failed."
                else:
                    missing.append("No structured CSV/JSON or text files found in JARVIS_SHARED_DIR for analysis.")
                    summary = "No data files available; missing data flagged honestly."

        return {
            "step": int(step.get("step", 0)),
            "title": str(step.get("title", "")),
            "tool": tool,
            "runner": runner,
            "summary": summary,
            "sandbox_stdout": sandbox_stdout,
            "claims": claims,
            "calculations": calculations,
            "missing_data": missing,
            "charts": charts,
            "completed_at": utc_now_iso(),
        }

    def _deliver_report(
        self,
        job_id: str,
        verification: dict[str, Any],
    ) -> dict[str, Any]:
        job = self.get_job(job_id) or {}
        now = self._now_fn().astimezone(LOCAL_TZ)
        date_prefix = now.strftime("%Y-%m-%d")
        slug = slugify_goal(str(job.get("goal") or "job"))
        rel_path = f"overnight_reports/{date_prefix}_{slug}.md"
        target = resolve_safe_shared_path(rel_path, shared_dir=self.shared_dir)
        if target.exists():
            rel_path = f"overnight_reports/{date_prefix}_{slug}_{job_id[-4:]}.md"
            target = resolve_safe_shared_path(rel_path, shared_dir=self.shared_dir)

        target.parent.mkdir(parents=True, exist_ok=True)
        step_results = job.get("step_results") or []
        charts = job.get("charts") or []
        briefing_summary = _make_one_sentence_summary(
            str(job.get("goal") or ""),
            str(job.get("status") or "completed"),
            verification,
            rel_path,
        )
        job_for_render = {**job, "output_report_path": rel_path}
        markdown = render_markdown_report(job_for_render, step_results, verification, charts, now=now)
        target.write_text(markdown, encoding="utf-8")

        return self._update_fields(
            job_id,
            verification_notes=str(verification.get("notes") or ""),
            output_report_path=rel_path,
            briefing_summary=briefing_summary,
            briefing_delivered=0,
        )

    def run_job(self, job_id: str) -> dict[str, Any]:
        """Run (or resume from SQLite checkpoint) the 4-phase loop synchronously."""
        clean_id = (job_id or "").strip()
        job = self.get_job(clean_id)
        if job is None:
            raise KeyError(f"Overnight job '{clean_id}' not found.")
        if job["status"] in _TERMINAL_STATUSES:
            return self.get_overnight_job_status(clean_id)

        eff_max_steps = min(int(job["max_steps"]), self.max_steps)
        eff_max_seconds = min(int(job["max_minutes"]), self.max_minutes) * 60.0
        base_elapsed = float(job.get("elapsed_seconds") or 0.0)
        run_started = self._clock_fn()

        plan: list[dict[str, Any]] = list(job["plan"])
        step_results: list[dict[str, Any]] = list(job["step_results"])
        charts: list[str] = list(job["charts"])
        current_step = int(job["current_step"])

        self._update_fields(clean_id, status="running", error=None)

        while current_step < len(plan):
            latest = self.get_job(clean_id)
            if latest is None or latest["status"] == "cancelled":
                return self.get_overnight_job_status(clean_id)
            if latest["status"] == "paused":
                return self.get_overnight_job_status(clean_id)

            elapsed = base_elapsed + max(0.0, self._clock_fn() - run_started)
            if current_step >= eff_max_steps:
                note = f"Aborted cleanly at hard max_steps cap ({eff_max_steps})."
                self._update_fields(
                    clean_id,
                    status="aborted_max_steps",
                    elapsed_seconds=elapsed,
                    verification_notes=note,
                    error=note,
                )
                return self.get_overnight_job_status(clean_id)
            if elapsed >= eff_max_seconds:
                note = f"Aborted cleanly at hard max_minutes cap ({int(eff_max_seconds // 60)} min)."
                self._update_fields(
                    clean_id,
                    status="aborted_max_minutes",
                    elapsed_seconds=elapsed,
                    verification_notes=note,
                    error=note,
                )
                return self.get_overnight_job_status(clean_id)

            step_spec = plan[current_step]
            assert_overnight_tool_allowed(str(step_spec.get("tool") or "read_shared_file_readonly"))

            # Execute step (if this raises, prior checkpoints remain intact in SQLite!)
            if self._step_executor_fn is not None:
                step_out = self._step_executor_fn(latest, step_spec, self.shared_dir)
            else:
                step_out = self._default_execute_step(latest, step_spec)

            step_results.append(step_out)
            charts.extend(step_out.get("charts") or [])
            current_step += 1
            elapsed = base_elapsed + max(0.0, self._clock_fn() - run_started)

            # Checkpoint immediately to SQLite after every step
            self._update_fields(
                clean_id,
                current_step=current_step,
                step_results_json=json.dumps(step_results),
                charts_json=json.dumps(charts),
                elapsed_seconds=elapsed,
            )

        # Final check before verification & delivery
        elapsed = base_elapsed + max(0.0, self._clock_fn() - run_started)
        latest = self.get_job(clean_id)
        if latest is None or latest["status"] in {"cancelled", "paused"}:
            return self.get_overnight_job_status(clean_id)
        if elapsed >= eff_max_seconds:
            note = f"Aborted cleanly at hard max_minutes cap ({int(eff_max_seconds // 60)} min)."
            self._update_fields(
                clean_id,
                status="aborted_max_minutes",
                elapsed_seconds=elapsed,
                verification_notes=note,
                error=note,
            )
            return self.get_overnight_job_status(clean_id)

        # Phase 3: Independent Self-Verify
        self._update_fields(clean_id, status="verifying", elapsed_seconds=elapsed)
        verification = self._verifier_fn(step_results, self.shared_dir)

        # Phase 4: Deliver Markdown report + queue Morning Briefing summary
        self._update_fields(clean_id, status="completed", elapsed_seconds=elapsed)
        self._deliver_report(clean_id, verification)
        return self.get_overnight_job_status(clean_id)

    async def start_job_async(self, job_id: str) -> asyncio.Task[dict[str, Any]]:
        """Launch or resume an overnight job asynchronously without blocking voice/HTTP turns."""
        clean_id = (job_id or "").strip()

        async def _runner() -> dict[str, Any]:
            job = self.get_job(clean_id)
            if job and job.get("start_time_iso"):
                start_dt = _parse_start_time(job["start_time_iso"])
                if start_dt is not None:
                    delay = (start_dt - self._now_fn().astimezone(LOCAL_TZ)).total_seconds()
                    if delay > 0:
                        await asyncio.sleep(delay)
            try:
                status = await asyncio.to_thread(self.run_job, clean_id)
            except asyncio.CancelledError:
                self._update_fields(clean_id, status="cancelled", error="Cancelled by user.")
                status = self.get_overnight_job_status(clean_id)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Overnight job %s crashed", clean_id)
                self._update_fields(clean_id, status="failed", error=str(exc))
                status = self.get_overnight_job_status(clean_id)
            if self._on_update is not None:
                try:
                    await self._on_update(status)
                except Exception:  # noqa: BLE001
                    pass
            return status

        task = asyncio.create_task(_runner())
        self._tasks[clean_id] = task
        return task

    def get_pending_briefing_summaries(self, *, mark_delivered: bool = False) -> list[dict[str, str]]:
        """Return queued 1-sentence overnight summaries for the Milestone 12 Morning Briefing."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT job_id, goal, briefing_summary, output_report_path
                FROM overnight_jobs
                WHERE status = 'completed'
                  AND briefing_delivered = 0
                  AND briefing_summary != ''
                ORDER BY updated_at ASC
                """,
            ).fetchall()
            items = [dict(r) for r in rows]
            if mark_delivered and items:
                ids = [(it["job_id"],) for it in items]
                with self._conn:
                    self._conn.executemany(
                        "UPDATE overnight_jobs SET briefing_delivered = 1 WHERE job_id = ?",
                        ids,
                    )
        return items
