"""Secondary local safety enforcement inside the Windows PC agent."""

from __future__ import annotations

import logging
from typing import Any

from shared.safety import SafetyLevel, check_permanent_denylist, classify_command_risk

logger = logging.getLogger("jarvis.pc_safety")

# Everyday safe power actions run immediately without confirmation.
_SAFE_POWER_ACTIONS = {"lock", "sleep"}

ALWAYS_CONFIRM_PC_TOOLS = {
    "pc_delete_file",
    "pc_send_email",
    "pc_shutdown_or_restart",
    "pc_type_text",
    "run_powershell",
    "delete_file",
    "gui_type_text",
    "gui_click",
    "write_shared_file",
    "transfer_shared_file",
    "send_serial_command",
}


def verify_local_execution_allowed(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    safety_level: SafetyLevel,
    confirmed: bool,
) -> tuple[bool, str | None]:
    """Defense-in-depth check on the PC agent before executing any tool.

    Permanent deny-list commands are rejected even if confirmed=True.
    CONFIRM_REQUIRED tools are blocked unless confirmed=True.
    """
    if tool_name in {"pc_run_powershell", "run_powershell"}:
        command = str(arguments.get("command", ""))
        denied = check_permanent_denylist(command)
        if denied:
            return False, denied
        risks = classify_command_risk(command)
        if risks and not confirmed:
            return (
                False,
                f"Blocked PowerShell command locally (risk tags: {', '.join(risks)}). Confirmation required.",
            )

    if tool_name in {"lock_or_shutdown", "pc_lock_or_shutdown"}:
        act = str(arguments.get("action") or arguments.get("mode") or "").strip().lower()
        if act in _SAFE_POWER_ACTIONS:
            logger.info("[RISK][PC] tool=%s action=%s tier=SAFE confirm=False (everyday power action)", tool_name, act)
            return True, None
        if not confirmed:
            reason = f"Blocked '{tool_name}' action '{act or 'unknown'}': requires explicit user confirmation."
            logger.info("[RISK][PC] tool=%s action=%s tier=CONFIRM_REQUIRED confirm=True", tool_name, act)
            return False, reason

    if tool_name in ALWAYS_CONFIRM_PC_TOOLS and not confirmed:
        logger.info("[RISK][PC] tool=%s tier=CONFIRM_REQUIRED confirm=True (always-confirm PC tool)", tool_name)
        return False, f"Blocked '{tool_name}': requires explicit user confirmation."

    if safety_level == SafetyLevel.CONFIRM_REQUIRED and not confirmed:
        logger.info("[RISK][PC] tool=%s tier=CONFIRM_REQUIRED confirm=True (safety_level)", tool_name)
        return False, f"Blocked '{tool_name}': safety_level is CONFIRM_REQUIRED without confirmed=True."

    logger.info("[RISK][PC] tool=%s tier=%s confirm=False (allowed)", tool_name, safety_level.value)
    return True, None
