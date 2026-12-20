"""Milestone 16: Quiet watchdog folder watcher keeping ProjectKnowledgeBase synced."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from brain.knowledge_base import ProjectKnowledgeBase, is_indexable_file

logger = logging.getLogger(__name__)


class ProjectFolderEventHandler:
    """Handles created, modified, and deleted file events strictly inside JARVIS_SHARED_DIR."""

    def __init__(
        self,
        *,
        shared_dir: str | Path,
        knowledge_base: ProjectKnowledgeBase,
        default_scope: str = "team",
    ) -> None:
        self.shared_dir = Path(shared_dir).expanduser().resolve()
        self.kb = knowledge_base
        self.default_scope = default_scope

    def _relative_if_safe(self, raw_path: str) -> str | None:
        try:
            candidate = Path(raw_path).expanduser().resolve()
            if not candidate.is_relative_to(self.shared_dir):
                return None
            if not is_indexable_file(candidate):
                return None
            return candidate.relative_to(self.shared_dir).as_posix()
        except Exception:  # noqa: BLE001
            return None

    def handle_upsert(self, raw_path: str, *, scope: str | None = None) -> dict[str, Any] | None:
        rel = self._relative_if_safe(raw_path)
        if rel is None:
            return None
        try:
            return self.kb.index_file(
                rel,
                shared_dir=self.shared_dir,
                scope=scope or self.default_scope,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to index '%s': %s", rel, exc)
            return None

    def handle_delete(self, raw_path: str) -> int:
        try:
            candidate = Path(raw_path).expanduser().resolve()
            if not candidate.is_relative_to(self.shared_dir):
                return 0
            rel = candidate.relative_to(self.shared_dir).as_posix()
            return self.kb.remove_file(rel)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to remove '%s' from index: %s", raw_path, exc)
            return 0


class ProjectFolderWatcher:
    """Background watchdog Observer monitoring JARVIS_SHARED_DIR for doc/code changes."""

    def __init__(
        self,
        *,
        shared_dir: str | Path,
        knowledge_base: ProjectKnowledgeBase,
        default_scope: str = "team",
    ) -> None:
        self.shared_dir = Path(shared_dir).expanduser().resolve()
        self.shared_dir.mkdir(parents=True, exist_ok=True)
        self.handler = ProjectFolderEventHandler(
            shared_dir=self.shared_dir,
            knowledge_base=knowledge_base,
            default_scope=default_scope,
        )
        self._observer: Any | None = None

    def scan_existing(self) -> list[dict[str, Any]]:
        """Initial one-time scan indexing existing supported files inside JARVIS_SHARED_DIR."""
        indexed: list[dict[str, Any]] = []
        for entry in sorted(self.shared_dir.rglob("*")):
            if entry.is_file():
                res = self.handler.handle_upsert(str(entry))
                if res is not None:
                    indexed.append(res)
        return indexed

    def start(self) -> None:
        """Start watchdog background observer (raises clearly if watchdog isn't installed)."""
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except ImportError as exc:
            raise RuntimeError(
                "Auto folder watching requires 'watchdog'. Install via: pip install watchdog"
            ) from exc

        parent_handler = self.handler

        class _WDAdapter(FileSystemEventHandler):
            def on_created(self, event) -> None:
                if not event.is_directory:
                    parent_handler.handle_upsert(str(event.src_path))

            def on_modified(self, event) -> None:
                if not event.is_directory:
                    parent_handler.handle_upsert(str(event.src_path))

            def on_deleted(self, event) -> None:
                if not event.is_directory:
                    parent_handler.handle_delete(str(event.src_path))

            def on_moved(self, event) -> None:
                if not event.is_directory:
                    parent_handler.handle_delete(str(event.src_path))
                    parent_handler.handle_upsert(str(event.dest_path))

        observer = Observer()
        observer.schedule(_WDAdapter(), str(self.shared_dir), recursive=True)
        observer.start()
        self._observer = observer
        logger.info("Watching JARVIS_SHARED_DIR for Project Library updates: %s", self.shared_dir)

    def stop(self) -> None:
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=5)
            self._observer = None
