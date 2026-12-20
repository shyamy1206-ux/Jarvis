"""Milestone 21: Safe, sandboxed Playwright 'Computer Use' web operator.

Non-negotiable safety rails:
- Dedicated clean Playwright Chromium context (1440x900) — NEVER touches personal Chrome profile or saved passwords.
- Uses google-genai ComputerUse browser tool with enable_prompt_injection_detection=True (plus Zero-Key Ollama fallback).
- Always checks safety_decision == 'require_confirmation' and pauses before executing.
- Hard-blocks checkout/payment pages, password fields, and login submissions -> asks user to take over.
- Instant Emergency Stop flag (Ctrl+Shift+Esc or Dashboard red button) and hard cap of 12 steps per task.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

import httpx

logger = logging.getLogger(__name__)

DEFAULT_VIEWPORT: tuple[int, int] = (1440, 900)
HARD_MAX_STEPS = 12
NORMALIZED_MAX = 999
EMERGENCY_STOP_HOTKEY = "ctrl+shift+esc"
TAKEOVER_MESSAGE = "Please take over the browser window to sign in or finish this step."

SUPPORTED_ACTIONS = frozenset({"click", "type", "scroll", "navigate", "go_back", "wait"})

_SENSITIVE_URL_RE = re.compile(
    r"(?:/checkout|/pay\b|/payment|/billing|/cart/pay|/login|/signin|/sign-in|/auth\b|/oauth"
    r"|paypal\.|stripe\.|razorpay\.|paytm\.|phonepe\.|gpay\.|bank\b)",
    re.IGNORECASE,
)

_SENSITIVE_FIELD_RE = re.compile(
    r"(?:password|passwd|passcode|current-password|new-password|cvv|cvc|card.?number|credit.?card|pin\b|otp\b)",
    re.IGNORECASE,
)

_LOGIN_SUBMIT_RE = re.compile(
    r"(?:sign\s*in|log\s*in|submit\s*login|pay\s*now|complete\s*purchase|place\s*order|checkout)",
    re.IGNORECASE,
)

OperatorStatus = Literal[
    "completed",
    "confirmation_required",
    "takeover_required",
    "emergency_stopped",
    "step_limit_reached",
    "error",
]


def denormalize_coord(norm_value: float | int, max_pixels: int) -> int:
    """Convert normalized coordinate (0..999) into clamped viewport pixel index (0..max_pixels-1)."""
    if max_pixels <= 0:
        raise ValueError("max_pixels must be positive.")
    clamped = max(0.0, min(float(norm_value), float(NORMALIZED_MAX)))
    pixel = round((clamped / float(NORMALIZED_MAX)) * float(max_pixels - 1))
    return max(0, min(int(pixel), max_pixels - 1))


def denormalize_point(
    norm_x: float | int,
    norm_y: float | int,
    *,
    width: int = DEFAULT_VIEWPORT[0],
    height: int = DEFAULT_VIEWPORT[1],
) -> tuple[int, int]:
    """Convert normalized (x, y) in [0, 999] to viewport (px_x, px_y)."""
    return denormalize_coord(norm_x, width), denormalize_coord(norm_y, height)


def is_sensitive_url(url: str) -> bool:
    """Return True if URL appears to be a checkout, payment, banking, or login page."""
    return bool(_SENSITIVE_URL_RE.search(url or ""))


def is_password_or_sensitive_field(element_info: dict[str, Any] | None) -> bool:
    """Return True if an inspected DOM element is a password, OTP, CVV, or card field."""
    if not element_info:
        return False
    input_type = str(element_info.get("type") or "").lower().strip()
    if input_type == "password":
        return True
    haystack = " ".join(
        str(element_info.get(k) or "")
        for k in ("name", "id", "autocomplete", "aria_label", "placeholder", "label")
    )
    return bool(_SENSITIVE_FIELD_RE.search(haystack))


def is_login_or_payment_submit(element_info: dict[str, Any] | None) -> bool:
    """Return True if a clickable element looks like a login/sign-in or payment submit control."""
    if not element_info:
        return False
    haystack = " ".join(
        str(element_info.get(k) or "")
        for k in ("text", "aria_label", "name", "id", "value")
    )
    return bool(_LOGIN_SUBMIT_RE.search(haystack))


class EmergencyStopFlag:
    """Thread-safe instant Emergency Stop signal shared between hotkey, Dashboard, and operator loop."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self.reason: str = ""

    def trigger(self, reason: str = "Emergency Stop activated by user.") -> None:
        self.reason = reason
        self._event.set()
        logger.warning("Computer Use Emergency Stop triggered: %s", reason)

    def reset(self) -> None:
        self.reason = ""
        self._event.clear()

    @property
    def is_triggered(self) -> bool:
        return self._event.is_set()


def register_emergency_stop_hotkey(
    stop_flag: EmergencyStopFlag,
    hotkey: str = EMERGENCY_STOP_HOTKEY,
) -> bool:
    """Optionally bind global Ctrl+Shift+Esc hotkey via 'keyboard' if installed."""
    try:
        import keyboard
    except ImportError:
        logger.info("Install 'keyboard' package to enable global %s Emergency Stop hotkey.", hotkey)
        return False
    keyboard.add_hotkey(hotkey, lambda: stop_flag.trigger(f"Hotkey {hotkey} pressed."))
    return True


def build_gemini_computer_use_tool() -> Any:
    """Construct google-genai ComputerUse browser tool with prompt injection detection enabled."""
    from google.genai import types

    return types.Tool(
        computer_use=types.ComputerUse(
            environment=types.Environment.ENVIRONMENT_BROWSER,
            enable_prompt_injection_detection=True,
        )
    )


@dataclass
class PlannedAction:
    """Single step proposed by Gemini Computer Use or local Ollama vision fallback."""

    action: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    safety_decision: str = "regular"
    explanation: str = ""
    done: bool = False
    summary: str = ""


@dataclass
class OperatorResult:
    """Structured final or paused outcome of a Computer Use browser run."""

    status: OperatorStatus
    steps_taken: int
    summary: str = ""
    message: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)
    pending_action: dict[str, Any] | None = None
    error: str | None = None


def parse_safety_decision(raw_args: dict[str, Any], top_level_decision: Any = None) -> tuple[str, str]:
    """Normalize Gemini's safety_decision field into (decision_str, explanation)."""
    candidate = top_level_decision if top_level_decision is not None else raw_args.get("safety_decision")
    if isinstance(candidate, dict):
        decision = str(candidate.get("decision") or "regular").strip().lower()
        explanation = str(candidate.get("explanation") or "").strip()
        return decision, explanation
    if isinstance(candidate, str) and candidate.strip():
        return candidate.strip().lower(), str(raw_args.get("explanation") or "").strip()
    return "regular", ""


def _map_gemini_function_name(fn_name: str) -> str:
    name = (fn_name or "").strip().lower()
    mapping = {
        "click_at": "click",
        "click": "click",
        "type_text_at": "type",
        "type": "type",
        "scroll_document": "scroll",
        "scroll_at": "scroll",
        "scroll": "scroll",
        "navigate": "navigate",
        "go_back": "go_back",
        "wait_5_seconds": "wait",
        "wait": "wait",
    }
    return mapping.get(name, name)


class GeminiComputerUsePlanner:
    """Planner calling google-genai with ComputerUse(BROWSER, enable_prompt_injection_detection=True)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-computer-use-preview-10-2025",
        genai_client: Any | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self._client = genai_client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured for Gemini Computer Use.")
        from google import genai

        self._client = genai.Client(api_key=self.api_key)
        return self._client

    def plan_next(self, *, goal: str, screenshot_bytes: bytes, current_url: str, history: list[dict[str, Any]]) -> PlannedAction:
        from google.genai import types

        client = self._get_client()
        tool = build_gemini_computer_use_tool()
        prompt = (
            f"User goal: {goal}\n"
            f"Current URL: {current_url}\n"
            f"Completed steps: {len(history)}\n"
            "Return a browser action using normalized 0-999 coordinates, or explain clearly when done."
        )
        response = client.models.generate_content(
            model=self.model,
            contents=[
                prompt,
                types.Part.from_bytes(data=screenshot_bytes, mime_type="image/png"),
            ],
            config=types.GenerateContentConfig(tools=[tool]),
        )

        fcs = list(getattr(response, "function_calls", None) or [])
        if not fcs:
            return PlannedAction(done=True, summary=str(getattr(response, "text", "") or "Task complete.").strip())

        fc = fcs[0]
        raw_args = dict(getattr(fc, "args", None) or {})
        decision, explanation = parse_safety_decision(raw_args, getattr(fc, "safety_decision", None))
        action = _map_gemini_function_name(str(getattr(fc, "name", "")))
        return PlannedAction(
            action=action,
            args=raw_args,
            safety_decision=decision,
            explanation=explanation,
            done=False,
        )


class OllamaVisionPlanner:
    """Zero-Key local Ollama vision fallback for Observe -> Think -> Act."""

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:11434",
        model: str = "qwen3-vl:4b",
        http_client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._http_client = http_client

    def plan_next(self, *, goal: str, screenshot_bytes: bytes, current_url: str, history: list[dict[str, Any]]) -> PlannedAction:
        b64 = base64.b64encode(screenshot_bytes).decode("ascii")
        system_prompt = (
            "You are a safe browser operator. Reply ONLY with JSON containing: "
            '{"done": bool, "summary": str, "action": "click|type|scroll|navigate|go_back|wait", '
            '"args": {"x": 0-999, "y": 0-999, "text": str, "url": str, "direction": str}, '
            '"safety_decision": "regular|require_confirmation", "explanation": str}.'
        )
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": f"Goal: {goal}\nURL: {current_url}\nSteps so far: {len(history)}",
                    "images": [b64],
                },
            ],
        }
        owns = self._http_client is None
        client = self._http_client or httpx.Client(timeout=45.0)
        try:
            resp = client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            content = str(resp.json().get("message", {}).get("content", "{}")).strip()
        finally:
            if owns:
                client.close()

        data = json.loads(content)
        if data.get("done"):
            return PlannedAction(done=True, summary=str(data.get("summary") or "Task complete."))
        args = dict(data.get("args") or {})
        decision, explanation = parse_safety_decision(args, data.get("safety_decision"))
        return PlannedAction(
            action=str(data.get("action") or "").strip().lower(),
            args=args,
            safety_decision=decision,
            explanation=explanation or str(data.get("explanation") or ""),
            done=False,
        )


def _inspect_element_at_point(page: Any, px_x: int, px_y: int) -> dict[str, Any]:
    """Safely inspect DOM attributes at viewport coordinates before clicking/typing."""
    if not hasattr(page, "evaluate"):
        return {}
    js = """([x, y]) => {
        const el = document.elementFromPoint(x, y);
        if (!el) return {};
        return {
            tag: (el.tagName || '').toLowerCase(),
            type: (el.getAttribute('type') || '').toLowerCase(),
            name: el.getAttribute('name') || '',
            id: el.getAttribute('id') || '',
            autocomplete: el.getAttribute('autocomplete') || '',
            aria_label: el.getAttribute('aria-label') || '',
            placeholder: el.getAttribute('placeholder') || '',
            value: el.value || '',
            text: (el.innerText || el.textContent || '').slice(0, 120)
        };
    }"""
    try:
        info = page.evaluate(js, [px_x, px_y])
        return info if isinstance(info, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


class ComputerUseOperator:
    """Sandboxed Observe -> Think -> Act Playwright operator enforcing all Milestone 21 safety rails."""

    def __init__(
        self,
        *,
        planner: Any,
        viewport: tuple[int, int] = DEFAULT_VIEWPORT,
        max_steps: int = HARD_MAX_STEPS,
        stop_flag: EmergencyStopFlag | None = None,
        on_confirmation_required: Callable[[dict[str, Any], str], bool] | None = None,
        inspect_element_fn: Callable[[Any, int, int], dict[str, Any]] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.planner = planner
        self.viewport = viewport
        # Hard cap at 12 steps regardless of caller argument
        self.max_steps = max(1, min(int(max_steps), HARD_MAX_STEPS))
        self.stop_flag = stop_flag or EmergencyStopFlag()
        self._on_confirmation_required = on_confirmation_required
        self._inspect_element = inspect_element_fn or _inspect_element_at_point
        self._sleep = sleep_fn
        self.running: bool = False
        self.current_goal: str = ""
        self.steps_taken: int = 0
        self.last_status: OperatorStatus | None = None

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "current_goal": self.current_goal,
            "steps_taken": self.steps_taken,
            "max_steps": self.max_steps,
            "emergency_stopped": self.stop_flag.is_triggered,
            "stop_reason": self.stop_flag.reason,
            "last_status": self.last_status,
            "viewport": {"width": self.viewport[0], "height": self.viewport[1]},
        }

    def run_on_page(self, page: Any, goal: str, *, start_url: str | None = None) -> OperatorResult:
        """Execute Observe -> Think -> Act loop on a dedicated clean Playwright page."""
        cleaned_goal = (goal or "").strip()
        if not cleaned_goal:
            return OperatorResult(status="error", steps_taken=0, error="Goal must not be empty.")

        self.running = True
        self.current_goal = cleaned_goal
        self.steps_taken = 0
        history: list[dict[str, Any]] = []

        try:
            if start_url:
                if is_sensitive_url(start_url):
                    self.last_status = "takeover_required"
                    return OperatorResult(
                        status="takeover_required",
                        steps_taken=0,
                        message=TAKEOVER_MESSAGE,
                        history=history,
                    )
                page.goto(start_url)

            for step_num in range(1, self.max_steps + 1):
                # 1. Instant Emergency Stop check before every step
                if self.stop_flag.is_triggered:
                    self.last_status = "emergency_stopped"
                    return OperatorResult(
                        status="emergency_stopped",
                        steps_taken=len(history),
                        message=self.stop_flag.reason or "Emergency Stop activated.",
                        history=history,
                    )

                current_url = str(getattr(page, "url", "") or "")
                if is_sensitive_url(current_url):
                    self.last_status = "takeover_required"
                    return OperatorResult(
                        status="takeover_required",
                        steps_taken=len(history),
                        message=TAKEOVER_MESSAGE,
                        history=history,
                    )

                # 2. Observe: capture viewport screenshot
                screenshot_bytes = page.screenshot()

                # 3. Think: propose next action
                plan: PlannedAction = self.planner.plan_next(
                    goal=cleaned_goal,
                    screenshot_bytes=screenshot_bytes,
                    current_url=current_url,
                    history=history,
                )

                if self.stop_flag.is_triggered:
                    self.last_status = "emergency_stopped"
                    return OperatorResult(
                        status="emergency_stopped",
                        steps_taken=len(history),
                        message=self.stop_flag.reason or "Emergency Stop activated.",
                        history=history,
                    )

                if plan.done:
                    self.last_status = "completed"
                    return OperatorResult(
                        status="completed",
                        steps_taken=len(history),
                        summary=plan.summary or "Task complete.",
                        history=history,
                    )

                action = (plan.action or "").strip().lower()
                if action not in SUPPORTED_ACTIONS:
                    self.last_status = "error"
                    return OperatorResult(
                        status="error",
                        steps_taken=len(history),
                        error=f"Unsupported browser action '{action}'.",
                        history=history,
                    )

                # 4. Always honor model's safety_decision == 'require_confirmation'
                if plan.safety_decision == "require_confirmation":
                    pending_info = {"action": action, "args": dict(plan.args), "step": step_num}
                    approved = False
                    if self._on_confirmation_required is not None:
                        approved = bool(self._on_confirmation_required(pending_info, plan.explanation))
                    if not approved:
                        self.last_status = "confirmation_required"
                        return OperatorResult(
                            status="confirmation_required",
                            steps_taken=len(history),
                            message=plan.explanation or "Confirmation required before performing this browser action.",
                            pending_action=pending_info,
                            history=history,
                        )

                # 5. Act with hard-blocked checkout/payment/login/password checks
                exec_outcome = self._execute_action(page, action, plan.args)
                if exec_outcome.get("takeover_required"):
                    self.last_status = "takeover_required"
                    return OperatorResult(
                        status="takeover_required",
                        steps_taken=len(history),
                        message=TAKEOVER_MESSAGE,
                        history=history,
                    )

                history.append({"step": step_num, "action": action, **exec_outcome})
                self.steps_taken = len(history)

            self.last_status = "step_limit_reached"
            return OperatorResult(
                status="step_limit_reached",
                steps_taken=len(history),
                message=f"Stopped at the safety limit of {self.max_steps} steps.",
                history=history,
            )
        finally:
            self.running = False

    def _execute_action(self, page: Any, action: str, args: dict[str, Any]) -> dict[str, Any]:
        width, height = self.viewport

        if action == "navigate":
            target_url = str(args.get("url") or "").strip()
            if not target_url:
                raise ValueError("navigate action requires 'url'.")
            if is_sensitive_url(target_url):
                return {"takeover_required": True, "url": target_url}
            page.goto(target_url)
            return {"url": target_url}

        if action == "go_back":
            page.go_back()
            return {"ok": True}

        if action == "wait":
            seconds = max(0.1, min(float(args.get("seconds", 1.0)), 3.0))
            self._sleep(seconds)
            return {"waited_seconds": seconds}

        if action == "scroll":
            direction = str(args.get("direction") or "down").lower().strip()
            amount = int(args.get("amount", 450))
            dx, dy = 0, 0
            if direction == "down":
                dy = amount
            elif direction == "up":
                dy = -amount
            elif direction == "right":
                dx = amount
            elif direction == "left":
                dx = -amount
            page.mouse.wheel(dx, dy)
            return {"direction": direction, "dx": dx, "dy": dy}

        if action == "click":
            px_x, px_y = denormalize_point(args.get("x", 0), args.get("y", 0), width=width, height=height)
            elem = self._inspect_element(page, px_x, px_y)
            if is_password_or_sensitive_field(elem) or is_login_or_payment_submit(elem):
                return {"takeover_required": True, "x": px_x, "y": px_y}
            page.mouse.click(px_x, px_y)
            return {"x": px_x, "y": px_y}

        if action == "type":
            text = str(args.get("text") or "")
            has_coords = "x" in args and "y" in args
            if has_coords:
                px_x, px_y = denormalize_point(args["x"], args["y"], width=width, height=height)
                elem = self._inspect_element(page, px_x, px_y)
                if is_password_or_sensitive_field(elem):
                    return {"takeover_required": True, "x": px_x, "y": px_y}
                page.mouse.click(px_x, px_y)
            else:
                elem = self._inspect_element(page, 0, 0)
                if is_password_or_sensitive_field(elem):
                    return {"takeover_required": True}
            page.keyboard.type(text)
            if bool(args.get("press_enter", False)):
                page.keyboard.press("Enter")
            return {"typed_length": len(text)}

        raise ValueError(f"Unsupported action '{action}'.")

    def run_in_sandboxed_chromium(
        self,
        goal: str,
        *,
        start_url: str | None = None,
        headless: bool = False,
    ) -> OperatorResult:
        """Launch a fresh isolated Playwright Chromium window (never touches personal Chrome profile)."""
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            return OperatorResult(
                status="error",
                steps_taken=0,
                error=f"Playwright is not installed. Run: pip install playwright && playwright install chromium ({exc})",
            )

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=headless)
            context = browser.new_context(
                viewport={"width": self.viewport[0], "height": self.viewport[1]},
                accept_downloads=False,
            )
            page = context.new_page()
            try:
                return self.run_on_page(page, goal, start_url=start_url)
            finally:
                context.close()
                browser.close()
