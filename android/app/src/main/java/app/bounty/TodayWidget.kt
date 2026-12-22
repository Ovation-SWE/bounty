package app.bounty

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.view.View
import android.widget.RemoteViews
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.time.Instant
import java.time.OffsetDateTime
import java.util.concurrent.TimeUnit

/**
 * The home-screen widget: your balance, up to four tasks that are overdue or due today (tap the circle to finish
 * one, the title to open it), and + to capture. It reads GET /api/summary and /api/filter with the WebView's
 * session cookie (Http.kt), when the poller runs (every 15 minutes), when the page changes something, and after
 * a finish. The last answer is kept, so the widget draws at once and offline.
 */
class TodayWidget : AppWidgetProvider() {
    override fun onUpdate(c: Context, mgr: AppWidgetManager, ids: IntArray) {
        draw(c)  // the last known state first, then fresh
        refresh(c)
    }

    override fun onReceive(c: Context, intent: Intent) {
        super.onReceive(c, intent)
        if (intent.action == FINISH) {
            val task = intent.getLongExtra("task", 0)
            if (task <= 0) return
            // off the widget at once; the worker sends it and redraws from the server
            Store.drop(c, task)
            draw(c)
            WorkManager.getInstance(c).enqueueUniqueWork("widget-finish-$task", ExistingWorkPolicy.KEEP,
                OneTimeWorkRequestBuilder<WidgetFinishWorker>()
                    .setInputData(Data.Builder().putLong("task", task).build())
                    .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                    .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 10, TimeUnit.SECONDS)
                    .build())
        }
    }

    companion object {
        private const val FINISH = "app.bounty.widget.FINISH"
        const val ROWS = 4
        private val ROW_IDS = intArrayOf(R.id.row0, R.id.row1, R.id.row2, R.id.row3)
        private val CHECK_IDS = intArrayOf(R.id.check0, R.id.check1, R.id.check2, R.id.check3)
        private val TITLE_IDS = intArrayOf(R.id.title0, R.id.title1, R.id.title2, R.id.title3)
        private val PTS_IDS = intArrayOf(R.id.pts0, R.id.pts1, R.id.pts2, R.id.pts3)

        private fun ids(c: Context): IntArray =
            AppWidgetManager.getInstance(c).getAppWidgetIds(ComponentName(c, TodayWidget::class.java))

        /** Fetch and redraw, if there's a widget on the home screen. */
        fun refresh(c: Context) {
            if (ids(c).isEmpty()) return
            WorkManager.getInstance(c).enqueueUniqueWork("widget-refresh", ExistingWorkPolicy.REPLACE,
                OneTimeWorkRequestBuilder<WidgetRefreshWorker>()
                    .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                    .build())
        }

        /** Draw every widget from the kept state. */
        fun draw(c: Context) {
            val ids = ids(c)
            if (ids.isEmpty()) return
            val s = Store.get(c)
            val v = RemoteViews(c.packageName, R.layout.widget_today)
            v.setOnClickPendingIntent(R.id.header, open(c, "/#today", 0))
            v.setOnClickPendingIntent(R.id.capture, PendingIntent.getActivity(c, 1,
                Intent(c, CaptureActivity::class.java).setAction("app.bounty.CAPTURE")
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            val tasks = s?.optJSONArray("tasks") ?: JSONArray()
            v.setTextViewText(R.id.balance, when {
                s == null -> ""
                s.optBoolean("signedOut") -> ""
                else -> "${points(s.optDouble("balance", 0.0))} pts"
            })
            val more = (s?.optInt("count", 0) ?: 0) - tasks.length()
            v.setTextViewText(R.id.empty, when {
                s == null -> "Open Bounty once to sign in."
                s.optBoolean("signedOut") -> "Signed out. Tap to open Bounty."
                tasks.length() == 0 -> "Nothing due today."
                more > 0 -> "$more more on Today"
                else -> ""
            })
            v.setViewVisibility(R.id.empty, if (tasks.length() == 0 || more > 0 || s == null || s.optBoolean("signedOut")) View.VISIBLE else View.GONE)
            v.setOnClickPendingIntent(R.id.empty, open(c, "/#today", 2))
            val now = Instant.now()
            for (i in 0 until ROWS) {
                val t = if (i < tasks.length()) tasks.optJSONObject(i) else null
                if (t == null) { v.setViewVisibility(ROW_IDS[i], View.GONE); continue }
                val id = t.optLong("id")
                v.setViewVisibility(ROW_IDS[i], View.VISIBLE)
                v.setTextViewText(TITLE_IDS[i], t.optString("title"))
                val late = t.optString("due").takeIf { it.isNotBlank() }
                    ?.let { try { OffsetDateTime.parse(it).toInstant().isBefore(now) } catch (e: Exception) { false } } ?: false
                v.setTextColor(TITLE_IDS[i], c.getColor(if (late) R.color.widget_late else R.color.widget_text))
                val p = t.optDouble("points", 0.0)
                v.setTextViewText(PTS_IDS[i], if (p > 0) points(p) else "")
                v.setContentDescription(CHECK_IDS[i], "Finish ${t.optString("title")}")
                v.setOnClickPendingIntent(CHECK_IDS[i], PendingIntent.getBroadcast(c, 100 + i,
                    Intent(c, TodayWidget::class.java).setAction(FINISH)
                        .setData(Uri.parse("bounty://widget/finish/$id")).putExtra("task", id),
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
                v.setOnClickPendingIntent(TITLE_IDS[i], open(c, "/#task-$id", 10 + i))
            }
            AppWidgetManager.getInstance(c).updateAppWidget(ids, v)
        }

        private fun open(c: Context, path: String, req: Int): PendingIntent = PendingIntent.getActivity(c, 200 + req,
            Intent(c, MainActivity::class.java).setData(Uri.parse("bounty://open/widget/$req"))
                .putExtra(Notifier.EXTRA_PATH, path)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

        /** Points as the web app shows them: whole numbers bare, otherwise up to two decimals. */
        fun points(p: Double): String = if (p == Math.rint(p)) p.toLong().toString()
            else "%.2f".format(java.util.Locale.ROOT, p).trimEnd('0').trimEnd('.')
    }

    /** The last answer, kept in the app's preferences: {balance, count, tasks: [{id, title, due, points}], signedOut}. */
    object Store {
        private fun prefs(c: Context) = c.getSharedPreferences("widget", Context.MODE_PRIVATE)
        fun get(c: Context): JSONObject? = prefs(c).getString("state", null)?.let { try { JSONObject(it) } catch (e: Exception) { null } }
        fun put(c: Context, s: JSONObject) = prefs(c).edit().putString("state", s.toString()).apply()
        fun drop(c: Context, task: Long) {
            val s = get(c) ?: return
            val old = s.optJSONArray("tasks") ?: return
            val kept = JSONArray()
            for (i in 0 until old.length()) old.optJSONObject(i)?.takeIf { it.optLong("id") != task }?.let(kept::put)
            put(c, s.put("tasks", kept).put("count", (s.optInt("count") - 1).coerceAtLeast(0)))
        }
    }
}

class WidgetRefreshWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val c = applicationContext
        val sum = Http.call(c, "GET", "/api/summary") ?: return Result.success()
        if (sum.signedOut) {
            TodayWidget.Store.put(c, JSONObject().put("signedOut", true))
            TodayWidget.draw(c)
            return Result.success()
        }
        if (!sum.ok) return if (sum.transient && runAttemptCount < 3) Result.retry() else Result.success()
        val q = URLEncoder.encode("overdue | today", "UTF-8").replace("+", "%20")
        val list = Http.call(c, "GET", "/api/filter?query=$q&limit=${TodayWidget.ROWS}") ?: return Result.success()
        if (!list.ok) return if (list.transient && runAttemptCount < 3) Result.retry() else Result.success()
        val s = sum.json() ?: return Result.success()
        val counts = s.optJSONObject("counts")
        val rows = list.json()?.optJSONArray("groups")?.optJSONObject(0)?.optJSONArray("tasks") ?: JSONArray()
        val tasks = JSONArray()
        for (i in 0 until rows.length()) {
            val t = rows.optJSONObject(i) ?: continue
            tasks.put(JSONObject().put("id", t.optLong("id")).put("title", t.optString("title"))
                .put("due", t.optString("due")).put("points", t.optDouble("points", 0.0)))
        }
        TodayWidget.Store.put(c, JSONObject()
            .put("balance", s.optJSONObject("wallet")?.optDouble("balance", 0.0) ?: 0.0)
            .put("count", (counts?.optInt("overdue") ?: 0) + (counts?.optInt("today") ?: 0))
            .put("tasks", tasks))
        TodayWidget.draw(c)
        return Result.success()
    }
}

class WidgetFinishWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val c = applicationContext
        val task = inputData.getLong("task", 0)
        val r = Http.call(c, "POST", "/api/tasks/$task/done") ?: return Result.success()
        if (r.transient && runAttemptCount < 4) return Result.retry()
        // 409 after a retry: already done. Anything else that failed: say why; the refresh puts the task back.
        if (!r.ok && !(r.code == 409 && runAttemptCount > 0)) {
            Notifier.post(c, task, "Bounty", if (r.signedOut) "Sign in to Bounty, then try again." else "Couldn't finish that: ${r.detail()}",
                "/#task-$task", tag = "widget")
        }
        TodayWidget.refresh(c)
        return Result.success()
    }
}
