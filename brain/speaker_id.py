"""Milestone 14: Offline Speaker Recognition ("Voice ID") using sherpa-onnx.

SECURITY NOTE:
Voice matching is a convenience helper for personalizing memory and scoping
casual commands. It is NOT a cryptographic authentication factor and must
NEVER replace the existing CONFIRM_REQUIRED popup on high-risk actions.
Raw enrollment audio is NOT stored in SQLite—only averaged embeddings.
"""

from __future__ import annotations

import io
import json
import logging
import math
import sqlite3
import struct
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from shared.protocol import utc_now_iso

logger = logging.getLogger(__name__)


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity in [-1.0, 1.0] between two float vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def average_embeddings(embeddings: list[list[float]]) -> list[float]:
    """Compute element-wise mean of one or more speaker embedding vectors."""
    if not embeddings:
        raise ValueError("At least one embedding is required.")
    dim = len(embeddings[0])
    if dim == 0 or any(len(e) != dim for e in embeddings):
        raise ValueError("All embeddings must share the same non-zero dimension.")
    count = float(len(embeddings))
    return [sum(e[i] for e in embeddings) / count for i in range(dim)]


def wav_bytes_to_float_samples(wav_bytes: bytes) -> tuple[list[float], int]:
    """Decode 16-bit mono PCM WAV bytes into normalized [-1.0, 1.0] float samples."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sample_rate = wf.getframerate()
        sampwidth = wf.getsampwidth()
        channels = wf.getnchannels()
        frames = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got {sampwidth * 8}-bit.")
    total_samples = len(frames) // 2
    ints = struct.unpack(f"<{total_samples}h", frames[: total_samples * 2])
    if channels > 1:
        ints = ints[::channels]
    return [s / 32768.0 for s in ints], sample_rate


@dataclass(frozen=True)
class SpeakerIdentity:
    """Resolved speaker identity and permission role."""

    name: str
    role: str  # "host" | "teammate" | "guest"
    score: float
    matched: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "role": self.role,
            "score": round(self.score, 4),
            "matched": self.matched,
        }


class SpeakerIDEngine:
    """Offline sherpa-onnx speaker embedding extractor, manager, and SQLite profile store."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        model_path: str | Path | None = None,
        similarity_threshold: float = 0.65,
        embedding_fn: Callable[[bytes], list[float]] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:" and self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.model_path = str(model_path or "")
        self.similarity_threshold = similarity_threshold
        self._embedding_fn = embedding_fn
        self._extractor: Any | None = None
        self._manager: Any | None = None
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS speaker_profiles (
                    name TEXT PRIMARY KEY,
                    role TEXT NOT NULL CHECK(role IN ('host', 'teammate')),
                    embedding_json TEXT NOT NULL,
                    sample_count INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _load_sherpa_extractor(self) -> tuple[Any, Any]:
        if self._extractor is not None and self._manager is not None:
            return self._extractor, self._manager
        if not self.model_path or not Path(self.model_path).is_file():
            raise RuntimeError(
                f"sherpa-onnx speaker model not found at '{self.model_path}'. "
                "Download the ONNX model and set SPEAKER_MODEL_PATH in .env."
            )
        try:
            import sherpa_onnx
        except ImportError as exc:
            raise RuntimeError(
                "Offline Voice ID requires 'sherpa-onnx'. Install via: pip install sherpa-onnx"
            ) from exc

        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=self.model_path,
            num_threads=2,
            debug=False,
            provider="cpu",
        )
        extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        manager = sherpa_onnx.SpeakerEmbeddingManager(extractor.dim)
        # Load existing SQLite embeddings into SpeakerEmbeddingManager
        for prof in self._load_all_profiles():
            manager.add(prof["name"], prof["embedding"])
        self._extractor = extractor
        self._manager = manager
        return extractor, manager

    def extract_embedding(self, audio_bytes: bytes) -> list[float]:
        """Compute a speaker embedding vector for a single WAV audio clip."""
        if not audio_bytes:
            raise ValueError("Audio clip is empty.")
        if self._embedding_fn is not None:
            return [float(x) for x in self._embedding_fn(audio_bytes)]

        extractor, _manager = self._load_sherpa_extractor()
        samples, sample_rate = wav_bytes_to_float_samples(audio_bytes)
        stream = extractor.create_stream()
        stream.accept_waveform(sample_rate, samples)
        stream.input_finished()
        if not extractor.is_ready(stream):
            raise RuntimeError("Audio sample too short to extract a reliable speaker embedding.")
        return [float(x) for x in extractor.compute(stream)]

    def enroll_samples(
        self,
        name: str,
        role: str,
        wav_samples: list[bytes],
    ) -> dict[str, Any]:
        """Enroll a speaker from multiple short clips, storing ONLY the averaged embedding."""
        cleaned_name = (name or "").strip()
        cleaned_role = (role or "").strip().lower()
        if not cleaned_name:
            raise ValueError("Speaker name must not be empty.")
        if cleaned_role not in {"host", "teammate"}:
            raise ValueError("Speaker role must be 'host' or 'teammate'.")
        if not wav_samples:
            raise ValueError("At least one voice sample is required for enrollment.")

        embeddings = [self.extract_embedding(sample) for sample in wav_samples]
        averaged = average_embeddings(embeddings)

        # Store ONLY averaged float embedding vector — raw audio is discarded immediately
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO speaker_profiles (name, role, embedding_json, sample_count, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    role = excluded.role,
                    embedding_json = excluded.embedding_json,
                    sample_count = excluded.sample_count,
                    created_at = excluded.created_at
                """,
                (cleaned_name, cleaned_role, json.dumps(averaged), len(embeddings), utc_now_iso()),
            )
        if self._manager is not None:
            try:
                self._manager.remove(cleaned_name)
            except Exception:  # noqa: BLE001
                pass
            self._manager.add(cleaned_name, averaged)

        return {
            "name": cleaned_name,
            "role": cleaned_role,
            "sample_count": len(embeddings),
            "embedding_dim": len(averaged),
        }

    def _load_all_profiles(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM speaker_profiles ORDER BY name ASC").fetchall()
        return [
            {
                "name": r["name"],
                "role": r["role"],
                "embedding": json.loads(r["embedding_json"]),
                "sample_count": r["sample_count"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def list_profiles(self) -> list[dict[str, Any]]:
        """Public metadata list (never exposes raw embedding vectors)."""
        return [
            {
                "name": p["name"],
                "role": p["role"],
                "sample_count": p["sample_count"],
                "created_at": p["created_at"],
            }
            for p in self._load_all_profiles()
        ]

    def delete_profile(self, name: str) -> bool:
        cleaned = (name or "").strip()
        if self._manager is not None:
            try:
                self._manager.remove(cleaned)
            except Exception:  # noqa: BLE001
                pass
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM speaker_profiles WHERE name = ?", (cleaned,))
            return cur.rowcount > 0

    def identify(
        self,
        audio_bytes: bytes,
        *,
        threshold: float | None = None,
    ) -> SpeakerIdentity:
        """Identify speaker from audio clip; unknown voices fall back safely to 'guest'."""
        cutoff = self.similarity_threshold if threshold is None else threshold
        profiles = self._load_all_profiles()
        if not profiles:
            return SpeakerIdentity(name="Guest", role="guest", score=0.0, matched=False)

        probe = self.extract_embedding(audio_bytes)
        best_prof: dict[str, Any] | None = None
        best_score = -1.0
        for prof in profiles:
            score = cosine_similarity(probe, prof["embedding"])
            if score > best_score:
                best_score = score
                best_prof = prof

        if best_prof is not None and best_score >= cutoff:
            return SpeakerIdentity(
                name=best_prof["name"],
                role=best_prof["role"],
                score=best_score,
                matched=True,
            )
        return SpeakerIdentity(name="Guest", role="guest", score=max(0.0, best_score), matched=False)
