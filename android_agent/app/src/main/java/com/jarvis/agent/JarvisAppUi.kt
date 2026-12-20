package com.jarvis.agent

import android.graphics.Bitmap
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CameraAlt
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.LinkOff
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.PowerSettingsNew
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Security
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.AssistChip
import androidx.compose.material3.AssistChipDefaults
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

enum class JarvisTab(val label: String, val icon: ImageVector) {
    HOME("Voice", Icons.Rounded.GraphicEq),
    APPROVALS("Approvals", Icons.Rounded.CheckCircle),
    CAMERA("Camera", Icons.Rounded.CameraAlt),
    SETTINGS("Settings", Icons.Rounded.Settings)
}

enum class VoiceOrbMode { IDLE, LISTENING, THINKING, SPEAKING, PAUSED }

private val JarvisBluePrimary = Color(0xFF2563EB)
private val JarvisBlueDark = Color(0xFF1D4ED8)
private val JarvisBlueLight = Color(0xFF60A5FA)
private val JarvisBlueSoft = Color(0xFFEFF6FF)
private val JarvisBg = Color(0xFFF4F7FB)
private val JarvisTextDark = Color(0xFF0F172A)
private val JarvisTextMuted = Color(0xFF64748B)
private val JarvisSuccess = Color(0xFF16A34A)
private val JarvisDanger = Color(0xFFDC2626)

private val JarvisColorScheme = lightColorScheme(
    primary = JarvisBluePrimary,
    onPrimary = Color.White,
    primaryContainer = Color(0xFFDBEAFE),
    onPrimaryContainer = JarvisBlueDark,
    secondary = Color(0xFF3B82F6),
    onSecondary = Color.White,
    background = JarvisBg,
    onBackground = JarvisTextDark,
    surface = Color.White,
    onSurface = JarvisTextDark,
    surfaceVariant = Color(0xFFF8FAFC),
    onSurfaceVariant = JarvisTextMuted,
    outline = Color(0xFFCBD5E1)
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
    val isTestingConnection: Boolean = false,
    val connectionTestStatus: String? = null,
    val connectionTestOk: Boolean? = null,
    val showQrScanner: Boolean = false
)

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
    onOpenNotificationSettings: () -> Unit,
    onToggleOfflineBrain: (Boolean) -> Unit,
    onLoadLocalModel: () -> Unit,
    onRefreshHybridMode: () -> Unit,
    onSyncNotes: () -> Unit,
    onOpenHudSimulator: () -> Unit
) {
    MaterialTheme(colorScheme = JarvisColorScheme) {
        if (state.showQrScanner) {
            PairingQrScannerScreen(
                onQrDecoded = onQrDecoded,
                onClose = onCloseQrScanner
            )
            return@MaterialTheme
        }

        Scaffold(
            containerColor = JarvisBg,
            contentWindowInsets = WindowInsets.safeDrawing,
            bottomBar = {
                NavigationBar(containerColor = Color.White, tonalElevation = 2.dp) {
                    JarvisTab.entries.forEach { tab ->
                        val selected = state.selectedTab == tab
                        NavigationBarItem(
                            selected = selected,
                            onClick = { onSelectTab(tab) },
                            icon = { Icon(tab.icon, contentDescription = tab.label) },
                            label = {
                                val badge = if (tab == JarvisTab.APPROVALS && state.pendingApprovals.isNotEmpty()) {
                                    " (${state.pendingApprovals.size})"
                                } else ""
                                Text(tab.label + badge, fontSize = 11.sp)
                            },
                            colors = NavigationBarItemDefaults.colors(
                                selectedIconColor = JarvisBluePrimary,
                                selectedTextColor = JarvisBluePrimary,
                                indicatorColor = Color(0xFFDBEAFE),
                                unselectedIconColor = JarvisTextMuted,
                                unselectedTextColor = JarvisTextMuted
                            )
                        )
                    }
                }
            }
        ) { innerPadding ->
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(innerPadding)
            ) {
                when (state.selectedTab) {
                    JarvisTab.HOME -> HomeVoiceTab(
                        state = state,
                        onPushToTalk = onPushToTalk,
                        onSendPrompt = onSendPrompt,
                        onTogglePauseService = onTogglePauseService,
                        onOpenSetup = { onSelectTab(JarvisTab.SETTINGS) },
                        onReplayPendingTasks = onReplayPendingTasks,
                        onRemovePendingTask = onRemovePendingTask,
                        onClearPendingTasks = onClearPendingTasks
                    )
                    JarvisTab.APPROVALS -> ApprovalsActionsTab(
                        state = state,
                        onRefreshApprovals = onRefreshApprovals,
                        onResolveApproval = onResolveApproval,
                        onWakeLaptop = onWakeLaptop,
                        onToggleMeetingScribe = onToggleMeetingScribe,
                        onSystemCheck = onSystemCheck,
                        onReplayPendingTasks = onReplayPendingTasks,
                        onRemovePendingTask = onRemovePendingTask,
                        onClearPendingTasks = onClearPendingTasks
                    )
                    JarvisTab.CAMERA -> CameraEyesTab(
                        state = state,
                        onOpenSetup = { onSelectTab(JarvisTab.SETTINGS) },
                        onCapturePhoto = onShowJarvisCapture,
                        onQuestionChange = onVisionQuestionChange,
                        onAskVision = onAskVision,
                        onToggleLiveCoach = onToggleLiveCoach,
                        onLiveCoachFrame = onLiveCoachFrame,
                        onLiveCoachBargeIn = onLiveCoachBargeIn
                    )
                    JarvisTab.SETTINGS -> SettingsPairingTab(
                        state = state,
                        onOpenQrScanner = onOpenQrScanner,
                        onSaveConfig = onUpdateConnectionConfig,
                        onUpdateLiveModel = onUpdateLiveModel,
                        onConnect = onConnectService,
                        onDisconnect = onDisconnectService,
                        onTestConnection = onTestConnection,
                        onOpenAccessibility = onOpenAccessibilitySettings,
                        onOpenNotifications = onOpenNotificationSettings,
                        onToggleOfflineBrain = onToggleOfflineBrain,
                        onLoadLocalModel = onLoadLocalModel,
                        onRefreshHybridMode = onRefreshHybridMode,
                        onSyncNotes = onSyncNotes,
                        onSendPrompt = onSendPrompt,
                        onCancelReply = onCancelReply,
                        onOpenHudSimulator = onOpenHudSimulator
                    )
                }
            }
        }
    }
}

@Composable
private fun NotConnectedBanner(onClick: () -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .background(Color(0xFFFEF2F2))
            .border(1.dp, Color(0xFFFECACA), RoundedCornerShape(14.dp))
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        Icon(
            imageVector = Icons.Rounded.LinkOff,
            contentDescription = null,
            tint = JarvisDanger,
            modifier = Modifier.size(18.dp)
        )
        Text(
            text = "Not connected to laptop — Tap to set up",
            fontSize = 13.sp,
            fontWeight = FontWeight.SemiBold,
            color = Color(0xFF991B1B),
            modifier = Modifier.weight(1f)
        )
    }
}

private fun formatLanguageBadge(rawCode: String): String {
    return when (rawCode.trim().lowercase()) {
        "mr", "mr-in", "marathi" -> "MR • मराठी"
        "hi", "hi-in", "hindi" -> "HI • हिंदी"
        "en", "en-in", "en-us", "english" -> "EN"
        "hinglish", "en-hi", "hi-en" -> "HI • EN"
        "marathish", "en-mr", "mr-en" -> "MR • EN"
        "" -> "EN • MR • HI"
        else -> rawCode.trim().uppercase()
    }
}

@Composable
private fun HomeVoiceTab(
    state: JarvisMainUiState,
    onPushToTalk: () -> Unit,
    onSendPrompt: (String) -> Unit,
    onTogglePauseService: () -> Unit,
    onOpenSetup: () -> Unit,
    onReplayPendingTasks: () -> Unit,
    onRemovePendingTask: (Long) -> Unit,
    onClearPendingTasks: () -> Unit
) {
    var typedPrompt by remember { mutableStateOf("") }
    val pcLinked = state.connectionState.isConnected || state.hybridState.isOnline
    val isPaired = state.serverUrl.isNotBlank() && state.authToken.isNotBlank()
    val badgeLabel = when {
        state.connectionState.isPaused -> "Paused"
        state.offlineBrainPreferred && state.activeModelPath != null -> "Offline Brain"
        pcLinked -> "Connected"
        else -> "Not Connected"
    }
    val badgeBg = when {
        state.connectionState.isPaused -> Color(0xFFF1F5F9)
        state.offlineBrainPreferred && state.activeModelPath != null -> Color(0xFFDBEAFE)
        pcLinked -> Color(0xFFDCFCE7)
        else -> Color(0xFFFEE2E2)
    }
    val badgeDot = when {
        state.connectionState.isPaused -> Color(0xFF94A3B8)
        state.offlineBrainPreferred && state.activeModelPath != null -> JarvisBluePrimary
        pcLinked -> JarvisSuccess
        else -> JarvisDanger
    }
    val badgeFg = when {
        state.connectionState.isPaused -> Color(0xFF475569)
        state.offlineBrainPreferred && state.activeModelPath != null -> JarvisBlueDark
        pcLinked -> Color(0xFF166534)
        else -> Color(0xFF991B1B)
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .statusBarsPadding()
            .padding(horizontal = 20.dp, vertical = 16.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        // Header row with title + clear connection pill
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column {
                Text("JARVIS", fontSize = 22.sp, fontWeight = FontWeight.Bold, color = JarvisTextDark)
                Text("Personal Companion", fontSize = 12.sp, color = JarvisTextMuted)
            }
            Row(
                modifier = Modifier
                    .clip(RoundedCornerShape(50))
                    .background(badgeBg)
                    .clickable(onClick = onTogglePauseService)
                    .padding(horizontal = 12.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                Box(
                    modifier = Modifier
                        .size(8.dp)
                        .clip(CircleShape)
                        .background(badgeDot)
                )
                Text(badgeLabel, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, color = badgeFg)
            }
        }

        if (!isPaired || !pcLinked) {
            Spacer(modifier = Modifier.height(12.dp))
            NotConnectedBanner(onClick = onOpenSetup)
        }

        Spacer(modifier = Modifier.height(20.dp))

        // Large animated blue-and-white Voice Orb
        AnimatedVoiceOrb(
            mode = state.orbMode,
            onClick = onPushToTalk
        )

        Spacer(modifier = Modifier.height(14.dp))
        Text(
            text = when (state.orbMode) {
                VoiceOrbMode.LISTENING -> "Listening…"
                VoiceOrbMode.THINKING -> "Thinking…"
                VoiceOrbMode.SPEAKING -> "Speaking…"
                VoiceOrbMode.PAUSED -> "Paused — tap pill to resume"
                VoiceOrbMode.IDLE -> "Tap the orb or Push to Talk"
            },
            fontSize = 14.sp,
            color = JarvisTextMuted,
            fontWeight = FontWeight.Medium
        )

        Spacer(modifier = Modifier.height(18.dp))

        // Prominent Push-to-Talk button
        Button(
            onClick = onPushToTalk,
            modifier = Modifier
                .fillMaxWidth()
                .height(52.dp),
            shape = RoundedCornerShape(16.dp),
            colors = ButtonDefaults.buttonColors(containerColor = JarvisBluePrimary)
        ) {
            Icon(Icons.Rounded.Mic, contentDescription = null)
            Spacer(modifier = Modifier.width(8.dp))
            Text("Push to Talk  (EN • MR • HI)", fontWeight = FontWeight.SemiBold, fontSize = 15.sp)
        }

        Spacer(modifier = Modifier.height(12.dp))

        // Compact text fallback bar right beneath Push to Talk
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            OutlinedTextField(
                value = typedPrompt,
                onValueChange = { typedPrompt = it },
                modifier = Modifier.weight(1f),
                placeholder = { Text("Ask in English, मराठी, or हिंदी…", fontSize = 13.sp) },
                singleLine = true,
                shape = RoundedCornerShape(14.dp)
            )
            IconButton(
                onClick = {
                    val clean = typedPrompt.trim()
                    if (clean.isNotEmpty()) {
                        onSendPrompt(clean)
                        typedPrompt = ""
                    }
                },
                modifier = Modifier
                    .size(48.dp)
                    .clip(CircleShape)
                    .background(JarvisBluePrimary)
            ) {
                Icon(Icons.Rounded.Send, contentDescription = "Send", tint = Color.White)
            }
        }

        Spacer(modifier = Modifier.height(16.dp))

        // Live transcript card
        Card(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(18.dp),
            colors = CardDefaults.cardColors(containerColor = Color.White),
            elevation = CardDefaults.cardElevation(defaultElevation = 1.dp)
        ) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("Conversation", fontWeight = FontWeight.Bold, fontSize = 14.sp, color = JarvisTextDark)
                    Text(
                        text = formatLanguageBadge(state.lastLanguage),
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold,
                        color = JarvisBlueDark,
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .background(JarvisBlueSoft)
                            .padding(horizontal = 8.dp, vertical = 2.dp)
                    )
                }

                if (state.chatMessages.isEmpty() && !state.isSendingPrompt) {
                    Text(
                        text = "Ready whenever you are. Ask in English, मराठी, or हिंदी.",
                        fontSize = 14.sp,
                        lineHeight = 20.sp,
                        color = JarvisTextMuted
                    )
                } else {
                    Column(
                        modifier = Modifier.fillMaxWidth(),
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        state.chatMessages.takeLast(8).forEach { msg ->
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = if (msg.isUser) Arrangement.End else Arrangement.Start
                            ) {
                                Box(
                                    modifier = Modifier
                                        .clip(
                                            RoundedCornerShape(
                                                topStart = 14.dp,
                                                topEnd = 14.dp,
                                                bottomStart = if (msg.isUser) 14.dp else 4.dp,
                                                bottomEnd = if (msg.isUser) 4.dp else 14.dp
                                            )
                                        )
                                        .background(if (msg.isUser) JarvisBluePrimary else Color(0xFFF1F5F9))
                                        .padding(horizontal = 12.dp, vertical = 8.dp)
                                ) {
                                    Text(
                                        text = msg.text,
                                        fontSize = 14.sp,
                                        lineHeight = 20.sp,
                                        color = if (msg.isUser) Color.White else JarvisTextDark
                                    )
                                }
                            }
                        }
                    }
                }

                if (state.isSendingPrompt) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp, color = JarvisBluePrimary)
                        Text("Jarvis is thinking…", fontSize = 13.sp, color = JarvisBlueDark)
                    }
                }

                state.localUiError?.let { err ->
                    Text(err, fontSize = 12.sp, color = JarvisDanger)
                }
            }
        }

        Spacer(modifier = Modifier.height(10.dp))
        if (state.pendingLaptopTasks.isNotEmpty()) {
            PendingLaptopTasksCard(
                tasks = state.pendingLaptopTasks,
                onReplayAll = onReplayPendingTasks,
                onRemove = onRemovePendingTask,
                onClearAll = onClearPendingTasks
            )
            Spacer(modifier = Modifier.height(10.dp))
        }
    }
}

@Composable
private fun PendingLaptopTasksCard(
    tasks: List<PendingTaskItem>,
    onReplayAll: () -> Unit,
    onRemove: (Long) -> Unit,
    onClearAll: () -> Unit
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = Color.White),
        elevation = CardDefaults.cardElevation(defaultElevation = 1.dp)
    ) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column {
                    Text(
                        "Pending Laptop Tasks (${tasks.size})",
                        fontWeight = FontWeight.Bold,
                        fontSize = 14.sp,
                        color = JarvisTextDark
                    )
                    Text(
                        STATUS_QUEUED_PC_ASLEEP,
                        fontSize = 11.sp,
                        color = JarvisBlueDark
                    )
                }
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    OutlinedButton(onClick = onReplayAll, shape = RoundedCornerShape(10.dp)) {
                        Text("Run Now", fontSize = 11.sp)
                    }
                    OutlinedButton(onClick = onClearAll, shape = RoundedCornerShape(10.dp)) {
                        Text("Clear", fontSize = 11.sp)
                    }
                }
            }
            tasks.forEach { task ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(10.dp))
                        .background(JarvisBlueSoft)
                        .padding(horizontal = 10.dp, vertical = 8.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(modifier = Modifier.weight(1f).padding(end = 8.dp)) {
                        Text(task.commandText, fontSize = 13.sp, fontWeight = FontWeight.Medium, color = JarvisTextDark)
                        Text(
                            task.status + if (task.attempts > 0) " • ${task.attempts} retry" else "",
                            fontSize = 10.sp,
                            color = JarvisTextMuted
                        )
                    }
                    OutlinedButton(onClick = { onRemove(task.id) }, shape = RoundedCornerShape(8.dp)) {
                        Text("Drop", fontSize = 10.sp)
                    }
                }
            }
        }
    }
}

@Composable
private fun AnimatedVoiceOrb(
    mode: VoiceOrbMode,
    onClick: () -> Unit
) {
    val transition = rememberInfiniteTransition(label = "jarvis_orb")
    val pulse by transition.animateFloat(
        initialValue = 0.92f,
        targetValue = if (mode == VoiceOrbMode.LISTENING) 1.15f else 1.04f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = if (mode == VoiceOrbMode.LISTENING) 650 else 1800, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Reverse
        ),
        label = "pulse"
    )
    val spin by transition.animateFloat(
        initialValue = 0f,
        targetValue = 360f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 2200, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "spin"
    )

    val coreColor = if (mode == VoiceOrbMode.PAUSED) Color(0xFF94A3B8) else JarvisBluePrimary
    val haloColor = if (mode == VoiceOrbMode.PAUSED) Color(0xFFCBD5E1) else JarvisBlueLight

    Box(
        contentAlignment = Alignment.Center,
        modifier = Modifier
            .size(196.dp)
            .clickable(onClick = onClick)
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val center = Offset(size.width / 2f, size.height / 2f)
            val baseR = size.minDimension * 0.34f

            // Soft outer halo ring
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(haloColor.copy(alpha = 0.28f), Color.Transparent),
                    center = center,
                    radius = baseR * 1.48f * pulse
                ),
                radius = baseR * 1.48f * pulse,
                center = center
            )

            // Segmented orbital arcs
            val arcR = baseR * 1.16f
            val arcTopLeft = Offset(center.x - arcR, center.y - arcR)
            val arcSize = Size(arcR * 2f, arcR * 2f)
            val startOffset = if (mode == VoiceOrbMode.THINKING) spin else 0f
            drawArc(
                color = coreColor,
                startAngle = 210f + startOffset,
                sweepAngle = 120f,
                useCenter = false,
                topLeft = arcTopLeft,
                size = arcSize,
                style = Stroke(width = 7.dp.toPx(), cap = StrokeCap.Round)
            )
            drawArc(
                color = haloColor,
                startAngle = 30f + startOffset,
                sweepAngle = 120f,
                useCenter = false,
                topLeft = arcTopLeft,
                size = arcSize,
                style = Stroke(width = 7.dp.toPx(), cap = StrokeCap.Round)
            )

            // Solid blue sphere with inner white core
            drawCircle(color = coreColor, radius = baseR * 0.88f, center = center)
            drawCircle(color = Color.White.copy(alpha = 0.94f), radius = baseR * 0.46f, center = center)
            drawCircle(color = coreColor, radius = baseR * 0.25f, center = center)
            drawCircle(color = Color.White, radius = baseR * 0.11f, center = center)
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ApprovalsActionsTab(
    state: JarvisMainUiState,
    onRefreshApprovals: () -> Unit,
    onResolveApproval: (String, Boolean) -> Unit,
    onWakeLaptop: () -> Unit,
    onToggleMeetingScribe: () -> Unit,
    onSystemCheck: () -> Unit,
    onReplayPendingTasks: () -> Unit,
    onRemovePendingTask: (Long) -> Unit,
    onClearPendingTasks: () -> Unit
) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .statusBarsPadding()
            .padding(horizontal = 20.dp, vertical = 16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column {
                Text("Approvals & Actions", fontSize = 20.sp, fontWeight = FontWeight.Bold, color = JarvisTextDark)
                Text("Review CONFIRM_REQUIRED requests from your PC", fontSize = 12.sp, color = JarvisTextMuted)
            }
            IconButton(onClick = onRefreshApprovals) {
                Icon(Icons.Rounded.Refresh, contentDescription = "Refresh", tint = JarvisBluePrimary)
            }
        }

        // Quick Action Chips
        Card(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(16.dp),
            colors = CardDefaults.cardColors(containerColor = Color.White)
        ) {
            Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Quick Actions", fontWeight = FontWeight.SemiBold, fontSize = 13.sp, color = JarvisTextDark)
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    AssistChip(
                        onClick = onWakeLaptop,
                        label = { Text("Wake Laptop") },
                        leadingIcon = { Icon(Icons.Rounded.PowerSettingsNew, contentDescription = null, modifier = Modifier.size(16.dp)) },
                        colors = AssistChipDefaults.assistChipColors(containerColor = JarvisBlueSoft, labelColor = JarvisBlueDark)
                    )
                    AssistChip(
                        onClick = onToggleMeetingScribe,
                        label = { Text("Meeting Scribe") },
                        leadingIcon = { Icon(Icons.Rounded.Mic, contentDescription = null, modifier = Modifier.size(16.dp)) },
                        colors = AssistChipDefaults.assistChipColors(containerColor = JarvisBlueSoft, labelColor = JarvisBlueDark)
                    )
                    AssistChip(
                        onClick = onSystemCheck,
                        label = { Text("System Check") },
                        leadingIcon = { Icon(Icons.Rounded.Security, contentDescription = null, modifier = Modifier.size(16.dp)) },
                        colors = AssistChipDefaults.assistChipColors(containerColor = JarvisBlueSoft, labelColor = JarvisBlueDark)
                    )
                }
            }
        }

        state.actionFeedback?.let { msg ->
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(12.dp))
                    .background(JarvisBlueSoft)
                    .padding(12.dp)
            ) {
                Text(msg, fontSize = 13.sp, color = JarvisBlueDark)
            }
        }

        if (state.pendingLaptopTasks.isNotEmpty()) {
            PendingLaptopTasksCard(
                tasks = state.pendingLaptopTasks,
                onReplayAll = onReplayPendingTasks,
                onRemove = onRemovePendingTask,
                onClearAll = onClearPendingTasks
            )
        }

        if (state.approvalsLoading) {
            Box(modifier = Modifier.fillMaxWidth().padding(20.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = JarvisBluePrimary)
            }
        } else if (state.pendingApprovals.isEmpty()) {
            Card(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = Color.White)
            ) {
                Column(
                    modifier = Modifier.fillMaxWidth().padding(28.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Icon(Icons.Rounded.CheckCircle, contentDescription = null, tint = JarvisBlueLight, modifier = Modifier.size(36.dp))
                    Text("No Pending Approvals", fontWeight = FontWeight.SemiBold, color = JarvisTextDark)
                    Text(
                        "Any risky action on Windows or Android will appear here for your tap.",
                        fontSize = 12.sp,
                        color = JarvisTextMuted,
                        textAlign = TextAlign.Center
                    )
                }
            }
        } else {
            state.pendingApprovals.forEach { item ->
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(16.dp),
                    colors = CardDefaults.cardColors(containerColor = Color.White),
                    elevation = CardDefaults.cardElevation(defaultElevation = 2.dp)
                ) {
                    Column(
                        modifier = Modifier.padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text(item.title, fontWeight = FontWeight.Bold, fontSize = 15.sp, color = JarvisTextDark)
                            Text(
                                text = "CONFIRM_REQUIRED",
                                fontSize = 10.sp,
                                fontWeight = FontWeight.Bold,
                                color = JarvisDanger,
                                modifier = Modifier
                                    .clip(RoundedCornerShape(6.dp))
                                    .background(Color(0xFFFEE2E2))
                                    .padding(horizontal = 6.dp, vertical = 2.dp)
                            )
                        }
                        if (item.description.isNotBlank()) {
                            Text(item.description, fontSize = 13.sp, color = JarvisTextMuted)
                        }
                        Text("From: ${item.requester}  •  Target: ${item.targetDevice}", fontSize = 11.sp, color = JarvisTextMuted)
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(10.dp)
                        ) {
                            OutlinedButton(
                                onClick = { onResolveApproval(item.approvalId, false) },
                                modifier = Modifier.weight(1f),
                                shape = RoundedCornerShape(12.dp),
                                colors = ButtonDefaults.outlinedButtonColors(contentColor = JarvisDanger)
                            ) {
                                Text("Deny")
                            }
                            Button(
                                onClick = { onResolveApproval(item.approvalId, true) },
                                modifier = Modifier.weight(1f),
                                shape = RoundedCornerShape(12.dp),
                                colors = ButtonDefaults.buttonColors(containerColor = JarvisBluePrimary)
                            ) {
                                Text("Allow")
                            }
                        }
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CameraEyesTab(
    state: JarvisMainUiState,
    onOpenSetup: () -> Unit,
    onCapturePhoto: () -> Unit,
    onQuestionChange: (String) -> Unit,
    onAskVision: () -> Unit,
    onToggleLiveCoach: () -> Unit,
    onLiveCoachFrame: (ByteArray) -> Unit,
    onLiveCoachBargeIn: () -> Unit
) {
    val live = state.liveCoachState
    val isPaired = state.serverUrl.isNotBlank() && state.authToken.isNotBlank()
    val pcLinked = state.connectionState.isConnected || state.hybridState.isOnline
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .statusBarsPadding()
            .padding(horizontal = 20.dp, vertical = 16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        Text("Camera Eyes", fontSize = 20.sp, fontWeight = FontWeight.Bold, color = JarvisTextDark)
        Text("Use single-photo Snap & Ask, or toggle Live Coach (1 FPS + voice barge-in).", fontSize = 12.sp, color = JarvisTextMuted)

        if (!isPaired || !pcLinked) {
            NotConnectedBanner(onClick = onOpenSetup)
        }

        // Wave 3: Live Coach Mode Card (gemini-live-1, 16 kHz PCM in / 1 FPS JPEG / 24 kHz PCM out)
        Card(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(18.dp),
            colors = CardDefaults.cardColors(containerColor = Color.White),
            elevation = CardDefaults.cardElevation(defaultElevation = 1.dp)
        ) {
            Column(
                modifier = Modifier.padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("Live Coach (1 FPS)", fontWeight = FontWeight.Bold, fontSize = 15.sp, color = JarvisTextDark)
                        Text(
                            "${state.geminiLiveModel} • 16kHz mic • 24kHz reply • barge-in",
                            fontSize = 11.sp,
                            color = JarvisTextMuted
                        )
                    }
                    Switch(
                        checked = live.isActive,
                        onCheckedChange = { onToggleLiveCoach() },
                        colors = SwitchDefaults.colors(
                            checkedThumbColor = Color.White,
                            checkedTrackColor = JarvisDanger
                        )
                    )
                }

                if (live.isActive) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(8.dp))
                            .background(JarvisDanger)
                            .padding(horizontal = 12.dp, vertical = 6.dp),
                        horizontalArrangement = Arrangement.Center,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("CAMERA LIVE • ${live.framesSent} frames", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 12.sp)
                    }
                    LiveCoachCameraPreview(onJpegFrame = onLiveCoachFrame)
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        OutlinedButton(
                            onClick = onLiveCoachBargeIn,
                            modifier = Modifier.weight(1f),
                            shape = RoundedCornerShape(12.dp)
                        ) {
                            Text("Interrupt Jarvis")
                        }
                        Button(
                            onClick = onToggleLiveCoach,
                            modifier = Modifier.weight(1f),
                            shape = RoundedCornerShape(12.dp),
                            colors = ButtonDefaults.buttonColors(containerColor = JarvisDanger)
                        ) {
                            Text("Stop Live Coach")
                        }
                    }
                }

                Text(live.statusText, fontSize = 12.sp, color = JarvisBlueDark)
                if (live.lastTranscript.isNotBlank()) {
                    Text(live.lastTranscript, fontSize = 13.sp, color = JarvisTextDark)
                }
                live.error?.let { err ->
                    Text(err, fontSize = 11.sp, color = JarvisDanger)
                }
            }
        }

        Card(
            modifier = Modifier
                .fillMaxWidth()
                .height(220.dp),
            shape = RoundedCornerShape(18.dp),
            colors = CardDefaults.cardColors(containerColor = Color.White)
        ) {
            val bmp = state.capturedBitmap
            if (bmp != null) {
                Image(
                    bitmap = bmp.asImageBitmap(),
                    contentDescription = "Captured photo for Jarvis",
                    contentScale = ContentScale.Crop,
                    modifier = Modifier.fillMaxSize()
                )
            } else {
                Column(
                    modifier = Modifier.fillMaxSize().padding(24.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center
                ) {
                    Icon(Icons.Rounded.CameraAlt, contentDescription = null, tint = JarvisBlueLight, modifier = Modifier.size(44.dp))
                    Spacer(modifier = Modifier.height(8.dp))
                    Text("No photo captured yet", fontWeight = FontWeight.Medium, color = JarvisTextMuted)
                }
            }
        }

        Button(
            onClick = onCapturePhoto,
            modifier = Modifier.fillMaxWidth().height(50.dp),
            shape = RoundedCornerShape(14.dp),
            colors = ButtonDefaults.buttonColors(containerColor = JarvisBluePrimary)
        ) {
            Icon(Icons.Rounded.CameraAlt, contentDescription = null)
            Spacer(modifier = Modifier.width(8.dp))
            Text("Show Jarvis (Take Photo)", fontWeight = FontWeight.SemiBold)
        }

        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            listOf(
                "Check this circuit for wiring issues",
                "Summarize this whiteboard cleanly",
                "Explain these handwritten notes"
            ).forEach { chipPrompt ->
                AssistChip(
                    onClick = { onQuestionChange(chipPrompt) },
                    label = { Text(chipPrompt, fontSize = 11.sp) },
                    colors = AssistChipDefaults.assistChipColors(containerColor = JarvisBlueSoft, labelColor = JarvisBlueDark)
                )
            }
        }

        OutlinedTextField(
            value = state.visionQuestion,
            onValueChange = onQuestionChange,
            label = { Text("Question for Jarvis") },
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(14.dp)
        )

        Button(
            onClick = onAskVision,
            enabled = state.capturedBitmap != null && !state.isVisionLoading,
            modifier = Modifier.fillMaxWidth().height(48.dp),
            shape = RoundedCornerShape(14.dp),
            colors = ButtonDefaults.buttonColors(containerColor = JarvisBlueDark)
        ) {
            if (state.isVisionLoading) {
                CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp, color = Color.White)
                Spacer(modifier = Modifier.width(8.dp))
                Text("Analyzing photo…")
            } else {
                Text("Ask Jarvis About Photo")
            }
        }

        if (state.visionReply.isNotBlank()) {
            Card(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = Color.White)
            ) {
                Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Jarvis Sees", fontWeight = FontWeight.Bold, fontSize = 14.sp, color = JarvisBlueDark)
                    Text(state.visionReply, fontSize = 14.sp, lineHeight = 20.sp, color = JarvisTextDark)
                }
            }
        }
    }
}

@Composable
private fun SettingsPairingTab(
    state: JarvisMainUiState,
    onOpenQrScanner: () -> Unit,
    onSaveConfig: (String, String, String, String) -> Unit,
    onUpdateLiveModel: (String) -> Unit,
    onConnect: () -> Unit,
    onDisconnect: () -> Unit,
    onTestConnection: (String, String) -> Unit,
    onOpenAccessibility: () -> Unit,
    onOpenNotifications: () -> Unit,
    onToggleOfflineBrain: (Boolean) -> Unit,
    onLoadLocalModel: () -> Unit,
    onRefreshHybridMode: () -> Unit,
    onSyncNotes: () -> Unit,
    onSendPrompt: (String) -> Unit,
    onCancelReply: () -> Unit,
    onOpenHudSimulator: () -> Unit
) {
    var serverUrlDraft by remember(state.serverUrl) { mutableStateOf(state.serverUrl) }
    var tokenDraft by remember(state.authToken) { mutableStateOf(state.authToken) }
    var deviceIdDraft by remember(state.deviceId) { mutableStateOf(state.deviceId) }
    var macDraft by remember(state.pcMacAddress) { mutableStateOf(state.pcMacAddress) }
    var liveModelDraft by remember(state.geminiLiveModel) { mutableStateOf(state.geminiLiveModel) }
    var revealToken by remember { mutableStateOf(false) }
    var showAdvanced by remember { mutableStateOf(false) }

    val isConnected = state.connectionState.isConnected || state.hybridState.isOnline

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .statusBarsPadding()
            .padding(horizontal = 20.dp, vertical = 16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        Text("Settings", fontSize = 20.sp, fontWeight = FontWeight.Bold, color = JarvisTextDark)

        // Single clean Connect to Laptop card at the very top
        Card(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(16.dp),
            colors = CardDefaults.cardColors(containerColor = Color.White),
            elevation = CardDefaults.cardElevation(defaultElevation = 1.dp)
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("Connect to Laptop", fontWeight = FontWeight.Bold, fontSize = 16.sp, color = JarvisTextDark)
                    Row(
                        modifier = Modifier
                            .clip(RoundedCornerShape(50))
                            .background(if (isConnected) Color(0xFFDCFCE7) else Color(0xFFFEE2E2))
                            .padding(horizontal = 10.dp, vertical = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(8.dp)
                                .clip(CircleShape)
                                .background(if (isConnected) JarvisSuccess else JarvisDanger)
                        )
                        Text(
                            text = if (isConnected) "Connected" else "Not Connected",
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = if (isConnected) Color(0xFF166534) else Color(0xFF991B1B)
                        )
                    }
                }

                Button(
                    onClick = onOpenQrScanner,
                    modifier = Modifier.fillMaxWidth().height(50.dp),
                    shape = RoundedCornerShape(14.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = JarvisBluePrimary)
                ) {
                    Icon(Icons.Rounded.QrCodeScanner, contentDescription = null)
                    Spacer(modifier = Modifier.width(8.dp))
                    Text("Scan QR Code", fontWeight = FontWeight.SemiBold, fontSize = 15.sp)
                }

                OutlinedTextField(
                    value = serverUrlDraft,
                    onValueChange = { serverUrlDraft = it },
                    label = { Text("Server URL") },
                    placeholder = { Text("http://192.168.1.42:8000") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(12.dp)
                )

                OutlinedTextField(
                    value = tokenDraft,
                    onValueChange = { tokenDraft = it },
                    label = { Text("Token (JARVIS_AUTH_TOKEN)") },
                    singleLine = true,
                    visualTransformation = if (revealToken) VisualTransformation.None else PasswordVisualTransformation(),
                    trailingIcon = {
                        IconButton(onClick = { revealToken = !revealToken }) {
                            Icon(
                                if (revealToken) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
                                contentDescription = "Toggle token visibility"
                            )
                        }
                    },
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(12.dp)
                )

                Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth()) {
                    Button(
                        onClick = {
                            onSaveConfig(serverUrlDraft, tokenDraft, deviceIdDraft, macDraft)
                            onUpdateLiveModel(liveModelDraft)
                            onConnect()
                        },
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(12.dp)
                    ) {
                        Text("Save & Connect")
                    }
                    OutlinedButton(
                        onClick = {
                            onSaveConfig(serverUrlDraft, tokenDraft, deviceIdDraft, macDraft)
                            onTestConnection(serverUrlDraft, tokenDraft)
                        },
                        enabled = !state.isTestingConnection,
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(12.dp)
                    ) {
                        if (state.isTestingConnection) {
                            CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                        } else {
                            Text("Test Connection")
                        }
                    }
                }

                if (isConnected) {
                    OutlinedButton(
                        onClick = onDisconnect,
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(12.dp)
                    ) {
                        Text("Disconnect")
                    }
                }

                state.connectionTestStatus?.let { msg ->
                    Text(
                        text = msg,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Medium,
                        color = if (state.connectionTestOk == true) JarvisSuccess else JarvisDanger
                    )
                }

                Text(
                    text = "Service: ${state.connectionState.statusText}",
                    fontSize = 11.sp,
                    color = JarvisTextMuted
                )
            }
        }

        // Essential Android permissions
        Card(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(16.dp),
            colors = CardDefaults.cardColors(containerColor = Color.White)
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("Permissions", fontWeight = FontWeight.Bold, fontSize = 14.sp, color = JarvisTextDark)
                Spacer(modifier = Modifier.height(6.dp))

                SettingToggleRow(
                    title = "Accessibility Service",
                    subtitle = if (state.accessibilityEnabled) "Enabled for approved screen actions" else "Tap to enable in Android Settings",
                    checked = state.accessibilityEnabled,
                    onCheckedChange = { onOpenAccessibility() }
                )
                HorizontalDivider(color = Color(0xFFE2E8F0))
                SettingToggleRow(
                    title = "Smart Notification Shield",
                    subtitle = if (state.notificationShieldEnabled) "Listening & filtering safely" else "Tap to enable notification access",
                    checked = state.notificationShieldEnabled,
                    onCheckedChange = { onOpenNotifications() }
                )
            }
        }

        // Collapsed Advanced / Experimental section at the bottom of Settings
        Card(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(16.dp),
            colors = CardDefaults.cardColors(containerColor = Color.White)
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { showAdvanced = !showAdvanced }
                        .padding(vertical = 4.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            "Advanced / Experimental",
                            fontWeight = FontWeight.Bold,
                            fontSize = 14.sp,
                            color = JarvisTextDark
                        )
                        Text(
                            "Offline Phone Brain (.litertlm), Safe Offline Intents, Glasses HUD Simulator",
                            fontSize = 11.sp,
                            color = JarvisTextMuted
                        )
                    }
                    Icon(
                        imageVector = if (showAdvanced) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                        contentDescription = if (showAdvanced) "Collapse" else "Expand",
                        tint = JarvisTextMuted
                    )
                }

                if (showAdvanced) {
                    HorizontalDivider(color = Color(0xFFE2E8F0))

                    OutlinedTextField(
                        value = deviceIdDraft,
                        onValueChange = { deviceIdDraft = it },
                        label = { Text("Phone Device ID") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(12.dp)
                    )

                    OutlinedTextField(
                        value = macDraft,
                        onValueChange = { macDraft = it },
                        label = { Text("PC MAC Address (for Wake Laptop)") },
                        placeholder = { Text("AA:BB:CC:DD:EE:FF") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(12.dp)
                    )

                    OutlinedTextField(
                        value = liveModelDraft,
                        onValueChange = { liveModelDraft = it },
                        label = { Text("Gemini Live Coach Model") },
                        placeholder = { Text("gemini-live-1") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(12.dp)
                    )

                    SettingToggleRow(
                        title = "Offline Phone Brain Mode",
                        subtitle = if (state.activeModelPath != null) {
                            "Prefer local .litertlm model when away from Wi-Fi"
                        } else {
                            "Off by default — no .litertlm model loaded"
                        },
                        checked = state.offlineBrainPreferred,
                        onCheckedChange = onToggleOfflineBrain
                    )

                    OfflineBrainPanel(
                        hybridState = state.hybridState,
                        engineState = state.engineState,
                        activeModelPath = state.activeModelPath,
                        activeBackend = state.activeBackend,
                        lastError = state.localUiError,
                        replyText = state.lastAssistantReply,
                        isStreaming = state.isSendingPrompt,
                        onLoadModel = onLoadLocalModel,
                        onRefreshMode = onRefreshHybridMode,
                        onSyncNotes = onSyncNotes,
                        onSendPrompt = onSendPrompt,
                        onCancelReply = onCancelReply,
                        onQuickAction = onSendPrompt
                    )

                    OutlinedButton(
                        onClick = onOpenHudSimulator,
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(12.dp)
                    ) {
                        Text("Open Glasses HUD Simulator", fontSize = 13.sp)
                    }
                }
            }
        }
    }
}

@Composable
private fun SettingToggleRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable { onCheckedChange(!checked) }
            .padding(vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
            Text(title, fontWeight = FontWeight.SemiBold, fontSize = 14.sp, color = JarvisTextDark)
            Text(subtitle, fontSize = 11.sp, color = JarvisTextMuted)
        }
        Switch(
            checked = checked,
            onCheckedChange = onCheckedChange,
            colors = SwitchDefaults.colors(
                checkedThumbColor = Color.White,
                checkedTrackColor = JarvisBluePrimary
            )
        )
    }
}
