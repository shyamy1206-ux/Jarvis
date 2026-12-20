"""Milestone 44 tests: Optional Biometric Focus & Fatigue Adapter (BrainFlow + MQTT HR)."""

from __future__ import annotations

import ast
import json
import math
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from brain.config import Settings
from brain.focus_sense import (
    NON_MEDICAL_DISCLAIMER,
    FocusSenseEngine,
    is_brainflow_installed,
    resolve_board_id,
    score_from_band_powers,
)
from brain.notifications import NotificationTriageEngine
from brain.server import create_app


class _FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += float(seconds)
        return self.now


class _FakeBoardIds:
    SYNTHETIC_BOARD = -1
    CYTON_BOARD = 0
    GANGLION_BOARD = 1
    MUSE_2_BOARD = 22
    MUSE_S_BOARD = 38
    MUSE_S_ANTHENA_BOARD = 62


class _FakeWindowOperations:
    HANNING = 1


class _FakeDetrendOperations:
    LINEAR = 1


class _FakeBrainFlowInputParams:
    def __init__(self) -> None:
        self.mac_address = ""
        self.serial_port = ""


class _FakeBoardShim:
    """Faithful minimal fake matching BrainFlow's BoardShim SYNTHETIC_BOARD API."""

    created: list["_FakeBoardShim"] = []

    def __init__(self, board_id: int, params: Any) -> None:
        self.board_id = board_id
        self.params = params
        self.prepared = False
        self.streaming = False
        self.released = False
        self.call_count = 0
        self.next_data: list[list[float]] | None = None
        _FakeBoardShim.created.append(self)

    @staticmethod
    def get_eeg_channels(_board_id: int) -> list[int]:
        return [1, 2, 3, 4]

    @staticmethod
    def get_sampling_rate(_board_id: int) -> int:
        return 250

    def prepare_session(self) -> None:
        self.prepared = True

    def start_stream(self) -> None:
        self.streaming = True

    def stop_stream(self) -> None:
        self.streaming = False

    def release_session(self) -> None:
        self.released = True

    def get_current_board_data(self, num_samples: int) -> list[list[float]]:
        self.call_count += 1
        if self.next_data is not None:
            return self.next_data
        # Row 0 = packet index, Rows 1..4 = synthetic beta-rich EEG channels
        rows: list[list[float]] = [[float(i) for i in range(num_samples)]]
        for ch in range(4):
            phase = ch * 0.3 + self.call_count * 0.2
            samples = [
                8.0 * math.sin(2.0 * math.pi * 10.0 * (i / 250.0) + phase)
                + 14.0 * math.sin(2.0 * math.pi * 20.0 * (i / 250.0) + phase)
                + (2.5 if i % 17 == 0 else -1.5)
                for i in range(num_samples)
            ]
            rows.append(samples)
        return rows


class _FakeDataFilter:
    """Minimal fake matching BrainFlow DataFilter Welch/band-power signatures."""

    should_raise = False
    detrend_calls = 0

    @classmethod
    def detrend(cls, _data: Any, _op: int) -> None:
        cls.detrend_calls += 1
        if cls.should_raise:
            raise RuntimeError("Simulated DataFilter failure on corrupted buffer")

    @classmethod
    def get_psd_welch(cls, data: Any, nfft: int, _overlap: int, fs: int, _win: int) -> tuple[list[float], list[float]]:
        if cls.should_raise:
            raise RuntimeError("Simulated Welch failure")
        # Return deterministic synthetic PSD tuple (amps, freqs) using simple DFT bins
        n = min(len(data), nfft)
        amps: list[float] = []
        freqs: list[float] = []
        for k in range(n // 2 + 1):
            freq = k * fs / n
            re = 0.0
            im = 0.0
            for idx in range(n):
                angle = -2.0 * math.pi * k * idx / n
                val = float(data[idx])
                re += val * math.cos(angle)
                im += val * math.sin(angle)
            amps.append((re * re + im * im) / max(1, n))
            freqs.append(freq)
        return (amps, freqs)

    @staticmethod
    def get_band_power(psd: tuple[list[float], list[float]], freq_start: float, freq_end: float) -> float:
        amps, freqs = psd
        vals = [a for a, f in zip(amps, freqs) if freq_start <= f <= freq_end]
        return float(sum(vals) / max(1, len(vals)))


def _make_focus_settings(tmp_path: Path, **overrides: Any) -> Settings:
    rules_file = tmp_path / "focus_rules.json"
    base: dict[str, Any] = {
        "JARVIS_DB_PATH": str(tmp_path / "jarvis_m44.db"),
        "JARVIS_AUTH_TOKEN": "test-bearer-token-123",
        "NOTIFICATION_RULES_PATH": str(tmp_path / "notification_rules.json"),
        "FOCUS_RULES_PATH": str(rules_file),
        "FOCUS_BOARD_ID": "SYNTHETIC_BOARD",
        "FOCUS_SOURCE": "brainflow",
        "FOCUS_SENSE_ENABLED": False,
        "FOCUS_SAMPLE_INTERVAL_SECONDS": 10.0,
        "FOCUS_EMA_ALPHA": 0.3,
    }
    base.update(overrides)
    return Settings(**base)


def _fake_bf_bundle() -> dict[str, Any]:
    return {
        "BoardIds": _FakeBoardIds,
        "BoardShim": _FakeBoardShim,
        "BrainFlowInputParams": _FakeBrainFlowInputParams,
        "DataFilter": _FakeDataFilter,
        "WindowOperations": _FakeWindowOperations,
        "DetrendOperations": _FakeDetrendOperations,
    }


def _make_notif_rules(path: Path) -> Path:
    path.write_text(
        json.dumps(
            {
                "vip_contacts": ["Mom", "Aman"],
                "project_keywords": ["pcb", "emergency", "server down"],
                "muted_apps": ["Instagram"],
                "retention_hours": 24,
                "max_snippet_chars": 160,
            }
        ),
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# 1. Board resolution, defaults, disclaimer, and smooth focus calculation
# ---------------------------------------------------------------------------


def test_default_focus_rules_are_all_off_with_non_medical_disclaimer() -> None:
    repo_rules = json.loads(Path("focus_rules.json").read_text(encoding="utf-8"))
    assert "NOT a medical" in repo_rules["disclaimer"]
    assert repo_rules["privacy"]["raw_in_ram_only"] is True
    assert repo_rules["privacy"]["store_biometric_history"] is False
    assert repo_rules["privacy"]["share_with_team_scope"] is False
    for name, rule in repo_rules["rules"].items():
        assert rule["enabled"] is False, f"Rule '{name}' must default to OFF until opted in"


def test_resolve_board_ids_supports_synthetic_muse_athena_and_openbci() -> None:
    assert resolve_board_id("SYNTHETIC_BOARD", _FakeBoardIds) == ("SYNTHETIC_BOARD", -1)
    assert resolve_board_id("MUSE_S_ANTHENA_BOARD", _FakeBoardIds) == ("MUSE_S_ANTHENA_BOARD", 62)
    assert resolve_board_id("MUSE_S_ATHENA_BOARD", _FakeBoardIds) == ("MUSE_S_ANTHENA_BOARD", 62)
    assert resolve_board_id("CYTON_BOARD", _FakeBoardIds) == ("CYTON_BOARD", 0)
    assert resolve_board_id("GANGLION_BOARD", _FakeBoardIds) == ("GANGLION_BOARD", 1)
    assert resolve_board_id("MUSE_S_BOARD", _FakeBoardIds) == ("MUSE_S_BOARD", 38)
    assert resolve_board_id("MUSE_2_BOARD", _FakeBoardIds) == ("MUSE_2_BOARD", 22)
    assert resolve_board_id("-1", _FakeBoardIds) == ("BOARD_-1", -1)
    with pytest.raises(ValueError):
        resolve_board_id("NONEXISTENT_EEG_HEADSET", _FakeBoardIds)


@pytest.mark.asyncio
async def test_synthetic_board_smooth_focus_score_and_noise_resilience(tmp_path: Path) -> None:
    _FakeBoardShim.created.clear()
    _FakeDataFilter.should_raise = False
    _FakeDataFilter.detrend_calls = 0

    clock = _FakeClock()
    cfg = _make_focus_settings(tmp_path)
    engine = FocusSenseEngine(
        cfg,
        clock=clock,
        brainflow_module=_fake_bf_bundle(),
    )

    assert engine.open_board() is True
    assert engine.backend == "brainflow"
    assert engine.canonical_board_name == "SYNTHETIC_BOARD"
    assert _FakeBoardShim.created[-1].prepared is True
    assert _FakeBoardShim.created[-1].streaming is True

    # Normal synthetic beta-strong readings -> smooth high focus score in 0..100
    r1 = engine.tick(now=clock.advance(10))["snapshot"]
    r2 = engine.tick(now=clock.advance(10))["snapshot"]
    assert 0.0 <= r1["focus_score"] <= 100.0
    assert 0.0 <= r2["focus_score"] <= 100.0
    assert math.isfinite(r2["focus_score"])
    assert _FakeDataFilter.detrend_calls > 0
    prev_score = r2["focus_score"]

    # Feed heavily noisy EEG: NaN, Inf, extreme spikes, flat channel, short list, bad types
    noisy_channels = [
        [float("nan"), float("inf"), -float("inf"), 1e12, -1e12] + [10.0 * math.sin(i * 0.5) for i in range(250)],
        [0.0] * 250,
        [1.0, 2.0, 3.0],
        ["bad", None, float("nan"), 5.0] * 50,
    ]
    noisy_snap = engine.process_eeg_channels(noisy_channels, 250.0, now=clock.advance(10))
    assert 0.0 <= noisy_snap["focus_score"] <= 100.0
    assert math.isfinite(noisy_snap["focus_score"])
    assert noisy_snap["sample_quality"] == "noisy"
    # EMA smoothing prevents wild 0-to-100 single-tick jumps
    assert abs(noisy_snap["focus_score"] - prev_score) <= 30.0

    # DataFilter raising an exception must fall back smoothly without crashing
    _FakeDataFilter.should_raise = True
    try:
        fallback_snap = engine.tick(now=clock.advance(10))["snapshot"]
        assert 0.0 <= fallback_snap["focus_score"] <= 100.0
        assert math.isfinite(fallback_snap["focus_score"])
    finally:
        _FakeDataFilter.should_raise = False

    # Empty / None channels must not crash
    empty_snap = engine.process_eeg_channels([], 250.0, now=clock.advance(10))
    assert 0.0 <= empty_snap["focus_score"] <= 100.0

    # Pure band-power scoring sanity (high beta vs high alpha/theta)
    hi_score, hi_fatigue = score_from_band_powers(theta=1.0, alpha=2.0, beta=6.0)
    lo_score, lo_fatigue = score_from_band_powers(theta=8.0, alpha=6.0, beta=1.0)
    assert hi_score > 75.0 and hi_fatigue is False
    assert lo_score < 38.0 and lo_fatigue is True

    # Stop cleanly releases BrainFlow board & purges raw RAM buffers
    await engine.stop()
    assert _FakeBoardShim.created[-1].streaming is False
    assert _FakeBoardShim.created[-1].released is True
    assert len(engine._raw_eeg_buffer) == 0  # noqa: SLF001


@pytest.mark.skipif(not is_brainflow_installed(), reason="Optional brainflow package not installed in venv")
@pytest.mark.asyncio
async def test_real_brainflow_synthetic_board_integration(tmp_path: Path) -> None:
    cfg = _make_focus_settings(tmp_path)
    engine = FocusSenseEngine(cfg)
    try:
        assert engine.open_board() is True
        res = engine.tick()
        assert 0.0 <= res["snapshot"]["focus_score"] <= 100.0
    finally:
        await engine.stop()


def test_mqtt_heart_rate_trend_scoring_and_invalid_filtering(tmp_path: Path) -> None:
    clock = _FakeClock()
    cfg = _make_focus_settings(
        tmp_path,
        FOCUS_SOURCE="mqtt_hr",
        FOCUS_HR_MQTT_TOPIC="project/wearable/hr",
    )
    engine = FocusSenseEngine(cfg, clock=clock)

    # Wrong topic ignored
    assert engine.ingest_hr_message("project/sensors/temp", 28.5, now=clock.now)["accepted"] is False
    # Out-of-range & garbage payloads safely ignored
    for bad in ("nan", "inf", "abc", -5, 10, 290, {"bpm": None}, {}):
        assert engine.ingest_hr_message("project/wearable/hr", bad, now=clock.now)["accepted"] is False

    # Steady resting HR around 68 bpm -> calm focus score (>= 75)
    for _ in range(6):
        res = engine.ingest_hr_message("project/wearable/hr", json.dumps({"hr": 68}), now=clock.advance(10))
        assert res["accepted"] is True
        snap = engine.tick(now=clock.now)["snapshot"]
    assert snap["focus_score"] >= 75.0
    assert snap["fatigue_flag"] is False
    assert snap["hr_bpm"] == 68.0

    # Sustained elevated pulse (104 bpm) -> drops focus score & raises fatigue_flag
    for _ in range(12):
        engine.ingest_hr_message("project/wearable/hr", {"bpm": 104}, now=clock.advance(10))
        snap = engine.tick(now=clock.now)["snapshot"]
    assert snap["focus_score"] < 45.0
    assert snap["fatigue_flag"] is True


# ---------------------------------------------------------------------------
# 2. Deep Focus Auto-Shield + Study Fatigue Nudge (Milestone 33 & 38)
# ---------------------------------------------------------------------------


def test_deep_focus_auto_shield_quiets_notifications_and_restores_them(tmp_path: Path) -> None:
    clock = _FakeClock()
    notif_rules = _make_notif_rules(tmp_path / "notification_rules.json")
    spoken_log: list[str] = []
    highlighted_log: list[dict[str, Any]] = []

    shield = NotificationTriageEngine(
        tmp_path / "notif_m44.db",
        rules_path=notif_rules,
        on_speak_urgent=lambda msg, _evt: spoken_log.append(msg),
        on_dashboard_highlight=lambda evt: highlighted_log.append(evt),
    )
    cfg = _make_focus_settings(tmp_path)
    engine = FocusSenseEngine(cfg, notification_engine=shield, clock=clock)

    try:
        # Baseline: rule OFF by default -> even sustained score 88 does NOT enable shield
        engine.evaluate_score(88.0, now=clock.now)
        engine.evaluate_score(88.0, now=clock.advance(360))
        assert engine.deep_focus_shield_active is False
        assert shield.quiet_batch_mode is False

        # Normal VIP alert speaks before shield activates
        r_before = shield.ingest(
            {"app_name": "WhatsApp", "title": "Mom", "short_snippet": "Call after class"},
            now=clock.now,
        )
        assert r_before["spoken"] is True
        assert len(spoken_log) == 1

        # Opt in to Deep Focus Auto-Shield
        engine.update_rule("deep_focus_auto_shield", {"enabled": True})

        # Sustained >75 for 4 min (< 5 min) -> NOT yet active
        engine.evaluate_score(82.0, now=clock.advance(10))
        engine.evaluate_score(84.0, now=clock.advance(240))
        assert engine.deep_focus_shield_active is False
        assert shield.quiet_batch_mode is False

        # Cross 5+ minutes continuously above 75 -> activates quiet batch mode
        evts = engine.evaluate_score(85.0, now=clock.advance(70))
        assert any(e["action"] == "shield_enabled" for e in evts)
        assert engine.deep_focus_shield_active is True
        assert shield.quiet_batch_mode is True

        # During Deep Focus: regular app noise is silent BATCH; even VIP non-emergency is quieted
        r_noise = shield.ingest(
            {"app_name": "Instagram", "title": "Reels", "short_snippet": "New reel"},
            now=clock.now,
        )
        assert r_noise["priority"] == "BATCH"
        assert r_noise["spoken"] is False

        r_vip_quiet = shield.ingest(
            {"app_name": "WhatsApp", "title": "Aman", "short_snippet": "Grab chai later?"},
            now=clock.now,
        )
        assert r_vip_quiet["spoken"] is False
        assert r_vip_quiet["suppressed_reason"] == "deep_focus_auto_shield"
        assert r_vip_quiet["saved"] is True
        assert len(spoken_log) == 1  # Unchanged!

        # True emergency STILL breaks through speech
        r_emerg = shield.ingest(
            {"app_name": "WhatsApp", "title": "Aman", "short_snippet": "emergency at lab"},
            now=clock.now,
        )
        assert r_emerg["spoken"] is True
        assert len(spoken_log) == 2

        # Focus drops below 70 for 60s+ -> automatically restores normal notification behavior
        engine.evaluate_score(62.0, now=clock.advance(10))
        assert shield.quiet_batch_mode is True  # Grace period not elapsed yet
        restore_evts = engine.evaluate_score(60.0, now=clock.advance(65))
        assert any(e["action"] == "shield_restored" for e in restore_evts)
        assert engine.deep_focus_shield_active is False
        assert shield.quiet_batch_mode is False

        # After restore, VIP alert speaks again
        r_after = shield.ingest(
            {"app_name": "WhatsApp", "title": "Mom", "short_snippet": "Did you eat?"},
            now=clock.now,
        )
        assert r_after["spoken"] is True
        assert len(spoken_log) == 3
    finally:
        shield.close()


def test_study_fatigue_nudge_requires_45m_presence_and_rate_limits_hourly(tmp_path: Path) -> None:
    clock = _FakeClock()
    nudges: list[dict[str, Any]] = []
    desk_seconds = {"value": 0.0}

    cfg = _make_focus_settings(tmp_path)
    engine = FocusSenseEngine(
        cfg,
        desk_presence_seconds_fn=lambda: desk_seconds["value"],
        on_fatigue_nudge=lambda evt: nudges.append(evt),
        clock=clock,
    )
    engine.update_rule("study_fatigue_nudge", {"enabled": True})

    # Desk presence only 20 min (< 45 min) -> NO nudge even when fatigued
    desk_seconds["value"] = 1200.0
    engine.evaluate_score(25.0, fatigue_flag=True, now=clock.advance(10))
    engine.evaluate_score(24.0, fatigue_flag=True, now=clock.advance(300))
    assert len(nudges) == 0

    # Desk presence reaches 46 min (>= 45 min), fatigue sustained >= 2 min -> ONE gentle nudge
    desk_seconds["value"] = 2760.0
    engine.evaluate_score(25.0, fatigue_flag=True, now=clock.advance(10))
    assert len(nudges) == 0  # sustained < 120s
    evts = engine.evaluate_score(22.0, fatigue_flag=True, now=clock.advance(130))
    assert len(nudges) == 1
    assert any(e["action"] == "nudge_sent" for e in evts)
    assert "stretch" in nudges[0]["message"].lower() or "water" in nudges[0]["message"].lower()
    assert NON_MEDICAL_DISCLAIMER in nudges[0]["disclaimer"]

    # Repeated fatigue within the same hour -> suppressed (max once per hour)
    engine.evaluate_score(20.0, fatigue_flag=True, now=clock.advance(600))
    engine.evaluate_score(20.0, fatigue_flag=True, now=clock.advance(1200))
    assert len(nudges) == 1

    # After 1+ hour cooldown -> allowed once more
    engine.evaluate_score(20.0, fatigue_flag=True, now=clock.advance(2000))
    assert len(nudges) == 2


# ---------------------------------------------------------------------------
# 3. Privacy Rule: Zero raw samples in SQLite or "team" scope
# ---------------------------------------------------------------------------


def test_raw_biometric_samples_never_saved_to_sqlite_or_exposed_to_team_scope(tmp_path: Path) -> None:
    # Static guard: brain/focus_sense.py must never import sqlite3
    source = Path("brain/focus_sense.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = {
        node.names[0].name for node in ast.walk(tree) if isinstance(node, ast.Import)
    } | {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module
    }
    assert "sqlite3" not in imported_modules

    cfg = _make_focus_settings(tmp_path)
    app = create_app(settings=cfg)
    engine: FocusSenseEngine = app.state.focus_sense

    # Inject distinctive marker waveform & HR values into RAM buffers
    marker_wave = [123.456789] * 250
    engine.process_eeg_channels([marker_wave, marker_wave])
    engine.ingest_hr_message("project/wearable/hr", 77.7)

    with TestClient(app) as client:
        # Personal status exposes derived metrics ONLY (no raw waveform arrays)
        personal_resp = client.get("/api/dashboard/focus")
        assert personal_resp.status_code == 200
        personal_data = personal_resp.json()
        assert personal_data["scope"] == "personal"
        assert "NOT a medical" in personal_data["disclaimer"]
        assert "123.456789" not in json.dumps(personal_data)
        assert "_raw_eeg_buffer" not in personal_data
        assert "_raw_hr_buffer" not in personal_data

        # "team" scope MUST block all biometric metrics & raw samples
        team_resp = client.get("/api/dashboard/focus?scope=team")
        assert team_resp.status_code == 200
        team_data = team_resp.json()
        assert team_data["available"] is False
        assert team_data["shared"] is False
        assert team_data["reason"] == "biometric_data_is_personal_only"
        assert "focus_score" not in team_data
        assert "hr_bpm" not in team_data
        assert "123.456789" not in json.dumps(team_data)

        # Shared Team Memory endpoint must contain zero biometric samples
        team_mem = client.get(
            "/team/memory",
            headers={"Authorization": "Bearer test-bearer-token-123"},
        )
        assert team_mem.status_code == 200
        assert "123.456789" not in team_mem.text
        assert "77.7" not in team_mem.text

        # Toggle rule via API & verify persistence only stores rule settings (never raw samples)
        rule_resp = client.post(
            "/api/dashboard/focus/rules/deep_focus_auto_shield",
            json={"enabled": True},
        )
        assert rule_resp.status_code == 200
        assert rule_resp.json()["config"]["enabled"] is True
        saved_rules_text = Path(cfg.focus_rules_path).read_text(encoding="utf-8")
        assert "123.456789" not in saved_rules_text
        assert "77.7" not in saved_rules_text

        # Authenticated HTTP HR ingest works cleanly
        hr_resp = client.post(
            "/api/focus/hr",
            headers={"Authorization": "Bearer test-bearer-token-123"},
            json={"topic": "project/wearable/hr", "bpm": 72},
        )
        assert hr_resp.status_code == 200
        assert hr_resp.json()["accepted"] is True

        # Inspect EVERY table in SQLite database — zero biometric tables or raw values
        conn = sqlite3.connect(cfg.jarvis_db_path)
        try:
            tables = [
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            ]
            assert not any(
                tok in t.lower() for t in tables for tok in ("eeg", "biometric", "brainflow", "pulse", "focus_raw")
            )
            for table in tables:
                rows = conn.execute(f"SELECT * FROM \"{table}\"").fetchall()  # noqa: S608
                blob = json.dumps(rows, default=str)
                assert "123.456789" not in blob, f"Raw EEG sample leaked into SQLite table {table}!"
                assert "77.7" not in blob, f"Raw HR sample leaked into SQLite table {table}!"
        finally:
            conn.close()

    # On shutdown (TestClient exit), RAM raw buffers were purged
    assert len(engine._raw_eeg_buffer) == 0  # noqa: SLF001
    assert len(engine._raw_hr_buffer) == 0  # noqa: SLF001
