package ru.gaze.probe

import android.app.AppOpsManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.Context
import android.content.Intent
import android.os.IBinder
import android.os.PowerManager
import android.app.KeyguardManager
import android.os.Process
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.Locale

data class ProbeState(
    val running: Boolean = false,
    val activePackage: String? = null,
    val last: Sample? = null,
    val paused: Boolean = false,
    val counts: QueueCounts = QueueCounts(0, 0, 0),
    val storageError: Boolean = false,
)


class CaptureService : Service() {
    private val serviceJob = SupervisorJob()
    private val serviceScope = CoroutineScope(serviceJob + Dispatchers.Main.immediate)
    private var captureJob: Job? = null
    private lateinit var usageStats: UsageStatsManager
    private lateinit var tracker: ActivityTracker
    private lateinit var session: Session
    private val prefs by lazy { getSharedPreferences("gaze_local", MODE_PRIVATE) }
    private val delivery = Delivery()
    private val queue by lazy { ActivityQueue(this) }
    private var paused = false
    private var generation = 0
    private var cursorMs = 0L
    private var foreground: String? = null
    private var screenInteractive = true
    private var keyguardShowing = false

    override fun onCreate() {
        super.onCreate()
        usageStats = getSystemService(Context.USAGE_STATS_SERVICE) as UsageStatsManager
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (!authorized()) {
            stopSelf(startId)
            return START_NOT_STICKY
        }
        active = this
        paused = prefs.getBoolean("paused", false)
        val toggle = intent?.action == ACTION_TOGGLE
        if (toggle) {
            paused = !paused
            prefs.edit().putBoolean("paused", paused).apply()
        }
        startForeground(NOTIFICATION_ID, buildNotification())
        if (captureJob == null) {
            captureJob = serviceScope.launch {
                val saved = withContext(Dispatchers.IO) { runCatching { SessionStore(this@CaptureService).load() }.getOrNull() }
                if (saved == null || !authorized()) {
                    stopSelf()
                    return@launch
                }
                session = saved
                tracker = ActivityTracker(saved.revisions)
                launch { sendPending() }
                resetCapture(intent != null && !toggle)
                while (isActive && authorized()) {
                    try {
                        if (!paused && hasAccess(this@CaptureService)) {
                            if (!_state.value.running) resetCapture(false)
                            captureOnce()
                        } else if (_state.value.running) finishCapture("permission_revoked")
                    } catch (_: SecurityException) {
                        finishCapture("permission_revoked")
                    }
                    delay(POLL_INTERVAL_MS)
                }
            }
        } else if (::tracker.isInitialized) {
            if (paused) finishCapture("collector_stopped")
            else if (!_state.value.running && hasAccess(this)) resetCapture(intent?.action != ACTION_TOGGLE || intent.getBooleanExtra("from_app", false))
        }
        return START_STICKY
    }

    private fun authorized() = prefs.getBoolean("consent_v3", false) && prefs.contains("session")

    private fun resetCapture(fromApp: Boolean) {
        generation++
        cursorMs = System.currentTimeMillis()
        foreground = if (fromApp) packageName else null
        screenInteractive = getSystemService(PowerManager::class.java).isInteractive
        keyguardShowing = getSystemService(KeyguardManager::class.java).isKeyguardLocked
        val running = !paused && hasAccess(this)
        updateState(_state.value.copy(running = running, paused = paused, activePackage = null))
    }

    private fun save(samples: List<Sample>) {
        if (samples.isEmpty()) return
        updateState(_state.value.copy(last = samples.last()))
        serviceScope.launch {
            try {
                val counts = withContext(database) {
                    samples.forEach { queue.add(session, it) }
                    queue.counts()
                }
                updateState(_state.value.copy(counts = counts, storageError = false))
            } catch (_: android.database.SQLException) {
                updateState(_state.value.copy(storageError = true))
            }
        }
    }

    private suspend fun sendPending() {
        while (serviceJob.isActive && authorized()) {
            try {
                val (counts, batch) = withContext(database) {
                    queue.counts() to queue.pending(session, 500)
                }
                updateState(_state.value.copy(counts = counts))
                if (batch.isEmpty()) {
                    delay(2000)
                    continue
                }
                val result = withContext(Dispatchers.IO) { delivery.send(session, batch) }
                if (result.revoked) {
                    generation++
                    paused = true
                    tracker.discard()
                    _state.value = ProbeState()
                    withContext(database + kotlinx.coroutines.NonCancellable) {
                        try {
                            queue.clear()
                        } finally {
                            SessionStore(this@CaptureService).clear()
                        }
                    }
                    stopSelf()
                    return
                }
                if (result.accepted.isNotEmpty() || result.rejected.isNotEmpty()) {
                    withContext(database) { queue.settle(session, result.accepted, result.rejected, result.reason) }
                    continue
                }
            } catch (_: android.database.SQLException) {
                if (!authorized()) {
                    stopSelf()
                    return
                }
                updateState(_state.value.copy(storageError = true))
            }
            delay(5000)
        }
    }

    private suspend fun captureOnce() {
        val epoch = generation
        val now = System.currentTimeMillis()
        if (now < cursorMs) {
            tracker.discard()
            resetCapture(false)
            return
        }
        val events = withContext(Dispatchers.IO) { usageStats.queryEvents(cursorMs, now) } ?: return
        if (generation != epoch || paused || !authorized() || !hasAccess(this)) return
        val samples = mutableListOf<Sample>()
        val event = UsageEvents.Event()
        while (events.hasNextEvent()) {
            events.getNextEvent(event)
            val at = event.timeStamp.coerceIn(cursorMs, now)
            when (event.eventType) {
                UsageEvents.Event.SCREEN_NON_INTERACTIVE -> screenInteractive = false
                UsageEvents.Event.SCREEN_INTERACTIVE -> screenInteractive = true
                UsageEvents.Event.KEYGUARD_SHOWN -> keyguardShowing = true
                UsageEvents.Event.KEYGUARD_HIDDEN -> keyguardShowing = false
                UsageEvents.Event.ACTIVITY_RESUMED -> foreground = event.packageName
                // STOPPED can arrive after another activity in the same package resumed.
                UsageEvents.Event.ACTIVITY_PAUSED -> if (foreground == event.packageName) foreground = null
                else -> continue
            }
            val reason = if (!screenInteractive) "screen_off" else null
            samples += tracker.update(foreground, !screenInteractive || keyguardShowing, at, reason)
        }
        val power = getSystemService(Context.POWER_SERVICE) as PowerManager
        val keyguard = getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager
        screenInteractive = power.isInteractive
        keyguardShowing = keyguard.isKeyguardLocked
        samples += tracker.update(foreground, !screenInteractive || keyguardShowing, now)
        cursorMs = now
        save(samples)
        updateState(_state.value.copy(running = true, activePackage = tracker.activePackage))
    }

    private fun finishCapture(reason: String) {
        generation++
        save(tracker.update(null, true, maxOf(cursorMs, System.currentTimeMillis()), reason))
        updateState(_state.value.copy(running = false, paused = paused, activePackage = null))
    }

    private fun discard() {
        captureJob?.cancel()
        delivery.cancel()
        if (::tracker.isInitialized) tracker.discard()
        _state.value = ProbeState()
    }

    override fun onDestroy() {
        if (active === this) active = null
        discard()
        serviceScope.cancel()
        CoroutineScope(database).launch { queue.close() }
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun ensureChannel() {
        val title = localized("Gaze capture", "Сбор данных Gaze")
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL_ID, title, NotificationManager.IMPORTANCE_LOW),
        )
    }

    private fun buildNotification(): Notification {
        val stopIntent = PendingIntent.getService(this, 1, Intent(this, CaptureService::class.java).setAction(ACTION_TOGGLE), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val launchIntent = packageManager.getLaunchIntentForPackage(packageName)
        val contentIntent = launchIntent?.let { PendingIntent.getActivity(this, 2, it, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE) }
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setContentTitle(localized("Gaze capture", "Сбор данных Gaze"))
            .setContentText(if (paused) localized("Paused", "Пауза") else localized("Capture running", "Сбор активен"))
            .setContentIntent(contentIntent)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null, if (paused) localized("Resume", "Продолжить") else localized("Pause", "Пауза"), stopIntent).build())
            .build()
    }

    private fun localized(en: String, ru: String): String = if (Locale.getDefault().language == "ru") ru else en

    companion object {
        private const val CHANNEL_ID = "gaze_capture"
        private const val NOTIFICATION_ID = 6701
        const val ACTION_TOGGLE = "ru.gaze.probe.action.TOGGLE"
        private const val POLL_INTERVAL_MS = 2_000L
        private val _state = MutableStateFlow(ProbeState())
        val state: StateFlow<ProbeState> = _state.asStateFlow()

        private var active: CaptureService? = null
        val database = Dispatchers.IO.limitedParallelism(1)

        fun stop(context: Context) {
            active?.discard()
            context.stopService(Intent(context, CaptureService::class.java))
        }

        fun hasAccess(context: Context): Boolean {
            val manager = context.getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
            return manager.unsafeCheckOpNoThrow("android:get_usage_stats", Process.myUid(), context.packageName) == AppOpsManager.MODE_ALLOWED
        }

    }

    private fun updateState(value: ProbeState) { _state.value = value }
}
