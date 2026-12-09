package app.bounty

import android.app.AlertDialog
import android.content.Intent
import android.os.Bundle
import android.text.InputType
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.Toast
import androidx.activity.ComponentActivity

/**
 * Two ways in, no app to open first:
 *  - Share > Bounty from any app: the shared text is captured straight away.
 *  - The "Capture" launcher shortcut: a one-line box, Enter to capture.
 * Either way it is queued (see Capture) and sent when there is a connection.
 */
class CaptureActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (intent.action == Intent.ACTION_SEND) {
            val text = listOfNotNull(
                intent.getStringExtra(Intent.EXTRA_SUBJECT), intent.getStringExtra(Intent.EXTRA_TEXT)
            ).joinToString(" ").trim()
            if (text.isNotEmpty()) {
                Capture.enqueue(this, text)
                Toast.makeText(this, "Captured", Toast.LENGTH_SHORT).show()
            }
            finish()
            return
        }
        ask()
    }

    private fun ask() {
        val input = EditText(this).apply {
            hint = "gym mon wed fri 6pm 40p #health"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            imeOptions = EditorInfo.IME_ACTION_SEND
            setSingleLine()
        }
        fun save(): Boolean {
            val text = input.text.toString().trim()
            if (text.isEmpty()) return false
            Capture.enqueue(this, text)
            Toast.makeText(this, "Captured", Toast.LENGTH_SHORT).show()
            return true
        }
        val dialog = AlertDialog.Builder(this)
            .setTitle("Capture a task")
            .setView(input)
            .setPositiveButton("Capture") { _, _ -> save() }
            .setNegativeButton("Cancel", null)
            .setOnDismissListener { finish() }
            .create()
        input.setOnEditorActionListener { _, _, _ -> if (save()) { dialog.dismiss(); true } else false }
        dialog.show()
    }
}
