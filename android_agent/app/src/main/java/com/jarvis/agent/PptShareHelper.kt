package com.jarvis.agent

import android.content.ClipData
import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.FileOutputStream
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

const val PPTX_MIME_TYPE =
    "application/vnd.openxmlformats-officedocument.presentationml.presentation"

private val SAFE_PPT_FILENAME = Regex("^[a-z0-9-]+-[a-f0-9]{8}\\.pptx$")

data class PptShareCardState(
    val filename: String,
    val title: String,
    val slideCount: Int? = null,
    val recipientHint: String? = null,
    val isDownloading: Boolean = false,
    val localFile: File? = null,
    val error: String? = null
)

object PptShareHelper {

    private val httpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(30, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)
            .build()
    }

    /**
     * Format a human-readable deck title from a safe filename like
     * `cybersecurity-basics-a1b2c3d4.pptx` -> `Cybersecurity Basics`.
     */
    fun displayTitleFromFilename(filename: String): String {
        val base = filename
            .removeSuffix(".pptx")
            .replace(Regex("-[a-f0-9]{8}$"), "")
            .replace('-', ' ')
            .trim()
        if (base.isBlank()) return "Presentation"
        return base.split(Regex("\\s+")).joinToString(" ") { word ->
            word.replaceFirstChar { ch -> if (ch.isLowerCase()) ch.titlecase() else ch.toString() }
        }
    }

    fun isSafeFilename(filename: String): Boolean {
        val name = filename.trim()
        if (name.isBlank() || name.contains('/') || name.contains('\\') || name.contains("..")) {
            return false
        }
        return SAFE_PPT_FILENAME.matches(name)
    }

    /**
     * Download `/files/ppt/{filename}` from the configured Jarvis server URL (Tailscale or LAN)
     * into `cacheDir/shared_decks/{filename}` on [Dispatchers.IO].
     */
    suspend fun downloadPptFromJarvis(
        context: Context,
        rawServerUrl: String,
        authToken: String,
        filename: String
    ): Result<File> = withContext(Dispatchers.IO) {
        val safeName = filename.trim()
        if (!isSafeFilename(safeName)) {
            return@withContext Result.failure(IllegalArgumentException("Invalid presentation filename."))
        }
        val base = JarvisEndpoints.normalizeHttpBase(rawServerUrl)
            ?: return@withContext Result.failure(IllegalArgumentException("Jarvis server URL is not configured."))

        val encodedName = URLEncoder.encode(safeName, "UTF-8").replace("+", "%20")
        val url = "$base/files/ppt/$encodedName"
        val reqBuilder = Request.Builder().url(url).get()
        if (authToken.isNotBlank()) {
            reqBuilder.header("Authorization", "Bearer ${authToken.trim()}")
        }

        try {
            httpClient.newCall(reqBuilder.build()).execute().use { response ->
                if (!response.isSuccessful) {
                    return@withContext Result.failure(
                        IllegalStateException("Download failed (HTTP ${response.code}). Check Tailscale connection.")
                    )
                }
                val body = response.body
                    ?: return@withContext Result.failure(IllegalStateException("Empty response body from Jarvis."))

                val decksDir = File(context.cacheDir, "shared_decks").apply { mkdirs() }
                val outFile = File(decksDir, safeName)
                body.byteStream().use { input ->
                    FileOutputStream(outFile).use { output ->
                        input.copyTo(output)
                    }
                }
                Result.success(outFile)
            }
        } catch (exc: Exception) {
            Result.failure(exc)
        }
    }

    /**
     * Share a downloaded `.pptx` file directly to WhatsApp if installed,
     * otherwise fall back to the Android Share Sheet chooser.
     */
    fun sharePptToWhatsApp(context: Context, file: File): Result<Unit> {
        return try {
            val uri = FileProvider.getUriForFile(
                context,
                "${context.packageName}.fileprovider",
                file
            )

            val baseIntent = Intent(Intent.ACTION_SEND).apply {
                type = PPTX_MIME_TYPE
                putExtra(Intent.EXTRA_STREAM, uri)
                clipData = ClipData.newRawUri("Presentation", uri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }

            val waIntent = Intent(baseIntent).setPackage("com.whatsapp")
            val launchIntent = if (waIntent.resolveActivity(context.packageManager) != null) {
                waIntent
            } else {
                Intent.createChooser(baseIntent, "Share presentation")
            }
            launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(launchIntent)
            Result.success(Unit)
        } catch (exc: Exception) {
            Result.failure(exc)
        }
    }
}
