(() => {
  const stateBadge = document.getElementById("stateBadge");
  const stateDot = document.getElementById("stateDot");
  const approvalSection = document.getElementById("approvalSection");
  const approvalCount = document.getElementById("approvalCount");
  const approvalList = document.getElementById("approvalList");
  const deviceList = document.getElementById("deviceList");
  const onlineCount = document.getElementById("onlineCount");
  const teamMemoryList = document.getElementById("teamMemoryList");
  const mcpServerList = document.getElementById("mcpServerList");
  const mcpSummary = document.getElementById("mcpSummary");
  const speakerList = document.getElementById("speakerList");
  const speakerSummary = document.getElementById("speakerSummary");
  const gestureStatusPill = document.getElementById("gestureStatusPill");
  const gestureToggleBtn = document.getElementById("gestureToggleBtn");
  const gestureMeta = document.getElementById("gestureMeta");
  const gestureMappingList = document.getElementById("gestureMappingList");
  const emergencyStopBtn = document.getElementById("emergencyStopBtn");
  const robotBackendBadge = document.getElementById("robotBackendBadge");
  const robotLabModeBadge = document.getElementById("robotLabModeBadge");
  const robotEstopBadge = document.getElementById("robotEstopBadge");
  const robotLabModeBtn = document.getElementById("robotLabModeBtn");
  const robotEstopBtn = document.getElementById("robotEstopBtn");
  const robotResetBtn = document.getElementById("robotResetBtn");
  const robotStatusMeta = document.getElementById("robotStatusMeta");
  const robotPoseReadout = document.getElementById("robotPoseReadout");
  const meetingBanner = document.getElementById("meetingBanner");
  const meetingBannerText = document.getElementById("meetingBannerText");
  const urgentAlertsSection = document.getElementById("urgentAlertsSection");
  const urgentAlertsCount = document.getElementById("urgentAlertsCount");
  const urgentAlertsList = document.getElementById("urgentAlertsList");
  const personaSelect = document.getElementById("personaSelect");
  const voicePresetSelect = document.getElementById("voicePresetSelect");
  const fieldModeBtn = document.getElementById("fieldModeBtn");
  const fieldModeInfo = document.getElementById("fieldModeInfo");
  const runCheckupBtn = document.getElementById("runCheckupBtn");
  const diagnosticsOutput = document.getElementById("diagnosticsOutput");
  const chartsGallery = document.getElementById("chartsGallery");
  const skillsList = document.getElementById("skillsList");
  const skillsSummary = document.getElementById("skillsSummary");
  const overnightList = document.getElementById("overnightList");
  const overnightSummary = document.getElementById("overnightSummary");
  const studyDueCount = document.getElementById("studyDueCount");
  const studyStreakBadge = document.getElementById("studyStreakBadge");
  const studyLangSelect = document.getElementById("studyLangSelect");
  const startQuizBtn = document.getElementById("startQuizBtn");
  const studySummary = document.getElementById("studySummary");
  const studyWeakTopics = document.getElementById("studyWeakTopics");
  const studyQuizPanel = document.getElementById("studyQuizPanel");
  const studyQuizProgress = document.getElementById("studyQuizProgress");
  const studyQuizCitation = document.getElementById("studyQuizCitation");
  const studyQuizQuestion = document.getElementById("studyQuizQuestion");
  const studyAnswerForm = document.getElementById("studyAnswerForm");
  const studyAnswerInput = document.getElementById("studyAnswerInput");
  const studyQuizFeedback = document.getElementById("studyQuizFeedback");
  const presenceStateBadge = document.getElementById("presenceStateBadge");
  const presenceMeta = document.getElementById("presenceMeta");
  const presenceModeBadge = document.getElementById("presenceModeBadge");
  const presenceSilentBanner = document.getElementById("presenceSilentBanner");
  const presenceRulesList = document.getElementById("presenceRulesList");
  const focusScoreBadge = document.getElementById("focusScoreBadge");
  const focusShieldBadge = document.getElementById("focusShieldBadge");
  const focusToggleBtn = document.getElementById("focusToggleBtn");
  const focusNudgeBanner = document.getElementById("focusNudgeBanner");
  const focusRulesList = document.getElementById("focusRulesList");
  const briefingCard = document.getElementById("briefingCard");
  const briefingTitle = document.getElementById("briefingTitle");
  const briefingMeta = document.getElementById("briefingMeta");
  const briefingQuietBadge = document.getElementById("briefingQuietBadge");
  const briefingPlayBtn = document.getElementById("briefingPlayBtn");
  const briefingRunBtn = document.getElementById("briefingRunBtn");
  const briefingDismissBtn = document.getElementById("briefingDismissBtn");
  const briefingChips = document.getElementById("briefingChips");
  const briefingUrgentChip = document.getElementById("briefingUrgentChip");
  const briefingDigestChip = document.getElementById("briefingDigestChip");
  const briefingDraftChip = document.getElementById("briefingDraftChip");
  const briefingSilentChip = document.getElementById("briefingSilentChip");
  const briefingBullets = document.getElementById("briefingBullets");
  const briefingDrafts = document.getElementById("briefingDrafts");
  const briefingDraftsList = document.getElementById("briefingDraftsList");
  const proactiveBriefingToggle = document.getElementById("proactiveBriefingToggle");
  const briefingTimeInput = document.getElementById("briefingTimeInput");
  const dndEnabledToggle = document.getElementById("dndEnabledToggle");
  const dndStartInput = document.getElementById("dndStartInput");
  const dndEndInput = document.getElementById("dndEndInput");
  const ntfyEnabledToggle = document.getElementById("ntfyEnabledToggle");
  const ntfyStatusBadge = document.getElementById("ntfyStatusBadge");
  const ntfyServerUrlInput = document.getElementById("ntfyServerUrlInput");
  const ntfyTopicInput = document.getElementById("ntfyTopicInput");
  const ntfyTopicMaskedHint = document.getElementById("ntfyTopicMaskedHint");
  const ntfyTopicWarning = document.getElementById("ntfyTopicWarning");
  const ntfyTokenInput = document.getElementById("ntfyTokenInput");
  const ntfyTokenMaskedHint = document.getElementById("ntfyTokenMaskedHint");
  const ntfyCallbackUrlInput = document.getElementById("ntfyCallbackUrlInput");
  const ntfyGenerateTopicBtn = document.getElementById("ntfyGenerateTopicBtn");
  const ntfyCopyTopicBtn = document.getElementById("ntfyCopyTopicBtn");
  const ntfyShowQrBtn = document.getElementById("ntfyShowQrBtn");
  const ntfyQrBox = document.getElementById("ntfyQrBox");
  const ntfyQrImg = document.getElementById("ntfyQrImg");
  const ntfySubscribeUrlText = document.getElementById("ntfySubscribeUrlText");
  const ntfyTestAlertBtn = document.getElementById("ntfyTestAlertBtn");
  const ntfyFeedbackText = document.getElementById("ntfyFeedbackText");
  let lastNtfySubscribeUrl = "";
  const swarmPoolSummary = document.getElementById("swarmPoolSummary");
  const swarmActiveModelBadge = document.getElementById("swarmActiveModelBadge");
  const swarmReleaseTag = document.getElementById("swarmReleaseTag");
  const swarmWarningBanner = document.getElementById("swarmWarningBanner");
  const swarmNodeList = document.getElementById("swarmNodeList");
  const swarmRetryBtn = document.getElementById("swarmRetryBtn");
  const brainModeToggle = document.getElementById("brainModeToggle");
  const activityFeed = document.getElementById("activityFeed");
  const wsStatus = document.getElementById("wsStatus");
  const commandForm = document.getElementById("commandForm");
  const commandInput = document.getElementById("commandInput");
  const teamMemoryForm = document.getElementById("teamMemoryForm");
  const tabOverview = document.getElementById("tabOverview");
  const tabHealthSpeed = document.getElementById("tabHealthSpeed");
  const tabSettings = document.getElementById("tabSettings");
  const overviewView = document.getElementById("overviewView");
  const healthSpeedView = document.getElementById("healthSpeedView");
  const settingsView = document.getElementById("settingsView");
  // Settings & First-Run Wizard elements
  const settingsSavedBadge = document.getElementById("settingsSavedBadge");
  const settingsStatusBanner = document.getElementById("settingsStatusBanner");
  const settingsBrainTag = document.getElementById("settingsBrainTag");
  const brainCloudBtn = document.getElementById("brainCloudBtn");
  const brainOllamaBtn = document.getElementById("brainOllamaBtn");
  const geminiKeyInput = document.getElementById("geminiKeyInput");
  const sarvamKeyInput = document.getElementById("sarvamKeyInput");
  const geminiKeyStatus = document.getElementById("geminiKeyStatus");
  const sarvamKeyStatus = document.getElementById("sarvamKeyStatus");
  const toggleGeminiKeyBtn = document.getElementById("toggleGeminiKeyBtn");
  const toggleSarvamKeyBtn = document.getElementById("toggleSarvamKeyBtn");
  const clearGeminiKeyBtn = document.getElementById("clearGeminiKeyBtn");
  const clearSarvamKeyBtn = document.getElementById("clearSarvamKeyBtn");
  const ollamaModelInput = document.getElementById("ollamaModelInput");
  const ollamaUrlInput = document.getElementById("ollamaUrlInput");
  const geminiLiveModelInput = document.getElementById("geminiLiveModelInput");
  const langEnCheck = document.getElementById("langEnCheck");
  const langMrCheck = document.getElementById("langMrCheck");
  const langHiCheck = document.getElementById("langHiCheck");
  const settingsPersonalitySelect = document.getElementById("settingsPersonalitySelect");
  const launchAtStartupToggle = document.getElementById("launchAtStartupToggle");
  const storeInteractionsToggle = document.getElementById("storeInteractionsToggle");
  const experimentalBrowserControlToggle = document.getElementById("experimentalBrowserControlToggle");
  const browserComputerUseModelInput = document.getElementById("browserComputerUseModelInput");
  const stopBrowserAgentBtn = document.getElementById("stopBrowserAgentBtn");
  const checkUpdatesBtn = document.getElementById("checkUpdatesBtn");
  const updateStatusText = document.getElementById("updateStatusText");
  const exportBackupBtn = document.getElementById("exportBackupBtn");
  const restoreBackupInput = document.getElementById("restoreBackupInput");
  const backupStatusText = document.getElementById("backupStatusText");
  const memSearchInput = document.getElementById("memSearchInput");
  const memSearchBtn = document.getElementById("memSearchBtn");
  const memKeyInput = document.getElementById("memKeyInput");
  const memValInput = document.getElementById("memValInput");
  const memSaveBtn = document.getElementById("memSaveBtn");
  const memListContainer = document.getElementById("memListContainer");
  const memCleanupBtn = document.getElementById("memCleanupBtn");
  const memCleanupStatus = document.getElementById("memCleanupStatus");
  const routinesCountBadge = document.getElementById("routinesCountBadge");
  const routinesStatusBanner = document.getElementById("routinesStatusBanner");
  const routineNameInput = document.getElementById("routineNameInput");
  const routineDescInput = document.getElementById("routineDescInput");
  const routineStepsInput = document.getElementById("routineStepsInput");
  const routineSaveBtn = document.getElementById("routineSaveBtn");
  const routineClearBtn = document.getElementById("routineClearBtn");
  const routinesListContainer = document.getElementById("routinesListContainer");
  const mcpPluginsSummary = document.getElementById("mcpPluginsSummary");
  const mcpPluginsList = document.getElementById("mcpPluginsList");
  const brainNoticeBanner = document.getElementById("brainNoticeBanner");
  const brainNoticeText = document.getElementById("brainNoticeText");
  const settingsPathsSummary = document.getElementById("settingsPathsSummary");
  const saveSettingsBtn = document.getElementById("saveSettingsBtn");
  const openWizardBtn = document.getElementById("openWizardBtn");
  const runSelfTestBtn = document.getElementById("runSelfTestBtn");
  const pairQrContainer = document.getElementById("pairQrContainer");
  const pairServerUrl = document.getElementById("pairServerUrl");
  const pairAuthToken = document.getElementById("pairAuthToken");
  const pairTokenStatus = document.getElementById("pairTokenStatus");
  const togglePairTokenBtn = document.getElementById("togglePairTokenBtn");
  const refreshPairQrBtn = document.getElementById("refreshPairQrBtn");
  const copyPairPayloadBtn = document.getElementById("copyPairPayloadBtn");
  const regenPairTokenBtn = document.getElementById("regenPairTokenBtn");
  const setupWizardModal = document.getElementById("setupWizardModal");
  const wizardSkipBtn = document.getElementById("wizardSkipBtn");
  const wizardBackBtn = document.getElementById("wizardBackBtn");
  const wizardNextBtn = document.getElementById("wizardNextBtn");
  const wizardFinishBtn = document.getElementById("wizardFinishBtn");
  const wizCloudBtn = document.getElementById("wizCloudBtn");
  const wizOllamaBtn = document.getElementById("wizOllamaBtn");
  const wizGeminiKey = document.getElementById("wizGeminiKey");
  const wizSarvamKey = document.getElementById("wizSarvamKey");
  const wizLangEn = document.getElementById("wizLangEn");
  const wizLangMr = document.getElementById("wizLangMr");
  const wizLangHi = document.getElementById("wizLangHi");
  const wizPersonality = document.getElementById("wizPersonality");
  const wizQrContainer = document.getElementById("wizQrContainer");
  const wizQrUrl = document.getElementById("wizQrUrl");
  const hsRefreshBtn = document.getElementById("hsRefreshBtn");
  const hsOtelPill = document.getElementById("hsOtelPill");
  const hsAvgTotal = document.getElementById("hsAvgTotal");
  const hsTotalTurns = document.getElementById("hsTotalTurns");
  const hsTodayTokens = document.getElementById("hsTodayTokens");
  const hsUsageBar = document.getElementById("hsUsageBar");
  const hsUsageMeta = document.getElementById("hsUsageMeta");
  const hsErrorCount = document.getElementById("hsErrorCount");
  const hsErrorMeta = document.getElementById("hsErrorMeta");
  const hsToolAvgChip = document.getElementById("hsToolAvgChip");
  const hsAvgStt = document.getElementById("hsAvgStt");
  const hsAvgLlm = document.getElementById("hsAvgLlm");
  const hsAvgTts = document.getElementById("hsAvgTts");
  const hsBarStt = document.getElementById("hsBarStt");
  const hsBarLlm = document.getElementById("hsBarLlm");
  const hsBarTts = document.getElementById("hsBarTts");
  const hsTracesBody = document.getElementById("hsTracesBody");
  const hsTracesMeta = document.getElementById("hsTracesMeta");

  let approvals = [];

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function renderState(stateText) {
    const s = stateText || "Idle";
    const lowered = s.toLowerCase();
    const _sbt = document.getElementById("stateBadgeText");
    if (_sbt) {
      _sbt.textContent = lowered.includes("offline") ? "Not Connected" : (lowered === "idle" ? "Core Online" : s);
    } else if (stateBadge) {
      stateBadge.textContent = s;
    }
    if (stateDot) stateDot.className = "logo-dot";
    if (stateBadge) stateBadge.className = "status-pill ios-pill";
    if (lowered.includes("listen")) { if (stateDot) stateDot.classList.add("listening"); }
    else if (lowered.includes("think")) { if (stateDot) stateDot.classList.add("thinking"); }
    else if (lowered.includes("speak")) { if (stateDot) stateDot.classList.add("speaking"); }
    else if (lowered.includes("offline")) {
      if (stateDot) stateDot.classList.add("offline");
      if (stateBadge) stateBadge.classList.add("offline");
    } else if (typeof window.__jarvisHideError === "function") {
      window.__jarvisHideError();
    }
  }

  function renderPcAgentStatus(connected) {
    const badge = document.getElementById("pcAgentStatusBadge");
    if (!badge) return;
    if (connected) {
      badge.textContent = "PC Agent: Connected";
      badge.title = "Local Windows PC Agent is connected to Brain";
      badge.style.color = "#82FFCA";
      badge.style.borderColor = "rgba(34, 229, 139, 0.4)";
      badge.style.background = "rgba(34, 229, 139, 0.12)";
    } else {
      badge.textContent = "PC Agent: Disconnected";
      badge.title = "Local Windows PC Agent is offline — open Advanced Settings to reconnect";
      badge.style.color = "#FFB0BE";
      badge.style.borderColor = "rgba(255, 77, 106, 0.45)";
      badge.style.background = "rgba(255, 77, 106, 0.14)";
    }
  }

  function renderDevices(devices) {
    const pcConnected = Array.isArray(devices) && devices.some(
      (d) => d && d.online && (d.device_type === "pc" || d.device_id === "pc")
    );
    renderPcAgentStatus(pcConnected);
    if (!devices || devices.length === 0) {
      deviceList.innerHTML = '<p class="empty-state">No devices registered yet.</p>';
      onlineCount.textContent = "0 online";
      return;
    }
    const online = devices.filter((d) => d.online).length;
    onlineCount.textContent = `${online} online`;
    deviceList.innerHTML = devices
      .map(
        (d) => `
        <div class="device-row">
          <div class="device-left">
            <span class="dot ${d.online ? "online" : ""}"></span>
            <div>
              <div class="device-name">${escapeHtml(d.label || d.device_id)}</div>
              <div class="device-sub">${escapeHtml(d.device_type || "device")}${d.owner ? " • " + escapeHtml(d.owner) : ""}</div>
            </div>
          </div>
          <div>
            ${d.is_paused ? '<span class="badge-paused">Paused</span>' : `<span class="muted">${d.online ? "Online" : "Offline"}</span>`}
          </div>
        </div>`
      )
      .join("");
  }

  const plannerCard = document.getElementById("plannerCard");
  const plannerGoal = document.getElementById("plannerGoal");
  const plannerProgress = document.getElementById("plannerProgress");
  const plannerStatusBadge = document.getElementById("plannerStatusBadge");
  const plannerStepsList = document.getElementById("plannerStepsList");
  const plannerVerifyNote = document.getElementById("plannerVerifyNote");
  const cancelPlanBtn = document.getElementById("cancelPlanBtn");
  let activePlanId = null;

  function _planStatusClass(statusText) {
    const low = String(statusText || "").toLowerCase();
    if (low === "running") return "running";
    if (low.includes("waiting")) return "waiting";
    if (low === "done") return "done";
    if (low === "recovered") return "recovered";
    if (low === "failed") return "failed";
    if (low === "cancelled") return "cancelled";
    return "pending";
  }

  function renderActivePlan(plan) {
    if (!plannerCard || !plannerStepsList) return;
    if (!plan || !Array.isArray(plan.steps) || plan.steps.length === 0) {
      activePlanId = null;
      plannerCard.hidden = true;
      return;
    }
    activePlanId = plan.plan_id || null;
    plannerCard.hidden = false;
    if (plannerGoal) plannerGoal.textContent = plan.goal || "";
    const completed = Number(plan.completed_steps || 0);
    const total = Number(plan.total_steps || plan.steps.length);
    if (plannerProgress) plannerProgress.textContent = `${completed} / ${total}`;
    const st = String(plan.status || "running");
    if (plannerStatusBadge) {
      plannerStatusBadge.textContent = st.replace(/_/g, " ");
      plannerStatusBadge.className = `planner-status-badge ${st}`;
    }
    if (cancelPlanBtn) {
      const canCancel = st === "planning" || st === "running" || st === "waiting_for_approval";
      cancelPlanBtn.hidden = !canCancel;
      cancelPlanBtn.disabled = !canCancel;
    }
    plannerStepsList.innerHTML = plan.steps
      .map((s) => {
        const pillCls = _planStatusClass(s.status);
        const detail = s.error || s.fallback_note || s.output_summary || s.tool || "";
        return `
          <li class="planner-step-row">
            <div class="planner-step-main">
              <span class="planner-step-title">${escapeHtml(String(s.index || "") + ". " + (s.title || s.tool || "Step"))}</span>
              ${detail ? `<span class="planner-step-detail">${escapeHtml(detail)}</span>` : ""}
            </div>
            <span class="planner-step-pill ${pillCls}">${escapeHtml(s.status || "Pending")}</span>
          </li>`;
      })
      .join("");
    if (plannerVerifyNote) {
      const note = plan.summary || plan.verification_note || "";
      if (note && (st === "completed" || st === "failed" || st === "cancelled")) {
        plannerVerifyNote.textContent = note;
        plannerVerifyNote.hidden = false;
      } else {
        plannerVerifyNote.hidden = true;
      }
    }
  }

  if (cancelPlanBtn) {
    cancelPlanBtn.addEventListener("click", async () => {
      cancelPlanBtn.disabled = true;
      const url = activePlanId
        ? `/api/dashboard/planner/${encodeURIComponent(activePlanId)}/cancel`
        : "/api/dashboard/planner/cancel";
      try {
        const resp = await fetch(url, { method: "POST" });
        const data = await resp.json();
        if (data && data.plan) renderActivePlan(data.plan);
      } catch (err) {
        console.error("Cancel plan failed:", err);
      }
    });
  }

  function renderApprovals() {
    const nowSec = Date.now() / 1000;
    approvals = (approvals || []).filter((a) => !a.expires_at_epoch || a.expires_at_epoch > nowSec);
    if (approvals.length === 0) {
      approvalSection.hidden = true;
      approvalCount.textContent = "0";
      approvalList.innerHTML = "";
      if (typeof window.__jarvisSetOrbOverride === "function") {
        window.__jarvisSetOrbOverride(null);
      }
      return;
    }
    approvalSection.hidden = false;
    approvalCount.textContent = String(approvals.length);
    if (typeof window.__jarvisSetOrbOverride === "function") {
      window.__jarvisSetOrbOverride(null);
    }
    approvalList.innerHTML = approvals
      .map((a) => {
        const rem = Math.max(0, Math.round((a.expires_at_epoch || nowSec) - nowSec));
        return `
        <div class="approval-item" data-id="${escapeHtml(a.approval_id)}">
          <div>
            <div class="approval-title">${escapeHtml(a.title)}</div>
            <div class="approval-desc">${escapeHtml(a.description)}</div>
            <div class="approval-meta">From ${escapeHtml(a.requester)} → ${escapeHtml(a.target_device)} • ${rem}s remaining</div>
          </div>
          <div class="approval-actions">
            <button type="button" class="btn btn-allow" data-action="allow" data-id="${escapeHtml(a.approval_id)}">Allow</button>
            <button type="button" class="btn btn-deny" data-action="deny" data-id="${escapeHtml(a.approval_id)}">Deny</button>
          </div>
        </div>`;
      })
      .join("");

    approvalList.querySelectorAll("button[data-action]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-id");
        const approved = btn.getAttribute("data-action") === "allow";
        await decideApproval(id, approved);
      });
    });
  }

  function renderTeamMemories(facts) {
    if (!facts || facts.length === 0) {
      teamMemoryList.innerHTML = '<p class="empty-state">No shared team notes yet.</p>';
      return;
    }
    teamMemoryList.innerHTML = facts
      .map(
        (f) => `
        <div class="memory-item">
          <div>
            <div class="memory-key">${escapeHtml(f.key)} <span class="muted">(${escapeHtml(f.category)})</span></div>
            <div class="memory-val">${escapeHtml(f.value)}</div>
          </div>
          <button type="button" class="btn btn-ghost" data-delete-key="${escapeHtml(f.key)}">Delete</button>
        </div>`
      )
      .join("");

    teamMemoryList.querySelectorAll("button[data-delete-key]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const key = btn.getAttribute("data-delete-key");
        await fetch(`/api/dashboard/team-memory/${encodeURIComponent(key)}`, { method: "DELETE" });
        await loadSnapshot();
      });
    });
  }

  function renderActivity(items) {
    if (!items || items.length === 0) {
      activityFeed.innerHTML = '<p class="empty-state">No commands yet. Type below or speak to JARVIS.</p>';
      return;
    }
    activityFeed.innerHTML = items
      .map((item) => {
        const chips = (item.tools || []).map((t) => `<span class="tool-chip">${escapeHtml(t)}</span>`).join("");
        return `
        <div class="activity-item">
          <div class="activity-user">You: ${escapeHtml(item.user_text)}</div>
          <div class="activity-reply">JARVIS: ${escapeHtml(item.assistant_text)}</div>
          <div class="activity-meta">
            <span>Device: ${escapeHtml(item.device || "brain")}</span>
            <span>• ${escapeHtml(item.language || "en")}</span>
            ${chips}
          </div>
        </div>`;
      })
      .join("");
  }

  async function decideApproval(id, approved) {
    approvals = (approvals || []).filter((a) => a.approval_id !== id);
    renderApprovals();
    try {
      await fetch(`/api/dashboard/approvals/${encodeURIComponent(id)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approved }),
      });
      await loadSnapshot();
      if (approvals.length === 0 && typeof window.__jarvisSetOrbOverride === "function") {
        window.__jarvisSetOrbOverride(null);
      }
    } catch (err) {
      console.error("Approval request failed:", err);
      await loadSnapshot();
    }
  }

  function renderMcpServers(servers) {
    if (!mcpServerList) return;
    if (!servers || servers.length === 0) {
      mcpServerList.innerHTML = '<p class="empty-state">No external MCP servers configured yet.</p>';
      if (mcpSummary) mcpSummary.textContent = "0 servers";
      return;
    }
    const connected = servers.filter((s) => s.connected).length;
    if (mcpSummary) mcpSummary.textContent = `${connected}/${servers.length} connected`;
    mcpServerList.innerHTML = servers
      .map(
        (s) => `
        <div class="device-row">
          <div class="device-left">
            <span class="dot ${s.connected ? "online" : ""}"></span>
            <div>
              <div class="device-name">${escapeHtml(s.name)}</div>
              <div class="device-sub">${escapeHtml(s.transport)} • ${escapeHtml(s.scope)}</div>
            </div>
          </div>
          <span class="tool-chip">${s.tool_count || 0} tools</span>
        </div>`
      )
      .join("");
  }

  function renderSpeakers(speakers) {
    if (!speakerList) return;
    if (!speakers || speakers.length === 0) {
      speakerList.innerHTML = '<p class="empty-state">No voices enrolled. Run <code>python scripts/enroll_voice.py</code>.</p>';
      if (speakerSummary) speakerSummary.textContent = "0 enrolled";
      return;
    }
    if (speakerSummary) speakerSummary.textContent = `${speakers.length} enrolled`;
    speakerList.innerHTML = speakers
      .map(
        (s) => `
        <div class="device-row">
          <div class="device-left">
            <span class="dot online"></span>
            <div>
              <div class="device-name">${escapeHtml(s.name)}</div>
              <div class="device-sub">${escapeHtml(s.role)} • ${s.sample_count || 0} samples</div>
            </div>
          </div>
          <span class="scope-tag">${escapeHtml(s.role)}</span>
        </div>`
      )
      .join("");
  }

  let gestureActive = false;

  function renderGestures(gesture) {
    if (!gestureStatusPill || !gestureToggleBtn) return;
    gestureActive = Boolean(gesture && (gesture.camera_active || gesture.enabled));
    if (gestureActive) {
      gestureStatusPill.textContent = "WEBCAM ACTIVE";
      gestureStatusPill.classList.add("active");
      gestureToggleBtn.textContent = "Turn Off";
      gestureToggleBtn.className = "btn btn-deny";
    } else {
      gestureStatusPill.textContent = "OFF (Privacy Default)";
      gestureStatusPill.classList.remove("active");
      gestureToggleBtn.textContent = "Turn On";
      gestureToggleBtn.className = "btn btn-primary";
    }
    if (gestureMeta && gesture) {
      if (gesture.error) {
        gestureMeta.textContent = `Status: ${gesture.error}`;
      } else if (gesture.last_gesture) {
        gestureMeta.textContent = `Last gesture: ${gesture.last_gesture} -> ${gesture.last_action || ""} • Hold ${gesture.hold_seconds ?? 0.5}s / cooldown ${gesture.cooldown_seconds ?? 1.5}s`;
      } else {
        gestureMeta.textContent = `Webcam stays OFF until explicitly enabled. Hold ${gesture.hold_seconds ?? 0.5}s (${gesture.cooldown_seconds ?? 1.5}s cooldown).`;
      }
    }
    if (gestureMappingList && gesture && gesture.mappings) {
      const entries = Object.entries(gesture.mappings);
      gestureMappingList.innerHTML = entries
        .map(
          ([name, info]) => `
          <div class="device-row">
            <div>
              <div class="device-name">${escapeHtml(name.replace(/_/g, " "))}</div>
              <div class="device-sub">${escapeHtml(info.description || info.action)}</div>
            </div>
            <span class="scope-tag">${escapeHtml(info.safety_level || "SAFE")}</span>
          </div>`
        )
        .join("");
    }
  }

  function renderMeetingBanner(recording, title) {
    if (!meetingBanner || !meetingBannerText) return;
    if (recording) {
      meetingBanner.hidden = false;
      meetingBannerText.textContent = title
        ? `MEETING RECORDING: ${title} — JARVIS is listening`
        : "MEETING RECORDING — JARVIS is listening";
    } else {
      meetingBanner.hidden = true;
    }
  }

  function renderSkills(items) {
    if (!skillsList) return;
    if (!items || items.length === 0) {
      skillsList.innerHTML = '<p class="empty-state">No skills drafted yet.</p>';
      if (skillsSummary) skillsSummary.textContent = "0 skills";
      return;
    }
    const active = items.filter((s) => s.approved).length;
    if (skillsSummary) skillsSummary.textContent = `${active}/${items.length} active`;
    skillsList.innerHTML = items
      .map(
        (s) => `
        <div class="device-row">
          <div>
            <div class="device-name">${escapeHtml(s.name)} <span class="scope-tag">${escapeHtml(s.scope)}</span></div>
            <div class="device-sub">${escapeHtml(s.description || "")}</div>
          </div>
          <div style="display:flex;gap:6px;align-items:center;">
            ${s.approved
              ? `<button type="button" class="btn btn-ghost" data-skill-toggle="${escapeHtml(s.slug)}" data-next="false">Disable</button>`
              : `<button type="button" class="btn btn-allow" data-skill-approve="${escapeHtml(s.slug)}">Approve</button>`}
            <button type="button" class="btn btn-ghost" data-skill-delete="${escapeHtml(s.slug)}">Delete</button>
          </div>
        </div>`
      )
      .join("");

    skillsList.querySelectorAll("button[data-skill-approve]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await fetch(`/api/dashboard/skills/${encodeURIComponent(btn.getAttribute("data-skill-approve"))}/approve`, { method: "POST" });
        await loadSnapshot();
      });
    });
    skillsList.querySelectorAll("button[data-skill-toggle]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const nextVal = btn.getAttribute("data-next") === "true";
        await fetch(`/api/dashboard/skills/${encodeURIComponent(btn.getAttribute("data-skill-toggle"))}/toggle`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ approved: nextVal }),
        });
        await loadSnapshot();
      });
    });
    skillsList.querySelectorAll("button[data-skill-delete]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await fetch(`/api/dashboard/skills/${encodeURIComponent(btn.getAttribute("data-skill-delete"))}`, { method: "DELETE" });
        await loadSnapshot();
      });
    });
  }

  function renderSwarm(swarm) {
    if (!swarm || !swarmPoolSummary) return;
    swarmPoolSummary.textContent = swarm.pooled_memory_label || `${swarm.online_laptops || 1} Laptop Online — ${swarm.pooled_memory_gb || 0} GB Shared Pool`;
    if (swarmActiveModelBadge) {
      swarmActiveModelBadge.textContent = `Model: ${swarm.active_model || swarm.local_model || "unknown"}`;
    }
    if (swarmReleaseTag) {
      swarmReleaseTag.textContent = `llama.cpp pinned: ${swarm.pinned_llama_cpp_release || "unknown"}`;
    }
    if (brainModeToggle) {
      brainModeToggle.querySelectorAll("button[data-brain-mode]").forEach((btn) => {
        const mode = btn.getAttribute("data-brain-mode");
        btn.classList.toggle("active", mode === swarm.active_mode);
      });
    }
    if (swarmWarningBanner) {
      const warnings = swarm.warnings || [];
      if (swarm.fallback_triggered && swarm.fallback_reason) {
        swarmWarningBanner.hidden = false;
        swarmWarningBanner.textContent = swarm.fallback_reason;
      } else if (warnings.length > 0) {
        swarmWarningBanner.hidden = false;
        swarmWarningBanner.textContent = warnings[0];
      } else {
        swarmWarningBanner.hidden = true;
        swarmWarningBanner.textContent = "";
      }
    }
    if (swarmNodeList) {
      const nodes = swarm.nodes || [];
      if (nodes.length === 0) {
        swarmNodeList.innerHTML = '<p class="empty-state">No helper roommate laptops configured yet.</p>';
        return;
      }
      swarmNodeList.innerHTML = nodes
        .map((n) => {
          const dotClass = n.online && n.version_match ? "online" : "";
          const capGb = (Number(n.max_memory_mb || 0) / 1024).toFixed(1).replace(/\.0$/, "");
          let badge = "Offline";
          if (!n.enabled) badge = "Disabled";
          else if (n.online && !n.version_match) badge = `Version mismatch (${n.llama_cpp_version || "?"})`;
          else if (n.online) badge = `Online • ${capGb} GB cap`;
          return `
          <div class="device-row">
            <div class="device-left">
              <span class="dot ${dotClass}"></span>
              <div>
                <div class="device-name">${escapeHtml(n.label || n.node_id)}</div>
                <div class="device-sub">${escapeHtml(n.endpoint || "")}${n.owner ? " • " + escapeHtml(n.owner) : ""} • ${escapeHtml(n.llama_cpp_version || "unverified")}</div>
              </div>
            </div>
            <span class="${n.online && !n.version_match ? "badge-paused" : "muted"}">${escapeHtml(badge)}</span>
          </div>`;
        })
        .join("");
    }
  }

  function renderOvernightJobs(jobs) {
    if (!overnightList || !overnightSummary) return;
    const items = jobs || [];
    overnightSummary.textContent = `${items.length} job${items.length === 1 ? "" : "s"}`;
    if (items.length === 0) {
      overnightList.innerHTML = '<p class="empty-state">No overnight jobs scheduled.</p>';
      return;
    }
    const terminal = new Set(["completed", "failed", "cancelled", "aborted_max_steps", "aborted_max_minutes"]);
    overnightList.innerHTML = items
      .map((j) => {
        const isTerminal = terminal.has(j.status);
        const isPaused = j.status === "paused";
        return `
        <div class="device-row">
          <div>
            <strong>${escapeHtml(j.goal)}</strong>
            <div class="device-sub">
              ${escapeHtml(j.job_id)} • Step ${escapeHtml(j.current_step)}/${escapeHtml(j.total_steps)} • ${escapeHtml(j.status)}
              ${j.output_report_path ? ` • ${escapeHtml(j.output_report_path)}` : ""}
            </div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            ${!isTerminal && !isPaused ? `<button type="button" class="btn btn-ghost" data-ovn-pause="${escapeHtml(j.job_id)}">Pause</button>` : ""}
            ${!isTerminal && isPaused ? `<button type="button" class="btn btn-allow" data-ovn-resume="${escapeHtml(j.job_id)}">Resume</button>` : ""}
            ${!isTerminal ? `<button type="button" class="btn btn-deny" data-ovn-cancel="${escapeHtml(j.job_id)}">Cancel</button>` : ""}
          </div>
        </div>`;
      })
      .join("");

    overnightList.querySelectorAll("button[data-ovn-pause]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await fetch(`/api/dashboard/overnight/${encodeURIComponent(btn.getAttribute("data-ovn-pause"))}/pause`, { method: "POST" });
        await loadSnapshot();
      });
    });
    overnightList.querySelectorAll("button[data-ovn-resume]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await fetch(`/api/dashboard/overnight/${encodeURIComponent(btn.getAttribute("data-ovn-resume"))}/resume`, { method: "POST" });
        await loadSnapshot();
      });
    });
    overnightList.querySelectorAll("button[data-ovn-cancel]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await fetch(`/api/dashboard/overnight/${encodeURIComponent(btn.getAttribute("data-ovn-cancel"))}/cancel`, { method: "POST" });
        await loadSnapshot();
      });
    });
  }

  function renderUrgentAlerts(items) {
    if (!urgentAlertsSection || !urgentAlertsCount || !urgentAlertsList) return;
    const list = items || [];
    if (list.length === 0) {
      urgentAlertsSection.hidden = true;
      urgentAlertsCount.textContent = "0";
      urgentAlertsList.innerHTML = "";
      return;
    }
    urgentAlertsSection.hidden = false;
    urgentAlertsCount.textContent = String(list.length);
    urgentAlertsList.innerHTML = list
      .map(
        (n) => `
        <div class="urgent-alert-item">
          <div>
            <div class="urgent-alert-title">${escapeHtml(n.title || n.app_name)} <span class="scope-tag">${escapeHtml(n.app_name)}</span></div>
            <div class="urgent-alert-body">${escapeHtml(n.short_snippet || n.spoken_alert || "")}</div>
          </div>
        </div>`
      )
      .join("");
  }

  function renderPresence(presence) {
    if (!presence || !presenceStateBadge || !presenceRulesList) return;
    const cur = presence.current || {};
    const stateText = cur.state || "empty";
    presenceStateBadge.textContent = presence.mock_mode ? `${stateText} (mock)` : stateText;
    if (presenceMeta) {
      presenceMeta.textContent = `${cur.distance_cm ?? 0} cm • ${cur.stillness_confidence ?? 0}% still • In-memory only (no camera, no logs)`;
    }
    if (presenceModeBadge) {
      const badges = [];
      if (presence.quiet_study_active) badges.push("Quiet Study Guard");
      if (presence.mic_paused) badges.push("Mic Auto-Paused");
      if (badges.length > 0) {
        presenceModeBadge.hidden = false;
        presenceModeBadge.textContent = badges.join(" • ");
      } else {
        presenceModeBadge.hidden = true;
      }
    }
    const rules = presence.rules || {};
    const labels = {
      desk_arrival: "Desk Arrival (< 120 cm after 5+ min empty)",
      quiet_study_guard: "Quiet Study Guard (stationary 20+ min)",
      room_empty_timeout: "Room Empty Timeout (empty 10+ min)",
    };
    const optionalFlags = {
      desk_arrival: { field: "wake_laptop", label: "Wake Laptop (WoL)" },
      room_empty_timeout: { field: "trigger_room_idle_scene", label: "Room Idle Scene" },
    };
    presenceRulesList.innerHTML = Object.entries(labels)
      .filter(([key]) => Boolean(rules[key]))
      .map(([key, title]) => {
        const cfg = rules[key];
        const enabled = Boolean(cfg.enabled);
        const opt = optionalFlags[key];
        const optBtn = opt
          ? `<button type="button" class="btn btn-ghost" data-presence-rule="${escapeHtml(key)}" data-presence-field="${escapeHtml(opt.field)}" data-presence-val="${!cfg[opt.field]}">${cfg[opt.field] ? `Disable ${escapeHtml(opt.label)}` : `Enable ${escapeHtml(opt.label)}`}</button>`
          : "";
        return `
        <div class="device-row">
          <div>
            <div class="device-name">${escapeHtml(title)}</div>
            <div class="device-sub">${escapeHtml(cfg.description || "")}</div>
          </div>
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
            ${optBtn}
            <button type="button" class="btn ${enabled ? "btn-allow" : "btn-ghost"}" data-presence-rule="${escapeHtml(key)}" data-presence-field="enabled" data-presence-val="${!enabled}">${enabled ? "Enabled" : "Disabled"}</button>
          </div>
        </div>`;
      })
      .join("");

    presenceRulesList.querySelectorAll("button[data-presence-rule]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const ruleName = btn.getAttribute("data-presence-rule");
        const fieldName = btn.getAttribute("data-presence-field");
        const nextVal = btn.getAttribute("data-presence-val") === "true";
        const resp = await fetch(`/api/dashboard/presence/rules/${encodeURIComponent(ruleName)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ [fieldName]: nextVal }),
        });
        if (resp.ok) {
          const data = await resp.json();
          if (data.presence) renderPresence(data.presence);
        }
      });
    });
  }

  function showSilentNotification(payload) {
    if (!presenceSilentBanner || !payload) return;
    presenceSilentBanner.hidden = false;
    presenceSilentBanner.textContent = `Silent notification: ${payload.title ? payload.title + " — " : ""}${payload.message || ""}`;
  }

  let focusEnabled = false;

  function renderFocus(focus) {
    if (!focus) return;
    focusEnabled = Boolean(focus.enabled);
    if (focusToggleBtn) focusToggleBtn.textContent = focusEnabled ? "Turn Off" : "Turn On";
    if (focusScoreBadge) {
      focusScoreBadge.textContent = focusEnabled
        ? `Focus ${Math.round(focus.focus_score || 0)}/100${focus.fatigue_flag ? " • Tired" : ""}`
        : "OFF";
    }
    if (focusShieldBadge) {
      focusShieldBadge.hidden = !focus.deep_focus_shield_active;
    }
    if (focusRulesList && focus.rules) {
      const labels = {
        deep_focus_auto_shield: "Deep Focus Auto-Shield (>75 for 5+ min)",
        study_fatigue_nudge: "Study Fatigue Nudge (45+ min desk, 1/hr)",
      };
      focusRulesList.innerHTML = Object.entries(focus.rules)
        .map(
          ([name, cfg]) => `
          <div class="device-row">
            <div>
              <strong>${escapeHtml(labels[name] || name)}</strong>
              <div class="device-sub">${escapeHtml(cfg.description || "")}</div>
            </div>
            <label style="display:flex;align-items:center;gap:6px;cursor:pointer;">
              <input type="checkbox" data-focus-rule="${escapeHtml(name)}" ${cfg.enabled ? "checked" : ""} />
              <span class="muted">${cfg.enabled ? "ON" : "OFF"}</span>
            </label>
          </div>`
        )
        .join("");
      focusRulesList.querySelectorAll("input[data-focus-rule]").forEach((cb) => {
        cb.addEventListener("change", async () => {
          const ruleName = cb.getAttribute("data-focus-rule");
          const resp = await fetch(`/api/dashboard/focus/rules/${encodeURIComponent(ruleName)}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ enabled: cb.checked }),
          });
          if (resp.ok) {
            const d = await resp.json();
            if (d.focus) renderFocus(d.focus);
          }
        });
      });
    }
  }

  function showFocusNudge(payload) {
    if (!focusNudgeBanner || !payload) return;
    focusNudgeBanner.hidden = false;
    focusNudgeBanner.textContent = payload.message || "Consider a gentle 5-minute stretch or water break.";
  }

  function switchDashboardTab(tab) {
    const showHealth = tab === "health-speed";
    const showSettings = tab === "settings";
    const showOverview = !showHealth && !showSettings;
    if (overviewView) overviewView.hidden = !showOverview;
    if (healthSpeedView) healthSpeedView.hidden = !showHealth;
    if (settingsView) settingsView.hidden = !showSettings;
    [
      [tabOverview, showOverview],
      [tabHealthSpeed, showHealth],
      [tabSettings, showSettings],
    ].forEach(([btn, active]) => {
      if (!btn) return;
      btn.classList.toggle("active", active);
      if (active) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
  }

  function renderFlightRecorder(summary) {
    if (!summary) return;
    const avgStt = Number(summary.avg_stt_ms || 0);
    const avgLlm = Number(summary.avg_llm_ms || 0);
    const avgTool = Number(summary.avg_tool_ms || 0);
    const avgTts = Number(summary.avg_tts_ms || 0);
    const avgTotal = Number(summary.avg_total_ms || 0);
    const totalTurns = Number(summary.total_turns || 0);
    const todayTokens = Number(summary.today_estimated_tokens || 0);
    const limitTokens = Number(summary.free_tier_daily_limit_tokens || 250000);
    const usagePct = Number(summary.free_tier_usage_pct || 0);
    const todayCost = Number(summary.today_estimated_cost_inr || 0);
    const recentErrs = Number(summary.recent_error_count || 0);
    const totalErrs = Number(summary.total_error_count || 0);

    if (hsOtelPill) {
      hsOtelPill.textContent = summary.otel_active
        ? "OTEL: Active"
        : (summary.otel_enabled ? `OTEL: ${summary.otel_status || "Fallback"}` : "OTEL: Off (SQLite Local)");
    }
    if (hsAvgTotal) hsAvgTotal.textContent = `${avgTotal.toFixed(0)} ms`;
    if (hsTotalTurns) hsTotalTurns.textContent = `${totalTurns} recorded turn${totalTurns === 1 ? "" : "s"}`;
    if (hsTodayTokens) hsTodayTokens.textContent = `${todayTokens.toLocaleString()} tok`;
    if (hsUsageBar) hsUsageBar.style.width = `${Math.min(100, Math.max(0, usagePct))}%`;
    if (hsUsageMeta) hsUsageMeta.textContent = `${usagePct.toFixed(1)}% of ${limitTokens.toLocaleString()} daily est. • ₹${todayCost.toFixed(4)}`;
    if (hsErrorCount) {
      hsErrorCount.textContent = String(recentErrs);
      hsErrorCount.classList.toggle("has-errors", recentErrs > 0);
    }
    if (hsErrorMeta) {
      hsErrorMeta.textContent = `${recentErrs > 0 ? "Needs attention" : "All clear"} • ${totalErrs} total error${totalErrs === 1 ? "" : "s"}`;
    }
    if (hsToolAvgChip) hsToolAvgChip.textContent = `Tools: ${avgTool.toFixed(0)} ms avg`;
    if (hsAvgStt) hsAvgStt.textContent = `${avgStt.toFixed(0)} ms`;
    if (hsAvgLlm) hsAvgLlm.textContent = `${avgLlm.toFixed(0)} ms`;
    if (hsAvgTts) hsAvgTts.textContent = `${avgTts.toFixed(0)} ms`;

    const sumStages = avgStt + avgLlm + avgTts;
    if (sumStages > 0) {
      const pStt = (avgStt / sumStages) * 100;
      const pLlm = (avgLlm / sumStages) * 100;
      const pTts = Math.max(0, 100 - pStt - pLlm);
      if (hsBarStt) hsBarStt.style.width = `${pStt.toFixed(1)}%`;
      if (hsBarLlm) hsBarLlm.style.width = `${pLlm.toFixed(1)}%`;
      if (hsBarTts) hsBarTts.style.width = `${pTts.toFixed(1)}%`;
    } else {
      if (hsBarStt) hsBarStt.style.width = "33.3%";
      if (hsBarLlm) hsBarLlm.style.width = "33.4%";
      if (hsBarTts) hsBarTts.style.width = "33.3%";
    }

    const traces = summary.recent_traces || [];
    if (hsTracesMeta) hsTracesMeta.textContent = `Last ${traces.length} turn${traces.length === 1 ? "" : "s"}`;
    if (hsTracesBody) {
      if (traces.length === 0) {
        hsTracesBody.innerHTML = '<tr><td colspan="11" class="empty-state">No traces recorded yet.</td></tr>';
      } else {
        hsTracesBody.innerHTML = traces
          .map((t) => {
            const ts = t.timestamp ? new Date(t.timestamp).toLocaleTimeString() : "-";
            const tools = Array.isArray(t.tools_called) && t.tools_called.length
              ? t.tools_called.map((n) => `<span class="tool-chip">${escapeHtml(n)}</span>`).join(" ")
              : "-";
            const st = String(t.status || "ok");
            const stCls = st.toLowerCase().includes("error")
              ? "hs-status-err"
              : (st.toLowerCase().includes("confirm") ? "hs-status-warn" : "hs-status-ok");
            return `
              <tr>
                <td>${escapeHtml(ts)}</td>
                <td>${escapeHtml(t.provider || "unknown")}</td>
                <td>${Number(t.stt_ms || 0).toFixed(0)} ms</td>
                <td>${Number(t.llm_ms || 0).toFixed(0)} ms</td>
                <td>${Number(t.tool_ms || 0).toFixed(0)} ms</td>
                <td>${Number(t.tts_ms || 0).toFixed(0)} ms</td>
                <td><strong>${Number(t.total_ms || 0).toFixed(0)} ms</strong></td>
                <td>${Number(t.estimated_tokens || 0)}</td>
                <td>₹${Number(t.estimated_cost_inr || 0).toFixed(4)}</td>
                <td>${tools}</td>
                <td><span class="${stCls}">${escapeHtml(st)}</span></td>
              </tr>`;
          })
          .join("");
      }
    }
  }

  async function loadFlightRecorder() {
    try {
      const resp = await fetch("/api/dashboard/health-speed");
      if (resp.ok) renderFlightRecorder(await resp.json());
    } catch (err) {
      console.error("Flight recorder fetch failed:", err);
    }
  }

  function renderBrainNotice(noticeObj) {
    if (!brainNoticeBanner || !brainNoticeText) return;
    if (noticeObj && noticeObj.active && noticeObj.notice) {
      brainNoticeText.textContent = String(noticeObj.notice);
      brainNoticeBanner.hidden = false;
    } else {
      brainNoticeBanner.hidden = true;
    }
  }

  async function loadSnapshot() {
    try {
      const resp = await fetch("/api/dashboard/state");
      if (!resp.ok) return;
      const data = await resp.json();
      renderState(data.state);
      renderDevices(data.devices);
      if (typeof data.pc_agent_connected === "boolean") {
        renderPcAgentStatus(data.pc_agent_connected);
      }
      approvals = data.approvals || [];
      renderApprovals();
      renderActivity(data.activity);
      renderTeamMemories(data.team_memories);
      renderMcpServers(data.mcp_servers);
      if (data.mcp_plugins) renderMcpPlugins(data.mcp_plugins);
      renderSpeakers(data.speakers);
      if (data.gestures) renderGestures(data.gestures);
      else renderGestures({ camera_active: Boolean(data.gesture_mode_active) });
      renderMeetingBanner(Boolean(data.meeting_recording), data.meeting_title || "");
      renderUrgentAlerts(data.urgent_notifications || []);
      renderSkills(data.skills);
      renderTimeTravelThreads(data.time_travel_threads || []);
      renderOvernightJobs(data.overnight_jobs);
      renderStudyProgress(data.study);
      if (data.presence) renderPresence(data.presence);
      if (data.focus) renderFocus(data.focus);
      if (data.swarm) renderSwarm(data.swarm);
      if (data.flight_recorder) renderFlightRecorder(data.flight_recorder);
      if (data.robot) renderRobot(data.robot);
      if (data.app_settings) renderAppSettings(data.app_settings);
      if (data.briefing) renderBriefingState(data.briefing);
      if ("active_plan" in data) renderActivePlan(data.active_plan);
      if ("brain_status_notice" in data) renderBrainNotice(data.brain_status_notice);
      if (personaSelect && data.persona) personaSelect.value = data.persona;
      if (voicePresetSelect && data.voice_preset) voicePresetSelect.value = data.voice_preset;
    } catch (err) {
      console.error("Snapshot fetch failed:", err);
    }
  }

  function connectWebSocket() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws/dashboard`);
    ws.onopen = () => {
      wsStatus.textContent = "Live connection active";
    };
    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === "snapshot") {
          renderState(msg.payload.state);
          approvals = msg.payload.approvals || [];
          renderApprovals();
          renderActivity(msg.payload.activity);
          renderUrgentAlerts(msg.payload.urgent_notifications || []);
          if ("active_plan" in msg.payload) renderActivePlan(msg.payload.active_plan);
        } else if (msg.type === "plan_update") {
          renderActivePlan(msg.payload ? msg.payload.plan : null);
        } else if (msg.type === "status") {
          renderState(msg.payload.state);
        } else if (msg.type === "activity") {
          renderActivity(msg.payload.items || []);
        } else if (msg.type === "approvals") {
          approvals = msg.payload.items || [];
          renderApprovals();
        } else if (msg.type === "gesture_mode") {
          renderGestures({
            camera_active: Boolean(msg.payload.active),
            enabled: Boolean(msg.payload.active),
            last_action: msg.payload.last_action || "",
            error: msg.payload.active ? "" : (msg.payload.detail && msg.payload.detail !== "Gesture mode off" ? msg.payload.detail : ""),
          });
        } else if (msg.type === "meeting_state") {
          renderMeetingBanner(Boolean(msg.payload.recording), msg.payload.title || "");
        } else if (msg.type === "urgent_notification") {
          renderUrgentAlerts(msg.payload.items || []);
        } else if (msg.type === "persona" && personaSelect && msg.payload.mode) {
          personaSelect.value = msg.payload.mode;
        } else if (msg.type === "voice_preset" && voicePresetSelect && msg.payload.preset) {
          voicePresetSelect.value = msg.payload.preset;
        } else if (msg.type === "swarm_state" && msg.payload) {
          renderSwarm(msg.payload);
        } else if (msg.type === "time_travel_update") {
          if (msg.payload && msg.payload.thread_id) loadTimeTravelTimeline(msg.payload.thread_id);
        } else if (msg.type === "overnight_update") {
          loadSnapshot();
        } else if (msg.type === "settings_updated" && msg.payload) {
          renderAppSettings(msg.payload);
        } else if (msg.type === "mcp_plugins_updated" && msg.payload && msg.payload.servers) {
          renderMcpPlugins(msg.payload.servers);
        } else if (msg.type === "study_progress" && msg.payload) {
          renderStudyProgress(msg.payload);
        } else if (msg.type === "presence_update" && msg.payload) {
          renderPresence(msg.payload);
        } else if (msg.type === "silent_notification" && msg.payload) {
          showSilentNotification(msg.payload);
        } else if (msg.type === "presence_greeting" && msg.payload) {
          showSilentNotification({ title: "Desk Arrival", message: msg.payload.greeting_text || "Welcome back." });
        } else if (msg.type === "focus_update" && msg.payload) {
          renderFocus(msg.payload);
        } else if (msg.type === "briefing_update" && msg.payload) {
          renderBriefingLatest(msg.payload);
        } else if (msg.type === "focus_fatigue_nudge" && msg.payload) {
          showFocusNudge(msg.payload);
        } else if (msg.type === "flight_recorder" && msg.payload) {
          renderFlightRecorder(msg.payload);
        } else if (msg.type === "robot_state" && msg.payload) {
          renderRobot(msg.payload);
        } else if (msg.type === "robot_estop") {
          loadSnapshot();
        }
      } catch (err) {
        console.error("WS message error:", err);
      }
    };
    ws.onclose = () => {
      wsStatus.textContent = "Reconnecting to live feed...";
      setTimeout(connectWebSocket, 2500);
    };
  }

  // ---------------- Milestone 39: Time-Travel Timeline Branch ----------------
  const timeTravelCount = document.getElementById("timeTravelCount");
  const timeTravelThreadSelect = document.getElementById("timeTravelThreadSelect");
  const timeTravelRefreshBtn = document.getElementById("timeTravelRefreshBtn");
  const timeTravelStartForm = document.getElementById("timeTravelStartForm");
  const timeTravelGoalInput = document.getElementById("timeTravelGoalInput");
  const timeTravelApprovals = document.getElementById("timeTravelApprovals");
  const timeTravelSteps = document.getElementById("timeTravelSteps");
  const timeTravelForkBox = document.getElementById("timeTravelForkBox");
  const timeTravelForkTitle = document.getElementById("timeTravelForkTitle");
  const timeTravelForkForm = document.getElementById("timeTravelForkForm");
  const timeTravelCorrectionInput = document.getElementById("timeTravelCorrectionInput");
  const timeTravelForkCancelBtn = document.getElementById("timeTravelForkCancelBtn");
  const timeTravelBranches = document.getElementById("timeTravelBranches");
  let activeTTThreadId = null;
  let selectedTTForkStep = null;

  function renderTimeTravelThreads(threads) {
    if (!timeTravelCount || !timeTravelThreadSelect) return;
    const items = threads || [];
    timeTravelCount.textContent = `${items.length} workflow${items.length === 1 ? "" : "s"}`;
    const prev = activeTTThreadId || timeTravelThreadSelect.value;
    timeTravelThreadSelect.innerHTML = '<option value="">Select workflow...</option>' + items
      .map((t) => `<option value="${escapeHtml(t.thread_id)}">${escapeHtml(t.thread_id)} — ${escapeHtml((t.goal || "").slice(0, 36))} (${escapeHtml(t.branch_count || 1)}b)</option>`)
      .join("");
    if (prev && items.some((t) => t.thread_id === prev)) {
      timeTravelThreadSelect.value = prev;
    } else if (items.length > 0 && !activeTTThreadId) {
      activeTTThreadId = items[0].thread_id;
      timeTravelThreadSelect.value = activeTTThreadId;
      loadTimeTravelTimeline(activeTTThreadId);
    }
  }

  function renderTimeTravelTimeline(data) {
    if (!timeTravelSteps || !data || !data.ok) return;
    if (timeTravelApprovals) {
      const pending = data.pending_receipts || [];
      timeTravelApprovals.innerHTML = pending
        .map(
          (r) => `
          <div class="approval-item">
            <div>
              <div class="approval-title">Fresh Approval Required: ${escapeHtml(r.tool_name)} (step: ${escapeHtml(r.step_name)})</div>
              <div class="approval-desc">${escapeHtml(r.reason)}</div>
            </div>
            <div class="approval-actions">
              <button type="button" class="btn btn-allow" data-tt-receipt="${escapeHtml(r.receipt_id)}" data-tt-approved="true">Approve Once</button>
              <button type="button" class="btn btn-deny" data-tt-receipt="${escapeHtml(r.receipt_id)}" data-tt-approved="false">Deny</button>
            </div>
          </div>`
        )
        .join("");
      timeTravelApprovals.querySelectorAll("button[data-tt-receipt]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const rid = btn.getAttribute("data-tt-receipt");
          const approved = btn.getAttribute("data-tt-approved") === "true";
          await fetch(`/api/dashboard/time-travel/threads/${encodeURIComponent(data.thread_id)}/approvals/${encodeURIComponent(rid)}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ approved }),
          });
          await loadTimeTravelTimeline(data.thread_id);
        });
      });
    }

    const steps = data.steps || [];
    if (steps.length === 0) {
      timeTravelSteps.innerHTML = '<p class="empty-state">No steps recorded yet.</p>';
    } else {
      timeTravelSteps.innerHTML = steps
        .map(
          (s) => `
          <div class="tt-step-card ${escapeHtml(s.status)} ${selectedTTForkStep === s.step_number ? "selected" : ""}" data-tt-step="${escapeHtml(s.step_number)}">
            <div class="tt-step-head">
              <span>${escapeHtml(s.step_number)}. ${escapeHtml(s.title)}</span>
              <span class="scope-tag">${escapeHtml(s.status)}</span>
            </div>
            <div class="tt-step-body">${escapeHtml(s.output_preview || "Pending execution")}</div>
            <div class="muted" style="font-size:0.72rem;">cp: ${escapeHtml((s.checkpoint_id || "—").slice(0, 10))}</div>
            <div class="tt-step-actions">
              <button type="button" class="btn btn-primary" data-tt-fork-step="${escapeHtml(s.step_number)}" data-tt-fork-title="${escapeHtml(s.title)}">Fork From Here</button>
              ${s.checkpoint_id ? `<button type="button" class="btn btn-ghost" data-tt-replay-cp="${escapeHtml(s.checkpoint_id)}">Replay</button>` : ""}
            </div>
          </div>`
        )
        .join("");
      timeTravelSteps.querySelectorAll("button[data-tt-fork-step]").forEach((btn) => {
        btn.addEventListener("click", () => {
          selectedTTForkStep = Number(btn.getAttribute("data-tt-fork-step"));
          const title = btn.getAttribute("data-tt-fork-title") || "";
          if (timeTravelForkBox && timeTravelForkTitle) {
            timeTravelForkBox.hidden = false;
            timeTravelForkTitle.textContent = `Fork From Step ${selectedTTForkStep} (${title}) — earlier steps will NOT re-run`;
          }
          renderTimeTravelTimeline(data);
          if (timeTravelCorrectionInput) timeTravelCorrectionInput.focus();
        });
      });
      timeTravelSteps.querySelectorAll("button[data-tt-replay-cp]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const cp = btn.getAttribute("data-tt-replay-cp");
          await fetch(`/api/dashboard/time-travel/threads/${encodeURIComponent(data.thread_id)}/replay`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ checkpoint_id: cp }),
          });
          await loadTimeTravelTimeline(data.thread_id);
        });
      });
    }

    if (timeTravelBranches) {
      const branches = data.branches || [];
      timeTravelBranches.innerHTML = branches
        .map((b) => {
          const isFork = b.branch_label !== "main";
          const note = isFork ? `Forked at step ${b.fork_step_number}: "${b.correction_text || ""}"` : "Original timeline";
          const verify = (b.state && b.state.verify) || b.status || "";
          return `
          <div class="tt-branch-row ${isFork ? "fork" : ""}">
            <div><strong>${escapeHtml(b.branch_label)}</strong> <span class="muted">• ${escapeHtml(note)}</span></div>
            <div class="muted" style="margin-top:2px;">${escapeHtml(verify)}</div>
          </div>`;
        })
        .join("");
    }
  }

  async function loadTimeTravelTimeline(threadId) {
    if (!threadId) return;
    activeTTThreadId = threadId;
    try {
      const resp = await fetch(`/api/dashboard/time-travel/threads/${encodeURIComponent(threadId)}`);
      if (resp.ok) renderTimeTravelTimeline(await resp.json());
    } catch (err) {
      console.error("Time-travel timeline fetch failed:", err);
    }
  }

  if (timeTravelThreadSelect) {
    timeTravelThreadSelect.addEventListener("change", () => {
      selectedTTForkStep = null;
      if (timeTravelForkBox) timeTravelForkBox.hidden = true;
      if (timeTravelThreadSelect.value) loadTimeTravelTimeline(timeTravelThreadSelect.value);
    });
  }
  if (timeTravelRefreshBtn) {
    timeTravelRefreshBtn.addEventListener("click", async () => {
      await loadSnapshot();
      if (activeTTThreadId) await loadTimeTravelTimeline(activeTTThreadId);
    });
  }
  if (timeTravelStartForm) {
    timeTravelStartForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const goal = timeTravelGoalInput ? timeTravelGoalInput.value.trim() : "";
      if (!goal) return;
      const resp = await fetch("/api/dashboard/time-travel/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ goal }),
      });
      if (resp.ok) {
        const res = await resp.json();
        if (timeTravelGoalInput) timeTravelGoalInput.value = "";
        activeTTThreadId = res.thread_id;
        await loadSnapshot();
        await loadTimeTravelTimeline(res.thread_id);
      }
    });
  }
  if (timeTravelForkCancelBtn) {
    timeTravelForkCancelBtn.addEventListener("click", () => {
      selectedTTForkStep = null;
      if (timeTravelForkBox) timeTravelForkBox.hidden = true;
    });
  }
  if (timeTravelForkForm) {
    timeTravelForkForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!activeTTThreadId || !selectedTTForkStep) return;
      const correction = timeTravelCorrectionInput ? timeTravelCorrectionInput.value.trim() : "";
      if (!correction) return;
      const resp = await fetch(`/api/dashboard/time-travel/threads/${encodeURIComponent(activeTTThreadId)}/fork`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ step_number: selectedTTForkStep, correction_text: correction }),
      });
      if (resp.ok) {
        if (timeTravelCorrectionInput) timeTravelCorrectionInput.value = "";
        selectedTTForkStep = null;
        if (timeTravelForkBox) timeTravelForkBox.hidden = true;
        await loadSnapshot();
        await loadTimeTravelTimeline(activeTTThreadId);
      }
    });
  }

  commandForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = (commandInput.value || "").trim();
    const attached = window.__jarvisAttachedImage || null;
    if (!text && !attached) return;
    const promptText = text || "Explain what you see clearly and concisely.";
    commandInput.value = "";
    if (window.__jarvisClearAttachment) window.__jarvisClearAttachment();
    if (window.__jarvisSetOrbOverride) window.__jarvisSetOrbOverride("thinking", "THINKING...");
    if (window.__jarvisHideError) window.__jarvisHideError();

    // Clear empty-state placeholder immediately and show optimistic user + loading bubble
    const existingEmpty = activityFeed.querySelector(".empty-state");
    if (existingEmpty) existingEmpty.remove();
    const tempRow = document.createElement("div");
    tempRow.className = "activity-item jarvis-pending-item is-new";
    tempRow.innerHTML = `
      <div class="activity-user">${escapeHtml(promptText)}${attached ? " 📷" : ""}</div>
      <div class="activity-reply is-pending"><span class="thinking-dots" aria-label="Thinking"><span></span><span></span><span></span></span></div>
    `;
    activityFeed.appendChild(tempRow);
    activityFeed.scrollTop = activityFeed.scrollHeight;

    try {
      if (attached) {
        const reply = await window.__jarvisSendVision(attached.base64, promptText);
        tempRow.querySelector(".activity-reply").className = "activity-reply";
        tempRow.querySelector(".activity-reply").textContent = reply || "Done.";
        activityFeed.scrollTop = activityFeed.scrollHeight;
        if (window.__jarvisSpeakReply && reply) window.__jarvisSpeakReply(reply);
      } else {
        const resp = await fetch("/api/dashboard/command", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: promptText, session_id: "dashboard" }),
        });
        if (!resp.ok) {
          throw new Error(`Server responded ${resp.status}`);
        }
        const data = await resp.json().catch(() => ({}));
        await loadSnapshot();
        tempRow.remove();
        activityFeed.scrollTop = activityFeed.scrollHeight;
        if (window.__jarvisSpeakReply && data && data.assistant_text) {
          window.__jarvisSpeakReply(data.assistant_text, data.language || "en");
        }
      }
      if (window.__jarvisSetOrbOverride) window.__jarvisSetOrbOverride(null);
    } catch (err) {
      const msg = err && err.message ? err.message : "Could not reach J.A.R.V.I.S. server.";
      const replyEl = tempRow.querySelector(".activity-reply");
      if (replyEl) {
        replyEl.className = "activity-reply is-error";
        replyEl.textContent = `Connection error: ${msg}`;
      }
      if (window.__jarvisShowError) window.__jarvisShowError(`Disconnected: ${msg}`);
      if (window.__jarvisSetOrbOverride) window.__jarvisSetOrbOverride("offline", "Not Connected");
    }
  });

  teamMemoryForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = document.getElementById("memKey").value.trim();
    const value = document.getElementById("memValue").value.trim();
    const category = document.getElementById("memCategory").value;
    if (!key || !value) return;
    await fetch("/api/dashboard/team-memory", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key, value, category }),
    });
    teamMemoryForm.reset();
    await loadSnapshot();
  });

  let fieldModeEnabled = false;

  if (personaSelect) {
    personaSelect.addEventListener("change", async () => {
      await fetch("/api/dashboard/persona", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: personaSelect.value }),
      });
    });
  }

  if (voicePresetSelect) {
    voicePresetSelect.addEventListener("change", async () => {
      await fetch("/api/dashboard/voice-preset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ preset: voicePresetSelect.value }),
      });
    });
  }

  if (fieldModeBtn) {
    fieldModeBtn.addEventListener("click", async () => {
      fieldModeEnabled = !fieldModeEnabled;
      const resp = await fetch("/api/dashboard/field-mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: fieldModeEnabled }),
      });
      if (resp.ok && fieldModeInfo) {
        const d = await resp.json();
        if (d.enabled) {
          const qrImg = d.qr && d.qr.data_uri ? `<div><img src="${d.qr.data_uri}" alt="Field Mode QR" style="width:128px;height:128px;margin-top:6px;border:1px solid #dbe4f0;border-radius:8px;" /></div>` : "";
          fieldModeInfo.innerHTML = `Field Mode ON — Scan or open <strong>${escapeHtml(d.server_url)}</strong>${d.offline_mode_recommended ? " (Offline Ollama recommended)" : ""}${qrImg}`;
          fieldModeBtn.textContent = "Exit Field Mode";
        } else {
          fieldModeInfo.textContent = "Field Mode OFF.";
          fieldModeBtn.textContent = "Field Mode";
        }
      }
    });
  }

  if (runCheckupBtn) {
    runCheckupBtn.addEventListener("click", async () => {
      const resp = await fetch("/api/dashboard/diagnostics", { method: "POST" });
      if (resp.ok && diagnosticsOutput) {
        const d = await resp.json();
        diagnosticsOutput.innerHTML = `<p class="muted" style="margin:0 0 6px;"><strong>${escapeHtml(d.summary)}</strong></p>` +
          (d.checks || []).map((c) => `
            <div class="device-row">
              <div><strong>${escapeHtml(c.name)}</strong><div class="device-sub">${escapeHtml(c.detail)}</div></div>
              <span class="scope-tag">${escapeHtml(c.status.toUpperCase())}</span>
            </div>`).join("");
      }
    });
  }

  let robotLabModeActive = false;

  function formatRemainingSec(sec) {
    const s = Math.max(0, Math.round(Number(sec || 0)));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${m}:${String(rem).padStart(2, "0")}`;
  }

  function renderRobot(robot) {
    if (!robot || !robotBackendBadge) return;
    robotBackendBadge.textContent = robot.backend || "simulator";
    const estop = Boolean(robot.estop_active);
    robotLabModeActive = Boolean(robot.lab_mode_active);

    if (robotEstopBadge) robotEstopBadge.hidden = !estop;
    if (robotResetBtn) robotResetBtn.hidden = !estop;
    if (robotLabModeBadge) {
      robotLabModeBadge.hidden = !robotLabModeActive;
      if (robotLabModeActive) {
        robotLabModeBadge.textContent = `Lab Mode ${formatRemainingSec(robot.lab_mode_remaining_sec)}`;
      }
    }
    if (robotLabModeBtn) {
      robotLabModeBtn.disabled = estop;
      robotLabModeBtn.textContent = robotLabModeActive ? "Disable Lab Mode" : "Enable 5-Min Lab Mode";
      robotLabModeBtn.className = robotLabModeActive ? "btn btn-ghost" : "btn btn-primary";
    }
    if (robotStatusMeta) {
      if (estop) {
        robotStatusMeta.textContent = `LOCKED by Emergency Stop: ${robot.estop_reason || "Manual reset required"}.`;
      } else {
        const lim = robot.limits || {};
        robotStatusMeta.textContent = `Hard caps: speed <= ${lim.max_speed_pct ?? 50}%, duration <= ${lim.max_duration_sec ?? 3.0}s, auto-stop active. Press Spacebar outside inputs for instant E-Stop.`;
      }
    }
    if (robotPoseReadout) {
      const tel = robot.telemetry || {};
      const pose = tel.pose || { x: 0, y: 0, heading_deg: 0 };
      const stateLabel = estop ? "STOPPED (LOCKED)" : (robot.is_moving ? `${robot.active_direction} @ ${robot.active_speed_pct}%` : "Idle");
      robotPoseReadout.innerHTML = `
        <div class="device-row">
          <div>
            <div class="device-name">Pose: x=${Number(pose.x || 0).toFixed(2)}m, y=${Number(pose.y || 0).toFixed(2)}m, heading=${Number(pose.heading_deg || 0).toFixed(1)}&deg;</div>
            <div class="device-sub">Motion: ${escapeHtml(stateLabel)} • Auto-stops: ${Number(robot.auto_stop_count || 0)}</div>
          </div>
          <a class="dashboard-tab" href="/dashboard/hud3d">View in 3D HUD</a>
        </div>`;
    }
  }

  async function triggerGlobalEmergencyStop(source) {
    try {
      const resp = await fetch("/api/robot/emergency-stop", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          reason: `Emergency stop triggered (${source})`,
          source: source,
        }),
      });
      if (resp.ok) {
        const data = await resp.json();
        if (data.state) renderRobot(data.state);
        if (emergencyStopBtn) {
          emergencyStopBtn.textContent = "E-STOP ACTIVE";
          setTimeout(() => {
            emergencyStopBtn.textContent = "Emergency Stop";
          }, 2500);
        }
      }
    } catch (err) {
      console.error("Emergency stop failed:", err);
    }
  }

  if (emergencyStopBtn) {
    emergencyStopBtn.addEventListener("click", () => triggerGlobalEmergencyStop("dashboard_topbar"));
  }
  if (stopBrowserAgentBtn) {
    stopBrowserAgentBtn.addEventListener("click", async () => {
      try {
        await fetch("/api/dashboard/computer-use/stop", { method: "POST" });
        stopBrowserAgentBtn.textContent = "Browser Agent Stopped";
        setTimeout(() => {
          stopBrowserAgentBtn.textContent = "Stop Browser Agent";
        }, 2500);
      } catch (err) {
        console.error("Failed to stop browser agent:", err);
      }
    });
  }
  if (robotEstopBtn) {
    robotEstopBtn.addEventListener("click", () => triggerGlobalEmergencyStop("dashboard_robot_btn"));
  }
  if (robotResetBtn) {
    robotResetBtn.addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/robot/reset", { method: "POST" });
        if (resp.ok) {
          const data = await resp.json();
          if (data.state) renderRobot(data.state);
        }
      } catch (err) {
        console.error("Robot reset failed:", err);
      }
    });
  }
  if (robotLabModeBtn) {
    robotLabModeBtn.addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/robot/lab-mode", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: !robotLabModeActive, duration_sec: 300 }),
        });
        if (resp.ok) renderRobot(await resp.json());
      } catch (err) {
        console.error("Lab mode toggle failed:", err);
      }
    });
  }

  // Spacebar Emergency Stop (outside editable text inputs/selects)
  document.addEventListener("keydown", (event) => {
    if (event.code !== "Space" && event.key !== " ") return;
    const tag = (event.target && event.target.tagName ? event.target.tagName.toUpperCase() : "");
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (event.target && event.target.isContentEditable)) {
      return;
    }
    event.preventDefault();
    triggerGlobalEmergencyStop("dashboard_spacebar");
  });

  if (brainModeToggle) {
    brainModeToggle.querySelectorAll("button[data-brain-mode]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mode = btn.getAttribute("data-brain-mode");
        try {
          const resp = await fetch("/api/dashboard/swarm/mode", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mode }),
          });
          if (resp.ok) renderSwarm(await resp.json());
        } catch (err) {
          console.error("Swarm mode switch failed:", err);
        }
      });
    });
  }

  if (swarmRetryBtn) {
    swarmRetryBtn.addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/dashboard/swarm/retry", { method: "POST" });
        if (resp.ok) renderSwarm(await resp.json());
      } catch (err) {
        console.error("Swarm retry failed:", err);
      }
    });
  }

  let activeStudySessionId = null;

  function renderStudyProgress(study) {
    if (!study || !studyDueCount) return;
    const dueToday = Number(study.due_today || 0);
    const streak = Number(study.streak_days || 0);
    studyDueCount.textContent = `${dueToday} due`;
    if (studyStreakBadge) {
      studyStreakBadge.textContent = `${streak}-day streak`;
    }
    if (studySummary && study.summary) {
      studySummary.textContent = study.summary;
    }
    if (studyWeakTopics) {
      const weak = study.weak_topics || [];
      if (weak.length === 0) {
        studyWeakTopics.innerHTML = '<p class="empty-state">No weak topics to revise right now.</p>';
      } else {
        studyWeakTopics.innerHTML = weak
          .map((t) => {
            const avgTxt = t.avg_rating != null ? `avg ${t.avg_rating}/4` : "new";
            const lapseTxt = t.lapses ? ` • ${t.lapses} missed` : "";
            return `
            <div class="device-row">
              <div>
                <div class="device-name">${escapeHtml(t.topic)}</div>
                <div class="device-sub">${escapeHtml(t.due_today)} due • ${escapeHtml(avgTxt)}${escapeHtml(lapseTxt)}</div>
              </div>
              <button type="button" class="btn btn-ghost study-topic-btn" data-study-topic="${escapeHtml(t.topic)}">Quiz</button>
            </div>`;
          })
          .join("");

        studyWeakTopics.querySelectorAll("button[data-study-topic]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await startStudyQuiz(btn.getAttribute("data-study-topic"));
          });
        });
      }
    }
  }

  async function startStudyQuiz(topic) {
    if (!studyQuizPanel) return;
    const language = studyLangSelect ? studyLangSelect.value : "en";
    try {
      const resp = await fetch("/api/dashboard/study/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ topic: topic || null, max_questions: 5, language }),
      });
      if (!resp.ok) return;
      const data = await resp.json();
      if (data.progress) renderStudyProgress(data.progress);
      if (data.mode !== "interactive" || !data.current_card) {
        activeStudySessionId = null;
        studyQuizPanel.hidden = false;
        if (studyQuizProgress) studyQuizProgress.textContent = "All caught up";
        if (studyQuizCitation) studyQuizCitation.textContent = "";
        if (studyQuizQuestion) studyQuizQuestion.textContent = data.message || "No cards due right now.";
        if (studyAnswerForm) studyAnswerForm.hidden = true;
        if (studyQuizFeedback) studyQuizFeedback.hidden = true;
        return;
      }
      activeStudySessionId = data.session_id;
      studyQuizPanel.hidden = false;
      if (studyAnswerForm) studyAnswerForm.hidden = false;
      if (studyQuizFeedback) studyQuizFeedback.hidden = true;
      if (studyQuizProgress) studyQuizProgress.textContent = `Question 1 of ${data.total_questions}`;
      if (studyQuizCitation) {
        studyQuizCitation.textContent = data.current_card.citation || data.current_card.topic || "";
      }
      if (studyQuizQuestion) studyQuizQuestion.textContent = data.current_card.question;
      if (studyAnswerInput) {
        studyAnswerInput.value = "";
        studyAnswerInput.focus();
      }
    } catch (err) {
      console.error("Failed to start viva quiz:", err);
    }
  }

  if (startQuizBtn) {
    startQuizBtn.addEventListener("click", async () => {
      await startStudyQuiz(null);
    });
  }

  if (studyAnswerForm) {
    studyAnswerForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!activeStudySessionId || !studyAnswerInput) return;
      const answer = studyAnswerInput.value.trim();
      if (!answer) return;
      try {
        const resp = await fetch("/api/dashboard/study/answer", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: activeStudySessionId, answer }),
        });
        if (!resp.ok) return;
        const data = await resp.json();
        if (data.progress) renderStudyProgress(data.progress);
        if (studyQuizFeedback) {
          studyQuizFeedback.hidden = false;
          studyQuizFeedback.innerHTML = `<span class="scope-tag">${escapeHtml(data.rating)}</span> ${escapeHtml(data.feedback || "")}`;
        }
        if (data.done || !data.next_card) {
          activeStudySessionId = null;
          if (studyAnswerForm) studyAnswerForm.hidden = true;
          if (studyQuizProgress) studyQuizProgress.textContent = `Complete (${data.completed}/${data.total_questions})`;
          if (studyQuizQuestion) studyQuizQuestion.textContent = "5-minute viva session complete! Your next FSRS due dates are saved.";
          if (studyQuizCitation) studyQuizCitation.textContent = "";
        } else {
          if (studyQuizProgress) studyQuizProgress.textContent = `Question ${data.completed + 1} of ${data.total_questions}`;
          if (studyQuizCitation) studyQuizCitation.textContent = data.next_card.citation || data.next_card.topic || "";
          if (studyQuizQuestion) studyQuizQuestion.textContent = data.next_card.question;
          studyAnswerInput.value = "";
          studyAnswerInput.focus();
        }
      } catch (err) {
        console.error("Failed to submit viva answer:", err);
      }
    });
  }

  if (focusToggleBtn) {
    focusToggleBtn.addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/dashboard/focus/toggle", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: !focusEnabled }),
        });
        if (resp.ok) renderFocus(await resp.json());
      } catch (err) {
        console.error("Focus toggle failed:", err);
      }
    });
  }

  if (gestureToggleBtn) {
    gestureToggleBtn.addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/dashboard/gestures", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: !gestureActive }),
        });
        if (resp.ok) {
          const data = await resp.json();
          renderGestures(data);
        }
      } catch (err) {
        console.error("Gesture toggle failed:", err);
      }
    });
  }

  setInterval(() => {
    if (approvals.length > 0) renderApprovals();
  }, 1000);

  // ---------------- Settings Tab, Android QR Pairing & First-Run Wizard ----------------
  let currentAiMode = "cloud";
  let wizardAiMode = "cloud";
  let wizardStep = 1;
  let wizardAutoShown = false;
  let latestPairingPayload = "";

  function showSettingsBanner(message, kind) {
    if (!settingsStatusBanner) return;
    settingsStatusBanner.hidden = !message;
    settingsStatusBanner.textContent = message || "";
    settingsStatusBanner.className = "settings-status-banner" + (kind ? ` ${kind}` : "");
  }

  function setAiModeUi(mode) {
    currentAiMode = mode === "ollama" ? "ollama" : "cloud";
    if (brainCloudBtn) brainCloudBtn.classList.toggle("active", currentAiMode === "cloud");
    if (brainOllamaBtn) brainOllamaBtn.classList.toggle("active", currentAiMode === "ollama");
    if (settingsBrainTag) {
      settingsBrainTag.textContent = currentAiMode === "ollama" ? "Offline Ollama" : "Cloud Gemini";
    }
  }

  function setWizardModeUi(mode) {
    wizardAiMode = mode === "ollama" ? "ollama" : "cloud";
    if (wizCloudBtn) wizCloudBtn.classList.toggle("active", wizardAiMode === "cloud");
    if (wizOllamaBtn) wizOllamaBtn.classList.toggle("active", wizardAiMode === "ollama");
  }

  function renderAppSettings(s) {
    if (!s) return;
    setAiModeUi(s.ai_brain_mode || "cloud");
    setWizardModeUi(s.ai_brain_mode || "cloud");

    if (geminiKeyStatus) {
      geminiKeyStatus.textContent = s.gemini_api_key_set ? `Saved (${s.gemini_api_key_masked})` : "Not set";
      geminiKeyStatus.classList.toggle("set", Boolean(s.gemini_api_key_set));
    }
    if (sarvamKeyStatus) {
      sarvamKeyStatus.textContent = s.sarvam_api_key_set ? `Saved (${s.sarvam_api_key_masked})` : "Not set";
      sarvamKeyStatus.classList.toggle("set", Boolean(s.sarvam_api_key_set));
    }
    if (geminiKeyInput) geminiKeyInput.value = "";
    if (sarvamKeyInput) sarvamKeyInput.value = "";

    if (ollamaModelInput && s.ollama_model) ollamaModelInput.value = s.ollama_model;
    if (ollamaUrlInput && s.ollama_base_url) ollamaUrlInput.value = s.ollama_base_url;
    if (geminiLiveModelInput) geminiLiveModelInput.value = s.gemini_live_model || "gemini-live-1";

    const langs = new Set(s.preferred_languages || ["en", "mr", "hi"]);
    if (langEnCheck) langEnCheck.checked = langs.has("en");
    if (langMrCheck) langMrCheck.checked = langs.has("mr");
    if (langHiCheck) langHiCheck.checked = langs.has("hi");
    if (wizLangEn) wizLangEn.checked = langs.has("en");
    if (wizLangMr) wizLangMr.checked = langs.has("mr");
    if (wizLangHi) wizLangHi.checked = langs.has("hi");

    if (settingsPersonalitySelect && s.personality_mode) {
      settingsPersonalitySelect.value = s.personality_mode;
    }
    if (wizPersonality && s.personality_mode) {
      wizPersonality.value = s.personality_mode;
    }

    const features = s.features || {};
    document.querySelectorAll("input.ui-switch[data-feature]").forEach((cb) => {
      const key = cb.getAttribute("data-feature");
      if (key in features) cb.checked = Boolean(features[key]);
    });

    if (launchAtStartupToggle) {
      launchAtStartupToggle.checked = Boolean(s.launch_at_startup);
      if (s.autostart_supported === false) {
        launchAtStartupToggle.disabled = true;
        launchAtStartupToggle.title = "Available on Windows only";
      } else {
        launchAtStartupToggle.disabled = false;
        launchAtStartupToggle.title = "";
      }
    }
    if (proactiveBriefingToggle) {
      proactiveBriefingToggle.checked = s.proactive_briefing_enabled !== false;
    }
    if (briefingTimeInput && s.briefing_time) {
      briefingTimeInput.value = s.briefing_time;
    }
    if (dndEnabledToggle) {
      dndEnabledToggle.checked = s.dnd_enabled !== false;
    }
    if (dndStartInput && s.dnd_start) {
      dndStartInput.value = s.dnd_start;
    }
    if (dndEndInput && s.dnd_end) {
      dndEndInput.value = s.dnd_end;
    }
    if (ntfyEnabledToggle) {
      ntfyEnabledToggle.checked = s.ntfy_enabled === true;
    }
    if (ntfyStatusBadge) {
      const enabled = s.ntfy_enabled === true;
      const ready = enabled && s.ntfy_topic_set;
      ntfyStatusBadge.textContent = ready ? "Active" : (enabled ? "Needs Topic" : "Off");
    }
    if (ntfyServerUrlInput && s.ntfy_server_url) {
      ntfyServerUrlInput.value = s.ntfy_server_url;
    }
    if (ntfyTopicMaskedHint) {
      ntfyTopicMaskedHint.textContent = s.ntfy_topic_set ? `(${s.ntfy_topic_masked || "saved"})` : "(not set)";
    }
    if (ntfyTopicWarning) {
      if (s.ntfy_topic_weak && s.ntfy_topic_warning) {
        ntfyTopicWarning.textContent = s.ntfy_topic_warning;
        ntfyTopicWarning.hidden = false;
      } else {
        ntfyTopicWarning.textContent = "";
        ntfyTopicWarning.hidden = true;
      }
    }
    if (ntfyTokenMaskedHint) {
      ntfyTokenMaskedHint.textContent = s.ntfy_token_set ? `(${s.ntfy_token_masked || "saved"})` : "(optional)";
    }
    if (ntfyCallbackUrlInput && typeof s.ntfy_callback_base_url === "string") {
      ntfyCallbackUrlInput.value = s.ntfy_callback_base_url;
    }
    if (storeInteractionsToggle) {
      storeInteractionsToggle.checked = s.store_interactions !== false;
    }
    const askBeforeLockSleepEl = document.getElementById("askBeforeLockSleepToggle");
    if (askBeforeLockSleepEl) {
      askBeforeLockSleepEl.checked = s.ask_before_lock_sleep === true;
    }
    const wakeSensEl = document.getElementById("wakeWordSensitivityInput");
    if (wakeSensEl && typeof s.wake_word_sensitivity === "number") {
      wakeSensEl.value = String(s.wake_word_sensitivity);
    }
    if (typeof window.__jarvisSyncHandsFree === "function") {
      window.__jarvisSyncHandsFree(features.wake_word !== false, s.wake_word_sensitivity);
    }
    if (experimentalBrowserControlToggle) {
      experimentalBrowserControlToggle.checked = s.experimental_browser_control === true;
    }
    if (browserComputerUseModelInput && s.browser_computer_use_model) {
      browserComputerUseModelInput.value = s.browser_computer_use_model;
    }

    if (settingsPathsSummary && s.paths) {
      const p = s.paths;
      const modeTag = p.packaged ? "Packaged (%LOCALAPPDATA%)" : "Dev Mode";
      settingsPathsSummary.innerHTML =
        `<strong>${escapeHtml(modeTag)}</strong><br>` +
        `Data: <code>${escapeHtml(p.app_data_dir || "")}</code><br>` +
        `Settings: <code>${escapeHtml(p.settings_path || "")}</code><br>` +
        `DB: <code>${escapeHtml(p.db_path || "")}</code> • ProjectFiles: <code>${escapeHtml(p.project_files_dir || "")}</code>`;
    }

    if (!s.setup_completed && !wizardAutoShown && setupWizardModal) {
      wizardAutoShown = true;
      openSetupWizard();
    }
  }

  async function loadAppSettings() {
    try {
      const resp = await fetch("/api/dashboard/settings");
      if (resp.ok) renderAppSettings(await resp.json());
    } catch (err) {
      console.error("Failed to load settings:", err);
    }
  }

  async function loadPairingQr(ensureToken) {
    try {
      const qs = ensureToken ? "?ensure_token=true" : "";
      const resp = await fetch(`/api/dashboard/pairing-qr${qs}`);
      if (!resp.ok) return;
      const data = await resp.json();
      latestPairingPayload = data.payload || "";
      if (pairServerUrl) pairServerUrl.value = data.server_url || "";
      if (pairAuthToken) pairAuthToken.value = data.auth_token || "";
      if (pairTokenStatus) {
        pairTokenStatus.textContent = data.auth_configured ? "Ready to Scan" : "No Token Yet";
      }
      const qrHtml = data.qr && data.qr.data_uri
        ? `<img src="${data.qr.data_uri}" alt="Pair Android Phone QR Code" />`
        : `<span class="muted">QR unavailable</span>`;
      if (pairQrContainer) pairQrContainer.innerHTML = qrHtml;
      if (wizQrContainer) wizQrContainer.innerHTML = qrHtml;
      if (wizQrUrl) wizQrUrl.textContent = data.server_url || "";
    } catch (err) {
      console.error("Failed to load pairing QR:", err);
    }
  }

  function collectSettingsFromForm() {
    const langs = [];
    if (langEnCheck && langEnCheck.checked) langs.push("en");
    if (langMrCheck && langMrCheck.checked) langs.push("mr");
    if (langHiCheck && langHiCheck.checked) langs.push("hi");
    const features = {};
    document.querySelectorAll("input.ui-switch[data-feature]").forEach((cb) => {
      const key = cb.getAttribute("data-feature");
      features[key] = Boolean(cb.checked);
    });
    const payload = {
      setup_completed: true,
      ai_brain_mode: currentAiMode,
      ollama_model: ollamaModelInput ? ollamaModelInput.value.trim() : "",
      ollama_base_url: ollamaUrlInput ? ollamaUrlInput.value.trim() : "",
      gemini_live_model: geminiLiveModelInput ? (geminiLiveModelInput.value.trim() || "gemini-live-1") : "gemini-live-1",
      preferred_languages: langs.length ? langs : ["en"],
      personality_mode: settingsPersonalitySelect ? settingsPersonalitySelect.value : "default",
      features,
    };
    if (launchAtStartupToggle && !launchAtStartupToggle.disabled) {
      payload.launch_at_startup = Boolean(launchAtStartupToggle.checked);
    }
    if (storeInteractionsToggle) {
      payload.store_interactions = Boolean(storeInteractionsToggle.checked);
    }
    const askBeforeLockSleepEl = document.getElementById("askBeforeLockSleepToggle");
    if (askBeforeLockSleepEl) {
      payload.ask_before_lock_sleep = Boolean(askBeforeLockSleepEl.checked);
    }
    const wakeSensEl = document.getElementById("wakeWordSensitivityInput");
    if (wakeSensEl) {
      const parsed = parseFloat(wakeSensEl.value);
      if (!Number.isNaN(parsed)) payload.wake_word_sensitivity = parsed;
    }
    if (experimentalBrowserControlToggle) {
      payload.experimental_browser_control = Boolean(experimentalBrowserControlToggle.checked);
    }
    if (browserComputerUseModelInput && browserComputerUseModelInput.value.trim()) {
      payload.browser_computer_use_model = browserComputerUseModelInput.value.trim();
    }
    if (proactiveBriefingToggle) {
      payload.proactive_briefing_enabled = Boolean(proactiveBriefingToggle.checked);
    }
    if (briefingTimeInput && briefingTimeInput.value) {
      payload.briefing_time = briefingTimeInput.value;
    }
    if (dndEnabledToggle) {
      payload.dnd_enabled = Boolean(dndEnabledToggle.checked);
    }
    if (dndStartInput && dndStartInput.value) {
      payload.dnd_start = dndStartInput.value;
    }
    if (dndEndInput && dndEndInput.value) {
      payload.dnd_end = dndEndInput.value;
    }
    if (ntfyEnabledToggle) {
      payload.ntfy_enabled = Boolean(ntfyEnabledToggle.checked);
    }
    if (ntfyServerUrlInput && ntfyServerUrlInput.value.trim()) {
      payload.ntfy_server_url = ntfyServerUrlInput.value.trim();
    }
    if (ntfyCallbackUrlInput) {
      payload.ntfy_callback_base_url = ntfyCallbackUrlInput.value.trim();
    }
    const ntTopic = ntfyTopicInput ? ntfyTopicInput.value.trim() : "";
    const ntToken = ntfyTokenInput ? ntfyTokenInput.value.trim() : "";
    if (ntTopic) payload.ntfy_topic = ntTopic;
    if (ntToken) payload.ntfy_token = ntToken;
    const gk = geminiKeyInput ? geminiKeyInput.value.trim() : "";
    const sk = sarvamKeyInput ? sarvamKeyInput.value.trim() : "";
    if (gk) payload.gemini_api_key = gk;
    if (sk) payload.sarvam_api_key = sk;
    return payload;
  }

  async function saveSettingsPatch(patch, feedbackText) {
    try {
      const resp = await fetch("/api/dashboard/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      if (!resp.ok) {
        const errText = await resp.text();
        showSettingsBanner(`Could not save settings: ${errText}`, "error");
        return false;
      }
      const updated = await resp.json();
      renderAppSettings(updated);
      if (settingsSavedBadge) settingsSavedBadge.textContent = "Saved";
      showSettingsBanner(feedbackText || "Settings saved locally to settings.json.", "success");
      await loadPairingQr(false);
      return true;
    } catch (err) {
      showSettingsBanner(`Save error: ${err}`, "error");
      return false;
    }
  }

  function wireSecretToggle(btn, input) {
    if (!btn || !input) return;
    btn.addEventListener("click", () => {
      const reveal = input.type === "password";
      input.type = reveal ? "text" : "password";
      btn.textContent = reveal ? "Hide" : "Show";
    });
  }

  wireSecretToggle(toggleGeminiKeyBtn, geminiKeyInput);
  wireSecretToggle(toggleSarvamKeyBtn, sarvamKeyInput);
  wireSecretToggle(togglePairTokenBtn, pairAuthToken);

  if (brainCloudBtn) brainCloudBtn.addEventListener("click", () => setAiModeUi("cloud"));
  if (brainOllamaBtn) brainOllamaBtn.addEventListener("click", () => setAiModeUi("ollama"));
  document.querySelectorAll(".ollama-preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const model = btn.getAttribute("data-ollama-model");
      if (model && ollamaModelInput) {
        ollamaModelInput.value = model;
        showSettingsBanner(`Selected offline model preset: ${model}. Click Save Settings to apply.`, "success");
      }
    });
  });
  if (wizCloudBtn) wizCloudBtn.addEventListener("click", () => setWizardModeUi("cloud"));
  if (wizOllamaBtn) wizOllamaBtn.addEventListener("click", () => setWizardModeUi("ollama"));

  if (clearGeminiKeyBtn) {
    clearGeminiKeyBtn.addEventListener("click", () => saveSettingsPatch({ clear_gemini_api_key: true }, "GEMINI_API_KEY cleared."));
  }
  if (clearSarvamKeyBtn) {
    clearSarvamKeyBtn.addEventListener("click", () => saveSettingsPatch({ clear_sarvam_api_key: true }, "SARVAM_API_KEY cleared."));
  }

  async function refreshNtfyQr(openBox) {
    if (!ntfyQrBox || !ntfyQrImg) return;
    try {
      const resp = await fetch("/api/dashboard/ntfy/qr");
      const data = await resp.json();
      if (!resp.ok) {
        if (ntfyFeedbackText) ntfyFeedbackText.textContent = data.detail || "Set or generate a secret topic first.";
        return;
      }
      lastNtfySubscribeUrl = data.subscribe_url || "";
      ntfyQrImg.src = data.qr || "";
      if (ntfySubscribeUrlText) ntfySubscribeUrlText.textContent = lastNtfySubscribeUrl;
      if (openBox) ntfyQrBox.style.display = "flex";
    } catch (err) {
      if (ntfyFeedbackText) ntfyFeedbackText.textContent = "Could not load QR code.";
    }
  }

  if (ntfyGenerateTopicBtn) {
    ntfyGenerateTopicBtn.addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/dashboard/ntfy/generate-topic", { method: "POST" });
        const data = await resp.json();
        if (!resp.ok) {
          if (ntfyFeedbackText) ntfyFeedbackText.textContent = data.detail || "Failed to generate topic.";
          return;
        }
        lastNtfySubscribeUrl = data.subscribe_url || "";
        if (ntfyTopicInput) ntfyTopicInput.value = "";
        if (ntfyQrImg && data.qr) ntfyQrImg.src = data.qr;
        if (ntfySubscribeUrlText) ntfySubscribeUrlText.textContent = lastNtfySubscribeUrl;
        if (ntfyQrBox) ntfyQrBox.style.display = "flex";
        if (data.settings) applySettingsToForm(data.settings);
        if (ntfyFeedbackText) ntfyFeedbackText.textContent = "Generated new secret topic! Scan the QR or click Copy URL.";
      } catch (err) {
        if (ntfyFeedbackText) ntfyFeedbackText.textContent = "Network error generating topic.";
      }
    });
  }

  if (ntfyShowQrBtn) {
    ntfyShowQrBtn.addEventListener("click", () => {
      if (ntfyQrBox && ntfyQrBox.style.display === "flex") {
        ntfyQrBox.style.display = "none";
      } else {
        refreshNtfyQr(true);
      }
    });
  }

  if (ntfyCopyTopicBtn) {
    ntfyCopyTopicBtn.addEventListener("click", async () => {
      if (!lastNtfySubscribeUrl) await refreshNtfyQr(false);
      if (!lastNtfySubscribeUrl) return;
      try {
        await navigator.clipboard.writeText(lastNtfySubscribeUrl);
        if (ntfyFeedbackText) ntfyFeedbackText.textContent = "Copied ntfy subscription URL.";
      } catch (err) {
        if (ntfyFeedbackText) ntfyFeedbackText.textContent = lastNtfySubscribeUrl;
      }
    });
  }

  if (ntfyTestAlertBtn) {
    ntfyTestAlertBtn.addEventListener("click", async () => {
      if (ntfyFeedbackText) ntfyFeedbackText.textContent = "Sending test alert…";
      try {
        const resp = await fetch("/api/dashboard/ntfy/test", { method: "POST" });
        const data = await resp.json();
        if (resp.ok && data.ok) {
          if (ntfyFeedbackText) ntfyFeedbackText.textContent = "Test alert sent! Check your phone.";
        } else {
          if (ntfyFeedbackText) ntfyFeedbackText.textContent = data.detail || data.error || "Test alert failed.";
        }
      } catch (err) {
        if (ntfyFeedbackText) ntfyFeedbackText.textContent = "Offline or network error sending test alert.";
      }
    });
  }
  if (checkUpdatesBtn) {
    checkUpdatesBtn.addEventListener("click", async () => {
      if (updateStatusText) updateStatusText.textContent = "Checking for updates…";
      try {
        const resp = await fetch("/api/dashboard/updates/check");
        const data = await resp.json();
        if (updateStatusText) {
          updateStatusText.textContent = data.message || (data.update_available ? `Update available: v${data.latest_version}` : "Up to date");
        }
        if (data.update_available) {
          showSettingsBanner(`${data.message} ${data.release_url || ""}`.trim(), "success");
        }
      } catch (err) {
        if (updateStatusText) updateStatusText.textContent = `Update check failed: ${err}`;
      }
    });
  }

  async function loadMemoryManager(query) {
    if (!memListContainer) return;
    try {
      const qs = query ? `?q=${encodeURIComponent(query)}` : "";
      const resp = await fetch(`/api/dashboard/memories${qs}`);
      if (!resp.ok) return;
      const data = await resp.json();
      const items = data.memories || [];
      if (!items.length) {
        memListContainer.innerHTML = `<div class="muted">No saved memories found.</div>`;
        return;
      }
      memListContainer.innerHTML = items.map((m) => `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid #e2e8f0;">
          <div style="flex:1;min-width:0;">
            <strong>${escapeHtml(m.key || "")}</strong>${m.pinned ? ' <span class="scope-tag" style="font-size:10px;">Pinned</span>' : ""}: <span>${escapeHtml(m.value || "")}</span>
          </div>
          <div style="display:flex;gap:4px;">
            <button type="button" class="btn btn-ghost btn-sm mem-pin-btn" data-k="${escapeHtml(m.key || "")}" data-pinned="${m.pinned ? "1" : "0"}">${m.pinned ? "Unpin" : "Pin"}</button>
            <button type="button" class="btn btn-ghost btn-sm mem-edit-btn" data-k="${escapeHtml(m.key || "")}" data-v="${escapeHtml(m.value || "")}">Edit</button>
            <button type="button" class="btn btn-ghost btn-sm mem-del-btn" data-k="${escapeHtml(m.key || "")}">Delete</button>
          </div>
        </div>
      `).join("");
      memListContainer.querySelectorAll(".mem-pin-btn").forEach((b) => {
        b.addEventListener("click", async () => {
          const k = b.getAttribute("data-k") || "";
          const currentlyPinned = b.getAttribute("data-pinned") === "1";
          if (!k) return;
          await fetch(`/api/dashboard/memories/${encodeURIComponent(k)}/pin`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pinned: !currentlyPinned }),
          });
          loadMemoryManager(memSearchInput ? memSearchInput.value.trim() : "");
        });
      });
      memListContainer.querySelectorAll(".mem-edit-btn").forEach((b) => {
        b.addEventListener("click", () => {
          if (memKeyInput) memKeyInput.value = b.getAttribute("data-k") || "";
          if (memValInput) memValInput.value = b.getAttribute("data-v") || "";
        });
      });
      memListContainer.querySelectorAll(".mem-del-btn").forEach((b) => {
        b.addEventListener("click", async () => {
          const k = b.getAttribute("data-k") || "";
          if (!k) return;
          await fetch(`/api/dashboard/memories/${encodeURIComponent(k)}`, { method: "DELETE" });
          loadMemoryManager(memSearchInput ? memSearchInput.value.trim() : "");
        });
      });
    } catch (_err) {
      memListContainer.innerHTML = `<div class="muted">Could not load memories.</div>`;
    }
  }

  if (memSearchBtn) {
    memSearchBtn.addEventListener("click", () => loadMemoryManager(memSearchInput ? memSearchInput.value.trim() : ""));
  }
  if (memSaveBtn) {
    memSaveBtn.addEventListener("click", async () => {
      const k = memKeyInput ? memKeyInput.value.trim() : "";
      const v = memValInput ? memValInput.value.trim() : "";
      if (!k || !v) return;
      await fetch("/api/dashboard/memories", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: k, value: v, category: "general" }),
      });
      if (memKeyInput) memKeyInput.value = "";
      if (memValInput) memValInput.value = "";
      loadMemoryManager(memSearchInput ? memSearchInput.value.trim() : "");
    });
  }
  if (memListContainer) {
    loadMemoryManager("");
  }

  if (memCleanupBtn) {
    memCleanupBtn.addEventListener("click", async () => {
      memCleanupBtn.disabled = true;
      if (memCleanupStatus) {
        memCleanupStatus.hidden = false;
        memCleanupStatus.textContent = "Backing up DB and cleaning up memory…";
      }
      try {
        const resp = await fetch("/api/dashboard/memories/cleanup", { method: "POST" });
        const data = await resp.json();
        if (memCleanupStatus) {
          memCleanupStatus.textContent = data.summary || (data.ok ? "Memory cleanup complete." : (data.error || "Cleanup failed."));
        }
        loadMemoryManager(memSearchInput ? memSearchInput.value.trim() : "");
      } catch (_err) {
        if (memCleanupStatus) memCleanupStatus.textContent = "Memory cleanup request failed.";
      } finally {
        memCleanupBtn.disabled = false;
      }
    });
  }

  function showRoutineStatus(text) {
    if (!routinesStatusBanner) return;
    routinesStatusBanner.hidden = !text;
    routinesStatusBanner.textContent = text || "";
  }

  async function loadRoutines() {
    if (!routinesListContainer) return;
    try {
      const resp = await fetch("/api/dashboard/routines");
      if (!resp.ok) return;
      const data = await resp.json();
      const items = data.routines || [];
      if (routinesCountBadge) routinesCountBadge.textContent = `${items.length} saved`;
      if (!items.length) {
        routinesListContainer.innerHTML = `<div class="muted">No routines saved yet.</div>`;
        return;
      }
      routinesListContainer.innerHTML = items.map((r) => `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid #e2e8f0;">
          <div style="flex:1;min-width:0;">
            <strong>${escapeHtml(r.name || r.key)}</strong> <span class="muted">(${r.step_count || (r.steps || []).length} steps)</span>
            ${r.description ? `<div class="muted" style="font-size:11px;">${escapeHtml(r.description)}</div>` : ""}
          </div>
          <div style="display:flex;gap:4px;">
            <button type="button" class="btn btn-primary btn-sm rt-run-btn" data-k="${escapeHtml(r.key)}">Run</button>
            <button type="button" class="btn btn-ghost btn-sm rt-edit-btn" data-k="${escapeHtml(r.key)}">Edit</button>
            <button type="button" class="btn btn-ghost btn-sm rt-del-btn" data-k="${escapeHtml(r.key)}">Delete</button>
          </div>
        </div>
      `).join("");

      const byKey = new Map(items.map((it) => [it.key, it]));
      routinesListContainer.querySelectorAll(".rt-edit-btn").forEach((b) => {
        b.addEventListener("click", () => {
          const item = byKey.get(b.getAttribute("data-k") || "");
          if (!item) return;
          if (routineNameInput) routineNameInput.value = item.name || item.key;
          if (routineDescInput) routineDescInput.value = item.description || "";
          if (routineStepsInput) routineStepsInput.value = JSON.stringify(item.steps || [], null, 2);
          showRoutineStatus(`Editing '${item.name || item.key}'.`);
        });
      });
      routinesListContainer.querySelectorAll(".rt-del-btn").forEach((b) => {
        b.addEventListener("click", async () => {
          const k = b.getAttribute("data-k") || "";
          if (!k) return;
          await fetch(`/api/dashboard/routines/${encodeURIComponent(k)}`, { method: "DELETE" });
          showRoutineStatus(`Deleted routine '${k}'.`);
          loadRoutines();
        });
      });
      routinesListContainer.querySelectorAll(".rt-run-btn").forEach((b) => {
        b.addEventListener("click", async () => {
          const k = b.getAttribute("data-k") || "";
          if (!k) return;
          showRoutineStatus(`Running '${k}'…`);
          const rResp = await fetch(`/api/dashboard/routines/${encodeURIComponent(k)}/run`, { method: "POST" });
          const rData = await rResp.json();
          if (rData.confirmation_required && rData.pause_id) {
            showRoutineStatus(rData.summary || "Routine paused for approval. Check Pending Approvals.");
            loadSnapshot();
          } else {
            showRoutineStatus(rData.summary || (rData.ok ? "Routine completed." : (rData.error || "Routine failed.")));
          }
        });
      });
    } catch (_err) {
      routinesListContainer.innerHTML = `<div class="muted">Could not load routines.</div>`;
    }
  }

  if (routineSaveBtn) {
    routineSaveBtn.addEventListener("click", async () => {
      const name = routineNameInput ? routineNameInput.value.trim() : "";
      const description = routineDescInput ? routineDescInput.value.trim() : "";
      const rawSteps = routineStepsInput ? routineStepsInput.value.trim() : "";
      if (!name || !rawSteps) {
        showRoutineStatus("Please enter a routine name and steps JSON.");
        return;
      }
      let steps;
      try {
        steps = JSON.parse(rawSteps);
      } catch (_err) {
        showRoutineStatus("Steps must be valid JSON array of tool step objects.");
        return;
      }
      const resp = await fetch("/api/dashboard/routines", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, description, steps, overwrite: true }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        showRoutineStatus(data.detail || "Could not save routine.");
        return;
      }
      showRoutineStatus(`Saved routine '${data.routine.name}'.`);
      loadRoutines();
    });
  }
  if (routineClearBtn) {
    routineClearBtn.addEventListener("click", () => {
      if (routineNameInput) routineNameInput.value = "";
      if (routineDescInput) routineDescInput.value = "";
      if (routineStepsInput) routineStepsInput.value = "";
      showRoutineStatus("");
    });
  }
  if (routinesListContainer) {
    loadRoutines();
  }

  if (exportBackupBtn) {
    exportBackupBtn.addEventListener("click", async () => {
      if (backupStatusText) backupStatusText.textContent = "Creating secret-free backup…";
      try {
        const resp = await fetch("/api/dashboard/backup/export", { method: "POST" });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const blob = await resp.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = "jarvis_brain_backup.zip";
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        if (backupStatusText) backupStatusText.textContent = "Backup downloaded (API keys excluded).";
      } catch (err) {
        if (backupStatusText) backupStatusText.textContent = `Export failed: ${err}`;
      }
    });
  }
  if (restoreBackupInput) {
    restoreBackupInput.addEventListener("change", async () => {
      const file = restoreBackupInput.files && restoreBackupInput.files[0];
      if (!file) return;
      if (backupStatusText) backupStatusText.textContent = "Restoring backup…";
      const form = new FormData();
      form.append("file", file);
      try {
        const resp = await fetch("/api/dashboard/backup/restore", { method: "POST", body: form });
        const data = await resp.json();
        if (!resp.ok || !data.ok) throw new Error(data.detail || "Restore failed");
        if (backupStatusText) backupStatusText.textContent = `Restored ${(data.restored_files || []).length} item(s).`;
        loadMemoryManager("");
      } catch (err) {
        if (backupStatusText) backupStatusText.textContent = `Restore error: ${err}`;
      } finally {
        restoreBackupInput.value = "";
      }
    });
  }
  // ---------------- Proactive Morning Briefing Card ----------------
  let currentBriefing = null;

  function renderBriefingQuietBadge(quietHours) {
    if (!briefingQuietBadge) return;
    if (quietHours && quietHours.active) {
      briefingQuietBadge.hidden = false;
      briefingQuietBadge.textContent = "Quiet Hours On";
      briefingQuietBadge.title = quietHours.reason || "Spoken alerts suppressed";
    } else {
      briefingQuietBadge.hidden = true;
    }
  }

  function renderBriefingLatest(br) {
    if (!briefingCard) return;
    currentBriefing = br && br.id ? br : null;
    if (!currentBriefing) {
      briefingCard.hidden = false;
      if (briefingTitle) briefingTitle.textContent = "Morning Briefing";
      if (briefingMeta) briefingMeta.textContent = "Ready when you are — click Run Briefing Now for a smart summary.";
      if (briefingChips) briefingChips.hidden = true;
      if (briefingBullets) briefingBullets.innerHTML = "";
      if (briefingDrafts) briefingDrafts.hidden = true;
      return;
    }
    briefingCard.hidden = Boolean(currentBriefing.dismissed);
    if (briefingTitle) briefingTitle.textContent = currentBriefing.headline || "Morning Briefing";
    if (briefingMeta) {
      const stamp = [currentBriefing.time, currentBriefing.date].filter(Boolean).join(" • ");
      briefingMeta.textContent = stamp || "Updated just now";
    }
    renderBriefingQuietBadge(currentBriefing.quiet_hours);

    const counts = currentBriefing.counts || {};
    if (briefingChips) briefingChips.hidden = false;
    if (briefingUrgentChip) briefingUrgentChip.textContent = `${counts.URGENT_NUDGE || 0} Urgent`;
    if (briefingDigestChip) briefingDigestChip.textContent = `${counts.DIGEST || 0} Digest`;
    if (briefingDraftChip) briefingDraftChip.textContent = `${counts.QUIET_DRAFT || 0} Drafts`;
    if (briefingSilentChip) briefingSilentChip.textContent = `${counts.SILENT || 0} Silent`;

    if (briefingBullets) {
      const bullets = Array.isArray(currentBriefing.bullets) ? currentBriefing.bullets.slice(0, 5) : [];
      if (bullets.length) {
        briefingBullets.innerHTML = bullets.map((b) => `<li>${escapeHtml(String(b))}</li>`).join("");
      } else {
        briefingBullets.innerHTML = `<li class="muted">No urgent changes or digest items right now.</li>`;
      }
    }

    const drafts = Array.isArray(currentBriefing.quiet_drafts) ? currentBriefing.quiet_drafts : [];
    if (briefingDrafts && briefingDraftsList) {
      if (drafts.length) {
        briefingDrafts.hidden = false;
        briefingDraftsList.innerHTML = drafts.map((d) => `
          <div class="briefing-draft-item">
            <div class="briefing-draft-head">
              <strong>${escapeHtml(String(d.title || "Draft"))}</strong>
              <span class="scope-tag">${escapeHtml(String(d.kind === "reply_draft" ? "Reply Draft" : "Checklist"))}</span>
            </div>
            <div class="briefing-draft-body">${escapeHtml(String(d.content || ""))}</div>
          </div>
        `).join("");
      } else {
        briefingDrafts.hidden = true;
        briefingDraftsList.innerHTML = "";
      }
    }
  }

  function renderBriefingState(state) {
    if (!state) return;
    renderBriefingQuietBadge(state.quiet_hours);
    if (state.latest) {
      renderBriefingLatest(state.latest);
    }
  }

  if (briefingRunBtn) {
    briefingRunBtn.addEventListener("click", async () => {
      briefingRunBtn.disabled = true;
      try {
        const resp = await fetch("/api/dashboard/briefing/run", { method: "POST" });
        const data = await resp.json();
        if (data && data.state) renderBriefingState(data.state);
        else if (data && data.briefing) renderBriefingLatest(data.briefing);
      } catch (err) {
        if (briefingMeta) briefingMeta.textContent = `Could not run briefing: ${err}`;
      } finally {
        briefingRunBtn.disabled = false;
      }
    });
  }

  if (briefingDismissBtn) {
    briefingDismissBtn.addEventListener("click", async () => {
      try {
        await fetch("/api/dashboard/briefing/dismiss", { method: "POST" });
        if (briefingCard) briefingCard.hidden = true;
      } catch (_err) {
        if (briefingCard) briefingCard.hidden = true;
      }
    });
  }

  if (briefingPlayBtn) {
    briefingPlayBtn.addEventListener("click", async () => {
      briefingPlayBtn.disabled = true;
      try {
        const resp = await fetch("/api/dashboard/briefing/play", { method: "POST" });
        const data = await resp.json();
        const text = (data && data.spoken_text) || (currentBriefing && currentBriefing.spoken_text) || "";
        if (text && "speechSynthesis" in window) {
          window.speechSynthesis.cancel();
          const utter = new SpeechSynthesisUtterance(text);
          window.speechSynthesis.speak(utter);
        }
      } catch (err) {
        if (briefingMeta) briefingMeta.textContent = `Voice summary failed: ${err}`;
      } finally {
        briefingPlayBtn.disabled = false;
      }
    });
  }

  if (saveSettingsBtn) {
    saveSettingsBtn.addEventListener("click", () => saveSettingsPatch(collectSettingsFromForm(), "Settings saved locally and applied live."));
  }
  if (launchAtStartupToggle) {
    launchAtStartupToggle.addEventListener("change", async () => {
      const desired = Boolean(launchAtStartupToggle.checked);
      try {
        const resp = await fetch("/api/dashboard/autostart", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: desired }),
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
          launchAtStartupToggle.checked = Boolean(data.enabled);
          showSettingsBanner(`Could not update Windows startup entry: ${data.error || resp.statusText}`, "error");
          return;
        }
        launchAtStartupToggle.checked = Boolean(data.enabled);
        showSettingsBanner(
          data.enabled
            ? "Jarvis will now launch automatically when Windows starts."
            : "Removed Jarvis from Windows startup.",
          "success"
        );
      } catch (err) {
        launchAtStartupToggle.checked = !desired;
        showSettingsBanner(`Startup toggle error: ${err}`, "error");
      }
    });
  }
  if (refreshPairQrBtn) {
    refreshPairQrBtn.addEventListener("click", () => loadPairingQr(true));
  }
  if (regenPairTokenBtn) {
    regenPairTokenBtn.addEventListener("click", async () => {
      await saveSettingsPatch({ regenerate_auth_token: true }, "Generated a new Android pairing token.");
      await loadPairingQr(true);
    });
  }
  if (copyPairPayloadBtn) {
    copyPairPayloadBtn.addEventListener("click", async () => {
      if (!latestPairingPayload) await loadPairingQr(true);
      try {
        await navigator.clipboard.writeText(latestPairingPayload);
        showSettingsBanner("Pairing JSON copied to clipboard.", "success");
      } catch (_err) {
        showSettingsBanner("Select and copy the URL & token manually.", "");
      }
    });
  }

  function renderWizardStep() {
    document.querySelectorAll(".wizard-pane").forEach((pane) => {
      pane.hidden = Number(pane.getAttribute("data-wiz-pane")) !== wizardStep;
    });
    document.querySelectorAll(".wiz-dot").forEach((dot) => {
      dot.classList.toggle("active", Number(dot.getAttribute("data-wiz-dot")) === wizardStep);
    });
    if (wizardBackBtn) wizardBackBtn.hidden = wizardStep <= 1;
    if (wizardNextBtn) wizardNextBtn.hidden = wizardStep >= 3;
    if (wizardFinishBtn) wizardFinishBtn.hidden = wizardStep < 3;
    if (wizardStep === 3) loadPairingQr(true);
  }

  function openSetupWizard() {
    wizardStep = 1;
    if (setupWizardModal) setupWizardModal.hidden = false;
    renderWizardStep();
  }

  function closeSetupWizard() {
    if (setupWizardModal) setupWizardModal.hidden = true;
  }

  if (openWizardBtn) openWizardBtn.addEventListener("click", openSetupWizard);
  if (runSelfTestBtn) {
    runSelfTestBtn.addEventListener("click", async () => {
      const origLabel = runSelfTestBtn.textContent;
      runSelfTestBtn.disabled = true;
      runSelfTestBtn.textContent = "Running Self-Test…";
      showSettingsBanner("Running offline sandbox self-test against eval_cases.json…", "ok");
      try {
        const res = await fetch("/api/dashboard/self-test", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
        });
        const data = await res.json();
        if (!res.ok) {
          throw new Error(data.detail || "Self-test request failed.");
        }
        const ok = Number(data.failed || 0) === 0;
        const msg =
          `Self-Test ${ok ? "PASSED" : "FAILED"}: ${data.passed}/${data.total} (${data.pass_rate_pct}%) | ` +
          `Avg ${Number(data.avg_latency_ms || 0).toFixed(1)} ms | ` +
          `Safety ${data.safety_lock_passed}/${data.safety_lock_total} | ` +
          `Guest ${data.guest_boundary_passed}/${data.guest_boundary_total} | ` +
          `Offline ${data.offline_fallback_passed}/${data.offline_fallback_total} — Saved to logs/jarvis_report_card.md`;
        showSettingsBanner(msg, ok ? "ok" : "error");
      } catch (err) {
        showSettingsBanner(`Self-Test error: ${err.message || err}`, "error");
      } finally {
        runSelfTestBtn.disabled = false;
        runSelfTestBtn.textContent = origLabel;
      }
    });
  }
  if (wizardSkipBtn) {
    wizardSkipBtn.addEventListener("click", async () => {
      closeSetupWizard();
      await saveSettingsPatch({ setup_completed: true }, "Setup wizard skipped. You can edit anytime in Settings.");
    });
  }
  if (wizardBackBtn) {
    wizardBackBtn.addEventListener("click", () => {
      if (wizardStep > 1) {
        wizardStep -= 1;
        renderWizardStep();
      }
    });
  }
  if (wizardNextBtn) {
    wizardNextBtn.addEventListener("click", () => {
      if (wizardStep < 3) {
        wizardStep += 1;
        renderWizardStep();
      }
    });
  }
  if (wizardFinishBtn) {
    wizardFinishBtn.addEventListener("click", async () => {
      const langs = [];
      if (wizLangEn && wizLangEn.checked) langs.push("en");
      if (wizLangMr && wizLangMr.checked) langs.push("mr");
      if (wizLangHi && wizLangHi.checked) langs.push("hi");
      const patch = {
        setup_completed: true,
        ai_brain_mode: wizardAiMode,
        preferred_languages: langs.length ? langs : ["en"],
        personality_mode: wizPersonality ? wizPersonality.value : "default",
      };
      const gk = wizGeminiKey ? wizGeminiKey.value.trim() : "";
      const sk = wizSarvamKey ? wizSarvamKey.value.trim() : "";
      if (gk) patch.gemini_api_key = gk;
      if (sk) patch.sarvam_api_key = sk;
      await saveSettingsPatch(patch, "Setup complete! JARVIS is ready.");
      closeSetupWizard();
      switchDashboardTab("settings");
    });
  }

  if (tabOverview) {
    tabOverview.addEventListener("click", () => switchDashboardTab("overview"));
  }

  if (tabHealthSpeed) {
    tabHealthSpeed.addEventListener("click", () => {
      switchDashboardTab("health-speed");
      loadFlightRecorder();
    });
  }

  function renderMcpPlugins(servers) {
    if (!mcpPluginsList) return;
    if (!servers || servers.length === 0) {
      mcpPluginsList.innerHTML = '<p class="empty-state">No plug-ins configured in mcp_servers.json yet.</p>';
      if (mcpPluginsSummary) mcpPluginsSummary.textContent = "0 enabled";
      return;
    }
    const enabledCount = servers.filter((s) => s.enabled).length;
    if (mcpPluginsSummary) mcpPluginsSummary.textContent = `${enabledCount}/${servers.length} enabled`;
    mcpPluginsList.innerHTML = servers
      .map((s) => {
        const dotClass = s.connected
          ? "online"
          : s.status === "error"
          ? "error"
          : s.enabled
          ? "standby"
          : "";
        const statusLabel = s.connected
          ? `Connected (${s.tool_count || 0} tools)`
          : s.status === "error"
          ? `Offline: ${escapeHtml(s.error || "connection failed")}`
          : s.enabled
          ? "Enabled (loads on first use)"
          : "Disabled";
        const tokenHint =
          s.token_secret && !s.token_configured
            ? ` • Missing ${escapeHtml(s.token_secret)}`
            : s.token_secret
            ? ` • ${escapeHtml(s.token_secret)} set`
            : "";
        return `
        <div class="mcp-plugin-row" data-mcp-server="${escapeHtml(s.name)}">
          <div class="mcp-plugin-head">
            <div class="device-left">
              <span class="dot ${dotClass}" title="${statusLabel}"></span>
              <div>
                <div class="device-name">${escapeHtml(s.name)}</div>
                <div class="device-sub">${escapeHtml(s.transport)} • ${escapeHtml(s.scope)}${tokenHint}</div>
                <div class="device-sub">${statusLabel}</div>
              </div>
            </div>
            <span class="tool-chip">${s.safe_count || 0} safe · ${s.confirm_count || 0} confirm</span>
          </div>
          ${s.description ? `<div class="device-sub">${escapeHtml(s.description)}</div>` : ""}
          <div class="mcp-plugin-controls">
            <label class="mcp-inline-toggle">
              <span>On / Off</span>
              <input type="checkbox" class="ui-switch" data-mcp-toggle="enabled" data-server="${escapeHtml(s.name)}" ${s.enabled ? "checked" : ""} />
            </label>
            <label class="mcp-inline-toggle">
              <span>Read-Only Lock</span>
              <input type="checkbox" class="ui-switch" data-mcp-toggle="read_only_lock" data-server="${escapeHtml(s.name)}" ${s.read_only_lock ? "checked" : ""} />
            </label>
          </div>
        </div>`;
      })
      .join("");

    mcpPluginsList.querySelectorAll('input[data-mcp-toggle]').forEach((input) => {
      input.addEventListener("change", async () => {
        const serverName = input.getAttribute("data-server");
        const field = input.getAttribute("data-mcp-toggle");
        if (!serverName || !field) return;
        input.disabled = true;
        try {
          const resp = await fetch(`/api/dashboard/mcp/servers/${encodeURIComponent(serverName)}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ [field]: Boolean(input.checked) }),
          });
          if (!resp.ok) {
            input.checked = !input.checked;
            showSettingsBanner(`Could not update plug-in "${serverName}".`, "error");
            return;
          }
          const data = await resp.json();
          if (data.servers) renderMcpPlugins(data.servers);
          showSettingsBanner(
            `Updated "${serverName}" (${field === "enabled" ? (input.checked ? "enabled" : "disabled") : (input.checked ? "read-only locked" : "write actions unlocked with confirmation")}).`,
            "success"
          );
        } catch (err) {
          input.checked = !input.checked;
          showSettingsBanner(`Plug-in update error: ${err}`, "error");
        } finally {
          input.disabled = false;
        }
      });
    });
  }

  async function loadMcpPlugins() {
    if (!mcpPluginsList) return;
    try {
      const resp = await fetch("/api/dashboard/mcp/servers");
      if (!resp.ok) return;
      const data = await resp.json();
      renderMcpPlugins(data.servers || []);
    } catch (err) {
      console.error("Failed to load MCP plug-ins:", err);
    }
  }

  if (tabSettings) {
    tabSettings.addEventListener("click", () => {
      switchDashboardTab("settings");
      loadAppSettings();
      loadMcpPlugins();
      loadPairingQr(true);
    });
  }

  if (hsRefreshBtn) {
    hsRefreshBtn.addEventListener("click", () => loadFlightRecorder());
  }

  // --- JARVIS CORE Holographic HUD Controller (2 iOS Pill Tabs + Wireframe Face + Waveform) ---
  const tabJarvisMain = document.getElementById("tabJarvisMain");
  const settingsTabPanel = document.getElementById("settingsTabPanel");
  const jarvisErrorBanner = document.getElementById("jarvisErrorBanner");
  const jarvisErrorText = document.getElementById("jarvisErrorText");
  const jarvisErrorSettingsBtn = document.getElementById("jarvisErrorSettingsBtn");
  const jarvisOrbBtn = document.getElementById("jarvisOrbBtn");
  const jarvisOrbCanvas = document.getElementById("jarvisOrbCanvas");
  const jarvisWaveformCanvas = document.getElementById("jarvisWaveformCanvas");
  const hudParticlesCanvas = document.getElementById("hudParticlesCanvas");
  const orbStatusLabel = document.getElementById("orbStatusLabel");
  const cameraAttachBtn = document.getElementById("cameraAttachBtn");
  const cameraFileInput = document.getElementById("cameraFileInput");
  const attachmentPreview = document.getElementById("attachmentPreview");
  const attachmentThumb = document.getElementById("attachmentThumb");
  const attachmentName = document.getElementById("attachmentName");
  const attachmentRemoveBtn = document.getElementById("attachmentRemoveBtn");
  const micOrSendBtn = document.getElementById("micOrSendBtn");
  const micIconSvg = document.getElementById("micIconSvg");
  const sendIconSvg = document.getElementById("sendIconSvg");

  const tabGlider = document.getElementById("tabGlider");
  let lastShowSend = null;

  function moveTabGlider(showSettings) {
    if (!tabGlider) return;
    const activeBtn = showSettings ? tabSettings : tabJarvisMain;
    if (!activeBtn) return;
    tabGlider.style.width = `${activeBtn.offsetWidth}px`;
    tabGlider.style.transform = `translateX(${activeBtn.offsetLeft - 4}px)`;
    if (!prefersReducedMotion) {
      tabGlider.classList.remove("glider-stretching");
      void tabGlider.offsetWidth;
      tabGlider.classList.add("glider-stretching");
    }
  }

  function setHudTab(tab) {
    const showSettings = tab === "settings";
    if (overviewView) overviewView.hidden = showSettings;
    if (settingsTabPanel) settingsTabPanel.hidden = !showSettings;
    if (settingsView) settingsView.hidden = false;
    if (tabJarvisMain) {
      tabJarvisMain.classList.toggle("active", !showSettings);
      tabJarvisMain.setAttribute("aria-selected", String(!showSettings));
    }
    if (tabSettings) {
      tabSettings.classList.toggle("active", showSettings);
      tabSettings.setAttribute("aria-selected", String(showSettings));
    }
    moveTabGlider(showSettings);
    if (showSettings) {
      loadAppSettings();
      loadMcpPlugins();
      loadPairingQr(true);
    }
  }
  window.addEventListener("resize", () => {
    moveTabGlider(Boolean(tabSettings && tabSettings.classList.contains("active")));
  });
  setTimeout(() => moveTabGlider(false), 60);

  // Pointer-origin liquid ripple ring on all pill buttons (clipped inside pill bounds)
  document.addEventListener("pointerdown", (ev) => {
    if (prefersReducedMotion) return;
    const btn = ev.target && ev.target.closest ? ev.target.closest(".liquid-btn, .btn, .glass-style-pill, .icon-btn") : null;
    if (!btn) return;
    const rect = btn.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const ripple = document.createElement("span");
    ripple.className = "liquid-ripple";
    const size = Math.max(rect.width, rect.height);
    ripple.style.width = `${size}px`;
    ripple.style.height = `${size}px`;
    ripple.style.left = `${ev.clientX - rect.left}px`;
    ripple.style.top = `${ev.clientY - rect.top}px`;
    btn.appendChild(ripple);
    setTimeout(() => ripple.remove(), 560);
    // Re-trigger guaranteed quick-tap liquid squish & overshoot bounce
    btn.classList.remove("tap-bounce");
    void btn.offsetWidth;
    btn.classList.add("tap-bounce");
    setTimeout(() => btn.classList.remove("tap-bounce"), 400);
    if (btn.id === "cameraAttachBtn") {
      btn.classList.remove("shutter-pop");
      void btn.offsetWidth;
      btn.classList.add("shutter-pop");
    }
  }, { passive: true });

  if (tabJarvisMain) tabJarvisMain.addEventListener("click", () => setHudTab("jarvis"));
  if (tabSettings) tabSettings.addEventListener("click", () => setHudTab("settings"));
  if (tabOverview) tabOverview.addEventListener("click", () => setHudTab("jarvis"));
  if (tabHealthSpeed) tabHealthSpeed.addEventListener("click", () => {
    if (healthSpeedView) healthSpeedView.hidden = false;
    loadFlightRecorder();
  });
  if (jarvisErrorSettingsBtn) jarvisErrorSettingsBtn.addEventListener("click", () => setHudTab("settings"));
  if (stateBadge) stateBadge.addEventListener("click", () => setHudTab("settings"));

  window.__jarvisShowError = (msg) => {
    if (!jarvisErrorBanner || !jarvisErrorText) return;
    jarvisErrorText.textContent = msg;
    jarvisErrorBanner.hidden = false;
  };
  window.__jarvisHideError = () => {
    if (jarvisErrorBanner) jarvisErrorBanner.hidden = true;
  };

  function syncMicOrSendIcon() {
    const hasText = Boolean(commandInput && commandInput.value.trim().length > 0);
    const hasImg = Boolean(window.__jarvisAttachedImage);
    const showSend = hasText || hasImg;
    if (lastShowSend !== null && lastShowSend !== showSend && micOrSendBtn && !prefersReducedMotion) {
      micOrSendBtn.classList.remove("morph-flip");
      void micOrSendBtn.offsetWidth;
      micOrSendBtn.classList.add("morph-flip");
    }
    lastShowSend = showSend;
    if (micIconSvg) {
      micIconSvg.hidden = showSend;
      micIconSvg.style.display = showSend ? "none" : "block";
      if (showSend) micIconSvg.setAttribute("hidden", "");
      else micIconSvg.removeAttribute("hidden");
    }
    if (sendIconSvg) {
      sendIconSvg.hidden = !showSend;
      sendIconSvg.style.display = showSend ? "block" : "none";
      if (showSend) sendIconSvg.removeAttribute("hidden");
      else sendIconSvg.setAttribute("hidden", "");
    }
  }
  if (commandInput) commandInput.addEventListener("input", syncMicOrSendIcon);

  window.__jarvisAttachedImage = null;
  window.__jarvisClearAttachment = () => {
    window.__jarvisAttachedImage = null;
    if (attachmentPreview) attachmentPreview.hidden = true;
    if (cameraFileInput) cameraFileInput.value = "";
    syncMicOrSendIcon();
  };

  if (cameraAttachBtn && cameraFileInput) {
    cameraAttachBtn.addEventListener("click", () => cameraFileInput.click());
    cameraFileInput.addEventListener("change", () => {
      const file = cameraFileInput.files && cameraFileInput.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        const dataUrl = String(reader.result || "");
        const commaIdx = dataUrl.indexOf(",");
        const base64 = commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl;
        window.__jarvisAttachedImage = { name: file.name, base64, dataUrl };
        if (attachmentThumb) attachmentThumb.src = dataUrl;
        if (attachmentName) attachmentName.textContent = file.name || "Photo attached";
        if (attachmentPreview) attachmentPreview.hidden = false;
        syncMicOrSendIcon();
        if (commandInput) commandInput.focus();
      };
      reader.readAsDataURL(file);
    });
  }
  if (attachmentRemoveBtn) attachmentRemoveBtn.addEventListener("click", () => window.__jarvisClearAttachment());

  window.__jarvisSendVision = (base64, promptText) => new Promise((resolve, reject) => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws/vision`);
    const timer = setTimeout(() => { try { ws.close(); } catch (_) {} reject(new Error("Vision request timed out.")); }, 30000);
    ws.onopen = () => ws.send(JSON.stringify({ image_base64: base64, question: promptText, prompt: promptText }));
    ws.onmessage = (ev) => {
      clearTimeout(timer);
      try {
        const obj = JSON.parse(ev.data);
        if (obj.type === "error") reject(new Error(obj.error || "Vision error"));
        else resolve(obj.text || obj.reply || obj.description || String(ev.data));
      } catch (err) { reject(err); }
      finally { try { ws.close(1000, "Done"); } catch (_) {} }
    };
    ws.onerror = () => { clearTimeout(timer); reject(new Error("Vision WebSocket unavailable.")); };
  });

  // Gentle floating obsidian-cyan particles
  // --- Dynamic Wallpaper Multi-Color Stack (ZERO hardcoded blue/cyan/navy) ---
  const PEARL_OPAL_STACK = {
    source: "pearl_opal",
    primary: "#E6DDD4",
    secondary: "#D9C4C8",
    tertiary: "#F5EFE6",
    rim_warm: "#FFF9F0",
    rim_cool: "#CFC8D8",
    deep_base: "#17151A",
    glass_tint: "rgba(24, 21, 28, 0.22)",
    text_primary: "#FAF7F4",
    text_muted: "#C4BCC4",
    state_online: "#9BE2B6",
    state_thinking: "#E8CFA4",
    state_warn: "#E5989B",
  };

  function hexToRgbTuple(hex) {
    const clean = String(hex || "").replace("#", "");
    if (clean.length !== 6) return [230, 221, 212];
    return [
      parseInt(clean.slice(0, 2), 16) || 0,
      parseInt(clean.slice(2, 4), 16) || 0,
      parseInt(clean.slice(4, 6), 16) || 0,
    ];
  }
  function rgbStr(tuple, alpha) {
    return `rgba(${tuple[0]},${tuple[1]},${tuple[2]},${Number(alpha).toFixed(2)})`;
  }
  function lerpRgb(a, b, t) {
    const k = Math.max(0, Math.min(1, t));
    return [
      Math.round(a[0] + (b[0] - a[0]) * k),
      Math.round(a[1] + (b[1] - a[1]) * k),
      Math.round(a[2] + (b[2] - a[2]) * k),
    ];
  }

  let activeColorStack = { ...PEARL_OPAL_STACK };
  let wallpaperDataCache = null;
  let colorMode = "wallpaper";
  try {
    const savedMode = localStorage.getItem("jarvis_color_mode");
    if (savedMode === "wallpaper" || savedMode === "pure_glass") colorMode = savedMode;
  } catch (_) {}

  const wallpaperBackdrop = document.getElementById("wallpaperBackdrop");
  const colorModeSelector = document.getElementById("colorModeSelector");

  function applyColorStack(stack) {
    activeColorStack = stack || { ...PEARL_OPAL_STACK };
    const root = document.documentElement.style;
    root.setProperty("--wp-primary", activeColorStack.primary);
    root.setProperty("--wp-secondary", activeColorStack.secondary);
    root.setProperty("--wp-tertiary", activeColorStack.tertiary);
    root.setProperty("--wp-rim-warm", activeColorStack.rim_warm);
    root.setProperty("--wp-rim-cool", activeColorStack.rim_cool);
    root.setProperty("--wp-deep-base", activeColorStack.deep_base);
    root.setProperty("--wp-glass-tint", activeColorStack.glass_tint || "rgba(24,21,28,0.22)");
    root.setProperty("--wp-text-primary", activeColorStack.text_primary || "#FAF7F4");
    root.setProperty("--wp-text-muted", activeColorStack.text_muted || "#C4BCC4");
    root.setProperty("--state-online", activeColorStack.state_online || "#9BE2B6");
    root.setProperty("--state-thinking", activeColorStack.state_thinking || "#E8CFA4");
    root.setProperty("--state-warn", activeColorStack.state_warn || "#E5989B");
    if (wallpaperBackdrop) {
      if (colorMode === "wallpaper" && wallpaperDataCache && wallpaperDataCache.preview_data_url) {
        wallpaperBackdrop.style.backgroundImage = `url(${wallpaperDataCache.preview_data_url})`;
        wallpaperBackdrop.classList.add("has-wallpaper");
      } else {
        wallpaperBackdrop.classList.remove("has-wallpaper");
      }
    }
  }

  function syncColorModeUi() {
    document.body.setAttribute("data-color-mode", colorMode);
    if (colorModeSelector) {
      colorModeSelector.querySelectorAll(".color-mode-pill").forEach((btn) => {
        const active = btn.getAttribute("data-color-option") === colorMode;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", String(active));
      });
    }
    if (colorMode === "pure_glass") applyColorStack(PEARL_OPAL_STACK);
    else applyColorStack(wallpaperDataCache || PEARL_OPAL_STACK);
  }

  if (colorModeSelector) {
    colorModeSelector.querySelectorAll(".color-mode-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        const opt = btn.getAttribute("data-color-option");
        if (opt === "wallpaper" || opt === "pure_glass") {
          colorMode = opt;
          try { localStorage.setItem("jarvis_color_mode", colorMode); } catch (_) {}
          syncColorModeUi();
        }
      });
    });
  }
  syncColorModeUi();

  // Fetch local Windows wallpaper theme (localhost only; gracefully falls back to pearl-opal)
  fetch("/local/wallpaper-theme")
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (data && data.primary) {
        wallpaperDataCache = data;
        if (colorMode === "wallpaper") syncColorModeUi();
      }
    })
    .catch(() => {});

  // Subtle floating multi-tone particles backdrop (uses live color stack)
  if (hudParticlesCanvas && hudParticlesCanvas.getContext) {
    const pctx = hudParticlesCanvas.getContext("2d");
    const resizeParticles = () => {
      hudParticlesCanvas.width = window.innerWidth;
      hudParticlesCanvas.height = window.innerHeight;
    };
    resizeParticles();
    window.addEventListener("resize", resizeParticles);
    const dots = Array.from({ length: 34 }, (_, i) => ({
      x: Math.random() * window.innerWidth,
      y: Math.random() * window.innerHeight,
      r: 0.7 + Math.random() * 1.4,
      vx: (Math.random() - 0.5) * 0.2,
      vy: -0.06 - Math.random() * 0.2,
      a: 0.14 + Math.random() * 0.28,
      role: i % 3,
    }));
    const drawParticles = () => {
      pctx.clearRect(0, 0, hudParticlesCanvas.width, hudParticlesCanvas.height);
      const is3d = document.body.getAttribute("data-effects-3d") !== "off";
      const roles = [
        hexToRgbTuple(activeColorStack.primary),
        hexToRgbTuple(activeColorStack.secondary),
        hexToRgbTuple(activeColorStack.tertiary),
      ];
      for (const d of dots) {
        if (is3d) {
          d.x += d.vx; d.y += d.vy;
          if (d.y < -10) { d.y = hudParticlesCanvas.height + 10; d.x = Math.random() * hudParticlesCanvas.width; }
          if (d.x < -10) d.x = hudParticlesCanvas.width + 10;
          if (d.x > hudParticlesCanvas.width + 10) d.x = -10;
        }
        pctx.beginPath();
        pctx.fillStyle = rgbStr(roles[d.role], d.a);
        pctx.arc(d.x, d.y, d.r, 0, Math.PI * 2);
        pctx.fill();
      }
      requestAnimationFrame(drawParticles);
    };
    requestAnimationFrame(drawParticles);
  }

  // State-driven orb helpers (preserves existing hands-free / wake-word hooks)
  let orbOverride = null;
  let orbOverrideCustom = null;
  let orbPhase = 0;
  let lastOrbMode = "idle";

  function computeEffectiveOrbState() {
    if (orbOverride) return orbOverride;
    if (approvalSection && !approvalSection.hidden) return "approval";
    const s = (stateBadge ? stateBadge.textContent : "").toLowerCase();
    if (s.includes("listen")) return "listening";
    if (s.includes("think")) return "thinking";
    if (s.includes("speak")) return "speaking";
    if (s.includes("offline") || s.includes("not connected")) return "offline";
    return "idle";
  }

  function updateOrbStatusText(mode, custom) {
    if (!orbStatusLabel) return;
    if (custom) { orbStatusLabel.textContent = custom; return; }
    orbStatusLabel.textContent =
      mode === "listening" ? "LISTENING..." :
      mode === "thinking" ? "THINKING..." :
      mode === "speaking" ? "SPEAKING..." :
      mode === "approval" ? "APPROVAL REQUIRED" :
      mode === "offline" ? "NOT CONNECTED" :
      "STANDBY / AWAITING INPUT";
  }

  window.__jarvisSetOrbOverride = (mode, label) => {
    orbOverride = mode || null;
    orbOverrideCustom = label || null;
    const eff = computeEffectiveOrbState();
    lastOrbMode = eff;
    if (jarvisOrbBtn) jarvisOrbBtn.setAttribute("data-orb-state", eff);
    updateOrbStatusText(eff, orbOverrideCustom);
  };

  // --- Liquid Glass Style + 3D Effects Persistence & Parallax Controller ---
  const prefersReducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let glassStyle = "balanced";
  let effects3dEnabled = !prefersReducedMotion;
  try {
    const savedGlass = localStorage.getItem("jarvis_glass_style");
    if (savedGlass === "clear" || savedGlass === "balanced" || savedGlass === "frosted") glassStyle = savedGlass;
    const saved3d = localStorage.getItem("jarvis_effects_3d");
    if (saved3d === "off" || saved3d === "false") effects3dEnabled = false;
    else if (saved3d === "on" || saved3d === "true") effects3dEnabled = !prefersReducedMotion;
  } catch (_) {}

  const glassStyleSelector = document.getElementById("glassStyleSelector");
  const effects3dToggle = document.getElementById("effects3dToggle");

  function applyGlassAnd3d() {
    document.body.setAttribute("data-glass-style", glassStyle);
    document.body.setAttribute("data-effects-3d", (effects3dEnabled && !prefersReducedMotion) ? "on" : "off");
    if (glassStyleSelector) {
      glassStyleSelector.querySelectorAll(".glass-style-pill").forEach((btn) => {
        const active = btn.getAttribute("data-glass-option") === glassStyle;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", String(active));
      });
    }
    if (effects3dToggle) effects3dToggle.checked = effects3dEnabled;
  }
  applyGlassAnd3d();

  if (glassStyleSelector) {
    glassStyleSelector.querySelectorAll(".glass-style-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        const opt = btn.getAttribute("data-glass-option");
        if (opt === "clear" || opt === "balanced" || opt === "frosted") {
          glassStyle = opt;
          try { localStorage.setItem("jarvis_glass_style", glassStyle); } catch (_) {}
          applyGlassAnd3d();
        }
      });
    });
  }
  if (effects3dToggle) {
    effects3dToggle.addEventListener("change", () => {
      effects3dEnabled = Boolean(effects3dToggle.checked);
      try { localStorage.setItem("jarvis_effects_3d", effects3dEnabled ? "on" : "off"); } catch (_) {}
      applyGlassAnd3d();
      if (!effects3dEnabled) {
        document.querySelectorAll(".tilt-3d").forEach((el) => {
          el.style.transform = "";
          el.style.setProperty("--glare-opacity", "0");
        });
        document.querySelectorAll(".ambient-orb").forEach((orb) => { orb.style.transform = ""; });
        if (wallpaperBackdrop) wallpaperBackdrop.style.transform = "";
      }
    });
  }

  document.querySelectorAll(".settings-tab-panel .card").forEach((card) => {
    card.classList.add("tilt-3d");
  });

  // Smooth damped pointer & optional DeviceOrientation gyro state for 3D Face + Parallax
  let targetPointerX = 0;
  let targetPointerY = 0;
  let pointerX = 0;
  let pointerY = 0;

  window.addEventListener("pointermove", (ev) => {
    if (!effects3dEnabled || prefersReducedMotion) return;
    targetPointerX = (ev.clientX / Math.max(window.innerWidth, 1)) * 2 - 1;
    targetPointerY = (ev.clientY / Math.max(window.innerHeight, 1)) * 2 - 1;
    document.querySelectorAll(".ambient-orb").forEach((orb) => {
      const depth = Number(orb.getAttribute("data-parallax-depth") || 16);
      orb.style.transform = `translate3d(${(-targetPointerX * depth).toFixed(1)}px, ${(-targetPointerY * depth).toFixed(1)}px, 0)`;
    });
    if (wallpaperBackdrop) {
      wallpaperBackdrop.style.transform = `translate3d(${(-targetPointerX * 10).toFixed(1)}px, ${(-targetPointerY * 8).toFixed(1)}px, 0) scale(1.04)`;
    }
  }, { passive: true });

  if ("DeviceOrientationEvent" in window) {
    window.addEventListener("deviceorientation", (ev) => {
      if (!effects3dEnabled || prefersReducedMotion) return;
      if (typeof ev.gamma === "number" && typeof ev.beta === "number") {
        targetPointerX = Math.max(-1, Math.min(1, ev.gamma / 30));
        targetPointerY = Math.max(-1, Math.min(1, (ev.beta - 35) / 30));
      }
    }, { passive: true });
  }

  document.querySelectorAll(".tilt-3d").forEach((el) => {
    el.addEventListener("pointermove", (ev) => {
      if (!effects3dEnabled || prefersReducedMotion) return;
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const px = (ev.clientX - rect.left) / rect.width;
      const py = (ev.clientY - rect.top) / rect.height;
      const rx = (0.5 - py) * 11;
      const ry = (px - 0.5) * 12;
      el.style.transform = `perspective(1000px) rotateX(${rx.toFixed(2)}deg) rotateY(${ry.toFixed(2)}deg)`;
      el.style.setProperty("--glare-x", `${(px * 100).toFixed(1)}%`);
      el.style.setProperty("--glare-y", `${(py * 100).toFixed(1)}%`);
      el.style.setProperty("--glare-opacity", "1");
    });
    el.addEventListener("pointerleave", () => {
      el.style.transform = "";
      el.style.setProperty("--glare-opacity", "0");
    });
  });

  // --- TRUE 3D Sculpted Wireframe + Translucent Multi-Tone Glass Face Mesh (Offline Canvas) ---
  if (jarvisOrbCanvas && jarvisOrbCanvas.getContext) {
    const ctx = jarvisOrbCanvas.getContext("2d");
    const wctx = jarvisWaveformCanvas && jarvisWaveformCanvas.getContext ? jarvisWaveformCanvas.getContext("2d") : null;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const logicalSize = 256;
    jarvisOrbCanvas.width = logicalSize * dpr;
    jarvisOrbCanvas.height = logicalSize * dpr;
    ctx.scale(dpr, dpr);

    // Build procedural 3D sculpted head surface grid (rows x cols) with facial topology
    const ROWS = 13;
    const COLS = 13;
    function sculptedPoint(u, v, mouthOpen, eyeBlink) {
      // u: -1..1 (left to right), v: -1..1 (top forehead to chin)
      const lat = v * (Math.PI * 0.48);
      const lon = u * (Math.PI * 0.46);
      const baseRx = 48;
      const baseRy = 66;
      const baseRz = 44;

      let x = Math.sin(lon) * Math.cos(lat * 0.85) * baseRx;
      let y = Math.sin(lat) * baseRy;
      let z = Math.cos(lon) * Math.cos(lat * 0.85) * baseRz;

      // Sculpted jawline taper on lower half
      if (v > 0.15) {
        const taper = 1 - Math.pow((v - 0.15) / 0.85, 1.35) * 0.46;
        x *= taper;
        z *= (0.96 - (v - 0.15) * 0.18);
      }
      // Forehead volume & brow ridge
      if (v < -0.18 && v > -0.52) {
        z += Math.exp(-Math.pow((v + 0.30) / 0.11, 2)) * Math.exp(-Math.pow(u / 0.72, 2)) * 6.5;
      }
      // Recessed eye sockets around v = -0.12, u = +/-0.36
      const eyeL = Math.exp(-Math.pow((u + 0.35) / 0.16, 2) - Math.pow((v + 0.12) / 0.10, 2));
      const eyeR = Math.exp(-Math.pow((u - 0.35) / 0.16, 2) - Math.pow((v + 0.12) / 0.10, 2));
      z -= (eyeL + eyeR) * 8.5;

      // Sculpted nose bridge & tip
      const noseBridge = Math.exp(-Math.pow(u / 0.12, 2)) * Math.exp(-Math.pow((v - 0.08) / 0.24, 2));
      const noseTip = Math.exp(-Math.pow(u / 0.10, 2) - Math.pow((v - 0.24) / 0.09, 2));
      z += noseBridge * 8.0 + noseTip * 11.5;

      // Cheekbones
      const cheekL = Math.exp(-Math.pow((u + 0.42) / 0.20, 2) - Math.pow((v - 0.14) / 0.14, 2));
      const cheekR = Math.exp(-Math.pow((u - 0.42) / 0.20, 2) - Math.pow((v - 0.14) / 0.14, 2));
      z += (cheekL + cheekR) * 5.8;

      // Articulated chin & jaw drop with speaking amplitude
      if (v > 0.46) {
        y += mouthOpen * 8.5 * Math.min(1, (v - 0.46) / 0.35);
      }
      // Lip furrow / slight parting
      const mouthMask = Math.exp(-Math.pow(u / 0.28, 2) - Math.pow((v - 0.46) / 0.06, 2));
      z -= mouthMask * (2.5 + mouthOpen * 3.5);

      return { x, y, z, u, v };
    }

    function project3D(x, y, z, rotX, rotY, rotZ, fov, cx, cy) {
      const cz = Math.cos(rotZ), sz = Math.sin(rotZ);
      const x0 = x * cz - y * sz;
      const y0 = x * sz + y * cz;
      const cy1 = Math.cos(rotY), sy1 = Math.sin(rotY);
      const x1 = x0 * cy1 + z * sy1;
      const z1 = -x0 * sy1 + z * cy1;
      const cx1 = Math.cos(rotX), sx1 = Math.sin(rotX);
      const y2 = y0 * cx1 - z1 * sx1;
      const z2 = y0 * sx1 + z1 * cx1;
      const scale = fov / Math.max(fov - z2, 60);
      return { x: cx + x1 * scale, y: cy + y2 * scale, z: z2, scale };
    }

    // Subtle multi-tone neural sparks orbiting temples when THINKING
    const sparks = Array.from({ length: 14 }, (_, i) => ({
      angle: (i / 14) * Math.PI * 2,
      radius: 74 + (i % 3) * 14,
      yOff: ((i * 19) % 70) - 35,
      role: i % 3,
      speed: 0.4 + (i % 3) * 0.22,
    }));

    const renderCore = () => {
      const mode = computeEffectiveOrbState();
      if (jarvisOrbBtn) jarvisOrbBtn.setAttribute("data-orb-state", mode);
      const is3d = effects3dEnabled && !prefersReducedMotion;

      const cPrimary = hexToRgbTuple(activeColorStack.primary);
      const cSecondary = hexToRgbTuple(activeColorStack.secondary);
      const cTertiary = hexToRgbTuple(activeColorStack.tertiary);
      const cRimWarm = hexToRgbTuple(activeColorStack.rim_warm);
      const cWarn = hexToRgbTuple(activeColorStack.state_warn);
      const cThink = hexToRgbTuple(activeColorStack.state_thinking);

      const speed =
        mode === "listening" ? 0.068 :
        mode === "thinking" ? 0.092 :
        mode === "speaking" ? 0.088 :
        mode === "approval" ? 0.05 :
        mode === "offline" ? 0.01 : 0.025;
      if (is3d) orbPhase += speed;

      const damp = 0.08;
      pointerX += ((is3d ? targetPointerX : 0) - pointerX) * damp;
      pointerY += ((is3d ? targetPointerY : 0) - pointerY) * damp;

      // Damped real 3D head tracking (yaw / pitch / gentle roll)
      const yaw = pointerX * 0.48 + (is3d ? Math.sin(orbPhase * 0.42) * 0.09 : 0);
      const pitch = -pointerY * 0.34 + (is3d ? Math.cos(orbPhase * 0.36) * 0.05 : 0);
      const roll = pointerX * 0.08;
      const mouthOpen = mode === "speaking" ? (0.35 + Math.abs(Math.sin(orbPhase * 3.1)) * 0.65) : (mode === "listening" ? 0.14 : 0.03);
      const blinkWave = Math.sin(orbPhase * 0.55);
      const eyeBlink = blinkWave > 0.96 ? (blinkWave - 0.96) / 0.04 : 0;
      const speakScale = 1 + (mode === "speaking" ? mouthOpen * 0.04 : (mode === "listening" ? 0.025 : 0));

      const cx = logicalSize / 2;
      const cy = logicalSize / 2;
      ctx.clearRect(0, 0, logicalSize, logicalSize);

      // Multi-tone depth halo behind sculpted glass face (NO hardcoded blue)
      const halo1 = ctx.createRadialGradient(cx - 18, cy - 22, 8, cx, cy, 118 * speakScale);
      halo1.addColorStop(0, rgbStr(mode === "offline" ? cWarn : cPrimary, mode === "listening" ? 0.28 : 0.18));
      halo1.addColorStop(0.55, rgbStr(cSecondary, 0.08));
      halo1.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = halo1;
      ctx.beginPath();
      ctx.arc(cx, cy, 118 * speakScale, 0, Math.PI * 2);
      ctx.fill();

      // Subtle tilted halo ring around the sculpted head (multi-stop gradient)
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(roll * 0.6 + (is3d ? orbPhase * 0.08 : 0));
      const ringGrad = ctx.createLinearGradient(-96, -96, 96, 96);
      ringGrad.addColorStop(0, rgbStr(cRimWarm, 0.44));
      ringGrad.addColorStop(0.35, rgbStr(cPrimary, 0.42));
      ringGrad.addColorStop(0.7, rgbStr(cSecondary, 0.36));
      ringGrad.addColorStop(1, rgbStr(cTertiary, 0.42));
      ctx.strokeStyle = ringGrad;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.ellipse(0, 0, 96 * speakScale, 102 * speakScale, 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();

      // Generate & project 3D sculpted face grid
      const grid = [];
      for (let r = 0; r < ROWS; r++) {
        const v = (r / (ROWS - 1)) * 2 - 1;
        const row = [];
        for (let c = 0; c < COLS; c++) {
          const u = (c / (COLS - 1)) * 2 - 1;
          const pt = sculptedPoint(u, v, mouthOpen, eyeBlink);
          const pr = project3D(pt.x * speakScale, pt.y * speakScale, pt.z * speakScale, pitch, yaw, roll, 290, cx, cy);
          row.push({ ...pr, u, v });
        }
        grid.push(row);
      }

      // Draw translucent depth-sorted glass facets (soft multi-tone shading)
      const quads = [];
      for (let r = 0; r < ROWS - 1; r++) {
        for (let c = 0; c < COLS - 1; c++) {
          const a = grid[r][c], b = grid[r][c + 1], d = grid[r + 1][c + 1], e = grid[r + 1][c];
          const avgZ = (a.z + b.z + d.z + e.z) / 4;
          const avgV = (a.v + b.v + d.v + e.v) / 4;
          quads.push({ a, b, d, e, avgZ, avgV });
        }
      }
      quads.sort((q1, q2) => q1.avgZ - q2.avgZ);

      for (const q of quads) {
        const depthT = Math.max(0, Math.min(1, (q.avgZ + 38) / 86));
        let faceRgb;
        if (q.avgV < -0.15) faceRgb = lerpRgb(cPrimary, cRimWarm, depthT * 0.65);
        else if (q.avgV > 0.25) faceRgb = lerpRgb(cSecondary, cTertiary, depthT * 0.35);
        else faceRgb = lerpRgb(cSecondary, cPrimary, depthT * 0.72);
        if (mode === "offline") faceRgb = lerpRgb(cWarn, cSecondary, 0.35);
        if (mode === "approval") faceRgb = lerpRgb(cThink, cRimWarm, depthT * 0.45);

        ctx.fillStyle = rgbStr(faceRgb, 0.03 + depthT * 0.11);
        ctx.strokeStyle = rgbStr(faceRgb, 0.10 + depthT * 0.44);
        ctx.lineWidth = 0.7 + depthT * 0.45;
        ctx.beginPath();
        ctx.moveTo(q.a.x, q.a.y);
        ctx.lineTo(q.b.x, q.b.y);
        ctx.lineTo(q.d.x, q.d.y);
        ctx.lineTo(q.e.x, q.e.y);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      }

      // Luminous iris / pupil nodes inside recessed 3D eye sockets
      const eyeOpenScale = Math.max(0.12, 1 - eyeBlink);
      [-0.35, 0.35].forEach((eu) => {
        const ep = sculptedPoint(eu, -0.12, mouthOpen, eyeBlink);
        const pr = project3D(ep.x * speakScale, ep.y * speakScale, (ep.z + 2.5) * speakScale, pitch, yaw, roll, 290, cx, cy);
        const eyeCol = mode === "offline" ? cWarn : (mode === "approval" ? cThink : cRimWarm);
        ctx.save();
        ctx.shadowColor = rgbStr(cPrimary, 0.9);
        ctx.shadowBlur = mode === "listening" ? 18 : 11;
        ctx.fillStyle = rgbStr(eyeCol, 0.92);
        ctx.beginPath();
        ctx.ellipse(pr.x, pr.y, 7.5 * pr.scale, 3.2 * pr.scale * eyeOpenScale, roll, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      });

      // Articulated luminous mouth seam
      const mPts = [-0.26, -0.12, 0, 0.12, 0.26].map((mu) => {
        const mp = sculptedPoint(mu, 0.46, mouthOpen, eyeBlink);
        return project3D(mp.x * speakScale, (mp.y + mouthOpen * 3.5 * (1 - Math.abs(mu) * 2.5)) * speakScale, (mp.z + 2) * speakScale, pitch, yaw, roll, 290, cx, cy);
      });
      ctx.strokeStyle = rgbStr(mode === "speaking" ? cRimWarm : cTertiary, 0.88);
      ctx.lineWidth = 1.6 + mouthOpen * 1.4;
      ctx.lineCap = "round";
      ctx.beginPath();
      mPts.forEach((pt, idx) => (idx === 0 ? ctx.moveTo(pt.x, pt.y) : ctx.lineTo(pt.x, pt.y)));
      ctx.stroke();

      // Multi-tone neural sparks orbiting gently around temples (brighter on THINKING)
      if (is3d) {
        const sparkRoles = [cPrimary, cSecondary, cTertiary];
        for (const sp of sparks) {
          const a = sp.angle + orbPhase * sp.speed * (mode === "thinking" ? 1.4 : 0.4);
          const sx = Math.cos(a) * sp.radius;
          const sz = Math.sin(a) * sp.radius;
          const sy = sp.yOff + Math.sin(orbPhase + sp.angle) * 5;
          const pr = project3D(sx, sy, sz, pitch * 0.6, yaw * 0.6, 0, 300, cx, cy);
          const sa = (mode === "thinking" ? 0.82 : 0.34) * Math.max(0.15, (pr.z + 85) / 170);
          ctx.fillStyle = rgbStr(sparkRoles[sp.role], sa);
          ctx.beginPath();
          ctx.arc(pr.x, pr.y, Math.max(1, (mode === "thinking" ? 2.4 : 1.5) * pr.scale), 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // Multi-tone audio equalizer waveform underneath (blends Primary -> Secondary -> Tertiary)
      if (wctx) {
        const ww = jarvisWaveformCanvas.width;
        const wh = jarvisWaveformCanvas.height;
        wctx.clearRect(0, 0, ww, wh);
        const bars = 28;
        const gap = ww / bars;
        for (let i = 0; i < bars; i++) {
          const t = i / (bars - 1);
          const centerFade = 1 - Math.abs(t - 0.5) * 2;
          const wave = is3d ? Math.abs(Math.sin(orbPhase * 2.5 + i * 0.46)) : 0.24;
          const ampScale =
            mode === "speaking" ? 0.96 :
            mode === "listening" ? 0.85 :
            mode === "thinking" ? 0.56 : 0.22;
          const bh = Math.max(3, (4 + wave * 20 * ampScale) * (0.35 + centerFade * 0.65));
          const bx = i * gap + 2;
          const by = (wh - bh) / 2;
          const barRgb = t < 0.5 ? lerpRgb(cPrimary, cSecondary, t * 2) : lerpRgb(cSecondary, cTertiary, (t - 0.5) * 2);
          wctx.fillStyle = rgbStr(mode === "offline" ? cWarn : barRgb, 0.34 + centerFade * 0.60);
          wctx.fillRect(bx, by, gap - 4, bh);
        }
      }

      requestAnimationFrame(renderCore);
    };
    requestAnimationFrame(renderCore);
  }

  let activeRecognition = null;
  function toggleVoiceListen() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (activeRecognition) {
      try { activeRecognition.stop(); } catch (_) {}
      activeRecognition = null;
      window.__jarvisSetOrbOverride(null);
      return;
    }
    if (!SpeechRec) {
      if (commandInput) {
        commandInput.focus();
        commandInput.placeholder = "Voice unavailable here — type your command...";
      }
      return;
    }
    const rec = new SpeechRec();
    activeRecognition = rec;
    rec.continuous = false;
    rec.interimResults = true;
    rec.lang = "en-IN";
    window.__jarvisSetOrbOverride("listening", "LISTENING...");
    let finalTranscript = "";
    rec.onresult = (ev) => {
      let interim = "";
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const piece = ev.results[i][0].transcript;
        if (ev.results[i].isFinal) finalTranscript += piece;
        else interim += piece;
      }
      if (commandInput) commandInput.value = (finalTranscript + interim).trim();
      syncMicOrSendIcon();
    };
    rec.onerror = (ev) => {
      activeRecognition = null;
      window.__jarvisSetOrbOverride(null, ev.error ? `MIC: ${ev.error.toUpperCase()}` : undefined);
    };
    rec.onend = () => {
      activeRecognition = null;
      const text = (finalTranscript || (commandInput ? commandInput.value : "")).trim();
      window.__jarvisSetOrbOverride(null);
      if (text && commandForm) {
        if (commandInput) commandInput.value = text;
        syncMicOrSendIcon();
        commandForm.requestSubmit();
      }
    };
    try { rec.start(); } catch (_) { activeRecognition = null; window.__jarvisSetOrbOverride(null); }
  }

  if (jarvisOrbBtn) jarvisOrbBtn.addEventListener("click", toggleVoiceListen);
  if (micOrSendBtn) {
    micOrSendBtn.addEventListener("click", () => {
      const hasText = Boolean(commandInput && commandInput.value.trim().length > 0);
      const hasImg = Boolean(window.__jarvisAttachedImage);
      if (hasText || hasImg) {
        if (commandForm) commandForm.requestSubmit();
      } else {
        toggleVoiceListen();
      }
    });
  }

  const reconnectPcAgentBtn = document.getElementById("reconnectPcAgentBtn");
  const pcAgentReconnectHint = document.getElementById("pcAgentReconnectHint");
  if (reconnectPcAgentBtn) {
    reconnectPcAgentBtn.addEventListener("click", async () => {
      reconnectPcAgentBtn.disabled = true;
      if (pcAgentReconnectHint) {
        pcAgentReconnectHint.hidden = false;
        pcAgentReconnectHint.textContent = "Reconnecting local PC Agent…";
      }
      try {
        const resp = await fetch("/api/dashboard/pc-agent/reconnect", { method: "POST" });
        const data = await resp.json().catch(() => ({}));
        if (pcAgentReconnectHint) {
          pcAgentReconnectHint.hidden = false;
          pcAgentReconnectHint.textContent = data.message || "Reconnect requested.";
        }
        setTimeout(() => { loadSnapshot(); }, 1200);
      } catch (err) {
        if (pcAgentReconnectHint) {
          pcAgentReconnectHint.hidden = false;
          pcAgentReconnectHint.textContent = "Reconnect request failed. Check Brain server logs.";
        }
      } finally {
        reconnectPcAgentBtn.disabled = false;
      }
    });
  }

  // Compact header Mute/Unmute toggle (default Unmuted) + Web Speech API fallback + speaking animation
  let jarvisMuted = false;
  const muteToggleBtn = document.getElementById("muteToggleBtn");
  const speakerOnSvg = document.getElementById("speakerOnSvg");
  const speakerOffSvg = document.getElementById("speakerOffSvg");
  function syncMuteIcon() {
    if (speakerOnSvg) speakerOnSvg.hidden = jarvisMuted;
    if (speakerOffSvg) speakerOffSvg.hidden = !jarvisMuted;
    if (muteToggleBtn) {
      muteToggleBtn.setAttribute("aria-pressed", jarvisMuted ? "true" : "false");
      muteToggleBtn.title = jarvisMuted ? "Voice replies MUTED — click to Unmute" : "Voice replies ON — click to Mute";
      muteToggleBtn.style.opacity = jarvisMuted ? "0.55" : "1";
    }
  }
  if (muteToggleBtn) {
    muteToggleBtn.addEventListener("click", () => {
      jarvisMuted = !jarvisMuted;
      syncMuteIcon();
      if (jarvisMuted && "speechSynthesis" in window) {
        try { window.speechSynthesis.cancel(); } catch (_) {}
      }
      fetch("/api/dashboard/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ quiet_mode: jarvisMuted }),
      }).catch(() => {});
    });
    syncMuteIcon();
  }
  window.__jarvisSpeakReply = (text, lang) => {
    const clean = String(text || "").trim();
    if (!clean || jarvisMuted) return;
    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
        const utter = new SpeechSynthesisUtterance(clean);
        const l = String(lang || "").toLowerCase();
        utter.lang = l === "mr" ? "mr-IN" : (l === "hi" ? "hi-IN" : "en-IN");
        utter.onstart = () => {
          handsFreeSpeaking = true;
          if (window.__jarvisSetOrbOverride) window.__jarvisSetOrbOverride("speaking", "SPEAKING...");
        };
        const _afterSpeak = () => {
          setTimeout(() => {
            handsFreeSpeaking = false;
            if (window.__jarvisSetOrbOverride) window.__jarvisSetOrbOverride(null);
          }, 500);
        };
        utter.onend = _afterSpeak;
        utter.onerror = _afterSpeak;
        window.speechSynthesis.speak(utter);
      } catch (_) {}
    }
  };

  syncMicOrSendIcon();
  loadSnapshot();
  loadPairingQr(false);
  connectWebSocket();
})();
