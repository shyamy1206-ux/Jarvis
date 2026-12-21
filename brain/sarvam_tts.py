"""Sarvam AI Bulbul V4 Flash Text-to-Speech client."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from typing import Any

import httpx

from brain.config import Settings
from brain.language import sanitize_spoken_reply, to_sarvam_tts_language
from shared.protocol import LanguageCode

SUPPORTED_TTS_LANGUAGES = {
    "hi-IN", "bn-IN", "ta-IN", "te-IN", "gu-IN",
    "kn-IN", "ml-IN", "mr-IN", "pa-IN", "od-IN", "en-IN",
}
SUPPORTED_SAMPLE_RATES = {8000, 16000, 22050, 24000, 32000, 44100, 48000}
SUPPORTED_CODECS = {"wav", "mp3", "aac", "flac", "linear16", "mulaw", "alaw", "opus"}


class SarvamTTSError(RuntimeError):
    """Raised when Sarvam TTS configuration or API call fails."""


@dataclass
class TTSResult:
    """Synthesized speech audio returned by Sarvam Bulbul V4 Flash."""

    audio_base64: str
    audio_bytes: bytes
    codec: str
    language_code: str
    sample_rate: int


class SarvamTTSClient:
    """Async REST client for Sarvam AI POST /text-to-speech (model=bulbul:v4-flash)."""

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

    async def synthesize(
        self,
        text: str,
        *,
        language: LanguageCode | str = LanguageCode.EN,
        speaker: str | None = None,
        pace: float = 1.0,
        pitch: float = 0.0,
        loudness: float = 1.0,
        temperature: float = 0.6,
        sample_rate: int | None = None,
        codec: str | None = None,
        enable_preprocessing: bool = True,
    ) -> TTSResult:
        """Synthesize short spoken text into audio via Bulbul V4 Flash."""
        if not self.settings.sarvam_api_key:
            raise SarvamTTSError("SARVAM_API_KEY is not configured. Set it in .env.")

        cleaned_text = sanitize_spoken_reply(text)
        if not cleaned_text:
            raise SarvamTTSError("Cannot synthesize empty text.")
        if len(cleaned_text) > 2500:
            raise SarvamTTSError("Text exceeds Sarvam REST limit of 2500 characters.")

        if isinstance(language, LanguageCode):
            lang_code = to_sarvam_tts_language(language)
        else:
            lang_code = language
        if lang_code not in SUPPORTED_TTS_LANGUAGES:
            raise SarvamTTSError(
                f"Unsupported Sarvam TTS language_code '{lang_code}'. "
                "Use e.g. 'en-IN', 'hi-IN', or 'mr-IN' (en-US is rejected)."
            )

        out_rate = sample_rate or self.settings.sarvam_tts_sample_rate
        if out_rate not in SUPPORTED_SAMPLE_RATES:
            raise SarvamTTSError(f"Unsupported sample rate: {out_rate}")

        out_codec = (codec or self.settings.sarvam_tts_codec).lower()
        if out_codec not in SUPPORTED_CODECS:
            raise SarvamTTSError(f"Unsupported output codec: {out_codec}")

        url = f"{self.settings.sarvam_base_url.rstrip('/')}/text-to-speech"
        headers = {
            "api-subscription-key": self.settings.sarvam_api_key,
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "text": cleaned_text,
            "language_code": lang_code,
            "model": self.settings.sarvam_tts_model,
            "speaker": (speaker or self.settings.sarvam_tts_speaker).strip().lower(),
            "pace": max(0.5, min(2.0, pace)),
            "pitch": max(-0.5, min(0.5, pitch)),
            "loudness": max(0.1, min(2.5, loudness)),
            "temperature": max(0.01, min(1.0, temperature)),
            "speech_sample_rate": out_rate,
            "output_audio_codec": out_codec,
            "enable_preprocessing": enable_preprocessing,
        }

        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=self.timeout_seconds)
        response: httpx.Response | None = None
        last_exc: Exception | None = None
        try:
            for attempt in range(self.max_retries + 1):
                try:
                    response = await asyncio.wait_for(
                        client.post(url, headers=headers, json=payload),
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
                    raise SarvamTTSError(f"Sarvam TTS network error: {exc}") from exc
        finally:
            if owns_client:
                await client.aclose()
        if response is None:
            raise SarvamTTSError(f"Sarvam TTS network error: {last_exc}")

        if response.status_code >= 400:
            raise SarvamTTSError(
                f"Sarvam TTS failed with HTTP {response.status_code}: {response.text[:300]}"
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise SarvamTTSError("Sarvam TTS returned invalid JSON.") from exc

        audios = body.get("audios") or []
        if not audios or not isinstance(audios[0], str):
            raise SarvamTTSError("Sarvam TTS response did not contain audio data.")

        audio_b64 = audios[0]
        try:
            raw_audio = base64.b64decode(audio_b64)
        except ValueError as exc:
            raise SarvamTTSError("Sarvam TTS returned invalid base64 audio.") from exc

        return TTSResult(
            audio_base64=audio_b64,
            audio_bytes=raw_audio,
            codec=out_codec,
            language_code=lang_code,
            sample_rate=out_rate,
        )
