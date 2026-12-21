package com.jarvis.agent

import android.app.PendingIntent
import android.content.Intent
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService

/**
 * Android Quick Settings pull-down tile for instant one-tap access to JARVIS Voice.
 */
class JarvisQuickSettingsTile : TileService() {

    override fun onStartListening() {
        super.onStartListening()
        qsTile?.let { tile ->
            val connected = JarvisConnectionService.state.value.isConnected
            tile.state = if (connected) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
            tile.label = "Ask JARVIS"
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                tile.subtitle = if (connected) "Connected" else "Tap to ask"
            }
            tile.updateTile()
        }
    }

    override fun onClick() {
        super.onClick()
        JarvisConnectionService.wakeServiceNow(this)
        val intent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            putExtra(MainActivity.EXTRA_START_VOICE, true)
            putExtra(MainActivity.EXTRA_WAKE_SERVICE, true)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            val pi = PendingIntent.getActivity(
                this,
                404,
                intent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )
            startActivityAndCollapse(pi)
        } else {
            @Suppress("DEPRECATION")
            startActivityAndCollapse(intent)
        }
    }
}
