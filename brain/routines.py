"""Teachable Routines: create, edit, list, delete, and safely run multi-step macros stored in scenes.json.

Every step executes through ``SafetyGate``. If any step evaluates as
``CONFIRM_REQUIRED``, execution pauses immediately and records a pending pause
so the user can explicitly approve or cancel before continuing.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import uuid4

from shared.safety import SafetyGate


def normalize_routine_key(name: str) -> str:
    """Convert a human-readable routine name into a stable scenes.json key."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "").strip().lower()).strip("_")
    return cleaned


def _display_name_from_key(key: str) -> str:
    return key.replace("_", " ").strip().title() or "Routine"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_step(step: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(step, dict):
        raise ValueError("Each routine step must be an object with a 'tool' name.")
    tool_name = str(step.get("tool") or "").strip()
    if not tool_name:
        raise ValueError("Each routine step must include a non-empty 'tool' name.")
    raw_args = step.get("arguments")
    if raw_args is None:
        args: dict[str, Any] = {}
    elif isinstance(raw_args, dict):
        args = dict(raw_args)
    else:
        raise ValueError(f"Step '{tool_name}' arguments must be a JSON object.")
    target = str(step.get("target") or "brain").strip().lower() or "brain"
    return {"tool": tool_name, "arguments": args, "target": target}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(rendered)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _parse_kv_args(raw: str) -> dict[str, Any]:
    args: dict[str, Any] = {}
    for part in raw.split(","):
        item = part.strip()
        if not item or "=" not in item:
            continue
        k, v = item.split("=", 1)
        key = k.strip()
        val_s = v.strip().strip('"').strip("'")
        if val_s.lower() == "true":
            val: Any = True
        elif val_s.lower() == "false":
            val = False
        else:
            try:
                val = int(val_s)
            except ValueError:
                try:
                    val = float(val_s)
                except ValueError:
                    val = val_s
        args[key] = val
    return args


def parse_step_phrase(phrase: str) -> dict[str, Any] | None:
    """Parse a natural-language step phrase or ``tool(k=v)`` syntax into a routine step dict."""
    text = (phrase or "").strip().strip(".;")
    if not text:
        return None

    # Explicit tool syntax: open_application(app_name=vscode) or pc_delete_file(path=temp.txt)
    fn_match = re.match(r"^([a-zA-Z_][a-zA-Z0-9_]*)\((.*)\)$", text)
    if fn_match:
        tool_name = fn_match.group(1).strip()
        args = _parse_kv_args(fn_match.group(2).strip())
        target = "pc" if tool_name.startswith("pc_") else ("android" if tool_name.startswith("android_") else "brain")
        return {"tool": tool_name, "arguments": args, "target": target}

    low = text.lower()
    if m := re.match(r"^(?:open|launch|start)\s+(.+)$", low):
        app = m.group(1).strip()
        if app in {"vs code", "visual studio code"}:
            app = "vscode"
        return {"tool": "open_application", "arguments": {"app_name": app}, "target": "pc"}

    if "focus" in low and any(w in low for w in ("enable", "start", "turn on", "activate", "mode", "rules")):
        return {"tool": "focus_set_mode", "arguments": {"mode": "deep_focus", "enabled": True}, "target": "brain"}

    if "chime" in low or "ready sound" in low or "play sound" in low:
        return {"tool": "play_chime", "arguments": {"sound": "ready"}, "target": "pc"}

    if m := re.match(r"^(?:search|find|recall|check)\s+(.+)$", low):
        query = m.group(1).strip()
        return {"tool": "memory_recall_facts", "arguments": {"query": query}, "target": "brain"}

    if m := re.match(r"^set\s+volume\s+(?:to\s+)?(\d{1,3})%?$", low):
        return {"tool": "set_volume", "arguments": {"level": max(0, min(100, int(m.group(1))))}, "target": "pc"}

    if m := re.match(r"^set\s+brightness\s+(?:to\s+)?(\d{1,3})%?$", low):
        return {"tool": "set_brightness", "arguments": {"level": max(0, min(100, int(m.group(1))))}, "target": "pc"}

    if m := re.match(r"^delete\s+(?:file\s+)?(.+)$", low):
        return {"tool": "pc_delete_file", "arguments": {"path": m.group(1).strip()}, "target": "pc"}

    return None


def try_parse_routine_command(text: str) -> dict[str, Any] | None:
    """Detect simple voice/chat routine management commands without an LLM call."""
    raw = (text or "").strip()
    if not raw:
        return None
    low = raw.lower().rstrip(".!?")

    if low in {"list routines", "show routines", "my routines", "what routines do i have"}:
        return {"action": "list"}

    if m := re.match(r"^(?:delete|remove)\s+routine\s+['\"]?([^'\"]+?)['\"]?$", raw, re.IGNORECASE):
        return {"action": "delete", "name": m.group(1).strip()}

    if m := re.match(r"^(?:run|start|execute|trigger)\s+routine\s+['\"]?([^'\"]+?)['\"]?$", raw, re.IGNORECASE):
        return {"action": "run", "name": m.group(1).strip()}

    if m := re.match(r"^(?:create|add|teach|save)\s+routine\s+['\"]?([^:'\"]+?)['\"]?\s*:\s*(.+)$", raw, re.IGNORECASE):
        name = m.group(1).strip()
        steps_raw = [s.strip() for s in re.split(r"\s*(?:,|;|->|then)\s*", m.group(2)) if s.strip()]
        steps: list[dict[str, Any]] = []
        unparsed: list[str] = []
        for phrase in steps_raw:
            parsed = parse_step_phrase(phrase)
            if parsed is not None:
                steps.append(parsed)
            else:
                unparsed.append(phrase)
        return {"action": "create", "name": name, "steps": steps, "unparsed": unparsed}

    return None


@dataclass
class PausedRoutine:
    pause_id: str
    routine_key: str
    display_name: str
    step_index: int
    pending_step: dict[str, Any]
    completed_steps: list[dict[str, Any]]
    total_steps: int
    session_id: str = "default"
    created_at_epoch: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pause_id": self.pause_id,
            "routine": self.routine_key,
            "display_name": self.display_name,
            "step_index": self.step_index,
            "pending_step": dict(self.pending_step),
            "completed_steps": list(self.completed_steps),
            "total_steps": self.total_steps,
            "session_id": self.session_id,
            "created_at_epoch": self.created_at_epoch,
        }


class RoutineManager:
    """Thread-safe CRUD and SafetyGate-enforced execution for routines in ``scenes.json``."""

    def __init__(self, scenes_path: str | Path = "scenes.json") -> None:
        self.scenes_path = Path(scenes_path)
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {"scenes": {}}
        self._pending: dict[str, PausedRoutine] = {}
        self.reload()

    def reload(self) -> None:
        with self._lock:
            if not self.scenes_path.is_file():
                self._data = {"scenes": {}}
                return
            try:
                raw = json.loads(self.scenes_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raw = {}
            except (OSError, ValueError):
                raw = {}
            scenes = raw.get("scenes")
            if not isinstance(scenes, dict):
                raw["scenes"] = {}
            self._data = raw

    def _save_locked(self) -> None:
        _atomic_write_json(self.scenes_path, self._data)

    def _serialize_entry(self, key: str, entry: dict[str, Any]) -> dict[str, Any]:
        steps = list(entry.get("steps") or [])
        return {
            "key": key,
            "name": str(entry.get("name") or entry.get("display_name") or _display_name_from_key(key)),
            "description": str(entry.get("description") or ""),
            "kind": str(entry.get("kind") or "scene"),
            "steps": steps,
            "step_count": len(steps),
            "created_at": entry.get("created_at"),
            "updated_at": entry.get("updated_at"),
        }

    def list_routines(self) -> list[dict[str, Any]]:
        with self._lock:
            scenes = self._data.get("scenes", {})
            return [
                self._serialize_entry(key, val)
                for key, val in sorted(scenes.items())
                if isinstance(val, dict)
            ]

    def get_routine(self, name: str) -> dict[str, Any] | None:
        key = normalize_routine_key(name)
        with self._lock:
            entry = self._data.get("scenes", {}).get(key)
            if not isinstance(entry, dict):
                return None
            return self._serialize_entry(key, entry)

    def create_routine(
        self,
        name: str,
        steps: list[dict[str, Any]],
        *,
        description: str = "",
        overwrite: bool = False,
    ) -> dict[str, Any]:
        display_name = (name or "").strip()
        key = normalize_routine_key(display_name)
        if not key:
            raise ValueError("Routine name cannot be empty.")
        normalized_steps = [_normalize_step(s) for s in steps]
        if not normalized_steps:
            raise ValueError("Routine must include at least one step.")

        now_iso = _utc_now_iso()
        with self._lock:
            scenes = self._data.setdefault("scenes", {})
            if key in scenes and not overwrite:
                raise ValueError(f"Routine '{key}' already exists.")
            existing = scenes.get(key) if isinstance(scenes.get(key), dict) else {}
            scenes[key] = {
                "name": display_name or _display_name_from_key(key),
                "description": (description or "").strip(),
                "kind": "routine",
                "steps": normalized_steps,
                "created_at": existing.get("created_at") or now_iso,
                "updated_at": now_iso,
            }
            self._save_locked()
            return self._serialize_entry(key, scenes[key])

    def update_routine(
        self,
        name: str,
        *,
        display_name: str | None = None,
        description: str | None = None,
        steps: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        key = normalize_routine_key(name)
        with self._lock:
            scenes = self._data.setdefault("scenes", {})
            entry = scenes.get(key)
            if not isinstance(entry, dict):
                raise KeyError(f"Routine '{name}' not found.")
            if display_name is not None and display_name.strip():
                entry["name"] = display_name.strip()
            if description is not None:
                entry["description"] = description.strip()
            if steps is not None:
                normalized_steps = [_normalize_step(s) for s in steps]
                if not normalized_steps:
                    raise ValueError("Routine must include at least one step.")
                entry["steps"] = normalized_steps
            entry["kind"] = entry.get("kind") or "routine"
            entry["updated_at"] = _utc_now_iso()
            self._save_locked()
            return self._serialize_entry(key, entry)

    def delete_routine(self, name: str) -> bool:
        key = normalize_routine_key(name)
        with self._lock:
            scenes = self._data.get("scenes", {})
            if key not in scenes:
                return False
            del scenes[key]
            self._save_locked()
            # Also drop any stale pending pauses for this deleted routine
            for pid, paused in list(self._pending.items()):
                if paused.routine_key == key:
                    del self._pending[pid]
            return True

    def list_pending_pauses(self, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._pending.values())
            if session_id is not None:
                items = [p for p in items if p.session_id == session_id]
            return [p.to_dict() for p in items]

    def get_pending_pause(self, pause_id: str) -> dict[str, Any] | None:
        with self._lock:
            paused = self._pending.get(pause_id)
            return paused.to_dict() if paused else None

    async def run_routine(
        self,
        name: str,
        *,
        safety_gate: SafetyGate,
        execute_step: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
        session_id: str = "default",
        start_index: int = 0,
        approved_step_index: int | None = None,
        prior_results: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Run a routine step-by-step, pausing immediately on any ``CONFIRM_REQUIRED`` step."""
        key = normalize_routine_key(name)
        with self._lock:
            entry = self._data.get("scenes", {}).get(key)
            if not isinstance(entry, dict):
                available = ", ".join(sorted(self._data.get("scenes", {}).keys()))
                return {
                    "routine": key,
                    "ok": False,
                    "paused": False,
                    "confirmation_required": False,
                    "pause_id": None,
                    "pending_step": None,
                    "steps": [],
                    "error": f"Unknown routine '{name}'. Available: {available}.",
                }
            display_name = str(entry.get("name") or _display_name_from_key(key))
            steps = [dict(s) for s in (entry.get("steps") or [])]

        results: list[dict[str, Any]] = list(prior_results or [])
        total = len(steps)

        for idx in range(start_index, total):
            step = steps[idx]
            tool_name = str(step.get("tool") or "").strip()
            args = dict(step.get("arguments") or {})
            target = str(step.get("target") or "brain").strip()

            # Mandatory SafetyGate check: routines can NEVER bypass CONFIRM_REQUIRED!
            decision = safety_gate.evaluate(tool_name, args)
            if decision.requires_confirmation and approved_step_index != idx:
                pause_id = f"rp_{uuid4().hex[:10]}"
                pending_step = {
                    "index": idx,
                    "tool": tool_name,
                    "arguments": args,
                    "target": target,
                    "reason": decision.reason,
                    "risk_tags": list(decision.risk_tags),
                }
                with self._lock:
                    self._pending[pause_id] = PausedRoutine(
                        pause_id=pause_id,
                        routine_key=key,
                        display_name=display_name,
                        step_index=idx,
                        pending_step=pending_step,
                        completed_steps=list(results),
                        total_steps=total,
                        session_id=session_id,
                    )
                return {
                    "routine": key,
                    "display_name": display_name,
                    "ok": False,
                    "paused": True,
                    "confirmation_required": True,
                    "pause_id": pause_id,
                    "step_index": idx,
                    "total_steps": total,
                    "pending_step": pending_step,
                    "steps": results,
                    "summary": (
                        f"Routine '{display_name}' paused at step {idx + 1}/{total}: "
                        f"'{tool_name}' requires your approval before continuing."
                    ),
                }

            res = await execute_step(tool_name, args)
            if res.get("ok"):
                results.append(
                    {
                        "index": idx,
                        "tool": tool_name,
                        "arguments": args,
                        "status": "succeeded",
                        "output": res.get("output"),
                    }
                )
            else:
                err_msg = str(res.get("error") or "unavailable")
                step_status = "skipped" if ("offline" in err_msg.lower() or "connected" in err_msg.lower()) else "failed"
                results.append(
                    {
                        "index": idx,
                        "tool": tool_name,
                        "arguments": args,
                        "status": step_status,
                        "error": err_msg,
                    }
                )

        succeeded = sum(1 for r in results if r["status"] == "succeeded")
        skipped = sum(1 for r in results if r["status"] == "skipped")
        failed = sum(1 for r in results if r["status"] == "failed")
        return {
            "routine": key,
            "display_name": display_name,
            "ok": failed == 0,
            "paused": False,
            "confirmation_required": False,
            "pause_id": None,
            "pending_step": None,
            "steps": results,
            "summary": f"{display_name}: {succeeded} succeeded, {skipped} skipped, {failed} failed.",
        }

    async def resume_routine(
        self,
        pause_id: str,
        *,
        approved: bool,
        safety_gate: SafetyGate,
        execute_step: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        """Approve or cancel a paused routine step."""
        with self._lock:
            paused = self._pending.pop(pause_id, None)
        if paused is None:
            return {
                "ok": False,
                "paused": False,
                "confirmation_required": False,
                "error": f"Paused routine '{pause_id}' not found or already resolved.",
            }
        if not approved:
            return {
                "routine": paused.routine_key,
                "display_name": paused.display_name,
                "ok": False,
                "paused": False,
                "cancelled": True,
                "confirmation_required": False,
                "pause_id": None,
                "pending_step": None,
                "steps": list(paused.completed_steps),
                "summary": (
                    f"Routine '{paused.display_name}' cancelled at step "
                    f"{paused.step_index + 1}/{paused.total_steps} "
                    f"('{paused.pending_step['tool']}' was not run)."
                ),
            }
        return await self.run_routine(
            paused.routine_key,
            safety_gate=safety_gate,
            execute_step=execute_step,
            session_id=paused.session_id,
            start_index=paused.step_index,
            approved_step_index=paused.step_index,
            prior_results=list(paused.completed_steps),
        )
