package se.analysapp

import android.Manifest
import android.app.AlertDialog
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.getValue
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import se.analysapp.live.Notifier
import se.analysapp.live.LiveMonitorService
import se.analysapp.settings.AppSettings
import se.analysapp.ui.AnalysisController
import se.analysapp.ui.MainScreen
import se.analysapp.ui.MainViewModel

class MainActivity : ComponentActivity() {

    private val viewModel: MainViewModel by viewModels()

    companion object { const val ACTION_START_CONSENT = "se.analysapp.START_CONSENT" }
    private var consentDialog: AlertDialog? = null
    private var pendingStart: Boolean? = null

    private fun requestConsent(diagnostic: Boolean) {
        val s = AnalysisController.state.value
        if (s.running || s.busy || consentDialog?.isShowing == true) return
        val mode = if (diagnostic) "lokal diagnostik (forskningsläge)" else "vanlig analys"
        val processing = if (diagnostic) "Ingen moln-AI i diagnostikläget." else "Vanlig analys kan använda molntjänster enligt dina inställningar."
        consentDialog = AlertDialog.Builder(this)
            .setTitle("Är alla med på analysen?")
            .setMessage("Har alla deltagare informerats om kamera, mikrofon, analys och mätloggar och frivilligt godkänt $mode? $processing Starta endast när bilen står still.")
            .setNegativeButton("Nej", null)
            .setPositiveButton("Ja, alla godkänner") { _, _ ->
                consentDialog = AlertDialog.Builder(this)
                    .setTitle("Spara tal efter sessionen?")
                    .setMessage("Godkänner alla även att upp till de senaste tre minuternas mikrofonljud och lokalt transkriberad text sparas på Pi? Filerna hämtas lokalt på Pi och följer ordinarie loggarnas lagringstid. Nej betyder analys utan denna extra lagring.")
                    .setNegativeButton("Nej – spara inte") { _, _ -> AnalysisController.startConfirmed(this, diagnostic, false) }
                    .setPositiveButton("Ja, alla godkänner") { _, _ -> AnalysisController.startConfirmed(this, diagnostic, true) }
                    .create()
                consentDialog?.show()
            }.create()
        consentDialog?.show()
    }

    private fun consumeStartIntent(intent: Intent?) {
        if (intent?.action == ACTION_START_CONSENT) {
            pendingStart = intent.getBooleanExtra("diagnostic", false)
            intent.action = null
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        consumeStartIntent(intent)
        if (AnalysisController.appVisible.value) {
            pendingStart?.let { pendingStart = null; requestConsent(it) }
        }
    }

    private var requestingOverlay = false

    private val askOverlay = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        requestingOverlay = false
        if (Settings.canDrawOverlays(this)) enableOverlay()
        else Toast.makeText(this, "Ge Analysapp behörighet att visas över andra appar", Toast.LENGTH_LONG).show()
    }

    private fun enableOverlay() {
        AppSettings.setOverlayEnabled(this, true)
        val ok = if (LiveMonitorService.alive) LiveMonitorService.audioChanged(this) else LiveMonitorService.start(this)
        if (!ok) {
            AppSettings.setOverlayEnabled(this, false)
            Toast.makeText(this, "Kunde inte starta flytande knapp", Toast.LENGTH_LONG).show()
        }
    }

    private fun onOverlayToggle(on: Boolean) {
        if (!on) {
            AppSettings.setOverlayEnabled(this, false)
            return
        }
        if (Settings.canDrawOverlays(this)) enableOverlay()
        else if (!requestingOverlay) {
            requestingOverlay = true
            runCatching {
                askOverlay.launch(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
            }.onFailure {
                requestingOverlay = false
                Toast.makeText(this, "Öppna Inställningar → Visa över andra appar", Toast.LENGTH_LONG).show()
            }
        }
    }

    private var pendingWatchTest = false
    private val askNotifications =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            if (pendingWatchTest) {
                pendingWatchTest = false
                if (granted) scheduleWatchTest()
                else Toast.makeText(this, "Aviseringar måste tillåtas för klocktestet", Toast.LENGTH_LONG).show()
            }
        }

    private fun onWatchTest() {
        if (Build.VERSION.SDK_INT >= 33 && !Notifier.canPost(this)) {
            pendingWatchTest = true
            askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else scheduleWatchTest()
    }

    private fun scheduleWatchTest() {
        val app = applicationContext
        Toast.makeText(this, "Test skickas om 3 sekunder. Byt gärna app.", Toast.LENGTH_SHORT).show()
        Handler(Looper.getMainLooper()).postDelayed({
            if (!Notifier.testWatch(app)) {
                Toast.makeText(app, "Klocktest blockerat – kontrollera Androids aviseringar", Toast.LENGTH_LONG).show()
            }
        }, 3_000)
    }

    private val askMicrophone =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            viewModel.setAudioEnabled(granted)
        }

    private fun onAudioToggle(on: Boolean) {
        if (!on) return viewModel.setAudioEnabled(false)
        val granted = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
        if (granted) viewModel.setAudioEnabled(true) else askMicrophone.launch(Manifest.permission.RECORD_AUDIO)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        AnalysisController.initialize(this)
        consumeStartIntent(intent)
        Notifier.ensureChannels(this)
        if (Build.VERSION.SDK_INT >= 33 && !Notifier.canPost(this)) {
            askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                val state by viewModel.state.collectAsStateWithLifecycle()
                val live by viewModel.live.collectAsStateWithLifecycle()
                val events by viewModel.events.collectAsStateWithLifecycle()
                val notifyLevel by viewModel.notifyLevel.collectAsStateWithLifecycle()
                val notifyDelivery by viewModel.notifyDelivery.collectAsStateWithLifecycle()
                val audioEnabled by viewModel.audioEnabled.collectAsStateWithLifecycle()
                val attractionEnabled by viewModel.attractionEnabled.collectAsStateWithLifecycle()
                val overlayEnabled by viewModel.overlayEnabled.collectAsStateWithLifecycle()
                MainScreen(
                    state = state,
                    live = live,
                    events = events,
                    notifyLevel = notifyLevel,
                    onCamera = viewModel::selectCamera,
                    onMode = viewModel::selectMode,
                    onSelectProfile = viewModel::selectProfile,
                    onNewProfile = viewModel::newProfile,
                    onUpdateProfile = viewModel::updateProfile,
                    onDeleteProfile = viewModel::deleteProfile,
                    onStartStop = { if (state.running) viewModel.stopAnalysis() else requestConsent(false) },
                    onDiagnosticStart = { requestConsent(true) },
                    onDiscardSpeech = viewModel::discardSpeechAndStop,
                    onNotifyLevel = viewModel::setNotifyLevel,
                    notifyDelivery = notifyDelivery,
                    onNotifyDelivery = viewModel::setNotifyDelivery,
                    onWatchTest = ::onWatchTest,
                    onOpenAudioLab = { startActivity(Intent(this, se.analysapp.ui.AudioLabActivity::class.java)) },
                    onOpenLogs = { openInBrowser("/logs") },
                    onOpenPreview = { openInBrowser("/preview.jpg") },
                    audioEnabled = audioEnabled,
                    onAudio = ::onAudioToggle,
                    attractionEnabled = attractionEnabled,
                    onAttraction = viewModel::setAttractionEnabled,
                    onConversation = viewModel::setConversation,
                    onPets = viewModel::setPets,
                    overlayEnabled = overlayEnabled,
                    onOverlay = ::onOverlayToggle,
                    onEnroll = viewModel::enroll,
                    onForgetMe = viewModel::forgetMe,
                )
            }
        }
    }

    /** Telefonens webbläsare når Pi:n på samma adress tack vare adb reverse. */
    private fun openInBrowser(path: String) {
        runCatching {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(BuildConfig.PI_BASE_URL + path)))
        }
    }

    override fun onStart() {
        super.onStart()
        AnalysisController.appVisible.value = true
        viewModel.startPolling()
    }

    override fun onResume() {
        super.onResume()
        pendingStart?.let { pendingStart = null; requestConsent(it) }
        if (AppSettings.overlayEnabled.value && !Settings.canDrawOverlays(this)) {
            AppSettings.setOverlayEnabled(this, false)
        }
        // Reacquire microphone foreground capability from a visible activity if needed.
        if (LiveMonitorService.alive) LiveMonitorService.audioChanged(this)
        else if (AppSettings.overlayEnabled.value) enableOverlay()
    }

    override fun onStop() {
        consentDialog?.dismiss()
        pendingStart = null
        AnalysisController.appVisible.value = false
        AnalysisController.leaveLocalTest()
        super.onStop()
        viewModel.stopPolling()
    }
}
