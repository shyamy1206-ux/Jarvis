"""Optional Home Assistant Smart TV integration (REST API + mock/demo mode)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from brain.config import Settings

logger = logging.getLogger(__name__)

ALLOWED_TV_MEDIA_ACTIONS: dict[str, str] = {
    "play": "media_play",
    "pause": "media_pause",
    "volume_up": "volume_up",
    "volume_down": "volume_down",
    "mute": "volume_mute",
}

ALLOWED_TV_POWER_STATES: dict[str, str] = {
    "turn_on": "turn_on",
    "on": "turn_on",
    "turn_off": "turn_off",
    "off": "turn_off",
}


class HomeAssistantError(RuntimeError):
    """Raised when Home Assistant is misconfigured, entity is disallowed, or API fails."""


class HomeAssistantTVController:
    """Controls exposed Home Assistant media_player TV entities only."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.settings = settings
        self._http_client = http_client
        self.timeout_seconds = timeout_seconds
        self._mock_states: dict[str, dict[str, Any]] = {
            "media_player.living_room_tv": {
                "entity_id": "media_player.living_room_tv",
                "state": "playing",
                "volume_level": 0.4,
                "is_volume_muted": False,
                "media_title": "Demo Stream",
            },
            "media_player.bedroom_tv": {
                "entity_id": "media_player.bedroom_tv",
                "state": "off",
                "volume_level": 0.25,
                "is_volume_muted": False,
                "media_title": "",
            },
        }

    def _validate_tv_entity(self, entity_id: str) -> str:
        eid = (entity_id or "").strip().lower()
        if not eid.startswith("media_player."):
            raise HomeAssistantError(
                f"Entity '{entity_id}' is not allowed. Only exposed 'media_player.*' TV entities are permitted."
            )
        allow_raw = (self.settings.hass_exposed_tv_entities or "").strip()
        if allow_raw:
            allowed = {item.strip().lower() for item in allow_raw.split(",") if item.strip()}
            if eid not in allowed:
                raise HomeAssistantError(
                    f"Entity '{eid}' is not in HASS_EXPOSED_TV_ENTITIES allow-list."
                )
        return eid

    def _auth_headers(self) -> dict[str, str]:
        if not self.settings.hass_url or not self.settings.hass_token:
            raise HomeAssistantError("HASS_URL and HASS_TOKEN must be set in .env (or enable HASS_MOCK=true).")
        return {
            "Authorization": f"Bearer {self.settings.hass_token}",
            "Content-Type": "application/json",
        }

    async def get_tv_status(self, entity_id: str) -> dict[str, Any]:
        """SAFE: Read current state of an exposed Home Assistant TV entity."""
        eid = self._validate_tv_entity(entity_id)
        if self.settings.hass_mock:
            state = self._mock_states.setdefault(
                eid,
                {
                    "entity_id": eid,
                    "state": "off",
                    "volume_level": 0.3,
                    "is_volume_muted": False,
                    "media_title": "",
                },
            )
            return {**state, "mock": True}

        url = f"{self.settings.hass_url.rstrip('/')}/api/states/{eid}"
        headers = self._auth_headers()
        owns = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=self.timeout_seconds)
        try:
            resp = await client.get(url, headers=headers)
        except httpx.HTTPError as exc:
            raise HomeAssistantError(f"Home Assistant network error: {exc}") from exc
        finally:
            if owns:
                await client.aclose()

        if resp.status_code >= 400:
            raise HomeAssistantError(f"Home Assistant returned HTTP {resp.status_code}: {resp.text[:200]}")
        body = resp.json()
        attrs = body.get("attributes") or {}
        return {
            "entity_id": eid,
            "state": body.get("state", "unknown"),
            "volume_level": attrs.get("volume_level"),
            "is_volume_muted": attrs.get("is_volume_muted"),
            "media_title": attrs.get("media_title", ""),
            "mock": False,
        }

    async def tv_media_control(self, entity_id: str, action: str) -> dict[str, Any]:
        """SAFE: Send play/pause/volume_up/volume_down/mute to an exposed TV entity."""
        eid = self._validate_tv_entity(entity_id)
        act = (action or "").strip().lower()
        service = ALLOWED_TV_MEDIA_ACTIONS.get(act)
        if service is None:
            raise HomeAssistantError(
                f"Unsupported TV media action '{action}'. Use: {', '.join(ALLOWED_TV_MEDIA_ACTIONS)}."
            )

        if self.settings.hass_mock:
            st = self._mock_states.setdefault(
                eid,
                {
                    "entity_id": eid,
                    "state": "playing",
                    "volume_level": 0.4,
                    "is_volume_muted": False,
                    "media_title": "",
                },
            )
            if act == "play":
                st["state"] = "playing"
            elif act == "pause":
                st["state"] = "paused"
            elif act == "volume_up":
                st["volume_level"] = round(min(1.0, float(st.get("volume_level", 0.4)) + 0.1), 2)
            elif act == "volume_down":
                st["volume_level"] = round(max(0.0, float(st.get("volume_level", 0.4)) - 0.1), 2)
            elif act == "mute":
                st["is_volume_muted"] = not bool(st.get("is_volume_muted", False))
            return {"entity_id": eid, "action": act, "state": st["state"], "volume_level": st["volume_level"], "is_volume_muted": st["is_volume_muted"], "mock": True}

        service_payload: dict[str, Any] = {"entity_id": eid}
        if act == "mute":
            current = await self.get_tv_status(eid)
            service_payload["is_volume_muted"] = not bool(current.get("is_volume_muted", False))

        return await self._call_service("media_player", service, service_payload)

    async def tv_power(self, entity_id: str, state: str) -> dict[str, Any]:
        """CONFIRM_REQUIRED: Turn an exposed TV entity on or off."""
        eid = self._validate_tv_entity(entity_id)
        service = ALLOWED_TV_POWER_STATES.get((state or "").strip().lower())
        if service is None:
            raise HomeAssistantError("state must be 'turn_on' or 'turn_off'.")

        if self.settings.hass_mock:
            st = self._mock_states.setdefault(
                eid,
                {"entity_id": eid, "state": "off", "volume_level": 0.4, "is_volume_muted": False, "media_title": ""},
            )
            st["state"] = "on" if service == "turn_on" else "off"
            return {"entity_id": eid, "power": service, "state": st["state"], "mock": True}

        return await self._call_service("media_player", service, {"entity_id": eid})

    async def _call_service(self, domain: str, service: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.settings.hass_url.rstrip('/')}/api/services/{domain}/{service}"
        headers = self._auth_headers()
        owns = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=self.timeout_seconds)
        try:
            resp = await client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise HomeAssistantError(f"Home Assistant service error: {exc}") from exc
        finally:
            if owns:
                await client.aclose()

        if resp.status_code >= 400:
            raise HomeAssistantError(f"Home Assistant returned HTTP {resp.status_code}: {resp.text[:200]}")
        return {"entity_id": payload.get("entity_id"), "service": f"{domain}.{service}", "ok": True, "mock": False}
