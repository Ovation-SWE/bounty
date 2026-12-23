package app.bounty

import android.content.Context
import android.webkit.CookieManager
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * A call to the Bounty server from the background (the work-session notification, the widget), with the WebView's
 * session cookie, as Actions.kt does. Never a stored token.
 */
object Http {
    /** What came back: the status and the body (0 and "" when the server couldn't be reached). */
    data class Reply(val code: Int, val body: String) {
        val ok get() = code in 200..299
        val signedOut get() = code == 401
        val transient get() = code == 0 || code >= 500 || code == 408 || code == 429
        fun json(): JSONObject? = try { JSONObject(body) } catch (e: Exception) { null }
        fun detail(): String = json()?.optString("detail").orEmpty().ifBlank { if (code == 0) "couldn't reach Bounty" else "Error $code" }
    }

    /** Null when there's no server or no sign-in on this phone. */
    fun call(c: Context, method: String, path: String, body: JSONObject? = null): Reply? {
        val server = Prefs.server(c) ?: return null
        val cookie = CookieManager.getInstance().getCookie(server) ?: return null
        return try {
            val conn = URL(server + path).openConnection() as HttpURLConnection
            conn.requestMethod = method
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000
            conn.setRequestProperty("Cookie", cookie)
            conn.setRequestProperty("Accept", "application/json")
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            Reply(code, stream?.bufferedReader()?.use { it.readText() }.orEmpty())
        } catch (e: IOException) {
            Reply(0, "")
        }
    }
}
