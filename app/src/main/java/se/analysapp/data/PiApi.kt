package se.analysapp.data

import se.analysapp.model.AnalysisMode
import se.analysapp.model.CameraSource

/** Svar från Pi:ns /status. Fälten är valfria eftersom pi_bridge.py kan växa. */
data class PiStatus(
    val running: Boolean? = null,
    val mode: String? = null,
    val camera: String? = null,
    val detector: String? = null,
    val lastError: String? = null,
    val cloudEnabled: Boolean = false,
    val cloudCallsToday: Int = 0,
    val raw: String = "",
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
    suspend fun start(mode: AnalysisMode, camera: CameraSource): ApiResult<Unit>
    suspend fun stop(): ApiResult<Unit>
}
