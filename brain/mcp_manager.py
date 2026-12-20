"""Clean MCP Client Manager built on the official Python MCP SDK v2 (``mcp>=2.0.0``).

Supports connecting everyday apps (GitHub, Google Calendar, Gmail, etc.) over
both ``stdio`` and ``Streamable HTTP`` transports configured in ``mcp_servers.json``:

- Lazy loading: enabled servers are connected only on first use so Jarvis starts
  instantly and an offline/unconfigured server never blocks startup.
- Safety-first defaults (via ``brain.safety``):
  - Read-only tools (``get_``, ``list_``, ``search_``, ``read_``, ``fetch_``) -> ``SAFE``.
  - All other tools -> ``CONFIRM_REQUIRED`` with a plain-English preview of exact arguments.
  - Per-server ``read_only_lock`` blocks non-read-only tools completely when enabled.
  - All tool outputs are wrapped as untrusted external content.
- Secrets: ``${ENV_VAR}`` and ``keyring:SECRET_NAME`` placeholders are resolved at
  connect time from OS keyring / environment (`.env`), never stored raw or logged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from brain.safety import (
    SafetyGate,
    ToolSpec,
    ToolTier,
    build_mcp_confirmation_preview,
    classify_mcp_tool_safety,
    wrap_mcp_untrusted_content,
)
from shared.secrets_store import SecretsStore

logger = logging.getLogger(__name__)

_ENV_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_KEYRING_PREFIX = "keyring:"
_SUPPORTED_HTTP_TRANSPORTS = frozenset({"streamable_http", "streamable-http", "http"})
_DEFAULT_CONNECT_TIMEOUT_S = 15.0


@dataclass
class MCPPluginConfig:
    """Configuration entry for a single MCP plug-in server from ``mcp_servers.json``."""

    name: str
    enabled: bool = False
    transport: str = "stdio"  # "stdio" or "streamable_http"
    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    scope: str = "personal"  # "personal" (owner only) or "team"
    read_only_lock: bool = True
    description: str = ""
    token_secret: str = ""
    safe_tools: frozenset[str] = frozenset()

    @property
    def normalized_transport(self) -> str:
        t = (self.transport or "stdio").strip().lower()
        if t in _SUPPORTED_HTTP_TRANSPORTS:
            return "streamable_http"
        return t


@dataclass
class ManagedMCPTool:
    """Discovered MCP tool registered into Jarvis's tool registry."""

    server_name: str
    tool_name: str
    qualified_name: str
    description: str
    parameters_schema: dict[str, Any]
    safety_level: ToolTier
    scope: str

    def to_tool_spec(self) -> ToolSpec:
        label = "READ-ONLY" if self.safety_level == ToolTier.SAFE else "CONFIRM"
        return ToolSpec(
            name=self.qualified_name,
            description=f"[MCP:{self.server_name} | {label} | {self.scope.upper()}] {self.description}",
            target="brain",
            safety_level=self.safety_level,
            parameters_schema=self.parameters_schema,
        )


def load_mcp_plugin_configs(path: str | Path = "mcp_servers.json") -> dict[str, MCPPluginConfig]:
    """Load MCP plug-in definitions from ``mcp_servers.json`` (tolerates missing/invalid file)."""
    file_path = Path(path)
    if not file_path.is_file():
        return {}
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Could not parse MCP config '%s': %s", file_path, exc)
        return {}

    servers_raw = raw.get("servers", {}) if isinstance(raw, dict) else {}
    if not isinstance(servers_raw, dict):
        return {}

    configs: dict[str, MCPPluginConfig] = {}
    for raw_name, meta in servers_raw.items():
        if not isinstance(meta, dict):
            continue
        name = str(raw_name).strip()
        if not name:
            continue
        scope = str(meta.get("scope", "personal")).strip().lower()
        if scope not in {"personal", "team"}:
            scope = "personal"
        safe_list = meta.get("safe_tools") or []
        configs[name] = MCPPluginConfig(
            name=name,
            enabled=bool(meta.get("enabled", False)),
            transport=str(meta.get("transport", "stdio")).strip().lower(),
            command=str(meta["command"]).strip() if meta.get("command") else None,
            args=[str(a) for a in (meta.get("args") or [])],
            env={str(k): str(v) for k, v in (meta.get("env") or {}).items()},
            url=str(meta["url"]).strip() if meta.get("url") else None,
            headers={str(k): str(v) for k, v in (meta.get("headers") or {}).items()},
            scope=scope,
            read_only_lock=bool(meta.get("read_only_lock", True)),
            description=str(meta.get("description", "") or "").strip(),
            token_secret=str(meta.get("token_secret", "") or "").strip(),
            safe_tools=frozenset(str(t).strip() for t in safe_list if str(t).strip()),
        )
    return configs


def _extract_tool_schema(tool_obj: Any) -> dict[str, Any]:
    for attr in ("input_schema", "inputSchema", "parameters"):
        val = getattr(tool_obj, attr, None)
        if isinstance(val, dict):
            return val
    return {"type": "object", "properties": {}, "required": []}


def _extract_call_result_data(result: Any) -> Any:
    """Extract structured or text payload from an MCP SDK v2 ``CallToolResult``."""
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured
    data = getattr(result, "data", None)
    if data is not None:
        return data
    content = getattr(result, "content", None)
    if content:
        parts: list[Any] = []
        for item in content:
            text = getattr(item, "text", None)
            if text is not None:
                parts.append(text)
            else:
                parts.append(str(item))
        return parts[0] if len(parts) == 1 else parts
    return str(result)


class _StreamableHttpTransport:
    """Minimal MCP SDK ``Transport`` wrapper adding custom HTTP headers to ``streamable_http_client``."""

    def __init__(self, url: str, headers: dict[str, str] | None = None) -> None:
        self.url = url
        self.headers = headers or {}
        self._cm: Any = None
        self._http_client: Any = None

    async def __aenter__(self) -> tuple[Any, Any]:
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        if self.headers:
            self._http_client = create_mcp_http_client(headers=self.headers)
            await self._http_client.__aenter__()
        self._cm = streamable_http_client(self.url, http_client=self._http_client)
        return await self._cm.__aenter__()

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        try:
            if self._cm is not None:
                return await self._cm.__aexit__(exc_type, exc, tb)
        finally:
            if self._http_client is not None:
                await self._http_client.__aexit__(exc_type, exc, tb)
                self._http_client = None


class MCPClientManager:
    """Lazy, safety-first MCP client manager powered by ``mcp.Client`` (SDK v2)."""

    def __init__(
        self,
        configs: dict[str, MCPPluginConfig] | None = None,
        *,
        config_path: str | Path = "mcp_servers.json",
        safety_gate: SafetyGate | None = None,
        secrets_store: SecretsStore | None = None,
        client_factory: Callable[[MCPPluginConfig], Any] | None = None,
        connect_timeout_s: float = _DEFAULT_CONNECT_TIMEOUT_S,
    ) -> None:
        self.config_path = Path(config_path)
        self.configs: dict[str, MCPPluginConfig] = (
            dict(configs) if configs is not None else load_mcp_plugin_configs(self.config_path)
        )
        self.safety_gate = safety_gate
        self.secrets_store = secrets_store or SecretsStore()
        self._client_factory = client_factory
        self.connect_timeout_s = max(1.0, float(connect_timeout_s))

        self._tools: dict[str, ManagedMCPTool] = {}
        self._server_tools: dict[str, list[str]] = {}
        self._attempted: set[str] = set()
        self._locks: dict[str, asyncio.Lock] = {}
        self._server_status: dict[str, dict[str, Any]] = {}

        # Initialize status metadata WITHOUT connecting (strict lazy loading).
        for cfg in self.configs.values():
            self._server_status[cfg.name] = self._build_initial_status(cfg)

    def _build_initial_status(self, cfg: MCPPluginConfig) -> dict[str, Any]:
        return {
            "name": cfg.name,
            "description": cfg.description,
            "enabled": cfg.enabled,
            "read_only_lock": cfg.read_only_lock,
            "transport": cfg.normalized_transport,
            "scope": cfg.scope,
            "connected": False,
            "lazy": True,
            "status": "disabled" if not cfg.enabled else "idle",
            "tool_count": 0,
            "safe_count": 0,
            "confirm_count": 0,
            "token_secret": cfg.token_secret,
            "token_configured": self._is_token_configured(cfg),
            "error": None if cfg.enabled else "disabled",
        }

    def _get_lock(self, server_name: str) -> asyncio.Lock:
        lock = self._locks.get(server_name)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[server_name] = lock
        return lock

    def _lookup_secret(self, name: str) -> str:
        """Resolve a secret from OS keyring first, then environment (`.env`)."""
        key = (name or "").strip()
        if not key:
            return ""
        val = self.secrets_store.get_secret(key, fallback_env=True)
        if val:
            return val
        return os.environ.get(key, "").strip()

    def _resolve_value(self, raw: str) -> tuple[str, list[str]]:
        """Expand ``keyring:NAME`` and ``${ENV_VAR}`` placeholders without exposing values."""
        missing: list[str] = []
        if raw.startswith(_KEYRING_PREFIX):
            secret_name = raw[len(_KEYRING_PREFIX) :].strip()
            resolved = self._lookup_secret(secret_name)
            if not resolved:
                missing.append(secret_name)
            return resolved, missing

        def _replace(match: re.Match[str]) -> str:
            var_name = match.group(1)
            val = self._lookup_secret(var_name)
            if not val:
                missing.append(var_name)
                return ""
            return val

        return _ENV_PLACEHOLDER_RE.sub(_replace, raw), missing

    def _is_token_configured(self, cfg: MCPPluginConfig) -> bool:
        """Check whether referenced secret placeholders are populated (without exposing them)."""
        refs: set[str] = set()
        if cfg.token_secret:
            refs.add(cfg.token_secret)
        for val in (*cfg.env.values(), *cfg.headers.values()):
            if val.startswith(_KEYRING_PREFIX):
                refs.add(val[len(_KEYRING_PREFIX) :].strip())
            else:
                refs.update(_ENV_PLACEHOLDER_RE.findall(val))
        if not refs:
            return True
        return all(bool(self._lookup_secret(r)) for r in refs if r)

    def _build_client_target(self, cfg: MCPPluginConfig) -> Any:
        """Construct an MCP SDK v2 target (``StdioServerParameters``, URL, or Transport)."""
        transport = cfg.normalized_transport
        if transport == "streamable_http":
            if not cfg.url:
                raise ValueError(f"MCP server '{cfg.name}' uses streamable_http but has no 'url'.")
            resolved_headers: dict[str, str] = {}
            missing_vars: list[str] = []
            for k, v in cfg.headers.items():
                resolved, miss = self._resolve_value(v)
                missing_vars.extend(miss)
                if resolved:
                    resolved_headers[k] = resolved
            if missing_vars:
                names = ", ".join(sorted(set(missing_vars)))
                raise ValueError(f"Missing secret(s) in keyring/.env: {names}")
            if resolved_headers:
                return _StreamableHttpTransport(cfg.url, headers=resolved_headers)
            return cfg.url

        if transport == "stdio":
            if not cfg.command:
                raise ValueError(f"MCP server '{cfg.name}' uses stdio but has no 'command'.")
            resolved_env: dict[str, str] = {}
            missing_vars = []
            for k, v in cfg.env.items():
                resolved, miss = self._resolve_value(v)
                missing_vars.extend(miss)
                if resolved:
                    resolved_env[k] = resolved
            if missing_vars:
                names = ", ".join(sorted(set(missing_vars)))
                raise ValueError(f"Missing secret(s) in keyring/.env: {names}")
            merged_env = dict(os.environ)
            merged_env.update(resolved_env)
            return StdioServerParameters(
                command=cfg.command,
                args=list(cfg.args),
                env=merged_env,
            )

        raise ValueError(f"Unsupported MCP transport '{cfg.transport}' for server '{cfg.name}'.")

    @asynccontextmanager
    async def _open_client(self, cfg: MCPPluginConfig) -> AsyncIterator[Any]:
        if self._client_factory is not None:
            cm = self._client_factory(cfg)
            async with cm as client:
                yield client
            return
        target = self._build_client_target(cfg)
        async with Client(target) as client:
            yield client

    def _unregister_server_tools(self, server_name: str) -> None:
        qnames = self._server_tools.pop(server_name, [])
        for qname in qnames:
            self._tools.pop(qname, None)
            if self.safety_gate is not None:
                # SafetyGate stores registered specs in _tools; remove disabled server tools cleanly.
                self.safety_gate._tools.pop(qname, None)  # noqa: SLF001

    def _register_tool(self, tool: ManagedMCPTool) -> None:
        self._tools[tool.qualified_name] = tool
        if self.safety_gate is not None:
            try:
                spec = tool.to_tool_spec()
            except ValueError:
                # Fail closed if a server/tool name trips a mandatory confirmation rule.
                tool.safety_level = ToolTier.CONFIRM_REQUIRED
                spec = tool.to_tool_spec()
            self.safety_gate.register(spec)

    async def discover_server(self, server_name: str, *, force: bool = False) -> list[ManagedMCPTool]:
        """Connect to one MCP server lazily, discover its tools, and register them."""
        cfg = self.configs.get(server_name)
        if cfg is None:
            return []

        if not cfg.enabled:
            self._unregister_server_tools(cfg.name)
            self._attempted.discard(cfg.name)
            self._server_status[cfg.name] = self._build_initial_status(cfg)
            return []

        async with self._get_lock(cfg.name):
            if not force and cfg.name in self._attempted:
                return [self._tools[q] for q in self._server_tools.get(cfg.name, []) if q in self._tools]

            self._attempted.add(cfg.name)
            try:
                async with asyncio.timeout(self.connect_timeout_s):
                    async with self._open_client(cfg) as client:
                        res = await client.list_tools()
                        raw_tools = getattr(res, "tools", res) or []
            except Exception as exc:  # noqa: BLE001
                self._unregister_server_tools(cfg.name)
                err_msg = str(exc) or type(exc).__name__
                logger.warning("MCP server '%s' unavailable (Jarvis continues normally): %s", cfg.name, err_msg)
                self._server_status[cfg.name] = {
                    **self._build_initial_status(cfg),
                    "connected": False,
                    "status": "error",
                    "error": err_msg,
                }
                return []

            self._unregister_server_tools(cfg.name)
            discovered: list[ManagedMCPTool] = []
            qnames: list[str] = []
            safe_count = 0
            confirm_count = 0

            for tool_obj in raw_tools:
                t_name = str(getattr(tool_obj, "name", "") or "").strip()
                if not t_name:
                    continue
                tier = classify_mcp_tool_safety(t_name)
                qualified = f"mcp_{cfg.name}_{t_name}"
                desc = str(getattr(tool_obj, "description", "") or f"MCP tool {t_name}").strip()
                item = ManagedMCPTool(
                    server_name=cfg.name,
                    tool_name=t_name,
                    qualified_name=qualified,
                    description=desc,
                    parameters_schema=_extract_tool_schema(tool_obj),
                    safety_level=tier,
                    scope=cfg.scope,
                )
                self._register_tool(item)
                if item.safety_level == ToolTier.SAFE:
                    safe_count += 1
                else:
                    confirm_count += 1
                discovered.append(item)
                qnames.append(qualified)

            self._server_tools[cfg.name] = qnames
            self._server_status[cfg.name] = {
                **self._build_initial_status(cfg),
                "connected": True,
                "status": "connected",
                "tool_count": len(discovered),
                "safe_count": safe_count,
                "confirm_count": confirm_count,
                "error": None,
            }
            return discovered

    async def ensure_server_loaded(self, server_name: str) -> list[ManagedMCPTool]:
        """Alias emphasizing lazy on-first-use loading."""
        return await self.discover_server(server_name, force=False)

    async def discover_all(self, *, force: bool = False) -> list[ManagedMCPTool]:
        """Lazily discover tools from all enabled servers, isolating any offline server."""
        all_tools: list[ManagedMCPTool] = []
        for name, cfg in self.configs.items():
            if not cfg.enabled:
                self._server_status[name] = self._build_initial_status(cfg)
                continue
            all_tools.extend(await self.discover_server(name, force=force))
        return all_tools

    def get_tool(self, qualified_or_short_name: str) -> ManagedMCPTool | None:
        if qualified_or_short_name in self._tools:
            return self._tools[qualified_or_short_name]
        for tool in self._tools.values():
            if tool.tool_name == qualified_or_short_name:
                return tool
        return None

    def list_tools(self, *, role: str = "host") -> list[ManagedMCPTool]:
        if role == "host":
            return list(self._tools.values())
        return [t for t in self._tools.values() if t.scope == "team"]

    def get_status_summary(self) -> list[dict[str, Any]]:
        """Return safe status entries for the Web Dashboard Settings card."""
        rows: list[dict[str, Any]] = []
        for name, cfg in self.configs.items():
            st = dict(self._server_status.get(name) or self._build_initial_status(cfg))
            st["enabled"] = cfg.enabled
            st["read_only_lock"] = cfg.read_only_lock
            st["token_configured"] = self._is_token_configured(cfg)
            rows.append(st)
        return rows

    def _persist_server_flags(self, server_name: str, cfg: MCPPluginConfig) -> None:
        """Persist ``enabled`` / ``read_only_lock`` changes back to ``mcp_servers.json``."""
        raw: dict[str, Any] = {"servers": {}}
        if self.config_path.is_file():
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
            except (OSError, ValueError):
                pass
        servers = raw.setdefault("servers", {})
        if not isinstance(servers, dict):
            servers = {}
            raw["servers"] = servers
        entry = servers.get(server_name)
        if not isinstance(entry, dict):
            entry = {"transport": cfg.normalized_transport, "scope": cfg.scope}
            servers[server_name] = entry
        entry["enabled"] = cfg.enabled
        entry["read_only_lock"] = cfg.read_only_lock

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.config_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(self.config_path)

    def set_server_options(
        self,
        server_name: str,
        *,
        enabled: bool | None = None,
        read_only_lock: bool | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Toggle a configured server's ``enabled`` or ``read_only_lock`` setting."""
        cfg = self.configs.get(server_name)
        if cfg is None:
            raise KeyError(f"Unknown MCP server '{server_name}'.")

        if enabled is not None:
            new_enabled = bool(enabled)
            if new_enabled != cfg.enabled:
                cfg.enabled = new_enabled
                self._attempted.discard(cfg.name)
                if not cfg.enabled:
                    self._unregister_server_tools(cfg.name)
                    self._server_status[cfg.name] = self._build_initial_status(cfg)
                else:
                    self._server_status[cfg.name] = {
                        **self._build_initial_status(cfg),
                        "status": "idle",
                        "error": None,
                    }

        if read_only_lock is not None:
            cfg.read_only_lock = bool(read_only_lock)
            if cfg.name in self._server_status:
                self._server_status[cfg.name]["read_only_lock"] = cfg.read_only_lock

        if persist:
            self._persist_server_flags(cfg.name, cfg)

        return dict(self._server_status.get(cfg.name) or self._build_initial_status(cfg))

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        server_name: str | None = None,
        caller_role: str = "host",
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """Invoke an MCP tool lazily with Read-Only Lock, confirmation preview, and untrusted wrapping."""
        args = dict(arguments or {})

        # Lazy load on first use if caller knows the server or tool isn't loaded yet.
        tool = self.get_tool(tool_name)
        if tool is None and server_name:
            await self.ensure_server_loaded(server_name)
            tool = self.get_tool(tool_name)
        if tool is None:
            for name, cfg in self.configs.items():
                if cfg.enabled and name not in self._attempted:
                    await self.ensure_server_loaded(name)
            tool = self.get_tool(tool_name)

        if tool is None:
            return {
                "ok": False,
                "error": f"Unknown MCP tool '{tool_name}'.",
                "output": None,
                "untrusted_wrapped": False,
            }

        cfg = self.configs.get(tool.server_name)
        if cfg is None or not cfg.enabled:
            return {
                "ok": False,
                "error": f"MCP server '{tool.server_name}' is disabled.",
                "output": None,
                "untrusted_wrapped": False,
            }

        if caller_role != "host" and tool.scope != "team":
            return {
                "ok": False,
                "error": f"Teammates cannot access Host-only personal MCP server '{tool.server_name}'.",
                "output": None,
                "untrusted_wrapped": False,
            }

        if cfg.read_only_lock and tool.safety_level != ToolTier.SAFE:
            return {
                "ok": False,
                "read_only_locked": True,
                "server": tool.server_name,
                "tool": tool.tool_name,
                "safety_level": tool.safety_level.value,
                "error": (
                    f"Blocked '{tool.tool_name}' because Read-Only Lock is ON for "
                    f"'{tool.server_name}'. Turn off Read-Only Lock in Settings to allow write actions."
                ),
                "output": None,
                "untrusted_wrapped": False,
            }

        if tool.safety_level == ToolTier.CONFIRM_REQUIRED and not confirmed:
            preview = build_mcp_confirmation_preview(
                tool.server_name,
                tool.tool_name,
                args,
                description=tool.description,
            )
            return {
                "ok": False,
                "confirmation_required": True,
                "server": tool.server_name,
                "tool": tool.tool_name,
                "safety_level": tool.safety_level.value,
                "preview": preview,
                "error": preview["preview_text"],
                "output": None,
                "untrusted_wrapped": False,
            }

        try:
            async with asyncio.timeout(self.connect_timeout_s):
                async with self._open_client(cfg) as client:
                    result = await client.call_tool(tool.tool_name, args)
        except Exception as exc:  # noqa: BLE001
            err_msg = str(exc) or type(exc).__name__
            return {
                "ok": False,
                "server": tool.server_name,
                "tool": tool.tool_name,
                "safety_level": tool.safety_level.value,
                "output": None,
                "error": f"MCP call failed: {err_msg}",
                "untrusted_wrapped": False,
            }

        raw_data = _extract_call_result_data(result)
        is_err = bool(getattr(result, "is_error", False))
        wrapped = wrap_mcp_untrusted_content(tool.server_name, tool.tool_name, raw_data)
        return {
            "ok": not is_err,
            "server": tool.server_name,
            "tool": tool.tool_name,
            "qualified_name": tool.qualified_name,
            "safety_level": tool.safety_level.value,
            "output": wrapped,
            "untrusted_wrapped": True,
            "error": wrapped if is_err else None,
        }
