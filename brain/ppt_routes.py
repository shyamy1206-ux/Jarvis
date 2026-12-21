"""Authenticated FastAPI routes for headless PowerPoint generation & Tailscale downloads."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from brain.auth import require_owner_auth
from brain.config import Settings, get_settings
from brain.ntfy_bridge import NtfyBridge
from brain.ppt_service import (
    PPTX_MIME,
    generate_pptx_deck,
    validate_ppt_filename,
)

logger = logging.getLogger(__name__)


class PptGenerateRequest(BaseModel):
    """Request payload for ``POST /ppt/generate``."""

    topic: str = Field(..., min_length=1, max_length=300)
    num_slides: int = Field(default=6, ge=3, le=12)
    recipient_hint: str | None = Field(default=None, max_length=120)


def build_ppt_share_deep_link(
    filename: str,
    recipient_hint: str = "",
    slide_count: int | None = None,
) -> str:
    """Build the private Android deep link opened from the ntfy notification."""
    link = (
        f"jarvis://share-ppt?file={quote(filename, safe='')}"
        f"&recipient={quote((recipient_hint or '').strip(), safe='')}"
    )
    if slide_count is not None and slide_count > 0:
        link += f"&slides={int(slide_count)}"
    return link


async def send_ppt_ready_notification(
    ntfy: NtfyBridge | None,
    *,
    result: dict[str, Any],
    recipient_hint: str = "",
) -> dict[str, Any]:
    """Notify the phone via ntfy WITHOUT uploading the .pptx to public ntfy.sh."""
    if ntfy is None or not ntfy.is_ready:
        return {"ok": False, "skipped": True, "reason": "ntfy_not_configured"}

    recipient = (recipient_hint or "").strip()
    deep_link = build_ppt_share_deep_link(
        result["filename"],
        recipient,
        slide_count=result.get("slide_count"),
    )
    message = (
        f"Ready: {result['title']} ({result['slide_count']} slides). "
        + (f"Tap to share with {recipient}." if recipient else "Tap to share on WhatsApp.")
    )
    return await ntfy.publish(
        title="Jarvis PPT Ready",
        message=message,
        priority=3,
        tags=["page_facing_up", "robot"],
        markdown=False,
        click=deep_link,
    )


def create_ppt_router(
    *,
    ntfy_bridge: NtfyBridge | None = None,
    settings_override: Settings | None = None,
) -> APIRouter:
    """Create the authenticated router exposing ``/ppt/generate`` and ``/files/ppt/{filename}``."""
    router = APIRouter(tags=["ppt"])

    @router.post("/ppt/generate", dependencies=[Depends(require_owner_auth)])
    async def create_ppt(req: PptGenerateRequest) -> dict[str, Any]:
        settings = settings_override or get_settings()
        try:
            result = await asyncio.to_thread(
                generate_pptx_deck,
                req.topic,
                req.num_slides,
                api_key=settings.gemini_api_key or None,
                model_id=settings.gemini_model or None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            logger.exception("PowerPoint generation failed: %s", exc)
            raise HTTPException(status_code=500, detail=f"PPT generation failed: {exc}") from exc

        recipient = (req.recipient_hint or "").strip()
        ntfy_res = await send_ppt_ready_notification(
            ntfy_bridge,
            result=result,
            recipient_hint=recipient,
        )
        return {
            **result,
            "recipient_hint": recipient or None,
            "deep_link": build_ppt_share_deep_link(
                result["filename"],
                recipient,
                slide_count=result.get("slide_count"),
            ),
            "ntfy": ntfy_res,
        }

    @router.get("/files/ppt/{filename}", dependencies=[Depends(require_owner_auth)])
    async def download_ppt(filename: str) -> FileResponse:
        file_path = validate_ppt_filename(filename)
        if file_path is None:
            raise HTTPException(status_code=400, detail="Invalid filename")
        if not file_path.is_file():
            raise HTTPException(status_code=404, detail="Presentation not found")

        return FileResponse(
            path=str(file_path),
            media_type=PPTX_MIME,
            filename=filename,
        )

    return router
