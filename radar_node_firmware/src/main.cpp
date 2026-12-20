// ============================================================
// JARVIS Ambient Room Presence Node Firmware (Milestone 38)
// Hardware: ESP32 + HLK-LD2410 / LD2410B / LD2410C (24 GHz mmWave)
//
// Reads live binary target reports over UART at 256000 baud and
// publishes lightweight JSON updates every 1 second to local MQTT
// topic `project/room/presence`:
//   {"state":"stationary","distance_cm":115,"occupied":true,"stillness_confidence":84}
//
// Strictly camera-free and stateless: no local history is stored.
// ============================================================

#include <Arduino.h>
#include <ArduinoJson.h>
#include <PubSubClient.h>
#include <WiFi.h>

#if __has_include("config.h")
#include "config.h"
#else
#error "Missing include/config.h. Copy include/config.h.example to include/config.h and fill in Wi-Fi/MQTT settings."
#endif

// --- HLK-LD2410 Reporting Frame Constants ---
// Frame structure (little-endian):
//   Header:   F4 F3 F2 F1
//   Length:   uint16 (intra-frame payload length, 13 bytes for basic target mode)
//   Type:     0x02 (basic target report) or 0x01 (engineering report)
//   Head:     0xAA
//   State:    0x00=empty, 0x01=moving, 0x02=stationary, 0x03=moving+stationary
//   MovDist:  uint16 cm
//   MovEng:   uint8 (0-100)
//   StatDist: uint16 cm
//   StatEng:  uint8 (0-100) -> stillness_confidence
//   DetDist:  uint16 cm
//   Tail:     0x55 (basic report)
//   Check:    0x00 (basic report)
//   Footer:   F8 F7 F6 F5
static const uint8_t FRAME_HEADER[4] = {0xF4, 0xF3, 0xF2, 0xF1};
static const uint8_t FRAME_FOOTER[4] = {0xF8, 0xF7, 0xF6, 0xF5};
static const size_t MAX_FRAME_LEN = 64;

HardwareSerial RadarSerial(2);
WiFiClient wifiClient;
PubSubClient mqttClient(wifiClient);

struct PresenceSnapshot {
  const char* state;            // "empty" | "moving" | "stationary"
  uint16_t distanceCm;          // 0 when empty; 0.75 m - 6.0 m operating range
  bool occupied;
  uint8_t stillnessConfidence;  // 0-100 (LD2410 stationary energy)
  uint8_t movingEnergy;         // 0-100 (LD2410 moving energy)
  unsigned long lastFrameMs;
};

static PresenceSnapshot currentPresence = {"empty", 0, false, 0, 0, 0};

// Frame parser state machine
enum ParseState {
  WAIT_HEADER,
  READ_LEN_LO,
  READ_LEN_HI,
  READ_PAYLOAD,
  WAIT_FOOTER,
};

static ParseState parseState = WAIT_HEADER;
static uint8_t headerMatchIdx = 0;
static uint8_t footerMatchIdx = 0;
static uint16_t payloadLen = 0;
static uint16_t payloadIdx = 0;
static uint8_t payloadBuf[MAX_FRAME_LEN];

static unsigned long lastWifiRetryMs = 0;
static unsigned long lastMqttRetryMs = 0;
static unsigned long lastPublishMs = 0;

static inline uint16_t readU16LE(const uint8_t* p) {
  return static_cast<uint16_t>(p[0]) | (static_cast<uint16_t>(p[1]) << 8);
}

static void resetParser() {
  parseState = WAIT_HEADER;
  headerMatchIdx = 0;
  footerMatchIdx = 0;
  payloadLen = 0;
  payloadIdx = 0;
}

static void handleRadarPayload(const uint8_t* data, uint16_t len) {
  // Minimum basic target payload is 13 bytes (type + 0xAA + 9 target bytes + 0x55 + 0x00)
  if (len < 13) {
    return;
  }
  const uint8_t dataType = data[0];
  if ((dataType != 0x02 && dataType != 0x01) || data[1] != 0xAA) {
    return;
  }

  const uint8_t targetState = data[2];
  const uint16_t movingDistCm = readU16LE(&data[3]);
  const uint8_t movingEng = data[5];
  const uint16_t stationaryDistCm = readU16LE(&data[6]);
  const uint8_t stationaryEng = data[8];
  const uint16_t detectionDistCm = readU16LE(&data[9]);

  // Basic report sanity check for tail/check bytes
  if (dataType == 0x02 && (data[11] != 0x55 || data[12] != 0x00)) {
    return;
  }

  const char* stateLabel = "empty";
  bool occupied = false;
  uint16_t chosenDistCm = 0;

  if (targetState == 0x00) {
    stateLabel = "empty";
    occupied = false;
    chosenDistCm = 0;
  } else if (targetState == 0x02) {
    stateLabel = "stationary";
    occupied = true;
    chosenDistCm = stationaryDistCm > 0 ? stationaryDistCm : detectionDistCm;
  } else if (targetState == 0x01 || targetState == 0x03) {
    stateLabel = "moving";
    occupied = true;
    chosenDistCm = movingDistCm > 0 ? movingDistCm : detectionDistCm;
  } else {
    return;
  }

  // Filter out targets beyond the LD2410 maximum 6 m (600 cm) sensing range.
  if (occupied && chosenDistCm > LD2410_MAX_RANGE_CM) {
    stateLabel = "empty";
    occupied = false;
    chosenDistCm = 0;
  } else if (occupied && chosenDistCm > 0 && chosenDistCm < LD2410_MIN_RANGE_CM) {
    // LD2410 gate resolution starts at ~0.75 m (75 cm); keep measurement clamped
    // only to avoid reporting impossible negative/zero spikes while occupied.
    chosenDistCm = LD2410_MIN_RANGE_CM;
  }

  currentPresence.state = stateLabel;
  currentPresence.distanceCm = occupied ? chosenDistCm : 0;
  currentPresence.occupied = occupied;
  currentPresence.stillnessConfidence = occupied ? min<uint8_t>(stationaryEng, 100) : 0;
  currentPresence.movingEnergy = occupied ? min<uint8_t>(movingEng, 100) : 0;
  currentPresence.lastFrameMs = millis();
}

static void pollRadarUart() {
  while (RadarSerial.available() > 0) {
    const uint8_t b = static_cast<uint8_t>(RadarSerial.read());

    switch (parseState) {
      case WAIT_HEADER:
        if (b == FRAME_HEADER[headerMatchIdx]) {
          headerMatchIdx++;
          if (headerMatchIdx == 4) {
            headerMatchIdx = 0;
            parseState = READ_LEN_LO;
          }
        } else {
          headerMatchIdx = (b == FRAME_HEADER[0]) ? 1 : 0;
        }
        break;

      case READ_LEN_LO:
        payloadLen = b;
        parseState = READ_LEN_HI;
        break;

      case READ_LEN_HI:
        payloadLen |= static_cast<uint16_t>(b) << 8;
        if (payloadLen == 0 || payloadLen > MAX_FRAME_LEN) {
          resetParser();
        } else {
          payloadIdx = 0;
          parseState = READ_PAYLOAD;
        }
        break;

      case READ_PAYLOAD:
        payloadBuf[payloadIdx++] = b;
        if (payloadIdx >= payloadLen) {
          footerMatchIdx = 0;
          parseState = WAIT_FOOTER;
        }
        break;

      case WAIT_FOOTER:
        if (b == FRAME_FOOTER[footerMatchIdx]) {
          footerMatchIdx++;
          if (footerMatchIdx == 4) {
            handleRadarPayload(payloadBuf, payloadLen);
            resetParser();
          }
        } else {
          resetParser();
        }
        break;
    }
  }
}

static void ensureWiFiConnected(unsigned long nowMs) {
  if (WiFi.status() == WL_CONNECTED) {
    return;
  }
  if (lastWifiRetryMs != 0 && (nowMs - lastWifiRetryMs) < WIFI_RETRY_INTERVAL_MS) {
    return;
  }
  lastWifiRetryMs = nowMs;
  Serial.printf("[WiFi] Connecting to %s...\n", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
}

static void ensureMqttConnected(unsigned long nowMs) {
  if (WiFi.status() != WL_CONNECTED || mqttClient.connected()) {
    return;
  }
  if (lastMqttRetryMs != 0 && (nowMs - lastMqttRetryMs) < MQTT_RETRY_INTERVAL_MS) {
    return;
  }
  lastMqttRetryMs = nowMs;

  Serial.printf("[MQTT] Connecting to %s:%d...\n", MQTT_BROKER_HOST, MQTT_BROKER_PORT);
  bool connected = false;
  if (strlen(MQTT_USERNAME) > 0) {
    connected = mqttClient.connect(MQTT_CLIENT_ID, MQTT_USERNAME, MQTT_PASSWORD);
  } else {
    connected = mqttClient.connect(MQTT_CLIENT_ID);
  }

  if (connected) {
    Serial.printf("[MQTT] Connected. Publishing to %s every %d ms.\n",
                  MQTT_TOPIC_PRESENCE, PUBLISH_INTERVAL_MS);
  } else {
    Serial.printf("[MQTT] Connect failed (rc=%d). Retrying in %d ms.\n",
                  mqttClient.state(), MQTT_RETRY_INTERVAL_MS);
  }
}

static void publishPresence(unsigned long nowMs) {
  // If radar frames stop arriving, fail safe to empty so room-empty automations still behave cleanly.
  if (currentPresence.lastFrameMs != 0 &&
      (nowMs - currentPresence.lastFrameMs) > LD2410_STALE_TIMEOUT_MS) {
    currentPresence.state = "empty";
    currentPresence.distanceCm = 0;
    currentPresence.occupied = false;
    currentPresence.stillnessConfidence = 0;
    currentPresence.movingEnergy = 0;
  }

  if (PIN_STATUS_LED >= 0) {
    digitalWrite(PIN_STATUS_LED, currentPresence.occupied ? HIGH : LOW);
  }

  if (!mqttClient.connected()) {
    return;
  }

  JsonDocument doc;
  doc["state"] = currentPresence.state;
  doc["distance_cm"] = currentPresence.distanceCm;
  doc["occupied"] = currentPresence.occupied;
  doc["stillness_confidence"] = currentPresence.stillnessConfidence;

  char buffer[160];
  const size_t n = serializeJson(doc, buffer, sizeof(buffer));
  if (n > 0) {
    mqttClient.publish(MQTT_TOPIC_PRESENCE, buffer, false);
  }
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.println("========================================");
  Serial.println("JARVIS Ambient Radar Node (HLK-LD2410)");
  Serial.printf("UART2: RX=GPIO%d TX=GPIO%d @ %d baud\n",
                LD2410_UART_RX_PIN, LD2410_UART_TX_PIN, LD2410_BAUD_RATE);
  Serial.println("Power: LD2410 VCC=5V | Logic: 3.3V SAFE");
  Serial.println("========================================");

  if (PIN_STATUS_LED >= 0) {
    pinMode(PIN_STATUS_LED, OUTPUT);
    digitalWrite(PIN_STATUS_LED, LOW);
  }

  // Initialize HLK-LD2410 UART at 256000 baud (8N1)
  RadarSerial.begin(LD2410_BAUD_RATE, SERIAL_8N1, LD2410_UART_RX_PIN, LD2410_UART_TX_PIN);

  WiFi.setAutoReconnect(true);
  mqttClient.setServer(MQTT_BROKER_HOST, MQTT_BROKER_PORT);
  mqttClient.setKeepAlive(30);

  ensureWiFiConnected(millis());
}

void loop() {
  const unsigned long nowMs = millis();

  pollRadarUart();
  ensureWiFiConnected(nowMs);
  ensureMqttConnected(nowMs);
  mqttClient.loop();

  if ((nowMs - lastPublishMs) >= PUBLISH_INTERVAL_MS) {
    lastPublishMs = nowMs;
    publishPresence(nowMs);
  }
}
