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
        PiStatus(
            running = json?.optBooleanOrNull("running"),
            mode = json?.str("mode"),
            camera = json?.str("camera"),
            detector = json?.str("detector"),
            lastError = json?.str("last_error"),
            cloudEnabled = cloud?.optBoolean("enabled") ?: false,
            cloudCallsToday = cloud?.optInt("calls_today") ?: 0,
            raw = body,
        )
    }

    override suspend fun start(mode: AnalysisMode, camera: CameraSource): ApiResult<Unit> {
        val json = JSONObject()
            .put("mode", mode.apiValue)
            .put("camera", camera.apiValue)
            .toString()
        val request = Request.Builder()
            .url("$baseUrl/start")
            .post(json.toRequestBody(JSON))
            .build()
        return call(request) { }
    }

    override suspend fun stop(): ApiResult<Unit> {
        val request = Request.Builder()
            .url("$baseUrl/stop")
            .post("{}".toRequestBody(JSON))
            .build()
        return call(request) { }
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
            .readTimeout(10, TimeUnit.SECONDS)   // /start kan ta en stund när modellen laddas
            .writeTimeout(5, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .build()
    }
}
