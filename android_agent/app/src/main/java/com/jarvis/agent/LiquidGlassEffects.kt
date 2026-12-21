package com.jarvis.agent

import android.app.Activity
import android.app.WallpaperManager
import android.content.Context
import android.content.ContextWrapper
import android.graphics.RenderEffect
import android.graphics.RuntimeShader
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Build
import android.provider.Settings
import android.view.WindowManager
import androidx.annotation.RequiresApi
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import kotlinx.coroutines.launch
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.asComposeRenderEffect
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.unit.dp
import androidx.core.graphics.ColorUtils
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import java.util.function.Consumer
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin

/**
 * Pure native iOS 26 Liquid Glass & dynamic wallpaper color stack for JARVIS Android.
 * ZERO hardcoded blue/cyan/navy accent hex codes. Zero third-party libraries added.
 */
enum class ColorMode(val key: String, val label: String) {
    WALLPAPER("wallpaper", "Wallpaper"),
    PURE_GLASS("pure_glass", "Pure Glass");

    companion object {
        fun fromKey(raw: String?): ColorMode =
            entries.firstOrNull { it.key.equals(raw?.trim(), ignoreCase = true) } ?: WALLPAPER
    }
}

enum class GlassStyle(val key: String, val label: String) {
    CLEAR("clear", "Clear"),
    BALANCED("balanced", "Balanced"),
    FROSTED("frosted", "Frosted");

    companion object {
        fun fromKey(raw: String?): GlassStyle =
            entries.firstOrNull { it.key.equals(raw?.trim(), ignoreCase = true) } ?: BALANCED
    }
}

/**
 * Harmonized 5-role layered color stack derived from the phone wallpaper
 * (or the refined pearl-opal iridescent stack in Pure Glass mode).
 */
data class JarvisColorStack(
    val source: String,
    val primary: Color,
    val secondary: Color,
    val tertiary: Color,
    val rimWarm: Color,
    val rimCool: Color,
    val deepBase: Color,
    val surfaceTint: Color,
    val textPrimary: Color,
    val textMuted: Color,
    val stateOnline: Color,
    val stateThinking: Color,
    val stateWarn: Color
)

/** Refined pearl-opal iridescent stack (zero hardcoded blue/cyan/navy). */
val PearlOpalColorStack = JarvisColorStack(
    source = "pearl_opal",
    primary = Color(0xFFE6DDD4),       // Warm silver-champagne pearl
    secondary = Color(0xFFD9C4C8),     // Whisper blush-pearl
    tertiary = Color(0xFFF5EFE6),      // Luminous ivory-gold sheen
    rimWarm = Color(0xFFFFF9F0),       // Bright warm pearl top-left rim
    rimCool = Color(0xFFCFC8D8),       // Mist-lavender bottom-right dispersion
    deepBase = Color(0xFF17151A),      // Muted plum-graphite base
    surfaceTint = Color(0x3818151C),
    textPrimary = Color(0xFFFAF7F4),
    textMuted = Color(0xFFC4BCC4),
    stateOnline = Color(0xFF9BE2B6),
    stateThinking = Color(0xFFE8CFA4),
    stateWarn = Color(0xFFE5989B)
)

private fun hueDistDeg(h1: Float, h2: Float): Float {
    val d = abs(h1 - h2) % 360f
    return minOf(d, 360f - d)
}

private fun hslToColor(h: Float, s: Float, l: Float): Color {
    val normH = ((h % 360f) + 360f) % 360f
    val arr = floatArrayOf(normH, s.coerceIn(0f, 1f), l.coerceIn(0f, 1f))
    return Color(ColorUtils.HSLToColor(arr))
}

/**
 * Smart Diversity Rule: guarantee Primary, Secondary, and Tertiary are genuinely distinct hues
 * (shifting Secondary ~58° and Tertiary ~130° if the wallpaper is nearly monochromatic).
 */
private fun buildDiverseColorStack(
    rawPrimary: Color,
    rawSecondary: Color?,
    rawTertiary: Color?,
    source: String
): JarvisColorStack {
    val pHsl = FloatArray(3)
    ColorUtils.colorToHSL(rawPrimary.toArgb(), pHsl)
    val ph = pHsl[0]
    val ps = pHsl[1].coerceIn(0.28f, 0.76f)
    val pl = pHsl[2].coerceIn(0.54f, 0.74f)

    val sHsl = FloatArray(3)
    val hasDistinctSec = rawSecondary != null && run {
        ColorUtils.colorToHSL(rawSecondary.toArgb(), sHsl)
        hueDistDeg(ph, sHsl[0]) >= 32f && sHsl[1] >= 0.14f
    }
    val sh = if (hasDistinctSec) sHsl[0] else (ph + 58f) % 360f
    val ss = if (hasDistinctSec) sHsl[1].coerceIn(0.26f, 0.70f) else (ps * 0.9f).coerceIn(0.26f, 0.66f)
    val sl = if (hasDistinctSec) sHsl[2].coerceIn(0.50f, 0.74f) else (pl - 0.04f).coerceIn(0.50f, 0.72f)

    val tHsl = FloatArray(3)
    val hasDistinctTert = rawTertiary != null && run {
        ColorUtils.colorToHSL(rawTertiary.toArgb(), tHsl)
        hueDistDeg(ph, tHsl[0]) >= 28f && hueDistDeg(sh, tHsl[0]) >= 28f && tHsl[1] >= 0.12f
    }
    val th = if (hasDistinctTert) tHsl[0] else (ph + 130f) % 360f
    val ts = if (hasDistinctTert) tHsl[1].coerceIn(0.24f, 0.62f) else (ps * 0.78f).coerceIn(0.24f, 0.60f)
    val tl = if (hasDistinctTert) tHsl[2].coerceIn(0.68f, 0.84f) else 0.78f

    val dh = (ph + 180f) % 360f
    val deepBase = hslToColor(dh, minOf(0.24f, ps * 0.38f), 0.085f)

    return JarvisColorStack(
        source = source,
        primary = hslToColor(ph, ps, pl),
        secondary = hslToColor(sh, ss, sl),
        tertiary = hslToColor(th, ts, tl),
        rimWarm = hslToColor((th + 14f) % 360f, 0.28f, 0.93f),
        rimCool = hslToColor((sh - 18f) % 360f, 0.30f, 0.80f),
        deepBase = deepBase,
        surfaceTint = deepBase.copy(alpha = 0.26f),
        textPrimary = Color(0xFFFAF7F5),
        textMuted = hslToColor(sh, 0.16f, 0.76f),
        stateOnline = hslToColor(140f, 0.52f, 0.68f),
        stateThinking = hslToColor(th, minOf(0.55f, ts), 0.76f),
        stateWarn = hslToColor(352f, 0.58f, 0.72f)
    )
}

/**
 * Permission-free dynamic wallpaper palette extraction:
 * - Android 12+ (API 31+): Material You dynamicDarkColorScheme(context)
 * - Android 8.1-11 (API 27-30): WallpaperManager.getWallpaperColors(FLAG_SYSTEM)
 * - Fallback / Pure Glass: PearlOpalColorStack
 */
@Composable
fun rememberJarvisColorStack(colorMode: ColorMode): JarvisColorStack {
    val context = LocalContext.current
    if (colorMode == ColorMode.PURE_GLASS) return PearlOpalColorStack

    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
        val scheme = dynamicDarkColorScheme(context)
        return remember(scheme) {
            buildDiverseColorStack(
                rawPrimary = scheme.primary,
                rawSecondary = scheme.secondary,
                rawTertiary = scheme.tertiary,
                source = "material_you_api31"
            )
        }
    }

    return remember(context) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            try {
                val wm = WallpaperManager.getInstance(context)
                val colors = wm.getWallpaperColors(WallpaperManager.FLAG_SYSTEM)
                if (colors != null) {
                    return@remember buildDiverseColorStack(
                        rawPrimary = Color(colors.primaryColor.toArgb()),
                        rawSecondary = colors.secondaryColor?.let { Color(it.toArgb()) },
                        rawTertiary = colors.tertiaryColor?.let { Color(it.toArgb()) },
                        source = "wallpaper_colors_api27"
                    )
                }
            } catch (_: Throwable) {
                // Safe fallback below
            }
        }
        PearlOpalColorStack
    }
}

data class GlassVisualSpec(
    val tintAlpha: Float,
    val strongTintAlpha: Float,
    val windowBlurPx: Int,
    val topRimAlpha: Float,
    val bottomRimAlpha: Float,
    val refractionStrength: Float
)

fun glassSpecFor(style: GlassStyle): GlassVisualSpec = when (style) {
    GlassStyle.CLEAR -> GlassVisualSpec(
        tintAlpha = 0.16f,
        strongTintAlpha = 0.24f,
        windowBlurPx = 32,
        topRimAlpha = 0.56f,
        bottomRimAlpha = 0.24f,
        refractionStrength = 1.0f
    )
    GlassStyle.BALANCED -> GlassVisualSpec(
        tintAlpha = 0.26f,
        strongTintAlpha = 0.38f,
        windowBlurPx = 56,
        topRimAlpha = 0.44f,
        bottomRimAlpha = 0.18f,
        refractionStrength = 0.7f
    )
    GlassStyle.FROSTED -> GlassVisualSpec(
        tintAlpha = 0.62f,
        strongTintAlpha = 0.76f,
        windowBlurPx = 92,
        topRimAlpha = 0.32f,
        bottomRimAlpha = 0.20f,
        refractionStrength = 0.35f
    )
}

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

/**
 * Applies real Android 12+ OS cross-window wallpaper blur-behind and listens for
 * OEM/system blur-enabled changes so glass adapts automatically without black boxes.
 */
@Composable
fun rememberCrossWindowBlurAndApply(glassStyle: GlassStyle): Boolean {
    val context = LocalContext.current
    val spec = glassSpecFor(glassStyle)
    val blurEnabled = remember { mutableStateOf(false) }

    DisposableEffect(context, spec.windowBlurPx) {
        val activity = context.findActivity()
        val window = activity?.window
        if (window != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            val wm = activity.getSystemService(Context.WINDOW_SERVICE) as? WindowManager
            val listener = Consumer<Boolean> { enabled ->
                blurEnabled.value = enabled
                try {
                    if (enabled) {
                        val params = window.attributes
                        params.flags = params.flags or WindowManager.LayoutParams.FLAG_BLUR_BEHIND
                        params.blurBehindRadius = spec.windowBlurPx
                        window.attributes = params
                        window.setBackgroundBlurRadius(spec.windowBlurPx)
                    } else {
                        val params = window.attributes
                        params.blurBehindRadius = 0
                        window.attributes = params
                        window.setBackgroundBlurRadius(0)
                    }
                } catch (_: Throwable) {
                    // Safe OEM fallback
                }
            }
            try {
                val initial = wm?.isCrossWindowBlurEnabled ?: false
                listener.accept(initial)
                wm?.addCrossWindowBlurEnabledListener(listener)
            } catch (_: Throwable) {
                blurEnabled.value = false
            }
            onDispose {
                try {
                    wm?.removeCrossWindowBlurEnabledListener(listener)
                } catch (_: Throwable) { }
            }
        } else {
            blurEnabled.value = false
            onDispose { }
        }
    }
    return blurEnabled.value
}

@Composable
fun rememberAnimationsEnabled(): Boolean {
    val context = LocalContext.current
    return remember(context) {
        try {
            Settings.Global.getFloat(
                context.contentResolver,
                Settings.Global.ANIMATOR_DURATION_SCALE,
                1f
            ) > 0f
        } catch (_: Exception) {
            true
        }
    }
}

class TiltController(
    val state: State<Offset>,
    val recenter: () -> Unit
)

/**
 * Smoothed device gyroscope / orientation head-tracking with auto-calibration of neutral
 * resting posture, double-tap re-center, lifecycle pause/resume safety, and zero crash
 * when sensors are missing.
 */
@Composable
fun rememberDeviceTiltController(enabled: Boolean): TiltController {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val tiltState = remember { mutableStateOf(Offset.Zero) }
    val neutralRef = remember { mutableStateOf<Offset?>(null) }
    val lastRawRef = remember { mutableStateOf(Offset.Zero) }

    DisposableEffect(context, lifecycleOwner, enabled) {
        if (!enabled) {
            tiltState.value = Offset.Zero
            return@DisposableEffect onDispose { }
        }
        val sensorManager = context.getSystemService(Context.SENSOR_SERVICE) as? SensorManager
        val rotationSensor = sensorManager?.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR)
        val accelSensor = sensorManager?.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        val activeSensor = rotationSensor ?: accelSensor
        if (sensorManager == null || activeSensor == null) {
            tiltState.value = Offset.Zero
            return@DisposableEffect onDispose { }
        }

        val rotMatrix = FloatArray(9)
        val orient = FloatArray(3)
        var smoothX = 0f
        var smoothY = 0f
        val alpha = 0.14f
        var registered = false

        val listener = object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent) {
                val rawX: Float
                val rawY: Float
                if (event.sensor.type == Sensor.TYPE_ROTATION_VECTOR) {
                    try {
                        SensorManager.getRotationMatrixFromVector(rotMatrix, event.values)
                        SensorManager.getOrientation(rotMatrix, orient)
                        rawY = (orient[1] / 0.55f).coerceIn(-1.4f, 1.4f)
                        rawX = (orient[2] / 0.55f).coerceIn(-1.4f, 1.4f)
                    } catch (_: Exception) {
                        return
                    }
                } else {
                    rawX = (-event.values[0] / 6.5f).coerceIn(-1.4f, 1.4f)
                    rawY = (event.values[1] / 6.5f).coerceIn(-1.4f, 1.4f)
                }
                lastRawRef.value = Offset(rawX, rawY)
                if (neutralRef.value == null) {
                    neutralRef.value = Offset(rawX, rawY)
                }
                val base = neutralRef.value ?: Offset.Zero
                val relX = (rawX - base.x).coerceIn(-1f, 1f)
                val relY = (rawY - base.y).coerceIn(-1f, 1f)
                val dzX = if (abs(relX) < 0.035f) 0f else relX
                val dzY = if (abs(relY) < 0.035f) 0f else relY
                smoothX += (dzX - smoothX) * alpha
                smoothY += (dzY - smoothY) * alpha
                tiltState.value = Offset(smoothX, smoothY)
            }

            override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
        }

        fun register() {
            if (!registered) {
                neutralRef.value = null
                try {
                    sensorManager.registerListener(listener, activeSensor, SensorManager.SENSOR_DELAY_GAME)
                    registered = true
                } catch (_: Exception) {
                    tiltState.value = Offset.Zero
                }
            }
        }

        fun unregister() {
            if (registered) {
                try {
                    sensorManager.unregisterListener(listener)
                } catch (_: Exception) { }
                registered = false
            }
            tiltState.value = Offset.Zero
        }

        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_RESUME -> register()
                Lifecycle.Event.ON_PAUSE -> unregister()
                else -> Unit
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        if (lifecycleOwner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) {
            register()
        }

        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
            unregister()
        }
    }

    return remember(tiltState) {
        TiltController(
            state = tiltState,
            recenter = { neutralRef.value = lastRawRef.value }
        )
    }
}

/** Multi-stop prismatic edge rim highlight AGSL shader (Android 13+). */
private const val LIQUID_RIM_AGSL = """
    uniform shader inputShader;
    uniform float2 size;
    uniform float strength;
    uniform float3 rimWarm;
    uniform float3 rimCool;
    half4 main(float2 coord) {
        float2 uv = coord / max(size, float2(1.0));
        float edge = min(min(uv.x, 1.0 - uv.x), min(uv.y, 1.0 - uv.y));
        float rim = smoothstep(0.18, 0.0, edge) * strength;
        float2 shift = (uv - float2(0.5)) * rim * 3.0;
        half4 col = inputShader.eval(coord + shift);
        float blendT = clamp((uv.x + uv.y) * 0.5, 0.0, 1.0);
        float3 tint = mix(rimWarm, rimCool, blendT);
        col.rgb += half3(tint) * half(rim * 0.24);
        return col;
    }
"""

@RequiresApi(Build.VERSION_CODES.TIRAMISU)
private fun createPrismaticRimEffect(
    widthPx: Float,
    heightPx: Float,
    strength: Float,
    rimWarm: Color,
    rimCool: Color
): RenderEffect? {
    return try {
        val shader = RuntimeShader(LIQUID_RIM_AGSL)
        shader.setFloatUniform("size", widthPx.coerceAtLeast(1f), heightPx.coerceAtLeast(1f))
        shader.setFloatUniform("strength", strength)
        shader.setFloatUniform("rimWarm", rimWarm.red, rimWarm.green, rimWarm.blue)
        shader.setFloatUniform("rimCool", rimCool.red, rimCool.green, rimCool.blue)
        RenderEffect.createRuntimeShaderEffect(shader, "inputShader")
    } catch (_: Throwable) {
        null
    }
}

/**
 * Multi-color stacked iOS 26 Liquid Glass surface modifier (ZERO hardcoded blue).
 * Adapts opacity automatically if OS cross-window blur is disabled on the device.
 */
fun Modifier.liquidGlassSurface(
    shape: Shape,
    style: GlassStyle,
    colorStack: JarvisColorStack,
    crossWindowBlurEnabled: Boolean = true,
    strong: Boolean = false,
    accentBorder: Color? = null,
    enableRefraction: Boolean = false
): Modifier = composed {
    val spec = glassSpecFor(style)
    val baseAlpha = when {
        !crossWindowBlurEnabled -> (if (strong) spec.strongTintAlpha else spec.tintAlpha) + 0.22f
        strong -> spec.strongTintAlpha
        else -> spec.tintAlpha
    }.coerceIn(0.14f, 0.88f)

    val baseColor = colorStack.deepBase.copy(alpha = baseAlpha)
    val borderBrush = if (accentBorder != null) {
        Brush.linearGradient(
            listOf(
                colorStack.rimWarm.copy(alpha = 0.56f),
                accentBorder.copy(alpha = 0.72f),
                colorStack.tertiary.copy(alpha = 0.36f)
            )
        )
    } else {
        Brush.linearGradient(
            listOf(
                colorStack.rimWarm.copy(alpha = spec.topRimAlpha),
                colorStack.primary.copy(alpha = 0.36f),
                colorStack.secondary.copy(alpha = 0.34f),
                colorStack.tertiary.copy(alpha = 0.32f),
                colorStack.rimCool.copy(alpha = spec.bottomRimAlpha + 0.20f)
            )
        )
    }

    val rimLayer = if (enableRefraction && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        Modifier.graphicsLayer {
            val eff = createPrismaticRimEffect(
                widthPx = size.width,
                heightPx = size.height,
                strength = spec.refractionStrength,
                rimWarm = colorStack.rimWarm,
                rimCool = colorStack.rimCool
            )
            if (eff != null) {
                renderEffect = eff.asComposeRenderEffect()
            }
        }
    } else {
        Modifier
    }

    this
        .clip(shape)
        .background(baseColor, shape)
        .border(width = 1.dp, brush = borderBrush, shape = shape)
        .then(rimLayer)
}

/** Draw-phase only spring press feedback ("liquid drop" feel) — delegates to liquidPress. */
fun Modifier.springPress(
    interactionSource: MutableInteractionSource,
    enabled: Boolean = true,
    withHaptic: Boolean = false
): Modifier = liquidPress(
    interactionSource = interactionSource,
    enabled = enabled,
    withHaptic = withHaptic
)

/** Draw-phase only subtle 3D parallax tilt driven by smoothed device gyroscope state. */
fun Modifier.tilt3DParallax(
    tiltState: State<Offset>,
    enabled: Boolean,
    maxDeg: Float = 5.5f
): Modifier = composed {
    val density = LocalDensity.current.density
    this.graphicsLayer {
        if (enabled) {
            val t = tiltState.value
            rotationX = (-t.y * maxDeg).coerceIn(-maxDeg, maxDeg)
            rotationY = (t.x * maxDeg).coerceIn(-maxDeg, maxDeg)
            cameraDistance = 12f * density
        } else {
            rotationX = 0f
            rotationY = 0f
        }
    }
}

/**
 * Stacked multi-color ambient glow backdrop (Primary + Secondary + Tertiary + RimCool)
 * softly drifting with reverse parallax depth behind the Liquid Glass surfaces.
 */
@Composable
fun AmbientGlowBackdrop(
    colorStack: JarvisColorStack,
    tiltState: State<Offset>,
    effects3dEnabled: Boolean,
    animationsEnabled: Boolean
) {
    val driftPhase by if (animationsEnabled && effects3dEnabled) {
        val inf = rememberInfiniteTransition(label = "ambientDrift")
        inf.animateFloat(
            initialValue = 0f,
            targetValue = (2.0 * PI).toFloat(),
            animationSpec = infiniteRepeatable(tween(26000, easing = LinearEasing), RepeatMode.Restart),
            label = "driftPhase"
        )
    } else {
        remember { mutableStateOf(0f) }
    }

    Canvas(modifier = Modifier.fillMaxSize()) {
        val tilt = if (effects3dEnabled) tiltState.value else Offset.Zero
        val w = size.width
        val h = size.height

        val c1 = Offset(w * 0.22f + sin(driftPhase) * 38f - tilt.x * 36f, h * 0.18f + cos(driftPhase * 0.8f) * 30f - tilt.y * 28f)
        drawCircle(
            brush = Brush.radialGradient(listOf(colorStack.primary.copy(alpha = 0.26f), Color.Transparent), c1, w * 0.65f),
            radius = w * 0.65f,
            center = c1
        )
        val c2 = Offset(w * 0.80f + cos(driftPhase * 0.9f) * 44f - tilt.x * 24f, h * 0.78f + sin(driftPhase * 0.7f) * 34f - tilt.y * 22f)
        drawCircle(
            brush = Brush.radialGradient(listOf(colorStack.secondary.copy(alpha = 0.24f), Color.Transparent), c2, w * 0.72f),
            radius = w * 0.72f,
            center = c2
        )
        val c3 = Offset(w * 0.54f + sin(driftPhase * 1.3f) * 26f - tilt.x * 42f, h * 0.44f + cos(driftPhase * 1.1f) * 22f - tilt.y * 34f)
        drawCircle(
            brush = Brush.radialGradient(listOf(colorStack.tertiary.copy(alpha = 0.16f), Color.Transparent), c3, w * 0.50f),
            radius = w * 0.50f,
            center = c3
        )
    }
}


// ==========================================================================
// Guaranteed Quick-Tap "Liquid Squish & Bounce" + Diagonal Gloss Sheen Sweep
// ==========================================================================

/**
 * Reusable quick-tap liquid physics modifier driven by persistent Animatables.
 * Unlike collectIsPressedAsState() alone, even a 50ms tap visibly squishes down (~0.91f),
 * rebounds elastically past 1.0f (spring damping 0.55 / stiffness 380f), sweeps a diagonal
 * multi-tone gloss streak across the pill, and triggers a crisp subtle haptic tap.
 * Reads all animated values strictly inside draw-phase graphicsLayer / drawWithContent.
 */
fun Modifier.liquidPress(
    interactionSource: MutableInteractionSource,
    shape: Shape = androidx.compose.foundation.shape.RoundedCornerShape(999.dp),
    colorStack: JarvisColorStack = PearlOpalColorStack,
    enabled: Boolean = true,
    withHaptic: Boolean = true,
    minScale: Float = 0.91f
): Modifier = composed {
    val animationsOn = rememberAnimationsEnabled()
    val haptic = LocalHapticFeedback.current
    val scaleAnim = remember { androidx.compose.animation.core.Animatable(1f) }
    val dropYAnim = remember { androidx.compose.animation.core.Animatable(0f) }
    val sheenAnim = remember { androidx.compose.animation.core.Animatable(1.5f) }
    val flashAnim = remember { androidx.compose.animation.core.Animatable(0f) }

    androidx.compose.runtime.LaunchedEffect(interactionSource, enabled, animationsOn) {
        interactionSource.interactions.collect { interaction ->
            if (!enabled || !animationsOn) return@collect
            when (interaction) {
                is androidx.compose.foundation.interaction.PressInteraction.Press -> {
                    if (withHaptic) {
                        try {
                            haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        } catch (_: Exception) { }
                    }
                    launch {
                        scaleAnim.animateTo(minScale, tween(65, easing = androidx.compose.animation.core.FastOutSlowInEasing))
                    }
                    launch {
                        dropYAnim.animateTo(3.5f, tween(65))
                    }
                    launch {
                        flashAnim.snapTo(0.32f)
                        flashAnim.animateTo(0f, tween(340))
                    }
                    launch {
                        sheenAnim.snapTo(-0.5f)
                        sheenAnim.animateTo(1.5f, tween(420, easing = androidx.compose.animation.core.FastOutSlowInEasing))
                    }
                }
                is androidx.compose.foundation.interaction.PressInteraction.Release,
                is androidx.compose.foundation.interaction.PressInteraction.Cancel -> {
                    // Wait slightly so even ultra-fast taps show the squish before bouncing back
                    launch {
                        if (scaleAnim.value > minScale + 0.03f) {
                            scaleAnim.animateTo(minScale, tween(45))
                        }
                        scaleAnim.animateTo(
                            1f,
                            spring(
                                dampingRatio = Spring.DampingRatioMediumBouncy,
                                stiffness = 380f
                            )
                        )
                    }
                    launch {
                        dropYAnim.animateTo(0f, spring(dampingRatio = 0.58f, stiffness = 380f))
                    }
                }
            }
        }
    }

    val sheenWarm = colorStack.rimWarm
    val sheenTert = colorStack.tertiary

    this
        .graphicsLayer {
            scaleX = scaleAnim.value
            scaleY = scaleAnim.value
            translationY = dropYAnim.value
        }
        .clip(shape)
        .drawWithContent {
            drawContent()
            val p = sheenAnim.value
            if (p in -0.45f..1.45f) {
                val xCenter = size.width * p
                val band = (size.width * 0.34f).coerceAtLeast(36f)
                drawRect(
                    brush = Brush.linearGradient(
                        colors = listOf(
                            Color.Transparent,
                            sheenWarm.copy(alpha = 0.30f),
                            sheenTert.copy(alpha = 0.22f),
                            Color.Transparent
                        ),
                        start = Offset(xCenter - band, 0f),
                        end = Offset(xCenter + band, size.height)
                    )
                )
            }
            val f = flashAnim.value
            if (f > 0.01f) {
                drawRect(color = sheenWarm.copy(alpha = f * 0.36f))
            }
        }
}

/**
 * Cleanly requests the highest supported display refresh rate (e.g. 90Hz/120Hz)
 * at the current screen resolution without breaking portrait lock or translucency.
 */
@Composable
fun EnableHighRefreshRate() {
    val context = LocalContext.current
    DisposableEffect(context) {
        try {
            val activity = context.findActivity()
            val window = activity?.window
            if (window != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                val display = activity.display
                val current = display?.mode
                if (display != null && current != null) {
                    val best = display.supportedModes
                        .filter { it.physicalWidth == current.physicalWidth && it.physicalHeight == current.physicalHeight }
                        .maxByOrNull { it.refreshRate }
                    if (best != null && best.refreshRate > current.refreshRate + 1f) {
                        val params = window.attributes
                        params.preferredDisplayModeId = best.modeId
                        window.attributes = params
                    }
                }
            }
        } catch (_: Throwable) {
            // Safe fallback to device default refresh rate
        }
        onDispose { }
    }
}
