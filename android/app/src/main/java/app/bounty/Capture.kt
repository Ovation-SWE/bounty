package app.bounty

import android.content.Context
import android.webkit.CookieManager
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
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * Offline capture. A captured line becomes a WorkManager job that survives the app closing and a reboot,
 * waits for a connection, and posts to /api/capture with the WebView's session cookie. Each line carries an
 * idem_key (a retry counts once) and the time it was typed (so "tomorrow" means the day after that).
 * It works with the app closed and over plain http, where a web page's service worker can't.
 */
object Capture {
    fun enqueue(c: Context, text: String) {
        val key = UUID.randomUUID().toString()
        val req = OneTimeWorkRequestBuilder<CaptureWorker>()
            .setInputData(Data.Builder().putString("text", text).putString("key", key)
                .putString("at", Instant.now().toString()).build())
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(c).enqueueUniqueWork("capture-$key", ExistingWorkPolicy.KEEP, req)
    }
}

class CaptureWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val c = applicationContext
        val text = inputData.getString("text") ?: return Result.failure()
        val server = Prefs.server(c) ?: return Result.retry()
        val cookie = CookieManager.getInstance().getCookie(server)
        if (cookie == null) {
            needsLogin(c)
            return Result.retry()
        }
        val status = try {
            val conn = URL("$server/api/capture").openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000
            conn.doOutput = true
            conn.setRequestProperty("Cookie", cookie)
            conn.setRequestProperty("Content-Type", "application/json")
            val body = JSONObject().put("text", text).put("idem_key", inputData.getString("key"))
                .put("at", inputData.getString("at"))
            conn.outputStream.use { it.write(body.toString().toByteArray()) }
            val code = conn.responseCode
            if (code >= 400) {
                val detail = (conn.errorStream?.bufferedReader()?.readText() ?: "")
                    .let { runCatching { JSONObject(it).optString("detail") }.getOrDefault("") }
                if (code in 400..499 && code != 401 && code != 403 && code != 408 && code != 429) {
                    Notifier.post(c, text.hashCode().toLong(), "Couldn't add a task", "$text: $detail", "/")
                    return Result.failure()  // the server refused this line for good
                }
            }
            code
        } catch (e: Exception) {
            return Result.retry()  // offline or unreachable
        }
        return when {
            status in 200..299 -> Result.success()
            status == 401 || status == 403 -> { needsLogin(c); Result.retry() }
            else -> Result.retry()  // 5xx, 408, 429
        }
    }

    private fun needsLogin(c: Context) =
        Notifier.post(c, 424242L, "Log in to sync your captures",
            "Open Bounty and log in. Your captured tasks are saved and will be sent.", "/")
}
