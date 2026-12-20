"""Zero-key Milestone 1 tests: Ollama qwen2.5:7b tool calling, faster-whisper, IndicConformer hook, and edge-tts."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from brain.config import Settings
from brain.llm_nokey import OllamaToolAgent, get_current_time, get_system_info
from brain.sarvam_stt import STTResult
from brain.voice_nokey import (
    select_edge_voice,
    synthesize_speech_nokey,
    transcribe_with_faster_whisper,
)


def _nokey_settings(tmp_path: Path) -> Settings:
    return Settings(
        GEMINI_API_KEY="",
        SARVAM_API_KEY="",
        OLLAMA_BASE_URL="http://localhost:11434",
        OLLAMA_MODEL="qwen2.5:7b",
        WHISPER_MODEL="small",
        JARVIS_DB_PATH=str(tmp_path / "nokey.db"),
    )


def test_starter_tools_return_real_data() -> None:
    now = get_current_time()
    assert "ist_time" in now and "ist_date" in now
    info = get_system_info()
    assert info["os"]
    assert info["cpu_count"] >= 1
    assert info["free_disk_gb"] >= 0


def test_edge_tts_voice_selection_for_en_hi_mr() -> None:
    assert select_edge_voice("en-IN") == ("en-IN", "en-IN-NeerjaNeural")
    assert select_edge_voice("hi-IN") == ("hi-IN", "hi-IN-SwaraNeural")
    assert select_edge_voice("mr-IN") == ("mr-IN", "mr-IN-AarohiNeural")
    assert select_edge_voice("minglish") == ("mr-IN", "mr-IN-AarohiNeural")
    assert select_edge_voice("hinglish") == ("hi-IN", "hi-IN-SwaraNeural")


def test_faster_whisper_stt_and_indic_conformer_hook() -> None:
    class _FakeWhisper:
        def transcribe(self, _path, language=None, vad_filter=True):
            assert vad_filter is True
            return [SimpleNamespace(text="आता वेळ काय झाली")], SimpleNamespace(language="mr")

    res = transcribe_with_faster_whisper(b"RIFFwav", model_size="small", whisper_model=_FakeWhisper())
    assert res.transcript == "आता वेळ काय झाली"
    assert res.language_code == "mr-IN"

    class _FakeIndicConformer:
        def transcribe(self, _audio: bytes, language_hint: str | None = None) -> STTResult:
            return STTResult(transcript="नमस्कार जार्विस", language_code="mr-IN", raw_response={"engine": "indicconformer"})

    hook_res = transcribe_with_faster_whisper(b"RIFFwav", indic_conformer=_FakeIndicConformer())
    assert hook_res.transcript == "नमस्कार जार्विस"
    assert hook_res.raw_response["engine"] == "indicconformer"


async def test_edge_tts_and_offline_pyttsx3_fallback() -> None:
    captured_voices: list[str] = []

    async def fake_edge(text: str, voice: str) -> bytes:
        captured_voices.append(voice)
        assert "*" not in text
        return b"ID3fakemp3"

    audio, codec, engine = await synthesize_speech_nokey(
        "**सध्या** आठ वाजले.",
        "mr-IN",
        edge_synth_fn=fake_edge,
    )
    assert audio == b"ID3fakemp3"
    assert codec == "mp3"
    assert engine == "edge-tts"
    assert captured_voices == ["mr-IN-AarohiNeural"]

    async def failing_edge(_text: str, _voice: str) -> bytes:
        raise ConnectionError("no internet")

    def fake_offline(text: str) -> bytes:
        assert "Hello" in text
        return b"RIFFofflinewav"

    off_audio, off_codec, off_engine = await synthesize_speech_nokey(
        "Hello offline",
        "en-IN",
        edge_synth_fn=failing_edge,
        offline_synth_fn=fake_offline,
    )
    assert off_audio == b"RIFFofflinewav"
    assert off_codec == "wav"
    assert off_engine == "pyttsx3"


async def test_ollama_qwen_tool_calling_with_zero_api_keys(tmp_path: Path) -> None:
    cfg = _nokey_settings(tmp_path)
    assert cfg.gemini_api_key == "" and cfg.sarvam_api_key == ""
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "qwen2.5:7b"
        if call_count == 1:
            assert any(t["function"]["name"] == "get_system_info" for t in body["tools"])
            return httpx.Response(
                200,
                json={
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {"function": {"name": "get_current_time", "arguments": {}}},
                            {"function": {"name": "get_system_info", "arguments": {}}},
                        ],
                    }
                },
            )
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": "**Done!** System status and time checked."}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        agent = OllamaToolAgent(cfg, http_client=client)
        res = await agent.generate_reply("What time is it and tell me my system info?")

    assert call_count == 2
    assert res.error is None
    assert res.model == "qwen2.5:7b"
    assert len(res.tool_calls) == 2
    assert {tc["name"] for tc in res.tool_calls} == {"get_current_time", "get_system_info"}
    assert all(tc["ok"] for tc in res.tool_calls)
    assert "*" not in res.assistant_text


@pytest.mark.parametrize(
    ("text", "expected_lang", "expected_bcp47", "reply"),
    [
        ("What is the time?", "en", "en-IN", "It is 9 PM IST."),
        ("आता किती वाजले आहेत?", "mr", "mr-IN", "सध्या नऊ वाजले आहेत."),
        ("अभी समय क्या हुआ है?", "hi", "hi-IN", "अभी नौ बजे हैं।"),
    ],
)
async def test_ollama_multilingual_routing_zero_keys(
    tmp_path: Path,
    text: str,
    expected_lang: str,
    expected_bcp47: str,
    reply: str,
) -> None:
    cfg = _nokey_settings(tmp_path)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"role": "assistant", "content": reply}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        agent = OllamaToolAgent(cfg, http_client=client)
        res = await agent.generate_reply(text)

    assert res.detected_language.value == expected_lang
    assert res.language_code == expected_bcp47
    assert res.assistant_text == reply
    assert res.error is None
