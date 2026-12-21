package ru.gaze.probe

import org.junit.Assert.*
import org.junit.Test

class ActivityTrackerTest {
    @Test fun revisionsKeepIdAndAreAnchored() {
        val t = ActivityTracker(); t.update("app", false, 0)
        val a = t.update("app", false, 60_000) + t.update("app", false, 120_000)
        assertEquals(listOf(60_000L,120_000L), a.map { it.endedAt })
        assertEquals(listOf(1,2), a.map { it.revision })
        assertEquals(1, a.map { it.intervalId }.distinct().size)
        assertTrue(a.all { !it.isFinal && it.endReason == "periodic_flush" })
    }
    @Test fun switchFinalizesAndRotatesId() {
        val t = ActivityTracker(); t.update("one", false, 1)
        val first = t.update("two", false, 20).single()
        t.update("two", false, 21)
        assertEquals("target_changed", first.endReason)
        assertEquals(1, first.revision)
        assertNotEquals(first.intervalId, t.update(null, false, 22).single().intervalId)
    }
    @Test fun lockAndDiscard() {
        val t = ActivityTracker(); t.update("one", false, 1)
        assertEquals("device_locked", t.update("one", true, 2).single().endReason)
        t.update("two", false, 3); t.discard()
        assertNull(t.activePackage)
    }
    @Test fun longGapDoesNotFill() {
        val t = ActivityTracker(); t.update("one", false, 1); t.update("one", false, 2_000)
        val closed = t.update("one", false, 70_001).single()
        assertEquals(2_000L, closed.endedAt); assertEquals("unknown", closed.endReason)
        assertEquals(70_001L, t.update(null, false, 70_002).single().startedAt)
    }
    @Test fun splitsAtLocalMidnight() {
        val midnight = java.time.LocalDate.now().atStartOfDay(java.time.ZoneId.systemDefault()).toInstant().toEpochMilli()
        val tracker = ActivityTracker()
        tracker.update("App", false, midnight - 500)
        val first = tracker.update("app", false, midnight + 100).single()
        assertEquals("day_boundary", first.endReason)
        assertEquals(midnight, first.endedAt)
        val second = tracker.update(null, false, midnight + 200).single()
        assertNotEquals(first.intervalId, second.intervalId)
        assertEquals(midnight, second.startedAt)
    }

    @Test fun legacyServerGetsSeparateMinutes() {
        val tracker = ActivityTracker(false)
        tracker.update("app", false, 0)
        val first = tracker.update("app", false, 60000).single()
        val second = tracker.update(null, false, 61000).single()
        assertEquals(0, first.revision)
        assertEquals(first.endedAt, second.startedAt)
        assertNotEquals(first.intervalId, second.intervalId)
    }
}
