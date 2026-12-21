"""Environment-backed settings for JARVIS Brain (zero hardcoded secrets)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from shared.app_paths import get_db_path, get_shared_dir, is_packaged


def _default_db_path() -> str:
    return str(get_db_path(create_parent=False)) if is_packaged() else "data/jarvis_memory.db"


def _default_shared_dir() -> str:
    return str(get_shared_dir(create=False)) if is_packaged() else "data/shared"


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Secrets (never hardcoded)
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    sarvam_api_key: str = Field(default="", alias="SARVAM_API_KEY")
    jarvis_auth_token: str = Field(default="", alias="JARVIS_AUTH_TOKEN")
    jarvis_pc_token: str = Field(default="", alias="JARVIS_PC_TOKEN")
    jarvis_mobile_token: str = Field(default="", alias="JARVIS_MOBILE_TOKEN")
    jarvis_guest_token: str = Field(default="", alias="JARVIS_GUEST_TOKEN")

    # Environment & Security hardening
    jarvis_env: str = Field(default="development", alias="JARVIS_ENV")
    allow_query_token_auth: bool = Field(default=False, alias="ALLOW_QUERY_TOKEN_AUTH")
    jarvis_rate_limit_per_min: int = Field(default=120, alias="JARVIS_RATE_LIMIT_PER_MIN", ge=1, le=10000)
    jarvis_cors_origins: str = Field(
        default="https://jarvis-brain-ze5i.onrender.com",
        alias="JARVIS_CORS_ORIGINS",
    )

    @property
    def is_production(self) -> bool:
        import os

        if (self.jarvis_env or "").strip().lower() in {"prod", "production"}:
            return True
        return os.environ.get("RENDER", "").strip().lower() in {"true", "1", "yes"}

    # Server
    server_host: str = Field(default="0.0.0.0", alias="SERVER_HOST")
    server_port: int = Field(default=8000, alias="SERVER_PORT", ge=1, le=65535)
    jarvis_host: str = Field(default="0.0.0.0", alias="JARVIS_HOST")
    jarvis_port: int = Field(default=8000, alias="JARVIS_PORT", ge=1, le=65535)
    jarvis_tailscale_ip: str = Field(default="", alias="JARVIS_TAILSCALE_IP")
    database_url: str = Field(default="", alias="DATABASE_URL")
    jarvis_db_path: str = Field(default_factory=_default_db_path, alias="JARVIS_DB_PATH")
    jarvis_log_level: str = Field(default="INFO", alias="JARVIS_LOG_LEVEL")
    jarvis_confirm_ttl_seconds: int = Field(default=60, alias="JARVIS_CONFIRM_TTL_SECONDS", ge=10, le=3600)
    ask_before_lock_sleep: bool = Field(default=False, alias="ASK_BEFORE_LOCK_SLEEP")

    # Gemini (fast default + deep reasoning model + fallback + live model + privacy toggle for server-side history)
    gemini_model: str = Field(default="gemini-3.5-flash-lite", alias="GEMINI_MODEL")
    gemini_deep_model: str = Field(default="gemini-3.6-flash", alias="GEMINI_DEEP_MODEL")
    gemini_fallback_model: str = Field(default="gemini-4-carbon", alias="GEMINI_FALLBACK_MODEL")
    gemini_live_model: str = Field(default="gemini-live-1", alias="GEMINI_LIVE_MODEL")
    gemini_store_interactions: bool = Field(default=True, alias="GEMINI_STORE_INTERACTIONS")
    cloud_timeout_seconds: float = Field(
        default=8.0,
        alias="CLOUD_TIMEOUT_SECONDS",
        ge=1.0,
        le=60.0,
    )

    # Read-Only Screen Eyes & Optional Sandboxed Browser Computer Use
    vision_model: str = Field(default="gemini-3.5-flash-lite", alias="VISION_MODEL")
    experimental_browser_control: bool = Field(default=False, alias="EXPERIMENTAL_BROWSER_CONTROL")
    browser_computer_use_model: str = Field(default="gemini-3.8-flash", alias="BROWSER_COMPUTER_USE_MODEL")
    browser_computer_use_max_steps: int = Field(default=10, alias="BROWSER_COMPUTER_USE_MAX_STEPS", ge=1, le=10)

    # Offline Fallback / Zero-Key Local Brain (Ollama)
    ollama_base_url: str = Field(default="http://localhost:11434", alias="OLLAMA_BASE_URL")
    ollama_model: str = Field(default="qwen2.5:7b", alias="OLLAMA_MODEL")
    ollama_embed_model: str = Field(default="bge-m3", alias="OLLAMA_EMBED_MODEL")

    # Zero-Key Local Voice (faster-whisper + optional IndicConformer ONNX)
    whisper_model: str = Field(default="small", alias="WHISPER_MODEL")
    indic_conformer_onnx_path: str = Field(default="", alias="INDIC_CONFORMER_ONNX_PATH")

    # Vision & OCR Helper (Milestone 10)
    vision_provider: str = Field(default="ollama", alias="VISION_PROVIDER")
    ollama_vision_model: str = Field(default="qwen3-vl:4b", alias="OLLAMA_VISION_MODEL")

    # Offline Voice ID / Speaker Recognition (Milestone 14)
    speaker_id_enabled: bool = Field(default=False, alias="SPEAKER_ID_ENABLED")
    speaker_model_path: str = Field(
        default="models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
        alias="SPEAKER_MODEL_PATH",
    )
    speaker_similarity_threshold: float = Field(
        default=0.65,
        alias="SPEAKER_SIMILARITY_THRESHOLD",
        ge=0.0,
        le=1.0,
    )

    # Full-Duplex Barge-In (Milestone 15)
    live_mode: str = Field(default="local_barge_in", alias="LIVE_MODE")
    barge_in_min_speech_seconds: float = Field(
        default=0.2,
        alias="BARGE_IN_MIN_SPEECH_SECONDS",
        ge=0.05,
        le=2.0,
    )
    echo_guard_enabled: bool = Field(default=True, alias="ECHO_GUARD_ENABLED")

    # Multi-Device Registry & Safe Shared Folder (Milestone 7)
    jarvis_devices_config: str = Field(default="devices.json", alias="JARVIS_DEVICES_CONFIG")
    jarvis_shared_dir: str = Field(default_factory=_default_shared_dir, alias="JARVIS_SHARED_DIR")

    # Home Assistant Smart TV (optional)
    hass_url: str = Field(default="", alias="HASS_URL")
    hass_token: str = Field(default="", alias="HASS_TOKEN")
    hass_mock: bool = Field(default=False, alias="HASS_MOCK")
    hass_exposed_tv_entities: str = Field(
        default="media_player.living_room_tv,media_player.bedroom_tv",
        alias="HASS_EXPOSED_TV_ENTITIES",
    )

    # Local MQTT IoT Bridge (Milestone 20)
    mqtt_broker_host: str = Field(default="127.0.0.1", alias="MQTT_BROKER_HOST")
    mqtt_broker_port: int = Field(default=1883, alias="MQTT_BROKER_PORT", ge=1, le=65535)
    mqtt_topic_prefix: str = Field(default="project/sensors/#", alias="MQTT_TOPIC_PREFIX")
    mqtt_mock: bool = Field(default=False, alias="MQTT_MOCK")
    mqtt_protocol_version: str = Field(default="3.1.1", alias="MQTT_PROTOCOL_VERSION")

    # Physical Robot Bridge (Milestone 43: simulator | esp32_mqtt | ros2_mcp)
    robot_backend: str = Field(default="simulator", alias="ROBOT_BACKEND")
    robot_max_speed_pct: float = Field(default=50.0, alias="ROBOT_MAX_SPEED_PCT", ge=0.0, le=50.0)
    robot_max_duration_sec: float = Field(default=3.0, alias="ROBOT_MAX_DURATION_SEC", gt=0.0, le=3.0)
    robot_max_linear_vel_mps: float = Field(default=0.5, alias="ROBOT_MAX_LINEAR_VEL_MPS", gt=0.0, le=2.0)
    robot_max_angular_vel_rps: float = Field(default=1.0, alias="ROBOT_MAX_ANGULAR_VEL_RPS", gt=0.0, le=3.14)
    robot_lab_mode_duration_sec: float = Field(default=300.0, alias="ROBOT_LAB_MODE_DURATION_SEC", ge=10.0, le=300.0)
    robot_mqtt_topic_cmd: str = Field(default="jarvis/robot/cmd", alias="ROBOT_MQTT_TOPIC_CMD")
    robot_mqtt_topic_servo: str = Field(default="jarvis/robot/servo", alias="ROBOT_MQTT_TOPIC_SERVO")
    robot_mqtt_topic_estop: str = Field(default="jarvis/robot/estop", alias="ROBOT_MQTT_TOPIC_ESTOP")
    robot_ros2_mcp_url: str = Field(default="", alias="ROBOT_ROS2_MCP_URL")
    robot_ros2_mcp_command: str = Field(default="", alias="ROBOT_ROS2_MCP_COMMAND")
    robot_ros2_mcp_args: str = Field(default="", alias="ROBOT_ROS2_MCP_ARGS")
    robot_ros2_cmd_vel_topic: str = Field(default="/cmd_vel", alias="ROBOT_ROS2_CMD_VEL_TOPIC")
    robot_ros2_mcp_tool_twist: str = Field(default="publish_twist", alias="ROBOT_ROS2_MCP_TOOL_TWIST")
    robot_ros2_mcp_tool_servo: str = Field(default="move_servo", alias="ROBOT_ROS2_MCP_TOOL_SERVO")
    robot_ros2_mcp_tool_stop: str = Field(default="emergency_stop", alias="ROBOT_ROS2_MCP_TOOL_STOP")

    # Ambient Room Presence Sensing (Milestone 38)
    radar_mock: bool = Field(default=False, alias="RADAR_MOCK")
    radar_mqtt_topic: str = Field(default="project/room/presence", alias="RADAR_MQTT_TOPIC")
    presence_rules_path: str = Field(default="presence_rules.json", alias="PRESENCE_RULES_PATH")
    wol_laptop_mac: str = Field(default="", alias="WOL_LAPTOP_MAC")
    wol_broadcast_ip: str = Field(default="255.255.255.255", alias="WOL_BROADCAST_IP")
    wol_udp_port: int = Field(default=9, alias="WOL_UDP_PORT", ge=1, le=65535)

    # Temporal Knowledge Graph (Milestone 28)
    graph_backend: str = Field(default="sqlite", alias="GRAPH_BACKEND")

    # Smart Notification Filter (Milestone 33)
    notification_rules_path: str = Field(default="notification_rules.json", alias="NOTIFICATION_RULES_PATH")

    # Biometric Focus & Fatigue Adapter (Milestone 44 - Optional, Non-Medical)
    focus_sense_enabled: bool = Field(default=False, alias="FOCUS_SENSE_ENABLED")
    focus_source: str = Field(default="brainflow", alias="FOCUS_SOURCE")
    focus_board_id: str = Field(default="SYNTHETIC_BOARD", alias="FOCUS_BOARD_ID")
    focus_ble_mac_address: str = Field(default="", alias="FOCUS_BLE_MAC_ADDRESS")
    focus_serial_port: str = Field(default="", alias="FOCUS_SERIAL_PORT")
    focus_hr_mqtt_topic: str = Field(default="project/wearable/hr", alias="FOCUS_HR_MQTT_TOPIC")
    focus_sample_interval_seconds: float = Field(
        default=10.0,
        alias="FOCUS_SAMPLE_INTERVAL_SECONDS",
        ge=0.5,
        le=300.0,
    )
    focus_rules_path: str = Field(default="focus_rules.json", alias="FOCUS_RULES_PATH")
    focus_ema_alpha: float = Field(default=0.3, alias="FOCUS_EMA_ALPHA", ge=0.05, le=1.0)
    focus_raw_buffer_seconds: int = Field(default=30, alias="FOCUS_RAW_BUFFER_SECONDS", ge=5, le=120)

    # Flight Recorder Telemetry (Milestone 35)
    otel_enabled: bool = Field(default=False, alias="OTEL_ENABLED")
    otel_service_name: str = Field(default="jarvis-brain", alias="OTEL_SERVICE_NAME")
    otel_exporter_otlp_endpoint: str = Field(default="", alias="OTEL_EXPORTER_OTLP_ENDPOINT")
    free_tier_daily_tokens: int = Field(default=250000, alias="FREE_TIER_DAILY_TOKENS", ge=1000)

    # Overnight Delegation Runner (Milestone 32)
    overnight_max_steps: int = Field(default=15, alias="OVERNIGHT_MAX_STEPS", ge=1, le=100)
    overnight_max_minutes: int = Field(default=45, alias="OVERNIGHT_MAX_MINUTES", ge=1, le=480)

    # Expressive Local Indian-Language TTS (Milestone 31)
    expressive_tts_backend: str = Field(default="edge_tts", alias="EXPRESSIVE_TTS_BACKEND")
    indic_parler_model: str = Field(default="ai4bharat/indic-parler-tts", alias="INDIC_PARLER_MODEL")
    indic_parler_max_chars_per_chunk: int = Field(
        default=220,
        alias="INDIC_PARLER_MAX_CHARS_PER_CHUNK",
        ge=60,
        le=600,
    )
    expressive_tts_timeout_seconds: float = Field(
        default=12.0,
        alias="EXPRESSIVE_TTS_TIMEOUT_SECONDS",
        ge=0.5,
        le=120.0,
    )
    expressive_tts_cache_size: int = Field(default=128, alias="EXPRESSIVE_TTS_CACHE_SIZE", ge=0, le=1024)
    expressive_tts_min_free_vram_mb: int = Field(
        default=1024,
        alias="EXPRESSIVE_TTS_MIN_FREE_VRAM_MB",
        ge=0,
        le=65536,
    )
    expressive_tts_default_preset: str = Field(default="calm", alias="EXPRESSIVE_TTS_DEFAULT_PRESET")
    indicf5_model: str = Field(default="ai4bharat/IndicF5", alias="INDICF5_MODEL")
    indicf5_ref_audio_path: str = Field(default="", alias="INDICF5_REF_AUDIO_PATH")
    indicf5_ref_text: str = Field(default="", alias="INDICF5_REF_TEXT")
    voice_clone_consent_confirmed: bool = Field(default=False, alias="VOICE_CLONE_CONSENT_CONFIRMED")

    # Sarvam AI
    sarvam_base_url: str = Field(default="https://api.sarvam.ai", alias="SARVAM_BASE_URL")
    sarvam_stt_model: str = Field(default="saaras:v4", alias="SARVAM_STT_MODEL")
    sarvam_stt_mode: str = Field(default="codemix", alias="SARVAM_STT_MODE")
    sarvam_tts_model: str = Field(default="bulbul:v4-flash", alias="SARVAM_TTS_MODEL")
    sarvam_tts_speaker: str = Field(default="roopa_hi_companion", alias="SARVAM_TTS_SPEAKER")
    sarvam_tts_sample_rate: int = Field(default=22050, alias="SARVAM_TTS_SAMPLE_RATE")
    sarvam_tts_codec: str = Field(default="wav", alias="SARVAM_TTS_CODEC")

    # Voice Output Preferences (Always Speak ON by default; Mute / Quiet Mode OFF)
    always_speak_replies: bool = Field(default=True, alias="ALWAYS_SPEAK_REPLIES")
    quiet_mode: bool = Field(default=False, alias="QUIET_MODE")

    # Private ntfy Push Notification & 1-Tap Approval Bridge (OFF by default)
    ntfy_enabled: bool = Field(default=False, alias="NTFY_ENABLED")
    ntfy_server_url: str = Field(default="https://ntfy.sh", alias="NTFY_SERVER_URL")
    ntfy_topic: str = Field(default="", alias="NTFY_TOPIC")
    ntfy_token: str = Field(default="", alias="NTFY_TOKEN")
    ntfy_callback_base_url: str = Field(default="", alias="NTFY_CALLBACK_BASE_URL")

    def ensure_db_parent(self) -> Path:
        """Create parent directory for SQLite database if needed."""
        db_path = Path(self.jarvis_db_path)
        if db_path.parent and str(db_path.parent) not in {".", ""}:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        return db_path


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
