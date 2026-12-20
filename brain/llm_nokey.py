"""Zero-key local Ollama (qwen2.5:7b) chat + native tool-calling agent."""

from __future__ import annotations

import logging
import os
import platform
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from brain.config import Settings, get_settings
from brain.language import detect_language, sanitize_spoken_reply, to_sarvam_tts_language
from shared.protocol import LanguageCode

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))

NOKEY_SYSTEM_PROMPT = """You are JARVIS, a sharp, concise multilingual voice assistant running locally via Ollama.

Rules:
1. Reply in the EXACT same language and script style the user used: English, Marathi, Hindi, Hinglish, or Minglish.
2. Keep spoken responses short (1 to 3 concise sentences).
3. Never use markdown symbols (*, _, #, `, bullets, links, or code blocks) in your reply.
4. Use the provided tools when asked for the current time or system info.
"""


def get_current_time() -> dict[str, str]:
    """SAFE starter tool: return real current IST and UTC time/date."""
    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    return {
        "ist_time": now_ist.strftime("%I:%M %p"),
        "ist_date": now_ist.strftime("%A, %d %B %Y"),
        "ist_iso": now_ist.isoformat(),
        "utc_iso": now_utc.isoformat(),
    }


def get_system_info() -> dict[str, Any]:
    """SAFE starter tool: return real local OS, CPU count, Python version, and disk free space."""
    disk = shutil.disk_usage(os.getcwd())
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "python_version": platform.python_version(),
        "free_disk_gb": round(disk.free / (1024**3), 2),
        "total_disk_gb": round(disk.total / (1024**3), 2),
    }


OLLAMA_STARTER_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "Get the current real date and time in IST and UTC.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_system_info",
            "description": "Get local OS, CPU count, Python version, and disk free space.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]


@dataclass
class OllamaAgentResult:
    """Structured result from the local Ollama tool-calling agent."""

    assistant_text: str
    detected_language: LanguageCode
    language_code: str
    model: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


class OllamaToolAgent:
    """Calls local Ollama /api/chat (default qwen2.5:7b) with native tool calling."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 45.0,
    ) -> None:
        self.settings = settings or get_settings()
        self._http_client = http_client
        self.timeout_seconds = timeout_seconds

    def _run_tool(self, name: str, _args: dict[str, Any]) -> dict[str, Any]:
        if name == "get_current_time":
            return {"name": name, "safety_level": "SAFE", "ok": True, "output": get_current_time(), "error": None}
        if name == "get_system_info":
            return {"name": name, "safety_level": "SAFE", "ok": True, "output": get_system_info(), "error": None}
        return {
            "name": name,
            "safety_level": "CONFIRM_REQUIRED",
            "ok": False,
            "output": None,
            "error": f"Tool '{name}' is not enabled in zero-key starter mode.",
        }

    async def _post_chat(self, client: httpx.AsyncClient, messages: list[dict[str, Any]], *, with_tools: bool) -> dict[str, Any]:
        url = f"{self.settings.ollama_base_url.rstrip('/')}/api/chat"
        payload: dict[str, Any] = {
            "model": self.settings.ollama_model,
            "stream": False,
            "messages": messages,
        }
        if with_tools:
            payload["tools"] = OLLAMA_STARTER_TOOLS
        resp = await client.post(url, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Ollama returned HTTP {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    async def generate_reply(
        self,
        user_text: str,
        *,
        sarvam_language_code: str | None = None,
    ) -> OllamaAgentResult:
        detected = detect_language(user_text, sarvam_language_code=sarvam_language_code)
        bcp47 = to_sarvam_tts_language(detected)
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": f"{NOKEY_SYSTEM_PROMPT}\nUser language style: {detected.value} ({bcp47}).",
            },
            {"role": "user", "content": user_text},
        ]

        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=self.timeout_seconds)
        try:
            first_body = await self._post_chat(client, messages, with_tools=True)
            msg = first_body.get("message") or {}
            raw_calls = msg.get("tool_calls") or []
            if not raw_calls:
                reply = sanitize_spoken_reply(str(msg.get("content", "")))
                return OllamaAgentResult(
                    assistant_text=reply or "I did not get a response from Ollama.",
                    detected_language=detected,
                    language_code=bcp47,
                    model=self.settings.ollama_model,
                    error=None if reply else "Empty Ollama response.",
                )

            tool_results: list[dict[str, Any]] = []
            messages.append(msg)
            for tc in raw_calls:
                fn = tc.get("function") or {}
                t_name = str(fn.get("name", ""))
                t_args = fn.get("arguments") or {}
                if not isinstance(t_args, dict):
                    t_args = {}
                result = self._run_tool(t_name, t_args)
                tool_results.append(result)
                messages.append(
                    {
                        "role": "tool",
                        "content": str(result["output"] if result["ok"] else result["error"]),
                    }
                )

            second_body = await self._post_chat(client, messages, with_tools=False)
            final_msg = second_body.get("message") or {}
            final_reply = sanitize_spoken_reply(str(final_msg.get("content", "")))
            if not final_reply:
                final_reply = f"Completed {tool_results[0]['name'].replace('_', ' ')}."
            return OllamaAgentResult(
                assistant_text=final_reply,
                detected_language=detected,
                language_code=bcp47,
                model=self.settings.ollama_model,
                tool_calls=tool_results,
            )
        except Exception as exc:  # noqa: BLE001
            err = f"Local Ollama error ({self.settings.ollama_model}): {exc}"
            logger.error(err)
            return OllamaAgentResult(
                assistant_text=sanitize_spoken_reply(err),
                detected_language=detected,
                language_code=bcp47,
                model=self.settings.ollama_model,
                error=err,
            )
        finally:
            if owns_client:
                await client.aclose()
