package se.analysapp.settings

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** Hur mycket telefonen ska avisera. */
enum class NotifyLevel(val label: String, val description: String) {
    ALL("Alla", "Varningar + info (någon kom, stämningen steg, moln-AI svarade)"),
    WARNINGS("Viktiga", "Bara varningar: stark negativ känsla, stämningen sjunker, fel"),
    OFF("Av", "Inga aviseringar – bara live-panelen"),
}

/** Sparade inställningar (överlever omstart av appen). */
object AppSettings {
    private const val PREFS = "analysapp"
    private val _notifyLevel = MutableStateFlow(NotifyLevel.WARNINGS)
    val notifyLevel: StateFlow<NotifyLevel> = _notifyLevel.asStateFlow()

    /** Ska telefonens mikrofon skickas till Pi:n medan analysen kör? */
    private val _audioEnabled = MutableStateFlow(false)
    val audioEnabled: StateFlow<Boolean> = _audioEnabled.asStateFlow()

    /** Experimentell analys av positiva ansiktsuttryck (av som standard). */
    private val _attractionEnabled = MutableStateFlow(false)
    val attractionEnabled: StateFlow<Boolean> = _attractionEnabled.asStateFlow()

    fun load(context: Context) {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val saved = prefs.getString("notify", null)
        _notifyLevel.value = NotifyLevel.entries.firstOrNull { it.name == saved } ?: NotifyLevel.WARNINGS
        _audioEnabled.value = prefs.getBoolean("audio", false)
        _attractionEnabled.value = prefs.getBoolean("attraction", false)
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
