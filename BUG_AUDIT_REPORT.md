# JARVIS Bug, Crash, Security & UI Audit Report

**Date:** 2026-12-21  
**Device Tested:** `d2258a8` (`com.jarvis.companion`)  
**Rules Checked:** `JARVIS_RULES.md` (strictly 2 tabs `JARVIS`/`Settings`, no hardcoded blue theme, no high-risk SMS/call-log permissions, no data wipe).

---

## 1. Overall Status

**`NEEDS SMALL FIX`** *(App builds, installs, and launches crash-free with zero runtime errors. Only optional env/manifest items need your review below.)*

---

## 2. Bugs Found & Fixed Automatically

- **`.env.example`:** Added missing `DATABASE_URL=` and `NTFY_TOPIC=` placeholders with safe comments (zero secrets stored).
- **`brain/dashboard/styles.css` (lines 1, 4, 11, 61, 619, 711, 1079):** Replaced leftover hardcoded `#040812` / `#00D9FF` / `#0088FF` hex values with dynamic `--wp-primary` / `--wp-secondary` and neutral Pearl-Opal defaults.
- **`android_agent/.../JarvisAppUi.kt` (lines 1174, 1431, 1588, 1849, 1912):** Replaced 5 leftover hardcoded blue/cyan hex codes (`0xFF0088FF`, `0x2B00D9FF`, `0x4000D9FF`, `0x3800D9FF`) with dynamic `colorStack` / neutral Pearl-Opal defaults.
- **`android_agent/.../JarvisAppUi.kt` (line 608 — fixed earlier in session):** Replaced `Modifier.padding(start = gliderOffset)` with draw-phase `Modifier.graphicsLayer { translationX = ...; scaleX = midStretch }` to stop `IllegalArgumentException: Padding must be non-negative` when switching from `Settings` back to `JARVIS`.
- **`android_agent/app/src/main/res/values*/themes.xml` & `AndroidManifest.xml` (fixed earlier in session):** Set `windowIsTranslucent="false"` + `screenOrientation="portrait"` + `configChanges="orientation|screenSize|screenLayout|smallestScreenSize|keyboardHidden"` to lock upright portrait with zero translucent-orientation crash.

---

## 3. Issues Still Open / Needs My Action

- **Local `.env` optional vars (names only, no values printed):**
  - `GEMINI_API_KEY`: `SET`
  - `SARVAM_API_KEY`: `SET`
  - `JARVIS_AUTH_TOKEN`: `SET`
  - `DATABASE_URL`: `MISSING` (fine locally — automatic SQLite fallback; set on Render for Neon Postgres persistence)
  - `NTFY_TOPIC`: `MISSING` (optional — add if you want push reminder alerts via `ntfy`)
- **`AndroidManifest.xml` — `READ_CONTACTS`:** Still declared (kept untouched so voice call/WhatsApp contact lookup keeps working). Remove only if you never call/message by contact name.
- **`AndroidManifest.xml` — `ACTION_SEND` share receiver:** Not detected in `AndroidManifest.xml`; add only if you want to share PDFs/docs directly from other apps into JARVIS.
- **Full `pytest -q`:** Loopback-socket tests block inside the sandboxed runner; run `pytest -q` once in your normal PowerShell terminal outside the sandbox to verify all backend tests pass.
- **Phone settings (manual check if needed):** Verify Accessibility (`JARVIS`), Restricted Settings, and Battery → Unrestricted are enabled on your phone if you want background wake-word and cross-app control active.

---

## 4. Check Summary Table

| Item | Status | Short Note |
|---|---|---|
| `.gitignore` & Secret Scan | **PASS** | `.env`, `*.db`, `logs/`, `*.apk`, keystores ignored; zero hardcoded API keys found. |
| `.env.example` completeness | **FIXED** | Added missing `DATABASE_URL` and `NTFY_TOPIC` placeholders. |
| `requirements.txt` Linux/Render guards | **PASS** | Windows-only packages (`pywin32`, `pyttsx3`, `pystray`, `pywebview`, `PyAutoGUI`) guarded with `; sys_platform == "win32"`. |
| `render.yaml` & `GET /health` | **PASS** | Fast JSON health check includes `status: "ok"` and `pc_agents_online`. |
| DB (`DATABASE_URL` + SQLite fallback) | **PASS** | Supports Postgres URLs and falls back automatically to SQLite when unset. |
| Deprecated Gemini strings | **PASS** | Only inside migration/normalization allow-lists (`app_settings.py`, `model_router.py`). |
| Core routes (`/agent/step`, `/agent/solve_document`, `/voice/transcribe`, `/local/wallpaper-theme`) | **PASS** | All present with auth dependencies; `/local/wallpaper-theme` is strictly localhost + Windows only. |
| Web UI offline safety (no CDNs) | **PASS** | Zero external CDN URLs found in `index.html`, `styles.css`, or `app.js`. |
| Web UI leftover blue hex codes | **FIXED** | Removed remaining `#040812`, `#00D9FF`, `#0088FF` lines from `styles.css`. |
| Web JS syntax (`node --check`) | **PASS** | `JS OK` — zero syntax errors. |
| Python syntax (`py_compile`) | **PASS** | `PY_COMPILE OK` across desktop/brain core modules. |
| Android forbidden permissions (`READ_SMS`, `RECEIVE_SMS`, `READ_CALL_LOG`, `WRITE_CALL_LOG`) | **PASS** | All absent (`READ_CONTACTS` flagged for manual review). |
| Android `<queries>` & portrait lock | **PASS** | All 7 apps + generic `MAIN/LAUNCHER` present; portrait locked with `windowIsTranslucent="false"`. |
| Android `ScreenAgentSafety.kt` blocklist | **PASS** | Blocks UPI, Paytm, PhonePe, BHIM, and banking apps. |
| Android `JarvisWakeWordMatcher` | **PASS** | Single-word `"Jarvis"` whole-word matcher + one-breath command stripping. |
| Android `RuntimeShader` / Blur / `SensorManager` guards | **PASS** | `TIRAMISU` guard + `try/catch`, `window.attributes = params` reassigned, `onDispose` cleanup. |
| Android leftover blue hex codes | **FIXED** | Removed 5 remaining blue/cyan hex codes from `JarvisAppUi.kt`. |
| Android `assembleDebug` (JDK 17 `jbr-17.0.14`) | **PASS** | `BUILD SUCCESSFUL in 25s` (0 errors). |
| `adb install -r` + launch + 6s `logcat` (`d2258a8`) | **PASS** | Installed `Success` (data intact), launched cleanly, empty crash buffer. |

---

## 5. Exact 5-Minute Live Test for Me

1. **Tab switch & fluid motion:** Open JARVIS → tap **`Settings`** → tap **`JARVIS`** quickly 3–4 times. Confirm zero crash, smooth rubber-band pill glide, and visible squish/bounce + gloss sheen on buttons.
2. **Portrait lock & 3D gyro face:** Tilt your phone gently left/right/up/down. Confirm the screen stays locked upright in portrait while the sculpted 3D face turns smoothly toward you; double-tap the face to re-center.
3. **Color Mode & Glass Style:** Inside `Settings`, switch **`Wallpaper`** ↔ **`Pure Glass`** and **`Clear`** / **`Balanced`** / **`Frosted`**. Confirm colors shift smoothly and stay saved after closing and reopening the app.
4. **Wake word & voice:** Say **`"Jarvis, what time is it"`** aloud and confirm it responds cleanly in voice without triggering on its own reply.
5. **Reminders (`ntfy`) & DSA QB:** Once `NTFY_TOPIC` is set (optional), trigger a quick reminder to confirm the notification banner arrives; test a study query (e.g., `SY official` DSA QB) if your Render Cloud Brain is awake.
