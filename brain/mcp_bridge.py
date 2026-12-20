"""Milestone 13: Plug-and-play MCP Bridge using standalone fastmcp.Client."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shared.safety import ToolSpec, ToolTier

logger = logging.getLogger(__name__)


@dataclass
class MCPServerConfig:
    """Configuration entry loaded from mcp_servers.json."""

    name: str
    enabled: bool = True
    transport: str = "stdio"  # "stdio" or "http"
    command: str | None = None
    args: list[str] = field(default_factory=list)
    url: str | None = None
    scope: str = "personal"  # "personal" (Host only) or "team" (shared with teammates)
    safe_tools: frozenset[str] = frozenset()
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class DiscoveredMCPTool:
    """External MCP tool with strict default CONFIRM_REQUIRED classification."""

    server_name: str
    tool_name: str
    qualified_name: str
    description: str
    parameters_schema: dict[str, Any]
    safety_level: ToolTier
    scope: str

    def to_tool_spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.qualified_name,
            description=f"[MCP:{self.server_name} | {self.scope.upper()}] {self.description}",
            target="brain",
            safety_level=self.safety_level,
            parameters_schema=self.parameters_schema,
        )


def load_mcp_server_configs(path: str | Path = "mcp_servers.json") -> dict[str, MCPServerConfig]:
    """Load enabled/disabled MCP server entries from mcp_servers.json."""
    file_path = Path(path)
    if not file_path.is_file():
        return {}
    raw = json.loads(file_path.read_text(encoding="utf-8"))
    servers_raw = raw.get("servers", {})
    configs: dict[str, MCPServerConfig] = {}
    for name, meta in servers_raw.items():
        if not isinstance(meta, dict):
            continue
        scope = str(meta.get("scope", "personal")).strip().lower()
        if scope not in {"personal", "team"}:
            scope = "personal"
        safe_list = meta.get("safe_tools") or []
        configs[str(name).strip()] = MCPServerConfig(
            name=str(name).strip(),
            enabled=bool(meta.get("enabled", True)),
            transport=str(meta.get("transport", "stdio")).strip().lower(),
            command=meta.get("command"),
            args=[str(a) for a in (meta.get("args") or [])],
            url=meta.get("url"),
            scope=scope,
            safe_tools=frozenset(str(t).strip() for t in safe_list if str(t).strip()),
            env={str(k): str(v) for k, v in (meta.get("env") or {}).items()},
        )
    return configs


def _extract_tool_schema(tool_obj: Any) -> dict[str, Any]:
    for attr in ("input_schema", "parameters", "inputSchema"):
        val = getattr(tool_obj, attr, None)
        if isinstance(val, dict):
            return val
    return {"type": "object", "properties": {}, "required": []}


class MCPBridgeHub:
    """Discovers and invokes tools from configured MCP servers via fastmcp.Client.

    Safety rules:
    - EVERY newly discovered tool defaults to CONFIRM_REQUIRED unless explicitly listed
      in `safe_tools` inside mcp_servers.json.
    - Teammates CANNOT call tools on `scope="personal"` servers (Host only).
    """

    def __init__(
        self,
        configs: dict[str, MCPServerConfig] | None = None,
        *,
        config_path: str | Path = "mcp_servers.json",
    ) -> None:
        self.configs = configs if configs is not None else load_mcp_server_configs(config_path)
        self._targets: dict[str, Any] = {}  # server_name -> FastMCP instance, URL, or stdio dict
        self._tools: dict[str, DiscoveredMCPTool] = {}
        self._server_status: dict[str, dict[str, Any]] = {}

    def register_in_memory_server(self, cfg: MCPServerConfig, server_instance: Any) -> None:
        """Attach an in-memory FastMCP server instance (ideal for zero-overhead tests/local demos)."""
        self.configs[cfg.name] = cfg
        self._targets[cfg.name] = server_instance

    def _build_client_target(self, cfg: MCPServerConfig) -> Any:
        if cfg.name in self._targets:
            return self._targets[cfg.name]
        if cfg.transport == "http":
            if not cfg.url:
                raise ValueError(f"MCP server '{cfg.name}' uses http transport but has no 'url'.")
            return cfg.url
        if cfg.transport == "stdio":
            if not cfg.command:
                raise ValueError(f"MCP server '{cfg.name}' uses stdio transport but has no 'command'.")
            return {
                "mcpServers": {
                    cfg.name: {
                        "command": cfg.command,
                        "args": cfg.args,
                        **({"env": cfg.env} if cfg.env else {}),
                    }
                }
            }
        raise ValueError(f"Unsupported MCP transport '{cfg.transport}' for server '{cfg.name}'.")

    async def discover_server(self, cfg: MCPServerConfig) -> list[DiscoveredMCPTool]:
        """Connect to one MCP server via fastmcp.Client and classify all discovered tools."""
        if not cfg.enabled:
            self._server_status[cfg.name] = {
                "name": cfg.name,
                "scope": cfg.scope,
                "transport": cfg.transport,
                "connected": False,
                "tool_count": 0,
                "safe_count": 0,
                "error": "disabled",
            }
            return []

        try:
            from fastmcp import Client
        except ImportError as exc:
            err = "fastmcp is not installed. Run: pip install fastmcp"
            self._server_status[cfg.name] = {
                "name": cfg.name,
                "scope": cfg.scope,
                "transport": cfg.transport,
                "connected": False,
                "tool_count": 0,
                "safe_count": 0,
                "error": err,
            }
            raise RuntimeError(err) from exc

        target = self._build_client_target(cfg)
        discovered: list[DiscoveredMCPTool] = []
        try:
            async with Client(target) as client:
                raw_tools = await client.list_tools()
        except Exception as exc:  # noqa: BLE001
            self._server_status[cfg.name] = {
                "name": cfg.name,
                "scope": cfg.scope,
                "transport": cfg.transport,
                "connected": False,
                "tool_count": 0,
                "safe_count": 0,
                "error": str(exc),
            }
            logger.warning("Failed to discover MCP server '%s': %s", cfg.name, exc)
            return []

        safe_count = 0
        for tool_obj in raw_tools:
            t_name = str(getattr(tool_obj, "name", "")).strip()
            if not t_name:
                continue
            # STRICT DEFAULT: CONFIRM_REQUIRED unless explicitly allow-listed in safe_tools
            tier = ToolTier.SAFE if t_name in cfg.safe_tools else ToolTier.CONFIRM_REQUIRED
            if tier == ToolTier.SAFE:
                safe_count += 1
            qualified = f"mcp_{cfg.name}_{t_name}"
            item = DiscoveredMCPTool(
                server_name=cfg.name,
                tool_name=t_name,
                qualified_name=qualified,
                description=str(getattr(tool_obj, "description", "") or f"MCP tool {t_name}"),
                parameters_schema=_extract_tool_schema(tool_obj),
                safety_level=tier,
                scope=cfg.scope,
            )
            self._tools[qualified] = item
            discovered.append(item)

        self._server_status[cfg.name] = {
            "name": cfg.name,
            "scope": cfg.scope,
            "transport": cfg.transport,
            "connected": True,
            "tool_count": len(discovered),
            "safe_count": safe_count,
            "error": None,
        }
        return discovered

    async def discover_all(self) -> list[DiscoveredMCPTool]:
        """Discover tools from all enabled servers configured in mcp_servers.json."""
        all_tools: list[DiscoveredMCPTool] = []
        for cfg in self.configs.values():
            all_tools.extend(await self.discover_server(cfg))
        return all_tools

    def get_tool(self, qualified_or_short_name: str) -> DiscoveredMCPTool | None:
        if qualified_or_short_name in self._tools:
            return self._tools[qualified_or_short_name]
        for tool in self._tools.values():
            if tool.tool_name == qualified_or_short_name:
                return tool
        return None

    def list_tools(self, *, role: str = "host") -> list[DiscoveredMCPTool]:
        """Return discovered MCP tools visible to role (teammates see only scope='team')."""
        if role == "host":
            return list(self._tools.values())
        return [t for t in self._tools.values() if t.scope == "team"]

    def get_status_summary(self) -> list[dict[str, Any]]:
        """Dashboard summary of configured MCP servers and their discovered tool counts."""
        rows: list[dict[str, Any]] = []
        for name, cfg in self.configs.items():
            st = self._server_status.get(name)
            if st is not None:
                rows.append(st)
            else:
                rows.append(
                    {
                        "name": cfg.name,
                        "scope": cfg.scope,
                        "transport": cfg.transport,
                        "connected": False,
                        "tool_count": 0,
                        "safe_count": 0,
                        "error": None if cfg.enabled else "disabled",
                    }
                )
        return rows

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        caller_role: str = "host",
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """Invoke an external MCP tool respecting scope and CONFIRM_REQUIRED rules."""
        tool = self.get_tool(tool_name)
        if tool is None:
            return {"ok": False, "error": f"Unknown MCP tool '{tool_name}'.", "output": None}

        if caller_role != "host" and tool.scope != "team":
            return {
                "ok": False,
                "error": f"Teammates cannot access Host-only personal MCP server '{tool.server_name}'.",
                "output": None,
            }

        if tool.safety_level == ToolTier.CONFIRM_REQUIRED and not confirmed:
            return {
                "ok": False,
                "confirmation_required": True,
                "error": f"MCP tool '{tool.tool_name}' on '{tool.server_name}' requires explicit confirmation.",
                "output": None,
            }

        from fastmcp import Client

        cfg = self.configs[tool.server_name]
        target = self._build_client_target(cfg)
        try:
            async with Client(target) as client:
                result = await client.call_tool(tool.tool_name, arguments or {})
            data = getattr(result, "data", None)
            if data is None:
                content = getattr(result, "content", None)
                data = [getattr(c, "text", str(c)) for c in content] if content else str(result)
            return {
                "ok": True,
                "server": tool.server_name,
                "tool": tool.tool_name,
                "safety_level": tool.safety_level.value,
                "output": data,
                "error": None,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "server": tool.server_name,
                "tool": tool.tool_name,
                "safety_level": tool.safety_level.value,
                "output": None,
                "error": f"MCP call error: {exc}",
            }
