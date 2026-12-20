"""Milestone 13 tests: fastmcp in-memory bridge, default CONFIRM_REQUIRED, scope isolation, and dashboard card."""

from __future__ import annotations

from fastapi.testclient import TestClient

from brain.config import Settings
from brain.demo_mcp_server import create_demo_mcp_server
from brain.mcp_bridge import MCPBridgeHub, MCPServerConfig
from brain.server import create_app
from shared.safety import ToolTier


async def test_fastmcp_in_memory_discovery_and_call() -> None:
    demo_server = create_demo_mcp_server()
    hub = MCPBridgeHub(configs={})
    hub.register_in_memory_server(
        MCPServerConfig(
            name="demo_project",
            enabled=True,
            scope="team",
            safe_tools=frozenset({"get_project_milestones"}),
        ),
        demo_server,
    )

    tools = await hub.discover_all()
    by_short = {t.tool_name: t for t in tools}
    assert "get_project_milestones" in by_short
    assert "add_project_changelog_entry" in by_short

    # Explicitly allow-listed tool is SAFE; unconfigured tool DEFAULTS to CONFIRM_REQUIRED
    assert by_short["get_project_milestones"].safety_level == ToolTier.SAFE
    assert by_short["add_project_changelog_entry"].safety_level == ToolTier.CONFIRM_REQUIRED

    # Calling SAFE tool runs immediately
    milestones_res = await hub.call_tool("get_project_milestones", {}, caller_role="teammate", confirmed=False)
    assert milestones_res["ok"] is True
    assert milestones_res["output"]["count"] >= 10

    # Calling CONFIRM_REQUIRED tool WITHOUT confirmation is blocked
    blocked_res = await hub.call_tool(
        "add_project_changelog_entry",
        {"text": "Should not write yet"},
        caller_role="host",
        confirmed=False,
    )
    assert blocked_res["ok"] is False
    assert blocked_res["confirmation_required"] is True

    # Calling CONFIRM_REQUIRED tool WITH confirmation succeeds
    ok_write = await hub.call_tool(
        "add_project_changelog_entry",
        {"text": "Added Milestone 13 MCP Bridge"},
        caller_role="host",
        confirmed=True,
    )
    assert ok_write["ok"] is True
    assert ok_write["output"]["added"]["text"] == "Added Milestone 13 MCP Bridge"

    summary = hub.get_status_summary()
    assert len(summary) == 1
    assert summary[0]["connected"] is True
    assert summary[0]["tool_count"] == 2
    assert summary[0]["safe_count"] == 1


async def test_teammates_cannot_access_host_only_personal_mcp_server() -> None:
    personal_server = create_demo_mcp_server()
    hub = MCPBridgeHub(configs={})
    hub.register_in_memory_server(
        MCPServerConfig(
            name="personal_gmail",
            enabled=True,
            scope="personal",
            safe_tools=frozenset({"get_project_milestones"}),
        ),
        personal_server,
    )
    await hub.discover_all()

    # Teammate cannot see or invoke personal MCP server tools
    assert hub.list_tools(role="teammate") == []
    assert len(hub.list_tools(role="host")) == 2

    blocked = await hub.call_tool(
        "mcp_personal_gmail_get_project_milestones",
        {},
        caller_role="teammate",
        confirmed=True,
    )
    assert blocked["ok"] is False
    assert "personal mcp server" in blocked["error"].lower()

    # Host CAN call their own personal MCP server
    host_ok = await hub.call_tool(
        "mcp_personal_gmail_get_project_milestones",
        {},
        caller_role="host",
        confirmed=False,
    )
    assert host_ok["ok"] is True


async def test_dashboard_shows_mcp_servers_and_tool_counts(test_settings: Settings) -> None:
    demo_server = create_demo_mcp_server()
    hub = MCPBridgeHub(configs={})
    hub.register_in_memory_server(
        MCPServerConfig(
            name="demo_project",
            enabled=True,
            scope="team",
            safe_tools=frozenset({"get_project_milestones"}),
        ),
        demo_server,
    )
    await hub.discover_all()

    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test"}),
        mcp_bridge=hub,
    )
    with TestClient(app) as client:
        page = client.get("/dashboard")
        assert page.status_code == 200
        assert "MCP Servers" in page.text

        state = client.get("/api/dashboard/state").json()
        assert len(state["mcp_servers"]) == 1
        assert state["mcp_servers"][0]["name"] == "demo_project"
        assert state["mcp_servers"][0]["tool_count"] == 2
        assert state["mcp_servers"][0]["connected"] is True
