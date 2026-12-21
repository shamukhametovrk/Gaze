package ru.gaze.probe

import android.app.Application
import android.content.SharedPreferences
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

private const val PROJECT = "shamukhametovrk/Gaze"
private const val RELEASES = "https://api.github.com/repos/$PROJECT/releases"
private const val MARKER = "<!-- gaze-android api=1 queue=1 -->"
private const val DAY_MS = 86_400_000L

data class AndroidUpdate(val version: String, val notes: String, val url: String) {
    val details get() = "https://github.com/$PROJECT/releases/tag/android-v$version"
}

// Keep numeric ordering identical to the APK versionCode in app/build.gradle.kts.
internal fun versionCodeOf(version: String): Int? {
    val parts = version.split('.').map { it.toIntOrNull() ?: return null }
    if (parts.size != 3 || parts.joinToString(".") != version ||
        parts[0] !in 0..2099 || parts.drop(1).any { it !in 0..999 }) return null
    return parts[0] * 1_000_000 + parts[1] * 1000 + parts[2]
}

internal fun selectUpdate(releases: JSONArray, installed: Int): AndroidUpdate? {
    var best = installed
    var result: AndroidUpdate? = null
    for (i in 0 until releases.length()) {
        val release = releases.optJSONObject(i) ?: continue
        if (release.opt("draft") != false || release.opt("prerelease") != false) continue
        val tag = release.optString("tag_name")
        if (!tag.startsWith("android-v")) continue
        val version = tag.removePrefix("android-v")
        val code = versionCodeOf(version) ?: continue
        if (code <= best) continue
        val body = release.optString("body")
        if (!body.startsWith(MARKER)) continue
        val name = "gaze-android-$version.apk"
        val url = "https://github.com/$PROJECT/releases/download/$tag/$name"
        val assets = release.optJSONArray("assets") ?: continue
        if ((0 until assets.length()).none { index ->
                val asset = assets.optJSONObject(index)
                asset?.optString("name") == name && asset.optString("browser_download_url") == url
            }) continue
        result = AndroidUpdate(version, body.removePrefix(MARKER).trim(), url)
        best = code
    }
    return result
}

internal class UpdateClient(private val endpoint: String = RELEASES) {
    private val http = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .callTimeout(8, TimeUnit.SECONDS).retryOnConnectionFailure(false).build()

    private fun get(url: String): String {
        val request = Request.Builder().url(url).header("Accept", "application/json").build()
        return http.newCall(request).execute().use {
            if (it.code != 200) throw IOException("Update check failed")
            it.body?.string() ?: throw IOException("Empty response")
        }
    }

    fun check(server: String, installed: Int): AndroidUpdate? {
        val health = JSONObject(get("$server/api/health"))
        if (health.opt("api_version") != 1) return null
        var best: AndroidUpdate? = null
        var page = 1
        do {
            val releases = JSONArray(get("$endpoint?per_page=100&page=$page"))
            val candidate = selectUpdate(releases, best?.let { versionCodeOf(it.version) } ?: installed)
            if (candidate != null) best = candidate
            page++
        } while (releases.length() == 100)
        return best
    }
}

internal suspend fun monitorUpdates(wait: suspend (Long) -> Unit = { delay(it) }, check: suspend () -> AndroidUpdate?,
                                    publish: (AndroidUpdate?) -> Unit) {
    while (currentCoroutineContext().isActive) {
        try {
            val update = check()
            currentCoroutineContext().ensureActive()
            publish(update)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // A failed check must not interrupt capture or dismiss a known update.
        }
        wait(DAY_MS)
    }
}

class GazeApplication : Application() {
    private val update = MutableStateFlow<AndroidUpdate?>(null)
    val available = update.asStateFlow()
    private val server = MutableStateFlow<String?>(null)
    private val listener = SharedPreferences.OnSharedPreferenceChangeListener { prefs, _ ->
        server.value = connectedServer(prefs)
    }

    private fun connectedServer(prefs: SharedPreferences) =
        if (prefs.contains("session") && prefs.getBoolean("consent_v3", false))
            prefs.getString("server", null) else null

    override fun onCreate() {
        super.onCreate()
        // The probe has a different application ID and cannot install production updates.
        if (BuildConfig.DEBUG) return
        val prefs = getSharedPreferences("gaze_local", MODE_PRIVATE)
        prefs.registerOnSharedPreferenceChangeListener(listener)
        server.value = connectedServer(prefs)
        CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            val client = UpdateClient()
            server.collectLatest { address ->
                update.value = null
                if (address != null) monitorUpdates(check = { client.check(address, BuildConfig.VERSION_CODE) }) {
                    update.value = it
                }
            }
        }
    }
}
