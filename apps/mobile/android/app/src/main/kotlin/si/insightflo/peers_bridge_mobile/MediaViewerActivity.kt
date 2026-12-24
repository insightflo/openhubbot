package si.insightflo.peers_bridge_mobile

import android.annotation.SuppressLint
import android.app.Activity
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.MediaController
import android.widget.TextView
import android.widget.Toast
import android.widget.VideoView
import java.io.ByteArrayInputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale
import org.json.JSONObject

/**
 * Full-screen authenticated media player / viewer for peers-bridge Android app.
 *
 * Video and audio play in a native [VideoView] that sends the hub credential
 * headers itself (including on Range requests while seeking). Images and HTML
 * render in a [WebView] whose hub attachment requests are re-issued with the
 * same headers. Credential scoping rules live in [MediaAuth].
 *
 * HTML (and any other "file") attachments are untrusted: they run in a CSP
 * sandbox (opaque origin, so no cookies or storage), get no hub cookies in the
 * WebView jar, and may only GET hub attachments.
 */
class MediaViewerActivity : Activity() {
    companion object {
        const val EXTRA_URL = "url"
        const val EXTRA_DOWNLOAD_URL = "download_url"
        const val EXTRA_TITLE = "title"
        const val EXTRA_KIND = "kind" // "video" | "audio" | "image" | "file"
        const val EXTRA_COOKIE = "cookie"
        const val EXTRA_AUTH_TOKEN = "auth_token"
        const val EXTRA_USER_AGENT = "user_agent"
        const val EXTRA_CF_CLIENT_ID = "cf_client_id"
        const val EXTRA_CF_CLIENT_SECRET = "cf_client_secret"

        private const val SANDBOX_CSP = "sandbox allow-scripts allow-downloads allow-modals"
        private const val MAX_MEDIA_REDIRECTS = 3
        private val SKIPPED_RESPONSE_HEADERS = setOf(
            "set-cookie", "set-cookie2", "transfer-encoding", "connection", "keep-alive",
            "proxy-authenticate", "proxy-authorization", "te", "trailer", "upgrade",
        )
    }

    private var webView: WebView? = null
    private var videoView: VideoView? = null
    private var mediaController: MediaController? = null
    private var resumePositionMs = 0
    private var autoPlayPending = true
    private var videoPrepared = false
    private var videoFailed = false
    private var resumed = false
    private var isAudio = false
    private var mediaUrl = ""

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // Auth travels only in headers; the token never stays in a URL.
        mediaUrl = MediaAuth.stripTokenQueryParam(intent.getStringExtra(EXTRA_URL).orEmpty().trim())
        val downloadUrl = MediaAuth.stripTokenQueryParam(
            intent.getStringExtra(EXTRA_DOWNLOAD_URL).orEmpty().trim(),
        ).ifEmpty { mediaUrl }
        val title = intent.getStringExtra(EXTRA_TITLE).orEmpty().ifEmpty { "미디어 보기" }
        val kind = intent.getStringExtra(EXTRA_KIND).orEmpty().ifEmpty { "video" }
        val cookie = intent.getStringExtra(EXTRA_COOKIE).orEmpty().trim()
        val authToken = intent.getStringExtra(EXTRA_AUTH_TOKEN).orEmpty().trim()
        val userAgent = intent.getStringExtra(EXTRA_USER_AGENT).orEmpty().trim()
        val cfClientId = intent.getStringExtra(EXTRA_CF_CLIENT_ID).orEmpty().trim()
        val cfClientSecret = intent.getStringExtra(EXTRA_CF_CLIENT_SECRET).orEmpty().trim()

        if (mediaUrl.isEmpty()) {
            finish()
            return
        }

        val isHtmlDoc = kind != "video" && kind != "audio" && kind != "image"

        // Sync Cloudflare Access / session cookies into WebView CookieManager for the hub origin.
        // Only for our own image page: the other viewers send the Cookie header themselves.
        val uri = Uri.parse(mediaUrl)
        val origin = "${uri.scheme ?: "https"}://${uri.authority.orEmpty()}"
        if (kind == "image" && cookie.isNotEmpty() && origin.isNotEmpty()) {
            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            for (part in cookie.split(";")) {
                val trimmed = part.trim()
                if (trimmed.contains("=")) {
                    cm.setCookie(origin, "$trimmed; Path=/; Secure")
                }
            }
            cm.flush()
        }

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#0A0F18"))
            fitsSystemWindows = true
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
            setOnApplyWindowInsetsListener { view, insets ->
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    val bars = insets.getInsets(
                        WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout(),
                    )
                    view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                } else {
                    @Suppress("DEPRECATION")
                    view.setPadding(
                        insets.systemWindowInsetLeft,
                        insets.systemWindowInsetTop,
                        insets.systemWindowInsetRight,
                        insets.systemWindowInsetBottom,
                    )
                }
                insets
            }
        }

        val topBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#0B101A"))
            setPadding(24, 20, 24, 20)
        }

        val closeBtn = Button(this).apply {
            text = "닫기"
            setTextColor(Color.parseColor("#E8EEF8"))
            setBackgroundColor(Color.TRANSPARENT)
            setOnClickListener { finish() }
        }

        val titleView = TextView(this).apply {
            text = title
            setTextColor(Color.parseColor("#E8EEF8"))
            textSize = 15f
            maxLines = 1
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                setMargins(12, 0, 12, 0)
            }
        }

        val saveBtn = Button(this).apply {
            text = "저장"
            setTextColor(Color.parseColor("#2DD4BF"))
            setBackgroundColor(Color.TRANSPARENT)
            setOnClickListener {
                enqueueDownload(downloadUrl, title, cookie, authToken, cfClientId, cfClientSecret, userAgent)
            }
        }

        topBar.addView(closeBtn)
        topBar.addView(titleView)
        topBar.addView(saveBtn)
        root.addView(topBar)

        val credentials = MediaAuth.credentialHeaders(cookie, authToken, cfClientId, cfClientSecret)

        if (kind == "video" || kind == "audio") {
            showNativePlayer(root, kind, title, credentials, userAgent)
            return
        }

        val wv = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#0A0F18"))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = !isHtmlDoc
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.mediaPlaybackRequiresUserGesture = false
            settings.builtInZoomControls = (kind == "image")
            settings.displayZoomControls = false
            settings.loadWithOverviewMode = true
            settings.useWideViewPort = true
            if (userAgent.isNotEmpty()) {
                settings.userAgentString = userAgent
            }
            webChromeClient = WebChromeClient()
            val webViewUserAgent = settings.userAgentString.orEmpty()
            webViewClient = object : WebViewClient() {
                override fun shouldInterceptRequest(
                    view: WebView,
                    request: WebResourceRequest,
                ): WebResourceResponse? {
                    if (isHtmlDoc) {
                        val url = request.url.toString()
                        // Anything else on the hub would reach other APIs with ambient cookies.
                        if (MediaAuth.targetsHubOrigin(url, mediaUrl) &&
                            (!request.method.equals("GET", ignoreCase = true) ||
                                !MediaAuth.isProtectedUrl(url, mediaUrl))
                        ) {
                            return blockedResponse()
                        }
                    }
                    return fetchWithCredentials(request, credentials, webViewUserAgent, isHtmlDoc)
                }
            }
            setDownloadListener { dlUrl, _, _, mime, _ ->
                enqueueDownload(dlUrl.ifBlank { downloadUrl }, title, cookie, authToken, cfClientId, cfClientSecret, userAgent, mime)
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f,
            )
        }
        CookieManager.getInstance().setAcceptThirdPartyCookies(wv, false)
        webView = wv
        root.addView(wv)
        setContentView(root)
        root.requestApplyInsets()

        val safeSrc = JSONObject.quote(mediaUrl)
        val safeTitle = JSONObject.quote(title)
        val html = when (kind) {
            "image" -> """
<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=5,user-scalable=yes">
<style>
  html,body{margin:0;min-height:100%;background:#0a0f18;display:flex;align-items:center;justify-content:center}
  img{max-width:100vw;max-height:100vh;object-fit:contain}
</style>
</head>
<body>
  <img id="im" alt="">
  <script>
    const im = document.getElementById('im');
    im.src = $safeSrc;
    im.alt = $safeTitle;
  </script>
</body>
</html>
""".trimIndent()
            else -> ""
        }

        if (html.isNotEmpty()) {
            wv.loadDataWithBaseURL("$origin/", html, "text/html", "utf-8", null)
        } else {
            // No loadUrl headers: WebView would replay them across cross-origin
            // redirects. shouldInterceptRequest adds them per hub request.
            wv.loadUrl(mediaUrl)
        }
    }

    private fun showNativePlayer(
        root: LinearLayout,
        kind: String,
        title: String,
        credentials: Map<String, String>,
        userAgent: String,
    ) {
        val headers = LinkedHashMap(credentials)
        if (userAgent.isNotEmpty()) headers["User-Agent"] = userAgent
        // MediaPlayer replays custom headers on redirects; refuse other hosts.
        headers["android-allow-cross-domain-redirect"] = "false"

        val stage = FrameLayout(this).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
        }
        val video = VideoView(this)
        stage.addView(
            video,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
                Gravity.CENTER,
            ),
        )
        val message = TextView(this).apply {
            text = if (kind == "audio") title else ""
            setTextColor(Color.parseColor("#E8EEF8"))
            textSize = 14f
            gravity = Gravity.CENTER
            setPadding(48, 48, 48, 48)
        }
        stage.addView(
            message,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.CENTER,
            ),
        )
        root.addView(stage)
        setContentView(root)
        root.requestApplyInsets()

        val controller = MediaController(this)
        controller.setAnchorView(stage)
        video.setMediaController(controller)
        isAudio = kind == "audio"
        video.setOnPreparedListener {
            videoPrepared = true
            if (resumePositionMs > 0) video.seekTo(resumePositionMs)
            if (autoPlayPending && resumed) {
                autoPlayPending = false
                video.start()
            }
            if (kind == "audio") controller.show(0)
        }
        val showError = { text: String ->
            videoFailed = true
            controller.hide()
            video.visibility = View.INVISIBLE
            message.setTextColor(Color.parseColor("#FB7185"))
            message.text = text
        }
        val playbackError = if (kind == "audio") {
            "오디오를 재생하지 못했습니다. 우측 상단 '저장' 버튼을 눌러 기기에 저장해 보세요."
        } else {
            "영상을 재생하지 못했습니다. 우측 상단 '저장' 버튼을 눌러 기기에 저장해 보세요."
        }
        video.setOnErrorListener { _, _, _ ->
            showError(playbackError)
            true
        }
        videoView = video
        mediaController = controller
        // MediaPlayer's redirect guard ignores the port, so resolve redirects first.
        val preflightHeaders = LinkedHashMap(headers)
        preflightHeaders.remove("android-allow-cross-domain-redirect")
        Thread {
            val finalUrl = resolveMediaRedirects(mediaUrl, preflightHeaders)
            runOnUiThread {
                if (isFinishing || isDestroyed || videoView !== video) return@runOnUiThread
                if (finalUrl == null) {
                    showError("안전하게 연결할 수 없어 재생을 중단했습니다.")
                } else {
                    val playHeaders =
                        if (MediaAuth.sameOrigin(finalUrl, mediaUrl)) headers else emptyMap<String, String>()
                    video.setVideoURI(Uri.parse(finalUrl), playHeaders)
                    video.requestFocus()
                }
            }
        }.start()
    }

    /**
     * Follows up to [MAX_MEDIA_REDIRECTS] same-origin redirects. Returns null if
     * one leaves the hub origin, the chain is too long, or the request fails.
     */
    private fun resolveMediaRedirects(start: String, headers: Map<String, String>): String? {
        var currentUrl = start
        for (hop in 0..MAX_MEDIA_REDIRECTS) {
            var conn: HttpURLConnection? = null
            try {
                val target = URL(currentUrl)
                conn = target.openConnection() as HttpURLConnection
                conn.instanceFollowRedirects = false
                conn.connectTimeout = 20_000
                conn.readTimeout = 20_000
                for ((name, value) in headers) conn.setRequestProperty(name, value)
                conn.setRequestProperty("Range", "bytes=0-0")
                if (conn.responseCode !in 300..399) return currentUrl
                val location = conn.getHeaderField("Location").orEmpty().trim()
                if (location.isEmpty()) return null
                val next = MediaAuth.stripTokenQueryParam(URL(target, location).toString())
                if (!MediaAuth.sameOrigin(next, mediaUrl)) return null
                currentUrl = next
            } catch (_: Exception) {
                // Never log: URLs may carry a query token.
                return null
            } finally {
                conn?.disconnect()
            }
        }
        return null
    }

    private fun blockedResponse(status: Int = 403, reason: String = "Forbidden"): WebResourceResponse =
        WebResourceResponse(
            "text/plain",
            "utf-8",
            status,
            reason,
            emptyMap<String, String>(),
            ByteArrayInputStream(ByteArray(0)),
        )

    /**
     * Re-issues a WebView GET for a hub attachment with credential headers.
     * Returns null (WebView loads it itself, without the Bearer token) only for
     * requests that are not hub attachment GETs. Once a request is one, failures
     * and redirects leaving the attachments are answered here, so the WebView
     * never repeats it unauthenticated or outside the sandbox.
     */
    private fun fetchWithCredentials(
        request: WebResourceRequest,
        credentials: Map<String, String>,
        userAgent: String,
        isHtmlDoc: Boolean,
    ): WebResourceResponse? {
        // HTML is always fetched here, even without credentials, to add the sandbox.
        if (credentials.isEmpty() && !isHtmlDoc) return null
        if (!request.method.equals("GET", ignoreCase = true)) return null
        var currentUrl = request.url.toString()
        if (!MediaAuth.isProtectedUrl(currentUrl, mediaUrl)) return null
        for (hop in 0 until 6) {
            var conn: HttpURLConnection? = null
            var transferred = false
            try {
                val target = URL(currentUrl)
                conn = target.openConnection() as HttpURLConnection
                conn.instanceFollowRedirects = false
                conn.connectTimeout = 20_000
                conn.readTimeout = 60_000
                request.requestHeaders["Accept"]?.let { conn.setRequestProperty("Accept", it) }
                if (userAgent.isNotEmpty()) conn.setRequestProperty("User-Agent", userAgent)
                for ((name, value) in credentials) conn.setRequestProperty(name, value)
                if (!isHtmlDoc) {
                    // Prefer the WebView jar, which holds refreshed session cookies.
                    CookieManager.getInstance().getCookie(currentUrl)
                        ?.takeIf { it.isNotBlank() }
                        ?.let { conn.setRequestProperty("Cookie", it) }
                }

                val status = conn.responseCode
                // WebResourceResponse rejects 3xx statuses (304 included), and we
                // send no conditional headers, so 304 is treated as a failure.
                if (status == HttpURLConnection.HTTP_NOT_MODIFIED) {
                    return blockedResponse(502, "Unexpected Not Modified")
                }
                if (status in 300..399) {
                    val location = conn.getHeaderField("Location").orEmpty().trim()
                    if (location.isEmpty()) return blockedResponse()
                    currentUrl = URL(target, location).toString()
                    if (!MediaAuth.isProtectedUrl(currentUrl, mediaUrl)) return blockedResponse()
                    continue
                }
                val contentType = conn.contentType.orEmpty()
                val mime = contentType.substringBefore(";").trim().ifEmpty { "application/octet-stream" }
                val charset = contentType.substringAfter("charset=", "")
                    .substringBefore(";").trim().trim('"').ifEmpty { null }
                val responseHeaders = LinkedHashMap<String, String>()
                var upstreamCsp = ""
                for ((name, values) in conn.headerFields) {
                    if (name == null) continue
                    val lower = name.lowercase(Locale.ROOT)
                    if (lower in SKIPPED_RESPONSE_HEADERS) continue
                    // CORS grants would let the sandboxed page read hub responses.
                    if (isHtmlDoc && lower.startsWith("access-control-")) continue
                    if (isHtmlDoc && lower == "content-security-policy") {
                        upstreamCsp = values.joinToString(", ")
                        continue
                    }
                    responseHeaders[name] = values.joinToString(", ")
                }
                if (isHtmlDoc) {
                    // Comma-separated policies are all enforced.
                    responseHeaders["Content-Security-Policy"] =
                        if (upstreamCsp.isEmpty()) SANDBOX_CSP else "$upstreamCsp, $SANDBOX_CSP"
                }
                val body = if (status >= 400) conn.errorStream else conn.inputStream
                val stream = body ?: ByteArrayInputStream(ByteArray(0))
                val response = WebResourceResponse(
                    mime,
                    charset,
                    status,
                    conn.responseMessage.orEmpty().ifEmpty { "OK" },
                    responseHeaders,
                    stream,
                )
                // The WebView now owns the stream; disconnecting would cut it off.
                transferred = body != null
                return response
            } catch (_: Exception) {
                // Never log: URLs may carry a query token.
                return blockedResponse(502, "Bad Gateway")
            } finally {
                if (!transferred) conn?.disconnect()
            }
        }
        return blockedResponse()
    }

    private fun enqueueDownload(
        url: String,
        filename: String,
        cookie: String,
        authToken: String,
        cfClientId: String,
        cfClientSecret: String,
        userAgent: String,
        mimeType: String = "",
    ) {
        Toast.makeText(this, "다운로드 중: $filename", Toast.LENGTH_SHORT).show()
        // HTML attachments can trigger downloads from any URL, hub APIs included.
        val cleanUrl = MediaAuth.stripTokenQueryParam(url)
        val trusted = MediaAuth.isProtectedUrl(cleanUrl, mediaUrl)
        AttachmentDownloader.downloadAsync(
            context = this,
            url = if (trusted) cleanUrl else url,
            filename = filename,
            mimeType = mimeType,
            cookie = if (trusted) cookie else "",
            authToken = if (trusted) authToken else "",
            cfClientId = if (trusted) cfClientId else "",
            cfClientSecret = if (trusted) cfClientSecret else "",
            userAgent = userAgent,
        ) { res ->
            if (res.ok) {
                Toast.makeText(this, "저장 완료 (Downloads): ${res.filename}", Toast.LENGTH_LONG).show()
            } else {
                Toast.makeText(this, "다운로드 실패: ${res.error}", Toast.LENGTH_LONG).show()
            }
        }
    }

    private fun pauseMediaPlayback() {
        videoView?.let { video ->
            val position = video.currentPosition
            if (position > 0) resumePositionMs = position
            video.pause()
            mediaController?.hide()
        }
        val wv = webView ?: return
        try {
            wv.onPause()
        } catch (_: Throwable) {
        }
        try {
            wv.evaluateJavascript(
                "(function(){try{document.querySelectorAll('video,audio').forEach(function(e){try{e.pause();}catch(_){}});}catch(_){}})();",
                null,
            )
        } catch (_: Throwable) {
        }
    }

    override fun onPause() {
        resumed = false
        pauseMediaPlayback()
        super.onPause()
    }

    override fun onStop() {
        pauseMediaPlayback()
        super.onStop()
    }

    override fun onResume() {
        super.onResume()
        resumed = true
        try {
            webView?.onResume()
        } catch (_: Throwable) {
        }
        val video = videoView ?: return
        if (videoFailed) return
        // Stays paused unless it never started; a recreated surface re-seeks in onPrepared.
        if (resumePositionMs > 0) video.seekTo(resumePositionMs)
        if (videoPrepared && autoPlayPending) {
            autoPlayPending = false
            video.start()
        }
        if (isAudio && videoPrepared) {
            // Posted so the controller's anchor window is attached.
            video.post { if (resumed && videoView === video) mediaController?.show(0) }
        }
    }

    override fun onDestroy() {
        videoView?.stopPlayback()
        videoView = null
        mediaController = null
        webView?.let {
            try {
                it.stopLoading()
                it.destroy()
            } catch (_: Throwable) {
            }
        }
        webView = null
        super.onDestroy()
    }
}
