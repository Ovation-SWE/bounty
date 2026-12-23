package app.bounty

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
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
            // a reminder carries its task, reminder and buttons: Complete, Snooze (see Actions.kt)
            val task = if (n.isNull("task")) 0L else n.optLong("task", 0)
            val reminder = if (n.isNull("reminder")) null else n.optLong("reminder", 0).takeIf { it > 0 }
            val actions = n.optJSONArray("actions")?.let { a -> (0 until a.length()).map { a.optString(it) } }
            post(c, id, n.getString("title"), n.optString("body"), n.optString("url", "/"),
                 task = task, reminder = reminder, actions = actions.orEmpty())
            newest = maxOf(newest, id)
        }
        for (i in 0 until items.length()) newest = maxOf(newest, items.getJSONObject(i).getLong("id"))
        Prefs.setSeen(c, newest)
        try {
            Places.sync(c, server, cookie)  // location reminders: geofences on this phone
        } catch (e: Exception) {
            // unreachable or no Play Services: the next poll tries again
        }
        WorkSession.sync(c)       // a session started or stopped on another device
        TodayWidget.refresh(c)    // the home-screen widget, if there is one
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

        /** Show a notification that opens [path]. With a [task] and [actions], it also gets the reminder buttons.
         *  A [tag] keeps it apart from the notification with the same id (an action's error, say). */
        fun post(c: Context, id: Long, title: String, body: String, path: String, task: Long = 0,
                 reminder: Long? = null, actions: List<String> = emptyList(), tag: String? = null) {
            val nm = c.getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Bounty", NotificationManager.IMPORTANCE_DEFAULT))
            val open = Intent(c, MainActivity::class.java)
                .setData(Uri.parse("bounty://open/${tag ?: "n"}/$id"))  // its own PendingIntent, per tag and id
                .putExtra(EXTRA_PATH, if (path.startsWith("/")) path else "/")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            val pi = PendingIntent.getActivity(c, id.toInt(), open,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
            val b = NotificationCompat.Builder(c, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(NotificationCompat.BigTextStyle().bigText(body))
                .setContentIntent(pi)
                .setAutoCancel(true)
            if (tag == null) Actions.addButtons(c, b, id.toInt(), task, reminder, actions, path)
            try {
                NotificationManagerCompat.from(c).notify(tag, id.toInt(), b.build())
            } catch (e: SecurityException) {
                // notifications turned off for Bounty
            }
        }
    }
}
