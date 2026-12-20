"""Milestone 34: Spoken Study & Viva Coach powered by FSRS spaced repetition and ProjectKnowledgeBase."""

from __future__ import annotations

import inspect
import json
import logging
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

try:
    from fsrs import Card, Rating, Scheduler

    _FSRS_AVAILABLE = True
except ImportError:  # pragma: no cover - optional heavy dependency
    Card = None  # type: ignore[assignment,misc]
    Rating = None  # type: ignore[assignment,misc]
    Scheduler = None  # type: ignore[assignment,misc]
    _FSRS_AVAILABLE = False

from brain.knowledge_base import ProjectKnowledgeBase
from brain.language import sanitize_spoken_reply
from shared.protocol import utc_now_iso

logger = logging.getLogger(__name__)

VALID_STUDY_LANGUAGES: frozenset[str] = frozenset({"en", "mr", "hi"})

_RATING_LABELS: dict[Any, str] = (
    {
        Rating.Again: "Again",
        Rating.Hard: "Hard",
        Rating.Good: "Good",
        Rating.Easy: "Easy",
    }
    if _FSRS_AVAILABLE
    else {}
)

_RATING_LOOKUP: dict[str, Any] = (
    {
        "again": Rating.Again,
        "1": Rating.Again,
        "wrong": Rating.Again,
        "hard": Rating.Hard,
        "2": Rating.Hard,
        "good": Rating.Good,
        "3": Rating.Good,
        "easy": Rating.Easy,
        "4": Rating.Easy,
    }
    if _FSRS_AVAILABLE
    else {}
)

_STOP_WORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "is", "in", "on", "at", "to", "of", "by", "as", "an", "a", "be", "it",
        "or", "not", "can", "will", "into", "their", "its", "have", "has", "had",
        "which", "what", "when", "where", "how", "why", "who",
    }
)

_EXIT_PHRASES = re.compile(
    r"^\s*(stop|quit|exit|end quiz|cancel|थांबा|बंद करा|रुकिए|बंद करो|बस)\s*[.!?।]*\s*$",
    re.IGNORECASE,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _end_of_utc_day(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(hour=23, minute=59, second=59, microsecond=999999)


def _normalize_language(language: str | None) -> str:
    code = (language or "en").strip().lower()
    if code.startswith("mr") or "marathi" in code:
        return "mr"
    if code.startswith("hi") or "hindi" in code:
        return "hi"
    return "en"


def parse_rating(value: Rating | int | str) -> Rating:
    """Parse a Rating enum, integer (1-4), or label string into fsrs.Rating."""
    if isinstance(value, Rating):
        return value
    if isinstance(value, int) and value in {1, 2, 3, 4}:
        return Rating(value)
    key = str(value).strip().lower()
    if key in _RATING_LOOKUP:
        return _RATING_LOOKUP[key]
    raise ValueError(f"Invalid FSRS rating '{value}'. Use Again, Hard, Good, or Easy.")


def _format_citation(chunk: dict[str, Any]) -> str:
    filename = str(chunk.get("filename") or "").strip()
    if not filename:
        return ""
    line_start = chunk.get("line_start")
    line_end = chunk.get("line_end")
    if line_start and line_end:
        return f"{filename}:{line_start}-{line_end}"
    if line_start:
        return f"{filename}:{line_start}"
    return filename


def _limit_sentences(text: str, max_sentences: int = 2) -> str:
    """Clean markdown and enforce a concise spoken sentence limit."""
    cleaned = sanitize_spoken_reply(text)
    if not cleaned:
        return ""
    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+", cleaned) if p.strip()]
    if not parts:
        return cleaned
    return " ".join(parts[:max_sentences]).strip()


def _extract_json_payload(raw: str) -> Any:
    """Extract JSON array or object from raw LLM output (stripping code fences if present)."""
    text = (raw or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    for open_ch, close_ch in (("[", "]"), ("{", "}")):
        start = text.find(open_ch)
        end = text.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except ValueError:
                continue
    return None


def _keywords(text: str) -> set[str]:
    tokens = re.findall(r"[A-Za-z0-9\u0900-\u097F]+", (text or "").lower())
    return {t for t in tokens if len(t) > 1 and t not in _STOP_WORDS}


def _format_question_prompt(card: dict[str, Any], language: str, index: int, total: int) -> str:
    q = sanitize_spoken_reply(str(card.get("question") or ""))
    topic = sanitize_spoken_reply(str(card.get("topic") or "general"))
    if language == "mr":
        return f"प्रश्न {index} पैकी {total}, विषय {topic}. {q}"
    if language == "hi":
        return f"सवाल {index} में से {total}, विषय {topic}. {q}"
    return f"Question {index} of {total} on {topic}. {q}"


def _format_empty_due_message(language: str, topic: str | None = None) -> str:
    suffix = f" for {topic}" if topic else ""
    if language == "mr":
        return f"आज उजळणीसाठी कोणतेही कार्ड बाकी नाहीत{f' ({topic})' if topic else ''}. छान काम केले आहे!"
    if language == "hi":
        return f"आज रिवीजन के लिए कोई कार्ड बाकी नहीं है{f' ({topic})' if topic else ''}. बहुत बढ़िया!"
    return f"You have no due cards right now{suffix}. Great job keeping up with your streak!"


def _build_fallback_cards(topic: str, chunks: list[dict[str, Any]], count: int) -> list[dict[str, str]]:
    """Build grounded Q&A cards directly from KB chunks when no LLM is available."""
    cards: list[dict[str, str]] = []
    seen_answers: set[str] = set()
    for chunk in chunks:
        citation = _format_citation(chunk)
        raw_text = str(chunk.get("text") or "").strip()
        lines = [ln.strip(" -*\t") for ln in re.split(r"[\n]+", raw_text) if ln.strip()]
        for line in lines:
            if len(cards) >= count:
                return cards
            if len(line) < 12 or line.startswith("#"):
                continue
            key = line.lower()
            if key in seen_answers:
                continue
            seen_answers.add(key)

            if ":" in line:
                left, right = line.split(":", 1)
                left_c = sanitize_spoken_reply(left)
                right_c = sanitize_spoken_reply(right)
                if len(left_c) >= 3 and len(right_c) >= 3:
                    q = f"In {topic}, what is {left_c}?"
                    a = f"{left_c}: {right_c}."
                else:
                    q = f"Explain this key point about {topic} from {citation or 'your notes'}."
                    a = sanitize_spoken_reply(line)
            else:
                # Extract a crisp leading subject snippet for a natural viva prompt
                snippet = " ".join(line.split()[:5]).rstrip(",.;:")
                q = f"What do your notes on {topic} state about {sanitize_spoken_reply(snippet)}?"
                a = sanitize_spoken_reply(line)
            cards.append({"question": q, "answer": a, "citation": citation})
    return cards


def _fallback_evaluate_answer(
    question: str,
    expected_answer: str,
    user_answer: str,
    language: str,
) -> tuple[Rating, str]:
    """Deterministic fallback grader producing friendly 2-sentence feedback and an FSRS rating."""
    cleaned_user = (user_answer or "").strip()
    expected_short = sanitize_spoken_reply(expected_answer)
    if not cleaned_user:
        rating = Rating.Again
        if language == "mr":
            return rating, f"काही हरकत नाही, आपण हे पुन्हा सराव करूया. योग्य उत्तर असे आहे: {expected_short}."
        if language == "hi":
            return rating, f"कोई बात नहीं, इसे हम दोबारा अभ्यास करेंगे. सही उत्तर यह है: {expected_short}."
        return rating, f"No worries, we will revisit this card soon. The key answer is: {expected_short}."

    exp_kw = _keywords(expected_answer)
    usr_kw = _keywords(cleaned_user)
    if not exp_kw:
        ratio = 1.0 if len(cleaned_user) >= 3 else 0.0
    else:
        matched = exp_kw & usr_kw
        ratio = len(matched) / len(exp_kw)
    missing = sorted(exp_kw - usr_kw)[:3]
    missing_hint = ", ".join(missing)

    if ratio >= 0.85:
        rating = Rating.Easy
        if language == "mr":
            return rating, "उत्कृष्ट उत्तर, तुम्ही सर्व मुख्य मुद्दे अचूक सांगितले आहेत. ही संकल्पना तुमची चांगली पक्की झाली आहे."
        if language == "hi":
            return rating, "शानदार जवाब, आपने सभी मुख्य बातें बिल्कुल सही बताईं. यह टॉपिक आपकी पकड़ में है."
        return rating, "Spot on, you nailed the core idea clearly. I am spacing this card further out for your next review."

    if ratio >= 0.55:
        rating = Rating.Good
        if language == "mr":
            extra = f" '{missing_hint}' हा मुद्दा जोडल्यास उत्तर अजून पूर्ण होईल." if missing_hint else " पुढच्या वेळी अजून आत्मविश्वासाने सांगा."
            return rating, f"छान उत्तर दिले आहे, मुख्य संकल्पना तुम्हाला बरोबर समजली आहे.{extra}"
        if language == "hi":
            extra = f" '{missing_hint}' जोड़ने से जवाब और पूरा होगा." if missing_hint else " बस इसी तरह अभ्यास जारी रखें."
            return rating, f"अच्छा जवाब है, आपको मुख्य बात सही समझ आई है.{extra}"
        extra = f" Adding {missing_hint} would make it even sharper." if missing_hint else " Keep up the steady recall."
        return rating, f"Good answer, you got the main point right.{extra}"

    if ratio >= 0.25:
        rating = Rating.Hard
        if language == "mr":
            return rating, f"तुमची दिशा बरोबर आहे, पण काही महत्त्वाचे भाग राहिले आहेत. लक्षात ठेवा: {expected_short}."
        if language == "hi":
            return rating, f"आपकी शुरुआत सही है, लेकिन कुछ ज़रूरी हिस्से छूट गए. याद रखें: {expected_short}."
        return rating, f"You are on the right track, though a couple of key details were missed. Keep in mind: {expected_short}."

    rating = Rating.Again
    if language == "mr":
        return rating, f"यात अजून थोड्या उजळणीची गरज आहे, मुख्य मुद्दा चुकला आहे. योग्य उत्तर: {expected_short}."
    if language == "hi":
        return rating, f"इस सवाल में थोड़ी और रिवीजन की ज़रूरत है, मुख्य बात छूट गई. सही उत्तर: {expected_short}."
    return rating, f"Good try, but we missed the main fact on this one. Review this key point: {expected_short}."


@dataclass
class VivaSession:
    """In-memory state for an interactive turn-by-turn viva session (e.g. Dashboard quiz)."""

    session_id: str
    topic: str | None
    language: str
    cards: list[dict[str, Any]]
    current_index: int = 0
    results: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)


class StudyCoach:
    """FSRS spaced-repetition deck engine backed by SQLite (`flashcards` & `review_logs`)."""

    def __init__(
        self,
        db_path: str | Path = "data/jarvis_memory.db",
        *,
        knowledge_base: ProjectKnowledgeBase | None = None,
        scheduler: Scheduler | None = None,
        llm_fn: Callable[[str], str] | None = None,
        genai_client: Any | None = None,
        gemini_model: str = "gemini-3.5-flash-lite",
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:" and self.db_path.parent and str(self.db_path.parent) not in {".", ""}:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.knowledge_base = knowledge_base
        self.scheduler = scheduler if scheduler is not None else (Scheduler() if _FSRS_AVAILABLE else None)
        self._llm_fn = llm_fn
        self._genai_client = genai_client
        self._gemini_model = gemini_model
        self._sessions: dict[str, VivaSession] = {}
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA foreign_keys=ON;

                CREATE TABLE IF NOT EXISTS flashcards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    citation TEXT NOT NULL DEFAULT '',
                    language TEXT NOT NULL DEFAULT 'en',
                    scope TEXT NOT NULL DEFAULT 'personal' CHECK(scope IN ('personal', 'team')),
                    card_json TEXT NOT NULL,
                    due TEXT NOT NULL,
                    state INTEGER NOT NULL DEFAULT 1,
                    stability REAL,
                    difficulty REAL,
                    last_review TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_flashcards_due ON flashcards(due);
                CREATE INDEX IF NOT EXISTS idx_flashcards_topic ON flashcards(topic);

                CREATE TABLE IF NOT EXISTS review_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    flashcard_id INTEGER NOT NULL,
                    rating INTEGER NOT NULL,
                    rating_label TEXT NOT NULL,
                    user_answer TEXT NOT NULL DEFAULT '',
                    feedback TEXT NOT NULL DEFAULT '',
                    review_datetime TEXT NOT NULL,
                    next_due TEXT NOT NULL,
                    log_json TEXT NOT NULL,
                    FOREIGN KEY (flashcard_id) REFERENCES flashcards(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_review_logs_card ON review_logs(flashcard_id);
                CREATE INDEX IF NOT EXISTS idx_review_logs_dt ON review_logs(review_datetime);
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _call_llm(self, prompt: str) -> str | None:
        if self._llm_fn is not None:
            out = self._llm_fn(prompt)
            return str(out) if out is not None else None
        if self._genai_client is not None:
            resp = self._genai_client.models.generate_content(
                model=self._gemini_model,
                contents=[{"role": "user", "parts": [{"text": prompt}]}],
            )
            text = getattr(resp, "text", None)
            return str(text) if text is not None else None
        return None

    def add_card(
        self,
        *,
        topic: str,
        question: str,
        answer: str,
        citation: str = "",
        language: str = "en",
        scope: str = "personal",
        due: datetime | None = None,
    ) -> dict[str, Any]:
        """Insert a single flashcard backed by an fsrs.Card persisted in SQLite."""
        clean_topic = (topic or "").strip()
        clean_q = sanitize_spoken_reply(question)
        clean_a = sanitize_spoken_reply(answer)
        if not clean_topic:
            raise ValueError("Card topic must not be empty.")
        if not clean_q or not clean_a:
            raise ValueError("Card question and answer must not be empty.")
        clean_lang = _normalize_language(language)
        clean_scope = "team" if (scope or "").strip().lower() == "team" else "personal"
        now_dt = (due or _utc_now()).astimezone(timezone.utc)
        now_iso = _utc_now().isoformat()

        with self._lock, self._conn:
            placeholder_card = Card(due=now_dt)
            cur = self._conn.execute(
                """
                INSERT INTO flashcards (
                    topic, question, answer, citation, language, scope,
                    card_json, due, state, stability, difficulty, last_review,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_topic,
                    clean_q,
                    clean_a,
                    (citation or "").strip(),
                    clean_lang,
                    clean_scope,
                    json.dumps(placeholder_card.to_dict()),
                    now_dt.isoformat(),
                    int(placeholder_card.state),
                    placeholder_card.stability,
                    placeholder_card.difficulty,
                    None,
                    now_iso,
                    now_iso,
                ),
            )
            row_id = int(cur.lastrowid)
            fsrs_card = Card(card_id=row_id, due=now_dt)
            self._conn.execute(
                "UPDATE flashcards SET card_json = ? WHERE id = ?",
                (json.dumps(fsrs_card.to_dict()), row_id),
            )
        return self.get_card(row_id)  # type: ignore[return-value]

    def get_card(self, flashcard_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM flashcards WHERE id = ?",
                (int(flashcard_id),),
            ).fetchone()
        return self._row_to_card_dict(row) if row else None

    def list_cards(self, *, topic: str | None = None, scope: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM flashcards WHERE 1=1"
        params: list[Any] = []
        if topic:
            query += " AND LOWER(topic) = LOWER(?)"
            params.append(topic.strip())
        if scope:
            query += " AND scope = ?"
            params.append(scope.strip().lower())
        query += " ORDER BY due ASC, id ASC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [self._row_to_card_dict(r) for r in rows]

    def list_review_logs(self, *, flashcard_id: int | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if flashcard_id is not None:
                rows = self._conn.execute(
                    "SELECT * FROM review_logs WHERE flashcard_id = ? ORDER BY id ASC",
                    (int(flashcard_id),),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM review_logs ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]

    def _row_to_card_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "topic": row["topic"],
            "question": row["question"],
            "answer": row["answer"],
            "citation": row["citation"],
            "language": row["language"],
            "scope": row["scope"],
            "card_state": json.loads(row["card_json"]),
            "due": row["due"],
            "state": row["state"],
            "stability": row["stability"],
            "difficulty": row["difficulty"],
            "last_review": row["last_review"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def generate_study_cards(
        self,
        topic: str,
        count: int = 5,
        *,
        scope: str = "personal",
        language: str = "en",
    ) -> dict[str, Any]:
        """SAFE tool: pull facts from JARVIS_SHARED_DIR via Milestone 16 search and save viva Q&A cards."""
        clean_topic = (topic or "").strip()
        if not clean_topic:
            raise ValueError("topic must not be empty.")
        target_count = max(1, min(int(count or 5), 20))
        clean_scope = "team" if (scope or "").strip().lower() == "team" else "personal"
        clean_lang = _normalize_language(language)

        if self.knowledge_base is None:
            raise RuntimeError("Project knowledge base is not configured.")

        search_res = self.knowledge_base.search_project_knowledge(
            clean_topic,
            scope=clean_scope,
            top_k=max(target_count, 5),
        )
        chunks = list(search_res.get("results") or [])
        if not search_res.get("found") or not chunks:
            return {
                "ok": False,
                "topic": clean_topic,
                "created": 0,
                "cards": [],
                "message": search_res.get("message")
                or f"I could not find indexed notes about '{clean_topic}' in ProjectFiles.",
            }

        context_blocks = []
        valid_citations: list[str] = []
        for idx, ch in enumerate(chunks, start=1):
            cit = _format_citation(ch)
            valid_citations.append(cit)
            context_blocks.append(f"[{idx}] Source: {cit}\n{ch.get('text', '')}")
        context_text = "\n\n".join(context_blocks)

        drafts: list[dict[str, str]] = []
        prompt = (
            f"Create up to {target_count} short oral viva Q&A flashcards for topic '{clean_topic}' "
            f"in language '{clean_lang}' using ONLY the facts below.\n"
            f"Return ONLY a JSON array of objects with keys: question, answer, citation.\n"
            f"Keep each question under 20 words and each answer under 30 words. No markdown.\n\n"
            f"Sources:\n{context_text}"
        )
        try:
            raw_llm = self._call_llm(prompt)
            parsed = _extract_json_payload(raw_llm or "")
            if isinstance(parsed, list):
                default_cit = valid_citations[0] if valid_citations else ""
                for item in parsed:
                    if not isinstance(item, dict):
                        continue
                    q = sanitize_spoken_reply(str(item.get("question") or ""))
                    a = sanitize_spoken_reply(str(item.get("answer") or ""))
                    c = str(item.get("citation") or default_cit).strip()
                    if q and a:
                        drafts.append({"question": q, "answer": a, "citation": c})
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM flashcard generation failed, using grounded chunk fallback: %s", exc)

        if not drafts:
            drafts = _build_fallback_cards(clean_topic, chunks, target_count)

        created_cards: list[dict[str, Any]] = []
        existing_qs = {
            c["question"].strip().lower() for c in self.list_cards(topic=clean_topic, scope=clean_scope)
        }
        now_dt = _utc_now()
        for draft in drafts:
            if len(created_cards) >= target_count:
                break
            q_norm = draft["question"].strip().lower()
            if q_norm in existing_qs:
                continue
            existing_qs.add(q_norm)
            card = self.add_card(
                topic=clean_topic,
                question=draft["question"],
                answer=draft["answer"],
                citation=draft["citation"],
                language=clean_lang,
                scope=clean_scope,
                due=now_dt,
            )
            created_cards.append(card)

        return {
            "ok": True,
            "topic": clean_topic,
            "created": len(created_cards),
            "cards": created_cards,
            "message": f"Created {len(created_cards)} viva study cards for '{clean_topic}'.",
        }

    def get_due_cards(
        self,
        *,
        topic: str | None = None,
        max_questions: int = 5,
        as_of: datetime | None = None,
        scope: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return flashcards due on or before `as_of`, ordered oldest-due first."""
        cutoff = (as_of or _utc_now()).astimezone(timezone.utc)
        cards = self.list_cards(topic=topic, scope=scope)
        due_cards = [c for c in cards if _parse_iso_utc(c["due"]) <= cutoff]
        due_cards.sort(key=lambda c: (_parse_iso_utc(c["due"]), int(c["id"])))
        limit = max(1, min(int(max_questions or 5), 50))
        return due_cards[:limit]

    def evaluate_answer(
        self,
        card: dict[str, Any],
        user_answer: str,
        *,
        language: str | None = None,
    ) -> dict[str, Any]:
        """Grade a user's spoken reply into friendly 2-sentence feedback and an FSRS Rating."""
        lang = _normalize_language(language or card.get("language") or "en")
        lang_name = {"en": "English", "mr": "Marathi", "hi": "Hindi"}[lang]
        question = str(card.get("question") or "")
        expected = str(card.get("answer") or "")
        citation = str(card.get("citation") or "")

        prompt = (
            f"You are a friendly oral viva coach speaking {lang_name}.\n"
            f"Question: {question}\n"
            f"Reference Answer: {expected}\n"
            f"Source: {citation}\n"
            f"Student Reply: {user_answer}\n\n"
            f"Return ONLY JSON with keys:\n"
            f'- "rating": one of "Again", "Hard", "Good", "Easy"\n'
            f'- "feedback": exactly 2 friendly spoken sentences in {lang_name} explaining what the student got right or missed. No markdown.'
        )

        rating: Rating | None = None
        feedback = ""
        try:
            raw = self._call_llm(prompt)
            if raw:
                parsed = _extract_json_payload(raw)
                if isinstance(parsed, dict):
                    if parsed.get("rating") is not None:
                        rating = parse_rating(parsed["rating"])
                    feedback = _limit_sentences(str(parsed.get("feedback") or ""), max_sentences=2)
                else:
                    # Plain-text response fallback from a simple mocked LLM
                    feedback = _limit_sentences(raw, max_sentences=2)
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM answer grading failed, using deterministic fallback: %s", exc)

        if rating is None or not feedback:
            fb_rating, fb_text = _fallback_evaluate_answer(question, expected, user_answer, lang)
            rating = rating or fb_rating
            feedback = feedback or _limit_sentences(fb_text, max_sentences=2)

        return {
            "rating": rating,
            "rating_label": _RATING_LABELS[rating],
            "feedback": feedback,
            "language": lang,
        }

    def review_card(
        self,
        flashcard_id: int,
        rating: Rating | int | str,
        *,
        user_answer: str = "",
        feedback: str = "",
        review_datetime: datetime | None = None,
    ) -> dict[str, Any]:
        """Apply an FSRS review rating to a flashcard and persist updated due date + review log."""
        rating_enum = parse_rating(rating)
        now_dt = (review_datetime or _utc_now()).astimezone(timezone.utc)

        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT * FROM flashcards WHERE id = ?",
                (int(flashcard_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"Flashcard {flashcard_id} not found.")

            prev_due = row["due"]
            fsrs_card = Card.from_dict(json.loads(row["card_json"]))
            updated_card, review_log = self.scheduler.review_card(
                fsrs_card,
                rating_enum,
                review_datetime=now_dt,
            )
            updated_dict = updated_card.to_dict()
            next_due_iso = updated_card.due.astimezone(timezone.utc).isoformat()
            last_review_iso = (
                updated_card.last_review.astimezone(timezone.utc).isoformat()
                if updated_card.last_review
                else now_dt.isoformat()
            )
            self._conn.execute(
                """
                UPDATE flashcards
                SET card_json = ?, due = ?, state = ?, stability = ?, difficulty = ?,
                    last_review = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    json.dumps(updated_dict),
                    next_due_iso,
                    int(updated_card.state),
                    updated_card.stability,
                    updated_card.difficulty,
                    last_review_iso,
                    now_dt.isoformat(),
                    int(flashcard_id),
                ),
            )
            self._conn.execute(
                """
                INSERT INTO review_logs (
                    flashcard_id, rating, rating_label, user_answer, feedback,
                    review_datetime, next_due, log_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(flashcard_id),
                    int(rating_enum),
                    _RATING_LABELS[rating_enum],
                    user_answer,
                    feedback,
                    review_log.review_datetime.astimezone(timezone.utc).isoformat(),
                    next_due_iso,
                    json.dumps(review_log.to_dict()),
                ),
            )

        return {
            "flashcard_id": int(flashcard_id),
            "topic": row["topic"],
            "question": row["question"],
            "rating": int(rating_enum),
            "rating_label": _RATING_LABELS[rating_enum],
            "previous_due": prev_due,
            "next_due": next_due_iso,
            "stability": updated_card.stability,
            "difficulty": updated_card.difficulty,
            "state": int(updated_card.state),
            "feedback": feedback,
        }

    async def _maybe_await(self, fn: Callable[..., Any], *args: Any) -> Any:
        res = fn(*args)
        if inspect.isawaitable(res):
            return await res
        return res

    async def start_viva_session(
        self,
        *,
        topic: str | None = None,
        max_questions: int = 5,
        language: str = "en",
        speak_fn: Callable[[str, str], Any] | None = None,
        listen_fn: Callable[[str, dict[str, Any]], Any] | None = None,
        review_datetime: datetime | None = None,
    ) -> dict[str, Any]:
        """SAFE tool: ask due cards out loud one by one in EN/MR/HI, grade replies, and reschedule via FSRS."""
        lang = _normalize_language(language)
        cards = self.get_due_cards(
            topic=topic,
            max_questions=max_questions,
            as_of=review_datetime,
        )
        if not cards:
            msg = _format_empty_due_message(lang, topic)
            if speak_fn is not None:
                await self._maybe_await(speak_fn, msg, lang)
            return {
                "ok": True,
                "mode": "complete",
                "language": lang,
                "topic": topic,
                "total_questions": 0,
                "completed": 0,
                "results": [],
                "message": msg,
                "progress": self.get_study_progress(as_of=review_datetime),
            }

        # Interactive mode (Dashboard / turn-by-turn voice follow-up) when no listen_fn is supplied
        if listen_fn is None:
            session_id = uuid.uuid4().hex[:10]
            session = VivaSession(
                session_id=session_id,
                topic=topic,
                language=lang,
                cards=cards,
            )
            self._sessions[session_id] = session
            first_card = cards[0]
            first_prompt = _format_question_prompt(first_card, lang, 1, len(cards))
            if speak_fn is not None:
                await self._maybe_await(speak_fn, first_prompt, lang)
            return {
                "ok": True,
                "mode": "interactive",
                "session_id": session_id,
                "language": lang,
                "topic": topic,
                "total_questions": len(cards),
                "current_index": 0,
                "current_card": {
                    "id": first_card["id"],
                    "topic": first_card["topic"],
                    "question": first_card["question"],
                    "citation": first_card["citation"],
                },
                "spoken_prompt": first_prompt,
                "message": first_prompt,
            }

        # Full spoken viva loop: ask -> listen -> 2-sentence feedback -> FSRS rate & schedule
        results: list[dict[str, Any]] = []
        stopped_early = False
        for idx, card in enumerate(cards, start=1):
            q_prompt = _format_question_prompt(card, lang, idx, len(cards))
            if speak_fn is not None:
                await self._maybe_await(speak_fn, q_prompt, lang)

            spoken_reply = str(await self._maybe_await(listen_fn, lang, card) or "").strip()
            if _EXIT_PHRASES.match(spoken_reply):
                stopped_early = True
                break

            grade = self.evaluate_answer(card, spoken_reply, language=lang)
            review = self.review_card(
                card["id"],
                grade["rating"],
                user_answer=spoken_reply,
                feedback=grade["feedback"],
                review_datetime=review_datetime,
            )
            if speak_fn is not None:
                await self._maybe_await(speak_fn, grade["feedback"], lang)

            results.append(
                {
                    **review,
                    "spoken_prompt": q_prompt,
                    "user_answer": spoken_reply,
                    "citation": card["citation"],
                }
            )

        progress = self.get_study_progress(as_of=review_datetime)
        if lang == "mr":
            summary = f"व्हिव्हा सत्र पूर्ण झाले. तुम्ही {len(results)} प्रश्न सोडवले. आज {progress['due_today']} कार्ड बाकी आहेत."
        elif lang == "hi":
            summary = f"वाइवा सेशन पूरा हुआ. आपने {len(results)} सवालों के जवाब दिए. आज {progress['due_today']} कार्ड बाकी हैं."
        else:
            summary = (
                f"Viva session finished with {len(results)} card"
                f"{'s' if len(results) != 1 else ''} reviewed. "
                f"{progress['due_today']} card{'s' if progress['due_today'] != 1 else ''} still due today."
            )

        return {
            "ok": True,
            "mode": "spoken",
            "language": lang,
            "topic": topic,
            "total_questions": len(cards),
            "completed": len(results),
            "stopped_early": stopped_early,
            "results": results,
            "message": summary,
            "progress": progress,
        }

    def submit_viva_answer(
        self,
        session_id: str,
        user_answer: str,
        *,
        rating_override: Rating | int | str | None = None,
        review_datetime: datetime | None = None,
    ) -> dict[str, Any]:
        """Submit an answer for an active interactive viva session and advance to the next card."""
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Viva session '{session_id}' not found or already completed.")
        if session.current_index >= len(session.cards):
            self._sessions.pop(session_id, None)
            raise KeyError(f"Viva session '{session_id}' is already complete.")

        card = session.cards[session.current_index]
        grade = self.evaluate_answer(card, user_answer, language=session.language)
        final_rating = parse_rating(rating_override) if rating_override is not None else grade["rating"]
        review = self.review_card(
            card["id"],
            final_rating,
            user_answer=user_answer,
            feedback=grade["feedback"],
            review_datetime=review_datetime,
        )
        entry = {
            **review,
            "user_answer": user_answer,
            "citation": card["citation"],
        }
        session.results.append(entry)
        session.current_index += 1

        next_card_payload: dict[str, Any] | None = None
        next_prompt: str | None = None
        done = session.current_index >= len(session.cards)
        if done:
            self._sessions.pop(session_id, None)
        else:
            nc = session.cards[session.current_index]
            next_card_payload = {
                "id": nc["id"],
                "topic": nc["topic"],
                "question": nc["question"],
                "citation": nc["citation"],
            }
            next_prompt = _format_question_prompt(
                nc,
                session.language,
                session.current_index + 1,
                len(session.cards),
            )

        return {
            "ok": True,
            "session_id": session_id,
            "done": done,
            "review": entry,
            "feedback": grade["feedback"],
            "rating": _RATING_LABELS[final_rating],
            "next_card": next_card_payload,
            "spoken_prompt": next_prompt,
            "completed": len(session.results),
            "total_questions": len(session.cards),
            "progress": self.get_study_progress(as_of=review_datetime),
        }

    def get_study_progress(
        self,
        *,
        as_of: datetime | None = None,
        weak_limit: int = 5,
    ) -> dict[str, Any]:
        """SAFE tool: report cards due today, weak topics to revise, and current study streak."""
        now_dt = (as_of or _utc_now()).astimezone(timezone.utc)
        today_end = _end_of_utc_day(now_dt)
        today_date = now_dt.date()

        with self._lock:
            card_rows = self._conn.execute("SELECT * FROM flashcards").fetchall()
            log_rows = self._conn.execute(
                "SELECT flashcard_id, rating, review_datetime FROM review_logs ORDER BY review_datetime DESC"
            ).fetchall()

        total_cards = len(card_rows)
        due_now = 0
        due_today = 0
        card_topic_map: dict[int, str] = {}
        topic_stats: dict[str, dict[str, Any]] = {}

        for r in card_rows:
            cid = int(r["id"])
            topic = str(r["topic"])
            card_topic_map[cid] = topic
            st = topic_stats.setdefault(
                topic,
                {
                    "topic": topic,
                    "card_count": 0,
                    "due_today": 0,
                    "reviews": 0,
                    "rating_sum": 0,
                    "lapses": 0,
                    "difficulty_sum": 0.0,
                    "difficulty_count": 0,
                },
            )
            st["card_count"] += 1
            due_dt = _parse_iso_utc(r["due"])
            if due_dt <= now_dt:
                due_now += 1
            if due_dt <= today_end:
                due_today += 1
                st["due_today"] += 1
            if r["difficulty"] is not None:
                st["difficulty_sum"] += float(r["difficulty"])
                st["difficulty_count"] += 1

        review_dates: set[Any] = set()
        reviewed_today = 0
        for lr in log_rows:
            rdt = _parse_iso_utc(lr["review_datetime"])
            rdate = rdt.date()
            review_dates.add(rdate)
            if rdate == today_date:
                reviewed_today += 1
            topic = card_topic_map.get(int(lr["flashcard_id"]))
            if topic and topic in topic_stats:
                st = topic_stats[topic]
                rating_val = int(lr["rating"])
                st["reviews"] += 1
                st["rating_sum"] += rating_val
                if rating_val <= int(Rating.Hard):
                    st["lapses"] += 1

        # Compute consecutive-day streak (ending today, or yesterday if not reviewed yet today)
        streak = 0
        cursor = today_date
        if cursor not in review_dates and (cursor - timedelta(days=1)) in review_dates:
            cursor = cursor - timedelta(days=1)
        while cursor in review_dates:
            streak += 1
            cursor = cursor - timedelta(days=1)

        # Rank weak topics by lowest avg rating / most lapses / highest FSRS difficulty
        weak_topics: list[dict[str, Any]] = []
        for st in topic_stats.values():
            avg_rating = round(st["rating_sum"] / st["reviews"], 2) if st["reviews"] else None
            avg_diff = (
                round(st["difficulty_sum"] / st["difficulty_count"], 2)
                if st["difficulty_count"]
                else None
            )
            is_weak = (
                (avg_rating is not None and avg_rating < 3.0)
                or st["lapses"] > 0
                or st["due_today"] > 0
            )
            if is_weak:
                weak_topics.append(
                    {
                        "topic": st["topic"],
                        "card_count": st["card_count"],
                        "due_today": st["due_today"],
                        "reviews": st["reviews"],
                        "lapses": st["lapses"],
                        "avg_rating": avg_rating,
                        "avg_difficulty": avg_diff,
                    }
                )

        weak_topics.sort(
            key=lambda t: (
                t["avg_rating"] if t["avg_rating"] is not None else 2.5,
                -t["lapses"],
                -(t["avg_difficulty"] or 0.0),
                -t["due_today"],
                t["topic"].lower(),
            )
        )
        weak_topics = weak_topics[: max(1, int(weak_limit))]

        weak_names = ", ".join(t["topic"] for t in weak_topics[:3])
        if total_cards == 0:
            summary = "No study cards yet. Generate cards from your ProjectFiles notes to get started."
        elif weak_names:
            summary = (
                f"You have {due_today} card{'s' if due_today != 1 else ''} due today, "
                f"a {streak}-day streak, and weak topics to revise: {weak_names}."
            )
        else:
            summary = (
                f"You have {due_today} card{'s' if due_today != 1 else ''} due today "
                f"and a {streak}-day study streak."
            )

        return {
            "total_cards": total_cards,
            "due_now": due_now,
            "due_today": due_today,
            "reviewed_today": reviewed_today,
            "streak_days": streak,
            "weak_topics": weak_topics,
            "summary": summary,
        }
