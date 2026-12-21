"""Structural and safety-policy verification tests for the Kotlin Android project."""

from __future__ import annotations

from pathlib import Path

ANDROID_ROOT = Path(__file__).resolve().parent.parent / "android_agent"


def test_android_project_core_files_exist() -> None:
    required = [
        "settings.gradle.kts",
        "build.gradle.kts",
        "gradle.properties",
        "app/build.gradle.kts",
        "app/src/main/AndroidManifest.xml",
        "app/src/main/res/xml/accessibility_service_config.xml",
        "app/src/main/res/layout/activity_main.xml",
        "app/src/main/res/values/strings.xml",
        "app/src/main/java/com/jarvis/agent/ProtocolModels.kt",
        "app/src/main/java/com/jarvis/agent/SafetyGate.kt",
        "app/src/main/java/com/jarvis/agent/JarvisAccessibilityService.kt",
        "app/src/main/java/com/jarvis/agent/AndroidActionExecutor.kt",
        "app/src/main/java/com/jarvis/agent/JarvisWebSocketClient.kt",
        "app/src/main/java/com/jarvis/agent/JarvisForegroundService.kt",
        "app/src/main/java/com/jarvis/agent/MainActivity.kt",
    ]
    for rel in required:
        assert (ANDROID_ROOT / rel).is_file(), f"Missing Android file: {rel}"


def test_android_manifest_and_safety_gate_rules() -> None:
    manifest = (ANDROID_ROOT / "app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    assert "FOREGROUND_SERVICE" in manifest
    assert "JarvisForegroundService" in manifest
    assert "READ_SMS" not in manifest
    assert "RECEIVE_SMS" not in manifest
    assert "BIND_ACCESSIBILITY_SERVICE" not in manifest
    assert "BIND_NOTIFICATION_LISTENER_SERVICE" not in manifest

    safety_kt = (ANDROID_ROOT / "app/src/main/java/com/jarvis/agent/SafetyGate.kt").read_text(encoding="utf-8")
    for tool in (
        "android_send_sms",
        "android_send_whatsapp",
        "android_place_call",
        "android_upi_payment",
        "android_tap_text",
    ):
        assert tool in safety_kt

    ws_kt = (ANDROID_ROOT / "app/src/main/java/com/jarvis/agent/JarvisWebSocketClient.kt").read_text(encoding="utf-8")
    assert "Authorization" in ws_kt
    assert "Bearer" in ws_kt
    assert "OkHttpClient" in ws_kt

    main_kt = (ANDROID_ROOT / "app/src/main/java/com/jarvis/agent/MainActivity.kt").read_text(encoding="utf-8")
    assert "EncryptedSharedPreferences" in main_kt
