"""Tests for desktop_app.py, pc_agent/autostart.py, and pc_agent/assets/jarvis.ico."""

from __future__ import annotations

import logging
import socket
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from PIL import Image

import desktop_app
from brain.app_settings import AppSettingsStore
from brain.config import Settings
from brain.server import create_app
from pc_agent import autostart


class _FakeRegKey:
    def __init__(self, store: dict[str, dict[str, tuple[str, int]]], path: str) -> None:
        self._store = store
        self._path = path

    def __enter__(self) -> "_FakeRegKey":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class _FakeWinReg:
    """In-memory fake matching the subset of stdlib ``winreg`` used by autostart.py."""

    HKEY_CURRENT_USER = 0x80000001
    KEY_READ = 0x20019
    KEY_SET_VALUE = 0x0002
    REG_SZ = 1

    def __init__(self, *, fail_on_write: bool = False) -> None:
        self.store: dict[str, dict[str, tuple[str, int]]] = {}
        self.last_hive: int | None = None
        self.fail_on_write = fail_on_write

    def OpenKey(self, key: int, sub_key: str, reserved: int = 0, access: int = 0) -> _FakeRegKey:
        self.last_hive = key
        if sub_key not in self.store:
            raise FileNotFoundError(sub_key)
        return _FakeRegKey(self.store, sub_key)

    def CreateKeyEx(self, key: int, sub_key: str, reserved: int = 0, access: int = 0) -> _FakeRegKey:
        self.last_hive = key
        if self.fail_on_write:
            raise OSError("Access denied (mock)")
        self.store.setdefault(sub_key, {})
        return _FakeRegKey(self.store, sub_key)

    def QueryValueEx(self, reg_key: _FakeRegKey, value_name: str) -> tuple[str, int]:
        bucket = self.store.get(reg_key._path, {})
        if value_name not in bucket:
            raise FileNotFoundError(value_name)
        return bucket[value_name]

    def SetValueEx(
        self,
        reg_key: _FakeRegKey,
        value_name: str,
        reserved: int,
        reg_type: int,
        value: str,
    ) -> None:
        if self.fail_on_write:
            raise OSError("Access denied (mock)")
        self.store.setdefault(reg_key._path, {})[value_name] = (value, reg_type)

    def DeleteValue(self, reg_key: _FakeRegKey, value_name: str) -> None:
        if self.fail_on_write:
            raise OSError("Access denied (mock)")
        bucket = self.store.get(reg_key._path, {})
        if value_name not in bucket:
            raise FileNotFoundError(value_name)
        del bucket[value_name]


class _FakeServer:
    def __init__(self, host: str, port: int, logger: logging.Logger) -> None:
        self.host = host
        self.port = port
        self.started = False
        self.stopped = False

    def start(self) -> None:
        self.started = True

    def stop(self, timeout: float = 5.0) -> None:
        self.stopped = True


def test_jarvis_ico_exists_and_is_multiresolution() -> None:
    """pc_agent/assets/jarvis.ico exists and embeds crisp 16–256px frames."""
    icon_path = desktop_app.resolve_icon_path()
    assert icon_path.is_file()
    assert icon_path.suffix.lower() == ".ico"
    assert icon_path.stat().st_size > 1024

    with Image.open(icon_path) as img:
        assert img.format == "ICO"
        sizes = set(img.info.get("sizes", ()))
        for required in ((16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)):
            assert required in sizes


def test_is_port_in_use_detects_open_and_closed_ports() -> None:
    """is_port_in_use accurately detects a listening loopback socket."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        assert desktop_app.is_port_in_use("127.0.0.1", port, timeout=0.5) is True
    finally:
        sock.close()

    # Wait briefly for socket release and verify closed port returns False
    assert desktop_app.is_port_in_use("127.0.0.1", port, timeout=0.3) is False


def test_single_instance_focuses_existing_window_without_starting_server(tmp_path: Path) -> None:
    """Double-clicking when port 8000 is already active focuses the existing window and exits 0."""
    activated_titles: list[str] = []
    created_servers: list[_FakeServer] = []

    def _fake_server_factory(host: str, port: int, logger: logging.Logger) -> _FakeServer:
        srv = _FakeServer(host, port, logger)
        created_servers.append(srv)
        return srv

    app = desktop_app.JarvisDesktopApp(
        host="127.0.0.1",
        port=8000,
        settings_store=AppSettingsStore(tmp_path / "settings.json"),
        port_checker=lambda h, p: (h, p) == ("127.0.0.1", 8000),
        window_activator=lambda title: (activated_titles.append(title), True)[1],
        server_factory=_fake_server_factory,
        logger=logging.getLogger("jarvis.test.single_instance"),
    )

    assert app.run() == 0
    assert activated_titles == [desktop_app.APP_WINDOW_TITLE]
    assert created_servers == []


def test_window_close_hides_to_tray_until_quit_shutdown(tmp_path: Path) -> None:
    """Closing the window (X) hides to tray; Quit Jarvis shuts down all background hooks cleanly."""
    events: list[str] = []
    created_servers: list[_FakeServer] = []

    def _fake_server_factory(host: str, port: int, logger: logging.Logger) -> _FakeServer:
        srv = _FakeServer(host, port, logger)
        created_servers.append(srv)
        return srv

    orb_started = threading.Event()
    orb_exited = threading.Event()

    def _fake_orb_runner(*, ws_url: str, http_base_url: str, stop_event: threading.Event) -> None:
        events.append("orb_start")
        orb_started.set()
        stop_event.wait(timeout=5.0)
        events.append("orb_stop")
        orb_exited.set()

    fake_window = SimpleNamespace(
        hide=lambda: events.append("window_hide"),
        show=lambda: events.append("window_show"),
        restore=lambda: events.append("window_restore"),
        destroy=lambda: events.append("window_destroy"),
    )
    fake_icon = SimpleNamespace(
        stop=lambda: events.append("tray_stop"),
        update_menu=lambda: None,
    )

    app = desktop_app.JarvisDesktopApp(
        host="127.0.0.1",
        port=8123,
        enable_orb=True,
        enable_hotkey=True,
        settings_store=AppSettingsStore(tmp_path / "settings.json"),
        port_checker=lambda _h, _p: False,
        window_activator=lambda _t: True,
        readiness_waiter=lambda *_a, **_kw: True,
        server_factory=_fake_server_factory,
        hotkey_register=lambda hk, **_kw: (events.append(f"hotkey_reg:{hk}"), True)[1],
        hotkey_unregister=lambda hk: (events.append(f"hotkey_unreg:{hk}"), True)[1],
        orb_runner=_fake_orb_runner,
        logger=logging.getLogger("jarvis.test.shutdown"),
    )

    assert app.start_background_services() is True
    assert orb_started.wait(timeout=2.0) is True
    assert created_servers[0].started is True
    assert f"hotkey_reg:{desktop_app.DEFAULT_QUICK_BAR_HOTKEY}" in events

    app._window = fake_window
    app._icon = fake_icon

    # Clicking X minimizes to tray instead of quitting
    assert app.on_window_closing() is False
    assert "window_hide" in events
    assert app.is_quitting is False
    assert created_servers[0].stopped is False

    # Clicking "Open Jarvis Dashboard" restores the window
    app.show_window()
    assert "window_show" in events and "window_restore" in events

    # Clicking "Quit Jarvis" shuts down hotkey, orb, server, tray, and window cleanly (idempotently)
    app.shutdown()
    app.shutdown()  # Calling twice must be safe and not duplicate teardown

    assert app.is_quitting is True
    assert app.on_window_closing() is True
    assert orb_exited.wait(timeout=2.0) is True
    assert created_servers[0].stopped is True
    assert events.count(f"hotkey_unreg:{desktop_app.DEFAULT_QUICK_BAR_HOTKEY}") == 1
    assert events.count("tray_stop") == 1
    assert events.count("window_destroy") == 1


def test_start_background_services_aborts_cleanly_if_server_not_ready(tmp_path: Path) -> None:
    """If the Brain server never becomes healthy, background services tear down cleanly."""
    created_servers: list[_FakeServer] = []

    def _fake_server_factory(host: str, port: int, logger: logging.Logger) -> _FakeServer:
        srv = _FakeServer(host, port, logger)
        created_servers.append(srv)
        return srv

    app = desktop_app.JarvisDesktopApp(
        settings_store=AppSettingsStore(tmp_path / "settings.json"),
        readiness_waiter=lambda *_a, **_kw: False,
        server_factory=_fake_server_factory,
        enable_orb=False,
        enable_hotkey=False,
        logger=logging.getLogger("jarvis.test.fail_ready"),
    )
    assert app.start_background_services() is False
    assert created_servers[0].stopped is True


def test_autostart_hkcu_enable_query_disable_mocked() -> None:
    """HKCU Run registry toggle creates, reads, and removes the user-level startup key."""
    reg = _FakeWinReg()

    assert autostart.is_autostart_supported(registry_backend=reg) is True
    assert autostart.is_autostart_enabled(registry_backend=reg) is False
    assert autostart.get_autostart_command(registry_backend=reg) is None

    # Enable writes strictly under HKCU (never HKLM / no admin rights)
    cmd = '"C:\\Python\\pythonw.exe" "D:\\Jarvis\\jarvis\\desktop_app.py"'
    enabled = autostart.set_autostart_enabled(True, command=cmd, registry_backend=reg)
    assert enabled["ok"] is True
    assert enabled["enabled"] is True
    assert enabled["command"] == cmd
    assert reg.last_hive == _FakeWinReg.HKEY_CURRENT_USER
    assert autostart.is_autostart_enabled(registry_backend=reg) is True
    assert autostart.get_autostart_command(registry_backend=reg) == cmd

    # Disable removes entry cleanly and is idempotent when called again
    disabled = autostart.set_autostart_enabled(False, registry_backend=reg)
    assert disabled["ok"] is True
    assert disabled["enabled"] is False
    assert autostart.is_autostart_enabled(registry_backend=reg) is False

    disabled_again = autostart.disable_autostart(registry_backend=reg)
    assert disabled_again["ok"] is True
    assert disabled_again["enabled"] is False


def test_autostart_handles_registry_errors_gracefully() -> None:
    """Registry write errors return ok=False without crashing."""
    reg = _FakeWinReg(fail_on_write=True)
    res = autostart.enable_autostart('"C:\\Jarvis.exe"', registry_backend=reg)
    assert res["ok"] is False
    assert res["supported"] is True
    assert res["enabled"] is False
    assert "Access denied" in res["error"]


def test_build_launch_command_prefers_pythonw_and_handles_frozen(tmp_path: Path) -> None:
    """Dev launch prefers pythonw.exe (no console); frozen launch quotes the .exe directly."""
    py_exe = tmp_path / "python.exe"
    pyw_exe = tmp_path / "pythonw.exe"
    script = tmp_path / "desktop_app.py"
    py_exe.write_text("", encoding="utf-8")
    pyw_exe.write_text("", encoding="utf-8")
    script.write_text("", encoding="utf-8")

    dev_cmd = autostart.build_launch_command(
        executable=py_exe,
        script_path=script,
        frozen=False,
        prefer_pythonw=True,
    )
    assert dev_cmd == f'"{pyw_exe}" "{script}"'

    frozen_exe = tmp_path / "Jarvis.exe"
    frozen_cmd = autostart.build_launch_command(executable=frozen_exe, frozen=True)
    assert frozen_cmd == f'"{frozen_exe}"'


def test_settings_and_autostart_endpoints_integration(monkeypatch, tmp_path: Path) -> None:
    """Dashboard Settings UI, /favicon.ico, and /api/dashboard/autostart wire up cleanly."""
    import brain.server as brain_server

    state = {"enabled": False}
    monkeypatch.setattr(brain_server, "is_autostart_supported", lambda: True)
    monkeypatch.setattr(brain_server, "is_autostart_enabled", lambda: state["enabled"])

    def _fake_set(enabled: bool) -> dict:
        state["enabled"] = bool(enabled)
        return {"ok": True, "supported": True, "enabled": state["enabled"], "error": None}

    monkeypatch.setattr(brain_server, "set_autostart_enabled", _fake_set)

    store = AppSettingsStore(tmp_path / "settings.json")
    cfg = Settings(
        GEMINI_API_KEY="",
        SARVAM_API_KEY="",
        JARVIS_AUTH_TOKEN="",
        JARVIS_DB_PATH=str(tmp_path / "desktop_test.db"),
    )
    app = create_app(settings=cfg, app_settings_store=store)
    with TestClient(app) as client:
        # Favicon endpoint returns the generated jarvis.ico
        fav = client.get("/favicon.ico")
        assert fav.status_code == 200
        assert len(fav.content) > 1024

        # Settings HTML contains the new startup toggle
        html = client.get("/dashboard").text
        assert 'id="launchAtStartupToggle"' in html
        assert "Launch Jarvis when Windows starts" in html

        # GET/POST /api/dashboard/autostart
        g1 = client.get("/api/dashboard/autostart")
        assert g1.status_code == 200
        assert g1.json() == {"supported": True, "enabled": False}

        p1 = client.post("/api/dashboard/autostart", json={"enabled": True})
        assert p1.status_code == 200
        assert p1.json()["enabled"] is True

        # Settings payload reflects startup state and updates it
        s1 = client.get("/api/dashboard/settings")
        assert s1.status_code == 200
        assert s1.json()["launch_at_startup"] is True
        assert s1.json()["autostart_supported"] is True

        s2 = client.post("/api/dashboard/settings", json={"launch_at_startup": False})
        assert s2.status_code == 200
        assert s2.json()["launch_at_startup"] is False
        assert state["enabled"] is False
