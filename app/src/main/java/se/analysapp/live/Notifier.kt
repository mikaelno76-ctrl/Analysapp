package se.analysapp.live

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import se.analysapp.MainActivity
import se.analysapp.settings.NotifyLevel

/**
 * Tre aviseringskanaler – användaren kan finjustera varje kanal (ljud, vibration,
 * klockan) under Android-inställningar → Appar → Analysapp → Aviseringar.
 */
object Notifier {
    const val CH_LIVE = "live"
    const val CH_WARN = "varningar"
    const val CH_INFO = "info"
    const val ONGOING_ID = 1

    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CH_LIVE, "Pågående analys", NotificationManager.IMPORTANCE_LOW)
                .apply { description = "Visar stämningen medan analysen kör" })
        nm.createNotificationChannel(
            NotificationChannel(CH_WARN, "Varningar", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Stark negativ känsla, stämningen sjunker, analysen avbröts"
                enableVibration(true)
                vibrationPattern = longArrayOf(0, 250, 150, 250)
            })
        nm.createNotificationChannel(
            NotificationChannel(CH_INFO, "Händelser", NotificationManager.IMPORTANCE_DEFAULT)
                .apply { description = "Någon kom eller gick, stämningen steg, moln-AI svarade" })
    }

    private fun openApp(context: Context): PendingIntent = PendingIntent.getActivity(
        context, 0,
        Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    fun ongoing(context: Context, title: String, text: String): Notification =
        NotificationCompat.Builder(context, CH_LIVE)
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setContentTitle(title)
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setSilent(true)
            .setContentIntent(openApp(context))
            .build()

    fun updateOngoing(context: Context, title: String, text: String) {
        if (!canPost(context)) return
        NotificationManagerCompat.from(context).notify(ONGOING_ID, ongoing(context, title, text))
    }

    /** Visar händelsen om inställningen tillåter. */
    fun maybeNotify(context: Context, e: PiEvent, level: NotifyLevel) {
        if (e.replay || level == NotifyLevel.OFF || !canPost(context)) return
        if (e.kind == "started" || e.kind == "stopped") return          // syns redan i appen
        if (level == NotifyLevel.WARNINGS && !e.isWarning) return

        val n = NotificationCompat.Builder(context, if (e.isWarning) CH_WARN else CH_INFO)
            .setSmallIcon(if (e.isWarning) android.R.drawable.stat_notify_error else android.R.drawable.ic_dialog_info)
            .setContentTitle(e.title)
            .setContentText(listOf(e.clock, e.text).filter { it.isNotBlank() }.joinToString(" · "))
            .setPriority(if (e.isWarning) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
            .setCategory(if (e.isWarning) NotificationCompat.CATEGORY_ALARM else NotificationCompat.CATEGORY_STATUS)
            .setGroup("handelser")
            .setAutoCancel(true)
            .setContentIntent(openApp(context))
            .build()
        // Samma typ av händelse för samma person ersätter den förra i stället för att stapla.
        val id = 100 + (e.kind + e.title).hashCode().and(0x3FF)
        NotificationManagerCompat.from(context).notify(id, n)
    }

    fun canPost(context: Context): Boolean =
        Build.VERSION.SDK_INT < 33 ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED
}
