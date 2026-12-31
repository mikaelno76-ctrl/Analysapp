package se.analysapp.ui

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import se.analysapp.BuildConfig
import se.analysapp.data.ApiResult
import se.analysapp.data.OkHttpPiApi
import se.analysapp.data.PiApi
import se.analysapp.data.PiStatus
import se.analysapp.live.LiveMonitorService
import se.analysapp.live.LiveRepository
import se.analysapp.model.AnalysisMode
import se.analysapp.model.CameraSource
import se.analysapp.settings.AppSettings

/** One process-wide state and one command queue for both the screen and overlay. */
object AnalysisController {
    val api: PiApi = OkHttpPiApi(BuildConfig.PI_BASE_URL)
    internal val mutableState = MutableStateFlow(UiState())
    val state = mutableState.asStateFlow()
    val appVisible = MutableStateFlow(false)
    val audioLabVisible = MutableStateFlow(false)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val lock = Mutex()
    private var initialized = false

    fun initialize(context: Context) {
        if (initialized) return
        initialized = true
        AppSettings.load(context)
        val profiles = AppSettings.savedProfiles(context)
        val profile = profiles.firstOrNull { it.id == AppSettings.savedProfileId(context) }
        mutableState.update { it.copy(
            profiles = profiles, selectedProfileId = profile?.id,
            mode = profile?.mode ?: AppSettings.savedMode(context),
            camera = profile?.source ?: AppSettings.savedCamera(context),
        ) }
    }

    private fun applyStatus(st: PiStatus) {
        mutableState.update { s ->
            val running = st.running ?: s.running
            val stoppedByPi = s.running && !running && st.lastError != null
            s.copy(
                connection = Connection.CONNECTED,
                running = running,
                mode = if (running) AnalysisMode.entries.firstOrNull { it.apiValue == st.mode } ?: s.mode else s.selectedProfile?.mode ?: s.mode,
                camera = if (running) CameraSource.entries.firstOrNull { it.apiValue == st.camera } ?: s.camera else if (s.camera == CameraSource.OFF) s.camera else s.selectedProfile?.source ?: s.camera,
                layoutSupported = st.layoutSupported,
                localTestSupported = st.localTestSupported,
                cameraOffSupported = st.cameraOffSupported,
                localTestActive = running && st.localTestActive,
                speechRetentionActive = running && st.speechRetentionActive,
                localTestNext = !running && s.localTestNext,
                activeLayoutName = if (running) st.activeLayoutName else null,
                detector = st.detector,
                cloudEnabled = st.cloudEnabled,
                cloudCallsToday = st.cloudCallsToday,
                audioReceiving = st.audioReceiving,
                asrReady = st.asrReady,
                languageAuto = st.languageAuto,
                languageMessage = st.languageMessage,
                petsAvailable = st.petsAvailable,
                petsActive = running && st.petsActive,
                petsMessage = st.petsMessage,
                petsNext = !running && s.petsNext,
                conversationAvailable = st.conversationAvailable,
                conversationActive = running && st.conversationActive,
                conversationMessage = st.conversationMessage,
                conversationNext = !running && s.conversationNext,
                faceEnrolled = st.faceEnrolled,
                voiceEnrolled = st.voiceEnrolled,
                diarizationAvailable = st.diarizationAvailable,
                message = if (stoppedByPi) st.lastError else s.message,
                isError = if (stoppedByPi) true else s.isError,
            )
        }
    }

    suspend fun refresh() {
        if (mutableState.value.busy || !lock.tryLock()) return
        try {
            when (val result = api.status()) {
                is ApiResult.Ok -> applyStatus(result.value)
                is ApiResult.Error -> mutableState.update { it.copy(connection = Connection.DISCONNECTED) }
            }
        } finally {
            lock.unlock()
        }
    }

    fun leaveLocalTest() {
        mutableState.update { it.copy(localTestNext = false) }
        if (!mutableState.value.localTestActive) return
        scope.launch {
            lock.withLock {
                if (mutableState.value.localTestActive) {
                    api.stop()
                    when (val fresh = api.status()) {
                        is ApiResult.Ok -> applyStatus(fresh.value)
                        is ApiResult.Error -> mutableState.update { it.copy(connection = Connection.DISCONNECTED) }
                    }
                }
            }
        }
    }

    /** Called on the main thread. Verify actual Pi state before deciding which command to send. */
    fun stop(context: Context, saveSpeech: Boolean = true) = command(context, null, false, saveSpeech)
    fun startConfirmed(context: Context, diagnostic: Boolean, retainSpeech: Boolean) {
        if (!appVisible.value) return
        command(context, diagnostic, retainSpeech)
    }

    private fun command(context: Context, diagnostic: Boolean?, retainSpeech: Boolean, saveSpeech: Boolean = false) {
        if (mutableState.value.busy) return
        val app = context.applicationContext
        mutableState.update { it.copy(busy = true, message = null, isError = false) }
        // Start while the activity is visible so Android can grant microphone FGS access.
        if (diagnostic != null && !LiveMonitorService.alive && !LiveMonitorService.start(app)) {
            mutableState.update { it.copy(busy = false, message = "Kunde inte starta bakgrundstjänsten", isError = true) }
            return
        }
        scope.launch {
            lock.withLock {
                try {
                    val status = api.status()
                    if (status !is ApiResult.Ok || status.value.running == null) {
                        mutableState.update { it.copy(connection = Connection.DISCONNECTED,
                            message = "Ingen säker kontakt med Pi:n", isError = true) }
                        return@withLock
                    }
                    applyStatus(status.value)
                    val s = mutableState.value.copy(localTestNext = diagnostic == true)
                    // Explicit commands: an old STOP can never start a new session.
                    if (s.running != (diagnostic == null)) return@withLock
                    if (diagnostic != null && !appVisible.value) return@withLock
                    val result = if (s.running) api.stop(saveSpeech = saveSpeech) else {
                        if (s.camera == CameraSource.OFF && (!s.localTestNext || !s.cameraOffSupported)) {
                            mutableState.update { it.copy(message = "Kamera av kräver lokalt helhetstest med samtycke och uppdaterad Pi", isError = true) }
                            return@withLock
                        }
                        if (s.localTestNext && (!appVisible.value || !s.localTestSupported ||
                                !AppSettings.audioEnabled.value || s.camera == CameraSource.THERMAL)) {
                            mutableState.update { it.copy(message = "Helhetstest kräver synlig app, mikrofon och ny Pi-version (ej värmekamera)", isError = true) }
                            return@withLock
                        }
                        if (!s.localTestNext && s.conversationNext && (s.conversationAvailable != true ||
                                !AppSettings.audioEnabled.value || s.mode == AnalysisMode.LARGE_GROUP)) {
                            mutableState.update { it.copy(message = "Kontrollera Pi-version, ljud och molnnyckel",
                                isError = true) }
                            return@withLock
                        }
                        if (!s.localTestNext && s.petsNext && (s.petsAvailable != true || s.camera == CameraSource.THERMAL)) {
                            mutableState.update { it.copy(message = "Husdjur kräver lokal djurmodell och vanlig kamera", isError = true) }
                            return@withLock
                        }
                        if (s.selectedProfile != null && !s.layoutSupported) {
                            mutableState.update { it.copy(message = "Uppdatera Pi:n för rumskonfigurationer eller välj standardläge", isError = true) }
                            return@withLock
                        }
                        LiveRepository.clearSession()
                        // Consume this choice even if the response is lost.
                        mutableState.update { it.copy(conversationNext = false, petsNext = false, localTestNext = false) }
                        api.start(s.mode, s.camera, AppSettings.attractionEnabled.value && !s.localTestNext,
                            s.conversationNext && !s.localTestNext, s.petsNext && !s.localTestNext, if (s.camera == CameraSource.OFF) null else s.selectedProfile, s.localTestNext, true, retainSpeech)
                    }
                    when (result) {
                        is ApiResult.Ok -> mutableState.update { it.copy(
                            running = !s.running, connection = Connection.CONNECTED,
                            localTestActive = !s.running && s.localTestNext,
                            message = if (s.running) "Analysen stoppad" else "Startad: ${s.mode.label} · ${s.camera.label}",
                            isError = false,
                        ) }
                        is ApiResult.Error -> mutableState.update { it.copy(message = result.message, isError = true) }
                    }
                    if (!s.running && s.localTestNext && !appVisible.value) api.stop()
                    // If response was lost, verify status before the next button state is shown.
                    when (val fresh = api.status()) {
                        is ApiResult.Ok -> applyStatus(fresh.value)
                        is ApiResult.Error -> mutableState.update { it.copy(connection = Connection.DISCONNECTED) }
                    }
                } finally {
                    mutableState.update { it.copy(busy = false) }
                }
            }
        }
    }
}
