"""Milestone 26: Automatic daily rolling ZIP backup (NEVER includes .env or secret files)."""

from __future__ import annotations

import logging
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_KEEP_BACKUPS = 7
FORBIDDEN_BACKUP_NAMES = frozenset(
    {".env", ".env.local", ".env.production", "config.h", "credentials.json", "keystore.properties"}
)
FORBIDDEN_BACKUP_SUFFIXES = (".jks", ".keystore", ".pem", ".key")


def create_backup_zip(
    *,
    backup_dir: str | Path = "backups",
    files_to_backup: list[str | Path] | None = None,
    keep_last: int = DEFAULT_KEEP_BACKUPS,
    date_label: str | None = None,
) -> dict[str, Any]:
    """Create backups/jarvis_backup_YYYY-MM-DD.zip excluding secrets, and prune beyond keep_last."""
    target_dir = Path(backup_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = date_label or datetime.now(IST).strftime("%Y-%m-%d")
    zip_path = target_dir / f"jarvis_backup_{stamp}.zip"

    candidates = files_to_backup or [
        "data/jarvis_memory.db",
        "scenes.json",
        "personas.json",
    ]

    included: list[str] = []
    skipped_secrets: list[str] = []

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in candidates:
            fp = Path(item)
            name_lower = fp.name.lower()
            if (
                name_lower in FORBIDDEN_BACKUP_NAMES
                or name_lower.startswith(".env")
                or name_lower.endswith(FORBIDDEN_BACKUP_SUFFIXES)
            ):
                skipped_secrets.append(fp.name)
                continue
            if not fp.is_file():
                continue
            zf.write(fp, arcname=fp.name)
            included.append(fp.name)

    # Prune old backups beyond keep_last
    all_zips = sorted(target_dir.glob("jarvis_backup_*.zip"), key=lambda p: p.name)
    pruned: list[str] = []
    while len(all_zips) > max(1, keep_last):
        oldest = all_zips.pop(0)
        try:
            oldest.unlink()
            pruned.append(oldest.name)
        except OSError as exc:
            logger.warning("Could not prune backup %s: %s", oldest, exc)

    return {
        "ok": True,
        "backup_path": str(zip_path),
        "included_files": included,
        "skipped_secrets": skipped_secrets,
        "pruned_backups": pruned,
        "retained_count": len(all_zips),
    }
