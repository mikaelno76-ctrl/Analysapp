package se.analysapp.model

import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

data class PlanPoint(val x: Float, val y: Float) {
    fun json() = JSONArray().put(x.toDouble()).put(y.toDouble())
    companion object {
        fun read(a: JSONArray): PlanPoint {
            val x = a.getDouble(0).toFloat()
            val y = a.getDouble(1).toFloat()
            require(x.isFinite() && y.isFinite() && x in 0f..1f && y in 0f..1f)
            return PlanPoint(x, y)
        }
    }
}

enum class MicrophoneKind(val apiValue: String, val label: String) {
    PHONE("phone", "Telefon"),
    SINGLE("single", "Enkel extern"),
    DIRECTIONAL("directional", "Riktad"),
    ARRAY("array", "Array"),
}

/** A saved floor-plan sketch, not a sensor calibration or a person identity map. */
data class RoomProfile(
    val id: String = UUID.randomUUID().toString(),
    val name: String = "Ny konfiguration",
    val source: CameraSource = CameraSource.PHONE,
    val camera: PlanPoint = PlanPoint(.5f, .22f),
    val microphone: PlanPoint = PlanPoint(.67f, .22f),
    val own: PlanPoint = PlanPoint(.3f, .72f),
    val guests: List<PlanPoint> = listOf(PlanPoint(.72f, .72f)),
    val heading: Float = 180f,
    val fov: Float = 75f,
    val mic: MicrophoneKind = MicrophoneKind.PHONE,
) {
    val people: Int get() = 1 + guests.size
    val mode: AnalysisMode get() = when {
        people <= 2 -> AnalysisMode.DIALOG
        people <= 12 -> AnalysisMode.SEATED_GROUP
        else -> AnalysisMode.LARGE_GROUP
    }

    fun request(): JSONObject = JSONObject()
        .put("name", name)
        .put("camera", camera.json())
        .put("microphone", microphone.json())
        .put("own", own.json())
        .put("guests", JSONArray().also { a -> guests.forEach { a.put(it.json()) } })
        .put("camera_heading", heading.toDouble())
        .put("camera_fov", fov.toDouble())
        .put("microphone_kind", mic.apiValue)

    fun saved(): JSONObject = request().put("id", id).put("source", source.apiValue)

    companion object {
        fun read(obj: JSONObject): RoomProfile {
            val id = obj.getString("id")
            val name = obj.getString("name")
            val seats = obj.getJSONArray("guests")
            val heading = obj.getDouble("camera_heading").toFloat()
            val fov = obj.getDouble("camera_fov").toFloat()
            require(id.isNotBlank() && name.isNotBlank() && name.length <= 40 &&
                name.none { it.isISOControl() } && seats.length() <= 15 &&
                heading.isFinite() && heading in 0f..360f && fov.isFinite() && fov in 30f..180f)
            return RoomProfile(
                id = id,
                name = name,
                source = CameraSource.entries.first { it.apiValue == obj.getString("source") },
                camera = PlanPoint.read(obj.getJSONArray("camera")),
                microphone = PlanPoint.read(obj.getJSONArray("microphone")),
                own = PlanPoint.read(obj.getJSONArray("own")),
                guests = List(seats.length()) { PlanPoint.read(seats.getJSONArray(it)) },
                heading = heading,
                fov = fov,
                mic = MicrophoneKind.entries.first { it.apiValue == obj.getString("microphone_kind") },
            )
        }
    }
}
