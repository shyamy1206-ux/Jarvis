"""Wave 1 (Prompt F) tests: Interactions API chaining, fast/deep routing, bulbul:v4-flash streaming TTS, barge-in."""

from __future__ import annotations

import asyncio
import base64
import json
import struct
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from brain.config import Settings
from brain.llm import VoiceLLMAgent, select_gemini_model, split_voice_and_detail_text
from brain.tts_stream import (
    DEFAULT_V4_FLASH_SPEAKER,
    SARVAM_STREAM_MODEL,
    SarvamTTSStreamClient,
    build_sarvam_tts_ws_url,
    is_valid_v4_flash_speaker,
    resolve_v4_flash_speaker,
)
from pc_agent.mic_client import BargeInPlaybackController, pcm16_rms_energy


class _FakeInteractionsClient:
    """Mock client exposing both ``interactions.create`` and stateless ``models.generate_content``."""

    def __init__(self, *, fail_stale_once: bool = False) -> None:
        self.interaction_calls: list[dict[str, Any]] = []
        self.stateless_calls: list[dict[str, Any]] = []
        self._fail_stale_once = fail_stale_once
        self._turn = 0
        self.interactions = SimpleNamespace(create=self._create_interaction)
        self.models = SimpleNamespace(generate_content=self._generate_content)

    def _create_interaction(self, **kwargs: Any) -> Any:
        self.interaction_calls.append(dict(kwargs))
        if self._fail_stale_once and kwargs.get("previous_interaction_id"):
            self._fail_stale_once = False
            raise RuntimeError("Interaction not found")
        self._turn += 1
        return SimpleNamespace(
            id=f"int_{self._turn}",
            text=f"Reply turn {self._turn}.",
            function_calls=[],
        )

    def _generate_content(self, **kwargs: Any) -> Any:
        self.stateless_calls.append(dict(kwargs))
        return SimpleNamespace(text="Stateless privacy reply.", function_calls=[])


class _FakeWsContext:
    def __init__(self, incoming: list[str], *, wait_before_msg: float = 0.0) -> None:
        self.incoming = list(incoming)
        self.sent: list[dict[str, Any]] = []
        self.closed = False
        self.wait_before_msg = wait_before_msg

    async def __aenter__(self) -> "_FakeWsContext":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        self.closed = True
        return False

    async def send(self, data: str) -> None:
        self.sent.append(json.loads(data))

    async def recv(self) -> str:
        if self.wait_before_msg:
            await asyncio.sleep(self.wait_before_msg)
        if not self.incoming:
            return json.dumps({"type": "event", "data": {"event_type": "final"}})
        return self.incoming.pop(0)

    async def close(self) -> None:
        self.closed = True


async def test_interactions_api_chains_previous_interaction_id_and_respects_store_false(tmp_path: Path) -> None:
    """Interactions API chains previous_interaction_id per session; store=False uses stateless calls."""
    cfg = Settings(GEMINI_API_KEY="fake-key", JARVIS_DB_PATH=str(tmp_path / "w1.db"))
    fake = _FakeInteractionsClient()
    agent = VoiceLLMAgent(settings=cfg, genai_client=fake)

    r1 = await agent.generate_reply("Hello Jarvis", session_id="desk-1")
    r2 = await agent.generate_reply("What did I just say?", session_id="desk-1")
    r_other = await agent.generate_reply("Separate chat", session_id="phone-2")

    assert r1.interaction_id == "int_1"
    assert r2.interaction_id == "int_2"
    assert r_other.interaction_id == "int_3"
    assert "previous_interaction_id" not in fake.interaction_calls[0]
    assert fake.interaction_calls[1]["previous_interaction_id"] == "int_1"
    assert "previous_interaction_id" not in fake.interaction_calls[2]

    # Reset session clears chain cleanly
    agent.reset_session("desk-1")
    await agent.generate_reply("Fresh start", session_id="desk-1")
    assert "previous_interaction_id" not in fake.interaction_calls[3]

    # Privacy mode store=False skips Interactions API storage and falls back to stateless call
    r_priv = await agent.generate_reply("Private question", session_id="desk-1", store_interactions=False)
    assert r_priv.interaction_id is None
    assert "Stateless" in r_priv.assistant_text
    assert len(fake.stateless_calls) == 1


async def test_interactions_api_recovers_from_stale_previous_id(tmp_path: Path) -> None:
    """If server says previous_interaction_id expired, client clears it and retries fresh."""
    cfg = Settings(GEMINI_API_KEY="fake-key", JARVIS_DB_PATH=str(tmp_path / "w1_stale.db"))
    fake = _FakeInteractionsClient(fail_stale_once=True)
    agent = VoiceLLMAgent(settings=cfg, genai_client=fake)

    r1 = await agent.generate_reply("Turn one", session_id="s1")
    assert r1.interaction_id == "int_1"

    r2 = await agent.generate_reply("Turn two", session_id="s1")
    assert r2.interaction_id == "int_2"
    assert "previous_interaction_id" not in fake.interaction_calls[-1]


def test_fast_vs_deep_model_routing_and_voice_mode_splitting() -> None:
    """Simple commands route to Flash-Lite; coding/planning route to GEMINI_DEEP_MODEL."""
    assert select_gemini_model("What time is it?") == "gemini-3.5-flash-lite"
    assert select_gemini_model("Open Chrome") == "gemini-3.5-flash-lite"
    assert select_gemini_model("Debug this Python traceback and refactor the class") == "gemini-3.6-flash"
    assert (
        select_gemini_model("Give me a multi-step plan", fast_model="fast-m", deep_model="custom-deep")
        == "custom-deep"
    )
    assert select_gemini_model("x" * 450) == "gemini-3.6-flash"

    # Voice mode splits code/details out of spoken text
    spoken, detail = split_voice_and_detail_text(
        "Here is a quick helper function.\n```python\ndef add(a, b): return a + b\n```",
        voice_mode=True,
    )
    assert "```" not in spoken
    assert detail is not None and "def add" in detail

    spoken2, detail2 = split_voice_and_detail_text(
        "Done, I updated the settings. DETAILS: Full JSON diff attached here.",
        voice_mode=True,
    )
    assert spoken2 == "Done, I updated the settings."
    assert detail2 == "Full JSON diff attached here."


def test_bulbul_v4_flash_speaker_validation_rejects_legacy_names() -> None:
    """Legacy v2/v3 short speaker names are NEVER sent to bulbul:v4-flash."""
    assert DEFAULT_V4_FLASH_SPEAKER == "roopa_hi_companion"
    assert is_valid_v4_flash_speaker("roopa_hi_companion") is True
    assert is_valid_v4_flash_speaker("anushka") is False
    assert is_valid_v4_flash_speaker("roopa") is False
    assert is_valid_v4_flash_speaker("Roopa") is False
    assert is_valid_v4_flash_speaker("shubh") is False
    assert resolve_v4_flash_speaker("anushka") == DEFAULT_V4_FLASH_SPEAKER
    assert resolve_v4_flash_speaker("Roopa") == DEFAULT_V4_FLASH_SPEAKER
    assert resolve_v4_flash_speaker("shubh") == DEFAULT_V4_FLASH_SPEAKER
    assert resolve_v4_flash_speaker("Roopa_Hi_Companion") == "roopa_hi_companion"
    assert resolve_v4_flash_speaker("kavya_enhi_calm") == "kavya_enhi_calm"

    url = build_sarvam_tts_ws_url("https://api.sarvam.ai")
    assert url == f"wss://api.sarvam.ai/text-to-speech/ws?model={SARVAM_STREAM_MODEL}&send_completion_event=true"


async def test_sarvam_tts_websocket_streams_chunks_and_flushes() -> None:
    """SarvamTTSStreamClient sends config (valid v4-flash speaker), text chunks, and flush."""
    audio_chunk = b"RIFFfakewavbytes"
    fake_ws = _FakeWsContext(
        [
            json.dumps({"type": "audio", "data": {"audio": base64.b64encode(audio_chunk).decode("ascii")}}),
            json.dumps({"type": "event", "data": {"event_type": "final"}}),
        ]
    )
    captured_urls: list[str] = []

    def _connector(url: str, **_kw: Any) -> _FakeWsContext:
        captured_urls.append(url)
        return fake_ws

    cfg = Settings(SARVAM_API_KEY="fake-sarvam-key", SARVAM_TTS_SPEAKER="shubh")  # legacy name passed!
    client = SarvamTTSStreamClient(cfg, ws_connector=_connector)
    chunks = [c async for c in client.stream_audio(["Hello world.", "Ready to help."])]

    assert captured_urls[0].endswith("model=bulbul:v4-flash&send_completion_event=true")
    assert chunks == [audio_chunk]
    assert fake_ws.sent[0]["type"] == "config"
    # Legacy "shubh" MUST be replaced with valid v4-flash persona ID
    assert fake_ws.sent[0]["data"]["speaker"] == DEFAULT_V4_FLASH_SPEAKER
    assert fake_ws.sent[1] == {"type": "text", "data": {"text": "Hello world."}}
    assert fake_ws.sent[2] == {"type": "text", "data": {"text": "Ready to help."}}
    assert fake_ws.sent[3] == {"type": "flush"}


async def test_client_barge_in_stops_audio_clears_buffer_and_closes_ws() -> None:
    """Detecting user speech during playback stops audio, clears buffer, and closes TTS WS."""
    events: list[str] = []
    ctrl = BargeInPlaybackController(
        speech_threshold=0.05,
        stop_audio_fn=lambda: events.append("stop_audio"),
        close_ws_fn=lambda: events.append("close_ws"),
    )
    assert ctrl.enqueue_audio(b"chunk-1") is True
    assert ctrl.enqueue_audio(b"chunk-2") is True
    assert len(ctrl.audio_buffer) == 2

    # Quiet background noise does NOT interrupt
    quiet_pcm = struct.pack("<100h", *([100] * 100))
    assert pcm16_rms_energy(quiet_pcm) < 0.05
    assert ctrl.on_mic_frame(quiet_pcm) is False
    assert ctrl.interrupted is False

    # User speaking loudly triggers immediate barge-in
    loud_pcm = struct.pack("<100h", *([8000] * 100))
    assert ctrl.on_mic_frame(loud_pcm) is True
    assert ctrl.interrupted is True
    assert ctrl.cancel_event.is_set() is True
    assert ctrl.playback_stopped is True
    assert ctrl.ws_closed is True
    assert len(ctrl.audio_buffer) == 0
    assert ctrl.enqueue_audio(b"late-chunk") is False
    assert events == ["stop_audio", "close_ws"]

    # Stream respects cancel_event and closes WS immediately
    fake_ws = _FakeWsContext(
        [json.dumps({"type": "audio", "data": {"audio": base64.b64encode(b"abc").decode("ascii")}})]
    )
    cfg = Settings(SARVAM_API_KEY="fake-sarvam-key")
    stream = SarvamTTSStreamClient(cfg, ws_connector=lambda *_a, **_kw: fake_ws)
    pre_cancelled = asyncio.Event()
    pre_cancelled.set()
    out = [c async for c in stream.stream_audio(["Should abort"], cancel_event=pre_cancelled)]
    assert out == []
    assert fake_ws.closed is True


def test_dashboard_settings_includes_ollama_presets_and_privacy_toggle() -> None:
    """Settings HTML includes qwen2.5:3b, gemma3:4b, qwen2.5:7b presets and store_interactions toggle."""
    html = (Path(__file__).resolve().parent.parent / "brain" / "dashboard" / "index.html").read_text(encoding="utf-8")
    assert "qwen2.5:3b" in html
    assert "gemma3:4b" in html
    assert "qwen2.5:7b" in html
    assert 'id="storeInteractionsToggle"' in html
