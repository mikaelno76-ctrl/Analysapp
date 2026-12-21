package se.analysapp.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import se.analysapp.BuildConfig
import se.analysapp.data.ApiResult
import se.analysapp.data.OkHttpPiApi
import se.analysapp.data.PiApi
import se.analysapp.model.AnalysisMode
import se.analysapp.model.CameraSource

enum class Connection { CHECKING, CONNECTED, DISCONNECTED }

data class UiState(
    val connection: Connection = Connection.CHECKING,
    val camera: CameraSource = CameraSource.PHONE,
    val mode: AnalysisMode = AnalysisMode.DIALOG,
    val running: Boolean = false,
    val busy: Boolean = false,          // true medan Start/Stopp skickas
    val message: String? = null,
)

class MainViewModel(
    private val api: PiApi = OkHttpPiApi(BuildConfig.PI_BASE_URL),
) : ViewModel() {

    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state.asStateFlow()

    private var pollJob: Job? = null

    /** Startas när appen syns, stoppas när den hamnar i bakgrunden (sparar batteri). */
    fun startPolling() {
        if (pollJob?.isActive == true) return
        pollJob = viewModelScope.launch {
            while (isActive) {
                checkStatus()
                delay(POLL_INTERVAL_MS)
            }
        }
    }

    fun stopPolling() {
        pollJob?.cancel()
        pollJob = null
    }

    private suspend fun checkStatus() {
        when (val result = api.status()) {
            is ApiResult.Ok -> _state.update { s ->
                val wasDisconnected = s.connection != Connection.CONNECTED
                s.copy(
                    connection = Connection.CONNECTED,
                    // Om Pi:n berättar om den kör, lita på den. Annars behåll appens bild.
                    running = if (s.busy) s.running else (result.value.running ?: s.running),
                    message = if (wasDisconnected && s.message?.startsWith("Ingen kontakt") == true) null else s.message,
                )
            }
            is ApiResult.Error -> _state.update {
                it.copy(connection = Connection.DISCONNECTED)
            }
        }
    }

    fun selectCamera(camera: CameraSource) = _state.update { it.copy(camera = camera) }

    fun selectMode(mode: AnalysisMode) = _state.update { it.copy(mode = mode) }

    fun toggleStartStop() {
        val s = _state.value
        if (s.busy) return
        _state.update { it.copy(busy = true, message = null) }

        viewModelScope.launch {
            val result = if (s.running) api.stop() else api.start(s.mode, s.camera)
            _state.update {
                when (result) {
                    is ApiResult.Ok -> it.copy(
                        busy = false,
                        running = !s.running,
                        message = if (s.running) "Analysen stoppad"
                        else "Startad: ${s.mode.label} · ${s.camera.label}",
                    )
                    is ApiResult.Error -> it.copy(busy = false, message = result.message)
                }
            }
            checkStatus()
        }
    }

    companion object {
        const val POLL_INTERVAL_MS = 3_000L
    }
}
