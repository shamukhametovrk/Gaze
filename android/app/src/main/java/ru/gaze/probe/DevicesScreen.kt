package ru.gaze.probe

import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

internal fun currentDevice(session: Session, devices: List<DeviceSession>) =
    if (session.sessionId.isNotBlank()) devices.find { it.id == session.sessionId }
    else devices.singleOrNull { it.deviceId == session.collectorId }

@Composable
fun DevicesScreen(session: Session, devices: List<DeviceSession>, busy: Boolean, error: String?,
                  back: () -> Unit, refresh: () -> Unit, logout: () -> Unit, revoke: (String) -> Unit, revokeAll: () -> Unit) {
    var pending by remember { mutableStateOf<DeviceSession?>(null) }
    var confirmAll by remember { mutableStateOf(false) }
    val current = currentDevice(session, devices)
    val others = devices.filterNot { it == current }
    Column(Modifier.fillMaxSize().padding(20.dp)) {
        SettingsHeader(tr("Устройства", "Devices"), busy, back) {
            TextButton(refresh, enabled = !busy) { Text(tr("Обновить", "Refresh")) }
        }
        LazyColumn(Modifier.weight(1f).animateContentSize()) {
            if (error != null) item { Text(error, color = MaterialTheme.colorScheme.error) }
            else if (!busy && devices.isEmpty()) item { Text(tr("Активных сессий нет", "No active sessions")) }
            if (current != null) {
                item { SectionTitle(tr("Это устройство", "This device")) }
                item { DeviceLine(current, busy, logout) }
            }
            if (others.isNotEmpty()) {
                item { SectionTitle(tr("Другие устройства", "Other devices")) }
                items(others, key = { it.id }) { device ->
                    DeviceLine(device, busy) { pending = device }
                }
            }
        }
        if (devices.isNotEmpty()) {
            Text(tr("Выход из всех устройств завершит и текущую сессию. Веб-клиент останется подключён.",
                "Signing out all devices includes this one. Web sessions will stay active."),
                Modifier.padding(vertical = 18.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
            Button({ confirmAll = true }, Modifier.fillMaxWidth().heightIn(min = 50.dp), enabled = !busy) {
                Text(tr("Выйти из всех", "Sign out all"))
            }
        }
    }
    val device = pending
    if (device != null || confirmAll) AlertDialog(
        onDismissRequest = { pending = null; confirmAll = false },
        title = { Text(if (device == null) tr("Выйти из всех устройств?", "Sign out all devices?")
            else tr("Выйти на устройстве «${device.name}»?", "Sign out ${device.name}?")) },
        text = { Text(tr("Неотправленная активность этих устройств будет удалена.", "Unsent activity on affected devices will be discarded.")) },
        confirmButton = { TextButton({
            pending = null
            confirmAll = false
            if (device == null) revokeAll() else revoke(device.id)
        }, enabled = !busy) { Text(tr("Выйти", "Sign out")) } },
        dismissButton = { TextButton({ pending = null; confirmAll = false }) { Text(tr("Отмена", "Cancel")) } })
}

@Composable
private fun DeviceLine(device: DeviceSession, busy: Boolean, end: () -> Unit) {
    val type = when (device.type) {
        "android" -> "Android"
        "windows_agent" -> "Windows"
        else -> tr("Браузер", "Browser")
    }
    val created = runCatching { Instant.parse(device.created).atZone(ZoneId.systemDefault())
        .format(DateTimeFormatter.ofPattern("dd.MM.yy HH:mm")) }.getOrNull()
    Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        SettingsIcon(device.type)
        Column(Modifier.weight(1f).padding(start = 12.dp)) {
            Text(device.name)
            Text(listOfNotNull(type, created).joinToString(" · "), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        TextButton(end, enabled = !busy) { Text(tr("Выйти", "Sign out")) }
    }
    HorizontalDivider()
}
