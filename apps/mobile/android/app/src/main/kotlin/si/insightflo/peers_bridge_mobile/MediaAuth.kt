package si.insightflo.peers_bridge_mobile

import java.net.URL
import java.net.URLDecoder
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
        // Servers may read `\` as `/` and `;` as matrix parameters.
        if ('\\' in path || ';' in path) return false
        val mediaPath = parse(mediaUrl)?.path ?: return false
        if (path == mediaPath) return true
        val prefix = mediaPath.substring(0, mediaPath.lastIndexOf('/') + 1)
        if (!prefix.endsWith("/attachments/") || !path.startsWith(prefix)) return false
        val id = path.substring(prefix.length)
        return id.isNotEmpty() && id != "." && id != ".." && '/' !in id && '%' !in id
    }

    /**
     * Whether [url] reaches the hub's scheme, host and port, even when it
     * carries userinfo. Used to decide what to BLOCK; never to grant
     * credentials (use [sameOrigin] or [isProtectedUrl] for that).
     */
    fun targetsHubOrigin(url: String, mediaUrl: String): Boolean {
        val x = runCatching { URL(url.trim()) }.getOrNull() ?: return false
        val y = parse(mediaUrl) ?: return false
        return x.protocol.equals(y.protocol, ignoreCase = true) &&
            x.host.equals(y.host, ignoreCase = true) &&
            effectivePort(x) == effectivePort(y)
    }

    /**
     * Removes `token` / `access_token` query parameters so page script and
     * redirects never see the hub token. Everything else is kept verbatim.
     */
    fun stripTokenQueryParam(url: String): String {
        val hash = url.indexOf('#')
        val fragment = if (hash >= 0) url.substring(hash) else ""
        val beforeFragment = if (hash >= 0) url.substring(0, hash) else url
        val question = beforeFragment.indexOf('?')
        if (question < 0) return url
        val kept = beforeFragment.substring(question + 1).split('&').filterNot { part ->
            val raw = part.substringBefore('=')
            val name = runCatching { URLDecoder.decode(raw, "UTF-8") }.getOrDefault(raw)
            name.equals("token", ignoreCase = true) || name.equals("access_token", ignoreCase = true)
        }
        val query = if (kept.isEmpty()) "" else kept.joinToString("&", prefix = "?")
        return beforeFragment.substring(0, question) + query + fragment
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
            .replaceFirst(Regex("^Bearer(\\s+|$)", RegexOption.IGNORE_CASE), "")
        if (bearer.isNotEmpty()) headers["Authorization"] = "Bearer $bearer"
        val session = cookie.trim()
        val clientId = cfClientId.trim()
        val clientSecret = cfClientSecret.trim()
        if (session.isNotEmpty()) headers["Cookie"] = session
        if (clientId.isNotEmpty()) headers["CF-Access-Client-Id"] = clientId
        if (clientSecret.isNotEmpty()) headers["CF-Access-Client-Secret"] = clientSecret
        return headers
    }
}
