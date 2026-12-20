"""Zeroconf / mDNS discovery client for finding the JARVIS Host on local Wi-Fi."""

from __future__ import annotations

import socket
import time
from dataclasses import dataclass
from typing import Any

JARVIS_SERVICE_TYPE = "_jarvis._tcp.local."


@dataclass(frozen=True)
class DiscoveredHost:
    """JARVIS Host discovered automatically over local Wi-Fi."""

    name: str
    ip: str
    port: int

    @property
    def http_url(self) -> str:
        return f"http://{self.ip}:{self.port}"

    @property
    def ws_agent_url(self) -> str:
        return f"ws://{self.ip}:{self.port}/ws/agent"

    @property
    def ws_voice_url(self) -> str:
        return f"ws://{self.ip}:{self.port}/ws/voice"


def parse_service_info(info: Any) -> DiscoveredHost | None:
    """Convert a zeroconf ServiceInfo object into a DiscoveredHost."""
    if info is None or not getattr(info, "addresses", None):
        return None
    raw_addr = info.addresses[0]
    try:
        ip = socket.inet_ntoa(raw_addr)
    except (OSError, TypeError):
        return None
    return DiscoveredHost(
        name=str(getattr(info, "name", "jarvis-host")),
        ip=ip,
        port=int(getattr(info, "port", 8000)),
    )


def discover_jarvis_hosts(
    *,
    timeout_seconds: float = 3.0,
    service_type: str = JARVIS_SERVICE_TYPE,
) -> list[DiscoveredHost]:
    """Browse local Wi-Fi for _jarvis._tcp.local. hosts using zeroconf."""
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
    except ImportError as exc:
        raise RuntimeError(
            "Automatic Wi-Fi discovery requires 'zeroconf'. Install it with: pip install zeroconf"
        ) from exc

    found: dict[str, DiscoveredHost] = {}

    class _Listener(ServiceListener):
        def add_service(self, zc: Zeroconf, stype: str, name: str) -> None:
            info = zc.get_service_info(stype, name)
            host = parse_service_info(info)
            if host is not None:
                found[name] = host

        def update_service(self, zc: Zeroconf, stype: str, name: str) -> None:
            self.add_service(zc, stype, name)

        def remove_service(self, _zc: Zeroconf, _stype: str, name: str) -> None:
            found.pop(name, None)

    zc = Zeroconf()
    try:
        ServiceBrowser(zc, service_type, _Listener())
        time.sleep(max(0.2, float(timeout_seconds)))
    finally:
        zc.close()

    return list(found.values())
