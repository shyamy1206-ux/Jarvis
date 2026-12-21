package com.jarvis.agent

import android.content.Context
import android.graphics.Bitmap
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.ui.platform.LocalContext
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CameraAlt
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material.icons.rounded.VolumeOff
import androidx.compose.material.icons.rounded.VolumeUp
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin

// Kept for launch-intent compatibility with MainActivity
enum class JarvisTab { HOME, APPROVALS, CAMERA, SETTINGS }

enum class VoiceOrbMode { IDLE, LISTENING, THINKING, SPEAKING, PAUSED }


@Composable
private fun rememberLiquidButtonInteraction(): MutableInteractionSource = remember { MutableInteractionSource() }

@Composable
private fun LiquidButtonWrapper(
    modifier: Modifier = Modifier,
    content: @Composable (MutableInteractionSource) -> Unit
) {
    val interaction = remember { MutableInteractionSource() }
    Box(modifier = modifier.liquidPress(interactionSource = interaction, withHaptic = true)) {
        content(interaction)
    }
}

// Default Pearl-Opal Liquid Glass Palette (overridden dynamically by JarvisColorStack)
private val HudBg = Color(0xFF17151A)
private val HudGlass = Color(0x5218151C)
private val HudGlassStrong = Color(0x7A18151C)
private val HudHairline = Color(0x24FFFFFF)
private val HudCyan = Color(0xFFE6DDD4)          // Harmonized Primary pearl (no hardcoded blue)
private val HudCyanSoft = Color(0x24E6DDD4)
private val HudCyanBorder = Color(0x52F5EFE6)
private val HudAmber = Color(0xFFE8CFA4)         // Champagne-gold highlight
private val HudAmberBorder = Color(0x66E8CFA4)
private val HudGreen = Color(0xFF9BE2B6)         // Soft sage-mint online
private val HudDanger = Color(0xFFE5989B)        // Muted warm-coral warning
private val HudText = Color(0xFFFAF7F4)
private val HudMuted = Color(0xFFC4BCC4)

private val JarvisColorScheme = darkColorScheme(
    primary = HudCyan,
    onPrimary = Color(0xFF031122),
    primaryContainer = Color(0xFF0A2A4A),
    onPrimaryContainer = HudCyan,
    secondary = HudAmber,
    onSecondary = Color(0xFF1F1200),
    background = HudBg,
    onBackground = HudText,
    surface = HudGlass,
    onSurface = HudText,
    surfaceVariant = Color(0xFF0D1B36),
    onSurfaceVariant = HudMuted,
    outline = HudCyanBorder,
    error = HudDanger
)

private val JarvisTypography = Typography(
    displayLarge = TextStyle(fontFamily = FontFamily.SansSerif, fontWeight = FontWeight.Bold),
    headlineMedium = TextStyle(fontFamily = FontFamily.SansSerif, fontWeight = FontWeight.SemiBold, fontSize = 20.sp),
    titleMedium = TextStyle(fontFamily = FontFamily.SansSerif, fontWeight = FontWeight.SemiBold, fontSize = 15.sp),
    bodyLarge = TextStyle(fontFamily = FontFamily.SansSerif, fontSize = 15.sp, lineHeight = 22.sp),
    bodyMedium = TextStyle(fontFamily = FontFamily.SansSerif, fontSize = 14.sp, lineHeight = 20.sp),
    bodySmall = TextStyle(fontFamily = FontFamily.SansSerif, fontSize = 12.sp, lineHeight = 16.sp),
    labelMedium = TextStyle(fontFamily = FontFamily.SansSerif, fontWeight = FontWeight.SemiBold, fontSize = 12.sp)
)

data class ChatMessage(
    val text: String,
    val isUser: Boolean,
    val language: String = ""
)

data class JarvisMainUiState(
    val selectedTab: JarvisTab = JarvisTab.HOME,
    val orbMode: VoiceOrbMode = VoiceOrbMode.IDLE,
    val connectionState: ConnectionServiceState = ConnectionServiceState(),
    val hybridState: HybridUiState = HybridUiState(),
    val engineState: LocalBrainState = LocalBrainState.UNINITIALIZED,
    val activeModelPath: String? = null,
    val activeBackend: String? = null,
    val localUiError: String? = null,
    val lastUserTranscript: String = "",
    val lastAssistantReply: String = "",
    val lastLanguage: String = "",
    val chatMessages: List<ChatMessage> = emptyList(),
    val isSendingPrompt: Boolean = false,
    val pendingApprovals: List<PendingApprovalItem> = emptyList(),
    val approvalsLoading: Boolean = false,
    val actionFeedback: String? = null,
    val capturedBitmap: Bitmap? = null,
    val visionQuestion: String = "Explain what you see clearly.",
    val visionReply: String = "",
    val isVisionLoading: Boolean = false,
    val liveCoachState: LiveCoachState = LiveCoachState(),
    val geminiLiveModel: String = LiveCoachConfig.DEFAULT_MODEL,
    val pendingLaptopTasks: List<PendingTaskItem> = emptyList(),
    val serverUrl: String = "",
    val authToken: String = "",
    val deviceId: String = "android-phone-main",
    val pcMacAddress: String = "",
    val accessibilityEnabled: Boolean = false,
    val notificationShieldEnabled: Boolean = false,
    val offlineBrainPreferred: Boolean = false,
    val alwaysSpeakReplies: Boolean = true,
    val quietMode: Boolean = false,
    val askBeforeLockSleep: Boolean = false,
    val handsFreeEnabled: Boolean = true,
    val backgroundListenEnabled: Boolean = true,
    val wakeState: JarvisWakeState = JarvisWakeState.WAITING,
    val pauseBeforeSendMs: Long = JarvisAudioRecorder.PAUSE_NORMAL_MS,
    val micLevel: Float = 0f,
    val isRecordingAudio: Boolean = false,
    val voiceEngineStatus: String = "Voice engine: Checking…",
    val isTestingConnection: Boolean = false,
    val connectionTestStatus: String? = null,
    val connectionTestOk: Boolean? = null,
    val morningBriefingEnabled: Boolean = false,
    val morningBriefingTime: String = "08:00",
    val notificationTestStatus: String? = null,
    val showQrScanner: Boolean = false,
    val pptShareState: PptShareCardState? = null
)

@Composable
private fun PptReadyToShareOverlay(
    ppt: PptShareCardState,
    onShare: () -> Unit,
    onCancel: () -> Unit
) {
    val accentBlue = Color(0xFF0B57D0)
    val darkNavy = Color(0xFF0A2540)
    val mutedSlate = Color(0xFF475569)

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0x99020814))
            .clickable(onClick = onCancel)
            .padding(horizontal = 24.dp),
        contentAlignment = Alignment.Center
    ) {
        Surface(
            modifier = Modifier
                .fillMaxWidth()
                .widthIn(max = 400.dp)
                .clickable(enabled = false) {},
            shape = RoundedCornerShape(20.dp),
            color = Color.White,
            shadowElevation = 12.dp
        ) {
            Column(modifier = Modifier.fillMaxWidth()) {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(6.dp)
                        .background(accentBlue)
                )
                Column(modifier = Modifier.padding(20.dp)) {
                    Text(
                        text = "READY TO SHARE",
                        color = accentBlue,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 1.2.sp
                    )
                    Spacer(modifier = Modifier.height(6.dp))
                    Text(
                        text = ppt.title,
                        color = darkNavy,
                        fontSize = 20.sp,
                        fontWeight = FontWeight.Bold,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis
                    )
                    Spacer(modifier = Modifier.height(6.dp))
                    val metaParts = buildList {
                        if (ppt.slideCount != null && ppt.slideCount > 0) {
                            add("${ppt.slideCount} slides")
                        }
                        add("PowerPoint (.pptx)")
                        if (!ppt.recipientHint.isNullOrBlank()) {
                            add("For ${ppt.recipientHint}")
                        }
                    }
                    Text(
                        text = metaParts.joinToString(" • "),
                        color = mutedSlate,
                        fontSize = 13.sp
                    )

                    if (ppt.isDownloading) {
                        Spacer(modifier = Modifier.height(14.dp))
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp)
                        ) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(18.dp),
                                color = accentBlue,
                                strokeWidth = 2.dp
                            )
                            Text(
                                text = "Downloading deck over Tailscale…",
                                color = mutedSlate,
                                fontSize = 13.sp
                            )
                        }
                    }

                    if (!ppt.error.isNullOrBlank()) {
                        Spacer(modifier = Modifier.height(10.dp))
                        Text(
                            text = ppt.error,
                            color = Color(0xFFB91C1C),
                            fontSize = 13.sp
                        )
                    }

                    Spacer(modifier = Modifier.height(18.dp))
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        OutlinedButton(
                            onClick = onCancel,
                            modifier = Modifier.weight(1f),
                            border = BorderStroke(1.dp, Color(0xFFCBD5E1))
                        ) {
                            Text(text = "Cancel", color = darkNavy)
                        }
                        Button(
                            onClick = onShare,
                            enabled = !ppt.isDownloading && ppt.localFile != null,
                            modifier = Modifier.weight(1.4f),
                            colors = ButtonDefaults.buttonColors(
                                containerColor = accentBlue,
                                contentColor = Color.White
                            )
                        ) {
                            Text(text = "Share to WhatsApp", maxLines = 1)
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun JarvisCompanionApp(
    state: JarvisMainUiState,
    onSelectTab: (JarvisTab) -> Unit,
    onPushToTalk: () -> Unit,
    onSendPrompt: (String) -> Unit,
    onCancelReply: () -> Unit,
    onRefreshApprovals: () -> Unit,
    onResolveApproval: (String, Boolean) -> Unit,
    onWakeLaptop: () -> Unit,
    onToggleMeetingScribe: () -> Unit,
    onSystemCheck: () -> Unit,
    onShowJarvisCapture: () -> Unit,
    onPickPhoto: () -> Unit = {},
    onClearCapturedPhoto: () -> Unit = {},
    onVisionQuestionChange: (String) -> Unit,
    onAskVision: () -> Unit,
    onToggleLiveCoach: () -> Unit = {},
    onLiveCoachFrame: (ByteArray) -> Unit = {},
    onLiveCoachBargeIn: () -> Unit = {},
    onReplayPendingTasks: () -> Unit = {},
    onRemovePendingTask: (Long) -> Unit = {},
    onClearPendingTasks: () -> Unit = {},
    onUpdateLiveModel: (String) -> Unit = {},
    onOpenQrScanner: () -> Unit,
    onCloseQrScanner: () -> Unit,
    onQrDecoded: (PairingQrPayload) -> Unit,
    onUpdateConnectionConfig: (serverUrl: String, authToken: String, deviceId: String, pcMac: String) -> Unit,
    onConnectService: () -> Unit,
    onDisconnectService: () -> Unit,
    onTestConnection: (serverUrl: String, authToken: String) -> Unit = { _, _ -> },
    onTogglePauseService: () -> Unit,
    onOpenAccessibilitySettings: () -> Unit,
    onPauseAccessibilityForUpi: () -> Unit = {},
    onOpenDefaultAssistantSettings: () -> Unit = {},
    onToggleMorningBriefing: (Boolean) -> Unit = {},
    onSelectBriefingTime: (String) -> Unit = {},
    onTestNotification: () -> Unit = {},
    onOpenNotificationSettings: () -> Unit,
    onToggleOfflineBrain: (Boolean) -> Unit,
    onToggleAlwaysSpeak: (Boolean) -> Unit = {},
    onToggleQuietMode: (Boolean) -> Unit = {},
    onToggleAskBeforeLockSleep: (Boolean) -> Unit = {},
    onToggleHandsFree: (Boolean) -> Unit = {},
    onToggleBackgroundListen: (Boolean) -> Unit = {},
    onSelectPauseBeforeSend: (Long) -> Unit = {},
    onOpenBatteryOptimization: () -> Unit = {},
    onOpenOverlaySettings: () -> Unit = {},
    onLoadLocalModel: () -> Unit,
    onRefreshHybridMode: () -> Unit,
    onSyncNotes: () -> Unit,
    onOpenHudSimulator: () -> Unit,
    onSharePptToWhatsApp: () -> Unit = {},
    onDismissPptShare: () -> Unit = {}
) {
    // Strictly 2 tabs: 0 = JARVIS, 1 = Settings
    var activeTab by remember { mutableStateOf(0) }
    val uiContext = LocalContext.current
    val uiPrefs = remember(uiContext) { uiContext.getSharedPreferences("jarvis_ui_prefs", Context.MODE_PRIVATE) }
    var colorMode by remember { mutableStateOf(ColorMode.fromKey(uiPrefs.getString("color_mode", "wallpaper"))) }
    var glassStyle by remember { mutableStateOf(GlassStyle.fromKey(uiPrefs.getString("glass_style", "balanced"))) }
    var effects3dEnabled by remember { mutableStateOf(uiPrefs.getBoolean("effects_3d", true)) }
    val colorStack = rememberJarvisColorStack(colorMode)
    val crossWindowBlurOn = rememberCrossWindowBlurAndApply(glassStyle)
    EnableHighRefreshRate()
    val animationsEnabled = rememberAnimationsEnabled()
    val effective3d = effects3dEnabled && animationsEnabled
    val tiltController = rememberDeviceTiltController(enabled = effective3d)
    val tiltState = tiltController.state
    val statusInteraction = remember { MutableInteractionSource() }
    val muteInteraction = remember { MutableInteractionSource() }

    val isConnected = state.connectionState.isConnected || (state.connectionTestOk == true)
    val isWakingCloud = state.isTestingConnection && state.connectionTestOk == null
    val statusText = when {
        isConnected -> "Core Online"
        isWakingCloud -> "Waking…"
        state.offlineBrainPreferred -> "Offline Mode"
        else -> "Not Connected"
    }
    val statusColor = when {
        isConnected -> HudGreen
        isWakingCloud -> HudCyan
        state.offlineBrainPreferred -> HudAmber
        else -> HudDanger
    }

    MaterialTheme(colorScheme = JarvisColorScheme, typography = JarvisTypography) {
        if (state.showQrScanner) {
            PairingQrScannerScreen(
                onQrDecoded = onQrDecoded,
                onClose = onCloseQrScanner
            )
            return@MaterialTheme
        }

        val backdropScrimAlpha = when {
            colorMode == ColorMode.PURE_GLASS -> 0.56f
            crossWindowBlurOn && glassStyle == GlassStyle.CLEAR -> 0.24f
            crossWindowBlurOn && glassStyle == GlassStyle.BALANCED -> 0.36f
            else -> 0.54f
        }
        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(colorStack.deepBase.copy(alpha = backdropScrimAlpha))
        ) {
            AmbientGlowBackdrop(
                colorStack = colorStack,
                tiltState = tiltState,
                effects3dEnabled = effective3d,
                animationsEnabled = animationsEnabled
            )
            if (animationsEnabled) {
                FloatingParticlesLayer()
            }

            state.pptShareState?.let { ppt ->
                PptReadyToShareOverlay(
                    ppt = ppt,
                    onShare = onSharePptToWhatsApp,
                    onCancel = onDismissPptShare
                )
            }

            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .safeDrawingPadding()
                    .imePadding()
                    .padding(horizontal = 16.dp, vertical = 6.dp)
            ) {
                // 1. Minimal Top Header (Diamond + JARVIS CORE | iOS Frosted Status Pill)
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(
                            modifier = Modifier
                                .size(10.dp)
                                .rotate(45f)
                                .background(HudCyan, RoundedCornerShape(2.dp))
                        )
                        Spacer(modifier = Modifier.width(10.dp))
                        Text(
                            text = "JARVIS CORE",
                            color = Color.White,
                            fontSize = 16.sp,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 3.5.sp
                        )
                    }

                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .size(34.dp)
                                .springPress(muteInteraction, withHaptic = true)
                                .liquidGlassSurface(
                                    shape = CircleShape,
                                    style = glassStyle,
                                    colorStack = colorStack,
                                    crossWindowBlurEnabled = crossWindowBlurOn,
                                    accentBorder = if (state.quietMode) colorStack.stateWarn else null
                                )
                                .clickable(
                                    interactionSource = muteInteraction,
                                    indication = null
                                ) { onToggleQuietMode(!state.quietMode) }
                        ) {
                            Icon(
                                imageVector = if (state.quietMode) Icons.Rounded.VolumeOff else Icons.Rounded.VolumeUp,
                                contentDescription = if (state.quietMode) "Unmute voice replies" else "Mute voice replies",
                                tint = if (state.quietMode) HudDanger else HudCyan,
                                modifier = Modifier.size(16.dp)
                            )
                        }

                        Box(
                            modifier = Modifier
                                .springPress(statusInteraction, withHaptic = true)
                                .tilt3DParallax(tiltState, enabled = effective3d, maxDeg = 5f)
                                .liquidGlassSurface(
                                    shape = RoundedCornerShape(999.dp),
                                    style = glassStyle,
                                    colorStack = colorStack,
                                    crossWindowBlurEnabled = crossWindowBlurOn,
                                    accentBorder = statusColor,
                                    enableRefraction = true
                                )
                                .clickable(
                                    interactionSource = statusInteraction,
                                    indication = null
                                ) { if (!isConnected) activeTab = 1 }
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Box(
                                    modifier = Modifier
                                        .size(7.dp)
                                        .clip(CircleShape)
                                        .background(statusColor)
                                )
                                Spacer(modifier = Modifier.width(6.dp))
                                Text(
                                    text = statusText,
                                    color = statusColor,
                                    fontSize = 11.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    maxLines = 1
                                )
                            }
                        }
                    }
                }

                // 2. Floating iOS 2-Pill Tab Switcher with gliding spring highlight
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 6.dp),
                    contentAlignment = Alignment.Center
                ) {
                    val gliderOffset by animateDpAsState(
                        targetValue = if (activeTab == 0) 0.dp else 112.dp,
                        animationSpec = spring(
                            dampingRatio = 0.68f,
                            stiffness = 320f
                        ),
                        label = "tabGlider"
                    )
                    Box(
                        modifier = Modifier
                            .tilt3DParallax(tiltState, enabled = effective3d, maxDeg = 5f)
                            .liquidGlassSurface(
                                shape = RoundedCornerShape(999.dp),
                                style = glassStyle,
                                colorStack = colorStack,
                                crossWindowBlurEnabled = crossWindowBlurOn,
                                strong = true,
                                enableRefraction = true
                            )
                            .padding(4.dp)
                    ) {
                        // Gliding translucent active pill (draw-phase translationX never crashes on spring overshoot)
                        Box(
                            modifier = Modifier
                                .graphicsLayer {
                                    val px = gliderOffset.toPx()
                                    val maxPx = 112.dp.toPx().coerceAtLeast(1f)
                                    val prog = (px / maxPx).coerceIn(0f, 1f)
                                    val midStretch = 1f + kotlin.math.sin(prog * PI.toFloat()) * 0.14f
                                    translationX = px
                                    scaleX = midStretch
                                }
                                .width(108.dp)
                                .height(34.dp)
                                .clip(RoundedCornerShape(999.dp))
                                .background(
                                    Brush.linearGradient(
                                        listOf(
                                            colorStack.primary.copy(alpha = 0.36f),
                                            colorStack.secondary.copy(alpha = 0.30f)
                                        )
                                    )
                                )
                                .border(1.dp, colorStack.tertiary.copy(alpha = 0.56f), RoundedCornerShape(999.dp))
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                            IosPillTab(label = "JARVIS", selected = activeTab == 0, modifier = Modifier.width(108.dp)) { activeTab = 0 }
                            IosPillTab(label = "Settings", selected = activeTab == 1, modifier = Modifier.width(108.dp)) { activeTab = 1 }
                        }
                    }
                }

                AnimatedContent(
                    targetState = activeTab,
                    transitionSpec = {
                        if (targetState > initialState) {
                            (slideInHorizontally { it / 6 } + fadeIn()) togetherWith (slideOutHorizontally { -it / 6 } + fadeOut())
                        } else {
                            (slideInHorizontally { -it / 6 } + fadeIn()) togetherWith (slideOutHorizontally { it / 6 } + fadeOut())
                        }
                    },
                    modifier = Modifier.weight(1f),
                    label = "hudTabTransition"
                ) { tab ->
                if (tab == 0) {
                    JarvisCoreMainTab(
                        state = state,
                        isConnected = isConnected,
                        glassStyle = glassStyle,
                        colorStack = colorStack,
                        crossWindowBlurOn = crossWindowBlurOn,
                        tiltState = tiltState,
                        effective3d = effective3d,
                        onRecenterFace = { tiltController.recenter() },
                        onOpenSettings = { activeTab = 1 },
                        onPushToTalk = onPushToTalk,
                        onCancelReply = onCancelReply,
                        onSendPrompt = onSendPrompt,
                        onResolveApproval = onResolveApproval,
                        onCapturePhoto = onShowJarvisCapture,
                        onPickPhoto = onPickPhoto,
                        onClearCapturedPhoto = onClearCapturedPhoto,
                        modifier = Modifier.fillMaxSize()
                    )
                } else {
                    JarvisIosSettingsTab(
                        state = state,
                        isConnected = isConnected,
                        glassStyle = glassStyle,
                        colorMode = colorMode,
                        colorStack = colorStack,
                        crossWindowBlurOn = crossWindowBlurOn,
                        effects3dEnabled = effects3dEnabled,
                        tiltState = tiltState,
                        effective3d = effective3d,
                        onSelectColorMode = { next ->
                            colorMode = next
                            uiPrefs.edit().putString("color_mode", next.key).apply()
                        },
                        onSelectGlassStyle = { next ->
                            glassStyle = next
                            uiPrefs.edit().putString("glass_style", next.key).apply()
                        },
                        onToggleEffects3d = { enabled ->
                            effects3dEnabled = enabled
                            uiPrefs.edit().putBoolean("effects_3d", enabled).apply()
                        },
                        onOpenQrScanner = onOpenQrScanner,
                        onUpdateConnectionConfig = onUpdateConnectionConfig,
                        onConnectService = onConnectService,
                        onDisconnectService = onDisconnectService,
                        onTestConnection = onTestConnection,
                        onToggleOfflineBrain = onToggleOfflineBrain,
                        onToggleAlwaysSpeak = onToggleAlwaysSpeak,
                        onToggleQuietMode = onToggleQuietMode,
                        onToggleAskBeforeLockSleep = onToggleAskBeforeLockSleep,
                        onToggleHandsFree = onToggleHandsFree,
                        onToggleBackgroundListen = onToggleBackgroundListen,
                        onSelectPauseBeforeSend = onSelectPauseBeforeSend,
                        onOpenBatteryOptimization = onOpenBatteryOptimization,
                        onOpenOverlaySettings = onOpenOverlaySettings,
                        onOpenAccessibilitySettings = onOpenAccessibilitySettings,
                        onPauseAccessibilityForUpi = onPauseAccessibilityForUpi,
                        onOpenDefaultAssistantSettings = onOpenDefaultAssistantSettings,
                        onToggleMorningBriefing = onToggleMorningBriefing,
                        onSelectBriefingTime = onSelectBriefingTime,
                        onTestNotification = onTestNotification,
                        onLoadLocalModel = onLoadLocalModel,
                        onRefreshHybridMode = onRefreshHybridMode,
                        onSyncNotes = onSyncNotes,
                        onWakeLaptop = onWakeLaptop,
                        onToggleMeetingScribe = onToggleMeetingScribe,
                        onSystemCheck = onSystemCheck,
                        onReplayPendingTasks = onReplayPendingTasks,
                        onClearPendingTasks = onClearPendingTasks,
                        onOpenHudSimulator = onOpenHudSimulator,
                        modifier = Modifier.fillMaxSize()
                    )
                }
                }
            }
        }
    }
}

@Composable
private fun IosPillTab(label: String, selected: Boolean, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val interaction = remember { MutableInteractionSource() }
    Box(
        contentAlignment = Alignment.Center,
        modifier = modifier
            .height(34.dp)
            .springPress(interaction, withHaptic = true)
            .clip(RoundedCornerShape(999.dp))
            .clickable(interactionSource = interaction, indication = null, onClick = onClick)
    ) {
        Text(
            text = label,
            color = if (selected) Color.White else HudMuted,
            fontSize = 13.sp,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1
        )
    }
}

@Composable
private fun FloatingParticlesLayer() {
    val inf = rememberInfiniteTransition(label = "particles")
    val phase by inf.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(18000, easing = LinearEasing)),
        label = "pPhase"
    )
    val seeds = remember {
        List(26) { i ->
            Triple(((i * 73) % 100) / 100f, ((i * 41) % 100) / 100f, 1.4f + (i % 3) * 0.9f)
        }
    }
    Canvas(modifier = Modifier.fillMaxSize()) {
        seeds.forEachIndexed { idx, (sx, sy, r) ->
            val x = sx * size.width + sin((phase * 2 * PI + idx).toDouble()).toFloat() * 14f
            val y = ((sy - phase + 1f) % 1f) * size.height
            drawCircle(
                color = HudCyan.copy(alpha = 0.16f + (idx % 4) * 0.05f),
                radius = r,
                center = Offset(x, y)
            )
        }
    }
}

@Composable
private fun JarvisCoreMainTab(
    state: JarvisMainUiState,
    isConnected: Boolean,
    glassStyle: GlassStyle,
    colorStack: JarvisColorStack,
    crossWindowBlurOn: Boolean,
    tiltState: androidx.compose.runtime.State<Offset>,
    effective3d: Boolean,
    onRecenterFace: () -> Unit,
    onOpenSettings: () -> Unit,
    onPushToTalk: () -> Unit,
    onCancelReply: () -> Unit,
    onSendPrompt: (String) -> Unit,
    onResolveApproval: (String, Boolean) -> Unit,
    onCapturePhoto: () -> Unit,
    onPickPhoto: () -> Unit,
    onClearCapturedPhoto: () -> Unit,
    modifier: Modifier = Modifier
) {
    var draftText by remember { mutableStateOf("") }
    var showPhotoMenu by remember { mutableStateOf(false) }
    val listState = rememberLazyListState()

    val effectiveMode = when {
        state.pendingApprovals.isNotEmpty() -> VoiceOrbMode.SPEAKING
        state.isSendingPrompt || state.isVisionLoading -> VoiceOrbMode.THINKING
        else -> state.orbMode
    }

    LaunchedEffect(state.chatMessages.size, state.isSendingPrompt) {
        if (state.chatMessages.isNotEmpty()) {
            listState.animateScrollToItem(state.chatMessages.lastIndex)
        }
    }

    Column(modifier = modifier.fillMaxWidth()) {
        AnimatedVisibility(visible = !state.localUiError.isNullOrBlank()) {
            Surface(
                shape = RoundedCornerShape(14.dp),
                color = HudDanger.copy(alpha = 0.14f),
                border = BorderStroke(1.dp, HudDanger.copy(alpha = 0.45f)),
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(bottom = 4.dp)
                    .clickable { onOpenSettings() }
            ) {
                Text(
                    text = state.localUiError.orEmpty(),
                    color = Color(0xFFFFC4CF),
                    fontSize = 12.sp,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 7.dp)
                )
            }
        }

        // Centerpiece: Wireframe Holographic Face + Orbital Rings + Equalizer Waveform
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(top = 2.dp, bottom = 4.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            val isActiveOrSpeaking =
                effectiveMode == VoiceOrbMode.SPEAKING ||
                    effectiveMode == VoiceOrbMode.THINKING ||
                    state.wakeState == JarvisWakeState.SPEAKING
            HolographicWireframeFaceCore(
                mode = effectiveMode,
                isDisconnected = !isConnected && !state.offlineBrainPreferred,
                colorStack = colorStack,
                tiltState = tiltState,
                effective3d = effective3d,
                liveMicLevel = state.micLevel,
                onDoubleTapRecenter = onRecenterFace,
                onClick = if (isActiveOrSpeaking) onCancelReply else onPushToTalk
            )
            Spacer(modifier = Modifier.height(2.dp))
            CyanEqualizerWaveform(mode = effectiveMode, liveMicLevel = state.micLevel)
            Spacer(modifier = Modifier.height(4.dp))
            Text(
                text = when {
                    effectiveMode == VoiceOrbMode.LISTENING -> "LISTENING..."
                    effectiveMode == VoiceOrbMode.THINKING -> "THINKING..."
                    state.pendingApprovals.isNotEmpty() -> "APPROVAL REQUIRED"
                    effectiveMode == VoiceOrbMode.SPEAKING -> "SPEAKING..."
                    effectiveMode == VoiceOrbMode.PAUSED || !state.handsFreeEnabled -> "MIC PAUSED"
                    state.wakeState == JarvisWakeState.LISTENING -> "LISTENING..."
                    state.wakeState == JarvisWakeState.THINKING -> "THINKING..."
                    state.wakeState == JarvisWakeState.SPEAKING -> "SPEAKING..."
                    state.wakeState == JarvisWakeState.PAUSED -> "MIC PAUSED"
                    else -> "LISTENING FOR \"JARVIS\""
                },
                color = when {
                    state.pendingApprovals.isNotEmpty() -> HudAmber
                    effectiveMode == VoiceOrbMode.PAUSED || !state.handsFreeEnabled || state.wakeState == JarvisWakeState.PAUSED -> HudMuted
                    else -> HudCyan
                },
                fontSize = 10.sp,
                fontWeight = FontWeight.SemiBold,
                letterSpacing = 2.sp
            )
        }

        // Clean Conversation Overlay (scrollable dark-glass chat bubbles)
        Surface(
            shape = RoundedCornerShape(20.dp),
            color = Color(0x88071022),
            border = BorderStroke(1.dp, HudHairline),
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .padding(vertical = 6.dp)
        ) {
            if (state.chatMessages.isEmpty()) {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(18.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Text(
                        text = if (!isConnected && !state.offlineBrainPreferred) {
                            "Not connected yet.\nTap Not Connected or Settings to scan your laptop QR code."
                        } else {
                            "Standing by.\nTap the face to speak or type in English, मराठी, or हिंदी."
                        },
                        color = HudMuted,
                        fontSize = 13.sp,
                        textAlign = TextAlign.Center
                    )
                }
            } else {
                LazyColumn(
                    state = listState,
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(horizontal = 12.dp, vertical = 10.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    items(state.chatMessages) { msg ->
                        GlassChatBubble(message = msg)
                    }
                    if (state.isSendingPrompt || state.isVisionLoading) {
                        item {
                            Row(
                                modifier = Modifier
                                    .clip(RoundedCornerShape(14.dp))
                                    .background(Color(0xFF0E1D3A))
                                    .border(1.dp, HudCyanBorder.copy(alpha = 0.4f), RoundedCornerShape(14.dp))
                                    .padding(horizontal = 12.dp, vertical = 8.dp),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                CircularProgressIndicator(modifier = Modifier.size(13.dp), color = HudCyan, strokeWidth = 2.dp)
                                Spacer(modifier = Modifier.width(8.dp))
                                Text(
                                    text = if (state.isVisionLoading) "Analyzing photo..." else "Thinking...",
                                    color = HudCyan,
                                    fontSize = 13.sp
                                )
                            }
                        }
                    }
                }
            }
        }

        // Inline frosted-glass Approval Card (slides up above composer on CONFIRM_REQUIRED)
        AnimatedVisibility(visible = state.pendingApprovals.isNotEmpty()) {
            state.pendingApprovals.firstOrNull()?.let { item ->
                Surface(
                    shape = RoundedCornerShape(20.dp),
                    color = Color(0xCC0D1B36),
                    border = BorderStroke(1.dp, HudAmberBorder),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(bottom = 6.dp)
                ) {
                    Column(modifier = Modifier.padding(14.dp)) {
                        Text(
                            text = if (state.pendingApprovals.size > 1) {
                                "APPROVAL REQUIRED (${state.pendingApprovals.size})"
                            } else {
                                "APPROVAL REQUIRED"
                            },
                            color = HudAmber,
                            fontSize = 10.sp,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 1.6.sp
                        )
                        Spacer(modifier = Modifier.height(3.dp))
                        Text(
                            text = item.title.ifBlank { item.kind },
                            color = Color.White,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                        if (item.description.isNotBlank()) {
                            Text(
                                text = item.description,
                                color = HudText.copy(alpha = 0.88f),
                                fontSize = 12.sp,
                                modifier = Modifier.padding(top = 2.dp)
                            )
                        }
                        Spacer(modifier = Modifier.height(4.dp))
                        Text(
                            text = "Tap Allow / Deny, or reply yes / no.",
                            color = HudMuted,
                            fontSize = 11.sp
                        )
                        Spacer(modifier = Modifier.height(10.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            val allowInt = rememberLiquidButtonInteraction()
                            Button(
                                onClick = { onResolveApproval(item.approvalId, true) },
                                interactionSource = allowInt,
                                colors = ButtonDefaults.buttonColors(containerColor = colorStack.stateOnline, contentColor = colorStack.deepBase),
                                shape = RoundedCornerShape(999.dp),
                                modifier = Modifier.weight(1f).liquidPress(allowInt, colorStack = colorStack),
                                contentPadding = PaddingValues(vertical = 8.dp)
                            ) {
                                Text("Allow", fontWeight = FontWeight.Bold, fontSize = 13.sp)
                            }
                            val denyInt = rememberLiquidButtonInteraction()
                            Button(
                                onClick = { onResolveApproval(item.approvalId, false) },
                                interactionSource = denyInt,
                                colors = ButtonDefaults.buttonColors(containerColor = colorStack.stateWarn, contentColor = colorStack.deepBase),
                                shape = RoundedCornerShape(999.dp),
                                modifier = Modifier.weight(1f).liquidPress(denyInt, colorStack = colorStack),
                                contentPadding = PaddingValues(vertical = 8.dp)
                            ) {
                                Text("Deny", fontWeight = FontWeight.Bold, fontSize = 13.sp)
                            }
                        }
                    }
                }
            }
        }

        // Attached photo thumbnail pill
        AnimatedVisibility(visible = state.capturedBitmap != null) {
            state.capturedBitmap?.let { bmp ->
                Row(
                    modifier = Modifier
                        .padding(bottom = 6.dp)
                        .clip(RoundedCornerShape(999.dp))
                        .background(HudCyanSoft)
                        .border(1.dp, HudCyanBorder, RoundedCornerShape(999.dp))
                        .padding(start = 5.dp, end = 9.dp, top = 3.dp, bottom = 3.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Image(
                        bitmap = bmp.asImageBitmap(),
                        contentDescription = "Attached photo",
                        contentScale = ContentScale.Crop,
                        modifier = Modifier.size(24.dp).clip(CircleShape)
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text("Photo attached", color = HudText, fontSize = 12.sp)
                    Spacer(modifier = Modifier.width(6.dp))
                    Icon(
                        imageVector = Icons.Rounded.Close,
                        contentDescription = "Remove photo",
                        tint = HudMuted,
                        modifier = Modifier.size(15.dp).clickable { onClearCapturedPhoto() }
                    )
                }
            }
        }

        // Bottom iOS Liquid Glass Input Pill (Camera + Input + Mic/Send with 3D flip morph)
        val hasContent = draftText.trim().isNotEmpty() || state.capturedBitmap != null
        val cameraInteraction = remember { MutableInteractionSource() }
        val micSendInteraction = remember { MutableInteractionSource() }
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .liquidGlassSurface(
                    shape = RoundedCornerShape(999.dp),
                    style = glassStyle,
                    colorStack = colorStack,
                    crossWindowBlurEnabled = crossWindowBlurOn,
                    strong = true,
                    enableRefraction = true
                )
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 6.dp, vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Box {
                    IconButton(
                        onClick = { showPhotoMenu = true },
                        interactionSource = cameraInteraction,
                        modifier = Modifier
                            .size(38.dp)
                            .springPress(cameraInteraction, withHaptic = true)
                            .clip(CircleShape)
                            .background(Color(0x18FFFFFF))
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.CameraAlt,
                            contentDescription = "Camera",
                            tint = HudCyan,
                            modifier = Modifier.size(19.dp)
                        )
                    }
                    DropdownMenu(
                        expanded = showPhotoMenu,
                        onDismissRequest = { showPhotoMenu = false },
                        containerColor = Color(0xFF0C1830)
                    ) {
                        DropdownMenuItem(
                            text = { Text("Take Photo", color = HudText) },
                            leadingIcon = { Icon(Icons.Rounded.CameraAlt, contentDescription = null, tint = HudCyan) },
                            onClick = { showPhotoMenu = false; onCapturePhoto() }
                        )
                        DropdownMenuItem(
                            text = { Text("Pick from Gallery", color = HudText) },
                            leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, contentDescription = null, tint = HudCyan) },
                            onClick = { showPhotoMenu = false; onPickPhoto() }
                        )
                    }
                }

                OutlinedTextField(
                    value = draftText,
                    onValueChange = { draftText = it },
                    placeholder = {
                        Text(
                            "Ask J.A.R.V.I.S. in English, Marathi, or Hindi...",
                            color = Color(0xFF6B84A6),
                            fontSize = 13.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                    },
                    singleLine = true,
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = Color.Transparent,
                        unfocusedBorderColor = Color.Transparent,
                        focusedTextColor = Color.White,
                        unfocusedTextColor = Color.White,
                        cursorColor = HudCyan
                    ),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(
                        onSend = {
                            if (hasContent) {
                                val t = draftText.trim()
                                draftText = ""
                                onSendPrompt(t)
                            }
                        }
                    ),
                    modifier = Modifier.weight(1f).heightIn(min = 44.dp)
                )

                IconButton(
                    onClick = {
                        if (hasContent) {
                            val t = draftText.trim()
                            draftText = ""
                            onSendPrompt(t)
                        } else {
                            onPushToTalk()
                        }
                    },
                    interactionSource = micSendInteraction,
                    modifier = Modifier
                        .size(40.dp)
                        .springPress(micSendInteraction, withHaptic = true)
                        .clip(CircleShape)
                        .background(Brush.linearGradient(listOf(colorStack.primary, colorStack.secondary)))
                        .border(1.dp, Color.White.copy(alpha = 0.42f), CircleShape)
                ) {
                    AnimatedContent(
                        targetState = hasContent,
                        transitionSpec = {
                            (scaleIn(initialScale = 0.7f) + fadeIn()) togetherWith (scaleOut(targetScale = 0.7f) + fadeOut())
                        },
                        label = "micSendMorph"
                    ) { isSend ->
                        Icon(
                            imageVector = if (isSend) Icons.Rounded.Send else Icons.Rounded.Mic,
                            contentDescription = if (isSend) "Send" else "Speak",
                            tint = Color(0xFF03101F),
                            modifier = Modifier.size(19.dp)
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun HolographicWireframeFaceCore(
    mode: VoiceOrbMode,
    isDisconnected: Boolean,
    colorStack: JarvisColorStack = PearlOpalColorStack,
    tiltState: androidx.compose.runtime.State<Offset> = remember { mutableStateOf(Offset.Zero) },
    effective3d: Boolean = true,
    liveMicLevel: Float = 0f,
    onDoubleTapRecenter: () -> Unit = {},
    onClick: () -> Unit
) {
    val phase by if (effective3d) {
        val transition = rememberInfiniteTransition(label = "jarvisFace3D")
        transition.animateFloat(
            initialValue = 0f,
            targetValue = (2.0 * PI).toFloat(),
            animationSpec = infiniteRepeatable(tween(9000, easing = LinearEasing), RepeatMode.Restart),
            label = "facePhase"
        )
    } else {
        remember { mutableStateOf(0f) }
    }

    fun lerpColor(a: Color, b: Color, t: Float): Color {
        val k = t.coerceIn(0f, 1f)
        return Color(
            red = a.red + (b.red - a.red) * k,
            green = a.green + (b.green - a.green) * k,
            blue = a.blue + (b.blue - a.blue) * k,
            alpha = 1f
        )
    }

    Box(
        modifier = Modifier
            .size(196.dp)
            .clip(CircleShape)
            .pointerInput(onClick, onDoubleTapRecenter) {
                detectTapGestures(
                    onTap = { onClick() },
                    onDoubleTap = { onDoubleTapRecenter() }
                )
            },
        contentAlignment = Alignment.Center
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val cx = size.width / 2f
            val cy = size.height / 2f
            val tilt = if (effective3d) tiltState.value else Offset.Zero
            val yaw = (tilt.x * 0.46f + if (effective3d) sin(phase * 1.1f) * 0.08f else 0f).coerceIn(-0.50f, 0.50f)
            val pitch = (-tilt.y * 0.34f + if (effective3d) cos(phase * 0.9f) * 0.05f else 0f).coerceIn(-0.36f, 0.36f)
            val roll = (tilt.x * 0.07f).coerceIn(-0.14f, 0.14f)

            val mouthOpen = when (mode) {
                VoiceOrbMode.SPEAKING -> (0.35f + abs(sin(phase * 9f)) * 0.65f)
                VoiceOrbMode.LISTENING -> (0.12f + liveMicLevel * 0.55f).coerceIn(0.12f, 0.72f)
                else -> 0.03f
            }
            val blinkWave = sin(phase * 1.6f)
            val eyeBlink = if (blinkWave > 0.96f) (blinkWave - 0.96f) / 0.04f else 0f
            val speakScale = 1f + if (mode == VoiceOrbMode.SPEAKING) mouthOpen * 0.045f else 0f
            val unit = (size.minDimension / 196f) * speakScale

            // Multi-tone depth halo behind sculpted glass head (NO hardcoded blue)
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(
                        (if (isDisconnected) colorStack.stateWarn else colorStack.primary).copy(alpha = 0.24f),
                        colorStack.secondary.copy(alpha = 0.10f),
                        Color.Transparent
                    ),
                    center = Offset(cx - 12f, cy - 14f),
                    radius = size.minDimension * 0.52f
                ),
                radius = size.minDimension * 0.52f,
                center = Offset(cx, cy)
            )

            // Multi-stop prismatic orbital ring
            drawCircle(
                brush = Brush.sweepGradient(
                    listOf(
                        colorStack.rimWarm.copy(alpha = 0.44f),
                        colorStack.primary.copy(alpha = 0.46f),
                        colorStack.secondary.copy(alpha = 0.38f),
                        colorStack.tertiary.copy(alpha = 0.44f),
                        colorStack.rimWarm.copy(alpha = 0.44f)
                    )
                ),
                radius = size.minDimension * 0.45f,
                center = Offset(cx, cy),
                style = Stroke(width = 1.6f)
            )

            data class P3(val x: Float, val y: Float, val z: Float, val s: Float, val v: Float)

            fun project(u: Float, v: Float, extraZ: Float = 0f, extraY: Float = 0f): P3 {
                val lat = v * (PI.toFloat() * 0.48f)
                val lon = u * (PI.toFloat() * 0.46f)
                var x = sin(lon) * cos(lat * 0.85f) * 44f * unit
                var y = sin(lat) * 60f * unit + extraY * unit
                var z = cos(lon) * cos(lat * 0.85f) * 40f * unit + extraZ * unit

                if (v > 0.15f) {
                    val taper = 1f - ((v - 0.15f) / 0.85f) * 0.42f
                    x *= taper
                    z *= (0.96f - (v - 0.15f) * 0.16f)
                }
                if (v < -0.18f && v > -0.52f) {
                    val b = kotlin.math.exp(-((v + 0.30f) / 0.11f) * ((v + 0.30f) / 0.11f))
                    z += b * 6f * unit
                }
                val eyeL = kotlin.math.exp(-(((u + 0.35f) / 0.16f) * ((u + 0.35f) / 0.16f) + ((v + 0.12f) / 0.10f) * ((v + 0.12f) / 0.10f)))
                val eyeR = kotlin.math.exp(-(((u - 0.35f) / 0.16f) * ((u - 0.35f) / 0.16f) + ((v + 0.12f) / 0.10f) * ((v + 0.12f) / 0.10f)))
                z -= (eyeL + eyeR) * 8f * unit

                val nose = kotlin.math.exp(-((u / 0.12f) * (u / 0.12f) + ((v - 0.18f) / 0.18f) * ((v - 0.18f) / 0.18f)))
                z += nose * 10.5f * unit

                val cheekL = kotlin.math.exp(-(((u + 0.42f) / 0.20f) * ((u + 0.42f) / 0.20f) + ((v - 0.14f) / 0.14f) * ((v - 0.14f) / 0.14f)))
                val cheekR = kotlin.math.exp(-(((u - 0.42f) / 0.20f) * ((u - 0.42f) / 0.20f) + ((v - 0.14f) / 0.14f) * ((v - 0.14f) / 0.14f)))
                z += (cheekL + cheekR) * 5.2f * unit

                if (v > 0.46f) y += mouthOpen * 7.5f * unit

                val cz = cos(roll); val sz = sin(roll)
                val x0 = x * cz - y * sz
                val y0 = x * sz + y * cz
                val cy1 = cos(yaw); val sy1 = sin(yaw)
                val x1 = x0 * cy1 + z * sy1
                val z1 = -x0 * sy1 + z * cy1
                val cx1 = cos(pitch); val sx1 = sin(pitch)
                val y2 = y0 * cx1 - z1 * sx1
                val z2 = y0 * sx1 + z1 * cx1
                val sc = 260f / (260f - z2).coerceAtLeast(60f)
                return P3(cx + x1 * sc, cy + y2 * sc, z2, sc, v)
            }

            // Build & render 10x10 depth-sorted multi-tone translucent glass face facets
            val rows = 10
            val cols = 10
            val reuseQuad = Path()
            val grid = Array(rows) { r ->
                val v = (r.toFloat() / (rows - 1)) * 2f - 1f
                Array(cols) { c ->
                    val u = (c.toFloat() / (cols - 1)) * 2f - 1f
                    project(u, v)
                }
            }
            for (r in 0 until rows - 1) {
                for (c in 0 until cols - 1) {
                    val a = grid[r][c]
                    val b = grid[r][c + 1]
                    val d = grid[r + 1][c + 1]
                    val e = grid[r + 1][c]
                    val avgZ = (a.z + b.z + d.z + e.z) / 4f
                    val avgV = (a.v + b.v + d.v + e.v) / 4f
                    val dt = ((avgZ + 32f) / 76f).coerceIn(0f, 1f)
                    val tone = when {
                        isDisconnected -> lerpColor(colorStack.stateWarn, colorStack.secondary, 0.35f)
                        avgV < -0.15f -> lerpColor(colorStack.primary, colorStack.rimWarm, dt * 0.65f)
                        avgV > 0.25f -> lerpColor(colorStack.secondary, colorStack.tertiary, dt * 0.35f)
                        else -> lerpColor(colorStack.secondary, colorStack.primary, dt * 0.72f)
                    }
                    reuseQuad.reset()
                    reuseQuad.moveTo(a.x, a.y); reuseQuad.lineTo(b.x, b.y); reuseQuad.lineTo(d.x, d.y); reuseQuad.lineTo(e.x, e.y); reuseQuad.close()
                    drawPath(reuseQuad, color = tone.copy(alpha = 0.04f + dt * 0.12f))
                    drawPath(reuseQuad, color = tone.copy(alpha = 0.14f + dt * 0.44f), style = Stroke(width = 0.85f + dt * 0.45f))
                }
            }

            // Luminous blinking iris / pupil nodes inside recessed 3D sockets
            val eyeH = (1f - eyeBlink).coerceAtLeast(0.14f) * 3.2f * unit
            listOf(-0.35f, 0.35f).forEach { eu ->
                val ep = project(eu, -0.12f, extraZ = 2.5f)
                val eyeCol = if (isDisconnected) colorStack.stateWarn else colorStack.rimWarm
                drawOval(
                    color = eyeCol.copy(alpha = 0.94f),
                    topLeft = Offset(ep.x - 6.8f * ep.s * unit, ep.y - eyeH * ep.s),
                    size = Size(13.6f * ep.s * unit, eyeH * 2f * ep.s)
                )
            }

            // Articulated luminous mouth seam synced to voice/speaking amplitude
            val mLeft = project(-0.24f, 0.46f, extraZ = 2f)
            val mMid = project(0f, 0.46f, extraZ = 2.5f, extraY = mouthOpen * 4.5f)
            val mRight = project(0.24f, 0.46f, extraZ = 2f)
            val mouthPath = Path().apply {
                moveTo(mLeft.x, mLeft.y)
                quadraticTo(mMid.x, mMid.y, mRight.x, mRight.y)
            }
            drawPath(
                mouthPath,
                color = (if (mode == VoiceOrbMode.SPEAKING) colorStack.rimWarm else colorStack.tertiary).copy(alpha = 0.92f),
                style = Stroke(width = 1.8f + mouthOpen * 1.4f, cap = StrokeCap.Round)
            )
        }
    }
}

@Composable
private fun CyanEqualizerWaveform(mode: VoiceOrbMode, liveMicLevel: Float = 0f) {
    val inf = rememberInfiniteTransition(label = "eq")
    val phase by inf.animateFloat(
        initialValue = 0f, targetValue = (2 * PI).toFloat(),
        animationSpec = infiniteRepeatable(tween(1100, easing = LinearEasing)), label = "eqPhase"
    )
    Canvas(modifier = Modifier.width(196.dp).height(20.dp)) {
        val bars = 24
        val step = size.width / bars
        val ampScale = when (mode) {
            VoiceOrbMode.SPEAKING -> 0.95f
            VoiceOrbMode.LISTENING -> if (liveMicLevel > 0.02f) (0.30f + liveMicLevel * 0.70f).coerceIn(0.30f, 1.0f) else 0.75f
            VoiceOrbMode.THINKING -> 0.55f
            else -> 0.22f
        }
        val color = if (mode == VoiceOrbMode.SPEAKING) HudAmber else HudCyan
        for (i in 0 until bars) {
            val centerFade = 1f - abs((i - (bars - 1) / 2f) / (bars / 2f))
            val w = abs(sin(phase + i * 0.52f))
            val h = maxOf(3f, (4f + w * size.height * ampScale) * (0.35f + centerFade * 0.65f))
            drawRoundRect(
                color = color.copy(alpha = 0.3f + centerFade * 0.65f),
                topLeft = Offset(i * step + 1.5f, (size.height - h) / 2f),
                size = Size(step - 3f, h),
                cornerRadius = CornerRadius(3f, 3f)
            )
        }
    }
}

@Composable
private fun GlassChatBubble(message: ChatMessage) {
    val align = if (message.isUser) Alignment.End else Alignment.Start
    val bg = if (message.isUser) Color(0x2AE6DDD4) else Color(0x9918151C)
    val border = if (message.isUser) HudCyanBorder else HudHairline
    val shape = RoundedCornerShape(
        topStart = 16.dp, topEnd = 16.dp,
        bottomStart = if (message.isUser) 16.dp else 5.dp,
        bottomEnd = if (message.isUser) 5.dp else 16.dp
    )
    Column(modifier = Modifier.fillMaxWidth(), horizontalAlignment = align) {
        Surface(shape = shape, color = bg, border = BorderStroke(1.dp, border), modifier = Modifier.widthIn(max = 300.dp)) {
            Text(
                text = message.text,
                color = if (message.isUser) Color.White else HudText,
                fontSize = 14.sp,
                lineHeight = 20.sp,
                modifier = Modifier.padding(horizontal = 13.dp, vertical = 9.dp)
            )
        }
    }
}

@Composable
private fun JarvisIosSettingsTab(
    state: JarvisMainUiState,
    isConnected: Boolean,
    glassStyle: GlassStyle,
    colorMode: ColorMode,
    colorStack: JarvisColorStack,
    crossWindowBlurOn: Boolean,
    effects3dEnabled: Boolean,
    tiltState: androidx.compose.runtime.State<Offset>,
    effective3d: Boolean,
    onSelectColorMode: (ColorMode) -> Unit,
    onSelectGlassStyle: (GlassStyle) -> Unit,
    onToggleEffects3d: (Boolean) -> Unit,
    onOpenQrScanner: () -> Unit,
    onUpdateConnectionConfig: (String, String, String, String) -> Unit,
    onConnectService: () -> Unit,
    onDisconnectService: () -> Unit,
    onTestConnection: (String, String) -> Unit,
    onToggleOfflineBrain: (Boolean) -> Unit,
    onToggleAlwaysSpeak: (Boolean) -> Unit,
    onToggleQuietMode: (Boolean) -> Unit,
    onToggleAskBeforeLockSleep: (Boolean) -> Unit = {},
    onToggleHandsFree: (Boolean) -> Unit = {},
    onToggleBackgroundListen: (Boolean) -> Unit = {},
    onSelectPauseBeforeSend: (Long) -> Unit = {},
    onOpenBatteryOptimization: () -> Unit = {},
    onOpenOverlaySettings: () -> Unit = {},
    onOpenAccessibilitySettings: () -> Unit = {},
    onPauseAccessibilityForUpi: () -> Unit = {},
    onOpenDefaultAssistantSettings: () -> Unit = {},
    onToggleMorningBriefing: (Boolean) -> Unit = {},
    onSelectBriefingTime: (String) -> Unit = {},
    onTestNotification: () -> Unit = {},
    onLoadLocalModel: () -> Unit,
    onRefreshHybridMode: () -> Unit,
    onSyncNotes: () -> Unit,
    onWakeLaptop: () -> Unit,
    onToggleMeetingScribe: () -> Unit,
    onSystemCheck: () -> Unit,
    onReplayPendingTasks: () -> Unit,
    onClearPendingTasks: () -> Unit,
    onOpenHudSimulator: () -> Unit,
    modifier: Modifier = Modifier
) {
    var serverUrl by remember(state.serverUrl) { mutableStateOf(state.serverUrl) }
    var authToken by remember(state.authToken) { mutableStateOf(state.authToken) }
    var deviceId by remember(state.deviceId) { mutableStateOf(state.deviceId) }
    var pcMac by remember(state.pcMacAddress) { mutableStateOf(state.pcMacAddress) }
    var showToken by remember { mutableStateOf(false) }
    var advancedExpanded by remember { mutableStateOf(false) }

    Column(
        modifier = modifier
            .fillMaxWidth()
            .verticalScroll(rememberScrollState())
            .padding(top = 6.dp, bottom = 18.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        // Grouped iOS Card 0: Compact Glass Style & 3D Effects
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .tilt3DParallax(tiltState, enabled = effective3d, maxDeg = 4.5f)
                .liquidGlassSurface(
                    shape = RoundedCornerShape(20.dp),
                    style = glassStyle,
                    colorStack = colorStack,
                    crossWindowBlurEnabled = crossWindowBlurOn,
                    strong = true
                )
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("Color Mode", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(999.dp))
                        .background(colorStack.deepBase.copy(alpha = 0.50f))
                        .border(1.dp, HudHairline, RoundedCornerShape(999.dp))
                        .padding(3.dp),
                    horizontalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    ColorMode.entries.forEach { option ->
                        val active = option == colorMode
                        val modeInteraction = remember { MutableInteractionSource() }
                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .weight(1f)
                                .springPress(modeInteraction, withHaptic = true)
                                .clip(RoundedCornerShape(999.dp))
                                .background(
                                    if (active) Brush.linearGradient(
                                        listOf(colorStack.primary.copy(alpha = 0.36f), colorStack.secondary.copy(alpha = 0.30f))
                                    ) else Brush.linearGradient(listOf(Color.Transparent, Color.Transparent))
                                )
                                .border(
                                    width = if (active) 1.dp else 0.dp,
                                    color = if (active) colorStack.tertiary.copy(alpha = 0.55f) else Color.Transparent,
                                    shape = RoundedCornerShape(999.dp)
                                )
                                .clickable(interactionSource = modeInteraction, indication = null) {
                                    onSelectColorMode(option)
                                }
                                .padding(vertical = 8.dp)
                        ) {
                            Text(
                                text = option.label,
                                color = if (active) Color.White else HudMuted,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.SemiBold,
                                maxLines = 1
                            )
                        }
                    }
                }
                Text("Glass Style", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(999.dp))
                        .background(Color(0x55040A16))
                        .border(1.dp, HudHairline, RoundedCornerShape(999.dp))
                        .padding(3.dp),
                    horizontalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    GlassStyle.entries.forEach { option ->
                        val active = option == glassStyle
                        val pillInteraction = remember { MutableInteractionSource() }
                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .weight(1f)
                                .springPress(pillInteraction, withHaptic = true)
                                .clip(RoundedCornerShape(999.dp))
                                .background(
                                    if (active) colorStack.primary.copy(alpha = 0.34f) else Color.Transparent
                                )
                                .border(
                                    width = if (active) 1.dp else 0.dp,
                                    color = if (active) HudCyanBorder else Color.Transparent,
                                    shape = RoundedCornerShape(999.dp)
                                )
                                .clickable(interactionSource = pillInteraction, indication = null) {
                                    onSelectGlassStyle(option)
                                }
                                .padding(vertical = 8.dp)
                        ) {
                            Text(
                                text = option.label,
                                color = if (active) Color.White else HudMuted,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.SemiBold,
                                maxLines = 1
                            )
                        }
                    }
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("3D Effects", color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                        Text("Gyroscope tilt, parallax & 3D orbit", color = HudMuted, fontSize = 11.sp)
                    }
                    Switch(
                        checked = effects3dEnabled,
                        onCheckedChange = onToggleEffects3d,
                        colors = SwitchDefaults.colors(checkedThumbColor = Color.White, checkedTrackColor = HudCyan)
                    )
                }
            }
        }

        // Grouped iOS Card 1: Connect to Laptop
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .tilt3DParallax(tiltState, enabled = effective3d, maxDeg = 4.5f)
                .liquidGlassSurface(
                    shape = RoundedCornerShape(20.dp),
                    style = glassStyle,
                    colorStack = colorStack,
                    crossWindowBlurEnabled = crossWindowBlurOn,
                    strong = true
                )
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
                    Text("Connect to Laptop", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        val badgeColor = when {
                            isConnected -> HudGreen
                            state.isTestingConnection -> HudCyan
                            else -> HudDanger
                        }
                        val badgeText = when {
                            isConnected -> "Online"
                            state.isTestingConnection -> "Waking…"
                            else -> "Offline"
                        }
                        Box(modifier = Modifier.size(8.dp).clip(CircleShape).background(badgeColor))
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(badgeText, color = badgeColor, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                    }
                }

                val qrInt = rememberLiquidButtonInteraction()
                Button(
                    onClick = onOpenQrScanner,
                    interactionSource = qrInt,
                    colors = ButtonDefaults.buttonColors(containerColor = colorStack.primary, contentColor = colorStack.deepBase),
                    shape = RoundedCornerShape(999.dp),
                    modifier = Modifier.fillMaxWidth().liquidPress(qrInt, colorStack = colorStack)
                ) {
                    Icon(Icons.Rounded.QrCodeScanner, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(modifier = Modifier.width(8.dp))
                    Text("Scan QR Code", fontWeight = FontWeight.Bold, maxLines = 1)
                }

                OutlinedTextField(
                    value = serverUrl,
                    onValueChange = { serverUrl = it },
                    label = { Text("Server URL", color = HudMuted) },
                    placeholder = { Text(JarvisEndpoints.DEFAULT_CLOUD_BRAIN_URL, color = Color(0xFF5D7696)) },
                    singleLine = true,
                    shape = RoundedCornerShape(14.dp),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = HudCyan, unfocusedBorderColor = HudHairline,
                        focusedTextColor = Color.White, unfocusedTextColor = Color.White
                    ),
                    modifier = Modifier.fillMaxWidth()
                )

                OutlinedTextField(
                    value = authToken,
                    onValueChange = { authToken = it },
                    label = { Text("Auth Token", color = HudMuted) },
                    singleLine = true,
                    shape = RoundedCornerShape(14.dp),
                    visualTransformation = if (showToken) VisualTransformation.None else PasswordVisualTransformation(),
                    trailingIcon = {
                        IconButton(onClick = { showToken = !showToken }) {
                            Icon(if (showToken) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility, contentDescription = null, tint = HudMuted)
                        }
                    },
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = HudCyan, unfocusedBorderColor = HudHairline,
                        focusedTextColor = Color.White, unfocusedTextColor = Color.White
                    ),
                    modifier = Modifier.fillMaxWidth()
                )

                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                    val testInt = rememberLiquidButtonInteraction()
                    OutlinedButton(
                        onClick = {
                            onUpdateConnectionConfig(serverUrl, authToken, deviceId, pcMac)
                            onTestConnection(serverUrl, authToken)
                        },
                        interactionSource = testInt,
                        border = BorderStroke(1.dp, colorStack.tertiary.copy(alpha = 0.55f)),
                        shape = RoundedCornerShape(999.dp),
                        modifier = Modifier.weight(1f).liquidPress(testInt, colorStack = colorStack, enabled = !state.isTestingConnection),
                        enabled = !state.isTestingConnection
                    ) {
                        Text(if (state.isTestingConnection) "Testing..." else "Test Connection", color = HudCyan, maxLines = 1, fontSize = 13.sp)
                    }
                    Button(
                        onClick = {
                            onUpdateConnectionConfig(serverUrl, authToken, deviceId, pcMac)
                            onConnectService()
                            onTestConnection(serverUrl, authToken)
                        },
                        colors = ButtonDefaults.buttonColors(containerColor = HudGreen, contentColor = Color(0xFF031A10)),
                        shape = RoundedCornerShape(999.dp),
                        modifier = Modifier.weight(0.65f)
                    ) {
                        Text("Save", fontWeight = FontWeight.Bold, maxLines = 1, fontSize = 13.sp)
                    }
                }

                if (!state.connectionTestStatus.isNullOrBlank()) {
                    Text(
                        text = state.connectionTestStatus,
                        color = when (state.connectionTestOk) { true -> HudGreen; false -> HudDanger; null -> HudCyan },
                        fontSize = 12.sp
                    )
                }
            }
        }

        // Grouped iOS Card 1.5: Phone Control (Cross-App Accessibility + UPI-Safe Pause)
        Surface(shape = RoundedCornerShape(20.dp), color = HudGlass, border = BorderStroke(1.dp, HudHairline)) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("Phone Control", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                    val enabled = state.accessibilityEnabled
                    val pillColor = if (enabled) HudGreen else HudAmber
                    val pillBg = if (enabled) Color(0x2622C55E) else Color(0x26F59E0B)
                    Surface(
                        shape = RoundedCornerShape(999.dp),
                        color = pillBg,
                        border = BorderStroke(1.dp, pillColor),
                        modifier = Modifier.clickable { onOpenAccessibilitySettings() }
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Box(modifier = Modifier.size(7.dp).clip(CircleShape).background(pillColor))
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(
                                text = if (enabled) "Cross-App Control: Enabled" else "Cross-App Control: Off",
                                color = pillColor,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.SemiBold,
                                maxLines = 1
                            )
                        }
                    }
                }

                if (!state.accessibilityEnabled) {
                    Text(
                        text = "One-time setup: Tap the status pill above → Installed apps → JARVIS → Turn On. If Android greys it out, open App Info → ⋮ menu → \"Allow restricted settings\" first.",
                        color = HudMuted,
                        fontSize = 11.sp
                    )
                } else {
                    Text(
                        text = "UPI, banking, password managers & security installer screens are always hard-blocked.",
                        color = HudMuted,
                        fontSize = 11.sp
                    )
                }

                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                    OutlinedButton(
                        onClick = onOpenAccessibilitySettings,
                        shape = RoundedCornerShape(999.dp),
                        border = BorderStroke(1.dp, HudCyanBorder),
                        modifier = Modifier.weight(1f)
                    ) {
                        Text(
                            text = if (state.accessibilityEnabled) "Accessibility" else "Enable Control",
                            color = HudCyan,
                            fontSize = 12.sp,
                            maxLines = 1
                        )
                    }
                    Button(
                        onClick = onPauseAccessibilityForUpi,
                        enabled = state.accessibilityEnabled,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = Color(0xFFDC2626),
                            contentColor = Color.White,
                            disabledContainerColor = Color(0x22FFFFFF),
                            disabledContentColor = HudMuted
                        ),
                        shape = RoundedCornerShape(999.dp),
                        modifier = Modifier.weight(1.1f)
                    ) {
                        Text("Pause for UPI / Banking", fontSize = 11.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
                    }
                }

                HorizontalDivider(color = HudHairline)

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("Daily Morning Briefing", color = HudText, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Text("Push summary & due reminders via ntfy", color = HudMuted, fontSize = 11.sp)
                    }
                    Switch(
                        checked = state.morningBriefingEnabled,
                        onCheckedChange = onToggleMorningBriefing,
                        colors = SwitchDefaults.colors(checkedTrackColor = HudCyan, checkedThumbColor = Color.White)
                    )
                }

                if (state.morningBriefingEnabled) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                        listOf("07:00", "08:00", "09:00").forEach { t ->
                            val selected = state.morningBriefingTime == t
                            Surface(
                                shape = RoundedCornerShape(999.dp),
                                color = if (selected) HudCyan.copy(alpha = 0.28f) else Color(0x14FFFFFF),
                                border = BorderStroke(1.dp, if (selected) HudCyan else HudHairline),
                                modifier = Modifier
                                    .weight(1f)
                                    .clickable { onSelectBriefingTime(t) }
                            ) {
                                Text(
                                    text = t,
                                    color = if (selected) Color.White else HudMuted,
                                    fontSize = 11.sp,
                                    fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                                    textAlign = TextAlign.Center,
                                    modifier = Modifier.padding(vertical = 6.dp)
                                )
                            }
                        }
                    }
                }

                OutlinedButton(
                    onClick = onTestNotification,
                    shape = RoundedCornerShape(999.dp),
                    border = BorderStroke(1.dp, HudCyanBorder),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("Test Notification (ntfy)", color = HudCyan, fontSize = 12.sp, maxLines = 1)
                }

                if (!state.notificationTestStatus.isNullOrBlank()) {
                    Text(
                        text = state.notificationTestStatus,
                        color = if (state.notificationTestStatus.contains("sent", ignoreCase = true)) HudGreen else HudAmber,
                        fontSize = 11.sp
                    )
                }
            }
        }

        // Grouped iOS Card 2: Voice & Language
        Surface(shape = RoundedCornerShape(20.dp), color = HudGlass, border = BorderStroke(1.dp, HudHairline)) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Voice & Language", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                Text("Auto-detects English, मराठी (Marathi), and हिंदी (Hindi) when you speak or type.", color = HudMuted, fontSize = 12.sp)
                Text(
                    text = state.voiceEngineStatus,
                    color = if (state.voiceEngineStatus.contains("Sarvam AI")) HudGreen else HudAmber,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Medium
                )
                HorizontalDivider(color = HudHairline)
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Pause Before Sending", color = HudText, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                    Text("How long JARVIS waits quietly before finishing your sentence", color = HudMuted, fontSize = 11.sp)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                        val options = listOf(
                            "Short: 1.5s" to JarvisAudioRecorder.PAUSE_SHORT_MS,
                            "Normal: 2.5s" to JarvisAudioRecorder.PAUSE_NORMAL_MS,
                            "Long: 4.0s" to JarvisAudioRecorder.PAUSE_LONG_MS
                        )
                        options.forEach { (label, ms) ->
                            val selected = state.pauseBeforeSendMs == ms
                            Surface(
                                shape = RoundedCornerShape(999.dp),
                                color = if (selected) HudCyan.copy(alpha = 0.28f) else Color(0x14FFFFFF),
                                border = BorderStroke(1.dp, if (selected) HudCyan else HudHairline),
                                modifier = Modifier
                                    .weight(1f)
                                    .clickable { onSelectPauseBeforeSend(ms) }
                            ) {
                                Text(
                                    text = label,
                                    color = if (selected) Color.White else HudMuted,
                                    fontSize = 11.sp,
                                    fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                                    textAlign = TextAlign.Center,
                                    maxLines = 1,
                                    modifier = Modifier.padding(horizontal = 6.dp, vertical = 7.dp)
                                )
                            }
                        }
                    }
                }
                HorizontalDivider(color = HudHairline)
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("Hands-Free (\"Jarvis\")", color = HudText, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Text("Say \"Jarvis\" with no button — supports pause or one-breath commands", color = HudMuted, fontSize = 11.sp)
                    }
                    Switch(
                        checked = state.handsFreeEnabled,
                        onCheckedChange = onToggleHandsFree,
                        colors = SwitchDefaults.colors(checkedTrackColor = HudCyan, checkedThumbColor = Color.White)
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("Listen in Background", color = HudText, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Text("Keep listening with compact notification & Pause button", color = HudMuted, fontSize = 11.sp)
                    }
                    Switch(
                        checked = state.backgroundListenEnabled,
                        onCheckedChange = onToggleBackgroundListen,
                        colors = SwitchDefaults.colors(checkedTrackColor = HudCyan, checkedThumbColor = Color.White)
                    )
                }
                OutlinedButton(
                    onClick = onOpenBatteryOptimization,
                    shape = RoundedCornerShape(999.dp),
                    border = BorderStroke(1.dp, HudCyanBorder),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("Battery Optimization (Set Unrestricted)", color = HudCyan, fontSize = 12.sp, maxLines = 1)
                }
                OutlinedButton(
                    onClick = onOpenDefaultAssistantSettings,
                    shape = RoundedCornerShape(999.dp),
                    border = BorderStroke(1.dp, HudCyanBorder),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("Default Digital Assistant (Power Button)", color = HudCyan, fontSize = 12.sp, maxLines = 1)
                }
                Text(
                    text = "Tip: Add the \"Ask JARVIS\" Quick Settings tile or set JARVIS as Default Digital Assistant to summon with Listen in Background OFF.",
                    color = HudMuted,
                    fontSize = 10.sp
                )
                Text(
                    "Allow \"Display over other apps\" if you want background voice commands to open apps automatically instead of posting a tap notification.",
                    color = HudMuted,
                    fontSize = 11.sp
                )
                OutlinedButton(
                    onClick = onOpenOverlaySettings,
                    shape = RoundedCornerShape(999.dp),
                    border = BorderStroke(1.dp, HudCyanBorder),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("Display over other apps (Auto-launch)", color = HudCyan, fontSize = 12.sp, maxLines = 1)
                }
                HorizontalDivider(color = HudHairline)
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("Always Speak Replies", color = HudText, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Text("Speak every reply out loud (voice, text, or tap)", color = HudMuted, fontSize = 11.sp)
                    }
                    Switch(
                        checked = state.alwaysSpeakReplies,
                        onCheckedChange = onToggleAlwaysSpeak,
                        colors = SwitchDefaults.colors(checkedTrackColor = HudCyan, checkedThumbColor = Color.White)
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("Mute / Quiet Mode", color = HudText, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Text("Silence spoken replies temporarily", color = HudMuted, fontSize = 11.sp)
                    }
                    Switch(
                        checked = state.quietMode,
                        onCheckedChange = onToggleQuietMode,
                        colors = SwitchDefaults.colors(checkedTrackColor = HudDanger, checkedThumbColor = Color.White)
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("Ask before Lock/Sleep", color = HudText, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Text("OFF by default — Lock and Sleep run immediately", color = HudMuted, fontSize = 11.sp)
                    }
                    Switch(
                        checked = state.askBeforeLockSleep,
                        onCheckedChange = onToggleAskBeforeLockSleep,
                        colors = SwitchDefaults.colors(checkedTrackColor = HudCyan, checkedThumbColor = Color.White)
                    )
                }
            }
        }

        // ONE Collapsed iOS-Style Expandable Row: "Advanced"
        Surface(shape = RoundedCornerShape(20.dp), color = HudGlass, border = BorderStroke(1.dp, HudHairline)) {
            Column(modifier = Modifier.fillMaxWidth().animateContentSize(spring(dampingRatio = 0.72f, stiffness = 320f))) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { advancedExpanded = !advancedExpanded }
                        .padding(horizontal = 16.dp, vertical = 14.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Text("Advanced", color = HudCyan, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                    val chevronDeg by androidx.compose.animation.core.animateFloatAsState(
                        targetValue = if (advancedExpanded) 180f else 0f,
                        animationSpec = spring(dampingRatio = 0.68f, stiffness = 360f),
                        label = "advChevron"
                    )
                    Icon(
                        Icons.Rounded.ExpandMore,
                        contentDescription = null,
                        tint = HudMuted,
                        modifier = Modifier.graphicsLayer { rotationZ = chevronDeg }
                    )
                }

                AnimatedVisibility(visible = advancedExpanded) {
                    Column(
                        modifier = Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        HorizontalDivider(color = HudHairline)

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text("Offline Phone Brain Mode", color = HudText, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                                Text("OFF by default — uses .litertlm model", color = HudMuted, fontSize = 11.sp)
                            }
                            Switch(
                                checked = state.offlineBrainPreferred,
                                onCheckedChange = onToggleOfflineBrain,
                                colors = SwitchDefaults.colors(checkedThumbColor = Color.White, checkedTrackColor = HudCyan)
                            )
                        }

                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            val loadInt = rememberLiquidButtonInteraction()
                            OutlinedButton(onClick = onLoadLocalModel, interactionSource = loadInt, shape = RoundedCornerShape(999.dp), border = BorderStroke(1.dp, HudCyanBorder)) {
                                Text("Load Model", color = HudCyan, fontSize = 12.sp, maxLines = 1)
                            }
                            val syncInt = rememberLiquidButtonInteraction()
                            OutlinedButton(onClick = onSyncNotes, interactionSource = syncInt, shape = RoundedCornerShape(999.dp), border = BorderStroke(1.dp, HudCyanBorder)) {
                                Text("Sync Notes", color = HudCyan, fontSize = 12.sp, maxLines = 1)
                            }
                        }

                        OutlinedTextField(
                            value = deviceId, onValueChange = { deviceId = it },
                            label = { Text("Device ID", color = HudMuted) }, singleLine = true,
                            shape = RoundedCornerShape(14.dp), modifier = Modifier.fillMaxWidth()
                        )
                        OutlinedTextField(
                            value = pcMac, onValueChange = { pcMac = it },
                            label = { Text("PC MAC Address", color = HudMuted) }, singleLine = true,
                            shape = RoundedCornerShape(14.dp), modifier = Modifier.fillMaxWidth()
                        )

                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                            val wakeInt = rememberLiquidButtonInteraction()
                            OutlinedButton(onClick = onWakeLaptop, interactionSource = wakeInt, shape = RoundedCornerShape(999.dp), border = BorderStroke(1.dp, HudHairline), modifier = Modifier.weight(1f)) {
                                Text("Wake PC", color = HudText, fontSize = 12.sp, maxLines = 1)
                            }
                            val checkInt = rememberLiquidButtonInteraction()
                            OutlinedButton(onClick = onSystemCheck, interactionSource = checkInt, shape = RoundedCornerShape(999.dp), border = BorderStroke(1.dp, HudHairline), modifier = Modifier.weight(1f)) {
                                Text("Self-Test", color = HudText, fontSize = 12.sp, maxLines = 1)
                            }
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                            val scribeInt = rememberLiquidButtonInteraction()
                            OutlinedButton(onClick = onToggleMeetingScribe, interactionSource = scribeInt, shape = RoundedCornerShape(999.dp), border = BorderStroke(1.dp, HudHairline), modifier = Modifier.weight(1f)) {
                                Text("Meeting Scribe", color = HudText, fontSize = 12.sp, maxLines = 1)
                            }
                            val hudInt = rememberLiquidButtonInteraction()
                            OutlinedButton(onClick = onOpenHudSimulator, interactionSource = hudInt, shape = RoundedCornerShape(999.dp), border = BorderStroke(1.dp, HudAmberBorder), modifier = Modifier.weight(1f)) {
                                Text("Glasses HUD", color = HudAmber, fontSize = 12.sp, maxLines = 1)
                            }
                        }
                        if (state.pendingLaptopTasks.isNotEmpty()) {
                            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                                Text("Queued tasks: ${state.pendingLaptopTasks.size}", color = HudAmber, fontSize = 12.sp)
                                Row {
                                    TextButton(onClick = onReplayPendingTasks) { Text("Run", color = HudCyan, fontSize = 12.sp) }
                                    TextButton(onClick = onClearPendingTasks) { Text("Clear", color = HudDanger, fontSize = 12.sp) }
                                }
                            }
                        }
                        if (state.connectionState.isRunning) {
                            val discInt = rememberLiquidButtonInteraction()
                            OutlinedButton(onClick = onDisconnectService, interactionSource = discInt, shape = RoundedCornerShape(999.dp), border = BorderStroke(1.dp, HudDanger.copy(alpha = 0.6f)), modifier = Modifier.fillMaxWidth()) {
                                Text("Disconnect Service", color = Color(0xFFFFB0BE), fontSize = 12.sp)
                            }
                        }
                    }
                }
            }
        }
    }
}
