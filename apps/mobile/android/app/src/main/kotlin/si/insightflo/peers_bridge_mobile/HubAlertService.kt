package si.insightflo.peers_bridge_mobile

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.os.Build
import android.os.IBinder
import android.util.Log
import java.io.BufferedReader
import java.io.InputStream
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.util.concurrent.atomic.AtomicInteger
import org.json.JSONArray
import org.json.JSONObject

/**
 * Pure reconnect policy for the background SSE loop. Retries back off to ten
 * minutes but never give up: a hub or network that comes back overnight must
 * still deliver alerts. Only a rejected login stops the loop. Kept free of
 * Android types so it can be unit tested directly (see HubAlertRetryPolicyTest).
 */
object HubAlertRetryPolicy {
    val reconnectBackoffMs: LongArray =
        longArrayOf(10_000L, 30_000L, 60_000L, 180_000L, 600_000L)

    /** About 15 minutes of failed reconnects with a working network. */
    const val WARN_AFTER_CONSECUTIVE_FAILURES: Int = 6
    const val OFFLINE_RETRY_DELAY_MS: Long = 60_000L

    fun backoffDelayMs(consecutiveFailures: Int): Long =
        reconnectBackoffMs[consecutiveFailures.coerceIn(0, reconnectBackoffMs.lastIndex)]

    fun shouldStopOnFailure(httpCode: Int): Boolean = httpCode == 401 || httpCode == 403

    /** Cloudflare Access answers an expired login with a redirect, not a 401. */
    fun isLoginRedirect(httpCode: Int, location: String): Boolean =
        httpCode in 300..399 &&
            (location.contains("cloudflareaccess.com", ignoreCase = true) ||
                location.contains("/cdn-cgi/access", ignoreCase = true))

    fun shouldWarnUnreachable(consecutiveFailures: Int): Boolean =
        consecutiveFailures >= WARN_AFTER_CONSECUTIVE_FAILURES

    fun shouldRestoreLastSeenForUrl(previousUrl: String?, nextUrl: String?): Boolean {
        val prev = previousUrl?.trim()?.trimEnd('/').orEmpty()
        val next = nextUrl?.trim()?.trimEnd('/').orEmpty()
        return prev.isNotEmpty() && prev.equals(next, ignoreCase = true)
    }
}

/**
 * Pure connection-state constants and notification title mapping shared by
 * HubAlertService, MainActivity, and JVM unit tests.
 */
object HubAlertConnectionState {
    const val STOPPED = "stopped"
    const val CONNECTING = "connecting"
    const val CONNECTED = "connected"
    const val RECONNECTING = "reconnecting"
    const val PAUSED_FOREGROUND = "paused_foreground"
    const val AUTH_ERROR = "auth_error"
    const val TIMED_OUT = "timed_out"
    const val DISCONNECTED = "disconnected"

    fun notificationTitle(state: String): String = when (state) {
        CONNECTED -> "peers-bridge 백그라운드 알림 연결됨"
        CONNECTING -> "peers-bridge 백그라운드 알림 연결 중"
        RECONNECTING -> "peers-bridge 백그라운드 알림 재연결 중"
        PAUSED_FOREGROUND -> "peers-bridge 앱 실행 중 (백그라운드 대기)"
        AUTH_ERROR -> "peers-bridge 인증 오류로 알림 중지됨"
        TIMED_OUT -> "peers-bridge 시간 초과로 알림 중지됨"
        DISCONNECTED -> "peers-bridge 연결 끊김"
        else -> "peers-bridge 백그라운드 알림 중지됨"
    }
}

class HubAlertService : Service() {
    companion object {
        private const val TAG = "HubAlertService"
        const val ACTION_START = "si.insightflo.peers_bridge.action.BG_ALERTS_START"
        const val ACTION_STOP = "si.insightflo.peers_bridge.action.BG_ALERTS_STOP"
        const val EXTRA_URL = "url"
        const val EXTRA_TOKEN = "token"
        const val EXTRA_HUB_NAME = "hubName"
        const val EXTRA_MY_PEER_ID = "myPeerId"
        const val EXTRA_CF_CLIENT_ID = "cfClientId"
        const val EXTRA_CF_CLIENT_SECRET = "cfClientSecret"
        const val EXTRA_COOKIE = "cookie"
        const val EXTRA_USER_AGENT = "userAgent"
        const val EXTRA_NOTIFICATION_PAYLOAD = "notificationPayload"

        private const val PREFS_NAME = "peers_bridge_bg_service"
        private const val PREF_LAST_SEEN_MSG_ID = "last_seen_msg_id"
        private const val PREF_CONN_STATE = "connection_state"
        private const val PREF_LAST_CONNECTED_AT_MS = "last_connected_at_ms"
        private const val PREF_LAST_ERROR = "last_error"
        private const val STATUS_CHANNEL_ID = "peers_bridge_bg_status"
        private const val ALERT_CHANNEL_ID = "peers_bridge_messages"
        private const val STATUS_NOTIFICATION_ID = 4100
        private const val CONNECTION_ALERT_NOTIFICATION_ID = 4101
        private val nextAlertNotificationId = AtomicInteger(55000)
        @Suppress("PLATFORM_CLASS_MAPPED_TO_KOTLIN")
        private val foregroundLock = Object()

        @Volatile
        private var activeInstance: HubAlertService? = null

        @Volatile
        private var statusListener: ((Map<String, Any>) -> Unit)? = null

        @Volatile
        var isRunning = false
            private set

        @Volatile
        var currentState: String = HubAlertConnectionState.STOPPED
            private set

        @Volatile
        var lastConnectedAtMs: Long = 0L
            private set

        @Volatile
        var lastError: String = ""
            private set

        fun setStatusListener(listener: ((Map<String, Any>) -> Unit)?) {
            statusListener = listener
        }

        fun getLastSeenMsgId(context: Context): Long {
            val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            val persisted = prefs.getLong(PREF_LAST_SEEN_MSG_ID, 0L)
            val live = activeInstance?.let { inst ->
                synchronized(inst.stateLock) { inst.highestSeenMsgId }
            } ?: 0L
            return maxOf(persisted, live)
        }

        fun setLastSeenMsgId(context: Context, msgId: Long) {
            if (msgId <= 0L) return
            val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            val persisted = prefs.getLong(PREF_LAST_SEEN_MSG_ID, 0L)
            val merged = maxOf(persisted, msgId)
            if (merged > persisted) {
                prefs.edit().putLong(PREF_LAST_SEEN_MSG_ID, merged).apply()
            }
            activeInstance?.let { inst ->
                synchronized(inst.stateLock) {
                    if (merged > inst.highestSeenMsgId) {
                        inst.highestSeenMsgId = merged
                        inst.baselineSeeded = true
                    }
                }
            }
        }

        fun getStatusSnapshot(context: Context): Map<String, Any> {
            val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            val running = isRunning
            val persistedState = prefs.getString(PREF_CONN_STATE, HubAlertConnectionState.STOPPED)
                .orEmpty()
                .ifEmpty { HubAlertConnectionState.STOPPED }
            val state = if (running) {
                currentState.ifEmpty { persistedState }
            } else {
                when (persistedState) {
                    HubAlertConnectionState.AUTH_ERROR,
                    HubAlertConnectionState.TIMED_OUT,
                    HubAlertConnectionState.DISCONNECTED,
                    -> persistedState
                    else -> HubAlertConnectionState.STOPPED
                }
            }
            val connectedAt = maxOf(
                lastConnectedAtMs,
                prefs.getLong(PREF_LAST_CONNECTED_AT_MS, 0L),
            )
            val err = if (running) {
                lastError
            } else {
                lastError.ifEmpty { prefs.getString(PREF_LAST_ERROR, "").orEmpty() }
            }
            val hubName = activeInstance?.currentHubName
                ?: prefs.getString(EXTRA_HUB_NAME, "").orEmpty()
            val hubUrl = activeInstance?.currentHubUrl?.trim()?.trimEnd('/').orEmpty()
                .ifEmpty { prefs.getString(EXTRA_URL, "").orEmpty().trim().trimEnd('/') }
            return mapOf(
                "state" to state,
                "isRunning" to running,
                "lastConnectedAtMs" to connectedAt,
                "lastError" to err,
                "lastSeenMsgId" to getLastSeenMsgId(context),
                "hubName" to hubName,
                "hubUrl" to hubUrl,
            )
        }

        fun notifyForegroundChanged(isForeground: Boolean) {
            var connToClose: HttpURLConnection? = null
            var inputToClose: InputStream? = null
            val instSnapshot: HubAlertService?
            synchronized(foregroundLock) {
                instSnapshot = activeInstance
                if (isForeground) {
                    connToClose = instSnapshot?.activeConnection
                    inputToClose = instSnapshot?.activeInput
                }
                foregroundLock.notifyAll()
            }
            if (isRunning && instSnapshot != null) {
                val nextState = if (isForeground) {
                    HubAlertConnectionState.PAUSED_FOREGROUND
                } else {
                    HubAlertConnectionState.CONNECTING
                }
                instSnapshot.updateConnectionState(nextState, error = "")
            }
            val conn = connToClose
            val stream = inputToClose
            if (conn != null || stream != null) {
                Thread {
                    try {
                        stream?.close()
                    } catch (_: Exception) {
                    }
                    try {
                        conn?.disconnect()
                    } catch (_: Exception) {
                    }
                }.apply {
                    name = "peers-bridge-bg-disconnect"
                    isDaemon = true
                    start()
                }
            }
        }
    }

    private val stateLock = Any()
    private val seenReviewTaskIds = mutableSetOf<Long>()
    private val humanPeerIds = mutableSetOf<String>()
    private val botPeerIds = mutableSetOf<String>()
    private val notifyMutedPeerIds = mutableSetOf<String>()

    @Volatile
    private var workerThread: Thread? = null

    @Volatile
    private var activeConnection: HttpURLConnection? = null

    @Volatile
    private var activeInput: InputStream? = null

    @Volatile
    private var stopped = true

    @Volatile
    private var generation = 0

    private var highestSeenMsgId = 0L
    private var baselineSeeded = false
    private var humanPeerId = ""
    private var currentHubName = "peers-bridge"

    @Volatile
    private var currentHubUrl = ""

    override fun onBind(intent: Intent?): IBinder? = null

    private fun saveConfig(
        url: String,
        token: String,
        hubName: String,
        myPeerId: String,
        cfClientId: String,
        cfClientSecret: String,
        cookie: String,
        userAgent: String,
    ) {
        getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit()
            .putBoolean("enabled", true)
            .putString(EXTRA_URL, url)
            .putString(EXTRA_TOKEN, token)
            .putString(EXTRA_HUB_NAME, hubName)
            .putString(EXTRA_MY_PEER_ID, myPeerId)
            .putString(EXTRA_CF_CLIENT_ID, cfClientId)
            .putString(EXTRA_CF_CLIENT_SECRET, cfClientSecret)
            .putString(EXTRA_COOKIE, cookie)
            .putString(EXTRA_USER_AGENT, userAgent)
            .apply()
    }

    private fun updateConnectionState(
        state: String,
        connectedAtMs: Long? = null,
        error: String? = null,
        notifyOsBar: Boolean = true,
    ) {
        currentState = state
        if (connectedAtMs != null) {
            lastConnectedAtMs = connectedAtMs
        }
        if (error != null) {
            lastError = error
        }
        val editor = getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit()
            .putString(PREF_CONN_STATE, state)
        if (connectedAtMs != null) {
            editor.putLong(PREF_LAST_CONNECTED_AT_MS, connectedAtMs)
        }
        if (error != null) {
            editor.putString(PREF_LAST_ERROR, error)
        }
        editor.apply()
        if (notifyOsBar && isRunning) {
            val manager = getSystemService(NOTIFICATION_SERVICE) as? NotificationManager
            manager?.notify(STATUS_NOTIFICATION_ID, buildStatusNotification(state))
        }
        statusListener?.invoke(getStatusSnapshot(this))
    }

    private fun clearSavedConfig() {
        getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit()
            .clear()
            .putString(PREF_CONN_STATE, HubAlertConnectionState.STOPPED)
            .apply()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent == null) {
            val prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
            val enabled = prefs.getBoolean("enabled", false)
            val savedUrl = prefs.getString(EXTRA_URL, "").orEmpty().trim()
            if (!enabled || savedUrl.isEmpty()) {
                stopSelf()
                return START_NOT_STICKY
            }
            currentHubUrl = savedUrl.trimEnd('/')
            currentHubName = prefs.getString(EXTRA_HUB_NAME, "peers-bridge")
                ?.trim()
                ?.takeIf { it.isNotEmpty() }
                ?: "peers-bridge"
            createNotificationChannels()
            val initialState = if (MainActivity.isForeground) {
                HubAlertConnectionState.PAUSED_FOREGROUND
            } else {
                HubAlertConnectionState.CONNECTING
            }
            isRunning = true
            startForegroundWithType(buildStatusNotification(initialState))
            updateConnectionState(initialState, error = "", notifyOsBar = false)
            startWorker(
                url = savedUrl,
                token = prefs.getString(EXTRA_TOKEN, "").orEmpty(),
                myPeerId = prefs.getString(EXTRA_MY_PEER_ID, "").orEmpty(),
                cfClientId = prefs.getString(EXTRA_CF_CLIENT_ID, "").orEmpty(),
                cfClientSecret = prefs.getString(EXTRA_CF_CLIENT_SECRET, "").orEmpty(),
                cookie = prefs.getString(EXTRA_COOKIE, "").orEmpty(),
                userAgent = prefs.getString(EXTRA_USER_AGENT, "").orEmpty(),
                restoreLastSeen = true,
            )
            return START_STICKY
        }

        when (intent.action) {
            ACTION_STOP -> {
                clearSavedConfig()
                stopWorker()
                synchronized(stateLock) {
                    highestSeenMsgId = 0L
                    baselineSeeded = false
                }
                currentHubUrl = ""
                currentHubName = "peers-bridge"
                isRunning = false
                updateConnectionState(
                    HubAlertConnectionState.STOPPED,
                    connectedAtMs = 0L,
                    error = "",
                    notifyOsBar = false,
                )
                removeForegroundNotification()
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_START -> {
                val url = intent.getStringExtra(EXTRA_URL)?.trim().orEmpty()
                if (url.isEmpty()) {
                    stopSelf()
                    return START_NOT_STICKY
                }

                val prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                val previousUrl = prefs.getString(EXTRA_URL, null)
                val sameHub = HubAlertRetryPolicy.shouldRestoreLastSeenForUrl(previousUrl, url)
                if (!sameHub) {
                    synchronized(stateLock) {
                        highestSeenMsgId = 0L
                        baselineSeeded = false
                    }
                    prefs.edit()
                        .putLong(PREF_LAST_SEEN_MSG_ID, 0L)
                        .putLong(PREF_LAST_CONNECTED_AT_MS, 0L)
                        .putString(PREF_LAST_ERROR, "")
                        .apply()
                    lastConnectedAtMs = 0L
                    lastError = ""
                }

                currentHubUrl = url.trimEnd('/')
                currentHubName = intent.getStringExtra(EXTRA_HUB_NAME)
                    ?.trim()
                    ?.takeIf { it.isNotEmpty() }
                    ?: "peers-bridge"
                val token = intent.getStringExtra(EXTRA_TOKEN).orEmpty()
                val myPeerId = intent.getStringExtra(EXTRA_MY_PEER_ID).orEmpty()
                val cfClientId = intent.getStringExtra(EXTRA_CF_CLIENT_ID).orEmpty()
                val cfClientSecret = intent.getStringExtra(EXTRA_CF_CLIENT_SECRET).orEmpty()
                val cookie = intent.getStringExtra(EXTRA_COOKIE).orEmpty()
                val userAgent = intent.getStringExtra(EXTRA_USER_AGENT).orEmpty()
                saveConfig(url, token, currentHubName, myPeerId, cfClientId, cfClientSecret, cookie, userAgent)
                createNotificationChannels()
                val initialState = if (MainActivity.isForeground) {
                    HubAlertConnectionState.PAUSED_FOREGROUND
                } else {
                    HubAlertConnectionState.CONNECTING
                }
                isRunning = true
                startForegroundWithType(buildStatusNotification(initialState))
                updateConnectionState(initialState, error = "", notifyOsBar = false)
                startWorker(
                    url = url,
                    token = token,
                    myPeerId = myPeerId,
                    cfClientId = cfClientId,
                    cfClientSecret = cfClientSecret,
                    cookie = cookie,
                    userAgent = userAgent,
                    restoreLastSeen = sameHub,
                )
                return START_STICKY
            }
            else -> {
                stopSelf()
                return START_NOT_STICKY
            }
        }
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        Log.w(TAG, "Foreground service timeout reached (startId=$startId, fgsType=$fgsType); stopping cleanly")
        stopWorker()
        isRunning = false
        updateConnectionState(
            HubAlertConnectionState.TIMED_OUT,
            error = "timeout (fgsType=$fgsType)",
            notifyOsBar = false,
        )
        removeForegroundNotification()
        stopSelf(startId)
    }

    override fun onCreate() {
        super.onCreate()
        activeInstance = this
    }

    override fun onDestroy() {
        stopWorker()
        if (activeInstance === this) activeInstance = null
        val wasRunning = isRunning
        isRunning = false
        if (wasRunning &&
            currentState != HubAlertConnectionState.AUTH_ERROR &&
            currentState != HubAlertConnectionState.TIMED_OUT &&
            currentState != HubAlertConnectionState.DISCONNECTED
        ) {
            updateConnectionState(HubAlertConnectionState.STOPPED, notifyOsBar = false)
        }
        removeForegroundNotification()
        super.onDestroy()
    }

    private fun startWorker(
        url: String,
        token: String,
        myPeerId: String,
        cfClientId: String,
        cfClientSecret: String,
        cookie: String,
        userAgent: String,
        restoreLastSeen: Boolean = false,
    ) {
        stopWorker()
        val persistedLastSeen = if (restoreLastSeen) {
            getSharedPreferences(PREFS_NAME, MODE_PRIVATE).getLong(PREF_LAST_SEEN_MSG_ID, 0L)
        } else {
            0L
        }
        synchronized(stateLock) {
            highestSeenMsgId = persistedLastSeen
            baselineSeeded = persistedLastSeen > 0L
            humanPeerId = myPeerId.trim()
            humanPeerIds.clear()
            botPeerIds.clear()
            notifyMutedPeerIds.clear()
            if (humanPeerId.isNotEmpty()) humanPeerIds.add(humanPeerId)
            seenReviewTaskIds.clear()
        }

        stopped = false
        activeInstance = this
        val workerGeneration = generation
        val thread = Thread {
            runSseLoop(
                workerGeneration,
                url.trimEnd('/'),
                token,
                cfClientId.trim(),
                cfClientSecret.trim(),
                cookie.trim(),
                userAgent.trim(),
            )
        }
        thread.name = "peers-bridge-bg-sse"
        thread.isDaemon = true
        workerThread = thread
        thread.start()
    }

    private fun stopWorker() {
        generation += 1
        stopped = true

        synchronized(foregroundLock) {
            foregroundLock.notifyAll()
        }

        activeConnection?.disconnect()
        try {
            activeInput?.close()
        } catch (_: Exception) {
        }

        val thread = workerThread
        workerThread = null
        thread?.interrupt()
        if (thread != null && thread != Thread.currentThread()) {
            try {
                thread.join(700L)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
            }
        }

        activeConnection = null
        activeInput = null
    }

    private fun isCurrentWorker(workerGeneration: Int): Boolean =
        !stopped && generation == workerGeneration

    private fun runSseLoop(
        workerGeneration: Int,
        hubUrl: String,
        token: String,
        cfClientId: String,
        cfClientSecret: String,
        cookie: String,
        userAgent: String,
    ) {
        val initialEndpoint = "$hubUrl/api/stream?mode=alerts"
        val initialHost = runCatching { URL(initialEndpoint).host.lowercase() }.getOrDefault("")
        var consecutiveFailures = 0
        var unreachableNotified = false

        while (isCurrentWorker(workerGeneration)) {
            synchronized(foregroundLock) {
                if (isCurrentWorker(workerGeneration) && MainActivity.isForeground) {
                    consecutiveFailures = 0
                    updateConnectionState(HubAlertConnectionState.PAUSED_FOREGROUND, error = "")
                }
                while (isCurrentWorker(workerGeneration) && MainActivity.isForeground) {
                    try {
                        foregroundLock.wait()
                    } catch (_: InterruptedException) {
                        Thread.currentThread().interrupt()
                        return
                    }
                }
            }
            if (!isCurrentWorker(workerGeneration)) break

            updateConnectionState(
                if (consecutiveFailures > 0) {
                    HubAlertConnectionState.RECONNECTING
                } else {
                    HubAlertConnectionState.CONNECTING
                },
            )

            var connection: HttpURLConnection? = null
            var input: InputStream? = null
            var authFailureStatus = 0
            var failureDetail = ""
            try {
                var currentUrl = initialEndpoint
                var status = 0
                var hop = 0
                var loginRedirect = false
                while (hop < 5 && isCurrentWorker(workerGeneration) && !MainActivity.isForeground) {
                    val target = URL(currentUrl)
                    val created = target.openConnection() as HttpURLConnection
                    val keepConnection = synchronized(foregroundLock) {
                        if (!isCurrentWorker(workerGeneration) || MainActivity.isForeground) {
                            false
                        } else {
                            connection = created
                            activeConnection = created
                            true
                        }
                    }
                    if (!keepConnection) {
                        created.disconnect()
                        break
                    }
                    created.requestMethod = "GET"
                    created.instanceFollowRedirects = false
                    created.connectTimeout = 15_000
                    created.readTimeout = 120_000
                    created.doInput = true
                    created.setRequestProperty("Accept", "text/event-stream")
                    created.setRequestProperty("Cache-Control", "no-cache")
                    created.setRequestProperty(
                        "User-Agent",
                        userAgent.ifEmpty { "peers-bridge-android/1.0" },
                    )
                    val sameHost = initialHost.isEmpty() || target.host.lowercase() == initialHost
                    if (sameHost) {
                        if (cfClientId.isNotEmpty()) {
                            created.setRequestProperty("CF-Access-Client-Id", cfClientId)
                        }
                        if (cfClientSecret.isNotEmpty()) {
                            created.setRequestProperty("CF-Access-Client-Secret", cfClientSecret)
                        }
                        if (cookie.isNotEmpty()) {
                            created.setRequestProperty("Cookie", cookie)
                        }
                        val trimmedToken = token.trim()
                        if (trimmedToken.isNotEmpty()) {
                            val authorization = if (trimmedToken.startsWith("Bearer ")) {
                                trimmedToken
                            } else {
                                "Bearer $trimmedToken"
                            }
                            created.setRequestProperty("Authorization", authorization)
                        }
                    }

                    status = created.responseCode
                    if (status in 300..399) {
                        val loc = created.getHeaderField("Location").orEmpty().trim()
                        created.disconnect()
                        loginRedirect = HubAlertRetryPolicy.isLoginRedirect(status, loc)
                        if (loc.isEmpty() || loginRedirect) break
                        currentUrl = URL(target, loc).toString()
                        hop++
                        continue
                    }
                    break
                }

                val active = connection
                if (active == null || MainActivity.isForeground) {
                    // Parked for foreground; skip error logging and backoff below.
                } else if (loginRedirect || HubAlertRetryPolicy.shouldStopOnFailure(status)) {
                    authFailureStatus = status
                    if (isCurrentWorker(workerGeneration)) {
                        Log.w(
                            TAG,
                            "SSE auth rejected with HTTP $status (token invalid or revoked); stopping background alerts",
                        )
                    }
                } else if (status !in 200..299) {
                    failureDetail = if (status > 0) "HTTP $status" else "no response"
                    if (isCurrentWorker(workerGeneration)) {
                        Log.w(TAG, "SSE connection rejected with HTTP $status")
                    }
                } else {
                    // A successful response means the stream connected; reset the failure streak.
                    consecutiveFailures = 0
                    val stream = active.inputStream
                    input = stream
                    val shouldParse = synchronized(foregroundLock) {
                        if (!isCurrentWorker(workerGeneration) || MainActivity.isForeground) {
                            false
                        } else {
                            activeInput = stream
                            true
                        }
                    }
                    if (shouldParse) {
                        updateConnectionState(
                            HubAlertConnectionState.CONNECTED,
                            connectedAtMs = System.currentTimeMillis(),
                            error = "",
                        )
                        if (unreachableNotified) {
                            unreachableNotified = false
                            showConnectionAlert("허브에 다시 연결됐습니다", "알림을 다시 받고 있습니다.")
                        }
                        parseSseStream(workerGeneration, stream)
                    }
                }
            } catch (e: Exception) {
                failureDetail = e.javaClass.simpleName
                if (isCurrentWorker(workerGeneration) && !MainActivity.isForeground) {
                    Log.w(TAG, "SSE stream ended (${e.javaClass.simpleName})")
                }
            } finally {
                try {
                    input?.close()
                } catch (_: Exception) {
                }
                connection?.disconnect()
                synchronized(foregroundLock) {
                    if (activeConnection === connection) activeConnection = null
                    if (activeInput === input) activeInput = null
                }
            }

            if (!isCurrentWorker(workerGeneration)) break
            if (authFailureStatus != 0) {
                stopBackgroundAlerts(
                    "auth failure (HTTP $authFailureStatus)",
                    terminalState = HubAlertConnectionState.AUTH_ERROR,
                    error = "HTTP $authFailureStatus",
                )
                showConnectionAlert(
                    "알림이 멈췄습니다",
                    "허브 로그인이 만료됐습니다. 앱을 열어 다시 로그인해 주세요.",
                )
                break
            }
            if (MainActivity.isForeground) {
                consecutiveFailures = 0
                updateConnectionState(HubAlertConnectionState.PAUSED_FOREGROUND, error = "")
                continue
            }
            if (!hasActiveNetwork()) {
                updateConnectionState(HubAlertConnectionState.RECONNECTING, error = "offline")
                waitBeforeRetry(HubAlertRetryPolicy.OFFLINE_RETRY_DELAY_MS, workerGeneration)
                continue
            }
            consecutiveFailures += 1
            if (!unreachableNotified && HubAlertRetryPolicy.shouldWarnUnreachable(consecutiveFailures)) {
                unreachableNotified = true
                showConnectionAlert(
                    "허브에 연결할 수 없습니다",
                    "약 15분째 연결되지 않아 새 알림을 받을 수 없습니다. 계속 다시 시도합니다.",
                )
            }
            updateConnectionState(
                HubAlertConnectionState.RECONNECTING,
                error = failureDetail,
            )
            waitBeforeRetry(
                HubAlertRetryPolicy.backoffDelayMs(consecutiveFailures - 1),
                workerGeneration,
            )
        }
    }

    private fun stopBackgroundAlerts(
        reason: String,
        terminalState: String = HubAlertConnectionState.STOPPED,
        error: String = "",
    ) {
        Log.i(TAG, "Stopping background alert service cleanly ($reason)")
        stopWorker()
        isRunning = false
        updateConnectionState(terminalState, error = error, notifyOsBar = false)
        removeForegroundNotification()
        stopSelf()
    }

    /** Waits on the foreground lock, so opening or leaving the app retries at once. */
    private fun waitBeforeRetry(delayMs: Long, workerGeneration: Int) {
        synchronized(foregroundLock) {
            if (delayMs <= 0L || !isCurrentWorker(workerGeneration) || MainActivity.isForeground) return
            try {
                foregroundLock.wait(delayMs)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
            }
        }
    }

    private fun hasActiveNetwork(): Boolean {
        val manager = getSystemService(CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return true
        return try {
            manager.activeNetwork != null
        } catch (_: SecurityException) {
            true
        }
    }

    private fun showConnectionAlert(title: String, body: String) {
        showAlertNotification(title, body, notificationId = CONNECTION_ALERT_NOTIFICATION_ID)
    }

    private fun parseSseStream(workerGeneration: Int, input: InputStream) {
        val reader = BufferedReader(InputStreamReader(input, StandardCharsets.UTF_8))
        var eventName = "message"
        val dataLines = mutableListOf<String>()

        while (isCurrentWorker(workerGeneration) && !MainActivity.isForeground) {
            val line = reader.readLine() ?: break
            if (line.isEmpty()) {
                if (dataLines.isNotEmpty()) {
                    dispatchFrame(workerGeneration, eventName, dataLines.joinToString("\n"))
                }
                dataLines.clear()
                eventName = "message"
                continue
            }
            if (line.startsWith(":")) continue
            if (line.startsWith("event:")) {
                eventName = line.substring(6).trim()
            } else if (line.startsWith("data:")) {
                val rawPayload = line.substring(5)
                dataLines.add(if (rawPayload.startsWith(" ")) rawPayload.substring(1) else rawPayload)
            }
        }
    }

    private fun dispatchFrame(workerGeneration: Int, eventName: String, data: String) {
        if (!isCurrentWorker(workerGeneration)) return
        val json = try {
            JSONObject(data)
        } catch (_: Exception) {
            return
        }
        when (eventName) {
            "snapshot" -> handleSnapshot(json)
            "message" -> handleMessageEvent(json)
            "alert_init" -> handleAlertInit(json)
            "alert_peers" -> handleAlertPeers(json)
            "task_review" -> handleTaskReviewEvent(json)
        }
    }

    private fun updatePeersLocked(peers: JSONArray?) {
        if (peers == null || peers.length() == 0) return
        val nextHumans = mutableSetOf<String>()
        val nextBots = mutableSetOf<String>()
        val nextNotifyMuted = mutableSetOf<String>()
        var firstHuman = ""
        for (index in 0 until peers.length()) {
            val peer = peers.optJSONObject(index) ?: continue
            val id = peer.optString("id").trim()
            if (id.isEmpty()) continue
            val mode = peer.optString("notify_mode").trim().lowercase()
            val isMuted = if (mode == "off") {
                true
            } else if (mode == "all" || mode == "focus" || mode == "decisions") {
                false
            } else {
                peer.optBoolean("notify_muted", false) || peer.optInt("notify_muted", 0) == 1
            }
            if (isMuted) {
                nextNotifyMuted.add(id)
            }
            if (peer.optString("role").equals("human", ignoreCase = true)) {
                nextHumans.add(id)
                if (firstHuman.isEmpty()) firstHuman = id
            } else {
                nextBots.add(id)
            }
        }
        if (nextHumans.isNotEmpty()) {
            humanPeerIds.clear()
            humanPeerIds.addAll(nextHumans)
            humanPeerId = firstHuman
        }
        botPeerIds.clear()
        botPeerIds.addAll(nextBots)
        notifyMutedPeerIds.clear()
        notifyMutedPeerIds.addAll(nextNotifyMuted)
    }

    private fun handleAlertInit(init: JSONObject) {
        synchronized(stateLock) {
            updatePeersLocked(init.optJSONArray("peers"))
            if (!baselineSeeded) {
                val latestMsgId = init.optLong("latest_message_id", 0L)
                if (latestMsgId > highestSeenMsgId) {
                    highestSeenMsgId = latestMsgId
                    persistLastSeenMsgId(highestSeenMsgId)
                }
            }
            val reviewTaskIds = init.optJSONArray("review_task_ids")
            if (reviewTaskIds != null) {
                for (index in 0 until reviewTaskIds.length()) {
                    val taskId = reviewTaskIds.optLong(index, 0L)
                    if (taskId > 0L) seenReviewTaskIds.add(taskId)
                }
            }
            baselineSeeded = true
        }
    }

    private fun handleAlertPeers(payload: JSONObject) {
        synchronized(stateLock) {
            updatePeersLocked(payload.optJSONArray("peers"))
        }
    }

    private fun handleTaskReviewEvent(task: JSONObject) {
        synchronized(stateLock) {
            if (!baselineSeeded) baselineSeeded = true
            processReviewTasksLocked(listOf(task))
        }
    }

    private fun handleSnapshot(snapshot: JSONObject) {
        synchronized(stateLock) {
            updatePeersLocked(snapshot.optJSONArray("peers"))

            val messages = mutableListOf<JSONObject>()
            val recentMessages = snapshot.optJSONArray("recent_messages")
            if (recentMessages != null) {
                for (index in 0 until recentMessages.length()) {
                    recentMessages.optJSONObject(index)?.let(messages::add)
                }
            }
            messages.sortBy { it.optLong("id") }

            val reviewTasks = mutableListOf<JSONObject>()
            val tasks = snapshot.optJSONArray("tasks")
            if (tasks != null) {
                for (index in 0 until tasks.length()) {
                    val task = tasks.optJSONObject(index) ?: continue
                    if (task.optString("status") == "review") reviewTasks.add(task)
                }
            }

            if (!baselineSeeded) {
                for (message in messages) {
                    val id = message.optLong("id")
                    if (id > highestSeenMsgId) highestSeenMsgId = id
                }
                if (highestSeenMsgId > 0L) {
                    persistLastSeenMsgId(highestSeenMsgId)
                }
                for (task in reviewTasks) {
                    seenReviewTaskIds.add(task.optLong("id"))
                }
                baselineSeeded = true
                return
            }

            processMessagesLocked(messages)
            processReviewTasksLocked(reviewTasks)
        }
    }

    private fun handleMessageEvent(message: JSONObject) {
        synchronized(stateLock) {
            if (!baselineSeeded) baselineSeeded = true
            processMessagesLocked(listOf(message))
        }
    }

    private fun processMessagesLocked(messages: List<JSONObject>) {
        for (message in messages) {
            val id = message.optLong("id")
            if (id <= 0L) continue
            val isNew = id > highestSeenMsgId
            if (id > highestSeenMsgId) {
                highestSeenMsgId = id
                persistLastSeenMsgId(id)
            }
            if (!isNew) continue

            val explicitRoomId = nonBlankString(message, "room_id")
            if (explicitRoomId != null && explicitRoomId.startsWith("peer:")) continue

            val fromId = message.optString("from_id").trim()
            if (fromId.isEmpty() || fromId == humanPeerId || humanPeerIds.contains(fromId) || fromId == "dashboard") continue
            if (notifyMutedPeerIds.contains(fromId)) continue
            // Only notify messages addressed to the human user (strictly ignore bot-to-bot chatter).
            val toId = message.optString("to_id").trim()
            if (toId.isEmpty() || botPeerIds.contains(toId)) continue
            val isAddressedToMe = toId == "dashboard" ||
                (humanPeerId.isNotEmpty() && toId == humanPeerId) ||
                humanPeerIds.contains(toId)
            if (!isAddressedToMe) continue
            // When the Flutter UI is open in the foreground, HubController handles
            // in-app alerts while respecting the currently open chat room.
            if (MainActivity.isForeground) continue

            val sender = nonBlankString(message, "from_display_name")
                ?: nonBlankString(message, "from_alias")
                ?: fromId
            val text = nonBlankString(message, "text")
            val attachmentCount = message.optJSONArray("attachments")?.length() ?: 0
            val body = text ?: if (attachmentCount > 0) {
                "📎 첨부파일 ${attachmentCount}개"
            } else {
                "새 메시지"
            }
            val targetPayload = when {
                explicitRoomId != null -> explicitRoomId
                fromId.isNotEmpty() -> "direct:$fromId"
                else -> "all"
            }
            val notifId = 4200 + (id % 50000L).toInt()
            showAlertNotification(
                title = sender,
                body = body,
                notificationId = notifId,
                payload = targetPayload,
            )
        }
    }

    private fun processReviewTasksLocked(reviewTasks: List<JSONObject>) {
        for (task in reviewTasks) {
            val id = task.optLong("id")
            if (id <= 0L || seenReviewTaskIds.contains(id)) continue
            seenReviewTaskIds.add(id)
            if (MainActivity.isForeground) continue
            val assignees = task.optJSONArray("assignees")
            if (assignees != null && assignees.length() > 0) {
                val assigneeIds = mutableListOf<String>()
                for (index in 0 until assignees.length()) {
                    val assigneeId = assignees.optString(index).trim()
                    if (assigneeId.isNotEmpty()) assigneeIds.add(assigneeId)
                }
                if (assigneeIds.isNotEmpty() && assigneeIds.all { notifyMutedPeerIds.contains(it) }) {
                    continue
                }
            }
            val title = nonBlankString(task, "title") ?: "새 검토 업무"
            showAlertNotification(
                title = "📋 확인 필요 · #$id",
                body = title,
                payload = "/board",
            )
        }
    }

    private fun nonBlankString(json: JSONObject, key: String): String? {
        val value = json.opt(key)
        return (value as? String)?.trim()?.takeIf { it.isNotEmpty() }
    }

    private fun createNotificationChannels() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager =
            (getSystemService(NOTIFICATION_SERVICE) as? NotificationManager) ?: return

        val statusChannel = NotificationChannel(
            STATUS_CHANNEL_ID,
            "백그라운드 연결 상태",
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = "peers-bridge 백그라운드 SSE 연결 상태"
            setShowBadge(false)
            enableVibration(false)
            setSound(null, null)
        }
        val alertChannel = NotificationChannel(
            ALERT_CHANNEL_ID,
            "peers-bridge 알림",
            NotificationManager.IMPORTANCE_HIGH,
        ).apply {
            description = "AI 봇 답장 및 업무 검토 알림"
        }
        manager.createNotificationChannel(statusChannel)
        manager.createNotificationChannel(alertChannel)
    }

    @Suppress("DEPRECATION")
    private fun notificationBuilder(channelId: String): Notification.Builder =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, channelId)
        } else {
            Notification.Builder(this)
        }

    private fun buildStatusNotification(
        state: String = currentState,
    ): Notification =
        notificationBuilder(STATUS_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_launcher_foreground)
            .setContentTitle(HubAlertConnectionState.notificationTitle(state))
            .setContentText(currentHubName)
            .setContentIntent(openAppPendingIntent())
            .setOngoing(true)
            .setShowWhen(false)
            .setPriority(Notification.PRIORITY_LOW)
            .build()

    private fun persistLastSeenMsgId(id: Long) {
        getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit()
            .putLong(PREF_LAST_SEEN_MSG_ID, id)
            .apply()
    }

    @Suppress("DEPRECATION")
    private fun showAlertNotification(
        title: String,
        body: String,
        notificationId: Int = nextAlertNotificationId.getAndIncrement(),
        payload: String? = null,
    ) {
        createNotificationChannels()
        val notification = notificationBuilder(ALERT_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_launcher_foreground)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(Notification.BigTextStyle().bigText(body))
            .setContentIntent(openAppPendingIntent(payload = payload, requestCode = notificationId))
            .setAutoCancel(true)
            .setDefaults(Notification.DEFAULT_ALL)
            .setPriority(Notification.PRIORITY_HIGH)
            .setCategory(Notification.CATEGORY_MESSAGE)
            .build()
        val manager =
            (getSystemService(NOTIFICATION_SERVICE) as? NotificationManager) ?: return
        manager.notify(notificationId, notification)
    }

    private fun openAppPendingIntent(
        payload: String? = null,
        requestCode: Int = 0,
    ): PendingIntent {
        val intent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or
                Intent.FLAG_ACTIVITY_CLEAR_TOP or
                Intent.FLAG_ACTIVITY_SINGLE_TOP or
                Intent.FLAG_ACTIVITY_REORDER_TO_FRONT
            if (!payload.isNullOrBlank()) {
                putExtra(EXTRA_NOTIFICATION_PAYLOAD, payload)
            }
        }
        return PendingIntent.getActivity(
            this,
            requestCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private fun startForegroundWithType(notification: Notification) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(
                STATUS_NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE,
            )
        } else {
            startForeground(STATUS_NOTIFICATION_ID, notification)
        }
    }

    private fun removeForegroundNotification() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            stopForeground(STOP_FOREGROUND_REMOVE)
        } else {
            @Suppress("DEPRECATION")
            stopForeground(true)
        }
    }
}
