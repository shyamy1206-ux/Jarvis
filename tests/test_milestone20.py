"""Milestone 20 tests: USB serial bridge (pyserial) and async MQTT bridge (aiomqtt + mock)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from brain.config import Settings
from brain.device_hub import DeviceHub
from brain.iot_mqtt import MQTTBridge
from brain.llm import ALL_VOICE_TOOL_SPECS, VoiceLLMAgent
from pc_agent.config import PCAgentSettings
from pc_agent.tools import WindowsToolExecutor, serial_lab
from shared.protocol import ToolExecutionRequest, ToolExecutionResult
from shared.safety import ToolTier


class _FakePortInfo:
    def __init__(self, device: str, description: str, hwid: str = "USB VID:PID=10C4:EA60") -> None:
        self.device = device
        self.description = description
        self.hwid = hwid
        self.manufacturer = "Silicon Labs"


class _FakeListPorts:
    def __init__(self, ports: list[_FakePortInfo]) -> None:
        self._ports = ports

    def comports(self) -> list[_FakePortInfo]:
        return list(self._ports)


class _FakeSerialConn:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = list(lines)
        self.written: list[bytes] = []
        self.closed = False
        self.flushed = False

    def readline(self) -> bytes:
        if self._lines:
            return self._lines.pop(0)
        return b""

    def write(self, data: bytes) -> int:
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        self.flushed = True

    def close(self) -> None:
        self.closed = True


class _FakeSerialModule:
    def __init__(self, lines: list[bytes]) -> None:
        self.last_conn: _FakeSerialConn | None = None
        self.lines = lines
        self.last_args: tuple | None = None

    def Serial(self, port: str, baudrate: int = 115200, timeout: float = 1.0) -> _FakeSerialConn:
        self.last_args = (port, baudrate, timeout)
        self.last_conn = _FakeSerialConn(self.lines)
        return self.last_conn


class _FakeProtocolVersion:
    V311 = "MQTT_3_1_1"
    V5 = "MQTT_5_0"


class _FakeAioMQTTClient:
    def __init__(self, log: list[dict], **kwargs) -> None:
        self.log = log
        self.kwargs = kwargs

    async def __aenter__(self):
        self.log.append({"event": "enter", **self.kwargs})
        return self

    async def __aexit__(self, *_args):
        self.log.append({"event": "exit"})

    async def publish(self, topic: str, payload: str) -> None:
        self.log.append({"event": "publish", "topic": topic, "payload": payload})


class _FakeAioMQTT:
    ProtocolVersion = _FakeProtocolVersion

    def __init__(self) -> None:
        self.log: list[dict] = []

    def Client(self, **kwargs) -> _FakeAioMQTTClient:
        return _FakeAioMQTTClient(self.log, **kwargs)


class _FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)

    def generate_content(self, **_kwargs):
        return self._responses.pop(0)


class _FakeGenAIClient:
    def __init__(self, responses):
        self.models = _FakeModels(responses)


class _FakePCHub(DeviceHub):
    def __init__(self):
        super().__init__()
        self.dispatched: list[tuple[str, bool]] = []

    async def dispatch_tool(self, *, target, tool_name, arguments, safety_level, confirmed, timeout_seconds=30):
        self.dispatched.append((tool_name, confirmed))
        return ToolExecutionResult(
            request_id="m20-pc",
            tool_name=tool_name,
            ok=True,
            output={"sent": True},
            device_id="pc",
        )


def test_milestone20_tool_tiers_and_sample_sketch() -> None:
    assert ALL_VOICE_TOOL_SPECS["list_serial_ports"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["read_serial_snapshot"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["send_serial_command"].safety_level == ToolTier.CONFIRM_REQUIRED
    assert ALL_VOICE_TOOL_SPECS["get_sensor_readings"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["set_sensor_alert"].safety_level == ToolTier.SAFE
    assert ALL_VOICE_TOOL_SPECS["publish_device_command"].safety_level == ToolTier.CONFIRM_REQUIRED

    sketch_path = Path(__file__).resolve().parent.parent / "docs" / "sample_sensor_node.ino"
    assert sketch_path.is_file()
    sketch = sketch_path.read_text(encoding="utf-8")
    assert "Serial.begin(115200)" in sketch
    assert "analogRead" in sketch
    assert len(sketch.splitlines()) <= 30


@pytest.mark.asyncio
async def test_serial_list_read_and_write_mocked() -> None:
    fake_lp = _FakeListPorts([_FakePortInfo("COM3", "ESP32 CP210x USB to UART")])
    listed = serial_lab.list_serial_ports(list_ports_module=fake_lp)
    assert listed["count"] == 1
    assert listed["ports"][0]["device"] == "COM3"

    fake_ser = _FakeSerialModule(
        [
            b'{"temp":28.4,"voltage":0.68}\r\n',
            b'{"temp":39.1,"voltage":2.82}\r\n',
            b"\n",
            b'{"temp":41.0,"voltage":3.10}\r\n',
        ]
    )
    snap = await serial_lab.read_serial_snapshot_async(
        "COM3",
        baudrate=115200,
        lines=2,
        serial_module=fake_ser,
    )
    assert snap["port"] == "COM3"
    assert snap["line_count"] == 2
    assert "39.1" in snap["raw_text"]
    assert fake_ser.last_conn is not None and fake_ser.last_conn.closed is True

    fake_ser_tx = _FakeSerialModule([b"OK:LED_ON\r\n"])
    tx_res = serial_lab.send_serial_command("COM3", "LED_ON", serial_module=fake_ser_tx)
    assert fake_ser_tx.last_conn is not None
    assert fake_ser_tx.last_conn.written == [b"LED_ON\n"]
    assert tx_res["reply"] == "OK:LED_ON"
    assert fake_ser_tx.last_conn.closed is True


def test_pc_executor_blocks_unconfirmed_send_serial_command() -> None:
    executor = WindowsToolExecutor(PCAgentSettings(), is_locked_fn=lambda: False)
    req = ToolExecutionRequest(
        request_id="ser-1",
        tool_name="send_serial_command",
        arguments={"port": "COM3", "command": "LED_ON"},
        safety_level=ToolTier.CONFIRM_REQUIRED,
        confirmed=False,
    )
    res = executor.execute(req)
    assert res.ok is False
    assert "confirmation" in (res.error or "").lower()


def test_mqtt_readings_and_one_shot_threshold_alert_without_spam(test_settings: Settings) -> None:
    alerts_spoken: list[str] = []
    cfg = test_settings.model_copy(update={"mqtt_mock": True})
    bridge = MQTTBridge(cfg, on_alert=lambda msg, _evt: alerts_spoken.append(msg))

    bridge.set_sensor_alert("project/sensors/esp32/temp", threshold=35.0, condition="above")

    # Normal reading -> no alert
    assert bridge.ingest_message("project/sensors/esp32/temp", '{"temp": 30.2}') == []
    assert alerts_spoken == []

    # First spike above 35.0 -> fires ONCE
    fired1 = bridge.ingest_message("project/sensors/esp32/temp", '{"temp": 36.5}')
    assert len(fired1) == 1
    assert len(alerts_spoken) == 1

    # Repeated spikes while still above 35.0 -> MUST NOT spam
    assert bridge.ingest_message("project/sensors/esp32/temp", '{"temp": 37.8}') == []
    assert bridge.ingest_message("project/sensors/esp32/temp", "40.0") == []
    assert len(alerts_spoken) == 1

    # Returns safely below threshold -> re-arms latch
    assert bridge.ingest_message("project/sensors/esp32/temp", "32.0") == []

    # Subsequent spike fires again once
    fired2 = bridge.ingest_message("project/sensors/esp32/temp", "38.2")
    assert len(fired2) == 1
    assert len(alerts_spoken) == 2

    # Wildcard reading cache query
    bridge.ingest_message("project/sensors/esp32/humidity", "55.0")
    all_reads = bridge.get_sensor_readings("project/sensors/#")
    assert all_reads["count"] == 2
    temp_only = bridge.get_sensor_readings("project/sensors/+/temp")
    assert temp_only["count"] == 1
    assert temp_only["readings"][0]["value_numeric"] == 38.2


@pytest.mark.asyncio
async def test_mqtt_publish_gate_mock_and_live_aiomqtt(test_settings: Settings) -> None:
    # Mock mode refuses unconfirmed command
    mock_bridge = MQTTBridge(test_settings.model_copy(update={"mqtt_mock": True}))
    with pytest.raises(PermissionError, match="CONFIRM_REQUIRED"):
        await mock_bridge.publish_device_command("project/actuators/relay1", "ON", confirmed=False)
    assert mock_bridge.published_messages == []

    # Mock mode accepts confirmed command
    res_mock = await mock_bridge.publish_device_command("project/actuators/relay1", "ON", confirmed=True)
    assert res_mock["ok"] is True
    assert res_mock["mock"] is True
    assert len(mock_bridge.published_messages) == 1

    # Live mode uses aiomqtt with MQTT 5.0 protocol selection
    fake_aiomqtt = _FakeAioMQTT()
    live_cfg = test_settings.model_copy(
        update={
            "mqtt_mock": False,
            "mqtt_broker_host": "127.0.0.1",
            "mqtt_broker_port": 1883,
            "mqtt_protocol_version": "5.0",
        }
    )
    live_bridge = MQTTBridge(live_cfg, aiomqtt_module=fake_aiomqtt)
    res_live = await live_bridge.publish_device_command("project/actuators/led", "ON", confirmed=True)
    assert res_live["ok"] is True
    assert res_live["mock"] is False
    assert fake_aiomqtt.log[0]["protocol"] == "MQTT_5_0"
    assert {"event": "publish", "topic": "project/actuators/led", "payload": "ON"} in fake_aiomqtt.log


@pytest.mark.asyncio
async def test_llm_requires_confirmation_before_hardware_commands(test_settings: Settings) -> None:
    hub = _FakePCHub()
    bridge = MQTTBridge(test_settings.model_copy(update={"mqtt_mock": True}))
    fake_gemini = _FakeGenAIClient(
        [
            SimpleNamespace(
                function_calls=[
                    SimpleNamespace(name="publish_device_command", args={"topic": "project/relay/1", "payload": "ON"})
                ],
                text=None,
            ),
            SimpleNamespace(
                function_calls=[
                    SimpleNamespace(name="send_serial_command", args={"port": "COM3", "command": "LED_ON"})
                ],
                text=None,
            ),
        ]
    )
    agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_gemini, device_hub=hub, mqtt_bridge=bridge)

    # 1. MQTT command pauses for confirmation
    r1 = await agent.generate_reply("Turn on relay 1", session_id="iot-1")
    assert r1.confirmation_required is True
    assert bridge.published_messages == []

    # Reject -> never published
    r1_no = await agent.generate_reply("no", session_id="iot-1")
    assert r1_no.confirmation_required is False
    assert bridge.published_messages == []

    # 2. Serial command pauses for confirmation, executes only on explicit confirm
    r2 = await agent.generate_reply("Send LED_ON to COM3", session_id="iot-2")
    assert r2.confirmation_required is True
    assert hub.dispatched == []

    r2_yes = await agent.generate_reply("yes", session_id="iot-2")
    assert r2_yes.confirmation_required is False
    assert hub.dispatched == [("send_serial_command", True)]
