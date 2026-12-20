"""Milestone 16 tests: local knowledge base indexing, re-indexing, deletion, scope isolation, and citations."""

from __future__ import annotations

from pathlib import Path

from brain.knowledge_base import ProjectKnowledgeBase, chunk_text_with_lines, is_indexable_file
from brain.llm import ALL_VOICE_TOOL_SPECS
from pc_agent.folder_watcher import ProjectFolderEventHandler
from shared.safety import ToolTier


def _keyword_embedder(texts: list[str]) -> list[list[float]]:
    """Deterministic lightweight embedding mock for multilingual/code keyword similarity."""
    vectors: list[list[float]] = []
    for t in texts:
        low = t.lower()
        vectors.append(
            [
                1.0 if ("gpio" in low or "pin" in low or "mic" in low or "inmp441" in low) else 0.0,
                1.0 if ("deadline" in low or "friday" in low or "submission" in low or "वेळ" in low) else 0.0,
                1.0 if ("secret" in low or "bank" in low or "private" in low) else 0.0,
                1.0 if ("updated" in low or "buzzer" in low or "haptic" in low) else 0.0,
            ]
        )
    return vectors


def test_tool_is_safe_and_secret_files_ignored() -> None:
    assert ALL_VOICE_TOOL_SPECS["search_project_knowledge"].safety_level == ToolTier.SAFE
    assert is_indexable_file(Path("notes.md")) is True
    assert is_indexable_file(Path("main.cpp")) is True
    assert is_indexable_file(Path("sketch.ino")) is True
    assert is_indexable_file(Path(".env")) is False
    assert is_indexable_file(Path(".env.local")) is False
    assert is_indexable_file(Path("server.key")) is False
    assert is_indexable_file(Path("secrets.json")) is False


def test_chunk_text_with_lines_preserves_line_numbers() -> None:
    text = "\n".join(f"Line {i}: sample project note content" for i in range(1, 50))
    chunks = chunk_text_with_lines(text, chunk_chars=200, overlap_chars=60)
    assert len(chunks) > 1
    assert chunks[0]["line_start"] == 1
    assert chunks[-1]["line_end"] == 49
    assert chunks[1]["line_start"] <= chunks[0]["line_end"]  # Overlap preserved


def test_index_reindex_delete_and_scope_isolation(tmp_path: Path) -> None:
    shared = tmp_path / "JarvisShared"
    shared.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("Outside file should never be indexed.", encoding="utf-8")
    env_file = shared / ".env"
    env_file.write_text("GEMINI_API_KEY=do-not-index", encoding="utf-8")

    kb = ProjectKnowledgeBase(tmp_path / "kb.db", embed_fn=_keyword_embedder)
    watcher = ProjectFolderEventHandler(shared_dir=shared, knowledge_base=kb, default_scope="team")
    try:
        # 1. Index team file + personal file
        wiring = shared / "wiring.md"
        wiring.write_text("INMP441 mic SCK pin is GPIO 3.\nWS pin is GPIO 4.\n", encoding="utf-8")
        res = watcher.handle_upsert(str(wiring))
        assert res is not None and res["indexed"] is True

        personal = shared / "diary.txt"
        personal.write_text("My private bank secret note.", encoding="utf-8")
        watcher.handle_upsert(str(personal), scope="personal")

        # Secret .env and outside file MUST be skipped
        assert watcher.handle_upsert(str(env_file)) is None
        assert watcher.handle_upsert(str(outside)) is None

        # 2. Search returns citation with exact file & line range
        team_hit = kb.search_project_knowledge("Which GPIO pin is the mic?", scope="team")
        assert team_hit["found"] is True
        top = team_hit["results"][0]
        assert top["filename"] == "wiring.md"
        assert top["line_start"] == 1
        assert "GPIO 3" in top["text"]

        # 3. Personal files are STRICTLY hidden from team searches
        hidden = kb.search_project_knowledge("bank secret private", scope="team")
        assert hidden["found"] is False
        assert hidden["results"] == []

        # Host personal search CAN see personal files
        visible = kb.search_project_knowledge("bank secret private", scope="personal")
        assert visible["found"] is True
        assert visible["results"][0]["filename"] == "diary.txt"

        # 4. Edit file -> automatic re-indexing replaces old content cleanly
        wiring.write_text("Updated haptic buzzer motor configuration.\n", encoding="utf-8")
        watcher.handle_upsert(str(wiring))
        old_hit = kb.search_project_knowledge("Which GPIO pin is the mic?", scope="team")
        assert old_hit["found"] is False
        new_hit = kb.search_project_knowledge("updated buzzer haptic", scope="team")
        assert new_hit["found"] is True
        assert "haptic buzzer" in new_hit["results"][0]["text"]

        # 5. Delete file -> chunks removed cleanly
        wiring.unlink()
        removed = watcher.handle_delete(str(wiring))
        assert removed >= 1
        after_del = kb.search_project_knowledge("updated buzzer haptic", scope="team")
        assert after_del["found"] is False

        # 6. Nothing relevant -> honest not-found message instead of guessing
        nothing = kb.search_project_knowledge("completely unrelated topic xyz", scope="team")
        assert nothing["found"] is False
        assert "could not find" in nothing["message"].lower()
    finally:
        kb.close()
