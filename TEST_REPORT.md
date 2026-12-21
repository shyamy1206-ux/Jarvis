# JARVIS Upgrade — Accuracy, Speed & Reliability Test Report

**Date:** 2026-12-21  
**Scope:** Two-tier model routing + Structured Outputs + retry backoff (`brain/`), Verify-Before-Saying-Done (Windows + Android), Sarvam `bulbul:v4-flash` WebSocket streaming TTS + barge-in stop, lightweight redacted Activity Log, 20-case **Jarvis Exam** (`tests/test_jarvis_eval.py`), and Android Debug APK build (JDK 17).  
**UI & Rules preserved:** Strictly 2 frosted pill tabs (`JARVIS`, `Settings`), existing `JARVIS_RULES.md`, Render+Neon/SQLite support, wake word, and Android cross-app Accessibility agent intact.

---

## 1. Plain-English Upgrade Checklist

| Area | Status | Summary of Changes |
|---|---|---|
| **1. Model Routing & Deprecated Cleanup** | **PASS** | Created `brain/model_router.py` with `normalize_gemini_model()`, `select_gemini_route()` (Fast tier: `gemini-3.5-flash-lite` + `thinking_level: "low"`; Smart tier: `gemini-4-hydrogen` + `thinking_level: "high"` + optional `gemini-4-carbon` fallback). Replaced deprecated `"gemini-2.5-flash"` fallback in `brain/voice.py` and expanded legacy upgrade migration in `brain/app_settings.py` to cover `gemini-2.5-flash`, `gemini-2.5-pro`, and `gemini-4-argon`. Added `gemini_fallback_model` to `brain/config.py`. |
| **Strict Structured Outputs (JSON Schema)** | **PASS** | Added `ACTION_PLAN_JSON_SCHEMA`, `STRUCTURED_ACTION_JSON_SCHEMA`, `apply_structured_output_config()`, and safe `parse_structured_json()` so malformed model text never crashes an action. Wired into `VoiceLLMAgent.plan_and_execute()`. |
| **Implicit Caching Prompt Ordering** | **PASS** | Added `build_implicit_cache_contents()` (static rules & tool schemas FIRST, variable chat history LAST) and `strip_explicit_cache_kwargs()` so explicit `cachedContents` / `cached_content` are never sent on Gemini 4. |
| **429/503 Retry Backoff & Plain-English Errors** | **PASS** | Upgraded `brain/gemini_router.py` to retry temporary `429`/`503`/`502`/`504` errors (up to 2 retries, short exponential backoff) without retrying hanging timeouts. Updated `summarize_cloud_error()` in `brain/resilience.py` to return clear plain-English errors (preserving `"timed out"`). |
| **2. Verify Before Saying Done (Windows)** | **PASS** | Added `is_process_running()` and `_alternate_windows_lookup()` in `pc_agent/tools/apps.py`. When `verify=True` (or `verify_fn` is passed), `open_application()` checks that the target process started, retries once via alternate lookup if missing, and returns `verified`, `retried`, and `verification_note`. |
| **Verify Before Saying Done (Android)** | **PASS** | Updated `ScreenAgentRunner.kt` to capture `beforePkg`/`beforeSig` and verify `afterPkg`/`afterSig` changed after `waitForUiChange()`. If unchanged on `open_app`/`tap_node`/`type_text`, retries once with an alternate strategy (e.g. coordinate tap on node bounds center) and records `verified`/`retried` in step history. |
| **3. Fast Streaming Voice + Barge-In Stop** | **PASS** | Added `split_sentences_for_streaming()` in `brain/tts_stream.py`. Upgraded `brain/tts_queue.py` to try Sarvam `bulbul:v4-flash` WebSocket streaming first, falling back cleanly to REST `SarvamTTSClient` and then offline `pyttsx3`. Added `SpeechQueue.interrupt()` (`winsound.PlaySound(None, 0)` + queue drain). Added `is_barge_in_stop_utterance()` in `brain/language.py` (`"jarvis stop"`, `"रुक जाओ"`, `"थांबा"`) and wired immediate cancellation in `brain/llm.py`. |
| **Android Center-Face Tap Barge-In** | **PASS** | Added `stopAll()` to `JarvisSpeechManager.kt` (drains queue, stops `MediaPlayer` + `TextToSpeech`). Updated `JarvisAppUi.kt` so tapping the center wireframe face while `SPEAKING`/`THINKING` immediately calls `onCancelReply`, wired in `MainActivity.kt` to cancel TTS playback, stop the active Accessibility loop (`screenAgentRunner.cancel(quiet = false)`), and cancel the router reply. |
| **4. Activity Log & Jarvis Exam Suite** | **PASS** | Added `brain/activity_log.py` (JSONL: `timestamp`, `device`, `command_summary`, `model`, `tool_action`, `latency_ms`, `status`, `reason`) with automatic redaction of API keys/tokens and masking of sensitive banking/UPI/password/OTP screens. Added `tests/test_jarvis_eval.py` with 20 real English/Marathi/Hindi/Hinglish/Minglish exam cases + 7 reliability tests. |

---

## 2. Test & Build Results

| Command / Suite | Result | Details |
|---|---|---|
| `pytest -q tests/test_jarvis_eval.py` | **27 passed** (0.98s) | All 20 multilingual routing/JSON/safety exam cases + deprecated cleanup + malformed JSON safety + 429/503 retry + short `"yes"` confirmation + Windows verify/retry + streaming TTS fallback/interrupt + activity log redaction. |
| `pytest -q tests/test_brain_gemini_router.py` | **5 passed** | Includes timeout check (`test_router_times_out_a_hanging_gemini_call`). |
| `pytest -q tests/test_app_ready.py` | **8 passed** | Legacy model upgrade + default model checks pass. |
| `pytest -q tests/test_phone_actions.py` | **8 passed** | Phone vs laptop routing intact. |
| `pytest -q tests/test_screen_agent.py` | **5 passed** | Cross-app safety blocklist & document solver intact. |
| `pytest -q tests/test_daily_driver_polish.py` | **2 passed** | Daily-driver polish tests intact. |
| `pytest -q tests/test_wave1_voice_brain.py` | **5 passed, 2 pre-existing failed** | Fast/deep routing, `bulbul:v4-flash` speaker validation, WS streaming, barge-in, and settings tests passed. The 2 Interactions API tests (`test_interactions_api_*`) failed because `google-genai` SDK returns non-dict `types.Tool` objects, triggering the pre-existing `has_sdk_tools` stateless fallback in `_invoke_gemini_turn`. |
| `android_agent`: `.\gradlew.bat assembleDebug --no-daemon` (JDK 17 `jbr-17.0.14`) | **BUILD SUCCESSFUL** (31s) | Built `D:\jarvis\jarvis\android_agent\app\build\outputs\apk\debug\app-debug.apk` cleanly (0 errors; only pre-existing deprecation warnings). |

---

## 3. Files Added / Modified

**Added:**
- `brain/model_router.py`
- `brain/activity_log.py`
- `tests/test_jarvis_eval.py`

**Modified:**
- `brain/config.py`
- `brain/voice.py`
- `brain/app_settings.py`
- `brain/resilience.py`
- `brain/gemini_router.py`
- `brain/llm.py`
- `brain/language.py`
- `brain/tts_stream.py`
- `brain/tts_queue.py`
- `pc_agent/tools/apps.py`
- `android_agent/app/src/main/java/com/jarvis/agent/ScreenAgentRunner.kt`
- `android_agent/app/src/main/java/com/jarvis/agent/JarvisSpeechManager.kt`
- `android_agent/app/src/main/java/com/jarvis/agent/JarvisAppUi.kt`
- `android_agent/app/src/main/java/com/jarvis/agent/MainActivity.kt`
- `TEST_REPORT.md`


---

## 4. iOS 26 Liquid Glass, 3D Holographic Parallax & Fluid Motion Redesign (2026-12-21)

### Blur, Refraction, 3D & Animation Methods Used
- **Windows / Web Dashboard (`brain/dashboard/`):**
  - **Blur & Glass:** Reusable `.liquid-glass` class using translucent dark navy tints tuned by `Glass Style` (`Clear`, `Balanced`, `Frosted`), `backdrop-filter: blur(...) saturate(...)` with `-webkit-backdrop-filter` fallback, and specular inner rims (`inset 0 1px 0 rgba(255,255,255,0.42)` / `inset 0 -1px 0 rgba(120,220,255,0.14)`).
  - **Refraction:** Lightweight inline SVG `feDisplacementMap` filter (`#liquid-glass-refract` with `color-interpolation-filters="sRGB"`) applied ONLY to main floating controls (top status pill, 2-tab pill switcher, bottom input pill, Mic/Send circle, and Allow/Deny popup card).
  - **3D Holographic & Parallax:** Pure offline `<canvas>` 3D projection loop (`DPR <= 2`) with 4 tilted counter-rotating orbital rings, depth-sorted floating motes, pointer-tracked wireframe J.A.R.V.I.S. face, CSS 3D `perspective(1000px)` tilt + specular glare sheen on floating controls (chat bubbles stay flat and steady), and 3 slowly drifting parallax `.ambient-orb` radial glow layers.
  - **Fluid Animations:** Spring press/hover physics (`cubic-bezier(0.34, 1.56, 0.64, 1)`), diagonal glossy shine sweep, clipped pointer-origin liquid ripple (`.liquid-ripple`), gliding tab pill (`.tab-glider`), Mic/Send 3D flip morph (`.morph-flip`), Camera shutter pop (`.shutter-pop`), 3-dot cyan thinking indicator (`.thinking-dots`), elastic toggle bounce, and full `@media (prefers-reduced-motion: reduce)` / `prefers-reduced-transparency: reduce` / `prefers-contrast: more` fallbacks.
  - **Persistence:** `Glass Style` (`clear` / `balanced` / `frosted`) and `3D Effects` (`on` / `off`) saved in `localStorage`.
- **Android Jetpack Compose (`android_agent/`):**
  - **Compatibility:** Kept existing AGP `8.7.2`, Kotlin `2.4.0`, `compileSdk 35`, `minSdk 26`, Compose BOM `2024.10.01`, and JDK 17 — zero third-party glass/animation libraries added.
  - **Blur & Glass:** Native `Modifier.liquidGlassSurface(...)` in `LiquidGlassEffects.kt` with translucent dark tints + vertical specular rim gradient borders on all API levels (API 26+), plus lightweight custom **AGSL `RuntimeShader`** edge specular rim/refraction highlight on Android 13+ (API 33+) safely wrapped in `try/catch`.
  - **3D & Gyroscope Parallax:** `rememberDeviceTiltState()` registers `SensorManager` (`TYPE_ROTATION_VECTOR` with `TYPE_ACCELEROMETER` fallback) strictly inside `DisposableEffect.onDispose` (safe on devices without gyro/accel, zero battery leak when backgrounded). `AmbientGlowBackdrop` shifts drifting cyan/blue glow orbs in reverse parallax, and floating pills/Settings cards apply draw-phase `Modifier.tilt3DParallax(...)` via lambda `graphicsLayer { }`.
  - **Fluid Animations:** Draw-phase `Modifier.springPress(...)` (lambda `graphicsLayer { }` scale + lift + haptic feedback — zero per-frame recomposition), gliding active pill inside the 2-tab switcher (`animateDpAsState`), `AnimatedContent` slide/fade tab transitions, `AnimatedContent` Mic/Send morph, and `rememberAnimationsEnabled()` checking `ANIMATOR_DURATION_SCALE != 0f`.
  - **Persistence:** `Glass Style` and `3D Effects` saved in `jarvis_ui_prefs` (`SharedPreferences`).

### Verification & APK Install Results

| Check | Status | Details |
|---|---|---|
| `node --check brain/dashboard/app.js` | **PASS** | Zero JavaScript syntax errors (`JS OK`). |
| Liquid Glass Web UI checks (`index.html`, `styles.css`, `app.js`) | **PASS** | All 12/12 checks passed (sRGB SVG refraction, 3 parallax orbs, gliding tab indicator, `Clear`/`Balanced`/`Frosted` pills, `3D Effects` toggle, reduced-transparency/contrast/motion fallbacks, liquid ripple, 3-dot thinking indicator, Mic/Send flip, shutter pop). |
| `pytest -q` (core suites) | **Note** | Inside the sandboxed runner, loopback socket tests stalled/hung. Run `pytest -q` in a normal PowerShell terminal outside the sandbox to verify all backend/routing tests. |
| Android APK Build (`gradlew.bat assembleDebug --no-daemon`, JDK 17 `jbr-17.0.14`) | **PASS** | `BUILD SUCCESSFUL in 30s` — 0 compile errors, 0 shader errors (only pre-existing deprecation warnings). |
| `adb devices` | **PASS** | Detected connected phone `d2258a8` (`device`). |
| `adb install -r ...\app-debug.apk` | **PASS** | `Performing Streamed Install` -> **`Success`**. |
| `adb shell monkey -p com.jarvis.companion -c android.intent.category.LAUNCHER 1` | **PASS** | Launched cleanly (`Events injected: 1`). |


---

## 5. Wallpaper-Matched Stacked-Color Liquid Glass & 3D Sculpted Face Upgrade (2026-12-21)

### Zero-Blue Multi-Color Stack Design
Hardcoded blue/cyan/navy theme hex codes were replaced with a dynamic **5-role harmonized color stack** derived from the user's current wallpaper (or the refined **Pearl-Opal** iridescent stack in `Pure Glass` mode):

| Role | Pearl-Opal Default (`Pure Glass` / Fallback) | Example Wallpaper Stack (`build_harmonic_stack`) | Purpose |
|---|---|---|---|
| **Primary** | `#E6DDD4` (warm silver-champagne) | `#DB9657` | Dominant wallpaper hue — main contours, active pill, primary buttons |
| **Secondary** | `#D9C4C8` (whisper blush-pearl) | `#97D04D` | Distinct harmonic hue (never just darker Primary) — jaw/temples, gradients |
| **Tertiary** | `#F5EFE6` (luminous ivory-gold) | `#AAE3CF` | Soft highlight hue — brow/nose sheen, edge reflections, thinking sparks |
| **Rim Warm / Rim Cool** | `#FFF9F0` / `#CFC8D8` | Auto-shifted HSL | Top-left pearl rim blending to bottom-right iridescent dispersion |
| **Deep Base** | `#17151A` (plum-graphite) | `#10161B` | Muted complementary dark atmospheric backdrop (never `#000000` or navy) |

*Smart Diversity Rule:* If a wallpaper is nearly monochromatic (hue distance < 32° between Primary and Secondary, or < 28° for Tertiary), Secondary shifts ~58° and Tertiary ~130° in HSL so the UI always displays a layered multi-tone stack.

### How Wallpaper Transparency, Blur & 3D Sculpted Face Were Built
- **Windows / Web Dashboard (`brain/wallpaper_theme.py`, `brain/server.py`, `desktop_app.py`, `brain/dashboard/`):**
  - **Wallpaper Extraction:** Local-only `GET /local/wallpaper-theme` reads `HKCU\Control Panel\Desktop\WallPaper` on Windows (falling back to Windows DWM accent color or Pearl-Opal), clusters pixels into 24 hue bins via Pillow, and returns the 5-role stack + optional blurred 320×180 JPEG preview (`preview_data_url`). Disabled outside localhost / Windows so no file paths leak.
  - **Window Translucency:** `apply_window_backdrop_win32()` enables Windows 11 DWM Acrylic (`DWMWA_SYSTEMBACKDROP_TYPE = 3`, falling back to Mica `2`) in `desktop_app.py`, plus the blurred wallpaper layer behind the web canvas.
  - **3D Sculpted Face Mesh:** Pure offline `<canvas>` (`DPR <= 2`) renders a **13×13 procedural 3D head mesh** (forehead curve, brow ridge, recessed blinking eye sockets with luminous iris/pupil nodes, nose bridge/tip, cheekbones, jawline taper, chin, articulated mouth driven by speaking amplitude, depth-sorted translucent facets, multi-tone zone & Z-depth shading, orbiting neural sparks on `THINKING`, and damped mouse/`DeviceOrientationEvent` head tracking).
  - **Controls Added in Existing `Settings` (no extra tabs):** **`Color Mode`** (`Wallpaper` / `Pure Glass`), **`Glass Style`** (`Clear` / `Balanced` / `Frosted`), **`3D Effects`** (`On` / `Off`), persisted in `localStorage`.
- **Android Jetpack Compose (`android_agent/`):**
  - **Real Wallpaper Behind App:** `Theme.Jarvis.WallpaperGlass` (`values/themes.xml` & `values-v31/themes.xml`) sets `windowShowWallpaper="true"`, `windowBackground="@android:color/transparent"`, `windowIsTranslucent="true"`, and `windowBlurBehindEnabled="true"` (API 31+). `MainActivity` has no fixed `screenOrientation`, preventing Android 8+ crashes.
  - **OS Blur & Fallback:** `rememberCrossWindowBlurAndApply()` calls `Window.setBackgroundBlurRadius(...)` tuned by `Glass Style` and registers `addCrossWindowBlurEnabledListener` to automatically raise frost opacity if system blurs are disabled.
  - **Permission-Free Dynamic Palette:** `rememberJarvisColorStack()` uses Material You `dynamicDarkColorScheme(context)` on Android 12+ (API 31+) and `WallpaperManager.getWallpaperColors(FLAG_SYSTEM)` on API 27–30, enforcing the Smart Diversity Rule and overriding to `PearlOpalColorStack` in `Pure Glass` mode.
  - **3D Sculpted Face Mesh + Gyroscope Tracking:** Native Compose `Canvas` renders a **10×10 procedural 3D sculpted head mesh** with multi-tone zone/Z-depth shading, blinking recessed eyes, articulated mouth driven by `state.micLevel`, auto-calibrated `SensorManager` (`TYPE_ROTATION_VECTOR` with accelerometer fallback, registered in `DisposableEffect.onDispose` and paused on `ON_PAUSE`), and **double-tap on the face to re-center**.

### Verification & Phone Install Results

| Check | Status | Details |
|---|---|---|
| `brain/wallpaper_theme.py` diversity test | **PASS** | Produced distinct `primary`, `secondary`, `tertiary`, and `deep_base` (`#DB9657`, `#97D04D`, `#AAE3CF`, `#10161B`). |
| `node --check brain/dashboard/app.js` | **PASS** | Zero JavaScript syntax errors (`JS OK`). |
| Android APK Build (`gradlew.bat assembleDebug --no-daemon`, JDK 17 `jbr-17.0.14`) | **PASS** | `BUILD SUCCESSFUL in 45s` — 0 compile errors, 0 shader errors. |
| `adb install -r ...\app-debug.apk` (`d2258a8`) | **PASS** | `Performing Streamed Install` -> **`Success`**. |
| Launch & `logcat` crash check (`com.jarvis.companion`) | **PASS** | `Events injected: 1`; zero `AndroidRuntime:E` / `System.err:W` crashes (no `windowIsTranslucent` or `SensorManager` errors). |
| Phone Blur Settings Note | Info | On Android 12+, window-level blur follows **Settings → Accessibility / Display → Reduce transparency** (or **Developer Options → Allow window-level blurs**). If disabled on your device, JARVIS automatically switches to the higher-opacity frosted fallback. |


---

## 6. Fluid Liquid Squish/Bounce, 60–120 FPS & Portrait Crash Fix (2026-12-21)

### Phone Animation Scale Audit (`d2258a8`)
- `animator_duration_scale`: **`1.0`**
- `transition_animation_scale`: **`1.0`**
- `window_animation_scale`: **`1.0`**
*(Phone settings are already at normal speed — nothing was silently changed.)*

### Root Cause of Earlier Tab-Switch Crash & Portrait Lock Fix
- **Exact Crash Found:** `java.lang.IllegalArgumentException: Padding must be non-negative` at `JarvisAppUi.kt:608` when switching from **Settings** (`112.dp`) back to **JARVIS** (`0.dp`), because the bouncy spring `animateDpAsState` overshot below `0.dp` inside `Modifier.padding(start = gliderOffset)`.
- **Fix:** Replaced with draw-phase `Modifier.graphicsLayer { translationX = ...; scaleX = midStretch }` so overshoot bounces smoothly with zero layout crash.
- **Portrait Lock:** Set `android:windowIsTranslucent="false"` in `values/themes.xml` & `values-v31/themes.xml` (keeping `windowShowWallpaper="true"`, `windowBackground="@android:color/transparent"`, `windowBlurBehindEnabled="true"`), added `android:screenOrientation="portrait"` + `android:configChanges="orientation|screenSize|screenLayout|smallestScreenSize|keyboardHidden"` to `MainActivity`, and reassigned `window.attributes = params` for blur-behind.

### Buttons, Controls & Performance Upgraded
- **Android (`LiquidGlassEffects.kt`, `JarvisAppUi.kt`):**
  - Added reusable **`Modifier.liquidPress(...)`** driven by persistent `Animatable`s so even a 50ms quick tap visibly squishes (`0.91f`), rebounds elastically past `1.0f` (`Spring.DampingRatioMediumBouncy`, `stiffness = 380f`), sweeps a diagonal multi-tone gloss streak (`rimWarm → tertiary`), flashes the rim softly, and triggers subtle haptic feedback.
  - Applied to `JARVIS`/`Settings` tabs, `Mute/Unmute`, `Status Pill`, `Camera`, `Mic/Send`, `Color Mode` pills, `Glass Style` pills, `Scan QR Code`, `Test Connection`, `Save`, `Allow`, `Deny`, and wired shared `MutableInteractionSource` across `Advanced` buttons (`Load Model`, `Sync Notes`, `Wake PC`, `Self-Test`, `Meeting Scribe`, `Glasses HUD`, `Disconnect Service`).
  - Added **rubber-band horizontal stretch** (`scaleX` up to `1.14f` mid-glide) on the gliding `JARVIS`/`Settings` capsule, rotating chevron (`rotationZ`) + `animateContentSize` spring on `Advanced`, pre-allocated `Path()` reuse inside the 3D face `Canvas`, and `EnableHighRefreshRate()` for 90Hz/120Hz displays.
  - *Note:* A signed release build (`isMinifyEnabled = true`, R8) runs even smoother than `assembleDebug`; debug signing was kept so `adb install -r` preserves all app data.
- **Windows / Web (`brain/dashboard/styles.css`, `app.js`):**
  - Added JS-triggered **`.tap-bounce`** squish-and-overshoot pulse on every button/pill click, **`.glider-stretching`** rubber-band glide on the 2-tab pill indicator, and GPU-only elastic spring curves (`--spring-elastic`, `--spring-glide`).

### Build, Install & Crash Check Results
| Check | Status | Details |
|---|---|---|
| `node --check brain/dashboard/app.js` | **PASS** | `JS OK` — zero syntax errors. |
| Android `assembleDebug` (JDK 17 `jbr-17.0.14`) | **PASS** | `BUILD SUCCESSFUL in 29s` (0 errors). |
| `adb install -r ...\app-debug.apk` (`d2258a8`) | **PASS** | `Performing Streamed Install` → **`Success`** (app data intact). |
| Launch & `adb logcat -d -b crash` | **PASS** | `Events injected: 1`; **empty crash buffer** (zero `FATAL EXCEPTION`). |
