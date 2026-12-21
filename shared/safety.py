"""Safety gate enforcing SAFE vs CONFIRM_REQUIRED tool execution rules."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

logger = logging.getLogger("jarvis.safety")

# Everyday safe power actions that run immediately without approval.
_SAFE_POWER_ACTIONS: frozenset[str] = frozenset({"lock", "sleep"})


class SafetyLevel(str, Enum):
    """Execution risk classification required on every JARVIS tool."""

    SAFE = "SAFE"
    CONFIRM_REQUIRED = "CONFIRM_REQUIRED"


# Canonical Milestone 2 alias requested by specification
ToolTier = SafetyLevel

# Permanent hard-deny patterns that must NEVER execute via run_powershell even if confirmed.
_PERMANENT_DENY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("disk_format", re.compile(r"\b(format-volume|clear-disk|initialize-disk|diskpart|format\s+[a-z]:)\b", re.IGNORECASE)),
    ("registry_wipe", re.compile(r"\b(reg\s+delete\s+hklm|remove-item\s+hklm:|remove-itemproperty\s+hklm:)\b", re.IGNORECASE)),
    ("shutdown_force", re.compile(r"\b(stop-computer\s+-force|restart-computer\s+-force|shutdown(?:\.exe)?\s+/s\s+/f|shutdown(?:\.exe)?\s+/r\s+/f|shutdown\s+/f)\b", re.IGNORECASE)),
    ("system_drive_wipe", re.compile(r"\b(remove-item|rm|del|rd|rmdir)\b.*\b(c:\\windows|c:\\system32|c:\\\s*-recurse)\b", re.IGNORECASE)),
]

# Exact explicit confirmation words (case-insensitive) across EN/HI/MR/Hinglish/Minglish.
_EXPLICIT_CONFIRM_TOKENS: set[str] = {
    "yes", "confirm", "confirmed", "haan", "han", "ho", "hoy", "kar", "kara",
    "हाँ", "हां", "हो", "होय", "कर", "करा",
}


def check_permanent_denylist(command: str) -> str | None:
    """Return denial reason if command matches permanently forbidden patterns, else None."""
    if not command:
        return None
    for tag, pattern in _PERMANENT_DENY_PATTERNS:
        if pattern.search(command):
            return f"Command permanently blocked by safety deny-list ({tag})."
    return None


def is_explicit_confirmation(text: str) -> bool:
    """Return True ONLY when the user gives an explicit confirmation phrase.

    Strictly matches yes/confirm/haan/ho/kar (and Devanagari equivalents).
    Anything ambiguous or different cancels the pending action.
    """
    cleaned = re.sub(r"[^\w\u0900-\u097F\s]", "", (text or "").strip().lower())
    if not cleaned:
        return False
    tokens = cleaned.split()
    return tokens[0] in _EXPLICIT_CONFIRM_TOKENS and len(tokens) <= 3


# Patterns that ALWAYS force CONFIRM_REQUIRED inside shell/PowerShell commands.
_DESTRUCTIVE_SHELL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("file_deletion", re.compile(r"\b(remove-item|rm|del|erase|rmdir|rd|ri)\b", re.IGNORECASE)),
    ("recursive_force_flag", re.compile(r"(-recurse|-force|/s\s|/q\s|-rf\b|-fr\b)", re.IGNORECASE)),
    ("disk_or_format", re.compile(r"\b(format-volume|format|diskpart|clear-disk|initialize-disk)\b", re.IGNORECASE)),
    ("process_kill", re.compile(r"\b(stop-process|taskkill|kill|tskill)\b", re.IGNORECASE)),
    ("system_power", re.compile(r"\b(restart-computer|stop-computer|shutdown|logoff|reboot)\b", re.IGNORECASE)),
    ("registry_write", re.compile(r"\b(set-itemproperty|new-itemproperty|remove-itemproperty|reg\s+(add|delete|import))\b", re.IGNORECASE)),
    ("service_modify", re.compile(r"\b(stop-service|remove-service|sc\s+(stop|delete|config)|net\s+stop)\b", re.IGNORECASE)),
    ("permission_change", re.compile(r"\b(icacls|takeown|set-acl|chmod|chown)\b", re.IGNORECASE)),
    ("network_download_exec", re.compile(r"\b(invoke-expression|iex|downloadstring|curl.*\|.*sh|wget.*\|)\b", re.IGNORECASE)),
    ("package_uninstall", re.compile(r"\b(winget\s+uninstall|pip\s+uninstall|choco\s+uninstall|uninstall-package)\b", re.IGNORECASE)),
    ("scheduled_task_modify", re.compile(r"\b(register-scheduledtask|unregister-scheduledtask|schtasks\s+/(create|delete))\b", re.IGNORECASE)),
    ("firewall_modify", re.compile(r"\b(netsh\s+advfirewall|new-netfirewallrule|remove-netfirewallrule|set-netfirewallprofile)\b", re.IGNORECASE)),
    ("credential_access", re.compile(r"\b(cmdkey|get-credential|mimikatz|export-pfx)\b", re.IGNORECASE)),
    ("send_message_or_mail", re.compile(r"\b(send-mailmessage|smtp|mailto:)\b", re.IGNORECASE)),
    ("payment_keyword", re.compile(r"\b(upi|paytm|gpay|phonepe|razorpay|stripe|checkout|transfer\s+money|send\s+money)\b", re.IGNORECASE)),
    ("env_or_file_overwrite", re.compile(r"\b(clear-content|out-file|set-content|move-item|rename-item)\b", re.IGNORECASE)),
]

# Keywords in tool names that are NEVER allowed to be tagged SAFE.
_ALWAYS_CONFIRM_TOOL_KEYWORDS: tuple[str, ...] = (
    "delete",
    "remove",
    "erase",
    "format",
    "wipe",
    "payment",
    "pay_",
    "transfer",
    "purchase",
    "checkout",
    "send_email",
    "send_mail",
    "send_message",
    "send_sms",
    "send_whatsapp",
    "place_call",
    "shutdown",
    "restart",
    "kill",
)


def classify_command_risk(command: str) -> list[str]:
    """Return matching risk tags for a shell/PowerShell command string."""
    if not command:
        return []
    matched: list[str] = []
    for tag, pattern in _DESTRUCTIVE_SHELL_PATTERNS:
        if pattern.search(command):
            matched.append(tag)
    return matched


def is_destructive_shell_command(command: str) -> bool:
    """Return True if a shell command matches any destructive/sensitive pattern."""
    return bool(classify_command_risk(command))


def revalidate_tool_arguments(tool_name: str, arguments: dict[str, Any] | None = None) -> tuple[bool, str | None]:
    """Re-validate exact file paths and commands right at execution time.

    Blocks empty paths, null bytes, permanent-denylist shell commands, and
    suspicious injection artifacts originating from untrusted external text.
    """
    args = arguments or {}
    tname = (tool_name or "").strip().lower()

    if tname in {"run_powershell", "pc_run_powershell"}:
        cmd = str(args.get("command") or "").strip()
        if not cmd or "\x00" in cmd:
            return False, "Invalid or empty PowerShell command."
        denied = check_permanent_denylist(cmd)
        if denied:
            return False, denied

    if tname in {"delete_file", "pc_delete_file"}:
        raw_path = str(args.get("path") or "").strip()
        if not raw_path or "\x00" in raw_path:
            return False, "Invalid or empty file path."
        if "<untrusted_external_data" in raw_path.lower():
            return False, "Refusing to execute path containing untrusted wrapper markup."
        from pathlib import Path

        target = Path(raw_path).expanduser()
        if target.exists() and target.is_dir():
            return False, "Refusing to recursively delete a directory via delete_file."

    return True, None


def build_approval_preview(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    target: str = "pc",
    reason: str = "",
) -> dict[str, Any]:
    """Build an exact human-readable preview for CONFIRM_REQUIRED approval cards."""
    args = arguments or {}
    tname = (tool_name or "unknown_tool").strip()
    low = tname.lower()

    exact_target = ""
    change_summary = reason.strip() or f"Execute {tname} on {target}."
    reversible = False

    if low in {"delete_file", "pc_delete_file"}:
        raw_path = str(args.get("path") or "").strip()
        from pathlib import Path

        exact_target = str(Path(raw_path).expanduser().resolve()) if raw_path else "(unspecified path)"
        change_summary = f"Move file to Windows Recycle Bin: {exact_target}"
        reversible = True
    elif low in {"run_powershell", "pc_run_powershell"}:
        exact_target = str(args.get("command") or "").strip()
        change_summary = f"Run PowerShell command on {target}: {exact_target}"
        reversible = False
    elif low in {"lock_or_shutdown", "pc_lock_or_shutdown"}:
        act = str(args.get("action") or "").strip().lower()
        exact_target = f"{target}:{act or 'power_action'}"
        change_summary = f"Perform PC power action '{act}' on {target}."
        reversible = act == "lock"
    elif low in {"forget_fact", "delete_skill"}:
        exact_target = str(args.get("key") or args.get("name") or "").strip()
        change_summary = f"Remove saved item '{exact_target}'."
        reversible = False
    elif low.startswith("mcp_"):
        if args:
            rendered_args = []
            for k, v in args.items():
                key_str = str(k)
                if re.search(r"(token|secret|password|passwd|api_?key|authorization|bearer|cookie|credential)", key_str, re.I):
                    rendered_args.append(f"{key_str}=[REDACTED]")
                else:
                    val_str = str(v).replace("\n", " ").strip()
                    if len(val_str) > 200:
                        val_str = val_str[:197] + "..."
                    rendered_args.append(f"{key_str}={val_str}")
            exact_target = ", ".join(rendered_args)
            change_summary = reason.strip() or f"Run {tname} with {exact_target}"
        else:
            exact_target = tname
            change_summary = reason.strip() or f"Run {tname} with no arguments."
        reversible = False
    elif args:
        first_val = next((str(v) for v in args.values() if str(v).strip()), "")
        exact_target = first_val[:300]
        change_summary = reason.strip() or f"Run {tname} with {args}"

    preview_lines = [
        f"Tool: {tname} (target: {target})",
    ]
    if exact_target:
        preview_lines.append(f"Target: {exact_target}")
    preview_lines.append(f"Action: {change_summary}")
    preview_lines.append(f"Reversible: {'Yes (Recycle Bin / undoable)' if reversible else 'No — review carefully'}")

    return {
        "tool_name": tname,
        "target": target,
        "exact_target": exact_target,
        "change_summary": change_summary,
        "reversible": reversible,
        "preview_text": "\n".join(preview_lines),
    }


class ToolSpec(BaseModel):
    """Canonical definition of a JARVIS tool with mandatory safety tag."""

    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field(..., min_length=1)
    target: Literal["pc", "android", "brain"]
    safety_level: SafetyLevel
    parameters_schema: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}, "required": []}
    )
    confirmation_template: str | None = None

    def model_post_init(self, __context: Any) -> None:
        lowered = self.name.lower()
        for keyword in _ALWAYS_CONFIRM_TOOL_KEYWORDS:
            if keyword == "kill":
                matched = bool(re.search(r"(?:^|_)(?:task|t)?kill(?:_|$)", lowered))
            else:
                matched = keyword in lowered
            if matched and self.safety_level != SafetyLevel.CONFIRM_REQUIRED:
                raise ValueError(
                    f"Tool '{self.name}' matches mandatory confirmation rule ('{keyword}') "
                    "and MUST be tagged SafetyLevel.CONFIRM_REQUIRED."
                )


class SafetyDecision(BaseModel):
    """Outcome of evaluating a tool call through the SafetyGate."""

    tool_name: str
    safety_level: SafetyLevel
    requires_confirmation: bool
    reason: str
    risk_tags: list[str] = Field(default_factory=list)


class SafetyGate:
    """Central policy gate that evaluates every tool call before execution."""

    def __init__(self, tools: dict[str, ToolSpec] | None = None, *, ask_before_lock_sleep: bool = False) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self.ask_before_lock_sleep: bool = bool(ask_before_lock_sleep)
        if tools:
            for spec in tools.values():
                self.register(spec)

    def register(self, spec: ToolSpec) -> None:
        """Register a validated ToolSpec."""
        self._tools[spec.name] = spec

    def get(self, tool_name: str) -> ToolSpec | None:
        """Return registered ToolSpec if present."""
        return self._tools.get(tool_name)

    def list_tools(self) -> list[ToolSpec]:
        """Return all registered tool specifications."""
        return list(self._tools.values())

    def evaluate(self, tool_name: str, arguments: dict[str, Any] | None = None) -> SafetyDecision:
        """Evaluate whether a tool call may auto-run or requires confirmation.

        Unknown tools fail closed (CONFIRM_REQUIRED) rather than auto-running.
        """
        args = arguments or {}
        spec = self._tools.get(tool_name)
        if spec is None:
            decision = SafetyDecision(
                tool_name=tool_name,
                safety_level=SafetyLevel.CONFIRM_REQUIRED,
                requires_confirmation=True,
                reason=f"Unknown tool '{tool_name}' fails closed and requires confirmation.",
                risk_tags=["unknown_tool"],
            )
            logger.info(
                "[RISK] tool=%s tier=%s confirm=%s tags=%s reason=%s",
                decision.tool_name, decision.safety_level.value, decision.requires_confirmation, decision.risk_tags, decision.reason,
            )
            return decision

        risk_tags: list[str] = []
        if tool_name in {"pc_run_powershell", "run_powershell"}:
            cmd = str(args.get("command", ""))
            risk_tags = classify_command_risk(cmd)
            if risk_tags:
                decision = SafetyDecision(
                    tool_name=tool_name,
                    safety_level=SafetyLevel.CONFIRM_REQUIRED,
                    requires_confirmation=True,
                    reason=(
                        "PowerShell command matched sensitive/destructive rule(s): "
                        + ", ".join(risk_tags)
                    ),
                    risk_tags=risk_tags,
                )
                logger.info(
                    "[RISK] tool=%s tier=%s confirm=%s tags=%s reason=%s",
                    decision.tool_name, decision.safety_level.value, decision.requires_confirmation, decision.risk_tags, decision.reason,
                )
                return decision

        if tool_name in {"pc_open_url", "pc_browser_navigate"}:
            url = str(args.get("url", ""))
            if re.search(r"\b(upi://|mailto:|pay\.|checkout|razorpay|stripe|phonepe|gpay|paytm)\b", url, re.I):
                decision = SafetyDecision(
                    tool_name=tool_name,
                    safety_level=SafetyLevel.CONFIRM_REQUIRED,
                    requires_confirmation=True,
                    reason="Navigation target involves payments or messaging and requires confirmation.",
                    risk_tags=["payment_or_messaging_url"],
                )
                logger.info(
                    "[RISK] tool=%s tier=%s confirm=%s tags=%s reason=%s",
                    decision.tool_name, decision.safety_level.value, decision.requires_confirmation, decision.risk_tags, decision.reason,
                )
                return decision

        if tool_name in {"lock_or_shutdown", "pc_lock_or_shutdown"}:
            act = str(args.get("action") or args.get("mode") or "").strip().lower()
            if act in _SAFE_POWER_ACTIONS and not getattr(self, "ask_before_lock_sleep", False):
                decision = SafetyDecision(
                    tool_name=tool_name,
                    safety_level=SafetyLevel.SAFE,
                    requires_confirmation=False,
                    reason=f"Everyday safe power action '{act}' runs immediately without approval.",
                    risk_tags=[f"power:{act}"],
                )
                logger.info(
                    "[RISK] tool=%s tier=%s confirm=%s tags=%s reason=%s",
                    decision.tool_name, decision.safety_level.value, decision.requires_confirmation, decision.risk_tags, decision.reason,
                )
                return decision
            decision = SafetyDecision(
                tool_name=tool_name,
                safety_level=SafetyLevel.CONFIRM_REQUIRED,
                requires_confirmation=True,
                reason=f"Power action '{act or 'unknown'}' requires explicit confirmation.",
                risk_tags=[f"power:{act or 'unknown'}"],
            )
            logger.info(
                "[RISK] tool=%s tier=%s confirm=%s tags=%s reason=%s",
                decision.tool_name, decision.safety_level.value, decision.requires_confirmation, decision.risk_tags, decision.reason,
            )
            return decision

        if spec.safety_level == SafetyLevel.CONFIRM_REQUIRED:
            decision = SafetyDecision(
                tool_name=tool_name,
                safety_level=SafetyLevel.CONFIRM_REQUIRED,
                requires_confirmation=True,
                reason=f"Tool '{tool_name}' is statically tagged CONFIRM_REQUIRED.",
                risk_tags=[f"tool:{tool_name}"],
            )
            logger.info(
                "[RISK] tool=%s tier=%s confirm=%s tags=%s reason=%s",
                decision.tool_name, decision.safety_level.value, decision.requires_confirmation, decision.risk_tags, decision.reason,
            )
            return decision

        decision = SafetyDecision(
            tool_name=tool_name,
            safety_level=SafetyLevel.SAFE,
            requires_confirmation=False,
            reason=f"Tool '{tool_name}' is tagged SAFE and passed argument checks.",
            risk_tags=[],
        )
        logger.info(
            "[RISK] tool=%s tier=%s confirm=%s tags=%s reason=%s",
            decision.tool_name, decision.safety_level.value, decision.requires_confirmation, decision.risk_tags, decision.reason,
        )
        return decision


@dataclass
class PendingAction:
    """A CONFIRM_REQUIRED tool invocation waiting for explicit user approval."""

    confirmation_id: str
    session_id: str
    tool_name: str
    arguments: dict[str, Any]
    target: str
    reason: str
    risk_tags: list[str]
    spoken_prompt: str
    language: str
    created_monotonic: float
    expires_monotonic: float
    ttl_seconds: float
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "confirmation_id": self.confirmation_id,
            "session_id": self.session_id,
            "tool_name": self.tool_name,
            "arguments": self.arguments,
            "target": self.target,
            "reason": self.reason,
            "risk_tags": self.risk_tags,
            "spoken_prompt": self.spoken_prompt,
            "language": self.language,
            "ttl_seconds": self.ttl_seconds,
        }


class ConfirmationManager:
    """In-memory pending confirmation store with strict TTL (default 60 seconds).

    - Stores at most one active pending action per session (newest replaces prior).
    - Automatically discards expired actions.
    - Approves ONLY on explicit confirmation tokens ("yes", "confirm", "haan", "ho", "kar").
    - Cancels and discards on any other reply.
    """

    def __init__(
        self,
        ttl_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self._clock = clock or time.monotonic
        self._pending: dict[str, PendingAction] = {}

    def create_pending(
        self,
        *,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        target: str = "pc",
        reason: str = "",
        risk_tags: list[str] | None = None,
        spoken_prompt: str = "",
        language: str = "en",
        ttl_seconds: float | None = None,
    ) -> PendingAction:
        now = self._clock()
        ttl = self.ttl_seconds if ttl_seconds is None else ttl_seconds
        action = PendingAction(
            confirmation_id=uuid4().hex[:12],
            session_id=session_id,
            tool_name=tool_name,
            arguments=dict(arguments),
            target=target,
            reason=reason,
            risk_tags=list(risk_tags or []),
            spoken_prompt=spoken_prompt,
            language=language,
            created_monotonic=now,
            expires_monotonic=now + ttl,
            ttl_seconds=ttl,
        )
        self._pending[session_id] = action
        return action

    def get_pending(self, session_id: str) -> PendingAction | None:
        """Return active pending action for session, discarding it if expired."""
        action = self._pending.get(session_id)
        if action is None:
            return None
        if self._clock() >= action.expires_monotonic:
            self._pending.pop(session_id, None)
            return None
        return action

    def discard(self, session_id: str) -> PendingAction | None:
        """Remove and return any pending action for a session."""
        return self._pending.pop(session_id, None)

    def consume_decision(self, session_id: str, user_text: str) -> tuple[str, PendingAction | None]:
        """Resolve a pending action from the user's next turn.

        Returns one of:
        - ("none", None): no pending action existed
        - ("expired", action): pending action existed but exceeded TTL (discarded)
        - ("confirmed", action): user gave explicit confirmation (discarded & ready to run)
        - ("cancelled", action): user gave any other input (discarded without running)
        """
        action = self._pending.pop(session_id, None)
        if action is None:
            return "none", None
        if self._clock() >= action.expires_monotonic:
            return "expired", action
        if is_explicit_confirmation(user_text):
            return "confirmed", action
        return "cancelled", action
