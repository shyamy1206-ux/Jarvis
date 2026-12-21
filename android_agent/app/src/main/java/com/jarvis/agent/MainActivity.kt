package com.jarvis.agent

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color as AndroidColor
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.speech.RecognizerIntent
import android.util.Base64
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import com.jarvis.agent.hud.PhoneHudSimulatorActivity
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.ByteArrayOutputStream

/**
 * Main entry point for the JARVIS Android Companion App (Jetpack Compose, 4 tabs).
 * Credentials are stored strictly inside EncryptedSharedPreferences.
 */
class MainActivity : ComponentActivity() {

    companion object {
        const val EXTRA_START_VOICE = "com.jarvis.agent.extra.START_VOICE"
        const val EXTRA_WAKE_LAPTOP = "com.jarvis.agent.extra.WAKE_LAPTOP"
        const val EXTRA_WAKE_SERVICE = "com.jarvis.agent.extra.WAKE_SERVICE"
    }

    private lateinit var apiClient: JarvisApiClient
    private lateinit var localBrainManager: LocalBrainManager
    private lateinit var hybridRouter: HybridRouter
    private lateinit var pendingTaskQueue: PendingTaskQueueManager
    private lateinit var liveCoachClient: LiveCoachClient
    private lateinit var speechManager: JarvisSpeechManager
    private val audioRecorder = JarvisAudioRecorder()
    private lateinit var phoneActionExecutor: AndroidActionExecutor
    private lateinit var screenAgentRunner: ScreenAgentRunner
    private val pendingAgentConfirmCallbacks = mutableMapOf<String, (Boolean) -> Unit>()
    private var isActivityForeground: Boolean = false
    private var pendingContactAction: PendingPhoneAction? = null
    private var pendingContactChoice: Pair<PendingPhoneAction, List<ContactMatch>>? = null
    private var lastServiceConnected: Boolean = false
    private var connectivityManager: ConnectivityManager? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private var meetingRecording = false

    private var uiState by mutableStateOf(JarvisMainUiState())
    private var pendingCameraAction: (() -> Unit)? = null
    private var pendingAudioAction: (() -> Unit)? = null

    private val audioPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            pendingAudioAction?.invoke()
        } else {
            uiState = uiState.copy(actionFeedback = "Microphone permission is required for Live Coach voice streaming.")
        }
        pendingAudioAction = null
    }

    private val cameraPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            pendingCameraAction?.invoke()
        } else {
            uiState = uiState.copy(actionFeedback = "Camera permission is required for QR scanning and Show Jarvis.")
        }
        pendingCameraAction = null
    }

    private val notificationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { _ ->
        // Service notification degrades gracefully if declined on Android 13+.
    }

    private val contactsPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        val pending = pendingContactAction
        pendingContactAction = null
        if (granted && pending != null) {
            val payload = org.json.JSONObject()
                .put("device", "android")
                .put("action", pending.action)
                .put("recipient", pending.recipient)
                .put("message", pending.message)
            val outcome = phoneActionExecutor.executeClientAction(payload, isAppInForeground = isActivityForeground)
            handlePhoneActionOutcome(outcome, uiState.lastLanguage.ifBlank { "en" })
        } else if (!granted && pending != null) {
            val msg = "Contacts permission is needed to look up ${pending.recipient}. You can also give me their phone number directly."
            postAssistantPhoneReply(msg, uiState.lastLanguage.ifBlank { "en" })
        }
    }

    private val speechLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        uiState = uiState.copy(orbMode = VoiceOrbMode.IDLE)
        if (result.resultCode == Activity.RESULT_OK) {
            val matches = result.data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
            val spoken = matches?.firstOrNull()?.trim().orEmpty()
            if (spoken.isNotEmpty()) {
                sendPrompt(spoken)
            }
        }
    }

    private val capturePhotoLauncher = registerForActivityResult(
        ActivityResultContracts.TakePicturePreview()
    ) { bitmap: Bitmap? ->
        if (bitmap != null) {
            uiState = uiState.copy(capturedBitmap = bitmap, visionReply = "")
        }
    }

    private val pickPhotoLauncher = registerForActivityResult(
        ActivityResultContracts.GetContent()
    ) { uri ->
        if (uri != null) {
            try {
                contentResolver.openInputStream(uri)?.use { stream ->
                    val bmp = BitmapFactory.decodeStream(stream)
                    if (bmp != null) {
                        uiState = uiState.copy(capturedBitmap = bmp, visionReply = "")
                    }
                }
            } catch (exc: Exception) {
                uiState = uiState.copy(localUiError = "Could not load selected photo: ${exc.message}")
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(AndroidColor.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(AndroidColor.TRANSPARENT)
        )
        super.onCreate(savedInstanceState)

        apiClient = JarvisApiClient()
        pendingTaskQueue = PendingTaskQueueManager(SqlitePendingTaskStore(applicationContext))
        liveCoachClient = LiveCoachClient()
        speechManager = JarvisSpeechManager(applicationContext)
        val prefs = encryptedPrefs()
        val initialServer = prefs.getString("server_url", "")
            ?.ifBlank { JarvisEndpoints.normalizeHttpBase(BuildConfig.DEFAULT_WS_URL).orEmpty() }
            ?.ifBlank { JarvisEndpoints.DEFAULT_CLOUD_BRAIN_URL }
            ?: JarvisEndpoints.DEFAULT_CLOUD_BRAIN_URL
        val initialToken = prefs.getString("auth_token", "").orEmpty()
        val initialDeviceId = prefs.getString("device_id", "android-phone-main").orEmpty()
            .ifBlank { "android-phone-main" }
        phoneActionExecutor = AndroidActionExecutor(applicationContext, initialDeviceId)
        screenAgentRunner = ScreenAgentRunner(
            context = applicationContext,
            apiClient = apiClient,
            actionExecutor = phoneActionExecutor,
            scope = lifecycleScope,
            onProgress = { status, speak ->
                runOnUiThread {
                    uiState = uiState.copy(actionFeedback = status, orbMode = VoiceOrbMode.THINKING)
                    if (speak) {
                        speechManager.enqueueReply(
                            text = status,
                            language = uiState.lastLanguage.ifBlank { "en" },
                            serverUrl = uiState.serverUrl,
                            authToken = uiState.authToken,
                            offlinePreferred = uiState.offlineBrainPreferred
                        )
                    }
                }
            },
            onConfirmRequired = { title, description, callback ->
                runOnUiThread {
                    val confirmId = "agent-confirm-${System.currentTimeMillis()}"
                    pendingAgentConfirmCallbacks[confirmId] = callback
                    val item = PendingApprovalItem(
                        approvalId = confirmId,
                        kind = "screen_agent",
                        title = title,
                        description = description,
                        requester = "JARVIS",
                        targetDevice = "android"
                    )
                    uiState = uiState.copy(
                        pendingApprovals = (listOf(item) + uiState.pendingApprovals).take(5),
                        actionFeedback = "$title — Tap Allow or Deny"
                    )
                    // Bring JARVIS forward so the user sees the Allow / Deny card.
                    try {
                        startActivity(
                            Intent(applicationContext, MainActivity::class.java).apply {
                                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                            }
                        )
                    } catch (_: Exception) {
                    }
                }
            },
            onOpenSolvedChat = { sessionId, summary, answer, language ->
                runOnUiThread {
                    openSolvedChatSession(sessionId, summary, answer, language)
                }
            },
            onFinished = { summary, ok ->
                runOnUiThread {
                    uiState = uiState.copy(
                        orbMode = VoiceOrbMode.IDLE,
                        isSendingPrompt = false,
                        actionFeedback = summary,
                        lastAssistantReply = summary
                    )
                    if (!ok) {
                        postAssistantPhoneReply(summary, uiState.lastLanguage.ifBlank { "en" }, speak = true)
                    }
                }
            }
        )
        val initialMac = prefs.getString("pc_mac", "").orEmpty()
        val hasLocalModel = LocalModelStorage.resolveModelFile(applicationContext) != null
        val initialOfflinePref = if (hasLocalModel) {
            prefs.getBoolean("offline_brain_preferred", false)
        } else {
            false
        }
        val initialLiveModel = LiveCoachConfig.normalizeModel(
            prefs.getString("gemini_live_model", LiveCoachConfig.DEFAULT_MODEL)
        )
        val initialAlwaysSpeak = prefs.getBoolean("always_speak_replies", true)
        val initialQuietMode = prefs.getBoolean("quiet_mode", false)
        val initialAskBeforeLockSleep = prefs.getBoolean("ask_before_lock_sleep", false)
        val initialHandsFree = prefs.getBoolean("hands_free_enabled", true)
        val initialBackgroundListen = prefs.getBoolean("background_listen_enabled", true)
        val initialPauseBeforeSendMs = prefs.getLong("pause_before_send_ms", JarvisAudioRecorder.PAUSE_NORMAL_MS)
        val initialBriefingEnabled = prefs.getBoolean("morning_briefing_enabled", false)
        val initialBriefingTime = prefs.getString("morning_briefing_time", "08:00").orEmpty().ifBlank { "08:00" }
        speechManager.alwaysSpeakReplies = initialAlwaysSpeak
        speechManager.quietMode = initialQuietMode

        uiState = uiState.copy(
            serverUrl = initialServer,
            authToken = initialToken,
            deviceId = initialDeviceId,
            pcMacAddress = initialMac,
            offlineBrainPreferred = initialOfflinePref,
            geminiLiveModel = initialLiveModel,
            alwaysSpeakReplies = initialAlwaysSpeak,
            quietMode = initialQuietMode,
            askBeforeLockSleep = initialAskBeforeLockSleep,
            handsFreeEnabled = initialHandsFree,
            backgroundListenEnabled = initialBackgroundListen,
            pauseBeforeSendMs = initialPauseBeforeSendMs,
            morningBriefingEnabled = initialBriefingEnabled,
            morningBriefingTime = initialBriefingTime
        )

        JarvisWakeWordService.onCommandRecognized = { spoken ->
            runOnUiThread {
                if (spoken.isNotBlank()) {
                    sendPrompt(spoken)
                }
            }
        }
        lifecycleScope.launch {
            var wasSpeaking = false
            speechManager.isSpeaking.collect { speaking ->
                if (speaking && !wasSpeaking) {
                    JarvisWakeWordService.notifySpeakingStarted()
                } else if (!speaking && wasSpeaking) {
                    JarvisWakeWordService.notifySpeakingFinished()
                }
                wasSpeaking = speaking
            }
        }

        initHybridRouter()
        observeConnectionForTaskReplay()
        requestNotificationPermissionIfNeeded()

        setContent {
            val connState by JarvisConnectionService.state.collectAsState()
            val hybridState by hybridRouter.uiState.collectAsState()
            val engineState by localBrainManager.state.collectAsState()
            val activeModelPath by localBrainManager.activeModelPath.collectAsState()
            val activeBackend by localBrainManager.activeBackend.collectAsState()
            val engineError by localBrainManager.lastError.collectAsState()
            val liveCoachState by liveCoachClient.state.collectAsState()
            val pendingTasks by pendingTaskQueue.tasks.collectAsState()
            val isSpeaking by speechManager.isSpeaking.collectAsState()
            val wakeState by JarvisWakeWordService.wakeState.collectAsState()
            val isRecordingAudio by audioRecorder.isRecording.collectAsState()
            val micLevel by audioRecorder.micLevel.collectAsState()
            val voiceEngineStatus by speechManager.voiceEngineStatus.collectAsState()

            val effectiveOrb = when {
                connState.isPaused -> VoiceOrbMode.PAUSED
                isRecordingAudio -> VoiceOrbMode.LISTENING
                uiState.isSendingPrompt -> VoiceOrbMode.THINKING
                isSpeaking -> VoiceOrbMode.SPEAKING
                else -> uiState.orbMode
            }

            JarvisCompanionApp(
                state = uiState.copy(
                    connectionState = connState,
                    hybridState = hybridState,
                    engineState = engineState,
                    activeModelPath = activeModelPath,
                    activeBackend = activeBackend,
                    localUiError = uiState.localUiError ?: engineError,
                    liveCoachState = liveCoachState,
                    pendingLaptopTasks = pendingTasks,
                    orbMode = effectiveOrb,
                    wakeState = if (uiState.handsFreeEnabled) wakeState else JarvisWakeState.PAUSED,
                    micLevel = micLevel,
                    isRecordingAudio = isRecordingAudio,
                    voiceEngineStatus = voiceEngineStatus
                ),
                onSelectTab = { tab ->
                    uiState = uiState.copy(selectedTab = tab)
                    if (tab == JarvisTab.APPROVALS) {
                        refreshApprovals()
                    }
                },
                onPushToTalk = { startVoiceInput() },
                onSendPrompt = { text -> sendPrompt(text) },
                onCancelReply = {
                    speechManager.stopAll()
                    screenAgentRunner.cancel(quiet = false)
                    hybridRouter.cancelActiveReply()
                },
                onRefreshApprovals = { refreshApprovals() },
                onResolveApproval = { id, approved -> resolveApproval(id, approved) },
                onWakeLaptop = { wakeLaptop() },
                onToggleMeetingScribe = { toggleMeetingScribe() },
                onSystemCheck = { runSystemCheck() },
                onShowJarvisCapture = {
                    withCameraPermission {
                        capturePhotoLauncher.launch(null)
                    }
                },
                onPickPhoto = {
                    pickPhotoLauncher.launch("image/*")
                },
                onClearCapturedPhoto = {
                    uiState = uiState.copy(capturedBitmap = null, visionReply = "")
                },
                onVisionQuestionChange = { q -> uiState = uiState.copy(visionQuestion = q) },
                onAskVision = { analyzeCapturedPhoto() },
                onToggleLiveCoach = { toggleLiveCoach() },
                onLiveCoachFrame = { jpeg -> liveCoachClient.sendCameraFrameJpeg(jpeg) },
                onLiveCoachBargeIn = { liveCoachClient.triggerBargeIn() },
                onReplayPendingTasks = { flushPendingLaptopTasks() },
                onRemovePendingTask = { id -> pendingTaskQueue.remove(id) },
                onClearPendingTasks = { pendingTaskQueue.clearAll() },
                onUpdateLiveModel = { rawModel ->
                    val safe = LiveCoachConfig.normalizeModel(rawModel)
                    encryptedPrefs().edit().putString("gemini_live_model", safe).apply()
                    uiState = uiState.copy(geminiLiveModel = safe)
                },
                onOpenQrScanner = {
                    withCameraPermission {
                        uiState = uiState.copy(showQrScanner = true)
                    }
                },
                onCloseQrScanner = { uiState = uiState.copy(showQrScanner = false) },
                onQrDecoded = { payload ->
                    saveConnectionConfig(
                        serverUrl = payload.serverUrl,
                        authToken = payload.authToken,
                        deviceId = uiState.deviceId,
                        pcMac = uiState.pcMacAddress
                    )
                    uiState = uiState.copy(
                        showQrScanner = false,
                        actionFeedback = "Paired with ${payload.deviceName} (${payload.serverUrl})."
                    )
                    startConnectionService()
                    refreshApprovals()
                },
                onUpdateConnectionConfig = { url, token, devId, mac ->
                    saveConnectionConfig(url, token, devId, mac)
                },
                onConnectService = { startConnectionService() },
                onDisconnectService = { stopConnectionService() },
                onTestConnection = { url, token -> testConnection(url, token) },
                onTogglePauseService = { togglePauseService() },
                onOpenAccessibilitySettings = {
                    startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                },
                onPauseAccessibilityForUpi = {
                    screenAgentRunner.cancel(quiet = true)
                    val svc = JarvisAccessibilityService.instance
                    if (svc != null) {
                        svc.pauseForUpiSafety()
                        uiState = uiState.copy(
                            accessibilityEnabled = false,
                            actionFeedback = "Cross-App Control paused for UPI / Banking safety."
                        )
                    } else {
                        startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                    }
                },
                onOpenDefaultAssistantSettings = {
                    try {
                        startActivity(Intent(Settings.ACTION_VOICE_INPUT_SETTINGS))
                    } catch (_: Exception) {
                        startActivity(Intent(Settings.ACTION_SETTINGS))
                    }
                },
                onToggleMorningBriefing = { enabled ->
                    encryptedPrefs().edit().putBoolean("morning_briefing_enabled", enabled).apply()
                    uiState = uiState.copy(morningBriefingEnabled = enabled)
                    lifecycleScope.launch {
                        apiClient.updateBriefingConfig(uiState.serverUrl, uiState.authToken, enabled, uiState.morningBriefingTime)
                    }
                },
                onSelectBriefingTime = { t ->
                    encryptedPrefs().edit().putString("morning_briefing_time", t).apply()
                    uiState = uiState.copy(morningBriefingTime = t)
                    lifecycleScope.launch {
                        apiClient.updateBriefingConfig(uiState.serverUrl, uiState.authToken, uiState.morningBriefingEnabled, t)
                    }
                },
                onTestNotification = {
                    uiState = uiState.copy(notificationTestStatus = "Sending test notification...")
                    lifecycleScope.launch {
                        val res = apiClient.sendTestNotification(uiState.serverUrl, uiState.authToken)
                        uiState = uiState.copy(
                            notificationTestStatus = res.getOrElse { exc ->
                                "Failed: ${exc.message ?: "Set NTFY_TOPIC on Brain server."}"
                            }
                        )
                    }
                },
                onOpenNotificationSettings = {
                    startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
                },
                onToggleOfflineBrain = { enabled ->
                    val hasModel = LocalModelStorage.resolveModelFile(applicationContext) != null
                    if (enabled && !hasModel) {
                        uiState = uiState.copy(
                            offlineBrainPreferred = false,
                            localUiError = "No .litertlm model file found. Place one in app storage before enabling Offline Phone Brain Mode."
                        )
                    } else {
                        encryptedPrefs().edit().putBoolean("offline_brain_preferred", enabled).apply()
                        uiState = uiState.copy(offlineBrainPreferred = enabled, localUiError = null)
                    }
                },
                onToggleAlwaysSpeak = { enabled ->
                    encryptedPrefs().edit().putBoolean("always_speak_replies", enabled).apply()
                    speechManager.alwaysSpeakReplies = enabled
                    uiState = uiState.copy(alwaysSpeakReplies = enabled)
                },
                onToggleQuietMode = { enabled ->
                    encryptedPrefs().edit().putBoolean("quiet_mode", enabled).apply()
                    speechManager.quietMode = enabled
                    uiState = uiState.copy(quietMode = enabled)
                },
                onToggleAskBeforeLockSleep = { enabled ->
                    encryptedPrefs().edit().putBoolean("ask_before_lock_sleep", enabled).apply()
                    uiState = uiState.copy(askBeforeLockSleep = enabled)
                },
                onToggleHandsFree = { enabled ->
                    encryptedPrefs().edit().putBoolean("hands_free_enabled", enabled).apply()
                    uiState = uiState.copy(handsFreeEnabled = enabled)
                    if (enabled) {
                        ensureMicAndStartWakeWord()
                    } else {
                        JarvisWakeWordService.stop(this)
                    }
                },
                onToggleBackgroundListen = { enabled ->
                    encryptedPrefs().edit().putBoolean("background_listen_enabled", enabled).apply()
                    uiState = uiState.copy(backgroundListenEnabled = enabled)
                    if (enabled && uiState.handsFreeEnabled) {
                        ensureMicAndStartWakeWord()
                    } else if (!enabled) {
                        JarvisWakeWordService.stop(this)
                    }
                },
                onSelectPauseBeforeSend = { ms ->
                    encryptedPrefs().edit().putLong("pause_before_send_ms", ms).apply()
                    uiState = uiState.copy(pauseBeforeSendMs = ms)
                },
                onOpenBatteryOptimization = {
                    try {
                        startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
                    } catch (_: Exception) {
                        startActivity(Intent(Settings.ACTION_SETTINGS))
                    }
                },
                onOpenOverlaySettings = {
                    try {
                        startActivity(
                            Intent(
                                Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                                Uri.parse("package:$packageName")
                            )
                        )
                    } catch (_: Exception) {
                        startActivity(Intent(Settings.ACTION_SETTINGS))
                    }
                },
                onLoadLocalModel = { loadLocalModelFromAppStorage() },
                onRefreshHybridMode = {
                    lifecycleScope.launch {
                        uiState = uiState.copy(localUiError = null)
                        hybridRouter.refreshConnectivityAndSync()
                    }
                },
                onSyncNotes = {
                    lifecycleScope.launch {
                        uiState = uiState.copy(localUiError = null)
                        hybridRouter.syncPendingNotes()
                    }
                },
                onOpenHudSimulator = {
                    startActivity(Intent(this, PhoneHudSimulatorActivity::class.java))
                },
                onSharePptToWhatsApp = {
                    shareCurrentPpt()
                },
                onDismissPptShare = {
                    uiState = uiState.copy(pptShareState = null)
                }
            )
        }

        registerNetworkCallbackForAutoSync()
        lifecycleScope.launch {
            hybridRouter.refreshConnectivityAndSync()
        }
        if (initialServer.isNotBlank() && initialToken.isNotBlank()) {
            startConnectionService()
        }
        if (initialHandsFree && initialBackgroundListen) {
            ensureMicAndStartWakeWord()
        }
        handleLaunchIntent(intent)
    }

    private fun ensureMicAndStartWakeWord() {
        val hasMic = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
        if (hasMic) {
            JarvisWakeWordService.start(this)
        } else {
            pendingAudioAction = {
                if (uiState.handsFreeEnabled && uiState.backgroundListenEnabled) {
                    JarvisWakeWordService.start(this)
                }
            }
            audioPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleLaunchIntent(intent)
    }

    private fun handleLaunchIntent(launchIntent: Intent?) {
        if (launchIntent == null) return
        val data = launchIntent.data
        if (launchIntent.action == Intent.ACTION_VIEW &&
            data != null &&
            data.scheme.equals("jarvis", ignoreCase = true) &&
            data.host.equals("share-ppt", ignoreCase = true)
        ) {
            val filename = data.getQueryParameter("file")?.trim().orEmpty()
            val recipient = data.getQueryParameter("recipient")?.trim().orEmpty().ifBlank { null }
            val slidesParam = data.getQueryParameter("slides")?.toIntOrNull()
            launchIntent.data = null
            if (filename.isNotBlank()) {
                beginPptDownloadForShare(filename = filename, recipientHint = recipient, slideCount = slidesParam)
            }
            return
        }
        if (launchIntent.action == Intent.ACTION_SEND) {
            handleIncomingShareIntent(launchIntent)
            return
        }
        if (launchIntent.action == Intent.ACTION_ASSIST ||
            launchIntent.action == Intent.ACTION_VOICE_COMMAND
        ) {
            uiState = uiState.copy(selectedTab = JarvisTab.HOME)
            startVoiceInput()
            return
        }
        if (launchIntent.getBooleanExtra(EXTRA_WAKE_SERVICE, false)) {
            launchIntent.removeExtra(EXTRA_WAKE_SERVICE)
            JarvisConnectionService.wakeServiceNow(this)
            flushPendingLaptopTasks()
        }
        if (launchIntent.getBooleanExtra(EXTRA_START_VOICE, false)) {
            launchIntent.removeExtra(EXTRA_START_VOICE)
            uiState = uiState.copy(selectedTab = JarvisTab.HOME)
            startVoiceInput()
        } else if (launchIntent.getBooleanExtra(EXTRA_WAKE_LAPTOP, false)) {
            launchIntent.removeExtra(EXTRA_WAKE_LAPTOP)
            uiState = uiState.copy(selectedTab = JarvisTab.APPROVALS)
            wakeLaptop()
        }
    }

    private fun handleIncomingShareIntent(shareIntent: Intent) {
        val sharedText = shareIntent.getStringExtra(Intent.EXTRA_TEXT)?.trim().orEmpty()
        val streamUri: Uri? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            shareIntent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
        } else {
            @Suppress("DEPRECATION")
            shareIntent.getParcelableExtra(Intent.EXTRA_STREAM)
        }
        val mimeType = shareIntent.type.orEmpty().ifBlank {
            streamUri?.let { contentResolver.getType(it) }.orEmpty()
        }
        val filename = streamUri?.let { resolveDisplayName(it) }.orEmpty()
            .ifBlank { if (mimeType.contains("pdf")) "shared.pdf" else if (mimeType.startsWith("image/")) "shared.jpg" else "shared.txt" }
        var fileBytes: ByteArray? = null
        if (streamUri != null) {
            fileBytes = try {
                contentResolver.openInputStream(streamUri)?.use { it.readBytes() }
            } catch (_: Exception) {
                null
            }
        }
        if (fileBytes == null && sharedText.isBlank()) {
            postAssistantPhoneReply("I couldn't read the shared file or text.", "en")
            return
        }
        val pendingGoal = screenAgentRunner.activeGoal
        val instruction = if (pendingGoal.isNotBlank()) {
            pendingGoal
        } else {
            "Extract every question from this document and write clear exam-ready answers."
        }
        uiState = uiState.copy(
            selectedTab = JarvisTab.HOME,
            chatMessages = (uiState.chatMessages + ChatMessage(text = "📎 Shared: $filename", isUser = true, language = "en")).takeLast(40)
        )
        screenAgentRunner.handleSharedDocument(
            serverUrl = uiState.serverUrl,
            authToken = uiState.authToken,
            instructionOverride = instruction,
            textContent = sharedText,
            fileBytes = fileBytes,
            filename = filename,
            mimeType = mimeType
        )
    }

    private fun resolveDisplayName(uri: Uri): String {
        return try {
            contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)
                ?.use { cursor ->
                    if (cursor.moveToFirst()) cursor.getString(0).orEmpty() else ""
                }.orEmpty()
        } catch (_: Exception) {
            ""
        }
    }

    private fun openSolvedChatSession(sessionId: String, summary: String, inlineAnswer: String, language: String) {
        uiState = uiState.copy(selectedTab = JarvisTab.HOME)
        if (inlineAnswer.isNotBlank()) {
            val msgs = (uiState.chatMessages + ChatMessage(text = inlineAnswer, isUser = false, language = language)).takeLast(40)
            uiState = uiState.copy(
                lastAssistantReply = summary.ifBlank { inlineAnswer.take(180) },
                lastLanguage = language,
                chatMessages = msgs
            )
            speechManager.enqueueReply(
                text = summary.ifBlank { "Your solved answers are ready." },
                language = language,
                serverUrl = uiState.serverUrl,
                authToken = uiState.authToken,
                offlinePreferred = uiState.offlineBrainPreferred
            )
            return
        }
        if (sessionId.isNotBlank() && uiState.serverUrl.isNotBlank()) {
            lifecycleScope.launch {
                val res = apiClient.fetchAgentSessionMessages(uiState.serverUrl, uiState.authToken, sessionId)
                res.onSuccess { fetched ->
                    if (fetched.isNotEmpty()) {
                        uiState = uiState.copy(
                            chatMessages = fetched.takeLast(40),
                            lastAssistantReply = summary.ifBlank { fetched.last().text.take(180) }
                        )
                    }
                }
            }
        }
    }

    private fun beginPptDownloadForShare(
        filename: String,
        recipientHint: String?,
        slideCount: Int? = null
    ) {
        val displayTitle = PptShareHelper.displayTitleFromFilename(filename)
        uiState = uiState.copy(
            selectedTab = JarvisTab.HOME,
            pptShareState = PptShareCardState(
                filename = filename,
                title = displayTitle,
                slideCount = slideCount,
                recipientHint = recipientHint,
                isDownloading = true
            )
        )
        lifecycleScope.launch {
            val res = PptShareHelper.downloadPptFromJarvis(
                context = applicationContext,
                rawServerUrl = uiState.serverUrl,
                authToken = uiState.authToken,
                filename = filename
            )
            res.onSuccess { file ->
                uiState = uiState.copy(
                    pptShareState = uiState.pptShareState?.copy(
                        isDownloading = false,
                        localFile = file,
                        error = null
                    )
                )
            }.onFailure { exc ->
                uiState = uiState.copy(
                    pptShareState = uiState.pptShareState?.copy(
                        isDownloading = false,
                        localFile = null,
                        error = exc.message ?: "Could not download presentation."
                    )
                )
            }
        }
    }

    private fun shareCurrentPpt() {
        val current = uiState.pptShareState ?: return
        val file = current.localFile ?: return
        val res = PptShareHelper.sharePptToWhatsApp(this, file)
        res.onSuccess {
            uiState = uiState.copy(pptShareState = null)
        }.onFailure { exc ->
            uiState = uiState.copy(
                pptShareState = current.copy(error = exc.message ?: "Could not open share sheet.")
            )
        }
    }

    override fun onResume() {
        super.onResume()
        isActivityForeground = true
        refreshSystemPermissionFlags()
        registerNetworkCallbackForAutoSync()
        if (::hybridRouter.isInitialized) {
            lifecycleScope.launch {
                hybridRouter.refreshConnectivityAndSync()
                flushPendingLaptopTasks()
            }
        }
    }

    override fun onPause() {
        isActivityForeground = false
        unregisterNetworkCallbackSafe()
        super.onPause()
    }

    override fun onDestroy() {
        unregisterNetworkCallbackSafe()
        if (::speechManager.isInitialized) {
            speechManager.shutdown()
        }
        if (::liveCoachClient.isInitialized) {
            liveCoachClient.stop()
        }
        if (::localBrainManager.isInitialized) {
            localBrainManager.close()
        }
        super.onDestroy()
    }

    private fun initHybridRouter() {
        localBrainManager = LocalBrainManager(preferGpu = true)
        val noteStore = SharedPreferencesOfflineNoteStore(applicationContext)
        val laptopClient = HttpLaptopBrainClient(
            wsUrlProvider = { JarvisEndpoints.buildAgentWsUrl(uiState.serverUrl).orEmpty() },
            authTokenProvider = { uiState.authToken },
            deviceIdProvider = { uiState.deviceId }
        )
        val actionHandler = AndroidOfflineActionHandler(
            context = applicationContext,
            deviceId = uiState.deviceId
        )
        hybridRouter = HybridRouter(
            laptopClient = laptopClient,
            localBrainClient = LocalBrainManagerClientAdapter(localBrainManager),
            offlineActionHandler = actionHandler,
            noteStore = noteStore,
            hasNetworkProvider = { isDeviceNetworkAvailable(applicationContext) }
        )
    }

    private fun saveConnectionConfig(serverUrl: String, authToken: String, deviceId: String, pcMac: String) {
        val cleanUrl = JarvisEndpoints.normalizeHttpBase(serverUrl) ?: serverUrl.trim()
        val cleanToken = authToken.trim()
        val cleanDevice = deviceId.trim().ifBlank { "android-phone-main" }
        val cleanMac = pcMac.trim()

        encryptedPrefs().edit()
            .putString("server_url", cleanUrl)
            .putString("auth_token", cleanToken)
            .putString("device_id", cleanDevice)
            .putString("pc_mac", cleanMac)
            .apply()

        uiState = uiState.copy(
            serverUrl = cleanUrl,
            authToken = cleanToken,
            deviceId = cleanDevice,
            pcMacAddress = cleanMac
        )
    }

    private fun startConnectionService() {
        val wsUrl = JarvisEndpoints.buildAgentWsUrl(uiState.serverUrl)
        if (wsUrl == null || uiState.authToken.isBlank()) {
            uiState = uiState.copy(actionFeedback = "Scan the QR code or enter Server URL and token first.")
            return
        }
        val intent = Intent(this, JarvisConnectionService::class.java).apply {
            action = JarvisConnectionService.ACTION_CONNECT
            putExtra(JarvisConnectionService.EXTRA_WS_URL, wsUrl)
            putExtra(JarvisConnectionService.EXTRA_AUTH_TOKEN, uiState.authToken)
            putExtra(JarvisConnectionService.EXTRA_DEVICE_ID, uiState.deviceId)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            startForegroundService(intent)
        } else {
            startService(intent)
        }
    }

    private fun stopConnectionService() {
        val intent = Intent(this, JarvisConnectionService::class.java).apply {
            action = JarvisConnectionService.ACTION_STOP
        }
        startService(intent)
    }

    private fun togglePauseService() {
        if (!JarvisConnectionService.state.value.isRunning) {
            startConnectionService()
            return
        }
        val intent = Intent(this, JarvisConnectionService::class.java).apply {
            action = JarvisConnectionService.ACTION_TOGGLE_PAUSE
        }
        startService(intent)
    }

    private fun startVoiceInput() {
        // Tap face or mic button while recording finishes and sends immediately!
        if (audioRecorder.isRecording.value) {
            audioRecorder.stopAndSendNow()
            return
        }
        val hasMic = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
        if (!hasMic) {
            pendingAudioAction = { startVoiceInput() }
            audioPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
            return
        }

        // Echo guard: pause background wake-word while capturing the user's long command
        JarvisWakeWordService.notifySpeakingStarted()
        uiState = uiState.copy(orbMode = VoiceOrbMode.LISTENING, actionFeedback = null, localUiError = null)
        audioRecorder.startRecording(silenceTimeoutMs = uiState.pauseBeforeSendMs) { wavBytes ->
            runOnUiThread {
                if (wavBytes == null || wavBytes.isEmpty()) {
                    uiState = uiState.copy(orbMode = VoiceOrbMode.IDLE)
                    JarvisWakeWordService.notifyTurnComplete()
                    return@runOnUiThread
                }
                uiState = uiState.copy(orbMode = VoiceOrbMode.THINKING)
                lifecycleScope.launch {
                    val result = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                        audioRecorder.transcribeWav(
                            serverUrl = uiState.serverUrl,
                            authToken = uiState.authToken,
                            wavBytes = wavBytes
                        )
                    }
                    runOnUiThread {
                        if (result.transcript.isNotBlank()) {
                            // sendPrompt displays the full transcribed sentence in the chat bubble immediately
                            sendPrompt(result.transcript)
                        } else {
                            val errMsg = result.error.ifBlank { "No speech detected — please try again." }
                            uiState = uiState.copy(orbMode = VoiceOrbMode.IDLE, localUiError = errMsg)
                        }
                        JarvisWakeWordService.notifyTurnComplete()
                    }
                }
            }
        }
    }

    private fun detectPromptLanguage(text: String): String {
        val hasDevanagari = text.any { it in '\u0900'..'\u097F' }
        if (!hasDevanagari) return "en"
        val marathiMarkers = listOf("आहे", "नाही", "करा", "कसे", "माझं", "माझे", "तुम्ही", "मला", "काय", "हो", "पाहिजे", "ळ")
        return if (marathiMarkers.any { text.contains(it) }) "mr" else "hi"
    }

    private fun testConnection(rawUrl: String, rawToken: String) {
        val cleanUrl = JarvisEndpoints.normalizeHttpBase(rawUrl)
        if (cleanUrl == null) {
            uiState = uiState.copy(
                isTestingConnection = false,
                connectionTestOk = false,
                connectionTestStatus = "Enter a valid Server URL (e.g. http://192.168.1.42:8000)."
            )
            return
        }
        val isCloud = cleanUrl.startsWith("https://", ignoreCase = true)
        uiState = uiState.copy(
            isTestingConnection = true,
            connectionTestOk = null,
            connectionTestStatus = if (isCloud) {
                "Waking up cloud JARVIS (may take ~1 min)..."
            } else {
                "Testing connection…"
            }
        )
        lifecycleScope.launch {
            val res = apiClient.checkHealth(cleanUrl, rawToken.trim())
            res.onSuccess { msg ->
                saveConnectionConfig(cleanUrl, rawToken.trim(), uiState.deviceId, uiState.pcMacAddress)
                uiState = uiState.copy(
                    isTestingConnection = false,
                    connectionTestOk = true,
                    connectionTestStatus = msg
                )
                startConnectionService()
                refreshApprovals()
            }.onFailure { exc ->
                uiState = uiState.copy(
                    isTestingConnection = false,
                    connectionTestOk = false,
                    connectionTestStatus = exc.message ?: "Cannot reach laptop — check Wi-Fi or Tailscale"
                )
            }
        }
    }

    private fun postAssistantPhoneReply(message: String, language: String, speak: Boolean = true) {
        uiState = uiState.copy(
            lastAssistantReply = message,
            lastLanguage = language,
            actionFeedback = message,
            chatMessages = (uiState.chatMessages + ChatMessage(text = message, isUser = false, language = language)).takeLast(40),
            localUiError = null,
            isSendingPrompt = false,
            orbMode = VoiceOrbMode.IDLE
        )
        if (speak) {
            speechManager.enqueueReply(
                text = message,
                language = language,
                serverUrl = uiState.serverUrl,
                authToken = uiState.authToken,
                offlinePreferred = uiState.offlineBrainPreferred
            )
        }
    }

    private fun handlePhoneActionOutcome(outcome: PhoneActionOutcome, language: String) {
        when (outcome) {
            is PhoneActionOutcome.Executed -> {
                postAssistantPhoneReply(outcome.spokenMessage, language, speak = true)
            }
            is PhoneActionOutcome.NeedsContactsPermission -> {
                pendingContactAction = outcome.pendingAction
                postAssistantPhoneReply(outcome.spokenMessage, language, speak = true)
                contactsPermissionLauncher.launch(Manifest.permission.READ_CONTACTS)
            }
            is PhoneActionOutcome.NeedsContactChoice -> {
                pendingContactChoice = outcome.pendingAction to outcome.matches
                postAssistantPhoneReply(outcome.spokenMessage, language, speak = true)
            }
            is PhoneActionOutcome.Failed -> {
                postAssistantPhoneReply(outcome.spokenMessage, language, speak = true)
            }
        }
    }

    private fun executeClientActions(actions: List<org.json.JSONObject>, language: String): Boolean {
        if (actions.isEmpty()) return false
        var handledAny = false
        for (action in actions) {
            if (action.optString("device", "android").equals("android", ignoreCase = true)) {
                val outcome = phoneActionExecutor.executeClientAction(action, isAppInForeground = isActivityForeground)
                handlePhoneActionOutcome(outcome, language)
                handledAny = true
            }
        }
        return handledAny
    }

    private fun parseConfirmationReply(text: String): Boolean? {
        return when (text.trim().lowercase().trimEnd('.', '!', '?')) {
            "yes", "y", "yeah", "yep", "allow", "approve", "approved", "confirm", "confirmed", "ok", "okay", "proceed", "go ahead", "haan", "ha", "ho", "हो", "हां" -> true
            "no", "n", "nope", "deny", "denied", "cancel", "cancelled", "reject", "stop", "nahi", "नाही", "नहीं" -> false
            else -> null
        }
    }

    private fun sendPrompt(prompt: String) {
        val attachedBitmap = uiState.capturedBitmap
        val effectivePrompt = prompt.trim().ifBlank {
            if (attachedBitmap != null) "Explain what you see clearly and concisely." else ""
        }
        if (effectivePrompt.isBlank()) return

        if (attachedBitmap != null) {
            val userBubble = ChatMessage(text = "📷 $effectivePrompt", isUser = true, language = detectPromptLanguage(effectivePrompt))
            uiState = uiState.copy(
                capturedBitmap = null,
                visionQuestion = effectivePrompt,
                isSendingPrompt = true,
                isVisionLoading = true,
                localUiError = null,
                orbMode = VoiceOrbMode.THINKING,
                chatMessages = (uiState.chatMessages + userBubble).takeLast(40)
            )
            lifecycleScope.launch {
                try {
                    val b64 = bitmapToJpegBase64(attachedBitmap)
                    val res = apiClient.askVision(
                        rawServerUrl = uiState.serverUrl,
                        authToken = uiState.authToken,
                        imageBase64 = b64,
                        prompt = effectivePrompt
                    )
                    res.onSuccess { reply ->
                        val replyLang = detectPromptLanguage(reply)
                        uiState = uiState.copy(
                            lastAssistantReply = reply,
                            visionReply = reply,
                            lastLanguage = replyLang,
                            chatMessages = (uiState.chatMessages + ChatMessage(text = reply, isUser = false, language = replyLang)).takeLast(40)
                        )
                        speechManager.enqueueReply(
                            text = reply,
                            language = replyLang,
                            serverUrl = uiState.serverUrl,
                            authToken = uiState.authToken,
                            offlinePreferred = uiState.offlineBrainPreferred
                        )
                    }.onFailure { exc ->
                        val err = "Vision error: ${exc.message ?: "could not reach PC Brain"}"
                        uiState = uiState.copy(
                            lastAssistantReply = err,
                            localUiError = err,
                            chatMessages = (uiState.chatMessages + ChatMessage(text = err, isUser = false)).takeLast(40)
                        )
                    }
                } finally {
                    uiState = uiState.copy(isSendingPrompt = false, isVisionLoading = false, orbMode = VoiceOrbMode.IDLE)
                }
            }
            return
        }

        val isCloudTarget = uiState.serverUrl.trim().startsWith("https://", ignoreCase = true)
        val detectedLang = detectPromptLanguage(effectivePrompt)
        val userBubble = ChatMessage(text = effectivePrompt, isUser = true, language = detectedLang)

        // Check if we are waiting for the user to disambiguate multiple matching contacts.
        val choicePair = pendingContactChoice
        if (choicePair != null) {
            val (pendingAction, matches) = choicePair
            val replyLower = effectivePrompt.lowercase().trim().trimEnd('.', '!', '?')
            if (replyLower in setOf("cancel", "nevermind", "never mind", "stop", "no", "nope")) {
                pendingContactChoice = null
                uiState = uiState.copy(chatMessages = (uiState.chatMessages + userBubble).takeLast(40))
                postAssistantPhoneReply("Cancelled.", detectedLang)
                return
            }
            val numericIdx = replyLower.toIntOrNull()?.minus(1)
            val chosen = when {
                numericIdx != null && numericIdx in matches.indices -> matches[numericIdx]
                else -> matches.firstOrNull {
                    it.displayName.lowercase().contains(replyLower) ||
                        it.phoneNumber.replace(Regex("[^0-9]"), "").endsWith(replyLower.replace(Regex("[^0-9]"), "").takeIf { d -> d.length >= 4 } ?: "___")
                }
            }
            if (chosen != null) {
                pendingContactChoice = null
                uiState = uiState.copy(chatMessages = (uiState.chatMessages + userBubble).takeLast(40))
                val outcome = phoneActionExecutor.executeResolvedContactAction(
                    pendingAction,
                    chosen,
                    isAppInForeground = isActivityForeground
                )
                handlePhoneActionOutcome(outcome, detectedLang)
                return
            }
        }

        // Multi-step cross-app task routing ("See -> Think -> Act") when Accessibility is enabled.
        if (!uiState.offlineBrainPreferred &&
            uiState.serverUrl.isNotBlank() &&
            JarvisAccessibilityService.isServiceEnabled(this) &&
            ScreenAgentSafety.looksLikeMultiStepTask(effectivePrompt)
        ) {
            uiState = uiState.copy(
                lastUserTranscript = effectivePrompt,
                lastLanguage = detectedLang,
                chatMessages = (uiState.chatMessages + userBubble).takeLast(40),
                localUiError = null,
                isSendingPrompt = true,
                orbMode = VoiceOrbMode.THINKING
            )
            screenAgentRunner.start(
                goal = effectivePrompt,
                serverUrl = uiState.serverUrl,
                authToken = uiState.authToken,
                sessionId = "android-agent"
            )
            return
        }

        // Fast local phone-command check for obvious instant commands ("open yt", "open whatsapp", "open chrome", etc.)
        // Works immediately even if the Cloud Brain is waking up or temporarily offline.
        val instantPhoneAction = LocalPhoneCommandParser.parseInstantAction(effectivePrompt)
        if (instantPhoneAction != null) {
            uiState = uiState.copy(
                lastUserTranscript = effectivePrompt,
                chatMessages = (uiState.chatMessages + userBubble).takeLast(40),
                localUiError = null
            )
            val outcome = phoneActionExecutor.executeClientAction(
                instantPhoneAction,
                isAppInForeground = isActivityForeground
            )
            handlePhoneActionOutcome(outcome, detectedLang)
            return
        }

        uiState = uiState.copy(
            lastUserTranscript = effectivePrompt,
            lastAssistantReply = "",
            lastLanguage = detectedLang,
            chatMessages = (uiState.chatMessages + userBubble).takeLast(40),
            actionFeedback = if (isCloudTarget && !uiState.connectionState.isConnected && uiState.connectionTestOk != true) {
                "Waking up cloud JARVIS (may take ~1 min)..."
            } else {
                uiState.actionFeedback
            },
            localUiError = null,
            isSendingPrompt = true,
            orbMode = VoiceOrbMode.THINKING
        )
        lifecycleScope.launch {
            try {
                if (!uiState.offlineBrainPreferred && uiState.serverUrl.isBlank()) {
                    val guideMsg = "Not connected to your laptop yet. Tap the red banner above or open Settings to scan the QR code and pair."
                    uiState = uiState.copy(
                        lastAssistantReply = guideMsg,
                        chatMessages = (uiState.chatMessages + ChatMessage(text = guideMsg, isUser = false, language = detectedLang)).takeLast(30),
                        localUiError = null
                    )
                    return@launch
                }

                if (!uiState.offlineBrainPreferred && uiState.serverUrl.isNotBlank()) {
                    // Handle explicit "yes"/"no" follow-up against the active stored pending confirmation.
                    val activePending = uiState.pendingApprovals.firstOrNull()
                    val yesNoDecision = parseConfirmationReply(effectivePrompt)
                    if (activePending != null && yesNoDecision != null && !activePending.approvalId.startsWith("local-confirm-")) {
                        val resolveRes = apiClient.resolveApprovalWithActions(
                            rawServerUrl = uiState.serverUrl,
                            authToken = uiState.authToken,
                            approvalId = activePending.approvalId,
                            approved = yesNoDecision
                        )
                        if (resolveRes.isSuccess) {
                            val resolution = resolveRes.getOrThrow()
                            val replyText = resolution.message.ifBlank {
                                if (yesNoDecision) "Approved: ${activePending.title}" else "Cancelled: ${activePending.title}"
                            }
                            uiState = uiState.copy(
                                pendingApprovals = uiState.pendingApprovals.filterNot { it.approvalId == activePending.approvalId },
                                actionFeedback = replyText,
                                lastAssistantReply = replyText,
                                chatMessages = (uiState.chatMessages + ChatMessage(text = replyText, isUser = false, language = detectedLang)).takeLast(30),
                                localUiError = null
                            )
                            val executedPhone = if (yesNoDecision) {
                                executeClientActions(resolution.clientActions, detectedLang)
                            } else false
                            if (!executedPhone) {
                                speechManager.enqueueReply(
                                    text = replyText,
                                    language = detectedLang,
                                    serverUrl = uiState.serverUrl,
                                    authToken = uiState.authToken,
                                    offlinePreferred = uiState.offlineBrainPreferred
                                )
                            }
                            return@launch
                        }
                        // If approval expired or wasn't registered on dashboard, fall through to sendCommand("yes"/"no")
                        uiState = uiState.copy(
                            pendingApprovals = uiState.pendingApprovals.filterNot { it.approvalId == activePending.approvalId }
                        )
                    } else if (activePending != null && yesNoDecision != null) {
                        uiState = uiState.copy(
                            pendingApprovals = uiState.pendingApprovals.filterNot { it.approvalId == activePending.approvalId }
                        )
                    }

                    val remote = apiClient.sendCommand(
                        rawServerUrl = uiState.serverUrl,
                        authToken = uiState.authToken,
                        text = prompt,
                        sessionId = uiState.deviceId
                    )
                    if (remote.ok) {
                        val replyLang = remote.language.ifBlank { detectedLang }
                        val rawReply = remote.replyText.ifBlank { "Done." }
                        val isExplicitPcCmd = PendingTaskQueueManager.isExplicitPcControlCommand(effectivePrompt)
                        val brainSaysNoPc = PendingTaskQueueManager.isNoPcAgentOnlineReply(rawReply) ||
                            PendingTaskQueueManager.isNoPcAgentOnlineReply(remote.error)
                        if (isExplicitPcCmd && brainSaysNoPc) {
                            pendingTaskQueue.enqueue(
                                commandText = prompt,
                                sessionId = uiState.deviceId,
                                lastError = remote.error ?: "No PC agent connected"
                            )
                            uiState = uiState.copy(
                                actionFeedback = STATUS_QUEUED_PC_ASLEEP,
                                lastAssistantReply = STATUS_QUEUED_PC_ASLEEP,
                                chatMessages = (uiState.chatMessages + ChatMessage(text = STATUS_QUEUED_PC_ASLEEP, isUser = false, language = replyLang)).takeLast(30),
                                localUiError = null,
                                isSendingPrompt = false,
                                orbMode = VoiceOrbMode.IDLE
                            )
                            return@launch
                        }

                        val needsConfirm = remote.confirmationRequired ||
                            rawReply.contains("needs confirmation", ignoreCase = true) ||
                            rawReply.contains("should i proceed", ignoreCase = true)
                        val nextApprovals = if (needsConfirm) {
                            val item = remote.pendingConfirmation ?: PendingApprovalItem(
                                approvalId = "local-confirm-${System.currentTimeMillis()}",
                                kind = "confirmation",
                                title = "Confirm: ${effectivePrompt.take(40)}",
                                description = rawReply,
                                requester = "JARVIS",
                                targetDevice = "pc"
                            )
                            val deduped = uiState.pendingApprovals.filterNot { it.approvalId == item.approvalId }
                            listOf(item) + deduped
                        } else {
                            uiState.pendingApprovals
                        }

                        uiState = uiState.copy(
                            lastAssistantReply = rawReply,
                            lastLanguage = replyLang,
                            pendingApprovals = nextApprovals,
                            connectionTestOk = true,
                            chatMessages = (uiState.chatMessages + ChatMessage(text = rawReply, isUser = false, language = replyLang)).takeLast(30),
                            localUiError = remote.error,
                            isSendingPrompt = false,
                            orbMode = VoiceOrbMode.IDLE
                        )
                        val executedPhone = executeClientActions(remote.clientActions, replyLang)
                        if (!executedPhone) {
                            speechManager.enqueueReply(
                                text = rawReply,
                                language = replyLang,
                                serverUrl = uiState.serverUrl,
                                authToken = uiState.authToken,
                                offlinePreferred = uiState.offlineBrainPreferred
                            )
                        }
                        if (needsConfirm) {
                            refreshApprovals()
                        }
                        flushPendingLaptopTasks()
                        return@launch
                    } else {
                        val friendlyErr = PendingTaskQueueManager.describeUnreachableReason(remote.error)
                        uiState = uiState.copy(
                            lastAssistantReply = friendlyErr,
                            chatMessages = (uiState.chatMessages + ChatMessage(text = friendlyErr, isUser = false, language = detectedLang)).takeLast(30),
                            localUiError = friendlyErr
                        )
                        return@launch
                    }
                }

                // Fallback cleanly to HybridRouter / Offline Phone Brain when explicitly enabled
                val outcome = hybridRouter.routeCommand(
                    text = prompt,
                    sessionId = uiState.deviceId,
                    onToken = { _, accumulated ->
                        runOnUiThread {
                            uiState = uiState.copy(lastAssistantReply = accumulated)
                        }
                    }
                )
                val finalReply = outcome.replyText.ifBlank {
                    outcome.error ?: "Offline Phone Brain has no model loaded. Connect to your laptop in Settings."
                }
                speechManager.enqueueReply(
                    text = finalReply,
                    language = detectedLang,
                    serverUrl = uiState.serverUrl,
                    authToken = uiState.authToken,
                    offlinePreferred = true
                )
                uiState = uiState.copy(
                    lastAssistantReply = finalReply,
                    chatMessages = (uiState.chatMessages + ChatMessage(text = finalReply, isUser = false, language = detectedLang)).takeLast(30),
                    localUiError = outcome.error
                )
            } finally {
                uiState = uiState.copy(isSendingPrompt = false, orbMode = VoiceOrbMode.IDLE)
            }
        }
    }

    private fun refreshApprovals() {
        if (uiState.serverUrl.isBlank()) {
            uiState = uiState.copy(actionFeedback = "Pair with your PC in Settings to load approvals.")
            return
        }
        uiState = uiState.copy(approvalsLoading = true)
        lifecycleScope.launch {
            val res = apiClient.fetchPendingApprovals(uiState.serverUrl, uiState.authToken)
            res.onSuccess { items ->
                uiState = uiState.copy(pendingApprovals = items, approvalsLoading = false)
            }.onFailure { exc ->
                uiState = uiState.copy(
                    approvalsLoading = false,
                    actionFeedback = "Could not load approvals: ${exc.message}"
                )
            }
        }
    }

    private fun resolveApproval(approvalId: String, approved: Boolean) {
        val agentCb = pendingAgentConfirmCallbacks.remove(approvalId)
        if (agentCb != null) {
            uiState = uiState.copy(
                pendingApprovals = uiState.pendingApprovals.filterNot { it.approvalId == approvalId }
            )
            agentCb(approved)
            return
        }
        val targetItem = uiState.pendingApprovals.firstOrNull { it.approvalId == approvalId }
        if (approvalId.startsWith("local-confirm-")) {
            uiState = uiState.copy(
                pendingApprovals = uiState.pendingApprovals.filterNot { it.approvalId == approvalId }
            )
            sendPrompt(if (approved) "yes" else "no")
            return
        }
        lifecycleScope.launch {
            val res = apiClient.resolveApprovalWithActions(uiState.serverUrl, uiState.authToken, approvalId, approved)
            res.onSuccess { resolution ->
                val label = resolution.message.ifBlank {
                    targetItem?.title?.let { if (approved) "Approved: $it" else "Denied: $it" } ?: "Done."
                }
                uiState = uiState.copy(
                    actionFeedback = label,
                    lastAssistantReply = label,
                    pendingApprovals = uiState.pendingApprovals.filterNot { it.approvalId == approvalId },
                    chatMessages = (uiState.chatMessages + ChatMessage(text = label, isUser = false, language = uiState.lastLanguage)).takeLast(30)
                )
                val executedPhone = if (approved) {
                    executeClientActions(resolution.clientActions, uiState.lastLanguage.ifBlank { "en" })
                } else false
                if (!executedPhone) {
                    speechManager.enqueueReply(
                        text = label,
                        language = uiState.lastLanguage.ifBlank { "en" },
                        serverUrl = uiState.serverUrl,
                        authToken = uiState.authToken,
                        offlinePreferred = uiState.offlineBrainPreferred
                    )
                }
            }.onFailure { exc ->
                val errMsg = exc.message ?: "Approval update failed."
                uiState = uiState.copy(
                    actionFeedback = errMsg,
                    localUiError = errMsg
                )
            }
        }
    }

    private fun wakeLaptop() {
        wake_laptop(uiState.pcMacAddress, "255.255.255.255", uiState.serverUrl)
    }

    private fun wake_laptop(macAddress: String, broadcastIp: String, wsUrl: String) {
        lifecycleScope.launch {
            val res = apiClient.sendWakeOnLan(macAddress, broadcastIp)
            res.onSuccess { msg ->
                uiState = uiState.copy(actionFeedback = msg)
                val base = JarvisEndpoints.normalizeHttpBase(wsUrl)
                if (base != null) {
                    val check = apiClient.runSystemCheck(base, uiState.authToken)
                    if (check.isSuccess) {
                        uiState = uiState.copy(actionFeedback = "PC Online.")
                    }
                }
            }.onFailure { exc ->
                uiState = uiState.copy(actionFeedback = exc.message)
            }
        }
    }

    private fun triggerRobotEmergencyStop(wsUrl: String, token: String) {
        uiState = uiState.copy(actionFeedback = "EMERGENCY STOP SENT!")
        val base = JarvisEndpoints.normalizeHttpBase(wsUrl) ?: run {
            uiState = uiState.copy(actionFeedback = "Set Server URL in Settings to send E-Stop.")
            return
        }
        lifecycleScope.launch {
            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                try {
                    val client = OkHttpClient()
                    val body = """{"reason":"Android EMERGENCY STOP button tapped","source":"android"}"""
                        .toRequestBody("application/json".toMediaType())
                    val reqBuilder = Request.Builder()
                        .url("$base/api/robot/emergency-stop")
                        .post(body)
                    if (token.isNotBlank()) {
                        reqBuilder.addHeader("Authorization", "Bearer $token")
                    }
                    client.newCall(reqBuilder.build()).execute().use { resp ->
                        runOnUiThread {
                            uiState = uiState.copy(
                                actionFeedback = if (resp.isSuccessful) {
                                    "ROBOT E-STOP LATCHED (manual reset required)"
                                } else {
                                    "E-Stop HTTP ${resp.code}"
                                }
                            )
                        }
                    }
                } catch (exc: Exception) {
                    runOnUiThread {
                        uiState = uiState.copy(actionFeedback = "E-Stop error: ${exc.message}")
                    }
                }
            }
        }
    }

    private fun toggleMeetingScribe() {
        meetingRecording = !meetingRecording
        val cmd = if (meetingRecording) "Start meeting scribe" else "Stop meeting scribe"
        uiState = uiState.copy(
            actionFeedback = if (meetingRecording) "Starting Meeting Scribe on PC…" else "Stopping Meeting Scribe…"
        )
        sendPrompt(cmd)
    }

    private fun runSystemCheck() {
        lifecycleScope.launch {
            uiState = uiState.copy(actionFeedback = "Running PC system check…")
            val res = apiClient.runSystemCheck(uiState.serverUrl, uiState.authToken)
            res.onSuccess { summary -> uiState = uiState.copy(actionFeedback = "System Check: $summary") }
                .onFailure { exc -> uiState = uiState.copy(actionFeedback = "System Check failed: ${exc.message}") }
        }
    }

    private fun analyzeCapturedPhoto() {
        val bmp = uiState.capturedBitmap ?: return
        uiState = uiState.copy(isVisionLoading = true, visionReply = "")
        lifecycleScope.launch {
            val b64 = bitmapToJpegBase64(bmp)
            val res = apiClient.askVision(
                rawServerUrl = uiState.serverUrl,
                authToken = uiState.authToken,
                imageBase64 = b64,
                prompt = uiState.visionQuestion
            )
            res.onSuccess { reply ->
                uiState = uiState.copy(visionReply = reply, isVisionLoading = false)
            }.onFailure { exc ->
                uiState = uiState.copy(
                    visionReply = "Vision error: ${exc.message ?: "could not reach PC Brain"}",
                    isVisionLoading = false
                )
            }
        }
    }

    private fun bitmapToJpegBase64(bitmap: Bitmap): String {
        val stream = ByteArrayOutputStream()
        bitmap.compress(Bitmap.CompressFormat.JPEG, 85, stream)
        return Base64.encodeToString(stream.toByteArray(), Base64.NO_WRAP)
    }

    private fun withCameraPermission(onGranted: () -> Unit) {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            onGranted()
        } else {
            pendingCameraAction = onGranted
            cameraPermissionLauncher.launch(Manifest.permission.CAMERA)
        }
    }

    private fun withAudioPermission(onGranted: () -> Unit) {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            onGranted()
        } else {
            pendingAudioAction = onGranted
            audioPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    private fun toggleLiveCoach() {
        if (liveCoachClient.state.value.isActive) {
            liveCoachClient.stop()
            return
        }
        withCameraPermission {
            withAudioPermission {
                liveCoachClient.start(
                    rawServerUrl = uiState.serverUrl,
                    authToken = uiState.authToken,
                    model = uiState.geminiLiveModel,
                    enableMicCapture = true
                )
            }
        }
    }

    private fun observeConnectionForTaskReplay() {
        lifecycleScope.launch {
            JarvisConnectionService.state.collect { connState ->
                if (connState.isConnected && !lastServiceConnected) {
                    flushPendingLaptopTasks()
                }
                lastServiceConnected = connState.isConnected
            }
        }
    }

    private fun flushPendingLaptopTasks() {
        if (uiState.serverUrl.isBlank() || pendingTaskQueue.tasks.value.isEmpty()) return
        lifecycleScope.launch {
            val summary = pendingTaskQueue.replayPendingTasks { task ->
                apiClient.sendCommand(
                    rawServerUrl = uiState.serverUrl,
                    authToken = uiState.authToken,
                    text = task.commandText,
                    sessionId = task.sessionId
                )
            }
            if (summary.completed > 0) {
                uiState = uiState.copy(
                    actionFeedback = "Ran ${summary.completed} queued laptop task(s)."
                )
            }
        }
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED
            ) {
                notificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
    }

    private fun refreshSystemPermissionFlags() {
        val accEnabled = JarvisAccessibilityService.isServiceEnabled(this)
        val notifEnabled = NotificationManagerCompat.getEnabledListenerPackages(this).contains(packageName)
        uiState = uiState.copy(
            accessibilityEnabled = accEnabled,
            notificationShieldEnabled = notifEnabled
        )
    }

    private fun loadLocalModelFromAppStorage() {
        uiState = uiState.copy(localUiError = null)
        val modelFile = LocalModelStorage.resolveModelFile(applicationContext)
        if (modelFile == null) {
            val expectedDir = LocalModelStorage.expectedExternalModelsDir(applicationContext).absolutePath
            uiState = uiState.copy(
                localUiError = "No .litertlm model found. Place ${LocalModelStorage.DEFAULT_MODEL_FILE} in $expectedDir"
            )
            return
        }
        localBrainManager.initializeAsync(modelFile.absolutePath)
            .thenAccept { result ->
                runOnUiThread {
                    result.onFailure { exc ->
                        uiState = uiState.copy(localUiError = exc.message ?: "Failed to load local model.")
                    }
                }
            }
    }

    private fun unregisterNetworkCallbackSafe() {
        networkCallback?.let { cb ->
            try {
                connectivityManager?.unregisterNetworkCallback(cb)
            } catch (_: Exception) {
                // Already unregistered.
            }
        }
        networkCallback = null
    }

    private fun registerNetworkCallbackForAutoSync() {
        if (networkCallback != null) return
        val cm = getSystemService(ConnectivityManager::class.java) ?: return
        connectivityManager = cm
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                val caps = cm.getNetworkCapabilities(network) ?: return
                val hasInternet = caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                val isValidated = caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
                if (hasInternet && isValidated) {
                    lifecycleScope.launch {
                        hybridRouter.refreshConnectivityAndSync()
                        flushPendingLaptopTasks()
                    }
                }
            }

            override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
                val hasInternet = caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                val isValidated = caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
                if (hasInternet && isValidated) {
                    lifecycleScope.launch {
                        hybridRouter.refreshConnectivityAndSync()
                        flushPendingLaptopTasks()
                    }
                }
            }

            override fun onLost(network: Network) {
                lifecycleScope.launch { hybridRouter.refreshConnectivityAndSync() }
            }
        }
        networkCallback = callback
        try {
            cm.registerDefaultNetworkCallback(callback)
        } catch (_: Exception) {
            networkCallback = null
        }
    }

    private fun encryptedPrefs() = EncryptedSharedPreferences.create(
        this,
        "jarvis_secure_prefs",
        MasterKey.Builder(this).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )
}
