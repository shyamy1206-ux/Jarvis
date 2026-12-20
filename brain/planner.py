"""Safe Multi-Step Task Planner ("Whole Job Mode") for JARVIS.

Provides a Plan -> Execute -> Verify loop with strict safety guardrails:
- Hard ceiling of MAX_PLAN_STEPS = MAX_TOOL_STEPS_PER_REQUEST (6 steps).
- Every step is evaluated through ``SafetyGate``. Any ``CONFIRM_REQUIRED``
  step strictly pauses execution until explicitly approved by the user.
- At most 1 smart fallback attempt per failed step (no infinite retry loops).
- Instant cooperative cancellation stops all remaining steps immediately.
- Live step status streaming (Pending -> Running -> Waiting for Approval ->
  Done / Recovered / Failed / Cancelled) to the Web Dashboard and Android app.
- Post-execution self-check against the user's original goal.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Literal
from uuid import uuid4

from brain.resilience import MAX_TOOL_STEPS_PER_REQUEST
from shared.safety import SafetyGate, ToolTier, check_permanent_denylist

logger = logging.getLogger(__name__)

MAX_PLAN_STEPS = MAX_TOOL_STEPS_PER_REQUEST  # 6-step safety ceiling
MAX_FALLBACKS_PER_STEP = 1

StepStatus = Literal[
    "Pending",
    "Running",
    "Waiting for Approval",
    "Done",
    "Recovered",
    "Failed",
    "Cancelled",
]

PlanStatus = Literal[
    "planning",
    "running",
    "waiting_for_approval",
    "completed",
    "failed",
    "cancelled",
]

_EXPLICIT_PREFIX_RE = re.compile(
    r"^\s*(?:plan\s+and\s+do|whole\s+job|multi[\s-]?step\s+plan)\b[:,\-\s]*",
    re.IGNORECASE,
)

_SEQUENTIAL_CONNECTOR_RE = re.compile(
    r"\b(?:and\s+then|after\s+that|followed\s+by|next,\s*|step\s+1\b|1\.\s+.*2\.\s+)\b",
    re.IGNORECASE,
)

_ACTION_VERB_RE = re.compile(
    r"\b(?:open|launch|start|search|find|check|read|write|create|save|delete|move|copy|"
    r"list|get|set|turn|play|pause|mute|run|send|remind|remember|recall|summarize|"
    r"verify|compare|close|update|fetch|download|upload|explain|draft|build|test)\b",
    re.IGNORECASE,
)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)

_MISSING_FILE_MARKERS = (
    "no such file",
    "file not found",
    "filenotfound",
    "does not exist",
    "not found",
    "missing file",
    "path not found",
    "cannot find the path",
    "cannot find the file",
)

_TIMEOUT_MARKERS = (
    "timeout",
    "timed out",
    "temporarily unavailable",
    "temporary",
    "rate limit",
    "429",
    "503",
    "502",
    "504",
    "connection reset",
    "connection error",
    "try again",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def should_use_planner(user_text: str) -> bool:
    """Return True when a request explicitly invokes Whole Job Mode or clearly spans multiple steps."""
    text = (user_text or "").strip()
    if not text:
        return False

    if _EXPLICIT_PREFIX_RE.search(text):
        return True

    # Ignore short single-sentence questions or simple commands
    if len(text) < 24:
        return False

    # Clear sequential multi-step phrasing ("... and then ...", "step 1 ... step 2 ...")
    if _SEQUENTIAL_CONNECTOR_RE.search(text) and len(_ACTION_VERB_RE.findall(text)) >= 2:
        return True

    # Three or more comma/semicolon-separated imperative action clauses
    clauses = [c.strip() for c in re.split(r"(?:;|\bthen\b)", text, flags=re.IGNORECASE) if c.strip()]
    if len(clauses) >= 2 and sum(1 for c in clauses if _ACTION_VERB_RE.search(c)) >= 2:
        return True

    return False


def strip_planner_prefix(user_text: str) -> str:
    """Remove leading 'Plan and do...' prefix while keeping the core user goal."""
    cleaned = _EXPLICIT_PREFIX_RE.sub("", (user_text or "").strip()).strip()
    return cleaned or (user_text or "").strip()


def _extract_source_from_output(output: Any) -> str | None:
    if isinstance(output, dict):
        for key in ("source_url", "url", "path", "file", "source", "sources"):
            val = output.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()[:200]
            if isinstance(val, list) and val:
                first = val[0]
                if isinstance(first, str) and first.strip():
                    return first.strip()[:200]
                if isinstance(first, dict):
                    nested = _extract_source_from_output(first)
                    if nested:
                        return nested
    return None


def _summarize_output(output: Any, max_len: int = 160) -> str:
    if output is None:
        return ""
    if isinstance(output, str):
        text = output.strip()
    elif isinstance(output, dict):
        for key in ("summary", "message", "ist_time", "result", "text", "content"):
            val = output.get(key)
            if isinstance(val, str) and val.strip():
                text = val.strip()
                break
        else:
            text = json.dumps(output, ensure_ascii=False, default=str)
    else:
        text = str(output).strip()
    text = re.sub(r"\s+", " ", text)
    if len(text) > max_len:
        return text[: max_len - 3] + "..."
    return text


def _infer_target(tool_name: str, explicit_target: str | None = None) -> str:
    target = (explicit_target or "").strip().lower()
    if target in {"brain", "pc", "android"}:
        return target
    if tool_name.startswith("pc_"):
        return "pc"
    if tool_name.startswith("android_"):
        return "android"
    return "brain"


@dataclass
class PlanStep:
    """Single step inside a multi-step TaskPlan."""

    id: str
    index: int
    title: str
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    target: str = "brain"
    status: StepStatus = "Pending"
    requires_approval: bool = False
    approval_id: str | None = None
    output: Any = None
    error: str | None = None
    fallback_used: bool = False
    fallback_tool: str | None = None
    fallback_note: str | None = None
    source: str | None = None
    started_at: str | None = None
    finished_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "index": self.index,
            "title": self.title,
            "tool": self.tool,
            "arguments": dict(self.arguments),
            "target": self.target,
            "status": self.status,
            "requires_approval": self.requires_approval,
            "approval_id": self.approval_id,
            "output_summary": _summarize_output(self.output),
            "error": self.error,
            "fallback_used": self.fallback_used,
            "fallback_tool": self.fallback_tool,
            "fallback_note": self.fallback_note,
            "source": self.source,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


@dataclass
class TaskPlan:
    """Tracked multi-step task plan with live progress and cancellation state."""

    plan_id: str
    goal: str
    session_id: str
    steps: list[PlanStep] = field(default_factory=list)
    status: PlanStatus = "planning"
    summary: str = ""
    verification_note: str = ""
    sources: list[str] = field(default_factory=list)
    capped: bool = False
    original_step_count: int = 0
    cancel_requested: bool = False
    active_approval_id: str | None = None
    current_step_index: int = 0
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)

    def completed_count(self) -> int:
        return sum(1 for s in self.steps if s.status in {"Done", "Recovered"})

    def touch(self) -> None:
        self.updated_at = _utc_now_iso()

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "goal": self.goal,
            "session_id": self.session_id,
            "status": self.status,
            "steps": [s.to_dict() for s in self.steps],
            "total_steps": len(self.steps),
            "completed_steps": self.completed_count(),
            "current_step_index": self.current_step_index,
            "capped": self.capped,
            "original_step_count": self.original_step_count,
            "cancel_requested": self.cancel_requested,
            "active_approval_id": self.active_approval_id,
            "summary": self.summary,
            "verification_note": self.verification_note,
            "sources": list(self.sources),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def build_planner_prompt(user_goal: str, available_tools: list[str], *, max_steps: int = MAX_PLAN_STEPS) -> str:
    """Build a compact prompt instructing the LLM to emit a safe JSON step plan."""
    cap = max(1, min(int(max_steps), MAX_PLAN_STEPS))
    tool_list = ", ".join(sorted(available_tools)) if available_tools else "get_current_time, web_search_summary"
    return (
        "You are JARVIS Whole Job Mode task planner.\n"
        f"Break the user's goal into a concise JSON plan with at most {cap} sequential steps.\n"
        "Respond with ONLY valid JSON matching this schema (no markdown, no prose):\n"
        '{"steps": [{"title": "Short step label", "tool": "tool_name", "arguments": {}, "target": "brain"}]}\n'
        f"Available tools: {tool_list}\n"
        "Rules:\n"
        f"- Maximum {cap} steps. Combine trivial sub-actions when possible.\n"
        "- Use only real tool names from the list above.\n"
        "- Keep arguments minimal and exact.\n"
        f"User goal: {user_goal.strip()}"
    )


def build_verify_prompt(plan: TaskPlan) -> str:
    """Build a quick self-check prompt verifying step outcomes against the original goal."""
    lines = [
        "You are JARVIS verifying a completed multi-step plan against the user's original goal.",
        f"Goal: {plan.goal}",
        "Step results:",
    ]
    for step in plan.steps:
        detail = _summarize_output(step.output) or step.error or step.fallback_note or ""
        lines.append(f"- Step {step.index} [{step.status}] {step.title} ({step.tool}): {detail}")
    lines.append(
        "Write a crisp 2-3 sentence verification answer confirming what succeeded, "
        "noting any recovered or failed step honestly, and mentioning any key results or sources. "
        "Do not use markdown formatting."
    )
    return "\n".join(lines)


def parse_plan_json(
    raw_text: str,
    *,
    max_steps: int = MAX_PLAN_STEPS,
) -> tuple[list[PlanStep], bool, int]:
    """Parse an LLM JSON step plan and strictly enforce the max-step safety ceiling.

    Returns ``(steps, capped, original_step_count)``.
    """
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Planner returned an empty plan.")

    # Strip optional markdown code fences
    fence = _JSON_FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        # Attempt to locate the first JSON object or array
        start_obj = text.find("{")
        start_arr = text.find("[")
        candidates = [i for i in (start_obj, start_arr) if i != -1]
        if not candidates:
            raise ValueError("Planner output did not contain valid JSON.")
        start = min(candidates)
        end = max(text.rfind("}"), text.rfind("]"))
        if end <= start:
            raise ValueError("Planner output contained truncated JSON.")
        parsed = json.loads(text[start : end + 1])

    if isinstance(parsed, dict):
        raw_steps = parsed.get("steps")
    elif isinstance(parsed, list):
        raw_steps = parsed
    else:
        raise ValueError("Planner JSON must be an object with 'steps' or a JSON list.")

    if not isinstance(raw_steps, list) or not raw_steps:
        raise ValueError("Planner JSON contained no executable steps.")

    original_count = len(raw_steps)
    ceiling = max(1, min(int(max_steps), MAX_PLAN_STEPS))
    capped = original_count > ceiling
    trimmed = raw_steps[:ceiling]

    steps: list[PlanStep] = []
    for idx, item in enumerate(trimmed, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Plan step {idx} must be a JSON object.")
        tool = str(item.get("tool") or "").strip()
        if not tool:
            raise ValueError(f"Plan step {idx} is missing a 'tool' name.")
        title = str(item.get("title") or tool.replace("_", " ").title()).strip()
        raw_args = item.get("arguments")
        if raw_args is None:
            args: dict[str, Any] = {}
        elif isinstance(raw_args, dict):
            args = dict(raw_args)
        else:
            raise ValueError(f"Plan step {idx} arguments must be a JSON object.")
        target = _infer_target(tool, item.get("target"))
        steps.append(
            PlanStep(
                id=f"step_{idx}",
                index=idx,
                title=title,
                tool=tool,
                arguments=args,
                target=target,
            )
        )

    return steps, capped, original_count


def build_fallback_step(
    step: PlanStep,
    error_text: str,
    available_tools: set[str] | None = None,
) -> dict[str, Any] | None:
    """Choose at most 1 smart fallback tool call for a failed step."""
    if step.fallback_used:
        return None

    low_err = (error_text or "").lower()
    low_tool = (step.tool or "").lower()

    def _allowed(name: str) -> bool:
        return available_tools is None or name in available_tools

    # 1. Missing file / path not found -> search project knowledge or recall facts
    if any(m in low_err for m in _MISSING_FILE_MARKERS):
        query = str(
            step.arguments.get("path")
            or step.arguments.get("filename")
            or step.arguments.get("query")
            or step.title
        ).strip()
        if query:
            for candidate, args in (
                ("pc_list_files", {"query": query}),
                ("search_project_knowledge", {"query": query}),
                ("recall_facts", {"query": query}),
                ("memory_recall_facts", {"query": query}),
            ):
                if candidate != step.tool and _allowed(candidate):
                    return {
                        "tool": candidate,
                        "arguments": args,
                        "note": f"Original target missing; searched via {candidate} for '{query}'.",
                    }

    # 2. Temporary timeout / transient error -> retry same safe tool once
    if any(m in low_err for m in _TIMEOUT_MARKERS):
        return {
            "tool": step.tool,
            "arguments": dict(step.arguments),
            "note": "Retried once after temporary timeout or transient error.",
        }

    # 3. Web search failure -> fall back to local knowledge/memory
    if "web_search" in low_tool:
        query = str(step.arguments.get("query") or step.title).strip()
        for candidate in ("search_project_knowledge", "recall_facts"):
            if _allowed(candidate):
                return {
                    "tool": candidate,
                    "arguments": {"query": query},
                    "note": f"Web search unavailable; checked {candidate} instead.",
                }

    return None


def format_final_plan_answer(plan: TaskPlan, *, verify_note: str | None = None) -> str:
    """Format one clean, human-readable summary of the plan execution."""
    if plan.status == "cancelled":
        done = plan.completed_count()
        return f"Plan cancelled after completing {done} of {len(plan.steps)} steps."

    done = sum(1 for s in plan.steps if s.status == "Done")
    recovered = sum(1 for s in plan.steps if s.status == "Recovered")
    failed = [s for s in plan.steps if s.status == "Failed"]

    parts: list[str] = []
    if verify_note and verify_note.strip():
        parts.append(verify_note.strip())
    else:
        summary_bits = [f"Completed {done + recovered} of {len(plan.steps)} steps for '{plan.goal}'"]
        if recovered:
            summary_bits.append(f"({recovered} recovered via fallback)")
        header = " ".join(summary_bits) + "."
        parts.append(header)

        if failed:
            fail_details = "; ".join(
                f"Step {s.index} ({s.title}): {s.error or 'failed'}" for s in failed
            )
            parts.append(f"Could not complete: {fail_details}.")

    if plan.capped:
        parts.append(
            f"Note: Plan was capped from {plan.original_step_count} to {MAX_PLAN_STEPS} steps for safety."
        )

    if plan.sources:
        parts.append("Sources: " + ", ".join(plan.sources[:5]) + ".")

    return " ".join(parts).strip()


ExecuteStepFn = Callable[..., Awaitable[dict[str, Any]] | dict[str, Any]]
UpdateCallback = Callable[[dict[str, Any]], Awaitable[None] | None]
VerifyFn = Callable[[TaskPlan], Awaitable[str | None] | str | None]
FallbackPlannerFn = Callable[[TaskPlan, PlanStep, str], Awaitable[dict[str, Any] | None] | dict[str, Any] | None]


class TaskPlanner:
    """Executes multi-step task plans safely with live streaming, approval pauses, recovery, and cancel."""

    def __init__(
        self,
        *,
        max_steps: int = MAX_PLAN_STEPS,
        on_update: UpdateCallback | None = None,
        available_tools: set[str] | None = None,
    ) -> None:
        self.max_steps = max(1, min(int(max_steps), MAX_PLAN_STEPS))
        self._on_update = on_update
        self._available_tools = set(available_tools) if available_tools is not None else None
        self._plans: dict[str, TaskPlan] = {}
        self._approval_to_plan: dict[str, tuple[str, str]] = {}
        self._active_plan_id: str | None = None

    def set_on_update(self, callback: UpdateCallback | None) -> None:
        self._on_update = callback

    async def _emit(self, plan: TaskPlan) -> None:
        plan.touch()
        if self._on_update is None:
            return
        payload = plan.to_dict()
        try:
            res = self._on_update(payload)
            if inspect.isawaitable(res):
                await res
        except Exception as exc:  # noqa: BLE001
            logger.warning("TaskPlanner on_update callback failed: %s", exc)

    def get_plan(self, plan_id: str) -> dict[str, Any] | None:
        plan = self._plans.get(plan_id)
        return plan.to_dict() if plan is not None else None

    def get_active_plan(self) -> dict[str, Any] | None:
        if self._active_plan_id is None:
            return None
        plan = self._plans.get(self._active_plan_id)
        return plan.to_dict() if plan is not None else None

    def list_plans(self, limit: int = 10) -> list[dict[str, Any]]:
        items = list(self._plans.values())
        items.sort(key=lambda p: p.updated_at, reverse=True)
        return [p.to_dict() for p in items[: max(1, int(limit))]]

    def create_plan_from_steps(
        self,
        goal: str,
        raw_steps: list[dict[str, Any]],
        *,
        session_id: str = "dashboard",
        max_steps: int | None = None,
    ) -> TaskPlan:
        """Create and register a TaskPlan from structured step dicts, enforcing the safety ceiling."""
        encoded = json.dumps({"steps": raw_steps})
        return self.create_plan_from_json(
            goal,
            encoded,
            session_id=session_id,
            max_steps=max_steps,
        )

    def create_plan_from_json(
        self,
        goal: str,
        raw_json: str,
        *,
        session_id: str = "dashboard",
        max_steps: int | None = None,
    ) -> TaskPlan:
        """Parse JSON step plan, enforce max-step ceiling, and register the plan."""
        effective_max = self.max_steps if max_steps is None else max(1, min(int(max_steps), MAX_PLAN_STEPS))
        steps, capped, original_count = parse_plan_json(raw_json, max_steps=effective_max)
        plan = TaskPlan(
            plan_id=f"plan_{uuid4().hex[:10]}",
            goal=strip_planner_prefix(goal),
            session_id=session_id,
            steps=steps,
            status="planning",
            capped=capped,
            original_step_count=original_count,
        )
        self._plans[plan.plan_id] = plan
        self._active_plan_id = plan.plan_id
        return plan

    async def _invoke_executor(
        self,
        execute_step: ExecuteStepFn,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        confirmed: bool,
    ) -> dict[str, Any]:
        try:
            res = execute_step(tool_name, arguments, confirmed=confirmed)
            if inspect.isawaitable(res):
                res = await res
            if isinstance(res, dict):
                return res
            return {"ok": True, "output": res, "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "output": None, "error": str(exc)}

    async def execute_plan(
        self,
        plan: TaskPlan,
        *,
        safety_gate: SafetyGate,
        execute_step: ExecuteStepFn,
        confirmed_step_id: str | None = None,
        verify_fn: VerifyFn | None = None,
        fallback_planner_fn: FallbackPlannerFn | None = None,
    ) -> TaskPlan:
        """Execute remaining steps sequentially, honoring SafetyGate pauses, 1-step fallback, and cancel."""
        self._plans[plan.plan_id] = plan
        self._active_plan_id = plan.plan_id

        if plan.cancel_requested:
            return await self._finalize_cancelled(plan)

        plan.status = "running"
        plan.active_approval_id = None
        await self._emit(plan)

        while plan.current_step_index < len(plan.steps):
            if plan.cancel_requested:
                return await self._finalize_cancelled(plan)

            step = plan.steps[plan.current_step_index]
            if step.status in {"Done", "Recovered", "Failed", "Cancelled"}:
                plan.current_step_index += 1
                continue

            # Permanent denylist check (never bypassable, even with approval)
            if step.tool == "run_powershell":
                denied = check_permanent_denylist(str(step.arguments.get("command", "")))
                if denied:
                    step.status = "Failed"
                    step.error = denied
                    step.finished_at = _utc_now_iso()
                    plan.current_step_index += 1
                    await self._emit(plan)
                    continue

            # SafetyGate evaluation before every step
            decision = safety_gate.evaluate(step.tool, step.arguments)
            is_confirm_required = decision.safety_level == ToolTier.CONFIRM_REQUIRED
            already_confirmed = confirmed_step_id is not None and step.id == confirmed_step_id

            if is_confirm_required and not already_confirmed:
                approval_id = f"plan_{uuid4().hex[:10]}"
                step.requires_approval = True
                step.approval_id = approval_id
                step.status = "Waiting for Approval"
                plan.status = "waiting_for_approval"
                plan.active_approval_id = approval_id
                self._approval_to_plan[approval_id] = (plan.plan_id, step.id)
                await self._emit(plan)
                return plan

            # Clear confirmed flag once consumed
            if already_confirmed:
                confirmed_step_id = None
                if step.approval_id:
                    self._approval_to_plan.pop(step.approval_id, None)

            # Execute step
            step.status = "Running"
            step.started_at = _utc_now_iso()
            await self._emit(plan)

            result = await self._invoke_executor(
                execute_step,
                step.tool,
                step.arguments,
                confirmed=already_confirmed,
            )

            # Check if cancelled while step was running
            if plan.cancel_requested:
                if result.get("ok"):
                    step.status = "Done"
                    step.output = result.get("output")
                    src = _extract_source_from_output(step.output)
                    if src and src not in plan.sources:
                        step.source = src
                        plan.sources.append(src)
                else:
                    step.status = "Cancelled"
                    step.error = "Cancelled by user."
                step.finished_at = _utc_now_iso()
                plan.current_step_index += 1
                return await self._finalize_cancelled(plan)

            if result.get("ok"):
                step.status = "Done"
                step.output = result.get("output")
                step.error = None
                src = _extract_source_from_output(step.output)
                if src and src not in plan.sources:
                    step.source = src
                    plan.sources.append(src)
                step.finished_at = _utc_now_iso()
                plan.current_step_index += 1
                await self._emit(plan)
                continue

            # Step failed -> attempt AT MOST 1 smart fallback
            err_msg = str(result.get("error") or "Step execution failed.")
            fallback = None
            if not step.fallback_used:
                fallback = build_fallback_step(step, err_msg, self._available_tools)
                if fallback is None and fallback_planner_fn is not None:
                    try:
                        maybe_fb = fallback_planner_fn(plan, step, err_msg)
                        if inspect.isawaitable(maybe_fb):
                            maybe_fb = await maybe_fb
                        if isinstance(maybe_fb, dict) and maybe_fb.get("tool"):
                            fallback = maybe_fb
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Fallback planner failed for %s: %s", step.id, exc)

            if fallback is not None and not plan.cancel_requested:
                fb_tool = str(fallback["tool"]).strip()
                fb_args = dict(fallback.get("arguments") or {})
                fb_note = str(fallback.get("note") or f"Fallback via {fb_tool}").strip()
                step.fallback_used = True
                step.fallback_tool = fb_tool
                step.fallback_note = fb_note

                # Never bypass SafetyGate on a fallback step!
                fb_decision = safety_gate.evaluate(fb_tool, fb_args)
                if fb_decision.safety_level == ToolTier.CONFIRM_REQUIRED:
                    step.status = "Failed"
                    step.error = f"{err_msg} (Fallback '{fb_tool}' requires manual approval and was not auto-run.)"
                    step.finished_at = _utc_now_iso()
                    plan.current_step_index += 1
                    await self._emit(plan)
                    continue

                fb_result = await self._invoke_executor(
                    execute_step,
                    fb_tool,
                    fb_args,
                    confirmed=False,
                )
                if plan.cancel_requested:
                    step.status = "Cancelled"
                    step.error = "Cancelled by user."
                    step.finished_at = _utc_now_iso()
                    plan.current_step_index += 1
                    return await self._finalize_cancelled(plan)

                if fb_result.get("ok"):
                    step.status = "Recovered"
                    step.output = fb_result.get("output")
                    step.error = None
                    src = _extract_source_from_output(step.output)
                    if src and src not in plan.sources:
                        step.source = src
                        plan.sources.append(src)
                    step.finished_at = _utc_now_iso()
                    plan.current_step_index += 1
                    await self._emit(plan)
                    continue

                fb_err = str(fb_result.get("error") or "Fallback failed.")
                step.status = "Failed"
                step.error = f"{err_msg} (Fallback '{fb_tool}' also failed: {fb_err})"
                step.finished_at = _utc_now_iso()
                plan.current_step_index += 1
                await self._emit(plan)
                continue

            step.status = "Failed"
            step.error = err_msg
            step.finished_at = _utc_now_iso()
            plan.current_step_index += 1
            await self._emit(plan)

        # All steps finished -> run quick self-check against original goal
        if plan.cancel_requested:
            return await self._finalize_cancelled(plan)

        verify_note: str | None = None
        if verify_fn is not None:
            try:
                maybe_note = verify_fn(plan)
                if inspect.isawaitable(maybe_note):
                    maybe_note = await maybe_note
                if isinstance(maybe_note, str) and maybe_note.strip():
                    verify_note = maybe_note.strip()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Plan verification failed for %s: %s", plan.plan_id, exc)

        any_ok = any(s.status in {"Done", "Recovered"} for s in plan.steps)
        plan.status = "completed" if any_ok else "failed"
        plan.verification_note = verify_note or (
            f"Verified {plan.completed_count()}/{len(plan.steps)} steps completed."
        )
        plan.summary = format_final_plan_answer(plan, verify_note=verify_note)
        await self._emit(plan)
        return plan

    async def resume_plan(
        self,
        approval_id: str,
        *,
        approved: bool,
        safety_gate: SafetyGate,
        execute_step: ExecuteStepFn,
        verify_fn: VerifyFn | None = None,
        fallback_planner_fn: FallbackPlannerFn | None = None,
    ) -> TaskPlan | None:
        """Resume or cancel a plan paused on a CONFIRM_REQUIRED step."""
        mapping = self._approval_to_plan.pop(approval_id, None)
        if mapping is None:
            return None
        plan_id, step_id = mapping
        plan = self._plans.get(plan_id)
        if plan is None:
            return None

        plan.active_approval_id = None
        if not approved or plan.cancel_requested:
            for step in plan.steps:
                if step.id == step_id or step.status in {"Pending", "Waiting for Approval"}:
                    step.status = "Cancelled"
                    step.error = "Denied by user." if not approved and step.id == step_id else "Cancelled."
                    step.finished_at = _utc_now_iso()
            plan.cancel_requested = True
            plan.status = "cancelled"
            plan.summary = format_final_plan_answer(plan)
            await self._emit(plan)
            return plan

        return await self.execute_plan(
            plan,
            safety_gate=safety_gate,
            execute_step=execute_step,
            confirmed_step_id=step_id,
            verify_fn=verify_fn,
            fallback_planner_fn=fallback_planner_fn,
        )

    async def cancel_plan(self, plan_id: str | None = None) -> TaskPlan | None:
        """Immediately cancel an active or specified plan and halt remaining steps."""
        target_id = plan_id or self._active_plan_id
        if not target_id:
            return None
        plan = self._plans.get(target_id)
        if plan is None:
            return None
        plan.cancel_requested = True
        if plan.active_approval_id:
            self._approval_to_plan.pop(plan.active_approval_id, None)
            plan.active_approval_id = None
        return await self._finalize_cancelled(plan)

    async def _finalize_cancelled(self, plan: TaskPlan) -> TaskPlan:
        for step in plan.steps:
            if step.status in {"Pending", "Waiting for Approval"}:
                step.status = "Cancelled"
                step.error = step.error or "Cancelled by user."
                step.finished_at = _utc_now_iso()
        plan.status = "cancelled"
        plan.active_approval_id = None
        plan.summary = format_final_plan_answer(plan)
        await self._emit(plan)
        return plan
