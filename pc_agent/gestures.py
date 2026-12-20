"""Milestone 19: Optional offline hand-gesture control using MediaPipe Tasks + OpenCV.

Strict privacy design:
- OFF by default; the webcam is NEVER opened until explicitly enabled by voice, tray, or dashboard.
- Releases the webcam immediately when disabled or during shutdown.
- Requires a gesture to be held steadily for 0.5s with a 1.5s cooldown timer before firing.
- Zero cloud API keys required (runs MediaPipe GestureRecognizer locally on CPU).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from shared.safety import ToolTier

logger = logging.getLogger(__name__)

DEFAULT_GESTURES_CONFIG_PATH = Path("gestures.json")

DEFAULT_GESTURE_MAPPINGS: dict[str, dict[str, str]] = {
    "Open_Palm": {
        "action": "pause_or_cancel_audio",
        "description": "Pause/mute audio or cancel Jarvis speech",
        "safety_level": "SAFE",
    },
    "Thumbs_Up": {
        "action": "confirm_pending",
        "description": "Confirm pending CONFIRM_REQUIRED popup",
        "safety_level": "SAFE",
    },
    "Thumbs_Down": {
        "action": "reject_pending",
        "description": "Reject pending CONFIRM_REQUIRED popup",
        "safety_level": "SAFE",
    },
    "Victory": {
        "action": "press_right_arrow",
        "description": "Press Right Arrow (next slide / next media track)",
        "safety_level": "SAFE",
    },
    "Closed_Fist": {
        "action": "press_space",
        "description": "Press Space (play/pause video or presentation)",
        "safety_level": "SAFE",
    },
}


@dataclass(frozen=True)
class GestureBinding:
    """Single MediaPipe gesture -> SAFE action mapping."""

    gesture: str
    action: str
    description: str
    safety_level: ToolTier = ToolTier.SAFE


@dataclass
class GestureConfig:
    """Editable configuration loaded from gestures.json."""

    model_path: str = "models/gesture_recognizer.task"
    camera_index: int = 0
    hold_seconds: float = 0.5
    cooldown_seconds: float = 1.5
    min_confidence: float = 0.65
    bindings: dict[str, GestureBinding] = field(default_factory=dict)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "model_path": self.model_path,
            "camera_index": self.camera_index,
            "hold_seconds": self.hold_seconds,
            "cooldown_seconds": self.cooldown_seconds,
            "min_confidence": self.min_confidence,
            "mappings": {
                g: {
                    "action": b.action,
                    "description": b.description,
                    "safety_level": b.safety_level.value,
                }
                for g, b in self.bindings.items()
            },
        }


def load_gesture_config(config_path: str | Path = DEFAULT_GESTURES_CONFIG_PATH) -> GestureConfig:
    """Load gesture mappings from gestures.json, enforcing SAFE-only actions."""
    path = Path(config_path)
    raw: dict[str, Any] = {}
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))

    raw_gestures = raw.get("gestures") or DEFAULT_GESTURE_MAPPINGS
    bindings: dict[str, GestureBinding] = {}
    for gesture_name, entry in raw_gestures.items():
        if not isinstance(entry, dict):
            continue
        tier_raw = str(entry.get("safety_level", "SAFE")).upper().strip()
        if tier_raw != ToolTier.SAFE.value:
            raise ValueError(
                f"Gesture '{gesture_name}' must be SAFE; got '{tier_raw}'. "
                "Gestures are never allowed to execute arbitrary CONFIRM_REQUIRED tools."
            )
        action = str(entry.get("action") or "").strip()
        if not action:
            continue
        bindings[str(gesture_name).strip()] = GestureBinding(
            gesture=str(gesture_name).strip(),
            action=action,
            description=str(entry.get("description") or action).strip(),
            safety_level=ToolTier.SAFE,
        )

    return GestureConfig(
        model_path=str(raw.get("model_path") or "models/gesture_recognizer.task"),
        camera_index=int(raw.get("camera_index", 0)),
        hold_seconds=max(0.1, float(raw.get("hold_seconds", 0.5))),
        cooldown_seconds=max(0.0, float(raw.get("cooldown_seconds", 1.5))),
        min_confidence=min(1.0, max(0.0, float(raw.get("min_confidence", 0.65)))),
        bindings=bindings,
    )


class GestureDebouncer:
    """Stateful hold + cooldown filter preventing accidental gesture triggers."""

    def __init__(
        self,
        *,
        hold_seconds: float = 0.5,
        cooldown_seconds: float = 1.5,
        min_confidence: float = 0.65,
        allowed_gestures: set[str] | frozenset[str] | None = None,
    ) -> None:
        self.hold_seconds = hold_seconds
        self.cooldown_seconds = cooldown_seconds
        self.min_confidence = min_confidence
        self.allowed_gestures = set(allowed_gestures) if allowed_gestures is not None else None

        self._candidate_gesture: str | None = None
        self._candidate_started_at: float | None = None
        self._last_triggered_at: float | None = None

    def reset(self) -> None:
        self._candidate_gesture = None
        self._candidate_started_at = None

    def update(
        self,
        gesture_name: str | None,
        confidence: float = 1.0,
        *,
        timestamp: float | None = None,
    ) -> str | None:
        """Feed one recognition frame; return gesture_name ONLY when hold + cooldown pass."""
        now = time.monotonic() if timestamp is None else float(timestamp)

        # Enforce cooldown window after any trigger
        if self._last_triggered_at is not None and (now - self._last_triggered_at) < self.cooldown_seconds:
            self.reset()
            return None

        cleaned = (gesture_name or "").strip()
        if (
            not cleaned
            or cleaned.lower() == "none"
            or confidence < self.min_confidence
            or (self.allowed_gestures is not None and cleaned not in self.allowed_gestures)
        ):
            self.reset()
            return None

        if self._candidate_gesture != cleaned:
            self._candidate_gesture = cleaned
            self._candidate_started_at = now
            return None

        assert self._candidate_started_at is not None
        if (now - self._candidate_started_at) >= self.hold_seconds:
            self._last_triggered_at = now
            self.reset()
            return cleaned
        return None


def extract_top_gesture(result: Any) -> tuple[str | None, float]:
    """Extract (category_name, score) from a MediaPipe GestureRecognizerResult."""
    gestures_attr = getattr(result, "gestures", None)
    if not gestures_attr:
        return None, 0.0
    first_hand = gestures_attr[0]
    if not first_hand:
        return None, 0.0
    top = first_hand[0]
    name = getattr(top, "category_name", None)
    score = float(getattr(top, "score", 0.0) or 0.0)
    return (str(name) if name else None), score


def _default_key_press(key_name: str) -> dict[str, Any]:
    """Press a keyboard key via PyAutoGUI (fails honestly if unavailable)."""
    try:
        import pyautogui
    except ImportError as exc:
        return {
            "ok": False,
            "error": f"PyAutoGUI is not installed for key '{key_name}': {exc}",
        }
    try:
        pyautogui.press(key_name)
        return {"ok": True, "key": key_name}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Failed to press '{key_name}': {exc}"}


def _default_pause_or_cancel_audio() -> dict[str, Any]:
    """Send system mute/play-pause media key via PyAutoGUI if available."""
    try:
        import pyautogui
    except ImportError as exc:
        return {
            "ok": False,
            "error": f"PyAutoGUI is not installed for audio pause/mute: {exc}",
        }
    try:
        pyautogui.press("volumemute")
        return {"ok": True, "action": "volumemute"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Failed to mute audio: {exc}"}


class GestureController:
    """Privacy-first local webcam gesture controller (strictly OFF by default)."""

    def __init__(
        self,
        *,
        config: GestureConfig | None = None,
        config_path: str | Path = DEFAULT_GESTURES_CONFIG_PATH,
        on_pause_or_cancel_audio: Callable[[], dict[str, Any] | Any] | None = None,
        on_confirm_pending: Callable[[], dict[str, Any] | Any] | None = None,
        on_reject_pending: Callable[[], dict[str, Any] | Any] | None = None,
        on_key_press: Callable[[str], dict[str, Any] | Any] | None = None,
        on_state_change: Callable[[bool, str], Any] | None = None,
        capture_factory: Callable[[int], Any] | None = None,
        recognizer_factory: Callable[[GestureConfig, Callable[[Any, Any, int], None]], Any] | None = None,
    ) -> None:
        self.config = config or load_gesture_config(config_path)
        self.debouncer = GestureDebouncer(
            hold_seconds=self.config.hold_seconds,
            cooldown_seconds=self.config.cooldown_seconds,
            min_confidence=self.config.min_confidence,
            allowed_gestures=frozenset(self.config.bindings.keys()),
        )
        self._on_pause_or_cancel_audio = on_pause_or_cancel_audio or _default_pause_or_cancel_audio
        self._on_confirm_pending = on_confirm_pending
        self._on_reject_pending = on_reject_pending
        self._on_key_press = on_key_press or _default_key_press
        self._on_state_change = on_state_change
        self._capture_factory = capture_factory
        self._recognizer_factory = recognizer_factory

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._cap: Any | None = None
        self._recognizer: Any | None = None

        # Privacy default: strictly OFF until explicitly enabled
        self.enabled: bool = False
        self.camera_active: bool = False
        self.last_gesture: str | None = None
        self.last_action: str | None = None
        self.last_error: str | None = None
        self.trigger_history: list[dict[str, Any]] = []

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "camera_active": self.camera_active,
            "last_gesture": self.last_gesture,
            "last_action": self.last_action,
            "error": self.last_error,
            **self.config.to_public_dict(),
        }

    def execute_action(self, gesture_name: str) -> dict[str, Any]:
        """Execute the SAFE action mapped to gesture_name."""
        binding = self.config.bindings.get(gesture_name)
        if binding is None:
            return {"ok": False, "gesture": gesture_name, "error": f"Unmapped gesture '{gesture_name}'."}
        if binding.safety_level != ToolTier.SAFE:
            return {
                "ok": False,
                "gesture": gesture_name,
                "error": "Blocked: gesture bindings must be SAFE.",
            }

        action = binding.action
        try:
            if action == "pause_or_cancel_audio":
                res = self._on_pause_or_cancel_audio()
            elif action == "confirm_pending":
                if self._on_confirm_pending is None:
                    res = {"ok": False, "error": "No pending confirmation handler wired."}
                else:
                    res = self._on_confirm_pending()
            elif action == "reject_pending":
                if self._on_reject_pending is None:
                    res = {"ok": False, "error": "No pending confirmation handler wired."}
                else:
                    res = self._on_reject_pending()
            elif action == "press_right_arrow":
                res = self._on_key_press("right")
            elif action == "press_space":
                res = self._on_key_press("space")
            else:
                res = {"ok": False, "error": f"Unknown gesture action '{action}'."}
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}

        if isinstance(res, dict):
            ok = bool(res.get("ok", True))
            err = res.get("error")
        else:
            ok = bool(res)
            err = None

        record = {
            "gesture": gesture_name,
            "action": action,
            "ok": ok,
            "result": res,
            "error": err,
            "timestamp": time.time(),
        }
        self.last_gesture = gesture_name
        self.last_action = action
        self.last_error = str(err) if err else None
        self.trigger_history.append(record)
        if len(self.trigger_history) > 50:
            self.trigger_history = self.trigger_history[-50:]
        return record

    def handle_recognition_result(
        self,
        result: Any,
        *,
        timestamp: float | None = None,
    ) -> dict[str, Any] | None:
        """Process a single MediaPipe GestureRecognizerResult; trigger action if debouncer fires."""
        gesture_name, score = extract_top_gesture(result)
        triggered = self.debouncer.update(gesture_name, score, timestamp=timestamp)
        if triggered is None:
            return None
        logger.info("Gesture triggered: %s (score=%.2f)", triggered, score)
        return self.execute_action(triggered)

    def _create_default_recognizer(
        self,
        cfg: GestureConfig,
        result_callback: Callable[[Any, Any, int], None],
    ) -> Any:
        model_file = Path(cfg.model_path)
        if not model_file.is_file():
            raise FileNotFoundError(
                f"MediaPipe model not found at '{model_file}'. "
                "Download gesture_recognizer.task and place it in models/."
            )
        import mediapipe as mp  # lazy import so Brain runs without mediapipe installed

        BaseOptions = mp.tasks.BaseOptions
        GestureRecognizer = mp.tasks.vision.GestureRecognizer
        GestureRecognizerOptions = mp.tasks.vision.GestureRecognizerOptions
        VisionRunningMode = mp.tasks.vision.RunningMode

        options = GestureRecognizerOptions(
            base_options=BaseOptions(
                model_asset_path=str(model_file),
                delegate=BaseOptions.Delegate.CPU,
            ),
            running_mode=VisionRunningMode.LIVE_STREAM,
            num_hands=1,
            result_callback=result_callback,
        )
        return GestureRecognizer.create_from_options(options)

    def _notify_state(self, active: bool, detail: str = "") -> None:
        if self._on_state_change is not None:
            try:
                self._on_state_change(active, detail)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Gesture state callback error: %s", exc)

    def start(self) -> dict[str, Any]:
        """Explicitly turn Gesture Mode ON and open the local webcam."""
        with self._lock:
            if self.enabled and self.camera_active:
                return {"ok": True, **self.status()}

            self.last_error = None
            self.debouncer.reset()

            def _on_live_result(result: Any, _output_image: Any, timestamp_ms: int) -> None:
                self.handle_recognition_result(result, timestamp=timestamp_ms / 1000.0)

            try:
                rec_factory = self._recognizer_factory or self._create_default_recognizer
                self._recognizer = rec_factory(self.config, _on_live_result)

                if self._capture_factory is not None:
                    cap = self._capture_factory(self.config.camera_index)
                else:
                    import cv2  # lazy import so privacy default never touches webcam

                    cap = cv2.VideoCapture(self.config.camera_index)

                if cap is None or not cap.isOpened():
                    if cap is not None:
                        try:
                            cap.release()
                        except Exception:  # noqa: BLE001
                            pass
                    raise RuntimeError(f"Could not open webcam index {self.config.camera_index}.")

                self._cap = cap
                self._stop_event.clear()
                self.enabled = True
                self.camera_active = True
                self._thread = threading.Thread(
                    target=self._capture_loop,
                    name="jarvis-gesture-webcam",
                    daemon=True,
                )
                self._thread.start()
            except Exception as exc:  # noqa: BLE001
                self._cleanup_resources_locked()
                self.enabled = False
                self.camera_active = False
                self.last_error = str(exc)
                self._notify_state(False, self.last_error)
                return {"ok": False, **self.status()}

        self._notify_state(True, "Webcam active")
        logger.info("Gesture Mode enabled — webcam active (index=%d).", self.config.camera_index)
        return {"ok": True, **self.status()}

    def _capture_loop(self) -> None:
        mp_module = None
        cv2_module = None
        try:
            import cv2 as _cv2
            import mediapipe as _mp

            cv2_module = _cv2
            mp_module = _mp
        except ImportError:
            # Allow mocked test loops where capture_factory/recognizer_factory don't require cv2/mp
            pass

        while not self._stop_event.is_set():
            with self._lock:
                cap = self._cap
                recognizer = self._recognizer
            if cap is None or recognizer is None:
                break

            ret, frame = cap.read()
            if not ret:
                time.sleep(0.03)
                continue

            ts_ms = int(time.monotonic() * 1000)
            try:
                if cv2_module is not None and mp_module is not None and hasattr(recognizer, "recognize_async"):
                    rgb = cv2_module.cvtColor(frame, cv2_module.COLOR_BGR2RGB)
                    mp_image = mp_module.Image(image_format=mp_module.ImageFormat.SRGB, data=rgb)
                    recognizer.recognize_async(mp_image, ts_ms)
                elif hasattr(recognizer, "recognize_for_video"):
                    recognizer.recognize_for_video(frame, ts_ms)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                logger.warning("Gesture frame processing error: %s", exc)
            time.sleep(0.03)

    def _cleanup_resources_locked(self) -> None:
        cap = self._cap
        self._cap = None
        if cap is not None:
            try:
                cap.release()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Webcam release error: %s", exc)

        recognizer = self._recognizer
        self._recognizer = None
        if recognizer is not None and hasattr(recognizer, "close"):
            try:
                recognizer.close()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Gesture recognizer close error: %s", exc)

    def stop(self, timeout: float = 2.0) -> dict[str, Any]:
        """Turn Gesture Mode OFF and release the webcam immediately."""
        self._stop_event.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

        with self._lock:
            self._cleanup_resources_locked()
            self.enabled = False
            self.camera_active = False
            self.debouncer.reset()

        self._notify_state(False, "Gesture mode off")
        logger.info("Gesture Mode disabled — webcam released.")
        return {"ok": True, **self.status()}

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        return self.start() if enabled else self.stop()

    def toggle(self) -> dict[str, Any]:
        return self.stop() if self.enabled else self.start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JARVIS Offline Hand-Gesture Controller (MediaPipe Tasks)")
    parser.add_argument("--config", default=str(DEFAULT_GESTURES_CONFIG_PATH), help="Path to gestures.json")
    parser.add_argument("--test", action="store_true", help="Enable webcam gesture mode and log detections until Ctrl+C")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ctrl = GestureController(
        config_path=args.config,
        on_confirm_pending=lambda: (logger.info("ACTION: confirm_pending"), {"ok": True})[1],
        on_reject_pending=lambda: (logger.info("ACTION: reject_pending"), {"ok": True})[1],
    )
    if not args.test:
        print(json.dumps(ctrl.status(), indent=2))
        return 0

    res = ctrl.start()
    if not res["ok"]:
        print(f"Failed to start Gesture Mode: {res.get('error')}", file=sys.stderr)
        return 1

    print("Gesture Mode ON (webcam active). Hold a gesture for 0.5s. Press Ctrl+C to stop and release camera.")
    try:
        while ctrl.enabled:
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        ctrl.stop()
        print("Gesture Mode OFF — webcam released.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
