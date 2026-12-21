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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import se.analysapp.model.AnalysisMode
import se.analysapp.model.CameraSource

private val Green = Color(0xFF2ECC71)
private val Red = Color(0xFFE74C3C)
private val Amber = Color(0xFFF1C40F)
private val Accent = Color(0xFF3D8BFF)
private val Card = Color(0xFF1B1F26)
private val Muted = Color(0xFF9AA3AF)

@Composable
fun MainScreen(
    state: UiState,
    onCamera: (CameraSource) -> Unit,
    onMode: (AnalysisMode) -> Unit,
    onStartStop: () -> Unit,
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
        StatusBar(state.connection, state.running)

        Section("Kamerakälla") {
            CameraSource.entries.forEach { cam ->
                SelectRow(
                    title = cam.label,
                    subtitle = cam.description,
                    selected = cam == state.camera,
                    enabled = !locked,
                    onClick = { onCamera(cam) },
                )
            }
        }

        Section("Sammanhang") {
            AnalysisMode.entries.forEach { mode ->
                ModeButton(
                    mode = mode,
                    selected = mode == state.mode,
                    enabled = !locked,
                    onClick = { onMode(mode) },
                )
            }
        }

        StartStopButton(
            running = state.running,
            busy = state.busy,
            enabled = state.connection == Connection.CONNECTED && !state.busy,
            onClick = onStartStop,
        )

        state.message?.let {
            Text(it, color = Muted, fontSize = 14.sp, modifier = Modifier.fillMaxWidth())
        }
    }
}

@Composable
private fun StatusBar(connection: Connection, running: Boolean) {
    val (color, text) = when (connection) {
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
        Box(
            Modifier
                .size(22.dp)
                .clip(CircleShape)
                .background(color)
        )
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Text(text, color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.SemiBold)
            if (connection == Connection.CONNECTED) {
                Text(
                    if (running) "Analys pågår" else "Redo",
                    color = if (running) Green else Muted,
                    fontSize = 14.sp,
                )
            }
        }
    }
}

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
