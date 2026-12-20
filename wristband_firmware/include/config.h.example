#pragma once

// ============================================================
// JARVIS Wristband Configuration (Seeed Studio XIAO ESP32S3)
// Copy this file to include/config.h and fill in your values.
// NEVER commit include/config.h with real secrets.
// ============================================================

// --- Wi-Fi ---
#define WIFI_SSID               "YOUR_WIFI_SSID"
#define WIFI_PASSWORD           "YOUR_WIFI_PASSWORD"
#define WIFI_CONNECT_TIMEOUT_MS 15000

// --- JARVIS Brain WebSocket Endpoint ---
// Example over Tailscale or LAN:
#define JARVIS_WS_HOST          "192.168.1.100"
#define JARVIS_WS_PORT          8000
#define JARVIS_WS_PATH          "/ws/voice?client=wristband"
#define JARVIS_WS_USE_TLS       false
#define JARVIS_AUTH_TOKEN       "REPLACE_WITH_JARVIS_AUTH_TOKEN"

// --- Audio Settings (16kHz, 16-bit mono PCM) ---
#define AUDIO_SAMPLE_RATE       16000
#define AUDIO_BITS_PER_SAMPLE   16
#define AUDIO_CHANNELS          1
#define MAX_RECORD_SECONDS      10
#define RECORD_BUFFER_BYTES     (AUDIO_SAMPLE_RATE * 2 * MAX_RECORD_SECONDS) // 320 KB in PSRAM
#define MAX_PLAYBACK_BYTES      (AUDIO_SAMPLE_RATE * 2 * 15)                 // 480 KB in PSRAM

// --- Power Saving ---
#define INACTIVITY_SLEEP_MS     30000

// --- Wake-on-LAN (double-press PTT button) ---
#define PC_MAC_ADDRESS          "AA:BB:CC:DD:EE:FF"
#define WOL_BROADCAST_IP        "192.168.1.255"
#define WOL_UDP_PORT            9
#define DOUBLE_PRESS_WINDOW_MS  400
#define WOL_HEALTH_TIMEOUT_MS   30000

// --- GPIO Pins (Seeed Studio XIAO ESP32S3) ---
// D0 (GPIO 1) is RTC-capable so it wakes the ESP32-S3 from deep sleep.
#define PIN_PTT_BUTTON          1    // D0 — Tactile Push-to-Talk button to GND (INPUT_PULLUP)
#define PIN_HAPTIC_MOTOR        2    // D1 — NPN/MOSFET gate driving vibration motor
#define PIN_ONBOARD_LED         21   // Built-in yellow user LED (active LOW on XIAO ESP32S3)

// INMP441 I2S Digital Microphone (RX on I2S_NUM_0)
// Tie INMP441 L/R pin to GND for Left channel mono capture.
#define PIN_MIC_SCK             3    // D2 — BCLK / SCK
#define PIN_MIC_WS              4    // D3 — LRCLK / WS
#define PIN_MIC_SD              5    // D4 — DATA OUT from INMP441

// MAX98357A I2S Amplifier (TX on I2S_NUM_1)
// Power MAX98357A VIN from BAT+/5V rail, NOT from 3V3 regulator.
#define PIN_SPK_BCLK            6    // D5 — BCLK
#define PIN_SPK_LRC             7    // D8 — LRC / LRCLK
#define PIN_SPK_DIN             8    // D9 — DIN
#define PIN_SPK_SD              9    // D10 — Shutdown/Mute pin (LOW = mute/off, HIGH = active)
