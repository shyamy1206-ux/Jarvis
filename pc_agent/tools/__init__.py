"""Windows PC automation tools package and unified WebSocket tool executor."""

from __future__ import annotations

import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

from pc_agent.config import PCAgentSettings
from pc_agent.safety import verify_local_execution_allowed
from pc_agent.session import LOCKED_USER_MESSAGE, is_tool_blocked_while_locked, is_windows_locked
from pc_agent.tools import apps, browser, file_share, gui, serial_lab, study_helper, system
from shared.protocol import ToolExecutionRequest, ToolExecutionResult
from shared.safety import check_permanent_denylist, revalidate_tool_arguments

APP_ALIASES = apps.APP_CONFIG_MAP

__all__ = [
    "APP_ALIASES",
    "WindowsToolExecutor",
    "apps",
    "browser",
    "file_share",
    "gui",
    "serial_lab",
    "study_helper",
    "system",
]


class WindowsToolExecutor:
    """Executes JARVIS Windows tools after local SafetyGate and permanent deny-list checks."""

    def __init__(
        self,
        settings: PCAgentSettings,
        *,
        is_locked_fn=None,
    ) -> None:
        self.settings = settings
        self.screenshots_dir = Path("data") / "screenshots"
        self._is_locked_fn = is_locked_fn or is_windows_locked

    def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        started = time.perf_counter()

        # Lock-screen safety check: allow background status tools only while locked.
        if is_tool_blocked_while_locked(request.tool_name, locked=self._is_locked_fn()):
            return ToolExecutionResult(
                request_id=request.request_id,
                tool_name=request.tool_name,
                ok=False,
                error=LOCKED_USER_MESSAGE,
                device_id=self.settings.jarvis_pc_device_id,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

        # Hard permanent deny-list for PowerShell regardless of confirmation flag.
        if request.tool_name in {"run_powershell", "pc_run_powershell"}:
            cmd = str(request.arguments.get("command", ""))
            denied = check_permanent_denylist(cmd)
            if denied:
                return ToolExecutionResult(
                    request_id=request.request_id,
                    tool_name=request.tool_name,
                    ok=False,
                    error=denied,
                    device_id=self.settings.jarvis_pc_device_id,
                    duration_ms=round((time.perf_counter() - started) * 1000, 2),
                )

        allowed, reason = verify_local_execution_allowed(
            request.tool_name,
            request.arguments,
            safety_level=request.safety_level,
            confirmed=request.confirmed,
        )
        if not allowed:
            return ToolExecutionResult(
                request_id=request.request_id,
                tool_name=request.tool_name,
                ok=False,
                error=reason,
                device_id=self.settings.jarvis_pc_device_id,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

        valid_args, invalid_reason = revalidate_tool_arguments(request.tool_name, request.arguments)
        if not valid_args:
            return ToolExecutionResult(
                request_id=request.request_id,
                tool_name=request.tool_name,
                ok=False,
                output=None,
                error=invalid_reason,
                device_id=self.device_id,
            )

        handlers = {
            # Milestone 2 canonical tool names
            "open_application": lambda a, _t: apps.open_application(str(a.get("app_name", ""))),
            "list_running_apps": lambda _a, t: apps.list_running_apps(timeout=t),
            "get_battery_and_cpu": lambda _a, t: system.get_battery_and_cpu(timeout=t),
            "set_volume": lambda a, t: system.set_volume(int(a.get("level", 50)), timeout=t),
            "media_control": lambda a, t: system.media_control(str(a.get("action", "")), timeout=t),
            "set_brightness": lambda a, t: system.set_brightness(int(a.get("level", 50)), timeout=t),
            "run_powershell": lambda a, t: system.run_powershell(str(a.get("command", "")), timeout=t),
            "lock_or_shutdown": lambda a, t: system.lock_or_shutdown(str(a.get("action", "")), timeout=t),
            "delete_file": lambda a, _t: system.delete_file(
                str(a.get("path", "")),
                allow_permanent_fallback=bool(a.get("allow_permanent_fallback", False) or request.confirmed),
            ),
            "browser_open_url": lambda a, _t: browser.open_url(str(a.get("url", ""))),
            "browser_search": lambda a, _t: browser.search_browser(
                str(a.get("query", "")), engine=str(a.get("engine", "google"))
            ),
            "browser_extract_text": lambda a, t: browser.extract_page_text(
                str(a.get("url", "")),
                headless=self.settings.jarvis_playwright_headless,
                timeout=t,
            ),
            "gui_screenshot": lambda a, _t: gui.capture_screenshot(
                a.get("filename"), output_dir=self.screenshots_dir
            ),
            "gui_type_text": lambda a, _t: gui.type_text(
                str(a.get("text", "")), press_enter=bool(a.get("press_enter", False))
            ),
            "gui_click": lambda a, _t: gui.click_at(
                int(a["x"]), int(a["y"]), button=str(a.get("button", "left"))
            ),
            # file_share.py (strictly scoped to JARVIS_SHARED_DIR)
            "list_shared_files": lambda _a, _t: file_share.list_shared_files(
                shared_dir=self.settings.jarvis_shared_dir
            ),
            "read_shared_file": lambda a, _t: file_share.read_shared_file(
                str(a.get("filename", "")),
                shared_dir=self.settings.jarvis_shared_dir,
            ),
            "write_shared_file": lambda a, _t: file_share.write_shared_file(
                str(a.get("filename", "")),
                str(a.get("content_base64", "")),
                shared_dir=self.settings.jarvis_shared_dir,
            ),
            # study_helper.py (Milestone 10)
            "read_project_document": lambda a, _t: study_helper.read_project_document(
                str(a.get("filename", "")),
                str(a.get("question", "Summarize the key points of this document.")),
                shared_dir=self.settings.jarvis_shared_dir,
            ),
            # serial_lab.py (Milestone 20)
            "list_serial_ports": lambda _a, _t: serial_lab.list_serial_ports(),
            "read_serial_snapshot": lambda a, _t: serial_lab.read_serial_snapshot(
                str(a.get("port", "")),
                int(a.get("baudrate", 115200)),
                int(a.get("lines", 20)),
            ),
            "send_serial_command": lambda a, _t: serial_lab.send_serial_command(
                str(a.get("port", "")),
                str(a.get("command", "")),
            ),
            # Prior pc_* compatible tool names
            "pc_get_system_status": lambda _a, t: system.get_battery_and_cpu(timeout=t),
            "pc_open_app": lambda a, _t: apps.open_application(str(a.get("app_name", ""))),
            "pc_list_windows": lambda _a, t: apps.list_running_apps(timeout=t),
            "pc_focus_window": self._focus_window,
            "pc_open_url": lambda a, _t: browser.open_url(str(a.get("url", ""))),
            "pc_browser_navigate": lambda a, t: browser.extract_page_text(
                str(a.get("url", "")),
                headless=self.settings.jarvis_playwright_headless,
                timeout=t,
            ),
            "pc_set_volume": self._legacy_set_volume,
            "pc_take_screenshot": lambda a, _t: gui.capture_screenshot(
                a.get("filename"), output_dir=self.screenshots_dir
            ),
            "pc_type_text": lambda a, _t: gui.type_text(
                str(a.get("text", "")), press_enter=bool(a.get("press_enter", False))
            ),
            "pc_run_powershell": lambda a, t: system.run_powershell(str(a.get("command", "")), timeout=t),
            "pc_delete_file": lambda a, _t: system.delete_file(
                str(a.get("path", "")),
                allow_permanent_fallback=bool(a.get("allow_permanent_fallback", False) or request.confirmed),
            ),
            "pc_send_email": self._send_email,
            "pc_shutdown_or_restart": lambda a, t: system.lock_or_shutdown(str(a.get("mode", "")), timeout=t),
        }

        handler = handlers.get(request.tool_name)
        if handler is None:
            return ToolExecutionResult(
                request_id=request.request_id,
                tool_name=request.tool_name,
                ok=False,
                error=f"Unsupported PC tool '{request.tool_name}'.",
                device_id=self.settings.jarvis_pc_device_id,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

        try:
            output = handler(request.arguments, request.timeout_seconds)
            return ToolExecutionResult(
                request_id=request.request_id,
                tool_name=request.tool_name,
                ok=True,
                output=output,
                device_id=self.settings.jarvis_pc_device_id,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        except Exception as exc:  # noqa: BLE001
            return ToolExecutionResult(
                request_id=request.request_id,
                tool_name=request.tool_name,
                ok=False,
                error=str(exc),
                device_id=self.settings.jarvis_pc_device_id,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

    def _focus_window(self, args: dict[str, Any], _timeout: int) -> dict[str, Any]:
        needle = str(args.get("title_contains", "")).strip().lower()
        if not needle:
            raise ValueError("Missing required 'title_contains' argument.")
        try:
            from pywinauto import Desktop
        except ImportError as exc:
            raise RuntimeError("pywinauto is not installed. Run: pip install pywinauto") from exc
        for win in Desktop(backend="uia").windows():
            title = win.window_text().strip()
            if needle in title.lower():
                win.set_focus()
                return {"focused": title}
        raise RuntimeError(f"No open window title matched '{needle}'.")

    def _legacy_set_volume(self, args: dict[str, Any], timeout: int) -> dict[str, Any]:
        action = str(args.get("action", "")).lower().strip()
        if action == "mute":
            return system.media_control("mute", timeout=timeout)
        steps = max(1, min(int(args.get("steps", 2)), 20))
        code = 175 if action == "up" else 174 if action == "down" else None
        if code is None:
            raise ValueError(f"Unsupported volume action '{action}'. Use mute, up, or down.")
        script = f"$ws = New-Object -ComObject WScript.Shell; 1..{steps} | ForEach-Object {{ $ws.SendKeys([char]{code}) }}"
        system._exec_ps(script, timeout=timeout)  # noqa: SLF001
        return {"action": action, "steps": steps}

    def _send_email(self, args: dict[str, Any], _timeout: int) -> dict[str, Any]:
        to_addr = str(args.get("to", "")).strip()
        subject = str(args.get("subject", "")).strip()
        body = str(args.get("body", "")).strip()
        if not to_addr:
            raise ValueError("Missing required 'to' email address.")
        query = urllib.parse.urlencode({"subject": subject, "body": body})
        mailto_url = f"mailto:{to_addr}?{query}"
        if not webbrowser.open(mailto_url):
            raise RuntimeError("Could not open Windows default email client for mailto draft.")
        return {"draft_opened_for": to_addr, "subject": subject}
