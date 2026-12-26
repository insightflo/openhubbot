package si.insightflo.peers_bridge_mobile

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build

/**
 * The one channel every user-facing alert is posted on, from the background
 * service and from Dart (`NotificationService.alertChannelId`).
 *
 * Android freezes a channel's vibration and sound when it is first created. The
 * old `peers_bridge_messages` channel was created without vibration, so phones
 * that have it show alerts but never vibrate, whatever a later version asks
 * for. Only a new id takes effect, so this replaces that channel once.
 */
internal object AlertNotificationChannel {
    const val ID = "peers_bridge_alerts_v2"
    const val LEGACY_ID = "peers_bridge_messages"
    const val NAME = "OpenHubBot 알림"
    const val DESCRIPTION = "결정, 장애, 봇 답장 알림"
    val VIBRATION_PATTERN = longArrayOf(0L, 250L, 250L, 250L)

    /**
     * The old channel was always created at high importance, so a lower value is
     * the user's own choice (blocked or quieter) and carries over.
     */
    fun importanceFor(legacyImportance: Int?): Int =
        legacyImportance
            ?.takeIf { it in NotificationManager.IMPORTANCE_NONE until NotificationManager.IMPORTANCE_HIGH }
            ?: NotificationManager.IMPORTANCE_HIGH

    /** Safe to call on every start: an existing channel is left as the user set it. */
    @Synchronized
    fun ensure(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = context.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
            ?: return
        val legacy = manager.getNotificationChannel(LEGACY_ID)
        if (manager.getNotificationChannel(ID) == null) {
            manager.createNotificationChannel(
                NotificationChannel(ID, NAME, importanceFor(legacy?.importance)).apply {
                    description = DESCRIPTION
                    enableVibration(true)
                    vibrationPattern = VIBRATION_PATTERN
                    if (legacy == null) {
                        setSound(
                            RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION),
                            AudioAttributes.Builder()
                                .setUsage(AudioAttributes.USAGE_NOTIFICATION)
                                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                                .build(),
                        )
                    } else {
                        // The old channel had the default sound, so any other value,
                        // silence included, is what the user picked.
                        setSound(legacy.sound, legacy.audioAttributes)
                        setShowBadge(legacy.canShowBadge())
                        lockscreenVisibility = legacy.lockscreenVisibility
                    }
                },
            )
        }
        if (legacy != null) manager.deleteNotificationChannel(LEGACY_ID)
    }
}
