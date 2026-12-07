package org.videolan.television.ui.browser

import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import org.videolan.medialibrary.MLServiceLocator
import org.videolan.vlc.R
import org.videolan.vlc.gui.view.StereoFrameLayout
import org.videolan.vlc.media.MediaUtils

class TVActivity : BaseTvActivity() {

    public override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.obsidian_tv_dialog)
        findViewById<StereoFrameLayout>(R.id.obsidian_dialog_stereo_root).opaqueStereoBackground = true

        val eyebrow = findViewById<TextView>(R.id.od_eyebrow)
        val title = findViewById<TextView>(R.id.od_title)
        val msg = findViewById<TextView>(R.id.od_message)
        val input = findViewById<EditText>(R.id.od_input1)
        val btnCancel = findViewById<TextView>(R.id.od_btn_cancel)
        val btnPlay = findViewById<TextView>(R.id.od_btn_primary)

        eyebrow.text = "VLC4MVC · NETWORK STREAM"
        title.text = "Open Network Stream (MRL)"
        msg.text = "Enter an SMB, HTTP, RTSP, or direct media URL to play."
        msg.visibility = View.VISIBLE

        input.visibility = View.VISIBLE
        input.hint = "e.g. smb://TRUENAS/PlayPool/Movie/3D movies/movie.mkv"
        input.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI

        btnPlay.text = "▶  Play Stream"
        btnCancel.setOnFocusChangeListener { _, f ->
            btnCancel.setTextColor(if (f) Color.parseColor("#0B0F17") else Color.parseColor("#CBD5E1"))
        }
        btnPlay.setOnFocusChangeListener { _, f ->
            btnPlay.setTextColor(if (f) Color.parseColor("#0B0F17") else Color.parseColor("#7DD3FC"))
        }

        btnCancel.setOnClickListener { finish() }
        btnPlay.setOnClickListener {
            val url = input.text.toString().trim()
            if (url.isEmpty()) {
                Toast.makeText(this, "Enter a valid stream URL", Toast.LENGTH_SHORT).show()
                input.requestFocus()
                return@setOnClickListener
            }
            val mw = MLServiceLocator.getAbstractMediaWrapper(Uri.parse(url))
            MediaUtils.openMedia(this, mw)
            finish()
        }
        input.post { input.requestFocus() }
    }

    override fun refresh() {}
}
