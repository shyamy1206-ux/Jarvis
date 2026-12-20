"""Milestone 17: Async background Specialist Workers with SQLite job queue and hard safety limits."""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import uuid4

from brain.knowledge_base import ProjectKnowledgeBase
from brain.memory import MemoryStore
from pc_agent.tools.file_share import resolve_safe_shared_path
from shared.protocol import utc_now_iso

logger = logging.getLogger(__name__)

WORKER_LABELS: dict[str, str] = {
    "researcher": "Researcher",
    "code_reviewer": "Code Reviewer",
    "project_planner": "Meeting / Project Planner",
}

# Tools strictly forbidden inside any background worker
WORKER_FORBIDDEN_TOOLS: frozenset[str] = frozenset(
    {
        "run_powershell",
        "pc_run_powershell",
        "delete_file",
        "pc_delete_file",
        "gui_click",
        "gui_type_text",
        "pc_type_text",
        "gui_screenshot",
        "pc_take_screenshot",
        "lock_or_shutdown",
        "pc_shutdown_or_restart",
        "edit_file",
        "write_code",
    }
)

MAX_WORKER_STEPS = 6
DEFAULT_WORKER_TIMEOUT_S = 60.0


def assert_worker_tool_allowed(tool_name: str) -> None:
    """Block shell, deletion, GUI, and unapproved code-editing tools inside workers."""
    if tool_name in WORKER_FORBIDDEN_TOOLS:
        raise PermissionError(
            f"Background workers are forbidden from calling '{tool_name}'."
        )


def _write_report(shared_dir: str | Path, job_id: str, worker_type: str, content: str) -> str:
    rel = f"reports/{worker_type}_{job_id}.md"
    target = resolve_safe_shared_path(rel, shared_dir=shared_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return rel


def _review_code_text(filename: str, text: str) -> list[str]:
    """Read-only static heuristic check flagging potential bugs/risks for Code Reviewer."""
    findings: list[str] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if "TODO" in stripped or "FIXME" in stripped:
            findings.append(f"- `{filename}:{idx}` — Pending TODO/FIXME: `{stripped[:80]}`")
        if re.search(r"\bexcept\s*:", stripped):
            findings.append(f"- `{filename}:{idx}` — Bare `except:` catches system exits; catch a specific exception.")
        if re.search(r"\beval\s*\(", stripped):
            findings.append(f"- `{filename}:{idx}` — Potential unsafe `eval()` call; validate or avoid.")
        if re.search(r"(api_key|password|secret|token)\s*=\s*['\"][^'\"]{6,}['\"]", stripped, re.IGNORECASE):
            findings.append(f"- `{filename}:{idx}` — Possible hardcoded secret literal; move to `.env`.")
    return findings


class BackgroundJobManager:
    """Lightweight SQLite-backed async job queue for Researcher, Code Reviewer, and Planner workers."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        shared_dir: str | Path = "data/shared",
        knowledge_base: ProjectKnowledgeBase | None = None,
        memory_store: MemoryStore | None = None,
        max_steps: int = MAX_WORKER_STEPS,
        timeout_seconds: float = DEFAULT_WORKER_TIMEOUT_S,
        on_complete: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        is_paused_fn: Callable[[str], bool] | None = None,
        web_search_fn: Callable[[str], dict[str, Any]] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:" and self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.shared_dir = Path(shared_dir).expanduser().resolve()
        self.kb = knowledge_base
        self.memory = memory_store
        self.max_steps = max_steps
        self.timeout_seconds = timeout_seconds
        self._on_complete = on_complete
        self._is_paused_fn = is_paused_fn or (lambda _owner: False)
        self._web_search_fn = web_search_fn
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS background_jobs (
                    job_id TEXT PRIMARY KEY,
                    owner_name TEXT NOT NULL,
                    worker_type TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'waiting_approval', 'done', 'failed')),
                    progress_note TEXT NOT NULL DEFAULT '',
                    result_path TEXT,
                    steps_used INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def close(self) -> None:
        for task in list(self._tasks.values()):
            if not task.done():
                task.cancel()
        with self._lock:
            self._conn.close()

    def _update_job(
        self,
        job_id: str,
        *,
        status: str,
        progress_note: str = "",
        result_path: str | None = None,
        steps_used: int | None = None,
    ) -> dict[str, Any]:
        fields = ["status = ?", "progress_note = ?", "updated_at = ?"]
        params: list[Any] = [status, progress_note, utc_now_iso()]
        if result_path is not None:
            fields.append("result_path = ?")
            params.append(result_path)
        if steps_used is not None:
            fields.append("steps_used = ?")
            params.append(steps_used)
        params.append(job_id)
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE background_jobs SET {', '.join(fields)} WHERE job_id = ?", tuple(params))
        return self.get_job(job_id) or {}

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM background_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def check_background_jobs(self, *, owner_name: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        """SAFE: List recent background jobs and statuses."""
        with self._lock:
            if owner_name:
                rows = self._conn.execute(
                    "SELECT * FROM background_jobs WHERE lower(owner_name) = ? ORDER BY created_at DESC LIMIT ?",
                    (owner_name.strip().lower(), limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM background_jobs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def start_background_job(
        self,
        worker_type: str,
        goal: str,
        *,
        owner_name: str = "host",
        custom_runner: Callable[[str], Awaitable[str]] | None = None,
    ) -> dict[str, Any]:
        """SAFE: Enqueue a background specialist worker and return immediately."""
        wtype = (worker_type or "").strip().lower().replace(" ", "_")
        if wtype not in WORKER_LABELS:
            raise ValueError(
                f"Unknown worker_type '{worker_type}'. Use: {', '.join(WORKER_LABELS)}."
            )
        clean_goal = (goal or "").strip()
        if not clean_goal:
            raise ValueError("Worker goal must not be empty.")

        job_id = uuid4().hex[:10]
        now = utc_now_iso()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO background_jobs (
                    job_id, owner_name, worker_type, goal, status, progress_note, result_path, steps_used, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'queued', 'Queued', NULL, 0, ?, ?)
                """,
                (job_id, owner_name.strip(), wtype, clean_goal, now, now),
            )

        task = asyncio.create_task(
            self._execute_job(job_id=job_id, worker_type=wtype, goal=clean_goal, owner_name=owner_name, custom_runner=custom_runner)
        )
        self._tasks[job_id] = task
        label = WORKER_LABELS[wtype]
        return {
            "job_id": job_id,
            "worker_type": wtype,
            "status": "queued",
            "reply": f"Got it, I started the {label} in the background. I'll tell you when it's done.",
        }

    async def cancel_background_job(self, job_id: str) -> dict[str, Any]:
        """SAFE: Cancel a running or queued background job cleanly."""
        rid = (job_id or "").strip()
        job = self.get_job(rid)
        if job is None:
            return {"ok": False, "error": f"Background job '{rid}' not found."}

        task = self._tasks.pop(rid, None)
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        updated = self._update_job(rid, status="failed", progress_note="Cancelled by user")
        return {"ok": True, "job": updated}

    async def _execute_job(
        self,
        *,
        job_id: str,
        worker_type: str,
        goal: str,
        owner_name: str,
        custom_runner: Callable[[str], Awaitable[str]] | None = None,
    ) -> None:
        self._update_job(job_id, status="running", progress_note="Working...")
        steps = 0
        try:
            async def _run_worker() -> str:
                nonlocal steps
                if custom_runner is not None:
                    steps += 1
                    if steps > self.max_steps:
                        raise RuntimeError("Worker exceeded max_steps limit.")
                    return await custom_runner(goal)

                if worker_type == "researcher":
                    return self._run_researcher(job_id, goal, bump_step=lambda: self._bump_step(job_id))
                if worker_type == "code_reviewer":
                    return self._run_code_reviewer(job_id, goal, bump_step=lambda: self._bump_step(job_id))
                return self._run_project_planner(job_id, goal, bump_step=lambda: self._bump_step(job_id))

            result_path = await asyncio.wait_for(_run_worker(), timeout=self.timeout_seconds)
            final_job = self._update_job(
                job_id,
                status="done",
                progress_note="Completed",
                result_path=result_path,
            )
            if self._on_complete is not None:
                announce = not bool(self._is_paused_fn(owner_name))
                await self._on_complete(
                    {
                        "job": final_job,
                        "announce_voice": announce,
                        "summary": f"{WORKER_LABELS[worker_type]} finished. Report saved to {result_path}.",
                    }
                )
        except asyncio.CancelledError:
            self._update_job(job_id, status="failed", progress_note="Cancelled by user")
            raise
        except asyncio.TimeoutError:
            self._update_job(job_id, status="failed", progress_note=f"Timed out after {self.timeout_seconds}s")
        except Exception as exc:  # noqa: BLE001
            self._update_job(job_id, status="failed", progress_note=str(exc)[:300])
        finally:
            self._tasks.pop(job_id, None)

    def _bump_step(self, job_id: str) -> int:
        job = self.get_job(job_id)
        current = int(job["steps_used"]) if job else 0
        nxt = current + 1
        if nxt > self.max_steps:
            raise RuntimeError(f"Worker exceeded hard step limit ({self.max_steps} steps).")
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE background_jobs SET steps_used = ?, updated_at = ? WHERE job_id = ?",
                (nxt, utc_now_iso(), job_id),
            )
        return nxt

    def _run_researcher(self, job_id: str, goal: str, *, bump_step: Callable[[], int]) -> str:
        bump_step()
        sections = [f"# Research Brief: {goal}", ""]
        if self.kb is not None:
            kb_res = self.kb.search_project_knowledge(goal, scope="team", top_k=5)
            sections.append("## Project Library Findings")
            if kb_res.get("found"):
                for r in kb_res["results"]:
                    sections.append(f"- **{r['filename']} (L{r['line_start']}-{r['line_end']})**: {r['text'][:240]}")
            else:
                sections.append("- No matching chunks found in Project Library.")
            sections.append("")

        if self._web_search_fn is not None:
            bump_step()
            web_res = self._web_search_fn(goal)
            sections.append("## Web Summary")
            sections.append(f"- {web_res.get('summary', 'No summary available.')}")
            sections.append("")

        return _write_report(self.shared_dir, job_id, "researcher", "\n".join(sections))

    def _run_code_reviewer(self, job_id: str, goal: str, *, bump_step: Callable[[], int]) -> str:
        """Read-only scan of code files inside JARVIS_SHARED_DIR (NEVER edits source files)."""
        self.shared_dir.mkdir(parents=True, exist_ok=True)
        findings: list[str] = []
        scanned = 0
        for ext in ("*.py", "*.cpp", "*.ino"):
            for path in sorted(self.shared_dir.rglob(ext)):
                if not path.resolve().is_relative_to(self.shared_dir):
                    continue
                if "reports" in path.parts:
                    continue
                if scanned >= self.max_steps:
                    break
                bump_step()
                rel = path.resolve().relative_to(self.shared_dir).as_posix()
                text = path.read_text(encoding="utf-8", errors="replace")
                findings.extend(_review_code_text(rel, text))
                scanned += 1

        lines = [
            f"# Code Review Report: {goal}",
            "",
            f"_Read-only review scanned {scanned} file(s) inside `JARVIS_SHARED_DIR`. No source files were modified._",
            "",
        ]
        if findings:
            lines.append("## Findings")
            lines.extend(findings)
        else:
            lines.append("## Findings\n- No obvious heuristic issues found.")
        return _write_report(self.shared_dir, job_id, "code_reviewer", "\n".join(lines))

    def _run_project_planner(self, job_id: str, goal: str, *, bump_step: Callable[[], int]) -> str:
        bump_step()
        team_facts = self.memory.list_facts(limit=15, scope="team") if self.memory else []
        lines = [f"# Project Plan Checklist: {goal}", ""]
        if team_facts:
            lines.append("## Action Items (from Team Memory)")
            for fact in team_facts:
                lines.append(f"- [ ] **{fact['key']}** ({fact['owner_name']}): {fact['value']}")
        else:
            lines.append(f"- [ ] Break down goal: {goal}")
        return _write_report(self.shared_dir, job_id, "project_planner", "\n".join(lines))
