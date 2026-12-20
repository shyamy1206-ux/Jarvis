"""Milestone 38: Privacy-safe ambient room presence automation (ESP32 + HLK-LD2410 over MQTT).

Strictly privacy-safe: holds ONLY the current presence snapshot in memory.
Never stores occupancy history, timestamps per roommate, or room-hour logs.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from brain.config import Settings, get_settings
from shared.wol import send_wake_packet

logger = logging.getLogger(__name__)

PresenceLabel = Literal["empty", "moving", "stationary"]

DEFAULT_PRESENCE_RULES: dict[str, dict[str, Any]] = {
    "desk_arrival": {
        "enabled": True,
        "description": (
            "When someone sits at the desk (< 120 cm) after the room was empty for 5+ min, "
            "optionally wake the laptop and play a gentle chime or quiet greeting."
        ),
        "max_distance_cm": 120,
        "min_empty_seconds": 300,
        "cooldown_seconds": 60,
        "wake_laptop": False,
        "laptop_mac": "",
        "wol_broadcast_ip": "255.255.255.255",
        "wol_port": 9,
        "play_chime": True,
        "greeting_text": "Welcome back to your desk.",
    },
    "quiet_study_guard": {
        "enabled": True,
        "description": (
            "If someone is sitting completely still at the desk (stationary for 20+ min), "
            "reduce non-urgent voice interruptions to silent Dashboard notifications."
        ),
        "min_stationary_seconds": 1200,
        "max_distance_cm": 180,
        "min_stillness_confidence": 0,
        "suppress_non_urgent_voice": True,
    },
    "room_empty_timeout": {
        "enabled": True,
        "description": (
            "When no presence is detected for 10+ min, auto-pause the mic listener and "
            "optionally trigger a safe room-idle scene via Home Assistant."
        ),
        "min_empty_seconds": 600,
        "pause_mic_listener": True,
        "trigger_room_idle_scene": False,
        "idle_tv_entity": "",
        "idle_light_entity": "",
        "idle_scene_name": "room_idle",
    },
}

_VALID_STATES = {"empty", "moving", "stationary"}
_ALLOWED_RULE_KEYS: dict[str, set[str]] = {
    name: set(cfg.keys()) for name, cfg in DEFAULT_PRESENCE_RULES.items()
}


@dataclass
class PresenceState:
    """Single in-memory snapshot of the room's current radar state (no history)."""

    state: PresenceLabel = "empty"
    distance_cm: int = 0
    occupied: bool = False
    stillness_confidence: int = 0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "distance_cm": self.distance_cm,
            "occupied": self.occupied,
            "stillness_confidence": self.stillness_confidence,
            "updated_at": self.updated_at,
        }


def _invoke_callback(cb: Callable[..., Any] | None, *args: Any, **kwargs: Any) -> Any:
    """Invoke a sync or async callback safely without crashing the MQTT loop."""
    if cb is None:
        return None
    try:
        result = cb(*args, **kwargs)
        if asyncio.iscoroutine(result):
            try:
                asyncio.get_running_loop().create_task(result)
            except RuntimeError:
                result.close()
            return None
        return result
    except Exception as exc:  # noqa: BLE001
        logger.warning("Ambient presence callback failed: %s", exc)
        return None


def _parse_presence_payload(payload: str | bytes | dict[str, Any]) -> tuple[PresenceLabel, int, bool, int]:
    """Parse and sanitize an LD2410 radar JSON payload."""
    if isinstance(payload, dict):
        data = payload
    else:
        raw = (
            payload.decode("utf-8", errors="replace").strip()
            if isinstance(payload, (bytes, bytearray))
            else str(payload).strip()
        )
        if not raw:
            raise ValueError("Empty radar presence payload.")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("Radar presence payload must be a JSON object.")
        data = parsed

    raw_state = str(data.get("state", "")).strip().lower()
    if raw_state in {"none", "clear", "absent", "unoccupied"}:
        raw_state = "empty"
    elif raw_state in {"motion", "active"}:
        raw_state = "moving"
    elif raw_state in {"still", "static"}:
        raw_state = "stationary"

    occupied_raw = data.get("occupied")
    if raw_state not in _VALID_STATES:
        if occupied_raw is False:
            raw_state = "empty"
        elif occupied_raw is True:
            raw_state = "moving"
        else:
            raise ValueError(f"Unsupported radar state '{data.get('state')}'.")

    occupied = bool(occupied_raw) if occupied_raw is not None else (raw_state != "empty")
    if not occupied:
        raw_state = "empty"

    try:
        distance_cm = int(round(float(data.get("distance_cm", 0) or 0)))
    except (TypeError, ValueError):
        distance_cm = 0
    if not occupied or distance_cm < 0:
        distance_cm = 0
    elif distance_cm > 600:
        # Beyond HLK-LD2410's 6 m max range -> treat as empty noise.
        raw_state = "empty"
        occupied = False
        distance_cm = 0

    raw_conf = data.get("stillness_confidence")
    if raw_conf is None:
        stillness_confidence = 100 if raw_state == "stationary" else 0
    else:
        try:
            stillness_confidence = max(0, min(100, int(round(float(raw_conf)))))
        except (TypeError, ValueError):
            stillness_confidence = 0
    if not occupied:
        stillness_confidence = 0

    return raw_state, distance_cm, occupied, stillness_confidence  # type: ignore[return-value]


def load_presence_rules(path: str | Path = "presence_rules.json") -> dict[str, dict[str, Any]]:
    """Load user-editable room presence rules merged with safe defaults."""
    rules = copy.deepcopy(DEFAULT_PRESENCE_RULES)
    file_path = Path(path)
    if not file_path.is_file():
        return rules
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Failed to read %s, using default presence rules: %s", file_path, exc)
        return rules

    source = raw.get("rules", raw) if isinstance(raw, dict) else {}
    if not isinstance(source, dict):
        return rules

    for name, defaults in rules.items():
        incoming = source.get(name)
        if not isinstance(incoming, dict):
            continue
        for key, value in incoming.items():
            if key in _ALLOWED_RULE_KEYS[name]:
                defaults[key] = value
    return rules


def save_presence_rules(path: str | Path, rules: dict[str, dict[str, Any]]) -> None:
    """Persist user-editable presence rules atomically to JSON."""
    file_path = Path(path)
    if file_path.parent and str(file_path.parent) not in {".", ""}:
        file_path.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "privacy": {
            "camera_free": True,
            "in_memory_only": True,
            "store_occupancy_history": False,
        },
        "rules": rules,
    }
    tmp_path = file_path.with_suffix(file_path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(file_path)


class AmbientPresenceManager:
    """Subscribes to `project/room/presence` and runs privacy-safe room automations."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        rules_path: str | Path | None = None,
        aiomqtt_module: Any | None = None,
        clock: Callable[[], float] | None = None,
        wol_sender: Callable[..., dict[str, Any]] | None = None,
        on_greeting: Callable[[dict[str, Any]], Any] | None = None,
        on_silent_notification: Callable[[dict[str, Any]], Any] | None = None,
        on_mic_pause: Callable[[bool, str], Any] | None = None,
        on_room_idle_scene: Callable[[dict[str, Any]], Any] | None = None,
        on_state_change: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.broker_host = self.settings.mqtt_broker_host
        self.broker_port = self.settings.mqtt_broker_port
        self.protocol_version = str(self.settings.mqtt_protocol_version).strip()
        self.topic = (self.settings.radar_mqtt_topic or "project/room/presence").strip()
        self.mock_mode = bool(self.settings.radar_mock)
        self.rules_path = Path(rules_path or self.settings.presence_rules_path)
        self._aiomqtt = aiomqtt_module
        self._clock = clock or time.time
        self._wol_sender = wol_sender or send_wake_packet

        self._on_greeting = on_greeting
        self._on_silent_notification = on_silent_notification
        self._on_mic_pause = on_mic_pause
        self._on_room_idle_scene = on_room_idle_scene
        self._on_state_change = on_state_change

        self.rules: dict[str, dict[str, Any]] = load_presence_rules(self.rules_path)

        # Strictly current state ONLY in memory — zero occupancy history log.
        self.current = PresenceState(updated_at=0.0)
        self.quiet_study_active: bool = False
        self.mic_paused: bool = False
        self.room_idle_active: bool = False

        # Internal latch & duration timers (current continuous streak only).
        self._has_received_frame: bool = False
        self._empty_since: float | None = None
        self._stationary_since: float | None = None
        self._arrival_eligible: bool = False
        self._arrival_fired: bool = False
        self._last_arrival_at: float | None = None

        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def _get_aiomqtt(self) -> Any:
        if self._aiomqtt is not None:
            return self._aiomqtt
        try:
            import aiomqtt
        except ImportError as exc:
            raise RuntimeError(
                "aiomqtt is not installed. Run: pip install aiomqtt (or set RADAR_MOCK=true in .env)."
            ) from exc
        return aiomqtt

    def _resolve_protocol(self, aiomqtt_mod: Any) -> Any:
        proto_cls = getattr(aiomqtt_mod, "ProtocolVersion", None)
        if proto_cls is None:
            return None
        if self.protocol_version in {"5", "5.0", "V5", "v5"}:
            return getattr(proto_cls, "V5", None)
        return getattr(proto_cls, "V311", None)

    def get_rules(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self.rules)

    def update_rule(self, rule_name: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Update and persist a rule toggle/setting from the Dashboard."""
        key = (rule_name or "").strip().lower()
        if key not in self.rules:
            raise KeyError(
                f"Unknown presence rule '{rule_name}'. Valid rules: {', '.join(sorted(self.rules))}."
            )
        if not isinstance(patch, dict):
            raise ValueError("Rule update payload must be a JSON object.")

        allowed = _ALLOWED_RULE_KEYS[key]
        rule = self.rules[key]
        for field_name, val in patch.items():
            if field_name not in allowed or field_name == "description":
                continue
            if isinstance(DEFAULT_PRESENCE_RULES[key][field_name], bool):
                rule[field_name] = bool(val)
            elif isinstance(DEFAULT_PRESENCE_RULES[key][field_name], int):
                parsed_int = int(val)
                if parsed_int < 0:
                    raise ValueError(f"Field '{field_name}' must be >= 0.")
                rule[field_name] = parsed_int
            else:
                rule[field_name] = str(val).strip()

        save_presence_rules(self.rules_path, self.rules)

        # Immediately clear active effects when a rule is turned off.
        if key == "quiet_study_guard" and (
            not rule.get("enabled") or not rule.get("suppress_non_urgent_voice")
        ):
            self.quiet_study_active = False
        elif key == "room_empty_timeout" and not rule.get("enabled"):
            self.room_idle_active = False
            if self.mic_paused:
                self.mic_paused = False
                _invoke_callback(self._on_mic_pause, False, "room_empty_timeout_disabled")

        _invoke_callback(self._on_state_change, self.status())
        return copy.deepcopy(rule)

    def should_silence_voice(self, *, urgent: bool = False) -> bool:
        """Return True when non-urgent voice interruptions should stay silent on Dashboard."""
        if urgent:
            return False
        qsg = self.rules["quiet_study_guard"]
        return bool(
            self.quiet_study_active
            and qsg.get("enabled", True)
            and qsg.get("suppress_non_urgent_voice", True)
        )

    def route_notification(
        self,
        title: str,
        message: str,
        *,
        urgent: bool = False,
        category: str = "assistant",
        speak_fn: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """Deliver via voice normally, or silently to Dashboard during Quiet Study Guard."""
        silenced = self.should_silence_voice(urgent=urgent)
        if silenced:
            payload = {
                "title": title,
                "message": message,
                "category": category,
                "urgent": urgent,
                "silent": True,
                "reason": "quiet_study_guard",
            }
            _invoke_callback(self._on_silent_notification, payload)
            return {"delivered": True, "channel": "silent_dashboard", "silenced": True, **payload}

        if speak_fn is not None:
            _invoke_callback(speak_fn, message)
        return {
            "delivered": True,
            "channel": "voice",
            "silenced": False,
            "title": title,
            "message": message,
            "category": category,
            "urgent": urgent,
        }

    def ingest_message(
        self,
        topic: str,
        payload: str | bytes | dict[str, Any],
        *,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        """Process a single MQTT presence update and return any newly triggered rule events."""
        clean_topic = (topic or "").strip()
        if clean_topic and clean_topic != self.topic:
            return []
        return self.ingest_payload(payload, now=now)

    def inject_mock_reading(
        self,
        *,
        state: PresenceLabel = "empty",
        distance_cm: int = 0,
        stillness_confidence: int | None = None,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        """Convenience helper for RADAR_MOCK=true mode and automated tests."""
        payload: dict[str, Any] = {
            "state": state,
            "distance_cm": int(distance_cm),
            "occupied": state != "empty",
        }
        if stillness_confidence is not None:
            payload["stillness_confidence"] = int(stillness_confidence)
        return self.ingest_payload(payload, now=now)

    def ingest_payload(
        self,
        payload: str | bytes | dict[str, Any],
        *,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        """Parse one LD2410 JSON payload, update current state, and evaluate automation rules."""
        ts = float(self._clock() if now is None else now)
        state, distance_cm, occupied, stillness_confidence = _parse_presence_payload(payload)

        prev_occupied = self.current.occupied
        prev_state = self.current.state
        first_frame = not self._has_received_frame
        self._has_received_frame = True

        empty_duration_before_arrival = 0.0
        if first_frame:
            if not occupied:
                self._empty_since = ts
            else:
                self._empty_since = None
        elif prev_occupied and not occupied:
            # Transition: occupied -> empty
            self._empty_since = ts
            self._stationary_since = None
            self._arrival_eligible = False
            self._arrival_fired = False
            if self.quiet_study_active:
                self.quiet_study_active = False
        elif not prev_occupied and occupied:
            # Transition: empty -> occupied
            if self._empty_since is not None:
                empty_duration_before_arrival = max(0.0, ts - self._empty_since)
            self._empty_since = None

            arrival_rule = self.rules["desk_arrival"]
            min_empty_arrival = float(arrival_rule.get("min_empty_seconds", 300))
            if empty_duration_before_arrival >= min_empty_arrival:
                self._arrival_eligible = True
                self._arrival_fired = False
            else:
                self._arrival_eligible = False

        # Update current in-memory snapshot ONLY (no history list)
        self.current = PresenceState(
            state=state,
            distance_cm=distance_cm,
            occupied=occupied,
            stillness_confidence=stillness_confidence,
            updated_at=ts,
        )

        events: list[dict[str, Any]] = []

        # If presence returns after Room Empty Timeout, clear idle latch and auto-resume mic
        if occupied and (self.room_idle_active or self.mic_paused):
            was_idle = self.room_idle_active
            was_paused = self.mic_paused
            self.room_idle_active = False
            self.mic_paused = False
            if was_paused:
                _invoke_callback(self._on_mic_pause, False, "presence_returned")
            if was_idle:
                events.append(
                    {
                        "rule": "room_empty_timeout",
                        "action": "room_resumed",
                        "mic_paused": False,
                        "timestamp": ts,
                    }
                )

        # Stationary streak management for Quiet Study Guard
        if state == "stationary" and self._matches_study_zone(distance_cm, stillness_confidence):
            if self._stationary_since is None:
                self._stationary_since = ts
        else:
            self._stationary_since = None
            if self.quiet_study_active:
                self.quiet_study_active = False
                events.append(
                    {
                        "rule": "quiet_study_guard",
                        "action": "deactivated",
                        "reason": f"state_changed_to_{state}",
                        "timestamp": ts,
                    }
                )

        # Evaluate edge-triggered rules
        events.extend(self._evaluate_desk_arrival(ts))
        events.extend(self.evaluate_timers(now=ts))

        if events or prev_state != state or first_frame:
            _invoke_callback(self._on_state_change, self.status())

        return events

    def _matches_study_zone(self, distance_cm: int, stillness_confidence: int) -> bool:
        qsg = self.rules["quiet_study_guard"]
        max_dist = int(qsg.get("max_distance_cm", 180))
        min_conf = int(qsg.get("min_stillness_confidence", 0))
        if max_dist > 0 and distance_cm > max_dist:
            return False
        if min_conf > 0 and stillness_confidence < min_conf:
            return False
        return True

    def _evaluate_desk_arrival(self, ts: float) -> list[dict[str, Any]]:
        rule = self.rules["desk_arrival"]
        if not rule.get("enabled", True):
            return []
        if not self.current.occupied or not self._arrival_eligible or self._arrival_fired:
            return []

        max_dist = int(rule.get("max_distance_cm", 120))
        if not (0 < self.current.distance_cm < max_dist):
            return []

        cooldown = float(rule.get("cooldown_seconds", 60))
        if self._last_arrival_at is not None and (ts - self._last_arrival_at) < cooldown:
            return []

        # Latch immediately so rapid jitter never double-fires Desk Arrival
        self._arrival_fired = True
        self._arrival_eligible = False
        self._last_arrival_at = ts

        wol_result: dict[str, Any] | None = None
        if rule.get("wake_laptop", False):
            mac = str(rule.get("laptop_mac") or self.settings.wol_laptop_mac or "").strip()
            if mac:
                broadcast_ip = str(
                    rule.get("wol_broadcast_ip") or self.settings.wol_broadcast_ip or "255.255.255.255"
                ).strip()
                port = int(rule.get("wol_port") or self.settings.wol_udp_port or 9)
                try:
                    wol_result = self._wol_sender(mac, broadcast_ip=broadcast_ip, port=port)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Desk arrival Wake-on-LAN failed: %s", exc)
                    wol_result = {"error": str(exc)}
            else:
                wol_result = {"skipped": True, "reason": "no_laptop_mac_configured"}

        greeting_text = str(rule.get("greeting_text") or "Welcome back to your desk.").strip()
        play_chime = bool(rule.get("play_chime", True))
        event: dict[str, Any] = {
            "rule": "desk_arrival",
            "action": "triggered",
            "distance_cm": self.current.distance_cm,
            "state": self.current.state,
            "play_chime": play_chime,
            "greeting_text": greeting_text,
            "wol": wol_result,
            "timestamp": ts,
        }
        if play_chime or greeting_text:
            _invoke_callback(self._on_greeting, event)
        return [event]

    def evaluate_timers(self, *, now: float | None = None) -> list[dict[str, Any]]:
        """Evaluate duration-based rules (Quiet Study Guard & Room Empty Timeout)."""
        ts = float(self._clock() if now is None else now)
        events: list[dict[str, Any]] = []

        # 1. Quiet Study Guard: stationary >= 20 min
        qsg = self.rules["quiet_study_guard"]
        if (
            qsg.get("enabled", True)
            and self.current.state == "stationary"
            and self._stationary_since is not None
            and not self.quiet_study_active
        ):
            min_stat = float(qsg.get("min_stationary_seconds", 1200))
            if (ts - self._stationary_since) >= min_stat:
                self.quiet_study_active = True
                evt = {
                    "rule": "quiet_study_guard",
                    "action": "activated",
                    "stationary_seconds": round(ts - self._stationary_since, 1),
                    "suppress_non_urgent_voice": bool(qsg.get("suppress_non_urgent_voice", True)),
                    "timestamp": ts,
                }
                events.append(evt)
                _invoke_callback(
                    self._on_silent_notification,
                    {
                        "title": "Quiet Study Guard Active",
                        "message": "Non-urgent voice alerts are routed silently to the Dashboard.",
                        "category": "presence",
                        "urgent": False,
                        "silent": True,
                        "reason": "quiet_study_guard",
                    },
                )

        # 2. Room Empty Timeout: empty >= 10 min
        empty_rule = self.rules["room_empty_timeout"]
        if (
            empty_rule.get("enabled", True)
            and not self.current.occupied
            and self._empty_since is not None
            and not self.room_idle_active
        ):
            min_empty = float(empty_rule.get("min_empty_seconds", 600))
            if (ts - self._empty_since) >= min_empty:
                self.room_idle_active = True
                paused = False
                if empty_rule.get("pause_mic_listener", True):
                    self.mic_paused = True
                    paused = True
                    _invoke_callback(self._on_mic_pause, True, "room_empty_timeout")

                scene_triggered = False
                if empty_rule.get("trigger_room_idle_scene", False):
                    scene_triggered = True
                    _invoke_callback(self._on_room_idle_scene, copy.deepcopy(empty_rule))

                events.append(
                    {
                        "rule": "room_empty_timeout",
                        "action": "activated",
                        "empty_seconds": round(ts - self._empty_since, 1),
                        "mic_paused": paused,
                        "room_idle_scene_triggered": scene_triggered,
                        "timestamp": ts,
                    }
                )

        return events

    def status(self) -> dict[str, Any]:
        """Return privacy-safe snapshot containing ONLY current state and rule toggles."""
        return {
            "topic": self.topic,
            "mock_mode": self.mock_mode,
            "current": self.current.to_dict(),
            "quiet_study_active": self.quiet_study_active,
            "mic_paused": self.mic_paused,
            "room_idle_active": self.room_idle_active,
            "voice_silenced": self.should_silence_voice(urgent=False),
            "rules": self.get_rules(),
            "privacy": {
                "camera_free": True,
                "in_memory_only": True,
                "history_stored": False,
            },
        }

    async def start_listener(self) -> None:
        """Start background aiomqtt subscriber when RADAR_MOCK is false."""
        if self.mock_mode or self._task is not None:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._listen_loop(), name="jarvis-radar-presence")

    async def _listen_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                aiomqtt_mod = self._get_aiomqtt()
            except RuntimeError as exc:
                logger.info("Radar presence MQTT listener disabled: %s", exc)
                return
            try:
                kwargs: dict[str, Any] = {"hostname": self.broker_host, "port": self.broker_port}
                proto = self._resolve_protocol(aiomqtt_mod)
                if proto is not None:
                    kwargs["protocol"] = proto

                async with aiomqtt_mod.Client(**kwargs) as client:
                    await client.subscribe(self.topic)
                    logger.info(
                        "Radar presence subscribed to %s on %s:%s",
                        self.topic,
                        self.broker_host,
                        self.broker_port,
                    )
                    async for message in client.messages:
                        if self._stop_event.is_set():
                            break
                        try:
                            self.ingest_message(str(message.topic), message.payload)
                        except ValueError as exc:
                            logger.debug("Ignored invalid radar payload: %s", exc)
                if not self._stop_event.is_set():
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                    except asyncio.TimeoutError:
                        continue
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                logger.warning("Radar presence MQTT listener error (retrying in 5s): %s", exc)
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    continue

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
