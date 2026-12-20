"""Tests for app-ready JARVIS core: app paths, settings.json store, QR pairing, and tool wiring."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from brain.app_settings import (
    DEFAULT_FEATURE_TOGGLES,
    AppSettingsStore,
    build_android_pairing_payload,
    build_local_android_pairing,
    mask_secret,
)
from brain.config import Settings
from brain.llm import ALL_VOICE_TOOL_SPECS, VoiceLLMAgent
from brain.qr_svg import build_svg_qr_data_uri, encode_qr_matrix
from brain.server import create_app
from shared.app_paths import (
    ENV_APP_DATA_OVERRIDE,
    ensure_app_data_layout,
    get_app_data_dir,
    get_backups_dir,
    get_db_path,
    get_logs_dir,
    get_project_files_dir,
    get_repo_root,
    get_resource_path,
    get_settings_path,
    get_skills_dir,
)
from shared.safety import ToolTier


def test_resource_path_dev_and_pyinstaller(monkeypatch, tmp_path: Path) -> None:
    """get_resource_path resolves repo root in dev mode and sys._MEIPASS when packaged."""
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    dev_path = get_resource_path("brain/dashboard/index.html")
    assert dev_path == get_repo_root() / "brain/dashboard/index.html"
    assert dev_path.is_file()

    bundle_dir = tmp_path / "meipass_bundle"
    bundle_dir.mkdir()
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle_dir), raising=False)
    assert get_resource_path("brain/dashboard/index.html") == bundle_dir / "brain/dashboard/index.html"


def test_localappdata_jarvis_paths_when_packaged(monkeypatch, tmp_path: Path) -> None:
    """When frozen/packaged, all user-writable files live inside %LOCALAPPDATA%\\Jarvis."""
    fake_local = tmp_path / "LocalAppData"
    monkeypatch.delenv(ENV_APP_DATA_OVERRIDE, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(fake_local))
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    expected_root = fake_local / "Jarvis"
    layout = ensure_app_data_layout()
    assert get_app_data_dir() == expected_root
    assert get_db_path() == expected_root / "jarvis_memory.db"
    assert get_settings_path() == expected_root / "settings.json"
    assert get_logs_dir() == expected_root / "logs"
    assert get_backups_dir() == expected_root / "backups"
    assert get_skills_dir() == expected_root / "skills"
    assert get_project_files_dir() == expected_root / "ProjectFiles"
    for p in layout.values():
        if p.name.endswith((".db", ".json")):
            assert p.parent.is_dir()
        else:
            assert p.is_dir()


def test_dev_mode_keeps_backward_compatible_db_path(monkeypatch) -> None:
    """In dev mode (not frozen), DB defaults back to <repo>/data/jarvis_memory.db."""
    monkeypatch.delenv(ENV_APP_DATA_OVERRIDE, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert get_app_data_dir(create=False) == get_repo_root()
    assert get_db_path(create_parent=False) == get_repo_root() / "data" / "jarvis_memory.db"


def test_settings_store_save_load_masking_and_corrupt_recovery(tmp_path: Path) -> None:
    """settings.json saves atomically, masks keys, preserves values, and survives corrupt JSON."""
    settings_file = tmp_path / "Jarvis" / "settings.json"
    store = AppSettingsStore(settings_file)
    assert store.data.setup_completed is False
    assert store.data.ai_brain_mode == "cloud"
    assert store.data.gemini_model == "gemini-3.5-flash-lite"
    assert set(DEFAULT_FEATURE_TOGGLES.keys()) == {
        "wake_word",
        "floating_voice_orb",
        "silent_hotkey_alt_j",
        "project_library_auto_search",
        "background_workers",
        "roommate_wifi_hub",
        "meeting_scribe",
    }

    store.update(
        {
            "setup_completed": True,
            "ai_brain_mode": "ollama",
            "gemini_api_key": "AIzaSyFakeKeyForTesting1234",
            "sarvam_api_key": "sk_sarvam_test_9876",
            "preferred_languages": ["en", "mr"],
            "personality_mode": "Study Buddy",
            "features": {"wake_word": True, "roommate_wifi_hub": True},
        }
    )
    assert settings_file.is_file()

    # Reload from disk
    reloaded = AppSettingsStore(settings_file)
    assert reloaded.data.setup_completed is True
    assert reloaded.data.ai_brain_mode == "ollama"
    assert reloaded.data.preferred_languages == ["en", "mr"]
    assert reloaded.data.personality_mode == "study_buddy"
    assert reloaded.data.features["wake_word"] is True
    assert reloaded.data.features["roommate_wifi_hub"] is True
    assert reloaded.data.features["meeting_scribe"] is True

    # Public dict MUST mask raw API keys
    pub = reloaded.to_public_dict()
    assert pub["gemini_api_key_set"] is True
    assert pub["gemini_api_key_masked"] == mask_secret("AIzaSyFakeKeyForTesting1234")
    assert "AIzaSyFakeKeyForTesting1234" not in json.dumps(pub)
    assert "sk_sarvam_test_9876" not in json.dumps(pub)

    # Sending masked string or blank preserves existing secret; clear flag removes it
    reloaded.update({"gemini_api_key": pub["gemini_api_key_masked"], "sarvam_api_key": ""})
    assert reloaded.data.gemini_api_key == "AIzaSyFakeKeyForTesting1234"
    assert reloaded.data.sarvam_api_key == "sk_sarvam_test_9876"

    reloaded.update({"clear_sarvam_api_key": True})
    assert reloaded.data.sarvam_api_key == ""

    # Upgrade legacy gemini-2.5-flash safely on load
    raw = json.loads(settings_file.read_text(encoding="utf-8"))
    raw["gemini_model"] = "gemini-2.5-flash"
    settings_file.write_text(json.dumps(raw), encoding="utf-8")
    assert AppSettingsStore(settings_file).data.gemini_model == "gemini-3.5-flash-lite"

    # Recover cleanly from corrupt JSON
    settings_file.write_text("{not valid json!!!", encoding="utf-8")
    recovered = AppSettingsStore(settings_file)
    assert recovered.data.ai_brain_mode == "cloud"
    assert recovered.data.setup_completed is False


def test_qr_pairing_payload_and_svg_generation() -> None:
    """QR pairing encodes server URL + auth token and produces a valid SVG QR data URI."""
    pairing = build_android_pairing_payload(
        server_url="http://192.168.1.42:8000/",
        auth_token="tok_pair_test_xyz",
    )
    assert pairing["server_url"] == "http://192.168.1.42:8000"
    assert pairing["auth_token"] == "tok_pair_test_xyz"

    decoded = json.loads(pairing["payload"])
    assert decoded["type"] == "jarvis_pair"
    assert decoded["url"] == "http://192.168.1.42:8000"
    assert decoded["token"] == "tok_pair_test_xyz"

    qr = pairing["qr"]
    assert qr["format"] == "svg"
    assert qr["data_uri"].startswith("data:image/svg+xml;base64,")
    svg_text = base64.b64decode(qr["data_uri"].split(",", 1)[1]).decode("utf-8")
    assert "<svg" in svg_text and "<path" in svg_text

    # Matrix dimensions must follow ISO/IEC 18004 (17 + 4*version)
    matrix = encode_qr_matrix(pairing["payload"])
    size = len(matrix)
    assert size >= 21 and (size - 17) % 4 == 0
    assert all(len(row) == size for row in matrix)
    assert build_svg_qr_data_uri("hello-jarvis").startswith("data:image/svg+xml;base64,")

    local_pair = build_local_android_pairing(port=8123, auth_token="abc123", ip_override="10.0.0.5")
    assert local_pair["server_url"] == "http://10.0.0.5:8123"


def test_full_potential_tools_default_model_and_safety_locks() -> None:
    """Default model is gemini-3.5-flash-lite and core/advanced tools obey safety tiers."""
    default_cfg = Settings()
    assert default_cfg.gemini_model == "gemini-3.5-flash-lite"
    assert "gemini-2.5-flash" not in default_cfg.gemini_model

    required_tools = {
        # PC control
        "open_application", "get_battery_and_cpu", "run_powershell", "lock_or_shutdown", "delete_file",
        # Memory + temporal graph
        "remember_fact", "recall_facts", "forget_fact", "record_fact_update", "ask_fact_history",
        # ProjectFiles search
        "read_project_document", "search_project_knowledge",
        # Skills
        "draft_new_skill", "list_skills", "delete_skill",
        # Background workers
        "start_background_job", "check_background_jobs", "cancel_background_job",
        # Sandbox math/charts
        "run_analysis_script",
        # Meeting scribe
        "start_meeting", "stop_meeting", "save_meeting_action_items",
        # Camera/screen vision
        "explain_my_screen",
        # Hardware serial/MQTT
        "list_serial_ports", "read_serial_snapshot", "send_serial_command",
        "get_sensor_readings", "set_sensor_alert", "publish_device_command",
    }
    assert required_tools.issubset(ALL_VOICE_TOOL_SPECS.keys())

    confirm_locked = {
        "run_powershell", "lock_or_shutdown", "delete_file", "forget_fact",
        "draft_new_skill", "delete_skill", "save_meeting_action_items",
        "send_serial_command", "publish_device_command",
    }
    for name in confirm_locked:
        assert ALL_VOICE_TOOL_SPECS[name].safety_level == ToolTier.CONFIRM_REQUIRED

    safe_tools = {
        "get_current_time", "open_application", "recall_facts", "ask_fact_history",
        "search_project_knowledge", "list_skills", "check_background_jobs",
        "run_analysis_script", "list_serial_ports", "get_sensor_readings",
    }
    for name in safe_tools:
        assert ALL_VOICE_TOOL_SPECS[name].safety_level == ToolTier.SAFE


async def test_voice_agent_respects_ollama_brain_mode(tmp_path: Path) -> None:
    """When settings.json selects Ollama, VoiceLLMAgent routes locally without calling Gemini."""
    store = AppSettingsStore(tmp_path / "settings.json")
    store.update({"ai_brain_mode": "ollama"})
    cfg = Settings(GEMINI_API_KEY="should-not-be-used", JARVIS_DB_PATH=str(tmp_path / "m.db"))

    class _BoomClient:
        models = SimpleNamespace(generate_content=lambda **_kw: (_ for _ in ()).throw(AssertionError("Gemini called!")))

    from brain.offline import OfflineDecision

    class _FakeOffline:
        async def route(self, user_text: str, *, memory_context: str = "") -> OfflineDecision:
            return OfflineDecision(reply_text="Local Ollama reply.", offline_mode=True)

    agent = VoiceLLMAgent(
        settings=cfg,
        genai_client=_BoomClient(),
        offline_fallback=_FakeOffline(),
        app_settings_store=store,
    )
    res = await agent.generate_reply("Hello Jarvis")
    assert res.offline_mode is True
    assert "Ollama" in res.assistant_text or "Local" in res.assistant_text


def test_dashboard_settings_endpoints_and_ui_elements(tmp_path: Path) -> None:
    """Dashboard serves Settings tab, Setup Wizard, and QR pairing endpoints cleanly."""
    store = AppSettingsStore(tmp_path / "settings.json")
    cfg = Settings(
        GEMINI_API_KEY="",
        SARVAM_API_KEY="",
        JARVIS_AUTH_TOKEN="",
        JARVIS_DB_PATH=str(tmp_path / "app.db"),
    )
    app = create_app(settings=cfg, app_settings_store=store)
    with TestClient(app) as client:
        html_resp = client.get("/dashboard")
        assert html_resp.status_code == 200
        html = html_resp.text
        assert 'id="tabSettings"' in html
        assert 'id="setupWizardModal"' in html
        assert "Pair Android Phone" in html
        assert "Cloud (Gemini 3.5 Flash-lite + Sarvam)" in html
        assert "Offline Local (Ollama)" in html
        assert "GEMINI_API_KEY" in html
        assert "SARVAM_API_KEY" in html

        # GET settings
        s_resp = client.get("/api/dashboard/settings")
        assert s_resp.status_code == 200
        assert s_resp.json()["zero_env_ready"] is True

        # POST settings updates persisted file and live config
        u_resp = client.post(
            "/api/dashboard/settings",
            json={
                "setup_completed": True,
                "ai_brain_mode": "cloud",
                "gemini_api_key": "test-live-gemini-9999",
                "preferred_languages": ["en", "hi"],
                "personality_mode": "demo_mode",
                "features": {"wake_word": True, "meeting_scribe": False},
            },
        )
        assert u_resp.status_code == 200
        body = u_resp.json()
        assert body["setup_completed"] is True
        assert body["gemini_api_key_set"] is True
        assert "test-live-gemini-9999" not in json.dumps(body)
        assert body["preferred_languages"] == ["en", "hi"]
        assert body["personality_mode"] == "demo_mode"
        assert body["features"]["wake_word"] is True
        assert body["features"]["meeting_scribe"] is False
        assert cfg.gemini_api_key == "test-live-gemini-9999"

        # GET pairing QR with ensure_token=true auto-creates a token for Android pairing
        qr_resp = client.get("/api/dashboard/pairing-qr?ensure_token=true&ip_override=192.168.0.50")
        assert qr_resp.status_code == 200
        qr_body = qr_resp.json()
        assert qr_body["auth_configured"] is True
        assert qr_body["server_url"] == "http://192.168.0.50:8000"
        assert qr_body["qr"]["data_uri"].startswith("data:image/svg+xml;base64,")
        parsed_qr = json.loads(qr_body["payload"])
        assert parsed_qr["url"] == "http://192.168.0.50:8000"
        assert parsed_qr["token"] == qr_body["auth_token"]
