package ru.gaze.probe

import androidx.activity.compose.BackHandler
import androidx.compose.animation.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.unit.dp

@Composable
internal fun SettingsIcon(key: String) {
    val tint = MaterialTheme.colorScheme.onSurfaceVariant
    val glyph = remember(key) {
        PathParser().parsePathString(when (key) {
            "update" -> "M12 17V3L6 9M12 3L18 9M4 17V21H20V17"
            "android" -> "M6 2h12v20H6zM11 19h2"
            "access" -> "M12 2l9 4v6q-1 6-9 10-8-4-9-10V6zM8 12l3 3 5-6"
            "password" -> "M9 10a6 6 0 1 1 3 4L5 21H2v-4zM16 7h1"
            "browser_extension" -> "M12 2a10 10 0 1 0 .01 0M2 12h20M12 2q-9 10 0 20 9-10 0-20"
            "back" -> "M15 5l-7 7 7 7"
            "next" -> "M9 5l7 7-7 7"
            else -> "M2 4h20v13H2zM12 17v4M8 21h8"
        }).toPath()
    }
    Canvas(Modifier.size(22.dp)) {
        scale(size.minDimension / 24f, Offset.Zero) { drawPath(glyph, tint, style = Stroke(1.7f)) }
    }
}

@Composable
internal fun SettingsHeader(title: String, busy: Boolean, back: () -> Unit, action: @Composable () -> Unit = {}) {
    Row(Modifier.fillMaxWidth().padding(bottom = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = back, enabled = !busy) { SettingsIcon("back") }
        Text(title, Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
        action()
    }
}

@Composable
internal fun SectionTitle(title: String) {
    Text(title, Modifier.padding(top = 24.dp, bottom = 8.dp), color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.labelLarge)
}

@Composable
private fun Option(key: String, title: String, subtitle: String = "", open: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = open).padding(vertical = 17.dp),
        verticalAlignment = Alignment.CenterVertically) {
        SettingsIcon(key)
        Column(Modifier.weight(1f).padding(horizontal = 12.dp)) {
            Text(title)
            if (subtitle.isNotBlank()) Text(subtitle, style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        SettingsIcon("next")
    }
    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = .5f))
}

@Composable
fun SettingsScreen(session: Session, account: AccountViewModel, error: String?, withdraw: () -> Unit, update: AndroidUpdate?) {
    val state by account.state.collectAsState()
    var page by rememberSaveable { mutableStateOf("settings") }
    val busy = state.busy
    val back = {
        account.clearError()
        page = "settings"
    }
    BackHandler(page != "settings") { if (!busy) back() }
    LaunchedEffect(state.passwordChanged) {
        if (state.passwordChanged) page = "settings"
    }
    AnimatedContent(page, label = "settings",
        transitionSpec = { (fadeIn() + slideInHorizontally { it / 6 }) togetherWith fadeOut() }) { screen ->
        when (screen) {
            "update" -> UpdateScreen(update, back)
            "devices" -> DevicesScreen(session, state.devices, busy, error, back, account::devices,
                account::logout, account::revoke, account::revokeAll)
            "password" -> PasswordScreen(busy, error, state.validated, back, account::validatePassword,
                account::changePassword, account::clearError)
            "name" -> {
                var name by remember(session.name) { mutableStateOf(session.name) }
                Column(Modifier.fillMaxSize().padding(20.dp)) {
                    SettingsHeader(tr("Имя устройства", "Device name"), busy, back)
                    OutlinedTextField(name, { name = it; account.clearError() }, enabled = !busy,
                        singleLine = true, modifier = Modifier.fillMaxWidth())
                    if (error != null) Text(error, color = MaterialTheme.colorScheme.error)
                    Spacer(Modifier.weight(1f))
                    Button({ account.rename(name) }, Modifier.fillMaxWidth(),
                        enabled = !busy && name.isNotBlank() && name.trim() != session.name) {
                        Text(tr("Сохранить имя", "Save name"))
                    }
                }
            }
            "access" -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp)) {
                SettingsHeader(tr("Доступ и согласие", "Access and consent"), busy, back)
                Text(tr("Доступ к истории использования предоставлен.", "Usage access granted."))
                Text(tr("Отзыв согласия остановит сбор и отправку активности. Вы останетесь в системе.",
                    "Withdrawing consent stops tracking and sending activity. You stay signed in."),
                    Modifier.padding(vertical = 20.dp))
                OutlinedButton(withdraw, enabled = !busy) { Text(tr("Отозвать согласие", "Withdraw consent")) }
            }
            else -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp)) {
                Text(tr("Настройки", "Settings"), style = MaterialTheme.typography.headlineLarge)
                SectionTitle(tr("Это устройство", "This device"))
                Option("android", tr("Имя устройства", "Device name"), session.name) { page = "name" }
                Option("access", tr("Доступ и согласие", "Access and consent"), tr("Доступ предоставлен", "Access granted")) { page = "access" }
                SectionTitle(tr("Учётная запись", "Account"))
                Option("devices", tr("Устройства", "Devices")) { account.clearError(); account.devices(); page = "devices" }
                Option("password", tr("Сменить пароль", "Change password")) { account.clearError(); page = "password" }
                AnimatedVisibility(state.passwordChanged) {
                    Text(tr("Пароль изменён", "Password changed"), Modifier.padding(vertical = 12.dp), color = MaterialTheme.colorScheme.primary)
                }
                SectionTitle(tr("Приложение", "Application"))
                Option("update", tr("Обновление", "Update"), update?.let {
                    tr("Доступна версия ", "Version available · ") + it.version
                } ?: BuildConfig.VERSION_NAME) { page = "update" }
                Row(Modifier.fillMaxWidth().padding(top = 24.dp), verticalAlignment = Alignment.CenterVertically) {
                    TextButton(account::logout, enabled = !busy) { Text(tr("Выйти", "Sign out")) }
                    Text(session.server, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall,
                        textAlign = androidx.compose.ui.text.style.TextAlign.End, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
    }
}
