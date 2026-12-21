package ru.gaze.probe

import org.junit.Assert.*
import org.junit.Test

class PasswordScreenTest {
    @Test fun passwordLengthUsesUnicodeCodePointsAndKeepsSpaces() {
        assertFalse(validPassword("😀".repeat(14)))
        assertTrue(validPassword(" ".repeat(14) + "x"))
        assertTrue(validPassword("😀".repeat(128)))
        assertFalse(validPassword("😀".repeat(129)))
    }

    @Test fun multipleSessionsOnSameDeviceRemainDistinct() {
        val session = Session("server", "token", "phone", "Phone", false)
        val a = DeviceSession("a", "phone", "Phone", "android", "")
        val b = a.copy(id = "b")
        assertNull(currentDevice(session, listOf(a,b)))
        assertEquals(a, currentDevice(session, listOf(a)))
        assertEquals(b, currentDevice(session.copy(sessionId = "b"), listOf(a,b)))
    }
}
