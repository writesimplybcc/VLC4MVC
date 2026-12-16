package org.videolan.television.ui

import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.ProgressBar
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.videolan.medialibrary.Tools
import org.videolan.medialibrary.interfaces.media.MediaWrapper
import org.videolan.medialibrary.media.DummyItem
import org.videolan.medialibrary.media.MediaLibraryItem
import org.videolan.resources.HEADER_NETWORK
import org.videolan.resources.VLCOptions
import org.videolan.television.R
import org.videolan.television.ui.audioplayer.AudioPlayerActivity
import org.videolan.television.ui.browser.VerticalGridActivity
import org.videolan.television.ui.preferences.PreferencesActivity
import org.videolan.television.viewmodel.MainTvModel
import org.videolan.television.viewmodel.MainTvModel.Companion.getMainTvModel
import org.videolan.vlc.gui.helpers.AudioUtil
import org.videolan.vlc.gui.view.StereoUiController
import org.videolan.vlc.media.MediaUtils

class ObsidianCinemaHomeFragment : Fragment() {

    private enum class Tab { LIBRARY, NETWORK, HISTORY }

    private lateinit var model: MainTvModel
    private var currentTab: Tab = Tab.LIBRARY
    private var focusedItem: MediaLibraryItem? = null
    private var heroArtJob: Job? = null

    private lateinit var heroBackdrop: ImageView
    private lateinit var heroEyebrow: TextView
    private lateinit var heroTitle: TextView
    private lateinit var heroBadge3D: TextView
    private lateinit var heroBadgeMeta1: TextView
    private lateinit var heroBadgeMeta2: TextView
    private lateinit var heroSubtitle: TextView
    private lateinit var btnPlayPrimary: TextView
    private lateinit var btnPlay2D: TextView
    private lateinit var btnResume: TextView
    private lateinit var shelfTitle: TextView
    private lateinit var shelfCount: TextView
    private lateinit var shelfRecycler: RecyclerView
    private lateinit var navLibrary: TextView
    private lateinit var navNetwork: TextView
    private lateinit var navHistory: TextView
    private lateinit var navSettings: TextView
    private lateinit var btnToggle3d: TextView

    private val adapter = ShelfAdapter()

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        return inflater.inflate(R.layout.tv_obsidian_home, container, false)
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        model = getMainTvModel()

        heroBackdrop = view.findViewById(R.id.hero_backdrop)
        heroEyebrow = view.findViewById(R.id.hero_eyebrow)
        heroTitle = view.findViewById(R.id.hero_title)
        heroBadge3D = view.findViewById(R.id.hero_badge_3d)
        heroBadgeMeta1 = view.findViewById(R.id.hero_badge_meta1)
        heroBadgeMeta2 = view.findViewById(R.id.hero_badge_meta2)
        heroSubtitle = view.findViewById(R.id.hero_subtitle)
        btnPlayPrimary = view.findViewById(R.id.btn_play_primary)
        btnPlay2D = view.findViewById(R.id.btn_play_2d)
        btnResume = view.findViewById(R.id.btn_resume)
        shelfTitle = view.findViewById(R.id.shelf_title)
        shelfCount = view.findViewById(R.id.shelf_count)
        shelfRecycler = view.findViewById(R.id.shelf_recycler)
        navLibrary = view.findViewById(R.id.nav_library)
        navNetwork = view.findViewById(R.id.nav_network)
        navHistory = view.findViewById(R.id.nav_history)
        navSettings = view.findViewById(R.id.nav_settings)
        btnToggle3d = view.findViewById(R.id.btn_toggle_3d_ui)

        shelfRecycler.layoutManager = LinearLayoutManager(requireContext(), LinearLayoutManager.HORIZONTAL, false)
        shelfRecycler.adapter = adapter

        setupNav()
        setupHeroActions()
        setup3DToggle()
        observeData()
    }

    override fun onResume() {
        super.onResume()
        update3DToggleAppearance(StereoUiController.currentMode)
        lifecycleScope.launch { model.updateHistory() }
    }

    private fun setupNav() {
        val focusTextUpdater = View.OnFocusChangeListener { v, hasFocus ->
            val tv = v as? TextView ?: return@OnFocusChangeListener
            tv.setTextColor(when {
                hasFocus -> Color.parseColor("#0B0F17")
                tv.isSelected -> Color.parseColor("#FFFFFF")
                else -> Color.parseColor("#94A3B8")
            })
        }
        listOf(navLibrary, navNetwork, navHistory, navSettings).forEach { it.onFocusChangeListener = focusTextUpdater }

        navLibrary.setOnClickListener { switchTab(Tab.LIBRARY) }
        navNetwork.setOnClickListener { switchTab(Tab.NETWORK) }
        navHistory.setOnClickListener { switchTab(Tab.HISTORY) }
        navSettings.setOnClickListener {
            startActivityForResult(
                Intent(requireContext(), PreferencesActivity::class.java),
                MainTvActivity.ACTIVITY_RESULT_PREFERENCES
            )
        }
        updateNavSelection()
    }

    private fun switchTab(tab: Tab) {
        currentTab = tab
        updateNavSelection()
        rebuildShelf()
    }

    private fun updateNavSelection() {
        navLibrary.isSelected = currentTab == Tab.LIBRARY
        navNetwork.isSelected = currentTab == Tab.NETWORK
        navHistory.isSelected = currentTab == Tab.HISTORY
        navSettings.isSelected = false
        listOf(navLibrary, navNetwork, navHistory, navSettings).forEach { tv ->
            tv.setTextColor(when {
                tv.hasFocus() -> Color.parseColor("#0B0F17")
                tv.isSelected -> Color.parseColor("#FFFFFF")
                else -> Color.parseColor("#94A3B8")
            })
        }
    }

    private fun setup3DToggle() {
        btnToggle3d.setOnClickListener {
            val mode = StereoUiController.toggleManual(requireContext())
            update3DToggleAppearance(mode)
        }
        StereoUiController.activeMode.observe(viewLifecycleOwner) { mode ->
            update3DToggleAppearance(mode)
        }
        update3DToggleAppearance(StereoUiController.currentMode)
    }

    private fun update3DToggleAppearance(mode: StereoUiController.StereoMode) {
        val ctx = context ?: return
        val label = StereoUiController.getFormatShortLabel(ctx)
        if (mode == StereoUiController.StereoMode.OFF) {
            btnToggle3d.text = "3D UI: OFF ($label)"
            btnToggle3d.setBackgroundResource(R.drawable.bg_obsidian_3d_toggle_off)
            btnToggle3d.setTextColor(Color.parseColor("#CBD5E1"))
        } else {
            btnToggle3d.text = "3D UI: ON · $label"
            btnToggle3d.setBackgroundResource(R.drawable.bg_obsidian_3d_toggle_on)
            btnToggle3d.setTextColor(Color.WHITE)
        }
    }

    private fun setupHeroActions() {
        btnPlayPrimary.setOnClickListener {
            val item = focusedItem ?: return@setOnClickListener
            launchItem(item, force2D = false)
        }
        btnPlay2D.setOnClickListener {
            val item = focusedItem ?: return@setOnClickListener
            launchItem(item, force2D = true)
        }
        btnResume.setOnClickListener {
            val item = focusedItem ?: return@setOnClickListener
            launchItem(item, force2D = false)
        }
    }

    private fun isAudioMedia(mw: MediaWrapper): Boolean {
        if (mw.type == MediaWrapper.TYPE_AUDIO) return true
        val path = (mw.uri?.path ?: mw.uri?.toString() ?: mw.title ?: "").lowercase()
        val ext = path.substringAfterLast('.', "")
        return ext in setOf("mp3", "flac", "wav", "m4a", "aac", "ogg", "opus", "wma", "alac", "aiff", "aif", "ape", "dsf", "dff", "wv", "mka", "ac3", "dts", "eac3", "thd", "pcm")
    }

    private fun launchItem(item: MediaLibraryItem, force2D: Boolean) {
        val act = activity ?: return
        if (item is MediaWrapper && item.type != MediaWrapper.TYPE_DIR) {
            if (isAudioMedia(item)) {
                val intent = Intent(act, AudioPlayerActivity::class.java).apply {
                    putExtra(AudioPlayerActivity.MEDIA_LIST, arrayListOf(item))
                    putExtra(AudioPlayerActivity.MEDIA_POSITION, 0)
                }
                startActivity(intent)
                return
            }
            StereoUiController.force2DForNextPlayback = force2D
            VLCOptions.force2DNextMedia = force2D
            MediaUtils.openMedia(act, item)
        } else {
            StereoUiController.force2DForNextPlayback = false
            VLCOptions.force2DNextMedia = false
            model.open(act, item)
        }
    }

    private fun observeData() {
        model.history.observe(viewLifecycleOwner) { rebuildShelf() }
        model.videos.observe(viewLifecycleOwner) { rebuildShelf() }
        model.favoritesList.observe(viewLifecycleOwner) { rebuildShelf() }
        model.browsers.observe(viewLifecycleOwner) { rebuildShelf() }
    }

    private fun rebuildShelf() {
        val items = ArrayList<MediaLibraryItem>()
        when (currentTab) {
            Tab.LIBRARY -> {
                shelfTitle.text = "3D Library & Favorites"
                val seen = HashSet<String>()
                // 1) Recently played video items first (contains SMB 3D movies like Avatar!)
                model.history.value?.forEach { mw ->
                    if (mw.type == MediaWrapper.TYPE_VIDEO || mw.type == MediaWrapper.TYPE_ALL) {
                        val key = mw.uri.toString()
                        if (seen.add(key)) items.add(mw)
                    }
                }
                // 2) Local/indexed videos
                model.videos.value?.forEach { item ->
                    if (item is MediaWrapper) {
                        if (seen.add(item.uri.toString())) items.add(item)
                    } else if (item is DummyItem && items.isEmpty()) {
                        items.add(item)
                    }
                }
                // 3) Saved SMB favorites (e.g. TrueNAS 3D movies folder)
                model.favoritesList.value?.forEach { fav ->
                    val key = if (fav is MediaWrapper) fav.uri.toString() else "fav_${fav.title}"
                    if (seen.add(key)) items.add(fav)
                }
                // 4) Fallback to network browser entry if nothing indexed yet
                if (items.isEmpty()) {
                    model.browsers.value?.forEach { items.add(it) }
                }
            }
            Tab.NETWORK -> {
                shelfTitle.text = "Network SMB & Storage"
                val seen = HashSet<String>()
                model.favoritesList.value?.forEach { fav ->
                    val k = if (fav is MediaWrapper) fav.uri.toString() else "fav_${fav.title}"
                    if (seen.add(k)) items.add(fav)
                }
                model.browsers.value?.forEach { b ->
                    val k = if (b is MediaWrapper) b.uri.toString() else "b_${b.id}_${b.title}"
                    if (seen.add(k)) items.add(b)
                }
            }
            Tab.HISTORY -> {
                shelfTitle.text = "Recently Played"
                model.history.value?.let { items.addAll(it) }
            }
        }

        shelfCount.text = "${items.size} ${if (items.size == 1) "item" else "items"}"
        adapter.submit(items)

        if (items.isNotEmpty()) {
            val keep = focusedItem?.let { cur -> items.find { it.title == cur.title } } ?: items[0]
            bindHero(keep)
            if (shelfRecycler.findFocus() == null && !navLibrary.hasFocus() && !navNetwork.hasFocus() && !navHistory.hasFocus() && !btnToggle3d.hasFocus()) {
                shelfRecycler.post {
                    shelfRecycler.findViewHolderForAdapterPosition(0)?.itemView?.requestFocus()
                }
            }
        } else {
            bindEmptyHero()
        }
    }

    private fun bindEmptyHero() {
        focusedItem = null
        heroBackdrop.setImageDrawable(null)
        heroEyebrow.text = "VLC4MVC · HOME CINEMA"
        heroTitle.text = "Browse Network SMB"
        heroBadge3D.visibility = View.GONE
        heroBadgeMeta1.text = "READY"
        heroBadgeMeta2.visibility = View.GONE
        heroSubtitle.text = "Open Network SMB to browse your TrueNAS 3D movies folder."
        btnPlayPrimary.text = "▶  Open Network SMB"
        btnPlay2D.visibility = View.GONE
        btnResume.visibility = View.GONE
        btnPlayPrimary.setOnClickListener {
            val intent = Intent(requireContext(), VerticalGridActivity::class.java)
            intent.putExtra(MainTvActivity.BROWSER_TYPE, HEADER_NETWORK)
            startActivity(intent)
        }
    }

    private fun bindHero(item: MediaLibraryItem) {
        focusedItem = item
        setupHeroActions()
        heroTitle.text = item.title

        val mw = item as? MediaWrapper
        val isDir = mw?.type == MediaWrapper.TYPE_DIR || item is DummyItem
        val uriStr = mw?.uri?.toString() ?: ""
        val is3D = !isDir && StereoUiController.isLikely3DTitle("${item.title} $uriStr")

        heroEyebrow.text = when {
            uriStr.startsWith("smb://") -> "NETWORK SMB · READY FOR BITSTREAM"
            isDir -> "FOLDER & BROWSER"
            is3D -> "3D BLU-RAY MVC · HYBRID NVDEC"
            else -> "LOCAL LIBRARY"
        }

        heroBadge3D.visibility = if (is3D) View.VISIBLE else View.GONE

        if (mw != null && !isDir) {
            val durStr = if (mw.length > 0) Tools.millisToString(mw.length) else "VIDEO"
            heroBadgeMeta1.text = durStr
            heroBadgeMeta1.visibility = View.VISIBLE
            if (mw.time > 1000L && mw.length > 0) {
                heroBadgeMeta2.text = "RESUME ${Tools.millisToString(mw.time)}"
                heroBadgeMeta2.visibility = View.VISIBLE
                btnResume.text = "Resume · ${Tools.millisToString(mw.time)}"
                btnResume.visibility = View.VISIBLE
            } else {
                heroBadgeMeta2.visibility = View.GONE
                btnResume.visibility = View.GONE
            }
            heroSubtitle.text = mw.description?.takeIf { it.isNotBlank() }
                ?: mw.uri.lastPathSegment
                ?: "Ready for playback with audio passthrough."

            if (is3D) {
                btnPlayPrimary.text = "▶  Play in 3D"
                btnPlay2D.visibility = View.VISIBLE
            } else {
                btnPlayPrimary.text = "▶  Play"
                btnPlay2D.visibility = View.GONE
            }
        } else {
            heroBadgeMeta1.text = if (uriStr.startsWith("smb://")) "SMB SHARE" else "DIRECTORY"
            heroBadgeMeta1.visibility = View.VISIBLE
            heroBadgeMeta2.visibility = View.GONE
            heroSubtitle.text = mw?.uri?.toString() ?: item.description ?: "Browse folders and media"
            btnPlayPrimary.text = "▶  Open"
            btnPlay2D.visibility = View.GONE
            btnResume.visibility = View.GONE
        }

        // Load hero artwork asynchronously
        heroArtJob?.cancel()
        val artMrl = item.artworkMrl
        if (!artMrl.isNullOrBlank()) {
            heroArtJob = viewLifecycleOwner.lifecycleScope.launch {
                val bmp: Bitmap? = withContext(Dispatchers.IO) {
                    try {
                        AudioUtil.readCoverBitmap(artMrl, 960)
                    } catch (_: Throwable) {
                        null
                    }
                }
                if (bmp != null) {
                    heroBackdrop.setImageBitmap(bmp)
                } else {
                    heroBackdrop.setImageDrawable(null)
                }
            }
        } else {
            heroBackdrop.setImageDrawable(null)
        }
    }

    fun showDetails(): Boolean {
        val item = focusedItem ?: return false
        launchItem(item, force2D = false)
        return true
    }

    private inner class ShelfAdapter : RecyclerView.Adapter<ShelfAdapter.VH>() {
        private val items = ArrayList<MediaLibraryItem>()

        fun submit(newItems: List<MediaLibraryItem>) {
            items.clear()
            items.addAll(newItems)
            notifyDataSetChanged()
        }

        override fun getItemCount() = items.size

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
            val v = LayoutInflater.from(parent.context).inflate(R.layout.tv_obsidian_card, parent, false)
            return VH(v)
        }

        override fun onBindViewHolder(holder: VH, position: Int) {
            holder.bind(items[position])
        }

        inner class VH(view: View) : RecyclerView.ViewHolder(view) {
            private val thumb: ImageView = view.findViewById(R.id.card_thumb)
            private val badge: TextView = view.findViewById(R.id.card_badge)
            private val progress: ProgressBar = view.findViewById(R.id.card_progress)
            private val title: TextView = view.findViewById(R.id.card_title)
            private val meta: TextView = view.findViewById(R.id.card_meta)
            private var thumbJob: Job? = null

            fun bind(item: MediaLibraryItem) {
                title.text = item.title
                val mw = item as? MediaWrapper
                val isDir = mw?.type == MediaWrapper.TYPE_DIR || item is DummyItem
                val uriStr = mw?.uri?.toString() ?: ""
                val is3D = !isDir && StereoUiController.isLikely3DTitle("${item.title} $uriStr")

                if (is3D) {
                    badge.text = "3D MVC"
                    badge.visibility = View.VISIBLE
                } else if (uriStr.startsWith("smb://") && isDir) {
                    badge.text = "SMB"
                    badge.visibility = View.VISIBLE
                } else {
                    badge.visibility = View.GONE
                }

                if (mw != null && !isDir && mw.length > 0) {
                    meta.text = Tools.millisToString(mw.length)
                    if (mw.time > 1000L) {
                        progress.progress = ((mw.time * 100) / mw.length).toInt().coerceIn(1, 100)
                        progress.visibility = View.VISIBLE
                    } else {
                        progress.visibility = View.GONE
                    }
                } else {
                    meta.text = if (isDir) "Folder" else (item.description ?: "")
                    progress.visibility = View.GONE
                }

                thumbJob?.cancel()
                thumb.setImageDrawable(null)
                val artMrl = item.artworkMrl
                if (!artMrl.isNullOrBlank()) {
                    thumbJob = viewLifecycleOwner.lifecycleScope.launch {
                        val bmp = withContext(Dispatchers.IO) {
                            try {
                                AudioUtil.readCoverBitmap(artMrl, 320)
                            } catch (_: Throwable) {
                                null
                            }
                        }
                        if (bmp != null) thumb.setImageBitmap(bmp)
                    }
                }

                itemView.setOnFocusChangeListener { v, hasFocus ->
                    v.animate().scaleX(if (hasFocus) 1.06f else 1.0f).scaleY(if (hasFocus) 1.06f else 1.0f).setDuration(130).start()
                    v.elevation = if (hasFocus) 12f else 0f
                    if (hasFocus) bindHero(item)
                }

                itemView.setOnClickListener {
                    launchItem(item, force2D = false)
                }
            }
        }
    }
}
