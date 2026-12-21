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

    fun load(context: Context) {
        val saved = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("notify", null)
        _notifyLevel.value = NotifyLevel.entries.firstOrNull { it.name == saved } ?: NotifyLevel.WARNINGS
    }

    fun setNotifyLevel(context: Context, level: NotifyLevel) {
        _notifyLevel.value = level
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("notify", level.name).apply()
    }
}
