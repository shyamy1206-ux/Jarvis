"""Milestone 20: Async local MQTT telemetry & device-control bridge (aiomqtt + MQTT_MOCK)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from brain.config import Settings, get_settings

logger = logging.getLogger(__name__)


def _topic_matches(pattern: str, topic: str) -> bool:
    """Standard MQTT topic wildcard matcher supporting '+' and '#'."""
    pat_parts = pattern.split("/")
    top_parts = topic.split("/")

    for i, pat in enumerate(pat_parts):
        if pat == "#":
            return True
        if i >= len(top_parts):
            return False
        if pat != "+" and pat != top_parts[i]:
            return False
    return len(pat_parts) == len(top_parts)


def _extract_numeric_value(payload: str) -> float | None:
    """Parse a float from a plain numeric string or common JSON telemetry payloads."""
    raw = payload.strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        pass
    try:
        obj = json.loads(raw)
    except ValueError:
        return None
    if isinstance(obj, (int, float)):
        return float(obj)
    if isinstance(obj, dict):
        for key in ("value", "reading", "temp", "temperature", "humidity", "voltage", "current", "distance"):
            if key in obj:
                try:
                    return float(obj[key])
                except (TypeError, ValueError):
                    continue
        # Fallback: first numeric field in dict
        for val in obj.values():
            if isinstance(val, (int, float)):
                return float(val)
    return None


def _normalize_condition(condition: str) -> str:
    norm = (condition or "").strip().lower()
    mapping = {
        "above": "above",
        "gt": "above",
        ">": "above",
        "gte": "above_or_equal",
        ">=": "above_or_equal",
        "below": "below",
        "lt": "below",
        "<": "below",
        "lte": "below_or_equal",
        "<=": "below_or_equal",
    }
    if norm not in mapping:
        raise ValueError(
            f"Unsupported threshold condition '{condition}'. Use 'above', 'below', 'gte', or 'lte'."
        )
    return mapping[norm]


def _check_threshold(value: float, threshold: float, condition: str) -> bool:
    if condition == "above":
        return value > threshold
    if condition == "above_or_equal":
        return value >= threshold
    if condition == "below":
        return value < threshold
    if condition == "below_or_equal":
        return value <= threshold
    return False


@dataclass
class SensorReading:
    topic: str
    value_raw: str
    value_numeric: float | None
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "value_raw": self.value_raw,
            "value_numeric": self.value_numeric,
            "updated_at": self.updated_at,
        }


@dataclass
class SensorAlert:
    alert_id: str
    sensor_topic: str
    threshold: float
    condition: str
    armed: bool = True
    triggered_count: int = 0
    last_triggered_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "alert_id": self.alert_id,
            "sensor_topic": self.sensor_topic,
            "threshold": self.threshold,
            "condition": self.condition,
            "armed": self.armed,
            "triggered_count": self.triggered_count,
            "last_triggered_at": self.last_triggered_at,
        }


class MQTTBridge:
    """Async MQTT client supporting MQTT 3.1.1 / 5.0, telemetry caching, one-shot alerts, and mock mode."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        on_alert: Callable[[str, dict[str, Any]], Any] | None = None,
        on_reading: Callable[[dict[str, Any]], Any] | None = None,
        aiomqtt_module: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.broker_host = self.settings.mqtt_broker_host
        self.broker_port = self.settings.mqtt_broker_port
        self.topic_prefix = self.settings.mqtt_topic_prefix
        self.mock_mode = self.settings.mqtt_mock
        self.protocol_version = str(self.settings.mqtt_protocol_version).strip()
        self._on_alert = on_alert
        self._on_reading = on_reading
        self._aiomqtt = aiomqtt_module

        self.readings: dict[str, SensorReading] = {}
        self.alerts: dict[str, SensorAlert] = {}
        self.published_messages: list[dict[str, Any]] = []
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def _get_aiomqtt(self) -> Any:
        if self._aiomqtt is not None:
            return self._aiomqtt
        try:
            import aiomqtt
        except ImportError as exc:
            raise RuntimeError(
                "aiomqtt is not installed. Run: pip install aiomqtt (or set MQTT_MOCK=true in .env)."
            ) from exc
        return aiomqtt

    def _resolve_protocol(self, aiomqtt_mod: Any) -> Any:
        proto_cls = getattr(aiomqtt_mod, "ProtocolVersion", None)
        if proto_cls is None:
            return None
        if self.protocol_version in {"5", "5.0", "V5", "v5"}:
            return getattr(proto_cls, "V5", None)
        return getattr(proto_cls, "V311", None)

    def _enrich_reading(self, reading: SensorReading) -> dict[str, Any]:
        """Attach active alert threshold metadata to a sensor reading dict."""
        data = reading.to_dict()
        data["alert_active"] = False
        data["alert_threshold"] = None
        data["alert_condition"] = None
        data["alert_label"] = ""
        if reading.value_numeric is None:
            return data
        for alert in self.alerts.values():
            if not _topic_matches(alert.sensor_topic, reading.topic):
                continue
            if _check_threshold(reading.value_numeric, alert.threshold, alert.condition):
                cond_text = alert.condition.replace("_", " ")
                data["alert_active"] = True
                data["alert_threshold"] = alert.threshold
                data["alert_condition"] = alert.condition
                data["alert_label"] = f"ALERT: {cond_text} {alert.threshold}"
                break
        return data

    def telemetry_snapshot(self, topic_filter: str = "#") -> list[dict[str, Any]]:
        """Return all cached sensor readings enriched with active alert state."""
        pattern = (topic_filter or "#").strip()
        return [
            self._enrich_reading(r)
            for topic, r in sorted(self.readings.items())
            if _topic_matches(pattern, topic)
        ]

    def ingest_message(
        self,
        topic: str,
        payload: str | bytes,
        *,
        emit_reading: bool = True,
    ) -> list[dict[str, Any]]:
        """Cache a live MQTT reading and evaluate one-shot threshold alerts without spamming."""
        clean_topic = (topic or "").strip()
        raw_str = payload.decode("utf-8", errors="replace").strip() if isinstance(payload, (bytes, bytearray)) else str(payload).strip()
        numeric = _extract_numeric_value(raw_str)

        reading = SensorReading(topic=clean_topic, value_raw=raw_str, value_numeric=numeric)
        self.readings[clean_topic] = reading

        fired: list[dict[str, Any]] = []
        if numeric is not None:
            for alert in self.alerts.values():
                if not _topic_matches(alert.sensor_topic, clean_topic):
                    continue
                crossed = _check_threshold(numeric, alert.threshold, alert.condition)
                if crossed and alert.armed:
                    # One-shot latch: fire once and disarm until reading returns safe
                    alert.armed = False
                    alert.triggered_count += 1
                    alert.last_triggered_at = time.time()
                    spoken = (
                        f"Sensor alert: {clean_topic} is {numeric}, "
                        f"which is {alert.condition.replace('_', ' ')} your limit of {alert.threshold}."
                    )
                    event = {
                        "alert_id": alert.alert_id,
                        "topic": clean_topic,
                        "value": numeric,
                        "threshold": alert.threshold,
                        "condition": alert.condition,
                        "message": spoken,
                        "triggered_count": alert.triggered_count,
                    }
                    fired.append(event)
                    if self._on_alert is not None:
                        try:
                            res = self._on_alert(spoken, event)
                            if asyncio.iscoroutine(res):
                                try:
                                    asyncio.get_running_loop().create_task(res)
                                except RuntimeError:
                                    res.close()
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("MQTT alert callback failed: %s", exc)
                elif not crossed and not alert.armed:
                    # Re-arm cleanly once sensor drops back inside safe range
                    alert.armed = True

        if emit_reading and self._on_reading is not None:
            try:
                enriched = self._enrich_reading(reading)
                res = self._on_reading(enriched)
                if asyncio.iscoroutine(res):
                    try:
                        asyncio.get_running_loop().create_task(res)
                    except RuntimeError:
                        res.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("MQTT reading callback failed: %s", exc)

        return fired

    def get_sensor_readings(self, topic_filter: str = "project/sensors/#") -> dict[str, Any]:
        """SAFE tool: return cached sensor telemetry matching an MQTT wildcard filter."""
        pattern = (topic_filter or self.topic_prefix or "#").strip()
        matches = [
            r.to_dict() for topic, r in sorted(self.readings.items()) if _topic_matches(pattern, topic)
        ]
        return {
            "topic_filter": pattern,
            "mock_mode": self.mock_mode,
            "readings": matches,
            "count": len(matches),
        }

    def set_sensor_alert(
        self,
        sensor_topic: str,
        threshold: float,
        condition: str = "above",
    ) -> dict[str, Any]:
        """SAFE tool: register a one-shot threshold alert (disarms after firing until value resets)."""
        topic = (sensor_topic or "").strip()
        if not topic:
            raise ValueError("Missing required 'sensor_topic'.")
        norm_cond = _normalize_condition(condition)
        alert_id = f"alert_{uuid.uuid4().hex[:8]}"
        alert = SensorAlert(
            alert_id=alert_id,
            sensor_topic=topic,
            threshold=float(threshold),
            condition=norm_cond,
        )
        self.alerts[alert_id] = alert
        return alert.to_dict()

    async def publish_device_command(
        self,
        topic: str,
        payload: str,
        *,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """CONFIRM_REQUIRED tool: publish a control command to an ESP32/relay/LED topic."""
        if not confirmed:
            raise PermissionError(
                "publish_device_command is CONFIRM_REQUIRED and cannot run without explicit user approval."
            )
        clean_topic = (topic or "").strip()
        if not clean_topic:
            raise ValueError("Missing required MQTT 'topic'.")
        clean_payload = str(payload if payload is not None else "").strip()

        record = {
            "topic": clean_topic,
            "payload": clean_payload,
            "mock": self.mock_mode,
            "timestamp": time.time(),
        }

        if self.mock_mode:
            self.published_messages.append(record)
            return {"ok": True, "published": True, **record}

        aiomqtt_mod = self._get_aiomqtt()
        kwargs: dict[str, Any] = {"hostname": self.broker_host, "port": self.broker_port}
        proto = self._resolve_protocol(aiomqtt_mod)
        if proto is not None:
            kwargs["protocol"] = proto

        async with aiomqtt_mod.Client(**kwargs) as client:
            await client.publish(clean_topic, clean_payload)

        self.published_messages.append(record)
        return {"ok": True, "published": True, **record}

    async def start_listener(self) -> None:
        """Start background telemetry subscriber when live MQTT mode is enabled."""
        if self.mock_mode or self._task is not None:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._listen_loop(), name="jarvis-mqtt-listener")

    async def _listen_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                aiomqtt_mod = self._get_aiomqtt()
            except RuntimeError as exc:
                logger.info("MQTT listener disabled: %s", exc)
                return
            try:
                kwargs: dict[str, Any] = {"hostname": self.broker_host, "port": self.broker_port}
                proto = self._resolve_protocol(aiomqtt_mod)
                if proto is not None:
                    kwargs["protocol"] = proto

                async with aiomqtt_mod.Client(**kwargs) as client:
                    await client.subscribe(self.topic_prefix)
                    logger.info("MQTT subscribed to %s on %s:%s", self.topic_prefix, self.broker_host, self.broker_port)
                    async for message in client.messages:
                        if self._stop_event.is_set():
                            break
                        self.ingest_message(str(message.topic), message.payload)
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                logger.warning("MQTT listener error (retrying in 5s): %s", exc)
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
