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
import android.text.InputType
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback

/**
 * The Bounty web app in a WebView, plus what a page can't do on its own: notifications while the app
 * is closed (Notifier polls the server). The server address is asked for once and kept in prefs.
 */
class MainActivity : ComponentActivity() {
    private lateinit var web: WebView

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
        val server = Prefs.server(this)
        if (server == null) askForServer() else open(server, intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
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
