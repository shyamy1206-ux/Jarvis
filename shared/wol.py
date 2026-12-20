"""Wake-on-LAN (WoL) magic packet builder and UDP sender using Python stdlib only."""

from __future__ import annotations

import re
import socket

_MAC_HEX_RE = re.compile(r"^[0-9a-fA-F]{12}$")


def parse_mac_address(mac_address: str) -> bytes:
    """Parse a MAC address (e.g. 'AA:BB:CC:DD:EE:FF' or 'AA-BB-CC-DD-EE-FF') into 6 raw bytes."""
    cleaned = re.sub(r"[^0-9a-fA-F]", "", (mac_address or "").strip())
    if not _MAC_HEX_RE.match(cleaned):
        raise ValueError(
            f"Invalid MAC address '{mac_address}'. Expected 12 hex digits (e.g. AA:BB:CC:DD:EE:FF)."
        )
    return bytes.fromhex(cleaned)


def build_magic_packet(mac_address: str) -> bytes:
    """Build a standard 102-byte Wake-on-LAN Magic Packet (6x 0xFF + 16x MAC)."""
    mac_bytes = parse_mac_address(mac_address)
    return b"\xff" * 6 + mac_bytes * 16


def send_wake_packet(
    mac_address: str,
    broadcast_ip: str = "255.255.255.255",
    port: int = 9,
) -> dict[str, object]:
    """Send a UDP Wake-on-LAN Magic Packet to wake a sleeping/powered-off PC."""
    packet = build_magic_packet(mac_address)
    target_ip = (broadcast_ip or "").strip() or "255.255.255.255"
    target_port = int(port)
    if not (1 <= target_port <= 65535):
        raise ValueError(f"Invalid UDP port: {target_port}")

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sent_bytes = sock.sendto(packet, (target_ip, target_port))

    return {
        "mac_address": mac_address.strip(),
        "broadcast_ip": target_ip,
        "port": target_port,
        "bytes_sent": sent_bytes,
    }
