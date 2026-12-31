package se.analysapp.data

import se.analysapp.model.AnalysisMode
import se.analysapp.model.CameraSource
import se.analysapp.model.RoomProfile

/** Svar från Pi:ns /status. Fälten är valfria eftersom pi_bridge.py kan växa. */
data class PiStatus(
    val running: Boolean? = null,
    val mode: String? = null,
    val camera: String? = null,
    val detector: String? = null,
    val lastError: String? = null,
    val cloudEnabled: Boolean = false,
    val cloudCallsToday: Int = 0,
    val audioReceiving: Boolean = false,
    val asrReady: Boolean = false,
    val faceEnrolled: Boolean = false,
    val voiceEnrolled: Boolean = false,
    val diarizationAvailable: Boolean? = null,
    val conversationAvailable: Boolean? = null,
    val conversationActive: Boolean = false,
    val conversationMessage: String = "",
    val languageAuto: Boolean? = null,
    val languageMessage: String = "",
    val petsAvailable: Boolean? = null,
    val petsActive: Boolean = false,
    val petsMessage: String = "",
    val layoutSupported: Boolean = false,
    val activeLayoutName: String? = null,
    val localTestSupported: Boolean = false,
    val cameraOffSupported: Boolean = false,
    val localTestActive: Boolean = false,
    val speechRetentionActive: Boolean = false,
    val raw: String = "",
)

/** Hur inlärningen av ditt ansikte/din röst går (GET /enroll). */
data class EnrollStatus(
    val collecting: String?,      // "face", "voice" eller null
    val progress: Double,
    val message: String,
    val face: Boolean,
    val voice: Boolean,
)

/** Resultat av ett anrop – antingen lyckat med data, eller ett fel med begriplig text. */
sealed interface ApiResult<out T> {
    data class Ok<T>(val value: T) : ApiResult<T>
    data class Error(val message: String) : ApiResult<Nothing>
}

/**
 * Allt appen kan be Pi:n om. Gränssnittet gör att man kan byta
 * implementation (t.ex. till en låtsas-Pi för test) utan att röra UI:t.
 */
interface PiApi {
    suspend fun status(): ApiResult<PiStatus>
    suspend fun start(mode: AnalysisMode, camera: CameraSource, attraction: Boolean = false, conversation: Boolean = false, pets: Boolean = false, layout: RoomProfile? = null, localTest: Boolean = false, analysisConsent: Boolean = false, retainSpeech: Boolean = false): ApiResult<Unit>
    suspend fun stop(saveSpeech: Boolean = false): ApiResult<Unit>
    suspend fun enrollStart(kind: String): ApiResult<EnrollStatus>
    suspend fun enrollStatus(): ApiResult<EnrollStatus>
    suspend fun enrollDelete(): ApiResult<EnrollStatus>
}
