/**
 * JARVIS Push-to-Talk Wristband Firmware — Seeed Studio XIAO ESP32S3
 *
 * Dual-Core FreeRTOS Architecture:
 *   - Core 0: Wi-Fi connection, auto-reconnect, and authenticated WebSocket (/ws/voice).
 *   - Core 1: INMP441 I2S RX capture (16kHz 16-bit mono into PSRAM) while PTT held,
 *             MAX98357A I2S TX playback with SD-pin click/pop isolation, haptics, and sleep.
 */

#include <Arduino.h>
#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <WebSocketsClient.h>
#include <driver/i2s.h>
#include <esp_heap_caps.h>
#include <esp_sleep.h>
#include <mbedtls/base64.h>

#if __has_include("config.h")
#include "config.h"
#else
#include "config.h.example"
#endif

// Isolated I2S ports to avoid RX/TX switching pops
static constexpr i2s_port_t MIC_I2S_PORT = I2S_NUM_0;
static constexpr i2s_port_t SPK_I2S_PORT = I2S_NUM_1;

enum class WristbandState : uint8_t {
    IDLE = 0,
    RECORDING,
    WAITING_REPLY,
    PLAYING,
};

struct AudioJob {
    size_t length;
};

// Shared FreeRTOS synchronization primitives
static QueueHandle_t g_txQueue = nullptr;
static QueueHandle_t g_rxQueue = nullptr;
static SemaphoreHandle_t g_bufMutex = nullptr;

// PSRAM buffers (never stored on internal heap/stack)
static uint8_t* g_recordBuf = nullptr;
static uint8_t* g_playbackBuf = nullptr;

// Shared state flags
static volatile bool g_wsConnected = false;
static volatile bool g_wifiFailed = false;
static volatile bool g_wakeRequested = false;
static volatile uint32_t g_lastActivityMs = 0;
static WebSocketsClient g_webSocket;

// ---------------- Haptic & LED Helpers ----------------

static inline void setLed(bool on) {
    // Onboard LED on XIAO ESP32S3 is active LOW
    digitalWrite(PIN_ONBOARD_LED, on ? LOW : HIGH);
}

static void hapticPulse(uint16_t onMs, uint16_t offMs = 0, uint8_t count = 1) {
    for (uint8_t i = 0; i < count; ++i) {
        digitalWrite(PIN_HAPTIC_MOTOR, HIGH);
        vTaskDelay(pdMS_TO_TICKS(onMs));
        digitalWrite(PIN_HAPTIC_MOTOR, LOW);
        if (offMs > 0 && i + 1 < count) {
            vTaskDelay(pdMS_TO_TICKS(offMs));
        }
    }
}

// Screen-free haptic feedback patterns (Wave 3):
//   - Listening started:        1 short buzz   (90 ms)
//   - Task completed:           2 quick buzzes (65 ms ON, 70 ms OFF, x2)
//   - Approval required:        1 long buzz    (500 ms)
//   - Wi-Fi / server offline:   3 rapid buzzes (50 ms ON, 50 ms OFF, x3)
static void hapticListeningStarted() { hapticPulse(90, 0, 1); }     // 1 short buzz
static void hapticTaskCompleted()    { hapticPulse(65, 70, 2); }    // 2 quick buzzes
static void hapticApprovalRequired() { hapticPulse(500, 0, 1); }    // 1 long buzz
static void hapticOffline()          { hapticPulse(50, 50, 3); }    // 3 rapid buzzes

// Backward-compatible aliases kept for existing firmware tests
static void hapticRecordStart() { hapticListeningStarted(); }
static void hapticReplyStart()  { hapticTaskCompleted(); }
static void hapticError()       { hapticApprovalRequired(); }

// ---------------- I2S Setup & Click-Free Isolation ----------------

static bool initMicI2S() {
    i2s_config_t cfg = {};
    cfg.mode = static_cast<i2s_mode_t>(I2S_MODE_MASTER | I2S_MODE_RX);
    cfg.sample_rate = AUDIO_SAMPLE_RATE;
    cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT; // INMP441 outputs 24-bit in 32-bit frames
    cfg.channel_format = I2S_CHANNEL_FMT_ONLY_LEFT;
    cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
    cfg.dma_buf_count = 8;
    cfg.dma_buf_len = 256;
    cfg.use_apll = false;

    i2s_pin_config_t pins = {};
    pins.bck_io_num = PIN_MIC_SCK;
    pins.ws_io_num = PIN_MIC_WS;
    pins.data_out_num = I2S_PIN_NO_CHANGE;
    pins.data_in_num = PIN_MIC_SD;

    if (i2s_driver_install(MIC_I2S_PORT, &cfg, 0, nullptr) != ESP_OK) return false;
    if (i2s_set_pin(MIC_I2S_PORT, &pins) != ESP_OK) return false;
    i2s_stop(MIC_I2S_PORT);
    return true;
}

static bool initSpeakerI2S() {
    pinMode(PIN_SPK_SD, OUTPUT);
    digitalWrite(PIN_SPK_SD, LOW); // Keep MAX98357A muted at boot

    i2s_config_t cfg = {};
    cfg.mode = static_cast<i2s_mode_t>(I2S_MODE_MASTER | I2S_MODE_TX);
    cfg.sample_rate = AUDIO_SAMPLE_RATE;
    cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
    cfg.channel_format = I2S_CHANNEL_FMT_ONLY_LEFT;
    cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
    cfg.dma_buf_count = 8;
    cfg.dma_buf_len = 256;
    cfg.use_apll = false;
    cfg.tx_desc_auto_clear = true;

    i2s_pin_config_t pins = {};
    pins.bck_io_num = PIN_SPK_BCLK;
    pins.ws_io_num = PIN_SPK_LRC;
    pins.data_out_num = PIN_SPK_DIN;
    pins.data_in_num = I2S_PIN_NO_CHANGE;

    if (i2s_driver_install(SPK_I2S_PORT, &cfg, 0, nullptr) != ESP_OK) return false;
    if (i2s_set_pin(SPK_I2S_PORT, &pins) != ESP_OK) return false;
    i2s_stop(SPK_I2S_PORT);
    return true;
}

static size_t recordPcmWhileHeld() {
    // Ensure speaker amp stays strictly muted during mic capture
    digitalWrite(PIN_SPK_SD, LOW);
    i2s_stop(SPK_I2S_PORT);
    i2s_zero_dma_buffer(MIC_I2S_PORT);
    i2s_start(MIC_I2S_PORT);

    hapticRecordStart();
    setLed(true);

    size_t totalBytes = 0;
    int32_t raw32[256];
    int16_t pcm16[256];

    while (digitalRead(PIN_PTT_BUTTON) == LOW && totalBytes + sizeof(pcm16) <= RECORD_BUFFER_BYTES) {
        size_t bytesRead = 0;
        esp_err_t err = i2s_read(MIC_I2S_PORT, raw32, sizeof(raw32), &bytesRead, pdMS_TO_TICKS(100));
        if (err == ESP_OK && bytesRead > 0) {
            size_t samples = bytesRead / sizeof(int32_t);
            for (size_t i = 0; i < samples; ++i) {
                pcm16[i] = static_cast<int16_t>(raw32[i] >> 14);
            }
            size_t outBytes = samples * sizeof(int16_t);
            xSemaphoreTake(g_bufMutex, portMAX_DELAY);
            memcpy(g_recordBuf + totalBytes, pcm16, outBytes);
            xSemaphoreGive(g_bufMutex);
            totalBytes += outBytes;
        }
        g_lastActivityMs = millis();
    }

    i2s_stop(MIC_I2S_PORT);
    setLed(false);
    return totalBytes;
}

static void playWavOrPcm(const uint8_t* data, size_t len) {
    if (!data || len == 0) return;

    // Strip standard 44-byte RIFF/WAVE header when present so I2S plays raw PCM samples
    size_t offset = 0;
    if (len > 44 && memcmp(data, "RIFF", 4) == 0 && memcmp(data + 8, "WAVE", 4) == 0) {
        offset = 44;
    }
    const uint8_t* pcmPtr = data + offset;
    size_t pcmLen = len - offset;
    if (pcmLen == 0) return;

    i2s_stop(MIC_I2S_PORT);
    i2s_zero_dma_buffer(SPK_I2S_PORT);
    i2s_start(SPK_I2S_PORT);

    // Unmute MAX98357A only after I2S DMA clock stabilizes to eliminate pop/click
    vTaskDelay(pdMS_TO_TICKS(15));
    digitalWrite(PIN_SPK_SD, HIGH);

    hapticReplyStart();
    setLed(true);

    size_t written = 0;
    const uint8_t* cursor = pcmPtr;
    size_t remaining = pcmLen;
    while (remaining > 0) {
        size_t chunk = remaining > 1024 ? 1024 : remaining;
        i2s_write(SPK_I2S_PORT, cursor, chunk, &written, portMAX_DELAY);
        cursor += written;
        remaining -= written;
        g_lastActivityMs = millis();
    }

    vTaskDelay(pdMS_TO_TICKS(20));
    digitalWrite(PIN_SPK_SD, LOW);
    i2s_zero_dma_buffer(SPK_I2S_PORT);
    i2s_stop(SPK_I2S_PORT);
    setLed(false);
}

// ---------------- WebSocket Callbacks (Core 0) ----------------

static void handleWsEvent(WStype_t type, uint8_t* payload, size_t length) {
    switch (type) {
        case WStype_CONNECTED:
            g_wsConnected = true;
            g_wifiFailed = false;
            g_lastActivityMs = millis();
            Serial.println("[WS] Connected to JARVIS Brain /ws/voice");
            break;

        case WStype_DISCONNECTED:
            g_wsConnected = false;
            Serial.println("[WS] Disconnected");
            break;

        case WStype_TEXT: {
            g_lastActivityMs = millis();
            JsonDocument doc;
            DeserializationError err = deserializeJson(doc, payload, length);
            if (err) {
                Serial.printf("[WS] JSON parse error: %s\n", err.c_str());
                return;
            }
            const char* respType = doc["type"] | "";
            if (strcmp(respType, "error") == 0) {
                Serial.printf("[WS] Brain error: %s\n", doc["error"] | "unknown");
                hapticError();
                return;
            }
            if (strcmp(respType, "approval_required") == 0 || doc["confirmation_required"].as<bool>()) {
                Serial.println("[WS] Approval required on phone/PC");
                hapticApprovalRequired();
            } else if (strcmp(respType, "offline") == 0) {
                Serial.println("[WS] Server/Wi-Fi offline");
                hapticOffline();
                return;
            } else if (strcmp(respType, "task_completed") == 0 || strcmp(respType, "voice_response") == 0) {
                const char* errText = doc["error"] | "";
                if (strlen(errText) == 0 && !doc["audio_base64"].is<const char*>()) {
                    hapticTaskCompleted();
                }
            }
            const char* audioB64 = doc["audio_base64"];
            if (audioB64 && strlen(audioB64) > 0) {
                size_t b64Len = strlen(audioB64);
                size_t decodedLen = 0;
                xSemaphoreTake(g_bufMutex, portMAX_DELAY);
                int rc = mbedtls_base64_decode(
                    g_playbackBuf,
                    MAX_PLAYBACK_BYTES,
                    &decodedLen,
                    reinterpret_cast<const unsigned char*>(audioB64),
                    b64Len
                );
                xSemaphoreGive(g_bufMutex);
                if (rc == 0 && decodedLen > 0) {
                    AudioJob job{decodedLen};
                    xQueueOverwrite(g_rxQueue, &job);
                } else {
                    Serial.printf("[WS] Base64 decode failed (rc=%d)\n", rc);
                }
            }
            break;
        }

        case WStype_BIN: {
            if (length > 0 && length <= MAX_PLAYBACK_BYTES) {
                xSemaphoreTake(g_bufMutex, portMAX_DELAY);
                memcpy(g_playbackBuf, payload, length);
                xSemaphoreGive(g_bufMutex);
                AudioJob job{length};
                xQueueOverwrite(g_rxQueue, &job);
            }
            break;
        }

        default:
            break;
    }
}

static bool connectWiFi() {
    if (WiFi.status() == WL_CONNECTED) return true;
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    uint32_t start = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - start < WIFI_CONNECT_TIMEOUT_MS) {
        vTaskDelay(pdMS_TO_TICKS(250));
    }
    if (WiFi.status() != WL_CONNECTED) {
        g_wifiFailed = true;
        return false;
    }
    g_wifiFailed = false;
    Serial.printf("[WiFi] Connected: %s\n", WiFi.localIP().toString().c_str());
    return true;
}

static bool parseMacBytes(const char* macStr, uint8_t out[6]) {
    unsigned int vals[6];
    if (sscanf(macStr, "%x:%x:%x:%x:%x:%x",
               &vals[0], &vals[1], &vals[2], &vals[3], &vals[4], &vals[5]) != 6 &&
        sscanf(macStr, "%x-%x-%x-%x-%x-%x",
               &vals[0], &vals[1], &vals[2], &vals[3], &vals[4], &vals[5]) != 6) {
        return false;
    }
    for (int i = 0; i < 6; ++i) {
        out[i] = static_cast<uint8_t>(vals[i] & 0xFF);
    }
    return true;
}

static bool wake_laptop() {
    if (!connectWiFi()) {
        hapticOffline();
        return false;
    }

    uint8_t mac[6];
    if (!parseMacBytes(PC_MAC_ADDRESS, mac)) {
        Serial.printf("[WoL] Invalid PC_MAC_ADDRESS: %s\n", PC_MAC_ADDRESS);
        hapticError();
        return false;
    }

    uint8_t packet[102];
    memset(packet, 0xFF, 6);
    for (int i = 0; i < 16; ++i) {
        memcpy(packet + 6 + (i * 6), mac, 6);
    }

    IPAddress broadcastAddr;
    if (!broadcastAddr.fromString(WOL_BROADCAST_IP)) {
        broadcastAddr = IPAddress(255, 255, 255, 255);
    }

    WiFiUDP udp;
    udp.beginPacket(broadcastAddr, WOL_UDP_PORT);
    udp.write(packet, sizeof(packet));
    bool sent = (udp.endPacket() == 1);
    Serial.printf("[WoL] Magic packet %s to %s:%d\n", sent ? "sent" : "failed", WOL_BROADCAST_IP, WOL_UDP_PORT);
    if (!sent) {
        hapticError();
        return false;
    }

    hapticRecordStart(); // Acknowledge packet sent

    // Poll /health until the Brain server reports OK
    String healthUrl = String(JARVIS_WS_USE_TLS ? "https://" : "http://") +
                       JARVIS_WS_HOST + ":" + String(JARVIS_WS_PORT) + "/health";
    uint32_t start = millis();
    while (millis() - start < WOL_HEALTH_TIMEOUT_MS) {
        HTTPClient http;
        http.setTimeout(2000);
        if (http.begin(healthUrl)) {
            int code = http.GET();
            if (code == 200) {
                String body = http.getString();
                http.end();
                if (body.indexOf("\"ok\"") >= 0) {
                    Serial.println("[WoL] PC Online.");
                    hapticReplyStart(); // 2 tiny buzzes when PC is awake and ready
                    return true;
                }
            } else {
                http.end();
            }
        }
        vTaskDelay(pdMS_TO_TICKS(1500));
    }

    Serial.println("[WoL] Timed out waiting for PC /health");
    hapticOffline();
    return false;
}

// ---------------- Core 0 Task: Networking ----------------

static void networkTask(void* _param) {
    static String authHeader = String("Authorization: Bearer ") + JARVIS_AUTH_TOKEN;

    if (!connectWiFi()) {
        hapticOffline();
    }

    g_webSocket.setExtraHeaders(authHeader.c_str());
    g_webSocket.onEvent(handleWsEvent);
    g_webSocket.setReconnectInterval(3000);
#if JARVIS_WS_USE_TLS
    g_webSocket.beginSSL(JARVIS_WS_HOST, JARVIS_WS_PORT, JARVIS_WS_PATH);
#else
    g_webSocket.begin(JARVIS_WS_HOST, JARVIS_WS_PORT, JARVIS_WS_PATH);
#endif

    for (;;) {
        if (WiFi.status() != WL_CONNECTED) {
            g_wsConnected = false;
            connectWiFi();
        }

        g_webSocket.loop();

        if (g_wakeRequested) {
            g_wakeRequested = false;
            wake_laptop();
            g_lastActivityMs = millis();
        }

        AudioJob txJob{};
        if (xQueueReceive(g_txQueue, &txJob, 0) == pdTRUE && txJob.length > 0) {
            if (!g_wsConnected) {
                Serial.println("[WS] Cannot send audio — server unreachable");
                hapticOffline();
            } else {
                // Stream raw 16kHz 16-bit mono PCM binary frame directly to /ws/voice
                xSemaphoreTake(g_bufMutex, portMAX_DELAY);
                bool ok = g_webSocket.sendBIN(g_recordBuf, txJob.length);
                xSemaphoreGive(g_bufMutex);
                if (!ok) {
                    Serial.println("[WS] Binary send failed");
                    hapticError();
                } else {
                    g_lastActivityMs = millis();
                }
            }
        }

        vTaskDelay(pdMS_TO_TICKS(5));
    }
}

// ---------------- Core 1 Task: Audio, PTT & Sleep ----------------

static void enterLowPowerSleep() {
    Serial.println("[PWR] Inactivity timeout reached — entering deep sleep (wake on PTT D0/GPIO1)");
    digitalWrite(PIN_SPK_SD, LOW);
    digitalWrite(PIN_HAPTIC_MOTOR, LOW);
    setLed(false);
    i2s_stop(MIC_I2S_PORT);
    i2s_stop(SPK_I2S_PORT);

    esp_sleep_enable_ext0_wakeup(static_cast<gpio_num_t>(PIN_PTT_BUTTON), 0); // Wake on LOW
    esp_deep_sleep_start();
}

static void audioTask(void* _param) {
    for (;;) {
        // 1. Check for incoming TTS playback job from Core 0
        AudioJob rxJob{};
        if (xQueueReceive(g_rxQueue, &rxJob, 0) == pdTRUE && rxJob.length > 0) {
            xSemaphoreTake(g_bufMutex, portMAX_DELAY);
            playWavOrPcm(g_playbackBuf, rxJob.length);
            xSemaphoreGive(g_bufMutex);
            g_lastActivityMs = millis();
        }

        // 2. Check Push-to-Talk button (active LOW): quick double-press wakes PC via WoL
        if (digitalRead(PIN_PTT_BUTTON) == LOW) {
            g_lastActivityMs = millis();
            uint32_t pressStart = millis();
            size_t recordedBytes = recordPcmWhileHeld();
            uint32_t pressDuration = millis() - pressStart;

            bool isDoublePress = false;
            if (pressDuration < 350) {
                uint32_t waitStart = millis();
                while (millis() - waitStart < DOUBLE_PRESS_WINDOW_MS) {
                    if (digitalRead(PIN_PTT_BUTTON) == LOW) {
                        isDoublePress = true;
                        while (digitalRead(PIN_PTT_BUTTON) == LOW) {
                            vTaskDelay(pdMS_TO_TICKS(10));
                        }
                        break;
                    }
                    vTaskDelay(pdMS_TO_TICKS(10));
                }
            }

            if (isDoublePress) {
                Serial.println("[PTT] Double-press detected — waking laptop via Wake-on-LAN");
                g_wakeRequested = true;
            } else if (recordedBytes >= 3200) { // Ignore tiny accidental clicks (<100ms)
                if (!g_wsConnected || g_wifiFailed) {
                    hapticOffline();
                } else {
                    AudioJob txJob{recordedBytes};
                    xQueueOverwrite(g_txQueue, &txJob);
                }
            }
        }

        // 3. Enter sleep after 30 seconds of inactivity
        if (millis() - g_lastActivityMs > INACTIVITY_SLEEP_MS) {
            enterLowPowerSleep();
        }

        vTaskDelay(pdMS_TO_TICKS(15));
    }
}

// ---------------- Arduino Entry Points ----------------

void setup() {
    Serial.begin(115200);
    delay(200);

    pinMode(PIN_PTT_BUTTON, INPUT_PULLUP);
    pinMode(PIN_HAPTIC_MOTOR, OUTPUT);
    digitalWrite(PIN_HAPTIC_MOTOR, LOW);
    pinMode(PIN_ONBOARD_LED, OUTPUT);
    setLed(false);

    if (!psramFound()) {
        Serial.println("[FATAL] PSRAM not detected! Enable PSRAM in platformio.ini.");
        hapticError();
        while (true) { delay(1000); }
    }

    g_recordBuf = static_cast<uint8_t*>(heap_caps_malloc(RECORD_BUFFER_BYTES, MALLOC_CAP_SPIRAM));
    g_playbackBuf = static_cast<uint8_t*>(heap_caps_malloc(MAX_PLAYBACK_BYTES, MALLOC_CAP_SPIRAM));
    if (!g_recordBuf || !g_playbackBuf) {
        Serial.println("[FATAL] Failed to allocate PSRAM audio buffers.");
        hapticError();
        while (true) { delay(1000); }
    }

    g_txQueue = xQueueCreate(1, sizeof(AudioJob));
    g_rxQueue = xQueueCreate(1, sizeof(AudioJob));
    g_bufMutex = xSemaphoreCreateMutex();

    if (!initMicI2S() || !initSpeakerI2S()) {
        Serial.println("[FATAL] Failed to initialize I2S RX/TX peripherals.");
        hapticError();
        while (true) { delay(1000); }
    }

    g_lastActivityMs = millis();

    // Dual-core FreeRTOS pinning
    xTaskCreatePinnedToCore(networkTask, "jarvis_net", 8192, nullptr, 2, nullptr, 0);
    xTaskCreatePinnedToCore(audioTask,   "jarvis_aud", 8192, nullptr, 3, nullptr, 1);
}

void loop() {
    vTaskDelay(pdMS_TO_TICKS(1000));
}
