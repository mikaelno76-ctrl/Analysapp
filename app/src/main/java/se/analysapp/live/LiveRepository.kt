package se.analysapp.live

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/**
 * Gemensam plats för live-data. Bakgrundstjänsten fyller på, skärmen läser.
 * (Ett enda objekt i appen – därför "object".)
 */
object LiveRepository {
    private val _analysis = MutableStateFlow<LiveAnalysis?>(null)
    val analysis: StateFlow<LiveAnalysis?> = _analysis.asStateFlow()

    private val _events = MutableStateFlow<List<PiEvent>>(emptyList())
    val events: StateFlow<List<PiEvent>> = _events.asStateFlow()

    private val _connected = MutableStateFlow(false)
    val connected: StateFlow<Boolean> = _connected.asStateFlow()

    fun clearSession() { _analysis.value = null; _events.value = emptyList() }

    fun setAnalysis(a: LiveAnalysis) { _analysis.value = a }

    fun addEvent(e: PiEvent) = _events.update { list ->
        if (list.any { it.seq == e.seq }) list else (listOf(e) + list).take(50)
    }

    fun setConnected(c: Boolean) { _connected.value = c }
}
