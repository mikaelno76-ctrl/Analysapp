package se.analysapp

import android.Manifest
import android.content.Intent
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
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import se.analysapp.live.Notifier
import se.analysapp.ui.MainScreen
import se.analysapp.ui.MainViewModel

class MainActivity : ComponentActivity() {

    private val viewModel: MainViewModel by viewModels()

    private val askNotifications =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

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
