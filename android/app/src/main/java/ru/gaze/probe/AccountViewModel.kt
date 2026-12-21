package ru.gaze.probe

import android.app.Application
import android.content.SharedPreferences
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException

data class AccountState(
    val server: String = "",
    val session: Session? = null,
    val busy: Boolean = false,
    val error: String? = null,
    val devices: List<DeviceSession> = emptyList(),
    val validated: Boolean = false,
    val passwordChanged: Boolean = false,
)

class AccountViewModel(application: Application) : AndroidViewModel(application) {
    private val store = SessionStore(application)
    private val api = GazeApi()
    private val current = MutableStateFlow(AccountState(server = store.address))
    val state = current.asStateFlow()

    private val prefs = application.getSharedPreferences("gaze_local", 0)
    private val listener = SharedPreferences.OnSharedPreferenceChangeListener { settings, key ->
        if (key == "session" && !settings.contains(key) && current.value.session != null) {
            current.value = AccountState(store.address, error = "session_invalid")
        }
    }

    override fun onCleared() {
        prefs.unregisterOnSharedPreferenceChangeListener(listener)
        super.onCleared()
    }

    init {
        prefs.registerOnSharedPreferenceChangeListener(listener)
        perform {
            val saved = try { store.load() } catch (e: Exception) {
                clearLocal()
                throw ApiError("storage")
            }
            saved
        }
    }

    private fun stopCapture() {
        val app = getApplication<Application>()
        CaptureService.stop(app)
    }

    private fun clearLocal() {
        try {
            ActivityQueue(getApplication()).use { it.clear() }
        } finally {
            store.clear()
        }
    }

    private fun perform(operation: () -> Session?) {
        val before = current.value
        if (before.busy) return
        current.value = before.copy(busy = true, error = null)
        viewModelScope.launch {
            try {
                val session = withContext(Dispatchers.IO) { operation() }
                if (before.session !== current.value.session) return@launch
                current.value = AccountState(session?.server ?: store.address, session)
                if (before.session == null && session != null) refreshName(session)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (before.session !== current.value.session) return@launch
                val code = when (e) {
                    is ApiError -> e.code
                    is IOException -> "network"
                    else -> "storage"
                }
                if (code == "session_invalid") forgetInvalid()
                else current.value = before.copy(error = code)
            }
        }
    }

    // Reconcile a server-side rename/revocation on reopening; offline is not logout.
    private fun refreshName(session: Session) {
        viewModelScope.launch {
            try {
                val name = withContext(Dispatchers.IO) { api.currentName(session) }
                if (current.value.session === session && !current.value.busy && name != session.name) {
                    perform { session.copy(name = name).also { store.save(it, existing = true) } }
                }
            } catch (e: IOException) {
                if (e is ApiError && e.code == "session_invalid" &&
                    current.value.session === session && !current.value.busy) forgetInvalid()
            }
        }
    }

    fun historyRevoked(session: Session) {
        if (current.value.session?.token == session.token) viewModelScope.launch { forgetInvalid() }
    }

    private suspend fun forgetInvalid() {
        stopCapture()
        current.value = AccountState(store.address, busy = true)
        val cleared = withContext(CaptureService.database) { runCatching { clearLocal() }.isSuccess }
        current.value = AccountState(store.address, error = if (cleared) "session_invalid" else "storage")
    }

    fun login(address: String, password: String) {
        if (current.value.session != null) return
        perform {
            val session = api.login(address, password, store.collectorId)
            try {
                store.save(session)
            } catch (e: Exception) {
                runCatching { api.logout(session) }
                throw ApiError("storage")
            }
            session
        }
    }

    fun rename(name: String) {
        val session = current.value.session ?: return
        perform { session.copy(name = api.rename(session, name), prompt = false).also { store.save(it, existing = true) } }
    }

    fun acceptName() {
        val session = current.value.session ?: return
        perform { session.copy(prompt = false).also { store.save(it, existing = true) } }
    }

    fun clearError() {
        current.value = current.value.copy(error = null, validated = false, passwordChanged = false)
    }

    private fun manage(
        endSession: Boolean = false,
        operation: (Session, AccountState) -> AccountState,
    ) {
        val before = current.value
        val session = before.session ?: return
        if (before.busy) return
        val clean = before.copy(error = null, validated = false, passwordChanged = false)
        current.value = clean.copy(busy = true)
        viewModelScope.launch {
            try {
                val result = withContext(Dispatchers.IO) { operation(session, clean) }
                if (current.value.session !== session) return@launch
                if (endSession) {
                    stopCapture()
                    current.value = AccountState(session.server, busy = true)
                    val cleared = withContext(CaptureService.database + kotlinx.coroutines.NonCancellable) {
                        runCatching { clearLocal() }.isSuccess
                    }
                    current.value = AccountState(session.server, error = if (cleared) null else "storage")
                } else current.value = result
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (current.value.session !== session) return@launch
                val code = (e as? ApiError)?.code ?: "network"
                if (code == "session_invalid") forgetInvalid()
                else current.value = clean.copy(error = code, devices = emptyList())
            }
        }
    }

    fun devices() = manage { session, state ->
        state.copy(devices = api.sessions(session))
    }

    fun revoke(id: String) {
        if (id == current.value.session?.sessionId) return logout()
        manage { session, state ->
            try {
                api.revoke(session, id)
            } catch (e: ApiError) {
                if (e.code != "session_not_found") throw e
            }
            state.copy(devices = api.sessions(session))
        }
    }

    fun revokeAll() = manage(endSession = true) { session, state ->
        api.revokeDevices(session)
        state
    }

    fun validatePassword(old: String, new: String) = manage { session, state ->
        api.validatePassword(session, old, new)
        state.copy(validated = true)
    }

    fun changePassword(old: String, new: String, revokeAll: Boolean) {
        if (!current.value.validated) return
        manage(endSession = revokeAll) { session, state ->
            api.changePassword(session, old, new, revokeAll)
            state.copy(passwordChanged = true)
        }
    }

    fun logout() {
        val session = current.value.session ?: return
        if (current.value.busy) return
        stopCapture()
        current.value = AccountState(session.server, busy = true)
        viewModelScope.launch {
            val cleared = withContext(CaptureService.database + kotlinx.coroutines.NonCancellable) {
                runCatching { clearLocal() }.isSuccess
            }
            if (cleared) withContext(Dispatchers.IO) { runCatching { api.logout(session) } }
            current.value = AccountState(session.server, error = if (cleared) null else "storage")
        }
    }
}
