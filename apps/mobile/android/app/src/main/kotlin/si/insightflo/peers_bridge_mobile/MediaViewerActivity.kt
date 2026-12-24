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
import java.net.HttpURLConnection
import java.net.URL
import org.json.JSONObject

/**
 * Full-screen authenticated media player / viewer for peers-bridge Android app.
 *
 * Video and audio play in a native [VideoView] that sends the hub credential
 * headers itself (including on Range requests while seeking). Images and HTML
 * render in a [WebView] whose hub attachment requests are re-issued with the
 * same headers. Credential scoping rules live in [MediaAuth].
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
    }

    private var webView: WebView? = null
    private var videoView: VideoView? = null
    private var mediaController: MediaController? = null
    private var resumePositionMs = 0
    private var autoPlayPending = true
    private var mediaUrl = ""

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        mediaUrl = intent.getStringExtra(EXTRA_URL).orEmpty().trim()
        val downloadUrl = intent.getStringExtra(EXTRA_DOWNLOAD_URL).orEmpty().trim().ifEmpty { mediaUrl }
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

        // Sync Cloudflare Access / session cookies into WebView CookieManager for the hub origin.
        val uri = Uri.parse(mediaUrl)
        val origin = "${uri.scheme ?: "https"}://${uri.authority.orEmpty()}"
        if (cookie.isNotEmpty() && origin.isNotEmpty()) {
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
            settings.domStorageEnabled = true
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
                ): WebResourceResponse? =
                    fetchWithCredentials(request, credentials, webViewUserAgent)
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
        CookieManager.getInstance().setAcceptThirdPartyCookies(wv, true)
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
        video.setOnPreparedListener {
            if (resumePositionMs > 0) video.seekTo(resumePositionMs)
            if (autoPlayPending) {
                autoPlayPending = false
                video.start()
            }
            if (kind == "audio") controller.show(0)
        }
        video.setOnErrorListener { _, _, _ ->
            controller.hide()
            video.visibility = View.INVISIBLE
            message.setTextColor(Color.parseColor("#FB7185"))
            message.text = if (kind == "audio") {
                "오디오를 재생하지 못했습니다. 우측 상단 '저장' 버튼을 눌러 기기에 저장해 보세요."
            } else {
                "영상을 재생하지 못했습니다. 우측 상단 '저장' 버튼을 눌러 기기에 저장해 보세요."
            }
            true
        }
        videoView = video
        mediaController = controller
        video.setVideoURI(Uri.parse(mediaUrl), headers)
        video.requestFocus()
    }

    /**
     * Re-issues a WebView GET for a hub attachment with credential headers.
     * Returns null (WebView loads it itself, without the Bearer token) for any
     * other URL, any redirect leaving the hub's attachments, or on failure.
     */
    private fun fetchWithCredentials(
        request: WebResourceRequest,
        credentials: Map<String, String>,
        userAgent: String,
    ): WebResourceResponse? {
        if (credentials.isEmpty() || !request.method.equals("GET", ignoreCase = true)) return null
        var currentUrl = request.url.toString()
        try {
            for (hop in 0 until 6) {
                if (!MediaAuth.isProtectedUrl(currentUrl, mediaUrl)) return null
                val target = URL(currentUrl)
                val conn = target.openConnection() as HttpURLConnection
                conn.instanceFollowRedirects = false
                conn.connectTimeout = 20_000
                conn.readTimeout = 60_000
                request.requestHeaders["Accept"]?.let { conn.setRequestProperty("Accept", it) }
                conn.setRequestProperty("User-Agent", userAgent)
                for ((name, value) in credentials) conn.setRequestProperty(name, value)
                // Prefer the WebView jar, which holds refreshed session cookies.
                CookieManager.getInstance().getCookie(currentUrl)
                    ?.let { conn.setRequestProperty("Cookie", it) }

                val status = conn.responseCode
                if (status in 300..399) {
                    val location = conn.getHeaderField("Location").orEmpty().trim()
                    conn.disconnect()
                    if (location.isEmpty()) return null
                    currentUrl = URL(target, location).toString()
                    continue
                }
                val contentType = conn.contentType.orEmpty()
                val mime = contentType.substringBefore(";").trim().ifEmpty { "application/octet-stream" }
                val charset = contentType.substringAfter("charset=", "")
                    .substringBefore(";").trim().trim('"').ifEmpty { null }
                val responseHeaders = LinkedHashMap<String, String>()
                for ((name, values) in conn.headerFields) {
                    if (name != null) responseHeaders[name] = values.joinToString(", ")
                }
                val stream = (if (status >= 400) conn.errorStream else conn.inputStream)
                    ?: "".byteInputStream()
                return WebResourceResponse(
                    mime,
                    charset,
                    status,
                    conn.responseMessage.orEmpty().ifEmpty { "OK" },
                    responseHeaders,
                    stream,
                )
            }
        } catch (_: Exception) {
            // Never log: URLs may carry a query token.
        }
        return null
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
        // HTML attachments can trigger downloads from third-party URLs.
        val trusted = MediaAuth.sameOrigin(url, mediaUrl)
        AttachmentDownloader.downloadAsync(
            context = this,
            url = url,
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
        pauseMediaPlayback()
        super.onPause()
    }

    override fun onStop() {
        pauseMediaPlayback()
        super.onStop()
    }

    override fun onResume() {
        super.onResume()
        try {
            webView?.onResume()
        } catch (_: Throwable) {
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
