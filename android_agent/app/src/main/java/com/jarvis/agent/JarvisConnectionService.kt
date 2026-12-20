package com.jarvis.agent

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

data class ConnectionServiceState(
    val isRunning: Boolean = false,
    val isConnected: Boolean = false,
    val isPaused: Boolean = false,
    val statusText: String = "Disconnected",
    val serverUrl: String = ""
)

/**
 * Reliable foreground service keeping the Android phone linked to JARVIS Brain on Windows.
 *
 * Displays a quiet persistent notification ("Jarvis Connected" / "Jarvis Paused")
 * with one-tap **Pause/Resume** and **Stop** actions so battery optimization does not kill it.
 */
class JarvisConnectionService : Service() {

    companion object {
        const val ACTION_CONNECT = "com.jarvis.agent.action.CONNECT"
        const val ACTION_TOGGLE_PAUSE = "com.jarvis.agent.action.TOGGLE_PAUSE"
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
    }

    private var wsClient: JarvisWebSocketClient? = null
    private var lastWsUrl: String = ""
    private var lastToken: String = ""
    private var lastDeviceId: String = "android-phone-main"
    private var isPaused: Boolean = false

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                disconnectInternal()
                _state.value = ConnectionServiceState(
                    isRunning = false,
                    isConnected = false,
                    isPaused = false,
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
                    disconnectInternal()
                    val msg = "Jarvis Paused"
                    updateState(isRunning = true, isConnected = false, isPaused = true, status = msg)
                    startForeground(NOTIFICATION_ID, buildNotification(msg))
                } else {
                    startForeground(NOTIFICATION_ID, buildNotification("Reconnecting to PC..."))
                    connectInternal(lastWsUrl, lastToken, lastDeviceId)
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

                startForeground(NOTIFICATION_ID, buildNotification("Connecting to Windows PC..."))
                connectInternal(lastWsUrl, lastToken, lastDeviceId)
                return START_STICKY
            }
        }
    }

    override fun onDestroy() {
        disconnectInternal()
        _state.value = ConnectionServiceState(
            isRunning = false,
            isConnected = false,
            isPaused = false,
            statusText = "Disconnected",
            serverUrl = lastWsUrl
        )
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun connectInternal(wsUrl: String, token: String, deviceId: String) {
        disconnectInternal()
        if (wsUrl.isBlank() || token.isBlank()) {
            val msg = "Pair with PC in Settings to connect."
            updateState(isRunning = true, isConnected = false, isPaused = false, status = msg)
            updateNotification(msg)
            return
        }

        val executor = AndroidActionExecutor(applicationContext, deviceId)
        wsClient = JarvisWebSocketClient(
            wsUrl = wsUrl,
            authToken = token,
            deviceId = deviceId,
            executor = executor
        ) { status ->
            val connected = status.startsWith("Connected") || status.startsWith("Registered")
            val display = if (connected) "Jarvis Connected" else status
            updateState(isRunning = true, isConnected = connected, isPaused = false, status = status)
            updateNotification(display)
        }
        wsClient?.connect()
        JarvisNotificationService.notificationForwarder = { payload ->
            if (!isPaused) {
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
        _state.value = ConnectionServiceState(
            isRunning = isRunning,
            isConnected = isConnected,
            isPaused = isPaused,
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

        val pauseLabel = if (isPaused) "Resume" else "Pause"

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle(if (isPaused) "Jarvis Paused" else if (_state.value.isConnected) "Jarvis Connected" else "JARVIS")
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
