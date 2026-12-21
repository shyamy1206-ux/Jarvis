package com.jarvis.agent

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

const val STATUS_QUEUED_PC_ASLEEP = "PC offline — will run when your laptop wakes up"

data class PendingTaskItem(
    val id: Long,
    val commandText: String,
    val sessionId: String,
    val status: String = STATUS_QUEUED_PC_ASLEEP,
    val createdAtMs: Long = System.currentTimeMillis(),
    val attempts: Int = 0,
    val lastError: String? = null
)

data class TaskReplaySummary(
    val attempted: Int = 0,
    val completed: Int = 0,
    val remaining: Int = 0,
    val stoppedOnOfflineError: Boolean = false
)

/**
 * Storage abstraction so Pending Laptop Tasks uses SQLite on Android and an in-memory fake in JVM unit tests.
 */
interface PendingTaskStore {
    fun insert(commandText: String, sessionId: String, status: String, createdAtMs: Long, lastError: String?): PendingTaskItem
    fun listAll(): List<PendingTaskItem>
    fun deleteById(id: Long): Boolean
    fun updateAttempt(id: Long, attempts: Int, lastError: String?, status: String)
    fun clearAll()
}

class InMemoryPendingTaskStore : PendingTaskStore {
    private val lock = Any()
    private var nextId = 1L
    private val rows = mutableListOf<PendingTaskItem>()

    override fun insert(
        commandText: String,
        sessionId: String,
        status: String,
        createdAtMs: Long,
        lastError: String?
    ): PendingTaskItem = synchronized(lock) {
        val item = PendingTaskItem(
            id = nextId++,
            commandText = commandText,
            sessionId = sessionId,
            status = status,
            createdAtMs = createdAtMs,
            attempts = 0,
            lastError = lastError
        )
        rows.add(item)
        item
    }

    override fun listAll(): List<PendingTaskItem> = synchronized(lock) {
        rows.sortedBy { it.id }
    }

    override fun deleteById(id: Long): Boolean = synchronized(lock) {
        rows.removeAll { it.id == id }
    }

    override fun updateAttempt(id: Long, attempts: Int, lastError: String?, status: String) = synchronized(lock) {
        val idx = rows.indexOfFirst { it.id == id }
        if (idx >= 0) {
            rows[idx] = rows[idx].copy(attempts = attempts, lastError = lastError, status = status)
        }
    }

    override fun clearAll() = synchronized(lock) {
        rows.clear()
    }
}

/**
 * Local SQLite persistence for Pending Laptop Tasks queued while the Windows PC is asleep or unreachable.
 */
class SqlitePendingTaskStore(context: Context) :
    SQLiteOpenHelper(context, DB_NAME, null, DB_VERSION), PendingTaskStore {

    companion object {
        private const val DB_NAME = "jarvis_pending_tasks.db"
        private const val DB_VERSION = 1
        private const val TABLE = "pending_laptop_tasks"
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                command_text TEXT NOT NULL,
                session_id TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at_ms INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT
            )
            """.trimIndent()
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        db.execSQL("DROP TABLE IF EXISTS $TABLE")
        onCreate(db)
    }

    override fun insert(
        commandText: String,
        sessionId: String,
        status: String,
        createdAtMs: Long,
        lastError: String?
    ): PendingTaskItem {
        val cv = ContentValues().apply {
            put("command_text", commandText)
            put("session_id", sessionId)
            put("status", status)
            put("created_at_ms", createdAtMs)
            put("attempts", 0)
            put("last_error", lastError)
        }
        val id = writableDatabase.insertOrThrow(TABLE, null, cv)
        return PendingTaskItem(
            id = id,
            commandText = commandText,
            sessionId = sessionId,
            status = status,
            createdAtMs = createdAtMs,
            attempts = 0,
            lastError = lastError
        )
    }

    override fun listAll(): List<PendingTaskItem> {
        val items = mutableListOf<PendingTaskItem>()
        readableDatabase.rawQuery(
            "SELECT id, command_text, session_id, status, created_at_ms, attempts, last_error FROM $TABLE ORDER BY id ASC",
            null
        ).use { cursor ->
            while (cursor.moveToNext()) {
                items.add(
                    PendingTaskItem(
                        id = cursor.getLong(0),
                        commandText = cursor.getString(1),
                        sessionId = cursor.getString(2),
                        status = cursor.getString(3),
                        createdAtMs = cursor.getLong(4),
                        attempts = cursor.getInt(5),
                        lastError = if (cursor.isNull(6)) null else cursor.getString(6)
                    )
                )
            }
        }
        return items
    }

    override fun deleteById(id: Long): Boolean {
        return writableDatabase.delete(TABLE, "id = ?", arrayOf(id.toString())) > 0
    }

    override fun updateAttempt(id: Long, attempts: Int, lastError: String?, status: String) {
        val cv = ContentValues().apply {
            put("attempts", attempts)
            put("last_error", lastError)
            put("status", status)
        }
        writableDatabase.update(TABLE, cv, "id = ?", arrayOf(id.toString()))
    }

    override fun clearAll() {
        writableDatabase.delete(TABLE, null, null)
    }
}

/**
 * Coordinates queueing laptop commands while offline and auto-replaying them in FIFO order on PC reconnect.
 */
class PendingTaskQueueManager(
    private val store: PendingTaskStore,
    private val nowMs: () -> Long = { System.currentTimeMillis() }
) {
    private val _tasks = MutableStateFlow(store.listAll())
    val tasks: StateFlow<List<PendingTaskItem>> = _tasks.asStateFlow()

    @Volatile
    private var replaying = false

    companion object {
        private val OFFLINE_ERROR_HINTS = listOf(
            "failed to connect",
            "connection refused",
            "unreachable",
            "timeout",
            "timed out",
            "unable to resolve host",
            "no route to host",
            "socket",
            "network",
            "asleep",
            "http 502",
            "http 503",
            "http 504"
        )

        private val PC_CONTROL_VERBS = listOf(
            "open ", "launch ", "start ", "close ", "quit ", "kill ",
            "lock", "sleep", "hibernate", "shutdown", "shut down", "restart", "reboot",
            "type ", "press ", "click ", "scroll ", "screenshot", "screen shot",
            "volume", "mute", "unmute", "brightness", "run ", "execute ",
            "notepad", "vs code", "vscode", "chrome", "terminal", "powershell", "cmd",
            "explorer", "file manager", "calculator", "spotify", "task manager"
        )

        private val PC_TARGET_HINTS = listOf(
            "laptop", "pc", "computer", "desktop", "windows", "notepad",
            "vs code", "vscode", "powershell", "cmd", "task manager",
            "lock", "sleep", "hibernate", "shutdown", "shut down", "restart", "reboot",
            "screenshot", "screen shot"
        )

        private val NO_PC_AGENT_HINTS = listOf(
            "no pc agent",
            "pc agent is offline",
            "pc agent offline",
            "pc is offline",
            "pc is asleep",
            "laptop is offline",
            "laptop is asleep",
            "no desktop agent",
            "device 'pc' is not connected",
            "device pc is not connected"
        )

        fun isPcUnreachableError(error: String?): Boolean {
            val lowered = error?.trim()?.lowercase().orEmpty()
            if (lowered.isBlank()) return false
            return OFFLINE_ERROR_HINTS.any { lowered.contains(it) }
        }

        /**
         * Returns true only for explicit PC-control requests (never for greetings or general chat).
         */
        fun isExplicitPcControlCommand(text: String?): Boolean {
            val lowered = text?.trim()?.lowercase().orEmpty()
            if (lowered.isBlank()) return false
            val hasVerb = PC_CONTROL_VERBS.any { lowered.contains(it) }
            val hasPcTarget = PC_TARGET_HINTS.any { lowered.contains(it) }
            return hasVerb && hasPcTarget
        }

        /**
         * Returns true when the Brain responded successfully but reported no PC agent online.
         */
        fun isNoPcAgentOnlineReply(text: String?): Boolean {
            val lowered = text?.trim()?.lowercase().orEmpty()
            if (lowered.isBlank()) return false
            return NO_PC_AGENT_HINTS.any { lowered.contains(it) }
        }

        /**
         * Converts raw OkHttp / HTTP failure strings into clear plain-English explanations.
         */
        fun describeUnreachableReason(error: String?): String {
            val raw = error?.trim().orEmpty()
            val lowered = raw.lowercase()
            return when {
                lowered.contains("http 401") || lowered.contains("http 403") || lowered.contains("unauthorized") ->
                    "Wrong Auth Token in Settings"
                lowered.contains("unable to resolve host") || lowered.contains("unknownhost") ->
                    "Laptop unreachable — check Server URL & Tailscale"
                lowered.contains("connection refused") ->
                    "Laptop refused connection — make sure JARVIS Brain is running"
                lowered.contains("timeout") || lowered.contains("timed out") ->
                    "Laptop unreachable (timed out) — check Settings & Tailscale"
                lowered.contains("failed to connect") || lowered.contains("no route to host") ||
                    lowered.contains("network") || lowered.contains("socket") || lowered.contains("unreachable") ->
                    "Laptop unreachable — check Settings & Tailscale"
                lowered.contains("http 502") || lowered.contains("http 503") || lowered.contains("http 504") ->
                    "JARVIS Brain is unavailable right now — try again in a moment"
                raw.isBlank() ->
                    "Laptop unreachable — check Settings & Tailscale"
                else ->
                    "Could not reach laptop: $raw"
            }
        }
    }

    fun refresh() {
        _tasks.value = store.listAll()
    }

    fun enqueue(
        commandText: String,
        sessionId: String,
        lastError: String? = null
    ): PendingTaskItem {
        val cleaned = commandText.trim()
        require(cleaned.isNotBlank()) { "Command text must not be empty." }
        val item = store.insert(
            commandText = cleaned,
            sessionId = sessionId.ifBlank { "android-phone-main" },
            status = STATUS_QUEUED_PC_ASLEEP,
            createdAtMs = nowMs(),
            lastError = lastError
        )
        refresh()
        return item
    }

    fun remove(id: Long): Boolean {
        val removed = store.deleteById(id)
        refresh()
        return removed
    }

    fun clearAll() {
        store.clearAll()
        refresh()
    }

    /**
     * Replay queued tasks FIFO once the PC is reachable again.
     * Stops immediately on another unreachable error so remaining tasks stay preserved for the next wake.
     */
    suspend fun replayPendingTasks(
        sender: suspend (PendingTaskItem) -> JarvisCommandResult
    ): TaskReplaySummary {
        if (replaying) {
            return TaskReplaySummary(remaining = store.listAll().size)
        }
        replaying = true
        var attempted = 0
        var completed = 0
        var stoppedOffline = false
        try {
            val snapshot = store.listAll()
            for (task in snapshot) {
                attempted++
                val res = sender(task)
                if (res.ok) {
                    store.deleteById(task.id)
                    completed++
                } else {
                    store.updateAttempt(
                        id = task.id,
                        attempts = task.attempts + 1,
                        lastError = res.error,
                        status = STATUS_QUEUED_PC_ASLEEP
                    )
                    if (isPcUnreachableError(res.error)) {
                        stoppedOffline = true
                        break
                    }
                }
            }
        } finally {
            replaying = false
            refresh()
        }
        return TaskReplaySummary(
            attempted = attempted,
            completed = completed,
            remaining = _tasks.value.size,
            stoppedOnOfflineError = stoppedOffline
        )
    }
}
