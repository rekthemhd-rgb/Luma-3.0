package com.jarvis.jarvisremote

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Immutable
data class HudColors(
    val background: Color,
    val panel: Color,
    val panelAlt: Color,
    val border: Color,
    val primary: Color,
    val secondary: Color,
    val accent: Color,
    val danger: Color,
    val success: Color,
    val textPrimary: Color,
    val textSecondary: Color,
)

@Immutable
data class HudSpacing(
    val xs: Dp,
    val sm: Dp,
    val md: Dp,
    val lg: Dp,
    val xl: Dp,
)

@Immutable
data class HudGlow(
    val soft: Color,
    val strong: Color,
)

private val DefaultHudColors = HudColors(
    background = Color(0xFF020406),
    panel = Color(0xFF0A1016),
    panelAlt = Color(0xFF0E1620),
    border = Color(0xFF1C2A35),
    primary = Color(0xFF2DE2FF),
    secondary = Color(0xFF8ABBD0),
    accent = Color(0xFFF5C056),
    danger = Color(0xFFFF6B6B),
    success = Color(0xFF50E3C2),
    textPrimary = Color(0xFFEAF6FF),
    textSecondary = Color(0xFF7FA3B9),
)

private val DefaultHudSpacing = HudSpacing(
    xs = 6.dp,
    sm = 10.dp,
    md = 16.dp,
    lg = 24.dp,
    xl = 32.dp,
)

private val DefaultHudGlow = HudGlow(
    soft = Color(0x662DE2FF),
    strong = Color(0x9936E9FF),
)

val LocalHudColors = staticCompositionLocalOf { DefaultHudColors }
val LocalHudSpacing = staticCompositionLocalOf { DefaultHudSpacing }
val LocalHudGlow = staticCompositionLocalOf { DefaultHudGlow }

val HudTypography = androidx.compose.material3.Typography(
    headlineSmall = TextStyle(
        fontFamily = FontFamily.Monospace,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = 2.sp,
        fontSize = 21.sp,
    ),
    titleMedium = TextStyle(
        fontFamily = FontFamily.Serif,
        fontWeight = FontWeight.Medium,
        letterSpacing = 0.8.sp,
        fontSize = 14.sp,
    ),
    bodyMedium = TextStyle(
        fontFamily = FontFamily.Serif,
        fontSize = 14.sp,
    ),
)

@Composable
fun HudTheme(content: @Composable () -> Unit) {
    val colors = DefaultHudColors
    MaterialTheme(
        colorScheme = androidx.compose.material3.darkColorScheme(
            primary = colors.primary,
            secondary = colors.secondary,
            tertiary = colors.accent,
            background = colors.background,
            surface = colors.panel,
            onBackground = colors.textPrimary,
            onSurface = colors.textPrimary,
            outline = colors.border,
        ),
        typography = HudTypography,
        content = {
            androidx.compose.runtime.CompositionLocalProvider(
                LocalHudColors provides colors,
                LocalHudSpacing provides DefaultHudSpacing,
                LocalHudGlow provides DefaultHudGlow,
                content = content,
            )
        },
    )
}

@Composable
fun HudBackground(content: @Composable () -> Unit) {
    val colors = LocalHudColors.current
    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(
                Brush.radialGradient(
                    colors = listOf(Color(0xFF08141D), colors.background),
                ),
            )
            .drawBehind {
                val stripeColor = Color(0x0D2DE2FF)
                val step = 18f
                var y = 0f
                while (y < size.height) {
                    drawLine(
                        color = stripeColor,
                        start = androidx.compose.ui.geometry.Offset(0f, y),
                        end = androidx.compose.ui.geometry.Offset(size.width, y),
                        strokeWidth = 1f,
                    )
                    y += step
                }
            },
    ) {
        ScanlineOverlay()
        content()
    }
}

@Composable
fun HudPanel(
    title: String? = null,
    modifier: Modifier = Modifier,
    contentPadding: PaddingValues = PaddingValues(16.dp),
    content: @Composable () -> Unit,
) {
    val colors = LocalHudColors.current
    Card(
        modifier = modifier,
        colors = CardDefaults.cardColors(containerColor = colors.panel),
        shape = RoundedCornerShape(16.dp),
        elevation = CardDefaults.cardElevation(defaultElevation = 2.dp),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .border(1.dp, colors.border, RoundedCornerShape(16.dp))
                .padding(contentPadding),
        ) {
            if (!title.isNullOrBlank()) {
                Text(title, style = MaterialTheme.typography.titleMedium, color = colors.secondary)
                Spacer(modifier = Modifier.height(10.dp))
            }
            content()
        }
    }
}

@Composable
fun HudTile(
    label: String,
    value: String,
    modifier: Modifier = Modifier,
) {
    val colors = LocalHudColors.current
    Column(
        modifier = modifier
            .background(colors.panelAlt, RoundedCornerShape(12.dp))
            .border(1.dp, colors.border, RoundedCornerShape(12.dp))
            .padding(12.dp),
    ) {
        Text(label, style = MaterialTheme.typography.bodyMedium, color = colors.textSecondary)
        Text(value, style = MaterialTheme.typography.titleMedium, color = colors.textPrimary)
    }
}

@Composable
fun StatusPill(label: String, status: String, modifier: Modifier = Modifier) {
    val colors = LocalHudColors.current
    val tint = when (status.lowercase()) {
        "ok", "ready", "online" -> colors.success
        "warn", "warning" -> colors.accent
        "error", "offline" -> colors.danger
        else -> colors.secondary
    }
    Row(
        modifier = modifier
            .background(tint.copy(alpha = 0.15f), RoundedCornerShape(999.dp))
            .border(1.dp, tint.copy(alpha = 0.6f), RoundedCornerShape(999.dp))
            .padding(horizontal = 10.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            modifier = Modifier
                .size(6.dp)
                .background(tint, RoundedCornerShape(999.dp)),
        )
        Spacer(modifier = Modifier.size(6.dp))
        Text(label, style = MaterialTheme.typography.bodyMedium, color = tint)
    }
}

@Composable
fun ApprovalCard(
    title: String,
    subtitle: String,
    risk: String,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    val colors = LocalHudColors.current
    HudPanel(modifier = modifier) {
        Text(title, style = MaterialTheme.typography.titleMedium, color = colors.textPrimary)
        Text(subtitle, style = MaterialTheme.typography.bodyMedium, color = colors.textSecondary)
        Spacer(modifier = Modifier.height(8.dp))
        StatusPill(label = "Risk: $risk", status = risk)
        Spacer(modifier = Modifier.height(12.dp))
        content()
    }
}

@Composable
fun PulseRing(modifier: Modifier = Modifier, color: Color = LocalHudColors.current.primary) {
    val transition = rememberInfiniteTransition(label = "pulse-ring")
    val pulse = transition.animateFloat(
        initialValue = 0.2f,
        targetValue = 1.0f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 1800),
            repeatMode = RepeatMode.Restart,
        ),
        label = "pulse",
    )
    Canvas(modifier = modifier.size(80.dp)) {
        val radius = size.minDimension / 2f
        drawCircle(color.copy(alpha = 0.2f), radius * 0.55f)
        drawCircle(
            color.copy(alpha = 0.2f + (1f - pulse.value) * 0.3f),
            radius * pulse.value,
            style = Stroke(width = 4f),
        )
        drawCircle(color, radius * 0.25f)
    }
}

@Composable
fun Waveform(modifier: Modifier = Modifier, color: Color = LocalHudColors.current.primary) {
    val transition = rememberInfiniteTransition(label = "waveform")
    val phase = transition.animateFloat(
        initialValue = 0f,
        targetValue = 360f,
        animationSpec = infiniteRepeatable(tween(2000), RepeatMode.Restart),
        label = "phase",
    )
    Canvas(modifier = modifier.height(48.dp).fillMaxWidth()) {
        val midY = size.height / 2f
        val amplitude = size.height / 3f
        val step = size.width / 40f
        var x = 0f
        while (x <= size.width) {
            val phaseRad = Math.toRadians((phase.value + x / size.width * 360f).toDouble())
            val y = (Math.sin(phaseRad) * amplitude).toFloat()
            drawLine(
                color = color,
                start = androidx.compose.ui.geometry.Offset(x, midY - y),
                end = androidx.compose.ui.geometry.Offset(x + step, midY + y),
                strokeWidth = 3f,
                cap = StrokeCap.Round,
            )
            x += step * 1.6f
        }
    }
}

@Composable
fun ScanlineOverlay() {
    val transition = rememberInfiniteTransition(label = "scanline")
    val offset = transition.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(6000), RepeatMode.Restart),
        label = "scan-offset",
    )
    val colors = LocalHudColors.current
    Canvas(modifier = Modifier.fillMaxSize()) {
        val y = size.height * offset.value
        drawRect(
            brush = Brush.verticalGradient(
                colors = listOf(Color.Transparent, colors.primary.copy(alpha = 0.08f), Color.Transparent),
                startY = y - 120f,
                endY = y + 120f,
            ),
        )
    }
}
