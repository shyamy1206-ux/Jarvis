"""Milestone 23: Floating Desktop 'Voice Orb' HUD + pure-Python chime generator."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import struct
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

logger = logging.getLogger(__name__)

OrbState = Literal["Idle", "Listening", "Thinking", "Speaking", "Paused"]
SOUNDS_DIR = Path(__file__).resolve().parent / "assets" / "sounds"


def _write_chime_wav(path: Path, notes: list[tuple[float, int, float]], sample_rate: int = 22050) -> Path:
    """Generate a soft sine-wave chime WAV file with smooth fade-in/out envelope."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = bytearray()
    for freq_hz, duration_ms, volume in notes:
        total = max(1, int(sample_rate * duration_ms / 1000))
        fade = max(1, int(total * 0.15))
        for i in range(total):
            env = 1.0
            if i < fade:
                env = i / fade
            elif i > total - fade:
                env = (total - i) / fade
            sample = int(32767 * volume * env * math.sin(2.0 * math.pi * freq_hz * (i / sample_rate)))
            frames.extend(struct.pack("<h", max(-32768, min(32767, sample))))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return path


def ensure_default_chimes(sounds_dir: str | Path = SOUNDS_DIR) -> dict[str, Path]:
    """Create wake.wav, done.wav, and alert.wav cleanly in pure Python if missing."""
    base = Path(sounds_dir)
    defs = {
        "wake": [(523.25, 90, 0.22), (783.99, 130, 0.20)],
        "done": [(659.25, 80, 0.18), (523.25, 110, 0.16)],
        "alert": [(440.0, 120, 0.25), (392.0, 180, 0.22)],
    }
    paths: dict[str, Path] = {}
    for name, notes in defs.items():
        fp = base / f"{name}.wav"
        if not fp.is_file():
            _write_chime_wav(fp, notes)
        paths[name] = fp
    return paths


class OrbChimePlayer:
    """Optional chime player with Mute Sounds toggle."""

    def __init__(self, sounds_dir: str | Path = SOUNDS_DIR, *, muted: bool = False) -> None:
        self.sounds = ensure_default_chimes(sounds_dir)
        self.muted = muted

    def play(self, name: str) -> bool:
        if self.muted or name not in self.sounds:
            return False
        path = self.sounds[name]
        try:
            import winsound

            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
            return True
        except Exception:  # noqa: BLE001
            return False


def normalize_orb_state(raw_state: str | None) -> OrbState:
    text = (raw_state or "Idle").strip().lower()
    if "listen" in text:
        return "Listening"
    if "think" in text:
        return "Thinking"
    if "speak" in text:
        return "Speaking"
    if "pause" in text or "dnd" in text:
        return "Paused"
    return "Idle"


@dataclass
class OrbStateMachine:
    """Tracks live Orb animation state, mic level, visibility, mute, and active persona."""

    state: OrbState = "Idle"
    mic_level: float = 0.0
    visible: bool = True
    muted: bool = False
    persona_mode: str = "default"
    phase: float = 0.0

    def apply_ws_message(self, msg: dict[str, Any]) -> OrbState:
        """Apply a /ws/dashboard JSON event to the Orb state machine."""
        mtype = str(msg.get("type") or "").lower()
        payload = msg.get("payload") or {}
        if mtype == "snapshot":
            self.state = normalize_orb_state(payload.get("state"))
        elif mtype == "status":
            self.state = normalize_orb_state(payload.get("state"))
        elif mtype == "mic_level":
            self.mic_level = max(0.0, min(1.0, float(payload.get("level", 0.0))))
        elif mtype == "persona":
            if payload.get("mode"):
                self.persona_mode = str(payload["mode"])
        elif mtype == "cancel_audio":
            self.state = "Idle"
        return self.state

    def tick(self, dt: float = 0.05) -> None:
        self.phase = (self.phase + dt * 4.0) % (2.0 * math.pi)

    def current_style(self) -> dict[str, Any]:
        """Return minimal blue-and-white visual parameters for the current state."""
        if self.state == "Listening":
            ring_scale = 1.0 + 0.18 * (0.5 + 0.5 * math.sin(self.phase)) + (0.22 * self.mic_level)
            return {"color": "#2563eb", "ring_scale": round(ring_scale, 3), "animation": "pulse"}
        if self.state == "Thinking":
            return {"color": "#1d4ed8", "angle_deg": round(math.degrees(self.phase), 1), "animation": "spin"}
        if self.state == "Speaking":
            wave_amp = round(0.15 + 0.12 * math.sin(self.phase * 1.5), 3)
            return {"color": "#3b82f6", "wave_amp": wave_amp, "animation": "ripple"}
        if self.state == "Paused":
            return {"color": "#94a3b8", "ring_scale": 0.9, "animation": "dim"}
        return {"color": "#60a5fa", "ring_scale": 1.0, "animation": "idle"}


def _start_ws_listener(
    ws_url: str,
    sm: OrbStateMachine,
    chimes: OrbChimePlayer,
    stop_event: threading.Event,
    on_update: Callable[[], None] | None = None,
) -> threading.Thread:
    def _runner() -> None:
        async def _loop() -> None:
            try:
                import websockets
            except ImportError:
                logger.info("Install 'websockets' to drive the Orb live from /ws/dashboard.")
                return
            while not stop_event.is_set():
                try:
                    async with websockets.connect(ws_url) as ws:
                        while not stop_event.is_set():
                            raw = await ws.recv()
                            msg = json.loads(raw)
                            prev = sm.state
                            new_state = sm.apply_ws_message(msg)
                            if prev != new_state:
                                if new_state == "Listening":
                                    chimes.play("wake")
                                elif prev in {"Thinking", "Speaking"} and new_state == "Idle":
                                    chimes.play("done")
                            if on_update is not None:
                                on_update()
                except Exception:  # noqa: BLE001
                    if stop_event.wait(2.5):
                        break

        asyncio.run(_loop())

    t = threading.Thread(target=_runner, name="jarvis-orb-ws", daemon=True)
    t.start()
    return t


def run_tkinter_orb(
    *,
    ws_url: str = "ws://127.0.0.1:8000/ws/dashboard",
    http_base_url: str = "http://127.0.0.1:8000",
    on_ptt_toggle: Callable[[], None] | None = None,
    stop_event: threading.Event | None = None,
) -> None:
    """Lightweight transparent floating circular Orb using stdlib tkinter (zero extra installs)."""
    import tkinter as tk
    import httpx

    sm = OrbStateMachine()
    chimes = OrbChimePlayer(muted=False)
    stop_evt = stop_event if stop_event is not None else threading.Event()
    _start_ws_listener(ws_url, sm, chimes, stop_evt)

    size = 86
    root = tk.Tk()
    root.title("JARVIS Orb")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    bg_key = "#010203"
    root.configure(bg=bg_key)
    try:
        root.attributes("-transparentcolor", bg_key)
    except tk.TclError:
        pass

    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    root.geometry(f"{size}x{size}+{sw - size - 28}+{sh - size - 72}")

    canvas = tk.Canvas(root, width=size, height=size, bg=bg_key, highlightthickness=0)
    canvas.pack()

    drag = {"x": 0, "y": 0, "moved": False}

    def _on_press(e):
        drag["x"], drag["y"], drag["moved"] = e.x, e.y, False

    def _on_drag(e):
        if abs(e.x - drag["x"]) > 4 or abs(e.y - drag["y"]) > 4:
            drag["moved"] = True
        x = root.winfo_x() + e.x - drag["x"]
        y = root.winfo_y() + e.y - drag["y"]
        root.geometry(f"+{x}+{y}")

    def _on_release(_e):
        if not drag["moved"]:
            if on_ptt_toggle is not None:
                on_ptt_toggle()
            else:
                sm.state = "Idle" if sm.state == "Listening" else "Listening"
                chimes.play("wake" if sm.state == "Listening" else "done")

    def _switch_persona(mode: str) -> None:
        sm.persona_mode = mode
        try:
            httpx.post(f"{http_base_url.rstrip('/')}/api/dashboard/persona", json={"mode": mode}, timeout=3.0)
        except Exception:  # noqa: BLE001
            pass

    def _toggle_mute() -> None:
        chimes.muted = not chimes.muted
        sm.muted = chimes.muted

    menu = tk.Menu(root, tearoff=0)
    menu.add_command(label="Persona: Default", command=lambda: _switch_persona("default"))
    menu.add_command(label="Persona: Study Buddy", command=lambda: _switch_persona("study_buddy"))
    menu.add_command(label="Persona: Demo Mode", command=lambda: _switch_persona("demo_mode"))
    menu.add_separator()
    menu.add_command(label="Mute / Unmute Sounds", command=_toggle_mute)
    menu.add_command(label="Hide Orb (Close)", command=lambda: (stop_evt.set(), root.destroy()))

    def _popup(e):
        menu.tk_popup(e.x_root, e.y_root)

    canvas.bind("<Button-1>", _on_press)
    canvas.bind("<B1-Motion>", _on_drag)
    canvas.bind("<ButtonRelease-1>", _on_release)
    canvas.bind("<Button-3>", _popup)

    def _render() -> None:
        sm.tick(0.05)
        st = sm.current_style()
        canvas.delete("all")
        cx, cy = size / 2, size / 2
        base_r = 22
        if st["animation"] == "pulse":
            r = base_r * st["ring_scale"]
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=st["color"], width=3)
        elif st["animation"] == "spin":
            r = 28
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline="#1e3a5f", width=2)
            canvas.create_arc(
                cx - r, cy - r, cx + r, cy + r,
                start=st["angle_deg"], extent=110, style="arc", outline=st["color"], width=3,
            )
        elif st["animation"] == "ripple":
            r = base_r + 12 * st["wave_amp"]
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=st["color"], width=2)
        # Sleek dark-obsidian orb with crisp status ring & centered mic glyph
        canvas.create_oval(cx - 19, cy - 19, cx + 19, cy + 19, fill="#071426", outline=st["color"], width=2)
        canvas.create_oval(cx - 15, cy - 15, cx + 15, cy + 15, fill="#0b1f3a", outline="", width=0)
        # Minimal centered mic icon
        canvas.create_oval(cx - 3.5, cy - 8, cx + 3.5, cy + 1, fill=st["color"], outline="")
        canvas.create_arc(cx - 6, cy - 4, cx + 6, cy + 5, start=180, extent=180, style="arc", outline=st["color"], width=1.6)
        canvas.create_line(cx, cy + 5, cx, cy + 9, fill=st["color"], width=1.6)
        canvas.create_line(cx - 3.5, cy + 9, cx + 3.5, cy + 9, fill=st["color"], width=1.6)
        if not stop_evt.is_set():
            root.after(50, _render)
        else:
            try:
                root.destroy()
            except Exception:  # noqa: BLE001
                pass

    _render()
    try:
        root.mainloop()
    finally:
        stop_evt.set()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JARVIS Floating Desktop Voice Orb")
    parser.add_argument("--ws-url", default="ws://127.0.0.1:8000/ws/dashboard")
    parser.add_argument("--http-url", default="http://127.0.0.1:8000")
    args = parser.parse_args(argv)
    ensure_default_chimes()
    run_tkinter_orb(ws_url=args.ws_url, http_base_url=args.http_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
