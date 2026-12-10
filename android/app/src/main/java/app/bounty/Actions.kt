package app.bounty

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.webkit.CookieManager
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import java.util.concurrent.TimeUnit

/**
 * The Complete and Snooze buttons on a reminder notification. They do what the web app's service worker does
 * (sw.js `act()`), with the WebView's session cookie:
 *  - done: POST /api/tasks/{task}/done
 *  - snooze10 / snooze60 with a reminder: POST /api/reminders/{reminder}/snooze {minutes}
 *  - snooze without one (the default "due soon" reminder has no row): POST /api/tasks/{task}/reminders
 *    {kind: "absolute", at: now + minutes, idem_key}
 * The intent carries only ids, never a token. The server decides which buttons a notification gets (`actions`);
 * a place reminder gets only Complete, since the server refuses to snooze one.
 */
object Actions {
    const val DONE = "done"
    private val TITLES = linkedMapOf(DONE to "Complete", "snooze10" to "Snooze 10 min", "snooze60" to "Snooze 1 h")

    /** Add a button for each known action, in the order given (Android shows at most 3). */
    fun addButtons(c: Context, b: NotificationCompat.Builder, note: Int, task: Long, reminder: Long?,
                   actions: List<String>, path: String) {
        if (task <= 0) return
        actions.filter { it in TITLES }.distinct().take(3).forEachIndexed { i, action ->
            val intent = Intent(c, ActionReceiver::class.java)
                // The action and data make each notification's buttons distinct PendingIntents.
                .setAction("app.bounty.action.$action")
                .setData(Uri.parse("bounty://notification/$note/$action"))
                .putExtra("action", action).putExtra("note", note).putExtra("task", task)
                .putExtra("reminder", reminder ?: 0L).putExtra("path", path)
            val pi = PendingIntent.getBroadcast(c, 31 * note + i, intent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
            b.addAction(0, TITLES[action], pi)
        }
    }
}

/** A button was tapped: send it from WorkManager, which waits for a connection. */
class ActionReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, intent: Intent) {
        val action = intent.getStringExtra("action") ?: return
        val task = intent.getLongExtra("task", 0)
        val note = intent.getIntExtra("note", 0)
        if (task <= 0) return
        val now = System.currentTimeMillis()
        val data = Data.Builder()
            .putString("action", action).putInt("note", note).putLong("task", task)
            .putLong("reminder", intent.getLongExtra("reminder", 0))
            .putString("path", intent.getStringExtra("path") ?: "/")
            .putString("idem", "snooze-$task-$now")  // fixed at the tap, so a retry adds one reminder
            .build()
        val req = OneTimeWorkRequestBuilder<ActionWorker>()
            .setInputData(data)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 10, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(c).enqueueUniqueWork("action-$note-$action", ExistingWorkPolicy.KEEP, req)
    }
}

class ActionWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val c = applicationContext
        val action = inputData.getString("action") ?: return Result.failure()
        val note = inputData.getInt("note", 0)
        val task = inputData.getLong("task", 0)
        val reminder = inputData.getLong("reminder", 0)
        val path = inputData.getString("path") ?: "/"
        val server = Prefs.server(c) ?: return Result.failure()
        val cookie = CookieManager.getInstance().getCookie(server) ?: return signIn(c, note)

        val minutes = if (action == "snooze60") 60 else 10
        val (url, body) = when {
            action == Actions.DONE -> "/api/tasks/$task/done" to JSONObject()
            reminder > 0 -> "/api/reminders/$reminder/snooze" to JSONObject().put("minutes", minutes)
            else -> "/api/tasks/$task/reminders" to JSONObject()
                .put("kind", "absolute")
                .put("at", Instant.now().plusSeconds(minutes * 60L).toString())
                .put("idem_key", inputData.getString("idem"))
        }
        val code: Int
        val detail: String
        try {
            val conn = URL(server + url).openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000
            conn.doOutput = true
            conn.setRequestProperty("Cookie", cookie)
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write(body.toString().toByteArray()) }
            code = conn.responseCode
            detail = if (code in 200..299) "" else try {
                JSONObject(conn.errorStream?.bufferedReader()?.readText() ?: "").optString("detail")
            } catch (e: Exception) {
                ""
            }.ifBlank { "Error $code" }
        } catch (e: IOException) {
            if (runAttemptCount < 4) return Result.retry()
            return failed(c, action, note, path, "couldn't reach Bounty")
        }
        return when {
            code in 200..299 -> {
                NotificationManagerCompat.from(c).cancel(note)
                Result.success()
            }
            // A retry of a check-off whose answer was lost: the task is already done.
            code == 409 && action == Actions.DONE && runAttemptCount > 0 -> {
                NotificationManagerCompat.from(c).cancel(note)
                Result.success()
            }
            code == 401 -> signIn(c, note)
            (code >= 500 || code == 408 || code == 429) && runAttemptCount < 4 -> Result.retry()
            else -> failed(c, action, note, path, detail)
        }
    }

    /** Logged out. Android doesn't let a notification button open an app from the background, so ask with a
     *  notification that opens it. The reminder stays, to try again after signing in. */
    private fun signIn(c: Context, note: Int): Result {
        Notifier.post(c, note.toLong(), "Bounty", "Sign in to Bounty, then try again.", "/", tag = "action")
        return Result.success()
    }

    private fun failed(c: Context, action: String, note: Int, path: String, message: String): Result {
        val verb = if (action == Actions.DONE) "complete" else "snooze"
        Notifier.post(c, note.toLong(), "Bounty", "Couldn't $verb that: $message", path, tag = "action")
        return Result.success()
    }
}
