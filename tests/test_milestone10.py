"""Milestone 10 tests: Vision OCR (Ollama/Gemini), self-only screen reading, and safe document reader."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from brain.config import Settings
from brain.team import CROSS_USER_FORBIDDEN_ACTIONS, TeamManager
from pc_agent.tools.study_helper import explain_my_screen, read_project_document


async def test_explain_my_screen_works_locally_with_ollama_and_gemini(tmp_path: Path) -> None:
    cfg = Settings(
        VISION_PROVIDER="ollama",
        OLLAMA_BASE_URL="http://localhost:11434",
        OLLAMA_VISION_MODEL="qwen3-vl:4b",
        GEMINI_API_KEY="test-gemini-key",
        JARVIS_DB_PATH=str(tmp_path / "m10.db"),
    )
    captured = {}

    def ollama_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured["model"] = body["model"]
        captured["has_image"] = bool(body["messages"][0]["images"])
        return httpx.Response(
            200,
            json={"message": {"content": "**Error**: Missing colon on line 12."}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ollama_handler)) as client:
        res_ollama = await explain_my_screen(
            "What is this Python error?",
            requester_owner="Vrush",
            target_owner="Vrush",
            capture_fn=lambda: b"\x89PNGfakepng",
            settings=cfg,
            vision_provider="ollama",
            http_client=client,
        )

    assert captured["model"] == "qwen3-vl:4b"
    assert captured["has_image"] is True
    assert res_ollama["provider"] == "ollama"
    assert "*" not in res_ollama["answer"]
    assert "Missing colon" in res_ollama["answer"]

    # Gemini vision provider
    class _FakeModels:
        def generate_content(self, model, contents):
            assert model == cfg.gemini_model
            assert len(contents) == 2
            return SimpleNamespace(text="हा सर्किट **ESP32** आणि INMP441 दाखवतो.")

    fake_gemini = SimpleNamespace(models=_FakeModels())
    res_gemini = await explain_my_screen(
        "हा डायग्राम काय आहे?",
        requester_owner="Vrush",
        target_owner="Vrush",
        capture_fn=lambda: b"\x89PNGfakepng",
        settings=cfg,
        vision_provider="gemini",
        genai_client=fake_gemini,
    )
    assert res_gemini["provider"] == "gemini"
    assert res_gemini["language"] == "mr"
    assert "*" not in res_gemini["answer"]


async def test_explain_my_screen_strictly_blocked_across_roommates(tmp_path: Path) -> None:
    assert "explain_my_screen" in CROSS_USER_FORBIDDEN_ACTIONS

    with pytest.raises(PermissionError, match="strictly blocked"):
        await explain_my_screen(
            "Read Aman's screen",
            requester_owner="Vrush",
            target_owner="Aman",
            capture_fn=lambda: b"SHOULD_NOT_RUN",
        )

    tm = TeamManager(tmp_path / "team.db")
    try:
        tm.register_device_direct(device_name="host_pc", owner_name="Vrush", role="host")
        tm.register_device_direct(device_name="aman_pc", owner_name="Aman", role="teammate")
        res = await tm.execute_cross_user_with_consent(
            requester=tm.get_device("host_pc"),  # type: ignore[arg-type]
            target=tm.get_device("aman_pc"),  # type: ignore[arg-type]
            action="explain_my_screen",
            description="Inspect Aman's screen",
            arguments={"question": "what is open"},
        )
        assert res["allowed"] is False
        assert res["status"] == "blocked"
    finally:
        tm.close()


def test_read_project_document_reads_txt_pdf_and_blocks_traversal(tmp_path: Path, monkeypatch) -> None:
    shared = tmp_path / "JarvisShared"
    shared.mkdir()
    outside = tmp_path / "private_notes.txt"
    outside.write_text("TOP SECRET", encoding="utf-8")

    # 1. Text/Markdown document inside JARVIS_SHARED_DIR
    doc_txt = shared / "pinout.md"
    doc_txt.write_text("# Wiring\nINMP441 SCK -> GPIO 3\nINMP441 WS -> GPIO 4\n", encoding="utf-8")
    res_txt = read_project_document("pinout.md", "Which pin is SCK?", shared_dir=shared)
    assert res_txt["extension"] == ".md"
    assert "GPIO 3" in res_txt["content"]

    # 2. PDF document inside JARVIS_SHARED_DIR (mocked pypdf.PdfReader)
    doc_pdf = shared / "report.pdf"
    doc_pdf.write_bytes(b"%PDF-1.4 fake")

    class _FakePage:
        def extract_text(self) -> str:
            return "Project deadline is Friday at 4 PM."

    class _FakePdfReader:
        def __init__(self, _path: str) -> None:
            self.pages = [_FakePage()]

    monkeypatch.setitem(sys.modules, "pypdf", SimpleNamespace(PdfReader=_FakePdfReader))
    res_pdf = read_project_document("report.pdf", "When is the deadline?", shared_dir=shared)
    assert res_pdf["extension"] == ".pdf"
    assert "Friday at 4 PM" in res_pdf["content"]

    # 3. Path traversal and absolute escapes MUST be blocked
    for bad_path in ("../private_notes.txt", "..\\private_notes.txt", str(outside)):
        with pytest.raises(PermissionError):
            read_project_document(bad_path, "Read secret", shared_dir=shared)
