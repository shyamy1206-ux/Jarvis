"""Sarvam AI Saaras V4 (codemix) Speech-to-Text client."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from brain.config import Settings


class SarvamSTTError(RuntimeError):
    """Raised when Sarvam STT configuration or API call fails."""


@dataclass
class STTResult:
    """Normalized transcription result from Sarvam Saaras V4."""

    transcript: str
    language_code: str | None = None
    raw_response: dict[str, Any] | None = None


class SarvamSTTClient:
    """Async REST client for Sarvam AI POST /speech-to-text (model=saaras:v4, mode=codemix)."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.settings = settings
        self._http_client = http_client
        self.timeout_seconds = timeout_seconds

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "audio.wav",
        content_type: str = "audio/wav",
        language_code: str | None = None,
        keyterms: list[str] | None = None,
    ) -> STTResult:
        """Transcribe audio bytes using Sarvam Saaras V4 in codemix mode."""
        if not self.settings.sarvam_api_key:
            raise SarvamSTTError("SARVAM_API_KEY is not configured. Set it in .env.")
        if not audio_bytes:
            raise SarvamSTTError("Audio payload is empty.")

        url = f"{self.settings.sarvam_base_url.rstrip('/')}/speech-to-text"
        headers = {"api-subscription-key": self.settings.sarvam_api_key}
        data: dict[str, Any] = {
            "model": self.settings.sarvam_stt_model,
            "mode": self.settings.sarvam_stt_mode,
        }
        if language_code:
            data["language_code"] = language_code
        if keyterms:
            # Sarvam Saaras V4 accepts up to 50 custom keyterms (<=64 chars each)
            data["keyterms"] = [term[:64] for term in keyterms[:50]]

        files = {"file": (filename, audio_bytes, content_type)}

        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=self.timeout_seconds)
        try:
            response = await client.post(url, headers=headers, data=data, files=files)
        except httpx.HTTPError as exc:
            raise SarvamSTTError(f"Sarvam STT network error: {exc}") from exc
        finally:
            if owns_client:
                await client.aclose()

        if response.status_code >= 400:
            raise SarvamSTTError(
                f"Sarvam STT failed with HTTP {response.status_code}: {response.text[:300]}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise SarvamSTTError("Sarvam STT returned invalid JSON.") from exc

        transcript = str(payload.get("transcript", "")).strip()
        if not transcript:
            raise SarvamSTTError("Sarvam STT returned an empty transcript.")

        detected_code = payload.get("language_code")
        return STTResult(
            transcript=transcript,
            language_code=str(detected_code) if detected_code else None,
            raw_response=payload,
        )
