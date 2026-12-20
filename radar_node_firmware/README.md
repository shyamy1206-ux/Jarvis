# JARVIS Radar Node Firmware (ESP32 + HLK-LD2410)

Invisible, camera-free room presence sensing using an **ESP32 DevKit** and an **HLK-LD2410** (or LD2410B / LD2410C) 24 GHz mmWave radar module. Publishes lightweight JSON status updates every **1 second** to local MQTT topic `project/room/presence`.

## Published MQTT Payload

Topic: `project/room/presence`

```json
{"state": "stationary", "distance_cm": 115, "occupied": true, "stillness_confidence": 84}
```

- `state`: `"empty"`, `"moving"`, or `"stationary"`
- `distance_cm`: target distance in centimeters (`0` when empty; effective LD2410 range **0.75 m–6 m / 75–600 cm**)
- `occupied`: `true` when `moving` or `stationary`, else `false`
- `stillness_confidence`: `0–100` (LD2410 stationary target energy)

## Wiring Guide

> **Power & Logic Safety Warning**
> - **Power the HLK-LD2410 `VCC` from `5V` (VIN / 5V USB rail), NOT `3.3V`.** The radar module requires 5V (>= 200 mA) to operate reliably and avoid brownouts/false empty readings.
> - **Keep ESP32 RX/TX pins strictly at `3.3V` logic levels.** ESP32 GPIOs are **NOT 5V tolerant**. Standard HLK-LD2410 / LD2410B / LD2410C UART `TX`/`RX` pins operate at **3.3V TTL**, so they wire directly to ESP32 `GPIO 16` / `GPIO 17`. If you use a carrier board or third-party module with 5V UART logic, insert a resistor voltage divider (e.g., 1 kΩ / 2 kΩ) or bidirectional 3.3V–5V level shifter on `LD2410 TX -> ESP32 RX`.

| HLK-LD2410 Pin | ESP32 DevKit Pin | Notes |
| --- | --- | --- |
| `VCC` | `5V` / `VIN` | **5V power required** (do not use `3V3`) |
| `GND` | `GND` | Common ground between ESP32 and LD2410 |
| `TX` | `GPIO 16` (`RX2`) | **3.3V logic only** (use divider/shifter if 5V variant) |
| `RX` | `GPIO 17` (`TX2`) | **3.3V logic only** |
| `OUT` | *(unconnected)* | Optional digital presence pin (unused; UART gives full distance + confidence) |

Default UART baud rate is **`256000` baud (8N1)**, which matches the factory HLK-LD2410 default.

## Quick Build & Flash (PlatformIO)

1. Copy the config template and fill in your local Wi-Fi and MQTT broker details:
   ```bash
   cp include/config.h.example include/config.h
   ```
   Never commit `include/config.h` with real credentials.

2. Build, flash, and monitor:
   ```bash
   cd radar_node_firmware
   pio run -t upload
   pio device monitor -b 115200
   ```

3. Start a local MQTT broker (e.g., Mosquitto) and verify messages:
   ```bash
   mosquitto_sub -h 127.0.0.1 -t project/room/presence
   ```

## Placement Tip

Mount the radar facing your desk/chair at roughly chest height, away from spinning ceiling fans or metal enclosures that can reflect 24 GHz energy. The node stores **no** occupancy history — only the latest live frame is held in RAM to publish the next 1-second update.
