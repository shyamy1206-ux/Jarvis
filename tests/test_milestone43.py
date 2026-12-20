"""Milestone 43 tests: Safe Physical Robot Bridge (simulator | esp32_mqtt | ros2_mcp)."""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.iot_mqtt import MQTTBridge
from brain.llm import ALL_VOICE_TOOL_SPECS, VoiceLLMAgent
from brain.robot_bridge import (
    HARD_LAB_MODE_MAX_SEC,
    HARD_MAX_DURATION_SEC,
    HARD_MAX_SPEED_PCT,
    ESP32MQTTRobotDriver,
    ROS2MCPRobotDriver,
    RobotBridge,
    RobotDriver,
    RobotEmergencyStopError,
    RobotMotionCommand,
    RobotSafetyError,
    RobotServoCommand,
    RobotStopPacket,
    SimulatorRobotDriver,
    is_emergency_stop_utterance,
)
from brain.server import create_app
from shared.safety import ToolTier


class _RecordingDriver(RobotDriver):
    backend_name = "recording"

    def __init__(self) -> None:
        self.moves: list[RobotMotionCommand] = []
        self.servos: list[RobotServoCommand] = []
        self.stops: list[RobotStopPacket] = []

    async def move(self, command: RobotMotionCommand) -> dict[str, Any]:
        self.moves.append(command)
        return {"ok": True, "command": command.to_dict()}

    async def move_servo(self, command: RobotServoCommand) -> dict[str, Any]:
        self.servos.append(command)
        return {"ok": True, "command": command.to_dict()}

    async def stop(self, packet: RobotStopPacket) -> dict[str, Any]:
        self.stops.append(packet)
        return {"ok": True, "packet": packet.to_dict()}


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _FailIfCalledGemini:
    """Fake Gemini client that tracks calls and fails if LLM queue is hit on E-Stop."""

    def __init__(self, calls_to_return: list[tuple[str, dict[str, Any]]] | None = None) -> None:
        self.call_count = 0
        self._calls_to_return = calls_to_return or []
        self.models = self

    def generate_content(self, **_kwargs: Any) -> Any:
        self.call_count += 1
        fcs = [SimpleNamespace(name=n, args=a) for n, a in self._calls_to_return]
        return SimpleNamespace(function_calls=fcs, text="ok", candidates=[])


def _robot_settings(base: Settings, **overrides: Any) -> Settings:
    data = {
        "jarvis_host": "test",
        "robot_backend": "simulator",
        "robot_max_speed_pct": 50.0,
        "robot_max_duration_sec": 3.0,
        "mqtt_mock": True,
    }
    data.update(overrides)
    return base.model_copy(update=data)


def test_tool_safety_tiers_and_utterance_matching() -> None:
    assert ALL_VOICE_TOOL_SPECS["move_robot"].safety_level == ToolTier.CONFIRM_REQUIRED
    assert ALL_VOICE_TOOL_SPECS["move_servo"].safety_level == ToolTier.CONFIRM_REQUIRED
    assert ALL_VOICE_TOOL_SPECS["robot_emergency_stop"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["get_robot_status"].safety_level == ToolTier.SAFE

    for phrase in (
        "STOP",
        "stop!",
        "THAMB",
        "thamb",
        "RUK",
        "ruk!",
        "थांब",
        "रुक",
        "स्टॉप",
        "jarvis stop",
        "hey jarvis thamb",
        "robot ruk",
        "emergency stop",
        "e-stop",
    ):
        assert is_emergency_stop_utterance(phrase) is True, f"Missed E-Stop trigger: {phrase}"

    for non_estop in (
        "stop recording meeting",
        "stop rotation",
        "stop music",
        "stopwatch start",
        "move forward 1 second",
    ):
        assert is_emergency_stop_utterance(non_estop) is False, f"False positive E-Stop: {non_estop}"


@pytest.mark.asyncio
async def test_speed_duration_and_servo_limits_clamped_and_rejected_before_driver(test_settings: Settings) -> None:
    cfg = _robot_settings(test_settings)
    driver = _RecordingDriver()
    bridge = RobotBridge(cfg, driver=driver)

    # 1. Default clamp mode strictly caps speed <= 50% and duration <= 3.0s BEFORE driver sees command
    res = await bridge.move_robot("forward", speed_pct=95.0, duration_sec=10.0, confirmed=True)
    assert res["ok"] is True
    assert res["clamped"] is True
    assert len(driver.moves) == 1
    sent = driver.moves[0]
    assert sent.speed_pct == HARD_MAX_SPEED_PCT == 50.0
    assert sent.duration_sec == HARD_MAX_DURATION_SEC == 3.0
    assert sent.linear_x <= cfg.robot_max_linear_vel_mps

    # 2. clamp=False hard-rejects over-limit values and driver NEVER receives them
    with pytest.raises(RobotSafetyError):
        await bridge.move_robot("forward", speed_pct=80.0, duration_sec=1.0, confirmed=True, clamp=False)
    with pytest.raises(RobotSafetyError):
        await bridge.move_robot("forward", speed_pct=20.0, duration_sec=5.0, confirmed=True, clamp=False)
    assert len(driver.moves) == 1

    # 3. Invalid direction, negative speed, zero/negative duration, NaN/Inf always rejected
    for bad_args in (
        ("teleport", 20.0, 1.0),
        ("forward", -5.0, 1.0),
        ("forward", 20.0, 0.0),
        ("forward", 20.0, -1.0),
        ("forward", math.nan, 1.0),
        ("forward", 20.0, math.inf),
    ):
        with pytest.raises(RobotSafetyError):
            await bridge.move_robot(*bad_args, confirmed=True)
    assert len(driver.moves) == 1

    # 4. Servo bounds clamped (gripper max 90°, shoulder min 15°) and rejected when clamp=False
    s_hi = await bridge.move_servo("gripper", 170.0, confirmed=True)
    assert s_hi["clamped"] is True
    assert driver.servos[-1].angle_deg == 90.0

    s_lo = await bridge.move_servo("shoulder", 2.0, confirmed=True)
    assert s_lo["clamped"] is True
    assert driver.servos[-1].angle_deg == 15.0

    with pytest.raises(RobotSafetyError):
        await bridge.move_servo("gripper", 120.0, confirmed=True, clamp=False)
    with pytest.raises(RobotSafetyError):
        await bridge.move_servo("nonexistent_joint", 45.0, confirmed=True)

    await bridge.shutdown()


@pytest.mark.asyncio
async def test_auto_stop_timer_fires_and_halts_robot(test_settings: Settings) -> None:
    cfg = _robot_settings(test_settings)
    driver = _RecordingDriver()
    bridge = RobotBridge(cfg, driver=driver)

    res = await bridge.move_robot("forward", speed_pct=30.0, duration_sec=0.08, confirmed=True)
    assert res["auto_stop_scheduled"] is True
    assert bridge.status()["is_moving"] is True

    await asyncio.sleep(0.18)
    assert len(driver.stops) == 1
    assert driver.stops[0].reason == "auto_stop_timer"
    assert driver.stops[0].emergency is False
    assert driver.stops[0].linear_x == 0.0
    assert driver.stops[0].angular_z == 0.0
    assert bridge.status()["is_moving"] is False
    assert bridge.auto_stop_count == 1


@pytest.mark.asyncio
async def test_emergency_stop_bypasses_llm_halts_immediately_and_blocks_until_reset(test_settings: Settings) -> None:
    cfg = _robot_settings(test_settings)
    driver = _RecordingDriver()
    clock = _FakeClock()
    bridge = RobotBridge(cfg, driver=driver, clock=clock)
    fake_gemini = _FailIfCalledGemini()

    agent = VoiceLLMAgent(settings=cfg, genai_client=fake_gemini, robot_bridge=bridge)

    # Enable Live Lab Mode and start a timed move + queue a pending confirmation
    bridge.enable_lab_mode(duration_sec=300.0)
    assert bridge.is_lab_mode_active() is True
    await bridge.move_robot("forward", speed_pct=30.0, duration_sec=2.5)
    agent.confirmations.create_pending(
        session_id="lab",
        tool_name="move_robot",
        arguments={"direction": "forward", "speed_pct": 25, "duration_sec": 1.0},
        target="brain",
        reason="Confirm test",
        spoken_prompt="Confirm?",
        language="en",
    )

    # Trigger E-Stop via Marathi/Hindi/English voice triggers — ZERO LLM calls, ZERO confirmations!
    for trigger in ("THAMB", "RUK", "STOP"):
        bridge.reset_emergency_stop()
        bridge.enable_lab_mode(300.0)
        res = await agent.generate_reply(trigger, session_id="lab")
        assert res.provider == "emergency_stop"
        assert res.llm_ms == 0.0
        assert fake_gemini.call_count == 0
        assert bridge.estop_active is True
        assert bridge.is_lab_mode_active() is False
        assert agent.confirmations.get_pending("lab") is None

    # Verify zero-velocity emergency stop packet was sent immediately to driver
    assert any(pkt.emergency is True and pkt.linear_x == 0.0 and pkt.angular_z == 0.0 for pkt in driver.stops)

    # Subsequent movement and servo commands are strictly BLOCKED until manual reset
    moves_before = len(driver.moves)
    servos_before = len(driver.servos)
    with pytest.raises(RobotEmergencyStopError):
        await bridge.move_robot("forward", speed_pct=20.0, duration_sec=1.0, confirmed=True)
    with pytest.raises(RobotEmergencyStopError):
        await bridge.move_servo("base", 120.0, confirmed=True)
    with pytest.raises(RobotEmergencyStopError):
        bridge.enable_lab_mode(300.0)
    assert len(driver.moves) == moves_before
    assert len(driver.servos) == servos_before

    # Manual reset clears latch (does NOT silently re-enable Lab Mode)
    bridge.reset_emergency_stop(source="test_manual")
    assert bridge.estop_active is False
    assert bridge.is_lab_mode_active() is False
    with pytest.raises(PermissionError):
        await bridge.move_robot("forward", speed_pct=20.0, duration_sec=0.5, confirmed=False)

    # Explicit confirmation succeeds after manual reset
    ok_res = await bridge.move_robot("forward", speed_pct=20.0, duration_sec=0.05, confirmed=True)
    assert ok_res["ok"] is True
    await bridge.shutdown()


@pytest.mark.asyncio
async def test_live_lab_test_mode_requires_confirm_outside_5_min_window(test_settings: Settings) -> None:
    cfg = _robot_settings(test_settings)
    clock = _FakeClock()
    driver = _RecordingDriver()
    bridge = RobotBridge(cfg, driver=driver, clock=clock)

    # Default OFF -> requires confirmation
    with pytest.raises(PermissionError):
        await bridge.move_robot("forward", speed_pct=25.0, duration_sec=1.0, confirmed=False)

    # Even requesting > 300s is hard-capped to 5 minutes (300s)
    snap = bridge.enable_lab_mode(duration_sec=9999.0)
    assert snap["lab_mode_active"] is True
    assert snap["lab_mode_remaining_sec"] == HARD_LAB_MODE_MAX_SEC == 300.0

    # Moves allowed without per-command confirmation while active
    res = await bridge.move_robot("left", speed_pct=25.0, duration_sec=0.05, confirmed=False)
    assert res["ok"] is True

    # After 5 minutes expire, confirmation is required again
    clock.advance(301.0)
    assert bridge.is_lab_mode_active() is False
    with pytest.raises(PermissionError):
        await bridge.move_robot("forward", speed_pct=25.0, duration_sec=0.5, confirmed=False)

    # VoiceLLMAgent asks for CONFIRM_REQUIRED when lab mode is off
    fake_gemini = _FailIfCalledGemini([("move_robot", {"direction": "forward", "speed_pct": 25, "duration_sec": 1.0})])
    agent = VoiceLLMAgent(settings=cfg, genai_client=fake_gemini, robot_bridge=bridge)
    turn = await agent.generate_reply("move rover forward", session_id="s1")
    assert turn.confirmation_required is True
    assert turn.pending_confirmation is not None
    assert turn.pending_confirmation["tool_name"] == "move_robot"

    await bridge.shutdown()


@pytest.mark.asyncio
async def test_simulator_updates_virtual_coordinates_and_joints_for_3d_hud(test_settings: Settings) -> None:
    cfg = _robot_settings(test_settings, robot_backend="simulator")
    bridge = RobotBridge(cfg)
    assert isinstance(bridge.driver, SimulatorRobotDriver)

    # Starts at origin (0, 0, 0°)
    tel0 = bridge.status()["telemetry"]
    assert tel0["pose"] == {"x": 0.0, "y": 0.0, "heading_deg": 0.0}

    # Move forward at 50% (0.5 m/s) for 2.0s -> x = +1.0m, y = 0.0m, heading = 0°
    await bridge.move_robot("forward", speed_pct=50.0, duration_sec=2.0, confirmed=True)
    pose1 = bridge.status()["telemetry"]["pose"]
    assert pose1["x"] == pytest.approx(1.0, abs=0.01)
    assert pose1["y"] == pytest.approx(0.0, abs=0.01)
    assert pose1["heading_deg"] == pytest.approx(0.0, abs=0.5)

    # Turn left (counter-clockwise) at 50% (1.0 rad/s) for 1.5708s -> heading ~90°
    await bridge.move_robot("left", speed_pct=50.0, duration_sec=math.pi / 2.0, confirmed=True)
    pose2 = bridge.status()["telemetry"]["pose"]
    assert pose2["heading_deg"] == pytest.approx(90.0, abs=1.0)

    # Move forward again along heading 90° -> +y increases cleanly
    await bridge.move_robot("forward", speed_pct=50.0, duration_sec=1.0, confirmed=True)
    pose3 = bridge.status()["telemetry"]["pose"]
    assert pose3["y"] > 0.45
    assert len(bridge.status()["telemetry"]["trail"]) == 4

    # Servo update reflected cleanly
    await bridge.move_servo("elbow", 135.0, confirmed=True)
    assert bridge.status()["telemetry"]["joints"]["elbow"] == 135.0

    # E-Stop records zero velocity and preserves pose
    await bridge.EMERGENCY_STOP(reason="hud test", source="test")
    assert bridge.status()["telemetry"]["velocity"] == {"linear_x": 0.0, "linear_y": 0.0, "angular_z": 0.0}
    await bridge.shutdown()


@pytest.mark.asyncio
async def test_esp32_mqtt_and_ros2_mcp_backends(test_settings: Settings) -> None:
    # 1. ESP32 MQTT backend (Milestone 20 MQTTBridge)
    cfg_mqtt = _robot_settings(test_settings, robot_backend="esp32_mqtt", mqtt_mock=True)
    mqtt = MQTTBridge(cfg_mqtt)
    bridge_mqtt = RobotBridge(cfg_mqtt, mqtt_bridge=mqtt)
    assert isinstance(bridge_mqtt.driver, ESP32MQTTRobotDriver)

    await bridge_mqtt.move_robot("forward", speed_pct=90.0, duration_sec=9.0, confirmed=True)
    assert len(mqtt.published_messages) == 1
    cmd_pkt = json.loads(mqtt.published_messages[0]["payload"])
    assert mqtt.published_messages[0]["topic"] == "jarvis/robot/cmd"
    assert cmd_pkt["t"] == "move"
    assert cmd_pkt["s"] == 50.0  # clamped before publish!
    assert cmd_pkt["dur"] == 3.0

    await bridge_mqtt.move_servo("gripper", 140.0, confirmed=True)
    servo_pkt = json.loads(mqtt.published_messages[1]["payload"])
    assert mqtt.published_messages[1]["topic"] == "jarvis/robot/servo"
    assert servo_pkt["a"] == 90.0  # clamped!

    await bridge_mqtt.EMERGENCY_STOP(reason="test mqtt estop", source="test")
    estop_topics = [m["topic"] for m in mqtt.published_messages[-2:]]
    assert "jarvis/robot/cmd" in estop_topics
    assert "jarvis/robot/estop" in estop_topics
    estop_pkt = json.loads(mqtt.published_messages[-1]["payload"])
    assert estop_pkt["vx"] == 0.0 and estop_pkt["vy"] == 0.0 and estop_pkt["wz"] == 0.0
    assert estop_pkt["emg"] is True
    await bridge_mqtt.shutdown()

    # 2. ROS 2 MCP backend via FastMCP in-memory server
    fastmcp = pytest.importorskip("fastmcp")
    ros_calls: list[dict[str, Any]] = []
    mcp_server = fastmcp.FastMCP("ros2_test_node")

    @mcp_server.tool()
    def publish_twist(topic: str, msg_type: str, duration_sec: float, twist: dict[str, Any]) -> dict[str, Any]:
        ros_calls.append({"tool": "publish_twist", "topic": topic, "msg_type": msg_type, "duration_sec": duration_sec, "twist": twist})
        return {"published": True, "topic": topic}

    @mcp_server.tool()
    def emergency_stop(topic: str, msg_type: str, duration_sec: float, twist: dict[str, Any], emergency: bool, reason: str) -> dict[str, Any]:
        ros_calls.append({"tool": "emergency_stop", "topic": topic, "twist": twist, "emergency": emergency, "reason": reason})
        return {"stopped": True}

    cfg_ros = _robot_settings(test_settings, robot_backend="ros2_mcp")
    bridge_ros = RobotBridge(cfg_ros, ros2_mcp_target=mcp_server)
    assert isinstance(bridge_ros.driver, ROS2MCPRobotDriver)

    await bridge_ros.move_robot("forward", speed_pct=100.0, duration_sec=8.0, confirmed=True)
    assert ros_calls[-1]["tool"] == "publish_twist"
    assert ros_calls[-1]["topic"] == "/cmd_vel"
    assert ros_calls[-1]["msg_type"] == "geometry_msgs/Twist"
    assert ros_calls[-1]["duration_sec"] == 3.0
    assert ros_calls[-1]["twist"]["linear"]["x"] == pytest.approx(0.5, abs=0.01)

    await bridge_ros.EMERGENCY_STOP(reason="ros estop test", source="test")
    assert ros_calls[-1]["tool"] == "emergency_stop"
    assert ros_calls[-1]["emergency"] is True
    assert ros_calls[-1]["twist"]["linear"] == {"x": 0.0, "y": 0.0, "z": 0.0}
    assert ros_calls[-1]["twist"]["angular"] == {"x": 0.0, "y": 0.0, "z": 0.0}
    await bridge_ros.shutdown()


def test_server_endpoints_dashboard_hud3d_and_android_estop(test_settings: Settings) -> None:
    cfg = _robot_settings(test_settings)
    app = create_app(settings=cfg)

    with TestClient(app) as client:
        # Unconfirmed move outside Lab Mode -> 403
        denied = client.post("/api/robot/move", json={"direction": "forward", "speed_pct": 25, "duration_sec": 0.5})
        assert denied.status_code == 403

        # Enable 5-minute Lab Mode -> move works without confirmed=True
        lab = client.post("/api/robot/lab-mode", json={"enabled": True, "duration_sec": 300})
        assert lab.status_code == 200
        assert lab.json()["lab_mode_active"] is True

        moved = client.post("/api/robot/move", json={"direction": "forward", "speed_pct": 80, "duration_sec": 9})
        assert moved.status_code == 200
        body = moved.json()
        assert body["clamped"] is True
        assert body["command"]["speed_pct"] == 50.0
        assert body["command"]["duration_sec"] == 3.0

        # Zero-confirmation E-Stop endpoint locks motion (423 Locked)
        estop = client.post("/api/robot/emergency-stop", json={"reason": "spacebar", "source": "dashboard"})
        assert estop.status_code == 200
        assert estop.json()["estop_active"] is True

        blocked = client.post("/api/robot/move", json={"direction": "forward", "speed_pct": 10, "duration_sec": 0.5, "confirmed": True})
        assert blocked.status_code == 423

        # Manual reset unlocks
        reset = client.post("/api/robot/reset")
        assert reset.status_code == 200
        assert reset.json()["estop_active"] is False

        # Dashboard HTML & JS expose Lab Mode, E-Stop, Spacebar listener
        dash = client.get("/dashboard")
        assert dash.status_code == 200
        assert "Physical Robot Bridge" in dash.text
        assert "robotEstopBtn" in dash.text
        assert "robotLabModeBtn" in dash.text

        dash_js = client.get("/dashboard/static/app.js")
        assert dash_js.status_code == 200
        assert "/api/robot/emergency-stop" in dash_js.text
        assert "dashboard_spacebar" in dash_js.text

        # Milestone 36 3D HUD animates virtual rover & supports Spacebar E-Stop
        hud = client.get("/dashboard/hud3d")
        assert hud.status_code == 200
        assert "hudRobotEstopBtn" in hud.text
        hud_js = client.get("/dashboard/static/hud3d/scene.js")
        assert hud_js.status_code == 200
        assert "buildRobotNode" in hud_js.text
        assert "hud3d_spacebar" in hud_js.text

        # WebSocket receives robot_state and handles inbound robot_emergency_stop
        with client.websocket_connect("/ws/dashboard") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"
            ws.send_json({"type": "robot_emergency_stop", "reason": "ws estop"})
            seen_types: set[str] = set()
            for _ in range(3):
                evt = ws.receive_json()
                seen_types.add(evt["type"])
                if "robot_estop" in seen_types:
                    break
            assert "robot_estop" in seen_types
        assert client.get("/api/robot/status").json()["estop_active"] is True

    # Android red EMERGENCY STOP button exists with zero confirmation dialog
    root = Path(__file__).resolve().parent.parent / "android_agent"
    layout = (root / "app/src/main/res/layout/activity_main.xml").read_text(encoding="utf-8")
    assert "emergencyStopButton" in layout
    assert "#DC2626" in layout
    assert "EMERGENCY STOP" in layout

    main_kt = (root / "app/src/main/java/com/jarvis/agent/MainActivity.kt").read_text(encoding="utf-8")
    assert "triggerRobotEmergencyStop" in main_kt
    assert "/api/robot/emergency-stop" in main_kt
