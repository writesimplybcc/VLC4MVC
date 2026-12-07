package org.videolan.television.ui.preferences

import android.annotation.TargetApi
import android.os.Build
import android.os.Bundle
import org.videolan.television.R
import org.videolan.television.ui.browser.BaseTvActivity
import org.videolan.vlc.PlaybackService

@TargetApi(Build.VERSION_CODES.JELLY_BEAN_MR1)
class PreferencesActivity : BaseTvActivity() {

    var extraEndPoint: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.tv_preferences_activity)
        if (savedInstanceState == null) {
            val cat = intent?.getStringExtra(ObsidianSettingsFragment.ARG_CATEGORY)
            supportFragmentManager.beginTransaction()
                .replace(R.id.tv_preferences_fragment_container, ObsidianSettingsFragment.newInstance(cat))
                .commit()
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        val frag = supportFragmentManager.findFragmentById(R.id.tv_preferences_fragment_container) as? ObsidianSettingsFragment
        if (frag?.handleBack() == true) return
        super.onBackPressed()
    }

    override fun refresh() {}

    fun setRestart() { setResult(RESULT_RESTART) }
    fun setRestartApp() { setResult(RESULT_RESTART_APP) }
    fun exitAndRescan() { setRestart(); finish() }
    fun detectHeadset(detect: Boolean) {
        val le = PlaybackService.headSetDetection
        if (le.hasObservers()) le.value = detect
    }

    companion object {
        const val RESULT_RESTART = 2
        const val RESULT_RESTART_APP = 3
        const val EXTRA_PREF_END_POINT = "extra_pref_end_point"
    }
}
