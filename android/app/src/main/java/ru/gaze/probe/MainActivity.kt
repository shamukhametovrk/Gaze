package ru.gaze.probe

import android.Manifest
import androidx.activity.compose.BackHandler
import androidx.compose.animation.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.style.TextAlign
import java.time.Instant
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import java.util.Locale

class MainActivity : ComponentActivity() {
    private val account: AccountViewModel by viewModels()
    private val prefs by lazy { getSharedPreferences("gaze_local", MODE_PRIVATE) }
    private var resumed by mutableStateOf(false)
    override fun onPause() {
        resumed = false
        super.onPause()
    }
    private var access by mutableStateOf(false)
    private val notification = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }
    private fun t(ru: String, en: String) = if (Locale.getDefault().language == "ru") ru else en

    override fun onResume() {
        super.onResume()
        resumed = true
        access = CaptureService.hasAccess(this)
    }

    private fun grantAccess() {
        val settings = Settings.ACTION_USAGE_ACCESS_SETTINGS
        try {
            startActivity(Intent(settings, Uri.parse("package:$packageName")))
        } catch (_: ActivityNotFoundException) {
            startActivity(Intent(settings))
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            val ui by account.state.collectAsState()
            val capture by CaptureService.state.collectAsState()
            var consent by remember { mutableStateOf(prefs.getBoolean("consent_v3", false)) }
            LaunchedEffect(capture.running) { access = CaptureService.hasAccess(this@MainActivity) }
            LaunchedEffect(resumed, consent, access, ui.session?.token) {
                if (!resumed || !consent || !access || ui.session == null) return@LaunchedEffect
                startForegroundService(Intent(this@MainActivity, CaptureService::class.java))
                if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                    != PackageManager.PERMISSION_GRANTED && !prefs.getBoolean("notification_requested", false)) {
                    prefs.edit().putBoolean("notification_requested", true).apply()
                    notification.launch(Manifest.permission.POST_NOTIFICATIONS)
                }
            }
            MaterialTheme(colorScheme = darkColorScheme(primary = Color(0xFFFF829E),
                background = Color(0xFF151620), surface = Color(0xFF20212D))) {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    val session = ui.session
                    val withdraw = {
                        prefs.edit().putBoolean("consent_v3", false).apply()
                        CaptureService.stop(this@MainActivity)
                        consent = false
                    }
                    Column(Modifier.safeDrawingPadding().imePadding()) {
                        if (ui.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                        if (!access || session == null || session.prompt) ui.error?.let { Text(errorMessage(it), Modifier.padding(16.dp), color = MaterialTheme.colorScheme.error) }
                        if (consent && access && session != null && !session.prompt) {
                            key(session.token) { Home(session, capture, ui.busy, withdraw) }
                        } else {
                            AnimatedContent(when {
                                !consent -> 0
                                !access -> 1
                                session == null -> 2
                                else -> 3
                            }, label = "setup") { step ->
                                Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(22.dp),
                                    verticalArrangement = Arrangement.spacedBy(16.dp),
                                    horizontalAlignment = Alignment.CenterHorizontally) {
                                    if (step != 3) GazeEye(true, Modifier.padding(top = 42.dp).size(146.dp))
                                    when (step) {
                                        0 -> {
                                            Text("Gaze", style = MaterialTheme.typography.headlineLarge)
                                            Text(t("Gaze отслеживает, какими приложениями вы пользуетесь и как долго. Данные отправляются на ваш сервер.",
                                                "Gaze tracks which apps you use and for how long. This data is sent to your server."), textAlign = TextAlign.Center)
                                            Button(onClick = {
                                                prefs.edit().putBoolean("consent_v3", true).apply()
                                                consent = true
                                                if (!access) grantAccess()
                                            }, modifier = Modifier.fillMaxWidth()) { Text(t("Согласен", "Agree")) }
                                        }
                                        1 -> {
                                            Text(t("Для сбора нужен доступ к истории использования.", "Usage access is required for capture."))
                                            Button(onClick = ::grantAccess) { Text(t("Предоставить доступ", "Grant access")) }
                                        }
                                        2 -> Login(ui)
                                        3 -> if (session != null) CollectorName(session, ui.busy)
                                    }
                                    if (step != 0) {
                                        if (session != null) TextButton(account::logout, enabled = !ui.busy) { Text(t("Выйти", "Sign out")) }
                                        TextButton(withdraw, enabled = !ui.busy) { Text(t("Отозвать согласие", "Withdraw consent")) }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    @Composable private fun Home(session: Session, capture: ProbeState, busy: Boolean, withdraw: () -> Unit) {
        val update by (application as GazeApplication).available.collectAsState()
        var tab by rememberSaveable { mutableIntStateOf(0) }
        val labels = listOf(t("Сбор","Capture"), t("История","History"), t("Настройки","Settings"))
        BackHandler(tab != 0) { if (!busy) { account.clearError(); tab = 0 } }
        val screens = androidx.compose.runtime.saveable.rememberSaveableStateHolder()
        Column(Modifier.fillMaxSize()) {
            AnimatedContent(tab, Modifier.weight(1f), label = "navigation") { page ->
                if (page == 1) screens.SaveableStateProvider(page) { HistoryScreen(session, account::historyRevoked) }
                else if (page == 2) {
                    val state by account.state.collectAsState()
                    SettingsScreen(session, account, state.error?.let(::errorMessage), withdraw, update)
                } else Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    Text(labels[page], style = MaterialTheme.typography.headlineLarge)
                    CapturePanel(capture, session)
                }
            }
            NavigationBar(windowInsets = WindowInsets(0)) {
                labels.forEachIndexed { index, label ->
                    NavigationBarItem(selected = tab == index, enabled = !busy, onClick = { if (index != tab) { account.clearError(); tab = index } },
                        icon = {
                            BadgedBox(badge = {
                                if (index == 2 && update != null) Badge {
                                    Text(t("Новое", "New"))
                                }
                            }) { TabIcon(index) }
                        },
                        colors = NavigationBarItemDefaults.colors(selectedIconColor = MaterialTheme.colorScheme.primary,
                            selectedTextColor = MaterialTheme.colorScheme.primary, indicatorColor = Color.Transparent),
                        label = { Text(label) })
                }
            }
        }
    }

    @Composable private fun Login(ui: AccountState) {
        var address by remember(ui.server) { mutableStateOf(ui.server) }
        var password by remember { mutableStateOf("") }
        Text(t("Подключение", "Connection"), style = MaterialTheme.typography.headlineLarge)
        Text(t("Ожидается подключение к системе", "Waiting for connection"), style = MaterialTheme.typography.bodyMedium)
        OutlinedTextField(address, { address = it; account.clearError() }, enabled = !ui.busy,
            label = { Text(t("Адрес сервера", "Server address")) }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), modifier = Modifier.fillMaxWidth())
        OutlinedTextField(password, { password = it; account.clearError() }, enabled = !ui.busy,
            label = { Text(t("Пароль", "Password")) }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
        Button(enabled = !ui.busy && address.isNotBlank() && password.isNotEmpty(), onClick = {
            account.login(address, password)
            password = ""
        }) { Text(t("Войти", "Sign in")) }
    }

    @Composable private fun CollectorName(session: Session, busy: Boolean) {
        var name by remember(session) { mutableStateOf(session.name) }
        Text(t("Имя устройства", "Device name"), style = MaterialTheme.typography.titleLarge)
        OutlinedTextField(name, { name = it; account.clearError() }, enabled = !busy,
            singleLine = true, modifier = Modifier.fillMaxWidth())
        val changed = name.trim() != session.name
        if (session.prompt || changed) {
            Button(enabled = !busy && name.isNotBlank(), onClick = {
                if (changed) account.rename(name) else account.acceptName()
            }) { Text(t("Сохранить имя", "Save name")) }
        }
    }

    @Composable private fun CapturePanel(capture: ProbeState, session: Session) {
        Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(10.dp)) {
            GazeEye(capture.running && !capture.paused, Modifier.size(146.dp))
            AnimatedContent(capture.paused to capture.running, label = "status") { (paused, running) ->
                Text(when {
                    paused -> t("Сбор приостановлен", "Capture paused")
                    running -> t("Сбор активен", "Capture running")
                    else -> t("Сбор остановлен", "Capture stopped")
                }, style = MaterialTheme.typography.headlineSmall)
            }
            Text(session.server.removePrefix("https://"), color = MaterialTheme.colorScheme.onSurfaceVariant)
            Button(onClick = {
                startForegroundService(Intent(this@MainActivity, CaptureService::class.java)
                    .setAction(CaptureService.ACTION_TOGGLE).putExtra("from_app", true))
            }, modifier = Modifier.widthIn(min = 170.dp).heightIn(min = 48.dp), enabled = capture.running || capture.paused) {
                Text(if (capture.paused) t("Продолжить", "Resume") else t("Пауза", "Pause"))
            }
        }
        capture.last?.let {
            Text(t("Последняя активность", "Last activity"))
            ActivityLine(HistoryItem(it.intervalId, Instant.ofEpochMilli(it.startedAt), Instant.ofEpochMilli(it.endedAt),
                "android", it.packageName, session.collectorId), session.name)
        }
        Text(t("На устройстве", "On device") + " · " + session.name)
        Card(Modifier.fillMaxWidth()) {
            Row(Modifier.fillMaxWidth().padding(16.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                Text(t("В очереди ", "Queued ") + capture.counts.pending)
                Text(t("Потери ", "Lost ") + capture.counts.lost)
            }
        }
        if (capture.storageError) Text(t("Ошибка хранилища", "Storage error"))
    }

    private fun errorMessage(code: String) = when (code) {
        "invalid_server" -> t("Проверьте адрес сервера и HTTPS.", "Check the server address and HTTPS.")
        "api_version_missing" -> t("Сервер не сообщил версию API.", "The server did not report an API version.")
        "api_version_unsupported" -> t("Версия API несовместима.", "Unsupported API version.")
        "invalid_current_password" -> t("Текущий пароль указан неверно.", "The current password is incorrect.")
        "password_policy_violation" -> t("Новый пароль должен содержать от 15 до 128 символов.", "Use 15 to 128 characters.")
        "invalid_password" -> t("Неверный пароль.", "Incorrect password.")
        "too_many_requests" -> t("Слишком много попыток. Повторите позже.", "Too many attempts. Try later.")
        "collector_name_conflict" -> t("Имя занято. Введите другое.", "Name taken. Enter a different name.")
        "validation_error" -> t("Проверьте введённые данные.", "Check your input.")
        "session_invalid" -> t("Сессия завершена. Войдите снова.", "Session ended. Sign in again.")
        "storage" -> t("Ошибка хранилища сессии.", "Session storage error.")
        else -> t("Ошибка подключения", "Connection error")
    }
}
