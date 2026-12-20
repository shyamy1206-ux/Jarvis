package com.jarvis.agent

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

/**
 * Jetpack Compose controls for Milestone 18 ("Show Jarvis"):
 *  - Snap & Ask camera button next to Push-to-Talk
 *  - Live Vision toggle (1 fps stream, Gemini Live mode) with bright red "CAMERA LIVE" indicator
 */
@Composable
fun ShowJarvisCameraRow(
    isLiveVisionOn: Boolean,
    onPushToTalk: () -> Unit,
    onShowJarvisSnap: () -> Unit,
    onToggleLiveVision: () -> Unit,
    modifier: Modifier = Modifier
) {
    Column(modifier = modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (isLiveVisionOn) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xFFDC2626), shape = RoundedCornerShape(8.dp))
                    .padding(horizontal = 12.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.Center
            ) {
                Text(
                    text = "CAMERA LIVE",
                    color = Color.White,
                    fontWeight = FontWeight.Bold
                )
            }
        }
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Button(onClick = onPushToTalk, modifier = Modifier.weight(1f)) {
                Text("Push to Talk")
            }
            Button(onClick = onShowJarvisSnap, modifier = Modifier.weight(1f)) {
                Text("Show Jarvis")
            }
        }
        Button(
            onClick = onToggleLiveVision,
            modifier = Modifier.fillMaxWidth(),
            colors = ButtonDefaults.buttonColors(
                containerColor = if (isLiveVisionOn) Color(0xFFDC2626) else Color(0xFF2563EB)
            )
        ) {
            Text(if (isLiveVisionOn) "Stop Live Vision" else "Start Live Vision (1 fps)")
        }
    }
}
