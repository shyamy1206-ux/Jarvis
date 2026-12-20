"""Milestone 11: Windows system tray launcher with rolling logs and auto-restart watchdog."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import webbrowser
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Any, Callable

from pc_agent.consent import PauseController
from pc_agent.gestures import GestureController

DASHBOARD_URL = "http://127.0.0.1:8000/dashboard"
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def setup_rolling_logger(
    log_dir: str | Path = "logs",
    filename: str = "jarvis.log",
    *,
    logger_name: str = "jarvis.tray",
    backup_count: int = 7,
) -> tuple[logging.Logger, Path]:
    """Configure a daily rolling file logger writing to logs/jarvis.log."""
    target_dir = Path(log_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    log_path = target_dir / filename

    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    # Remove stale handlers pointing to old paths during tests/restarts
    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        try:
            existing.close()
        except Exception:  # noqa: BLE001
            pass

    handler = TimedRotatingFileHandler(
        str(log_path),
        when="midnight",
        interval=1,
        backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(handler)
    return logger, log_path


class ManagedProcessWatchdog:
    """Supervises a background subprocess and auto-restarts it on unexpected crashes."""

    def __init__(
        self,
        *,
        name: str,
        command: list[str],
        cwd: str | Path | None = None,
        restart_delay_seconds: float = 3.0,
        logger: logging.Logger | None = None,
        popen_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.name = name
        self.command = list(command)
        self.cwd = str(cwd) if cwd else None
        self.restart_delay_seconds = restart_delay_seconds
        self.logger = logger or logging.getLogger("jarvis.tray")
        self._popen_factory = popen_factory or subprocess.Popen

        self._stop_event = threading.Event()
        self._restart_event = threading.Event()
        self._proc_lock = threading.Lock()
        self._process: Any | None = None
        self._thread: threading.Thread | None = None
        self.restart_count = 0

    @property
    def is_stopping(self) -> bool:
        return self._stop_event.is_set()

    def start(self) -> None:
        """Start the background watchdog loop in a daemon thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name=f"watchdog-{self.name}", daemon=True)
        self._thread.start()

    def restart(self) -> None:
        """Request a clean restart of the supervised process."""
        self.logger.info("[%s] Manual restart requested.", self.name)
        self._restart_event.set()
        self._terminate_current()

    def stop(self, timeout: float = 5.0) -> None:
        """Signal shutdown, terminate child process, and join watchdog thread."""
        self.logger.info("[%s] Shutdown requested.", self.name)
        self._stop_event.set()
        self._restart_event.clear()
        self._terminate_current()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _terminate_current(self) -> None:
        with self._proc_lock:
            proc = self._process
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:  # noqa: BLE001
                    proc.kill()
        except Exception as exc:  # noqa: BLE001
            self.logger.debug("[%s] Terminate error: %s", self.name, exc)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                proc = self._popen_factory(
                    self.command,
                    cwd=self.cwd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=CREATE_NO_WINDOW,
                )
            except Exception as exc:  # noqa: BLE001
                self.logger.error("[%s] Failed to start process: %s", self.name, exc)
                if self._stop_event.wait(self.restart_delay_seconds):
                    break
                self.restart_count += 1
                continue

            with self._proc_lock:
                self._process = proc

            self.logger.info("[%s] Started (pid=%s)", self.name, getattr(proc, "pid", "unknown"))
            exit_code = proc.wait()

            with self._proc_lock:
                self._process = None

            if self._stop_event.is_set():
                self.logger.info("[%s] Stopped cleanly.", self.name)
                break

            if self._restart_event.is_set():
                self._restart_event.clear()
                self.restart_count += 1
                self.logger.info("[%s] Restarting now...", self.name)
                continue

            self.restart_count += 1
            self.logger.error(
                "[%s] Crashed unexpectedly with exit code %s. Restarting in %.1fs...",
                self.name,
                exit_code,
                self.restart_delay_seconds,
            )
            if self._stop_event.wait(self.restart_delay_seconds):
                break


def build_tray_icon_image(*, paused: bool = False) -> Any:
    """Create a clean minimal blue-and-white JARVIS tray icon image via Pillow."""
    from PIL import Image, ImageDraw

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    fill = (148, 163, 184, 255) if paused else (37, 99, 235, 255)  # Slate when paused, crisp blue when active
    draw.ellipse((4, 4, size - 4, size - 4), fill=fill)
    draw.ellipse((18, 18, size - 18, size - 18), fill=(255, 255, 255, 255))
    draw.ellipse((26, 26, size - 26, size - 26), fill=fill)
    return img


class JarvisTrayApp:
    """Windows taskbar notification-area launcher supervising Brain + PC Agent."""

    def __init__(
        self,
        *,
        project_root: str | Path | None = None,
        dashboard_url: str = DASHBOARD_URL,
        teammate_mode: bool = False,
    ) -> None:
        self.project_root = Path(project_root or Path(__file__).resolve().parent.parent)
        self.dashboard_url = dashboard_url
        self.teammate_mode = teammate_mode
        self.pause = PauseController(initial_paused=False)
        self.gestures = GestureController()  # Privacy default: strictly OFF
        self.field_mode_enabled = False
        self.logger, self.log_path = setup_rolling_logger(self.project_root / "logs", "jarvis.log")

        py = sys.executable
        self.brain_watchdog: ManagedProcessWatchdog | None = None
        if not teammate_mode:
            self.brain_watchdog = ManagedProcessWatchdog(
                name="brain",
                command=[py, "-m", "uvicorn", "brain.server:app", "--host", "0.0.0.0", "--port", "8000"],
                cwd=self.project_root,
                restart_delay_seconds=3.0,
                logger=self.logger,
            )
        self.agent_watchdog = ManagedProcessWatchdog(
            name="pc_agent",
            command=[py, "-m", "pc_agent.client"],
            cwd=self.project_root,
            restart_delay_seconds=3.0,
            logger=self.logger,
        )
        self._icon: Any | None = None

    def open_dashboard(self) -> None:
        webbrowser.open(self.dashboard_url)

    def toggle_pause(self) -> bool:
        paused = self.pause.toggle()
        self.logger.info("Status toggled to %s", "Paused" if paused else "Listening")
        if self._icon is not None:
            try:
                self._icon.icon = build_tray_icon_image(paused=paused)
                self._icon.update_menu()
            except Exception:  # noqa: BLE001
                pass
        return paused

    def toggle_gesture_mode(self) -> bool:
        result = self.gestures.toggle()
        active = bool(result.get("camera_active"))
        if result.get("ok"):
            self.logger.info("Gesture Mode toggled to %s", "ON (Webcam Active)" if active else "OFF")
        else:
            self.logger.warning("Gesture Mode failed to toggle: %s", result.get("error"))
        if self._icon is not None:
            try:
                self._icon.update_menu()
            except Exception:  # noqa: BLE001
                pass
        return active

    def toggle_field_mode(self) -> bool:
        self.field_mode_enabled = not self.field_mode_enabled
        try:
            import httpx

            httpx.post("http://127.0.0.1:8000/api/dashboard/field-mode", json={"enabled": self.field_mode_enabled}, timeout=3.0)
        except Exception as exc:  # noqa: BLE001
            self.logger.debug("Field mode toggle request failed: %s", exc)
        return self.field_mode_enabled

    def restart_brain(self) -> None:
        if self.brain_watchdog is not None:
            self.brain_watchdog.restart()

    def view_logs(self) -> None:
        if sys.platform == "win32":
            subprocess.Popen(["notepad.exe", str(self.log_path)])
        else:
            webbrowser.open(self.log_path.resolve().as_uri())

    def shutdown(self) -> None:
        self.gestures.stop()
        if self.brain_watchdog is not None:
            self.brain_watchdog.stop()
        self.agent_watchdog.stop()
        if self._icon is not None:
            self._icon.stop()

    def run(self) -> None:
        try:
            import pystray
        except ImportError as exc:
            raise RuntimeError(
                "System tray launcher requires 'pystray' and 'Pillow'. "
                "Install them via: pip install pystray Pillow"
            ) from exc

        if self.brain_watchdog is not None:
            self.brain_watchdog.start()
        self.agent_watchdog.start()

        def _status_label(_item: Any) -> str:
            return "Status: Paused (Click to Resume)" if self.pause.is_paused else "Status: Listening (Click to Pause)"

        def _gesture_label(_item: Any) -> str:
            return (
                "Gesture Mode: ON — Webcam Active (Click to Stop)"
                if self.gestures.camera_active
                else "Gesture Mode: OFF (Click to Enable)"
            )

        def _field_label(_item: Any) -> str:
            return "Field Mode: ON (Click to Exit)" if self.field_mode_enabled else "Field Mode: OFF (Click for Hotspot QR)"

        menu = pystray.Menu(
            pystray.MenuItem("Open Jarvis Dashboard", lambda _i, _it: self.open_dashboard(), default=True),
            pystray.MenuItem(_status_label, lambda _i, _it: self.toggle_pause()),
            pystray.MenuItem(_gesture_label, lambda _i, _it: self.toggle_gesture_mode()),
            pystray.MenuItem(_field_label, lambda _i, _it: self.toggle_field_mode()),
            pystray.MenuItem("Restart Jarvis Brain", lambda _i, _it: self.restart_brain()),
            pystray.MenuItem("View Logs", lambda _i, _it: self.view_logs()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Jarvis", lambda _i, _it: self.shutdown()),
        )
        self._icon = pystray.Icon("JARVIS", build_tray_icon_image(paused=False), "JARVIS Assistant", menu)
        self._icon.run()


def main() -> int:
    teammate = "--teammate" in sys.argv
    app = JarvisTrayApp(teammate_mode=teammate)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
