package ru.gaze.probe

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import java.time.*
import java.time.format.DateTimeFormatter
import java.util.Locale

private val filterPink = Color(0xFFFF82A2)

internal fun periodPreset(today: LocalDate, days: Int): Pair<LocalDate, LocalDate> = when (days) {
    0 -> today to today
    1 -> today.minusDays(1) to today.minusDays(1)
    7, 30 -> today.minusDays(days.toLong() - 1) to today
    else -> error("Unknown period")
}

@Composable
fun FiltersScreen(query: HistoryQuery, devices: Map<String, String>, close: () -> Unit, applyQuery: (HistoryQuery) -> Unit) {
    var source by remember(query) { mutableStateOf(query.source) }
    var target by remember(query) { mutableStateOf(query.target) }
    var device by remember(query) { mutableStateOf(query.device) }
    val sources = listOf("" to tr("Все", "All"), "android" to "Android", "windows_agent" to "Windows", "browser_extension" to tr("Браузер", "Browser"))
    Column(Modifier.fillMaxSize().padding(horizontal = 20.dp, vertical = 16.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
            TextButton(onClick = close) { Text("×") }
            Spacer(Modifier.weight(1f))
            Text(tr("Фильтры", "Filters"), style = MaterialTheme.typography.titleLarge)
            Spacer(Modifier.weight(1f))
            TextButton(onClick = { source = ""; target = ""; device = "" }) { Text(tr("Сбросить", "Reset"), color = filterPink) }
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState())) {
            Text(tr("Тип источника", "Source type"), Modifier.padding(top = 16.dp, bottom = 8.dp), color = filterPink)
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                sources.forEach { (key, label) -> FilterChip(selected = source == key, onClick = { source = key }, label = { Text(label, style = MaterialTheme.typography.labelMedium) }) }
            }
            Text(tr("Приложение или сайт", "App or site"), Modifier.padding(top = 22.dp, bottom = 8.dp), color = filterPink)
            OutlinedTextField(target, { target = it }, Modifier.fillMaxWidth(), placeholder = { Text(tr("Пакет, файл или домен", "Package, file or domain")) }, singleLine = true)
            Text(tr("Устройство", "Device"), Modifier.padding(top = 22.dp, bottom = 8.dp), color = filterPink)
            Row(Modifier.fillMaxWidth().clickable { device = "" }.padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(tr("Все устройства", "All devices"), Modifier.weight(1f))
                RadioButton(device.isEmpty(), onClick = { device = "" })
            }
            devices.forEach { (id, name) ->
                Row(Modifier.fillMaxWidth().clickable { device = id }.padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(name, Modifier.weight(1f))
                    RadioButton(device == id, onClick = { device = id })
                }
            }
        }
        Button(onClick = { applyQuery(query.copy(source = source, target = target.trim().lowercase(Locale.ROOT), device = device)) }, Modifier.fillMaxWidth(), colors = ButtonDefaults.buttonColors(containerColor = filterPink)) {
            Text(tr("Применить", "Apply"))
        }
    }
}

@Composable
fun PeriodScreen(query: HistoryQuery, close: () -> Unit, applyQuery: (HistoryQuery) -> Unit) {
    val zone = remember { ZoneId.systemDefault() }
    var start by remember(query) { mutableStateOf(query.from.atZone(zone).toLocalDate()) }
    var end by remember(query) { mutableStateOf(query.to.minusNanos(1).atZone(zone).toLocalDate()) }
    var selectingEnd by remember(query) { mutableStateOf(false) }
    var month by remember(query) { mutableStateOf(start.withDayOfMonth(1)) }
    val today = LocalDate.now(zone)
    val locale = Locale.getDefault()
    val monthLabel = month.format(DateTimeFormatter.ofPattern("LLLL yyyy", locale)).replaceFirstChar { it.titlecase(locale) }
    val shortDate = DateTimeFormatter.ofPattern("d MMM yyyy", locale)
    Column(Modifier.fillMaxSize().padding(20.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = close) { Text("×") }
            Spacer(Modifier.weight(1f))
            Text(tr("Период", "Period"), style = MaterialTheme.typography.titleLarge)
            Spacer(Modifier.weight(1f))
            TextButton(onClick = { start = today; end = today; selectingEnd = false; month = today.withDayOfMonth(1) }) { Text(tr("Сбросить", "Reset"), color = filterPink) }
        }
        Row(Modifier.horizontalScroll(rememberScrollState()).padding(vertical = 10.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            listOf(tr("Сегодня", "Today") to 0, tr("Вчера", "Yesterday") to 1, tr("7 дней", "7 days") to 7, tr("30 дней", "30 days") to 30).forEach { (label, days) ->
                AssistChip(onClick = { val range = periodPreset(today, days); start = range.first; end = range.second; selectingEnd = false; month = start.withDayOfMonth(1) }, label = { Text(label, style = MaterialTheme.typography.labelMedium) })
            }
        }
        Text("${start.format(shortDate)}  —  ${end.format(shortDate)}", Modifier.padding(vertical = 12.dp))
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = { month = month.minusMonths(1) }) { Text("‹") }
            Text(monthLabel, Modifier.weight(1f), textAlign = TextAlign.Center)
            TextButton(onClick = { month = month.plusMonths(1) }) { Text("›") }
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState())) {
            Row(Modifier.fillMaxWidth()) {
                listOf("Пн" to "Mo", "Вт" to "Tu", "Ср" to "We", "Чт" to "Th", "Пт" to "Fr", "Сб" to "Sa", "Вс" to "Su").forEach { (ru, en) ->
                    Text(tr(ru, en), Modifier.weight(1f).height(32.dp), textAlign = TextAlign.Center, color = filterPink)
                }
            }
            val offset = (month.dayOfWeek.value + 6) % 7
            val count = month.lengthOfMonth()
            val cells = ((offset + count + 6) / 7) * 7
            repeat(cells / 7) { week ->
                Row(Modifier.fillMaxWidth()) {
                    repeat(7) { col ->
                        val day = week * 7 + col - offset + 1
                        val date = if (day in 1..count) month.withDayOfMonth(day) else null
                        val chosen = date != null && date in start..end
                        Box(Modifier.weight(1f).height(42.dp).padding(2.dp).then(if (chosen) Modifier.background(filterPink.copy(alpha = 0.24f)) else Modifier).clickable(enabled = date != null) {
                            val picked = requireNotNull(date)
                            if (!selectingEnd) { start = picked; end = picked; selectingEnd = true }
                            else { if (picked < start) { end = start; start = picked } else end = picked; selectingEnd = false }
                        }, contentAlignment = Alignment.Center) {
                            if (date != null) Box(Modifier.then(if (date == start || date == end) Modifier.background(filterPink, CircleShape) else Modifier).padding(horizontal = 4.dp, vertical = 5.dp)) {
                                Text(day.toString(), color = if (date == start || date == end) Color.Black else MaterialTheme.colorScheme.onSurface)
                            }
                        }
                    }
                }
            }
        }
        Button(onClick = { applyQuery(query.copy(from = start.atStartOfDay(zone).toInstant(), to = end.plusDays(1).atStartOfDay(zone).toInstant())) }, Modifier.fillMaxWidth(), colors = ButtonDefaults.buttonColors(containerColor = filterPink)) {
            Text(tr("Показать историю", "Show history"))
        }
    }
}
