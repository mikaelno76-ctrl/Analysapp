package se.analysapp.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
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
import se.analysapp.data.EnrollStatus
import se.analysapp.data.OkHttpPiApi
import se.analysapp.data.PiApi
import se.analysapp.live.LiveAnalysis
import se.analysapp.live.LiveMonitorService
import se.analysapp.live.LiveRepository
import se.analysapp.live.PiEvent
import se.analysapp.model.AnalysisMode
import se.analysapp.model.CameraSource
import se.analysapp.settings.AppSettings
import se.analysapp.settings.NotifyLevel

enum class Connection { CHECKING, CONNECTED, DISCONNECTED }

data class UiState(
    val connection: Connection = Connection.CHECKING,
    val camera: CameraSource = CameraSource.PHONE,
    val mode: AnalysisMode = AnalysisMode.DIALOG,
    val running: Boolean = false,
    val busy: Boolean = false,          // true medan Start/Stopp skickas
    val message: String? = null,
    val isError: Boolean = false,
    val detector: String? = null,
    val cloudEnabled: Boolean = false,
    val cloudCallsToday: Int = 0,
    val audioReceiving: Boolean = false,
    val asrReady: Boolean = false,
    val faceEnrolled: Boolean = false,
    val voiceEnrolled: Boolean = false,
    val diarizationAvailable: Boolean? = null,
    val enroll: EnrollStatus? = null,
)

class MainViewModel(app: Application) : AndroidViewModel(app) {

    private val api: PiApi = OkHttpPiApi(BuildConfig.PI_BASE_URL)

    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state.asStateFlow()

    val live: StateFlow<LiveAnalysis?> = LiveRepository.analysis
    val events: StateFlow<List<PiEvent>> = LiveRepository.events
    val liveConnected: StateFlow<Boolean> = LiveRepository.connected
    val notifyLevel: StateFlow<NotifyLevel> = AppSettings.notifyLevel
    val audioEnabled: StateFlow<Boolean> = AppSettings.audioEnabled
    val attractionEnabled: StateFlow<Boolean> = AppSettings.attractionEnabled

    private var pollJob: Job? = null

    init {
        AppSettings.load(app)
    }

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
            is ApiResult.Ok -> {
                val st = result.value
                _state.update { s ->
                    val running = if (s.busy) s.running else (st.running ?: s.running)
                    // Pi:n stoppade själv (t.ex. kameran drogs ur) – visa varför.
                    val stoppedByPi = s.running && !running && !s.busy && st.lastError != null
                    s.copy(
                        connection = Connection.CONNECTED,
                        running = running,
                        detector = st.detector,
                        cloudEnabled = st.cloudEnabled,
                        cloudCallsToday = st.cloudCallsToday,
                        audioReceiving = st.audioReceiving,
                        asrReady = st.asrReady,
                        faceEnrolled = st.faceEnrolled,
                        voiceEnrolled = st.voiceEnrolled,
                        diarizationAvailable = st.diarizationAvailable,
                        message = if (stoppedByPi) st.lastError else s.message,
                        isError = if (stoppedByPi) true else s.isError,
                    )
                }
                // Bakgrundstjänsten ska leva exakt så länge analysen kör.
                if (_state.value.running) LiveMonitorService.start(getApplication())
            }
            is ApiResult.Error -> _state.update { it.copy(connection = Connection.DISCONNECTED) }
        }
    }

    fun selectCamera(camera: CameraSource) = _state.update { it.copy(camera = camera) }

    fun selectMode(mode: AnalysisMode) = _state.update { it.copy(mode = mode) }

    fun setNotifyLevel(level: NotifyLevel) = AppSettings.setNotifyLevel(getApplication(), level)

    /** Anropas först när mikrofonbehörigheten är klar (MainActivity frågar). */
    fun setAudioEnabled(on: Boolean) {
        AppSettings.setAudioEnabled(getApplication(), on)
        if (_state.value.running) LiveMonitorService.audioChanged(getApplication())
    }

    fun setAttractionEnabled(on: Boolean) {
        if (!_state.value.running && !_state.value.busy) {
            AppSettings.setAttractionEnabled(getApplication(), on)
        }
    }

    /** Lär in ditt ansikte ("face") eller din röst ("voice"); följer förloppet tills det är klart. */
    fun enroll(kind: String) {
        viewModelScope.launch {
            when (val r = api.enrollStart(kind)) {
                is ApiResult.Error -> _state.update { it.copy(message = r.message, isError = true) }
                is ApiResult.Ok -> {
                    _state.update { it.copy(enroll = r.value, message = null, isError = false) }
                    while (true) {
                        delay(700)
                        val st = api.enrollStatus()
                        if (st !is ApiResult.Ok) break
                        _state.update {
                            it.copy(enroll = st.value, faceEnrolled = st.value.face, voiceEnrolled = st.value.voice)
                        }
                        if (st.value.collecting == null) break
                    }
                }
            }
        }
    }

    fun forgetMe() {
        viewModelScope.launch {
            val r = api.enrollDelete()
            if (r is ApiResult.Ok) _state.update {
                it.copy(enroll = r.value.copy(message = "Din profil är borttagen"), faceEnrolled = false, voiceEnrolled = false)
            }
        }
    }

    fun toggleStartStop() {
        val s = _state.value
        if (s.busy) return
        _state.update { it.copy(busy = true, message = null, isError = false) }

        val attraction = AppSettings.attractionEnabled.value
        viewModelScope.launch {
            val result = if (s.running) api.stop() else api.start(s.mode, s.camera, attraction)
            _state.update {
                when (result) {
                    is ApiResult.Ok -> it.copy(
                        busy = false,
                        running = !s.running,
                        message = if (s.running) "Analysen stoppad"
                        else "Startad: ${s.mode.label} · ${s.camera.label}",
                    )
                    is ApiResult.Error -> it.copy(busy = false, message = result.message, isError = true)
                }
            }
            if (result is ApiResult.Ok) {
                if (s.running) LiveMonitorService.stop(getApplication())
                else LiveMonitorService.start(getApplication())
            }
            checkStatus()
        }
    }

    companion object {
        const val POLL_INTERVAL_MS = 3_000L
    }
}
