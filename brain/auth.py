"""Bearer token authentication helpers for HTTP and WebSocket routes."""

from __future__ import annotations

import secrets
from typing import Optional

from fastapi import Depends, Header, HTTPException, WebSocket, status

from brain.config import Settings, get_settings


def verify_bearer_token(expected_token: str, candidate_token: str | None) -> bool:
    """Verify a token using constant-time comparison. Fail closed if unconfigured."""
    if not expected_token or not candidate_token:
        return False
    return secrets.compare_digest(expected_token.encode("utf-8"), candidate_token.encode("utf-8"))


def extract_bearer_from_header(authorization: Optional[str]) -> str | None:
    """Parse 'Bearer <token>' header value."""
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def require_http_auth(
    authorization: Optional[str] = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> str:
    """FastAPI dependency enforcing Bearer token authentication."""
    if not settings.jarvis_auth_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="JARVIS_AUTH_TOKEN is not configured on the server.",
        )
    token = extract_bearer_from_header(authorization)
    if not verify_bearer_token(settings.jarvis_auth_token, token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token


async def verify_websocket_auth(websocket: WebSocket, settings: Settings) -> bool:
    """Authenticate WebSocket via Authorization header or ?token= query param."""
    if not settings.jarvis_auth_token:
        await websocket.close(code=1011, reason="JARVIS_AUTH_TOKEN not configured")
        return False
    header_token = extract_bearer_from_header(websocket.headers.get("authorization"))
    query_token = websocket.query_params.get("token")
    candidate = header_token or query_token
    if not verify_bearer_token(settings.jarvis_auth_token, candidate):
        await websocket.close(code=1008, reason="Unauthorized")
        return False
    return True
