package se.analysapp.ui

import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import org.json.JSONObject

@Composable
internal fun ProsodyDiagnostics(d: JSONObject) {
    val muted = Color(0xFFB0B8C5)
    val status = when (d.optString("status")) {
        "ok" -> "Alla tre har levererat mätvärden"
        "partial" -> "En eller flera modeller saknas eller har fel"
        "no_eligible_windows" -> "Inga lämpliga enskilda talavsnitt"
        else -> "Modellerna otillgängliga"
    }
    fun metric(o: JSONObject, k: String) = if (o.isNull(k)) "–" else o.optString(k)
    Text("Prosodilabb · $status", color = Color.White, fontWeight = FontWeight.Bold)
    Text("Urval: ${d.optDouble("sampled_seconds", 0.0)} s · 60–600 Hz", color = muted)
    val models = d.optJSONObject("models")
    for (name in listOf("rmvpe", "fcpe", "praat")) {
        val m = models?.optJSONObject(name) ?: continue
        Text("$name: RTF ${metric(m, "rtf")} · ${m.optInt("voiced_frames")} tonande ramar" +
            (if (m.isNull("error")) "" else " · saknas/fel"), color = muted, fontSize = 13.sp)
    }
    val windows = d.optJSONArray("windows")
    for (i in 0 until (windows?.length() ?: 0)) {
        val w = windows!!.getJSONObject(i)
        val results = w.optJSONObject("models") ?: continue
        Text("+${w.optDouble("from_s")}–${w.optDouble("to_s")} s · grupp ${w.optInt("speaker")} · RMS ${w.optDouble("rms_dbfs")} dBFS", color = Color.White, fontSize = 13.sp)
        for (name in listOf("rmvpe", "fcpe", "praat")) {
            val m = results.optJSONObject(name) ?: continue
            Text("$name: ${metric(m, "median_hz")} Hz · variation ${metric(m, "range_10_90_hz")} Hz" +
                (if (m.isNull("error")) "" else " · fel"), color = muted, fontSize = 12.sp)
        }
        val pairs = w.optJSONObject("agreement") ?: continue
        for (name in pairs.keys()) {
            val a = pairs.getJSONObject(name)
            Text("$name: ${metric(a, "within_50_cents_pct")}% inom 50 cent (n=${a.optInt("both_voiced")})", color = muted, fontSize = 12.sp)
        }
    }
    Text("Överensstämmelse är inte facit. Mäter ljud, inte känslor eller avsikter.", color = muted, fontSize = 12.sp)
}
