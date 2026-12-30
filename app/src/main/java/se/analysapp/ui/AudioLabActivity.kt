package se.analysapp.ui

import android.Manifest
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.Call
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import se.analysapp.BuildConfig
import java.io.ByteArrayOutputStream
import java.util.Locale
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

class AudioLabActivity : ComponentActivity() {
    private var consent by mutableStateOf(false)
    private var recording by mutableStateOf(false)
    private var busy by mutableStateOf(false)
    private var seconds by mutableIntStateOf(0)
    private var expected by mutableIntStateOf(0)
    private var threshold by mutableFloatStateOf(.7f)
    private var hailo by mutableStateOf(true)
    private var message by mutableStateOf("")
    private var result by mutableStateOf<JSONObject?>(null)
    private val capture = AtomicBoolean(false)
    private val discard = AtomicBoolean(false)
    @Volatile private var request: Call? = null
    private val client = OkHttpClient.Builder().callTimeout(260, TimeUnit.SECONDS)
        .readTimeout(250, TimeUnit.SECONDS).build()
    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted && consent && !busy) begin() else message = "Mikrofonbehörighet behövs."
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.fillMaxSize().systemBarsPadding().verticalScroll(rememberScrollState()).padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(14.dp)) {
                        Text("Ljudlabb", style = MaterialTheme.typography.headlineMedium)
                        Text("Frivilligt test: vem talar när? Inga namn, ansiktsbilder eller molnanrop. Ljudet skickas till Pi:n först vid stopp, och sparas inte som ljudfil efter analysen.")
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Checkbox(checked = consent, enabled = !busy, onCheckedChange = { consent = it })
                            Text("Alla deltagare vet om och godkänner testet.")
                        }
                        Text(if (expected == 0) "Antal talare: automatiskt" else "Förväntat antal: $expected")
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(onClick = { expected = (expected-1).coerceAtLeast(0) }, enabled = !busy && expected>0) { Text("−") }
                            OutlinedButton(onClick = { expected = (expected+1).coerceAtMost(8) }, enabled = !busy && expected<8) { Text("+") }
                        }
                        Text("Klustringsgräns: ${String.format(Locale.US, "%.2f", threshold)} (högre = färre talargrupper)")
                        Slider(value = threshold, onValueChange = { threshold = it }, valueRange = 0.3f..0.9f, enabled = !busy)
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Switch(checked = hailo, onCheckedChange = { hailo = it }, enabled = !busy)
                            Spacer(Modifier.width(10.dp)); Text("Ljudhändelser på Hailo (experimentellt)")
                        }
                        Button(onClick = {
                            if (recording) capture.set(false)
                            else if (ContextCompat.checkSelfPermission(this@AudioLabActivity, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) begin()
                            else permission.launch(Manifest.permission.RECORD_AUDIO)
                        }, enabled = consent && (!busy || recording), modifier = Modifier.fillMaxWidth()) {
                            Text(if (recording) "STOPP – analysera" else if (busy) "Analyserar på Pi:n…" else "STARTA LJUDTEST")
                        }
                        if (recording) Text("● INSPELNING $seconds / 120 s", color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.titleLarge)
                        if (busy && !recording) LinearProgressIndicator(Modifier.fillMaxWidth())
                        if (message.isNotBlank()) Text(message)
                        result?.let { LabResult(it) }
                        OutlinedButton(onClick = { result = null; message = "" }, enabled = !busy && result != null) { Text("Rensa resultat") }
                        OutlinedButton(onClick = { finish() }) { Text("Tillbaka") }
                    }
                }
            }
        }
    }

    @Suppress("MissingPermission")
    private fun begin() {
        if (!consent || busy || AnalysisController.state.value.running) return
        val wanted = expected
        val limit = String.format(Locale.US, "%.3f", threshold)
        val sounds = hailo
        discard.set(false); capture.set(true); recording = true; busy = true
        result = null; seconds = 0; message = ""
        lifecycleScope.launch {
            try {
                val pcm = withContext(Dispatchers.IO) {
                    val size = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
                    check(size > 0) { "Mikrofonen stöder inte 16 kHz PCM." }
                    val recorder = AudioRecord(MediaRecorder.AudioSource.MIC, 16000, AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT, maxOf(size, 6400))
                    val out = ByteArrayOutputStream()
                    try {
                        check(recorder.state == AudioRecord.STATE_INITIALIZED) { "Mikrofonen kunde inte startas." }
                        recorder.startRecording()
                        check(recorder.recordingState == AudioRecord.RECORDSTATE_RECORDING) { "Mikrofonen kunde inte startas." }
                        val buf = ByteArray(3200)
                        val max = 120*32000
                        var last = -1
                        while (capture.get() && out.size() < max) {
                            val n = recorder.read(buf, 0, minOf(buf.size, max-out.size()))
                            check(n > 0) { "Mikrofonen avbröts." }
                            out.write(buf, 0, n)
                            val s = out.size()/32000
                            if (s != last) { last = s; withContext(Dispatchers.Main) { seconds = s } }
                        }
                        out.toByteArray()
                    } finally {
                        runCatching { recorder.stop() }; recorder.release()
                    }
                }
                recording = false
                if (discard.get()) { pcm.fill(0); return@launch }
                if (pcm.size < 64000) { pcm.fill(0); message = "Spela in minst två sekunder."; return@launch }
                message = "Lokal bearbetning – detta kan ta ett par minuter."
                val answer = withContext(Dispatchers.IO) {
                    val req = Request.Builder().url("${BuildConfig.PI_BASE_URL}/audio-lab/analyze?expected=$wanted&threshold=$limit&hailo=$sounds")
                        .header("X-Audio-Lab-Consent", "yes").post(pcm.toRequestBody("application/octet-stream".toMediaType())).build()
                    val call = client.newCall(req)
                    request = call
                    try {
                        if (discard.get()) call.cancel()
                        call.execute().use { response ->
                            val body = response.body?.string().orEmpty()
                            if (!response.isSuccessful) error(runCatching { JSONObject(body).getString("detail") }.getOrDefault("Pi-fel ${response.code}"))
                            JSONObject(body)
                        }
                    } finally { request = null; pcm.fill(0) }
                }
                if (!discard.get()) { result = answer; message = "Analys klar." }
            } catch (e: Exception) {
                if (!discard.get()) message = e.message ?: "Ljudtestet misslyckades."
            } finally {
                capture.set(false); recording = false; busy = false; consent = false
            }
        }
    }

    override fun onStart() {
        super.onStart()
        AnalysisController.audioLabVisible.value = true
    }

    override fun onStop() {
        AnalysisController.audioLabVisible.value = false
        discard.set(true); capture.set(false); request?.cancel(); consent = false
        super.onStop()
    }
}

@Composable
private fun LabResult(r: JSONObject) {
    val segments = r.optJSONArray("segments")
    val speakers = r.optJSONArray("speakers")
    val sounds = r.optJSONArray("sounds")
    SelectionContainer {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("Resultat", style = MaterialTheme.typography.titleLarge)
            Text("${speakers?.length() ?: 0} uppskattade talare · ${r.optDouble("duration")} s ljud · ${r.optDouble("processing_s")} s bearbetning")
            Text("Uppskattat överlapp: ${r.optDouble("overlap_seconds")} s. Noll utesluter inte överlappande tal.")
            Text("Akustiska mått (endast segment utan upptäckt överlapp)", style = MaterialTheme.typography.titleMedium)
            for (i in 0 until (speakers?.length() ?: 0)) {
                val s = speakers!!.getJSONObject(i)
                fun metric(key: String) = if (s.isNull(key)) "–" else s.optString(key)
                Text("Talare ${s.optInt("speaker")}: ${metric("exclusive_seconds")} s · ${metric("pitch_hz")} Hz · ${metric("energy_db")} dBFS · tempoindikator ${metric("rate")}/s")
            }
            r.optJSONObject("prosody_diagnostics")?.let { ProsodyDiagnostics(it) }
            Text("Talartidslinje", style = MaterialTheme.typography.titleMedium)
            for (i in 0 until (segments?.length() ?: 0)) {
                val s = segments!!.getJSONObject(i)
                Text("${s.optDouble("start")}–${s.optDouble("end")} s  ·  Talare ${s.optInt("speaker")}")
            }
            Text("Ljudhändelser: ${r.optString("sound_status")}", style = MaterialTheme.typography.titleMedium)
            for (i in 0 until (sounds?.length() ?: 0)) {
                val s = sounds!!.getJSONObject(i)
                Text("${s.optDouble("at")} s  ·  ${s.optString("label")}")
            }
            Text("Talarnummer gäller endast detta test. Värdena beskriver akustik, inte avsikt eller känslotillstånd.")
        }
    }
}
