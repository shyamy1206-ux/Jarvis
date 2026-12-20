package com.jarvis.agent

import android.content.Context
import android.os.Looper
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Conversation
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import com.google.ai.edge.litertlm.Message
import com.google.ai.edge.litertlm.MessageCallback
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.io.Closeable
import java.io.File
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference

/**
 * Lifecycle state of the on-device LiteRT-LM engine.
 */
enum class LocalBrainState {
    UNINITIALIZED,
    INITIALIZING,
    READY,
    STREAMING,
    CLOSING,
    CLOSED,
    FAILED
}

/**
 * Callback interface for receiving streaming tokens from [LocalBrainManager].
 */
interface LocalStreamListener {
    fun onToken(chunk: String, accumulated: String)
    fun onCompleted(fullText: String, cancelled: Boolean)
    fun onError(error: Throwable)
}

/**
 * Thin seam around a single LiteRT-LM [Conversation] so lifecycle invariants are unit-testable
 * on the JVM without loading Android native libraries.
 */
interface LocalConversationHandle : AutoCloseable {
    fun sendMessageAsync(
        prompt: String,
        onChunk: (String) -> Unit,
        onDone: () -> Unit,
        onError: (Throwable) -> Unit
    )

    fun cancelProcess()
}

/**
 * Thin seam around a LiteRT-LM [Engine].
 */
interface LocalEngineHandle : AutoCloseable {
    fun initialize()
    fun createConversation(): LocalConversationHandle
    val backendLabel: String
}

/**
 * Factory producing [LocalEngineHandle] instances for a model file path and preferred backend.
 */
fun interface LocalEngineFactory {
    fun create(modelPath: String, useGpu: Boolean): LocalEngineHandle
}

/**
 * Locates `.litertlm` models stored in the app's private external/internal files directory.
 * Models are NEVER bundled inside `assets/` or packaged into the APK.
 */
object LocalModelStorage {
    const val MODELS_DIR_NAME = "models"
    const val DEFAULT_MODEL_FILE = "gemma-4-E2B-it.litertlm"
    const val FALLBACK_MODEL_FILE = "Qwen3-0.6B.litertlm"

    val SUPPORTED_MODEL_FILES: List<String> = listOf(DEFAULT_MODEL_FILE, FALLBACK_MODEL_FILE)

    fun expectedExternalModelsDir(context: Context): File =
        context.getExternalFilesDir(MODELS_DIR_NAME) ?: File(context.filesDir, MODELS_DIR_NAME)

    fun candidateModelDirs(context: Context): List<File> = buildList {
        context.getExternalFilesDir(MODELS_DIR_NAME)?.let(::add)
        add(File(context.filesDir, MODELS_DIR_NAME))
    }

    /**
     * Resolves an existing, non-empty `.litertlm` file inside app-private external or internal
     * storage (`files/models/`). Prefers [preferredFileName], then [DEFAULT_MODEL_FILE], then
     * [FALLBACK_MODEL_FILE], and finally any `*.litertlm` file found in the directory.
     */
    fun resolveModelFile(context: Context, preferredFileName: String? = null): File? {
        val orderedNames = buildList {
            preferredFileName?.takeIf { it.isNotBlank() }?.let(::add)
            SUPPORTED_MODEL_FILES.forEach { name -> if (name !in this) add(name) }
        }
        for (dir in candidateModelDirs(context)) {
            if (!dir.isDirectory) continue
            for (name in orderedNames) {
                val candidate = File(dir, name)
                if (candidate.isFile && candidate.length() > 0L) {
                    return candidate
                }
            }
            val anyLitertlm = dir.listFiles()
                ?.firstOrNull { it.isFile && it.name.endsWith(".litertlm", ignoreCase = true) && it.length() > 0L }
            if (anyLitertlm != null) {
                return anyLitertlm
            }
        }
        return null
    }
}

/**
 * Production [LocalEngineFactory] backed by Google's LiteRT-LM Kotlin API (`litertlm-android:0.18.0`).
 */
object LiteRtLmEngineFactory : LocalEngineFactory {
    override fun create(modelPath: String, useGpu: Boolean): LocalEngineHandle {
        val backend = if (useGpu) Backend.GPU() else Backend.CPU()
        val label = if (useGpu) "GPU" else "CPU"
        val config = EngineConfig(
            modelPath = modelPath,
            backend = backend
        )
        val engine = Engine(config)
        return object : LocalEngineHandle {
            override val backendLabel: String = label

            override fun initialize() {
                engine.initialize()
            }

            override fun createConversation(): LocalConversationHandle {
                val conversation: Conversation = engine.createConversation()
                return object : LocalConversationHandle {
                    override fun sendMessageAsync(
                        prompt: String,
                        onChunk: (String) -> Unit,
                        onDone: () -> Unit,
                        onError: (Throwable) -> Unit
                    ) {
                        conversation.sendMessageAsync(
                            prompt,
                            object : MessageCallback {
                                override fun onMessage(message: Message) {
                                    val chunk = message.toString()
                                    if (chunk.isNotEmpty()) {
                                        onChunk(chunk)
                                    }
                                }

                                override fun onDone() {
                                    onDone()
                                }

                                override fun onError(throwable: Throwable) {
                                    onError(throwable)
                                }
                            }
                        )
                    }

                    override fun cancelProcess() {
                        conversation.cancelProcess()
                    }

                    override fun close() {
                        conversation.close()
                    }
                }
            }

            override fun close() {
                engine.close()
            }
        }
    }
}

/**
 * Safe single-thread manager for the on-device LiteRT-LM [Engine].
 *
 * Guarantees:
 * - Every [Engine] and [Conversation] call (`initialize`, `sendMessageAsync`, `cancelProcess`,
 *   `close`) executes strictly on one dedicated background thread—never on the Android main thread.
 * - [close] executes native teardown at most once even under concurrent callers.
 * - `engine.close()` is NEVER called if `initialize()` failed or never completed.
 * - If a reply is streaming when [close] is called, active generation is cancelled first before
 *   closing the conversation and engine.
 */
class LocalBrainManager(
    private val engineFactory: LocalEngineFactory = LiteRtLmEngineFactory,
    private val preferGpu: Boolean = true,
    private val cancelAwaitTimeoutMs: Long = 2_000L,
    private val mainThreadCheck: () -> Boolean = { isAndroidMainThread() },
    private val workerThreadName: String = "jarvis-litertlm-worker"
) : Closeable {

    private val executor: ExecutorService = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, workerThreadName).apply { isDaemon = true }
    }

    private val _state = MutableStateFlow(LocalBrainState.UNINITIALIZED)
    val state: StateFlow<LocalBrainState> = _state.asStateFlow()

    private val _lastError = MutableStateFlow<String?>(null)
    val lastError: StateFlow<String?> = _lastError.asStateFlow()

    private val _activeModelPath = MutableStateFlow<String?>(null)
    val activeModelPath: StateFlow<String?> = _activeModelPath.asStateFlow()

    private val _activeBackend = MutableStateFlow<String?>(null)
    val activeBackend: StateFlow<String?> = _activeBackend.asStateFlow()

    // Guarded strictly by execution on `executor`, except `closeInitiated` which arbitrates callers.
    private var engine: LocalEngineHandle? = null
    private var conversation: LocalConversationHandle? = null
    private var engineInitialized: Boolean = false
    private var closeCompleted: Boolean = false
    private val closeInitiated = AtomicBoolean(false)

    // Stream tracking (volatile so async native callbacks on LiteRT-LM threads coordinate safely).
    private val streamGeneration = AtomicLong(0L)
    @Volatile
    private var activeStreamLatch: CountDownLatch? = null
    @Volatile
    private var activeStreamCancelled: Boolean = false

    private val workerThread = AtomicReference<Thread?>(null)

    /**
     * Initializes the LiteRT-LM engine on the dedicated single-thread executor.
     * Falls back from GPU to CPU automatically if GPU initialization fails.
     * Never calls `engine.close()` on an engine whose `initialize()` threw.
     */
    fun initializeAsync(modelPath: String): CompletableFuture<Result<String>> {
        val future = CompletableFuture<Result<String>>()
        if (closeInitiated.get()) {
            future.complete(Result.failure(IllegalStateException("LocalBrainManager is closed.")))
            return future
        }
        val submitted = submitToWorker {
            try {
                checkNotMainThread()
                if (closeInitiated.get() || _state.value == LocalBrainState.CLOSED) {
                    future.complete(Result.failure(IllegalStateException("LocalBrainManager is closed.")))
                    return@submitToWorker
                }
                if (engineInitialized && _activeModelPath.value == modelPath) {
                    future.complete(Result.success(_activeBackend.value ?: "CPU"))
                    return@submitToWorker
                }
                if (engineInitialized) {
                    teardownHandlesOnWorker()
                }
                val file = File(modelPath)
                if (!file.isFile || file.length() <= 0L) {
                    val err = IllegalArgumentException(
                        "Model file not found or empty: $modelPath. Push it to app storage with adb push."
                    )
                    _state.value = LocalBrainState.FAILED
                    _lastError.value = err.message
                    future.complete(Result.failure(err))
                    return@submitToWorker
                }

                _state.value = LocalBrainState.INITIALIZING
                _lastError.value = null

                val backendAttempts = if (preferGpu) listOf(true, false) else listOf(false)
                var lastFailure: Throwable? = null
                for (useGpu in backendAttempts) {
                    val candidate = try {
                        engineFactory.create(modelPath, useGpu)
                    } catch (exc: Throwable) {
                        lastFailure = exc
                        continue
                    }
                    try {
                        candidate.initialize()
                        // Only record engine + engineInitialized AFTER initialize() succeeds.
                        engine = candidate
                        engineInitialized = true
                        conversation = candidate.createConversation()
                        _activeModelPath.value = modelPath
                        _activeBackend.value = candidate.backendLabel
                        _state.value = LocalBrainState.READY
                        _lastError.value = null
                        future.complete(Result.success(candidate.backendLabel))
                        return@submitToWorker
                    } catch (exc: Throwable) {
                        // Do NOT call candidate.close() because initialize() failed.
                        lastFailure = exc
                    }
                }

                engine = null
                conversation = null
                engineInitialized = false
                _activeModelPath.value = null
                _activeBackend.value = null
                _state.value = LocalBrainState.FAILED
                val error = lastFailure ?: IllegalStateException("Failed to initialize LiteRT-LM engine.")
                _lastError.value = error.message ?: error::class.java.simpleName
                future.complete(Result.failure(error))
            } catch (exc: Throwable) {
                _state.value = LocalBrainState.FAILED
                _lastError.value = exc.message ?: exc::class.java.simpleName
                future.complete(Result.failure(exc))
            }
        }
        if (!submitted) {
            future.complete(Result.failure(IllegalStateException("LocalBrainManager executor is shut down.")))
        }
        return future
    }

    /**
     * Streams a reply for [prompt] on the dedicated single-thread executor.
     * Any previous active stream is cancelled first on the same executor before starting a new one.
     */
    fun streamReply(prompt: String, listener: LocalStreamListener): Boolean {
        if (prompt.isBlank()) {
            listener.onError(IllegalArgumentException("Prompt must not be blank."))
            return false
        }
        if (closeInitiated.get()) {
            listener.onError(IllegalStateException("LocalBrainManager is closed."))
            return false
        }
        return submitToWorker {
            checkNotMainThread()
            if (closeInitiated.get() || _state.value == LocalBrainState.CLOSED) {
                listener.onError(IllegalStateException("LocalBrainManager is closed."))
                return@submitToWorker
            }
            val conv = conversation
            if (!engineInitialized || conv == null) {
                listener.onError(
                    IllegalStateException("Local phone brain is not initialized (state=${_state.value}).")
                )
                return@submitToWorker
            }

            if (_state.value == LocalBrainState.STREAMING) {
                cancelActiveStreamOnWorker(conv)
            }

            val genId = streamGeneration.incrementAndGet()
            val latch = CountDownLatch(1)
            val finished = AtomicBoolean(false)
            val buffer = StringBuilder()
            activeStreamCancelled = false
            activeStreamLatch = latch
            _state.value = LocalBrainState.STREAMING

            try {
                conv.sendMessageAsync(
                    prompt = prompt,
                    onChunk = { chunk ->
                        if (streamGeneration.get() == genId && !activeStreamCancelled) {
                            synchronized(buffer) {
                                buffer.append(chunk)
                            }
                            listener.onToken(chunk, synchronized(buffer) { buffer.toString() })
                        }
                    },
                    onDone = {
                        if (finished.compareAndSet(false, true)) {
                            val wasCancelled = activeStreamCancelled || streamGeneration.get() != genId
                            val text = synchronized(buffer) { buffer.toString() }
                            markStreamEnded(genId, latch)
                            listener.onCompleted(text, wasCancelled)
                        }
                    },
                    onError = { error ->
                        if (finished.compareAndSet(false, true)) {
                            val wasCancelled = activeStreamCancelled || streamGeneration.get() != genId
                            val text = synchronized(buffer) { buffer.toString() }
                            markStreamEnded(genId, latch)
                            if (wasCancelled) {
                                listener.onCompleted(text, true)
                            } else {
                                _lastError.value = error.message ?: error::class.java.simpleName
                                listener.onError(error)
                            }
                        }
                    }
                )
            } catch (exc: Throwable) {
                if (finished.compareAndSet(false, true)) {
                    markStreamEnded(genId, latch)
                    _lastError.value = exc.message ?: exc::class.java.simpleName
                    listener.onError(exc)
                }
            }
        }
    }

    /**
     * Cancels any in-flight reply strictly on the dedicated single-thread executor.
     */
    fun cancelGeneration(): CompletableFuture<Unit> {
        val future = CompletableFuture<Unit>()
        if (closeInitiated.get()) {
            future.complete(Unit)
            return future
        }
        val submitted = submitToWorker {
            checkNotMainThread()
            val conv = conversation
            if (conv != null && _state.value == LocalBrainState.STREAMING) {
                cancelActiveStreamOnWorker(conv)
            }
            future.complete(Unit)
        }
        if (!submitted) {
            future.complete(Unit)
        }
        return future
    }

    /**
     * Safely closes the conversation and engine at most once on the dedicated worker thread.
     * - Never calls `engine.close()` if `initialize()` failed or never succeeded.
     * - If a reply is still streaming, calls `cancelProcess()` and waits briefly before closing.
     */
    override fun close() {
        if (!closeInitiated.compareAndSet(false, true)) {
            return
        }
        val onWorker = Thread.currentThread() === workerThread.get()
        if (onWorker) {
            closeOnWorker()
            executor.shutdown()
            return
        }
        val done = CompletableFuture<Unit>()
        val submitted = submitToWorker {
            try {
                closeOnWorker()
            } finally {
                done.complete(Unit)
            }
        }
        if (submitted) {
            try {
                done.get(cancelAwaitTimeoutMs + 2_000L, TimeUnit.MILLISECONDS)
            } catch (_: Exception) {
                // Bounded wait: ensure shutdown proceeds without stalling callers forever.
            }
        }
        executor.shutdown()
    }

    private fun closeOnWorker() {
        if (closeCompleted) return
        closeCompleted = true
        _state.value = LocalBrainState.CLOSING
        teardownHandlesOnWorker()
        _state.value = LocalBrainState.CLOSED
    }

    private fun teardownHandlesOnWorker() {
        val conv = conversation
        if (conv != null && (_state.value == LocalBrainState.STREAMING || activeStreamLatch != null)) {
            cancelActiveStreamOnWorker(conv)
        }
        try {
            conv?.close()
        } catch (_: Throwable) {
            // Best-effort teardown; never throw out of close().
        } finally {
            conversation = null
        }

        val eng = engine
        if (engineInitialized && eng != null) {
            try {
                eng.close()
            } catch (_: Throwable) {
                // Best-effort teardown; never double-close.
            }
        }
        engine = null
        engineInitialized = false
        _activeBackend.value = null
    }

    private fun cancelActiveStreamOnWorker(conv: LocalConversationHandle) {
        activeStreamCancelled = true
        val latch = activeStreamLatch
        try {
            conv.cancelProcess()
        } catch (_: Throwable) {
            // If cancelProcess throws, release latch wait safely and continue state recovery.
        }
        if (latch != null) {
            try {
                latch.await(cancelAwaitTimeoutMs, TimeUnit.MILLISECONDS)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
            }
        }
        activeStreamLatch = null
        if (!closeInitiated.get() && engineInitialized) {
            _state.value = LocalBrainState.READY
        }
    }

    private fun markStreamEnded(genId: Long, latch: CountDownLatch) {
        latch.countDown()
        if (streamGeneration.get() == genId) {
            activeStreamLatch = null
            if (!closeInitiated.get() && _state.value == LocalBrainState.STREAMING) {
                _state.value = if (engineInitialized) LocalBrainState.READY else LocalBrainState.FAILED
            }
        }
    }

    private fun submitToWorker(task: () -> Unit): Boolean {
        return try {
            executor.execute {
                workerThread.compareAndSet(null, Thread.currentThread())
                task()
            }
            true
        } catch (_: RejectedExecutionException) {
            false
        }
    }

    private fun checkNotMainThread() {
        check(!mainThreadCheck()) {
            "LiteRT-LM engine operations must NEVER execute on the Android main thread."
        }
    }

    companion object {
        private fun isAndroidMainThread(): Boolean {
            return try {
                val mainLooper = Looper.getMainLooper()
                mainLooper != null && Looper.myLooper() === mainLooper
            } catch (_: Throwable) {
                // Pure JVM unit tests without Robolectric / Android Looper.
                false
            }
        }
    }
}
