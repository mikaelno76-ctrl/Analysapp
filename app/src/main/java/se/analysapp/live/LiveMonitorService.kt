package se.analysapp.live

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.os.Build
import android.os.IBinder
import android.provider.Settings
import android.widget.Toast
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject
import se.analysapp.BuildConfig
import se.analysapp.settings.AppSettings
import se.analysapp.settings.NotifyDelivery
import se.analysapp.ui.AnalysisController
import se.analysapp.ui.Connection
import java.util.Locale

/** Keeps the optional floating control ready, and streams audio only during confirmed analysis. */
class LiveMonitorService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private lateinit var socket: LiveSocket
    private lateinit var audio: AudioStreamer
    private lateinit var floating: FloatingControl
    private var streaming = false
    private var micReady = false
    private var lastNotification = ""
    private var lastErrorToast: String? = null
    private var lastOngoingUpdate = 0L

    override fun onCreate() {
        super.onCreate()
        alive = true
        AnalysisController.initialize(this)
        Notifier.ensureChannels(this)
        val ws = BuildConfig.PI_BASE_URL.replaceFirst("http", "ws")
        audio = AudioStreamer(this, ws + "/audio", scope)
        floating = FloatingControl(this) { mode ->
            if (!AnalysisController.audioLabVisible.value && !AnalysisController.state.value.busy) {
                if (mode == null) AnalysisController.stop(this)
                else runCatching {
                    startActivity(Intent(this, se.analysapp.MainActivity::class.java)
                        .setAction(se.analysapp.MainActivity.ACTION_START_CONSENT)
                        .putExtra("diagnostic", mode)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP))
                }.onFailure { Toast.makeText(this, "Öppna Analysapp för samtycke", Toast.LENGTH_LONG).show() }
            }
        }
        socket = LiveSocket(ws + "/ws", scope, { json -> scope.launch { handle(json) } }) { connected ->
            scope.launch { LiveRepository.setConnected(connected && streaming) }
        }
        goForeground()
        scope.launch {
            combine(AnalysisController.state, AppSettings.overlayEnabled, AppSettings.audioEnabled,
                AnalysisController.appVisible, AppSettings.notifyDelivery) { _, _, _, _, _ -> Unit }.collect { sync() }
        }
        scope.launch { AnalysisController.audioLabVisible.collect { sync() } }
        scope.launch {
            while (isActive) {
                AnalysisController.refresh()
                sync()
                delay(3_000)
            }
        }
    }

    /** Request microphone foreground type while MainActivity is visible, but do not record in standby. */
    private fun goForeground() {
        val want = AppSettings.audioEnabled.value && audio.hasPermission()
        val base = if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0
        val mic = if (want && Build.VERSION.SDK_INT >= 30) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0
        val n = Notifier.ongoing(this, "Analysapp", "Kontrollerar Pi:n…")
        try {
            ServiceCompat.startForeground(this, Notifier.ONGOING_ID, n, base or mic)
            micReady = want
        } catch (_: SecurityException) {
            // Android can restrict microphone access if foreground service was created in background.
            ServiceCompat.startForeground(this, Notifier.ONGOING_ID, n, base)
            micReady = false
        }
        lastNotification = ""
    }

    private fun sync() {
        val s = AnalysisController.state.value
        val overlayAllowed = AppSettings.overlayEnabled.value && Settings.canDrawOverlays(this)
        if (AppSettings.overlayEnabled.value && !overlayAllowed) AppSettings.setOverlayEnabled(this, false)
        if (overlayAllowed && !AnalysisController.appVisible.value && !AnalysisController.audioLabVisible.value && !s.localTestActive) {
            if (!floating.show(s)) {
                AppSettings.setOverlayEnabled(this, false)
                Toast.makeText(this, "Kunde inte visa flytande knapp", Toast.LENGTH_SHORT).show()
            }
        } else floating.hide()

        // No mic data before a successful start or after a confirmed stop.
        val active = s.running && s.connection == Connection.CONNECTED
        if (active && !streaming) {
            streaming = true
            socket.start()
        } else if (!active && streaming) {
            streaming = false
            socket.stop()
            LiveRepository.setConnected(false)
        }
        if (active && (!s.localTestActive || AnalysisController.appVisible.value) && AppSettings.audioEnabled.value && micReady && audio.hasPermission()) audio.start()
        else audio.stop()

        val title = when {
            s.busy -> "Analysapp · väntar"
            s.connection != Connection.CONNECTED -> "Analysapp · Pi-status okänd"
            s.running -> "Analys pågår"
            else -> "Analysknappen redo"
        }
        val detail = when {
            s.busy -> "Start/stopp skickas till Pi:n"
            s.connection != Connection.CONNECTED -> "Kontrollera USB-kopplingen"
            s.running && AppSettings.audioEnabled.value && !micReady -> "Bildanalys · öppna appen för mikrofon"
            s.running && s.speechRetentionActive -> "Talbuffert aktiv · sparas vid STOPP"
            s.running -> "Tryck på STOPP för att avsluta"
            else -> "Väntar på start · mikrofonen spelar inte in"
        }
        if (overlayAllowed && !AnalysisController.appVisible.value && !s.busy && s.isError &&
            s.message != null && s.message != lastErrorToast) {
            lastErrorToast = s.message
            Toast.makeText(this, s.message, Toast.LENGTH_SHORT).show()
        } else if (!s.isError) lastErrorToast = null
        val notification = "$title|$detail|${AppSettings.notifyDelivery.value}"
        if (notification != lastNotification) {
            lastNotification = notification
            Notifier.updateOngoing(this, title, detail)
        }
        if (!s.running && !s.busy && !AppSettings.overlayEnabled.value) stopSelf()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_AUDIO) goForeground()
        sync()
        return START_NOT_STICKY
    }

    private fun handle(json: JSONObject) {
        if (!streaming) return
        when (json.optString("type")) {
            "analysis" -> {
                val a = parseAnalysis(json)
                LiveRepository.setAnalysis(a)
                val now = System.currentTimeMillis()
                if (AppSettings.notifyDelivery.value == NotifyDelivery.PHONE &&
                    now - lastOngoingUpdate > 2_000 && !AnalysisController.state.value.busy) {
                    lastOngoingUpdate = now
                    val suffix = if (AppSettings.audioEnabled.value && !micReady) " · mikrofon ej aktiv" else if (AnalysisController.state.value.speechRetentionActive) " · talbuffert aktiv" else ""
                    Notifier.updateOngoing(this, "Analys pågår", summaryLine(a) + suffix)
                }
            }
            "event" -> {
                val e = parseEvent(json)
                LiveRepository.addEvent(e)
                Notifier.maybeNotify(this, e, AppSettings.notifyLevel.value)
                if (!e.replay && (e.kind == "stopped" || e.kind == "error")) scope.launch { AnalysisController.refresh() }
            }
        }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        floating.reposition()
    }

    override fun onDestroy() {
        alive = false
        floating.hide()
        audio.stop()
        socket.stop()
        scope.cancel()
        LiveRepository.setConnected(false)
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val ACTION_AUDIO = "se.analysapp.AUDIO_CHANGED"
        @Volatile var alive = false
            private set

        fun audioChanged(context: Context): Boolean = request(context, ACTION_AUDIO)
        fun start(context: Context): Boolean = request(context, null)
        private fun request(context: Context, action: String?): Boolean = runCatching {
            ContextCompat.startForegroundService(context, Intent(context, LiveMonitorService::class.java).setAction(action))
        }.isSuccess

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
