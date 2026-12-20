"""Optional, strictly sandboxed Browser Computer Use powered by google-genai Interactions API.

Safety & privacy guarantees:
- OFF by default behind the Settings toggle ("Experimental Browser Control — Paid Gemini API Tier").
- Uses ``client.interactions.create`` with:
  ``tools=[{"type": "computer_use", "environment": "browser", "enable_prompt_injection_detection": True}]``
- Configurable model (default ``gemini-3.8-flash``).
- Dedicated isolated Playwright Chromium context with ``headless=False`` (user watches every action).
- Strict max step limit (default 10 actions).
- Emits the model's ``intent`` explanation before every click/type action.
- Requires explicit ``CONFIRM_REQUIRED`` approval before submitting forms, logging in,
  or visiting new domains.
- Honors ``store=False`` from Privacy settings so screenshots are not stored remotely.
- Respects the global ``EmergencyStopFlag`` ("Stop Browser Agent" button).
"""

from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Literal
from urllib.parse import urlparse

from pc_agent.computer_use import EmergencyStopFlag, is_password_or_sensitive_field, is_sensitive_url
from shared.safety import SafetyLevel

logger = logging.getLogger(__name__)

FEATURE_TOGGLE_LABEL = "Experimental Browser Control — Paid Gemini API Tier"
DEFAULT_COMPUTER_USE_MODEL = "gemini-3.8-flash"
DEFAULT_MAX_STEPS = 10
DEFAULT_VIEWPORT: tuple[int, int] = (1440, 900)
NORMALIZED_SCALE = 1000

_FORM_SUBMIT_RE = re.compile(
    r"\b(submit|send|sign\s*in|log\s*in|login|register|sign\s*up|checkout|pay\s*now|"
    r"place\s*order|confirm\s*purchase|complete\s*purchase|apply|post|publish|delete\s*account)\b",
    re.IGNORECASE,
)

BrowserActionStatus = Literal[
    "completed",
    "confirm_required",
    "disabled",
    "emergency_stopped",
    "step_limit_reached",
    "error",
]


class BrowserControlDisabledError(PermissionError):
    """Raised when Browser Computer Use is invoked while the Settings toggle is OFF."""


def build_interactions_computer_use_tools() -> list[dict[str, Any]]:
    """Build the Interactions API computer_use tool list with prompt injection detection enabled."""
    return [
        {
            "type": "computer_use",
            "environment": "browser",
            "enable_prompt_injection_detection": True,
        }
    ]


def denormalize_coord_1000(norm_value: float | int, max_pixels: int) -> int:
    """Convert normalized coordinate (0..1000) into clamped viewport pixel index (0..max_pixels-1)."""
    if max_pixels <= 0:
        raise ValueError("max_pixels must be positive.")
    clamped = max(0.0, min(float(norm_value), float(NORMALIZED_SCALE)))
    pixel = round((clamped / float(NORMALIZED_SCALE)) * float(max_pixels - 1))
    return max(0, min(int(pixel), max_pixels - 1))


def denormalize_point_1000(
    norm_x: float | int,
    norm_y: float | int,
    *,
    width: int = DEFAULT_VIEWPORT[0],
    height: int = DEFAULT_VIEWPORT[1],
) -> tuple[int, int]:
    """Convert normalized (x, y) in [0, 1000] to viewport pixel coordinates (px_x, px_y)."""
    return denormalize_coord_1000(norm_x, width), denormalize_coord_1000(norm_y, height)


def extract_domain(url: str) -> str:
    """Return lowercase hostname for a URL (empty string for invalid/relative URLs)."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def is_new_domain(target_url: str, allowed_domains: set[str]) -> bool:
    """Return True if target_url navigates to a domain not yet approved in this session."""
    target_host = extract_domain(target_url)
    if not target_host:
        return False
    normalized = {extract_domain(d) or d.lower().lstrip("www.") for d in allowed_domains if d}
    if not normalized:
        return True
    return target_host not in normalized


def is_form_submission_action(
    action_type: str,
    args: dict[str, Any] | None = None,
    element_info: dict[str, Any] | None = None,
) -> bool:
    """Return True if an action appears to submit a form, log in, or trigger a sensitive submit."""
    act = (action_type or "").strip().lower()
    a = args or {}
    el = element_info or {}

    if act in {"submit", "submit_form"}:
        return True
    if bool(a.get("press_enter")) or bool(a.get("submit")):
        return True
    if act == "click":
        input_type = str(el.get("type") or "").strip().lower()
        tag = str(el.get("tag") or "").strip().lower()
        if input_type == "submit":
            return True
        if tag == "button" and input_type not in {"button", "reset"}:
            # Default <button> inside a form submits unless explicitly type="button"/"reset"
            if bool(el.get("in_form")):
                return True
        haystack = " ".join(
            str(el.get(k) or "")
            for k in ("text", "aria_label", "name", "id", "value", "role")
        )
        if _FORM_SUBMIT_RE.search(haystack):
            return True
    return False


def requires_confirm_approval(
    *,
    action: BrowserActionProposal,
    current_url: str,
    allowed_domains: set[str],
    element_info: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Check all CONFIRM_REQUIRED safety gates before executing a browser action."""
    if action.safety_decision == "require_confirmation":
        return True, action.intent or "Model requested explicit user confirmation."

    act = (action.action or "").strip().lower()
    if act == "navigate":
        target_url = str(action.args.get("url") or "").strip()
        if is_sensitive_url(target_url):
            return True, f"CONFIRM_REQUIRED: Navigating to login/payment URL ({target_url})."
        if is_new_domain(target_url, allowed_domains):
            return True, f"CONFIRM_REQUIRED: Visiting new domain '{extract_domain(target_url)}'."

    if is_sensitive_url(current_url) and act in {"click", "type"}:
        return True, f"CONFIRM_REQUIRED: Interacting with login/payment page ({current_url})."

    if is_password_or_sensitive_field(element_info):
        return True, "CONFIRM_REQUIRED: Interacting with a password or sensitive credential field."

    if is_form_submission_action(act, action.args, element_info):
        return True, "CONFIRM_REQUIRED: Action would submit a form or trigger login/checkout."

    return False, ""


@dataclass
class BrowserActionProposal:
    """Single browser step returned by the Interactions API Computer Use model."""

    action: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    intent: str = ""
    safety_decision: str = "regular"
    done: bool = False
    summary: str = ""
    interaction_id: str | None = None


@dataclass
class BrowserRunResult:
    """Structured outcome from a SandboxedBrowserAgent run."""

    status: BrowserActionStatus
    steps_taken: int
    summary: str = ""
    message: str = ""
    safety_level: str | None = None
    pending_action: dict[str, Any] | None = None
    history: list[dict[str, Any]] = field(default_factory=list)
    intents: list[str] = field(default_factory=list)
    store_used: bool = False
    error: str | None = None


def _normalize_action_name(name: str) -> str:
    low = (name or "").strip().lower()
    return {
        "click_at": "click",
        "click": "click",
        "type_text_at": "type",
        "type": "type",
        "scroll_document": "scroll",
        "scroll_at": "scroll",
        "scroll": "scroll",
        "navigate": "navigate",
        "go_back": "go_back",
        "wait": "wait",
        "submit": "submit",
        "submit_form": "submit",
    }.get(low, low)


def _extract_proposal_from_interaction(response: Any) -> BrowserActionProposal:
    """Parse a google-genai Interactions API response into a BrowserActionProposal."""
    interaction_id = getattr(response, "id", None)
    if interaction_id is None and isinstance(response, dict):
        interaction_id = response.get("id")

    outputs = getattr(response, "outputs", None)
    if outputs is None and isinstance(response, dict):
        outputs = response.get("outputs", [])
    outputs = list(outputs or [])

    text_parts: list[str] = []
    for item in outputs:
        if isinstance(item, dict):
            item_type = str(item.get("type") or "").lower()
            if item_type == "text":
                text_parts.append(str(item.get("text") or ""))
            elif item_type in {"function_call", "tool_call"}:
                args = dict(item.get("arguments") or item.get("args") or {})
                intent = str(args.get("intent") or item.get("intent") or args.get("explanation") or "").strip()
                sd = args.get("safety_decision") or item.get("safety_decision") or "regular"
                if isinstance(sd, dict):
                    decision = str(sd.get("decision") or "regular").strip().lower()
                    if not intent:
                        intent = str(sd.get("explanation") or "").strip()
                else:
                    decision = str(sd).strip().lower()
                return BrowserActionProposal(
                    action=_normalize_action_name(str(item.get("name") or "")),
                    args=args,
                    intent=intent or "Perform browser action.",
                    safety_decision=decision,
                    done=False,
                    interaction_id=str(interaction_id) if interaction_id else None,
                )
        else:
            item_type = str(getattr(item, "type", "") or "").lower()
            if item_type == "text":
                text_parts.append(str(getattr(item, "text", "") or ""))
            elif item_type in {"function_call", "tool_call"}:
                raw_args = getattr(item, "arguments", None) or getattr(item, "args", None) or {}
                args = dict(raw_args)
                intent = str(
                    args.get("intent") or getattr(item, "intent", "") or args.get("explanation") or ""
                ).strip()
                sd = args.get("safety_decision") or getattr(item, "safety_decision", None) or "regular"
                if isinstance(sd, dict):
                    decision = str(sd.get("decision") or "regular").strip().lower()
                    if not intent:
                        intent = str(sd.get("explanation") or "").strip()
                else:
                    decision = str(sd).strip().lower()
                return BrowserActionProposal(
                    action=_normalize_action_name(str(getattr(item, "name", "") or "")),
                    args=args,
                    intent=intent or "Perform browser action.",
                    safety_decision=decision,
                    done=False,
                    interaction_id=str(interaction_id) if interaction_id else None,
                )

    summary = " ".join(p.strip() for p in text_parts if p.strip()) or "Task complete."
    return BrowserActionProposal(
        done=True,
        summary=summary,
        interaction_id=str(interaction_id) if interaction_id else None,
    )


class InteractionsComputerUseClient:
    """Thin wrapper over ``google-genai>=2.7.0`` ``client.interactions.create``."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_COMPUTER_USE_MODEL,
        store: bool = False,
        genai_client: Any | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = (model or DEFAULT_COMPUTER_USE_MODEL).strip() or DEFAULT_COMPUTER_USE_MODEL
        self.store = bool(store)
        self._client = genai_client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is required for Experimental Browser Control.")
        from google import genai

        self._client = genai.Client(api_key=self.api_key)
        return self._client

    def next_action(
        self,
        *,
        goal: str,
        screenshot_bytes: bytes,
        current_url: str,
        history: list[dict[str, Any]],
        previous_interaction_id: str | None = None,
    ) -> BrowserActionProposal:
        """Call ``client.interactions.create`` with prompt injection detection enabled."""
        client = self._get_client()
        prompt = (
            f"Goal: {goal}\n"
            f"Current URL: {current_url}\n"
            f"Steps completed: {len(history)}\n"
            "Always provide an 'intent' explanation describing what you will click or type. "
            "Coordinates use a normalized 0-1000 scale."
        )
        kwargs: dict[str, Any] = {
            "model": self.model,
            "input": [
                {"type": "text", "text": prompt},
                {
                    "type": "image",
                    "mime_type": "image/png",
                    "data": base64.b64encode(screenshot_bytes).decode("ascii"),
                },
            ],
            "tools": build_interactions_computer_use_tools(),
            "store": self.store,
        }
        if self.store and previous_interaction_id:
            kwargs["previous_interaction_id"] = previous_interaction_id

        response = client.interactions.create(**kwargs)
        return _extract_proposal_from_interaction(response)


def _inspect_dom_element(page: Any, px_x: int, px_y: int) -> dict[str, Any]:
    """Inspect DOM element metadata at viewport pixel coordinates before acting."""
    if not hasattr(page, "evaluate"):
        return {}
    js = """([x, y]) => {
        const el = document.elementFromPoint(x, y);
        if (!el) return {};
        return {
            tag: (el.tagName || '').toLowerCase(),
            type: (el.getAttribute('type') || '').toLowerCase(),
            role: (el.getAttribute('role') || '').toLowerCase(),
            name: el.getAttribute('name') || '',
            id: el.getAttribute('id') || '',
            autocomplete: el.getAttribute('autocomplete') || '',
            aria_label: el.getAttribute('aria-label') || '',
            placeholder: el.getAttribute('placeholder') || '',
            value: el.value || '',
            in_form: Boolean(el.closest && el.closest('form')),
            text: (el.innerText || el.textContent || '').slice(0, 120)
        };
    }"""
    try:
        info = page.evaluate(js, [px_x, px_y])
        return info if isinstance(info, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


class SandboxedBrowserAgent:
    """Strictly sandboxed Browser Computer Use runner (OFF by default)."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        planner: InteractionsComputerUseClient | None = None,
        api_key: str = "",
        model: str = DEFAULT_COMPUTER_USE_MODEL,
        store: bool = False,
        max_steps: int = DEFAULT_MAX_STEPS,
        viewport: tuple[int, int] = DEFAULT_VIEWPORT,
        stop_flag: EmergencyStopFlag | None = None,
        on_intent: Callable[[str, dict[str, Any]], None] | None = None,
        genai_client: Any | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.model = (model or DEFAULT_COMPUTER_USE_MODEL).strip() or DEFAULT_COMPUTER_USE_MODEL
        self.store = bool(store)
        self.max_steps = max(1, min(int(max_steps), DEFAULT_MAX_STEPS))
        self.viewport = viewport
        self.stop_flag = stop_flag or EmergencyStopFlag()
        self.on_intent = on_intent
        self.planner = planner or InteractionsComputerUseClient(
            api_key=api_key,
            model=self.model,
            store=self.store,
            genai_client=genai_client,
        )

    def _check_enabled(self) -> None:
        if not self.enabled:
            raise BrowserControlDisabledError(
                f"Browser Computer Use is disabled by default. Enable '{FEATURE_TOGGLE_LABEL}' in Settings."
            )

    def run_on_page(
        self,
        *,
        page: Any,
        goal: str,
        allowed_domains: set[str] | None = None,
        confirmed_once: bool = False,
    ) -> BrowserRunResult:
        """Execute a bounded, approval-gated Computer Use loop against an isolated Playwright page."""
        self._check_enabled()

        current_url = str(getattr(page, "url", "") or "")
        domains = set(allowed_domains or set())
        initial_domain = extract_domain(current_url)
        if initial_domain:
            domains.add(initial_domain)

        history: list[dict[str, Any]] = []
        intents: list[str] = []
        last_interaction_id: str | None = None
        allow_next_confirm = bool(confirmed_once)

        for step in range(1, self.max_steps + 1):
            if self.stop_flag.is_triggered:
                return BrowserRunResult(
                    status="emergency_stopped",
                    steps_taken=len(history),
                    message=self.stop_flag.reason or "Browser agent stopped by user.",
                    history=history,
                    intents=intents,
                    store_used=self.store,
                )

            screenshot_bytes = page.screenshot(type="png")
            proposal = self.planner.next_action(
                goal=goal,
                screenshot_bytes=screenshot_bytes,
                current_url=str(getattr(page, "url", "") or current_url),
                history=history,
                previous_interaction_id=last_interaction_id,
            )
            last_interaction_id = proposal.interaction_id or last_interaction_id

            if proposal.done:
                return BrowserRunResult(
                    status="completed",
                    steps_taken=len(history),
                    summary=proposal.summary,
                    history=history,
                    intents=intents,
                    store_used=self.store,
                )

            action_name = (proposal.action or "").strip().lower()
            px_x = px_y = None
            element_info: dict[str, Any] = {}
            if "x" in proposal.args and "y" in proposal.args:
                px_x, px_y = denormalize_point_1000(
                    proposal.args["x"],
                    proposal.args["y"],
                    width=self.viewport[0],
                    height=self.viewport[1],
                )
                if action_name in {"click", "type"}:
                    element_info = _inspect_dom_element(page, px_x, px_y)

            intent_text = (proposal.intent or f"Execute browser action '{action_name}'.").strip()
            intents.append(intent_text)
            if self.on_intent is not None:
                self.on_intent(
                    intent_text,
                    {
                        "step": step,
                        "action": action_name,
                        "px_x": px_x,
                        "px_y": px_y,
                        "args": dict(proposal.args),
                    },
                )

            needs_confirm, reason = requires_confirm_approval(
                action=proposal,
                current_url=str(getattr(page, "url", "") or ""),
                allowed_domains=domains,
                element_info=element_info,
            )
            if needs_confirm and not allow_next_confirm:
                return BrowserRunResult(
                    status="confirm_required",
                    steps_taken=len(history),
                    safety_level=SafetyLevel.CONFIRM_REQUIRED.value,
                    message=reason,
                    pending_action={
                        "action": action_name,
                        "args": dict(proposal.args),
                        "intent": intent_text,
                        "px_x": px_x,
                        "px_y": px_y,
                        "element": element_info,
                    },
                    history=history,
                    intents=intents,
                    store_used=self.store,
                )
            allow_next_confirm = False

            if self.stop_flag.is_triggered:
                return BrowserRunResult(
                    status="emergency_stopped",
                    steps_taken=len(history),
                    message=self.stop_flag.reason or "Browser agent stopped by user.",
                    history=history,
                    intents=intents,
                    store_used=self.store,
                )

            self._execute_action(page, action_name, proposal.args, px_x, px_y)
            current_url = str(getattr(page, "url", "") or current_url)
            if action_name == "navigate":
                new_dom = extract_domain(current_url)
                if new_dom:
                    domains.add(new_dom)

            history.append(
                {
                    "step": step,
                    "action": action_name,
                    "intent": intent_text,
                    "args": dict(proposal.args),
                    "url": current_url,
                }
            )

        return BrowserRunResult(
            status="step_limit_reached",
            steps_taken=len(history),
            message=f"Reached strict maximum of {self.max_steps} browser actions.",
            history=history,
            intents=intents,
            store_used=self.store,
        )

    def _execute_action(
        self,
        page: Any,
        action_name: str,
        args: dict[str, Any],
        px_x: int | None,
        px_y: int | None,
    ) -> None:
        if action_name == "click":
            if px_x is None or px_y is None:
                raise ValueError("Click action requires normalized x and y coordinates.")
            page.mouse.click(px_x, px_y)
        elif action_name == "type":
            if px_x is not None and px_y is not None:
                page.mouse.click(px_x, px_y)
            page.keyboard.type(str(args.get("text") or ""))
            if bool(args.get("press_enter")):
                page.keyboard.press("Enter")
        elif action_name == "scroll":
            delta_y = int(args.get("delta_y") or (500 if str(args.get("direction") or "down") == "down" else -500))
            page.mouse.wheel(0, delta_y)
        elif action_name == "navigate":
            page.goto(str(args.get("url") or ""))
        elif action_name == "go_back":
            page.go_back()
        elif action_name == "wait":
            page.wait_for_timeout(int(args.get("ms") or 1000))
        else:
            raise ValueError(f"Unsupported browser action: '{action_name}'")

    def launch_and_run(
        self,
        *,
        start_url: str,
        goal: str,
    ) -> BrowserRunResult:
        """Open a dedicated isolated Playwright Chromium window (headless=False) and run the goal."""
        self._check_enabled()
        from playwright.sync_api import sync_playwright

        initial_domain = extract_domain(start_url)
        allowed = {initial_domain} if initial_domain else set()

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=False)
            context = browser.new_context(
                viewport={"width": self.viewport[0], "height": self.viewport[1]},
                accept_downloads=False,
            )
            page = context.new_page()
            try:
                if start_url:
                    page.goto(start_url)
                return self.run_on_page(page=page, goal=goal, allowed_domains=allowed)
            finally:
                context.close()
                browser.close()
