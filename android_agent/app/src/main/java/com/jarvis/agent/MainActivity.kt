package com.jarvis.agent

import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkRequest
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import androidx.lifecycle.lifecycleScope
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/**
 * Configuration UI for JARVIS Android Agent.
 * Stores the Tailscale WebSocket URL and Bearer token inside EncryptedSharedPreferences.
 */
class MainActivity : AppCompatActivity() {

    private lateinit var wsUrlInput: EditText
    private lateinit var tokenInput: EditText
    private lateinit var deviceIdInput: EditText
    private lateinit var macAddressInput: EditText
    private lateinit var broadcastIpInput: EditText
    private lateinit var pauseToggleButton: Button
    private lateinit var statusText: TextView
    private var isPaused: Boolean = false

    // Milestone 30: On-device LiteRT-LM manager + automatic Online/Offline HybridRouter
    private lateinit var localBrainManager: LocalBrainManager
    private lateinit var hybridRouter: HybridRouter
    private var connectivityManager: ConnectivityManager? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private var replyTextState by mutableStateOf("")
    private var isStreamingState by mutableStateOf(false)
    private var localUiErrorState by mutableStateOf<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        wsUrlInput = findViewById(R.id.wsUrlInput)
        tokenInput = findViewById(R.id.tokenInput)
        deviceIdInput = findViewById(R.id.deviceIdInput)
        macAddressInput = findViewById(R.id.macAddressInput)
        broadcastIpInput = findViewById(R.id.broadcastIpInput)
        pauseToggleButton = findViewById(R.id.pauseToggleButton)
        statusText = findViewById(R.id.statusText)

        val prefs = encryptedPrefs()
        wsUrlInput.setText(prefs.getString("ws_url", BuildConfig.DEFAULT_WS_URL))
        tokenInput.setText(prefs.getString("auth_token", ""))
        deviceIdInput.setText(prefs.getString("device_id", "android-phone-main"))
        macAddressInput.setText(prefs.getString("pc_mac", ""))
        broadcastIpInput.setText(prefs.getString("broadcast_ip", "255.255.255.255"))
        isPaused = prefs.getBoolean("team_paused", false)
        pauseToggleButton.text = if (isPaused) "Resume Team Requests" else "Pause Team Requests"

        pauseToggleButton.setOnClickListener {
            isPaused = !isPaused
            prefs.edit().putBoolean("team_paused", isPaused).apply()
            pauseToggleButton.text = if (isPaused) "Resume Team Requests" else "Pause Team Requests"
            notifyServerPauseState(
                wsUrl = wsUrlInput.text.toString().trim(),
                token = tokenInput.text.toString().trim(),
                deviceId = deviceIdInput.text.toString().trim().ifBlank { "android-phone-main" },
                paused = isPaused
            )
        }

        JarvisForegroundService.statusListener = { status ->
            runOnUiThread { statusText.text = "Status: $status" }
        }

        findViewById<Button>(R.id.emergencyStopButton).setOnClickListener {
            triggerRobotEmergencyStop(
                wsUrl = wsUrlInput.text.toString().trim(),
                token = tokenInput.text.toString().trim()
            )
        }

        findViewById<Button>(R.id.wakePcButton).setOnClickListener {
            val mac = macAddressInput.text.toString().trim()
            val broadcastIp = broadcastIpInput.text.toString().trim().ifBlank { "255.255.255.255" }
            val wsUrl = wsUrlInput.text.toString().trim()
            prefs.edit()
                .putString("pc_mac", mac)
                .putString("broadcast_ip", broadcastIp)
                .apply()
            wake_laptop(mac, broadcastIp, wsUrl)
        }

        findViewById<Button>(R.id.connectButton).setOnClickListener {
            val wsUrl = wsUrlInput.text.toString().trim()
            val token = tokenInput.text.toString().trim()
            val deviceId = deviceIdInput.text.toString().trim().ifBlank { "android-phone-main" }

            prefs.edit()
                .putString("ws_url", wsUrl)
                .putString("auth_token", token)
                .putString("device_id", deviceId)
                .apply()

            val intent = Intent(this, JarvisForegroundService::class.java).apply {
                putExtra(JarvisForegroundService.EXTRA_WS_URL, wsUrl)
                putExtra(JarvisForegroundService.EXTRA_AUTH_TOKEN, token)
                putExtra(JarvisForegroundService.EXTRA_DEVICE_ID, deviceId)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent)
            } else {
                startService(intent)
            }
        }

        findViewById<Button>(R.id.disconnectButton).setOnClickListener {
            stopService(Intent(this, JarvisForegroundService::class.java))
            statusText.text = "Status: Disconnected"
        }

        findViewById<Button>(R.id.accessibilityButton).setOnClickListener {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        }

        setupMilestone30OfflineBrain()
    }

    private fun setupMilestone30OfflineBrain() {
        localBrainManager = LocalBrainManager(preferGpu = true)
        val noteStore = SharedPreferencesOfflineNoteStore(applicationContext)
        val laptopClient = HttpLaptopBrainClient(
            wsUrlProvider = { wsUrlInput.text.toString().trim() },
            authTokenProvider = { tokenInput.text.toString().trim() },
            deviceIdProvider = { deviceIdInput.text.toString().trim().ifBlank { "android-phone-main" } }
        )
        val actionHandler = AndroidOfflineActionHandler(
            context = applicationContext,
            deviceId = deviceIdInput.text.toString().trim().ifBlank { "android-phone-main" }
        )
        hybridRouter = HybridRouter(
            laptopClient = laptopClient,
            localBrainClient = LocalBrainManagerClientAdapter(localBrainManager),
            offlineActionHandler = actionHandler,
            noteStore = noteStore,
            hasNetworkProvider = { isDeviceNetworkAvailable(applicationContext) }
        )

        val composeView = findViewById<ComposeView>(R.id.offlineBrainComposeView)
        composeView.setContent {
            MaterialTheme {
                val hybridState by hybridRouter.uiState.collectAsState()
                val engineState by localBrainManager.state.collectAsState()
                val activeModelPath by localBrainManager.activeModelPath.collectAsState()
                val activeBackend by localBrainManager.activeBackend.collectAsState()
                val engineError by localBrainManager.lastError.collectAsState()

                OfflineBrainPanel(
                    hybridState = hybridState,
                    engineState = engineState,
                    activeModelPath = activeModelPath,
                    activeBackend = activeBackend,
                    lastError = localUiErrorState ?: engineError,
                    replyText = replyTextState,
                    isStreaming = isStreamingState,
                    onLoadModel = { loadLocalModelFromAppStorage() },
                    onRefreshMode = {
                        lifecycleScope.launch {
                            localUiErrorState = null
                            hybridRouter.refreshConnectivityAndSync()
                        }
                    },
                    onSyncNotes = {
                        lifecycleScope.launch {
                            localUiErrorState = null
                            hybridRouter.syncPendingNotes()
                        }
                    },
                    onSendPrompt = { prompt -> sendHybridPrompt(prompt) },
                    onCancelReply = { hybridRouter.cancelActiveReply() },
                    onQuickAction = { actionPrompt -> sendHybridPrompt(actionPrompt) }
                )
            }
        }

        // Initial connectivity probe + auto-sync if laptop is already reachable.
        lifecycleScope.launch {
            hybridRouter.refreshConnectivityAndSync()
        }
        registerNetworkCallbackForAutoSync()
    }

    private fun loadLocalModelFromAppStorage() {
        localUiErrorState = null
        val modelFile = LocalModelStorage.resolveModelFile(applicationContext)
        if (modelFile == null) {
            val expectedDir = LocalModelStorage.expectedExternalModelsDir(applicationContext).absolutePath
            localUiErrorState = "No .litertlm model found. Push ${LocalModelStorage.DEFAULT_MODEL_FILE} " +
                "or ${LocalModelStorage.FALLBACK_MODEL_FILE} to $expectedDir"
            return
        }
        localBrainManager.initializeAsync(modelFile.absolutePath)
            .thenAccept { result ->
                runOnUiThread {
                    result.onFailure { exc ->
                        localUiErrorState = exc.message ?: "Failed to load local model."
                    }
                }
            }
    }

    private fun sendHybridPrompt(prompt: String) {
        localUiErrorState = null
        replyTextState = ""
        isStreamingState = true
        lifecycleScope.launch {
            try {
                val outcome = hybridRouter.routeCommand(
                    text = prompt,
                    sessionId = deviceIdInput.text.toString().trim().ifBlank { "android-phone-main" },
                    onToken = { _, accumulated ->
                        runOnUiThread { replyTextState = accumulated }
                    }
                )
                runOnUiThread {
                    if (outcome.error != null) {
                        localUiErrorState = outcome.error
                    }
                    if (outcome.replyText.isNotBlank()) {
                        replyTextState = outcome.replyText
                    }
                }
            } finally {
                runOnUiThread { isStreamingState = false }
            }
        }
    }

    private fun registerNetworkCallbackForAutoSync() {
        val cm = getSystemService(ConnectivityManager::class.java) ?: return
        connectivityManager = cm
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                lifecycleScope.launch {
                    hybridRouter.refreshConnectivityAndSync()
                }
            }

            override fun onLost(network: Network) {
                lifecycleScope.launch {
                    hybridRouter.refreshConnectivityAndSync()
                }
            }
        }
        networkCallback = callback
        try {
            cm.registerNetworkCallback(NetworkRequest.Builder().build(), callback)
        } catch (_: Exception) {
            // Gracefully ignore if platform restricts background network callback registration.
        }
    }

    override fun onDestroy() {
        JarvisForegroundService.statusListener = null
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

    private fun wake_laptop(macAddress: String, broadcastIp: String, wsUrl: String) {
        val hex = macAddress.replace(Regex("[^0-9a-fA-F]"), "")
        if (hex.length != 12) {
            statusText.text = "Status: Invalid PC MAC address."
            return
        }
        statusText.text = "Status: Sending Wake-on-LAN packet..."
        thread {
            try {
                val macBytes = ByteArray(6) { i ->
                    hex.substring(i * 2, i * 2 + 2).toInt(16).toByte()
                }
                val packet = ByteArray(102)
                for (i in 0 until 6) packet[i] = 0xFF.toByte()
                for (r in 0 until 16) {
                    System.arraycopy(macBytes, 0, packet, 6 + r * 6, 6)
                }

                DatagramSocket().use { socket ->
                    socket.broadcast = true
                    val addr = InetAddress.getByName(broadcastIp)
                    socket.send(DatagramPacket(packet, packet.size, addr, 9))
                }

                val healthUrl = buildHealthUrl(wsUrl)
                if (healthUrl == null) {
                    runOnUiThread { statusText.text = "Status: Wake packet sent (set Brain WS URL to verify)." }
                    return@thread
                }

                val http = OkHttpClient.Builder()
                    .connectTimeout(2, TimeUnit.SECONDS)
                    .readTimeout(2, TimeUnit.SECONDS)
                    .build()
                val deadline = System.currentTimeMillis() + 30_000L
                while (System.currentTimeMillis() < deadline) {
                    try {
                        val req = Request.Builder().url(healthUrl).build()
                        http.newCall(req).execute().use { resp ->
                            if (resp.isSuccessful && (resp.body?.string()?.contains("\"ok\"") == true)) {
                                runOnUiThread { statusText.text = "Status: PC Online." }
                                return@thread
                            }
                        }
                    } catch (_: Exception) {
                        // Laptop still booting
                    }
                    Thread.sleep(1500L)
                }
                runOnUiThread { statusText.text = "Status: Wake packet sent; PC did not answer /health yet." }
            } catch (exc: Exception) {
                runOnUiThread { statusText.text = "Status: Wake failed: ${exc.message}" }
            }
        }
    }

    private fun showConsentDialog(
        requesterName: String,
        actionDescription: String,
        onDecision: (Boolean) -> Unit
    ) {
        var decided = false
        val handler = Handler(Looper.getMainLooper())
        val dialog = AlertDialog.Builder(this)
            .setTitle("JARVIS Roommate Request")
            .setMessage("$requesterName wants to:\n\n$actionDescription\n\nAuto-denies in 30 seconds.")
            .setCancelable(false)
            .setPositiveButton("Allow") { _, _ ->
                if (!decided) {
                    decided = true
                    handler.removeCallbacksAndMessages(null)
                    onDecision(true)
                }
            }
            .setNegativeButton("Deny") { _, _ ->
                if (!decided) {
                    decided = true
                    handler.removeCallbacksAndMessages(null)
                    onDecision(false)
                }
            }
            .create()
        dialog.show()
        handler.postDelayed({
            if (!decided) {
                decided = true
                dialog.dismiss()
                onDecision(false)
            }
        }, 30_000L)
    }

    private fun triggerRobotEmergencyStop(wsUrl: String, token: String) {
        statusText.text = "Status: EMERGENCY STOP SENT!"
        val base = buildHttpBase(wsUrl) ?: run {
            statusText.text = "Status: Set Brain WS URL to send E-Stop."
            return
        }
        thread {
            try {
                val client = OkHttpClient.Builder()
                    .connectTimeout(2, TimeUnit.SECONDS)
                    .readTimeout(2, TimeUnit.SECONDS)
                    .build()
                val body = """{"reason":"Android red EMERGENCY STOP button tapped","source":"android"}"""
                    .toRequestBody("application/json".toMediaType())
                val reqBuilder = Request.Builder()
                    .url("$base/api/robot/emergency-stop")
                    .post(body)
                if (token.isNotBlank()) {
                    reqBuilder.addHeader("Authorization", "Bearer $token")
                }
                client.newCall(reqBuilder.build()).execute().use { resp ->
                    runOnUiThread {
                        statusText.text = if (resp.isSuccessful) {
                            "Status: ROBOT E-STOP LATCHED (manual reset required)"
                        } else {
                            "Status: E-Stop HTTP ${resp.code}"
                        }
                    }
                }
            } catch (exc: Exception) {
                runOnUiThread { statusText.text = "Status: E-Stop error: ${exc.message}" }
            }
        }
    }

    private fun notifyServerPauseState(
        wsUrl: String,
        token: String,
        deviceId: String,
        paused: Boolean
    ) {
        val base = buildHttpBase(wsUrl) ?: return
        if (token.isBlank()) {
            statusText.text = if (paused) "Status: Paused (local)" else "Status: Active (local)"
            return
        }
        thread {
            try {
                val client = OkHttpClient.Builder().connectTimeout(3, TimeUnit.SECONDS).build()
                val body = """{"paused": $paused}""".toRequestBody("application/json".toMediaType())
                val req = Request.Builder()
                    .url("$base/team/devices/$deviceId/pause")
                    .addHeader("Authorization", "Bearer $token")
                    .post(body)
                    .build()
                client.newCall(req).execute().use { resp ->
                    runOnUiThread {
                        statusText.text = if (resp.isSuccessful) {
                            if (paused) "Status: Paused (team requests blocked)" else "Status: Active"
                        } else {
                            "Status: Pause update failed (${resp.code})"
                        }
                    }
                }
            } catch (exc: Exception) {
                runOnUiThread { statusText.text = "Status: Pause sync error: ${exc.message}" }
            }
        }
    }

    private fun buildHttpBase(wsUrl: String): String? {
        if (wsUrl.isBlank()) return null
        val httpBase = wsUrl
            .replaceFirst("wss://", "https://")
            .replaceFirst("ws://", "http://")
            .substringBefore("/ws/")
            .trimEnd('/')
        return if (httpBase.startsWith("http")) httpBase else null
    }

    private fun buildHealthUrl(wsUrl: String): String? {
        val base = buildHttpBase(wsUrl) ?: return null
        return "$base/health"
    }

    private fun encryptedPrefs() = EncryptedSharedPreferences.create(
        this,
        "jarvis_secure_prefs",
        MasterKey.Builder(this).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )
}
