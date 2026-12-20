"""SAFE Playwright browser automation helpers (open URL, search Google/YouTube, extract text)."""

from __future__ import annotations

import urllib.parse
import webbrowser
from typing import Any


def open_url(url: str) -> dict[str, Any]:
    """Open an HTTP or HTTPS URL in the default Windows browser."""
    cleaned = (url or "").strip()
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://.")
    if not webbrowser.open(cleaned):
        raise RuntimeError(f"Default browser refused to open URL: {cleaned}")
    return {"opened": cleaned}


def build_search_url(query: str, engine: str = "google") -> str:
    """Build a search URL for Google or YouTube."""
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        raise ValueError("Search query must not be empty.")
    encoded = urllib.parse.quote_plus(cleaned_query)
    eng = (engine or "google").strip().lower()
    if eng == "youtube":
        return f"https://www.youtube.com/results?search_query={encoded}"
    if eng == "google":
        return f"https://www.google.com/search?q={encoded}"
    raise ValueError("engine must be 'google' or 'youtube'.")


def search_browser(query: str, engine: str = "google") -> dict[str, Any]:
    """Open a Google or YouTube search in the default browser."""
    url = build_search_url(query, engine=engine)
    res = open_url(url)
    return {"engine": engine.lower(), "query": query, "url": res["opened"]}


def extract_page_text(url: str, *, headless: bool = True, timeout: int = 30) -> dict[str, Any]:
    """Navigate with Playwright and extract visible page title + body text snippet."""
    cleaned = (url or "").strip()
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError("Playwright extraction requires an http:// or https:// URL.")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run: pip install playwright; playwright install chromium"
        ) from exc

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        page = browser.new_page()
        try:
            page.goto(cleaned, timeout=timeout * 1000, wait_until="domcontentloaded")
            title = page.title()
            snippet = page.inner_text("body")[:1000].strip()
            return {"url": page.url, "title": title, "text": snippet}
        finally:
            browser.close()
