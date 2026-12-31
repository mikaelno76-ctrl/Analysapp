package se.analysapp.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import se.analysapp.data.ApiResult
import se.analysapp.data.EnrollStatus
import se.analysapp.data.PiApi
import se.analysapp.live.LiveAnalysis
import se.analysapp.live.LiveMonitorService
import se.analysapp.live.LiveRepository
import se.analysapp.live.PiEvent
import se.analysapp.model.AnalysisMode
import se.analysapp.model.CameraSource
import se.analysapp.model.RoomProfile
import se.analysapp.settings.AppSettings
import se.analysapp.settings.NotifyLevel
import se.analysapp.settings.NotifyDelivery
import se.analysapp.live.Notifier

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
    val conversationAvailable: Boolean? = null,
    val conversationActive: Boolean = false,
    val conversationMessage: String = "",
    val languageAuto: Boolean? = null,
    val languageMessage: String = "",
    val petsAvailable: Boolean? = null,
    val petsActive: Boolean = false,
    val petsMessage: String = "",
    val petsNext: Boolean = false,
    val conversationNext: Boolean = false,
    val asrReady: Boolean = false,
    val faceEnrolled: Boolean = false,
    val voiceEnrolled: Boolean = false,
    val diarizationAvailable: Boolean? = null,
    val enroll: EnrollStatus? = null,
    val profiles: List<RoomProfile> = emptyList(),
    val selectedProfileId: String? = null,
    val layoutSupported: Boolean = false,
    val localTestSupported: Boolean = false,
    val cameraOffSupported: Boolean = false,
    val localTestActive: Boolean = false,
    val speechRetentionActive: Boolean = false,
    val localTestNext: Boolean = false,
    val activeLayoutName: String? = null,
) {
    val selectedProfile: RoomProfile? get() = profiles.firstOrNull { it.id == selectedProfileId }
}

class MainViewModel(app: Application) : AndroidViewModel(app) {

    private val api: PiApi = AnalysisController.api
    private val _state = AnalysisController.mutableState
    val state: StateFlow<UiState> = AnalysisController.state

    val live: StateFlow<LiveAnalysis?> = LiveRepository.analysis
    val events: StateFlow<List<PiEvent>> = LiveRepository.events
    val liveConnected: StateFlow<Boolean> = LiveRepository.connected
    val notifyLevel: StateFlow<NotifyLevel> = AppSettings.notifyLevel
    val notifyDelivery: StateFlow<NotifyDelivery> = AppSettings.notifyDelivery
    val audioEnabled: StateFlow<Boolean> = AppSettings.audioEnabled
    val attractionEnabled: StateFlow<Boolean> = AppSettings.attractionEnabled
    val overlayEnabled: StateFlow<Boolean> = AppSettings.overlayEnabled

    private var pollJob: Job? = null

    init {
        AnalysisController.initialize(app)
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
        AnalysisController.refresh()
        if (_state.value.connection == Connection.CONNECTED && _state.value.running && !LiveMonitorService.alive) {
            LiveMonitorService.start(getApplication())
        }
    }

    fun selectCamera(camera: CameraSource) {
        if (_state.value.running || _state.value.busy) return
        if (camera == CameraSource.OFF) {
            if (_state.value.cameraOffSupported) _state.update { it.copy(camera = camera, petsNext = false, conversationNext = false) }
            return
        }
        _state.value.selectedProfile?.let { updateProfile(it.copy(source = camera)); return }
        AppSettings.saveCamera(getApplication(), camera)
        _state.update { it.copy(camera = camera, petsNext = if (camera == CameraSource.THERMAL) false else it.petsNext) }
    }

    fun selectMode(mode: AnalysisMode) {
        if (_state.value.running || _state.value.busy) return
        AppSettings.saveMode(getApplication(), mode)
        _state.update { it.copy(mode = mode, conversationNext = false) }
    }

    private fun saveProfiles(profiles: List<RoomProfile>, selected: String?) {
        val old = _state.value
        if (old.running || old.busy) return
        val profile = profiles.firstOrNull { it.id == selected }
        val mode = profile?.mode ?: AppSettings.savedMode(getApplication())
        val camera = profile?.source ?: AppSettings.savedCamera(getApplication())
        AppSettings.saveProfiles(getApplication(), profiles, profile?.id)
        _state.update { it.copy(
            profiles = profiles, selectedProfileId = profile?.id, mode = mode, camera = camera,
            conversationNext = old.conversationNext && mode != AnalysisMode.LARGE_GROUP &&
                old.selectedProfileId == profile?.id,
            petsNext = old.petsNext && camera != CameraSource.THERMAL && old.selectedProfileId == profile?.id,
        ) }
    }

    fun selectProfile(id: String?) = saveProfiles(_state.value.profiles, id)

    fun newProfile() {
        val s = _state.value
        if (s.running || s.busy || s.profiles.size >= 20) return
        var n = 1
        while (s.profiles.any { it.name == "Konfiguration $n" }) n++
        val profile = RoomProfile(name = "Konfiguration $n", source = if (s.camera == CameraSource.OFF) AppSettings.savedCamera(getApplication()) else s.camera)
        saveProfiles(s.profiles + profile, profile.id)
    }

    fun updateProfile(profile: RoomProfile) {
        val s = _state.value
        if (profile.id != s.selectedProfileId || profile.name.isBlank() || profile.name.length > 40 ||
            profile.name.any { it.isISOControl() } || profile.guests.size > 15) return
        saveProfiles(s.profiles.map { if (it.id == profile.id) profile else it }, profile.id)
    }

    fun deleteProfile() {
        val s = _state.value
        saveProfiles(s.profiles.filterNot { it.id == s.selectedProfileId }, null)
    }

    fun setNotifyLevel(level: NotifyLevel) {
        AppSettings.setNotifyLevel(getApplication(), level)
        if (level == NotifyLevel.OFF) Notifier.clearEventNotifications(getApplication())
    }

    fun setNotifyDelivery(delivery: NotifyDelivery) {
        if (AppSettings.notifyDelivery.value != delivery) {
            Notifier.clearEventNotifications(getApplication())
            AppSettings.setNotifyDelivery(getApplication(), delivery)
        }
    }

    /** Anropas först när mikrofonbehörigheten är klar (MainActivity frågar). */
    fun setAudioEnabled(on: Boolean) {
        if (!on) _state.update { it.copy(conversationNext = false) }
        AppSettings.setAudioEnabled(getApplication(), on)
        if (LiveMonitorService.alive) LiveMonitorService.audioChanged(getApplication())
    }

    fun setLocalTest(on: Boolean) {
        _state.update { if (it.running || it.busy) it else it.copy(localTestNext = on,
            conversationNext = if (on) false else it.conversationNext) }
    }

    fun setPets(on: Boolean) {
        _state.update { if (it.running || it.busy) it else it.copy(petsNext = on) }
    }

    fun setConversation(on: Boolean) {
        _state.update { if (it.running || it.busy) it else it.copy(conversationNext = on) }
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

    fun stopAnalysis() = AnalysisController.stop(getApplication())
    fun discardSpeechAndStop() = AnalysisController.stop(getApplication(), saveSpeech = false)

    companion object {
        const val POLL_INTERVAL_MS = 3_000L
    }
}
