package se.analysapp.model

/**
 * Kamerakällor som Pi:n kan använda.
 *
 * NY KAMERATYP? Lägg bara till en rad här, t.ex.
 *   IP_CAM("ip_cam", "Nätverkskamera", "RTSP-ström över nätverket")
 * så dyker den automatiskt upp i appen. Inget annat behöver ändras.
 */
enum class CameraSource(
    val apiValue: String,   // värdet som skickas till Pi:n
    val label: String,      // texten som visas i appen
    val description: String,
) {
    PHONE("phone_v4l2", "Telefonens kamera", "Telefonen som kamera via USB"),
    USB_CAM("usb_cam", "USB-webbkamera", "Separat kamera kopplad till Pi:n"),
    THERMAL("thermal_cam", "Värmekamera", "Värmebild istället för vanlig bild"),
    OFF("off", "Kamera av", "Bara ljud i lokalt helhetstest"),
}
