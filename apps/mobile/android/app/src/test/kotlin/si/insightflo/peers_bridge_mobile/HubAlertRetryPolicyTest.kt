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
    fun `an unreachable hub is reported after about fifteen minutes of retries`() {
        val waitedMs = (0 until HubAlertRetryPolicy.WARN_AFTER_CONSECUTIVE_FAILURES - 1)
            .sumOf { HubAlertRetryPolicy.backoffDelayMs(it) }
        assertEquals(880_000L, waitedMs)
        assertFalse(HubAlertRetryPolicy.shouldWarnUnreachable(5))
        assertTrue(HubAlertRetryPolicy.shouldWarnUnreachable(6))
        assertTrue(HubAlertRetryPolicy.shouldWarnUnreachable(100))
    }

    @Test
    fun `an expired Access login is told apart from other redirects`() {
        assertTrue(
            HubAlertRetryPolicy.isLoginRedirect(302, "https://team.cloudflareaccess.com/cdn-cgi/access/login/x"),
        )
        assertTrue(HubAlertRetryPolicy.isLoginRedirect(302, "/cdn-cgi/access/login"))
        assertFalse(HubAlertRetryPolicy.isLoginRedirect(302, "https://hub.example.com/api/stream"))
        assertFalse(HubAlertRetryPolicy.isLoginRedirect(200, "https://team.cloudflareaccess.com/"))
    }

    @Test
    fun `lastSeen restore only applies to the same normalized hub url`() {
        assertTrue(
            HubAlertRetryPolicy.shouldRestoreLastSeenForUrl(
                "https://hub.example.com",
                "https://hub.example.com/",
            ),
        )
        assertTrue(
            HubAlertRetryPolicy.shouldRestoreLastSeenForUrl(
                "HTTPS://HUB.EXAMPLE.COM ",
                "https://hub.example.com",
            ),
        )
        assertFalse(
            HubAlertRetryPolicy.shouldRestoreLastSeenForUrl(
                "https://hub1.example.com",
                "https://hub2.example.com",
            ),
        )
        assertFalse(
            HubAlertRetryPolicy.shouldRestoreLastSeenForUrl(null, "https://hub.example.com"),
        )
        assertFalse(
            HubAlertRetryPolicy.shouldRestoreLastSeenForUrl("", "https://hub.example.com"),
        )
    }

    @Test
    fun `connection state notification titles accurately reflect live state`() {
        assertEquals(
            "peers-bridge 백그라운드 알림 연결됨",
            HubAlertConnectionState.notificationTitle(HubAlertConnectionState.CONNECTED),
        )
        assertEquals(
            "peers-bridge 백그라운드 알림 연결 중",
            HubAlertConnectionState.notificationTitle(HubAlertConnectionState.CONNECTING),
        )
        assertEquals(
            "peers-bridge 백그라운드 알림 재연결 중",
            HubAlertConnectionState.notificationTitle(HubAlertConnectionState.RECONNECTING),
        )
        assertEquals(
            "peers-bridge 앱 실행 중 (백그라운드 대기)",
            HubAlertConnectionState.notificationTitle(HubAlertConnectionState.PAUSED_FOREGROUND),
        )
        assertEquals(
            "peers-bridge 인증 오류로 알림 중지됨",
            HubAlertConnectionState.notificationTitle(HubAlertConnectionState.AUTH_ERROR),
        )
        assertEquals(
            "peers-bridge 시간 초과로 알림 중지됨",
            HubAlertConnectionState.notificationTitle(HubAlertConnectionState.TIMED_OUT),
        )
        assertEquals(
            "peers-bridge 연결 끊김",
            HubAlertConnectionState.notificationTitle(HubAlertConnectionState.DISCONNECTED),
        )
        assertEquals(
            "peers-bridge 백그라운드 알림 중지됨",
            HubAlertConnectionState.notificationTitle(HubAlertConnectionState.STOPPED),
        )
    }
}
