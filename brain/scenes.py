"""Milestone 12: Multi-step named Scene macros loaded from scenes.json (never bypasses CONFIRM_REQUIRED)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Awaitable, Callable

from shared.safety import SafetyGate


def load_scenes(path: str | Path = "scenes.json") -> dict[str, dict[str, Any]]:
    file_path = Path(path)
    if not file_path.is_file():
        return {}
    raw = json.loads(file_path.read_text(encoding="utf-8"))
    scenes = raw.get("scenes", {})
    return scenes if isinstance(scenes, dict) else {}


class SceneRunner:
    """Runs named multi-step Scene macros strictly honoring SafetyGate rules."""

    def __init__(
        self,
        scenes: dict[str, dict[str, Any]] | None = None,
        *,
        scenes_path: str | Path = "scenes.json",
    ) -> None:
        self.scenes = scenes if scenes is not None else load_scenes(scenes_path)

    def list_scenes(self) -> list[str]:
        return sorted(self.scenes.keys())

    async def run_scene(
        self,
        scene_name: str,
        *,
        safety_gate: SafetyGate,
        execute_step: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        """Run all steps in a named Scene in order.

        If ANY step evaluates as CONFIRM_REQUIRED through SafetyGate, execution
        pauses immediately and returns confirmation_required=True without running it.
        Offline/failed steps are reported as skipped/failed cleanly.
        """
        key = (scene_name or "").strip().lower().replace(" ", "_")
        scene = self.scenes.get(key)
        if scene is None:
            return {
                "scene": key,
                "ok": False,
                "confirmation_required": False,
                "pending_step": None,
                "steps": [],
                "error": f"Unknown scene '{scene_name}'. Available: {', '.join(self.list_scenes())}.",
            }

        results: list[dict[str, Any]] = []
        for step in scene.get("steps", []):
            tool_name = str(step.get("tool", "")).strip()
            args = dict(step.get("arguments") or {})

            # Mandatory safety check: scenes can NEVER bypass CONFIRM_REQUIRED!
            decision = safety_gate.evaluate(tool_name, args)
            if decision.requires_confirmation:
                return {
                    "scene": key,
                    "ok": False,
                    "confirmation_required": True,
                    "pending_step": {
                        "tool": tool_name,
                        "arguments": args,
                        "reason": decision.reason,
                    },
                    "steps": results,
                    "error": f"Scene '{key}' paused: '{tool_name}' requires explicit confirmation.",
                }

            res = await execute_step(tool_name, args)
            if res.get("ok"):
                results.append({"tool": tool_name, "status": "succeeded", "output": res.get("output")})
            else:
                err_msg = str(res.get("error") or "unavailable")
                step_status = "skipped" if ("offline" in err_msg.lower() or "connected" in err_msg.lower()) else "failed"
                results.append({"tool": tool_name, "status": step_status, "error": err_msg})

        succeeded = sum(1 for r in results if r["status"] == "succeeded")
        skipped = sum(1 for r in results if r["status"] == "skipped")
        failed = sum(1 for r in results if r["status"] == "failed")
        return {
            "scene": key,
            "ok": failed == 0,
            "confirmation_required": False,
            "pending_step": None,
            "steps": results,
            "summary": f"{key}: {succeeded} succeeded, {skipped} skipped, {failed} failed.",
        }
