package ru.gaze.probe

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp

internal fun validPassword(value: String) = value.codePointCount(0, value.length) in 15..128

@Composable
fun PasswordScreen(busy: Boolean, error: String?, validated: Boolean, back: () -> Unit,
                   validate: (String, String) -> Unit, submit: (String, String, Boolean) -> Unit, reset: () -> Unit) {
    var current by remember { mutableStateOf("") }
    var next by remember { mutableStateOf("") }
    var confirm by remember { mutableStateOf("") }
    val focus = LocalFocusManager.current
    val mismatch = confirm.isNotEmpty() && next != confirm
    val invalid = next.isNotEmpty() && !validPassword(next)
    Column(Modifier.fillMaxSize().padding(20.dp)) {
        SettingsHeader(tr("Сменить пароль", "Change password"), busy, back)
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Field(tr("Текущий пароль", "Current password"), current, busy) { current = it; reset() }
            Field(tr("Новый пароль", "New password"), next, busy) { next = it; reset() }
            Text(tr("От 15 до 128 символов", "15 to 128 characters"), style = MaterialTheme.typography.bodySmall,
                color = if (invalid) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
            Field(tr("Повторите новый пароль", "Repeat new password"), confirm, busy) { confirm = it; reset() }
            AnimatedVisibility(mismatch) {
                Text(tr("Пароли не совпадают", "Passwords do not match"), color = MaterialTheme.colorScheme.error)
            }
            if (error != null) Text(error, color = MaterialTheme.colorScheme.error)
        }
        Button({
            focus.clearFocus()
            validate(current, next)
        }, Modifier.fillMaxWidth().heightIn(min = 50.dp),
            enabled = !busy && current.isNotEmpty() && validPassword(next) && next == confirm) {
            Text(tr("Сменить пароль", "Change password"))
        }
    }
    if (validated && current.isNotEmpty() && !busy) AlertDialog(
        onDismissRequest = reset,
        title = { Text(tr("Завершить все активные сессии?", "End all active sessions?")) },
        text = { Text(tr("«Да» завершит и текущую сессию, и вход в веб-клиент. Неотправленная активность будет удалена. «Нет» сохранит все сессии.",
            "Yes signs you out everywhere, including the web, and discards unsent activity. No keeps all sessions.")) },
        confirmButton = { TextButton({ submit(current, next, true) }) { Text(tr("Да", "Yes")) } },
        dismissButton = { TextButton({ submit(current, next, false) }) { Text(tr("Нет", "No")) } })
}

@Composable
private fun Field(label: String, value: String, busy: Boolean, change: (String) -> Unit) {
    OutlinedTextField(value, change, Modifier.fillMaxWidth(), enabled = !busy, label = { Text(label) }, singleLine = true,
        visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
}
