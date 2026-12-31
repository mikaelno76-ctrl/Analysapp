package se.analysapp.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import se.analysapp.live.LiveAnalysis
import se.analysapp.live.PersonMood
import se.analysapp.live.PiEvent
import se.analysapp.model.AnalysisMode
import se.analysapp.model.CameraSource
import se.analysapp.model.RoomProfile
import se.analysapp.settings.NotifyLevel
import se.analysapp.settings.NotifyDelivery
import java.util.Locale

private val Green = Color(0xFF2ECC71)
private val Red = Color(0xFFE74C3C)
private val Amber = Color(0xFFF1C40F)
private val Accent = Color(0xFF3D8BFF)
private val Card = Color(0xFF1B1F26)
private val Muted = Color(0xFF9AA3AF)

@Composable
fun MainScreen(
    state: UiState,
    live: LiveAnalysis?,
    events: List<PiEvent>,
    notifyLevel: NotifyLevel,
    onCamera: (CameraSource) -> Unit,
    onMode: (AnalysisMode) -> Unit,
    onSelectProfile: (String?) -> Unit,
    onNewProfile: () -> Unit,
    onUpdateProfile: (RoomProfile) -> Unit,
    onDeleteProfile: () -> Unit,
    onStartStop: () -> Unit,
    onDiagnosticStart: () -> Unit,
    onDiscardSpeech: () -> Unit,
    onNotifyLevel: (NotifyLevel) -> Unit,
    notifyDelivery: NotifyDelivery,
    onNotifyDelivery: (NotifyDelivery) -> Unit,
    onWatchTest: () -> Unit,
    onOpenAudioLab: () -> Unit,
    onOpenLogs: () -> Unit,
    onOpenPreview: () -> Unit,
    audioEnabled: Boolean,
    onAudio: (Boolean) -> Unit,
    attractionEnabled: Boolean,
    onAttraction: (Boolean) -> Unit,
    onConversation: (Boolean) -> Unit,
    onPets: (Boolean) -> Unit,
    overlayEnabled: Boolean,
    onOverlay: (Boolean) -> Unit,
    onEnroll: (String) -> Unit,
    onForgetMe: () -> Unit,
) {
    // Val kan inte ändras medan analysen kör – stoppa först.
    val locked = state.running || state.busy

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFF111418))
            .systemBarsPadding()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(20.dp),
    ) {
        StatusBar(state)

        if (state.localTestSupported) {
            Text("Diagnostik är ett lokalt forskningsläge (openSMILE om aktiverat). " +
                "Avslutas om appen lämnas. Ingen moln-AI. Separat fråga om tal ska sparas.",
                color = Muted, fontSize = 13.sp)
            if (state.cameraOffSupported || state.camera == CameraSource.OFF) {
                SelectRow(title = "Kamera av – bara ljud", subtitle = if (state.camera == CameraSource.OFF) "Valt; välj Diagnosstart. Välj kamerakälla nedan för att slå på bild igen." else "Ingen videoenhet öppnas. Samma detaljerade ljudlogg.",
                    selected = state.camera == CameraSource.OFF, enabled = !locked && state.cameraOffSupported,
                    onClick = { onCamera(CameraSource.OFF) })
            }
            if (state.localTestActive) Text("● HELHETSTEST PÅGÅR", color = Red, fontWeight = FontWeight.Bold)
        }
        StartStopButton(
            running = state.running,
            busy = state.busy,
            enabled = state.connection == Connection.CONNECTED && !state.busy,
            onClick = onStartStop,
        )

        if (!state.running && state.localTestSupported) {
            OutlinedButton(onClick = onDiagnosticStart, enabled = !locked && state.connection == Connection.CONNECTED,
                modifier = Modifier.fillMaxWidth()) { Text("START DIAGNOSLÄGE") }
        }

        if (state.running && state.speechRetentionActive) {
            Text("● TALBUFFERT AKTIV – sparas vid STOPP", color = Red, fontWeight = FontWeight.Bold)
            OutlinedButton(onClick = onDiscardSpeech, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) { Text("STOPP UTAN ATT SPARA TALET") }
        }

        if (state.running && live != null) {
            LivePanel(live)
        }

        state.message?.let {
            Text(
                it,
                color = if (state.isError) Red else Muted,
                fontSize = 14.sp,
                modifier = Modifier.fillMaxWidth(),
            )
        }

        OutlinedButton(onClick = onOpenAudioLab, enabled = !locked && state.connection == Connection.CONNECTED, modifier = Modifier.fillMaxWidth()) {
            Text("Ljudlabb – frivilligt grupptest")
        }

        Section("Rumskonfiguration") {
            ProfileControls(state, locked, onSelectProfile, onNewProfile, onUpdateProfile, onDeleteProfile)
            if (state.selectedProfile == null) {
                AnalysisMode.entries.forEach { mode ->
                    ModeButton(mode = mode, selected = mode == state.mode, enabled = !locked,
                        onClick = { onMode(mode) })
                }
            }
        }

        Section("Kamerakälla") {
            CameraSource.entries.filter { it != CameraSource.OFF }.forEach { cam ->
                SelectRow(title = cam.label, subtitle = cam.description,
                    selected = cam == state.camera, enabled = !locked, onClick = { onCamera(cam) })
            }
        }

        if (events.isNotEmpty()) {
            Section("Händelser") {
                events.take(6).forEach { EventRow(it) }
            }
        }

        Section("Flytande knapp") {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp))
                    .background(Card).padding(horizontal = 14.dp, vertical = 10.dp),
            ) {
                Column(Modifier.weight(1f)) {
                    Text("Start/stopp över andra appar", color = Color.White, fontSize = 17.sp)
                    Text(
                        if (overlayEnabled) "På – visas när du lämnar Analysapp" else "Av",
                        color = Muted, fontSize = 13.sp,
                    )
                }
                Switch(checked = overlayEnabled, onCheckedChange = onOverlay)
            }
            Text("START eller DIAGNOS öppnar samtyckesfrågor. STOPP avslutar direkt. Dra knappen för att flytta den. " +
                "Använder valda kamera- och analysinställningar. Mikrofonen spelar inte in i vänteläget.",
                color = Muted, fontSize = 13.sp)
        }

        Section("Ljud") {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(12.dp))
                    .background(Card)
                    .padding(horizontal = 14.dp, vertical = 10.dp),
            ) {
                Column(Modifier.weight(1f)) {
                    Text("Lyssna med mikrofonen", color = Color.White, fontSize = 17.sp)
                    Text(
                        when {
                            !audioEnabled -> "Av – bara bild analyseras"
                            !state.running -> "Startar med analysen"
                            state.audioReceiving && state.asrReady -> "Tar emot ljud · tal till text klar"
                            state.audioReceiving -> "Tar emot ljud · tal till text laddar…"
                            else -> "Ansluter mikrofonen…"
                        },
                        color = Muted, fontSize = 13.sp,
                    )
                }
                Switch(checked = audioEnabled, onCheckedChange = onAudio)
            }
            Text("Pi:n försöker skilja röster åt lokalt i individuella lägen. Tillfälliga röstprofiler " +
                "raderas när sessionen avslutas. Använd med informerade deltagare. Hela meningar sparas inte.",
                color = Muted, fontSize = 13.sp)
            if (audioEnabled && state.languageAuto != null) {
                Text(if (state.languageAuto == true) {
                    if (state.running && state.languageMessage.isNotBlank()) state.languageMessage
                    else "Automatisk språkigenkänning · språkbyten syns i rapporten"
                } else "Talmodellen är låst till ett språk på Pi:n", color = Muted, fontSize = 13.sp)
            }
            if (audioEnabled && state.diarizationAvailable == false) {
                Text("Röstseparering är inte tillgänglig på Pi:n; kontrollera röstmodellen eller konfigurationen.",
                    color = Amber, fontSize = 13.sp)
            }
        }

        Section("Experimentellt") {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(12.dp))
                    .background(Card)
                    .padding(horizontal = 14.dp, vertical = 10.dp),
            ) {
                Column(Modifier.weight(1f)) {
                    Text("Intresseanalys (experimentell)", color = Color.White, fontSize = 17.sp)
                    Text(
                        "Positiva ansiktsuttryck – ingen mätning av attraktion",
                        color = Muted, fontSize = 13.sp,
                    )
                }
                Switch(checked = attractionEnabled, onCheckedChange = onAttraction, enabled = !locked)
            }
            Text(
                "Visar valens och modellens klassning som glad i sessionsrapporten. " +
                    "Säger inget säkert om intresse eller samtycke. Använd med informerade deltagare. " +
                    "Ändras före start; inget individunderlag i publik- eller värmeläge.",
                color = Muted, fontSize = 13.sp,
            )
        }

        Section("AI-samtalsminne") {
            val available = state.conversationAvailable == true && audioEnabled &&
                state.mode != AnalysisMode.LARGE_GROUP
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                Text(if (state.running) "Det här samtalet" else "Bara nästa samtal",
                    modifier = Modifier.weight(1f), color = Color.White, fontSize = 17.sp)
                Switch(
                    checked = if (state.running) state.conversationActive else state.conversationNext,
                    onCheckedChange = onConversation,
                    enabled = !locked && (available || state.conversationNext),
                )
            }
            Text("Aktivera med allas samtycke. Upp till tre minuters repliker och tillfälliga " +
                "röstetiketter skickas som text till moln-AI, även vid avslut. Inget ljud eller " +
                "bilder skickas till AI i detta läge. Gäller även start med flytknappen.",
                color = Muted, fontSize = 13.sp)
            Text("Rapporten jämför språk, ton och ansiktsuttryck över tid. Slå även på " +
                "intresseanalys för personliga följdfrågor, inbjudningar och gränser.",
                color = Muted, fontSize = 13.sp)
            val note = when {
                state.connection != Connection.CONNECTED -> "Väntar på kontakt med Pi:n"
                state.conversationAvailable == null -> "Uppdatera Pi:n för att använda samtalsminnet"
                !audioEnabled -> "Slå på ljud för att analysera tal"
                state.mode == AnalysisMode.LARGE_GROUP -> "Välj Dialog eller Möte"
                !state.cloudEnabled || state.conversationAvailable != true -> "Kontrollera molnnyckel och ljud på Pi:n"
                state.conversationActive && !state.asrReady -> "Väntar på tal till text"
                state.conversationActive -> state.conversationMessage
                else -> "Högst 30 textfrågor per samtal inom Pi:ns dygnsgräns"
            }
            Text(note, color = if (state.conversationActive) Green else Muted, fontSize = 13.sp)
        }

        Section("Husdjur (experimentellt)") {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                Text("Hundar och katter", modifier = Modifier.weight(1f), color = Color.White, fontSize = 17.sp)
                Switch(
                    checked = if (state.running) state.petsActive else state.petsNext,
                    onCheckedChange = onPets,
                    enabled = !locked && ((state.petsAvailable == true && state.camera != CameraSource.THERMAL && state.camera != CameraSource.OFF) || state.petsNext),
                )
            }
            val note = when {
                state.petsAvailable == null -> "Uppdatera Pi:n"
                state.petsAvailable == false -> "Installera husdjursmodellen på Pi:n"
                state.camera == CameraSource.THERMAL || state.camera == CameraSource.OFF -> "Kräver vanlig kamera"
                state.petsActive -> state.petsMessage
                else -> "Gäller nästa session"
            }
            Text(note, color = Muted, fontSize = 13.sp)
            Text("Lokala bildobservationer av närvaro och förändrad position i bild. " +
                "Inga slutsatser om känslor eller djurläten.", color = Muted, fontSize = 13.sp)
        }

        Section("Jag") {
            Text(
                buildString {
                    append(if (state.faceEnrolled) "Ansikte ✓" else "Ansikte –")
                    append("   ")
                    append(if (state.voiceEnrolled) "Röst ✓" else "Röst –")
                },
                color = Color.White, fontSize = 16.sp,
            )
            val collecting = state.enroll?.collecting
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(
                    onClick = { onEnroll("face") },
                    enabled = state.running && collecting == null,
                ) { Text("Lär in ansikte") }
                OutlinedButton(
                    onClick = { onEnroll("voice") },
                    enabled = state.running && audioEnabled && collecting == null,
                ) { Text("Lär in röst") }
            }
            state.enroll?.let { e ->
                if (e.collecting != null) {
                    LinearProgressIndicator(progress = { e.progress.toFloat() }, modifier = Modifier.fillMaxWidth())
                }
                if (e.message.isNotBlank()) Text(e.message, color = if (e.collecting != null) Amber else Muted, fontSize = 14.sp)
            }
            Text(
                "Ansikte: starta analysen och titta in i kameran ensam i 4 s. " +
                    "Röst: slå på mikrofonen och prata i 10 s. Profilen sparas bara på Pi:n.",
                color = Muted, fontSize = 13.sp,
            )
            if (state.faceEnrolled || state.voiceEnrolled) {
                TextButton(onClick = onForgetMe) { Text("Glöm mig", color = Red) }
            }
        }

        Section("Aviseringar") {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                NotifyLevel.entries.forEach { level ->
                    FilterChip(
                        selected = level == notifyLevel,
                        onClick = { onNotifyLevel(level) },
                        label = { Text(level.label) },
                    )
                }
            }
            Text(notifyLevel.description, color = Muted, fontSize = 13.sp)
            HorizontalDivider(color = Color(0xFF2A2F37))
            Text("Visning", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Medium)
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                NotifyDelivery.entries.forEach { delivery ->
                    FilterChip(
                        selected = delivery == notifyDelivery,
                        onClick = { onNotifyDelivery(delivery) },
                        label = { Text(delivery.label) },
                    )
                }
            }
            Text(notifyDelivery.description, color = Muted, fontSize = 13.sp)
            if (notifyDelivery != NotifyDelivery.PHONE) {
                Text("Tillåt Analysapp i Garmin Connect eller klockans app. Ställ vibration på klockan, " +
                    "inte i telefonen. Prova Klocka + om inget kommer fram. Android kan fortfarande visa " +
                    "en tyst avisering för bakgrundstjänsten.",
                    color = Muted, fontSize = 13.sp)
                OutlinedButton(onClick = onWatchTest) { Text("Testa klockavisering") }
            }
        }

        Section("Loggar och bild") {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = onOpenLogs, enabled = state.connection == Connection.CONNECTED) {
                    Text("Öppna loggar")
                }
                OutlinedButton(
                    onClick = onOpenPreview,
                    enabled = state.connection == Connection.CONNECTED && state.running,
                ) { Text("Senaste bild") }
            }
            Text("Öppnas i webbläsaren. Där finns sessions.csv som går att öppna i Excel.", color = Muted, fontSize = 13.sp)
        }
    }
}

// ------------------------------------------------------------------ status

@Composable
private fun StatusBar(state: UiState) {
    val (color, text) = when (state.connection) {
        Connection.CONNECTED -> Green to "Ansluten till Pi"
        Connection.DISCONNECTED -> Red to "Ej ansluten via USB"
        Connection.CHECKING -> Amber to "Söker Pi…"
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(Card)
            .padding(16.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(22.dp).clip(CircleShape).background(color))
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Text(text, color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.SemiBold)
            if (state.connection == Connection.CONNECTED) {
                Text(
                    if (state.running) "Analys pågår" else "Redo",
                    color = if (state.running) Green else Muted,
                    fontSize = 14.sp,
                )
                val details = buildList {
                    state.detector?.let { add(if (it.startsWith("hailo")) "Hailo-8" else "CPU ($it)") }
                    add(if (state.cloudEnabled) "moln-AI på (${state.cloudCallsToday} idag)" else "moln-AI av")
                }
                Text(details.joinToString(" · "), color = Muted, fontSize = 12.sp)
            }
        }
    }
}

// --------------------------------------------------------------- live-panel

@Composable
private fun LivePanel(a: LiveAnalysis) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(Card)
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (a.kind == "thermal") {
            Text("Värmebild", color = Muted, fontSize = 13.sp)
            Text(
                "Värmenivå ${fmt(a.heatLevel ?: 0.0)}",
                color = Color.White, fontSize = 26.sp, fontWeight = FontWeight.Bold,
            )
            Text("${a.peopleCount} värmekällor · ${a.heatTrend ?: "stabil"}", color = Muted, fontSize = 14.sp)
            AudioRows(a)
            return@Column
        }

        if (a.liveAcoustic != null) {
            Text("Lokalt helhetstest", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 20.sp)
            if (a.kind == "audio") Text("Kamera av · endast ljudanalys", color = Muted)
            else {
                Text("${a.peopleCount} synliga bildspår · ${fmt(a.fps)} fps", color = Muted)
                if (a.peopleCount == 0) Text("Inga ansikten syns – ljudanalysen fortsätter", color = Amber)
                else Text(a.persons.joinToString(" · ") { it.label }, color = Muted)
            }
            a.diagnostics?.let { d ->
                fun value(k: String) = if (d.isNull(k)) "–" else d.optString(k)
                val cameraState = if (!d.optBoolean("frame_present")) "bild saknas" else if (d.optBoolean("dark_frame")) "mörk bild" else "bild finns"
                if (a.kind != "audio") Text("Kamera: $cameraState · medelpixel ${value("mean_pixel")}/255", color = Muted)
                Text("CPU ${value("cpu_pct")}% · temperatur ${value("thermal_zone0_c")} °C", color = Muted)
            }
            var expanded by remember { mutableStateOf(false) }
            val info = a.liveAcoustic
            Text(info.optString("status"), color = Color.White)
            Text("Färdiga fönster: ${info.optInt("completed")} · överhoppade: ${info.optInt("dropped")} · fel: ${info.optInt("failed")} · kö: ${info.optInt("pending")}", color = Muted)
            info.optJSONObject("latest")?.let { w ->
                Text("Senaste 20 s: ${w.optInt("speakers")} talargrupper · uppskattat överlapp ${w.optDouble("overlap_s")} s", color = Color.White)
                Text("Ljudmodell: ${w.optString("sound_status")} · ${w.optDouble("processing_s")} s beräkning", color = Muted)
                TextButton(onClick = { expanded = !expanded }) {
                    Text(if (expanded) "Dölj modelldetaljer" else "Visa modelldetaljer")
                }
                if (expanded) {
                    AudioRows(a)
                    w.optJSONObject("prosody_diagnostics")?.let { ProsodyDiagnostics(it) }
                }
                val sounds = w.optJSONObject("sounds")
                if (sounds != null) Text(sounds.keys().asSequence().joinToString(" · ") { k -> "$k (${sounds.optInt(k)})" }, color = Muted)
            }
            Text("Talargrupper i 20 s-fönster och löpande röst-ID är separata uppskattningar. Ingen översättning av djurs läten.", color = Muted, fontSize = 12.sp)
            return@Column
        }
        val g = a.group
        if (g == null) {
            Text(
                if (a.peopleCount == 0) "Inga ansikten i bild" else "${a.peopleCount} i bild – läser av…",
                color = Muted, fontSize = 16.sp,
            )
            AudioRows(a)
            return@Column
        }
        Row(verticalAlignment = Alignment.Bottom) {
            Text(
                g.dominant.replaceFirstChar { it.titlecase() },
                color = valenceColor(g.valence), fontSize = 34.sp, fontWeight = FontWeight.Black,
            )
            Spacer(Modifier.width(10.dp))
            Text(
                "${pct(g.confidence)}${if (g.uncertain) " · osäker" else ""}",
                color = Muted, fontSize = 15.sp, modifier = Modifier.padding(bottom = 6.dp),
            )
        }
        ValenceBar(g.valence)
        Text(
            "Stämning ${signed(g.valence)} · ${trendArrow(g.trend)} ${g.trend} · ${a.peopleCount} pers.",
            color = Color.White, fontSize = 14.sp,
        )
        AudioRows(a)
        val others = a.persons.filter { !it.isMe }
        if (others.isNotEmpty()) {
            HorizontalDivider(color = Color(0xFF2A2F37))
            others.forEach { PersonRow(it) }
        }
    }
}

@Composable
private fun AudioRows(a: LiveAnalysis) {
    a.me?.let { MeRow(it, a.talkShare) }
    a.speech?.takeIf { it.ageSeconds < 60 }?.let { SpeechRow(it) }
    if (a.speakers.isNotEmpty()) {
        HorizontalDivider(color = Color(0xFF2A2F37))
        Text("Röster · uppskattad taltid", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 16.sp)
        a.speakers.forEach { sp ->
            val linked = sp.faceId?.takeIf { it != 0 }?.let { if (a.liveAcoustic != null) " · möjligt bildspår $it" else " · Person $it" } ?: ""
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(sp.label + linked, color = Color.White, modifier = Modifier.weight(1f), fontSize = 15.sp)
                Text("${pct(sp.share)} · ${sp.seconds.toInt()} s", color = Color.White, fontSize = 13.sp)
            }
            LinearProgressIndicator(progress = { sp.share.toFloat().coerceIn(0f, 1f) },
                modifier = Modifier.fillMaxWidth(), color = Accent)
            val preliminary = if (sp.observations == 1) " · preliminär profil" else ""
            Text("${sp.utterances} yttranden · ${sp.tone}$preliminary", color = Muted, fontSize = 12.sp)
        }
        Text("Okända och blandade röster visas separat. Samtidigt tal kan inte separeras säkert.",
            color = Muted, fontSize = 12.sp)
    }
}

@Composable
private fun MeRow(me: se.analysapp.live.Me, talkShare: Double?) {
    if (!me.faceEnrolled && !me.voiceEnrolled) return
    HorizontalDivider(color = Color(0xFF2A2F37))
    val v = me.faceValence ?: me.voiceValence
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
        Box(Modifier.size(10.dp).clip(CircleShape).background(if (v != null) valenceColor(v) else Muted))
        Spacer(Modifier.width(10.dp))
        Text(if (me.speaking) "Du 🗣" else "Du", color = Color.White, fontSize = 15.sp,
            fontWeight = FontWeight.Bold, modifier = Modifier.width(90.dp))
        Text(
            listOfNotNull(me.faceEmotion, me.voiceTone?.let { "ton: $it" }).joinToString(" · ").ifBlank { "syns/hörs inte" },
            color = Color.White, fontSize = 15.sp, modifier = Modifier.weight(1f),
        )
    }
    talkShare?.let {
        Text("Din taltid ${pct(it)}", color = Muted, fontSize = 13.sp)
    }
}

@Composable
private fun SpeechRow(sp: se.analysapp.live.Speech) {
    val who = sp.speakerLabel ?: when (sp.speaker) { "jag" -> "Du"; "annan" -> "Annan"; else -> "Någon" }
    val link = sp.faceId?.takeIf { it != 0 }?.let { " · Person $it" } ?: ""
    val mood = sp.valence?.let { if (it > 0.2) "positivt" else if (it < -0.2) "negativt" else "neutralt" }
    Text(
        buildString {
            append("Senast: $who$link · ${sp.tone}")
            if (sp.speakerStatus == "new") append(" · preliminär")
            if (sp.speakerStatus == "mixed") append(" · möjligt talarbyte")
            if (sp.speakerStatus == "ambiguous") append(" · osäker röst")
            mood?.let { append(" · $it") }
            if (sp.irony == true) append(" · ironiskt")
            else if (sp.mismatch) append(" · ord och ton går isär")
            if (sp.cloudUsed) append(" ☁")
        },
        color = Color.White, fontSize = 14.sp,
    )
    if (sp.keywords.isNotEmpty()) Text(sp.keywords.joinToString(" · "), color = Muted, fontSize = 13.sp)
}

@Composable
private fun ValenceBar(valence: Double) {
    // Mitten = neutral, åt höger = positiv, åt vänster = negativ.
    val v = valence.coerceIn(-1.0, 1.0).toFloat()
    Box(
        Modifier
            .fillMaxWidth()
            .height(10.dp)
            .clip(RoundedCornerShape(5.dp))
            .background(Color(0xFF2A2F37))
    ) {
        Row(Modifier.fillMaxSize()) {
            val left = if (v < 0) 0.5f + v / 2 else 0.5f
            val width = kotlin.math.abs(v) / 2
            if (left > 0f) Spacer(Modifier.weight(left))
            if (width > 0.001f) Box(Modifier.weight(width).fillMaxHeight().background(valenceColor(valence)))
            val right = 1f - left - width
            if (right > 0.001f) Spacer(Modifier.weight(right))
        }
        Box(Modifier.align(Alignment.Center).width(2.dp).fillMaxHeight().background(Muted))
    }
}

@Composable
private fun PersonRow(p: PersonMood) {
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
        Box(Modifier.size(10.dp).clip(CircleShape).background(valenceColor(p.valence ?: 0.0)))
        Spacer(Modifier.width(10.dp))
        Text(p.label, color = Color.White, fontSize = 15.sp, modifier = Modifier.width(90.dp))
        Text(
            buildString {
                append(p.dominant ?: "läser av…")
                p.confidence?.let { append(" ${pct(it)}") }
                if (p.uncertain) append(" ?")
            },
            color = Color.White, fontSize = 15.sp, modifier = Modifier.weight(1f),
        )
        p.cloudEmotion?.let {
            Text("☁ $it", color = Accent, fontSize = 13.sp)
        }
    }
    if (p.nuances.isNotEmpty()) Text(
        "verkar: " + p.nuances.joinToString(", "), color = Muted, fontSize = 13.sp,
        modifier = Modifier.padding(start = 20.dp),
    )
    p.relation?.let { r ->
        val parts = buildList {
            r.reaction?.let { add("reagerar ${signed(it)}") }
            r.mirroring?.let { add(if (it >= 0) "speglar dig ${pct(it)}" else "går emot dig ${pct(-it)}") }
            r.attitude?.let { add("hållning ${signed(it)} ${trendArrow(if (r.trend == "varmare") "stigande" else if (r.trend == "kallare") "sjunkande" else "stabil")}") }
        }
        if (parts.isNotEmpty()) Text(
            parts.joinToString(" · "), color = Muted, fontSize = 12.sp,
            modifier = Modifier.padding(start = 20.dp),
        )
    }
}

@Composable
private fun EventRow(e: PiEvent) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(10.dp))
            .background(Card)
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(e.clock, color = Muted, fontSize = 12.sp, modifier = Modifier.width(62.dp))
        Column(Modifier.weight(1f)) {
            Text(e.title, color = if (e.isWarning) Red else Color.White, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
            if (e.text.isNotBlank()) Text(e.text, color = Muted, fontSize = 12.sp)
        }
    }
}

// ------------------------------------------------------------- kontroller

@Composable
private fun Section(title: String, content: @Composable ColumnScope.() -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(title.uppercase(), color = Muted, fontSize = 13.sp, fontWeight = FontWeight.Bold)
        content()
    }
}

@Composable
private fun SelectRow(
    title: String,
    subtitle: String,
    selected: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(Card)
            .border(2.dp, if (selected) Accent else Color.Transparent, RoundedCornerShape(12.dp))
            .clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 8.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        RadioButton(
            selected = selected,
            onClick = onClick,
            enabled = enabled,
            colors = RadioButtonDefaults.colors(selectedColor = Accent),
        )
        Column {
            Text(title, color = if (enabled) Color.White else Muted, fontSize = 17.sp)
            Text(subtitle, color = Muted, fontSize = 13.sp)
        }
    }
}

@Composable
private fun ModeButton(
    mode: AnalysisMode,
    selected: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    Button(
        onClick = onClick,
        enabled = enabled,
        shape = RoundedCornerShape(14.dp),
        colors = ButtonDefaults.buttonColors(
            containerColor = if (selected) Accent else Card,
            disabledContainerColor = if (selected) Accent.copy(alpha = 0.5f) else Card,
            contentColor = Color.White,
            disabledContentColor = Color.White.copy(alpha = 0.6f),
        ),
        modifier = Modifier
            .fillMaxWidth()
            .height(72.dp),
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(mode.label, fontSize = 20.sp, fontWeight = FontWeight.Bold)
            Text(mode.description, fontSize = 13.sp)
        }
    }
}

@Composable
private fun StartStopButton(
    running: Boolean,
    busy: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    val color = if (running) Red else Green
    Button(
        onClick = onClick,
        enabled = enabled,
        shape = RoundedCornerShape(20.dp),
        colors = ButtonDefaults.buttonColors(
            containerColor = color,
            disabledContainerColor = Color(0xFF3A3F47),
        ),
        modifier = Modifier
            .fillMaxWidth()
            .height(96.dp),
    ) {
        if (busy) {
            CircularProgressIndicator(color = Color.White, strokeWidth = 3.dp, modifier = Modifier.size(32.dp))
        } else {
            Text(
                if (running) "STOPP" else "START",
                fontSize = 32.sp,
                fontWeight = FontWeight.Black,
                color = Color.White,
            )
        }
    }
}

// ------------------------------------------------------------------ format

private val SV = Locale("sv", "SE")
private fun fmt(d: Double) = String.format(SV, "%.2f", d)
private fun signed(d: Double) = (if (d >= 0) "+" else "") + fmt(d)
private fun pct(d: Double) = String.format(SV, "%.0f %%", d * 100)
private fun trendArrow(t: String) = when (t) { "stigande" -> "↗"; "sjunkande" -> "↘"; else -> "→" }
private fun valenceColor(v: Double) = when {
    v > 0.2 -> Green
    v < -0.2 -> Red
    else -> Amber
}
