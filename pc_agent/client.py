"""Windows PC WebSocket agent client and voice command loop."""

from __future__ import annotations

import asyncio
import logging
from logging.handlers import RotatingFileHandler
import platform
import random
import socket
from pathlib import Path
from typing import Any, Callable

import httpx
import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus

from pc_agent.audio_io import play_wav_base64, record_wav_bytes
from pc_agent.config import PCAgentSettings, resolve_active_auth_token, resolve_pc_agent_settings
from pc_agent.tools import WindowsToolExecutor
from pc_agent.wake_word import WakeWordMatcher
from shared.app_paths import get_logs_dir
from shared.protocol import (
    DeviceInfo,
    DeviceType,
    MessageType,
    ToolExecutionRequest,
    WSFrame,
)

logger = logging.getLogger(__name__)
DEFAULT_RECONNECT_INTERVAL_SECONDS = 1.0
MAX_RECONNECT_INTERVAL_SECONDS = 60.0
WS_PING_INTERVAL_SECONDS = 30.0
WS_PING_TIMEOUT_SECONDS = 10.0


def next_backoff_delay(current_delay: float, *, max_delay: float = MAX_RECONNECT_INTERVAL_SECONDS) -> float:
    """Return exponential backoff delay with +/-20% jitter, capped at ``max_delay``."""
    base = min(max(1.0, current_delay), max_delay)
    jitter = random.uniform(0.8, 1.2)
    return min(max_delay, base * jitter)


def setup_pc_agent_logger(log_dir: str | Path | None = None) -> tuple[logging.Logger, Path]:
    """Attach a rotating file handler at ``logs/pc_agent.log`` for PC Agent diagnostics."""
    target_dir = Path(log_dir) if log_dir is not None else get_logs_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    log_path = target_dir / "pc_agent.log"

    agent_logger = logging.getLogger("pc_agent")
    agent_logger.setLevel(logging.INFO)
    resolved = str(log_path.resolve())
    has_handler = any(
        isinstance(h, RotatingFileHandler) and str(Path(h.baseFilename).resolve()) == resolved
        for h in agent_logger.handlers
    )
    if not has_handler:
        handler = RotatingFileHandler(
            str(log_path),
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        agent_logger.addHandler(handler)
    return agent_logger, log_path


def _mask_token_hint(token: str) -> str:
    cleaned = (token or "").strip()
    if not cleaned:
        return "empty"
    if len(cleaned) <= 4:
        return f"set(len={len(cleaned)})"
    return f"set(...{cleaned[-4:]})"


class PCAgentClient:
    """Connects Windows PC to Brain over Tailscale/LAN WebSocket with Bearer auth."""

    def __init__(
        self,
        settings: PCAgentSettings | None = None,
        *,
        token_provider: Callable[[], str] | None = None,
        refresh_auth_on_reconnect: bool | None = None,
    ) -> None:
        self.settings = resolve_pc_agent_settings(settings) if settings is None else settings
        self.executor = WindowsToolExecutor(self.settings)
        self.wake_matcher = WakeWordMatcher(self.settings.jarvis_wake_word)
        self._token_provider = token_provider
        self._refresh_auth = (settings is None) if refresh_auth_on_reconnect is None else refresh_auth_on_reconnect

    def _current_auth_token(self) -> str:
        if self._token_provider is not None:
            return (self._token_provider() or "").strip()
        if self._refresh_auth:
            refreshed = resolve_active_auth_token(self.settings.jarvis_auth_token)
            if refreshed:
                self.settings = self.settings.model_copy(update={"jarvis_auth_token": refreshed})
            return refreshed
        return (self.settings.jarvis_auth_token or "").strip()

    def _build_register_frame(self) -> WSFrame:
        info = DeviceInfo(
            device_id=self.settings.jarvis_pc_device_id,
            device_type=DeviceType.PC,
            hostname=socket.gethostname(),
            os_version=platform.platform(),
            capabilities=[
                "powershell",
                "pywinauto",
                "pyautogui",
                "playwright",
                "audio_io",
            ],
        )
        return WSFrame(type=MessageType.REGISTER, payload=info.model_dump(mode="json"))

    async def run_forever(
        self,
        *,
        stop_event: asyncio.Event | None = None,
        retry_interval: float = DEFAULT_RECONNECT_INTERVAL_SECONDS,
    ) -> None:
        """Maintain persistent authenticated WebSocket connection with backoff reconnect."""
        setup_pc_agent_logger()
        backoff = max(1.0, float(retry_interval))

        while stop_event is None or not stop_event.is_set():
            token = self._current_auth_token()
            if not token:
                delay = next_backoff_delay(backoff)
                msg = (
                    "JARVIS_AUTH_TOKEN is empty across env/.env/settings/keyring. "
                    f"Retrying in {delay:.1f}s..."
                )
                logger.error(msg)
                backoff = min(MAX_RECONNECT_INTERVAL_SECONDS, backoff * 2.0)
                if stop_event is not None:
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=delay)
                        return
                    except asyncio.TimeoutError:
                        continue
                await asyncio.sleep(delay)
                continue

            headers = {"Authorization": f"Bearer {token}"}
            try:
                logger.info(
                    "Connecting PC agent '%s' to %s (auth=%s)",
                    self.settings.jarvis_pc_device_id,
                    self.settings.jarvis_brain_ws_url,
                    _mask_token_hint(token),
                )
                async with websockets.connect(
                    self.settings.jarvis_brain_ws_url,
                    additional_headers=headers,
                    open_timeout=75,
                    ping_interval=WS_PING_INTERVAL_SECONDS,
                    ping_timeout=WS_PING_TIMEOUT_SECONDS,
                ) as ws:
                    await ws.send(self._build_register_frame().model_dump_json())
                    backoff = max(1.0, float(retry_interval))
                    async for raw in ws:
                        if stop_event is not None and stop_event.is_set():
                            return
                        frame = WSFrame.model_validate_json(raw)
                        if frame.type == MessageType.TOOL_REQUEST:
                            req = ToolExecutionRequest.model_validate(frame.payload)
                            result = await asyncio.to_thread(self.executor.execute, req)
                            res_frame = WSFrame(
                                type=MessageType.TOOL_RESULT,
                                payload=result.model_dump(mode="json"),
                            )
                            await ws.send(res_frame.model_dump_json())
                        elif frame.type == MessageType.REGISTERED:
                            backoff = max(1.0, float(retry_interval))
                            logger.info("Registered with Brain: %s", frame.payload)
                        elif frame.type == MessageType.HEARTBEAT:
                            logger.debug("Heartbeat acknowledged by Brain.")
                        elif frame.type == MessageType.ERROR:
                            logger.error("Brain error: %s", frame.payload)
            except asyncio.CancelledError:
                logger.info("PC agent loop cancelled; shutting down cleanly.")
                raise
            except InvalidStatus as exc:
                status_code = getattr(getattr(exc, "response", None), "status_code", None)
                logger.error(
                    "WebSocket rejected by Brain (HTTP %s, auth=%s). "
                    "Verify JARVIS_AUTH_TOKEN matches Brain.",
                    status_code,
                    _mask_token_hint(token),
                )
            except ConnectionClosed as exc:
                code = getattr(exc, "code", None)
                reason = getattr(exc, "reason", "") or ""
                if code in {1008, 1011}:
                    logger.error(
                        "WebSocket rejected by Brain (close code %s: %s, auth=%s). "
                        "Check for JARVIS_AUTH_TOKEN mismatch or unpaired device.",
                        code,
                        reason or "policy/auth error",
                        _mask_token_hint(token),
                    )
                else:
                    logger.warning(
                        "WebSocket closed (code %s: %s). Reconnecting with backoff...",
                        code,
                        reason,
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "WebSocket disconnected (%s: %s). Reconnecting with backoff...",
                    type(exc).__name__,
                    exc,
                )

            delay = next_backoff_delay(backoff)
            logger.info("Next PC agent reconnect attempt in %.1fs", delay)
            backoff = min(MAX_RECONNECT_INTERVAL_SECONDS, backoff * 2.0)
            if stop_event is not None:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=delay)
                    return
                except asyncio.TimeoutError:
                    continue
            await asyncio.sleep(delay)

    async def send_voice_command_once(self, duration_seconds: float = 5.0, session_id: str = "pc-voice") -> dict[str, Any]:
        """Record one mic clip, send to Brain /voice/command, and play back TTS audio."""
        if not self.settings.jarvis_auth_token:
            raise RuntimeError("JARVIS_AUTH_TOKEN is not set. Configure it in .env.")

        wav_bytes = await asyncio.to_thread(
            record_wav_bytes,
            duration_seconds,
            self.settings.jarvis_mic_sample_rate,
        )
        url = f"{self.settings.jarvis_brain_http_url.rstrip('/')}/voice/command"
        headers = {"Authorization": f"Bearer {self.settings.jarvis_auth_token}"}
        files = {"file": ("mic.wav", wav_bytes, "audio/wav")}
        data = {"session_id": session_id, "synthesize_audio": "true"}

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, headers=headers, files=files, data=data)
            resp.raise_for_status()
            payload = resp.json()

        audio_b64 = payload.get("audio_base64")
        if audio_b64:
            await asyncio.to_thread(play_wav_base64, audio_b64)
        return payload


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    setup_pc_agent_logger()
    client = PCAgentClient()
    try:
        asyncio.run(client.run_forever())
    except KeyboardInterrupt:
        logger.info("PC agent stopped by user.")


if __name__ == "__main__":
    main()
