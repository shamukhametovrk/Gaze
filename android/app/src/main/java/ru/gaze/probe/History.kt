package ru.gaze.probe

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.clickable
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.*
import java.time.*
import java.time.format.DateTimeFormatter
import java.util.Locale

fun tr(ru: String, en: String) = if (Locale.getDefault().language == "ru") ru else en

data class HistoryQuery(val from: Instant, val to: Instant, val source: String = "",
    val target: String = "", val device: String = "")
data class HistoryPage(val items: List<HistoryItem>, val next: String?)
data class HistoryItem(val id: String, val start: Instant, val end: Instant,
    val source: String, val target: String, val device: String)

private fun today(): HistoryQuery {
    val zone = ZoneId.systemDefault()
    val day = LocalDate.now(zone)
    return HistoryQuery(day.atStartOfDay(zone).toInstant(), day.plusDays(1).atStartOfDay(zone).toInstant())
}

internal fun durationLabel(seconds: Long): String {
    val hour = seconds / 3600
    val min = seconds / 60 % 60
    return when {
        seconds < 1 -> tr("< 1 с", "< 1 s")
        seconds < 60 -> "$seconds" + tr(" с", " s")
        hour == 0L -> "$min" + tr(" мин", " min")
        else -> "$hour" + tr(" ч", " h") + if (min == 0L) "" else " $min" + tr(" мин", " min")
    }
}

internal fun targetLabel(target: String, source: String): String = when (source) {
    "windows_agent" -> when (target) {
        "code.exe" -> "VS Code"
        "telegram.exe" -> "Telegram"
        "chrome.exe" -> "Chrome"
        else -> target
    }
    "android" -> when (target) {
        "org.telegram.messenger" -> "Telegram"
        "com.android.chrome" -> "Chrome"
        "ru.gaze.android" -> "Gaze"
        "ru.gaze.probe" -> "Gaze Probe"
        "com.android.settings" -> tr("Настройки", "Settings")
        else -> target
    }
    else -> target
}

@Composable
fun ActivityLine(item: HistoryItem, device: String, select: (() -> Unit)? = null) {
    val zone = ZoneId.systemDefault()
    val start = item.start.atZone(zone)
    val end = item.end.atZone(zone)
    val pattern = if (start.toLocalDate() != end.toLocalDate()) "dd.MM HH:mm" else if (Duration.between(item.start, item.end).seconds < 60) "HH:mm:ss" else "HH:mm"
    val fmt = DateTimeFormatter.ofPattern(pattern)
    val small = MaterialTheme.typography.bodySmall
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    Row(Modifier.fillMaxWidth().then(if (select != null) Modifier.clickable(onClick = select) else Modifier).padding(vertical = 14.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        TargetIcon(item.target, item.source, Modifier.size(40.dp))
        Column(Modifier.weight(1f)) {
            Text(targetLabel(item.target, item.source), style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text(device, style = small, color = muted)
        }
        Column(horizontalAlignment = Alignment.End) {
            Text(durationLabel(Duration.between(item.start, item.end).seconds), style = MaterialTheme.typography.titleSmall)
            Text(start.format(fmt) + " – " + end.format(fmt), style = small, color = muted)
        }
    }
    HorizontalDivider(color = muted.copy(alpha = .14f))
}

@Composable
fun HistoryScreen(session: Session, revoked: (Session) -> Unit) {
    val api = remember { HistoryApi() }
    val saver = remember {
        listSaver<HistoryQuery, String>(
            save = { listOf(it.from.toString(), it.to.toString(), it.source, it.target, it.device) },
            restore = { HistoryQuery(Instant.parse(it[0]), Instant.parse(it[1]), it[2], it[3], it[4]) })
    }
    var query by rememberSaveable(stateSaver = saver) { mutableStateOf(today()) }
    var selected by remember { mutableStateOf<HistoryItem?>(null) }
    var sub by remember { mutableStateOf("") }
    var attempt by remember { mutableIntStateOf(0) }
    var cursor by remember { mutableStateOf<String?>(null) }
    var next by remember { mutableStateOf<String?>(null) }
    var devices by remember { mutableStateOf<Map<String,String>>(emptyMap()) }
    val rows = remember { mutableStateListOf<HistoryItem>() }
    val scroll = rememberLazyListState()
    var loading by remember { mutableStateOf(true) }
    var failed by remember { mutableStateOf(false) }
    fun reload(value: HistoryQuery) {
        query = value
        sub = ""
        cursor = null
        next = null
        rows.clear()
        devices = emptyMap()
        attempt++
    }
    BackHandler(sub.isNotEmpty()) { sub = "" }
    LaunchedEffect(query, cursor, attempt) {
        loading = true
        failed = false
        val request = query
        val after = cursor
        try {
            if (after == null) scroll.scrollToItem(0)
            val (names, page) = coroutineScope {
                val names = if (after == null) async(Dispatchers.IO) { api.devices(session, request) } else null
                val result = withContext(Dispatchers.IO) { api.page(session, request, after) }
                (names?.await() ?: devices) to result
            }
            ensureActive()
            devices = names
            val seen = rows.asSequence().map { it.id }.toHashSet()
            rows.addAll(page.items.filter { seen.add(it.id) })
            next = page.next
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            ensureActive()
            if (e is ApiError && e.code == "session_invalid") revoked(session)
            else failed = true
        } finally {
            if (isActive) loading = false
        }
    }
    selected?.let { row ->
        AlertDialog(onDismissRequest = { selected = null },
            title = { Text(targetLabel(row.target, row.source)) },
            text = { Text(listOf(row.target, devices[row.device] ?: row.device).joinToString("\n")) },
            confirmButton = {
                TextButton({
                    selected = null
                    reload(query.copy(target = row.target))
                }) { Text(tr("Фильтровать", "Filter")) }
            },
            dismissButton = { TextButton({ selected = null }) { Text(tr("Закрыть", "Close")) } })
    }
    AnimatedContent(sub, label = "history") { panel ->
        when (panel) {
            "period" -> PeriodScreen(query, { sub = "" }) { reload(it.copy(device = "")) }
            "filters" -> FiltersScreen(query, devices, { sub = "" }, ::reload)
            else -> Column(Modifier.fillMaxSize().padding(horizontal = 20.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text(tr("История", "History"), Modifier.weight(1f), style = MaterialTheme.typography.headlineLarge)
                    TextButton(onClick = { reload(query) }, enabled = !loading) { Text(tr("Обновить", "Refresh")) }
                }
                val zone = ZoneId.systemDefault()
                val from = query.from.atZone(zone).toLocalDate()
                val to = query.to.minusNanos(1).atZone(zone).toLocalDate()
                val fmt = DateTimeFormatter.ofPattern(if (from.year != to.year || to.year != LocalDate.now().year) "d MMM yy" else "d MMM")
                val period = if (from == to) from.format(fmt) else from.format(fmt) + " – " + to.format(fmt)
                val count = listOf(query.device,query.source,query.target).count { it.isNotBlank() }
                Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                    FilledTonalButton({ sub = "period" }, modifier = Modifier.weight(1f, fill = false)) { Text("$period ▾") }
                    FilledTonalButton({ sub = "filters" }, enabled = !loading) {
                        Text(tr("Фильтры", "Filters") + if (count > 0) " · $count" else "")
                    }
                }
                if (loading) LinearProgressIndicator(Modifier.fillMaxWidth())
                LazyColumn(state = scroll) {
                    itemsIndexed(rows, key = { _, row -> row.id }) { index, row ->
                        val date = row.start.atZone(zone).toLocalDate()
                        if (index == 0 || rows[index-1].start.atZone(zone).toLocalDate() != date) {
                            Text(date.format(DateTimeFormatter.ofPattern("d MMMM yyyy")), Modifier.padding(top = 14.dp),
                                color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.labelLarge)
                        }
                        ActivityLine(row, devices[row.device] ?: row.device) { selected = row }
                    }
                    item {
                        if (!loading) when {
                            failed -> {
                                Text(tr("Ошибка загрузки", "Loading error"))
                                TextButton({ attempt++ }) { Text(tr("Повторить", "Retry")) }
                            }
                            rows.isEmpty() -> Text(tr("Нет данных", "No data"))
                            next != null -> TextButton({ cursor = next }, Modifier.fillMaxWidth()) {
                                Text(tr("Показать ещё", "Show more"))
                            }
                        }
                    }
                }
            }
        }
    }
}
