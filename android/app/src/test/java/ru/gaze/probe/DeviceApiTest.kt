package ru.gaze.probe

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class DeviceApiTest {
    private fun session(s: MockWebServer) = Session("http://127.0.0.1:${s.port}", "secret", "dev", "Phone", false)

    @Test fun listsSessionsAndSendsDeviceActions() {
        MockWebServer().use { s ->
            val api = GazeApi(); val session = session(s)
            s.enqueue(MockResponse().setBody("""{"items":[{"session_id":"11111111-2222-4333-8444-555555555555","collector_id":"dev","collector_name":"Desk","client_type":"android","created_at":"2025-01-01T00:00:00Z"}]}"""))
            val device = api.sessions(session).single()
            assertEquals(DeviceSession("11111111-2222-4333-8444-555555555555", "dev", "Desk", "android", "2025-01-01T00:00:00Z"), device)
            var req = s.takeRequest(); assertEquals("GET", req.method); assertEquals("/api/auth/sessions", req.path)
            assertEquals("Bearer secret", req.getHeader("Authorization"))
            s.enqueue(MockResponse().setResponseCode(204)); api.revoke(session, "11111111-2222-4333-8444-555555555555")
            req = s.takeRequest(); assertEquals("DELETE", req.method); assertEquals("/api/auth/sessions/11111111-2222-4333-8444-555555555555", req.path)
            s.enqueue(MockResponse().setResponseCode(204)); api.revokeDevices(session)
            req = s.takeRequest(); assertEquals("DELETE", req.method); assertEquals("/api/auth/sessions", req.path)
        }
    }

    @Test fun sendsPasswordPayloadsAndAccepts204() {
        MockWebServer().use { s ->
            val api = GazeApi(); val session = session(s)
            s.enqueue(MockResponse().setResponseCode(204)); api.validatePassword(session, "old", "new")
            var req = s.takeRequest(); assertEquals("POST", req.method); assertEquals("/api/auth/password/validate", req.path)
            var body = JSONObject(req.body.readUtf8()); assertEquals("old", body.getString("current_password")); assertEquals("new", body.getString("new_password"))
            s.enqueue(MockResponse().setResponseCode(204)); api.changePassword(session, "old", "new", true)
            req = s.takeRequest(); assertEquals("PUT", req.method); assertEquals("/api/auth/password", req.path)
            body = JSONObject(req.body.readUtf8()); assertTrue(body.getBoolean("revoke_all_sessions"))
            s.enqueue(MockResponse().setResponseCode(204))
            api.changePassword(session, "old", "new", false)
            assertFalse(JSONObject(s.takeRequest().body.readUtf8()).getBoolean("revoke_all_sessions"))
        }
    }

    @Test fun preservesErrorsAndOnlyMapsSessionInvalidOn401() {
        MockWebServer().use { s ->
            val api = GazeApi(); val session = session(s)
            listOf(401 to "session_invalid", 401 to "invalid_current_password", 422 to "password_policy_violation", 503 to "request_failed").forEach { (status, code) ->
                s.enqueue(MockResponse().setResponseCode(status).setBody("""{"code":"$code"}"""))
                val error = assertThrows(ApiError::class.java) { api.validatePassword(session, "old", "new") }
                assertEquals(code, error.code)
                s.takeRequest()
            }
            s.enqueue(MockResponse().setResponseCode(503).setBody("""{"code":"session_invalid"}"""))
            assertEquals("request_failed", assertThrows(ApiError::class.java) { api.revokeDevices(session) }.code)
        }
    }
}
