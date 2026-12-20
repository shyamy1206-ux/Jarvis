"""Windows PC WebSocket agent client and voice command loop."""

from __future__ import annotations

import asyncio
import logging
import platform
import socket
from typing import Any

import httpx
import websockets

from pc_agent.audio_io import play_wav_base64, record_wav_bytes
from pc_agent.config import PCAgentSettings
from pc_agent.tools import WindowsToolExecutor
from pc_agent.wake_word import WakeWordMatcher
from shared.protocol import (
    DeviceInfo,
    DeviceType,
    MessageType,
    ToolExecutionRequest,
    WSFrame,
)

logger = logging.getLogger(__name__)


class PCAgentClient:
    """Connects Windows PC to Brain over Tailscale/LAN WebSocket with Bearer auth."""

    def __init__(self, settings: PCAgentSettings | None = None) -> None:
        self.settings = settings or PCAgentSettings()
        self.executor = WindowsToolExecutor(self.settings)
        self.wake_matcher = WakeWordMatcher(self.settings.jarvis_wake_word)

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

    async def run_forever(self) -> None:
        """Maintain persistent authenticated WebSocket connection to JARVIS Brain."""
        if not self.settings.jarvis_auth_token:
            raise RuntimeError("JARVIS_AUTH_TOKEN is not set. Configure it in .env.")

        headers = {"Authorization": f"Bearer {self.settings.jarvis_auth_token}"}
        while True:
            try:
                logger.info("Connecting PC agent to %s", self.settings.jarvis_brain_ws_url)
                async with websockets.connect(
                    self.settings.jarvis_brain_ws_url,
                    additional_headers=headers,
                ) as ws:
                    await ws.send(self._build_register_frame().model_dump_json())
                    async for raw in ws:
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
                            logger.info("Registered with Brain: %s", frame.payload)
                        elif frame.type == MessageType.ERROR:
                            logger.error("Brain error: %s", frame.payload)
            except Exception as exc:  # noqa: BLE001
                logger.warning("WebSocket disconnected (%s). Reconnecting in 3s...", exc)
                await asyncio.sleep(3)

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
    logging.basicConfig(level=logging.INFO)
    client = PCAgentClient()
    asyncio.run(client.run_forever())


if __name__ == "__main__":
    main()
