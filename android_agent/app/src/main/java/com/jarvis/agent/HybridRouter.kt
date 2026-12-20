package com.jarvis.agent

import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.media.AudioManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.provider.Settings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * Active routing mode displayed in the app UI.
 */
enum class RoutingMode(val badgeText: String) {
    ONLINE_LAPTOP_BRAIN("Online — Laptop Brain"),
    OFFLINE_PHONE_BRAIN("Offline Phone Brain")
}

/**
 * Ringer mode targets permitted for safe offline control.
 */
enum class RingerTarget(val label: String) {
    SILENT("silent"),
    VIBRATE("vibrate"),
    NORMAL("normal")
}

/**
 * Note captured while offline and queued for automatic upload to the laptop Brain
 * (`/memory/facts`) once Wi-Fi/Tailscale connectivity is restored.
 */
data class OfflineNote(
    val id: String = UUID.randomUUID().toString(),
    val text: String,
    val createdAtMs: Long = System.currentTimeMillis()
) {
    /** Key formatted to satisfy `brain/server.py` `FactRequest.key` (<= 120 chars). */
    fun toSyncKey(): String = "offline_note_${createdAtMs}_${id.replace("-", "").take(8)}"

    fun toJson(): JSONObject = JSONObject().apply {
        put("id", id)
        put("text", text)
        put("created_at_ms", createdAtMs)
    }

    companion object {
        fun fromJson(json: JSONObject): OfflineNote = OfflineNote(
            id = json.optString("id").ifBlank { UUID.randomUUID().toString() },
            text = json.getString("text"),
            createdAtMs = json.optLong("created_at_ms", System.currentTimeMillis())
        )
    }
}

/**
 * Result of routing a user message through [HybridRouter].
 */
data class RouteOutcome(
    val modeUsed: RoutingMode,
    val replyText: String,
    val handledByLocalIntent: Boolean = false,
    val syncedNotesCount: Int = 0,
    val error: String? = null
)

/**
 * UI-observable state for the hybrid online/offline switcher.
 */
data class HybridUiState(
    val mode: RoutingMode = RoutingMode.OFFLINE_PHONE_BRAIN,
    val badgeText: String = RoutingMode.OFFLINE_PHONE_BRAIN.badgeText,
    val isOnline: Boolean = false,
    val pendingNotesCount: Int = 0,
    val isSyncingNotes: Boolean = false,
    val lastSyncSummary: String? = null,
    val lastSource: String = ""
)

/**
 * Storage contract for queued offline notes.
 */
interface OfflineNoteStore {
    fun enqueue(note: OfflineNote): OfflineNote
    fun listPending(): List<OfflineNote>
    fun removeByIds(ids: Set<String>)
}

/**
 * Thread-safe in-memory [OfflineNoteStore] (useful for JVM tests and previews).
 */
class InMemoryOfflineNoteStore : OfflineNoteStore {
    private val notes = mutableListOf<OfflineNote>()

    @Synchronized
    override fun enqueue(note: OfflineNote): OfflineNote {
        notes.add(note)
        return note
    }

    @Synchronized
    override fun listPending(): List<OfflineNote> = notes.toList()

    @Synchronized
    override fun removeByIds(ids: Set<String>) {
        if (ids.isEmpty()) return
        notes.removeAll { it.id in ids }
    }
}

/**
 * Persistent [OfflineNoteStore] backed by app-private `SharedPreferences`.
 */
class SharedPreferencesOfflineNoteStore(context: Context) : OfflineNoteStore {
    private val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    @Synchronized
    override fun enqueue(note: OfflineNote): OfflineNote {
        val current = listPendingMutable()
        current.add(note)
        save(current)
        return note
    }

    @Synchronized
    override fun listPending(): List<OfflineNote> = listPendingMutable().toList()

    @Synchronized
    override fun removeByIds(ids: Set<String>) {
        if (ids.isEmpty()) return
        val remaining = listPendingMutable().filterNot { it.id in ids }
        save(remaining)
    }

    private fun listPendingMutable(): MutableList<OfflineNote> {
        val raw = prefs.getString(KEY_QUEUE, "[]") ?: "[]"
        val out = mutableListOf<OfflineNote>()
        try {
            val arr = JSONArray(raw)
            for (i in 0 until arr.length()) {
                val obj = arr.optJSONObject(i) ?: continue
                if (obj.optString("text").isNotBlank()) {
                    out.add(OfflineNote.fromJson(obj))
                }
            }
        } catch (_: Exception) {
            // Corrupt queue data: reset cleanly rather than crashing offline.
        }
        return out
    }

    private fun save(notes: List<OfflineNote>) {
        val arr = JSONArray()
        notes.forEach { arr.put(it.toJson()) }
        prefs.edit().putString(KEY_QUEUE, arr.toString()).apply()
    }

    companion object {
        private const val PREFS_NAME = "jarvis_offline_notes"
        private const val KEY_QUEUE = "pending_notes_json"
    }
}

/**
 * Abstraction for the remote laptop JARVIS Brain server over Wi-Fi/Tailscale.
 */
interface LaptopBrainClient {
    suspend fun checkHealth(): Boolean
    suspend fun sendCommand(text: String, sessionId: String): Result<String>
    suspend fun syncNote(note: OfflineNote): Boolean
}

/**
 * Real OkHttp client speaking the existing JARVIS Brain REST contract:
 * - `GET /health`
 * - `POST /command`
 * - `POST /memory/facts` (for auto-syncing queued offline notes)
 */
class HttpLaptopBrainClient(
    private val wsUrlProvider: () -> String,
    private val authTokenProvider: () -> String,
    private val deviceIdProvider: () -> String = { "android-phone-main" },
    private val httpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(2, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .writeTimeout(10, TimeUnit.SECONDS)
        .build()
) : LaptopBrainClient {

    override suspend fun checkHealth(): Boolean = withContext(Dispatchers.IO) {
        val base = buildHttpBase(wsUrlProvider()) ?: return@withContext false
        try {
            val req = Request.Builder().url("$base/health").get().build()
            httpClient.newCall(req).execute().use { resp ->
                resp.isSuccessful && (resp.body?.string()?.contains("\"ok\"") == true)
            }
        } catch (_: Exception) {
            false
        }
    }

    override suspend fun sendCommand(text: String, sessionId: String): Result<String> =
        withContext(Dispatchers.IO) {
            val base = buildHttpBase(wsUrlProvider())
                ?: return@withContext Result.failure(IllegalStateException("Laptop Brain URL is not configured."))
            val token = authTokenProvider().trim()
            if (token.isBlank()) {
                return@withContext Result.failure(IllegalStateException("Bearer token is not configured."))
            }
            try {
                val payload = JSONObject().apply {
                    put("text", text)
                    put("session_id", sessionId)
                    put("source_device", "android")
                }
                val req = Request.Builder()
                    .url("$base/command")
                    .addHeader("Authorization", "Bearer $token")
                    .post(payload.toString().toRequestBody(JSON_MEDIA_TYPE))
                    .build()
                httpClient.newCall(req).execute().use { resp ->
                    val body = resp.body?.string().orEmpty()
                    if (!resp.isSuccessful) {
                        return@withContext Result.failure(
                            IllegalStateException("Brain HTTP ${resp.code}: $body")
                        )
                    }
                    val json = JSONObject(body)
                    val reply = json.optString("reply_text")
                        .ifBlank { json.optString("error", "Completed on Laptop Brain.") }
                    Result.success(reply)
                }
            } catch (exc: Exception) {
                Result.failure(exc)
            }
        }

    override suspend fun syncNote(note: OfflineNote): Boolean = withContext(Dispatchers.IO) {
        val base = buildHttpBase(wsUrlProvider()) ?: return@withContext false
        val token = authTokenProvider().trim()
        if (token.isBlank()) return@withContext false
        try {
            val payload = JSONObject().apply {
                put("key", note.toSyncKey())
                put("value", "[from ${deviceIdProvider()}] ${note.text}")
                put("category", "offline_note")
            }
            val req = Request.Builder()
                .url("$base/memory/facts")
                .addHeader("Authorization", "Bearer $token")
                .post(payload.toString().toRequestBody(JSON_MEDIA_TYPE))
                .build()
            httpClient.newCall(req).execute().use { resp ->
                resp.isSuccessful
            }
        } catch (_: Exception) {
            false
        }
    }

    companion object {
        private val JSON_MEDIA_TYPE = "application/json".toMediaType()

        fun buildHttpBase(wsOrHttpUrl: String): String? {
            val trimmed = wsOrHttpUrl.trim()
            if (trimmed.isBlank()) return null
            val httpBase = trimmed
                .replaceFirst("wss://", "https://")
                .replaceFirst("ws://", "http://")
                .substringBefore("/ws/")
                .trimEnd('/')
            return if (httpBase.startsWith("http://") || httpBase.startsWith("https://")) {
                httpBase
            } else {
                null
            }
        }
    }
}

/**
 * Abstraction for the on-device LiteRT-LM client used by [HybridRouter].
 */
interface LocalBrainClient {
    fun isReady(): Boolean
    fun streamReply(prompt: String, listener: LocalStreamListener): Boolean
    fun cancelGeneration()
}

/**
 * Adapter connecting [LocalBrainManager] to [HybridRouter].
 */
class LocalBrainManagerClientAdapter(
    private val manager: LocalBrainManager
) : LocalBrainClient {
    override fun isReady(): Boolean {
        val state = manager.state.value
        return state == LocalBrainState.READY || state == LocalBrainState.STREAMING
    }

    override fun streamReply(prompt: String, listener: LocalStreamListener): Boolean =
        manager.streamReply(prompt, listener)

    override fun cancelGeneration() {
        manager.cancelGeneration()
    }
}

/**
 * Safe local Android Intents allowed while offline (no SMS/calls/UPI payments).
 */
sealed class ParsedOfflineIntent {
    data class OpenApp(val appName: String) : ParsedOfflineIntent()
    data class SetAlarm(val hour: Int, val minute: Int, val label: String) : ParsedOfflineIntent()
    data class SetRingerMode(val target: RingerTarget) : ParsedOfflineIntent()
    data class SaveNote(val text: String) : ParsedOfflineIntent()
}

/**
 * Lightweight deterministic parser so offline Android Intents work reliably even before a model
 * finishes loading (or on small 0.6B models).
 */
object OfflineIntentParser {
    private val saveNotePrefix = Regex(
        """^(?:save\s+(?:an?\s+)?(?:offline\s+)?note|take\s+(?:a\s+)?note|note)\s*[:\-]?\s+(.+)$""",
        RegexOption.IGNORE_CASE
    )
    private val openAppRegex = Regex(
        """^(?:open|launch)\s+(?:app\s+)?([a-zA-Z0-9._\s-]{2,40})$""",
        RegexOption.IGNORE_CASE
    )
    private val alarmRegex = Regex(
        """(?:set\s+(?:an?\s+)?)?alarm\s+(?:for\s+|at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?:\s+(.+))?""",
        RegexOption.IGNORE_CASE
    )

    fun parse(rawInput: String): ParsedOfflineIntent? {
        val text = rawInput.trim()
        if (text.isEmpty()) return null

        saveNotePrefix.matchEntire(text)?.let { match ->
            val noteText = match.groupValues[1].trim()
            if (noteText.isNotEmpty()) return ParsedOfflineIntent.SaveNote(noteText)
        }

        val lower = text.lowercase()
        when {
            lower in setOf(
                "silent", "silent mode", "mute", "mute phone", "mute ringer",
                "set silent", "turn on silent", "put phone on silent", "switch to silent",
                "set ringer to silent"
            ) -> return ParsedOfflineIntent.SetRingerMode(RingerTarget.SILENT)

            lower in setOf(
                "vibrate", "vibrate mode", "set vibrate", "turn on vibrate",
                "put phone on vibrate", "switch to vibrate", "set ringer to vibrate"
            ) -> return ParsedOfflineIntent.SetRingerMode(RingerTarget.VIBRATE)

            lower in setOf(
                "normal mode", "ring mode", "unmute", "unmute phone",
                "unmute ringer", "turn on ringer", "set ringer to normal"
            ) -> return ParsedOfflineIntent.SetRingerMode(RingerTarget.NORMAL)
        }

        alarmRegex.matchEntire(text)?.let { match ->
            var hour = match.groupValues[1].toIntOrNull() ?: return@let
            val minute = match.groupValues[2].toIntOrNull() ?: 0
            val amPm = match.groupValues[3].lowercase()
            val label = match.groupValues[4].trim().ifBlank { "JARVIS Offline Alarm" }
            if (minute !in 0..59) return@let
            if (amPm == "pm" && hour in 1..11) hour += 12
            if (amPm == "am" && hour == 12) hour = 0
            if (hour in 0..23) {
                return ParsedOfflineIntent.SetAlarm(hour, minute, label)
            }
        }

        openAppRegex.matchEntire(text)?.let { match ->
            val candidate = match.groupValues[1].trim()
            if (candidate.isNotBlank()) {
                return ParsedOfflineIntent.OpenApp(candidate)
            }
        }

        return null
    }
}

/**
 * Abstraction for executing safe local Android Intents offline.
 */
interface OfflineActionHandler {
    fun openApp(appName: String): Result<String>
    fun setAlarm(hour: Int, minute: Int, label: String): Result<String>
    fun setRingerMode(target: RingerTarget): Result<String>
}

/**
 * Real Android implementation reusing [AndroidActionExecutor] for safe intents and [AudioManager]
 * for silent/vibrate toggles (with safe Do Not Disturb permission check for silent mode).
 */
class AndroidOfflineActionHandler(
    private val context: Context,
    deviceId: String = "android-phone-main"
) : OfflineActionHandler {
    private val executor = AndroidActionExecutor(context, deviceId)

    override fun openApp(appName: String): Result<String> {
        val req = ToolRequest(
            requestId = "offline-open-${UUID.randomUUID()}",
            toolName = "android_open_app",
            arguments = JSONObject().put("app", appName),
            safetyLevel = "SAFE",
            confirmed = true,
            timeoutSeconds = 10
        )
        val res = executor.execute(req)
        return if (res.ok) {
            Result.success("Opened $appName offline.")
        } else {
            Result.failure(IllegalStateException(res.error ?: "Could not open $appName."))
        }
    }

    override fun setAlarm(hour: Int, minute: Int, label: String): Result<String> {
        val req = ToolRequest(
            requestId = "offline-alarm-${UUID.randomUUID()}",
            toolName = "android_set_alarm",
            arguments = JSONObject()
                .put("hour", hour)
                .put("minute", minute)
                .put("label", label),
            safetyLevel = "SAFE",
            confirmed = true,
            timeoutSeconds = 10
        )
        val res = executor.execute(req)
        return if (res.ok) {
            Result.success(String.format("Alarm set for %02d:%02d (%s).", hour, minute, label))
        } else {
            Result.failure(IllegalStateException(res.error ?: "Could not set alarm."))
        }
    }

    override fun setRingerMode(target: RingerTarget): Result<String> {
        val audio = context.getSystemService(AudioManager::class.java)
            ?: return Result.failure(IllegalStateException("AudioManager unavailable."))
        return try {
            val desiredMode = when (target) {
                RingerTarget.SILENT -> {
                    val nm = context.getSystemService(NotificationManager::class.java)
                    if (nm != null && !nm.isNotificationPolicyAccessGranted) {
                        val settingsIntent = Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS).apply {
                            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        }
                        context.startActivity(settingsIntent)
                        return Result.failure(
                            IllegalStateException(
                                "Do Not Disturb access is required for Silent mode. Grant permission in Settings."
                            )
                        )
                    }
                    AudioManager.RINGER_MODE_SILENT
                }
                RingerTarget.VIBRATE -> AudioManager.RINGER_MODE_VIBRATE
                RingerTarget.NORMAL -> AudioManager.RINGER_MODE_NORMAL
            }
            audio.ringerMode = desiredMode
            Result.success("Phone ringer set to ${target.label}.")
        } catch (exc: SecurityException) {
            Result.failure(
                IllegalStateException("Permission denied changing ringer to ${target.label}: ${exc.message}")
            )
        } catch (exc: Exception) {
            Result.failure(exc)
        }
    }
}

/**
 * Checks whether the Android device currently has any active validated network transport
 * (returns `false` in airplane mode or with Wi-Fi + cellular disabled).
 */
fun isDeviceNetworkAvailable(context: Context): Boolean {
    val cm = context.getSystemService(ConnectivityManager::class.java) ?: return false
    val network = cm.activeNetwork ?: return false
    val caps = cm.getNetworkCapabilities(network) ?: return false
    return caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) ||
        caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) ||
        caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) ||
        caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
}

/**
 * Automatic online/offline router for Milestone 30:
 * - Routes normally to the laptop JARVIS Brain when reachable over Wi-Fi/Tailscale.
 * - Seamlessly falls back to [LocalBrainClient] (LiteRT-LM) with the `"Offline Phone Brain"`
 *   badge whenever the laptop is unreachable or internet is off.
 * - Supports safe local Android Intents offline (open app, set alarm, silent/vibrate, offline notes).
 * - Queues offline notes and auto-syncs them to the laptop Brain (`/memory/facts`) once reconnected.
 */
class HybridRouter(
    private val laptopClient: LaptopBrainClient,
    private val localBrainClient: LocalBrainClient,
    private val offlineActionHandler: OfflineActionHandler,
    private val noteStore: OfflineNoteStore,
    private val hasNetworkProvider: () -> Boolean
) {
    private val syncMutex = Mutex()

    private val _uiState = MutableStateFlow(
        HybridUiState(
            mode = RoutingMode.OFFLINE_PHONE_BRAIN,
            badgeText = RoutingMode.OFFLINE_PHONE_BRAIN.badgeText,
            isOnline = false,
            pendingNotesCount = noteStore.listPending().size
        )
    )
    val uiState: StateFlow<HybridUiState> = _uiState.asStateFlow()

    private val _pendingNotes = MutableStateFlow(noteStore.listPending())
    val pendingNotes: StateFlow<List<OfflineNote>> = _pendingNotes.asStateFlow()

    /**
     * Probes laptop Brain connectivity. When transitioning to or remaining online, automatically
     * flushes any queued offline notes to the laptop Brain.
     */
    suspend fun refreshConnectivityAndSync(): RoutingMode {
        val networkUp = hasNetworkProvider()
        val laptopReachable = networkUp && try {
            laptopClient.checkHealth()
        } catch (_: Exception) {
            false
        }
        val mode = if (laptopReachable) {
            RoutingMode.ONLINE_LAPTOP_BRAIN
        } else {
            RoutingMode.OFFLINE_PHONE_BRAIN
        }
        updateMode(mode)
        if (laptopReachable && noteStore.listPending().isNotEmpty()) {
            syncPendingNotes()
        }
        return mode
    }

    /**
     * Saves a note locally in the persistent offline queue. If the laptop Brain is currently
     * online and reachable, attempts to sync immediately.
     */
    suspend fun saveOfflineNote(text: String): OfflineNote {
        val clean = text.trim()
        require(clean.isNotEmpty()) { "Note text must not be empty." }
        val saved = noteStore.enqueue(OfflineNote(text = clean))
        refreshPendingNotesState()
        if (_uiState.value.isOnline && hasNetworkProvider()) {
            syncPendingNotes()
        }
        return saved
    }

    /**
     * Uploads all pending offline notes to the laptop Brain (`/memory/facts`).
     * Only notes confirmed as synced are removed from the queue so partial failures are retried later.
     */
    suspend fun syncPendingNotes(): Int = syncMutex.withLock {
        val pending = noteStore.listPending()
        if (pending.isEmpty()) {
            refreshPendingNotesState()
            return 0
        }
        if (!hasNetworkProvider()) {
            refreshPendingNotesState(lastSyncSummary = "Waiting for Wi-Fi/Tailscale (${pending.size} queued).")
            return 0
        }

        _uiState.value = _uiState.value.copy(isSyncingNotes = true)
        val syncedIds = mutableSetOf<String>()
        for (note in pending) {
            val ok = try {
                laptopClient.syncNote(note)
            } catch (_: Exception) {
                false
            }
            if (ok) {
                syncedIds.add(note.id)
            } else {
                // Stop early on first failed sync to preserve order and avoid spamming unreachable host.
                break
            }
        }
        if (syncedIds.isNotEmpty()) {
            noteStore.removeByIds(syncedIds)
        }
        val remaining = noteStore.listPending().size
        val summary = when {
            syncedIds.isNotEmpty() && remaining == 0 -> "Synced ${syncedIds.size} offline note(s) to Laptop Brain."
            syncedIds.isNotEmpty() -> "Synced ${syncedIds.size}; $remaining note(s) still queued."
            else -> "Sync deferred; $remaining note(s) still queued."
        }
        _uiState.value = _uiState.value.copy(
            isSyncingNotes = false,
            pendingNotesCount = remaining,
            lastSyncSummary = summary
        )
        _pendingNotes.value = noteStore.listPending()
        return syncedIds.size
    }

    /**
     * Routes a user command automatically:
     * 1. If network is up and laptop Brain responds, executes on Laptop Brain and syncs queued notes.
     * 2. Otherwise switches seamlessly to `"Offline Phone Brain"`, tries safe local Android Intents
     *    first, and falls back to streaming from [localBrainClient] (LiteRT-LM).
     */
    suspend fun routeCommand(
        text: String,
        sessionId: String = "android-hybrid",
        onToken: (String, String) -> Unit = { _, _ -> }
    ): RouteOutcome {
        val trimmed = text.trim()
        if (trimmed.isEmpty()) {
            return RouteOutcome(
                modeUsed = _uiState.value.mode,
                replyText = "",
                error = "Command must not be empty."
            )
        }

        // Fast-path online attempt whenever device has network connectivity.
        val networkUp = hasNetworkProvider()
        if (networkUp) {
            val healthy = try {
                laptopClient.checkHealth()
            } catch (_: Exception) {
                false
            }
            if (healthy) {
                updateMode(RoutingMode.ONLINE_LAPTOP_BRAIN)
                val synced = if (noteStore.listPending().isNotEmpty()) syncPendingNotes() else 0
                val onlineResult = try {
                    laptopClient.sendCommand(trimmed, sessionId)
                } catch (exc: Exception) {
                    Result.failure(exc)
                }
                if (onlineResult.isSuccess) {
                    val reply = onlineResult.getOrThrow()
                    _uiState.value = _uiState.value.copy(lastSource = "Laptop Brain")
                    return RouteOutcome(
                        modeUsed = RoutingMode.ONLINE_LAPTOP_BRAIN,
                        replyText = reply,
                        syncedNotesCount = synced
                    )
                }
                // Laptop dropped mid-request: fall through seamlessly to offline mode.
            }
        }

        updateMode(RoutingMode.OFFLINE_PHONE_BRAIN)
        return handleOffline(trimmed, onToken)
    }

    /**
     * Directly invokes a safe local intent button or natural language command in offline mode.
     */
    suspend fun handleOffline(
        text: String,
        onToken: (String, String) -> Unit = { _, _ -> }
    ): RouteOutcome {
        updateMode(RoutingMode.OFFLINE_PHONE_BRAIN)
        val parsed = OfflineIntentParser.parse(text)
        if (parsed != null) {
            val intentOutcome = executeLocalIntent(parsed)
            _uiState.value = _uiState.value.copy(lastSource = "Local Intent")
            return intentOutcome
        }

        if (!localBrainClient.isReady()) {
            val msg = "Offline Phone Brain model is not loaded yet. " +
                "Push ${LocalModelStorage.DEFAULT_MODEL_FILE} or ${LocalModelStorage.FALLBACK_MODEL_FILE} " +
                "to app storage via adb push and tap Load Model."
            _uiState.value = _uiState.value.copy(lastSource = "Offline Phone Brain")
            return RouteOutcome(
                modeUsed = RoutingMode.OFFLINE_PHONE_BRAIN,
                replyText = "",
                error = msg
            )
        }

        return streamFromLocalBrain(text, onToken)
    }

    fun cancelActiveReply() {
        localBrainClient.cancelGeneration()
    }

    private suspend fun executeLocalIntent(intent: ParsedOfflineIntent): RouteOutcome {
        return when (intent) {
            is ParsedOfflineIntent.OpenApp -> {
                val res = offlineActionHandler.openApp(intent.appName)
                if (res.isSuccess) {
                    RouteOutcome(RoutingMode.OFFLINE_PHONE_BRAIN, res.getOrThrow(), handledByLocalIntent = true)
                } else {
                    RouteOutcome(
                        modeUsed = RoutingMode.OFFLINE_PHONE_BRAIN,
                        replyText = "",
                        handledByLocalIntent = true,
                        error = res.exceptionOrNull()?.message ?: "Failed to open app."
                    )
                }
            }

            is ParsedOfflineIntent.SetAlarm -> {
                val res = offlineActionHandler.setAlarm(intent.hour, intent.minute, intent.label)
                if (res.isSuccess) {
                    RouteOutcome(RoutingMode.OFFLINE_PHONE_BRAIN, res.getOrThrow(), handledByLocalIntent = true)
                } else {
                    RouteOutcome(
                        modeUsed = RoutingMode.OFFLINE_PHONE_BRAIN,
                        replyText = "",
                        handledByLocalIntent = true,
                        error = res.exceptionOrNull()?.message ?: "Failed to set alarm."
                    )
                }
            }

            is ParsedOfflineIntent.SetRingerMode -> {
                val res = offlineActionHandler.setRingerMode(intent.target)
                if (res.isSuccess) {
                    RouteOutcome(RoutingMode.OFFLINE_PHONE_BRAIN, res.getOrThrow(), handledByLocalIntent = true)
                } else {
                    RouteOutcome(
                        modeUsed = RoutingMode.OFFLINE_PHONE_BRAIN,
                        replyText = "",
                        handledByLocalIntent = true,
                        error = res.exceptionOrNull()?.message ?: "Failed to update ringer mode."
                    )
                }
            }

            is ParsedOfflineIntent.SaveNote -> {
                val note = saveOfflineNote(intent.text)
                val count = noteStore.listPending().size
                val statusMsg = if (count == 0 && _uiState.value.isOnline) {
                    "Saved note and synced to Laptop Brain."
                } else {
                    "Saved offline note (id=${note.id.take(8)}). Queued to auto-sync ($count pending)."
                }
                RouteOutcome(RoutingMode.OFFLINE_PHONE_BRAIN, statusMsg, handledByLocalIntent = true)
            }
        }
    }

    private suspend fun streamFromLocalBrain(
        prompt: String,
        onToken: (String, String) -> Unit
    ): RouteOutcome {
        val result = kotlin.coroutines.suspendCoroutine<RouteOutcome> { cont ->
            val resumed = java.util.concurrent.atomic.AtomicBoolean(false)
            val accepted = localBrainClient.streamReply(
                prompt = prompt,
                listener = object : LocalStreamListener {
                    override fun onToken(chunk: String, accumulated: String) {
                        onToken(chunk, accumulated)
                    }

                    override fun onCompleted(fullText: String, cancelled: Boolean) {
                        if (resumed.compareAndSet(false, true)) {
                            _uiState.value = _uiState.value.copy(lastSource = "Offline Phone Brain")
                            val reply = if (cancelled && fullText.isBlank()) {
                                "Generation cancelled."
                            } else {
                                fullText
                            }
                            cont.resumeWith(
                                Result.success(
                                    RouteOutcome(
                                        modeUsed = RoutingMode.OFFLINE_PHONE_BRAIN,
                                        replyText = reply
                                    )
                                )
                            )
                        }
                    }

                    override fun onError(error: Throwable) {
                        if (resumed.compareAndSet(false, true)) {
                            cont.resumeWith(
                                Result.success(
                                    RouteOutcome(
                                        modeUsed = RoutingMode.OFFLINE_PHONE_BRAIN,
                                        replyText = "",
                                        error = error.message ?: error::class.java.simpleName
                                    )
                                )
                            )
                        }
                    }
                }
            )
            if (!accepted && resumed.compareAndSet(false, true)) {
                cont.resumeWith(
                    Result.success(
                        RouteOutcome(
                            modeUsed = RoutingMode.OFFLINE_PHONE_BRAIN,
                            replyText = "",
                            error = "Local Phone Brain rejected prompt."
                        )
                    )
                )
            }
        }
        return result
    }

    private fun updateMode(mode: RoutingMode) {
        _uiState.value = _uiState.value.copy(
            mode = mode,
            badgeText = mode.badgeText,
            isOnline = mode == RoutingMode.ONLINE_LAPTOP_BRAIN,
            pendingNotesCount = noteStore.listPending().size
        )
    }

    private fun refreshPendingNotesState(lastSyncSummary: String? = _uiState.value.lastSyncSummary) {
        val current = noteStore.listPending()
        _pendingNotes.value = current
        _uiState.value = _uiState.value.copy(
            pendingNotesCount = current.size,
            lastSyncSummary = lastSyncSummary
        )
    }
}
