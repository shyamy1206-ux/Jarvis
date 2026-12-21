"""Small, deterministic helpers for current-time requests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from shared.protocol import LanguageCode

IST = timezone(timedelta(hours=5, minutes=30))


def get_current_time() -> dict[str, str]:
    """Return the current time in IST and UTC without using a network service."""
    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    return {
        "ist_time": now_ist.strftime("%I:%M %p"),
        "ist_date": now_ist.strftime("%A, %d %B %Y"),
        "ist_iso": now_ist.isoformat(),
        "utc_iso": now_utc.isoformat(),
    }


def format_current_time_reply(lang: LanguageCode, output: dict[str, str]) -> str:
    """Format a short spoken current-time reply in the detected language."""
    ist_time = str(output.get("ist_time") or "")
    ist_date = str(output.get("ist_date") or "")
    if lang == LanguageCode.HI:
        return f"अभी {ist_time} बजे हैं, तारीख {ist_date} है।"
    if lang == LanguageCode.MR:
        return f"सध्या {ist_time} वाजले आहेत, तारीख {ist_date} आहे."
    if lang == LanguageCode.HINGLISH:
        return f"Abhi {ist_time} baje hain, aaj {ist_date} hai."
    if lang == LanguageCode.MINGLISH:
        return f"Aata {ist_time} vajle aahet, aaj {ist_date} aahe."
    return f"It is {ist_time} IST on {ist_date}."
