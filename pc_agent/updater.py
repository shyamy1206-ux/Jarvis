"""Lightweight update checker supporting GitHub Releases JSON and Velopack feeds."""

from __future__ import annotations

import os
import re
from typing import Any

import httpx

CURRENT_APP_VERSION = "1.0.0"
DEFAULT_UPDATE_FEED_URL = os.environ.get("JARVIS_UPDATE_FEED_URL", "").strip()


def _normalize_version(raw: str) -> str:
    cleaned = (raw or "").strip().lstrip("vV")
    return cleaned or "0.0.0"


def is_newer_version(current: str, candidate: str) -> bool:
    """Return True if ``candidate`` is strictly newer than ``current``."""
    cur_norm = _normalize_version(current)
    cand_norm = _normalize_version(candidate)
    try:
        from packaging.version import Version

        return Version(cand_norm) > Version(cur_norm)
    except Exception:  # noqa: BLE001
        def _nums(text: str) -> tuple[int, ...]:
            parts = re.findall(r"\d+", text)
            return tuple(int(p) for p in parts[:4]) or (0,)

        return _nums(cand_norm) > _nums(cur_norm)


def parse_update_feed(payload: dict[str, Any]) -> tuple[str, str, str]:
    """Parse either a GitHub Releases JSON object or a Velopack feed JSON object.

    Returns ``(latest_version, release_url, notes)``.
    """
    # GitHub Releases API format
    if "tag_name" in payload:
        ver = _normalize_version(str(payload.get("tag_name") or ""))
        url = str(payload.get("html_url") or "")
        notes = str(payload.get("body") or "").strip()[:600]
        return ver, url, notes

    # Velopack / custom JSON feed format
    target_release = payload.get("TargetFullRelease") or {}
    if isinstance(target_release, dict) and target_release.get("Version"):
        ver = _normalize_version(str(target_release.get("Version") or ""))
        url = str(payload.get("release_url") or target_release.get("FileName") or "")
        notes = str(payload.get("notes") or "").strip()[:600]
        return ver, url, notes

    ver = _normalize_version(str(payload.get("latest_version") or payload.get("version") or ""))
    url = str(payload.get("release_url") or payload.get("download_url") or "")
    notes = str(payload.get("notes") or payload.get("changelog") or "").strip()[:600]
    return ver, url, notes


def check_for_updates(
    *,
    current_version: str = CURRENT_APP_VERSION,
    feed_url: str | None = None,
    timeout_seconds: float = 8.0,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Check the configured GitHub Releases / Velopack JSON feed for a newer version."""
    url = (feed_url if feed_url is not None else os.environ.get("JARVIS_UPDATE_FEED_URL", DEFAULT_UPDATE_FEED_URL)).strip()
    if not url:
        return {
            "ok": True,
            "configured": False,
            "update_available": False,
            "current_version": current_version,
            "latest_version": current_version,
            "release_url": "",
            "notes": "",
            "message": f"You're on v{current_version}. Set JARVIS_UPDATE_FEED_URL to check a release feed.",
            "error": None,
        }

    owns = http_client is None
    client = http_client or httpx.Client(timeout=timeout_seconds, follow_redirects=True)
    try:
        resp = client.get(url, headers={"Accept": "application/json"})
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict):
            raise ValueError("Update feed did not return a JSON object.")
        latest, release_url, notes = parse_update_feed(payload)
        available = bool(latest and latest != "0.0.0" and is_newer_version(current_version, latest))
        message = (
            f"Update available: v{latest} (you have v{current_version})."
            if available
            else f"Jarvis is up to date (v{current_version})."
        )
        return {
            "ok": True,
            "configured": True,
            "update_available": available,
            "current_version": current_version,
            "latest_version": latest or current_version,
            "release_url": release_url,
            "notes": notes,
            "message": message,
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "configured": True,
            "update_available": False,
            "current_version": current_version,
            "latest_version": current_version,
            "release_url": "",
            "notes": "",
            "message": f"Could not check for updates: {exc}",
            "error": str(exc),
        }
    finally:
        if owns:
            client.close()
