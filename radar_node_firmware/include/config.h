#pragma once

// ============================================================
// JARVIS Ambient Room Presence Node Configuration
// ESP32 + HLK-LD2410 24 GHz mmWave Radar -> Local MQTT
//
// Copy this file to include/config.h and fill in your values.
// NEVER commit include/config.h with real secrets.
// ============================================================

// --- Wi-Fi ---
#define WIFI_SSID               "YOUR_WIFI_SSID"
#define WIFI_PASSWORD           "YOUR_WIFI_PASSWORD"
#define WIFI_RETRY_INTERVAL_MS  5000

// --- Local MQTT Broker (same host as JARVIS Brain / Mosquitto) ---
#define MQTT_BROKER_HOST        "192.168.1.100"
#define MQTT_BROKER_PORT        1883
#define MQTT_CLIENT_ID          "jarvis-radar-room-01"
#define MQTT_USERNAME           ""   // Leave empty if broker allows local anonymous LAN clients
#define MQTT_PASSWORD           ""   // Leave empty if broker allows local anonymous LAN clients
#define MQTT_TOPIC_PRESENCE     "project/room/presence"
#define MQTT_RETRY_INTERVAL_MS  5000

// --- Telemetry Cadence ---
// Publish lightweight JSON presence update every 1 second.
#define PUBLISH_INTERVAL_MS     1000

// --- HLK-LD2410 UART Settings ---
// HardwareSerial2 on standard ESP32 DevKit:
//   ESP32 GPIO 16 (RX2) <- LD2410 TX (3.3V logic)
//   ESP32 GPIO 17 (TX2) -> LD2410 RX (3.3V logic)
// IMPORTANT: Power LD2410 VCC from 5V rail (NOT 3.3V) and share GND!
// Verify your module's TX pin is 3.3V TTL (standard LD2410/B/C are 3.3V TTL;
// use a resistor voltage divider if adapting any 5V-logic variant).
#define LD2410_UART_RX_PIN      16
#define LD2410_UART_TX_PIN      17
#define LD2410_BAUD_RATE        256000

// --- Detection Range Guard (HLK-LD2410 effective range: 0.75 m - 6.0 m) ---
#define LD2410_MIN_RANGE_CM     75
#define LD2410_MAX_RANGE_CM     600

// If no valid radar frame is received within this timeout, fall back to "empty".
#define LD2410_STALE_TIMEOUT_MS 5000

// Optional onboard status LED (GPIO 2 on most ESP32 DevKit boards; set -1 to disable).
#define PIN_STATUS_LED          2
