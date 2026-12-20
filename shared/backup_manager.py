"""One-click secret-free Brain Backup & Restore using SQLite's online ``.backup()`` API.

Packages:
- Safe WAL-consistent snapshot of ``jarvis_memory.db`` (via ``Connection.backup``)
- Custom ``skills/`` directory contents
- Non-secret preferences from ``settings.json`` (API keys & tokens strictly stripped)
- ``backup_manifest.json`` metadata

Explicitly excludes ``.env*``, keystores, private keys, and raw credentials.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

logger = logging.getLogger(__name__)

SECRET_SETTINGS_KEYS = frozenset(
    {
        "gemini_api_key",
        "sarvam_api_key",
        "jarvis_auth_token",
        "jarvis_guest_token",
        "ntfy_token",
        "hass_token",
    }
)
FORBIDDEN_ARCHIVE_NAMES = frozenset(
    {
        ".env",
        "config.h",
        "credentials.json",
        "keystore.properties",
    }
)
FORBIDDEN_SUFFIXES = (".jks", ".keystore", ".pem", ".key")


def _is_forbidden_filename(name: str) -> bool:
    low = (name or "").lower()
    if low in FORBIDDEN_ARCHIVE_NAMES:
        return True
    if low.startswith(".env."):
        return True
    if low.endswith(FORBIDDEN_SUFFIXES):
        return True
    return False


def _safe_snapshot_sqlite(src_db: Path, dst_db: Path) -> None:
    """Create a crash-safe SQLite snapshot using the online ``.backup()`` API (WAL-safe)."""
    src = sqlite3.connect(f"file:{src_db.resolve().as_posix()}?mode=ro", uri=True, timeout=10.0)
    dst = sqlite3.connect(str(dst_db), timeout=10.0)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _sanitize_settings(raw_settings: dict[str, Any]) -> dict[str, Any]:
    cleaned = dict(raw_settings)
    for k in SECRET_SETTINGS_KEYS:
        if k in cleaned:
            cleaned[k] = ""
    return cleaned


def export_brain_backup(
    output_zip_path: str | Path,
    *,
    db_path: str | Path | None = None,
    skills_dir: str | Path | None = None,
    settings_path: str | Path | None = None,
) -> dict[str, Any]:
    """Export SQLite memory, custom skills, and non-secret preferences to a portable ``.zip``."""
    out_zip = Path(output_zip_path)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    included: list[str] = []

    with tempfile.TemporaryDirectory(prefix="jarvis_backup_") as tmp_dir:
        tmp = Path(tmp_dir)
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            # 1. Safe WAL-consistent SQLite backup
            if db_path is not None:
                src_db = Path(db_path)
                if src_db.is_file():
                    snap_db = tmp / "jarvis_memory.db"
                    _safe_snapshot_sqlite(src_db, snap_db)
                    zf.write(snap_db, arcname="jarvis_memory.db")
                    included.append("jarvis_memory.db")

            # 2. Sanitized non-secret preferences
            if settings_path is not None:
                sp = Path(settings_path)
                if sp.is_file():
                    try:
                        raw = json.loads(sp.read_text(encoding="utf-8"))
                        if isinstance(raw, dict):
                            sanitized = _sanitize_settings(raw)
                            zf.writestr(
                                "settings_preferences.json",
                                json.dumps(sanitized, indent=2, ensure_ascii=False),
                            )
                            included.append("settings_preferences.json")
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Skipping unreadable settings.json during backup: %s", exc)

            # 3. Custom skills/ directory (excluding secret files)
            if skills_dir is not None:
                sk_root = Path(skills_dir)
                if sk_root.is_dir():
                    for fp in sorted(sk_root.rglob("*")):
                        if not fp.is_file():
                            continue
                        if _is_forbidden_filename(fp.name):
                            continue
                        if "__pycache__" in fp.parts or fp.suffix.lower() in {".pyc", ".pyo"}:
                            continue
                        arc = f"skills/{fp.relative_to(sk_root).as_posix()}"
                        zf.write(fp, arcname=arc)
                        included.append(arc)

            # 4. Manifest metadata
            manifest = {
                "format": "jarvis_brain_backup",
                "version": 1,
                "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "secrets_excluded": True,
                "files": included,
            }
            zf.writestr("backup_manifest.json", json.dumps(manifest, indent=2))

    return {
        "ok": True,
        "backup_path": str(out_zip),
        "included_files": included,
        "secrets_excluded": True,
    }


def _validate_archive_member(name: str) -> PurePosixPath | None:
    if not name or "\x00" in name:
        return None
    norm = name.replace("\\", "/")
    pp = PurePosixPath(norm)
    if pp.is_absolute() or ".." in pp.parts:
        raise ValueError(f"Unsafe path in backup archive blocked: {name}")
    if _is_forbidden_filename(pp.name):
        return None
    return pp


def restore_brain_backup(
    backup_zip_path: str | Path,
    *,
    db_path: str | Path | None = None,
    skills_dir: str | Path | None = None,
    settings_path: str | Path | None = None,
) -> dict[str, Any]:
    """Safely restore SQLite memory, custom skills, and non-secret preferences from a ``.zip``.

    Preserves any existing local API keys / auth tokens inside ``settings.json``.
    """
    src_zip = Path(backup_zip_path)
    if not src_zip.is_file():
        raise FileNotFoundError(f"Backup archive not found: {src_zip}")

    restored: list[str] = []
    with zipfile.ZipFile(src_zip, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            pp = _validate_archive_member(info.filename)
            if pp is None:
                continue
            rel = pp.as_posix()

            if rel == "jarvis_memory.db" and db_path is not None:
                target_db = Path(db_path)
                target_db.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
                    tmp_path = Path(tf.name)
                try:
                    tmp_path.write_bytes(zf.read(info.filename))
                    # Validate SQLite integrity before overwriting active DB
                    conn = sqlite3.connect(str(tmp_path))
                    try:
                        check = conn.execute("PRAGMA integrity_check;").fetchone()
                        if not check or str(check[0]).lower() != "ok":
                            raise ValueError("Backup SQLite database failed integrity check.")
                    finally:
                        conn.close()
                    shutil.move(str(tmp_path), str(target_db))
                    restored.append("jarvis_memory.db")
                finally:
                    if tmp_path.exists():
                        tmp_path.unlink(missing_ok=True)

            elif rel == "settings_preferences.json" and settings_path is not None:
                sp = Path(settings_path)
                incoming = json.loads(zf.read(info.filename).decode("utf-8"))
                if not isinstance(incoming, dict):
                    continue
                sanitized_in = _sanitize_settings(incoming)
                existing: dict[str, Any] = {}
                if sp.is_file():
                    try:
                        loaded = json.loads(sp.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            existing = loaded
                    except Exception:  # noqa: BLE001
                        existing = {}
                # Merge preferences while strictly preserving local secrets
                merged = dict(existing)
                for k, v in sanitized_in.items():
                    if k in SECRET_SETTINGS_KEYS:
                        continue
                    merged[k] = v
                sp.parent.mkdir(parents=True, exist_ok=True)
                sp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
                restored.append("settings_preferences.json")

            elif rel.startswith("skills/") and skills_dir is not None:
                sk_root = Path(skills_dir).resolve()
                sub_rel = Path(*pp.parts[1:])
                dest = (sk_root / sub_rel).resolve()
                if not dest.is_relative_to(sk_root):
                    raise ValueError(f"Skill path escapes skills directory: {rel}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(info.filename))
                restored.append(rel)

    return {"ok": True, "restored_files": restored}
