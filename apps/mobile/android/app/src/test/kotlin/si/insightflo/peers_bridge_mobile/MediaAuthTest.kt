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

    @Test
    fun whitespaceOnlyCredentialsEmitNoHeaders() {
        assertTrue(MediaAuth.credentialHeaders("  ", "Bearer   ", " \t", "\n").isEmpty())
        assertTrue(MediaAuth.credentialHeaders("", "bearer", "", "").isEmpty())
        assertEquals(
            mapOf("Cookie" to "c=1", "CF-Access-Client-Id" to "i", "CF-Access-Client-Secret" to "s"),
            MediaAuth.credentialHeaders(" c=1 ", "", " i ", " s "),
        )
    }

    @Test
    fun protectedUrlRejectsBackslashAndMatrixParams() {
        assertFalse(MediaAuth.isProtectedUrl("https://hub.example.com/attachments/..\\messages", media))
        assertFalse(MediaAuth.isProtectedUrl("https://hub.example.com/attachments/a;b", media))
        assertFalse(MediaAuth.isProtectedUrl("https://hub.example.com/attachments;x/a", media))
    }

    @Test
    fun targetsHubOriginIgnoresUserInfo() {
        assertTrue(MediaAuth.targetsHubOrigin("https://a@hub.example.com/messages", media))
        assertTrue(MediaAuth.targetsHubOrigin("https://HUB.example.com:443/messages", media))
        assertFalse(MediaAuth.targetsHubOrigin("https://hub.example.com@evil.net/x", media))
        assertFalse(MediaAuth.targetsHubOrigin("https://hub.example.com:8443/x", media))
        assertFalse(MediaAuth.targetsHubOrigin("data:text/html,hi", media))
    }

    @Test
    fun stripTokenQueryParamKeepsEverythingElse() {
        val base = "https://hub.example.com/attachments/abc"
        val cases = mapOf(
            "$base?token=abc" to base,
            "$base?foo=1&token=abc&bar=2#frag" to "$base?foo=1&bar=2#frag",
            "$base?inline=1&access_token=x" to "$base?inline=1",
            "$base?TOKEN=a&Access_Token=b&tok%65n=c" to base,
            "$base?token&token=" to base,
            "$base?q=a%26b&mytoken=1&x" to "$base?q=a%26b&mytoken=1&x",
            "$base#?token=abc" to "$base#?token=abc",
            "$base?bad%zz=1&token=a" to "$base?bad%zz=1",
            base to base,
            "" to "",
        )
        for ((input, expected) in cases) {
            assertEquals(input, expected, MediaAuth.stripTokenQueryParam(input))
        }
    }
}
