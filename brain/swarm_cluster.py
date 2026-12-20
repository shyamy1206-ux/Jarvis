"""Milestone 41: Roommate Swarm Brain launcher using llama.cpp RPC backend.

Pools spare RAM/VRAM across consenting roommates' laptops over a private
Tailscale or local room LAN with zero API keys, strict version pinning,
per-laptop memory caps, and automatic fallback to single-laptop Ollama
if a worker mismatches or drops offline mid-session.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

import httpx

logger = logging.getLogger(__name__)

BrainMode = Literal["local", "swarm", "cloud"]

BRAIN_MODE_LABELS: dict[BrainMode, str] = {
    "local": "Local Single Laptop",
    "swarm": "Roommate Swarm",
    "cloud": "Cloud",
}

_MODE_ALIASES: dict[str, BrainMode] = {
    "local": "local",
    "local_single_laptop": "local",
    "local single laptop": "local",
    "single": "local",
    "ollama": "local",
    "swarm": "swarm",
    "roommate_swarm": "swarm",
    "roommate swarm": "swarm",
    "rpc": "swarm",
    "cloud": "cloud",
    "gemini": "cloud",
}

# Tailscale / CGNAT IPv4 range (RFC 6598)
_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
_FORBIDDEN_HOSTS = frozenset({"0.0.0.0", "::", "*", "[::]", ""})

DEFAULT_SWARM_CONFIG_PATH = "swarm_nodes.json"
DEFAULT_PINNED_RELEASE = "b5200"


def normalize_brain_mode(mode: str) -> BrainMode:
    """Normalize a brain mode string or UI label into 'local', 'swarm', or 'cloud'."""
    key = (mode or "").strip().lower()
    if key not in _MODE_ALIASES:
        raise ValueError(
            f"Unsupported brain mode '{mode}'. Choose 'local', 'swarm', or 'cloud'."
        )
    return _MODE_ALIASES[key]


def normalize_release_tag(tag: str) -> str:
    """Normalize a llama.cpp release tag for exact version comparison."""
    return (tag or "").strip()


def is_safe_private_ip(host: str) -> tuple[bool, str]:
    """Verify a swarm node host is a safe private/Tailscale/loopback address.

    Never allows wildcard bind addresses like 0.0.0.0 or ::.
    """
    cleaned = (host or "").strip()
    if cleaned in _FORBIDDEN_HOSTS:
        return False, f"Unsafe wildcard host '{cleaned or '<empty>'}' is forbidden."

    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        # Allow local mDNS (.local) or Tailscale MagicDNS (*.ts.net) hostnames
        lower = cleaned.lower()
        if lower.endswith(".local") or lower.endswith(".ts.net"):
            return True, "Trusted private hostname."
        return False, f"Host '{cleaned}' is not a private IP, Tailscale IP, or .local/.ts.net hostname."

    if addr.is_unspecified:
        return False, f"Unsafe unspecified address '{cleaned}' is forbidden."
    if addr.is_loopback:
        return True, "Loopback address."
    if isinstance(addr, ipaddress.IPv4Address) and addr in _TAILSCALE_NET:
        return True, "Tailscale private address (100.64.0.0/10)."
    if addr.is_private or addr.is_link_local:
        return True, "Private LAN / link-local address."
    return False, f"Public/non-private IP '{cleaned}' is not allowed for Roommate Swarm."


def format_pooled_memory_label(online_laptops: int, pooled_memory_mb: int) -> str:
    """Format pooled memory summary, e.g. '3 Laptops Online — 42 GB Shared Pool'."""
    laptop_word = "Laptop" if online_laptops == 1 else "Laptops"
    gb_val = pooled_memory_mb / 1024.0
    if abs(gb_val - round(gb_val)) < 0.05:
        gb_text = f"{int(round(gb_val))} GB"
    else:
        gb_text = f"{gb_val:.1f} GB"
    return f"{online_laptops} {laptop_word} Online — {gb_text} Shared Pool"


@dataclass
class SwarmNodeConfig:
    """Configuration for one consenting roommate's helper laptop."""

    node_id: str
    label: str
    host: str
    port: int = 50052
    health_port: int = 50053
    max_memory_mb: int = 8192
    enabled: bool = True
    owner: str = ""

    def __post_init__(self) -> None:
        self.node_id = self.node_id.strip()
        self.label = (self.label or self.node_id).strip()
        self.host = self.host.strip()
        self.owner = self.owner.strip()
        if not self.node_id:
            raise ValueError("node_id must not be empty.")
        safe, reason = is_safe_private_ip(self.host)
        if not safe:
            raise ValueError(f"Invalid swarm node '{self.node_id}': {reason}")
        if not (1 <= int(self.port) <= 65535):
            raise ValueError(f"Invalid RPC port for '{self.node_id}': {self.port}")
        if not (1 <= int(self.health_port) <= 65535):
            raise ValueError(f"Invalid health port for '{self.node_id}': {self.health_port}")
        if int(self.max_memory_mb) <= 0:
            raise ValueError(f"max_memory_mb must be positive for '{self.node_id}'.")
        self.port = int(self.port)
        self.health_port = int(self.health_port)
        self.max_memory_mb = int(self.max_memory_mb)

    @property
    def endpoint(self) -> str:
        return f"{self.host}:{self.port}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "label": self.label,
            "owner": self.owner,
            "host": self.host,
            "port": self.port,
            "health_port": self.health_port,
            "max_memory_mb": self.max_memory_mb,
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SwarmNodeConfig:
        return cls(
            node_id=str(raw.get("node_id") or "").strip(),
            label=str(raw.get("label") or raw.get("node_id") or "").strip(),
            host=str(raw.get("host") or "").strip(),
            port=int(raw.get("port", 50052)),
            health_port=int(raw.get("health_port", 50053)),
            max_memory_mb=int(raw.get("max_memory_mb", 8192)),
            enabled=bool(raw.get("enabled", True)),
            owner=str(raw.get("owner") or "").strip(),
        )


@dataclass
class WorkerHealth:
    """Health & version check result for a single roommate RPC worker."""

    node_id: str
    label: str
    endpoint: str
    online: bool
    llama_cpp_version: str = ""
    available_memory_mb: int = 0
    version_match: bool = False
    error: str = ""
    latency_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "label": self.label,
            "endpoint": self.endpoint,
            "online": self.online,
            "llama_cpp_version": self.llama_cpp_version,
            "available_memory_mb": self.available_memory_mb,
            "version_match": self.version_match,
            "error": self.error,
            "latency_ms": round(self.latency_ms, 1),
        }


@dataclass
class SwarmClusterConfig:
    """Top-level configuration backed by swarm_nodes.json."""

    pinned_llama_cpp_release: str = DEFAULT_PINNED_RELEASE
    model_name: str = "qwen2.5:32b-q4_k_m"
    model_path: str = "models/qwen2.5-32b-instruct-q4_k_m.gguf"
    host_memory_limit_mb: int = 16384
    llama_server_bin: str = "llama-server"
    llama_server_host: str = "127.0.0.1"
    llama_server_port: int = 8080
    default_rpc_port: int = 50052
    default_health_port: int = 50053
    health_timeout_seconds: float = 2.0
    nodes: list[SwarmNodeConfig] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.pinned_llama_cpp_release = normalize_release_tag(self.pinned_llama_cpp_release)
        if not self.pinned_llama_cpp_release:
            raise ValueError("pinned_llama_cpp_release must be set in swarm_nodes.json.")
        safe, reason = is_safe_private_ip(self.llama_server_host)
        if not safe:
            raise ValueError(f"Invalid llama_server_host: {reason}")
        if self.host_memory_limit_mb < 0:
            raise ValueError("host_memory_limit_mb cannot be negative.")
        if self.health_timeout_seconds <= 0:
            raise ValueError("health_timeout_seconds must be positive.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "pinned_llama_cpp_release": self.pinned_llama_cpp_release,
            "model_name": self.model_name,
            "model_path": self.model_path,
            "host_memory_limit_mb": self.host_memory_limit_mb,
            "llama_server_bin": self.llama_server_bin,
            "llama_server_host": self.llama_server_host,
            "llama_server_port": self.llama_server_port,
            "default_rpc_port": self.default_rpc_port,
            "default_health_port": self.default_health_port,
            "health_timeout_seconds": self.health_timeout_seconds,
            "nodes": [n.to_dict() for n in self.nodes],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SwarmClusterConfig:
        nodes = [SwarmNodeConfig.from_dict(item) for item in (raw.get("nodes") or [])]
        return cls(
            pinned_llama_cpp_release=str(raw.get("pinned_llama_cpp_release") or DEFAULT_PINNED_RELEASE),
            model_name=str(raw.get("model_name") or "qwen2.5:32b-q4_k_m"),
            model_path=str(raw.get("model_path") or "models/qwen2.5-32b-instruct-q4_k_m.gguf"),
            host_memory_limit_mb=int(raw.get("host_memory_limit_mb", 16384)),
            llama_server_bin=str(raw.get("llama_server_bin") or "llama-server"),
            llama_server_host=str(raw.get("llama_server_host") or "127.0.0.1"),
            llama_server_port=int(raw.get("llama_server_port", 8080)),
            default_rpc_port=int(raw.get("default_rpc_port", 50052)),
            default_health_port=int(raw.get("default_health_port", 50053)),
            health_timeout_seconds=float(raw.get("health_timeout_seconds", 2.0)),
            nodes=nodes,
        )

    @classmethod
    def from_json_file(cls, path: str | Path) -> SwarmClusterConfig:
        p = Path(path)
        if not p.is_file():
            logger.warning("Swarm config '%s' not found; using default empty config.", p)
            return cls()
        data = json.loads(p.read_text(encoding="utf-8"))
        return cls.from_dict(data)

    def save_json_file(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        return p


@dataclass
class SwarmLaunchResult:
    """Outcome of a swarm launch or retry attempt."""

    ok: bool
    active_mode: BrainMode
    active_model: str
    fallback_triggered: bool = False
    fallback_reason: str = ""
    command: list[str] = field(default_factory=list)
    rpc_endpoints: list[str] = field(default_factory=list)
    online_nodes: list[str] = field(default_factory=list)
    mismatched_nodes: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    pooled_memory_mb: int = 0
    pooled_memory_label: str = ""
    pid: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "active_mode": self.active_mode,
            "active_model": self.active_model,
            "fallback_triggered": self.fallback_triggered,
            "fallback_reason": self.fallback_reason,
            "command": list(self.command),
            "rpc_endpoints": list(self.rpc_endpoints),
            "online_nodes": list(self.online_nodes),
            "mismatched_nodes": list(self.mismatched_nodes),
            "warnings": list(self.warnings),
            "pooled_memory_mb": self.pooled_memory_mb,
            "pooled_memory_label": self.pooled_memory_label,
            "pid": self.pid,
        }


HealthProbeFn = Callable[[SwarmNodeConfig, float], dict[str, Any]]
ProcessLauncherFn = Callable[[list[str]], Any]


def default_worker_health_probe(node: SwarmNodeConfig, timeout_s: float = 2.0) -> dict[str, Any]:
    """Probe a roommate worker's lightweight HTTP health endpoint with a strict timeout.

    Expected JSON payload from scripts/start_swarm_worker.ps1 health listener:
    {"status": "ok", "llama_cpp_version": "b5200", "available_memory_mb": 8192}
    """
    url = f"http://{node.host}:{node.health_port}/health"
    started = time.monotonic()
    with httpx.Client(timeout=timeout_s) as client:
        resp = client.get(url)
    latency_ms = (time.monotonic() - started) * 1000.0
    if resp.status_code >= 400:
        return {
            "online": False,
            "error": f"Health endpoint returned HTTP {resp.status_code}",
            "latency_ms": latency_ms,
        }
    data = resp.json()
    version = str(
        data.get("llama_cpp_version")
        or data.get("version")
        or data.get("release_tag")
        or ""
    ).strip()
    reported_mem = int(data.get("available_memory_mb", node.max_memory_mb))
    return {
        "online": bool(data.get("status", "ok") in {"ok", "healthy", "online", True}),
        "llama_cpp_version": version,
        "available_memory_mb": reported_mem,
        "latency_ms": latency_ms,
    }


def _default_popen_launcher(cmd: list[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class SwarmClusterManager:
    """Manages approved roommate RPC nodes, version pinning, llama-server launch, and safe fallback."""

    def __init__(
        self,
        config_path: str | Path = DEFAULT_SWARM_CONFIG_PATH,
        *,
        config: SwarmClusterConfig | None = None,
        ollama_model: str = "qwen2.5:7b",
        cloud_model: str = "gemini-3.5-flash-lite",
        default_mode: str = "local",
        health_probe_fn: HealthProbeFn | None = None,
        process_launcher: ProcessLauncherFn | None = None,
        on_state_change: Callable[[dict[str, Any]], None] | None = None,
        health_timeout_s: float | None = None,
    ) -> None:
        self.config_path = Path(config_path)
        self.config = config if config is not None else SwarmClusterConfig.from_json_file(self.config_path)
        self.ollama_model = ollama_model
        self.cloud_model = cloud_model
        self._health_probe_fn: HealthProbeFn = health_probe_fn or default_worker_health_probe
        self._process_launcher: ProcessLauncherFn = process_launcher or _default_popen_launcher
        self._on_state_change = on_state_change
        self._health_timeout_s = float(health_timeout_s or self.config.health_timeout_seconds)

        self._lock = threading.RLock()
        self.active_mode: BrainMode = normalize_brain_mode(default_mode)
        self.desired_mode: BrainMode = self.active_mode
        self._process: Any | None = None
        self._active_command: list[str] = []
        self._active_rpc_endpoints: list[str] = []
        self._active_node_ids: list[str] = []
        self._last_health: dict[str, WorkerHealth] = {}
        self._warnings: list[str] = []
        self._fallback_triggered: bool = False
        self._fallback_reason: str = ""
        self._retry_count: int = 0

    def _emit_state(self) -> None:
        if self._on_state_change is None:
            return
        try:
            self._on_state_change(self.get_status())
        except Exception as exc:  # noqa: BLE001
            logger.debug("Swarm state callback failed: %s", exc)

    def reload_config(self) -> SwarmClusterConfig:
        with self._lock:
            self.config = SwarmClusterConfig.from_json_file(self.config_path)
            return self.config

    def list_nodes(self) -> list[SwarmNodeConfig]:
        with self._lock:
            return list(self.config.nodes)

    def add_or_update_node(self, node: SwarmNodeConfig, *, persist: bool = True) -> SwarmNodeConfig:
        with self._lock:
            replaced = False
            for idx, existing in enumerate(self.config.nodes):
                if existing.node_id == node.node_id:
                    self.config.nodes[idx] = node
                    replaced = True
                    break
            if not replaced:
                self.config.nodes.append(node)
            if persist:
                self.config.save_json_file(self.config_path)
            return node

    def remove_node(self, node_id: str, *, persist: bool = True) -> bool:
        with self._lock:
            before = len(self.config.nodes)
            self.config.nodes = [n for n in self.config.nodes if n.node_id != node_id]
            self._last_health.pop(node_id, None)
            removed = len(self.config.nodes) < before
            if removed and persist:
                self.config.save_json_file(self.config_path)
            return removed

    def _probe_single_node(self, node: SwarmNodeConfig, timeout_s: float) -> WorkerHealth:
        pinned = self.config.pinned_llama_cpp_release
        started = time.monotonic()
        try:
            raw = self._health_probe_fn(node, timeout_s)
        except Exception as exc:  # noqa: BLE001
            return WorkerHealth(
                node_id=node.node_id,
                label=node.label,
                endpoint=node.endpoint,
                online=False,
                error=str(exc) or exc.__class__.__name__,
                latency_ms=(time.monotonic() - started) * 1000.0,
            )

        online = bool(raw.get("online", False))
        version = normalize_release_tag(str(raw.get("llama_cpp_version") or ""))
        latency_ms = float(raw.get("latency_ms", (time.monotonic() - started) * 1000.0))
        if not online:
            return WorkerHealth(
                node_id=node.node_id,
                label=node.label,
                endpoint=node.endpoint,
                online=False,
                llama_cpp_version=version,
                error=str(raw.get("error") or "Worker offline."),
                latency_ms=latency_ms,
            )

        # Enforce per-laptop safe spare memory limit so no roommate runs out of RAM.
        reported_mem = int(raw.get("available_memory_mb", node.max_memory_mb))
        safe_mem = max(0, min(reported_mem, node.max_memory_mb))
        version_match = bool(version) and version == pinned
        err = ""
        if not version:
            err = f"Worker did not report llama.cpp version (expected '{pinned}')."
        elif not version_match:
            err = f"Version mismatch: worker running '{version}', expected pinned release '{pinned}'."

        return WorkerHealth(
            node_id=node.node_id,
            label=node.label,
            endpoint=node.endpoint,
            online=True,
            llama_cpp_version=version,
            available_memory_mb=safe_mem,
            version_match=version_match,
            error=err,
            latency_ms=latency_ms,
        )

    def probe_workers(self, *, timeout_s: float | None = None) -> list[WorkerHealth]:
        """Probe all enabled workers concurrently with a strict per-worker timeout (never hangs)."""
        eff_timeout = float(timeout_s if timeout_s is not None else self._health_timeout_s)
        with self._lock:
            enabled_nodes = [n for n in self.config.nodes if n.enabled]

        if not enabled_nodes:
            return []

        results: list[WorkerHealth] = []
        pool = ThreadPoolExecutor(max_workers=min(8, len(enabled_nodes)))
        futures = {pool.submit(self._probe_single_node, node, eff_timeout): node for node in enabled_nodes}
        try:
            for fut, node in futures.items():
                try:
                    health = fut.result(timeout=eff_timeout + 0.25)
                except FuturesTimeoutError:
                    health = WorkerHealth(
                        node_id=node.node_id,
                        label=node.label,
                        endpoint=node.endpoint,
                        online=False,
                        error=f"Health check timed out after {eff_timeout:.1f}s.",
                        latency_ms=eff_timeout * 1000.0,
                    )
                except Exception as exc:  # noqa: BLE001
                    health = WorkerHealth(
                        node_id=node.node_id,
                        label=node.label,
                        endpoint=node.endpoint,
                        online=False,
                        error=str(exc),
                    )
                results.append(health)
        finally:
            # Never block shutdown on a hung worker thread.
            pool.shutdown(wait=False, cancel_futures=True)

        with self._lock:
            for h in results:
                self._last_health[h.node_id] = h
        return results

    def build_llama_server_command(
        self,
        rpc_endpoints: list[str],
        *,
        model_path: str | None = None,
    ) -> list[str]:
        """Build safe argv list for starting llama-server on the Host with --rpc."""
        cfg = self.config
        cmd = [
            cfg.llama_server_bin,
            "-m",
            model_path or cfg.model_path,
            "--host",
            cfg.llama_server_host,
            "--port",
            str(cfg.llama_server_port),
        ]
        if rpc_endpoints:
            cmd.extend(["--rpc", ",".join(rpc_endpoints)])
        return cmd

    def _compute_pool_summary(
        self,
        compatible_workers: list[WorkerHealth],
    ) -> tuple[int, int, str]:
        host_mb = max(0, int(self.config.host_memory_limit_mb))
        laptops = len(compatible_workers) + (1 if host_mb > 0 else 0)
        total_mb = host_mb + sum(w.available_memory_mb for w in compatible_workers)
        return laptops, total_mb, format_pooled_memory_label(laptops, total_mb)

    def _active_model_for_mode(self, mode: BrainMode) -> str:
        if mode == "swarm":
            return self.config.model_name
        if mode == "cloud":
            return self.cloud_model
        return self.ollama_model

    def _terminate_process_locked(self) -> None:
        proc = self._process
        self._process = None
        self._active_command = []
        self._active_rpc_endpoints = []
        self._active_node_ids = []
        if proc is None:
            return
        try:
            poll = getattr(proc, "poll", None)
            is_running = (poll() is None) if callable(poll) else True
            if is_running:
                proc.terminate()
                wait = getattr(proc, "wait", None)
                if callable(wait):
                    try:
                        wait(timeout=3.0)
                    except Exception:  # noqa: BLE001
                        kill = getattr(proc, "kill", None)
                        if callable(kill):
                            kill()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Error stopping llama-server process: %s", exc)

    def stop_swarm(self) -> None:
        """Stop the managed llama-server process cleanly if running."""
        with self._lock:
            self._terminate_process_locked()

    def _fallback_to_local_locked(self, reason: str, warnings: list[str] | None = None) -> None:
        self._terminate_process_locked()
        self.active_mode = "local"
        self._fallback_triggered = True
        self._fallback_reason = reason
        if warnings is not None:
            self._warnings = list(warnings)
        elif reason not in self._warnings:
            self._warnings.append(reason)
        logger.warning("Roommate Swarm fell back to Local Single Laptop (%s): %s", self.ollama_model, reason)

    def launch_swarm(
        self,
        *,
        model_name: str | None = None,
        model_path: str | None = None,
        timeout_s: float | None = None,
    ) -> SwarmLaunchResult:
        """Probe workers, enforce pinned llama.cpp release, and launch llama-server or fall back cleanly."""
        statuses = self.probe_workers(timeout_s=timeout_s)
        pinned = self.config.pinned_llama_cpp_release

        warnings: list[str] = []
        mismatched: list[dict[str, str]] = []
        compatible: list[WorkerHealth] = []

        for h in statuses:
            if not h.online:
                warnings.append(f"Worker '{h.label}' ({h.endpoint}) is offline: {h.error}")
                continue
            if not h.version_match:
                msg = (
                    f"Version mismatch on '{h.label}' ({h.endpoint}): "
                    f"worker has '{h.llama_cpp_version or 'unknown'}', "
                    f"expected pinned llama.cpp release '{pinned}'. Skipping worker."
                )
                warnings.append(msg)
                mismatched.append(
                    {
                        "node_id": h.node_id,
                        "label": h.label,
                        "endpoint": h.endpoint,
                        "reported_version": h.llama_cpp_version or "unknown",
                        "expected_version": pinned,
                    }
                )
                continue
            compatible.append(h)

        with self._lock:
            self.desired_mode = "swarm"
            if model_name:
                self.config.model_name = model_name
            if model_path:
                self.config.model_path = model_path

            # Cleanly stop any prior instance before launching a new one.
            self._terminate_process_locked()

            if not compatible:
                if mismatched:
                    reason = (
                        f"No compatible swarm workers available: all online workers mismatched pinned "
                        f"llama.cpp release '{pinned}'. Falling back to Local Single Laptop ({self.ollama_model})."
                    )
                else:
                    reason = (
                        f"No online roommate workers available. "
                        f"Falling back to Local Single Laptop ({self.ollama_model})."
                    )
                warnings.append(reason)
                self._fallback_to_local_locked(reason, warnings=warnings)
                laptops, pool_mb, pool_label = self._compute_pool_summary([])
                res = SwarmLaunchResult(
                    ok=False,
                    active_mode="local",
                    active_model=self.ollama_model,
                    fallback_triggered=True,
                    fallback_reason=reason,
                    mismatched_nodes=mismatched,
                    warnings=warnings,
                    pooled_memory_mb=pool_mb,
                    pooled_memory_label=pool_label,
                )
                self._emit_state()
                return res

            rpc_endpoints = [w.endpoint for w in compatible]
            cmd = self.build_llama_server_command(rpc_endpoints, model_path=model_path)
            try:
                proc = self._process_launcher(cmd)
            except Exception as exc:  # noqa: BLE001
                reason = f"Failed to launch llama-server ({exc}). Falling back to Local Single Laptop ({self.ollama_model})."
                warnings.append(reason)
                self._fallback_to_local_locked(reason, warnings=warnings)
                _, pool_mb, pool_label = self._compute_pool_summary([])
                res = SwarmLaunchResult(
                    ok=False,
                    active_mode="local",
                    active_model=self.ollama_model,
                    fallback_triggered=True,
                    fallback_reason=reason,
                    command=cmd,
                    rpc_endpoints=rpc_endpoints,
                    mismatched_nodes=mismatched,
                    warnings=warnings,
                    pooled_memory_mb=pool_mb,
                    pooled_memory_label=pool_label,
                )
                self._emit_state()
                return res

            self._process = proc
            self._active_command = list(cmd)
            self._active_rpc_endpoints = list(rpc_endpoints)
            self._active_node_ids = [w.node_id for w in compatible]
            self.active_mode = "swarm"
            self._warnings = warnings
            self._fallback_triggered = False
            self._fallback_reason = ""
            _, pool_mb, pool_label = self._compute_pool_summary(compatible)
            pid = getattr(proc, "pid", None)
            res = SwarmLaunchResult(
                ok=True,
                active_mode="swarm",
                active_model=self.config.model_name,
                command=cmd,
                rpc_endpoints=rpc_endpoints,
                online_nodes=[w.node_id for w in compatible],
                mismatched_nodes=mismatched,
                warnings=warnings,
                pooled_memory_mb=pool_mb,
                pooled_memory_label=pool_label,
                pid=pid,
            )
            self._emit_state()
            return res

    def check_active_swarm_health(
        self,
        *,
        auto_retry: bool = False,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """Monitor active swarm workers; on mid-session drop, fall back cleanly to local Ollama."""
        with self._lock:
            if self.active_mode != "swarm":
                return {
                    "healthy": True,
                    "active_mode": self.active_mode,
                    "dropped_nodes": [],
                    "fallback_triggered": self._fallback_triggered,
                    "retried": False,
                }
            active_ids = list(self._active_node_ids)
            proc = self._process

        proc_exited = False
        if proc is not None and callable(getattr(proc, "poll", None)):
            proc_exited = proc.poll() is not None

        statuses = self.probe_workers(timeout_s=timeout_s)
        by_id = {h.node_id: h for h in statuses}
        dropped = [
            nid
            for nid in active_ids
            if nid not in by_id or not by_id[nid].online or not by_id[nid].version_match
        ]

        if not dropped and not proc_exited:
            return {
                "healthy": True,
                "active_mode": "swarm",
                "dropped_nodes": [],
                "fallback_triggered": False,
                "retried": False,
            }

        reason_parts: list[str] = []
        if dropped:
            reason_parts.append(f"Worker(s) dropped offline or mismatched: {', '.join(dropped)}")
        if proc_exited:
            reason_parts.append("llama-server process exited unexpectedly")
        reason = (
            f"{'; '.join(reason_parts)}. Fell back to Local Single Laptop ({self.ollama_model}); "
            "dropped RPC workers require a clean retry."
        )

        with self._lock:
            self._fallback_to_local_locked(reason, warnings=[reason])
        self._emit_state()

        retry_result: dict[str, Any] | None = None
        if auto_retry:
            retry_result = self.retry_swarm_clean(timeout_s=timeout_s).to_dict()

        return {
            "healthy": False,
            "active_mode": self.active_mode,
            "dropped_nodes": dropped,
            "process_exited": proc_exited,
            "fallback_triggered": True,
            "fallback_reason": reason,
            "retried": auto_retry,
            "retry_result": retry_result,
        }

    def retry_swarm_clean(self, *, timeout_s: float | None = None) -> SwarmLaunchResult:
        """Cleanly tear down any stale RPC session and relaunch with healthy compatible workers."""
        with self._lock:
            self._terminate_process_locked()
            self._retry_count += 1
        return self.launch_swarm(timeout_s=timeout_s)

    def set_brain_mode(self, mode: str, *, timeout_s: float | None = None) -> dict[str, Any]:
        """Switch Jarvis's brain between Local Single Laptop, Roommate Swarm, and Cloud."""
        target = normalize_brain_mode(mode)
        if target == "swarm":
            launch = self.launch_swarm(timeout_s=timeout_s)
            status = self.get_status()
            status["launch_result"] = launch.to_dict()
            return status

        with self._lock:
            self._terminate_process_locked()
            self.desired_mode = target
            self.active_mode = target
            self._fallback_triggered = False
            self._fallback_reason = ""
            self._warnings = []
        self._emit_state()
        return self.get_status()

    def get_status(self) -> dict[str, Any]:
        """Return a dashboard-ready snapshot of the Roommate Swarm Brain."""
        with self._lock:
            nodes_view: list[dict[str, Any]] = []
            compatible_workers: list[WorkerHealth] = []
            for node in self.config.nodes:
                health = self._last_health.get(node.node_id)
                item = {
                    **node.to_dict(),
                    "endpoint": node.endpoint,
                    "online": bool(health.online) if health else False,
                    "version_match": bool(health.version_match) if health else False,
                    "llama_cpp_version": health.llama_cpp_version if health else "",
                    "available_memory_mb": health.available_memory_mb if health else 0,
                    "error": health.error if health else "",
                    "latency_ms": round(health.latency_ms, 1) if health else 0.0,
                }
                nodes_view.append(item)
                if node.enabled and health and health.online and health.version_match:
                    compatible_workers.append(health)

            laptops, pool_mb, pool_label = self._compute_pool_summary(compatible_workers)
            proc = self._process
            server_running = bool(
                proc is not None
                and (proc.poll() is None if callable(getattr(proc, "poll", None)) else True)
            )
            return {
                "active_mode": self.active_mode,
                "desired_mode": self.desired_mode,
                "mode_label": BRAIN_MODE_LABELS[self.active_mode],
                "modes": [
                    {"id": "local", "label": BRAIN_MODE_LABELS["local"]},
                    {"id": "swarm", "label": BRAIN_MODE_LABELS["swarm"]},
                    {"id": "cloud", "label": BRAIN_MODE_LABELS["cloud"]},
                ],
                "active_model": self._active_model_for_mode(self.active_mode),
                "swarm_model": self.config.model_name,
                "local_model": self.ollama_model,
                "cloud_model": self.cloud_model,
                "pinned_llama_cpp_release": self.config.pinned_llama_cpp_release,
                "host_memory_limit_mb": self.config.host_memory_limit_mb,
                "online_laptops": laptops,
                "online_worker_count": len(compatible_workers),
                "pooled_memory_mb": pool_mb,
                "pooled_memory_gb": round(pool_mb / 1024.0, 1),
                "pooled_memory_label": pool_label,
                "server_running": server_running,
                "rpc_endpoints": list(self._active_rpc_endpoints),
                "nodes": nodes_view,
                "warnings": list(self._warnings),
                "fallback_triggered": self._fallback_triggered,
                "fallback_reason": self._fallback_reason,
                "retry_count": self._retry_count,
            }
