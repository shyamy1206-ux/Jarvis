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
import asyncio
import atexit
import ctypes
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable


class _NullStream:
    """Safe no-op stream when sys.stdout / sys.stderr is None (--windowed / pythonw.exe)."""

    encoding = "utf-8"
    errors = "replace"

    def write(self, _data: Any) -> int:
        return 0

    def writelines(self, _lines: Any) -> None:
        return None

    def flush(self) -> None:
        return None

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        raise OSError("Stream has no underlying file descriptor")


def ensure_safe_stdio() -> None:
    """Guard against sys.stdout / sys.stderr being None in windowed GUI builds."""
    if sys.stdout is None:
        sys.stdout = _NullStream()  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = _NullStream()  # type: ignore[assignment]


ensure_safe_stdio()

import httpx

from brain.app_settings import AppSettingsStore
from pc_agent.config import DEFAULT_CLOUD_BRAIN_URL, normalize_brain_urls, resolve_active_auth_token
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

DEFAULT_HOST = "0.0.0.0"
DEFAULT_CONNECT_HOST = "127.0.0.1"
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


def _connect_host(host: str) -> str:
    return DEFAULT_CONNECT_HOST if host in {"0.0.0.0", "::", ""} else host


def is_port_in_use(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = 0.4) -> bool:
    """Return True if a TCP server is already accepting connections on ``host:port``."""
    try:
        with socket.create_connection((_connect_host(host), int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def is_jarvis_healthy(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = 1.0) -> bool:
    """Return True if ``http://host:port/health`` responds with a healthy JARVIS Brain."""
    url = f"http://{_connect_host(host)}:{int(port)}/health"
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


def apply_window_backdrop_win32(window_title: str = APP_WINDOW_TITLE) -> bool:
    """Enable Windows 11 DWM Mica/Acrylic translucency on the native desktop window (safe fallback)."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        hwnd = user32.FindWindowW(None, window_title)
        if not hwnd:
            return False
        # Enable dark immersive caption frame (DWMWA_USE_IMMERSIVE_DARK_MODE = 20)
        dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        # DWMWA_SYSTEMBACKDROP_TYPE = 38 -> 3 = Acrylic, 2 = Mica
        backdrop = ctypes.c_int(3)
        res = dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(backdrop), ctypes.sizeof(backdrop))
        if res != 0:
            backdrop = ctypes.c_int(2)
            res = dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(backdrop), ctypes.sizeof(backdrop))
        return res == 0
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
        self.on_app_ready: Callable[[Any], None] | None = None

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

                if hasattr(self, "on_app_ready") and self.on_app_ready is not None:
                    self.on_app_ready(target_app)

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


class BackgroundPCAgent:
    """Manages the local Windows PC Agent worker with auto-reconnect and clean shutdown.

    In dev/source mode, runs ``python -m pc_agent.client`` as a hidden child process
    so it stays isolated and cleanly terminates with ``desktop_app.py`` (no orphans).
    In PyInstaller frozen builds, runs ``PCAgentClient`` in a daemon thread instead.
    """

    def __init__(
        self,
        *,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        auth_token: str = "",
        device_id: str = "pc",
        ws_url: str = "",
        http_url: str = "",
        logger: logging.Logger | None = None,
        use_subprocess: bool | None = None,
    ) -> None:
        connect_host = DEFAULT_CONNECT_HOST if host in {"0.0.0.0", "::", ""} else host
        self.ws_url = ws_url.strip() or f"ws://{connect_host}:{int(port)}/ws/agent"
        self.http_url = http_url.strip() or f"http://{connect_host}:{int(port)}"
        self.auth_token = auth_token
        self.device_id = device_id
        self.logger = logger or logging.getLogger("jarvis.desktop")
        self._use_subprocess = (not getattr(sys, "frozen", False)) if use_subprocess is None else bool(use_subprocess)
        self._proc: subprocess.Popen[Any] | None = None
        self._log_file: Any | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._stopping = False
        self._atexit_registered = False

    @property
    def is_running(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        return self._thread is not None and self._thread.is_alive()

    def _resolve_token(self) -> str:
        token = (self.auth_token or "").strip()
        if token:
            return token
        try:
            from brain.config import get_settings

            brain_token = (get_settings().jarvis_auth_token or "").strip()
            if brain_token:
                return brain_token
        except Exception:  # noqa: BLE001
            pass
        return resolve_active_auth_token()

    def start(self) -> None:
        if self.is_running:
            return
        self._stopping = False
        token = self._resolve_token()
        if not token:
            self.logger.warning(
                "JARVIS_AUTH_TOKEN is empty when starting local PC Agent; worker will retry every 3s."
            )

        if self._use_subprocess:
            self._start_subprocess(token)
        else:
            self._start_thread(token)

        if not self._atexit_registered:
            atexit.register(self.stop)
            self._atexit_registered = True

    def _start_subprocess(self, token: str) -> None:
        log_path = get_logs_dir() / "pc_agent.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["JARVIS_BRAIN_WS_URL"] = self.ws_url
        env["JARVIS_BRAIN_HTTP_URL"] = self.http_url
        env["JARVIS_PC_DEVICE_ID"] = self.device_id
        if token:
            env["JARVIS_AUTH_TOKEN"] = token

        kwargs: dict[str, Any] = {
            "cwd": str(Path(__file__).resolve().parent),
            "env": env,
            "stdin": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            self._log_file = open(log_path, "a", encoding="utf-8")
            kwargs["stdout"] = self._log_file
            kwargs["stderr"] = self._log_file
            py_exe = sys.executable
            self._proc = subprocess.Popen([py_exe, "-m", "pc_agent.client"], **kwargs)
            self.logger.info(
                "Started local PC Agent subprocess (PID %s) connecting to %s",
                self._proc.pid,
                self.ws_url,
            )
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("Failed to start local PC Agent subprocess: %s", exc)
            self._close_log_file()

    def _start_thread(self, token: str) -> None:
        from pc_agent.client import PCAgentClient, setup_pc_agent_logger
        from pc_agent.config import PCAgentSettings

        setup_pc_agent_logger()
        settings = PCAgentSettings(
            JARVIS_AUTH_TOKEN=token,
            JARVIS_BRAIN_WS_URL=self.ws_url,
            JARVIS_BRAIN_HTTP_URL=self.http_url,
            JARVIS_PC_DEVICE_ID=self.device_id,
        )

        def _runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            stop_evt = asyncio.Event()
            self._loop = loop
            self._stop_event = stop_evt
            try:
                client = PCAgentClient(
                    settings=settings,
                    token_provider=self._resolve_token,
                )
                loop.run_until_complete(client.run_forever(stop_event=stop_evt, retry_interval=1.0))
            except Exception as exc:  # noqa: BLE001
                self.logger.exception("Local PC Agent thread stopped: %s", exc)
            finally:
                try:
                    loop.close()
                except Exception:  # noqa: BLE001
                    pass
                self._loop = None
                self._stop_event = None

        self._thread = threading.Thread(target=_runner, name="jarvis-pc-agent", daemon=True)
        self._thread.start()
        self.logger.info("Started local PC Agent thread connecting to %s", self.ws_url)

    def _close_log_file(self) -> None:
        if self._log_file is not None:
            try:
                self._log_file.close()
            except Exception:  # noqa: BLE001
                pass
            self._log_file = None

    def stop(self, timeout: float = 3.0) -> None:
        self._stopping = True
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=1.5)
                except Exception:  # noqa: BLE001
                    pass
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("Error terminating PC Agent subprocess: %s", exc)
        self._close_log_file()

        loop = self._loop
        stop_evt = self._stop_event
        if loop is not None and stop_evt is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(stop_evt.set)
            except RuntimeError:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    def restart(self) -> None:
        self.stop(timeout=2.0)
        self.start()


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
        enable_wake_word: bool | None = None,
        enable_pc_agent: bool = True,
        pc_agent_only: bool = False,
        cloud_brain_url: str = "",
        settings_store: AppSettingsStore | None = None,
        server_factory: Callable[..., Any] | None = None,
        pc_agent_factory: Callable[..., Any] | None = None,
        port_checker: Callable[[str, int], bool] | None = None,
        window_activator: Callable[[str], bool] | None = None,
        readiness_waiter: Callable[..., bool] | None = None,
        hotkey_register: Callable[..., bool] | None = None,
        hotkey_unregister: Callable[..., bool] | None = None,
        orb_runner: Callable[..., None] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.host = host
        self.connect_host = _connect_host(host)
        self.port = int(port)
        self.window_title = window_title
        eff_cloud = (
            cloud_brain_url
            or os.environ.get("CLOUD_BRAIN_URL", "")
            or os.environ.get("JARVIS_BRAIN_URL", "")
            or DEFAULT_CLOUD_BRAIN_URL
        ).strip()
        self.cloud_brain_url = eff_cloud
        self.pc_agent_only = bool(pc_agent_only)
        if eff_cloud:
            norm_http, norm_ws = normalize_brain_urls(eff_cloud)
            self._cloud_http_url = norm_http
            self._cloud_ws_url = norm_ws
        else:
            self._cloud_http_url = ""
            self._cloud_ws_url = ""
        self.base_url = self._cloud_http_url or f"http://{self.connect_host}:{self.port}"
        self.dashboard_url = f"{self.base_url}/dashboard"
        if self._cloud_http_url:
            ws_origin = (
                "wss://" + self._cloud_http_url[8:]
                if self._cloud_http_url.startswith("https://")
                else "ws://" + self._cloud_http_url[7:]
            )
            self.ws_url = f"{ws_origin}/ws/dashboard"
        else:
            self.ws_url = f"ws://{self.connect_host}:{self.port}/ws/dashboard"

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
        self.wake_word_enabled = bool(features.get("wake_word", True)) if enable_wake_word is None else bool(enable_wake_word)
        self.pc_agent_enabled = bool(enable_pc_agent)

        self.pause = PauseController(initial_paused=False)
        self._port_checker = port_checker or is_port_in_use
        self._window_activator = window_activator or bring_existing_window_to_front
        self._readiness_waiter = readiness_waiter or wait_for_server_ready
        self._server_factory = server_factory or (
            lambda host, port, logger: BackgroundBrainServer(host=host, port=port, logger=logger)
        )
        self._pc_agent_factory = pc_agent_factory or (
            lambda host, port, logger: BackgroundPCAgent(
                host=_connect_host(host),
                port=port,
                auth_token=resolve_active_auth_token(self.settings_store.data.jarvis_auth_token),
                ws_url=self._cloud_ws_url,
                http_url=self._cloud_http_url,
                logger=logger,
            )
        )
        self._hotkey_register = hotkey_register or _lazy_register_hotkey
        self._hotkey_unregister = hotkey_unregister or _lazy_unregister_hotkey
        self._orb_runner = orb_runner or _lazy_run_orb

        self._server: Any | None = None
        self._pc_agent: Any | None = None
        self._watchdog: Any | None = None
        self._window: Any | None = None
        self._icon: Any | None = None
        self._tray_thread: threading.Thread | None = None
        self._orb_stop_event = threading.Event()
        self._orb_thread: threading.Thread | None = None
        self._wake_client: Any | None = None
        self._wake_thread: threading.Thread | None = None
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
        """Start Brain server (unless pc_agent_only), wait for readiness, and launch optional Orb & Alt+J hotkey."""
        self._stop_event.clear()
        self._quitting = False
        self._shutdown_done = False

        if self.pc_agent_only:
            self.logger.info(
                "Running in PC-Agent-only mode (no local Brain server on port %s; target=%s).",
                self.port,
                self._cloud_ws_url or f"ws://{self.connect_host}:{self.port}/ws/agent",
            )
            self.start_pc_agent()
            if self.hotkey_enabled:
                self.start_quick_bar_hotkey()
            if self.orb_enabled:
                self.start_voice_orb()
            if self.wake_word_enabled:
                self.start_wake_word_listener()
            return True

        self._server = self._server_factory(self.host, self.port, self.logger)
        if hasattr(self._server, "on_app_ready"):
            self._server.on_app_ready = self._attach_brain_callbacks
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

        if self.pc_agent_enabled:
            self.start_pc_agent()
        if self.hotkey_enabled:
            self.start_quick_bar_hotkey()
        if self.orb_enabled:
            self.start_voice_orb()
        if self.wake_word_enabled:
            self.start_wake_word_listener()
        self.start_server_watchdog()
        return True

    def _attach_brain_callbacks(self, brain_app: Any) -> None:
        state = getattr(brain_app, "state", None)
        if state is not None:
            state.pc_agent_reconnect_callback = self.restart_pc_agent

    def start_pc_agent(self) -> None:
        if self._pc_agent is not None and getattr(self._pc_agent, "is_running", False):
            return
        self._pc_agent = self._pc_agent_factory(self.host, self.port, self.logger)
        self._pc_agent.start()

    def stop_pc_agent(self, timeout: float = 3.0) -> None:
        agent = self._pc_agent
        self._pc_agent = None
        if agent is not None:
            try:
                agent.stop(timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("Error stopping local PC Agent: %s", exc)

    def restart_pc_agent(self) -> bool:
        if self._quitting or not self.pc_agent_enabled:
            return False
        self.logger.info("Reconnecting local PC Agent worker...")
        self.stop_pc_agent(timeout=2.0)
        self.start_pc_agent()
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
        if hasattr(self._server, "on_app_ready"):
            self._server.on_app_ready = self._attach_brain_callbacks
        self._server.start()

    def start_wake_word_listener(self) -> None:
        if self._wake_thread is not None and self._wake_thread.is_alive():
            return
        try:
            from pc_agent.wakeword import HandsFreeWakeWordClient, WakeWordConfig
        except ImportError as exc:
            self.logger.warning("Hands-free wake-word module unavailable: %s", exc)
            return

        token = resolve_active_auth_token(self.settings_store.data.jarvis_auth_token)
        ws_voice_url = (
            self._cloud_ws_url.replace("/ws/agent", "/ws/voice")
            if self._cloud_ws_url
            else f"ws://{self.connect_host}:{self.port}/ws/voice"
        )
        cfg = WakeWordConfig(
            wake_word="jarvis",
            sensitivity=float(getattr(self.settings_store.data, "wake_word_sensitivity", 0.5)),
            silence_seconds=1.3,
            echo_cooldown_seconds=0.5,
            ws_url=ws_voice_url,
            auth_token=token,
        )
        client = HandsFreeWakeWordClient(
            config=cfg,
            enabled=not self.pause.is_paused,
            on_state_change=lambda st, label: self.logger.debug("Hands-free state -> %s (%s)", st.value, label),
        )
        self._wake_client = client

        def _run_wake() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(client.run_forever())
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("Hands-free 'Jarvis' wake-word listener stopped: %s", exc)
            finally:
                try:
                    loop.close()
                except Exception:  # noqa: BLE001
                    pass

        self._wake_thread = threading.Thread(target=_run_wake, name="jarvis-wakeword", daemon=True)
        self._wake_thread.start()
        self.logger.info("Started offline hands-free 'Jarvis' wake-word listener (silence=1.3s, echo=0.5s).")

    def stop_wake_word_listener(self, timeout: float = 2.0) -> None:
        client = self._wake_client
        self._wake_client = None
        if client is not None:
            try:
                client.stop()
            except Exception:  # noqa: BLE001
                pass
        thread = self._wake_thread
        self._wake_thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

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
        if self._wake_client is not None:
            try:
                self._wake_client.set_enabled(not paused)
            except Exception:  # noqa: BLE001
                pass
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

        # 2a. Stop hands-free wake-word listener cleanly
        self.stop_wake_word_listener(timeout=2.0)

        # 2b. Stop local PC Agent worker cleanly (no orphan Python process)
        self.stop_pc_agent(timeout=3.0)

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
        if self.pc_agent_only:
            if not self.start_background_services():
                return 1
            self.start_tray_icon()
            try:
                while not self._stop_event.is_set():
                    self._stop_event.wait(0.5)
            except KeyboardInterrupt:
                pass
            finally:
                self.shutdown()
            return 0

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
            background_color="#17151A",
            text_select=True,
        )
        self._window = window
        window.events.closing += self.on_window_closing

        def _after_start() -> None:
            time.sleep(0.35)
            apply_window_icon_win32(self.window_title, icon_path)
            apply_window_backdrop_win32(self.window_title)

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
    parser.add_argument("--host", default=DEFAULT_HOST, help="Bind host for Brain server (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Bind port for Brain server (default: 8000)")
    parser.add_argument("--no-orb", action="store_true", help="Disable the Floating Voice Orb on launch")
    parser.add_argument("--no-hotkey", action="store_true", help="Disable the global Alt+J Quick Bar hotkey")
    parser.add_argument("--no-pc-agent", action="store_true", help="Disable auto-starting the local PC Agent worker")
    parser.add_argument(
        "--pc-agent-only",
        action="store_true",
        help="Run only the outbound Windows PC Agent ('hands') without hosting the local Brain server on port 8000",
    )
    parser.add_argument(
        "--cloud-brain-url",
        default="",
        help="Cloud Brain URL (e.g. https://your-jarvis.onrender.com) for outbound wss:// PC Agent connection",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    desktop = JarvisDesktopApp(
        host=args.host,
        port=args.port,
        enable_orb=False if args.no_orb else None,
        enable_hotkey=False if args.no_hotkey else None,
        enable_pc_agent=not args.no_pc_agent,
        pc_agent_only=args.pc_agent_only,
        cloud_brain_url=args.cloud_brain_url,
    )
    return desktop.run()


if __name__ == "__main__":
    raise SystemExit(main())
