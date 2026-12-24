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
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import se.analysapp.MainActivity
import se.analysapp.settings.NotifyLevel
import se.analysapp.settings.NotifyDelivery
import se.analysapp.settings.AppSettings

/**
 * Separata aviseringskanaler – användaren kan finjustera varje kanal (ljud, vibration,
 * klockan) under Android-inställningar → Appar → Analysapp → Aviseringar.
 */
object Notifier {
    const val CH_LIVE = "live"
    const val CH_WARN = "varningar"
    const val CH_INFO = "info"
    const val CH_WATCH = "watch_discreet_v1"
    const val CH_WATCH_COMPAT = "watch_compat_v1"
    const val ONGOING_ID = 1
    private const val TEST_ID = 2
    private var lastWatchAt = -60_000L
    private var lastWarningAt = -60_000L
    private val lastEvent = mutableMapOf<String, Long>()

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
        // New IDs: Android does not let apps change existing channels' importance.
        nm.createNotificationChannel(NotificationChannel(CH_WATCH, "Smartklocka – diskret", NotificationManager.IMPORTANCE_MIN).apply {
            description = "Kort text för klockans spegling, utan telefonljud, vibration eller popup"
            setSound(null, null)
            enableVibration(false)
            enableLights(false)
            setShowBadge(false)
        })
        nm.createNotificationChannel(NotificationChannel(CH_WATCH_COMPAT, "Smartklocka – kompatibel", NotificationManager.IMPORTANCE_DEFAULT).apply {
            description = "Alternativ för klockor som filtrerar tysta aviseringar; ingen telefonpopup som standard"
            setSound(null, null)
            enableVibration(false)
            enableLights(false)
            setShowBadge(false)
        })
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
            .setLocalOnly(true)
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

        val delivery = AppSettings.notifyDelivery.value
        if (delivery != NotifyDelivery.PHONE) {
            postWatchEvent(context, e, delivery)
            return
        }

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

    private fun shortText(value: String, length: Int): String {
        val clean = value.replace(Regex("""\s+"""), " ").trim()
        return if (clean.length <= length) clean else clean.take(length - 1).trimEnd() + "…"
    }

    private fun watchChannel(delivery: NotifyDelivery) =
        if (delivery == NotifyDelivery.WATCH_COMPAT) CH_WATCH_COMPAT else CH_WATCH

    private fun watchNotification(context: Context, delivery: NotifyDelivery, title: String, message: String): Notification =
        NotificationCompat.Builder(context, watchChannel(delivery))
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(shortText(title, 36))
            .setContentText(shortText(message, 72))
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setPriority(if (delivery == NotifyDelivery.WATCH_COMPAT) NotificationCompat.PRIORITY_DEFAULT else NotificationCompat.PRIORITY_MIN)
            // The channel is silent on the PHONE. Do not set localOnly or setSilent
            // on this bridge notification; the watch decides its own vibration.
            .setAutoCancel(true)
            .setShowWhen(false)
            .setContentIntent(openApp(context))
            .build()

    private fun postWatchEvent(context: Context, e: PiEvent, delivery: NotifyDelivery) {
        val now = SystemClock.elapsedRealtime()
        val key = "${e.kind}|${e.title}"
        // Avoid floods: different warnings may preempt information, but repeated alerts are throttled.
        if (now - (lastEvent[key] ?: -60_000L) < 30_000L) return
        if (e.isWarning && now - lastWarningAt < 8_000L) return
        if (!e.isWarning && now - lastWatchAt < 15_000L) return
        lastEvent[key] = now
        lastEvent.entries.removeAll { now - it.value > 120_000L }
        lastWatchAt = now
        if (e.isWarning) lastWarningAt = now
        val id = 100 + (e.kind + e.title).hashCode().and(0x3FF)
        NotificationManagerCompat.from(context).notify(id, watchNotification(
            context, delivery, e.title, e.text.ifBlank { if (e.isWarning) "Viktigt" else "Information" }
        ))
    }

    fun clearEventNotifications(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.activeNotifications.filter { it.id != ONGOING_ID }.forEach { nm.cancel(it.id) }
        lastEvent.clear()
        lastWatchAt = -60_000L
        lastWarningAt = -60_000L
    }

    /** Test is independent of the level filter and never starts analysis or microphone. */
    fun testWatch(context: Context): Boolean {
        if (!canPost(context) || !NotificationManagerCompat.from(context).areNotificationsEnabled()) return false
        ensureChannels(context)
        val delivery = AppSettings.notifyDelivery.value.let {
            if (it == NotifyDelivery.PHONE) NotifyDelivery.WATCH else it
        }
        val channel = context.getSystemService(NotificationManager::class.java).getNotificationChannel(watchChannel(delivery))
        if (channel?.importance == NotificationManager.IMPORTANCE_NONE) return false
        val nm = NotificationManagerCompat.from(context)
        return runCatching {
            nm.cancel(TEST_ID)
            nm.notify(TEST_ID, watchNotification(context, delivery, "Analysapp", "Test av klockavisering"))
        }.isSuccess
    }

    fun canPost(context: Context): Boolean =
        Build.VERSION.SDK_INT < 33 ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED
}
