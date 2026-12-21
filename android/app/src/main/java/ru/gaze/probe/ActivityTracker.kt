package ru.gaze.probe

import java.util.UUID
import java.time.Instant
import java.time.ZoneId

data class Sample(
    val packageName: String,
    val startedAt: Long,
    val endedAt: Long,
    val revision: Int,
    val isFinal: Boolean,
    val intervalId: String,
    val endReason: String,
)

/** Tracks foreground package activity as versioned, uncut samples. */
class ActivityTracker(private val revisions: Boolean = true) {
    private var currentPackage: String? = null
    private var intervalId: String? = null
    private var startedAt = 0L
    private var lastRevisionAt = 0L
    private var lastObserved = 0L
    private var revision = 0

    val activePackage: String? get() = currentPackage

    fun update(packageName: String?, isLocked: Boolean, nowMs: Long, reason: String? = null): List<Sample> {
        require(nowMs >= 0) { "nowMs must be non-negative" }
        if (currentPackage != null && nowMs < lastObserved) return emptyList()
        val next = packageName?.lowercase()?.takeIf { it.isNotBlank() && !isLocked }
        val out = mutableListOf<Sample>()
        if (currentPackage != null && nowMs - lastObserved > MAX_GAP_MS) {
            close(out, lastObserved, "unknown")
        }
        val existing = currentPackage
        if (existing != null) {
            val zone = ZoneId.systemDefault()
            val midnight = Instant.ofEpochMilli(nowMs).atZone(zone).toLocalDate()
                .atStartOfDay(zone).toInstant().toEpochMilli()
            val ending = next != existing || reason != null
            val until = if (midnight > startedAt) midnight else nowMs
            val closing = ending || midnight > startedAt
            while (lastRevisionAt + REVISION_MS < until ||
                (!closing && lastRevisionAt + REVISION_MS == until)) {
                lastRevisionAt += REVISION_MS
                if (revisions) {
                    revision++
                    out += sample(existing, lastRevisionAt, false, "periodic_flush")
                } else {
                    val boundary = lastRevisionAt
                    close(out, boundary, "periodic_flush")
                    start(existing, boundary)
                }
            }
            if (midnight > startedAt) {
                close(out, midnight, "day_boundary")
                if (nowMs > midnight) start(existing, midnight)
            }
            if (ending) close(out, nowMs, reason ?: if (isLocked) "device_locked" else "target_changed")
        }
        if (currentPackage != null) lastObserved = nowMs
        if (currentPackage == null && next != null) start(next, nowMs)
        return out
    }

    fun discard() = clear()

    private fun start(pkg: String, now: Long) {
        currentPackage = pkg
        intervalId = UUID.randomUUID().toString()
        startedAt = now
        lastRevisionAt = now
        lastObserved = now
        revision = 0
    }
    private fun close(out: MutableList<Sample>, at: Long, reason: String) {
        val pkg = currentPackage ?: return
        if (at > startedAt) {
            if (revisions) revision++
            out += sample(pkg, at, true, reason)
        }
        clear()
    }
    private fun sample(pkg: String, end: Long, final: Boolean, reason: String) = Sample(pkg, startedAt, end, revision, final, intervalId!!, reason)
    private fun clear() {
        currentPackage = null
        intervalId = null
    }
    private companion object {
        const val REVISION_MS = 60_000L
        const val MAX_GAP_MS = 60_000L
    }
}
