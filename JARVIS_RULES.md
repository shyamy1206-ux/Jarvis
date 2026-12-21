# JARVIS Non-Negotiable Rules

Read this file first before making any code, UI, backend, or Android change in `D:\jarvis\jarvis`.

---

## 1. Clean 2-Tab Dark Iron Man UI
- Keep **strictly 2 frosted pill tabs**: **`JARVIS`** and **`Settings`**.
- Do **not** add extra tabs, dev panels, debug banners, or home-screen clutter.
- Avoid stuck red/warning banners on the main screen; surface setup status quietly inside `Settings`.
- Keep a **single Mic / Send icon** in the bottom input pill on the `JARVIS` tab.
- Keep `enableEdgeToEdge()`, `safeDrawingPadding()`, and `imePadding()` on Android so nothing hides behind the status bar, navigation bar, or keyboard.

---

## 2. Cloud Brain (Render + Neon) & PC Agent Architecture
- The Brain runs on **Render** backed by **Neon Postgres (`DATABASE_URL`)**, with **SQLite** as the automatic local fallback when `DATABASE_URL` is empty.
- Windows PC acts as a paired **`wss://` PC Agent** connecting out to the Cloud Brain (no port forwarding required).
- Keep all reminders, chat sessions, and solved documents persisted in Postgres/SQLite so they survive restarts.

---

## 3. Multilingual Voice & Natural Replies
- Understand and reply in **English, Marathi, Hindi, Hinglish, and Minglish**.
- Single-word wake word: **`"Jarvis"`**.
- Direct command voice capture uses **`AudioRecord` + RMS VAD** (no Google popup, no early cutoff chime).
- Speak replies using **Sarvam AI TTS** first; fall back to system TTS **only** when offline, unreachable, or `SARVAM_API_KEY` is missing/rejected.

---

## 4. Direct Execution vs. Approval Safety Gate
- **Execute directly** for everyday safe actions: opening apps, YouTube searches, lock/sleep (unless toggled to ask), answering questions, reading camera/screen vision, generating/solving study documents.
- Show the frosted **Allow / Deny** card **only** for risky or external/irreversible actions: `shutdown`, `restart`, `delete`, `remove`, `Send`, `Pay`, `Transfer`, `Post`, `Publish`, `Call`, `Buy`, `Order`, `Uninstall`, `Submit`.

---

## 5. Cross-App Accessibility Safety Guardrails
- Enforce the **hard blocklist** in both Kotlin (`ScreenAgentSafety.kt`) and Python (`brain/screen_agent.py`): never read, screenshot, or tap inside **UPI, payment, banking, wallet, authenticator, password manager, or Android permission/security installer screens**.
- Cap automated screen-agent loops at **max 25 steps** and stop if the exact same screen repeats **3 times**.
- Show the tiny floating **`■ Stop JARVIS`** overlay pill **only** while an automated task is actively running, and hide it immediately when finished.
- Keep the one-tap **`Pause for UPI / Banking`** button (`disableSelf()`) inside **Settings → Phone Control**.
- Never add unrelated high-risk Android permissions (`READ_SMS`, `RECEIVE_SMS`, `READ_CALL_LOG`, etc.).

---

## 6. Secrets & Git Safety
- **Never commit `.env`, API keys, tokens, keystores, logs, or databases** to GitHub.
- Never paste secret values into code, docs, tests, or `ntfy` notification payloads (`JARVIS_AUTH_TOKEN` is strictly forbidden inside `ntfy`).
- Always verify `.gitignore` and `git status` before pushing.
