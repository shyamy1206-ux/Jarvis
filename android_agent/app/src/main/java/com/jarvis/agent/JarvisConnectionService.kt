package com.jarvis.agent

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Pure-Kotlin battery-awareness rules for JarvisConnectionService (unit-testable on JVM).
 */
object BatteryPolicy {
    const val PING_INTERVAL_SCREEN_ON_SEC = 25L
    const val PING_INTERVAL_SCREEN_OFF_SEC = 120L

    fun shouldPauseBackgroundPolling(
        batterySaverOn: Boolean,
        wakeOverrideActive: Boolean
    ): Boolean = batterySaverOn && !wakeOverrideActive

    fun resolveHeartbeatIntervalSeconds(
        screenOn: Boolean,
        batterySaverOn: Boolean,
        wakeOverrideActive: Boolean = false
    ): Long? {
        if (shouldPauseBackgroundPolling(batterySaverOn, wakeOverrideActive)) {
            return null
        }
        return if (screenOn) PING_INTERVAL_SCREEN_ON_SEC else PING_INTERVAL_SCREEN_OFF_SEC
    }
}

data class ConnectionServiceState(
    val isRunning: Boolean = false,
    val isConnected: Boolean = false,
    val isPaused: Boolean = false,
    val pausedForBatterySaver: Boolean = false,
    val screenOn: Boolean = true,
    val batterySaverOn: Boolean = false,
    val heartbeatIntervalSeconds: Long? = BatteryPolicy.PING_INTERVAL_SCREEN_ON_SEC,
    val statusText: String = "Disconnected",
    val serverUrl: String = ""
)

/**
 * Reliable, battery-friendly foreground service keeping the Android phone linked to JARVIS Brain.
 *
 * - Slows WebSocket heartbeat pings when the screen turns off (25s -> 120s).
 * - Pauses background polling when Android Battery Saver is enabled.
 * - Wakes immediately on Widget, Quick Tile, or Digital Assistant tap via ACTION_WAKE_NOW.
 */
class JarvisConnectionService : Service() {

    companion object {
        const val ACTION_CONNECT = "com.jarvis.agent.action.CONNECT"
        const val ACTION_TOGGLE_PAUSE = "com.jarvis.agent.action.TOGGLE_PAUSE"
        const val ACTION_WAKE_NOW = "com.jarvis.agent.action.WAKE_NOW"
        const val ACTION_STOP = "com.jarvis.agent.action.STOP"

        const val EXTRA_WS_URL = "ws_url"
        const val EXTRA_AUTH_TOKEN = "auth_token"
        const val EXTRA_DEVICE_ID = "device_id"

        private const val CHANNEL_ID = "jarvis_connection_channel"
        private const val NOTIFICATION_ID = 1001

        private val _state = MutableStateFlow(ConnectionServiceState())
        val state: StateFlow<ConnectionServiceState> = _state.asStateFlow()

        @Volatile
        var statusListener: ((String) -> Unit)? = null

        /**
         * Immediately wake the connection service (called from Widget, Quick Tile, or Assistant tap).
         */
        fun wakeServiceNow(context: Context) {
            val intent = Intent(context, JarvisConnectionService::class.java).apply {
                action = ACTION_WAKE_NOW
            }
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            } catch (_: Exception) {
                // Gracefully ignore background-start restrictions; MainActivity launch will also wake.
            }
        }
    }

    private var wsClient: JarvisWebSocketClient? = null
    private var lastWsUrl: String = ""
    private var lastToken: String = ""
    private var lastDeviceId: String = "android-phone-main"
    private var isPaused: Boolean = false
    private var isScreenOn: Boolean = true
    private var isBatterySaverOn: Boolean = false
    private var wakeOverrideActive: Boolean = false
    private var pausedForBatterySaver: Boolean = false
    private var powerReceiverRegistered: Boolean = false

    private val powerStateReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            when (intent?.action) {
                Intent.ACTION_SCREEN_OFF -> {
                    isScreenOn = false
                    applyBatteryPolicy()
                }
                Intent.ACTION_SCREEN_ON -> {
                    isScreenOn = true
                    applyBatteryPolicy()
                }
                PowerManager.ACTION_POWER_SAVE_MODE_CHANGED -> {
                    val pm = getSystemService(PowerManager::class.java)
                    isBatterySaverOn = pm?.isPowerSaveMode == true
                    if (!isBatterySaverOn) {
                        wakeOverrideActive = false
                    }
                    applyBatteryPolicy()
                }
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        val pm = getSystemService(PowerManager::class.java)
        isScreenOn = pm?.isInteractive ?: true
        isBatterySaverOn = pm?.isPowerSaveMode ?: false
        registerPowerReceiver()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                disconnectInternal()
                isPaused = false
                pausedForBatterySaver = false
                wakeOverrideActive = false
                _state.value = ConnectionServiceState(
                    isRunning = false,
                    isConnected = false,
                    isPaused = false,
                    pausedForBatterySaver = false,
                    screenOn = isScreenOn,
                    batterySaverOn = isBatterySaverOn,
                    heartbeatIntervalSeconds = null,
                    statusText = "Disconnected",
                    serverUrl = lastWsUrl
                )
                statusListener?.invoke("Disconnected")
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }

            ACTION_TOGGLE_PAUSE -> {
                isPaused = !isPaused
                if (isPaused) {
                    wakeOverrideActive = false
                    disconnectInternal()
                    val msg = "Jarvis Paused"
                    updateState(isRunning = true, isConnected = false, isPaused = true, status = msg)
                    startForeground(NOTIFICATION_ID, buildNotification(msg))
                } else {
                    wakeOverrideActive = true
                    pausedForBatterySaver = false
                    startForeground(NOTIFICATION_ID, buildNotification("Reconnecting to PC..."))
                    connectInternal(lastWsUrl, lastToken, lastDeviceId)
                }
                return START_STICKY
            }

            ACTION_WAKE_NOW -> {
                isPaused = false
                pausedForBatterySaver = false
                wakeOverrideActive = true
                startForeground(NOTIFICATION_ID, buildNotification("Waking Jarvis connection..."))
                if (lastWsUrl.isNotBlank() && lastToken.isNotBlank()) {
                    connectInternal(lastWsUrl, lastToken, lastDeviceId)
                } else {
                    updateState(
                        isRunning = true,
                        isConnected = false,
                        isPaused = false,
                        status = "Ready (open app to pair)"
                    )
                }
                return START_STICKY
            }

            else -> {
                val wsUrl = intent?.getStringExtra(EXTRA_WS_URL).orEmpty().trim()
                val token = intent?.getStringExtra(EXTRA_AUTH_TOKEN).orEmpty().trim()
                val deviceId = intent?.getStringExtra(EXTRA_DEVICE_ID).orEmpty().ifBlank { "android-phone-main" }

                if (wsUrl.isNotBlank()) lastWsUrl = wsUrl
                if (token.isNotBlank()) lastToken = token
                lastDeviceId = deviceId
                isPaused = false
                wakeOverrideActive = true
                pausedForBatterySaver = false

                startForeground(NOTIFICATION_ID, buildNotification("Connecting to Windows PC..."))
                connectInternal(lastWsUrl, lastToken, lastDeviceId)
                return START_STICKY
            }
        }
    }

    override fun onDestroy() {
        unregisterPowerReceiver()
        disconnectInternal()
        _state.value = ConnectionServiceState(
            isRunning = false,
            isConnected = false,
            isPaused = false,
            pausedForBatterySaver = false,
            screenOn = isScreenOn,
            batterySaverOn = isBatterySaverOn,
            heartbeatIntervalSeconds = null,
            statusText = "Disconnected",
            serverUrl = lastWsUrl
        )
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun registerPowerReceiver() {
        if (powerReceiverRegistered) return
        val filter = IntentFilter().apply {
            addAction(Intent.ACTION_SCREEN_ON)
            addAction(Intent.ACTION_SCREEN_OFF)
            addAction(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED)
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                registerReceiver(powerStateReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
            } else {
                registerReceiver(powerStateReceiver, filter)
            }
            powerReceiverRegistered = true
        } catch (_: Exception) {
            powerReceiverRegistered = false
        }
    }

    private fun unregisterPowerReceiver() {
        if (!powerReceiverRegistered) return
        try {
            unregisterReceiver(powerStateReceiver)
        } catch (_: Exception) {
        }
        powerReceiverRegistered = false
    }

    private fun applyBatteryPolicy() {
        if (isPaused) return
        val nextInterval = BatteryPolicy.resolveHeartbeatIntervalSeconds(
            screenOn = isScreenOn,
            batterySaverOn = isBatterySaverOn,
            wakeOverrideActive = wakeOverrideActive
        )
        if (nextInterval == null) {
            pausedForBatterySaver = true
            wsClient?.pauseForBatterySaver()
            val msg = "Paused (Battery Saver — tap Widget/Tile to wake)"
            updateState(isRunning = true, isConnected = false, isPaused = false, status = msg)
            updateNotification(msg)
            return
        }

        if (pausedForBatterySaver) {
            pausedForBatterySaver = false
            connectInternal(lastWsUrl, lastToken, lastDeviceId)
            return
        }

        wsClient?.updatePingIntervalSeconds(nextInterval)
        updateState(
            isRunning = _state.value.isRunning,
            isConnected = _state.value.isConnected,
            isPaused = isPaused,
            status = _state.value.statusText
        )
    }

    private fun connectInternal(wsUrl: String, token: String, deviceId: String) {
        disconnectInternal()
        if (wsUrl.isBlank() || token.isBlank()) {
            val msg = "Pair with PC in Settings to connect."
            updateState(isRunning = true, isConnected = false, isPaused = false, status = msg)
            updateNotification(msg)
            return
        }

        val interval = BatteryPolicy.resolveHeartbeatIntervalSeconds(
            screenOn = isScreenOn,
            batterySaverOn = isBatterySaverOn,
            wakeOverrideActive = wakeOverrideActive
        )
        if (interval == null) {
            pausedForBatterySaver = true
            val msg = "Paused (Battery Saver — tap Widget/Tile to wake)"
            updateState(isRunning = true, isConnected = false, isPaused = false, status = msg)
            updateNotification(msg)
            return
        }

        val executor = AndroidActionExecutor(applicationContext, deviceId)
        wsClient = JarvisWebSocketClient(
            wsUrl = wsUrl,
            authToken = token,
            deviceId = deviceId,
            executor = executor,
            initialPingIntervalSeconds = interval
        ) { status ->
            val connected = status.startsWith("Connected") || status.startsWith("Registered")
            val display = if (connected) {
                if (isScreenOn) "Jarvis Connected" else "Jarvis Connected (eco heartbeat)"
            } else {
                status
            }
            updateState(isRunning = true, isConnected = connected, isPaused = false, status = status)
            updateNotification(display)
        }
        wsClient?.connect()
        JarvisNotificationService.notificationForwarder = { payload ->
            if (!isPaused && !pausedForBatterySaver) {
                wsClient?.sendNotificationEvent(payload)
            }
        }
    }

    private fun disconnectInternal() {
        JarvisNotificationService.notificationForwarder = null
        wsClient?.disconnect()
        wsClient = null
    }

    private fun updateState(
        isRunning: Boolean,
        isConnected: Boolean,
        isPaused: Boolean,
        status: String
    ) {
        val interval = if (isPaused || pausedForBatterySaver) {
            null
        } else {
            BatteryPolicy.resolveHeartbeatIntervalSeconds(isScreenOn, isBatterySaverOn, wakeOverrideActive)
        }
        _state.value = ConnectionServiceState(
            isRunning = isRunning,
            isConnected = isConnected,
            isPaused = isPaused,
            pausedForBatterySaver = pausedForBatterySaver,
            screenOn = isScreenOn,
            batterySaverOn = isBatterySaverOn,
            heartbeatIntervalSeconds = interval,
            statusText = status,
            serverUrl = lastWsUrl
        )
        statusListener?.invoke(status)
        JarvisForegroundService.statusListener?.invoke(status)
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                getString(R.string.notification_channel_name),
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = getString(R.string.notification_channel_desc)
                setShowBadge(false)
            }
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(channel)
        }
    }

    private fun buildNotification(text: String): Notification {
        val openAppIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val contentPending = PendingIntent.getActivity(
            this,
            0,
            openAppIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val pauseIntent = Intent(this, JarvisConnectionService::class.java).apply {
            action = ACTION_TOGGLE_PAUSE
        }
        val pausePending = PendingIntent.getService(
            this,
            1,
            pauseIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val stopIntent = Intent(this, JarvisConnectionService::class.java).apply {
            action = ACTION_STOP
        }
        val stopPending = PendingIntent.getService(
            this,
            2,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val pauseLabel = if (isPaused || pausedForBatterySaver) "Resume" else "Pause"
        val title = when {
            isPaused -> "Jarvis Paused"
            pausedForBatterySaver -> "Jarvis (Battery Saver)"
            _state.value.isConnected -> "Jarvis Connected"
            else -> "JARVIS"
        }

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle(title)
            .setContentText(text)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setOngoing(true)
            .setSilent(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(contentPending)
            .addAction(0, pauseLabel, pausePending)
            .addAction(0, "Stop", stopPending)
            .build()
    }

    private fun updateNotification(text: String) {
        val manager = getSystemService(NotificationManager::class.java)
        manager.notify(NOTIFICATION_ID, buildNotification(text))
    }
}
