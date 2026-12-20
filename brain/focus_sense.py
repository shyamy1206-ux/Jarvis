"""Milestone 44: Optional Biometric Focus & Fatigue Adapter (BrainFlow + MQTT HR).

DISCLAIMER: Strictly a study-habit and comfort helper, NOT a medical or health
diagnostic tool.

Privacy by design:
- Raw EEG waveforms and raw pulse samples live ONLY in short-lived bounded RAM
  buffers and are cleared on stop().
- This module never imports sqlite3, never writes raw biometric history to disk,
  and never exposes raw or personal biometric data to "team" scope.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import math
import os
import random
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from brain.config import Settings, get_settings

logger = logging.getLogger(__name__)

NON_MEDICAL_DISCLAIMER = (
    "Strictly a study-habit and comfort helper, NOT a medical or health diagnostic tool."
)

FocusSource = Literal["brainflow", "mqtt_hr"]

ALPHA_BAND_HZ = (8.0, 13.0)
BETA_BAND_HZ = (13.0, 30.0)
THETA_BAND_HZ = (4.0, 8.0)

DEFAULT_FOCUS_RULES: dict[str, dict[str, Any]] = {
    "deep_focus_auto_shield": {
        "enabled": False,
        "description": (
            "When focus_score stays above 75 for 5+ minutes, automatically set "
            "Milestone 33 Notification Shield to quiet batch mode so nothing breaks "
            "your concentration."
        ),
        "focus_threshold": 75.0,
        "min_sustained_seconds": 300,
        "restore_below_threshold": 70.0,
        "restore_grace_seconds": 60,
    },
    "study_fatigue_nudge": {
        "enabled": False,
        "description": (
            "When sustained fatigue is detected after 45+ minutes of continuous desk "
            "presence (Milestone 38), send one gentle, non-intrusive Dashboard/voice "
            "nudge suggesting a 5-minute stretch or water break (max once per hour)."
        ),
        "min_desk_presence_seconds": 2700,
        "min_fatigue_sustained_seconds": 120,
        "cooldown_seconds": 3600,
        "fatigue_focus_threshold": 38.0,
        "nudge_message": (
            "You have been studying steadily for a while and seem tired. "
            "Maybe take a gentle 5-minute stretch or water break."
        ),
    },
}

_ALLOWED_RULE_KEYS: dict[str, set[str]] = {
    name: set(cfg.keys()) for name, cfg in DEFAULT_FOCUS_RULES.items()
}

# Canonical board aliases (includes BrainFlow Muse S Athena spelling variations)
_BOARD_ALIASES: dict[str, tuple[str, ...]] = {
    "SYNTHETIC_BOARD": ("SYNTHETIC_BOARD",),
    "MUSE_S_ANTHENA_BOARD": ("MUSE_S_ANTHENA_BOARD", "MUSE_S_ATHENA_BOARD"),
    "MUSE_S_ATHENA_BOARD": ("MUSE_S_ATHENA_BOARD", "MUSE_S_ANTHENA_BOARD"),
    "MUSE_S_BOARD": ("MUSE_S_BOARD",),
    "MUSE_2_BOARD": ("MUSE_2_BOARD",),
    "MUSE_BOARD": ("MUSE_BOARD",),
    "CYTON_BOARD": ("CYTON_BOARD",),
    "CYTON_DAISY_BOARD": ("CYTON_DAISY_BOARD",),
    "GANGLION_BOARD": ("GANGLION_BOARD",),
}

_DEFAULT_BOARD_IDS_FALLBACK: dict[str, int] = {
    "SYNTHETIC_BOARD": -1,
    "GANGLION_BOARD": 1,
    "CYTON_BOARD": 0,
    "CYTON_DAISY_BOARD": 2,
    "MUSE_2_BOARD": 22,
    "MUSE_S_BOARD": 38,
    "MUSE_S_ANTHENA_BOARD": 62,
    "MUSE_S_ATHENA_BOARD": 62,
}


def _try_import_brainflow() -> dict[str, Any] | None:
    """Lazily import brainflow symbols if installed."""
    try:
        from brainflow.board_shim import BoardIds, BoardShim, BrainFlowInputParams
        from brainflow.data_filter import DataFilter, DetrendOperations, WindowOperations
    except ImportError:
        return None
    return {
        "BoardIds": BoardIds,
        "BoardShim": BoardShim,
        "BrainFlowInputParams": BrainFlowInputParams,
        "DataFilter": DataFilter,
        "DetrendOperations": DetrendOperations,
        "WindowOperations": WindowOperations,
    }


def is_brainflow_installed() -> bool:
    """Return True when the optional brainflow package is importable."""
    return _try_import_brainflow() is not None


def resolve_board_id(
    board_spec: str | int,
    board_ids_cls: Any | None = None,
) -> tuple[str, int]:
    """Resolve a BrainFlow board name or numeric ID into (canonical_name, board_id).

    Supports SYNTHETIC_BOARD (default), Muse (including MUSE_S_ANTHENA_BOARD),
    and OpenBCI boards.
    """
    if isinstance(board_spec, int):
        return (f"BOARD_{board_spec}", int(board_spec))

    raw = str(board_spec or "SYNTHETIC_BOARD").strip()
    if not raw:
        raw = "SYNTHETIC_BOARD"

    try:
        numeric = int(raw)
        return (f"BOARD_{numeric}", numeric)
    except ValueError:
        pass

    norm = raw.upper()
    if norm.startswith("BOARDIDS."):
        norm = norm.split(".", 1)[1]

    candidates = _BOARD_ALIASES.get(norm, (norm,))
    if board_ids_cls is not None:
        for attr in candidates:
            if hasattr(board_ids_cls, attr):
                member = getattr(board_ids_cls, attr)
                value = member.value if hasattr(member, "value") else int(member)
                return (attr, int(value))

    for attr in candidates:
        if attr in _DEFAULT_BOARD_IDS_FALLBACK:
            return (attr, _DEFAULT_BOARD_IDS_FALLBACK[attr])

    raise ValueError(
        f"Unsupported BrainFlow board '{board_spec}'. Use SYNTHETIC_BOARD, "
        "MUSE_S_ANTHENA_BOARD, MUSE_S_BOARD, MUSE_2_BOARD, CYTON_BOARD, or GANGLION_BOARD."
    )


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    if not math.isfinite(value):
        return low
    return max(low, min(high, value))


def _sanitize_signal(samples: Any, *, max_abs: float = 1e6) -> list[float]:
    """Convert an arbitrary channel sequence to finite floats and clip extreme spikes."""
    if samples is None:
        return []
    cleaned: list[float] = []
    for item in samples:
        try:
            val = float(item)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(val):
            continue
        if val > max_abs:
            val = max_abs
        elif val < -max_abs:
            val = -max_abs
        cleaned.append(val)
    if len(cleaned) < 2:
        return cleaned
    # Robust mean-centering (detrend DC offset)
    mean_val = sum(cleaned) / len(cleaned)
    return [v - mean_val for v in cleaned]


def _pure_python_band_power(
    samples: list[float],
    sampling_rate: float,
    low_hz: float,
    high_hz: float,
) -> float:
    """Zero-dependency Hann-windowed DFT band-power estimate used only if BrainFlow is absent."""
    n = len(samples)
    if n < 16 or sampling_rate <= 0:
        return 0.0
    # Cap window length so evaluation stays fast on laptop CPUs
    if n > 512:
        samples = samples[-512:]
        n = len(samples)
    # Apply Hann window
    if n > 1:
        window = [0.5 * (1.0 - math.cos(2.0 * math.pi * i / (n - 1))) for i in range(n)]
    else:
        window = [1.0]
    win_norm = sum(w * w for w in window) or 1.0
    windowed = [samples[i] * window[i] for i in range(n)]

    k_start = max(1, int(math.floor(low_hz * n / sampling_rate)))
    k_end = min(n // 2, int(math.ceil(high_hz * n / sampling_rate)))
    if k_end < k_start:
        return 0.0

    power = 0.0
    two_pi_over_n = 2.0 * math.pi / n
    for k in range(k_start, k_end + 1):
        # Goertzel algorithm for bin k
        omega = two_pi_over_n * k
        coeff = 2.0 * math.cos(omega)
        s0 = 0.0
        s1 = 0.0
        s2 = 0.0
        for x in windowed:
            s0 = x + coeff * s1 - s2
            s2 = s1
            s1 = s0
        mag_sq = s1 * s1 + s2 * s2 - coeff * s1 * s2
        if mag_sq > 0.0 and math.isfinite(mag_sq):
            power += mag_sq / (win_norm * n)
    return max(0.0, power)


def _compute_channel_band_powers(
    channel: list[float],
    sampling_rate: float,
    *,
    data_filter_cls: Any | None = None,
    window_ops: Any | None = None,
    detrend_ops: Any | None = None,
) -> tuple[float, float, float]:
    """Return (theta, alpha, beta) band powers for a single cleaned EEG channel."""
    n = len(channel)
    if n < 16 or sampling_rate <= 0:
        return (0.0, 0.0, 0.0)

    variance = sum(x * x for x in channel) / n
    if variance <= 1e-12:
        return (0.0, 0.0, 0.0)

    # Prefer BrainFlow DataFilter.get_psd_welch + DataFilter.get_band_power when available
    if data_filter_cls is not None:
        try:
            # Nearest power of two <= n (minimum 16)
            nfft = 16
            while (nfft * 2) <= min(n, 256):
                nfft *= 2
            overlap = nfft // 2
            # Work on a mutable copy (numpy array if available, else list)
            arr: Any = list(channel)
            try:
                import numpy as np  # type: ignore[import-not-found]

                arr = np.asarray(channel, dtype=np.float64)
            except ImportError:
                pass

            if detrend_ops is not None and hasattr(data_filter_cls, "detrend"):
                detrend_kind = getattr(detrend_ops, "LINEAR", getattr(detrend_ops, "CONSTANT", 1))
                data_filter_cls.detrend(arr, detrend_kind)

            win_kind = (
                getattr(window_ops, "HANNING", getattr(window_ops, "BLACKMAN_HARRIS", 1))
                if window_ops is not None
                else 1
            )
            psd = data_filter_cls.get_psd_welch(arr, nfft, overlap, int(sampling_rate), win_kind)
            theta = float(data_filter_cls.get_band_power(psd, THETA_BAND_HZ[0], THETA_BAND_HZ[1]))
            alpha = float(data_filter_cls.get_band_power(psd, ALPHA_BAND_HZ[0], ALPHA_BAND_HZ[1]))
            beta = float(data_filter_cls.get_band_power(psd, BETA_BAND_HZ[0], BETA_BAND_HZ[1]))
            if all(math.isfinite(v) and v >= 0.0 for v in (theta, alpha, beta)):
                return (theta, alpha, beta)
        except Exception as exc:  # noqa: BLE001
            logger.debug("BrainFlow DataFilter band power fallback due to noisy/invalid signal: %s", exc)

    # Safe pure-Python fallback
    theta = _pure_python_band_power(channel, sampling_rate, *THETA_BAND_HZ)
    alpha = _pure_python_band_power(channel, sampling_rate, *ALPHA_BAND_HZ)
    beta = _pure_python_band_power(channel, sampling_rate, *BETA_BAND_HZ)
    return (theta, alpha, beta)


def score_from_band_powers(theta: float, alpha: float, beta: float) -> tuple[float, bool]:
    """Compute instantaneous 0-100 focus score and fatigue hint from EEG band powers.

    Uses standard beta/alpha engagement ratio mapped smoothly via a logistic curve,
    and flags fatigue when (theta + alpha) dominates beta strongly.
    """
    t = max(0.0, theta if math.isfinite(theta) else 0.0)
    a = max(0.0, alpha if math.isfinite(alpha) else 0.0)
    b = max(0.0, beta if math.isfinite(beta) else 0.0)
    total = t + a + b
    if total <= 1e-12:
        return (50.0, False)

    eps = 1e-9
    engagement = b / (a + eps)
    # Log-ratio centered near 0.7 beta/alpha -> score ~50; high beta/alpha -> 80-95; low -> 15-35
    log_eng = math.log(max(engagement, 1e-6) / 0.7)
    raw_score = 100.0 / (1.0 + math.exp(-1.6 * log_eng))
    score = _clamp(round(raw_score, 2))

    # Fatigue index: elevated slow-wave (theta + alpha) relative to beta
    fatigue_ratio = (t + a) / (b + eps)
    fatigue_hint = fatigue_ratio >= 2.6 or score < 38.0
    return (score, fatigue_hint)


def _extract_hr_bpm(payload: str | bytes | int | float | dict[str, Any]) -> float | None:
    """Parse heart rate BPM (30..220) from plain numeric or JSON MQTT payloads."""
    raw_val: Any = None
    if isinstance(payload, dict):
        data = payload
    elif isinstance(payload, (int, float)):
        raw_val = payload
        data = None
    else:
        raw_str = (
            payload.decode("utf-8", errors="replace").strip()
            if isinstance(payload, (bytes, bytearray))
            else str(payload).strip()
        )
        if not raw_str:
            return None
        try:
            raw_val = float(raw_str)
            data = None
        except ValueError:
            try:
                parsed = json.loads(raw_str)
            except ValueError:
                return None
            if isinstance(parsed, (int, float)):
                raw_val = parsed
                data = None
            elif isinstance(parsed, dict):
                data = parsed
            else:
                return None

    if data is not None:
        for key in ("hr", "bpm", "heart_rate", "pulse", "value"):
            if key in data:
                raw_val = data[key]
                break

    if raw_val is None or isinstance(raw_val, bool):
        return None
    try:
        bpm = float(raw_val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(bpm) or bpm < 30.0 or bpm > 220.0:
        return None
    return bpm


def load_focus_rules(path: str | Path = "focus_rules.json") -> dict[str, dict[str, Any]]:
    """Load user-editable focus rules merged onto safe opt-in (all OFF) defaults."""
    rules = copy.deepcopy(DEFAULT_FOCUS_RULES)
    file_path = Path(path)
    if not file_path.is_file():
        return rules
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Failed to parse %s, using safe OFF defaults: %s", file_path, exc)
        return rules

    source = raw.get("rules", raw) if isinstance(raw, dict) else {}
    if not isinstance(source, dict):
        return rules

    for name, defaults in rules.items():
        incoming = source.get(name)
        if not isinstance(incoming, dict):
            continue
        for key, value in incoming.items():
            if key in _ALLOWED_RULE_KEYS[name]:
                defaults[key] = value
    return rules


def save_focus_rules(path: str | Path, rules: dict[str, dict[str, Any]]) -> None:
    """Persist user-editable focus rules atomically (never saves biometric samples)."""
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "disclaimer": NON_MEDICAL_DISCLAIMER,
        "privacy": {
            "raw_in_ram_only": True,
            "store_biometric_history": False,
            "share_with_team_scope": False,
            "raw_window_seconds": 30,
        },
        "rules": rules,
    }
    serialized = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        dir=str(file_path.parent),
        prefix=".focus_rules_",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
        os.replace(tmp_name, file_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _invoke_callback(cb: Callable[..., Any] | None, *args: Any, **kwargs: Any) -> Any:
    """Invoke a sync or async callback safely without crashing the biosensor loop."""
    if cb is None:
        return None
    try:
        result = cb(*args, **kwargs)
        if asyncio.iscoroutine(result):
            try:
                asyncio.get_running_loop().create_task(result)
            except RuntimeError:
                result.close()
            return None
        return result
    except Exception as exc:  # noqa: BLE001
        logger.warning("FocusSense callback failed: %s", exc)
        return None


@dataclass
class FocusSnapshot:
    """Derived non-raw biometric focus snapshot kept in memory only."""

    focus_score: float = 50.0
    fatigue_flag: bool = False
    alpha_beta_ratio: float = 0.0
    hr_bpm: float | None = None
    updated_at: float = 0.0
    sample_quality: Literal["ok", "noisy", "empty", "mock"] = "empty"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "focus_score": round(float(self.focus_score), 1),
            "fatigue_flag": bool(self.fatigue_flag),
            "alpha_beta_ratio": round(float(self.alpha_beta_ratio), 3),
            "hr_bpm": round(float(self.hr_bpm), 1) if self.hr_bpm is not None else None,
            "updated_at": self.updated_at,
            "sample_quality": self.sample_quality,
        }


class FocusSenseEngine:
    """Optional biometric Focus & Fatigue Adapter (BrainFlow EEG or MQTT MAX30102 HR).

    Raw waveforms are held strictly in short-lived bounded RAM buffers and are never
    persisted to SQLite, files, or shared with the `"team"` scope.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        rules_path: str | Path | None = None,
        notification_engine: Any | None = None,
        desk_presence_seconds_fn: Callable[[], float] | None = None,
        on_set_quiet_batch: Callable[[bool, str], Any] | None = None,
        on_fatigue_nudge: Callable[[dict[str, Any]], Any] | None = None,
        on_state_change: Callable[[dict[str, Any]], Any] | None = None,
        clock: Callable[[], float] | None = None,
        brainflow_module: dict[str, Any] | None = None,
        board_shim_cls: Any | None = None,
        input_params_cls: Any | None = None,
        board_ids_cls: Any | None = None,
        data_filter_cls: Any | None = None,
        window_ops: Any | None = None,
        detrend_ops: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.rules_path = Path(rules_path or self.settings.focus_rules_path)
        self.source: FocusSource = (
            "mqtt_hr"
            if str(self.settings.focus_source or "brainflow").strip().lower() in {"mqtt_hr", "hr", "pulse"}
            else "brainflow"
        )
        self.board_spec = str(self.settings.focus_board_id or "SYNTHETIC_BOARD").strip()
        self.ble_mac_address = str(self.settings.focus_ble_mac_address or "").strip()
        self.serial_port = str(self.settings.focus_serial_port or "").strip()
        self.hr_mqtt_topic = str(self.settings.focus_hr_mqtt_topic or "project/wearable/hr").strip()
        self.sample_interval_seconds = float(self.settings.focus_sample_interval_seconds or 10.0)
        self.ema_alpha = max(0.05, min(1.0, float(self.settings.focus_ema_alpha or 0.3)))
        self.raw_buffer_seconds = max(5, int(self.settings.focus_raw_buffer_seconds or 30))

        self._notification_engine = notification_engine
        self._desk_presence_seconds_fn = desk_presence_seconds_fn
        self._on_set_quiet_batch = on_set_quiet_batch
        self._on_fatigue_nudge = on_fatigue_nudge
        self._on_state_change = on_state_change
        self._clock = clock or time.time

        bf = brainflow_module if brainflow_module is not None else _try_import_brainflow()
        self._board_ids = board_ids_cls or (bf.get("BoardIds") if bf else None)
        self._board_shim_cls = board_shim_cls or (bf.get("BoardShim") if bf else None)
        self._input_params_cls = input_params_cls or (bf.get("BrainFlowInputParams") if bf else None)
        self._data_filter_cls = data_filter_cls or (bf.get("DataFilter") if bf else None)
        self._window_ops = window_ops or (bf.get("WindowOperations") if bf else None)
        self._detrend_ops = detrend_ops or (bf.get("DetrendOperations") if bf else None)

        self.canonical_board_name, self.board_id = resolve_board_id(
            self.board_spec, self._board_ids
        )
        self._lock = threading.RLock()
        self.rules: dict[str, dict[str, Any]] = load_focus_rules(self.rules_path)
        self.enabled: bool = bool(self.settings.focus_sense_enabled)
        self.running: bool = False
        self.backend: str = (
            "mqtt_hr"
            if self.source == "mqtt_hr"
            else ("brainflow" if self._board_shim_cls is not None else "pure_python_fallback")
        )

        # Short-lived RAM-ONLY raw buffers (never persisted to disk or DB)
        self._raw_eeg_buffer: deque[list[list[float]]] = deque(maxlen=3)
        self._raw_hr_buffer: deque[tuple[float, float]] = deque(maxlen=120)
        self._hr_baseline_bpm: float | None = None

        # Derived state
        self.snapshot = FocusSnapshot()
        self._has_score: bool = False
        self.deep_focus_shield_active: bool = False
        self._high_focus_since: float | None = None
        self._low_focus_since: float | None = None
        self._fatigue_since: float | None = None
        self._last_nudge_at: float | None = None

        # Local fallback desk presence tracking if Milestone 38 callback not supplied
        self._desk_occupied_since: float | None = None
        self._desk_occupied: bool = False

        # BrainFlow live board session
        self._board: Any | None = None
        self._eeg_channels: list[int] = []
        self._sampling_rate: float = 250.0
        self._synthetic_phase: float = 0.0

        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    # ---------------- Lifecycle & BrainFlow session ----------------

    def _build_input_params(self) -> Any:
        if self._input_params_cls is None:
            return None
        params = self._input_params_cls()
        if self.ble_mac_address and hasattr(params, "mac_address"):
            params.mac_address = self.ble_mac_address
        if self.serial_port and hasattr(params, "serial_port"):
            params.serial_port = self.serial_port
        return params

    def open_board(self) -> bool:
        """Prepare and start a BrainFlow stream (no-op for MQTT HR mode)."""
        if self.source != "brainflow":
            return False
        if self._board is not None:
            return True

        if self._board_shim_cls is None:
            if self.canonical_board_name != "SYNTHETIC_BOARD":
                raise RuntimeError(
                    f"brainflow is required for hardware board '{self.canonical_board_name}'. "
                    "Install with: pip install brainflow"
                )
            self.backend = "pure_python_fallback"
            self._sampling_rate = 250.0
            return True

        params = self._build_input_params()
        board = self._board_shim_cls(self.board_id, params)
        board.prepare_session()
        board.start_stream()
        self._board = board
        self.backend = "brainflow"

        try:
            self._eeg_channels = list(self._board_shim_cls.get_eeg_channels(self.board_id))
        except Exception:  # noqa: BLE001
            self._eeg_channels = [1, 2, 3, 4]
        try:
            sr = float(self._board_shim_cls.get_sampling_rate(self.board_id))
            self._sampling_rate = sr if sr > 0 else 250.0
        except Exception:  # noqa: BLE001
            self._sampling_rate = 250.0
        return True

    def close_board(self) -> None:
        """Stop and release BrainFlow stream cleanly."""
        if self._board is not None:
            try:
                self._board.stop_stream()
            except Exception as exc:  # noqa: BLE001
                logger.debug("BrainFlow stop_stream warning: %s", exc)
            try:
                self._board.release_session()
            except Exception as exc:  # noqa: BLE001
                logger.debug("BrainFlow release_session warning: %s", exc)
            self._board = None

    def clear_raw_buffers(self) -> None:
        """Immediately purge all short-lived raw biometric waveforms from RAM."""
        with self._lock:
            self._raw_eeg_buffer.clear()
            self._raw_hr_buffer.clear()

    async def start(self) -> None:
        """Start the optional 10-second focus evaluation background task."""
        if not self.enabled or self._task is not None:
            return
        if self.source == "brainflow":
            self.open_board()
        self.running = True
        self._stop_event.clear()
        self._task = asyncio.create_task(self._poll_loop(), name="jarvis-focus-sense")

    async def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001
                logger.warning("FocusSense tick error (continuing safely): %s", exc)
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.sample_interval_seconds,
                )
            except asyncio.TimeoutError:
                continue

    async def stop(self) -> None:
        """Stop polling, release hardware, restore notification shield, and purge RAM buffers."""
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self.running = False
        self.close_board()
        self.clear_raw_buffers()
        self._restore_shield(reason="focus_sense_stopped")

    # ---------------- Rules & Opt-in Controls ----------------

    def get_rules(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self.rules)

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        """Enable or disable the adapter cleanly (restoring shield when disabled)."""
        with self._lock:
            self.enabled = bool(enabled)
            if not self.enabled:
                self.clear_raw_buffers()
                self._high_focus_since = None
                self._low_focus_since = None
                self._fatigue_since = None
                self._restore_shield(reason="focus_sense_disabled")
        _invoke_callback(self._on_state_change, self.status())
        return self.status()

    def update_rule(self, rule_name: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Update and persist an opt-in automation rule toggle/threshold."""
        key = (rule_name or "").strip().lower()
        with self._lock:
            if key not in self.rules:
                raise KeyError(
                    f"Unknown focus rule '{rule_name}'. Valid rules: {', '.join(sorted(self.rules))}."
                )
            if not isinstance(patch, dict):
                raise ValueError("Rule update payload must be a JSON object.")

            rule = self.rules[key]
            defaults = DEFAULT_FOCUS_RULES[key]
            for field_name, val in patch.items():
                if field_name not in _ALLOWED_RULE_KEYS[key] or field_name == "description":
                    continue
                if isinstance(defaults[field_name], bool):
                    rule[field_name] = bool(val)
                elif isinstance(defaults[field_name], float):
                    parsed_f = float(val)
                    if not math.isfinite(parsed_f) or parsed_f < 0:
                        raise ValueError(f"Field '{field_name}' must be a finite number >= 0.")
                    rule[field_name] = parsed_f
                elif isinstance(defaults[field_name], int):
                    parsed_i = int(val)
                    if parsed_i < 0:
                        raise ValueError(f"Field '{field_name}' must be >= 0.")
                    rule[field_name] = parsed_i
                else:
                    rule[field_name] = str(val).strip()

            save_focus_rules(self.rules_path, self.rules)

            if key == "deep_focus_auto_shield" and not rule.get("enabled", False):
                self._high_focus_since = None
                self._low_focus_since = None
                self._restore_shield(reason="deep_focus_rule_disabled")
            elif key == "study_fatigue_nudge" and not rule.get("enabled", False):
                self._fatigue_since = None

        _invoke_callback(self._on_state_change, self.status())
        return copy.deepcopy(rule)

    # ---------------- Desk Presence Integration (Milestone 38) ----------------

    def update_desk_presence(self, occupied: bool, *, now: float | None = None) -> None:
        """Optional direct feed from Milestone 38 AmbientPresenceManager."""
        ts = float(self._clock() if now is None else now)
        with self._lock:
            if occupied:
                if not self._desk_occupied or self._desk_occupied_since is None:
                    self._desk_occupied_since = ts
                self._desk_occupied = True
            else:
                self._desk_occupied = False
                self._desk_occupied_since = None

    def get_desk_presence_seconds(self, *, now: float | None = None) -> float:
        """Return continuous desk presence duration in seconds."""
        if self._desk_presence_seconds_fn is not None:
            try:
                val = float(self._desk_presence_seconds_fn())
                return max(0.0, val) if math.isfinite(val) else 0.0
            except Exception as exc:  # noqa: BLE001
                logger.debug("desk_presence_seconds_fn failed: %s", exc)
                return 0.0
        ts = float(self._clock() if now is None else now)
        with self._lock:
            if not self._desk_occupied or self._desk_occupied_since is None:
                return 0.0
            return max(0.0, ts - self._desk_occupied_since)

    # ---------------- Raw Data Ingest (RAM-only) ----------------

    def ingest_hr_message(
        self,
        topic: str,
        payload: str | bytes | int | float | dict[str, Any],
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Ingest one ESP32 + MAX30102 MQTT heart-rate reading into short-lived RAM."""
        clean_topic = (topic or "").strip()
        if clean_topic and clean_topic != self.hr_mqtt_topic:
            return {"accepted": False, "reason": "topic_mismatch"}

        bpm = _extract_hr_bpm(payload)
        if bpm is None:
            return {"accepted": False, "reason": "invalid_hr_value"}

        ts = float(self._clock() if now is None else now)
        with self._lock:
            self._raw_hr_buffer.append((ts, bpm))
            # Prune samples older than raw_buffer_seconds
            cutoff = ts - max(60, self.raw_buffer_seconds * 4)
            while self._raw_hr_buffer and self._raw_hr_buffer[0][0] < cutoff:
                self._raw_hr_buffer.popleft()
            if self._hr_baseline_bpm is None:
                self._hr_baseline_bpm = bpm
            else:
                # Very slow baseline tracking toward resting values
                alpha = 0.02 if bpm <= self._hr_baseline_bpm + 8.0 else 0.005
                self._hr_baseline_bpm = (1.0 - alpha) * self._hr_baseline_bpm + alpha * bpm
            self.snapshot.hr_bpm = bpm

        return {"accepted": True, "bpm": round(bpm, 1)}

    def _generate_synthetic_eeg(self, n_samples: int = 250, sampling_rate: float = 250.0) -> list[list[float]]:
        """Generate a lightweight synthetic 4-channel EEG chunk (RAM-only, zero deps)."""
        rng = random.Random(int(self._synthetic_phase * 1000) + 42)
        channels: list[list[float]] = []
        for ch in range(4):
            phase_off = ch * 0.4
            samples: list[float] = []
            for i in range(n_samples):
                t = self._synthetic_phase + i / sampling_rate
                alpha_wave = 12.0 * math.sin(2.0 * math.pi * 10.5 * t + phase_off)
                beta_wave = 10.0 * math.sin(2.0 * math.pi * 20.0 * t + phase_off * 0.5)
                theta_wave = 6.0 * math.sin(2.0 * math.pi * 6.0 * t + phase_off * 1.3)
                noise = rng.gauss(0.0, 2.0)
                samples.append(alpha_wave + beta_wave + theta_wave + noise)
            channels.append(samples)
        self._synthetic_phase += n_samples / sampling_rate
        return channels

    def process_eeg_channels(
        self,
        channels: list[list[float]] | Any,
        sampling_rate: float | None = None,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Score a multi-channel EEG window safely, keeping raw data strictly in bounded RAM."""
        ts = float(self._clock() if now is None else now)
        sr = float(sampling_rate or self._sampling_rate or 250.0)

        cleaned_channels: list[list[float]] = []
        had_noise = False
        if channels is not None:
            for ch in channels:
                try:
                    raw_len = len(ch)
                except TypeError:
                    had_noise = True
                    continue
                cleaned = _sanitize_signal(ch)
                if len(cleaned) < raw_len:
                    had_noise = True
                if len(cleaned) >= 16:
                    cleaned_channels.append(cleaned)
                elif raw_len > 0:
                    had_noise = True

        # Store only bounded RAM window (auto-evicts oldest chunks)
        with self._lock:
            if cleaned_channels:
                self._raw_eeg_buffer.append(cleaned_channels)

        if not cleaned_channels:
            with self._lock:
                self.snapshot.sample_quality = "noisy" if had_noise else "empty"
                self.snapshot.updated_at = ts
            return self.snapshot.to_public_dict()

        thetas: list[float] = []
        alphas: list[float] = []
        betas: list[float] = []
        for ch_samples in cleaned_channels:
            t_p, a_p, b_p = _compute_channel_band_powers(
                ch_samples,
                sr,
                data_filter_cls=self._data_filter_cls,
                window_ops=self._window_ops,
                detrend_ops=self._detrend_ops,
            )
            thetas.append(t_p)
            alphas.append(a_p)
            betas.append(b_p)

        avg_theta = sum(thetas) / len(thetas)
        avg_alpha = sum(alphas) / len(alphas)
        avg_beta = sum(betas) / len(betas)
        raw_score, fatigue_hint = score_from_band_powers(avg_theta, avg_alpha, avg_beta)
        ratio = avg_alpha / (avg_beta + 1e-9) if (avg_alpha + avg_beta) > 1e-12 else 0.0

        self._apply_smoothed_score(
            raw_score,
            fatigue_hint=fatigue_hint,
            alpha_beta_ratio=ratio,
            sample_quality="noisy" if had_noise else "ok",
            now=ts,
        )
        return self.snapshot.to_public_dict()

    def _compute_hr_score(self, *, now: float) -> tuple[float, bool, float | None, str]:
        """Derive simple focus_score (0-100) and fatigue hint from sustained pulse trends."""
        with self._lock:
            samples = list(self._raw_hr_buffer)
            baseline = self._hr_baseline_bpm

        if not samples:
            return (self.snapshot.focus_score, False, None, "empty")

        recent_cutoff = now - 60.0
        recent = [bpm for ts, bpm in samples if ts >= recent_cutoff]
        if not recent:
            recent = [bpm for _ts, bpm in samples[-5:]]
        recent_mean = sum(recent) / len(recent)
        latest_bpm = recent[-1]
        base = baseline if baseline is not None else recent_mean
        delta = recent_mean - base

        # Steady resting heart rate near baseline -> calm focus (~75-85)
        # Sustained elevated pulse (+12 bpm over baseline or >= 100 bpm) -> fatigue/strain
        if delta <= 4.0 and recent_mean < 92.0:
            raw_score = 80.0 - max(0.0, abs(delta)) * 1.5
        elif delta >= 12.0 or recent_mean >= 100.0:
            raw_score = 32.0 - max(0.0, (delta - 12.0) * 1.2)
        else:
            # Linear blend between calm (80) and elevated (32)
            frac = max(0.0, min(1.0, (max(delta, 0.0) - 4.0) / 8.0))
            raw_score = 80.0 - frac * 48.0

        fatigue_hint = delta >= 12.0 or recent_mean >= 100.0
        return (_clamp(raw_score), fatigue_hint, latest_bpm, "ok")

    def _apply_smoothed_score(
        self,
        raw_score: float,
        *,
        fatigue_hint: bool,
        alpha_beta_ratio: float = 0.0,
        hr_bpm: float | None = None,
        sample_quality: Literal["ok", "noisy", "empty", "mock"] = "ok",
        now: float,
    ) -> None:
        safe_raw = _clamp(raw_score)
        with self._lock:
            if not self._has_score:
                smoothed = safe_raw
                self._has_score = True
            else:
                smoothed = self.ema_alpha * safe_raw + (1.0 - self.ema_alpha) * self.snapshot.focus_score
            smoothed = _clamp(smoothed)
            fatigue_thresh = float(
                self.rules["study_fatigue_nudge"].get("fatigue_focus_threshold", 38.0)
            )
            fatigue_flag = bool(fatigue_hint or smoothed <= fatigue_thresh)
            self.snapshot = FocusSnapshot(
                focus_score=smoothed,
                fatigue_flag=fatigue_flag,
                alpha_beta_ratio=alpha_beta_ratio if math.isfinite(alpha_beta_ratio) else 0.0,
                hr_bpm=hr_bpm if hr_bpm is not None else self.snapshot.hr_bpm,
                updated_at=now,
                sample_quality=sample_quality,
            )

    def _read_brainflow_channels(self) -> tuple[list[list[float]], float] | None:
        if self._board is None:
            return None
        try:
            window_samples = int(max(128, min(1024, self._sampling_rate * 2.0)))
            data = self._board.get_current_board_data(window_samples)
        except Exception as exc:  # noqa: BLE001
            logger.warning("BrainFlow get_current_board_data failed: %s", exc)
            return None
        if data is None:
            return None
        channels: list[list[float]] = []
        for idx in self._eeg_channels:
            try:
                ch_data = data[idx]
                channels.append(list(ch_data))
            except Exception:  # noqa: BLE001
                continue
        return (channels, self._sampling_rate)

    # ---------------- Evaluation & Adaptive Automations ----------------

    def tick(self, *, now: float | None = None) -> dict[str, Any]:
        """Run one sample -> smooth focus_score -> evaluate automations cycle."""
        ts = float(self._clock() if now is None else now)
        if self.source == "mqtt_hr":
            raw_score, fatigue_hint, latest_bpm, quality = self._compute_hr_score(now=ts)
            if quality != "empty":
                self._apply_smoothed_score(
                    raw_score,
                    fatigue_hint=fatigue_hint,
                    hr_bpm=latest_bpm,
                    sample_quality=quality,  # type: ignore[arg-type]
                    now=ts,
                )
        else:
            if self._board is not None:
                fetched = self._read_brainflow_channels()
                if fetched is not None:
                    self.process_eeg_channels(fetched[0], fetched[1], now=ts)
            elif self.canonical_board_name == "SYNTHETIC_BOARD":
                synth = self._generate_synthetic_eeg(250, 250.0)
                self.process_eeg_channels(synth, 250.0, now=ts)
                with self._lock:
                    self.snapshot.sample_quality = "mock"

        events = self.evaluate_rules(now=ts)
        return {"snapshot": self.snapshot.to_public_dict(), "events": events}

    def evaluate_score(
        self,
        focus_score: float,
        *,
        fatigue_flag: bool | None = None,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        """Inject a derived focus_score directly (useful for tests & calibration) and evaluate rules."""
        ts = float(self._clock() if now is None else now)
        score = _clamp(float(focus_score))
        with self._lock:
            fatigue_thresh = float(
                self.rules["study_fatigue_nudge"].get("fatigue_focus_threshold", 38.0)
            )
            flag = (score <= fatigue_thresh) if fatigue_flag is None else bool(fatigue_flag)
            self._has_score = True
            self.snapshot = FocusSnapshot(
                focus_score=score,
                fatigue_flag=flag,
                alpha_beta_ratio=self.snapshot.alpha_beta_ratio,
                hr_bpm=self.snapshot.hr_bpm,
                updated_at=ts,
                sample_quality="ok",
            )
        return self.evaluate_rules(now=ts)

    def _activate_shield(self, reason: str) -> None:
        if self.deep_focus_shield_active:
            return
        self.deep_focus_shield_active = True
        if self._notification_engine is not None and hasattr(
            self._notification_engine, "set_quiet_batch_mode"
        ):
            self._notification_engine.set_quiet_batch_mode(True, reason=reason)
        _invoke_callback(self._on_set_quiet_batch, True, reason)

    def _restore_shield(self, reason: str) -> None:
        if not self.deep_focus_shield_active:
            return
        self.deep_focus_shield_active = False
        if self._notification_engine is not None and hasattr(
            self._notification_engine, "set_quiet_batch_mode"
        ):
            self._notification_engine.set_quiet_batch_mode(False, reason=reason)
        _invoke_callback(self._on_set_quiet_batch, False, reason)

    def evaluate_rules(self, *, now: float | None = None) -> list[dict[str, Any]]:
        """Evaluate Deep Focus Auto-Shield and Study Fatigue Nudge (both opt-in)."""
        ts = float(self._clock() if now is None else now)
        events: list[dict[str, Any]] = []

        with self._lock:
            score = self.snapshot.focus_score
            fatigued = self.snapshot.fatigue_flag
            focus_rule = dict(self.rules["deep_focus_auto_shield"])
            fatigue_rule = dict(self.rules["study_fatigue_nudge"])

        # --- 1. Deep Focus Auto-Shield (Milestone 33 Notification Shield integration) ---
        if focus_rule.get("enabled", False):
            thresh = float(focus_rule.get("focus_threshold", 75.0))
            min_sustain = float(focus_rule.get("min_sustained_seconds", 300))
            restore_thresh = float(focus_rule.get("restore_below_threshold", 70.0))
            restore_grace = float(focus_rule.get("restore_grace_seconds", 60))

            if score > thresh:
                self._low_focus_since = None
                if self._high_focus_since is None:
                    self._high_focus_since = ts
                elif not self.deep_focus_shield_active and (ts - self._high_focus_since) >= min_sustain:
                    self._activate_shield("deep_focus_auto_shield")
                    events.append(
                        {
                            "rule": "deep_focus_auto_shield",
                            "action": "shield_enabled",
                            "focus_score": round(score, 1),
                            "sustained_seconds": round(ts - self._high_focus_since, 1),
                            "timestamp": ts,
                        }
                    )
            else:
                self._high_focus_since = None
                if self.deep_focus_shield_active and score < restore_thresh:
                    if self._low_focus_since is None:
                        self._low_focus_since = ts
                    elif (ts - self._low_focus_since) >= restore_grace:
                        self._restore_shield("focus_normalized")
                        self._low_focus_since = None
                        events.append(
                            {
                                "rule": "deep_focus_auto_shield",
                                "action": "shield_restored",
                                "focus_score": round(score, 1),
                                "timestamp": ts,
                            }
                        )
                elif self.deep_focus_shield_active:
                    self._low_focus_since = None
        else:
            self._high_focus_since = None
            self._low_focus_since = None
            if self.deep_focus_shield_active:
                self._restore_shield("deep_focus_rule_disabled")

        # --- 2. Study Fatigue Nudge (Milestone 38 desk presence + 1/hr rate limit) ---
        if fatigue_rule.get("enabled", False):
            min_desk_s = float(fatigue_rule.get("min_desk_presence_seconds", 2700))
            min_fatigue_s = float(fatigue_rule.get("min_fatigue_sustained_seconds", 120))
            cooldown_s = float(fatigue_rule.get("cooldown_seconds", 3600))
            desk_s = self.get_desk_presence_seconds(now=ts)

            if fatigued and desk_s >= min_desk_s:
                if self._fatigue_since is None:
                    self._fatigue_since = ts
                sustained_f = ts - self._fatigue_since
                cooldown_ok = (
                    self._last_nudge_at is None or (ts - self._last_nudge_at) >= cooldown_s
                )
                if sustained_f >= min_fatigue_s and cooldown_ok:
                    self._last_nudge_at = ts
                    message = str(
                        fatigue_rule.get("nudge_message")
                        or DEFAULT_FOCUS_RULES["study_fatigue_nudge"]["nudge_message"]
                    ).strip()
                    evt = {
                        "rule": "study_fatigue_nudge",
                        "action": "nudge_sent",
                        "message": message,
                        "desk_presence_seconds": round(desk_s, 1),
                        "fatigue_sustained_seconds": round(sustained_f, 1),
                        "disclaimer": NON_MEDICAL_DISCLAIMER,
                        "timestamp": ts,
                    }
                    events.append(evt)
                    _invoke_callback(self._on_fatigue_nudge, evt)
            else:
                self._fatigue_since = None
        else:
            self._fatigue_since = None

        if events:
            _invoke_callback(self._on_state_change, self.status())

        return events

    # ---------------- Privacy-Safe Status & Team Scope Guard ----------------

    def status(self, *, scope: str = "personal") -> dict[str, Any]:
        """Return privacy-safe derived metrics only (never raw waveforms).

        For `scope="team"`, strictly blocks all biometric data from roommates.
        """
        if str(scope or "personal").strip().lower() == "team":
            return {
                "available": False,
                "shared": False,
                "scope": "team",
                "reason": "biometric_data_is_personal_only",
                "disclaimer": NON_MEDICAL_DISCLAIMER,
            }

        with self._lock:
            snap = self.snapshot.to_public_dict()
            rules = copy.deepcopy(self.rules)
            return {
                "scope": "personal",
                "enabled": self.enabled,
                "running": self.running,
                "source": self.source,
                "backend": self.backend,
                "brainflow_installed": is_brainflow_installed(),
                "board_name": self.canonical_board_name,
                "board_id": self.board_id,
                "hr_mqtt_topic": self.hr_mqtt_topic,
                "sample_interval_seconds": self.sample_interval_seconds,
                "deep_focus_shield_active": self.deep_focus_shield_active,
                "desk_presence_seconds": round(self.get_desk_presence_seconds(), 1),
                **snap,
                "rules": rules,
                "privacy": {
                    "raw_in_ram_only": True,
                    "store_biometric_history": False,
                    "share_with_team_scope": False,
                },
                "disclaimer": NON_MEDICAL_DISCLAIMER,
            }
