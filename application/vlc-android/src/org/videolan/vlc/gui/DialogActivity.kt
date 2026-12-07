package org.videolan.vlc.gui

import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.widget.CheckBox
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import androidx.lifecycle.MutableLiveData
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import org.videolan.libvlc.Dialog
import org.videolan.medialibrary.interfaces.media.MediaWrapper
import org.videolan.resources.AndroidDevices
import org.videolan.resources.util.parcelable
import org.videolan.tools.LOGIN_STORE
import org.videolan.tools.Settings
import org.videolan.tools.putSingle
import org.videolan.vlc.R
import org.videolan.vlc.gui.dialogs.DeviceDialog
import org.videolan.vlc.gui.dialogs.NetworkServerDialog
import org.videolan.vlc.gui.view.StereoFrameLayout
import org.videolan.vlc.media.MediaUtils
import org.videolan.vlc.repository.BrowserFavRepository
import org.videolan.vlc.util.showVlcDialog

class DialogActivity : BaseActivity() {
    override fun getSnackAnchorView(overAudioPlayer: Boolean): View? = findViewById<View>(android.R.id.content)
    private var preventFinish = false
    private var activeVlcDialog: Dialog? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val key = intent.action
        if (key.isNullOrEmpty()) {
            finish()
            return
        }

        // On Android TV, render SMB Login / Add Server / Question / Error directly inside our
        // 4K StereoFrameLayout Obsidian UI so dialogs NEVER break 3D mode or revert to legacy VLC UI!
        if (AndroidDevices.isTv || Settings.showTvUi) {
            when (key) {
                KEY_SERVER -> {
                    setupObsidianServerDialog()
                    return
                }
                KEY_DIALOG -> {
                    val d = dialog
                    dialog = null
                    if (d != null) {
                        activeVlcDialog = d
                        setupObsidianVlcDialog(d)
                        return
                    }
                    finish()
                    return
                }
            }
        }

        setContentView(R.layout.transparent)
        when (key) {
            KEY_SERVER -> setupServerDialog()
            KEY_SUBS_DL -> setupSubsDialog()
            KEY_DEVICE -> setupDeviceDialog()
            KEY_DIALOG -> {
                dialog?.run {
                    showVlcDialog(this)
                    loginDialogShown.postValue(true)
                    dialog = null
                } ?: finish()
            }
            else -> finish()
        }
    }

    private fun styleBtnFocus(btn: TextView, primary: Boolean = false) {
        val defaultColor = if (primary) Color.parseColor("#7DD3FC") else Color.parseColor("#CBD5E1")
        btn.setTextColor(defaultColor)
        btn.setOnFocusChangeListener { _, hasFocus ->
            btn.setTextColor(if (hasFocus) Color.parseColor("#0B0F17") else defaultColor)
        }
    }

    private fun setupObsidianServerDialog() {
        setContentView(R.layout.obsidian_tv_dialog)
        findViewById<StereoFrameLayout>(R.id.obsidian_dialog_stereo_root).opaqueStereoBackground = true

        val eyebrow = findViewById<TextView>(R.id.od_eyebrow)
        val title = findViewById<TextView>(R.id.od_title)
        val msg = findViewById<TextView>(R.id.od_message)
        val protoRow = findViewById<View>(R.id.od_protocol_row)
        val pSmb = findViewById<TextView>(R.id.od_proto_smb)
        val pFtp = findViewById<TextView>(R.id.od_proto_ftp)
        val pSftp = findViewById<TextView>(R.id.od_proto_sftp)
        val pNfs = findViewById<TextView>(R.id.od_proto_nfs)
        val inServer = findViewById<EditText>(R.id.od_input1)
        val inPath = findViewById<EditText>(R.id.od_input2)
        val inName = findViewById<EditText>(R.id.od_input3)
        val btnCancel = findViewById<TextView>(R.id.od_btn_cancel)
        val btnSave = findViewById<TextView>(R.id.od_btn_primary)

        eyebrow.text = "VLC4MVC · NETWORK FAVORITE"
        title.text = "Add SMB / Network Server"
        msg.text = "Enter your NAS IP or hostname (e.g. 192.168.1.10 or TRUENAS) and optional folder path."
        msg.visibility = View.VISIBLE
        protoRow.visibility = View.VISIBLE

        inServer.visibility = View.VISIBLE
        inServer.hint = "Server IP / Hostname (e.g. TRUENAS)"
        inServer.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS

        inPath.visibility = View.VISIBLE
        inPath.hint = "Share / Folder Path (e.g. PlayPool/Movie/3D movies)"
        inPath.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS

        inName.visibility = View.VISIBLE
        inName.hint = "Display Name (e.g. TrueNAS 3D Movies)"

        var protocol = "smb"
        val protos = listOf(pSmb to "smb", pFtp to "ftp", pSftp to "sftp", pNfs to "nfs")
        fun refreshProtos() {
            protos.forEach { (tv, code) ->
                val active = (code == protocol)
                tv.setTextColor(when {
                    tv.hasFocus() -> Color.parseColor("#0B0F17")
                    active -> Color.parseColor("#7DD3FC")
                    else -> Color.parseColor("#94A3B8")
                })
            }
        }
        protos.forEach { (tv, code) ->
            tv.setOnFocusChangeListener { _, _ -> refreshProtos() }
            tv.setOnClickListener { protocol = code; refreshProtos() }
        }
        refreshProtos()

        intent.parcelable<MediaWrapper>(EXTRA_MEDIA)?.let { mw ->
            mw.uri.scheme?.let { protocol = it.lowercase() }
            inServer.setText(mw.uri.host ?: "")
            inPath.setText(mw.uri.path?.trimStart('/') ?: "")
            inName.setText(mw.title ?: "")
            refreshProtos()
        }

        btnSave.text = "Save Favorite"
        styleBtnFocus(btnCancel, primary = false)
        styleBtnFocus(btnSave, primary = true)

        btnCancel.setOnClickListener { finish() }
        btnSave.setOnClickListener {
            val host = inServer.text.toString().trim()
            if (host.isEmpty()) {
                Toast.makeText(this, "Enter a server IP or hostname", Toast.LENGTH_SHORT).show()
                inServer.requestFocus()
                return@setOnClickListener
            }
            val folder = inPath.text.toString().trim().trimStart('/')
            val uriStr = if (folder.isEmpty()) "$protocol://$host" else "$protocol://$host/$folder"
            val name = inName.text.toString().trim().ifEmpty { host }
            lifecycleScope.launch {
                BrowserFavRepository.getInstance(this@DialogActivity)
                    .addNetworkFavItem(Uri.parse(uriStr), name, null)
                Toast.makeText(this@DialogActivity, "Saved $name to Network Favorites", Toast.LENGTH_SHORT).show()
                finish()
            }
        }
        inServer.post { inServer.requestFocus() }
    }

    private fun setupObsidianVlcDialog(d: Dialog) {
        setContentView(R.layout.obsidian_tv_dialog)
        findViewById<StereoFrameLayout>(R.id.obsidian_dialog_stereo_root).opaqueStereoBackground = true

        val eyebrow = findViewById<TextView>(R.id.od_eyebrow)
        val title = findViewById<TextView>(R.id.od_title)
        val msg = findViewById<TextView>(R.id.od_message)
        val inUser = findViewById<EditText>(R.id.od_input1)
        val inPass = findViewById<EditText>(R.id.od_input2)
        val chkStore = findViewById<CheckBox>(R.id.od_checkbox)
        val btnCancel = findViewById<TextView>(R.id.od_btn_cancel)
        val btnSec = findViewById<TextView>(R.id.od_btn_secondary)
        val btnPri = findViewById<TextView>(R.id.od_btn_primary)

        title.text = d.title?.takeIf { it.isNotBlank() } ?: "VLC4MVC"
        if (!d.text.isNullOrBlank()) {
            msg.text = d.text
            msg.visibility = View.VISIBLE
        }

        styleBtnFocus(btnCancel, primary = false)
        styleBtnFocus(btnSec, primary = false)
        styleBtnFocus(btnPri, primary = true)

        when (d) {
            is Dialog.LoginDialog -> {
                loginDialogShown.postValue(true)
                eyebrow.text = "VLC4MVC · SMB CREDENTIALS"
                inUser.visibility = View.VISIBLE
                inUser.hint = "Username"
                inUser.setText(d.defaultUsername ?: "")
                inPass.visibility = View.VISIBLE
                inPass.hint = "Password"
                inPass.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                val prefs = Settings.getInstance(this)
                if (d.asksStore()) {
                    chkStore.visibility = View.VISIBLE
                    chkStore.isChecked = prefs.getBoolean(LOGIN_STORE, true)
                }
                btnPri.text = "Connect"
                btnPri.setOnClickListener {
                    val store = chkStore.visibility == View.VISIBLE && chkStore.isChecked
                    prefs.putSingle(LOGIN_STORE, store)
                    d.postLogin(inUser.text.toString().trim(), inPass.text.toString().trim(), store)
                    activeVlcDialog = null
                    finish()
                }
                btnCancel.setOnClickListener {
                    d.dismiss()
                    activeVlcDialog = null
                    finish()
                }
                inUser.post { inUser.requestFocus() }
            }
            is Dialog.QuestionDialog -> {
                eyebrow.text = "VLC4MVC · CONFIRMATION"
                btnCancel.text = d.cancelText ?: "Cancel"
                btnCancel.setOnClickListener {
                    d.dismiss()
                    activeVlcDialog = null
                    finish()
                }
                val a1 = d.action1Text
                val a2 = d.action2Text
                if (!a1.isNullOrBlank()) {
                    btnPri.text = a1
                    btnPri.visibility = View.VISIBLE
                    btnPri.setOnClickListener {
                        d.postAction(1)
                        activeVlcDialog = null
                        finish()
                    }
                } else {
                    btnPri.visibility = View.GONE
                }
                if (!a2.isNullOrBlank()) {
                    btnSec.text = a2
                    btnSec.visibility = View.VISIBLE
                    btnSec.setOnClickListener {
                        d.postAction(2)
                        activeVlcDialog = null
                        finish()
                    }
                }
                btnPri.post { (if (btnPri.visibility == View.VISIBLE) btnPri else btnCancel).requestFocus() }
            }
            else -> {
                eyebrow.text = "VLC4MVC · NOTICE"
                btnCancel.visibility = View.GONE
                btnPri.text = "OK"
                btnPri.setOnClickListener {
                    d.dismiss()
                    activeVlcDialog = null
                    finish()
                }
                btnPri.post { btnPri.requestFocus() }
            }
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        activeVlcDialog?.dismiss()
        activeVlcDialog = null
        super.onBackPressed()
    }

    private fun setupDeviceDialog() {
        window.decorView.alpha = 0f
        val dialog = DeviceDialog()
        val intent = intent
        dialog.setDevice(intent.getStringExtra(EXTRA_PATH)!!, intent.getStringExtra(EXTRA_UUID)!!, intent.getBooleanExtra(EXTRA_SCAN, false))
        dialog.show(supportFragmentManager, "device_dialog")
    }

    private fun setupServerDialog() {
        val networkServerDialog = NetworkServerDialog()
        intent.parcelable<MediaWrapper>(EXTRA_MEDIA)?.let {
            networkServerDialog.setServer(it)
        }
        networkServerDialog.show(supportFragmentManager, "fragment_edit_network")
    }

    private fun setupSubsDialog() {
        val medialist = intent.parcelable<MediaWrapper>(EXTRA_MEDIA)
        if (medialist != null) MediaUtils.getSubs(this, medialist) else finish()
    }

    override fun finish() {
        loginDialogShown.postValue(false)
        if (preventFinish) {
            preventFinish = false
            return
        }
        super.finish()
    }

    fun preventFinish() { preventFinish = true }

    companion object {
        var dialog: Dialog? = null
        var loginDialogShown = MutableLiveData(false)
        const val KEY_SERVER = "serverDialog"
        const val KEY_SUBS_DL = "subsdlDialog"
        const val KEY_DEVICE = "deviceDialog"
        const val KEY_DIALOG = "vlcDialog"
        const val EXTRA_MEDIA = "media"
        const val EXTRA_PATH = "path"
        const val EXTRA_UUID = "uuid"
        const val EXTRA_SCAN = "scan"
    }
}
