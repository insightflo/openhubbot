package si.insightflo.peers_bridge_mobile

import android.app.Application

/** Sets up the alert channel before the app, a service or a Dart isolate can post on it. */
class PeersBridgeApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        AlertNotificationChannel.ensure(this)
    }
}
