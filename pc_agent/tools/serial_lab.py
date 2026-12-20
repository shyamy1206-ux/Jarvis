"""Milestone 20: USB Serial Monitor Bridge for Arduino / ESP32 boards via pyserial."""

from __future__ import annotations

import asyncio
import time
from typing import Any

MAX_SERIAL_LINES = 200
MAX_SERIAL_COMMAND_LENGTH = 256


def _import_serial() -> tuple[Any, Any]:
    try:
        import serial
        from serial.tools import list_ports
    except ImportError as exc:
        raise RuntimeError("pyserial is not installed. Run: pip install pyserial") from exc
    return serial, list_ports


def list_serial_ports(*, list_ports_module: Any | None = None) -> dict[str, Any]:
    """SAFE tool: list connected USB serial / COM ports."""
    if list_ports_module is None:
        _, list_ports_module = _import_serial()

    ports: list[dict[str, str]] = []
    for info in list_ports_module.comports():
        ports.append(
            {
                "device": str(getattr(info, "device", "") or ""),
                "description": str(getattr(info, "description", "") or ""),
                "hwid": str(getattr(info, "hwid", "") or ""),
                "manufacturer": str(getattr(info, "manufacturer", "") or ""),
            }
        )
    return {"ports": ports, "count": len(ports)}


def read_serial_snapshot(
    port: str,
    baudrate: int = 115200,
    lines: int = 20,
    *,
    timeout_s: float = 1.0,
    max_duration_s: float = 2.5,
    serial_module: Any | None = None,
) -> dict[str, Any]:
    """SAFE tool: read up to N recent lines from a connected Arduino/ESP32 without blocking forever."""
    cleaned_port = (port or "").strip()
    if not cleaned_port:
        raise ValueError("Missing required 'port' (e.g. COM3).")
    baud = int(baudrate)
    if baud <= 0:
        raise ValueError("baudrate must be a positive integer.")
    limit = max(1, min(int(lines), MAX_SERIAL_LINES))

    if serial_module is None:
        serial_module, _ = _import_serial()

    collected: list[str] = []
    deadline = time.monotonic() + max(0.2, float(max_duration_s))

    conn = serial_module.Serial(cleaned_port, baudrate=baud, timeout=timeout_s)
    try:
        while len(collected) < limit and time.monotonic() < deadline:
            raw = conn.readline()
            if not raw:
                break
            text = raw.decode("utf-8", errors="replace").strip() if isinstance(raw, (bytes, bytearray)) else str(raw).strip()
            if text:
                collected.append(text)
    finally:
        if hasattr(conn, "close"):
            conn.close()

    return {
        "port": cleaned_port,
        "baudrate": baud,
        "lines": collected,
        "line_count": len(collected),
        "raw_text": "\n".join(collected),
    }


async def read_serial_snapshot_async(
    port: str,
    baudrate: int = 115200,
    lines: int = 20,
    *,
    timeout_s: float = 1.0,
    max_duration_s: float = 2.5,
    serial_module: Any | None = None,
) -> dict[str, Any]:
    """Non-blocking wrapper for FastAPI using asyncio.to_thread."""
    return await asyncio.to_thread(
        read_serial_snapshot,
        port,
        baudrate,
        lines,
        timeout_s=timeout_s,
        max_duration_s=max_duration_s,
        serial_module=serial_module,
    )


def send_serial_command(
    port: str,
    command: str,
    *,
    baudrate: int = 115200,
    timeout_s: float = 1.0,
    serial_module: Any | None = None,
) -> dict[str, Any]:
    """CONFIRM_REQUIRED tool: write a short text command line to an Arduino/ESP32 board."""
    cleaned_port = (port or "").strip()
    if not cleaned_port:
        raise ValueError("Missing required 'port' (e.g. COM3).")
    cleaned_cmd = (command or "").replace("\r", "").replace("\n", "").strip()
    if not cleaned_cmd:
        raise ValueError("Missing required 'command'.")
    if len(cleaned_cmd) > MAX_SERIAL_COMMAND_LENGTH:
        raise ValueError(f"Serial command too long ({len(cleaned_cmd)} > {MAX_SERIAL_COMMAND_LENGTH} chars).")

    if serial_module is None:
        serial_module, _ = _import_serial()

    payload = (cleaned_cmd + "\n").encode("utf-8")
    reply = ""
    conn = serial_module.Serial(cleaned_port, baudrate=int(baudrate), timeout=timeout_s)
    try:
        written = conn.write(payload)
        if hasattr(conn, "flush"):
            conn.flush()
        raw_reply = conn.readline() if hasattr(conn, "readline") else b""
        if raw_reply:
            reply = (
                raw_reply.decode("utf-8", errors="replace").strip()
                if isinstance(raw_reply, (bytes, bytearray))
                else str(raw_reply).strip()
            )
    finally:
        if hasattr(conn, "close"):
            conn.close()

    return {
        "port": cleaned_port,
        "command": cleaned_cmd,
        "bytes_written": int(written) if written is not None else len(payload),
        "reply": reply,
    }
