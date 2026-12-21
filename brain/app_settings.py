"""GUI-driven persistent settings.json store for zero-.env JARVIS configuration."""

from __future__ import annotations

import json
import logging
import secrets
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from brain.field_mode import build_qr_data_uri, detect_local_ip
from brain.ntfy_bridge import (
    DEFAULT_NTFY_SERVER_URL,
    generate_ntfy_topic,
    is_weak_ntfy_topic,
    normalize_callback_base_url,
    normalize_ntfy_server_url,
)
from brain.postgres_store import PostgresConnection, is_postgres_url
from brain.tts_stream import DEFAULT_V4_FLASH_SPEAKER, resolve_v4_flash_speaker
from shared.app_paths import get_settings_path
from shared.protocol import utc_now_iso
from shared.secrets_store import SecretsStore

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_LIVE_MODEL = "gemini-live-1"
DEFAULT_BROWSER_COMPUTER_USE_MODEL = "gemini-3.8-flash"
_RETIRED_LIVE_PREFIXES = ("gemini-2.0", "gemini-2.5", "gemini-1.5", "gemini-1.0")


def normalize_gemini_live_model(raw: str | None) -> str:
    """Normalize configured Live model and reject retired Gemini 2.0/2.5 preview Live models."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return DEFAULT_GEMINI_LIVE_MODEL
    lowered = cleaned.lower()
    if any(lowered.startswith(prefix) for prefix in _RETIRED_LIVE_PREFIXES) or (
        "preview" in lowered and "live" in lowered
    ):
        logger.warning("Replacing retired Gemini Live model '%s' with '%s'.", cleaned, DEFAULT_GEMINI_LIVE_MODEL)
        return DEFAULT_GEMINI_LIVE_MODEL
    return cleaned
VALID_AI_MODES = frozenset({"cloud", "ollama"})
VALID_LANGUAGES = frozenset({"en", "mr", "hi"})
VALID_PERSONALITY_MODES = frozenset({"default", "study_buddy", "demo_mode"})

DEFAULT_FEATURE_TOGGLES: dict[str, bool] = {
    "wake_word": True,
    "floating_voice_orb": False,
    "silent_hotkey_alt_j": True,
    "project_library_auto_search": True,
    "background_workers": True,
    "roommate_wifi_hub": False,
    "meeting_scribe": True,
}


def mask_secret(value: str) -> str:
    """Mask an API key or token for safe UI display (never returns full key)."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if len(raw) <= 6:
        return "•" * len(raw)
    return "•" * 8 + raw[-4:]


def _normalize_languages(langs: Any) -> list[str]:
    if not isinstance(langs, list):
        return ["en", "mr", "hi"]
    cleaned: list[str] = []
    for item in langs:
        code = str(item or "").strip().lower()
        if code in VALID_LANGUAGES and code not in cleaned:
            cleaned.append(code)
    return cleaned or ["en"]


def _normalize_personality(mode: Any) -> str:
    raw = str(mode or "default").strip().lower().replace(" ", "_")
    aliases = {
        "study": "study_buddy",
        "demo": "demo_mode",
        "default_assistant": "default",
    }
    raw = aliases.get(raw, raw)
    return raw if raw in VALID_PERSONALITY_MODES else "default"


def _normalize_features(raw: Any) -> dict[str, bool]:
    merged = dict(DEFAULT_FEATURE_TOGGLES)
    if isinstance(raw, dict):
        for key in DEFAULT_FEATURE_TOGGLES:
            if key in raw:
                merged[key] = bool(raw[key])
    return merged


def _normalize_hhmm(raw: Any, default: str) -> str:
    """Normalize an HH:MM 24-hour time string safely."""
    text = str(raw or default).strip()
    parts = text.split(":")
    if len(parts) != 2:
        return default
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return default
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return f"{hour:02d}:{minute:02d}"
    return default


@dataclass
class AppSettingsData:
    """Serializable user preferences saved in ``settings.json``."""

    setup_completed: bool = False
    ai_brain_mode: str = "cloud"  # "cloud" | "ollama"
    gemini_api_key: str = ""
    sarvam_api_key: str = ""
    jarvis_auth_token: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    gemini_live_model: str = DEFAULT_GEMINI_LIVE_MODEL
    store_interactions: bool = True
    experimental_browser_control: bool = False
    browser_computer_use_model: str = DEFAULT_BROWSER_COMPUTER_USE_MODEL
    sarvam_tts_speaker: str = DEFAULT_V4_FLASH_SPEAKER
    always_speak_replies: bool = True
    quiet_mode: bool = False
    ask_before_lock_sleep: bool = False
    wake_word_sensitivity: float = 0.5
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"
    preferred_languages: list[str] = field(default_factory=lambda: ["en", "mr", "hi"])
    personality_mode: str = "default"
    features: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_FEATURE_TOGGLES))
    proactive_briefing_enabled: bool = True
    briefing_time: str = "08:00"
    dnd_enabled: bool = True
    dnd_start: str = "22:00"
    dnd_end: str = "07:00"
    ntfy_enabled: bool = False
    ntfy_server_url: str = DEFAULT_NTFY_SERVER_URL
    ntfy_topic: str = ""
    ntfy_token: str = ""
    ntfy_callback_base_url: str = ""


class AppSettingsStore:
    """Thread-safe JSON persistence layer for ``settings.json`` with secret masking."""

    def __init__(
        self,
        settings_path: str | Path | None = None,
        *,
        secrets_store: SecretsStore | None = None,
        database_url: str | None = None,
    ) -> None:
        self.path = Path(settings_path) if settings_path is not None else get_settings_path()
        self.secrets = secrets_store or SecretsStore()
        self.database_url = (database_url or "").strip()
        self._pg: PostgresConnection | None = None
        if is_postgres_url(self.database_url):
            self.backend = "postgres"
            self._pg = PostgresConnection(self.database_url)
            self._pg.execute_script(
                [
                    """
                    CREATE TABLE IF NOT EXISTS jarvis_settings (
                        key TEXT PRIMARY KEY,
                        value_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                ]
            )
        else:
            self.backend = "json"
        self._lock = threading.Lock()
        self.data = AppSettingsData()
        self.load()

    def load(self) -> AppSettingsData:
        """Load settings from PostgreSQL (when configured) or ``settings.json`` safely."""
        with self._lock:
            raw: dict[str, Any] | None = None
            if self._pg is not None:
                try:
                    row = self._pg.fetchone(
                        "SELECT value_json FROM jarvis_settings WHERE key = %s",
                        ("default",),
                    )
                    if row is None:
                        self.data = AppSettingsData()
                        return self.data
                    parsed = json.loads(row["value_json"])
                    if not isinstance(parsed, dict):
                        raise ValueError("jarvis_settings payload must be an object.")
                    raw = parsed
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to load settings from PostgreSQL (%s); using defaults.", exc)
                    self.data = AppSettingsData()
                    return self.data
            else:
                if not self.path.is_file():
                    self.data = AppSettingsData()
                    return self.data
                try:
                    parsed = json.loads(self.path.read_text(encoding="utf-8"))
                    if not isinstance(parsed, dict):
                        raise ValueError("settings.json root must be an object.")
                    raw = parsed
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to load settings.json from %s (%s); using defaults.", self.path, exc)
                    self.data = AppSettingsData()
                    return self.data

            ai_mode = str(raw.get("ai_brain_mode", "cloud")).strip().lower()
            if ai_mode not in VALID_AI_MODES:
                ai_mode = "cloud"

            gemini_model = str(raw.get("gemini_model") or DEFAULT_GEMINI_MODEL).strip()
            if not gemini_model or gemini_model.lower() in {
                "gemini-2.5-flash",
                "gemini-2.5-pro",
                "gemini-4-argon",
            }:
                gemini_model = DEFAULT_GEMINI_MODEL

            gemini_live_model = normalize_gemini_live_model(raw.get("gemini_live_model"))

            self.data = AppSettingsData(
                setup_completed=bool(raw.get("setup_completed", False)),
                ai_brain_mode=ai_mode,
                gemini_api_key=str(raw.get("gemini_api_key") or "").strip(),
                sarvam_api_key=str(raw.get("sarvam_api_key") or "").strip(),
                jarvis_auth_token=str(raw.get("jarvis_auth_token") or "").strip(),
                gemini_model=gemini_model,
                gemini_live_model=gemini_live_model,
                store_interactions=bool(raw.get("store_interactions", True)),
                experimental_browser_control=bool(raw.get("experimental_browser_control", False)),
                browser_computer_use_model=(
                    str(raw.get("browser_computer_use_model") or DEFAULT_BROWSER_COMPUTER_USE_MODEL).strip()
                    or DEFAULT_BROWSER_COMPUTER_USE_MODEL
                ),
                sarvam_tts_speaker=resolve_v4_flash_speaker(raw.get("sarvam_tts_speaker")),
                always_speak_replies=bool(raw.get("always_speak_replies", True)),
                quiet_mode=bool(raw.get("quiet_mode", False)),
                ask_before_lock_sleep=bool(raw.get("ask_before_lock_sleep", False)),
                wake_word_sensitivity=max(0.1, min(1.0, float(raw.get("wake_word_sensitivity", 0.5)))),
                ollama_base_url=str(raw.get("ollama_base_url") or "http://localhost:11434").strip(),
                ollama_model=str(raw.get("ollama_model") or "qwen2.5:7b").strip(),
                preferred_languages=_normalize_languages(raw.get("preferred_languages")),
                personality_mode=_normalize_personality(raw.get("personality_mode")),
                features=_normalize_features(raw.get("features")),
                proactive_briefing_enabled=bool(raw.get("proactive_briefing_enabled", True)),
                briefing_time=_normalize_hhmm(raw.get("briefing_time"), "08:00"),
                dnd_enabled=bool(raw.get("dnd_enabled", True)),
                dnd_start=_normalize_hhmm(raw.get("dnd_start"), "22:00"),
                dnd_end=_normalize_hhmm(raw.get("dnd_end"), "07:00"),
                ntfy_enabled=bool(raw.get("ntfy_enabled", False)),
                ntfy_server_url=normalize_ntfy_server_url(raw.get("ntfy_server_url")),
                ntfy_topic=str(raw.get("ntfy_topic") or "").strip(),
                ntfy_token=str(raw.get("ntfy_token") or "").strip(),
                ntfy_callback_base_url=normalize_callback_base_url(raw.get("ntfy_callback_base_url")),
            )
            if self.secrets.keyring_active:
                # Hydrate secrets from Windows Credential Manager (never stored on disk).
                if not self.data.gemini_api_key:
                    self.data.gemini_api_key = self.secrets.get_secret("GEMINI_API_KEY", fallback_env=False)
                if not self.data.sarvam_api_key:
                    self.data.sarvam_api_key = self.secrets.get_secret("SARVAM_API_KEY", fallback_env=False)
                if not self.data.jarvis_auth_token:
                    self.data.jarvis_auth_token = self.secrets.get_secret("JARVIS_AUTH_TOKEN", fallback_env=False)
                if not self.data.ntfy_topic:
                    self.data.ntfy_topic = self.secrets.get_secret("NTFY_TOPIC", fallback_env=False)
                if not self.data.ntfy_token:
                    self.data.ntfy_token = self.secrets.get_secret("NTFY_TOKEN", fallback_env=False)
            return self.data

    def save(self) -> Path:
        """Atomically persist current settings to PostgreSQL or ``settings.json``."""
        with self._lock:
            payload = asdict(self.data)
            if self._pg is not None:
                # Never persist raw cloud API keys into Postgres either; rely on env vars.
                payload["gemini_api_key"] = ""
                payload["sarvam_api_key"] = ""
                payload["jarvis_auth_token"] = ""
                payload["ntfy_topic"] = ""
                payload["ntfy_token"] = ""
                self._pg.execute_commit(
                    """
                    INSERT INTO jarvis_settings (key, value_json, updated_at)
                    VALUES (%s, %s, %s)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    ("default", json.dumps(payload, ensure_ascii=False), utc_now_iso()),
                )
                return self.path
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.secrets.keyring_active:
                # Persist raw API keys strictly in Windows Credential Manager, never in settings.json.
                self.secrets.set_secret("GEMINI_API_KEY", self.data.gemini_api_key)
                self.secrets.set_secret("SARVAM_API_KEY", self.data.sarvam_api_key)
                self.secrets.set_secret("JARVIS_AUTH_TOKEN", self.data.jarvis_auth_token)
                self.secrets.set_secret("NTFY_TOPIC", self.data.ntfy_topic)
                self.secrets.set_secret("NTFY_TOKEN", self.data.ntfy_token)
                payload["gemini_api_key"] = ""
                payload["sarvam_api_key"] = ""
                payload["jarvis_auth_token"] = ""
                payload["ntfy_topic"] = ""
                payload["ntfy_token"] = ""
            tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp_path.replace(self.path)
            return self.path

    def ensure_auth_token(self, fallback_token: str = "") -> str:
        """Return an active ``JARVIS_AUTH_TOKEN``, generating and saving one if empty."""
        if (fallback_token or "").strip():
            return fallback_token.strip()
        with self._lock:
            if self.data.jarvis_auth_token:
                return self.data.jarvis_auth_token
            token = secrets.token_urlsafe(24)
            self.data.jarvis_auth_token = token
        self.save()
        return token

    def update(self, patch: dict[str, Any]) -> AppSettingsData:
        """Apply partial UI updates safely, preserving masked secrets unless replaced/cleared."""
        with self._lock:
            if "setup_completed" in patch:
                self.data.setup_completed = bool(patch["setup_completed"])

            if "ai_brain_mode" in patch:
                mode = str(patch["ai_brain_mode"] or "cloud").strip().lower()
                if mode not in VALID_AI_MODES:
                    raise ValueError(f"Invalid ai_brain_mode '{mode}'. Expected 'cloud' or 'ollama'.")
                self.data.ai_brain_mode = mode

            if patch.get("clear_gemini_api_key"):
                self.data.gemini_api_key = ""
            elif "gemini_api_key" in patch:
                val = str(patch["gemini_api_key"] or "").strip()
                if val and "•" not in val:
                    self.data.gemini_api_key = val

            if patch.get("clear_sarvam_api_key"):
                self.data.sarvam_api_key = ""
            elif "sarvam_api_key" in patch:
                val = str(patch["sarvam_api_key"] or "").strip()
                if val and "•" not in val:
                    self.data.sarvam_api_key = val

            if patch.get("regenerate_auth_token"):
                self.data.jarvis_auth_token = secrets.token_urlsafe(24)
            elif "jarvis_auth_token" in patch:
                val = str(patch["jarvis_auth_token"] or "").strip()
                if val and "•" not in val:
                    self.data.jarvis_auth_token = val

            if "gemini_model" in patch:
                model = str(patch["gemini_model"] or "").strip()
                if model:
                    self.data.gemini_model = model

            if "gemini_live_model" in patch:
                self.data.gemini_live_model = normalize_gemini_live_model(patch["gemini_live_model"])

            if "store_interactions" in patch:
                self.data.store_interactions = bool(patch["store_interactions"])

            if "experimental_browser_control" in patch:
                self.data.experimental_browser_control = bool(patch["experimental_browser_control"])

            if "browser_computer_use_model" in patch:
                cu_model = str(patch["browser_computer_use_model"] or "").strip()
                if cu_model:
                    self.data.browser_computer_use_model = cu_model

            if "sarvam_tts_speaker" in patch:
                self.data.sarvam_tts_speaker = resolve_v4_flash_speaker(patch["sarvam_tts_speaker"])

            if "always_speak_replies" in patch:
                self.data.always_speak_replies = bool(patch["always_speak_replies"])

            if "quiet_mode" in patch:
                self.data.quiet_mode = bool(patch["quiet_mode"])

            if "ask_before_lock_sleep" in patch:
                self.data.ask_before_lock_sleep = bool(patch["ask_before_lock_sleep"])

            if "wake_word_sensitivity" in patch:
                try:
                    val = float(patch["wake_word_sensitivity"])
                    self.data.wake_word_sensitivity = max(0.1, min(1.0, round(val, 2)))
                except (TypeError, ValueError):
                    pass

            if "ollama_base_url" in patch:
                url = str(patch["ollama_base_url"] or "").strip()
                if url:
                    self.data.ollama_base_url = url

            if "ollama_model" in patch:
                om = str(patch["ollama_model"] or "").strip()
                if om:
                    self.data.ollama_model = om

            if "preferred_languages" in patch:
                self.data.preferred_languages = _normalize_languages(patch["preferred_languages"])

            if "personality_mode" in patch:
                self.data.personality_mode = _normalize_personality(patch["personality_mode"])

            if "features" in patch and isinstance(patch["features"], dict):
                merged = dict(self.data.features)
                for key in DEFAULT_FEATURE_TOGGLES:
                    if key in patch["features"]:
                        merged[key] = bool(patch["features"][key])
                self.data.features = merged

            if "proactive_briefing_enabled" in patch:
                self.data.proactive_briefing_enabled = bool(patch["proactive_briefing_enabled"])
            if "briefing_time" in patch:
                self.data.briefing_time = _normalize_hhmm(patch["briefing_time"], self.data.briefing_time)
            if "dnd_enabled" in patch:
                self.data.dnd_enabled = bool(patch["dnd_enabled"])
            if "dnd_start" in patch:
                self.data.dnd_start = _normalize_hhmm(patch["dnd_start"], self.data.dnd_start)
            if "dnd_end" in patch:
                self.data.dnd_end = _normalize_hhmm(patch["dnd_end"], self.data.dnd_end)

            if "ntfy_enabled" in patch:
                self.data.ntfy_enabled = bool(patch["ntfy_enabled"])
            if "ntfy_server_url" in patch:
                self.data.ntfy_server_url = normalize_ntfy_server_url(patch["ntfy_server_url"])
            if "ntfy_callback_base_url" in patch:
                self.data.ntfy_callback_base_url = normalize_callback_base_url(patch["ntfy_callback_base_url"])

            if patch.get("generate_ntfy_topic"):
                self.data.ntfy_topic = generate_ntfy_topic()
            elif patch.get("clear_ntfy_topic"):
                self.data.ntfy_topic = ""
            elif "ntfy_topic" in patch:
                val = str(patch["ntfy_topic"] or "").strip()
                if val and "•" not in val:
                    self.data.ntfy_topic = val

            if patch.get("clear_ntfy_token"):
                self.data.ntfy_token = ""
            elif "ntfy_token" in patch:
                val = str(patch["ntfy_token"] or "").strip()
                if val and "•" not in val:
                    self.data.ntfy_token = val

        self.save()
        return self.data

    def apply_to_runtime_settings(self, cfg: Any, *, prefer_env: bool = True) -> None:
        """Apply persisted ``settings.json`` values onto a live ``brain.config.Settings`` object.

        In dev mode (``prefer_env=True``), non-empty env/`.env` secrets are kept
        if ``settings.json`` does not have a value saved yet.
        """
        data = self.data
        if data.gemini_api_key and (not prefer_env or not cfg.gemini_api_key):
            cfg.gemini_api_key = data.gemini_api_key
        if data.sarvam_api_key and (not prefer_env or not cfg.sarvam_api_key):
            cfg.sarvam_api_key = data.sarvam_api_key
        if data.jarvis_auth_token and (not prefer_env or not cfg.jarvis_auth_token):
            cfg.jarvis_auth_token = data.jarvis_auth_token
        if data.ollama_base_url:
            cfg.ollama_base_url = data.ollama_base_url
        if data.ollama_model:
            cfg.ollama_model = data.ollama_model
        if data.gemini_model:
            cfg.gemini_model = data.gemini_model
        if data.gemini_live_model and hasattr(cfg, "gemini_live_model"):
            cfg.gemini_live_model = normalize_gemini_live_model(data.gemini_live_model)
        cfg.gemini_store_interactions = bool(data.store_interactions)
        if hasattr(cfg, "experimental_browser_control"):
            cfg.experimental_browser_control = bool(data.experimental_browser_control)
        if data.browser_computer_use_model and hasattr(cfg, "browser_computer_use_model"):
            cfg.browser_computer_use_model = data.browser_computer_use_model
        if data.sarvam_tts_speaker:
            cfg.sarvam_tts_speaker = resolve_v4_flash_speaker(data.sarvam_tts_speaker)
        cfg.always_speak_replies = bool(data.always_speak_replies)
        cfg.quiet_mode = bool(data.quiet_mode)
        if hasattr(cfg, "ask_before_lock_sleep"):
            cfg.ask_before_lock_sleep = bool(data.ask_before_lock_sleep)
        if hasattr(cfg, "ntfy_enabled"):
            cfg.ntfy_enabled = bool(data.ntfy_enabled)
        if hasattr(cfg, "ntfy_server_url") and data.ntfy_server_url:
            cfg.ntfy_server_url = normalize_ntfy_server_url(data.ntfy_server_url)
        if hasattr(cfg, "ntfy_topic") and data.ntfy_topic and (not prefer_env or not cfg.ntfy_topic):
            cfg.ntfy_topic = data.ntfy_topic
        if hasattr(cfg, "ntfy_token") and data.ntfy_token and (not prefer_env or not cfg.ntfy_token):
            cfg.ntfy_token = data.ntfy_token
        if hasattr(cfg, "ntfy_callback_base_url") and data.ntfy_callback_base_url:
            cfg.ntfy_callback_base_url = normalize_callback_base_url(data.ntfy_callback_base_url)

    def to_public_dict(self, *, runtime_cfg: Any | None = None) -> dict[str, Any]:
        """Return a safe, dashboard-ready view of settings with masked secrets."""
        eff_gemini = self.data.gemini_api_key or (getattr(runtime_cfg, "gemini_api_key", "") if runtime_cfg else "")
        eff_sarvam = self.data.sarvam_api_key or (getattr(runtime_cfg, "sarvam_api_key", "") if runtime_cfg else "")
        eff_token = self.data.jarvis_auth_token or (getattr(runtime_cfg, "jarvis_auth_token", "") if runtime_cfg else "")
        eff_ntfy_topic = self.data.ntfy_topic or (getattr(runtime_cfg, "ntfy_topic", "") if runtime_cfg else "")
        eff_ntfy_token = self.data.ntfy_token or (getattr(runtime_cfg, "ntfy_token", "") if runtime_cfg else "")
        eff_ntfy_server = normalize_ntfy_server_url(
            self.data.ntfy_server_url or (getattr(runtime_cfg, "ntfy_server_url", "") if runtime_cfg else "")
        )
        eff_ntfy_cb = normalize_callback_base_url(
            self.data.ntfy_callback_base_url or (getattr(runtime_cfg, "ntfy_callback_base_url", "") if runtime_cfg else "")
        )
        weak_topic, topic_warning = is_weak_ntfy_topic(eff_ntfy_topic) if eff_ntfy_topic else (False, "")
        return {
            "settings_path": str(self.path),
            "setup_completed": self.data.setup_completed,
            "ai_brain_mode": self.data.ai_brain_mode,
            "gemini_model": self.data.gemini_model or DEFAULT_GEMINI_MODEL,
            "gemini_live_model": normalize_gemini_live_model(self.data.gemini_live_model),
            "store_interactions": bool(self.data.store_interactions),
            "experimental_browser_control": bool(self.data.experimental_browser_control),
            "browser_computer_use_model": self.data.browser_computer_use_model or DEFAULT_BROWSER_COMPUTER_USE_MODEL,
            "sarvam_tts_speaker": resolve_v4_flash_speaker(self.data.sarvam_tts_speaker),
            "always_speak_replies": bool(self.data.always_speak_replies),
            "quiet_mode": bool(self.data.quiet_mode),
            "ask_before_lock_sleep": bool(self.data.ask_before_lock_sleep),
            "wake_word_sensitivity": float(self.data.wake_word_sensitivity),
            "ollama_base_url": self.data.ollama_base_url,
            "ollama_model": self.data.ollama_model,
            "gemini_api_key_set": bool(eff_gemini),
            "gemini_api_key_masked": mask_secret(eff_gemini),
            "sarvam_api_key_set": bool(eff_sarvam),
            "sarvam_api_key_masked": mask_secret(eff_sarvam),
            "jarvis_auth_token_set": bool(eff_token),
            "jarvis_auth_token_masked": mask_secret(eff_token),
            "preferred_languages": list(self.data.preferred_languages),
            "personality_mode": self.data.personality_mode,
            "features": dict(self.data.features),
            "proactive_briefing_enabled": bool(self.data.proactive_briefing_enabled),
            "briefing_time": _normalize_hhmm(self.data.briefing_time, "08:00"),
            "dnd_enabled": bool(self.data.dnd_enabled),
            "dnd_start": _normalize_hhmm(self.data.dnd_start, "22:00"),
            "dnd_end": _normalize_hhmm(self.data.dnd_end, "07:00"),
            "ntfy_enabled": bool(self.data.ntfy_enabled),
            "ntfy_server_url": eff_ntfy_server,
            "ntfy_topic_set": bool(eff_ntfy_topic),
            "ntfy_topic_masked": mask_secret(eff_ntfy_topic),
            "ntfy_topic_weak": bool(weak_topic),
            "ntfy_topic_warning": topic_warning,
            "ntfy_token_set": bool(eff_ntfy_token),
            "ntfy_token_masked": mask_secret(eff_ntfy_token),
            "ntfy_callback_base_url": eff_ntfy_cb,
            "zero_env_ready": True,
        }


def build_android_pairing_payload(
    *,
    server_url: str,
    auth_token: str,
    device_label: str = "JARVIS PC Brain",
) -> dict[str, Any]:
    """Build JSON pairing payload + scannable QR data URI for Android app setup."""
    clean_url = (server_url or "").strip().rstrip("/")
    clean_token = (auth_token or "").strip()
    payload_obj = {
        "type": "jarvis_pair",
        "v": 1,
        "url": clean_url,
        "token": clean_token,
        "name": device_label,
    }
    payload_json = json.dumps(payload_obj, separators=(",", ":"), ensure_ascii=True)
    qr = build_qr_data_uri(payload_json)
    return {
        "server_url": clean_url,
        "auth_token": clean_token,
        "payload": payload_json,
        "payload_object": payload_obj,
        "qr": qr,
    }


def build_local_android_pairing(
    *,
    port: int,
    auth_token: str,
    ip_override: str | None = None,
    device_label: str = "JARVIS PC Brain",
) -> dict[str, Any]:
    """Auto-detect local LAN/hotspot IP and return full Android QR pairing info."""
    ip = (ip_override or "").strip() or detect_local_ip()
    server_url = f"http://{ip}:{int(port)}"
    return build_android_pairing_payload(
        server_url=server_url,
        auth_token=auth_token,
        device_label=device_label,
    )
