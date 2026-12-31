package se.analysapp.live

import org.json.JSONObject

/** Gruppens stämning just nu. */
data class GroupMood(
    val dominant: String,
    val confidence: Double,
    val valence: Double,      // -1 (negativ) .. +1 (positiv)
    val arousal: Double,      // -1 (lugn) .. +1 (laddad)
    val trend: String,        // stigande / stabil / sjunkande
    val uncertain: Boolean,
)

data class PersonMood(
    val id: Int,
    val label: String,
    val dominant: String?,
    val confidence: Double?,
    val valence: Double?,
    val uncertain: Boolean,
    val cloudEmotion: String?,
    val cloudProvider: String?,
    val isMe: Boolean = false,
    val relation: Relation? = null,
    val nuances: List<String> = emptyList(),
)

/** Hur en person förhåller sig till dig. */
data class Relation(
    val reaction: Double?,     // stämningsändring efter att du pratat
    val mirroring: Double?,    // -1..1: speglar dig / går emot dig
    val attitude: Double?,     // utjämnad hållning mot dig
    val trend: String,         // varmare / stabil / kallare
)

/** Senaste yttrandet (utan själva texten). */
data class Speech(
    val speaker: String,       // jag / annan / okänd
    val tone: String,
    val sentiment: Double?,
    val valence: Double?,
    val keywords: List<String>,
    val mismatch: Boolean,
    val irony: Boolean?,
    val cloudUsed: Boolean,
    val ageSeconds: Int,
    val speakerLabel: String? = null,
    val speakerStatus: String? = null,
    val faceId: Int? = null,
)

data class SpeakerStats(
    val id: String,
    val label: String,
    val seconds: Double,
    val share: Double,
    val utterances: Int,
    val tone: String,
    val faceId: Int?,
    val observations: Int,
)

/** Du själv: ansikte (om du syns) och röst. */
data class Me(
    val faceEnrolled: Boolean,
    val voiceEnrolled: Boolean,
    val faceEmotion: String?,
    val faceValence: Double?,
    val voiceTone: String?,
    val voiceValence: Double?,
    val speaking: Boolean,
)

/** Ett analysresultat från Pi:n ({"type":"analysis"} i WebSocket-strömmen). */
data class LiveAnalysis(
    val kind: String,          // faces / thermal
    val mode: String?,
    val peopleCount: Int,
    val group: GroupMood?,
    val persons: List<PersonMood>,
    val heatLevel: Double?,
    val heatTrend: String?,
    val fps: Double,
    val me: Me? = null,
    val speech: Speech? = null,
    val talkShare: Double? = null,
    val speakers: List<SpeakerStats> = emptyList(),
    val liveAcoustic: JSONObject? = null,
    val diagnostics: JSONObject? = null,
)

/** En händelse ({"type":"event"}) – blir avisering i telefonen. */
data class PiEvent(
    val seq: Long,
    val level: String,         // info / varning
    val kind: String,
    val title: String,
    val text: String,
    val clock: String,
    val replay: Boolean,       // gammal händelse som skickas vid anslutning – avisera inte
) {
    val isWarning get() = level == "varning"
}

// ------------------------------------------------------------------ tolkning

private fun JSONObject.str(key: String): String? =
    if (has(key) && !isNull(key)) optString(key).takeIf { it.isNotBlank() } else null

private fun JSONObject.dbl(key: String): Double? =
    if (has(key) && !isNull(key)) optDouble(key).takeIf { !it.isNaN() } else null

fun parseAnalysis(o: JSONObject): LiveAnalysis {
    val g = o.optJSONObject("group")
    val group = g?.let {
        GroupMood(
            dominant = it.str("dominant") ?: "?",
            confidence = it.dbl("confidence") ?: 0.0,
            valence = it.dbl("valence") ?: 0.0,
            arousal = it.dbl("arousal") ?: 0.0,
            trend = it.str("trend") ?: "stabil",
            uncertain = it.optBoolean("uncertain"),
        )
    }
    val arr = o.optJSONArray("persons")
    val persons = buildList {
        if (arr != null) for (i in 0 until arr.length()) {
            val p = arr.getJSONObject(i)
            val cloud = p.optJSONObject("cloud")
            val rel = p.optJSONObject("relation")
            add(
                PersonMood(
                    id = p.optInt("id"),
                    label = p.str("label") ?: "Person ${p.optInt("id")}",
                    dominant = p.str("dominant"),
                    confidence = p.dbl("confidence"),
                    valence = p.dbl("valence"),
                    uncertain = p.optBoolean("uncertain"),
                    cloudEmotion = cloud?.str("emotion"),
                    cloudProvider = cloud?.str("provider"),
                    isMe = p.optBoolean("is_me"),
                    nuances = p.optJSONArray("nuances")?.let { n ->
                        (0 until n.length()).mapNotNull { n.optJSONObject(it)?.str("name") }
                    } ?: emptyList(),
                    relation = rel?.let {
                        Relation(it.dbl("reaction"), it.dbl("mirroring"), it.dbl("attitude"), it.str("trend") ?: "stabil")
                    },
                )
            )
        }
    }
    val thermal = o.optJSONObject("thermal")
    return LiveAnalysis(
        kind = o.str("kind") ?: "faces",
        mode = o.str("mode"),
        peopleCount = o.optInt("people_count"),
        group = group,
        persons = persons,
        heatLevel = thermal?.dbl("heat_level"),
        heatTrend = thermal?.str("trend"),
        fps = o.dbl("fps") ?: 0.0,
        me = o.optJSONObject("me")?.let { m ->
            val face = m.optJSONObject("face")
            val voice = m.optJSONObject("voice")
            val enrolled = m.optJSONObject("enrolled")
            Me(
                faceEnrolled = enrolled?.optBoolean("face") ?: false,
                voiceEnrolled = enrolled?.optBoolean("voice") ?: false,
                faceEmotion = face?.str("dominant"),
                faceValence = face?.dbl("valence"),
                voiceTone = voice?.str("tone"),
                voiceValence = voice?.dbl("valence"),
                speaking = m.optBoolean("speaking"),
            )
        },
        speech = o.optJSONObject("speech")?.let { sp ->
            val kw = sp.optJSONArray("keywords")
            Speech(
                speaker = sp.str("speaker") ?: "okänd",
                tone = sp.str("tone") ?: "",
                sentiment = sp.dbl("sentiment"),
                valence = sp.dbl("valence"),
                keywords = buildList { if (kw != null) for (i in 0 until kw.length()) add(kw.getString(i)) },
                mismatch = sp.optBoolean("mismatch"),
                irony = if (sp.isNull("irony") || !sp.has("irony")) null else sp.optBoolean("irony"),
                cloudUsed = sp.has("cloud") && !sp.isNull("cloud"),
                ageSeconds = sp.optInt("age_s"),
                speakerLabel = sp.str("speaker_label"),
                speakerStatus = sp.str("speaker_status"),
                faceId = sp.takeIf { it.has("face_id") && !it.isNull("face_id") }?.optInt("face_id"),
            )
        },
        talkShare = o.optJSONObject("talk")?.dbl("share"),
        liveAcoustic = o.optJSONObject("live_acoustic"),
        diagnostics = o.optJSONObject("diagnostics"),
        speakers = buildList {
            val a = o.optJSONObject("talk")?.optJSONArray("speakers")
            if (a != null) for (i in 0 until a.length()) {
                val sp = a.optJSONObject(i) ?: continue
                add(SpeakerStats(
                    id = sp.str("id") ?: continue, label = sp.str("label") ?: "Okänd talare",
                    seconds = sp.dbl("seconds") ?: 0.0, share = sp.dbl("share") ?: 0.0,
                    utterances = sp.optInt("utterances"), tone = sp.str("tone") ?: "",
                    faceId = sp.takeIf { it.has("face_id") && !it.isNull("face_id") }?.optInt("face_id"),
                    observations = sp.optInt("observations"),
                ))
            }
        },
    )
}

fun parseEvent(o: JSONObject) = PiEvent(
    seq = o.optLong("seq"),
    level = o.str("level") ?: "info",
    kind = o.str("kind") ?: "",
    title = o.str("title") ?: "",
    text = o.str("text") ?: "",
    clock = o.str("clock") ?: "",
    replay = o.optBoolean("replay"),
)
