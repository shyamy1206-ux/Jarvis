"""Multi-device WebSocket router enforcing explicit paired-device registry."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import WebSocket

from brain.device_hub import ConnectedDevice, DeviceHub
from brain.devices import PairedDeviceRegistry
from shared.protocol import DeviceInfo, ToolExecutionResult
from shared.safety import SafetyLevel

logger = logging.getLogger(__name__)


class MultiDeviceRouter(DeviceHub):
    """Upgraded DeviceHub supporting multiple named paired devices from devices.json."""

    def __init__(self, registry: PairedDeviceRegistry) -> None:
        super().__init__()
        self.registry = registry

    async def register(self, info: DeviceInfo, websocket: WebSocket) -> None:  # type: ignore[override]
        """Register a device ONLY if it exists and is enabled in PairedDeviceRegistry."""
        if not self.registry.is_authorized(info.device_id, info.device_type):
            raise PermissionError(
                f"Device '{info.device_id}' ({info.device_type.value}) is not paired or is disabled in devices.json."
            )
        async with self._lock:
            self._devices[info.device_id] = ConnectedDevice(info=info, websocket=websocket)
        logger.info("Paired device connected: %s (%s)", info.device_id, info.device_type.value)

    async def list_connected_summary(self) -> list[dict[str, Any]]:
        """Return online status details for connected paired devices."""
        async with self._lock:
            result: list[dict[str, Any]] = []
            for dev in self._devices.values():
                entry = self.registry.get(dev.info.device_id)
                result.append(
                    {
                        "device_id": dev.info.device_id,
                        "device_type": dev.info.device_type.value,
                        "label": entry.label if entry else dev.info.device_id,
                        "hostname": dev.info.hostname,
                        "os_version": dev.info.os_version,
                        "capabilities": dev.info.capabilities,
                        "online": True,
                    }
                )
            return result

    async def dispatch_to_device(
        self,
        *,
        device_name: str,
        tool_name: str,
        arguments: dict[str, Any],
        safety_level: SafetyLevel,
        confirmed: bool,
        timeout_seconds: int = 30,
    ) -> ToolExecutionResult:
        """Route a tool execution explicitly to a named paired device."""
        return await self.dispatch_tool(
            target=device_name,
            tool_name=tool_name,
            arguments=arguments,
            safety_level=safety_level,
            confirmed=confirmed,
            timeout_seconds=timeout_seconds,
        )
