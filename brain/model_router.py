"""Smart two-tier Gemini model routing, Structured Output schemas, and implicit-caching prompt builder.

Enforces:
- Zero deprecated model strings (`gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-4-argon`).
- Fast tier (`gemini-3.5-flash-lite` or `gemini-4-hydrogen` with `thinking_level: "low"`)
  for greetings, quick commands, device routing, and simple screen taps.
- Smart tier (`gemini-4-hydrogen` with `thinking_level: "high"`, optional `gemini-4-carbon` fallback)
  for document Q&A (e.g. 7-mark answers), coding, and multi-step planning.
- Strict JSON Schema definitions for tool/action planner outputs so malformed text can never crash an action.
- Static-first / variable-last prompt ordering for implicit caching (no explicit `cachedContents` on Gemini 4).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

DEFAULT_FAST_MODEL = "gemini-3.5-flash-lite"
DEFAULT_SMART_MODEL = "gemini-4-hydrogen"
DEFAULT_FALLBACK_MODEL = "gemini-4-carbon"

# Deprecated model IDs that must never be sent to the Gemini API.
DEPRECATED_MODELS: frozenset[str] = frozenset(
    {
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-4-argon",
        "models/gemini-2.5-flash",
        "models/gemini-2.5-pro",
        "models/gemini-4-argon",
    }
)

ThinkingLevel = Literal["low", "high"]
ModelTier = Literal["fast", "smart"]

_SMART_KEYWORDS: tuple[str, ...] = (
    # Coding & debugging
    "debug",
    "refactor",
    "architecture",
    "write code",
    "write a script",
    "write a function",
    "python script",
    "kotlin",
    "javascript",
    "typescript",
    "sql query",
    "system design",
    "stack trace",
    "traceback",
    "optimize code",
    "fix bug",
    "compile error",
    # Planning & multi-step reasoning
    "multi-step",
    "plan and do",
    "whole job",
    "step by step",
    "step-by-step",
    "and then",
    "after that",
    "compare",
    "analyze",
    "design a",
    # Document Q&A & exam answers
    "7-mark",
    "7 mark",
    "5-mark",
    "5 mark",
    "10-mark",
    "10 mark",
    "question bank",
    "exam answer",
    "solve document",
    "solve this pdf",
    "solve these questions",
    "summarize pdf",
    "summarize document",
    "explain in detail",
    "detailed answer",
    "long answer",
    "write an essay",
    "presentation",
    "slides",
)

_SIMPLE_FOLLOWUP_RE = re.compile(
    r"^\s*(?:yes|no|yeah|yep|nope|ok|okay|sure|cancel|stop|haan|ha|nahi|ho|hoy|nako|theek hai|done|thanks|thank you|hi|hello|hey|good morning|good night)[.!?।]*\s*$",
    re.IGNORECASE,
)

# Strict JSON Schema for multi-step / tool action planner responses.
ACTION_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "goal": {"type": "string"},
        "steps": {
            "type": "array",
            "maxItems": 6,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "tool": {"type": "string"},
                    "target": {"type": "string", "enum": ["brain", "pc", "android"]},
                    "arguments": {"type": "object"},
                },
                "required": ["title", "tool"],
            },
        },
    },
    "required": ["steps"],
}

# Strict JSON Schema for single structured action routing decisions.
STRUCTURED_ACTION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": [
                "reply",
                "open_app",
                "tool_call",
                "tap_node",
                "tap_xy",
                "type_text",
                "scroll",
                "back",
                "home",
                "share_to_jarvis",
                "confirm_action",
                "ask_user",
                "done",
            ],
        },
        "device": {"type": "string", "enum": ["brain", "pc", "android"]},
        "tool_name": {"type": "string"},
        "arguments": {"type": "object"},
        "requires_confirmation": {"type": "boolean"},
        "reply_text": {"type": "string"},
    },
    "required": ["action", "device", "requires_confirmation"],
}

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


@dataclass(frozen=True)
class ModelRoute:
    """Routing decision produced by ``select_gemini_route``."""

    tier: ModelTier
    model: str
    thinking_level: ThinkingLevel
    fallback_model: str | None = None
    reason: str = ""

    def to_generation_config(self) -> dict[str, Any]:
        """Return safe Gemini config keys (never includes explicit cachedContents)."""
        cfg: dict[str, Any] = {}
        if "gemini-4" in self.model.lower() or "hydrogen" in self.model.lower() or "carbon" in self.model.lower():
            cfg["thinking_config"] = {"thinking_level": self.thinking_level}
        return cfg


def normalize_gemini_model(model: str | None, *, default: str = DEFAULT_FAST_MODEL) -> str:
    """Replace deprecated Gemini model IDs with a current supported model."""
    cleaned = (model or "").strip()
    if not cleaned:
        return default
    low = cleaned.lower()
    if low in DEPRECATED_MODELS:
        return default
    if "gemini-2.5-pro" in low or "gemini-4-argon" in low:
        return DEFAULT_SMART_MODEL if default == DEFAULT_SMART_MODEL else default
    if "gemini-2.5-flash" in low and "live" not in low:
        return default
    return cleaned


def is_smart_tier_query(user_text: str) -> bool:
    """Return True if the request needs Smart tier (high thinking)."""
    text = (user_text or "").strip()
    if not text:
        return False
    if _SIMPLE_FOLLOWUP_RE.match(text):
        return False
    if len(text) >= 380:
        return True
    low = text.lower()
    return any(kw in low for kw in _SMART_KEYWORDS)


def select_gemini_route(
    user_text: str,
    *,
    fast_model: str = DEFAULT_FAST_MODEL,
    smart_model: str = DEFAULT_SMART_MODEL,
    fallback_model: str | None = DEFAULT_FALLBACK_MODEL,
) -> ModelRoute:
    """Select fast (low thinking) vs smart (high thinking) Gemini model route."""
    safe_fast = normalize_gemini_model(fast_model, default=DEFAULT_FAST_MODEL)
    safe_smart = normalize_gemini_model(smart_model, default=DEFAULT_SMART_MODEL)
    safe_fallback = (
        normalize_gemini_model(fallback_model, default=DEFAULT_FALLBACK_MODEL)
        if fallback_model
        else None
    )

    if is_smart_tier_query(user_text):
        return ModelRoute(
            tier="smart",
            model=safe_smart,
            thinking_level="high",
            fallback_model=safe_fallback,
            reason="complex_qa_coding_or_planning",
        )
    return ModelRoute(
        tier="fast",
        model=safe_fast,
        thinking_level="low",
        fallback_model=None,
        reason="quick_command_or_routing",
    )


def strip_explicit_cache_kwargs(config: dict[str, Any]) -> dict[str, Any]:
    """Ensure explicit ``cached_content`` / ``cachedContents`` keys are never passed on Gemini 4."""
    cleaned = dict(config or {})
    cleaned.pop("cached_content", None)
    cleaned.pop("cachedContents", None)
    return cleaned


def build_implicit_cache_contents(
    *,
    static_context: str = "",
    history: list[dict[str, Any]] | None = None,
    user_text: str,
) -> list[dict[str, Any]]:
    """Order prompt content static-FIRST and variable chat history LAST for implicit caching."""
    contents: list[dict[str, Any]] = []
    static_clean = (static_context or "").strip()
    if static_clean:
        contents.append({"role": "user", "parts": [{"text": static_clean}]})
    for msg in history or []:
        text = str(msg.get("text") or msg.get("content") or "").strip()
        if not text:
            continue
        role = "user" if str(msg.get("role", "user")).lower() == "user" else "model"
        contents.append({"role": role, "parts": [{"text": text}]})
    contents.append({"role": "user", "parts": [{"text": (user_text or "").strip()}]})
    return contents


def apply_structured_output_config(
    config: dict[str, Any],
    schema: dict[str, Any],
) -> dict[str, Any]:
    """Attach strict JSON Schema Structured Output configuration to a Gemini config dict."""
    updated = strip_explicit_cache_kwargs(config)
    updated["response_mime_type"] = "application/json"
    updated["response_schema"] = schema
    return updated


def parse_structured_json(
    raw_text: str | None,
    *,
    required_keys: tuple[str, ...] = (),
) -> tuple[dict[str, Any] | None, str | None]:
    """Safely parse a JSON object from model output without ever raising on malformed text."""
    text = (raw_text or "").strip()
    if not text:
        return None, "Empty model response."

    candidates = [text]
    fenced = _CODE_FENCE_RE.search(text)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())
    brace_start = text.find("{")
    brace_end = text.rfind("}")
    if brace_start != -1 and brace_end > brace_start:
        candidates.append(text[brace_start : brace_end + 1])

    parsed: Any = None
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                parsed = obj
                break
        except (ValueError, TypeError):
            continue

    if not isinstance(parsed, dict):
        return None, "Model returned malformed JSON; action was safely skipped."

    missing = [k for k in required_keys if k not in parsed]
    if missing:
        return None, f"Structured response missing required fields: {', '.join(missing)}."
    return parsed, None
