package com.jarvis.agent

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkRequest
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.speech.RecognizerIntent
import android.util.Base64
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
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
    }

    private lateinit var apiClient: JarvisApiClient
    private lateinit var localBrainManager: LocalBrainManager
    private lateinit var hybridRouter: HybridRouter
    private var connectivityManager: ConnectivityManager? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private var meetingRecording = false

    private var uiState by mutableStateOf(JarvisMainUiState())
    private var pendingCameraAction: (() -> Unit)? = null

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

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        apiClient = JarvisApiClient()
        val prefs = encryptedPrefs()
        val initialServer = prefs.getString("server_url", "")
            ?.ifBlank { JarvisEndpoints.normalizeHttpBase(BuildConfig.DEFAULT_WS_URL).orEmpty() }
            .orEmpty()
        val initialToken = prefs.getString("auth_token", "").orEmpty()
        val initialDeviceId = prefs.getString("device_id", "android-phone-main").orEmpty()
            .ifBlank { "android-phone-main" }
        val initialMac = prefs.getString("pc_mac", "").orEmpty()
        val initialOfflinePref = prefs.getBoolean("offline_brain_preferred", false)

        uiState = uiState.copy(
            serverUrl = initialServer,
            authToken = initialToken,
            deviceId = initialDeviceId,
            pcMacAddress = initialMac,
            offlineBrainPreferred = initialOfflinePref
        )

        initHybridRouter()
        requestNotificationPermissionIfNeeded()

        setContent {
            val connState by JarvisConnectionService.state.collectAsState()
            val hybridState by hybridRouter.uiState.collectAsState()
            val engineState by localBrainManager.state.collectAsState()
            val activeModelPath by localBrainManager.activeModelPath.collectAsState()
            val activeBackend by localBrainManager.activeBackend.collectAsState()
            val engineError by localBrainManager.lastError.collectAsState()

            val effectiveOrb = when {
                connState.isPaused -> VoiceOrbMode.PAUSED
                uiState.isSendingPrompt -> VoiceOrbMode.THINKING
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
                    orbMode = effectiveOrb
                ),
                onSelectTab = { tab ->
                    uiState = uiState.copy(selectedTab = tab)
                    if (tab == JarvisTab.APPROVALS) {
                        refreshApprovals()
                    }
                },
                onPushToTalk = { startVoiceInput() },
                onSendPrompt = { text -> sendPrompt(text) },
                onCancelReply = { hybridRouter.cancelActiveReply() },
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
                onVisionQuestionChange = { q -> uiState = uiState.copy(visionQuestion = q) },
                onAskVision = { analyzeCapturedPhoto() },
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
                onTogglePauseService = { togglePauseService() },
                onOpenAccessibilitySettings = {
                    startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                },
                onOpenNotificationSettings = {
                    startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
                },
                onToggleOfflineBrain = { enabled ->
                    encryptedPrefs().edit().putBoolean("offline_brain_preferred", enabled).apply()
                    uiState = uiState.copy(offlineBrainPreferred = enabled)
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
        handleLaunchIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleLaunchIntent(intent)
    }

    private fun handleLaunchIntent(launchIntent: Intent?) {
        if (launchIntent == null) return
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

    override fun onResume() {
        super.onResume()
        refreshSystemPermissionFlags()
    }

    override fun onDestroy() {
        networkCallback?.let { cb ->
            try {
                connectivityManager?.unregisterNetworkCallback(cb)
            } catch (_: Exception) {
                // Already unregistered.
            }
        }
        networkCallback = null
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
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_PROMPT, "Speak to Jarvis (English / मराठी / हिंदी)")
        }
        try {
            uiState = uiState.copy(orbMode = VoiceOrbMode.LISTENING)
            speechLauncher.launch(intent)
        } catch (_: Exception) {
            uiState = uiState.copy(
                orbMode = VoiceOrbMode.IDLE,
                localUiError = "Voice recognizer unavailable on this device. Use the text box below."
            )
        }
    }

    private fun sendPrompt(prompt: String) {
        uiState = uiState.copy(
            lastUserTranscript = prompt,
            lastAssistantReply = "",
            localUiError = null,
            isSendingPrompt = true,
            orbMode = VoiceOrbMode.THINKING
        )
        lifecycleScope.launch {
            try {
                if (!uiState.offlineBrainPreferred && uiState.serverUrl.isNotBlank()) {
                    val remote = apiClient.sendCommand(
                        rawServerUrl = uiState.serverUrl,
                        authToken = uiState.authToken,
                        text = prompt,
                        sessionId = uiState.deviceId
                    )
                    if (remote.ok) {
                        uiState = uiState.copy(
                            lastAssistantReply = remote.replyText,
                            lastLanguage = remote.language,
                            localUiError = remote.error,
                            isSendingPrompt = false,
                            orbMode = VoiceOrbMode.IDLE
                        )
                        if (remote.confirmationRequired) {
                            refreshApprovals()
                        }
                        return@launch
                    }
                }

                // Fallback cleanly to HybridRouter / Offline Phone Brain
                val outcome = hybridRouter.routeCommand(
                    text = prompt,
                    sessionId = uiState.deviceId,
                    onToken = { _, accumulated ->
                        runOnUiThread {
                            uiState = uiState.copy(lastAssistantReply = accumulated)
                        }
                    }
                )
                uiState = uiState.copy(
                    lastAssistantReply = outcome.replyText.ifBlank { uiState.lastAssistantReply },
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
        lifecycleScope.launch {
            val res = apiClient.resolveApproval(uiState.serverUrl, uiState.authToken, approvalId, approved)
            res.onSuccess { msg ->
                uiState = uiState.copy(
                    actionFeedback = msg,
                    pendingApprovals = uiState.pendingApprovals.filterNot { it.approvalId == approvalId }
                )
            }.onFailure { exc ->
                uiState = uiState.copy(actionFeedback = exc.message ?: "Approval update failed.")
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
        val enabledServices = Settings.Secure.getString(
            contentResolver,
            Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES
        ).orEmpty()
        val accEnabled = enabledServices.contains(packageName, ignoreCase = true)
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

    private fun registerNetworkCallbackForAutoSync() {
        val cm = getSystemService(ConnectivityManager::class.java) ?: return
        connectivityManager = cm
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                lifecycleScope.launch { hybridRouter.refreshConnectivityAndSync() }
            }

            override fun onLost(network: Network) {
                lifecycleScope.launch { hybridRouter.refreshConnectivityAndSync() }
            }
        }
        networkCallback = callback
        try {
            cm.registerNetworkCallback(NetworkRequest.Builder().build(), callback)
        } catch (_: Exception) {
            // Gracefully ignore if restricted.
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
