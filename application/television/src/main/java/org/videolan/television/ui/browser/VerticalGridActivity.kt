package org.videolan.television.ui.browser

import android.annotation.TargetApi
import android.os.Build
import android.os.Bundle
import android.view.KeyEvent
import android.view.LayoutInflater
import android.view.View
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import org.videolan.medialibrary.MLServiceLocator
import org.videolan.resources.FAVORITE_TITLE
import org.videolan.resources.HEADER_CATEGORIES
import org.videolan.resources.HEADER_DIRECTORIES
import org.videolan.resources.HEADER_MOVIES
import org.videolan.resources.HEADER_NETWORK
import org.videolan.resources.HEADER_PLAYLISTS
import org.videolan.resources.HEADER_TV_SHOW
import org.videolan.resources.HEADER_VIDEO
import org.videolan.resources.KEY_URI
import org.videolan.resources.util.parcelable
import org.videolan.television.R
import org.videolan.television.databinding.TvVerticalGridBinding
import org.videolan.television.ui.MainTvActivity
import org.videolan.television.ui.browser.interfaces.BrowserActivityInterface
import org.videolan.vlc.interfaces.BrowserFragmentInterface
import org.videolan.vlc.viewmodels.browser.TYPE_FILE
import org.videolan.vlc.viewmodels.browser.TYPE_NETWORK

@TargetApi(Build.VERSION_CODES.JELLY_BEAN_MR1)
class VerticalGridActivity : BaseTvActivity(), BrowserActivityInterface {

    private lateinit var binding: TvVerticalGridBinding

    public override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = TvVerticalGridBinding.inflate(LayoutInflater.from(this))
        setContentView(binding.root)
        if (savedInstanceState == null) {
            val type = intent.getLongExtra(MainTvActivity.BROWSER_TYPE, HEADER_NETWORK)
            val frag: Fragment = when (type) {
                HEADER_NETWORK -> {
                    val uri = intent.data ?: intent.parcelable(KEY_URI)
                    val item = uri?.let { MLServiceLocator.getAbstractMediaWrapper(it) }
                    if (item != null && intent.hasExtra(FAVORITE_TITLE)) {
                        item.title = intent.getStringExtra(FAVORITE_TITLE)
                    }
                    ObsidianBrowserFragment.newInstance(TYPE_NETWORK.toLong(), item, item == null)
                }
                HEADER_DIRECTORIES -> {
                    val item = intent.data?.let { MLServiceLocator.getAbstractMediaWrapper(it) }
                    ObsidianBrowserFragment.newInstance(TYPE_FILE.toLong(), item, item == null)
                }
                HEADER_VIDEO, HEADER_MOVIES, HEADER_TV_SHOW, HEADER_PLAYLISTS, HEADER_CATEGORIES -> {
                    ObsidianBrowserFragment.newInstance(TYPE_FILE.toLong(), null, true, medialib = true)
                }
                else -> {
                    ObsidianBrowserFragment.newInstance(TYPE_NETWORK.toLong(), null, true)
                }
            }
            supportFragmentManager.beginTransaction()
                .replace(R.id.tv_fragment_placeholder, frag)
                .commit()
        }
    }

    override fun refresh() {
        (supportFragmentManager.findFragmentById(R.id.tv_fragment_placeholder) as? BrowserFragmentInterface)?.refresh()
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        val current = supportFragmentManager.findFragmentById(R.id.tv_fragment_placeholder)
        if ((current as? OnKeyPressedListener)?.onKeyPressed(keyCode) == true) {
            return true
        }
        return super.onKeyDown(keyCode, event)
    }

    override fun showProgress(show: Boolean) {
        lifecycleScope.launch {
            binding.tvFragmentEmpty.visibility = View.GONE
            binding.tvFragmentProgress.visibility = if (show) View.VISIBLE else View.GONE
        }
    }

    override fun updateEmptyView(empty: Boolean) {
        lifecycleScope.launch {
            binding.tvFragmentEmpty.visibility = if (empty) View.VISIBLE else View.GONE
        }
    }

    interface OnKeyPressedListener {
        fun onKeyPressed(keyCode: Int): Boolean
    }
}
