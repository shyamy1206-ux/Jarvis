"""Unit tests for the universal cross-app Android task planner & document solver."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from brain.config import Settings
from brain.screen_agent import (
    GEMINI_INLINE_MAX_BYTES,
    check_irreversible_action,
    extract_marks_weightage,
    is_blocked_open_target,
    is_blocked_package,
)
from brain.server import create_app


class _FakeFilesAPI:
    def __init__(self) -> None:
        self.uploaded: list[str] = []
        self.deleted: list[str] = []

    def upload(self, *, file: str) -> Any:
        self.uploaded.append(file)
        return SimpleNamespace(name="files/fake-large-pdf", uri="https://example.invalid/files/fake")

    def delete(self, *, name: str) -> None:
        self.deleted.append(name)


class _FakeModelsAPI:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: Any, config: Any = None) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        text = self._responses.pop(0) if self._responses else '{"action":"done","reason":"Done."}'
        return SimpleNamespace(text=text)


class _FakeGenAIClient:
    def __init__(self, responses: list[str]) -> None:
        self.models = _FakeModelsAPI(responses)
        self.files = _FakeFilesAPI()


def _make_client(tmp_path, responses: list[str]) -> tuple[TestClient, _FakeGenAIClient]:
    settings = Settings(
        GEMINI_API_KEY="test-key",
        JARVIS_AUTH_TOKEN="test-token",
        DATABASE_URL="",
        JARVIS_DB_PATH=str(tmp_path / "jarvis_test.db"),
    )
    fake = _FakeGenAIClient(responses)
    app = create_app(settings=settings, genai_client=fake)
    return TestClient(app), fake


AUTH_HEADERS = {"Authorization": "Bearer test-token"}

MARATHI_GOAL = (
    "jarvis aik tu ek kam kar maz whatsapp open kar tyat SY official group varti "
    "DSA chi QB aali asel ti ghen ani gemini kadun pratyek question ch answer kadh "
    "asnwer as kadh ki each answer la 7 marks milale pahije ani ti chat open kar"
)


def test_agent_step_marathi_whatsapp_flow(tmp_path) -> None:
    canned = [
        json.dumps(
            {
                "action": "open_app",
                "target_app": "WhatsApp",
                "reason": "Opening WhatsApp...",
                "requires_confirmation": False,
            }
        ),
        json.dumps(
            {
                "action": "share_to_jarvis",
                "node_index": 2,
                "reason": "Sharing DSA QB to JARVIS...",
                "requires_confirmation": False,
            }
        ),
    ]
    client, fake = _make_client(tmp_path, canned)

    # Step 1: on launcher -> open WhatsApp
    r1 = client.post(
        "/agent/step",
        headers=AUTH_HEADERS,
        json={
            "goal": MARATHI_GOAL,
            "currentPackage": "com.google.android.apps.nexuslauncher",
            "nodes": [{"index": 0, "text": "WhatsApp", "clickable": True}],
            "stepNumber": 1,
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["action"] == "open_app"
    assert d1["target_app"] == "WhatsApp"
    assert d1["blocked"] is False

    # Step 2: Share Sheet visible -> share_to_jarvis
    r2 = client.post(
        "/agent/step",
        headers=AUTH_HEADERS,
        json={
            "goal": MARATHI_GOAL,
            "currentPackage": "com.android.intentresolver",
            "nodes": [
                {"index": 0, "text": "Share DSA_QB.pdf", "clickable": False},
                {"index": 1, "text": "Gmail", "clickable": True},
                {"index": 2, "text": "JARVIS", "clickable": True},
            ],
            "history": [
                {"step": 1, "package": "launcher", "action": "open_app", "reason": "Opened WhatsApp", "ok": True}
            ],
            "stepNumber": 2,
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["action"] == "share_to_jarvis"
    assert d2["node_index"] == 2
    assert len(fake.models.calls) == 2


def test_agent_step_non_whatsapp_gmail_to_notes_flow(tmp_path) -> None:
    canned = [
        json.dumps(
            {
                "action": "open_app",
                "target_app": "Gmail",
                "reason": "Opening Gmail to find the syllabus email...",
            }
        ),
        json.dumps(
            {
                "action": "tap_node",
                "node_index": 1,
                "reason": "Opening the syllabus email...",
            }
        ),
    ]
    client, _ = _make_client(tmp_path, canned)

    r1 = client.post(
        "/agent/step",
        headers=AUTH_HEADERS,
        json={
            "goal": "Open Gmail, copy the exam schedule email, and save it in Notes",
            "currentPackage": "com.android.launcher3",
            "nodes": [{"index": 0, "text": "Gmail", "clickable": True}],
            "stepNumber": 1,
        },
    )
    assert r1.status_code == 200
    assert r1.json()["action"] == "open_app"
    assert r1.json()["target_app"] == "Gmail"

    r2 = client.post(
        "/agent/step",
        headers=AUTH_HEADERS,
        json={
            "goal": "Open Gmail, copy the exam schedule email, and save it in Notes",
            "currentPackage": "com.google.android.gm",
            "nodes": [
                {"index": 0, "text": "Search in mail", "editable": True},
                {"index": 1, "text": "SY Exam Schedule", "clickable": True},
            ],
            "stepNumber": 2,
        },
    )
    assert r2.status_code == 200
    assert r2.json()["action"] == "tap_node"
    assert r2.json()["node_index"] == 1


def test_safety_blocklist_and_confirmation_gate(tmp_path) -> None:
    # Direct helper checks
    for pkg in (
        "com.google.android.apps.nbu.paisa.user",
        "com.phonepe.app",
        "net.one97.paytm",
        "in.org.npci.upiapp",
        "com.x8bit.bitwarden",
        "com.onepassword.android",
        "com.android.permissioncontroller",
    ):
        blocked, reason = is_blocked_package(pkg)
        assert blocked is True, f"Expected {pkg} to be blocked"
        assert reason

    assert is_blocked_package("com.android.settings", ["Manage Passwords", "Passkeys"])[0] is True
    assert is_blocked_open_target("Google Pay")[0] is True
    assert is_blocked_open_target("PhonePe")[0] is True
    assert is_blocked_open_target("WhatsApp")[0] is False
    assert check_irreversible_action("tap_node", label="Send")[0] is True
    assert check_irreversible_action("tap_node", label="Delete message")[0] is True
    assert check_irreversible_action("tap_node", label="Pay Now")[0] is True
    assert check_irreversible_action("tap_node", label="Open chat")[0] is False

    # Endpoint enforces blocklist without even calling Gemini
    client, fake = _make_client(
        tmp_path,
        [
            json.dumps({"action": "tap_node", "node_index": 0, "reason": "Tapping Send"}),
            json.dumps({"action": "open_app", "target_app": "PhonePe", "reason": "Opening PhonePe"}),
        ],
    )
    blocked_resp = client.post(
        "/agent/step",
        headers=AUTH_HEADERS,
        json={
            "goal": "Check my balance",
            "currentPackage": "com.phonepe.app",
            "nodes": [{"index": 0, "text": "UPI PIN"}],
            "stepNumber": 1,
        },
    )
    assert blocked_resp.status_code == 200
    assert blocked_resp.json()["blocked"] is True
    assert blocked_resp.json()["action"] == "done"
    assert len(fake.models.calls) == 0

    # Endpoint upgrades irreversible tap_node ("Send") -> confirm_action
    confirm_resp = client.post(
        "/agent/step",
        headers=AUTH_HEADERS,
        json={
            "goal": "Send hi to Rahul on WhatsApp",
            "currentPackage": "com.whatsapp",
            "nodes": [{"index": 0, "text": "Send", "clickable": True}],
            "stepNumber": 1,
        },
    )
    assert confirm_resp.status_code == 200
    assert confirm_resp.json()["action"] == "confirm_action"
    assert confirm_resp.json()["requires_confirmation"] is True

    # Endpoint blocks open_app("PhonePe")
    open_blocked = client.post(
        "/agent/step",
        headers=AUTH_HEADERS,
        json={
            "goal": "Open PhonePe",
            "currentPackage": "com.android.launcher3",
            "nodes": [],
            "stepNumber": 1,
        },
    )
    assert open_blocked.status_code == 200
    assert open_blocked.json()["blocked"] is True
    assert open_blocked.json()["action"] == "done"

    # Step cap enforced
    cap_resp = client.post(
        "/agent/step",
        headers=AUTH_HEADERS,
        json={
            "goal": "Scroll forever",
            "currentPackage": "com.android.chrome",
            "nodes": [],
            "stepNumber": 26,
            "maxSteps": 25,
        },
    )
    assert cap_resp.status_code == 200
    assert cap_resp.json()["action"] == "done"


def test_solve_document_7_marks_and_saves_session(tmp_path) -> None:
    sample_answer = (
        "Q1. Explain Stack and Queue with operations and applications (7 Marks)\n"
        "- Definition & LIFO/FIFO principle\n- Operations: push/pop, enqueue/dequeue\n"
        "- Time Complexity: O(1)\n- Example & Applications\n\n"
        "Q2. Explain Binary Search Tree insertion and deletion (7 Marks)\n"
        "- Definition & BST property\n- Insertion steps\n- Deletion 3 cases\n"
        "- Complexity: O(h)\n"
    )
    client, fake = _make_client(tmp_path, [sample_answer])

    assert extract_marks_weightage("each answer la 7 marks milale pahije") == 7

    resp = client.post(
        "/agent/solve_document",
        headers=AUTH_HEADERS,
        data={"instruction": MARATHI_GOAL, "source_name": "DSA_QB.pdf"},
        files={
            "file": (
                "DSA_QB.pdf",
                b"%PDF-1.4 sample binary question bank bytes",
                "application/pdf",
            )
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["marks_per_question"] == 7
    assert body["question_count"] == 2
    assert body["used_files_api"] is False
    assert body["session_id"].startswith("solve-")
    assert "Q1." in body["answer"] and "Q2." in body["answer"]

    # Confirm the solved Q&A was saved into chat session memory and can be opened immediately.
    sess_resp = client.get(f"/agent/session/{body['session_id']}/messages", headers=AUTH_HEADERS)
    assert sess_resp.status_code == 200
    msgs = sess_resp.json()["messages"]
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[1]["role"] == "assistant"
    assert "Stack and Queue" in msgs[1]["content"]
    assert len(fake.models.calls) == 1


def test_solve_document_large_pdf_uses_files_api(tmp_path) -> None:
    client, fake = _make_client(tmp_path, ["Q1. Large PDF Answer (7 Marks)\nDetailed answer."])
    large_pdf = b"%PDF-1.4 " + (b"X" * (GEMINI_INLINE_MAX_BYTES + 1024))
    resp = client.post(
        "/agent/solve_document",
        headers=AUTH_HEADERS,
        data={"instruction": "Answer every question for 7 marks each"},
        files={"file": ("big_qb.pdf", large_pdf, "application/pdf")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["used_files_api"] is True
    assert len(fake.files.uploaded) == 1
    assert fake.files.deleted == ["files/fake-large-pdf"]
