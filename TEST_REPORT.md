# Universal Cross-App Android Task Engine ("See -> Think -> Act") Test Report

**Date:** 2026-12-21  
**Scope:** Brain planner & document solver (`brain/screen_agent.py`, `brain/server.py`) and Android Accessibility screen agent (`android_agent/`)

---

## 1. What Was Built

1. **Universal Brain Task Planner & Multi-Document Solver (`brain/screen_agent.py`, `brain/server.py`):**
   - `POST /agent/step`: Uses the configured Gemini model (`GEMINI_MODEL`) to pick **one atomic next action** (`open_app`, `tap_node`, `tap_xy`, `type_text`, `scroll`, `back`, `home`, `share_to_jarvis`, `ask_user`, `confirm_action`, or `done`) plus a short plain-language `reason`. Works across any normal Android app in English, Marathi, Hindi, Hinglish, or Minglish.
   - `POST /agent/solve_document`: Accepts multipart file uploads (PDF, Office `.docx`, images, plain text) or JSON text + instructions (e.g., `"answer every question for 7 marks each"`). Sends smaller files inline and PDFs/files **> 15 MB** via the **Gemini Files API**, generates structured exam-ready answers matching the requested marks weightage, saves the conversation to `MemoryStore` (SQLite / Neon Postgres compatible), and returns the exact `session_id`.
   - `GET /agent/session/{session_id}/messages`: Lets Android load and open the exact solved chat session immediately.
   - Smart routing: prefers grabbing files/text from App A via `Share -> JARVIS` and running `/agent/solve_document`, while still allowing direct navigation into the standalone Gemini app or any other app when explicitly requested.

2. **Android Accessibility Screen Agent (`android_agent/`):**
   - `JarvisAccessibilityService` registered cleanly in `AndroidManifest.xml` with `BIND_ACCESSIBILITY_SERVICE` and `accessibility_service_config.xml` (`canRetrieveWindowContent`, `canPerformGestures`, `canTakeScreenshot` on API 30+, `flagRetrieveInteractiveWindows`, `flagReportViewIds`). Zero high-risk SMS/call-log permissions added.
   - Generic `ACTION_SEND` share receiver in `MainActivity` accepting `text/*`, `image/*`, `application/pdf`, Office documents, and `*/*` fallback.
   - `ScreenAgentRunner` executing the **See -> Think -> Act** loop with compact UI tree extraction, conditional scaled JPEG screenshot (API 30+), adaptive UI settle wait, 25-step limit, 3-repeat stall stop, and a tiny floating `TYPE_ACCESSIBILITY_OVERLAY` **Stop** pill shown only while running.
   - Hard on-device safety guardrails (`ScreenAgentSafety.kt`):
     - **Hard blocklist:** refuses to read, screenshot, or tap inside UPI, payment, banking, wallet, authenticator, password manager, and Android permission/security installer screens.
     - **Human confirmation gate:** pauses with the frosted-glass **Allow / Deny** card before tapping irreversible final buttons (`Send`, `Pay`, `Transfer`, `Delete`, `Remove`, `Post`, `Publish`, `Call`, `Buy`, `Order`, `Uninstall`, `Submit`, `Checkout`).

3. **Minimal 2-Tab UI & UPI-Safe Pause (`JarvisAppUi.kt`):**
   - Kept strictly **2 tabs** (`JARVIS` and `Settings`), Cloud Brain (Render + Neon) compatibility, single-word `"Jarvis"` wake word, and direct voice capture/replies intact.
   - Added compact **Settings → Phone Control** card with:
     - Status pill: `Cross-App Control: Enabled / Off` (one tap opens Accessibility Settings + inline guide for `"Allow restricted settings"`).
     - One-tap **`Pause for UPI / Banking`** button calling `disableSelf()` cleanly (no `WRITE_SECURE_SETTINGS` needed).

---

## 2. Test & Build Results

| Check | Result | Details |
|---|---|---|
| `POST /agent/step` (Marathi WhatsApp → SY official → DSA QB → `share_to_jarvis`) | **PASS** | Validated step 1 (`open_app`: `WhatsApp`) and step 2 (`share_to_jarvis`: node index `2`). |
| `POST /agent/step` (Non-WhatsApp Gmail → Notes flow) | **PASS** | Validated `open_app` (`Gmail`) and `tap_node` on inbox item. |
| `POST /agent/solve_document` (7-mark Q&A + session save) | **PASS** | Extracted marks weightage (`7`), saved user + assistant messages into `MemoryStore`, returned `solve-*` `session_id`, verified `GET /agent/session/{id}/messages`. |
| `POST /agent/solve_document` (Large PDF > 15 MB) | **PASS** | Routed through Gemini Files API (`used_files_api=True`) and cleaned up temp uploaded file. |
| Safety blocklist & confirmation gate | **PASS** | Blocked Google Pay, PhonePe, Paytm, BHIM, Bitwarden, 1Password, Permission Controller, and Settings password screens; blocked `open_app("PhonePe")`; upgraded `tap_node("Send")` to `confirm_action` with `requires_confirmation=True`; enforced 25-step cap. |
| Python unit test suite (`pytest -q tests/test_screen_agent.py`) | **PASS** | `5 passed in 4.66s` (using isolated SQLite DB `DATABASE_URL=""`). |
| Android Debug APK (`assembleDebug`, JDK 17 `jbr-17.0.14`) | **PASS** | `BUILD SUCCESSFUL in 38s` (`D:\jarvis\jarvis\android_agent\app\build\outputs\apk\debug\app-debug.apk`, `94.3 MB`). |
| Phone Install & Launch (`adb install -r`, `d2258a8`) | **PASS** | `Performing Streamed Install` → `Success`; launched `com.jarvis.companion` via `monkey` (`Events injected: 1`). |

---

## 3. One-Time Phone Steps to Unlock Accessibility (After Install)

Because Android protects sideloaded APKs with **Restricted settings**, do this once on your phone:

1. If Android greys out JARVIS in Accessibility Settings, open **Settings → Apps → JARVIS → ⋮ (top-right menu) → Allow restricted settings** (confirm with fingerprint/PIN).
2. Open **JARVIS → Settings → Phone Control** and tap **`Cross-App Control: Off`** (or **Enable Control**).
3. In **Accessibility → Downloaded / Installed apps → JARVIS**, toggle **Use JARVIS** **ON** and tap **Allow**.
4. Return to **JARVIS** — the pill will now show **`Cross-App Control: Enabled`**.
5. Anytime you are about to use GPay/PhonePe/banking apps, tap **`Pause for UPI / Banking`** in **Settings → Phone Control** (even though UPI/banking apps are already hard-blocked automatically).
