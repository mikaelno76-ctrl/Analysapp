package se.analysapp.ui

import android.graphics.Paint
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import se.analysapp.model.MicrophoneKind
import se.analysapp.model.PlanPoint
import se.analysapp.model.RoomProfile
import kotlin.math.roundToInt

private val CameraColor = Color(0xFF63B8FF)
private val MicColor = Color(0xFFFFC874)
private val OwnColor = Color(0xFF69D8AA)
private val SeatColor = Color(0xFFCDD4DF)
private val Subtext = Color(0xFF9AA3AF)

@Composable
fun ProfileControls(
    state: UiState,
    locked: Boolean,
    onSelect: (String?) -> Unit,
    onNew: () -> Unit,
    onUpdate: (RoomProfile) -> Unit,
    onDelete: () -> Unit,
) {
    var expanded by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    val profile = state.selectedProfile
    Text("Välj en sparad konfiguration för ett återkommande rum eller skapa en ny.",
        fontSize = 13.sp, color = Subtext)
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        FilterChip(selected = profile == null, onClick = { onSelect(null) },
            enabled = !locked, label = { Text("Standard") })
        state.profiles.forEach { p ->
            FilterChip(selected = p.id == profile?.id, onClick = { onSelect(p.id) },
                enabled = !locked, label = { Text(p.name, maxLines = 1) })
        }
    }
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(onClick = { onNew(); expanded = true }, enabled = !locked && state.profiles.size < 20) {
            Text("Ny konfiguration")
        }
        if (profile != null) {
            TextButton(onClick = { expanded = !expanded }) { Text(if (expanded) "Dölj plan" else "Redigera plan") }
        }
    }
    if (profile == null) return
    if (!state.layoutSupported && state.connection == Connection.CONNECTED) {
        Text("Uppdatera Pi:n för att starta med en rumskonfiguration.", color = MicColor, fontSize = 13.sp)
    }
    Text("${profile.people} platser inklusive du · ${profile.mode.label} väljs automatiskt",
        color = Color.White, fontSize = 15.sp)
    if (state.running && state.activeLayoutName != null) {
        Text("Aktiv på Pi:n – ${state.activeLayoutName}", color = OwnColor, fontSize = 13.sp)
    }
    if (!expanded) return
    key(profile.id) {
        var name by remember { mutableStateOf(profile.name) }
        var selected by remember { mutableIntStateOf(0) }
        val points = listOf(profile.camera, profile.microphone, profile.own) + profile.guests
        val activeMarker = selected.coerceIn(points.indices)
        val labels = listOf("Kamera", "Mikrofon", "Jag") + profile.guests.indices.map { "Plats ${it+1}" }
        val colors = listOf(CameraColor, MicColor, OwnColor) + List(profile.guests.size) { SeatColor }
        OutlinedTextField(
            value = name, onValueChange = { name = it.take(40).filterNot(Char::isISOControl) },
            enabled = !locked, singleLine = true, label = { Text("Konfigurationens namn") },
            modifier = Modifier.fillMaxWidth(),
        )
        TextButton(onClick = { onUpdate(profile.copy(name = name.trim())) },
            enabled = !locked && name.isNotBlank() && name.trim() != profile.name) { Text("Spara namn") }
        Text("Markera ett objekt och tryck i planen för att placera det.", color = Subtext, fontSize = 13.sp)
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            labels.forEachIndexed { index, label ->
                FilterChip(selected = activeMarker == index, onClick = { selected = index },
                    label = { Text(label, color = colors[index]) })
            }
        }
        Canvas(
            Modifier.fillMaxWidth().aspectRatio(1f)
                .clip(RoundedCornerShape(12.dp)).background(Color(0xFF202933))
                .pointerInput(profile, activeMarker, locked) {
                    if (!locked) detectTapGestures { tap ->
                        // Keep markers and labels within the visible map.
                        val x = ((tap.x - size.width * .08f) / (size.width * .84f)).coerceIn(0f, 1f)
                        val y = ((tap.y - size.height * .08f) / (size.height * .84f)).coerceIn(0f, 1f)
                        val point = PlanPoint(x, y)
                        onUpdate(when (activeMarker) {
                            0 -> profile.copy(camera = point)
                            1 -> profile.copy(microphone = point)
                            2 -> profile.copy(own = point)
                            else -> profile.copy(guests = profile.guests.mapIndexed { i, p ->
                                if (i == activeMarker - 3) point else p
                            })
                        })
                    }
                }
        ) {
            val inset = size.width * .08f
            val span = size.width * .84f
            fun position(p: PlanPoint) = Offset(inset + p.x * span, inset + p.y * span)
            for (i in 0..5) {
                val v = inset + span * i / 5
                drawLine(Color(0xFF364453), Offset(v, inset), Offset(v, inset+span), strokeWidth = 1.dp.toPx())
                drawLine(Color(0xFF364453), Offset(inset, v), Offset(inset+span, v), strokeWidth = 1.dp.toPx())
            }
            // Schematic view direction. Radius has no distance meaning.
            val cam = position(profile.camera)
            val radius = span * .46f
            drawArc(CameraColor.copy(alpha = .18f),
                startAngle = profile.heading - 90f - profile.fov/2f, sweepAngle = profile.fov,
                useCenter = true, topLeft = Offset(cam.x-radius, cam.y-radius),
                size = Size(radius*2, radius*2))
            val markerRadius = 13.dp.toPx()
            val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = android.graphics.Color.BLACK
                textSize = 12.sp.toPx()
                textAlign = Paint.Align.CENTER
                typeface = android.graphics.Typeface.DEFAULT_BOLD
            }
            // Draw the selected marker last so it remains reachable when symbols overlap.
            val order = points.indices.filter { it != activeMarker } + activeMarker
            for (i in order) {
                val p = position(points[i])
                if (i == activeMarker) drawCircle(Color.White, markerRadius + 3.dp.toPx(), p)
                drawCircle(colors[i], markerRadius, p)
                val short = when (i) { 0 -> "K"; 1 -> "M"; 2 -> "J"; else -> (i-2).toString() }
                drawContext.canvas.nativeCanvas.drawText(short, p.x, p.y - (paint.ascent()+paint.descent())/2, paint)
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(
                enabled = !locked && profile.guests.size < 15,
                onClick = {
                    val offset = (profile.guests.size % 4) * .17f
                    onUpdate(profile.copy(guests = profile.guests + PlanPoint(.23f+offset, .4f)))
                    selected = profile.guests.size + 3
                }
            ) { Text("+ Plats") }
            OutlinedButton(
                enabled = !locked && activeMarker >= 3,
                onClick = {
                    onUpdate(profile.copy(guests = profile.guests.filterIndexed { i, _ -> i != activeMarker-3 }))
                    selected = 2
                }
            ) { Text("Ta bort plats") }
        }
        Text("Kamerariktning ${profile.heading.roundToInt()}° (0° = uppåt)", fontSize = 14.sp)
        Slider(value = profile.heading, onValueChange = { onUpdate(profile.copy(heading = it)) },
            valueRange = 0f..360f, enabled = !locked, steps = 23)
        Text("Horisontell bildvinkel ${profile.fov.roundToInt()}°", fontSize = 14.sp)
        Slider(value = profile.fov, onValueChange = { onUpdate(profile.copy(fov = it)) },
            valueRange = 30f..180f, enabled = !locked, steps = 14)
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("Normal" to 75f, "Vidvinkel" to 110f, "Ultravid" to 150f).forEach { (label, fov) ->
                FilterChip(selected = profile.fov == fov, onClick = { onUpdate(profile.copy(fov = fov)) },
                    enabled = !locked, label = { Text(label) })
            }
        }
        Text("Mikrofontyp", fontSize = 14.sp)
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            MicrophoneKind.entries.forEach { mic ->
                FilterChip(selected = profile.mic == mic, onClick = { onUpdate(profile.copy(mic = mic)) },
                    enabled = !locked, label = { Text(mic.label) })
            }
        }
        Text("Planen sparas på telefonen. Pi:n får vald plan och väljer analysläge efter antal platser. " +
            "Bildvinkel är en skiss; röstlokalisering och automatisk mikrofonväxling stöds ännu inte. " +
            "Telefonljudet är fortfarande mono. Använd med informerade deltagare.",
            color = Subtext, fontSize = 13.sp)
        TextButton(onClick = { confirmDelete = true }, enabled = !locked) {
            Text("Radera konfiguration", color = Color(0xFFFF8C8C))
        }
    }
    if (confirmDelete) AlertDialog(
        onDismissRequest = { confirmDelete = false },
        title = { Text("Radera konfigurationen?") },
        text = { Text(profile.name) },
        confirmButton = { TextButton(onClick = { confirmDelete = false; onDelete() }) { Text("Radera") } },
        dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text("Avbryt") } },
    )
}
