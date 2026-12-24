package si.insightflo.peers_bridge_mobile

import java.net.URL
import java.util.Locale

/**
 * Credential scoping rules for [MediaViewerActivity].
 *
 * Kept free of Android types so it runs in host unit tests. Every decision
 * fails closed: an unparsable URL never receives hub credentials.
 */
object MediaAuth {
    private fun parse(raw: String): URL? {
        val url = runCatching { URL(raw.trim()) }.getOrNull() ?: return null
        val scheme = url.protocol.lowercase(Locale.ROOT)
        if (scheme != "http" && scheme != "https") return null
        if (url.host.isNullOrEmpty() || url.userInfo != null) return null
        return url
    }

    private fun effectivePort(url: URL): Int = if (url.port == -1) url.defaultPort else url.port

    /** Exact origin match: scheme, host and effective port. */
    fun sameOrigin(a: String, b: String): Boolean {
        val x = parse(a) ?: return false
        val y = parse(b) ?: return false
        return x.protocol.equals(y.protocol, ignoreCase = true) &&
            x.host.equals(y.host, ignoreCase = true) &&
            effectivePort(x) == effectivePort(y)
    }

    /**
     * Whether a WebView request may carry hub credentials: the media itself, or
     * a sibling attachment on the same origin. Deliberately narrower than "same
     * origin" so script inside an HTML attachment cannot call other hub APIs
     * with the user's token.
     */
    fun isProtectedUrl(url: String, mediaUrl: String): Boolean {
        if (!sameOrigin(url, mediaUrl)) return false
        val path = parse(url)?.path ?: return false
        val mediaPath = parse(mediaUrl)?.path ?: return false
        if (path == mediaPath) return true
        val prefix = mediaPath.substring(0, mediaPath.lastIndexOf('/') + 1)
        if (!prefix.endsWith("/attachments/") || !path.startsWith(prefix)) return false
        val id = path.substring(prefix.length)
        return id.isNotEmpty() && id != "." && id != ".." && '/' !in id && '%' !in id
    }

    /** Hub credential headers. Callers must scope these to the hub origin. */
    fun credentialHeaders(
        cookie: String,
        authToken: String,
        cfClientId: String,
        cfClientSecret: String,
    ): Map<String, String> {
        val headers = LinkedHashMap<String, String>()
        val bearer = authToken.trim()
            .replaceFirst(Regex("^Bearer\\s+", RegexOption.IGNORE_CASE), "")
        if (bearer.isNotEmpty()) headers["Authorization"] = "Bearer $bearer"
        if (cookie.isNotEmpty()) headers["Cookie"] = cookie
        if (cfClientId.isNotEmpty()) headers["CF-Access-Client-Id"] = cfClientId
        if (cfClientSecret.isNotEmpty()) headers["CF-Access-Client-Secret"] = cfClientSecret
        return headers
    }
}
