"""Role-based Bearer token authentication helpers for HTTP and WebSocket routes.

Supports two distinct roles for Roommate Wi-Fi Hub isolation:
  - ``owner``: Full access to personal PC controls, private memories, Settings, and approvals.
  - ``roommate_guest``: Scoped to shared ``ProjectFiles``, Meeting Scribe, team memory,
    and ``SAFE`` general tools only.
"""

from __future__ import annotations

import hmac
import secrets
from dataclasses import dataclass
from typing import Any, Literal, Optional

from fastapi import Depends, Header, HTTPException, Request, WebSocket, status

from brain.config import Settings, get_settings

AuthRole = Literal["owner", "roommate_guest"]
ROLE_OWNER: AuthRole = "owner"
ROLE_ROOMMATE_GUEST: AuthRole = "roommate_guest"

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


@dataclass(frozen=True)
class AuthPrincipal:
    """Resolved authenticated caller identity and role."""

    token: str
    role: AuthRole
    owner_name: str = ""
    device_name: str = ""


def verify_bearer_token(expected_token: str, candidate_token: str | None) -> bool:
    """Verify a token using constant-time hmac.compare_digest. Fail closed if unconfigured."""
    if not expected_token or not candidate_token:
        return False
    return hmac.compare_digest(expected_token.encode("utf-8"), candidate_token.encode("utf-8"))


def extract_bearer_from_header(authorization: Optional[str]) -> str | None:
    """Parse 'Bearer <token>' header value."""
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def resolve_auth_principal(
    candidate_token: str | None,
    settings: Settings,
    team_manager: Any | None = None,
) -> AuthPrincipal | None:
    """Resolve a bearer token to ``owner`` or ``roommate_guest`` (constant-time checks)."""
    cleaned = (candidate_token or "").strip()
    if not cleaned:
        return None

    # 1. Owner master token or dedicated PC/Mobile tokens
    if settings.jarvis_auth_token and verify_bearer_token(settings.jarvis_auth_token, cleaned):
        return AuthPrincipal(token=cleaned, role=ROLE_OWNER, owner_name="owner")
    pc_token = getattr(settings, "jarvis_pc_token", "") or ""
    if pc_token and verify_bearer_token(pc_token, cleaned):
        return AuthPrincipal(token=cleaned, role=ROLE_OWNER, owner_name="owner", device_name="pc")
    mobile_token = getattr(settings, "jarvis_mobile_token", "") or ""
    if mobile_token and verify_bearer_token(mobile_token, cleaned):
        return AuthPrincipal(token=cleaned, role=ROLE_OWNER, owner_name="owner", device_name="mobile")

    # 2. Explicit static roommate guest token (optional)
    guest_token = getattr(settings, "jarvis_guest_token", "") or ""
    if guest_token and verify_bearer_token(guest_token, cleaned):
        return AuthPrincipal(token=cleaned, role=ROLE_ROOMMATE_GUEST, owner_name="roommate_guest")

    # 3. Silently issued per-device token from TeamManager (tap-to-approve pairing)
    if team_manager is not None and hasattr(team_manager, "authenticate_token"):
        device = team_manager.authenticate_token(cleaned)
        if device is not None:
            role: AuthRole = ROLE_OWNER if getattr(device, "role", "") == "host" else ROLE_ROOMMATE_GUEST
            return AuthPrincipal(
                token=cleaned,
                role=role,
                owner_name=str(getattr(device, "owner_name", "") or role),
                device_name=str(getattr(device, "device_name", "") or ""),
            )

    return None


def _query_token_allowed(settings: Settings) -> bool:
    if getattr(settings, "allow_query_token_auth", False):
        return True
    return not getattr(settings, "is_production", False)


def get_auth_principal(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> AuthPrincipal:
    """FastAPI dependency authenticating either ``owner`` or ``roommate_guest`` tokens."""
    has_any_owner = bool(
        settings.jarvis_auth_token
        or getattr(settings, "jarvis_pc_token", "")
        or getattr(settings, "jarvis_mobile_token", "")
    )
    if not has_any_owner:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured on the server.",
        )
    header_token = extract_bearer_from_header(authorization)
    query_token = request.query_params.get("token") if _query_token_allowed(settings) else None
    candidate = header_token or query_token
    team_manager = getattr(request.app.state, "team_manager", None) or getattr(request.app.state, "team", None)
    principal = resolve_auth_principal(candidate, settings, team_manager=team_manager)
    if principal is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


def require_owner_auth(
    principal: AuthPrincipal = Depends(get_auth_principal),
) -> AuthPrincipal:
    """FastAPI dependency locking personal PC controls, private memories, and Settings to ``owner``."""
    if principal.role != ROLE_OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner token required. Roommate guest tokens cannot access personal PC controls, private memories, or Settings.",
        )
    return principal


def require_http_auth(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> str:
    """FastAPI dependency enforcing Bearer token authentication (owner-only by default)."""
    principal = get_auth_principal(request=request, authorization=authorization, settings=settings)
    if principal.role != ROLE_OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner token required for this endpoint.",
        )
    return principal.token


def require_owner_or_local_dashboard(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> AuthPrincipal | None:
    """Guard dashboard owner routes: always block ``roommate_guest`` tokens and remote unauth calls.

    Allows the local desktop WebView / loopback dashboard to keep working when no token
    is passed on localhost/testclient, while strictly rejecting any guest token (403)
    or invalid token (401) and any unauthenticated non-loopback request when auth is configured.
    """
    header_token = extract_bearer_from_header(authorization)
    query_token = request.query_params.get("token")
    candidate = header_token or query_token
    team_manager = getattr(request.app.state, "team_manager", None) or getattr(request.app.state, "team", None)

    if candidate is not None:
        if not settings.jarvis_auth_token:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="JARVIS_AUTH_TOKEN is not configured on the server.",
            )
        principal = resolve_auth_principal(candidate, settings, team_manager=team_manager)
        if principal is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Bearer token.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if principal.role != ROLE_OWNER:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Owner token required. Roommate guest mode cannot access Settings, private memories, or PC controls.",
            )
        return principal

    client_host = (request.client.host if request.client else "").strip().lower()
    if settings.jarvis_auth_token and client_host not in _LOOPBACK_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Owner Bearer token required for remote access.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return None


async def authenticate_websocket(
    websocket: WebSocket,
    settings: Settings,
    *,
    require_owner: bool = False,
    team_manager: Any | None = None,
) -> AuthPrincipal | None:
    """Authenticate WebSocket via Authorization header or ?token= query param and return principal."""
    if not settings.jarvis_auth_token:
        await websocket.close(code=1011, reason="JARVIS_AUTH_TOKEN not configured")
        return None
    header_token = extract_bearer_from_header(websocket.headers.get("authorization"))
    query_token = websocket.query_params.get("token") if _query_token_allowed(settings) else None
    candidate = header_token or query_token
    if team_manager is None:
        app_state = getattr(getattr(websocket, "app", None), "state", None)
        team_manager = (
            getattr(app_state, "team_manager", None) or getattr(app_state, "team", None)
            if app_state is not None
            else None
        )
    principal = resolve_auth_principal(candidate, settings, team_manager=team_manager)
    if principal is None:
        await websocket.close(code=1008, reason="Unauthorized")
        return None
    if require_owner and principal.role != ROLE_OWNER:
        await websocket.close(code=1008, reason="Forbidden: owner token required")
        return None
    return principal


async def verify_websocket_auth(
    websocket: WebSocket,
    settings: Settings,
    *,
    require_owner: bool = False,
    team_manager: Any | None = None,
) -> bool:
    """Backward-compatible boolean wrapper around ``authenticate_websocket``."""
    principal = await authenticate_websocket(
        websocket,
        settings,
        require_owner=require_owner,
        team_manager=team_manager,
    )
    return principal is not None
