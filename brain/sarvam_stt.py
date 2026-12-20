"""Sarvam AI Saaras V4 (codemix) Speech-to-Text client."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import asyncio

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
        timeout_seconds: float = 20.0,
        max_retries: int = 2,
    ) -> None:
        self.settings = settings
        self._http_client = http_client
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, int(max_retries))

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
        response: httpx.Response | None = None
        last_exc: Exception | None = None
        try:
            for attempt in range(self.max_retries + 1):
                try:
                    response = await asyncio.wait_for(
                        client.post(url, headers=headers, data=data, files=files),
                        timeout=self.timeout_seconds,
                    )
                    if response.status_code in {429, 502, 503, 504} and attempt < self.max_retries:
                        await asyncio.sleep(0.35 * (2**attempt))
                        continue
                    break
                except (httpx.HTTPError, asyncio.TimeoutError) as exc:
                    last_exc = exc
                    if attempt < self.max_retries:
                        await asyncio.sleep(0.35 * (2**attempt))
                        continue
                    raise SarvamSTTError(f"Sarvam STT network error: {exc}") from exc
        finally:
            if owns_client:
                await client.aclose()
        if response is None:
            raise SarvamSTTError(f"Sarvam STT network error: {last_exc}")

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
