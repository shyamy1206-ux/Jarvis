package com.jarvis.agent

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioManager
import android.media.ToneGenerator
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.Locale

/**
 * Background Foreground Service for single-word "Jarvis" hands-free listening on Android.
 *
 * Uses ONLY microphone + foreground service + notifications permissions.
 * Engine: Continuous low-cost Android SpeechRecognizer fallback checking whole-word "jarvis"
 * with chime suppression where supported (documented in TEST_REPORT.md).
 * Supports:
 * - Pause style:      "Jarvis" -> chime -> speak command -> ~1.3s silence auto-sends
 * - One-breath style: "Jarvis, what time is it?" -> strips "Jarvis" -> sends directly
 * - Echo guard:       pauses while TTS / Sarvam audio plays, resumes ~0.5s after finish
 */
class JarvisWakeWordService : Service() {

    companion object {
        private const val TAG = "JarvisWakeWord"
        private const val CHANNEL_ID = "jarvis_wakeword_channel"
        private const val NOTIFICATION_ID = 1002

        const val ACTION_START = "com.jarvis.agent.wake.START"
        const val ACTION_PAUSE_TOGGLE = "com.jarvis.agent.wake.PAUSE_TOGGLE"
        const val ACTION_STOP = "com.jarvis.agent.wake.STOP"

        private val _wakeState = MutableStateFlow(JarvisWakeState.PAUSED)
        val wakeState: StateFlow<JarvisWakeState> = _wakeState.asStateFlow()

        private val _isPaused = MutableStateFlow(false)
        val isPaused: StateFlow<Boolean> = _isPaused.asStateFlow()

        @Volatile
        var onCommandRecognized: ((String) -> Unit)? = null

        @Volatile
        private var activeInstance: JarvisWakeWordService? = null

        fun notifySpeakingStarted() {
            activeInstance?.handleSpeakingStarted()
        }

        fun notifySpeakingFinished() {
            activeInstance?.handleSpeakingFinished()
        }

        fun notifyTurnComplete() {
            activeInstance?.handleTurnComplete()
        }

        fun start(context: Context) {
            if (ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED
            ) {
                return
            }
            val intent = Intent(context, JarvisWakeWordService::class.java).apply {
                action = ACTION_START
            }
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            } catch (exc: Exception) {
                Log.w(TAG, "Unable to start wake-word foreground service: ${exc.message}")
            }
        }

        fun stop(context: Context) {
            val intent = Intent(context, JarvisWakeWordService::class.java).apply {
                action = ACTION_STOP
            }
            try {
                context.startService(intent)
            } catch (_: Exception) {
            }
        }
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private val stateMachine = JarvisWakeWordStateMachine(echoCooldownMs = 500L, silenceTimeoutMs = 1300L)
    private var recognizer: SpeechRecognizer? = null
    private var audioManager: AudioManager? = null
    private var isListeningCycleActive = false
    private var destroyed = false
    private var restartDelayMs = 250L
    private var awaitingCommandTimeoutRunnable: Runnable? = null
    private var echoResumeRunnable: Runnable? = null

    override fun onCreate() {
        super.onCreate()
        activeInstance = this
        audioManager = getSystemService(AudioManager::class.java)
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopListeningLoop()
                stateMachine.setEnabled(false)
                publishState(JarvisWakeState.PAUSED)
                _isPaused.value = true
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }

            ACTION_PAUSE_TOGGLE -> {
                val nextPaused = !_isPaused.value
                _isPaused.value = nextPaused
                if (nextPaused) {
                    stateMachine.setEnabled(false)
                    stopListeningLoop()
                    publishState(JarvisWakeState.PAUSED)
                } else {
                    stateMachine.setEnabled(true)
                    publishState(JarvisWakeState.WAITING)
                    scheduleRestart(150L)
                }
                startForeground(NOTIFICATION_ID, buildNotification())
                return START_STICKY
            }

            else -> {
                if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
                    != PackageManager.PERMISSION_GRANTED
                ) {
                    publishState(JarvisWakeState.PAUSED)
                    stopSelf()
                    return START_NOT_STICKY
                }
                _isPaused.value = false
                stateMachine.setEnabled(true)
                startForeground(NOTIFICATION_ID, buildNotification())
                publishState(JarvisWakeState.WAITING)
                scheduleRestart(200L)
                return START_STICKY
            }
        }
    }

    override fun onDestroy() {
        destroyed = true
        activeInstance = null
        mainHandler.removeCallbacksAndMessages(null)
        stopListeningLoop()
        publishState(JarvisWakeState.PAUSED)
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun handleSpeakingStarted() {
        mainHandler.post {
            echoResumeRunnable?.let { mainHandler.removeCallbacks(it) }
            stateMachine.onSpeakingStarted()
            stopListeningLoop()
            publishState(JarvisWakeState.SPEAKING)
        }
    }

    private fun handleSpeakingFinished() {
        mainHandler.post {
            val now = SystemClock.elapsedRealtime()
            stateMachine.onSpeakingFinished(now)
            echoResumeRunnable?.let { mainHandler.removeCallbacks(it) }
            val r = Runnable {
                val cur = SystemClock.elapsedRealtime()
                val next = stateMachine.pollEchoResume(cur)
                publishState(next)
                if (next == JarvisWakeState.WAITING && !_isPaused.value && !destroyed) {
                    scheduleRestart(50L)
                }
            }
            echoResumeRunnable = r
            mainHandler.postDelayed(r, stateMachine.echoCooldownMs)
        }
    }

    private fun handleTurnComplete() {
        mainHandler.post {
            val next = stateMachine.onTurnComplete(SystemClock.elapsedRealtime())
            publishState(next)
            if (next == JarvisWakeState.WAITING && !_isPaused.value && !destroyed) {
                scheduleRestart(150L)
            }
        }
    }

    private fun publishState(newState: JarvisWakeState) {
        _wakeState.value = newState
        updateNotification()
    }

    private fun scheduleRestart(delayMs: Long) {
        if (destroyed || _isPaused.value) return
        mainHandler.postDelayed({
            if (!destroyed && !_isPaused.value && !stateMachine.isEchoGuarded(SystemClock.elapsedRealtime())) {
                startSingleListeningCycle()
            }
        }, delayMs)
    }

    private fun startSingleListeningCycle() {
        if (destroyed || isListeningCycleActive) return
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            Log.w(TAG, "SpeechRecognizer unavailable on this device.")
            publishState(JarvisWakeState.PAUSED)
            return
        }

        try {
            if (recognizer == null) {
                recognizer = SpeechRecognizer.createSpeechRecognizer(this).apply {
                    setRecognitionListener(createRecognitionListener())
                }
            }
            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(
                    RecognizerIntent.EXTRA_LANGUAGE,
                    if (stateMachine.state == JarvisWakeState.LISTENING) Locale.getDefault().toLanguageTag() else "en-IN"
                )
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
                putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, stateMachine.silenceTimeoutMs)
                putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, stateMachine.silenceTimeoutMs)
                putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, stateMachine.state != JarvisWakeState.LISTENING)
            }
            suppressSystemBeep(true)
            isListeningCycleActive = true
            recognizer?.startListening(intent)
        } catch (exc: Exception) {
            isListeningCycleActive = false
            suppressSystemBeep(false)
            Log.w(TAG, "SpeechRecognizer start failed: ${exc.message}")
            scheduleRestart(800L)
        }
    }

    private fun stopListeningLoop() {
        isListeningCycleActive = false
        awaitingCommandTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
        try {
            recognizer?.cancel()
            recognizer?.destroy()
        } catch (_: Exception) {
        }
        recognizer = null
        suppressSystemBeep(false)
    }

    private fun createRecognitionListener(): RecognitionListener = object : RecognitionListener {
        override fun onReadyForSpeech(params: Bundle?) {
            restartDelayMs = 250L
            // Restore beep shortly after mic opens so user hears TTS/media normally
            mainHandler.postDelayed({ suppressSystemBeep(false) }, 350L)
        }

        override fun onBeginningOfSpeech() {}
        override fun onRmsChanged(rmsdB: Float) {}
        override fun onBufferReceived(buffer: ByteArray?) {}
        override fun onEndOfSpeech() {
            isListeningCycleActive = false
        }

        override fun onError(error: Int) {
            isListeningCycleActive = false
            suppressSystemBeep(false)
            if (destroyed || _isPaused.value || stateMachine.isEchoGuarded(SystemClock.elapsedRealtime())) {
                return
            }
            // If waiting for follow-up command and silence hit, return cleanly to WAITING
            if (stateMachine.state == JarvisWakeState.LISTENING &&
                (error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT)
            ) {
                stateMachine.onTurnComplete(SystemClock.elapsedRealtime())
                publishState(stateMachine.state)
            }
            val backoff = when (error) {
                SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> 900L
                SpeechRecognizer.ERROR_AUDIO -> 1000L
                else -> restartDelayMs
            }
            restartDelayMs = (restartDelayMs * 1.3).toLong().coerceAtMost(1500L)
            scheduleRestart(backoff)
        }

        override fun onResults(results: Bundle?) {
            isListeningCycleActive = false
            suppressSystemBeep(false)
            val best = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                ?.firstOrNull()
                ?.trim()
                .orEmpty()
            handleTranscript(best)
        }

        override fun onPartialResults(partialResults: Bundle?) {
            if (stateMachine.state != JarvisWakeState.WAITING) return
            val best = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                ?.firstOrNull()
                ?.trim()
                .orEmpty()
            // Fast wake hint on pause style when user says ONLY "Jarvis"
            if (best.equals("jarvis", ignoreCase = true)) {
                playSoftChime()
            }
        }

        override fun onEvent(eventType: Int, params: Bundle?) {}
    }

    private fun handleTranscript(transcript: String) {
        if (transcript.isNotEmpty()) {
            val action = stateMachine.handleTranscript(transcript, SystemClock.elapsedRealtime())
            when (action) {
                is WakeAction.Ignore -> {
                    publishState(stateMachine.state)
                }

                is WakeAction.AwaitCommand -> {
                    playSoftChime()
                    publishState(JarvisWakeState.LISTENING)
                    awaitingCommandTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
                    val timeout = Runnable {
                        if (stateMachine.state == JarvisWakeState.LISTENING) {
                            stateMachine.onTurnComplete(SystemClock.elapsedRealtime())
                            publishState(stateMachine.state)
                        }
                    }
                    awaitingCommandTimeoutRunnable = timeout
                    mainHandler.postDelayed(timeout, 7500L)
                }

                is WakeAction.DispatchText -> {
                    awaitingCommandTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
                    playSoftChime()
                    publishState(JarvisWakeState.THINKING)
                    onCommandRecognized?.invoke(action.command)
                    return
                }
            }
        }
        if (!_isPaused.value && !destroyed && !stateMachine.isEchoGuarded(SystemClock.elapsedRealtime())) {
            scheduleRestart(180L)
        }
    }

    private fun playSoftChime() {
        try {
            val tone = ToneGenerator(AudioManager.STREAM_NOTIFICATION, 35)
            tone.startTone(ToneGenerator.TONE_PROP_BEEP, 85)
            mainHandler.postDelayed({
                try {
                    tone.release()
                } catch (_: Exception) {
                }
            }, 150L)
        } catch (_: Exception) {
        }
    }

    @Suppress("DEPRECATION")
    private fun suppressSystemBeep(mute: Boolean) {
        try {
            val am = audioManager ?: return
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                val dir = if (mute) AudioManager.ADJUST_MUTE else AudioManager.ADJUST_UNMUTE
                am.adjustStreamVolume(AudioManager.STREAM_SYSTEM, dir, 0)
            }
        } catch (_: Exception) {
            // Device policy may restrict stream muting; safe to ignore.
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "J.A.R.V.I.S. Hands-Free Wake Word",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Ongoing microphone indicator for hands-free \"Jarvis\" listening."
                setShowBadge(false)
            }
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }

    private fun buildNotification(): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val contentPending = PendingIntent.getActivity(
            this, 0, openIntent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val pauseIntent = Intent(this, JarvisWakeWordService::class.java).apply {
            action = ACTION_PAUSE_TOGGLE
        }
        val pausePending = PendingIntent.getService(
            this, 1, pauseIntent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val text = if (_isPaused.value) {
            "Mic paused — tap Resume to listen for \"Jarvis\""
        } else {
            "J.A.R.V.I.S. — Listening for \"Jarvis\""
        }
        val actionLabel = if (_isPaused.value) "Resume" else "Pause"

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle(if (_isPaused.value) "J.A.R.V.I.S. — Mic Paused" else "J.A.R.V.I.S. — Listening for \"Jarvis\"")
            .setContentText(text)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setOngoing(true)
            .setSilent(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(contentPending)
            .addAction(0, actionLabel, pausePending)
            .build()
    }

    private fun updateNotification() {
        try {
            getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, buildNotification())
        } catch (_: Exception) {
        }
    }
}
