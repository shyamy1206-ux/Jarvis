"""Milestone 10: On-demand screen explanation (self-device only) and safe document reader."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Callable

from brain.config import Settings
from brain.vision import analyze_image
from pc_agent.tools.file_share import resolve_safe_shared_path

SUPPORTED_DOC_EXTENSIONS = {".pdf", ".txt", ".md", ".docx"}
MAX_DOC_CHARS = 12000


def capture_active_screen_png() -> bytes:
    """Capture a single PNG screenshot on explicit user request (never runs in background)."""
    try:
        import pyautogui
    except ImportError as exc:
        raise RuntimeError(
            "Screen capture requires 'PyAutoGUI' (and Pillow). Install via: pip install PyAutoGUI pillow"
        ) from exc

    img = pyautogui.screenshot()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def explain_my_screen(
    question: str,
    *,
    requester_owner: str = "host",
    target_owner: str = "host",
    capture_fn: Callable[[], bytes] | None = None,
    settings: Settings | None = None,
    vision_provider: str | None = None,
    http_client: Any | None = None,
    genai_client: Any | None = None,
) -> dict[str, Any]:
    """SAFE (Host/self-device ONLY): Explain the user's active screen via brain/vision.py.

    Strictly refuses if requester_owner != target_owner (cross-user screen capture blocked).
    """
    req_owner = (requester_owner or "").strip().lower()
    tgt_owner = (target_owner or "").strip().lower()
    if not req_owner or req_owner != tgt_owner:
        raise PermissionError(
            "explain_my_screen is strictly blocked across different users' devices."
        )

    capture = capture_fn or capture_active_screen_png
    image_bytes = capture()
    analysis = await analyze_image(
        image_bytes,
        question,
        settings=settings,
        provider=vision_provider,
        http_client=http_client,
        genai_client=genai_client,
        mime_type="image/png",
    )
    return {
        "question": question,
        "provider": analysis["provider"],
        "model": analysis["model"],
        "language": analysis["language"],
        "answer": analysis["answer"],
    }


def extract_document_text(file_path: Path) -> str:
    """Extract readable text from .pdf, .txt, .md, or .docx files."""
    ext = file_path.suffix.lower()
    if ext not in SUPPORTED_DOC_EXTENSIONS:
        raise ValueError(
            f"Unsupported document type '{ext}'. Allowed: {', '.join(sorted(SUPPORTED_DOC_EXTENSIONS))}."
        )

    if ext in {".txt", ".md"}:
        return file_path.read_text(encoding="utf-8", errors="replace").strip()

    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError("Reading PDF files requires 'pypdf'. Install via: pip install pypdf") from exc
        reader = PdfReader(str(file_path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        return "\n\n".join(p for p in pages if p).strip()

    if ext == ".docx":
        try:
            import docx
        except ImportError as exc:
            raise RuntimeError(
                "Reading DOCX files requires 'python-docx'. Install via: pip install python-docx"
            ) from exc
        document = docx.Document(str(file_path))
        return "\n".join(p.text.strip() for p in document.paragraphs if p.text.strip()).strip()

    raise ValueError(f"Unsupported extension: {ext}")


def read_project_document(
    filename: str,
    question: str = "Summarize the key points of this document.",
    *,
    shared_dir: str | Path | None = None,
) -> dict[str, Any]:
    """SAFE: Read a .pdf/.txt/.md/.docx file strictly inside JARVIS_SHARED_DIR."""
    safe_path = resolve_safe_shared_path(filename, shared_dir=shared_dir)
    if not safe_path.is_file():
        raise FileNotFoundError(f"Document not found in JARVIS_SHARED_DIR: '{filename}'.")

    text = extract_document_text(safe_path)
    if not text:
        raise RuntimeError(f"No extractable text found in '{filename}'.")

    clipped = text[:MAX_DOC_CHARS]
    lines = [line.strip() for line in clipped.splitlines() if line.strip()]
    preview = " ".join(lines[:5])[:500]
    return {
        "filename": filename.strip(),
        "extension": safe_path.suffix.lower(),
        "question": question,
        "char_count": len(text),
        "truncated": len(text) > MAX_DOC_CHARS,
        "preview": preview,
        "content": clipped,
    }
