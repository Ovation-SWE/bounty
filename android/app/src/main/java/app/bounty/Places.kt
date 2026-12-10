package app.bounty

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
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
import com.google.android.gms.location.Geofence
import com.google.android.gms.location.GeofenceStatusCodes
import com.google.android.gms.location.GeofencingEvent
import com.google.android.gms.location.GeofencingRequest
import com.google.android.gms.location.LocationServices
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import java.util.concurrent.TimeUnit

/**
 * Location reminders: the server keeps them, this phone fires them. The server never does.
 *
 * Each time the Notifier polls (every 15 minutes, or on demand), [sync] reads the member's location reminders
 * of open tasks from GET /api/reminders?kind=location and, when they changed, registers them as geofences
 * with Play Services (at most 100, Android's limit). On arriving at or leaving a place, [GeofenceReceiver]
 * shows a notification (with a Complete button) and reports POST /api/reminders/{id}/fired.
 *
 * Geofences need fine location and, to fire with the app closed, background location ("Allow all the time").
 * MainActivity asks for them, with a reason, only once you have a location reminder.
 */
object Places {
    private const val LIMIT = 100
    private const val CHANNEL = "bounty-places"
    private const val REFIRE_MS = 60 * 60 * 1000L  // GPS jitter at the edge of a place: once an hour at most

    private fun prefs(c: Context) = c.getSharedPreferences("bounty-places", Context.MODE_PRIVATE)

    /** The location reminders last read from the server (id -> reminder JSON). */
    fun saved(c: Context): Map<String, JSONObject> {
        val arr = runCatching { JSONArray(prefs(c).getString("list", "[]")) }.getOrDefault(JSONArray())
        return (0 until arr.length()).associate { arr.getJSONObject(it).let { r -> r.getLong("id").toString() to r } }
    }

    fun count(c: Context) = saved(c).size

    fun hasFine(c: Context) =
        c.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED

    fun hasBackground(c: Context) = Build.VERSION.SDK_INT < 29 ||
        c.checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION) == PackageManager.PERMISSION_GRANTED

    /** Fetch the member's location reminders and register them. Runs on a worker thread. */
    fun sync(c: Context, server: String, cookie: String) {
        val conn = URL("$server/api/reminders?kind=location").openConnection() as HttpURLConnection
        conn.connectTimeout = 10_000
        conn.readTimeout = 10_000
        conn.setRequestProperty("Cookie", cookie)
        if (conn.responseCode != 200) return
        val arr = JSONArray(conn.inputStream.bufferedReader().readText())
        val list = JSONArray()
        for (i in 0 until minOf(arr.length(), LIMIT)) {
            val r = arr.getJSONObject(i)
            val task = r.optJSONObject("task") ?: continue
            if (task.optString("status") != "open") continue
            list.put(JSONObject()
                .put("id", r.getLong("id")).put("taskId", r.getLong("taskId")).put("title", task.optString("title"))
                .put("lat", r.getDouble("lat")).put("lng", r.getDouble("lng")).put("radiusM", r.optInt("radiusM", 150))
                .put("trigger", r.optString("trigger", "arrive")).put("placeName", r.optString("placeName")))
        }
        val text = list.toString()
        val p = prefs(c)
        val changed = text != p.getString("list", null) || p.getBoolean("dirty", true)
        p.edit().putString("list", text).apply()
        if (changed) register(c)
        if (list.length() > 0 && !hasFine(c) && !p.getBoolean("toldPermission", false)) {
            p.edit().putBoolean("toldPermission", true).apply()
            Notifier.post(c, 424243L, "Place reminders need your location",
                "Open Bounty to allow it, or they won't fire.", "/")
        }
    }

    /** (Re)register every saved place as a geofence. Also after a reboot, which clears them. */
    @SuppressLint("MissingPermission")
    fun register(c: Context) {
        val client = LocationServices.getGeofencingClient(c)
        val p = prefs(c)
        if (!hasFine(c)) {
            p.edit().putBoolean("dirty", true).apply()  // try again once allowed
            return
        }
        val fences = saved(c).values.map { r ->
            Geofence.Builder()
                .setRequestId(r.getLong("id").toString())
                .setCircularRegion(r.getDouble("lat"), r.getDouble("lng"), r.getInt("radiusM").toFloat())
                .setTransitionTypes(if (r.getString("trigger") == "leave") Geofence.GEOFENCE_TRANSITION_EXIT
                                    else Geofence.GEOFENCE_TRANSITION_ENTER)
                .setExpirationDuration(Geofence.NEVER_EXPIRE)
                .build()
        }
        client.removeGeofences(pending(c)).addOnCompleteListener {
            if (fences.isEmpty()) {
                p.edit().putBoolean("dirty", false).apply()
                return@addOnCompleteListener
            }
            // No initial trigger: being at the place when it is registered (every sync) isn't an arrival.
            val req = GeofencingRequest.Builder().setInitialTrigger(0).addGeofences(fences).build()
            client.addGeofences(req, pending(c))
                .addOnSuccessListener { p.edit().putBoolean("dirty", false).apply() }
                .addOnFailureListener { p.edit().putBoolean("dirty", true).apply() }
        }
    }

    private fun pending(c: Context): PendingIntent = PendingIntent.getBroadcast(
        c, 0, Intent(c, GeofenceReceiver::class.java),
        // Play Services fills in the event, so this one must be mutable.
        PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
    )

    fun fire(c: Context, id: String) {
        val r = saved(c)[id] ?: return
        val p = prefs(c)
        val now = System.currentTimeMillis()
        if (now - p.getLong("fired-$id", 0) < REFIRE_MS) return
        p.edit().putLong("fired-$id", now).apply()
        val taskId = r.getLong("taskId")
        val place = r.optString("placeName").ifBlank { "the place" }
        val title = "Reminder: ${r.getString("title")}"
        val body = if (r.getString("trigger") == "leave") "You're leaving $place." else "You're at $place."
        show(c, taskId, title, body)
        Api.post(c, "/api/reminders/$id/fired", JSONObject().put("at", Instant.now().toString()), "fired-$id-$now")
    }

    private fun show(c: Context, taskId: Long, title: String, body: String) {
        val nm = c.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Place reminders", NotificationManager.IMPORTANCE_HIGH))
        val open = Intent(c, MainActivity::class.java)
            .putExtra(Notifier.EXTRA_PATH, "/#task-$taskId")
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val openPi = PendingIntent.getActivity(c, taskId.toInt(), open,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val done = Intent(c, ReminderActionReceiver::class.java).putExtra("task", taskId)
        val donePi = PendingIntent.getBroadcast(c, taskId.toInt(), done,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(c, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(title)
            .setContentText(body)
            .setContentIntent(openPi)
            .addAction(0, "Complete", donePi)
            .setAutoCancel(true)
            .build()
        try {
            NotificationManagerCompat.from(c).notify(NOTE_BASE + taskId.toInt(), n)
        } catch (e: SecurityException) {
            // notifications turned off for Bounty
        }
    }

    const val NOTE_BASE = 500_000
}

/** Play Services calls this on a geofence transition, with the app open or not. */
class GeofenceReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, intent: Intent) {
        val event = GeofencingEvent.fromIntent(intent) ?: return
        if (event.hasError()) {
            if (event.errorCode == GeofenceStatusCodes.GEOFENCE_NOT_AVAILABLE) Places.register(c)  // location was off
            return
        }
        event.triggeringGeofences?.forEach { Places.fire(c, it.requestId) }
    }
}

/** Geofences don't survive a reboot or an app update: register them again. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            Places.register(c)
            Notifier.schedule(c)
        }
    }
}

/** The Complete button on a place reminder: checks the task off (queued until there's a connection). */
class ReminderActionReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, intent: Intent) {
        val task = intent.getLongExtra("task", -1)
        if (task < 0) return
        NotificationManagerCompat.from(c).cancel(Places.NOTE_BASE + task.toInt())
        Api.post(c, "/api/tasks/$task/done", JSONObject(), "done-$task")
    }
}

/** A POST to the server with the WebView's session, from WorkManager: waits for a connection, retries. */
object Api {
    fun post(c: Context, path: String, body: JSONObject, key: String) {
        val req = OneTimeWorkRequestBuilder<PostWorker>()
            .setInputData(Data.Builder().putString("path", path).putString("body", body.toString()).build())
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(c).enqueueUniqueWork("post-$key", ExistingWorkPolicy.KEEP, req)
    }
}

class PostWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val c = applicationContext
        val server = Prefs.server(c) ?: return Result.failure()
        val cookie = CookieManager.getInstance().getCookie(server) ?: return Result.retry()
        if (runAttemptCount > 20) return Result.failure()
        val code = try {
            val conn = URL(server + inputData.getString("path")).openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000
            conn.doOutput = true
            conn.setRequestProperty("Cookie", cookie)
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write((inputData.getString("body") ?: "{}").toByteArray()) }
            conn.responseCode
        } catch (e: Exception) {
            return Result.retry()
        }
        return when {
            code in 200..299 -> Result.success()
            code == 401 || code >= 500 || code == 408 || code == 429 -> Result.retry()
            else -> Result.failure()  // e.g. 409: the task was already checked off
        }
    }
}
