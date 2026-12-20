# Plug-and-Play MCP Server Setup Guide

JARVIS uses `fastmcp` to connect to external MCP servers configured in `mcp_servers.json`.

## Safety Defaults
- **Every newly discovered external MCP tool defaults to `CONFIRM_REQUIRED`.**
- Only tools explicitly listed in `safe_tools` auto-run without confirmation.
- Set `"scope": "personal"` for Host-only servers (e.g., personal Gmail or Google Calendar). Teammates are strictly blocked from calling them.
- Set `"scope": "team"` for shared project servers (e.g., a team GitHub repo).

## Example: Adding GitHub & Google Calendar to `mcp_servers.json`

```json
{
  "servers": {
    "demo_project": {
      "enabled": true,
      "transport": "stdio",
      "command": "python",
      "args": ["-m", "brain.demo_mcp_server"],
      "scope": "team",
      "safe_tools": ["get_project_milestones"]
    },
    "team_github": {
      "enabled": false,
      "transport": "stdio",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"],
      "scope": "team",
      "safe_tools": ["list_issues", "get_pull_request"],
      "env": {
        "GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_TOKEN}"
      }
    },
    "personal_calendar": {
      "enabled": false,
      "transport": "http",
      "url": "http://127.0.0.1:9001/mcp",
      "scope": "personal",
      "safe_tools": ["list_upcoming_events"]
    }
  }
}
```

Restart JARVIS (or click **Restart Jarvis Brain** in the system tray) after editing `mcp_servers.json`. Connected servers and tool counts appear automatically in the **MCP Servers** card on the Live Web Dashboard.
