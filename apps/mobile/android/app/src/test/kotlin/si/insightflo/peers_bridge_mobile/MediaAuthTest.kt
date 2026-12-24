package si.insightflo.peers_bridge_mobile

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MediaAuthTest {
    private val media = "https://hub.example.com/attachments/abc?inline=1"

    @Test
    fun sameOriginRequiresSchemeHostAndPort() {
        assertTrue(MediaAuth.sameOrigin("https://HUB.example.com:443/x", media))
        assertFalse(MediaAuth.sameOrigin("http://hub.example.com/x", media))
        assertFalse(MediaAuth.sameOrigin("https://hub.example.com:8443/x", media))
        assertFalse(MediaAuth.sameOrigin("https://hub.example.com.evil.net/x", media))
        assertFalse(MediaAuth.sameOrigin("https://evil.net/https://hub.example.com/", media))
        assertFalse(MediaAuth.sameOrigin("https://hub.example.com@evil.net/x", media))
        assertFalse(MediaAuth.sameOrigin("data:text/html,hi", media))
        assertFalse(MediaAuth.sameOrigin("not a url", media))
    }

    @Test
    fun protectedUrlIsLimitedToAttachments() {
        assertTrue(MediaAuth.isProtectedUrl(media, media))
        assertTrue(MediaAuth.isProtectedUrl("https://hub.example.com/attachments/def", media))
        assertFalse(MediaAuth.isProtectedUrl("https://hub.example.com/messages", media))
        assertFalse(MediaAuth.isProtectedUrl("https://hub.example.com/attachments/", media))
        assertFalse(MediaAuth.isProtectedUrl("https://hub.example.com/attachments/a/b", media))
        assertFalse(MediaAuth.isProtectedUrl("https://hub.example.com/attachments/%2e%2e", media))
        assertFalse(MediaAuth.isProtectedUrl("https://evil.net/attachments/abc", media))
    }

    @Test
    fun protectedUrlHonorsHubPathPrefix() {
        val prefixed = "https://hub.example.com/hub/attachments/abc"
        assertTrue(MediaAuth.isProtectedUrl("https://hub.example.com/hub/attachments/def", prefixed))
        assertFalse(MediaAuth.isProtectedUrl("https://hub.example.com/attachments/def", prefixed))
    }

    @Test
    fun credentialHeadersNormalizeBearerAndSkipEmpty() {
        assertEquals(mapOf("Authorization" to "Bearer t"), MediaAuth.credentialHeaders("", "Bearer t", "", ""))
        assertEquals(
            mapOf(
                "Authorization" to "Bearer t",
                "Cookie" to "c=1",
                "CF-Access-Client-Id" to "i",
                "CF-Access-Client-Secret" to "s",
            ),
            MediaAuth.credentialHeaders("c=1", " t ", "i", "s"),
        )
        assertTrue(MediaAuth.credentialHeaders("", "  ", "", "").isEmpty())
    }
}
