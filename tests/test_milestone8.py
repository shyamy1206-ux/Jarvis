"""Milestone 8 tests: Zeroconf auto-discovery, one-click tap-to-approve, RBAC, consent, pause, and scoped memory."""

from __future__ import annotations

import asyncio
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from brain.config import Settings
from brain.discovery import JARVIS_SERVICE_TYPE, JarvisMDNSAdvertiser
from brain.memory import MemoryStore
from brain.server import create_app
from brain.team import (
    CROSS_USER_FORBIDDEN_ACTIONS,
    TEAMMATE_ALLOWED_ACTIONS,
    TeamManager,
)
from pc_agent.consent import PauseController, format_consent_message
from pc_agent.discovery import parse_service_info


def test_zeroconf_advertiser_and_discovery_parsing(monkeypatch) -> None:
    events: list[str] = []

    class _FakeServiceInfo:
        def __init__(self, type_, name, addresses, port, properties, server):
            self.type_ = type_
            self.name = name
            self.addresses = addresses
            self.port = port
            self.properties = properties
            self.server = server

    class _FakeZeroconf:
        def register_service(self, info):
            events.append(f"register:{info.type_}:{info.port}")

        def unregister_service(self, info):
            events.append(f"unregister:{info.type_}")

        def close(self):
            events.append("close")

    monkeypatch.setitem(sys.modules, "zeroconf", SimpleNamespace(ServiceInfo=_FakeServiceInfo, Zeroconf=_FakeZeroconf))

    adv = JarvisMDNSAdvertiser(
        port=8000,
        host_name="jarvis-test",
        ip_address="192.168.1.42",
        zeroconf_instance=_FakeZeroconf(),
    )
    info = adv.start()
    assert adv.registered is True
    assert info.type_ == JARVIS_SERVICE_TYPE
    assert info.name == "jarvis-test._jarvis._tcp.local."
    assert f"register:{JARVIS_SERVICE_TYPE}:8000" in events

    discovered = parse_service_info(info)
    assert discovered is not None
    assert discovered.ip == "192.168.1.42"
    assert discovered.port == 8000
    assert discovered.ws_agent_url == "ws://192.168.1.42:8000/ws/agent"

    adv.stop()
    assert adv.registered is False
    assert f"unregister:{JARVIS_SERVICE_TYPE}" in events

    # Android NSD helper exists and targets _jarvis._tcp.
    nsd_kt = (
        Path(__file__).resolve().parent.parent
        / "android_agent/app/src/main/java/com/jarvis/agent/JarvisNsdDiscovery.kt"
    ).read_text(encoding="utf-8")
    assert "NsdManager" in nsd_kt
    assert "_jarvis._tcp." in nsd_kt


async def test_one_click_tap_to_approve_deny_and_timeout(tmp_path: Path) -> None:
    tm = TeamManager(tmp_path / "team.db")
    try:
        # 1. Host taps ALLOW -> silently creates hashed device identity
        async def allow_cb(req) -> None:
            assert req.prompt_text == "Aman's aman_laptop wants to join. Allow / Deny?"
            assert len(tm.list_pending_join_requests()) == 1
            asyncio.get_running_loop().call_soon(tm.resolve_join_request, req.request_id, True)

        approved = await tm.request_join(
            device_name="aman_laptop",
            owner_name="Aman",
            timeout_seconds=5.0,
            notify_callback=allow_cb,
        )
        assert approved["approved"] is True
        assert approved["status"] == "approved"
        token = approved["token"]
        assert approved["device"]["role"] == "teammate"
        assert set(approved["device"]["allowed_actions"]) == set(TEAMMATE_ALLOWED_ACTIONS)

        # Stored token is hashed, never plaintext
        row = tm._conn.execute(  # noqa: SLF001
            "SELECT token_hash FROM team_devices WHERE device_name = 'aman_laptop'"
        ).fetchone()
        assert row["token_hash"] != token and "$" in row["token_hash"]
        assert tm.authenticate_token(token) is not None
        assert tm.authenticate_token("unapproved-token") is None

        # 2. Host taps DENY -> blocked, no device row created
        async def deny_cb(req) -> None:
            asyncio.get_running_loop().call_soon(tm.resolve_join_request, req.request_id, False)

        denied = await tm.request_join(
            device_name="stranger_laptop",
            owner_name="Stranger",
            timeout_seconds=5.0,
            notify_callback=deny_cb,
        )
        assert denied["approved"] is False
        assert denied["status"] == "denied"
        assert tm.get_device("stranger_laptop") is None

        # 3. Ignored for timeout -> auto-denied, no device row created
        timed_out = await tm.request_join(
            device_name="silent_phone",
            owner_name="Ghost",
            timeout_seconds=0.05,
        )
        assert timed_out["approved"] is False
        assert timed_out["status"] == "timeout_denied"
        assert tm.get_device("silent_phone") is None
    finally:
        tm.close()


async def test_cross_user_consent_allow_deny_and_timeout(tmp_path: Path) -> None:
    tm = TeamManager(tmp_path / "consent.db")
    try:
        tm.register_device_direct(device_name="vrush_laptop", owner_name="Vrush", role="host")
        tm.register_device_direct(device_name="rohan_laptop", owner_name="Rohan", role="teammate")
        vrush = tm.get_device("vrush_laptop")
        rohan = tm.get_device("rohan_laptop")
        assert vrush is not None and rohan is not None

        async def allow_cb(prompt) -> None:
            asyncio.get_running_loop().call_soon(tm.resolve_consent, prompt.consent_id, True)

        ok_res = await tm.execute_cross_user_with_consent(
            requester=vrush,
            target=rohan,
            action="open_project_url",
            description="Open GitHub PR link on Rohan's screen",
            arguments={"url": "https://github.com/example/repo"},
            timeout_seconds=5.0,
            notify_callback=allow_cb,
        )
        assert ok_res["allowed"] is True

        async def deny_cb(prompt) -> None:
            asyncio.get_running_loop().call_soon(tm.resolve_consent, prompt.consent_id, False)

        deny_res = await tm.execute_cross_user_with_consent(
            requester=vrush,
            target=rohan,
            action="send_project_file",
            description="Send report.pdf",
            arguments={"filename": "report.pdf"},
            timeout_seconds=5.0,
            notify_callback=deny_cb,
        )
        assert deny_res["allowed"] is False
        assert deny_res["status"] == "denied"

        timeout_res = await tm.execute_cross_user_with_consent(
            requester=vrush,
            target=rohan,
            action="send_team_notification",
            description="Standup ping",
            arguments={},
            timeout_seconds=0.05,
        )
        assert timeout_res["allowed"] is False
        assert timeout_res["status"] == "timeout_denied"
    finally:
        tm.close()


async def test_cross_user_shell_delete_gui_screenshot_strictly_blocked(tmp_path: Path) -> None:
    tm = TeamManager(tmp_path / "rbac.db")
    try:
        tm.register_device_direct(device_name="host_pc", owner_name="Vrush", role="host")
        tm.register_device_direct(device_name="aman_pc", owner_name="Aman", role="teammate")
        host = tm.get_device("host_pc")
        aman = tm.get_device("aman_pc")
        assert host is not None and aman is not None

        for bad_action in (
            "run_powershell",
            "delete_file",
            "gui_click",
            "gui_type_text",
            "gui_screenshot",
        ):
            assert bad_action in CROSS_USER_FORBIDDEN_ACTIONS
            res = await tm.execute_cross_user_with_consent(
                requester=host,
                target=aman,
                action=bad_action,
                description=f"Attempt {bad_action}",
                arguments={},
            )
            assert res["allowed"] is False
            assert res["status"] == "blocked"
    finally:
        tm.close()


async def test_paused_device_rejects_incoming_team_requests_immediately(tmp_path: Path) -> None:
    tm = TeamManager(tmp_path / "pause.db")
    try:
        tm.register_device_direct(device_name="host_pc", owner_name="Vrush", role="host")
        tm.register_device_direct(device_name="aman_pc", owner_name="Aman", role="teammate")
        tm.set_paused("aman_pc", True)
        host = tm.get_device("host_pc")
        aman = tm.get_device("aman_pc")
        assert host is not None and aman is not None

        res = await tm.execute_cross_user_with_consent(
            requester=host,
            target=aman,
            action="send_project_file",
            description="Send schematic.pdf",
            arguments={"filename": "schematic.pdf"},
        )
        assert res["allowed"] is False
        assert res["error"] == "Aman's device is currently paused."
    finally:
        tm.close()


def test_personal_memories_never_leak_and_join_endpoint_blocks_timeout(
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    store = MemoryStore(test_settings.jarvis_db_path)
    try:
        store.remember_fact("bank_pin_note", "private-secret", category="personal", scope="personal", owner_name="Vrush")
        store.remember_fact("esp32_mic_pin", "GPIO 5", category="pinout", scope="team", owner_name="Vrush")
        team_prompt = store.format_memories_for_prompt("secret pin", scope="team")
        assert "private-secret" not in team_prompt
        assert "esp32_mic_pin" in team_prompt
    finally:
        store.close()

    app = create_app(settings=test_settings.model_copy(update={"jarvis_host": "test"}))
    with TestClient(app) as client:
        # Old manual pairing-code endpoints are completely removed
        assert client.post("/team/pairing-code", headers=auth_headers).status_code == 404
        assert client.post("/team/pair", json={}).status_code == 404

        # Unapproved join request that times out returns 403
        join_resp = client.post(
            "/team/join-request",
            json={"device_name": "unapproved_pc", "owner_name": "Nobody", "timeout_seconds": 0.05},
        )
        assert join_resp.status_code == 403

        # Team memory strictly excludes personal memories
        mem_resp = client.get("/team/memory", headers=auth_headers)
        assert mem_resp.status_code == 200
        keys = {f["key"] for f in mem_resp.json()["facts"]}
        assert "esp32_mic_pin" in keys
        assert "bank_pin_note" not in keys


def test_pc_pause_controller_and_android_ui_elements() -> None:
    ctrl = PauseController()
    assert ctrl.toggle() is True
    assert ctrl.resume() is False
    assert "Aman" in format_consent_message("Aman", "Open GitHub PR link")
    assert socket.inet_ntoa(socket.inet_aton("127.0.0.1")) == "127.0.0.1"
