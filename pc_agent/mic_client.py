"""Windows push-to-talk and --text WebSocket client for JARVIS /ws/voice."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from pc_agent.audio_io import pcm16_to_wav_bytes, play_wav_base64


def default_ws_voice_url() -> str:
    """Resolve default /ws/voice URL from environment variables."""
    explicit = os.getenv("JARVIS_VOICE_WS_URL", "").strip()
    if explicit:
        return explicit
    port = os.getenv("SERVER_PORT") or os.getenv("JARVIS_PORT") or "8000"
    return f"ws://127.0.0.1:{port}/ws/voice"


def build_text_payload(
    text: str,
    *,
    language_code: str | None = None,
    synthesize_audio: bool = True,
) -> dict[str, Any]:
    """Build JSON frame payload for text-mode /ws/voice requests."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Text command must not be empty.")
    payload: dict[str, Any] = {
        "type": "text",
        "text": cleaned,
        "synthesize_audio": synthesize_audio,
    }
    if language_code:
        payload["language_code"] = language_code
    return payload


def build_audio_payload(
    wav_bytes: bytes,
    *,
    language_code: str | None = None,
    synthesize_audio: bool = True,
) -> dict[str, Any]:
    """Build JSON frame payload for audio-mode /ws/voice requests."""
    if not wav_bytes:
        raise ValueError("Audio bytes must not be empty.")
    payload: dict[str, Any] = {
        "type": "audio",
        "audio_base64": base64.b64encode(wav_bytes).decode("ascii"),
        "synthesize_audio": synthesize_audio,
    }
    if language_code:
        payload["language_code"] = language_code
    return payload


def record_push_to_talk_wav(sample_rate: int = 16000) -> bytes:
    """Record microphone audio until the user stops with Enter (push-to-talk).

    Requires 'sounddevice' and 'numpy'. Raises RuntimeError clearly if missing.
    """
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError(
            "Microphone recording requires 'sounddevice' and 'numpy'. "
            "Install them via: pip install sounddevice numpy"
        ) from exc

    chunks: list[Any] = []
    stop_event = threading.Event()

    def _callback(indata: Any, _frames: int, _time_info: Any, status: Any) -> None:
        if status:
            print(f"[audio status] {status}", file=sys.stderr)
        if not stop_event.is_set():
            chunks.append(indata.copy())

    input("Press ENTER to start recording (or use --text to skip the mic)...")
    print("Recording... Press ENTER again to stop.")
    with sd.InputStream(samplerate=sample_rate, channels=1, dtype="int16", callback=_callback):
        input()
        stop_event.set()

    if not chunks:
        raise RuntimeError("No audio frames were captured from the microphone.")

    pcm = np.concatenate(chunks, axis=0).astype(np.int16).tobytes()
    return pcm16_to_wav_bytes(pcm, sample_rate=sample_rate, channels=1)


def record_hold_space_wav(sample_rate: int = 16000) -> bytes:
    """Windows Spacebar push-to-talk using msvcrt + sounddevice with Enter fallback."""
    if sys.platform != "win32":
        return record_push_to_talk_wav(sample_rate=sample_rate)
    try:
        import msvcrt
        import time

        import numpy as np
        import sounddevice as sd
    except ImportError:
        return record_push_to_talk_wav(sample_rate=sample_rate)

    print("Press and hold SPACEBAR to talk (release to send)...")
    while True:
        if msvcrt.kbhit():
            ch = msvcrt.getwch()
            if ch == " ":
                break
            if ch == "\r":
                return record_push_to_talk_wav(sample_rate=sample_rate)
        time.sleep(0.02)

    chunks: list[Any] = []
    stop_event = threading.Event()

    def _callback(indata: Any, _frames: int, _time_info: Any, _status: Any) -> None:
        if not stop_event.is_set():
            chunks.append(indata.copy())

    # On Windows console, auto-repeat emits ' ' periodically; stop after short idle gap.
    last_space = time.monotonic()
    with sd.InputStream(samplerate=sample_rate, channels=1, dtype="int16", callback=_callback):
        print("Listening...")
        while True:
            saw_space = False
            while msvcrt.kbhit():
                if msvcrt.getwch() == " ":
                    saw_space = True
            if saw_space:
                last_space = time.monotonic()
            elif time.monotonic() - last_space > 0.65:
                break
            time.sleep(0.03)
        stop_event.set()

    if not chunks:
        raise RuntimeError("No audio frames were captured from the microphone.")

    pcm = np.concatenate(chunks, axis=0).astype(np.int16).tobytes()
    return pcm16_to_wav_bytes(pcm, sample_rate=sample_rate, channels=1)


async def send_voice_request(
    *,
    ws_url: str,
    token: str,
    payload: dict[str, Any],
    play_audio: bool = True,
    save_audio_path: str | None = None,
) -> dict[str, Any]:
    """Send a single text or audio payload to /ws/voice and display/play the response."""
    if not token:
        raise RuntimeError("JARVIS_AUTH_TOKEN is missing. Set it in .env or pass --token.")

    import websockets

    headers = {"Authorization": f"Bearer {token}"}
    async with websockets.connect(ws_url, additional_headers=headers) as ws:
        await ws.send(json.dumps(payload))
        raw = await ws.recv()
        response = json.loads(raw)

    print(f"Type: {response.get('type')}")
    if response.get("transcript"):
        print(f"Transcript: {response['transcript']}")
    if response.get("language_code"):
        print(f"Language: {response.get('language')} ({response['language_code']})")
    if response.get("tool_calls"):
        print(f"Tool calls: {json.dumps(response['tool_calls'], ensure_ascii=False)}")
    if response.get("assistant_text"):
        print(f"JARVIS: {response['assistant_text']}")
    if response.get("error"):
        print(f"Error: {response['error']}", file=sys.stderr)

    audio_b64 = response.get("audio_base64")
    if audio_b64:
        audio_bytes = base64.b64decode(audio_b64)
        if save_audio_path:
            out_path = Path(save_audio_path)
            out_path.write_bytes(audio_bytes)
            print(f"Saved reply audio to: {out_path}")
        if play_audio:
            await asyncio.to_thread(play_wav_base64, audio_b64)

    return response


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="JARVIS Windows push-to-talk /ws/voice client")
    parser.add_argument("--text", type=str, default=None, help="Send text instead of recording microphone audio.")
    parser.add_argument("--url", type=str, default=None, help="WebSocket URL (default: ws://127.0.0.1:<SERVER_PORT>/ws/voice).")
    parser.add_argument("--token", type=str, default=None, help="Bearer token (defaults to JARVIS_AUTH_TOKEN from .env).")
    parser.add_argument("--language", type=str, default=None, help="Optional language hint (en-IN, hi-IN, mr-IN).")
    parser.add_argument("--no-audio", action="store_true", help="Skip TTS synthesis and local audio playback.")
    parser.add_argument("--save-audio", type=str, default=None, help="Optional file path to save reply WAV audio.")
    parser.add_argument("--enter-ptt", action="store_true", help="Use Enter-to-start/stop instead of Spacebar push-to-talk.")
    parser.add_argument("--sample-rate", type=int, default=16000, help="Mic sample rate in Hz (default: 16000).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    ws_url = args.url or default_ws_voice_url()
    token = args.token or os.getenv("JARVIS_AUTH_TOKEN", "").strip()
    want_audio = not args.no_audio

    if args.text is not None:
        payload = build_text_payload(
            args.text,
            language_code=args.language,
            synthesize_audio=want_audio,
        )
    else:
        if args.enter_ptt:
            wav_bytes = record_push_to_talk_wav(sample_rate=args.sample_rate)
        else:
            wav_bytes = record_hold_space_wav(sample_rate=args.sample_rate)
        payload = build_audio_payload(
            wav_bytes,
            language_code=args.language,
            synthesize_audio=want_audio,
        )

    resp = asyncio.run(
        send_voice_request(
            ws_url=ws_url,
            token=token,
            payload=payload,
            play_audio=want_audio,
            save_audio_path=args.save_audio,
        )
    )
    return 1 if resp.get("type") == "error" or resp.get("error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
