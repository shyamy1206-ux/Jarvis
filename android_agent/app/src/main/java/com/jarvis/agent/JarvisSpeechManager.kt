package com.jarvis.agent

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.Build
import android.speech.tts.TextToSpeech
import android.util.Base64
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.File
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume

/**
 * Reliable FIFO speech playback manager for Android.
 *
 * - Properly initializes Android [TextToSpeech] via [TextToSpeech.OnInitListener] and buffers
 *   utterances spoken before initialization finishes.
 * - Uses [TextToSpeech.QUEUE_ADD] / serialized Channel playback so queued replies play strictly
 *   in order without dropping or cutting each other off.
 * - Primary voice: Jarvis Brain `/voice/tts` (Sarvam AI Bulbul TTS).
 * - Automatic offline fallback: if Sarvam/server fails (no internet, timeout, missing key, or
 *   HTTP 402 out-of-credits), logs the exact error clearly and speaks via offline Android
 *   [TextToSpeech] in English / Hindi / Marathi.
 */
class JarvisSpeechManager(
    context: Context
) : TextToSpeech.OnInitListener {

    companion object {
        private const val TAG = "JarvisSpeech"
    }

    private val appContext = context.applicationContext
    private val audioManager = appContext.getSystemService(AudioManager::class.java)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(12, TimeUnit.SECONDS)
        .build()

    private data class SpeechItem(
        val text: String,
        val language: String,
        val serverUrl: String,
        val authToken: String,
        val offlinePreferred: Boolean
    )

    private val speechChannel = Channel<SpeechItem>(Channel.UNLIMITED)
    private val pendingBeforeInit = ConcurrentLinkedQueue<Pair<String, String>>()

    @Volatile
    private var ttsReady = false

    @Volatile
    var alwaysSpeakReplies: Boolean = true

    @Volatile
    var quietMode: Boolean = false

    private val _isSpeaking = MutableStateFlow(false)
    val isSpeaking: StateFlow<Boolean> = _isSpeaking.asStateFlow()

    private val _voiceEngineStatus = MutableStateFlow("Voice engine: Checking…")
    val voiceEngineStatus: StateFlow<String> = _voiceEngineStatus.asStateFlow()

    @Volatile
    private var activePlayer: MediaPlayer? = null

    private var tts: TextToSpeech? = TextToSpeech(appContext, this)

    init {
        scope.launch {
            for (item in speechChannel) {
                _isSpeaking.value = true
                try {
                    playItemSequentially(item)
                } finally {
                    _isSpeaking.value = false
                }
            }
        }
    }

    override fun onInit(status: Int) {
        if (status == TextToSpeech.SUCCESS) {
            ttsReady = true
            Log.i(TAG, "Android TextToSpeech initialized successfully.")
            while (true) {
                val next = pendingBeforeInit.poll() ?: break
                speakOfflineTts(next.first, next.second)
            }
        } else {
            ttsReady = false
            Log.e(TAG, "Android TextToSpeech initialization failed with status=$status.")
        }
    }

    fun enqueueReply(
        text: String,
        language: String = "en",
        serverUrl: String = "",
        authToken: String = "",
        offlinePreferred: Boolean = false
    ) {
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return
        if (quietMode) {
            Log.i(TAG, "Quiet Mode ON — skipping spoken reply: ${cleaned.take(60)}")
            return
        }
        if (!alwaysSpeakReplies) return
        speechChannel.trySend(
            SpeechItem(
                text = cleaned,
                language = language,
                serverUrl = serverUrl,
                authToken = authToken,
                offlinePreferred = offlinePreferred
            )
        )
    }

    private suspend fun playItemSequentially(item: SpeechItem) {
        if (quietMode || !alwaysSpeakReplies) return

        val base = JarvisEndpoints.normalizeHttpBase(item.serverUrl)
        if (!item.offlinePreferred && !base.isNullOrBlank()) {
            val remoteOk = trySarvamViaServer(base, item.authToken, item.text, item.language)
            if (remoteOk) return
        } else if (item.offlinePreferred) {
            _voiceEngineStatus.value = "Voice engine: Phone fallback (offline mode)"
            Log.i(TAG, "Offline mode preferred — using Android offline TextToSpeech.")
        } else {
            _voiceEngineStatus.value = "Voice engine: Phone fallback (server URL not set)"
            Log.w(TAG, "Server URL not configured for Sarvam TTS — falling back to offline Android TextToSpeech.")
        }

        speakOfflineTts(item.text, item.language)
    }

    private suspend fun trySarvamViaServer(
        baseUrl: String,
        authToken: String,
        text: String,
        language: String
    ): Boolean {
        return try {
            val bodyJson = JSONObject().apply {
                put("text", text)
                put("language", mapToBcp47(language))
            }
            val reqBuilder = Request.Builder()
                .url("$baseUrl/voice/tts")
                .post(bodyJson.toString().toRequestBody("application/json".toMediaType()))
            if (authToken.isNotBlank()) {
                reqBuilder.header("Authorization", "Bearer $authToken")
            }
            val response = httpClient.newCall(reqBuilder.build()).execute()
            response.use { resp ->
                if (!resp.isSuccessful) {
                    val errSnippet = resp.body?.string()?.take(200).orEmpty()
                    _voiceEngineStatus.value = "Voice engine: Phone fallback (HTTP ${resp.code})"
                    Log.w(
                        TAG,
                        "Sarvam/server TTS failed (HTTP ${resp.code}): $errSnippet — falling back to offline Android TextToSpeech."
                    )
                    return false
                }
                val raw = resp.body?.string().orEmpty()
                val json = JSONObject(raw)
                val b64 = json.optString("audio_base64", "")
                val codec = json.optString("codec", "wav").ifBlank { "wav" }
                val engineUsed = json.optString("engine_used", "sarvam")
                val fallbackUsed = json.optBoolean("fallback_used", false)
                val fallbackReason = json.optString("fallback_reason", "")
                if (fallbackUsed) {
                    val detail = fallbackReason.ifBlank { engineUsed }
                    _voiceEngineStatus.value = "Voice engine: Phone fallback ($detail)"
                    Log.w(TAG, "Server TTS used fallback ($engineUsed): $detail")
                } else {
                    _voiceEngineStatus.value = "Voice engine: Sarvam AI"
                }
                if (b64.isBlank()) {
                    _voiceEngineStatus.value = "Voice engine: Phone fallback (empty audio)"
                    Log.w(TAG, "Server TTS returned empty audio_base64 — falling back to offline Android TextToSpeech.")
                    return false
                }
                val bytes = Base64.decode(b64, Base64.DEFAULT)
                playAudioBytesAndWait(bytes, codec)
                Log.i(TAG, "Spoken via server TTS ($engineUsed): ${text.take(60)}")
                true
            }
        } catch (exc: Exception) {
            _voiceEngineStatus.value = "Voice engine: Phone fallback (${exc.javaClass.simpleName})"
            Log.w(
                TAG,
                "Sarvam/server TTS error (${exc.javaClass.simpleName}: ${exc.message}) — falling back to offline Android TextToSpeech."
            )
            false
        }
    }

    private suspend fun playAudioBytesAndWait(bytes: ByteArray, codec: String) {
        val ext = if (codec.equals("mp3", ignoreCase = true)) "mp3" else "wav"
        val tmpFile = File.createTempFile("jarvis_tts_", ".$ext", appContext.cacheDir)
        val focusAttrs = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ASSISTANT)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
        var focusRequest: AudioFocusRequest? = null
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                focusRequest = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
                    .setAudioAttributes(focusAttrs)
                    .build()
                audioManager?.requestAudioFocus(focusRequest)
            }
            tmpFile.writeBytes(bytes)
            suspendCancellableCoroutine { cont ->
                val player = MediaPlayer()
                activePlayer = player
                try {
                    player.setAudioAttributes(focusAttrs)
                    player.setVolume(1.0f, 1.0f)
                    player.setDataSource(tmpFile.absolutePath)
                    player.setOnCompletionListener { mp ->
                        if (activePlayer === mp) activePlayer = null
                        mp.release()
                        if (cont.isActive) cont.resume(Unit)
                    }
                    player.setOnErrorListener { mp, what, extra ->
                        Log.w(TAG, "MediaPlayer error what=$what extra=$extra")
                        if (activePlayer === mp) activePlayer = null
                        mp.release()
                        if (cont.isActive) cont.resume(Unit)
                        true
                    }
                    player.prepare()
                    player.start()
                    cont.invokeOnCancellation {
                        if (activePlayer === player) activePlayer = null
                        try {
                            player.stop()
                            player.release()
                        } catch (_: Exception) {
                        }
                    }
                } catch (exc: Exception) {
                    Log.w(TAG, "MediaPlayer playback failed: ${exc.message}")
                    if (activePlayer === player) activePlayer = null
                    try {
                        player.release()
                    } catch (_: Exception) {
                    }
                    if (cont.isActive) cont.resume(Unit)
                }
            }
        } finally {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && focusRequest != null) {
                try {
                    audioManager?.abandonAudioFocusRequest(focusRequest)
                } catch (_: Exception) {
                }
            }
            tmpFile.delete()
        }
    }

    private fun speakOfflineTts(text: String, language: String) {
        val engine = tts
        if (!ttsReady || engine == null) {
            Log.i(TAG, "TextToSpeech not ready yet; queuing utterance for onInit: ${text.take(40)}")
            pendingBeforeInit.add(text to language)
            return
        }
        try {
            val locale = mapToLocale(language)
            val langResult = engine.setLanguage(locale)
            if (langResult == TextToSpeech.LANG_MISSING_DATA || langResult == TextToSpeech.LANG_NOT_SUPPORTED) {
                Log.w(TAG, "Offline TTS locale $locale unavailable (code=$langResult); falling back to default en-IN/US.")
                engine.language = Locale("en", "IN")
            }
            val utteranceId = UUID.randomUUID().toString()
            engine.speak(text, TextToSpeech.QUEUE_ADD, null, utteranceId)
            Log.i(TAG, "Spoken via offline Android TextToSpeech ($language): ${text.take(60)}")
        } catch (exc: Exception) {
            Log.e(TAG, "Offline Android TextToSpeech failed: ${exc.message}")
        }
    }

    private fun mapToBcp47(lang: String): String {
        return when (lang.trim().lowercase(Locale.ROOT)) {
            "mr", "mr-in", "minglish" -> "mr-IN"
            "hi", "hi-in", "hinglish" -> "hi-IN"
            else -> "en-IN"
        }
    }

    private fun mapToLocale(lang: String): Locale {
        return when (lang.trim().lowercase(Locale.ROOT)) {
            "mr", "mr-in", "minglish" -> Locale("mr", "IN")
            "hi", "hi-in", "hinglish" -> Locale("hi", "IN")
            else -> Locale("en", "IN")
        }
    }

    /** Immediately stop active TTS / MediaPlayer playback and drain queued replies (barge-in). */
    fun stopAll() {
        while (speechChannel.tryReceive().isSuccess) {
            // Drain pending queued replies
        }
        pendingBeforeInit.clear()
        try {
            activePlayer?.let { mp ->
                activePlayer = null
                mp.stop()
                mp.release()
            }
        } catch (_: Exception) {
        }
        try {
            tts?.stop()
        } catch (_: Exception) {
        }
        _isSpeaking.value = false
    }

    fun shutdown() {
        speechChannel.close()
        try {
            tts?.stop()
            tts?.shutdown()
        } catch (_: Exception) {
        }
        tts = null
        ttsReady = false
    }
}
