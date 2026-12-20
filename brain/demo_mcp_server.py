"""Built-in local demo MCP server for zero-account end-to-end Milestone 13 testing."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

_MILESTONES: list[dict[str, str]] = [
    {"id": "M1", "name": "FastAPI Brain & Voice Loop", "status": "done"},
    {"id": "M2", "name": "Windows PC Automation & Safety Gate", "status": "done"},
    {"id": "M4", "name": "Wake Word, Memory & Offline Fallback", "status": "done"},
    {"id": "M5", "name": "ESP32-S3 Wristband Firmware", "status": "done"},
    {"id": "M6", "name": "Wake-on-LAN & Lock-Screen Safety", "status": "done"},
    {"id": "M7", "name": "Multi-Device, Home Assistant & Shared Folder", "status": "done"},
    {"id": "M8", "name": "Roommate Project Mode (mDNS + Tap-to-Approve)", "status": "done"},
    {"id": "M9", "name": "Live Web Dashboard", "status": "done"},
    {"id": "M10", "name": "On-Demand Screen OCR & Document Reader", "status": "done"},
    {"id": "M11", "name": "Windows System Tray & Autostart", "status": "done"},
    {"id": "M12", "name": "Reminders, Morning Briefing & Scenes", "status": "done"},
    {"id": "M13", "name": "Plug-and-Play MCP Bridge", "status": "in_progress"},
]

_CHANGELOG: list[dict[str, str]] = []


def get_project_milestones() -> dict[str, Any]:
    """SAFE read-only tool: return all JARVIS project milestones."""
    return {"milestones": list(_MILESTONES), "count": len(_MILESTONES)}


def add_project_changelog_entry(text: str) -> dict[str, Any]:
    """CONFIRM_REQUIRED write tool: append a project changelog entry."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Changelog text must not be empty.")
    entry = {
        "entry_id": f"cl-{len(_CHANGELOG) + 1}",
        "text": cleaned,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _CHANGELOG.append(entry)
    return {"added": entry, "total_entries": len(_CHANGELOG)}


def create_demo_mcp_server() -> Any:
    """Create the FastMCP instance exposing get_project_milestones and add_project_changelog_entry."""
    from fastmcp import FastMCP

    mcp = FastMCP("jarvis-demo-project")
    mcp.tool()(get_project_milestones)
    mcp.tool()(add_project_changelog_entry)
    return mcp


def main() -> None:
    mcp = create_demo_mcp_server()
    mcp.run()


if __name__ == "__main__":
    main()
