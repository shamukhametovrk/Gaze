package ru.gaze.probe

import kotlinx.coroutines.*
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.IOException

class UpdatesTest {
    private fun release(version: String): JSONObject {
        val tag = "android-v$version"
        val name = "gaze-android-$version.apk"
        val url = "https://github.com/shamukhametovrk/Gaze/releases/download/$tag/$name"
        return JSONObject().put("tag_name", tag).put("draft", false).put("prerelease", false)
            .put("body", "<!-- gaze-android api=1 queue=1 -->\nChanges")
            .put("assets", JSONArray().put(JSONObject().put("name", name).put("browser_download_url", url)))
    }

    @Test fun highestCompatibleVersionWins() {
        val update = selectUpdate(JSONArray().put(release("0.2.0")).put(release("0.10.0"))
            .put(release("0.9.9")).put(release("1.0.0").put("draft", true)), 1000)!!
        assertEquals("0.10.0", update.version)
        assertEquals("Changes", update.notes)
        assertTrue(update.url.endsWith("/android-v0.10.0/gaze-android-0.10.0.apk"))
        assertEquals(1000, versionCodeOf("0.1.0"))
    }

    @Test fun skipUnknownOrMismatchedReleases() {
        val badAsset = release("1.0.0")
        badAsset.getJSONArray("assets").getJSONObject(0).put("browser_download_url", "https://example.org/app.apk")
        val wrongName = release("1.0.0")
        wrongName.getJSONArray("assets").getJSONObject(0).put("name", "other.apk")
        listOf(badAsset, wrongName, release("0.1.0"), release("0.0.99"), release("01.2.3"),
            release("1.1000.0"), release("1.0.0-rc"), release("1.0.0").put("draft", true),
            release("1.0.0").put("prerelease", true), release("1.0.0").put("tag_name", "extension-v1.0.0"),
            release("1.0.0").put("body", ""), release("1.0.0").put("body", "<!-- gaze-android api=2 queue=1 -->"),
            release("1.0.0").put("body", "<!-- gaze-android api=1 queue=2 -->")).forEach {
            assertNull(selectUpdate(JSONArray().put(it), 1000))
        }
    }

    @Test fun checkDoesNotSendCredentialsOrDownloadApk() {
        MockWebServer().use { server ->
            val api = UpdateClient(server.url("/releases").toString())
            val base = server.url("/").toString().trimEnd('/')
            server.enqueue(MockResponse().setBody("""{"api_version":2}"""))
            assertNull(api.check(base, 1000))
            assertEquals(1, server.requestCount)
            server.enqueue(MockResponse().setBody("""{"api_version":1}"""))
            server.enqueue(MockResponse().setBody(JSONArray().put(release("0.1.1")).toString()))
            assertEquals("0.1.1", api.check(base, 1000)?.version)
            assertEquals(3, server.requestCount)
            repeat(3) { assertNull(server.takeRequest().getHeader("Authorization")) }
        }
    }

    @Test fun scheduleSurvivesNetworkFailure() = runBlocking {
        var clock = 0L
        val checks = mutableListOf<Long>()
        val results = mutableListOf<AndroidUpdate?>()
        val job = launch {
            monitorUpdates(wait = {
                clock += it
                if (checks.size == 3) cancel()
            }, check = {
                checks.add(clock)
                if (checks.size == 2) throw IOException()
                null
            }, publish = { results.add(it) })
        }
        job.join()
        assertEquals(listOf(0L, 86400000L, 172800000L), checks)
        assertEquals(2, results.size)
    }
}
