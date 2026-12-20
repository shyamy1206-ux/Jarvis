package com.jarvis.agent

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat

/**
 * Foreground service keeping the JARVIS Tailscale WebSocket alive reliably.
 */
class JarvisForegroundService : Service() {

    companion object {
        const val EXTRA_WS_URL = "ws_url"
        const val EXTRA_AUTH_TOKEN = "auth_token"
        const val EXTRA_DEVICE_ID = "device_id"
        private const val CHANNEL_ID = "jarvis_connection_channel"
        private const val NOTIFICATION_ID = 1001

        @Volatile
        var statusListener: ((String) -> Unit)? = null
    }

    private var wsClient: JarvisWebSocketClient? = null

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val wsUrl = intent?.getStringExtra(EXTRA_WS_URL).orEmpty()
        val token = intent?.getStringExtra(EXTRA_AUTH_TOKEN).orEmpty()
        val deviceId = intent?.getStringExtra(EXTRA_DEVICE_ID).orEmpty().ifBlank { "android-phone-main" }

        startForeground(NOTIFICATION_ID, buildNotification("Starting JARVIS Agent..."))

        wsClient?.disconnect()
        if (wsUrl.isNotBlank() && token.isNotBlank()) {
            val executor = AndroidActionExecutor(applicationContext, deviceId)
            wsClient = JarvisWebSocketClient(
                wsUrl = wsUrl,
                authToken = token,
                deviceId = deviceId,
                executor = executor
            ) { status ->
                updateNotification(status)
                statusListener?.invoke(status)
            }
            wsClient?.connect()
            JarvisNotificationService.notificationForwarder = { payload ->
                wsClient?.sendNotificationEvent(payload)
            }
        } else {
            val msg = "Missing WebSocket URL or Bearer token."
            updateNotification(msg)
            statusListener?.invoke(msg)
        }
        return START_STICKY
    }

    override fun onDestroy() {
        JarvisNotificationService.notificationForwarder = null
        wsClient?.disconnect()
        wsClient = null
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                getString(R.string.notification_channel_name),
                NotificationManager.IMPORTANCE_LOW
            )
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(channel)
        }
    }

    private fun buildNotification(text: String): Notification =
        NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("JARVIS Android Agent")
            .setContentText(text)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setOngoing(true)
            .build()

    private fun updateNotification(text: String) {
        val manager = getSystemService(NotificationManager::class.java)
        manager.notify(NOTIFICATION_ID, buildNotification(text))
    }
}
