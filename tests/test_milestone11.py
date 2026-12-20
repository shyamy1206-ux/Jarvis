"""Milestone 11 tests: rolling logs, watchdog crash recovery, clean shutdown, and Windows scripts."""

from __future__ import annotations

import logging
import threading
import time
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from pc_agent.tray_app import ManagedProcessWatchdog, setup_rolling_logger

ROOT = Path(__file__).resolve().parent.parent


def test_rolling_logger_creates_daily_rotating_file(tmp_path: Path) -> None:
    logger, log_path = setup_rolling_logger(tmp_path / "logs", "jarvis.log", logger_name="test.jarvis.m11")
    try:
        logger.info("hello milestone 11")
        assert log_path.is_file()
        assert "hello milestone 11" in log_path.read_text(encoding="utf-8")
        rotating = [h for h in logger.handlers if isinstance(h, TimedRotatingFileHandler)]
        assert len(rotating) == 1
        assert rotating[0].when.upper() == "MIDNIGHT"
    finally:
        for h in list(logger.handlers):
            logger.removeHandler(h)
            h.close()


def test_watchdog_restarts_crashed_process_and_logs_error(tmp_path: Path) -> None:
    logger, log_path = setup_rolling_logger(tmp_path / "logs", "jarvis.log", logger_name="test.jarvis.watchdog")
    attempts = {"count": 0}
    second_started = threading.Event()

    class _FakeProc:
        def __init__(self, pid: int, crash_immediately: bool) -> None:
            self.pid = pid
            self._crash = crash_immediately
            self._done = threading.Event()
            if crash_immediately:
                self._done.set()

        def poll(self):
            return 1 if self._done.is_set() else None

        def wait(self, timeout=None):
            self._done.wait(timeout=timeout)
            return 1 if self._crash else 0

        def terminate(self):
            self._done.set()

        def kill(self):
            self._done.set()

    def fake_popen(_cmd, **_kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return _FakeProc(pid=101, crash_immediately=True)
        second_started.set()
        return _FakeProc(pid=102, crash_immediately=False)

    wd = ManagedProcessWatchdog(
        name="brain",
        command=["fake-brain"],
        restart_delay_seconds=0.05,
        logger=logger,
        popen_factory=fake_popen,
    )
    try:
        wd.start()
        assert second_started.wait(timeout=2.0), "Watchdog did not restart crashed process"
        assert wd.restart_count >= 1
        wd.stop(timeout=2.0)
        assert wd.is_stopping is True
        content = log_path.read_text(encoding="utf-8")
        assert "Crashed unexpectedly" in content
        assert "Stopped cleanly" in content
    finally:
        for h in list(logger.handlers):
            logger.removeHandler(h)
            h.close()


def test_watchdog_clean_shutdown_does_not_restart(tmp_path: Path) -> None:
    logger = logging.getLogger("test.jarvis.clean")
    starts = {"count": 0}

    class _StayAliveProc:
        pid = 202

        def __init__(self) -> None:
            self._done = threading.Event()

        def poll(self):
            return 0 if self._done.is_set() else None

        def wait(self, timeout=None):
            self._done.wait(timeout=timeout)
            return 0

        def terminate(self):
            self._done.set()

        def kill(self):
            self._done.set()

    def fake_popen(_cmd, **_kwargs):
        starts["count"] += 1
        return _StayAliveProc()

    wd = ManagedProcessWatchdog(
        name="agent",
        command=["fake-agent"],
        restart_delay_seconds=0.05,
        logger=logger,
        popen_factory=fake_popen,
    )
    wd.start()
    time.sleep(0.05)
    wd.stop(timeout=2.0)
    assert starts["count"] == 1
    assert wd.restart_count == 0


def test_autostart_and_roommate_scripts_exist() -> None:
    install_ps = (ROOT / "scripts/install_autostart.ps1").read_text(encoding="utf-8")
    assert "pythonw.exe" in install_ps
    assert "JARVIS.lnk" in install_ps

    remove_ps = (ROOT / "scripts/remove_autostart.ps1").read_text(encoding="utf-8")
    assert "JARVIS.lnk" in remove_ps

    join_bat = (ROOT / "scripts/join_roommate.bat").read_text(encoding="utf-8")
    assert "setup_roommate.ps1" in join_bat

    setup_ps = (ROOT / "scripts/setup_roommate.ps1").read_text(encoding="utf-8")
    assert "ProjectFiles" in setup_ps
    assert "ollama" not in setup_ps.lower() or "no ollama" in setup_ps.lower()
    assert "--teammate" in setup_ps

    tray_src = (ROOT / "pc_agent/tray_app.py").read_text(encoding="utf-8")
    for label in (
        "Open Jarvis Dashboard",
        "Restart Jarvis Brain",
        "View Logs",
        "Quit Jarvis",
    ):
        assert label in tray_src
