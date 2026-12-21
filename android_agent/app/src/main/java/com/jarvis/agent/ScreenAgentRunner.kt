package com.jarvis.agent

import android.content.Context
import android.content.Intent
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import org.json.JSONObject
import kotlin.coroutines.resume

/**
 * Universal cross-app "See -> Think -> Act" screen-agent executor.
 *
 * Works across any normal Android app (WhatsApp, Gmail, Chrome, Drive, Notes, Docs, Gemini app,
 * YouTube, Instagram, PDF viewers, Files, etc.) with strict on-device guardrails:
 * - Hard UPI/banking/payment/password-manager/security blocklist
 * - Human Allow/Deny confirmation before final irreversible taps (Send/Pay/Delete/Submit/...)
 * - Max 25 steps & repeat-screen stall detection (3 identical screens -> clean stop)
 * - Tiny floating Stop pill shown ONLY while actively running
 * - Supports Share Sheet handoff (`Share -> JARVIS`) -> `POST /agent/solve_document` -> open chat
 */
class ScreenAgentRunner(
    private val context: Context,
    private val apiClient: JarvisApiClient,
    private val actionExecutor: AndroidActionExecutor,
    private val scope: CoroutineScope,
    private val onProgress: (status: String, speak: Boolean) -> Unit,
    private val onConfirmRequired: (title: String, description: String, callback: (Boolean) -> Unit) -> Unit,
    private val onOpenSolvedChat: (sessionId: String, summary: String, answer: String, language: String) -> Unit,
    private val onFinished: (summary: String, ok: Boolean) -> Unit
) {
    companion object {
        const val MAX_STEPS = 25
        const val MAX_STALL_REPEATS = 3
    }

    private var activeJob: Job? = null

    @Volatile
    var isRunning: Boolean = false
        private set

    @Volatile
    var activeGoal: String = ""
        private set

    @Volatile
    var waitingForSharedFile: Boolean = false
        private set

    fun start(
        goal: String,
        serverUrl: String,
        authToken: String,
        sessionId: String = "android-agent"
    ) {
        cancel(quiet = true)
        val service = JarvisAccessibilityService.instance
        if (service == null) {
            onFinished(
                "Turn on Cross-App Control in Settings so I can work across apps.",
                false
            )
            return
        }

        activeGoal = goal.trim()
        waitingForSharedFile = false
        isRunning = true

        service.showStopPill {
            cancel(quiet = false)
        }

        activeJob = scope.launch(Dispatchers.Main) {
            val history = mutableListOf<JSONObject>()
            var lastSignature = ""
            var repeatCount = 0

            try {
                onProgress("Starting task...", true)
                for (step in 1..MAX_STEPS) {
                    if (!isRunning) break

                    // 1. Capture live screen (compact UI tree + conditional screenshot).
                    val (pkg, nodes) = service.captureCompactNodes()
                    val screenTexts = nodes.mapNotNull { it.text.ifBlank { it.desc }.takeIf(String::isNotBlank) }

                    // Local hard blocklist BEFORE sending anything to the cloud.
                    val (blocked, blockReason) = ScreenAgentSafety.checkPackageBlocked(pkg, screenTexts)
                    if (blocked) {
                        onProgress("Stopped for UPI/banking safety.", true)
                        onFinished(blockReason, false)
                        return@launch
                    }

                    val sig = "$pkg|" + nodes.take(40).joinToString("|") { "${it.text}:${it.desc}:${it.bounds}" }
                    if (sig == lastSignature && sig.isNotEmpty()) {
                        repeatCount += 1
                        if (repeatCount >= MAX_STALL_REPEATS) {
                            onFinished(
                                "I stopped because the screen did not change after $MAX_STALL_REPEATS tries.",
                                false
                            )
                            return@launch
                        }
                    } else {
                        lastSignature = sig
                        repeatCount = 0
                    }

                    val screenshotB64 = if (service.shouldAttachScreenshot(nodes, repeatCount)) {
                        service.captureScaledScreenshotBase64()
                    } else {
                        ""
                    }

                    // 2. THINK: ask Cloud Brain for ONE atomic next action.
                    val decisionRes = apiClient.requestAgentStep(
                        rawServerUrl = serverUrl,
                        authToken = authToken,
                        goal = activeGoal,
                        currentPackage = pkg,
                        nodes = nodes,
                        screenshotBase64 = screenshotB64,
                        history = history,
                        stepNumber = step,
                        maxSteps = MAX_STEPS,
                        sessionId = sessionId,
                        sharedFileReceived = false
                    )
                    val decision = decisionRes.getOrElse { exc ->
                        onFinished("Could not plan next step: ${exc.message ?: "network error"}", false)
                        return@launch
                    }

                    if (decision.blocked) {
                        onProgress("Stopped for safety.", true)
                        onFinished(decision.blockReason.ifBlank { "Blocked sensitive app." }, false)
                        return@launch
                    }

                    if (decision.reason.isNotBlank()) {
                        onProgress(decision.reason, step == 1 || decision.action in setOf("open_app", "share_to_jarvis", "done"))
                    }

                    // 3. ACT: enforce local safety gates and execute atomic action.
                    var ok = true
                    var resultNote = ""

                    when (decision.action) {
                        "done" -> {
                            if (decision.chatSessionId.isNotBlank()) {
                                onOpenSolvedChat(decision.chatSessionId, decision.reason, "", "en")
                            }
                            onFinished(decision.reason.ifBlank { "Task completed." }, true)
                            return@launch
                        }

                        "ask_user" -> {
                            onFinished(decision.reason.ifBlank { "I need your input to continue." }, false)
                            return@launch
                        }

                        "open_app" -> {
                            val (appBlocked, appReason) = ScreenAgentSafety.checkOpenAppBlocked(decision.targetApp)
                            if (appBlocked) {
                                onFinished(appReason, false)
                                return@launch
                            }
                            val outcome = actionExecutor.executeClientAction(
                                JSONObject().put("action", "open_phone_app").put("app", decision.targetApp),
                                isAppInForeground = true
                            )
                            ok = outcome is PhoneActionOutcome.Executed
                            resultNote = when (outcome) {
                                is PhoneActionOutcome.Executed -> "opened ${decision.targetApp}"
                                is PhoneActionOutcome.Failed -> outcome.spokenMessage
                                else -> "open_app pending"
                            }
                        }

                        "confirm_action" -> {
                            val label = decision.nodeIndex?.let { service.getNodeLabel(it) }.orEmpty()
                            val allowed = awaitUserConfirmation(
                                title = "Confirm Action",
                                description = decision.reason.ifBlank {
                                    "Allow JARVIS to tap '${label.ifBlank { "this button" }}'?"
                                }
                            )
                            if (!allowed) {
                                onFinished("Action cancelled by you.", false)
                                return@launch
                            }
                            ok = when {
                                decision.nodeIndex != null -> service.tapNodeByIndex(decision.nodeIndex)
                                decision.x != null && decision.y != null -> service.tapXY(decision.x, decision.y)
                                else -> false
                            }
                            resultNote = if (ok) "confirmed tap" else "tap failed"
                        }

                        "tap_node" -> {
                            val idx = decision.nodeIndex
                            if (idx == null) {
                                ok = false
                                resultNote = "missing node_index"
                            } else {
                                val label = service.getNodeLabel(idx)
                                val riskyKw = ScreenAgentSafety.findIrreversibleKeyword(label)
                                if (riskyKw != null || decision.requiresConfirmation) {
                                    val allowed = awaitUserConfirmation(
                                        title = "Confirm '$riskyKw'",
                                        description = "Allow JARVIS to tap '${label.ifBlank { riskyKw }}'?"
                                    )
                                    if (!allowed) {
                                        onFinished("Cancelled before tapping '$riskyKw'.", false)
                                        return@launch
                                    }
                                }
                                ok = service.tapNodeByIndex(idx)
                                resultNote = if (ok) "tapped [$idx] $label" else "tap failed [$idx]"
                            }
                        }

                        "tap_xy" -> {
                            val x = decision.x
                            val y = decision.y
                            if (x == null || y == null) {
                                ok = false
                                resultNote = "missing coordinates"
                            } else {
                                ok = service.tapXY(x, y)
                                resultNote = if (ok) "tapped ($x,$y)" else "gesture failed"
                            }
                        }

                        "type_text" -> {
                            ok = service.typeText(decision.nodeIndex, decision.text, decision.submit)
                            resultNote = if (ok) "typed '${decision.text.take(30)}'" else "type failed"
                        }

                        "scroll" -> {
                            ok = service.scroll(decision.direction)
                            resultNote = "scrolled ${decision.direction}"
                        }

                        "back" -> {
                            ok = service.performNamedGlobalAction("back")
                            resultNote = "pressed back"
                        }

                        "home" -> {
                            ok = service.performNamedGlobalAction("home")
                            resultNote = "pressed home"
                        }

                        "share_to_jarvis" -> {
                            waitingForSharedFile = true
                            val tapped = when {
                                decision.nodeIndex != null -> service.tapNodeByIndex(decision.nodeIndex)
                                else -> service.tapNodeByText("JARVIS")
                            }
                            if (tapped) {
                                // MainActivity.handleIncomingShareIntent will take over and call /agent/solve_document.
                                onProgress("Sharing file to JARVIS...", true)
                                delay(900L)
                                return@launch
                            } else {
                                waitingForSharedFile = false
                                ok = false
                                resultNote = "could not find JARVIS in share sheet"
                            }
                        }

                        else -> {
                            ok = false
                            resultNote = "unknown action ${decision.action}"
                        }
                    }

                    service.waitForUiChange()

                    // Verify the window package or screen tree actually changed before claiming success.
                    val needsVerify = decision.action in setOf("open_app", "tap_node", "tap_xy", "type_text")
                    var verified = ok
                    var retried = false
                    if (needsVerify && ok && isRunning) {
                        val (afterPkg, afterNodes) = service.captureCompactNodes()
                        val afterSig = "$afterPkg|" + afterNodes.take(40).joinToString("|") {
                            "${it.text}:${it.desc}:${it.bounds}"
                        }
                        if (afterPkg == pkg && afterSig == sig) {
                            // Retry once with an alternate strategy when the screen did not change.
                            retried = true
                            val retryOk = when (decision.action) {
                                "tap_node" -> {
                                    val rect = decision.nodeIndex?.let { idx ->
                                        nodes.firstOrNull { it.index == idx }?.rect
                                    }
                                    if (rect != null && !rect.isEmpty) {
                                        service.tapXY(rect.centerX(), rect.centerY())
                                    } else {
                                        decision.nodeIndex?.let { service.tapNodeByIndex(it) } ?: false
                                    }
                                }
                                "open_app" -> {
                                    val outcome = actionExecutor.executeClientAction(
                                        JSONObject().put("action", "open_phone_app").put("app", decision.targetApp),
                                        isAppInForeground = true
                                    )
                                    outcome is PhoneActionOutcome.Executed
                                }
                                "type_text" -> service.typeText(decision.nodeIndex, decision.text, decision.submit)
                                else -> false
                            }
                            if (retryOk) {
                                service.waitForUiChange()
                                val (retryPkg, retryNodes) = service.captureCompactNodes()
                                val retrySig = "$retryPkg|" + retryNodes.take(40).joinToString("|") {
                                    "${it.text}:${it.desc}:${it.bounds}"
                                }
                                verified = (retryPkg != pkg || retrySig != sig)
                            } else {
                                verified = false
                            }
                            if (!verified) {
                                ok = false
                                resultNote = "$resultNote (screen unchanged after retry)"
                            } else {
                                resultNote = "$resultNote (verified after retry)"
                            }
                        } else {
                            verified = true
                        }
                    }

                    history.add(
                        JSONObject()
                            .put("step", step)
                            .put("package", pkg)
                            .put("action", decision.action)
                            .put("reason", decision.reason)
                            .put("ok", ok)
                            .put("verified", verified)
                            .put("retried", retried)
                            .put("result", resultNote)
                    )
                    if (history.size > 10) {
                        history.removeAt(0)
                    }
                }

                onFinished("Stopped after reaching the $MAX_STEPS-step safety limit.", false)
            } catch (_: CancellationException) {
                // Clean cancellation.
            } catch (exc: Exception) {
                onFinished("Task stopped: ${exc.message ?: "unexpected error"}", false)
            } finally {
                isRunning = false
                service.hideStopPill()
            }
        }
    }

    /**
     * Handles a document, image, or text shared into JARVIS via `ACTION_SEND`.
     * Uses the active goal (if a multi-step task triggered Share -> JARVIS) or a helpful default.
     */
    fun handleSharedDocument(
        serverUrl: String,
        authToken: String,
        instructionOverride: String,
        textContent: String = "",
        fileBytes: ByteArray? = null,
        filename: String = "",
        mimeType: String = ""
    ) {
        val instruction = instructionOverride.ifBlank { activeGoal }.ifBlank {
            "Extract and answer all questions clearly and concisely."
        }
        waitingForSharedFile = false
        isRunning = false
        JarvisAccessibilityService.instance?.hideStopPill()

        // Bring JARVIS back to the front cleanly.
        val openIntent = Intent(context, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        }
        try {
            context.startActivity(openIntent)
        } catch (_: Exception) {
        }

        scope.launch(Dispatchers.Main) {
            onProgress("Generating answers from ${filename.ifBlank { "shared content" }}...", true)
            val result = apiClient.solveDocument(
                rawServerUrl = serverUrl,
                authToken = authToken,
                instruction = instruction,
                textContent = textContent,
                fileBytes = fileBytes,
                filename = filename,
                mimeType = mimeType
            )
            result.onSuccess { solved ->
                val summary = if (solved.questionCount > 0) {
                    "Solved ${solved.questionCount} questions" +
                        (solved.marksPerQuestion?.let { " for $it marks each." } ?: ".")
                } else {
                    "Your solved answers are ready."
                }
                onOpenSolvedChat(solved.sessionId, summary, solved.answer, solved.language)
                activeGoal = ""
                onFinished(summary, true)
            }.onFailure { exc ->
                onFinished("Could not solve document: ${exc.message ?: "server error"}", false)
            }
        }
    }

    fun cancel(quiet: Boolean = false) {
        val wasRunning = isRunning
        isRunning = false
        waitingForSharedFile = false
        activeJob?.cancel()
        activeJob = null
        JarvisAccessibilityService.instance?.hideStopPill()
        if (wasRunning && !quiet) {
            onFinished("Stopped current task.", false)
        }
    }

    private suspend fun awaitUserConfirmation(title: String, description: String): Boolean =
        suspendCancellableCoroutine { cont ->
            onConfirmRequired(title, description) { allowed ->
                if (cont.isActive) cont.resume(allowed)
            }
        }
}
