"""WebSocket device hub for routing tool executions to PC and Android agents."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import WebSocket

from shared.protocol import (
    DeviceInfo,
    DeviceType,
    MessageType,
    ToolExecutionRequest,
    ToolExecutionResult,
    WSFrame,
)
from shared.safety import SafetyLevel

logger = logging.getLogger(__name__)


class ConnectedDevice:
    """Tracks a single authenticated WebSocket device connection."""

    def __init__(self, info: DeviceInfo, websocket: WebSocket) -> None:
        self.info = info
        self.websocket = websocket


class DeviceHub:
    """Manages connected PC/Android agents and correlates RPC tool calls."""

    def __init__(self) -> None:
        self._devices: dict[str, ConnectedDevice] = {}
        self._pending: dict[str, asyncio.Future[ToolExecutionResult]] = {}
        self._lock = asyncio.Lock()

    async def register(self, info: DeviceInfo, websocket: WebSocket) -> None:
        """Register or replace a device connection by device_id."""
        async with self._lock:
            self._devices[info.device_id] = ConnectedDevice(info=info, websocket=websocket)
        logger.info("Device connected: %s (%s)", info.device_id, info.device_type.value)

    async def unregister(self, device_id: str, websocket: WebSocket | None = None) -> None:
        """Remove a disconnected device only if it matches the active socket (prevents stale cleanup)."""
        removed = False
        async with self._lock:
            current = self._devices.get(device_id)
            if current is None:
                return
            if websocket is not None and current.websocket is not websocket:
                logger.info(
                    "Ignoring stale disconnect for '%s' (replaced by newer connection).",
                    device_id,
                )
                return
            self._devices.pop(device_id, None)
            removed = True
        if removed:
            logger.info("Device disconnected: %s", device_id)

    async def list_devices(self) -> list[DeviceInfo]:
        """Return snapshots of all currently connected devices."""
        async with self._lock:
            return [d.info for d in self._devices.values()]

    async def _find_device(self, target: str) -> ConnectedDevice | None:
        async with self._lock:
            # Prefer exact device_id match (e.g., "pc" or "android")
            if target in self._devices:
                return self._devices[target]
            target_type = DeviceType.PC if target == "pc" else DeviceType.ANDROID
            for dev in self._devices.values():
                if dev.info.device_type == target_type:
                    return dev
        return None

    async def handle_tool_result(self, result: ToolExecutionResult) -> None:
        """Resolve an awaiting tool future with the agent's real response."""
        future = self._pending.pop(result.request_id, None)
        if future and not future.done():
            future.set_result(result)

    async def dispatch_tool(
        self,
        *,
        target: str,
        tool_name: str,
        arguments: dict[str, Any],
        safety_level: SafetyLevel,
        confirmed: bool,
        timeout_seconds: int = 30,
    ) -> ToolExecutionResult:
        """Dispatch a tool request to the target connected agent.

        Never fakes success: if the target device is offline or times out,
        returns ok=False with an explicit error message.
        """
        device = await self._find_device(target)
        if device is None:
            return ToolExecutionResult(
                request_id="offline",
                tool_name=tool_name,
                ok=False,
                error=f"No {target} agent is currently connected to Brain.",
            )

        req = ToolExecutionRequest(
            tool_name=tool_name,
            arguments=arguments,
            safety_level=safety_level,
            confirmed=confirmed,
            timeout_seconds=timeout_seconds,
        )
        loop = asyncio.get_running_loop()
        future: asyncio.Future[ToolExecutionResult] = loop.create_future()
        self._pending[req.request_id] = future

        frame = WSFrame(
            type=MessageType.TOOL_REQUEST,
            payload=req.model_dump(mode="json"),
        )
        try:
            await device.websocket.send_text(frame.model_dump_json())
            return await asyncio.wait_for(future, timeout=timeout_seconds)
        except asyncio.TimeoutError:
            return ToolExecutionResult(
                request_id=req.request_id,
                tool_name=tool_name,
                ok=False,
                device_id=device.info.device_id,
                error=f"Timed out after {timeout_seconds}s waiting for {target} agent '{device.info.device_id}'.",
            )
        except Exception as exc:  # noqa: BLE001
            return ToolExecutionResult(
                request_id=req.request_id,
                tool_name=tool_name,
                ok=False,
                device_id=device.info.device_id,
                error=f"Failed to send tool request to {target} agent: {exc}",
            )
        finally:
            self._pending.pop(req.request_id, None)

    async def broadcast_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        device_type: str | None = None,
    ) -> int:
        """Broadcast a lightweight JSON event (e.g. plan_update) to connected agents."""
        async with self._lock:
            targets = [
                dev
                for dev in self._devices.values()
                if device_type is None or dev.info.device_type.value == device_type
            ]
        sent = 0
        for dev in targets:
            try:
                await dev.websocket.send_json({"type": event_type, "payload": payload})
                sent += 1
            except Exception:  # noqa: BLE001
                continue
        return sent
