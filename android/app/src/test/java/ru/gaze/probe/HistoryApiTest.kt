package ru.gaze.probe

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant

class HistoryApiTest {
    private val query = HistoryQuery(Instant.parse("2025-01-01T00:00:00Z"), Instant.parse("2025-01-02T00:00:00Z"), "android", "app", "dev")
    private fun session(s: MockWebServer) = Session("http://127.0.0.1:${s.port}", "secret", "dev", "Phone", false)

    @Test fun loadsPageAndUsesDescendingOrder() {
        MockWebServer().use { s ->
            s.enqueue(MockResponse().setBody("""{"items":[{"interval_id":"x","started_at":"2025-01-01T01:00:00Z","ended_at":"2025-01-01T02:00:00Z","source":"android","target_id":"app","collector_id":"dev"}],"next_cursor":"next"}"""))
            val page = HistoryApi().page(session(s), query, "old cursor")
            assertEquals("x", page.items.single().id); assertEquals("next", page.next)
            val request = s.takeRequest()
            assertTrue(request.path!!.contains("order=desc")); assertTrue(request.path!!.contains("cursor=old+cursor"))
            assertEquals("android", request.requestUrl!!.queryParameter("source"))
            assertEquals("app", request.requestUrl!!.queryParameter("target_id"))
            assertEquals("dev", request.requestUrl!!.queryParameter("collector_id"))
            assertEquals("Bearer secret", request.getHeader("Authorization"))
        }
    }

    @Test fun mapsCollectorsAndTurnsRevocationIntoSessionInvalid() {
        MockWebServer().use { s ->
            s.enqueue(MockResponse().setBody("""{"items":[{"collector_id":"dev","name":"Phone"}]}"""))
            assertEquals("Phone", HistoryApi().devices(session(s), query)["dev"])
            assertEquals(setOf("from", "to"), s.takeRequest().requestUrl!!.queryParameterNames)
            s.enqueue(MockResponse().setResponseCode(401).setBody("""{"code":"session_invalid"}"""))
            try { HistoryApi().page(session(s), query); fail() } catch (e: ApiError) { assertEquals("session_invalid", e.code) }
            s.enqueue(MockResponse().setResponseCode(401).setBody("""{"code":"request_failed"}"""))
            try { HistoryApi().page(session(s), query); fail() } catch (e: ApiError) { assertEquals("request_failed", e.code) }
            s.enqueue(MockResponse().setResponseCode(503).setBody("""{"code":"session_invalid"}"""))
            try { HistoryApi().page(session(s), query); fail() } catch (e: ApiError) { assertEquals("request_failed", e.code) }
        }
    }
}
