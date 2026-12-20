"""Milestone 23: Switchable JARVIS Personality Modes persisted in SQLite."""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shared.protocol import utc_now_iso

DEFAULT_PERSONAS_PATH = Path("personas.json")

BUILTIN_PERSONAS: dict[str, dict[str, str]] = {
    "default": {
        "label": "Default Assistant",
        "description": "Sharp, friendly, concise voice assistant (2-3 short sentences).",
        "system_prompt_addon": (
            "Personality mode: Default. Be sharp, friendly, and concise. "
            "Answer in 2 to 3 short spoken sentences matching the user's language."
        ),
    },
    "study_buddy": {
        "label": "Study Buddy",
        "description": "Patient teacher explaining technical ideas simply with real-life examples.",
        "system_prompt_addon": (
            "Personality mode: Study Buddy. Be a patient teacher who explains technical ideas "
            "in very easy everyday English, Marathi, or Hindi with real-life examples."
        ),
    },
    "demo_mode": {
        "label": "Demo Mode",
        "description": "Crisp, confident, presentation-ready answers with zero filler.",
        "system_prompt_addon": (
            "Personality mode: Demo Mode. Give crisp, confident, presentation-ready answers "
            "with zero filler—ideal when demonstrating JARVIS live."
        ),
    },
}


@dataclass(frozen=True)
class PersonaSpec:
    mode: str
    label: str
    description: str
    system_prompt_addon: str

    def to_dict(self) -> dict[str, str]:
        return {
            "mode": self.mode,
            "label": self.label,
            "description": self.description,
            "system_prompt_addon": self.system_prompt_addon,
        }


def load_personas(path: str | Path = DEFAULT_PERSONAS_PATH) -> dict[str, PersonaSpec]:
    target = Path(path)
    raw_modes = BUILTIN_PERSONAS
    if target.is_file():
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data.get("modes"), dict) and data["modes"]:
            raw_modes = data["modes"]

    result: dict[str, PersonaSpec] = {}
    for key, val in raw_modes.items():
        if not isinstance(val, dict):
            continue
        mode = str(key).strip().lower()
        result[mode] = PersonaSpec(
            mode=mode,
            label=str(val.get("label") or mode.replace("_", " ").title()),
            description=str(val.get("description") or ""),
            system_prompt_addon=str(val.get("system_prompt_addon") or ""),
        )
    return result


class PersonaManager:
    """Manages active JARVIS personality mode persisted in SQLite (never alters safety rules)."""

    def __init__(
        self,
        db_path: str | Path = "data/jarvis_memory.db",
        *,
        personas_path: str | Path = DEFAULT_PERSONAS_PATH,
    ) -> None:
        self.db_path = Path(db_path)
        if self.db_path.parent and str(self.db_path.parent) not in {".", ""}:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.personas = load_personas(personas_path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_preferences (
                    pref_key TEXT PRIMARY KEY,
                    pref_value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def list_modes(self) -> list[dict[str, str]]:
        return [p.to_dict() for p in self.personas.values()]

    def get_active_mode(self) -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT pref_value FROM app_preferences WHERE pref_key = 'personality_mode'"
            ).fetchone()
        if row and row["pref_value"] in self.personas:
            return str(row["pref_value"])
        return "default" if "default" in self.personas else next(iter(self.personas))

    def get_active_persona(self) -> PersonaSpec:
        return self.personas[self.get_active_mode()]

    def get_prompt_addon(self) -> str:
        return self.get_active_persona().system_prompt_addon

    def set_personality_mode(self, mode: str) -> dict[str, Any]:
        cleaned = (mode or "").strip().lower().replace(" ", "_")
        # Friendly aliases
        aliases = {
            "study": "study_buddy",
            "study_mode": "study_buddy",
            "teacher": "study_buddy",
            "demo": "demo_mode",
            "presentation": "demo_mode",
            "normal": "default",
        }
        cleaned = aliases.get(cleaned, cleaned)
        if cleaned not in self.personas:
            valid = ", ".join(sorted(self.personas.keys()))
            raise ValueError(f"Unknown personality mode '{mode}'. Valid modes: {valid}.")

        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO app_preferences (pref_key, pref_value, updated_at)
                VALUES ('personality_mode', ?, ?)
                ON CONFLICT(pref_key) DO UPDATE SET
                    pref_value = excluded.pref_value,
                    updated_at = excluded.updated_at
                """,
                (cleaned, utc_now_iso()),
            )
        spec = self.personas[cleaned]
        return {"ok": True, **spec.to_dict()}
