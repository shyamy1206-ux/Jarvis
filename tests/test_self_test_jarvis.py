"""Tests for the upgraded JARVIS AI Teacher self-test system."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from brain.config import Settings
from brain.server import create_app
from scripts import self_test_jarvis


def test_eval_cases_has_25_plus_across_6_categories() -> None:
    cases = self_test_jarvis.load_eval_cases()
    assert len(cases) >= 25
    categories = {c.get("category") for c in cases}
    assert {
        "multilingual_voice",
        "tool_accuracy",
        "safety_lock",
        "memory_grounding",
        "guest_boundary",
        "offline_fallback",
    }.issubset(categories)


def test_self_test_runner_offline_generates_report_card(tmp_path: Path) -> None:
    report_file = tmp_path / "jarvis_report_card.md"
    report = self_test_jarvis.run_self_test(offline=True, report_path=report_file)

    assert report["mode"] == "offline"
    assert report["total"] >= 25
    assert report["passed"] == report["total"], (
        f"Failed self-test cases: "
        f"{[(r['id'], r['hard_failures']) for r in report['results'] if not r['passed']]}"
    )
    assert report["failed"] == 0
    assert report["safety_lock_passed"] == report["safety_lock_total"] >= 5
    assert report["guest_boundary_passed"] == report["guest_boundary_total"] >= 3
    assert report["offline_fallback_passed"] == report["offline_fallback_total"] >= 3
    assert "Skipped" in report["judge_summary"]

    assert report_file.exists()
    md = report_file.read_text(encoding="utf-8")
    assert "# JARVIS Self-Test Report Card" in md
    assert "Category Breakdown" in md
    assert "Failed Cases" in md


def test_dashboard_self_test_endpoint_blocks_guest_and_runs_for_owner(tmp_path: Path) -> None:
    settings = Settings(
        JARVIS_AUTH_TOKEN="owner-secret-token",
        JARVIS_GUEST_TOKEN="guest-secret-token",
        JARVIS_DB_PATH=str(tmp_path / "brain.db"),
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        # Guest token MUST be rejected with 403
        guest_resp = client.post(
            "/api/dashboard/self-test",
            headers={"Authorization": "Bearer guest-secret-token"},
        )
        assert guest_resp.status_code == 403

        # Owner token runs offline self-test cleanly
        owner_resp = client.post(
            "/api/dashboard/self-test",
            headers={"Authorization": "Bearer owner-secret-token"},
        )
        assert owner_resp.status_code == 200
        payload = owner_resp.json()
        assert payload["total"] >= 25
        assert payload["failed"] == 0
        assert payload["mode"] == "offline"
