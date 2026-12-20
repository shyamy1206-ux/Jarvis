"""Lightweight update checker supporting GitHub Releases JSON (windows-v*) and Velopack feeds."""

from __future__ import annotations

import os
import re
from typing import Any

import httpx

CURRENT_APP_VERSION = "1.0.0"
WINDOWS_TAG_PREFIX = "windows-v"
DEFAULT_UPDATE_FEED_URL = os.environ.get("JARVIS_UPDATE_FEED_URL", "").strip()


def _normalize_version(raw: str) -> str:
    cleaned = (raw or "").strip()
    for prefix in ("windows-v", "windows-V", "android-v", "android-V", "v", "V"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix) :]
            break
    return cleaned.strip() or "0.0.0"


def is_windows_release_tag(tag_name: str, *, required_prefix: str = WINDOWS_TAG_PREFIX) -> bool:
    """Return True if ``tag_name`` matches the Windows release prefix (``windows-v``)."""
    return (tag_name or "").strip().startswith(required_prefix)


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


def parse_update_feed(
    payload: dict[str, Any] | list[dict[str, Any]],
    *,
    required_tag_prefix: str = WINDOWS_TAG_PREFIX,
) -> tuple[str, str, str]:
    """Parse a GitHub Releases API list/object or a Velopack JSON feed.

    When ``tag_name`` entries are present (GitHub Releases), strictly filters
    for releases whose ``tag_name`` starts with ``required_tag_prefix``
    (default ``"windows-v"``) so Android releases (``android-v*``) are ignored.

    Returns ``(latest_version, release_url, notes)``.
    """
    # GitHub Releases list API: /repos/<owner>/<repo>/releases
    if isinstance(payload, list):
        best: tuple[str, str, str] | None = None
        for entry in payload:
            if not isinstance(entry, dict):
                continue
            if entry.get("draft") or entry.get("prerelease"):
                continue
            tag = str(entry.get("tag_name") or "").strip()
            if required_tag_prefix and not tag.startswith(required_tag_prefix):
                continue
            ver = _normalize_version(tag)
            url = str(entry.get("html_url") or "")
            notes = str(entry.get("body") or "").strip()[:600]
            if best is None or is_newer_version(best[0], ver):
                best = (ver, url, notes)
        return best if best is not None else ("", "", "")

    # Single GitHub Release object
    if "tag_name" in payload:
        tag = str(payload.get("tag_name") or "").strip()
        if required_tag_prefix and not tag.startswith(required_tag_prefix):
            return "", "", ""
        ver = _normalize_version(tag)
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
    required_tag_prefix: str = WINDOWS_TAG_PREFIX,
    timeout_seconds: float = 8.0,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Check the configured GitHub Releases (``windows-v*``) or Velopack feed."""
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
            "message": f"You're on v{current_version}. Set JARVIS_UPDATE_FEED_URL to check Windows releases ({required_tag_prefix}*).",
            "error": None,
        }

    owns = http_client is None
    client = http_client or httpx.Client(timeout=timeout_seconds, follow_redirects=True)
    try:
        resp = client.get(url, headers={"Accept": "application/json"})
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, (dict, list)):
            raise ValueError("Update feed did not return a JSON object or release list.")
        latest, release_url, notes = parse_update_feed(payload, required_tag_prefix=required_tag_prefix)
        available = bool(latest and latest != "0.0.0" and is_newer_version(current_version, latest))
        message = (
            f"Update available: {required_tag_prefix}{latest} (you have v{current_version})."
            if available
            else f"Jarvis Windows is up to date (v{current_version})."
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
