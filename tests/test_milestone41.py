"""Milestone 41 tests: Roommate Swarm Brain (llama.cpp RPC launcher, version pinning, fallback, safe worker script)."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.server import create_app
from brain.swarm_cluster import (
    SwarmClusterConfig,
    SwarmClusterManager,
    SwarmNodeConfig,
    format_pooled_memory_label,
    is_safe_private_ip,
)


class FakeProc:
    """Minimal mock Popen handle for llama-server lifecycle assertions."""

    _next_pid = 41000

    def __init__(self, cmd: list[str]) -> None:
        self.cmd = list(cmd)
        self.pid = FakeProc._next_pid
        FakeProc._next_pid += 1
        self.terminated = False
        self.killed = False
        self._exit_code: int | None = None

    def poll(self) -> int | None:
        return self._exit_code

    def terminate(self) -> None:
        self.terminated = True
        self._exit_code = -15

    def wait(self, timeout: float | None = None) -> int:  # noqa: ARG002
        if self._exit_code is None:
            self._exit_code = 0
        return self._exit_code

    def kill(self) -> None:
        self.killed = True
        self._exit_code = -9


def _make_config(tmp_path: Path, *, nodes: list[SwarmNodeConfig], pinned: str = "b5200") -> tuple[Path, SwarmClusterConfig]:
    cfg = SwarmClusterConfig(
        pinned_llama_cpp_release=pinned,
        model_name="qwen2.5:32b-q4_k_m",
        model_path="models/qwen2.5-32b.gguf",
        host_memory_limit_mb=16384,  # 16 GB Host
        health_timeout_seconds=0.4,
        nodes=nodes,
    )
    cfg_path = tmp_path / "swarm_nodes.json"
    cfg.save_json_file(cfg_path)
    return cfg_path, cfg


def _two_roommate_nodes() -> list[SwarmNodeConfig]:
    return [
        SwarmNodeConfig(
            node_id="aman_laptop",
            label="Aman's Laptop",
            owner="Aman",
            host="100.64.0.11",
            port=50052,
            max_memory_mb=16384,  # 16 GB
            enabled=True,
        ),
        SwarmNodeConfig(
            node_id="rohan_laptop",
            label="Rohan's Laptop",
            owner="Rohan",
            host="192.168.1.42",
            port=50052,
            max_memory_mb=10240,  # 10 GB
            enabled=True,
        ),
    ]


def test_version_mismatch_warns_cleanly_without_hanging(tmp_path: Path) -> None:
    """1. Version-mismatch detection warns cleanly instead of hanging."""
    cfg_path, cfg = _make_config(tmp_path, nodes=_two_roommate_nodes(), pinned="b5200")
    launched: list[FakeProc] = []

    def mock_launcher(cmd: list[str]) -> FakeProc:
        p = FakeProc(cmd)
        launched.append(p)
        return p

    # Worker 1 reports an older llama.cpp tag; Worker 2 hangs past the timeout.
    def mock_probe(node: SwarmNodeConfig, timeout_s: float) -> dict[str, Any]:
        if node.node_id == "aman_laptop":
            return {
                "online": True,
                "llama_cpp_version": "b5190",
                "available_memory_mb": 16384,
            }
        time.sleep(timeout_s + 1.0)
        return {"online": True, "llama_cpp_version": "b5200", "available_memory_mb": 10240}

    mgr = SwarmClusterManager(
        config_path=cfg_path,
        config=cfg,
        ollama_model="qwen2.5:7b",
        cloud_model="gemini-3.5-flash-lite",
        health_probe_fn=mock_probe,
        process_launcher=mock_launcher,
        health_timeout_s=0.25,
    )

    started = time.monotonic()
    res = mgr.launch_swarm()
    elapsed = time.monotonic() - started

    assert elapsed < 1.5, f"Probe hung too long: {elapsed:.2f}s"
    assert res.ok is False
    assert res.fallback_triggered is True
    assert res.active_mode == "local"
    assert res.active_model == "qwen2.5:7b"
    assert len(launched) == 0, "llama-server must not launch with mismatched workers only"
    assert len(res.mismatched_nodes) == 1
    assert res.mismatched_nodes[0]["node_id"] == "aman_laptop"
    assert res.mismatched_nodes[0]["reported_version"] == "b5190"
    assert res.mismatched_nodes[0]["expected_version"] == "b5200"
    assert any("mismatch" in w.lower() and "b5190" in w and "b5200" in w for w in res.warnings)


def test_version_mismatch_excludes_bad_worker_and_launches_matching(tmp_path: Path) -> None:
    """Matching worker is kept while mismatched worker is warned and excluded from --rpc."""
    cfg_path, cfg = _make_config(tmp_path, nodes=_two_roommate_nodes(), pinned="b5200")
    launched: list[FakeProc] = []

    def mock_probe(node: SwarmNodeConfig, _timeout_s: float) -> dict[str, Any]:
        if node.node_id == "aman_laptop":
            return {"online": True, "llama_cpp_version": "b4999", "available_memory_mb": 16384}
        return {"online": True, "llama_cpp_version": "b5200", "available_memory_mb": 10240}

    mgr = SwarmClusterManager(
        config_path=cfg_path,
        config=cfg,
        ollama_model="qwen2.5:7b",
        health_probe_fn=mock_probe,
        process_launcher=lambda cmd: (launched.append(FakeProc(cmd)), launched[-1])[1],
    )

    res = mgr.launch_swarm()
    assert res.ok is True
    assert res.active_mode == "swarm"
    assert res.rpc_endpoints == ["192.168.1.42:50052"]
    assert len(launched) == 1
    assert "--rpc" in launched[0].cmd
    rpc_val = launched[0].cmd[launched[0].cmd.index("--rpc") + 1]
    assert rpc_val == "192.168.1.42:50052"
    assert len(res.mismatched_nodes) == 1
    assert any("b4999" in w for w in res.warnings)


def test_mid_session_worker_drop_falls_back_and_retries_cleanly(tmp_path: Path) -> None:
    """2. If a worker drops offline mid-session, Jarvis falls back to local and retries cleanly."""
    cfg_path, cfg = _make_config(tmp_path, nodes=_two_roommate_nodes(), pinned="b5200")
    launched: list[FakeProc] = []
    worker_state = {
        "aman_laptop": {"online": True, "llama_cpp_version": "b5200", "available_memory_mb": 16384},
        "rohan_laptop": {"online": True, "llama_cpp_version": "b5200", "available_memory_mb": 10240},
    }

    def mock_probe(node: SwarmNodeConfig, _timeout_s: float) -> dict[str, Any]:
        return dict(worker_state[node.node_id])

    def mock_launcher(cmd: list[str]) -> FakeProc:
        p = FakeProc(cmd)
        launched.append(p)
        return p

    mgr = SwarmClusterManager(
        config_path=cfg_path,
        config=cfg,
        ollama_model="qwen2.5:7b",
        health_probe_fn=mock_probe,
        process_launcher=mock_launcher,
    )

    # Initial launch pools all 3 laptops (16 + 16 + 10 = 42 GB).
    first = mgr.launch_swarm()
    assert first.ok is True
    assert first.active_mode == "swarm"
    assert first.pooled_memory_label == "3 Laptops Online — 42 GB Shared Pool"
    assert first.rpc_endpoints == ["100.64.0.11:50052", "192.168.1.42:50052"]
    assert len(launched) == 1

    # Roommate 2 closes their laptop mid-session.
    worker_state["rohan_laptop"] = {"online": False, "error": "Connection refused"}

    # Check detects drop, terminates stale llama-server, and falls back to Local Single Laptop first.
    health = mgr.check_active_swarm_health(auto_retry=False)
    assert health["healthy"] is False
    assert health["dropped_nodes"] == ["rohan_laptop"]
    assert health["fallback_triggered"] is True
    assert mgr.active_mode == "local"
    assert mgr.get_status()["active_model"] == "qwen2.5:7b"
    assert launched[0].terminated is True

    # Clean retry relaunches llama-server with ONLY Aman's still-online laptop.
    retried = mgr.retry_swarm_clean()
    assert retried.ok is True
    assert retried.active_mode == "swarm"
    assert retried.rpc_endpoints == ["100.64.0.11:50052"]
    assert retried.pooled_memory_label == "2 Laptops Online — 32 GB Shared Pool"
    assert len(launched) == 2
    assert mgr.get_status()["retry_count"] == 1

    # Now Aman also drops; auto_retry falls back cleanly and stays in Local Single Laptop mode.
    worker_state["aman_laptop"] = {"online": False, "error": "Host unreachable"}
    health2 = mgr.check_active_swarm_health(auto_retry=True)
    assert health2["healthy"] is False
    assert health2["retried"] is True
    assert mgr.active_mode == "local"
    assert launched[1].terminated is True
    assert len(launched) == 2
    assert mgr.get_status()["retry_count"] == 2


def test_worker_script_refuses_wildcard_bind_without_override() -> None:
    """3. The worker script refuses to bind to 0.0.0.0 unless explicitly overridden for an isolated private LAN."""
    script_path = Path(__file__).resolve().parent.parent / "scripts" / "start_swarm_worker.ps1"
    assert script_path.is_file()

    ps_exe = shutil.which("powershell.exe") or shutil.which("pwsh")
    assert ps_exe is not None, "PowerShell executable required to verify start_swarm_worker.ps1"

    # Must refuse 0.0.0.0 by default.
    refuse_proc = subprocess.run(
        [
            ps_exe,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-BindIp",
            "0.0.0.0",
            "-ValidateOnly",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert refuse_proc.returncode != 0
    combined = (refuse_proc.stdout + refuse_proc.stderr).lower()
    assert "refused" in combined
    assert "0.0.0.0" in combined

    # Must refuse public IP even without 0.0.0.0.
    public_proc = subprocess.run(
        [
            ps_exe,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-BindIp",
            "8.8.8.8",
            "-ValidateOnly",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert public_proc.returncode != 0
    assert "refused" in (public_proc.stdout + public_proc.stderr).lower()

    # Must accept valid private Tailscale IP.
    tailscale_proc = subprocess.run(
        [
            ps_exe,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-BindIp",
            "100.64.0.15",
            "-MemoryLimitMB",
            "8192",
            "-ValidateOnly",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert tailscale_proc.returncode == 0, tailscale_proc.stderr
    assert "VALID: bind_ip=100.64.0.15" in tailscale_proc.stdout

    # Must allow 0.0.0.0 ONLY when explicitly overridden with warning.
    override_proc = subprocess.run(
        [
            ps_exe,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-BindIp",
            "0.0.0.0",
            "-AllowWildcardOnPrivateLan",
            "-ValidateOnly",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert override_proc.returncode == 0, override_proc.stderr
    assert "VALID: bind_ip=0.0.0.0" in override_proc.stdout
    assert "warning" in (override_proc.stdout + override_proc.stderr).lower()


def test_config_validation_memory_cap_and_dashboard_card(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    """Validate safe private IP rules, RAM capping, dashboard API, and Swarm HTML card."""
    assert is_safe_private_ip("0.0.0.0")[0] is False
    assert is_safe_private_ip("::")[0] is False
    assert is_safe_private_ip("8.8.8.8")[0] is False
    assert is_safe_private_ip("100.64.0.11")[0] is True
    assert is_safe_private_ip("192.168.1.20")[0] is True
    assert format_pooled_memory_label(3, 42 * 1024) == "3 Laptops Online — 42 GB Shared Pool"

    with pytest.raises(ValueError, match="Unsafe wildcard"):
        SwarmNodeConfig(node_id="bad", label="Bad", host="0.0.0.0")

    cfg_path, cfg = _make_config(tmp_path, nodes=_two_roommate_nodes(), pinned="b5200")
    launched: list[FakeProc] = []

    def mock_probe(node: SwarmNodeConfig, _timeout_s: float) -> dict[str, Any]:
        # Report way more memory than node's max_memory_mb to prove capping works.
        return {"online": True, "llama_cpp_version": "b5200", "available_memory_mb": 65536}

    mgr = SwarmClusterManager(
        config_path=cfg_path,
        config=cfg,
        ollama_model="qwen2.5:7b",
        cloud_model="gemini-3.5-flash-lite",
        default_mode="local",
        health_probe_fn=mock_probe,
        process_launcher=lambda cmd: (launched.append(FakeProc(cmd)), launched[-1])[1],
    )

    app = create_app(
        settings=test_settings.model_copy(update={"jarvis_host": "test", "jarvis_db_path": str(tmp_path / "s.db")}),
        swarm_manager=mgr,
    )
    with TestClient(app) as client:
        html = client.get("/dashboard").text
        assert "Roommate Swarm Brain" in html
        assert "Local Single Laptop" in html
        assert "Roommate Swarm" in html
        assert "Cloud" in html

        # Switch to Roommate Swarm via API.
        sw_resp = client.post("/api/dashboard/swarm/mode", json={"mode": "swarm"})
        assert sw_resp.status_code == 200
        sw = sw_resp.json()
        assert sw["active_mode"] == "swarm"
        assert sw["active_model"] == "qwen2.5:32b-q4_k_m"
        # Capped to 16 GB host + 16 GB Aman + 10 GB Rohan = 42 GB (NOT 144 GB!).
        assert sw["pooled_memory_label"] == "3 Laptops Online — 42 GB Shared Pool"

        # Dashboard state includes swarm card data.
        state_resp = client.get("/api/dashboard/state")
        assert state_resp.status_code == 200
        assert state_resp.json()["swarm"]["active_mode"] == "swarm"

        # Reject unsafe 0.0.0.0 node registration via API.
        bad_node = client.post(
            "/api/dashboard/swarm/nodes",
            json={"node_id": "unsafe", "host": "0.0.0.0", "max_memory_mb": 4096},
        )
        assert bad_node.status_code == 400

        # Switch to Cloud and verify llama-server stops cleanly.
        cloud_resp = client.post("/api/dashboard/swarm/mode", json={"mode": "cloud"})
        assert cloud_resp.status_code == 200
        assert cloud_resp.json()["active_mode"] == "cloud"
        assert cloud_resp.json()["active_model"] == "gemini-3.5-flash-lite"
        assert launched[0].terminated is True
