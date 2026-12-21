"""Google Gemini 3.5 Flash Lite router using google-genai SDK with native function calling."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from brain.config import Settings
from brain.device_hub import DeviceHub
from brain.language import (
    build_confirmation_prompt,
    detect_language,
    is_current_time_query,
    parse_confirmation_utterance,
    sanitize_spoken_reply,
)
from brain.memory import MemoryStore
from brain.model_router import (
    build_implicit_cache_contents,
    select_gemini_route,
    strip_explicit_cache_kwargs,
)
from brain.resilience import call_with_timeout_and_retry, summarize_cloud_error


def _is_retryable_api_error(exc: Exception) -> bool:
    """Retry temporary 429/503/502/504 API errors, not hanging request timeouts."""
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return False
    msg = str(exc).lower()
    return any(code in msg for code in ("429", "503", "502", "504", "rate limit", "resource_exhausted", "overloaded", "unavailable"))
from brain.tools_registry import to_gemini_function_declarations
from brain.time_utils import format_current_time_reply, get_current_time
from shared.protocol import (
    CommandResponse,
    ConfirmationRecord,
    LanguageCode,
    ToolExecutionResult,
)
from shared.safety import SafetyGate, SafetyLevel

logger = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = """You are JARVIS, a fast, reliable multilingual voice assistant controlling a Windows PC and an Android phone.

Language rules (mandatory):
1. Detect the user's language/code-mix: English (en), Hindi (hi), Marathi (mr), Hinglish (Romanized Hindi+English), or Minglish (Romanized Marathi+English).
2. Reply concisely in the exact same language and script style the user used.
3. Spoken replies must be short, natural sentences suitable for text-to-speech.
4. Never use markdown symbols (*, _, #, `, bullets, tables, code blocks) in your reply.

Tool & safety rules (mandatory):
1. Use the provided native function calls whenever a PC, Android, or memory action is requested.
2. Never pretend an action succeeded if a tool returned an error or a device is offline.
3. Report tool failures clearly and briefly in the user's language.
4. Sensitive actions (deletions, destructive shell commands, emails, SMS, WhatsApp, calls, payments) are gated by the server safety gate and require explicit user confirmation before execution.
"""


class GeminiRouter:
    """Routes user utterances through Gemini 3.5 Flash Lite, SafetyGate, Memory, and DeviceHub."""

    def __init__(
        self,
        *,
        settings: Settings,
        memory: MemoryStore,
        safety_gate: SafetyGate,
        device_hub: DeviceHub,
        genai_client: Any | None = None,
    ) -> None:
        self.settings = settings
        self.memory = memory
        self.safety_gate = safety_gate
        self.device_hub = device_hub
        self._client = genai_client
        self.ntfy_bridge: Any | None = None
        self._tool_specs = {s.name: s for s in safety_gate.list_tools()}

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured. Set it in .env.")
        from google import genai  # Lazy import so unit tests run cleanly

        self._client = genai.Client(api_key=self.settings.gemini_api_key)
        return self._client

    def _build_gemini_tools(self) -> list[Any]:
        declarations = to_gemini_function_declarations(self._tool_specs)
        try:
            from google.genai import types

            return [types.Tool(function_declarations=declarations)]
        except Exception:  # noqa: BLE001
            # Allows unit tests with injected fake clients when SDK types differ
            return [{"function_declarations": declarations}]

    def _build_contents(self, session_id: str, user_text: str) -> list[dict[str, Any]]:
        history = self.memory.get_recent_messages(session_id, limit=10)
        contents: list[dict[str, Any]] = []
        for msg in history:
            role = "user" if msg["role"] == "user" else "model"
            contents.append({"role": role, "parts": [{"text": msg["content"]}]})
        contents.append({"role": "user", "parts": [{"text": user_text}]})
        return contents

    def _extract_function_calls(self, response: Any) -> list[tuple[str, dict[str, Any]]]:
        calls: list[tuple[str, dict[str, Any]]] = []
        direct_calls = getattr(response, "function_calls", None)
        if direct_calls:
            for fc in direct_calls:
                name = getattr(fc, "name", None)
                args = dict(getattr(fc, "args", None) or {})
                if name:
                    calls.append((name, args))
            return calls

        for candidate in getattr(response, "candidates", None) or []:
            content = getattr(candidate, "content", None)
            for part in getattr(content, "parts", None) or []:
                fc = getattr(part, "function_call", None)
                if fc and getattr(fc, "name", None):
                    calls.append((fc.name, dict(getattr(fc, "args", None) or {})))
        return calls

    async def execute_tool(
        self,
        *,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        safety_level: SafetyLevel,
        confirmed: bool,
    ) -> ToolExecutionResult:
        """Execute a brain, PC, or Android tool and persist an audit log entry."""
        spec = self._tool_specs.get(tool_name)
        target = spec.target if spec else "unknown"

        if target == "brain" and tool_name == "generate_presentation":
            result = await self._execute_generate_presentation(arguments)
        elif target == "brain":
            result = self._execute_brain_tool(tool_name, arguments)
        elif target in {"pc", "android"}:
            result = await self.device_hub.dispatch_tool(
                target=target,
                tool_name=tool_name,
                arguments=arguments,
                safety_level=safety_level,
                confirmed=confirmed,
            )
        else:
            result = ToolExecutionResult(
                request_id="unknown",
                tool_name=tool_name,
                ok=False,
                error=f"Tool '{tool_name}' is not registered.",
            )

        self.memory.log_tool_audit(
            session_id=session_id,
            tool_name=tool_name,
            target=target,
            safety_level=safety_level.value,
            arguments=arguments,
            ok=result.ok,
            output=result.output,
            error=result.error,
        )
        return result

    def _execute_brain_tool(self, tool_name: str, arguments: dict[str, Any]) -> ToolExecutionResult:
        try:
            if tool_name == "get_current_time":
                return ToolExecutionResult(
                    request_id="brain",
                    tool_name=tool_name,
                    ok=True,
                    output=get_current_time(),
                    device_id="brain",
                )
            if tool_name == "memory_save_fact":
                key = str(arguments["key"])
                value = str(arguments["value"])
                category = str(arguments.get("category", "general"))
                self.memory.save_fact(key, value, category)
                return ToolExecutionResult(
                    request_id="brain",
                    tool_name=tool_name,
                    ok=True,
                    output={"saved": key, "value": value, "category": category},
                    device_id="brain",
                )
            if tool_name == "memory_recall_facts":
                query = str(arguments.get("query", ""))
                facts = self.memory.list_facts(query=query)
                return ToolExecutionResult(
                    request_id="brain",
                    tool_name=tool_name,
                    ok=True,
                    output={"facts": facts},
                    device_id="brain",
                )
            if tool_name == "memory_delete_fact":
                key = str(arguments["key"])
                deleted = self.memory.delete_fact(key)
                if not deleted:
                    return ToolExecutionResult(
                        request_id="brain",
                        tool_name=tool_name,
                        ok=False,
                        error=f"No fact found for key '{key}'.",
                        device_id="brain",
                    )
                return ToolExecutionResult(
                    request_id="brain",
                    tool_name=tool_name,
                    ok=True,
                    output={"deleted": key},
                    device_id="brain",
                )
            return ToolExecutionResult(
                request_id="brain",
                tool_name=tool_name,
                ok=False,
                error=f"Unsupported brain tool '{tool_name}'.",
                device_id="brain",
            )
        except Exception as exc:  # noqa: BLE001
            return ToolExecutionResult(
                request_id="brain",
                tool_name=tool_name,
                ok=False,
                error=f"Brain tool error: {exc}",
                device_id="brain",
            )

    async def _execute_generate_presentation(self, arguments: dict[str, Any]) -> ToolExecutionResult:
        """Generate a .pptx deck in a worker thread and ping ntfy with the private deep link."""
        import asyncio
        from brain.ppt_routes import build_ppt_share_deep_link, send_ppt_ready_notification
        from brain.ppt_service import generate_pptx_deck

        try:
            topic = str(arguments.get("topic") or "").strip()
            num_slides = int(arguments.get("num_slides") or 6)
            recipient_hint = str(arguments.get("recipient_hint") or "").strip()
            deck = await asyncio.to_thread(
                generate_pptx_deck,
                topic,
                num_slides,
                api_key=self.settings.gemini_api_key or None,
                model_id=self.settings.gemini_model or None,
            )
            ntfy_res = await send_ppt_ready_notification(
                self.ntfy_bridge,
                result=deck,
                recipient_hint=recipient_hint,
            )
            return ToolExecutionResult(
                request_id="brain",
                tool_name="generate_presentation",
                ok=True,
                output={
                    **deck,
                    "recipient_hint": recipient_hint or None,
                    "deep_link": build_ppt_share_deep_link(deck["filename"], recipient_hint),
                    "ntfy": ntfy_res,
                },
                device_id="brain",
            )
        except Exception as exc:  # noqa: BLE001
            return ToolExecutionResult(
                request_id="brain",
                tool_name="generate_presentation",
                ok=False,
                error=f"PPT generation error: {exc}",
                device_id="brain",
            )

    def _format_tool_reply(self, lang: LanguageCode, tool_name: str, result: ToolExecutionResult) -> str:
        clean_tool = tool_name.replace("_", " ")
        if result.ok:
            if lang == LanguageCode.HI:
                return f"{clean_tool} हो गया।"
            if lang == LanguageCode.MR:
                return f"{clean_tool} पूर्ण झाले."
            if lang == LanguageCode.HINGLISH:
                return f"{clean_tool} ho gaya."
            if lang == LanguageCode.MINGLISH:
                return f"{clean_tool} zhala."
            return f"Done, {clean_tool} completed."
        err = sanitize_spoken_reply(result.error or "unknown error")
        if lang == LanguageCode.HI:
            return f"{clean_tool} नहीं हो पाया। {err}"
        if lang == LanguageCode.MR:
            return f"{clean_tool} झाले नाही. {err}"
        if lang == LanguageCode.HINGLISH:
            return f"{clean_tool} fail ho gaya. {err}"
        if lang == LanguageCode.MINGLISH:
            return f"{clean_tool} nahi zhala. {err}"
        return f"Could not complete {clean_tool}. {err}"

    def _format_cancelled_reply(self, lang: LanguageCode) -> str:
        if lang == LanguageCode.HI:
            return "ठीक है, मैंने वह एक्शन रद्द कर दिया है।"
        if lang == LanguageCode.MR:
            return "ठीक आहे, मी ती कृती रद्द केली आहे."
        if lang == LanguageCode.HINGLISH:
            return "Theek hai, action cancel kar diya."
        if lang == LanguageCode.MINGLISH:
            return "Bara, mi te action cancel kela."
        return "Okay, I cancelled that action."

    async def resolve_confirmation(
        self,
        *,
        confirmation_id: str,
        approved: bool,
    ) -> CommandResponse:
        """Resolve a pending CONFIRM_REQUIRED action and execute it only if approved."""
        record = self.memory.get_confirmation(confirmation_id)
        if record is None:
            return CommandResponse(
                session_id="unknown",
                language=LanguageCode.EN,
                reply_text="Confirmation request was not found.",
                status="error",
                error=f"Unknown confirmation_id: {confirmation_id}",
            )
        if record.status != "pending":
            return CommandResponse(
                session_id=record.session_id,
                language=record.language,
                reply_text=f"This confirmation is already {record.status}.",
                status="error",
                error=f"Confirmation {confirmation_id} status is '{record.status}'.",
            )

        updated = self.memory.resolve_confirmation(confirmation_id, approved=approved)
        assert updated is not None
        if not approved:
            reply = sanitize_spoken_reply(self._format_cancelled_reply(record.language))
            self.memory.add_message(record.session_id, "assistant", reply, record.language)
            return CommandResponse(
                session_id=record.session_id,
                language=record.language,
                reply_text=reply,
                status="completed",
                pending_confirmation=updated,
            )

        result = await self.execute_tool(
            session_id=record.session_id,
            tool_name=record.tool_name,
            arguments=record.arguments,
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            confirmed=True,
        )
        reply = sanitize_spoken_reply(
            self._format_tool_reply(record.language, record.tool_name, result)
        )
        self.memory.add_message(record.session_id, "assistant", reply, record.language)
        return CommandResponse(
            session_id=record.session_id,
            language=record.language,
            reply_text=reply,
            status="completed" if result.ok else "error",
            tool_calls=[result.model_dump(mode="json")],
            pending_confirmation=updated,
            error=result.error,
        )

    async def handle_command(
        self,
        *,
        text: str,
        session_id: str = "default",
        language_hint: LanguageCode | None = None,
        sarvam_language_code: str | None = None,
    ) -> CommandResponse:
        """Process a user utterance, honoring pending confirmations and safety gates."""
        lang = language_hint or detect_language(text, sarvam_language_code=sarvam_language_code)

        # If there is a pending confirmation for this session, interpret verbal yes/no first
        pending = self.memory.get_latest_pending_confirmation(session_id)
        if pending is not None:
            decision = parse_confirmation_utterance(text)
            if decision is not None:
                self.memory.add_message(session_id, "user", text, lang)
                return await self.resolve_confirmation(
                    confirmation_id=pending.confirmation_id,
                    approved=decision,
                )

        self.memory.add_message(session_id, "user", text, lang)

        if self._client is None and is_current_time_query(text):
            result = await self.execute_tool(
                session_id=session_id,
                tool_name="get_current_time",
                arguments={},
                safety_level=SafetyLevel.SAFE,
                confirmed=False,
            )
            output = result.output if isinstance(result.output, dict) else {}
            reply = (
                format_current_time_reply(lang, output)
                if result.ok
                else self._format_tool_reply(lang, "get_current_time", result)
            )
            self.memory.add_message(session_id, "assistant", reply, lang)
            return CommandResponse(
                session_id=session_id,
                language=lang,
                reply_text=sanitize_spoken_reply(reply),
                status="completed" if result.ok else "error",
                tool_calls=[result.model_dump(mode="json")],
                error=result.error,
            )

        try:
            client = self._get_client()
        except RuntimeError as exc:
            err = str(exc)
            return CommandResponse(
                session_id=session_id,
                language=lang,
                reply_text=sanitize_spoken_reply(err),
                status="error",
                error=err,
            )

        contents = build_implicit_cache_contents(
            history=self.memory.get_recent_messages(session_id, limit=10),
            user_text=text,
        )
        tools = self._build_gemini_tools()
        route = select_gemini_route(
            text,
            fast_model=self.settings.gemini_model,
            smart_model=getattr(self.settings, "gemini_deep_model", self.settings.gemini_model),
            fallback_model=getattr(self.settings, "gemini_fallback_model", None),
        )
        config: dict[str, Any] = strip_explicit_cache_kwargs(
            {
                # Static instructions & tool schemas FIRST; variable language hint & history LAST for implicit caching.
                "system_instruction": f"{SYSTEM_INSTRUCTION}\nActive user language code: {lang.value}.",
                "tools": tools,
                **route.to_generation_config(),
            }
        )

        try:
            response = await call_with_timeout_and_retry(
                lambda: client.models.generate_content(
                    model=route.model,
                    contents=contents,
                    config=config,
                ),
                timeout_seconds=float(getattr(self.settings, "cloud_timeout_seconds", 8.0)),
                max_retries=2,
                base_delay_seconds=0.35,
                should_retry=_is_retryable_api_error,
                label="gemini.router.generate_content",
            )
        except Exception as exc:  # noqa: BLE001
            err = summarize_cloud_error(exc)
            logger.warning("Gemini call failed after retries (%s): %s", route.model, err)
            return CommandResponse(
                session_id=session_id,
                language=lang,
                reply_text=sanitize_spoken_reply(err),
                status="error",
                error=err,
            )

        function_calls = self._extract_function_calls(response)
        if not function_calls:
            raw_text = getattr(response, "text", None) or ""
            clean_reply = sanitize_spoken_reply(raw_text)
            if not clean_reply:
                return CommandResponse(
                    session_id=session_id,
                    language=lang,
                    reply_text="Gemini returned an empty response.",
                    status="error",
                    error="Empty Gemini response.",
                )
            self.memory.add_message(session_id, "assistant", clean_reply, lang)
            return CommandResponse(
                session_id=session_id,
                language=lang,
                reply_text=clean_reply,
                status="completed",
            )

        executed_results: list[dict[str, Any]] = []
        for tool_name, args in function_calls:
            gate_decision = self.safety_gate.evaluate(tool_name, args)
            if gate_decision.requires_confirmation:
                spec = self._tool_specs.get(tool_name)
                target = spec.target if spec else "brain"
                prompt = sanitize_spoken_reply(
                    build_confirmation_prompt(lang, tool_name, gate_decision.reason)
                )
                record: ConfirmationRecord = self.memory.create_confirmation(
                    session_id=session_id,
                    tool_name=tool_name,
                    target=target,
                    arguments=args,
                    reason=gate_decision.reason,
                    risk_tags=gate_decision.risk_tags,
                    spoken_prompt=prompt,
                    language=lang,
                    ttl_seconds=self.settings.jarvis_confirm_ttl_seconds,
                )
                self.memory.add_message(session_id, "assistant", prompt, lang)
                return CommandResponse(
                    session_id=session_id,
                    language=lang,
                    reply_text=prompt,
                    status="confirmation_required",
                    tool_calls=executed_results,
                    pending_confirmation=record,
                )

            result = await self.execute_tool(
                session_id=session_id,
                tool_name=tool_name,
                arguments=args,
                safety_level=gate_decision.safety_level,
                confirmed=False,
            )
            executed_results.append(result.model_dump(mode="json"))

        # Compose concise final reply from real tool execution results
        replies: list[str] = []
        had_error = False
        first_error: str | None = None
        for item in executed_results:
            res_obj = ToolExecutionResult(**item)
            if not res_obj.ok and not had_error:
                had_error = True
                first_error = res_obj.error
            replies.append(self._format_tool_reply(lang, res_obj.tool_name, res_obj))

        final_reply = sanitize_spoken_reply(" ".join(replies))
        self.memory.add_message(session_id, "assistant", final_reply, lang)
        return CommandResponse(
            session_id=session_id,
            language=lang,
            reply_text=final_reply,
            status="error" if had_error else "completed",
            tool_calls=executed_results,
            error=first_error,
        )
