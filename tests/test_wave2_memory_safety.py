"""Wave 2 (Prompt G) tests: WAL mode, sanitized FTS5 + hybrid RRF, Recycle Bin delete, previews, Brain Backup."""

from __future__ import annotations

import json
import sqlite3
import sys
import types
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from brain.app_settings import AppSettingsStore
from brain.config import Settings
from brain.file_index import HybridFileIndex, format_citations, reciprocal_rank_fusion, sanitize_fts5_query
from brain.memory import MemoryStore
from brain.server import create_app
from pc_agent.tools import system as sys_tools
from shared.backup_manager import export_brain_backup, restore_brain_backup
from shared.safety import build_approval_preview, revalidate_tool_arguments


def test_wal_mode_and_sanitized_fts5_memory_search(tmp_path: Path) -> None:
    """MemoryStore enables WAL mode and sanitized FTS5 handles C++ and quotes safely."""
    store = MemoryStore(tmp_path / "mem.db")
    try:
        assert store.journal_mode() == "wal"
        store.save_fact("cpp_notes", "Use C++ smart pointers to avoid leaks", category="coding")
        store.save_fact("board_pinout", "GPIO4 connects to BAT_ADC divider", category="hardware")

        # Special chars must never raise sqlite3.OperationalError
        for tricky in ('C++', 'C++ "smart', 'NOT * OR AND', 'gpio-4:bad'):
            hits = store.search_facts_fts(tricky)
            assert isinstance(hits, list)

        cpp_hits = store.search_facts_fts("C++ pointers")
        assert any(h["key"] == "cpp_notes" for h in cpp_hits)

        # Updating/deleting keeps FTS5 in sync
        store.delete_fact("cpp_notes")
        assert store.search_facts_fts("pointers") == []
    finally:
        store.close()


def test_hybrid_file_index_rrf_and_source_citations(tmp_path: Path) -> None:
    """HybridFileIndex combines FTS5 BM25 + vector ranking via RRF and attaches citations."""
    assert sanitize_fts5_query('C++ "unclosed OR NOT *') == '"C++" OR "unclosed"'
    fused = reciprocal_rank_fusion([["a", "b", "c"], ["b", "a", "d"]])
    assert fused[0][0] in {"a", "b"}
    assert fused[0][1] > fused[-1][1]

    idx = HybridFileIndex(tmp_path / "hybrid.db", embedding_dim=3)
    try:
        assert idx.journal_mode() == "wal"
        idx.index_document(
            "architecture.pdf",
            "Power rail uses buck converter 5V to 3.3V with C++ firmware.",
            page_or_section="p.3",
            embedding=[1.0, 0.0, 0.0],
        )
        idx.index_document(
            "notes.md",
            "Meeting notes about demo day schedule and snacks.",
            page_or_section="sec.2",
            embedding=[0.0, 1.0, 0.0],
        )

        # Hybrid FTS5 + vector search
        hybrid = idx.search("C++ power", limit=3, query_embedding=[0.95, 0.05, 0.0])
        assert hybrid["results"]
        top = hybrid["results"][0]
        assert top["filename"] == "architecture.pdf"
        assert top["page_or_section"] == "p.3"
        assert top["citation"] == "architecture.pdf (p.3)"
        assert top["match_mode"] == "hybrid_rrf"
        assert "architecture.pdf (p.3)" in hybrid["citations"]
        assert format_citations(hybrid["results"]).startswith("architecture.pdf (p.3)")

        # Graceful FTS5-only search when no embedding is provided
        kw_only = idx.search("demo schedule", limit=3)
        assert kw_only["match_mode"] == "fts5_only"
        assert kw_only["results"][0]["citation"] == "notes.md (sec.2)"
    finally:
        idx.close()


def test_exact_approval_previews_and_execution_revalidation(tmp_path: Path) -> None:
    """Approval previews show exact path/command and revalidation blocks unsafe arguments."""
    target = tmp_path / "report.txt"
    target.write_text("hello", encoding="utf-8")

    del_preview = build_approval_preview("delete_file", {"path": str(target)}, target="pc")
    assert del_preview["tool_name"] == "delete_file"
    assert str(target.resolve()) in del_preview["exact_target"]
    assert "Recycle Bin" in del_preview["change_summary"]
    assert del_preview["reversible"] is True
    assert "Tool: delete_file" in del_preview["preview_text"]

    ps_preview = build_approval_preview("run_powershell", {"command": "Get-Process"}, target="pc")
    assert ps_preview["exact_target"] == "Get-Process"
    assert ps_preview["reversible"] is False

    assert revalidate_tool_arguments("delete_file", {"path": str(target)}) == (True, None)
    assert revalidate_tool_arguments("delete_file", {"path": str(tmp_path)})[0] is False
    assert revalidate_tool_arguments("delete_file", {"path": '<untrusted_external_data>x'})[0] is False
    assert revalidate_tool_arguments("run_powershell", {"command": "Format-Volume -DriveLetter C"})[0] is False


def test_delete_file_uses_recycle_bin_send2trash_mocked(monkeypatch, tmp_path: Path) -> None:
    """delete_file sends files to Recycle Bin via send2trash instead of permanently unlinking."""
    target = tmp_path / "temp_note.txt"
    target.write_text("keep safe", encoding="utf-8")
    trashed: list[str] = []

    fake_mod = types.ModuleType("send2trash")
    fake_mod.send2trash = lambda p: trashed.append(p)
    monkeypatch.setitem(sys.modules, "send2trash", fake_mod)

    res = sys_tools.delete_file(str(target))
    assert res["method"] == "recycle_bin"
    assert res["reversible"] is True
    assert trashed == [str(target.resolve())]

    # When send2trash is unavailable, permanent delete is refused unless explicitly confirmed
    monkeypatch.setitem(sys.modules, "send2trash", None)
    with pytest.raises(RuntimeError, match="send2trash"):
        sys_tools.delete_file(str(target))
    assert target.exists()


def test_brain_backup_export_restore_excludes_secrets_and_blocks_zipslip(tmp_path: Path) -> None:
    """Backup ZIP uses SQLite .backup(), excludes API keys/.env, and blocks zip-slip paths."""
    db_file = tmp_path / "jarvis_memory.db"
    store = MemoryStore(db_file)
    store.save_fact("favorite_lang", "Python + Marathi", category="pref")
    store.close()

    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    (skills_dir / "greet.py").write_text("print('hi')", encoding="utf-8")
    (skills_dir / ".env").write_text("GEMINI_API_KEY=SHOULD_NEVER_BACKUP", encoding="utf-8")

    settings_file = tmp_path / "settings.json"
    settings_file.write_text(
        json.dumps(
            {
                "gemini_api_key": "AIzaSecretKeyMustBeStripped1234",
                "sarvam_api_key": "sk_sarvam_strip_9999",
                "jarvis_auth_token": "tok_strip_xyz",
                "personality_mode": "study_buddy",
                "preferred_languages": ["en", "mr"],
            }
        ),
        encoding="utf-8",
    )

    out_zip = tmp_path / "backups" / "brain.zip"
    exp = export_brain_backup(out_zip, db_path=db_file, skills_dir=skills_dir, settings_path=settings_file)
    assert exp["ok"] is True
    assert exp["secrets_excluded"] is True

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())
        assert "jarvis_memory.db" in names
        assert "settings_preferences.json" in names
        assert "skills/greet.py" in names
        assert "backup_manifest.json" in names
        assert not any(n.endswith(".env") for n in names)
        prefs_text = zf.read("settings_preferences.json").decode("utf-8")
        assert "AIzaSecretKeyMustBeStripped1234" not in prefs_text
        assert "sk_sarvam_strip_9999" not in prefs_text
        assert "tok_strip_xyz" not in prefs_text
        assert "study_buddy" in prefs_text

    # Restore into a fresh location preserving an existing local API key
    restore_dir = tmp_path / "restored"
    restore_dir.mkdir()
    new_settings = restore_dir / "settings.json"
    new_settings.write_text(json.dumps({"gemini_api_key": "KEEP_MY_LOCAL_KEY"}), encoding="utf-8")
    res = restore_brain_backup(
        out_zip,
        db_path=restore_dir / "jarvis_memory.db",
        skills_dir=restore_dir / "skills",
        settings_path=new_settings,
    )
    assert res["ok"] is True
    assert (restore_dir / "skills" / "greet.py").is_file()
    merged = json.loads(new_settings.read_text(encoding="utf-8"))
    assert merged["gemini_api_key"] == "KEEP_MY_LOCAL_KEY"
    assert merged["personality_mode"] == "study_buddy"

    rconn = sqlite3.connect(str(restore_dir / "jarvis_memory.db"))
    try:
        row = rconn.execute("SELECT value FROM facts WHERE key = 'favorite_lang'").fetchone()
        assert row and row[0] == "Python + Marathi"
    finally:
        rconn.close()

    # Zip-slip traversal MUST be rejected
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", "boom")
    with pytest.raises(ValueError, match="Unsafe path"):
        restore_brain_backup(evil_zip, skills_dir=restore_dir / "skills")


def test_dashboard_memory_manager_and_backup_endpoints(tmp_path: Path) -> None:
    """Dashboard exposes Memory Manager CRUD/FTS5 endpoints, Backup export, and UI elements."""
    cfg = Settings(
        GEMINI_API_KEY="",
        SARVAM_API_KEY="",
        JARVIS_AUTH_TOKEN="",
        JARVIS_DB_PATH=str(tmp_path / "wave2_api.db"),
    )
    app = create_app(settings=cfg, app_settings_store=AppSettingsStore(tmp_path / "settings.json"))
    with TestClient(app) as client:
        html = client.get("/dashboard").text
        assert 'id="memoryManagerCard"' in html
        assert 'id="exportBackupBtn"' in html
        assert 'id="restoreBackupInput"' in html

        p = client.post("/api/dashboard/memories", json={"key": "lang_pref", "value": "C++ and Python", "category": "code"})
        assert p.status_code == 200 and p.json()["ok"] is True

        g = client.get("/api/dashboard/memories?q=C%2B%2B")
        assert g.status_code == 200
        assert g.json()["wal_mode"] == "wal"
        assert any(m["key"] == "lang_pref" for m in g.json()["memories"])

        exp = client.post("/api/dashboard/backup/export")
        assert exp.status_code == 200
        assert exp.content[:2] == b"PK"

        d = client.delete("/api/dashboard/memories/lang_pref")
        assert d.status_code == 200 and d.json()["ok"] is True
