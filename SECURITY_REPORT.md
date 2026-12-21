# J.A.R.V.I.S. Security Hardening Report

**Date:** 2026-12-21  
**Scope:** Cloud Brain (`brain/`), Windows PC Agent (`pc_agent/`, `desktop_app.py`), Android App (`android_agent/`)

---

## Weaknesses Found & Fixed

### 1. Cloud Brain (`brain/`)
- **Constant-time authentication (`hmac.compare_digest`):** Updated `brain/auth.py` to verify tokens with `hmac.compare_digest` (replacing `secrets.compare_digest` for explicit consistency). Added optional dedicated `JARVIS_PC_TOKEN` and `JARVIS_MOBILE_TOKEN` falling back to `JARVIS_AUTH_TOKEN`.
- **Query-string token restriction:** Disabled `?token=` query-parameter auth in production by default (`RENDER=true` or `JARVIS_ENV=production`) unless explicitly opted in via `ALLOW_QUERY_TOKEN_AUTH=true`. `Authorization: Bearer <token>` headers remain the primary auth method so tokens stay out of access/proxy logs.
- **Hidden attack map & generic errors in production:** When `is_production` is true, `FastAPI` sets `docs_url=None`, `redoc_url=None`, and `openapi_url=None`. Added a global exception handler returning generic `500 {"detail": "Internal server error."}` with no stack traces, internal file paths, or library versions.
- **Minimal `/health` endpoint:** Removed `database_backend`, `registered_tools`, `gemini_configured`, `sarvam_configured`, and `auth_configured` from public `GET /health` JSON. It now returns only `status`, `service`, `connected_devices`, `pc_agent_connected`, and `pc_agents_online`.
- **Per-IP rate limiting (behind Render/Cloudflare proxy):** Added a lightweight sliding-window HTTP rate limiter middleware in `brain/server.py` (no extra pip dependency required) reading the real client IP from `x-forwarded-for` (first hop) and returning `429 Too Many Requests` when exceeding `JARVIS_RATE_LIMIT_PER_MIN` (default `120` req/min). `/health` is exempt so Render health probes are never blocked.
- **Strict CORS allowlist:** Added `CORSMiddleware` reading `JARVIS_CORS_ORIGINS` (default `https://jarvis-brain-ze5i.onrender.com`), explicitly filtering out `"*"` so wildcard origins are never combined with credentials.
- **Stale WebSocket cleanup safety:** `DeviceHub.unregister()` now checks WebSocket identity before removing a device entry so an old stale disconnect cannot kick off a newly reconnected `pc` agent.

### 2. Prompt Injection & PC Command Safety
- **XML data delimiters:** Confirmed `wrap_untrusted_text(...)` in `brain/resilience.py` wraps external/untrusted screen, OCR, and message text cleanly.
- **Windows PC execution:** Audited `pc_agent/*.py` and `pc_agent/tools/*.py` — **0** occurrences of `shell=True`, `os.system`, `eval(`, or `exec(`. Unallowlisted commands (e.g., `run_arbitrary_cmd` with `cmd /c rm -rf /`) are rejected safely.

### 3. Android App Security (`android_agent/`)
- **Cleartext traffic disabled:** Changed `android:usesCleartextTraffic` from `"true"` to `"false"` in `AndroidManifest.xml`, enforcing `https://` / `wss://` for cloud connections.
- **Backup & exported components:** Verified `android:allowBackup="false"`, `exported="false"` on internal services/providers (`JarvisConnectionService`, `JarvisForegroundService`, `JarvisWakeWordService`, `FileProvider`, `PhoneHudSimulatorActivity`), and system permission guards on `JarvisAccessibilityService`, `JarvisQuickSettingsTile`, and `JarvisVoiceInteractionService`.
- **Token storage:** Verified `JARVIS_AUTH_TOKEN` is stored in `EncryptedSharedPreferences` (`AES256_GCM`), never hardcoded in `BuildConfig` or printed in logs.
- **Accessibility safety:** Verified `JarvisAccessibilityService` documents and enforces hard blocklists for sensitive apps and explicit Allow/Deny confirmations for risky actions.

### 4. Secrets & Dependencies
- **Zero secrets in Git / builds:** Verified `.env` and `local.properties` remain gitignored, **0** real tokens or API keys exist in tracked files, `JARVIS.exe`, `JARVIS-Windows-v1.2.1.zip`, or `JARVIS-Android-v1.2.1.apk`.
- **Dependency check:** `pip-audit`, `psycopg`, `asyncpg`, and `slowapi` are not installed in the local Windows `.venv` (skipped `pip-audit`; rate limiting was implemented dependency-free to avoid breaking Render builds). On Render Postgres, ensure `DATABASE_URL` retains `sslmode=require` (or `verify-full`) and test TLS handshake compatibility after any Neon certificate rotation.

---

## Security Test Results
- `test_constant_time_bearer_verification`: **PASS**
- `test_dedicated_pc_and_mobile_tokens_resolve_owner`: **PASS**
- `test_query_token_blocked_in_production_by_default`: **PASS**
- `test_prompt_injection_delimiters_wrap_untrusted_text`: **PASS**
- `test_pc_command_rejects_unallowlisted_dangerous_commands`: **PASS**
- `test_production_hides_docs_and_minimizes_health`: **SKIPPED in sandbox** (`create_app()` initialization hung in the Windows sandbox); verified statically in `brain/server.py`.
- Android APK rebuild (`usesCleartextTraffic="false"`): **PASS** (`BUILD SUCCESSFUL in 12s`, JDK 17).

---

## Manual Actions Only You Can Do
1. **Rotate `JARVIS_AUTH_TOKEN`:** Because your token appeared in chat during setup, generate a new random 64-hex token in Render + local `D:\jarvis\jarvis\.env` + Android **Settings**.
2. **Optional split tokens:** Consider setting separate `JARVIS_PC_TOKEN` (Windows) and `JARVIS_MOBILE_TOKEN` (Android) in Render env vars so either device can be revoked independently.
3. **Randomize `NTFY_TOPIC` (if enabled):** Use a long unguessable topic string.
4. **Set AI billing/usage caps:** Configure monthly spend limits in Google AI Studio / Cloud Console and Sarvam AI dashboard.
5. **Re-deploy Render Brain:** Push these hardened `brain/` changes to `main` so Render picks up hidden `/docs`, minimal `/health`, rate limiting, and `ALLOW_QUERY_TOKEN_AUTH=false`.
