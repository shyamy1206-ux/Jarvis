"""Milestone 43: Safe Physical Robot Bridge (simulator | esp32_mqtt | ros2_mcp).

Enforces non-negotiable physical safety limits in code BEFORE any command reaches
a robot driver, auto-stops after every timed move, requires confirmation unless
the timed 5-minute Live Lab Test Mode is enabled, and provides a zero-confirmation
highest-priority EMERGENCY_STOP() trigger that latches until manually reset.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from brain.config import Settings, get_settings
from brain.iot_mqtt import MQTTBridge

logger = logging.getLogger(__name__)

# Non-negotiable hard physical safety ceilings (cannot be raised via .env or LLM args).
HARD_MAX_SPEED_PCT = 50.0
HARD_MAX_DURATION_SEC = 3.0
HARD_LAB_MODE_MAX_SEC = 300.0  # 5 minutes

VALID_BACKENDS: frozenset[str] = frozenset({"simulator", "esp32_mqtt", "ros2_mcp"})

DIRECTION_ALIASES: dict[str, str] = {
    "forward": "forward",
    "fwd": "forward",
    "ahead": "forward",
    "front": "forward",
    "backward": "backward",
    "back": "backward",
    "reverse": "backward",
    "rev": "backward",
    "left": "left",
    "turn_left": "left",
    "rotate_left": "left",
    "spin_left": "left",
    "right": "right",
    "turn_right": "right",
    "rotate_right": "right",
    "spin_right": "right",
    "strafe_left": "strafe_left",
    "strafe_right": "strafe_right",
    "stop": "stop",
    "halt": "stop",
    "brake": "stop",
}

DEFAULT_SERVO_LIMITS: dict[str, tuple[float, float]] = {
    "base": (0.0, 180.0),
    "shoulder": (15.0, 165.0),
    "elbow": (10.0, 170.0),
    "wrist": (0.0, 180.0),
    "gripper": (0.0, 90.0),
    "pan": (0.0, 180.0),
    "tilt": (30.0, 150.0),
}

# Exact emergency-stop tokens across EN / Hinglish / Minglish / Devanagari.
_ESTOP_EXACT_PHRASES: frozenset[str] = frozenset(
    {
        "stop",
        "thamb",
        "ruk",
        "halt",
        "freeze",
        "estop",
        "e stop",
        "emergency stop",
        "थांब",
        "रुक",
        "रुको",
        "स्टॉप",
    }
)

_ESTOP_PREFIX_RE = re.compile(
    r"^(?:(?:hey|ok|okay)\s+)?jarvis\s+(stop|thamb|ruk|halt|freeze|estop|e stop|emergency stop|थांब|रुक|रुको|स्टॉप)$",
    re.IGNORECASE,
)
_ESTOP_ROBOT_RE = re.compile(
    r"^(?:(robot|rover|arm|bot)\s+(stop|thamb|ruk|halt|थांब|रुक|रुको|स्टॉप)|(stop|thamb|ruk|halt|थांब|रुक|रुको|स्टॉप)\s+(robot|rover|arm|bot|now|immediately|please|kar|kara))$",
    re.IGNORECASE,
)


def is_emergency_stop_utterance(text: str) -> bool:
    """Return True for zero-confirmation voice E-Stop triggers (STOP / THAMB / RUK).

    Designed to catch urgent stops immediately while avoiding false positives on
    unrelated commands like 'stop recording meeting' or 'stop rotation'.
    """
    cleaned = re.sub(r"[^\w\u0900-\u097F\s-]", " ", (text or "").strip().lower())
    cleaned = cleaned.replace("-", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return False
    if "emergency stop" in cleaned or cleaned == "estop" or " estop " in f" {cleaned} ":
        return True
    if cleaned in _ESTOP_EXACT_PHRASES:
        return True
    if _ESTOP_PREFIX_RE.match(cleaned):
        return True
    if _ESTOP_ROBOT_RE.match(cleaned):
        return True
    return False


class RobotSafetyError(ValueError):
    """Raised when a robot command violates safety validation or un-clamped limits."""


class RobotEmergencyStopError(RuntimeError):
    """Raised when a movement command is blocked because EMERGENCY_STOP is latched."""


@dataclass
class RobotPose:
    """Virtual or estimated rover pose in meters and degrees."""

    x: float = 0.0
    y: float = 0.0
    heading_deg: float = 0.0

    def to_dict(self) -> dict[str, float]:
        return {
            "x": round(self.x, 4),
            "y": round(self.y, 4),
            "heading_deg": round(self.heading_deg, 2),
        }


@dataclass
class RobotMotionCommand:
    """Sanitized, limit-enforced motion command passed to a RobotDriver."""

    direction: str
    speed_pct: float
    duration_sec: float
    linear_x: float
    linear_y: float
    angular_z: float
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "speed_pct": round(self.speed_pct, 2),
            "duration_sec": round(self.duration_sec, 3),
            "linear_x": round(self.linear_x, 4),
            "linear_y": round(self.linear_y, 4),
            "angular_z": round(self.angular_z, 4),
            "timestamp": self.timestamp,
        }


@dataclass
class RobotServoCommand:
    """Sanitized, bound-enforced servo command passed to a RobotDriver."""

    joint_name: str
    angle_deg: float
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "joint_name": self.joint_name,
            "angle_deg": round(self.angle_deg, 2),
            "timestamp": self.timestamp,
        }


@dataclass
class RobotStopPacket:
    """Zero-velocity stop packet sent immediately on stop, auto-stop, or E-Stop."""

    linear_x: float = 0.0
    linear_y: float = 0.0
    angular_z: float = 0.0
    speed_pct: float = 0.0
    emergency: bool = False
    reason: str = "stop"
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "linear_x": 0.0,
            "linear_y": 0.0,
            "angular_z": 0.0,
            "speed_pct": 0.0,
            "emergency": bool(self.emergency),
            "reason": self.reason,
            "timestamp": self.timestamp,
        }


class RobotDriver(ABC):
    """Abstract pluggable hardware/simulator driver backend."""

    backend_name: str = "abstract"

    @abstractmethod
    async def move(self, command: RobotMotionCommand) -> dict[str, Any]:
        """Execute a pre-validated, limit-enforced motion command."""

    @abstractmethod
    async def move_servo(self, command: RobotServoCommand) -> dict[str, Any]:
        """Execute a pre-validated, bound-enforced servo joint command."""

    @abstractmethod
    async def stop(self, packet: RobotStopPacket) -> dict[str, Any]:
        """Immediately halt all motion with a zero-velocity stop packet."""

    def telemetry(self) -> dict[str, Any]:
        """Optional backend-specific telemetry snapshot."""
        return {}


class SimulatorRobotDriver(RobotDriver):
    """Virtual rover & arm driver that tracks (x, y, heading) and joints for the 3D HUD."""

    backend_name = "simulator"

    def __init__(self, *, initial_joints: dict[str, float] | None = None) -> None:
        self.pose = RobotPose(x=0.0, y=0.0, heading_deg=0.0)
        self.joints: dict[str, float] = {
            "base": 90.0,
            "shoulder": 90.0,
            "elbow": 90.0,
            "wrist": 90.0,
            "gripper": 45.0,
            "pan": 90.0,
            "tilt": 90.0,
            **(initial_joints or {}),
        }
        self.velocity: dict[str, float] = {"linear_x": 0.0, "linear_y": 0.0, "angular_z": 0.0}
        self.trail: deque[dict[str, float]] = deque(maxlen=60)
        self.trail.append(self.pose.to_dict())
        self.command_log: deque[dict[str, Any]] = deque(maxlen=100)
        self.stop_packets: list[dict[str, Any]] = []
        self.last_motion_start_pose: dict[str, float] = self.pose.to_dict()
        self.last_motion_duration_sec: float = 0.0

    async def move(self, command: RobotMotionCommand) -> dict[str, Any]:
        start_pose = self.pose.to_dict()
        self.last_motion_start_pose = start_pose
        self.last_motion_duration_sec = command.duration_sec

        self.velocity = {
            "linear_x": command.linear_x,
            "linear_y": command.linear_y,
            "angular_z": command.angular_z,
        }

        # Update virtual pose cleanly using differential/omni kinematics.
        dt = command.duration_sec
        d_heading_deg = math.degrees(command.angular_z * dt)
        mid_rad = math.radians(self.pose.heading_deg + d_heading_deg * 0.5)
        dx_body = command.linear_x * dt
        dy_body = command.linear_y * dt

        self.pose.x += dx_body * math.cos(mid_rad) - dy_body * math.sin(mid_rad)
        self.pose.y += dx_body * math.sin(mid_rad) + dy_body * math.cos(mid_rad)
        self.pose.heading_deg = (self.pose.heading_deg + d_heading_deg) % 360.0

        end_pose = self.pose.to_dict()
        self.trail.append(end_pose)
        entry = {
            "kind": "move",
            "command": command.to_dict(),
            "start_pose": start_pose,
            "pose": end_pose,
        }
        self.command_log.append(entry)
        logger.info(
            "[RobotSim] move %s speed=%.1f%% dur=%.2fs -> (x=%.3f, y=%.3f, h=%.1f°)",
            command.direction,
            command.speed_pct,
            command.duration_sec,
            self.pose.x,
            self.pose.y,
            self.pose.heading_deg,
        )
        return {
            "backend": self.backend_name,
            "simulated": True,
            "start_pose": start_pose,
            "pose": end_pose,
            "duration_sec": command.duration_sec,
        }

    async def move_servo(self, command: RobotServoCommand) -> dict[str, Any]:
        prev = self.joints.get(command.joint_name, 90.0)
        self.joints[command.joint_name] = command.angle_deg
        entry = {
            "kind": "servo",
            "joint_name": command.joint_name,
            "previous_angle_deg": prev,
            "angle_deg": command.angle_deg,
            "timestamp": command.timestamp,
        }
        self.command_log.append(entry)
        logger.info(
            "[RobotSim] servo %s: %.1f° -> %.1f°",
            command.joint_name,
            prev,
            command.angle_deg,
        )
        return {
            "backend": self.backend_name,
            "simulated": True,
            "joint_name": command.joint_name,
            "previous_angle_deg": prev,
            "angle_deg": command.angle_deg,
            "joints": dict(self.joints),
        }

    async def stop(self, packet: RobotStopPacket) -> dict[str, Any]:
        self.velocity = {"linear_x": 0.0, "linear_y": 0.0, "angular_z": 0.0}
        self.last_motion_duration_sec = 0.0
        pkt = packet.to_dict()
        self.stop_packets.append(pkt)
        self.command_log.append({"kind": "estop" if packet.emergency else "stop", "packet": pkt})
        logger.info(
            "[RobotSim] %s reason=%s pose=(x=%.3f, y=%.3f, h=%.1f°)",
            "EMERGENCY STOP" if packet.emergency else "STOP",
            packet.reason,
            self.pose.x,
            self.pose.y,
            self.pose.heading_deg,
        )
        return {
            "backend": self.backend_name,
            "simulated": True,
            "stopped": True,
            "emergency": packet.emergency,
            "packet": pkt,
            "pose": self.pose.to_dict(),
        }

    def telemetry(self) -> dict[str, Any]:
        return {
            "pose": self.pose.to_dict(),
            "start_pose": dict(self.last_motion_start_pose),
            "motion_duration_sec": round(self.last_motion_duration_sec, 3),
            "velocity": dict(self.velocity),
            "joints": {k: round(v, 2) for k, v in self.joints.items()},
            "trail": list(self.trail),
        }


class ESP32MQTTRobotDriver(RobotDriver):
    """Sends compact JSON motion/servo/E-Stop packets over the Milestone 20 MQTTBridge."""

    backend_name = "esp32_mqtt"

    def __init__(
        self,
        mqtt_bridge: MQTTBridge,
        *,
        topic_cmd: str = "jarvis/robot/cmd",
        topic_servo: str = "jarvis/robot/servo",
        topic_estop: str = "jarvis/robot/estop",
    ) -> None:
        self.mqtt = mqtt_bridge
        self.topic_cmd = (topic_cmd or "jarvis/robot/cmd").strip()
        self.topic_servo = (topic_servo or "jarvis/robot/servo").strip()
        self.topic_estop = (topic_estop or "jarvis/robot/estop").strip()
        self.sent_packets: list[dict[str, Any]] = []

    async def _publish_json(self, topic: str, payload_obj: dict[str, Any]) -> dict[str, Any]:
        encoded = json.dumps(payload_obj, separators=(",", ":"))
        res = await self.mqtt.publish_device_command(topic, encoded, confirmed=True)
        self.sent_packets.append({"topic": topic, "payload": payload_obj, "raw": encoded})
        return res

    async def move(self, command: RobotMotionCommand) -> dict[str, Any]:
        packet = {
            "t": "move",
            "d": command.direction,
            "s": round(command.speed_pct, 1),
            "dur": round(command.duration_sec, 2),
            "vx": round(command.linear_x, 3),
            "vy": round(command.linear_y, 3),
            "wz": round(command.angular_z, 3),
            "ts": round(command.timestamp, 3),
        }
        res = await self._publish_json(self.topic_cmd, packet)
        return {
            "backend": self.backend_name,
            "topic": self.topic_cmd,
            "packet": packet,
            "mock": bool(res.get("mock", self.mqtt.mock_mode)),
        }

    async def move_servo(self, command: RobotServoCommand) -> dict[str, Any]:
        packet = {
            "t": "servo",
            "j": command.joint_name,
            "a": round(command.angle_deg, 1),
            "ts": round(command.timestamp, 3),
        }
        res = await self._publish_json(self.topic_servo, packet)
        return {
            "backend": self.backend_name,
            "topic": self.topic_servo,
            "packet": packet,
            "mock": bool(res.get("mock", self.mqtt.mock_mode)),
        }

    async def stop(self, packet: RobotStopPacket) -> dict[str, Any]:
        payload = {
            "t": "estop" if packet.emergency else "stop",
            "vx": 0.0,
            "vy": 0.0,
            "wz": 0.0,
            "s": 0.0,
            "dur": 0.0,
            "emg": bool(packet.emergency),
            "r": packet.reason[:64],
            "ts": round(packet.timestamp, 3),
        }
        # Always send zero-velocity stop packet on cmd topic, and also estop topic for emergencies.
        res_cmd = await self._publish_json(self.topic_cmd, payload)
        topics = [self.topic_cmd]
        if packet.emergency and self.topic_estop != self.topic_cmd:
            await self._publish_json(self.topic_estop, payload)
            topics.append(self.topic_estop)
        return {
            "backend": self.backend_name,
            "topics": topics,
            "packet": payload,
            "stopped": True,
            "emergency": bool(packet.emergency),
            "mock": bool(res_cmd.get("mock", self.mqtt.mock_mode)),
        }

    def telemetry(self) -> dict[str, Any]:
        return {
            "topic_cmd": self.topic_cmd,
            "topic_servo": self.topic_servo,
            "topic_estop": self.topic_estop,
            "mqtt_mock": self.mqtt.mock_mode,
            "packets_sent": len(self.sent_packets),
        }


class ROS2MCPRobotDriver(RobotDriver):
    """Connects via FastMCP Client to a ROS 2 MCP node publishing geometry_msgs/Twist to /cmd_vel."""

    backend_name = "ros2_mcp"

    def __init__(
        self,
        *,
        mcp_target: Any | None = None,
        url: str = "",
        command: str = "",
        args: list[str] | None = None,
        cmd_vel_topic: str = "/cmd_vel",
        tool_twist: str = "publish_twist",
        tool_servo: str = "move_servo",
        tool_stop: str = "emergency_stop",
    ) -> None:
        self._mcp_target = mcp_target
        self.url = (url or "").strip()
        self.command = (command or "").strip()
        self.args = list(args or [])
        self.cmd_vel_topic = (cmd_vel_topic or "/cmd_vel").strip()
        self.tool_twist = (tool_twist or "publish_twist").strip()
        self.tool_servo = (tool_servo or "move_servo").strip()
        self.tool_stop = (tool_stop or "emergency_stop").strip()
        self.call_history: list[dict[str, Any]] = []

    def _resolve_target(self) -> Any:
        if self._mcp_target is not None:
            return self._mcp_target
        if self.url:
            return self.url
        if self.command:
            return {
                "mcpServers": {
                    "ros2": {
                        "command": self.command,
                        "args": self.args,
                    }
                }
            }
        raise RuntimeError(
            "ROS 2 MCP backend is not configured. Set ROBOT_ROS2_MCP_URL or ROBOT_ROS2_MCP_COMMAND in .env."
        )

    async def _call_mcp(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        try:
            from fastmcp import Client
        except ImportError as exc:
            raise RuntimeError("fastmcp is not installed. Run: pip install fastmcp") from exc

        target = self._resolve_target()
        async with Client(target) as client:
            result = await client.call_tool(tool_name, arguments)

        data = getattr(result, "data", None)
        if data is None:
            content = getattr(result, "content", None)
            data = [getattr(c, "text", str(c)) for c in content] if content else str(result)
        self.call_history.append({"tool": tool_name, "arguments": arguments, "output": data})
        return data

    def _build_twist_payload(
        self,
        *,
        linear_x: float,
        linear_y: float,
        angular_z: float,
        duration_sec: float,
    ) -> dict[str, Any]:
        return {
            "topic": self.cmd_vel_topic,
            "msg_type": "geometry_msgs/Twist",
            "duration_sec": round(duration_sec, 3),
            "twist": {
                "linear": {"x": round(linear_x, 4), "y": round(linear_y, 4), "z": 0.0},
                "angular": {"x": 0.0, "y": 0.0, "z": round(angular_z, 4)},
            },
        }

    async def move(self, command: RobotMotionCommand) -> dict[str, Any]:
        payload = self._build_twist_payload(
            linear_x=command.linear_x,
            linear_y=command.linear_y,
            angular_z=command.angular_z,
            duration_sec=command.duration_sec,
        )
        output = await self._call_mcp(self.tool_twist, payload)
        return {
            "backend": self.backend_name,
            "tool": self.tool_twist,
            "topic": self.cmd_vel_topic,
            "payload": payload,
            "output": output,
        }

    async def move_servo(self, command: RobotServoCommand) -> dict[str, Any]:
        payload = {
            "joint_name": command.joint_name,
            "angle_deg": round(command.angle_deg, 2),
        }
        output = await self._call_mcp(self.tool_servo, payload)
        return {
            "backend": self.backend_name,
            "tool": self.tool_servo,
            "payload": payload,
            "output": output,
        }

    async def stop(self, packet: RobotStopPacket) -> dict[str, Any]:
        twist_zero = self._build_twist_payload(
            linear_x=0.0,
            linear_y=0.0,
            angular_z=0.0,
            duration_sec=0.0,
        )
        stop_args = {
            **twist_zero,
            "emergency": bool(packet.emergency),
            "reason": packet.reason,
        }
        try:
            output = await self._call_mcp(self.tool_stop, stop_args)
            used_tool = self.tool_stop
        except Exception as exc:  # noqa: BLE001
            # Fallback to zero-velocity Twist publish if dedicated stop tool isn't exposed.
            logger.warning("ROS2 MCP stop tool '%s' failed (%s); falling back to zero Twist.", self.tool_stop, exc)
            output = await self._call_mcp(self.tool_twist, twist_zero)
            used_tool = self.tool_twist
        return {
            "backend": self.backend_name,
            "tool": used_tool,
            "topic": self.cmd_vel_topic,
            "stopped": True,
            "emergency": bool(packet.emergency),
            "payload": stop_args,
            "output": output,
        }

    def telemetry(self) -> dict[str, Any]:
        return {
            "cmd_vel_topic": self.cmd_vel_topic,
            "configured": bool(self._mcp_target is not None or self.url or self.command),
            "calls_made": len(self.call_history),
        }


def _parse_mcp_args(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
        except ValueError:
            pass
    return [part for part in text.split() if part]


def create_robot_driver(
    settings: Settings,
    *,
    mqtt_bridge: MQTTBridge | None = None,
    ros2_mcp_target: Any | None = None,
) -> RobotDriver:
    """Instantiate the configured RobotDriver from ROBOT_BACKEND."""
    backend = (settings.robot_backend or "simulator").strip().lower()
    if backend not in VALID_BACKENDS:
        raise ValueError(
            f"Unsupported ROBOT_BACKEND '{settings.robot_backend}'. "
            f"Choose one of: {', '.join(sorted(VALID_BACKENDS))}."
        )
    if backend == "simulator":
        return SimulatorRobotDriver()
    if backend == "esp32_mqtt":
        bridge = mqtt_bridge or MQTTBridge(settings)
        return ESP32MQTTRobotDriver(
            bridge,
            topic_cmd=settings.robot_mqtt_topic_cmd,
            topic_servo=settings.robot_mqtt_topic_servo,
            topic_estop=settings.robot_mqtt_topic_estop,
        )
    return ROS2MCPRobotDriver(
        mcp_target=ros2_mcp_target,
        url=settings.robot_ros2_mcp_url,
        command=settings.robot_ros2_mcp_command,
        args=_parse_mcp_args(settings.robot_ros2_mcp_args),
        cmd_vel_topic=settings.robot_ros2_cmd_vel_topic,
        tool_twist=settings.robot_ros2_mcp_tool_twist,
        tool_servo=settings.robot_ros2_mcp_tool_servo,
        tool_stop=settings.robot_ros2_mcp_tool_stop,
    )


class RobotBridge:
    """Safety-enforcing bridge orchestrating robot movement, servos, lab mode, and E-Stop."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        driver: RobotDriver | None = None,
        mqtt_bridge: MQTTBridge | None = None,
        ros2_mcp_target: Any | None = None,
        servo_limits: dict[str, tuple[float, float]] | None = None,
        on_state_change: Callable[[str, dict[str, Any]], Any] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.driver: RobotDriver = driver or create_robot_driver(
            self.settings,
            mqtt_bridge=mqtt_bridge,
            ros2_mcp_target=ros2_mcp_target,
        )
        self.backend_name = self.driver.backend_name

        # Double-clamp ceilings so neither .env nor callers can ever exceed physical safety caps.
        self.max_speed_pct = min(max(0.0, float(self.settings.robot_max_speed_pct)), HARD_MAX_SPEED_PCT)
        self.max_duration_sec = min(max(0.05, float(self.settings.robot_max_duration_sec)), HARD_MAX_DURATION_SEC)
        self.max_linear_vel_mps = float(self.settings.robot_max_linear_vel_mps)
        self.max_angular_vel_rps = float(self.settings.robot_max_angular_vel_rps)
        self.lab_mode_default_duration_sec = min(
            max(10.0, float(self.settings.robot_lab_mode_duration_sec)),
            HARD_LAB_MODE_MAX_SEC,
        )

        self.servo_limits: dict[str, tuple[float, float]] = {
            k.strip().lower(): (float(lo), float(hi))
            for k, (lo, hi) in (servo_limits or DEFAULT_SERVO_LIMITS).items()
        }
        self._on_state_change = on_state_change
        self._clock = clock or time.monotonic

        # Emergency stop latch state (default clear, latches until manual reset)
        self._estop_active: bool = False
        self._estop_reason: str = ""
        self._estop_source: str = ""
        self._estop_at: float | None = None

        # Timed 5-minute Live Lab Test Mode (default OFF)
        self._lab_mode_expires_mono: float | None = None

        # Active motion tracking + auto-stop timer
        self._is_moving: bool = False
        self._active_direction: str = "idle"
        self._active_speed_pct: float = 0.0
        self._auto_stop_at_epoch: float | None = None
        self._auto_stop_task: asyncio.Task[None] | None = None
        self._move_seq: int = 0
        self.auto_stop_count: int = 0
        self.recent_events: deque[dict[str, Any]] = deque(maxlen=25)

    # ---------------- Event Broadcast Helper ----------------

    def _emit_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._on_state_change is None:
            return
        try:
            res = self._on_state_change(event_type, payload)
            if asyncio.iscoroutine(res):
                try:
                    asyncio.get_running_loop().create_task(res)
                except RuntimeError:
                    res.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("RobotBridge state callback failed: %s", exc)

    # ---------------- Live Lab Test Mode (5-minute auto-expiry) ----------------

    def is_lab_mode_active(self) -> bool:
        if self._estop_active:
            self._lab_mode_expires_mono = None
            return False
        if self._lab_mode_expires_mono is None:
            return False
        if self._clock() >= self._lab_mode_expires_mono:
            self._lab_mode_expires_mono = None
            return False
        return True

    def lab_mode_remaining_sec(self) -> float:
        if not self.is_lab_mode_active() or self._lab_mode_expires_mono is None:
            return 0.0
        return max(0.0, round(self._lab_mode_expires_mono - self._clock(), 1))

    def enable_lab_mode(self, duration_sec: float | None = None) -> dict[str, Any]:
        """Enable timed Live Lab Test Mode (hard-capped at 5 minutes / 300s)."""
        if self._estop_active:
            raise RobotEmergencyStopError(
                "Cannot enable Live Lab Test Mode while EMERGENCY_STOP is active. Reset E-Stop first."
            )
        requested = self.lab_mode_default_duration_sec if duration_sec is None else float(duration_sec)
        if not math.isfinite(requested) or requested <= 0:
            raise RobotSafetyError("Lab mode duration must be a positive finite number.")
        applied = min(requested, HARD_LAB_MODE_MAX_SEC)
        self._lab_mode_expires_mono = self._clock() + applied
        snap = self.status()
        self._emit_event("robot_state", snap)
        return snap

    def disable_lab_mode(self) -> dict[str, Any]:
        self._lab_mode_expires_mono = None
        snap = self.status()
        self._emit_event("robot_state", snap)
        return snap

    # ---------------- Validation & Safety Clamping ----------------

    def _validate_and_build_motion(
        self,
        direction: str,
        speed_pct: float,
        duration_sec: float,
        *,
        clamp: bool = True,
    ) -> tuple[RobotMotionCommand, bool, list[str]]:
        norm_dir = DIRECTION_ALIASES.get(str(direction or "").strip().lower())
        if not norm_dir:
            valid = ", ".join(sorted({"forward", "backward", "left", "right", "strafe_left", "strafe_right", "stop"}))
            raise RobotSafetyError(f"Invalid direction '{direction}'. Allowed: {valid}.")

        try:
            req_speed = float(speed_pct)
            req_dur = float(duration_sec)
        except (TypeError, ValueError) as exc:
            raise RobotSafetyError("speed_pct and duration_sec must be numeric.") from exc

        if not math.isfinite(req_speed) or not math.isfinite(req_dur):
            raise RobotSafetyError("speed_pct and duration_sec must be finite numbers.")
        if req_speed < 0:
            raise RobotSafetyError(f"speed_pct cannot be negative (got {req_speed}).")
        if norm_dir != "stop" and req_dur <= 0:
            raise RobotSafetyError(f"duration_sec must be > 0 (got {req_dur}).")

        warnings: list[str] = []
        clamped = False

        if req_speed > self.max_speed_pct:
            if not clamp:
                raise RobotSafetyError(
                    f"speed_pct={req_speed} exceeds hard safety limit {self.max_speed_pct}%."
                )
            warnings.append(f"speed_pct clamped from {req_speed} to {self.max_speed_pct}%.")
            applied_speed = self.max_speed_pct
            clamped = True
        else:
            applied_speed = req_speed

        if norm_dir == "stop":
            applied_dur = 0.0
            applied_speed = 0.0
        elif req_dur > self.max_duration_sec:
            if not clamp:
                raise RobotSafetyError(
                    f"duration_sec={req_dur} exceeds hard safety limit {self.max_duration_sec}s."
                )
            warnings.append(f"duration_sec clamped from {req_dur} to {self.max_duration_sec}s.")
            applied_dur = self.max_duration_sec
            clamped = True
        else:
            applied_dur = req_dur

        # Convert normalized speed percentage (0..50%) into bounded linear/angular velocity.
        speed_ratio = applied_speed / 100.0
        lin_mag = speed_ratio * self.max_linear_vel_mps * 2.0  # 50% -> max_linear_vel_mps
        ang_mag = speed_ratio * self.max_angular_vel_rps * 2.0  # 50% -> max_angular_vel_rps
        # Strictly enforce ceiling against floating-point drift.
        lin_mag = min(lin_mag, self.max_linear_vel_mps)
        ang_mag = min(ang_mag, self.max_angular_vel_rps)

        linear_x, linear_y, angular_z = 0.0, 0.0, 0.0
        if norm_dir == "forward":
            linear_x = lin_mag
        elif norm_dir == "backward":
            linear_x = -lin_mag
        elif norm_dir == "left":
            angular_z = ang_mag
        elif norm_dir == "right":
            angular_z = -ang_mag
        elif norm_dir == "strafe_left":
            linear_y = lin_mag
        elif norm_dir == "strafe_right":
            linear_y = -lin_mag

        cmd = RobotMotionCommand(
            direction=norm_dir,
            speed_pct=applied_speed,
            duration_sec=applied_dur,
            linear_x=linear_x,
            linear_y=linear_y,
            angular_z=angular_z,
        )
        return cmd, clamped, warnings

    def _validate_and_build_servo(
        self,
        joint_name: str,
        angle_deg: float,
        *,
        clamp: bool = True,
    ) -> tuple[RobotServoCommand, bool, list[str]]:
        clean_joint = str(joint_name or "").strip().lower()
        if clean_joint not in self.servo_limits:
            valid = ", ".join(sorted(self.servo_limits))
            raise RobotSafetyError(f"Unknown servo joint '{joint_name}'. Allowed: {valid}.")

        try:
            req_angle = float(angle_deg)
        except (TypeError, ValueError) as exc:
            raise RobotSafetyError("angle_deg must be numeric.") from exc
        if not math.isfinite(req_angle):
            raise RobotSafetyError("angle_deg must be a finite number.")

        lo, hi = self.servo_limits[clean_joint]
        warnings: list[str] = []
        clamped = False
        if req_angle < lo or req_angle > hi:
            if not clamp:
                raise RobotSafetyError(
                    f"Servo '{clean_joint}' angle {req_angle}° is outside safe bounds [{lo}°, {hi}°]."
                )
            applied_angle = max(lo, min(hi, req_angle))
            warnings.append(f"angle_deg for '{clean_joint}' clamped from {req_angle}° to {applied_angle}°.")
            clamped = True
        else:
            applied_angle = req_angle

        return RobotServoCommand(joint_name=clean_joint, angle_deg=applied_angle), clamped, warnings

    # ---------------- Auto-Stop Timer Management ----------------

    def _cancel_auto_stop_task(self) -> None:
        task = self._auto_stop_task
        self._auto_stop_task = None
        if task is not None and not task.done():
            task.cancel()

    async def _auto_stop_after(self, delay_sec: float, move_seq: int) -> None:
        try:
            await asyncio.sleep(delay_sec)
            if self._move_seq != move_seq or self._estop_active:
                return
            await self.driver.stop(RobotStopPacket(emergency=False, reason="auto_stop_timer"))
            self._is_moving = False
            self._active_direction = "idle"
            self._active_speed_pct = 0.0
            self._auto_stop_at_epoch = None
            self.auto_stop_count += 1
            self.recent_events.appendleft(
                {"event": "auto_stop", "duration_sec": delay_sec, "timestamp": time.time()}
            )
            self._emit_event("robot_state", self.status())
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.exception("Robot auto-stop failed: %s", exc)

    # ---------------- Public Movement API ----------------

    async def move_robot(
        self,
        direction: str,
        speed_pct: float = 25.0,
        duration_sec: float = 1.0,
        *,
        confirmed: bool = False,
        clamp: bool = True,
    ) -> dict[str, Any]:
        """CONFIRM_REQUIRED (unless Live Lab Test Mode active): bounded rover move with auto-stop."""
        if self._estop_active:
            raise RobotEmergencyStopError(
                f"Robot motion BLOCKED by active EMERGENCY_STOP ({self._estop_reason}). Reset manually first."
            )

        norm_preview = DIRECTION_ALIASES.get(str(direction or "").strip().lower())
        if norm_preview == "stop":
            return await self.stop_robot(reason="commanded_stop")

        if not confirmed and not self.is_lab_mode_active():
            raise PermissionError(
                "move_robot is CONFIRM_REQUIRED. Confirm the action or enable 5-minute Live Lab Test Mode."
            )

        cmd, clamped, warnings = self._validate_and_build_motion(
            direction,
            speed_pct,
            duration_sec,
            clamp=clamp,
        )

        # Cancel any prior motion timer before issuing the new command.
        self._cancel_auto_stop_task()
        self._move_seq += 1
        seq = self._move_seq

        driver_res = await self.driver.move(cmd)
        self._is_moving = True
        self._active_direction = cmd.direction
        self._active_speed_pct = cmd.speed_pct
        self._auto_stop_at_epoch = time.time() + cmd.duration_sec

        # Schedule mandatory auto-stop when timer expires.
        try:
            asyncio.get_running_loop()
            self._auto_stop_task = asyncio.create_task(
                self._auto_stop_after(cmd.duration_sec, seq),
                name=f"jarvis-robot-autostop-{seq}",
            )
        except RuntimeError:
            self._auto_stop_task = None

        self.recent_events.appendleft(
            {
                "event": "move",
                "direction": cmd.direction,
                "speed_pct": cmd.speed_pct,
                "duration_sec": cmd.duration_sec,
                "clamped": clamped,
                "timestamp": cmd.timestamp,
            }
        )
        snap = self.status()
        self._emit_event("robot_state", snap)
        return {
            "ok": True,
            "backend": self.backend_name,
            "command": cmd.to_dict(),
            "requested_speed_pct": float(speed_pct),
            "requested_duration_sec": float(duration_sec),
            "clamped": clamped,
            "warnings": warnings,
            "auto_stop_scheduled": self._auto_stop_task is not None,
            "driver": driver_res,
            "state": snap,
        }

    async def move_servo(
        self,
        joint_name: str,
        angle_deg: float,
        *,
        confirmed: bool = False,
        clamp: bool = True,
    ) -> dict[str, Any]:
        """CONFIRM_REQUIRED (unless Live Lab Test Mode active): bounded servo angle move."""
        if self._estop_active:
            raise RobotEmergencyStopError(
                f"Servo command BLOCKED by active EMERGENCY_STOP ({self._estop_reason}). Reset manually first."
            )
        if not confirmed and not self.is_lab_mode_active():
            raise PermissionError(
                "move_servo is CONFIRM_REQUIRED. Confirm the action or enable 5-minute Live Lab Test Mode."
            )

        cmd, clamped, warnings = self._validate_and_build_servo(joint_name, angle_deg, clamp=clamp)
        driver_res = await self.driver.move_servo(cmd)
        self.recent_events.appendleft(
            {
                "event": "servo",
                "joint_name": cmd.joint_name,
                "angle_deg": cmd.angle_deg,
                "clamped": clamped,
                "timestamp": cmd.timestamp,
            }
        )
        snap = self.status()
        self._emit_event("robot_state", snap)
        return {
            "ok": True,
            "backend": self.backend_name,
            "command": cmd.to_dict(),
            "requested_angle_deg": float(angle_deg),
            "clamped": clamped,
            "warnings": warnings,
            "driver": driver_res,
            "state": snap,
        }

    async def stop_robot(self, reason: str = "stop") -> dict[str, Any]:
        """Normal (non-latching) stop command."""
        self._cancel_auto_stop_task()
        self._move_seq += 1
        packet = RobotStopPacket(emergency=False, reason=reason)
        driver_res = await self.driver.stop(packet)
        self._is_moving = False
        self._active_direction = "idle"
        self._active_speed_pct = 0.0
        self._auto_stop_at_epoch = None
        self.recent_events.appendleft({"event": "stop", "reason": reason, "timestamp": packet.timestamp})
        snap = self.status()
        self._emit_event("robot_state", snap)
        return {"ok": True, "stopped": True, "emergency": False, "driver": driver_res, "state": snap}

    # ---------------- Highest-Priority Zero-Confirmation E-Stop ----------------

    @property
    def estop_active(self) -> bool:
        return self._estop_active

    async def EMERGENCY_STOP(
        self,
        reason: str = "Emergency stop triggered",
        *,
        source: str = "system",
    ) -> dict[str, Any]:
        """Zero-confirmation, highest-priority E-Stop.

        Immediately cancels active motion timers, disables Live Lab Test Mode,
        sends a zero-velocity stop packet to the driver, and latches E-Stop
        until manually cleared via reset_emergency_stop().
        """
        self._estop_active = True
        self._estop_reason = (reason or "Emergency stop triggered").strip()
        self._estop_source = (source or "system").strip()
        self._estop_at = time.time()
        self._lab_mode_expires_mono = None
        self._cancel_auto_stop_task()
        self._move_seq += 1
        self._is_moving = False
        self._active_direction = "stopped"
        self._active_speed_pct = 0.0
        self._auto_stop_at_epoch = None

        packet = RobotStopPacket(emergency=True, reason=self._estop_reason)
        driver_res = await self.driver.stop(packet)
        self.recent_events.appendleft(
            {
                "event": "emergency_stop",
                "reason": self._estop_reason,
                "source": self._estop_source,
                "timestamp": self._estop_at,
            }
        )
        snap = self.status()
        self._emit_event("robot_estop", {"estop_active": True, "reason": self._estop_reason, "source": self._estop_source})
        self._emit_event("robot_state", snap)
        logger.warning("ROBOT EMERGENCY_STOP latched (source=%s): %s", self._estop_source, self._estop_reason)
        return {
            "ok": True,
            "emergency_stop": True,
            "estop_active": True,
            "reason": self._estop_reason,
            "source": self._estop_source,
            "packet": packet.to_dict(),
            "driver": driver_res,
            "state": snap,
        }

    def reset_emergency_stop(self, *, source: str = "manual") -> dict[str, Any]:
        """Manually clear the E-Stop latch (never re-enables Live Lab Test Mode)."""
        self._estop_active = False
        self._estop_reason = ""
        self._estop_source = ""
        self._estop_at = None
        self._active_direction = "idle"
        self._active_speed_pct = 0.0
        self.recent_events.appendleft(
            {"event": "estop_reset", "source": source, "timestamp": time.time()}
        )
        snap = self.status()
        self._emit_event("robot_state", snap)
        logger.info("ROBOT EMERGENCY_STOP manually reset (source=%s)", source)
        return {"ok": True, "estop_active": False, "source": source, "state": snap}

    def status(self) -> dict[str, Any]:
        """Return full JSON-serializable state snapshot for API, Dashboard, and 3D HUD."""
        lab_active = self.is_lab_mode_active()
        return {
            "backend": self.backend_name,
            "is_moving": self._is_moving,
            "active_direction": self._active_direction,
            "active_speed_pct": round(self._active_speed_pct, 2),
            "auto_stop_at_epoch": self._auto_stop_at_epoch,
            "auto_stop_count": self.auto_stop_count,
            "estop_active": self._estop_active,
            "estop_reason": self._estop_reason,
            "estop_source": self._estop_source,
            "estop_at": self._estop_at,
            "lab_mode_active": lab_active,
            "lab_mode_remaining_sec": self.lab_mode_remaining_sec(),
            "limits": {
                "max_speed_pct": self.max_speed_pct,
                "max_duration_sec": self.max_duration_sec,
                "max_linear_vel_mps": self.max_linear_vel_mps,
                "max_angular_vel_rps": self.max_angular_vel_rps,
                "lab_mode_max_sec": HARD_LAB_MODE_MAX_SEC,
            },
            "servo_limits": {k: {"min": lo, "max": hi} for k, (lo, hi) in self.servo_limits.items()},
            "telemetry": self.driver.telemetry(),
            "recent_events": list(self.recent_events),
        }

    async def shutdown(self) -> None:
        """Stop timers cleanly when Brain server shuts down."""
        self._cancel_auto_stop_task()
        if self._is_moving:
            try:
                await self.driver.stop(RobotStopPacket(emergency=False, reason="server_shutdown"))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Robot stop on shutdown failed: %s", exc)
            self._is_moving = False
