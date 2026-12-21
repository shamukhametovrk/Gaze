package ru.gaze.probe

import android.graphics.Bitmap
import android.graphics.Canvas as NativeCanvas
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.graphics.vector.PathParser
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

private val EyeBg = Color(0xFF151620)
private val EyeWhite = Color(0xFFEFE8DD)
private val EyeRed = Color(0xFFD02752)

@Composable
fun GazeEye(open: Boolean, modifier: Modifier = Modifier) {
    var ready by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { delay(400); ready = true }
    val amount by animateFloatAsState(if (ready && open) 1f else 0f, tween(650, easing = FastOutSlowInEasing), label = "eye")
    val lid = remember { path("M17 111 Q48 85 77 78 Q53 76 25 83 A5 5 0 0 1 22 73 C126 57 178 130 237 119 Q246 117 241 126 L233 130 L239 138 Q240 141 236 144 Q119 235 16 119 Q12 115 17 111Z") }
    val iris = remember { path("M96 84 C127 93 161 110 188 117 A49 49 0 0 1 96 84Z") }
    val closed = remember { path("M19 123 Q118 215 235 146") }
    Canvas(modifier) {
        scale(size.minDimension / 256f, Offset.Zero) {
            drawPath(closed, EyeWhite, alpha = 1f - amount, style = Stroke(10f))
            if (amount > 0f) scale(1f, amount, Offset(128f,144f)) {
                translate(top = 8f) {
                    drawPath(lid, EyeWhite)
                    drawPath(iris, EyeRed)
                    clipPath(iris) { drawCircle(EyeBg, 24f, Offset(141f,104f)) }
                }
            }
        }
    }
}

private fun path(data: String) = PathParser().parsePathString(data).toPath()

@Composable
fun TargetIcon(target: String, source: String, modifier: Modifier = Modifier) {
    val context = androidx.compose.ui.platform.LocalContext.current
    val website = source == "browser_extension"
    val key = target.lowercase()
    val bitmap by produceState<androidx.compose.ui.graphics.ImageBitmap?>(null, target, source) {
        value = null
        if (source == "android") value = withContext(Dispatchers.IO) {
            runCatching {
                val d = context.packageManager.getApplicationIcon(target)
                val b = Bitmap.createBitmap(96, 96, Bitmap.Config.ARGB_8888)
                d.setBounds(0, 0, 96, 96)
                d.draw(NativeCanvas(b))
                b.asImageBitmap()
            }.getOrNull()
        }
    }
    Box(modifier.size(40.dp).clip(RoundedCornerShape(10.dp)).background(Color(0xFF303141)),
        contentAlignment = Alignment.Center) {
        val image = bitmap
        if (image != null) androidx.compose.foundation.Image(image, null, Modifier.fillMaxSize())
        else Canvas(Modifier.size(28.dp)) {
            scale(size.minDimension / 24f, Offset.Zero) {
                val center = Offset(12f,12f)
                when {
                    if (website) key in setOf("vscode.dev","code.visualstudio.com") else key == "code.exe" -> {
                        drawPath(path("M1 7l3-2 17 13-4 5L1 9z"), Color(0xFF1689D5))
                        drawPath(path("M1 15L17 1l5 3L4 19l-3-2z"), Color(0xFF29A9F5))
                        drawPath(path("M17 1l6 3v16l-6 3z"), Color(0xFF057ACC))
                    }
                    if (website) key in setOf("t.me","web.telegram.org","telegram.org") else key in setOf("telegram.exe","org.telegram.messenger") -> {
                        drawCircle(Color(0xFF239EDB),11.5f,center)
                        drawPath(path("M4.6 11.6l14-5.5-2.4 12.3-6.1-4.6 5.7-5-7.5 4.1z"),Color.White)
                    }
                    !website && key in setOf("chrome.exe","com.android.chrome") -> {
                        drawCircle(Color(0xFF34A853),11f,center)
                        drawPath(path("M2.47 6.5a11 11 0 0 1 19.06 0H12v15.5Z"),Color(0xFFEA4335))
                        drawPath(path("M12 6.5h9.53A11 11 0 0 1 12 23l4.76-8.25Z"),Color(0xFFFBBC04))
                        drawCircle(Color.White,5.6f,center)
                        drawCircle(Color(0xFF4285F4),5f,center)
                    }
                    website -> {
                        drawCircle(EyeWhite,9f,center,style=Stroke(1.5f))
                        drawPath(path("M3 12H21M12 3Q4 12 12 21Q20 12 12 3"),EyeWhite,style=Stroke(1.5f))
                    }
                    else -> drawPath(path("M3 4H21V20H3ZM3 9H21"),EyeWhite,style=Stroke(1.5f))
                }
            }
        }
    }
}

@Composable
fun TabIcon(index: Int) {
    val tint = androidx.compose.material3.LocalContentColor.current
    val glyph = remember(index) {
        path(when (index) {
            0 -> "M2 12Q12 -2 22 12Q12 26 2 12ZM12 9a3 3 0 1 1-.01 0"
            1 -> "M12 3a9 9 0 1 1-8 5M3 4v5h5m4-2v5l3 2"
            else -> "M3 7h5m5 0h8M3 17h9m5 0h4M8 5h5v4H8zM12 15h5v4h-5z"
        })
    }
    Canvas(Modifier.size(24.dp)) {
        scale(size.minDimension / 24f, Offset.Zero) { drawPath(glyph, tint, style = Stroke(1.7f)) }
    }
}
