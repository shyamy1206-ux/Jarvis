"""Milestone 26: Portable Field Mode (hotspot IP detection, QR quick-connect, offline switch)."""

from __future__ import annotations

import base64
import io
import logging
import socket
from typing import Any

logger = logging.getLogger(__name__)


def detect_local_ip() -> str:
    """Best-effort detection of the laptop's active Wi-Fi or mobile-hotspot IPv4 address."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    try:
        host_ip = socket.gethostbyname(socket.gethostname())
        if host_ip and not host_ip.startswith("127."):
            return host_ip
    except OSError:
        pass
    return "127.0.0.1"


def check_internet_reachable(host: str = "1.1.1.1", port: int = 53, timeout_s: float = 1.0) -> bool:
    """Fast TCP probe to detect whether internet is available in Field Mode."""
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


def build_qr_data_uri(payload: str) -> dict[str, Any]:
    """Generate a scannable QR code data URI (uses 'qrcode' when installed, else clean SVG fallback)."""
    try:
        import qrcode
        import qrcode.image.svg

        img = qrcode.make(payload, image_factory=qrcode.image.svg.SvgPathImage)
        buf = io.BytesIO()
        img.save(buf)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return {
            "payload": payload,
            "data_uri": f"data:image/svg+xml;base64,{b64}",
            "format": "svg",
            "generator": "qrcode",
        }
    except Exception:  # noqa: BLE001
        try:
            from brain.qr_svg import build_svg_qr_data_uri

            return {
                "payload": payload,
                "data_uri": build_svg_qr_data_uri(payload),
                "format": "svg",
                "generator": "builtin_qr_svg",
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("QR generation fallback failed: %s", exc)
            return {
                "payload": payload,
                "data_uri": "",
                "format": "text_only",
                "generator": "missing_qrcode_pkg",
                "note": "Install 'qrcode' (pip install qrcode) for scannable SVG QR rendering.",
            }


class FieldModeManager:
    """Tracks portable Field Mode state (still requires Host Accept/Reject for new devices)."""

    def __init__(self, *, port: int = 8000) -> None:
        self.port = port
        self.enabled: bool = False
        self.offline_forced: bool = False
        self.local_ip: str = "127.0.0.1"
        self.server_url: str = f"http://127.0.0.1:{port}"
        self.qr: dict[str, Any] = {}

    def activate(
        self,
        enabled: bool,
        *,
        ip_override: str | None = None,
        internet_check_fn=check_internet_reachable,
    ) -> dict[str, Any]:
        self.enabled = bool(enabled)
        if not self.enabled:
            self.offline_forced = False
            return self.status()

        self.local_ip = ip_override or detect_local_ip()
        self.server_url = f"http://{self.local_ip}:{self.port}"
        online = bool(internet_check_fn())
        self.offline_forced = not online
        self.qr = build_qr_data_uri(self.server_url)
        return self.status()

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "local_ip": self.local_ip,
            "server_url": self.server_url,
            "offline_mode_recommended": self.offline_forced,
            "requires_host_approval": True,
            "qr": self.qr,
        }
