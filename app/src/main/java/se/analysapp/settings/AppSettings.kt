package se.analysapp.settings

import android.content.Context
import se.analysapp.model.AnalysisMode
import se.analysapp.model.CameraSource
import se.analysapp.model.RoomProfile
import org.json.JSONArray
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** Hur mycket telefonen ska avisera. */
enum class NotifyLevel(val label: String, val description: String) {
    ALL("Alla", "Varningar + info (någon kom, stämningen steg, moln-AI svarade)"),
    WARNINGS("Viktiga", "Bara varningar: stark negativ känsla, stämningen sjunker, fel"),
    OFF("Av", "Inga aviseringar – bara live-panelen"),
}

/** How events are presented; independent from which events are selected. */
enum class NotifyDelivery(val label: String, val description: String) {
    WATCH("Klocka", "Kort text, inget ljud eller vibration på telefonen. Dold statusikon där Android tillåter."),
    WATCH_COMPAT("Klocka +", "Alternativ om klockan inte tar emot tysta aviseringar. En liten telefonikon kan synas."),
    PHONE("Telefon", "Vanliga Androidaviseringar med telefonens valda ljud och popupinställningar."),
}

/** Sparade inställningar (överlever omstart av appen). */
object AppSettings {
    private const val PREFS = "analysapp"
    private val _notifyLevel = MutableStateFlow(NotifyLevel.WARNINGS)
    val notifyLevel: StateFlow<NotifyLevel> = _notifyLevel.asStateFlow()
    private val _notifyDelivery = MutableStateFlow(NotifyDelivery.WATCH)
    val notifyDelivery: StateFlow<NotifyDelivery> = _notifyDelivery.asStateFlow()

    fun setNotifyDelivery(context: Context, delivery: NotifyDelivery) {
        _notifyDelivery.value = delivery
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("notify_delivery", delivery.name).apply()
    }

    /** Ska telefonens mikrofon skickas till Pi:n medan analysen kör? */
    private val _audioEnabled = MutableStateFlow(false)
    val audioEnabled: StateFlow<Boolean> = _audioEnabled.asStateFlow()

    /** Experimentell analys av positiva ansiktsuttryck (av som standard). */
    private val _attractionEnabled = MutableStateFlow(false)
    val attractionEnabled: StateFlow<Boolean> = _attractionEnabled.asStateFlow()

    private val _overlayEnabled = MutableStateFlow(false)
    val overlayEnabled: StateFlow<Boolean> = _overlayEnabled.asStateFlow()

    fun setOverlayEnabled(context: Context, on: Boolean) {
        _overlayEnabled.value = on
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean("overlay", on).apply()
    }

    fun savedProfiles(context: Context): List<RoomProfile> {
        val raw = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("room_profiles", null)
        return runCatching {
            val a = JSONArray(raw ?: "[]")
            List(a.length().coerceAtMost(20)) { i -> runCatching { RoomProfile.read(a.getJSONObject(i)) }.getOrNull() }
                .filterNotNull().distinctBy { it.id }
        }.getOrDefault(emptyList())
    }

    fun savedProfileId(context: Context): String? =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("room_selected", null)

    fun saveProfiles(context: Context, profiles: List<RoomProfile>, selected: String?) {
        val a = JSONArray().also { arr -> profiles.forEach { arr.put(it.saved()) } }
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString("room_profiles", a.toString()).putString("room_selected", selected).apply()
    }

    fun savedMode(context: Context): AnalysisMode =
        AnalysisMode.entries.firstOrNull {
            it.apiValue == context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("mode", null)
        } ?: AnalysisMode.DIALOG

    fun savedCamera(context: Context): CameraSource =
        CameraSource.entries.firstOrNull {
            it.apiValue == context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("camera", null)
        } ?: CameraSource.PHONE

    fun saveMode(context: Context, mode: AnalysisMode) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("mode", mode.apiValue).apply()
    }

    fun saveCamera(context: Context, camera: CameraSource) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("camera", camera.apiValue).apply()
    }

    fun load(context: Context) {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val saved = prefs.getString("notify", null)
        _notifyDelivery.value = NotifyDelivery.entries.firstOrNull {
            it.name == prefs.getString("notify_delivery", null)
        } ?: NotifyDelivery.WATCH
        _notifyLevel.value = NotifyLevel.entries.firstOrNull { it.name == saved } ?: NotifyLevel.WARNINGS
        _audioEnabled.value = prefs.getBoolean("audio", false)
        _attractionEnabled.value = prefs.getBoolean("attraction", false)
        _overlayEnabled.value = prefs.getBoolean("overlay", false)
    }

    fun setAudioEnabled(context: Context, on: Boolean) {
        _audioEnabled.value = on
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean("audio", on).apply()
    }

    fun setAttractionEnabled(context: Context, on: Boolean) {
        _attractionEnabled.value = on
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean("attraction", on).apply()
    }

    fun setNotifyLevel(context: Context, level: NotifyLevel) {
        _notifyLevel.value = level
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("notify", level.name).apply()
    }
}
