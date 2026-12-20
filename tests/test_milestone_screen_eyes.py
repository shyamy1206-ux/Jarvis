"""Tests for Read-Only Screen Eyes and Optional Sandboxed Browser Computer Use."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from brain.app_settings import AppSettingsStore
from brain.computer_use import (
    DEFAULT_COMPUTER_USE_MODEL,
    DEFAULT_MAX_STEPS,
    FEATURE_TOGGLE_LABEL,
    BrowserControlDisabledError,
    InteractionsComputerUseClient,
    SandboxedBrowserAgent,
    build_interactions_computer_use_tools,
    denormalize_coord_1000,
    denormalize_point_1000,
)
from brain.config import Settings
from brain.tools_registry import build_default_tool_specs
from brain.tools_vision import ScreenEyesError, build_look_at_screen_tool_spec, look_at_screen
from pc_agent.computer_use import EmergencyStopFlag
from pc_agent.screen_eyes import SNAPSHOT_INDICATOR_TEXT, capture_screen_snapshot
from shared.safety import SafetyLevel


class _FakeModels:
    def __init__(self, reply_text: str = "I see a Python KeyError on line 42.", error: Exception | None = None):
        self.reply_text = reply_text
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: Any) -> Any:
        self.calls.append({"model": model, "contents": contents})
        if self.error is not None:
            raise self.error
        return SimpleNamespace(text=self.reply_text)


class _FakeInteractions:
    def __init__(self, responses: list[Any]):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if not self.responses:
            return {"id": "int-done", "outputs": [{"type": "text", "text": "Done."}]}
        return self.responses.pop(0)


class _FakeMouse:
    def __init__(self) -> None:
        self.clicks: list[tuple[int, int]] = []
        self.wheels: list[tuple[int, int]] = []

    def click(self, x: int, y: int) -> None:
        self.clicks.append((x, y))

    def wheel(self, dx: int, dy: int) -> None:
        self.wheels.append((dx, dy))


class _FakeKeyboard:
    def __init__(self) -> None:
        self.typed: list[str] = []
        self.pressed: list[str] = []

    def type(self, text: str) -> None:
        self.typed.append(text)

    def press(self, key: str) -> None:
        self.pressed.append(key)


class _FakePage:
    def __init__(self, url: str = "https://example.com/home", element_info: dict[str, Any] | None = None) -> None:
        self.url = url
        self.element_info = element_info or {}
        self.mouse = _FakeMouse()
        self.keyboard = _FakeKeyboard()
        self.visited: list[str] = []

    def screenshot(self, *, type: str = "png") -> bytes:  # noqa: A002
        return b"\x89PNG\r\n\x1a\nfake"

    def evaluate(self, js: str, args: Any) -> dict[str, Any]:
        return dict(self.element_info)

    def goto(self, url: str) -> None:
        self.visited.append(url)
        self.url = url

    def go_back(self) -> None:
        pass

    def wait_for_timeout(self, ms: int) -> None:
        pass


# -------------------- Read-Only Screen Eyes Tests --------------------


def test_look_at_screen_registered_as_safe_tool() -> None:
    specs = build_default_tool_specs()
    assert "look_at_screen" in specs
    spec = specs["look_at_screen"]
    assert spec.safety_level == SafetyLevel.SAFE
    assert "look at my screen" in spec.description.lower()
    assert build_look_at_screen_tool_spec().safety_level == SafetyLevel.SAFE


def test_screen_snapshot_resizes_shows_indicator_and_clears_buffer() -> None:
    indicators: list[str] = []
    large_img = Image.new("RGB", (2560, 1440), color=(24, 32, 48))

    with capture_screen_snapshot(
        max_width=1280,
        max_height=720,
        capture_fn=lambda: large_img,
        indicator_callback=indicators.append,
    ) as snap:
        assert snap.indicator_shown is True
        assert indicators == [SNAPSHOT_INDICATOR_TEXT]
        assert snap.original_width == 2560
        assert snap.original_height == 1440
        assert snap.width <= 1280
        assert snap.height <= 720
        assert len(snap.buffer) > 0
        assert snap.cleared is False

    # Immediately cleaned up after exiting context manager
    assert snap.cleared is True
    assert len(snap.buffer) == 0
    with pytest.raises(RuntimeError):
        snap.read_bytes()


@pytest.mark.parametrize("model_name", ["gemini-3.5-flash-lite", "gemini-4-hydrogen"])
def test_look_at_screen_mocked_vision_models(model_name: str) -> None:
    indicators: list[str] = []
    fake_models = _FakeModels(reply_text="There is a ModuleNotFoundError in your terminal.")
    fake_client = SimpleNamespace(models=fake_models)
    cfg = Settings(gemini_api_key="test-key", vision_model=model_name)

    result = look_at_screen(
        "What error is on my screen?",
        settings=cfg,
        genai_client=fake_client,
        capture_fn=lambda: Image.new("RGB", (1920, 1080), color=(10, 20, 30)),
        indicator_callback=indicators.append,
    )

    assert result["ok"] is True
    assert result["safety_level"] == SafetyLevel.SAFE.value
    assert result["model"] == model_name
    assert result["indicator_shown"] is True
    assert result["indicator_message"] == SNAPSHOT_INDICATOR_TEXT
    assert indicators == [SNAPSHOT_INDICATOR_TEXT]
    assert result["buffer_cleared"] is True
    assert result["image_size"][0] <= 1280
    assert result["image_size"][1] <= 720
    assert "ModuleNotFoundError" in result["answer"]
    assert fake_models.calls[0]["model"] == model_name


def test_look_at_screen_cleans_up_buffer_on_error() -> None:
    fake_models = _FakeModels(error=RuntimeError("API quota hit"))
    fake_client = SimpleNamespace(models=fake_models)
    cfg = Settings(gemini_api_key="test-key", vision_model="gemini-3.5-flash-lite")

    captured: list[Any] = []

    def _capture() -> Image.Image:
        img = Image.new("RGB", (800, 600), color=(0, 0, 0))
        captured.append(img)
        return img

    with pytest.raises(ScreenEyesError, match="API quota hit"):
        look_at_screen(
            "Read this popup",
            settings=cfg,
            genai_client=fake_client,
            capture_fn=_capture,
            indicator_callback=lambda _msg: None,
        )
    assert len(captured) == 1


# -------------------- Prompt Injection Flag & Privacy Tests --------------------


def test_interactions_tool_enables_prompt_injection_detection_and_store_false() -> None:
    tools = build_interactions_computer_use_tools()
    assert tools == [
        {
            "type": "computer_use",
            "environment": "browser",
            "enable_prompt_injection_detection": True,
        }
    ]

    fake_interactions = _FakeInteractions(
        [{"id": "int-1", "outputs": [{"type": "text", "text": "Finished safely."}]}]
    )
    fake_client = SimpleNamespace(interactions=fake_interactions)
    planner = InteractionsComputerUseClient(
        api_key="test-key",
        model=DEFAULT_COMPUTER_USE_MODEL,
        store=False,
        genai_client=fake_client,
    )

    proposal = planner.next_action(
        goal="Read docs",
        screenshot_bytes=b"pngbytes",
        current_url="https://example.com",
        history=[],
    )
    assert proposal.done is True
    assert len(fake_interactions.calls) == 1
    call = fake_interactions.calls[0]
    assert call["model"] == "gemini-3.8-flash"
    assert call["store"] is False
    assert call["tools"] == [
        {
            "type": "computer_use",
            "environment": "browser",
            "enable_prompt_injection_detection": True,
        }
    ]


# -------------------- Coordinate Denormalization (0-1000 Scale) --------------------


def test_denormalize_coord_1000_scale() -> None:
    assert denormalize_coord_1000(0, 1440) == 0
    assert denormalize_coord_1000(1000, 1440) == 1439
    assert denormalize_coord_1000(-50, 1440) == 0
    assert denormalize_coord_1000(1500, 1440) == 1439

    x, y = denormalize_point_1000(500, 500, width=1001, height=1001)
    assert (x, y) == (500, 500)

    px_x, px_y = denormalize_point_1000(250, 750, width=1440, height=900)
    assert 0 <= px_x < 1440
    assert 0 <= px_y < 900
    assert px_x == 360
    assert px_y == 674


# -------------------- Disabled Default, Settings & Dashboard Tests --------------------


def test_browser_control_off_by_default(tmp_path: Path) -> None:
    store = AppSettingsStore(tmp_path / "settings.json")
    assert store.data.experimental_browser_control is False
    assert store.data.browser_computer_use_model == "gemini-3.8-flash"

    agent = SandboxedBrowserAgent(enabled=False, api_key="test-key")
    page = _FakePage()
    with pytest.raises(BrowserControlDisabledError):
        agent.run_on_page(page=page, goal="Open example.com")


def test_dashboard_contains_experimental_toggle_and_stop_button() -> None:
    html = Path("brain/dashboard/index.html").read_text(encoding="utf-8")
    assert FEATURE_TOGGLE_LABEL in html
    assert "Stop Browser Agent" in html
    assert "experimentalBrowserControlToggle" in html
    assert "stopBrowserAgentBtn" in html


# -------------------- Approval Pauses, Intent, Step Cap & Emergency Stop --------------------


def test_approval_pause_on_form_submission() -> None:
    fake_interactions = _FakeInteractions(
        [
            {
                "id": "int-form",
                "outputs": [
                    {
                        "type": "function_call",
                        "name": "click_at",
                        "arguments": {
                            "x": 500,
                            "y": 600,
                            "intent": "Click the Submit button to send the form.",
                        },
                    }
                ],
            }
        ]
    )
    intents_seen: list[str] = []
    agent = SandboxedBrowserAgent(
        enabled=True,
        genai_client=SimpleNamespace(interactions=fake_interactions),
        store=False,
        on_intent=lambda intent, _meta: intents_seen.append(intent),
    )
    page = _FakePage(
        url="https://example.com/contact",
        element_info={"tag": "button", "type": "submit", "text": "Submit Form", "in_form": True},
    )

    result = agent.run_on_page(page=page, goal="Submit contact form")
    assert result.status == "confirm_required"
    assert result.safety_level == SafetyLevel.CONFIRM_REQUIRED.value
    assert result.store_used is False
    assert "Submit" in intents_seen[0]
    assert page.mouse.clicks == []  # Did NOT click before approval


def test_approval_pause_on_new_domain_and_login() -> None:
    fake_nav = _FakeInteractions(
        [
            {
                "id": "int-nav",
                "outputs": [
                    {
                        "type": "function_call",
                        "name": "navigate",
                        "arguments": {
                            "url": "https://other-domain.org/dashboard",
                            "intent": "Open another domain.",
                        },
                    }
                ],
            }
        ]
    )
    agent = SandboxedBrowserAgent(
        enabled=True,
        genai_client=SimpleNamespace(interactions=fake_nav),
        store=False,
    )
    page = _FakePage(url="https://example.com/home")
    res_domain = agent.run_on_page(page=page, goal="Navigate away")
    assert res_domain.status == "confirm_required"
    assert "new domain" in res_domain.message.lower()
    assert page.visited == []

    # Password field login pause
    fake_pw = _FakeInteractions(
        [
            {
                "id": "int-pw",
                "outputs": [
                    {
                        "type": "function_call",
                        "name": "type_text_at",
                        "arguments": {
                            "x": 400,
                            "y": 300,
                            "text": "secret",
                            "intent": "Type password into login form.",
                        },
                    }
                ],
            }
        ]
    )
    agent_pw = SandboxedBrowserAgent(
        enabled=True,
        genai_client=SimpleNamespace(interactions=fake_pw),
        store=False,
    )
    login_page = _FakePage(
        url="https://example.com/account",
        element_info={"tag": "input", "type": "password", "name": "password"},
    )
    res_pw = agent_pw.run_on_page(page=login_page, goal="Log in")
    assert res_pw.status == "confirm_required"
    assert login_page.keyboard.typed == []


def test_strict_step_limit_and_emergency_stop() -> None:
    scroll_actions = [
        {
            "id": f"int-{i}",
            "outputs": [
                {
                    "type": "function_call",
                    "name": "scroll",
                    "arguments": {"direction": "down", "intent": f"Scroll step {i}."},
                }
            ],
        }
        for i in range(15)
    ]
    agent = SandboxedBrowserAgent(
        enabled=True,
        genai_client=SimpleNamespace(interactions=_FakeInteractions(scroll_actions)),
        max_steps=DEFAULT_MAX_STEPS,
    )
    result = agent.run_on_page(page=_FakePage(), goal="Scroll page")
    assert result.status == "step_limit_reached"
    assert result.steps_taken == 10

    # Emergency stop
    flag = EmergencyStopFlag()
    flag.trigger("Stop Browser Agent clicked")
    stopped_agent = SandboxedBrowserAgent(
        enabled=True,
        genai_client=SimpleNamespace(interactions=_FakeInteractions(scroll_actions)),
        stop_flag=flag,
    )
    stopped_res = stopped_agent.run_on_page(page=_FakePage(), goal="Scroll page")
    assert stopped_res.status == "emergency_stopped"
    assert stopped_res.steps_taken == 0
