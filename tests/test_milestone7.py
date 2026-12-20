"""Milestone 7 tests: paired multi-device routing, Home Assistant mock TV, and safe shared-folder transfers."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.devices import PairedDeviceRegistry
from brain.home_assistant import HomeAssistantError, HomeAssistantTVController
from brain.llm import MULTI_DEVICE_AND_HOME_TOOL_SPECS, VoiceLLMAgent
from brain.router import MultiDeviceRouter
from brain.server import create_app
from pc_agent.tools import file_share
from shared.protocol import DeviceInfo, DeviceType, MessageType, ToolExecutionResult, WSFrame
from shared.safety import ToolTier


def test_tool_tiers_match_milestone7_spec() -> None:
    assert MULTI_DEVICE_AND_HOME_TOOL_SPECS["list_connected_devices"].safety_level == ToolTier.SAFE
    assert MULTI_DEVICE_AND_HOME_TOOL_SPECS["get_tv_status"].safety_level == ToolTier.SAFE
    assert MULTI_DEVICE_AND_HOME_TOOL_SPECS["tv_media_control"].safety_level == ToolTier.SAFE
    assert MULTI_DEVICE_AND_HOME_TOOL_SPECS["tv_power"].safety_level == ToolTier.CONFIRM_REQUIRED
    assert MULTI_DEVICE_AND_HOME_TOOL_SPECS["list_shared_files"].safety_level == ToolTier.SAFE
    assert MULTI_DEVICE_AND_HOME_TOOL_SPECS["transfer_shared_file"].safety_level == ToolTier.CONFIRM_REQUIRED


def test_multi_device_registry_allows_paired_and_rejects_unpaired(
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    app = create_app(settings=test_settings)
    with TestClient(app) as client:
        # Unauthenticated device rejected with 1008
        with client.websocket_connect("/ws/agent", headers={"Authorization": "Bearer wrong"}) as ws:
            msg = ws.receive()
            assert msg["type"] == "websocket.close"
            assert msg["code"] == 1008

        # Authenticated but UNPAIRED device rejected with 1008
        with client.websocket_connect("/ws/agent", headers=auth_headers) as ws:
            ws.send_text(
                WSFrame(
                    type=MessageType.REGISTER,
                    payload={"device_id": "stranger_laptop", "device_type": DeviceType.PC.value},
                ).model_dump_json()
            )
            err_frame = WSFrame.model_validate_json(ws.receive_text())
            assert err_frame.type == MessageType.ERROR
            assert "not paired" in err_frame.payload["error"].lower()
            close_msg = ws.receive()
            assert close_msg["type"] == "websocket.close"
            assert close_msg["code"] == 1008

        # Multiple explicitly paired devices connect simultaneously
        with (
            client.websocket_connect("/ws/agent", headers=auth_headers) as ws1,
            client.websocket_connect("/ws/agent", headers=auth_headers) as ws2,
        ):
            ws1.send_text(
                WSFrame(
                    type=MessageType.REGISTER,
                    payload={"device_id": "main_laptop", "device_type": DeviceType.PC.value},
                ).model_dump_json()
            )
            assert WSFrame.model_validate_json(ws1.receive_text()).type == MessageType.REGISTERED

            ws2.send_text(
                WSFrame(
                    type=MessageType.REGISTER,
                    payload={"device_id": "my_phone", "device_type": DeviceType.ANDROID.value},
                ).model_dump_json()
            )
            assert WSFrame.model_validate_json(ws2.receive_text()).type == MessageType.REGISTERED

            devices = client.get("/devices", headers=auth_headers).json()["devices"]
            ids = {d["device_id"] for d in devices}
            assert ids == {"main_laptop", "my_phone"}


async def test_router_lists_and_routes_by_device_name() -> None:
    registry = PairedDeviceRegistry.from_json_file(Path(__file__).resolve().parent.parent / "devices.json")
    router = MultiDeviceRouter(registry)
    sent_to: dict[str, list[str]] = {"main_laptop": [], "second_laptop": []}

    class _MockWS:
        def __init__(self, dev_id: str) -> None:
            self.dev_id = dev_id

        async def send_text(self, text: str) -> None:
            frame = WSFrame.model_validate_json(text)
            sent_to[self.dev_id].append(frame.payload["tool_name"])
            await router.handle_tool_result(
                ToolExecutionResult(
                    request_id=frame.payload["request_id"],
                    tool_name=frame.payload["tool_name"],
                    ok=True,
                    output={"from": self.dev_id},
                    device_id=self.dev_id,
                )
            )

    await router.register(DeviceInfo(device_id="main_laptop", device_type=DeviceType.PC), _MockWS("main_laptop"))  # type: ignore[arg-type]
    await router.register(DeviceInfo(device_id="second_laptop", device_type=DeviceType.PC), _MockWS("second_laptop"))  # type: ignore[arg-type]

    summary = await router.list_connected_summary()
    assert {d["device_id"] for d in summary} == {"main_laptop", "second_laptop"}

    res = await router.dispatch_to_device(
        device_name="second_laptop",
        tool_name="get_battery_and_cpu",
        arguments={},
        safety_level=ToolTier.SAFE,
        confirmed=False,
    )
    assert res.ok is True
    assert res.output["from"] == "second_laptop"
    assert sent_to["main_laptop"] == []
    assert sent_to["second_laptop"] == ["get_battery_and_cpu"]


async def test_home_assistant_mock_tv_commands_and_entity_guard(test_settings: Settings) -> None:
    cfg = test_settings.model_copy(
        update={
            "hass_mock": True,
            "hass_exposed_tv_entities": "media_player.living_room_tv,media_player.bedroom_tv",
        }
    )
    hass = HomeAssistantTVController(cfg)

    status = await hass.get_tv_status("media_player.living_room_tv")
    assert status["mock"] is True
    assert status["state"] == "playing"

    paused = await hass.tv_media_control("media_player.living_room_tv", "pause")
    assert paused["state"] == "paused"

    vol_up = await hass.tv_media_control("media_player.living_room_tv", "volume_up")
    assert vol_up["volume_level"] == 0.5

    muted = await hass.tv_media_control("media_player.living_room_tv", "mute")
    assert muted["is_volume_muted"] is True

    powered = await hass.tv_power("media_player.bedroom_tv", "turn_on")
    assert powered["state"] == "on"

    # Non-TV / unexposed entities must be rejected strictly
    with pytest.raises(HomeAssistantError, match="not allowed"):
        await hass.get_tv_status("lock.front_door")
    with pytest.raises(HomeAssistantError, match="allow-list"):
        await hass.get_tv_status("media_player.secret_tv")


def test_shared_folder_blocks_path_traversal_and_allows_valid_files(tmp_path: Path) -> None:
    shared_root = tmp_path / "JarvisShared"
    shared_root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("do-not-leak", encoding="utf-8")

    # Valid write/list/read inside JARVIS_SHARED_DIR
    written = file_share.write_shared_file(
        "notes/todo.txt",
        "SGVsbG8gSkFSVklT",  # "Hello JARVIS"
        shared_dir=shared_root,
    )
    assert written["filename"] == "notes/todo.txt"
    listing = file_share.list_shared_files(shared_dir=shared_root)
    assert len(listing["files"]) == 1
    assert listing["files"][0]["name"] == "notes/todo.txt"

    read_back = file_share.read_shared_file("notes/todo.txt", shared_dir=shared_root)
    assert read_back["content_base64"] == "SGVsbG8gSkFSVklT"

    # Traversal and absolute path escapes MUST be rejected
    for bad in ("../secret.txt", "..\\secret.txt", "notes/../../secret.txt", str(outside)):
        with pytest.raises(PermissionError):
            file_share.read_shared_file(bad, shared_dir=shared_root)
        with pytest.raises(PermissionError):
            file_share.write_shared_file(bad, "AAAA", shared_dir=shared_root)


async def test_transfer_shared_file_between_paired_devices(tmp_path: Path, test_settings: Settings) -> None:
    src_dir = tmp_path / "src_shared"
    dst_dir = tmp_path / "dst_shared"
    src_dir.mkdir()
    dst_dir.mkdir()
    file_share.write_shared_file("report.txt", "ZGF0YTEyMw==", shared_dir=src_dir)

    registry = PairedDeviceRegistry.from_json_file(Path(__file__).resolve().parent.parent / "devices.json")
    router = MultiDeviceRouter(registry)
    dirs = {"main_laptop": src_dir, "second_laptop": dst_dir}

    class _FileWS:
        def __init__(self, dev_id: str) -> None:
            self.dev_id = dev_id

        async def send_text(self, text: str) -> None:
            frame = WSFrame.model_validate_json(text)
            t_name = frame.payload["tool_name"]
            args = frame.payload["arguments"]
            if t_name == "read_shared_file":
                out = file_share.read_shared_file(args["filename"], shared_dir=dirs[self.dev_id])
            elif t_name == "write_shared_file":
                out = file_share.write_shared_file(
                    args["filename"],
                    args["content_base64"],
                    shared_dir=dirs[self.dev_id],
                )
            else:
                out = {}
            await router.handle_tool_result(
                ToolExecutionResult(
                    request_id=frame.payload["request_id"],
                    tool_name=t_name,
                    ok=True,
                    output=out,
                    device_id=self.dev_id,
                )
            )

    await router.register(DeviceInfo(device_id="main_laptop", device_type=DeviceType.PC), _FileWS("main_laptop"))  # type: ignore[arg-type]
    await router.register(DeviceInfo(device_id="second_laptop", device_type=DeviceType.PC), _FileWS("second_laptop"))  # type: ignore[arg-type]

    agent = VoiceLLMAgent(settings=test_settings, device_hub=router)
    res = await agent.execute_tool(
        "transfer_shared_file",
        {
            "source_device": "main_laptop",
            "target_device": "second_laptop",
            "filename": "report.txt",
        },
        confirmed=True,
    )
    assert res["ok"] is True
    assert (dst_dir / "report.txt").read_bytes() == b"data123"
