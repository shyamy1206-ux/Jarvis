"""Self-healing background server health watchdog with rotated crash logs."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable

import httpx

from pc_agent.tray_app import setup_rolling_logger
from shared.app_paths import get_logs_dir

DEFAULT_HEALTH_INTERVAL_SECONDS = 30.0
DEFAULT_HEALTH_TIMEOUT_SECONDS = 3.0
DEFAULT_FAILURE_THRESHOLD = 2


def default_health_probe(host: str, port: int, timeout_seconds: float = DEFAULT_HEALTH_TIMEOUT_SECONDS) -> bool:
    """Return True if the FastAPI Brain server answers ``/health`` with HTTP 200 ok."""
    url = f"http://{host}:{int(port)}/health"
    try:
        resp = httpx.get(url, timeout=timeout_seconds)
        if resp.status_code != 200:
            return False
        data = resp.json()
        return data.get("status") == "ok"
    except Exception:  # noqa: BLE001
        return False


class ServerHealthWatchdog:
    """Monitors Brain server health every 30s and auto-restarts if unresponsive.

    Writes clean rotated crash logs under ``%LOCALAPPDATA%\\Jarvis\\logs\\``
    (in packaged builds) or ``logs/`` (in dev mode).
    """

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8000,
        on_restart: Callable[[], None],
        interval_seconds: float = DEFAULT_HEALTH_INTERVAL_SECONDS,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        restart_cooldown_seconds: float = 10.0,
        health_probe: Callable[[str, int], bool] | None = None,
        crash_log_dir: str | Path | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.on_restart = on_restart
        self.interval_seconds = max(0.05, float(interval_seconds))
        self.failure_threshold = max(1, int(failure_threshold))
        self.restart_cooldown_seconds = max(0.0, float(restart_cooldown_seconds))
        self._health_probe = health_probe or default_health_probe

        if logger is not None:
            self.logger = logger
            self.crash_log_path = Path(crash_log_dir or get_logs_dir()) / "crash.log"
        else:
            log_dir = Path(crash_log_dir) if crash_log_dir is not None else get_logs_dir()
            self.logger, self.crash_log_path = setup_rolling_logger(
                log_dir,
                "crash.log",
                logger_name="jarvis.watchdog",
                backup_count=14,
            )

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.consecutive_failures = 0
        self.restart_count = 0
        self._last_restart_ts = 0.0

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def check_once(self) -> bool:
        """Perform a single health check and restart if failures hit threshold."""
        healthy = bool(self._health_probe(self.host, self.port))
        if healthy:
            self.consecutive_failures = 0
            return True

        self.consecutive_failures += 1
        self.logger.warning(
            "Brain server health check failed (%d/%d) on http://%s:%d/health",
            self.consecutive_failures,
            self.failure_threshold,
            self.host,
            self.port,
        )
        if self.consecutive_failures >= self.failure_threshold:
            now = time.monotonic()
            if (now - self._last_restart_ts) >= self.restart_cooldown_seconds or self._last_restart_ts == 0.0:
                self._last_restart_ts = now
                self.consecutive_failures = 0
                self.restart_count += 1
                self.logger.error(
                    "Brain server unresponsive — triggering automatic restart #%d.",
                    self.restart_count,
                )
                try:
                    self.on_restart()
                except Exception as exc:  # noqa: BLE001
                    self.logger.exception("Automatic Brain restart failed: %s", exc)
        return False

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="jarvis-server-watchdog",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._thread = None

    def _loop(self) -> None:
        while not self._stop_event.wait(self.interval_seconds):
            self.check_once()
