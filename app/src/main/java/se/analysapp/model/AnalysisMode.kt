package se.analysapp.model

/**
 * Sammanhang / analyslägen. Lägg till en rad för ett nytt läge.
 */
enum class AnalysisMode(
    val apiValue: String,
    val label: String,
    val description: String,
) {
    DIALOG("dialog", "Dialog", "1–2 personer"),
    SEATED_GROUP("sittande_grupp", "Möte", "Flera sittande personer"),
    LARGE_GROUP("stor_grupp", "Större grupp", "Publik / många personer"),
}
