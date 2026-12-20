# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for JARVIS Desktop (--onedir + --windowed).

Build with:
    python -m PyInstaller --noconfirm jarvis.spec

Notes:
- Uses --onedir (COLLECT) for fast startup and reliable FastAPI/WebView2 loading.
- Strictly allowlists default JSON configs so user secrets (settings.json, .env,
  *.db) and dev/mobile/firmware folders are never bundled.
"""

from __future__ import annotations

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve()

APP_NAME = "Jarvis"
ICON_PATH = ROOT / "pc_agent" / "assets" / "jarvis.ico"

# Explicit allowlist of non-sensitive default JSON configuration templates.
# Intentionally omits settings.json (user keys/tokens) and eval_cases.json (tests).
DEFAULT_JSON_CONFIGS = (
    "a2a_peers.json",
    "devices.json",
    "focus_rules.json",
    "gestures.json",
    "mcp_servers.json",
    "notification_rules.json",
    "personas.json",
    "presence_rules.json",
    "scenes.json",
    "swarm_nodes.json",
)

datas: list[tuple[str, str]] = []

# Dashboard static web assets (HTML, CSS, JS, AR, 3D HUD)
dashboard_dir = ROOT / "brain" / "dashboard"
if dashboard_dir.is_dir():
    datas.append((str(dashboard_dir), "brain/dashboard"))

# PC agent static assets (jarvis.ico + chime WAV files)
assets_dir = ROOT / "pc_agent" / "assets"
if assets_dir.is_dir():
    datas.append((str(assets_dir), "pc_agent/assets"))

# Safe default JSON configs at bundle root
for cfg_name in DEFAULT_JSON_CONFIGS:
    cfg_path = ROOT / cfg_name
    if cfg_path.is_file():
        datas.append((str(cfg_path), "."))

# Include pywebview WebView2 runtime bridge assets if installed
try:
    datas.extend(collect_data_files("webview"))
except Exception:
    pass

hiddenimports = [
    # Uvicorn dynamic imports
    "uvicorn",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    # FastAPI / Pydantic / Async stack
    "fastapi",
    "fastapi.responses",
    "fastapi.staticfiles",
    "starlette",
    "starlette.routing",
    "starlette.middleware",
    "anyio",
    "anyio._backends._asyncio",
    "pydantic",
    "pydantic_core",
    "pydantic_settings",
    # AI & Networking
    "google.genai",
    "google.genai.types",
    "httpx",
    "websockets",
    "zeroconf",
    "apscheduler",
    # Storage
    "sqlite3",
    "aiosqlite",
    # Native Windows Desktop UI
    "webview",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "pystray",
    "pystray._win32",
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageEnhance",
    "PIL._tkinter_finder",
    "tkinter",
    "tkinter.ttk",
    # Application modules loaded lazily inside threads
    "brain.server",
    "brain.app_settings",
    "pc_agent.autostart",
    "pc_agent.orb_hud",
    "pc_agent.quick_bar",
    "pc_agent.tray_app",
    "pc_agent.watchdog",
    "pc_agent.updater",
    "brain.resilience",
    "shared.app_paths",
    "shared.secrets_store",
    "keyring",
    "keyring.backends.Windows",
]

excludes = [
    # Tests & dev tooling
    "pytest",
    "_pytest",
    "tests",
    "unittest.mock",
    "IPython",
    "jupyter",
    "notebook",
    # Excluded project trees
    "android_agent",
    "wristband_firmware",
    "radar_node_firmware",
    # Heavy optional/dev packages not required for core desktop runtime
    "torch",
    "torchvision",
    "torchaudio",
    "tensorflow",
    "keras",
    "transformers",
    "parler_tts",
    "matplotlib",
    "scipy",
    "pandas",
    "cv2",
    "mediapipe",
    "build123d",
    "OCP",
    "brainflow",
]

# Defense-in-depth filter against accidentally bundling secrets, DBs, or excluded trees.
_FORBIDDEN_NAMES = {
    ".env",
    "settings.json",
    "eval_cases.json",
}
_FORBIDDEN_SUFFIXES = (".db", ".db-shm", ".db-wal", ".sqlite", ".keystore", ".jks")
_FORBIDDEN_PARTS = {"tests", "android_agent", "wristband_firmware", "radar_node_firmware", "logs", "backups"}


def _is_forbidden_entry(dest_path: str) -> bool:
    norm = dest_path.replace("\\", "/")
    parts = {p.lower() for p in norm.split("/") if p}
    name = norm.rsplit("/", 1)[-1].lower()
    if name in _FORBIDDEN_NAMES:
        return True
    if name.startswith(".env.") and name != ".env.example":
        return True
    if name.endswith(_FORBIDDEN_SUFFIXES):
        return True
    if parts & _FORBIDDEN_PARTS:
        return True
    return False


a = Analysis(
    [str(ROOT / "desktop_app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# Filter out any forbidden data entries before archiving/collecting
a.datas = [entry for entry in a.datas if not _is_forbidden_entry(entry[0])]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # --windowed: zero PowerShell/console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)
