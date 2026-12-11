package app.bounty

import android.app.Activity
import android.app.AlertDialog
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.widget.ProgressBar
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.IntentCompat
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/**
 * Updates from GitHub. CI (.github/workflows/android.yml) publishes each build as a release with `bounty.apk` and
 * `version.json` ({versionCode, versionName, apk, sha256}); BuildConfig.UPDATE_URL points at the latest release.
 * The app checks every 6 hours and on open, and installs with PackageInstaller. Android itself refuses an APK not
 * signed with this app's key, so only our own builds can replace it.
 */
object Updater {
    data class Release(val code: Long, val name: String, val apk: String, val sha256: String, val size: Long)

    private const val CHANNEL = "updates"
    private const val WORK = "bounty-updates"
    private const val NOTIFICATION = 7_000_001
    const val EXTRA_UPDATE = "update"

    val enabled get() = BuildConfig.UPDATE_URL.startsWith("https://")
    val installed: Long get() = BuildConfig.VERSION_CODE.toLong()

    /** The latest release, or null when GitHub can't be reached. Network: call off the main thread. */
    fun latest(): Release? {
        if (!enabled) return null
        return try {
            val con = URL("${BuildConfig.UPDATE_URL}/version.json").openConnection() as HttpURLConnection
            con.connectTimeout = 15_000
            con.readTimeout = 15_000
            if (con.responseCode != 200) return null
            val j = JSONObject(con.inputStream.bufferedReader().use { it.readText() })
            val apk = j.getString("apk")
            if (!apk.startsWith("https://")) return null
            Release(j.getLong("versionCode"), j.optString("versionName"), apk,
                j.getString("sha256").lowercase(), j.optLong("size"))
        } catch (e: Exception) {
            null
        }
    }

    fun schedule(c: Context) {
        if (!enabled) return
        val net = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
        WorkManager.getInstance(c).enqueueUniquePeriodicWork(
            WORK, ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<UpdateWorker>(6, TimeUnit.HOURS).setConstraints(net).build()
        )
    }

    /** Offer each new version once per [way] ("updateNotified", "updateOffered"): a notification, and a dialog on open. */
    private fun firstOffer(c: Context, r: Release, way: String): Boolean {
        val p = c.getSharedPreferences("bounty", Context.MODE_PRIVATE)
        if (r.code <= installed || p.getLong(way, 0) >= r.code) return false
        p.edit().putLong(way, r.code).apply()
        return true
    }

    fun notifyIfNew(c: Context, r: Release) {
        if (!firstOffer(c, r, "updateNotified")) return
        val nm = c.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "App updates", NotificationManager.IMPORTANCE_LOW))
        val open = Intent(c, MainActivity::class.java).putExtra(EXTRA_UPDATE, true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val pi = PendingIntent.getActivity(c, NOTIFICATION, open,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(c, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle("Bounty ${r.name} is ready")
            .setContentText("Tap to update the app.")
            .setContentIntent(pi)
            .setAutoCancel(true)
            .build()
        try {
            NotificationManagerCompat.from(c).notify(NOTIFICATION, n)
        } catch (e: SecurityException) {
            // notifications turned off for Bounty: the app offers it on open instead
        }
    }

    /** On open: if a new version hasn't been offered yet, offer it. */
    fun offerOnOpen(a: Activity) = thread {
        val r = latest() ?: return@thread
        if (firstOffer(a, r, "updateOffered")) a.runOnUiThread { offer(a, r) }
    }

    /** The Settings button (and the notification): check now and say what was found. */
    fun checkNow(a: Activity) = thread {
        val r = latest()
        a.runOnUiThread {
            when {
                r == null -> Toast.makeText(a, "Couldn't reach GitHub to check for updates.", Toast.LENGTH_LONG).show()
                r.code <= installed -> Toast.makeText(a, "Bounty is up to date (${BuildConfig.VERSION_NAME}).",
                    Toast.LENGTH_LONG).show()
                else -> offer(a, r)
            }
        }
    }

    private fun offer(a: Activity, r: Release) {
        if (a.isFinishing) return
        AlertDialog.Builder(a)
            .setTitle("Update Bounty")
            .setMessage("Version ${r.name} is ready (you have ${BuildConfig.VERSION_NAME}). Bounty restarts " +
                "after the update; your tasks are on your server and aren't touched.")
            .setPositiveButton("Update") { _, _ -> start(a, r) }
            .setNegativeButton("Later", null)
            .show()
    }

    /** Download, check, install. Android asks once to allow installs from Bounty. */
    private fun start(a: Activity, r: Release) {
        if (Build.VERSION.SDK_INT >= 26 && !a.packageManager.canRequestPackageInstalls()) {
            AlertDialog.Builder(a)
                .setTitle("Allow updates")
                .setMessage("Android needs your OK, once, for Bounty to install its own updates. Turn on " +
                    "\"Allow from this source\", come back, and tap Update again.")
                .setPositiveButton("Open settings") { _, _ ->
                    a.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:${a.packageName}")))
                }
                .setNegativeButton("Cancel", null)
                .show()
            return
        }
        val bar = ProgressBar(a, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            setPadding(48, 24, 48, 24)
        }
        val dialog = AlertDialog.Builder(a).setTitle("Downloading ${r.name}…").setView(bar)
            .setCancelable(false).show()
        thread {
            val error = try {
                val apk = download(a, r) { pct -> a.runOnUiThread { bar.progress = pct } }
                install(a, apk)
                null
            } catch (e: Exception) {
                e.message ?: e.javaClass.simpleName
            }
            a.runOnUiThread {
                dialog.dismiss()
                if (error != null) Toast.makeText(a, "Update failed: $error", Toast.LENGTH_LONG).show()
            }
        }
    }

    private fun download(c: Context, r: Release, progress: (Int) -> Unit): File {
        val file = File(c.cacheDir, "update.apk")
        val con = URL(r.apk).openConnection() as HttpURLConnection  // follows GitHub's https redirect
        con.connectTimeout = 15_000
        con.readTimeout = 30_000
        if (con.responseCode != 200) throw IllegalStateException("GitHub answered ${con.responseCode}")
        val total = con.contentLengthLong.takeIf { it > 0 } ?: r.size
        val sha = MessageDigest.getInstance("SHA-256")
        con.inputStream.use { input ->
            file.outputStream().use { out ->
                val buf = ByteArray(64 * 1024)
                var done = 0L
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break
                    out.write(buf, 0, n)
                    sha.update(buf, 0, n)
                    done += n
                    if (total > 0) progress((done * 100 / total).toInt())
                }
            }
        }
        val got = sha.digest().joinToString("") { "%02x".format(it) }
        if (got != r.sha256) {
            file.delete()
            throw IllegalStateException("the download was damaged; try again")
        }
        return file
    }

    private fun install(c: Context, apk: File) {
        val installer = c.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(c.packageName)
            // Once Bounty installed itself, later updates need no tap (Android 12+).
            if (Build.VERSION.SDK_INT >= 31) setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        }
        val id = installer.createSession(params)
        installer.openSession(id).use { s ->
            s.openWrite("bounty.apk", 0, apk.length()).use { out ->
                apk.inputStream().use { it.copyTo(out) }
                s.fsync(out)
            }
            // The system adds the result to this intent, so it must be mutable; it's explicit, to our own receiver.
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or
                (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val done = PendingIntent.getBroadcast(c, id, Intent(c, InstallReceiver::class.java), flags)
            s.commit(done.intentSender)
        }
    }
}

class UpdateWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val r = Updater.latest() ?: return Result.success()  // offline: the next run tries again
        Updater.notifyIfNew(applicationContext, r)
        return Result.success()
    }
}

/** PackageInstaller's answer: show Android's confirm screen when it wants one, report failures. */
class InstallReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, intent: Intent) {
        when (val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                val confirm = IntentCompat.getParcelableExtra(intent, Intent.EXTRA_INTENT, Intent::class.java) ?: return
                c.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }
            PackageInstaller.STATUS_SUCCESS, PackageInstaller.STATUS_FAILURE_ABORTED -> Unit  // done, or you said no
            PackageInstaller.STATUS_FAILURE_CONFLICT, PackageInstaller.STATUS_FAILURE_INCOMPATIBLE ->
                Toast.makeText(c, "This copy of Bounty was signed with another key, so it can't update itself. " +
                    "Uninstall it once and install bounty.apk from the GitHub releases page.", Toast.LENGTH_LONG).show()
            else -> {
                val why = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "status $status"
                Toast.makeText(c, "Update failed: $why", Toast.LENGTH_LONG).show()
            }
        }
    }
}
