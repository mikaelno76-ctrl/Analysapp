package se.analysapp.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import se.analysapp.model.AnalysisMode
import se.analysapp.model.CameraSource
import se.analysapp.model.RoomProfile
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * Pratar HTTP med pi_bridge.py. Alla anrop körs på Dispatchers.IO
 * (bakgrundstråd) så att gränssnittet aldrig fryser.
 */
class OkHttpPiApi(
    private val baseUrl: String,
    private val client: OkHttpClient = defaultClient(),
) : PiApi {

    override suspend fun status(): ApiResult<PiStatus> = call(
        Request.Builder().url("$baseUrl/status").get().build()
    ) { body ->
        val json = runCatching { JSONObject(body) }.getOrNull()
        val cloud = json?.optJSONObject("cloud")
        val conversation = json?.optJSONObject("conversation")
        val language = json?.optJSONObject("language")
        val pets = json?.optJSONObject("pets")
        val layout = json?.optJSONObject("layout")
        PiStatus(
            localTestSupported = json?.optJSONObject("local_test")?.optBoolean("supported") ?: false,
            cameraOffSupported = json?.optJSONObject("local_test")?.optBoolean("camera_off_supported") ?: false,
            localTestActive = json?.optJSONObject("local_test")?.optBoolean("active") ?: false,
            speechRetentionActive = json?.optBoolean("speech_retention_active") ?: false,
            layoutSupported = layout?.optBoolean("supported") ?: false,
            activeLayoutName = layout?.optJSONObject("active")?.str("name"),
            languageAuto = language?.optBooleanOrNull("automatic"),
            languageMessage = language?.optString("message").orEmpty(),
            petsAvailable = pets?.optBooleanOrNull("available"),
            petsActive = pets?.optBoolean("active") ?: false,
            petsMessage = pets?.optString("message").orEmpty(),
            conversationAvailable = conversation?.optBooleanOrNull("available"),
            conversationActive = conversation?.optBoolean("active") ?: false,
            conversationMessage = conversation?.optString("message").orEmpty(),
            running = json?.optBooleanOrNull("running"),
            mode = json?.str("mode"),
            camera = json?.str("camera"),
            detector = json?.str("detector"),
            lastError = json?.str("last_error"),
            cloudEnabled = cloud?.optBoolean("enabled") ?: false,
            cloudCallsToday = cloud?.optInt("calls_today") ?: 0,
            audioReceiving = json?.optJSONObject("audio")?.optBoolean("receiving") ?: false,
            asrReady = json?.optJSONObject("asr")?.optBoolean("ready") ?: false,
            faceEnrolled = json?.optJSONObject("profile")?.optBoolean("face") ?: false,
            voiceEnrolled = json?.optJSONObject("profile")?.optBoolean("voice") ?: false,
            diarizationAvailable = json?.optJSONObject("diarization")?.optBooleanOrNull("available"),
            raw = body,
        )
    }

    override suspend fun start(mode: AnalysisMode, camera: CameraSource, attraction: Boolean, conversation: Boolean, pets: Boolean, layout: RoomProfile?, localTest: Boolean, analysisConsent: Boolean, retainSpeech: Boolean): ApiResult<Unit> {
        val json = JSONObject()
            .put("mode", mode.apiValue)
            .put("camera", camera.apiValue)
            .put("attraction", attraction)
            .put("conversation", conversation)
            .put("pets", pets)
            .put("local_test", localTest)
            .put("test_consent", localTest && analysisConsent)
            .put("analysis_consent", analysisConsent)
            .put("retain_speech", retainSpeech)
            .apply { layout?.let { put("layout", it.request()) } }
            .toString()
        val request = Request.Builder()
            .url("$baseUrl/start")
            .post(json.toRequestBody(JSON))
            .build()
        return call(request) { }
    }

    override suspend fun stop(saveSpeech: Boolean): ApiResult<Unit> {
        val request = Request.Builder()
            .url("$baseUrl/stop?save_speech=$saveSpeech")
            .post("{}".toRequestBody(JSON))
            .build()
        return call(request) { }
    }

    override suspend fun enrollStart(kind: String): ApiResult<EnrollStatus> = call(
        Request.Builder().url("$baseUrl/enroll")
            .post(JSONObject().put("kind", kind).toString().toRequestBody(JSON)).build(),
        ::parseEnroll,
    )

    override suspend fun enrollStatus(): ApiResult<EnrollStatus> =
        call(Request.Builder().url("$baseUrl/enroll").get().build(), ::parseEnroll)

    override suspend fun enrollDelete(): ApiResult<EnrollStatus> =
        call(Request.Builder().url("$baseUrl/enroll").delete().build(), ::parseEnroll)

    private fun parseEnroll(body: String): EnrollStatus {
        val o = JSONObject(body)
        return EnrollStatus(
            collecting = o.str("collecting"),
            progress = o.optDouble("progress", 0.0),
            message = o.optString("message", ""),
            face = o.optBoolean("face"),
            voice = o.optBoolean("voice"),
        )
    }

    private suspend fun <T> call(request: Request, parse: (String) -> T): ApiResult<T> =
        withContext(Dispatchers.IO) {
            try {
                client.newCall(request).execute().use { response ->
                    val body = response.body?.string().orEmpty()
                    if (response.isSuccessful) {
                        ApiResult.Ok(parse(body))
                    } else {
                        // FastAPI skickar felet som {"detail": "..."} – visa bara texten.
                        val detail = runCatching { JSONObject(body).optString("detail") }.getOrNull()
                        ApiResult.Error(detail?.takeIf { it.isNotBlank() } ?: "Pi svarade ${response.code}")
                    }
                }
            } catch (e: IOException) {
                ApiResult.Error("Ingen kontakt med Pi:n (${e.javaClass.simpleName})")
            } catch (e: Exception) {
                ApiResult.Error("Oväntat fel: ${e.message}")
            }
        }

    private fun JSONObject.str(key: String): String? =
        if (has(key) && !isNull(key)) optString(key).takeIf { it.isNotBlank() } else null

    private fun JSONObject.optBooleanOrNull(key: String): Boolean? =
        if (has(key) && !isNull(key)) optBoolean(key) else null

    companion object {
        private val JSON = "application/json; charset=utf-8".toMediaType()

        fun defaultClient(): OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(2, TimeUnit.SECONDS)
            .readTimeout(40, TimeUnit.SECONDS)   // /start kan prova flera kamerainställningar
            .writeTimeout(5, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .build()
    }
}
