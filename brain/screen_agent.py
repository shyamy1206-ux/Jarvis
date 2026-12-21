"""Universal cross-app Android task planner ("See -> Think -> Act") & multi-document solver.

Provides:
- Hard safety guardrails (UPI/banking/payment/password-manager/security-installer blocklist
  and human confirmation gate for irreversible actions like Send/Pay/Delete/Submit).
- `ScreenAgentPlanner`: decides ONE atomic next UI action per screen using the configured
  Gemini model (supports English, Marathi, Hindi, Hinglish, Minglish across ANY app).
- `DocumentSolver`: accepts PDF / Office / image / plain-text uploads + instructions
  (e.g. "answer every question for 7 marks each"), routes small files inline or large PDFs
  through the Gemini Files API, writes structured exam-ready answers, and saves the result
  into `MemoryStore` under a chat session ID so Android can open that exact chat immediately.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import mimetypes
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from brain.config import Settings
from brain.language import detect_language
from brain.memory import MemoryStore

logger = logging.getLogger(__name__)

# Files larger than this are uploaded via the Gemini Files API instead of inline bytes.
GEMINI_INLINE_MAX_BYTES = 15 * 1024 * 1024
DEFAULT_MAX_STEPS = 25

# Hard blocklist substrings checked against foreground package names (lowercase).
BLOCKED_PACKAGE_SUBSTRINGS: tuple[str, ...] = (
    # UPI & Payment apps
    "com.google.android.apps.nbu.paisa",  # Google Pay
    "com.phonepe.app",
    "net.one97.paytm",
    "in.org.npci.upiapp",  # BHIM
    "com.mobikwik_new",
    "com.freecharge.android",
    "com.dreamplug.androidapp",  # CRED
    "com.amazon.mshop.android.shopping",  # only blocked if payment screen check hits below
    "com.paypal.android.p2pmobile",
    "in.amazon.mshop.android.shopping.pay",
    "com.razorpay",
    "com.bharatpe",
    "com.slice",
    "club.cred",
    "com.naviapp",
    "com.jupiter.money",
    "money.fi",
    "com.fi.money",
    # Indian & global banking apps
    "com.sbi.",
    "sbi.lotusintouch",  # YONO SBI
    "com.snapwork.hdfc",
    "com.hdfcbank.",
    "com.csam.icici.bank",
    "com.icicibank.",
    "com.axis.mobile",
    "com.msf.kbank.mobile",  # Kotak
    "com.bankofbaroda",
    "com.pnb.",
    "com.canara.",
    "com.unionbank.",
    "com.indusind.",
    "com.yesbank.",
    "com.federalbank",
    "com.idfcfirstbank",
    "com.bandhanbank",
    "com.rblbank",
    "com.standardchartered",
    "com.citibank",
    "com.hsbc.",
    # Password managers & authenticators
    "com.x8bit.bitwarden",
    "com.onepassword.android",
    "com.agilebits.onepassword",
    "com.lastpass.lpandroid",
    "com.dashlane",
    "keepass2android",
    "com.kunzisoft.keepass",
    "com.google.android.apps.authenticator2",
    "com.authy.authy",
    "com.duosecurity.duomobile",
    "com.azure.authenticator",
    "com.microsoft.authenticator",
    # Android security, installer, permission prompts
    "com.android.permissioncontroller",
    "com.google.android.permissioncontroller",
    "com.android.packageinstaller",
    "com.google.android.packageinstaller",
    "com.android.keychain",
    "com.android.credentialmanager",
    "com.google.android.gms.auth",
    "com.android.settings.password",
)

# Remove generic shopping package from hard package block; payment screens are checked by keyword.
_HARD_BLOCKED_PACKAGES: tuple[str, ...] = tuple(
    p for p in BLOCKED_PACKAGE_SUBSTRINGS if p != "com.amazon.mshop.android.shopping"
)

# Extra app-label / target-name tokens blocked on `open_app`.
BLOCKED_OPEN_APP_TOKENS: tuple[str, ...] = (
    "google pay",
    "gpay",
    "phonepe",
    "paytm",
    "bhim",
    "yono",
    "bitwarden",
    "1password",
    "lastpass",
    "dashlane",
    "authenticator",
    "netbanking",
    "hdfc bank",
    "icici bank",
    "sbi bank",
    "axis bank",
    "kotak bank",
    "cred",
)

# Irreversible / final action keywords requiring explicit human Allow / Deny confirmation.
IRREVERSIBLE_BUTTON_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(rf"\b{kw}\b", re.IGNORECASE)
    for kw in (
        "send",
        "pay",
        "pay now",
        "transfer",
        "delete",
        "remove",
        "post",
        "publish",
        "call",
        "buy",
        "buy now",
        "order",
        "place order",
        "uninstall",
        "submit",
        "checkout",
        "confirm payment",
        "proceed to pay",
    )
)

# Sensitive Android Settings sub-screen keywords.
SENSITIVE_SETTINGS_KEYWORDS: tuple[str, ...] = (
    "password",
    "passwords",
    "passkey",
    "screen lock",
    "fingerprint",
    "face unlock",
    "biometric",
    "security & privacy",
    "device admin",
    "credential",
    "payment method",
    "upi pin",
    "enter pin",
    "enter mpin",
)

AgentActionName = Literal[
    "open_app",
    "tap_node",
    "tap_xy",
    "type_text",
    "scroll",
    "back",
    "home",
    "share_to_jarvis",
    "ask_user",
    "confirm_action",
    "done",
]

ALLOWED_ACTIONS: frozenset[str] = frozenset(
    {
        "open_app",
        "tap_node",
        "tap_xy",
        "type_text",
        "scroll",
        "back",
        "home",
        "share_to_jarvis",
        "ask_user",
        "confirm_action",
        "done",
    }
)


class UiNode(BaseModel):
    """Compact accessibility node sent by Android."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    index: int
    text: str = ""
    desc: str = ""
    resource_id: str = Field(default="", alias="resourceId")
    class_name: str = Field(default="", alias="className")
    clickable: bool = False
    editable: bool = False
    scrollable: bool = False
    bounds: str = ""


class StepHistoryItem(BaseModel):
    """Short record of a previous automated step."""

    model_config = ConfigDict(extra="ignore")

    step: int = 0
    package: str = ""
    action: str = ""
    reason: str = ""
    ok: bool = True
    result: str = ""


class AgentStepRequest(BaseModel):
    """Input payload for POST /agent/step."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    goal: str = Field(..., min_length=1, max_length=2000)
    current_package: str = Field(default="", alias="currentPackage")
    nodes: list[UiNode] = Field(default_factory=list)
    screenshot_base64: str = Field(default="", alias="screenshotBase64")
    history: list[StepHistoryItem] = Field(default_factory=list)
    step_number: int = Field(default=1, ge=1, alias="stepNumber")
    max_steps: int = Field(default=DEFAULT_MAX_STEPS, ge=1, le=50, alias="maxSteps")
    session_id: str = Field(default="android-agent", alias="sessionId")
    shared_file_received: bool = Field(default=False, alias="sharedFileReceived")
    shared_file_name: str = Field(default="", alias="sharedFileName")


class AgentStepResponse(BaseModel):
    """Strict JSON output of POST /agent/step (one atomic action)."""

    action: AgentActionName
    target_app: str = ""
    node_index: int | None = None
    x: int | None = None
    y: int | None = None
    text: str = ""
    submit: bool = False
    direction: Literal["down", "up", "left", "right"] = "down"
    reason: str = ""
    requires_confirmation: bool = False
    blocked: bool = False
    block_reason: str = ""
    chat_session_id: str = ""
    used_fallback: bool = False


class SolveDocumentResponse(BaseModel):
    """Output payload for POST /agent/solve_document."""

    ok: bool = True
    session_id: str
    answer: str
    language: str = "en"
    question_count: int = 0
    marks_per_question: int | None = None
    source_name: str = ""
    used_files_api: bool = False
    used_fallback: bool = False


def is_blocked_package(package_name: str, screen_texts: list[str] | None = None) -> tuple[bool, str]:
    """Return (blocked, reason) for UPI, banking, wallet, password-manager, and security screens."""
    pkg = (package_name or "").strip().lower()
    if not pkg:
        return False, ""

    for prefix in _HARD_BLOCKED_PACKAGES:
        if prefix in pkg:
            return True, f"Blocked sensitive app ({package_name}) for UPI/banking/security safety."

    # Guard Android Settings when inside password, lock, biometric, or payment sub-screens.
    if pkg in {"com.android.settings", "com.samsung.android.settings", "com.miui.securitycenter"}:
        joined = " ".join(t.lower() for t in (screen_texts or []) if t)
        for kw in SENSITIVE_SETTINGS_KEYWORDS:
            if kw in joined:
                return True, f"Blocked sensitive Settings screen containing '{kw}'."

    return False, ""


def is_blocked_open_target(target: str) -> tuple[bool, str]:
    """Return (blocked, reason) if `open_app` targets a banking/payment/authenticator app."""
    low = (target or "").strip().lower()
    if not low:
        return False, ""
    blocked, reason = is_blocked_package(low)
    if blocked:
        return True, reason
    for token in BLOCKED_OPEN_APP_TOKENS:
        if token in low:
            return True, f"Refusing to open blocked payment/security app '{target}'."
    return False, ""


def check_irreversible_action(action: str, label: str = "", text: str = "") -> tuple[bool, str]:
    """Return (requires_confirm, reason) for final irreversible UI buttons."""
    if action not in {"tap_node", "tap_xy", "confirm_action"}:
        return False, ""
    if action == "confirm_action":
        return True, label or text or "Please confirm this action before proceeding."
    candidate = " ".join(part.strip() for part in (label, text) if part and part.strip())
    if not candidate:
        return False, ""
    for pat in IRREVERSIBLE_BUTTON_PATTERNS:
        m = pat.search(candidate)
        if m:
            return True, f"Confirmation required before tapping '{m.group(0)}' ({candidate[:60]})."
    return False, ""


def extract_marks_weightage(instruction: str) -> int | None:
    """Parse requested marks per question from English/Marathi/Hindi/Minglish instructions."""
    text = (instruction or "").lower()
    patterns = (
        r"\b(\d{1,2})\s*(?:marks?|mark|गुण|अंक)\b",
        r"\bfor\s+(\d{1,2})\s*(?:marks?|pts?|points?)\b",
        r"\bla\s+(\d{1,2})\s*(?:marks?|mark)\b",
    )
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 100:
                return val
    return None


def _strip_json_fences(raw: str) -> str:
    s = (raw or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
        s = re.sub(r"\s*```$", "", s)
    return s.strip()


def _parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = _strip_json_fences(raw)
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        data = json.loads(match.group(0))
        if isinstance(data, dict):
            return data
    raise ValueError("Planner model did not return a valid JSON object.")


def _compact_nodes_text(nodes: list[UiNode], max_nodes: int = 120) -> str:
    lines: list[str] = []
    for n in nodes[:max_nodes]:
        flags = "".join(
            ch
            for ch, active in (("C", n.clickable), ("E", n.editable), ("S", n.scrollable))
            if active
        )
        label = (n.text or "").replace("\n", " ").strip()
        desc = (n.desc or "").replace("\n", " ").strip()
        rid = (n.resource_id or "").split("/")[-1].strip()
        parts = [f"[{n.index}]"]
        if flags:
            parts.append(f"({flags})")
        if label:
            parts.append(f'text="{label[:90]}"')
        if desc and desc != label:
            parts.append(f'desc="{desc[:70]}"')
        if rid:
            parts.append(f"id={rid[:40]}")
        if n.bounds:
            parts.append(f"@{n.bounds}")
        lines.append(" ".join(parts))
    return "\n".join(lines) if lines else "(empty UI tree)"


AGENT_SYSTEM_PROMPT = """You are JARVIS's universal Android screen-agent planner ("See -> Think -> Act").
You work across ANY normal Android app (WhatsApp, Gmail, Chrome, Drive, Notes, Docs, Gemini app, YouTube, Instagram, PDF viewers, Files, etc.).
Understand goals in English, Marathi, Hindi, Hinglish, or Minglish (Romanized Marathi/Hindi + English).

Return STRICT JSON ONLY (no markdown, no explanation outside JSON) describing ONE next atomic action:
{
  "action": "open_app" | "tap_node" | "tap_xy" | "type_text" | "scroll" | "back" | "home" | "share_to_jarvis" | "ask_user" | "confirm_action" | "done",
  "target_app": "app name or package (for open_app)",
  "node_index": 0,
  "x": null,
  "y": null,
  "text": "text to type (for type_text)",
  "submit": false,
  "direction": "down" | "up" | "left" | "right",
  "reason": "short friendly progress status for the user (<= 12 words)",
  "requires_confirmation": false
}

Routing & Workflow Rules:
1. Choose ONLY ONE atomic action based on the CURRENT screen UI tree (and screenshot if provided).
2. If the user is not yet inside the needed app (e.g. launcher or wrong app), use `open_app` with the app name.
3. Prefer `tap_node` using the exact `index` from the UI tree over `tap_xy`. Only use `tap_xy` if the target is visible in the screenshot without a UI node.
4. Use `type_text` on an editable node (`node_index` + `text`; set `submit=true` when pressing Enter/Search should follow).
5. SMART DOCUMENT ROUTING:
   - If the user wants to grab a PDF/document/image/question-bank from App A and answer/summarize/solve it using Gemini/AI (unless they explicitly insist on typing inside the standalone Gemini app UI), find the document/message inside App A, tap the file/Share button, and choose `share_to_jarvis` when the Android Share Sheet shows "JARVIS" (or once the file preview/options show a Share button, tap Share first).
   - Once the Share Sheet is open and "JARVIS" is visible, output `action: "share_to_jarvis"` with the `node_index` of the JARVIS share target (or tap the Share icon first with `tap_node`).
6. NEVER interact with UPI, payment, banking, wallet, authenticator, or password-manager apps.
7. For irreversible final buttons (`Send`, `Pay`, `Transfer`, `Delete`, `Remove`, `Post`, `Publish`, `Call`, `Buy`, `Order`, `Uninstall`, `Submit`), use `action: "confirm_action"` with `node_index` and `requires_confirmation: true` instead of tapping directly.
8. When the goal is already complete (or `shared_file_received=true` and processing is handed off), return `action: "done"`.
"""


class ScreenAgentPlanner:
    """Calls the configured Gemini model to select one atomic UI action per step."""

    def __init__(self, *, settings: Settings, genai_client: Any | None = None) -> None:
        self.settings = settings
        self._client = genai_client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        from google import genai

        self._client = genai.Client(api_key=self.settings.gemini_api_key)
        return self._client

    def _build_user_prompt(self, req: AgentStepRequest) -> str:
        history_lines = [
            f"- Step {h.step}: [{h.package}] {h.action} ({'ok' if h.ok else 'failed'}) - {h.reason}"
            for h in req.history[-8:]
        ]
        history_text = "\n".join(history_lines) if history_lines else "(no previous steps)"
        shared_info = (
            f"Shared file already received by JARVIS: YES ({req.shared_file_name or 'document'})\n"
            if req.shared_file_received
            else ""
        )
        return (
            f"User Goal: {req.goal}\n"
            f"Step: {req.step_number}/{req.max_steps}\n"
            f"Current foreground package: {req.current_package or '(unknown)'}\n"
            f"{shared_info}"
            f"Previous steps:\n{history_text}\n\n"
            f"Current UI Nodes:\n{_compact_nodes_text(req.nodes)}\n\n"
            "Return ONLY the strict JSON object for the single next atomic action."
        )

    def _build_contents(self, req: AgentStepRequest) -> list[Any]:
        prompt_text = self._build_user_prompt(req)
        parts: list[Any] = [{"text": prompt_text}]
        if req.screenshot_base64:
            raw_b64 = req.screenshot_base64.strip()
            if "," in raw_b64 and raw_b64.startswith("data:"):
                raw_b64 = raw_b64.split(",", 1)[1]
            try:
                img_bytes = base64.b64decode(raw_b64, validate=False)
                if img_bytes:
                    try:
                        from google.genai import types

                        parts.append(types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"))
                    except Exception:  # noqa: BLE001
                        parts.append(
                            {"inline_data": {"mime_type": "image/jpeg", "data": raw_b64}}
                        )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Ignoring invalid screenshot_base64: %s", exc)
        return [{"role": "user", "parts": parts}]

    def decide_step(self, req: AgentStepRequest) -> AgentStepResponse:
        # 1. Hard step cap check.
        if req.step_number > req.max_steps:
            return AgentStepResponse(
                action="done",
                reason=f"Stopped after reaching max {req.max_steps} steps.",
                blocked=False,
            )

        # 2. Hard blocklist check on current foreground package & sensitive settings text.
        screen_texts = [t for n in req.nodes for t in (n.text, n.desc) if t]
        blocked, block_reason = is_blocked_package(req.current_package, screen_texts)
        if blocked:
            return AgentStepResponse(
                action="done",
                blocked=True,
                block_reason=block_reason,
                reason="Stopped for UPI/banking/security protection.",
            )

        # 3. Call configured Gemini model.
        try:
            client = self._get_client()
            contents = self._build_contents(req)
            try:
                from google.genai import types

                config = types.GenerateContentConfig(
                    system_instruction=AGENT_SYSTEM_PROMPT,
                    temperature=0.1,
                    response_mime_type="application/json",
                )
            except Exception:  # noqa: BLE001
                config = {
                    "system_instruction": AGENT_SYSTEM_PROMPT,
                    "temperature": 0.1,
                    "response_mime_type": "application/json",
                }
            response = client.models.generate_content(
                model=self.settings.gemini_model,
                contents=contents,
                config=config,
            )
            raw_text = getattr(response, "text", "") or ""
            data = _parse_json_object(raw_text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("ScreenAgentPlanner failed: %s", exc)
            return AgentStepResponse(
                action="ask_user",
                reason=f"Planner could not decide next step: {str(exc)[:100]}",
                used_fallback=True,
            )

        # 4. Normalize & validate action JSON.
        raw_action = str(data.get("action", "ask_user")).strip().lower()
        if raw_action not in ALLOWED_ACTIONS:
            raw_action = "ask_user"

        node_index_raw = data.get("node_index")
        node_index = int(node_index_raw) if isinstance(node_index_raw, (int, float)) and not isinstance(node_index_raw, bool) else None
        x_raw = data.get("x")
        y_raw = data.get("y")
        x = int(x_raw) if isinstance(x_raw, (int, float)) and not isinstance(x_raw, bool) else None
        y = int(y_raw) if isinstance(y_raw, (int, float)) and not isinstance(y_raw, bool) else None
        direction = str(data.get("direction", "down")).strip().lower()
        if direction not in {"down", "up", "left", "right"}:
            direction = "down"

        resp = AgentStepResponse(
            action=raw_action,  # type: ignore[arg-type]
            target_app=str(data.get("target_app", "") or "").strip(),
            node_index=node_index,
            x=x,
            y=y,
            text=str(data.get("text", "") or ""),
            submit=bool(data.get("submit", False)),
            direction=direction,  # type: ignore[arg-type]
            reason=str(data.get("reason", "") or "").strip() or f"Performing {raw_action}.",
            requires_confirmation=bool(data.get("requires_confirmation", False)),
            chat_session_id=str(data.get("chat_session_id", "") or "").strip(),
        )

        # 5. Enforce open_app blocklist.
        if resp.action == "open_app":
            app_blocked, app_block_reason = is_blocked_open_target(resp.target_app)
            if app_blocked:
                return AgentStepResponse(
                    action="done",
                    blocked=True,
                    block_reason=app_block_reason,
                    reason="Refused to open a payment or security app.",
                )

        # 6. Enforce human confirmation gate on irreversible target nodes.
        if resp.action == "tap_node" and resp.node_index is not None:
            target_node = next((n for n in req.nodes if n.index == resp.node_index), None)
            if target_node is not None:
                label = f"{target_node.text} {target_node.desc}".strip()
                needs_confirm, confirm_reason = check_irreversible_action(resp.action, label=label)
                if needs_confirm:
                    resp.action = "confirm_action"
                    resp.requires_confirmation = True
                    resp.reason = confirm_reason

        if resp.action == "confirm_action":
            resp.requires_confirmation = True

        return resp


class DocumentSolver:
    """Solves uploaded PDFs/images/Office docs/plain text with Gemini & saves into chat memory."""

    def __init__(
        self,
        *,
        settings: Settings,
        memory: MemoryStore,
        genai_client: Any | None = None,
    ) -> None:
        self.settings = settings
        self.memory = memory
        self._client = genai_client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        from google import genai

        self._client = genai.Client(api_key=self.settings.gemini_api_key)
        return self._client

    def _extract_office_or_text(self, raw_bytes: bytes, mime_type: str, filename: str) -> str | None:
        low_name = (filename or "").lower()
        if mime_type.startswith("text/") or low_name.endswith((".txt", ".md", ".csv", ".json")):
            return raw_bytes.decode("utf-8", errors="replace")
        if low_name.endswith(".docx") or "wordprocessingml" in mime_type:
            try:
                import docx  # type: ignore[import-not-found]

                doc = docx.Document(io.BytesIO(raw_bytes))
                return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
            except Exception:  # noqa: BLE001
                return None
        return None

    def solve(
        self,
        *,
        instruction: str,
        text_content: str = "",
        file_bytes: bytes | None = None,
        filename: str = "",
        mime_type: str = "",
        session_id: str = "",
        marks_per_question: int | None = None,
    ) -> SolveDocumentResponse:
        resolved_session = (session_id or "").strip() or f"solve-{uuid.uuid4().hex[:10]}"
        detected_marks = marks_per_question or extract_marks_weightage(instruction)
        marks_clause = (
            f"Target EXACTLY {detected_marks} marks per question (exam-ready depth: clear definition/intro, "
            "structured headings/bullet points, algorithm/steps/diagram-in-text where relevant, concrete example, "
            "time/space complexity or key advantages/applications, and a brief conclusion)."
            if detected_marks
            else "Match the exact marks weightage, depth, and format requested by the user."
        )
        lang_code = detect_language(instruction)

        prompt = (
            "You are JARVIS, an expert academic tutor and document solver.\n"
            f"User instruction: {instruction.strip()}\n"
            f"{marks_clause}\n\n"
            "Instructions:\n"
            "1. Extract EVERY question present in the attached document/image/text (do not skip any question).\n"
            "2. Number each question clearly (Q1, Q2, Q3, ...).\n"
            "3. Write well-structured, accurate, exam-ready answers matching the requested marks.\n"
            "4. If the document is in English, answer in clear English unless the user explicitly asks for Marathi/Hindi."
        )

        parts: list[Any] = [{"text": prompt}]
        used_files_api = False
        uploaded_file_ref: Any | None = None
        client = self._get_client()

        inferred_mime = (mime_type or "").strip()
        if not inferred_mime and filename:
            inferred_mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"

        if file_bytes:
            extracted_text = self._extract_office_or_text(file_bytes, inferred_mime, filename)
            if extracted_text is not None:
                parts.append({"text": f"Document content ({filename or 'text'}):\n{extracted_text}"})
            elif len(file_bytes) > GEMINI_INLINE_MAX_BYTES:
                # Large PDF / document: use Gemini Files API.
                suffix = Path(filename).suffix or ".pdf"
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    tmp.write(file_bytes)
                    tmp_path = tmp.name
                try:
                    uploaded_file_ref = client.files.upload(file=tmp_path)
                    parts.append(uploaded_file_ref)
                    used_files_api = True
                finally:
                    Path(tmp_path).unlink(missing_ok=True)
            else:
                effective_mime = inferred_mime or "application/pdf"
                try:
                    from google.genai import types

                    parts.append(types.Part.from_bytes(data=file_bytes, mime_type=effective_mime))
                except Exception:  # noqa: BLE001
                    parts.append(
                        {
                            "inline_data": {
                                "mime_type": effective_mime,
                                "data": base64.b64encode(file_bytes).decode("ascii"),
                            }
                        }
                    )

        if text_content and text_content.strip():
            parts.append({"text": f"Additional text / questions:\n{text_content.strip()}"})

        if len(parts) == 1:
            raise ValueError("Provide a file upload or text content to solve.")

        model_name = self.settings.gemini_deep_model or self.settings.gemini_model
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=[{"role": "user", "parts": parts}],
            )
            answer_text = (getattr(response, "text", "") or "").strip()
        finally:
            if uploaded_file_ref is not None:
                try:
                    name = getattr(uploaded_file_ref, "name", None)
                    if name and hasattr(client.files, "delete"):
                        client.files.delete(name=name)
                except Exception:  # noqa: BLE001
                    pass

        if not answer_text:
            raise RuntimeError("Gemini returned an empty answer for the document.")

        # Estimate number of questions answered.
        q_matches = re.findall(r"(?m)^\s*(?:#+\s*)?(?:\*\*)?(?:Q(?:uestion)?\s*\.?\s*\d+)", answer_text, re.IGNORECASE)
        question_count = len(q_matches)

        # Save user prompt + solved answers into active chat session memory (SQLite / Neon Postgres).
        source_label = filename or "shared text"
        self.memory.add_message(
            resolved_session,
            "user",
            f"[{source_label}] {instruction.strip()}",
            language=lang_code,
        )
        self.memory.add_message(
            resolved_session,
            "assistant",
            answer_text,
            language=lang_code,
        )

        return SolveDocumentResponse(
            ok=True,
            session_id=resolved_session,
            answer=answer_text,
            language=lang_code.value if hasattr(lang_code, "value") else str(lang_code),
            question_count=question_count,
            marks_per_question=detected_marks,
            source_name=source_label,
            used_files_api=used_files_api,
            used_fallback=False,
        )
