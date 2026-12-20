"""Zeroconf / mDNS service advertiser for JARVIS Host (_jarvis._tcp.local.)."""

from __future__ import annotations

import logging
import socket
from typing import Any

logger = logging.getLogger(__name__)

JARVIS_SERVICE_TYPE = "_jarvis._tcp.local."


def detect_local_lan_ip() -> str:
    """Detect the laptop's active local Wi-Fi/LAN IPv4 address without sending traffic."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return str(sock.getsockname()[0])
    except OSError:
        return "127.0.0.1"


def build_service_info(
    *,
    host_name: str = "jarvis-host",
    port: int = 8000,
    ip_address: str | None = None,
    service_type: str = JARVIS_SERVICE_TYPE,
) -> Any:
    """Build a zeroconf ServiceInfo record for _jarvis._tcp.local."""
    from zeroconf import ServiceInfo

    lan_ip = ip_address or detect_local_lan_ip()
    safe_name = host_name.strip().replace(" ", "-")
    return ServiceInfo(
        type_=service_type,
        name=f"{safe_name}.{service_type}",
        addresses=[socket.inet_aton(lan_ip)],
        port=int(port),
        properties={
            b"role": b"host",
            b"ws_path": b"/ws/agent",
            b"voice_path": b"/ws/voice",
        },
        server=f"{safe_name}.local.",
    )


class JarvisMDNSAdvertiser:
    """Advertises the JARVIS Brain server on local Wi-Fi via Zeroconf/mDNS."""

    def __init__(
        self,
        *,
        port: int = 8000,
        host_name: str | None = None,
        ip_address: str | None = None,
        zeroconf_instance: Any | None = None,
    ) -> None:
        self.port = port
        self.host_name = host_name or f"jarvis-{socket.gethostname()}"
        self.ip_address = ip_address or detect_local_lan_ip()
        self._zc = zeroconf_instance
        self._owns_zc = zeroconf_instance is None
        self._info: Any | None = None
        self.registered = False

    def start(self) -> Any:
        """Register _jarvis._tcp.local. service on the local network."""
        if self._zc is None:
            from zeroconf import Zeroconf

            self._zc = Zeroconf()
        self._info = build_service_info(
            host_name=self.host_name,
            port=self.port,
            ip_address=self.ip_address,
        )
        self._zc.register_service(self._info)
        self.registered = True
        logger.info(
            "Advertising JARVIS Host via mDNS: %s (%s:%d)",
            self._info.name,
            self.ip_address,
            self.port,
        )
        return self._info

    def stop(self) -> None:
        """Unregister mDNS service cleanly on shutdown."""
        if self._zc is not None and self._info is not None and self.registered:
            try:
                self._zc.unregister_service(self._info)
            except Exception as exc:  # noqa: BLE001
                logger.debug("mDNS unregister failed: %s", exc)
            self.registered = False
        if self._zc is not None and self._owns_zc:
            try:
                self._zc.close()
            except Exception:  # noqa: BLE001
                pass
            self._zc = None
