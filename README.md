# JARVIS — Your Multilingual Voice Assistant (Windows, Phone & Wristband)

JARVIS understands and replies naturally in **English, Marathi, Hindi, Hinglish, and Minglish**. It runs smoothly in the background on your Windows laptop and connects safely to your Android phone, ESP32-S3 wristband, Smart TV, and roommates on the same Wi-Fi.

---

## 1. Start JARVIS on Your Laptop (Everyday Use)

1. Open PowerShell once and install the tray app libraries (if you haven't already):
   ```powershell
   cd d:\Jarvis\jarvis
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
2. **Choose how to power JARVIS:**
   - **Zero-Key Local Mode (no accounts needed):** run `ollama pull qwen2.5:7b` and `ollama pull qwen3-vl:4b`, then copy `.env.nokey.example` to `.env`.
   - **Cloud Mode (faster voice/LLM):** fill `GEMINI_API_KEY` and `SARVAM_API_KEY` inside `.env`.
3. Launch the silent **system tray app** (no ugly black console window):
   ```powershell
   .\.venv\Scripts\pythonw.exe -m pc_agent.tray_app
   ```
4. Right-click the blue JARVIS icon near your clock to:
   - **Open Jarvis Dashboard** (`http://127.0.0.1:8000/dashboard`)
   - **Status: Listening / Paused** (one-click Do Not Disturb)
   - **Restart Jarvis Brain** (if anything ever hangs)
   - **View Logs** (opens `logs\jarvis.log` in Notepad)
   - **Quit Jarvis**
5. **Auto-start when Windows boots (optional):**
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1
   # To remove later:
   powershell -ExecutionPolicy Bypass -File scripts\remove_autostart.ps1
   ```

If the Brain server ever crashes unexpectedly, the built-in watchdog writes the error to `logs\jarvis.log` and restarts it automatically after **3 seconds**.

---

## 2. Open the Live Dashboard
- **Your laptop:** `http://127.0.0.1:8000/dashboard`
- **Phones on the same Wi-Fi:** `http://<YOUR_LAPTOP_IP>:8000/dashboard` (find `<YOUR_LAPTOP_IP>` with `ipconfig`).

From the dashboard you can watch JARVIS's live status, click **Allow / Deny** on pending requests, send typed commands, see online devices, and edit shared **Team Board** notes.

---

## 3. Connect Your Phone & Wristband
- **Android Phone:** Open `d:\Jarvis\jarvis\android_agent` in Android Studio and install the app. It auto-discovers your laptop on Wi-Fi (`_jarvis._tcp.`), lets you toggle **Pause / Resume**, and includes a **Wake PC** button (see [docs/wake_setup.md](docs/wake_setup.md)).
- **ESP32-S3 Wristband:** Copy `wristband_firmware\include\config.h.example` to `config.h`, enter your Wi-Fi and laptop IP, then flash with PlatformIO (`pio run -t upload`). Hold the button to talk; double-press to wake your laptop via Wake-on-LAN.

---

## 4. Add a Roommate on the Same Wi-Fi (One Click)
1. Copy the `jarvis\scripts\` folder (or project folder) onto your roommate's Windows laptop.
2. They double-click **`scripts\join_roommate.bat`** — it installs only lightweight client tools (no Ollama, no heavy AI models, no API keys) and creates a dedicated `ProjectFiles` folder.
3. Their laptop automatically finds your JARVIS server on Wi-Fi and sends a join request.
4. Click **Allow** on your laptop popup or dashboard — JARVIS silently remembers their device next time.
5. **Built-in privacy:** Roommates can only share files inside `ProjectFiles`, open links (with your Allow/Deny click), and view `"team"` notes. Shell commands, screenshots, deletions, and your `"personal"` memories stay strictly locked off.

---

## 5. Run Automated Tests
```powershell
cd d:\Jarvis\jarvis
.\.venv\Scripts\Activate.ps1
pytest -v
```
