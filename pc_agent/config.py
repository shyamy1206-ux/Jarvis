"""Environment-backed settings for the Windows PC Agent."""

from __future__ import annotations

import logging
import os

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from shared.app_paths import is_packaged

logger = logging.getLogger(__name__)

DEFAULT_CLOUD_BRAIN_URL = "https://jarvis-brain-ze5i.onrender.com"


class PCAgentSettings(BaseSettings):
    """Settings loaded from .env or environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    jarvis_auth_token: str = Field(default="", alias="JARVIS_AUTH_TOKEN")
    cloud_brain_url: str = Field(default=DEFAULT_CLOUD_BRAIN_URL, alias="CLOUD_BRAIN_URL")
    jarvis_brain_url: str = Field(default="", alias="JARVIS_BRAIN_URL")
    jarvis_brain_ws_url: str = Field(default="ws://127.0.0.1:8000/ws/agent", alias="JARVIS_BRAIN_WS_URL")
    jarvis_brain_http_url: str = Field(default="http://127.0.0.1:8000", alias="JARVIS_BRAIN_HTTP_URL")
    jarvis_pc_device_id: str = Field(default="pc", alias="JARVIS_PC_DEVICE_ID")
    jarvis_wake_word: str = Field(default="jarvis", alias="JARVIS_WAKE_WORD")
    jarvis_mic_sample_rate: int = Field(default=16000, alias="JARVIS_MIC_SAMPLE_RATE")
    jarvis_command_timeout_seconds: int = Field(default=30, alias="JARVIS_COMMAND_TIMEOUT_SECONDS")
    jarvis_playwright_headless: bool = Field(default=False, alias="JARVIS_PLAYWRIGHT_HEADLESS")
    jarvis_shared_dir: str = Field(default="data/shared", alias="JARVIS_SHARED_DIR")


def normalize_brain_urls(raw_url: str) -> tuple[str, str]:
    """Normalize a cloud or local Brain URL into ``(http_base_url, ws_agent_url)``.

    Handles ``https://``, ``http://``, ``wss://``, ``ws://``, trailing slashes,
    and strips an accidental ``/ws/...`` suffix.
    """
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return "", ""
    lowered = cleaned.lower()
    if lowered.startswith("wss://"):
        http_base = "https://" + cleaned[6:]
    elif lowered.startswith("ws://"):
        http_base = "http://" + cleaned[5:]
    elif lowered.startswith("https://") or lowered.startswith("http://"):
        http_base = cleaned
    else:
        http_base = "https://" + cleaned
    if "/ws/" in http_base:
        http_base = http_base.split("/ws/", 1)[0]
    http_base = http_base.rstrip("/")
    if http_base.lower().startswith("https://") and http_base.endswith(":8000"):
        http_base = http_base[:-5]
    ws_base = "wss://" + http_base[8:] if http_base.lower().startswith("https://") else "ws://" + http_base[7:]
    return http_base, f"{ws_base}/ws/agent"


def resolve_active_auth_token(env_token: str = "") -> str:
    """Resolve ``JARVIS_AUTH_TOKEN`` from the same source as ``brain/server.py``.

    Priority matches ``brain/server.py``:
    - Packaged build: OS keyring / ``settings.json`` first, then env / ``.env``.
    - Dev build: explicit env / ``.env`` first, then OS keyring / ``settings.json``.
    """
    cleaned_env = (env_token or os.environ.get("JARVIS_AUTH_TOKEN", "")).strip()
    store_token = ""
    try:
        from brain.app_settings import AppSettingsStore

        store = AppSettingsStore()
        store_token = (store.data.jarvis_auth_token or "").strip()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not read AppSettingsStore for auth token: %s", exc)

    if is_packaged():
        return store_token or cleaned_env
    return cleaned_env or store_token


def resolve_pc_agent_settings(
    base: PCAgentSettings | None = None,
    *,
    brain_ws_url: str | None = None,
    brain_http_url: str | None = None,
    cloud_brain_url: str | None = None,
) -> PCAgentSettings:
    """Return ``PCAgentSettings`` with auth token and optional cloud URL synced."""
    cfg = base if base is not None else PCAgentSettings()
    token = resolve_active_auth_token(cfg.jarvis_auth_token)
    updates: dict[str, str] = {}
    if token != cfg.jarvis_auth_token:
        updates["jarvis_auth_token"] = token
    eff_cloud = (cloud_brain_url or cfg.cloud_brain_url or cfg.jarvis_brain_url or "").strip()
    if eff_cloud and not brain_ws_url and not brain_http_url:
        norm_http, norm_ws = normalize_brain_urls(eff_cloud)
        if norm_http and norm_ws:
            updates["jarvis_brain_http_url"] = norm_http
            updates["jarvis_brain_ws_url"] = norm_ws
    if brain_ws_url:
        updates["jarvis_brain_ws_url"] = brain_ws_url
    if brain_http_url:
        updates["jarvis_brain_http_url"] = brain_http_url
    return cfg.model_copy(update=updates) if updates else cfg
