"""Safe shared-folder file listing, reading, and writing locked to JARVIS_SHARED_DIR."""

from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Any

MAX_TRANSFER_BYTES = 25 * 1024 * 1024  # 25 MB safety limit per transfer


def get_shared_dir(override: str | Path | None = None) -> Path:
    """Resolve the single dedicated JARVIS_SHARED_DIR folder."""
    raw = str(override) if override is not None else os.getenv("JARVIS_SHARED_DIR", "").strip()
    if not raw:
        raw = str(Path.cwd() / "data" / "shared")
    root = Path(raw).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def resolve_safe_shared_path(filename: str, *, shared_dir: str | Path | None = None) -> Path:
    """Resolve filename strictly inside JARVIS_SHARED_DIR, rejecting any traversal."""
    cleaned = (filename or "").strip()
    if not cleaned:
        raise ValueError("Filename must not be empty.")
    if "\x00" in cleaned:
        raise PermissionError("Invalid null byte in filename.")

    root = get_shared_dir(shared_dir)
    candidate_input = Path(cleaned)
    if candidate_input.is_absolute():
        raise PermissionError(f"Absolute paths are forbidden outside JARVIS_SHARED_DIR: '{cleaned}'.")

    # Normalize backslashes so Windows/POSIX traversal attempts are both caught
    normalized = cleaned.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p]
    if any(p == ".." for p in parts):
        raise PermissionError(f"Path traversal is forbidden: '{cleaned}'.")

    resolved = (root / normalized).resolve()
    if not resolved.is_relative_to(root):
        raise PermissionError(f"Access outside JARVIS_SHARED_DIR is forbidden: '{cleaned}'.")
    return resolved


def list_shared_files(*, shared_dir: str | Path | None = None) -> dict[str, Any]:
    """SAFE: List files inside JARVIS_SHARED_DIR only."""
    root = get_shared_dir(shared_dir)
    files: list[dict[str, Any]] = []
    for entry in sorted(root.rglob("*")):
        if entry.is_file() and entry.resolve().is_relative_to(root):
            rel = entry.resolve().relative_to(root).as_posix()
            stat = entry.stat()
            files.append({"name": rel, "size_bytes": stat.st_size})
    return {"shared_dir": str(root), "files": files}


def read_shared_file(filename: str, *, shared_dir: str | Path | None = None) -> dict[str, Any]:
    """Read a file strictly inside JARVIS_SHARED_DIR as base64 bytes for transfer."""
    target = resolve_safe_shared_path(filename, shared_dir=shared_dir)
    if not target.is_file():
        raise FileNotFoundError(f"Shared file not found: '{filename}'.")
    size = target.stat().st_size
    if size > MAX_TRANSFER_BYTES:
        raise ValueError(f"File '{filename}' exceeds max transfer size ({MAX_TRANSFER_BYTES} bytes).")
    data = target.read_bytes()
    return {
        "filename": target.relative_to(get_shared_dir(shared_dir)).as_posix(),
        "size_bytes": len(data),
        "content_base64": base64.b64encode(data).decode("ascii"),
    }


def write_shared_file(
    filename: str,
    content_base64: str,
    *,
    shared_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Write base64 content strictly inside JARVIS_SHARED_DIR."""
    target = resolve_safe_shared_path(filename, shared_dir=shared_dir)
    data = base64.b64decode(content_base64)
    if len(data) > MAX_TRANSFER_BYTES:
        raise ValueError(f"Payload exceeds max transfer size ({MAX_TRANSFER_BYTES} bytes).")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return {
        "filename": target.relative_to(get_shared_dir(shared_dir)).as_posix(),
        "size_bytes": len(data),
        "path": str(target),
    }
