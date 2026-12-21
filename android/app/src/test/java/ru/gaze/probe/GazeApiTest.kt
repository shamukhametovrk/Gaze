package ru.gaze.probe

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class GazeApiTest {
    private fun MockWebServer.base(): String = "http://127.0.0.1:$port/"

    @Test fun healthIsCheckedBeforeCredentialsAreSent() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("{\"status\":\"ok\",\"api_version\":2}"))
            try { GazeApi().login(server.base(), "secret", "id"); fail() }
            catch (e: ApiError) { assertEquals("api_version_unsupported", e.code) }
            assertEquals("/api/health", server.takeRequest().path)
            assertNull(server.takeRequest(0, java.util.concurrent.TimeUnit.MILLISECONDS))
        }
    }

    @Test fun loginNormalizesApiSuffixAndCarriesAndroidIdentity() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("{\"api_version\":1}"))
            server.enqueue(MockResponse().setResponseCode(201).setBody("{\"session_token\":\"t\",\"collector_name\":\"Desk\",\"collector_name_prompt\":true}"))
            val base = server.base().removeSuffix("/")
            val session = GazeApi().login("$base/api/v1/", "pw", "collector")
            assertEquals(base, session.server); assertEquals("Desk", session.name); assertTrue(session.prompt)
            assertEquals("/api/health", server.takeRequest().path)
            val req = server.takeRequest()
            assertEquals("/api/auth/sessions", req.path)
            assertEquals("android", org.json.JSONObject(req.body.readUtf8()).getString("client_type"))
        }
    }

    @Test fun versionMustBeJsonIntegerAndMissingIsReported() {
        listOf("{\"api_version\":\"1\"}" to "api_version_unsupported", "{}" to "api_version_missing").forEach { (body, code) ->
            MockWebServer().use { server ->
                server.enqueue(MockResponse().setBody(body))
                try { GazeApi().login(server.base(), "pw", "id"); fail() }
                catch (e: ApiError) { assertEquals(code, e.code) }
            }
        }
    }

    @Test fun restoresCollectorNameByIdAndRedactsToken() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("{\"items\":[{\"collector_id\":\"other\",\"name\":\"Elsewhere\"},{\"collector_id\":\"mine\",\"name\":\"Desk\"}]}"))
            val session = Session(server.base().removeSuffix("/"), "secret-token", "mine", "", false)
            assertEquals("Desk", GazeApi().currentName(session))
            assertFalse(session.toString().contains("secret-token"))
            assertEquals("Bearer secret-token", server.takeRequest().getHeader("Authorization"))
        }
    }

    @Test fun rejectsInvalidPort() {
        try { GazeApi().login("https://example.com:99999", "pw", "id"); fail() }
        catch (e: ApiError) { assertEquals("invalid_server", e.code) }
    }

    @Test fun neverFollowsRedirectsOrSendsCredentialsToAnInsecureHost() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setResponseCode(307).addHeader("Location", server.base() + "other"))
            val api = GazeApi()
            assertThrows(ApiError::class.java) { api.login(server.base(), "secret", "id") }
            assertEquals(1, server.requestCount)
            assertEquals(0L, server.takeRequest().bodySize)
            for (url in listOf("http://example.org", "https://a@b", "https://example.org/../a")) {
                assertEquals("invalid_server", assertThrows(ApiError::class.java) {
                    api.login(url, "secret", "id")
                }.code)
            }
        }
    }

    @Test fun conflictCanBeRetriedAndLogoutRevokesOnlyCurrentSession() {
        MockWebServer().use { server ->
            val api = GazeApi()
            val session = Session(server.base().trimEnd('/') + "/gaze", "key", "uuid", "Android 1", true)
            server.enqueue(MockResponse().setResponseCode(409).setBody("""{"code":"collector_name_conflict"}"""))
            server.enqueue(MockResponse().setBody("""{"name":"Phone"}"""))
            server.enqueue(MockResponse().setResponseCode(204))
            assertEquals("collector_name_conflict", assertThrows(ApiError::class.java) {
                api.rename(session, "Taken")
            }.code)
            assertEquals("Phone", api.rename(session, " Phone "))
            api.logout(session)
            repeat(2) {
                val put = server.takeRequest()
                assertEquals("PUT", put.method)
                assertEquals("/gaze/api/auth/collectors/uuid", put.path)
                assertEquals("Bearer key", put.getHeader("Authorization"))
            }
            val request = server.takeRequest()
            assertEquals("DELETE", request.method)
            assertEquals("/gaze/api/auth/sessions/current", request.path)
            assertEquals("Bearer key", request.getHeader("Authorization"))
        }
    }

    @Test fun loginAfterLogoutUsesFreshConnectionWithoutReplayingPost() {
        MockWebServer().use { server ->
            val api = GazeApi()
            server.enqueue(MockResponse().setResponseCode(204))
            server.enqueue(MockResponse().setBody("""{"api_version":1}"""))
            server.enqueue(MockResponse().setResponseCode(201).setBody(
                """{"session_token":"new","collector_name":"Phone","collector_name_prompt":false}"""))
            val base = server.base().trimEnd('/')
            api.logout(Session(base, "old", "uuid", "Phone", false))
            assertFalse(api.login(base, "password", "uuid").prompt)
            assertEquals("DELETE", server.takeRequest().method)
            val health = server.takeRequest()
            assertEquals("/api/health", health.path)
            assertEquals(0, health.sequenceNumber)
            assertEquals("POST", server.takeRequest().method)
            assertEquals(3, server.requestCount)
        }
    }
}
