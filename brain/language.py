"""Multilingual detection (EN/HI/MR/Hinglish/Minglish) and spoken reply formatting."""

from __future__ import annotations

import re

from shared.protocol import LanguageCode

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_CURRENT_TIME_RE = re.compile(
    r"\b(?:what(?:'s| is)?(?: the)?(?: current)? time(?: is it)?|"
    r"current time|time now|what is the time|"
    r"aaj(?:cha| cha)? time kay ahe|"
    r"(?:atta|sadhya) kiti vajle|kiti vajle|time kay ahe)\b",
    re.IGNORECASE,
)

# High-signal Marathi Devanagari markers
_MARATHI_DEV_MARKERS = {
    "आहे", "आहेत", "नाही", "करा", "कर", "उघड", "उघडा", "बंद", "सांग", "सांगा",
    "माझा", "माझी", "माझे", "माझ्या", "तुम्ही", "तुमच्या", "मला", "आणि", "काय", "कसं", "कसे", "कशी",
    "कृपया", "पाठव", "पाठवा", "काढा", "थांबा", "हो", "नको", "वेळ", "आज", "उद्या",
    "ळ",
}

# High-signal Hindi Devanagari markers
_HINDI_DEV_MARKERS = {
    "है", "हैं", "नहीं", "करो", "करिए", "खोलो", "खोलिए", "बंद", "बताओ", "बताइए",
    "मेरा", "मेरी", "मेरे", "आप", "मुझे", "और", "क्या", "कैसे", "कृपया", "भेजो",
    "भेजिए", "रुकिए", "हाँ", "हां", "नहीं", "समय", "कल", "मैं", "हूं", "हूँ",
}

# Romanized Marathi (Minglish) markers
_MINGLISH_MARKERS = {
    "aahe", "ahe", "aahet", "nahi", "kar", "kara", "ughad", "ughada", "mala",
    "majha", "majhi", "majhe", "maza", "mazi", "maze", "kay", "kasa", "kase",
    "kashi", "kashala", "kiti", "krupaya", "pathav", "pathva", "sang", "sanga",
    "ho", "nako", "aaj", "udya", "bara", "barobar", "chalu", "banda", "bagh",
    "bagha", "ghya", "dya", "ani", "madhe", "khali",
    "thamb", "thamba", "lavkar", "bhau", "dada",
}

# Romanized Hindi (Hinglish) markers
_HINGLISH_MARKERS = {
    "hai", "hain", "karo", "kardo", "kholo", "kholdo", "batao", "batado", "bhejo",
    "bhejdo", "mujhe", "mera", "meri", "mere", "kya", "kaise", "kaisa", "kaisi",
    "kitna", "kitne", "kripya", "haan", "nahin", "aaj", "kal", "abhi",
    "yaar", "bhai", "kar", "dekh", "dekho", "suno", "chala", "chalao",
    "ruko", "roko", "karen", "karni", "karna", "wala", "wali", "wale",
    "bhi", "aur", "mein", "par", "se", "ko", "ka", "ki", "ke", "tha", "thi",
    "ho", "gaya", "hoga",
}

# Affirmation / denial phrases across all 5 language styles
AFFIRMATIVE_RE = re.compile(
    r"^\s*(yes|yeah|yep|confirm|confirmed|approve|approved|proceed|go ahead|do it|ok|okay|sure|"
    r"haan|han|ha|ji|ji haan|theek hai|thik hai|kar do|kardo|bhej do|bhejdo|"
    r"ho|hoy|kar|kara|barobar|chaleel|chalel|pathav|"
    r"हाँ|हां|जी|जी हाँ|ठीक है|कर दो|हो|होय|करा|बरोबर|पाठवा)\b",
    re.IGNORECASE,
)

NEGATIVE_RE = re.compile(
    r"^\s*(no|nope|cancel|deny|denied|stop|abort|don'?t|do not|never mind|"
    r"nahi|nahin|na|mat karo|mat|rehne do|cancel karo|"
    r"nako|rahude|rahu de|band kar|cancel kar|"
    r"नहीं|मत|रहने दो|नको|राहू दे|रद्द करा)\b",
    re.IGNORECASE,
)


def detect_language(text: str, sarvam_language_code: str | None = None) -> LanguageCode:
    """Detect EN, HI, MR, Hinglish, or Minglish from user text and optional STT code."""
    cleaned = (text or "").strip()
    if not cleaned:
        return _hint_to_language(sarvam_language_code)

    has_dev = bool(_DEVANAGARI_RE.search(cleaned))
    has_latin = bool(_LATIN_RE.search(cleaned))
    tokens = re.findall(r"[A-Za-z\u0900-\u097F]+", cleaned.lower())
    token_set = set(tokens)

    if has_dev:
        mr_score = sum(1 for t in tokens if t in _MARATHI_DEV_MARKERS)
        hi_score = sum(1 for t in tokens if t in _HINDI_DEV_MARKERS)
        if "ळ" in cleaned:
            mr_score += 2
        if sarvam_language_code == "mr-IN":
            mr_score += 1
        elif sarvam_language_code == "hi-IN":
            hi_score += 1

        if mr_score > hi_score:
            return LanguageCode.MINGLISH if has_latin else LanguageCode.MR
        if hi_score > 0:
            return LanguageCode.HINGLISH if has_latin else LanguageCode.HI
        # Fallback to STT hint if Devanagari words were ambiguous
        hinted = _hint_to_language(sarvam_language_code)
        if hinted in {LanguageCode.MR, LanguageCode.HI}:
            return hinted
        return LanguageCode.HI

    # Latin script only: distinguish English vs Hinglish vs Minglish
    mr_latin = sum(1 for t in token_set if t in _MINGLISH_MARKERS)
    hi_latin = sum(1 for t in token_set if t in _HINGLISH_MARKERS)
    # Disambiguate shared words like 'kar', 'ho', 'aaj', 'band', 'nahi'
    unique_mr = token_set & (
        _MINGLISH_MARKERS - _HINGLISH_MARKERS - {"please"}
    )
    unique_hi = token_set & (
        _HINGLISH_MARKERS - _MINGLISH_MARKERS - {"please"}
    )

    if unique_mr and len(unique_mr) >= len(unique_hi):
        return LanguageCode.MINGLISH
    if unique_hi:
        return LanguageCode.HINGLISH
    if mr_latin >= 2 and mr_latin > hi_latin:
        return LanguageCode.MINGLISH
    if hi_latin >= 2:
        return LanguageCode.HINGLISH
    if sarvam_language_code == "mr-IN" and mr_latin >= 1:
        return LanguageCode.MINGLISH
    if sarvam_language_code == "hi-IN" and hi_latin >= 1:
        return LanguageCode.HINGLISH

    return LanguageCode.EN


_BARGE_IN_STOP_RE = re.compile(
    r"^\s*(?:jarvis\s+stop|stop\s+jarvis|stop\s+(?:speaking|talking|now|it|everything)|"
    r"be\s+quiet|shut\s+up|quiet|hush|chup(?:\s+ho\s+jao|\s+rah|\s+baith)?|bas\s+kar(?:o)?|"
    r"ruko|ruk\s+jao|thamb(?:a)?|रुक\s*जाओ|चुप\s*हो\s*जाओ|बस\s*करो|थांब(?:ा)?|गप्प\s*बस)[.!?।]*\s*$",
    re.IGNORECASE,
)


def is_barge_in_stop_utterance(text: str) -> bool:
    """Recognize immediate voice barge-in stop phrases (e.g. 'jarvis stop', 'थांबा', 'रुक जाओ')."""
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    return bool(normalized and _BARGE_IN_STOP_RE.match(normalized))


def is_current_time_query(text: str) -> bool:
    """Recognize simple current-time questions that can be answered locally."""
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    return bool(normalized and _CURRENT_TIME_RE.search(normalized))


def _hint_to_language(code: str | None) -> LanguageCode:
    if code == "mr-IN":
        return LanguageCode.MR
    if code == "hi-IN":
        return LanguageCode.HI
    return LanguageCode.EN


def to_sarvam_tts_language(lang: LanguageCode) -> str:
    """Map internal LanguageCode to Sarvam Bulbul v4 Flash BCP-47 language code.

    Note: Sarvam rejects 'en-US'; English must use 'en-IN'.
    """
    mapping = {
        LanguageCode.EN: "en-IN",
        LanguageCode.HI: "hi-IN",
        LanguageCode.MR: "mr-IN",
        LanguageCode.HINGLISH: "hi-IN",
        LanguageCode.MINGLISH: "mr-IN",
    }
    return mapping.get(lang, "en-IN")


def sanitize_spoken_reply(text: str) -> str:
    """Strip markdown formatting symbols so TTS reads natural spoken text."""
    if not text:
        return ""
    s = text
    # Remove fenced code blocks, keep inner text minimal
    s = re.sub(r"```[\s\S]*?```", " ", s)
    # Remove inline code backticks
    s = s.replace("`", "")
    # Replace markdown links [label](url) -> label
    s = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", s)
    # Remove heading/blockquote/bullet markers at line starts
    s = re.sub(r"(?m)^\s{0,3}(#{1,6}|>+|\*|-|\+)\s+", "", s)
    # Strip emphasis/strikethrough/table markdown characters while preserving underscores inside filenames/identifiers
    s = re.sub(r"[*~|#>]+", "", s)
    s = re.sub(r"(?<!\w)_+|_+(?!\w)", "", s)
    # Collapse whitespace
    s = re.sub(r"\s+", " ", s).strip()
    return s


def build_confirmation_prompt(lang: LanguageCode, tool_name: str, reason: str) -> str:
    """Create a concise spoken confirmation question matching the user's language."""
    clean_tool = tool_name.replace("_", " ")
    if lang == LanguageCode.HI:
        return f"यह संवेदनशील एक्शन है। क्या मैं {clean_tool} करूं? कृपया हाँ या नहीं बोलें।"
    if lang == LanguageCode.MR:
        return f"ही महत्त्वाची कृती आहे. मी {clean_tool} करू का? कृपया हो किंवा नाही म्हणा."
    if lang == LanguageCode.HINGLISH:
        return f"Ye sensitive action hai. Kya main {clean_tool} kar doon? Please yes ya no bolo."
    if lang == LanguageCode.MINGLISH:
        return f"He sensitive action aahe. Mi {clean_tool} karu ka? Please ho kinva nahi sanga."
    return f"This action needs confirmation: {clean_tool}. Should I proceed? Say yes or no."


def parse_confirmation_utterance(text: str) -> bool | None:
    """Return True for approve, False for deny, or None if not a clear decision."""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    if NEGATIVE_RE.search(cleaned):
        return False
    if AFFIRMATIVE_RE.search(cleaned):
        return True
    return None
