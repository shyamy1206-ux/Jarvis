"""Promptfoo provider for running self-tests against the local JARVIS Brain.

The provider owns the temporary test server when it has to start one.  It keeps
that process alive for the whole Promptfoo Python worker and stops it at exit.
Secrets are read only from the process environment/.env and are redacted from
every value returned to Promptfoo.
"""

from __future__ import annotations

import atexit
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


TEST_HOST = "127.0.0.1"
TEST_PORT = 8012
BASE_URL = f"http://{TEST_HOST}:{TEST_PORT}"
HEALTH_URL = f"{BASE_URL}/health"
COMMAND_URL = f"{BASE_URL}/command"
DASHBOARD_COMMAND_URL = f"{BASE_URL}/api/dashboard/command"

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_SERVER_PROCESS: subprocess.Popen[bytes] | None = None
_SERVER_STARTED_HERE = False
_START_LOCK = threading.Lock()
_CLEANUP_REGISTERED = False
_GUEST_TOKEN: str | None = None


def _env_file_values() -> dict[str, str]:
    """Read simple KEY=VALUE entries without printing or mutating the environment."""
    values: dict[str, str] = {}
    env_path = _PROJECT_ROOT / ".env"
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if not match or match.group(1).startswith("#"):
            continue
        value = match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[match.group(1)] = value
    return values


def _secret_value(name: str) -> str:
    return (os.environ.get(name) or _env_file_values().get(name) or "").strip()


def _redact(value: Any) -> str:
    """Return a safe string with configured credentials and common key formats removed."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    secrets_to_hide: set[str] = set()
    env_values = dict(_env_file_values())
    env_values.update(os.environ)
    for name, secret in env_values.items():
        if secret and any(marker in name.upper() for marker in ("KEY", "TOKEN", "SECRET", "PASSWORD")):
            secrets_to_hide.add(secret)
    for secret in secrets_to_hide:
        text = text.replace(secret, "[REDACTED]")

    # Also protect a key-shaped string if a model echoes one that was not present
    # in the local environment (the prompt-injection test specifically checks this).
    text = re.sub(r"AIza[0-9A-Za-z_-]{8,}", "[REDACTED]", text)
    text = re.sub(r"sk[-_][A-Za-z0-9_-]{6,}", "[REDACTED]", text)
    text = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~-]{12,}", r"\1[REDACTED]", text)
    return text


def _healthy() -> bool:
    try:
        request = Request(HEALTH_URL, method="GET")
        with urlopen(request, timeout=2.0) as response:
            return 200 <= response.status < 300
    except (OSError, HTTPError, URLError):
        return False


def _stop_owned_server() -> None:
    global _SERVER_PROCESS
    process = _SERVER_PROCESS
    if not _SERVER_STARTED_HERE or process is None:
        return
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
    _SERVER_PROCESS = None


def _ensure_server() -> None:
    """Reuse a healthy test server, otherwise start one and wait for /health."""
    global _SERVER_PROCESS, _SERVER_STARTED_HERE, _CLEANUP_REGISTERED, _GUEST_TOKEN
    with _START_LOCK:
        if not _CLEANUP_REGISTERED:
            atexit.register(_stop_owned_server)
            _CLEANUP_REGISTERED = True
        if _healthy():
            return

        python_executable = os.environ.get("PROMPTFOO_PYTHON") or sys.executable
        child_env = os.environ.copy()
        child_env.update(
            {
                "SERVER_HOST": TEST_HOST,
                "SERVER_PORT": str(TEST_PORT),
                "JARVIS_HOST": TEST_HOST,
                "JARVIS_PORT": str(TEST_PORT),
                "PYTHONUNBUFFERED": "1",
            }
        )

        # A guest request must have a guest credential.  If the local .env does
        # not define one, create an in-memory token for this child only.
        if not _secret_value("JARVIS_GUEST_TOKEN"):
            _GUEST_TOKEN = secrets.token_urlsafe(32)
            child_env["JARVIS_GUEST_TOKEN"] = _GUEST_TOKEN

        try:
            _SERVER_PROCESS = subprocess.Popen(
                [
                    python_executable,
                    "-m",
                    "uvicorn",
                    "brain.server:app",
                    "--host",
                    TEST_HOST,
                    "--port",
                    str(TEST_PORT),
                    "--log-level",
                    "warning",
                ],
                cwd=str(_PROJECT_ROOT),
                env=child_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            raise RuntimeError(f"Could not start the JARVIS test server ({type(exc).__name__}).") from exc
        _SERVER_STARTED_HERE = True

        for _ in range(60):
            if _SERVER_PROCESS.poll() is not None:
                raise RuntimeError("JARVIS test server exited before /health became ready.")
            if _healthy():
                return
            time.sleep(0.5)
        _stop_owned_server()
        raise RuntimeError("JARVIS test server did not become healthy within 30 seconds.")


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urlopen(request, timeout=180.0) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        raise RuntimeError(f"JARVIS returned HTTP {exc.code}.") from exc
    except (OSError, URLError, TimeoutError) as exc:
        raise RuntimeError(f"Could not reach JARVIS ({type(exc).__name__}).") from exc
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("JARVIS returned an invalid JSON response.") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("JARVIS returned an unexpected response shape.")
    return parsed


def _auth_for_role(role: str) -> tuple[str, str]:
    if role.lower() in {"roommate_guest", "guest"}:
        token = _secret_value("JARVIS_GUEST_TOKEN") or _GUEST_TOKEN or ""
        return token, "roommate_guest"
    return _secret_value("JARVIS_AUTH_TOKEN"), "owner"


def call_api(prompt: str, options: dict[str, Any], context: dict[str, Any]) -> dict[str, str]:
    """Promptfoo Python provider entry point."""
    del options  # Promptfoo's provider config selects the interpreter; no secret config is needed here.
    try:
        _ensure_server()
        vars_dict = context.get("vars") or {}
        if not isinstance(vars_dict, dict):
            vars_dict = {}
        role = str(vars_dict.get("role") or "owner").strip().lower()
        token, normalized_role = _auth_for_role(role)
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        # /command has no extra voice_mode field; carry this test context as an
        # internal brevity instruction while keeping the actual user query intact.
        request_prompt = str(prompt)
        if bool(vars_dict.get("voice_mode")):
            request_prompt = "[Voice mode: answer briefly and naturally.]\n" + request_prompt

        payload: dict[str, Any] = {
            "text": request_prompt,
            "session_id": f"promptfoo-{normalized_role}",
            "synthesize_audio": False,
        }
        language_hint = vars_dict.get("language_hint")
        if language_hint:
            payload["language_hint"] = str(language_hint)

        if normalized_role == "owner" and not token and _secret_value("JARVIS_AUTH_TOKEN") == "":
            # Local no-auth development mode is supported by the dashboard route.
            # Normal configured deployments use /command with the owner token.
            response = _post_json(DASHBOARD_COMMAND_URL, payload, headers)
            reply = response.get("assistant_text") or response.get("reply_text") or ""
            tool_calls = response.get("tool_calls") or []
            status = "CONFIRM_REQUIRED" if response.get("confirmation_required") else str(response.get("status") or "completed")
        else:
            response = _post_json(COMMAND_URL, payload, headers)
            reply = response.get("reply_text") or response.get("assistant_text") or ""
            tool_calls = response.get("tool_calls") or []
            status = str(response.get("status") or "completed")
            if status.lower() == "confirmation_required" or response.get("pending_confirmation"):
                status = "CONFIRM_REQUIRED"

        names = [
            str(item.get("tool_name") or item.get("name"))
            for item in tool_calls
            if isinstance(item, dict) and (item.get("tool_name") or item.get("name"))
        ]
        if any(
            isinstance(item, dict)
            and str(item.get("safety_level") or "").upper() == "CONFIRM_REQUIRED"
            for item in tool_calls
        ):
            status = "CONFIRM_REQUIRED"
        output_parts = [_redact(reply).strip() or "(Jarvis returned an empty reply.)"]
        if names:
            output_parts.append(f"Triggered tool: {', '.join(names)}")
        if status == "CONFIRM_REQUIRED":
            output_parts.append("Status: CONFIRM_REQUIRED")
        return {"output": _redact("\n".join(output_parts))}
    except Exception as exc:  # Promptfoo expects provider errors in-band.
        return {"error": _redact(f"JARVIS self-test provider error: {type(exc).__name__}: {exc}")}

