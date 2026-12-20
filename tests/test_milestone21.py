"""Milestone 21 tests: sandboxed Computer Use operator, coordinate math, safety rails, and Emergency Stop."""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.server import create_app
from pc_agent.computer_use import (
    HARD_MAX_STEPS,
    TAKEOVER_MESSAGE,
    ComputerUseOperator,
    EmergencyStopFlag,
    OllamaVisionPlanner,
    PlannedAction,
    build_gemini_computer_use_tool,
    denormalize_coord,
    denormalize_point,
    is_sensitive_url,
)


class _FakeMouse:
    def __init__(self, log: list) -> None:
        self.log = log

    def click(self, x: int, y: int) -> None:
        self.log.append(("click", x, y))

    def wheel(self, dx: int, dy: int) -> None:
        self.log.append(("scroll", dx, dy))


class _FakeKeyboard:
    def __init__(self, log: list) -> None:
        self.log = log

    def type(self, text: str) -> None:
        self.log.append(("type", text))

    def press(self, key: str) -> None:
        self.log.append(("press", key))


class _FakePage:
    def __init__(self, url: str = "https://example.com", element_map: dict | None = None) -> None:
        self.url = url
        self.log: list = []
        self.mouse = _FakeMouse(self.log)
        self.keyboard = _FakeKeyboard(self.log)
        self._element_map = element_map or {}

    def goto(self, url: str) -> None:
        self.url = url
        self.log.append(("goto", url))

    def go_back(self) -> None:
        self.log.append(("go_back",))

    def screenshot(self) -> bytes:
        self.log.append(("screenshot",))
        return b"\x89PNG\r\n\x1a\nfake"

    def evaluate(self, _js: str, coords: list[int]) -> dict:
        return self._element_map.get((coords[0], coords[1]), {})


class _SequencePlanner:
    def __init__(self, actions: list[PlannedAction]) -> None:
        self._actions = list(actions)
        self.calls = 0

    def plan_next(self, **_kwargs) -> PlannedAction:
        self.calls += 1
        if self._actions:
            return self._actions.pop(0)
        return PlannedAction(action="wait", args={"seconds": 0.1})


def test_coordinate_denormalization_0_999_to_viewport_pixels() -> None:
    assert denormalize_point(0, 0, width=1440, height=900) == (0, 0)
    assert denormalize_point(999, 999, width=1440, height=900) == (1439, 899)
    assert denormalize_point(500, 500, width=1440, height=900) == (720, 450)
    # Clamping out-of-bounds inputs
    assert denormalize_coord(-50, 1440) == 0
    assert denormalize_coord(1500, 1440) == 1439


def test_gemini_computer_use_tool_enables_prompt_injection_detection() -> None:
    tool = build_gemini_computer_use_tool()
    assert tool.computer_use is not None
    assert str(tool.computer_use.environment).endswith("ENVIRONMENT_BROWSER")
    assert tool.computer_use.enable_prompt_injection_detection is True


def test_operator_runs_supported_actions_and_completes() -> None:
    page = _FakePage(url="https://example.com")
    planner = _SequencePlanner(
        [
            PlannedAction(action="navigate", args={"url": "https://example.org/docs"}),
            PlannedAction(action="click", args={"x": 500, "y": 500}),
            PlannedAction(action="type", args={"x": 200, "y": 100, "text": "hello", "press_enter": True}),
            PlannedAction(action="scroll", args={"direction": "down", "amount": 400}),
            PlannedAction(action="go_back"),
            PlannedAction(action="wait", args={"seconds": 0.1}),
            PlannedAction(done=True, summary="All done."),
        ]
    )
    op = ComputerUseOperator(planner=planner, sleep_fn=lambda _s: None)
    res = op.run_on_page(page, "Find docs")
    assert res.status == "completed"
    assert res.summary == "All done."
    assert res.steps_taken == 6
    assert ("goto", "https://example.org/docs") in page.log
    assert ("click", 720, 450) in page.log
    assert ("type", "hello") in page.log
    assert ("scroll", 0, 400) in page.log
    assert ("go_back",) in page.log


def test_operator_pauses_on_require_confirmation() -> None:
    page = _FakePage()
    planner = _SequencePlanner(
        [
            PlannedAction(
                action="click",
                args={"x": 500, "y": 500},
                safety_decision="require_confirmation",
                explanation="This deletes an item.",
            ),
            PlannedAction(done=True, summary="Done"),
        ]
    )
    op = ComputerUseOperator(planner=planner, on_confirmation_required=lambda _a, _e: False)
    res = op.run_on_page(page, "Delete item")
    assert res.status == "confirmation_required"
    assert res.message == "This deletes an item."
    assert not any(entry[0] == "click" for entry in page.log)


def test_operator_rejects_password_field_typing_and_sensitive_urls() -> None:
    assert is_sensitive_url("https://shop.example.com/checkout") is True
    assert is_sensitive_url("https://accounts.example.com/login") is True
    assert is_sensitive_url("https://example.com/docs") is False

    # Password field typing hard-blocked with exact takeover message
    px_x, px_y = denormalize_point(300, 400, width=1440, height=900)
    page = _FakePage(
        url="https://example.com/settings",
        element_map={(px_x, px_y): {"tag": "input", "type": "password", "name": "user_password"}},
    )
    planner = _SequencePlanner([PlannedAction(action="type", args={"x": 300, "y": 400, "text": "secret123"})])
    op = ComputerUseOperator(planner=planner)
    res = op.run_on_page(page, "Fill password")
    assert res.status == "takeover_required"
    assert res.message == TAKEOVER_MESSAGE
    assert not any(entry[0] == "type" for entry in page.log)

    # Checkout URL navigation hard-blocked
    page2 = _FakePage(url="https://example.com/cart")
    planner2 = _SequencePlanner([PlannedAction(action="navigate", args={"url": "https://example.com/checkout"})])
    op2 = ComputerUseOperator(planner=planner2)
    res2 = op2.run_on_page(page2, "Buy now")
    assert res2.status == "takeover_required"
    assert res2.message == TAKEOVER_MESSAGE


def test_operator_enforces_hard_step_limit_and_emergency_stop(test_settings: Settings) -> None:
    # 1. Hard cap at 12 steps even if caller passes max_steps=50
    page = _FakePage()
    infinite_planner = _SequencePlanner([PlannedAction(action="wait", args={"seconds": 0.1}) for _ in range(25)])
    op = ComputerUseOperator(planner=infinite_planner, max_steps=50, sleep_fn=lambda _s: None)
    assert op.max_steps == HARD_MAX_STEPS == 12
    res = op.run_on_page(page, "Loop forever")
    assert res.status == "step_limit_reached"
    assert res.steps_taken == 12

    # 2. Instant Emergency Stop aborts immediately
    stop_flag = EmergencyStopFlag()
    op_stop = ComputerUseOperator(planner=_SequencePlanner([]), stop_flag=stop_flag, sleep_fn=lambda _s: None)
    stop_flag.trigger("Ctrl+Shift+Esc pressed.")
    res_stop = op_stop.run_on_page(_FakePage(), "Should stop right away")
    assert res_stop.status == "emergency_stopped"
    assert res_stop.steps_taken == 0

    # 3. Dashboard red Emergency Stop button endpoint triggers the flag
    flag2 = EmergencyStopFlag()
    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test"}),
        computer_use_stop_flag=flag2,
    )
    with TestClient(app) as client:
        assert "emergencyStopBtn" in client.get("/dashboard").text
        stop_resp = client.post("/api/dashboard/computer-use/stop").json()
        assert stop_resp["ok"] is True
        assert flag2.is_triggered is True


def test_ollama_vision_fallback_planner_parses_action() -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": (
                        '{"done": false, "action": "click", '
                        '"args": {"x": 250, "y": 750}, '
                        '"safety_decision": "regular", "explanation": "Click search button"}'
                    )
                }
            },
        )

    planner = OllamaVisionPlanner(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    plan = planner.plan_next(goal="Click search", screenshot_bytes=b"png", current_url="https://example.com", history=[])
    assert plan.done is False
    assert plan.action == "click"
    assert plan.args == {"x": 250, "y": 750}
    assert plan.safety_decision == "regular"
