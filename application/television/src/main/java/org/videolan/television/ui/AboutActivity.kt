package org.videolan.television.ui

import android.content.Intent
import android.os.Bundle
import org.videolan.television.ui.browser.BaseTvActivity
import org.videolan.television.ui.preferences.ObsidianSettingsFragment
import org.videolan.television.ui.preferences.PreferencesActivity

class AboutActivity : BaseTvActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        startActivity(
            Intent(this, PreferencesActivity::class.java)
                .putExtra(ObsidianSettingsFragment.ARG_CATEGORY, "about")
        )
        finish()
    }

    override fun refresh() {}
}
