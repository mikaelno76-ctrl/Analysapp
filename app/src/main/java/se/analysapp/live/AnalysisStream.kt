package se.analysapp.live

import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

/**
 * FÖRBEREDD FÖR FRAMTIDEN: live-vy som tar emot analyser från Pi:n.
 *
 * Används inte ännu. När pi_bridge.py får en WebSocket (t.ex. /ws) kopplar
 * man in detta i MainViewModel och visar meddelandena i en ny skärm.
 * OkHttp har redan WebSocket-stöd, så inga nya bibliotek behövs.
 */
interface AnalysisStream {
    fun connect(listener: Listener)
    fun disconnect()

    interface Listener {
        fun onMessage(text: String)
        fun onClosed() {}
        fun onError(message: String) {}
    }
}

class OkHttpAnalysisStream(
    private val wsUrl: String,                       // t.ex. "ws://127.0.0.1:8000/ws"
    private val client: OkHttpClient = OkHttpClient(),
) : AnalysisStream {

    private var socket: WebSocket? = null

    override fun connect(listener: AnalysisStream.Listener) {
        disconnect()
        val request = Request.Builder().url(wsUrl).build()
        socket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) = listener.onMessage(text)
            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) = listener.onClosed()
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) =
                listener.onError(t.message ?: "WebSocket-fel")
        })
    }

    override fun disconnect() {
        socket?.close(1000, "stäng")
        socket = null
    }
}
