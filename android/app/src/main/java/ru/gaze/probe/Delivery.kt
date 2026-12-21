package ru.gaze.probe

import okhttp3.ConnectionPool
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

data class DeliveryResult(val accepted: List<Sample>, val rejected: List<Sample>, val revoked: Boolean = false, val reason: String = "invalid_event")

class Delivery {
    private val lock = Any()
    private var cancelled = false
    private var active: okhttp3.Call? = null
    private val jsonType = "application/json; charset=utf-8".toMediaType()
    private val client = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .retryOnConnectionFailure(false).callTimeout(10, TimeUnit.SECONDS)
        .connectionPool(ConnectionPool(0, 1, TimeUnit.SECONDS)).build()

    fun cancel() { synchronized(lock) { cancelled = true; active?.cancel() } }

    fun send(session: Session, batch: List<Sample>): DeliveryResult {
        if (batch.isEmpty()) return DeliveryResult(emptyList(), emptyList())
        require(batch.size <= 500)
        val events = JSONArray()
        batch.forEach { sample ->
            events.put(JSONObject().put("interval_id", sample.intervalId).put("collector_id", session.collectorId)
                .put("source", "android").put("target_type", "application")
                .put("measurement_basis", "android_app_foreground").put("target_id", sample.packageName.lowercase())
                .put("started_at", java.time.Instant.ofEpochMilli(sample.startedAt).toString())
                .put("ended_at", java.time.Instant.ofEpochMilli(sample.endedAt).toString())
                .put("end_reason", sample.endReason).apply { if (sample.revision > 0) put("revision", sample.revision) })
        }
        val request = Request.Builder().url(session.server + "/api/activity-intervals/batch")
            .header("Authorization", "Bearer ${session.token}").header("Accept", "application/json")
            .post(JSONObject().put("events", events).toString().toRequestBody(jsonType)).build()
        val call = client.newCall(request)
        synchronized(lock) {
            if (cancelled) return DeliveryResult(emptyList(), emptyList())
            active = call
        }
        try {
            call.execute().use { response ->
                if (response.code == 204) return DeliveryResult(batch.toList(), emptyList())
                val error = try { JSONObject(response.body?.string().orEmpty()) } catch (_: Exception) { JSONObject() }
                if (response.code == 401 && error.optString("code") == "session_invalid")
                    return DeliveryResult(emptyList(), emptyList(), true)
                if (response.code !in setOf(400, 422) || error.optString("code") !in setOf("invalid_event", "validation_error"))
                    return DeliveryResult(emptyList(), emptyList())
                val items = error.optJSONArray("event_errors") ?: return DeliveryResult(emptyList(), emptyList())
                val rejected = linkedSetOf<Int>()
                for (i in 0 until items.length()) {
                    val item = items.optJSONObject(i) ?: return DeliveryResult(emptyList(), emptyList())
                    val index = item.opt("index") as? Int ?: -1
                    if (index !in batch.indices) return DeliveryResult(emptyList(), emptyList())
                    rejected.add(index)
                }
                // The endpoint rejects the whole request on any event error. The other
                // items were not accepted and must remain pending for a later request.
                return DeliveryResult(emptyList(), rejected.map { batch[it] }, reason = error.getString("code"))
            }
        } catch (_: IOException) { return DeliveryResult(emptyList(), emptyList()) }
        finally { synchronized(lock) { if (active === call) active = null } }
    }
}
