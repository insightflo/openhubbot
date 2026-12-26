package si.insightflo.peers_bridge_mobile

import android.app.NotificationManager
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

class AlertNotificationChannelTest {
    @Test
    fun `new installs alert at high importance`() {
        assertEquals(
            NotificationManager.IMPORTANCE_HIGH,
            AlertNotificationChannel.importanceFor(null),
        )
    }

    @Test
    fun `an untouched old channel stays at high importance`() {
        assertEquals(
            NotificationManager.IMPORTANCE_HIGH,
            AlertNotificationChannel.importanceFor(NotificationManager.IMPORTANCE_HIGH),
        )
    }

    @Test
    fun `a channel the user blocked or lowered keeps that choice`() {
        for (chosen in listOf(
            NotificationManager.IMPORTANCE_NONE,
            NotificationManager.IMPORTANCE_LOW,
            NotificationManager.IMPORTANCE_DEFAULT,
        )) {
            assertEquals(chosen, AlertNotificationChannel.importanceFor(chosen))
        }
    }

    @Test
    fun `an unspecified importance is not copied`() {
        assertEquals(
            NotificationManager.IMPORTANCE_HIGH,
            AlertNotificationChannel.importanceFor(NotificationManager.IMPORTANCE_UNSPECIFIED),
        )
    }

    @Test
    fun `the id differs from the channel frozen without vibration`() {
        assertNotEquals(AlertNotificationChannel.LEGACY_ID, AlertNotificationChannel.ID)
    }
}
