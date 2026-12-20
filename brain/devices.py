"""Explicitly paired device registry loaded from devices.json."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shared.protocol import DeviceType


@dataclass(frozen=True)
class PairedDeviceEntry:
    """Single explicitly authorized device owned by the user."""

    device_id: str
    device_type: DeviceType
    label: str = ""
    enabled: bool = True


class PairedDeviceRegistry:
    """Loads and validates explicitly paired devices from devices.json.

    Unknown or disabled devices are ALWAYS rejected (fail-closed).
    """

    def __init__(self, entries: dict[str, PairedDeviceEntry] | None = None, config_path: str | Path | None = None) -> None:
        self.config_path = Path(config_path) if config_path else None
        self._entries: dict[str, PairedDeviceEntry] = dict(entries or {})

    @classmethod
    def from_json_file(cls, path: str | Path) -> "PairedDeviceRegistry":
        file_path = Path(path)
        if not file_path.is_file():
            # Fail closed with empty registry if configured file is missing
            return cls(entries={}, config_path=file_path)
        raw = json.loads(file_path.read_text(encoding="utf-8"))
        devices_raw = raw.get("devices", {})
        entries: dict[str, PairedDeviceEntry] = {}
        for dev_id, meta in devices_raw.items():
            if not isinstance(meta, dict):
                continue
            dtype_str = str(meta.get("device_type", "pc")).lower().strip()
            try:
                dtype = DeviceType(dtype_str)
            except ValueError:
                continue
            entries[str(dev_id).strip()] = PairedDeviceEntry(
                device_id=str(dev_id).strip(),
                device_type=dtype,
                label=str(meta.get("label", dev_id)),
                enabled=bool(meta.get("enabled", True)),
            )
        return cls(entries=entries, config_path=file_path)

    def is_authorized(self, device_id: str, device_type: DeviceType | str | None = None) -> bool:
        entry = self._entries.get((device_id or "").strip())
        if entry is None or not entry.enabled:
            return False
        if device_type is not None:
            expected = device_type.value if isinstance(device_type, DeviceType) else str(device_type).lower()
            if entry.device_type.value != expected:
                return False
        return True

    def get(self, device_id: str) -> PairedDeviceEntry | None:
        return self._entries.get((device_id or "").strip())

    def list_paired(self) -> list[dict[str, Any]]:
        return [
            {
                "device_id": e.device_id,
                "device_type": e.device_type.value,
                "label": e.label,
                "enabled": e.enabled,
            }
            for e in self._entries.values()
        ]
