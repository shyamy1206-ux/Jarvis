package com.jarvis.agent

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/**
 * Jetpack Compose panel for Milestone 30 (On-device LiteRT-LM offline brain).
 *
 * Displays:
 * - Clear mode badge: `"Offline Phone Brain"` (amber) or `"Online — Laptop Brain"` (green)
 * - LiteRT-LM engine state, active model file & backend (GPU/CPU)
 * - Pending offline notes count with auto-sync status and manual sync button
 * - Prompt input with streaming reply output + Stop/Cancel button
 * - Safe offline quick-action buttons (open app, set alarm, silent, vibrate, save note)
 */
@Composable
fun OfflineBrainPanel(
    hybridState: HybridUiState,
    engineState: LocalBrainState,
    activeModelPath: String?,
    activeBackend: String?,
    lastError: String?,
    replyText: String,
    isStreaming: Boolean,
    onLoadModel: () -> Unit,
    onRefreshMode: () -> Unit,
    onSyncNotes: () -> Unit,
    onSendPrompt: (String) -> Unit,
    onCancelReply: () -> Unit,
    onQuickAction: (String) -> Unit,
    modifier: Modifier = Modifier
) {
    var promptText by remember { mutableStateOf("") }
    var noteInput by remember { mutableStateOf("") }

    val badgeBg = if (hybridState.isOnline) Color(0xFF14532D) else Color(0xFF78350F)
    val badgeDot = if (hybridState.isOnline) Color(0xFF4ADE80) else Color(0xFFFBBF24)
    val badgeFg = Color.White

    Card(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant)
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            // Header + Online / Offline Phone Brain badge
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = "Local AI Brain",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold
                )
                ModeBadge(
                    text = hybridState.badgeText,
                    backgroundColor = badgeBg,
                    dotColor = badgeDot,
                    textColor = badgeFg
                )
            }

            // Engine & model status line
            val modelDisplay = activeModelPath?.substringAfterLast('/')?.substringAfterLast('\\')
                ?: "No .litertlm model loaded"
            val backendSuffix = if (!activeBackend.isNullOrBlank()) " ($activeBackend)" else ""
            Text(
                text = "Engine: ${engineState.name} • $modelDisplay$backendSuffix",
                style = MaterialTheme.typography.bodySmall,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis
            )

            if (!lastError.isNullOrBlank()) {
                Text(
                    text = lastError,
                    color = Color(0xFFDC2626),
                    style = MaterialTheme.typography.bodySmall
                )
            }

            // Pending offline notes queue banner
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0x14000000), RoundedCornerShape(8.dp))
                    .padding(horizontal = 10.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = if (hybridState.pendingNotesCount == 0) {
                            "Offline Notes: All synced"
                        } else {
                            "Offline Notes Queued: ${hybridState.pendingNotesCount}"
                        },
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                    if (!hybridState.lastSyncSummary.isNullOrBlank()) {
                        Text(
                            text = hybridState.lastSyncSummary,
                            fontSize = 11.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                    }
                }
                if (hybridState.pendingNotesCount > 0) {
                    OutlinedButton(
                        onClick = onSyncNotes,
                        enabled = !hybridState.isSyncingNotes
                    ) {
                        Text(if (hybridState.isSyncingNotes) "Syncing…" else "Sync Now", fontSize = 12.sp)
                    }
                }
            }

            // Model & Connectivity Controls
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Button(
                    onClick = onLoadModel,
                    enabled = engineState != LocalBrainState.INITIALIZING,
                    modifier = Modifier.weight(1f)
                ) {
                    Text(
                        when (engineState) {
                            LocalBrainState.INITIALIZING -> "Loading…"
                            LocalBrainState.READY, LocalBrainState.STREAMING -> "Reload Model"
                            else -> "Load Model"
                        }
                    )
                }
                OutlinedButton(
                    onClick = onRefreshMode,
                    modifier = Modifier.weight(1f)
                ) {
                    Text("Check Connection")
                }
            }

            // Prompt input + Send / Cancel
            OutlinedTextField(
                value = promptText,
                onValueChange = { promptText = it },
                modifier = Modifier.fillMaxWidth(),
                label = { Text("Ask JARVIS (auto Online/Offline)") },
                placeholder = { Text("e.g., set alarm 7:30 am, or ask a question") },
                singleLine = false,
                maxLines = 3
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Button(
                    onClick = {
                        val submitted = promptText.trim()
                        if (submitted.isNotEmpty()) {
                            onSendPrompt(submitted)
                            promptText = ""
                        }
                    },
                    enabled = promptText.isNotBlank() && !isStreaming,
                    modifier = Modifier.weight(1f)
                ) {
                    Text(if (hybridState.isOnline) "Send (Online)" else "Send (Offline)")
                }
                if (isStreaming) {
                    Button(
                        onClick = onCancelReply,
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFDC2626))
                    ) {
                        Text("Stop")
                    }
                }
            }

            // Safe Offline Quick Intents
            Text(
                text = "Safe Offline Intents",
                style = MaterialTheme.typography.labelMedium,
                fontWeight = FontWeight.SemiBold
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                OutlinedButton(
                    onClick = { onQuickAction("open settings") },
                    modifier = Modifier.weight(1f)
                ) {
                    Text("Settings", fontSize = 11.sp, maxLines = 1)
                }
                OutlinedButton(
                    onClick = { onQuickAction("set alarm 7:00 am") },
                    modifier = Modifier.weight(1f)
                ) {
                    Text("7 AM Alarm", fontSize = 11.sp, maxLines = 1)
                }
                OutlinedButton(
                    onClick = { onQuickAction("vibrate") },
                    modifier = Modifier.weight(1f)
                ) {
                    Text("Vibrate", fontSize = 11.sp, maxLines = 1)
                }
                OutlinedButton(
                    onClick = { onQuickAction("silent") },
                    modifier = Modifier.weight(1f)
                ) {
                    Text("Silent", fontSize = 11.sp, maxLines = 1)
                }
            }

            // Quick offline note input (auto-syncs when reconnected)
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                OutlinedTextField(
                    value = noteInput,
                    onValueChange = { noteInput = it },
                    modifier = Modifier.weight(1f),
                    label = { Text("Quick Offline Note") },
                    singleLine = true
                )
                Button(
                    onClick = {
                        val note = noteInput.trim()
                        if (note.isNotEmpty()) {
                            onQuickAction("save note: $note")
                            noteInput = ""
                        }
                    },
                    enabled = noteInput.isNotBlank()
                ) {
                    Text("Save")
                }
            }

            // Reply display area
            if (replyText.isNotBlank()) {
                val sourceTag = hybridState.lastSource.ifBlank { hybridState.badgeText }
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .border(1.dp, Color(0x33000000), RoundedCornerShape(8.dp))
                        .background(MaterialTheme.colorScheme.surface, RoundedCornerShape(8.dp))
                        .padding(10.dp)
                ) {
                    Text(
                        text = sourceTag,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold,
                        color = if (hybridState.isOnline) Color(0xFF15803D) else Color(0xFFB45309)
                    )
                    Spacer(modifier = Modifier.height(4.dp))
                    Text(
                        text = replyText,
                        style = MaterialTheme.typography.bodyMedium
                    )
                }
            }
        }
    }
}

@Composable
fun ModeBadge(
    text: String,
    backgroundColor: Color,
    dotColor: Color,
    textColor: Color,
    modifier: Modifier = Modifier
) {
    Row(
        modifier = modifier
            .background(backgroundColor, RoundedCornerShape(50))
            .padding(horizontal = 10.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Box(
            modifier = Modifier
                .size(8.dp)
                .clip(CircleShape)
                .background(dotColor)
        )
        Spacer(modifier = Modifier.width(6.dp))
        Text(
            text = text,
            color = textColor,
            fontSize = 11.sp,
            fontWeight = FontWeight.Bold,
            maxLines = 1
        )
    }
}
