package se.analysapp.live

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * WebSocket mot Pi:ns /ws som återansluter av sig själv (t.ex. när
 * USB-kabeln dras ur och sätts i igen).
 */
class LiveSocket(
    private val url: String,
    private val scope: CoroutineScope,
    private val onMessage: (JSONObject) -> Unit,
    private val onConnected: (Boolean) -> Unit,
) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(15, TimeUnit.SECONDS)
        .build()

    private var job: Job? = null
    @Volatile private var socket: WebSocket? = null

    fun start() {
        if (job?.isActive == true) return
        job = scope.launch {
            while (isActive) {
                val closed = CompletableDeferred<Unit>()
                socket = client.newWebSocket(Request.Builder().url(url).build(), object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) = onConnected(true)
                    override fun onMessage(webSocket: WebSocket, text: String) {
                        runCatching { JSONObject(text) }.getOrNull()?.let(onMessage)
                    }
                    override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                        onConnected(false); closed.complete(Unit)
                    }
                    override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                        onConnected(false); closed.complete(Unit)
                    }
                })
                closed.await()
                delay(3_000)
            }
        }
    }

    fun stop() {
        job?.cancel()
        job = null
        socket?.close(1000, "stäng")
        socket = null
    }
}
