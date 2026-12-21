package com.jarvis.agent

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume

data class PairingQrPayload(
    val serverUrl: String,
    val wsUrl: String,
    val authToken: String,
    val deviceName: String = "JARVIS PC Brain"
)

data class PendingApprovalItem(
    val approvalId: String,
    val kind: String,
    val title: String,
    val description: String,
    val requester: String = "JARVIS",
    val targetDevice: String = "pc"
)

data class ApprovalResolution(
    val message: String,
    val clientActions: List<JSONObject> = emptyList()
)

data class JarvisCommandResult(
    val ok: Boolean,
    val replyText: String,
    val language: String = "en",
    val confirmationRequired: Boolean = false,
    val pendingConfirmation: PendingApprovalItem? = null,
    val clientActions: List<JSONObject> = emptyList(),
    val offlineMode: Boolean = false,
    val error: String? = null
)

data class AgentStepDecision(
    val action: String,
    val targetApp: String = "",
    val nodeIndex: Int? = null,
    val x: Int? = null,
    val y: Int? = null,
    val text: String = "",
    val submit: Boolean = false,
    val direction: String = "down",
    val reason: String = "",
    val requiresConfirmation: Boolean = false,
    val blocked: Boolean = false,
    val blockReason: String = "",
    val chatSessionId: String = "",
    val usedFallback: Boolean = false
)

data class SolveDocumentResult(
    val ok: Boolean,
    val sessionId: String,
    val answer: String,
    val language: String = "en",
    val questionCount: Int = 0,
    val marksPerQuestion: Int? = null,
    val sourceName: String = "",
    val usedFilesApi: Boolean = false
)

/**
 * Pure-Kotlin helpers for QR pairing, URL normalization, approvals, quick actions,
 * Wake-on-LAN, and Show Jarvis camera vision against the Windows JARVIS Brain server.
 */
object JarvisEndpoints {

    const val DEFAULT_CLOUD_BRAIN_URL = "https://jarvis-brain-ze5i.onrender.com"

    /**
     * Convert any user-entered URL (http://, https://, ws://, wss://, or bare host:port)
     * into a normalized HTTP(S) base URL without trailing slash.
     * For HTTPS/WSS Render/cloud URLs, strips an accidental `:8000` port.
     */
    fun normalizeHttpBase(raw: String): String? {
        val cleaned = raw.trim()
        if (cleaned.isBlank()) return null
        val withScheme = when {
            cleaned.startsWith("https://", ignoreCase = true) -> cleaned
            cleaned.startsWith("http://", ignoreCase = true) -> cleaned
            cleaned.startsWith("wss://", ignoreCase = true) -> "https://" + cleaned.substring(6)
            cleaned.startsWith("ws://", ignoreCase = true) -> "http://" + cleaned.substring(5)
            cleaned.contains(".onrender.com", ignoreCase = true) -> "https://$cleaned"
            else -> "http://$cleaned"
        }
        val base = withScheme
            .substringBefore("/ws/")
            .trimEnd('/')
            .takeIf { it.startsWith("http://") || it.startsWith("https://") }
            ?: return null
        return if (base.startsWith("https://", ignoreCase = true) && base.endsWith(":8000")) {
            base.removeSuffix(":8000")
        } else {
            base
        }
    }

    /**
     * Convert any server URL into the authenticated agent WebSocket endpoint (`/ws/agent`).
     */
    fun buildAgentWsUrl(rawServerUrl: String): String? {
        val httpBase = normalizeHttpBase(rawServerUrl) ?: return null
        val wsBase = when {
            httpBase.startsWith("https://") -> "wss://" + httpBase.substring(8)
            httpBase.startsWith("http://") -> "ws://" + httpBase.substring(7)
            else -> return null
        }
        return "$wsBase/ws/agent"
    }

    /**
     * Convert any server URL into the authenticated camera vision WebSocket endpoint (`/ws/vision`).
     */
    fun buildVisionWsUrl(rawServerUrl: String): String? {
        val httpBase = normalizeHttpBase(rawServerUrl) ?: return null
        val wsBase = when {
            httpBase.startsWith("https://") -> "wss://" + httpBase.substring(8)
            httpBase.startsWith("http://") -> "ws://" + httpBase.substring(7)
            else -> return null
        }
        return "$wsBase/ws/vision"
    }

    /**
     * Convert any server URL into the authenticated Live 1-FPS Camera Eyes WebSocket (`/ws/live`).
     */
    fun buildLiveWsUrl(rawServerUrl: String, model: String = LiveCoachConfig.DEFAULT_MODEL): String? {
        val httpBase = normalizeHttpBase(rawServerUrl) ?: return null
        val wsBase = when {
            httpBase.startsWith("https://") -> "wss://" + httpBase.substring(8)
            httpBase.startsWith("http://") -> "ws://" + httpBase.substring(7)
            else -> return null
        }
        val safeModel = LiveCoachConfig.normalizeModel(model)
        return "$wsBase/ws/live?model=$safeModel"
    }

    /**
     * Parse the JSON payload generated by `brain/app_settings.py`:
     * `{"type":"jarvis_pair","v":1,"url":"http://192.168.1.42:8000","token":"...","name":"..."}`
     */
    fun parsePairingQrPayload(rawQrText: String): PairingQrPayload? {
        val text = rawQrText.trim()
        if (text.isBlank()) return null
        return try {
            val obj = JSONObject(text)
            val urlRaw = obj.optString("url", "").ifBlank { obj.optString("server_url", "") }
            val token = obj.optString("token", "").ifBlank { obj.optString("auth_token", "") }.trim()
            val httpBase = normalizeHttpBase(urlRaw) ?: return null
            val wsUrl = buildAgentWsUrl(httpBase) ?: return null
            if (token.isBlank()) return null
            PairingQrPayload(
                serverUrl = httpBase,
                wsUrl = wsUrl,
                authToken = token,
                deviceName = obj.optString("name", "JARVIS PC Brain").ifBlank { "JARVIS PC Brain" }
            )
        } catch (_: Exception) {
            null
        }
    }
}

class JarvisApiClient(
    private val http: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(75, TimeUnit.SECONDS)
        .readTimeout(75, TimeUnit.SECONDS)
        .writeTimeout(75, TimeUnit.SECONDS)
        .build()
) {
    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    suspend fun fetchPendingApprovals(rawServerUrl: String, authToken: String): Result<List<PendingApprovalItem>> =
        withContext(Dispatchers.IO) {
            val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
                ?: return@withContext Result.failure(IllegalArgumentException("Server URL is not configured."))
            try {
                val reqBuilder = Request.Builder().url("$base/api/dashboard/state").get()
                if (authToken.isNotBlank()) {
                    reqBuilder.addHeader("Authorization", "Bearer $authToken")
                }
                http.newCall(reqBuilder.build()).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        return@withContext Result.failure(IllegalStateException("HTTP ${resp.code}"))
                    }
                    val root = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
                    val arr = root.optJSONArray("approvals")
                    val items = mutableListOf<PendingApprovalItem>()
                    if (arr != null) {
                        for (i in 0 until arr.length()) {
                            val obj = arr.optJSONObject(i) ?: continue
                            val id = obj.optString("approval_id", "").trim()
                            if (id.isBlank()) continue
                            items.add(
                                PendingApprovalItem(
                                    approvalId = id,
                                    kind = obj.optString("kind", "confirmation"),
                                    title = obj.optString("title", "Approval Required"),
                                    description = obj.optString("description", ""),
                                    requester = obj.optString("requester", "JARVIS"),
                                    targetDevice = obj.optString("target_device", "pc")
                                )
                            )
                        }
                    }
                    Result.success(items)
                }
            } catch (exc: Exception) {
                Result.failure(exc)
            }
        }

    suspend fun resolveApproval(
        rawServerUrl: String,
        authToken: String,
        approvalId: String,
        approved: Boolean
    ): Result<String> = resolveApprovalWithActions(rawServerUrl, authToken, approvalId, approved).map { it.message }

    suspend fun resolveApprovalWithActions(
        rawServerUrl: String,
        authToken: String,
        approvalId: String,
        approved: Boolean
    ): Result<ApprovalResolution> = withContext(Dispatchers.IO) {
        val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
            ?: return@withContext Result.failure(IllegalArgumentException("Server URL is not configured."))
        try {
            val body = JSONObject().put("approved", approved).toString().toRequestBody(jsonMedia)
            val reqBuilder = Request.Builder()
                .url("$base/api/dashboard/approvals/$approvalId")
                .post(body)
            if (authToken.isNotBlank()) {
                reqBuilder.addHeader("Authorization", "Bearer $authToken")
            }
            http.newCall(reqBuilder.build()).execute().use { resp ->
                if (resp.isSuccessful) {
                    val raw = resp.body?.string().orEmpty().ifBlank { "{}" }
                    val obj = try { JSONObject(raw) } catch (_: Exception) { JSONObject() }
                    val msg = obj.optString("assistant_text", "")
                        .ifBlank { if (approved) "Approved action." else "Denied action." }
                    val actions = mutableListOf<JSONObject>()
                    val arr = obj.optJSONArray("client_actions")
                    if (arr != null) {
                        for (i in 0 until arr.length()) {
                            arr.optJSONObject(i)?.let { actions.add(it) }
                        }
                    }
                    Result.success(ApprovalResolution(message = msg, clientActions = actions))
                } else {
                    Result.failure(IllegalStateException("Approval failed (HTTP ${resp.code})"))
                }
            }
        } catch (exc: Exception) {
            Result.failure(exc)
        }
    }

    suspend fun fetchPcAgentConnected(rawServerUrl: String, authToken: String): Result<Boolean> =
        withContext(Dispatchers.IO) {
            val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
                ?: return@withContext Result.failure(IllegalArgumentException("Server URL is not configured."))
            try {
                val reqBuilder = Request.Builder().url("$base/api/dashboard/state").get()
                if (authToken.isNotBlank()) {
                    reqBuilder.addHeader("Authorization", "Bearer $authToken")
                }
                http.newCall(reqBuilder.build()).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        return@withContext Result.failure(IllegalStateException("HTTP ${resp.code}"))
                    }
                    val root = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
                    Result.success(root.optBoolean("pc_agent_connected", true))
                }
            } catch (exc: Exception) {
                Result.failure(exc)
            }
        }

    suspend fun checkHealth(rawServerUrl: String, authToken: String): Result<String> =
        withContext(Dispatchers.IO) {
            val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
                ?: return@withContext Result.failure(IllegalArgumentException("Enter a valid Server URL."))
            val isCloud = base.startsWith("https://", ignoreCase = true)
            var pcConnected = false
            try {
                val healthReq = Request.Builder().url("$base/health").get().build()
                http.newCall(healthReq).execute().use { healthResp ->
                    if (!healthResp.isSuccessful) {
                        return@withContext Result.failure(
                            IllegalStateException(
                                if (isCloud) "Cannot reach cloud JARVIS — check your internet connection"
                                else "Cannot reach laptop — check Wi-Fi or Tailscale"
                            )
                        )
                    }
                    val healthJson = JSONObject(healthResp.body?.string().orEmpty().ifBlank { "{}" })
                    pcConnected = healthJson.optBoolean("pc_agent_connected", false)
                }
                val authReqBuilder = Request.Builder().url("$base/api/dashboard/state").get()
                if (authToken.isNotBlank()) {
                    authReqBuilder.addHeader("Authorization", "Bearer $authToken")
                }
                http.newCall(authReqBuilder.build()).execute().use { authResp ->
                    if (authResp.code == 401 || authResp.code == 403) {
                        return@withContext Result.failure(IllegalStateException("Wrong Auth Token in Settings"))
                    }
                    if (!authResp.isSuccessful) {
                        return@withContext Result.failure(IllegalStateException("Server error (HTTP ${authResp.code})"))
                    }
                    val stateJson = JSONObject(authResp.body?.string().orEmpty().ifBlank { "{}" })
                    if (stateJson.has("pc_agent_connected")) {
                        pcConnected = stateJson.optBoolean("pc_agent_connected", pcConnected)
                    }
                    val okMsg = if (isCloud) {
                        if (pcConnected) "Connected to cloud JARVIS (PC online)"
                        else "Connected to cloud JARVIS (PC offline)"
                    } else {
                        "Connected to laptop"
                    }
                    Result.success(okMsg)
                }
            } catch (_: Exception) {
                Result.failure(
                    IllegalStateException(
                        if (isCloud) "Cannot reach cloud JARVIS — check your internet connection"
                        else "Cannot reach laptop — check Wi-Fi or Tailscale"
                    )
                )
            }
        }

    suspend fun runSystemCheck(rawServerUrl: String, authToken: String): Result<String> =
        withContext(Dispatchers.IO) {
            val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
                ?: return@withContext Result.failure(IllegalArgumentException("Server URL is not configured."))
            try {
                val reqBuilder = Request.Builder()
                    .url("$base/api/dashboard/diagnostics")
                    .post("{}".toRequestBody(jsonMedia))
                if (authToken.isNotBlank()) {
                    reqBuilder.addHeader("Authorization", "Bearer $authToken")
                }
                http.newCall(reqBuilder.build()).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        return@withContext Result.failure(IllegalStateException("System check HTTP ${resp.code}"))
                    }
                    val body = resp.body?.string().orEmpty()
                    val obj = JSONObject(body.ifBlank { "{}" })
                    val summary = obj.optString("summary", "")
                        .ifBlank { obj.optString("status", "PC Brain OK") }
                    Result.success(summary)
                }
            } catch (exc: Exception) {
                Result.failure(exc)
            }
        }

    suspend fun sendCommand(
        rawServerUrl: String,
        authToken: String,
        text: String,
        sessionId: String
    ): JarvisCommandResult = withContext(Dispatchers.IO) {
        val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
            ?: return@withContext JarvisCommandResult(
                ok = false,
                replyText = "",
                error = "Server URL is not configured."
            )
        try {
            val payload = JSONObject()
                .put("text", text)
                .put("session_id", sessionId)
                .put("source_device", "android")
                .toString()
                .toRequestBody(jsonMedia)
            val reqBuilder = Request.Builder()
                .url("$base/api/dashboard/command")
                .post(payload)
            if (authToken.isNotBlank()) {
                reqBuilder.addHeader("Authorization", "Bearer $authToken")
            }
            http.newCall(reqBuilder.build()).execute().use { resp ->
                if (!resp.isSuccessful) {
                    val errMsg = when (resp.code) {
                        401, 403 -> "PC Brain HTTP ${resp.code}: Wrong Auth Token in Settings"
                        else -> "PC Brain HTTP ${resp.code}"
                    }
                    return@withContext JarvisCommandResult(
                        ok = false,
                        replyText = "",
                        error = errMsg
                    )
                }
                val obj = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
                val replyText = obj.optString("assistant_text", "")
                val pendingObj = obj.optJSONObject("pending_confirmation")
                val pendingItem = if (pendingObj != null) {
                    val confId = pendingObj.optString("confirmation_id", "").trim()
                    if (confId.isNotBlank()) {
                        val toolLabel = pendingObj.optString("tool_name", "action").replace('_', ' ')
                        val desc = pendingObj.optString("reason", "")
                            .ifBlank { pendingObj.optString("spoken_prompt", "") }
                            .ifBlank { replyText }
                        PendingApprovalItem(
                            approvalId = confId,
                            kind = pendingObj.optString("kind", "confirmation"),
                            title = "Confirm: $toolLabel",
                            description = desc,
                            requester = "JARVIS",
                            targetDevice = pendingObj.optString("target", "pc")
                        )
                    } else null
                } else null
                val actions = mutableListOf<JSONObject>()
                val actionsArr = obj.optJSONArray("client_actions")
                if (actionsArr != null) {
                    for (i in 0 until actionsArr.length()) {
                        actionsArr.optJSONObject(i)?.let { actions.add(it) }
                    }
                }
                JarvisCommandResult(
                    ok = true,
                    replyText = replyText,
                    language = obj.optString("language", "en"),
                    confirmationRequired = obj.optBoolean("confirmation_required", false),
                    pendingConfirmation = pendingItem,
                    clientActions = actions,
                    offlineMode = obj.optBoolean("offline_mode", false),
                    error = obj.optString("error", "").takeIf { it.isNotBlank() && it != "null" }
                )
            }
        } catch (exc: Exception) {
            JarvisCommandResult(
                ok = false,
                replyText = "",
                error = exc.message ?: "Network error"
            )
        }
    }

    suspend fun sendWakeOnLan(macAddress: String, broadcastIp: String = "255.255.255.255"): Result<String> =
        withContext(Dispatchers.IO) {
            val hex = macAddress.replace(Regex("[^0-9a-fA-F]"), "")
            if (hex.length != 12) {
                return@withContext Result.failure(IllegalArgumentException("Enter a valid 12-hex PC MAC address in Settings."))
            }
            try {
                val macBytes = ByteArray(6) { i ->
                    hex.substring(i * 2, i * 2 + 2).toInt(16).toByte()
                }
                val packet = ByteArray(102)
                for (i in 0 until 6) packet[i] = 0xFF.toByte()
                for (r in 0 until 16) {
                    System.arraycopy(macBytes, 0, packet, 6 + r * 6, 6)
                }
                DatagramSocket().use { socket ->
                    socket.broadcast = true
                    val addr = InetAddress.getByName(broadcastIp.ifBlank { "255.255.255.255" })
                    socket.send(DatagramPacket(packet, packet.size, addr, 9))
                }
                Result.success("Wake-on-LAN packet sent to $macAddress.")
            } catch (exc: Exception) {
                Result.failure(exc)
            }
        }

    /**
     * Send a captured JPEG image (base64) to the Brain's authenticated `/ws/vision` endpoint.
     */
    suspend fun askVision(
        rawServerUrl: String,
        authToken: String,
        imageBase64: String,
        prompt: String
    ): Result<String> = withContext(Dispatchers.IO) {
        val visionWsUrl = JarvisEndpoints.buildVisionWsUrl(rawServerUrl)
            ?: return@withContext Result.failure(IllegalArgumentException("Set your Windows Jarvis Server URL in Settings first."))
        if (authToken.isBlank()) {
            return@withContext Result.failure(IllegalArgumentException("Set JARVIS_AUTH_TOKEN (or scan QR) in Settings first."))
        }

        val wsClient = OkHttpClient.Builder()
            .connectTimeout(75, TimeUnit.SECONDS)
            .readTimeout(75, TimeUnit.SECONDS)
            .writeTimeout(75, TimeUnit.SECONDS)
            .build()

        suspendCancellableCoroutine { cont ->
            val request = Request.Builder()
                .url(visionWsUrl)
                .addHeader("Authorization", "Bearer $authToken")
                .build()

            val socket = wsClient.newWebSocket(request, object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    val q = prompt.ifBlank { "Explain what you see clearly and concisely." }
                    val frame = JSONObject()
                        .put("image_base64", imageBase64)
                        .put("question", q)
                        .put("prompt", q)
                    webSocket.send(frame.toString())
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    if (!cont.isActive) return
                    try {
                        val obj = JSONObject(text)
                        val type = obj.optString("type", "")
                        if (type == "error") {
                            cont.resume(Result.failure(IllegalStateException(obj.optString("error", "Vision error"))))
                        } else {
                            val reply = obj.optString("text", "")
                                .ifBlank { obj.optString("reply", "") }
                                .ifBlank { obj.optString("description", "") }
                                .ifBlank { text }
                            cont.resume(Result.success(reply))
                        }
                    } catch (exc: Exception) {
                        cont.resume(Result.failure(exc))
                    } finally {
                        webSocket.close(1000, "Done")
                    }
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    if (cont.isActive) {
                        cont.resume(Result.failure(t))
                    }
                }
            })

            cont.invokeOnCancellation {
                socket.cancel()
            }
        }
    }

    /** Calls POST /agent/step to get ONE atomic UI action for the universal screen agent. */
    suspend fun requestAgentStep(
        rawServerUrl: String,
        authToken: String,
        goal: String,
        currentPackage: String,
        nodes: List<UiNodeSnapshot>,
        screenshotBase64: String,
        history: List<JSONObject>,
        stepNumber: Int,
        maxSteps: Int = 25,
        sessionId: String = "android-agent",
        sharedFileReceived: Boolean = false,
        sharedFileName: String = ""
    ): Result<AgentStepDecision> = withContext(Dispatchers.IO) {
        val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
            ?: return@withContext Result.failure(IllegalArgumentException("Server URL is not configured."))
        try {
            val nodesArr = JSONArray().apply { nodes.forEach { put(it.toJson()) } }
            val histArr = JSONArray().apply { history.forEach { put(it) } }
            val payload = JSONObject()
                .put("goal", goal)
                .put("currentPackage", currentPackage)
                .put("nodes", nodesArr)
                .put("screenshotBase64", screenshotBase64)
                .put("history", histArr)
                .put("stepNumber", stepNumber)
                .put("maxSteps", maxSteps)
                .put("sessionId", sessionId)
                .put("sharedFileReceived", sharedFileReceived)
                .put("sharedFileName", sharedFileName)
                .toString()
                .toRequestBody(jsonMedia)
            val reqBuilder = Request.Builder()
                .url("$base/agent/step")
                .post(payload)
            if (authToken.isNotBlank()) {
                reqBuilder.addHeader("Authorization", "Bearer $authToken")
            }
            http.newCall(reqBuilder.build()).execute().use { resp ->
                if (!resp.isSuccessful) {
                    return@withContext Result.failure(IllegalStateException("Agent step HTTP ${resp.code}"))
                }
                val obj = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
                Result.success(
                    AgentStepDecision(
                        action = obj.optString("action", "ask_user"),
                        targetApp = obj.optString("target_app", ""),
                        nodeIndex = if (obj.isNull("node_index")) null else obj.optInt("node_index"),
                        x = if (obj.isNull("x")) null else obj.optInt("x"),
                        y = if (obj.isNull("y")) null else obj.optInt("y"),
                        text = obj.optString("text", ""),
                        submit = obj.optBoolean("submit", false),
                        direction = obj.optString("direction", "down"),
                        reason = obj.optString("reason", ""),
                        requiresConfirmation = obj.optBoolean("requires_confirmation", false),
                        blocked = obj.optBoolean("blocked", false),
                        blockReason = obj.optString("block_reason", ""),
                        chatSessionId = obj.optString("chat_session_id", ""),
                        usedFallback = obj.optBoolean("used_fallback", false)
                    )
                )
            }
        } catch (exc: Exception) {
            Result.failure(exc)
        }
    }

    /** Calls POST /agent/solve_document with uploaded bytes (PDF/image/Office) and/or plain text. */
    suspend fun solveDocument(
        rawServerUrl: String,
        authToken: String,
        instruction: String,
        textContent: String = "",
        fileBytes: ByteArray? = null,
        filename: String = "document.pdf",
        mimeType: String = "application/pdf",
        sessionId: String = ""
    ): Result<SolveDocumentResult> = withContext(Dispatchers.IO) {
        val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
            ?: return@withContext Result.failure(IllegalArgumentException("Server URL is not configured."))
        try {
            val multipart = MultipartBody.Builder().setType(MultipartBody.FORM)
                .addFormDataPart("instruction", instruction)
            if (textContent.isNotBlank()) {
                multipart.addFormDataPart("text", textContent)
            }
            if (sessionId.isNotBlank()) {
                multipart.addFormDataPart("session_id", sessionId)
            }
            if (filename.isNotBlank()) {
                multipart.addFormDataPart("source_name", filename)
            }
            if (fileBytes != null && fileBytes.isNotEmpty()) {
                val safeMime = mimeType.ifBlank { "application/octet-stream" }.toMediaType()
                multipart.addFormDataPart(
                    "file",
                    filename.ifBlank { "document.bin" },
                    fileBytes.toRequestBody(safeMime)
                )
            }
            val reqBuilder = Request.Builder()
                .url("$base/agent/solve_document")
                .post(multipart.build())
            if (authToken.isNotBlank()) {
                reqBuilder.addHeader("Authorization", "Bearer $authToken")
            }
            http.newCall(reqBuilder.build()).execute().use { resp ->
                if (!resp.isSuccessful) {
                    return@withContext Result.failure(IllegalStateException("Solve document HTTP ${resp.code}"))
                }
                val obj = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
                Result.success(
                    SolveDocumentResult(
                        ok = obj.optBoolean("ok", true),
                        sessionId = obj.optString("session_id", ""),
                        answer = obj.optString("answer", ""),
                        language = obj.optString("language", "en"),
                        questionCount = obj.optInt("question_count", 0),
                        marksPerQuestion = if (obj.isNull("marks_per_question")) null else obj.optInt("marks_per_question"),
                        sourceName = obj.optString("source_name", ""),
                        usedFilesApi = obj.optBoolean("used_files_api", false)
                    )
                )
            }
        } catch (exc: Exception) {
            Result.failure(exc)
        }
    }

    /** Fetches saved messages for a solved chat session from GET /agent/session/{id}/messages. */
    suspend fun fetchAgentSessionMessages(
        rawServerUrl: String,
        authToken: String,
        sessionId: String,
        limit: Int = 30
    ): Result<List<ChatMessage>> = withContext(Dispatchers.IO) {
        val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
            ?: return@withContext Result.failure(IllegalArgumentException("Server URL is not configured."))
        try {
            val reqBuilder = Request.Builder()
                .url("$base/agent/session/${java.net.URLEncoder.encode(sessionId, "UTF-8")}/messages?limit=$limit")
                .get()
            if (authToken.isNotBlank()) {
                reqBuilder.addHeader("Authorization", "Bearer $authToken")
            }
            http.newCall(reqBuilder.build()).execute().use { resp ->
                if (!resp.isSuccessful) {
                    return@withContext Result.failure(IllegalStateException("Session fetch HTTP ${resp.code}"))
                }
                val root = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
                val arr = root.optJSONArray("messages") ?: JSONArray()
                val items = mutableListOf<ChatMessage>()
                for (i in 0 until arr.length()) {
                    val m = arr.optJSONObject(i) ?: continue
                    val role = m.optString("role", "assistant")
                    items.add(
                        ChatMessage(
                            text = m.optString("content", ""),
                            isUser = role.equals("user", ignoreCase = true),
                            language = m.optString("language", "en")
                        )
                    )
                }
                Result.success(items)
            }
        } catch (exc: Exception) {
            Result.failure(exc)
        }
    }

    /** Sends a quick test push alert via POST /api/dashboard/ntfy/test. */
    suspend fun sendTestNotification(
        rawServerUrl: String,
        authToken: String
    ): Result<String> = withContext(Dispatchers.IO) {
        val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
            ?: return@withContext Result.failure(IllegalArgumentException("Server URL is not configured."))
        try {
            val reqBuilder = Request.Builder()
                .url("$base/api/dashboard/ntfy/test")
                .post("{}".toRequestBody(jsonMedia))
            if (authToken.isNotBlank()) {
                reqBuilder.addHeader("Authorization", "Bearer $authToken")
            }
            http.newCall(reqBuilder.build()).execute().use { resp ->
                val raw = resp.body?.string().orEmpty().ifBlank { "{}" }
                val obj = try { JSONObject(raw) } catch (_: Exception) { JSONObject() }
                if (!resp.isSuccessful) {
                    val detail = obj.optString("detail", "HTTP ${resp.code}")
                    return@withContext Result.failure(IllegalStateException(detail))
                }
                if (obj.optBoolean("ok", false)) {
                    Result.success("Test notification sent to your ntfy topic!")
                } else {
                    Result.failure(IllegalStateException(obj.optString("error", obj.optString("reason", "Could not send test notification."))))
                }
            }
        } catch (exc: Exception) {
            Result.failure(exc)
        }
    }

    /** Updates daily morning briefing toggle and time via POST /api/dashboard/briefing/config. */
    suspend fun updateBriefingConfig(
        rawServerUrl: String,
        authToken: String,
        enabled: Boolean,
        time: String
    ): Result<Boolean> = withContext(Dispatchers.IO) {
        val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
            ?: return@withContext Result.failure(IllegalArgumentException("Server URL is not configured."))
        try {
            val payload = JSONObject()
                .put("enabled", enabled)
                .put("time", time)
                .toString()
                .toRequestBody(jsonMedia)
            val reqBuilder = Request.Builder()
                .url("$base/api/dashboard/briefing/config")
                .post(payload)
            if (authToken.isNotBlank()) {
                reqBuilder.addHeader("Authorization", "Bearer $authToken")
            }
            http.newCall(reqBuilder.build()).execute().use { resp ->
                if (!resp.isSuccessful) {
                    return@withContext Result.failure(IllegalStateException("HTTP ${resp.code}"))
                }
                Result.success(true)
            }
        } catch (exc: Exception) {
            Result.failure(exc)
        }
    }
}
