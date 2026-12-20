"""OS-level secret storage via ``keyring`` (Windows Credential Manager).

Stores ``GEMINI_API_KEY``, ``SARVAM_API_KEY``, and ``JARVIS_AUTH_TOKEN`` inside
the OS credential vault when running as the packaged desktop app (or when
explicitly enabled via ``JARVIS_USE_KEYRING=1``), gracefully falling back to
environment / ``.env`` values in dev and test mode.

Raw API keys are NEVER logged or written to ``settings.json``.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Protocol

from shared.app_paths import is_packaged

logger = logging.getLogger(__name__)

KEYRING_SERVICE_NAME = "JarvisAssistant"
MANAGED_SECRET_NAMES: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "SARVAM_API_KEY",
    "JARVIS_AUTH_TOKEN",
    "NTFY_TOPIC",
    "NTFY_TOKEN",
)


class KeyringBackend(Protocol):
    def get_password(self, service_name: str, username: str) -> str | None: ...
    def set_password(self, service_name: str, username: str, password: str) -> None: ...
    def delete_password(self, service_name: str, username: str) -> None: ...


def _load_keyring() -> KeyringBackend | None:
    try:
        import keyring  # type: ignore[import-not-found]

        return keyring
    except Exception:  # noqa: BLE001
        return None


def should_use_os_keyring(*, override: bool | None = None) -> bool:
    """Return True when secrets should be stored/read via Windows Credential Manager."""
    if override is not None:
        return bool(override)
    env_flag = os.environ.get("JARVIS_USE_KEYRING", "").strip().lower()
    if env_flag in {"1", "true", "yes", "on"}:
        return True
    if env_flag in {"0", "false", "no", "off"}:
        return False
    return is_packaged()


class SecretsStore:
    """Unified secret vault reading/writing OS keyring with safe env fallback."""

    def __init__(
        self,
        *,
        service_name: str = KEYRING_SERVICE_NAME,
        use_keyring: bool | None = None,
        keyring_backend: KeyringBackend | None = None,
    ) -> None:
        self.service_name = service_name
        self._explicit_use_keyring = use_keyring
        self._injected_backend = keyring_backend

    def _backend(self) -> KeyringBackend | None:
        if not should_use_os_keyring(override=self._explicit_use_keyring):
            return None
        if self._injected_backend is not None:
            return self._injected_backend
        return _load_keyring()

    @property
    def keyring_active(self) -> bool:
        """True if the OS keyring backend is enabled and available."""
        return self._backend() is not None

    def get_secret(self, name: str, *, fallback_env: bool = True) -> str:
        """Read a secret from OS Credential Manager, falling back to env in dev mode."""
        key = (name or "").strip().upper()
        if not key:
            return ""
        backend = self._backend()
        if backend is not None:
            try:
                val = backend.get_password(self.service_name, key)
                if val is not None and str(val).strip():
                    return str(val).strip()
            except Exception as exc:  # noqa: BLE001
                logger.warning("OS keyring read failed for %s (%s); using env fallback.", key, type(exc).__name__)
        if fallback_env:
            return os.environ.get(key, "").strip()
        return ""

    def set_secret(self, name: str, value: str) -> bool:
        """Write or delete a secret in OS Credential Manager (never logs the value)."""
        key = (name or "").strip().upper()
        cleaned = (value or "").strip()
        if not key:
            return False
        backend = self._backend()
        if backend is None:
            return False
        try:
            if not cleaned:
                self.delete_secret(key)
                return True
            backend.set_password(self.service_name, key, cleaned)
            logger.info("Stored secret %s in OS credential vault (%s).", key, self.service_name)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("OS keyring write failed for %s (%s).", key, type(exc).__name__)
            return False

    def delete_secret(self, name: str) -> bool:
        """Remove a secret from OS Credential Manager cleanly (idempotent)."""
        key = (name or "").strip().upper()
        if not key:
            return False
        backend = self._backend()
        if backend is None:
            return False
        try:
            backend.delete_password(self.service_name, key)
            logger.info("Removed secret %s from OS credential vault (%s).", key, self.service_name)
            return True
        except Exception:  # noqa: BLE001
            # Missing entry or backend-specific PasswordDeleteError is treated as clean deletion.
            return True

    def load_all(self, *, fallback_env: bool = True) -> dict[str, str]:
        """Return all managed secrets (safe dict in memory only; never persist raw)."""
        return {name: self.get_secret(name, fallback_env=fallback_env) for name in MANAGED_SECRET_NAMES}

    def status_summary(self) -> dict[str, Any]:
        """Return non-sensitive metadata suitable for Dashboard display."""
        active = self.keyring_active
        return {
            "backend": "windows_credential_manager" if active else "env_fallback",
            "keyring_active": active,
            "service_name": self.service_name,
            "secrets_set": {name: bool(self.get_secret(name)) for name in MANAGED_SECRET_NAMES},
        }
