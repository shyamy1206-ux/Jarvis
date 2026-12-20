package com.jarvis.agent

import android.annotation.SuppressLint
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.util.Base64
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.concurrent.TimeUnit
import kotlin.math.sqrt

data class LiveCoachState(
    val isActive: Boolean = false,
    val isConnected: Boolean = false,
    val isAssistantSpeaking: Boolean = false,
    val model: String = LiveCoachConfig.DEFAULT_MODEL,
    val statusText: String = "Live Coach off",
    val lastTranscript: String = "",
    val framesSent: Int = 0,
    val audioChunksSent: Int = 0,
    val bargeInCount: Int = 0,
    val error: String? = null
)

/**
 * Shared constants and model/rate-limit helpers for Wave 3 Live 1-FPS Camera Eyes Coach.
 */
object LiveCoachConfig {
    const val DEFAULT_MODEL = "gemini-live-1"
    const val INPUT_SAMPLE_RATE = 16000
    const val OUTPUT_SAMPLE_RATE = 24000
    const val VIDEO_FPS = 1
    const val MIN_FRAME_INTERVAL_MS = 1000L

    private val RETIRED_PREFIXES = listOf("gemini-2.0", "gemini-2.5", "gemini-1.5", "gemini-1.0")

    fun normalizeModel(raw: String?): String {
        val cleaned = raw?.trim().orEmpty()
        if (cleaned.isBlank()) return DEFAULT_MODEL
        val low = cleaned.lowercase()
        val isRetired = RETIRED_PREFIXES.any { low.startsWith(it) } ||
            (low.contains("preview") && low.contains("live"))
        return if (isRetired) DEFAULT_MODEL else cleaned
    }
}

/**
 * Full-duplex WebSocket client for Live 1-FPS Camera Eyes Coach (`/ws/live`):
 *  - Captures & streams 16 kHz 16-bit mono PCM microphone audio
 *  - Streams JPEG camera frames rate-limited to 1 FPS
 *  - Plays back 24 kHz 16-bit mono PCM assistant audio via AudioTrack
 *  - Supports instant barge-in (flushes AudioTrack on sustained speech or CANCEL_AUDIO)
 */
class LiveCoachClient(
    private val httpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(20, TimeUnit.SECONDS)
        .build()
) {
    private val _state = MutableStateFlow(LiveCoachState())
    val state: StateFlow<LiveCoachState> = _state.asStateFlow()

    private var scope: CoroutineScope? = null
    private var socket: WebSocket? = null
    private var micJob: Job? = null
    private var audioRecord: AudioRecord? = null
    private var audioTrack: AudioTrack? = null

    @Volatile
    private var lastFrameSentAtMs: Long = 0L

    @Volatile
    private var activeSpeechMs: Double = 0.0

    fun start(
        rawServerUrl: String,
        authToken: String,
        model: String = LiveCoachConfig.DEFAULT_MODEL,
        enableMicCapture: Boolean = true
    ): Boolean {
        stop()
        val safeModel = LiveCoachConfig.normalizeModel(model)
        val liveUrl = JarvisEndpoints.buildLiveWsUrl(rawServerUrl, safeModel)
        if (liveUrl == null || authToken.isBlank()) {
            _state.value = LiveCoachState(
                isActive = false,
                model = safeModel,
                statusText = "Pair with PC first",
                error = "Set Server URL and auth token before starting Live Coach."
            )
            return false
        }

        scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        lastFrameSentAtMs = 0L
        activeSpeechMs = 0.0
        _state.value = LiveCoachState(
            isActive = true,
            isConnected = false,
            model = safeModel,
            statusText = "Connecting to $safeModel…"
        )

        initAudioTrack()

        val req = Request.Builder()
            .url(liveUrl)
            .addHeader("Authorization", "Bearer $authToken")
            .build()

        socket = httpClient.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                _state.value = _state.value.copy(
                    isConnected = true,
                    statusText = "Live Coach active ($safeModel)",
                    error = null
                )
                if (enableMicCapture) {
                    startMicStreaming(webSocket)
                }
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                handleServerFrame(text)
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                _state.value = _state.value.copy(
                    isConnected = false,
                    isAssistantSpeaking = false,
                    statusText = "Live Coach disconnected",
                    error = t.message ?: "Live WebSocket error"
                )
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                _state.value = _state.value.copy(
                    isConnected = false,
                    isAssistantSpeaking = false,
                    statusText = "Live Coach stopped"
                )
            }
        })
        return true
    }

    /**
     * Send one JPEG camera frame if at least 1 second has elapsed (1 FPS limit).
     */
    fun sendCameraFrameJpeg(jpegBytes: ByteArray): Boolean {
        val ws = socket ?: return false
        if (!_state.value.isConnected || jpegBytes.isEmpty()) return false
        val now = System.currentTimeMillis()
        if (lastFrameSentAtMs != 0L && (now - lastFrameSentAtMs) < LiveCoachConfig.MIN_FRAME_INTERVAL_MS) {
            return false
        }
        lastFrameSentAtMs = now
        val b64 = Base64.encodeToString(jpegBytes, Base64.NO_WRAP)
        val frame = JSONObject()
            .put("type", "video_frame")
            .put("image_base64", b64)
            .put("mime_type", "image/jpeg")
        val ok = ws.send(frame.toString())
        if (ok) {
            _state.value = _state.value.copy(framesSent = _state.value.framesSent + 1)
        }
        return ok
    }

    /**
     * Manually interrupt Jarvis playback immediately (barge-in).
     */
    fun triggerBargeIn() {
        flushPlayback()
        socket?.send(JSONObject().put("type", "barge_in").toString())
        _state.value = _state.value.copy(
            isAssistantSpeaking = false,
            bargeInCount = _state.value.bargeInCount + 1,
            statusText = "Listening…"
        )
    }

    fun stop() {
        micJob?.cancel()
        micJob = null
        try {
            audioRecord?.stop()
        } catch (_: Exception) {
        }
        try {
            audioRecord?.release()
        } catch (_: Exception) {
        }
        audioRecord = null

        flushPlayback()
        try {
            audioTrack?.stop()
        } catch (_: Exception) {
        }
        try {
            audioTrack?.release()
        } catch (_: Exception) {
        }
        audioTrack = null

        try {
            socket?.send(JSONObject().put("type", "stop").toString())
            socket?.close(1000, "Stopped by user")
        } catch (_: Exception) {
        }
        socket = null
        scope?.cancel()
        scope = null

        _state.value = LiveCoachState(
            isActive = false,
            isConnected = false,
            model = _state.value.model,
            statusText = "Live Coach off"
        )
    }

    private fun handleServerFrame(rawText: String) {
        try {
            val obj = JSONObject(rawText)
            when (obj.optString("type")) {
                "live_ready" -> {
                    val m = obj.optString("model", _state.value.model)
                    _state.value = _state.value.copy(
                        isConnected = true,
                        model = m,
                        statusText = "Live Coach ready ($m • 1 FPS)"
                    )
                }

                "audio_output" -> {
                    val b64 = obj.optString("audio_base64", "")
                    if (b64.isNotBlank()) {
                        val pcm = Base64.decode(b64, Base64.DEFAULT)
                        playPcm24k(pcm)
                        _state.value = _state.value.copy(
                            isAssistantSpeaking = true,
                            statusText = "Jarvis speaking… (speak to interrupt)"
                        )
                    }
                }

                "transcript" -> {
                    val t = obj.optString("text", "")
                    if (t.isNotBlank()) {
                        _state.value = _state.value.copy(lastTranscript = t)
                    }
                }

                "interrupted" -> {
                    flushPlayback()
                    _state.value = _state.value.copy(
                        isAssistantSpeaking = false,
                        bargeInCount = _state.value.bargeInCount + 1,
                        statusText = "Interrupted — listening…"
                    )
                }

                "turn_complete" -> {
                    _state.value = _state.value.copy(
                        isAssistantSpeaking = false,
                        statusText = "Live Coach listening…"
                    )
                }

                "error" -> {
                    _state.value = _state.value.copy(
                        error = obj.optString("error", "Live session error"),
                        statusText = "Live Coach error"
                    )
                }
            }
        } catch (exc: Exception) {
            _state.value = _state.value.copy(error = exc.message)
        }
    }

    @SuppressLint("MissingPermission")
    private fun startMicStreaming(ws: WebSocket) {
        val currentScope = scope ?: return
        val minBuf = AudioRecord.getMinBufferSize(
            LiveCoachConfig.INPUT_SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(3200)

        try {
            val recorder = AudioRecord(
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                LiveCoachConfig.INPUT_SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                minBuf * 2
            )
            if (recorder.state != AudioRecord.STATE_INITIALIZED) {
                recorder.release()
                _state.value = _state.value.copy(error = "Microphone failed to initialize for 16 kHz PCM.")
                return
            }
            audioRecord = recorder
            recorder.startRecording()

            micJob = currentScope.launch {
                val buf = ByteArray(1600) // 50 ms at 16 kHz 16-bit mono
                while (isActive && _state.value.isActive) {
                    val read = recorder.read(buf, 0, buf.size)
                    if (read > 0) {
                        val chunk = if (read == buf.size) buf else buf.copyOf(read)
                        if (_state.value.isAssistantSpeaking && detectSustainedSpeech(chunk)) {
                            triggerBargeIn()
                        }
                        val b64 = Base64.encodeToString(chunk, Base64.NO_WRAP)
                        val frame = JSONObject()
                            .put("type", "audio")
                            .put("sample_rate", LiveCoachConfig.INPUT_SAMPLE_RATE)
                            .put("audio_base64", b64)
                        ws.send(frame.toString())
                        _state.value = _state.value.copy(
                            audioChunksSent = _state.value.audioChunksSent + 1
                        )
                    }
                }
            }
        } catch (exc: Exception) {
            _state.value = _state.value.copy(error = "Mic permission or capture error: ${exc.message}")
        }
    }

    private fun detectSustainedSpeech(pcm16: ByteArray): Boolean {
        val sampleCount = pcm16.size / 2
        if (sampleCount == 0) return false
        var sumSq = 0.0
        for (i in 0 until sampleCount) {
            val lo = pcm16[i * 2].toInt() and 0xFF
            val hi = pcm16[i * 2 + 1].toInt()
            val sample = (hi shl 8) or lo
            val signed = sample.toShort().toDouble()
            sumSq += signed * signed
        }
        val rms = sqrt(sumSq / sampleCount)
        val chunkMs = (sampleCount.toDouble() / LiveCoachConfig.INPUT_SAMPLE_RATE) * 1000.0
        if (rms >= 900.0) {
            activeSpeechMs += chunkMs
            if (activeSpeechMs >= 200.0) {
                activeSpeechMs = 0.0
                return true
            }
        } else {
            activeSpeechMs = 0.0
        }
        return false
    }

    private fun initAudioTrack() {
        val minBuf = AudioTrack.getMinBufferSize(
            LiveCoachConfig.OUTPUT_SAMPLE_RATE,
            AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(4800)

        audioTrack = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(LiveCoachConfig.OUTPUT_SAMPLE_RATE)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build()
            )
            .setBufferSizeInBytes(minBuf * 2)
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()
            .also { it.play() }
    }

    private fun playPcm24k(pcmBytes: ByteArray) {
        val track = audioTrack ?: return
        try {
            if (track.playState != AudioTrack.PLAYSTATE_PLAYING) {
                track.play()
            }
            track.write(pcmBytes, 0, pcmBytes.size)
        } catch (_: Exception) {
        }
    }

    private fun flushPlayback() {
        val track = audioTrack ?: return
        try {
            track.pause()
            track.flush()
            track.play()
        } catch (_: Exception) {
        }
    }
}
