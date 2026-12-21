"""FastAPI application for JARVIS Brain server."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from brain.a2a_client import A2AClient
from brain.a2a_server import A2APeerRegistry, create_a2a_router
from brain.ambient_presence import AmbientPresenceManager
from brain.app_settings import AppSettingsStore, build_local_android_pairing
from brain.ar_hologram import ARHologramManager, list_glb_models, resolve_glb_model_path
from brain.auth import (
    AuthPrincipal,
    ROLE_OWNER,
    ROLE_ROOMMATE_GUEST,
    authenticate_websocket,
    get_auth_principal,
    require_http_auth,
    require_owner_auth,
    require_owner_or_local_dashboard,
    verify_websocket_auth,
)
from brain.backup import create_backup_zip
from brain.cad_fabricator import CADFabricator, list_cad_parts, resolve_cad_part_file
from brain.config import Settings, get_settings
from brain.dashboard_hub import (
    DashboardApproval,
    DashboardEventHub,
    list_safe_glb_models,
    resolve_safe_glb_path,
)
from brain.devices import PairedDeviceRegistry
from brain.diagnostics import run_system_diagnostics
from brain.discovery import JarvisMDNSAdvertiser
from brain.expressive_tts import ExpressiveTTSEngine, ExpressiveTTSError, VoiceCloneConsentError
from brain.field_mode import FieldModeManager
from brain.focus_sense import FocusSenseEngine
from brain.gemini_router import GeminiRouter
from brain.graph_memory import TemporalGraphMemory
from brain.hud_formatter import HudEventHub
from brain.iot_mqtt import MQTTBridge
from brain.knowledge_base import ProjectKnowledgeBase
from brain.live_bridge import LiveBridgeSession, resolve_live_model
from brain.llm import ALL_VOICE_TOOL_SPECS, ROOMMATE_GUEST_ALLOWED_TOOLS, VoiceLLMAgent
from brain.planner import MAX_PLAN_STEPS, TaskPlanner
from brain.skills_manager import SkillsManager
from brain.mcp_bridge import MCPBridgeHub
from brain.mcp_manager import MCPClientManager
from brain.meeting_scribe import MeetingScribe
from brain.memory import MemoryStore
from brain.memory_maintenance import MemoryMaintenance
from brain.routines import RoutineManager, try_parse_routine_command
from brain.notifications import NotificationTriageEngine
from brain.ntfy_bridge import NtfyBridge, generate_ntfy_topic, is_weak_ntfy_topic
from brain.ppt_routes import create_ppt_router
from brain.overnight import OvernightEngine
from brain.personas import PersonaManager
from brain.proactive import ProactiveEngine
from brain.qr_svg import build_svg_qr_data_uri
from brain.safety import OneTimeApprovalTokenStore
from brain.robot_bridge import (
    RobotBridge,
    RobotEmergencyStopError,
    RobotSafetyError,
    is_emergency_stop_utterance,
)
from brain.router import MultiDeviceRouter
from brain.sandbox import CodeSandbox
from brain.sarvam_stt import SarvamSTTClient, SarvamSTTError
from brain.sarvam_tts import SarvamTTSClient, SarvamTTSError
from brain.screen_agent import (
    AgentStepRequest,
    AgentStepResponse,
    DocumentSolver,
    ScreenAgentPlanner,
    SolveDocumentResponse,
)
from brain.scheduler import ReminderScheduler
from brain.speaker_id import SpeakerIDEngine, SpeakerIdentity
from brain.study_coach import StudyCoach
from brain.swarm_cluster import SwarmClusterManager, SwarmNodeConfig
from brain.team import TeamManager
from brain.telemetry import TraceLogger, estimate_tokens, redact_secrets
from brain.time_travel import TimeTravelWorkflowEngine
from brain.vision_camera import CameraVisionProcessor
from brain.workers import BackgroundJobManager
from brain.tools_registry import create_default_safety_gate
from brain.voice import (
    ensure_wav_bytes,
    get_wav_duration_seconds,
    synthesize_speech,
    transcribe_audio,
    transcribe_audio_with_meta,
)
from pc_agent.autostart import (
    is_autostart_enabled,
    is_autostart_supported,
    set_autostart_enabled,
)
from pc_agent.computer_use import EmergencyStopFlag
from pc_agent.gestures import GestureController
from pc_agent.quick_bar import build_quick_action_prompt, detect_clipboard_secret
from pc_agent.updater import check_for_updates
from brain.resilience import wrap_untrusted_text
from shared.app_paths import (
    get_app_data_dir,
    get_backups_dir,
    get_logs_dir,
    get_project_files_dir,
    get_resource_path,
    get_skills_dir,
    is_packaged,
)
from shared.protocol import (
    CommandRequest,
    CommandResponse,
    ConfirmationDecisionRequest,
    DeviceInfo,
    LanguageCode,
    MessageType,
    ToolExecutionResult,
    WSFrame,
)
from shared.backup_manager import export_brain_backup, restore_brain_backup
from shared.safety import ToolTier, build_approval_preview

logger = logging.getLogger(__name__)


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2500)
    language: LanguageCode = LanguageCode.EN
    speaker: str | None = None
    codec: str | None = None


class FactRequest(BaseModel):
    key: str = Field(..., min_length=1, max_length=120)
    value: str = Field(..., min_length=1, max_length=2000)
    category: str = Field(default="general", max_length=80)


class FileTransferRequest(BaseModel):
    source_device: str = Field(..., min_length=1, max_length=120)
    target_device: str = Field(..., min_length=1, max_length=120)
    filename: str = Field(..., min_length=1, max_length=500)
    confirmed: bool = False


class JoinTeamRequest(BaseModel):
    device_name: str = Field(..., min_length=1, max_length=120)
    owner_name: str = Field(..., min_length=1, max_length=120)
    timeout_seconds: float = Field(default=30.0, ge=0.05, le=120.0)


class JoinDecisionRequest(BaseModel):
    approved: bool


class PauseDeviceRequest(BaseModel):
    paused: bool


class ConsentDecisionRequest(BaseModel):
    approved: bool


class GestureModeRequest(BaseModel):
    enabled: bool


class PersonaRequest(BaseModel):
    mode: str = Field(..., min_length=1, max_length=60)


class VoicePresetRequest(BaseModel):
    preset: str = Field(..., min_length=1, max_length=40)


class ExpressiveTTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    language: str = Field(default="en-IN", max_length=20)
    preset: str | None = Field(default=None, max_length=40)
    mood: str | None = Field(default=None, max_length=40)
    is_alert: bool = False
    caption: str | None = Field(default=None, max_length=400)


class QuickBarRequest(BaseModel):
    action: str = Field(default="explain", max_length=40)
    text: str = Field(..., min_length=1, max_length=8000)
    custom_question: str = Field(default="", max_length=500)
    target_language: str = Field(default="mr", max_length=10)


class FieldModeRequest(BaseModel):
    enabled: bool
    ip_override: str | None = None


class SkillToggleRequest(BaseModel):
    approved: bool


class TeamMemoryRequest(BaseModel):
    key: str = Field(..., min_length=1, max_length=120)
    value: str = Field(..., min_length=1, max_length=2000)
    category: str = Field(default="project", max_length=80)
    owner_name: str = Field(default="team", max_length=120)


class RoutineStepModel(BaseModel):
    tool: str = Field(..., min_length=1, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    target: str = Field(default="brain", max_length=40)


class RoutineCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)
    steps: list[RoutineStepModel] = Field(..., min_length=1)
    overwrite: bool = False


class RoutineUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    steps: list[RoutineStepModel] | None = None


class MemoryPinRequest(BaseModel):
    pinned: bool


class ReminderDismissRequest(BaseModel):
    title: str = Field(default="", max_length=200)


class ARProjectRequest(BaseModel):
    description: str = Field(..., min_length=1, max_length=500)
    model_filename: str | None = Field(default=None, max_length=200)


class ARCommandRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=300)


class TelemetryIngestRequest(BaseModel):
    topic: str = Field(..., min_length=1, max_length=200)
    payload: str | int | float | dict[str, Any]


class RobotMoveRequest(BaseModel):
    direction: str = Field(..., min_length=1, max_length=40)
    speed_pct: float = Field(default=25.0)
    duration_sec: float = Field(default=1.0)
    confirmed: bool = False
    clamp: bool = True


class RobotServoRequest(BaseModel):
    joint_name: str = Field(..., min_length=1, max_length=40)
    angle_deg: float
    confirmed: bool = False
    clamp: bool = True


class RobotEmergencyStopRequest(BaseModel):
    reason: str = Field(default="Emergency stop triggered", max_length=200)
    source: str = Field(default="api", max_length=40)


class RobotLabModeRequest(BaseModel):
    enabled: bool
    duration_sec: float | None = Field(default=None, gt=0.0, le=300.0)


class PresenceMockRequest(BaseModel):
    state: str = Field(default="empty", max_length=20)
    distance_cm: int = Field(default=0, ge=0, le=600)
    stillness_confidence: int | None = Field(default=None, ge=0, le=100)


class NotificationIngestRequest(BaseModel):
    app_name: str = Field(..., min_length=1, max_length=80)
    title: str = Field(default="", max_length=100)
    short_snippet: str = Field(default="", max_length=500)
    timestamp: float | int | str | None = None
    package_name: str = Field(default="", max_length=140)
    language: str = Field(default="en", max_length=16)


class NotificationSummaryRequest(BaseModel):
    language: str = Field(default="en", max_length=16)
    mark_summarized: bool = False


class StudyQuizStartRequest(BaseModel):
    topic: str | None = Field(default=None, max_length=120)
    max_questions: int = Field(default=5, ge=1, le=20)
    language: str = Field(default="en", max_length=16)


class StudyQuizAnswerRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=64)
    answer: str = Field(..., max_length=2000)
    rating: str | int | None = None


class StudyGenerateRequest(BaseModel):
    topic: str = Field(..., min_length=1, max_length=120)
    count: int = Field(default=5, ge=1, le=20)
    language: str = Field(default="en", max_length=16)
    scope: str = Field(default="personal", max_length=20)


class HudModeRequest(BaseModel):
    mode: str = Field(..., min_length=1, max_length=40)


class HudGuideRequest(BaseModel):
    title: str = Field(default="Guide", max_length=80)
    steps: list[str] = Field(..., min_length=1, max_length=50)
    start_index: int = Field(default=0, ge=0)
    activate: bool = True


class HudPushRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    kind: str = Field(default="reply", max_length=32)
    title: str = Field(default="Notification", max_length=80)
    source_language: str | None = Field(default=None, max_length=16)
    target_language: str = Field(default="en", max_length=16)
    translated_text: str | None = Field(default=None, max_length=2000)
    priority: str = Field(default="normal", max_length=24)
    is_urgent: bool = False


class HudVoiceCommandRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=200)


class SwarmModeRequest(BaseModel):
    mode: str = Field(..., min_length=1, max_length=40)


class SwarmNodeRequest(BaseModel):
    node_id: str = Field(..., min_length=1, max_length=80)
    label: str = Field(default="", max_length=120)
    owner: str = Field(default="", max_length=120)
    host: str = Field(..., min_length=1, max_length=120)
    port: int = Field(default=50052, ge=1, le=65535)
    health_port: int = Field(default=50053, ge=1, le=65535)
    max_memory_mb: int = Field(default=8192, ge=512, le=524288)
    enabled: bool = True


class FocusToggleRequest(BaseModel):
    enabled: bool


class FocusHrIngestRequest(BaseModel):
    topic: str = Field(default="project/wearable/hr", max_length=120)
    bpm: float | None = None
    payload: str | int | float | dict[str, Any] | None = None


class WorkflowStartRequest(BaseModel):
    goal: str = Field(..., min_length=1, max_length=1000)
    thread_id: str | None = Field(default=None, max_length=120)
    context: dict[str, Any] = Field(default_factory=dict)


class WorkflowReplayRequest(BaseModel):
    checkpoint_id: str = Field(..., min_length=1, max_length=200)


class WorkflowForkRequest(BaseModel):
    step_number: int = Field(..., ge=1, le=4)
    correction_text: str = Field(..., min_length=1, max_length=1000)
    parent_branch_id: str | None = Field(default=None, max_length=200)


class WorkflowApprovalRequest(BaseModel):
    approved: bool
    branch_id: str | None = Field(default=None, max_length=200)


class MeetingStartRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)


class AppSettingsUpdateRequest(BaseModel):
    setup_completed: bool | None = None
    ai_brain_mode: str | None = Field(default=None, max_length=20)
    gemini_api_key: str | None = Field(default=None, max_length=300)
    sarvam_api_key: str | None = Field(default=None, max_length=300)
    clear_gemini_api_key: bool = False
    clear_sarvam_api_key: bool = False
    regenerate_auth_token: bool = False
    gemini_model: str | None = Field(default=None, max_length=120)
    gemini_live_model: str | None = Field(default=None, max_length=120)
    store_interactions: bool | None = None
    sarvam_tts_speaker: str | None = Field(default=None, max_length=80)
    always_speak_replies: bool | None = None
    quiet_mode: bool | None = None
    ask_before_lock_sleep: bool | None = None
    ollama_base_url: str | None = Field(default=None, max_length=200)
    ollama_model: str | None = Field(default=None, max_length=120)
    preferred_languages: list[str] | None = None
    personality_mode: str | None = Field(default=None, max_length=60)
    features: dict[str, bool] | None = None
    launch_at_startup: bool | None = None
    proactive_briefing_enabled: bool | None = None
    briefing_time: str | None = Field(default=None, max_length=10)
    dnd_enabled: bool | None = None
    dnd_start: str | None = Field(default=None, max_length=10)
    dnd_end: str | None = Field(default=None, max_length=10)
    ntfy_enabled: bool | None = None
    ntfy_server_url: str | None = Field(default=None, max_length=256)
    ntfy_topic: str | None = Field(default=None, max_length=128)
    ntfy_token: str | None = Field(default=None, max_length=256)
    ntfy_callback_base_url: str | None = Field(default=None, max_length=256)
    generate_ntfy_topic: bool = False
    clear_ntfy_topic: bool = False
    clear_ntfy_token: bool = False


class AutostartUpdateRequest(BaseModel):
    enabled: bool


class MCPPluginUpdateRequest(BaseModel):
    enabled: bool | None = None
    read_only_lock: bool | None = None


def create_app(
    *,
    settings: Settings | None = None,
    genai_client: Any | None = None,
    stt_client: SarvamSTTClient | None = None,
    tts_client: SarvamTTSClient | None = None,
    voice_agent: VoiceLLMAgent | None = None,
    device_registry: PairedDeviceRegistry | None = None,
    team_manager: TeamManager | None = None,
    mcp_bridge: MCPBridgeHub | None = None,
    mcp_manager: MCPClientManager | None = None,
    speaker_id_engine: SpeakerIDEngine | None = None,
    knowledge_base: ProjectKnowledgeBase | None = None,
    worker_manager: BackgroundJobManager | None = None,
    camera_vision: CameraVisionProcessor | None = None,
    gesture_controller: GestureController | None = None,
    mqtt_bridge: MQTTBridge | None = None,
    computer_use_stop_flag: EmergencyStopFlag | None = None,
    meeting_scribe: MeetingScribe | None = None,
    skills_manager: SkillsManager | None = None,
    graph_memory: TemporalGraphMemory | None = None,
    a2a_peer_registry: A2APeerRegistry | None = None,
    expressive_tts: ExpressiveTTSEngine | None = None,
    ar_hologram_manager: ARHologramManager | None = None,
    overnight_engine: OvernightEngine | None = None,
    notification_engine: NotificationTriageEngine | None = None,
    hud_hub: HudEventHub | None = None,
    ambient_presence: AmbientPresenceManager | None = None,
    swarm_manager: SwarmClusterManager | None = None,
    study_coach: StudyCoach | None = None,
    cad_fabricator: CADFabricator | None = None,
    telemetry_logger: TraceLogger | None = None,
    focus_sense_engine: FocusSenseEngine | None = None,
    proactive_engine: ProactiveEngine | None = None,
    robot_bridge: RobotBridge | None = None,
    time_travel_engine: TimeTravelWorkflowEngine | None = None,
    app_settings_store: AppSettingsStore | None = None,
    routine_manager: RoutineManager | None = None,
    memory_maintenance_engine: MemoryMaintenance | None = None,
    ntfy_bridge: NtfyBridge | None = None,
    approval_token_store: OneTimeApprovalTokenStore | None = None,
) -> FastAPI:
    """Create and configure the JARVIS Brain FastAPI app."""
    cfg = settings or get_settings()
    settings_store = app_settings_store or AppSettingsStore(database_url=cfg.database_url)
    if app_settings_store is not None or is_packaged():
        settings_store.apply_to_runtime_settings(cfg, prefer_env=not is_packaged())
        if is_packaged() and not cfg.jarvis_auth_token:
            cfg.jarvis_auth_token = settings_store.ensure_auth_token()
    safety_gate = create_default_safety_gate()
    registry = device_registry or PairedDeviceRegistry.from_json_file(cfg.jarvis_devices_config)
    device_hub = MultiDeviceRouter(registry)
    memory = MemoryStore(cfg.jarvis_db_path, database_url=cfg.database_url)
    team = team_manager or TeamManager(cfg.jarvis_db_path)
    dashboard = DashboardEventHub(max_activity=20)
    mcp_hub = mcp_bridge or MCPBridgeHub(config_path="mcp_servers.json")
    mcp_mgr = mcp_manager or MCPClientManager(
        config_path="mcp_servers.json",
        safety_gate=safety_gate,
    )
    speaker_id = speaker_id_engine or SpeakerIDEngine(
        cfg.jarvis_db_path,
        model_path=cfg.speaker_model_path,
        similarity_threshold=cfg.speaker_similarity_threshold,
    )
    kb = knowledge_base or ProjectKnowledgeBase(
        cfg.jarvis_db_path,
        ollama_base_url=cfg.ollama_base_url,
        embed_model=cfg.ollama_embed_model,
    )
    async def _on_job_complete(evt: dict[str, Any]) -> None:
        await dashboard.broadcast("job_update", evt)

    workers = worker_manager or BackgroundJobManager(
        cfg.jarvis_db_path,
        shared_dir=cfg.jarvis_shared_dir,
        knowledge_base=kb,
        memory_store=memory,
        on_complete=_on_job_complete,
        is_paused_fn=lambda owner: any(
            d.owner_name.lower() == owner.lower() and d.is_paused for d in team.list_devices()
        ),
    )
    cam_vision = camera_vision or CameraVisionProcessor(
        cfg,
        shared_dir=cfg.jarvis_shared_dir,
        is_device_paused_fn=lambda dev_name: bool(
            (d := team.get_device(dev_name)) and d.is_paused
        ),
    )
    scheduler = ReminderScheduler(
        cfg.jarvis_db_path,
        database_url=cfg.database_url,
        is_device_paused_fn=lambda dev_name: bool(
            (d := team.get_device(dev_name)) and d.is_paused
        ),
    )
    router = GeminiRouter(
        settings=cfg,
        memory=memory,
        safety_gate=safety_gate,
        device_hub=device_hub,
        genai_client=genai_client,
    )
    stt = stt_client or SarvamSTTClient(cfg)
    tts = tts_client or SarvamTTSClient(cfg)
    loop_ref: dict[str, asyncio.AbstractEventLoop | None] = {"loop": None}

    def _schedule_coro(coro: Any) -> None:
        loop = loop_ref["loop"]
        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(coro, loop)
        else:
            coro.close()

    async def _resolve_pending_from_gesture(approved: bool) -> dict[str, Any]:
        pending_items = dashboard.list_approvals()
        if pending_items:
            target = pending_items[0]
            aid = str(target["approval_id"])
            res = await dashboard_resolve_approval(aid, ConsentDecisionRequest(approved=approved))
            return {"ok": True, "approval_id": aid, "approved": approved, "result": res}

        # Fall back to active VoiceLLMAgent pending confirmation if not queued on dashboard
        for sid, act in list(v_agent.confirmations._pending.items()):  # noqa: SLF001
            word = "yes" if approved else "no"
            llm_res = await v_agent.generate_reply(word, session_id=sid)
            await dashboard.add_activity(
                user_text=f"[Gesture {'Thumbs_Up' if approved else 'Thumbs_Down'}] {act.tool_name}",
                assistant_text=llm_res.assistant_text,
                device=act.target,
                tools=[t.get("name", "") for t in llm_res.tool_calls if t.get("name")],
                language=llm_res.detected_language.value,
                status="error" if llm_res.error else "completed",
            )
            return {
                "ok": True,
                "confirmation_id": act.confirmation_id,
                "approved": approved,
                "assistant_text": llm_res.assistant_text,
            }
        return {"ok": False, "error": "No pending confirmation to resolve."}

    gestures = gesture_controller or GestureController(
        on_pause_or_cancel_audio=lambda: (
            _schedule_coro(dashboard.broadcast("cancel_audio", {"reason": "gesture_open_palm"})),
            {"ok": True, "action": "pause_or_cancel_audio"},
        )[1],
        on_confirm_pending=lambda: (
            _schedule_coro(_resolve_pending_from_gesture(True)),
            {"ok": True, "action": "confirm_pending"},
        )[1],
        on_reject_pending=lambda: (
            _schedule_coro(_resolve_pending_from_gesture(False)),
            {"ok": True, "action": "reject_pending"},
        )[1],
        on_state_change=lambda active, detail: _schedule_coro(
            dashboard.set_gesture_mode(active, detail=detail)
        ),
    )

    async def _toggle_gesture_mode(enabled: bool) -> dict[str, Any]:
        res = gestures.set_enabled(enabled)
        await dashboard.set_gesture_mode(
            bool(res.get("camera_active")),
            detail=str(res.get("error") or ("Webcam active" if res.get("camera_active") else "Gesture mode off")),
            last_action=str(res.get("last_action") or ""),
        )
        return res

    hud = hud_hub or HudEventHub()

    async def _broadcast_sensor_alert(spoken: str, evt: dict[str, Any]) -> None:
        await dashboard.broadcast("sensor_alert", {"spoken_message": spoken, **evt})
        await hud.push_sensor_alert(spoken, evt)

    mqtt = mqtt_bridge or MQTTBridge(
        cfg,
        on_alert=lambda spoken, evt: _schedule_coro(_broadcast_sensor_alert(spoken, evt)),
        on_reading=lambda reading: _schedule_coro(
            dashboard.publish_telemetry(reading)
        ),
    )
    if mqtt_bridge is not None and mqtt._on_alert is None:  # noqa: SLF001
        mqtt._on_alert = lambda spoken, evt: _schedule_coro(  # noqa: SLF001
            _broadcast_sensor_alert(spoken, evt)
        )
    if mqtt_bridge is not None and mqtt._on_reading is None:  # noqa: SLF001
        mqtt._on_reading = lambda reading: _schedule_coro(  # noqa: SLF001
            dashboard.publish_telemetry(reading)
        )

    robot = robot_bridge or RobotBridge(
        cfg,
        mqtt_bridge=mqtt,
        on_state_change=lambda evt_type, payload: _schedule_coro(
            dashboard.broadcast(evt_type, payload)
        ),
    )
    if robot_bridge is not None and robot._on_state_change is None:  # noqa: SLF001
        robot._on_state_change = lambda evt_type, payload: _schedule_coro(  # noqa: SLF001
            dashboard.broadcast(evt_type, payload)
        )

    scribe = meeting_scribe or MeetingScribe(
        shared_dir=cfg.jarvis_shared_dir,
        speaker_id=speaker_id,
        memory_store=memory,
        scheduler=scheduler,
        announce_fn=lambda msg: dashboard.broadcast("meeting_notice", {"spoken_message": msg}),
        on_recording_state=lambda rec, title: dashboard.set_meeting_state(rec, title),
    )
    personas = PersonaManager(cfg.jarvis_db_path)
    tts_expressive = expressive_tts or ExpressiveTTSEngine(
        cfg,
        db_path=cfg.jarvis_db_path,
        sarvam_tts_client=tts,
    )
    sandbox = CodeSandbox(shared_dir=cfg.jarvis_shared_dir)
    cad_fab = cad_fabricator or CADFabricator(
        shared_dir=cfg.jarvis_shared_dir,
        settings=cfg,
        genai_client=genai_client,
        sandbox=sandbox,
    )
    field_mode = FieldModeManager(port=cfg.server_port)
    skills = skills_manager or SkillsManager(
        skills_dir=str(get_skills_dir()) if is_packaged() else "skills",
        registered_tools=ALL_VOICE_TOOL_SPECS.keys(),
        tool_tiers={k: v.safety_level for k, v in ALL_VOICE_TOOL_SPECS.items()},
    )
    graph = graph_memory or TemporalGraphMemory(
        cfg.jarvis_db_path,
        backend=cfg.graph_backend,
    )
    a2a_peers = a2a_peer_registry or A2APeerRegistry.from_json_file("a2a_peers.json")
    a2a_client = A2AClient(a2a_peers)
    telemetry = telemetry_logger or TraceLogger(
        cfg.jarvis_db_path,
        otel_enabled=cfg.otel_enabled,
        otel_service_name=cfg.otel_service_name,
        otel_exporter_endpoint=cfg.otel_exporter_otlp_endpoint,
        free_tier_daily_tokens=cfg.free_tier_daily_tokens,
        extra_secrets=[
            cfg.gemini_api_key,
            cfg.sarvam_api_key,
            cfg.jarvis_auth_token,
            cfg.hass_token,
        ],
        env_file=".env",
    )
    swarm = swarm_manager or SwarmClusterManager(
        config_path="swarm_nodes.json",
        ollama_model=cfg.ollama_model,
        cloud_model=cfg.gemini_model,
        default_mode="cloud" if cfg.gemini_api_key else "local",
        on_state_change=lambda st: _schedule_coro(dashboard.broadcast("swarm_state", st)),
    )
    async def _on_overnight_update(evt: dict[str, Any]) -> None:
        await dashboard.broadcast("overnight_update", evt)

    overnight = overnight_engine or OvernightEngine(
        cfg.jarvis_db_path,
        shared_dir=cfg.jarvis_shared_dir,
        max_steps=cfg.overnight_max_steps,
        max_minutes=cfg.overnight_max_minutes,
        on_update=_on_overnight_update,
    )

    ar_hologram = ar_hologram_manager or ARHologramManager(
        settings=cfg,
        genai_client=genai_client,
        broadcast_fn=dashboard.broadcast,
        sensor_reader_fn=lambda: mqtt.get_sensor_readings("project/sensors/#"),
    )

    async def _run_room_idle_scene(rule_cfg: dict[str, Any]) -> None:
        from brain.home_assistant import HomeAssistantError, HomeAssistantTVController

        actions: list[dict[str, Any]] = []
        tv_entity = str(rule_cfg.get("idle_tv_entity") or "").strip()
        if tv_entity:
            ha_tv = HomeAssistantTVController(cfg)
            try:
                res = await ha_tv.tv_power(tv_entity, "turn_off")
                actions.append({"entity_id": tv_entity, "result": res})
            except HomeAssistantError as exc:
                logger.warning("Room idle TV turn_off skipped: %s", exc)
                actions.append({"entity_id": tv_entity, "error": str(exc)})

        light_entity = str(rule_cfg.get("idle_light_entity") or "").strip().lower()
        if light_entity and (light_entity.startswith("light.") or light_entity.startswith("switch.")):
            if cfg.hass_mock:
                actions.append({"entity_id": light_entity, "state": "off", "mock": True})
            elif cfg.hass_url and cfg.hass_token:
                domain = light_entity.split(".", 1)[0]
                try:
                    import httpx

                    async with httpx.AsyncClient(timeout=8.0) as client:
                        resp = await client.post(
                            f"{cfg.hass_url.rstrip('/')}/api/services/{domain}/turn_off",
                            headers={
                                "Authorization": f"Bearer {cfg.hass_token}",
                                "Content-Type": "application/json",
                            },
                            json={"entity_id": light_entity},
                        )
                        actions.append({"entity_id": light_entity, "ok": resp.status_code < 400})
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Room idle light turn_off failed: %s", exc)
                    actions.append({"entity_id": light_entity, "error": str(exc)})

        await dashboard.broadcast(
            "presence_idle_scene",
            {"scene": rule_cfg.get("idle_scene_name", "room_idle"), "actions": actions},
        )

    presence = ambient_presence or AmbientPresenceManager(
        cfg,
        on_greeting=lambda evt: _schedule_coro(dashboard.broadcast("presence_greeting", evt)),
        on_silent_notification=lambda evt: _schedule_coro(
            dashboard.broadcast("silent_notification", evt)
        ),
        on_mic_pause=lambda paused, reason: _schedule_coro(
            dashboard.broadcast("mic_listener_state", {"paused": paused, "reason": reason})
        ),
        on_room_idle_scene=lambda rule_cfg: _schedule_coro(_run_room_idle_scene(rule_cfg)),
        on_state_change=lambda snap: _schedule_coro(dashboard.broadcast("presence_update", snap)),
    )
    async def _broadcast_urgent_notification(spoken: str, evt: dict[str, Any]) -> None:
        await dashboard.broadcast("speak_alert", {"spoken_message": spoken, "notification": evt})
        title = str(evt.get("title") or evt.get("app_name") or "URGENT")
        await hud.push_notification(
            spoken,
            title=title,
            priority=str(evt.get("priority") or "URGENT"),
            is_urgent=True,
            source="notification_m33",
        )

    notifications = notification_engine or NotificationTriageEngine(
        cfg.jarvis_db_path,
        rules_path=cfg.notification_rules_path,
        is_paused_fn=lambda: any(
            d.is_paused for d in team.list_devices() if d.device_name.lower() in {"pc", "host", "laptop"}
        ),
        on_speak_urgent=lambda spoken, evt: _schedule_coro(
            _broadcast_urgent_notification(spoken, evt)
        ),
        on_dashboard_highlight=lambda evt: _schedule_coro(
            dashboard.add_urgent_notification(evt)
        ),
    )
    focus_sense = focus_sense_engine or FocusSenseEngine(
        cfg,
        rules_path=cfg.focus_rules_path,
        notification_engine=notifications,
        on_fatigue_nudge=lambda evt: _schedule_coro(
            dashboard.broadcast("focus_fatigue_nudge", evt)
        ),
        on_state_change=lambda snap: _schedule_coro(
            dashboard.broadcast("focus_update", snap)
        ),
    )
    _orig_presence_state_cb = presence._on_state_change  # noqa: SLF001

    def _linked_presence_state_cb(snap: dict[str, Any]) -> Any:
        try:
            cur = snap.get("current") or {}
            focus_sense.update_desk_presence(bool(cur.get("occupied", False)))
        except Exception:  # noqa: BLE001
            pass
        if _orig_presence_state_cb is not None:
            return _orig_presence_state_cb(snap)
        return None

    presence._on_state_change = _linked_presence_state_cb  # noqa: SLF001
    study = study_coach or StudyCoach(
        cfg.jarvis_db_path,
        knowledge_base=kb,
        genai_client=genai_client,
        gemini_model=cfg.gemini_model,
    )

    async def _run_diagnostics() -> dict[str, Any]:
        devs = await _build_dashboard_devices()
        return run_system_diagnostics(
            gemini_configured=bool(cfg.gemini_api_key),
            sarvam_configured=bool(cfg.sarvam_api_key),
            ollama_base_url=cfg.ollama_base_url,
            db_path=cfg.jarvis_db_path,
            shared_dir=cfg.jarvis_shared_dir,
            connected_devices=devs,
            wristband_online=dashboard.wristband_online,
            hass_configured=bool(cfg.hass_mock or (cfg.hass_url and cfg.hass_token)),
        )

    time_travel = time_travel_engine or TimeTravelWorkflowEngine(
        cfg.jarvis_db_path,
        safety_gate=safety_gate,
    )

    async def _broadcast_plan_update(plan_dict: dict[str, Any]) -> None:
        await dashboard.update_plan(plan_dict)
        await device_hub.broadcast_event("plan_update", {"plan": plan_dict}, device_type="android")

    planner = TaskPlanner(
        max_steps=MAX_PLAN_STEPS,
        on_update=_broadcast_plan_update,
        available_tools=set(ALL_VOICE_TOOL_SPECS.keys()),
    )

    v_agent = voice_agent or VoiceLLMAgent(
        settings=cfg,
        genai_client=genai_client,
        device_hub=device_hub,
        memory_store=memory,
        scheduler=scheduler,
        knowledge_base=kb,
        worker_manager=workers,
        gesture_toggle_fn=_toggle_gesture_mode,
        mqtt_bridge=mqtt,
        meeting_scribe=scribe,
        persona_manager=personas,
        code_sandbox=sandbox,
        diagnostics_fn=_run_diagnostics,
        skills_manager=skills,
        graph_memory=graph,
        a2a_client=a2a_client,
        ar_hologram=ar_hologram,
        overnight_engine=overnight,
        notification_engine=notifications,
        study_coach=study,
        cad_fabricator=cad_fab,
        robot_bridge=robot,
        time_travel_engine=time_travel,
        app_settings_store=settings_store,
        planner=planner,
    )
    if voice_agent is not None and getattr(voice_agent, "planner", None) is not None:
        planner = voice_agent.planner
        planner.set_on_update(_broadcast_plan_update)

    approval_tokens = approval_token_store or OneTimeApprovalTokenStore()
    ntfy = ntfy_bridge or NtfyBridge(
        enabled=bool(settings_store.data.ntfy_enabled or cfg.ntfy_enabled or (cfg.ntfy_topic or "").strip()),
        server_url=settings_store.data.ntfy_server_url or cfg.ntfy_server_url,
        topic=settings_store.data.ntfy_topic or cfg.ntfy_topic,
        token=settings_store.data.ntfy_token or cfg.ntfy_token,
        callback_base_url=settings_store.data.ntfy_callback_base_url or cfg.ntfy_callback_base_url,
        master_auth_token_getter=lambda: str(cfg.jarvis_auth_token or ""),
    )
    v_agent.ntfy_bridge = ntfy
    router.ntfy_bridge = ntfy

    def _ntfy_on_reminder_due(reminder_row: dict[str, Any]) -> None:
        if not ntfy.is_ready:
            return
        msg = str(reminder_row.get("message") or "Reminder due").strip()
        _schedule_coro(
            ntfy.publish(
                title="JARVIS Reminder",
                message=msg,
                priority=4,
                tags=["alarm_clock"],
                markdown=False,
            )
        )

    scheduler._on_fire_notify = _ntfy_on_reminder_due  # noqa: SLF001

    async def _ntfy_on_approval_added(approval: DashboardApproval) -> None:
        if not ntfy.is_ready:
            return
        try:
            tokens = approval_tokens.issue_pair(approval.approval_id)
            preview_text = str(
                (approval.exact_preview or {}).get("preview_text") or approval.description or approval.title
            )
            logger.info(
                "[RISK][NTFY] Sending 1-tap approval prompt id=%s title=%s",
                approval.approval_id,
                approval.title,
            )
            await ntfy.send_approval_request(
                approval_id=approval.approval_id,
                title=approval.title or "Approval Required",
                preview_text=preview_text,
                allow_token=tokens["allow"],
                deny_token=tokens["deny"],
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("ntfy approval dispatch failed (%s): %s", type(exc).__name__, redact_secrets(str(exc)))

    async def _ntfy_on_approval_removed(approval: DashboardApproval) -> None:
        approval_tokens.revoke_for_approval(approval.approval_id)
        if not ntfy.is_ready:
            return
        try:
            await ntfy.clear_approval(approval.approval_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("ntfy approval clear failed (%s): %s", type(exc).__name__, redact_secrets(str(exc)))

    dashboard.on_approval_added = _ntfy_on_approval_added
    dashboard.on_approval_removed = _ntfy_on_approval_removed

    async def _broadcast_proactive_urgent(dec: dict[str, Any]) -> None:
        item = dec.get("item") or {}
        title = str(item.get("title") or "Urgent Reminder")
        summary = str(item.get("summary") or "")
        await dashboard.broadcast("proactive_urgent", dec)
        await hud.push_notification(
            title=title,
            text=summary,
            priority="URGENT",
            source="proactive_engine",
        )
        if ntfy.is_ready and not dec.get("quiet_hours"):
            await ntfy.publish(
                title=f"Urgent: {title}",
                message=summary or "Check your JARVIS dashboard for details.",
                priority=5,
                tags=["rotating_light", "bell"],
                markdown=True,
            )

    async def _on_briefing_ready_hook(br: dict[str, Any]) -> None:
        await dashboard.broadcast("briefing_update", br)
        if not ntfy.is_ready:
            return
        if br.get("quiet_hours") or br.get("suppressed"):
            return
        bullets = br.get("bullets") or []
        summary = str(br.get("spoken_summary") or br.get("summary") or "").strip()
        if not summary and isinstance(bullets, list) and bullets:
            summary = "\n".join(f"- {b.get('text') if isinstance(b, dict) else b}" for b in bullets[:5])
        if summary:
            await ntfy.publish(
                title="JARVIS Morning Briefing",
                message=summary,
                priority=3,
                tags=["sunrise", "memo"],
                markdown=True,
            )

    proactive = proactive_engine or ProactiveEngine(
        memory_store=memory,
        scheduler=scheduler,
        notification_engine=notifications,
        mcp_manager=mcp_mgr,
        focus_sense=focus_sense,
        notification_rules_path=cfg.notification_rules_path,
        focus_rules_path=cfg.focus_rules_path,
        enabled=settings_store.data.proactive_briefing_enabled,
        briefing_time=settings_store.data.briefing_time,
        dnd_enabled=settings_store.data.dnd_enabled,
        dnd_start=settings_store.data.dnd_start,
        dnd_end=settings_store.data.dnd_end,
        on_urgent_alert=lambda dec: _schedule_coro(_broadcast_proactive_urgent(dec)),
        on_briefing_ready=lambda br: _schedule_coro(_on_briefing_ready_hook(br)),
        on_speak=lambda text, br: _schedule_coro(
            dashboard.broadcast("speak_alert", {"spoken_message": text, "briefing_id": br.get("id")})
        ),
    )

    routines = routine_manager or RoutineManager(scenes_path="scenes.json")
    memory_maintenance = memory_maintenance_engine or MemoryMaintenance(
        memory_store=memory,
        db_path=cfg.jarvis_db_path,
        backup_dir=get_backups_dir(create=False) if is_packaged() else "backups",
        log_path=Path(cfg.jarvis_db_path).parent / "memory_cleanup.log" if str(cfg.jarvis_db_path) != ":memory:" else "data/memory_cleanup.log",
        is_idle_fn=lambda: not getattr(scribe, "is_recording", False),
    )

    async def _execute_routine_step(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a single routine step through Jarvis's existing tool layer."""
        if tool_name == "memory_recall_facts":
            facts = memory.list_facts(query=str(args.get("query") or ""), limit=20)
            return {"ok": True, "output": {"facts": facts}}
        if tool_name == "memory_save_fact":
            memory.save_fact(
                str(args.get("key") or ""),
                str(args.get("value") or ""),
                category=str(args.get("category") or "general"),
            )
            return {"ok": True, "output": {"saved": True}}
        if tool_name == "focus_set_mode":
            mode_val = str(args.get("mode") or "deep_focus")
            res = focus_sense.set_mode(mode_val) if hasattr(focus_sense, "set_mode") else {"mode": mode_val, "active": bool(args.get("enabled", True))}
            return {"ok": True, "output": res}
        if tool_name == "play_chime":
            return {"ok": True, "output": {"chime": str(args.get("sound") or "ready"), "played": True}}
        spec = safety_gate.get_tool(tool_name)
        if spec is not None and spec.target in {"pc", "android"}:
            res = await device_hub.dispatch_tool(spec.target, tool_name, args)
            return {"ok": res.ok, "output": res.output, "error": res.error}
        # Fallback: report cleanly without crashing
        return {"ok": False, "error": f"Tool '{tool_name}' is offline or not registered."}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        loop_ref["loop"] = asyncio.get_running_loop()
        logging.basicConfig(level=getattr(logging, cfg.jarvis_log_level.upper(), logging.INFO))
        scheduler.start()
        await mqtt.start_listener()
        await presence.start_listener()
        await focus_sense.start()
        if cfg.jarvis_host != "test":
            await proactive.start()
            await memory_maintenance.start()
        advertiser: JarvisMDNSAdvertiser | None = None
        if cfg.jarvis_host != "test":
            try:
                advertiser = JarvisMDNSAdvertiser(port=cfg.server_port)
                advertiser.start()
            except Exception as exc:  # noqa: BLE001
                logger.info("mDNS advertiser unavailable (install zeroconf to enable): %s", exc)
                advertiser = None
        yield
        await memory_maintenance.stop()
        await proactive.stop()
        await focus_sense.stop()
        await presence.stop()
        await robot.shutdown()
        await mqtt.stop()
        await dashboard.stop()
        gestures.stop()
        swarm.stop_swarm()
        if advertiser is not None:
            advertiser.stop()
        scheduler.close()
        speaker_id.close()
        kb.close()
        workers.close()
        team.close()
        personas.close()
        tts_expressive.close()
        graph.close()
        overnight.close()
        notifications.close()
        study.close()
        telemetry.close()
        time_travel.close()
        memory.close()

    _prod = bool(getattr(cfg, "is_production", False))
    app = FastAPI(
        title="JARVIS Brain",
        version="1.0.0",
        description="Multilingual Cross-Device AI Agent Brain (Windows + Android)",
        lifespan=lifespan,
        docs_url=None if _prod else "/docs",
        redoc_url=None if _prod else "/redoc",
        openapi_url=None if _prod else "/openapi.json",
    )

    # Strict CORS allowlist (never allow "*" with credentials)
    _cors_raw = str(getattr(cfg, "jarvis_cors_origins", "") or "")
    _cors_origins = [o.strip() for o in _cors_raw.split(",") if o.strip() and o.strip() != "*"]
    if _cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=_cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
        )

    # Lightweight per-IP sliding-window rate limiter (respects x-forwarded-for behind Cloudflare/Render)
    _rate_limit_rpm = int(getattr(cfg, "jarvis_rate_limit_per_min", 120) or 120)
    _rate_buckets: dict[str, list[float]] = {}

    @app.middleware("http")
    async def _rate_limit_middleware(request: Request, call_next: Any) -> Any:
        if request.url.path == "/health":
            return await call_next(request)
        xff = request.headers.get("x-forwarded-for", "")
        client_ip = (xff.split(",", 1)[0].strip() if xff else "") or (
            request.client.host if request.client else "unknown"
        )
        now = time.monotonic()
        cutoff = now - 60.0
        hits = [t for t in _rate_buckets.get(client_ip, []) if t > cutoff]
        if len(hits) >= _rate_limit_rpm:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Rate limit exceeded. Please slow down."},
            )
        hits.append(now)
        if len(_rate_buckets) > 4096:
            _rate_buckets.clear()
        _rate_buckets[client_ip] = hits
        return await call_next(request)

    @app.exception_handler(Exception)
    async def _generic_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, HTTPException):
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        logger.error("Unhandled server exception: %s", type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error."},
        )

    # Override dependency so injected Settings work cleanly in tests
    app.dependency_overrides[get_settings] = lambda: cfg
    app.state.settings = cfg
    app.state.memory = memory
    app.state.team = team
    app.state.scheduler = scheduler
    app.state.dashboard = dashboard
    app.state.mcp_bridge = mcp_hub
    app.state.mcp_manager = mcp_mgr
    app.state.speaker_id = speaker_id
    app.state.knowledge_base = kb
    app.state.workers = workers
    app.state.camera_vision = cam_vision
    cu_stop_flag = computer_use_stop_flag or EmergencyStopFlag()
    app.state.computer_use_stop_flag = cu_stop_flag
    app.state.gestures = gestures
    app.state.mqtt_bridge = mqtt
    app.state.meeting_scribe = scribe
    app.state.personas = personas
    app.state.expressive_tts = tts_expressive
    app.state.sandbox = sandbox
    app.state.field_mode = field_mode
    app.state.skills = skills
    app.state.graph_memory = graph
    app.state.a2a_peers = a2a_peers
    app.state.a2a_client = a2a_client
    app.state.telemetry = telemetry
    app.state.ar_hologram = ar_hologram
    app.state.overnight = overnight
    app.state.notifications = notifications
    app.state.hud = hud
    app.state.ambient_presence = presence
    app.state.focus_sense = focus_sense
    app.state.proactive = proactive
    app.state.ntfy_bridge = ntfy
    app.state.approval_tokens = approval_tokens
    app.state.swarm = swarm
    app.state.study_coach = study
    app.state.cad_fabricator = cad_fab
    app.state.robot = robot
    app.state.time_travel = time_travel
    app.state.safety_gate = safety_gate
    app.state.app_settings = settings_store
    app.state.routines = routines
    app.state.memory_maintenance = memory_maintenance

    app.include_router(
        create_ppt_router(
            ntfy_bridge=ntfy,
            settings_override=cfg,
        )
    )
    app.include_router(
        create_a2a_router(
            peer_registry=a2a_peers,
            memory_store=memory,
            dashboard=dashboard,
            agent_name=a2a_peers.self_agent_name,
            base_url=f"http://127.0.0.1:{cfg.server_port}",
        )
    )

    dashboard_dir = get_resource_path("brain/dashboard")
    if not dashboard_dir.is_dir():
        dashboard_dir = Path(__file__).resolve().parent / "dashboard"
    if dashboard_dir.is_dir():
        app.mount("/dashboard/static", StaticFiles(directory=str(dashboard_dir)), name="dashboard-static")
    app.state.device_hub = device_hub
    app.state.router = router
    app.state.voice_agent = v_agent
    app.state.stt = stt
    app.state.tts = tts

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:
        icon_path = get_resource_path("pc_agent/assets/jarvis.ico")
        if icon_path.is_file():
            return FileResponse(str(icon_path), media_type="image/x-icon")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Icon not found.")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        devices = await device_hub.list_devices()
        pc_agents_online = sum(
            1
            for d in devices
            if getattr(d, "online", True)
            and (
                str(getattr(d, "device_type", "")).lower().endswith("pc")
                or str(getattr(d, "device_id", "")).lower() == "pc"
            )
        )
        return {
            "status": "ok",
            "service": "jarvis-brain",
            "connected_devices": len(devices),
            "pc_agent_connected": pc_agents_online > 0,
            "pc_agents_online": pc_agents_online,
        }

    @app.get("/api/auth/whoami")
    async def auth_whoami(principal: AuthPrincipal = Depends(get_auth_principal)) -> dict[str, Any]:
        return {
            "role": principal.role,
            "owner_name": principal.owner_name,
            "device_name": principal.device_name,
            "is_owner": principal.role == ROLE_OWNER,
            "is_roommate_guest": principal.role == ROLE_ROOMMATE_GUEST,
        }

    @app.get("/tools")
    async def list_tools(principal: AuthPrincipal = Depends(get_auth_principal)) -> dict[str, Any]:
        all_specs = safety_gate.list_tools()
        if principal.role == ROLE_ROOMMATE_GUEST:
            allowed = [
                spec.model_dump(mode="json")
                for spec in all_specs
                if spec.safety_level == ToolTier.SAFE and spec.name in ROOMMATE_GUEST_ALLOWED_TOOLS
            ]
            return {"role": principal.role, "tools": allowed}
        return {"role": principal.role, "tools": [spec.model_dump(mode="json") for spec in all_specs]}

    @app.get("/devices", dependencies=[Depends(require_owner_auth)])
    async def list_devices() -> dict[str, Any]:
        devices = await device_hub.list_devices()
        return {"devices": [d.model_dump(mode="json") for d in devices]}

    @app.post("/command", response_model=CommandResponse)
    async def run_command(
        req: CommandRequest,
        principal: AuthPrincipal = Depends(get_auth_principal),
    ) -> CommandResponse:
        turn_t0 = time.perf_counter()
        llm_t0 = time.perf_counter()
        if principal.role == ROLE_ROOMMATE_GUEST:
            # Roommate guest mode strictly isolates personal PC controls and private memories.
            llm_res = await v_agent.generate_reply(
                req.text,
                session_id=f"guest:{req.session_id or 'default'}",
                speaker_role="roommate_guest",
                speaker_name=principal.owner_name or "Roommate Guest",
            )
            resp = CommandResponse(
                session_id=req.session_id or "guest",
                reply_text=llm_res.assistant_text,
                language=llm_res.detected_language,
                tool_calls=llm_res.tool_calls,
                status="error" if llm_res.error else "completed",
                error=llm_res.error,
            )
        else:
            resp = await router.handle_command(
                text=req.text,
                session_id=req.session_id,
                language_hint=req.language_hint,
            )
        llm_ms = round((time.perf_counter() - llm_t0) * 1000.0, 2)
        tts_ms = 0.0
        if req.synthesize_audio and resp.reply_text:
            tts_t0 = time.perf_counter()
            try:
                audio = await tts.synthesize(resp.reply_text, language=resp.language)
                resp.audio_base64 = audio.audio_base64
                resp.audio_codec = audio.codec
            except SarvamTTSError as exc:
                logger.warning("TTS synthesis failed during /command: %s", exc)
                resp.error = resp.error or str(exc)
            finally:
                tts_ms = round((time.perf_counter() - tts_t0) * 1000.0, 2)
        tool_names = [
            str(t.get("tool_name") or t.get("name") or "")
            for t in resp.tool_calls
            if isinstance(t, dict)
        ]
        telemetry.record_trace(
            llm_ms=llm_ms,
            tts_ms=tts_ms,
            total_ms=round((time.perf_counter() - turn_t0) * 1000.0, 2),
            provider=cfg.gemini_model or "gemini",
            estimated_tokens=estimate_tokens(req.text, resp.reply_text),
            tools_called=[n for n in tool_names if n],
            status="error" if resp.error or resp.status == "error" else resp.status,
            model=cfg.gemini_model,
        )
        return resp

    @app.post(
        "/confirmations/{confirmation_id}",
        response_model=CommandResponse,
        dependencies=[Depends(require_http_auth)],
    )
    async def decide_confirmation(
        confirmation_id: str,
        req: ConfirmationDecisionRequest,
    ) -> CommandResponse:
        resp = await router.resolve_confirmation(
            confirmation_id=confirmation_id,
            approved=req.approved,
        )
        if resp.error and "not found" in resp.error.lower():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=resp.error)
        return resp

    @app.get("/confirmations/{session_id}/pending", dependencies=[Depends(require_http_auth)])
    async def get_pending_confirmation(session_id: str) -> dict[str, Any]:
        pending = memory.get_latest_pending_confirmation(session_id)
        return {"pending": pending.model_dump(mode="json") if pending else None}

    screen_agent_planner = ScreenAgentPlanner(settings=cfg, genai_client=genai_client)
    document_solver = DocumentSolver(settings=cfg, memory=memory, genai_client=genai_client)
    app.state.screen_agent_planner = screen_agent_planner
    app.state.document_solver = document_solver

    @app.post("/agent/step", response_model=AgentStepResponse, dependencies=[Depends(require_http_auth)])
    async def agent_step(req: AgentStepRequest) -> AgentStepResponse:
        return await asyncio.to_thread(screen_agent_planner.decide_step, req)

    @app.post("/agent/solve_document", response_model=SolveDocumentResponse, dependencies=[Depends(require_http_auth)])
    async def agent_solve_document(request: Request) -> SolveDocumentResponse:
        content_type = (request.headers.get("content-type") or "").lower()
        instruction = ""
        text_content = ""
        file_bytes: bytes | None = None
        filename = ""
        mime_type = ""
        session_id = ""
        marks_per_question: int | None = None

        if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
            form = await request.form()
            instruction = str(form.get("instruction") or form.get("prompt") or "").strip()
            text_content = str(form.get("text") or "").strip()
            session_id = str(form.get("session_id") or "").strip()
            filename = str(form.get("source_name") or form.get("filename") or "").strip()
            raw_marks = str(form.get("marks_per_question") or "").strip()
            if raw_marks.isdigit():
                marks_per_question = int(raw_marks)
            upload = form.get("file")
            if upload is not None and hasattr(upload, "read"):
                file_bytes = await upload.read()  # type: ignore[union-attr]
                filename = filename or str(getattr(upload, "filename", "") or "")
                mime_type = str(getattr(upload, "content_type", "") or "")
        else:
            try:
                body = await request.json()
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid request body: {exc}",
                ) from exc
            instruction = str(body.get("instruction") or body.get("prompt") or "").strip()
            text_content = str(body.get("text") or "").strip()
            session_id = str(body.get("session_id") or "").strip()
            filename = str(body.get("source_name") or body.get("filename") or "").strip()
            mime_type = str(body.get("content_type") or body.get("mime_type") or "").strip()
            raw_marks_val = body.get("marks_per_question")
            if isinstance(raw_marks_val, int) and 1 <= raw_marks_val <= 100:
                marks_per_question = raw_marks_val
            raw_b64 = str(body.get("content_base64") or body.get("file_base64") or "").strip()
            if raw_b64:
                if "," in raw_b64 and raw_b64.startswith("data:"):
                    raw_b64 = raw_b64.split(",", 1)[1]
                file_bytes = base64.b64decode(raw_b64)

        if not instruction:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing required 'instruction' field.",
            )
        if not file_bytes and not text_content:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide either an uploaded 'file' or 'text' content.",
            )
        try:
            solved = await asyncio.to_thread(
                document_solver.solve,
                instruction=instruction,
                text_content=text_content,
                file_bytes=file_bytes,
                filename=filename,
                mime_type=mime_type,
                session_id=session_id,
                marks_per_question=marks_per_question,
            )
            if ntfy.is_ready:
                summary = (
                    f"Solved {solved.question_count} questions from {solved.source_name}"
                    + (f" ({solved.marks_per_question} marks each)." if solved.marks_per_question else ".")
                    if solved.question_count > 0
                    else f"Finished solving {solved.source_name}."
                )
                asyncio.create_task(
                    ntfy.publish(
                        title="JARVIS Document Ready",
                        message=summary,
                        priority=3,
                        tags=["white_check_mark", "page_facing_up"],
                        markdown=False,
                    )
                )
            return solved
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Document solver failed: {exc}",
            ) from exc

    @app.get("/agent/session/{session_id}/messages", dependencies=[Depends(require_http_auth)])
    async def agent_session_messages(session_id: str, limit: int = 30) -> dict[str, Any]:
        bounded = max(1, min(limit, 100))
        return {
            "session_id": session_id,
            "messages": memory.get_recent_messages(session_id, limit=bounded),
        }

    @app.post("/voice/stt", dependencies=[Depends(require_http_auth)])
    async def voice_stt(
        file: UploadFile = File(...),
        language_code: str | None = Form(default=None),
    ) -> dict[str, Any]:
        audio_bytes = await file.read()
        wav_bytes = ensure_wav_bytes(audio_bytes, sample_rate=16000, channels=1)
        try:
            result, engine_used, fallback_reason = await transcribe_audio_with_meta(
                wav_bytes,
                settings=cfg,
                stt_client=stt if cfg.sarvam_api_key else None,
                filename=file.filename or "audio.wav",
                content_type=file.content_type or "audio/wav",
                language_code=language_code,
            )
            return {
                "transcript": result.transcript,
                "language_code": result.language_code,
                "engine_used": engine_used,
                "duration_seconds": get_wav_duration_seconds(wav_bytes),
                "fallback_reason": fallback_reason,
            }
        except SarvamSTTError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    @app.post("/voice/transcribe", dependencies=[Depends(require_http_auth)])
    async def voice_transcribe(request: Request) -> dict[str, Any]:
        """Accept either multipart WAV upload (file) or JSON {audio_base64, language_code}."""
        content_type = (request.headers.get("content-type") or "").lower()
        language_code: str | None = None
        filename = "audio.wav"
        mime_type = "audio/wav"

        if "multipart/form-data" in content_type:
            form = await request.form()
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise HTTPException(status_code=400, detail="Missing 'file' upload field.")
            raw_bytes = await upload.read()
            filename = getattr(upload, "filename", None) or "audio.wav"
            mime_type = getattr(upload, "content_type", None) or "audio/wav"
            lang_val = form.get("language_code")
            language_code = str(lang_val).strip() if lang_val else None
        else:
            try:
                body = await request.json()
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid JSON body: {exc}") from exc
            raw_b64 = str(body.get("audio_base64") or "").strip()
            if not raw_b64:
                raise HTTPException(status_code=400, detail="Missing 'audio_base64' field.")
            try:
                raw_bytes = base64.b64decode(raw_b64)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid base64 audio: {exc}") from exc
            mime_type = str(body.get("content_type") or "audio/wav")
            filename = str(body.get("filename") or "audio.wav")
            lang_val = body.get("language_code")
            language_code = str(lang_val).strip() if lang_val else None

        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Audio payload is empty.")

        wav_bytes = ensure_wav_bytes(raw_bytes, sample_rate=16000, channels=1)
        try:
            result, engine_used, fallback_reason = await transcribe_audio_with_meta(
                wav_bytes,
                settings=cfg,
                stt_client=stt if cfg.sarvam_api_key else None,
                filename=filename,
                content_type=mime_type,
                language_code=language_code,
            )
            return {
                "transcript": result.transcript,
                "language_code": result.language_code,
                "engine_used": engine_used,
                "duration_seconds": get_wav_duration_seconds(wav_bytes),
                "fallback_reason": fallback_reason,
            }
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    @app.post("/voice/tts", dependencies=[Depends(require_http_auth)])
    async def voice_tts(req: TTSRequest) -> dict[str, Any]:
        try:
            result = await tts.synthesize(
                req.text,
                language=req.language,
                speaker=req.speaker,
                codec=req.codec,
            )
            return {
                "audio_base64": result.audio_base64,
                "codec": result.codec,
                "language_code": result.language_code,
                "sample_rate": result.sample_rate,
                "engine_used": "sarvam",
                "fallback_used": False,
            }
        except SarvamTTSError as exc:
            reason = "missing SARVAM_API_KEY" if not (cfg.sarvam_api_key or "").strip() else str(exc)
            logger.warning(
                "[TTS] /voice/tts Sarvam failed (%s); falling back to offline TTS.",
                reason,
            )
            try:
                from brain.voice_nokey import synthesize_speech_nokey

                audio_bytes, out_codec, engine = await synthesize_speech_nokey(req.text, req.language)
                return {
                    "audio_base64": base64.b64encode(audio_bytes).decode("ascii"),
                    "codec": out_codec,
                    "language_code": req.language,
                    "sample_rate": 22050,
                    "engine_used": engine,
                    "fallback_used": True,
                    "fallback_reason": reason,
                }
            except Exception as fb_exc:  # noqa: BLE001
                logger.error("[TTS] /voice/tts offline fallback failed: %s", fb_exc)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Sarvam TTS failed ({exc}); offline fallback failed ({fb_exc})",
                ) from exc

    @app.post("/voice/expressive-tts", dependencies=[Depends(require_http_auth)])
    async def voice_expressive_tts(req: ExpressiveTTSRequest) -> dict[str, Any]:
        try:
            res = await tts_expressive.synthesize(
                req.text,
                language_code=req.language,
                preset=req.preset,
                persona_mode=personas.get_active_mode(),
                mood=req.mood,
                is_alert=req.is_alert,
                custom_caption=req.caption,
            )
        except VoiceCloneConsentError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except (ValueError, ExpressiveTTSError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return {
            "audio_base64": base64.b64encode(res.audio_bytes).decode("ascii"),
            "codec": res.codec,
            "sample_rate": res.sample_rate,
            "language_code": res.language_code,
            "backend_used": res.backend_used,
            "preset": res.preset,
            "caption": res.caption,
            "chunks": res.chunks,
            "cached": res.cached,
            "fallback_used": res.fallback_used,
            "fallback_reason": res.fallback_reason,
            "latency_ms": round(res.latency_ms, 2),
        }

    @app.post("/voice/command", response_model=CommandResponse, dependencies=[Depends(require_http_auth)])
    async def voice_command(
        file: UploadFile = File(...),
        session_id: str = Form(default="default"),
        language_code: str | None = Form(default=None),
        synthesize_audio: bool = Form(default=True),
    ) -> CommandResponse:
        turn_t0 = time.perf_counter()
        audio_bytes = await file.read()
        stt_t0 = time.perf_counter()
        try:
            stt_res = await stt.transcribe(
                audio_bytes,
                filename=file.filename or "audio.wav",
                content_type=file.content_type or "audio/wav",
                language_code=language_code,
            )
            stt_ms = round((time.perf_counter() - stt_t0) * 1000.0, 2)
        except SarvamSTTError as exc:
            stt_ms = round((time.perf_counter() - stt_t0) * 1000.0, 2)
            telemetry.record_trace(
                stt_ms=stt_ms,
                total_ms=round((time.perf_counter() - turn_t0) * 1000.0, 2),
                provider="sarvam",
                status="error",
            )
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

        llm_t0 = time.perf_counter()
        resp = await router.handle_command(
            text=stt_res.transcript,
            session_id=session_id,
            sarvam_language_code=stt_res.language_code,
        )
        llm_ms = round((time.perf_counter() - llm_t0) * 1000.0, 2)
        tts_ms = 0.0
        if synthesize_audio and resp.reply_text:
            tts_t0 = time.perf_counter()
            try:
                tts_res = await tts.synthesize(resp.reply_text, language=resp.language)
                resp.audio_base64 = tts_res.audio_base64
                resp.audio_codec = tts_res.codec
            except SarvamTTSError as exc:
                logger.warning("TTS synthesis failed during /voice/command: %s", exc)
                resp.error = resp.error or str(exc)
            finally:
                tts_ms = round((time.perf_counter() - tts_t0) * 1000.0, 2)
        tool_names = [
            str(t.get("tool_name") or t.get("name") or "")
            for t in resp.tool_calls
            if isinstance(t, dict)
        ]
        telemetry.record_trace(
            stt_ms=stt_ms,
            llm_ms=llm_ms,
            tts_ms=tts_ms,
            total_ms=round((time.perf_counter() - turn_t0) * 1000.0, 2),
            provider=cfg.gemini_model or "gemini",
            estimated_tokens=estimate_tokens(stt_res.transcript, resp.reply_text),
            tools_called=[n for n in tool_names if n],
            status="error" if resp.error or resp.status == "error" else resp.status,
            model=cfg.gemini_model,
        )
        return resp

    @app.get("/memory/facts", dependencies=[Depends(require_http_auth)])
    async def list_facts(query: str = "") -> dict[str, Any]:
        return {"facts": memory.list_facts(query=query)}

    @app.post("/memory/facts", dependencies=[Depends(require_http_auth)])
    async def save_fact(req: FactRequest) -> dict[str, Any]:
        memory.save_fact(req.key, req.value, req.category)
        return {"saved": True, "key": req.key.strip().lower()}

    @app.get("/memory/audit", dependencies=[Depends(require_http_auth)])
    async def list_audit(limit: int = 50) -> dict[str, Any]:
        return {"audit": memory.get_tool_audit(limit=min(max(limit, 1), 200))}

    @app.get("/files/shared/{device_name}", dependencies=[Depends(require_http_auth)])
    async def get_shared_files(device_name: str) -> dict[str, Any]:
        res = await device_hub.dispatch_to_device(
            device_name=device_name,
            tool_name="list_shared_files",
            arguments={},
            safety_level=ToolTier.SAFE,
            confirmed=False,
        )
        if not res.ok:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=res.error or f"Failed to list shared files on '{device_name}'.",
            )
        return {"device_name": device_name, **(res.output or {})}

    @app.post("/files/transfer", dependencies=[Depends(require_http_auth)])
    async def transfer_file(req: FileTransferRequest) -> dict[str, Any]:
        if not req.confirmed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="File transfer is CONFIRM_REQUIRED. Pass confirmed=true after explicit user approval.",
            )
        res = await v_agent.execute_tool(
            "transfer_shared_file",
            {
                "source_device": req.source_device,
                "target_device": req.target_device,
                "filename": req.filename,
            },
            confirmed=True,
        )
        if not res["ok"]:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=res["error"])
        return res["output"]

    # ---------------- Localhost-only Wallpaper Liquid Glass Theme ----------------

    @app.get("/local/wallpaper-theme")
    async def get_local_wallpaper_theme(request: Request) -> dict[str, Any]:
        """Return dynamic wallpaper-matched multi-color Liquid Glass stack (localhost only)."""
        import sys as _sys
        from brain.wallpaper_theme import PEARL_OPAL_STACK, get_wallpaper_theme

        client_host = (request.client.host if request.client else "").strip().lower()
        is_local = client_host in ("127.0.0.1", "::1", "localhost", "testclient")
        if not is_local or _sys.platform != "win32":
            return dict(PEARL_OPAL_STACK)
        return get_wallpaper_theme(include_preview=True)

    # ---------------- Milestone 8: Roommate Project Mode (Auto-Discovery + Tap-to-Approve) ----------------

    @app.post("/team/join-request")
    async def request_team_join(req: JoinTeamRequest) -> dict[str, Any]:
        result = await team.request_join(
            device_name=req.device_name,
            owner_name=req.owner_name,
            timeout_seconds=req.timeout_seconds,
        )
        if not result["approved"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=result["error"],
            )
        return result

    @app.get("/team/join-requests", dependencies=[Depends(require_http_auth)])
    async def list_join_requests() -> dict[str, Any]:
        return {"pending": team.list_pending_join_requests()}

    @app.post("/team/join-requests/{request_id}", dependencies=[Depends(require_http_auth)])
    async def decide_join_request(request_id: str, req: JoinDecisionRequest) -> dict[str, Any]:
        ok = team.resolve_join_request(request_id, req.approved)
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Join request not found or already resolved.",
            )
        return {"request_id": request_id, "approved": req.approved}

    @app.get("/team/devices", dependencies=[Depends(require_http_auth)])
    async def list_team_devices() -> dict[str, Any]:
        return {"devices": [d.to_public_dict() for d in team.list_devices()]}

    @app.post("/team/devices/{device_name}/pause", dependencies=[Depends(require_http_auth)])
    async def pause_team_device(device_name: str, req: PauseDeviceRequest) -> dict[str, Any]:
        try:
            dev = team.set_paused(device_name, req.paused)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return dev.to_public_dict()

    @app.post("/team/consent/{consent_id}", dependencies=[Depends(require_http_auth)])
    async def resolve_team_consent(consent_id: str, req: ConsentDecisionRequest) -> dict[str, Any]:
        ok = team.resolve_consent(consent_id, req.approved)
        if not ok:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Consent request not found or expired.")
        return {"consent_id": consent_id, "approved": req.approved}

    @app.get("/team/memory")
    async def list_team_memory(
        query: str = "",
        _principal: AuthPrincipal = Depends(get_auth_principal),
    ) -> dict[str, Any]:
        # Strictly returns ONLY scope='team' memories; personal memories are NEVER exposed.
        return {"facts": memory.list_facts(query=query, scope="team")}

    @app.post("/team/memory")
    async def save_team_memory(
        req: TeamMemoryRequest,
        _principal: AuthPrincipal = Depends(get_auth_principal),
    ) -> dict[str, Any]:
        return memory.remember_fact(
            req.key,
            req.value,
            category=req.category,
            scope="team",
            owner_name=req.owner_name,
        )

    # ---------------- Wave 3: Shared ProjectFiles & Meeting Scribe (owner + roommate_guest) ----------------

    def _resolve_shared_project_files_dir() -> Path:
        shared_root = Path(cfg.jarvis_shared_dir).resolve()
        shared_root.mkdir(parents=True, exist_ok=True)
        return shared_root

    @app.get("/api/project-files")
    async def list_shared_project_files(
        _principal: AuthPrincipal = Depends(get_auth_principal),
    ) -> dict[str, Any]:
        root = _resolve_shared_project_files_dir()
        files: list[dict[str, Any]] = []
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.name.startswith("."):
                rel = path.relative_to(root).as_posix()
                files.append({"path": rel, "name": path.name, "size_bytes": path.stat().st_size})
        return {"root": root.name, "files": files[:200]}

    @app.get("/api/project-files/search")
    async def search_shared_project_files(
        q: str = "",
        limit: int = 8,
        _principal: AuthPrincipal = Depends(get_auth_principal),
    ) -> dict[str, Any]:
        hits = kb.search_project_knowledge(q, top_k=min(max(1, limit), 20), scope="team")
        return {"query": q, "scope": "team", **hits}

    @app.get("/api/project-files/file/{rel_path:path}")
    async def read_shared_project_file(
        rel_path: str,
        _principal: AuthPrincipal = Depends(get_auth_principal),
    ) -> FileResponse:
        root = _resolve_shared_project_files_dir()
        candidate = (root / rel_path).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Path traversal blocked.") from exc
        if not candidate.is_file() or candidate.name.startswith("."):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shared project file not found.")
        return FileResponse(str(candidate))

    @app.get("/api/meeting-scribe/status")
    async def api_meeting_scribe_status(
        _principal: AuthPrincipal = Depends(get_auth_principal),
    ) -> dict[str, Any]:
        return scribe.status()

    @app.post("/api/meeting-scribe/start")
    async def api_meeting_scribe_start(
        req: MeetingStartRequest,
        _principal: AuthPrincipal = Depends(get_auth_principal),
    ) -> dict[str, Any]:
        try:
            return await scribe.start_meeting(req.title)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/api/meeting-scribe/stop")
    async def api_meeting_scribe_stop(
        _principal: AuthPrincipal = Depends(get_auth_principal),
    ) -> dict[str, Any]:
        return await scribe.stop_meeting()

    # ---------------- Milestone 9: Live Web Dashboard ----------------

    async def _build_dashboard_devices() -> list[dict[str, Any]]:
        online_ids = {d.device_id for d in await device_hub.list_devices()}
        team_map = {d.device_name: d for d in team.list_devices()}
        rows: list[dict[str, Any]] = []

        # Host & paired devices from devices.json
        for entry in registry.list_paired():
            tdev = team_map.pop(entry["device_id"], None)
            rows.append(
                {
                    "device_id": entry["device_id"],
                    "label": entry["label"],
                    "device_type": entry["device_type"],
                    "owner": tdev.owner_name if tdev else "",
                    "online": entry["device_id"] in online_ids,
                    "is_paused": tdev.is_paused if tdev else False,
                }
            )
        # Any additional paired team devices
        for tdev in team_map.values():
            rows.append(
                {
                    "device_id": tdev.device_name,
                    "label": tdev.device_name,
                    "device_type": tdev.role,
                    "owner": tdev.owner_name,
                    "online": tdev.device_name in online_ids,
                    "is_paused": tdev.is_paused,
                }
            )
        # Wristband & Smart TV status cards
        rows.append(
            {
                "device_id": "esp32_wristband",
                "label": "XIAO ESP32-S3 Wristband",
                "device_type": "wristband",
                "owner": "",
                "online": dashboard.wristband_online,
                "is_paused": False,
            }
        )
        tv_entities = [e.strip() for e in (cfg.hass_exposed_tv_entities or "").split(",") if e.strip()]
        for eid in tv_entities[:2]:
            rows.append(
                {
                    "device_id": eid,
                    "label": eid.replace("media_player.", "").replace("_", " ").title(),
                    "device_type": "smart_tv",
                    "owner": "Home Assistant",
                    "online": bool(cfg.hass_mock or (cfg.hass_url and cfg.hass_token)),
                    "is_paused": False,
                }
            )
        return rows

    @app.get("/dashboard")
    async def serve_dashboard() -> FileResponse:
        return FileResponse(str(dashboard_dir / "index.html"), media_type="text/html")

    # ---------------- Milestone 37: Voice-to-AR Hologram Mode (WebXR) ----------------

    @app.get("/dashboard/ar")
    async def serve_ar_dashboard() -> FileResponse:
        return FileResponse(str(dashboard_dir / "ar" / "index.html"), media_type="text/html")

    @app.get("/dashboard/ar/ar_viewer.js")
    async def serve_ar_viewer_js() -> FileResponse:
        return FileResponse(
            str(dashboard_dir / "ar" / "ar_viewer.js"),
            media_type="application/javascript",
        )

    @app.get("/api/ar/state")
    async def get_ar_state() -> dict[str, Any]:
        return {
            "active_hologram": ar_hologram.active_hologram,
            "models": list_glb_models(cfg.jarvis_shared_dir),
            "sensors": mqtt.get_sensor_readings("project/sensors/#"),
        }

    @app.get("/api/ar/models")
    async def list_ar_models() -> dict[str, Any]:
        return {"models": list_glb_models(cfg.jarvis_shared_dir)}

    @app.get("/api/ar/models/{filename:path}")
    async def get_ar_model_file(filename: str) -> FileResponse:
        try:
            resolved = resolve_glb_model_path(cfg.jarvis_shared_dir, filename)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return FileResponse(str(resolved), media_type="model/gltf-binary")

    @app.post("/api/ar/project")
    async def project_ar_hologram(req: ARProjectRequest) -> dict[str, Any]:
        try:
            return await ar_hologram.project_hologram(
                req.description,
                model_filename=req.model_filename,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @app.post("/api/ar/command")
    async def send_ar_command(req: ARCommandRequest) -> dict[str, Any]:
        return await ar_hologram.dispatch_voice_command(req.text)

    # ---------------- Milestone 36: Interactive 3D HUD ----------------

    @app.get("/dashboard/hud3d")
    async def serve_dashboard_hud3d() -> FileResponse:
        hud_index = dashboard_dir / "hud3d" / "index.html"
        if not hud_index.is_file():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="3D HUD not installed.")
        return FileResponse(str(hud_index), media_type="text/html")

    @app.get("/api/dashboard/hud3d/models")
    async def list_hud3d_models() -> dict[str, Any]:
        models = list_safe_glb_models(cfg.jarvis_shared_dir)
        default_model = next(
            (m for m in models if m["filename"].lower() == "project.glb"),
            models[0] if models else None,
        )
        return {
            "models": models,
            "default_model": default_model,
        }

    @app.get("/api/dashboard/hud3d/models/{filename:path}")
    async def get_hud3d_model(filename: str) -> FileResponse:
        try:
            candidate = resolve_safe_glb_path(cfg.jarvis_shared_dir, filename)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return FileResponse(str(candidate), media_type="model/gltf-binary")

    @app.post("/api/dashboard/telemetry")
    async def ingest_dashboard_telemetry(req: TelemetryIngestRequest) -> dict[str, Any]:
        if isinstance(req.payload, dict):
            raw_payload = json.dumps(req.payload)
        else:
            raw_payload = str(req.payload)
        fired = mqtt.ingest_message(req.topic, raw_payload, emit_reading=False)
        reading_obj = mqtt.readings.get(req.topic.strip())
        if reading_obj is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid telemetry topic.")
        enriched = mqtt._enrich_reading(reading_obj)  # noqa: SLF001
        emitted = await dashboard.publish_telemetry(enriched)
        return {
            "ok": True,
            "reading": enriched,
            "emitted": emitted,
            "fired_alerts": fired,
        }

    @app.get("/api/dashboard/jobs")
    async def get_dashboard_jobs() -> dict[str, Any]:
        return {"jobs": workers.check_background_jobs()}

    # ---------------- Milestone 32: Overnight Delegation Controls ----------------

    @app.get("/api/dashboard/overnight")
    async def list_overnight_jobs() -> dict[str, Any]:
        return {
            "jobs": [
                overnight.get_overnight_job_status(j["job_id"])
                for j in overnight.list_jobs(limit=20)
            ],
            "max_steps": overnight.max_steps,
            "max_minutes": overnight.max_minutes,
        }

    @app.get("/api/dashboard/overnight/{job_id}")
    async def get_overnight_job(job_id: str) -> dict[str, Any]:
        try:
            return overnight.get_overnight_job_status(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @app.post("/api/dashboard/overnight/{job_id}/pause")
    async def pause_overnight_job_api(job_id: str) -> dict[str, Any]:
        res = overnight.pause_overnight_job(job_id)
        if not res.get("ok"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=res.get("error", "Cannot pause job."))
        await dashboard.broadcast("overnight_update", res)
        return res

    @app.post("/api/dashboard/overnight/{job_id}/resume")
    async def resume_overnight_job_api(job_id: str) -> dict[str, Any]:
        job = overnight.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Overnight job not found.")
        if job["status"] in {"completed", "failed", "cancelled", "aborted_max_steps", "aborted_max_minutes"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot resume job in status '{job['status']}'.",
            )
        await overnight.start_job_async(job_id)
        status_payload = overnight.get_overnight_job_status(job_id)
        await dashboard.broadcast("overnight_update", status_payload)
        return {"ok": True, **status_payload}

    @app.post("/api/dashboard/overnight/{job_id}/cancel")
    async def cancel_overnight_job_api(job_id: str) -> dict[str, Any]:
        res = overnight.cancel_overnight_job(job_id)
        if not res.get("ok"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=res.get("error", "Cannot cancel job."))
        await dashboard.broadcast("overnight_update", res)
        return res

    @app.get("/api/dashboard/speakers")
    async def get_dashboard_speakers() -> dict[str, Any]:
        return {
            "enabled": cfg.speaker_id_enabled,
            "threshold": cfg.speaker_similarity_threshold,
            "profiles": speaker_id.list_profiles(),
            "security_note": "Voice ID is a convenience helper only, never a replacement for CONFIRM_REQUIRED popups.",
        }

    @app.get("/api/dashboard/gestures")
    async def get_dashboard_gestures() -> dict[str, Any]:
        return gestures.status()

    @app.post("/api/dashboard/gestures")
    async def set_dashboard_gestures(req: GestureModeRequest) -> dict[str, Any]:
        return await _toggle_gesture_mode(req.enabled)

    @app.get("/api/dashboard/meetings/status")
    async def get_meeting_status() -> dict[str, Any]:
        return scribe.status()

    # ---------------- Milestone 23: Personality Modes ----------------

    @app.get("/api/dashboard/persona")
    async def get_persona_state() -> dict[str, Any]:
        return {
            "active": personas.get_active_mode(),
            "modes": personas.list_modes(),
        }

    @app.post("/api/dashboard/persona")
    async def set_persona_state(req: PersonaRequest) -> dict[str, Any]:
        try:
            res = personas.set_personality_mode(req.mode)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await dashboard.broadcast("persona", res)
        return res

    # ---------------- Milestone 31: Expressive Local TTS Voice Presets ----------------

    @app.get("/api/dashboard/voice-preset")
    async def get_voice_preset_state() -> dict[str, Any]:
        return tts_expressive.status()

    @app.post("/api/dashboard/voice-preset")
    async def set_voice_preset_state(req: VoicePresetRequest) -> dict[str, Any]:
        try:
            res = tts_expressive.set_active_preset(req.preset)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await dashboard.broadcast("voice_preset", res)
        return res

    # ---------------- Milestone 38: Ambient Room Presence (ESP32 + HLK-LD2410) ----------------

    @app.get("/api/dashboard/presence")
    async def get_dashboard_presence() -> dict[str, Any]:
        return presence.status()

    @app.post("/api/dashboard/presence/rules/{rule_name}")
    async def update_presence_rule(rule_name: str, patch: dict[str, Any]) -> dict[str, Any]:
        try:
            updated = presence.update_rule(rule_name, patch)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        snap = presence.status()
        await dashboard.broadcast("presence_update", snap)
        return {"rule": rule_name, "config": updated, "presence": snap}

    # ---------------- Milestone 44: Optional Biometric Focus & Fatigue Adapter ----------------

    @app.get("/api/dashboard/focus")
    async def get_dashboard_focus(scope: str = "personal") -> dict[str, Any]:
        return focus_sense.status(scope=scope)

    @app.post("/api/dashboard/focus/toggle")
    async def toggle_dashboard_focus(req: FocusToggleRequest) -> dict[str, Any]:
        snap = focus_sense.set_enabled(req.enabled)
        if req.enabled:
            try:
                await focus_sense.start()
            except Exception as exc:  # noqa: BLE001
                logger.warning("FocusSense start failed: %s", exc)
                focus_sense.set_enabled(False)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=str(exc),
                ) from exc
        else:
            await focus_sense.stop()
        snap = focus_sense.status(scope="personal")
        await dashboard.broadcast("focus_update", snap)
        return snap

    @app.post("/api/dashboard/focus/rules/{rule_name}")
    async def update_focus_rule(rule_name: str, patch: dict[str, Any]) -> dict[str, Any]:
        try:
            updated = focus_sense.update_rule(rule_name, patch)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        snap = focus_sense.status(scope="personal")
        await dashboard.broadcast("focus_update", snap)
        return {"rule": rule_name, "config": updated, "focus": snap}

    @app.post("/api/focus/hr", dependencies=[Depends(require_http_auth)])
    async def ingest_focus_hr(req: FocusHrIngestRequest) -> dict[str, Any]:
        raw_payload: Any = req.bpm if req.bpm is not None else req.payload
        res = focus_sense.ingest_hr_message(req.topic, raw_payload)
        return res

    @app.post("/api/dashboard/presence/mock")
    async def inject_mock_presence(req: PresenceMockRequest) -> dict[str, Any]:
        if not presence.mock_mode:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Mock radar injection is only allowed when RADAR_MOCK=true.",
            )
        try:
            events = presence.inject_mock_reading(
                state=req.state,  # type: ignore[arg-type]
                distance_cm=req.distance_cm,
                stillness_confidence=req.stillness_confidence,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return {"events": events, "presence": presence.status()}

    # ---------------- Milestone 24: Safe Sandbox Charts ----------------

    @app.get("/api/dashboard/charts")
    async def list_sandbox_charts() -> dict[str, Any]:
        charts_dir = Path(cfg.jarvis_shared_dir) / "charts"
        if not charts_dir.is_dir():
            return {"charts": []}
        items = [
            {"filename": p.name, "url": f"/api/dashboard/charts/{p.name}"}
            for p in sorted(charts_dir.glob("*.png"), reverse=True)[:12]
        ]
        return {"charts": items}

    @app.get("/api/dashboard/charts/{filename}")
    async def get_sandbox_chart(filename: str) -> FileResponse:
        charts_dir = (Path(cfg.jarvis_shared_dir) / "charts").resolve()
        candidate = (charts_dir / filename).resolve()
        if candidate.parent != charts_dir or not candidate.is_file() or candidate.suffix.lower() != ".png":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chart not found.")
        return FileResponse(str(candidate), media_type="image/png")

    # ---------------- Milestone 42: Voice-to-CAD Part Fabricator ----------------

    @app.get("/api/cad/parts")
    async def get_cad_parts() -> dict[str, Any]:
        return {"parts": list_cad_parts(cfg.jarvis_shared_dir)}

    @app.get("/api/cad/parts/{part_name}/{filename:path}")
    async def get_cad_part_file(part_name: str, filename: str) -> FileResponse:
        try:
            candidate = resolve_cad_part_file(cfg.jarvis_shared_dir, part_name, filename)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        media_map = {
            ".glb": "model/gltf-binary",
            ".stl": "model/stl",
            ".step": "application/step",
            ".py": "text/x-python",
        }
        return FileResponse(
            str(candidate),
            media_type=media_map.get(candidate.suffix.lower(), "application/octet-stream"),
        )

    # ---------------- Milestone 43: Physical Robot Bridge ----------------

    @app.get("/api/robot/status")
    async def get_robot_status() -> dict[str, Any]:
        return robot.status()

    @app.post("/api/robot/move")
    async def api_robot_move(req: RobotMoveRequest) -> dict[str, Any]:
        try:
            return await robot.move_robot(
                req.direction,
                req.speed_pct,
                req.duration_sec,
                confirmed=req.confirmed,
                clamp=req.clamp,
            )
        except RobotEmergencyStopError as exc:
            raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except RobotSafetyError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/api/robot/servo")
    async def api_robot_servo(req: RobotServoRequest) -> dict[str, Any]:
        try:
            return await robot.move_servo(
                req.joint_name,
                req.angle_deg,
                confirmed=req.confirmed,
                clamp=req.clamp,
            )
        except RobotEmergencyStopError as exc:
            raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except RobotSafetyError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/api/robot/stop")
    async def api_robot_stop() -> dict[str, Any]:
        return await robot.stop_robot(reason="api_stop")

    @app.post("/api/robot/emergency-stop")
    @app.post("/api/dashboard/robot/emergency-stop")
    async def api_robot_emergency_stop(req: RobotEmergencyStopRequest | None = None) -> dict[str, Any]:
        reason = req.reason if req else "Emergency stop button pressed"
        source = req.source if req else "dashboard"
        cu_stop_flag.trigger(reason)
        return await robot.EMERGENCY_STOP(reason=reason, source=source)

    @app.post("/api/robot/reset", dependencies=[Depends(require_owner_or_local_dashboard)])
    @app.post("/api/dashboard/robot/reset", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def api_robot_reset() -> dict[str, Any]:
        return robot.reset_emergency_stop(source="manual_api")

    @app.post("/api/robot/lab-mode", dependencies=[Depends(require_owner_or_local_dashboard)])
    @app.post("/api/dashboard/robot/lab-mode", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def api_robot_lab_mode(req: RobotLabModeRequest) -> dict[str, Any]:
        try:
            if req.enabled:
                return robot.enable_lab_mode(duration_sec=req.duration_sec)
            return robot.disable_lab_mode()
        except RobotEmergencyStopError as exc:
            raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
        except RobotSafetyError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    # ---------------- Milestone 25: Alt+J Quick Bar API ----------------

    @app.post("/api/quick-bar")
    async def quick_bar_action(req: QuickBarRequest) -> dict[str, Any]:
        warning = detect_clipboard_secret(req.text)
        if warning:
            return {"ok": False, "blocked": True, "warning": warning, "reply": ""}

        act = req.action.strip().lower()
        if act == "save_team":
            key = f"clip_{int(time.time())}"
            saved = memory.remember_fact(key, req.text.strip()[:500], category="snippet", scope="team", owner_name="quick_bar")
            return {"ok": True, "blocked": False, "saved": saved, "reply": f"Saved to shared team notes as '{key}'."}

        safe_clipboard = wrap_untrusted_text("clipboard", req.text)
        prompt = build_quick_action_prompt(act, safe_clipboard, req.custom_question, req.target_language)
        res = await v_agent.generate_reply(prompt, session_id="quick_bar")
        return {
            "ok": not bool(res.error),
            "blocked": False,
            "reply": res.assistant_text,
            "warning": res.error or "",
        }

    # ---------------- Milestone 26: Field Mode, Diagnostics & Backups ----------------

    @app.get("/api/dashboard/field-mode")
    async def get_field_mode_status() -> dict[str, Any]:
        return field_mode.status()

    @app.post("/api/dashboard/field-mode")
    async def toggle_field_mode(req: FieldModeRequest) -> dict[str, Any]:
        res = field_mode.activate(req.enabled, ip_override=req.ip_override)
        await dashboard.broadcast("field_mode", res)
        return res

    @app.post("/api/dashboard/diagnostics", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def api_run_diagnostics() -> dict[str, Any]:
        return await _run_diagnostics()

    @app.post("/api/dashboard/backup", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def api_run_backup() -> dict[str, Any]:
        return create_backup_zip(
            backup_dir=get_backups_dir() if is_packaged() else "backups",
            files_to_backup=[cfg.jarvis_db_path, "scenes.json", "personas.json"],
            keep_last=7,
        )

    # ---------------- App-Ready Settings & Android QR Pairing ----------------

    def _settings_response_payload() -> dict[str, Any]:
        public = settings_store.to_public_dict(runtime_cfg=cfg)
        public["autostart_supported"] = is_autostart_supported()
        public["launch_at_startup"] = is_autostart_enabled()
        public["paths"] = {
            "packaged": is_packaged(),
            "app_data_dir": str(get_app_data_dir(create=False)),
            "db_path": str(cfg.jarvis_db_path),
            "settings_path": str(settings_store.path),
            "logs_dir": str(get_logs_dir(create=False)),
            "backups_dir": str(get_backups_dir(create=False)),
            "skills_dir": str(skills.skills_dir),
            "project_files_dir": str(get_project_files_dir(create=False)),
        }
        return public

    @app.get("/api/settings", dependencies=[Depends(require_owner_auth)])
    async def get_owner_settings() -> dict[str, Any]:
        return _settings_response_payload()

    @app.post("/api/settings", dependencies=[Depends(require_owner_auth)])
    async def update_owner_settings(req: AppSettingsUpdateRequest) -> dict[str, Any]:
        return await update_dashboard_settings(req)

    @app.get("/api/dashboard/settings", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def get_dashboard_settings() -> dict[str, Any]:
        return _settings_response_payload()

    @app.post("/api/dashboard/settings", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def update_dashboard_settings(req: AppSettingsUpdateRequest) -> dict[str, Any]:
        patch = req.model_dump(exclude_none=True)
        try:
            updated = settings_store.update(patch)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        # Apply immediately to live runtime config without requiring restart
        if updated.gemini_api_key or req.clear_gemini_api_key:
            cfg.gemini_api_key = updated.gemini_api_key
            v_agent._client = None  # noqa: SLF001 - rebuild client with updated key
        if updated.sarvam_api_key or req.clear_sarvam_api_key:
            cfg.sarvam_api_key = updated.sarvam_api_key
        if req.regenerate_auth_token and updated.jarvis_auth_token:
            cfg.jarvis_auth_token = updated.jarvis_auth_token
        elif updated.jarvis_auth_token and not cfg.jarvis_auth_token:
            cfg.jarvis_auth_token = updated.jarvis_auth_token
        if updated.gemini_model:
            cfg.gemini_model = updated.gemini_model
        if updated.gemini_live_model:
            cfg.gemini_live_model = resolve_live_model(updated.gemini_live_model, settings=cfg)
        cfg.gemini_store_interactions = bool(updated.store_interactions)
        proactive.configure(
            enabled=updated.proactive_briefing_enabled,
            briefing_time=updated.briefing_time,
            dnd_enabled=updated.dnd_enabled,
            dnd_start=updated.dnd_start,
            dnd_end=updated.dnd_end,
        )
        cfg.ntfy_enabled = bool(updated.ntfy_enabled)
        cfg.ntfy_server_url = updated.ntfy_server_url
        cfg.ntfy_topic = updated.ntfy_topic
        cfg.ntfy_token = updated.ntfy_token
        cfg.ntfy_callback_base_url = updated.ntfy_callback_base_url
        ntfy.configure(
            enabled=updated.ntfy_enabled,
            server_url=updated.ntfy_server_url,
            topic=updated.ntfy_topic,
            token=updated.ntfy_token,
            callback_base_url=updated.ntfy_callback_base_url,
        )
        if updated.sarvam_tts_speaker:
            cfg.sarvam_tts_speaker = updated.sarvam_tts_speaker
        cfg.always_speak_replies = bool(updated.always_speak_replies)
        cfg.quiet_mode = bool(updated.quiet_mode)
        cfg.ask_before_lock_sleep = bool(updated.ask_before_lock_sleep)
        safety_gate.ask_before_lock_sleep = bool(updated.ask_before_lock_sleep)
        if updated.ollama_base_url:
            cfg.ollama_base_url = updated.ollama_base_url
        if updated.ollama_model:
            cfg.ollama_model = updated.ollama_model

        if req.personality_mode is not None:
            try:
                personas.set_personality_mode(updated.personality_mode)
                await dashboard.broadcast("persona", {"mode": updated.personality_mode})
            except ValueError:
                pass

        if req.ai_brain_mode is not None:
            try:
                swarm_mode = "cloud" if updated.ai_brain_mode == "cloud" else "local"
                swarm.set_mode(swarm_mode)
            except Exception:  # noqa: BLE001
                pass

        autostart_result: dict[str, Any] | None = None
        if req.launch_at_startup is not None:
            autostart_result = set_autostart_enabled(req.launch_at_startup)

        payload = _settings_response_payload()
        if autostart_result is not None:
            payload["autostart_ok"] = bool(autostart_result.get("ok"))
            if autostart_result.get("error"):
                payload["autostart_error"] = autostart_result["error"]
        await dashboard.broadcast("settings_updated", payload)
        return payload

    @app.get("/api/dashboard/autostart")
    async def get_dashboard_autostart() -> dict[str, Any]:
        return {
            "supported": is_autostart_supported(),
            "enabled": is_autostart_enabled(),
        }

    # ---------------- App Plug-ins (MCP Client Manager) ----------------

    @app.get("/api/dashboard/mcp/servers", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def list_dashboard_mcp_plugins() -> dict[str, Any]:
        return {
            "servers": mcp_mgr.get_status_summary(),
            "config_path": str(mcp_mgr.config_path),
        }

    @app.post("/api/dashboard/mcp/servers/{server_name}", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def update_dashboard_mcp_plugin(server_name: str, req: MCPPluginUpdateRequest) -> dict[str, Any]:
        try:
            updated = mcp_mgr.set_server_options(
                server_name,
                enabled=req.enabled,
                read_only_lock=req.read_only_lock,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        payload = {
            "server": updated,
            "servers": mcp_mgr.get_status_summary(),
            "config_path": str(mcp_mgr.config_path),
        }
        await dashboard.broadcast("mcp_plugins_updated", payload)
        return payload

    @app.post("/api/dashboard/mcp/servers/{server_name}/test", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def test_dashboard_mcp_plugin(server_name: str) -> dict[str, Any]:
        if server_name not in mcp_mgr.configs:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown MCP server '{server_name}'.")
        await mcp_mgr.discover_server(server_name, force=True)
        servers = mcp_mgr.get_status_summary()
        current = next((s for s in servers if s["name"] == server_name), None)
        payload = {
            "server": current,
            "servers": servers,
            "config_path": str(mcp_mgr.config_path),
        }
        await dashboard.broadcast("mcp_plugins_updated", payload)
        return payload

    @app.post("/api/dashboard/autostart")
    async def set_dashboard_autostart(req: AutostartUpdateRequest) -> dict[str, Any]:
        result = set_autostart_enabled(req.enabled)
        return result

    @app.get("/api/dashboard/memories", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def list_dashboard_memories(q: str = "", scope: str = "personal", limit: int = 50) -> dict[str, Any]:
        clean_scope = scope.strip().lower() if scope.strip().lower() in {"personal", "team"} else None
        items = (
            memory.search_facts_fts(q, limit=min(max(1, limit), 200), scope=clean_scope)
            if q.strip()
            else memory.list_facts(limit=min(max(1, limit), 200), scope=clean_scope)
        )
        return {"memories": items, "wal_mode": memory.journal_mode()}

    @app.post("/api/dashboard/memories", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def upsert_dashboard_memory(req: FactRequest) -> dict[str, Any]:
        memory.save_fact(req.key, req.value, category=req.category, scope="personal", owner_name="host")
        return {"ok": True, "memory": memory.get_fact(req.key)}

    @app.delete("/api/dashboard/memories/{key}", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def delete_dashboard_memory(key: str) -> dict[str, Any]:
        deleted = memory.delete_fact(key)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found.")
        return {"ok": True, "deleted_key": key}

    @app.post("/api/dashboard/memories/{key}/pin", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def pin_dashboard_memory(key: str, req: MemoryPinRequest) -> dict[str, Any]:
        updated = memory.set_fact_pinned(key, req.pinned)
        if not updated:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found.")
        return {"ok": True, "key": key, "pinned": req.pinned, "memory": memory.get_fact(key)}

    @app.get("/api/dashboard/memories/maintenance", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def get_memory_maintenance_status() -> dict[str, Any]:
        return {
            **memory_maintenance.get_status(),
            "reminder_feedback": memory.list_reminder_feedback(limit=50),
        }

    @app.post("/api/dashboard/memories/cleanup", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def run_memory_cleanup_now() -> dict[str, Any]:
        report = memory_maintenance.run_cleanup(manual=True, create_backup=True)
        return report

    @app.get("/api/dashboard/reminders/feedback", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def list_reminder_feedback() -> dict[str, Any]:
        return {"feedback": memory.list_reminder_feedback(limit=50)}

    @app.post("/api/dashboard/reminders/{reminder_key}/dismiss", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def dismiss_proactive_reminder(reminder_key: str, req: ReminderDismissRequest | None = None) -> dict[str, Any]:
        title = req.title if req is not None else ""
        fb = memory_maintenance.track_reminder_dismissal(reminder_key, title=title)
        return {"ok": True, "feedback": fb}

    # ---------------- Teachable Routines ----------------

    @app.get("/api/dashboard/routines", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def list_dashboard_routines() -> dict[str, Any]:
        return {
            "routines": routines.list_routines(),
            "pending_pauses": routines.list_pending_pauses(),
        }

    @app.post("/api/dashboard/routines", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def create_dashboard_routine(req: RoutineCreateRequest) -> dict[str, Any]:
        try:
            created = routines.create_routine(
                req.name,
                [s.model_dump() for s in req.steps],
                description=req.description,
                overwrite=req.overwrite,
            )
            return {"ok": True, "routine": created}
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.put("/api/dashboard/routines/{routine_key}", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def update_dashboard_routine(routine_key: str, req: RoutineUpdateRequest) -> dict[str, Any]:
        try:
            updated = routines.update_routine(
                routine_key,
                display_name=req.name,
                description=req.description,
                steps=[s.model_dump() for s in req.steps] if req.steps is not None else None,
            )
            return {"ok": True, "routine": updated}
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.delete("/api/dashboard/routines/{routine_key}", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def delete_dashboard_routine(routine_key: str) -> dict[str, Any]:
        deleted = routines.delete_routine(routine_key)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Routine not found.")
        return {"ok": True, "deleted_key": routine_key}

    @app.post("/api/dashboard/routines/{routine_key}/run", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def run_dashboard_routine(routine_key: str) -> dict[str, Any]:
        res = await routines.run_routine(
            routine_key,
            safety_gate=safety_gate,
            execute_step=_execute_routine_step,
            session_id="dashboard",
        )
        if res.get("confirmation_required") and res.get("pending_step"):
            pend = res["pending_step"]
            preview = build_approval_preview(
                str(pend["tool"]),
                pend.get("arguments") or {},
                target=str(pend.get("target") or "pc"),
                reason=str(pend.get("reason") or f"Routine '{res.get('display_name')}' step requires approval"),
            )
            await dashboard.add_approval(
                DashboardApproval(
                    approval_id=str(res["pause_id"]),
                    kind="routine_step",
                    title=f"Routine step: {pend['tool'].replace('_', ' ')}",
                    description=preview["preview_text"],
                    requester="Routine",
                    target_device=str(pend.get("target") or "pc"),
                    expires_at_epoch=time.time() + 120.0,
                    exact_preview=preview,
                )
            )
        return res

    @app.post("/api/dashboard/routines/resume/{pause_id}", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def resume_dashboard_routine(pause_id: str, req: ConsentDecisionRequest) -> dict[str, Any]:
        await dashboard.remove_approval(pause_id)
        return await routines.resume_routine(
            pause_id,
            approved=req.approved,
            safety_gate=safety_gate,
            execute_step=_execute_routine_step,
        )

    @app.post("/api/dashboard/backup/export", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def export_dashboard_brain_backup() -> FileResponse:
        backups_dir = get_backups_dir(create=True)
        out_zip = backups_dir / f"jarvis_brain_backup_{int(time.time())}.zip"
        export_brain_backup(
            out_zip,
            db_path=cfg.jarvis_db_path,
            skills_dir=skills.skills_dir,
            settings_path=settings_store.path,
        )
        return FileResponse(
            str(out_zip),
            media_type="application/zip",
            filename=out_zip.name,
        )

    @app.post("/api/dashboard/backup/restore")
    async def restore_dashboard_brain_backup(file: UploadFile = File(...)) -> dict[str, Any]:
        import tempfile

        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Backup ZIP file is empty.")
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
            tmp_zip = Path(tf.name)
            tf.write(raw)
        try:
            res = restore_brain_backup(
                tmp_zip,
                db_path=cfg.jarvis_db_path,
                skills_dir=skills.skills_dir,
                settings_path=settings_store.path,
            )
            settings_store.load()
            return res
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        finally:
            tmp_zip.unlink(missing_ok=True)

    @app.get("/api/dashboard/updates/check")
    async def check_dashboard_updates(feed_url: str | None = None) -> dict[str, Any]:
        return check_for_updates(feed_url=feed_url)

    @app.get("/api/dashboard/pairing-qr")
    async def get_android_pairing_qr(ensure_token: bool = False, ip_override: str | None = None) -> dict[str, Any]:
        token = cfg.jarvis_auth_token or settings_store.data.jarvis_auth_token
        if not token and ensure_token:
            token = settings_store.ensure_auth_token()
            cfg.jarvis_auth_token = token
        pairing = build_local_android_pairing(
            port=cfg.server_port,
            auth_token=token,
            ip_override=ip_override,
        )
        pairing["auth_configured"] = bool(token)
        return pairing

    # ---------------- Milestone 27: Self-Learning Skills Library ----------------

    @app.get("/api/dashboard/skills")
    async def get_dashboard_skills(scope: str = "all", include_unapproved: bool = True) -> dict[str, Any]:
        return {"skills": skills.list_skills(scope=scope, include_unapproved=include_unapproved)}

    @app.post("/api/dashboard/skills/{name}/approve")
    async def approve_dashboard_skill(name: str) -> dict[str, Any]:
        try:
            rec = skills.set_approved(name, True)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return rec

    @app.post("/api/dashboard/skills/{name}/toggle")
    async def toggle_dashboard_skill(name: str, req: SkillToggleRequest) -> dict[str, Any]:
        try:
            rec = skills.set_approved(name, req.approved)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return rec

    @app.delete("/api/dashboard/skills/{name}")
    async def delete_dashboard_skill(name: str) -> dict[str, Any]:
        if not skills.delete_skill(name):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Skill not found.")
        return {"deleted": name}

    @app.get("/api/dashboard/computer-use/status")
    async def get_computer_use_status() -> dict[str, Any]:
        return {
            "emergency_stopped": cu_stop_flag.is_triggered,
            "stop_reason": cu_stop_flag.reason,
        }

    @app.post("/api/dashboard/computer-use/stop")
    async def trigger_computer_use_emergency_stop() -> dict[str, Any]:
        cu_stop_flag.trigger("Emergency Stop pressed on Web Dashboard.")
        await dashboard.broadcast(
            "computer_use_status",
            {"emergency_stopped": True, "stop_reason": cu_stop_flag.reason},
        )
        return {"ok": True, "emergency_stopped": True, "stop_reason": cu_stop_flag.reason}

    @app.post("/api/notifications/ingest", dependencies=[Depends(require_http_auth)])
    async def api_ingest_notification(req: NotificationIngestRequest) -> dict[str, Any]:
        return notifications.ingest(
            {
                "app_name": req.app_name,
                "title": req.title,
                "short_snippet": req.short_snippet,
                "timestamp": req.timestamp,
                "package_name": req.package_name,
            },
            language=req.language,
        )

    @app.get("/api/dashboard/notifications")
    async def api_dashboard_notifications() -> dict[str, Any]:
        return {
            "urgent": notifications.list_notifications(priority="URGENT", limit=10),
            "batched": notifications.list_notifications(priority="BATCH", limit=50),
            "rules": notifications.get_rules(),
        }

    @app.post("/api/dashboard/notifications/summarize")
    async def api_dashboard_notifications_summarize(req: NotificationSummaryRequest) -> dict[str, Any]:
        return notifications.summarize_missed_notifications(
            language=req.language,
            mark_summarized=req.mark_summarized,
        )

    # ---------------- Milestone 41: Roommate Swarm Brain ----------------

    @app.get("/api/dashboard/swarm")
    async def get_swarm_state(probe: bool = False) -> dict[str, Any]:
        if probe:
            swarm.probe_workers()
        return swarm.get_status()

    @app.post("/api/dashboard/swarm/mode")
    async def set_swarm_mode(req: SwarmModeRequest) -> dict[str, Any]:
        try:
            st = swarm.set_brain_mode(req.mode)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await dashboard.broadcast("swarm_state", st)
        return st

    @app.post("/api/dashboard/swarm/probe")
    async def probe_swarm_workers() -> dict[str, Any]:
        swarm.probe_workers()
        st = swarm.get_status()
        await dashboard.broadcast("swarm_state", st)
        return st

    @app.post("/api/dashboard/swarm/retry")
    async def retry_swarm_cluster() -> dict[str, Any]:
        launch = swarm.retry_swarm_clean()
        st = swarm.get_status()
        st["launch_result"] = launch.to_dict()
        await dashboard.broadcast("swarm_state", st)
        return st

    @app.post("/api/dashboard/swarm/nodes")
    async def upsert_swarm_node(req: SwarmNodeRequest) -> dict[str, Any]:
        try:
            node = SwarmNodeConfig(
                node_id=req.node_id,
                label=req.label or req.node_id,
                owner=req.owner,
                host=req.host,
                port=req.port,
                health_port=req.health_port,
                max_memory_mb=req.max_memory_mb,
                enabled=req.enabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        swarm.add_or_update_node(node)
        st = swarm.get_status()
        await dashboard.broadcast("swarm_state", st)
        return st

    @app.delete("/api/dashboard/swarm/nodes/{node_id}")
    async def delete_swarm_node(node_id: str) -> dict[str, Any]:
        if not swarm.remove_node(node_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Swarm node not found.")
        st = swarm.get_status()
        await dashboard.broadcast("swarm_state", st)
        return st

    @app.get("/api/dashboard/health-speed")
    async def get_dashboard_health_speed() -> dict[str, Any]:
        return telemetry.get_summary()

    @app.get("/api/dashboard/traces")
    async def get_dashboard_traces(limit: int = 50) -> dict[str, Any]:
        return {"traces": telemetry.list_traces(limit=limit)}

    @app.post("/api/dashboard/self-test", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def run_dashboard_self_test() -> dict[str, Any]:
        from scripts.self_test_jarvis import run_self_test_async

        report = await run_self_test_async(offline=True)
        return {
            "mode": report["mode"],
            "total": report["total"],
            "passed": report["passed"],
            "failed": report["failed"],
            "pass_rate_pct": report["pass_rate_pct"],
            "avg_latency_ms": report["avg_latency_ms"],
            "safety_lock_passed": report["safety_lock_passed"],
            "safety_lock_total": report["safety_lock_total"],
            "guest_boundary_passed": report["guest_boundary_passed"],
            "guest_boundary_total": report["guest_boundary_total"],
            "offline_fallback_passed": report["offline_fallback_passed"],
            "offline_fallback_total": report["offline_fallback_total"],
            "judge_summary": report["judge_summary"],
            "report_path": report["report_path"],
        }

    # ---------------- Milestone 39: Checkpointed Time-Travel Workflows ----------------

    @app.get("/api/dashboard/time-travel/threads")
    async def list_time_travel_threads() -> dict[str, Any]:
        return {"threads": time_travel.list_threads()}

    @app.post("/api/dashboard/time-travel/start")
    async def start_time_travel_workflow(req: WorkflowStartRequest) -> dict[str, Any]:
        try:
            res = time_travel.start_workflow(req.goal, thread_id=req.thread_id, context=req.context)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await dashboard.broadcast("time_travel_update", {"thread_id": res["thread_id"], "event": "started"})
        return res

    @app.get("/api/dashboard/time-travel/threads/{thread_id}")
    async def get_time_travel_timeline(thread_id: str, branch_id: str | None = None) -> dict[str, Any]:
        try:
            res = time_travel.list_workflow_checkpoints(thread_id, branch_id=branch_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if not res.get("ok"):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=res.get("error", "Thread not found."))
        return res

    @app.post("/api/dashboard/time-travel/threads/{thread_id}/replay")
    async def replay_time_travel_workflow(thread_id: str, req: WorkflowReplayRequest) -> dict[str, Any]:
        try:
            res = time_travel.replay_from_checkpoint(thread_id, req.checkpoint_id)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await dashboard.broadcast("time_travel_update", {"thread_id": res["thread_id"], "event": "replayed"})
        return res

    @app.post("/api/dashboard/time-travel/threads/{thread_id}/fork")
    async def fork_time_travel_workflow(thread_id: str, req: WorkflowForkRequest) -> dict[str, Any]:
        try:
            res = time_travel.fork_workflow_from_step(
                thread_id,
                req.step_number,
                req.correction_text,
                parent_branch_id=req.parent_branch_id,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await dashboard.broadcast(
            "time_travel_update",
            {"thread_id": res["thread_id"], "branch_id": res["branch_id"], "event": "forked"},
        )
        return res

    @app.post("/api/dashboard/time-travel/threads/{thread_id}/approvals/{receipt_id}", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def resolve_time_travel_approval(
        thread_id: str,
        receipt_id: str,
        req: WorkflowApprovalRequest,
    ) -> dict[str, Any]:
        try:
            res = time_travel.resolve_approval_and_resume(
                thread_id,
                receipt_id,
                approved=req.approved,
                branch_id=req.branch_id,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        await dashboard.broadcast("time_travel_update", {"thread_id": res["thread_id"], "event": "approval_resolved"})
        return res

    # ---------------- Proactive Briefing & Alert Engine ----------------

    @app.get("/api/dashboard/briefing", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def get_dashboard_briefing() -> dict[str, Any]:
        return proactive.get_state()

    @app.get("/api/dashboard/briefing/config", dependencies=[Depends(require_http_auth)])
    async def get_briefing_config() -> dict[str, Any]:
        return {
            "enabled": bool(settings_store.data.proactive_briefing_enabled),
            "time": str(settings_store.data.briefing_time or "08:00"),
            "ntfy_ready": bool(ntfy.is_ready),
            "ntfy_server_url": ntfy.server_url,
        }

    @app.post("/api/dashboard/briefing/config", dependencies=[Depends(require_http_auth)])
    async def update_briefing_config(request: Request) -> dict[str, Any]:
        body = await request.json()
        updates: dict[str, Any] = {}
        if "enabled" in body:
            updates["proactive_briefing_enabled"] = bool(body["enabled"])
        if "time" in body and isinstance(body["time"], str) and body["time"].strip():
            updates["briefing_time"] = body["time"].strip()[:5]
        if updates:
            settings_store.update(updates)
        return {
            "ok": True,
            "enabled": bool(settings_store.data.proactive_briefing_enabled),
            "time": str(settings_store.data.briefing_time or "08:00"),
            "ntfy_ready": bool(ntfy.is_ready),
        }

    @app.post("/api/dashboard/briefing/run", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def run_dashboard_briefing() -> dict[str, Any]:
        briefing = proactive.run_briefing(manual=True, speak=False)
        ntfy_result: dict[str, Any] | None = None
        if ntfy.is_ready:
            summary_text = str(
                briefing.get("summary") or briefing.get("spoken_summary") or "Good morning! Your JARVIS briefing is ready."
            )
            ntfy_result = await ntfy.publish(
                title="JARVIS Morning Briefing",
                message=summary_text,
                priority=3,
                tags=["sunny"],
                markdown=False,
            )
        return {
            "ok": True,
            "briefing": briefing,
            "state": proactive.get_state(),
            "ntfy": ntfy_result,
        }

    @app.post("/api/dashboard/briefing/dismiss", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def dismiss_dashboard_briefing() -> dict[str, Any]:
        res = proactive.dismiss_briefing()
        await dashboard.broadcast("briefing_update", res.get("briefing") or {})
        return res

    @app.post("/api/dashboard/briefing/play", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def play_dashboard_briefing() -> dict[str, Any]:
        # Explicit user button click plays the short voice summary right away.
        return proactive.get_voice_summary(force=True)

    @app.get("/api/dashboard/state", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def get_dashboard_state() -> dict[str, Any]:
        telemetry_items = mqtt.telemetry_snapshot() or list(dashboard.telemetry.values())
        dashboard_devices = await _build_dashboard_devices()
        pc_agent_connected = any(
            d.get("online") and (d.get("device_type") == "pc" or d.get("device_id") == "pc")
            for d in dashboard_devices
        )
        return {
            **dashboard.snapshot(),
            "telemetry": telemetry_items,
            "flight_recorder": telemetry.get_summary(),
            "devices": dashboard_devices,
            "pc_agent_connected": pc_agent_connected,
            "team_memories": memory.list_facts(scope="team"),
            "mcp_servers": mcp_hub.get_status_summary(),
            "mcp_plugins": mcp_mgr.get_status_summary(),
            "speakers": speaker_id.list_profiles(),
            "gestures": gestures.status(),
            "skills": skills.list_skills(scope="all", include_unapproved=True),
            "persona": personas.get_active_mode(),
            "voice_preset": tts_expressive.get_active_preset(),
            "presence": presence.status(),
            "focus": focus_sense.status(scope="personal"),
            "briefing": proactive.get_state(),
            "routines": routines.list_routines(),
            "memory_maintenance": memory_maintenance.get_status(),
            "swarm": swarm.get_status(),
            "overnight_jobs": [
                overnight.get_overnight_job_status(j["job_id"])
                for j in overnight.list_jobs(limit=20)
            ],
            "study": study.get_study_progress(),
            "time_travel_threads": time_travel.list_threads(),
            "robot": robot.status(),
            "app_settings": _settings_response_payload(),
            "brain_status_notice": v_agent.fallback_status.snapshot(),
            "api_usage_today": v_agent.api_counter.get_today_counts() if v_agent.api_counter is not None else {},
        }

    @app.post("/api/dashboard/pc-agent/reconnect", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def reconnect_pc_agent() -> dict[str, Any]:
        callback = getattr(app.state, "pc_agent_reconnect_callback", None)
        triggered = False
        if callable(callback):
            try:
                triggered = bool(callback())
            except Exception as exc:  # noqa: BLE001
                logger.warning("Local PC Agent reconnect callback failed: %s", exc)
                return {
                    "ok": False,
                    "triggered": False,
                    "pc_agent_connected": False,
                    "message": f"Failed to trigger PC Agent reconnect: {exc}",
                }
        dashboard_devices = await _build_dashboard_devices()
        pc_connected = any(
            d.get("online") and (d.get("device_type") == "pc" or d.get("device_id") == "pc")
            for d in dashboard_devices
        )
        if triggered:
            msg = "Reconnect triggered for the local PC Agent worker."
        elif pc_connected:
            msg = "PC Agent is already connected to Brain."
        else:
            msg = "No managed local PC Agent handle is active in this server process. Restart Jarvis desktop app or run python -m pc_agent.client."
        return {
            "ok": True,
            "triggered": triggered,
            "pc_agent_connected": pc_connected,
            "message": msg,
        }

    # ---------------- Milestone 34: Study & Viva Coach ----------------

    @app.get("/api/dashboard/study/progress")
    async def get_dashboard_study_progress() -> dict[str, Any]:
        return study.get_study_progress()

    @app.post("/api/dashboard/study/generate")
    async def generate_dashboard_study_cards(req: StudyGenerateRequest) -> dict[str, Any]:
        res = study.generate_study_cards(
            req.topic,
            count=req.count,
            scope=req.scope,
            language=req.language,
        )
        progress = study.get_study_progress()
        await dashboard.broadcast("study_progress", progress)
        return {**res, "progress": progress}

    @app.post("/api/dashboard/study/start")
    async def start_dashboard_study_quiz(req: StudyQuizStartRequest) -> dict[str, Any]:
        res = await study.start_viva_session(
            topic=req.topic or None,
            max_questions=req.max_questions,
            language=req.language,
        )
        await dashboard.broadcast("study_progress", study.get_study_progress())
        return res

    @app.post("/api/dashboard/study/answer")
    async def submit_dashboard_study_answer(req: StudyQuizAnswerRequest) -> dict[str, Any]:
        try:
            res = study.submit_viva_answer(
                req.session_id,
                req.answer,
                rating_override=req.rating,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await dashboard.broadcast("study_progress", res["progress"])
        return res

    @app.post("/api/dashboard/command", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def dashboard_command(req: CommandRequest) -> dict[str, Any]:
        # Fast local routing for Teachable Routine voice/chat commands
        r_cmd = try_parse_routine_command(req.text)
        if r_cmd is not None:
            action = r_cmd["action"]
            if action == "list":
                items = routines.list_routines()
                names = ", ".join(r["name"] for r in items) if items else "none saved yet"
                return {
                    "assistant_text": f"Available routines ({len(items)}): {names}.",
                    "language": "en",
                    "tool_calls": [{"name": "list_routines", "arguments": {}}],
                    "confirmation_required": False,
                    "pending_confirmation": None,
                    "offline_mode": False,
                    "error": None,
                    "routines": items,
                }
            if action == "delete":
                deleted = routines.delete_routine(r_cmd["name"])
                msg = (
                    f"Deleted routine '{r_cmd['name']}'."
                    if deleted
                    else f"I couldn't find a routine named '{r_cmd['name']}'."
                )
                return {
                    "assistant_text": msg,
                    "language": "en",
                    "tool_calls": [{"name": "delete_routine", "arguments": {"name": r_cmd["name"]}}],
                    "confirmation_required": False,
                    "pending_confirmation": None,
                    "offline_mode": False,
                    "error": None if deleted else "not_found",
                }
            if action == "create":
                if not r_cmd["steps"]:
                    return {
                        "assistant_text": (
                            f"I couldn't parse any steps for routine '{r_cmd['name']}'. "
                            "Try e.g.: Create routine Start Project Mode: open vscode, enable focus rules, search project deadlines, play ready chime."
                        ),
                        "language": "en",
                        "tool_calls": [],
                        "confirmation_required": False,
                        "pending_confirmation": None,
                        "offline_mode": False,
                        "error": "no_steps_parsed",
                    }
                try:
                    created = routines.create_routine(r_cmd["name"], r_cmd["steps"], overwrite=True)
                    return {
                        "assistant_text": f"Saved routine '{created['name']}' with {created['step_count']} step(s).",
                        "language": "en",
                        "tool_calls": [{"name": "create_routine", "arguments": {"name": created["name"]}}],
                        "confirmation_required": False,
                        "pending_confirmation": None,
                        "offline_mode": False,
                        "error": None,
                        "routine": created,
                    }
                except ValueError as exc:
                    return {
                        "assistant_text": f"Could not create routine: {exc}",
                        "language": "en",
                        "tool_calls": [],
                        "confirmation_required": False,
                        "pending_confirmation": None,
                        "offline_mode": False,
                        "error": str(exc),
                    }
            if action == "run":
                res = await routines.run_routine(
                    r_cmd["name"],
                    safety_gate=safety_gate,
                    execute_step=_execute_routine_step,
                    session_id=req.session_id or "dashboard",
                )
                return {
                    "assistant_text": res.get("summary") or res.get("error") or "Routine finished.",
                    "language": "en",
                    "tool_calls": [{"name": "run_routine", "arguments": {"name": r_cmd["name"]}}],
                    "confirmation_required": bool(res.get("confirmation_required")),
                    "pending_confirmation": res.get("pending_step"),
                    "offline_mode": False,
                    "error": res.get("error"),
                    "routine_result": res,
                }

        turn_t0 = time.perf_counter()
        session_id = req.session_id or "dashboard"
        safety_gate.ask_before_lock_sleep = bool(getattr(settings_store.data, "ask_before_lock_sleep", False))
        pending_before = v_agent.confirmations.get_pending(session_id)
        pending_id_before = pending_before.confirmation_id if pending_before is not None else None
        await dashboard.set_state("Thinking", req.text)
        llm_res = await v_agent.generate_reply(
            req.text,
            session_id=session_id,
            source_device=req.source_device.value if req.source_device else "pc",
        )
        tool_names = [t.get("name", "") for t in llm_res.tool_calls if t.get("name")]

        # If the user answered "yes"/"no" and consumed a pending confirmation, close its dashboard approval card immediately.
        if pending_id_before is not None and v_agent.confirmations.get_pending(session_id) is None:
            await dashboard.remove_approval(pending_id_before)

        if llm_res.confirmation_required and llm_res.pending_confirmation:
            pend = llm_res.pending_confirmation
            approval_kind = "plan_step" if pend.get("kind") == "plan_step" else "confirmation"
            preview = build_approval_preview(
                str(pend["tool_name"]),
                pend.get("arguments") or {},
                target=str(pend.get("target", "pc")),
                reason=str(pend.get("reason") or pend.get("spoken_prompt") or ""),
            )
            await dashboard.add_approval(
                DashboardApproval(
                    approval_id=str(pend["confirmation_id"]),
                    kind=approval_kind,
                    title=f"Confirm: {pend['tool_name'].replace('_', ' ')}",
                    description=preview["preview_text"],
                    requester="Whole Job Planner" if approval_kind == "plan_step" else "Dashboard",
                    target_device=str(pend.get("target", "pc")),
                    expires_at_epoch=time.time() + float(pend.get("ttl_seconds", 60.0)),
                    exact_preview=preview,
                )
            )

        status_label = (
            "confirmation_required"
            if llm_res.confirmation_required
            else ("error" if llm_res.error else ("offline" if llm_res.offline_mode else "completed"))
        )
        telemetry.record_trace(
            llm_ms=llm_res.llm_ms,
            tool_ms=llm_res.tool_ms,
            total_ms=round((time.perf_counter() - turn_t0) * 1000.0, 2),
            provider=llm_res.provider,
            estimated_tokens=llm_res.estimated_tokens or estimate_tokens(req.text, llm_res.assistant_text),
            tools_called=tool_names,
            status=status_label,
            model=llm_res.provider,
        )
        await dashboard.add_activity(
            user_text=req.text,
            assistant_text=llm_res.assistant_text,
            device=str(llm_res.pending_confirmation["target"]) if llm_res.pending_confirmation else "brain",
            tools=tool_names,
            language=llm_res.detected_language.value,
            status="confirmation_required" if llm_res.confirmation_required else ("error" if llm_res.error else "completed"),
        )
        await dashboard.set_state("Offline Mode" if llm_res.offline_mode else "Idle")
        await dashboard.broadcast("flight_recorder", telemetry.get_summary())
        if llm_res.assistant_text and getattr(cfg, "always_speak_replies", True) and not getattr(cfg, "quiet_mode", False):
            try:
                from brain.tts_queue import speak_reply
                from brain.language import to_sarvam_tts_language

                speak_reply(
                    llm_res.assistant_text,
                    language=to_sarvam_tts_language(llm_res.detected_language),
                    wait=False,
                )
            except Exception as tts_exc:  # noqa: BLE001
                logger.warning("[TTS] Failed to queue spoken reply: %s", tts_exc)
        return {
            "assistant_text": llm_res.assistant_text,
            "language": llm_res.detected_language.value,
            "tool_calls": llm_res.tool_calls,
            "client_actions": llm_res.client_actions,
            "confirmation_required": llm_res.confirmation_required,
            "pending_confirmation": llm_res.pending_confirmation,
            "offline_mode": llm_res.offline_mode,
            "error": llm_res.error,
            "plan": llm_res.plan,
        }

    # ---------------- Multi-Step Task Planner ("Whole Job Mode") ----------------

    @app.get("/api/dashboard/planner")
    async def get_dashboard_planner() -> dict[str, Any]:
        return {
            "active_plan": planner.get_active_plan(),
            "plans": planner.list_plans(limit=10),
        }

    @app.post("/api/dashboard/planner/cancel", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def cancel_active_dashboard_plan() -> dict[str, Any]:
        cancelled = await planner.cancel_plan()
        if cancelled is None:
            return {"ok": False, "error": "No active plan to cancel.", "plan": None}
        if dashboard.approvals:
            for aid, item in list(dashboard.approvals.items()):
                if item.kind == "plan_step":
                    await dashboard.remove_approval(aid)
        return {"ok": True, "plan": cancelled.to_dict()}

    @app.post("/api/dashboard/planner/{plan_id}/cancel", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def cancel_dashboard_plan(plan_id: str) -> dict[str, Any]:
        cancelled = await planner.cancel_plan(plan_id)
        if cancelled is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found.")
        for aid, item in list(dashboard.approvals.items()):
            if item.kind == "plan_step":
                await dashboard.remove_approval(aid)
        return {"ok": True, "plan": cancelled.to_dict()}

    @app.post("/api/dashboard/approvals/{approval_id}", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def dashboard_resolve_approval(approval_id: str, req: ConsentDecisionRequest) -> dict[str, Any]:
        removed = await dashboard.remove_approval(approval_id)
        if removed is None:
            # Try resolving underlying SQLite confirmation directly if present
            if memory.get_confirmation(approval_id) is not None:
                resp = await router.resolve_confirmation(confirmation_id=approval_id, approved=req.approved)
                return resp.model_dump(mode="json")
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval item not found or expired.")

        if removed.kind == "join_request":
            team.resolve_join_request(approval_id, req.approved)
            return {"approval_id": approval_id, "kind": "join_request", "approved": req.approved}
        if removed.kind == "consent":
            team.resolve_consent(approval_id, req.approved)
            return {"approval_id": approval_id, "kind": "consent", "approved": req.approved}
        if removed.kind == "skill_approval":
            slug = removed.target_device
            if req.approved:
                skills.set_approved(slug, True)
            else:
                skills.delete_skill(slug)
            return {"approval_id": approval_id, "kind": "skill_approval", "skill": slug, "approved": req.approved}
        if removed.kind == "routine_step":
            res = await routines.resume_routine(
                approval_id,
                approved=req.approved,
                safety_gate=safety_gate,
                execute_step=_execute_routine_step,
            )
            return {"approval_id": approval_id, "kind": "routine_step", "approved": req.approved, "routine_result": res}
        if removed.kind == "plan_step":
            res_plan = await planner.resume_plan(
                approval_id,
                approved=req.approved,
                safety_gate=v_agent.safety_gate,
                execute_step=v_agent.execute_tool,
            )
            if res_plan is not None and res_plan.status == "waiting_for_approval" and res_plan.active_approval_id:
                waiting_step = next(
                    (s for s in res_plan.steps if s.approval_id == res_plan.active_approval_id),
                    None,
                )
                if waiting_step is not None:
                    preview = build_approval_preview(
                        waiting_step.tool,
                        waiting_step.arguments,
                        target=waiting_step.target,
                        reason=f"Whole Job Mode step '{waiting_step.title}' requires approval.",
                    )
                    await dashboard.add_approval(
                        DashboardApproval(
                            approval_id=res_plan.active_approval_id,
                            kind="plan_step",
                            title=f"Confirm: {waiting_step.tool.replace('_', ' ')}",
                            description=preview["preview_text"],
                            requester="Whole Job Planner",
                            target_device=waiting_step.target,
                            expires_at_epoch=time.time() + 120.0,
                            exact_preview=preview,
                        )
                    )
            return {
                "approval_id": approval_id,
                "kind": "plan_step",
                "approved": req.approved,
                "plan": res_plan.to_dict() if res_plan is not None else None,
            }

        # Confirmation kind: check SQLite ConfirmationRecord first, else VoiceLLMAgent ConfirmationManager
        if memory.get_confirmation(approval_id) is not None:
            resp = await router.resolve_confirmation(confirmation_id=approval_id, approved=req.approved)
            return resp.model_dump(mode="json")

        decision_word = "yes" if req.approved else "no"
        # Match session by looking up active pending action with matching confirmation_id
        target_session = None
        for sid, act in list(v_agent.confirmations._pending.items()):  # noqa: SLF001
            if act.confirmation_id == approval_id:
                target_session = sid
                break
        if target_session is not None:
            llm_res = await v_agent.generate_reply(decision_word, session_id=target_session)
            await dashboard.add_activity(
                user_text=f"[{'Allow' if req.approved else 'Deny'}] {removed.title}",
                assistant_text=llm_res.assistant_text,
                device=removed.target_device,
                tools=[t.get("name", "") for t in llm_res.tool_calls if t.get("name")],
                language=llm_res.detected_language.value,
                status="error" if llm_res.error else "completed",
            )
            return {
                "approval_id": approval_id,
                "approved": req.approved,
                "assistant_text": llm_res.assistant_text,
                "tool_calls": llm_res.tool_calls,
                "client_actions": llm_res.client_actions,
            }
        return {"approval_id": approval_id, "approved": req.approved, "status": "resolved"}

    # ---------------- ntfy Push Notification & 1-Tap Approval Bridge ----------------

    @app.post("/api/approvals/{approval_id}/ntfy-decision")
    async def ntfy_approval_decision(
        approval_id: str,
        decision: str,
        x_approval_token: str | None = Header(default=None, alias="X-Approval-Token"),
    ) -> dict[str, Any]:
        """Dedicated single-use callback endpoint for 1-tap ``ntfy`` Allow/Deny buttons.

        Never uses ``JARVIS_AUTH_TOKEN`` — authenticated strictly by a short-lived,
        single-use ``X-Approval-Token`` bound to ``(approval_id, decision)``.
        """
        dec = (decision or "").strip().lower()
        ok, reason = approval_tokens.consume(x_approval_token, approval_id=approval_id, decision=dec)
        if not ok:
            code = status.HTTP_400_BAD_REQUEST if reason == "invalid_decision" else status.HTTP_403_FORBIDDEN
            raise HTTPException(status_code=code, detail=f"Approval token rejected: {reason}.")
        approved = dec == "allow"
        res = await dashboard_resolve_approval(approval_id, ConsentDecisionRequest(approved=approved))
        return {
            "ok": True,
            "approval_id": approval_id,
            "decision": dec,
            "approved": approved,
            "result": res,
        }

    @app.get("/api/dashboard/ntfy/status", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def get_ntfy_status() -> dict[str, Any]:
        weak, warning = is_weak_ntfy_topic(ntfy.topic) if ntfy.topic else (False, "")
        return {
            "enabled": ntfy.enabled,
            "ready": ntfy.is_ready,
            "server_url": ntfy.server_url,
            "topic_set": bool(ntfy.topic),
            "topic_weak": bool(weak),
            "topic_warning": warning,
            "token_set": bool(ntfy.token),
            "callback_base_url": ntfy.callback_base_url,
        }

    @app.post("/api/dashboard/ntfy/generate-topic", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def ntfy_generate_topic() -> dict[str, Any]:
        new_topic = generate_ntfy_topic()
        updated = settings_store.update({"ntfy_topic": new_topic})
        cfg.ntfy_topic = updated.ntfy_topic
        ntfy.configure(topic=updated.ntfy_topic)
        subscribe_url = ntfy.get_subscribe_url()
        qr_uri = build_svg_qr_data_uri(subscribe_url) if subscribe_url else ""
        return {
            "ok": True,
            "ntfy_topic": updated.ntfy_topic,
            "subscribe_url": subscribe_url,
            "qr": qr_uri,
            "settings": _settings_response_payload(),
        }

    @app.get("/api/dashboard/ntfy/qr", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def get_ntfy_qr() -> dict[str, Any]:
        subscribe_url = ntfy.get_subscribe_url()
        if not subscribe_url:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No ntfy topic configured yet.")
        weak, warning = is_weak_ntfy_topic(ntfy.topic)
        return {
            "server_url": ntfy.server_url,
            "subscribe_url": subscribe_url,
            "topic_weak": bool(weak),
            "topic_warning": warning,
            "qr": build_svg_qr_data_uri(subscribe_url),
        }

    @app.post("/api/dashboard/ntfy/test", dependencies=[Depends(require_owner_or_local_dashboard)])
    async def send_ntfy_test_alert() -> dict[str, Any]:
        if not ntfy.topic:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Set or generate a secret ntfy topic first.")
        res = await ntfy.send_test_alert(force=True)
        return res

    @app.post("/api/dashboard/team-memory")
    async def dashboard_add_team_memory(req: TeamMemoryRequest) -> dict[str, Any]:
        return memory.remember_fact(
            req.key,
            req.value,
            category=req.category,
            scope="team",
            owner_name=req.owner_name,
        )

    @app.delete("/api/dashboard/team-memory/{key}")
    async def dashboard_delete_team_memory(key: str) -> dict[str, Any]:
        deleted = memory.forget_fact(key, scope="team")
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team memory key not found.")
        return {"deleted": key.strip().lower()}

    @app.websocket("/ws/dashboard")
    async def ws_dashboard(websocket: WebSocket) -> None:
        await dashboard.connect(websocket)
        try:
            await websocket.send_json({"type": "snapshot", "payload": dashboard.snapshot()})
            while True:
                incoming = await websocket.receive_text()
                if incoming == "ping":
                    await websocket.send_json({"type": "pong"})
                    continue
                try:
                    msg = json.loads(incoming)
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("type") == "ar_command":
                    cmd_text = str(msg.get("text") or "").strip()
                    if cmd_text:
                        await ar_hologram.dispatch_voice_command(cmd_text)
                elif isinstance(msg, dict) and msg.get("type") in {"robot_emergency_stop", "emergency_stop"}:
                    reason = str(msg.get("reason") or "Dashboard WebSocket Emergency Stop")
                    await robot.EMERGENCY_STOP(reason=reason, source="dashboard_ws")
                elif isinstance(msg, dict) and msg.get("type") == "cancel_plan":
                    plan_id = msg.get("plan_id")
                    await planner.cancel_plan(str(plan_id) if plan_id else None)
        except WebSocketDisconnect:
            pass
        finally:
            await dashboard.disconnect(websocket)

    @app.websocket("/ws/vision")
    async def ws_vision(websocket: WebSocket) -> None:
        """Authenticated real-world camera vision WebSocket (Snap & Ask + 1-fps Live Vision)."""
        await websocket.accept()
        if not await verify_websocket_auth(websocket, cfg, require_owner=True):
            return

        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except ValueError as exc:
                    await websocket.send_json({"type": "error", "error": f"Invalid JSON: {exc}"})
                    continue

                device_name = str(msg.get("device_name") or "my_phone").strip()
                owner_name = str(msg.get("owner_name") or "User").strip()
                question = str(msg.get("question") or msg.get("prompt") or "Describe what you see.")
                save_photo = bool(msg.get("save_photo", False))
                img_b64 = str(msg.get("image_base64") or "").strip()
                if not img_b64:
                    await websocket.send_json({"type": "error", "error": "Missing image_base64 payload."})
                    continue
                try:
                    image_bytes = base64.b64decode(img_b64)
                except ValueError as exc:
                    await websocket.send_json({"type": "error", "error": f"Invalid base64 image: {exc}"})
                    continue

                try:
                    result = await cam_vision.process_frame(
                        image_bytes,
                        question,
                        device_name=device_name,
                        owner_name=owner_name,
                        save_to_project_files=save_photo,
                    )
                except Exception as exc:  # noqa: BLE001
                    await websocket.send_json(
                        {
                            "type": "error",
                            "blocked": False,
                            "error": str(exc),
                            "temp_deleted": True,
                        }
                    )
                    continue
                if not result["ok"]:
                    await websocket.send_json(
                        {
                            "type": "error",
                            "blocked": result.get("blocked", False),
                            "error": result["error"],
                            "temp_deleted": result.get("temp_deleted", True),
                        }
                    )
                    continue

                await websocket.send_json(
                    {
                        "type": "vision_response",
                        **result,
                    }
                )
        except WebSocketDisconnect:
            pass

    @app.websocket("/ws/voice")
    async def ws_voice(websocket: WebSocket) -> None:
        """Voice loop WebSocket: audio (WAV or raw 16kHz PCM16) / text -> STT -> Gemini -> TTS."""
        await websocket.accept()
        if not await verify_websocket_auth(websocket, cfg):
            return

        is_wristband = websocket.query_params.get("client", "").lower() == "wristband"

        try:
            while True:
                incoming = await websocket.receive()
                if incoming.get("type") == "websocket.disconnect":
                    break

                session_id = "wristband" if is_wristband else "default"
                want_audio = True
                language_hint: str | None = None
                transcript = ""
                audio_bytes: bytes | None = None
                input_sample_rate = 16000
                output_sample_rate = 16000 if is_wristband else cfg.sarvam_tts_sample_rate
                output_codec = "wav" if is_wristband else cfg.sarvam_tts_codec

                if incoming.get("bytes") is not None:
                    audio_bytes = ensure_wav_bytes(incoming["bytes"], sample_rate=input_sample_rate, channels=1)
                elif incoming.get("text") is not None:
                    try:
                        msg = json.loads(incoming["text"])
                    except ValueError as exc:
                        await websocket.send_json({"type": "error", "error": f"Invalid JSON: {exc}"})
                        continue

                    msg_type = str(msg.get("type", "")).lower().strip()
                    if msg_type == "ping":
                        await websocket.send_json({"type": "pong"})
                        continue

                    if str(msg.get("client", "")).lower() == "wristband":
                        is_wristband = True
                        output_sample_rate = 16000
                        output_codec = "wav"
                    if msg.get("sample_rate"):
                        input_sample_rate = int(msg["sample_rate"])
                        output_sample_rate = int(msg["sample_rate"])

                    session_id = str(msg.get("session_id") or ("wristband" if is_wristband else "default"))
                    want_audio = bool(msg.get("synthesize_audio", True))
                    language_hint = msg.get("language_code") or None

                    if msg_type == "audio" or msg.get("audio_base64"):
                        raw_b64 = str(msg.get("audio_base64", "")).strip()
                        if not raw_b64:
                            await websocket.send_json({"type": "error", "error": "Missing audio_base64 payload."})
                            continue
                        try:
                            decoded = base64.b64decode(raw_b64)
                        except ValueError as exc:
                            await websocket.send_json({"type": "error", "error": f"Invalid base64 audio: {exc}"})
                            continue
                        audio_bytes = ensure_wav_bytes(decoded, sample_rate=input_sample_rate, channels=1)
                    elif msg_type == "text" or msg.get("text"):
                        transcript = str(msg.get("text", "")).strip()
                        if not transcript:
                            await websocket.send_json({"type": "error", "error": "Empty text payload."})
                            continue
                    else:
                        await websocket.send_json(
                            {"type": "error", "error": "Send type='audio' (audio_base64) or type='text' (text)."}
                        )
                        continue
                else:
                    continue

                turn_t0 = time.perf_counter()
                stt_ms = 0.0
                tts_ms = 0.0
                detected_stt_code = language_hint
                speaker_identity = SpeakerIdentity(name="Host", role="host", score=1.0, matched=False)
                if audio_bytes is not None:
                    if cfg.speaker_id_enabled:
                        try:
                            speaker_identity = speaker_id.identify(audio_bytes)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("Speaker ID failed, failing safe to guest: %s", exc)
                            speaker_identity = SpeakerIdentity(name="Guest", role="guest", score=0.0, matched=False)
                    stt_t0 = time.perf_counter()
                    try:
                        stt_res = await transcribe_audio(
                            audio_bytes,
                            settings=cfg,
                            stt_client=stt,
                            language_code=language_hint,
                        )
                        stt_ms = round((time.perf_counter() - stt_t0) * 1000.0, 2)
                        transcript = stt_res.transcript
                        detected_stt_code = stt_res.language_code or language_hint
                    except SarvamSTTError as exc:
                        stt_ms = round((time.perf_counter() - stt_t0) * 1000.0, 2)
                        telemetry.record_trace(
                            stt_ms=stt_ms,
                            total_ms=round((time.perf_counter() - turn_t0) * 1000.0, 2),
                            provider="sarvam" if cfg.sarvam_api_key else "local",
                            status="error",
                        )
                        await websocket.send_json(
                            {
                                "type": "error",
                                "stage": "stt",
                                "error": str(exc),
                            }
                        )
                        continue

                hud_cmd = await hud.push_voice_command(transcript)
                if hud_cmd is not None:
                    hud_lines = " / ".join(hud_cmd["card"].get("lines") or [])
                    if hud_cmd["action"] == "set_mode":
                        hud_reply = f"HUD switched to {hud_cmd['mode'].replace('_', ' ')}."
                    elif hud_cmd["action"] == "next_step":
                        hud_reply = f"Next step: {hud_lines}" if hud_lines else "Advanced HUD step."
                    elif hud_cmd["action"] == "prev_step":
                        hud_reply = f"Previous step: {hud_lines}" if hud_lines else "Moved back one HUD step."
                    else:
                        hud_reply = hud_lines or "HUD updated."
                    await websocket.send_json(
                        {
                            "type": "voice_response",
                            "session_id": session_id,
                            "transcript": transcript,
                            "assistant_text": hud_reply,
                            "language": "en",
                            "language_code": "en-IN",
                            "tool_calls": [],
                            "confirmation_required": False,
                            "pending_confirmation": None,
                            "offline_mode": False,
                            "hud_command": hud_cmd,
                            "audio_base64": None,
                            "audio_codec": None,
                            "audio_sample_rate": None,
                            "error": None,
                        }
                    )
                    continue

                llm_res = await v_agent.generate_reply(
                    transcript,
                    session_id=session_id,
                    sarvam_language_code=detected_stt_code,
                    speaker_role=speaker_identity.role,
                    speaker_name=speaker_identity.name,
                )
                if llm_res.assistant_text and not llm_res.error:
                    await hud.push_reply(
                        llm_res.assistant_text,
                        language=llm_res.detected_language.value,
                    )

                audio_out_b64: str | None = None
                tts_error: str | None = None
                if want_audio and llm_res.assistant_text and not llm_res.error:
                    tts_t0 = time.perf_counter()
                    try:
                        tts_bytes = await synthesize_speech(
                            llm_res.assistant_text,
                            llm_res.language_code,
                            settings=cfg,
                            tts_client=tts,
                            sample_rate=output_sample_rate,
                            codec=output_codec,
                        )
                        audio_out_b64 = base64.b64encode(tts_bytes).decode("ascii")
                    except SarvamTTSError as exc:
                        tts_error = str(exc)
                    finally:
                        tts_ms = round((time.perf_counter() - tts_t0) * 1000.0, 2)

                tool_names = [t.get("name", "") for t in llm_res.tool_calls if t.get("name")]
                telemetry.record_trace(
                    stt_ms=stt_ms,
                    llm_ms=float(getattr(llm_res, "llm_ms", 0.0)),
                    tool_ms=float(getattr(llm_res, "tool_ms", 0.0)),
                    tts_ms=tts_ms,
                    total_ms=round((time.perf_counter() - turn_t0) * 1000.0, 2),
                    provider=str(getattr(llm_res, "provider", "") or ("ollama" if not cfg.gemini_api_key else cfg.gemini_model)),
                    estimated_tokens=int(
                        getattr(llm_res, "estimated_tokens", 0)
                        or estimate_tokens(transcript, llm_res.assistant_text)
                    ),
                    tools_called=tool_names,
                    status=(
                        "confirmation_required"
                        if llm_res.confirmation_required
                        else ("error" if (llm_res.error or tts_error) else ("offline" if llm_res.offline_mode else "ok"))
                    ),
                    model=str(getattr(llm_res, "provider", "") or ("ollama" if not cfg.gemini_api_key else cfg.gemini_model)),
                )

                await websocket.send_json(
                    {
                        "type": "voice_response",
                        "session_id": session_id,
                        "transcript": transcript,
                        "assistant_text": llm_res.assistant_text,
                        "language": llm_res.detected_language.value,
                        "language_code": llm_res.language_code,
                        "tool_calls": llm_res.tool_calls,
                        "confirmation_required": llm_res.confirmation_required,
                        "pending_confirmation": llm_res.pending_confirmation,
                        "offline_mode": llm_res.offline_mode,
                        "audio_base64": audio_out_b64,
                        "audio_codec": output_codec if audio_out_b64 else None,
                        "audio_sample_rate": output_sample_rate if audio_out_b64 else None,
                        "error": llm_res.error or tts_error,
                    }
                )
        except WebSocketDisconnect:
            pass

    # ---------------- Milestone 40: Wearable HUD / Smart-Glasses Bridge (/ws/hud) ----------------

    @app.get("/api/hud/state", dependencies=[Depends(require_http_auth)])
    async def get_hud_state() -> dict[str, Any]:
        return hud.snapshot()

    @app.post("/api/hud/mode", dependencies=[Depends(require_http_auth)])
    async def set_hud_mode(req: HudModeRequest) -> dict[str, Any]:
        try:
            card = await hud.push_mode(req.mode)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return {"mode": hud.mode.value, "card": card}

    @app.post("/api/hud/guide", dependencies=[Depends(require_http_auth)])
    async def load_hud_guide(req: HudGuideRequest) -> dict[str, Any]:
        try:
            card = await hud.push_guide(
                req.title,
                req.steps,
                start_index=req.start_index,
                activate=req.activate,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return {"mode": hud.mode.value, "guide": hud.snapshot()["guide"], "card": card}

    @app.post("/api/hud/guide/next", dependencies=[Depends(require_http_auth)])
    async def hud_guide_next() -> dict[str, Any]:
        card = hud.next_step()
        payload = await hud.broadcast_card(card)
        return {"mode": hud.mode.value, "guide": hud.snapshot()["guide"], "card": payload}

    @app.post("/api/hud/guide/prev", dependencies=[Depends(require_http_auth)])
    async def hud_guide_prev() -> dict[str, Any]:
        card = hud.prev_step()
        payload = await hud.broadcast_card(card)
        return {"mode": hud.mode.value, "guide": hud.snapshot()["guide"], "card": payload}

    @app.post("/api/hud/push", dependencies=[Depends(require_http_auth)])
    async def push_hud_card(req: HudPushRequest) -> dict[str, Any]:
        kind = req.kind.strip().lower()
        if kind == "subtitle":
            card = await hud.push_subtitle(
                req.text,
                source_language=req.source_language,
                target_language=req.target_language,
                translated_text=req.translated_text,
            )
        elif kind in {"notification", "alert"}:
            card = await hud.push_notification(
                req.text,
                title=req.title,
                priority=req.priority,
                is_urgent=req.is_urgent or kind == "alert",
                source="notification_m33",
            )
        else:
            card = await hud.push_reply(req.text, language=req.source_language)
        return {"delivered": card is not None, "mode": hud.mode.value, "card": card}

    @app.post("/api/hud/voice", dependencies=[Depends(require_http_auth)])
    async def hud_voice_command(req: HudVoiceCommandRequest) -> dict[str, Any]:
        res = await hud.push_voice_command(req.text)
        if res is None:
            return {"handled": False, "mode": hud.mode.value, "card": None}
        return res

    @app.post("/api/hud/clear", dependencies=[Depends(require_http_auth)])
    async def hud_clear_alert() -> dict[str, Any]:
        card = hud.clear_alert()
        payload = await hud.broadcast_card(card)
        return {"mode": hud.mode.value, "card": payload}

    @app.websocket("/ws/hud")
    async def ws_hud(websocket: WebSocket) -> None:
        """Authenticated Wearable HUD / Smart-Glasses WebSocket pushing 3-line cards."""
        await websocket.accept()
        if not await verify_websocket_auth(websocket, cfg):
            return

        await hud.connect(websocket)
        try:
            await websocket.send_json({"type": "hud_snapshot", "payload": hud.snapshot()})
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except ValueError as exc:
                    await websocket.send_json({"type": "error", "error": f"Invalid JSON: {exc}"})
                    continue

                if not isinstance(msg, dict):
                    await websocket.send_json({"type": "error", "error": "Expected JSON object."})
                    continue

                msg_type = str(msg.get("type") or "").strip().lower()
                if msg_type == "ping":
                    await websocket.send_json({"type": "pong"})
                elif msg_type == "set_mode":
                    try:
                        await hud.push_mode(str(msg.get("mode") or ""))
                    except ValueError as exc:
                        await websocket.send_json({"type": "error", "error": str(exc)})
                elif msg_type == "next_step":
                    await hud.broadcast_card(hud.next_step())
                elif msg_type == "prev_step":
                    await hud.broadcast_card(hud.prev_step())
                elif msg_type == "clear_alert":
                    await hud.broadcast_card(hud.clear_alert())
                elif msg_type == "load_guide":
                    steps = msg.get("steps") or []
                    if not isinstance(steps, list) or not steps:
                        await websocket.send_json({"type": "error", "error": "steps must be a non-empty list."})
                        continue
                    try:
                        await hud.push_guide(
                            str(msg.get("title") or "Guide"),
                            [str(s) for s in steps],
                            start_index=int(msg.get("start_index") or 0),
                            activate=bool(msg.get("activate", True)),
                        )
                    except ValueError as exc:
                        await websocket.send_json({"type": "error", "error": str(exc)})
                elif msg_type == "voice_command":
                    cmd_text = str(msg.get("text") or "").strip()
                    res = await hud.push_voice_command(cmd_text)
                    await websocket.send_json(
                        {
                            "type": "hud_command_result",
                            "payload": res or {"handled": False, "mode": hud.mode.value},
                        }
                    )
                else:
                    await websocket.send_json(
                        {"type": "error", "error": f"Unsupported HUD message type '{msg_type}'"}
                    )
        except WebSocketDisconnect:
            pass
        finally:
            await hud.disconnect(websocket)

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        """Wave 3: Full-duplex Live 1-FPS Camera Eyes Coach using gemini-live-1 (owner-only)."""
        await websocket.accept()
        if not await verify_websocket_auth(websocket, cfg, require_owner=True):
            return
        model_override = websocket.query_params.get("model") or None
        bridge = LiveBridgeSession(
            settings=cfg,
            model=model_override,
            genai_client=genai_client,
            min_speech_seconds=cfg.barge_in_min_speech_seconds,
        )
        try:
            await bridge.serve_websocket(websocket)
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.warning("Live bridge session error: %s", exc)
            try:
                await websocket.send_json({"type": "error", "error": str(exc)})
            except Exception:  # noqa: BLE001
                pass

    @app.websocket("/ws/agent")
    async def ws_agent(websocket: WebSocket) -> None:
        await websocket.accept()
        if not await verify_websocket_auth(websocket, cfg, require_owner=True):
            return

        device_id: str | None = None
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    frame = WSFrame.model_validate_json(raw)
                except Exception as exc:  # noqa: BLE001
                    err_frame = WSFrame(
                        type=MessageType.ERROR,
                        payload={"error": f"Invalid WSFrame: {exc}"},
                    )
                    await websocket.send_text(err_frame.model_dump_json())
                    continue

                if frame.type == MessageType.REGISTER:
                    info = DeviceInfo.model_validate(frame.payload)
                    try:
                        await device_hub.register(info, websocket)
                    except PermissionError as exc:
                        await websocket.send_text(
                            WSFrame(type=MessageType.ERROR, payload={"error": str(exc)}).model_dump_json()
                        )
                        await websocket.close(code=1008, reason="Device not paired")
                        return
                    device_id = info.device_id
                    ack = WSFrame(
                        type=MessageType.REGISTERED,
                        payload={"device_id": device_id, "status": "connected"},
                    )
                    await websocket.send_text(ack.model_dump_json())
                elif frame.type == MessageType.HEARTBEAT:
                    pong = WSFrame(
                        type=MessageType.HEARTBEAT,
                        payload={"status": "alive", "device_id": device_id or ""},
                    )
                    await websocket.send_text(pong.model_dump_json())
                elif frame.type == MessageType.TOOL_RESULT:
                    result = ToolExecutionResult.model_validate(frame.payload)
                    await device_hub.handle_tool_result(result)
                elif frame.type == MessageType.CONFIRMATION_RESPONSE:
                    conf_id = str(frame.payload.get("confirmation_id", ""))
                    approved = bool(frame.payload.get("approved", False))
                    decision_resp = await router.resolve_confirmation(
                        confirmation_id=conf_id,
                        approved=approved,
                    )
                    reply_frame = WSFrame(
                        type=MessageType.SPOKEN_REPLY,
                        payload=decision_resp.model_dump(mode="json"),
                    )
                    await websocket.send_text(reply_frame.model_dump_json())
                elif frame.type == MessageType.NOTIFICATION_EVENT:
                    notifications.ingest(frame.payload)
                else:
                    err_frame = WSFrame(
                        type=MessageType.ERROR,
                        payload={"error": f"Unsupported message type '{frame.type.value}'"},
                    )
                    await websocket.send_text(err_frame.model_dump_json())
        except WebSocketDisconnect:
            pass
        finally:
            if device_id:
                await device_hub.unregister(device_id, websocket=websocket)

    return app


app = create_app()
