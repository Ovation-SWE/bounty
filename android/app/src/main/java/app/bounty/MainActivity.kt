package app.bounty

import android.Manifest
import android.annotation.SuppressLint
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.speech.RecognizerIntent
import android.text.InputType
import android.view.HapticFeedbackConstants
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts

/**
 * The Bounty web app in a WebView, plus what a page can't do on its own: notifications while the app
 * is closed (Notifier polls the server), speech to text (the system's recognizer; a WebView has none that works)
 * and haptics for drag and drop. The server address is asked for once and kept in prefs.
 */
class MainActivity : ComponentActivity() {
    private lateinit var web: WebView

    /** What the system's speech sheet heard goes back to the page's listener (lib/ai.js AndroidSpeech). */
    private val speech = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
        val text = r.data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull()
        val js = "window.__bountyHeard && window.__bountyHeard(${org.json.JSONObject.quote(text ?: "")})"
        web.evaluateJavascript(js, null)
    }

    private fun speechIntent(lang: String) = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
        putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        putExtra(RecognizerIntent.EXTRA_PROMPT, "Say the task, like \"call mom tomorrow 6pm 10 points\"")
        if (lang.isNotBlank()) putExtra(RecognizerIntent.EXTRA_LANGUAGE, lang)
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        web = WebView(this)
        setContentView(web)
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        CookieManager.getInstance().setAcceptCookie(true)
        web.addJavascriptInterface(Bridge(), "BountyAndroid")
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val server = Prefs.server(this@MainActivity) ?: return false
                if (request.url.toString().startsWith(server)) return false
                startActivity(Intent(Intent.ACTION_VIEW, request.url))  // other sites open in the browser
                return true
            }

            override fun onPageFinished(view: WebView, url: String) {
                CookieManager.getInstance().flush()  // the poller reads the session cookie
            }
        }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web.canGoBack()) web.goBack() else finish()
            }
        })
        askForNotifications()
        Notifier.schedule(this)
        Updater.schedule(this)
        if (intent?.getBooleanExtra(Updater.EXTRA_UPDATE, false) == true) Updater.checkNow(this)
        else Updater.offerOnOpen(this)
        val server = Prefs.server(this)
        if (server == null) askForServer() else open(server, intent)
    }

    override fun onResume() {
        super.onResume()
        askForLocationIfNeeded()
    }

    /**
     * Location reminders need fine location, then background location ("Allow all the time") to fire with the
     * app closed. Asked only once you have a location reminder, with the reason first, and at most once a day.
     */
    private fun askForLocationIfNeeded() {
        if (Places.count(this) == 0 || (Places.hasFine(this) && Places.hasBackground(this))) return
        val p = getSharedPreferences("bounty", Context.MODE_PRIVATE)
        if (System.currentTimeMillis() - p.getLong("locationAsked", 0) < 24 * 3600 * 1000L) return
        p.edit().putLong("locationAsked", System.currentTimeMillis()).apply()
        if (!Places.hasFine(this)) {
            AlertDialog.Builder(this)
                .setTitle("Reminders at places")
                .setMessage("You have reminders for when you arrive at or leave a place. Bounty needs your location " +
                    "to notice that. It stays on this phone: only which reminder fired is sent to your server.")
                .setPositiveButton("Continue") { _, _ ->
                    requestPermissions(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION,
                        Manifest.permission.ACCESS_COARSE_LOCATION), LOCATION)
                }
                .setNegativeButton("Not now", null)
                .show()
        } else askForBackground()
    }

    private fun askForBackground() {
        if (Places.hasBackground(this) || Build.VERSION.SDK_INT < 29) return
        AlertDialog.Builder(this)
            .setTitle("With Bounty closed")
            .setMessage("To remind you at a place while Bounty is closed, choose \"Allow all the time\" on the next " +
                "screen. Otherwise place reminders work only while the app is open.")
            .setPositiveButton("Continue") { _, _ ->
                requestPermissions(arrayOf(Manifest.permission.ACCESS_BACKGROUND_LOCATION), BACKGROUND)
            }
            .setNegativeButton("Not now", null)
            .show()
    }

    @Deprecated("Deprecated in Java")
    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == LOCATION && Places.hasFine(this)) {
            Places.register(this)
            askForBackground()
        } else if (requestCode == BACKGROUND) {
            Places.register(this)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.getBooleanExtra(Updater.EXTRA_UPDATE, false)) Updater.checkNow(this)
        Prefs.server(this)?.let { open(it, intent) }
    }

    private fun open(server: String, intent: Intent?) {
        val path = intent?.getStringExtra(Notifier.EXTRA_PATH) ?: "/"
        web.loadUrl(server + path)
    }

    private fun askForServer() {
        val input = EditText(this).apply {
            hint = "http://nas.tailnet.ts.net:8777"
            inputType = InputType.TYPE_TEXT_VARIATION_URI
            setText(Prefs.server(this@MainActivity) ?: "http://")
        }
        AlertDialog.Builder(this)
            .setTitle("Your Bounty server")
            .setMessage("The address Bounty runs at (over Tailscale or your home network).")
            .setView(input)
            .setCancelable(Prefs.server(this) != null)
            .setPositiveButton("Open") { _, _ ->
                var url = input.text.toString().trim().trimEnd('/')
                if (!url.startsWith("http://") && !url.startsWith("https://")) url = "http://$url"
                Prefs.setServer(this, url)
                open(url, null)
            }
            .show()
    }

    private fun askForNotifications() {
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
    }

    /** window.BountyAndroid in the page. */
    inner class Bridge {
        @JavascriptInterface
        fun changeServer() = runOnUiThread { askForServer() }

        @JavascriptInterface
        fun checkNow() = Notifier.checkNow(this@MainActivity)

        /** The installed version, for Settings: {"name", "code", "updates"}. */
        @JavascriptInterface
        fun appVersion(): String = org.json.JSONObject()
            .put("name", BuildConfig.VERSION_NAME).put("code", BuildConfig.VERSION_CODE)
            .put("updates", Updater.enabled).toString()

        @JavascriptInterface
        fun checkForUpdate() = runOnUiThread { Updater.checkNow(this@MainActivity) }

        /** The running work session from the page (GET /api/work/current's shape; empty: none), as a notification. */
        @JavascriptInterface
        fun workSession(json: String) {
            val w = json.takeIf { it.isNotBlank() && it != "null" }?.let { try { org.json.JSONObject(it) } catch (e: Exception) { null } }
            WorkSession.show(this@MainActivity, w)
        }

        /** Something changed on the page (a task finished, points moved): bring the home-screen widget up to date. */
        @JavascriptInterface
        fun refreshWidget() = TodayWidget.refresh(this@MainActivity)

        /** Whether this phone has a speech recognizer to open. */
        @JavascriptInterface
        fun canListen(): Boolean = speechIntent("").resolveActivity(packageManager) != null

        /** Open the system's speech sheet; the text comes back through window.__bountyHeard (empty: nothing heard). */
        @JavascriptInterface
        fun listen(lang: String) = runOnUiThread {
            try { speech.launch(speechIntent(lang)) } catch (e: android.content.ActivityNotFoundException) {
                web.evaluateJavascript("window.__bountyHeard && window.__bountyHeard('')", null)
            }
        }

        /** A small bump under the finger: "tick" (a target sticks), "lift" (a row picked up), "drop". */
        @JavascriptInterface
        fun haptic(kind: String) = runOnUiThread {
            web.performHapticFeedback(when (kind) {
                "lift" -> HapticFeedbackConstants.LONG_PRESS
                "drop" -> if (Build.VERSION.SDK_INT >= 30) HapticFeedbackConstants.CONFIRM else HapticFeedbackConstants.VIRTUAL_KEY
                else -> if (Build.VERSION.SDK_INT >= 27) HapticFeedbackConstants.TEXT_HANDLE_MOVE else HapticFeedbackConstants.CLOCK_TICK
            })
        }
    }

    companion object {
        private const val LOCATION = 2
        private const val BACKGROUND = 3
    }
}

object Prefs {
    private fun prefs(c: Context) = c.getSharedPreferences("bounty", Context.MODE_PRIVATE)
    fun server(c: Context): String? = prefs(c).getString("server", null)
    fun setServer(c: Context, url: String) = prefs(c).edit().putString("server", url).putLong("seen", 0).apply()
    fun seen(c: Context): Long = prefs(c).getLong("seen", 0)
    fun setSeen(c: Context, id: Long) = prefs(c).edit().putLong("seen", id).apply()
    fun uri(c: Context): Uri? = server(c)?.let(Uri::parse)
}
