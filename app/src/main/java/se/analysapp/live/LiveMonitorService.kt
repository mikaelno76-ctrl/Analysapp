package se.analysapp.live

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import org.json.JSONObject
import se.analysapp.BuildConfig
import se.analysapp.settings.AppSettings
import java.util.Locale

/**
 * Förgrundstjänst som håller WebSocket-kopplingen till Pi:n öppen medan
 * analysen kör – även när appen är stängd eller skärmen släckt.
 * Den syns som en stillsam avisering ("Analys pågår") och stänger av sig
 * själv när Pi:n säger att analysen stoppats.
 */
class LiveMonitorService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private lateinit var socket: LiveSocket
    private lateinit var audio: AudioStreamer
    @Volatile private var lastOngoingUpdate = 0L

    override fun onCreate() {
        super.onCreate()
        AppSettings.load(this)
        Notifier.ensureChannels(this)
        audio = AudioStreamer(this, BuildConfig.PI_BASE_URL.replaceFirst("http", "ws") + "/audio", scope)
        goForeground()
        val wsUrl = BuildConfig.PI_BASE_URL.replaceFirst("http", "ws") + "/ws"
        socket = LiveSocket(wsUrl, scope, ::handle) { connected ->
            LiveRepository.setConnected(connected)
            if (!connected) Notifier.updateOngoing(this, "Analys pågår", "Väntar på Pi (USB)…")
        }
        socket.start()
        syncAudio()
    }

    /** Mikrofon-typen måste anges när tjänsten går i förgrunden (Android 14+). */
    private fun goForeground() {
        val wantMic = AppSettings.audioEnabled.value && audio.hasPermission()
        var type = 0
        if (Build.VERSION.SDK_INT >= 34) type = ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
        if (wantMic && Build.VERSION.SDK_INT >= 30) type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
        ServiceCompat.startForeground(
            this, Notifier.ONGOING_ID,
            Notifier.ongoing(this, "Analys pågår", if (wantMic) "Lyssnar och tittar…" else "Ansluter till Pi…"),
            type,
        )
    }

    private fun syncAudio() {
        if (AppSettings.audioEnabled.value && audio.hasPermission()) audio.start() else audio.stop()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> stopSelf()
            ACTION_AUDIO -> { goForeground(); syncAudio() }
        }
        return START_NOT_STICKY
    }

    private fun handle(json: JSONObject) {
        when (json.optString("type")) {
            "analysis" -> {
                val a = parseAnalysis(json)
                LiveRepository.setAnalysis(a)
                val now = System.currentTimeMillis()
                if (now - lastOngoingUpdate > 2_000) {
                    lastOngoingUpdate = now
                    Notifier.updateOngoing(this, "Analys pågår", summaryLine(a))
                }
            }
            "event" -> {
                val e = parseEvent(json)
                LiveRepository.addEvent(e)
                Notifier.maybeNotify(this, e, AppSettings.notifyLevel.value)
                if (!e.replay && (e.kind == "stopped" || e.kind == "error")) stopSelf()
            }
        }
    }

    override fun onDestroy() {
        audio.stop()
        socket.stop()
        scope.cancel()
        LiveRepository.setConnected(false)
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val ACTION_STOP = "se.analysapp.STOP_LIVE"
        private const val ACTION_AUDIO = "se.analysapp.AUDIO_CHANGED"

        /** Mikrofonen slogs på/av i appen – låt tjänsten följa efter (om den kör). */
        fun audioChanged(context: Context) = ContextCompat.startForegroundService(
            context, Intent(context, LiveMonitorService::class.java).setAction(ACTION_AUDIO))

        fun start(context: Context) =
            ContextCompat.startForegroundService(context, Intent(context, LiveMonitorService::class.java))

        fun stop(context: Context) {
            context.stopService(Intent(context, LiveMonitorService::class.java))
        }

        fun summaryLine(a: LiveAnalysis): String {
            if (a.kind == "thermal") {
                return "Värme ${fmt(a.heatLevel ?: 0.0)} (${a.heatTrend ?: "stabil"}) · ${a.peopleCount} värmekällor"
            }
            val g = a.group ?: return "${a.peopleCount} personer i bild"
            val sign = if (g.valence >= 0) "+" else ""
            return "Grupp: ${g.dominant} ($sign${fmt(g.valence)}, ${g.trend}) · ${a.peopleCount} pers."
        }

        private fun fmt(d: Double) = String.format(Locale("sv", "SE"), "%.2f", d)
    }
}
