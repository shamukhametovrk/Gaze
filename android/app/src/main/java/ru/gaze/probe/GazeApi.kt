package ru.gaze.probe

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.ConnectionPool
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

data class Session(val server: String, val token: String, val collectorId: String, val name: String, val prompt: Boolean, val revisions: Boolean = true, val sessionId: String = "") {
    override fun toString() = "Session(server=$server, token=<redacted>, collectorId=$collectorId, name=$name, prompt=$prompt)"
}
data class DeviceSession(val id: String, val deviceId: String, val name: String, val type: String, val created: String)
class ApiError(val code: String) : IOException(code)

class GazeApi {
    private val jsonType = "application/json; charset=utf-8".toMediaType()
    private val client = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        // Infrequent account operations must not reuse a connection closed by a proxy.
        // Never replay a session-creating POST after losing its response.
        .connectionPool(ConnectionPool(0, 1, TimeUnit.SECONDS))
        .retryOnConnectionFailure(false).callTimeout(10, TimeUnit.SECONDS).build()

    fun login(address: String, password: String, collectorId: String): Session {
        val server = normalize(address)
        val health = request(server, "/api/health")
        if (!health.has("api_version") || health.isNull("api_version")) throw ApiError("api_version_missing")
        if (health.opt("api_version") !is Int || health.opt("api_version") != 1) throw ApiError("api_version_unsupported")
        val body = JSONObject().put("password", password).put("client_type", "android").put("collector_id", collectorId)
        val result = request(server, "/api/auth/sessions", "POST", body)
        val token = result.opt("session_token") as? String
        if (token.isNullOrEmpty()) throw ApiError("invalid_session")
        val name = result.requiredName("collector_name")
        return Session(server, token, collectorId, name, result.optBoolean("collector_name_prompt"),
            health.opt("interval_revisions") == true, result.optString("session_id"))
    }

    fun rename(session: Session, name: String): String {
        val result = request(session.server, "/api/auth/collectors/${session.collectorId}", "PUT",
            JSONObject().put("name", name.trim()), session.token)
        return result.requiredName("name")
    }

    private fun JSONObject.requiredName(field: String) =
        (opt(field) as? String)?.takeIf { it.isNotBlank() } ?: throw ApiError("request_failed")

    fun currentName(session: Session): String {
        val items = request(session.server, "/api/auth/collectors", token = session.token).optJSONArray("items")
            ?: throw ApiError("request_failed")
        for (i in 0 until items.length()) {
            val item = items.optJSONObject(i) ?: continue
            if (item.optString("collector_id") == session.collectorId) return item.requiredName("name")
        }
        throw ApiError("session_invalid")
    }

    fun logout(session: Session) {
        val req = buildRequest(session.server, "/api/auth/sessions/current", "DELETE", null, session.token)
            .build()
        val logoutClient = client.newBuilder().callTimeout(2500, TimeUnit.MILLISECONDS).build()
        execute(logoutClient, req, setOf(204))
    }

    fun sessions(session: Session): List<DeviceSession> {
        val items = request(session.server, "/api/auth/sessions", token = session.token).optJSONArray("items") ?: throw ApiError("request_failed")
        return (0 until items.length()).map { i ->
            val item = items.optJSONObject(i) ?: throw ApiError("request_failed")
            DeviceSession(item.requiredName("session_id"), item.requiredName("collector_id"),
                item.requiredName("collector_name"), item.requiredName("client_type"), item.requiredName("created_at"))
        }
    }
    fun revoke(session: Session, id: String) {
        val sessionId = java.util.UUID.fromString(id)
        emptyRequest(session, "/api/auth/sessions/$sessionId", "DELETE")
    }
    fun revokeDevices(session: Session) { emptyRequest(session, "/api/auth/sessions", "DELETE") }
    fun validatePassword(session: Session, current: String, password: String) {
        emptyRequest(session, "/api/auth/password/validate", "POST", JSONObject().put("current_password", current).put("new_password", password))
    }
    fun changePassword(session: Session, current: String, password: String, revokeAll: Boolean) {
        emptyRequest(session, "/api/auth/password", "PUT", JSONObject().put("current_password", current).put("new_password", password).put("revoke_all_sessions", revokeAll))
    }
    private fun emptyRequest(session: Session, path: String, method: String, body: JSONObject? = null) {
        val req = buildRequest(session.server, path, method, body, session.token).build()
        execute(client, req, setOf(204))
    }

    private fun request(server: String, path: String, method: String = "GET", body: JSONObject? = null, token: String? = null): JSONObject {
        val req = buildRequest(server, path, method, body, token).build()
        return execute(client, req, setOf(200, 201))
    }
    private fun buildRequest(server: String, path: String, method: String, body: JSONObject?, token: String?) = Request.Builder()
        .url(server + path).header("Accept", "application/json")
        .apply { if (body != null) header("Content-Type", "application/json"); if (token != null) header("Authorization", "Bearer $token") }
        .method(method, body?.toString()?.toRequestBody(jsonType))

    private fun execute(client: OkHttpClient, req: Request, accepted: Set<Int>): JSONObject {
        try {
            client.newCall(req).execute().use { response ->
                if (response.code !in accepted) {
                    val code = try { JSONObject(response.body?.string().orEmpty()).optString("code", "request_failed") } catch (_: Exception) { "request_failed" }
                    throw ApiError(if (code == "session_invalid" && response.code != 401) "request_failed" else code)
                }
                if (response.code == 204) return JSONObject()
                return try { JSONObject(response.body?.string().orEmpty()) } catch (_: Exception) { throw ApiError("request_failed") }
            }
        } catch (e: ApiError) { throw e } catch (_: IOException) { throw ApiError("network") }
    }

    private fun normalize(value: String): String {
        val raw = value.trim()
        if (raw.isEmpty() || Regex("[\\s\\\\?#]").containsMatchIn(raw)) throw ApiError("invalid_server")
        val candidate = if (raw.contains("://")) raw else "https://$raw"
        val uri = try { java.net.URI(candidate) } catch (_: Exception) { throw ApiError("invalid_server") }
        val host = uri.host ?: throw ApiError("invalid_server")
        if (uri.port < -1 || uri.port == 0 || uri.port > 65535) throw ApiError("invalid_server")
        if (uri.scheme !in setOf("http", "https") || uri.rawUserInfo != null ||
            (uri.scheme == "http" && host.lowercase() !in setOf("localhost", "127.0.0.1")) ||
            Regex("/(\\.{1,2})(/|$)").containsMatchIn(uri.rawPath ?: "")) throw ApiError("invalid_server")
        var path = (uri.rawPath ?: "").trimEnd('/')
        path = path.replace(Regex("/api(/v1)?$"), "")
        if (path.isNotEmpty() && path.drop(1).split('/').any { it == "api" || it == "." || it == ".." || !it.matches(Regex("[A-Za-z0-9._~-]+")) }) throw ApiError("invalid_server")
        return "${uri.scheme}://${uri.rawAuthority}$path".also { if (it.length > 2048) throw ApiError("invalid_server") }
    }
}
