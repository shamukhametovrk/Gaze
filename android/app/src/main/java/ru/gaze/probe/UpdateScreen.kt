package ru.gaze.probe

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import androidx.compose.animation.AnimatedContent
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp

@Composable
fun UpdateScreen(update: AndroidUpdate?, back: () -> Unit) {
    val context = LocalContext.current
    var error by remember { mutableStateOf(false) }
    fun open(url: String) {
        try {
            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
            error = false
        } catch (_: ActivityNotFoundException) {
            error = true
        }
    }
    Column(Modifier.fillMaxSize().padding(20.dp)) {
        SettingsHeader(tr("Обновление", "Update"), false, back)
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()),
            horizontalAlignment = Alignment.CenterHorizontally) {
            GazeEye(true, Modifier.size(146.dp))
            AnimatedContent(update?.version, label = "version") { version ->
                Text("Gaze " + (version ?: BuildConfig.VERSION_NAME), style = MaterialTheme.typography.headlineMedium)
            }
            if (update != null) {
                Text(tr("Установлена версия ", "Installed version ") + BuildConfig.VERSION_NAME,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                Column(Modifier.fillMaxWidth()) {
                    if (update.notes.isNotBlank()) {
                        SectionTitle(tr("Что изменилось", "What's new"))
                        Text(update.notes)
                    }
                    TextButton({ open(update.details) }) { Text(tr("Описание на GitHub ↗", "View on GitHub ↗")) }
                }
            }
        }
        if (error) Text(tr("Не удалось открыть ссылку", "Unable to open link"), color = MaterialTheme.colorScheme.error)
        if (update != null) Button({ open(update.url) }, Modifier.fillMaxWidth().heightIn(min = 50.dp)) {
            Text(tr("Скачать APK", "Download APK"))
        }
    }
}
