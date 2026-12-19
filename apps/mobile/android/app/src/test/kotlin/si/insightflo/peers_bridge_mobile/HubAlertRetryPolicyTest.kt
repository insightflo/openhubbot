package si.insightflo.peers_bridge_mobile

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HubAlertRetryPolicyTest {
    @Test
    fun `backoff schedule matches spec and caps at ten minutes`() {
        assertEquals(
            listOf(10_000L, 30_000L, 60_000L, 180_000L, 600_000L),
            HubAlertRetryPolicy.reconnectBackoffMs.toList(),
        )
        assertEquals(10_000L, HubAlertRetryPolicy.backoffDelayMs(0))
        assertEquals(30_000L, HubAlertRetryPolicy.backoffDelayMs(1))
        assertEquals(60_000L, HubAlertRetryPolicy.backoffDelayMs(2))
        assertEquals(180_000L, HubAlertRetryPolicy.backoffDelayMs(3))
        assertEquals(600_000L, HubAlertRetryPolicy.backoffDelayMs(4))
        assertEquals(600_000L, HubAlertRetryPolicy.backoffDelayMs(5))
        assertEquals(600_000L, HubAlertRetryPolicy.backoffDelayMs(11))
        assertEquals(600_000L, HubAlertRetryPolicy.backoffDelayMs(12))
        assertEquals(600_000L, HubAlertRetryPolicy.backoffDelayMs(1_000))
    }

    @Test
    fun `negative failure counts clamp to the first backoff step`() {
        assertEquals(10_000L, HubAlertRetryPolicy.backoffDelayMs(-1))
        assertEquals(10_000L, HubAlertRetryPolicy.backoffDelayMs(-42))
    }

    @Test
    fun `auth failures stop retrying immediately`() {
        assertTrue(HubAlertRetryPolicy.shouldStopOnFailure(401))
        assertTrue(HubAlertRetryPolicy.shouldStopOnFailure(403))
        assertFalse(HubAlertRetryPolicy.shouldStopOnFailure(0))
        assertFalse(HubAlertRetryPolicy.shouldStopOnFailure(200))
        assertFalse(HubAlertRetryPolicy.shouldStopOnFailure(204))
        assertFalse(HubAlertRetryPolicy.shouldStopOnFailure(301))
        assertFalse(HubAlertRetryPolicy.shouldStopOnFailure(400))
        assertFalse(HubAlertRetryPolicy.shouldStopOnFailure(404))
        assertFalse(HubAlertRetryPolicy.shouldStopOnFailure(429))
        assertFalse(HubAlertRetryPolicy.shouldStopOnFailure(500))
        assertFalse(HubAlertRetryPolicy.shouldStopOnFailure(502))
        assertFalse(HubAlertRetryPolicy.shouldStopOnFailure(503))
    }

    @Test
    fun `service stops only after twelve consecutive failures`() {
        assertEquals(12, HubAlertRetryPolicy.MAX_CONSECUTIVE_FAILURES)
        assertFalse(HubAlertRetryPolicy.shouldStopOnConsecutiveFailures(0))
        assertFalse(HubAlertRetryPolicy.shouldStopOnConsecutiveFailures(1))
        assertFalse(HubAlertRetryPolicy.shouldStopOnConsecutiveFailures(11))
        assertTrue(HubAlertRetryPolicy.shouldStopOnConsecutiveFailures(12))
        assertTrue(HubAlertRetryPolicy.shouldStopOnConsecutiveFailures(13))
        assertTrue(HubAlertRetryPolicy.shouldStopOnConsecutiveFailures(100))
    }
}
