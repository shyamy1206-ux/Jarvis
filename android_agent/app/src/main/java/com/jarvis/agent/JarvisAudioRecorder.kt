package com.jarvis.agent

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.TimeUnit
import kotlin.math.min
import kotlin.math.sqrt

/**
 * Pure-Kotlin RMS silence Voice Activity Detection tracker (JVM unit-testable).
 *
 * Tuned for long, natural mixed-language speech (English, Marathi, Hindi):
 * - Default silence timeout: 2.5s (selectable 1.5s / 2.5s / 4.0s).
 * - Maximum recording length: 60s.
 * - Ignores tiny clicks shorter than [minSpeechMs].
 */
class SilenceVadTracker(
    val sampleRate: Int = 16000,
    val silenceTimeoutMs: Long = 2500L,
    val maxDurationMs: Long = 60_000L,
    val minSpeechMs: Long = 160L,
    val rmsThreshold: Double = 420.0
) {
    var speechDetected: Boolean = false
        private set

    var voicedMs: Long = 0L
        private set

    var trailingSilenceMs: Long = 0L
        private set

    var elapsedMs: Long = 0L
        private set

    fun feedRms(rms: Double, chunkDurationMs: Long): Boolean {
        if (chunkDurationMs <= 0L) return false
        elapsedMs += chunkDurationMs

        if (rms >= rmsThreshold) {
            voicedMs += chunkDurationMs
            trailingSilenceMs = 0L
            if (voicedMs >= minSpeechMs) {
                speechDetected = true
            }
        } else if (speechDetected) {
            trailingSilenceMs += chunkDurationMs
        }

        if (speechDetected && trailingSilenceMs >= silenceTimeoutMs) {
            return true
        }
        if (elapsedMs >= maxDurationMs) {
            return true
        }
        return false
    }

    fun reset() {
        speechDetected = false
        voicedMs = 0L
        trailingSilenceMs = 0L
        elapsedMs = 0L
    }

    companion object {
        fun computePcm16Rms(samples: ShortArray, count: Int): Double {
            if (count <= 0) return 0.0
            var sumSq = 0.0
            for (i in 0 until count) {
                val v = samples[i].toDouble()
                sumSq += v * v
            }
            return sqrt(sumSq / count.toDouble())
        }

        fun normalizeAmplitude(rms: Double): Float =
            min(1f, (rms / 4500.0).toFloat()).coerceIn(0f, 1f)

        fun pcm16ToWavBytes(
            pcmBytes: ByteArray,
            sampleRate: Int = 16000,
            channels: Int = 1,
            bitsPerSample: Int = 16
        ): ByteArray {
            val byteRate = sampleRate * channels * bitsPerSample / 8
            val blockAlign = channels * bitsPerSample / 8
            val dataLen = pcmBytes.size
            val totalLen = 36 + dataLen
            val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN).apply {
                put("RIFF".toByteArray(Charsets.US_ASCII))
                putInt(totalLen)
                put("WAVE".toByteArray(Charsets.US_ASCII))
                put("fmt ".toByteArray(Charsets.US_ASCII))
                putInt(16) // PCM chunk size
                putShort(1.toShort()) // audio format = PCM
                putShort(channels.toShort())
                putInt(sampleRate)
                putInt(byteRate)
                putShort(blockAlign.toShort())
                putShort(bitsPerSample.toShort())
                put("data".toByteArray(Charsets.US_ASCII))
                putInt(dataLen)
            }.array()
            return header + pcmBytes
        }
    }
}

data class TranscribeResult(
    val transcript: String,
    val languageCode: String = "",
    val engineUsed: String = "",
    val fallbackReason: String = "",
    val error: String = ""
)

/**
 * Direct PCM/WAV AudioRecord capture manager replacing Google's short-command SpeechRecognizer.
 *
 * - Zero Google popup, zero start/stop chime, zero aggressive early cutoff.
 * - Records continuously up to 60 seconds with RMS-based VAD pause detection.
 * - Publishes live normalized mic volume [micLevel] for the pulsing cyan waveform.
 * - Uploads recorded WAV directly to Brain `POST /voice/transcribe`.
 */
class JarvisAudioRecorder {
    companion object {
        private const val TAG = "JarvisAudioRecorder"
        const val SAMPLE_RATE = 16000
        const val MAX_RECORD_MS = 60_000L
        const val PAUSE_SHORT_MS = 1500L
        const val PAUSE_NORMAL_MS = 2500L
        const val PAUSE_LONG_MS = 4000L
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        .readTimeout(45, TimeUnit.SECONDS)
        .build()

    private val _isRecording = MutableStateFlow(false)
    val isRecording: StateFlow<Boolean> = _isRecording.asStateFlow()

    private val _micLevel = MutableStateFlow(0f)
    val micLevel: StateFlow<Float> = _micLevel.asStateFlow()

    @Volatile
    private var stopRequested = false

    private var recordJob: Job? = null

    @SuppressLint("MissingPermission")
    fun startRecording(
        silenceTimeoutMs: Long = PAUSE_NORMAL_MS,
        onComplete: (ByteArray?) -> Unit
    ) {
        if (_isRecording.value) return
        stopRequested = false
        _isRecording.value = true
        _micLevel.value = 0f

        recordJob = scope.launch {
            var recorder: AudioRecord? = null
            val pcmStream = ByteArrayOutputStream()
            val vad = SilenceVadTracker(
                sampleRate = SAMPLE_RATE,
                silenceTimeoutMs = silenceTimeoutMs,
                maxDurationMs = MAX_RECORD_MS,
                minSpeechMs = 160L,
                rmsThreshold = 420.0
            )
            var capturedAnySpeech = false

            try {
                val minBuf = AudioRecord.getMinBufferSize(
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT
                ).coerceAtLeast(SAMPLE_RATE / 5)

                recorder = AudioRecord(
                    MediaRecorder.AudioSource.MIC,
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    minBuf * 2
                )
                if (recorder.state != AudioRecord.STATE_INITIALIZED) {
                    Log.e(TAG, "AudioRecord failed to initialize.")
                    onComplete(null)
                    return@launch
                }

                recorder.startRecording()
                val shortBuf = ShortArray(1280) // 80ms chunks @ 16kHz
                val byteBuf = ByteBuffer.allocate(shortBuf.size * 2).order(ByteOrder.LITTLE_ENDIAN)

                while (!stopRequested) {
                    val read = recorder.read(shortBuf, 0, shortBuf.size)
                    if (read <= 0) {
                        if (read == AudioRecord.ERROR_INVALID_OPERATION || read == AudioRecord.ERROR_BAD_VALUE) {
                            break
                        }
                        continue
                    }

                    byteBuf.clear()
                    for (i in 0 until read) {
                        byteBuf.putShort(shortBuf[i])
                    }
                    pcmStream.write(byteBuf.array(), 0, read * 2)

                    val rms = SilenceVadTracker.computePcm16Rms(shortBuf, read)
                    _micLevel.value = SilenceVadTracker.normalizeAmplitude(rms)

                    val chunkMs = (read * 1000L) / SAMPLE_RATE
                    val shouldStop = vad.feedRms(rms, chunkMs)
                    capturedAnySpeech = vad.speechDetected
                    if (shouldStop) {
                        Log.i(TAG, "VAD finished recording (elapsed=${vad.elapsedMs}ms, silence=${vad.trailingSilenceMs}ms).")
                        break
                    }
                }
            } catch (exc: Exception) {
                Log.e(TAG, "AudioRecord capture error: ${exc.message}")
            } finally {
                try {
                    recorder?.stop()
                } catch (_: Exception) {
                }
                try {
                    recorder?.release()
                } catch (_: Exception) {
                }
                _micLevel.value = 0f
                _isRecording.value = false
            }

            val rawPcm = pcmStream.toByteArray()
            if (rawPcm.isEmpty() || (!capturedAnySpeech && !stopRequested)) {
                onComplete(null)
                return@launch
            }
            val wavBytes = SilenceVadTracker.pcm16ToWavBytes(rawPcm, sampleRate = SAMPLE_RATE, channels = 1)
            onComplete(wavBytes)
        }
    }

    fun stopAndSendNow() {
        stopRequested = true
    }

    fun cancel() {
        stopRequested = true
        recordJob?.cancel()
        recordJob = null
        _isRecording.value = false
        _micLevel.value = 0f
    }

    fun transcribeWav(
        serverUrl: String,
        authToken: String,
        wavBytes: ByteArray,
        languageCode: String? = null
    ): TranscribeResult {
        val base = JarvisEndpoints.normalizeHttpBase(serverUrl)
            ?: return TranscribeResult(transcript = "", error = "Server URL not configured.")
        return try {
            val multipart = MultipartBody.Builder()
                .setType(MultipartBody.FORM)
                .addFormDataPart(
                    "file",
                    "command.wav",
                    wavBytes.toRequestBody("audio/wav".toMediaType())
                )
                .apply {
                    if (!languageCode.isNullOrBlank()) {
                        addFormDataPart("language_code", languageCode)
                    }
                }
                .build()

            val reqBuilder = Request.Builder()
                .url("$base/voice/transcribe")
                .post(multipart)
            if (authToken.isNotBlank()) {
                reqBuilder.header("Authorization", "Bearer $authToken")
            }

            httpClient.newCall(reqBuilder.build()).execute().use { resp ->
                val raw = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    return TranscribeResult(
                        transcript = "",
                        error = "HTTP ${resp.code}: ${raw.take(180)}"
                    )
                }
                val json = JSONObject(raw)
                TranscribeResult(
                    transcript = json.optString("transcript", "").trim(),
                    languageCode = json.optString("language_code", ""),
                    engineUsed = json.optString("engine_used", ""),
                    fallbackReason = json.optString("fallback_reason", "")
                )
            }
        } catch (exc: Exception) {
            TranscribeResult(transcript = "", error = exc.message ?: "Upload failed")
        }
    }
}
