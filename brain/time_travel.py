"""Milestone 39: Checkpointed Time-Travel Workflow Engine backed by LangGraph + SQLite.

Key guarantees:
- Every node in the multi-step workflow (Plan -> Research -> Draft -> Verify) saves a
  durable LangGraph ``checkpoint_id`` keyed by ``thread_id`` in SQLite.
- ``replay_from_checkpoint`` re-runs from a chosen past checkpoint without re-executing
  earlier expensive steps.
- ``fork_workflow_from_step`` calls ``update_state(past_config, new_values, as_node=...)``
  to branch from a chosen step with a correction while preserving the original timeline
  intact for side-by-side comparison.
- Strict safety rule: one-time approval receipts live strictly OUTSIDE the rewindable
  LangGraph state in a dedicated ``workflow_approval_receipts`` SQLite table. Any
  external side-effect (CONFIRM_REQUIRED) tool reached during a Replay or Fork ALWAYS
  requires fresh explicit approval and can never auto-replay a prior approval.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import logging
import re
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

try:
    from langchain_core.runnables import RunnableConfig
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt

    _LANGGRAPH_AVAILABLE = True
except ImportError:  # pragma: no cover - optional heavy dependency
    RunnableConfig = Any  # type: ignore[assignment,misc]
    SqliteSaver = None  # type: ignore[assignment,misc]
    END = "__end__"  # type: ignore[assignment]
    START = "__start__"  # type: ignore[assignment]
    StateGraph = None  # type: ignore[assignment,misc]
    Command = None  # type: ignore[assignment,misc]
    interrupt = None  # type: ignore[assignment,misc]
    _LANGGRAPH_AVAILABLE = False
from typing_extensions import TypedDict

from shared.protocol import utc_now_iso
from shared.safety import SafetyGate, SafetyLevel

logger = logging.getLogger(__name__)

WORKFLOW_STEPS: tuple[str, ...] = ("plan", "research", "draft", "verify")
_STEP_TO_INDEX: dict[str, int] = {name: idx + 1 for idx, name in enumerate(WORKFLOW_STEPS)}
_INDEX_TO_STEP: dict[int, str] = {idx + 1: name for idx, name in enumerate(WORKFLOW_STEPS)}
_PREV_NODE: dict[str, str] = {
    "plan": START,
    "research": "plan",
    "draft": "research",
    "verify": "draft",
}

# Tools that always represent external side effects and can never auto-replay.
SIDE_EFFECT_TOOL_KEYWORDS: tuple[str, ...] = (
    "email",
    "mail",
    "sms",
    "whatsapp",
    "call",
    "notify",
    "notification",
    "write_file",
    "save_file",
    "delete",
    "remove",
    "payment",
    "upi",
    "publish",
    "mqtt",
    "serial",
    "hardware",
    "powershell",
    "shutdown",
    "restart",
    "send_",
)

_SAFE_THREAD_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _normalize_thread_id(thread_id: str) -> str:
    cleaned = _SAFE_THREAD_RE.sub("-", (thread_id or "").strip()).strip("-")
    if not cleaned:
        raise ValueError("thread_id must be a non-empty identifier.")
    return cleaned[:120]


def _canonical_args_hash(arguments: dict[str, Any] | None) -> str:
    payload = json.dumps(arguments or {}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _json_dumps(data: Any) -> str:
    return json.dumps(data, sort_keys=True, default=str)


def _json_loads(raw: str | None, default: Any = None) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return default


def is_side_effect_tool(tool_name: str, safety_gate: SafetyGate | None = None) -> bool:
    """Return True if a tool requires fresh CONFIRM_REQUIRED approval on replay/fork."""
    clean = (tool_name or "").strip().lower()
    if not clean:
        return True
    if safety_gate is not None:
        spec = safety_gate.get(tool_name)
        if spec is not None and spec.safety_level == SafetyLevel.CONFIRM_REQUIRED:
            return True
    return any(kw in clean for kw in SIDE_EFFECT_TOOL_KEYWORDS)


class WorkflowState(TypedDict, total=False):
    """Rewindable LangGraph state (intentionally stores ZERO approval receipts/flags)."""

    goal: str
    context: dict[str, Any]
    corrections: list[dict[str, Any]]
    plan: str
    research: str
    draft: str
    verify: str
    executed_steps: list[str]
    side_effect_results: list[dict[str, Any]]
    status: str


@dataclass(frozen=True)
class StepExecutionContext:
    """Helper passed into 2-argument node callables for guarded side-effect calls."""

    thread_id: str
    step_name: str
    engine: "TimeTravelWorkflowEngine"

    def run_side_effect(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        executor: Callable[[], Any] | None = None,
        *,
        reason: str = "",
    ) -> dict[str, Any]:
        """Run a CONFIRM_REQUIRED side-effect tool gated by an external one-time receipt."""
        return self.engine.execute_guarded_side_effect(
            thread_id=self.thread_id,
            step_name=self.step_name,
            tool_name=tool_name,
            arguments=arguments or {},
            executor=executor,
            reason=reason,
        )


def _default_plan_node(state: WorkflowState) -> dict[str, Any]:
    goal = str(state.get("goal") or "").strip()
    corrections = list(state.get("corrections") or [])
    note = f" (Adjusted: {corrections[-1]['text']})" if corrections else ""
    return {
        "plan": f"Plan for '{goal}'{note}: 1) Gather facts, 2) Draft deliverable, 3) Verify constraints."
    }


def _default_research_node(state: WorkflowState) -> dict[str, Any]:
    goal = str(state.get("goal") or "").strip()
    plan = str(state.get("plan") or "")
    corrections = list(state.get("corrections") or [])
    applied = [c["text"] for c in corrections if c.get("step") in {"plan", "research"}]
    extra = f" | Applied corrections: {'; '.join(applied)}" if applied else ""
    return {
        "research": f"Research findings for '{goal}' based on plan ({len(plan)} chars){extra}."
    }


def _default_draft_node(state: WorkflowState) -> dict[str, Any]:
    goal = str(state.get("goal") or "").strip()
    research = str(state.get("research") or "")
    corrections = list(state.get("corrections") or [])
    applied = [c["text"] for c in corrections if c.get("step") in {"plan", "research", "draft"}]
    extra = f" | Revised for: {'; '.join(applied)}" if applied else ""
    return {
        "draft": f"Draft deliverable for '{goal}'. Basis: {research}{extra}"
    }


def _default_verify_node(state: WorkflowState) -> dict[str, Any]:
    draft = str(state.get("draft") or "")
    corrections = list(state.get("corrections") or [])
    applied = [c["text"] for c in corrections if c.get("step") == "verify"]
    extra = f" | Verification override: {'; '.join(applied)}" if applied else ""
    checks_ok = bool(draft.strip())
    verdict = "PASS" if checks_ok else "NEEDS_REVIEW"
    return {
        "verify": f"[{verdict}] Verified draft ({len(draft)} chars){extra}.",
        "status": "completed" if checks_ok else "needs_review",
    }


def _state_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Compute a clean field-level diff between two workflow state snapshots."""
    keys = ("goal", "plan", "research", "draft", "verify", "corrections", "status")
    diff: dict[str, dict[str, Any]] = {}
    for key in keys:
        old_val = before.get(key)
        new_val = after.get(key)
        if old_val != new_val:
            diff[key] = {"before": old_val, "after": new_val}
    return diff


def _summarize_output(value: Any, max_len: int = 180) -> str:
    if value is None:
        return ""
    text = str(value).strip().replace("\n", " ")
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."


class ApprovalReceiptStore:
    """One-time side-effect approval receipts stored strictly OUTSIDE LangGraph state.

    Every receipt starts as ``pending``, transitions to ``approved`` (or ``denied``)
    only on an explicit user decision, and is atomically marked ``consumed`` the
    single time its side-effect tool runs. Rewinding or forking the workflow graph
    never restores a consumed receipt.
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock) -> None:
        self._conn = conn
        self._lock = lock
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workflow_approval_receipts (
                    receipt_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    step_name TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    args_hash TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    safety_level TEXT NOT NULL DEFAULT 'CONFIRM_REQUIRED',
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    approved_at TEXT,
                    consumed_at TEXT
                )
                """
            )
            self._conn.commit()

    def get_or_create_pending(
        self,
        *,
        thread_id: str,
        step_name: str,
        tool_name: str,
        arguments: dict[str, Any],
        reason: str = "",
    ) -> dict[str, Any]:
        args_hash = _canonical_args_hash(arguments)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM workflow_approval_receipts
                WHERE thread_id = ? AND step_name = ? AND tool_name = ?
                  AND args_hash = ? AND status = 'pending'
                ORDER BY created_at DESC LIMIT 1
                """,
                (thread_id, step_name, tool_name, args_hash),
            ).fetchone()
            if row is not None:
                return self._row_to_dict(row)

            receipt_id = f"rcpt_{uuid4().hex[:12]}"
            now = utc_now_iso()
            self._conn.execute(
                """
                INSERT INTO workflow_approval_receipts (
                    receipt_id, thread_id, step_name, tool_name, arguments_json,
                    args_hash, reason, safety_level, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'CONFIRM_REQUIRED', 'pending', ?)
                """,
                (
                    receipt_id,
                    thread_id,
                    step_name,
                    tool_name,
                    _json_dumps(arguments),
                    args_hash,
                    reason or f"Tool '{tool_name}' requires fresh CONFIRM_REQUIRED approval.",
                    now,
                ),
            )
            self._conn.commit()
            return self.get_receipt(receipt_id)  # type: ignore[return-value]

    def get_receipt(self, receipt_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM workflow_approval_receipts WHERE receipt_id = ?",
                (receipt_id,),
            ).fetchone()
            return self._row_to_dict(row) if row is not None else None

    def approve_receipt(self, receipt_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM workflow_approval_receipts WHERE receipt_id = ?",
                (receipt_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Approval receipt '{receipt_id}' not found.")
            if row["status"] == "consumed":
                raise PermissionError(
                    f"Approval receipt '{receipt_id}' was already consumed and cannot be replayed."
                )
            if row["status"] == "denied":
                raise PermissionError(
                    f"Approval receipt '{receipt_id}' was denied and cannot be approved."
                )
            now = utc_now_iso()
            self._conn.execute(
                "UPDATE workflow_approval_receipts SET status = 'approved', approved_at = ? WHERE receipt_id = ?",
                (now, receipt_id),
            )
            self._conn.commit()
            return self.get_receipt(receipt_id)  # type: ignore[return-value]

    def deny_receipt(self, receipt_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM workflow_approval_receipts WHERE receipt_id = ?",
                (receipt_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Approval receipt '{receipt_id}' not found.")
            if row["status"] == "consumed":
                raise PermissionError(f"Approval receipt '{receipt_id}' was already consumed.")
            self._conn.execute(
                "UPDATE workflow_approval_receipts SET status = 'denied' WHERE receipt_id = ?",
                (receipt_id,),
            )
            self._conn.commit()
            return self.get_receipt(receipt_id)  # type: ignore[return-value]

    def consume_active_approved(
        self,
        *,
        thread_id: str,
        step_name: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Atomically consume a single unconsumed 'approved' receipt if one exists."""
        args_hash = _canonical_args_hash(arguments)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM workflow_approval_receipts
                WHERE thread_id = ? AND step_name = ? AND tool_name = ?
                  AND args_hash = ? AND status = 'approved'
                ORDER BY approved_at DESC LIMIT 1
                """,
                (thread_id, step_name, tool_name, args_hash),
            ).fetchone()
            if row is None:
                return None
            now = utc_now_iso()
            cur = self._conn.execute(
                """
                UPDATE workflow_approval_receipts
                SET status = 'consumed', consumed_at = ?
                WHERE receipt_id = ? AND status = 'approved'
                """,
                (now, row["receipt_id"]),
            )
            self._conn.commit()
            if cur.rowcount != 1:
                return None
            return self.get_receipt(str(row["receipt_id"]))

    def list_receipts(self, thread_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if thread_id:
                rows = self._conn.execute(
                    "SELECT * FROM workflow_approval_receipts WHERE thread_id = ? ORDER BY created_at DESC",
                    (thread_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM workflow_approval_receipts ORDER BY created_at DESC"
                ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "receipt_id": str(row["receipt_id"]),
            "thread_id": str(row["thread_id"]),
            "step_name": str(row["step_name"]),
            "tool_name": str(row["tool_name"]),
            "arguments": _json_loads(row["arguments_json"], {}),
            "reason": str(row["reason"]),
            "safety_level": str(row["safety_level"]),
            "status": str(row["status"]),
            "created_at": str(row["created_at"]),
            "approved_at": row["approved_at"],
            "consumed_at": row["consumed_at"],
        }


class TimeTravelWorkflowEngine:
    """Persistent LangGraph StateGraph workflow engine with Replay, Fork, and Receipt Safety."""

    def __init__(
        self,
        db_path: str | Path = "data/jarvis_memory.db",
        *,
        plan_fn: Callable[..., dict[str, Any]] | None = None,
        research_fn: Callable[..., dict[str, Any]] | None = None,
        draft_fn: Callable[..., dict[str, Any]] | None = None,
        verify_fn: Callable[..., dict[str, Any]] | None = None,
        safety_gate: SafetyGate | None = None,
        tool_executor: Callable[[str, dict[str, Any]], Any] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        if self.db_path.parent and str(self.db_path.parent) not in {".", ""}:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # Separate connection for LangGraph SqliteSaver to avoid commit collisions across threads.
        self._cp_conn = sqlite3.connect(str(self.db_path), check_same_thread=False)

        self.checkpointer = SqliteSaver(self._cp_conn) if _LANGGRAPH_AVAILABLE else None
        if self.checkpointer is not None:
            self.checkpointer.setup()

        self.receipts = ApprovalReceiptStore(self._conn, self._lock)
        self.safety_gate = safety_gate
        self._tool_executor = tool_executor
        self._init_metadata_schema()

        self._step_fns: dict[str, Callable[..., dict[str, Any]]] = {
            "plan": plan_fn or _default_plan_node,
            "research": research_fn or _default_research_node,
            "draft": draft_fn or _default_draft_node,
            "verify": verify_fn or _default_verify_node,
        }
        self._graph = self._build_graph() if _LANGGRAPH_AVAILABLE else None

    def _init_metadata_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workflow_threads (
                    thread_id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL,
                    latest_checkpoint_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workflow_branches (
                    branch_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    branch_label TEXT NOT NULL,
                    parent_branch_id TEXT,
                    fork_checkpoint_id TEXT,
                    fork_step_number INTEGER,
                    correction_text TEXT,
                    head_checkpoint_id TEXT,
                    state_snapshot_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def _invoke_step_fn(
        self,
        step_name: str,
        fn: Callable[..., dict[str, Any]],
        state: WorkflowState,
        config: dict[str, Any] | None,
    ) -> dict[str, Any]:
        thread_id = str((config or {}).get("configurable", {}).get("thread_id", "default"))
        ctx = StepExecutionContext(thread_id=thread_id, step_name=step_name, engine=self)
        sig = inspect.signature(fn)
        params = [
            p
            for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
        if has_varargs or len(params) >= 2:
            return dict(fn(state, ctx) or {})
        return dict(fn(state) or {})

    def _make_node(self, step_name: str) -> Callable[[WorkflowState, RunnableConfig | None], dict[str, Any]]:
        fn = self._step_fns[step_name]

        def _node(state: WorkflowState, config: RunnableConfig | None = None) -> dict[str, Any]:
            update = self._invoke_step_fn(step_name, fn, state, dict(config or {}))
            executed = list(state.get("executed_steps") or [])
            executed.append(step_name)
            update["executed_steps"] = executed
            if "status" not in update:
                update["status"] = "completed" if step_name == "verify" else f"after_{step_name}"
            return update

        # Resolve PEP 563 string annotation so LangGraph 1.3+ recognizes RunnableConfig without warnings.
        _node.__annotations__["config"] = RunnableConfig | None
        return _node

    def _build_graph(self) -> Any:
        builder = StateGraph(WorkflowState)
        for step_name in WORKFLOW_STEPS:
            builder.add_node(step_name, self._make_node(step_name))
        builder.add_edge(START, "plan")
        builder.add_edge("plan", "research")
        builder.add_edge("research", "draft")
        builder.add_edge("draft", "verify")
        builder.add_edge("verify", END)
        return builder.compile(checkpointer=self.checkpointer)

    def close(self) -> None:
        with self._lock:
            self._cp_conn.close()
            self._conn.close()

    # ------------------------------------------------------------------
    # Side-effect approval guard (strictly OUTSIDE rewindable state)
    # ------------------------------------------------------------------
    def execute_guarded_side_effect(
        self,
        *,
        thread_id: str,
        step_name: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        executor: Callable[[], Any] | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """Execute a CONFIRM_REQUIRED side-effect tool ONLY with a fresh unconsumed receipt.

        Never stores approval tokens inside LangGraph state so Replay and Fork ALWAYS
        demand fresh explicit approval.
        """
        tid = _normalize_thread_id(thread_id)
        args = dict(arguments or {})

        if not is_side_effect_tool(tool_name, self.safety_gate):
            run_fn = executor or (
                (lambda: self._tool_executor(tool_name, args)) if self._tool_executor else (lambda: {"ok": True})
            )
            output = run_fn()
            return {"executed": True, "tool_name": tool_name, "output": output, "safety_level": "SAFE"}

        consumed = self.receipts.consume_active_approved(
            thread_id=tid,
            step_name=step_name,
            tool_name=tool_name,
            arguments=args,
        )
        if consumed is None:
            pending = self.receipts.get_or_create_pending(
                thread_id=tid,
                step_name=step_name,
                tool_name=tool_name,
                arguments=args,
                reason=reason
                or (
                    f"Side-effect tool '{tool_name}' at step '{step_name}' requires fresh "
                    "CONFIRM_REQUIRED approval (prior receipts are never auto-replayed)."
                ),
            )
            resume_payload = interrupt(
                {
                    "kind": "confirm_required_side_effect",
                    "receipt_id": pending["receipt_id"],
                    "thread_id": tid,
                    "step_name": step_name,
                    "tool_name": tool_name,
                    "arguments": args,
                    "safety_level": SafetyLevel.CONFIRM_REQUIRED.value,
                    "reason": pending["reason"],
                }
            )
            if not (isinstance(resume_payload, dict) and resume_payload.get("approved") is True):
                return {
                    "executed": False,
                    "denied": True,
                    "tool_name": tool_name,
                    "receipt_id": pending["receipt_id"],
                    "safety_level": SafetyLevel.CONFIRM_REQUIRED.value,
                }
            # Double-check the external store to guarantee the resumed approval is valid & unconsumed.
            consumed = self.receipts.consume_active_approved(
                thread_id=tid,
                step_name=step_name,
                tool_name=tool_name,
                arguments=args,
            )
            if consumed is None:
                return {
                    "executed": False,
                    "denied": True,
                    "tool_name": tool_name,
                    "reason": "No fresh unconsumed approval receipt found.",
                    "safety_level": SafetyLevel.CONFIRM_REQUIRED.value,
                }

        run_fn = executor or (
            (lambda: self._tool_executor(tool_name, args)) if self._tool_executor else (lambda: {"ok": True})
        )
        output = run_fn()
        return {
            "executed": True,
            "tool_name": tool_name,
            "receipt_id": consumed["receipt_id"],
            "output": output,
            "safety_level": SafetyLevel.CONFIRM_REQUIRED.value,
        }

    # ------------------------------------------------------------------
    # Running, inspecting, replaying, forking, and approving workflows
    # ------------------------------------------------------------------
    def _extract_interrupt(self, raw_result: dict[str, Any]) -> dict[str, Any] | None:
        interrupts = raw_result.get("__interrupt__") or []
        if not interrupts:
            return None
        first = interrupts[0]
        val = getattr(first, "value", first)
        return dict(val) if isinstance(val, dict) else {"detail": str(val)}

    def _clean_state(self, raw_result: dict[str, Any]) -> dict[str, Any]:
        return {k: copy.deepcopy(v) for k, v in raw_result.items() if k != "__interrupt__"}

    def _upsert_thread(
        self,
        *,
        thread_id: str,
        goal: str,
        status: str,
        latest_checkpoint_id: str | None,
    ) -> None:
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO workflow_threads (thread_id, goal, status, latest_checkpoint_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(thread_id) DO UPDATE SET
                    status = excluded.status,
                    latest_checkpoint_id = excluded.latest_checkpoint_id,
                    updated_at = excluded.updated_at
                """,
                (thread_id, goal, status, latest_checkpoint_id, now, now),
            )
            self._conn.commit()

    def _save_branch(
        self,
        *,
        branch_id: str,
        thread_id: str,
        branch_label: str,
        parent_branch_id: str | None,
        fork_checkpoint_id: str | None,
        fork_step_number: int | None,
        correction_text: str | None,
        head_checkpoint_id: str | None,
        state_snapshot: dict[str, Any],
        status: str,
    ) -> None:
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO workflow_branches (
                    branch_id, thread_id, branch_label, parent_branch_id,
                    fork_checkpoint_id, fork_step_number, correction_text,
                    head_checkpoint_id, state_snapshot_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(branch_id) DO UPDATE SET
                    head_checkpoint_id = excluded.head_checkpoint_id,
                    state_snapshot_json = excluded.state_snapshot_json,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    branch_id,
                    thread_id,
                    branch_label,
                    parent_branch_id,
                    fork_checkpoint_id,
                    fork_step_number,
                    correction_text,
                    head_checkpoint_id,
                    _json_dumps(state_snapshot),
                    status,
                    now,
                    now,
                ),
            )
            self._conn.commit()

    def _get_branch_row(self, branch_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM workflow_branches WHERE branch_id = ?",
                (branch_id,),
            ).fetchone()
            return self._branch_row_to_dict(row) if row is not None else None

    @staticmethod
    def _branch_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "branch_id": str(row["branch_id"]),
            "thread_id": str(row["thread_id"]),
            "branch_label": str(row["branch_label"]),
            "parent_branch_id": row["parent_branch_id"],
            "fork_checkpoint_id": row["fork_checkpoint_id"],
            "fork_step_number": row["fork_step_number"],
            "correction_text": row["correction_text"],
            "head_checkpoint_id": row["head_checkpoint_id"],
            "state": _json_loads(row["state_snapshot_json"], {}),
            "status": str(row["status"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def start_workflow(
        self,
        goal: str,
        *,
        thread_id: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a new 4-step workflow (Plan -> Research -> Draft -> Verify) with SQLite checkpoints."""
        clean_goal = (goal or "").strip()
        if not clean_goal:
            raise ValueError("Workflow goal must not be empty.")
        tid = _normalize_thread_id(thread_id or f"wf-{uuid4().hex[:8]}")
        config = {"configurable": {"thread_id": tid}}

        initial_state: WorkflowState = {
            "goal": clean_goal,
            "context": dict(context or {}),
            "corrections": [],
            "plan": "",
            "research": "",
            "draft": "",
            "verify": "",
            "executed_steps": [],
            "side_effect_results": [],
            "status": "running",
        }
        with self._lock:
            raw = self._graph.invoke(initial_state, config)
            snapshot = self._graph.get_state(config)
            head_cp = str(snapshot.config["configurable"]["checkpoint_id"])

        pending = self._extract_interrupt(raw)
        clean_state = self._clean_state(raw)
        status = "confirmation_required" if pending else str(clean_state.get("status") or "completed")

        self._upsert_thread(
            thread_id=tid,
            goal=clean_goal,
            status=status,
            latest_checkpoint_id=head_cp,
        )
        branch_id = f"{tid}:main"
        self._save_branch(
            branch_id=branch_id,
            thread_id=tid,
            branch_label="main",
            parent_branch_id=None,
            fork_checkpoint_id=None,
            fork_step_number=None,
            correction_text=None,
            head_checkpoint_id=head_cp,
            state_snapshot=clean_state,
            status=status,
        )
        return {
            "ok": True,
            "thread_id": tid,
            "branch_id": branch_id,
            "branch_label": "main",
            "goal": clean_goal,
            "head_checkpoint_id": head_cp,
            "status": status,
            "confirmation_required": pending is not None,
            "pending_approval": pending,
            "state": clean_state,
        }

    def get_state_history(self, thread_id: str) -> list[Any]:
        """Return durable LangGraph StateSnapshot objects from SQLite checkpointer."""
        tid = _normalize_thread_id(thread_id)
        config = {"configurable": {"thread_id": tid}}
        with self._lock:
            return list(self._graph.get_state_history(config))

    def list_threads(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM workflow_threads ORDER BY updated_at DESC"
            ).fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                branches = self._conn.execute(
                    "SELECT COUNT(*) FROM workflow_branches WHERE thread_id = ?",
                    (row["thread_id"],),
                ).fetchone()[0]
                out.append(
                    {
                        "thread_id": str(row["thread_id"]),
                        "goal": str(row["goal"]),
                        "status": str(row["status"]),
                        "latest_checkpoint_id": row["latest_checkpoint_id"],
                        "branch_count": int(branches),
                        "created_at": str(row["created_at"]),
                        "updated_at": str(row["updated_at"]),
                    }
                )
            return out

    def _find_entry_and_result_checkpoints(
        self,
        history: list[Any],
        step_name: str,
        *,
        prefer_branch_head: str | None = None,
    ) -> tuple[Any | None, Any | None]:
        """Find the checkpoint BEFORE running ``step_name`` and the checkpoint AFTER it."""
        # Restrict walk to the target branch ancestry when specified.
        scoped: list[Any] = history
        if prefer_branch_head:
            by_id = {str(h.config["configurable"]["checkpoint_id"]): h for h in history}
            cur = by_id.get(prefer_branch_head)
            if cur is not None:
                chain: list[Any] = []
                seen: set[str] = set()
                while cur is not None:
                    cid = str(cur.config["configurable"]["checkpoint_id"])
                    if cid in seen:
                        break
                    seen.add(cid)
                    chain.append(cur)
                    parent_cfg = getattr(cur, "parent_config", None)
                    parent_id = (
                        str(parent_cfg["configurable"]["checkpoint_id"])
                        if parent_cfg and parent_cfg.get("configurable", {}).get("checkpoint_id")
                        else None
                    )
                    cur = by_id.get(parent_id) if parent_id else None
                scoped = chain

        step_idx = WORKFLOW_STEPS.index(step_name)
        next_target = WORKFLOW_STEPS[step_idx + 1] if step_idx + 1 < len(WORKFLOW_STEPS) else None

        entry_snap = None
        result_snap = None
        for snap in scoped:
            nxt = tuple(snap.next or ())
            if entry_snap is None and nxt == (step_name,):
                entry_snap = snap
            if result_snap is None:
                if next_target is not None and nxt == (next_target,):
                    result_snap = snap
                elif next_target is None and nxt == () and bool((snap.values or {}).get("verify")):
                    result_snap = snap
        return entry_snap, result_snap

    def list_workflow_checkpoints(
        self,
        thread_id: str,
        *,
        branch_id: str | None = None,
    ) -> dict[str, Any]:
        """Return a clean numbered timeline of durable checkpoints and branches for a thread."""
        tid = _normalize_thread_id(thread_id)
        history = self.get_state_history(tid)
        with self._lock:
            thread_row = self._conn.execute(
                "SELECT * FROM workflow_threads WHERE thread_id = ?",
                (tid,),
            ).fetchone()
            branch_rows = self._conn.execute(
                "SELECT * FROM workflow_branches WHERE thread_id = ? ORDER BY created_at ASC",
                (tid,),
            ).fetchall()

        if not history and thread_row is None:
            return {
                "ok": False,
                "thread_id": tid,
                "error": f"No checkpoints found for workflow '{tid}'.",
                "steps": [],
                "checkpoints": [],
                "branches": [],
                "pending_receipts": [],
            }

        branches = [self._branch_row_to_dict(r) for r in branch_rows]
        active_branch = None
        if branch_id:
            active_branch = next((b for b in branches if b["branch_id"] == branch_id), None)
        if active_branch is None and branches:
            active_branch = branches[0]
        active_head = active_branch["head_checkpoint_id"] if active_branch else None

        steps: list[dict[str, Any]] = []
        for idx, step_name in enumerate(WORKFLOW_STEPS, start=1):
            entry_snap, result_snap = self._find_entry_and_result_checkpoints(
                history,
                step_name,
                prefer_branch_head=active_head,
            )
            entry_cid = (
                str(entry_snap.config["configurable"]["checkpoint_id"])
                if entry_snap is not None
                else None
            )
            result_cid = (
                str(result_snap.config["configurable"]["checkpoint_id"])
                if result_snap is not None
                else None
            )
            output_val = (result_snap.values or {}).get(step_name) if result_snap is not None else None
            has_interrupt = bool(entry_snap is not None and getattr(entry_snap, "interrupts", ()))
            if result_snap is not None and output_val:
                step_status = "completed"
            elif has_interrupt:
                step_status = "confirmation_required"
            elif entry_snap is not None:
                step_status = "pending"
            else:
                step_status = "not_reached"

            steps.append(
                {
                    "step_number": idx,
                    "step_name": step_name,
                    "title": step_name.capitalize(),
                    "checkpoint_id": entry_cid,
                    "result_checkpoint_id": result_cid,
                    "status": step_status,
                    "output": output_val or "",
                    "output_preview": _summarize_output(output_val),
                    "next_node": step_name,
                }
            )

        raw_checkpoints = [
            {
                "checkpoint_id": str(h.config["configurable"]["checkpoint_id"]),
                "parent_checkpoint_id": (
                    str(h.parent_config["configurable"]["checkpoint_id"])
                    if h.parent_config and h.parent_config.get("configurable", {}).get("checkpoint_id")
                    else None
                ),
                "next": list(h.next or ()),
                "step": (h.metadata or {}).get("step"),
                "source": (h.metadata or {}).get("source"),
                "has_interrupt": bool(getattr(h, "interrupts", ())),
            }
            for h in history
        ]

        pending_receipts = [
            r for r in self.receipts.list_receipts(tid) if r["status"] == "pending"
        ]
        goal = (
            str(thread_row["goal"])
            if thread_row is not None
            else str((history[0].values or {}).get("goal", ""))
        )
        return {
            "ok": True,
            "thread_id": tid,
            "goal": goal,
            "status": str(thread_row["status"]) if thread_row is not None else "unknown",
            "steps": steps,
            "checkpoints": raw_checkpoints,
            "checkpoint_count": len(raw_checkpoints),
            "branches": branches,
            "pending_receipts": pending_receipts,
        }

    def replay_from_checkpoint(self, thread_id: str, checkpoint_id: str) -> dict[str, Any]:
        """Replay a workflow from a past checkpoint_id without re-running earlier steps.

        Any CONFIRM_REQUIRED side-effect tool reached during replay MUST obtain a fresh
        one-time approval receipt; prior consumed receipts are never reused.
        """
        tid = _normalize_thread_id(thread_id)
        cid = (checkpoint_id or "").strip()
        if not cid:
            raise ValueError("checkpoint_id is required for replay.")

        history = self.get_state_history(tid)
        target = next(
            (h for h in history if str(h.config["configurable"]["checkpoint_id"]) == cid),
            None,
        )
        if target is None:
            raise KeyError(f"Checkpoint '{cid}' not found on thread '{tid}'.")

        target_next = tuple(target.next or ())
        rerun_from = target_next[0] if target_next else None
        if rerun_from in _STEP_TO_INDEX:
            idx = _STEP_TO_INDEX[rerun_from]
            reused_steps = list(WORKFLOW_STEPS[: idx - 1])
            rerun_steps = list(WORKFLOW_STEPS[idx - 1 :])
        else:
            reused_steps = list(WORKFLOW_STEPS)
            rerun_steps = []

        target_config = {"configurable": {"thread_id": tid, "checkpoint_ns": "", "checkpoint_id": cid}}
        with self._lock:
            raw = self._graph.invoke(None, target_config)
            latest = self._graph.get_state({"configurable": {"thread_id": tid}})
            new_head_cp = str(latest.config["configurable"]["checkpoint_id"])

        pending = self._extract_interrupt(raw)
        clean_state = self._clean_state(raw)
        status = "confirmation_required" if pending else str(clean_state.get("status") or "completed")

        with self._lock:
            thread_row = self._conn.execute(
                "SELECT goal FROM workflow_threads WHERE thread_id = ?",
                (tid,),
            ).fetchone()
            goal = str(thread_row["goal"]) if thread_row else str(clean_state.get("goal") or "")

        self._upsert_thread(
            thread_id=tid,
            goal=goal,
            status=status,
            latest_checkpoint_id=new_head_cp,
        )
        return {
            "ok": True,
            "operation": "replay",
            "thread_id": tid,
            "replayed_from_checkpoint_id": cid,
            "head_checkpoint_id": new_head_cp,
            "reused_steps": reused_steps,
            "rerun_steps": rerun_steps,
            "status": status,
            "confirmation_required": pending is not None,
            "pending_approval": pending,
            "state": clean_state,
        }

    def fork_workflow_from_step(
        self,
        thread_id: str,
        step_number: int,
        correction_text: str,
        *,
        state_updates: dict[str, Any] | None = None,
        parent_branch_id: str | None = None,
    ) -> dict[str, Any]:
        """Fork from step_number via update_state(), keeping the original branch intact.

        Re-runs from ``step_number`` onward without re-executing earlier steps, and
        returns a side-by-side comparison against the original branch.
        """
        tid = _normalize_thread_id(thread_id)
        if step_number not in _INDEX_TO_STEP:
            raise ValueError(
                f"step_number must be between 1 and {len(WORKFLOW_STEPS)} "
                f"({', '.join(f'{i}={n}' for i, n in _INDEX_TO_STEP.items())})."
            )
        clean_correction = (correction_text or "").strip()
        if not clean_correction and not state_updates:
            raise ValueError("correction_text or state_updates must be provided to fork.")

        target_step = _INDEX_TO_STEP[step_number]
        prev_node = _PREV_NODE[target_step]
        reused_steps = list(WORKFLOW_STEPS[: step_number - 1])
        rerun_steps = list(WORKFLOW_STEPS[step_number - 1 :])

        history = self.get_state_history(tid)
        if not history:
            raise KeyError(f"No checkpoints found for workflow '{tid}'.")

        with self._lock:
            existing_branches = [
                self._branch_row_to_dict(r)
                for r in self._conn.execute(
                    "SELECT * FROM workflow_branches WHERE thread_id = ? ORDER BY created_at ASC",
                    (tid,),
                ).fetchall()
            ]

        base_branch = None
        if parent_branch_id:
            base_branch = next((b for b in existing_branches if b["branch_id"] == parent_branch_id), None)
        if base_branch is None and existing_branches:
            base_branch = existing_branches[0]

        original_state = copy.deepcopy(base_branch["state"]) if base_branch else copy.deepcopy(dict(history[0].values or {}))
        entry_snap, _ = self._find_entry_and_result_checkpoints(
            history,
            target_step,
            prefer_branch_head=base_branch["head_checkpoint_id"] if base_branch else None,
        )
        if entry_snap is None:
            raise KeyError(f"Could not find checkpoint for step {step_number} ('{target_step}') on thread '{tid}'.")

        past_checkpoint_id = str(entry_snap.config["configurable"]["checkpoint_id"])
        past_config = {"configurable": {"thread_id": tid, "checkpoint_ns": "", "checkpoint_id": past_checkpoint_id}}

        # Build updated state values for the forked branch.
        corrections = list((entry_snap.values or {}).get("corrections") or [])
        if clean_correction:
            corrections.append(
                {
                    "step_number": step_number,
                    "step": target_step,
                    "text": clean_correction,
                    "created_at": utc_now_iso(),
                }
            )
        new_values: dict[str, Any] = {"corrections": corrections}
        if state_updates:
            for k, v in state_updates.items():
                # Never allow callers to inject approval tokens into graph state.
                if "approv" in k.lower() or "receipt" in k.lower() or "confirm" in k.lower():
                    continue
                new_values[k] = v

        with self._lock:
            fork_config = self._graph.update_state(past_config, new_values, as_node=prev_node)
            fork_cp_id = str(fork_config["configurable"]["checkpoint_id"])
            raw = self._graph.invoke(None, fork_config)
            latest = self._graph.get_state({"configurable": {"thread_id": tid}})
            new_head_cp = str(latest.config["configurable"]["checkpoint_id"])

        pending = self._extract_interrupt(raw)
        new_state = self._clean_state(raw)
        new_status = "confirmation_required" if pending else str(new_state.get("status") or "completed")

        fork_num = sum(1 for b in existing_branches if b["branch_label"] != "main") + 1
        branch_label = f"fork-{fork_num}"
        new_branch_id = f"{tid}:{branch_label}"
        self._save_branch(
            branch_id=new_branch_id,
            thread_id=tid,
            branch_label=branch_label,
            parent_branch_id=base_branch["branch_id"] if base_branch else None,
            fork_checkpoint_id=past_checkpoint_id,
            fork_step_number=step_number,
            correction_text=clean_correction,
            head_checkpoint_id=new_head_cp,
            state_snapshot=new_state,
            status=new_status,
        )
        self._upsert_thread(
            thread_id=tid,
            goal=str(new_state.get("goal") or original_state.get("goal") or ""),
            status=new_status,
            latest_checkpoint_id=new_head_cp,
        )

        return {
            "ok": True,
            "operation": "fork",
            "thread_id": tid,
            "branch_id": new_branch_id,
            "branch_label": branch_label,
            "parent_branch_id": base_branch["branch_id"] if base_branch else None,
            "forked_from_step": step_number,
            "forked_from_node": target_step,
            "fork_checkpoint_id": past_checkpoint_id,
            "updated_checkpoint_id": fork_cp_id,
            "head_checkpoint_id": new_head_cp,
            "correction_text": clean_correction,
            "reused_steps": reused_steps,
            "rerun_steps": rerun_steps,
            "original_result": original_state,
            "new_result": new_state,
            "diff": _state_diff(original_state, new_state),
            "status": new_status,
            "confirmation_required": pending is not None,
            "pending_approval": pending,
        }

    def resolve_approval_and_resume(
        self,
        thread_id: str,
        receipt_id: str,
        *,
        approved: bool,
        branch_id: str | None = None,
    ) -> dict[str, Any]:
        """Approve or deny a pending external side-effect receipt and resume the workflow."""
        tid = _normalize_thread_id(thread_id)
        if approved:
            receipt = self.receipts.approve_receipt(receipt_id)
        else:
            receipt = self.receipts.deny_receipt(receipt_id)

        config = {"configurable": {"thread_id": tid}}
        with self._lock:
            raw = self._graph.invoke(
                Command(
                    resume={
                        "receipt_id": receipt["receipt_id"],
                        "approved": bool(approved),
                    }
                ),
                config,
            )
            latest = self._graph.get_state(config)
            new_head_cp = str(latest.config["configurable"]["checkpoint_id"])

        pending = self._extract_interrupt(raw)
        clean_state = self._clean_state(raw)
        status = (
            "confirmation_required"
            if pending
            else ("cancelled" if not approved else str(clean_state.get("status") or "completed"))
        )

        # Update matching branch head snapshot if present.
        with self._lock:
            target_branch = None
            if branch_id:
                target_branch = self._get_branch_row(branch_id)
            if target_branch is None:
                row = self._conn.execute(
                    "SELECT * FROM workflow_branches WHERE thread_id = ? ORDER BY updated_at DESC LIMIT 1",
                    (tid,),
                ).fetchone()
                target_branch = self._branch_row_to_dict(row) if row else None

        if target_branch is not None:
            self._save_branch(
                branch_id=target_branch["branch_id"],
                thread_id=tid,
                branch_label=target_branch["branch_label"],
                parent_branch_id=target_branch["parent_branch_id"],
                fork_checkpoint_id=target_branch["fork_checkpoint_id"],
                fork_step_number=target_branch["fork_step_number"],
                correction_text=target_branch["correction_text"],
                head_checkpoint_id=new_head_cp,
                state_snapshot=clean_state,
                status=status,
            )

        self._upsert_thread(
            thread_id=tid,
            goal=str(clean_state.get("goal") or ""),
            status=status,
            latest_checkpoint_id=new_head_cp,
        )
        return {
            "ok": True,
            "thread_id": tid,
            "receipt": self.receipts.get_receipt(receipt_id),
            "head_checkpoint_id": new_head_cp,
            "status": status,
            "confirmation_required": pending is not None,
            "pending_approval": pending,
            "state": clean_state,
        }
