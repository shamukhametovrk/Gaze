package ru.gaze.probe

import okhttp3.ConnectionPool
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.IOException
import java.net.URLEncoder
import java.nio.charset.StandardCharsets
import java.time.Instant
import java.util.concurrent.TimeUnit

class HistoryApi {
    private val client = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .connectionPool(ConnectionPool(0, 1, TimeUnit.SECONDS)).retryOnConnectionFailure(false)
        .callTimeout(10, TimeUnit.SECONDS).build()

    fun page(session: Session, query: HistoryQuery, cursor: String? = null): HistoryPage {
        val params = baseParams(query) + listOf("order=desc") + (cursor?.let { listOf("cursor=${enc(it)}") } ?: emptyList())
        val json = get(session, "/api/activity-intervals?${params.joinToString("&")}")
        val arr = json.optJSONArray("items") ?: throw ApiError("request_failed")
        val items = (0 until arr.length()).map { i ->
            val o = arr.optJSONObject(i) ?: throw ApiError("request_failed")
            HistoryItem(o.getString("interval_id"), Instant.parse(o.getString("started_at")),
                Instant.parse(o.getString("ended_at")), o.getString("source"), o.getString("target_id"), o.getString("collector_id"))
        }
        return HistoryPage(items, json.optString("next_cursor").takeIf { it.isNotEmpty() && it != "null" })
    }

    fun devices(session: Session, query: HistoryQuery): Map<String, String> {
        val json = get(session, "/api/auth/collectors?${periodParams(query).joinToString("&")}")
        val arr = json.optJSONArray("items") ?: throw ApiError("request_failed")
        return (0 until arr.length()).associate { i ->
            val o = arr.optJSONObject(i) ?: throw ApiError("request_failed")
            o.getString("collector_id") to o.getString("name")
        }
    }

    private fun periodParams(q: HistoryQuery) = listOf("from=${enc(q.from.toString())}", "to=${enc(q.to.toString())}")
    private fun baseParams(q: HistoryQuery) = periodParams(q) +
        listOf("source" to q.source, "target_id" to q.target, "collector_id" to q.device)
            .filter { it.second.isNotEmpty() }.map { "${it.first}=${enc(it.second)}" }
    private fun enc(s: String) = URLEncoder.encode(s, StandardCharsets.UTF_8.name())
    private fun get(session: Session, path: String): JSONObject {
        val req = Request.Builder().url(session.server + path).header("Accept", "application/json")
            .header("Authorization", "Bearer ${session.token}").build()
        try {
            client.newCall(req).execute().use { response ->
                if (response.code != 200) {
                    val code = try { JSONObject(response.body?.string().orEmpty()).optString("code", "request_failed") }
                    catch (_: Exception) { "request_failed" }
                    throw ApiError(if (response.code == 401 && code == "session_invalid") code else "request_failed")
                }
                return try { JSONObject(response.body?.string().orEmpty()) } catch (_: Exception) { throw ApiError("request_failed") }
            }
        } catch (e: ApiError) { throw e } catch (_: IOException) { throw ApiError("network") }
    }
}
