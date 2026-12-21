package com.jarvis.agent

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.util.Base64
import android.util.TypedValue
import android.view.Display
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.TextView
import kotlinx.coroutines.suspendCancellableCoroutine
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.coroutines.resume

data class UiNodeSnapshot(
    val index: Int,
    val text: String,
    val desc: String,
    val resourceId: String,
    val className: String,
    val clickable: Boolean,
    val editable: Boolean,
    val scrollable: Boolean,
    val bounds: String,
    val rect: Rect
) {
    fun toJson(): JSONObject = JSONObject()
        .put("index", index)
        .put("text", text)
        .put("desc", desc)
        .put("resourceId", resourceId)
        .put("className", className)
        .put("clickable", clickable)
        .put("editable", editable)
        .put("scrollable", scrollable)
        .put("bounds", bounds)
}

/**
 * AccessibilityService providing universal "See -> Think -> Act" screen observation & control
 * across normal Android apps, with:
 * - Hard UPI/banking/password-manager/security blocklist enforced locally
 * - Compact UI tree extraction + conditional API 30+ scaled JPEG screenshot
 * - Tiny floating TYPE_ACCESSIBILITY_OVERLAY "Stop" pill while a multi-step task runs
 * - One-tap UPI-safe disableSelf()
 */
class JarvisAccessibilityService : AccessibilityService() {

    companion object {
        @Volatile
        var instance: JarvisAccessibilityService? = null
            private set

        /** Checks whether JARVIS Accessibility Service is currently connected or enabled in Settings. */
        fun isServiceEnabled(context: Context): Boolean {
            if (instance != null) return true
            return try {
                val enabled = Settings.Secure.getString(
                    context.contentResolver,
                    Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES
                ).orEmpty()
                enabled.contains(context.packageName, ignoreCase = true) &&
                    enabled.contains(JarvisAccessibilityService::class.java.simpleName, ignoreCase = true)
            } catch (_: Exception) {
                false
            }
        }
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private val screenshotExecutor = Executors.newSingleThreadExecutor()
    private var lastNodes: List<AccessibilityNodeInfo> = emptyList()
    private var stopPillView: View? = null
    private var uiChangeListener: (() -> Unit)? = null

    @Volatile
    private var lastUiEventMs: Long = 0L

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event == null) return
        when (event.eventType) {
            AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED,
            AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED -> {
                lastUiEventMs = System.currentTimeMillis()
                uiChangeListener?.invoke()
            }
        }
    }

    override fun onInterrupt() {
        hideStopPill()
    }

    override fun onDestroy() {
        hideStopPill()
        screenshotExecutor.shutdownNow()
        if (instance === this) {
            instance = null
        }
        super.onDestroy()
    }

    /** Cleanly disables Accessibility Service for UPI / Banking use without WRITE_SECURE_SETTINGS. */
    fun pauseForUpiSafety() {
        hideStopPill()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            disableSelf()
        }
    }

    fun currentPackageName(): String =
        rootInActiveWindow?.packageName?.toString().orEmpty()

    /**
     * Suspends briefly until a window state/content event arrives or timeout expires,
     * giving the screen time to settle after a tap/scroll/launch.
     */
    suspend fun waitForUiChange(minSettleMs: Long = 350L, maxWaitMs: Long = 1600L) {
        val start = System.currentTimeMillis()
        suspendCancellableCoroutine<Unit> { cont ->
            val resumed = AtomicBoolean(false)
            val finish = Runnable {
                uiChangeListener = null
                if (resumed.compareAndSet(false, true) && cont.isActive) {
                    cont.resume(Unit)
                }
            }
            uiChangeListener = {
                if (System.currentTimeMillis() - start >= minSettleMs) {
                    mainHandler.removeCallbacks(finish)
                    mainHandler.postDelayed(finish, 220L)
                }
            }
            mainHandler.postDelayed(finish, maxWaitMs)
            cont.invokeOnCancellation {
                mainHandler.removeCallbacks(finish)
                uiChangeListener = null
            }
        }
    }

    /**
     * Captures a compact UI node tree skipping invisible/empty spam nodes so tokens stay small.
     * Refuses to read nodes inside blocked UPI/banking/security screens.
     */
    fun captureCompactNodes(maxNodes: Int = 110): Pair<String, List<UiNodeSnapshot>> {
        val root = rootInActiveWindow ?: return "" to emptyList()
        val pkg = root.packageName?.toString().orEmpty()
        val (pkgBlocked, _) = ScreenAgentSafety.checkPackageBlocked(pkg)
        if (pkgBlocked) {
            lastNodes = emptyList()
            return pkg to emptyList()
        }

        val snapshots = mutableListOf<UiNodeSnapshot>()
        val backingNodes = mutableListOf<AccessibilityNodeInfo>()
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        val rect = Rect()

        while (queue.isNotEmpty() && snapshots.size < maxNodes) {
            val node = queue.removeFirst()
            if (!node.isVisibleToUser) continue

            val text = node.text?.toString()?.trim().orEmpty()
            val desc = node.contentDescription?.toString()?.trim().orEmpty()
            val rid = node.viewIdResourceName?.trim().orEmpty()
            val cls = node.className?.toString()?.substringAfterLast('.').orEmpty()
            val clickable = node.isClickable
            val editable = node.isEditable
            val scrollable = node.isScrollable

            val meaningful = text.isNotEmpty() || desc.isNotEmpty() || editable ||
                (clickable && (rid.isNotEmpty() || cls in setOf("Button", "ImageButton", "ImageView"))) ||
                scrollable

            if (meaningful) {
                node.getBoundsInScreen(rect)
                if (rect.width() > 0 && rect.height() > 0) {
                    val idx = snapshots.size
                    snapshots.add(
                        UiNodeSnapshot(
                            index = idx,
                            text = text.take(120),
                            desc = desc.take(100),
                            resourceId = rid.take(80),
                            className = cls.take(40),
                            clickable = clickable,
                            editable = editable,
                            scrollable = scrollable,
                            bounds = "${rect.left},${rect.top},${rect.right},${rect.bottom}",
                            rect = Rect(rect)
                        )
                    )
                    backingNodes.add(node)
                }
            }

            for (i in 0 until node.childCount) {
                node.getChild(i)?.let { queue.add(it) }
            }
        }

        lastNodes = backingNodes
        return pkg to snapshots
    }

    /** True when a scaled JPEG screenshot should be attached (low text, PDF/image preview, or stalled). */
    fun shouldAttachScreenshot(nodes: List<UiNodeSnapshot>, stalledCount: Int): Boolean {
        if (stalledCount >= 1) return true
        val textCount = nodes.count { it.text.isNotBlank() || it.desc.isNotBlank() }
        if (textCount <= 4) return true
        val hasPdfOrImageHint = nodes.any { n ->
            val cls = n.className.lowercase()
            val rid = n.resourceId.lowercase()
            cls.contains("pdf") || cls.contains("webview") || rid.contains("pdf") || rid.contains("image_viewer")
        }
        return hasPdfOrImageHint
    }

    /** Captures a scaled JPEG base64 screenshot on API 30+, returning "" on failure or blocked apps. */
    suspend fun captureScaledScreenshotBase64(maxWidthPx: Int = 720, quality: Int = 62): String {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return ""
        val pkg = currentPackageName()
        val (blocked, _) = ScreenAgentSafety.checkPackageBlocked(pkg)
        if (blocked) return ""

        return suspendCancellableCoroutine { cont ->
            val done = AtomicBoolean(false)
            try {
                takeScreenshot(
                    Display.DEFAULT_DISPLAY,
                    screenshotExecutor,
                    object : TakeScreenshotCallback {
                        override fun onSuccess(screenshot: ScreenshotResult) {
                            val b64 = try {
                                val hwBmp = Bitmap.wrapHardwareBuffer(
                                    screenshot.hardwareBuffer,
                                    screenshot.colorSpace
                                )
                                screenshot.hardwareBuffer.close()
                                if (hwBmp == null) {
                                    ""
                                } else {
                                    val softBmp = hwBmp.copy(Bitmap.Config.ARGB_8888, false)
                                    hwBmp.recycle()
                                    val scaled = if (softBmp.width > maxWidthPx) {
                                        val h = (softBmp.height.toFloat() * maxWidthPx / softBmp.width).toInt().coerceAtLeast(1)
                                        Bitmap.createScaledBitmap(softBmp, maxWidthPx, h, true).also {
                                            if (it !== softBmp) softBmp.recycle()
                                        }
                                    } else {
                                        softBmp
                                    }
                                    val out = ByteArrayOutputStream()
                                    scaled.compress(Bitmap.CompressFormat.JPEG, quality, out)
                                    scaled.recycle()
                                    Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
                                }
                            } catch (_: Exception) {
                                ""
                            }
                            if (done.compareAndSet(false, true) && cont.isActive) {
                                cont.resume(b64)
                            }
                        }

                        override fun onFailure(errorCode: Int) {
                            if (done.compareAndSet(false, true) && cont.isActive) {
                                cont.resume("")
                            }
                        }
                    }
                )
            } catch (_: Exception) {
                if (done.compareAndSet(false, true) && cont.isActive) {
                    cont.resume("")
                }
            }
        }
    }

    fun getNodeLabel(index: Int): String {
        val node = lastNodes.getOrNull(index) ?: return ""
        return listOfNotNull(
            node.text?.toString()?.trim()?.takeIf { it.isNotEmpty() },
            node.contentDescription?.toString()?.trim()?.takeIf { it.isNotEmpty() }
        ).joinToString(" ")
    }

    /** Clicks node at snapshot index, walking up to a clickable parent if needed. */
    fun tapNodeByIndex(index: Int): Boolean {
        var node: AccessibilityNodeInfo? = lastNodes.getOrNull(index) ?: return false
        val fallbackRect = Rect().also { node?.getBoundsInScreen(it) }
        while (node != null) {
            if (node.isClickable && node.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                return true
            }
            node = node.parent
        }
        return if (!fallbackRect.isEmpty) {
            tapXY(fallbackRect.exactCenterX().toInt(), fallbackRect.exactCenterY().toInt())
        } else {
            false
        }
    }

    fun tapNodeByText(targetText: String): Boolean {
        val root = rootInActiveWindow ?: return false
        val matches = root.findAccessibilityNodeInfosByText(targetText)
        for (node in matches) {
            var current: AccessibilityNodeInfo? = node
            while (current != null) {
                if (current.isClickable) {
                    return current.performAction(AccessibilityNodeInfo.ACTION_CLICK)
                }
                current = current.parent
            }
        }
        return false
    }

    /** Dispatches a single tap gesture at screen coordinates (x, y). */
    fun tapXY(x: Int, y: Int): Boolean {
        if (x < 0 || y < 0) return false
        val path = Path().apply { moveTo(x.toFloat(), y.toFloat()) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, 80L)
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        return dispatchGesture(gesture, null, null)
    }

    /** Sets text on an editable node and optionally triggers IME Enter/Search action. */
    fun typeText(index: Int?, text: String, submit: Boolean): Boolean {
        val target: AccessibilityNodeInfo? = if (index != null && index in lastNodes.indices) {
            lastNodes[index]
        } else {
            rootInActiveWindow?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
        }
        if (target == null) return false
        target.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        target.performAction(AccessibilityNodeInfo.ACTION_CLICK)
        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
        }
        val ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
        if (submit && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            target.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
        }
        return ok
    }

    /** Scrolls a scrollable node or falls back to a swipe gesture. */
    fun scroll(direction: String): Boolean {
        val dir = direction.trim().lowercase()
        val action = when (dir) {
            "up", "left" -> AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
            else -> AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
        }
        val scrollable = lastNodes.firstOrNull { it.isScrollable }
        if (scrollable != null && scrollable.performAction(action)) {
            return true
        }
        val dm = resources.displayMetrics
        val cx = dm.widthPixels * 0.5f
        val cy = dm.heightPixels * 0.5f
        val path = Path().apply {
            when (dir) {
                "up" -> {
                    moveTo(cx, dm.heightPixels * 0.30f)
                    lineTo(cx, dm.heightPixels * 0.72f)
                }
                "left" -> {
                    moveTo(dm.widthPixels * 0.25f, cy)
                    lineTo(dm.widthPixels * 0.78f, cy)
                }
                "right" -> {
                    moveTo(dm.widthPixels * 0.78f, cy)
                    lineTo(dm.widthPixels * 0.25f, cy)
                }
                else -> {
                    moveTo(cx, dm.heightPixels * 0.74f)
                    lineTo(cx, dm.heightPixels * 0.28f)
                }
            }
        }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0L, 260L))
            .build()
        return dispatchGesture(gesture, null, null)
    }

    fun performNamedGlobalAction(action: String): Boolean {
        val code = when (action.lowercase()) {
            "back" -> GLOBAL_ACTION_BACK
            "home" -> GLOBAL_ACTION_HOME
            "recents" -> GLOBAL_ACTION_RECENTS
            "notifications" -> GLOBAL_ACTION_NOTIFICATIONS
            else -> return false
        }
        return performGlobalAction(code)
    }

    fun readScreenText(maxNodes: Int = 80): List<String> {
        val (_, nodes) = captureCompactNodes(maxNodes)
        return nodes.mapNotNull { it.text.ifBlank { it.desc }.takeIf { s -> s.isNotBlank() } }
    }

    /** Shows a tiny floating TYPE_ACCESSIBILITY_OVERLAY "Stop" pill while a task runs. */
    fun showStopPill(onStop: () -> Unit) {
        mainHandler.post {
            if (stopPillView != null) return@post
            try {
                val wm = getSystemService(Context.WINDOW_SERVICE) as? WindowManager ?: return@post
                val pill = TextView(this).apply {
                    text = "■ Stop JARVIS"
                    setTextColor(Color.WHITE)
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                    setPadding(36, 18, 36, 18)
                    background = GradientDrawable().apply {
                        shape = GradientDrawable.RECTANGLE
                        cornerRadius = 999f
                        setColor(Color.parseColor("#E6DC2626"))
                        setStroke(2, Color.parseColor("#80FFFFFF"))
                    }
                    elevation = 10f
                    setOnClickListener {
                        onStop()
                        hideStopPill()
                    }
                }
                val params = WindowManager.LayoutParams(
                    WindowManager.LayoutParams.WRAP_CONTENT,
                    WindowManager.LayoutParams.WRAP_CONTENT,
                    WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                        WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                    PixelFormat.TRANSLUCENT
                ).apply {
                    gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
                    y = 110
                }
                wm.addView(pill, params)
                stopPillView = pill
            } catch (_: Exception) {
                stopPillView = null
            }
        }
    }

    fun hideStopPill() {
        mainHandler.post {
            val view = stopPillView ?: return@post
            stopPillView = null
            try {
                val wm = getSystemService(Context.WINDOW_SERVICE) as? WindowManager
                wm?.removeView(view)
            } catch (_: Exception) {
                // Ignore already removed view.
            }
        }
    }
}
