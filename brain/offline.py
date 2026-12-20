"""Offline fallback using a local Ollama model for basic SAFE tools."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from brain.config import Settings

logger = logging.getLogger(__name__)

# Strictly SAFE tools permitted while running in offline Ollama fallback mode.
OFFLINE_SAFE_TOOLS: frozenset[str] = frozenset(
    {
        "open_application",
        "set_volume",
        "set_brightness",
        "get_battery_and_cpu",
        "get_current_time",
    }
)

OFFLINE_SYSTEM_PROMPT = """You are JARVIS operating in OFFLINE fallback mode via a local model.
Only these SAFE tools may be requested:
- open_application(app_name)
- set_volume(level)
- set_brightness(level)
- get_battery_and_cpu()
- get_current_time()

Never request destructive, deletion, shell, messaging, or payment actions offline.
Reply strictly as JSON with keys:
{"reply": "<short spoken answer in the user's language, no markdown>", "tool_name": null or "<allowed_tool_name>", "arguments": {}}
"""


def is_connectivity_error(exc: Exception) -> bool:
    """Return True if an exception represents network/cloud API unreachability."""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError, httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError)):
        return True
    msg = str(exc).lower()
    keywords = (
        "connection",
        "connect error",
        "network",
        "unreachable",
        "name resolution",
        "getaddrinfo",
        "timed out",
        "timeout",
        "temporarily unavailable",
        "dns",
    )
    return any(k in msg for k in keywords)


@dataclass
class OfflineDecision:
    """Parsed response returned by the local Ollama model."""

    reply_text: str
    tool_name: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    offline_mode: bool = True
    error: str | None = None


class OfflineOllamaFallback:
    """Calls a local Ollama server when cloud Gemini APIs or internet are unreachable."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.settings = settings
        self._http_client = http_client
        self.timeout_seconds = timeout_seconds

    async def route(self, user_text: str, *, memory_context: str = "") -> OfflineDecision:
        """Send utterance to local Ollama /api/chat and enforce OFFLINE_SAFE_TOOLS allow-list."""
        logger.warning(
            "JARVIS offline mode active: routing via local Ollama model '%s' at %s",
            self.settings.ollama_model,
            self.settings.ollama_base_url,
        )

        system_msg = OFFLINE_SYSTEM_PROMPT
        if memory_context:
            system_msg = f"{system_msg}\n\n{memory_context}"

        url = f"{self.settings.ollama_base_url.rstrip('/')}/api/chat"
        payload = {
            "model": self.settings.ollama_model,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_text},
            ],
        }

        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=self.timeout_seconds)
        try:
            resp = await client.post(url, json=payload)
        except httpx.HTTPError as exc:
            err = f"Offline fallback failed: local Ollama unreachable at {self.settings.ollama_base_url} ({exc})."
            logger.error(err)
            return OfflineDecision(reply_text=err, error=err)
        finally:
            if owns_client:
                await client.aclose()

        if resp.status_code >= 400:
            err = f"Offline Ollama returned HTTP {resp.status_code}: {resp.text[:200]}"
            logger.error(err)
            return OfflineDecision(reply_text=err, error=err)

        try:
            body = resp.json()
            raw_content = str(body.get("message", {}).get("content", "")).strip()
            parsed = json.loads(raw_content) if raw_content else {}
        except ValueError as exc:
            err = f"Offline Ollama returned invalid JSON: {exc}"
            logger.error(err)
            return OfflineDecision(reply_text=err, error=err)

        reply = str(parsed.get("reply", "")).strip()
        tool_name = parsed.get("tool_name")
        arguments = parsed.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}

        if tool_name is not None:
            tool_name = str(tool_name).strip() or None
        if tool_name and tool_name not in OFFLINE_SAFE_TOOLS:
            msg = f"Offline mode only allows SAFE basic tools; blocked '{tool_name}'."
            logger.warning(msg)
            return OfflineDecision(
                reply_text=msg,
                tool_name=None,
                arguments={},
                error=msg,
            )

        return OfflineDecision(
            reply_text=reply or "I am in offline mode.",
            tool_name=tool_name,
            arguments=arguments,
        )
