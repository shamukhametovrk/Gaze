package ru.gaze.probe

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class DeliveryTest {
    private val session: (String) -> Session = { url -> Session(url, "secret", "collector", "name", false) }
    private fun sample(id: String, rev: Int = 0) = Sample("com.example.app", 1000, 2000, rev, true, id, "manual")

    @Test fun sendsAndroidEventsAndAccepts204() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setResponseCode(204))
            val item = sample("id")
            val result = Delivery().send(session(server.url("/").toString().trimEnd('/')), listOf(item))
            assertEquals(listOf(item), result.accepted)
            val request = server.takeRequest()
            assertEquals("POST", request.method)
            assertEquals("Bearer secret", request.getHeader("Authorization"))
            assertEquals("android", org.json.JSONObject(request.body.readUtf8()).getJSONArray("events").getJSONObject(0).getString("source"))
        }
    }

    @Test fun rejectsOnlyIndexedInvalidItems() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setResponseCode(400).setBody("""{"code":"invalid_event","event_errors":[{"index":1,"code":"invalid_event"}]}"""))
            val a = sample("a"); val b = sample("b", 1)
            val result = Delivery().send(session(server.url("/").toString().trimEnd('/')), listOf(a, b))
            assertTrue(result.accepted.isEmpty())
            assertEquals(listOf(b), result.rejected)
        }
    }

    @Test fun unindexedErrorAndNetworkFailureRemainPending() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setResponseCode(400).setBody("""{"code":"invalid_event","event_errors":[]}"""))
            server.enqueue(MockResponse().setSocketPolicy(okhttp3.mockwebserver.SocketPolicy.DISCONNECT_AT_START))
            val item = sample("a")
            assertTrue(Delivery().send(session(server.url("/").toString().trimEnd('/')), listOf(item)).rejected.isEmpty())
            val result = Delivery().send(session(server.url("/").toString().trimEnd('/')), listOf(item))
            assertTrue(result.accepted.isEmpty()); assertTrue(result.rejected.isEmpty())
        }
    }

    @Test fun onlyConfirmedRevocationEndsSession() {
        MockWebServer().use { server ->
            val account = session(server.url("/").toString().trimEnd('/'))
            server.enqueue(MockResponse().setResponseCode(401))
            server.enqueue(MockResponse().setResponseCode(401).setBody("""{"code":"session_invalid"}"""))
            assertFalse(Delivery().send(account, listOf(sample("a"))).revoked)
            assertTrue(Delivery().send(account, listOf(sample("a"))).revoked)
        }
    }
}
