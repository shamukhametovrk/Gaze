package ru.gaze.probe

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Test

class HistoryFiltersTest {
    private val today = LocalDate.of(2026, 12, 21)

    @Test fun namesAreSpecificToSource() {
        assertEquals("VS Code", targetLabel("code.exe", "windows_agent"))
        assertEquals("code.exe", targetLabel("code.exe", "browser_extension"))
        assertEquals("unknown.app", targetLabel("unknown.app", "android"))
    }

    @Test fun yesterdayIsOnlyYesterday() {
        assertEquals(LocalDate.of(2026, 12, 20) to LocalDate.of(2026, 12, 20), periodPreset(today, 1))
    }

    @Test fun sevenDaysIncludesToday() {
        assertEquals(LocalDate.of(2026, 12, 15) to today, periodPreset(today, 7))
    }

    @Test fun thirtyDaysIncludesToday() {
        assertEquals(LocalDate.of(2026, 11, 22) to today, periodPreset(today, 30))
    }

    @Test fun todayPresetIsSingleDay() {
        assertEquals(today to today, periodPreset(today, 0))
    }
}
