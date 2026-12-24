package se.analysapp

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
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
import se.analysapp.ui.MainScreen
import se.analysapp.ui.MainViewModel

class MainActivity : ComponentActivity() {

    private val viewModel: MainViewModel by viewModels()

    private val askNotifications =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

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
                val audioEnabled by viewModel.audioEnabled.collectAsStateWithLifecycle()
                val attractionEnabled by viewModel.attractionEnabled.collectAsStateWithLifecycle()
                MainScreen(
                    state = state,
                    live = live,
                    events = events,
                    notifyLevel = notifyLevel,
                    onCamera = viewModel::selectCamera,
                    onMode = viewModel::selectMode,
                    onStartStop = viewModel::toggleStartStop,
                    onNotifyLevel = viewModel::setNotifyLevel,
                    onOpenLogs = { openInBrowser("/logs") },
                    onOpenPreview = { openInBrowser("/preview.jpg") },
                    audioEnabled = audioEnabled,
                    onAudio = ::onAudioToggle,
                    attractionEnabled = attractionEnabled,
                    onAttraction = viewModel::setAttractionEnabled,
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
        viewModel.startPolling()
    }

    override fun onStop() {
        super.onStop()
        viewModel.stopPolling()
    }
}
