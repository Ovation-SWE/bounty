package app.bounty

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.webkit.CookieManager
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONArray
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.TimeUnit

/**
 * Notifications with the app closed: every 15 minutes (Android's shortest period) WorkManager asks
 * the server for GET /api/notifications?since=<last seen>, with the WebView's session cookie, and
 * shows what's new: tasks to review (the partner), approvals, rejections, reminders, penalties.
 * For instant delivery, also subscribe the ntfy app to your topic (Bounty Settings › Notifications).
 */
class Notifier(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val c = applicationContext
        val server = Prefs.server(c) ?: return Result.success()
        val cookie = CookieManager.getInstance().getCookie(server) ?: return Result.success()
        val seen = Prefs.seen(c)
        val items = try {
            val conn = URL("$server/api/notifications?since=$seen").openConnection() as HttpURLConnection
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000
            conn.setRequestProperty("Cookie", cookie)
            if (conn.responseCode != 200) return Result.success()  // logged out: nothing to show
            JSONArray(conn.inputStream.bufferedReader().readText())
        } catch (e: Exception) {
            return Result.retry()
        }
        var newest = seen
        // newest first from the server; post oldest first, and only a few after a long gap
        for (i in (minOf(items.length(), 5) - 1) downTo 0) {
            val n = items.getJSONObject(i)
            val id = n.getLong("id")
            if (seen == 0L) { newest = maxOf(newest, id); continue }  // first run: don't replay history
            post(c, id, n.getString("title"), n.optString("body"), n.optString("url", "/"))
            newest = maxOf(newest, id)
        }
        for (i in 0 until items.length()) newest = maxOf(newest, items.getJSONObject(i).getLong("id"))
        Prefs.setSeen(c, newest)
        try {
            Places.sync(c, server, cookie)  // location reminders: geofences on this phone
        } catch (e: Exception) {
            // unreachable or no Play Services: the next poll tries again
        }
        return Result.success()
    }

    companion object {
        const val EXTRA_PATH = "path"
        private const val CHANNEL = "bounty"
        private const val WORK = "bounty-notifications"

        fun schedule(c: Context) {
            val net = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
            WorkManager.getInstance(c).enqueueUniquePeriodicWork(
                WORK, ExistingPeriodicWorkPolicy.KEEP,
                PeriodicWorkRequestBuilder<Notifier>(15, TimeUnit.MINUTES).setConstraints(net).build()
            )
        }

        fun checkNow(c: Context) {
            WorkManager.getInstance(c).enqueueUniqueWork(
                "$WORK-now", ExistingWorkPolicy.REPLACE, OneTimeWorkRequestBuilder<Notifier>().build()
            )
        }

        fun post(c: Context, id: Long, title: String, body: String, path: String) {
            val nm = c.getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Bounty", NotificationManager.IMPORTANCE_DEFAULT))
            val open = Intent(c, MainActivity::class.java)
                .putExtra(EXTRA_PATH, if (path.startsWith("/")) path else "/")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            val pi = PendingIntent.getActivity(c, id.toInt(), open,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
            val n = NotificationCompat.Builder(c, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(NotificationCompat.BigTextStyle().bigText(body))
                .setContentIntent(pi)
                .setAutoCancel(true)
                .build()
            try {
                NotificationManagerCompat.from(c).notify(id.toInt(), n)
            } catch (e: SecurityException) {
                // notifications turned off for Bounty
            }
        }
    }
}
