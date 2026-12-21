"""Pydantic protocol schemas shared by Brain, PC Agent, and Android Agent."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from shared.safety import SafetyLevel


class DeviceType(str, Enum):
    """Supported agent/client device classes."""

    PC = "pc"
    ANDROID = "android"
    CLIENT = "client"


class LanguageCode(str, Enum):
    """Supported conversational language/code-mix styles."""

    EN = "en"
    HI = "hi"
    MR = "mr"
    HINGLISH = "hinglish"
    MINGLISH = "minglish"


class MessageType(str, Enum):
    """WebSocket envelope message types."""

    REGISTER = "register"
    REGISTERED = "registered"
    HEARTBEAT = "heartbeat"
    TOOL_REQUEST = "tool_request"
    TOOL_RESULT = "tool_result"
    CONFIRMATION_REQUEST = "confirmation_request"
    CONFIRMATION_RESPONSE = "confirmation_response"
    SPOKEN_REPLY = "spoken_reply"
    NOTIFICATION_EVENT = "notification_event"
    ERROR = "error"


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class DeviceInfo(BaseModel):
    """Metadata sent when a PC or Android agent registers with Brain."""

    device_id: str = Field(..., min_length=1, max_length=120)
    device_type: DeviceType
    hostname: str = ""
    os_version: str = ""
    capabilities: list[str] = Field(default_factory=list)
    connected_at: str = Field(default_factory=utc_now_iso)


class ToolExecutionRequest(BaseModel):
    """Brain -> Agent instruction to execute a registered tool."""

    request_id: str = Field(default_factory=lambda: uuid4().hex)
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    safety_level: SafetyLevel
    confirmed: bool = False
    timeout_seconds: int = Field(default=30, ge=1, le=300)


class ToolExecutionResult(BaseModel):
    """Agent -> Brain result returned after attempting tool execution."""

    request_id: str
    tool_name: str
    ok: bool
    output: Any = None
    error: str | None = None
    device_id: str = ""
    duration_ms: float | None = None


class ConfirmationRecord(BaseModel):
    """Pending or resolved CONFIRM_REQUIRED action awaiting user decision."""

    confirmation_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    session_id: str
    tool_name: str
    target: Literal["pc", "android", "brain"]
    arguments: dict[str, Any] = Field(default_factory=dict)
    reason: str
    risk_tags: list[str] = Field(default_factory=list)
    spoken_prompt: str
    language: LanguageCode = LanguageCode.EN
    status: Literal["pending", "approved", "denied", "expired"] = "pending"
    created_at: str = Field(default_factory=utc_now_iso)
    expires_at: str
    resolved_at: str | None = None


class WSFrame(BaseModel):
    """Standard JSON WebSocket envelope across Brain, PC, and Android."""

    type: MessageType
    message_id: str = Field(default_factory=lambda: uuid4().hex)
    timestamp: str = Field(default_factory=utc_now_iso)
    payload: dict[str, Any] = Field(default_factory=dict)


class CommandRequest(BaseModel):
    """REST request for executing a text/transcribed command."""

    text: str = Field(..., min_length=1, max_length=4000)
    session_id: str = Field(default="default", min_length=1, max_length=120)
    source_device: DeviceType = DeviceType.PC
    language_hint: LanguageCode | None = None
    synthesize_audio: bool = False


class CommandResponse(BaseModel):
    """REST response returned by Brain after routing/execution."""

    session_id: str
    language: LanguageCode
    reply_text: str
    status: Literal["completed", "confirmation_required", "error"]
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    pending_confirmation: ConfirmationRecord | None = None
    client_actions: list[dict[str, Any]] = Field(default_factory=list)
    audio_base64: str | None = None
    audio_codec: str | None = None
    error: str | None = None


class ConfirmationDecisionRequest(BaseModel):
    """Explicit approve/deny payload for a pending confirmation."""

    approved: bool
    decided_by: str = "user"
