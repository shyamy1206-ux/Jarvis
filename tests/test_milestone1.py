"""Milestone 1 tests: /ws/voice auth, Sarvam STT/TTS, Gemini tool calling, and multilingual payloads."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.llm import STARTER_TOOL_SPECS, VoiceLLMAgent, get_current_time, web_search_summary
from brain.sarvam_stt import SarvamSTTClient
from brain.sarvam_tts import SarvamTTSClient, SarvamTTSError
from brain.server import create_app
from brain.voice import synthesize_speech, transcribe_audio
from pc_agent.mic_client import build_audio_payload, build_text_payload, parse_args
from shared.safety import SafetyLevel


class _FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return self._responses.pop(0)


class _FakeGenAIClient:
    def __init__(self, responses):
        self.models = _FakeModels(responses)


def _mock_stt_client(settings: Settings, transcript: str, language_code: str) -> SarvamSTTClient:
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("latin1")
        assert "saaras:v4" in body
        assert "codemix" in body
        assert request.headers.get("api-subscription-key") == settings.sarvam_api_key
        return httpx.Response(200, json={"transcript": transcript, "language_code": language_code})

    return SarvamSTTClient(settings, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def _mock_tts_client(settings: Settings, audio_bytes: bytes, expected_lang: str | None = None) -> SarvamTTSClient:
    b64 = base64.b64encode(audio_bytes).decode("ascii")

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["model"] == "bulbul:v4-flash"
        if expected_lang:
            assert payload["language_code"] == expected_lang
        assert request.headers.get("api-subscription-key") == settings.sarvam_api_key
        return httpx.Response(200, json={"audios": [b64]})

    return SarvamTTSClient(settings, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_starter_tools_are_tagged_safe() -> None:
    assert STARTER_TOOL_SPECS["get_current_time"].safety_level == SafetyLevel.SAFE
    assert STARTER_TOOL_SPECS["web_search_summary"].safety_level == SafetyLevel.SAFE
    now = get_current_time()
    assert "ist_time" in now and "utc_iso" in now


def test_web_search_summary_parses_real_schema() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["q"] == "Pune"
        return httpx.Response(
            200,
            json={
                "Heading": "Pune",
                "AbstractText": "Pune is a major city in Maharashtra, India.",
                "AbstractURL": "https://example.org/pune",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = web_search_summary("Pune", http_client=client)

    assert result["found"] is True
    assert "Maharashtra" in result["summary"]


async def test_voice_helpers_transcribe_and_synthesize(test_settings: Settings) -> None:
    stt = _mock_stt_client(test_settings, "Aaj Pune madhe time kay aahe?", "mr-IN")
    res = await transcribe_audio(b"RIFFwav", settings=test_settings, stt_client=stt)
    assert res.transcript == "Aaj Pune madhe time kay aahe?"
    assert res.language_code == "mr-IN"

    raw_wav = b"RIFFplayableWAV"
    tts = _mock_tts_client(test_settings, raw_wav, expected_lang="mr-IN")
    audio_out = await synthesize_speech("**सध्या** आठ वाजले.", "mr-IN", settings=test_settings, tts_client=tts)
    assert audio_out == raw_wav

    with pytest.raises(SarvamTTSError, match="en-US"):
        await synthesize_speech("Hello", "en-US", settings=test_settings)


def test_ws_voice_rejects_unauthorized_and_unconfigured_token(test_settings: Settings, tmp_path) -> None:
    app = create_app(settings=test_settings)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/voice", headers={"Authorization": "Bearer wrong"}) as ws:
            msg = ws.receive()
            assert msg["type"] == "websocket.close"
            assert msg["code"] == 1008

        with client.websocket_connect("/ws/voice") as ws:
            msg = ws.receive()
            assert msg["type"] == "websocket.close"
            assert msg["code"] == 1008

    no_auth_cfg = Settings(JARVIS_AUTH_TOKEN="", JARVIS_DB_PATH=str(tmp_path / "noauth.db"))
    no_auth_app = create_app(settings=no_auth_cfg)
    with TestClient(no_auth_app) as client:
        with client.websocket_connect("/ws/voice?token=anything") as ws:
            msg = ws.receive()
            assert msg["type"] == "websocket.close"
            assert msg["code"] == 1011


def test_ws_voice_audio_pipeline_runs_stt_tool_gemini_and_tts(
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    fake_wav_out = b"RIFFreplyaudio"
    stt = _mock_stt_client(test_settings, "What time is it right now?", "en-IN")
    tts = _mock_tts_client(test_settings, fake_wav_out, expected_lang="en-IN")
    fake_gemini = _FakeGenAIClient(
        [
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="get_current_time", args={})],
                text=None,
            ),
            SimpleNamespace(
                function_calls=[],
                text="It is **currently** available in IST right now.",
            ),
        ]
    )
    agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_gemini)
    app = create_app(settings=test_settings, stt_client=stt, tts_client=tts, voice_agent=agent)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/voice", headers=auth_headers) as ws:
            ws.send_json(build_audio_payload(b"RIFFinputmic"))
            resp = ws.receive_json()

    assert resp["type"] == "voice_response"
    assert resp["transcript"] == "What time is it right now?"
    assert resp["language"] == "en"
    assert resp["language_code"] == "en-IN"
    assert len(resp["tool_calls"]) == 1
    assert resp["tool_calls"][0]["name"] == "get_current_time"
    assert resp["tool_calls"][0]["ok"] is True
    assert "*" not in resp["assistant_text"]
    assert base64.b64decode(resp["audio_base64"]) == fake_wav_out
    assert resp["error"] is None


@pytest.mark.parametrize(
    ("text", "expected_lang", "expected_tts_code", "reply"),
    [
        ("What is the current time?", "en", "en-IN", "It is 9 PM IST."),
        ("आता किती वाजले आहेत?", "mr", "mr-IN", "सध्या नऊ वाजले आहेत."),
        ("अभी समय क्या हुआ है?", "hi", "hi-IN", "अभी रात के नौ बजे हैं।"),
    ],
)
def test_ws_voice_multilingual_text_payloads(
    test_settings: Settings,
    auth_headers: dict[str, str],
    text: str,
    expected_lang: str,
    expected_tts_code: str,
    reply: str,
) -> None:
    fake_wav = b"RIFFtts"
    tts = _mock_tts_client(test_settings, fake_wav, expected_lang=expected_tts_code)
    fake_gemini = _FakeGenAIClient([SimpleNamespace(function_calls=[], text=reply)])
    agent = VoiceLLMAgent(settings=test_settings, genai_client=fake_gemini)
    app = create_app(settings=test_settings, tts_client=tts, voice_agent=agent)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/voice", headers=auth_headers) as ws:
            ws.send_json(build_text_payload(text, synthesize_audio=True))
            resp = ws.receive_json()

    assert resp["type"] == "voice_response"
    assert resp["transcript"] == text
    assert resp["language"] == expected_lang
    assert resp["language_code"] == expected_tts_code
    assert resp["assistant_text"] == reply
    assert base64.b64decode(resp["audio_base64"]) == fake_wav


def test_ws_voice_reports_stt_error_without_faking_success(
    test_settings: Settings,
    auth_headers: dict[str, str],
) -> None:
    def fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream down")

    failing_stt = SarvamSTTClient(test_settings, http_client=httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)))
    app = create_app(settings=test_settings, stt_client=failing_stt)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/voice", headers=auth_headers) as ws:
            ws.send_json(build_audio_payload(b"RIFFinput"))
            resp = ws.receive_json()

    assert resp["type"] == "error"
    assert resp["stage"] == "stt"
    assert "500" in resp["error"]


def test_mic_client_text_cli_args_and_payload() -> None:
    args = parse_args(["--text", "आता वेळ काय आहे?", "--language", "mr-IN", "--no-audio"])
    assert args.text == "आता वेळ काय आहे?"
    assert args.language == "mr-IN"
    assert args.no_audio is True
    payload = build_text_payload(args.text, language_code=args.language, synthesize_audio=not args.no_audio)
    assert payload == {
        "type": "text",
        "text": "आता वेळ काय आहे?",
        "language_code": "mr-IN",
        "synthesize_audio": False,
    }
