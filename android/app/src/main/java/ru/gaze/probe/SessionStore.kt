package ru.gaze.probe

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.security.KeyStore
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** The installation ID and last address survive logout. The password is never persisted. */
internal class SessionStore(context: Context) {
    private val prefs = context.getSharedPreferences("gaze_local", Context.MODE_PRIVATE)
    val address get() = prefs.getString("server", "").orEmpty()
    val collectorId: String
        get() = prefs.getString("collector_id", null) ?: UUID.randomUUID().toString().also {
            check(prefs.edit().putString("collector_id", it).commit())
        }

    private fun key(): SecretKey {
        val alias = "gaze.session"
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(alias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .build())
        return generator.generateKey()
    }

    fun save(session: Session, existing: Boolean = false) = synchronized(lock) {
        if (existing && load()?.token != session.token) throw ApiError("session_invalid")
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        cipher.updateAAD(session.collectorId.toByteArray())
        val content = JSONObject().put("server", session.server).put("token", session.token)
            .put("name", session.name).put("prompt", session.prompt).put("revisions", session.revisions)
            .put("session_id", session.sessionId).toString()
        val sealed = cipher.iv + cipher.doFinal(content.toByteArray())
        check(prefs.edit().putString("server", session.server)
            .putString("session", Base64.encodeToString(sealed, Base64.NO_WRAP)).commit())
    }

    fun load(): Session? {
        val bytes = Base64.decode(prefs.getString("session", null) ?: return null, Base64.NO_WRAP)
        val id = collectorId
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes, 0, 12))
        cipher.updateAAD(id.toByteArray())
        val data = JSONObject(String(cipher.doFinal(bytes, 12, bytes.size - 12), Charsets.UTF_8))
        return Session(data.getString("server"), data.getString("token"), id,
            data.getString("name"), data.getBoolean("prompt"), data.optBoolean("revisions", false), data.optString("session_id", ""))
    }

    fun clear() = synchronized(lock) { check(prefs.edit().remove("session").commit()) }

    private companion object {
        val lock = Any()
    }
}
