// Sample Arduino / ESP32 sensor node for JARVIS Milestone 20 (115200 baud)
// Reads an analog sensor and prints JSON lines Jarvis can inspect, plus accepts simple commands.

const int SENSOR_PIN = 34;  // ADC pin on ESP32 (use A0 on Arduino Uno)
const int LED_PIN = 2;      // Built-in status LED

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  Serial.println("{\"status\":\"ready\",\"node\":\"esp32_lab_1\"}");
}

void loop() {
  if (Serial.available() > 0) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd == "LED_ON") { digitalWrite(LED_PIN, HIGH); Serial.println("OK:LED_ON"); }
    else if (cmd == "LED_OFF") { digitalWrite(LED_PIN, LOW); Serial.println("OK:LED_OFF"); }
  }
  int raw = analogRead(SENSOR_PIN);
  float voltage = (raw / 4095.0) * 3.3;
  Serial.printf("{\"temp\":%.1f,\"voltage\":%.2f}\n", 25.0 + (voltage * 5.0), voltage);
  delay(1000);
}
