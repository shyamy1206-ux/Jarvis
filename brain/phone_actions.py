"""Android phone-action tool specs, intent parser, and structured payload builders."""

from __future__ import annotations

import re
from typing import Any

from brain.safety import ToolSpec, ToolTier

# Friendly app aliases normalized to canonical Android app names.
APP_ALIAS_MAP: dict[str, str] = {
    "yt": "youtube",
    "you tube": "youtube",
    "youtube": "youtube",
    "wa": "whatsapp",
    "whats app": "whatsapp",
    "whatsapp": "whatsapp",
    "insta": "instagram",
    "ig": "instagram",
    "instagram": "instagram",
    "chrome": "chrome",
    "google chrome": "chrome",
    "browser": "chrome",
    "cam": "camera",
    "camera": "camera",
    "map": "maps",
    "maps": "maps",
    "gmaps": "maps",
    "google maps": "maps",
    "calc": "calculator",
    "calculator": "calculator",
    "clock": "clock",
    "alarm": "clock",
    "alarms": "clock",
    "settings": "settings",
    "spotify": "spotify",
    "gmail": "gmail",
    "mail": "gmail",
    "email": "gmail",
    "messages": "messages",
    "sms": "messages",
    "phone": "phone",
    "dialer": "phone",
}

MOBILE_ONLY_APPS: frozenset[str] = frozenset(
    {
        "whatsapp",
        "instagram",
        "camera",
        "maps",
        "clock",
        "messages",
        "phone",
        "dialer",
    }
)

MOBILE_COMMON_APPS: frozenset[str] = MOBILE_ONLY_APPS | frozenset(
    {
        "youtube",
        "chrome",
        "calculator",
        "settings",
        "spotify",
        "gmail",
    }
)

DESKTOP_ONLY_APPS: frozenset[str] = frozenset(
    {
        "notepad",
        "vscode",
        "vs code",
        "code",
        "powershell",
        "terminal",
        "cmd",
        "command prompt",
        "explorer",
        "file explorer",
        "task manager",
        "paint",
        "word",
        "excel",
        "powerpoint",
        "obsidian",
    }
)

_EXPLICIT_LAPTOP_RE = re.compile(
    r"\b(?:on|in)\s+(?:my\s+|the\s+)?(?:laptop|pc|windows|computer|desktop)\b",
    re.IGNORECASE,
)

_EXPLICIT_PHONE_RE = re.compile(
    r"\b(?:on|in)\s+(?:my\s+|the\s+)?(?:phone|android|mobile)\b",
    re.IGNORECASE,
)

_OPEN_APP_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|start)\s+(?:the\s+|app\s+)?(?P<app>.+?)\s*$",
    re.IGNORECASE,
)

_YOUTUBE_SEARCH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:please\s+)?(?:search|find|look\s+up|play)\s+(?:for\s+)?(?P<query>.+?)\s+(?:on|in)\s+(?:youtube|yt|you\s+tube)\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:please\s+)?(?:search\s+)?(?:youtube|yt|you\s+tube)\s+(?:for|search)\s+(?P<query>.+?)\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:please\s+)?(?:youtube|yt)\s+search\s+(?P<query>.+?)\s*$",
        re.IGNORECASE,
    ),
)

_WHATSAPP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:please\s+)?(?:message|msg|text|dm|send(?:\s+a)?\s+message\s+to)\s+(?P<recipient>[^\s]+(?:\s+[^\s]+)?)\s+(?:saying\s+|that\s+)?(?P<message>.+?)\s+(?:on|via|in)\s+(?:whatsapp|whats\s+app|wa)\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:please\s+)?(?:send\s+(?:a\s+)?(?:whatsapp|whats\s+app|wa)(?:\s+message)?\s+to|whatsapp|whats\s+app)\s+(?P<recipient>[^\s]+)\s+(?:saying\s+|that\s+|:\s*)?(?P<message>.+?)\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:please\s+)?send\s+(?P<message>.+?)\s+to\s+(?P<recipient>[^\s]+(?:\s+[^\s]+)?)\s+(?:on|via|in)\s+(?:whatsapp|whats\s+app|wa)\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:please\s+)?(?:on|via|in)\s+(?:whatsapp|whats\s+app|wa)\s+(?:message|msg|text|send\s+to)\s+(?P<recipient>[^\s]+)\s+(?P<message>.+?)\s*$",
        re.IGNORECASE,
    ),
)

_SMS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:please\s+)?send\s+(?:an?\s+)?sms\s+to\s+(?P<recipient>[^\s]+)\s+(?:saying\s+|that\s+|:\s*)?(?P<message>.+?)\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:please\s+)?sms\s+(?P<recipient>[^\s]+)\s+(?:saying\s+|that\s+|:\s*)?(?P<message>.+?)\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:please\s+)?(?:message|text)\s+(?P<recipient>[^\s]+)\s+(?:saying\s+|that\s+|:\s*)?(?P<message>.+?)\s+(?:by|via|on)\s+sms\s*$",
        re.IGNORECASE,
    ),
)

_CALL_RE = re.compile(
    r"^(?:please\s+)?(?:call|dial|ring)\s+(?P<recipient>.+?)\s*$",
    re.IGNORECASE,
)

PHONE_ACTION_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "open_phone_app",
        "youtube_search",
        "send_whatsapp_message",
        "send_sms_message",
        "call_contact",
    }
)

PHONE_ACTION_TOOL_SPECS: dict[str, ToolSpec] = {
    "open_phone_app": ToolSpec(
        name="open_phone_app",
        description=(
            "Open an installed app on the user's Android phone by name or alias "
            "(e.g., yt/youtube, whatsapp, insta/instagram, chrome, camera, maps, calculator, clock, settings, spotify). "
            "Use this instead of Windows PC tools whenever the user is on their phone or names a mobile app, "
            "unless they explicitly say 'on my laptop' or 'on my PC'."
        ),
        target="android",
        safety_level=ToolTier.SAFE,
        parameters_schema={
            "type": "object",
            "properties": {
                "app": {
                    "type": "string",
                    "description": "App name, friendly alias, or Android package name.",
                },
            },
            "required": ["app"],
        },
    ),
    "youtube_search": ToolSpec(
        name="youtube_search",
        description=(
            "Open the YouTube app on the user's Android phone directly to search results for a topic. "
            "Executes immediately without confirmation."
        ),
        target="android",
        safety_level=ToolTier.SAFE,
        parameters_schema={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Topic or video search query for YouTube.",
                },
            },
            "required": ["query"],
        },
    ),
    "send_whatsapp_message": ToolSpec(
        name="send_whatsapp_message",
        description=(
            "Draft and open a WhatsApp message on the user's Android phone with recipient and message pre-filled. "
            "ALWAYS requires user confirmation via Allow/Deny card or saying 'yes'."
        ),
        target="android",
        safety_level=ToolTier.CONFIRM_REQUIRED,
        parameters_schema={
            "type": "object",
            "properties": {
                "recipient": {
                    "type": "string",
                    "description": "Contact name or phone number.",
                },
                "message": {
                    "type": "string",
                    "description": "Message text to pre-fill in WhatsApp.",
                },
            },
            "required": ["recipient", "message"],
        },
    ),
    "send_sms_message": ToolSpec(
        name="send_sms_message",
        description=(
            "Open the Android phone's Messages app pre-filled with recipient and SMS text (no READ_SMS permission needed). "
            "ALWAYS requires user confirmation via Allow/Deny card or saying 'yes'."
        ),
        target="android",
        safety_level=ToolTier.CONFIRM_REQUIRED,
        parameters_schema={
            "type": "object",
            "properties": {
                "recipient": {
                    "type": "string",
                    "description": "Contact name or phone number.",
                },
                "message": {
                    "type": "string",
                    "description": "SMS body text to pre-fill.",
                },
            },
            "required": ["recipient", "message"],
        },
    ),
    "call_contact": ToolSpec(
        name="call_contact",
        description=(
            "Open the Android phone dialer pre-filled with the contact's number using ACTION_DIAL. "
            "ALWAYS requires user confirmation via Allow/Deny card or saying 'yes'."
        ),
        target="android",
        safety_level=ToolTier.CONFIRM_REQUIRED,
        parameters_schema={
            "type": "object",
            "properties": {
                "recipient": {
                    "type": "string",
                    "description": "Contact name or phone number to dial.",
                },
            },
            "required": ["recipient"],
        },
    ),
}


def normalize_app_alias(raw_app: str) -> str:
    """Normalize a spoken/typed app name or alias to its canonical lowercase form."""
    cleaned = re.sub(r"\s+", " ", (raw_app or "").strip().lower()).strip(".!?")
    return APP_ALIAS_MAP.get(cleaned, cleaned)


def is_explicit_laptop_request(text: str) -> bool:
    """Return True if the user explicitly asked to run the action on their laptop/PC."""
    return bool(_EXPLICIT_LAPTOP_RE.search(text or ""))


def is_explicit_phone_request(text: str) -> bool:
    """Return True if the user explicitly asked to run the action on their phone."""
    return bool(_EXPLICIT_PHONE_RE.search(text or ""))


def _strip_device_suffix(text: str) -> str:
    cleaned = _EXPLICIT_PHONE_RE.sub("", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().strip(".!?")
    return cleaned


def build_phone_action_payload(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Build the canonical structured action payload executed by the Android app."""
    if tool_name == "open_phone_app":
        raw_app = str(arguments.get("app") or arguments.get("app_name") or "").strip()
        return {
            "device": "android",
            "action": "open_phone_app",
            "app": normalize_app_alias(raw_app),
        }
    if tool_name == "youtube_search":
        query = str(arguments.get("query") or "").strip()
        return {
            "device": "android",
            "action": "youtube_search",
            "query": query,
        }
    if tool_name == "send_whatsapp_message":
        recipient = str(arguments.get("recipient") or arguments.get("phone_number") or "").strip()
        message = str(arguments.get("message") or "").strip()
        return {
            "device": "android",
            "action": "send_whatsapp_message",
            "recipient": recipient,
            "message": message,
        }
    if tool_name == "send_sms_message":
        recipient = str(arguments.get("recipient") or arguments.get("phone_number") or "").strip()
        message = str(arguments.get("message") or "").strip()
        return {
            "device": "android",
            "action": "send_sms_message",
            "recipient": recipient,
            "message": message,
        }
    if tool_name == "call_contact":
        recipient = str(arguments.get("recipient") or arguments.get("phone_number") or "").strip()
        return {
            "device": "android",
            "action": "call_contact",
            "recipient": recipient,
        }
    return {
        "device": "android",
        "action": tool_name,
        **arguments,
    }


def format_phone_action_reply(tool_name: str, arguments: dict[str, Any]) -> str:
    """Return a concise, natural spoken confirmation reply for an executed phone action."""
    if tool_name == "open_phone_app":
        app = normalize_app_alias(str(arguments.get("app") or arguments.get("app_name") or "app"))
        display_names = {
            "youtube": "YouTube",
            "whatsapp": "WhatsApp",
            "instagram": "Instagram",
            "chrome": "Chrome",
            "maps": "Maps",
            "gmail": "Gmail",
            "spotify": "Spotify",
            "calculator": "Calculator",
            "clock": "Clock",
            "camera": "Camera",
            "settings": "Settings",
            "messages": "Messages",
            "phone": "Phone",
        }
        label = display_names.get(app, app.title() if app else "app")
        return f"Opening {label}."
    if tool_name == "youtube_search":
        query = str(arguments.get("query") or "").strip()
        return f"Searching YouTube for {query}."
    if tool_name == "send_whatsapp_message":
        recipient = str(arguments.get("recipient") or "").strip()
        return f"Opening WhatsApp chat with {recipient}. Message is ready to send."
    if tool_name == "send_sms_message":
        recipient = str(arguments.get("recipient") or "").strip()
        return f"Opening Messages for {recipient}. Your SMS is ready to send."
    if tool_name == "call_contact":
        recipient = str(arguments.get("recipient") or "").strip()
        return f"Opening the dialer for {recipient}."
    return "Done on your phone."


def format_phone_confirmation_prompt(tool_name: str, arguments: dict[str, Any]) -> str:
    """Return a clear spoken confirmation prompt for sensitive phone actions."""
    if tool_name == "send_whatsapp_message":
        recipient = str(arguments.get("recipient") or "contact").strip()
        message = str(arguments.get("message") or "").strip()
        return f"Should I open WhatsApp chat with {recipient} with the message '{message}'?"
    if tool_name == "send_sms_message":
        recipient = str(arguments.get("recipient") or "contact").strip()
        message = str(arguments.get("message") or "").strip()
        return f"Should I prepare an SMS to {recipient} saying '{message}'?"
    if tool_name == "call_contact":
        recipient = str(arguments.get("recipient") or "contact").strip()
        return f"Should I open the dialer to call {recipient}?"
    return "Should I proceed with this phone action?"


def parse_phone_action_intent(text: str, *, source_device: str = "pc") -> dict[str, Any] | None:
    """Deterministically parse obvious Android phone-control commands.

    Returns ``{"tool_name": str, "arguments": dict, "requires_confirmation": bool, "payload": dict}``
    or ``None`` if the utterance should be handled by PC tools or the LLM.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    if is_explicit_laptop_request(raw):
        return None

    from_phone = (source_device or "").strip().lower() == "android"
    explicit_phone = is_explicit_phone_request(raw)
    cleaned = _strip_device_suffix(raw)

    # 1. YouTube search (works cleanly on phone or when not explicitly targeting laptop).
    for pattern in _YOUTUBE_SEARCH_PATTERNS:
        m = pattern.match(cleaned)
        if m:
            query = m.group("query").strip().strip('"').strip("'")
            if query:
                args = {"query": query}
                return {
                    "tool_name": "youtube_search",
                    "arguments": args,
                    "requires_confirmation": False,
                    "payload": build_phone_action_payload("youtube_search", args),
                }

    # 2. WhatsApp message (mobile app — always target Android unless user says "on my laptop").
    for pattern in _WHATSAPP_PATTERNS:
        m = pattern.match(cleaned)
        if m:
            recipient = m.group("recipient").strip()
            message = m.group("message").strip().strip('"').strip("'")
            # Trim common trailing punctuation and stray filler
            recipient = re.sub(r"^(?:to)\s+", "", recipient, flags=re.IGNORECASE).strip()
            if recipient and message:
                args = {"recipient": recipient, "message": message}
                return {
                    "tool_name": "send_whatsapp_message",
                    "arguments": args,
                    "requires_confirmation": True,
                    "payload": build_phone_action_payload("send_whatsapp_message", args),
                }

    # 3. SMS message (opens Messages app pre-filled).
    for pattern in _SMS_PATTERNS:
        m = pattern.match(cleaned)
        if m:
            recipient = m.group("recipient").strip()
            message = m.group("message").strip().strip('"').strip("'")
            if recipient and message:
                args = {"recipient": recipient, "message": message}
                return {
                    "tool_name": "send_sms_message",
                    "arguments": args,
                    "requires_confirmation": True,
                    "payload": build_phone_action_payload("send_sms_message", args),
                }

    # 4. Call contact (ACTION_DIAL — when from phone or explicitly targeting phone).
    if from_phone or explicit_phone:
        m = _CALL_RE.match(cleaned)
        if m:
            recipient = m.group("recipient").strip()
            if recipient and len(recipient) <= 60:
                args = {"recipient": recipient}
                return {
                    "tool_name": "call_contact",
                    "arguments": args,
                    "requires_confirmation": True,
                    "payload": build_phone_action_payload("call_contact", args),
                }

    # 5. Open phone app.
    m = _OPEN_APP_RE.match(cleaned)
    if m:
        raw_app = m.group("app").strip()
        lower_app = re.sub(r"\s+", " ", raw_app.lower()).strip(".!?")
        canonical = normalize_app_alias(lower_app)

        # Avoid swallowing URLs or obvious desktop-only apps.
        if (
            canonical in DESKTOP_ONLY_APPS
            or lower_app in DESKTOP_ONLY_APPS
            or "http://" in lower_app
            or "https://" in lower_app
        ):
            return None

        # Always route obvious mobile apps (or explicit "on my phone") to Android;
        # when from Android, route common apps and single/short app names to Android too.
        should_route_android = (
            explicit_phone
            or canonical in MOBILE_ONLY_APPS
            or (canonical == "youtube" and lower_app in {"yt", "you tube", "youtube"})
            or (from_phone and (canonical in MOBILE_COMMON_APPS or len(canonical.split()) <= 3))
        )
        if should_route_android and canonical:
            args = {"app": canonical}
            return {
                "tool_name": "open_phone_app",
                "arguments": args,
                "requires_confirmation": False,
                "payload": build_phone_action_payload("open_phone_app", args),
            }

    return None
