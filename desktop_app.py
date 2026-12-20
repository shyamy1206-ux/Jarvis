"""Unified native Windows Desktop App entry point for JARVIS.

Double-click (via pythonw.exe or PyInstaller) to run JARVIS with zero PowerShell windows:
1. Checks if 127.0.0.1:8000 is already running; if so, brings the existing JARVIS
   window to the front (including restoring from the system tray) and exits cleanly.
2. Starts the FastAPI Brain server (``brain.server:app``) silently in a background thread.
3. Opens the Jarvis Dashboard inside a native Windows WebView2 window (``pywebview``).
4. Runs the Windows system tray icon (``pystray``), optional Floating Voice Orb,
   and ``Alt + J`` Smart Clipboard quick bar alongside it.
5. Closing the main window (``X``) hides Jarvis quietly into the system tray so
   voice commands and phone connections keep running; **Quit Jarvis** in the tray
   menu shuts down all background threads cleanly.
"""

from __future__ import annotations

import argparse
import ctypes
import logging
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import httpx

from brain.app_settings import AppSettingsStore
from pc_agent.consent import PauseController
from pc_agent.tray_app import build_tray_icon_image, setup_rolling_logger
from shared.app_paths import get_logs_dir, get_resource_path

# Heavy optional modules (orb_hud, quick_bar, watchdog, vision, audio, indexers)
# are lazy-loaded on first use so desktop_app.py launches fast.
DEFAULT_QUICK_BAR_HOTKEY = "alt+j"
DEFAULT_HEALTH_INTERVAL_SECONDS = 30.0


def _lazy_run_orb(**kwargs: Any) -> None:
    from pc_agent.orb_hud import run_tkinter_orb

    run_tkinter_orb(**kwargs)


def _lazy_register_hotkey(hotkey: str = DEFAULT_QUICK_BAR_HOTKEY, **kwargs: Any) -> bool:
    from pc_agent.quick_bar import register_quick_bar_hotkey

    return register_quick_bar_hotkey(hotkey, **kwargs)


def _lazy_unregister_hotkey(hotkey: str = DEFAULT_QUICK_BAR_HOTKEY) -> bool:
    from pc_agent.quick_bar import unregister_quick_bar_hotkey

    return unregister_quick_bar_hotkey(hotkey)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
APP_WINDOW_TITLE = "JARVIS"
ICON_RELATIVE_PATH = "pc_agent/assets/jarvis.ico"
_SW_SHOW = 5
_SW_RESTORE = 9
_WM_SETICON = 0x0080
_ICON_SMALL = 0
_ICON_BIG = 1
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010


def resolve_icon_path() -> Path:
    """Resolve ``pc_agent/assets/jarvis.ico`` safely in dev and PyInstaller builds."""
    return get_resource_path(ICON_RELATIVE_PATH)


def load_tray_icon(*, paused: bool = False) -> Any:
    """Load the crisp generated Jarvis .ico for the tray, dimming subtly when paused."""
    from PIL import Image, ImageEnhance

    icon_path = resolve_icon_path()
    if icon_path.is_file():
        img = Image.open(str(icon_path)).convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
        if paused:
            img = ImageEnhance.Color(img).enhance(0.15)
            img = ImageEnhance.Brightness(img).enhance(0.95)
        return img
    return build_tray_icon_image(paused=paused)


def is_port_in_use(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = 0.4) -> bool:
    """Return True if a TCP server is already accepting connections on ``host:port``."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def is_jarvis_healthy(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = 1.0) -> bool:
    """Return True if ``http://host:port/health`` responds with a healthy JARVIS Brain."""
    url = f"http://{host}:{int(port)}/health"
    try:
        resp = httpx.get(url, timeout=timeout)
        if resp.status_code != 200:
            return False
        data = resp.json()
        return data.get("status") == "ok" and data.get("service") == "jarvis-brain"
    except Exception:  # noqa: BLE001
        return False


def wait_for_server_ready(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    timeout: float = 20.0,
    poll_interval: float = 0.15,
    stop_event: threading.Event | None = None,
) -> bool:
    """Wait until the in-process FastAPI server responds cleanly on ``/health``."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if stop_event is not None and stop_event.is_set():
            return False
        if is_jarvis_healthy(host, port, timeout=0.6):
            return True
        if stop_event is not None:
            if stop_event.wait(poll_interval):
                return False
        else:
            time.sleep(poll_interval)
    return False


def bring_existing_window_to_front(window_title: str = APP_WINDOW_TITLE) -> bool:
    """Find an existing JARVIS window (even hidden in the tray) and bring it to front.

    Uses Win32 ``EnumWindows`` directly via ``ctypes`` so no extra dependency is needed.
    Returns True if a matching window was found and activated.
    """
    if sys.platform != "win32":
        return False

    try:
        user32 = ctypes.windll.user32
        found_hwnds: list[int] = []
        target = window_title.strip().lower()

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip().lower()
            if title == target or title.startswith(f"{target} —") or title.startswith(f"{target} -"):
                found_hwnds.append(hwnd)
                return False
            return True

        cb = WNDENUMPROC(_enum_cb)
        user32.EnumWindows(cb, 0)
        if not found_hwnds:
            return False

        hwnd = found_hwnds[0]
        user32.ShowWindow(hwnd, _SW_SHOW)
        user32.ShowWindow(hwnd, _SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:  # noqa: BLE001
        return False


def apply_window_icon_win32(window_title: str = APP_WINDOW_TITLE, icon_path: str | Path | None = None) -> bool:
    """Apply ``jarvis.ico`` to the native Win32 window titlebar and taskbar button."""
    if sys.platform != "win32":
        return False
    path = Path(icon_path) if icon_path is not None else resolve_icon_path()
    if not path.is_file():
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, window_title)
        if not hwnd:
            return False
        hicon_big = user32.LoadImageW(None, str(path), _IMAGE_ICON, 48, 48, _LR_LOADFROMFILE)
        hicon_small = user32.LoadImageW(None, str(path), _IMAGE_ICON, 16, 16, _LR_LOADFROMFILE)
        if hicon_big:
            user32.SendMessageW(hwnd, _WM_SETICON, _ICON_BIG, hicon_big)
        if hicon_small:
            user32.SendMessageW(hwnd, _WM_SETICON, _ICON_SMALL, hicon_small)
        return bool(hicon_big or hicon_small)
    except Exception:  # noqa: BLE001
        return False


class BackgroundBrainServer:
    """Runs FastAPI ``brain.server:app`` silently inside a background thread."""

    def __init__(
        self,
        *,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        app: Any | str = "brain.server:app",
        logger: logging.Logger | None = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.app = app
        self.logger = logger or logging.getLogger("jarvis.desktop")
        self._server: Any | None = None
        self._thread: threading.Thread | None = None
        self.error: BaseException | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self.error = None

        def _serve() -> None:
            try:
                import uvicorn

                # Resolve the ASGI app lazily inside the background thread so single-instance
                # launches exit immediately without importing FastAPI, and PyInstaller builds
                # never fail on string-based module lookup.
                target_app = self.app
                if target_app == "brain.server:app":
                    from brain.server import app as brain_app

                    target_app = brain_app

                # log_config=None keeps uvicorn completely safe under pythonw.exe / --noconsole
                # where sys.stdout/sys.stderr may be None.
                config = uvicorn.Config(
                    target_app,
                    host=self.host,
                    port=self.port,
                    log_config=None,
                    access_log=False,
                    log_level="warning",
                )
                server = uvicorn.Server(config)
                self._server = server
                server.run()
            except BaseException as exc:  # noqa: BLE001
                self.error = exc
                self.logger.exception("Background Brain server failed: %s", exc)

        self._thread = threading.Thread(target=_serve, name="jarvis-brain-server", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        server = self._server
        if server is not None:
            server.should_exit = True
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
            self._thread = None
        self._server = None


class JarvisDesktopApp:
    """Coordinates Brain server, WebView2 window, tray icon, Voice Orb, and Alt+J quick bar."""

    def __init__(
        self,
        *,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        window_title: str = APP_WINDOW_TITLE,
        enable_orb: bool | None = None,
        enable_hotkey: bool | None = None,
        settings_store: AppSettingsStore | None = None,
        server_factory: Callable[..., Any] | None = None,
        port_checker: Callable[[str, int], bool] | None = None,
        window_activator: Callable[[str], bool] | None = None,
        readiness_waiter: Callable[..., bool] | None = None,
        hotkey_register: Callable[..., bool] | None = None,
        hotkey_unregister: Callable[..., bool] | None = None,
        orb_runner: Callable[..., None] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.window_title = window_title
        self.base_url = f"http://{self.host}:{self.port}"
        self.dashboard_url = f"{self.base_url}/dashboard"
        self.ws_url = f"ws://{self.host}:{self.port}/ws/dashboard"

        if logger is not None:
            self.logger = logger
            self.log_path = get_logs_dir() / "jarvis.log"
        else:
            self.logger, self.log_path = setup_rolling_logger(
                get_logs_dir(),
                "jarvis.log",
                logger_name="jarvis.desktop",
            )

        self.settings_store = settings_store or AppSettingsStore()
        features = self.settings_store.data.features
        self.orb_enabled = bool(features.get("floating_voice_orb", True)) if enable_orb is None else enable_orb
        self.hotkey_enabled = bool(features.get("silent_hotkey_alt_j", True)) if enable_hotkey is None else enable_hotkey

        self.pause = PauseController(initial_paused=False)
        self._port_checker = port_checker or is_port_in_use
        self._window_activator = window_activator or bring_existing_window_to_front
        self._readiness_waiter = readiness_waiter or wait_for_server_ready
        self._server_factory = server_factory or (
            lambda host, port, logger: BackgroundBrainServer(host=host, port=port, logger=logger)
        )
        self._hotkey_register = hotkey_register or _lazy_register_hotkey
        self._hotkey_unregister = hotkey_unregister or _lazy_unregister_hotkey
        self._orb_runner = orb_runner or _lazy_run_orb

        self._server: Any | None = None
        self._watchdog: Any | None = None
        self._window: Any | None = None
        self._icon: Any | None = None
        self._tray_thread: threading.Thread | None = None
        self._orb_stop_event = threading.Event()
        self._orb_thread: threading.Thread | None = None
        self._hotkey_registered = False
        self._stop_event = threading.Event()
        self._shutdown_lock = threading.Lock()
        self._quitting = False
        self._shutdown_done = False

    @property
    def is_quitting(self) -> bool:
        return self._quitting

    def check_single_instance(self) -> bool:
        """Return True if we are allowed to start a new instance, False if already running."""
        if self._port_checker(self.host, self.port):
            self.logger.info(
                "JARVIS is already running on %s:%s — bringing existing window to front.",
                self.host,
                self.port,
            )
            focused = self._window_activator(self.window_title)
            if not focused:
                self.logger.info("No existing desktop window handle found to focus.")
            return False
        return True

    def start_background_services(self) -> bool:
        """Start Brain server, wait for readiness, and launch optional Orb & Alt+J hotkey."""
        self._stop_event.clear()
        self._quitting = False
        self._shutdown_done = False

        self._server = self._server_factory(self.host, self.port, self.logger)
        self._server.start()
        ready = self._readiness_waiter(
            self.host,
            self.port,
            timeout=25.0,
            stop_event=self._stop_event,
        )
        if not ready:
            self.logger.error("Brain server did not become ready on %s/health.", self.base_url)
            self.shutdown()
            return False

        if self.hotkey_enabled:
            self.start_quick_bar_hotkey()
        if self.orb_enabled:
            self.start_voice_orb()
        self.start_server_watchdog()
        return True

    def start_server_watchdog(self, interval_seconds: float = DEFAULT_HEALTH_INTERVAL_SECONDS) -> None:
        if self._watchdog is not None and self._watchdog.is_running:
            return
        from pc_agent.watchdog import ServerHealthWatchdog

        self._watchdog = ServerHealthWatchdog(
            host=self.host,
            port=self.port,
            interval_seconds=interval_seconds,
            on_restart=self.restart_brain_server,
        )
        self._watchdog.start()

    def restart_brain_server(self) -> None:
        """Restart the background FastAPI Brain server safely if unresponsive."""
        if self._quitting:
            return
        self.logger.warning("Restarting unresponsive Brain server on %s:%s...", self.host, self.port)
        if self._server is not None:
            try:
                self._server.stop(timeout=3.0)
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("Error stopping stalled server during restart: %s", exc)
        self._server = self._server_factory(self.host, self.port, self.logger)
        self._server.start()

    def start_voice_orb(self) -> None:
        if self._orb_thread is not None and self._orb_thread.is_alive():
            return
        self._orb_stop_event = threading.Event()

        def _run_orb() -> None:
            try:
                self._orb_runner(
                    ws_url=self.ws_url,
                    http_base_url=self.base_url,
                    stop_event=self._orb_stop_event,
                )
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("Floating Voice Orb stopped: %s", exc)

        self._orb_thread = threading.Thread(target=_run_orb, name="jarvis-voice-orb", daemon=True)
        self._orb_thread.start()

    def stop_voice_orb(self, timeout: float = 2.0) -> None:
        self._orb_stop_event.set()
        thread = self._orb_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._orb_thread = None

    def toggle_voice_orb(self) -> bool:
        if self._orb_thread is not None and self._orb_thread.is_alive():
            self.stop_voice_orb()
            return False
        self.start_voice_orb()
        return True

    def start_quick_bar_hotkey(self) -> bool:
        if self._hotkey_registered:
            return True
        ok = bool(
            self._hotkey_register(
                DEFAULT_QUICK_BAR_HOTKEY,
                http_base_url=self.base_url,
            )
        )
        self._hotkey_registered = ok
        if ok:
            self.logger.info("Registered global Quick Bar hotkey: %s", DEFAULT_QUICK_BAR_HOTKEY)
        return ok

    def stop_quick_bar_hotkey(self) -> None:
        if not self._hotkey_registered:
            return
        try:
            self._hotkey_unregister(DEFAULT_QUICK_BAR_HOTKEY)
        except Exception as exc:  # noqa: BLE001
            self.logger.debug("Hotkey unregister failed: %s", exc)
        finally:
            self._hotkey_registered = False

    def show_window(self) -> None:
        """Restore and focus the main Dashboard window from the tray."""
        window = self._window
        if window is not None:
            try:
                window.show()
                window.restore()
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("pywebview show/restore failed: %s", exc)
        self._window_activator(self.window_title)

    def hide_window_to_tray(self) -> None:
        """Hide the main Dashboard window quietly into the system tray."""
        window = self._window
        if window is not None:
            try:
                window.hide()
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("pywebview hide failed: %s", exc)

    def on_window_closing(self) -> bool:
        """Handle clicking the window close (``X``) button.

        Returns False to cancel closing and minimize quietly into the system tray,
        unless **Quit Jarvis** has initiated shutdown.
        """
        if self._quitting:
            return True
        self.logger.info("Main window closed to system tray (background services stay active).")
        self.hide_window_to_tray()
        return False

    def toggle_pause(self) -> bool:
        paused = self.pause.toggle()
        self.logger.info("Status toggled to %s", "Paused" if paused else "Listening")
        if self._icon is not None:
            try:
                self._icon.icon = load_tray_icon(paused=paused)
                self._icon.update_menu()
            except Exception:  # noqa: BLE001
                pass
        return paused

    def view_logs(self) -> None:
        import subprocess
        import webbrowser

        if sys.platform == "win32":
            subprocess.Popen(["notepad.exe", str(self.log_path)])
        else:
            webbrowser.open(self.log_path.resolve().as_uri())

    def start_tray_icon(self) -> None:
        """Start the Windows system tray icon (``pystray``) in a background thread."""
        try:
            import pystray
        except ImportError:
            self.logger.warning("pystray is not installed; running without system tray icon.")
            return

        def _status_label(_item: Any) -> str:
            return "Status: Paused (Click to Resume)" if self.pause.is_paused else "Status: Listening (Click to Pause)"

        def _orb_label(_item: Any) -> str:
            running = self._orb_thread is not None and self._orb_thread.is_alive()
            return "Voice Orb: ON (Click to Hide)" if running else "Voice Orb: OFF (Click to Show)"

        menu = pystray.Menu(
            pystray.MenuItem("Open Jarvis Dashboard", lambda _i, _it: self.show_window(), default=True),
            pystray.MenuItem(_status_label, lambda _i, _it: self.toggle_pause()),
            pystray.MenuItem(_orb_label, lambda _i, _it: self.toggle_voice_orb()),
            pystray.MenuItem("View Logs", lambda _i, _it: self.view_logs()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Jarvis", lambda _i, _it: self.shutdown()),
        )
        icon = pystray.Icon("JARVIS", load_tray_icon(paused=False), "JARVIS Assistant", menu)
        self._icon = icon

        def _run_tray() -> None:
            try:
                icon.run()
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("System tray stopped: %s", exc)

        self._tray_thread = threading.Thread(target=_run_tray, name="jarvis-tray-icon", daemon=True)
        self._tray_thread.start()

    def shutdown(self) -> None:
        """Cleanly shut down Orb, Alt+J hotkey, Brain server, tray icon, and WebView2 window."""
        with self._shutdown_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
            self._quitting = True
            self._stop_event.set()

        self.logger.info("Shutting down JARVIS Desktop cleanly...")

        # 0. Stop self-healing watchdog first so it never races shutdown
        if self._watchdog is not None:
            self._watchdog.stop(timeout=2.0)
            self._watchdog = None

        # 1. Stop global hotkey listener
        self.stop_quick_bar_hotkey()

        # 2. Stop Floating Voice Orb + WS thread
        self.stop_voice_orb(timeout=2.0)

        # 3. Stop FastAPI / uvicorn Brain server
        if self._server is not None:
            try:
                self._server.stop(timeout=5.0)
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("Error stopping Brain server: %s", exc)
            finally:
                self._server = None

        # 4. Stop system tray icon
        icon = self._icon
        self._icon = None
        if icon is not None:
            try:
                icon.stop()
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("Error stopping tray icon: %s", exc)
        if self._tray_thread is not None and self._tray_thread is not threading.current_thread():
            self._tray_thread.join(timeout=2.0)
        self._tray_thread = None

        # 5. Destroy main pywebview window (unblocks webview.start())
        window = self._window
        self._window = None
        if window is not None:
            try:
                window.destroy()
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("Error destroying pywebview window: %s", exc)

        self.logger.info("JARVIS Desktop shutdown complete.")

    def run(self) -> int:
        """Main desktop lifecycle: single-instance check -> server -> tray -> WebView2 window."""
        if not self.check_single_instance():
            return 0

        try:
            import webview
        except ImportError:
            msg = (
                "pywebview is required for the native Windows desktop window.\n"
                "Install it in your environment with: pip install pywebview"
            )
            self.logger.error(msg)
            if sys.stderr is not None:
                print(msg, file=sys.stderr)
            return 1

        if not self.start_background_services():
            return 1

        self.start_tray_icon()

        icon_path = resolve_icon_path()
        window = webview.create_window(
            self.window_title,
            self.dashboard_url,
            width=1260,
            height=820,
            min_size=(900, 620),
            background_color="#f4f7fb",
            text_select=True,
        )
        self._window = window
        window.events.closing += self.on_window_closing

        def _after_start() -> None:
            time.sleep(0.35)
            apply_window_icon_win32(self.window_title, icon_path)

        try:
            webview.start(
                _after_start,
                gui="edgechromium" if sys.platform == "win32" else None,
                icon=str(icon_path) if icon_path.is_file() else None,
            )
        finally:
            self.shutdown()
        return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="JARVIS Native Windows Desktop App")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Bind host for Brain server (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Bind port for Brain server (default: 8000)")
    parser.add_argument("--no-orb", action="store_true", help="Disable the Floating Voice Orb on launch")
    parser.add_argument("--no-hotkey", action="store_true", help="Disable the global Alt+J Quick Bar hotkey")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    desktop = JarvisDesktopApp(
        host=args.host,
        port=args.port,
        enable_orb=False if args.no_orb else None,
        enable_hotkey=False if args.no_hotkey else None,
    )
    return desktop.run()


if __name__ == "__main__":
    raise SystemExit(main())
