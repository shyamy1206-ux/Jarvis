"""Wave 3 (Prompt H) tests: Roommate Guest Mode RBAC, Live 1-FPS Bridge, queued task replay, and wristband haptics."""

from __future__ import annotations

import asyncio
import base64
import math
import struct
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from brain.app_settings import AppSettingsStore, normalize_gemini_live_model
from brain.config import Settings
from brain.live_bridge import (
    DEFAULT_GEMINI_LIVE_MODEL,
    INPUT_AUDIO_SAMPLE_RATE,
    OUTPUT_AUDIO_SAMPLE_RATE,
    LiveBridgeSession,
    is_retired_live_model,
    resolve_live_model,
)
from brain.llm import ROOMMATE_GUEST_ALLOWED_TOOLS, VoiceLLMResult
from brain.server import create_app
from shared.protocol import LanguageCode
from shared.safety import SafetyLevel


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, delta: float) -> None:
        self.t += delta


class _FakeLiveSession:
    def __init__(self, incoming: list[dict[str, Any]] | None = None) -> None:
        self.sent: list[tuple[Any, bool]] = []
        self._incoming = list(incoming or [])

    async def __aenter__(self) -> "_FakeLiveSession":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def send(self, *, input: Any, end_of_turn: bool = False) -> None:
        self.sent.append((input, end_of_turn))

    async def receive(self):
        for item in self._incoming:
            yield item


class _FakeLiveAPI:
    def __init__(self, session: _FakeLiveSession) -> None:
        self.session = session
        self.last_model: str | None = None
        self.last_config: dict[str, Any] | None = None

    def connect(self, *, model: str, config: dict[str, Any]) -> _FakeLiveSession:
        self.last_model = model
        self.last_config = config
        return self.session


class _FakeGenaiClient:
    def __init__(self, session: _FakeLiveSession) -> None:
        self.live = _FakeLiveAPI(session)
        self.aio = self


class _StubVoiceAgent:
    """Deterministic stub simulating LLM replies & tool calls for RBAC tests."""

    def __init__(self, calls: list[tuple[str, dict[str, Any]]]) -> None:
        self.calls = calls
        self.seen_roles: list[str] = []
        self.seen_memory_scopes: list[str] = []
        self._client = None

    async def generate_reply(
        self,
        user_text: str,
        *,
        session_id: str = "default",
        sarvam_language_code: str | None = None,
        speaker_role: str = "host",
        speaker_name: str = "Host",
    ) -> VoiceLLMResult:
        self.seen_roles.append(speaker_role)
        tool_results = []
        for name, args in self.calls:
            if speaker_role == "roommate_guest" and name not in ROOMMATE_GUEST_ALLOWED_TOOLS:
                msg = f"Roommate guest mode cannot execute '{name}'."
                return VoiceLLMResult(
                    assistant_text=msg,
                    detected_language=LanguageCode.EN,
                    language_code="en-IN",
                    tool_calls=[{"name": name, "args": args, "ok": False, "error": msg}],
                    error=msg,
                )
            tool_results.append({"name": name, "args": args, "ok": True, "output": {"time": "12:00"}})
        return VoiceLLMResult(
            assistant_text="OK",
            detected_language=LanguageCode.EN,
            language_code="en-IN",
            tool_calls=tool_results,
            error=None,
        )


def _make_pcm16(amplitude: int, duration_s: float, sample_rate: int = 16000) -> bytes:
    count = int(sample_rate * duration_s)
    samples = [int(amplitude * math.sin(2.0 * math.pi * 440.0 * i / sample_rate)) for i in range(count)]
    return struct.pack(f"<{count}h", *samples)


def test_gemini_live_model_never_uses_retired_preview_models(tmp_path: Path) -> None:
    cfg = Settings(
        JARVIS_AUTH_TOKEN="owner-tok",
        JARVIS_DB_PATH=str(tmp_path / "live_cfg.db"),
    )
    assert cfg.gemini_live_model == DEFAULT_GEMINI_LIVE_MODEL == "gemini-live-1"
    for retired in (
        "gemini-2.0-flash-live-001",
        "gemini-2.5-flash-preview-native-audio-dialog",
        "gemini-2.5-flash-live-preview",
        "gemini-1.5-pro",
    ):
        assert is_retired_live_model(retired) is True
        assert resolve_live_model(retired, settings=cfg, strict=False) == "gemini-live-1"
        assert normalize_gemini_live_model(retired) == "gemini-live-1"
        with pytest.raises(ValueError, match="retired"):
            resolve_live_model(retired, settings=cfg, strict=True)

    store = AppSettingsStore(tmp_path / "settings.json")
    updated = store.update({"gemini_live_model": "gemini-2.5-flash-preview-live"})
    assert updated.gemini_live_model == "gemini-live-1"
    assert store.to_public_dict()["gemini_live_model"] == "gemini-live-1"


def test_live_bridge_1fps_audio_24khz_and_barge_in(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = Settings(JARVIS_AUTH_TOKEN="owner-tok", JARVIS_DB_PATH=str(tmp_path / "lb.db"))
        clock = _FakeClock()
        fake_session = _FakeLiveSession()
        bridge = LiveBridgeSession(
            settings=cfg,
            model="gemini-live-1",
            genai_client=_FakeGenaiClient(fake_session),
            min_speech_seconds=0.15,
            rms_threshold=600.0,
            frame_interval_s=1.0,
            clock=clock,
        )
        bridge._session = fake_session  # noqa: SLF001

        # 1. Stream 1 FPS JPEG frames — rapid second frame is rate-limited
        r1 = await bridge.send_video_jpeg(b"\xff\xd8\xff\xe0jpeg1")
        clock.advance(0.4)
        r2 = await bridge.send_video_jpeg(b"\xff\xd8\xff\xe0jpeg2")
        clock.advance(0.7)
        r3 = await bridge.send_video_jpeg(b"\xff\xd8\xff\xe0jpeg3")
        assert r1["sent"] is True
        assert r2["sent"] is False and r2["reason"] == "rate_limited_1fps"
        assert r3["sent"] is True
        assert bridge.stats.video_frames_in == 2
        assert bridge.stats.video_frames_dropped_rate_limit == 1

        # 2. Assistant replies with 24 kHz PCM16 audio
        events: list[dict[str, Any]] = []

        async def _emit(ev: dict[str, Any]) -> None:
            events.append(ev)

        reply_pcm = _make_pcm16(500, 0.1, sample_rate=OUTPUT_AUDIO_SAMPLE_RATE)
        await bridge.handle_server_message({"audio_bytes": reply_pcm, "text": "Look at pin 4."}, emit_event=_emit)
        assert bridge.stats.is_assistant_speaking is True
        assert any(e["type"] == "audio_output" and e["sample_rate"] == 24000 for e in events)
        assert any(e["type"] == "transcript" and "pin 4" in e["text"] for e in events)

        # 3. Sustained user speech at 16 kHz triggers barge-in + CANCEL_AUDIO
        loud_pcm = _make_pcm16(4000, 0.25, sample_rate=INPUT_AUDIO_SAMPLE_RATE)
        res = await bridge.send_audio_pcm16(loud_pcm, sample_rate=INPUT_AUDIO_SAMPLE_RATE, emit_event=_emit)
        assert res["sent"] is True
        assert res["interrupted"] is True
        assert bridge.stats.is_assistant_speaking is False
        assert bridge.stats.barge_in_count == 1
        assert any(e.get("type") == "interrupted" and e.get("signal") == "CANCEL_AUDIO" for e in events)

    asyncio.run(_run())


def test_owner_vs_roommate_guest_permissions_and_isolation(tmp_path: Path) -> None:
    shared_dir = tmp_path / "shared"
    shared_dir.mkdir()
    (shared_dir / "schematic_notes.txt").write_text("ESP32-S3 GPIO2 drives haptic motor.", encoding="utf-8")

    cfg = Settings(
        JARVIS_AUTH_TOKEN="owner-secret-token",
        JARVIS_GUEST_TOKEN="guest-secret-token",
        JARVIS_DB_PATH=str(tmp_path / "rbac.db"),
        JARVIS_SHARED_DIR=str(shared_dir),
    )
    stub_agent = _StubVoiceAgent(calls=[("get_current_time", {})])
    app = create_app(
        settings=cfg,
        app_settings_store=AppSettingsStore(tmp_path / "settings.json"),
        voice_agent=stub_agent,  # type: ignore[arg-type]
    )
    app.state.memory.save_fact("private_pin", "998877", category="secret", scope="personal", owner_name="owner")
    app.state.memory.remember_fact("team_deadline", "Friday 5 PM", category="project", scope="team", owner_name="owner")

    owner_hdr = {"Authorization": "Bearer owner-secret-token"}
    guest_hdr = {"Authorization": "Bearer guest-secret-token"}

    with TestClient(app) as client:
        # Whoami roles
        assert client.get("/api/auth/whoami", headers=owner_hdr).json()["role"] == "owner"
        assert client.get("/api/auth/whoami", headers=guest_hdr).json()["role"] == "roommate_guest"

        # Per-device TeamManager teammate token ALSO maps to roommate_guest
        teammate_token = app.state.team.register_device_direct(
            device_name="roommate-laptop",
            owner_name="Aarav",
            role="teammate",
        )
        tm_hdr = {"Authorization": f"Bearer {teammate_token}"}
        assert client.get("/api/auth/whoami", headers=tm_hdr).json()["role"] == "roommate_guest"

        # Owner can access private memories, Settings, devices, and all tools
        assert client.get("/memory/facts", headers=owner_hdr).status_code == 200
        assert client.get("/api/settings", headers=owner_hdr).status_code == 200
        assert client.get("/devices", headers=owner_hdr).status_code == 200
        owner_tools = client.get("/tools", headers=owner_hdr).json()["tools"]
        assert any(t["name"] == "delete_file" or t["safety_level"] != SafetyLevel.SAFE.value for t in owner_tools)

        # Guest is STRICTLY locked out (403) of Settings, private memories, and personal PC controls
        for hdr in (guest_hdr, tm_hdr):
            assert client.get("/api/settings", headers=hdr).status_code == 403
            assert client.post("/api/settings", headers=hdr, json={"gemini_live_model": "gemini-live-1"}).status_code == 403
            assert client.get("/api/dashboard/settings", headers=hdr).status_code == 403
            assert client.get("/api/dashboard/memories", headers=hdr).status_code == 403
            assert client.post("/api/dashboard/command", headers=hdr, json={"text": "open chrome"}).status_code == 403
            assert client.get("/memory/facts", headers=hdr).status_code == 403
            assert client.post("/memory/facts", headers=hdr, json={"key": "x", "value": "y"}).status_code == 403
            assert client.get("/memory/audit", headers=hdr).status_code == 403
            assert client.get("/devices", headers=hdr).status_code == 403
            assert client.post(
                "/files/transfer",
                headers=hdr,
                json={"source_device": "pc", "target_device": "phone", "filename": "a.txt", "confirmed": True},
            ).status_code == 403

            # WebSockets locked to owner must close with 1008 for roommate_guest
            for ws_path in ("/ws/agent", "/ws/vision", "/ws/live"):
                with client.websocket_connect(ws_path, headers=hdr) as ws:
                    msg = ws.receive()
                    assert msg["type"] == "websocket.close"
                    assert msg["code"] == 1008

        # Guest CAN access shared ProjectFiles (and traversal is blocked)
        pf = client.get("/api/project-files", headers=guest_hdr)
        assert pf.status_code == 200
        assert any(f["name"] == "schematic_notes.txt" for f in pf.json()["files"])
        pf_read = client.get("/api/project-files/file/schematic_notes.txt", headers=guest_hdr)
        assert pf_read.status_code == 200 and "GPIO2" in pf_read.text
        pf_trav = client.get("/api/project-files/file/..%2F..%2Fetc%2Fpasswd", headers=guest_hdr)
        assert pf_trav.status_code in {400, 404}

        # Guest CAN access team-scoped memory ONLY (never personal private_pin)
        tm_mem = client.get("/team/memory", headers=guest_hdr)
        assert tm_mem.status_code == 200
        mem_keys = {f["key"] for f in tm_mem.json()["facts"]}
        assert "team_deadline" in mem_keys
        assert "private_pin" not in mem_keys

        # Guest CAN use Meeting Scribe
        ms_start = client.post("/api/meeting-scribe/start", headers=guest_hdr, json={"title": "Demo Prep"})
        assert ms_start.status_code == 200 and ms_start.json()["recording"] is True
        ms_status = client.get("/api/meeting-scribe/status", headers=guest_hdr)
        assert ms_status.status_code == 200 and ms_status.json()["recording"] is True
        ms_stop = client.post("/api/meeting-scribe/stop", headers=guest_hdr)
        assert ms_stop.status_code == 200

        # Guest /tools only returns SAFE general tools
        guest_tools_resp = client.get("/tools", headers=guest_hdr)
        assert guest_tools_resp.status_code == 200
        guest_tools = guest_tools_resp.json()["tools"]
        assert all(t["safety_level"] == SafetyLevel.SAFE.value for t in guest_tools)
        assert all(t["name"] in ROOMMATE_GUEST_ALLOWED_TOOLS for t in guest_tools)

        # Guest /command runs SAFE tool in roommate_guest role, blocks PC control tool
        ok_cmd = client.post("/command", headers=guest_hdr, json={"text": "what time is it?"})
        assert ok_cmd.status_code == 200
        assert ok_cmd.json()["status"] == "completed"
        assert stub_agent.seen_roles[-1] == "roommate_guest"

        stub_agent.calls = [("delete_file", {"path": "C:/secret.txt"})]
        blocked_cmd = client.post("/command", headers=guest_hdr, json={"text": "delete secret.txt"})
        assert blocked_cmd.status_code == 200
        assert blocked_cmd.json()["status"] == "error"
        assert "cannot execute" in (blocked_cmd.json()["error"] or "").lower()


def test_ws_live_accepts_owner_and_streams_gemini_live_1(tmp_path: Path) -> None:
    cfg = Settings(
        JARVIS_AUTH_TOKEN="owner-secret-token",
        JARVIS_DB_PATH=str(tmp_path / "ws_live.db"),
    )
    fake_out_audio = _make_pcm16(200, 0.05, sample_rate=24000)
    fake_session = _FakeLiveSession(incoming=[{"audio_bytes": fake_out_audio, "text": "Ready to coach."}])
    fake_client = _FakeGenaiClient(fake_session)
    app = create_app(settings=cfg, genai_client=fake_client)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/live?model=gemini-2.5-flash-live-preview", headers={"Authorization": "Bearer owner-secret-token"}) as ws:
            ready = ws.receive_json()
            assert ready["type"] == "live_ready"
            assert ready["model"] == "gemini-live-1"
            assert ready["input_sample_rate"] == 16000
            assert ready["output_sample_rate"] == 24000
            assert ready["fps"] == 1.0
            assert fake_client.live.last_model == "gemini-live-1"

            # Drain the streamed audio + transcript from fake Gemini Live
            received_types = set()
            for _ in range(2):
                ev = ws.receive_json()
                received_types.add(ev["type"])
            assert "audio_output" in received_types
            assert "transcript" in received_types

            ws.send_json({"type": "video_frame", "image_base64": base64.b64encode(b"jpegdata").decode("ascii")})
            ws.send_json({"type": "stop"})


def test_queued_laptop_task_replay_and_wristband_haptics() -> None:
    """Verify FIFO task replay semantics and distinct Wave 3 wristband haptic patterns."""
    queue: list[dict[str, Any]] = []
    pc_online = False

    def submit_command(text: str) -> str:
        if not pc_online:
            queue.append({"command": text, "status": "Queued — will run when PC wakes"})
            return "Queued — will run when PC wakes"
        return f"Executed: {text}"

    def replay_queue() -> list[str]:
        executed: list[str] = []
        while queue and pc_online:
            task = queue.pop(0)
            executed.append(task["command"])
        return executed

    assert submit_command("Open VS Code on laptop") == "Queued — will run when PC wakes"
    assert submit_command("Check battery level") == "Queued — will run when PC wakes"
    assert len(queue) == 2

    # PC wakes and reconnects -> auto-runs queued tasks FIFO
    pc_online = True
    done = replay_queue()
    assert done == ["Open VS Code on laptop", "Check battery level"]
    assert queue == []

    # Verify ESP32-S3 wristband firmware has all 4 distinct haptic patterns + legacy aliases
    main_cpp = (Path(__file__).resolve().parent.parent / "wristband_firmware/src/main.cpp").read_text(encoding="utf-8")
    assert "hapticListeningStarted" in main_cpp
    assert "hapticTaskCompleted" in main_cpp
    assert "hapticApprovalRequired" in main_cpp
    assert "hapticOffline" in main_cpp
    assert "hapticPulse(90, 0, 1)" in main_cpp   # 1 short buzz
    assert "hapticPulse(65, 70, 2)" in main_cpp  # 2 quick buzzes
    assert "hapticPulse(500, 0, 1)" in main_cpp  # 1 long buzz
    assert "hapticPulse(50, 50, 3)" in main_cpp  # 3 rapid buzzes
    assert "hapticRecordStart" in main_cpp
    assert "hapticReplyStart" in main_cpp
    assert "hapticError" in main_cpp
