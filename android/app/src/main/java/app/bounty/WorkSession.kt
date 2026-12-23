package app.bounty

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.Uri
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
import java.time.Duration
import java.time.Instant
import java.time.OffsetDateTime
import java.util.concurrent.TimeUnit

/**
 * A running work session (the five-minute start) as an ongoing notification: the task, a countdown, and Stop /
 * Done, so the timer stays in sight with the app in the background. On Android 16 it asks to be a Live Update
 * (a chip in the status bar). When the time is up it changes to "Keep going 5 min" / "Stop", like the web app's bar.
 *
 * The page tells it what's running (BountyAndroid.workSession, from components/work.js); the notification poller
 * checks GET /api/work/current too, so a session stopped on another device goes away here.
 */
object WorkSession {
    private const val CHANNEL = "work"
    private const val NOTE = 0x574B  // one session at a time, so one notification
    private const val TIMES_UP = "work-times-up"

    /** Show [w] (GET /api/work/current's shape), or take the notification away when nothing runs. */
    fun show(c: Context, w: JSONObject?) {
        if (w == null || !w.optBoolean("running", true)) { clear(c); return }
        val id = w.optLong("id")
        val task = w.optLong("taskId")
        val title = w.optString("title").ifBlank { "a task" }
        val ends = try { OffsetDateTime.parse(w.getString("endsAt")).toInstant() } catch (e: Exception) { return }
        val over = !ends.isAfter(Instant.now())

        val nm = c.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Work sessions", NotificationManager.IMPORTANCE_LOW).apply {
            description = "The timer while you work on a task"
            setShowBadge(false)
        })
        val open = Intent(c, MainActivity::class.java)
            .setData(Uri.parse("bounty://open/work/$id"))
            .putExtra(Notifier.EXTRA_PATH, "/#task-$task")
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val b = NotificationCompat.Builder(c, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(title)
            .setContentText(if (over) "Time's up. Keep going, or stop?" else "Stopping early is fine.")
            .setContentIntent(PendingIntent.getActivity(c, NOTE, open, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            .setCategory(NotificationCompat.CATEGORY_STOPWATCH)
            .setOngoing(true)
            .setOnlyAlertOnce(!over)
            .setSilent(!over)
            .setRequestPromotedOngoing(true)
        if (!over) {
            b.setUsesChronometer(true).setChronometerCountDown(true).setWhen(ends.toEpochMilli()).setShowWhen(true)
            b.setShortCriticalText("${Duration.between(Instant.now(), ends).toMinutes().coerceAtLeast(1)} min")
            b.addAction(0, "Stop", button(c, "stop", id, task))
            b.addAction(0, "Done", button(c, "done", id, task))
            timesUpAt(c, ends)
        } else {
            b.addAction(0, "Keep going 5 min", button(c, "keep", id, task))
            b.addAction(0, "Stop", button(c, "done", id, task))
        }
        try {
            NotificationManagerCompat.from(c).notify(NOTE, b.build())
        } catch (e: SecurityException) {
            // notifications turned off for Bounty
        }
    }

    fun clear(c: Context) {
        NotificationManagerCompat.from(c).cancel(NOTE)
        WorkManager.getInstance(c).cancelUniqueWork(TIMES_UP)
    }

    /** Ask the server what's running and show that. Called by the poller; false when signed out or offline. */
    fun sync(c: Context): Boolean {
        val r = Http.call(c, "GET", "/api/work/current") ?: return false
        if (!r.ok) return false
        show(c, if (r.body.trim() == "null") null else r.json())
        return true
    }

    private fun button(c: Context, action: String, session: Long, task: Long): PendingIntent {
        val i = Intent(c, WorkActionReceiver::class.java)
            .setAction("app.bounty.work.$action")
            .setData(Uri.parse("bounty://work/$session/$action"))
            .putExtra("action", action).putExtra("session", session).putExtra("task", task)
        return PendingIntent.getBroadcast(c, action.hashCode(), i, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    }

    /** At the end time, turn the notification into "Time's up" (WorkManager: close to the minute, not exact). */
    private fun timesUpAt(c: Context, ends: Instant) {
        val delay = Duration.between(Instant.now(), ends).toMillis().coerceAtLeast(0)
        WorkManager.getInstance(c).enqueueUniqueWork(TIMES_UP, ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<WorkSyncWorker>().setInitialDelay(delay, TimeUnit.MILLISECONDS).build())
    }
}

/** The time is up (or the poller wants to know): show what the server says is running. */
class WorkSyncWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result = if (WorkSession.sync(applicationContext) || runAttemptCount >= 3) Result.success() else Result.retry()
}

/** Stop, Done or Keep going on the notification: sent from WorkManager, which waits for a connection. */
class WorkActionReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, intent: Intent) {
        val data = Data.Builder()
            .putString("action", intent.getStringExtra("action"))
            .putLong("session", intent.getLongExtra("session", 0))
            .putLong("task", intent.getLongExtra("task", 0))
            .build()
        val req = OneTimeWorkRequestBuilder<WorkActionWorker>()
            .setInputData(data)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 10, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(c).enqueueUniqueWork("work-action", ExistingWorkPolicy.KEEP, req)
    }
}

class WorkActionWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val c = applicationContext
        val action = inputData.getString("action") ?: return Result.failure()
        val session = inputData.getLong("session", 0)
        val task = inputData.getLong("task", 0)
        val stop = Http.call(c, "POST", "/api/work/$session/stop",
            if (action == "stop") JSONObject() else JSONObject().put("outcome", "done"))
            ?: return Result.success()
        // 404/409: it already ended somewhere else; that's fine, show what's true now
        if (stop.transient && runAttemptCount < 4) return Result.retry()
        if (stop.signedOut) {
            Notifier.post(c, session, "Bounty", "Sign in to Bounty, then try again.", "/", tag = "work")
            return Result.success()
        }
        if (action == "keep" && task > 0) {
            val next = Http.call(c, "POST", "/api/tasks/$task/start", JSONObject().put("minutes", 5))
            if (next != null && next.ok) {
                WorkSession.show(c, next.json())
                TodayWidget.refresh(c)
                return Result.success()
            }
        }
        if (!WorkSession.sync(c)) WorkSession.clear(c)
        TodayWidget.refresh(c)
        return Result.success()
    }
}
