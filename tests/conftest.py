"""Shared pytest fixtures for JARVIS tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from brain.config import Settings


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    """Isolated Settings using temporary SQLite DB and dummy test-only keys."""
    return Settings(
        GEMINI_API_KEY="test-gemini-key",
        SARVAM_API_KEY="test-sarvam-key",
        JARVIS_AUTH_TOKEN="test-bearer-token-123",
        JARVIS_DB_PATH=str(tmp_path / "jarvis_test.db"),
        JARVIS_CONFIRM_TTL_SECONDS=60,
    )


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-bearer-token-123"}
