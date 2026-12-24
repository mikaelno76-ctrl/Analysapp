package se.analysapp.live

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString.Companion.toByteString
import java.util.concurrent.TimeUnit

/**
 * Spelar in telefonens mikrofon (16 kHz, mono, 16-bit) och skickar ljudet till
 * Pi:ns /audio i bitar om 100 ms. Ingenting sparas i telefonen.
 * Återansluter själv om USB-kabeln dras ur.
 */
class AudioStreamer(
    private val context: Context,
    private val url: String,
    private val scope: CoroutineScope,
) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .pingInterval(15, TimeUnit.SECONDS)
        .build()

    private var job: Job? = null
    @Volatile private var socket: WebSocket? = null
    @Volatile private var open = false

    fun hasPermission() = ContextCompat.checkSelfPermission(
        context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    val running get() = job?.isActive == true

    @SuppressLint("MissingPermission")   // kontrolleras i hasPermission()
    fun start() {
        if (job?.isCompleted == false || !hasPermission()) return
        job = scope.launch(Dispatchers.IO) {
            val rate = 16_000
            val chunk = rate / 10                               // 100 ms
            val minBuf = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            val rec = try { AudioRecord(
                MediaRecorder.AudioSource.VOICE_RECOGNITION,    // ingen automatisk "telefonsamtals"-filtrering
                rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                maxOf(minBuf, chunk * 2 * 4),
            ) } catch (e: RuntimeException) {
                android.util.Log.w("Analysapp", "Kunde inte öppna mikrofonen", e)
                return@launch
            }
            if (rec.state != AudioRecord.STATE_INITIALIZED) {
                rec.release()
                return@launch
            }
            val buf = ShortArray(chunk)
            val bytes = ByteArray(chunk * 2)
            try {
                connect()
                rec.startRecording()
                while (isActive) {
                    val n = rec.read(buf, 0, chunk)
                    if (n <= 0) { delay(100); continue }
                    if (!open) {                                // Pi:n inte nåbar – försök igen då och då
                        delay(1_000)
                        connect()
                        continue
                    }
                    for (i in 0 until n) {
                        bytes[2 * i] = (buf[i].toInt() and 0xFF).toByte()
                        bytes[2 * i + 1] = (buf[i].toInt() shr 8 and 0xFF).toByte()
                    }
                    socket?.send(bytes.toByteString(0, n * 2))
                }
            } catch (e: SecurityException) {
                android.util.Log.w("Analysapp", "Mikrofonåtkomst nekad", e)
            } catch (e: IllegalStateException) {
                android.util.Log.w("Analysapp", "Mikrofonen kunde inte starta", e)
            } finally {
                runCatching { rec.stop() }
                rec.release()
                socket?.close(1000, "stopp")
                socket = null
                open = false
            }
        }
    }

    private fun connect() {
        if (open) return
        socket?.cancel()
        socket = client.newWebSocket(Request.Builder().url(url).build(), object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) { open = true }
            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) { open = false }
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) { open = false }
        })
    }

    fun stop() {
        // Keep the cancelling job until its finally block has released AudioRecord.
        job?.cancel()
    }
}
