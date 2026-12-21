"""On-demand Vision & OCR helper supporting local Ollama (qwen3-vl:4b) and Gemini 3.5 Flash Lite."""

from __future__ import annotations

import base64
import logging
from typing import Any

import httpx

from brain.config import Settings, get_settings
from brain.language import detect_language, sanitize_spoken_reply

logger = logging.getLogger(__name__)


class VisionError(RuntimeError):
    """Raised when vision configuration, network, or model execution fails."""


async def analyze_image(
    image_bytes: bytes,
    question: str,
    *,
    settings: Settings | None = None,
    provider: str | None = None,
    http_client: httpx.AsyncClient | None = None,
    genai_client: Any | None = None,
    mime_type: str = "image/png",
    timeout_seconds: float = 60.0,
) -> dict[str, Any]:
    """Analyze a single explicitly captured image with Ollama qwen3-vl:4b or Gemini 3.5 Flash Lite.

    Never captures screens itself — caller must pass explicit user-triggered image bytes.
    """
    if not image_bytes:
        raise VisionError("Image payload is empty.")
    cleaned_q = (question or "").strip() or "Explain clearly what is shown on this screen."

    cfg = settings or get_settings()
    if provider:
        selected = provider.strip().lower()
    elif cfg.gemini_api_key:
        selected = "gemini"
    else:
        selected = (cfg.vision_provider or "ollama").strip().lower()
    lang = detect_language(cleaned_q)
    prompt = (
        f"Answer the user's question about this screenshot in {lang.value}. "
        f"Be concise (2-4 short spoken sentences), plain text only, no markdown symbols.\n"
        f"Question: {cleaned_q}"
    )

    if selected == "ollama":
        try:
            return await _analyze_with_ollama(
                image_bytes=image_bytes,
                prompt=prompt,
                cfg=cfg,
                language=lang.value,
                http_client=http_client,
                timeout_seconds=timeout_seconds,
            )
        except VisionError:
            if cfg.gemini_api_key:
                logger.warning("Ollama vision unavailable; falling back to Gemini vision.")
                return _analyze_with_gemini(
                    image_bytes=image_bytes,
                    prompt=prompt,
                    cfg=cfg,
                    language=lang.value,
                    mime_type=mime_type,
                    genai_client=genai_client,
                )
            raise
    if selected == "gemini":
        return _analyze_with_gemini(
            image_bytes=image_bytes,
            prompt=prompt,
            cfg=cfg,
            language=lang.value,
            mime_type=mime_type,
            genai_client=genai_client,
        )
    raise VisionError(f"Unsupported VISION_PROVIDER '{selected}'. Use 'ollama' or 'gemini'.")


async def _analyze_with_ollama(
    *,
    image_bytes: bytes,
    prompt: str,
    cfg: Settings,
    language: str,
    http_client: httpx.AsyncClient | None,
    timeout_seconds: float,
) -> dict[str, Any]:
    url = f"{cfg.ollama_base_url.rstrip('/')}/api/chat"
    img_b64 = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "model": cfg.ollama_vision_model,
        "stream": False,
        "messages": [
            {
                "role": "user",
                "content": prompt,
                "images": [img_b64],
            }
        ],
    }

    owns = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout_seconds)
    try:
        resp = await client.post(url, json=payload)
    except httpx.HTTPError as exc:
        raise VisionError(
            f"Ollama vision request failed at {cfg.ollama_base_url}: {exc}. "
            f"Make sure Ollama is running and '{cfg.ollama_vision_model}' is pulled."
        ) from exc
    finally:
        if owns:
            await client.aclose()

    if resp.status_code >= 400:
        raise VisionError(f"Ollama vision returned HTTP {resp.status_code}: {resp.text[:300]}")

    try:
        data = resp.json()
    except ValueError as exc:
        raise VisionError("Ollama vision returned invalid JSON.") from exc

    raw_text = str(data.get("message", {}).get("content", "")).strip()
    if not raw_text:
        raise VisionError("Ollama vision returned an empty response.")

    return {
        "provider": "ollama",
        "model": cfg.ollama_vision_model,
        "language": language,
        "answer": sanitize_spoken_reply(raw_text),
    }


def _analyze_with_gemini(
    *,
    image_bytes: bytes,
    prompt: str,
    cfg: Settings,
    language: str,
    mime_type: str,
    genai_client: Any | None,
) -> dict[str, Any]:
    client = genai_client
    if client is None:
        if not cfg.gemini_api_key:
            raise VisionError("GEMINI_API_KEY is not set. Set it in .env or switch VISION_PROVIDER=ollama.")
        from google import genai

        client = genai.Client(api_key=cfg.gemini_api_key)

    try:
        from google.genai import types

        image_part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
        contents: list[Any] = [prompt, image_part]
    except Exception:  # noqa: BLE001
        contents = [
            prompt,
            {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image_bytes).decode("ascii")}},
        ]

    try:
        resp = client.models.generate_content(model=cfg.gemini_model, contents=contents)
    except Exception as exc:  # noqa: BLE001
        raise VisionError(f"Gemini vision request failed: {exc}") from exc

    raw_text = str(getattr(resp, "text", "") or "").strip()
    if not raw_text:
        raise VisionError("Gemini vision returned an empty response.")

    return {
        "provider": "gemini",
        "model": cfg.gemini_model,
        "language": language,
        "answer": sanitize_spoken_reply(raw_text),
    }
