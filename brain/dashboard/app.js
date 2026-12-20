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
  const langEnCheck = document.getElementById("langEnCheck");
  const langMrCheck = document.getElementById("langMrCheck");
  const langHiCheck = document.getElementById("langHiCheck");
  const settingsPersonalitySelect = document.getElementById("settingsPersonalitySelect");
  const launchAtStartupToggle = document.getElementById("launchAtStartupToggle");
  const storeInteractionsToggle = document.getElementById("storeInteractionsToggle");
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
  const brainNoticeBanner = document.getElementById("brainNoticeBanner");
  const brainNoticeText = document.getElementById("brainNoticeText");
  const settingsPathsSummary = document.getElementById("settingsPathsSummary");
  const saveSettingsBtn = document.getElementById("saveSettingsBtn");
  const openWizardBtn = document.getElementById("openWizardBtn");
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
    stateBadge.textContent = s;
    const lowered = s.toLowerCase();
    stateDot.className = "logo-dot";
    stateBadge.className = "status-pill";
    if (lowered.includes("listen")) stateDot.classList.add("listening");
    else if (lowered.includes("think")) stateDot.classList.add("thinking");
    else if (lowered.includes("speak")) stateDot.classList.add("speaking");
    else if (lowered.includes("offline")) {
      stateDot.classList.add("offline");
      stateBadge.classList.add("offline");
    }
  }

  function renderDevices(devices) {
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

  function renderApprovals() {
    const nowSec = Date.now() / 1000;
    approvals = (approvals || []).filter((a) => !a.expires_at_epoch || a.expires_at_epoch > nowSec);
    if (approvals.length === 0) {
      approvalSection.hidden = true;
      approvalCount.textContent = "0";
      approvalList.innerHTML = "";
      return;
    }
    approvalSection.hidden = false;
    approvalCount.textContent = String(approvals.length);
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
    try {
      await fetch(`/api/dashboard/approvals/${encodeURIComponent(id)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approved }),
      });
      await loadSnapshot();
    } catch (err) {
      console.error("Approval request failed:", err);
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
      approvals = data.approvals || [];
      renderApprovals();
      renderActivity(data.activity);
      renderTeamMemories(data.team_memories);
      renderMcpServers(data.mcp_servers);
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
    const text = commandInput.value.trim();
    if (!text) return;
    commandInput.value = "";
    try {
      await fetch("/api/dashboard/command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      await loadSnapshot();
    } catch (err) {
      console.error("Command failed:", err);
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
    if (storeInteractionsToggle) {
      storeInteractionsToggle.checked = s.store_interactions !== false;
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
            <strong>${escapeHtml(m.key || "")}</strong>: <span>${escapeHtml(m.value || "")}</span>
          </div>
          <div style="display:flex;gap:4px;">
            <button type="button" class="btn btn-ghost btn-sm mem-edit-btn" data-k="${escapeHtml(m.key || "")}" data-v="${escapeHtml(m.value || "")}">Edit</button>
            <button type="button" class="btn btn-ghost btn-sm mem-del-btn" data-k="${escapeHtml(m.key || "")}">Delete</button>
          </div>
        </div>
      `).join("");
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

  if (tabSettings) {
    tabSettings.addEventListener("click", () => {
      switchDashboardTab("settings");
      loadAppSettings();
      loadPairingQr(true);
    });
  }

  if (hsRefreshBtn) {
    hsRefreshBtn.addEventListener("click", () => loadFlightRecorder());
  }

  loadSnapshot();
  loadPairingQr(false);
  connectWebSocket();
})();
