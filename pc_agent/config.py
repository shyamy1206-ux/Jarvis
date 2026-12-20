"""Environment-backed settings for the Windows PC Agent."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class PCAgentSettings(BaseSettings):
    """Settings loaded from .env or environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    jarvis_auth_token: str = Field(default="", alias="JARVIS_AUTH_TOKEN")
    jarvis_brain_ws_url: str = Field(default="ws://127.0.0.1:8000/ws/agent", alias="JARVIS_BRAIN_WS_URL")
    jarvis_brain_http_url: str = Field(default="http://127.0.0.1:8000", alias="JARVIS_BRAIN_HTTP_URL")
    jarvis_pc_device_id: str = Field(default="pc", alias="JARVIS_PC_DEVICE_ID")
    jarvis_wake_word: str = Field(default="jarvis", alias="JARVIS_WAKE_WORD")
    jarvis_mic_sample_rate: int = Field(default=16000, alias="JARVIS_MIC_SAMPLE_RATE")
    jarvis_command_timeout_seconds: int = Field(default=30, alias="JARVIS_COMMAND_TIMEOUT_SECONDS")
    jarvis_playwright_headless: bool = Field(default=False, alias="JARVIS_PLAYWRIGHT_HEADLESS")
    jarvis_shared_dir: str = Field(default="data/shared", alias="JARVIS_SHARED_DIR")
